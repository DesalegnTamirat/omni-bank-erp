# -*- coding: utf-8 -*-
from odoo import models, api


class HrEmployee(models.Model):
    """Succession Management extension for hr.employee.

    Monitors organizational hierarchy changes (reporting lines, coaches, user assignments)
    to trigger synchronization of the coach/manager succession role.
    """
    _inherit = 'hr.employee'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if any('parent_id' in v or 'coach_id' in v or 'user_id' in v for v in vals_list):
            self.env['res.users'].sudo()._sync_succession_manager_users()
        return records

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ('parent_id', 'coach_id', 'user_id', 'active', 'job_grade', 'grade_id', 'job_id')):
            self.env['res.users'].sudo()._sync_succession_manager_users()
        return res

    def unlink(self):
        res = super().unlink()
        self.env['res.users'].sudo()._sync_succession_manager_users()
        return res
