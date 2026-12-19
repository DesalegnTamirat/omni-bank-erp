# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.exceptions import UserError
from ..models.t2_appraisal import detect_period_type, get_line_max_score, get_target_for_period
from .scorecard_history_helper import (
    ACCEPTED_APPRAISAL_STATES,
    ACCEPTED_SCORECARD_STATES,
    check_populate_role,
    get_eligibility_rules,
    get_h1_context_for_fiscal_year,
    get_h1_status_map,
    is_employee_eligible_for_period,
)


class PopulateCorporateAppraisalWizard(models.TransientModel):
    _name = 'populate.corporate.appraisal.wizard'
    _description = 'Populate Corporate Appraisal Wizard'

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

        scorecard = self.env['corporate.scorecard'].search([
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
        ], limit=1)

        if not scorecard:
            raise UserError(
                'No Corporate Scorecard found for the selected Fiscal Year and Appraisal Period.'
            )

        if scorecard.state not in ('accepted', 'confirmed', 'appraisal_started', 'completed'):
            raise UserError(
                'Only accepted Corporate Scorecards can be populated into Appraisal. '
                'The current status of this scorecard is "%s".' % dict(
                    scorecard._fields['state'].selection
                ).get(scorecard.state, scorecard.state)
            )

        rules = get_eligibility_rules(self.env)
        period_type = detect_period_type(
            period_rec=self.appraisal_period_id or scorecard.appraisal_period_id,
            start_date=fyl.date_start,
            end_date=fyl.date_end,
            fiscal_year=self.fiscal_year_id,
        )
        if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
            h1_periods, h1_start, h1_end = get_h1_context_for_fiscal_year(self.fiscal_year_id)
            h1_sc_status_map = get_h1_status_map(
                self.env, 'corporate.scorecard', self.fiscal_year_id, h1_periods, ACCEPTED_SCORECARD_STATES
            )
            h1_app_status_map = get_h1_status_map(
                self.env, 'corporate.appraisal', self.fiscal_year_id, h1_periods, ACCEPTED_APPRAISAL_STATES
            )
            eid = scorecard.employee_id.id
            if eid in h1_sc_status_map or eid in h1_app_status_map:
                if not (h1_sc_status_map.get(eid) and h1_app_status_map.get(eid)):
                    raise UserError(
                        f"Executive '{scorecard.employee_id.name}' must have both an accepted H1 Corporate Scorecard "
                        f"and an accepted H1 Corporate Appraisal before an H2 Corporate Appraisal can be generated."
                    )
            elif h1_start and h1_end and is_employee_eligible_for_period(self.env, scorecard.employee_id, h1_start, h1_end, rules=rules):
                raise UserError(
                    f"Executive '{scorecard.employee_id.name}' was eligible in H1 and must have an accepted H1 Corporate Scorecard "
                    f"and H1 Corporate Appraisal before an H2 Corporate Appraisal can be generated."
                )

        existing = self.env['corporate.appraisal'].sudo().search([
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
        ], limit=1)

        if existing:
            if existing.state != 'draft':
                raise UserError(
                    'A Corporate Appraisal already exists for this Fiscal Year and '
                    'Appraisal Period, and it is no longer in Draft (current status: %s).' % dict(
                        existing._fields['state'].selection
                    ).get(existing.state, existing.state)
                )
            existing.unlink()

        # Update scorecard state to appraisal_started so it won't be deleted on subsequent scorecard populate runs
        scorecard.sudo().write({'state': 'appraisal_started'})

        appraisal = self.env['corporate.appraisal'].sudo().create({
            'name': 'Corporate Appraisal %s %s' % (self.fiscal_year_id.name, self.appraisal_period_id.name),
            'scorecard_id': scorecard.id,
            'fiscal_year_id': self.fiscal_year_id.id,
            'appraisal_period_id': self.appraisal_period_id.id,
            'company_id': scorecard.company_id.id,
            'employee_id': scorecard.employee_id.id,
            'operating_unit_id': self.env['performance.objective'].search(
                [('employee_id', '=', scorecard.employee_id.id)], limit=1
            ).employee_operating_unit_id.id or False,
            'job_id': scorecard.employee_id.sudo().job_id.id if scorecard.employee_id.sudo().job_id else False,
            'start_date': fyl.date_start,
            'end_date': fyl.date_end,
            'appraisal_date': fields.Date.context_today(self),
            'manager_id': False,
            'state': 'draft',
        })

        period_type = detect_period_type(
            period_rec=self.appraisal_period_id or scorecard.appraisal_period_id,
            start_date=fyl.date_start,
            end_date=fyl.date_end,
            fiscal_year=self.fiscal_year_id,
        )

        lines_vals = []
        for sc_line in scorecard.line_ids:
            target_val = get_target_for_period(sc_line, period_type)

            lines_vals.append({
                'appraisal_id': appraisal.id,
                'perspective_id': sc_line.perspective_id.id if sc_line.perspective_id else False,
                'objective_id': sc_line.objective_id.id if sc_line.objective_id else False,
                'measure_id': sc_line.measure_id.id if sc_line.measure_id else False,
                'weight': sc_line.weight,
                'planned_weight': sc_line.weight,
                'target': target_val,
                'appraisal_criteria': sc_line.target_description or '',
                'maximum_score': get_line_max_score(sc_line.weight, measure=sc_line.measure_id),
                'appraised': 'yes',
                'uploaded_value': 0.0,
            })

        if lines_vals:
            self.env['corporate.appraisal.line'].sudo().create(lines_vals)

        return {
            'type': 'ir.actions.act_window',
            'res_model': 'corporate.appraisal',
            'view_mode': 'form',
            'res_id': appraisal.id,
        }