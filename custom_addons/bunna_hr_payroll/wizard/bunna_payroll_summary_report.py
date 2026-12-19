# -*- coding: utf-8 -*-

import io
import csv
import base64
import logging
from datetime import datetime, date
from odoo import models, fields, api, _
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

try:
    import xlsxwriter
except ImportError:
    xlsxwriter = None


class BunnaPayrollSummaryReportWizard(models.TransientModel):
    _name = 'bunna.payroll.summary.report.wizard'
    _description = 'Payroll Summary Report Wizard'

    @api.model
    def _default_period(self):
        period = self.env['hr.payroll.period'].search([('state', '=', 'open')], limit=1)
        if not period:
            period = self.env['hr.payroll.period'].search([], order='date_from desc', limit=1)
        return period

    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Payroll Period',
        required=True,
        default=_default_period,
        help='Select the payroll period to report on.'
    )
    date_from = fields.Date(
        string='Start Date',
        related='period_id.date_from',
        readonly=False,
        store=True,
    )
    date_to = fields.Date(
        string='End Date',
        related='period_id.date_to',
        readonly=False,
        store=True,
    )
    payment_date = fields.Date(
        string='Date of Payment',
        related='period_id.payment_date',
        readonly=False,
        store=True,
    )
    payslip_run_id = fields.Many2one(
        'hr.payslip.run',
        string='Payslip Batch',
        domain="[('period_id', '=', period_id)]",
        help='Optionally filter by a specific payslip batch, or leave empty for all batches.'
    )
    state = fields.Selection([
        ('all', 'All (Draft & Done)'),
        ('done', 'Done Only'),
        ('draft', 'Draft Only'),
    ], string='Payslip Status', default='all', required=True)

    line_ids = fields.One2many(
        'bunna.payroll.summary.report.line',
        'wizard_id',
        string='Report Lines'
    )
    total_employees = fields.Integer(string='Total Employees', compute='_compute_totals')
    total_gross = fields.Float(string='Total Gross', digits=(16, 2), compute='_compute_totals')
    total_tax = fields.Float(string='Total Tax', digits=(16, 2), compute='_compute_totals')
    total_pension_emp = fields.Float(string='Total Pension (7%)', digits=(16, 2), compute='_compute_totals')
    total_pension_bnk = fields.Float(string='Total Pension (11%)', digits=(16, 2), compute='_compute_totals')
    total_deductions = fields.Float(string='Total Deductions', digits=(16, 2), compute='_compute_totals')
    total_net = fields.Float(string='Total Net Salary', digits=(16, 2), compute='_compute_totals')

    @api.depends('line_ids')
    def _compute_totals(self):
        for wiz in self:
            lines = wiz.line_ids
            wiz.total_employees = len(lines)
            wiz.total_gross = sum(lines.mapped('gross'))
            wiz.total_tax = sum(lines.mapped('income_tax'))
            wiz.total_pension_emp = sum(lines.mapped('pension_emp'))
            wiz.total_pension_bnk = sum(lines.mapped('pension_bnk'))
            wiz.total_deductions = sum(lines.mapped('total_ded'))
            wiz.total_net = sum(lines.mapped('net'))

    @api.onchange('period_id')
    def _onchange_period_id(self):
        if self.period_id:
            self.date_from = self.period_id.date_from
            self.date_to = self.period_id.date_to
            self.payment_date = self.period_id.payment_date
            self.payslip_run_id = False

    def _get_field_expr(self, table_name, col_name, table_alias):
        """Returns a safe SQL text extraction expression for JSONB or VARCHAR columns."""
        self.env.cr.execute("""
            SELECT data_type 
            FROM information_schema.columns 
            WHERE table_name = %s AND column_name = %s
        """, (table_name, col_name))
        row = self.env.cr.fetchone()
        if not row:
            return "''"
        data_type = str(row[0]).lower()
        lang = self.env.lang or 'en_US'
        if data_type in ('json', 'jsonb'):
            return f"COALESCE({table_alias}.{col_name}->>'{lang}', {table_alias}.{col_name}->>'en_US', {table_alias}.{col_name}::text, '')"
        else:
            return f"COALESCE({table_alias}.{col_name}, '')"

    def _get_report_data(self):
        """Ultra-fast bulk SQL query grouping payslip lines horizontally with full aggregate protection."""
        self.ensure_one()

        where_clauses = ["p.period_id = %s"]
        params = [self.period_id.id]

        if self.state == 'done':
            where_clauses.append("p.state = 'done'")
        elif self.state == 'draft':
            where_clauses.append("p.state = 'draft'")
        else:
            where_clauses.append("p.state != 'cancel'")

        if self.payslip_run_id:
            where_clauses.append("p.payslip_run_id = %s")
            params.append(self.payslip_run_id.id)

        where_sql = " AND ".join(where_clauses)

        # Dynamic schema detection for employee columns
        self.env.cr.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'hr_employee'
              AND column_name IN ('default_operating_unit_id', 'operating_unit_id', 'department_id', 'bank_account_id')
        """)
        emp_cols = {row[0] for row in self.env.cr.fetchall()}

        emp_expr = self._get_field_expr('hr_employee', 'name', 'e')

        if 'default_operating_unit_id' in emp_cols:
            ou_join = "LEFT JOIN operating_unit ou ON ou.id = e.default_operating_unit_id"
            ou_expr = self._get_field_expr('operating_unit', 'name', 'ou')
        elif 'operating_unit_id' in emp_cols:
            ou_join = "LEFT JOIN operating_unit ou ON ou.id = e.operating_unit_id"
            ou_expr = self._get_field_expr('operating_unit', 'name', 'ou')
        else:
            ou_join = ""
            ou_expr = "''"

        if 'department_id' in emp_cols:
            dept_join = "LEFT JOIN hr_department d ON d.id = e.department_id"
            dept_expr = self._get_field_expr('hr_department', 'name', 'd')
        else:
            dept_join = ""
            dept_expr = "''"

        if 'bank_account_id' in emp_cols:
            bank_join = "LEFT JOIN res_partner_bank ba ON ba.id = e.bank_account_id"
            bank_expr = self._get_field_expr('res_partner_bank', 'acc_number', 'ba')
        else:
            bank_join = ""
            bank_expr = "''"

        # Dynamic schema detection for version columns
        self.env.cr.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'hr_version'
              AND column_name IN ('contract_date_start', 'contract_date_end', 'date_start', 'date_end', 'wage', 'salary')
        """)
        v_cols = {row[0] for row in self.env.cr.fetchall()}

        if 'contract_date_start' in v_cols:
            c_start_expr = "MAX(v.contract_date_start)"
        elif 'date_start' in v_cols:
            c_start_expr = "MAX(v.date_start)"
        else:
            c_start_expr = "NULL"

        if 'contract_date_end' in v_cols:
            c_end_expr = "MAX(v.contract_date_end)"
        elif 'date_end' in v_cols:
            c_end_expr = "MAX(v.date_end)"
        else:
            c_end_expr = "NULL"

        if 'wage' in v_cols and 'salary' in v_cols:
            wage_expr = "MAX(COALESCE(v.wage, v.salary, 0.0))"
        elif 'wage' in v_cols:
            wage_expr = "MAX(COALESCE(v.wage, 0.0))"
        elif 'salary' in v_cols:
            wage_expr = "MAX(COALESCE(v.salary, 0.0))"
        else:
            wage_expr = "0.0"

        self.env.cr.execute("SELECT 1 FROM information_schema.tables WHERE table_name = 'employee_grade'")
        has_grade_table = bool(self.env.cr.fetchone())
        if has_grade_table:
            grade_join = "LEFT JOIN employee_grade eg ON eg.id = COALESCE(v.job_grade, e.job_grade, e.grade_id)"
            grade_expr = "COALESCE(eg.grade_name, eg.grade_code, '')"
        else:
            grade_join = ""
            grade_expr = "''"

        job_join = "LEFT JOIN hr_job hj ON hj.id = COALESCE(v.job_id, e.job_position)"
        # hj.name is a JSONB translation field — extract 'en_US' key directly in SQL
        # Fallback chain: hj.name->>'en_US', first value from hj.name, then v.job_title, e.job_name
        job_expr = (
            "COALESCE("
            "NULLIF(hj.name->>'en_US', ''), "
            "NULLIF(hj.name->>0, ''), "
            "NULLIF(v.job_title, ''), "
            "NULLIF(e.job_name, ''), "
            "'')"
        )

        query = f"""
            SELECT
                p.id AS slip_id,
                p.employee_id,
                MAX(COALESCE(NULLIF(e.barcode, ''), NULLIF(e.identification_id, ''), e.id::text)) AS emp_code,
                MAX({emp_expr}) AS emp_name,
                MAX({grade_expr}) AS grade_name,
                MAX({job_expr}) AS job_position,
                MAX(COALESCE(r.name, '')) AS batch_name,
                MAX({dept_expr}) AS dept_name,
                MAX({ou_expr}) AS ou_name,
                MAX({bank_expr}) AS bank_acc,
                p.date_from,
                p.date_to,
                p.state,
                COALESCE(p.payment_type, 'full') AS payment_type,
                COALESCE(p.proportional_days, 30) AS proportional_days,
                COALESCE(p.proportional_note, '') AS proportional_note,
                COALESCE(p.is_proportional, FALSE) AS is_proportional,
                COALESCE(p.is_partition, FALSE) AS is_partition,
                {c_start_expr} AS contract_start,
                {c_end_expr} AS contract_end,
                {wage_expr} AS contract_wage,
                COALESCE(MAX(wd.total_days), 0.0) AS worked_days,
                SUM(CASE WHEN pl.code = 'BASIC' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS basic,
                SUM(CASE WHEN pl.code IN ('HOUSERENT', 'HOUSING') THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS house_rent,
                SUM(CASE WHEN pl.code = 'SPECIAL_CAR' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS special_car,
                SUM(CASE WHEN pl.code = 'FUEL' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS fuel,
                SUM(CASE WHEN pl.code = 'RA' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS rep_alw,
                SUM(CASE WHEN pl.code = 'TRANSPORT' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS transport,
                SUM(CASE WHEN pl.code = 'HARDSHIP' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS hardship,
                SUM(CASE WHEN pl.code IN ('CIA', 'CIA-ALL') THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS cia,
                SUM(CASE WHEN pl.code = 'MOBILE' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS mobile,
                SUM(CASE WHEN pl.code = 'ACTING' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS acting,
                SUM(CASE WHEN pl.code = 'DISTURB' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS disturb,
                SUM(CASE WHEN pl.code = 'WRAPPING' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS wrapping,
                SUM(CASE WHEN pl.code = 'NO_ACCIDENT' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS no_accident,
                SUM(CASE WHEN pl.code IN ('OT', 'OVERTIME') THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS overtime,
                SUM(CASE WHEN pl.code = 'GROSS' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS gross,
                SUM(CASE WHEN pl.code = 'TOTEXE' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS totexe,
                SUM(CASE WHEN pl.code = 'TAXINC' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS taxinc,
                SUM(CASE WHEN pl.code = 'IT' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS income_tax,
                SUM(CASE WHEN pl.code = 'PENSION' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS pension_emp,
                SUM(CASE WHEN pl.code = 'PENSION_BNK' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS pension_bnk,
                SUM(CASE WHEN pl.code = 'PF' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS pf,
                SUM(CASE WHEN pl.code = 'CIAB' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS ciab,
                SUM(CASE WHEN pl.code = 'CS' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS cost_sharing,
                SUM(CASE WHEN pl.code = 'LU' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS labour_union,
                SUM(CASE WHEN pl.code = 'PENALTY' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS penalty,
                SUM(CASE WHEN pl.code = 'OD' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS od,
                SUM(CASE WHEN pl.code = 'COD' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS cod,
                SUM(CASE WHEN pl.code IN ('OTHER', 'ASBEZA') THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS other_ded,
                SUM(CASE WHEN pl.code = 'NET' THEN COALESCE(pl.amount, 0.0) ELSE 0 END) AS net
            FROM hr_payslip p
            JOIN hr_employee e ON e.id = p.employee_id
            LEFT JOIN hr_version v ON v.id = p.version_id
            LEFT JOIN hr_payslip_run r ON r.id = p.payslip_run_id
            {dept_join}
            {ou_join}
            {bank_join}
            {grade_join}
            {job_join}
            LEFT JOIN (
                SELECT payslip_id, SUM(number_of_days) as total_days
                FROM hr_payslip_worked_days
                GROUP BY payslip_id
            ) wd ON wd.payslip_id = p.id
            LEFT JOIN hr_payslip_line pl ON pl.slip_id = p.id
            WHERE {where_sql}
            GROUP BY p.id, p.employee_id, p.date_from, p.date_to, p.state, p.payment_type, p.proportional_days, p.proportional_note, p.is_proportional, p.is_partition
            ORDER BY MAX(e.name), MAX(e.barcode)
        """
        self.env.cr.execute(query, tuple(params))
        rows = self.env.cr.dictfetchall()

        # Fetch previous period Gross Salary per employee for audit comparison
        prev_gross_map = {}
        prev_period = False
        if self.period_id and self.period_id.date_from:
            prev_domain = [('date_from', '<', self.period_id.date_from)]
            if self.period_id.company_id:
                prev_domain.append(('company_id', '=', self.period_id.company_id.id))
            prev_period = self.env['hr.payroll.period'].search(prev_domain, order='date_from desc', limit=1)

        if prev_period and rows:
            emp_ids = list({r['employee_id'] for r in rows if r.get('employee_id')})
            if emp_ids:
                self.env.cr.execute("""
                    SELECT p.employee_id, COALESCE(SUM(pl.amount), 0.0) AS prev_gross
                    FROM hr_payslip p
                    LEFT JOIN hr_payslip_line pl ON pl.slip_id = p.id AND pl.code = 'GROSS'
                    WHERE p.period_id = %s
                      AND p.state != 'cancel'
                      AND p.employee_id IN %s
                    GROUP BY p.employee_id
                """, (prev_period.id, tuple(emp_ids)))
                for e_id, p_gross in self.env.cr.fetchall():
                    prev_gross_map[e_id] = float(p_gross or 0.0)

        # Helper to ensure any JSON/dict or JSON string return is safely converted to clean string
        def clean_str(val):
            if not val:
                return ''
            lang = self.env.lang or 'en_US'
            if isinstance(val, dict):
                return str(val.get(lang) or val.get('en_US') or next(iter(val.values()), ''))
            s = str(val).strip()
            if s.startswith('{') and s.endswith('}'):
                try:
                    import json
                    parsed = json.loads(s)
                    if isinstance(parsed, dict):
                        return str(parsed.get(lang) or parsed.get('en_US') or next(iter(parsed.values()), ''))
                except Exception:
                    pass
            return s

        # Calculate other allowances & total deductions dynamically
        for r in rows:
            r['emp_name'] = clean_str(r.get('emp_name'))
            r['grade_name'] = clean_str(r.get('grade_name'))
            r['job_position'] = clean_str(r.get('job_position'))
            r['dept_name'] = clean_str(r.get('dept_name'))
            r['ou_name'] = clean_str(r.get('ou_name'))
            r['bank_acc'] = clean_str(r.get('bank_acc'))

            all_alw_explicit = (
                r['basic'] + r['house_rent'] + r['special_car'] + r['fuel'] + r['rep_alw'] +
                r['transport'] + r['hardship'] + r['cia'] + r['mobile'] +
                r['acting'] + r['disturb'] + r['wrapping'] + r['no_accident'] + r['overtime']
            )
            r['other_alw'] = max(0.0, r['gross'] - all_alw_explicit)

            ded_sum = (
                r['income_tax'] + r['pension_emp'] + r['ciab'] +
                r['cost_sharing'] + r['labour_union'] + r['penalty'] +
                r['od'] + r['cod'] + r['other_ded']
            )
            r['total_ded'] = ded_sum if ded_sum > 0 else max(0.0, r['gross'] - r['net'])

            # Determine payment type: Full, Partial, or Proportional directly from payslip
            ptype = str(r.get('payment_type') or '').lower().strip()
            if ptype not in ('full', 'proportional', 'partial'):
                if r.get('is_partition'):
                    ptype = 'partial'
                elif r.get('is_proportional'):
                    ptype = 'proportional'
                else:
                    ptype = 'full'

            r['payment_type'] = ptype
            if ptype == 'proportional':
                r['payment_type_label'] = 'Proportional'
            elif ptype == 'partial':
                r['payment_type_label'] = 'Partial'
            else:
                r['payment_type_label'] = 'Full'

            # Gross comparison vs previous period
            curr_gross = round(float(r.get('gross') or 0.0), 2)
            emp_id = r.get('employee_id')
            if not prev_period or emp_id not in prev_gross_map:
                r['prev_gross'] = 0.0
                r['gross_diff'] = curr_gross
                r['is_gross_changed'] = False
                r['gross_change_status'] = 'new'
            else:
                p_gross = round(prev_gross_map[emp_id], 2)
                diff = round(curr_gross - p_gross, 2)
                r['prev_gross'] = p_gross
                r['gross_diff'] = diff
                if abs(diff) > 0.01:
                    r['is_gross_changed'] = True
                    r['gross_change_status'] = 'increased' if diff > 0 else 'decreased'
                else:
                    r['is_gross_changed'] = False
                    r['gross_change_status'] = 'unchanged'

        return rows

    def _populate_lines(self):
        """Populates the transient line records for interactive list view."""
        self.ensure_one()
        self.line_ids.unlink()

        rows = self._get_report_data()
        if not rows:
            raise UserError(_("No payslips found for period '%s' matching the selected criteria.") % self.period_id.name)

        # ── Audit gate: check period state, filter selection, and payslip states ──
        period_is_open = (self.period_id.state == 'open')
        filter_is_done_only = (self.state == 'done')
        slip_states = self.env['hr.payslip'].search([
            ('period_id', '=', self.period_id.id),
            ('state', '!=', 'cancel'),
        ]).mapped('state')
        all_payslips_done = bool(slip_states) and all(s == 'done' for s in slip_states)
        can_mark_audited = period_is_open and filter_is_done_only and all_payslips_done

        lines_val = []
        payment_date = self.payment_date or self.period_id.payment_date or self.date_to
        for r in rows:
            lines_val.append({
                'wizard_id': self.id,
                'slip_id': r['slip_id'],
                'employee_id': r['employee_id'],
                'employee_code': r['emp_code'],
                'employee_name': r['emp_name'],
                'grade_name': r.get('grade_name', ''),
                'job_position': r.get('job_position', ''),
                'payment_type': r.get('payment_type', 'full'),
                'payment_type_label': r.get('payment_type_label', 'Full'),
                'proportional_days': r.get('proportional_days', 30),
                'proportional_note': r.get('proportional_note', ''),
                'batch_name': r['batch_name'],
                'operating_unit_name': r.get('ou_name', ''),
                'department_name': r.get('dept_name', ''),
                'period_id': self.period_id.id,
                'period_name': self.period_id.name,
                'date_from': r['date_from'],
                'date_to': r['date_to'],
                'payment_date': payment_date,
                'state': r['state'],
                'bank_acc': r.get('bank_acc', ''),
                'basic': r['basic'],
                'house_rent': r['house_rent'],
                'special_car': r['special_car'],
                'fuel': r['fuel'],
                'rep_alw': r['rep_alw'],
                'transport': r['transport'],
                'hardship': r['hardship'],
                'cia': r['cia'],
                'mobile': r['mobile'],
                'acting': r['acting'],
                'disturb': r['disturb'],
                'wrapping': r['wrapping'],
                'no_accident': r['no_accident'],
                'overtime': r['overtime'],
                'other_alw': r['other_alw'],
                'gross': r['gross'],
                'prev_gross': r.get('prev_gross', 0.0),
                'gross_diff': r.get('gross_diff', 0.0),
                'is_gross_changed': r.get('is_gross_changed', False),
                'gross_change_status': r.get('gross_change_status', 'new'),
                'totexe': r['totexe'],
                'taxinc': r['taxinc'],
                'income_tax': r['income_tax'],
                'pension_emp': r['pension_emp'],
                'pension_bnk': r['pension_bnk'],
                'pf': r['pf'],
                'ciab': r['ciab'],
                'cost_sharing': r['cost_sharing'],
                'labour_union': r['labour_union'],
                'penalty': r['penalty'],
                'od': r['od'],
                'cod': r['cod'],
                'other_ded': r['other_ded'],
                'total_ded': r['total_ded'],
                'net': r['net'],
                # Audit gate flags (same value for all lines in this report run)
                'period_is_open': period_is_open,
                'all_payslips_done': all_payslips_done,
                'can_mark_audited': can_mark_audited,
            })

        self.env['bunna.payroll.summary.report.line'].create(lines_val)
        return can_mark_audited

    def action_view_list(self):
        """Displays all payslip horizontal information in an interactive Tree/List view without batch grouping."""
        self.ensure_one()
        can_mark_audited = self._populate_lines()
        list_view = self.env.ref('bunna_hr_payroll.view_bunna_payroll_summary_report_line_list', raise_if_not_found=False)
        search_view = self.env.ref('bunna_hr_payroll.view_bunna_payroll_summary_report_line_filter', raise_if_not_found=False)
        action = {
            'name': _('Payroll Summary (%s)') % self.period_id.name,
            'type': 'ir.actions.act_window',
            'res_model': 'bunna.payroll.summary.report.line',
            'view_mode': 'list',
            'views': [(list_view.id if list_view else False, 'list')],
            'domain': [('wizard_id', '=', self.id)],
            'context': {
                **self.env.context,
                'default_period_id': self.period_id.id,
                'default_wizard_id': self.id,
                'can_mark_audited': can_mark_audited,
            },
            'target': 'current',
        }
        if search_view:
            action['search_view_id'] = [search_view.id, 'search']
        return action

    def action_export_excel(self):
        """Generates an Excel (.xlsx or .csv) file with full horizontal payslip data."""
        self.ensure_one()
        rows = self._get_report_data()
        if not rows:
            raise UserError(_("No payslips found for period '%s' matching the selected criteria.") % self.period_id.name)

        payment_date_str = str(self.payment_date or self.period_id.payment_date or self.date_to)

        headers = [
            "No.", "Employee ID", "Employee Name", "Pay Type", "Branch / Unit", "Department",
            "Period", "Start Date", "End Date", "Payment Date", "Status", "Bank Account",
            "Basic Salary", "Housing Alw", "Special Car Alw", "Fuel Alw", "Rep Alw", "Transport Alw",
            "Hardship Alw", "CIA", "Mobile Alw", "Acting Alw", "Disturbance",
            "Wrapping Alw", "No Accident Alw", "Overtime", "Other Alw", "Gross Salary", "Tax Exemption", "Taxable Income",
            "Income Tax (PAYE)", "Pension 7% (Emp)", "Pension 11% (Bank)", "Provident Fund (2%)",
            "CIA (Bank)", "Cost Sharing", "Labour Union", "Disciplinary Penalty",
            "OD Deduction", "Court / Other Ded", "Other Deductions", "Total Deductions", "Net Salary"
        ]

        if xlsxwriter:
            output = io.BytesIO()
            workbook = xlsxwriter.Workbook(output, {'in_memory': True})
            worksheet = workbook.add_worksheet('Payroll Summary')

            # Formatting
            title_fmt = workbook.add_format({
                'bold': True, 'font_size': 14, 'font_color': '#541718', 'align': 'left', 'valign': 'vcenter'
            })
            subtitle_fmt = workbook.add_format({
                'bold': True, 'font_size': 11, 'font_color': '#333333', 'align': 'left', 'valign': 'vcenter'
            })
            meta_fmt = workbook.add_format({
                'font_size': 9, 'font_color': '#666666', 'italic': True
            })
            header_fmt = workbook.add_format({
                'bold': True, 'font_size': 9, 'font_color': '#FFFFFF', 'bg_color': '#541718',
                'align': 'center', 'valign': 'vcenter', 'border': 1, 'border_color': '#3b1011', 'text_wrap': True
            })
            cell_fmt = workbook.add_format({
                'font_size': 9, 'align': 'left', 'valign': 'vcenter', 'border': 1, 'border_color': '#E0E0E0'
            })
            cell_center_fmt = workbook.add_format({
                'font_size': 9, 'align': 'center', 'valign': 'vcenter', 'border': 1, 'border_color': '#E0E0E0'
            })
            cell_num_fmt = workbook.add_format({
                'font_size': 9, 'align': 'right', 'valign': 'vcenter', 'num_format': '#,##0.00', 'border': 1, 'border_color': '#E0E0E0'
            })
            total_label_fmt = workbook.add_format({
                'bold': True, 'font_size': 9, 'font_color': '#541718', 'bg_color': '#F8F9FA',
                'align': 'right', 'valign': 'vcenter', 'border': 1, 'border_color': '#BDBDBD'
            })
            total_num_fmt = workbook.add_format({
                'bold': True, 'font_size': 9, 'font_color': '#541718', 'bg_color': '#F8F9FA',
                'align': 'right', 'valign': 'vcenter', 'num_format': '#,##0.00', 'border': 1, 'border_color': '#BDBDBD'
            })

            # Title Block
            worksheet.write(0, 0, "BUNNA BANK S.C.", title_fmt)
            worksheet.write(1, 0, f"PAYROLL SUMMARY REPORT - {self.period_id.name}", subtitle_fmt)
            run_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            worksheet.write(2, 0, f"Period: {self.date_from} to {self.date_to} | Payment Date: {payment_date_str} | Generated: {run_ts}", meta_fmt)

            # Write Headers
            header_row = 4
            worksheet.set_row(header_row, 28)
            for col_idx, col_name in enumerate(headers):
                worksheet.write(header_row, col_idx, col_name, header_fmt)

            # Data rows
            row = header_row + 1
            num_start_col = 12
            for idx, r in enumerate(rows, start=1):
                worksheet.write(row, 0, idx, cell_center_fmt)
                worksheet.write(row, 1, r['emp_code'], cell_center_fmt)
                worksheet.write(row, 2, r['emp_name'], cell_fmt)
                worksheet.write(row, 3, r.get('payment_type_label', 'Full'), cell_center_fmt)
                worksheet.write(row, 4, r.get('ou_name', ''), cell_fmt)
                worksheet.write(row, 5, r.get('dept_name', ''), cell_fmt)
                worksheet.write(row, 6, self.period_id.name, cell_center_fmt)
                worksheet.write(row, 7, str(r['date_from']), cell_center_fmt)
                worksheet.write(row, 8, str(r['date_to']), cell_center_fmt)
                worksheet.write(row, 9, payment_date_str, cell_center_fmt)
                worksheet.write(row, 10, r['state'].upper(), cell_center_fmt)
                worksheet.write(row, 11, r.get('bank_acc', ''), cell_fmt)

                # Numbers (col 12 to 42)
                num_vals = [
                    r['basic'], r['house_rent'], r['special_car'], r['fuel'], r['rep_alw'], r['transport'],
                    r['hardship'], r['cia'], r['mobile'], r['acting'], r['disturb'],
                    r['wrapping'], r['no_accident'], r['overtime'], r['other_alw'], r['gross'], r['totexe'], r['taxinc'],
                    r['income_tax'], r['pension_emp'], r['pension_bnk'], r['pf'],
                    r['ciab'], r['cost_sharing'], r['labour_union'], r['penalty'],
                    r['od'], r['cod'], r['other_ded'], r['total_ded'], r['net']
                ]
                for c_offset, val in enumerate(num_vals):
                    worksheet.write(row, num_start_col + c_offset, float(val or 0.0), cell_num_fmt)
                row += 1

            # Total Row
            worksheet.write(row, 0, "", total_label_fmt)
            worksheet.write(row, 1, "", total_label_fmt)
            worksheet.write(row, 2, f"Total ({len(rows)} Employees)", total_label_fmt)
            for c in range(3, num_start_col):
                worksheet.write(row, c, "", total_label_fmt)

            start_row = header_row + 2
            end_row = row
            for c_offset in range(len(num_vals)):
                col_letter = xlsxwriter.utility.xl_col_to_name(num_start_col + c_offset)
                formula = f"=SUM({col_letter}{start_row}:{col_letter}{end_row})"
                worksheet.write_formula(row, num_start_col + c_offset, formula, total_num_fmt)

            worksheet.freeze_panes(header_row + 1, 4)
            worksheet.autofilter(header_row, 0, row - 1, len(headers) - 1)
            workbook.close()
            output.seek(0)

            filename = f"Payroll_Summary_{self.period_id.name.replace(' ', '_')}_{self.date_to}.xlsx"
            attachment = self.env['ir.attachment'].sudo().create({
                'name': filename,
                'type': 'binary',
                'datas': base64.b64encode(output.getvalue()),
                'res_model': self._name,
                'res_id': self.id,
                'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            })
        else:
            # Fallback to UTF-8-SIG CSV (native Excel compatible)
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow(headers)
            for idx, r in enumerate(rows, start=1):
                writer.writerow([
                    idx, r['emp_code'], r['emp_name'], r.get('payment_type_label', 'Full'), r.get('ou_name', ''), r.get('dept_name', ''),
                    self.period_id.name, str(r['date_from']), str(r['date_to']),
                    payment_date_str, r['state'].upper(), r.get('bank_acc', ''),
                    f"{r['basic']:.2f}", f"{r['house_rent']:.2f}", f"{r['special_car']:.2f}", f"{r['fuel']:.2f}",
                    f"{r['rep_alw']:.2f}", f"{r['transport']:.2f}", f"{r['hardship']:.2f}",
                    f"{r['cia']:.2f}", f"{r['mobile']:.2f}", f"{r['acting']:.2f}",
                    f"{r['disturb']:.2f}", f"{r['wrapping']:.2f}", f"{r['no_accident']:.2f}",
                    f"{r['overtime']:.2f}", f"{r['other_alw']:.2f}",
                    f"{r['gross']:.2f}", f"{r['totexe']:.2f}", f"{r['taxinc']:.2f}",
                    f"{r['income_tax']:.2f}", f"{r['pension_emp']:.2f}", f"{r['pension_bnk']:.2f}",
                    f"{r['pf']:.2f}", f"{r['ciab']:.2f}", f"{r['cost_sharing']:.2f}",
                    f"{r['labour_union']:.2f}", f"{r['penalty']:.2f}", f"{r['od']:.2f}", f"{r['cod']:.2f}",
                    f"{r['other_ded']:.2f}", f"{r['total_ded']:.2f}", f"{r['net']:.2f}",
                ])
            filename = f"Payroll_Summary_{self.period_id.name.replace(' ', '_')}_{self.date_to}.csv"
            attachment = self.env['ir.attachment'].sudo().create({
                'name': filename,
                'type': 'binary',
                'datas': base64.b64encode(output.getvalue().encode('utf-8-sig')),
                'res_model': self._name,
                'res_id': self.id,
                'mimetype': 'text/csv',
            })

        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }

    def action_print_pdf(self):
        """Generates the printable landscape PDF report."""
        self.ensure_one()
        self._populate_lines()
        return self.env.ref('bunna_hr_payroll.action_report_payroll_summary_pdf').report_action(self)


class BunnaPayrollSummaryReportLine(models.TransientModel):
    _name = 'bunna.payroll.summary.report.line'
    _description = 'Payroll Summary Report Line'
    _order = 'employee_name, employee_code'

    wizard_id = fields.Many2one('bunna.payroll.summary.report.wizard', string='Wizard', ondelete='cascade', index=True)
    slip_id = fields.Many2one('hr.payslip', string='Payslip', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True)
    employee_code = fields.Char(string='Employee ID', readonly=True)
    employee_name = fields.Char(string='Employee Name', readonly=True)
    grade_name = fields.Char(string='Grade', readonly=True)
    job_position = fields.Char(string='Position', readonly=True)
    payment_type = fields.Selection([
        ('full', 'Full'),
        ('partial', 'Partial'),
        ('proportional', 'Proportional')
    ], string='Pay Type', index=True, readonly=True)
    payment_type_label = fields.Char(string='Pay Type', readonly=True)
    proportional_days = fields.Integer(string='Days (Basis 30)', readonly=True)
    proportional_note = fields.Char(string='Movement / Partition Detail', readonly=True)
    batch_name = fields.Char(string='Payslip Batch', readonly=True)
    operating_unit_name = fields.Char(string='Branch / Operating Unit', readonly=True)
    department_name = fields.Char(string='Department', readonly=True)
    period_id = fields.Many2one('hr.payroll.period', string='Payroll Period', readonly=True)
    period_name = fields.Char(string='Period', readonly=True)
    date_from = fields.Date(string='Start Date', readonly=True)
    date_to = fields.Date(string='End Date', readonly=True)
    payment_date = fields.Date(string='Date of Payment', readonly=True)
    state = fields.Char(string='Status', readonly=True)
    bank_acc = fields.Char(string='Bank Account No', readonly=True)

    # Earnings & Allowances
    basic = fields.Float(string='Basic Salary', digits=(16, 2), readonly=True)
    house_rent = fields.Float(string='Housing Alw', digits=(16, 2), readonly=True)
    special_car = fields.Float(string='Special Car Alw', digits=(16, 2), readonly=True)
    fuel = fields.Float(string='Fuel Alw', digits=(16, 2), readonly=True)
    rep_alw = fields.Float(string='Rep Alw', digits=(16, 2), readonly=True)
    transport = fields.Float(string='Transport Alw', digits=(16, 2), readonly=True)
    hardship = fields.Float(string='Hardship Alw', digits=(16, 2), readonly=True)
    cia = fields.Float(string='CIA', digits=(16, 2), readonly=True)
    mobile = fields.Float(string='Mobile Alw', digits=(16, 2), readonly=True)
    acting = fields.Float(string='Acting Alw', digits=(16, 2), readonly=True)
    disturb = fields.Float(string='Disturbance', digits=(16, 2), readonly=True)
    wrapping = fields.Float(string='Wrapping Alw', digits=(16, 2), readonly=True)
    no_accident = fields.Float(string='No Accident Alw', digits=(16, 2), readonly=True)
    overtime = fields.Float(string='Overtime', digits=(16, 2), readonly=True)
    other_alw = fields.Float(string='Other Alw', digits=(16, 2), readonly=True)
    gross = fields.Float(string='Gross Salary', digits=(16, 2), readonly=True)
    prev_gross = fields.Float(string='Prev Gross', digits=(16, 2), readonly=True)
    gross_diff = fields.Float(string='Gross Diff', digits=(16, 2), readonly=True)
    is_gross_changed = fields.Boolean(string='Wage Changed', readonly=True, index=True)
    gross_change_status = fields.Selection([
        ('unchanged', 'Unchanged'),
        ('increased', 'Increased'),
        ('decreased', 'Decreased'),
        ('new', 'New / No Prior'),
    ], string='Gross Change', readonly=True, index=True)

    # Tax & Exemption
    totexe = fields.Float(string='Tax Exemption', digits=(16, 2), readonly=True)
    taxinc = fields.Float(string='Taxable Income', digits=(16, 2), readonly=True)

    # Deductions
    income_tax = fields.Float(string='Income Tax (PAYE)', digits=(16, 2), readonly=True)
    pension_emp = fields.Float(string='Pension 7%', digits=(16, 2), readonly=True)
    ciab = fields.Float(string='CIA (Bank)', digits=(16, 2), readonly=True)
    cost_sharing = fields.Float(string='Cost Sharing', digits=(16, 2), readonly=True)
    labour_union = fields.Float(string='Labour Union', digits=(16, 2), readonly=True)
    penalty = fields.Float(string='Disciplinary Penalty', digits=(16, 2), readonly=True)
    od = fields.Float(string='OD Deduction', digits=(16, 2), readonly=True)
    cod = fields.Float(string='Court / Other Ded', digits=(16, 2), readonly=True)
    other_ded = fields.Float(string='Other Deductions', digits=(16, 2), readonly=True)
    total_ded = fields.Float(string='Total Deductions', digits=(16, 2), readonly=True)

    # Employer Contributions
    pension_bnk = fields.Float(string='Pension 11% (Bank)', digits=(16, 2), readonly=True)
    pf = fields.Float(string='Provident Fund 2%', digits=(16, 2), readonly=True)

    # Net
    net = fields.Float(string='Net Salary', digits=(16, 2), readonly=True)

    # Audit gate flags — set once at populate time, same value across all lines for the period
    period_is_open = fields.Boolean(string='Period Open', default=False)
    all_payslips_done = fields.Boolean(string='All Payslips Done', default=False)
    can_mark_audited = fields.Boolean(string='Can Mark Audited', default=False)

    def action_open_payslip(self):
        """Redirect directly to the employee's payslip form view."""
        self.ensure_one()
        if not self.slip_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'name': _('Payslip - %s') % (self.employee_name or ''),
            'res_model': 'hr.payslip',
            'res_id': self.slip_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    def action_mark_period_audited(self):
        """Marks CBS journal entries for the report's payroll period as Audited."""
        if not (
            self.env.user.has_group('bunna_hr_payroll.group_hr_payroll_auditor')
            or self.env.user.has_group('bunna_hr_payroll.group_hr_payroll_manager')
        ):
            raise AccessError(_("Only Auditors or Admins can mark a payroll period as Audited."))
        period = self[:1].period_id if self else False
        if not period:
            ctx_period_id = self.env.context.get('default_period_id') or self.env.context.get('period_id')
            if ctx_period_id:
                period = self.env['hr.payroll.period'].browse(int(ctx_period_id)).exists()
        if not period:
            ctx_wiz_id = self.env.context.get('default_wizard_id')
            if ctx_wiz_id:
                wiz = self.env['bunna.payroll.summary.report.wizard'].browse(int(ctx_wiz_id)).exists()
                period = wiz.period_id if wiz else False
        if not period:
            last_line = self.search([('create_uid', '=', self.env.uid)], order='id desc', limit=1)
            period = last_line.period_id if last_line else False

        if not period:
            raise UserError(_("Could not determine the Payroll Period from this report."))

        # ── Server-side guard: period must be open, filter = 'done only', and all payslips done ──
        if period.state != 'open':
            raise UserError(_(
                "Cannot mark period '%s' as Audited: the payroll period must be in 'Open' state (current: %s)."
            ) % (period.name, period.state.capitalize()))

        # Guard: report must have been generated with 'Done Only' filter
        wiz_state = None
        ctx_wiz_id = self.env.context.get('default_wizard_id')
        if ctx_wiz_id:
            wiz = self.env['bunna.payroll.summary.report.wizard'].browse(int(ctx_wiz_id)).exists()
            wiz_state = wiz.state if wiz else None
        if not wiz_state and self:
            line = self[:1]
            wiz_state = line.wizard_id.state if hasattr(line, 'wizard_id') and line.wizard_id else None
        if wiz_state and wiz_state != 'done':
            raise UserError(_(
                "Cannot mark period as Audited: please regenerate the report using 'Done Only' filter."
            ))

        slip_states = self.env['hr.payslip'].search([
            ('period_id', '=', period.id),
            ('state', '!=', 'cancel'),
        ]).mapped('state')
        if not slip_states:
            raise UserError(_("No payslips found for period '%s'.") % period.name)
        not_done = [s for s in slip_states if s != 'done']
        if not_done:
            raise UserError(_(
                "Cannot mark period '%s' as Audited: %d payslip(s) are not in 'Done' state yet. "
                "All payslips must be confirmed/done before auditing."
            ) % (period.name, len(not_done)))

        JournalEntry = self.env['bunna.payroll.journal.entry']
        all_entries = JournalEntry.search([('period_id', '=', period.id)])
        if not all_entries:
            raise UserError(_("No CBS journal entries found for period '%s'.") % period.name)

        locked_states = (
            'CBSTRANSFERRED', 'cbs_transferred',
            'GROUPED', 'VALIDATED', 'VALIDATION_FAILED',
            'PROCESSING', 'IN_PROGRESS', 'POSTED', 'PARTIAL', 'COMPLETED', 'FAILED', 'TIMEOUT',
        )
        entries_to_audit = all_entries.filtered(lambda e: e.state not in locked_states)
        if not entries_to_audit:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Already Transferred (%s)') % period.name,
                    'message': _('All %d journal entries for %s are already CBS Transferred.') % (
                        len(all_entries), period.name
                    ),
                    'type': 'warning',
                    'sticky': False,
                }
            }

        now = fields.Datetime.now()
        entries_to_audit.sudo().write({
            'state': 'audited',
            'audited_date': now,
            'audited_by': self.env.user.id,
        })

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Period Marked Audited (%s)') % period.name,
                'message': _('%d journal entries for %s updated to Audited by %s on %s.') % (
                    len(entries_to_audit),
                    period.name,
                    self.env.user.name,
                    fields.Datetime.to_string(now),
                ),
                'type': 'success',
                'sticky': True,
            }
        }
