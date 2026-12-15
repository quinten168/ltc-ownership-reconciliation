"""Pure validation of a reviewer's edit, including the SOP re-check. No DB or API calls.

Only the fields listed here are ever read from a form, so account_id, lifetime_revenue and outstanding_ar
cannot be changed.
"""
from __future__ import annotations

from ..matcher import needs_preserving

STATUSES = ("Active", "Inactive", "Needs Review")
CARE_TYPES = ("Assisted Living", "Memory Care", "Skilled Nursing", "Independent Living")
ADDRESS_FIELDS = ("billing_street", "billing_city", "billing_state", "billing_zip")
ACCOUNT_FIELDS = ("name", "parent_id", *ADDRESS_FIELDS, "care_type", "status", "phone", "note",
                  "duplicate_of_account", "chow_current_account")
NEW_FIELDS = ("name", "parent_id", *ADDRESS_FIELDS, "care_type", "status", "phone", "note")
REFERENCES = ("duplicate_of_account", "chow_current_account")


class EditError(ValueError):
    pass


def is_parent(account: dict) -> bool:
    return account["name"].endswith("(Parent Account)")


def form_fields(change: dict, account: dict | None) -> dict[str, str]:
    """Editable fields with their starting values: current CRM values overlaid with the proposal."""
    if "create" in change:
        return {f: change["create"].get(f) or "" for f in NEW_FIELDS}
    if set(change) == {"chow_current_account"}:  # CHOW old account stays exactly as is
        return {"chow_current_account": change["chow_current_account"]}
    return {f: change.get(f, account.get(f)) or "" for f in ACCOUNT_FIELDS}


def _validate(values: dict, account: dict | None, accounts: dict[str, dict], changed: set[str]) -> None:
    if "name" in values and not values["name"]:
        raise EditError("name is required")
    if "status" in changed and values["status"] not in STATUSES:
        raise EditError(f"status must be one of {', '.join(STATUSES)}")
    if "care_type" in changed and values["care_type"] not in (*CARE_TYPES, ""):
        raise EditError("unknown care_type")
    if "parent_id" in changed:
        parent = accounts.get(values["parent_id"])
        if parent is None or not is_parent(parent):
            raise EditError("parent_id must be an existing parent account")
    for f in REFERENCES:
        if f in changed and values[f]:
            if values[f] not in accounts:
                raise EditError(f"{f}: no account with id {values[f]}")
            if account and values[f] == account["account_id"]:
                raise EditError(f"{f} cannot point to the account itself")


def apply_edit(change: dict, sop_path: str | None, account: dict | None, form: dict,
               accounts: dict[str, dict]) -> tuple[dict, str | None]:
    """Return (edited_change, sop_path). Raises EditError if the edit is not allowed."""
    start = form_fields(change, account)
    values = {f: (form.get(f, start[f]) or "").replace("\r\n", "\n").strip() for f in start}

    if "create" in change:
        new = {**change["create"], **values}
        _validate(new, account, accounts, {"name", "status", "care_type", "parent_id"})
        if account and new["parent_id"] == (account.get("parent_id") or ""):
            raise EditError("the new account cannot use the old account's parent; reject the proposal instead")
        return {"create": new}, sop_path

    changed = {f for f in values if values[f] != (account.get(f) or "")}
    _validate(values, account, accounts, changed)
    if not changed:
        raise EditError("this edit leaves nothing to change; reject the proposal instead")
    if set(start) == {"chow_current_account"}:
        return values, "chow"

    if "parent_id" in changed:
        if needs_preserving(account):
            new = {f: values[f] for f in NEW_FIELDS}
            new["status"] = "Active"
            new["note"] = f"Created for change of ownership from {account['account_id']}."
            return {"create": new}, "chow"
        sop_path = "reparent"
    else:
        sop_path = None

    edited = {f: values[f] for f in ACCOUNT_FIELDS if f in changed}
    if "survivor_note" in change and (edited.get("duplicate_of_account") or "duplicate_of_account" not in change):
        edited["survivor_note"] = change["survivor_note"]
    return edited, sop_path
