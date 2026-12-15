# Architecture

## 1. System flow

```mermaid
flowchart LR
  WEB[Website] --> S1
  CRMR[(CRM)] -->|read| S1

  subgraph STEPS[" "]
    direction LR
    S1["1. Collect"] --> S2["2. Match"] --> S3["3. Review<br/>approve / edit / reject"] --> S4["4. Apply"]
  end

  S4 -->|"write approved changes"| CRMW[(CRM)]
  STEPS <-.->|"every step reads and saves here"| DB[("SQLite<br/>website_locations, crm_accounts, proposals, location_links, write_log")]
```

Steps 1 and 2 run daily on a schedule. Steps 3 and 4 run only when a reviewer acts. Only step 4 writes to the CRM, and only for approved proposals.

| Step | Code | Reads | Saves |
|---|---|---|---|
| 1. Collect | `scraper.py`, `crm_client.py` (read) | website, CRM | `website_locations`, `crm_accounts` |
| 2. Match | `matcher.py` via `pipeline.py` | both tables | new `proposals` (pending); skips any fingerprint already stored, so rejected ones are never proposed again |
| 3. Review | Flask app | pending and failed proposals | decision: approved, rejected, or approved with `edited_change` (the original `proposed_change` is kept; if `parent_id` is edited, the SOP check is re-run on save) |
| 4. Apply | `applier.py` | approved proposals | `applied`, `failed` (error in `result_json`) or `stale` (account changed, nothing written); every write in `write_log` |

## 2. What the applier does

The applier handles one approved proposal. It writes `edited_change` if the reviewer edited it, otherwise `proposed_change`.

```mermaid
flowchart TD
  S[Approved proposal] --> F[Re-fetch account, compare state_hash]
  F --> C{Account changed<br/>since proposal?}
  C -->|Yes| X[stale: no write, back to review]
  C -->|No| T{Proposal type}

  T -->|"fix: fields only<br/>(name, address, status, note)"| U1[PATCH account]
  T -->|"fix: change parent"| M{Revenue > 0<br/>AND AR > 0?}
  M -->|No| U2[PATCH parent_id]
  M -->|Yes| N["POST new account under correct parent<br/>then PATCH old account<br/>chow_current_account = new id"]
  T -->|"create: no CRM account"| P[POST new account]
  T -->|"duplicate"| D["PATCH loser:<br/>duplicate_of_account = survivor id,<br/>status = Inactive, note"]
  T -->|"orphan: not on website"| O["PATCH status + note,<br/>or set a pointer field"]

  U1 --> OK[applied]
  U2 --> OK
  N --> OK
  P --> OK
  D --> OK
  O --> OK
  U1 -.->|API error| ERR[failed + error saved]
  U2 -.-> ERR
  N -.-> ERR
  P -.-> ERR
  D -.-> ERR
  O -.-> ERR
```

A failed proposal has a Retry button. `write_log` records each request before it is sent, so a retry skips steps that succeeded and the two-step CHOW write never creates a second account.
