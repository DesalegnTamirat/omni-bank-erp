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
    is_employee_eligible_for_period,
    resolve_employees_period_eligibility,
)


class PopulateT3AppraisalWizard(models.TransientModel):
    _name = 'populate.t3.appraisal.wizard'
    _description = 'Populate Tier 3 Appraisal Wizard'

    fiscal_year_id = fields.Many2one(
        'performance.fiscal.year', string='Fiscal Year', required=True,
    )
    appraisal_period_id = fields.Many2one(
        'appraisal.period', string='Appraisal Period', required=True,
    )

    def action_populate(self):
        self.ensure_one()
        check_populate_role(self.env, 'tier3')

        fyl = self.fiscal_year_id.line_ids.filtered(
            lambda l: l.appraisal_period == self.appraisal_period_id
        )[:1]
        if not fyl:
            raise UserError(
                'No Fiscal Year Line found for the selected Fiscal Year and Appraisal Period.'
            )

        scorecards = self.env['t3.scorecard'].search([
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
            ('start_date', '=', fyl.date_start),
            ('state', 'in', ('accepted', 'auto_accepted', 'confirmed', 'appraisal_started')),
        ])

        if not scorecards:
            scorecards = self.env['t3.scorecard'].search([
                ('fiscal_year_id', '=', self.fiscal_year_id.id),
                ('appraisal_period_id', '=', self.appraisal_period_id.id),
                ('state', 'in', ('accepted', 'auto_accepted', 'confirmed', 'appraisal_started')),
            ])

        if not scorecards:
            raise UserError(
                'No accepted Tier 3 Scorecards found for the selected Fiscal Year and Appraisal Period.'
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
                self.env, 't3.scorecard', self.fiscal_year_id, h1_periods, ACCEPTED_SCORECARD_STATES
            )
            h1_app_status_map = get_h1_status_map(
                self.env, 't3.appraisal', self.fiscal_year_id, h1_periods, ACCEPTED_APPRAISAL_STATES
            )

            missing_h1_emps = scorecards.mapped('employee_id').filtered(
                lambda e: e.id not in h1_sc_status_map and e.id not in h1_app_status_map
            )
            h1_history_map = {}
            h1_assigned_emp_ids = set()
            if missing_h1_emps and h1_start and h1_end:
                h1_info_map = build_employee_info_map(self.env, missing_h1_emps)
                h1_history_map = resolve_employees_period_eligibility(
                    self.env, missing_h1_emps.ids, h1_start, h1_end, h1_info_map, rules=rules
                )
                if h1_periods:
                    h1_assigns = self.env['branch.position.assignment'].sudo().search([
                        ('fiscal_year_id', '=', self.fiscal_year_id.id),
                        ('appraisal_period_id', 'in', h1_periods.ids),
                        ('employee_id', 'in', missing_h1_emps.ids),
                        ('state', '=', 'confirmed'),
                    ])
                    h1_assigned_emp_ids = set(h1_assigns.mapped('employee_id').ids)

            special_branch_job_ids = set(
                self.env['hr.job'].sudo().search([
                    '|', ('name', 'ilike', 'cashier'), ('name', 'ilike', 'accountant')
                ]).ids
            )

            emp_template_emp_ids = set(
                self.env['performance.employee.template'].sudo().search([
                    ('active', '=', True),
                    ('weight_status', '=', 'complete'),
                ]).mapped('employee_id').ids
            )

            def _is_sc_eligible_for_h2_appraisal(sc):
                eid = sc.employee_id.id
                if eid in h1_sc_status_map or eid in h1_app_status_map:
                    return bool(h1_sc_status_map.get(eid) and h1_app_status_map.get(eid))
                if not (h1_start and h1_end):
                    return True
                h1_hire_ok = is_employee_eligible_for_period(
                    self.env, sc.employee_id, h1_start, h1_end, rules=rules
                )
                if (eid in h1_assigned_emp_ids or eid in emp_template_emp_ids) and h1_hire_ok:
                    return False
                h1_res = h1_history_map.get(eid)
                if h1_res and h1_res['eligible'] and h1_res['job_id'] and h1_res['job_id'] not in special_branch_job_ids:
                    return False
                return True

            scorecards = scorecards.filtered(_is_sc_eligible_for_h2_appraisal)
            if not scorecards:
                raise UserError(
                    f"No eligible Tier 3 Scorecards found for H2 Appraisal in Fiscal Year '{self.fiscal_year_id.name}'. "
                    f"Employees who were eligible in H1 must have an accepted H1 Scorecard and H1 Appraisal, plus an accepted H2 Scorecard."
                )

        created_appraisals = self.env['t3.appraisal']

        for scorecard in scorecards:
            existing = self.env['t3.appraisal'].sudo().search([
                ('scorecard_id', '=', scorecard.id),
            ], limit=1)

            if existing:
                if existing.state != 'draft':
                    continue
                existing.unlink()

            scorecard.sudo().write({'state': 'appraisal_started'})

            appraisal_name = '%s Appraisal %s %s' % (
                scorecard.employee_id.name, self.fiscal_year_id.name, self.appraisal_period_id.name
            )

            appraisal = self.env['t3.appraisal'].sudo().create({
                'name': appraisal_name,
                'scorecard_id': scorecard.id,
                'planning_name': scorecard.planning_name,
                'fiscal_year_id': self.fiscal_year_id.id,
                'appraisal_period_id': self.appraisal_period_id.id,
                'company_id': scorecard.company_id.id if scorecard.company_id else False,
                'employee_id': scorecard.employee_id.id,
                'operating_unit_id': scorecard.operating_unit_id.id if scorecard.operating_unit_id else False,
                'department_id': scorecard.department_id.id if scorecard.department_id else False,
                'job_id': scorecard.job_id.id if scorecard.job_id else False,
                'start_date': fyl.date_start,
                'end_date': fyl.date_end,
                'appraisal_date': fields.Date.context_today(self),
                'manager_id': scorecard.manager_id.id if scorecard.manager_id else False,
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
                    'parent_objective_id': sc_line.parent_objective_id.id if sc_line.parent_objective_id else False,
                    'job_objective_id': sc_line.job_objective_id.id if sc_line.job_objective_id else False,
                    'job_measure_id': sc_line.job_measure_id.id if sc_line.job_measure_id else False,
                    'weight': sc_line.weight,
                    'planned_weight': sc_line.weight,
                    'target': target_val,
                    'appraisal_criteria': sc_line.target_description or '',
                    'maximum_score': get_line_max_score(sc_line.weight, job_measure=sc_line.job_measure_id),
                    'appraised': 'yes',
                    'uploaded_value': 0.0,
                })

            if lines_vals:
                self.env['t3.appraisal.line'].sudo().create(lines_vals)

            created_appraisals |= appraisal

        if not created_appraisals:
            raise UserError('No new Tier 3 Appraisals were created — they may already be locked/processed.')

        return {
            'name': 'Populated Tier 3 Appraisals',
            'type': 'ir.actions.act_window',
            'res_model': 't3.appraisal',
            'view_mode': 'list,kanban,form',
            'domain': [('id', 'in', created_appraisals.ids)],
        }
