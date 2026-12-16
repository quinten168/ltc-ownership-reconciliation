"""Local review app. Approving a proposal writes it to the CRM through applier.py; nothing else here writes.

    PYTHONPATH=src .venv/bin/python -m reconciler.review.app     # http://127.0.0.1:5001
"""
from __future__ import annotations

import argparse
import json
import secrets
from collections import Counter

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

from .. import normalize as n
from .. import applier, pipeline, store
from ..crm_client import CRMClient
from ..matcher import NEW, link_locations
from . import edits

TABS = ("pending", "approved", "rejected", "failed", "stale")
# Most important first: parent links and the SOP, then missing and duplicate records, then cosmetic fixes.
GROUPS = ("Change of ownership (CHOW)", "Re-parent", "Needs your choice", "New accounts", "Duplicates",
          "Not on website", "Other fixes", "Contacts")
NOT_WRITTEN = "Decision recorded. Nothing has been written to the CRM."


def group_of(row) -> str:
    if row["type"] == "needs_choice":
        return "Needs your choice"
    if row["sop_path"] == "chow":
        return "Change of ownership (CHOW)"
    if row["sop_path"] == "reparent":
        return "Re-parent"
    return {"fix_account": "Other fixes", "duplicate": "Duplicates", "orphan": "Not on website",
            "create_account": "New accounts", "contact": "Contacts"}[row["type"]]


def view_of(row, writes_on: bool) -> str:
    """One step for the reviewer: 'approved' means done. An approval whose write never finished is 'failed'."""
    if row["status"] == "applied":
        return "approved"
    if row["status"] == "approved" and writes_on and row["type"] != "needs_choice":
        return "failed"
    return row["status"]


# label, account field, website getter, normalizer
ROWS = (
    ("name", "name", lambda w: w.get("name"), n.name),
    ("street", "billing_street", lambda w: w.get("address"), n.street),
    ("city", "billing_city", lambda w: w.get("city"), n.city),
    ("state", "billing_state", lambda w: w.get("state"), n.state),
    ("zip", "billing_zip", lambda w: w.get("zip"), n.zip5),
    ("care type", "care_type", lambda w: ", ".join(w.get("care_offerings") or []), None),
    ("administrator", None, lambda w: w.get("administrator"), None),
    ("phone", "phone", lambda w: w.get("phone"), n.phone),
    ("parent", "parent_name", None, None),
    ("status", "status", None, None),
    ("lifetime_revenue", "lifetime_revenue", None, None),
    ("outstanding_ar", "outstanding_ar", None, None),
    ("note", "note", None, None),
    ("duplicate_of_account", "duplicate_of_account", None, None),
    ("chow_current_account", "chow_current_account", None, None),
    ("account_id", "account_id", None, None),
)


def comparison(website: dict | None, accounts: list[dict], contacts: dict | None = None) -> list[dict]:
    """Raw values side by side. A cell is flagged when its normalized value differs from the website's."""
    rows = []
    for label, field, from_web, norm in ROWS:
        web = from_web(website) if website and from_web else None
        cells = []
        for a in accounts:
            value = a.get(field) if field else None
            if label == "administrator":
                people = (contacts or {}).get(a["account_id"], [])
                active = {n.name(c["name"]) for c in people if c["is_active"]}
                value = "; ".join(f"{c['name']} ({c['title']}{'' if c['is_active'] else ', inactive'})" for c in people)
                cells.append({"value": value or "no contacts", "diff": bool(web) and n.name(web) not in active,
                              "normalized": ""})
                continue
            if not website or web is None or field is None:
                diff = False
            elif field == "care_type":
                diff = value not in n.care_types(website.get("care_offerings") or [])
            else:
                diff = bool(norm) and norm(value) != norm(web)
            cells.append({"value": "" if value is None else value, "diff": diff,
                          "normalized": norm(value) if norm else ""})
        rows.append({"label": label, "web": web or "", "web_normalized": norm(web) if norm and web else "", "cells": cells})
    return rows


def change_lines(change: dict, account: dict | None, accounts: dict) -> list[tuple[str, str, str]]:
    """(label, before, after) lines for the queue, with account ids shown as names."""
    def show(value):
        return accounts.get(value, {}).get("name", value) if isinstance(value, str) else value

    if "contact" in change:
        person = change["contact"]
        lines = [("new contact", "", f"{person['name']} ({person['title']})")]
        return lines + [("deactivate", "", c["name"]) for c in change["deactivate"]]
    if "create" in change:
        new = change["create"]
        return [("new account", "", f"{new['name']}, {new['billing_city']} {new['billing_state']}")]
    if "candidates" in change:
        return [("candidates", "", ", ".join(show(c) for c in change["candidates"]))]
    return [(k.replace("_", " ").replace("parent id", "parent"), show((account or {}).get(k)) or "(blank)", show(v))
            for k, v in change.items() if k not in ("note", "survivor_note")]


def before(row, accounts: dict) -> dict | None:
    """The account as it was when reviewed; once applied, the current values are the 'after'."""
    if row["status"] == "pending":
        return accounts.get(row["account_id"])
    return json.loads(row["evidence"]).get("crm_before")


CATEGORIES = ("Confident match", "Match needing a fix", "No CRM account yet", "Needs your choice",
              "Not on website")
PRIORITY = ("pending", "failed", "approved", "rejected")


def classify(conn, view) -> list[dict]:
    """One row per website location, plus one per Bellhaven account that is not on the website.

    A location with a proposal is classified by it (even once applied); the others are confident matches.
    """
    accounts = {r["account_id"]: json.loads(r["raw_json"]) for r in conn.execute("SELECT account_id, raw_json FROM crm_accounts")}
    contacts = [{**c, "is_active": bool(c["is_active"])}
                for rows in store.contacts_by_account(conn).values() for c in rows]
    locations = [{**dict(r), "address": r["street"], "care_offerings": json.loads(r["care_offerings"])}
                 for r in conn.execute("SELECT * FROM website_locations WHERE run_id = (SELECT MAX(run_id) FROM website_locations) ORDER BY name")]
    results, _, _ = link_locations(locations, list(accounts.values()), contacts, store.get_links(conn))

    by_slug: dict[str, list] = {}
    orphans = []
    for p in conn.execute("SELECT * FROM proposals WHERE status != 'stale' ORDER BY id"):
        if p["website_slug"]:
            by_slug.setdefault(p["website_slug"], []).append(p)
        elif p["type"] in ("orphan", "needs_choice"):
            orphans.append(p)

    def label(p) -> str:
        if p["type"] == "fix_account":
            return {"chow": "change of ownership", "reparent": "re-parent"}.get(p["sop_path"], "field fix")
        if p["type"] == "orphan":
            return {"chow": "change of ownership"}.get(p["sop_path"], "off-website")
        return {"duplicate": "duplicate account", "contact": "contact", "create_account": "new account",
                "needs_choice": "choice"}[p["type"]]

    def proposals(rows) -> list[dict]:
        return [{"id": p["id"], "label": label(p), "view": view(p)} for p in rows]

    def overall(props: list[dict]) -> str:
        return next((s for s in PRIORITY if any(p["view"] == s for p in props)), "none")

    def row(**kw) -> dict:
        account = kw.get("account") or {}
        return {"name": "", "place": "", "state": "", "candidates": [], "basis": "", "confidence": "", "changes": [],
                "parent": account.get("parent_name") or "", "crm_status": account.get("status", ""),
                "status": overall(kw["proposals"]), **kw}

    out = []
    for loc in locations:
        status, account, basis, confidence, _ = results[loc["slug"]]
        props = by_slug.get(loc["slug"], [])
        main = next((p for p in props if p["type"] in ("fix_account", "create_account", "needs_choice")), None)
        category = {None: CATEGORIES[0], "fix_account": CATEGORIES[1], "create_account": CATEGORIES[2],
                    "needs_choice": CATEGORIES[3]}[main["type"] if main else None]
        if main:
            evidence = json.loads(main["evidence"])
            basis, confidence = evidence.get("match_basis", basis), evidence.get("confidence", confidence)
            account = accounts.get(main["account_id"]) or account
        candidates = ([accounts[c] for c in json.loads(main["proposed_change"]).get("candidates", [])]
                      if main and main["type"] == "needs_choice" else [])
        changes = ([f"{lbl}: {old + ' -> ' if old else ''}{new}" for lbl, old, new in change_lines(
            json.loads(main["edited_change"] or main["proposed_change"]), before(main, accounts) or account, accounts)]
            if main and main["type"] == "fix_account" else [])
        out.append(row(name=loc["name"], place=f"{loc['city']}, {loc['state']}", state=loc["state"], category=category,
                       account=account, candidates=candidates, basis=basis if account else "",
                       confidence=confidence if account else "", changes=changes, proposals=proposals(props)))
    for p in orphans:
        account = accounts.get(p["account_id"]) or {}
        evidence = json.loads(p["evidence"])
        out.append(row(name="(not on the website)", place=f"{account.get('billing_city', '')}, {account.get('billing_state', '')}",
                       state=account.get("billing_state", ""), category=CATEGORIES[4], account=account,
                       basis=evidence.get("reason", ""), confidence=evidence.get("confidence", ""),
                       proposals=proposals([p])))
    return out


def create_app(db_path: str = store.DEFAULT_DB, refresh=pipeline.refresh, client_factory=None) -> Flask:
    """Without a client_factory (the default) decisions are only recorded; main() passes the real CRM client."""
    app = Flask(__name__)
    app.config.update(SECRET_KEY=secrets.token_hex(32), SESSION_COOKIE_SAMESITE="Strict")

    def db():
        if "db" not in g:
            g.db = store.connect(db_path)
        return g.db

    @app.teardown_appcontext
    def close(_):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.before_request
    def guard():
        if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
            abort(403)
        if request.method == "POST":
            token = session.get("csrf")
            if not token or not secrets.compare_digest(token, request.form.get("csrf", "")):
                abort(400, "bad CSRF token; reload the page")

    @app.context_processor
    def inject():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return {"csrf": session["csrf"], "tabs": TABS, "writes_on": client_factory is not None}

    def all_accounts() -> dict[str, dict]:
        return {r["account_id"]: json.loads(r["raw_json"]) for r in db().execute("SELECT account_id, raw_json FROM crm_accounts")}

    def load(pid: int):
        row = db().execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
        if row is None:
            abort(404)
        return row

    def is_outdated(row) -> bool:
        if not row["account_id"] or not row["base_state_hash"]:
            return False
        cur = db().execute("SELECT state_hash FROM crm_accounts WHERE account_id=?", (row["account_id"],)).fetchone()
        return cur is None or cur["state_hash"] != row["base_state_hash"]

    @app.get("/")
    def queue():
        tab = request.args.get("tab", "pending")
        if tab not in TABS:
            abort(404)
        accounts = all_accounts()
        grouped: dict[str, list] = {name: [] for name in GROUPS}
        rows = db().execute("SELECT * FROM proposals ORDER BY id").fetchall()
        views = [view_of(r, client_factory is not None) for r in rows]
        for row in (r for r, view in zip(rows, views) if view == tab):
            evidence = json.loads(row["evidence"])
            change = json.loads(row["edited_change"] or row["proposed_change"])
            account = before(row, accounts)
            grouped[group_of(row)].append({
                "id": row["id"],
                "title": (evidence.get("website") or {}).get("name") or (account or {}).get("name") or row["website_slug"],
                "account": (account or {}).get("name", ""),
                "changes": change_lines(change, account, accounts),
                "confidence": evidence.get("confidence"),
                "edited": bool(row["edited_change"]),
            })
        counts = Counter(views)
        total = sum(v for k, v in counts.items() if k != "stale")
        return render_template("queue.html", tab=tab, groups={k: v for k, v in grouped.items() if v}, counts=counts,
                               total=total, decided=total - counts.get("pending", 0))

    @app.get("/locations")
    def locations():
        rows = classify(db(), lambda p: view_of(p, client_factory is not None))
        return render_template("locations.html", rows=rows, categories=CATEGORIES,
                               total=sum(1 for r in rows if r["category"] != CATEGORIES[4]))

    @app.get("/proposals/<int:pid>")
    def detail(pid: int):
        row = load(pid)
        accounts = all_accounts()
        evidence = json.loads(row["evidence"])
        change = json.loads(row["proposed_change"])
        ids = [row["account_id"]] if row["account_id"] else []
        ids += [*evidence.get("survivor", {}), *evidence.get("others_at_address", {}), *change.get("candidates", [])]
        shown = [accounts[i] for i in dict.fromkeys(ids) if i in accounts]
        account = accounts.get(row["account_id"])
        prior = before(row, accounts)
        final = json.loads(row["edited_change"]) if row["edited_change"] and row["status"] != "pending" else change
        change = final

        diff = []
        if "create" not in change and "contact" not in change:
            for field, value in change.items():
                if field not in ("candidates", "survivor_note"):
                    name = accounts.get(value, {}).get("name") if isinstance(value, str) else None
                    diff.append((field, (prior or {}).get(field, ""), value, name))

        form = None
        if row["status"] == "pending" and row["type"] not in ("needs_choice", "contact"):
            form = edits.form_fields(change, account)
        parents = {i: a["name"] for i, a in accounts.items() if edits.is_parent(a)}
        order = [r["id"] for r in sorted(store.list_proposals(db()), key=lambda r: (GROUPS.index(group_of(r)), r["id"]))]
        at = order.index(pid) if pid in order else None
        nav = {"pending_total": len(order), "position": None if at is None else at + 1,
               "prev_id": order[at - 1] if at else None,
               "next_id": order[at + 1] if at is not None and at + 1 < len(order) else None}
        return render_template(
            "detail.html", **nav, view=view_of(row, client_factory is not None), p=row, evidence=evidence, change=change, diff=diff, shown=shown, account=account,
            table=comparison(evidence.get("website"), shown, store.contacts_by_account(db())), outdated=is_outdated(row), form=form, parents=parents,
            statuses=edits.STATUSES, care_types=edits.CARE_TYPES, group=group_of(row), new=NEW,
            survivor=next(iter(evidence.get("survivor", {})), None),
            edited=json.loads(row["edited_change"]) if row["edited_change"] else None,
            writes=store.writes_for(db(), pid), result=json.loads(row["result_json"] or "{}"))

    def decide(pid: int, status: str, edited: dict | None = None):
        try:
            store.decide(db(), pid, status, request.form.get("reviewer_note", "").strip(), edited)
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("detail", pid=pid))
        if status == "rejected":
            flash("Rejected. It will not be proposed again.", "ok")
        elif client_factory is None:
            flash(NOT_WRITTEN, "ok")
        else:
            return write(pid)
        return redirect(url_for("queue"))

    def write(pid: int):
        try:
            status, message = applier.apply(db(), client_factory(), pid)
        except ValueError as e:  # e.g. a second click after the first one finished
            flash(str(e), "error")
            return redirect(url_for("detail", pid=pid))
        if status == "applied":
            flash(message, "ok")
            return redirect(url_for("queue"))
        flash(f"{'Not written' if status == 'stale' else 'Write failed'}: {message}", "error")
        return redirect(url_for("detail", pid=pid))

    def reviewable(pid: int, editing: bool = False):
        row = load(pid)
        if editing and row["type"] == "contact":
            abort(409, "contact changes cannot be edited; approve or reject")
        if row["status"] != "pending" or row["type"] == "needs_choice":
            abort(409, "this proposal cannot be approved")
        if is_outdated(row):
            abort(409, "the account changed since this proposal; run the pipeline first")
        return row

    def confirmed() -> bool:
        return request.form.get("confirm") == "1"

    def confirm_page(row, heading: str, lines: list[str], button: str, danger: bool = False):
        """Second step for every decision. Nothing is saved until it is submitted."""
        website = json.loads(row["evidence"]).get("website") or {}
        account = all_accounts().get(row["account_id"]) or {}
        fields = {k: v for k, v in request.form.items() if k not in ("csrf", "confirm")}
        return render_template("confirm_action.html", p=row, heading=heading, lines=lines, button=button,
                               danger=danger, fields=fields, action=request.path,
                               subject=website.get("name") or account.get("name"))

    @app.post("/proposals/<int:pid>/approve")
    def approve(pid: int):
        row = reviewable(pid)
        if not confirmed():
            accounts = all_accounts()
            change = json.loads(row["proposed_change"])
            account = accounts.get(row["account_id"])
            lines = [f"{label}: {before + ' -> ' if before else ''}{after}"
                     for label, before, after in change_lines(change, account, accounts)]
            if "create" in change and account:
                lines.append("The old account only gets chow_current_account.")
            if client_factory:
                lines.append("This writes to the CRM now.")
            return confirm_page(row, "Approve this change?", lines, "Yes, approve")
        return decide(pid, "approved")

    @app.post("/proposals/<int:pid>/reject")
    def reject(pid: int):
        row = load(pid)
        if row["status"] == "pending" and not confirmed():
            reason = request.form.get("reviewer_note", "").strip()
            lines = ["This change will not be proposed again, and it cannot be undone here."]
            if reason:
                lines.append(f"Your reason: {reason}")
            return confirm_page(row, "Reject this proposal?", lines, "Yes, reject", danger=True)
        return decide(pid, "rejected")

    @app.post("/proposals/<int:pid>/edit")
    def edit(pid: int):
        row = reviewable(pid, editing=True)
        accounts = all_accounts()
        account = accounts.get(row["account_id"])
        try:
            edited, path = edits.apply_edit(json.loads(row["proposed_change"]), row["sop_path"], account,
                                            request.form, accounts)
        except edits.EditError as e:
            flash(str(e), "error")
            return redirect(url_for("detail", pid=pid))
        if request.form.get("confirm") != "1":
            fields = {k: v for k, v in request.form.items() if k not in ("csrf", "confirm")}
            return render_template("confirm.html", p=row, edited=edited, path=path, fields=fields, account=account,
                                   names={i: a["name"] for i, a in accounts.items()})
        with db():
            db().execute("UPDATE proposals SET sop_path=? WHERE id=? AND status='pending'", (path, pid))
        return decide(pid, "approved", edited)

    @app.post("/proposals/<int:pid>/retry")
    def retry(pid: int):
        row = load(pid)
        if client_factory is None or view_of(row, True) != "failed":
            abort(409, "only a failed proposal can be retried")
        if not confirmed():
            return confirm_page(row, "Retry the write?",
                                [f"Last error: {json.loads(row['result_json'] or '{}').get('error', 'the write did not finish')}",
                                 "Steps that already succeeded are not repeated."], "Yes, retry")
        return write(pid)

    @app.post("/proposals/<int:pid>/choose")
    def choose(pid: int):
        picked = request.form.get("account_id", "")
        row = load(pid)
        if row["status"] == "pending" and picked and not confirmed():
            name = "a new account" if picked == NEW else all_accounts().get(picked, {}).get("name", picked)
            return confirm_page(row, "Save this choice?",
                                [f"This location will be linked to: {name}", "Later runs will use this link."],
                                "Yes, save choice")
        try:
            store.resolve_choice(db(), pid, picked)
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("detail", pid=pid))
        flash("Choice saved. Run the pipeline to get the follow-up proposals.", "ok")
        return redirect(url_for("queue"))

    @app.post("/pipeline")
    def run_pipeline():
        try:
            run_id, counts = refresh(db())
        except Exception as e:  # show the reason in the page; nothing is half-stored
            flash(f"Pipeline failed: {e}", "error")
        else:
            flash(f"Run {run_id}: {counts['new']} new, {counts['stale']} stale.", "ok")
        return redirect(url_for("queue"))

    return app


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--db", default=store.DEFAULT_DB)
    p.add_argument("--port", type=int, default=5001)
    args = p.parse_args()
    create_app(args.db, client_factory=CRMClient).run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
