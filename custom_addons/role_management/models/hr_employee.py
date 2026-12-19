# -*- coding: utf-8 -*-
from odoo import api, models

_TRIGGER_FIELDS = {
    'coach_id', 'user_id', 'active',
    'department_id', 'job_id', 'parent_id',
    'default_operating_unit_id', 'operating_unit_id',
    'job_grade', 'grade_id',
}


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        if not (self.env.context.get('install_mode') or self.env.context.get('auto_role_sync')):
            if any(_TRIGGER_FIELDS & set(v) for v in vals_list):
                self.env['hr.auto.role.rule']._trigger_sync('employee')
        return employees

    def write(self, vals):
        res = super().write(vals)
        if not (self.env.context.get('install_mode') or self.env.context.get('auto_role_sync')):
            if _TRIGGER_FIELDS & set(vals):
                self.env['hr.auto.role.rule']._trigger_sync('employee')
        return res

    def unlink(self):
        res = super().unlink()
        if not (self.env.context.get('install_mode') or self.env.context.get('auto_role_sync')):
            self.env['hr.auto.role.rule']._trigger_sync('employee')
        return res

    def _role_get_identification(self):
        """Return employee identification code (identification_id / custom alias / barcode)."""
        self.ensure_one()
        emp = self.sudo()
        return (
            getattr(emp, 'identification_id', False)
            or getattr(emp, 'employee_identification', False)
            or getattr(emp, 'barcode', False)
            or ''
        )

    def _role_get_operating_unit(self):
        """Return employee operating unit across standard HR OU field variants."""
        self.ensure_one()
        emp = self.sudo()
        ou = (
            getattr(emp, 'default_operating_unit_id', False)
            or getattr(emp, 'operating_unit_id', False)
        )
        if not ou and emp.user_id:
            ou = getattr(emp.user_id.sudo(), 'default_operating_unit_id', False)
        return ou

    def _role_extract_details(self):
        """Return a dict of key employee/user details for Role Management forms and wizards."""
        self.ensure_one()
        emp = self.sudo()
        return {
            'identification': emp._role_get_identification(),
            'operating_unit': emp._role_get_operating_unit(),
            'job': emp.job_id,
            'department': emp.department_id,
            'work_email': emp.work_email or '',
            'user': emp.user_id,
        }
