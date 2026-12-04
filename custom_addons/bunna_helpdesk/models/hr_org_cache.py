# -*- coding: utf-8 -*-
from odoo import api, models


class HrDepartmentOrgCache(models.Model):
    """Invalidate the cached HR/OU org lookup maps when departments change."""

    _inherit = "hr.department"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env.registry.clear_cache()
        return records

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ("name", "manager_id", "active")):
            self.env.registry.clear_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        return res


class HrJobOrgCache(models.Model):
    """Invalidate the cached HR/OU org lookup maps when job titles change."""

    _inherit = "hr.job"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env.registry.clear_cache()
        return records

    def write(self, vals):
        res = super().write(vals)
        if "name" in vals:
            self.env.registry.clear_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        return res
