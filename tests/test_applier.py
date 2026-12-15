import copy
import re

import pytest

from reconciler import applier, store
from reconciler.pipeline import run
from reconciler.review.app import create_app
from reconciler.matcher import BELLHAVEN_ID
from test_matcher import OTHER, acct, loc
from test_review import PARENTS


class FakeCRM:
    def __init__(self, accounts):
        self.accounts = {a["account_id"]: copy.deepcopy(a) for a in accounts}
        self.writes = []
        self.fail = {}  # method -> "500" or "lost"

    def get_account(self, account_id):
        return copy.deepcopy(self.accounts[account_id])

    def list_accounts(self, parent_id):
        return [copy.deepcopy(a) for a in self.accounts.values() if a["parent_id"] == parent_id]

    def create_account(self, fields):
        if self.fail.get("POST") == "500":
            return 500, {"detail": "boom"}
        new_id = f"new{len(self.accounts)}"
        self.accounts[new_id] = {**acct(new_id), **fields, "account_id": new_id}
        self.writes.append(("POST", new_id, fields))
        if self.fail.get("POST") == "lost":
            raise TimeoutError("no answer")
        return 201, self.get_account(new_id)

    def update_account(self, account_id, fields):
        if self.fail.get("PATCH") == "500":
            return 500, {"detail": "boom"}
        if self.fail.get("PATCH") != "ignored":
            self.accounts[account_id].update(fields)
        self.writes.append(("PATCH", account_id, fields))
        return 200, self.get_account(account_id)


def setup(tmp_path, accounts, approve=True):
    conn = store.connect(str(tmp_path / "t.db"))
    run(conn, [loc(url="u")], PARENTS + accounts, [], "1")
    if approve:
        for row in store.list_proposals(conn):
            store.decide(conn, row["id"], "approved")
    return conn, FakeCRM(PARENTS + accounts)


def status(conn, pid=1):
    return conn.execute("SELECT status FROM proposals WHERE id=?", (pid,)).fetchone()["status"]


def test_reparent_patches_the_account_once(tmp_path):
    conn, crm = setup(tmp_path, [acct("a", parent=OTHER)])
    assert applier.apply(conn, crm, 1)[0] == "applied"
    assert crm.accounts["a"]["parent_id"] == BELLHAVEN_ID and len(crm.writes) == 1
    assert store.get_links(conn) == {"x": "a"}
    with pytest.raises(ValueError):
        applier.apply(conn, crm, 1)


def test_chow_creates_then_only_points_the_old_account(tmp_path):
    old = acct("a", parent=OTHER, rev=5, ar=5)
    conn, crm = setup(tmp_path, [old])
    assert applier.apply(conn, crm, 1)[0] == "applied"
    new_id = crm.writes[0][1]
    assert crm.accounts[new_id]["parent_id"] == BELLHAVEN_ID
    assert crm.writes[1] == ("PATCH", "a", {"chow_current_account": new_id})
    assert crm.accounts["a"] == {**old, "chow_current_account": new_id}
    assert store.get_links(conn) == {"x": new_id}


@pytest.mark.parametrize("method,mode", [("PATCH", "500"), ("POST", "lost"), ("POST", "500")])
def test_retry_never_creates_a_second_account(tmp_path, method, mode):
    conn, crm = setup(tmp_path, [acct("a", parent=OTHER, rev=5, ar=5)])
    crm.fail = {method: mode}
    assert applier.apply(conn, crm, 1)[0] == "failed"
    crm.fail = {}
    assert applier.apply(conn, crm, 1)[0] == "applied"
    assert len([w for w in crm.writes if w[0] == "POST"]) == 1
    assert crm.accounts["a"]["chow_current_account"] == crm.writes[0][1]


def test_changed_account_is_not_written_and_returns_for_review(tmp_path):
    conn, crm = setup(tmp_path, [acct("a", parent=OTHER)])
    crm.accounts["a"]["outstanding_ar"] = 9
    assert applier.apply(conn, crm, 1)[0] == "stale" and crm.writes == []
    run(conn, [loc(url="u")], list(crm.accounts.values()), [], "2")
    row = conn.execute("SELECT * FROM proposals WHERE id=1").fetchone()
    assert row["status"] == "pending" and row["decided_at"] is None


def test_unapproved_proposals_are_refused(tmp_path):
    conn, crm = setup(tmp_path, [acct("a", parent=OTHER)], approve=False)
    with pytest.raises(ValueError):
        applier.apply(conn, crm, 1)
    store.decide(conn, 1, "rejected")
    with pytest.raises(ValueError):
        applier.apply(conn, crm, 1)
    assert crm.writes == []


def test_two_duplicates_both_stay_in_the_survivor_note(tmp_path):
    conn, crm = setup(tmp_path, [acct("a"), acct("b", parent=OTHER), acct("c", parent="")])
    ids = [r["id"] for r in store.list_proposals(conn, "approved") if r["type"] == "duplicate"]
    assert len(ids) == 2
    for pid in ids:
        assert applier.apply(conn, crm, pid)[0] == "applied"
    assert "b (" in crm.accounts["a"]["note"] and "c (" in crm.accounts["a"]["note"]
    assert crm.accounts["b"]["status"] == "Inactive" and crm.accounts["b"]["duplicate_of_account"] == "a"


def test_silently_ignored_field_is_a_failure(tmp_path):
    conn, crm = setup(tmp_path, [acct("a", parent=OTHER)])
    crm.fail = {"PATCH": "ignored"}
    result, message = applier.apply(conn, crm, 1)
    assert result == "failed" and "parent_id" in message


def test_unfinished_approval_can_be_retried_and_applied_shows_as_approved(tmp_path):
    conn, crm = setup(tmp_path, [acct("a", parent=OTHER)])  # approved, never written
    client = create_app(str(tmp_path / "t.db"), client_factory=lambda: crm).test_client()
    assert "Bellhaven" in client.get("/?tab=failed").text
    token = re.search(r'name="csrf" value="(\w+)"', client.get("/").text).group(1)
    client.post("/proposals/1/retry", data={"csrf": token, "confirm": "1"})
    assert status(conn) == "applied"
    assert 'href="/proposals/1"' in client.get("/?tab=approved").text


def test_approve_and_retry_in_the_app_write_through_the_applier(tmp_path):
    conn, crm = setup(tmp_path, [acct("a", parent=OTHER)], approve=False)
    client = create_app(str(tmp_path / "t.db"), client_factory=lambda: crm).test_client()
    token = re.search(r'name="csrf" value="(\w+)"', client.get("/").text).group(1)
    post = lambda url: client.post(url, data={"csrf": token, "confirm": "1"})
    assert crm.writes == []
    crm.fail = {"PATCH": "500"}
    post("/proposals/1/approve")
    assert status(conn) == "failed" and "Retry" in client.get("/proposals/1").text
    crm.fail = {}
    post("/proposals/1/retry")
    page = client.get("/proposals/1").text
    assert status(conn) == "applied" and "CRM write log" in page and "Run the pipeline" not in page
