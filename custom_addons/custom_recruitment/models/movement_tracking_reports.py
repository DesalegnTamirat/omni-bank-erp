# -*- coding: utf-8 -*-

import base64
import io

import openpyxl
from odoo import api, fields, models, tools, _


class HrMovementExportHolder(models.TransientModel):
    _name = "hr.movement.export.holder"
    _description = "Movement Report Excel Download Holder"

    excel_file = fields.Binary(string="Excel File", readonly=True)
    file_name = fields.Char(string="File Name", readonly=True)


class HrTransferTrackingReport(models.Model):
    """FR-REC-085: Unified Employee Transfer Tracking SQL View (Completed, Lateral & Pending/Rejected)."""
    _name = "hr.transfer.tracking.report"
    _inherit = ["hr.bunna.excel.report.mixin"]
    _description = "Employee Transfer Tracking Report"
    _auto = False
    _order = "effective_date desc, id desc"

    employee_id = fields.Many2one("hr.employee", string="Employee", readonly=True)
    employee_code = fields.Char(string="Employee ID", readonly=True)
    employee_name = fields.Char(string="Employee Full Name", readonly=True)

    from_operating_unit_id = fields.Many2one("operating.unit", string="Previous Operating Unit / Branch", readonly=True)
    from_department_id = fields.Many2one("hr.department", string="Previous Department", readonly=True)
    from_job_id = fields.Many2one("hr.job", string="Previous Position", readonly=True)
    from_grade_id = fields.Many2one("employee.grade", string="Previous Grade", readonly=True)

    to_operating_unit_id = fields.Many2one("operating.unit", string="New Operating Unit / Branch", readonly=True)
    to_department_id = fields.Many2one("hr.department", string="New Department", readonly=True)
    to_job_id = fields.Many2one("hr.job", string="New Position", readonly=True)
    to_grade_id = fields.Many2one("employee.grade", string="New Grade", readonly=True)

    effective_date = fields.Date(string="Effective Transfer Date", readonly=True)
    reporting_year = fields.Char(string="Reporting Year", readonly=True)
    reporting_quarter = fields.Char(string="Quarter", readonly=True)
    reference_no = fields.Char(string="Transfer Reference Number", readonly=True)
    transfer_type = fields.Char(string="Transfer Type", readonly=True)
    movement_status = fields.Char(string="Transfer Status", readonly=True)
    status_group = fields.Selection(
        [
            ("completed", "Completed"),
            ("pending", "Pending"),
            ("rejected", "Rejected / Refused"),
        ],
        string="Status Category",
        readonly=True,
    )
    is_completed = fields.Boolean(string="Is Completed", readonly=True)
    work_unit_type = fields.Char(string="Target Unit Type", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                -- 1. Completed pure location transfers from hr_job_history
                SELECT
                    (jh.id * 10 + 1) AS id,
                    jh.employee_id AS employee_id,
                    COALESCE(emp.identification_id, emp.employee_identification, '') AS employee_code,
                    COALESCE(emp.name, '') AS employee_name,
                    jh.from_operating_unit_id AS from_operating_unit_id,
                    COALESCE(jh.from_department_id, fou.department) AS from_department_id,
                    jh.from_job_id AS from_job_id,
                    jh.from_grade_id AS from_grade_id,
                    jh.to_operating_unit_id AS to_operating_unit_id,
                    COALESCE(jh.to_department_id, tou.department) AS to_department_id,
                    jh.to_job_id AS to_job_id,
                    jh.to_grade_id AS to_grade_id,
                    jh.job_history_start_date AS effective_date,
                    EXTRACT(YEAR FROM jh.job_history_start_date)::int::varchar AS reporting_year,
                    ('Q' || EXTRACT(QUARTER FROM jh.job_history_start_date)::int::varchar) AS reporting_quarter,
                    COALESCE(
                        NULLIF(ref_req.ref_name, ''),
                        NULLIF(ref_sel.ref_name, ''),
                        'TR-HIST-' || jh.id::varchar
                    ) AS reference_no,
                    CASE
                        WHEN jh.transfer_initiation_type = 'self_initiated' THEN 'Employee-Initiated Transfer'
                        ELSE 'Bank-Initiated Transfer'
                    END AS transfer_type,
                    'Completed' AS movement_status,
                    'completed' AS status_group,
                    TRUE AS is_completed,
                    COALESCE(tou.work_unit_type, '') AS work_unit_type
                FROM hr_job_history jh
                JOIN hr_employee emp ON emp.id = jh.employee_id
                LEFT JOIN operating_unit fou ON fou.id = jh.from_operating_unit_id
                LEFT JOIN operating_unit tou ON tou.id = jh.to_operating_unit_id
                LEFT JOIN LATERAL (
                    SELECT r.name AS ref_name
                    FROM employee_transfer_request r
                    WHERE r.employee_id = jh.employee_id
                      AND r.state = 'transferred'
                      AND COALESCE(r.effective_transfer_date, r.release_date, r.request_date) = jh.job_history_start_date
                    ORDER BY r.id DESC
                    LIMIT 1
                ) ref_req ON TRUE
                LEFT JOIN LATERAL (
                    SELECT COALESCE(NULLIF(s.transfer_ref_no, ''), NULLIF(s.promotion_ref_no, ''), sp.recruitment_reference) AS ref_name
                    FROM new_internal_recruitment_selected_candidates s
                    LEFT JOIN new_internal_recruitment_selected sp ON sp.id = s.new_int_sel_cand
                    WHERE s.emp_name = jh.employee_id
                      AND s.transfer_status IN ('transferred', 'released')
                      AND COALESCE(s.release_date, s.promotion_date, s.acceptance_date) = jh.job_history_start_date
                    ORDER BY s.id DESC
                    LIMIT 1
                ) ref_sel ON TRUE
                WHERE (
                    jh.reason_for_movement = 'transfer'
                    OR (jh.reason_for_change = 'transfer' AND COALESCE(jh.reason_for_movement, '') != 'lateral_transfer')
                )

                UNION ALL

                -- 2. Completed lateral transfers from hr_job_history
                SELECT
                    (jh.id * 10 + 2) AS id,
                    jh.employee_id AS employee_id,
                    COALESCE(emp.identification_id, emp.employee_identification, '') AS employee_code,
                    COALESCE(emp.name, '') AS employee_name,
                    jh.from_operating_unit_id AS from_operating_unit_id,
                    COALESCE(jh.from_department_id, fou.department) AS from_department_id,
                    jh.from_job_id AS from_job_id,
                    jh.from_grade_id AS from_grade_id,
                    jh.to_operating_unit_id AS to_operating_unit_id,
                    COALESCE(jh.to_department_id, tou.department) AS to_department_id,
                    jh.to_job_id AS to_job_id,
                    jh.to_grade_id AS to_grade_id,
                    jh.job_history_start_date AS effective_date,
                    EXTRACT(YEAR FROM jh.job_history_start_date)::int::varchar AS reporting_year,
                    ('Q' || EXTRACT(QUARTER FROM jh.job_history_start_date)::int::varchar) AS reporting_quarter,
                    COALESCE(
                        NULLIF(ref_req.ref_name, ''),
                        NULLIF(ref_sel.ref_name, ''),
                        'LT-HIST-' || jh.id::varchar
                    ) AS reference_no,
                    CASE
                        WHEN jh.transfer_initiation_type = 'self_initiated' THEN 'Lateral Transfer (Employee-Initiated)'
                        ELSE 'Lateral Transfer (Bank-Initiated)'
                    END AS transfer_type,
                    'Completed' AS movement_status,
                    'completed' AS status_group,
                    TRUE AS is_completed,
                    COALESCE(tou.work_unit_type, '') AS work_unit_type
                FROM hr_job_history jh
                JOIN hr_employee emp ON emp.id = jh.employee_id
                LEFT JOIN operating_unit fou ON fou.id = jh.from_operating_unit_id
                LEFT JOIN operating_unit tou ON tou.id = jh.to_operating_unit_id
                LEFT JOIN LATERAL (
                    SELECT r.name AS ref_name
                    FROM employee_transfer_request r
                    WHERE r.employee_id = jh.employee_id
                      AND r.state = 'transferred'
                      AND COALESCE(r.effective_transfer_date, r.release_date, r.request_date) = jh.job_history_start_date
                    ORDER BY r.id DESC
                    LIMIT 1
                ) ref_req ON TRUE
                LEFT JOIN LATERAL (
                    SELECT COALESCE(NULLIF(s.transfer_ref_no, ''), NULLIF(s.promotion_ref_no, ''), sp.recruitment_reference) AS ref_name
                    FROM new_internal_recruitment_selected_candidates s
                    LEFT JOIN new_internal_recruitment_selected sp ON sp.id = s.new_int_sel_cand
                    WHERE s.emp_name = jh.employee_id
                      AND s.transfer_status IN ('transferred', 'released')
                      AND COALESCE(s.release_date, s.promotion_date, s.acceptance_date) = jh.job_history_start_date
                    ORDER BY s.id DESC
                    LIMIT 1
                ) ref_sel ON TRUE
                WHERE (jh.reason_for_movement = 'lateral_transfer' OR jh.reason_for_change = 'lateral_transfer')

                UNION ALL

                -- 3. Pending & Rejected employee_transfer_request rows (not counted as completed)
                SELECT
                    (etr.id * 10 + 3) AS id,
                    etr.employee_id AS employee_id,
                    COALESCE(emp.identification_id, emp.employee_identification, '') AS employee_code,
                    COALESCE(emp.name, '') AS employee_name,
                    etr.current_operating_unit_id AS from_operating_unit_id,
                    COALESCE(etr.department_id, fou.department) AS from_department_id,
                    etr.current_job_position_id AS from_job_id,
                    etr.current_job_grade_id AS from_grade_id,
                    COALESCE(etr.target_operating_unit_id, etr.requested_operating_unit_id) AS to_operating_unit_id,
                    tou.department AS to_department_id,
                    etr.target_job_position_id AS to_job_id,
                    etr.target_job_grade_id AS to_grade_id,
                    COALESCE(etr.effective_transfer_date, etr.release_date, etr.request_date) AS effective_date,
                    EXTRACT(YEAR FROM COALESCE(etr.effective_transfer_date, etr.release_date, etr.request_date))::int::varchar AS reporting_year,
                    ('Q' || EXTRACT(QUARTER FROM COALESCE(etr.effective_transfer_date, etr.release_date, etr.request_date))::int::varchar) AS reporting_quarter,
                    COALESCE(etr.name, '') AS reference_no,
                    CASE
                        WHEN etr.is_exchange_transfer THEN 'Exchange Transfer Request'
                        WHEN etr.target_vacancy_id IS NOT NULL THEN 'Lateral Transfer Request'
                        ELSE 'Employee-Initiated Transfer Request'
                    END AS transfer_type,
                    CASE etr.state
                        WHEN 'submitted' THEN 'Submitted'
                        WHEN 'under_review' THEN 'Under Review'
                        WHEN 'approved' THEN 'Approved (Awaiting Release)'
                        WHEN 'pending_release' THEN 'Pending Release'
                        WHEN 'rejected' THEN 'Rejected'
                        WHEN 'refused' THEN 'Refused'
                        WHEN 'withdrawn' THEN 'Withdrawn'
                        ELSE INITCAP(COALESCE(etr.state, 'Pending'))
                    END AS movement_status,
                    CASE
                        WHEN etr.state IN ('rejected', 'refused', 'withdrawn') THEN 'rejected'
                        ELSE 'pending'
                    END AS status_group,
                    FALSE AS is_completed,
                    COALESCE(tou.work_unit_type, '') AS work_unit_type
                FROM employee_transfer_request etr
                JOIN hr_employee emp ON emp.id = etr.employee_id
                LEFT JOIN operating_unit fou ON fou.id = etr.current_operating_unit_id
                LEFT JOIN operating_unit tou ON tou.id = COALESCE(etr.target_operating_unit_id, etr.requested_operating_unit_id)
                WHERE etr.state NOT IN ('transferred', 'draft')

                UNION ALL

                -- 4. Pending lateral selections without an employee_transfer_request link
                SELECT
                    (sel.id * 10 + 4) AS id,
                    sel.emp_name AS employee_id,
                    COALESCE(emp.identification_id, emp.employee_identification, '') AS employee_code,
                    COALESCE(emp.name, '') AS employee_name,
                    emp.default_operating_unit_id AS from_operating_unit_id,
                    COALESCE(emp.department_id, fou.department) AS from_department_id,
                    emp.job_position AS from_job_id,
                    emp.job_grade AS from_grade_id,
                    COALESCE(sel.assigned_work_unit_id, sel.workunit_id) AS to_operating_unit_id,
                    tou.department AS to_department_id,
                    COALESCE(selp.job_position, sel.position_id) AS to_job_id,
                    COALESCE(selp.job_grade_id, sel.grade_id) AS to_grade_id,
                    COALESCE(sel.release_date, sel.acceptance_date, sel.create_date::date) AS effective_date,
                    EXTRACT(YEAR FROM COALESCE(sel.release_date, sel.acceptance_date, sel.create_date::date))::int::varchar AS reporting_year,
                    ('Q' || EXTRACT(QUARTER FROM COALESCE(sel.release_date, sel.acceptance_date, sel.create_date::date))::int::varchar) AS reporting_quarter,
                    COALESCE(NULLIF(sel.transfer_ref_no, ''), selp.recruitment_reference, 'LAT-SEL-' || sel.id::varchar) AS reference_no,
                    'Lateral Transfer (Pending Release)' AS transfer_type,
                    'Pending Release' AS movement_status,
                    'pending' AS status_group,
                    FALSE AS is_completed,
                    COALESCE(tou.work_unit_type, '') AS work_unit_type
                FROM new_internal_recruitment_selected_candidates sel
                JOIN hr_employee emp ON emp.id = sel.emp_name
                LEFT JOIN new_internal_recruitment_selected selp ON selp.id = sel.new_int_sel_cand
                LEFT JOIN operating_unit fou ON fou.id = emp.default_operating_unit_id
                LEFT JOIN operating_unit tou ON tou.id = COALESCE(sel.assigned_work_unit_id, sel.workunit_id)
                WHERE sel.selection_type = 'selected'
                  AND COALESCE(sel.is_lateral_transfer, selp.is_lateral_transfer, FALSE) = TRUE
                  AND sel.transfer_status = 'pending_release'
                  AND sel.transfer_request_id IS NULL
            )
        """)

    def action_export_transfer_excel(self):
        """Export selected or all visible Transfer Tracking records using Bunna Bank Excel styling."""
        records = self if self else self.search([])
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Employee Transfer Tracking"
        styles = self._get_table_styles()

        columns = [
            "No.", "Employee ID", "Employee Full Name",
            "Previous Operating Unit / Branch", "Previous Department", "Previous Position",
            "New Operating Unit / Branch", "New Department", "New Position",
            "Effective Transfer Date", "Transfer Reference Number", "Transfer Type", "Transfer Status",
        ]
        dates = [r.effective_date for r in records if r.effective_date]
        period_str = (
            f"Reporting Period: {min(dates)} To {max(dates)}" if dates else "Reporting Period: All Periods"
        )
        self._apply_header_banner(
            ws,
            "EMPLOYEE TRANSFER REPORT",
            "Comprehensive Employee Transfer Tracking Report",
            len(columns),
            period_str=period_str,
        )
        self._style_header_row(ws, 10, columns, styles=styles)

        row_idx = 11
        for num, rec in enumerate(records, 1):
            self._write_table_row(
                ws, row_idx,
                [
                    num,
                    rec.employee_code or "",
                    rec.employee_name or "",
                    rec.from_operating_unit_id.name if rec.from_operating_unit_id else "",
                    rec.from_department_id.name if rec.from_department_id else "",
                    rec.from_job_id.name if rec.from_job_id else "",
                    rec.to_operating_unit_id.name if rec.to_operating_unit_id else "",
                    rec.to_department_id.name if rec.to_department_id else "",
                    rec.to_job_id.name if rec.to_job_id else "",
                    str(rec.effective_date or ""),
                    rec.reference_no or "",
                    rec.transfer_type or "",
                    rec.movement_status or "",
                ],
                styles=styles,
                center_cols=(1, 2, 10, 11, 13),
                zebra=bool(num % 2 == 0),
            )
            row_idx += 1

        self._auto_fit_columns(ws, max_col=len(columns), min_row=10)
        out = io.BytesIO()
        wb.save(out)
        out.seek(0)
        fname = f"Employee_Transfer_Tracking_{fields.Date.today().strftime('%Y%m%d')}.xlsx"
        holder = self.env["hr.movement.export.holder"].create({
            "excel_file": base64.b64encode(out.getvalue()),
            "file_name": fname,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/?model=hr.movement.export.holder&id={holder.id}&field=excel_file&filename={fname}&download=true",
            "target": "self",
        }


class HrPromotionTrackingReport(models.Model):
    """FR-REC-085: Unified Employee Promotion Tracking SQL View (Completed & Pending Release)."""
    _name = "hr.promotion.tracking.report"
    _inherit = ["hr.bunna.excel.report.mixin"]
    _description = "Employee Promotion Tracking Report"
    _auto = False
    _order = "effective_date desc, id desc"

    employee_id = fields.Many2one("hr.employee", string="Employee", readonly=True)
    employee_code = fields.Char(string="Employee ID", readonly=True)
    employee_name = fields.Char(string="Employee Full Name", readonly=True)

    from_operating_unit_id = fields.Many2one("operating.unit", string="Previous Operating Unit", readonly=True)
    from_department_id = fields.Many2one("hr.department", string="Previous Department", readonly=True)
    from_job_id = fields.Many2one("hr.job", string="Previous Position", readonly=True)
    from_grade_id = fields.Many2one("employee.grade", string="Previous Job Grade", readonly=True)
    old_wage = fields.Float(string="Previous Salary", readonly=True)

    to_operating_unit_id = fields.Many2one("operating.unit", string="New Operating Unit", readonly=True)
    to_department_id = fields.Many2one("hr.department", string="New Department", readonly=True)
    to_job_id = fields.Many2one("hr.job", string="New Position", readonly=True)
    to_grade_id = fields.Many2one("employee.grade", string="New Job Grade", readonly=True)
    new_wage = fields.Float(string="New Salary", readonly=True)

    grade_changed = fields.Boolean(string="Grade Changed", readonly=True)
    effective_date = fields.Date(string="Promotion Effective Date", readonly=True)
    reporting_year = fields.Char(string="Reporting Year", readonly=True)
    reporting_quarter = fields.Char(string="Quarter", readonly=True)
    reference_no = fields.Char(string="Promotion Reference Number", readonly=True)
    promotion_type = fields.Char(string="Promotion Type", readonly=True)
    movement_status = fields.Char(string="Promotion Status", readonly=True)
    status_group = fields.Selection(
        [
            ("completed", "Completed"),
            ("pending", "Pending"),
        ],
        string="Status Category",
        readonly=True,
    )
    is_completed = fields.Boolean(string="Is Completed", readonly=True)
    work_unit_type = fields.Char(string="Target Unit Type", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                -- 1. Completed Promotions from hr_job_history (historical snapshot preserved)
                SELECT
                    (jh.id * 10 + 1) AS id,
                    jh.employee_id AS employee_id,
                    COALESCE(emp.identification_id, emp.employee_identification, '') AS employee_code,
                    COALESCE(emp.name, '') AS employee_name,
                    jh.from_operating_unit_id AS from_operating_unit_id,
                    COALESCE(jh.from_department_id, fou.department) AS from_department_id,
                    jh.from_job_id AS from_job_id,
                    jh.from_grade_id AS from_grade_id,
                    COALESCE(jh.old_wage, 0.0) AS old_wage,
                    jh.to_operating_unit_id AS to_operating_unit_id,
                    COALESCE(jh.to_department_id, tou.department) AS to_department_id,
                    jh.to_job_id AS to_job_id,
                    jh.to_grade_id AS to_grade_id,
                    COALESCE(jh.new_wage, 0.0) AS new_wage,
                    (jh.to_grade_id IS NOT NULL AND jh.from_grade_id IS DISTINCT FROM jh.to_grade_id) AS grade_changed,
                    jh.job_history_start_date AS effective_date,
                    EXTRACT(YEAR FROM jh.job_history_start_date)::int::varchar AS reporting_year,
                    ('Q' || EXTRACT(QUARTER FROM jh.job_history_start_date)::int::varchar) AS reporting_quarter,
                    COALESCE(
                        NULLIF(ref_sel.ref_name, ''),
                        'PR-HIST-' || jh.id::varchar
                    ) AS reference_no,
                    CASE
                        WHEN ref_sel.ptype = 'same_unit' THEN 'Same Unit Promotion'
                        WHEN ref_sel.ptype = 'diff_unit' THEN 'Cross-Unit Promotion'
                        WHEN COALESCE(jh.from_operating_unit_id, 0) = COALESCE(jh.to_operating_unit_id, 0) THEN 'Internal Promotion (Same Unit)'
                        ELSE 'Internal Promotion (Cross-Unit)'
                    END AS promotion_type,
                    'Completed' AS movement_status,
                    'completed' AS status_group,
                    TRUE AS is_completed,
                    COALESCE(tou.work_unit_type, '') AS work_unit_type
                FROM hr_job_history jh
                JOIN hr_employee emp ON emp.id = jh.employee_id
                LEFT JOIN operating_unit fou ON fou.id = jh.from_operating_unit_id
                LEFT JOIN operating_unit tou ON tou.id = jh.to_operating_unit_id
                LEFT JOIN LATERAL (
                    SELECT
                        COALESCE(NULLIF(s.promotion_ref_no, ''), sp.recruitment_reference) AS ref_name,
                        s.promotion_type AS ptype
                    FROM new_internal_recruitment_selected_candidates s
                    LEFT JOIN new_internal_recruitment_selected sp ON sp.id = s.new_int_sel_cand
                    WHERE s.emp_name = jh.employee_id
                      AND s.promotion_status IN ('promoted', 'released')
                      AND COALESCE(s.release_date, s.promotion_date, s.acceptance_date) = jh.job_history_start_date
                    ORDER BY s.id DESC
                    LIMIT 1
                ) ref_sel ON TRUE
                WHERE (jh.reason_for_movement = 'promotion' OR jh.reason_for_change = 'promotion')

                UNION ALL

                -- 2. Pending / In-Progress Promotion Selections (NOT counted as completed)
                SELECT
                    (sel.id * 10 + 2) AS id,
                    sel.emp_name AS employee_id,
                    COALESCE(emp.identification_id, emp.employee_identification, '') AS employee_code,
                    COALESCE(emp.name, '') AS employee_name,
                    emp.default_operating_unit_id AS from_operating_unit_id,
                    COALESCE(emp.department_id, fou.department) AS from_department_id,
                    emp.job_position AS from_job_id,
                    emp.job_grade AS from_grade_id,
                    0.0 AS old_wage,
                    COALESCE(sel.assigned_work_unit_id, sel.workunit_id) AS to_operating_unit_id,
                    tou.department AS to_department_id,
                    COALESCE(selp.job_position, sel.position_id) AS to_job_id,
                    COALESCE(selp.job_grade_id, sel.grade_id) AS to_grade_id,
                    COALESCE(sel.promoted_salary, 0.0) AS new_wage,
                    (COALESCE(selp.job_grade_id, sel.grade_id) IS NOT NULL AND emp.job_grade IS DISTINCT FROM COALESCE(selp.job_grade_id, sel.grade_id)) AS grade_changed,
                    COALESCE(sel.promotion_date, sel.release_date, sel.acceptance_date, sel.create_date::date) AS effective_date,
                    EXTRACT(YEAR FROM COALESCE(sel.promotion_date, sel.release_date, sel.acceptance_date, sel.create_date::date))::int::varchar AS reporting_year,
                    ('Q' || EXTRACT(QUARTER FROM COALESCE(sel.promotion_date, sel.release_date, sel.acceptance_date, sel.create_date::date))::int::varchar) AS reporting_quarter,
                    COALESCE(NULLIF(sel.promotion_ref_no, ''), selp.recruitment_reference, 'PR-PEND-' || sel.id::varchar) AS reference_no,
                    CASE
                        WHEN sel.promotion_type = 'same_unit' THEN 'Same Unit Promotion'
                        WHEN sel.promotion_type = 'diff_unit' THEN 'Cross-Unit Promotion'
                        ELSE 'Internal Promotion'
                    END AS promotion_type,
                    CASE sel.promotion_status
                        WHEN 'pending_release' THEN 'Pending Release'
                        ELSE 'Pending Completion'
                    END AS movement_status,
                    'pending' AS status_group,
                    FALSE AS is_completed,
                    COALESCE(tou.work_unit_type, '') AS work_unit_type
                FROM new_internal_recruitment_selected_candidates sel
                JOIN hr_employee emp ON emp.id = sel.emp_name
                LEFT JOIN new_internal_recruitment_selected selp ON selp.id = sel.new_int_sel_cand
                LEFT JOIN operating_unit fou ON fou.id = emp.default_operating_unit_id
                LEFT JOIN operating_unit tou ON tou.id = COALESCE(sel.assigned_work_unit_id, sel.workunit_id)
                WHERE sel.selection_type = 'selected'
                  AND COALESCE(sel.is_lateral_transfer, selp.is_lateral_transfer, FALSE) = FALSE
                  AND COALESCE(sel.promotion_status, 'draft') IN ('draft', 'pending_release')
            )
        """)

    def action_export_promotion_excel(self):
        """Export selected or all visible Promotion Tracking records using Bunna Bank Excel styling."""
        records = self if self else self.search([])
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Employee Promotion Tracking"
        styles = self._get_table_styles()

        columns = [
            "No.", "Employee ID", "Employee Full Name",
            "Previous Operating Unit", "Previous Position", "Previous Job Grade",
            "New Operating Unit", "New Position", "New Job Grade",
            "Promotion Effective Date", "Promotion Reference Number", "Promotion Type", "Promotion Status",
        ]
        dates = [r.effective_date for r in records if r.effective_date]
        period_str = (
            f"Reporting Period: {min(dates)} To {max(dates)}" if dates else "Reporting Period: All Periods"
        )
        self._apply_header_banner(
            ws,
            "EMPLOYEE PROMOTION REPORT",
            "Detail Employee Promotion Report",
            len(columns),
            period_str=period_str,
        )
        self._style_header_row(ws, 10, columns, styles=styles)

        row_idx = 11
        for num, rec in enumerate(records, 1):
            self._write_table_row(
                ws, row_idx,
                [
                    num,
                    rec.employee_code or "",
                    rec.employee_name or "",
                    rec.from_operating_unit_id.name if rec.from_operating_unit_id else "",
                    rec.from_job_id.name if rec.from_job_id else "",
                    rec.from_grade_id.grade_name if rec.from_grade_id else "",
                    rec.to_operating_unit_id.name if rec.to_operating_unit_id else "",
                    rec.to_job_id.name if rec.to_job_id else "",
                    rec.to_grade_id.grade_name if rec.to_grade_id else "",
                    str(rec.effective_date or ""),
                    rec.reference_no or "",
                    rec.promotion_type or "",
                    rec.movement_status or "",
                ],
                styles=styles,
                center_cols=(1, 2, 6, 9, 10, 11, 13),
                zebra=bool(num % 2 == 0),
            )
            row_idx += 1

        self._auto_fit_columns(ws, max_col=len(columns), min_row=10)
        out = io.BytesIO()
        wb.save(out)
        out.seek(0)
        fname = f"Employee_Promotion_Tracking_{fields.Date.today().strftime('%Y%m%d')}.xlsx"
        holder = self.env["hr.movement.export.holder"].create({
            "excel_file": base64.b64encode(out.getvalue()),
            "file_name": fname,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/?model=hr.movement.export.holder&id={holder.id}&field=excel_file&filename={fname}&download=true",
            "target": "self",
        }
