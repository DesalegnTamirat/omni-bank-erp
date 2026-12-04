# -*- coding: utf-8 -*-

from odoo import models, fields, api, _
from odoo.exceptions import UserError
import logging
from datetime import datetime, date

_logger = logging.getLogger(__name__)

GROUP_NAMES = {
    '10': 'Operating Units & Base Expenses',
    '20': 'Net Salary Disbursement',
    '30': 'Staff Overdraft / Loans',
    '40': 'Provident Fund (2% + 10%)',
    '50': 'Cash Indemnity Allowance (CIAB)',
    '60': 'ASBEZA Deductions',
    '70': 'Labour Union Contribution',
    '80': 'Disciplinary Penalty',
    '90': 'Other Deductions',
    '100': 'Cost Sharing (Higher Education)',
}


def _extract_name(val, fallback=''):
    if not val:
        return fallback
    if isinstance(val, dict):
        return val.get('en_US') or val.get('en') or next(iter(val.values()), fallback)
    if isinstance(val, str):
        if val.startswith('{') and val.endswith('}'):
            try:
                import json
                parsed = json.loads(val)
                if isinstance(parsed, dict):
                    return parsed.get('en_US') or parsed.get('en') or next(iter(parsed.values()), fallback)
            except Exception:
                pass
        return val
    return str(val)


class BunnaPayrollDashboard(models.AbstractModel):
    """Payroll Process Dashboard backend service for Bunna Bank ERP."""
    _name = 'bunna.payroll.dashboard'
    _description = 'Bunna Payroll Process Dashboard Service'

    @api.model
    def get_dashboard_data(self, period_id=None):
        """Aggregate end-to-end payroll process data, KPIs, process stepper,
        CBS Finacle balance matrix, and department distributions.
        Highly optimized with bulk SQL aggregations for 4000+ employees.
        """
        Period = self.env['hr.payroll.period'].sudo()
        all_periods = Period.with_context(active_test=False).search([], order='date_from desc, id desc')

        if not all_periods:
            return {
                'has_data': True,
                'no_periods_configured': True,
                'all_periods': [],
                'selected_period': {
                    'id': False,
                    'name': _('No Periods Configured'),
                    'fiscal_year': 'N/A',
                    'code': '',
                    'state': 'draft',
                    'date_from': '',
                    'date_to': '',
                    'payment_date': '',
                    'schedule_pay': 'Monthly',
                    'period_type': 'HR Period',
                },
                'overall_progress': 0,
                'stepper': [],
                'kpis': {
                    'gross_salary': 0, 'net_salary': 0, 'total_deductions': 0, 'basic_salary': 0,
                    'total_allowances': 0, 'total_employer_cost': 0, 'tax_amount': 0, 'pension_emp': 0,
                    'pension_comp': 0, 'pf_emp': 0, 'pf_comp': 0, 'od_asbeza_amount': 0,
                    'cash_indemnity_amount': 0, 'cost_sharing_amount': 0, 'labour_union_amount': 0,
                    'loans_amount': 0, 'total_employees': 0, 'total_slips': 0, 'done_slips': 0,
                    'waiting_slips': 0, 'draft_slips': 0, 'cancelled_slips': 0, 'total_batches': 0,
                    'done_batches': 0, 'draft_batches': 0,
                },
                'cbs_journal': {'total_entries': 0, 'total_debit': 0, 'total_credit': 0, 'difference': 0, 'is_balanced': False, 'groups': []},
                'sol_matrix': [],
                'banking_split': {'conventional_debit': 0, 'conventional_entries': 0, 'ifb_debit': 0, 'ifb_entries': 0, 'total_outlay': 0, 'conventional_pct': 0, 'ifb_pct': 0},
                'transfers': {'count': 0, 'total_intersol': 0, 'is_balanced': True, 'difference': 0, 'transferred_employees': []},
                'cash_indemnity_intel': {'total_adj': 0, 'total_cia': 0, 'total_tax': 0, 'total_sal': 0, 'clearing_account': '0127020305', 'clearing_debit': 0, 'clearing_credit': 0, 'clearing_diff': 0, 'is_cleared': True, 'records': []},
                'cbs_integration': {'active': False, 'od_asbeza_synced': False, 'cash_indemnity_synced': False},
                'coverage': {
                    'total_workforce': 0, 'with_slip_count': 0, 'with_slip_percentage': 0,
                    'without_slip_count': 0, 'without_slip_percentage': 0, 'proportional_count': 0,
                    'missing_breakdown': {}, 'missing_employees': [], 'proportional_slips': [],
                },
                'recent_batches': [],
            }

        selected_period = False
        if period_id:
            try:
                pid_int = int(period_id)
                selected_period = Period.browse(pid_int)
                if not selected_period.exists():
                    selected_period = False
            except (ValueError, TypeError):
                selected_period = False

        if not selected_period:
            open_periods = all_periods.filtered(lambda p: p.state == 'open')
            selected_period = open_periods[0] if open_periods else all_periods[0]

        pid = selected_period.id

        # -------------------------------------------------------------
        # 1. Periods List for Dropdown Selector
        # -------------------------------------------------------------
        periods_list = []
        for p in all_periods:
            periods_list.append({
                'id': p.id,
                'name': p.name or _("Period %s") % p.id,
                'fiscal_year': p.fiscal_year or '',
                'state': p.state or 'draft',
                'state_display': (p.state or 'draft').upper(),
                'is_selected': p.id == pid,
            })

        # -------------------------------------------------------------
        # 2. Selected Period Overview
        # -------------------------------------------------------------
        schedule_pay_val = selected_period.schedule_pay
        if schedule_pay_val and hasattr(selected_period._fields.get('schedule_pay'), 'selection'):
            schedule_pay_label = dict(selected_period._fields['schedule_pay'].selection).get(schedule_pay_val, schedule_pay_val)
        else:
            schedule_pay_label = schedule_pay_val or 'Monthly'

        period_type_val = selected_period.period_type
        if period_type_val and hasattr(selected_period._fields.get('period_type'), 'selection'):
            period_type_label = dict(selected_period._fields['period_type'].selection).get(period_type_val, period_type_val)
        else:
            period_type_label = period_type_val or 'HR Period'

        period_info = {
            'id': selected_period.id,
            'name': selected_period.name or '',
            'fiscal_year': selected_period.fiscal_year or 'N/A',
            'code': selected_period.code or '',
            'state': selected_period.state or 'draft',
            'date_from': str(selected_period.date_from) if selected_period.date_from else '',
            'date_to': str(selected_period.date_to) if selected_period.date_to else '',
            'payment_date': str(selected_period.payment_date) if selected_period.payment_date else '',
            'schedule_pay': schedule_pay_label,
            'period_type': period_type_label,
        }

        # -------------------------------------------------------------
        # 3. Payslips & Batches Aggregations for this Period (Single Query)
        # -------------------------------------------------------------
        self.env.cr.execute("""
            SELECT state, COUNT(*)
            FROM hr_payslip
            WHERE period_id = %s
            GROUP BY state
        """, (pid,))
        slip_counts = dict(self.env.cr.fetchall())
        done_slips = slip_counts.get('done', 0)
        waiting_slips = slip_counts.get('verify', 0)
        draft_slips = slip_counts.get('draft', 0)
        cancelled_slips = slip_counts.get('cancel', 0)
        total_slips = sum(slip_counts.values())

        self.env.cr.execute("""
            SELECT state, COUNT(*)
            FROM hr_payslip_run
            WHERE period_id = %s
            GROUP BY state
        """, (pid,))
        batch_counts = dict(self.env.cr.fetchall())
        done_batches = batch_counts.get('close', 0) + batch_counts.get('done', 0)
        draft_batches = batch_counts.get('draft', 0)
        total_batches = sum(batch_counts.values())

        # Financial totals from payslip lines (One bulk aggregation query)
        gross_salary = 0.0
        net_salary = 0.0
        basic_salary = 0.0
        total_allowance = 0.0
        total_deduction = 0.0
        tax_amount = 0.0
        pension_emp = 0.0
        pension_comp = 0.0
        pf_emp = 0.0
        pf_comp = 0.0
        od_asbeza_amount = 0.0
        cash_indemnity_amount = 0.0
        cost_sharing_amount = 0.0
        labour_union_amount = 0.0
        loans_amount = 0.0

        if total_slips > 0:
            self.env.cr.execute("""
                SELECT 
                    pl.code,
                    rc.code as cat_code,
                    SUM(pl.amount) as line_sum
                FROM hr_payslip_line pl
                JOIN hr_payslip p ON p.id = pl.slip_id
                LEFT JOIN hr_salary_rule_category rc ON rc.id = pl.category_id
                WHERE p.period_id = %s AND p.state != 'cancel'
                GROUP BY pl.code, rc.code
            """, (pid,))

            for code, cat_code, line_sum in self.env.cr.fetchall():
                val = float(line_sum or 0.0)
                code_u = (code or '').upper()
                cat_u = (cat_code or '').upper()

                if code_u == 'GROSS':
                    gross_salary += val
                elif code_u == 'NET':
                    net_salary += val
                elif cat_u == 'BASIC' or code_u in ('BASIC', 'BASE'):
                    basic_salary += val
                elif cat_u == 'ALW':
                    total_allowance += val
                elif cat_u in ('DED', 'ADHDED', 'EMP_CONT'):
                    total_deduction += val

                # Detailed rule breakdowns
                if code_u in ('TAX', 'INCOME_TAX', 'PAYE', 'IT'):
                    tax_amount += val
                elif code_u in ('PEN_EMP', 'PENSION', 'PENSION_EMP', 'PENSION7'):
                    pension_emp += val
                elif code_u in ('PEN_COMP', 'PENSION_COMP', 'PENSION11', 'PENSION_BNK'):
                    pension_comp += val
                elif code_u in ('PF_COMP', 'PF10', 'PROVIDENT_FUND_COMP') or (code_u in ('PF', 'PROVIDENT_FUND') and cat_u == 'COMP'):
                    pf_comp += val
                elif code_u in ('PF_EMP', 'PF5', 'PROVIDENT_FUND', 'PF'):
                    pf_emp += val
                elif code_u in ('OD', 'ASBEZA'):
                    od_asbeza_amount += val
                elif code_u in ('CIAB', 'CASH_INDEMNITY'):
                    cash_indemnity_amount += val
                elif code_u in ('CS', 'COST_SHARING'):
                    cost_sharing_amount += val
                elif code_u in ('LU', 'LABOUR_UNION'):
                    labour_union_amount += val
                elif 'LOAN' in code_u or 'STAFF_LOAN' in code_u or code_u in ('OTHER', 'COD', 'PENALTY'):
                    loans_amount += val

        if gross_salary == 0.0 and (basic_salary > 0 or total_allowance > 0):
            gross_salary = basic_salary + total_allowance

        if total_deduction == 0.0 and (gross_salary > net_salary > 0):
            total_deduction = gross_salary - net_salary

        total_employer_cost = gross_salary + pension_comp + pf_comp

        self.env.cr.execute("""
            SELECT COUNT(DISTINCT employee_id)
            FROM hr_payslip
            WHERE period_id = %s AND state != 'cancel' AND employee_id IS NOT NULL
        """, (pid,))
        unique_employees = (self.env.cr.fetchone() or [0])[0]

        # -------------------------------------------------------------
        # 4. CBS Finacle Journal Entries Audit & Matrix
        # -------------------------------------------------------------
        self.env.cr.execute("""
            SELECT 
                group_code,
                flag,
                COUNT(*),
                COALESCE(SUM(amount), 0)
            FROM bunna_payroll_journal_entry
            WHERE period_id = %s
            GROUP BY group_code, flag
            ORDER BY group_code, flag
        """, (pid,))

        journal_rows = self.env.cr.fetchall()
        groups_dict = {}
        total_debit = 0.0
        total_credit = 0.0
        total_entries_count = 0

        for gcode, flag, count, amt in journal_rows:
            gcode = str(gcode or '').strip()
            total_entries_count += count
            f_amt = float(amt or 0.0)
            if gcode not in groups_dict:
                groups_dict[gcode] = {
                    'group_code': gcode,
                    'group_name': GROUP_NAMES.get(gcode, _("Group %s") % gcode),
                    'debit': 0.0,
                    'credit': 0.0,
                    'count': 0,
                }
            groups_dict[gcode]['count'] += count
            if flag == 'D':
                groups_dict[gcode]['debit'] += f_amt
                total_debit += f_amt
            elif flag == 'C':
                groups_dict[gcode]['credit'] += f_amt
                total_credit += f_amt

        journal_groups = []
        for gcode in sorted(groups_dict.keys()):
            g = groups_dict[gcode]
            diff = round(abs(g['debit'] - g['credit']), 2)
            g['difference'] = diff
            g['is_balanced'] = diff == 0.0
            journal_groups.append(g)

        cbs_diff = round(abs(total_debit - total_credit), 2)
        cbs_is_balanced = (cbs_diff == 0.0) and (total_debit > 0)

        # -------------------------------------------------------------
        # 4b. SOL / Operating Unit Balancing Matrix (Finacle Compliance)
        # -------------------------------------------------------------
        self.env.cr.execute("""
            SELECT 
                j.sol_id,
                COALESCE(MAX(ou.name), 'SOL ' || j.sol_id) as ou_name,
                bool_or(COALESCE(j.is_ifb, false)) as is_ifb,
                SUM(CASE WHEN j.flag = 'D' THEN j.amount ELSE 0 END) as debit,
                SUM(CASE WHEN j.flag = 'C' THEN j.amount ELSE 0 END) as credit,
                COUNT(*) as entry_count
            FROM bunna_payroll_journal_entry j
            LEFT JOIN operating_unit ou ON ou.id = j.operating_unit_id
            WHERE j.period_id = %s
            GROUP BY j.sol_id
            ORDER BY j.sol_id
        """, (pid,))
        sol_matrix = []
        for s_sol, s_ou, s_ifb, s_deb, s_cred, s_cnt in self.env.cr.fetchall():
            deb = round(float(s_deb or 0.0), 2)
            cred = round(float(s_cred or 0.0), 2)
            diff = round(abs(deb - cred), 2)
            sol_matrix.append({
                'sol_id': str(s_sol or ''),
                'ou_name': s_ou or f"SOL {s_sol}",
                'is_ifb': bool(s_ifb),
                'banking_type': 'IFB' if s_ifb else 'Conventional',
                'debit': deb,
                'credit': cred,
                'difference': diff,
                'is_balanced': diff == 0.0,
                'entry_count': s_cnt,
            })

        # -------------------------------------------------------------
        # 4c. Conventional vs IFB (Interest-Free Banking) Distribution
        # -------------------------------------------------------------
        self.env.cr.execute("""
            SELECT 
                COALESCE(j.is_ifb, false) as is_ifb,
                SUM(CASE WHEN j.flag = 'D' THEN j.amount ELSE 0 END) as debit_outlay,
                COUNT(*) as entry_count
            FROM bunna_payroll_journal_entry j
            WHERE j.period_id = %s
            GROUP BY COALESCE(j.is_ifb, false)
        """, (pid,))
        banking_split = {
            'conventional_debit': 0.0,
            'conventional_entries': 0,
            'ifb_debit': 0.0,
            'ifb_entries': 0,
            'total_outlay': round(total_debit, 2),
            'conventional_pct': 0.0,
            'ifb_pct': 0.0,
        }
        for is_ifb, d_out, cnt in self.env.cr.fetchall():
            val = round(float(d_out or 0.0), 2)
            if is_ifb:
                banking_split['ifb_debit'] = val
                banking_split['ifb_entries'] = cnt
            else:
                banking_split['conventional_debit'] = val
                banking_split['conventional_entries'] = cnt
        if banking_split['total_outlay'] > 0:
            banking_split['conventional_pct'] = round((banking_split['conventional_debit'] / banking_split['total_outlay']) * 100, 1)
            banking_split['ifb_pct'] = round((banking_split['ifb_debit'] / banking_split['total_outlay']) * 100, 1)

        # -------------------------------------------------------------
        # 4d. Branch / OU Transfers & Intersol Balancing Transfer Status
        # -------------------------------------------------------------
        self.env.cr.execute("""
            SELECT 
                p.id, p.number, e.id, e.name,
                ou_from.id, ou_from.name, ou_from.sol_id,
                ou_to.id, ou_to.name, ou_to.sol_id,
                p.transfer_days_from, p.transfer_days_to,
                p.proportional_note,
                COALESCE(gross_line.amount, 0),
                COALESCE(net_line.amount, 0)
            FROM hr_payslip p
            JOIN hr_employee e ON e.id = p.employee_id
            LEFT JOIN operating_unit ou_from ON ou_from.id = p.transfer_from_ou_id
            LEFT JOIN operating_unit ou_to ON ou_to.id = p.transfer_to_ou_id
            LEFT JOIN (
                SELECT slip_id, SUM(amount) as amount FROM hr_payslip_line WHERE code = 'GROSS' GROUP BY slip_id
            ) gross_line ON gross_line.slip_id = p.id
            LEFT JOIN (
                SELECT slip_id, SUM(amount) as amount FROM hr_payslip_line WHERE code = 'NET' GROUP BY slip_id
            ) net_line ON net_line.slip_id = p.id
            WHERE p.period_id = %s AND p.has_ou_transfer = true
            ORDER BY p.id
        """, (pid,))
        transferred_slips_rows = self.env.cr.fetchall()

        self.env.cr.execute("""
            SELECT sol_id, flag, amount, particular
            FROM bunna_payroll_journal_entry
            WHERE period_id = %s AND account LIKE '%%0127020021' AND (particular LIKE 'Intersol Transfer%%' OR account_name LIKE '%%INTERSOL%%')
        """, (pid,))
        intersol_entry_rows = self.env.cr.fetchall()
        intersol_debit = sum(float(r[2] or 0.0) for r in intersol_entry_rows if r[1] == 'D')
        intersol_credit = sum(float(r[2] or 0.0) for r in intersol_entry_rows if r[1] == 'C')
        intersol_diff = round(abs(intersol_debit - intersol_credit), 2)
        total_intersol_vol = round(intersol_debit, 2)

        transferred_emps_list = []
        for r in transferred_slips_rows:
            s_id, s_num, e_id, e_name, from_id, from_name, from_sol, to_id, to_name, to_sol, d_from, d_to, p_note, s_gross, s_net = r
            emp_intersol = 0.0
            for i_sol, i_flag, i_amt, i_part in intersol_entry_rows:
                if str(e_name).lower() in str(i_part).lower() and i_flag == 'D':
                    emp_intersol = round(float(i_amt or 0.0), 2)
                    break
            if emp_intersol == 0.0 and len(intersol_entry_rows) > 0:
                emp_intersol = round(float(intersol_entry_rows[0][2] or 0.0), 2)

            transferred_emps_list.append({
                'slip_id': s_id,
                'slip_number': s_num or _('Draft Slip'),
                'employee_id': e_id,
                'employee_name': e_name,
                'origin_sol': from_sol or 'N/A',
                'origin_ou_name': from_name or _('Origin Branch'),
                'dest_sol': to_sol or 'N/A',
                'dest_ou_name': to_name or _('Destination Branch'),
                'days_from': d_from or 15,
                'days_to': d_to or 15,
                'gross_amount': round(float(s_gross or 0.0), 2),
                'net_amount': round(float(s_net or 0.0), 2),
                'intersol_amount': emp_intersol,
                'intersol_account': '0127020021',
                'note': p_note or '',
                'status': 'Balanced' if intersol_diff == 0.0 else 'Unbalanced',
            })

        transfers_payload = {
            'count': len(transferred_emps_list),
            'total_intersol': total_intersol_vol,
            'is_balanced': (intersol_diff == 0.0),
            'difference': intersol_diff,
            'transferred_employees': transferred_emps_list,
        }

        # -------------------------------------------------------------
        # 4e. Cash Indemnity 4-Part Intelligence & Clearing Account Audit
        # -------------------------------------------------------------
        self.env.cr.execute("""
            SELECT 
                l.id,
                e.id as emp_id,
                e.name as emp_name,
                COALESCE(l.amount, 0) as adj_amount,
                COALESCE(l.ciamount, 0) as ci_amount,
                COALESCE(l.tax_amount, 0) as tax_amount,
                COALESCE(l.salary_amount, 0) as sal_amount,
                COALESCE(l.net_amount, 0) as net_amount,
                COALESCE(l.balance, 0) as balance
            FROM hr_payroll_adjustment_line l
            JOIN hr_payroll_adjustment a ON a.id = l.adjustment_id
            JOIN hr_employee e ON e.id = l.employee_id
            WHERE a.period_id = %s
              AND (l.code IN ('CIAB', 'CIA', 'CIA-ALL', 'CASH_INDEMNITY') OR a.name ILIKE '%%Cash Indemnity%%')
            ORDER BY e.name
        """, (pid,))
        cia_rows = self.env.cr.fetchall()

        self.env.cr.execute("""
            SELECT flag, SUM(amount)
            FROM bunna_payroll_journal_entry
            WHERE period_id = %s AND account LIKE '%%0127020305'
            GROUP BY flag
        """, (pid,))
        clearing_lines = dict(self.env.cr.fetchall())
        clearing_debit = round(float(clearing_lines.get('D', 0.0)), 2)
        clearing_credit = round(float(clearing_lines.get('C', 0.0)), 2)
        clearing_diff = round(abs(clearing_debit - clearing_credit), 2)

        cia_records = []
        tot_adj = 0.0
        tot_cia = 0.0
        tot_tax = 0.0
        tot_sal = 0.0
        for r in cia_rows:
            l_id, e_id, e_name, a_amt, c_amt, t_amt, s_amt, n_amt, b_amt = r
            f_adj = round(float(a_amt or 0.0), 2)
            f_cia = round(float(c_amt or 0.0), 2)
            f_tax = round(float(t_amt or 0.0), 2)
            f_sal = round(float(s_amt or 0.0), 2)
            tot_adj += f_adj
            tot_cia += f_cia
            tot_tax += f_tax
            tot_sal += f_sal
            cia_records.append({
                'id': l_id,
                'employee_id': e_id,
                'employee_name': e_name,
                'adj_amount': f_adj,
                'ci_amount': f_cia,
                'tax_amount': f_tax,
                'sal_amount': f_sal,
                'clearing_status': 'Cleared (0.00 ETB)' if round(f_adj - (f_cia + f_tax + f_sal), 2) == 0.0 else 'Unbalanced',
            })

        if not cia_records and cash_indemnity_amount > 0:
            tot_cia = round(cash_indemnity_amount, 2)

        cash_indemnity_intel = {
            'total_adj': round(tot_adj, 2),
            'total_cia': round(tot_cia, 2),
            'total_tax': round(tot_tax, 2),
            'total_sal': round(tot_sal, 2),
            'clearing_account': '0127020305',
            'clearing_debit': clearing_debit,
            'clearing_credit': clearing_credit,
            'clearing_diff': clearing_diff,
            'is_cleared': (clearing_diff == 0.0),
            'records': cia_records,
        }

        # -------------------------------------------------------------
        # 5. Pre-Payroll CBS Adjustments Integration Status
        # -------------------------------------------------------------
        od_asbeza_synced = bool(od_asbeza_amount > 0)
        cash_indemnity_synced = bool(cash_indemnity_amount > 0)

        cbs_config_active = False
        try:
            self.env.cr.execute("""
                SELECT count(*) FROM cbs_integration WHERE environment = 'CBS' AND status = 'true';
            """)
            cbs_config_active = bool((self.env.cr.fetchone() or [0])[0] > 0)
        except Exception:
            cbs_config_active = False

        # -------------------------------------------------------------
        # 6. End-to-End Payroll Process Stepper (7 Stages)
        # -------------------------------------------------------------
        self.env.cr.execute("""
            SELECT
                COUNT(*) FILTER (WHERE state IN (
                    'audited', 'AUDITED',
                    'CBSTRANSFERRED', 'cbs_transferred',
                    'GROUPED', 'VALIDATED', 'VALIDATION_FAILED',
                    'PROCESSING', 'IN_PROGRESS', 'POSTED', 'PARTIAL', 'COMPLETED', 'FAILED', 'TIMEOUT'
                )),
                COUNT(*) FILTER (WHERE state IN (
                    'CBSTRANSFERRED', 'cbs_transferred',
                    'GROUPED', 'VALIDATED', 'VALIDATION_FAILED',
                    'PROCESSING', 'IN_PROGRESS', 'POSTED', 'PARTIAL', 'COMPLETED', 'FAILED', 'TIMEOUT'
                ))
            FROM bunna_payroll_journal_entry
            WHERE period_id = %s
        """, (pid,))
        audited_entries_count, transferred_entries_count = self.env.cr.fetchone() or (0, 0)

        self.env.cr.execute("""
            SELECT
                COUNT(*),
                COUNT(*) FILTER (WHERE status IN ('POSTED', 'COMPLETED'))
            FROM payroll_cbs_bulk
            WHERE period_id = %s
        """, (pid,))
        total_bulks_count, posted_bulks_count = self.env.cr.fetchone() or (0, 0)

        st1_done = od_asbeza_synced or cash_indemnity_synced or (total_slips > 0)
        st2_done = total_slips > 0 and (done_slips == total_slips)
        st3_done = total_entries_count > 0 and (audited_entries_count == total_entries_count)
        st4_done = total_entries_count > 0 and cbs_is_balanced
        st5_done = total_entries_count > 0 and (transferred_entries_count == total_entries_count)
        st6_done = total_bulks_count > 0 and (posted_bulks_count == total_bulks_count)
        st7_done = selected_period.state == 'closed'

        completed_steps = sum([1 for s in (st1_done, st2_done, st3_done, st4_done, st5_done, st6_done, st7_done) if s])
        overall_progress = int(round((completed_steps / 7.0) * 100))

        stepper = [
            {
                'step': 1,
                'id': 'pre_sync',
                'title': _('Pre-Check & CBS Sync'),
                'subtitle': _('Accounts, OD & Indemnity'),
                'status': 'completed' if st1_done else 'active',
                'icon': 'fa-cloud-download',
                'desc': _('OD/ASBEZA: %s | Indemnity: %s') % (
                    _('Synced') if od_asbeza_synced else _('Ready'),
                    _('Synced') if cash_indemnity_synced else _('Ready')
                ),
                'action_name': 'open_period_form' if selected_period.state == 'closed' else 'open_fetch_indemnity_wizard',
            },
            {
                'step': 2,
                'id': 'batches_payslips',
                'title': _('Batches & Payslips'),
                'subtitle': _('%s Batches | %s/%s Done') % (total_batches, done_slips, total_slips),
                'status': 'completed' if st2_done else ('active' if st1_done else 'pending'),
                'icon': 'fa-calculator',
                'desc': _('%s Done, %s Draft/Waiting') % (done_slips, draft_slips + waiting_slips),
                'action_name': 'open_payslips_list' if total_batches > 0 or selected_period.state == 'closed' else 'open_auto_batch_wizard',
            },
            {
                'step': 3,
                'id': 'summary_audit',
                'title': _('Summary & Audit'),
                'subtitle': _('Audited: %s / %s') % (audited_entries_count, total_entries_count),
                'status': 'completed' if st3_done else ('active' if st2_done else 'pending'),
                'icon': 'fa-check-square-o',
                'desc': _('All entries audited') if st3_done else _('Run Summary Report to mark Audited'),
                'action_name': 'open_summary_report_wizard',
            },
            {
                'step': 4,
                'id': 'cbs_journal',
                'title': _('CBS Journal & Validate'),
                'subtitle': _('%s entries generated') % total_entries_count,
                'status': 'completed' if st4_done else ('active' if st2_done else 'pending'),
                'icon': 'fa-balance-scale',
                'desc': _('Balanced: %s (Diff: %s ETB)') % (_('YES') if cbs_is_balanced else _('NO'), cbs_diff),
                'action_name': 'open_journal_entries_list' if total_entries_count > 0 or selected_period.state == 'closed' else 'open_journal_wizard',
            },
            {
                'step': 5,
                'id': 'cbs_transfer',
                'title': _('Transfer to CBS'),
                'subtitle': _('%s / %s Transferred') % (transferred_entries_count, total_entries_count),
                'status': 'completed' if st5_done else ('active' if st4_done else 'pending'),
                'icon': 'fa-cloud-upload',
                'desc': _('Transferred to Finacle') if st5_done else _('Ready to transfer'),
                'action_name': 'open_journal_entries_list',
            },
            {
                'step': 6,
                'id': 'cbs_bulk_posting',
                'title': _('CBS Bulk & Posting'),
                'subtitle': _('%s / %s Bulks Posted') % (posted_bulks_count, total_bulks_count),
                'status': 'completed' if st6_done else ('active' if st5_done else 'pending'),
                'icon': 'fa-cubes',
                'desc': _('All bulks posted to Finacle') if st6_done else (_('%s Bulk(s) pending post') % (total_bulks_count - posted_bulks_count) if total_bulks_count > 0 else _('Generate Bulk & Post')),
                'action_name': 'open_cbs_bulk_list',
            },
            {
                'step': 7,
                'id': 'period_status',
                'title': _('Period Status'),
                'subtitle': _('State: %s') % selected_period.state.upper(),
                'status': 'completed' if st7_done else ('active' if st6_done else 'pending'),
                'icon': 'fa-lock' if st7_done else 'fa-unlock',
                'desc': _('Closed by CBS Posting API') if st7_done else _('Auto-closes when all bulks post'),
                'action_name': 'open_period_form',
            },
        ]

        # -------------------------------------------------------------
        # 7. Employee Payroll Coverage & Eligibility Intelligence (Bulk Queries)
        # -------------------------------------------------------------
        company_id = selected_period.company_id.id if selected_period.company_id else self.env.company.id

        # 1. Total Active & Archived Employees in Company
        self.env.cr.execute("""
            SELECT COUNT(*)
            FROM hr_employee
            WHERE active = true AND (company_id IS NULL OR company_id = %s)
        """, (company_id,))
        total_active_emp_count = (self.env.cr.fetchone() or [0])[0]

        self.env.cr.execute("""
            SELECT COUNT(*)
            FROM hr_employee
            WHERE active = false AND (company_id IS NULL OR company_id = %s)
        """, (company_id,))
        total_archived_emp_count = (self.env.cr.fetchone() or [0])[0]

        # 2. Employees With Payslip in this Period
        emp_with_slip_count = unique_employees

        # 3. Employees Without Payslip in this Period (Bulk SQL)
        missing_emps = []
        try:
            self.env.cr.execute("""
                SELECT 
                    e.id,
                    e.name,
                    d.name AS dept_raw,
                    e.job_name AS job_raw
                FROM hr_employee e
                LEFT JOIN hr_department d ON d.id = e.department_id
                WHERE e.active = true
                  AND (e.company_id IS NULL OR e.company_id = %s)
                  AND e.id NOT IN (
                      SELECT DISTINCT employee_id 
                      FROM hr_payslip 
                      WHERE period_id = %s AND employee_id IS NOT NULL
                  )
                ORDER BY e.name
            """, (company_id, pid))
            missing_emps = self.env.cr.fetchall()
        except Exception as e:
            _logger.warning("Could not fetch missing employees for dashboard: %s", e)
            missing_emps = []
        emp_without_slip_count = len(missing_emps)

        missing_breakdown = {
            'unbatched_eligible': 0,
            'on_leave': 0,
            'no_contract': 0,
            'draft_contract': 0,
            'future_hire': 0,
            'contract_ended': 0,
        }
        missing_employees_list = []
        p_from = selected_period.date_from
        p_to = selected_period.date_to

        missing_emp_ids = [r[0] for r in missing_emps]
        versions_by_emp = {}
        leaves_by_emp = {}
        if missing_emp_ids:
            # Fetch HR versions/contracts
            self.env.cr.execute("""
                SELECT 
                    employee_id,
                    id,
                    name,
                    contract_date_start,
                    contract_date_end,
                    active,
                    state
                FROM hr_version
                WHERE employee_id IN %s
                ORDER BY employee_id, contract_date_start DESC NULLS LAST, id DESC
            """, (tuple(missing_emp_ids),))
            for v_row in self.env.cr.fetchall():
                emp_id = v_row[0]
                if emp_id not in versions_by_emp:
                    versions_by_emp[emp_id] = []
                versions_by_emp[emp_id].append({
                    'id': v_row[1],
                    'name': v_row[2],
                    'contract_date_start': v_row[3],
                    'contract_date_end': v_row[4],
                    'active': v_row[5],
                    'state': v_row[6],
                })

            # Fetch approved Leave Without Pay (LWOP) & Suspense Leave overlapping period
            if p_from and p_to:
                try:
                    p_from_dt = datetime(p_from.year, p_from.month, p_from.day, 0, 0, 0)
                    p_to_dt = datetime(p_to.year, p_to.month, p_to.day, 23, 59, 59)
                    self.env.cr.execute("""
                        SELECT 
                            l.employee_id,
                            lt.name,
                            l.date_from,
                            l.date_to,
                            l.state
                        FROM hr_leave l
                        JOIN hr_leave_type lt ON lt.id = l.holiday_status_id
                        WHERE l.employee_id IN %s
                          AND l.state IN ('validate', 'validate1', 'confirm')
                          AND l.date_from <= %s AND l.date_to >= %s
                          AND (
                              lt.is_lwp = true
                              OR lt.unpaid = true
                              OR lt.name::text ILIKE '%%without pay%%'
                              OR lt.name::text ILIKE '%%suspens%%'
                          )
                        ORDER BY l.date_from DESC
                    """, (tuple(missing_emp_ids), p_to_dt, p_from_dt))
                    for l_row in self.env.cr.fetchall():
                        emp_id = l_row[0]
                        if emp_id not in leaves_by_emp:
                            leaves_by_emp[emp_id] = []
                        leaves_by_emp[emp_id].append({
                            'leave_type': _extract_name(l_row[1], _('Leave Without Pay / Suspense')),
                            'date_from': l_row[2],
                            'date_to': l_row[3],
                            'state': l_row[4],
                        })
                except Exception as e:
                    _logger.warning("Could not fetch LWOP / suspense leaves for missing employees: %s", e)

        for emp_id, emp_name, dept_raw, job_raw in missing_emps:
            dept_name = _extract_name(dept_raw, _('Unassigned'))
            job_name = _extract_name(job_raw, _('N/A'))
            versions = versions_by_emp.get(emp_id, [])
            leaves = leaves_by_emp.get(emp_id, [])

            reason_key = 'no_contract'
            reason_label = _('No Contract Defined')
            reason_badge = 'bpd-pill-error'
            details = _('Employee has no contract/version record.')

            if leaves:
                # Employee is on Leave Without Pay or Suspense Leave during this period
                l_info = leaves[0]
                l_from_str = l_info['date_from'].strftime('%b %d') if l_info['date_from'] else ''
                l_to_str = l_info['date_to'].strftime('%b %d') if l_info['date_to'] else ''
                reason_key = 'on_leave'
                reason_label = _('Leave Without Pay / Suspense')
                reason_badge = 'bpd-pill-purple'
                details = _('On approved %s (%s - %s). Zero salary entitlement.') % (
                    l_info['leave_type'], l_from_str, l_to_str
                )
            elif not versions:
                reason_key = 'no_contract'
                reason_label = _('No Contract Defined')
                reason_badge = 'bpd-pill-error'
                details = _('No contract record found in HR.')
            else:
                overlapping = [
                    v for v in versions if (
                        (not v['contract_date_start'] or (p_to and v['contract_date_start'] <= p_to)) and
                        (not v['contract_date_end'] or (p_from and v['contract_date_end'] >= p_from))
                    )
                ]

                if overlapping:
                    active_running = [
                        v for v in overlapping if v['active'] and v['state'] in ('open', 'running', 'draft')
                    ]
                    if active_running:
                        reason_key = 'unbatched_eligible'
                        reason_label = _('Eligible (Not in Batch)')
                        reason_badge = 'bpd-pill-warning'
                        v_name = active_running[0]['name'] or _("Contract")
                        details = _('Active contract (%s), but omitted or manually removed from payslip batch.') % v_name
                    else:
                        reason_key = 'draft_contract'
                        reason_label = _('Contract Inactive / Draft')
                        reason_badge = 'bpd-pill-error'
                        details = _('Contract exists but is inactive, draft, or cancelled.')
                else:
                    latest_v = versions[0]
                    if latest_v['contract_date_start'] and p_to and latest_v['contract_date_start'] > p_to:
                        reason_key = 'future_hire'
                        reason_label = _('New Hire (After Period)')
                        reason_badge = 'bpd-pill-info'
                        details = _('Hired on %s (after period end %s).') % (latest_v['contract_date_start'], p_to)
                    elif latest_v['contract_date_end'] and p_from and latest_v['contract_date_end'] < p_from:
                        reason_key = 'contract_ended'
                        reason_label = _('Separated Before Period')
                        reason_badge = 'bpd-pill-secondary'
                        details = _('Contract ended on %s (prior to period start %s).') % (latest_v['contract_date_end'], p_from)
                    else:
                        reason_key = 'no_contract'
                        reason_label = _('No Active Period Contract')
                        reason_badge = 'bpd-pill-secondary'
                        details = _('No contract covering period dates.')

            missing_breakdown[reason_key] = missing_breakdown.get(reason_key, 0) + 1

            missing_employees_list.append({
                'id': emp_id,
                'name': emp_name,
                'department': dept_name,
                'job': job_name,
                'reason_key': reason_key,
                'reason_label': reason_label,
                'reason_badge': reason_badge,
                'details': details,
            })

        # 4. Comprehensive Processed Payslips Classification (Full, Proportional, Partial)
        all_processed_slips_list = []
        proportional_slips_list = []
        partial_slips_list = []
        full_slips_list = []

        try:
            self.env.cr.execute("""
                SELECT 
                    p.id,
                    p.number,
                    e.id AS emp_id,
                    e.name AS emp_name,
                    d.name AS dept_raw,
                    p.payment_type,
                    p.is_proportional,
                    p.is_partition,
                    p.has_ou_transfer,
                    COALESCE(p.proportional_days, 30),
                    p.proportional_note,
                    COALESCE(wd.total_days, 0) as wd_days,
                    COALESCE(net.amount, 0) as net_amount,
                    v.contract_date_start,
                    v.contract_date_end
                FROM hr_payslip p
                JOIN hr_employee e ON e.id = p.employee_id
                LEFT JOIN hr_department d ON d.id = e.department_id
                LEFT JOIN hr_version v ON v.id = p.version_id
                LEFT JOIN (
                    SELECT payslip_id, SUM(number_of_days) as total_days
                    FROM hr_payslip_worked_days
                    GROUP BY payslip_id
                ) wd ON wd.payslip_id = p.id
                LEFT JOIN (
                    SELECT pl.slip_id, SUM(pl.amount) as amount
                    FROM hr_payslip_line pl
                    LEFT JOIN hr_salary_rule_category rc ON rc.id = pl.category_id
                    WHERE pl.code = 'NET' OR rc.code = 'NET'
                    GROUP BY pl.slip_id
                ) net ON net.slip_id = p.id
                WHERE p.period_id = %s
                ORDER BY p.id
            """, (pid,))
            slip_rows = self.env.cr.fetchall()
        except Exception as e:
            _logger.warning("Error fetching processed payslips: %s", e)
            slip_rows = []

        for row in slip_rows:
            (s_id, s_num, emp_id, emp_name, dept_raw, p_payment_type, is_prop, is_part, 
             has_ou_trans, prop_days, prop_note, wd_days, net_amt, c_start, c_end) = row
            
            dept_name = _extract_name(dept_raw, _('Unassigned'))
            slip_num = s_num or _('Draft Slip')
            
            # Classification: Proportional vs Partial vs Full
            if p_payment_type == 'proportional' or is_prop or has_ou_trans:
                cat_key = 'proportional'
                cat_label = _('Proportional')
                badge_class = 'bpd-pill-amber'
                reason_desc = prop_note or _('Operating unit transfer or mid-period movement')
            elif p_payment_type == 'partial' or is_part or (prop_days and prop_days < 30):
                cat_key = 'partial'
                cat_label = _('Partial Payment')
                badge_class = 'bpd-pill-info'
                reason_desc = prop_note or (_('%s / 30 days worked') % int(prop_days or wd_days or 0))
            else:
                cat_key = 'full'
                cat_label = _('Full Payment')
                badge_class = 'bpd-pill-success'
                reason_desc = _('Standard full monthly salary (30/30 days)')

            slip_dict = {
                'id': s_id,
                'number': slip_num,
                'employee_id': emp_id,
                'employee_name': emp_name,
                'department': dept_name,
                'category_key': cat_key,
                'category_label': cat_label,
                'badge_class': badge_class,
                'reason': reason_desc,
                'contract_start': str(c_start) if c_start else '',
                'contract_end': str(c_end) if c_end else '',
                'worked_days': prop_days or wd_days or 30,
                'net_amount': round(float(net_amt or 0.0), 2),
            }

            all_processed_slips_list.append(slip_dict)
            if cat_key == 'proportional':
                proportional_slips_list.append(slip_dict)
            elif cat_key == 'partial':
                partial_slips_list.append(slip_dict)
            else:
                full_slips_list.append(slip_dict)

        full_payment_count = len(full_slips_list)
        proportional_count = len(proportional_slips_list)
        partial_payment_count = len(partial_slips_list)

        full_payment_pct = round((full_payment_count / emp_with_slip_count * 100), 1) if emp_with_slip_count > 0 else 0
        prop_payment_pct = round((proportional_count / emp_with_slip_count * 100), 1) if emp_with_slip_count > 0 else 0
        part_payment_pct = round((partial_payment_count / emp_with_slip_count * 100), 1) if emp_with_slip_count > 0 else 0

        # -------------------------------------------------------------
        # 8. Recent Batches Table (Top 5 - Single Bulk SQL Query)
        # -------------------------------------------------------------
        self.env.cr.execute("""
            SELECT 
                b.id,
                b.name,
                b.state,
                b.date_start,
                b.date_end,
                COUNT(p.id) as slip_count,
                COALESCE(SUM(net.amount), 0) as net_amount
            FROM hr_payslip_run b
            LEFT JOIN hr_payslip p ON p.payslip_run_id = b.id
            LEFT JOIN (
                SELECT pl.slip_id, SUM(pl.amount) as amount
                FROM hr_payslip_line pl
                LEFT JOIN hr_salary_rule_category rc ON rc.id = pl.category_id
                WHERE pl.code = 'NET' OR rc.code = 'NET'
                GROUP BY pl.slip_id
            ) net ON net.slip_id = p.id
            WHERE b.period_id = %s
            GROUP BY b.id, b.name, b.state, b.date_start, b.date_end
            ORDER BY b.id DESC
            LIMIT 5
        """, (pid,))
        batch_rows = self.env.cr.fetchall()
        recent_batches = []
        state_labels = {
            'draft': _('Draft'),
            'close': _('Closed'),
            'done': _('Confirmed'),
            'cancel': _('Cancelled'),
        }
        for b_id, b_name, b_state, b_dstart, b_dend, b_slip_count, b_net in batch_rows:
            recent_batches.append({
                'id': b_id,
                'name': b_name or '',
                'state': b_state,
                'state_label': state_labels.get(b_state, (b_state or '').capitalize()),
                'slip_count': b_slip_count,
                'net_amount': round(float(b_net or 0.0), 2),
                'date_start': str(b_dstart) if b_dstart else '',
                'date_end': str(b_dend) if b_dend else '',
            })

        # Return full payload
        return {
            'has_data': True,
            'all_periods': periods_list,
            'selected_period': period_info,
            'overall_progress': overall_progress,
            'stepper': stepper,
            'kpis': {
                'gross_salary': round(gross_salary, 2),
                'net_salary': round(net_salary, 2),
                'total_deductions': round(total_deduction, 2),
                'basic_salary': round(basic_salary, 2),
                'total_allowances': round(total_allowance, 2),
                'total_employer_cost': round(total_employer_cost, 2),
                'tax_amount': round(tax_amount, 2),
                'pension_emp': round(pension_emp, 2),
                'pension_comp': round(pension_comp, 2),
                'pf_emp': round(pf_emp, 2),
                'pf_comp': round(pf_comp, 2),
                'od_asbeza_amount': round(od_asbeza_amount, 2),
                'cash_indemnity_amount': round(cash_indemnity_amount, 2),
                'cost_sharing_amount': round(cost_sharing_amount, 2),
                'labour_union_amount': round(labour_union_amount, 2),
                'loans_amount': round(loans_amount, 2),
                'total_employees': unique_employees,
                'total_slips': total_slips,
                'done_slips': done_slips,
                'waiting_slips': waiting_slips,
                'draft_slips': draft_slips,
                'cancelled_slips': cancelled_slips,
                'total_batches': total_batches,
                'done_batches': done_batches,
                'draft_batches': draft_batches,
            },
            'cbs_journal': {
                'total_entries': total_entries_count,
                'total_debit': round(total_debit, 2),
                'total_credit': round(total_credit, 2),
                'difference': cbs_diff,
                'is_balanced': cbs_is_balanced,
                'groups': journal_groups,
            },
            'sol_matrix': sol_matrix,
            'banking_split': banking_split,
            'transfers': transfers_payload,
            'cash_indemnity_intel': cash_indemnity_intel,
            'cbs_integration': {
                'active': cbs_config_active,
                'od_asbeza_synced': od_asbeza_synced,
                'cash_indemnity_synced': cash_indemnity_synced,
            },
            'coverage': {
                'total_workforce': total_active_emp_count,
                'archived_count': total_archived_emp_count,
                'with_slip_count': emp_with_slip_count,
                'with_slip_percentage': round((emp_with_slip_count / total_active_emp_count * 100), 1) if total_active_emp_count > 0 else 0,
                'without_slip_count': emp_without_slip_count,
                'without_slip_percentage': round((emp_without_slip_count / total_active_emp_count * 100), 1) if total_active_emp_count > 0 else 0,
                'full_payment_count': full_payment_count,
                'full_payment_percentage': full_payment_pct,
                'proportional_count': proportional_count,
                'proportional_percentage': prop_payment_pct,
                'partial_payment_count': partial_payment_count,
                'partial_payment_percentage': part_payment_pct,
                'missing_breakdown': missing_breakdown,
                'missing_employees': missing_employees_list,
                'processed_slips': all_processed_slips_list,
                'proportional_slips': proportional_slips_list,
                'partial_slips': partial_slips_list,
                'full_slips': full_slips_list,
            },
            'recent_batches': recent_batches,
        }


class HrPayrollPeriod(models.Model):
    _inherit = 'hr.payroll.period'

    @api.model
    def get_payroll_dashboard_data(self, period_id=None):
        """Bridge method to expose dashboard metrics on hr.payroll.period."""
        return self.env['bunna.payroll.dashboard'].get_dashboard_data(period_id=period_id)
