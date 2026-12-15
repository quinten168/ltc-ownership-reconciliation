"""Run the matcher on the local data files and print what it would propose. No writes to the CRM."""
from __future__ import annotations

import collections
import json
from dataclasses import asdict

from .matcher import match


def main() -> int:
    with open("data/website_locations.json") as f:
        locations = json.load(f)
    with open("data/crm_dump.json") as f:
        crm = json.load(f)
    accounts = {a["account_id"]: a for a in crm["accounts"]}
    proposals = match(locations, crm["accounts"], crm["contacts"])

    print(f"{len(proposals)} proposals: {dict(collections.Counter(p.kind for p in proposals))}")
    for p in sorted(proposals, key=lambda p: (p.kind, p.website_slug or "")):
        target = accounts[p.account_id]["name"] if p.account_id else "-"
        changed = ", ".join(k for k in p.changes if k not in ("note", "survivor_note"))
        extra = f" candidates={[accounts[c]['name'] for c in p.candidates]}" if p.candidates else ""
        print(f"  {p.kind:14} {p.sop_path or '':8} {p.confidence:6} {p.website_slug or '-':48} {target} [{changed}]{extra}")

    with open("data/proposals_preview.json", "w") as f:
        json.dump([{**asdict(p), "fingerprint": p.fingerprint} for p in proposals], f, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
