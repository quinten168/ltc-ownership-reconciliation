"""Scrape every Bellhaven community from the public website.

Sources (union, de-duplicated by slug):
  1. /communities?page=N   - paginated directory (follows the "Next" link)
  2. homepage "New this year" notice - links to communities missing from the directory
  3. each community's detail page - address, care offerings, administrator, phone
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://analyst-assessment-production.up.railway.app"
USER_AGENT = "ltc-ownership-reconciliation/0.1"


@dataclass
class Location:
    slug: str
    url: str
    name: str
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    care_offerings: list[str] = field(default_factory=list)
    administrator: str = ""
    phone: str = ""
    sources: list[str] = field(default_factory=list)  # where we found it


def _get(session: requests.Session, url: str, retries: int = 3) -> str:
    for attempt in range(retries):
        try:
            r = session.get(url, timeout=20)
            r.raise_for_status()
            return r.text
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("unreachable")


def _slug(href: str) -> str:
    return href.rstrip("/").rsplit("/", 1)[-1]


def parse_directory(html: str, base: str = BASE_URL) -> tuple[dict[str, str], str | None]:
    """Return ({slug: name}, next_page_url) from one directory page."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, str] = {}
    for a in soup.select(".card h3 a[href]"):
        found[_slug(a["href"])] = a.get_text(strip=True)
    nxt = None
    for a in soup.select(".pager a[href]"):
        if "next" in a.get_text().lower():
            nxt = urljoin(base, a["href"])
    return found, nxt


def parse_homepage_new(html: str) -> dict[str, str]:
    """Links inside the 'New this year' notice (not present in the directory)."""
    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, str] = {}
    for notice in soup.select(".notice"):
        for a in notice.select("a[href*='/communities/']"):
            out[_slug(a["href"])] = a.get_text(strip=True)
    return out


_CITY_STATE_ZIP = re.compile(r"^(?P<city>.+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?$")


def parse_detail(html: str, slug: str, url: str) -> Location:
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    loc = Location(slug=slug, url=url, name=h1.get_text(strip=True) if h1 else slug)
    dl = soup.select_one("dl.detail")
    if not dl:
        return loc
    for dt in dl.find_all("dt"):
        label = dt.get_text(strip=True).lower()
        dd = dt.find_next_sibling("dd")
        if dd is None:
            continue
        if label == "address":
            lines = [s.strip() for s in dd.get_text("\n").split("\n") if s.strip()]
            if lines:
                loc.address = lines[0]
                m = _CITY_STATE_ZIP.match(lines[-1]) if len(lines) > 1 else None
                if m:
                    loc.city, loc.state, loc.zip = m["city"], m["state"], m["zip"]
        elif label.startswith("care"):
            loc.care_offerings = [b.get_text(strip=True) for b in dd.select(".badge")]
        elif label == "administrator":
            loc.administrator = dd.get_text(strip=True)
        elif label == "phone":
            loc.phone = dd.get_text(strip=True)
    return loc


def scrape(base: str = BASE_URL, delay: float = 0.2) -> list[Location]:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT

    names: dict[str, str] = {}
    sources: dict[str, list[str]] = {}

    url: str | None = f"{base}/communities"
    seen_pages: set[str] = set()
    while url and url not in seen_pages:
        seen_pages.add(url)
        found, url = parse_directory(_get(s, url), base)
        for slug, name in found.items():
            names[slug] = name
            sources.setdefault(slug, []).append("directory")
        time.sleep(delay)

    for slug, name in parse_homepage_new(_get(s, base + "/")).items():
        names.setdefault(slug, name)
        sources.setdefault(slug, []).append("homepage_notice")

    locations = []
    for slug in sorted(names):
        detail_url = f"{base}/communities/{slug}"
        loc = parse_detail(_get(s, detail_url), slug, detail_url)
        loc.sources = sources[slug]
        locations.append(loc)
        time.sleep(delay)
    return locations


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("-o", "--output", default="data/website_locations.json")
    args = p.parse_args(argv)
    locs = scrape()
    import os
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    with open(args.output, "w") as f:
        json.dump([asdict(l) for l in locs], f, indent=2)
    incomplete = [l.slug for l in locs if not (l.address and l.city and l.state and l.zip)]
    print(f"scraped {len(locs)} locations -> {args.output}")
    if incomplete:
        print(f"WARNING incomplete address: {incomplete}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
