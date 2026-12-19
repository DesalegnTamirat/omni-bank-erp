# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    ldaps = fields.One2many(
        'res.company.ldap',
        'company',
        string='LDAP Parameters',
        copy=True,
        groups='base.group_system',
    )

    acting_first_month_rate = fields.Float(
        string='Acting Allowance Month 1 Rate',
        default=0.00,
        help='Allowance rate for acting month 1 (e.g., 0.00 for 0%).',
    )
    acting_second_month_rate = fields.Float(
        string='Acting Allowance Month 2 Rate',
        default=0.25,
        help='Allowance rate for acting month 2 (e.g., 0.25 for 25%).',
    )
    acting_third_month_rate = fields.Float(
        string='Acting Allowance Month 3 Rate',
        default=0.25,
        help='Allowance rate for acting month 3 (e.g., 0.25 for 25%).',
    )
    acting_fourth_month_rate = fields.Float(
        string='Acting Allowance Month 4+ Rate',
        default=0.50,
        help='Allowance rate from acting month 4 onward (e.g., 0.50 for 50%).',
    )
    acting_payroll_payment_day = fields.Integer(
        string='Payroll Payment Day',
        default=23,
        help='Monthly salary payment day (e.g., 23 for the 23rd of each month).',
    )
    acting_standard_month_days = fields.Float(
        string='Payroll Standard Days / Month',
        default=30.0,
        help='Standard number of days per payroll month used to derive the daily acting allowance.',
    )
    acting_payroll_cutoff_mode = fields.Selection(
        [
            ('calendar_month', 'Calendar Month (1st to Month-End, Paid on Payment Day)'),
            ('payment_cycle', 'Payment Cutoff Cycle (Day After Previous Payment Day to Payment Day)'),
        ],
        string='Acting Payroll Coverage Mode',
        default='calendar_month',
        help='Defines fallback payroll coverage boundaries when no explicit hr.payroll.period record exists.',
    )
