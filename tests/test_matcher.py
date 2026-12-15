import pytest

from reconciler.matcher import BELLHAVEN_ID, NEW, match

OTHER = "OTHERPARENT"


def loc(slug="x", name="Bellhaven of X", address="1 Main St", zip="11111", **kw):
    return {"slug": slug, "name": name, "address": address, "city": "X", "state": "OH", "zip": zip,
            "care_offerings": ["Assisted Living"], "administrator": "Pat Admin", "phone": "(111) 222-3333", **kw}


def acct(id, name="Bellhaven of X", parent=BELLHAVEN_ID, street="1 Main Street", zip="11111", rev=0, ar=0, **kw):
    return {"account_id": id, "name": name, "parent_id": parent, "parent_name": "p" if parent else "",
            "billing_street": street, "billing_city": "X", "billing_state": "OH", "billing_zip": zip,
            "care_type": "Assisted Living", "status": "Active", "phone": "", "lifetime_revenue": rev,
            "outstanding_ar": ar, "chow_current_account": "", "duplicate_of_account": "", "note": "", **kw}


def test_clean_match_proposes_nothing():
    assert match([loc()], [acct("a")]) == []


@pytest.mark.parametrize("rev,ar,path", [(100, 10, "chow"), (100, 0, "reparent"), (0, 10, "reparent"),
                                         (0, 0, "reparent"), (None, None, "reparent")])
def test_sop_branches(rev, ar, path):
    (p,) = match([loc()], [acct("a", parent=OTHER, rev=rev, ar=ar)])
    assert p.sop_path == path
    if path == "chow":
        # nothing changes on the old account: the only content is the new account
        assert set(p.changes) == {"create"} and p.changes["create"]["parent_id"] == BELLHAVEN_ID
    else:
        assert p.changes["parent_id"] == BELLHAVEN_ID


def test_chow_old_account_is_not_edited_even_when_name_differs():
    (p,) = match([loc()], [acct("a", name="Old Name", parent=OTHER, rev=1, ar=1)])
    assert set(p.changes) == {"create"}


def test_other_operator_at_address_is_duplicate():
    (p,) = match([loc()], [acct("a"), acct("b", name="Harbor X", parent=OTHER)])
    assert (p.kind, p.account_id, p.changes["duplicate_of_account"], p.changes["status"]) == \
        ("duplicate", "b", "a", "Inactive")
    assert "a" in p.changes["note"] and "b" in p.changes["survivor_note"]


def test_duplicate_with_revenue_and_ar_only_needs_review():
    (p,) = match([loc()], [acct("a"), acct("b", parent=OTHER, rev=5, ar=5)])
    assert p.changes["status"] == "Needs Review" and "duplicate_of_account" not in p.changes


def test_contact_breaks_tie_between_bellhaven_accounts():
    contacts = [{"account_id": "b", "name": "Pat Admin"}]
    (p,) = match([loc()], [acct("a"), acct("b")], contacts)
    assert p.kind == "duplicate" and p.account_id == "a" and p.changes["duplicate_of_account"] == "b"


def test_no_bellhaven_account_needs_choice_then_saved_link_wins():
    accounts = [acct("a", parent=OTHER), acct("b", parent="")]
    (p,) = match([loc()], accounts)
    assert p.kind == "needs_choice" and sorted(p.candidates) == ["a", "b"]
    out = {(q.kind, q.account_id) for q in match([loc()], accounts, links={"x": "b"})}
    assert out == {("fix_account", "b"), ("duplicate", "a")}


def test_zip_and_street_fallbacks():
    (p,) = match([loc()], [acct("a", zip="99999")])
    assert p.changes["billing_zip"] == "11111" and p.confidence == "medium"
    (p,) = match([loc()], [acct("a", street="PO Box 5")])
    assert p.changes["billing_street"] == "1 Main St" and p.confidence == "medium"


def test_weak_clue_needs_choice_and_new_choice_creates():
    accounts = [acct("a", name="Something", parent=OTHER, street="9 Elm St")]
    (p,) = match([loc()], accounts)
    assert p.kind == "needs_choice"
    (p,) = match([loc()], accounts, links={"x": NEW})
    assert p.kind == "create_account"


def test_nothing_found_creates():
    (p,) = match([loc()], [])
    assert p.kind == "create_account" and p.changes["create"]["billing_street"] == "1 Main St"


def test_orphan_needs_review_and_chow_to_existing():
    (p,) = match([], [acct("a")])
    assert p.kind == "orphan" and p.changes["status"] == "Needs Review" and "parent_id" not in p.changes
    (p,) = match([], [acct("a", rev=5, ar=5), acct("m", parent=OTHER)])
    assert p.sop_path == "chow" and p.changes == {"chow_current_account": "m"}


def test_chowed_and_duplicated_accounts_are_ignored():
    accounts = [acct("old", parent=OTHER, chow_current_account="new"), acct("new"),
                acct("dup", duplicate_of_account="new")]
    assert match([loc()], accounts) == []


def test_fingerprint_stable_and_ignores_note_text():
    a = match([loc()], [acct("a", parent=OTHER)])[0]
    b = match([loc()], [acct("a", parent=OTHER, note="someone typed this")])[0]
    assert a.fingerprint == b.fingerprint
