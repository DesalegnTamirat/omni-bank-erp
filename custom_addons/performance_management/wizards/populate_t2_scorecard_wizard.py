# -*- coding: utf-8 -*-
from collections import defaultdict
from odoo import fields, models
from odoo.exceptions import UserError
from .scorecard_history_helper import (
    ACCEPTED_SCORECARD_STATES,
    check_populate_role,
    get_eligibility_rules,
    get_employee_hire_date,
    get_h1_context_for_fiscal_year,
    get_h1_status_map,
    is_employee_eligible_for_period,
    resolve_employees_period_eligibility,
)
from ..models.t2_appraisal import detect_period_type


def is_eligible_for_period(employee, period_start, period_end, rules=None):
    """Backward-compatible wrapper delegating to centralized eligibility configuration."""
    return is_employee_eligible_for_period(
        employee.env, employee, period_start, period_end, rules=rules
    )


class PopulateT2ScorecardWizard(models.TransientModel):
    _name = 'populate.t2.scorecard.wizard'
    _description = 'Populate Tier 2 Scorecard Wizard'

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

        rules = get_eligibility_rules(self.env)
        period_type = detect_period_type(
            period_rec=self.appraisal_period_id,
            start_date=fyl.date_start,
            end_date=fyl.date_end,
            fiscal_year=self.fiscal_year_id,
        )
        h1_periods, h1_start, h1_end = (None, False, False)
        h1_sc_status_map = {}
        if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
            h1_periods, h1_start, h1_end = get_h1_context_for_fiscal_year(self.fiscal_year_id)
            h1_sc_status_map = get_h1_status_map(
                self.env, 't2.scorecard', self.fiscal_year_id, h1_periods, ACCEPTED_SCORECARD_STATES
            )

        # 1. Fetch only ACTIVE objectives with parent objective (cascaded from CEO / coach)
        all_active_objectives = self.env['performance.objective'].search([
            ('active', '=', True),
            ('parent_objective_id', '!=', False),
        ])
        if not all_active_objectives:
            raise UserError('No active cascaded Strategic Objectives found. Configure Tier 2 Objectives first.')

        # 2. Group active objectives and active measures by Operating Unit
        OperatingUnit = self.env['operating.unit'].sudo()
        Employee = self.env['hr.employee'].sudo()

        unit_objs_map = defaultdict(lambda: self.env['performance.objective'])
        for obj in all_active_objectives:
            ou = obj.employee_operating_unit_id
            if not ou and obj.employee_id:
                ou = OperatingUnit.search([('manager_id', '=', obj.employee_id.id)], limit=1)
                if not ou and hasattr(obj.employee_id, 'default_operating_unit_id') and obj.employee_id.default_operating_unit_id:
                    ou = obj.employee_id.default_operating_unit_id
            if ou:
                unit_objs_map[ou.id] |= obj

        valid_unit_ids = set()
        incomplete_units = []
        unit_measure_ids_map = {}

        incomplete_unit_ids = set()
        for ou_id, objs in unit_objs_map.items():
            ou = OperatingUnit.browse(ou_id)
            active_measures = objs.mapped('measure_ids').filtered(lambda m: m.active)
            total_weight = sum(active_measures.mapped('weight'))
            if round(total_weight, 2) == 100.0:
                valid_unit_ids.add(ou_id)
                unit_measure_ids_map[ou_id] = active_measures.ids
            else:
                incomplete_unit_ids.add(ou_id)
                incomplete_units.append(f"{ou.name} ({round(total_weight, 2)}%)")

        if not valid_unit_ids:
            msg = "No Operating Units with active Performance Objectives totaling exactly 100% weight were found."
            if incomplete_units:
                msg += "\n\nThe following Work Units have incomplete weights (< 100%):\n- " + "\n- ".join(incomplete_units[:5])
                msg += "\n\nPlease adjust the measures so the total weight equals 100% before populating."
            raise UserError(msg)

        # 3. Collect Target Managers / Employees for Tier 2 Scorecards
        branch_types = ('branch', 'sub_branch', 'service_center')
        district_area_types = ('district_office', 'area_office', 'district', 'area')
        def _is_dist_area(u):
            if not u:
                return False
            w = getattr(u, 'work_unit_type', '') or ''
            if w in district_area_types:
                return True
            nm = (u.name or '').lower()
            return 'district' in nm or 'area' in nm

        # Find branch and district/area template measure IDs if available
        branch_template_measure_ids = []
        district_area_template_measure_ids = []
        for ou_id in valid_unit_ids:
            ou_rec = OperatingUnit.browse(ou_id)
            if ou_rec.work_unit_type in branch_types and not branch_template_measure_ids:
                branch_template_measure_ids = unit_measure_ids_map[ou_id]
            elif _is_dist_area(ou_rec) and not district_area_template_measure_ids:
                district_area_template_measure_ids = unit_measure_ids_map[ou_id]

        # Map target employee -> (operating_unit_rec, measure_ids)
        target_emp_map = {}

        # A. Units with direct valid 100% objectives
        for ou_id in valid_unit_ids:
            ou = OperatingUnit.browse(ou_id)
            if ou.work_unit_type not in branch_types and not _is_dist_area(ou):
                mgr = ou.manager_id
                if not mgr:
                    objs = unit_objs_map[ou_id]
                    mgr = objs.mapped('employee_id')[:1]
                if mgr:
                    target_emp_map[mgr] = (ou, unit_measure_ids_map[ou_id])

        # B. Branch units
        if branch_template_measure_ids:
            all_branch_ous = OperatingUnit.search([
                ('work_unit_type', 'in', branch_types)
            ])
            for b_ou in all_branch_ous:
                if b_ou.id in incomplete_unit_ids:
                    # Incomplete custom objectives on this branch - skip to avoid generating incomplete scorecard
                    continue
                b_mgr = b_ou.manager_id
                if not b_mgr:
                    b_mgr = Employee.search([
                        ('default_operating_unit_id', '=', b_ou.id),
                        ('coach_id', '!=', False),
                    ], limit=1)
                if b_mgr:
                    # Specific branch measures if configured, otherwise branch template measures
                    b_measures = unit_measure_ids_map.get(b_ou.id, branch_template_measure_ids)
                    target_emp_map[b_mgr] = (b_ou, b_measures)
        else:
            for ou_id in valid_unit_ids:
                ou = OperatingUnit.browse(ou_id)
                if ou.work_unit_type in branch_types:
                    mgr = ou.manager_id or unit_objs_map[ou_id].mapped('employee_id')[:1]
                    if mgr:
                        target_emp_map[mgr] = (ou, unit_measure_ids_map[ou_id])

        # C. District and Area units
        if district_area_template_measure_ids:
            all_dist_area_ous = OperatingUnit.search([]).filtered(lambda u: _is_dist_area(u))
            for d_ou in all_dist_area_ous:
                if d_ou.id in incomplete_unit_ids:
                    # Incomplete custom objectives on this district/area - skip
                    continue
                d_mgr = d_ou.manager_id
                if not d_mgr:
                    d_mgr = Employee.search([
                        ('default_operating_unit_id', '=', d_ou.id),
                        ('coach_id', '!=', False),
                    ], limit=1)
                if d_mgr:
                    d_measures = unit_measure_ids_map.get(d_ou.id, district_area_template_measure_ids)
                    target_emp_map[d_mgr] = (d_ou, d_measures)
        else:
            for ou_id in valid_unit_ids:
                ou = OperatingUnit.browse(ou_id)
                if _is_dist_area(ou):
                    mgr = ou.manager_id or unit_objs_map[ou_id].mapped('employee_id')[:1]
                    if mgr:
                        target_emp_map[mgr] = (ou, unit_measure_ids_map[ou_id])

        target_employees = self.env['hr.employee'].sudo().concat(*[k.sudo() for k in target_emp_map.keys()])

        if not target_employees:
            raise UserError(
                'No eligible Operating Unit Managers found for the 100% complete Objectives. '
                'Please ensure Managers are assigned to the Operating Units.'
            )

        # 4. Evaluate managers using job history during [date_start, date_end]:
        #    - Dominant operating unit (most days worked in period)
        #    - Dominant position (most days worked in period)
        #    - At least 90 days (~3 months) worked in that position during the period
        manager_job_ids = {e.job_id.id for e in target_employees if e.job_id}
        manager_title_keywords = ('manager', 'director', 'chief', 'head', 'supervisor', 'president')

        current_info_map = {}
        for emp in target_employees:
            default_ou = target_emp_map[emp][0]
            current_info_map[emp.id] = {
                'ou_id': default_ou.id if default_ou else (
                    emp.default_operating_unit_id.id
                    if hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id
                    else False
                ),
                'job_id': emp.job_id.id if emp.job_id else False,
                'hire_date': get_employee_hire_date(emp),
            }

        history_resolution_map = resolve_employees_period_eligibility(
            self.env,
            target_employees.ids,
            fyl.date_start,
            fyl.date_end,
            current_info_map,
            rules=rules,
        )

        h1_history_map = {}
        if period_type == 'H2' and rules['require_h1_accepted_for_h2'] and h1_start and h1_end:
            missing_h1_ids = [emp.id for emp in target_employees if emp.id not in h1_sc_status_map]
            if missing_h1_ids:
                h1_history_map = resolve_employees_period_eligibility(
                    self.env,
                    missing_h1_ids,
                    h1_start,
                    h1_end,
                    current_info_map,
                    rules=rules,
                )

        Job = self.env['hr.job'].sudo()

        def _is_manager_job(job_id, emp_rec):
            if not job_id or (emp_rec.job_id and job_id == emp_rec.job_id.id):
                return True
            dom_job_name = (Job.browse(job_id).name or '').lower()
            return job_id in manager_job_ids or any(k in dom_job_name for k in manager_title_keywords)

        def _has_t2_measures_for_ou(ou_id):
            if not ou_id:
                return False
            if ou_id in unit_measure_ids_map:
                return True
            if ou_id in incomplete_unit_ids:
                return False
            ou_rec = OperatingUnit.browse(ou_id)
            if ou_rec.work_unit_type in branch_types and branch_template_measure_ids:
                return True
            if _is_dist_area(ou_rec) and district_area_template_measure_ids:
                return True
            return False

        eligible_assignments = []
        for emp in target_employees:
            if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
                if emp.id in h1_sc_status_map:
                    if not h1_sc_status_map[emp.id]:
                        continue
                elif h1_start and h1_end:
                    h1_res = h1_history_map.get(emp.id)
                    if h1_res and h1_res['eligible']:
                        h1_mgr_ok = (not h1_res['has_history']) or _is_manager_job(h1_res['job_id'], emp)
                        if h1_mgr_ok and _has_t2_measures_for_ou(h1_res['ou_id']):
                            continue

            res = history_resolution_map.get(emp.id)
            if not res or not res['eligible']:
                continue

            dom_ou_id = res['ou_id']
            dom_job_id = res['job_id']

            # If job history shows the employee spent most of the period in a non-managerial role
            # (e.g. promoted to Manager < 90 days ago), exclude from Tier 2
            if res['has_history'] and not _is_manager_job(dom_job_id, emp):
                continue

            default_op_unit, default_measure_ids = target_emp_map[emp]
            if dom_ou_id and (not default_op_unit or dom_ou_id != default_op_unit.id):
                dom_ou = OperatingUnit.browse(dom_ou_id)
                if dom_ou_id in unit_measure_ids_map:
                    resolved_op_unit = dom_ou
                    resolved_measure_ids = unit_measure_ids_map[dom_ou_id]
                elif dom_ou_id in incomplete_unit_ids:
                    continue
                elif dom_ou.work_unit_type in branch_types and branch_template_measure_ids:
                    resolved_op_unit = dom_ou
                    resolved_measure_ids = branch_template_measure_ids
                elif _is_dist_area(dom_ou) and district_area_template_measure_ids:
                    resolved_op_unit = dom_ou
                    resolved_measure_ids = district_area_template_measure_ids
                else:
                    continue
            else:
                resolved_op_unit = default_op_unit
                resolved_measure_ids = default_measure_ids

            resolved_job_id = dom_job_id or (emp.job_id.id if emp.job_id else False)
            eligible_assignments.append((emp, resolved_op_unit, resolved_job_id, resolved_measure_ids))

        if not eligible_assignments:
            min_m = rules['min_service_months'] if rules['enforce_min_service'] else 0
            min_d = rules['min_days']
            prob_txt = " and completed probation" if rules['exclude_probation'] else ""
            if period_type == 'H2' and rules['require_h1_accepted_for_h2']:
                raise UserError(
                    f"No eligible Managers found for H2 Tier 2 Scorecards ({fyl.date_start} to {fyl.date_end}). "
                    f"Managers must have an accepted H1 Scorecard and at least {min_m} month(s) ({min_d} days) in their position{prob_txt}."
                )
            raise UserError(
                f"No eligible Managers found with at least {min_m} month(s) ({min_d} days) in their position{prob_txt} during the appraisal period "
                f"({fyl.date_start} to {fyl.date_end})."
            )

        eligible_target_employees = self.env['hr.employee'].concat(*[item[0] for item in eligible_assignments])

        # 5. Handle Existing Scorecards (unlink draft, preserve locked)
        existing = self.env['t2.scorecard'].sudo().search([
            ('employee_id', 'in', eligible_target_employees.ids),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
        ])
        draft_existing = existing.filtered(lambda r: r.state == 'draft')
        locked_existing = existing - draft_existing

        if draft_existing:
            draft_existing.unlink()

        locked_employee_ids = set(locked_existing.mapped('employee_id').ids)

        # 6. Build and create new Scorecards in batch with pre-embedded lines
        vals_list = []
        for emp, op_unit, resolved_job_id, measure_ids in eligible_assignments:
            if emp.id in locked_employee_ids:
                continue

            unit_name = op_unit.name if op_unit else emp.name
            planning_name = '%s Scorecard Plan %s %s' % (
                unit_name, self.fiscal_year_id.name, self.appraisal_period_id.name
            )

            line_commands = [(0, 0, {'measure_id': mid}) for mid in measure_ids]

            # Resolve manager_id based on the operating unit type:
            #
            # Branch / Sub-Branch / Service Center:
            #   The branch manager's supervisor is the PARENT UNIT's manager
            #   (e.g. the District or Area Office manager above this branch).
            #   Resolution order:
            #     1. op_unit.parent_unit.manager_id  (parent OU's manager — most authoritative)
            #     2. emp.planning_parent_id           (synced from parent OU on employee write)
            #     3. emp.parent_id                    (Odoo HR hierarchy fallback)
            #
            # All other unit types (Head Office, Regional, District, Area, Other):
            #   Use the standard HR hierarchy: coach_id → parent_id
            if op_unit and op_unit.work_unit_type in branch_types:
                mgr_id = (
                    (op_unit.parent_unit.manager_id.id if op_unit.parent_unit and op_unit.parent_unit.manager_id else False)
                    or (emp.sudo().planning_parent_id.id if hasattr(emp.sudo(), 'planning_parent_id') and emp.sudo().planning_parent_id else False)
                    or (emp.parent_id.id if emp.parent_id else False)
                )
            else:
                mgr_id = (
                    (emp.coach_id.id if emp.coach_id else False)
                    or (emp.parent_id.id if emp.parent_id else False)
                )

            vals_list.append({
                'employee_id': emp.id,
                'planning_name': planning_name,
                'fiscal_year_id': self.fiscal_year_id.id,
                'appraisal_period_id': self.appraisal_period_id.id,
                'start_date': fyl.date_start,
                'end_date': fyl.date_end,
                'company_id': emp.company_id.id if emp.company_id else False,
                'operating_unit_id': op_unit.id if op_unit else False,
                'manager_id': mgr_id,
                'job_id': resolved_job_id,
                'line_ids': line_commands,
            })


        if not vals_list:
            raise UserError('No new Tier 2 Scorecards were created — they may already exist or are locked.')

        new_scorecards = self.env['t2.scorecard'].sudo().create(vals_list)
        new_scorecards._compute_total_weight()

        # 7. Strict validation: Ensure every created scorecard has exactly 100% total weight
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
                    "Tier 2 Scorecard generation restricted: None of the generated scorecard(s) reached exactly 100% total weight:\n- "
                    + "\n- ".join(error_details)
                    + "\n\nPlease check the Strategic Objectives and ensure all assigned measures sum to exactly 100%."
                )
            new_scorecards = valid_new_scs

        return {
            'name': 'Populated Tier 2 Scorecards',
            'type': 'ir.actions.act_window',
            'res_model': 't2.scorecard',
            'view_mode': 'list,form',
            'domain': [('id', 'in', new_scorecards.ids)],
        }