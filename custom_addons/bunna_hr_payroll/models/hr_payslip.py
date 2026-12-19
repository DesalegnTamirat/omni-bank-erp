import logging
from collections import defaultdict
from odoo import api, fields, models, tools, _
from odoo.exceptions import UserError, ValidationError
import babel
from datetime import date, datetime, time
from dateutil.relativedelta import relativedelta
from pytz import timezone

_logger = logging.getLogger(__name__)


class HrVersion(models.Model):
    """
    Employee contract based on the visa, work permits
    allows to configure different Salary structure
    """
    _inherit = 'hr.version'
    _description = 'Employee Contract'

    struct_id = fields.Many2one('hr.payroll.structure', string='Salary Structure')
    schedule_pay = fields.Selection([
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('semi-annually', 'Semi-annually'),
        ('annually', 'Annually'),
        ('weekly', 'Weekly'),
        ('bi-weekly', 'Bi-weekly'),
        ('bi-monthly', 'Bi-monthly'),
    ], string='Scheduled Pay', index=True, default='monthly',
        help="Defines the frequency of the wage payment.")
    resource_calendar_id = fields.Many2one(required=True, help="Employee's working schedule.")
    hra = fields.Monetary(string='HRA', help="House rent allowance.")
    travel_allowance = fields.Monetary(string="Travel Allowance", help="Travel allowance")
    da = fields.Monetary(string="DA", help="Dearness allowance")
    meal_allowance = fields.Monetary(string="Meal Allowance", help="Meal allowance")
    medical_allowance = fields.Monetary(string="Medical Allowance", help="Medical allowance")
    other_allowance = fields.Monetary(string="Other Allowance", help="Other allowances")
    type_id = fields.Many2one('hr.contract.type', string="Employee Category",
                              required=True, help="Employee category",
                              default=lambda self: self.env['hr.contract.type'].search([], limit=1))

    def get_all_structures(self):
        """
        @return: the structures linked to the given contracts, ordered by hierachy (parent=False first,
                 then first level children and so on) and without duplicata
        """
        structures = self.mapped('struct_id')
        if not structures:
            return []
        # YTI TODO return browse records
        return list(set(structures._get_parent_structure().ids))

    def get_attribute(self, code, attribute):
        return self.env['hr.contract.advantage.template'].search([('code', '=', code)], limit=1)[attribute]

    def set_attribute_value(self, code, active):
        for contract in self:
            if active:
                value = self.env['hr.contract.advantage.template'].search([('code', '=', code)], limit=1).default_value
                contract[code] = value
            else:
                contract[code] = 0.0


class SegmentVersionProxy:
    """Wraps an hr.version record to provide segment-specific wage, grade, position, and operating unit."""
    def __init__(self, real_version, wage=None, grade=None, job=None, ou=None, state=None):
        object.__setattr__(self, '_real', real_version)
        object.__setattr__(self, '_wage', wage)
        object.__setattr__(self, '_grade', grade)
        object.__setattr__(self, '_job', job)
        object.__setattr__(self, '_ou', ou)
        object.__setattr__(self, '_state', state)

    def __getattr__(self, name):
        if name in ('wage', 'salary') and self._wage is not None:
            return self._wage
        if name == 'state' and self._state is not None:
            return self._state
        if name in ('grade_id', 'job_grade') and self._grade is not None:
            return self._grade
        if name in ('job_id', 'job_position') and self._job is not None:
            return self._job
        if name in ('operating_unit_id', 'default_operating_unit_id') and self._ou is not None:
            return self._ou
        return getattr(self._real, name)

    def __setattr__(self, name, value):
        setattr(self._real, name, value)

    def __bool__(self):
        return bool(self._real)


class SegmentEmployeeProxy:
    """Wraps an hr.employee record to provide segment-specific grade, position, and operating unit."""
    def __init__(self, real_employee, grade=None, job=None, ou=None):
        object.__setattr__(self, '_real', real_employee)
        object.__setattr__(self, '_grade', grade)
        object.__setattr__(self, '_job', job)
        object.__setattr__(self, '_ou', ou)

    def __getattr__(self, name):
        if name in ('grade_id', 'job_grade') and self._grade is not None:
            return self._grade
        if name in ('job_id', 'job_position') and self._job is not None:
            return self._job
        if name in ('operating_unit_id', 'default_operating_unit_id') and self._ou is not None:
            return self._ou
        return getattr(self._real, name)

    def __setattr__(self, name, value):
        setattr(self._real, name, value)

    def __bool__(self):
        return bool(self._real)


class HrPayslip(models.Model):
    _name = 'hr.payslip'
    _description = 'Pay Slip'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    struct_id = fields.Many2one('hr.payroll.structure', string='Structure',
                                help='Defines the rules that have to be applied to this payslip, accordingly '
                                     'to the version/contract chosen.')
    name = fields.Char(string='Payslip Name')
    number = fields.Char(string='Reference', copy=False)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Operating Unit',
        compute='_compute_operating_unit_id',
        store=True,
        readonly=True,
        index=True
    )
    date_from = fields.Date(string='Date From', required=True,
                            default=lambda self: fields.Date.to_string(date.today().replace(day=1)))
    date_to = fields.Date(string='Date To', required=True,
                          default=lambda self: fields.Date.to_string(
                              (datetime.now() + relativedelta(months=+1, day=1, days=-1)).date()))
    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Period',
        index=True,
        domain="[('state', '=', 'open')]",
        help='Select an open payroll period to automatically set start date, end date, and payment date.'
    )
    payment_date = fields.Date(
        string='Date of Payment',
        copy=False,
        help='Date when salary payment is processed or disbursed'
    )

    # Proportional, Partition & Transfer Tracking
    payment_type = fields.Selection([
        ('full', 'Full Payment'),
        ('proportional', 'Proportional Payment'),
        ('partial', 'Partial Payment'),
    ], string='Payment Type', compute='_compute_payment_type', store=True, readonly=True, index=True,
       help='Indicates whether salary calculation is Full (worked full month), Proportional (worked full month with mid-period promotion/transfer), or Partial (new hire/exit worked less than 30 days).')
    is_proportional = fields.Boolean(
        string='Proportional Calculation',
        default=False,
        help='True if salary was calculated proportionally due to a mid-period promotion, wage change, or transfer.'
    )
    is_partition = fields.Boolean(
        string='New Hire Partition',
        default=False,
        help='True if employee joined mid-period and was paid only for days worked.'
    )

    @api.depends('is_proportional', 'is_partition')
    def _compute_payment_type(self):
        for rec in self:
            if rec.is_partition:
                rec.payment_type = 'partial'
            elif rec.is_proportional:
                rec.payment_type = 'proportional'
            else:
                rec.payment_type = 'full'
    proportional_days = fields.Integer(
        string='Days Worked in Period',
        default=30,
        help='Actual days worked considered out of a fixed 30-day month basis.'
    )
    proportional_note = fields.Char(
        string='Movement / Partition Detail',
        help='Detailed description of the mid-period movement or partition.'
    )
    has_ou_transfer = fields.Boolean(
        string='Operating Unit Transfer',
        default=False,
        help='True if the employee transferred to a different work unit/branch during this payroll period.'
    )
    transfer_from_ou_id = fields.Many2one(
        'operating.unit',
        string='Transferred From Work Unit'
    )
    transfer_to_ou_id = fields.Many2one(
        'operating.unit',
        string='Transferred To Work Unit'
    )
    transfer_days_from = fields.Integer(
        string='Days in Previous Work Unit',
        default=0
    )
    transfer_days_to = fields.Integer(
        string='Days in Current Work Unit',
        default=0
    )
    old_wage = fields.Float(
        string='Old Wage',
        digits=(16, 2),
        readonly=True,
        help='Previous monthly wage before mid-period promotion/wage change (or 0.0 for new hire partial payment).'
    )
    new_wage = fields.Float(
        string='New Wage',
        digits=(16, 2),
        readonly=True,
        help='New/current monthly wage used in proportional or partial salary calculation.'
    )

    @api.onchange('period_id')
    def _onchange_period_id(self):
        if self.period_id:
            self.date_from = self.period_id.date_from
            self.date_to = self.period_id.date_to
            self.payment_date = self.period_id.payment_date

    @api.model_create_multi
    def create(self, vals_list):
        period_ids = {v['period_id'] for v in vals_list if v.get('period_id')}
        period_map = {
            p.id: p for p in self.env['hr.payroll.period'].sudo().browse(list(period_ids))
        } if period_ids else {}
        for vals in vals_list:
            pid = vals.get('period_id')
            if pid and pid in period_map and period_map[pid].payment_date:
                vals['payment_date'] = period_map[pid].payment_date
        return super().create(vals_list)

    state = fields.Selection([
        ('draft', 'Draft'),
        ('verify', 'Waiting'),
        ('done', 'Done'),
        ('cancel', 'Rejected'),
    ], string='Status', index=True, readonly=True, copy=False, default='draft',
        help="""* When the payslip is created the status is \'Draft\'
                \n* If the payslip is under verification, the status is \'Waiting\'.
                \n* If the payslip is confirmed then status is set to \'Done\'.
                \n* When user cancel payslip the status is \'Rejected\'.""")

    line_ids = fields.One2many('hr.payslip.line', 'slip_id', string='Payslip Lines')
    company_id = fields.Many2one(
        'res.company', string='Company', copy=False,
        default=lambda self: self.env.company
    )
    worked_days_line_ids = fields.One2many(
        'hr.payslip.worked_days', 'payslip_id',
        string='Payslip Worked Days', copy=True
    )
    input_line_ids = fields.One2many(
        'hr.payslip.input', 'payslip_id',
        string='Payslip Inputs', copy=True
    )
    paid = fields.Boolean(string='Made Payment Order ? ', copy=False)
    note = fields.Text(string='Internal Note')

    # MIGRATION: Replaced contract_id with version_id
    version_id = fields.Many2one('hr.version', string='Employment Version/Contract')

    details_by_salary_rule_category = fields.One2many('hr.payslip.line',
                                                      compute='_compute_details_by_salary_rule_category',
                                                      string='Details by Salary Rule Category')
    credit_note = fields.Boolean(string='Credit Note',
                                 help="Indicates this payslip has a refund of another")
    payslip_run_id = fields.Many2one('hr.payslip.run', string='Payslip Batches', copy=False, index=True)
    payslip_count = fields.Integer(compute='_compute_payslip_count', string="Payslip Computation Details")

    @api.depends('employee_id', 'employee_id.default_operating_unit_id', 'version_id', 'version_id.operating_unit_id')
    def _compute_operating_unit_id(self):
        for payslip in self:
            ou = False
            if payslip.employee_id:
                ou = getattr(payslip.employee_id, 'default_operating_unit_id', False) or getattr(payslip.employee_id, 'operating_unit_id', False)
            if not ou and payslip.version_id:
                ou = getattr(payslip.version_id, 'operating_unit_id', False)
            payslip.operating_unit_id = ou

    @api.model
    def init(self):
        super().init()
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("""
                    DO $$
                    BEGIN
                        IF EXISTS (
                            SELECT 1 FROM information_schema.columns 
                            WHERE table_name = 'hr_payslip' AND column_name = 'operating_unit_id'
                        ) THEN
                            UPDATE hr_payslip
                            SET operating_unit_id = COALESCE(
                                (SELECT e.default_operating_unit_id FROM hr_employee e WHERE e.id = hr_payslip.employee_id),
                                (SELECT v.operating_unit_id FROM hr_version v WHERE v.id = hr_payslip.version_id)
                            )
                            WHERE operating_unit_id IS NULL;
                        END IF;
                    END $$;
                """)
        except Exception as e:
            _logger.warning("Failed to populate operating_unit_id in hr_payslip init: %s", e)

    def _compute_details_by_salary_rule_category(self):
        for payslip in self:
            payslip.details_by_salary_rule_category = payslip.mapped('line_ids').filtered(lambda line: line.category_id)

    def _compute_payslip_count(self):
        for payslip in self:
            payslip.payslip_count = len(payslip.line_ids)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        if any(self.filtered(lambda payslip: payslip.date_from > payslip.date_to)):
            raise ValidationError(_("Payslip 'Date From' must be earlier 'Date To'."))

    def action_payslip_draft(self):
        slips_to_draft = self.filtered(lambda s: s.state != 'draft')
        if not slips_to_draft:
            return True

        done_slips = slips_to_draft.filtered(lambda s: s.state == 'done' and s.version_id)
        if done_slips:
            self.env.cr.execute("""
                SELECT pl.slip_id, COALESCE(pl.amount, 0.0), p.version_id
                FROM hr_payslip_line pl
                JOIN hr_payslip p ON p.id = pl.slip_id
                WHERE pl.slip_id IN %s AND pl.code = 'CS' AND COALESCE(pl.amount, 0.0) > 0
            """, (tuple(done_slips.ids),))
            for slip_id, cs_amt, version_id in self.env.cr.fetchall():
                if cs_amt > 0 and version_id:
                    self.env.cr.execute("""
                        UPDATE hr_version
                        SET cost_sharing = GREATEST(0.0, COALESCE(cost_sharing, 0.0) - %s),
                            cost_sharing_period = GREATEST(0, COALESCE(cost_sharing_period, 0) - 1)
                        WHERE id = %s
                    """, (float(cs_amt), version_id))

        slips_to_draft.with_context(
            tracking_disable=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            no_audit=True,
        ).write({'state': 'draft'})
        return True

    def action_payslip_done(self):
        slips_to_done = self.filtered(lambda s: s.state != 'done')
        if not slips_to_done:
            return True

        # Validation: Reference (number) must exist before marking as done
        missing_ref = slips_to_done.filtered(lambda s: not (s.number and str(s.number).strip()))
        if missing_ref:
            emp_names = ", ".join(missing_ref.mapped('employee_id.name')[:5])
            total_missing = len(missing_ref)
            extra_msg = f" and {total_missing - 5} more" if total_missing > 5 else ""
            raise UserError(_(
                "Cannot mark payslip as done because the Reference number is missing.\n\n"
                "The following payslip(s) have no Reference:\n"
                "• %s%s\n\n"
                "A Reference is required before a payslip can be confirmed."
            ) % (emp_names, extra_msg))

        # Only compute uncomputed slips (skip re-computation if lines already exist)
        uncomputed = slips_to_done.filtered(lambda s: not s.line_ids)
        if uncomputed:
            uncomputed.compute_sheet()

        # Bulk Cost Sharing update for slips that have CS > 0
        cs_slips = slips_to_done.filtered(lambda s: s.version_id)
        if cs_slips:
            self.env.cr.execute("""
                SELECT pl.slip_id, COALESCE(pl.amount, 0.0), p.version_id
                FROM hr_payslip_line pl
                JOIN hr_payslip p ON p.id = pl.slip_id
                WHERE pl.slip_id IN %s AND pl.code = 'CS' AND COALESCE(pl.amount, 0.0) > 0
            """, (tuple(cs_slips.ids),))
            for slip_id, cs_amt, version_id in self.env.cr.fetchall():
                if cs_amt > 0 and version_id:
                    self.env.cr.execute("""
                        UPDATE hr_version
                        SET cost_sharing = COALESCE(cost_sharing, 0.0) + %s,
                            cost_sharing_period = COALESCE(cost_sharing_period, 0) + 1
                        WHERE id = %s
                    """, (float(cs_amt), version_id))

        slips_to_done.with_context(
            tracking_disable=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            no_audit=True,
        ).write({'state': 'done'})

        # Finalize linked disciplinary penalties / refunds and deactivate lines for idempotency
        AdjLine = self.env['hr.payroll.adjustment.line'].sudo()
        for slip in slips_to_done:
            domain = [
                ('employee_id', '=', slip.employee_id.id),
                ('active', '=', True),
                ('adjustment_id.active', '=', True),
                ('discipline_penalty_ids', '!=', False),
            ]
            if slip.period_id:
                domain.append(('payroll_period_id', '=', slip.period_id.id))
            adj_lines = AdjLine.search(domain)
            if adj_lines:
                ref = slip.number or slip.name
                pens = adj_lines.mapped('discipline_penalty_ids').filtered(
                    lambda p: p.state in ('pending', 'transferred')
                )
                if pens:
                    pens.sudo().action_mark_deducted(payslip_reference=ref)
                adj_lines.with_context(from_api=True).write({'active': False})
        return True

    def action_payslip_cancel(self):
        slips_to_cancel = self.filtered(lambda s: s.state != 'cancel')
        if not slips_to_cancel:
            return True

        done_slips = slips_to_cancel.filtered(lambda s: s.state == 'done' and s.version_id)
        if done_slips:
            self.env.cr.execute("""
                SELECT pl.slip_id, COALESCE(pl.amount, 0.0), p.version_id
                FROM hr_payslip_line pl
                JOIN hr_payslip p ON p.id = pl.slip_id
                WHERE pl.slip_id IN %s AND pl.code = 'CS' AND COALESCE(pl.amount, 0.0) > 0
            """, (tuple(done_slips.ids),))
            for slip_id, cs_amt, version_id in self.env.cr.fetchall():
                if cs_amt > 0 and version_id:
                    self.env.cr.execute("""
                        UPDATE hr_version
                        SET cost_sharing = GREATEST(0.0, COALESCE(cost_sharing, 0.0) - %s),
                            cost_sharing_period = GREATEST(0, COALESCE(cost_sharing_period, 0) - 1)
                        WHERE id = %s
                    """, (float(cs_amt), version_id))

        slips_to_cancel.with_context(
            tracking_disable=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            no_audit=True,
        ).write({'state': 'cancel'})
        return True

    def refund_sheet(self):
        for payslip in self:
            copied_payslip = payslip.copy({'credit_note': True, 'name': _('Refund: ') + payslip.name})
            copied_payslip.compute_sheet()
            copied_payslip.action_payslip_done()
        form_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_form', False)
        list_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_tree', False)
        return {
            'name': (_("Refund Payslip")),
            'view_mode': 'list, form',
            'view_id': False,
            'res_model': 'hr.payslip',
            'type': 'ir.actions.act_window',
            'target': 'current',
            'domain': "[('id', 'in', %s)]" % copied_payslip.ids,
            'views': [(list_view_ref and list_view_ref.id or False, 'list'),
                      (form_view_ref and form_view_ref.id or False, 'form')],
            'context': {}
        }

    def action_send_email(self):
        self.ensure_one()
        ir_model_data = self.env['ir.model.data']
        try:
            template_id = self.env.ref('bunna_hr_payroll.mail_template_payslip').id
        except ValueError:
            template_id = False
        try:
            compose_form_id = ir_model_data._xmlid_lookup('mail.email_compose_message_wizard_form')[1]
        except ValueError:
            compose_form_id = False
        ctx = {
            'default_model': 'hr.payslip',
            'default_res_ids': self.ids,
            'default_use_template': bool(template_id),
            'default_template_id': template_id,
            'default_composition_mode': 'comment',
        }
        return {
            'name': _('Compose Email'),
            'type': 'ir.actions.act_window',
            'view_mode': 'form',
            'res_model': 'mail.compose.message',
            'views': [(compose_form_id, 'form')],
            'view_id': compose_form_id,
            'target': 'new',
            'context': ctx,
        }

    def check_done(self):
        return True

    def unlink(self):
        if any(self.filtered(lambda payslip: payslip.state not in ('draft', 'cancel'))):
            raise UserError(_('You cannot delete a payslip which is not draft or cancelled!'))
        return super(HrPayslip, self).unlink()

    # MIGRATION: Renamed get_contract to get_versions and targeted hr.version
    @api.model
    def get_versions(self, employee, date_from, date_to):
        """
        @param employee: recordset of employee
        @param date_from: date field
        @param date_to: date field
        @return: returns the ids of all the versions for the given employee that need to be considered for the given dates
        """
        # A version is valid if it overlaps with the payslip period
        # Logic: (StartA <= EndB) and (EndA >= StartB)
        # UPDATED: using contract_date_start and contract_date_end
        clause = [
            ('employee_id', '=', employee.id),
            ('contract_date_start', '<=', date_to),
            '|',
            ('contract_date_end', '=', False),
            ('contract_date_end', '>=', date_from)
        ]
        return self.env['hr.version'].search(clause).ids

    def _get_permanent_employer_info(self, employee, version, date_from, date_to):
        """Return (is_eligible, ratio, perm_start_day) for employer 2% PF.
        Employees on probation or non-permanent employment receive 0 PF until their permanency date,
        and receive a prorated amount (out of 30 days) if they become permanent mid-period.
        (Employer 11% Pension PENSION_BNK is calculated even during probation.)
        """
        emp_type = getattr(employee, 'type_of_employment', False)
        if emp_type and emp_type != 'Permanent':
            return False, 0.0, None

        prob_end = getattr(version, 'probation_end_date', False) or getattr(employee, 'probation_end_date', False)
        if prob_end and date_from and date_to:
            if prob_end > date_to:
                return False, 0.0, None
            if date_from < prob_end <= date_to and prob_end.day > 1:
                days_perm = max(1, int(30 - (prob_end.day - 1)))
                return True, days_perm / 30.0, prob_end.day
        elif getattr(version, 'state', False) == 'probation':
            return False, 0.0, None

        return True, 1.0, 1

    def _detect_employee_movement(self, preloaded_histories=None, preloaded_transfers=None, preloaded_wage_histories=None, preloaded_supp=None):
        """
        Detects if this payslip requires proportional or partition calculation:
        1. New Hire Partition: Joined mid-period -> paid only for days worked out of 30.
        2. Proportional: Promotion, Demotion, Wage revision, or Operating Unit transfer mid-period.
        Returns a dict of segment info, or None if standard full-month calculation.
        """
        self.ensure_one()
        emp = self.employee_id
        if not emp:
            return None

        date_from = self.date_from
        date_to = self.date_to
        if not date_from or not date_to:
            return None

        version = self.version_id
        TOTAL_DAYS = 30.0

        current_wage = (version and version.wage) or (hasattr(emp, '_get_employee_current_wage') and emp._get_employee_current_wage(emp)) or 0.0
        current_grade = (version and getattr(version, 'job_grade', False)) or getattr(emp, 'job_grade', False) or getattr(emp, 'grade_id', False)
        current_job = (version and getattr(version, 'job_id', False)) or getattr(emp, 'job_id', False) or getattr(emp, 'job_position', False)
        current_ou = emp.default_operating_unit_id or (version and getattr(version, 'operating_unit_id', False)) or getattr(emp, 'operating_unit_id', False)

        # ── 1. Check for Mid-Period New Hire (Partition) ──
        hire_date = getattr(emp, 'first_contract_date', False) or getattr(emp, 'service_hire_date', False) or getattr(emp, 'start_date', False) or (version and (getattr(version, 'contract_date_start', False) or getattr(version, 'date_start', False)))
        if not hire_date:
            histories = preloaded_histories.get(emp.id, []) if preloaded_histories is not None else (self.env['hr.job.history'].sudo().search([
                ('employee_id', '=', emp.id)
            ], order='job_history_start_date asc') if 'hr.job.history' in self.env else [])
            recruitment_h = [h for h in histories if getattr(h, 'reason_for_change', False) == 'recruitment']
            if recruitment_h and recruitment_h[0].job_history_start_date:
                hire_date = recruitment_h[0].job_history_start_date

        if hire_date and date_from < hire_date <= date_to:
            start_day = hire_date.day
            if start_day > 1:
                days_worked = max(1, int(TOTAL_DAYS - (start_day - 1)))
                return {
                    'is_partition': True,
                    'is_proportional': False,
                    'type': 'new_hire',
                    'days_worked': days_worked,
                    'ratio_seg1': 0.0,
                    'ratio_seg2': days_worked / TOTAL_DAYS,
                    'days_seg1': 0,
                    'days_seg2': days_worked,
                    'start_day': start_day,
                    'wage_seg1': 0.0,
                    'wage_seg2': current_wage,
                    'grade_seg1': False,
                    'grade_seg2': current_grade,
                    'job_seg1': False,
                    'job_seg2': current_job,
                    'ou_seg1': False,
                    'ou_seg2': current_ou,
                    'ou_from_id': False,
                    'ou_to_id': current_ou.id if current_ou else False,
                    'has_ou_transfer': False,
                    'note': f"New Hire Partition: Joined {hire_date.strftime('%b %d, %Y')} ({days_worked}/30 days worked)",
                }

        # ── 2. Check for Mid-Period Movements (hr.job.history & hr.employee.transfer.history) ──
        histories = preloaded_histories.get(emp.id, []) if preloaded_histories is not None else (self.env['hr.job.history'].sudo().search([
            ('employee_id', '=', emp.id),
            ('job_history_start_date', '>', date_from),
            ('job_history_start_date', '<=', date_to)
        ], order='job_history_start_date asc') if 'hr.job.history' in self.env else [])
        period_hist = [h for h in histories if date_from < (h.job_history_start_date or date_from) <= date_to]

        transfers = preloaded_transfers.get(emp.id, []) if preloaded_transfers is not None else (self.env['hr.employee.transfer.history'].sudo().search([
            ('employee_id', '=', emp.id),
            ('start_date', '>', date_from),
            ('start_date', '<=', date_to)
        ], order='start_date asc') if 'hr.employee.transfer.history' in self.env else [])
        period_trans = [t for t in transfers if date_from < (t.start_date or date_from) <= date_to]

        wage_hists = preloaded_wage_histories.get(emp.id, []) if preloaded_wage_histories is not None else (self.env['hr.wage.history'].sudo().search([
            ('employee_id', '=', emp.id),
            ('start_date', '>', date_from),
            ('start_date', '<=', date_to)
        ], order='start_date asc, id asc') if 'hr.wage.history' in self.env else [])
        period_wage = [
            w for w in wage_hists
            if date_from < (w.start_date or date_from) <= date_to
            and (w.old_wage or 0.0) > 0
            and (w.new_wage or 0.0) > 0
            and w.old_wage != w.new_wage
            and getattr(w, 'source_type', False) != 'recruitment'
        ]

        supp_roles = preloaded_supp.get(emp.id, []) if preloaded_supp is not None else (
            self.env['supplementary.role'].sudo().search([
                ('state', 'in', ('approved', 'revoked')),
                ('delegation_id', '=', False),
                '|',
                ('employee_name', '=', emp.id),
                ('acting_employee', '=', emp.id),
            ], order='start_date desc, id desc') if 'supplementary.role' in self.env else []
        )
        active_supp = False
        for s in supp_roles:
            orig_j = getattr(s, 'current_job_position', False)
            act_j = getattr(s, 'acting_position', False) or getattr(s, 'acting_job_position', False)
            if s.start_date and s.start_date <= date_to and orig_j and act_j and orig_j.id != act_j.id:
                active_supp = s
                break

        # Suppress acting job history logged on acting start_date before 1-month eligibility
        if active_supp and period_hist:
            act_j = getattr(active_supp, 'acting_position', False) or getattr(active_supp, 'acting_job_position', False)
            pay_start_s = getattr(active_supp, 'payment_date_start', False) or (active_supp.start_date + timedelta(days=30))
            if pay_start_s > date_from:
                period_hist = [
                    h for h in period_hist
                    if not (h.to_job_id and act_j and h.to_job_id.id == act_j.id and h.job_history_start_date == active_supp.start_date)
                ]

        if not period_hist and not period_trans and not period_wage:
            if active_supp:
                orig_j = active_supp.current_job_position
                act_j = getattr(active_supp, 'acting_position', False) or getattr(active_supp, 'acting_job_position', False)
                pay_start_s = getattr(active_supp, 'payment_date_start', False) or (active_supp.start_date + timedelta(days=30))
                rev_d = active_supp.revoked_date if active_supp.state == 'revoked' else False

                if rev_d and rev_d <= pay_start_s:
                    if current_job and current_job.id == act_j.id:
                        return {
                            'is_partition': False,
                            'is_proportional': False,
                            'type': 'acting_substantive_only',
                            'substantive_job': orig_j,
                            'days_worked': 30,
                            'note': f"Acting revoked before 1-month eligibility; substantive position {orig_j.name}",
                        }
                    return None

                if pay_start_s > date_to:
                    return {
                        'is_partition': False,
                        'is_proportional': False,
                        'type': 'acting_substantive_only',
                        'substantive_job': orig_j,
                        'days_worked': 30,
                        'note': f"Acting 1st month (< {pay_start_s}); substantive position {orig_j.name}",
                    }

                if date_from < pay_start_s <= date_to and (not rev_d or rev_d > pay_start_s) and pay_start_s.day > 1:
                    d_act = pay_start_s.day
                    ds1 = d_act - 1
                    ds2 = int(TOTAL_DAYS - ds1)
                    return {
                        'is_partition': False,
                        'is_proportional': True,
                        'type': 'acting_prop',
                        'days_worked': 30,
                        'days_seg1': ds1,
                        'days_seg2': ds2,
                        'ratio_seg1': ds1 / TOTAL_DAYS,
                        'ratio_seg2': ds2 / TOTAL_DAYS,
                        'start_day': d_act,
                        'movement_date': pay_start_s,
                        'wage_seg1': current_wage,
                        'wage_seg2': current_wage,
                        'grade_seg1': current_grade,
                        'grade_seg2': current_grade,
                        'job_seg1': orig_j,
                        'job_seg2': act_j,
                        'ou_seg1': current_ou,
                        'ou_seg2': current_ou,
                        'ou_from_id': current_ou.id if current_ou else False,
                        'ou_to_id': current_ou.id if current_ou else False,
                        'has_ou_transfer': False,
                        'wage_changed': False,
                        'grade_changed': False,
                        'job_changed': True,
                        'note': f"Acting 2nd month split on {pay_start_s.strftime('%b %d')}: {orig_j.name} ({ds1}d) -> {act_j.name} ({ds2}d)",
                    }

                if rev_d and date_from < rev_d <= date_to and rev_d > pay_start_s and rev_d.day > 1:
                    d_rev = rev_d.day
                    ds1 = d_rev - 1
                    ds2 = int(TOTAL_DAYS - ds1)
                    return {
                        'is_partition': False,
                        'is_proportional': True,
                        'type': 'acting_prop',
                        'days_worked': 30,
                        'days_seg1': ds1,
                        'days_seg2': ds2,
                        'ratio_seg1': ds1 / TOTAL_DAYS,
                        'ratio_seg2': ds2 / TOTAL_DAYS,
                        'start_day': d_rev,
                        'movement_date': rev_d,
                        'wage_seg1': current_wage,
                        'wage_seg2': current_wage,
                        'grade_seg1': current_grade,
                        'grade_seg2': current_grade,
                        'job_seg1': act_j,
                        'job_seg2': orig_j,
                        'ou_seg1': current_ou,
                        'ou_seg2': current_ou,
                        'ou_from_id': current_ou.id if current_ou else False,
                        'ou_to_id': current_ou.id if current_ou else False,
                        'has_ou_transfer': False,
                        'wage_changed': False,
                        'grade_changed': False,
                        'job_changed': True,
                        'note': f"Acting revoked on {rev_d.strftime('%b %d')}: {act_j.name} ({ds1}d) -> {orig_j.name} ({ds2}d)",
                    }
            return None  # Fast-path 1: Normal employee, full month

        movement_date = None
        old_wage = current_wage
        new_wage = current_wage
        from_grade = current_grade
        to_grade = current_grade
        from_job = current_job
        to_job = current_job
        from_ou = current_ou
        to_ou = current_ou
        reason = 'promotion'

        if period_hist:
            m = period_hist[0]
            movement_date = m.job_history_start_date
            if m.old_wage and m.old_wage > 0:
                old_wage = m.old_wage
            if m.new_wage and m.new_wage > 0:
                new_wage = m.new_wage
            if m.from_grade_id:
                from_grade = m.from_grade_id
            if m.to_grade_id:
                to_grade = m.to_grade_id
            if m.from_job_id:
                from_job = m.from_job_id
            if m.to_job_id:
                to_job = m.to_job_id
            if m.from_operating_unit_id:
                from_ou = m.from_operating_unit_id
            if m.to_operating_unit_id:
                to_ou = m.to_operating_unit_id
            reason = m.reason_for_change or 'promotion'

        if period_trans:
            t = period_trans[0]
            if not movement_date or (t.start_date and t.start_date < movement_date):
                movement_date = t.start_date
            if t.from_operating_unit_id:
                from_ou = t.from_operating_unit_id
            if t.to_operating_unit_id:
                to_ou = t.to_operating_unit_id
            if t.from_grade_id and not period_hist:
                from_grade = t.from_grade_id
            if t.to_grade_id and not period_hist:
                to_grade = t.to_grade_id
            if t.from_job_id and not period_hist:
                from_job = t.from_job_id
            if t.to_job_id and not period_hist:
                to_job = t.to_job_id

        if period_wage and not period_hist:
            w = period_wage[0]
            if not movement_date or (w.start_date and w.start_date < movement_date):
                movement_date = w.start_date
            old_wage = w.old_wage
            new_wage = w.new_wage

        if not movement_date or movement_date.day <= 1:
            return None  # Changed on day 1 -> full month at new role, no split needed

        d = movement_date.day
        days_seg1 = d - 1
        days_seg2 = int(TOTAL_DAYS - days_seg1)

        has_ou_transfer = bool(from_ou and to_ou and from_ou.id != to_ou.id)
        wage_changed = bool(old_wage != new_wage and old_wage > 0 and new_wage > 0)
        grade_changed = bool(from_grade and to_grade and from_grade.id != to_grade.id)
        job_changed = bool(from_job and to_job and from_job.id != to_job.id)

        # Classification
        if not wage_changed and not grade_changed and not job_changed and not has_ou_transfer:
            return None  # Nothing financially relevant changed

        m_type = 'full'
        if wage_changed and not grade_changed and not job_changed and not has_ou_transfer:
            m_type = 'wage_only'

        note_parts = []
        if has_ou_transfer:
            note_parts.append(f"Transferred from {from_ou.name} ({days_seg1}d) to {to_ou.name} ({days_seg2}d)")
        if wage_changed:
            note_parts.append(f"Wage {old_wage:,.2f} ({days_seg1}d) -> {new_wage:,.2f} ({days_seg2}d)")
        if grade_changed:
            # employee.grade has grade_name/grade_code, not .name
            fg_label = getattr(from_grade, 'grade_name', None) or getattr(from_grade, 'grade_code', None) or str(from_grade.id)
            tg_label = getattr(to_grade, 'grade_name', None) or getattr(to_grade, 'grade_code', None) or str(to_grade.id)
            note_parts.append(f"Grade {fg_label} -> {tg_label}")
        note_str = " | ".join(note_parts) if note_parts else f"Proportional split on {movement_date.strftime('%b %d')}"

        return {
            'is_partition': False,
            'is_proportional': True,
            'type': m_type,
            'days_worked': 30,
            'days_seg1': days_seg1,
            'days_seg2': days_seg2,
            'ratio_seg1': days_seg1 / TOTAL_DAYS,
            'ratio_seg2': days_seg2 / TOTAL_DAYS,
            'start_day': d,
            'movement_date': movement_date,
            'wage_seg1': old_wage,
            'wage_seg2': new_wage,
            'grade_seg1': from_grade,
            'grade_seg2': to_grade,
            'job_seg1': from_job,
            'job_seg2': to_job,
            'ou_seg1': from_ou,
            'ou_seg2': to_ou,
            'ou_from_id': from_ou.id if from_ou else False,
            'ou_to_id': to_ou.id if to_ou else False,
            'has_ou_transfer': has_ou_transfer,
            'wage_changed': wage_changed,
            'grade_changed': grade_changed,
            'job_changed': job_changed,
            'note': note_str,
        }

    def compute_sheet(self):
        if not self:
            return True

        # 1. Bulk delete existing lines if regenerating
        existing_lines = self.mapped('line_ids')
        if existing_lines:
            existing_lines.unlink()

        # 2. Bulk pre-fetch active adjustment lines strictly matching the batch periods
        emp_ids = self.mapped('employee_id').ids
        batch_periods = self.mapped('period_id')
        if 'hr.payroll.adjustment' in self.env:
            self.env['hr.payroll.adjustment'].sudo()._sync_external_db_adjustments(batch_periods.ids)
        adj_domain = [
            ('employee_id', 'in', emp_ids),
            ('active', '=', True),
            ('adjustment_id.active', '=', True)
        ]
        if batch_periods:
            adj_domain.extend([
                '|', '|', '|',
                ('payroll_period_id', 'in', batch_periods.ids),
                ('period_id', 'in', batch_periods.ids),
                ('adjustment_id.payroll_period_id', 'in', batch_periods.ids),
                ('adjustment_id.period_id', 'in', batch_periods.ids),
            ])
        all_emp_lines = self.env['hr.payroll.adjustment.line'].sudo().search(adj_domain) if 'hr.payroll.adjustment.line' in self.env else self.env['hr.payroll.adjustment.line']
        adj_by_emp = defaultdict(lambda: self.env['hr.payroll.adjustment.line'])
        for l in all_emp_lines:
            adj_by_emp[l.employee_id.id] |= l

        # 3. Bulk pre-fetch job history and transfer history for movement detection
        hist_by_emp = defaultdict(list)
        if 'hr.job.history' in self.env:
            p_hist = self.env['hr.job.history'].sudo().search([
                ('employee_id', 'in', emp_ids),
            ], order='job_history_start_date asc')
            for h in p_hist:
                hist_by_emp[h.employee_id.id].append(h)

        trans_by_emp = defaultdict(list)
        if 'hr.employee.transfer.history' in self.env:
            p_trans = self.env['hr.employee.transfer.history'].sudo().search([
                ('employee_id', 'in', emp_ids),
            ], order='start_date asc')
            for t in p_trans:
                trans_by_emp[t.employee_id.id].append(t)

        wage_hist_by_emp = defaultdict(list)
        if 'hr.wage.history' in self.env:
            p_wage = self.env['hr.wage.history'].sudo().search([
                ('employee_id', 'in', emp_ids),
            ], order='start_date asc, id asc')
            for w in p_wage:
                wage_hist_by_emp[w.employee_id.id].append(w)

        supp_by_emp = defaultdict(list)
        if 'supplementary.role' in self.env:
            p_supp = self.env['supplementary.role'].sudo().search([
                ('state', 'in', ('approved', 'revoked')),
                ('delegation_id', '=', False),
                '|',
                ('employee_name', 'in', emp_ids),
                ('acting_employee', 'in', emp_ids),
            ], order='start_date desc, id desc')
            for s in p_supp:
                emp_rec = s.employee_name or s.acting_employee
                if emp_rec:
                    supp_by_emp[emp_rec.id].append(s)

        # 4. Rule cache for the batch
        rules_cache = {}

        allowance_field_map = {
            'HOUSING': 'housing_allowance',
            'HOUSERENT': 'housing_allowance',
            'SPECIAL_CAR': 'special_car_allowance',
            'FUEL': 'fuel_allowance',
            'RA': 'representation_allowance',
            'TRANSPORT': 'transportation_allowance',
            'HARDSHIP': 'hardship_allowance',
            'CIA': 'cash_indemnity',
            'CIA-ALL': 'cash_indemnity',
            'MOBILE': 'mobile_allowance',
            'ACTING': 'acting_allowance',
            'DISTURB': 'disturbance_allowance',
            'WRAPPING': 'wrapping_allowance',
            'NO_ACCIDENT': 'no_accident_allowance',
        }
        deduction_field_map = {
            'OD': 'od_deduction',
            'ASBEZA': 'asbeza_deduction',
            'OTHER': 'other_deductions',
            'LU': 'labour_union_contribution',
            'CIAB': 'cash_indemnity_bank',
            'COD': 'court_deductions',
            'PENALTY': 'penalty_amount',
        }

        for payslip in self:
            number = payslip.number or self.env['ir.sequence'].next_by_code('salary.slip')

            # MIGRATION: Use version_id instead of contract_id
            version_ids = payslip.version_id.ids or \
                          self.get_versions(payslip.employee_id, payslip.date_from, payslip.date_to)

            if not version_ids:
                raise ValidationError(
                    _("No running version/contract found for the employee: %s or no version in the given period" % payslip.employee_id.name))

            emp_lines = adj_by_emp.get(payslip.employee_id.id, self.env['hr.payroll.adjustment.line'])

            def _adj_period_ids(l):
                adj = l.adjustment_id
                return {
                    p.id for p in (
                        getattr(adj, 'payroll_period_id', False),
                        getattr(adj, 'period_id', False),
                        getattr(l, 'payroll_period_id', False),
                        getattr(l, 'period_id', False),
                    ) if p
                }

            # Strict period matching: only keep adjustments that belong to this payslip's period
            if payslip.period_id:
                emp_lines = emp_lines.filtered(lambda l: payslip.period_id.id in _adj_period_ids(l))
            else:
                emp_lines = self.env['hr.payroll.adjustment.line']

            def _norm_code(val):
                return (val or '').strip().upper()

            def _line_effective_code(line):
                c = _norm_code(line.code)
                if c:
                    return c
                adj = line.adjustment_id
                if adj:
                    c = _norm_code(adj.code)
                    if c:
                        return c
                    if adj.salary_rule_id:
                        return _norm_code(adj.salary_rule_id.code)
                return ''

            def _name_has_token(adj, token):
                if not adj or not adj.name:
                    return False
                cleaned = ''.join(ch if ch.isalnum() else ' ' for ch in adj.name.upper())
                return token in cleaned.split()

            # Helper to identify OD lines
            def _is_od_line(line):
                if _line_effective_code(line) == 'OD':
                    return True
                return _name_has_token(line.adjustment_id, 'OD')

            # Helper to identify Cash Indemnity lines
            def _is_ci_line(line):
                if _line_effective_code(line) in ('CIAB', 'CIA', 'CIA-ALL', 'CASH_INDEMNITY'):
                    return True
                if line.adjustment_id:
                    name_upper = (line.adjustment_id.name or '').upper()
                    if 'CASH INDEMNITY' in name_upper or 'CIAB' in name_upper:
                        return True
                if line.ciamount and line.ciamount > 0:
                    return True
                return False

            # Helper to identify ASBEZA lines
            def _is_asbeza_line(line):
                if _line_effective_code(line) == 'ASBEZA':
                    return True
                return _name_has_token(line.adjustment_id, 'ASBEZA')

            slip_adj_by_emp = dict(adj_by_emp)
            slip_adj_by_emp[payslip.employee_id.id] = emp_lines

            od_amt = sum(l.amount for l in emp_lines if _is_od_line(l))
            asbeza_amt = sum(l.amount for l in emp_lines if _is_asbeza_line(l))
            other_amt = sum(
                l.amount for l in emp_lines
                if not _is_od_line(l) and not _is_asbeza_line(l) and not _is_ci_line(l)
                and (_line_effective_code(l) in ('', 'OTHER'))
            )
            lu_amt = sum(l.amount for l in emp_lines if _line_effective_code(l) == 'LU')
            ciab_amt = sum(l.amount for l in emp_lines if _line_effective_code(l) == 'CIAB' or (_line_effective_code(l) in ('CIA', 'CIA-ALL', 'CASH_INDEMNITY') and l.amount > 0))
            cia_all_amt = sum(l.ciamount for l in emp_lines if (_line_effective_code(l) in ('CIA', 'CIA-ALL', 'CASH_INDEMNITY') or (l.ciamount and l.ciamount > 0)) and l.ciamount)
            cod_amt = sum(l.amount for l in emp_lines if _line_effective_code(l) == 'COD')

            versions = self.env['hr.version'].browse(version_ids)
            version_vals = {
                'od_deduction': od_amt,
                'asbeza_deduction': asbeza_amt,
                'other_deductions': other_amt,
                'labour_union_contribution': lu_amt,
                'cash_indemnity_bank': ciab_amt,
                'cash_indemnity': cia_all_amt,
                'court_deductions': cod_amt,
            }

            # Compute payslip lines passing pre-fetched adjustments, rule cache, and movements
            lines_data = self.with_context(
                adj_by_emp=slip_adj_by_emp,
                _rules_cache=rules_cache,
                _histories_by_emp=hist_by_emp,
                _transfers_by_emp=trans_by_emp,
                _wage_histories_by_emp=wage_hist_by_emp,
                _supp_by_emp=supp_by_emp,
            )._get_payslip_lines(version_ids, payslip.id)
            lines = [(0, 0, line) for line in lines_data]

            seg_info = payslip._detect_employee_movement(
                preloaded_histories=hist_by_emp,
                preloaded_transfers=trans_by_emp,
                preloaded_wage_histories=wage_hist_by_emp,
                preloaded_supp=supp_by_emp,
            )
            p_type = 'partial' if (seg_info and seg_info.get('is_partition')) else ('proportional' if (seg_info and seg_info.get('is_proportional')) else 'full')
            payslip_write_vals = {
                'line_ids': lines,
                'number': number,
                'payment_type': p_type,
                'is_proportional': seg_info.get('is_proportional', False) if seg_info else False,
                'is_partition': seg_info.get('is_partition', False) if seg_info else False,
                'proportional_days': seg_info.get('days_worked', 30) if seg_info else 30,
                'proportional_note': seg_info.get('note', '') if seg_info else '',
                'has_ou_transfer': seg_info.get('has_ou_transfer', False) if seg_info else False,
                'transfer_from_ou_id': seg_info.get('ou_from_id', False) if seg_info else False,
                'transfer_to_ou_id': seg_info.get('ou_to_id', False) if seg_info else False,
                'transfer_days_from': seg_info.get('days_seg1', 0) if seg_info else 0,
                'transfer_days_to': seg_info.get('days_seg2', 0) if seg_info else 0,
                'old_wage': seg_info.get('wage_seg1', 0.0) if seg_info else 0.0,
                'new_wage': seg_info.get('wage_seg2', 0.0) if seg_info else 0.0,
            }
            if payslip.period_id and payslip.period_id.payment_date:
                if payslip.payment_date != payslip.period_id.payment_date:
                    payslip_write_vals['payment_date'] = payslip.period_id.payment_date
                if payslip.payslip_run_id and payslip.payslip_run_id.payment_date != payslip.period_id.payment_date:
                    payslip.payslip_run_id.sudo().write({'payment_date': payslip.period_id.payment_date})
            payslip.write(payslip_write_vals)

            # Synchronize computed allowances and deductions back to employee's version/contract (single write only if changed)
            if not self.env.context.get('skip_version_sync') and versions:
                lines_by_code = {l['code']: l.get('amount', 0.0) for l in lines_data}
                for code, fname in allowance_field_map.items():
                    if hasattr(versions[0], fname) and code in lines_by_code:
                        version_vals[fname] = lines_by_code[code]

                for code, fname in deduction_field_map.items():
                    if hasattr(versions[0], fname) and code in lines_by_code:
                        version_vals[fname] = lines_by_code[code]

                changed_vals = {}
                v0 = versions[0]
                for k, v in version_vals.items():
                    if hasattr(v0, k) and getattr(v0, k, None) != v:
                        changed_vals[k] = v

                if changed_vals:
                    versions.sudo().write(changed_vals)

        return True

    @api.model
    def get_worked_day_lines(self, versions, date_from, date_to):
        """
        @param versions: Browse record of hr.version
        @return: returns a list of dict containing the input that should be applied
        """
        res = []
        # MIGRATION: Check if resource_calendar is on version or employee.
        # Falling back to employee's calendar if version doesn't have specific one.
        for version in versions:
            # Assumes hr.version might have a structure or calendar, otherwise uses Employee's
            calendar = version.employee_id.resource_calendar_id
            if not calendar:
                continue

            day_from_date = fields.Date.from_string(date_from)
            day_to_date = fields.Date.from_string(date_to)
            start_contract = version.contract_date_start or getattr(version, 'date_start', False)
            end_contract = version.contract_date_end or getattr(version, 'date_end', False)
            if start_contract and start_contract > day_from_date:
                day_from_date = start_contract
            if end_contract and end_contract < day_to_date:
                day_to_date = end_contract

            day_from = datetime.combine(day_from_date, time.min)
            day_to = datetime.combine(day_to_date, time.max)

            # compute leave days
            leaves = {}
            tz = timezone(calendar.tz)
            day_leave_intervals = version.employee_id.list_leaves(day_from, day_to, calendar=calendar)
            for day, hours, leave in day_leave_intervals:
                holiday = leave.holiday_id
                current_leave_struct = leaves.setdefault(holiday.holiday_status_id, {
                    'name': holiday.holiday_status_id.name or _('Global Leaves'),
                    'sequence': 5,
                    'code': holiday.holiday_status_id.code or 'GLOBAL',
                    'number_of_days': 0.0,
                    'number_of_hours': 0.0,
                    'version_id': version.id,  # MIGRATION: updated field
                })
                current_leave_struct['number_of_hours'] -= hours
                work_hours = calendar.get_work_hours_count(
                    tz.localize(datetime.combine(day, time.min)),
                    tz.localize(datetime.combine(day, time.max)),
                    compute_leaves=False,
                )
                if work_hours:
                    current_leave_struct['number_of_days'] -= hours / work_hours

            # compute worked days
            work_data = version.employee_id._get_work_days_data(
                day_from,
                day_to,
                calendar=calendar,
                compute_leaves=False,
            )
            attendances = {
                'name': _("Normal Working Days paid at 100%"),
                'sequence': 1,
                'code': 'WORK100',
                'number_of_days': work_data['days'],
                'number_of_hours': work_data['hours'],
                'version_id': version.id,  # MIGRATION: updated field
            }

            res.append(attendances)
            res.extend(leaves.values())
        return res

    @api.model
    def get_inputs(self, versions, date_from, date_to):
        res = []

        # MIGRATION: Assuming hr.version has a structure_id field like hr.contract did
        # If structure is on Employee, this needs adjustment
        structure_ids = versions.mapped('struct_id').ids
        if not structure_ids:
            # Fallback if structure is defined on Employee
            structure_ids = versions.mapped('employee_id.struct_id').ids

        rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
        sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x: x[1])]
        inputs = self.env['hr.salary.rule'].browse(sorted_rule_ids).mapped('input_ids')

        for version in versions:
            for input in inputs:
                input_data = {
                    'name': input.name,
                    'code': input.code,
                    'version_id': version.id,  # MIGRATION: updated field
                }
                res += [input_data]
            # Automatically load active manual payroll adjustments for the employee
            if 'hr.payroll.adjustment.line' in self.env and version.employee_id:
                adj_by_emp = self.env.context.get('adj_by_emp')
                if adj_by_emp is not None:
                    manual_lines = adj_by_emp.get(version.employee_id.id, [])
                else:
                    slip = self.env['hr.payslip'].browse(self.env.context.get('active_id')) if self.env.context.get('active_model') == 'hr.payslip' else False
                    p_id = slip.period_id if slip else False
                    if p_id:
                        manual_lines = self.env['hr.payroll.adjustment.line'].search([
                            ('employee_id', '=', version.employee_id.id),
                            ('active', '=', True),
                            ('adjustment_id.active', '=', True),
                            '|', '|', '|',
                            ('payroll_period_id', '=', p_id.id),
                            ('period_id', '=', p_id.id),
                            ('adjustment_id.payroll_period_id', '=', p_id.id),
                            ('adjustment_id.period_id', '=', p_id.id),
                        ])
                    else:
                        manual_lines = []
                for d in manual_lines:
                    adj_name = d.adjustment_id.name or 'Payroll Adjustment'
                    if d.comments:
                        adj_name = f"{adj_name} ({d.comments})"
                    res += [{
                        'name': adj_name,
                        'code': d.code or 'OTHER',
                        'amount': d.amount,
                        'version_id': version.id,
                    }]
        return res

    @api.model
    def _get_payslip_lines(self, version_ids, payslip_id):
        # MIGRATION: changed arg name from contract_ids to version_ids

        def _sum_salary_rule_category(localdict, category, amount):
            if category.parent_id:
                localdict = _sum_salary_rule_category(localdict, category.parent_id, amount)
            localdict['categories'].dict[category.code] = category.code in localdict['categories'].dict and \
                                                          localdict['categories'].dict[category.code] + amount or amount
            return localdict

        class DummyObject(float):
            def __new__(cls, *args, **kwargs):
                return super(DummyObject, cls).__new__(cls, 0.0)

            @property
            def amount(self):
                return 0.0

            @property
            def number_of_days(self):
                return 0.0

            @property
            def number_of_hours(self):
                return 0.0

            @property
            def total(self):
                return 0.0

            def __getattr__(self, name):
                return 0.0

            def __bool__(self):
                return False

        class BrowsableObject(object):
            def __init__(self, employee_id, dict, env):
                self.employee_id = employee_id
                self.dict = dict or {}
                self.env = env

            def __contains__(self, item):
                return item in self.dict

            def __getitem__(self, item):
                return self.dict.get(item, DummyObject())

            def __iter__(self):
                return iter(self.dict)

            def __getattr__(self, attr):
                if attr in self.dict:
                    return self.dict[attr]
                return DummyObject()

        class InputLine(BrowsableObject):
            """a class that will be used into the python code, mainly for usability purposes"""

            def sum(self, code, from_date, to_date=None):
                if to_date is None:
                    to_date = fields.Date.today()
                self.env.cr.execute("""
                    SELECT sum(amount) as sum
                    FROM hr_payslip as hp, hr_payslip_input as pi
                    WHERE hp.employee_id = %s AND hp.state = 'done'
                    AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
                                    (self.employee_id, from_date, to_date, code))
                return self.env.cr.fetchone()[0] or 0.0

        class WorkedDays(BrowsableObject):
            """a class that will be used into the python code, mainly for usability purposes"""

            def _sum(self, code, from_date, to_date=None):
                if to_date is None:
                    to_date = fields.Date.today()
                self.env.cr.execute("""
                    SELECT sum(number_of_days) as number_of_days, sum(number_of_hours) as number_of_hours
                    FROM hr_payslip as hp, hr_payslip_worked_days as pi
                    WHERE hp.employee_id = %s AND hp.state = 'done'
                    AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
                                    (self.employee_id, from_date, to_date, code))
                return self.env.cr.fetchone()

            def sum(self, code, from_date, to_date=None):
                res = self._sum(code, from_date, to_date)
                return res and res[0] or 0.0

            def sum_hours(self, code, from_date, to_date=None):
                res = self._sum(code, from_date, to_date)
                return res and res[1] or 0.0

        class Payslips(BrowsableObject):
            """a class that will be used into the python code, mainly for usability purposes"""

            def sum(self, code, from_date, to_date=None):
                if to_date is None:
                    to_date = fields.Date.today()
                self.env.cr.execute("""SELECT sum(case when hp.credit_note = False then (COALESCE(pl.amount, 0.0)) else (-COALESCE(pl.amount, 0.0)) end)
                            FROM hr_payslip as hp, hr_payslip_line as pl
                            WHERE hp.employee_id = %s AND hp.state = 'done'
                            AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pl.slip_id AND pl.code = %s""",
                                    (self.employee_id, from_date, to_date, code))
                res = self.env.cr.fetchone()
                return res and res[0] or 0.0

        result_dict = {}
        rules_dict = {}
        worked_days_dict = {}
        inputs_dict = {}
        blacklist = []
        payslip = self.env['hr.payslip'].browse(payslip_id)
        for worked_days_line in payslip.worked_days_line_ids:
            worked_days_dict[worked_days_line.code] = worked_days_line
        for input_line in payslip.input_line_ids:
            inputs_dict[input_line.code] = input_line

        categories = BrowsableObject(payslip.employee_id.id, {}, self.env)
        inputs = InputLine(payslip.employee_id.id, inputs_dict, self.env)
        worked_days = WorkedDays(payslip.employee_id.id, worked_days_dict, self.env)
        payslips = Payslips(payslip.employee_id.id, payslip, self.env)
        rules = BrowsableObject(payslip.employee_id.id, rules_dict, self.env)

        baselocaldict = {
            'categories': categories,
            'rules': rules,
            'payslip': payslips,
            'worked_days': worked_days,
            'inputs': inputs,
            'adj_lines': False,
            'getattr': getattr,
            'hasattr': hasattr,
            'len': len,
            'min': min,
            'max': max,
            'round': round,
            'sum': sum,
            'str': str,
            'int': int,
            'float': float,
        }

        # MIGRATION: browse hr.version instead of hr.contract
        versions = self.env['hr.version'].browse(version_ids)

        if len(versions) == 1 and payslip.struct_id:
            structure_ids = list(set(payslip.struct_id._get_parent_structure().ids))
        else:
            # Assuming hr.version has get_all_structures or structure_id
            # If structure is on Employee, logic changes slightly
            structure_ids = versions.mapped('struct_id').ids or versions.mapped('employee_id.struct_id').ids

        rules_cache = self.env.context.get('_rules_cache')
        struct_key = tuple(sorted(structure_ids))
        if rules_cache is not None and struct_key in rules_cache:
            sorted_rules = rules_cache[struct_key]
        else:
            rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
            sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x: x[1])]
            sorted_rules = self.env['hr.salary.rule'].browse(sorted_rule_ids)
            if rules_cache is not None:
                rules_cache[struct_key] = sorted_rules

        adj_by_emp = self.env.context.get('adj_by_emp')

        for version in versions:
            employee = version.employee_id
            empty_adj = self.env['hr.payroll.adjustment.line'] if 'hr.payroll.adjustment.line' in self.env else False
            emp_adj = adj_by_emp.get(employee.id, empty_adj) if adj_by_emp is not None else False

            seg_info = payslip._detect_employee_movement(
                preloaded_histories=self.env.context.get('_histories_by_emp'),
                preloaded_transfers=self.env.context.get('_transfers_by_emp'),
                preloaded_wage_histories=self.env.context.get('_wage_histories_by_emp'),
                preloaded_supp=self.env.context.get('_supp_by_emp'),
            ) if hasattr(payslip, '_detect_employee_movement') else None

            employee_for_rules = employee
            # Fast-path 2: Wage change only (no grade/job change, no OU transfer)
            if seg_info and seg_info.get('type') == 'wage_only':
                prop_wage = round(seg_info['wage_seg1'] * seg_info['ratio_seg1'] + seg_info['wage_seg2'] * seg_info['ratio_seg2'], 2)
                version_for_rules = SegmentVersionProxy(version, wage=prop_wage)
            elif seg_info and seg_info.get('type') == 'acting_substantive_only':
                sub_job = seg_info.get('substantive_job')
                version_for_rules = SegmentVersionProxy(version, job=sub_job)
                employee_for_rules = SegmentEmployeeProxy(employee, job=sub_job)
            elif seg_info and seg_info.get('is_partition'):
                part_wage = round(seg_info['wage_seg2'] * seg_info['ratio_seg2'], 2)
                version_for_rules = SegmentVersionProxy(version, wage=part_wage)
            else:
                version_for_rules = version

            # Precompute employer permanency eligibility & ratio for PENSION_BNK (11%) and PF (2%)
            perm_eligible, perm_ratio, perm_start_day = payslip._get_permanent_employer_info(
                employee, version, payslip.date_from, payslip.date_to
            ) if hasattr(payslip, '_get_permanent_employer_info') else (True, 1.0, 1)

            localdict = dict(baselocaldict, employee=employee_for_rules, contract=version_for_rules, adj_lines=emp_adj)

            for rule in sorted_rules:
                key = rule.code + '-' + str(version.id)
                localdict['result'] = None
                localdict['result_qty'] = 1.0
                localdict['result_rate'] = 100
                localdict['rule'] = rule
                # check if the rule can be applied
                if rule._satisfy_condition(localdict) and rule.id not in blacklist:
                    amount_seg1 = 0.0
                    amount_seg2 = 0.0
                    ou_from_id = False
                    ou_to_id = seg_info.get('ou_to_id', False) if seg_info else False

                    # ─────────────────────────────────────────────────────────
                    # Case 1: Fast-Path 2 (Wage change only)
                    # ─────────────────────────────────────────────────────────
                    if seg_info and seg_info.get('type') == 'wage_only':
                        if rule.code == 'PF':
                            if not perm_eligible:
                                amount, qty, rate = 0.0, 1.0, 100.0
                            else:
                                v_open = SegmentVersionProxy(version_for_rules, state='open')
                                ld_open = dict(localdict, contract=v_open)
                                a_b, q_b, r_b = rule._compute_rule(ld_open)
                                amount = round(a_b * q_b * (r_b / 100.0) * perm_ratio, 2)
                                qty, rate = 1.0, 100.0
                            amount_seg2 = amount
                        else:
                            amount, qty, rate = rule._compute_rule(localdict)
                            if rule.code == 'BASIC':
                                amount_seg1 = round(seg_info['wage_seg1'] * seg_info['ratio_seg1'], 2)
                                amount_seg2 = round(seg_info['wage_seg2'] * seg_info['ratio_seg2'], 2)
                                amount = amount_seg1 + amount_seg2
                            else:
                                amount_seg2 = amount

                    # ─────────────────────────────────────────────────────────
                    # Case 2: New Hire Partition
                    # ─────────────────────────────────────────────────────────
                    elif seg_info and seg_info.get('is_partition'):
                        if rule.code == 'PF':
                            if not perm_eligible:
                                amount, qty, rate = 0.0, 1.0, 100.0
                            else:
                                v_open = SegmentVersionProxy(version_for_rules, state='open')
                                ld_open = dict(localdict, contract=v_open)
                                a_b, q_b, r_b = rule._compute_rule(ld_open)
                                amount = round(a_b * q_b * (r_b / 100.0) * perm_ratio, 2)
                                qty, rate = 1.0, 100.0
                        else:
                            amount, qty, rate = rule._compute_rule(localdict)
                            if rule.code not in ('HARDSHIP', 'DISTURB') and ((rule.category_id and rule.category_id.code == 'ALW') or rule.code in ('HOUSERENT', 'HOUSING', 'SPECIAL_CAR', 'FUEL', 'RA', 'TRANSPORT', 'MOBILE', 'ACTING', 'WRAPPING', 'NO_ACCIDENT')):
                                amount = round(amount * seg_info['ratio_seg2'], 2)
                        amount_seg1 = 0.0
                        amount_seg2 = amount

                    # ─────────────────────────────────────────────────────────
                    # Case 3: Proportional (Movement: Promotion, Demotion, or Transfer)
                    # ─────────────────────────────────────────────────────────
                    elif seg_info and seg_info.get('is_proportional'):
                        r_seg1 = seg_info['ratio_seg1']
                        r_seg2 = seg_info['ratio_seg2']
                        ou_from_id = seg_info.get('ou_from_id', False)

                        if rule.code == 'BASIC':
                            amt_1 = round(seg_info['wage_seg1'] * r_seg1, 2)
                            amt_2 = round(seg_info['wage_seg2'] * r_seg2, 2)
                            amount = amt_1 + amt_2
                            amount_seg1 = amt_1
                            amount_seg2 = amt_2
                            qty = 1.0
                            rate = 100.0

                        elif rule.code == 'HARDSHIP':
                            ou1 = seg_info['ou_seg1']
                            ou2 = seg_info['ou_seg2']
                            rate1 = (getattr(ou1, 'hardship_allowance', 0.0) or 0.0) / 100.0 if ou1 else 0.0
                            rate2 = (getattr(ou2, 'hardship_allowance', 0.0) or 0.0) / 100.0 if ou2 else 0.0
                            basic1 = seg_info['wage_seg1'] * r_seg1
                            basic2 = seg_info['wage_seg2'] * r_seg2
                            amt_1 = round(basic1 * rate1, 2)
                            amt_2 = round(basic2 * rate2, 2)
                            amount = amt_1 + amt_2
                            amount_seg1 = amt_1 if seg_info.get('has_ou_transfer') else 0.0
                            amount_seg2 = amt_2 if seg_info.get('has_ou_transfer') else amount
                            qty = 1.0
                            rate = 100.0

                        elif rule.code == 'TOTEXE':
                            ou1 = seg_info['ou_seg1']
                            ou2 = seg_info['ou_seg2']
                            raw_ex1 = float(getattr(ou1, 'tax_exempt', 0.0) or 0.0) if ou1 else 0.0
                            raw_ex2 = float(getattr(ou2, 'tax_exempt', 0.0) or 0.0) if ou2 else 0.0
                            ex_rate1 = raw_ex1 if raw_ex1 <= 1.0 else (raw_ex1 / 100.0)
                            ex_rate2 = raw_ex2 if raw_ex2 <= 1.0 else (raw_ex2 / 100.0)
                            basic1 = seg_info['wage_seg1'] * r_seg1
                            basic2 = seg_info['wage_seg2'] * r_seg2
                            hardship_exempt1 = round(basic1 * ex_rate1, 2)
                            hardship_exempt2 = round(basic2 * ex_rate2, 2)

                            special_car = localdict.get('SPECIAL_CAR', 0.0) or getattr(version, 'special_car_allowance', 0) or 0
                            fuel_exempted_1 = getattr(version, 'fuel_exempted_1', 0) or 0
                            fuel_val = localdict.get('FUEL', 0.0)
                            fuel_ex = min(fuel_val, 600.0) if (special_car == 0 and fuel_exempted_1 != 1) else 0.0
                            trans_val = localdict.get('TRANSPORT', 0.0)
                            trans_ex = min(trans_val, 2200.0) if special_car == 0 else 0.0
                            other_ex = float(getattr(version, 'total_tax_exemption', 0.0) or 0.0)

                            fuel_ex1 = round(fuel_ex * r_seg1, 2)
                            fuel_ex2 = round(fuel_ex - fuel_ex1, 2)
                            trans_ex1 = round(trans_ex * r_seg1, 2)
                            trans_ex2 = round(trans_ex - trans_ex1, 2)
                            other_ex1 = round(other_ex * r_seg1, 2)
                            other_ex2 = round(other_ex - other_ex1, 2)
                            amt_1 = hardship_exempt1 + fuel_ex1 + trans_ex1 + other_ex1
                            amt_2 = hardship_exempt2 + fuel_ex2 + trans_ex2 + other_ex2
                            amount = round(amt_1 + amt_2, 2)
                            amount_seg1 = amt_1 if seg_info.get('has_ou_transfer') else 0.0
                            amount_seg2 = amt_2 if seg_info.get('has_ou_transfer') else amount
                            qty = 1.0
                            rate = 100.0

                        elif rule.code == 'ACTING' and emp_adj and emp_adj.filtered(
                            lambda l: (l.code or '').strip().upper() == 'ACTING'
                            or (l.adjustment_id and (l.adjustment_id.code or '').strip().upper() == 'ACTING')
                        ):
                            amount, qty, rate = rule._compute_rule(localdict)
                            amount_seg1 = 0.0
                            amount_seg2 = amount

                        elif rule.code != 'DISTURB' and ((rule.category_id and rule.category_id.code == 'ALW') or rule.code in ('HOUSERENT', 'HOUSING', 'SPECIAL_CAR', 'FUEL', 'RA', 'TRANSPORT', 'MOBILE', 'ACTING', 'WRAPPING', 'NO_ACCIDENT')):
                            if not seg_info.get('grade_changed') and not seg_info.get('job_changed'):
                                a_full, qty, rate = rule._compute_rule(localdict)
                                amt_1 = round(a_full * r_seg1, 2)
                                amt_2 = round(a_full * r_seg2, 2)
                                amount = amt_1 + amt_2
                                amount_seg1 = amt_1
                                amount_seg2 = amt_2
                            else:
                                v_p1 = SegmentVersionProxy(version, wage=seg_info['wage_seg1'], grade=seg_info['grade_seg1'], job=seg_info['job_seg1'], ou=seg_info['ou_seg1'])
                                e_p1 = SegmentEmployeeProxy(employee, grade=seg_info['grade_seg1'], job=seg_info['job_seg1'], ou=seg_info['ou_seg1'])
                                ld1 = dict(localdict, employee=e_p1, contract=v_p1, adj_lines=emp_adj, rule=rule, result=None, result_qty=1.0, result_rate=100)
                                ld1['BASIC'] = seg_info['wage_seg1'] * r_seg1
                                ld1['categories'].dict['BASIC'] = seg_info['wage_seg1'] * r_seg1
                                a1, q1, r1 = rule._compute_rule(ld1)
                                amt_1 = round(a1 * q1 * (r1 / 100.0) * r_seg1, 2)

                                v_p2 = SegmentVersionProxy(version, wage=seg_info['wage_seg2'], grade=seg_info['grade_seg2'], job=seg_info['job_seg2'], ou=seg_info['ou_seg2'])
                                e_p2 = SegmentEmployeeProxy(employee, grade=seg_info['grade_seg2'], job=seg_info['job_seg2'], ou=seg_info['ou_seg2'])
                                ld2 = dict(localdict, employee=e_p2, contract=v_p2, adj_lines=emp_adj, rule=rule, result=None, result_qty=1.0, result_rate=100)
                                ld2['BASIC'] = seg_info['wage_seg2'] * r_seg2
                                ld2['categories'].dict['BASIC'] = seg_info['wage_seg2'] * r_seg2
                                a2, q2, r2 = rule._compute_rule(ld2)
                                amt_2 = round(a2 * q2 * (r2 / 100.0) * r_seg2, 2)

                                amount = amt_1 + amt_2
                                amount_seg1 = amt_1
                                amount_seg2 = amt_2
                                qty = 1.0
                                rate = 100.0
                                # Restore BASIC category to combined amount for subsequent rules
                                basic_combined = round(seg_info['wage_seg1'] * r_seg1 + seg_info['wage_seg2'] * r_seg2, 2)
                                localdict['categories'].dict['BASIC'] = basic_combined
                                localdict['BASIC'] = basic_combined
                        elif rule.code == 'PF':
                            if not perm_eligible:
                                amount, qty, rate = 0.0, 1.0, 100.0
                                amount_seg1, amount_seg2 = 0.0, 0.0
                            else:
                                d_seg1 = seg_info.get('days_seg1', 0)
                                p_start = perm_start_day or 1
                                perm_days_1 = max(0, d_seg1 - p_start + 1)
                                perm_days_2 = max(0, 30 - max(d_seg1 + 1, p_start) + 1)
                                pr_1 = perm_days_1 / 30.0
                                pr_2 = perm_days_2 / 30.0

                                v_p1 = SegmentVersionProxy(version, wage=seg_info['wage_seg1'], grade=seg_info['grade_seg1'], job=seg_info['job_seg1'], ou=seg_info['ou_seg1'], state='open')
                                e_p1 = SegmentEmployeeProxy(employee, grade=seg_info['grade_seg1'], job=seg_info['job_seg1'], ou=seg_info['ou_seg1'])
                                ld1 = dict(localdict, employee=e_p1, contract=v_p1, adj_lines=emp_adj, rule=rule, result=None, result_qty=1.0, result_rate=100)
                                a1, q1, r1 = rule._compute_rule(ld1)
                                amt_1 = round(a1 * q1 * (r1 / 100.0) * pr_1, 2)

                                v_p2 = SegmentVersionProxy(version, wage=seg_info['wage_seg2'], grade=seg_info['grade_seg2'], job=seg_info['job_seg2'], ou=seg_info['ou_seg2'], state='open')
                                e_p2 = SegmentEmployeeProxy(employee, grade=seg_info['grade_seg2'], job=seg_info['job_seg2'], ou=seg_info['ou_seg2'])
                                ld2 = dict(localdict, employee=e_p2, contract=v_p2, adj_lines=emp_adj, rule=rule, result=None, result_qty=1.0, result_rate=100)
                                a2, q2, r2 = rule._compute_rule(ld2)
                                amt_2 = round(a2 * q2 * (r2 / 100.0) * pr_2, 2)

                                amount = amt_1 + amt_2
                                qty, rate = 1.0, 100.0
                                if seg_info.get('has_ou_transfer'):
                                    amount_seg1 = amt_1
                                    amount_seg2 = amt_2
                                else:
                                    amount_seg1 = 0.0
                                    amount_seg2 = amount
                        elif rule.code in ('PENSION', 'PENSION_EMP', 'PENSION_BNK'):
                            v_p1 = SegmentVersionProxy(version, wage=seg_info['wage_seg1'], grade=seg_info['grade_seg1'], job=seg_info['job_seg1'], ou=seg_info['ou_seg1'])
                            e_p1 = SegmentEmployeeProxy(employee, grade=seg_info['grade_seg1'], job=seg_info['job_seg1'], ou=seg_info['ou_seg1'])
                            ld1 = dict(localdict, employee=e_p1, contract=v_p1, adj_lines=emp_adj, rule=rule, result=None, result_qty=1.0, result_rate=100)
                            a1, q1, r1 = rule._compute_rule(ld1)
                            amt_1 = round(a1 * q1 * (r1 / 100.0) * r_seg1, 2)

                            v_p2 = SegmentVersionProxy(version, wage=seg_info['wage_seg2'], grade=seg_info['grade_seg2'], job=seg_info['job_seg2'], ou=seg_info['ou_seg2'])
                            e_p2 = SegmentEmployeeProxy(employee, grade=seg_info['grade_seg2'], job=seg_info['job_seg2'], ou=seg_info['ou_seg2'])
                            ld2 = dict(localdict, employee=e_p2, contract=v_p2, adj_lines=emp_adj, rule=rule, result=None, result_qty=1.0, result_rate=100)
                            a2, q2, r2 = rule._compute_rule(ld2)
                            amt_2 = round(a2 * q2 * (r2 / 100.0) * r_seg2, 2)

                            amount = amt_1 + amt_2
                            qty = 1.0
                            rate = 100.0
                            if seg_info.get('has_ou_transfer'):
                                amount_seg1 = amt_1
                                amount_seg2 = amt_2
                            else:
                                amount_seg1 = 0.0
                                amount_seg2 = amount
                        else:
                            amount, qty, rate = rule._compute_rule(localdict)
                            if seg_info.get('has_ou_transfer') and rule.code == 'IT':
                                # Split Income Tax based on Gross Salary Contribution Ratio
                                earning_lines = [
                                    ld for ld in result_dict.values()
                                    if (rules_dict.get(ld['code']) and rules_dict[ld['code']].category_id.code in ('BASIC', 'ALW')) or
                                       ld['code'] in ('BASIC', 'HOUSERENT', 'HOUSING', 'SPECIAL_CAR', 'FUEL', 'RA', 'TRANSPORT', 'HARDSHIP', 'MOBILE', 'ACTING', 'DISTURB', 'WRAPPING', 'NO_ACCIDENT', 'OT', 'OVERTIME', 'CIA', 'CIA-ALL')
                                ]
                                g1 = sum(ld.get('amount_seg1', 0.0) for ld in earning_lines)
                                g2 = sum(ld.get('amount_seg2', 0.0) for ld in earning_lines)
                                g_tot = g1 + g2
                                if g_tot > 0 and g1 > 0:
                                    amount_seg1 = round(amount * (g1 / g_tot), 2)
                                    amount_seg2 = round(amount - amount_seg1, 2)
                                else:
                                    amount_seg1 = round(amount * r_seg1, 2)
                                    amount_seg2 = round(amount - amount_seg1, 2)
                            else:
                                amount_seg1 = 0.0
                                amount_seg2 = amount
                    else:
                        if rule.code == 'PF':
                            if not perm_eligible:
                                amount, qty, rate = 0.0, 1.0, 100.0
                            elif perm_ratio < 1.0:
                                v_open = SegmentVersionProxy(version, state='open')
                                ld_open = dict(localdict, contract=v_open)
                                a_b, q_b, r_b = rule._compute_rule(ld_open)
                                amount = round(a_b * q_b * (r_b / 100.0) * perm_ratio, 2)
                                qty, rate = 1.0, 100.0
                            else:
                                amount, qty, rate = rule._compute_rule(localdict)
                        else:
                            amount, qty, rate = rule._compute_rule(localdict)
                        amount_seg1 = 0.0
                        amount_seg2 = amount

                    previous_amount = rule.code in localdict and localdict[rule.code] or 0.0
                    company = version.employee_id.company_id
                    tot_rule = company.currency_id.round(amount * qty * rate / 100.0)
                    localdict[rule.code] = tot_rule
                    rules_dict[rule.code] = rule

                    localdict = _sum_salary_rule_category(localdict, rule.category_id, tot_rule - previous_amount)

                    emp_obj = version.employee_id
                    ou_obj = emp_obj.default_operating_unit_id or getattr(version, 'operating_unit_id', False)
                    is_ifb_val = bool(ou_obj and getattr(ou_obj, 'is_ifb', False))
                    rule_acc_deb = rule.get_rule_account_debit(is_ifb=is_ifb_val)
                    rule_acc_cred = rule.get_rule_account_credit(is_ifb=is_ifb_val)

                    result_dict[key] = {
                        'salary_rule_id': rule.id,
                        'version_id': version.id,  # MIGRATION
                        'name': rule.name,
                        'code': rule.code,
                        'category_id': rule.category_id.id,
                        'sequence': rule.sequence,
                        'appears_on_payslip': rule.appears_on_payslip,
                        'condition_select': rule.condition_select,
                        'condition_python': rule.condition_python,
                        'condition_range': rule.condition_range,
                        'condition_range_min': rule.condition_range_min,
                        'condition_range_max': rule.condition_range_max,
                        'amount_select': rule.amount_select,
                        'amount_fix': rule.amount_fix,
                        'amount_python_compute': rule.amount_python_compute,
                        'amount_percentage': rule.amount_percentage,
                        'amount_percentage_base': rule.amount_percentage_base,
                        'register_id': rule.register_id.id,
                        'amount': amount,
                        'amount_seg1': amount_seg1,
                        'amount_seg2': amount_seg2,
                        'ou_from_id': ou_from_id,
                        'ou_to_id': ou_to_id,
                        'employee_id': version.employee_id.id,
                        'quantity': qty,
                        'rate': rate,
                        'account_debit': rule_acc_deb.id if rule_acc_deb else False,
                        'account_credit': rule_acc_cred.id if rule_acc_cred else False,
                        'account_debit_ifb': rule.account_debit_ifb.id if rule.account_debit_ifb else False,
                        'account_credit_ifb': rule.account_credit_ifb.id if rule.account_credit_ifb else False,
                        'analytic_account_id': rule.analytic_account_id.id,
                        'account_tax_id': rule.account_tax_id.id,
                    }
                else:
                    # blacklist this rule and its children
                    blacklist += [id for id, seq in rule._recursive_search_of_rules()]

        return list(result_dict.values())

    def onchange_employee_id(self, date_from, date_to, employee_id=False, contract_id=False):
        # defaults
        res = {
            'value': {
                'line_ids': [],
                # delete old input lines
                'input_line_ids': [(2, x,) for x in self.input_line_ids.ids],
                # delete old worked days lines
                'worked_days_line_ids': [(2, x,) for x in self.worked_days_line_ids.ids],
                # 'details_by_salary_head':[], TODO put me back
                'name': '',
                'version_id': False,
                'struct_id': False,
            }
        }
        if (not employee_id) or (not date_from) or (not date_to):
            return res
        ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
        employee = self.env['hr.employee'].browse(employee_id)
        locale = self.env.context.get('lang') or 'en_US'
        res['value'].update({
            'name': _('Salary Slip of %s for %s') % (employee.name, tools.ustr(
                babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale))),
            'company_id': employee.company_id.id,
        })

        if not self.env.context.get('contract'):
            # fill with the first contract of the employee
            contract_ids = self.get_versions(employee, date_from, date_to)
        else:
            if contract_id:
                # set the list of contract for which the input have to be filled
                contract_ids = [contract_id]
            else:
                # if we don't give the contract, then the input to fill should be for all current contracts of the employee
                contract_ids = self.get_versions(employee, date_from, date_to)

        if not contract_ids:
            return res
        contract = self.env['hr.version'].browse(contract_ids[0])
        res['value'].update({
            'version_id': contract.id
        })
        struct = contract.struct_id
        if not struct:
            return res
        res['value'].update({
            'struct_id': struct.id,
        })
        # computation of the salary input
        contracts = self.env['hr.version'].browse(contract_ids)
        worked_days_line_ids = self.get_worked_day_lines(contracts, date_from, date_to)
        input_line_ids = self.get_inputs(contracts, date_from, date_to)
        res['value'].update({
            'worked_days_line_ids': worked_days_line_ids,
            'input_line_ids': input_line_ids,
        })
        return res

    # MIGRATION: Updated Onchange
    @api.onchange('employee_id', 'date_from', 'date_to')
    def onchange_employee(self):
        self.ensure_one()
        if (not self.employee_id) or (not self.date_from) or (not self.date_to):
            return
        employee = self.employee_id
        date_from = self.date_from
        date_to = self.date_to
        version_ids = []

        ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
        locale = self.env.context.get('lang') or 'en_US'
        self.name = _('Salary Slip of %s for %s') % (employee.name, tools.ustr(
            babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale)))
        self.company_id = employee.company_id

        if not self.env.context.get('version') or not self.version_id:
            version_ids = self.get_versions(employee, date_from, date_to)
            if not version_ids:
                return
            self.version_id = self.env['hr.version'].browse(version_ids[0])

        # Attempt to get structure from version, fallback to employee
        if hasattr(self.version_id, 'struct_id') and self.version_id.struct_id:
            self.struct_id = self.version_id.struct_id
        elif employee.struct_id:
            self.struct_id = employee.struct_id

        # computation of the salary input
        versions = self.env['hr.version'].browse(version_ids)
        if versions:
            worked_days_line_ids = self.get_worked_day_lines(versions, date_from, date_to)
            worked_days_lines = self.worked_days_line_ids.browse([])
            for r in worked_days_line_ids:
                worked_days_lines += worked_days_lines.new(r)
            self.worked_days_line_ids = worked_days_lines

            input_line_ids = self.get_inputs(versions, date_from, date_to)
            input_lines = self.input_line_ids.browse([])
            for r in input_line_ids:
                input_lines += input_lines.new(r)
            self.input_line_ids = input_lines
            return

    @api.onchange('version_id')
    def onchange_version(self):
        if not self.version_id:
            self.struct_id = False
        self.with_context(version=True).onchange_employee()
        return

    def get_salary_line_total(self, code):
        self.ensure_one()
        line = self.line_ids.filtered(lambda line: line.code == code)
        if line:
            return line[0].total
        else:
            return 0.0


class HrPayslipLine(models.Model):
    _name = 'hr.payslip.line'
    _inherit = 'hr.salary.rule'
    _description = 'Payslip Line'
    _order = 'version_id, sequence'  # MIGRATION

    slip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
    salary_rule_id = fields.Many2one('hr.salary.rule', string='Rule', required=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    # MIGRATION: Contract to Version
    version_id = fields.Many2one('hr.version', string='Version/Contract', required=True, index=True)
    rate = fields.Float(string='Rate (%)', default=100.0, digits=(16, 2))
    amount = fields.Float(digits=(16, 2))
    quantity = fields.Float(default=1.0, digits=(16, 2))
    total = fields.Float(compute='_compute_total', string='Total', store=True, digits=(16, 2))

    # Segment and multi-operating-unit transfer tracking
    amount_seg1 = fields.Float(string='Segment 1 Amount', digits=(16, 2), default=0.0)
    amount_seg2 = fields.Float(string='Segment 2 Amount', digits=(16, 2), default=0.0)
    ou_from_id = fields.Many2one('operating.unit', string='Segment 1 Work Unit')
    ou_to_id = fields.Many2one('operating.unit', string='Segment 2 Work Unit')

    @api.depends('quantity', 'amount', 'rate')
    def _compute_total(self):
        for line in self:
            line.total = round(float(line.quantity or 0.0) * float(line.amount or 0.0) * float(line.rate or 0.0) / 100.0, 2)

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if 'employee_id' not in values or 'version_id' not in values:
                payslip = self.env['hr.payslip'].browse(values.get('slip_id'))
                values['employee_id'] = values.get('employee_id') or payslip.employee_id.id
                values['version_id'] = values.get('version_id') or payslip.version_id and payslip.version_id.id
                if not values['version_id']:
                    # Relaxed error for testing, but ideally this should be enforced
                    pass
        return super(HrPayslipLine, self).create(vals_list)


class HrPayslipWorkedDays(models.Model):
    _name = 'hr.payslip.worked_days'
    _description = 'Payslip Worked Days'
    _order = 'payslip_id, sequence'

    name = fields.Char(string='Description', required=True)
    payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(required=True, index=True, default=10)
    code = fields.Char(required=True, help="The code that can be used in the salary rules")
    number_of_days = fields.Float(string='Number of Days')
    number_of_hours = fields.Float(string='Number of Hours')
    # MIGRATION: Contract to Version
    version_id = fields.Many2one('hr.version', string='Version/Contract', required=True,
                                 help="The version for which applied this input")


class HrPayslipInput(models.Model):
    _name = 'hr.payslip.input'
    _description = 'Payslip Input'
    _order = 'payslip_id, sequence'

    name = fields.Char(string='Description', required=True)
    payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(required=True, index=True, default=10)
    code = fields.Char(required=True, help="The code that can be used in the salary rules")
    amount = fields.Float(help="Amount used in computation")
    # MIGRATION: Contract to Version
    version_id = fields.Many2one('hr.version', string='Version/Contract', required=True,
                                 help="The version for which applied this input")


class HrPayslipRun(models.Model):
    _name = 'hr.payslip.run'
    _description = 'Payslip Batches'

    name = fields.Char(required=True)
    slip_ids = fields.One2many('hr.payslip', 'payslip_run_id', string='Payslips')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('done', 'Done'),
        ('close', 'Close'),
    ], string='Status', index=True, readonly=True, copy=False, default='draft')
    date_start = fields.Date(
        string='Date From', required=True,
        default=lambda self: fields.Date.to_string(date.today().replace(day=1))
    )
    date_end = fields.Date(
        string='Date To', required=True,
        default=lambda self: fields.Date.to_string((datetime.now() + relativedelta(months=+1, day=1, days=-1)).date())
    )
    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Period',
        domain="[('state', '=', 'open')]",
        help='Select an open payroll period to automatically set start date, end date, and payment date.'
    )
    payment_date = fields.Date(
        string='Date of Payment',
        copy=False,
        help='Date when salary payment is processed or disbursed'
    )

    # Proportional, Partition & Transfer Tracking
    payment_type = fields.Selection([
        ('full', 'Full Payment'),
        ('proportional', 'Proportional Payment'),
        ('partial', 'Partial Payment'),
    ], string='Payment Type', compute='_compute_payment_type', store=True, readonly=True, index=True,
       help='Indicates whether salary calculation is Full (worked full month), Proportional (worked full month with mid-period promotion/transfer), or Partial (new hire/exit worked less than 30 days).')
    is_proportional = fields.Boolean(
        string='Proportional Calculation',
        default=False,
        help='True if salary was calculated proportionally due to a mid-period promotion, wage change, or transfer.'
    )
    is_partition = fields.Boolean(
        string='New Hire Partition',
        default=False,
        help='True if employee joined mid-period and was paid only for days worked.'
    )

    @api.depends('is_proportional', 'is_partition')
    def _compute_payment_type(self):
        for rec in self:
            if rec.is_partition:
                rec.payment_type = 'partial'
            elif rec.is_proportional:
                rec.payment_type = 'proportional'
            else:
                rec.payment_type = 'full'
    proportional_days = fields.Integer(
        string='Days Worked in Period',
        default=30,
        help='Actual days worked considered out of a fixed 30-day month basis.'
    )
    proportional_note = fields.Char(
        string='Movement / Partition Detail',
        help='Detailed description of the mid-period movement or partition.'
    )
    has_ou_transfer = fields.Boolean(
        string='Operating Unit Transfer',
        default=False,
        help='True if the employee transferred to a different work unit/branch during this payroll period.'
    )
    transfer_from_ou_id = fields.Many2one(
        'operating.unit',
        string='Transferred From Work Unit'
    )
    transfer_to_ou_id = fields.Many2one(
        'operating.unit',
        string='Transferred To Work Unit'
    )
    transfer_days_from = fields.Integer(
        string='Days in Previous Work Unit',
        default=0
    )
    transfer_days_to = fields.Integer(
        string='Days in Current Work Unit',
        default=0
    )
    old_wage = fields.Float(
        string='Old Wage',
        digits=(16, 2),
        readonly=True,
        help='Previous monthly wage before mid-period promotion/wage change (or 0.0 for new hire partial payment).'
    )
    new_wage = fields.Float(
        string='New Wage',
        digits=(16, 2),
        readonly=True,
        help='New/current monthly wage used in proportional or partial salary calculation.'
    )
    credit_note = fields.Boolean(string='Credit Note',
                                 help="If its checked, indicates that all payslips generated from here are refund payslips.")

    @api.onchange('period_id')
    def _onchange_period_id(self):
        if self.period_id:
            self.date_start = self.period_id.date_from
            self.date_end = self.period_id.date_to
            self.payment_date = self.period_id.payment_date
            if not self.name:
                self.name = self.period_id.name

    @api.model_create_multi
    def create(self, vals_list):
        period_ids = {v['period_id'] for v in vals_list if v.get('period_id')}
        period_map = {
            p.id: p for p in self.env['hr.payroll.period'].sudo().browse(list(period_ids))
        } if period_ids else {}
        for vals in vals_list:
            pid = vals.get('period_id')
            if pid and pid in period_map and period_map[pid].payment_date:
                vals['payment_date'] = period_map[pid].payment_date
        return super().create(vals_list)

    def action_compute_sheet(self):
        """Computes payslip sheets for all draft payslips in this batch with high-performance settings."""
        for run in self:
            draft_slips = run.slip_ids.filtered(lambda s: s.state == 'draft')
            if draft_slips:
                draft_slips.with_context(
                    tracking_disable=True,
                    mail_create_nolog=True,
                    mail_create_nosubscribe=True,
                    no_audit=True,
                    skip_version_sync=True,
                ).compute_sheet()
        return True

    def draft_payslip_run(self):
        for run in self:
            run.slip_ids.action_payslip_draft()
        return self.write({'state': 'draft'})

    def action_payslip_run(self):
        return self.draft_payslip_run()

    def close_payslip_run(self):
        return self.write({'state': 'close'})

    def done_payslip_run(self):
        for run in self:
            run.slip_ids.action_payslip_done()
        return self.write({'state': 'done'})

    def unlink(self):
        if any(self.filtered(lambda payslip_run: payslip_run.state not in ('draft'))):
            raise UserError(_('You cannot delete a payslip batch which is not draft!'))
        return super(HrPayslipRun, self).unlink()


# import babel
# from datetime import date, datetime, time
# from dateutil.relativedelta import relativedelta
# from pytz import timezone
# from odoo import api, fields, models, tools, _
# from odoo.exceptions import UserError, ValidationError
#
#
# class HrPayslip(models.Model):
#     _name = 'hr.payslip'
#     _description = 'Pay Slip'
#     _inherit = ['mail.thread', 'mail.activity.mixin']
#     _order = 'id desc'
#
#     struct_id = fields.Many2one('hr.payroll.structure', string='Structure',
#                                 help='Defines the rules that have to be applied to this payslip, accordingly '
#                                      'to the version/contract chosen.')
#     name = fields.Char(string='Payslip Name')
#     number = fields.Char(string='Reference', copy=False)
#     employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
#     date_from = fields.Date(string='Date From', required=True,
#                             default=lambda self: fields.Date.to_string(date.today().replace(day=1)))
#     date_to = fields.Date(string='Date To', required=True,
#                           default=lambda self: fields.Date.to_string(
#                               (datetime.now() + relativedelta(months=+1, day=1, days=-1)).date()))
#
#     state = fields.Selection([
#         ('draft', 'Draft'),
#         ('verify', 'Waiting'),
#         ('done', 'Done'),
#         ('cancel', 'Rejected'),
#     ], string='Status', index=True, readonly=True, copy=False, default='draft',
#         help="""* When the payslip is created the status is \'Draft\'
#                 \n* If the payslip is under verification, the status is \'Waiting\'.
#                 \n* If the payslip is confirmed then status is set to \'Done\'.
#                 \n* When user cancel payslip the status is \'Rejected\'.""")
#
#     line_ids = fields.One2many('hr.payslip.line', 'slip_id', string='Payslip Lines')
#     company_id = fields.Many2one(
#         'res.company', string='Company', copy=False,
#         default=lambda self: self.env.company
#     )
#     worked_days_line_ids = fields.One2many(
#         'hr.payslip.worked_days', 'payslip_id',
#         string='Payslip Worked Days', copy=True
#     )
#     input_line_ids = fields.One2many(
#         'hr.payslip.input', 'payslip_id',
#         string='Payslip Inputs', copy=True
#     )
#     paid = fields.Boolean(string='Made Payment Order ? ', copy=False)
#     note = fields.Text(string='Internal Note')
#
#     # MIGRATION: Replaced contract_id with version_id
#     version_id = fields.Many2one('hr.version', string='Employment Version/Contract')
#
#     details_by_salary_rule_category = fields.One2many('hr.payslip.line',
#                                                       compute='_compute_details_by_salary_rule_category',
#                                                       string='Details by Salary Rule Category')
#     credit_note = fields.Boolean(string='Credit Note',
#                                  help="Indicates this payslip has a refund of another")
#     payslip_run_id = fields.Many2one('hr.payslip.run', string='Payslip Batches', copy=False)
#     payslip_count = fields.Integer(compute='_compute_payslip_count', string="Payslip Computation Details")
#
#     def _compute_details_by_salary_rule_category(self):
#         for payslip in self:
#             payslip.details_by_salary_rule_category = payslip.mapped('line_ids').filtered(lambda line: line.category_id)
#
#     def _compute_payslip_count(self):
#         for payslip in self:
#             payslip.payslip_count = len(payslip.line_ids)
#
#     @api.constrains('date_from', 'date_to')
#     def _check_dates(self):
#         if any(self.filtered(lambda payslip: payslip.date_from > payslip.date_to)):
#             raise ValidationError(_("Payslip 'Date From' must be earlier 'Date To'."))
#
#     def action_payslip_draft(self):
#         return self.write({'state': 'draft'})
#
#     def action_payslip_done(self):
#         self.compute_sheet()
#         return self.write({'state': 'done'})
#
#     def action_payslip_cancel(self):
#         return self.write({'state': 'cancel'})
#
#     def refund_sheet(self):
#         for payslip in self:
#             copied_payslip = payslip.copy({'credit_note': True, 'name': _('Refund: ') + payslip.name})
#             copied_payslip.compute_sheet()
#             copied_payslip.action_payslip_done()
#         form_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_form', False)
#         list_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_tree', False)
#         return {
#             'name': (_("Refund Payslip")),
#             'view_mode': 'list, form',
#             'view_id': False,
#             'view_type': 'form',
#             'res_model': 'hr.payslip',
#             'type': 'ir.actions.act_window',
#             'target': 'current',
#             'domain': "[('id', 'in', %s)]" % copied_payslip.ids,
#             'views': [(list_view_ref and list_view_ref.id or False, 'list'),
#                       (form_view_ref and form_view_ref.id or False, 'form')],
#             'context': {}
#         }
#
#     def action_send_email(self):
#         self.ensure_one()
#         ir_model_data = self.env['ir.model.data']
#         try:
#             template_id = self.env.ref('bunna_hr_payroll.mail_template_payslip').id
#         except ValueError:
#             template_id = False
#         try:
#             compose_form_id = ir_model_data._xmlid_lookup('mail.email_compose_message_wizard_form')[1]
#         except ValueError:
#             compose_form_id = False
#         ctx = {
#             'default_model': 'hr.payslip',
#             'default_res_ids': self.ids,
#             'default_use_template': bool(template_id),
#             'default_template_id': template_id,
#             'default_composition_mode': 'comment',
#         }
#         return {
#             'name': _('Compose Email'),
#             'type': 'ir.actions.act_window',
#             'view_mode': 'form',
#             'res_model': 'mail.compose.message',
#             'views': [(compose_form_id, 'form')],
#             'view_id': compose_form_id,
#             'target': 'new',
#             'context': ctx,
#         }
#
#     def check_done(self):
#         return True
#
#     def unlink(self):
#         if any(self.filtered(lambda payslip: payslip.state not in ('draft', 'cancel'))):
#             raise UserError(_('You cannot delete a payslip which is not draft or cancelled!'))
#         return super(HrPayslip, self).unlink()
#
#     # MIGRATION: Renamed get_contract to get_versions and targeted hr.version
#     @api.model
#     def get_versions(self, employee, date_from, date_to):
#         """
#         @param employee: recordset of employee
#         @param date_from: date field
#         @param date_to: date field
#         @return: returns the ids of all the versions for the given employee that need to be considered for the given dates
#         """
#         # A version is valid if it overlaps with the payslip period
#         # Logic: (StartA <= EndB) and (EndA >= StartB)
#         # Assuming hr.version has date_start and date_end fields
#         clause = [
#             ('employee_id', '=', employee.id),
#             ('date_start', '<=', date_to),
#             '|',
#             ('date_end', '=', False),
#             ('date_end', '>=', date_from)
#         ]
#         return self.env['hr.version'].search(clause).ids
#
#     def compute_sheet(self):
#         for payslip in self:
#             number = payslip.number or self.env['ir.sequence'].next_by_code('salary.slip')
#             # delete old payslip lines
#             payslip.line_ids.unlink()
#
#             # MIGRATION: Use version_id instead of contract_id
#             version_ids = payslip.version_id.ids or \
#                           self.get_versions(payslip.employee_id, payslip.date_from, payslip.date_to)
#
#             if not version_ids:
#                 raise ValidationError(
#                     _("No running version/contract found for the employee: %s or no version in the given period" % payslip.employee_id.name))
#
#             # MIGRATION: Pass version_ids
#             lines = [(0, 0, line) for line in self._get_payslip_lines(version_ids, payslip.id)]
#             payslip.write({'line_ids': lines, 'number': number})
#         return True
#
#     @api.model
#     def get_worked_day_lines(self, versions, date_from, date_to):
#         """
#         @param versions: Browse record of hr.version
#         @return: returns a list of dict containing the input that should be applied
#         """
#         res = []
#         # MIGRATION: Check if resource_calendar is on version or employee.
#         # Falling back to employee's calendar if version doesn't have specific one.
#         for version in versions:
#             # Assumes hr.version might have a structure or calendar, otherwise uses Employee's
#             calendar = version.employee_id.resource_calendar_id
#             if not calendar:
#                 continue
#
#             day_from = datetime.combine(fields.Date.from_string(date_from), time.min)
#             day_to = datetime.combine(fields.Date.from_string(date_to), time.max)
#
#             # compute leave days
#             leaves = {}
#             tz = timezone(calendar.tz)
#             day_leave_intervals = version.employee_id.list_leaves(day_from, day_to, calendar=calendar)
#             for day, hours, leave in day_leave_intervals:
#                 holiday = leave.holiday_id
#                 current_leave_struct = leaves.setdefault(holiday.holiday_status_id, {
#                     'name': holiday.holiday_status_id.name or _('Global Leaves'),
#                     'sequence': 5,
#                     'code': holiday.holiday_status_id.code or 'GLOBAL',
#                     'number_of_days': 0.0,
#                     'number_of_hours': 0.0,
#                     'version_id': version.id,  # MIGRATION: updated field
#                 })
#                 current_leave_struct['number_of_hours'] -= hours
#                 work_hours = calendar.get_work_hours_count(
#                     tz.localize(datetime.combine(day, time.min)),
#                     tz.localize(datetime.combine(day, time.max)),
#                     compute_leaves=False,
#                 )
#                 if work_hours:
#                     current_leave_struct['number_of_days'] -= hours / work_hours
#
#             # compute worked days
#             work_data = version.employee_id._get_work_days_data(
#                 day_from,
#                 day_to,
#                 calendar=calendar,
#                 compute_leaves=False,
#             )
#             attendances = {
#                 'name': _("Normal Working Days paid at 100%"),
#                 'sequence': 1,
#                 'code': 'WORK100',
#                 'number_of_days': work_data['days'],
#                 'number_of_hours': work_data['hours'],
#                 'version_id': version.id,  # MIGRATION: updated field
#             }
#
#             res.append(attendances)
#             res.extend(leaves.values())
#         return res
#
#     @api.model
#     def get_inputs(self, versions, date_from, date_to):
#         res = []
#
#         # MIGRATION: Assuming hr.version has a structure_id field like hr.contract did
#         # If structure is on Employee, this needs adjustment
#         structure_ids = versions.mapped('struct_id').ids
#         if not structure_ids:
#             # Fallback if structure is defined on Employee
#             structure_ids = versions.mapped('employee_id.struct_id').ids
#
#         rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
#         sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x: x[1])]
#         inputs = self.env['hr.salary.rule'].browse(sorted_rule_ids).mapped('input_ids')
#
#         for version in versions:
#             for input in inputs:
#                 input_data = {
#                     'name': input.name,
#                     'code': input.code,
#                     'version_id': version.id,  # MIGRATION: updated field
#                 }
#                 res += [input_data]
#         return res
#
#     @api.model
#     def _get_payslip_lines(self, version_ids, payslip_id):
#         # MIGRATION: changed arg name from contract_ids to version_ids
#
#         def _sum_salary_rule_category(localdict, category, amount):
#             if category.parent_id:
#                 localdict = _sum_salary_rule_category(localdict, category.parent_id, amount)
#             localdict['categories'].dict[category.code] = category.code in localdict['categories'].dict and \
#                                                           localdict['categories'].dict[category.code] + amount or amount
#             return localdict
#
#         class BrowsableObject(object):
#             def __init__(self, employee_id, dict, env):
#                 self.employee_id = employee_id
#                 self.dict = dict
#                 self.env = env
#
#             def __getattr__(self, attr):
#                 return attr in self.dict and self.dict.__getitem__(attr) or 0.0
#
#         class InputLine(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#
#             def sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""
#                     SELECT sum(amount) as sum
#                     FROM hr_payslip as hp, hr_payslip_input as pi
#                     WHERE hp.employee_id = %s AND hp.state = 'done'
#                     AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
#                                     (self.employee_id, from_date, to_date, code))
#                 return self.env.cr.fetchone()[0] or 0.0
#
#         class WorkedDays(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#
#             def _sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""
#                     SELECT sum(number_of_days) as number_of_days, sum(number_of_hours) as number_of_hours
#                     FROM hr_payslip as hp, hr_payslip_worked_days as pi
#                     WHERE hp.employee_id = %s AND hp.state = 'done'
#                     AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
#                                     (self.employee_id, from_date, to_date, code))
#                 return self.env.cr.fetchone()
#
#             def sum(self, code, from_date, to_date=None):
#                 res = self._sum(code, from_date, to_date)
#                 return res and res[0] or 0.0
#
#             def sum_hours(self, code, from_date, to_date=None):
#                 res = self._sum(code, from_date, to_date)
#                 return res and res[1] or 0.0
#
#         class Payslips(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#
#             def sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""SELECT sum(case when hp.credit_note = False then (COALESCE(pl.amount, 0.0)) else (-COALESCE(pl.amount, 0.0)) end)
#                             FROM hr_payslip as hp, hr_payslip_line as pl
#                             WHERE hp.employee_id = %s AND hp.state = 'done'
#                             AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pl.slip_id AND pl.code = %s""",
#                                     (self.employee_id, from_date, to_date, code))
#                 res = self.env.cr.fetchone()
#                 return res and res[0] or 0.0
#
#         result_dict = {}
#         rules_dict = {}
#         worked_days_dict = {}
#         inputs_dict = {}
#         blacklist = []
#         payslip = self.env['hr.payslip'].browse(payslip_id)
#         for worked_days_line in payslip.worked_days_line_ids:
#             worked_days_dict[worked_days_line.code] = worked_days_line
#         for input_line in payslip.input_line_ids:
#             inputs_dict[input_line.code] = input_line
#
#         categories = BrowsableObject(payslip.employee_id.id, {}, self.env)
#         inputs = InputLine(payslip.employee_id.id, inputs_dict, self.env)
#         worked_days = WorkedDays(payslip.employee_id.id, worked_days_dict, self.env)
#         payslips = Payslips(payslip.employee_id.id, payslip, self.env)
#         rules = BrowsableObject(payslip.employee_id.id, rules_dict, self.env)
#
#         baselocaldict = {'categories': categories, 'rules': rules, 'payslip': payslips, 'worked_days': worked_days,
#                          'inputs': inputs}
#
#         # MIGRATION: browse hr.version instead of hr.contract
#         versions = self.env['hr.version'].browse(version_ids)
#
#         if len(versions) == 1 and payslip.struct_id:
#             structure_ids = list(set(payslip.struct_id._get_parent_structure().ids))
#         else:
#             # Assuming hr.version has get_all_structures or structure_id
#             # If structure is on Employee, logic changes slightly
#             structure_ids = versions.mapped('struct_id').ids or versions.mapped('employee_id.struct_id').ids
#
#         rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
#         sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x: x[1])]
#         sorted_rules = self.env['hr.salary.rule'].browse(sorted_rule_ids)
#
#         for version in versions:
#             employee = version.employee_id
#
#             # MIGRATION: CRITICAL CHANGE
#             # We pass 'contract': version to the dict.
#             # This allows existing Salary Rules that use "contract.wage" to work if hr.version has a wage field.
#             localdict = dict(baselocaldict, employee=employee, contract=version)
#
#             for rule in sorted_rules:
#                 key = rule.code + '-' + str(version.id)
#                 localdict['result'] = None
#                 localdict['result_qty'] = 1.0
#                 localdict['result_rate'] = 100
#                 # check if the rule can be applied
#                 if rule._satisfy_condition(localdict) and rule.id not in blacklist:
#                     # compute the amount of the rule
#                     amount, qty, rate = rule._compute_rule(localdict)
#                     # check if there is already a rule computed with that code
#                     previous_amount = rule.code in localdict and localdict[rule.code] or 0.0
#
#                     # set/overwrite the amount computed for this rule in the localdict
#                     # MIGRATION: Use company from employee or version
#                     company = version.employee_id.company_id
#                     tot_rule = company.currency_id.round(amount * qty * rate / 100.0)
#                     localdict[rule.code] = tot_rule
#                     rules_dict[rule.code] = rule
#
#                     # sum the amount for its salary category
#                     localdict = _sum_salary_rule_category(localdict, rule.category_id, tot_rule - previous_amount)
#
#                     result_dict[key] = {
#                         'salary_rule_id': rule.id,
#                         'version_id': version.id,  # MIGRATION
#                         'name': rule.name,
#                         'code': rule.code,
#                         'category_id': rule.category_id.id,
#                         'sequence': rule.sequence,
#                         'appears_on_payslip': rule.appears_on_payslip,
#                         'condition_select': rule.condition_select,
#                         'condition_python': rule.condition_python,
#                         'condition_range': rule.condition_range,
#                         'condition_range_min': rule.condition_range_min,
#                         'condition_range_max': rule.condition_range_max,
#                         'amount_select': rule.amount_select,
#                         'amount_fix': rule.amount_fix,
#                         'amount_python_compute': rule.amount_python_compute,
#                         'amount_percentage': rule.amount_percentage,
#                         'amount_percentage_base': rule.amount_percentage_base,
#                         'register_id': rule.register_id.id,
#                         'amount': amount,
#                         'employee_id': version.employee_id.id,
#                         'quantity': qty,
#                         'rate': rate,
#                     }
#                 else:
#                     # blacklist this rule and its children
#                     blacklist += [id for id, seq in rule._recursive_search_of_rules()]
#
#         return list(result_dict.values())
#
#
#     def onchange_employee_id(self, date_from, date_to, employee_id=False, contract_id=False):
#         #defaults
#         res = {
#             'value': {
#                 'line_ids': [],
#                 #delete old input lines
#                 'input_line_ids': [(2, x,) for x in self.input_line_ids.ids],
#                 #delete old worked days lines
#                 'worked_days_line_ids': [(2, x,) for x in self.worked_days_line_ids.ids],
#                 #'details_by_salary_head':[], TODO put me back
#                 'name': '',
#                 'version_id': False,
#                 'struct_id': False,
#             }
#         }
#         if (not employee_id) or (not date_from) or (not date_to):
#             return res
#         ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
#         employee = self.env['hr.employee'].browse(employee_id)
#         locale = self.env.context.get('lang') or 'en_US'
#         res['value'].update({
#             'name': _('Salary Slip of %s for %s') % (employee.name, tools.ustr(babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale))),
#             'company_id': employee.company_id.id,
#         })
#
#         if not self.env.context.get('contract'):
#             #fill with the first contract of the employee
#             contract_ids = self.get_versions(employee, date_from, date_to)
#         else:
#             if contract_id:
#                 #set the list of contract for which the input have to be filled
#                 contract_ids = [contract_id]
#             else:
#                 #if we don't give the contract, then the input to fill should be for all current contracts of the employee
#                 contract_ids = self.get_versions(employee, date_from, date_to)
#
#         if not contract_ids:
#             return res
#         contract = self.env['hr.version'].browse(contract_ids[0])
#         res['value'].update({
#             'version_id': contract.id
#         })
#         struct = contract.struct_id
#         if not struct:
#             return res
#         res['value'].update({
#             'struct_id': struct.id,
#         })
#         #computation of the salary input
#         contracts = self.env['hr.version'].browse(contract_ids)
#         worked_days_line_ids = self.get_worked_day_lines(contracts, date_from, date_to)
#         input_line_ids = self.get_inputs(contracts, date_from, date_to)
#         res['value'].update({
#             'worked_days_line_ids': worked_days_line_ids,
#             'input_line_ids': input_line_ids,
#         })
#         return res
#
#     # MIGRATION: Updated Onchange
#     @api.onchange('employee_id', 'date_from', 'date_to')
#     def onchange_employee(self):
#         self.ensure_one()
#         if (not self.employee_id) or (not self.date_from) or (not self.date_to):
#             return
#         employee = self.employee_id
#         date_from = self.date_from
#         date_to = self.date_to
#         version_ids = []
#
#         ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
#         locale = self.env.context.get('lang') or 'en_US'
#         self.name = _('Salary Slip of %s for %s') % (employee.name, tools.ustr(
#             babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale)))
#         self.company_id = employee.company_id
#
#         if not self.env.context.get('version') or not self.version_id:
#             version_ids = self.get_versions(employee, date_from, date_to)
#             if not version_ids:
#                 return
#             self.version_id = self.env['hr.version'].browse(version_ids[0])
#
#         # Attempt to get structure from version, fallback to employee
#         if hasattr(self.version_id, 'struct_id') and self.version_id.struct_id:
#             self.struct_id = self.version_id.struct_id
#         elif employee.struct_id:
#             self.struct_id = employee.struct_id
#
#         # computation of the salary input
#         versions = self.env['hr.version'].browse(version_ids)
#         if versions:
#             worked_days_line_ids = self.get_worked_day_lines(versions, date_from, date_to)
#             worked_days_lines = self.worked_days_line_ids.browse([])
#             for r in worked_days_line_ids:
#                 worked_days_lines += worked_days_lines.new(r)
#             self.worked_days_line_ids = worked_days_lines
#
#             input_line_ids = self.get_inputs(versions, date_from, date_to)
#             input_lines = self.input_line_ids.browse([])
#             for r in input_line_ids:
#                 input_lines += input_lines.new(r)
#             self.input_line_ids = input_lines
#             return
#
#     @api.onchange('version_id')
#     def onchange_version(self):
#         if not self.version_id:
#             self.struct_id = False
#         self.with_context(version=True).onchange_employee()
#         return
#
#     def get_salary_line_total(self, code):
#         self.ensure_one()
#         line = self.line_ids.filtered(lambda line: line.code == code)
#         if line:
#             return line[0].total
#         else:
#             return 0.0
#
#
# class HrPayslipLine(models.Model):
#     _name = 'hr.payslip.line'
#     _inherit = 'hr.salary.rule'
#     _description = 'Payslip Line'
#     _order = 'version_id, sequence'  # MIGRATION
#
#     slip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade')
#     salary_rule_id = fields.Many2one('hr.salary.rule', string='Rule', required=True)
#     employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
#     # MIGRATION: Contract to Version
#     version_id = fields.Many2one('hr.version', string='Version/Contract', required=True, index=True)
#     rate = fields.Float(string='Rate (%)', default=100.0)
#     amount = fields.Float()
#     quantity = fields.Float(default=1.0)
#     total = fields.Float(compute='_compute_total', string='Total')
#
#     @api.depends('quantity', 'amount', 'rate')
#     def _compute_total(self):
#         for line in self:
#             line.total = float(line.quantity) * line.amount * line.rate / 100
#
#     @api.model_create_multi
#     def create(self, vals_list):
#         for values in vals_list:
#             if 'employee_id' not in values or 'version_id' not in values:
#                 payslip = self.env['hr.payslip'].browse(values.get('slip_id'))
#                 values['employee_id'] = values.get('employee_id') or payslip.employee_id.id
#                 values['version_id'] = values.get('version_id') or payslip.version_id and payslip.version_id.id
#                 if not values['version_id']:
#                     # Relaxed error for testing, but ideally this should be enforced
#                     pass
#         return super(HrPayslipLine, self).create(vals_list)
#
#
# class HrPayslipWorkedDays(models.Model):
#     _name = 'hr.payslip.worked_days'
#     _description = 'Payslip Worked Days'
#     _order = 'payslip_id, sequence'
#
#     name = fields.Char(string='Description', required=True)
#     payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
#     sequence = fields.Integer(required=True, index=True, default=10)
#     code = fields.Char(required=True, help="The code that can be used in the salary rules")
#     number_of_days = fields.Float(string='Number of Days')
#     number_of_hours = fields.Float(string='Number of Hours')
#     # MIGRATION: Contract to Version
#     version_id = fields.Many2one('hr.version', string='Version/Contract', required=True,
#                                  help="The version for which applied this input")
#
#
# class HrPayslipInput(models.Model):
#     _name = 'hr.payslip.input'
#     _description = 'Payslip Input'
#     _order = 'payslip_id, sequence'
#
#     name = fields.Char(string='Description', required=True)
#     payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
#     sequence = fields.Integer(required=True, index=True, default=10)
#     code = fields.Char(required=True, help="The code that can be used in the salary rules")
#     amount = fields.Float(help="Amount used in computation")
#     # MIGRATION: Contract to Version
#     version_id = fields.Many2one('hr.version', string='Version/Contract', required=True,
#                                  help="The version for which applied this input")
#
#
# class HrPayslipRun(models.Model):
#     _name = 'hr.payslip.run'
#     _description = 'Payslip Batches'
#
#     name = fields.Char(required=True)
#     slip_ids = fields.One2many('hr.payslip', 'payslip_run_id', string='Payslips')
#     state = fields.Selection([
#         ('draft', 'Draft'),
#         ('done', 'Done'),
#         ('close', 'Close'),
#     ], string='Status', index=True, readonly=True, copy=False, default='draft')
#     date_start = fields.Date(
#         string='Date From', required=True,
#         default=lambda self: fields.Date.to_string(date.today().replace(day=1))
#     )
#     date_end = fields.Date(
#         string='Date To', required=True,
#         default=lambda self: fields.Date.to_string((datetime.now() + relativedelta(months=+1, day=1, days=-1)).date())
#     )
#     credit_note = fields.Boolean(
#         string='Credit Note',
#         help="If its checked, indicates that all payslips generated from here are refund payslips."
#     )
#
#     def draft_payslip_run(self):
#         return self.write({'state': 'draft'})
#
#     def close_payslip_run(self):
#         return self.write({'state': 'close'})
#
#     def done_payslip_run(self):
#         for line in self.slip_ids:
#             line.action_payslip_done()
#         return self.write({'state': 'done'})
#
#     def unlink(self):
#         for rec in self:
#             if rec.state == 'done':
#                 raise ValidationError(_('You Cannot Delete Done Payslips Batches'))
#         return super(HrPayslipRun, self).unlink()




# import babel
# from datetime import date, datetime, time
# from dateutil.relativedelta import relativedelta
# from pytz import timezone
# from odoo import api, fields, models, tools, _
# from odoo.exceptions import UserError, ValidationError


# class HrPayslip(models.Model):
#     _name = 'hr.payslip'
#     _description = 'Pay Slip'
#     _inherit = ['mail.thread', 'mail.activity.mixin']
#     _order = 'id desc'
#
#     struct_id = fields.Many2one('hr.payroll.structure', string='Structure',
#         help='Defines the rules that have to be applied to this payslip, accordingly '
#              'to the contract chosen. If you let empty the field contract, this field isn\'t '
#              'mandatory anymore and thus the rules applied will be all the rules set on the '
#              'structure of all contracts of the employee valid for the chosen period')
#     name = fields.Char(string='Payslip Name')
#     number = fields.Char(string='Reference', copy=False)
#     employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
#     date_from = fields.Date(string='Date From', required=True,
#         default=lambda self: fields.Date.to_string(date.today().replace(day=1)))
#     date_to = fields.Date(string='Date To', required=True,
#         default=lambda self: fields.Date.to_string((datetime.now() + relativedelta(months=+1, day=1, days=-1)).date()))
#     # this is chaos: 4 states are defined, 3 are used ('verify' isn't) and 5 exist ('confirm' seems to have existed)
#     state = fields.Selection([
#         ('draft', 'Draft'),
#         ('verify', 'Waiting'),
#         ('done', 'Done'),
#         ('cancel', 'Rejected'),
#     ], string='Status', index=True, readonly=True, copy=False, default='draft',
#         help="""* When the payslip is created the status is \'Draft\'
#                 \n* If the payslip is under verification, the status is \'Waiting\'.
#                 \n* If the payslip is confirmed then status is set to \'Done\'.
#                 \n* When user cancel payslip the status is \'Rejected\'.""")
#     line_ids = fields.One2many('hr.payslip.line', 'slip_id', string='Payslip Lines')
#     company_id = fields.Many2one(
#         'res.company', string='Company', copy=False,
#         default=lambda self: self.env.company
#     )
#     worked_days_line_ids = fields.One2many(
#         'hr.payslip.worked_days', 'payslip_id',
#         string='Payslip Worked Days', copy=True
#     )
#     input_line_ids = fields.One2many(
#         'hr.payslip.input', 'payslip_id',
#         string='Payslip Inputs', copy=True
#     )
#     paid = fields.Boolean(string='Made Payment Order ? ', copy=False)
#     note = fields.Text(string='Internal Note')
#     # contract_id = fields.Many2one('hr.contract', string='Contract')
#     details_by_salary_rule_category = fields.One2many('hr.payslip.line',
#         compute='_compute_details_by_salary_rule_category', string='Details by Salary Rule Category')
#     credit_note = fields.Boolean(string='Credit Note',
#         help="Indicates this payslip has a refund of another")
#     payslip_run_id = fields.Many2one('hr.payslip.run', string='Payslip Batches', copy=False)
#     payslip_count = fields.Integer(compute='_compute_payslip_count', string="Payslip Computation Details")
#
#     def _compute_details_by_salary_rule_category(self):
#         for payslip in self:
#             payslip.details_by_salary_rule_category = payslip.mapped('line_ids').filtered(lambda line: line.category_id)
#
#     def _compute_payslip_count(self):
#         for payslip in self:
#             payslip.payslip_count = len(payslip.line_ids)
#
#     @api.constrains('date_from', 'date_to')
#     def _check_dates(self):
#         if any(self.filtered(lambda payslip: payslip.date_from > payslip.date_to)):
#             raise ValidationError(_("Payslip 'Date From' must be earlier 'Date To'."))
#
#     def action_payslip_draft(self):
#         return self.write({'state': 'draft'})
#
#     def action_payslip_done(self):
#         self.compute_sheet()
#         return self.write({'state': 'done'})
#
#     def action_payslip_cancel(self):
#         # if self.filtered(lambda slip: slip.state == 'done'):
#         #     raise UserError(_("Cannot cancel a payslip that is done."))
#         return self.write({'state': 'cancel'})
#
#     def refund_sheet(self):
#         for payslip in self:
#             copied_payslip = payslip.copy({'credit_note': True, 'name': _('Refund: ') + payslip.name})
#             copied_payslip.compute_sheet()
#             copied_payslip.action_payslip_done()
#         form_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_form', False)
#         list_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_tree', False)
#         return {
#             'name': (_("Refund Payslip")),
#             'view_mode': 'list, form',
#             'view_id': False,
#             'view_type': 'form',
#             'res_model': 'hr.payslip',
#             'type': 'ir.actions.act_window',
#             'target': 'current',
#             'domain': "[('id', 'in', %s)]" % copied_payslip.ids,
#             'views': [(list_view_ref and list_view_ref.id or False, 'list'), (form_view_ref and form_view_ref.id or False, 'form')],
#             'context': {}
#         }
#
#     def action_send_email(self):
#         self.ensure_one()
#         ir_model_data = self.env['ir.model.data']
#         try:
#             template_id = self.env.ref('bunna_hr_payroll.mail_template_payslip').id
#         except ValueError:
#             template_id = False
#         try:
#             compose_form_id = ir_model_data._xmlid_lookup('mail.email_compose_message_wizard_form')[1]
#
#         except ValueError:
#             compose_form_id = False
#         ctx = {
#             'default_model': 'hr.payslip',
#             'default_res_ids': self.ids,
#             'default_use_template': bool(template_id),
#             'default_template_id': template_id,
#             'default_composition_mode': 'comment',
#         }
#         return {
#             'name': _('Compose Email'),
#             'type': 'ir.actions.act_window',
#             'view_mode': 'form',
#             'res_model': 'mail.compose.message',
#             'views': [(compose_form_id, 'form')],
#             'view_id': compose_form_id,
#             'target': 'new',
#             'context': ctx,
#         }
#
#     def check_done(self):
#         return True
#
#     def unlink(self):
#         if any(self.filtered(lambda payslip: payslip.state not in ('draft', 'cancel'))):
#             raise UserError(_('You cannot delete a payslip which is not draft or cancelled!'))
#         return super(HrPayslip, self).unlink()
#
#     # TODO move this function into hr_contract module, on hr.employee object
#     @api.model
#     def get_contract(self, employee, date_from, date_to):
#         """
#         @param employee: recordset of employee
#         @param date_from: date field
#         @param date_to: date field
#         @return: returns the ids of all the contracts for the given employee that need to be considered for the given dates
#         """
#         # a contract is valid if it ends between the given dates
#         clause_1 = ['&', ('date_end', '<=', date_to), ('date_end', '>=', date_from)]
#         # OR if it starts between the given dates
#         clause_2 = ['&', ('date_start', '<=', date_to), ('date_start', '>=', date_from)]
#         # OR if it starts before the date_from and finish after the date_end (or never finish)
#         clause_3 = ['&', ('date_start', '<=', date_from), '|', ('date_end', '=', False), ('date_end', '>=', date_to)]
#         clause_final = [('employee_id', '=', employee.id), ('state', '=', 'open'), '|', '|'] + clause_1 + clause_2 + clause_3
#         return self.env['hr.contract'].search(clause_final).ids
#
#     def compute_sheet(self):
#         for payslip in self:
#             number = payslip.number or self.env['ir.sequence'].next_by_code('salary.slip')
#             # delete old payslip lines
#             payslip.line_ids.unlink()
#             # set the list of contract for which the rules have to be applied
#             # if we don't give the contract, then the rules to apply should be for all current contracts of the employee
#             contract_ids = payslip.contract_id.ids or \
#                 self.get_contract(payslip.employee_id, payslip.date_from, payslip.date_to)
#             if not contract_ids:
#                 raise ValidationError(_("No running contract found for the employee: %s or no contract in the given period" % payslip.employee_id.name))
#             lines = [(0, 0, line) for line in self._get_payslip_lines(contract_ids, payslip.id)]
#             payslip.write({'line_ids': lines, 'number': number})
#         return True
#
#     @api.model
#     def get_worked_day_lines(self, contracts, date_from, date_to):
#         """
#         @param contract: Browse record of contracts
#         @return: returns a list of dict containing the input that should be applied for the given contract between date_from and date_to
#         """
#         res = []
#         # fill only if the contract as a working schedule linked
#         for contract in contracts.filtered(lambda contract: contract.resource_calendar_id):
#             day_from = datetime.combine(fields.Date.from_string(date_from), time.min)
#             day_to = datetime.combine(fields.Date.from_string(date_to), time.max)
#
#             # compute leave days
#             leaves = {}
#             calendar = contract.resource_calendar_id
#             tz = timezone(calendar.tz)
#             day_leave_intervals = contract.employee_id.list_leaves(day_from, day_to, calendar=contract.resource_calendar_id)
#             for day, hours, leave in day_leave_intervals:
#                 holiday = leave.holiday_id
#                 current_leave_struct = leaves.setdefault(holiday.holiday_status_id, {
#                     'name': holiday.holiday_status_id.name or _('Global Leaves'),
#                     'sequence': 5,
#                     'code': holiday.holiday_status_id.code or 'GLOBAL',
#                     'number_of_days': 0.0,
#                     'number_of_hours': 0.0,
#                     'contract_id': contract.id,
#                 })
#                 current_leave_struct['number_of_hours'] -= hours
#                 work_hours = calendar.get_work_hours_count(
#                     tz.localize(datetime.combine(day, time.min)),
#                     tz.localize(datetime.combine(day, time.max)),
#                     compute_leaves=False,
#                 )
#                 if work_hours:
#                     current_leave_struct['number_of_days'] -= hours / work_hours
#
#             # compute worked days
#             work_data = contract.employee_id._get_work_days_data(
#                 day_from,
#                 day_to,
#                 calendar=contract.resource_calendar_id,
#                 compute_leaves=False,
#             )
#             attendances = {
#                 'name': _("Normal Working Days paid at 100%"),
#                 'sequence': 1,
#                 'code': 'WORK100',
#                 'number_of_days': work_data['days'],
#                 'number_of_hours': work_data['hours'],
#                 'contract_id': contract.id,
#             }
#
#             res.append(attendances)
#             res.extend(leaves.values())
#         return res
#
#     @api.model
#     def get_inputs(self, contracts, date_from, date_to):
#         res = []
#
#         structure_ids = contracts.get_all_structures()
#         rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
#         sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x:x[1])]
#         inputs = self.env['hr.salary.rule'].browse(sorted_rule_ids).mapped('input_ids')
#
#         for contract in contracts:
#             for input in inputs:
#                 input_data = {
#                     'name': input.name,
#                     'code': input.code,
#                     'contract_id': contract.id,
#                 }
#                 res += [input_data]
#         return res
#
#     @api.model
#     def _get_payslip_lines(self, contract_ids, payslip_id):
#         def _sum_salary_rule_category(localdict, category, amount):
#             if category.parent_id:
#                 localdict = _sum_salary_rule_category(localdict, category.parent_id, amount)
#             localdict['categories'].dict[category.code] = category.code in localdict['categories'].dict and localdict['categories'].dict[category.code] + amount or amount
#             return localdict
#
#         class BrowsableObject(object):
#             def __init__(self, employee_id, dict, env):
#                 self.employee_id = employee_id
#                 self.dict = dict
#                 self.env = env
#
#             def __getattr__(self, attr):
#                 return attr in self.dict and self.dict.__getitem__(attr) or 0.0
#
#         class InputLine(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#             def sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""
#                     SELECT sum(amount) as sum
#                     FROM hr_payslip as hp, hr_payslip_input as pi
#                     WHERE hp.employee_id = %s AND hp.state = 'done'
#                     AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
#                     (self.employee_id, from_date, to_date, code))
#                 return self.env.cr.fetchone()[0] or 0.0
#
#         class WorkedDays(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#             def _sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""
#                     SELECT sum(number_of_days) as number_of_days, sum(number_of_hours) as number_of_hours
#                     FROM hr_payslip as hp, hr_payslip_worked_days as pi
#                     WHERE hp.employee_id = %s AND hp.state = 'done'
#                     AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
#                     (self.employee_id, from_date, to_date, code))
#                 return self.env.cr.fetchone()
#
#             def sum(self, code, from_date, to_date=None):
#                 res = self._sum(code, from_date, to_date)
#                 return res and res[0] or 0.0
#
#             def sum_hours(self, code, from_date, to_date=None):
#                 res = self._sum(code, from_date, to_date)
#                 return res and res[1] or 0.0
#
#         class Payslips(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#
#             def sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""SELECT sum(case when hp.credit_note = False then (COALESCE(pl.amount, 0.0)) else (-COALESCE(pl.amount, 0.0)) end)
#                             FROM hr_payslip as hp, hr_payslip_line as pl
#                             WHERE hp.employee_id = %s AND hp.state = 'done'
#                             AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pl.slip_id AND pl.code = %s""",
#                             (self.employee_id, from_date, to_date, code))
#                 res = self.env.cr.fetchone()
#                 return res and res[0] or 0.0
#
#         #we keep a dict with the result because a value can be overwritten by another rule with the same code
#         result_dict = {}
#         rules_dict = {}
#         worked_days_dict = {}
#         inputs_dict = {}
#         blacklist = []
#         payslip = self.env['hr.payslip'].browse(payslip_id)
#         for worked_days_line in payslip.worked_days_line_ids:
#             worked_days_dict[worked_days_line.code] = worked_days_line
#         for input_line in payslip.input_line_ids:
#             inputs_dict[input_line.code] = input_line
#
#         categories = BrowsableObject(payslip.employee_id.id, {}, self.env)
#         inputs = InputLine(payslip.employee_id.id, inputs_dict, self.env)
#         worked_days = WorkedDays(payslip.employee_id.id, worked_days_dict, self.env)
#         payslips = Payslips(payslip.employee_id.id, payslip, self.env)
#         rules = BrowsableObject(payslip.employee_id.id, rules_dict, self.env)
#
#         baselocaldict = {'categories': categories, 'rules': rules, 'payslip': payslips, 'worked_days': worked_days, 'inputs': inputs}
#         #get the ids of the structures on the contracts and their parent id as well
#         contracts = self.env['hr.contract'].browse(contract_ids)
#         if len(contracts) == 1 and payslip.struct_id:
#             structure_ids = list(set(payslip.struct_id._get_parent_structure().ids))
#         else:
#             structure_ids = contracts.get_all_structures()
#         #get the rules of the structure and thier children
#         rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
#         #run the rules by sequence
#         sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x:x[1])]
#         sorted_rules = self.env['hr.salary.rule'].browse(sorted_rule_ids)
#
#         for contract in contracts:
#             employee = contract.employee_id
#             localdict = dict(baselocaldict, employee=employee, contract=contract)
#             for rule in sorted_rules:
#                 key = rule.code + '-' + str(contract.id)
#                 localdict['result'] = None
#                 localdict['result_qty'] = 1.0
#                 localdict['result_rate'] = 100
#                 #check if the rule can be applied
#                 if rule._satisfy_condition(localdict) and rule.id not in blacklist:
#                     #compute the amount of the rule
#                     amount, qty, rate = rule._compute_rule(localdict)
#                     #check if there is already a rule computed with that code
#                     previous_amount = rule.code in localdict and localdict[rule.code] or 0.0
#                     #set/overwrite the amount computed for this rule in the localdict
#                     tot_rule = contract.company_id.currency_id.round(amount * qty * rate / 100.0)
#                     localdict[rule.code] = tot_rule
#                     rules_dict[rule.code] = rule
#                     #sum the amount for its salary category
#                     localdict = _sum_salary_rule_category(localdict, rule.category_id, tot_rule - previous_amount)
#                     #create/overwrite the rule in the temporary results
#                     result_dict[key] = {
#                         'salary_rule_id': rule.id,
#                         'contract_id': contract.id,
#                         'name': rule.name,
#                         'code': rule.code,
#                         'category_id': rule.category_id.id,
#                         'sequence': rule.sequence,
#                         'appears_on_payslip': rule.appears_on_payslip,
#                         'condition_select': rule.condition_select,
#                         'condition_python': rule.condition_python,
#                         'condition_range': rule.condition_range,
#                         'condition_range_min': rule.condition_range_min,
#                         'condition_range_max': rule.condition_range_max,
#                         'amount_select': rule.amount_select,
#                         'amount_fix': rule.amount_fix,
#                         'amount_python_compute': rule.amount_python_compute,
#                         'amount_percentage': rule.amount_percentage,
#                         'amount_percentage_base': rule.amount_percentage_base,
#                         'register_id': rule.register_id.id,
#                         'amount': amount,
#                         'employee_id': contract.employee_id.id,
#                         'quantity': qty,
#                         'rate': rate,
#                     }
#                 else:
#                     #blacklist this rule and its children
#                     blacklist += [id for id, seq in rule._recursive_search_of_rules()]
#
#         return list(result_dict.values())
#
#     # YTI TODO To rename. This method is not really an onchange, as it is not in any view
#     # employee_id and contract_id could be browse records
#     def onchange_employee_id(self, date_from, date_to, employee_id=False, contract_id=False):
#         #defaults
#         res = {
#             'value': {
#                 'line_ids': [],
#                 #delete old input lines
#                 'input_line_ids': [(2, x,) for x in self.input_line_ids.ids],
#                 #delete old worked days lines
#                 'worked_days_line_ids': [(2, x,) for x in self.worked_days_line_ids.ids],
#                 #'details_by_salary_head':[], TODO put me back
#                 'name': '',
#                 'contract_id': False,
#                 'struct_id': False,
#             }
#         }
#         if (not employee_id) or (not date_from) or (not date_to):
#             return res
#         ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
#         employee = self.env['hr.employee'].browse(employee_id)
#         locale = self.env.context.get('lang') or 'en_US'
#         res['value'].update({
#             'name': _('Salary Slip of %s for %s') % (employee.name, tools.ustr(babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale))),
#             'company_id': employee.company_id.id,
#         })
#
#         if not self.env.context.get('contract'):
#             #fill with the first contract of the employee
#             contract_ids = self.get_contract(employee, date_from, date_to)
#         else:
#             if contract_id:
#                 #set the list of contract for which the input have to be filled
#                 contract_ids = [contract_id]
#             else:
#                 #if we don't give the contract, then the input to fill should be for all current contracts of the employee
#                 contract_ids = self.get_contract(employee, date_from, date_to)
#
#         if not contract_ids:
#             return res
#         contract = self.env['hr.contract'].browse(contract_ids[0])
#         res['value'].update({
#             'contract_id': contract.id
#         })
#         struct = contract.struct_id
#         if not struct:
#             return res
#         res['value'].update({
#             'struct_id': struct.id,
#         })
#         #computation of the salary input
#         contracts = self.env['hr.contract'].browse(contract_ids)
#         worked_days_line_ids = self.get_worked_day_lines(contracts, date_from, date_to)
#         input_line_ids = self.get_inputs(contracts, date_from, date_to)
#         res['value'].update({
#             'worked_days_line_ids': worked_days_line_ids,
#             'input_line_ids': input_line_ids,
#         })
#         return res
#
#     @api.onchange('employee_id', 'date_from', 'date_to')
#     def onchange_employee(self):
#         self.ensure_one()
#         if (not self.employee_id) or (not self.date_from) or (not self.date_to):
#             return
#         employee = self.employee_id
#         date_from = self.date_from
#         date_to = self.date_to
#         contract_ids = []
#
#         ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
#         locale = self.env.context.get('lang') or 'en_US'
#         self.name = _('Salary Slip of %s for %s') % (employee.name, tools.ustr(babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale)))
#         self.company_id = employee.company_id
#
#         if not self.env.context.get('contract') or not self.contract_id:
#             contract_ids = self.get_contract(employee, date_from, date_to)
#             if not contract_ids:
#                 return
#             self.contract_id = self.env['hr.contract'].browse(contract_ids[0])
#
#         if not self.contract_id.struct_id:
#             return
#         self.struct_id = self.contract_id.struct_id
#
#         #computation of the salary input
#         contracts = self.env['hr.contract'].browse(contract_ids)
#         if contracts:
#             worked_days_line_ids = self.get_worked_day_lines(contracts, date_from, date_to)
#             worked_days_lines = self.worked_days_line_ids.browse([])
#             for r in worked_days_line_ids:
#                 worked_days_lines += worked_days_lines.new(r)
#             self.worked_days_line_ids = worked_days_lines
#
#             input_line_ids = self.get_inputs(contracts, date_from, date_to)
#             input_lines = self.input_line_ids.browse([])
#             for r in input_line_ids:
#                 input_lines += input_lines.new(r)
#             self.input_line_ids = input_lines
#             return
#
#     @api.onchange('contract_id')
#     def onchange_contract(self):
#         if not self.contract_id:
#             self.struct_id = False
#         self.with_context(contract=True).onchange_employee()
#         return
#
#     def get_salary_line_total(self, code):
#         self.ensure_one()
#         line = self.line_ids.filtered(lambda line: line.code == code)
#         if line:
#             return line[0].total
#         else:
#             return 0.0


# class HrPayslipLine(models.Model):
#     _name = 'hr.payslip.line'
#     _inherit = 'hr.salary.rule'
#     _description = 'Payslip Line'
#     _order = 'contract_id, sequence'
#
#     slip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade')
#     salary_rule_id = fields.Many2one('hr.salary.rule', string='Rule', required=True)
#     employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
#     contract_id = fields.Many2one('hr.contract', string='Contract', required=True, index=True)
#     rate = fields.Float(string='Rate (%)', default=100.0)
#     amount = fields.Float()
#     quantity = fields.Float(default=1.0)
#     total = fields.Float(compute='_compute_total', string='Total')
#
#     @api.depends('quantity', 'amount', 'rate')
#     def _compute_total(self):
#         for line in self:
#             line.total = float(line.quantity) * line.amount * line.rate / 100
#
#     @api.model_create_multi
#     def create(self, vals_list):
#         for values in vals_list:
#             if 'employee_id' not in values or 'contract_id' not in values:
#                 payslip = self.env['hr.payslip'].browse(values.get('slip_id'))
#                 values['employee_id'] = values.get('employee_id') or payslip.employee_id.id
#                 values['contract_id'] = values.get('contract_id') or payslip.contract_id and payslip.contract_id.id
#                 if not values['contract_id']:
#                     raise UserError(_('You must set a contract to create a payslip line.'))
#         return super(HrPayslipLine, self).create(vals_list)


# class HrPayslipWorkedDays(models.Model):
#     _name = 'hr.payslip.worked_days'
#     _description = 'Payslip Worked Days'
#     _order = 'payslip_id, sequence'
#
#     name = fields.Char(string='Description', required=True)
#     payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
#     sequence = fields.Integer(required=True, index=True, default=10)
#     code = fields.Char(required=True, help="The code that can be used in the salary rules")
#     number_of_days = fields.Float(string='Number of Days')
#     number_of_hours = fields.Float(string='Number of Hours')
#     contract_id = fields.Many2one('hr.contract', string='Contract', required=True,
#         help="The contract for which applied this input")


# class HrPayslipInput(models.Model):
#     _name = 'hr.payslip.input'
#     _description = 'Payslip Input'
#     _order = 'payslip_id, sequence'
#
#     name = fields.Char(string='Description', required=True)
#     payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
#     sequence = fields.Integer(required=True, index=True, default=10)
#     code = fields.Char(required=True, help="The code that can be used in the salary rules")
#     amount = fields.Float(help="It is used in computation. For e.g. A rule for sales having "
#                                "1% commission of basic salary for per product can defined in expression "
#                                "like result = inputs.SALEURO.amount * contract.wage*0.01.")
#     contract_id = fields.Many2one('hr.contract', string='Contract', required=True,
#         help="The contract for which applied this input")


# class HrPayslipRun(models.Model):
#     _name = 'hr.payslip.run'
#     _description = 'Payslip Batches'
#
#     name = fields.Char(required=True)
#     slip_ids = fields.One2many('hr.payslip', 'payslip_run_id', string='Payslips')
#     state = fields.Selection([
#         ('draft', 'Draft'),
#         ('done', 'Done'),
#         ('close', 'Close'),
#     ], string='Status', index=True, readonly=True, copy=False, default='draft')
#     date_start = fields.Date(
#         string='Date From', required=True,
#         default=lambda self: fields.Date.to_string(date.today().replace(day=1))
#     )
#     date_end = fields.Date(
#         string='Date To', required=True,
#         default=lambda self: fields.Date.to_string((datetime.now() + relativedelta(months=+1, day=1, days=-1)).date())
#     )
#     credit_note = fields.Boolean(
#         string='Credit Note',
#         help="If its checked, indicates that all payslips generated from here are refund payslips."
#     )
#
#     def draft_payslip_run(self):
#         return self.write({'state': 'draft'})
#
#     def close_payslip_run(self):
#         return self.write({'state': 'close'})
#
#     def done_payslip_run(self):
#         for line in self.slip_ids:
#             line.action_payslip_done()
#         return self.write({'state': 'done'})
#
#     def unlink(self):
#         for rec in self:
#             if rec.state == 'done':
#                 raise ValidationError(_('You Cannot Delete Done Payslips Batches'))
#         return super(HrPayslipRun, self).unlink()
