# CRM exploration (Phase 1)

Source: `data/crm_dump.json` (121 accounts, pulled via `crm_client.list_accounts()`, 3 pages of 50). Read-only; nothing in the CRM was modified. Website data from `data/website_locations.json` (35 locations).

## Account fields (18)

`account_id, name, parent_id, parent_name, billing_street, billing_city, billing_state, billing_zip, care_type, status, phone, lifetime_revenue, outstanding_ar, chow_current_account, duplicate_of_account, note, created_by_candidate, updated_at`

- Empty values are `""` (not null). Money fields are integers (0 = none).
- `care_type` values: Skilled Nursing 42, Assisted Living 36, Memory Care 22, Independent Living 15, blank 6 (the six parent accounts).
- `chow_current_account`, `duplicate_of_account`, `note`, `created_by_candidate`: unset on every account. `updated_at` is identical on all rows, so it can't be used as a change signal yet.
- Pagination: default `page_size` 50 (the `limit` param is ignored); response has `data, page, page_size, total`. Filters: `q, city, state, zip, street, parent_id`.

## Parents

Parents are ordinary accounts with an empty `parent_id` and name ending "(Parent Account)". `parent_name` is denormalized on each child.

| Parent | account_id | Children |
|---|---|---|
| Bellhaven Senior Living | `0015QAPLGS3FVYEEEM` | 29 |
| Juniper Point Healthcare | `001DAAUWV2J3SHQJ34` | 30 |
| Stonebridge Eldercare | `00139TNDS8HNLUZ5A6` | 25 |
| Harborview Care Group | `001FJZYHR7MLFMNPLL` | 5 |
| Cedar Trail Communities | `001FWSQ30SFW6S7604` | 5 |
| Millstone Health Partners | `001YRHHXQ5HJ0TCL2U` | 1 |

26 accounts have no parent: the 6 parents plus 20 facilities (e.g. Bellhaven Meadows of Findlay, Kettering Nursing & Rehabilitation, Willowbrook/Aspen Court/Golden Gate/Heritage/Rosewood/Winding Creek families).

## Status

Active 112, Inactive 9, Needs Review 0. All 29 Bellhaven children are Active. The 9 Inactive accounts sit under Juniper Point (5), Stonebridge (1) or no parent (3).

## Revenue and AR

- Revenue > 0: 47 accounts (min 5,000, median 83,000, max 173,000). AR > 0: 11 accounts (min 1,000, median 5,200, max 12,400).
- Revenue and AR: 11. Revenue only: 36. AR only: 0. Neither: 74.
- The 11 revenue+AR accounts (these take the CHOW path if re-parenting is needed): Bellhaven Terrace of Akron, Bellhaven of Defiance, Bellhaven of Meadville, Bellhaven of Sandusky (all under Bellhaven); Bellhaven of Marietta, Bellhaven of Tiffin (under Cedar Trail, so these are the likely CHOW cases); Bristol Manor Gardens, Clearbrook Senior Living, Harvest Hill Estates (Juniper Point); Northfield Care Center, Rosewood Nursing & Rehabilitation (Stonebridge).
- Revenue-only accounts that need re-parenting can be moved directly, e.g. Bellhaven Crossings of Lima (47,000 / 0, under Harborview).

## Data-quality findings

Matching below is a quick street+zip check against the website, not final matcher logic.

**Address format drift (same place, different text).** Boulevard/Blvd, Road/Rd, Avenue/Ave, "Northwest"/"NW", "West"/"W". Normalization is required before comparing.

**Wrong parent (Bellhaven-named, same address as website, other parent):**
- Bellhaven Crossings of Lima: under Harborview, revenue only.
- Bellhaven of Marietta, Bellhaven of Tiffin: under Cedar Trail, revenue and AR (CHOW).
- Bellhaven of Zanesville is "Cedar Trail of Zanesville" in the CRM at the website's address (2680 Maple Ave), under Cedar Trail: probable acquisition or rebrand.

**No parent:** Bellhaven Meadows of Findlay (the website's "new" location) exists in the CRM with no parent. This is a fix, not a create.

**Outdated or different names under the Bellhaven parent (address matches website):**
- Riverbend Manor Care Center to Bellhaven of Chagrin Falls (150 River St).
- Sunny Acres Retirement Home to Bellhaven Willow Creek (8060 Willow Creek Ln).
- Chesterton Senior Commons to Bellhaven of Chesterton (1250 NW Franklin).
- Bellhaven of Sycamore Ridge vs "Bellhaven at Sycamore Ridge"; Bellhaven Health Care Center of Ashland vs "Healthcare Centre"; Bellhaven Rehab and Nursing vs "Rehabilitation & Nursing"; Arbors at Bellhaven Dayton vs "The Arbors at Bellhaven - Dayton" (minor).

**Duplicates:** Bellhaven of Owosso exists twice (`001EGU7BMJ942ZTRE6`, `001QU150PM4Z15UA71`), same address in two spellings, both under Bellhaven, both 0 revenue and 0 AR.

**Same address, multiple operators (competing claims):**
- Monroe: Bellhaven Gardens of Monroe, Cedar Trail of Monroe, Monroe Gardens Care Center (Harborview).
- Port Clinton: Bellhaven of Port Clinton, Harborview Nursing & Rehab of Port Clinton.
- Erie: Bellhaven Shores of Erie, Harborview Shores of Erie.
- Kettering: Kettering Care Centre (Harborview), Kettering Nursing & Rehabilitation (no parent), Kettering Senior Campus (Cedar Trail). The website lists Bellhaven of Kettering.
- Sandusky: Bellhaven of Sandusky (revenue 130,000, AR 5,200) and Millstone Care of Sandusky share 2715 Columbus Ave. Sandusky is not on the website, so the Bellhaven account looks no longer owned, and Millstone looks like the current operator. Revenue and AR both > 0, so the CHOW path applies if this moves.

**Bellhaven children not on the website (candidates for "no longer listed"):** Bellhaven Care Center of Alliance, Bellhaven of Coldwater, Bellhaven of Sandusky. (Ashtabula, Portsmouth and Toledo do match by city/name but not by address, see below.)

**Address mismatches on otherwise matching accounts:** Bellhaven of Ashtabula has "PO Box 517" instead of 3156 W Prospect Rd; Bellhaven of Portsmouth zip 45626 vs website 45662 (likely typo); Bellhaven Woods of Toledo street spelled out ("Northwest Sylvania Avenue"), which normalization should resolve.

**Website locations with no CRM account found:** Bellhaven of Batavia, Bellhaven of Carlisle, Amberly Manor (Hudson, OH; the CRM has an "Amberly Manor" at 918 S Nevada Ave under a different address, so verify before treating as new), Bellhaven at Union Square (New Albany; CRM has "Union Square Senior Living" at 240 Market St under Juniper Point, a different address).

**Inactive accounts to watch:** none under Bellhaven. Aspen Court Assisted Living, Northfield Rehabilitation Center and Willowbrook Nursing & Rehabilitation are Inactive with no parent (likely duplicates of Active siblings; not Bellhaven-related).

## Scraper output review

`data/website_locations.json` fields are sufficient for matching (raw street/city/state/zip, care offerings, administrator, phone). Suggested changes before Phase 3:

1. Add a stable location key (slug already works) and a `scraped_at` / `run_id` when loaded into the store.
2. Website phone numbers never match CRM phones (random area codes on both sides), so treat phone as weak or ignore it.
3. Care vocabularies differ: Memory Support = Memory Care, Short-Term Rehabilitation & Nursing = Skilled Nursing; website can list two offerings while the CRM has one `care_type`.
4. No change needed to the extraction itself: all 35 locations have full addresses.

## Open questions for you

- Treat Sandusky and Alliance/Coldwater as "no longer on website" (propose Inactive or Needs Review) or as unknown?
- For same-address multi-operator clusters, is the website always the authority for who owns the address?
