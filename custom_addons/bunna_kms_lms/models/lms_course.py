# -*- coding: utf-8 -*-
import datetime
import logging
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError
from odoo.fields import Domain

_logger = logging.getLogger(__name__)


class LmsLearningPath(models.Model):
    """
    FR-LMS-002: Structured Learning Paths
    Groups related courses into a defined, ordered sequence (e.g. Onboarding series).
    """
    _name = 'lms.learning.path'
    _description = 'Structured Learning Path'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'name'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Learning Path Title', required=True, tracking=True)
    code = fields.Char(string='Code', copy=False, default=lambda self: _('New'))
    description = fields.Text(string='Description & Objectives')
    target_role_ids = fields.Many2many('hr.job', string='Target Roles / Positions')
    enforce_strict_sequence = fields.Boolean(
        string='Enforce Strict Course Sequencing',
        default=True,
        help='When enabled, course N+1 remains locked until course N is 100% completed with passed assessment.'
    )
    course_line_ids = fields.One2many('lms.learning.path.line', 'path_id', string='Ordered Course Sequence')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('code', _('New')) == _('New'):
                vals['code'] = self.env['ir.sequence'].next_by_code('lms.path.sequence') or 'PATH-001'
        return super().create(vals_list)


class LmsLearningPathLine(models.Model):
    _name = 'lms.learning.path.line'
    _description = 'Learning Path Course Order'
    _order = 'sequence, id'

    path_id = fields.Many2one('lms.learning.path', string='Learning Path', required=True, ondelete='cascade')
    course_id = fields.Many2one('lms.course', string='Course', required=True)
    sequence = fields.Integer(string='Sequence Order', default=10)

    @api.constrains('path_id', 'course_id')
    def _check_unique_course_in_path(self):
        for rec in self:
            dup = rec.path_id.course_line_ids.filtered(lambda l: l.id != rec.id and l.course_id == rec.course_id)
            if dup:
                raise ValidationError(_(
                    "Duplicate Course Blocked: '%s' is already added to Learning Path '%s'."
                ) % (rec.course_id.name, rec.path_id.name))


class LmsCourse(models.Model):
    """
    FR-LMS-001, FR-LMS-003, FR-LMS-010, FR-LMS-011
    Structured Course Management with Draft -> Review -> Approved -> Published -> Archived lifecycle,
    Target Audience Assignment, Version-based archiving, and Dashboard filtering rules.
    """
    _name = 'lms.course'
    _description = 'LMS Training Course'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Course Title', required=True, tracking=True, index=True)
    course_code = fields.Char(string='Course Code', copy=False, default=lambda self: _('New'), index=True)
    description = fields.Html(string='Course Overview & Learning Objectives', default='')

    category_id = fields.Many2one('lms.course.category', string='Course Category', required=True, tracking=True)
    reviewer_id = fields.Many2one('res.users', string='Course Reviewer / Approver', tracking=True)

    certificate_template_id = fields.Many2one(
        'lms.certificate.template',
        string='Certificate Template',
        help='FR-LMS-016: Certificate layout and authorized signatories used when generating completion certificates.'
    )
    certificate_validity_months = fields.Integer(
        string='Certificate Validity Override (Months)',
        default=-1,
        help='-1 uses Certificate Template / Organization default; 0 = Lifetime certificate.'
    )
    refresher_course_id = fields.Many2one('lms.course', string='Recertification / Refresher Course')

    is_mandatory = fields.Boolean(
        string='Mandatory Course',
        default=True,
        help='Mandatory courses strictly prevent skip/fast-forward and require passing assessment for compliance.'
    )
    course_level = fields.Selection([
        ('beginner', 'Beginner'),
        ('intermediate', 'Intermediate'),
        ('advanced', 'Advanced'),
        ('expert', 'Expert'),
    ], string='Course Level', default='beginner', required=True, tracking=True, index=True)
    pre_assessment_required = fields.Boolean(
        string='Require Pre-Training Assessment',
        default=False,
        help='When enabled, enrolled learners must submit the Pre-Training Assessment before starting course modules.'
    )

    # FR-LMS-005 & LMS #1: Course XP, Badges & Recognition
    use_custom_gamification = fields.Boolean(string='Custom Course Gamification Settings', default=True)
    gamification_points = fields.Float(string='Completion XP', default=50.0, help='XP earned by employee upon completing this course.')
    gamification_badge_id = fields.Many2one('kms.lms.badge', string='Course Completion Badge')
    leaderboard_eligible = fields.Boolean(string='Eligible for Monthly Leaderboard', default=True)
    monthly_score_weight = fields.Float(string='Monthly Recognition Weight (%)', default=100.0)

    # FR-LMS-006 & Section 9: Competency & IDP Mapping
    development_area = fields.Char(string='IDP Development Area / Skill Tag')
    target_proficiency_level = fields.Integer(string='Target Proficiency Level (1-5)', default=3)
    competency_ids = fields.Many2many('kms.expert.skill', 'lms_course_skill_rel', 'course_id', 'skill_id', string='Mapped Domain Competencies')
    external_competency_ids_str = fields.Char(string='Competency System Reference IDs (Comma-separated)')

    # FR-LMS-027..FR-LMS-029 & LMS #5: Custom Feedback Question Builder & Mandatory Gate
    feedback_required = fields.Boolean(string='Feedback Mandatory for Certificate', default=True)
    feedback_anonymous = fields.Boolean(string='Anonymous Feedback Mode', default=False)
    feedback_low_rating_threshold = fields.Float(string='Low-Rating Quality Flag Threshold (1-5)', default=3.0)
    feedback_question_ids = fields.One2many('lms.course.feedback.question', 'course_id', string='Custom Feedback Questions')
    feedback_ids = fields.One2many('lms.course.feedback', 'course_id', string='Learner Feedback Responses')
    avg_feedback_rating = fields.Float(string='Course Rating (Out of 5)', compute='_compute_feedback_stats', store=True)
    feedback_count = fields.Integer(string='Ratings Count', compute='_compute_feedback_stats', store=True)
    low_rating_flagged = fields.Boolean(string='Flagged for KMLID Quality Review', default=False, tracking=True)

    # Version Archiving
    course_version = fields.Integer(string='Course Version', default=1, readonly=True)
    is_superseded = fields.Boolean(
        string='Superseded Version',
        default=False,
        help='Superseded versions are hidden from general learner catalogs and preserved strictly for governance/audit inspection.'
    )
    superseded_by_id = fields.Many2one('lms.course', string='Superseded By (New Version)', readonly=True)

    state = fields.Selection([
        ('draft', 'Draft Content'),
        ('review', 'Under Review'),
        ('approved', 'Approved (Ready to Publish)'),
        ('published', 'Published & Active'),
        ('archived', 'Archived / Superseded')
    ], string='Status', default='draft', tracking=True, index=True)

    target_audience = fields.Selection([
        ('all', 'All Organization Employees'),
        ('department', 'Specific Departments / Directorates'),
        ('role', 'Specific Job Roles / Positions'),
        ('branch', 'Specific Branches / Operating Units'),
        ('individual', 'Specific Employees'),
    ], string='Target Audience Scope', default='all', required=True)

    target_department_ids = fields.Many2many('hr.department', string='Target Departments')
    target_operating_unit_ids = fields.Many2many('operating.unit', string='Target Branches / Operating Units')
    target_job_ids = fields.Many2many('hr.job', string='Target Job Positions')
    target_employee_ids = fields.Many2many('hr.employee', 'lms_course_target_emp_rel', 'course_id', 'employee_id', string='Target Employees')
    target_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_target_domains', store=False)
    target_domain_job_ids = fields.Many2many('hr.job', compute='_compute_target_domains', store=False)
    target_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_target_domains', store=False)

    deadline_days = fields.Integer(string='Completion Timeframe (Days)', default=30, help='Days allowed to complete upon enrollment')

    module_ids = fields.One2many('lms.course.module', 'course_id', string='Course Modules')
    lesson_ids = fields.One2many('lms.lesson', 'course_id', string='Course Chapters / Lessons')
    total_duration_hours = fields.Float(string='Total Duration (Hours)', compute='_compute_total_duration', store=True)

    question_ids = fields.One2many('lms.question.pool', 'course_id', string='Course Quiz Questions')
    assessment_ids = fields.One2many('lms.assessment', 'course_id', string='Linked Assessments')
    assessment_count = fields.Integer(string='Assessments', compute='_compute_assessment_count')

    enrollment_ids = fields.One2many('lms.enrollment', 'course_id', string='Employee Enrollments')
    enrollment_count = fields.Integer(string='Total Enrolled', compute='_compute_enrollment_stats')
    completed_count = fields.Integer(string='Completed', compute='_compute_enrollment_stats')
    compliance_rate = fields.Float(string='Compliance Rate (%)', compute='_compute_enrollment_stats')

    @api.depends('target_department_ids', 'target_operating_unit_ids', 'target_job_ids')
    def _compute_target_domains(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            ou_ids, job_ids, emp_ids = helper.resolve_cascading_scope_ids(
                rec.target_department_ids, rec.target_operating_unit_ids, rec.target_job_ids
            )
            rec.target_domain_ou_ids = [(6, 0, ou_ids)]
            rec.target_domain_job_ids = [(6, 0, job_ids)]
            rec.target_domain_emp_ids = [(6, 0, emp_ids)]

    def is_employee_in_target_group(self, emp):
        """Return True if target group is empty (all employees) or emp matches cascading target filters."""
        self.ensure_one()
        return self.env['kms.lms.scope.mixin'].matches_org_scope(
            emp,
            self.target_department_ids,
            self.target_operating_unit_ids,
            self.target_job_ids,
            self.target_employee_ids,
        )

    @api.model
    def _is_catalog_privileged(self, user=None):
        is_explicit = user is not None
        user = user or self.env.user
        return bool(
            (not is_explicit and self.env.su)
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or user.has_group('bunna_kms_lms.group_kms_lms_auditor')
        )

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if not bypass_access and not self.env.su and not self.env.context.get('bypass_lms_scope') and not self._is_catalog_privileged():
            emp = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
            all_recs = self.with_context(bypass_lms_scope=True).sudo().search(Domain(domain))
            enrolled_cids = set(self.env['lms.enrollment'].sudo().search([('employee_id', '=', emp.id)]).mapped('course_id.id')) if emp else set()
            visible_ids = [
                r.id for r in all_recs
                if r.id in enrolled_cids or (r.state == 'published' and not r.is_superseded and r.is_employee_in_target_group(emp))
            ]
            domain = Domain(domain) & Domain('id', 'in', visible_ids)
        return super()._search(domain, offset=offset, limit=limit, order=order, active_test=active_test, bypass_access=bypass_access)

    @api.depends('feedback_ids.average_rating', 'feedback_ids.state')
    def _compute_feedback_stats(self):
        for rec in self:
            submitted = rec.feedback_ids.filtered(lambda f: f.state == 'submitted')
            rec.feedback_count = len(submitted)
            rec.avg_feedback_rating = round(sum(submitted.mapped('average_rating')) / len(submitted), 2) if submitted else 0.0

    @api.depends('lesson_ids.duration_minutes')
    def _compute_total_duration(self):
        for rec in self:
            rec.total_duration_hours = sum(rec.lesson_ids.mapped('duration_minutes')) / 60.0

    @api.constrains('refresher_course_id')
    def _check_refresher_course_self(self):
        for rec in self:
            if rec.refresher_course_id and rec.refresher_course_id.id == rec.id:
                raise ValidationError(_("Validation Error: A course cannot reference itself as its Refresher Course."))

    def _compute_assessment_count(self):
        for rec in self:
            rec.assessment_count = len(rec.assessment_ids)

    def _compute_enrollment_stats(self):
        for rec in self:
            total = len(rec.enrollment_ids)
            completed = len(rec.enrollment_ids.filtered(lambda e: e.state == 'completed'))
            rec.enrollment_count = total
            rec.completed_count = completed
            rec.compliance_rate = (completed / total * 100.0) if total > 0 else 0.0

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('course_code', _('New')) == _('New'):
                vals['course_code'] = self.env['ir.sequence'].next_by_code('lms.course.sequence') or 'CRS-001'
        return super().create(vals_list)

    def action_submit_for_review(self):
        for rec in self:
            if not rec.lesson_ids:
                raise ValidationError(_("Validation Error: Add at least one lesson before submitting for review."))
            rec.write({'state': 'review'})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.reviewer_id, rec.create_uid],
                subject=_("Course Submitted for Review: %s") % rec.name,
                message_text=_("Course '%s' (%s) was submitted for L&D / KM quality review by %s.") % (
                    rec.name, rec.course_code, self.env.user.name
                ),
                toast_type='info',
            )
            if rec.reviewer_id:
                rec.activity_schedule(
                    'mail.mail_activity_data_todo',
                    summary=_('Review LMS Course: %s') % rec.name,
                    note=_("Please review course '%s' (%s).") % (rec.name, rec.course_code),
                    user_id=rec.reviewer_id.id,
                )

    def action_approve_course(self):
        for rec in self:
            if rec.reviewer_id and self.env.user != rec.reviewer_id and not self.env.is_admin() and not self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager'):
                raise UserError(_("Only the designated reviewer (%s) or LMS Administrator can approve this course.") % rec.reviewer_id.name)
            rec.write({'state': 'approved'})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.create_uid, rec.reviewer_id],
                subject=_("Course Approved: %s") % rec.name,
                message_text=_("Course '%s' (%s) was approved and is ready to publish by %s.") % (
                    rec.name, rec.course_code, self.env.user.name
                ),
                toast_type='success',
            )
            rec.activity_feedback(['mail.mail_activity_data_todo'])

    def action_return_to_draft(self):
        for rec in self:
            rec.write({'state': 'draft'})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.create_uid, rec.reviewer_id],
                subject=_("Course Returned to Draft: %s") % rec.name,
                message_text=_("Course '%s' (%s) was returned to Draft for revision by %s.") % (
                    rec.name, rec.course_code, self.env.user.name
                ),
                toast_type='warning',
            )

    def _validate_no_circular_prerequisites(self):
        """FR-LMS-004: Reject circular or conflicting module/chapter prerequisites."""
        self.ensure_one()
        def _has_cycle(nodes, adj_fn):
            state_map = {}  # 0=visiting, 1=visited
            def dfs(nid):
                st = state_map.get(nid)
                if st == 0:
                    return True
                if st == 1:
                    return False
                state_map[nid] = 0
                for nxt in adj_fn(nid):
                    if dfs(nxt):
                        return True
                state_map[nid] = 1
                return False
            return any(dfs(n) for n in nodes)

        mod_map = {m.id: m.prerequisite_module_ids.ids for m in self.module_ids}
        if _has_cycle(list(mod_map.keys()), lambda nid: mod_map.get(nid, [])):
            raise ValidationError(_("Prerequisite Validation Error: Circular or conflicting Module prerequisites detected in '%s'.") % self.name)

        chap_map = {l.id: l.prerequisite_lesson_ids.ids for l in self.lesson_ids}
        if _has_cycle(list(chap_map.keys()), lambda nid: chap_map.get(nid, [])):
            raise ValidationError(_("Prerequisite Validation Error: Circular or conflicting Chapter prerequisites detected in '%s'.") % self.name)

    def action_publish_course(self):
        """Publish course so target-group employees see it on their Dashboard (no forced notification; EDS sets mandatory+notification)."""
        for rec in self:
            if not rec.lesson_ids:
                raise ValidationError(_("Validation Error: Cannot publish a course without any lessons or chapters."))
            rec._validate_no_circular_prerequisites()
            rec.write({'state': 'published'})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.create_uid, rec.reviewer_id],
                subject=_("Course Published to Catalog: %s") % rec.name,
                message_text=_("Course '%s' (%s) has been published by %s and is visible to the Target Group on the LMS Dashboard.") % (
                    rec.name, rec.course_code, self.env.user.name
                ),
                toast_type='success',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='approve',
                subsystem='lms_course',
                res_model='lms.course',
                res_id=rec.id,
                document_name=rec.name,
                version_label=f"v{rec.course_version}",
                company_id=rec.company_id.id,
                details=f"Course published by {self.env.user.name}.",
            )

    def enroll_from_eds(self, employees, deadline_date=None):
        """LMS #7: Courses routed from Employee Development System (EDS) become Mandatory + trigger Notification."""
        self.ensure_one()
        if not employees:
            return self.env['lms.enrollment']
        Enrollment = self.env['lms.enrollment'].sudo()
        due_date = deadline_date or (fields.Date.context_today(self) + datetime.timedelta(days=self.deadline_days or 30))
        created = Enrollment
        for emp in employees:
            existing = Enrollment.search([('course_id', '=', self.id), ('employee_id', '=', emp.id)], limit=1)
            if existing:
                existing.write({'enroll_source': 'eds', 'is_mandatory_assignment': True})
                enr = existing
            else:
                enr = Enrollment.create({
                    'course_id': self.id,
                    'employee_id': emp.id,
                    'enrollment_date': fields.Date.context_today(self),
                    'deadline_date': due_date,
                    'enroll_source': 'eds',
                    'is_mandatory_assignment': True,
                    'state': 'enrolled',
                })
            created |= enr
            if emp.user_id:
                self.env['kms.lms.audit.log'].notify_users(
                    enr, [emp.user_id],
                    subject=_("Mandatory EDS Training Assigned: %s") % self.name,
                    message_text=_("Employee Development System (EDS) assigned you to mandatory course '%s' (Due Date: %s).") % (
                        self.name, due_date
                    ),
                    toast_type='warning',
                )
        return created

    def action_archive_course(self):
        for rec in self:
            rec.write({'state': 'archived'})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.create_uid, rec.reviewer_id],
                subject=_("Course Archived: %s") % rec.name,
                message_text=_("Course '%s' (%s) was archived by %s.") % (rec.name, rec.course_code, self.env.user.name),
                toast_type='warning',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='archive', subsystem='lms_course', res_model='lms.course',
                res_id=rec.id, document_name=rec.name, company_id=rec.company_id.id,
                details=f"Course archived by {self.env.user.name}.",
            )

    def action_minor_correction_mode(self):
        """FR-LMS-001 Step 8: Explicit Minor Correction (edit existing published version in place without resetting learner progress)."""
        for rec in self:
            rec.message_post(body=_("Minor Correction applied to %s v%s by %s. Learner progress preserved.") % (
                rec.name, rec.course_version, self.env.user.name
            ))
            self.env['kms.lms.audit.log'].log_event(
                action='modify', subsystem='lms_course', res_model='lms.course',
                res_id=rec.id, document_name=rec.name, version_label=f"v{rec.course_version}",
                company_id=rec.company_id.id,
                details=f"Minor Correction saved in-place by {self.env.user.name} (existing learner progress preserved).",
            )

    def action_supersede_and_create_version(self):
        """
        FR-LMS-001 Step 8 & FR-LMS-015: Substantive Change creates new version, archives prior version,
        keeps completed learners' completions intact, and resets in-progress/not-started learners onto new version from start.
        """
        self.ensure_one()
        new_version_num = self.course_version + 1
        base_name = self.name.rsplit(' (v', 1)[0]
        new_course = self.copy({
            'name': f"{base_name} (v{new_version_num})",
            'course_version': new_version_num,
            'state': 'draft',
            'is_superseded': False,
            'superseded_by_id': False,
        })
        # Reset incomplete learners onto new version from the beginning while completed records stay on old version
        incomplete_enrs = self.enrollment_ids.filtered(lambda e: e.state != 'completed')
        for enr in incomplete_enrs:
            enr.sudo().write({
                'course_id': new_course.id,
                'state': 'enrolled',
                'progress_percentage': 0.0,
                'current_lesson_id': False,
                'last_video_seconds': 0,
                'max_watched_seconds': 0,
                'total_watch_seconds': 0,
                'pre_assessment_passed': False,
                'post_assessment_passed': False,
                'pre_assessment_score': 0.0,
                'post_assessment_score': 0.0,
                'completed_lesson_ids': [(5, 0, 0)],
            })
        self.write({
            'state': 'archived',
            'is_superseded': True,
            'superseded_by_id': new_course.id,
        })
        self.env['kms.lms.audit.log'].log_event(
            action='archive', subsystem='lms_course', res_model='lms.course',
            res_id=self.id, document_name=self.name, version_label=f"v{self.course_version}",
            company_id=self.company_id.id,
            details=f"Substantive Change: Created v{new_version_num}; {len(incomplete_enrs)} incomplete learners migrated to start new version.",
        )
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'lms.course',
            'res_id': new_course.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_self_enroll(self):
        """Allow employees to self-enroll in optional courses within their company."""
        self.ensure_one()
        if self.state != 'published' or self.is_superseded:
            raise UserError(_("Only active published courses are available for enrollment."))
        emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if not emp:
            raise UserError(_("No active employee profile found for your user account."))
        existing = self.env['lms.enrollment'].search([('course_id', '=', self.id), ('employee_id', '=', emp.id)], limit=1)
        if existing:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'lms.enrollment',
                'res_id': existing.id,
                'view_mode': 'form',
                'target': 'current',
            }
        due_date = fields.Date.context_today(self) + datetime.timedelta(days=self.deadline_days or 30)
        enrollment = self.env['lms.enrollment'].create({
            'course_id': self.id,
            'employee_id': emp.id,
            'enrollment_date': fields.Date.context_today(self),
            'deadline_date': due_date,
            'state': 'enrolled',
        })
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'lms.enrollment',
            'res_id': enrollment.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _auto_enroll_target_audience(self):
        """Evaluates target audience (company, department, role, branch, individual) and creates enrollments."""
        emp_obj = self.env['hr.employee']
        domain = [('active', '=', True)]
        if self.company_id:
            domain.append(('company_id', '=', self.company_id.id))

        if self.target_audience == 'department' and self.target_department_ids:
            domain.append(('department_id', 'in', self.target_department_ids.ids))
        elif self.target_audience == 'role' and self.target_job_ids:
            domain.append(('job_id', 'in', self.target_job_ids.ids))
        elif self.target_audience == 'branch' and self.target_operating_unit_ids:
            if 'default_operating_unit_id' in emp_obj._fields:
                domain.append(('default_operating_unit_id', 'in', self.target_operating_unit_ids.ids))
        elif self.target_audience == 'individual' and self.target_employee_ids:
            domain.append(('id', 'in', self.target_employee_ids.ids))

        target_employees = emp_obj.search(domain)
        enrollment_obj = self.env['lms.enrollment']

        existing_emp_ids = set(enrollment_obj.search([('course_id', '=', self.id)]).mapped('employee_id.id'))
        to_enroll_emps = target_employees.filtered(lambda e: e.id not in existing_emp_ids)
        if to_enroll_emps:
            due_date = fields.Date.context_today(self) + datetime.timedelta(days=self.deadline_days or 30)
            vals_list = [{
                'course_id': self.id,
                'employee_id': emp.id,
                'enrollment_date': fields.Date.context_today(self),
                'deadline_date': due_date,
                'state': 'enrolled'
            } for emp in to_enroll_emps]
            enrollments = enrollment_obj.create(vals_list)
            company = self.company_id or self.env.company
            if company.lms_assignment_notify_email:
                for enr in enrollments:
                    if enr.employee_id.user_id and enr.employee_id.user_id.partner_id:
                        enr.message_post(
                            body=_("You have been assigned to training course '%s' (Due Date: %s).") % (self.name, due_date),
                            partner_ids=[enr.employee_id.user_id.partner_id.id],
                        )

    @api.model
    def get_learner_dashboard_data(self, level_filter='', search_text=''):
        """LMS #1, #3, #6, #7, #8: Return target-group visible courses, ratings, XP profile, and Pre/Post learning curve."""
        emp = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        domain = [('state', '=', 'published'), ('is_superseded', '=', False)]
        if level_filter:
            domain.append(('course_level', '=', level_filter))
        if search_text:
            domain += ['|', ('name', 'ilike', search_text), ('course_code', 'ilike', search_text)]
        courses = self.search(domain, order='create_date desc')
        Enrollment = self.env['lms.enrollment'].sudo()
        my_enrs = {e.course_id.id: e for e in Enrollment.search([('employee_id', '=', emp.id)])} if emp else {}
        lvl_labels = dict(self._fields['course_level'].selection)

        course_cards = []
        for c in courses:
            enr = my_enrs.get(c.id)
            if not enr and not c.is_employee_in_target_group(emp):
                continue
            course_cards.append({
                'id': c.id,
                'name': c.name,
                'code': c.course_code,
                'category': c.category_id.name if c.category_id else '',
                'level': c.course_level or 'beginner',
                'level_label': lvl_labels.get(c.course_level, 'Beginner'),
                'duration_hours': round(c.total_duration_hours or 0.0, 2),
                'xp': int(c.gamification_points or 0),
                'avg_rating': round(c.avg_feedback_rating or 0.0, 2),
                'feedback_count': c.feedback_count or 0,
                'modules_count': len(c.module_ids),
                'chapters_count': len(c.lesson_ids),
                'enrollment_id': enr.id if enr else False,
                'enrollment_state': enr.state if enr else 'not_enrolled',
                'progress_percentage': round(enr.progress_percentage, 1) if enr else 0.0,
                'is_mandatory_assignment': bool(enr and (enr.is_mandatory_assignment or enr.enroll_source == 'eds')),
                'enroll_source': enr.enroll_source if enr else 'catalog',
                'pre_score': round(enr.pre_assessment_score, 1) if enr else 0.0,
                'post_score': round(enr.post_assessment_score, 1) if enr else 0.0,
                'learning_gain': round(enr.learning_gain, 1) if enr else 0.0,
            })

        gamification = self.env['hr.employee'].get_gamification_leaderboard_data(period='month')
        learning_curve = [
            {
                'course_name': e.course_id.name,
                'pre_score': round(e.pre_assessment_score or 0.0, 1),
                'post_score': round(e.post_assessment_score or 0.0, 1),
                'gain': round(e.learning_gain or 0.0, 1),
                'state': e.state,
            }
            for e in Enrollment.search([('employee_id', '=', emp.id)], order='enrollment_date asc')
            if e.pre_assessment_passed or e.post_assessment_passed
        ] if emp else []

        return {
            'courses': course_cards,
            'my_profile': gamification.get('my_profile', {}),
            'leaderboard': gamification.get('leaderboard', []),
            'badge_levels': gamification.get('badge_levels', []),
            'overall_max_xp': gamification.get('overall_max_xp', 0.0),
            'learning_curve': learning_curve,
        }

    def action_open_course_player_ui(self):
        """Enroll (if needed) and open the modern OWL Learning Player UI directly."""
        self.ensure_one()
        emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if not emp:
            raise UserError(_("No active employee profile found for your account."))
        enr = self.env['lms.enrollment'].sudo().search([('course_id', '=', self.id), ('employee_id', '=', emp.id)], limit=1)
        if not enr:
            due = fields.Date.context_today(self) + datetime.timedelta(days=self.deadline_days or 30)
            enr = self.env['lms.enrollment'].sudo().create({
                'course_id': self.id,
                'employee_id': emp.id,
                'enrollment_date': fields.Date.context_today(self),
                'deadline_date': due,
                'state': 'enrolled',
                'enroll_source': 'catalog',
            })
        return enr.action_open_player_ui()


def _append_course_sequence(recordset, vals_list):
    """Ensure newly added modules/lessons default to the bottom (max sequence + 10) per course."""
    course_ids = {v.get('course_id') for v in vals_list if v.get('course_id')}
    max_seq = {}
    if course_ids:
        for cid in course_ids:
            last = recordset.sudo().search([('course_id', '=', cid)], order='sequence desc, id desc', limit=1)
            max_seq[cid] = last.sequence if last else 0
    for vals in vals_list:
        cid = vals.get('course_id')
        if not cid:
            continue
        cur_max = max_seq.get(cid, 0)
        seq = vals.get('sequence')
        if seq is None or (cur_max > 0 and seq <= 10):
            new_seq = cur_max + 10
            vals['sequence'] = new_seq
            max_seq[cid] = new_seq
        elif seq > cur_max:
            max_seq[cid] = seq


class LmsCourseModule(models.Model):
    """
    FR-LMS-002 & FR-LMS-004: Course Module Grouping with Module-Level Prerequisites.
    """
    _name = 'lms.course.module'
    _description = 'LMS Course Module'
    _order = 'sequence, id'

    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', related='course_id.company_id', store=True, index=True)
    name = fields.Char(string='Module Title', required=True)
    sequence = fields.Integer(string='Sequence', default=10)
    description = fields.Text(string='Module Objectives')
    prerequisite_module_ids = fields.Many2many(
        'lms.course.module', 'lms_module_prereq_rel', 'module_id', 'prereq_module_id',
        string='Prerequisite Modules', domain="[('course_id', '=', course_id), ('id', '!=', id)]",
    )
    lesson_ids = fields.One2many('lms.lesson', 'module_id', string='Chapters')

    @api.model_create_multi
    def create(self, vals_list):
        _append_course_sequence(self, vals_list)
        return super().create(vals_list)

    @api.constrains('course_id', 'name', 'prerequisite_module_ids')
    def _check_module_uniqueness_and_cycles(self):
        for rec in self:
            norm_name = (rec.name or '').strip().lower()
            if norm_name and rec.course_id:
                dup = rec.course_id.module_ids.filtered(
                    lambda m: m.id != rec.id and (m.name or '').strip().lower() == norm_name
                )
                if dup:
                    raise ValidationError(_(
                        "Duplicate Module Blocked: Module '%s' already exists in course '%s'."
                    ) % (rec.name, rec.course_id.name))
            visited = set()
            stack = list(rec.prerequisite_module_ids)
            while stack:
                curr = stack.pop()
                if curr.id == rec.id:
                    raise ValidationError(_(
                        "Circular Prerequisite Blocked: Module '%s' cannot depend on itself."
                    ) % rec.name)
                if curr.course_id != rec.course_id:
                    raise ValidationError(_(
                        "Prerequisite Module '%s' must belong to the same Course as '%s'."
                    ) % (curr.name, rec.name))
                if curr.id not in visited:
                    visited.add(curr.id)
                    stack.extend(curr.prerequisite_module_ids)


class LmsLesson(models.Model):
    """
    FR-LMS-004, FR-LMS-011, FR-LMS-012: Course Chapters inside Modules with Chapter Prerequisites.
    """
    _name = 'lms.lesson'
    _description = 'LMS Course Chapter / Lesson'
    _order = 'sequence, id'

    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade')
    module_id = fields.Many2one('lms.course.module', string='Module', domain="[('course_id', '=', course_id)]", ondelete='set null')
    company_id = fields.Many2one('res.company', related='course_id.company_id', store=True, index=True)
    name = fields.Char(string='Chapter / Lesson Title', required=True)
    sequence = fields.Integer(string='Sequence', default=10)
    prerequisite_lesson_ids = fields.Many2many(
        'lms.lesson', 'lms_lesson_prereq_rel', 'lesson_id', 'prereq_lesson_id',
        string='Prerequisite Chapters', domain="[('course_id', '=', course_id), ('module_id', '=', module_id), ('id', '!=', id)]",
    )

    @api.model_create_multi
    def create(self, vals_list):
        _append_course_sequence(self, vals_list)
        return super().create(vals_list)

    lesson_type = fields.Selection([
        ('video', 'Internal Hosted Video (Protected)'),
        ('document', 'Reading / SOP Document Review'),
        ('interactive', 'HTML5 Interactive Guide')
    ], string='Module Type', default='video', required=True)

    duration_minutes = fields.Integer(string='Expected Duration (Minutes)', default=15, required=True)

    # Internal Video Asset link
    video_asset_id = fields.Many2one('lms.video.asset', string='Internal Video Asset')

    # Reading Document link
    document_id = fields.Many2one('kms.document', string='Linked Governed SOP / Manual')
    interactive_file = fields.Binary(string='Upload HTML5 Guide (.html)')
    interactive_filename = fields.Char(string='HTML5 File Name')
    content_html = fields.Html(string='Lesson Body / Instructions')

    @api.onchange('interactive_file')
    def _onchange_interactive_file(self):
        for rec in self:
            if not rec.interactive_file:
                continue
            html_body = rec._decode_html_bytes(rec.interactive_file)
            if html_body:
                rec.content_html = html_body

    @api.model
    def _decode_html_bytes(self, b64_data):
        import base64
        import re
        try:
            raw = base64.b64decode(b64_data).decode('utf-8', errors='replace')
        except Exception:
            return ''
        m = re.search(r'<body[^>]*>(.*?)</body>', raw, flags=re.IGNORECASE | re.DOTALL)
        return m.group(1).strip() if m else raw.strip()

    def _resolve_interactive_html(self):
        import re
        self.ensure_one()
        html = self.content_html or ''
        if 'o_file_box' in html and 'text/html' in html:
            m = re.search(r'data-attachment-id=["\'](\d+)["\']', html)
            if m:
                att = self.env['ir.attachment'].sudo().browse(int(m.group(1))).exists()
                if att and att.datas:
                    decoded = self._decode_html_bytes(att.datas)
                    if decoded:
                        return decoded
        if (not html or html == '<p><br></p>') and self.interactive_file:
            decoded = self._decode_html_bytes(self.interactive_file)
            if decoded:
                return decoded
        return html

    can_skip = fields.Boolean(
        string='Allow Fast-Forward / Skip',
        default=False,
        help='Must remain False for compliance courses to enforce full playback watching.'
    )

    @api.onchange('module_id')
    def _onchange_module_id_filter_prereqs(self):
        for rec in self:
            if rec.prerequisite_lesson_ids:
                rec.prerequisite_lesson_ids = rec.prerequisite_lesson_ids.filtered(
                    lambda p: (not rec.course_id or p.course_id == rec.course_id)
                    and p.module_id == rec.module_id
                    and p.id != rec.id
                )

    @api.constrains('course_id', 'module_id', 'name', 'prerequisite_lesson_ids')
    def _check_prerequisite_lesson_scope(self):
        for rec in self:
            norm_name = (rec.name or '').strip().lower()
            if norm_name and rec.course_id:
                dup = rec.course_id.lesson_ids.filtered(
                    lambda l: l.id != rec.id
                    and l.module_id == rec.module_id
                    and (l.name or '').strip().lower() == norm_name
                )
                if dup:
                    raise ValidationError(_(
                        "Duplicate Chapter Blocked: Chapter '%s' already exists in this module/course."
                    ) % rec.name)
            visited = set()
            stack = list(rec.prerequisite_lesson_ids)
            while stack:
                prereq = stack.pop()
                if prereq.id == rec.id:
                    raise ValidationError(_(
                        "Circular Prerequisite Blocked: Chapter '%s' cannot depend on itself."
                    ) % rec.name)
                if prereq in rec.prerequisite_lesson_ids and (prereq.course_id != rec.course_id or prereq.module_id != rec.module_id):
                    raise ValidationError(_(
                        "Prerequisite Chapter '%s' must belong to the same Course and Module as '%s'."
                    ) % (prereq.name, rec.name))
                if prereq.id not in visited:
                    visited.add(prereq.id)
                    stack.extend(prereq.prerequisite_lesson_ids)

    @api.constrains('course_id', 'can_skip')
    def _check_mandatory_skip_policy(self):
        for rec in self:
            company = rec.course_id.company_id or self.env.company
            if rec.course_id.is_mandatory and company.lms_enforce_anti_skip and rec.can_skip:
                raise ValidationError(_("Policy Violation: Mandatory courses cannot allow fast-forward / skipping when anti-skip protection is enabled."))


class LmsEnrollment(models.Model):
    """
    Tracking learner progress, resume timestamp, sequential gates, and compliance state.
    """
    _name = 'lms.enrollment'
    _description = 'Employee Course Enrollment & Progress'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'enrollment_date desc'

    company_id = fields.Many2one('res.company', related='course_id.company_id', store=True, index=True)
    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade')
    course_level = fields.Selection(related='course_id.course_level', string='Course Level', store=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, ondelete='cascade')
    gender = fields.Selection(related='employee_id.gender', string='Gender', store=True, index=True)
    department_id = fields.Many2one('hr.department', string='Department', related='employee_id.department_id', store=True, index=True)
    operating_unit_id = fields.Many2one('operating.unit', string='Operating Unit / Branch', related='employee_id.default_operating_unit_id', store=True, index=True)
    job_id = fields.Many2one('hr.job', string='Job Position', related='employee_id.job_id', store=True, index=True)
    enroll_source = fields.Selection([
        ('catalog', 'Course Dashboard / Self-Enrolled'),
        ('eds', 'Employee Development System (EDS)'),
        ('manager', 'HR / Direct Assignment'),
    ], string='Enrollment Source', default='catalog', tracking=True)
    is_mandatory_assignment = fields.Boolean(string='Mandatory Assignment (EDS/Policy)', default=False)

    enrollment_date = fields.Date(string='Enrolled On', default=fields.Date.context_today)
    deadline_date = fields.Date(string='Completion Due Date', required=True)
    completion_date = fields.Date(string='Actual Completed Date')

    progress_percentage = fields.Float(string='Progress (%)', default=0.0, tracking=True)
    current_lesson_id = fields.Many2one('lms.lesson', string='Current Lesson / Resume Point')
    last_video_seconds = fields.Integer(string='Last Playback Second (Resume Point)', default=0)
    max_watched_seconds = fields.Integer(string='Max Continuous Watched Second', default=0)
    total_watch_seconds = fields.Integer(string='Total Active Watch Seconds', default=0)

    pre_assessment_passed = fields.Boolean(string='Pre-Assessment Completed', default=False)
    post_assessment_passed = fields.Boolean(string='Post-Assessment Passed', default=False)
    pre_assessment_score = fields.Float(string='Pre-Assessment Score (%)', default=0.0, readonly=True)
    post_assessment_score = fields.Float(string='Post-Assessment Score (%)', default=0.0, readonly=True)
    learning_gain = fields.Float(string='Learning Gain (Post - Pre %)', compute='_compute_learning_gain', store=True)
    attempt_exhausted = fields.Boolean(string='Assessment Attempts Exhausted', default=False, tracking=True)
    feedback_ids = fields.One2many('lms.course.feedback', 'enrollment_id', string='Course Reaction / Feedback')
    feedback_submitted = fields.Boolean(string='Reaction / Feedback Submitted', compute='_compute_feedback_submitted', store=True)

    state = fields.Selection([
        ('enrolled', 'Not Started'),
        ('in_progress', 'In Progress'),
        ('pending_feedback', 'Pending Feedback'),
        ('completed', 'Completed & Certified'),
        ('overdue', 'Overdue Compliance')
    ], string='Status', default='enrolled', tracking=True, index=True)

    @api.depends('pre_assessment_passed', 'post_assessment_passed', 'pre_assessment_score', 'post_assessment_score')
    def _compute_learning_gain(self):
        for rec in self:
            if rec.pre_assessment_passed and rec.post_assessment_passed:
                rec.learning_gain = round((rec.post_assessment_score or 0.0) - (rec.pre_assessment_score or 0.0), 2)
            else:
                rec.learning_gain = 0.0

    @api.depends('feedback_ids.state')
    def _compute_feedback_submitted(self):
        for rec in self:
            rec.feedback_submitted = any(f.state == 'submitted' for f in rec.feedback_ids)

    completed_lesson_ids = fields.Many2many('lms.lesson', 'lms_enrollment_lesson_rel', 'enrollment_id', 'lesson_id', string='Completed Lessons')
    attempt_ids = fields.One2many('lms.assessment.attempt', 'enrollment_id', string='Assessment Attempts')
    course_assessment_ids = fields.One2many(related='course_id.assessment_ids', readonly=True, string='Course Assessments')
    current_video_asset_id = fields.Many2one('lms.video.asset', related='current_lesson_id.video_asset_id', readonly=True)

    def _check_learning_path_prerequisite(self):
        """Enforce FR-LMS-002 strict learning path ordering before starting/completing a course."""
        self.ensure_one()
        strict_paths = self.env['lms.learning.path'].sudo().search([
            ('enforce_strict_sequence', '=', True),
            ('course_line_ids.course_id', '=', self.course_id.id),
        ])
        for path in strict_paths:
            lines = path.course_line_ids.sorted(lambda l: (l.sequence, l.id))
            for idx, line in enumerate(lines):
                if line.course_id == self.course_id and idx > 0:
                    prev_course = lines[idx - 1].course_id
                    prev_enr = self.sudo().search([
                        ('course_id', '=', prev_course.id),
                        ('employee_id', '=', self.employee_id.id),
                        ('state', '=', 'completed'),
                    ], limit=1)
                    if not prev_enr:
                        raise UserError(_(
                            "Learning Path Sequence Enforced (%s): You must complete '%s' before unlocking '%s'."
                        ) % (path.name, prev_course.name, self.course_id.name))

    def _get_blocking_course_pre_quiz(self):
        """Return unsubmitted course-level Pre-Quiz (no prerequisite chapter set), if any."""
        self.ensure_one()
        course_pres = self.course_id.assessment_ids.filtered(
            lambda a: a.assessment_role == 'pre' and not a.prerequisite_lesson_id
        )
        for pre_quiz in course_pres:
            if not pre_quiz._is_submitted_for_enrollment(self):
                return pre_quiz
        if self.course_id.pre_assessment_required and not self.pre_assessment_passed:
            legacy_pres = self.course_id.assessment_ids.filtered(lambda a: a.assessment_role == 'pre')
            for pre_quiz in legacy_pres:
                if not pre_quiz._is_submitted_for_enrollment(self):
                    return pre_quiz
        return self.env['lms.assessment']

    def _get_blocking_chapter_pre_quiz(self, lesson):
        """Return unsubmitted Pre-Quiz bound to this specific chapter, if any."""
        self.ensure_one()
        if not lesson:
            return self.env['lms.assessment']
        chap_pres = self.course_id.assessment_ids.filtered(
            lambda a: a.assessment_role == 'pre' and a.prerequisite_lesson_id.id == lesson.id
        )
        for pre_quiz in chap_pres:
            if not pre_quiz._is_submitted_for_enrollment(self):
                return pre_quiz
        return self.env['lms.assessment']

    def _get_pending_chapter_post_quiz(self, exclude_lesson=None):
        """Return an unpassed Post-Quiz attached to any already-completed chapter."""
        self.ensure_one()
        completed = self.completed_lesson_ids
        if not completed:
            return self.env['lms.assessment']
        chap_posts = self.course_id.assessment_ids.filtered(
            lambda a: a.assessment_role == 'post'
            and a.prerequisite_lesson_id
            and a.prerequisite_lesson_id in completed
            and (not exclude_lesson or a.prerequisite_lesson_id.id != exclude_lesson.id)
        )
        for post_quiz in chap_posts:
            if not post_quiz._is_passed_for_enrollment(self):
                return post_quiz
        return self.env['lms.assessment']

    def _check_pre_assessment_gate(self):
        """Enforce course-start Pre-Quiz submission before opening or completing any chapter or module."""
        self.ensure_one()
        blocking_pre = self._get_blocking_course_pre_quiz()
        if blocking_pre:
            raise UserError(_(
                "Pre-Assessment Gate: Please complete the Course Pre-Quiz '%s' at the beginning before starting course modules or chapters."
            ) % blocking_pre.name)

    def _check_pending_chapter_post_quiz(self, exclude_lesson=None):
        """Prevent advancing to other chapters/modules while a completed chapter's Post-Quiz remains unpassed."""
        self.ensure_one()
        pending_post = self._get_pending_chapter_post_quiz(exclude_lesson=exclude_lesson)
        if pending_post:
            raise UserError(_(
                "Chapter Quiz Gate Enforced: You must pass Post-Quiz '%s' for completed chapter '%s' before moving forward to other chapters or modules."
            ) % (pending_post.name, pending_post.prerequisite_lesson_id.name))

    def _check_lesson_prerequisites(self, lesson):
        """Enforce explicit module/chapter prerequisites and mandatory sequential order for a target lesson."""
        self.ensure_one()
        if lesson.module_id and lesson.module_id.prerequisite_module_ids:
            for p_mod in lesson.module_id.prerequisite_module_ids:
                missing_mod_chaps = p_mod.lesson_ids - self.completed_lesson_ids
                if missing_mod_chaps:
                    raise UserError(_("Module Prerequisite Enforced: Complete module '%s' before '%s'.") % (p_mod.name, lesson.module_id.name))
                mod_posts = self.course_id.assessment_ids.filtered(
                    lambda a: a.assessment_role == 'post' and a.prerequisite_lesson_id in p_mod.lesson_ids and not a._is_passed_for_enrollment(self)
                )
                if mod_posts:
                    raise UserError(_("Module Quiz Prerequisite Enforced: Pass Post-Quiz '%s' in module '%s' before starting '%s'.") % (
                        mod_posts[0].name, p_mod.name, lesson.module_id.name
                    ))

        if lesson.prerequisite_lesson_ids:
            missing_chaps = lesson.prerequisite_lesson_ids - self.completed_lesson_ids
            if missing_chaps:
                raise UserError(_("Chapter Prerequisite Enforced: Complete '%s' before '%s'.") % (missing_chaps[0].name, lesson.name))
            chap_posts = self.course_id.assessment_ids.filtered(
                lambda a: a.assessment_role == 'post' and a.prerequisite_lesson_id in lesson.prerequisite_lesson_ids and not a._is_passed_for_enrollment(self)
            )
            if chap_posts:
                raise UserError(_("Chapter Quiz Prerequisite Enforced: Pass Post-Quiz '%s' for '%s' before starting '%s'.") % (
                    chap_posts[0].name, chap_posts[0].prerequisite_lesson_id.name, lesson.name
                ))

        if self.course_id.is_mandatory:
            prior_incomplete = self.course_id.lesson_ids.filtered(
                lambda l: (l.sequence, l.id) < (lesson.sequence, lesson.id) and l not in self.completed_lesson_ids
            )
            if prior_incomplete:
                raise UserError(_("Sequential Learning Enforced: Complete '%s' before starting or completing '%s'.") % (
                    prior_incomplete[0].name, lesson.name
                ))

    def action_start_course(self):
        self.ensure_one()
        self._check_learning_path_prerequisite()
        blocking_course_pre = self._get_blocking_course_pre_quiz()
        if blocking_course_pre:
            return blocking_course_pre.action_start_exam(employee_id=self.employee_id.id)

        ordered_lessons = self.course_id.lesson_ids.sorted(lambda l: (l.sequence, l.id))
        first_pending = ordered_lessons.filtered(lambda l: l not in self.completed_lesson_ids)[:1] or ordered_lessons[:1]
        if self.state == 'enrolled':
            vals = {'state': 'in_progress'}
            if not self.current_lesson_id and first_pending:
                vals['current_lesson_id'] = first_pending.id
            self.write(vals)
        elif not self.current_lesson_id and first_pending:
            self.current_lesson_id = first_pending.id

        pending_post = self._get_pending_chapter_post_quiz()
        if pending_post:
            return pending_post.action_start_exam(employee_id=self.employee_id.id)

        if self.current_lesson_id:
            chap_pre = self._get_blocking_chapter_pre_quiz(self.current_lesson_id)
            if chap_pre:
                return chap_pre.action_start_exam(employee_id=self.employee_id.id)

        if ordered_lessons and len(self.completed_lesson_ids) >= len(ordered_lessons):
            final_posts = self.course_id.assessment_ids.filtered(
                lambda a: a.assessment_role == 'post' and not a.prerequisite_lesson_id and not a._is_passed_for_enrollment(self)
            )
            if final_posts:
                return final_posts[0].action_start_exam(employee_id=self.employee_id.id)

    def action_complete_current_lesson(self):
        """UI button helper to complete lesson modules and auto-launch Chapter Pre/Post quizzes when applicable."""
        self.ensure_one()
        self._check_learning_path_prerequisite()
        blocking_course_pre = self._get_blocking_course_pre_quiz()
        if blocking_course_pre:
            return blocking_course_pre.action_start_exam(employee_id=self.employee_id.id)

        ordered_lessons = self.course_id.lesson_ids.sorted(lambda l: (l.sequence, l.id))
        lesson = self.current_lesson_id or ordered_lessons.filtered(lambda l: l not in self.completed_lesson_ids)[:1] or ordered_lessons[:1]
        if not lesson:
            raise UserError(_("This course has no lessons configured."))

        pending_post = self._get_pending_chapter_post_quiz()
        if pending_post:
            return pending_post.action_start_exam(employee_id=self.employee_id.id)

        chap_pre = self._get_blocking_chapter_pre_quiz(lesson)
        if chap_pre:
            return chap_pre.action_start_exam(employee_id=self.employee_id.id)

        company = self.company_id or self.env.company
        if lesson.lesson_type == 'video' and company.lms_enforce_anti_skip and not lesson.can_skip:
            duration = lesson.video_asset_id.duration_seconds if lesson.video_asset_id else (lesson.duration_minutes * 60)
            if self.max_watched_seconds < int(duration * 0.90):
                raise UserError(_(
                    "Anti-Skip Policy Enforced: Mandatory video lesson '%s' must be watched at least 90%% (%d / %d sec recorded)."
                ) % (lesson.name, self.max_watched_seconds, duration))

        self.record_lesson_completion(lesson.id)

        chap_post = self.course_id.assessment_ids.filtered(
            lambda a: a.assessment_role == 'post' and a.prerequisite_lesson_id.id == lesson.id and not a._is_passed_for_enrollment(self)
        )[:1]
        if chap_post:
            return chap_post.action_start_exam(employee_id=self.employee_id.id)

        if self.current_lesson_id and self.current_lesson_id.id != lesson.id:
            next_chap_pre = self._get_blocking_chapter_pre_quiz(self.current_lesson_id)
            if next_chap_pre:
                return next_chap_pre.action_start_exam(employee_id=self.employee_id.id)

        if ordered_lessons and len(self.completed_lesson_ids) >= len(ordered_lessons):
            final_post = self.course_id.assessment_ids.filtered(
                lambda a: a.assessment_role == 'post' and not a.prerequisite_lesson_id and not a._is_passed_for_enrollment(self)
            )[:1]
            if final_post:
                return final_post.action_start_exam(employee_id=self.employee_id.id)

    def action_open_feedback_form(self):
        """Open (or create) Course Reaction / Feedback + 5-Star Rating form with author-defined questions."""
        self.ensure_one()
        fb = self.feedback_ids[:1]
        if not fb:
            fb = self.env['lms.course.feedback'].create({
                'company_id': (self.company_id or self.env.company).id,
                'course_id': self.course_id.id,
                'enrollment_id': self.id,
                'employee_id': self.employee_id.id,
                'is_anonymous': self.course_id.feedback_anonymous,
            })
        fb._ensure_question_lines()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Course Reaction & Star Rating'),
            'res_model': 'lms.course.feedback',
            'res_id': fb.id,
            'view_mode': 'form',
            'target': 'new' if self.env.context.get('dialog') else 'current',
        }

    def _finalize_course_completion(self):
        """Complete course only when content + post-assessment (if any) + feedback (if required) are all satisfied."""
        for rec in self:
            post_exams = rec.course_id.assessment_ids.filtered(lambda a: a.assessment_role == 'post')
            if post_exams and not all(a._is_passed_for_enrollment(rec) for a in post_exams):
                continue
            total_lessons = len(rec.course_id.lesson_ids)
            if total_lessons and len(rec.completed_lesson_ids) < total_lessons:
                continue
            if rec.course_id.feedback_required and not rec.feedback_submitted:
                rec.write({'state': 'pending_feedback', 'progress_percentage': 100.0})
                if rec.employee_id.user_id and rec.employee_id.user_id.partner_id:
                    rec.message_post(
                        body=_("Pending Feedback: Submit the Course Reaction / Feedback form for '%s' to complete the course and unlock your certificate.") % rec.course_id.name,
                        partner_ids=[rec.employee_id.user_id.partner_id.id],
                    )
                continue

            rec.write({
                'state': 'completed',
                'completion_date': fields.Date.context_today(rec),
                'progress_percentage': 100.0,
            })
            company = rec.company_id or self.env.company
            if company.lms_auto_generate_certificates:
                self.env['lms.certificate.record'].sudo()._generate_certificate_for_employee(
                    employee_id=rec.employee_id.id,
                    course_id=rec.course_id.id,
                    enrollment_id=rec.id,
                )
            # Award course XP & sync level badges (LMS #1)
            xp_amt = rec.course_id.gamification_points or 0.0
            if xp_amt > 0 and 'kms.lms.gamification.point' in self.env:
                Point = self.env['kms.lms.gamification.point'].sudo()
                already_xp = Point.search_count([
                    ('employee_id', '=', rec.employee_id.id),
                    ('res_model', '=', 'lms.enrollment'),
                    ('res_id', '=', rec.id),
                ])
                if not already_xp:
                    Point.create({
                        'employee_id': rec.employee_id.id,
                        'company_id': company.id,
                        'source_type': 'lms_completion',
                        'points': xp_amt,
                        'description': f"Completed Course: {rec.course_id.name}",
                        'res_model': 'lms.enrollment',
                        'res_id': rec.id,
                    })
                if rec.course_id.gamification_badge_id:
                    self.env['kms.lms.employee.badge'].sudo().create({
                        'company_id': company.id,
                        'employee_id': rec.employee_id.id,
                        'badge_id': rec.course_id.gamification_badge_id.id,
                        'reason': f"Course Completion: {rec.course_id.name}",
                    })
            if 'kms.lms.integration.queue' in self.env:
                self.env['kms.lms.integration.queue'].sudo().enqueue_enrollment_evidence(rec)

    def record_lesson_completion(self, lesson_id):
        """Unlocks next module/chapter sequentially when current chapter finishes and enforces chapter Pre/Post quiz gates."""
        self.ensure_one()
        self._check_learning_path_prerequisite()
        self._check_pre_assessment_gate()
        lesson = self.env['lms.lesson'].browse(lesson_id)
        if not lesson.exists() or lesson.course_id != self.course_id:
            raise UserError(_("Invalid lesson for this course enrollment."))

        self._check_pending_chapter_post_quiz()
        self._check_lesson_prerequisites(lesson)

        chap_pre = self._get_blocking_chapter_pre_quiz(lesson)
        if chap_pre:
            raise UserError(_(
                "Chapter Pre-Quiz Gate: Please take the Chapter Pre-Quiz '%s' before completing chapter '%s'."
            ) % (chap_pre.name, lesson.name))

        if lesson not in self.completed_lesson_ids:
            self.completed_lesson_ids = [(4, lesson.id)]

        ordered_lessons = self.course_id.lesson_ids.sorted(lambda l: (l.sequence, l.id))
        total_lessons = len(ordered_lessons)
        completed_lessons = len(self.completed_lesson_ids)
        new_progress = (completed_lessons / total_lessons * 100.0) if total_lessons > 0 else 100.0
        self.progress_percentage = new_progress
        self.last_video_seconds = 0
        self.max_watched_seconds = 0

        own_post = self.course_id.assessment_ids.filtered(
            lambda a: a.assessment_role == 'post' and a.prerequisite_lesson_id.id == lesson.id and not a._is_passed_for_enrollment(self)
        )[:1]
        if own_post:
            self.current_lesson_id = lesson.id
            return

        next_lessons = ordered_lessons.filtered(
            lambda l: l not in self.completed_lesson_ids and (l.sequence, l.id) > (lesson.sequence, lesson.id)
        ) or ordered_lessons.filtered(lambda l: l not in self.completed_lesson_ids)
        if next_lessons:
            self.current_lesson_id = next_lessons[0].id
        else:
            self._finalize_course_completion()

    def action_open_player_ui(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'bunna_lms_course_player',
            'name': self.course_id.name,
            'context': {'default_enrollment_id': self.id},
            'params': {'enrollment_id': self.id},
        }

    def get_player_workspace_data(self):
        """LMS #3, #5, #8: Return rich hierarchical Modules/Chapters/Quizzes/Feedback state for the modern OWL player."""
        self.ensure_one()
        course = self.course_id
        completed_ids = set(self.completed_lesson_ids.ids)
        blocking_course_pre = self._get_blocking_course_pre_quiz()
        pending_chapter_post = self._get_pending_chapter_post_quiz()

        ordered_lessons = course.lesson_ids.sorted(lambda l: (l.sequence, l.id))
        if not self.current_lesson_id and ordered_lessons:
            first_pending = ordered_lessons.filtered(lambda l: l.id not in completed_ids)[:1] or ordered_lessons[:1]
            self.sudo().write({'current_lesson_id': first_pending.id})

        all_assessments = course.assessment_ids

        def _lesson_payload(lesson):
            chap_pre = all_assessments.filtered(lambda a: a.assessment_role == 'pre' and a.prerequisite_lesson_id.id == lesson.id)[:1]
            chap_post = all_assessments.filtered(lambda a: a.assessment_role == 'post' and a.prerequisite_lesson_id.id == lesson.id)[:1]
            locked = False
            lock_reason = ''
            if blocking_course_pre:
                locked = True
                lock_reason = _("Take Course Start Pre-Quiz '%s' first") % blocking_course_pre.name
            elif pending_chapter_post and pending_chapter_post.prerequisite_lesson_id.id != lesson.id:
                locked = True
                lock_reason = _("Pass Chapter Post-Quiz '%s' first") % pending_chapter_post.name
            else:
                try:
                    self._check_lesson_prerequisites(lesson)
                except UserError as exc:
                    locked = True
                    lock_reason = str(exc)

            return {
                'id': lesson.id,
                'name': lesson.name,
                'module_id': lesson.module_id.id if lesson.module_id else False,
                'lesson_type': lesson.lesson_type,
                'duration_minutes': lesson.duration_minutes,
                'completed': lesson.id in completed_ids,
                'is_current': bool(self.current_lesson_id and self.current_lesson_id.id == lesson.id),
                'locked': locked,
                'lock_reason': lock_reason,
                'can_skip': bool(lesson.can_skip or not (self.company_id or self.env.company).lms_enforce_anti_skip),
                'video_asset_id': lesson.video_asset_id.id if lesson.video_asset_id else False,
                'video_duration': lesson.video_asset_id.duration_seconds if lesson.video_asset_id else (lesson.duration_minutes * 60),
                'document_id': lesson.document_id.id if lesson.document_id else False,
                'document_name': lesson.document_id.name if lesson.document_id else '',
                'document_can_download': bool(lesson.document_id and lesson.document_id._check_document_access(check_download=True)[0]),
                'content_html': lesson._resolve_interactive_html(),
                'pre_quiz': {
                    'id': chap_pre.id,
                    'name': chap_pre.name,
                    'done': chap_pre._is_submitted_for_enrollment(self),
                } if chap_pre else False,
                'post_quiz': {
                    'id': chap_post.id,
                    'name': chap_post.name,
                    'passed': chap_post._is_passed_for_enrollment(self),
                } if chap_post else False,
            }

        modules_payload = []
        for mod in course.module_ids.sorted(lambda m: (m.sequence, m.id)):
            mod_lessons = ordered_lessons.filtered(lambda l: l.module_id.id == mod.id)
            if not mod_lessons:
                continue
            modules_payload.append({
                'id': mod.id,
                'name': mod.name,
                'description': mod.description or '',
                'lessons': [_lesson_payload(l) for l in mod_lessons],
                'completed_count': len([l for l in mod_lessons if l.id in completed_ids]),
                'total_count': len(mod_lessons),
            })

        standalone = ordered_lessons.filtered(lambda l: not l.module_id)
        if standalone:
            modules_payload.append({
                'id': 0,
                'name': _('Course Chapters'),
                'description': '',
                'lessons': [_lesson_payload(l) for l in standalone],
                'completed_count': len([l for l in standalone if l.id in completed_ids]),
                'total_count': len(standalone),
            })

        quizzes_payload = [{
            'id': a.id,
            'name': a.name,
            'role': a.assessment_role,
            'chapter_id': a.prerequisite_lesson_id.id if a.prerequisite_lesson_id else False,
            'chapter_name': a.prerequisite_lesson_id.name if a.prerequisite_lesson_id else _('Entire Course'),
            'passing_score': a.passing_score_percentage,
            'max_attempts': 1 if a.assessment_role == 'pre' else a.max_attempts,
            'time_limit': a.time_limit_minutes,
            'passed': a._is_passed_for_enrollment(self),
            'submitted': a._is_submitted_for_enrollment(self),
        } for a in all_assessments]

        cert = self.env['lms.certificate.record'].sudo().search([('enrollment_id', '=', self.id)], limit=1)
        all_post_passed = all(a._is_passed_for_enrollment(self) for a in all_assessments.filtered(lambda a: a.assessment_role == 'post')) if all_assessments.filtered(lambda a: a.assessment_role == 'post') else True
        all_lessons_done = len(completed_ids) >= len(ordered_lessons) if ordered_lessons else True

        fb_questions = [{
            'id': q.id,
            'question': q.question,
            'question_type': q.question_type,
            'choice_options': [c.strip() for c in (q.choice_options or '').split(',') if c.strip()],
            'required': q.required,
        } for q in course.feedback_question_ids.sorted(lambda x: (x.sequence, x.id))]

        resume_last = self.last_video_seconds or 0
        resume_max = self.max_watched_seconds or 0
        if self.current_lesson_id and self.current_lesson_id.video_asset_id:
            target_uid = (self.employee_id.user_id or self.env.user).id
            saved_prog = self.env['lms.video.watch.progress'].get_user_progress(
                self.current_lesson_id.video_asset_id.id, target_uid
            )
            resume_last = max(resume_last, int(saved_prog.get('last_seconds') or 0))
            resume_max = max(resume_max, int(saved_prog.get('max_watched_seconds') or 0), resume_last)

        return {
            'enrollment_id': self.id,
            'state': self.state,
            'progress_percentage': round(self.progress_percentage or 0.0, 1),
            'pre_score': round(self.pre_assessment_score or 0.0, 1),
            'post_score': round(self.post_assessment_score or 0.0, 1),
            'learning_gain': round(self.learning_gain or 0.0, 1),
            'last_video_seconds': resume_last,
            'max_watched_seconds': resume_max,
            'feedback_submitted': self.feedback_submitted,
            'feedback_required': course.feedback_required,
            'ready_for_feedback': bool(all_post_passed and all_lessons_done and not self.feedback_submitted),
            'certificate_id': cert.id if cert else False,
            'certificate_serial': cert.certificate_number if cert else '',
            'course': {
                'id': course.id,
                'name': course.name,
                'code': course.course_code,
                'level': course.course_level,
                'xp': int(course.gamification_points or 0),
                'avg_rating': round(course.avg_feedback_rating or 0.0, 2),
                'description': course.description or '',
            },
            'modules': modules_payload,
            'current_lesson': _lesson_payload(self.current_lesson_id) if self.current_lesson_id else False,
            'assessments': quizzes_payload,
            'blocking_course_pre_id': blocking_course_pre.id if blocking_course_pre else False,
            'pending_chapter_post_id': pending_chapter_post.id if pending_chapter_post else False,
            'feedback_questions': fb_questions,
        }

    def action_select_player_lesson(self, lesson_id):
        """Move current lesson inside OWL player cleanly, enforcing quiz/chapter gates."""
        self.ensure_one()
        lesson = self.env['lms.lesson'].browse(int(lesson_id))
        if not lesson.exists() or lesson.course_id != self.course_id:
            raise UserError(_("Invalid chapter selected."))
        if self.state == 'enrolled':
            blocking_pre = self._get_blocking_course_pre_quiz()
            if blocking_pre:
                return blocking_pre.action_start_exam(employee_id=self.employee_id.id)
            self.write({'state': 'in_progress'})
        else:
            self._check_pre_assessment_gate()
        self._check_pending_chapter_post_quiz(exclude_lesson=lesson)
        self._check_lesson_prerequisites(lesson)
        chap_pre = self._get_blocking_chapter_pre_quiz(lesson)
        resume_last = 0
        resume_max = 0
        if lesson.video_asset_id:
            target_uid = (self.employee_id.user_id or self.env.user).id
            saved_prog = self.env['lms.video.watch.progress'].get_user_progress(
                lesson.video_asset_id.id, target_uid
            )
            resume_last = int(saved_prog.get('last_seconds') or 0)
            resume_max = max(int(saved_prog.get('max_watched_seconds') or 0), resume_last)
        self.sudo().write({
            'current_lesson_id': lesson.id,
            'last_video_seconds': resume_last,
            'max_watched_seconds': resume_max,
        })
        if chap_pre:
            return chap_pre.action_start_exam(employee_id=self.employee_id.id)
        return {'ok': True}

    def action_submit_player_feedback(self, star_rating, comment, answers=None):
        """Submit custom feedback questions + 1-5 overall star rating directly from OWL Course Player."""
        self.ensure_one()
        fb = self.feedback_ids[:1]
        if not fb:
            fb = self.env['lms.course.feedback'].sudo().create({
                'company_id': (self.company_id or self.env.company).id,
                'course_id': self.course_id.id,
                'enrollment_id': self.id,
                'employee_id': self.employee_id.id,
                'is_anonymous': self.course_id.feedback_anonymous,
            })
        fb.sudo()._ensure_question_lines()
        answers = answers or {}
        if isinstance(answers, list):
            answers = {str(item.get('question_id')): item.get('value') for item in answers if isinstance(item, dict) and item.get('question_id')}
        for line in fb.line_ids:
            val = answers.get(str(line.question_id.id)) or answers.get(line.question_id.id)
            if val in (None, ''):
                continue
            qt = line.question_type
            if qt == 'yes_no':
                line.sudo().write({'answer_yes_no': str(val)})
            elif qt == 'true_false':
                line.sudo().write({'answer_true_false': str(val)})
            elif qt == 'rating_5':
                line.sudo().write({'answer_rating_5': str(val)})
            elif qt == 'rating_10':
                line.sudo().write({'answer_rating_10': str(val)})
            elif qt == 'choice':
                line.sudo().write({'answer_choice': str(val)})
            else:
                line.sudo().write({'answer_text': str(val)})
        fb.sudo().write({
            'overall_star_rating': str(star_rating) if star_rating else False,
            'comments': comment or '',
        })
        fb.sudo().action_submit_feedback()
        return {'ok': True, 'enrollment_state': self.state}


class LmsCourseFeedbackQuestion(models.Model):
    """LMS #5: Course-level customizable Feedback Question Builder."""
    _name = 'lms.course.feedback.question'
    _description = 'LMS Course Custom Feedback Question'
    _order = 'sequence, id'

    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    question = fields.Char(string='Question Text', required=True)
    question_type = fields.Selection([
        ('yes_no', 'Yes / No'),
        ('true_false', 'True / False'),
        ('rating_5', 'Rating (1 - 5)'),
        ('rating_10', 'Rating (1 - 10)'),
        ('choice', 'Multiple Choice'),
        ('open_text', 'Open Text'),
    ], string='Response Type', default='rating_5', required=True)
    choice_options = fields.Char(
        string='Choice Options (comma-separated)',
        help='For Multiple Choice questions, enter options separated by commas (e.g. Excellent, Good, Fair).',
    )
    required = fields.Boolean(string='Required', default=True)


class LmsCourseFeedbackLine(models.Model):
    _name = 'lms.course.feedback.line'
    _description = 'Learner Feedback Answer Line'
    _order = 'id asc'

    feedback_id = fields.Many2one('lms.course.feedback', string='Feedback', required=True, ondelete='cascade')
    question_id = fields.Many2one('lms.course.feedback.question', string='Feedback Question', required=True, ondelete='cascade')
    question_text = fields.Char(related='question_id.question', string='Question', readonly=True)
    question_type = fields.Selection(related='question_id.question_type', string='Type', readonly=True)
    choice_options = fields.Char(related='question_id.choice_options', string='Available Choices', readonly=True)
    required = fields.Boolean(related='question_id.required', readonly=True)

    answer_yes_no = fields.Selection([('yes', 'Yes'), ('no', 'No')], string='Yes / No')
    answer_true_false = fields.Selection([('true', 'True'), ('false', 'False')], string='True / False')
    answer_rating_5 = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], string='Rating (1-5)')
    answer_rating_10 = fields.Selection([(str(i), str(i)) for i in range(1, 11)], string='Rating (1-10)')
    answer_choice = fields.Char(string='Selected Choice')
    answer_text = fields.Text(string='Open Response / Choice')
    answer_display = fields.Char(string='Response Summary', compute='_compute_answer_display')

    @api.depends('question_type', 'answer_yes_no', 'answer_true_false', 'answer_rating_5', 'answer_rating_10', 'answer_choice', 'answer_text')
    def _compute_answer_display(self):
        for rec in self:
            qt = rec.question_type
            if qt == 'yes_no':
                rec.answer_display = rec.answer_yes_no or ''
            elif qt == 'true_false':
                rec.answer_display = rec.answer_true_false or ''
            elif qt == 'rating_5':
                rec.answer_display = f"{rec.answer_rating_5}/5" if rec.answer_rating_5 else ''
            elif qt == 'rating_10':
                rec.answer_display = f"{rec.answer_rating_10}/10" if rec.answer_rating_10 else ''
            elif qt == 'choice':
                rec.answer_display = rec.answer_choice or ''
            else:
                rec.answer_display = rec.answer_text or ''


class LmsCourseFeedback(models.Model):
    """
    FR-LMS-027..FR-LMS-029 & LMS #5:
    Custom Feedback Questions (Yes/No, True/False, 1-5, 1-10, Choice, Open Text) + Always-Included
    Overall 1-5 Star Rating & Comment. Mandatory certificate hold only when course.feedback_required=True.
    """
    _name = 'lms.course.feedback'
    _description = 'LMS Course Reaction & Feedback'
    _order = 'submitted_at desc, id desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade')
    course_version = fields.Integer(string='Course Version', related='course_id.course_version', store=True)
    enrollment_id = fields.Many2one('lms.enrollment', string='Enrollment', ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Learner', required=True)
    respondent_label = fields.Char(string='Respondent', compute='_compute_respondent_label')
    is_anonymous = fields.Boolean(string='Anonymous Feedback', default=False)

    line_ids = fields.One2many('lms.course.feedback.line', 'feedback_id', string='Course Feedback Questions')
    overall_star_rating = fields.Selection([
        ('1', '1 ★ - Poor'),
        ('2', '2 ★★ - Fair'),
        ('3', '3 ★★★ - Good'),
        ('4', '4 ★★★★ - Very Good'),
        ('5', '5 ★★★★★ - Excellent'),
    ], string='Overall Course Star Rating (1-5)')

    # Legacy 6 rating fields preserved for backward compatibility
    rating_relevance = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], string='Content Relevance (1-5)')
    rating_clarity = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], string='Clarity & Structure (1-5)')
    rating_video_quality = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], string='Video & Audio Quality (1-5)')
    rating_ease_of_use = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], string='Ease of Use (1-5)')
    rating_applicability = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], string='Job Applicability (1-5)')
    rating_overall = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], string='Overall Satisfaction (1-5)')
    comments = fields.Text(string='Course Review & Comment')

    average_rating = fields.Float(string='Course Star Rating (Out of 5)', compute='_compute_average_rating', store=True)
    submitted_at = fields.Datetime(string='Submitted At', readonly=True)
    state = fields.Selection([('draft', 'Pending Submission'), ('submitted', 'Submitted')], default='draft', readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._ensure_question_lines()
        return records

    def _ensure_question_lines(self):
        Line = self.env['lms.course.feedback.line'].sudo()
        for rec in self:
            existing_qids = set(rec.line_ids.mapped('question_id').ids)
            for q in rec.course_id.feedback_question_ids.sorted(lambda x: (x.sequence, x.id)):
                if q.id not in existing_qids:
                    Line.create({'feedback_id': rec.id, 'question_id': q.id})

    @api.depends('is_anonymous', 'employee_id')
    def _compute_respondent_label(self):
        for rec in self:
            rec.respondent_label = _('Anonymous Learner') if rec.is_anonymous else (rec.employee_id.name or '')

    @api.depends(
        'overall_star_rating',
        'rating_relevance', 'rating_clarity', 'rating_video_quality',
        'rating_ease_of_use', 'rating_applicability', 'rating_overall',
    )
    def _compute_average_rating(self):
        for rec in self:
            if rec.overall_star_rating:
                rec.average_rating = float(rec.overall_star_rating)
                continue
            vals = [int(v) for v in (
                rec.rating_relevance, rec.rating_clarity, rec.rating_video_quality,
                rec.rating_ease_of_use, rec.rating_applicability, rec.rating_overall,
            ) if v]
            rec.average_rating = round(sum(vals) / len(vals), 2) if vals else 0.0

    def action_submit_feedback(self):
        for rec in self:
            for line in rec.line_ids:
                if line.required and not line.answer_display:
                    raise ValidationError(_("Please answer feedback question: '%s'") % line.question_text)
                if line.question_type == 'choice' and line.answer_choice and line.choice_options:
                    allowed = [c.strip() for c in line.choice_options.split(',') if c.strip()]
                    if allowed and line.answer_choice.strip() not in allowed:
                        raise ValidationError(_("Invalid choice '%s' for '%s'. Allowed options: %s") % (
                            line.answer_choice, line.question_text, ', '.join(allowed)
                        ))
            has_legacy = all((
                rec.rating_relevance, rec.rating_clarity, rec.rating_video_quality,
                rec.rating_ease_of_use, rec.rating_applicability, rec.rating_overall,
            ))
            if not rec.overall_star_rating and not has_legacy:
                raise ValidationError(_("Please provide an Overall Course Star Rating (1-5) before submitting feedback."))
            if not has_legacy and (not rec.comments or not rec.comments.strip()):
                raise ValidationError(_("Please write a brief Course Review & Comment before submitting."))
            rec.write({'state': 'submitted', 'submitted_at': fields.Datetime.now()})
            self.env['kms.lms.audit.log'].log_event(
                action='feedback_submit', subsystem='lms_course', res_model='lms.course.feedback',
                res_id=rec.id, document_name=rec.course_id.name, company_id=rec.company_id.id,
                details=f"Course feedback submitted (rating: {rec.average_rating:.2f}/5).",
            )
            if rec.enrollment_id:
                rec.enrollment_id.sudo()._finalize_course_completion()
            rec.course_id.sudo()._compute_feedback_stats()
            if rec.course_id.avg_feedback_rating and rec.course_id.avg_feedback_rating < (rec.course_id.feedback_low_rating_threshold or 3.0):
                rec.course_id.sudo().write({'low_rating_flagged': True})
                rec.course_id.sudo().message_post(
                    body=_("QUALITY ALERT (FR-LMS-029): Average course feedback rating (%.2f/5) dropped below threshold (%.2f/5). Flagged for KMLID review.") % (
                        rec.course_id.avg_feedback_rating, rec.course_id.feedback_low_rating_threshold or 3.0
                    )
                )
