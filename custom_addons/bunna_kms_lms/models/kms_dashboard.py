# -*- coding: utf-8 -*-
import datetime
from odoo import models, fields, api, _


class KmsDashboardDocument(models.Model):
    _inherit = 'kms.document'

    @api.model
    def _kms_period_bounds(self, period, date_from=False, date_to=False):
        today = fields.Date.context_today(self)
        end_d = today
        if period == 'yesterday':
            start_d = today - datetime.timedelta(days=1)
            end_d = start_d
        elif period == 'week':
            start_d = today - datetime.timedelta(days=today.weekday())
        elif period == 'month':
            start_d = today.replace(day=1)
        elif period == 'quarter':
            q_month = ((today.month - 1) // 3) * 3 + 1
            start_d = today.replace(month=q_month, day=1)
        elif period == 'semi_annual':
            s_month = 1 if today.month <= 6 else 7
            start_d = today.replace(month=s_month, day=1)
        elif period == 'year':
            start_d = today.replace(month=1, day=1)
        elif period == 'custom':
            start_d = fields.Date.to_date(date_from) if date_from else False
            end_d = fields.Date.to_date(date_to) if date_to else False
            if start_d and end_d and end_d < start_d:
                start_d, end_d = end_d, start_d
            if not start_d and not end_d:
                return False, False, False, False
        else:
            return False, False, False, False
        start_dt = datetime.datetime.combine(start_d, datetime.time.min) if start_d else False
        end_dt = datetime.datetime.combine(end_d, datetime.time.max) if end_d else False
        return start_d, end_d, start_dt, end_dt

    @api.model
    def get_kms_dashboard_data(
        self,
        period='month',
        department_id=False,
        operating_unit_id=False,
        scope_mode=False,
        date_from=False,
        date_to=False,
    ):
        """Return unified, access-scoped KMS Dashboard metrics, lists, charts, action queue, and recognition data."""
        user = self.env.user
        company = self.env.company
        today = fields.Date.context_today(self)
        soon_date = today + datetime.timedelta(days=30)
        start_d, end_d, start_dt, end_dt = self._kms_period_bounds(period, date_from=date_from, date_to=date_to)

        mode = scope_mode or ('department' if department_id else ('workunit' if operating_unit_id else 'bank_wide'))
        dept_id = int(department_id) if (mode == 'department' and department_id) else False
        ou_id = int(operating_unit_id) if (mode == 'workunit' and operating_unit_id) else False

        def _apply_dt_range(dom, field_name='create_date'):
            if start_dt:
                dom.append((field_name, '>=', fields.Datetime.to_string(start_dt)))
            if end_dt:
                dom.append((field_name, '<=', fields.Datetime.to_string(end_dt)))

        def _apply_date_range(dom, field_name):
            if start_d:
                dom.append((field_name, '>=', start_d))
            if end_d:
                dom.append((field_name, '<=', end_d))

        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        is_admin = bool(
            self.env.su
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
        )
        is_reviewer = bool(is_admin or user.has_group('bunna_kms_lms.group_kms_lms_kmlid'))
        is_owner = bool(is_reviewer or user.has_group('bunna_kms_lms.group_kms_lms_content_owner'))
        is_auditor = bool(user.has_group('bunna_kms_lms.group_kms_lms_auditor'))

        role_label = (
            _('KMS / LMS Administrator') if is_admin else
            _('KM / L&D Reviewer & Facilitator') if is_reviewer else
            _('Compliance & Internal Audit') if is_auditor else
            _('Content Owner / SME') if is_owner else
            _('Employee (Reader & Contributor)')
        )

        # Departments & Work Units lists for filter dropdowns
        depts = self.env['hr.department'].sudo().search(
            [('company_id', 'in', [company.id, False])],
            order='name asc',
        )
        departments_list = [{'id': d.id, 'name': d.name} for d in depts]

        OU = self.env['operating.unit'].sudo()
        ou_domain = [('active', '=', True)]
        if 'company_id' in OU._fields:
            ou_domain.append(('company_id', 'in', [company.id, False]))
        operating_units = OU.search(ou_domain, order='name asc')
        operating_units_list = [{'id': u.id, 'name': u.name} for u in operating_units]

        # ------------------------------------------------------------------
        # 1. Governed Document Repository (SOPs & Policies)
        # ------------------------------------------------------------------
        doc_domain = [('active', '=', True)]
        _apply_dt_range(doc_domain, 'create_date')
        if dept_id:
            doc_domain.append(('department_id', '=', dept_id))
        if ou_id:
            doc_domain += ['|', ('operating_unit_id', '=', ou_id), ('allowed_branch_ids', 'in', [ou_id])]
        all_visible_docs = self.env['kms.document'].search(doc_domain)
        docs = self.env['kms.document']
        for d in all_visible_docs:
            allowed, _reason = d._check_document_access(user=user, check_download=False)
            if allowed:
                docs |= d

        doc_draft = docs.filtered(lambda r: r.state == 'draft')
        doc_review = docs.filtered(lambda r: r.state == 'review')
        doc_approved = docs.filtered(lambda r: r.state == 'approved')
        doc_archived = docs.filtered(lambda r: r.state == 'archived')
        doc_due_soon = doc_approved.filtered(
            lambda r: r.next_review_date and r.next_review_date <= soon_date
        )
        doc_overdue = doc_approved.filtered(
            lambda r: r.next_review_date and r.next_review_date < today
        )
        doc_encrypted = docs.filtered(lambda r: r.is_encrypted)
        doc_view_only = docs.filtered(lambda r: r.view_only)
        total_doc_views = sum(docs.mapped('view_count'))
        total_doc_downloads = sum(docs.mapped('download_count'))

        doc_rows = []
        for d in docs[:30]:
            d_s = d.sudo()
            can_dl, _r = d._check_document_access(user=user, check_download=True)
            doc_rows.append({
                'id': d.id,
                'code': d.document_code or '',
                'name': d.name,
                'state': d.state,
                'state_label': dict(d._fields['state'].selection).get(d.state, d.state),
                'category': d_s.category_id.name if d_s.category_id else '',
                'department': d_s.department_id.name if d_s.department_id else '',
                'version': d.current_version_number or 'Draft',
                'is_encrypted': bool(d.is_encrypted),
                'view_only': bool(d.view_only),
                'can_download': bool(can_dl),
                'has_file': bool(d_s.active_file or d_s.attachment_ids or d_s.current_version_id),
                'has_video': bool(d_s.video_asset_id or d_s.video_asset_ids or d_s.video_count),
                'external_url': (d_s.external_link_ids[:1].url if d_s.external_link_ids else (d_s.link_ids[:1].url if d_s.link_ids else (d_s.external_url or ''))).strip(),
                'view_count': d.view_count or 0,
                'download_count': d.download_count or 0,
                'next_review_date': str(d.next_review_date) if d.next_review_date else '',
                'is_due_soon': bool(d.state == 'approved' and d.next_review_date and d.next_review_date <= soon_date),
                'is_overdue': bool(d.state == 'approved' and d.next_review_date and d.next_review_date < today),
            })

        # ------------------------------------------------------------------
        # 2. Digital Library (E-Books, Research & Shared Videos)
        # ------------------------------------------------------------------
        lib_domain = [('company_id', 'in', [company.id, False])]
        _apply_dt_range(lib_domain, 'create_date')
        if dept_id:
            lib_domain += ['|', ('target_department_ids', '=', False), ('target_department_ids', 'in', [dept_id])]
        if ou_id:
            lib_domain += ['|', ('allowed_branch_ids', '=', False), ('allowed_branch_ids', 'in', [ou_id])]
        libs = self.env['kms.digital.library'].search(lib_domain)
        lib_view_only = libs.filtered(lambda r: r.view_only)
        total_lib_reads = sum(libs.mapped('access_count'))
        lib_rows = []
        for lb in libs.sorted(key=lambda r: (r.access_count or 0, r.id), reverse=True)[:24]:
            lb_s = lb.sudo()
            lib_rows.append({
                'id': lb.id,
                'title': lb.title,
                'author': lb.author or '',
                'material_type': lb_s.material_type_id.name if lb_s.material_type_id else '',
                'view_only': bool(lb.view_only),
                'has_file': bool(lb_s.file_binary or lb_s.attachment_ids),
                'has_video': bool(lb_s.video_asset_id or lb_s.video_asset_ids or lb_s.video_count),
                'external_url': (lb_s.external_link_ids[:1].url if lb_s.external_link_ids else (lb_s.link_ids[:1].url if lb_s.link_ids else (lb_s.external_url or ''))).strip(),
                'access_count': lb.access_count or 0,
                'year': lb.publication_date.year if lb.publication_date else (lb.publication_year or ''),
            })

        # ------------------------------------------------------------------
        # 3. Communities of Practice (CoPs) & Discussion Threads
        # ------------------------------------------------------------------
        cop_domain = [('company_id', 'in', [company.id, False]), ('active', '=', True)]
        _apply_dt_range(cop_domain, 'create_date')
        if dept_id:
            cop_domain.append(('department_id', '=', dept_id))
        if ou_id:
            cop_domain += [
                '|', '|',
                ('contrib_branch_ids', 'in', [ou_id]),
                ('viewer_branch_ids', 'in', [ou_id]),
                ('facilitator_id.default_operating_unit_id', '=', ou_id),
            ]
        cops = self.env['kms.cop'].search(cop_domain)
        cops_open = cops.filtered(lambda r: r.state == 'open')
        cops_closed = cops.filtered(lambda r: r.state == 'closed')
        total_cop_ideas = sum(cops.mapped('idea_count'))
        total_cop_threads = sum(cops.mapped('thread_count'))
        cop_rows = []
        for c in cops[:20]:
            c_s = c.sudo()
            cop_rows.append({
                'id': c.id,
                'code': c.code or '',
                'name': c.name,
                'category': c_s.category_id.name if c_s.category_id else '',
                'department': c_s.department_id.name if c_s.department_id else '',
                'state': c.state,
                'member_count': c.member_count or 0,
                'idea_count': c.idea_count or 0,
                'thread_count': c.thread_count or 0,
                'can_contribute': bool(c.user_can_contribute),
                'facilitator': c_s.facilitator_id.name if c_s.facilitator_id else '',
            })

        # ------------------------------------------------------------------
        # 4. Discussion Forums
        # ------------------------------------------------------------------
        forum_domain = [('company_id', 'in', [company.id, False])]
        _apply_dt_range(forum_domain, 'create_date')
        if dept_id:
            forum_domain += ['|', ('target_department_ids', '=', False), ('target_department_ids', 'in', [dept_id])]
        if ou_id:
            forum_domain += ['|', ('target_branch_ids', '=', False), ('target_branch_ids', 'in', [ou_id])]
        forums = self.env['kms.discussion.forum'].search(forum_domain)
        forums_open = forums.filtered(lambda r: r.state == 'open')
        total_forum_ideas = sum(forums.mapped('idea_count'))
        forum_rows = []
        for f in forums[:16]:
            forum_rows.append({
                'id': f.id,
                'code': f.code or '',
                'name': f.name,
                'state': f.state,
                'idea_count': f.idea_count or 0,
                'my_idea_count': f.my_idea_count or 0,
                'max_ideas': f.max_ideas_per_employee or 0,
                'can_add': bool(f.user_can_add_idea),
                'creator': f.sudo().creator_id.name if f.sudo().creator_id else '',
            })

        # ------------------------------------------------------------------
        # 5. Knowledge Capture & Sharing + Lessons Learned
        # ------------------------------------------------------------------
        cap_domain = [('company_id', 'in', [company.id, False])]
        _apply_date_range(cap_domain, 'capture_date')
        if dept_id:
            cap_domain.append(('department_id', '=', dept_id))
        if ou_id:
            cap_domain += ['|', ('expert_id.default_operating_unit_id', '=', ou_id), ('facilitator_id.default_operating_unit_id', '=', ou_id)]
        captures = self.env['kms.knowledge.capture'].search(cap_domain)
        cap_published = captures.filtered(lambda r: r.state in ('published', 'converted'))
        cap_pending = captures.filtered(lambda r: r.state in ('draft', 'reviewed'))
        capture_rows = []
        for cp in captures[:16]:
            cp_s = cp.sudo()
            capture_rows.append({
                'id': cp.id,
                'code': cp.capture_code or '',
                'name': cp.name,
                'state': cp.state,
                'state_label': dict(cp._fields['state'].selection).get(cp.state, cp.state),
                'method': cp_s.capture_type_id.name if cp_s.capture_type_id else '',
                'department': cp_s.department_id.name if cp_s.department_id else '',
                'expert': cp_s.expert_id.name if cp_s.expert_id else '',
                'capture_date': str(cp.capture_date) if cp.capture_date else '',
                'qa_count': len(cp_s.qa_line_ids),
            })

        ll_domain = [('company_id', 'in', [company.id, False])]
        _apply_dt_range(ll_domain, 'create_date')
        if dept_id:
            ll_domain.append(('department_id', '=', dept_id))
        if ou_id:
            ll_domain.append(('operating_unit_id', '=', ou_id))
        lessons = self.env['kms.lesson.learned'].search(ll_domain)
        lessons_open = lessons.filtered(lambda r: r.state == 'open')
        total_lesson_entries = sum(lessons.mapped('entry_count'))
        lesson_rows = []
        for ll in lessons[:16]:
            ll_s = ll.sudo()
            lesson_rows.append({
                'id': ll.id,
                'code': ll.code or '',
                'name': ll.name,
                'state': ll.state,
                'department': ll_s.department_id.name if ll_s.department_id else '',
                'entry_count': ll.entry_count or 0,
                'can_contribute': bool(ll.user_can_contribute),
            })

        # ------------------------------------------------------------------
        # 6. Expert & Skill Directory
        # ------------------------------------------------------------------
        exp_domain = [('company_id', 'in', [company.id, False]), ('active', '=', True)]
        if dept_id:
            exp_domain.append(('department_id', '=', dept_id))
        if ou_id:
            exp_domain.append(('employee_id.default_operating_unit_id', '=', ou_id))
        experts = self.env['kms.expert.directory'].sudo().search(exp_domain)
        skills_count = self.env['kms.expert.skill'].sudo().search_count([('active', '=', True)])
        total_endorsements = sum(experts.mapped('endorsements_count'))
        expert_rows = []
        for ex in experts.sorted(key=lambda r: (r.endorsements_count or 0, r.years_in_banking or 0), reverse=True)[:18]:
            expert_rows.append({
                'id': ex.id,
                'name': ex.name or '',
                'department': ex.department_id.name if ex.department_id else '',
                'job': ex.job_id.name if ex.job_id else '',
                'domain': ex.expertise_domain_id.name if ex.expertise_domain_id else '',
                'years': ex.years_in_banking or 0,
                'endorsements': ex.endorsements_count or 0,
                'willing_to_mentor': bool(ex.willing_to_mentor),
                'skills': [s.name for s in ex.skill_ids[:4]],
                'avatar_url': f'/bunna_kms_lms/employee_avatar/{ex.employee_id.id}' if ex.employee_id else '',
            })

        # ------------------------------------------------------------------
        # 7. Mentoring & Knowledge Transfer + Mentor Profile
        # ------------------------------------------------------------------
        ment_domain = [('company_id', 'in', [company.id, False])]
        _apply_dt_range(ment_domain, 'create_date')
        if dept_id:
            ment_domain.append(('department_id', '=', dept_id))
        if ou_id:
            ment_domain += ['|', ('mentor_id.default_operating_unit_id', '=', ou_id), ('mentee_id.default_operating_unit_id', '=', ou_id)]
        mentoring = self.env['kms.mentoring.assignment'].search(ment_domain)
        ment_active = mentoring.filtered(lambda r: r.state in ('contract', 'active', 'under_review'))
        ment_pending = mentoring.filtered(lambda r: r.state == 'draft')
        ment_completed = mentoring.filtered(lambda r: r.state == 'completed')
        avg_ment_progress = round(
            sum(ment_active.mapped('progress_percentage')) / len(ment_active), 1
        ) if ment_active else 0.0

        my_mentor_profile = self.env['kms.mentor.profile'].sudo().search([
            ('employee_id', '=', emp.id if emp else 0),
            ('company_id', '=', company.id),
        ], limit=1)
        pending_mentor_approvals = (
            self.env['kms.mentor.profile'].search_count([('state', '=', 'pending'), ('company_id', '=', company.id)])
            if is_reviewer else 0
        )

        mentoring_rows = []
        for m in mentoring[:20]:
            m_s = m.sudo()
            mentoring_rows.append({
                'id': m.id,
                'name': m.name,
                'mentor': m_s.mentor_id.name if m_s.mentor_id else '',
                'mentee': m_s.mentee_id.name if m_s.mentee_id else '',
                'department': m_s.department_id.name if m_s.department_id else '',
                'competency': m.competency_name or (m_s.target_competency_id.name if m_s.target_competency_id else ''),
                'state': m.state,
                'state_label': dict(m._fields['state'].selection).get(m.state, m.state),
                'target_end_date': str(m.target_end_date) if m.target_end_date else '',
                'progress': round(m.progress_percentage or 0.0, 1),
                'session_count': m.session_count or 0,
                'is_my_mentor_request': bool(m.state == 'draft' and not m.mentor_accepted and m.is_current_mentor),
            })

        # ------------------------------------------------------------------
        # 8. KMS Recognition & Points Breakdown
        # ------------------------------------------------------------------
        kms_sources = ('kms_doc', 'kms_library', 'kms_tacit', 'kms_cop', 'kms_mentoring')
        pt_domain = [('company_id', '=', company.id), ('source_type', 'in', kms_sources)]
        _apply_date_range(pt_domain, 'date_awarded')
        if dept_id:
            pt_domain.append(('department_id', '=', dept_id))
        if ou_id:
            pt_domain.append(('employee_id.default_operating_unit_id', '=', ou_id))
        kms_pts = self.env['kms.lms.gamification.point'].sudo().search(pt_domain)

        channel_labels = {
            'kms_doc': _('Governed SOPs & Policies'),
            'kms_library': _('Digital Library'),
            'kms_tacit': _('Tacit Knowledge & Captures'),
            'kms_cop': _('CoP Solutions & Ideas'),
            'kms_mentoring': _('Mentoring & Transfer'),
        }
        my_kms_points = 0.0
        my_channel_breakdown = {k: 0.0 for k in kms_sources}
        emp_totals = {}
        emp_records = {}
        for pt in kms_pts:
            e = pt.employee_id
            if not e:
                continue
            pts_val = pt.points or 0.0
            emp_totals[e.id] = emp_totals.get(e.id, 0.0) + pts_val
            emp_records[e.id] = e
            if emp and e.id == emp.id:
                my_kms_points += pts_val
                my_channel_breakdown[pt.source_type] = my_channel_breakdown.get(pt.source_type, 0.0) + pts_val

        kms_leaderboard = []
        for e_id, total_pts in sorted(emp_totals.items(), key=lambda x: x[1], reverse=True)[:15]:
            e_rec = emp_records[e_id]
            kms_leaderboard.append({
                'rank': len(kms_leaderboard) + 1,
                'employee_id': e_id,
                'name': e_rec.name,
                'department': e_rec.department_id.name if e_rec.department_id else '',
                'points': round(total_pts, 1),
                'avatar_url': f'/bunna_kms_lms/employee_avatar/{e_id}',
                'is_me': bool(emp and e_id == emp.id),
            })

        winners = self.env['kms.lms.monthly.recognition'].sudo().search([
            ('company_id', '=', company.id),
            ('award_type', '=', 'kms_contributor'),
            ('state', '=', 'published'),
        ], order='year desc, month desc', limit=5)
        monthly_winners = [{
            'id': w.id,
            'name': w.name,
            'employee': w.winner_employee_id.name if w.winner_employee_id else '',
            'department': w.department_id.name if w.department_id else '',
            'score': round(w.score_achieved or 0.0, 1),
            'month': w.month,
            'year': w.year,
            'avatar_url': f'/bunna_kms_lms/employee_avatar/{w.winner_employee_id.id}' if w.winner_employee_id else '',
        } for w in winners]

        # ------------------------------------------------------------------
        # 9. Department Knowledge Breakdown & Lifecycle Chart
        # ------------------------------------------------------------------
        dept_stats = {}
        for d in docs:
            d_s = d.sudo()
            if d_s.department_id:
                rec_d = dept_stats.setdefault(d_s.department_id.id, {'id': d_s.department_id.id, 'name': d_s.department_id.name, 'docs': 0, 'cops': 0, 'captures': 0, 'mentoring': 0})
                rec_d['docs'] += 1
        for c in cops:
            c_s = c.sudo()
            if c_s.department_id:
                rec_d = dept_stats.setdefault(c_s.department_id.id, {'id': c_s.department_id.id, 'name': c_s.department_id.name, 'docs': 0, 'cops': 0, 'captures': 0, 'mentoring': 0})
                rec_d['cops'] += 1
        for cp in captures:
            cp_s = cp.sudo()
            if cp_s.department_id:
                rec_d = dept_stats.setdefault(cp_s.department_id.id, {'id': cp_s.department_id.id, 'name': cp_s.department_id.name, 'docs': 0, 'cops': 0, 'captures': 0, 'mentoring': 0})
                rec_d['captures'] += 1
        for m in mentoring:
            m_s = m.sudo()
            if m_s.department_id:
                rec_d = dept_stats.setdefault(m_s.department_id.id, {'id': m_s.department_id.id, 'name': m_s.department_id.name, 'docs': 0, 'cops': 0, 'captures': 0, 'mentoring': 0})
                rec_d['mentoring'] += 1

        dept_breakdown = []
        for val in dept_stats.values():
            val['total'] = val['docs'] + val['cops'] + val['captures'] + val['mentoring']
            dept_breakdown.append(val)
        dept_breakdown.sort(key=lambda r: r['total'], reverse=True)
        dept_breakdown = dept_breakdown[:8]
        max_dept_total = max((r['total'] for r in dept_breakdown), default=1) or 1
        for r in dept_breakdown:
            r['pct'] = round((r['total'] / max_dept_total) * 100.0, 1)

        # ------------------------------------------------------------------
        # 10. Action Center (Pending Personal & Governance Tasks)
        # ------------------------------------------------------------------
        action_center = []
        for m in mentoring_rows:
            if m['is_my_mentor_request']:
                action_center.append({
                    'type': 'warning',
                    'icon': 'fa-handshake-o',
                    'title': _('Mentoring Request from %s') % m['mentee'],
                    'subtitle': _('Competency: %s — Review and Accept or Decline') % (m['competency'] or m['name']),
                    'model': 'kms.mentoring.assignment',
                    'res_id': m['id'],
                    'btn_label': _('Respond'),
                })
        course_reviews = self.env['lms.course'].sudo().search([
            ('state', '=', 'review'),
            ('reviewer_id', '=', user.id),
        ], limit=5)
        for cr in course_reviews:
            action_center.append({
                'type': 'warning',
                'icon': 'fa-graduation-cap',
                'title': _('Course Pending Review: %s') % cr.name,
                'subtitle': _('Assigned to you for quality review (%s)') % (cr.course_code or ''),
                'model': 'lms.course',
                'res_id': cr.id,
                'btn_label': _('Review Course'),
            })
        if is_reviewer:
            for d in doc_review[:5]:
                action_center.append({
                    'type': 'info',
                    'icon': 'fa-file-text-o',
                    'title': _('SOP Pending Review: %s') % d.name,
                    'subtitle': _('Submitted by %s (%s)') % (d.sudo().author_id.name, d.document_code or ''),
                    'model': 'kms.document',
                    'res_id': d.id,
                    'btn_label': _('Review SOP'),
                })
            if pending_mentor_approvals:
                action_center.append({
                    'type': 'primary',
                    'icon': 'fa-user-plus',
                    'title': _('%d Pending Mentor Profile Application(s)') % pending_mentor_approvals,
                    'subtitle': _('Awaiting HR / KMLID acceptance before appearing in Mentor Finder'),
                    'action_xmlid': 'bunna_kms_lms.action_kms_mentor_pending',
                    'btn_label': _('Open Queue'),
                })
        if is_owner:
            for d in doc_due_soon[:4]:
                if is_reviewer or d.author_id == user:
                    action_center.append({
                        'type': 'danger' if (d.next_review_date and d.next_review_date < today) else 'warning',
                        'icon': 'fa-clock-o',
                        'title': _('Document Review %s: %s') % (
                            _('Overdue') if (d.next_review_date and d.next_review_date < today) else _('Due Soon'),
                            d.name,
                        ),
                        'subtitle': _('Scheduled review date: %s') % d.next_review_date,
                        'model': 'kms.document',
                        'res_id': d.id,
                        'btn_label': _('Update Revision'),
                    })
        for c in cop_rows:
            if c['state'] == 'open' and c['can_contribute']:
                action_center.append({
                    'type': 'success',
                    'icon': 'fa-users',
                    'title': _('Open CoP Contribution: %s') % c['name'],
                    'subtitle': _('%d ideas shared • Contribute your insights') % c['idea_count'],
                    'model': 'kms.cop',
                    'res_id': c['id'],
                    'btn_label': _('Join & Share'),
                })

        # ------------------------------------------------------------------
        # 11. Recent KMS Audit / Activity Feed
        # ------------------------------------------------------------------
        audit_domain = [
            ('company_id', '=', company.id),
            ('subsystem', 'in', ('kms_doc', 'kms_lib', 'kms_tacit', 'kms_mentoring')),
        ]
        _apply_dt_range(audit_domain, 'timestamp')
        if not (is_reviewer or is_auditor):
            audit_domain.append(('user_id', '=', user.id))
        if dept_id:
            audit_domain.append(('department_id', '=', dept_id))
        if ou_id:
            audit_domain.append(('user_id.employee_ids.default_operating_unit_id', '=', ou_id))
        audit_logs = self.env['kms.lms.audit.log'].sudo().search(audit_domain, order='timestamp desc, id desc', limit=50)
        action_sel = dict(self.env['kms.lms.audit.log']._fields['action'].selection)
        sub_sel = dict(self.env['kms.lms.audit.log']._fields['subsystem'].selection)
        activity_feed = [{
            'id': log.id,
            'user': log.user_id.name if log.user_id else '',
            'department': log.department_id.name if log.department_id else '',
            'subsystem': sub_sel.get(log.subsystem, log.subsystem),
            'action': log.action,
            'action_label': action_sel.get(log.action, log.action),
            'document_name': log.document_name or '',
            'details': log.details or '',
            'timestamp': fields.Datetime.context_timestamp(self, log.timestamp).strftime('%Y-%m-%d %H:%M') if log.timestamp else '',
        } for log in audit_logs]

        return {
            'user_info': {
                'name': emp.name if emp else user.name,
                'department': emp.department_id.name if emp and emp.department_id else _('Enterprise Knowledge Portal'),
                'avatar_url': f'/bunna_kms_lms/employee_avatar/{emp.id}' if emp else '',
                'role_label': role_label,
                'is_admin': is_admin,
                'is_reviewer': is_reviewer,
                'is_owner': is_owner,
                'is_auditor': is_auditor,
                'my_kms_points': round(my_kms_points, 1),
                'my_mentor_profile_id': my_mentor_profile.id if my_mentor_profile else False,
                'my_mentor_profile_state': my_mentor_profile.state if my_mentor_profile else 'none',
            },
            'departments': departments_list,
            'operating_units': operating_units_list,
            'kpis': {
                'docs_total': len(docs),
                'docs_approved': len(doc_approved),
                'docs_review': len(doc_review),
                'docs_draft': len(doc_draft),
                'docs_archived': len(doc_archived),
                'docs_due_soon': len(doc_due_soon),
                'docs_overdue': len(doc_overdue),
                'docs_encrypted': len(doc_encrypted),
                'docs_view_only': len(doc_view_only),
                'docs_views': total_doc_views,
                'docs_downloads': total_doc_downloads,
                'lib_total': len(libs),
                'lib_view_only': len(lib_view_only),
                'lib_reads': total_lib_reads,
                'cops_total': len(cops),
                'cops_open': len(cops_open),
                'cops_closed': len(cops_closed),
                'cop_ideas': total_cop_ideas,
                'cop_threads': total_cop_threads,
                'forums_total': len(forums),
                'forums_open': len(forums_open),
                'forum_ideas': total_forum_ideas,
                'captures_total': len(captures),
                'captures_published': len(cap_published),
                'captures_pending': len(cap_pending),
                'lessons_total': len(lessons),
                'lessons_open': len(lessons_open),
                'lesson_entries': total_lesson_entries,
                'experts_total': len(experts),
                'skills_total': skills_count,
                'endorsements_total': total_endorsements,
                'mentoring_total': len(mentoring),
                'mentoring_active': len(ment_active),
                'mentoring_pending': len(ment_pending),
                'mentoring_completed': len(ment_completed),
                'mentoring_avg_progress': avg_ment_progress,
                'pending_mentor_approvals': pending_mentor_approvals,
            },
            'action_center': action_center[:12],
            'dept_breakdown': dept_breakdown,
            'docs': doc_rows,
            'library': lib_rows,
            'cops': cop_rows,
            'forums': forum_rows,
            'captures': capture_rows,
            'lessons': lesson_rows,
            'experts': expert_rows,
            'mentoring': mentoring_rows,
            'kms_channels': [
                {'code': k, 'label': channel_labels[k], 'points': round(my_channel_breakdown.get(k, 0.0), 1)}
                for k in kms_sources
            ],
            'kms_leaderboard': kms_leaderboard,
            'monthly_winners': monthly_winners,
            'activity_feed': activity_feed,
        }
