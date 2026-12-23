# -*- coding: utf-8 -*-
import base64
import csv
import io
import logging
import re

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

from ..models.pbms_access import PBMS_BRANCH_EDITABLE_STATES
from ..models.pbms_workflow_mixin import _validate_pbms_attachment_filename

_logger = logging.getLogger(__name__)

try:
    from openpyxl import load_workbook, Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
except ImportError:  # pragma: no cover
    load_workbook = None
    Workbook = None


_SHEET_KEYWORDS_BY_CATEGORY = {
    "deposit": ("deposit",),
    "customer_base": ("customer base", "customer"),
    "fx": ("fx mobilization", "fx"),
    "digital_banking": ("digital banking", "digital"),
    "general_expense": ("expense", "bb-apf-21"),
    "manpower": ("manpower", "workforce", "bb-apf-19"),
    "fixed_asset": ("fixed asset", "bb-apf-27"),
    "credit_portfolio": ("income plan", "credit portfolio", "bb-apf-15"),
    "initiative_budget": ("initiative",),
    "loan_disbursement_collection": ("loan disbursement",),
    "loan_outstanding": ("loan & advances", "loan outstanding"),
}

_MONTH_HEADER_MAP = {
    "jul": "m01", "july": "m01", "m01": "m01",
    "aug": "m02", "august": "m02", "m02": "m02",
    "sep": "m03", "sept": "m03", "september": "m03", "m03": "m03",
    "oct": "m04", "october": "m04", "m04": "m04",
    "nov": "m05", "november": "m05", "m05": "m05",
    "dec": "m06", "december": "m06", "m06": "m06",
    "jan": "m07", "january": "m07", "m07": "m07",
    "feb": "m08", "february": "m08", "m08": "m08",
    "mar": "m09", "march": "m09", "m09": "m09",
    "apr": "m10", "april": "m10", "m10": "m10",
    "may": "m11", "m11": "m11",
    "jun": "m12", "june": "m12", "m12": "m12",
}


class PbmsExcelImportWizard(models.TransientModel):
    """Bulk-import, round-trip update, and template generator for PBMS planning categories."""
    _name = "pbms.excel.import.wizard"
    _description = "Import Plan & Budget Excel"

    plan_id = fields.Many2one("pbms.planning.category", string="Target Plan Card", readonly=True)
    cycle_id = fields.Many2one("pbms.planning.cycle", string="FY(the Planning year)", required=True)
    org_unit_id = fields.Many2one(
        "operating.unit", string="Operating Unit", required=True,
        default=lambda self: self.env.user.default_operating_unit_id,
    )
    format_type = fields.Selection(
        [
            ("deposit", "Deposit Mobilization"),
            ("customer_base", "Customer Base"),
            ("fx", "FX Mobilization"),
            ("digital_banking", "Digital Banking"),
            ("general_expense", "General Expense"),
            ("manpower", "Manpower Planning"),
            ("fixed_asset", "Fixed Asset Requirement"),
            ("credit_portfolio", "Income Plan / Credit Portfolio"),
            ("initiative_budget", "Initiative Budget"),
            ("loan_disbursement_collection", "Loan Disbursement & Collection"),
            ("loan_outstanding", "Loan & Advances Outstanding"),
        ],
        string="Category",
        required=True,
        default="deposit",
    )
    import_mode = fields.Selection(
        [
            ("update", "Update existing lines & add new lines (keep proposed baseline)"),
            ("replace", "Replace existing lines for this category (draft/returned only)"),
            ("append", "Add to existing lines"),
        ],
        string="Import Mode",
        default="update",
        required=True,
    )
    file_data = fields.Binary(string="Excel / CSV File (.xlsx, .csv)")
    file_name = fields.Char(string="File Name")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ctx = self.env.context
        ctx_cat = (
            ctx.get("default_format_type")
            or ctx.get("target_category")
            or ctx.get("active_category")
            or ctx.get("active_tab_category")
            or ctx.get("default_category")
            or ctx.get("default_line_type")
        )
        active_model = ctx.get("active_model")
        active_id = ctx.get("active_id") or ctx.get("default_plan_id")
        if active_model == "pbms.planning.category" and active_id:
            plan = self.env["pbms.planning.category"].browse(active_id)
            if plan.exists():
                res["plan_id"] = plan.id
                res["cycle_id"] = plan.cycle_id.id
                res["org_unit_id"] = plan.org_unit_id.id
                res["format_type"] = ctx_cat or plan.category or "deposit"
        elif ctx_cat:
            res["format_type"] = ctx_cat
        elif not res.get("cycle_id"):
            cycle = self.env["pbms.planning.cycle"].search([("state", "=", "open")], limit=1)
            if cycle:
                res["cycle_id"] = cycle.id
        return res

    def _get_target_plan(self):
        self.ensure_one()
        if self.plan_id:
            if self.plan_id.category == self.format_type:
                return self.plan_id
            sibling = self.env["pbms.planning.category"].search([
                ("cycle_id", "=", self.plan_id.cycle_id.id),
                ("org_unit_id", "=", self.plan_id.org_unit_id.id),
                ("category", "=", self.format_type),
                ("is_consolidated_district_plan", "=", bool(self.plan_id.is_consolidated_district_plan)),
                ("is_consolidated_ho_plan", "=", bool(self.plan_id.is_consolidated_ho_plan)),
                ("active", "=", True),
            ], limit=1)
            if sibling:
                return sibling
            if getattr(self.plan_id, "is_planning_request", False):
                return self.plan_id
            return self.plan_id

        Plan = self.env["pbms.planning.category"]
        plan = Plan.search([
            ("cycle_id", "=", self.cycle_id.id),
            ("org_unit_id", "=", self.org_unit_id.id),
            ("category", "=", self.format_type),
            ("is_consolidated_district_plan", "=", False),
            ("is_consolidated_ho_plan", "=", False),
            ("active", "=", True),
        ], limit=1)
        if not plan:
            plan = Plan.create({
                "cycle_id": self.cycle_id.id,
                "org_unit_id": self.org_unit_id.id,
                "category": self.format_type,
                "is_consolidated_district_plan": False,
                "is_consolidated_ho_plan": False,
            })
        return plan

    def action_download_template(self):
        """Generate and return pre-formatted Excel template with sample master data for the chosen category."""
        self.ensure_one()
        if Workbook is None:
            raise UserError(_("The 'openpyxl' Python library is required. Please install it on the server."))

        wb = Workbook()
        ws = wb.active
        ws.title = "Template"

        fill_header = PatternFill(start_color="541718", end_color="541718", fill_type="solid")
        font_header = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
        align_center = Alignment(horizontal="center", vertical="center")

        cat = self.format_type
        if cat == "deposit":
            headers = ["Product Name", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            ws.append(headers)
            dep_types = self.env["pbms.deposit.type"].search([("active", "=", True)], order="sequence, id")
            for dt in dep_types:
                ws.append([dt.name or "", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        elif cat == "customer_base":
            headers = ["Customer Type", "Customer Category", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            ws.append(headers)
            cust_types = self.env["pbms.customer.type"].search([("active", "=", True)], order="sequence, id")
            for ct in cust_types:
                ws.append([ct.name or "", "New Customer Acquisition", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
            for ct in cust_types:
                ws.append([ct.name or "", "Quality Customer", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
        elif cat == "fx":
            headers = ["FX Source Name", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            ws.append(headers)
            fx_types = self.env["pbms.fx.source.type"].search([("active", "=", True)], order="sequence, id")
            for fx in fx_types:
                ws.append([fx.name or "", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        elif cat == "digital_banking":
            headers = ["Channel Name", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            ws.append(headers)
            channels = self.env["pbms.digital.channel"].search([("active", "=", True)], order="sequence, id")
            for ch in channels:
                ws.append([ch.name or "", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
        elif cat == "general_expense":
            headers = ["Expense Account Name", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            ws.append(headers)
            accounts = self.env["pbms.expense.account"].search([("active", "=", True)], limit=20, order="sequence, id")
            for acc in accounts:
                ws.append([acc.name or "", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        elif cat == "manpower":
            headers = ["Position Type", "Job Title", "Authorized Baseline",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                       "Monthly Compensation", "Justification Reason"]
            ws.append(headers)
            jobs = self.env["hr.job"].search([("active", "=", True)], limit=10)
            if jobs:
                for j in jobs:
                    ws.append(["Additional Position", j.name, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 15000.0, "Operational requirement"])
            else:
                ws.append(["New Position", "Customer Service Officer", 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 15000.0, "New role"])
        elif cat == "fixed_asset":
            headers = ["Asset Category", "Item Description", "Quantity Requested", "Unit Cost",
                       "Q1 Qty", "Q2 Qty", "Q3 Qty", "Q4 Qty", "Purpose / Justification"]
            ws.append(headers)
            fa_cats = self.env["pbms.fixed.asset.category"].search([("active", "=", True)])
            if fa_cats:
                for fc in fa_cats:
                    ws.append([fc.name or fc.code, f"Sample {fc.name}", 1, 5000.0, 1, 0, 0, 0, "Annual requirement"])
            else:
                ws.append(["Office Equipment", "Desktop Computer with UPS", 2, 85000.0, 2, 0, 0, 0, "New staff workstation"])
        elif cat == "credit_portfolio":
            headers = ["Portfolio Item Name", "Totals Basis", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            ws.append(headers)
            cp_items = self.env["pbms.credit.portfolio.item"].search([("active", "=", True)], limit=20, order="sequence, id") if "pbms.credit.portfolio.item" in self.env else []
            for cp in cp_items:
                ws.append([cp.name or "", "sum_months", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        elif cat == "initiative_budget":
            headers = ["Initiative Name", "Description", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Justification"]
            ws.append(headers)
            ws.append(["Digital Banking Expansion", "Branch POS & Agent Expansion", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, "Strategic objective"])
        elif cat == "loan_disbursement_collection":
            headers = ["Flow Type", "Product / Description", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            ws.append(headers)
            ws.append(["Disbursement", "Term Loans", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
            ws.append(["Collection", "Term Loans", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        elif cat == "loan_outstanding":
            headers = ["Product Code", "Product Name", "Estimate",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
            ws.append(headers)
            products = self.env["pbms.loan.product"].search([("active", "=", True)], limit=10) if "pbms.loan.product" in self.env else []
            for lp in products:
                ws.append([lp.code or "", lp.name or "", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
            if not products:
                ws.append(["LP01", "Short Term Loan", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])

        for col_idx, cell in enumerate(ws[1], start=1):
            cell.fill = fill_header
            cell.font = font_header
            cell.alignment = align_center

        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = col[0].column_letter
            ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        file_bytes = buf.getvalue()

        cat_names = dict(self._fields["format_type"].selection)
        file_name = f"PBMS_{cat_names.get(cat, cat).replace(' ', '_')}_Template.xlsx"

        attachment = self.env["ir.attachment"].create({
            "name": file_name,
            "type": "binary",
            "datas": base64.b64encode(file_bytes),
            "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
        }

    def _pick_worksheet(self, wb):
        """Select the worksheet matching self.format_type in multi-sheet PBMS exports."""
        keywords = _SHEET_KEYWORDS_BY_CATEGORY.get(self.format_type, ())
        if keywords and len(wb.sheetnames) > 1:
            for name in wb.sheetnames:
                low = name.lower()
                if any(kw in low for kw in keywords):
                    return wb[name]
        return wb.active

    def _read_import_rows(self):
        """Return all rows of the uploaded .xlsx or .csv file as a list of tuples."""
        self.ensure_one()
        if not self.file_data:
            raise UserError(_("Please attach an .xlsx or .csv file to import."))
        raw = base64.b64decode(self.file_data)
        if self.file_name:
            _validate_pbms_attachment_filename(self.file_name)
        file_name = (self.file_name or "").lower()
        if self.file_name and not file_name.endswith((".csv", ".xlsx", ".xlsm")):
            raise ValidationError(_(
                "Invalid file format for '%(filename)s'. Only Excel (.xlsx) and CSV (.csv) files are allowed for import.",
                filename=self.file_name,
            ))
        is_csv = file_name.endswith(".csv")
        if not is_csv and not file_name.endswith((".xlsx", ".xlsm")):
            is_csv = raw[:4] != b"PK\x03\x04"
        if is_csv:
            text = None
            for encoding in ("utf-8-sig", "utf-8", "latin-1"):
                try:
                    text = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                raise UserError(_("The CSV file could not be read. Save it as UTF-8 CSV and try again."))
            lines = text.splitlines()
            first_line = lines[0] if lines else ""
            delimiter = ","
            if ";" in first_line and first_line.count(";") > first_line.count(","):
                delimiter = ";"
            elif "\t" in first_line and first_line.count("\t") > first_line.count(","):
                delimiter = "\t"
            reader = csv.reader(io.StringIO(text), delimiter=delimiter)
            return [tuple(row) for row in reader]
        if load_workbook is None:
            raise UserError(_("The 'openpyxl' Python library is required. Ask your administrator to install it."))
        wb = load_workbook(io.BytesIO(raw), data_only=True)
        ws = self._pick_worksheet(wb)
        return [tuple(row) for row in ws.iter_rows(values_only=True)]

    @staticmethod
    def _norm_header(val):
        s = str(val or "").strip().lower().replace("*", "")
        return re.sub(r"\s+", " ", s)

    @staticmethod
    def _strip_month_year(norm_h):
        return re.sub(r"[-/\s]*\d{2,4}$", "", norm_h or "").strip()

    def _detect_header_and_map(self, rows):
        """Locate header row and return (header_idx_0_based, col_map) or (None, None) if headerless."""
        known_headers = {
            "request no.", "request ref", "sol id", "work unit name", "work units name",
            "parent workunit", "parent work unit", "product name", "deposit type",
            "deposit type / product", "customer type", "customer category",
            "fx source name", "fx source", "channel name", "digital channel",
            "expense account name", "expense description", "expense account", "description",
            "position type", "type of position", "type of employment", "job title",
            "asset category", "fixed asset category", "sub category / item description",
            "item description", "item description (text)", "nature of the request",
            "portfolio item name", "portfolio item", "source of income", "initiative name",
            "flow type", "loan disbursement & collection", "loan product", "product code",
            "estimate", "opening balance", "jul", "july",
        }
        for idx, row in enumerate(rows[:15]):
            if not row:
                continue
            norms = [self._norm_header(c) for c in row]
            hits = sum(1 for h in norms if h in known_headers or self._strip_month_year(h) in _MONTH_HEADER_MAP)
            if hits >= 2 or (hits >= 1 and any(h in ("jul", "july", "estimate", "opening balance") or self._strip_month_year(h) in ("jul", "july") for h in norms)):
                col_map = {}
                for ci, h in enumerate(norms):
                    if h and h not in col_map:
                        col_map[h] = ci
                return idx, col_map
        return None, None

    def _cell(self, row, col_map, aliases, default=None):
        if col_map:
            fallback_val = None
            found = False
            for alias in aliases:
                ci = col_map.get(alias)
                if ci is not None and ci < len(row):
                    val = row[ci]
                    if val not in (None, ""):
                        return val
                    if not found:
                        fallback_val = val
                        found = True
            if found:
                return fallback_val
        return default

    def _is_group_or_subtotal_row(self, row, col_map):
        if not row:
            return True
        first_cell = str(row[0] or "").strip()
        if first_cell.upper() in ("TOTAL", "GRAND TOTAL"):
            return True
        if not col_map:
            return False
        primary_aliases = {
            "deposit": ("deposit type / product", "deposit type", "product name", "description"),
            "customer_base": ("customer type", "product name", "customer category"),
            "fx": ("fx source", "fx source name"),
            "digital_banking": ("digital channel", "channel name"),
            "general_expense": ("description", "expense description", "expense account", "expense account name"),
            "manpower": ("job title", "type of position", "position type"),
            "fixed_asset": ("fixed asset category", "asset category", "sub category / item description", "item description"),
            "credit_portfolio": ("source of income", "portfolio item", "portfolio item name"),
            "initiative_budget": ("initiative name",),
            "loan_disbursement_collection": ("loan disbursement & collection", "flow type"),
            "loan_outstanding": ("loan product", "product name", "product code"),
        }
        item_val = self._cell(row, col_map, primary_aliases.get(self.format_type, ()))
        if str(item_val or "").strip():
            return False
        # Skip Odoo Export All grouped summary rows ("General Expense (1)", "    Main Operating Unit (1)")
        if re.match(r"^.+\(\d+\)$", first_cell):
            return True
        # Skip PBMS unit subtotal rows when Work Unit Name / SOL ID is filled without item
        if self._cell(row, col_map, ("work unit name", "work units name", "sol id")) not in (None, ""):
            return True
        return False

    def _extract_months(self, row, col_map, as_int=False, fallback_start=None):
        if col_map:
            month_cols = {}
            for col_h, ci in col_map.items():
                fname = _MONTH_HEADER_MAP.get(col_h) or _MONTH_HEADER_MAP.get(self._strip_month_year(col_h))
                if fname and fname not in month_cols:
                    month_cols[fname] = ci
            if month_cols:
                vals = {}
                for i in range(1, 13):
                    fname = f"m{i:02d}"
                    ci = month_cols.get(fname)
                    raw_val = row[ci] if (ci is not None and ci < len(row)) else 0
                    vals[fname] = self._get_int(raw_val, fname.upper()) if as_int else self._get_float(raw_val, fname.upper())
                return vals
        if fallback_start is not None:
            vals = {}
            for i in range(12):
                idx = fallback_start + i
                raw_val = row[idx] if len(row) > idx else 0
                fname = f"m{i + 1:02d}"
                vals[fname] = self._get_int(raw_val, f"Month {i + 1}") if as_int else self._get_float(raw_val, f"Month {i + 1}")
            return vals
        return {}

    def _validate_plan_import_access(self, plan):
        """Ensure plan is not final approved/locked and user is authorized to edit/import it."""
        user = self.env.user
        is_admin = bool(self.env.is_admin() or user._pbms_is_sppmd_admin() or self.env.su)
        if plan.is_consolidated_ho_plan:
            raise UserError(_(
                "Bank-wide consolidated overview plan '%s' aggregates district/HO plans and cannot be modified directly via Excel import."
            ) % plan.display_name)
        if plan.state in ("approved", "rejected", "closed") or (plan.category == "manpower" and plan.state in ("ho_endorse", "cpco_endorse")):
            state_label = dict(plan._fields["state"].selection).get(plan.state, plan.state)
            raise UserError(_(
                "Plan '%s' is already '%s' (final approved / locked) and cannot be updated via Excel import."
            ) % (plan.display_name, state_label))
        if plan.state in PBMS_BRANCH_EDITABLE_STATES:
            if not is_admin and (not plan.cycle_id or plan.cycle_id.state != "open"):
                cycle_label = dict(plan.cycle_id._fields["state"].selection).get(plan.cycle_id.state, plan.cycle_id.state) if plan.cycle_id else _("Unknown")
                raise UserError(_(
                    "Planning cycle '%s' is currently '%s' and is not open for unit input. "
                    "You cannot import plan data until the cycle is officially opened by SPPMD."
                ) % (plan.cycle_id.name if plan.cycle_id else "", cycle_label))
        elif plan.cycle_id and plan.cycle_id.state in ("approved", "closed") and not is_admin:
            cycle_label = dict(plan.cycle_id._fields["state"].selection).get(plan.cycle_id.state, plan.cycle_id.state)
            raise UserError(_(
                "Planning cycle '%s' is currently '%s' and can no longer be edited."
            ) % (plan.cycle_id.name, cycle_label))
        if not is_admin and not plan._pbms_can_edit_plan_content():
            state_label = dict(plan._fields["state"].selection).get(plan.state, plan.state)
            raise AccessError(_(
                "You do not have permission to edit or import values into '%s' at the '%s' stage."
            ) % (plan.display_name, state_label))

    def _resolve_row_target_plan(self, row, col_map, default_plan, plan_cache, ou_cache):
        """Route multi-unit exported Excel rows to their matching operating unit plan when present."""
        if not col_map:
            return default_plan
        sol_val = self._cell(row, col_map, ("sol id",))
        unit_name = str(self._cell(row, col_map, ("work unit name", "work units name"), "") or "").strip()
        if not sol_val and not unit_name:
            return default_plan

        default_unit = default_plan.org_unit_id
        if default_unit:
            def_sol = str(getattr(default_unit, "sol_id", "") or "").strip()
            def_name = (default_unit.name or "").strip().lower()
            def_disp = (default_unit.display_name or "").strip().lower()
            if (sol_val and str(sol_val).strip() == def_sol) or (unit_name and unit_name.lower() in (def_name, def_disp)):
                return default_plan

        OU = self.env["operating.unit"]
        cache_key = (str(sol_val or "").strip(), unit_name.lower())
        if cache_key not in ou_cache:
            ou = False
            if sol_val not in (None, ""):
                try:
                    ou = OU.search([("sol_id", "=", int(float(str(sol_val).replace(",", "").strip())))], limit=1)
                except (ValueError, TypeError):
                    ou = OU.search([("sol_id", "=", str(sol_val).strip())], limit=1)
            if not ou and unit_name:
                ou = OU.search(["|", ("name", "=ilike", unit_name), ("code", "=ilike", unit_name)], limit=1)
            ou_cache[cache_key] = ou or default_unit
        target_ou = ou_cache[cache_key]
        if not target_ou or (default_unit and target_ou.id == default_unit.id):
            return default_plan

        p_key = (target_ou.id, self.format_type)
        if p_key not in plan_cache:
            Plan = self.env["pbms.planning.category"]
            p = Plan.search([
                ("cycle_id", "=", default_plan.cycle_id.id),
                ("org_unit_id", "=", target_ou.id),
                ("category", "=", self.format_type),
                ("is_consolidated_district_plan", "=", False),
                ("is_consolidated_ho_plan", "=", False),
                ("active", "=", True),
            ], limit=1)
            if not p:
                p = Plan.search([
                    ("cycle_id", "=", default_plan.cycle_id.id),
                    ("org_unit_id", "=", target_ou.id),
                    ("category", "=", self.format_type),
                    ("active", "=", True),
                ], limit=1)
            plan_cache[p_key] = p or False
        resolved = plan_cache[p_key]
        if not resolved:
            raise UserError(_(
                "No '%s' plan exists for Work Unit '%s' in FY '%s'."
            ) % (self.format_type, target_ou.display_name, default_plan.cycle_id.name))
        return resolved

    def _upsert_plan_line(self, plan, match_domain, vals, label="Line"):
        """Update matched existing line or create new line depending on import_mode and plan state."""
        Line = self.env["pbms.plan.category.line"]
        is_admin = bool(self.env.is_admin() or self.env.user._pbms_is_sppmd_admin() or self.env.su)
        is_draft_stage = plan.state in PBMS_BRANCH_EDITABLE_STATES

        existing = False
        if self.import_mode == "update" and match_domain:
            existing = Line.search([("plan_id", "=", plan.id)] + match_domain, limit=1)

        if existing:
            write_vals = dict(vals)
            write_vals.pop("plan_id", None)
            write_vals.pop("line_type", None)
            write_vals.pop("source_unit_id", None)
            if not is_draft_stage:
                # Preserve original planner baseline fields during review-stage updates
                for baseline_fld in ("proposed_plan", "proposed_annual_total", "proposed_opening_balance"):
                    write_vals.pop(baseline_fld, None)
            if not plan.can_edit_sourcing_fields and not is_admin:
                for sf in ("fulfillment_promotion", "fulfillment_transfer", "fulfillment_lateral", "fulfillment_external"):
                    write_vals.pop(sf, None)
            existing.write(write_vals)
            return 0, 1

        if plan.is_consolidated_district_plan or plan.is_consolidated_ho_plan or (not is_draft_stage and not is_admin and not plan.can_add_lines):
            raise UserError(_(
                "Cannot add new line (%s) because plan '%s' is consolidated or has already been submitted. "
                "Existing lines can be updated when the item matches a line in the plan."
            ) % (label, plan.display_name))

        create_vals = dict(vals)
        if not plan.can_edit_sourcing_fields and not is_admin:
            for sf in ("fulfillment_promotion", "fulfillment_transfer", "fulfillment_lateral", "fulfillment_external"):
                create_vals.pop(sf, None)
        Line.create(create_vals)
        return 1, 0

    def action_import(self):
        """Parse Excel or CSV file and update or import lines into non-final-approved plans."""
        self.ensure_one()
        rows = self._read_import_rows()
        plan = self._get_target_plan()
        self._validate_plan_import_access(plan)

        header_idx, col_map = self._detect_header_and_map(rows)
        is_admin = bool(self.env.is_admin() or self.env.user._pbms_is_sppmd_admin() or self.env.su)

        if self.import_mode == "replace":
            if plan.is_consolidated_district_plan or plan.is_consolidated_ho_plan:
                raise UserError(_(
                    "Replace mode cannot be used on consolidated overview plans. "
                    "Use 'Update existing lines' mode to update values without deleting lines."
                ))
            if plan.state not in PBMS_BRANCH_EDITABLE_STATES and not is_admin:
                raise AccessError(_(
                    "Replace mode is only allowed while the plan is in Draft, Returned, or Info Requested stage. "
                    "Use 'Update existing lines' mode to update values on submitted/review records without deleting lines."
                ))
            old_lines = plan.line_ids.filtered(lambda l: l.line_type == self.format_type)
            if old_lines:
                old_lines.with_context(bypass_plan_lock=True).unlink()

        if header_idx is not None:
            data_rows = rows[header_idx + 1:]
            start_row_num = header_idx + 2
            skip_col_indices = set()
        else:
            # Legacy fallback when file has no recognized header row
            meta_headers = {
                "sol id", "work unit name", "work units name",
                "parent workunit", "parent work unit", "parent unit",
                "districts name", "district name", "districts", "district",
                "broad category",
            }
            known_item_headers = {
                "product name", "deposit type", "customer type", "fx source name", "fx source",
                "channel name", "digital channel", "expense account name", "description",
                "position type", "type of position", "asset category", "fixed asset category*",
                "portfolio item name", "portfolio item", "initiative name", "flow type", "product code",
            }
            start_row_num = 2
            skip_col_indices = set()
            for probe_idx, probe_row in enumerate(rows[:10], start=1):
                if not probe_row:
                    continue
                norm_cells = [str(c or "").strip().lower() for c in probe_row]
                if any(h in meta_headers or h in known_item_headers for h in norm_cells if h):
                    start_row_num = probe_idx + 1
                    skip_col_indices = {idx for idx, h in enumerate(norm_cells) if h in meta_headers}
                    break
            data_rows = rows[start_row_num - 1:]

        created, updated, errors = 0, 0, []
        plan_cache = {(plan.org_unit_id.id, self.format_type): plan}
        ou_cache = {}
        validated_plan_ids = {plan.id}
        touched_plans = plan

        for row_idx, raw_row in enumerate(data_rows, start=start_row_num):
            if not raw_row or not any(c not in (None, "") for c in raw_row):
                continue
            row = (
                tuple(val for ci, val in enumerate(raw_row) if ci not in skip_col_indices)
                if (col_map is None and skip_col_indices)
                else raw_row
            )
            if self._is_group_or_subtotal_row(row, col_map):
                continue

            try:
                row_plan = self._resolve_row_target_plan(row, col_map, plan, plan_cache, ou_cache)
                if row_plan.id not in validated_plan_ids:
                    self._validate_plan_import_access(row_plan)
                    validated_plan_ids.add(row_plan.id)
                touched_plans |= row_plan

                if self.format_type == "deposit":
                    c, u = self._import_deposit_row(row, row_plan, col_map=col_map)
                elif self.format_type == "customer_base":
                    c, u = self._import_customer_base_row(row, row_plan, col_map=col_map)
                elif self.format_type == "fx":
                    c, u = self._import_fx_row(row, row_plan, col_map=col_map)
                elif self.format_type == "digital_banking":
                    c, u = self._import_digital_banking_row(row, row_plan, col_map=col_map)
                elif self.format_type == "general_expense":
                    c, u = self._import_expense_row(row, row_plan, col_map=col_map)
                elif self.format_type == "manpower":
                    c, u = self._import_manpower_row(row, row_plan, col_map=col_map)
                elif self.format_type == "fixed_asset":
                    c, u = self._import_fixed_asset_row(row, row_plan, col_map=col_map)
                elif self.format_type == "credit_portfolio":
                    c, u = self._import_credit_portfolio_row(row, row_plan, col_map=col_map)
                elif self.format_type == "initiative_budget":
                    c, u = self._import_initiative_budget_row(row, row_plan, col_map=col_map)
                elif self.format_type == "loan_disbursement_collection":
                    c, u = self._import_loan_disbursement_row(row, row_plan, col_map=col_map)
                elif self.format_type == "loan_outstanding":
                    c, u = self._import_loan_outstanding_row(row, row_plan, col_map=col_map)
                else:
                    raise UserError(_("Unsupported import category '%s'.") % self.format_type)
                created += c
                updated += u
            except Exception as exc:
                errors.append(_("Row %(row)s: %(error)s", row=row_idx, error=str(exc)))

        if errors:
            raise UserError(_(
                "%(created)s created, %(updated)s updated, %(failed)s failed:\n%(errors)s",
                created=created, updated=updated, failed=len(errors), errors="\n".join(errors)
            ))

        for tp in touched_plans:
            if hasattr(tp, "_compute_totals"):
                tp._compute_totals()
            if hasattr(tp, "_compute_category_summaries"):
                tp._compute_category_summaries()
            if hasattr(tp, "_compute_plan_notification_details"):
                tp._compute_plan_notification_details()
            if tp.state not in PBMS_BRANCH_EDITABLE_STATES and (created or updated):
                if hasattr(tp, "_log_audit_action"):
                    tp._log_audit_action(
                        "review_comment",
                        tp.state,
                        tp.state,
                        _("Updated %(updated)s line(s) and added %(created)s line(s) via Excel import.") % {
                            "updated": updated,
                            "created": created,
                        },
                    )

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Import Successful"),
                "message": _("%(updated)s line(s) updated and %(created)s line(s) imported into %(plan)s.") % {
                    "updated": updated,
                    "created": created,
                    "plan": plan.display_name if len(touched_plans) == 1 else _("%d plan(s)") % len(touched_plans),
                },
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def _get_float(self, val, field_name="Amount"):
        if val is None or val == "" or str(val).strip() == "":
            return 0.0
        val_str = str(val).replace(",", "").strip()
        try:
            return float(val_str)
        except (ValueError, TypeError):
            raise UserError(_("Invalid numeric input '%s' for '%s'. Numbers cannot contain text or character values.") % (val, field_name))

    def _get_int(self, val, field_name="Quantity"):
        if val is None or val == "" or str(val).strip() == "":
            return 0
        val_str = str(val).replace(",", "").strip()
        try:
            f = float(val_str)
            if f != int(f):
                raise UserError(_("Expected a whole number (integer) for '%s', but got '%s'.") % (field_name, val))
            return int(f)
        except (ValueError, TypeError):
            raise UserError(_("Invalid numeric input '%s' for '%s'. Whole numbers cannot contain text or character values.") % (val, field_name))

    def _get_text(self, val, field_name="Text", required=False):
        if val is None or str(val).strip() == "":
            if required:
                raise UserError(_("Field '%s' is required and cannot be empty.") % field_name)
            return ""
        s = str(val).strip()
        cleaned = s.replace(".", "").replace(",", "").replace("-", "").replace("+", "").replace(" ", "")
        if cleaned and cleaned.isdigit():
            raise UserError(_("Field '%s' cannot be purely numbers ('%s'). Please provide a valid text description.") % (field_name, s))
        return s

    def _find_master_by_name_or_code(self, model_name, value):
        val_str = str(value or "").strip()
        if not val_str:
            return self.env[model_name]
        Model = self.env[model_name]
        has_code = "code" in Model._fields
        if has_code:
            rec = Model.search(["|", ("name", "=ilike", val_str), ("code", "=ilike", val_str)], limit=1)
        else:
            rec = Model.search([("name", "=ilike", val_str)], limit=1)
        if not rec:
            # Handle exported shortened labels like "Demand" -> "Demand Deposit", "Saving" -> "Savings Deposit", "IFB" -> "IFB Deposit"
            candidates = Model.search([("name", "ilike", val_str)])
            if len(candidates) == 1:
                return candidates
            if candidates:
                starts = candidates.filtered(lambda r: (r.name or "").lower().startswith(val_str.lower()))
                return starts[:1] or candidates[:1]
        return rec

    def _import_deposit_row(self, row, plan, col_map=None):
        if col_map:
            item_val = self._cell(row, col_map, ("deposit type / product", "deposit type", "product name", "description"))
            if item_val is None or str(item_val).strip() == "":
                # Subtotal row in Deposit by District export has blank Deposit Type
                if self._cell(row, col_map, ("work unit name", "sol id")):
                    return 0, 0
            deposit_type = self._find_master_by_name_or_code("pbms.deposit.type", item_val)
            if not deposit_type:
                raise UserError(_("Unknown deposit product: '%s'") % (item_val or ""))
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Opening Balance"))
            months = self._extract_months(row, col_map, as_int=False)
        else:
            item_str_0 = str(row[0] or "").strip()
            item_str_1 = str(row[1] or "").strip() if len(row) > 1 else ""
            deposit_type = self._find_master_by_name_or_code("pbms.deposit.type", item_str_0)
            is_legacy = False
            if not deposit_type and item_str_1:
                deposit_type = self._find_master_by_name_or_code("pbms.deposit.type", item_str_1)
                if deposit_type:
                    is_legacy = True
            elif deposit_type and item_str_1:
                try:
                    float(item_str_1.replace(",", ""))
                except (ValueError, TypeError):
                    is_legacy = True
            if not deposit_type:
                raise UserError(_("Unknown deposit product: '%s'") % (item_str_0 or item_str_1))
            if is_legacy:
                ob = self._get_float(row[2], _("Opening Balance")) if len(row) > 2 else 0.0
                months = self._extract_months(row, None, as_int=False, fallback_start=3)
            else:
                ob = self._get_float(row[1], _("Opening Balance")) if len(row) > 1 else 0.0
                months = self._extract_months(row, None, as_int=False, fallback_start=2)

        vals = {
            "plan_id": plan.id,
            "line_type": "deposit",
            "source_unit_id": plan.org_unit_id.id,
            "deposit_type_id": deposit_type.id,
            "opening_balance": ob,
            **months,
        }
        return self._upsert_plan_line(
            plan,
            [("line_type", "=", "deposit"), ("deposit_type_id", "=", deposit_type.id)],
            vals,
            label=deposit_type.name,
        )

    def _import_customer_base_row(self, row, plan, col_map=None):
        if col_map:
            item_val = self._cell(row, col_map, ("customer type", "product name"))
            cat_str = str(self._cell(row, col_map, ("customer category",), "") or "").strip()
            if (item_val is None or str(item_val).strip() == "") and not cat_str:
                if self._cell(row, col_map, ("work unit name", "sol id")):
                    return 0, 0
            cust_type = self._find_master_by_name_or_code("pbms.customer.type", item_val)
            dep_type = self._find_master_by_name_or_code("pbms.deposit.type", item_val)
            if not cust_type and not dep_type:
                raise UserError(_("Unknown customer type or deposit product: '%s'") % (item_val or ""))
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Opening Balance"))
            months = self._extract_months(row, col_map, as_int=False)
        else:
            item_str_0 = str(row[0] or "").strip()
            item_str_1 = str(row[1] or "").strip() if len(row) > 1 else ""
            cust_type = self._find_master_by_name_or_code("pbms.customer.type", item_str_0)
            dep_type = self._find_master_by_name_or_code("pbms.deposit.type", item_str_0)
            is_legacy = False
            if not cust_type and not dep_type and item_str_1:
                cust_type = self._find_master_by_name_or_code("pbms.customer.type", item_str_1)
                dep_type = self._find_master_by_name_or_code("pbms.deposit.type", item_str_1)
                if cust_type or dep_type:
                    is_legacy = True
            elif (cust_type or dep_type) and item_str_1:
                col1_lower = item_str_1.lower()
                if any(w in col1_lower for w in ("acquisition", "quality", "customer", "dormant", "category")):
                    is_legacy = False
                elif self.env["pbms.customer.type"].search([("name", "=ilike", item_str_1)], limit=1):
                    is_legacy = True
            if not cust_type and not dep_type:
                raise UserError(_("Unknown customer type or deposit product: '%s'") % (item_str_0 or item_str_1))
            if is_legacy:
                cat_str = str(row[2] or "").strip() if len(row) > 2 else ""
                start_idx = 3
            else:
                cat_str = str(row[1] or "").strip() if len(row) > 1 else ""
                start_idx = 2
            ob = self._get_float(row[start_idx], _("Opening Balance")) if len(row) > start_idx else 0.0
            months = self._extract_months(row, None, as_int=False, fallback_start=start_idx + 1)

        base_type = "dormant_reduction" if any(w in cat_str.lower() for w in ("quality", "dormant", "reactivation")) else "new_acquisition"
        c_rec = cust_type or (self._find_master_by_name_or_code("pbms.customer.type", dep_type.name) if dep_type else False)
        d_rec = dep_type or (self._find_master_by_name_or_code("pbms.deposit.type", cust_type.name) if cust_type else False)

        match_dom = [("line_type", "=", "customer_base"), ("base_type", "=", base_type)]
        if c_rec:
            match_dom.append(("customer_type_id", "=", c_rec.id))
        elif d_rec:
            match_dom.append(("deposit_type_id", "=", d_rec.id))

        vals = {
            "plan_id": plan.id,
            "line_type": "customer_base",
            "source_unit_id": plan.org_unit_id.id,
            "customer_type_id": c_rec.id if c_rec else False,
            "deposit_type_id": d_rec.id if d_rec else False,
            "base_type": base_type,
            "opening_balance": ob,
            **months,
        }
        return self._upsert_plan_line(plan, match_dom, vals, label=(c_rec.name if c_rec else d_rec.name))

    def _import_fx_row(self, row, plan, col_map=None):
        if col_map:
            item_val = self._cell(row, col_map, ("fx source", "fx source name"))
            fx_type = self._find_master_by_name_or_code("pbms.fx.source.type", item_val)
            if not fx_type:
                raise UserError(_("Unknown FX source: '%s'") % (item_val or ""))
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Estimate"))
            months = self._extract_months(row, col_map, as_int=False)
        else:
            item_str_0 = str(row[0] or "").strip()
            item_str_1 = str(row[1] or "").strip() if len(row) > 1 else ""
            fx_type = self._find_master_by_name_or_code("pbms.fx.source.type", item_str_0)
            is_legacy = False
            if not fx_type and item_str_1:
                fx_type = self._find_master_by_name_or_code("pbms.fx.source.type", item_str_1)
                if fx_type:
                    is_legacy = True
            elif fx_type and item_str_1:
                try:
                    float(item_str_1.replace(",", ""))
                except (ValueError, TypeError):
                    is_legacy = True
            if not fx_type:
                raise UserError(_("Unknown FX source: '%s'") % (item_str_0 or item_str_1))
            if is_legacy:
                ob = self._get_float(row[2], _("Estimate")) if len(row) > 2 else 0.0
                months = self._extract_months(row, None, as_int=False, fallback_start=3)
            else:
                ob = self._get_float(row[1], _("Estimate")) if len(row) > 1 else 0.0
                months = self._extract_months(row, None, as_int=False, fallback_start=2)

        vals = {
            "plan_id": plan.id,
            "line_type": "fx",
            "source_unit_id": plan.org_unit_id.id,
            "fx_source_type": fx_type.id,
            "opening_balance": ob,
            **months,
        }
        return self._upsert_plan_line(
            plan,
            [("line_type", "=", "fx"), ("fx_source_type", "=", fx_type.id)],
            vals,
            label=fx_type.name,
        )

    def _import_digital_banking_row(self, row, plan, col_map=None):
        if col_map:
            item_val = self._cell(row, col_map, ("digital channel", "channel name"))
            ch = self._find_master_by_name_or_code("pbms.digital.channel", item_val)
            if not ch:
                raise UserError(_("Unknown digital channel: '%s'") % (item_val or ""))
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Estimate"))
            months = self._extract_months(row, col_map, as_int=False)
        else:
            item_str_0 = str(row[0] or "").strip()
            item_str_1 = str(row[1] or "").strip() if len(row) > 1 else ""
            ch = self._find_master_by_name_or_code("pbms.digital.channel", item_str_0)
            is_legacy = False
            if not ch and item_str_1:
                ch = self._find_master_by_name_or_code("pbms.digital.channel", item_str_1)
                if ch:
                    is_legacy = True
            elif ch and item_str_1:
                try:
                    float(item_str_1.replace(",", ""))
                except (ValueError, TypeError):
                    is_legacy = True
            if not ch:
                raise UserError(_("Unknown digital channel: '%s'") % (item_str_0 or item_str_1))
            if is_legacy:
                ob = self._get_float(row[2], _("Estimate")) if len(row) > 2 else 0.0
                months = self._extract_months(row, None, as_int=False, fallback_start=3)
            else:
                ob = self._get_float(row[1], _("Estimate")) if len(row) > 1 else 0.0
                months = self._extract_months(row, None, as_int=False, fallback_start=2)

        vals = {
            "plan_id": plan.id,
            "line_type": "digital_banking",
            "source_unit_id": plan.org_unit_id.id,
            "channel_id": ch.id,
            "opening_balance": ob,
            **months,
        }
        return self._upsert_plan_line(
            plan,
            [("line_type", "=", "digital_banking"), ("channel_id", "=", ch.id)],
            vals,
            label=ch.name,
        )

    def _import_expense_row(self, row, plan, col_map=None):
        remark = None
        if col_map:
            item_val = self._cell(row, col_map, ("description", "expense description", "expense account", "expense account name"))
            acc = self._find_master_by_name_or_code("pbms.expense.account", item_val)
            if not acc:
                raise UserError(_("Unknown expense account: '%s'") % (item_val or ""))
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Estimate"))
            months = self._extract_months(row, col_map, as_int=False)
            raw_remark = self._cell(row, col_map, ("remark", "remarks", "justification"))
            if raw_remark is not None:
                remark = str(raw_remark or "").strip()
        else:
            item_str_0 = str(row[0] or "").strip()
            item_str_1 = str(row[1] or "").strip() if len(row) > 1 else ""
            acc = self._find_master_by_name_or_code("pbms.expense.account", item_str_0)
            is_legacy = False
            if not acc and item_str_1:
                acc = self._find_master_by_name_or_code("pbms.expense.account", item_str_1)
                if acc:
                    is_legacy = True
            elif acc and item_str_1:
                try:
                    float(item_str_1.replace(",", ""))
                except (ValueError, TypeError):
                    is_legacy = True
            if not acc:
                raise UserError(_("Unknown expense account: '%s'") % (item_str_0 or item_str_1))
            if is_legacy:
                ob = self._get_float(row[2], _("Estimate")) if len(row) > 2 else 0.0
                months = self._extract_months(row, None, as_int=False, fallback_start=3)
            else:
                ob = self._get_float(row[1], _("Estimate")) if len(row) > 1 else 0.0
                months = self._extract_months(row, None, as_int=False, fallback_start=2)

        vals = {
            "plan_id": plan.id,
            "line_type": "general_expense",
            "source_unit_id": plan.org_unit_id.id,
            "expense_account_id": acc.id,
            "opening_balance": ob,
            **months,
        }
        if remark is not None:
            vals["other_justification"] = remark
        return self._upsert_plan_line(
            plan,
            [("line_type", "=", "general_expense"), ("expense_account_id", "=", acc.id)],
            vals,
            label=acc.name,
        )

    def _import_manpower_row(self, row, plan, col_map=None):
        if col_map:
            pos_type_name = self._get_text(self._cell(row, col_map, ("type of position", "position type"), ""), _("Position Type"), required=True)
            job_title = self._get_text(self._cell(row, col_map, ("job title",), ""), _("Job Title"), required=True)
            emp_type_raw = str(self._cell(row, col_map, ("type of employment", "employment type"), "") or "").strip().lower()
            reason_cat_str = str(self._cell(row, col_map, ("reason for the proposed",), "") or "").strip()
            remarks_val = self._cell(row, col_map, ("remarks / details", "justification reason", "justification"), "")
            reason = self._get_text(remarks_val, _("Reason")) if remarks_val not in (None, "") else ""
            months = self._extract_months(row, col_map, as_int=True)
            monthly_comp = self._get_float(self._cell(row, col_map, ("base salary", "monthly compensation"), 0.0), _("Monthly Compensation"))
        else:
            pos_type_name = self._get_text(row[0], _("Position Type"), required=True)
            job_title = self._get_text(row[1], _("Job Title"), required=True)
            emp_type_raw = ""
            reason_cat_str = ""
            months = self._extract_months(row, None, as_int=True, fallback_start=3)
            monthly_comp = self._get_float(row[15], _("Monthly Compensation")) if len(row) > 15 else 0.0
            reason = self._get_text(row[16], _("Reason")) if len(row) > 16 else ""

        pos_type = self.env["pbms.position.type"].search([
            "|", ("code", "=ilike", pos_type_name), ("name", "=ilike", pos_type_name)
        ], limit=1)
        job = self.env["hr.job"].search([("name", "=ilike", job_title)], limit=1)

        p_code = (
            "new"
            if ((pos_type and (pos_type.is_new_position or pos_type.code in ("new", "new_position")))
                or ("new" in pos_type_name.lower()))
            else "additional"
        )

        if p_code != "new" and not job:
            job = self.env["hr.job"].search([("name", "ilike", job_title)], limit=1)
            if not job:
                raise UserError(_("Job Position '%s' was not found in HR Job Positions. Please make sure the job title exists or select 'New Position'.") % job_title)

        vals = {
            "plan_id": plan.id,
            "line_type": "manpower",
            "source_unit_id": plan.org_unit_id.id,
            "position_type_id": pos_type.id if pos_type else False,
            "position_type": p_code,
            "job_id": job.id if job else False,
            "new_job_title": job_title if (p_code == "new" or not job) else False,
            "base_salary": monthly_comp,
            **months,
        }
        if emp_type_raw in ("permanent", "contract", "temporary", "part_time"):
            vals["employment_type"] = emp_type_raw
        if reason:
            vals["other_justification"] = reason
        if reason_cat_str and "pbms.justification.category" in self.env:
            j_cat = self.env["pbms.justification.category"].search([("name", "=ilike", reason_cat_str)], limit=1)
            if j_cat:
                vals["justification_category_id"] = j_cat.id

        if col_map:
            for hdr, fld in (
                ("promotion", "fulfillment_promotion"),
                ("transfer", "fulfillment_transfer"),
                ("lateral", "fulfillment_lateral"),
                ("external vacancy", "fulfillment_external"),
            ):
                s_val = self._cell(row, col_map, (hdr,))
                if s_val not in (None, ""):
                    vals[fld] = self._get_int(s_val, hdr.title())

        if p_code == "new":
            if job:
                match_dom = [("line_type", "=", "manpower"), ("position_type", "=", "new"), "|", ("new_job_title", "=ilike", job_title), ("job_id", "=", job.id)]
            else:
                match_dom = [("line_type", "=", "manpower"), ("position_type", "=", "new"), ("new_job_title", "=ilike", job_title)]
        elif job:
            match_dom = [("line_type", "=", "manpower"), ("job_id", "=", job.id)]
        else:
            match_dom = [("line_type", "=", "manpower"), ("new_job_title", "=ilike", job_title)]

        return self._upsert_plan_line(plan, match_dom, vals, label=job_title)

    def _import_fixed_asset_row(self, row, plan, col_map=None):
        Line = self.env["pbms.plan.category.line"]
        if col_map:
            cat_name = self._get_text(self._cell(row, col_map, ("fixed asset category", "asset category"), ""), _("Asset Category"), required=True)
            raw_desc = self._cell(row, col_map, ("item description",), "")
            desc = self._get_text(raw_desc, _("Item Description")) if raw_desc not in (None, "") else ""
            nat_str = str(self._cell(row, col_map, ("nature of the request", "nature"), "") or "").strip().lower()
            unit_cost = self._get_float(self._cell(row, col_map, ("estimated unit price", "unit cost"), 0.0), _("Estimated Unit Price"))
            raw_purpose = self._cell(row, col_map, ("users position or purpose of the item", "purpose / justification", "purpose"), "")
            purpose_str = self._get_text(raw_purpose, _("Purpose")) if raw_purpose not in (None, "") else ""

            has_q_cols = any(k in col_map for k in ("q1 qty", "qi", "q1"))
            if has_q_cols:
                q1 = self._get_int(self._cell(row, col_map, ("q1 qty", "qi", "q1"), 0), _("Q1 Quantity"))
                q2 = self._get_int(self._cell(row, col_map, ("q2 qty", "qii", "q2"), 0), _("Q2 Quantity"))
                q3 = self._get_int(self._cell(row, col_map, ("q3 qty", "qiii", "q3"), 0), _("Q3 Quantity"))
                q4 = self._get_int(self._cell(row, col_map, ("q4 qty", "qiv", "q4"), 0), _("Q4 Quantity"))
                qty = self._get_int(self._cell(row, col_map, ("endorser quantity", "quantity requested", "qty"), q1 + q2 + q3 + q4), _("Quantity"))
                if (q1 + q2 + q3 + q4) == 0 and qty > 0:
                    q1 = qty
            else:
                qty = self._get_int(self._cell(row, col_map, ("endorser quantity", "quantity requested", "qty"), 0), _("Quantity"))
                q1, q2, q3, q4 = qty, 0, 0, 0
        else:
            cat_name = self._get_text(row[0], _("Asset Category"), required=True)
            desc = self._get_text(row[1], _("Item Description")) if len(row) > 1 else ""
            qty = self._get_int(row[2], _("Quantity")) if len(row) > 2 else 0
            unit_cost = self._get_float(row[3], _("Estimated Unit Price")) if len(row) > 3 else 0.0
            q1 = self._get_int(row[4], _("Q1 Quantity")) if len(row) > 4 else 0
            q2 = self._get_int(row[5], _("Q2 Quantity")) if len(row) > 5 else 0
            q3 = self._get_int(row[6], _("Q3 Quantity")) if len(row) > 6 else 0
            q4 = self._get_int(row[7], _("Q4 Quantity")) if len(row) > 7 else 0
            purpose_str = self._get_text(row[8], _("Purpose")) if len(row) > 8 else ""
            nat_str = ""
            has_q_cols = True
            if (q1 + q2 + q3 + q4) == 0 and qty > 0:
                q1 = qty

        job = self.env["hr.job"].search([("name", "=ilike", purpose_str)], limit=1) if purpose_str else False
        fa_cat = self.env["pbms.fixed.asset.category"].search([
            "|", ("code", "=ilike", cat_name), ("name", "=ilike", cat_name)
        ], limit=1)
        if not fa_cat:
            raise UserError(_("Fixed Asset Category '%s' was not found.") % cat_name)

        subcat = False
        if desc and "pbms.fixed.asset.subcategory" in self.env:
            subcat = self.env["pbms.fixed.asset.subcategory"].search([
                ("category_id", "=", fa_cat.id),
                ("name", "=ilike", desc),
            ], limit=1)

        nature_val = "replacement" if "replace" in nat_str else ("new" if "new" in nat_str else False)

        # Find matching existing line cleanly for update mode
        match_dom = [("line_type", "=", "fixed_asset"), ("category_id", "=", fa_cat.id)]
        if subcat:
            match_dom.append("|")
            match_dom.append(("item_description_id", "=", subcat.id))
            match_dom.append(("item_description", "=ilike", desc))
        elif desc:
            match_dom.append(("item_description", "=ilike", desc))
        if job:
            specific_dom = list(match_dom) + [("purpose", "=", job.id)]
            if nature_val:
                specific_dom.append(("nature", "=", nature_val))
            existing = Line.search([("plan_id", "=", plan.id)] + specific_dom, limit=1) if self.import_mode == "update" else False
            if existing:
                match_dom = specific_dom
        elif nature_val:
            match_dom.append(("nature", "=", nature_val))

        if self.import_mode == "update" and col_map and not has_q_cols:
            existing_line = Line.search([("plan_id", "=", plan.id)] + match_dom, limit=1)
            if existing_line:
                cur_sum = int((existing_line.fa_q1 or 0) + (existing_line.fa_q2 or 0) + (existing_line.fa_q3 or 0) + (existing_line.fa_q4 or 0))
                if cur_sum == qty:
                    q1 = int(existing_line.fa_q1 or 0)
                    q2 = int(existing_line.fa_q2 or 0)
                    q3 = int(existing_line.fa_q3 or 0)
                    q4 = int(existing_line.fa_q4 or 0)

        vals = {
            "plan_id": plan.id,
            "line_type": "fixed_asset",
            "source_unit_id": plan.org_unit_id.id,
            "category_id": fa_cat.id,
            "item_description": desc or cat_name,
            "estimated_unit_price": unit_cost,
            "fa_q1": q1,
            "fa_q2": q2,
            "fa_q3": q3,
            "fa_q4": q4,
            "purpose": job.id if job else False,
        }
        if nature_val:
            vals["nature"] = nature_val
        if subcat:
            vals["item_description_id"] = subcat.id

        return self._upsert_plan_line(plan, match_dom, vals, label=(desc or cat_name))

    def _import_credit_portfolio_row(self, row, plan, col_map=None):
        if col_map:
            item_val = self._cell(row, col_map, ("portfolio item", "portfolio item name", "source of income"))
            basis_raw = str(self._cell(row, col_map, ("totals basis",), "") or "").strip().lower()
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Estimate"))
            months = self._extract_months(row, col_map, as_int=False)
        else:
            item_val = row[0] if len(row) > 0 else ""
            basis_raw = str(row[1] or "").strip().lower() if len(row) > 1 else ""
            ob = self._get_float(row[2], _("Estimate")) if len(row) > 2 else 0.0
            months = self._extract_months(row, None, as_int=False, fallback_start=3)

        cp_item = self._find_master_by_name_or_code("pbms.credit.portfolio.item", item_val)
        if not cp_item:
            raise UserError(_("Unknown income / credit portfolio item: '%s'") % (item_val or ""))
        vals = {
            "plan_id": plan.id,
            "line_type": "credit_portfolio",
            "source_unit_id": plan.org_unit_id.id,
            "credit_portfolio_item_id": cp_item.id,
            "opening_balance": ob,
            **months,
        }
        if basis_raw:
            vals["totals_basis"] = "last_month" if "last" in basis_raw else "sum_of_months"
        return self._upsert_plan_line(
            plan,
            [("line_type", "=", "credit_portfolio"), ("credit_portfolio_item_id", "=", cp_item.id)],
            vals,
            label=cp_item.name,
        )

    def _import_initiative_budget_row(self, row, plan, col_map=None):
        if col_map:
            iname = self._get_text(self._cell(row, col_map, ("initiative name",), ""), _("Initiative Name"), required=True)
            raw_desc = self._cell(row, col_map, ("description / justification", "description"), "")
            idesc = str(raw_desc or "").strip()
            icost_raw = self._cell(row, col_map, ("initiative cost",))
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Estimate"))
            months = self._extract_months(row, col_map, as_int=False)
            icost = self._get_float(icost_raw, _("Initiative Cost")) if icost_raw not in (None, "") else sum(months.values())
        else:
            iname = self._get_text(row[0], _("Initiative Name"), required=True)
            idesc = str(row[1] or "").strip() if len(row) > 1 else ""
            ob = self._get_float(row[2], _("Estimate")) if len(row) > 2 else 0.0
            months = self._extract_months(row, None, as_int=False, fallback_start=3)
            icost = sum(months.values())

        vals = {
            "plan_id": plan.id,
            "line_type": "initiative_budget",
            "source_unit_id": plan.org_unit_id.id,
            "initiative_name": iname,
            "initiative_description": idesc,
            "initiative_cost": icost,
            "opening_balance": ob,
            **months,
        }
        return self._upsert_plan_line(
            plan,
            [("line_type", "=", "initiative_budget"), ("initiative_name", "=ilike", iname)],
            vals,
            label=iname,
        )

    def _import_loan_disbursement_row(self, row, plan, col_map=None):
        if col_map:
            flow_val = str(self._cell(row, col_map, ("loan disbursement & collection", "flow type"), "") or "").strip()
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Estimate"))
            months = self._extract_months(row, col_map, as_int=False)
        else:
            flow_val = str(row[0] or "").strip() if len(row) > 0 else ""
            ob = self._get_float(row[2], _("Estimate")) if len(row) > 2 else 0.0
            months = self._extract_months(row, None, as_int=False, fallback_start=3)

        flow_type = "collection" if "coll" in flow_val.lower() else ("disbursement" if "disb" in flow_val.lower() else False)
        ldc = self._find_master_by_name_or_code("pbms.loan.disbursement.collection", flow_val)
        if not ldc and flow_type:
            ldc = self.env["pbms.loan.disbursement.collection"].search([("flow_type", "=", flow_type)], limit=1)
        if not ldc and not flow_type:
            raise UserError(_("Unknown loan disbursement/collection item: '%s'") % flow_val)

        vals = {
            "plan_id": plan.id,
            "line_type": "loan_disbursement_collection",
            "source_unit_id": plan.org_unit_id.id,
            "loan_disbursement_collection_id": ldc.id if ldc else False,
            "loan_flow_type": (ldc.flow_type if ldc and ldc.flow_type else flow_type),
            "opening_balance": ob,
            **months,
        }
        match_dom = [("line_type", "=", "loan_disbursement_collection")]
        if ldc:
            match_dom.append(("loan_disbursement_collection_id", "=", ldc.id))
        else:
            match_dom.append(("loan_flow_type", "=", flow_type))
        return self._upsert_plan_line(plan, match_dom, vals, label=flow_val)

    def _import_loan_outstanding_row(self, row, plan, col_map=None):
        if col_map:
            prod_val = self._cell(row, col_map, ("loan product", "product name", "product code"))
            prod = self._find_master_by_name_or_code("pbms.loan.product", prod_val)
            ob = self._get_float(self._cell(row, col_map, ("estimate", "opening balance"), 0.0), _("Estimate"))
            months = self._extract_months(row, col_map, as_int=False)
        else:
            code_val = str(row[0] or "").strip() if len(row) > 0 else ""
            name_val = str(row[1] or "").strip() if len(row) > 1 else ""
            prod = self._find_master_by_name_or_code("pbms.loan.product", code_val) or self._find_master_by_name_or_code("pbms.loan.product", name_val)
            prod_val = name_val or code_val
            ob = self._get_float(row[2], _("Estimate")) if len(row) > 2 else 0.0
            months = self._extract_months(row, None, as_int=False, fallback_start=3)

        if not prod:
            raise UserError(_("Unknown loan product: '%s'") % (prod_val or ""))
        vals = {
            "plan_id": plan.id,
            "line_type": "loan_outstanding",
            "source_unit_id": plan.org_unit_id.id,
            "loan_product_id": prod.id,
            "opening_balance": ob,
            **months,
        }
        return self._upsert_plan_line(
            plan,
            [("line_type", "=", "loan_outstanding"), ("loan_product_id", "=", prod.id)],
            vals,
            label=prod.name,
        )
