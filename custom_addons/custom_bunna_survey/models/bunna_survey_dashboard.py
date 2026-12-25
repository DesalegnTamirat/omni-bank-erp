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
        is_survey_creator = user.has_group('custom_bunna_survey.group_bunna_survey_owner')
        is_survey_admin = user.has_group('custom_bunna_survey.group_bunna_survey_admin')
        is_senior_management = user.has_group('custom_bunna_survey.group_bunna_senior_management')
        is_feedback_manager = user.has_group('custom_bunna_survey.group_bunna_feedback_manager')
        can_view_survey_analytics = is_survey_manager or is_senior_management or is_survey_creator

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
                'is_survey_editor': is_survey_manager or is_survey_creator,
                'is_survey_creator_only': bool(is_survey_creator and not is_survey_manager and not is_senior_management),
                'is_senior_management': is_senior_management,
                'is_survey_admin': is_survey_admin,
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
            data['public_breakdown'] = []
            data['department_participation'] = []

        if is_feedback_manager:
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
        # Surveys that have been deleted/archived (inactive and not merely closed) must not
        # appear in the dashboard filter dropdown; closed surveys remain selectable.
        domain = ['|', ('active', '=', True), ('bunna_lifecycle_state', '=', 'closed')]
        if (not self.env.user.has_group('survey.group_survey_manager')
                and not self.env.user.has_group('custom_bunna_survey.group_bunna_senior_management')
                and self.env.user.has_group('custom_bunna_survey.group_bunna_survey_owner')):
            domain = ['&', ('create_uid', '=', self.env.user.id)] + domain
        surveys = self.env['survey.survey'].with_context(active_test=False).search_read(
            domain,
            ['id', 'title', 'bunna_state'], order='create_date desc', limit=50,
        )
        return surveys

    def _get_my_surveys(self, user, today):
        inputs = self.env['survey.user_input'].sudo().search([
            ('bunna_assigned', '=', True),
            '|', ('partner_id', '=', user.partner_id.id), ('bunna_employee_id.user_id', '=', user.id),
            ('survey_id.bunna_state', '!=', 'closed'),
            ('test_entry', '=', False),
        ], order='bunna_deadline asc, id desc', limit=12)
        result = []
        seen_survey_ids = set()
        Participation = self.env['bunna.survey.participation'].sudo()
        for rec in inputs:
            seen_survey_ids.add(rec.survey_id.id)
            p_state = 'completed' if rec.state == 'done' else ('in_progress' if rec.state == 'in_progress' else 'not_started')
            Participation.mark_employee_state(rec.survey_id, user, p_state)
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
        parts = Participation.search([
            ('survey_id.bunna_state', '!=', 'closed'),
            ('survey_id', 'not in', list(seen_survey_ids)),
            '|', ('user_id', '=', user.id), ('employee_id.user_id', '=', user.id),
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
        if (not self.env.user.has_group('survey.group_survey_manager')
                and not self.env.user.has_group('custom_bunna_survey.group_bunna_senior_management')
                and self.env.user.has_group('custom_bunna_survey.group_bunna_survey_owner')):
            survey_domain.append(('create_uid', '=', self.env.user.id))
        surveys = Survey.search(survey_domain, order='create_date desc')

        open_surveys = sum(1 for s in surveys if s.bunna_state == 'open')
        closed_surveys = sum(1 for s in surveys if s.bunna_state == 'closed')

        # Closed surveys are deliberately hidden (see rule_user_input_hide_closed), so only
        # open surveys feed the progress numbers. The scope is explicit, not rule-dependent.
        scope = surveys.filtered(lambda s: s.bunna_state != 'closed')
        # Sudo: dashboard analytics is an aggregated read for authorised users (creators,
        # managers, senior management); the current user may lack hr.department read access.
        UserInput = self.env['survey.user_input'].sudo()
        Participation = self.env['bunna.survey.participation'].sudo()

        def _in_period(domain):
            """Activity in the period: created in it or completed in it."""
            if not date_from:
                return domain
            return domain + ['|', ('create_date', '>=', date_from), ('end_datetime', '>=', date_from)]

        per_survey = {}
        dept_totals = {}
        for s in scope:
            anon = s._bunna_is_anonymous()
            min_group = s.bunna_min_group_size or 5
            if anon:
                # No identity is linked to answers: track people through participation markers.
                pdom = [('survey_id', '=', s.id)]
                if date_from:
                    pdom += ['|', ('assigned_date', '>=', date_from), ('responded_date', '>=', date_from)]
                markers = Participation.search(pdom)
                total = len(markers)
                done = len(markers.filtered(lambda m: m.state == 'completed'))
                in_prog = len(markers.filtered(lambda m: m.state == 'in_progress'))
                not_started = total - done - in_prog
                overdue = (not_started + in_prog) if (s.bunna_deadline and s.bunna_deadline < today) else 0
                dept_counts = {}
                for m in markers:
                    dept = m.department_id.sudo() if m.department_id else False
                    if dept:
                        d = dept_counts.setdefault(
                            dept.id,
                            {'id': dept.id, 'name': dept.name,
                             'total': 0, 'completed': 0})
                        d['total'] += 1
                        d['completed'] += 1 if m.state == 'completed' else 0
                done_inputs = UserInput.search_count(_in_period([
                    ('survey_id', '=', s.id), ('test_entry', '=', False), ('state', '=', 'done')]))
                in_prog_inputs = UserInput.search_count(_in_period([
                    ('survey_id', '=', s.id), ('test_entry', '=', False), ('state', '=', 'in_progress')]))
                outside = max(0, done_inputs - done)
                outside_in_prog = max(0, in_prog_inputs - in_prog)
            else:
                base = _in_period([
                    ('survey_id', '=', s.id), ('bunna_assigned', '=', True), ('test_entry', '=', False)])
                total = UserInput.search_count(base)
                done = UserInput.search_count(base + [('state', '=', 'done')])
                in_prog = UserInput.search_count(base + [('state', '=', 'in_progress')])
                not_started = UserInput.search_count(base + [('state', '=', 'new')])
                overdue = UserInput.search_count(
                    base + [('state', '!=', 'done'), ('bunna_deadline', '<', today)])
                dept_counts = {}
                for dept_rec, state, cnt in UserInput._read_group(
                        base + [('bunna_department_id', '!=', False)],
                        ['bunna_department_id', 'state'], ['__count']):
                    dept = dept_rec.sudo()
                    d = dept_counts.setdefault(
                        dept.id, {'id': dept.id, 'name': dept.name, 'total': 0, 'completed': 0})
                    d['total'] += cnt
                    d['completed'] += cnt if state == 'done' else 0
                # Responses that came through the public link and were never assigned.
                outside = UserInput.search_count(_in_period([
                    ('survey_id', '=', s.id), ('bunna_assigned', '=', False),
                    ('test_entry', '=', False), ('state', '=', 'done')]))
                outside_in_prog = UserInput.search_count(_in_period([
                    ('survey_id', '=', s.id), ('bunna_assigned', '=', False),
                    ('test_entry', '=', False), ('state', '=', 'in_progress')]))

            # Anonymity guard: overall progress is an aggregate and stays visible, but with a
            # small audience the department split could point at individuals, so it is hidden.
            small = anon and total < min_group
            if anon:
                visible = [d for d in dept_counts.values() if d['total'] >= min_group]
                hidden = [d for d in dept_counts.values() if d['total'] < min_group]
                if small:
                    visible, hidden = [], []
                if hidden:
                    visible.append({
                        'id': 0, 'name': f'Other (< {min_group} responses)',
                        'total': sum(d['total'] for d in hidden),
                        'completed': sum(d['completed'] for d in hidden)})
                dept_counts = {d['id']: d for d in visible}
            for d in dept_counts.values():
                agg = dept_totals.setdefault(
                    (d['id'], d['name']), {'id': d['id'], 'name': d['name'], 'total': 0, 'completed': 0})
                agg['total'] += d['total']
                agg['completed'] += d['completed']
            per_survey[s.id] = {
                'survey': s, 'anonymous': anon, 'small_group': small, 'total': total,
                'done': done, 'in_progress': in_prog, 'not_started': not_started,
                'overdue': overdue, 'public_responses': outside,
                'public_in_progress': outside_in_prog,
            }

        def _sum(key):
            return sum(v[key] for v in per_survey.values())

        total_assigned = _sum('total')
        completed = _sum('done')
        completion_rate = round((completed / total_assigned) * 100, 1) if total_assigned else 0.0

        survey_breakdown = []
        for s in scope[:8]:
            v = per_survey[s.id]
            survey_breakdown.append({
                'id': s.id,
                'title': s.title,
                'deadline': fields.Date.to_string(s.bunna_deadline) if s.bunna_deadline else False,
                'total': v['total'],
                'completed': v['done'],
                'in_progress': v['in_progress'],
                'overdue': v['overdue'],
                'rate': round((v['done'] / v['total']) * 100, 1) if v['total'] else 0.0,
                'anonymous': v['anonymous'],
                'small_group': v['small_group'],
                'public_responses': v['public_responses'],
                'days_left': (s.bunna_deadline - today).days if s.bunna_deadline else False,
            })

        public_breakdown = sorted(
            [
                {
                    'id': s.id,
                    'title': s.title,
                    'deadline': fields.Date.to_string(s.bunna_deadline) if s.bunna_deadline else False,
                    'completed': v['public_responses'],
                    'in_progress': v['public_in_progress'],
                    'total': v['public_responses'] + v['public_in_progress'],
                    'anonymous': v['anonymous'],
                }
                for s in scope
                for v in [per_survey[s.id]]
                if v['public_responses'] or v['public_in_progress']
            ],
            key=lambda r: (r['total'], r['completed']),
            reverse=True,
        )
        public_done = _sum('public_responses')
        public_in_prog = _sum('public_in_progress')

        dept_list = sorted(dept_totals.values(), key=lambda d: d['total'], reverse=True)[:8]
        for d in dept_list:
            d['rate'] = round((d['completed'] / d['total']) * 100, 1) if d['total'] else 0.0

        return {
            'survey_kpis': {
                'total_surveys': len(surveys),
                'open_surveys': open_surveys,
                'closed_surveys': closed_surveys,
                'total_assigned': total_assigned,
                'completed_count': completed,
                'in_progress_count': _sum('in_progress'),
                'not_started_count': _sum('not_started'),
                'overdue_count': _sum('overdue'),
                'completion_rate': completion_rate,
                'public_responses': public_done,
                'public_in_progress': public_in_prog,
                'public_total': public_done + public_in_prog,
                'public_surveys_count': len(public_breakdown),
                'has_small_group': any(v['small_group'] for v in per_survey.values()),
            },
            'survey_breakdown': survey_breakdown,
            'public_breakdown': public_breakdown,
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
