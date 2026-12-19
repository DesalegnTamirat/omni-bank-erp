# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class PerformanceEligibilityConfig(models.Model):
    _name = 'performance.eligibility.config'
    _description = 'Scorecard Eligibility Configuration'
    _order = 'active desc, id asc'

    name = fields.Char(
        string='Policy Name',
        required=True,
        default='Default Scorecard Eligibility Rule',
    )
    active = fields.Boolean(
        string='Active',
        default=True,
    )
    enforce_min_service = fields.Boolean(
        string='Enforce Minimum Service Requirement',
        default=True,
        help='If enabled, employees must complete at least Minimum Service Duration (Months) to be eligible for a scorecard.',
    )
    min_service_months = fields.Integer(
        string='Minimum Service Duration (Months)',
        default=3,
        required=True,
        help='Minimum months of service (or equivalent 30-day months in the position during the period) required for scorecard eligibility.',
    )
    exclude_probation = fields.Boolean(
        string='Exclude Employees in Probation Period',
        default=True,
        help='If enabled, employees whose probation end date falls after the selected cutoff date are excluded.',
    )
    probation_cutoff = fields.Selection(
        selection=[
            ('period_end', 'End of Appraisal Period'),
            ('period_start', 'Start of Appraisal Period'),
            ('today', 'Current Date'),
        ],
        string='Probation Completion Cutoff',
        default='period_end',
        required=True,
        help='Reference date by which an employee must have completed their probation period.',
    )
    fallback_probation_months = fields.Integer(
        string='Fallback Probation Period (Months)',
        default=0,
        help='Used only when Probation End Date is empty on the Employee record. Set to 0 to rely solely on Employee Probation End Date.',
    )
    require_h1_accepted_for_h2 = fields.Boolean(
        string='Require Accepted H1 for H2 Generation',
        default=True,
        help='If enabled, employees eligible in H1 must have an accepted H1 Scorecard/Appraisal before generating H2.',
    )
    notes = fields.Text(
        string='Policy Notes',
        help='Optional notes documenting HR / PMS eligibility policy.',
    )

    @api.constrains('min_service_months', 'fallback_probation_months')
    def _check_non_negative_months(self):
        for rec in self:
            if rec.min_service_months < 0:
                raise ValidationError(_("Minimum Service Duration (Months) cannot be negative."))
            if rec.fallback_probation_months < 0:
                raise ValidationError(_("Fallback Probation Period (Months) cannot be negative."))

    @api.constrains('active')
    def _check_single_active_rule(self):
        for rec in self.filtered('active'):
            other = self.search([('id', '!=', rec.id), ('active', '=', True)], limit=1)
            if other:
                raise ValidationError(
                    _("Only one active Scorecard Eligibility Rule is allowed at a time ('%s' is already active). "
                      "Please update or archive it first.") % other.name
                )

    def _check_admin_access(self):
        if self.env.su:
            return
        if not (self.env.is_admin() or self.env.user.has_group('performance_management.group_performance_admin')):
            raise UserError(_("Only Administrators can configure or modify Scorecard Eligibility Rules."))

    @api.model_create_multi
    def create(self, vals_list):
        self._check_admin_access()
        return super().create(vals_list)

    def write(self, vals):
        self._check_admin_access()
        return super().write(vals)

    def unlink(self):
        self._check_admin_access()
        return super().unlink()
