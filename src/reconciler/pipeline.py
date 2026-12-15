"""Daily run: scrape -> pull CRM -> match -> store proposals. Read-only against the CRM."""
from __future__ import annotations

import argparse
import sys
from dataclasses import asdict
from datetime import datetime

from . import store
from .crm_client import CRMClient
from .matcher import match
from .scraper import scrape

# A scrape far smaller than the last one means a broken site or parser, not mass divestment.
MIN_SCRAPE_RATIO = 0.8


def run(conn, locations: list[dict], accounts: list[dict], contacts: list[dict], run_id: str) -> dict[str, int]:
    previous = store.last_location_count(conn)
    complete = [l for l in locations if l["address"] and l["city"] and l["state"] and l["zip"]]
    if not complete or len(complete) != len(locations) or len(locations) < previous * MIN_SCRAPE_RATIO:
        raise RuntimeError(f"suspicious scrape: {len(locations)} locations ({len(complete)} with full address), "
                           f"previous run had {previous}; nothing stored")
    with conn:  # one transaction
        store.save_locations(conn, run_id, locations)
        store.replace_accounts(conn, run_id, accounts)
        store.replace_contacts(conn, contacts)
        proposals = match(locations, accounts, contacts, store.get_links(conn))
        return store.sync_proposals(conn, run_id, proposals)


def refresh(conn) -> tuple[str, dict[str, int]]:
    """Scrape, pull the CRM (reads only) and update the proposals."""
    run_id = datetime.now().strftime("%Y%m%d%H%M%S")
    locations = [asdict(l) for l in scrape()]
    crm = CRMClient().dump()
    return run_id, run(conn, locations, crm["accounts"], crm["contacts"], run_id)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", default=store.DEFAULT_DB)
    args = p.parse_args(argv)
    try:
        run_id, counts = refresh(store.connect(args.db))
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"run {run_id}: proposals {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
