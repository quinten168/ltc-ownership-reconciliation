# Decisions

## Several CRM accounts at one website address (2026-12-12)

Match key (first pass): normalized zip + state + city + street.

- **One of them is under the Bellhaven parent** (Monroe, Port Clinton, Erie): that account is the match and gets any updates from the website. There is no merge in the API, so "combining" means: on each other account at the address, set `duplicate_of_account` to the Bellhaven account id, status `Inactive`, and explain in `note`.
  - Reason: the website is the source of truth for who operates the location; the About page says Bellhaven absorbed Harborview (2025) and select Cedar Trail communities (2026), so those are likely pre-acquisition records.
  - To confirm: that this also applies to the two non-Bellhaven Monroe accounts.
- **None is under the Bellhaven parent** (Kettering): flag for the reviewer, who picks the account to update. Persist the chosen website location -> account link so later runs use it without asking again.
- **Both under Bellhaven** (Owosso): proposed survivor is the account whose administrator contact and phone match the website (`001EGU7BMJ942ZTRE6`); the other is marked its duplicate. Not yet confirmed by the user.

Nothing is written without an approved proposal.

## Matcher rules (implemented in `src/reconciler/matcher.py`, 2026-12-12)

Supersedes the "To confirm" / "Not yet confirmed" notes above.

- **Candidates** exclude parent accounts and accounts with `chow_current_account` or `duplicate_of_account` set.
- **Linking order:** saved link; exact zip+state+city+street (ties: only Bellhaven account, then only Active, then administrator contact, then phone); street+city+state with a different zip; name+city+state with a different street; same city or same name only = reviewer chooses; nothing = create.
- **Updates:** name, address and care_type only when the normalized value differs. Phone, revenue and AR are never changed.
- **SOP:** wrong/missing parent with revenue > 0 and AR > 0 = create a new account; the only write to the old one is `chow_current_account`. Otherwise re-parent.
- **Duplicates** at the same address: `duplicate_of_account` + Inactive + note. If the duplicate has revenue and AR: Needs Review instead. The survivor's note is part of the same proposal (`survivor_note`), so rejecting the duplicate also drops that note. After a CHOW, duplicates are proposed on the next run, against the new account.
- **Bellhaven accounts not on the website:** no other operator there = Needs Review. One other operator there: with revenue and AR, set `chow_current_account` to that existing account (no new one); without, mark ours its duplicate. Both go beyond the SOP text; explain in the writeup.

## Store and pipeline (2026-12-12)

- A pending proposal that is no longer proposed becomes `stale`; this is not a decision, so it returns to pending if proposed again. Approved and rejected proposals are never touched.
- Only reviewer-confirmed website -> account links are saved (`location_links`). Automatic matches are recomputed each run, so a wrong automatic match is never locked in.
- Scrape guard: if any location lacks a full address, or the count drops below 80% of the previous run, nothing is stored. A broken website must not flag every account as gone.

## Review app (2026-12-13)

- `account_id`, `lifetime_revenue`, `outstanding_ar` are locked in the edit form.
- Editing the parent of an account with revenue and AR turns the change into a CHOW; the reviewer sees the path on a confirm page first. On a CHOW, only the new account (or the `chow_current_account` pointer) is editable.
- A proposal whose account changed since it was made cannot be approved until the pipeline is re-run.
- Approve writes immediately, after a confirm pop-up. The screen shows one step: `applied` rows appear under "approved", and an approval whose write never finished appears under "failed" with Retry. The database keeps both statuses.

## Applier (2026-12-14)

- Account changed since review and nothing written yet: status `stale`, so the next run returns it to pending with the old decision cleared. Any other failure, or a change after a partial write: `failed`, with a Retry button.
- A retry skips steps logged as successful. If a create got no answer, the CRM is searched (same parent, name, street, zip) before sending it again. A matching account with no earlier attempt is treated as a conflict.
- A duplicate's survivor note is appended to the survivor's current note, so two duplicates of one account do not overwrite each other.
- Every write is read back; a field the CRM did not store counts as a failure.
- An applied create or fix saves the website -> account link.

## Daily schedule (2026-12-14)

- Two options are documented: a crontab line that shares the review app's database (decisions are respected), and a GitHub Actions workflow that carries its own database in the actions cache. The hosted one cannot see local rejections.

## Contacts (2026-12-14, decided by the user)

- Propose only when street, city, state and zip all agree with the matched account, and not while a CHOW is pending.
- Website administrator not an active contact: add as `Administrator`; set the previous Administrator `is_active = false`. No deletes; other titles untouched. Every account with an Administrator in the CRM has exactly one, so this keeps it that way.
- An inactive contact with the same name is reactivated instead of duplicated.
- A contact proposal is not outdated by other edits to the account; the applier checks the contacts themselves. It cannot be edited, only approved or rejected.

## Left open on purpose (2026-12-14, decided by the user)

- The three "needs your choice" locations stay pending: the reviewer has no way to confirm them, so a person who knows the accounts decides. The matcher still offers a same-name account in another state (Amberly Manor).
- Reactivating a matched Inactive account is not built; no current match is affected.
