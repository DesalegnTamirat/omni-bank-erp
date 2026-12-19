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

    resl_low_min_months = fields.Integer(
        string="Shorter term: months of service needed",
        config_parameter='resl.low_min_months', default=3,
        help="Continuous months of service from which an employee may request a loan "
             "(default 3). Below this the employee cannot apply at all.")
    resl_low_multiplier = fields.Integer(
        string="Shorter term: multiplier (months)",
        config_parameter='resl.low_multiplier', default=3,
        help="Eligible amount = basic salary x this number, and it is also the repayment "
             "term in months, for employees with the service above but below the longer "
             "term's service (default 3, i.e. x3).")
    resl_high_min_months = fields.Integer(
        string="Longer term: months of service needed",
        config_parameter='resl.high_min_months', default=6,
        help="Continuous months of service from which the longer term applies "
             "(default 6). From then on the shorter term is no longer available.")
    resl_high_multiplier = fields.Integer(
        string="Longer term: multiplier (months)",
        config_parameter='resl.high_multiplier', default=6,
        help="Eligible amount = basic salary x this number, and it is also the repayment "
             "term in months, for employees with the longer term's service (default 6, i.e. x6).")

    def set_values(self):
        for rec in self:
            if min(rec.resl_low_min_months, rec.resl_high_min_months,
                   rec.resl_low_multiplier, rec.resl_high_multiplier) < 1:
                raise ValidationError(_("Months of service and multipliers must be at least 1."))
            if rec.resl_high_min_months <= rec.resl_low_min_months:
                raise ValidationError(_(
                    "The longer term must need more months of service than the shorter term."))
            if rec.resl_high_multiplier <= rec.resl_low_multiplier:
                raise ValidationError(_("The longer multiplier must be bigger than the shorter one."))
            if rec.resl_max_guarantors < 1:
                raise ValidationError(_("Number of guarantors must be at least 1."))
            if rec.resl_max_guarantees_per_guarantor < 1:
                raise ValidationError(_("Requests one employee can guarantee must be at least 1."))
        return super().set_values()
