# Bellhaven ownership reconciliation

Compares the communities on Bellhaven Senior Living's website (the source of truth) with a CRM sandbox, proposes fixes, and writes a fix only after a person approves it.

## How it works

```mermaid
flowchart LR
  WEB[Website] --> M
  CRM[(CRM)] -->|read| M

  subgraph DAILY["Runs daily"]
    M["Scrape and match"]
  end

  M --> DB[("SQLite: proposals")]

  subgraph PERSON["Only when a person acts"]
    R["Review<br/>approve / edit / reject"] --> A["Applier"]
  end

  DB --> R
  A -->|write approved changes| CRM
```

| Part | Code (`src/reconciler/`) | Job |
|---|---|---|
| Scraper | `scraper.py` | Reads the directory, detail pages and homepage notices |
| CRM client | `crm_client.py` | The only module that talks to the CRM |
| Matcher | `matcher.py` | Pure logic: locations + accounts → proposals |
| Store | `store.py` | Scrapes, latest CRM pull, proposals, decisions, write log |
| Review app | `review/` | Local web page: evidence, approve, edit, reject |
| Applier | `applier.py` | The only code that writes to the CRM |

Matching is deterministic and uses no LLM, so every proposal can be explained.

More detail: [architecture](docs/architecture.md), [decisions](docs/decisions.md), [CRM exploration](docs/crm_exploration.md).

## Run it

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Create `.env` with `CRM_BASE_URL` and `CRM_TOKEN` (it is gitignored). Then:

```
PYTHONPATH=src .venv/bin/python -m reconciler.pipeline            # scrape, read the CRM, store proposals
PYTHONPATH=src .venv/bin/python -m reconciler.review.app          # http://127.0.0.1:5001 (Approve writes to the CRM)
PYTHONPATH=src .venv/bin/python -m reconciler.applier --dry-run   # planned writes for approved, unwritten proposals
.venv/bin/pytest -q
```

## What the first run found

35 locations on the website (34 in the directory, plus Findlay, which is linked only from a homepage notice) against 121 CRM accounts.

| Result | Count |
|---|---|
| Locations that already match; nothing to change | 17 |
| Change of ownership (new account, old one preserved): Marietta, Tiffin | 2 |
| Move to the Bellhaven parent: Lima, Findlay, Zanesville | 3 |
| Name or address fix | 8 |
| New account: Batavia, Carlisle | 2 |
| Person must pick the account: Amberly Manor, Union Square, Kettering | 3 |
| Duplicate account at the same address | 5 |
| Under Bellhaven in the CRM but not on the website: Alliance, Coldwater, Sandusky | 3 |

That is 26 account proposals (a duplicate or off-website account is counted separately from the locations above), plus 8 contact proposals. Two more contact proposals (Batavia, Tiffin) followed once their new accounts existed.

## Result after review (2026-12-15)

33 proposals were approved and written to the CRM. 3 are left open on purpose.

| Written to the CRM | Count |
|---|---|
| Change of ownership with a new account: Marietta, Tiffin | 2 |
| Change of ownership to an existing account: Sandusky (to Millstone Care of Sandusky) | 1 |
| Moved to the Bellhaven parent | 3 |
| Name or address fix | 8 |
| New account: Batavia, Carlisle | 2 |
| Duplicate marked | 5 |
| Not on the website, set to `Needs Review`: Alliance, Coldwater | 2 |
| Administrator contact | 10 |

The CRM went from 121 to 125 accounts (the four created above): 109 `Active`, 13 `Inactive`, 3 `Needs Review`.

One duplicate was edited before approval: Harborview Shores of Erie is marked a duplicate of Bellhaven Shores of Erie but set to `Needs Review` instead of `Inactive`, so a person can confirm it.

## Matching

Parent accounts, and accounts already marked as duplicate or changed ownership, are never candidates. In order:

1. A link a reviewer confirmed earlier.
2. Same zip, state, city and street. Ties: the only Bellhaven account, then the only Active one, then the one whose contact is the website's administrator, then matching phone.
3. Same street and town with a different zip.
4. Same name and town with a different street.
5. Only the same town or the same name: a person chooses.
6. Nothing: create an account.

Name, address and care type are changed only when they differ after normalizing capitals, punctuation and abbreviations (`Pk` = `Pike`). Phone, revenue and AR on existing accounts are never changed.

## Contacts

When street, city, state and zip all agree and the website's administrator is not an active contact on the account, the tool proposes adding that person as `Administrator` and setting the previous Administrator inactive. Nobody is deleted and other titles are left alone. Contacts are not copied to the new account in a change of ownership; the next run proposes the administrator there.

## Change of ownership

Before an account moves to another parent:

| Lifetime revenue > 0 **and** outstanding AR > 0 | Action |
|---|---|
| Yes | Leave the old account as it is. Create a new account under the right parent and set only `chow_current_account` on the old one. |
| No | Change `parent_id` on the existing account. |

The rule is applied when the proposal is made, checked again when a reviewer edits the parent, and checked again before writing.

## Judgment calls

- **Duplicates.** The CRM cannot merge or delete. The account that matches the location survives; the other gets `duplicate_of_account`, status `Inactive` and a note. A duplicate that still has revenue and open AR is set to `Needs Review` instead, so money owed is not closed off.
- **Not on the website, no other operator at the address.** `Needs Review`, not `Inactive`: a missing listing does not prove the facility closed.
- **Not on the website, another operator at the address.** With revenue and AR, point `chow_current_account` at that existing account. Without, mark ours as its duplicate. Both go beyond the written rule.
- **Ambiguous matches.** The tool never guesses between accounts it cannot separate; the reviewer picks, and the choice is remembered.

## Safety

- Nothing is written without an approved proposal, however confident the match.
- The account is read again before writing. If it changed since review, nothing is written and it returns for review.
- Each write is logged before it is sent and read back afterwards.
- A change of ownership takes two writes. A retry skips the one that succeeded, so it never creates a second account.
- A scrape that is missing addresses, or under 80% of the previous count, stores nothing, so a broken website cannot flag accounts as gone.

## Daily schedule

The daily job runs the scraper and matcher only. Each proposal has a fingerprint (type, location, account, action), so a re-run never proposes an approved or rejected item again.

Decisions live in the SQLite file, so the job and the review app should share it. On the machine that runs the review app, a crontab line does that:

```
0 6 * * * cd /path/to/repo && PYTHONPATH=src .venv/bin/python -m reconciler.pipeline >> data/pipeline.log 2>&1
```

[`.github/workflows/daily-reconcile.yml`](.github/workflows/daily-reconcile.yml) is the hosted version. It keeps its own database in the Actions cache between runs, prints the counts in the run summary and uploads the database as an artifact, which can be opened with `review.app --db <file>`. It does not see decisions made on another machine: approved fixes are not proposed again because the CRM already has them, but locally rejected ones would be.

## Limitations

- **Left for a person who knows the accounts to confirm:** Amberly Manor (the only same-name CRM account is in Colorado; the website location is in Ohio), Bellhaven at Union Square (a different name and street at the same town) and Bellhaven of Kettering (three accounts at one address). They stay in the queue as "needs your choice" and no follow-up proposals are made until someone picks.
- A matched account that is `Inactive` or `Needs Review` is not set back to `Active`. No current match is affected.
- A community with several care offerings gets one `care_type`, the first one listed.
- Only the administrator contact is maintained; the website gives no email, phone or other roles.
- An off-website account with several other operators at its address is flagged, but the app cannot yet record a choice for it.
- There is no undo button. Field changes can be written back by hand; the API cannot delete a created account.
- A production version would use a shared database and a login for the review app, which now accepts only local connections.
