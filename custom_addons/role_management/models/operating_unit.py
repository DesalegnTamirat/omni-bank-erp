# -*- coding: utf-8 -*-
from odoo import models


class OperatingUnit(models.Model):
    _inherit = 'operating.unit'

    def write(self, vals):
        res = super().write(vals)
        if not (self.env.context.get('install_mode') or self.env.context.get('auto_role_sync')):
            if {'manager_id', 'active'} & set(vals):
                self.env['hr.auto.role.rule']._trigger_sync('operating_unit')
        return res
