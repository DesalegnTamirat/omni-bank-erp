# -*- coding: utf-8 -*-
from collections import defaultdict
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from odoo import fields
from odoo.exceptions import UserError
from ..models.t2_appraisal import detect_period_type

ACCEPTED_SCORECARD_STATES = ('accepted', 'auto_accepted', 'confirmed', 'appraisal_started', 'completed')
ACCEPTED_APPRAISAL_STATES = ('accepted', 'auto_accepted')


def check_populate_role(env, tier):
    """Enforce Tier 1 & Tier 2 populate access for Planning/Admin and Tier 3 for HR/Admin."""
    if env.su or env.is_admin():
        return
    user = env.user
    is_admin = user.has_group('performance_management.group_performance_admin')
    if tier in ('tier1', 'tier2'):
        if not (is_admin or user.has_group('performance_management.group_performance_planning')):
            raise UserError(
                'Access Denied: Only the Planning Role or Administrator can populate Tier 1 and Tier 2 records.'
            )
    elif tier == 'tier3':
        if not (is_admin or user.has_group('performance_management.group_performance_hr')):
            raise UserError(
                'Access Denied: Only the HR Role or Administrator can populate Tier 3 records.'
            )


def get_eligibility_rules(env):
    """Return active scorecard eligibility settings, defaulting safely if none exist."""
    rule = False
    if 'performance.eligibility.config' in env:
        rule = env['performance.eligibility.config'].sudo().search([('active', '=', True)], limit=1)
    if not rule:
        return {
            'enforce_min_service': True,
            'min_service_months': 3,
            'min_days': 90,
            'exclude_probation': True,
            'probation_cutoff': 'period_end',
            'fallback_probation_months': 0,
            'require_h1_accepted_for_h2': True,
        }
    min_months = rule.min_service_months or 0
    min_days = (min_months * 30) if rule.enforce_min_service else 0
    return {
        'enforce_min_service': bool(rule.enforce_min_service),
        'min_service_months': min_months,
        'min_days': min_days,
        'exclude_probation': bool(rule.exclude_probation),
        'probation_cutoff': rule.probation_cutoff or 'period_end',
        'fallback_probation_months': rule.fallback_probation_months or 0,
        'require_h1_accepted_for_h2': bool(rule.require_h1_accepted_for_h2),
    }


def get_employee_hire_date(employee):
    """Retrieve the hire date or service start date of an employee."""
    if not employee:
        return False
    for field_name in ('service_hire_date', 'hire_date', 'service_start_date', 'first_contract_date', 'start_date'):
        if hasattr(employee, field_name) and getattr(employee, field_name):
            return getattr(employee, field_name)
    if hasattr(employee, 'contract_ids') and employee.contract_ids:
        contracts = employee.contract_ids.filtered('date_start').sorted('date_start')
        if contracts and contracts[0].date_start:
            return contracts[0].date_start
    if hasattr(employee, 'contract_id') and employee.contract_id and employee.contract_id.date_start:
        return employee.contract_id.date_start
    if hasattr(employee, 'version_id') and employee.version_id:
        v = employee.version_id
        for field_name in ('service_hire_date', 'service_start_date', 'start_date', 'probation_start_date'):
            if hasattr(v, field_name) and getattr(v, field_name):
                return getattr(v, field_name)
    if employee.create_date:
        return employee.create_date.date()
    return False


def _get_probation_cutoff_date(env, rules, period_start, period_end):
    mode = (rules or {}).get('probation_cutoff') or 'period_end'
    if mode == 'period_start':
        return period_start or period_end or fields.Date.context_today(env.user)
    if mode == 'today':
        return fields.Date.context_today(env.user)
    return period_end or period_start or fields.Date.context_today(env.user)


def _passes_probation_check(prob_end_date, hire_date, cutoff_date, rules):
    if not rules or not rules.get('exclude_probation'):
        return True
    eff_prob_end = prob_end_date
    fb_months = rules.get('fallback_probation_months') or 0
    if not eff_prob_end and fb_months > 0 and hire_date:
        eff_prob_end = hire_date + relativedelta(months=fb_months)
    if eff_prob_end and cutoff_date and eff_prob_end > cutoff_date:
        return False
    return True


def evaluate_employee_eligibility_reasons(
    env, employee, period_start, period_end, rules=None, hist_res=None, h1_missing=False
):
    """
    Evaluate all configured eligibility criteria for an employee in a period.
    Returns `(is_eligible: bool, reasons: list[str])` listing every failing criterion.
    """
    if not employee:
        return False, ['Employee record not found']
    rules = rules or get_eligibility_rules(env)
    emp_sudo = employee.sudo()
    hire_date = get_employee_hire_date(emp_sudo)
    reasons = []

    if rules.get('exclude_probation'):
        cutoff = _get_probation_cutoff_date(env, rules, period_start, period_end)
        prob_end = getattr(emp_sudo, 'probation_end_date', False)
        eff_prob_end = prob_end
        fb_months = rules.get('fallback_probation_months') or 0
        if not eff_prob_end and fb_months > 0 and hire_date:
            eff_prob_end = hire_date + relativedelta(months=fb_months)
        if eff_prob_end and cutoff and eff_prob_end > cutoff:
            reasons.append(
                f"Still in probation period (Probation End: {eff_prob_end}, Cutoff: {cutoff})"
            )

    if rules.get('enforce_min_service'):
        min_months = rules.get('min_service_months') or 0
        min_days = rules.get('min_days') or (min_months * 30)
        if hire_date and period_end and min_months > 0:
            if hire_date > period_end:
                reasons.append(f"Hired on {hire_date} after period end ({period_end})")
            else:
                eligible_from = hire_date + relativedelta(months=min_months)
                if eligible_from > period_end:
                    reasons.append(
                        f"Service duration below configured minimum of {min_months} month(s) "
                        f"(Hire Date: {hire_date}, Eligible From: {eligible_from})"
                    )
        if hist_res is not None and min_days > 0:
            dom_days = hist_res.get('dominant_job_days') or 0
            if dom_days < min_days:
                reasons.append(
                    f"Worked {dom_days} day(s) in dominant position, below configured minimum of "
                    f"{min_days} day(s) ({min_months} month(s))"
                )

    if h1_missing:
        reasons.append("Missing accepted H1 Scorecard/Appraisal required for H2")

    return (len(reasons) == 0), reasons


def is_employee_eligible_for_period(env, employee, period_start, period_end, rules=None):
    """Evaluate configured minimum service (months) and probation period rules for an employee."""
    eligible, _ = evaluate_employee_eligibility_reasons(
        env, employee, period_start, period_end, rules=rules
    )
    return eligible


def get_h1_context_for_fiscal_year(fiscal_year):
    """Return `(h1_periods, h1_start, h1_end)` for all H1 lines on `fiscal_year`."""
    if not fiscal_year:
        return None, False, False
    h1_periods = fiscal_year.env['appraisal.period']
    starts = []
    ends = []
    for line in fiscal_year.line_ids:
        if detect_period_type(
            period_rec=line.appraisal_period,
            start_date=line.date_start,
            end_date=line.date_end,
            fiscal_year=fiscal_year,
        ) == 'H1':
            h1_periods |= line.appraisal_period
            if line.date_start:
                starts.append(line.date_start)
            if line.date_end:
                ends.append(line.date_end)
    return h1_periods, (min(starts) if starts else False), (max(ends) if ends else False)


def get_h1_periods_for_fiscal_year(fiscal_year):
    """Return all appraisal.period records corresponding to H1 on the given fiscal year."""
    if not fiscal_year:
        return fiscal_year.env['appraisal.period']
    h1_periods, _, _ = get_h1_context_for_fiscal_year(fiscal_year)
    return h1_periods


def get_h1_status_map(env, model_name, fiscal_year, h1_periods, accepted_states):
    """
    Return `{emp_id: is_accepted_bool}` for all employees who have an H1 record
    in `model_name` for `fiscal_year`.
    An employee absent from the returned dict has NO H1 record.
    """
    Model = env[model_name].sudo()
    domain = [('fiscal_year_id', '=', fiscal_year.id)]
    has_code = 'appraisal_period_code' in Model._fields
    if h1_periods and has_code:
        domain.extend(['|', ('appraisal_period_id', 'in', h1_periods.ids), ('appraisal_period_code', '=', 'H1')])
    elif h1_periods:
        domain.append(('appraisal_period_id', 'in', h1_periods.ids))
    elif has_code:
        domain.append(('appraisal_period_code', '=', 'H1'))
    else:
        return {}

    status_map = {}
    accepted_set = set(accepted_states)
    for rec in Model.search(domain):
        eid = rec.employee_id.id if rec.employee_id else False
        if not eid:
            continue
        is_acc = rec.state in accepted_set
        status_map[eid] = status_map.get(eid, False) or is_acc
    return status_map


def get_accepted_h1_employee_ids(env, model_name, fiscal_year, h1_periods, accepted_states):
    """Return set of employee IDs that have an accepted H1 record in `model_name` for `fiscal_year`."""
    status_map = get_h1_status_map(env, model_name, fiscal_year, h1_periods, accepted_states)
    return {eid for eid, is_acc in status_map.items() if is_acc}


def build_employee_info_map(env, employees):
    """Build `current_info_map` (`ou_id`, `job_id`, `hire_date`) for a recordset of `hr.employee`."""
    info_map = {}
    if not employees:
        return info_map

    contract_hire_map = {}
    if 'hr.contract' in env:
        c_reads = env['hr.contract'].sudo().search_read(
            [('employee_id', 'in', employees.ids), ('date_start', '!=', False)],
            ['employee_id', 'date_start'],
            order='date_start asc',
        )
        for c in c_reads:
            eid = c['employee_id'][0]
            if eid not in contract_hire_map:
                contract_hire_map[eid] = c['date_start']

    for emp in employees.sudo():
        ou_id = False
        if hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id:
            ou_id = emp.default_operating_unit_id.id
        elif hasattr(emp, 'operating_unit_ids') and emp.operating_unit_ids:
            ou_id = emp.operating_unit_ids[0].id
        elif emp.department_id and hasattr(emp.department_id, 'operating_unit_id') and emp.department_id.operating_unit_id:
            ou_id = emp.department_id.operating_unit_id.id

        job_id = emp.job_id.id if emp.job_id else (
            emp.job_position.id if hasattr(emp, 'job_position') and emp.job_position else False
        )

        hire_date = get_employee_hire_date(emp)
        prob_end = getattr(emp, 'probation_end_date', False)

        info_map[emp.id] = {
            'ou_id': ou_id,
            'job_id': job_id,
            'hire_date': hire_date,
            'probation_end_date': prob_end,
        }
    return info_map


def resolve_employees_period_eligibility(env, emp_ids, period_start, period_end, current_info_map, min_days=None, rules=None):
    """
    Determine for each employee in `emp_ids` within `[period_start, period_end]`:
      1. The Operating Unit where the employee worked the most days during the period.
      2. The Position (`job_id`) where the employee worked the most days during the period.
      3. Whether the employee meets configured minimum service duration (`min_days`)
         in that dominant position during `[period_start, period_end]` AND passes
         the configured probation completion rule.

    Uses `hr.job.history` intervals overlapped with `[period_start, period_end]`.
    Falls back cleanly to `current_info_map` (`ou_id`, `job_id`, `hire_date`, `probation_end_date`).
    """
    rules = rules or get_eligibility_rules(env)
    if min_days is None:
        min_days = rules['min_days']
    cutoff_date = _get_probation_cutoff_date(env, rules, period_start, period_end)

    results = {}
    emp_id_list = list(set(emp_ids))
    if not emp_id_list:
        return results

    prob_end_map = {}
    if rules.get('exclude_probation') and 'probation_end_date' in env['hr.employee']._fields:
        missing_prob_ids = [
            eid for eid in emp_id_list
            if 'probation_end_date' not in current_info_map.get(eid, {})
        ]
        if missing_prob_ids:
            for er in env['hr.employee'].sudo().search_read(
                [('id', 'in', missing_prob_ids)], ['probation_end_date']
            ):
                prob_end_map[er['id']] = er.get('probation_end_date') or False

    hist_by_emp = defaultdict(list)
    if 'hr.job.history' in env:
        hist_rows = env['hr.job.history'].sudo().search_read(
            [('employee_id', 'in', emp_id_list)],
            [
                'employee_id',
                'job_history_start_date',
                'job_history_end_date',
                'to_operating_unit_id',
                'operating_unit_id',
                'from_operating_unit_id',
                'to_job_id',
                'job_id',
                'from_job_id',
                'reason_for_change',
            ],
            order='employee_id asc, job_history_start_date asc, id asc',
        )
        for row in hist_rows:
            if row.get('employee_id'):
                hist_by_emp[row['employee_id'][0]].append(row)

    for emp_id in emp_id_list:
        cur = current_info_map.get(emp_id, {})
        cur_ou_id = cur.get('ou_id') or False
        cur_job_id = cur.get('job_id') or False
        hire_date = cur.get('hire_date') or False
        prob_end = cur.get('probation_end_date') if 'probation_end_date' in cur else prob_end_map.get(emp_id, False)
        probation_ok = _passes_probation_check(prob_end, hire_date, cutoff_date, rules)
        rows = hist_by_emp.get(emp_id, [])

        if not period_start or not period_end:
            results[emp_id] = {
                'eligible': bool(probation_ok),
                'ou_id': cur_ou_id,
                'job_id': cur_job_id,
                'dominant_job_days': min_days,
                'dominant_ou_days': min_days,
                'total_active_days': min_days,
                'job_days': {cur_job_id: min_days} if cur_job_id else {},
                'ou_days': {cur_ou_id: min_days} if cur_ou_id else {},
                'has_history': bool(rows),
            }
            continue

        if not rows:
            eff_start = max(period_start, hire_date) if hire_date else period_start
            eff_end = period_end
            days = (eff_end - eff_start).days + 1 if eff_start <= eff_end else 0
            results[emp_id] = {
                'eligible': bool(probation_ok and days >= min_days),
                'ou_id': cur_ou_id if days > 0 else False,
                'job_id': cur_job_id if days > 0 else False,
                'dominant_job_days': days,
                'dominant_ou_days': days,
                'total_active_days': days,
                'job_days': {cur_job_id: days} if (cur_job_id and days > 0) else {},
                'ou_days': {cur_ou_id: days} if (cur_ou_id and days > 0) else {},
                'has_history': False,
            }
            continue

        rows_sorted = sorted(
            rows,
            key=lambda r: (r.get('job_history_start_date') or hire_date or period_start, r['id']),
        )

        segments = []
        first = rows_sorted[0]
        first_start = first.get('job_history_start_date') or hire_date or period_start
        from_ou = first['from_operating_unit_id'][0] if first.get('from_operating_unit_id') else False
        from_job = first['from_job_id'][0] if first.get('from_job_id') else False
        if (from_ou or from_job) and first_start > period_start:
            pre_start = max(period_start, hire_date) if hire_date else period_start
            pre_end = first_start - timedelta(days=1)
            if pre_start <= pre_end:
                segments.append((pre_start, pre_end, from_ou, from_job))

        total_rows = len(rows_sorted)
        for idx, row in enumerate(rows_sorted):
            r_start = row.get('job_history_start_date') or hire_date or period_start
            r_end = row.get('job_history_end_date')

            r_ou = (
                row['to_operating_unit_id'][0]
                if row.get('to_operating_unit_id')
                else (row['operating_unit_id'][0] if row.get('operating_unit_id') else False)
            )
            r_job = (
                row['to_job_id'][0]
                if row.get('to_job_id')
                else (row['job_id'][0] if row.get('job_id') else False)
            )

            if not r_ou:
                if segments and segments[-1][2]:
                    r_ou = segments[-1][2]
                elif row.get('from_operating_unit_id'):
                    r_ou = row['from_operating_unit_id'][0]
                elif idx == total_rows - 1:
                    r_ou = cur_ou_id

            if not r_job:
                if segments and segments[-1][3]:
                    r_job = segments[-1][3]
                elif row.get('from_job_id'):
                    r_job = row['from_job_id'][0]
                elif idx == total_rows - 1:
                    r_job = cur_job_id

            if idx < total_rows - 1:
                next_start = rows_sorted[idx + 1].get('job_history_start_date') or r_start
                if not r_end or r_end >= next_start:
                    r_end = next_start - timedelta(days=1)
            else:
                if not r_end:
                    if row.get('reason_for_change') in ('resignation', 'termination'):
                        r_end = r_start
                    else:
                        r_end = period_end

            if r_start <= r_end:
                segments.append((r_start, r_end, r_ou, r_job))

        ou_days = defaultdict(int)
        job_days = defaultdict(int)
        ou_last_end = {}
        job_last_end = {}
        total_active_days = 0

        for seg_start, seg_end, seg_ou, seg_job in segments:
            ov_start = max(seg_start, period_start)
            ov_end = min(seg_end, period_end)
            if ov_start > ov_end:
                continue
            days = (ov_end - ov_start).days + 1
            total_active_days += days
            if seg_ou:
                ou_days[seg_ou] += days
                if seg_ou not in ou_last_end or ov_end > ou_last_end[seg_ou]:
                    ou_last_end[seg_ou] = ov_end
            if seg_job:
                job_days[seg_job] += days
                if seg_job not in job_last_end or ov_end > job_last_end[seg_job]:
                    job_last_end[seg_job] = ov_end

        if ou_days:
            best_ou_id = max(
                ou_days.keys(),
                key=lambda oid: (ou_days[oid], oid == cur_ou_id, ou_last_end[oid]),
            )
            best_ou_days = ou_days[best_ou_id]
        else:
            best_ou_id = cur_ou_id if total_active_days > 0 else False
            best_ou_days = total_active_days

        if job_days:
            best_job_id = max(
                job_days.keys(),
                key=lambda jid: (job_days[jid], jid == cur_job_id, job_last_end[jid]),
            )
            best_job_days = job_days[best_job_id]
            eligible = bool(probation_ok and best_job_days >= min_days)
        else:
            best_job_id = False
            best_job_days = total_active_days
            eligible = bool(probation_ok and total_active_days >= min_days)

        results[emp_id] = {
            'eligible': eligible,
            'ou_id': best_ou_id,
            'job_id': best_job_id,
            'dominant_job_days': best_job_days,
            'dominant_ou_days': best_ou_days,
            'total_active_days': total_active_days,
            'job_days': dict(job_days),
            'ou_days': dict(ou_days),
            'has_history': True,
        }

    return results
