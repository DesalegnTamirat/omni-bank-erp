# -*- coding: utf-8 -*-

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.float_utils import float_compare


def round_half_up_wage(value):
    """Round any wage/salary half-up to 0 decimal places (<0.5 down, >=0.5 up)."""
    if value in (None, False, ''):
        return 0.0
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(float(value)))
        return float(dec.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (ValueError, InvalidOperation):
        return 0.0

HR_WAGE_AUTHORIZED_GROUPS = (
    'hr.group_hr_user',
    'hr.group_hr_manager',
    'hr_employee_custom.group_hr_contract_manager',
    'base.group_system',
)


class HrWageHistory(models.Model):
    """Dedicated chronological audit history of all employee salary changes."""
    _name = 'hr.wage.history'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Employee Wage History'
    _order = 'start_date desc, id desc'

    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        ondelete='restrict',
        index=True,
        tracking=True,
    )
    department_id = fields.Many2one(
        'hr.department',
        related='employee_id.department_id',
        string='Department',
        store=True,
        readonly=True,
    )
    operating_unit_id = fields.Many2one(
        'operating.unit',
        related='employee_id.default_operating_unit_id',
        string='Operating Unit',
        store=True,
        readonly=True,
    )
    company_id = fields.Many2one(
        'res.company',
        related='employee_id.company_id',
        string='Company',
        store=True,
        readonly=True,
    )
    currency_id = fields.Many2one(
        'res.currency',
        related='employee_id.company_id.currency_id',
        string='Currency',
        store=True,
        readonly=True,
    )
    start_date = fields.Date(
        string='Start Date',
        required=True,
        index=True,
        tracking=True,
    )
    end_date = fields.Date(
        string='End Date',
        index=True,
        tracking=True,
    )
    old_wage = fields.Monetary(
        string='Old Wage',
        currency_field='currency_id',
        required=True,
        tracking=True,
    )
    new_wage = fields.Monetary(
        string='New Wage',
        currency_field='currency_id',
        required=True,
        tracking=True,
    )
    wage_difference = fields.Monetary(
        string='Wage Difference',
        currency_field='currency_id',
        compute='_compute_wage_difference',
        store=True,
    )
    is_current = fields.Boolean(
        string='Current Salary',
        compute='_compute_is_current',
        store=True,
    )
    attachment = fields.Binary(
        string='Supporting Document',
        attachment=False,
        help="Supporting salary change document stored in Base64 format.",
    )
    attachment_filename = fields.Char(string='Document File Name')
    source_type = fields.Selection(
        [
            ('manual_wizard', 'Manual Salary Change'),
            ('promotion', 'Promotion'),
            ('demotion', 'Demotion'),
            ('increment', 'Increment / Adjustment'),
            ('recruitment', 'Initial / Onboarding'),
            ('workflow', 'HR Workflow'),
        ],
        string='Change Source',
        default='manual_wizard',
        required=True,
        readonly=True,
        tracking=True,
    )
    reason = fields.Char(string='Reason / Reference', tracking=True)
    submitted_by_id = fields.Many2one(
        'res.users',
        string='Submitted By',
        default=lambda self: self.env.user,
        readonly=True,
        tracking=True,
    )

    @api.depends('old_wage', 'new_wage')
    def _compute_wage_difference(self):
        for rec in self:
            rec.wage_difference = (rec.new_wage or 0.0) - (rec.old_wage or 0.0)

    @api.depends('end_date')
    def _compute_is_current(self):
        for rec in self:
            rec.is_current = not bool(rec.end_date)

    @api.depends('employee_id', 'start_date', 'new_wage')
    def _compute_display_name(self):
        for rec in self:
            emp_name = rec.employee_id.name or _('Employee')
            dt = rec.start_date.strftime('%Y-%m-%d') if rec.start_date else ''
            rec.display_name = f"{emp_name} ({dt}: {round_half_up_wage(rec.new_wage):,.0f})" if dt else emp_name

    @api.constrains('start_date', 'end_date', 'old_wage', 'new_wage', 'employee_id', 'source_type')
    def _check_wage_history_integrity(self):
        for rec in self:
            if rec.new_wage is None or rec.new_wage <= 0.0:
                raise ValidationError(_("New Wage must be greater than zero."))
            if rec.old_wage is not None and rec.old_wage < 0.0:
                raise ValidationError(_("Old Wage cannot be negative."))
            if rec.source_type == 'manual_wizard' and float_compare(round_half_up_wage(rec.new_wage), round_half_up_wage(rec.old_wage or 0.0), precision_digits=0) == 0:
                raise ValidationError(_("New Salary must be different from the current wage."))
            if rec.start_date and rec.end_date and rec.end_date < rec.start_date:
                raise ValidationError(
                    _("Invalid wage period for %s: End Date (%s) cannot be earlier than Start Date (%s).")
                    % (rec.employee_id.name, rec.end_date, rec.start_date)
                )
            if rec.employee_id and rec.start_date:
                s1 = rec.start_date
                e1 = rec.end_date or date.max
                others = self.sudo().search([
                    ('employee_id', '=', rec.employee_id.id),
                    ('id', '!=', rec.id),
                ])
                for other in others:
                    s2 = other.start_date
                    e2 = other.end_date or date.max
                    if s2 and s1 <= e2 and s2 <= e1:
                        raise ValidationError(
                            _("Overlapping wage period detected for %s: [%s .. %s] overlaps with existing period [%s .. %s].")
                            % (
                                rec.employee_id.name,
                                s1,
                                rec.end_date or _('Ongoing'),
                                s2,
                                other.end_date or _('Ongoing'),
                            )
                        )

    @api.model_create_multi
    def create(self, vals_list):
        if not (
            self.env.context.get('_creating_wage_history')
            or self.env.context.get('install_mode')
            or self.env.context.get('module_loading')
        ):
            raise UserError(_("Wage History records can only be created via the Salary Change Wizard or authorized HR workflows."))
        cleaned = []
        for vals in vals_list:
            v = dict(vals)
            if 'old_wage' in v and v['old_wage'] is not False:
                v['old_wage'] = round_half_up_wage(v['old_wage'])
            if 'new_wage' in v and v['new_wage'] is not False:
                v['new_wage'] = round_half_up_wage(v['new_wage'])
            cleaned.append(v)
        return super().create(cleaned)

    def write(self, vals):
        ctx = self.env.context
        if ctx.get('install_mode') or ctx.get('module_loading'):
            return super().write(vals)
        immutable_fields = {
            'employee_id', 'old_wage', 'new_wage', 'start_date',
            'end_date', 'attachment', 'attachment_filename',
            'source_type', 'submitted_by_id',
        }
        if ctx.get('_closing_wage_period'):
            disallowed = (set(vals.keys()) & immutable_fields) - {'end_date'}
            if disallowed:
                raise UserError(_("Historical salary fields cannot be modified."))
            return super().write(vals)
        if set(vals.keys()) & immutable_fields:
            raise UserError(_("Wage History records are immutable and cannot be modified."))
        return super().write(vals)

    def unlink(self):
        ctx = self.env.context
        if ctx.get('install_mode') or ctx.get('uninstall_mode') or ctx.get('module_loading'):
            return super().unlink()
        raise UserError(_("Wage History records cannot be deleted. Historical salary changes must be preserved."))

    @api.model
    def _record_wage_change(
        self,
        employee,
        old_wage,
        new_wage,
        start_date,
        attachment=False,
        attachment_filename=False,
        source_type='manual_wizard',
        reason=False,
    ):
        """Close the previous open wage period and create a new wage history record atomically."""
        if not employee or not employee.exists():
            raise ValidationError(_("A valid employee is required to record wage history."))
        eff_date = fields.Date.to_date(start_date) if start_date else fields.Date.context_today(self)
        old_val = round_half_up_wage(old_wage)
        new_val = round_half_up_wage(new_wage)

        if new_val <= 0.0:
            raise ValidationError(_("New Salary must be greater than zero."))
        if float_compare(new_val, old_val, precision_digits=0) == 0:
            raise ValidationError(_("New Salary (%.0f) must be different from the current wage (%.0f).") % (new_val, old_val))

        existing_latest = self.sudo().search(
            [('employee_id', '=', employee.id)],
            order='start_date desc, id desc',
            limit=1,
        )
        if existing_latest and existing_latest.start_date:
            if eff_date <= existing_latest.start_date:
                if source_type == 'manual_wizard':
                    raise ValidationError(
                        _("Effective Date (%s) must be later than the employee's latest Wage History start date (%s).")
                        % (eff_date, existing_latest.start_date)
                    )
                # For automated workflows firing on the same effective date, keep chronological order non-overlapping
                eff_date = existing_latest.start_date + timedelta(days=1)

        open_periods = self.sudo().search([
            ('employee_id', '=', employee.id),
            ('end_date', '=', False),
        ])
        if open_periods:
            prev_end = eff_date - timedelta(days=1)
            for op in open_periods:
                if op.start_date and prev_end < op.start_date:
                    raise ValidationError(
                        _("Effective Date (%s) conflicts with existing wage period starting on %s.")
                        % (eff_date, op.start_date)
                    )
                op.with_context(_closing_wage_period=True).write({'end_date': prev_end})

        return self.sudo().with_context(_creating_wage_history=True).create({
            'employee_id': employee.id,
            'old_wage': old_val,
            'new_wage': new_val,
            'start_date': eff_date,
            'end_date': False,
            'attachment': attachment,
            'attachment_filename': attachment_filename,
            'source_type': source_type,
            'reason': reason,
            'submitted_by_id': self.env.user.id,
        })


class HrVersionWageGuard(models.Model):
    """Prevent direct wage modification on hr.version unless submitted via Salary Change Wizard or tracked HR workflows."""
    _inherit = 'hr.version'

    def _is_hr_wage_user(self):
        user = self.env.user
        return bool(self.env.su or (user and any(user.has_group(g) for g in HR_WAGE_AUTHORIZED_GROUPS)))

    def action_open_wage_change_wizard(self):
        self.ensure_one()
        if not self._is_hr_wage_user():
            raise AccessError(_("Only authorized HR users can initiate salary changes."))
        if not self.employee_id:
            raise UserError(_("This version record is not linked to an employee."))
        return {
            'name': _('Salary Change Wizard'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.wage.change.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_employee_id': self.employee_id.id,
            },
        }

    def _register_hook(self):
        super()._register_hook()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_emp_custom_wage_round'))")
                if not self.env.cr.fetchone()[0]:
                    return
                self._round_existing_wages_once()
        except Exception:
            pass

    @api.model
    def _round_existing_wages_once(self):
        """One-time half-up normalization of existing non-integer wage & grade step columns."""
        flag_key = 'hr_employee_custom.wage_round_half_up_v1'
        try:
            IrConfig = self.env['ir.config_parameter'].sudo()
            if IrConfig.get_param(flag_key):
                return
            with self.env.cr.savepoint(flush=False):
                cr = self.env.cr
                targets = [
                    ('hr_version', ['wage', 'base_salary']),
                    ('hr_wage_history', ['old_wage', 'new_wage']),
                    ('hr_job_history', ['old_wage', 'new_wage']),
                    ('employee_grade', ['base_salary']),
                    ('employee_grade_increment', [f'amount_{i}' for i in range(1, 11)]),
                ]
                for table, cols in targets:
                    cr.execute("SELECT to_regclass(%s)", (table,))
                    if not cr.fetchone()[0]:
                        continue
                    for col in cols:
                        cr.execute(
                            f"SELECT id, {col} FROM {table} "
                            f"WHERE {col} IS NOT NULL AND {col} != TRUNC({col}::numeric)"
                        )
                        rows = cr.fetchall()
                        for rec_id, raw_val in rows:
                            rounded = round_half_up_wage(raw_val)
                            if rounded != float(raw_val):
                                cr.execute(f"UPDATE {table} SET {col} = %s WHERE id = %s", (rounded, rec_id))
                cr.execute("SELECT to_regclass('hr_wage_history')")
                if cr.fetchone()[0]:
                    cr.execute(
                        "UPDATE hr_wage_history SET wage_difference = COALESCE(new_wage, 0) - COALESCE(old_wage, 0) "
                        "WHERE wage_difference IS DISTINCT FROM (COALESCE(new_wage, 0) - COALESCE(old_wage, 0))"
                    )
            IrConfig.set_param(flag_key, '1')
        except Exception:
            pass

    @api.model_create_multi
    def create(self, vals_list):
        cleaned = []
        for vals in vals_list:
            v = dict(vals)
            for key in ('wage', 'base_salary', 'salary'):
                if key in v and v[key] not in (None, False):
                    v[key] = round_half_up_wage(v[key])
            cleaned.append(v)
        return super().create(cleaned)

    def write(self, vals):
        ctx = self.env.context
        if ctx.get('install_mode') or ctx.get('module_loading'):
            return super().write(vals)

        if any(k in vals for k in ('wage', 'base_salary', 'salary')):
            vals = dict(vals)
            for key in ('wage', 'base_salary', 'salary'):
                if key in vals and vals[key] not in (None, False):
                    vals[key] = round_half_up_wage(vals[key])

        if ctx.get('wage_history_approved'):
            return super().write(vals)

        wage_changing_keys = [k for k in ('wage', 'salary') if k in vals]
        if not wage_changing_keys:
            return super().write(vals)

        incoming_wage = vals.get('wage') if 'wage' in vals else vals.get('salary')
        source_type = ctx.get('wage_history_source')

        # During Odoo's hr.employee._create(), hr.version is linked to its new employee for the first time
        is_initial_emp_link = 'employee_id' in vals and all(not rec.employee_id for rec in self)
        if is_initial_emp_link and not source_type:
            source_type = 'recruitment'

        records_to_log = []
        for rec in self:
            old_w = round_half_up_wage(rec.wage)
            new_w = round_half_up_wage(incoming_wage)
            if float_compare(old_w, new_w, precision_digits=0) == 0:
                continue
            if not source_type:
                raise ValidationError(_(
                    "Direct wage modification is not allowed. "
                    "Please use the 'Change Salary' action (Salary Change Wizard) so the change is validated and recorded in Wage History."
                ))
            if rec.employee_id and new_w > 0.0:
                records_to_log.append((rec.employee_id, old_w, new_w))

        res = super().write(vals)

        if records_to_log:
            eff_date = ctx.get('wage_history_effective_date') or ctx.get('movement_effective_date') or fields.Date.context_today(self)
            reason = ctx.get('wage_history_reason') or ctx.get('job_history_reason')
            logged_emp_ids = set()
            WageHist = self.env['hr.wage.history'].sudo()
            for emp, old_w, new_w in records_to_log:
                if emp.id in logged_emp_ids:
                    continue
                logged_emp_ids.add(emp.id)
                WageHist._record_wage_change(
                    employee=emp,
                    old_wage=old_w,
                    new_wage=new_w,
                    start_date=eff_date,
                    source_type=source_type,
                    reason=reason,
                )

        return res


class HrEmployeeWageExtension(models.Model):
    """Expose Wage History smart navigation and Salary Change Wizard action on hr.employee."""
    _inherit = 'hr.employee'

    wage_history_ids = fields.One2many(
        'hr.wage.history',
        'employee_id',
        string='Wage History',
    )

    def _is_hr_wage_user(self):
        user = self.env.user
        return bool(self.env.su or (user and any(user.has_group(g) for g in HR_WAGE_AUTHORIZED_GROUPS)))

    def action_view_wage_history(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('hr_employee_custom.action_hr_wage_history')
        action['domain'] = [('employee_id', '=', self.id)]
        action['context'] = {'default_employee_id': self.id}
        return action

    def action_open_wage_change_wizard(self):
        self.ensure_one()
        if not self._is_hr_wage_user():
            raise AccessError(_("Only authorized HR users can initiate manual salary changes."))
        return {
            'name': _('Salary Change Wizard'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.wage.change.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_employee_id': self.id,
            },
        }
