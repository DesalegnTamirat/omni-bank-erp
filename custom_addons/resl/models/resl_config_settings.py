# -*- coding: utf-8 -*-
from odoo import fields, models, _
from odoo.exceptions import ValidationError


class ReslConfigSettings(models.TransientModel):
    """Configuration > Settings: rules an administrator can change."""
    _inherit = 'res.config.settings'

    resl_max_guarantors = fields.Integer(
        string="Number of guarantors",
        config_parameter='resl.max_guarantors', default=2,
        help="The most guarantors one loan request can have (default 2). A single "
             "guarantor is still enough when his / her salary covers the borrower; "
             "more are asked for only while the salaries selected so far do not.")

    resl_max_guarantees_per_guarantor = fields.Integer(
        string="Requests one employee can guarantee",
        config_parameter='resl.max_guarantees_per_guarantor', default=2,
        help="How many borrowers one employee can guarantee at the same time "
             "(default 2). An employee who already guarantees this many approved "
             "loans cannot be chosen as a guarantor again.")

    def set_values(self):
        for rec in self:
            if rec.resl_max_guarantors < 1:
                raise ValidationError(_("Number of guarantors must be at least 1."))
            if rec.resl_max_guarantees_per_guarantor < 1:
                raise ValidationError(_("Requests one employee can guarantee must be at least 1."))
        return super().set_values()
