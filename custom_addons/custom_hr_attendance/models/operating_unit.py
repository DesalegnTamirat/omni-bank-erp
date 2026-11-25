# -*- coding: utf-8 -*-
from odoo import models, api


class OperatingUnit(models.Model):
    _inherit = 'operating.unit'

    def write(self, vals):
        sync_needed = 'manager_id' in vals
        old_managers = self.mapped('manager_id').filtered(lambda m: m.user_id) if sync_needed else self.env['hr.employee']
        res = super().write(vals)
        if sync_needed:
            new_managers = self.mapped('manager_id').filtered(lambda m: m.user_id)
            users_to_sync = (old_managers | new_managers).mapped('user_id')
            if users_to_sync:
                users_to_sync._sync_attendance_manager_groups()
        return res
