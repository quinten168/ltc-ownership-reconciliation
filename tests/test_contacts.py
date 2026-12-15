import copy

import pytest

from reconciler import applier, store
from reconciler.matcher import match
from reconciler.pipeline import run
from test_applier import FakeCRM
from test_matcher import OTHER, acct, loc
from test_review import PARENTS


def person(cid, name, title="Administrator", account="a", active=True):
    return {"contact_id": cid, "account_id": account, "name": name, "title": title, "is_active": active}


class ContactCRM(FakeCRM):
    def __init__(self, accounts, contacts):
        super().__init__(accounts)
        self.contacts = copy.deepcopy(contacts)

    def list_contacts(self, account_id):
        return copy.deepcopy([c for c in self.contacts if c["account_id"] == account_id])

    def create_contact(self, fields):
        row = {"contact_id": f"c{len(self.contacts)}", **fields}
        self.contacts.append(row)
        self.writes.append(("POST", row["contact_id"], fields))
        if self.fail.get("POST") == "lost":
            raise TimeoutError("no answer")
        return 201, dict(row)

    def update_contact(self, contact_id, fields):
        if self.fail.get("PATCH") == "500":
            return 500, {"detail": "boom"}
        row = next(c for c in self.contacts if c["contact_id"] == contact_id)
        row.update(fields)
        self.writes.append(("PATCH", contact_id, fields))
        return 200, dict(row)


def contact_proposals(accounts, contacts, **kw):
    return [p for p in match([loc(**kw)], accounts, contacts) if p.kind == "contact"]


def test_new_administrator_replaces_only_the_old_administrator():
    (p,) = contact_proposals([acct("a")], [person("1", "Old One"), person("2", "Nurse", "Director of Nursing")])
    assert p.changes["contact"]["name"] == "Pat Admin"
    assert [c["contact_id"] for c in p.changes["deactivate"]] == ["1"]


@pytest.mark.parametrize("accounts,contacts", [
    ([acct("a")], [person("1", "Pat Admin", "Director of Nursing")]),  # already a contact
    ([acct("a", zip="99999")], []),                                    # address not fully confirmed
    ([acct("a", parent=OTHER, rev=5, ar=5)], []),                      # CHOW pending
])
def test_no_contact_proposal(accounts, contacts):
    assert contact_proposals(accounts, contacts) == []


def build(tmp_path, contacts):
    conn = store.connect(str(tmp_path / "t.db"))
    run(conn, [loc(url="u")], PARENTS + [acct("a")], contacts, "1")
    store.decide(conn, 1, "approved")
    return conn, ContactCRM(PARENTS + [acct("a")], contacts)


@pytest.mark.parametrize("method,mode", [(None, None), ("POST", "lost"), ("PATCH", "500")])
def test_apply_and_retry_leave_one_active_administrator(tmp_path, method, mode):
    conn, crm = build(tmp_path, [person("1", "Old One")])
    if method:
        crm.fail = {method: mode}
        assert applier.apply(conn, crm, 1)[0] == "failed"
        crm.fail = {}
    assert applier.apply(conn, crm, 1)[0] == "applied"
    assert [c["name"] for c in crm.contacts if c["is_active"]] == ["Pat Admin"]
    assert len(crm.contacts) == 2
    assert len(store.contacts_by_account(conn)["a"]) == 2


def test_contacts_changed_since_review_are_not_written(tmp_path):
    conn, crm = build(tmp_path, [person("1", "Old One")])
    crm.contacts.append(person("9", "Someone New"))
    assert applier.apply(conn, crm, 1)[0] == "stale" and crm.writes == []
