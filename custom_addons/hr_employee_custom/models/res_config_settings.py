# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ldaps = fields.One2many(
        related='company_id.ldaps',
        string='LDAP Parameters',
        readonly=False,
    )

    acting_first_month_rate = fields.Float(
        related='company_id.acting_first_month_rate',
        string='Month 1 Rate',
        readonly=False,
    )
    acting_second_month_rate = fields.Float(
        related='company_id.acting_second_month_rate',
        string='Month 2 Rate',
        readonly=False,
    )
    acting_third_month_rate = fields.Float(
        related='company_id.acting_third_month_rate',
        string='Month 3 Rate',
        readonly=False,
    )
    acting_fourth_month_rate = fields.Float(
        related='company_id.acting_fourth_month_rate',
        string='Month 4+ Rate',
        readonly=False,
    )
    acting_payroll_payment_day = fields.Integer(
        related='company_id.acting_payroll_payment_day',
        string='Payroll Payment Day',
        readonly=False,
    )
    acting_standard_month_days = fields.Float(
        related='company_id.acting_standard_month_days',
        string='Standard Month Days',
        readonly=False,
    )
    acting_payroll_cutoff_mode = fields.Selection(
        related='company_id.acting_payroll_cutoff_mode',
        string='Payroll Coverage Mode',
        readonly=False,
    )
