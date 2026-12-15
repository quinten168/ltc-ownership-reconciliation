"""Pure matching logic: website locations + CRM accounts -> proposals. No DB or API calls.

The rules are written down in docs/decisions.md.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from . import normalize as n

BELLHAVEN_ID = "0015QAPLGS3FVYEEEM"
NEW = "NEW"  # saved link meaning "reviewer chose to create a new account"


@dataclass
class Proposal:
    kind: str  # fix_account / create_account / duplicate / orphan / needs_choice / contact
    website_slug: str | None
    account_id: str | None
    changes: dict = field(default_factory=dict)
    sop_path: str | None = None  # 'reparent' / 'chow'
    candidates: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    confidence: str = "high"  # high / medium / low
    reason: str = ""

    @property
    def fingerprint(self) -> str:
        """Stable across runs: note text is excluded."""

        def strip(value):
            if isinstance(value, dict):
                return {k: strip(v) for k, v in value.items() if k not in ("note", "survivor_note")}
            return value

        payload = [self.kind, self.website_slug, self.account_id, strip(self.changes), sorted(self.candidates)]
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


# ---------- helpers ----------

def _is_parent(a: dict) -> bool:
    return a["name"].endswith("(Parent Account)")


def needs_preserving(a: dict) -> bool:
    """SOP: revenue history AND outstanding AR."""
    return (a.get("lifetime_revenue") or 0) > 0 and (a.get("outstanding_ar") or 0) > 0


def _account_key(a: dict) -> tuple:
    return (n.zip5(a["billing_zip"]), n.state(a["billing_state"]), n.city(a["billing_city"]), n.street(a["billing_street"]))


def _location_key(loc: dict) -> tuple:
    return (n.zip5(loc["zip"]), n.state(loc["state"]), n.city(loc["city"]), n.street(loc["address"]))


def _same_town(loc: dict, a: dict) -> bool:
    return (n.city(loc["city"]), n.state(loc["state"])) == (n.city(a["billing_city"]), n.state(a["billing_state"]))


def _append_note(existing: str | None, text: str) -> str:
    if not existing:
        return text
    return existing if text in existing else f"{existing}\n{text}"


def _snapshot(a: dict) -> dict:
    keys = ("name", "parent_id", "parent_name", "billing_street", "billing_city", "billing_state", "billing_zip",
            "care_type", "status", "lifetime_revenue", "outstanding_ar", "note")
    return {k: a.get(k) for k in keys}


def _pick(loc: dict, cands: list[dict], contacts_by_account: dict) -> tuple[dict | None, str]:
    """Choose one account among candidates, or (None, '') if nothing separates them."""
    if len(cands) == 1:
        return cands[0], "only candidate"
    bell = [a for a in cands if a.get("parent_id") == BELLHAVEN_ID]
    if len(bell) == 1:
        return bell[0], "only Bellhaven account at this address"
    pool = bell or cands
    active = [a for a in pool if a["status"] == "Active"]
    if len(active) == 1:
        return active[0], "only Active candidate"
    pool = active or pool
    admin = n.name(loc.get("administrator"))
    if admin:
        hit = [a for a in pool if any(n.name(c["name"]) == admin for c in contacts_by_account.get(a["account_id"], []))]
        if len(hit) == 1:
            return hit[0], "contact matches website administrator"
    number = n.phone(loc.get("phone"))
    if number:
        hit = [a for a in pool if n.phone(a.get("phone")) == number]
        if len(hit) == 1:
            return hit[0], "phone matches website"
    return None, ""


def _new_account(loc: dict) -> dict:
    types = n.care_types(loc["care_offerings"])
    return {
        "name": loc["name"],
        "parent_id": BELLHAVEN_ID,
        "billing_street": loc["address"],
        "billing_city": loc["city"],
        "billing_state": loc["state"],
        "billing_zip": loc["zip"],
        "care_type": types[0] if types else "",
        "status": "Active",
        "phone": loc.get("phone", ""),
        "note": f'Created from website "{loc["name"]}".',
    }


def _field_changes(loc: dict, a: dict) -> dict:
    changes: dict = {}
    if n.name(a["name"]) != n.name(loc["name"]):
        changes["name"] = loc["name"]
    for acct_field, loc_field, norm in (("billing_street", "address", n.street), ("billing_city", "city", n.city),
                                        ("billing_state", "state", n.state), ("billing_zip", "zip", n.zip5)):
        if norm(a[acct_field]) != norm(loc[loc_field]):
            changes[acct_field] = loc[loc_field]
    types = n.care_types(loc["care_offerings"])
    if types and a.get("care_type") not in types:
        changes["care_type"] = types[0]
    return changes


def _evidence(loc: dict | None, a: dict | None, basis: str) -> dict:
    ev: dict = {"match_basis": basis}
    if loc:
        ev["website"] = {k: loc.get(k) for k in ("name", "address", "city", "state", "zip", "care_offerings",
                                                 "administrator", "phone", "url")}
    if a:
        ev["crm_before"] = _snapshot(a)
    return ev


# ---------- linking ----------

def _link_strong(loc: dict, pool: list[dict], contacts: dict, links: dict):
    """Steps 1-4. Returns (status, account, basis, confidence, candidates)."""
    saved = links.get(loc["slug"])
    by_id = {a["account_id"]: a for a in pool}
    exact = [a for a in pool if _location_key(loc) == _account_key(a)]
    if saved in by_id:
        return "linked", by_id[saved], "saved link", "high", exact
    if saved == NEW:
        bell = [a for a in exact if a.get("parent_id") == BELLHAVEN_ID]
        if not bell:
            return "create", None, "reviewer chose a new account", "high", []
        exact_pick, why = _pick(loc, bell, contacts)
        if exact_pick:
            return "linked", exact_pick, why, "high", exact

    steps = (
        (exact, "zip+state+city+street", "high"),
        ([a for a in pool if _same_town(loc, a) and n.street(a["billing_street"]) == n.street(loc["address"])],
         "street+city+state (zip differs)", "medium"),
        ([a for a in pool if _same_town(loc, a) and n.name(a["name"]) == n.name(loc["name"])],
         "name+city+state (street differs)", "medium"),
    )
    for cands, basis, confidence in steps:
        if not cands:
            continue
        chosen, why = _pick(loc, cands, contacts)
        if chosen:
            return "linked", chosen, f"{basis}; {why}", confidence, cands
        return "choice", None, f"{basis}; several accounts, none stands out", "low", cands
    return "none", None, "", "", []


# ---------- main ----------

def link_locations(locations: list[dict], accounts: list[dict], contacts: list[dict] | None, links: dict | None):
    """Steps 1-4 for every location: {slug: (status, account, basis, confidence, candidates)}, plus the pool."""
    contacts_by_account: dict = {}
    for c in contacts or []:
        contacts_by_account.setdefault(c["account_id"], []).append(c)
    pool = [a for a in accounts
            if not _is_parent(a) and not a.get("chow_current_account") and not a.get("duplicate_of_account")]
    results = {loc["slug"]: _link_strong(loc, pool, contacts_by_account, links or {}) for loc in locations}
    return results, pool, contacts_by_account


def match(locations: list[dict], accounts: list[dict], contacts: list[dict] | None = None,
          links: dict[str, str] | None = None) -> list[Proposal]:
    links = links or {}
    results, pool, contacts_by_account = link_locations(locations, accounts, contacts, links)
    claimed = {r[1]["account_id"] for r in results.values() if r[0] == "linked"}

    proposals: list[Proposal] = []
    seen_at_website: set[str] = set(claimed)

    for loc in sorted(locations, key=lambda x: x["slug"]):
        slug = loc["slug"]
        status, account, basis, confidence, cands = results[slug]
        seen_at_website.update(a["account_id"] for a in cands)

        if status == "none":
            weak = [a for a in pool if a["account_id"] not in claimed
                    and (_same_town(loc, a) or n.name(a["name"]) == n.name(loc["name"]))]
            if weak and links.get(slug) != NEW:
                status, cands, basis = "choice", weak, "only same city or same name"
            else:
                status, basis = "create", "no candidate in CRM"

        if status == "choice":
            proposals.append(Proposal(
                "needs_choice", slug, None, candidates=[a["account_id"] for a in cands], confidence="low",
                evidence={**_evidence(loc, None, basis), "candidates": {a["account_id"]: _snapshot(a) for a in cands}},
                reason="Pick the account to link, or create a new one."))
            seen_at_website.update(a["account_id"] for a in cands)
            continue

        if status == "create":
            proposals.append(Proposal(
                "create_account", slug, None, {"create": _new_account(loc)}, evidence=_evidence(loc, None, basis),
                reason="Website location has no CRM account."))
            continue

        proposals.extend(_update_linked(loc, account, basis, confidence))

        chow_pending = account.get("parent_id") != BELLHAVEN_ID and needs_preserving(account)
        if not chow_pending:  # after a CHOW the new account becomes the match; duplicates follow on the next run
            exact = [a for a in pool if _account_key(a) == _location_key(loc)]
            for other in exact:
                if other["account_id"] != account["account_id"] and other["account_id"] not in claimed:
                    proposals.append(_duplicate(loc, account, other))

    proposals.extend(_orphans(pool, seen_at_website))
    if contacts is not None:
        for loc in sorted(locations, key=lambda x: x["slug"]):
            status, account, *_ = results[loc["slug"]]
            if status == "linked":
                proposals.extend(_contact(loc, account, contacts_by_account.get(account["account_id"], [])))
    return proposals


def _contact(loc: dict, a: dict, current: list[dict]) -> list[Proposal]:
    """Make the website administrator the account's active Administrator contact.

    Only when street, city, state and zip all agree, and not while a CHOW is pending (the contact then belongs
    on the new account, which is matched on a later run).
    """
    admin = (loc.get("administrator") or "").strip()
    if not admin or _location_key(loc) != _account_key(a):
        return []
    if a.get("parent_id") != BELLHAVEN_ID and needs_preserving(a):
        return []
    same = [c for c in current if n.name(c["name"]) == n.name(admin)]
    if any(c.get("is_active", True) for c in same):
        return []
    old = [{"contact_id": c["contact_id"], "name": c["name"]} for c in current
           if c.get("is_active", True) and c.get("title") == "Administrator"]
    changes = {"contact": {"name": admin, "title": "Administrator"}, "deactivate": old}
    if same:  # someone of that name exists but is inactive
        changes["reactivate"] = same[0]["contact_id"]
    evidence = {**_evidence(loc, a, "zip+state+city+street"), "contacts": current}
    return [Proposal("contact", loc["slug"], a["account_id"], changes, evidence=evidence,
                     reason=f"Website administrator {admin} is not an active contact on this account.")]


def _update_linked(loc: dict, a: dict, basis: str, confidence: str) -> list[Proposal]:
    wrong_parent = a.get("parent_id") != BELLHAVEN_ID
    evidence = _evidence(loc, a, basis)
    slug, account_id = loc["slug"], a["account_id"]

    if wrong_parent and needs_preserving(a):
        # Old account stays exactly as is; website values go on the new account only.
        return [Proposal(
            "fix_account", slug, account_id, {"create": _new_account(loc)}, "chow", evidence=evidence,
            confidence=confidence,
            reason=(f"Belongs under Bellhaven. Revenue {a['lifetime_revenue']} and AR {a['outstanding_ar']} are both "
                    "above zero: create a new account and set chow_current_account on the old one."))]

    changes = _field_changes(loc, a)
    reasons = [f"{k} differs from website" for k in changes]
    sop = None
    if wrong_parent:
        changes["parent_id"] = BELLHAVEN_ID
        sop = "reparent"
        reasons.append(f"wrong or missing parent; revenue {a.get('lifetime_revenue') or 0}, "
                       f"AR {a.get('outstanding_ar') or 0}, so re-parent directly")
    if not changes:
        return []
    changes["note"] = _append_note(a.get("note"), f'Updated from website "{loc["name"]}".')
    return [Proposal("fix_account", slug, account_id, changes, sop, evidence=evidence, confidence=confidence,
                     reason="; ".join(reasons))]


def _duplicate(loc: dict, survivor: dict, other: dict) -> Proposal:
    sid, oid = survivor["account_id"], other["account_id"]
    evidence = {**_evidence(loc, other, "same zip+state+city+street"), "survivor": {sid: _snapshot(survivor)}}
    survivor_note = f"Suspected duplicate: {oid} ({other['name']})."
    base = f"Suspected duplicate of {sid}: same street, city, state and zip; website lists this location as Bellhaven."
    if needs_preserving(other):
        changes = {"status": "Needs Review",
                   "note": _append_note(other.get("note"), base + " Has revenue and open AR; review before closing."),
                   "survivor_note": survivor_note}
    else:
        changes = {"duplicate_of_account": sid, "status": "Inactive",
                   "note": _append_note(other.get("note"), base), "survivor_note": survivor_note}
    return Proposal("duplicate", loc["slug"], oid, changes, evidence=evidence, reason=base)


def _orphans(pool: list[dict], seen: set[str]) -> list[Proposal]:
    out = []
    for a in pool:
        if a.get("parent_id") != BELLHAVEN_ID or a["account_id"] in seen:
            continue
        others = [o for o in pool if o["account_id"] != a["account_id"] and _account_key(o) == _account_key(a)
                  and o.get("parent_id") not in ("", None, BELLHAVEN_ID)]
        evidence = _evidence(None, a, "Bellhaven account not on the website")
        evidence["others_at_address"] = {o["account_id"]: _snapshot(o) for o in others}
        aid = a["account_id"]

        if not others:
            if a["status"] == "Needs Review":
                continue
            text = "Under Bellhaven in CRM but not listed on the Bellhaven website."
            out.append(Proposal("orphan", None, aid,
                                {"status": "Needs Review", "note": _append_note(a.get("note"), text)},
                                evidence=evidence, confidence="medium", reason=text))
        elif len(others) > 1:
            out.append(Proposal("needs_choice", None, aid, candidates=[o["account_id"] for o in others],
                                evidence=evidence, confidence="low",
                                reason="Not on website; several other operators at this address."))
        elif needs_preserving(a):
            o = others[0]
            out.append(Proposal(
                "orphan", None, aid, {"chow_current_account": o["account_id"]}, "chow", evidence=evidence,
                confidence="medium",
                reason=(f"Not on website; {o['name']} ({o['parent_name']}) is at this address. Revenue and AR above "
                        "zero: keep this account and point chow_current_account at the existing one.")))
        else:
            o = others[0]
            text = f"Suspected duplicate of {o['account_id']}: not on the Bellhaven website; {o['name']} is at this address."
            out.append(Proposal("orphan", None, aid,
                                {"duplicate_of_account": o["account_id"], "status": "Inactive",
                                 "note": _append_note(a.get("note"), text)},
                                evidence=evidence, confidence="medium", reason=text))
    return out
