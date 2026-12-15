import json
import re

import pytest

from reconciler import store
from reconciler.matcher import BELLHAVEN_ID
from reconciler.pipeline import run
from reconciler.review.app import create_app
from reconciler.review.edits import EditError, apply_edit
from test_matcher import OTHER, acct, loc

PARENTS = [acct(BELLHAVEN_ID, name="Bellhaven (Parent Account)", parent="", street="", zip=""),
           acct(OTHER, name="Other (Parent Account)", parent="", street="", zip="")]
BY_ID = {a["account_id"]: a for a in PARENTS}


def build(tmp_path, accounts):
    path = str(tmp_path / "t.db")
    conn = store.connect(path)
    run(conn, [loc(url="u")], PARENTS + accounts, [], "1")
    client = create_app(path, refresh=lambda c: ("2", {"new": 0, "stale": 0})).test_client()
    token = re.search(r'name="csrf" value="(\w+)"', client.get("/").text).group(1)
    return conn, client, lambda url, **data: client.post(url, data={"csrf": token, **data})


def row(conn, pid=1):
    return conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()


def test_pages_render(tmp_path):
    _, client, post = build(tmp_path, [acct("a", parent=OTHER, rev=5, ar=5)])
    assert "Change of ownership" in client.get("/").text
    assert "SOP check" in client.get("/proposals/1").text
    assert post("/pipeline").status_code == 302


@pytest.mark.parametrize("action,status", [("approve", "approved"), ("reject", "rejected")])
def test_decide_once(tmp_path, action, status):
    conn, _, post = build(tmp_path, [acct("a", parent=OTHER)])
    post(f"/proposals/1/{action}", confirm="1")
    assert row(conn)["status"] == status
    post("/proposals/1/reject", confirm="1")
    assert row(conn)["status"] == status


def test_post_without_token_or_from_other_host_is_refused(tmp_path):
    conn, client, _ = build(tmp_path, [acct("a", parent=OTHER)])
    assert client.post("/proposals/1/approve").status_code == 400
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403
    assert row(conn)["status"] == "pending"


def test_edit_previews_then_approves_and_ignores_locked_fields(tmp_path):
    conn, _, post = build(tmp_path, [acct("a", parent=OTHER)])
    data = {"name": "Typed Name", "lifetime_revenue": "999", "account_id": "zzz"}
    assert "Confirm your edit" in post("/proposals/1/edit", **data).text
    assert row(conn)["status"] == "pending"
    post("/proposals/1/edit", confirm="1", **data)
    r = row(conn)
    edited = json.loads(r["edited_change"])
    assert r["status"] == "approved" and edited["name"] == "Typed Name"
    assert not {"lifetime_revenue", "account_id"} & set(edited)
    assert "name" not in json.loads(r["proposed_change"])  # original kept


def test_choice(tmp_path):
    conn, client, post = build(tmp_path, [acct("a", parent=OTHER), acct("b", parent="")])
    assert "Which account" in client.get("/proposals/1").text
    assert post("/proposals/1/approve").status_code == 409
    post("/proposals/1/choose", account_id="b", confirm="1")
    assert store.get_links(conn) == {"x": "b"}


def test_outdated_proposal_cannot_be_approved(tmp_path):
    conn, _, post = build(tmp_path, [acct("a", parent=OTHER)])
    conn.execute("UPDATE crm_accounts SET state_hash='changed' WHERE account_id='a'")
    conn.commit()
    assert post("/proposals/1/approve").status_code == 409


def test_editing_parent_with_revenue_and_ar_switches_to_chow():
    account = acct("a", rev=5, ar=5)  # under Bellhaven
    edited, path = apply_edit({"name": "N"}, None, account, {"parent_id": OTHER}, {**BY_ID, "a": account})
    assert path == "chow" and set(edited) == {"create"} and edited["create"]["parent_id"] == OTHER
    free = acct("a", rev=5)
    edited, path = apply_edit({"name": "N"}, None, free, {"parent_id": OTHER}, {**BY_ID, "a": free})
    assert path == "reparent" and edited["parent_id"] == OTHER


@pytest.mark.parametrize("form", [{"status": "Gone"}, {"parent_id": "nope"}, {"duplicate_of_account": "a"},
                                  {"chow_current_account": "nope"}, {"name": ""}])
def test_invalid_edits(form):
    account = acct("a")
    with pytest.raises(EditError):
        apply_edit({"status": "Inactive"}, None, account, form, {**BY_ID, "a": account})


def test_chow_orphan_only_edits_the_pointer():
    account = acct("a", rev=5, ar=5)
    others = {**BY_ID, "a": account, "m": acct("m", parent=OTHER), "k": acct("k", parent=OTHER)}
    edited, path = apply_edit({"chow_current_account": "m"}, "chow", account,
                              {"chow_current_account": "k", "name": "ignored"}, others)
    assert edited == {"chow_current_account": "k"} and path == "chow"


@pytest.mark.parametrize("url,data", [("approve", {}), ("reject", {"reviewer_note": "why"})])
def test_first_click_only_asks(tmp_path, url, data):
    conn, _, post = build(tmp_path, [acct("a", parent=OTHER)])
    page = post(f"/proposals/1/{url}", **data).text
    assert "this" in page and 'name="confirm"' in page
    assert row(conn)["status"] == "pending"


def test_first_click_on_choice_saves_nothing(tmp_path):
    conn, _, post = build(tmp_path, [acct("a", parent=OTHER), acct("b", parent="")])
    assert "Save this choice?" in post("/proposals/1/choose", account_id="b").text
    assert store.get_links(conn) == {} and row(conn)["status"] == "pending"
