from reconciler.scraper import parse_detail, parse_directory, parse_homepage_new

DETAIL = """<h1>Bellhaven Meadows of Findlay</h1><dl class="detail">
<dt>Address</dt><dd>1800 N Blanchard St<br>Findlay, OH 45840</dd>
<dt>Care Offerings</dt><dd><span class="badge">Assisted Living</span><span class="badge">Memory Support</span></dd>
<dt>Phone</dt><dd>(231) 533-2969</dd></dl>"""


def test_detail():
    l = parse_detail(DETAIL, "x", "u")
    assert (l.address, l.city, l.state, l.zip) == ("1800 N Blanchard St", "Findlay", "OH", "45840")
    assert l.care_offerings == ["Assisted Living", "Memory Support"]


def test_directory_and_next():
    html = ('<div class="card"><h3><a href="/communities/a-b">A B</a></h3></div>'
            '<div class="pager"><a href="/communities?page=2">Next &rarr;</a></div>')
    found, nxt = parse_directory(html, "http://h")
    assert found == {"a-b": "A B"} and nxt == "http://h/communities?page=2"


def test_homepage_notice():
    html = '<div class="notice"><a href="/communities/new-one">New One</a></div>'
    assert parse_homepage_new(html) == {"new-one": "New One"}
