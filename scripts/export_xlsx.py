"""Export website + CRM data to one Excel workbook (tabs: Website, CRM) for manual review (read-only helper)."""
import json, sys
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

BELL = "0015QAPLGS3FVYEEEM"
crm = json.load(open("data/crm_dump.json"))
accts, contacts = crm["accounts"], crm["contacts"]
web = json.load(open("data/website_locations.json"))

wb = Workbook()
def sheet(name, header, rows, widths=None):
    ws = wb.create_sheet(name)
    ws.append(header)
    for r in rows: ws.append(r)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="2E5D50")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.freeze_panes = "B2"; ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(header, 1):
        w = max([len(str(h))] + [len(str(r[i-1])) for r in rows if i-1 < len(r)])
        ws.column_dimensions[get_column_letter(i)].width = min(max(w + 2, 8), 45)
    return ws

wb.remove(wb.active)

# Two tabs only: Website and CRM (raw data, filterable)
sheet("Website", ["slug","name","address","city","state","zip","care offerings","administrator","phone","found via","url"],
      [[l["slug"], l["name"], l["address"], l["city"], l["state"], l["zip"], ", ".join(l["care_offerings"]), l["administrator"], l["phone"], ", ".join(l["sources"]), l["url"]] for l in sorted(web, key=lambda l: (l["state"], l["city"]))])
keys = ["account_id","name","parent_id","parent_name","billing_street","billing_city","billing_state","billing_zip","care_type","status","phone",
        "lifetime_revenue","outstanding_ar","chow_current_account","duplicate_of_account","note","created_by_candidate","updated_at"]
sheet("CRM", keys, [[x[k] for k in keys] for x in sorted(accts, key=lambda x: (x["billing_state"], x["billing_city"], x["name"]))])

out = sys.argv[1] if len(sys.argv) > 1 else "data/review.xlsx"
wb.save(out); print(out, len(web), "website rows,", len(accts), "CRM rows")
