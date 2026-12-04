# -*- coding: utf-8 -*-
from datetime import date, timedelta
from markupsafe import Markup
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class DisciplineAttendanceScanWizard(models.TransientModel):
    _name = 'discipline.attendance.scan.wizard'
    _description = 'Scan Bank Attendance Violations (HR Mandate)'

    @api.model
    def default_get(self, fields_list):
        user = self.env.user
        is_hr_admin = (
            user.has_group('discipline_management.group_discipline_admin') or
            user.has_group('discipline_management.group_discipline_pomd') or
            user.has_group('base.group_system') or
            self.env.su
        )
        if not is_hr_admin:
            raise UserError(_("Access Restricted: Attendance violation scans can only be performed by Human Resources / POMD."))

        res = super().default_get(fields_list)
        today = fields.Date.context_today(self)
        yesterday = today - timedelta(days=1)
        
        launch_str = self.env['ir.config_parameter'].sudo().get_param('discipline.system_launch_date', False)
        launch_date = fields.Date.from_string(launch_str) if launch_str else False

        start_of_month = today.replace(day=1)
        if launch_date and launch_date > start_of_month:
            start_date = launch_date
        else:
            start_date = start_of_month

        end_date = yesterday if yesterday >= start_date else today

        res['date_from'] = start_date
        res['date_to'] = end_date
        return res

    period_preset = fields.Selection([
        ('this_week', 'This Week (Monday to Yesterday)'),
        ('this_month', 'This Month (Month-to-Date)'),
        ('custom', 'Custom Date Range'),
    ], string='Evaluation Period', default=False)

    date_from = fields.Date(string='Scan Start Date', required=True)
    date_to = fields.Date(string='Scan End Date', required=True)

    skip_existing_active_cases = fields.Boolean(
        string='Skip Employees with Open Cases',
        default=True,
        help='If checked, will not create duplicate cases for employees who already have active or pending disciplinary cases in this period.'
    )

    total_employees_count = fields.Integer(
        string='Employees to Evaluate',
        compute='_compute_stats',
        help='Total active bank employees that will be evaluated across the bank.'
    )

    policy_summary_html = fields.Html(
        string='Active Bank Policy Thresholds',
        compute='_compute_stats'
    )

    @api.model
    def _get_active_contracted_employee_ids(self):
        """Returns IDs of employees who are active in hr.employee AND have an active contract in hr.version."""
        self.env.cr.execute("""
            SELECT DISTINCT he.id 
            FROM hr_employee he
            JOIN hr_version hv ON hv.employee_id = he.id
            WHERE he.active = true AND hv.active = true
        """)
        rows = self.env.cr.fetchall()
        if rows:
            return [r[0] for r in rows]
        return self.env['hr.employee'].sudo().search([('active', '=', True)]).ids

    @api.depends('date_from', 'date_to')
    def _compute_stats(self):
        active_ids = self._get_active_contracted_employee_ids()
        emp_count = len(active_ids)
        for rec in self:
            rec.total_employees_count = emp_count
            rec.policy_summary_html = False

    @api.model
    def _get_preset_dates(self, preset):
        today = fields.Date.context_today(self)
        yesterday = today - timedelta(days=1)
        launch_str = self.env['ir.config_parameter'].sudo().get_param('discipline.system_launch_date', False)
        launch_date = fields.Date.from_string(launch_str) if launch_str else False

        if preset == 'this_week':
            start_of_week = today - timedelta(days=today.weekday())
            if launch_date and start_of_week < launch_date:
                start_of_week = launch_date
            return start_of_week, (yesterday if yesterday >= start_of_week else today)
        elif preset == 'this_month':
            start_of_month = today.replace(day=1)
            if launch_date and start_of_month < launch_date:
                start_of_month = launch_date
            return start_of_month, (yesterday if yesterday >= start_of_month else today)
        return False, False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            preset = vals.get('period_preset')
            if preset and preset != 'custom':
                d_from, d_to = self._get_preset_dates(preset)
                if d_from and d_to:
                    vals.setdefault('date_from', d_from)
                    vals.setdefault('date_to', d_to)
        return super().create(vals_list)

    @api.onchange('period_preset')
    def _onchange_period_preset(self):
        if self.period_preset and self.period_preset != 'custom':
            d_from, d_to = self._get_preset_dates(self.period_preset)
            if d_from and d_to:
                self.date_from = d_from
                self.date_to = d_to

    def action_scan_and_initiate(self):
        """Execute bank-wide attendance & absence scan for HR using central settings."""
        self.ensure_one()
        user = self.env.user
        is_hr_admin = (
            user.has_group('discipline_management.group_discipline_admin') or
            user.has_group('discipline_management.group_discipline_pomd') or
            user.has_group('base.group_system') or
            self.env.su
        )
        if not is_hr_admin:
            raise UserError(_("Access Restricted: Attendance violation scans can only be performed by Human Resources / POMD."))

        if not self.date_from or not self.date_to:
            raise UserError(_("Please specify both Scan Start Date and Scan End Date."))

        if self.date_from > self.date_to:
            raise UserError(_("Scan Start Date cannot be later than Scan End Date."))

        launch_str = self.env['ir.config_parameter'].sudo().get_param('discipline.system_launch_date', False)
        launch_date = fields.Date.from_string(launch_str) if launch_str else False
        if launch_date and self.date_from < launch_date:
            raise UserError(_(
                "System Launch Date Barrier:\n"
                "The Disciplinary System Go-Live Date is configured as %s in Settings.\n"
                "You cannot initiate automated attendance disciplinary cases for dates prior to %s."
            ) % (launch_date, launch_date))

        # 1. Scope: All active bank employees with active contracts in hr.version
        active_ids = self._get_active_contracted_employee_ids()
        all_active_employees = self.env['hr.employee'].sudo().browse(active_ids)
        if not all_active_employees:
            raise UserError(_("No active contracted employees found to evaluate."))

        # 2. Automatically execute scan reading thresholds dynamically from Settings
        cases = self.env['hr.attendance'].scan_and_initiate_attendance_cases(
            employee_ids=all_active_employees,
            date_from=self.date_from,
            date_to=self.date_to,
            violation_type='all',
            skip_existing_active_cases=self.skip_existing_active_cases,
            ignore_disabled_setting=True,
        )

        emp_count = len(all_active_employees)
        case_count = len(cases)

        list_view = self.env.ref('discipline_management.view_discipline_attendance_case_list')
        form_view = self.env.ref('discipline_management.view_discipline_attendance_case_form')
        search_view = self.env.ref('discipline_management.view_discipline_attendance_case_search')

        if cases:
            title = _('Attendance Disciplinary Cases Generated')
            message = _(
                'Successfully generated %d attendance disciplinary case(s) across %d active bank employee(s) for period %s to %s.'
            ) % (case_count, emp_count, self.date_from, self.date_to)
            msg_type = 'success'
            act_window = {
                'type': 'ir.actions.act_window',
                'name': _('Initiated Attendance Disciplinary Cases (%d Created)') % case_count,
                'res_model': 'discipline.attendance.case',
                'view_mode': 'list,form',
                'views': [(list_view.id, 'list'), (form_view.id, 'form')],
                'search_view_id': [search_view.id, 'search'],
                'domain': [('id', 'in', cases.ids)],
                'target': 'current',
                'context': {'discipline_scope': True, 'create': False},
            }
        else:
            title = _('Bank-Wide Attendance Evaluation Complete')
            message = _(
                'Zero records generated: No unexcused absence or tardiness violations exceeding configured policy thresholds were found across all %d active bank employee(s) for period %s to %s.'
            ) % (emp_count, self.date_from, self.date_to)
            msg_type = 'info'
            act_window = {
                'type': 'ir.actions.act_window',
                'name': _('Attendance Disciplinary Cases'),
                'res_model': 'discipline.attendance.case',
                'view_mode': 'list,form',
                'views': [(list_view.id, 'list'), (form_view.id, 'form')],
                'search_view_id': [search_view.id, 'search'],
                'domain': [],
                'target': 'current',
                'context': {'discipline_scope': True, 'create': False},
            }

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': message,
                'type': msg_type,
                'sticky': False,
                'next': act_window,
            }
        }
