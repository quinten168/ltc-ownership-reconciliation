"""SQLite store: website scrapes, latest CRM pull, proposals/decisions and saved links.

Never talks to the CRM. Empty CRM strings are stored as NULL.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone

from . import normalize as n
from .matcher import NEW, Proposal

DEFAULT_DB = "data/reconciler.db"

CRM_FIELDS = ("name", "parent_id", "parent_name", "billing_street", "billing_city", "billing_state", "billing_zip",
              "care_type", "status", "phone", "lifetime_revenue", "outstanding_ar", "chow_current_account",
              "duplicate_of_account", "note", "created_by_candidate")

SCHEMA = """
CREATE TABLE IF NOT EXISTS website_locations (
  run_id TEXT NOT NULL, slug TEXT NOT NULL, url TEXT NOT NULL, name TEXT NOT NULL,
  street TEXT, city TEXT, state TEXT, zip TEXT, care_offerings TEXT, administrator TEXT, phone TEXT,
  found_via TEXT, name_norm TEXT, street_norm TEXT, phone_norm TEXT, addr_key TEXT, scraped_at TEXT NOT NULL,
  PRIMARY KEY (run_id, slug)
);
CREATE TABLE IF NOT EXISTS crm_accounts (
  account_id TEXT PRIMARY KEY, name TEXT NOT NULL, parent_id TEXT, parent_name TEXT,
  billing_street TEXT, billing_city TEXT, billing_state TEXT, billing_zip TEXT, care_type TEXT,
  status TEXT NOT NULL, phone TEXT, lifetime_revenue REAL, outstanding_ar REAL,
  chow_current_account TEXT, duplicate_of_account TEXT, note TEXT, created_by_candidate INTEGER,
  crm_updated_at TEXT, raw_json TEXT NOT NULL, name_norm TEXT, street_norm TEXT, phone_norm TEXT, addr_key TEXT,
  state_hash TEXT NOT NULL, fetched_run_id TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT NOT NULL UNIQUE, run_id TEXT NOT NULL,
  type TEXT NOT NULL, website_slug TEXT, account_id TEXT, proposed_change TEXT NOT NULL,
  edited_change TEXT, sop_path TEXT, evidence TEXT NOT NULL, base_state_hash TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','approved','rejected','applied','failed','stale')),
  decided_at TEXT, reviewer_note TEXT, applied_at TEXT, result_json TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proposals_status ON proposals(status);
CREATE TABLE IF NOT EXISTS write_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id INTEGER NOT NULL, step TEXT NOT NULL, method TEXT NOT NULL,
  account_id TEXT, request TEXT NOT NULL, status_code INTEGER, response TEXT, ok INTEGER, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS crm_contacts (
  contact_id TEXT PRIMARY KEY, account_id TEXT, name TEXT, title TEXT, is_active INTEGER
);
CREATE TABLE IF NOT EXISTS location_links (
  website_slug TEXT PRIMARY KEY, account_id TEXT NOT NULL, decided_at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str = DEFAULT_DB) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)  # a fresh checkout has no data/
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _null(value):
    return None if value == "" else value


def state_hash(account: dict) -> str:
    payload = [_null(account.get(k)) for k in CRM_FIELDS]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def save_locations(conn, run_id: str, locations: list[dict]) -> None:
    for l in locations:
        conn.execute(
            "INSERT OR REPLACE INTO website_locations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, l["slug"], l["url"], l["name"], l["address"], l["city"], l["state"], l["zip"],
             json.dumps(l["care_offerings"]), l.get("administrator"), l.get("phone"),
             json.dumps(l.get("sources", [])), n.name(l["name"]), n.street(l["address"]), n.phone(l.get("phone")),
             f"{n.street(l['address'])}|{n.zip5(l['zip'])}", now()))


def last_location_count(conn) -> int:
    row = conn.execute("SELECT COUNT(*) c FROM website_locations WHERE run_id = "
                       "(SELECT MAX(run_id) FROM website_locations)").fetchone()
    return row["c"]


def replace_accounts(conn, run_id: str, accounts: list[dict]) -> None:
    """The table mirrors the latest pull only."""
    conn.execute("DELETE FROM crm_accounts")
    for a in accounts:
        conn.execute(
            f"INSERT INTO crm_accounts VALUES ({','.join('?' * 26)})",
            (a["account_id"], *(_null(a.get(k)) for k in CRM_FIELDS), a.get("updated_at"), json.dumps(a),
             n.name(a["name"]), n.street(a["billing_street"]), n.phone(a.get("phone")),
             f"{n.street(a['billing_street'])}|{n.zip5(a['billing_zip'])}", state_hash(a), run_id, now()))


def upsert_account(conn, account: dict) -> None:
    """Refresh one mirrored account after a write."""
    a = account
    conn.execute(
        f"INSERT OR REPLACE INTO crm_accounts VALUES ({','.join('?' * 26)})",
        (a["account_id"], *(_null(a.get(k)) for k in CRM_FIELDS), a.get("updated_at"), json.dumps(a),
         n.name(a["name"]), n.street(a["billing_street"]), n.phone(a.get("phone")),
         f"{n.street(a['billing_street'])}|{n.zip5(a['billing_zip'])}", state_hash(a), "apply", now()))


def log_write(conn, proposal_id: int, step: str, method: str, account_id: str | None, request: dict) -> int:
    """Record a write before it is sent; committed so it survives a crash."""
    cur = conn.execute(
        "INSERT INTO write_log (proposal_id, step, method, account_id, request, created_at) VALUES (?,?,?,?,?,?)",
        (proposal_id, step, method, account_id, json.dumps(request), now()))
    conn.commit()
    return cur.lastrowid


def log_result(conn, log_id: int, status_code: int | None, response, ok: bool, account_id: str | None = None) -> None:
    conn.execute("UPDATE write_log SET status_code=?, response=?, ok=?, account_id=COALESCE(?, account_id) WHERE id=?",
                 (status_code, json.dumps(response), int(ok), account_id, log_id))
    conn.commit()


def writes_for(conn, proposal_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM write_log WHERE proposal_id=? ORDER BY id", (proposal_id,)).fetchall()


def set_result(conn, proposal_id: int, status: str, result: dict) -> None:
    """Applier outcome: applied, failed, or stale (account changed, nothing written)."""
    conn.execute("UPDATE proposals SET status=?, applied_at=?, result_json=? WHERE id=?",
                 (status, now() if status == "applied" else None, json.dumps(result), proposal_id))
    conn.commit()


def replace_contacts(conn, contacts: list[dict], account_id: str | None = None) -> None:
    """Mirror the latest pull: all contacts, or one account's after a write."""
    if account_id:
        conn.execute("DELETE FROM crm_contacts WHERE account_id=?", (account_id,))
    else:
        conn.execute("DELETE FROM crm_contacts")
    for c in contacts:
        conn.execute("INSERT OR REPLACE INTO crm_contacts VALUES (?,?,?,?,?)",
                     (c["contact_id"], c["account_id"], c["name"], c.get("title"), int(c.get("is_active", True))))


def contacts_by_account(conn) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in conn.execute("SELECT * FROM crm_contacts ORDER BY is_active DESC, title, name"):
        out.setdefault(r["account_id"], []).append(dict(r))
    return out


def get_links(conn) -> dict[str, str]:
    return {r["website_slug"]: r["account_id"] for r in conn.execute("SELECT * FROM location_links")}


def save_link(conn, slug: str, account_id: str) -> None:
    conn.execute("INSERT OR REPLACE INTO location_links VALUES (?,?,?)", (slug, account_id, now()))


def sync_proposals(conn, run_id: str, proposals: list[Proposal]) -> dict[str, int]:
    """Insert new fingerprints only. Decided rows are never touched.

    A pending row that is no longer proposed becomes 'stale'; 'stale' is not a decision, so it comes back
    to 'pending' if proposed again.
    """
    hashes = {r["account_id"]: r["state_hash"] for r in conn.execute("SELECT account_id, state_hash FROM crm_accounts")}
    existing = {r["fingerprint"]: r["status"] for r in conn.execute("SELECT fingerprint, status FROM proposals")}
    counts = {"new": 0, "pending": 0, "already_decided": 0, "stale": 0}
    current = set()
    for p in proposals:
        fp = p.fingerprint
        current.add(fp)
        change = dict(p.changes)
        if p.candidates:
            change["candidates"] = p.candidates
        evidence = json.dumps({**p.evidence, "confidence": p.confidence, "reason": p.reason})
        base = None if p.kind == "contact" else hashes.get(p.account_id)
        if fp not in existing:
            conn.execute(
                "INSERT INTO proposals (fingerprint, run_id, type, website_slug, account_id, proposed_change, "
                "sop_path, evidence, base_state_hash, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (fp, run_id, p.kind, p.website_slug, p.account_id, json.dumps(change), p.sop_path, evidence, base, now()))
            existing[fp] = "pending"
            counts["new"] += 1
        elif existing[fp] in ("pending", "stale"):
            # refresh so the reviewer sees current values
            conn.execute("UPDATE proposals SET status='pending', proposed_change=?, sop_path=?, evidence=?, "
                         "base_state_hash=?, edited_change=NULL, decided_at=NULL, reviewer_note=NULL, result_json=NULL "
                         "WHERE fingerprint=?", (json.dumps(change), p.sop_path, evidence, base, fp))
            counts["pending"] += 1
        else:
            counts["already_decided"] += 1
    for fp, status in existing.items():
        if status == "pending" and fp not in current:
            conn.execute("UPDATE proposals SET status='stale' WHERE fingerprint=?", (fp,))
            counts["stale"] += 1
    return counts


def list_proposals(conn, status: str = "pending") -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM proposals WHERE status=? ORDER BY id", (status,)).fetchall()


def decide(conn, proposal_id: int, status: str, reviewer_note: str = "", edited_change: dict | None = None) -> None:
    """Record approve / reject on a pending proposal."""
    if status not in ("approved", "rejected"):
        raise ValueError(f"not a reviewer decision: {status}")
    cur = conn.execute(
        "UPDATE proposals SET status=?, decided_at=?, reviewer_note=?, edited_change=? WHERE id=? AND status='pending'",
        (status, now(), reviewer_note, json.dumps(edited_change) if edited_change else None, proposal_id))
    if cur.rowcount != 1:
        raise ValueError(f"proposal {proposal_id} is not pending")
    conn.commit()


def resolve_choice(conn, proposal_id: int, account_id: str) -> None:
    """Reviewer picks the account for a needs_choice proposal (or NEW). No CRM write; the next run proposes."""
    row = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
    if row is None or row["type"] != "needs_choice" or not row["website_slug"]:
        raise ValueError(f"proposal {proposal_id} is not a location choice")
    if account_id != NEW and account_id not in json.loads(row["proposed_change"])["candidates"]:
        raise ValueError(f"{account_id} is not a candidate")
    decide(conn, proposal_id, "approved", edited_change={"account_id": account_id})
    save_link(conn, row["website_slug"], account_id)
    conn.commit()
