# -*- coding: utf-8 -*-

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.tools.float_utils import float_compare

from ..models.hr_wage_history import HR_WAGE_AUTHORIZED_GROUPS, round_half_up_wage


class HrWageChangeWizard(models.TransientModel):
    """Wizard enforcing validated, documented manual employee salary changes."""
    _name = 'hr.wage.change.wizard'
    _description = 'Employee Salary Change Wizard'

    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        readonly=True,
    )
    currency_id = fields.Many2one(
        'res.currency',
        related='employee_id.company_id.currency_id',
        readonly=True,
    )
    current_wage = fields.Monetary(
        string='Current Wage',
        currency_field='currency_id',
        readonly=True,
    )
    new_wage = fields.Monetary(
        string='New Salary',
        currency_field='currency_id',
        required=True,
    )
    effective_date = fields.Date(
        string='Effective Date',
        required=True,
        default=fields.Date.context_today,
    )
    attachment = fields.Binary(
        string='Supporting Document',
        required=True,
        attachment=False,
        help="Supporting salary change authorization document stored in Base64 format.",
    )
    attachment_filename = fields.Char(string='File Name')
    reason = fields.Char(string='Reason / Remarks')

    @api.model
    def _check_hr_wage_access(self):
        user = self.env.user
        if not (self.env.su or (user and any(user.has_group(g) for g in HR_WAGE_AUTHORIZED_GROUPS))):
            raise AccessError(_("Only authorized HR users can initiate or submit manual salary changes."))

    @api.model
    def _resolve_target_versions(self, employee):
        """Return active/current hr.version recordset to update with the employee's current wage."""
        Version = self.env['hr.version'].sudo()
        versions = Version.search([
            ('employee_id', '=', employee.id),
            ('state', 'in', ['open', 'probation', 'draft']),
        ])
        if hasattr(employee, 'version_id') and employee.version_id:
            versions |= employee.version_id.sudo()
        if hasattr(employee, 'contract_id') and employee.contract_id:
            versions |= employee.contract_id.sudo()
        return versions.exists()

    @api.model
    def _resolve_current_wage(self, employee):
        versions = self._resolve_target_versions(employee)
        for ver in versions.sorted(key=lambda v: v.id, reverse=True):
            if getattr(ver, 'wage', 0.0):
                return round_half_up_wage(ver.wage)
        if hasattr(employee, '_get_employee_current_wage'):
            return round_half_up_wage(employee._get_employee_current_wage(employee))
        return round_half_up_wage(getattr(employee, 'wage', 0.0))

    @api.onchange('new_wage')
    def _onchange_new_wage_round(self):
        if self.new_wage not in (None, False):
            self.new_wage = round_half_up_wage(self.new_wage)

    @api.model
    def default_get(self, fields_list):
        self._check_hr_wage_access()
        res = super().default_get(fields_list)
        ctx = self.env.context
        emp_id = res.get('employee_id') or ctx.get('default_employee_id')
        if not emp_id and ctx.get('active_model') == 'hr.version' and ctx.get('active_id'):
            ver = self.env['hr.version'].sudo().browse(ctx['active_id'])
            emp_id = ver.employee_id.id if ver.exists() and ver.employee_id else False
        elif not emp_id and ctx.get('active_model') == 'hr.employee' and ctx.get('active_id'):
            emp_id = ctx['active_id']
        if emp_id:
            emp = self.env['hr.employee'].sudo().browse(emp_id)
            if emp.exists():
                res['employee_id'] = emp.id
                res['current_wage'] = self._resolve_current_wage(emp)
        return res

    def action_submit(self):
        """Validate inputs, record permanent Wage History, close prior period, and update hr.version."""
        self.ensure_one()
        self._check_hr_wage_access()

        emp = self.employee_id.sudo()
        if not emp.exists():
            raise ValidationError(_("Employee record could not be found."))

        old_wage = round_half_up_wage(self._resolve_current_wage(emp))
        new_wage = round_half_up_wage(self.new_wage)

        if new_wage <= 0.0:
            raise ValidationError(_("New Salary must be greater than zero."))
        if float_compare(new_wage, old_wage, precision_digits=0) == 0:
            raise ValidationError(
                _("New Salary (%.0f) must be different from the employee's current wage (%.0f).")
                % (new_wage, old_wage)
            )
        if not self.attachment:
            raise ValidationError(_("Supporting Attachment is mandatory for salary changes."))
        if not self.effective_date:
            raise ValidationError(_("Effective Date is mandatory for salary changes."))

        # 1 & 2 & 3. Validate effective date, close previous Wage History period, and insert new history row
        self.env['hr.wage.history']._record_wage_change(
            employee=emp,
            old_wage=old_wage,
            new_wage=new_wage,
            start_date=self.effective_date,
            attachment=self.attachment,
            attachment_filename=self.attachment_filename,
            source_type='manual_wizard',
            reason=self.reason or _('Manual Salary Change'),
        )

        # 4 & 5. Update hr.version current wage inside the same database transaction
        target_versions = self._resolve_target_versions(emp)
        if not target_versions:
            raise ValidationError(_("No hr.version record found for employee %s.") % emp.name)

        v_vals = {'wage': new_wage}
        if 'salary' in self.env['hr.version']._fields:
            v_vals['salary'] = new_wage
        target_versions.with_context(
            wage_history_approved=True,
            skip_job_history=True,
        ).write(v_vals)

        if hasattr(emp, 'message_post'):
            emp.message_post(
                body=_(
                    "Salary updated via Salary Change Wizard from <b>%(old).0f</b> to <b>%(new).0f</b> "
                    "(Effective Date: %(eff)s) by %(user)s."
                ) % {
                    'old': old_wage,
                    'new': new_wage,
                    'eff': self.effective_date,
                    'user': self.env.user.name,
                }
            )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Salary Updated'),
                'message': _('Wage updated from %.0f to %.0f and recorded in Wage History.') % (old_wage, new_wage),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }
