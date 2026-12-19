# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.exceptions import UserError
from ..models.t2_appraisal import detect_period_type
from .scorecard_history_helper import (
    ACCEPTED_SCORECARD_STATES,
    check_populate_role,
    get_eligibility_rules,
    get_employee_hire_date,
    get_h1_context_for_fiscal_year,
    get_h1_status_map,
    is_employee_eligible_for_period,
)


def is_eligible_for_period(employee, period_start, period_end, rules=None):
    """Backward-compatible wrapper delegating to centralized eligibility configuration."""
    return is_employee_eligible_for_period(
        employee.env, employee, period_start, period_end, rules=rules
    )


class PopulateCorporateScorecardWizard(models.TransientModel):
    _name = 'populate.corporate.scorecard.wizard'
    _description = 'Populate Corporate Scorecard Wizard'

    fiscal_year_id = fields.Many2one(
        'performance.fiscal.year', string='Fiscal Year', required=True,
    )
    appraisal_period_id = fields.Many2one(
        'appraisal.period', string='Appraisal Period', required=True,
    )

    def action_populate(self):
        self.ensure_one()
        check_populate_role(self.env, 'tier1')

        fyl = self.fiscal_year_id.line_ids.filtered(
            lambda l: l.appraisal_period == self.appraisal_period_id
        )[:1]
        if not fyl:
            raise UserError(
                'No Fiscal Year Line found for the selected Fiscal Year and Appraisal Period.'
            )

        root_objectives = self.env['performance.objective'].search([
            ('parent_objective_id', '=', False),
            ('active', '=', True),
        ])
        if not root_objectives:
            raise UserError('No active Corporate-level (Tier 1) Objectives found. Configure them first.')

        # Verify active measures sum to 100%
        active_measures = root_objectives.mapped('measure_ids').filtered(lambda m: m.active)
        total_weight = sum(active_measures.mapped('weight'))
        if round(total_weight, 2) != 100.0:
            raise UserError(
                f"Corporate Objectives do not have 100% total weight (currently {round(total_weight, 2)}%). "
                "Please adjust the Corporate Measures so they total exactly 100% before populating."
            )

        employees = root_objectives.mapped('employee_id')
        if len(employees) != 1:
            raise UserError(
                'Expected exactly one employee owning Corporate-level Objectives, '
                'found %d. Please check your Configuration.' % len(employees)
            )
        employee = employees[0]

        # Check configured minimum service & probation eligibility rules
        rules = get_eligibility_rules(self.env)
        if not is_employee_eligible_for_period(self.env, employee, fyl.date_start, fyl.date_end, rules=rules):
            min_m = rules['min_service_months']
            raise UserError(
                f"The executive '{employee.name}' does not meet the configured eligibility requirements "
                f"(minimum {min_m} month(s) service / probation completion) "
                f"for the period ending {fyl.date_end}."
            )

        period_type = detect_period_type(
            period_rec=self.appraisal_period_id,
            start_date=fyl.date_start,
            end_date=fyl.date_end,
            fiscal_year=self.fiscal_year_id,
        )
        if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
            h1_periods, h1_start, h1_end = get_h1_context_for_fiscal_year(self.fiscal_year_id)
            h1_sc_status_map = get_h1_status_map(
                self.env, 'corporate.scorecard', self.fiscal_year_id, h1_periods, ACCEPTED_SCORECARD_STATES
            )
            if employee.id in h1_sc_status_map:
                if not h1_sc_status_map[employee.id]:
                    raise UserError(
                        f"Executive '{employee.name}' has not accepted the H1 Corporate Scorecard for Fiscal Year '{self.fiscal_year_id.name}'. "
                        f"An accepted H1 Corporate Scorecard is required before generating H2."
                    )
            elif h1_start and h1_end and is_employee_eligible_for_period(self.env, employee, h1_start, h1_end, rules=rules):
                raise UserError(
                    f"Executive '{employee.name}' was eligible in H1 but does not have an accepted H1 Corporate Scorecard for Fiscal Year '{self.fiscal_year_id.name}'. "
                    f"An accepted H1 Corporate Scorecard is required before generating H2."
                )

        existing = self.env['corporate.scorecard'].sudo().search([
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
        ], limit=1)

        if existing:
            if existing.state != 'draft':
                raise UserError(
                    'A Corporate Scorecard already exists for this Fiscal Year and '
                    'Appraisal Period, and it is no longer in Draft (current status: '
                    '%s). It cannot be regenerated.' % dict(
                        existing._fields['state'].selection
                    ).get(existing.state, existing.state)
                )
            existing.unlink()

        scorecard = self.env['corporate.scorecard'].sudo().create({
            'name': 'Corporate Scorecard Plan %s %s' % (self.fiscal_year_id.name, self.appraisal_period_id.name),
            'fiscal_year_id': self.fiscal_year_id.id,
            'appraisal_period_id': self.appraisal_period_id.id,
            'employee_id': employee.id,
            'date_start': fyl.date_start,
            'date_end': fyl.date_end,
        })

        scorecard.action_populate_lines()

        if round(scorecard.total_weight, 2) != 100.0:
            scorecard.unlink()
            raise UserError(
                f"Corporate Scorecard generation restricted: Total weight is {round(scorecard.total_weight, 2)}% "
                "(must be exactly 100%). Please check Corporate Measures."
            )

        return {
            'type': 'ir.actions.act_window',
            'res_model': 'corporate.scorecard',
            'view_mode': 'form',
            'res_id': scorecard.id,
        }