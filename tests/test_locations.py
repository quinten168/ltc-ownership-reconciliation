from reconciler import store
from reconciler.pipeline import run
from reconciler.review.app import CATEGORIES, classify, create_app
from test_matcher import OTHER, acct, loc
from test_review import PARENTS


def test_every_location_lands_in_one_category(tmp_path):
    path = str(tmp_path / "t.db")
    conn = store.connect(path)
    locs = [loc(slug="ok", name="Bellhaven of OK", url="u"),
            loc(slug="fix", name="Bellhaven of Fix", address="2 Main St", url="u"),
            loc(slug="new", name="Bellhaven of New", address="3 Main St", url="u")]
    accounts = [acct("a", name="Bellhaven of OK", street="1 Main St"),
                acct("b", name="Old Name", street="2 Main St", parent=OTHER)]
    run(conn, locs, PARENTS + accounts, [], "1")
    rows = classify(conn, lambda p: p["status"])
    by = {r["name"]: r for r in rows}
    assert by["Bellhaven of OK"]["category"] == CATEGORIES[0]
    assert by["Bellhaven of Fix"]["category"] == CATEGORIES[1] and by["Bellhaven of Fix"]["changes"]
    assert by["Bellhaven of New"]["category"] == CATEGORIES[2]
    assert len(rows) == 3

    page = create_app(path).test_client().get("/locations")
    assert page.status_code == 200 and "Bellhaven of OK" in page.text and "All 3 website locations" in page.text
    assert 'data-category="Match needing a fix"' in page.text and 'id="f-state"' in page.text
