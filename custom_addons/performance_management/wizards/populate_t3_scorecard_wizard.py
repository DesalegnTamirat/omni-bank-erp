# -*- coding: utf-8 -*-
from collections import defaultdict
from odoo import fields, models
from odoo.exceptions import UserError
from .scorecard_history_helper import (
    ACCEPTED_SCORECARD_STATES,
    check_populate_role,
    get_eligibility_rules,
    get_h1_context_for_fiscal_year,
    get_h1_status_map,
    is_employee_eligible_for_period,
    resolve_employees_period_eligibility,
)
from ..models.t2_appraisal import detect_period_type


class PopulateT3ScorecardWizard(models.TransientModel):
    _name = 'populate.t3.scorecard.wizard'
    _description = 'Populate Tier 3 Scorecard Wizard'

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

        rules = get_eligibility_rules(self.env)
        period_type = detect_period_type(
            period_rec=self.appraisal_period_id,
            start_date=fyl.date_start,
            end_date=fyl.date_end,
            fiscal_year=self.fiscal_year_id,
        )
        h1_periods, h1_start, h1_end = (None, False, False)
        h1_sc_status_map = {}
        h1_assigned_emp_ids = set()
        if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
            h1_periods, h1_start, h1_end = get_h1_context_for_fiscal_year(self.fiscal_year_id)
            h1_sc_status_map = get_h1_status_map(
                self.env, 't3.scorecard', self.fiscal_year_id, h1_periods, ACCEPTED_SCORECARD_STATES
            )
            if h1_periods:
                h1_assigns = self.env['branch.position.assignment'].sudo().search([
                    ('fiscal_year_id', '=', self.fiscal_year_id.id),
                    ('appraisal_period_id', 'in', h1_periods.ids),
                    ('state', '=', 'confirmed'),
                ])
                h1_assigned_emp_ids = set(h1_assigns.mapped('employee_id').ids)

        # 1. Sync all active position & employee scorecard templates once
        all_active_templates = self.env['performance.job.template'].search([('active', '=', True)])
        if all_active_templates:
            all_active_templates.with_context(skip_percent_constrain=True)._sync_to_job_measures()

        all_active_emp_templates = self.env['performance.employee.template'].search([('active', '=', True)])
        if all_active_emp_templates:
            all_active_emp_templates.with_context(skip_percent_constrain=True)._sync_to_job_measures()

        # 2. Filter ACTIVE templates that have EXACTLY 100% total weight
        valid_templates = all_active_templates.filtered(lambda t: round(t.total_weight, 2) == 100.0)
        incomplete_templates = all_active_templates.filtered(lambda t: round(t.total_weight, 2) != 100.0)

        valid_emp_templates = all_active_emp_templates.filtered(lambda t: round(t.total_weight, 2) == 100.0)
        incomplete_emp_templates = all_active_emp_templates.filtered(lambda t: round(t.total_weight, 2) != 100.0)
        incomplete_emp_template_ids = {t.employee_id.id for t in incomplete_emp_templates if t.employee_id}
        emp_template_map = {}
        for et in valid_emp_templates:
            if not et.employee_id:
                continue
            et_m_ids = et.line_ids.mapped('job_measure_id').filtered(
                lambda m: m and m.exists() and m.active
            ).ids
            if et_m_ids:
                emp_template_map[et.employee_id.id] = (et, et_m_ids)

        if not valid_templates and not emp_template_map:
            incomplete_names = ', '.join([f"{t.name} ({round(t.total_weight, 2)}%)" for t in (incomplete_templates | incomplete_emp_templates)[:5]])
            raise UserError(
                f"No active Position or Employee Scorecard Templates with exactly 100% weight found. "
                f"The following template(s) are incomplete: {incomplete_names}. "
                f"Please ensure the Total Weight is exactly 100% before populating."
            )

        # Track incomplete custom template keys so we don't accidentally fall back to generic branch templates
        incomplete_direct_keys = set(
            (t.operating_unit_id.id, t.job_id.id) for t in incomplete_templates if t.operating_unit_id
        )
        incomplete_branch_job_ids = set(
            t.job_id.id for t in incomplete_templates if t.is_branch_unit
        )
        incomplete_district_job_ids = set(
            t.job_id.id for t in incomplete_templates if getattr(t, 'is_district_area_unit', False)
        )

        # 3. Pre-cache template measures in fast in-memory lookups
        direct_template_measures = {}
        branch_template_measures = {}
        district_area_template_measures = {}
        all_relevant_job_ids = set()

        for t in valid_templates:
            m_ids = t.line_ids.mapped('job_measure_id').filtered(
                lambda m: m and m.exists() and m.active
            ).ids
            if not m_ids:
                continue

            all_relevant_job_ids.add(t.job_id.id)
            if t.operating_unit_id:
                direct_template_measures[(t.operating_unit_id.id, t.job_id.id)] = m_ids
            if t.is_branch_unit:
                branch_template_measures[t.job_id.id] = m_ids
            if getattr(t, 'is_district_area_unit', False):
                district_area_template_measures[t.job_id.id] = m_ids

        if not all_relevant_job_ids and not emp_template_map:
            raise UserError('Active Position or Employee Scorecard templates have no active measurements assigned.')

        # 4. Fetch Branch and District/Area Operating Units in 1 query
        branch_types = ('branch', 'sub_branch', 'service_center')
        branch_units = self.env['operating.unit'].sudo().search([
            ('work_unit_type', 'in', branch_types)
        ])
        branch_unit_ids = set(branch_units.ids)

        district_area_types = ('district_office', 'area_office', 'district', 'area')
        all_ous = self.env['operating.unit'].sudo().search([])
        district_area_unit_ids = {
            u.id for u in all_ous
            if (getattr(u, 'work_unit_type', '') in district_area_types or
                'district' in (u.name or '').lower() or
                'area' in (u.name or '').lower())
        }

        # 4b. Identify Branch Position Assignments for Cashier & Accountant
        Job = self.env['hr.job'].sudo()
        cashier_jobs = Job.search([('name', 'ilike', 'cashier')])
        accountant_jobs = Job.search([('name', 'ilike', 'accountant')])
        special_branch_job_ids = set((cashier_jobs + accountant_jobs).ids)

        Assignment = self.env['branch.position.assignment'].sudo()
        assignments = Assignment.search([
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
            ('state', '=', 'confirmed'),
        ])
        assigned_emp_map = {a.employee_id.id: a for a in assignments if a.employee_id}
        assigned_emp_ids = set(assigned_emp_map.keys())

        # 5. Bulk fetch all relevant employees in 1 single search_read query
        Employee = self.env['hr.employee'].sudo()
        has_job_position_field = 'job_position' in Employee._fields
        base_job_ids = list(all_relevant_job_ids)

        hist_job_emp_ids = set()
        if 'hr.job.history' in self.env and base_job_ids:
            h_rows = self.env['hr.job.history'].sudo().search_read([
                '|', '|',
                ('to_job_id', 'in', base_job_ids),
                ('job_id', 'in', base_job_ids),
                ('from_job_id', 'in', base_job_ids),
            ], ['employee_id'])
            hist_job_emp_ids = {h['employee_id'][0] for h in h_rows if h.get('employee_id')}

        extra_emp_ids = list(assigned_emp_ids | hist_job_emp_ids | set(emp_template_map.keys()))

        if extra_emp_ids:
            if has_job_position_field:
                emp_domain = [
                    ('active', '=', True),
                    '|', '|',
                    ('job_id', 'in', base_job_ids),
                    ('job_position', 'in', base_job_ids),
                    ('id', 'in', extra_emp_ids),
                ]
            else:
                emp_domain = [
                    ('active', '=', True),
                    '|',
                    ('job_id', 'in', base_job_ids),
                    ('id', 'in', extra_emp_ids),
                ]
        else:
            if has_job_position_field:
                emp_domain = [
                    ('active', '=', True),
                    '|',
                    ('job_id', 'in', base_job_ids),
                    ('job_position', 'in', base_job_ids),
                ]
            else:
                emp_domain = [
                    ('active', '=', True),
                    ('job_id', 'in', base_job_ids),
                ]

        emp_fields = ['id', 'name', 'job_id', 'department_id', 'company_id', 'coach_id', 'parent_id', 'create_date']
        for opt_field in ('job_position', 'default_operating_unit_id', 'operating_unit_ids',
                          'service_hire_date', 'hire_date', 'service_start_date',
                          'first_contract_date', 'start_date', 'probation_end_date'):
            if opt_field in Employee._fields:
                emp_fields.append(opt_field)

        emp_records = Employee.search_read(emp_domain, emp_fields)
        if not emp_records:
            template_names = ', '.join(valid_templates.mapped('name'))
            raise UserError(
                f"No matching employees found for the active Job Position templates: {template_names}. "
                f"Please verify that employees have their Job Position and Work Unit (Branch / Unit) properly assigned, "
                f"or are assigned via Branch Position Assignments."
            )

        # 6. Bulk read department operating units in 1 query
        dept_ids = {e['department_id'][0] for e in emp_records if e.get('department_id')}
        dept_ou_map = {}
        if dept_ids and 'operating_unit_id' in self.env['hr.department']._fields:
            dept_reads = self.env['hr.department'].sudo().browse(dept_ids).read(['operating_unit_id'])
            dept_ou_map = {
                d['id']: d['operating_unit_id'][0] if d.get('operating_unit_id') else False
                for d in dept_reads
            }

        # 7. Bulk read contracts for hire dates in 1 query (for employees missing direct hire date)
        contract_hire_map = {}
        if 'hr.contract' in self.env:
            c_reads = self.env['hr.contract'].sudo().search_read(
                [('employee_id', 'in', [e['id'] for e in emp_records]), ('date_start', '!=', False)],
                ['employee_id', 'date_start'],
                order='date_start asc'
            )
            for c in c_reads:
                eid = c['employee_id'][0]
                if eid not in contract_hire_map:
                    contract_hire_map[eid] = c['date_start']

        # 8. Fast in-memory template matching and job-history period eligibility
        period_start = fyl.date_start
        period_end = fyl.date_end

        def _get_emp_cur_ou(emp_dict):
            if emp_dict.get('default_operating_unit_id'):
                return emp_dict['default_operating_unit_id'][0]
            if emp_dict.get('operating_unit_ids'):
                return emp_dict['operating_unit_ids'][0]
            if emp_dict.get('department_id') and emp_dict['department_id'][0] in dept_ou_map:
                return dept_ou_map[emp_dict['department_id'][0]]
            return False

        def _get_emp_hire_date(emp_dict):
            return (
                emp_dict.get('service_hire_date')
                or emp_dict.get('hire_date')
                or emp_dict.get('service_start_date')
                or emp_dict.get('first_contract_date')
                or emp_dict.get('start_date')
                or contract_hire_map.get(emp_dict['id'])
                or (emp_dict.get('create_date') and emp_dict['create_date'].date())
            )

        def _resolve_template_measures(ou_id, job_id):
            if ou_id and (ou_id, job_id) in direct_template_measures:
                return direct_template_measures[(ou_id, job_id)]
            if ou_id and (ou_id, job_id) in incomplete_direct_keys:
                return []
            if ou_id in branch_unit_ids:
                if job_id in incomplete_branch_job_ids:
                    return []
                return branch_template_measures.get(job_id, [])
            if ou_id in district_area_unit_ids:
                if job_id in incomplete_district_job_ids:
                    return []
                return district_area_template_measures.get(job_id, [])
            return []

        current_info_map = {}
        standard_emp_ids = []
        for emp in emp_records:
            eid = emp['id']
            cur_job_id = emp['job_id'][0] if emp.get('job_id') else (
                emp['job_position'][0] if emp.get('job_position') else False
            )
            current_info_map[eid] = {
                'ou_id': _get_emp_cur_ou(emp),
                'job_id': cur_job_id,
                'hire_date': _get_emp_hire_date(emp),
                'probation_end_date': emp.get('probation_end_date') or False,
            }
            if eid not in assigned_emp_map:
                standard_emp_ids.append(eid)

        history_resolution_map = resolve_employees_period_eligibility(
            self.env,
            standard_emp_ids,
            period_start,
            period_end,
            current_info_map,
            rules=rules,
        )

        h1_history_map = {}
        if period_type == 'H2' and rules['require_h1_accepted_for_h2'] and h1_start and h1_end:
            missing_h1_emp_ids = [e['id'] for e in emp_records if e['id'] not in h1_sc_status_map]
            if missing_h1_emp_ids:
                h1_history_map = resolve_employees_period_eligibility(
                    self.env,
                    missing_h1_emp_ids,
                    h1_start,
                    h1_end,
                    current_info_map,
                    rules=rules,
                )

        ou_manager_map = {u.id: u.manager_id.id for u in all_ous if u.manager_id}

        matched_emp_data = []

        for emp in emp_records:
            emp_id = emp['id']

            if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
                if emp_id in h1_sc_status_map:
                    # Had an H1 scorecard -> must be accepted to get H2 scorecard
                    if not h1_sc_status_map[emp_id]:
                        continue
                elif h1_start and h1_end:
                    # Had no H1 scorecard -> allow ONLY if employee was NOT eligible in H1
                    h1_hire_ok = is_employee_eligible_for_period(
                        self.env, Employee.browse(emp_id), h1_start, h1_end, rules=rules
                    )
                    if (emp_id in h1_assigned_emp_ids or emp_id in emp_template_map) and h1_hire_ok:
                        continue
                    h1_res = h1_history_map.get(emp_id)
                    if (
                        h1_res
                        and h1_res['eligible']
                        and h1_res['job_id']
                        and h1_res['job_id'] not in special_branch_job_ids
                        and _resolve_template_measures(h1_res['ou_id'], h1_res['job_id'])
                    ):
                        continue

            # Employee-Level Scorecard Template override (highest priority for special cases)
            if emp_id in incomplete_emp_template_ids:
                continue
            if emp_id in emp_template_map:
                if not is_employee_eligible_for_period(
                    self.env, Employee.browse(emp_id), period_start, period_end, rules=rules
                ):
                    continue
                et_rec, et_m_ids = emp_template_map[emp_id]
                et_ou_id = et_rec.operating_unit_id.id if et_rec.operating_unit_id else _get_emp_cur_ou(emp)
                et_job_id = et_rec.job_id.id if et_rec.job_id else current_info_map[emp_id]['job_id']
                matched_emp_data.append((emp, et_ou_id, et_job_id, et_m_ids))
                continue

            # Branch Position Assignment override (for Cashier & Accountant — exempt from job-history rule)
            if emp_id in assigned_emp_map:
                assignment = assigned_emp_map[emp_id]
                assigned_job = assignment.job_id
                if not assigned_job:
                    continue
                job_id = assigned_job.id
                ou_id = assignment.operating_unit_id.id if assignment.operating_unit_id else _get_emp_cur_ou(emp)

                assigned_measure_ids = []
                if ou_id and (ou_id, job_id) in direct_template_measures:
                    assigned_measure_ids = direct_template_measures[(ou_id, job_id)]
                elif ou_id and (ou_id, job_id) in incomplete_direct_keys:
                    continue
                elif job_id in branch_template_measures:
                    assigned_measure_ids = branch_template_measures[job_id]
                elif job_id in district_area_template_measures:
                    assigned_measure_ids = district_area_template_measures[job_id]

                if not assigned_measure_ids:
                    continue

                if not is_employee_eligible_for_period(
                    self.env, Employee.browse(emp_id), period_start, period_end, rules=rules
                ):
                    continue

                matched_emp_data.append((emp, ou_id, job_id, assigned_measure_ids))
                continue

            # Standard Employee: Use dominant OU & Position from job history within [period_start, period_end]
            # and require >= 90 days in that dominant position during the period
            res = history_resolution_map.get(emp_id)
            if not res or not res['eligible']:
                continue

            job_id = res['job_id']
            if not job_id:
                continue

            # Cashier and Accountant positions in branch are strictly generated from configuration
            if job_id in special_branch_job_ids:
                continue

            ou_id = res['ou_id']

            assigned_measure_ids = []
            if ou_id and (ou_id, job_id) in direct_template_measures:
                assigned_measure_ids = direct_template_measures[(ou_id, job_id)]
            elif ou_id and (ou_id, job_id) in incomplete_direct_keys:
                # Specific template for this unit & job is incomplete (< 100%) -> skip
                continue
            elif ou_id in branch_unit_ids:
                if job_id in incomplete_branch_job_ids:
                    continue
                if job_id in branch_template_measures:
                    assigned_measure_ids = branch_template_measures[job_id]
            elif ou_id in district_area_unit_ids:
                if job_id in incomplete_district_job_ids:
                    continue
                if job_id in district_area_template_measures:
                    assigned_measure_ids = district_area_template_measures[job_id]

            if not assigned_measure_ids:
                continue

            matched_emp_data.append((emp, ou_id, job_id, assigned_measure_ids))

        if not matched_emp_data:
            min_m = rules['min_service_months'] if rules['enforce_min_service'] else 0
            min_d = rules['min_days']
            prob_txt = " and completed probation" if rules['exclude_probation'] else ""
            if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
                raise UserError(
                    f"No eligible employees found for H2 Tier 3 Scorecards ({period_start} to {period_end}). "
                    f"Employees must have an accepted H1 Scorecard and at least {min_m} month(s) ({min_d} days) in their position{prob_txt}."
                )
            raise UserError(
                f"No eligible employees found with at least {min_m} month(s) of service{prob_txt} for the appraisal period "
                f"({period_start} to {period_end}) matching the active templates."
            )

        # 9. Draft Cleanup & Non-Draft Lock Protection in 1 query
        matched_emp_ids = [m[0]['id'] for m in matched_emp_data]
        existing = self.env['t3.scorecard'].sudo().search([
            ('employee_id', 'in', matched_emp_ids),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
        ])
        draft_existing = existing.filtered(lambda r: r.state == 'draft')
        locked_existing = existing - draft_existing

        if draft_existing:
            draft_existing.unlink()

        locked_emp_ids = set(locked_existing.mapped('employee_id').ids)

        # 10. Bulk build Scorecard and Line data payload
        vals_list = []
        fy_name = self.fiscal_year_id.name
        period_name = self.appraisal_period_id.name

        for emp, ou_id, job_id, assigned_measure_ids in matched_emp_data:
            emp_id = emp['id']
            if emp_id in locked_emp_ids:
                continue

            planning_name = f"{emp['name']} Scorecard Plan {fy_name} {period_name}"
            coach_or_parent = (
                emp['coach_id'][0] if emp.get('coach_id') else (
                    emp['parent_id'][0] if emp.get('parent_id') else False
                )
            )
            # If manually assigned, use the branch assignment manager if specified;
            # if history placed employee in a different dominant OU, prefer that unit's manager.
            assigned_rec = assigned_emp_map.get(emp_id)
            cur_emp_info = current_info_map.get(emp_id, {})
            if assigned_rec and assigned_rec.manager_id:
                manager_id = assigned_rec.manager_id.id
            elif ou_id and ou_id != cur_emp_info.get('ou_id') and ou_manager_map.get(ou_id) and ou_manager_map[ou_id] != emp_id:
                manager_id = ou_manager_map[ou_id]
            else:
                manager_id = coach_or_parent
            company_id = emp['company_id'][0] if emp.get('company_id') else False

            line_commands = [(0, 0, {'job_measure_id': mid}) for mid in assigned_measure_ids]

            vals_list.append({
                'employee_id': emp_id,
                'planning_name': planning_name,
                'fiscal_year_id': self.fiscal_year_id.id,
                'appraisal_period_id': self.appraisal_period_id.id,
                'start_date': period_start,
                'end_date': period_end,
                'company_id': company_id,
                'operating_unit_id': ou_id,
                'manager_id': manager_id,
                'job_id': job_id,
                'line_ids': line_commands,
            })

        if not vals_list:
            raise UserError(
                'No new Tier 3 Scorecards were created — all eligible employees already have '
                'active/confirmed scorecards for this Fiscal Year and Appraisal Period.'
            )

        # 11. Single-pass ORM batch creation (< 2 seconds for 3,000+ employees)
        new_scorecards = self.env['t3.scorecard'].sudo().create(vals_list)
        new_scorecards._compute_total_weight()

        # 12. Strict validation: Ensure every created scorecard has exactly 100% total weight
        incomplete_scs = new_scorecards.filtered(lambda sc: round(sc.total_weight, 2) != 100.0)
        if incomplete_scs:
            error_details = [
                f"{sc.employee_id.name} ({sc.operating_unit_id.name or 'No Unit'} - {round(sc.total_weight, 2)}%)"
                for sc in incomplete_scs
            ]
            incomplete_scs.unlink()
            valid_new_scs = new_scorecards - incomplete_scs
            if not valid_new_scs:
                raise UserError(
                    "Tier 3 Scorecard generation restricted: None of the generated scorecard(s) reached exactly 100% total weight:\n- "
                    + "\n- ".join(error_details)
                    + "\n\nPlease check the corresponding Position Scorecard Template to ensure all KPIs sum to exactly 100%."
                )
            new_scorecards = valid_new_scs

        return {
            'name': 'Populated Tier 3 Scorecards',
            'type': 'ir.actions.act_window',
            'res_model': 't3.scorecard',
            'view_mode': 'list,form',
            'domain': [('id', 'in', new_scorecards.ids)],
        }