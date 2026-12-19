# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.exceptions import UserError
from ..models.t2_appraisal import detect_period_type, get_line_max_score, get_target_for_period
from .scorecard_history_helper import (
    ACCEPTED_APPRAISAL_STATES,
    ACCEPTED_SCORECARD_STATES,
    build_employee_info_map,
    check_populate_role,
    get_eligibility_rules,
    get_h1_context_for_fiscal_year,
    get_h1_status_map,
    resolve_employees_period_eligibility,
)


class PopulateT2AppraisalWizard(models.TransientModel):
    _name = 'populate.t2.appraisal.wizard'
    _description = 'Populate Tier 2 Appraisal Wizard'

    fiscal_year_id = fields.Many2one(
        'performance.fiscal.year', string='Fiscal Year', required=True,
    )
    appraisal_period_id = fields.Many2one(
        'appraisal.period', string='Appraisal Period', required=True,
    )

    def action_populate(self):
        self.ensure_one()
        check_populate_role(self.env, 'tier2')

        fyl = self.fiscal_year_id.line_ids.filtered(
            lambda l: l.appraisal_period == self.appraisal_period_id
        )[:1]
        if not fyl:
            raise UserError(
                'No Fiscal Year Line found for the selected Fiscal Year and Appraisal Period.'
            )

        scorecards = self.env['t2.scorecard'].search([
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
            ('start_date', '=', fyl.date_start),
            ('state', 'in', ('accepted', 'auto_accepted', 'confirmed', 'appraisal_started')),
        ])

        if not scorecards:
            scorecards = self.env['t2.scorecard'].search([
                ('fiscal_year_id', '=', self.fiscal_year_id.id),
                ('appraisal_period_id', '=', self.appraisal_period_id.id),
                ('state', 'in', ('accepted', 'auto_accepted', 'confirmed', 'appraisal_started')),
            ])

        if not scorecards:
            raise UserError(
                'No accepted Tier 2 Scorecards found for the selected Fiscal Year and Appraisal Period.'
            )

        rules = get_eligibility_rules(self.env)
        period_type = detect_period_type(
            period_rec=self.appraisal_period_id,
            start_date=fyl.date_start,
            end_date=fyl.date_end,
            fiscal_year=self.fiscal_year_id,
        )
        if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
            h1_periods, h1_start, h1_end = get_h1_context_for_fiscal_year(self.fiscal_year_id)
            h1_sc_status_map = get_h1_status_map(
                self.env, 't2.scorecard', self.fiscal_year_id, h1_periods, ACCEPTED_SCORECARD_STATES
            )
            h1_app_status_map = get_h1_status_map(
                self.env, 't2.appraisal', self.fiscal_year_id, h1_periods, ACCEPTED_APPRAISAL_STATES
            )

            missing_h1_emps = scorecards.mapped('employee_id').filtered(
                lambda e: e.id not in h1_sc_status_map and e.id not in h1_app_status_map
            )
            h1_history_map = {}
            if missing_h1_emps and h1_start and h1_end:
                h1_info_map = build_employee_info_map(self.env, missing_h1_emps)
                h1_history_map = resolve_employees_period_eligibility(
                    self.env, missing_h1_emps.ids, h1_start, h1_end, h1_info_map, rules=rules
                )

            manager_title_keywords = ('manager', 'director', 'chief', 'head', 'supervisor', 'president')
            Job = self.env['hr.job'].sudo()
            ou_manager_job_ids = set(
                self.env['operating.unit'].sudo().search([('manager_id', '!=', False)]).mapped('manager_id.job_id').ids
            )

            def _is_t2_sc_eligible_for_h2_appraisal(sc):
                eid = sc.employee_id.id
                if eid in h1_sc_status_map or eid in h1_app_status_map:
                    return bool(h1_sc_status_map.get(eid) and h1_app_status_map.get(eid))
                if not (h1_start and h1_end):
                    return True
                h1_res = h1_history_map.get(eid)
                if h1_res and h1_res['eligible']:
                    h1_job_id = h1_res['job_id']
                    if h1_res['has_history'] and h1_job_id and sc.employee_id.sudo().job_id and h1_job_id != sc.employee_id.sudo().job_id.id:
                        dom_job_name = (Job.browse(h1_job_id).name or '').lower()
                        if h1_job_id not in ou_manager_job_ids and not any(k in dom_job_name for k in manager_title_keywords):
                            return True
                    return False
                return True

            scorecards = scorecards.filtered(_is_t2_sc_eligible_for_h2_appraisal)
            if not scorecards:
                raise UserError(
                    f"No eligible Tier 2 Scorecards found for H2 Appraisal in Fiscal Year '{self.fiscal_year_id.name}'. "
                    f"Managers who were eligible in H1 must have an accepted H1 Scorecard and H1 Appraisal, plus an accepted H2 Scorecard."
                )

        created_appraisals = self.env['t2.appraisal']

        for scorecard in scorecards:
            existing = self.env['t2.appraisal'].sudo().search([
                ('scorecard_id', '=', scorecard.id),
            ], limit=1)

            if existing:
                if existing.state != 'draft':
                    continue
                existing.unlink()

            scorecard.sudo().write({'state': 'appraisal_started'})

            unit_name = scorecard.operating_unit_id.name if scorecard.operating_unit_id else scorecard.employee_id.name
            appraisal_name = '%s Appraisal %s %s' % (
                unit_name, self.fiscal_year_id.name, self.appraisal_period_id.name
            )

            appraisal = self.env['t2.appraisal'].sudo().create({
                'name': appraisal_name,
                'scorecard_id': scorecard.id,
                'planning_name': scorecard.planning_name,
                'fiscal_year_id': self.fiscal_year_id.id,
                'appraisal_period_id': self.appraisal_period_id.id,
                'company_id': scorecard.company_id.id if scorecard.company_id else False,
                'employee_id': scorecard.employee_id.id,
                'operating_unit_id': scorecard.operating_unit_id.id if scorecard.operating_unit_id else False,
                'department_id': scorecard.department_id.id if scorecard.department_id else False,
                'job_id': scorecard.job_id.id if scorecard.job_id else (scorecard.employee_id.sudo().job_id.id if scorecard.employee_id and scorecard.employee_id.sudo().job_id else False),
                'start_date': fyl.date_start,
                'end_date': fyl.date_end,
                'appraisal_date': fields.Date.context_today(self),
                'manager_id': (
                    scorecard.manager_id.id if scorecard.manager_id else (
                        (scorecard.operating_unit_id.parent_unit.manager_id.id if scorecard.operating_unit_id and scorecard.operating_unit_id.work_unit_type in ('branch', 'sub_branch', 'service_center') and scorecard.operating_unit_id.parent_unit and scorecard.operating_unit_id.parent_unit.manager_id else False)
                        or (scorecard.employee_id.sudo().planning_parent_id.id if hasattr(scorecard.employee_id.sudo(), 'planning_parent_id') and scorecard.employee_id.sudo().planning_parent_id else False)
                        or (scorecard.employee_id.sudo().parent_id.id if scorecard.employee_id.sudo().parent_id else False)
                        or (scorecard.employee_id.sudo().coach_id.id if scorecard.employee_id.sudo().coach_id else False)
                    )
                ),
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
                    'planned_weight': sc_line.weight,
                    'weight': sc_line.weight,
                    'target': target_val,
                    'appraisal_criteria': sc_line.target_description or '',
                    'maximum_score': get_line_max_score(sc_line.weight, measure=sc_line.measure_id),
                    'appraised': 'yes',
                    'uploaded_value': 0.0,
                })

            if lines_vals:
                self.env['t2.appraisal.line'].sudo().create(lines_vals)

            created_appraisals |= appraisal

        if not created_appraisals:
            raise UserError('No new Tier 2 Appraisals were created — they may already be locked/processed.')

        return {
            'name': 'Populated Tier 2 Appraisals',
            'type': 'ir.actions.act_window',
            'res_model': 't2.appraisal',
            'view_mode': 'list,kanban,form',
            'domain': [('id', 'in', created_appraisals.ids)],
        }
