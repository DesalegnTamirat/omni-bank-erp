# -*- coding: utf-8 -*-
import logging

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class HrActingPolicy(models.Model):
    """HR Configuration Policy for Acting & Delegation Allowance Rates and Payroll Cycle."""

    _name = 'hr.acting.policy'
    _description = 'Acting & Delegation Allowance Policy'
    _inherit = ['mail.thread']

    name = fields.Char(
        string='Policy Name',
        required=True,
        default='Acting & Delegation Allowance Policy',
        tracking=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        tracking=True,
    )
    acting_first_month_rate = fields.Float(
        string='Month 1 Rate',
        default=0.00,
        tracking=True,
        help='Fraction of allowance basis paid in Acting Month 1 (e.g., 0.00 = 0%).',
    )
    acting_second_month_rate = fields.Float(
        string='Month 2 Rate',
        default=0.25,
        tracking=True,
        help='Fraction of allowance basis paid in Acting Month 2 (e.g., 0.25 = 25%).',
    )
    acting_third_month_rate = fields.Float(
        string='Month 3 Rate',
        default=0.25,
        tracking=True,
        help='Fraction of allowance basis paid in Acting Month 3 (e.g., 0.25 = 25%).',
    )
    acting_fourth_month_rate = fields.Float(
        string='Month 4+ Rate',
        default=0.50,
        tracking=True,
        help='Fraction of allowance basis paid from Acting Month 4 onward (e.g., 0.50 = 50%).',
    )
    acting_payroll_payment_day = fields.Integer(
        string='Monthly Payroll Payment Day',
        default=23,
        required=True,
        tracking=True,
        help='Day of month when salary and acting allowance are paid (default: 23).',
    )
    acting_standard_month_days = fields.Float(
        string='Standard Monthly Day Count',
        default=30.0,
        required=True,
        tracking=True,
        help='Monthly divisor for daily allowance calculation (default: 30 days).',
    )
    acting_payroll_cutoff_mode = fields.Selection(
        [
            ('calendar_month', 'Calendar Month (1st to Month-End, Paid on Payment Day)'),
            ('payment_cycle', 'Payment Cutoff Cycle (Day After Previous Payment Day to Payment Day)'),
        ],
        string='Payroll Coverage Period Mode',
        default='calendar_month',
        required=True,
        tracking=True,
        help='Used when no explicit Payroll Period record exists for a coverage month.',
    )
    active = fields.Boolean(string='Active', default=True)

    _unique_company_id = models.Constraint(
        'unique(company_id)',
        'Only one Acting & Delegation Policy can exist per company.',
    )

    @api.constrains(
        'acting_first_month_rate',
        'acting_second_month_rate',
        'acting_third_month_rate',
        'acting_fourth_month_rate',
        'acting_payroll_payment_day',
        'acting_standard_month_days',
    )
    def _check_policy_values(self):
        for rec in self:
            for label, val in (
                (_('Month 1 Rate'), rec.acting_first_month_rate),
                (_('Month 2 Rate'), rec.acting_second_month_rate),
                (_('Month 3 Rate'), rec.acting_third_month_rate),
                (_('Month 4+ Rate'), rec.acting_fourth_month_rate),
            ):
                if val < 0.0 or val > 1.0:
                    raise ValidationError(_("%s must be between 0%% and 100%%.") % label)
            if rec.acting_payroll_payment_day < 1 or rec.acting_payroll_payment_day > 31:
                raise ValidationError(_("Monthly Payroll Payment Day must be between 1 and 31."))
            if rec.acting_standard_month_days <= 0:
                raise ValidationError(_("Standard Monthly Day Count must be greater than zero."))

    def _sync_to_company(self):
        for rec in self:
            if not rec.company_id:
                continue
            rec.company_id.sudo().with_context(_skip_acting_policy_sync=True).write({
                'acting_first_month_rate': rec.acting_first_month_rate,
                'acting_second_month_rate': rec.acting_second_month_rate,
                'acting_third_month_rate': rec.acting_third_month_rate,
                'acting_fourth_month_rate': rec.acting_fourth_month_rate,
                'acting_payroll_payment_day': rec.acting_payroll_payment_day,
                'acting_standard_month_days': rec.acting_standard_month_days,
                'acting_payroll_cutoff_mode': rec.acting_payroll_cutoff_mode,
            })

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if not self.env.context.get('_skip_acting_policy_sync'):
            records._sync_to_company()
        return records

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('_skip_acting_policy_sync'):
            self._sync_to_company()
        return res

    @api.model
    def _initial_company_values(self, company):
        r1 = float(company.acting_first_month_rate or 0.0)
        r2 = float(company.acting_second_month_rate or 0.25)
        r3 = float(company.acting_third_month_rate or 0.25)
        r4 = float(company.acting_fourth_month_rate or 0.50)
        # If an existing server database had all Month 2-4+ rates left at 0.0/NULL
        # before policy configuration was initialized, seed standard bank defaults.
        if r2 == 0.0 and r3 == 0.0 and r4 == 0.0:
            r2, r3, r4 = 0.25, 0.25, 0.50
        pay_day = int(company.acting_payroll_payment_day or 0) or 23
        std_days = float(company.acting_standard_month_days or 0.0) or 30.0
        cutoff_mode = company.acting_payroll_cutoff_mode or 'calendar_month'
        return {
            'name': 'Acting & Delegation Allowance Policy',
            'company_id': company.id,
            'acting_first_month_rate': r1,
            'acting_second_month_rate': r2,
            'acting_third_month_rate': r3,
            'acting_fourth_month_rate': r4,
            'acting_payroll_payment_day': pay_day,
            'acting_standard_month_days': std_days,
            'acting_payroll_cutoff_mode': cutoff_mode,
        }

    def _register_hook(self):
        res = super()._register_hook()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_acting_policy_init'))")
                if not self.env.cr.fetchone()[0]:
                    return res
                for company in self.env['res.company'].sudo().search([]):
                    existing = self.sudo().search([('company_id', '=', company.id)], limit=1)
                    if not existing:
                        self.sudo().create(self._initial_company_values(company))
        except Exception as e:
            _logger.debug("Could not initialize hr.acting.policy: %s", e)
        return res

    @api.model
    def get_policy(self, company=None):
        """Return active policy record for the company, seeding defaults if missing."""
        target_company = company or self.env.company
        policy = self.sudo().search([
            ('company_id', '=', target_company.id),
            ('active', '=', True),
        ], limit=1)
        if not policy:
            policy = self.sudo().search([('company_id', '=', target_company.id)], limit=1)
        if not policy:
            policy = self.sudo().create(self._initial_company_values(target_company))
        return policy

    @api.model
    def action_open_policy(self):
        """Open the active company's Acting & Delegation Allowance Policy form."""
        policy = self.get_policy()
        return {
            'name': _('Acting & Delegation Policy'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.acting.policy',
            'res_id': policy.id,
            'view_mode': 'form',
            'target': 'current',
        }
