# -*- coding: utf-8 -*-
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from odoo import models, api, fields


class HrResignationDashboard(models.AbstractModel):
    _name = 'hr.resignation.dashboard'
    _description = 'HR Resignation Dashboard'

    @api.model
    def _resolve_period_dates(self, period='all', date_from=None, date_to=None):
        """Resolve (start_date, end_date, label) for the selected dashboard period."""
        today = fields.Date.context_today(self)
        period = (period or 'all').strip().lower()

        if period == 'today':
            return today, today, today.strftime('%b %d, %Y')
        if period == 'this_week':
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=6)
            return start, end, f"{start.strftime('%b %d')} – {end.strftime('%b %d, %Y')}"
        if period == 'this_month':
            start = today.replace(day=1)
            end = start + relativedelta(months=1, days=-1)
            return start, end, start.strftime('%B %Y')
        if period == 'custom':
            d_from = fields.Date.from_string(date_from) if date_from else None
            d_to = fields.Date.from_string(date_to) if date_to else None
            if d_from and d_to and d_from > d_to:
                d_from, d_to = d_to, d_from
            if d_from and d_to:
                lbl = f"{d_from.strftime('%b %d, %Y')} – {d_to.strftime('%b %d, %Y')}"
            elif d_from:
                lbl = f"From {d_from.strftime('%b %d, %Y')}"
            elif d_to:
                lbl = f"Until {d_to.strftime('%b %d, %Y')}"
            else:
                lbl = "Custom Date Range"
            return d_from, d_to, lbl
        return None, None, "All Time"

    @api.model
    def get_dashboard_data(self, period='all', date_from=None, date_to=None, sep_type_id=False):
        Resignation = self.env['hr.resignation']
        Settlement = self.env['hr.resignation.settlement']
        Clearance = self.env['hr.resignation.clearance']

        d_from, d_to, period_label = self._resolve_period_dates(period=period, date_from=date_from, date_to=date_to)

        res_date_domain = []
        rel_date_domain = []
        if d_from:
            res_date_domain.append(('application_date', '>=', d_from))
            rel_date_domain.append(('resignation_id.application_date', '>=', d_from))
        if d_to:
            res_date_domain.append(('application_date', '<=', d_to))
            rel_date_domain.append(('resignation_id.application_date', '<=', d_to))

        if sep_type_id and str(sep_type_id).lower() != 'all':
            try:
                sep_id = int(sep_type_id)
                res_date_domain.append(('resignation_type_id', '=', sep_id))
                rel_date_domain.append(('resignation_id.resignation_type_id', '=', sep_id))
            except (TypeError, ValueError):
                pass

        # Metrics
        total_requests = Resignation.search_count(res_date_domain)
        draft_requests = Resignation.search_count(res_date_domain + [('state', 'in', ['draft', 'submitted'])])
        manager_reviewed = Resignation.search_count(res_date_domain + [('state', '=', 'submitted')])
        approved_count = Resignation.search_count(res_date_domain + [('state', 'in', ['approved', 'release_date_set', 'handover_completed'])])
        clearance_in_progress = Resignation.search_count(res_date_domain + [('state', '=', 'clearance_in_progress')])
        cleared_awaiting_settlement = Resignation.search_count(res_date_domain + [('state', '=', 'cleared'), ('settlement_id', '=', False)])
        settled_recs = Resignation.search(res_date_domain + [('state', '=', 'settled')])
        liability_due_recs = settled_recs.filtered(
            lambda r: r.settlement_id and (
                r.settlement_id.state == 'liability_due'
                or (not r.settlement_id.liability_subsequent_settled and (r.settlement_id.employee_liability_remaining or 0.0) >= 0.01)
            )
        )
        payment_completed_recs = settled_recs - liability_due_recs
        partial_od_recs = payment_completed_recs.filtered(lambda r: r.is_certificate_blocked_by_debt)
        completed_recs = Resignation.search(res_date_domain + [('state', '=', 'completed')])
        liability_due_count = len(liability_due_recs)
        partial_od_count = len(partial_od_recs)
        payment_completed = len(payment_completed_recs)
        completed_requests = len(completed_recs)

        # Settlement metrics (settlement records filtered by linked resignation application_date)
        settlement_in_progress = Settlement.search_count(rel_date_domain + [('state', 'in', ['draft', 'waiting_audit'])])
        waiting_payment = Settlement.search_count(rel_date_domain + [('state', '=', 'waiting_payment')])

        pending_clearances = Clearance.search(rel_date_domain + [('state', '=', 'pending')])
        pending_clearances._compute_is_overdue() # Force SLA check update in DB
        overdue_clearances = Clearance.search_count(rel_date_domain + [('is_overdue', '=', True), ('state', '=', 'pending')])

        # Charts Data

        # 1. Pie Chart: Resignations by Type
        pie_data = []
        pie_labels = []
        all_types = self.env['hr.separation.type'].search([])
        types_group = Resignation._read_group(
            domain=res_date_domain,
            groupby=['resignation_type_id'],
            aggregates=['__count'],
        )
        type_counts = {rtype.id: count for (rtype, count) in types_group if rtype}

        for rtype in all_types:
            pie_labels.append(rtype.name)
            pie_data.append(type_counts.get(rtype.id, 0))

        # 2. Bar Chart: Resignations by Department (top 10)
        bar_data = []
        bar_labels = []
        depts_group = Resignation._read_group(
            domain=res_date_domain,
            groupby=['department_id'],
            aggregates=['__count'],
            order='__count desc',
            limit=10,
        )
        for (department, count) in depts_group:
            bar_labels.append(department.name if department else 'No Department')
            bar_data.append(count)

        # 3. Bar Chart: Pending Clearances by Work Unit (Bottlenecks)
        clearance_bar_data = []
        clearance_bar_labels = []
        clearance_bottlenecks = []
        work_unit_group = Clearance._read_group(
            domain=rel_date_domain + [('state', '=', 'pending')],
            groupby=['work_unit_id'],
            aggregates=['__count'],
            order='__count desc',
            limit=5,
        )
        for (wu, count) in work_unit_group:
            clearance_bar_labels.append(wu.name if wu else 'Unknown')
            clearance_bar_data.append(count)
            if wu:
                clearance_bottlenecks.append({
                    'id': wu.id,
                    'name': wu.name,
                    'pending_count': count,
                })

        # 4. Recent Resignations for Dashboard Table
        recent_resignations = []
        for r in Resignation.search(res_date_domain, order='id desc', limit=10):
            # SLA status
            clearance_pending = r.clearance_line_ids.filtered(lambda c: c.state == 'pending')
            if any(c.is_overdue for c in clearance_pending):
                sla_status = 'overdue'
            elif r.is_certificate_blocked_by_debt:
                sla_status = 'in_progress'
            elif r.state == 'completed':
                sla_status = 'completed'
            elif r.state in ['clearance_in_progress', 'cleared']:
                sla_status = 'in_progress'
            else:
                sla_status = 'normal'

            state_labels = dict(r._fields['state'].selection)
            state_lbl = state_labels.get(r.state, r.state.title() if r.state else '')
            if r.state in ('settled', 'completed') and r.settlement_id and (
                r.settlement_id.state == 'liability_due'
                or (not r.settlement_id.liability_subsequent_settled and (r.settlement_id.employee_liability_remaining or 0.0) >= 0.01)
            ):
                state_lbl = 'Liability Due (Employee Owes)'
            elif r.state in ('settled', 'completed') and r.is_certificate_blocked_by_debt:
                state_lbl = 'Partial Payment (OD Left)'
            emp_sudo = r.employee_id.sudo()
            recent_resignations.append({
                'id': r.id,
                'name': r.name or f'RES/{r.id}',
                'employee_name': r.employee_sudo_name or 'Unknown',
                'job_title': r.job_id.name or (emp_sudo.job_id.name if emp_sudo.job_id else ''),
                'department': r.department_id.name or 'No Department',
                'resignation_type': r.resignation_type_id.name or 'Resignation',
                'expected_date': str(r.release_date or r.expected_last_day) if r.release_date or r.expected_last_day else '',
                'state': r.state,
                'state_label': state_lbl,
                'sla_status': sla_status,
            })

        return {
            'period': {
                'key': period,
                'date_from': str(d_from) if d_from else '',
                'date_to': str(d_to) if d_to else '',
                'label': period_label,
            },
            'separation_types': [{'id': st.id, 'name': st.name} for st in all_types],
            'stats': {
                'total_requests': total_requests,
                'draft_requests': draft_requests,
                'manager_reviewed': manager_reviewed,
                'approved': approved_count,
                'clearance_in_progress': clearance_in_progress,
                'cleared_awaiting_settlement': cleared_awaiting_settlement,
                'settlement_in_progress': settlement_in_progress,
                'liability_due_count': liability_due_count,
                'partial_od_count': partial_od_count,
                'payment_completed': payment_completed,
                'completed_requests': completed_requests,
                'liability_due_ids': liability_due_recs.ids,
                'partial_od_ids': partial_od_recs.ids,
                'payment_completed_ids': payment_completed_recs.ids,
                'completed_ids': completed_recs.ids,
                'waiting_payment': waiting_payment,
                'overdue_clearances': overdue_clearances,
            },
            'charts': {
                'pie': {
                    'labels': pie_labels,
                    'data': pie_data,
                },
                'bar': {
                    'labels': bar_labels,
                    'data': bar_data,
                },
                'clearance_bar': {
                    'labels': clearance_bar_labels,
                    'data': clearance_bar_data,
                }
            },
            'recent_resignations': recent_resignations,
            'clearance_bottlenecks': clearance_bottlenecks,
        }