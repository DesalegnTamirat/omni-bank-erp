# -*- coding: utf-8 -*-
import logging
from collections import Counter
from datetime import datetime, time as dt_time

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

EXPERIENCE_LETTER_REPORT_NAME = 'hr_employee_custom.report_employee_experience_letter'
EXPERIENCE_LETTER_LOCK_NAMESPACE = 748291


class HrExperienceLetterConfig(models.Model):
    """Configuration policy controlling Experience Letter printing limits per period."""

    _name = 'hr.experience.letter.config'
    _description = 'Experience Letter Printing Policy'
    _inherit = ['mail.thread']

    name = fields.Char(
        string='Policy Name',
        required=True,
        default='Experience Letter Printing Policy',
        tracking=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        tracking=True,
    )
    restriction_enabled = fields.Boolean(
        string='Enable Printing Restriction',
        default=True,
        tracking=True,
        help="When enabled, employees cannot exceed the maximum Experience Letter print limit within the selected period.",
    )
    max_print_limit = fields.Integer(
        string='Maximum Print Limit',
        default=3,
        required=True,
        tracking=True,
        help="Maximum number of Experience Letters permitted per employee within each restriction period.",
    )
    restriction_period = fields.Selection([
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('yearly', 'Yearly'),
    ],
        string='Restriction Period',
        default='monthly',
        required=True,
        tracking=True,
        help="Period after which each employee's Experience Letter print allowance resets automatically.",
    )
    active = fields.Boolean(string='Active', default=True)
    total_print_count = fields.Integer(
        string='Total Logged Prints',
        compute='_compute_total_print_count',
    )

    _unique_company_id = models.Constraint(
        'unique(company_id)',
        'Only one Experience Letter Printing Policy can exist per company.',
    )

    @api.constrains('max_print_limit')
    def _check_max_print_limit(self):
        for rec in self:
            if rec.max_print_limit < 1:
                raise ValidationError(_("Maximum Print Limit must be at least 1."))

    def _compute_total_print_count(self):
        Log = self.env['hr.experience.letter.print.log'].sudo()
        for rec in self:
            domain = [('company_id', '=', rec.company_id.id)] if rec.company_id else []
            rec.total_print_count = Log.search_count(domain)

    @api.model
    def get_policy(self, company=None):
        """Return active policy record for the given company, creating defaults if missing."""
        target_company = company or self.env.company
        policy = self.sudo().search([
            ('company_id', '=', target_company.id),
            ('active', '=', True),
        ], limit=1)
        if not policy:
            policy = self.sudo().search([('active', '=', True)], limit=1)
        if not policy:
            policy = self.sudo().create({
                'name': 'Experience Letter Printing Policy',
                'company_id': target_company.id,
                'restriction_enabled': True,
                'max_print_limit': 3,
                'restriction_period': 'monthly',
            })
        return policy

    @api.model
    def action_open_policy(self):
        """Open the company's single Experience Letter Printing Policy form directly."""
        policy = self.get_policy()
        return {
            'name': _('Experience Letter Print Policy'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.experience.letter.config',
            'res_id': policy.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_view_print_history(self):
        """Open the Experience Letter printing history log."""
        self.ensure_one()
        return {
            'name': _('Experience Letter Print History'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.experience.letter.print.log',
            'view_mode': 'list,pivot,form',
            'domain': [('company_id', '=', self.company_id.id)] if self.company_id else [],
            'target': 'current',
        }

    @api.model
    def _get_period_bounds(self, period_type, reference_dt=None):
        """
        Compute calendar period boundaries for `period_type` in the user/company timezone.

        Returns a dict containing naive UTC bounds (`period_start`, `period_end`),
        human-readable `period_label`, `period_display`, and `next_reset_date`.
        """
        now_utc = reference_dt or fields.Datetime.now()
        if now_utc.tzinfo is None:
            now_utc_aware = pytz.UTC.localize(now_utc)
        else:
            now_utc_aware = now_utc.astimezone(pytz.UTC)

        tz_name = (
            self.env.context.get('tz')
            or self.env.user.tz
            or (self.env.company.partner_id.tz if self.env.company and self.env.company.partner_id else False)
            or 'Africa/Addis_Ababa'
        )
        try:
            local_tz = pytz.timezone(tz_name)
        except Exception:
            local_tz = pytz.UTC

        local_dt = now_utc_aware.astimezone(local_tz)
        local_date = local_dt.date()

        if period_type == 'quarterly':
            quarter_num = ((local_date.month - 1) // 3) + 1
            start_month = (quarter_num - 1) * 3 + 1
            start_date = local_date.replace(month=start_month, day=1)
            end_date = start_date + relativedelta(months=3)
            period_label = f"{start_date.year}-Q{quarter_num}"
            period_display = _("Quarterly")
        elif period_type == 'yearly':
            start_date = local_date.replace(month=1, day=1)
            end_date = start_date + relativedelta(years=1)
            period_label = f"{start_date.year}"
            period_display = _("Yearly")
        else:
            # Default: monthly
            start_date = local_date.replace(day=1)
            end_date = start_date + relativedelta(months=1)
            period_label = start_date.strftime('%Y-%m')
            period_display = _("Monthly")

        start_local = local_tz.localize(datetime.combine(start_date, dt_time.min))
        end_local = local_tz.localize(datetime.combine(end_date, dt_time.min))

        return {
            'period_start': start_local.astimezone(pytz.UTC).replace(tzinfo=None),
            'period_end': end_local.astimezone(pytz.UTC).replace(tzinfo=None),
            'period_label': period_label,
            'period_display': period_display,
            'next_reset_date': end_date.strftime('%Y-%m-%d'),
        }


class HrExperienceLetterPrintLog(models.Model):
    """Immutable audit log of successful Experience Letter print/generation operations."""

    _name = 'hr.experience.letter.print.log'
    _description = 'Experience Letter Printing History'
    _order = 'print_date desc, id desc'
    _rec_name = 'letter_reference'

    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        index=True,
        ondelete='cascade',
        readonly=True,
    )
    employee_name = fields.Char(string='Employee Name', readonly=True, index=True)
    employee_code = fields.Char(string='Employee ID / Badge', readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    job_id = fields.Many2one('hr.job', string='Job Position', readonly=True)
    operating_unit_id = fields.Many2one('operating.unit', string='Work Unit / Branch', readonly=True)
    company_id = fields.Many2one('res.company', string='Company', readonly=True, index=True)

    letter_reference = fields.Char(
        string='Experience Letter Reference',
        readonly=True,
        index=True,
    )
    print_date = fields.Datetime(
        string='Printing Date & Time',
        required=True,
        default=fields.Datetime.now,
        readonly=True,
        index=True,
    )
    printed_by_id = fields.Many2one(
        'res.users',
        string='Initiated By',
        required=True,
        default=lambda self: self.env.user,
        readonly=True,
        index=True,
    )

    print_count = fields.Integer(
        string='Successful Prints',
        default=1,
        readonly=True,
        help="Count indicator (1 per successful print operation) for period totals and pivot aggregation.",
    )
    print_sequence_in_period = fields.Integer(
        string='Print # in Period',
        readonly=True,
        help="Sequential print number for this employee within the applicable period.",
    )
    applied_max_limit = fields.Integer(
        string='Configured Limit',
        readonly=True,
    )
    restriction_enabled = fields.Boolean(
        string='Restriction Enabled',
        readonly=True,
    )
    period_type = fields.Selection([
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('yearly', 'Yearly'),
    ], string='Restriction Period', required=True, readonly=True, index=True)
    period_label = fields.Char(string='Period', readonly=True, index=True)
    period_start = fields.Datetime(string='Period Start', readonly=True)
    period_end = fields.Datetime(string='Period End', readonly=True)

    report_format = fields.Selection([
        ('pdf', 'PDF'),
        ('html', 'HTML'),
    ], string='Format', default='pdf', readonly=True)
    entry_point = fields.Char(string='Trigger Source', readonly=True)


class IrActionsReport(models.Model):
    """Centralized backend enforcement of Experience Letter printing limits."""

    _inherit = 'ir.actions.report'

    def _is_experience_letter_report(self, report_ref):
        """Return True if `report_ref` resolves to the Employee Experience Letter report."""
        if not report_ref:
            return False
        if isinstance(report_ref, str) and report_ref in (
            EXPERIENCE_LETTER_REPORT_NAME,
            'hr_employee_custom.action_report_employee_experience_letter',
        ):
            return True
        try:
            report = self._get_report(report_ref)
            return bool(report and report.report_name == EXPERIENCE_LETTER_REPORT_NAME)
        except Exception:
            return False

    def _normalize_employee_ids(self, res_ids):
        if not res_ids:
            return []
        if isinstance(res_ids, int):
            return [res_ids]
        if isinstance(res_ids, models.BaseModel):
            return list(res_ids.ids)
        return [int(x) for x in res_ids if x]

    def _acquire_experience_letter_locks(self, emp_ids):
        """Acquire deterministic per-employee transaction-scoped advisory locks."""
        for emp_id in sorted(set(emp_ids)):
            self.env.cr.execute(
                "SELECT pg_advisory_xact_lock(%s, %s)",
                (EXPERIENCE_LETTER_LOCK_NAMESPACE, int(emp_id)),
            )

    def _check_experience_letter_print_allowance(self, emp_ids, lock=True):
        """
        Validate whether the given employee IDs can print an Experience Letter under current policy.

        Raises UserError if any employee would exceed the configured limit for the active period.
        Returns `(policy, period_info, used_counts_by_emp)`.
        """
        emp_ids = self._normalize_employee_ids(emp_ids)
        if not emp_ids:
            return None, {}, {}

        if lock:
            self._acquire_experience_letter_locks(emp_ids)

        Config = self.env['hr.experience.letter.config'].sudo()
        Log = self.env['hr.experience.letter.print.log'].sudo()
        employees = self.env['hr.employee'].sudo().browse(list(dict.fromkeys(emp_ids)))

        first_company = employees[:1].company_id if employees else self.env.company
        policy = Config.get_policy(first_company)
        policy_data = {
            'restriction_enabled': bool(policy.restriction_enabled),
            'max_print_limit': int(policy.max_print_limit or 1),
            'restriction_period': policy.restriction_period or 'monthly',
        }
        period_info = Config._get_period_bounds(policy_data['restriction_period'])

        # Under Odoo's REPEATABLE READ isolation, a request that blocked on
        # pg_advisory_xact_lock still holds a snapshot predating the lock holder's
        # commit. Querying a fresh cursor after acquiring the lock ensures we see
        # all newly committed print logs, while max() preserves uncommitted writes
        # within the current transaction.
        fresh_counts = {}
        if lock:
            with self.env.registry.cursor() as check_cr:
                check_env = api.Environment(check_cr, self.env.uid, self.env.context)
                fresh_policy = check_env['hr.experience.letter.config'].sudo().get_policy(first_company)
                if fresh_policy and (
                    not policy.write_date
                    or (fresh_policy.write_date and fresh_policy.write_date > policy.write_date)
                ):
                    policy_data = {
                        'restriction_enabled': bool(fresh_policy.restriction_enabled),
                        'max_print_limit': int(fresh_policy.max_print_limit or 1),
                        'restriction_period': fresh_policy.restriction_period or 'monthly',
                    }
                    period_info = Config._get_period_bounds(policy_data['restriction_period'])
                CheckLog = check_env['hr.experience.letter.print.log'].sudo()
                for emp_id in dict.fromkeys(emp_ids):
                    fresh_counts[emp_id] = CheckLog.search_count([
                        ('employee_id', '=', emp_id),
                        ('print_date', '>=', period_info['period_start']),
                        ('print_date', '<', period_info['period_end']),
                    ])

        emp_requests = Counter(emp_ids)
        used_counts = {}
        violations = []

        for emp in employees:
            if not emp.exists():
                continue
            tx_used = Log.search_count([
                ('employee_id', '=', emp.id),
                ('print_date', '>=', period_info['period_start']),
                ('print_date', '<', period_info['period_end']),
            ])
            used = max(tx_used, fresh_counts.get(emp.id, 0))
            used_counts[emp.id] = used
            requested_qty = emp_requests.get(emp.id, 1)

            if policy_data['restriction_enabled'] and (used + requested_qty) > policy_data['max_print_limit']:
                remaining = max(0, policy_data['max_print_limit'] - used)
                violations.append(
                    _(
                        "- %(emp)s: %(used)d of %(limit)d %(period)s print(s) already used "
                        "(requested: %(req)d, remaining: %(rem)d)."
                    ) % {
                        'emp': emp.name,
                        'used': used,
                        'limit': policy_data['max_print_limit'],
                        'period': period_info['period_display'],
                        'req': requested_qty,
                        'rem': remaining,
                    }
                )

        if violations:
            raise UserError(_(
                "Experience Letter Printing Limit Exceeded!\n\n"
                "The maximum permitted limit of %(limit)d Experience Letter print(s) per %(period)s "
                "period (%(label)s) has been reached:\n%(details)s\n\n"
                "The printing allowance will automatically reset on %(reset_date)s."
            ) % {
                'limit': policy_data['max_print_limit'],
                'period': period_info['period_display'].lower(),
                'label': period_info['period_label'],
                'details': '\n'.join(violations),
                'reset_date': period_info['next_reset_date'],
            })

        return policy_data, period_info, used_counts

    def _record_experience_letter_prints(self, emp_ids, policy_data, period_info, used_counts, ref_map, report_format='pdf', entry_point='Report Action'):
        """Create immutable print history records after report rendering succeeds."""
        if not emp_ids or not policy_data:
            return
        Log = self.env['hr.experience.letter.print.log'].sudo()
        Employee = self.env['hr.employee'].sudo()
        now_dt = fields.Datetime.now()

        running_counts = dict(used_counts)
        log_vals_list = []

        for emp_id in emp_ids:
            emp = Employee.browse(emp_id)
            if not emp.exists():
                continue
            next_seq = running_counts.get(emp_id, 0) + 1
            running_counts[emp_id] = next_seq

            refs = ref_map.get(emp_id) if isinstance(ref_map, dict) else None
            letter_ref = refs.pop(0) if refs else False

            emp_code = (
                getattr(emp, 'identification_id', False)
                or getattr(emp, 'barcode', False)
                or str(emp.id)
            )
            ou_id = emp.default_operating_unit_id.id if hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id else False

            log_vals_list.append({
                'employee_id': emp.id,
                'employee_name': emp.name,
                'employee_code': emp_code,
                'department_id': emp.department_id.id if emp.department_id else False,
                'job_id': emp.job_id.id if emp.job_id else False,
                'operating_unit_id': ou_id,
                'company_id': (emp.company_id or self.env.company).id,
                'letter_reference': letter_ref or _('Generated'),
                'print_date': now_dt,
                'printed_by_id': self.env.user.id,
                'print_count': 1,
                'print_sequence_in_period': next_seq,
                'applied_max_limit': policy_data['max_print_limit'] if policy_data['restriction_enabled'] else 0,
                'restriction_enabled': policy_data['restriction_enabled'],
                'period_type': policy_data['restriction_period'],
                'period_label': period_info.get('period_label'),
                'period_start': period_info.get('period_start'),
                'period_end': period_info.get('period_end'),
                'report_format': report_format,
                'entry_point': entry_point,
            })

        if log_vals_list:
            Log.create(log_vals_list)

    def _ensure_rw_cursor_for_experience_letter(self):
        """
        If invoked on a read-only HTTP cursor (e.g. direct /report/pdf/... route),
        trigger Odoo's ReadOnlySqlTransaction -> RW retry BEFORE rendering wkhtmltopdf
        so PDF generation never runs twice and locks/logs execute in a RW transaction.
        """
        if self.env.cr.readonly:
            self.env.cr.execute("UPDATE ir_sequence SET id = id WHERE FALSE")

    def _get_layout(self):
        if self.env.context.get('_exp_letter_fast_layout'):
            fast_layout = self.env.ref('hr_employee_custom.experience_letter_minimal_layout', raise_if_not_found=False)
            if fast_layout:
                return fast_layout
        return super()._get_layout()

    @api.model
    def _build_wkhtmltopdf_args(
        self,
        paperformat_id,
        landscape,
        specific_paperformat_args=None,
        set_viewport_size=False,
    ):
        command_args = super()._build_wkhtmltopdf_args(
            paperformat_id,
            landscape,
            specific_paperformat_args=specific_paperformat_args,
            set_viewport_size=set_viewport_size,
        )
        if self.env.context.get('_exp_letter_fast_layout'):
            # Experience letter has zero JS; skip the default 1000ms wkhtmltopdf JS wait.
            for idx in range(len(command_args) - 1):
                if command_args[idx] == '--javascript-delay':
                    command_args[idx + 1] = '0'
                    break
        return command_args

    def report_action(self, docids, data=None, config=True):
        if self._is_experience_letter_report(self):
            emp_ids = self._normalize_employee_ids(docids)
            if emp_ids:
                self._check_experience_letter_print_allowance(emp_ids, lock=False)
        return super().report_action(docids, data=data, config=config)

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        if self._is_experience_letter_report(report_ref):
            emp_ids = self._normalize_employee_ids(res_ids)
            if emp_ids:
                self._ensure_rw_cursor_for_experience_letter()
                policy, period_info, used_counts = self._check_experience_letter_print_allowance(emp_ids, lock=True)
                ref_map = {}
                ctx_self = self.with_context(
                    _exp_letter_ref_map=ref_map,
                    _exp_letter_pdf_rendering=True,
                    _exp_letter_fast_layout=True,
                )
                result = super(IrActionsReport, ctx_self)._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
                entry_point = self.env.context.get('_exp_letter_entry_point') or 'PDF Report Print'
                self._record_experience_letter_prints(
                    emp_ids, policy, period_info, used_counts, ref_map,
                    report_format='pdf',
                    entry_point=entry_point,
                )
                return result
        return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)

    @api.model
    def _render_qweb_html(self, report_ref, docids, data=None):
        if (
            self._is_experience_letter_report(report_ref)
            and not self.env.context.get('_exp_letter_pdf_rendering')
        ):
            emp_ids = self._normalize_employee_ids(docids)
            if emp_ids:
                self._ensure_rw_cursor_for_experience_letter()
                policy, period_info, used_counts = self._check_experience_letter_print_allowance(emp_ids, lock=True)
                ref_map = {}
                ctx_self = self.with_context(_exp_letter_ref_map=ref_map)
                result = super(IrActionsReport, ctx_self)._render_qweb_html(report_ref, docids, data=data)
                entry_point = self.env.context.get('_exp_letter_entry_point') or 'HTML Report Preview'
                self._record_experience_letter_prints(
                    emp_ids, policy, period_info, used_counts, ref_map,
                    report_format='html',
                    entry_point=entry_point,
                )
                return result
        return super()._render_qweb_html(report_ref, docids, data=data)
