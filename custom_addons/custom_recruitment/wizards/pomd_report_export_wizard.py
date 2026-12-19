# -*- coding: utf-8 -*-

import base64
import io
import json
from copy import copy
from datetime import date

import openpyxl
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class PomdValidationIssueLine(models.TransientModel):
    _name = "pomd.validation.issue.line"
    _description = "POMD Export Validation Issue"

    wizard_id = fields.Many2one("pomd.standardized.export.wizard", ondelete="cascade")
    severity = fields.Selection(
        [("error", "Error"), ("warning", "Warning")],
        string="Severity",
        required=True,
        readonly=True,
    )
    section = fields.Char(string="Section", readonly=True)
    record_ref = fields.Char(string="Record / Employee", readonly=True)
    issue_detail = fields.Char(string="Validation Message", readonly=True)
    res_model = fields.Char(string="Source Model", readonly=True)
    res_id = fields.Integer(string="Source Record ID", readonly=True)

    def unlink(self):
        if not self.env.context.get("pomd_clear_lines"):
            self.env["pomd.standardized.export.wizard"]._exclude_unlinked_lines(self)
        return super().unlink()

    def action_exclude_line(self):
        """Exclude this problematic record from the export dataset and re-validate immediately."""
        self.ensure_one()
        return self.wizard_id._exclude_single_line(self)


class PomdPreviewLine(models.TransientModel):
    _name = "pomd.standardized.preview.line"
    _description = "POMD Export Preview Row"

    wizard_id = fields.Many2one("pomd.standardized.export.wizard", ondelete="cascade")
    section = fields.Char(string="Section", readonly=True)
    reference = fields.Char(string="Ref / ID", readonly=True)
    employee_or_position = fields.Char(string="Employee / Position", readonly=True)
    work_unit = fields.Char(string="Work Unit", readonly=True)
    department = fields.Char(string="Directorate / Department", readonly=True)
    effective_date = fields.Char(string="Date", readonly=True)
    metric_summary = fields.Char(string="Details / Grade / Status", readonly=True)
    res_model = fields.Char(string="Source Model", readonly=True)
    res_id = fields.Integer(string="Source Record ID", readonly=True)

    def unlink(self):
        if not self.env.context.get("pomd_clear_lines"):
            self.env["pomd.standardized.export.wizard"]._exclude_unlinked_lines(self)
        return super().unlink()

    def action_exclude_line(self):
        """Exclude this record from the export dataset and refresh preview/validation."""
        self.ensure_one()
        return self.wizard_id._exclude_single_line(self)


class PomdStandardizedExportWizard(models.TransientModel):
    """FR-REC-086: Custom Template Data Exporting (POMD Standardized Reporting)."""
    _name = "pomd.standardized.export.wizard"
    _inherit = ["hr.bunna.excel.report.mixin"]
    _description = "POMD Standardized Reporting & Export Wizard"

    year = fields.Selection(
        selection="_get_year_selection",
        string="Reporting Year",
        default=lambda self: str(fields.Date.context_today(self).year),
    )
    quarter = fields.Selection(
        [
            ("all", "Full Year / Custom Range"),
            ("1", "Q1 (Jan - Mar)"),
            ("2", "Q2 (Apr - Jun)"),
            ("3", "Q3 (Jul - Sep)"),
            ("4", "Q4 (Oct - Dec)"),
        ],
        string="Quarter",
        default="all",
    )
    date_from = fields.Date(
        string="Date From",
        required=True,
        default=lambda self: date(fields.Date.context_today(self).year, 1, 1),
    )
    date_to = fields.Date(
        string="Date To",
        required=True,
        default=fields.Date.context_today,
    )

    scope_level = fields.Selection(
        [
            ("corporate", "Bank-wide (Corporate)"),
            ("department", "Specific Directorate / Department"),
            ("operating_unit", "Specific Operating Unit / Branch"),
        ],
        string="Reporting Scope",
        default="corporate",
        required=True,
    )
    department_id = fields.Many2one("hr.department", string="Directorate / Department")
    operating_unit_id = fields.Many2one("operating.unit", string="Operating Unit / Branch")
    include_pending_movements = fields.Boolean(
        string="Include Pending / Rejected Requests in Movement Sheets",
        default=False,
        help="By default, POMD reports export officially completed transfers and promotions only.",
    )
    template_mode = fields.Selection(
        [
            ("standard", "Built-in Bunna POMD Standardized Template"),
            ("custom", "Uploaded Custom POMD Excel Template (.xlsx)"),
        ],
        string="Template Format",
        default="standard",
        required=True,
    )
    custom_template_file = fields.Binary(string="Upload POMD Template (.xlsx)")
    custom_template_filename = fields.Char(string="Template Filename")
    prepared_by = fields.Char(
        string="Prepared By",
        default=lambda self: self.env.user.name or "",
    )
    proceed_with_warnings = fields.Boolean(
        string="Confirm Export Despite Non-Blocking Warnings",
        default=True,
    )

    # Preview & Validation state
    preview_ready = fields.Boolean(string="Preview Loaded", default=False)
    preview_summary_html = fields.Html(string="Preview Summary", readonly=True)
    validation_error_count = fields.Integer(string="Blocking Errors", readonly=True)
    validation_warning_count = fields.Integer(string="Warnings", readonly=True)
    validation_issue_ids = fields.One2many("pomd.validation.issue.line", "wizard_id", string="Validation Issues")
    preview_line_ids = fields.One2many("pomd.standardized.preview.line", "wizard_id", string="Data Preview")
    excluded_record_keys = fields.Text(string="Excluded Record Keys", default="[]")
    excluded_record_count = fields.Integer(string="Excluded Records", compute="_compute_excluded_record_count")

    excel_file = fields.Binary(string="POMD Report (.xlsx)", readonly=True)
    file_name = fields.Char(string="File Name", readonly=True)

    @api.depends("excluded_record_keys")
    def _compute_excluded_record_count(self):
        for rec in self:
            try:
                items = json.loads(rec.excluded_record_keys or "[]")
            except (TypeError, ValueError):
                items = []
            rec.excluded_record_count = len(items)

    def _get_excluded_map(self):
        """Return mapping {res_model: set(res_ids)} for records removed during review."""
        self.ensure_one()
        try:
            items = json.loads(self.excluded_record_keys or "[]")
        except (TypeError, ValueError):
            items = []
        excluded = {}
        for item in items:
            if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] and item[1]:
                excluded.setdefault(item[0], set()).add(int(item[1]))
        return excluded

    def _add_excluded_records(self, pairs):
        """Persist (res_model, res_id) pairs to exclude from validation and Excel generation."""
        self.ensure_one()
        try:
            items = json.loads(self.excluded_record_keys or "[]")
        except (TypeError, ValueError):
            items = []
        existing = {(it[0], int(it[1])) for it in items if isinstance(it, (list, tuple)) and len(it) == 2}
        changed = False
        for model_name, rec_id in pairs:
            if model_name and rec_id and (model_name, int(rec_id)) not in existing:
                existing.add((model_name, int(rec_id)))
                items.append([model_name, int(rec_id)])
                changed = True
        if changed:
            self.excluded_record_keys = json.dumps(items)

    @api.model
    def _exclude_unlinked_lines(self, lines):
        for wiz in lines.mapped("wizard_id"):
            wiz_lines = lines.filtered(lambda l: l.wizard_id == wiz and l.res_model and l.res_id)
            if wiz_lines:
                wiz._add_excluded_records([(l.res_model, l.res_id) for l in wiz_lines])

    def _exclude_single_line(self, line):
        self.ensure_one()
        if not line.res_model or not line.res_id:
            raise UserError(_("This issue is a configuration setting and not linked to a removable data record."))
        self._add_excluded_records([(line.res_model, line.res_id)])
        return self.action_retrieve_preview()

    def action_restore_excluded(self):
        """Restore all records previously deleted/excluded during review and re-validate."""
        self.ensure_one()
        self.excluded_record_keys = "[]"
        return self.action_retrieve_preview()

    @api.model
    def _get_year_selection(self):
        cur_y = fields.Date.context_today(self).year
        return [(str(y), str(y)) for y in range(cur_y + 1, cur_y - 6, -1)]

    @api.onchange("year", "quarter")
    def _onchange_period_dates(self):
        if not self.year:
            return
        y = int(self.year)
        if self.quarter in ("1", "2", "3", "4"):
            q = int(self.quarter)
            m_start = (q - 1) * 3 + 1
            m_end = q * 3
            end_day = 31 if m_end in (3, 12) else 30
            self.date_from = date(y, m_start, 1)
            self.date_to = date(y, m_end, end_day)
        else:
            self.date_from = date(y, 1, 1)
            self.date_to = date(y, 12, 31)

    @api.onchange("scope_level")
    def _onchange_scope_level(self):
        if self.scope_level == "corporate":
            self.department_id = False
            self.operating_unit_id = False
        elif self.scope_level == "department":
            self.operating_unit_id = False
        elif self.scope_level == "operating_unit":
            self.department_id = False

    def _resolve_scope_ous(self):
        """Resolve allowed and selected operating.unit IDs respecting user authorization."""
        EffSvc = self.env["recruitment.efficiency.dashboard.service"]
        allowed_ou_ids = EffSvc._get_allowed_ou_ids()
        ou_domain = [("active", "=", True)]
        if allowed_ou_ids is not None:
            ou_domain.append(("id", "in", allowed_ou_ids or [-1]))
        if self.scope_level == "department" and self.department_id:
            ou_domain.append(("department", "=", self.department_id.id))
        elif self.scope_level == "operating_unit" and self.operating_unit_id:
            ou_domain.append(("id", "=", self.operating_unit_id.id))
        return self.env["operating.unit"].sudo().search(ou_domain, order="name asc")

    def _gather_pomd_dataset(self):
        """Retrieve live real-time dataset across Workforce, Vacancies, Transfers, and Promotions."""
        self.ensure_one()
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValidationError(_("Date From cannot be later than Date To."))

        excluded = self._get_excluded_map()
        excluded_ou_ids = excluded.get("operating.unit", set())
        excluded_emp_ids = excluded.get("hr.employee", set())
        excluded_vac_ids = excluded.get("job.vacancy", set())
        excluded_tr_ids = excluded.get("hr.transfer.tracking.report", set())
        excluded_pr_ids = excluded.get("hr.promotion.tracking.report", set())

        scoped_ous = self._resolve_scope_ous()
        if excluded_ou_ids:
            scoped_ous = scoped_ous.filtered(lambda u: u.id not in excluded_ou_ids)
        scoped_ou_ids = scoped_ous.ids
        scoped_ou_set = set(scoped_ou_ids)

        # 1. Active Employees in Scope
        emp_domain = [("active", "=", True)]
        if scoped_ou_ids:
            emp_domain.extend([
                "|",
                ("default_operating_unit_id", "in", scoped_ou_ids),
                "&",
                ("default_operating_unit_id", "=", False),
                ("operating_unit_ids", "in", scoped_ou_ids),
            ])
        else:
            emp_domain.append(("id", "=", -1))
        employees = self.env["hr.employee"].sudo().search(emp_domain, order="name asc")
        if excluded_emp_ids:
            employees = employees.filtered(lambda e: e.id not in excluded_emp_ids)

        # 2. Establishment Summary via Manpower Dashboard Service
        manpower_svc = self.env["recruitment.manpower.dashboard.service"]
        est_rows_all = manpower_svc.get_dashboard_metrics(
            level="workunit" if self.scope_level == "operating_unit" and self.operating_unit_id else "corporate",
            workunit_id=self.operating_unit_id.id if self.scope_level == "operating_unit" and self.operating_unit_id else None,
        ).get("table_rows", [])
        est_by_ou = {}
        for er in est_rows_all:
            ou_id = er.get("operating_unit_id")
            if ou_id not in scoped_ou_set:
                continue
            if ou_id not in est_by_ou:
                est_by_ou[ou_id] = {
                    "operating_unit": er.get("operating_unit_name") or "",
                    "directorate": er.get("district_name") or "",
                    "baseline": 0,
                    "approved_plan": 0,
                    "exceptional": 0,
                    "authorized": 0,
                    "active": 0,
                    "vacant": 0,
                    "male": 0,
                    "female": 0,
                }
            b = est_by_ou[ou_id]
            b["baseline"] += er.get("baseline_count") or 0
            b["approved_plan"] += er.get("approved_plan_count") or 0
            b["exceptional"] += er.get("exceptional_vacant_count") or 0
            b["authorized"] += er.get("total_headcount") or 0
            b["active"] += er.get("active_employee_count") or 0
            b["vacant"] += er.get("vacant_position_count") or 0

        for emp in employees:
            ou = emp.default_operating_unit_id or (emp.operating_unit_ids[:1] if emp.operating_unit_ids else False)
            if ou and ou.id in est_by_ou:
                if emp.gender == "male":
                    est_by_ou[ou.id]["male"] += 1
                elif emp.gender == "female":
                    est_by_ou[ou.id]["female"] += 1
        est_unit_rows = sorted(est_by_ou.values(), key=lambda r: r["operating_unit"])

        # 3. Recruitment & Time-to-Fill in Period & Scope
        eff_svc = self.env["recruitment.efficiency.dashboard.service"]
        q_arg = int(self.quarter) if self.quarter in ("1", "2", "3", "4") else None
        y_arg = int(self.year) if self.year else None
        eff_data = eff_svc.get_efficiency_metrics(
            year=y_arg,
            quarter=q_arg,
            department_id=self.department_id.id if self.scope_level == "department" and self.department_id else None,
            operating_unit_id=self.operating_unit_id.id if self.scope_level == "operating_unit" and self.operating_unit_id else None,
        )
        # Filter vacancy rows strictly within [date_from, date_to] on open or fill date if custom dates differ
        vacancy_rows = []
        for vr in eff_data.get("vacancy_rows", []):
            if excluded_vac_ids and vr.get("id") in excluded_vac_ids:
                continue
            open_s = vr.get("opening_date") or ""
            fill_s = vr.get("filled_date") or ""
            d_from_s = str(self.date_from)
            d_to_s = str(self.date_to)
            if (open_s and d_from_s <= open_s <= d_to_s) or (fill_s and d_from_s <= fill_s <= d_to_s):
                vacancy_rows.append(vr)

        # 4. Transfers & Promotions (FR-REC-085 models)
        tr_domain = [
            ("effective_date", ">=", self.date_from),
            ("effective_date", "<=", self.date_to),
        ]
        if not self.include_pending_movements:
            tr_domain.append(("is_completed", "=", True))
        if self.scope_level != "corporate":
            tr_domain.extend([
                "|",
                ("to_operating_unit_id", "in", scoped_ou_ids or [-1]),
                ("from_operating_unit_id", "in", scoped_ou_ids or [-1]),
            ])
        transfers = self.env["hr.transfer.tracking.report"].sudo().search(tr_domain, order="effective_date desc, id desc")
        promotions = self.env["hr.promotion.tracking.report"].sudo().search(tr_domain, order="effective_date desc, id desc")
        if excluded_tr_ids:
            transfers = transfers.filtered(lambda t: t.id not in excluded_tr_ids)
        if excluded_pr_ids:
            promotions = promotions.filtered(lambda p: p.id not in excluded_pr_ids)

        return {
            "scoped_ous": scoped_ous,
            "employees": employees,
            "est_unit_rows": est_unit_rows,
            "eff_summary": eff_data.get("summary", {}),
            "vacancy_rows": vacancy_rows,
            "transfers": transfers,
            "promotions": promotions,
        }

    def _validate_dataset(self, data):
        """Validate mandatory fields, duplicate Employee IDs, and OU/Position/Grade consistency."""
        issues = []
        employees = data["employees"]

        def _add_issue(severity, section, record_ref, issue_detail, res_model=False, res_id=0):
            issues.append({
                "severity": severity,
                "section": section,
                "record_ref": record_ref,
                "issue_detail": issue_detail,
                "res_model": res_model,
                "res_id": res_id,
            })

        # 1. Duplicate Employee Identification Check
        seen_codes = {}
        for emp in employees:
            emp_ref = emp.name or f"Employee #{emp.id}"
            code = (emp.identification_id or emp.employee_identification or "").strip()
            if not code:
                _add_issue("warning", "Employee Master", emp_ref, _("Missing Employee Identification ID."), "hr.employee", emp.id)
            else:
                if code in seen_codes:
                    _add_issue(
                        "error",
                        "Employee Master",
                        f"{emp.name} ({code})",
                        _("Duplicate Employee ID '%s' also found on '%s'.") % (code, seen_codes[code]),
                        "hr.employee",
                        emp.id,
                    )
                else:
                    seen_codes[code] = emp.name

            if not emp.default_operating_unit_id:
                _add_issue("warning", "Employee Master", emp_ref, _("Missing Default Operating Unit / Work Unit."), "hr.employee", emp.id)
            if not (emp.job_position or emp.job_id):
                _add_issue("warning", "Employee Master", emp_ref, _("Missing Job Position."), "hr.employee", emp.id)
            if not emp.job_grade:
                _add_issue("warning", "Employee Master", emp_ref, _("Missing Job Grade."), "hr.employee", emp.id)

        # 2. Operating Unit -> Department Consistency
        for ou in data["scoped_ous"]:
            if not ou.department:
                _add_issue("warning", "Operating Units", ou.name, _("Operating Unit has no Department / Directorate linked."), "operating.unit", ou.id)

        # 3. Movement Snapshot Completeness
        for t in data["transfers"][:100]:
            if not t.to_operating_unit_id or not t.effective_date:
                _add_issue(
                    "warning",
                    "Transfers",
                    f"{t.employee_name} ({t.reference_no})",
                    _("Transfer record is missing New Operating Unit or Effective Date."),
                    "hr.transfer.tracking.report",
                    t.id,
                )
        for p in data["promotions"][:100]:
            if not p.to_job_id or not p.to_grade_id or not p.effective_date:
                _add_issue(
                    "warning",
                    "Promotions",
                    f"{p.employee_name} ({p.reference_no})",
                    _("Promotion record is missing New Position, New Grade, or Effective Date."),
                    "hr.promotion.tracking.report",
                    p.id,
                )

        if self.template_mode == "custom" and not self.custom_template_file:
            _add_issue(
                "error",
                "Template",
                "Custom Template",
                _("Please upload a valid .xlsx POMD template file or switch to Built-in Standardized Template."),
            )

        return issues

    def action_retrieve_preview(self):
        """Retrieve latest live HR/Recruitment data, run validation, and populate preview."""
        self.ensure_one()
        data = self._gather_pomd_dataset()
        issues = self._validate_dataset(data)
        issues.sort(key=lambda i: (0 if i["severity"] == "error" else 1, i.get("section") or "", i.get("record_ref") or ""))

        err_cnt = sum(1 for i in issues if i["severity"] == "error")
        warn_cnt = sum(1 for i in issues if i["severity"] == "warning")

        preview_vals = []
        for vr in data["vacancy_rows"][:15]:
            preview_vals.append((0, 0, {
                "section": "Vacancy / Time-to-Fill",
                "reference": vr["reference"],
                "employee_or_position": vr["job_title"],
                "work_unit": vr["operating_unit"],
                "department": vr["department"],
                "effective_date": vr["filled_date"] or vr["opening_date"],
                "metric_summary": f"{vr['status_label']} ({vr['time_to_fill_days']}d)" if vr["time_to_fill_days"] is not None else vr["status_label"],
                "res_model": "job.vacancy" if vr.get("id") else False,
                "res_id": vr.get("id") or 0,
            }))
        for tr in data["transfers"][:15]:
            preview_vals.append((0, 0, {
                "section": "Transfer",
                "reference": tr.reference_no,
                "employee_or_position": f"{tr.employee_code} - {tr.employee_name}",
                "work_unit": f"{tr.from_operating_unit_id.name if tr.from_operating_unit_id else '-'} -> {tr.to_operating_unit_id.name if tr.to_operating_unit_id else '-'}",
                "department": tr.to_department_id.name if tr.to_department_id else "",
                "effective_date": str(tr.effective_date or ""),
                "metric_summary": f"{tr.transfer_type} [{tr.movement_status}]",
                "res_model": "hr.transfer.tracking.report",
                "res_id": tr.id,
            }))
        for pr in data["promotions"][:15]:
            fg = pr.from_grade_id.grade_name if pr.from_grade_id else "-"
            tg = pr.to_grade_id.grade_name if pr.to_grade_id else "-"
            preview_vals.append((0, 0, {
                "section": "Promotion",
                "reference": pr.reference_no,
                "employee_or_position": f"{pr.employee_code} - {pr.employee_name}",
                "work_unit": pr.to_operating_unit_id.name if pr.to_operating_unit_id else "",
                "department": pr.to_department_id.name if pr.to_department_id else "",
                "effective_date": str(pr.effective_date or ""),
                "metric_summary": f"{fg} -> {tg} [{pr.movement_status}]",
                "res_model": "hr.promotion.tracking.report",
                "res_id": pr.id,
            }))

        eff_sum = data["eff_summary"]
        excl_cnt = self.excluded_record_count
        excl_html = f" | <strong>Excluded:</strong> {excl_cnt}" if excl_cnt else ""
        summary_html = (
            f"<div class='p-2 bg-light rounded border'>"
            f"<strong>Active Staff in Scope:</strong> {len(data['employees'])} | "
            f"<strong>Work Units:</strong> {len(data['est_unit_rows'])} | "
            f"<strong>Vacancies (Period):</strong> {len(data['vacancy_rows'])} "
            f"(Filled: {eff_sum.get('total_filled', 0)}, Efficiency: {eff_sum.get('efficiency_rate', 0)}%, "
            f"Avg TTF: {eff_sum.get('avg_time_to_fill', 0)} days) | "
            f"<strong>Transfers:</strong> {len(data['transfers'])} | "
            f"<strong>Promotions:</strong> {len(data['promotions'])}"
            f"{excl_html}"
            f"</div>"
        )

        self.with_context(pomd_clear_lines=True).write({
            "preview_ready": True,
            "preview_summary_html": summary_html,
            "validation_error_count": err_cnt,
            "validation_warning_count": warn_cnt,
            "validation_issue_ids": [(5, 0, 0)] + [(0, 0, i) for i in issues[:150]],
            "preview_line_ids": [(5, 0, 0)] + preview_vals,
        })

        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def _populate_custom_template(self, data):
        """Load uploaded POMD .xlsx template preserving sheets, styles, merged cells, and formulas."""
        try:
            raw_bytes = base64.b64decode(self.custom_template_file)
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes))
        except Exception as e:
            raise UserError(_("Could not read uploaded .xlsx template: %s") % str(e))

        dataset_rows_by_kind = {
            "promotion": [
                {
                    "employee id": p.employee_code or "",
                    "employee full name": p.employee_name or "",
                    "full name": p.employee_name or "",
                    "previous operating unit": p.from_operating_unit_id.name if p.from_operating_unit_id else "",
                    "previous position": p.from_job_id.name if p.from_job_id else "",
                    "previous job grade": p.from_grade_id.grade_name if p.from_grade_id else "",
                    "new operating unit": p.to_operating_unit_id.name if p.to_operating_unit_id else "",
                    "new position": p.to_job_id.name if p.to_job_id else "",
                    "new job grade": p.to_grade_id.grade_name if p.to_grade_id else "",
                    "promotion effective date": str(p.effective_date or ""),
                    "effective date": str(p.effective_date or ""),
                    "promotion reference number": p.reference_no or "",
                    "reference": p.reference_no or "",
                    "promotion type": p.promotion_type or "",
                    "promotion status": p.movement_status or "",
                }
                for p in data["promotions"]
            ],
            "transfer": [
                {
                    "employee id": t.employee_code or "",
                    "employee full name": t.employee_name or "",
                    "full name": t.employee_name or "",
                    "previous operating unit": t.from_operating_unit_id.name if t.from_operating_unit_id else "",
                    "previous operating unit / branch": t.from_operating_unit_id.name if t.from_operating_unit_id else "",
                    "previous department": t.from_department_id.name if t.from_department_id else "",
                    "previous position": t.from_job_id.name if t.from_job_id else "",
                    "new operating unit": t.to_operating_unit_id.name if t.to_operating_unit_id else "",
                    "new operating unit / branch": t.to_operating_unit_id.name if t.to_operating_unit_id else "",
                    "new department": t.to_department_id.name if t.to_department_id else "",
                    "new position": t.to_job_id.name if t.to_job_id else "",
                    "effective transfer date": str(t.effective_date or ""),
                    "effective date": str(t.effective_date or ""),
                    "transfer reference number": t.reference_no or "",
                    "reference": t.reference_no or "",
                    "transfer type": t.transfer_type or "",
                    "transfer status": t.movement_status or "",
                }
                for t in data["transfers"]
            ],
            "vacancy": [
                {
                    "vacancy ref": v["reference"],
                    "reference": v["reference"],
                    "position": v["job_title"],
                    "job position": v["job_title"],
                    "work unit": v["operating_unit"],
                    "operating unit": v["operating_unit"],
                    "directorate": v["department"],
                    "department": v["department"],
                    "vacancy type": v["vacancy_type"],
                    "opening date": v["opening_date"],
                    "filled date": v["filled_date"] or "",
                    "time-to-fill": v["time_to_fill_days"] if v["time_to_fill_days"] is not None else "",
                    "status": v["status_label"],
                }
                for v in data["vacancy_rows"]
            ],
            "workforce": [
                {
                    "work unit": er["operating_unit"],
                    "operating unit": er["operating_unit"],
                    "directorate": er["directorate"],
                    "department": er["directorate"],
                    "baseline": er["baseline"],
                    "approved plan": er["approved_plan"],
                    "exceptional approved": er["exceptional"],
                    "total authorized": er["authorized"],
                    "active staff": er["active"],
                    "vacant posts": er["vacant"],
                    "male": er["male"],
                    "female": er["female"],
                }
                for er in data["est_unit_rows"]
            ],
        }

        for ws in wb.worksheets:
            title_l = ws.title.lower()
            kind = "workforce"
            if "promot" in title_l:
                kind = "promotion"
            elif "transfer" in title_l:
                kind = "transfer"
            elif "vacanc" in title_l or "recruit" in title_l or "time" in title_l:
                kind = "vacancy"

            # Find header row matching known column names (rows 1..20)
            header_row_idx = None
            col_map = {}
            for r_i in range(1, min(21, ws.max_row + 1)):
                row_headers = {}
                for c_i in range(1, ws.max_column + 1):
                    v = ws.cell(r_i, c_i).value
                    if isinstance(v, str) and v.strip():
                        row_headers[c_i] = v.strip().lower()
                if len(row_headers) >= 3 and any(
                    k in h for h in row_headers.values() for k in ("employee", "work unit", "vacancy", "operating unit")
                ):
                    header_row_idx = r_i
                    col_map = row_headers
                    break

            if not header_row_idx:
                continue

            rows_to_write = dataset_rows_by_kind.get(kind, [])
            template_style_row = header_row_idx + 1
            for idx, rdict in enumerate(rows_to_write):
                target_r = header_row_idx + 1 + idx
                for c_i, hdr in col_map.items():
                    cell = ws.cell(target_r, c_i)
                    # Do not overwrite existing formula cells
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        continue
                    if hdr in ("no.", "no", "#"):
                        cell.value = idx + 1
                    elif hdr in rdict:
                        cell.value = rdict[hdr]
                    else:
                        for rk, rv in rdict.items():
                            if rk in hdr:
                                cell.value = rv
                                break
                    # Preserve template row styling from template_style_row
                    if target_r != template_style_row and ws.cell(template_style_row, c_i).has_style:
                        src = ws.cell(template_style_row, c_i)
                        cell.font = copy(src.font)
                        cell.border = copy(src.border)
                        cell.fill = copy(src.fill)
                        cell.alignment = copy(src.alignment)
                        cell.number_format = src.number_format
        return wb

    def _build_standard_pomd_workbook(self, data):
        """Build multi-sheet Bunna POMD Standardized Excel Workbook matching Promotion Report template."""
        wb = openpyxl.Workbook()
        styles = self._get_table_styles()
        period_str = f"Reporting Period: {self.date_from} To {self.date_to}"
        eff_sum = data["eff_summary"]

        # ── Sheet 1: POMD Executive Summary ──────────────────────────────────
        ws_exec = wb.active
        ws_exec.title = "POMD Executive Summary"
        exec_cols = ["Reporting Domain", "KPI / Indicator", "Value", "Reference / Formula Source"]
        self._apply_header_banner(
            ws_exec,
            "PEOPLE OPERATIONS MANAGEMENT DIRECTORATE (POMD)",
            "Standardized HR & Recruitment Consolidated Report",
            len(exec_cols),
            period_str=period_str,
        )
        self._style_header_row(ws_exec, 10, exec_cols, styles=styles)

        est_end_row = 10 + len(data["est_unit_rows"])
        vac_end_row = 10 + len(data["vacancy_rows"])
        tr_end_row = 10 + len(data["transfers"])
        pr_end_row = 10 + len(data["promotions"])

        summary_rows = [
            ("Workforce", "Operating Units in Scope", len(data["est_unit_rows"]), "Workforce Establishment sheet"),
            ("Workforce", "Total Authorized Establishment", f"=SUM('Workforce Establishment'!F11:F{est_end_row})" if data["est_unit_rows"] else 0, "SUM of Authorized"),
            ("Workforce", "Active Employees on Duty", f"=SUM('Workforce Establishment'!G11:G{est_end_row})" if data["est_unit_rows"] else 0, "SUM of Active Staff"),
            ("Workforce", "Vacant Posts (Establishment Gap)", f"=SUM('Workforce Establishment'!H11:H{est_end_row})" if data["est_unit_rows"] else 0, "SUM of Vacant Gap"),
            ("Recruitment", "Targeted Vacancies (Period)", eff_sum.get("total_targeted", 0), eff_sum.get("target_source", "")),
            ("Recruitment", "Vacancies Opened", len(data["vacancy_rows"]), "Recruitment & Time-to-Fill sheet"),
            ("Recruitment", "Vacancies Filled", eff_sum.get("total_filled", 0), "Completed Promotions / Appointments"),
            ("Recruitment", "Vacancies In Progress", eff_sum.get("total_in_progress", 0), "Active Recruitment Pipeline"),
            ("Recruitment", "Vacancies Cancelled / Closed", eff_sum.get("total_cancelled_closed", 0), "Closed / Cancelled"),
            ("Recruitment", "Recruitment Efficiency Rate (%)", eff_sum.get("efficiency_rate", 0.0), "(Filled / Targeted) x 100"),
            ("Recruitment", "Average Time-to-Fill (Calendar Days)", eff_sum.get("avg_time_to_fill", 0.0), "Vacancy Filled Date - Opening Date"),
            ("Movements", "Employee Transfers (Exported Rows)", f"=COUNTA('Employee Transfers'!B11:B{tr_end_row})" if data["transfers"] else 0, "Employee Transfers sheet"),
            ("Movements", "Employee Promotions (Exported Rows)", f"=COUNTA('Employee Promotions'!B11:B{pr_end_row})" if data["promotions"] else 0, "Employee Promotions sheet"),
        ]
        for idx, row_vals in enumerate(summary_rows, 11):
            is_float = idx in (20, 21)
            self._write_table_row(
                ws_exec, idx, list(row_vals), styles=styles,
                int_cols=() if is_float else (3,),
                float_cols=(3,) if is_float else (),
                zebra=bool(idx % 2),
            )
        self._auto_fit_columns(ws_exec, max_col=len(exec_cols), min_row=10)

        # ── Sheet 2: Workforce Establishment ─────────────────────────────────
        ws_est = wb.create_sheet(title="Workforce Establishment")
        est_cols = [
            "No.", "Work Unit", "Directorate / Department", "Baseline",
            "Approved Plan", "Total Authorized", "Active Staff", "Vacant Posts (Gap)",
            "Exceptional Vacant", "Male", "Female",
        ]
        self._apply_header_banner(ws_est, "POMD WORKFORCE ESTABLISHMENT REPORT", "Work Unit Establishment & Gender Profile", len(est_cols), period_str=period_str)
        self._style_header_row(ws_est, 10, est_cols, styles=styles)
        r_idx = 11
        for num, er in enumerate(data["est_unit_rows"], 1):
            self._write_table_row(
                ws_est, r_idx,
                [
                    num, er["operating_unit"], er["directorate"], er["baseline"],
                    er["approved_plan"], er["authorized"], er["active"], er["vacant"],
                    er["exceptional"], er["male"], er["female"],
                ],
                styles=styles, center_cols=(1,), int_cols=(4, 5, 6, 7, 8, 9, 10, 11), zebra=bool(num % 2 == 0),
            )
            r_idx += 1
        if data["est_unit_rows"]:
            end_r = r_idx - 1
            self._write_table_row(
                ws_est, r_idx,
                [
                    "", "TOTAL", "",
                    f"=SUM(D11:D{end_r})", f"=SUM(E11:E{end_r})", f"=SUM(F11:F{end_r})",
                    f"=SUM(G11:G{end_r})", f"=SUM(H11:H{end_r})", f"=SUM(I11:I{end_r})",
                    f"=SUM(J11:J{end_r})", f"=SUM(K11:K{end_r})",
                ],
                styles=styles, int_cols=(4, 5, 6, 7, 8, 9, 10, 11), is_total=True,
            )
        self._auto_fit_columns(ws_est, max_col=len(est_cols), min_row=10)

        # ── Sheet 3: Recruitment & Time-to-Fill ──────────────────────────────
        ws_vac = wb.create_sheet(title="Recruitment & Time-to-Fill")
        vac_cols = [
            "No.", "Vacancy Ref", "Position Job", "Work Unit", "Directorate / Department",
            "Vacancy Type", "Opening Date", "Filled Date", "Time-to-Fill (Days)", "Targeted Openings", "Status",
        ]
        self._apply_header_banner(ws_vac, "POMD RECRUITMENT EFFICIENCY REPORT", "Vacancy Opening & Time-to-Fill Details", len(vac_cols), period_str=period_str)
        self._style_header_row(ws_vac, 10, vac_cols, styles=styles)
        r_idx = 11
        for num, vr in enumerate(data["vacancy_rows"], 1):
            self._write_table_row(
                ws_vac, r_idx,
                [
                    num, vr["reference"], vr["job_title"], vr["operating_unit"], vr["department"],
                    vr["vacancy_type"], vr["opening_date"], vr["filled_date"] or "-",
                    vr["time_to_fill_days"] if vr["time_to_fill_days"] is not None else "",
                    vr["no_of_vacancies"], vr["status_label"],
                ],
                styles=styles, center_cols=(1, 2, 7, 8, 11), int_cols=(9, 10), zebra=bool(num % 2 == 0),
            )
            r_idx += 1
        self._auto_fit_columns(ws_vac, max_col=len(vac_cols), min_row=10)

        # ── Sheet 4: Employee Transfers ──────────────────────────────────────
        ws_tr = wb.create_sheet(title="Employee Transfers")
        tr_cols = [
            "No.", "Employee ID", "Employee Full Name",
            "Previous Operating Unit / Branch", "Previous Department", "Previous Position",
            "New Operating Unit / Branch", "New Department", "New Position",
            "Effective Transfer Date", "Transfer Reference Number", "Transfer Type", "Transfer Status",
        ]
        self._apply_header_banner(ws_tr, "EMPLOYEE TRANSFER REPORT", "Detail Employee Transfer Report", len(tr_cols), period_str=period_str)
        self._style_header_row(ws_tr, 10, tr_cols, styles=styles)
        r_idx = 11
        for num, rec in enumerate(data["transfers"], 1):
            self._write_table_row(
                ws_tr, r_idx,
                [
                    num, rec.employee_code or "", rec.employee_name or "",
                    rec.from_operating_unit_id.name if rec.from_operating_unit_id else "",
                    rec.from_department_id.name if rec.from_department_id else "",
                    rec.from_job_id.name if rec.from_job_id else "",
                    rec.to_operating_unit_id.name if rec.to_operating_unit_id else "",
                    rec.to_department_id.name if rec.to_department_id else "",
                    rec.to_job_id.name if rec.to_job_id else "",
                    str(rec.effective_date or ""), rec.reference_no or "",
                    rec.transfer_type or "", rec.movement_status or "",
                ],
                styles=styles, center_cols=(1, 2, 10, 11, 13), zebra=bool(num % 2 == 0),
            )
            r_idx += 1
        self._auto_fit_columns(ws_tr, max_col=len(tr_cols), min_row=10)

        # ── Sheet 5: Employee Promotions ─────────────────────────────────────
        ws_pr = wb.create_sheet(title="Employee Promotions")
        pr_cols = [
            "No.", "Employee ID", "Employee Full Name",
            "Previous Operating Unit", "Previous Position", "Previous Job Grade", "Previous Salary",
            "New Operating Unit", "New Position", "New Job Grade", "New Salary",
            "Promotion Effective Date", "Promotion Reference Number", "Promotion Type", "Promotion Status",
        ]
        self._apply_header_banner(ws_pr, "EMPLOYEE PROMOTION REPORT", "Detail Employee Promotion Report", len(pr_cols), period_str=period_str)
        self._style_header_row(ws_pr, 10, pr_cols, styles=styles)
        r_idx = 11
        for num, rec in enumerate(data["promotions"], 1):
            self._write_table_row(
                ws_pr, r_idx,
                [
                    num, rec.employee_code or "", rec.employee_name or "",
                    rec.from_operating_unit_id.name if rec.from_operating_unit_id else "",
                    rec.from_job_id.name if rec.from_job_id else "",
                    rec.from_grade_id.grade_name if rec.from_grade_id else "",
                    rec.old_wage or 0.0,
                    rec.to_operating_unit_id.name if rec.to_operating_unit_id else "",
                    rec.to_job_id.name if rec.to_job_id else "",
                    rec.to_grade_id.grade_name if rec.to_grade_id else "",
                    rec.new_wage or 0.0,
                    str(rec.effective_date or ""), rec.reference_no or "",
                    rec.promotion_type or "", rec.movement_status or "",
                ],
                styles=styles, center_cols=(1, 2, 6, 10, 12, 13, 15), float_cols=(7, 11), zebra=bool(num % 2 == 0),
            )
            r_idx += 1
        self._auto_fit_columns(ws_pr, max_col=len(pr_cols), min_row=10)

        return wb

    def action_export_excel(self):
        """Validate data and export the standardized POMD Excel workbook (.xlsx)."""
        self.ensure_one()
        data = self._gather_pomd_dataset()
        issues = self._validate_dataset(data)
        errors = [i for i in issues if i["severity"] == "error"]
        warnings = [i for i in issues if i["severity"] == "warning"]

        if errors:
            msg = "\n".join(f"- [{i['section']}] {i['record_ref']}: {i['issue_detail']}" for i in errors[:10])
            raise ValidationError(_("Cannot export POMD report due to validation error(s):\n%s") % msg)

        if warnings and not self.proceed_with_warnings:
            msg = "\n".join(f"- [{i['section']}] {i['record_ref']}: {i['issue_detail']}" for i in warnings[:10])
            raise ValidationError(_("Validation warnings detected. Review and enable 'Confirm Export Despite Non-Blocking Warnings' to proceed:\n%s") % msg)

        wb = (
            self._populate_custom_template(data)
            if self.template_mode == "custom"
            else self._build_standard_pomd_workbook(data)
        )

        out = io.BytesIO()
        wb.save(out)
        out.seek(0)
        fname = f"POMD_Standardized_Report_{fields.Date.today().strftime('%Y%m%d')}.xlsx"
        self.write({
            "excel_file": base64.b64encode(out.getvalue()),
            "file_name": fname,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/?model={self._name}&id={self.id}&field=excel_file&filename={fname}&download=true",
            "target": "self",
        }
