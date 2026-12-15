import pytest

from reconciler import store
from reconciler.pipeline import run
from test_matcher import OTHER, acct, loc


def L(**kw):
    return loc(url="u", administrator="", **kw)  # contact proposals are tested in test_contacts.py


@pytest.fixture
def conn():
    return store.connect(":memory:")


def statuses(conn):
    return [r["status"] for r in conn.execute("SELECT status FROM proposals ORDER BY id")]


def test_rerun_adds_nothing(conn):
    accounts = [acct("a", parent=OTHER)]
    assert run(conn, [L()], accounts, [], "1")["new"] == 1
    assert run(conn, [L()], accounts, [], "2")["new"] == 0
    assert statuses(conn) == ["pending"]


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_decided_is_never_reproposed(conn, decision):
    accounts = [acct("a", parent=OTHER)]
    run(conn, [L()], accounts, [], "1")
    store.decide(conn, 1, decision)
    counts = run(conn, [L()], accounts, [], "2")
    assert counts["new"] == 0 and counts["already_decided"] == 1
    assert statuses(conn) == [decision]


def test_obsolete_pending_goes_stale_and_can_return(conn):
    run(conn, [L()], [acct("a", parent=OTHER)], [], "1")
    run(conn, [L()], [acct("a")], [], "2")  # fixed outside the app
    assert statuses(conn) == ["stale"]
    with pytest.raises(ValueError):
        store.decide(conn, 1, "approved")
    run(conn, [L()], [acct("a", parent=OTHER)], [], "3")
    assert statuses(conn) == ["pending"]


def test_pending_refreshes_when_account_changes(conn):
    run(conn, [L()], [acct("a", parent=OTHER)], [], "1")
    before = store.list_proposals(conn)[0]["base_state_hash"]
    run(conn, [L()], [acct("a", parent=OTHER, rev=5)], [], "2")
    (row,) = store.list_proposals(conn)
    assert row["base_state_hash"] != before


def test_choice_is_saved_and_used_next_run(conn):
    accounts = [acct("a", parent=OTHER), acct("b", parent="")]
    run(conn, [L()], accounts, [], "1")
    store.resolve_choice(conn, 1, "b")
    assert store.get_links(conn) == {"x": "b"}
    assert run(conn, [L()], accounts, [], "2")["new"] == 2  # fix b, mark a duplicate
    assert {(r["type"], r["account_id"]) for r in store.list_proposals(conn)} == {("fix_account", "b"), ("duplicate", "a")}


def test_small_or_broken_scrape_is_refused(conn):
    run(conn, [L(slug=str(i), address=f"{i} Main St") for i in range(10)], [], [], "1")
    with pytest.raises(RuntimeError):
        run(conn, [L()], [], [], "2")
    with pytest.raises(RuntimeError):
        run(conn, [], [], [], "3")


def test_empty_crm_strings_are_null(conn):
    run(conn, [L()], [acct("a")], [], "1")
    row = conn.execute("SELECT * FROM crm_accounts").fetchone()
    assert row["chow_current_account"] is None and row["note"] is None
