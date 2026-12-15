"""Writes approved proposals to the CRM. The only code path that writes; the daily pipeline never imports it.

    PYTHONPATH=src .venv/bin/python -m reconciler.applier --dry-run   # list what would be written
    PYTHONPATH=src .venv/bin/python -m reconciler.applier             # apply every approved proposal

Every write is recorded in write_log before it is sent. A retry skips steps that already succeeded, and a
create whose response was lost is looked up in the CRM before it is sent again.
"""
from __future__ import annotations

import argparse
import json
import threading

from . import normalize as n
from . import store
from .crm_client import CRMClient
from .matcher import needs_preserving

NEW_ID = "<id of the new account>"
_lock = threading.Lock()  # two clicks must not create two accounts


class Conflict(Exception):
    """The CRM no longer matches what the reviewer approved."""


def plan(row) -> list[tuple[str, str | None, dict]]:
    """(step, account_id, fields) for an approved proposal. No CRM calls."""
    if row["type"] == "needs_choice":
        return []  # a choice only saves a link
    change = dict(json.loads(row["edited_change"] or row["proposed_change"]))
    if row["type"] == "contact":
        if "reactivate" in change:
            steps = [("contact_add", change["reactivate"], {"is_active": True, "title": change["contact"]["title"]})]
        else:
            steps = [("contact_add", None, {"account_id": row["account_id"], "is_active": True, **change["contact"]})]
        return steps + [(f"deactivate {c['name']}", c["contact_id"], {"is_active": False}) for c in change["deactivate"]]
    if "create" in change:
        steps = [("create", None, change["create"])]
        if row["account_id"]:  # CHOW: the pointer is the only write to the old account
            steps.append(("target", row["account_id"], {"chow_current_account": NEW_ID}))
        return steps
    survivor_note = change.pop("survivor_note", None)
    steps = [("target", row["account_id"], change)]
    if survivor_note:
        survivor = change.get("duplicate_of_account") or next(iter(json.loads(row["evidence"]).get("survivor", {})))
        steps.append(("survivor_note", survivor, {"note": survivor_note}))
    return steps


def apply(conn, client, proposal_id: int) -> tuple[str, str]:
    """Apply one approved (or previously failed) proposal. Returns (new status, message)."""
    with _lock:
        row = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if row is None or row["status"] not in ("approved", "failed") or row["type"] == "needs_choice":
            raise ValueError(f"proposal {proposal_id} has nothing approved to apply")
        try:
            created = _run_contact(conn, client, row) if row["type"] == "contact" else _run(conn, client, row)
        except Exception as e:  # anything unexpected is recorded on the proposal, never lost
            written = any(w["ok"] for w in store.writes_for(conn, proposal_id))
            status = "stale" if isinstance(e, Conflict) and not written else "failed"
            message = str(e) or type(e).__name__
            store.set_result(conn, proposal_id, status, {"error": message})
            return status, message
        store.set_result(conn, proposal_id, "applied", {"created": created} if created else {})
        return "applied", f"Written to the CRM. New account {created}." if created else "Written to the CRM."


def _run(conn, client, row) -> str | None:
    pid = row["id"]
    steps = plan(row)
    log = store.writes_for(conn, pid)
    done = {w["step"]: w["account_id"] for w in log if w["ok"]}
    created = done.get("create")

    # Check the account before the first write (for a CHOW, before creating anything).
    if row["account_id"] and "target" not in done:
        fields = next((f for s, _, f in steps if s == "target"), {})
        current = client.get_account(row["account_id"])
        already = NEW_ID not in fields.values() and _matches(current, fields)
        pointed = created and current.get("chow_current_account") == created
        if not (already or pointed) and store.state_hash(current) != row["base_state_hash"]:
            raise Conflict("the account changed since it was reviewed; run the pipeline and review it again")
        if "parent_id" in fields and fields["parent_id"] != current.get("parent_id") and needs_preserving(current):
            raise Conflict("SOP: the account has revenue and open AR, so its parent cannot be changed")
    for step, account_id, _ in steps:
        if step == "survivor_note" and client.get_account(account_id).get("duplicate_of_account"):
            raise Conflict(f"the account to keep ({account_id}) is now marked as a duplicate itself")

    for step, account_id, fields in steps:
        if step == "create":
            created = created or _create(conn, client, pid, fields, attempted=any(w["step"] == step for w in log))
            _verify(client, conn, created, fields)
            if row["website_slug"]:
                store.save_link(conn, row["website_slug"], created)
            continue
        if step in done:
            continue
        fields = {k: (created if v == NEW_ID else v) for k, v in fields.items()}
        current = client.get_account(account_id)
        if step == "survivor_note":  # append to the current note; several duplicates can share a survivor
            old, text = current.get("note") or "", fields["note"]
            fields = {"note": old if text in old else f"{old}\n{text}".strip()}
        if not _matches(current, fields):
            _send(conn, pid, step, "PATCH", account_id, fields, lambda: client.update_account(account_id, fields))
        _verify(client, conn, account_id, fields)

    if row["website_slug"] and row["type"] == "fix_account" and not created:
        store.save_link(conn, row["website_slug"], row["account_id"])
    return created


def _run_contact(conn, client, row) -> None:
    """Add the new administrator first, then deactivate the old one, so the account is never left without one."""
    pid, account_id = row["id"], row["account_id"]
    change = json.loads(row["proposed_change"])
    wanted = n.name(change["contact"]["name"])
    log = store.writes_for(conn, pid)
    done = {w["step"] for w in log if w["ok"]}

    def current() -> list[dict]:
        return [c for c in client.list_contacts(account_id=account_id) if c["account_id"] == account_id]

    def named(rows: list[dict]) -> list[dict]:
        return [c for c in rows if n.name(c["name"]) == wanted]

    if not log:  # nothing sent yet: the account and its contacts must still be what was reviewed
        account = client.get_account(account_id)
        if account.get("duplicate_of_account") or account.get("chow_current_account"):
            raise Conflict("the account is now marked as duplicate or changed ownership; run the pipeline")
        before = current()
        admins = {c["contact_id"] for c in before if c.get("is_active", True) and c.get("title") == "Administrator"}
        if admins != {c["contact_id"] for c in change["deactivate"]} or any(c.get("is_active", True) for c in named(before)):
            raise Conflict("the contacts changed since this was reviewed; run the pipeline and review it again")

    for step, contact_id, fields in plan(row):
        if step in done:
            continue
        if step == "contact_add" and contact_id is None:
            found = named(current()) if log else []
            if found:  # an earlier POST went through but we never got the answer
                log_id = store.log_write(conn, pid, step, "FOUND", account_id, fields)
                store.log_result(conn, log_id, None, found[0], True)
            else:
                _send(conn, pid, step, "POST", account_id, fields, lambda: client.create_contact(fields),
                      id_key="contact_id")
        else:
            _send(conn, pid, step, "PATCH", account_id, fields,
                  lambda: client.update_contact(contact_id, fields), id_key="contact_id")

    after = current()
    store.replace_contacts(conn, after, account_id)
    conn.commit()
    if not any(c.get("is_active", True) for c in named(after)):
        raise RuntimeError(f"the CRM did not store {change['contact']['name']} as an active contact")
    still = [c["name"] for c in change["deactivate"]
             for x in after if x["contact_id"] == c["contact_id"] and x.get("is_active", True)]
    if still:
        raise RuntimeError(f"the CRM did not deactivate {', '.join(still)}")


def _matches(account: dict, fields: dict) -> bool:
    return all((account.get(k) or "") == (v or "") for k, v in fields.items())


def _send(conn, pid: int, step: str, method: str, account_id: str | None, body: dict, call, id_key: str = "account_id") -> dict:
    log_id = store.log_write(conn, pid, step, method, account_id, body)
    try:
        status_code, data = call()
    except Exception as e:
        store.log_result(conn, log_id, None, str(e), False)
        raise RuntimeError(f"{method} did not get a response: {e}") from e
    ok = 200 <= status_code < 300
    record = data.get("data", data) if isinstance(data, dict) else {}
    new_id = record.get(id_key) if method == "POST" else None
    store.log_result(conn, log_id, status_code, data, ok and (method != "POST" or bool(new_id)),
                     new_id if id_key == "account_id" else None)
    if not ok:
        raise RuntimeError(f"{method} returned {status_code}: {json.dumps(data)[:300]}")
    if method == "POST" and not new_id:
        raise RuntimeError(f"POST succeeded but returned no {id_key}; retry to look it up")
    return record


def _create(conn, client, pid: int, fields: dict, attempted: bool) -> str:
    same = [a for a in client.list_accounts(parent_id=fields["parent_id"])
            if a.get("parent_id") == fields["parent_id"]
            and n.name(a["name"]) == n.name(fields["name"])
            and n.street(a["billing_street"]) == n.street(fields["billing_street"])
            and n.zip5(a["billing_zip"]) == n.zip5(fields["billing_zip"])]
    if same and not attempted:
        raise Conflict(f"{fields['name']} already exists in the CRM ({same[0]['account_id']})")
    if same:  # an earlier POST went through but we never got the answer
        account_id = same[0]["account_id"]
        log_id = store.log_write(conn, pid, "create", "FOUND", account_id, fields)
        store.log_result(conn, log_id, None, same[0], True)
        return account_id
    return _send(conn, pid, "create", "POST", None, fields, lambda: client.create_account(fields))["account_id"]


def _verify(client, conn, account_id: str, fields: dict) -> None:
    """Read back: the CRM must actually hold what was approved."""
    fresh = client.get_account(account_id)
    store.upsert_account(conn, fresh)
    conn.commit()
    missing = [k for k, v in fields.items() if (fresh.get(k) or "") != (v or "")]
    if missing:
        raise RuntimeError(f"the CRM did not store {', '.join(missing)} on {account_id}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", default=store.DEFAULT_DB)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    conn = store.connect(args.db)
    rows = [r for r in store.list_proposals(conn, "approved") if r["type"] != "needs_choice"]
    if not rows:
        print("no approved proposals to apply")
    client = None if args.dry_run or not rows else CRMClient()
    failures = 0
    for row in rows:
        if args.dry_run:
            for step, account_id, fields in plan(row):
                print(f"proposal {row['id']}: {step} {account_id or '(new)'} {json.dumps(fields)}")
            continue
        status, message = apply(conn, client, row["id"])
        failures += status != "applied"
        print(f"proposal {row['id']}: {status}: {message}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
