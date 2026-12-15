from reconciler import normalize as n


def test_street_variants():
    assert n.street("1125 Logan Boulevard") == n.street("1125 Logan Blvd")
    assert n.street("3313 Wilmington Pk") == n.street("3313 Wilmington Pike")
    assert n.street("4850 Northwest Sylvania Avenue") == n.street("4850 NW Sylvania Ave")
    assert n.street("199 Barks Road West") == n.street("199 Barks Rd W")


def test_name_and_care():
    assert n.name("The Arbors at Bellhaven - Dayton") == n.name("Arbors at Bellhaven Dayton")
    assert n.name("Rehab & Nursing") == n.name("Rehab and Nursing")
    assert n.name("Bellhaven of X") != n.name("Bellhaven at X")
    assert n.care_types(["Memory Support", "Short-Term Rehabilitation & Nursing"]) == ["Memory Care", "Skilled Nursing"]
