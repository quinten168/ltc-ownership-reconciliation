# CLAUDE.md

## Project

Take-home exercise: reconcile fictional operator **Bellhaven Senior Living**'s public website listings against a CRM sandbox (~120 accounts, messy: stale, duplicated, mislabeled). Detect ownership/parent-account drift (CHOW) and propose CRM fixes for human review.

Why it matters: ~60% of LTC facilities have a corporate parent; sales approach and contract sign-off depend on the correct `parent_id`. Facilities are constantly acquired, rebranded, split, consolidated.

**Deadline: Dec 18, 2026, 10:34 AM PST.** Submission includes a demo recording (~2 min, shared "anyone with link") and a writeup.

## Endpoints

- Website: https://analyst-assessment-production.up.railway.app
- CRM API base: https://analyst-assessment-production.up.railway.app/api/v1
- API docs: https://analyst-assessment-production.up.railway.app/api/docs
- Auth: `Authorization: Bearer $CRM_TOKEN` on every request. `CRM_TOKEN` and `CRM_BASE_URL` live in `.env` (gitignored); never print or commit them. The token maps to an isolated CRM copy, so experimenting is safe.
- API: `GET /accounts` (filters `q, city, state, zip, street, parent_id`; `page`, `page_size` default 50, `limit` ignored; returns `data, page, page_size, total`), `GET/PATCH /accounts/{id}`, `POST /accounts`, plus `/contacts`.
- Original assignment text: `BRIEF.md`. CRM findings: `docs/crm_exploration.md`. Judgment calls: `docs/decisions.md` (create when first needed).

## Deliverables

1. **Scraper**: every Bellhaven location from the website (name, address, city, state, zip, care offerings).
2. **Matching/classification** of each location to a CRM account:
   - confident match
   - match needing a fix (wrong parent, outdated name, etc.)
   - no CRM account yet
   - CRM accounts under the Bellhaven parent that are no longer on the website
3. **Local review app**: each proposed change shown with evidence; reviewer approves/rejects. Approved changes write to the CRM via API. **Nothing writes without approval.**
4. **Daily schedule config** (cron or GitHub Actions workflow; need not be live). Re-runs must be idempotent: never re-propose already-decided items (persist decisions, key proposals by stable fingerprint).
5. **Corrected CRM end state**: actually run the pipeline and approve the correct proposals so changes land in the CRM copy. Unapproved queue = no credit.
6. **Demo video** (~2 min): show proposals + evidence, approve one, reject one, show the change in the CRM browser.
7. **Writeup** explaining choices (esp. duplicates, status decisions, CHOW handling).

## CRM conventions

- `parent_id` links a facility to its parent account.
- `status` ∈ {`Active`, `Inactive`, `Needs Review`}; plus free-text `note`.
- No merge/delete in the API. Duplicate: set `duplicate_of_account` on the losing copy to the survivor's id and set it `Inactive`.
- Fields relevant to billing: `lifetime_revenue`, `outstanding_ar`, `chow_current_account`.

## SOP (must follow): re-parenting an account

Before moving an account to a different parent, check `lifetime_revenue` and `outstanding_ar`:

- **Revenue history AND outstanding_ar > 0** → do **NOT** change the old account's parent. Leave it exactly as is, **create a new account** for the facility under the correct parent, and set `chow_current_account` on the OLD account to the new account's id.
- **No revenue history OR no outstanding AR** → re-parent the existing account directly.

This is weighted as heavily as the matching itself. Cover it with tests (both branches, plus edge cases: revenue > 0 with AR = 0, revenue = 0 with AR > 0, null values).

## Architecture (fixed, do not redesign)

- `scraper.py`: website -> locations, raw values kept. (done)
- `crm_client.py`: the only module that talks to the CRM (auth, pagination, retries). Writes are never retried automatically.
- `matcher.py`: pure logic, website locations + CRM accounts -> proposals. No DB or API calls.
- `store.py`: SQLite; proposals and status (pending / approved / rejected / applied / failed / stale).
- Review app: Flask + server-rendered HTML. Side-by-side RAW website vs RAW CRM values, highlighted diffs, category, confidence, proposed action, evidence. Normalized values appear only in a details section.
- `applier.py`: the ONLY code path that writes to the CRM. Approved proposals only (the app's Approve and Retry call it). Re-fetches the account and confirms it still matches what the proposal saw before writing; logs every write; reads it back.
- Daily job runs scraper + matcher only; it never runs the applier.
- Diagrams (system flow, CHOW approval sequence): `docs/architecture.md`.

### Hard rules

1. No CRM write without an approved proposal, regardless of confidence.
2. Idempotency: fingerprint = type + website location key + CRM account id + proposed action. Re-runs skip any fingerprint already in the DB in any status.
3. Re-parent SOP (above) is decided when the proposal is generated; evidence shows revenue/AR.
4. Duplicates: `duplicate_of_account` on the loser, status Inactive, explain in `note`.
5. Categories: confident match (no proposal), match needing a fix, website location with no CRM account, Bellhaven-parent CRM account no longer on the website, suspected duplicate.
6. Record judgment calls (thresholds, which duplicate survives) in `docs/decisions.md` with the reason.

### SQLite (six tables; DDL in `store.py`)

- `website_locations`: PK `(run_id, slug)`; raw street/city/state/zip, care_offerings (JSON), administrator, phone, found_via, plus derived `*_norm` and `addr_key`. History kept. `run_id` = run timestamp `YYYYMMDDHHMMSS`.
- `crm_accounts`: PK `account_id`; the 18 CRM fields + `raw_json`, derived `*_norm`, `state_hash`, `fetched_run_id`. Upsert, latest pull only (no CRM history). Empty CRM strings stored as NULL, converted back to `''` on write.
- `proposals`: `fingerprint` UNIQUE, type (fix_account / create_account / orphan / duplicate / needs_choice / contact), website_slug, account_id, proposed_change (JSON), `sop_path` (reparent / chow), evidence (JSON incl. before-values and revenue/AR), `base_state_hash` (stale if the account changed), status, decision and apply fields. Confidence and reason are stored inside `evidence`.
- `crm_contacts`: latest pull of contacts, shown on the review page.
- `location_links`: `website_slug` -> `account_id` (or `NEW`), saved only from reviewer decisions.
- `stale`: a pending proposal that is no longer proposed; it returns to pending if proposed again. Decided rows are never touched.
- `proposals` also has `edited_change` (JSON, nullable): reviewer outcomes are approve, **edit & approve** (any account field editable; original `proposed_change` kept; applier writes `edited_change` when present; validate status enum and parent existence; re-run the SOP check on save if `parent_id` changed), or reject (never writes; fingerprint kept). Failed applies are saved as `status = failed` with the reason in `result_json`; the review app highlights them.
- `write_log`: every CRM write request/response, committed before sending; a retry skips steps that succeeded, so the two-step CHOW write never creates a second account.
- OPEN: SOP inputs (revenue/AR) default to inside `evidence` JSON; dedicated columns is the alternative.

### Working style

Work in phases; finish one, show results, stop for the go-ahead. Done: CRM exploration, normalization, matcher + SOP tests, store, pipeline, review app, applier. Daily workflow (`.github/workflows/daily-reconcile.yml`) and README writeup drafted. Next: user approves proposals and records the demo.

## Guidelines

- LLMs are allowed but not required; the pipeline makes no LLM calls. Matching is deterministic and explainable: normalize names/addresses, address/zip first, name second; record evidence for every proposal. Matching rules (implemented in `matcher.py`) are in `docs/decisions.md`.
- Small, readable code; tests for matcher and SOP logic.
- Keep a dry-run mode; log every write (request + response).

## Commands

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
PYTHONPATH=src .venv/bin/python -m reconciler.scraper   # -> data/website_locations.json
.venv/bin/pytest -q                                        # paths come from pytest.ini
PYTHONPATH=src .venv/bin/python -m reconciler.pipeline    # scrape + CRM pull + match -> data/reconciler.db (CRM read-only)
PYTHONPATH=src .venv/bin/python -m reconciler.preview   # dry run of the matcher -> data/proposals_preview.json
PYTHONPATH=src .venv/bin/python -m reconciler.review.app  # review UI -> http://127.0.0.1:5001 (Approve WRITES to the CRM)
PYTHONPATH=src .venv/bin/python -m reconciler.applier --dry-run  # planned writes for approved proposals; without --dry-run, applies them
.venv/bin/python scripts/export_xlsx.py                    # -> data/review.xlsx
```
CRM pull: `CRMClient().list_accounts()` (reads `.env`); raw dump at `data/crm_dump.json`.

Code lives in `src/reconciler/`. Website quirk: the directory lists 34 communities; the 35th (Bellhaven Meadows of Findlay) is only linked from the homepage "New this year" notice, so the scraper unions both. About page hints at acquired families (Harborview Care Group in 2025, Cedar Trail in 2026): expect non-"Bellhaven"-named locations (e.g. "Amberly Manor").
