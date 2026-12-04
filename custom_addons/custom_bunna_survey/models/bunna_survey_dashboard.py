from datetime import timedelta

from odoo import api, fields, models


class BunnaSurveyDashboard(models.AbstractModel):
    """Data provider for the Bunna Survey & Anonymous Feedback OWL dashboard."""

    _name = 'bunna.survey.dashboard'
    _description = "Bunna Survey & Feedback Dashboard"

    @api.model
    def get_dashboard_data(self, survey_id=None, period='all'):
        """Return aggregated survey, assignment, and feedback metrics for the current user."""
        user = self.env.user
        is_survey_manager = user.has_group('survey.group_survey_manager')
        is_survey_admin = user.has_group('custom_bunna_survey.group_bunna_survey_admin')
        is_senior_management = user.has_group('custom_bunna_survey.group_bunna_senior_management')
        is_feedback_handler = user.has_group('custom_bunna_survey.group_bunna_feedback_handler')
        is_feedback_manager = user.has_group('custom_bunna_survey.group_bunna_feedback_manager')
        can_view_survey_analytics = is_survey_manager or is_senior_management

        today = fields.Date.context_today(self)
        date_from = self._get_period_start(today, period)
        selected_survey_id = int(survey_id) if survey_id else False

        my_surveys = self._get_my_surveys(user, today)
        my_total = len(my_surveys)
        my_done = sum(1 for m in my_surveys if m['status'] == 'completed')
        my_in_prog = sum(1 for m in my_surveys if m['status'] in ('started', 'in_progress'))
        my_not_started = sum(1 for m in my_surveys if m['status'] in ('assigned', 'not_started'))
        my_overdue = sum(1 for m in my_surveys if m['is_overdue'])
        my_kpis = {
            'total_assigned': my_total,
            'completed_count': my_done,
            'in_progress_count': my_in_prog,
            'not_started_count': my_not_started,
            'overdue_count': my_overdue,
            'completion_rate': round((my_done / my_total) * 100, 1) if my_total else 0.0,
        }

        data = {
            'permissions': {
                'is_survey_manager': can_view_survey_analytics,
                'is_survey_editor': is_survey_manager,
                'is_senior_management': is_senior_management,
                'is_survey_admin': is_survey_admin,
                'is_feedback_handler': is_feedback_handler,
                'is_feedback_manager': is_feedback_manager,
            },
            'surveys_list': self._get_surveys_list(can_view_survey_analytics),
            'my_surveys': my_surveys,
            'my_kpis': my_kpis,
        }

        if can_view_survey_analytics:
            data.update(self._get_survey_analytics(selected_survey_id, date_from, today))
        else:
            data['survey_kpis'] = {}
            data['survey_breakdown'] = []
            data['department_participation'] = []

        if is_feedback_handler:
            data.update(self._get_feedback_analytics(date_from))
        else:
            data['feedback_kpis'] = {}
            data['feedback_by_category'] = []
            data['feedback_by_priority'] = []
            data['recent_feedback'] = []

        return data

    def _get_period_start(self, today, period):
        if period == '30d':
            return fields.Datetime.to_datetime(today - timedelta(days=30))
        if period == '90d':
            return fields.Datetime.to_datetime(today - timedelta(days=90))
        return False

    def _get_surveys_list(self, is_survey_manager):
        if not is_survey_manager:
            return []
        surveys = self.env['survey.survey'].with_context(active_test=False).search_read(
            [], ['id', 'title', 'bunna_state'], order='create_date desc', limit=50,
        )
        return surveys

    def _get_my_surveys(self, user, today):
        inputs = self.env['survey.user_input'].sudo().search([
            ('bunna_assigned', '=', True),
            ('partner_id', '=', user.partner_id.id),
            ('survey_id.bunna_state', '!=', 'closed'),
            ('test_entry', '=', False),
        ], order='bunna_deadline asc, id desc', limit=12)
        result = []
        seen_survey_ids = set()
        for rec in inputs:
            seen_survey_ids.add(rec.survey_id.id)
            result.append({
                'id': rec.id,
                'survey_id': rec.survey_id.id,
                'title': rec.survey_id.title,
                'deadline': fields.Date.to_string(rec.bunna_deadline) if rec.bunna_deadline else False,
                'status': rec.bunna_status,
                'completion': round(rec.bunna_completion, 1),
                'start_url': rec.get_start_url(),
                'is_overdue': bool(rec.state != 'done' and rec.bunna_deadline and rec.bunna_deadline < today),
            })

        # Also include anonymous surveys assigned via bunna.survey.participation
        parts = self.env['bunna.survey.participation'].sudo().search([
            ('employee_id.user_id', '=', user.id),
            ('survey_id.bunna_state', '!=', 'closed'),
            ('survey_id', 'not in', list(seen_survey_ids)),
        ], order='deadline asc, id desc', limit=12)
        for p in parts:
            s = p.survey_id
            result.append({
                'id': f'p_{p.id}',
                'survey_id': s.id,
                'title': s.title,
                'deadline': fields.Date.to_string(p.deadline) if p.deadline else False,
                'status': p.state,
                'completion': 100.0 if p.state == 'completed' else (50.0 if p.state == 'in_progress' else 0.0),
                'start_url': f'/survey/start/{s.access_token}',
                'is_overdue': bool(p.state != 'completed' and p.deadline and p.deadline < today),
            })
        return result

    def _get_survey_analytics(self, selected_survey_id, date_from, today):
        Survey = self.env['survey.survey'].with_context(active_test=False)
        survey_domain = [('id', '=', selected_survey_id)] if selected_survey_id else []
        surveys = Survey.search(survey_domain, order='create_date desc')

        open_surveys = sum(1 for s in surveys if s.bunna_state == 'open')
        closed_surveys = sum(1 for s in surveys if s.bunna_state == 'closed')

        input_domain = [
            ('bunna_assigned', '=', True),
            ('test_entry', '=', False),
            ('survey_id.bunna_state', '!=', 'closed'),
        ]
        if selected_survey_id:
            input_domain.append(('survey_id', '=', selected_survey_id))
        if date_from:
            input_domain.append(('create_date', '>=', date_from))

        UserInput = self.env['survey.user_input']
        total_assigned = UserInput.search_count(input_domain)
        completed = UserInput.search_count(input_domain + [('state', '=', 'done')])
        in_progress = UserInput.search_count(input_domain + [('state', '=', 'in_progress')])
        not_started = UserInput.search_count(input_domain + [('state', '=', 'new')])
        overdue = UserInput.search_count(
            input_domain + [('state', '!=', 'done'), ('bunna_deadline', '<', today)])
        completion_rate = round((completed / total_assigned) * 100, 1) if total_assigned else 0.0

        # Per-survey breakdown (top 8 open surveys)
        open_list = [s for s in surveys if s.bunna_state == 'open'][:8]
        survey_breakdown = []
        if open_list:
            open_ids = [s.id for s in open_list]
            base_open = [
                ('bunna_assigned', '=', True),
                ('test_entry', '=', False),
                ('survey_id', 'in', open_ids),
            ]
            if date_from:
                base_open.append(('create_date', '>=', date_from))
            grouped = UserInput._read_group(base_open, ['survey_id', 'state'], ['__count'])
            counts = {}
            for survey_rec, state, cnt in grouped:
                bucket = counts.setdefault(survey_rec.id, {'total': 0, 'done': 0, 'in_progress': 0})
                bucket['total'] += cnt
                if state == 'done':
                    bucket['done'] += cnt
                elif state == 'in_progress':
                    bucket['in_progress'] += cnt

            overdue_grouped = UserInput._read_group(
                base_open + [('state', '!=', 'done'), ('bunna_deadline', '<', today)],
                ['survey_id'], ['__count'],
            )
            overdue_map = {survey_rec.id: cnt for survey_rec, cnt in overdue_grouped}

            for s in open_list:
                b = counts.get(s.id, {'total': 0, 'done': 0, 'in_progress': 0})
                tot = b['total']
                done = b['done']
                survey_breakdown.append({
                    'id': s.id,
                    'title': s.title,
                    'deadline': fields.Date.to_string(s.bunna_deadline) if s.bunna_deadline else False,
                    'total': tot,
                    'completed': done,
                    'in_progress': b['in_progress'],
                    'overdue': overdue_map.get(s.id, 0),
                    'rate': round((done / tot) * 100, 1) if tot else 0.0,
                })

        # Department participation (top 8 departments)
        dept_grouped = UserInput._read_group(
            input_domain + [('bunna_department_id', '!=', False)],
            ['bunna_department_id', 'state'],
            ['__count'],
        )
        dept_map = {}
        for dept_rec, state, cnt in dept_grouped:
            entry = dept_map.setdefault(
                dept_rec.id, {'id': dept_rec.id, 'name': dept_rec.name, 'total': 0, 'completed': 0})
            entry['total'] += cnt
            if state == 'done':
                entry['completed'] += cnt

        dept_list = sorted(dept_map.values(), key=lambda d: d['total'], reverse=True)
        # Anonymity guard: suppress small segments below min_group_size when viewing anonymous surveys
        min_group = 5
        is_anon = False
        if selected_survey_id:
            sel = Survey.browse(selected_survey_id)
            if sel.exists() and sel._bunna_is_anonymous():
                is_anon = True
                min_group = sel.bunna_min_group_size or 5
        if is_anon and dept_list:
            visible = []
            suppressed = {'id': 0, 'name': f'Other (< {min_group} responses)', 'total': 0, 'completed': 0}
            for d in dept_list:
                if d['total'] >= min_group:
                    visible.append(d)
                else:
                    suppressed['total'] += d['total']
                    suppressed['completed'] += d['completed']
            if suppressed['total']:
                visible.append(suppressed)
            dept_list = visible[:8]
        else:
            dept_list = dept_list[:8]

        for d in dept_list:
            d['rate'] = round((d['completed'] / d['total']) * 100, 1) if d['total'] else 0.0

        return {
            'survey_kpis': {
                'total_surveys': len(surveys),
                'open_surveys': open_surveys,
                'closed_surveys': closed_surveys,
                'total_assigned': total_assigned,
                'completed_count': completed,
                'in_progress_count': in_progress,
                'not_started_count': not_started,
                'overdue_count': overdue,
                'completion_rate': completion_rate,
            },
            'survey_breakdown': survey_breakdown,
            'department_participation': dept_list,
        }

    def _get_feedback_analytics(self, date_from):
        Feedback = self.env['bunna.feedback']
        domain = [('submitted_at', '>=', date_from)] if date_from else []

        state_grouped = Feedback._read_group(domain, ['state'], ['__count'])
        state_counts = {state: cnt for state, cnt in state_grouped}
        total = sum(state_counts.values())
        new_count = state_counts.get('submitted', 0)
        review_count = state_counts.get('review', 0)
        reviewed_count = state_counts.get('reviewed', 0)
        actioned_count = state_counts.get('actioned', 0)
        closed_count = state_counts.get('closed', 0)
        open_feedback = new_count + review_count + reviewed_count
        overdue_count = Feedback.search_count(domain + [('is_overdue', '=', True)])
        unassigned_count = Feedback.search_count(
            domain + [('handler_id', '=', False), ('state', 'in', ('submitted', 'review', 'reviewed'))])
        handled_done = actioned_count + closed_count
        resolution_rate = round((handled_done / total) * 100, 1) if total else 0.0

        # By category
        cat_grouped = Feedback._read_group(domain, ['category_id', 'state'], ['__count'])
        cat_map = {}
        for cat_rec, state, cnt in cat_grouped:
            cid = cat_rec.id or 0
            cname = cat_rec.name or 'Uncategorized'
            entry = cat_map.setdefault(
                cid, {'id': cid, 'name': cname, 'total': 0, 'open': 0, 'resolved': 0})
            entry['total'] += cnt
            if state in ('submitted', 'review', 'reviewed'):
                entry['open'] += cnt
            elif state in ('actioned', 'closed'):
                entry['resolved'] += cnt
        by_category = sorted(cat_map.values(), key=lambda c: c['total'], reverse=True)[:8]

        # By priority
        prio_labels = dict(Feedback._fields['priority'].selection)
        prio_grouped = Feedback._read_group(domain, ['priority'], ['__count'])
        prio_counts = {prio: cnt for prio, cnt in prio_grouped}
        by_priority = [
            {'priority': key, 'label': label, 'count': prio_counts.get(key, 0)}
            for key, label in prio_labels.items()
        ]

        # Recent open/overdue items
        recent_recs = Feedback.search(
            domain + [('state', 'in', ('submitted', 'review', 'reviewed'))],
            order='due_date asc, priority desc, id desc',
            limit=6,
        )
        state_labels = dict(Feedback._fields['state'].selection)
        recent_feedback = [{
            'id': rec.id,
            'name': rec.name,
            'subject': rec.subject,
            'category': rec.category_id.name or '',
            'state': rec.state,
            'state_label': state_labels.get(rec.state, rec.state),
            'priority': rec.priority,
            'priority_label': prio_labels.get(rec.priority, rec.priority),
            'due_date': fields.Date.to_string(rec.due_date) if rec.due_date else False,
            'is_overdue': rec.is_overdue,
        } for rec in recent_recs]

        return {
            'feedback_kpis': {
                'total_feedback': total,
                'open_feedback': open_feedback,
                'new_count': new_count,
                'review_count': review_count,
                'progress_count': reviewed_count,
                'resolved_count': actioned_count,
                'rejected_count': 0,
                'closed_count': closed_count,
                'overdue_count': overdue_count,
                'unassigned_count': unassigned_count,
                'resolution_rate': resolution_rate,
            },
            'feedback_by_category': by_category,
            'feedback_by_priority': by_priority,
            'recent_feedback': recent_feedback,
        }
