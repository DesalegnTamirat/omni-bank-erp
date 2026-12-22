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
    target_department_ids = fields.Many2many(
        'hr.department', 'lms_path_dept_rel', 'path_id', 'dept_id', string='Target Departments'
    )
    target_operating_unit_ids = fields.Many2many(
        'operating.unit', 'lms_path_ou_rel', 'path_id', 'ou_id', string='Target Work Units'
    )
    target_role_ids = fields.Many2many('hr.job', string='Target Job Positions')
    target_employee_ids = fields.Many2many(
        'hr.employee', 'lms_path_emp_rel', 'path_id', 'emp_id', string='Target Employees'
    )
    target_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_target_domains')
    target_domain_job_ids = fields.Many2many('hr.job', compute='_compute_target_domains')
    target_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_target_domains')
    enforce_strict_sequence = fields.Boolean(
        string='Enforce Strict Course Sequencing',
        default=True,
        help='When enabled, course N+1 remains locked until course N is 100% completed with passed assessment.'
    )
    course_line_ids = fields.One2many('lms.learning.path.line', 'path_id', string='Ordered Course Sequence')

    @api.depends('target_department_ids', 'target_operating_unit_ids', 'target_role_ids')
    def _compute_target_domains(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            ou_ids, job_ids, emp_ids = helper.resolve_cascading_scope_ids(
                rec.target_department_ids, rec.target_operating_unit_ids, rec.target_role_ids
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
            self.target_role_ids,
            self.target_employee_ids,
        )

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
    short_description = fields.Text(
        string='Short Description',
        help='Concise summary shown on the Learning Hub course card.',
    )
    thumbnail_image = fields.Binary(
        string='Course Thumbnail / Background Image',
        attachment=False,
        help='Card background / thumbnail image displayed on the Learning Hub dashboard.',
    )
    description = fields.Html(string='Course Overview & Learning Objectives', default='')
    minor_correction_active = fields.Boolean(
        string='Minor Correction Mode',
        default=False,
        copy=False,
        help='Explicitly enabled via Minor Correction on a published course to allow in-place fixes.',
    )

    category_id = fields.Many2one('lms.course.category', string='Course Category', required=True, tracking=True)
    reviewer_id = fields.Many2one(
        'res.users',
        string='Course Reviewer / Approver',
        domain="[('employee_ids', '!=', False), ('employee_ids.active', '=', True), ('share', '=', False)]",
        tracking=True,
    )
    is_creator = fields.Boolean(compute='_compute_role_flags')
    is_reviewer = fields.Boolean(compute='_compute_role_flags')
    can_review_course = fields.Boolean(compute='_compute_role_flags')

    @api.depends('create_uid', 'reviewer_id', 'state')
    @api.depends_context('uid')
    def _compute_role_flags(self):
        is_mgr = self.env.is_admin() or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
        for rec in self:
            creator = rec.create_uid or self.env.user
            rec.is_creator = (self.env.user == creator)
            rec.is_reviewer = bool(rec.reviewer_id and self.env.user == rec.reviewer_id)
            rec.can_review_course = bool(
                rec.state == 'review'
                and not rec.is_creator
                and (rec.is_reviewer or (not rec.reviewer_id and is_mgr) or is_mgr)
            )

    @api.constrains('reviewer_id')
    def _check_reviewer_not_creator(self):
        for rec in self:
            creator = rec.create_uid or self.env.user
            if rec.reviewer_id and creator and rec.reviewer_id == creator:
                raise ValidationError(_(
                    "Segregation of Duties: The course creator (%s) cannot be assigned as the reviewer."
                ) % creator.name)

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
    recertification_enabled = fields.Boolean(
        string='Recertification After Expiry',
        default=True,
        help='Course Recertification always re-enrolls learners into this course itself after course/certificate expiry.'
    )
    refresher_mode = fields.Selection([
        ('self', 'The Course Itself'),
        ('other', 'Another Assigned Course'),
    ], string='Course Refresher Option', default='self', required=True,
       help='Choose whether Course Refresher launches this course itself or another assigned refresher course.')
    refresher_course_id = fields.Many2one(
        'lms.course',
        string='Assigned Refresher Course',
        help='Target course when Course Refresher Option is set to Another Assigned Course (or self).'
    )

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
    delivery_type = fields.Selection([
        ('internal', 'Internal'),
        ('external', 'External'),
    ], string='Delivery Type', default='internal', required=True, tracking=True)
    provider_name = fields.Char(
        string='Provider Name (if External)',
        tracking=True,
        help='External training provider or institution name (for Training Report & Record).',
    )
    trainer_cost = fields.Float(
        string='Trainer Cost (ETB)',
        default=0.0,
        help='Default trainer cost per learner in ETB used for Training Record reporting.',
    )
    other_cost = fields.Float(
        string='Other Cost / Material (ETB)',
        default=0.0,
        help='Default material or other training cost per learner in ETB used for Training Record reporting.',
    )

    # FR-LMS-005 & LMS #1: Course XP, Badges & Recognition
    use_custom_gamification = fields.Boolean(string='Custom Course Gamification Settings', default=True)
    gamification_points = fields.Float(string='Completion XP', default=50.0, help='XP earned by employee upon completing this course.')
    retake_xp_penalty = fields.Float(
        string='Retake XP Penalty',
        default=0.0,
        help='Maximum XP deducted when passing on the final allowed attempt (0 = no penalty). '
             'Intermediate attempts are penalized proportionally: penalty * (attempt - 1) / (max_attempts - 1).',
    )
    gamification_badge_id = fields.Many2one('kms.lms.badge', string='Course Completion Badge')
    leaderboard_eligible = fields.Boolean(string='Eligible for Monthly Leaderboard', default=True)
    monthly_score_weight = fields.Float(string='Monthly Recognition Weight (%)', default=100.0)

    # FR-LMS-006 & Section 9: Competency Mapping
    competency_line_ids = fields.One2many('lms.course.competency.line', 'course_id', string='Target Competencies')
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
        ('branch', 'Specific Work Units'),
        ('individual', 'Specific Employees'),
    ], string='Target Audience Scope', default='all', required=True)

    target_department_ids = fields.Many2many('hr.department', string='Target Departments')
    target_operating_unit_ids = fields.Many2many('operating.unit', string='Target Work Units')
    target_job_ids = fields.Many2many('hr.job', string='Target Job Positions')
    target_employee_ids = fields.Many2many('hr.employee', 'lms_course_target_emp_rel', 'course_id', 'employee_id', string='Target Employees')
    target_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_target_domains', store=False)
    target_domain_job_ids = fields.Many2many('hr.job', compute='_compute_target_domains', store=False)
    target_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_target_domains', store=False)

    target_group_label = fields.Char(
        string='Target Group (Report Label)',
        help='Human-readable target group label for Training Record Excel reporting (e.g., Frontline / Customer Service). If blank, derived from Target Audience settings.',
    )
    deadline_days = fields.Integer(string='Completion Timeframe (Days)', default=30, help='Days allowed to complete upon enrollment')

    module_ids = fields.One2many('lms.course.module', 'course_id', string='Course Modules')
    lesson_ids = fields.One2many('lms.lesson', 'course_id', string='Course Chapters / Lessons')
    total_duration_hours = fields.Float(string='Total Duration (Hours)', compute='_compute_total_duration', store=True)

    question_ids = fields.One2many('lms.question.pool', 'course_id', string='Course Quiz Questions', domain=[('section_quiz_id', '=', False)])
    assessment_ids = fields.One2many('lms.assessment', 'course_id', string='Linked Assessments', domain=[('is_section_quiz', '=', False)])
    section_quiz_ids = fields.One2many('lms.assessment', 'course_id', string='Section Quizzes', domain=[('is_section_quiz', '=', True)])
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

    def _get_role_learning_path_course_ids(self, emp):
        """Return published course IDs included in Learning Paths matching emp's cascading target group."""
        if not emp:
            return set()
        paths = self.env['lms.learning.path'].sudo().search([]).filtered(
            lambda p: p.is_employee_in_target_group(emp)
        )
        return set(paths.mapped('course_line_ids.course_id').ids)

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if not bypass_access and not self.env.su and not self.env.context.get('bypass_lms_scope') and not self._is_catalog_privileged():
            emp = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
            all_recs = self.with_context(bypass_lms_scope=True).sudo().search(Domain(domain))
            enrolled_cids = set(self.env['lms.enrollment'].sudo().search([('employee_id', '=', emp.id)]).mapped('course_id.id')) if emp else set()
            path_cids = self._get_role_learning_path_course_ids(emp)
            visible_ids = [
                r.id for r in all_recs
                if r.id in enrolled_cids
                or (r.state == 'review' and r.reviewer_id.id == self.env.user.id)
                or (r.state == 'published' and not r.is_superseded and (r.id in path_cids or r.is_employee_in_target_group(emp)))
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

    @api.constrains('reviewer_id')
    def _check_reviewer_is_employee(self):
        for rec in self:
            if rec.reviewer_id:
                has_emp = self.env['hr.employee'].sudo().search_count([
                    ('user_id', '=', rec.reviewer_id.id),
                    ('active', '=', True),
                ])
                if not has_emp:
                    raise ValidationError(_(
                        "Validation Error: Course Reviewer '%s' must belong to an active employee in the Employee Master."
                    ) % rec.reviewer_id.name)

    @api.constrains('retake_xp_penalty', 'gamification_points')
    def _check_retake_xp_penalty(self):
        for rec in self:
            if (rec.retake_xp_penalty or 0.0) < 0.0:
                raise ValidationError(_("Retake XP Penalty cannot be negative."))
            if (rec.retake_xp_penalty or 0.0) > (rec.gamification_points or 0.0):
                raise ValidationError(_(
                    "Retake XP Penalty (%.2f) cannot exceed the course Completion XP (%.2f)."
                ) % (rec.retake_xp_penalty or 0.0, rec.gamification_points or 0.0))

    @api.constrains('feedback_low_rating_threshold')
    def _check_feedback_threshold(self):
        for rec in self:
            if rec.feedback_low_rating_threshold < 1.0 or rec.feedback_low_rating_threshold > 5.0:
                raise ValidationError(_("Validation Error: Low-Rating Quality Flag Threshold must be between 1.0 and 5.0."))

    @api.onchange('refresher_mode')
    def _onchange_refresher_mode(self):
        for rec in self:
            if rec.refresher_mode == 'self':
                rec.refresher_course_id = False

    def _get_refresher_target_course(self):
        """Return target course for Course Refresher: either the course itself or another assigned course."""
        self.ensure_one()
        if self.refresher_mode == 'other':
            return self.refresher_course_id
        # Backward compatibility for pre-existing courses with another course assigned
        if self.refresher_course_id and self.refresher_course_id.id != self.id:
            return self.refresher_course_id
        return self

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
        records = super().create(vals_list)
        for rec, vals in zip(records, vals_list):
            if 'recertification_enabled' not in vals:
                has_exp = rec._has_expiry_policy()
                if rec.recertification_enabled != has_exp:
                    rec.with_context(lms_course_workflow=True).write({'recertification_enabled': has_exp})
        return records

    def _has_expiry_policy(self):
        self.ensure_one()
        company = (self.company_id or self.env.company).sudo()
        if self.certificate_validity_months >= 0:
            return self.certificate_validity_months > 0
        if self.certificate_template_id and self.certificate_template_id.validity_months >= 0:
            return self.certificate_template_id.validity_months > 0
        default_months = company.lms_certificate_validity_months if company.lms_certificate_validity_months is not None else 24
        return default_months > 0

    @api.onchange('certificate_validity_months', 'certificate_template_id', 'company_id')
    def _onchange_expiry_recertification(self):
        for rec in self:
            rec.recertification_enabled = rec._has_expiry_policy()

    def write(self, vals):
        if vals.get('refresher_mode') == 'self' and 'refresher_course_id' not in vals:
            vals = dict(vals, refresher_course_id=False)
        if not self.env.su and not self.env.context.get('lms_course_workflow'):
            always_editable_scope = {
                'target_audience', 'target_department_ids', 'target_operating_unit_ids',
                'target_job_ids', 'target_employee_ids', 'target_group_label',
                'delivery_type', 'provider_name', 'trainer_cost', 'other_cost',
                'competency_line_ids',
            }
            edited_keys = set(vals.keys()) - {'message_follower_ids', 'activity_ids'} - always_editable_scope
            if edited_keys:
                for rec in self:
                    if rec.state == 'archived':
                        raise ValidationError(_(
                            "Locked Course: '%s' is Archived and strictly read-only. "
                            "Create a new course or duplicate to make changes."
                        ) % rec.name)
                    if rec.state in ('review', 'approved'):
                        raise ValidationError(_(
                            "Locked Course: '%s' is currently in %s and cannot be edited directly. "
                            "Return it to Draft first to modify course structure or settings."
                        ) % (rec.name, rec.state))
                    if rec.state == 'published' and not rec.minor_correction_active:
                        raise ValidationError(_(
                            "Published Course Locked: '%s' is Published. Click 'Minor Correction (Preserve Progress)' "
                            "for minor in-place edits, or 'Substantive Change (New Version)' to create a new Draft version."
                        ) % rec.name)
        res = super().write(vals)
        if {'certificate_validity_months', 'certificate_template_id', 'company_id'} & vals.keys() and 'recertification_enabled' not in vals:
            for rec in self:
                has_exp = rec._has_expiry_policy()
                if rec.recertification_enabled != has_exp:
                    super(LmsCourse, rec).write({'recertification_enabled': has_exp})
        return res

    def unlink(self):
        if not self.env.su:
            for rec in self:
                if rec.state != 'draft':
                    raise UserError(_(
                        "Cannot delete course '%s' because its status is '%s'. Archive it instead.") % (rec.name, rec.state))
        return super().unlink()

    def action_submit_for_review(self):
        for rec in self:
            if not rec.lesson_ids:
                raise ValidationError(_("Validation Error: Add at least one lesson before submitting for review."))
            if any(not l.module_id for l in rec.lesson_ids):
                raise ValidationError(_("Validation Error: Every lesson must be assigned to a specific Chapter / Module before submitting for review."))
            if rec.pre_assessment_required and not rec.assessment_ids.filtered(lambda a: a.assessment_role == 'pre'):
                raise ValidationError(_("Validation Error: 'Pre-Assessment Required' is checked, so you must configure a Pre-Assessment on the Assessment Gate tab."))
            for sq in rec.section_quiz_ids:
                if not sq.quiz_question_ids:
                    raise ValidationError(_("Validation Error: Section Quiz '%s' must have at least one question.") % sq.name)
            rec.with_context(lms_course_workflow=True).write({'state': 'review', 'minor_correction_active': False})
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
            if rec.create_uid == self.env.user and not self.env.is_superuser():
                raise UserError(_("Segregation of Duties: You cannot approve a course you created."))
            if rec.reviewer_id and self.env.user != rec.reviewer_id and not self.env.is_admin() and not self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager'):
                raise UserError(_("Only the designated reviewer (%s) or LMS Administrator can approve this course.") % rec.reviewer_id.name)
            rec.sudo().with_context(lms_course_workflow=True).write({'state': 'approved'})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.create_uid, rec.reviewer_id],
                subject=_("Course Approved: %s") % rec.name,
                message_text=_("Course '%s' (%s) was approved and is ready to publish by %s.") % (
                    rec.name, rec.course_code, self.env.user.name
                ),
                toast_type='success',
            )
            rec.sudo().activity_feedback(['mail.mail_activity_data_todo'])
        if not (
            self.env.is_admin()
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_auditor')
        ):
            return self.env['ir.actions.act_window']._for_xml_id('bunna_kms_lms.action_lms_course_my_reviews')

    def action_return_to_draft(self):
        for rec in self:
            if rec.create_uid == self.env.user and not self.env.is_superuser():
                raise UserError(_("Segregation of Duties: You cannot return a course you created."))
            if rec.reviewer_id and self.env.user != rec.reviewer_id and not self.env.is_admin() and not self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager'):
                raise UserError(_("Only the designated reviewer (%s) or LMS Administrator can return this course.") % rec.reviewer_id.name)
            rec.sudo().with_context(lms_course_workflow=True).write({'state': 'draft', 'minor_correction_active': False})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.create_uid, rec.reviewer_id],
                subject=_("Course Returned to Draft: %s") % rec.name,
                message_text=_("Course '%s' (%s) was returned to Draft for revision by %s.") % (
                    rec.name, rec.course_code, self.env.user.name
                ),
                toast_type='warning',
            )
            rec.sudo().activity_feedback(['mail.mail_activity_data_todo'])
        if not (
            self.env.is_admin()
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_auditor')
        ):
            return self.env['ir.actions.act_window']._for_xml_id('bunna_kms_lms.action_lms_course_my_reviews')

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
            if rec.state == 'draft' and rec.reviewer_id:
                raise UserError(_(
                    "This course has an assigned reviewer (%s). Submit it for review and approval before publishing."
                ) % rec.reviewer_id.name)
            if not (self.env.su
                    or self.env.user == rec.create_uid
                    or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
                    or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')):
                raise UserError(_("Only the course creator or KMLID / LMS Manager can publish this course."))
            if not rec.lesson_ids:
                raise ValidationError(_("Validation Error: Cannot publish a course without any lessons or chapters."))
            if any(not l.module_id for l in rec.lesson_ids):
                raise ValidationError(_("Validation Error: Every lesson must be assigned to a specific Chapter / Module before publishing."))
            rec._validate_no_circular_prerequisites()
            rec.with_context(lms_course_workflow=True).write({'state': 'published', 'minor_correction_active': False})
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
            rec.with_context(lms_course_workflow=True).write({'state': 'archived', 'minor_correction_active': False})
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
            if rec.state != 'published':
                raise UserError(_("Minor Correction is only available on Published courses."))
            rec.with_context(lms_course_workflow=True).write({'minor_correction_active': True})
            rec.message_post(body=_("Minor Correction mode enabled for %s v%s by %s. Learner progress preserved.") % (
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
        self.with_context(lms_course_workflow=True).write({
            'state': 'archived',
            'is_superseded': True,
            'superseded_by_id': new_course.id,
            'minor_correction_active': False,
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
        existing = self.env['lms.enrollment'].search(
            [('course_id', '=', self.id), ('employee_id', '=', emp.id)],
            order='enrollment_date desc, id desc',
            limit=1,
        )
        if existing and existing.state != 'completed':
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

    def _create_or_get_followup_enrollment(self, employee, purpose='recertification', source_certificate=False, enroll_source='catalog'):
        """Create or reuse an active enrollment on this course for recertification or refresher."""
        self.ensure_one()
        if self.state != 'published' or self.is_superseded:
            raise UserError(_("Course '%s' must be published and active.") % self.name)
        Enrollment = self.env['lms.enrollment'].sudo()
        today = fields.Date.context_today(self)
        active_enr = Enrollment.search([
            ('course_id', '=', self.id),
            ('employee_id', '=', employee.id),
            ('state', 'in', ('enrolled', 'in_progress', 'pending_feedback', 'overdue')),
        ], order='id desc', limit=1)
        if active_enr:
            if active_enr.deadline_date and active_enr.deadline_date < today:
                active_enr._reset_expired_enrollment()
                active_enr = False
            elif purpose and active_enr.enrollment_purpose != purpose:
                vals = {'enrollment_purpose': purpose}
                if source_certificate:
                    vals['source_certificate_id'] = source_certificate.id
                active_enr.write(vals)
        if not active_enr:
            due_date = today + datetime.timedelta(days=self.deadline_days or 30)
            active_enr = Enrollment.create({
                'course_id': self.id,
                'employee_id': employee.id,
                'enrollment_date': today,
                'deadline_date': due_date,
                'state': 'enrolled',
                'enroll_source': enroll_source,
                'enrollment_purpose': purpose,
                'source_certificate_id': source_certificate.id if source_certificate else False,
            })
            label = _('Course Recertification') if purpose == 'recertification' else _('Course Refresher')
            self.sudo().message_post(
                body=_("%s enrollment started for %s on '%s' (Due Date: %s).") % (
                    label, employee.name, self.name, due_date
                )
            )
        return active_enr

    def _is_expired_for_employee(self, employee):
        """Return (expired_cert, is_expired) checking issued certificates or expired enrollment."""
        self.ensure_one()
        today = fields.Date.context_today(self)
        certs = self.env['lms.certificate.record'].sudo().search([
            ('course_id', '=', self.id),
            ('employee_id', '=', employee.id),
            ('status', '!=', 'revoked'),
        ], order='issue_date desc, id desc')
        latest_cert = certs[:1]
        if latest_cert and (latest_cert.status == 'expired' or (latest_cert.expiry_date and latest_cert.expiry_date < today)):
            return latest_cert, True
        expired_enr = self.env['lms.enrollment'].sudo().search([
            ('course_id', '=', self.id),
            ('employee_id', '=', employee.id),
            ('deadline_date', '<', today),
            ('state', '!=', 'completed'),
        ], order='id desc', limit=1)
        if expired_enr:
            return latest_cert, True
        return latest_cert, False

    def action_course_recertification(self):
        """Start Course Recertification on THIS course itself after course/certificate expiry."""
        self.ensure_one()
        if not self.recertification_enabled:
            raise UserError(_("Recertification is not enabled on '%s'.") % self.name)
        emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if emp:
            latest_cert, is_expired = self._is_expired_for_employee(emp)
            if is_expired:
                enr = self._create_or_get_followup_enrollment(
                    emp,
                    purpose='recertification',
                    source_certificate=latest_cert,
                    enroll_source='catalog',
                )
                return enr.action_open_player_ui()

        # If privileged manager triggers on the course itself, enroll any staff with expired certificates on this course
        if self._is_catalog_privileged():
            today = fields.Date.context_today(self)
            expired_certs = self.env['lms.certificate.record'].sudo().search([
                ('course_id', '=', self.id),
                ('status', '!=', 'revoked'),
                '|', ('status', '=', 'expired'), ('expiry_date', '<', today),
            ])
            enrolled_count = 0
            seen_emps = set()
            for cert in expired_certs:
                if cert.employee_id.id in seen_emps:
                    continue
                seen_emps.add(cert.employee_id.id)
                if cert.status != 'expired':
                    cert.with_context(lms_cert_workflow=True).write({'status': 'expired'})
                self._create_or_get_followup_enrollment(
                    cert.employee_id,
                    purpose='recertification',
                    source_certificate=cert,
                    enroll_source='manager',
                )
                enrolled_count += 1
            if enrolled_count:
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Course Recertification Enrolled'),
                        'message': _("%s employee(s) with expired certification were enrolled for recertification in '%s'.") % (
                            enrolled_count, self.name
                        ),
                        'type': 'success',
                        'sticky': False,
                    },
                }

        raise UserError(_(
            "Course Recertification is only available after the course or certificate has expired. "
            "Use 'Course Refresher' if you want to refresh before expiry."
        ))

    def action_course_refresher(self):
        """Start Course Refresher: can be the course itself OR another assigned refresher course."""
        self.ensure_one()
        emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if not emp:
            raise UserError(_("No active employee profile found for your user account."))
        target = self._get_refresher_target_course()
        if not target:
            raise UserError(_(
                "Please select an Assigned Refresher Course for '%s', or switch Course Refresher Option to 'The Course Itself'."
            ) % self.name)
        if target.state != 'published' or target.is_superseded:
            raise UserError(_("Assigned Refresher Course '%s' is not currently published and active.") % target.name)
        latest_cert = self.env['lms.certificate.record'].sudo().search([
            ('course_id', '=', self.id),
            ('employee_id', '=', emp.id),
            ('status', '!=', 'revoked'),
        ], order='issue_date desc, id desc', limit=1)
        enr = target._create_or_get_followup_enrollment(
            emp,
            purpose='refresher',
            source_certificate=latest_cert,
            enroll_source='catalog',
        )
        return enr.action_open_player_ui()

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
        today = fields.Date.context_today(self)
        if emp:
            expired_enrs = Enrollment.search([
                ('employee_id', '=', emp.id),
                ('deadline_date', '<', today),
                ('state', 'in', ('enrolled', 'in_progress', 'overdue', 'pending_feedback')),
            ])
            if expired_enrs:
                expired_enrs._reset_expired_enrollment()
            expired_certs = self.env['lms.certificate.record'].sudo().search([
                ('employee_id', '=', emp.id),
                ('status', 'in', ('valid', 'expiring_soon')),
                ('expiry_date', '!=', False),
                ('expiry_date', '<', today),
            ])
            for cert in expired_certs:
                cert.with_context(lms_cert_workflow=True).write({'status': 'expired'})
                cert._maybe_trigger_recertification(cert, cert.company_id or self.env.company, today)
        my_enrs = {}
        if emp:
            for e in Enrollment.search([('employee_id', '=', emp.id)], order='enrollment_date desc, id desc'):
                cid = e.course_id.id
                prev = my_enrs.get(cid)
                if not prev:
                    my_enrs[cid] = e
                elif prev.state == 'completed' and e.state in ('enrolled', 'in_progress', 'pending_feedback', 'overdue'):
                    my_enrs[cid] = e
        my_certs = {}
        if emp:
            for cert in self.env['lms.certificate.record'].sudo().search([
                ('employee_id', '=', emp.id),
                ('status', '!=', 'revoked'),
            ], order='issue_date desc, id desc'):
                if cert.course_id.id not in my_certs:
                    my_certs[cert.course_id.id] = cert
        lvl_labels = dict(self._fields['course_level'].selection)
        is_priv = self._is_catalog_privileged()
        role_path_cids = self._get_role_learning_path_course_ids(emp)

        course_cards = []
        for c in courses:
            enr = my_enrs.get(c.id)
            if not is_priv and not enr and c.id not in role_path_cids and not c.is_employee_in_target_group(emp):
                continue
            cert = my_certs.get(c.id)
            is_cert_expired = bool(cert and (cert.status == 'expired' or (cert.expiry_date and cert.expiry_date < today)))
            has_active_enr = bool(enr and enr.state in ('enrolled', 'in_progress', 'pending_feedback', 'overdue'))
            has_completed = bool((enr and enr.state == 'completed') or cert)
            refresher_target = c._get_refresher_target_course()
            can_recertify = bool(c.recertification_enabled and is_cert_expired and not (has_active_enr and enr.enrollment_purpose == 'recertification'))
            can_refresh = bool(
                has_completed
                and refresher_target
                and refresher_target.state == 'published'
                and not refresher_target.is_superseded
                and not (has_active_enr and enr.enrollment_purpose == 'refresher')
            )
            course_cards.append({
                'id': c.id,
                'name': c.name,
                'code': c.course_code,
                'short_description': (c.short_description or '').strip(),
                'thumbnail_url': f'/web/image/lms.course/{c.id}/thumbnail_image' if c.thumbnail_image else '',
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
                'enrollment_state': ('in_progress' if enr.state == 'enrolled' and enr.pre_assessment_passed else enr.state) if enr else 'not_enrolled',
                'enrollment_purpose': enr.enrollment_purpose if enr else 'standard',
                'has_pending_disqualification': bool(enr and enr.sudo().attempt_ids.filtered(
                    lambda a: a.state == 'disqualified' and a.hr_decision == 'pending' and not a.reset_archived
                )),
                'progress_percentage': round(enr.progress_percentage, 1) if enr else 0.0,
                'is_mandatory_assignment': bool(enr and (enr.is_mandatory_assignment or enr.enroll_source == 'eds')),
                'enroll_source': enr.enroll_source if enr else 'catalog',
                'pre_score': round(enr.pre_assessment_score, 1) if enr else 0.0,
                'post_score': round(enr.post_assessment_score, 1) if enr else 0.0,
                'learning_gain': round(enr.learning_gain, 1) if enr else 0.0,
                'certificate_id': cert.id if cert else False,
                'certificate_status': cert.status if cert else False,
                'can_recertify': can_recertify,
                'can_refresh': can_refresh,
                'refresher_mode': 'other' if (refresher_target and refresher_target.id != c.id) else 'self',
                'refresher_course_name': refresher_target.name if refresher_target else c.name,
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

        learning_paths = []
        all_paths = self.env['lms.learning.path'].sudo().search([], order='name')
        for path in all_paths:
            lines = path.course_line_ids.sorted(lambda l: (l.sequence, l.id))
            if not lines:
                continue
            has_path_target = bool(
                path.target_department_ids or path.target_operating_unit_ids
                or path.target_role_ids or path.target_employee_ids
            )
            role_match = path.is_employee_in_target_group(emp)
            has_enrolled = any(l.course_id.id in my_enrs for l in lines)
            if not is_priv and not role_match and not has_enrolled:
                continue
            steps = []
            prev_completed = True
            completed_steps = 0
            any_visible_step = False
            for line in lines:
                c = line.course_id
                enr = my_enrs.get(c.id)
                if not enr and (c.state != 'published' or c.is_superseded):
                    continue
                step_accessible = is_priv or bool(enr) or bool(has_path_target and role_match) or c.is_employee_in_target_group(emp)
                if step_accessible:
                    any_visible_step = True
                is_completed = bool(enr and enr.state == 'completed')
                if is_completed:
                    completed_steps += 1
                locked = bool(path.enforce_strict_sequence and not prev_completed)
                lock_reason = ''
                if locked and steps:
                    lock_reason = _("Complete '%s' first") % steps[-1]['name']
                steps.append({
                    'step_number': len(steps) + 1,
                    'course_id': c.id,
                    'name': c.name,
                    'code': c.course_code,
                    'category': c.category_id.name if c.category_id else '',
                    'level': c.course_level or 'beginner',
                    'level_label': lvl_labels.get(c.course_level, 'Beginner'),
                    'duration_hours': round(c.total_duration_hours or 0.0, 2),
                    'xp': int(c.gamification_points or 0),
                    'enrollment_id': enr.id if enr else False,
                    'enrollment_state': ('in_progress' if enr.state == 'enrolled' and enr.pre_assessment_passed else enr.state) if enr else 'not_enrolled',
                    'progress_percentage': round(enr.progress_percentage, 1) if enr else 0.0,
                    'completed': is_completed,
                    'locked': locked,
                    'lock_reason': lock_reason,
                })
                prev_completed = prev_completed and is_completed
            if not steps or (not is_priv and not any_visible_step):
                continue
            total_steps = len(steps)
            learning_paths.append({
                'id': path.id,
                'name': path.name,
                'code': path.code or '',
                'description': path.description or '',
                'enforce_strict_sequence': bool(path.enforce_strict_sequence),
                'target_roles': [j.name for j in path.target_role_ids],
                'completed_steps': completed_steps,
                'total_steps': total_steps,
                'progress_percentage': round((completed_steps / total_steps) * 100.0, 1) if total_steps else 0.0,
                'steps': steps,
            })

        return {
            'courses': course_cards,
            'learning_paths': learning_paths,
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
        all_enrs = self.env['lms.enrollment'].sudo().search(
            [('course_id', '=', self.id), ('employee_id', '=', emp.id)],
            order='enrollment_date desc, id desc',
        )
        enr = all_enrs.filtered(lambda e: e.state != 'completed')[:1] or all_enrs[:1]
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


class LmsCourseCompetencyLine(models.Model):
    """Target Competencies and expected proficiency level upon completing the course."""
    _name = 'lms.course.competency.line'
    _description = 'LMS Course Target Competency'
    _order = 'id'

    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade')
    competency_id = fields.Many2one('competency.competency', string='Competency', required=True, ondelete='restrict')
    target_level = fields.Selection([
        ('1', 'Level 1 - Basic'),
        ('2', 'Level 2 - Intermediate'),
        ('3', 'Level 3 - Advanced'),
        ('4', 'Level 4 - Expert'),
    ], string='Target Level to Reach', default='3', required=True)

    @api.constrains('course_id', 'competency_id')
    def _check_unique_competency(self):
        for rec in self:
            if rec.course_id and rec.competency_id:
                dup = rec.course_id.competency_line_ids.filtered(
                    lambda l: l.id != rec.id and l.competency_id.id == rec.competency_id.id
                )
                if dup:
                    raise ValidationError(_(
                        "Duplicate Competency Blocked: '%s' is already added to course '%s'."
                    ) % (rec.competency_id.name, rec.course_id.name))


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

    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade', index=True)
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

    def _check_course_editable(self):
        if self.env.su or self.env.context.get('lms_course_workflow'):
            return
        for rec in self:
            c = rec.course_id
            if not c:
                continue
            if c.state in ('review', 'approved', 'archived') or (c.state == 'published' and not c.minor_correction_active):
                raise ValidationError(_(
                    "Locked Lesson: Course '%s' is '%s' and its lessons cannot be modified or deleted directly.")
                    % (c.name, c.state))

    def write(self, vals):
        self._check_course_editable()
        return super().write(vals)

    def unlink(self):
        self._check_course_editable()
        return super().unlink()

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

    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade', index=True)
    course_state = fields.Selection(related='course_id.state', string='Course Status', readonly=True)
    course_minor_correction = fields.Boolean(related='course_id.minor_correction_active', readonly=True)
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

    def _check_course_editable(self):
        if self.env.su or self.env.context.get('lms_course_workflow'):
            return
        for rec in self:
            c = rec.course_id
            if not c:
                continue
            if c.state in ('review', 'approved', 'archived') or (c.state == 'published' and not c.minor_correction_active):
                raise ValidationError(_(
                    "Locked Lesson: Course '%s' is '%s' and its lessons cannot be modified or deleted directly.")
                    % (c.name, c.state))

    def write(self, vals):
        self._check_course_editable()
        return super().write(vals)

    def unlink(self):
        self._check_course_editable()
        return super().unlink()

    lesson_type = fields.Selection([
        ('video', 'Internal Hosted Video (Protected)'),
        ('document', 'Reading / SOP Document Review'),
    ], string='Module Type', default='video', required=True)

    def init(self):
        self.env.cr.execute("UPDATE lms_lesson SET lesson_type = 'document' WHERE lesson_type = 'interactive'")

    duration_minutes = fields.Integer(string='Expected Duration (Minutes)', default=15, required=True)

    # Internal Video Asset link
    video_asset_id = fields.Many2one('lms.video.asset', string='Internal Video Asset')

    # Reading Document link
    document_id = fields.Many2one(
        'kms.document',
        string='Linked Governed SOP / Manual',
        domain="[('state', '=', 'approved')]",
    )
    content_html = fields.Html(string='Lesson Instructions')

    @api.constrains('document_id')
    def _check_document_approved(self):
        for rec in self:
            if rec.document_id and rec.document_id.state != 'approved':
                raise ValidationError(_(
                    "Invalid Document Selection: '%s' is currently '%s'. Only Approved & Published documents can be linked to a course section."
                ) % (rec.document_id.name, dict(rec.document_id._fields['state'].selection).get(rec.document_id.state, rec.document_id.state)))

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
            if not rec.module_id:
                raise ValidationError(_(
                    "Validation Error: Lesson '%s' must always be assigned to a specific Chapter / Module."
                ) % (rec.name or _('New')))
            if rec.course_id and rec.module_id.course_id != rec.course_id:
                raise ValidationError(_(
                    "Validation Error: Chapter / Module '%s' does not belong to Course '%s'."
                ) % (rec.module_id.name, rec.course_id.name))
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
    _order = 'enrollment_date desc, id desc'

    company_id = fields.Many2one('res.company', related='course_id.company_id', store=True, index=True)
    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade', index=True)
    course_level = fields.Selection(related='course_id.course_level', string='Course Level', store=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, ondelete='cascade', index=True)
    gender = fields.Selection(related='employee_id.gender', string='Gender', store=True, index=True)
    department_id = fields.Many2one('hr.department', string='Department', related='employee_id.department_id', store=True, index=True)
    operating_unit_id = fields.Many2one('operating.unit', string='Work Unit', related='employee_id.default_operating_unit_id', store=True, index=True)
    job_id = fields.Many2one('hr.job', string='Job Position', related='employee_id.job_id', store=True, index=True)
    enroll_source = fields.Selection([
        ('catalog', 'Course Dashboard / Self-Enrolled'),
        ('eds', 'Employee Development System (EDS)'),
        ('manager', 'HR / Direct Assignment'),
    ], string='Enrollment Source', default='catalog', tracking=True)
    enrollment_purpose = fields.Selection([
        ('standard', 'Standard Enrollment'),
        ('recertification', 'Course Recertification'),
        ('refresher', 'Course Refresher'),
    ], string='Enrollment Type', default='standard', tracking=True, index=True)
    source_certificate_id = fields.Many2one('lms.certificate.record', string='Source Certificate', ondelete='set null')
    can_recertify = fields.Boolean(compute='_compute_recert_refresher_flags')
    can_refresh = fields.Boolean(compute='_compute_recert_refresher_flags')
    is_mandatory_assignment = fields.Boolean(string='Mandatory Assignment (EDS/Policy)', default=False)

    enrollment_date = fields.Date(string='Enrolled On', default=fields.Date.context_today)
    ongoing_date = fields.Date(string='Ongoing On')
    deadline_date = fields.Date(string='Completion Due Date', required=True)
    completion_date = fields.Date(string='Actual Completed Date')
    withdrawn_date = fields.Date(
        string='Withdrawn On',
        help='Date employee left without finishing for more than one month.',
    )
    trainer_cost = fields.Float(string='Trainer Cost (ETB)', default=0.0)
    other_cost = fields.Float(string='Other Cost / Material (ETB)', default=0.0)
    report_remark = fields.Char(string='Remark')

    progress_percentage = fields.Float(string='Progress (%)', default=0.0, tracking=True)
    current_lesson_id = fields.Many2one('lms.lesson', string='Current Lesson / Resume Point')
    last_video_seconds = fields.Integer(string='Last Playback Second (Resume Point)', default=0)
    max_watched_seconds = fields.Integer(string='Max Continuous Watched Second', default=0)
    total_watch_seconds = fields.Integer(string='Total Active Watch Seconds', default=0)

    pre_assessment_passed = fields.Boolean(string='Pre-Assessment Completed', default=False)
    post_assessment_passed = fields.Boolean(string='Post-Assessment Passed', default=False)
    pre_assessment_score = fields.Float(string='Pre-Assessment Score (%)', default=0.0, readonly=True)
    post_assessment_score = fields.Float(string='Post-Assessment Score (%)', default=0.0, readonly=True)
    learning_gain = fields.Float(string='Learning Gain (Post - Pre %)', compute='_compute_learning_outcome_metrics', store=True)
    learning_outcome_status = fields.Selection([
        ('improved', 'Improved'),
        ('same', 'No Change (Same)'),
        ('worsened', 'Declined (Worsened)'),
        ('pending', 'Pending Assessments'),
    ], string='Learning Outcome Status', compute='_compute_learning_outcome_metrics', store=True, index=True)
    attempt_exhausted = fields.Boolean(string='Assessment Attempts Exhausted', default=False, tracking=True)
    feedback_ids = fields.One2many('lms.course.feedback', 'enrollment_id', string='Course Reaction / Feedback')
    feedback_submitted = fields.Boolean(string='Reaction / Feedback Submitted', compute='_compute_feedback_submitted', store=True)

    state = fields.Selection([
        ('enrolled', 'Not Started'),
        ('in_progress', 'In Progress'),
        ('pending_feedback', 'Pending Feedback'),
        ('completed', 'Completed & Certified'),
        ('overdue', 'Overdue Compliance'),
        ('disqualified', 'Disqualified Course'),
    ], string='Status', default='enrolled', tracking=True, index=True)

    @api.model_create_multi
    def create(self, vals_list):
        today = fields.Date.context_today(self)
        courses = {}
        for vals in vals_list:
            cid = vals.get('course_id')
            if cid and ('trainer_cost' not in vals or 'other_cost' not in vals):
                course = courses.get(cid)
                if course is None:
                    course = self.env['lms.course'].sudo().browse(cid)
                    courses[cid] = course
                if 'trainer_cost' not in vals:
                    vals['trainer_cost'] = course.trainer_cost or 0.0
                if 'other_cost' not in vals:
                    vals['other_cost'] = course.other_cost or 0.0
            if vals.get('state') == 'in_progress' and not vals.get('ongoing_date'):
                vals['ongoing_date'] = today
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('state') == 'in_progress' and 'ongoing_date' not in vals:
            today = fields.Date.context_today(self)
            need_ongoing = self.filtered(lambda r: not r.ongoing_date)
            other = self - need_ongoing
            res = True
            if need_ongoing:
                res = super(LmsEnrollment, need_ongoing).write(dict(vals, ongoing_date=today))
            if other:
                res = super(LmsEnrollment, other).write(vals) and res
            return res
        return super().write(vals)

    def _get_unappealed_pending_disqualification_action(self):
        """If learner was disqualified and hasn't submitted their appeal/reasoning yet, open the Exam Runner appeal screen."""
        self.ensure_one()
        if self.state == 'disqualified':
            return False
        pending_disq = self.sudo().attempt_ids.filtered(
            lambda a: a.state == 'disqualified'
            and a.hr_decision == 'pending'
            and not a.reset_archived
            and not a.appeal_submitted
            and not (a.appeal_comment or '').strip()
        )[:1]
        if pending_disq and pending_disq.assessment_id:
            return pending_disq.assessment_id._attempt_form_action(pending_disq.id)
        return False

    def _check_disqualification_lock(self):
        """Block course continuation when disqualified by HR confirmation or awaiting HR review."""
        self.ensure_one()
        if self.state == 'disqualified':
            raise UserError(_(
                "Disqualified Course: Your enrollment in '%s' has been permanently marked as Disqualified after HR confirmation."
            ) % self.course_id.name)
        pending_disq = self.sudo().attempt_ids.filtered(
            lambda a: a.state == 'disqualified' and a.hr_decision == 'pending' and not a.reset_archived
        )[:1]
        if pending_disq:
            if (pending_disq.appeal_comment or '').strip():
                raise UserError(_(
                    "Pending Disqualification Review: You have a pending disqualification on '%s'. "
                    "Your explanation has been submitted to HR — please wait for HR to confirm or reinstate your attempt before continuing."
                ) % pending_disq.assessment_id.name)
            raise UserError(_(
                "Pending Disqualification Review: You have a pending disqualification on '%s' awaiting HR review. "
                "Please wait for HR to confirm or reinstate your attempt before continuing."
            ) % pending_disq.assessment_id.name)

    @api.depends(
        'pre_assessment_passed', 'post_assessment_passed',
        'pre_assessment_score', 'post_assessment_score',
        'attempt_ids.state', 'attempt_ids.assessment_role',
        'attempt_ids.reset_archived', 'attempt_ids.score_percentage',
    )
    def _compute_learning_outcome_metrics(self):
        """Compute score delta and categorical Pre vs Post assessment outcome status."""
        for rec in self:
            active_attempts = rec.attempt_ids.filtered(
                lambda a: not a.reset_archived and a.state in ('graded', 'timed_out')
            )
            pre_attempts = active_attempts.filtered(lambda a: a.assessment_role == 'pre')
            post_attempts = active_attempts.filtered(lambda a: a.assessment_role == 'post').sorted(
                lambda a: (a.submit_time or a.start_time, a.id)
            )
            has_pre = bool(rec.pre_assessment_passed or pre_attempts)
            has_post = bool(rec.post_assessment_passed or post_attempts)
            if not (has_pre and has_post):
                rec.learning_gain = 0.0
                rec.learning_outcome_status = 'pending'
                continue
            pre = round(rec.pre_assessment_score or 0.0, 2)
            post_val = rec.post_assessment_score or 0.0
            if not post_val and post_attempts:
                post_val = post_attempts[-1].score_percentage or 0.0
            post = round(post_val, 2)
            rec.learning_gain = round(post - pre, 2)
            if post > pre:
                rec.learning_outcome_status = 'improved'
            elif post < pre:
                rec.learning_outcome_status = 'worsened'
            else:
                rec.learning_outcome_status = 'same'

    @api.depends('feedback_ids.state')
    def _compute_feedback_submitted(self):
        for rec in self:
            rec.feedback_submitted = any(f.state == 'submitted' for f in rec.feedback_ids)

    completed_lesson_ids = fields.Many2many('lms.lesson', 'lms_enrollment_lesson_rel', 'enrollment_id', 'lesson_id', string='Completed Lessons')
    attempt_ids = fields.One2many('lms.assessment.attempt', 'enrollment_id', string='Assessment Attempts')
    course_assessment_ids = fields.One2many(related='course_id.assessment_ids', readonly=True, string='Course Assessments')
    current_video_asset_id = fields.Many2one('lms.video.asset', related='current_lesson_id.video_asset_id', readonly=True)

    @api.depends('state', 'deadline_date', 'course_id.recertification_enabled', 'course_id.refresher_mode', 'course_id.refresher_course_id', 'employee_id')
    def _compute_recert_refresher_flags(self):
        today = fields.Date.context_today(self)
        Cert = self.env['lms.certificate.record'].sudo()
        for rec in self:
            cert = False
            if rec.course_id and rec.employee_id:
                cert = Cert.search([
                    ('course_id', '=', rec.course_id.id),
                    ('employee_id', '=', rec.employee_id.id),
                    ('status', '!=', 'revoked'),
                ], order='issue_date desc, id desc', limit=1)
            is_cert_expired = bool(cert and (cert.status == 'expired' or (cert.expiry_date and cert.expiry_date < today)))
            is_enr_expired = bool(rec.deadline_date and rec.deadline_date < today and rec.state != 'completed')
            rec.can_recertify = bool(rec.course_id.recertification_enabled and (is_cert_expired or is_enr_expired))
            target = rec.course_id._get_refresher_target_course() if rec.course_id else False
            rec.can_refresh = bool(
                (rec.state == 'completed' or cert)
                and target
                and target.state == 'published'
                and not target.is_superseded
            )

    def action_course_recertification(self):
        """Start Course Recertification for this enrollment on its course itself after expiry."""
        self.ensure_one()
        if not self.course_id.recertification_enabled:
            raise UserError(_("Recertification is not enabled on '%s'.") % self.course_id.name)
        latest_cert, is_expired = self.course_id._is_expired_for_employee(self.employee_id)
        if not is_expired:
            raise UserError(_(
                "Course Recertification is only available after the course or certificate has expired. "
                "Use 'Course Refresher' if you want to refresh before expiry."
            ))
        enr = self.course_id._create_or_get_followup_enrollment(
            self.employee_id,
            purpose='recertification',
            source_certificate=latest_cert,
            enroll_source=self.enroll_source or 'catalog',
        )
        return enr.action_open_player_ui()

    def action_course_refresher(self):
        """Start Course Refresher for this enrollment (course itself or another assigned course)."""
        self.ensure_one()
        target = self.course_id._get_refresher_target_course()
        if not target:
            raise UserError(_(
                "Please select an Assigned Refresher Course for '%s', or switch Course Refresher Option to 'The Course Itself'."
            ) % self.course_id.name)
        latest_cert = self.env['lms.certificate.record'].sudo().search([
            ('course_id', '=', self.course_id.id),
            ('employee_id', '=', self.employee_id.id),
            ('status', '!=', 'revoked'),
        ], order='issue_date desc, id desc', limit=1)
        enr = target._create_or_get_followup_enrollment(
            self.employee_id,
            purpose='refresher',
            source_certificate=latest_cert,
            enroll_source=self.enroll_source or 'catalog',
        )
        return enr.action_open_player_ui()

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
        """Return an unpassed Section Quiz / Chapter Post-Quiz attached to any already-completed lesson."""
        self.ensure_one()
        completed = self.completed_lesson_ids
        if not completed:
            return self.env['lms.assessment']
        chap_posts = (self.course_id.section_quiz_ids | self.course_id.assessment_ids.filtered(
            lambda a: a.assessment_role == 'post' and a.prerequisite_lesson_id
        )).filtered(
            lambda a: a.prerequisite_lesson_id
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

    def _reset_expired_enrollment(self):
        """Item #5: Automatically reset expired course enrollment progress so learner starts fresh."""
        for enr in self:
            enr.sudo().unlink()

    def action_start_course(self):
        self.ensure_one()
        today = fields.Date.context_today(self)
        if self.deadline_date and self.deadline_date < today and self.state in (
            'enrolled', 'in_progress', 'overdue', 'pending_feedback'
        ):
            self._reset_expired_enrollment()
            return {'type': 'ir.actions.client', 'tag': 'reload'}
        appeal_act = self._get_unappealed_pending_disqualification_action()
        if appeal_act:
            return appeal_act
        self._check_disqualification_lock()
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
        self._check_disqualification_lock()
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
        if lesson not in self.completed_lesson_ids and lesson.lesson_type == 'video' and company.lms_enforce_anti_skip and not lesson.can_skip:
            duration = lesson.video_asset_id._effective_duration_seconds() if lesson.video_asset_id else (lesson.duration_minutes * 60)
            if self.max_watched_seconds < int(duration * 0.90):
                raise UserError(_(
                    "Anti-Skip Policy Enforced: Mandatory video lesson '%s' must be watched at least 90%% (%d / %d sec recorded)."
                ) % (lesson.name, self.max_watched_seconds, duration))

        if lesson not in self.completed_lesson_ids:
            self.record_lesson_completion(lesson.id)

        next_act = self._post_completion_next_action(lesson)
        if next_act:
            return next_act

    def _post_completion_next_action(self, completed_lesson):
        """Return any pending quiz action unlocked immediately after completing a chapter, or False."""
        self.ensure_one()
        ordered_lessons = self.course_id.lesson_ids.sorted(lambda l: (l.sequence, l.id))
        chap_post = (self.course_id.section_quiz_ids | self.course_id.assessment_ids.filtered(
            lambda a: a.assessment_role == 'post'
        )).filtered(
            lambda a: a.prerequisite_lesson_id.id == completed_lesson.id and not a._is_passed_for_enrollment(self)
        )[:1]
        if chap_post:
            return chap_post.action_start_exam(employee_id=self.employee_id.id)

        if self.current_lesson_id and self.current_lesson_id.id != completed_lesson.id:
            next_chap_pre = self._get_blocking_chapter_pre_quiz(self.current_lesson_id)
            if next_chap_pre:
                return next_chap_pre.action_start_exam(employee_id=self.employee_id.id)

        if ordered_lessons and len(self.completed_lesson_ids) >= len(ordered_lessons):
            final_post = self.course_id.assessment_ids.filtered(
                lambda a: a.assessment_role == 'post' and not a.prerequisite_lesson_id and not a._is_passed_for_enrollment(self)
            )[:1]
            if final_post:
                return final_post.action_start_exam(employee_id=self.employee_id.id)
        return False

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
            'views': [[False, 'form']],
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
            # Award course XP & sync level badges (LMS #1), applying proportional retake penalty if configured
            base_xp = rec.course_id.gamification_points or 0.0
            max_penalty = rec.course_id.retake_xp_penalty or 0.0
            penalty_xp = 0.0
            desc = f"Completed Course: {rec.course_id.name}"
            if base_xp > 0 and max_penalty > 0:
                passed_post = rec.sudo().attempt_ids.filtered(
                    lambda a: a.assessment_role == 'post'
                    and not a.prerequisite_lesson_id
                    and a.is_passed
                    and not a.reset_archived
                ).sorted(lambda a: a.id, reverse=True)[:1]
                if not passed_post:
                    passed_post = rec.sudo().attempt_ids.filtered(
                        lambda a: a.assessment_role == 'post'
                        and a.is_passed
                        and not a.reset_archived
                    ).sorted(lambda a: a.id, reverse=True)[:1]
                if passed_post:
                    attempt_num = max(1, passed_post.attempt_number or 1)
                    max_attempts = max(1, passed_post.assessment_id.max_attempts or 1)
                    if max_attempts > 1 and attempt_num > 1:
                        ratio = min(attempt_num - 1, max_attempts - 1) / float(max_attempts - 1)
                        penalty_xp = round(max_penalty * ratio, 2)
                        desc = (
                            f"Completed Course: {rec.course_id.name} "
                            f"(Attempt #{attempt_num}/{max_attempts}, Retake Penalty: -{penalty_xp:.2f} XP)"
                        )
            xp_amt = max(0.0, round(base_xp - penalty_xp, 2))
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
                        'description': desc,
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
        today = fields.Date.context_today(self)
        if self.deadline_date and self.deadline_date < today and self.state in (
            'enrolled', 'in_progress', 'overdue', 'pending_feedback'
        ):
            self._reset_expired_enrollment()
            return {'type': 'ir.actions.client', 'tag': 'reload'}
        appeal_act = self._get_unappealed_pending_disqualification_action()
        if appeal_act:
            return appeal_act
        self._check_disqualification_lock()
        self._check_learning_path_prerequisite()
        blocking_course_pre = self._get_blocking_course_pre_quiz()
        if blocking_course_pre:
            return blocking_course_pre.action_start_exam(employee_id=self.employee_id.id)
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
        if not blocking_course_pre and not self.current_lesson_id and ordered_lessons:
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

            mod_lessons_all = (
                ordered_lessons.filtered(lambda l: l.module_id.id == lesson.module_id.id)
                if lesson.module_id else ordered_lessons.filtered(lambda l: not l.module_id)
            )
            mod_comp = len([l for l in mod_lessons_all if l.id in completed_ids])
            mod_tot = len(mod_lessons_all)
            mod_pct = round((mod_comp / mod_tot * 100.0), 1) if mod_tot > 0 else 0.0
            lesson_s = lesson.sudo()
            vid_dur = lesson_s.video_asset_id._effective_duration_seconds() if lesson_s.video_asset_id else (lesson_s.duration_minutes * 60)

            return {
                'id': lesson_s.id,
                'name': lesson_s.name,
                'module_id': lesson_s.module_id.id if lesson_s.module_id else False,
                'module_name': lesson_s.module_id.name if lesson_s.module_id else _('Course Chapters'),
                'module_completed_count': mod_comp,
                'module_total_count': mod_tot,
                'module_progress_percentage': mod_pct,
                'lesson_type': lesson_s.lesson_type,
                'duration_minutes': lesson_s.duration_minutes,
                'completed': lesson_s.id in completed_ids,
                'is_current': bool(self.current_lesson_id and self.current_lesson_id.id == lesson_s.id),
                'locked': locked,
                'lock_reason': lock_reason,
                'can_skip': bool(lesson_s.can_skip or not (self.company_id or self.env.company).lms_enforce_anti_skip),
                'video_asset_id': lesson_s.video_asset_id.id if lesson_s.video_asset_id else False,
                'video_duration': vid_dur,
                'document_id': lesson_s.document_id.id if lesson_s.document_id else False,
                'document_name': lesson_s.document_id.name if lesson_s.document_id else '',
                'document_can_download': bool(lesson_s.document_id and lesson_s.document_id._check_document_access(check_download=True)[0]),
                'content_html': lesson_s.content_html or '',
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
            comp_cnt = len([l for l in mod_lessons if l.id in completed_ids])
            tot_cnt = len(mod_lessons)
            modules_payload.append({
                'id': mod.id,
                'name': mod.name,
                'description': mod.description or '',
                'lessons': [_lesson_payload(l) for l in mod_lessons],
                'completed_count': comp_cnt,
                'total_count': tot_cnt,
                'progress_percentage': round((comp_cnt / tot_cnt * 100.0), 1) if tot_cnt > 0 else 0.0,
            })

        standalone = ordered_lessons.filtered(lambda l: not l.module_id)
        if standalone:
            st_comp = len([l for l in standalone if l.id in completed_ids])
            st_tot = len(standalone)
            modules_payload.append({
                'id': 0,
                'name': _('Course Chapters'),
                'description': '',
                'lessons': [_lesson_payload(l) for l in standalone],
                'completed_count': st_comp,
                'total_count': st_tot,
                'progress_percentage': round((st_comp / st_tot * 100.0), 1) if st_tot > 0 else 0.0,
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
        if not cert and self.employee_id and self.course_id:
            cert = self.env['lms.certificate.record'].sudo().search([
                ('employee_id', '=', self.employee_id.id),
                ('course_id', '=', self.course_id.id),
                ('status', '!=', 'revoked'),
            ], order='issue_date desc, id desc', limit=1)
        refresher_target = course._get_refresher_target_course()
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
            'enrollment_purpose': self.enrollment_purpose or 'standard',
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
            'certificate_status': cert.status if cert else '',
            'can_recertify': self.can_recertify,
            'can_refresh': self.can_refresh,
            'refresher_mode': 'other' if (refresher_target and refresher_target.id != course.id) else 'self',
            'refresher_course_name': refresher_target.name if refresher_target else course.name,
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
            'current_lesson': False if blocking_course_pre else (_lesson_payload(self.current_lesson_id) if self.current_lesson_id else False),
            'assessments': quizzes_payload,
            'blocking_course_pre_id': blocking_course_pre.id if blocking_course_pre else False,
            'blocking_course_pre_name': blocking_course_pre.name if blocking_course_pre else '',
            'blocking_course_pre_disclaimer': (blocking_course_pre.disclaimer_text or '') if blocking_course_pre else '',
            'pending_chapter_post_id': pending_chapter_post.id if pending_chapter_post else False,
            'feedback_questions': fb_questions,
        }

    def action_select_player_lesson(self, lesson_id):
        """Move current lesson inside OWL player cleanly, enforcing quiz/chapter gates."""
        self.ensure_one()
        self._check_disqualification_lock()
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
        cert = self.env['lms.certificate.record'].sudo().search([
            ('enrollment_id', '=', self.id),
        ], order='id desc', limit=1)
        if not cert and self.employee_id and self.course_id:
            cert = self.env['lms.certificate.record'].sudo().search([
                ('employee_id', '=', self.employee_id.id),
                ('course_id', '=', self.course_id.id),
            ], order='id desc', limit=1)
        return {
            'ok': True,
            'enrollment_state': self.state,
            'certificate_id': cert.id if cert else False,
        }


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

    @api.onchange('question_type')
    def _onchange_question_type_clear_options(self):
        for rec in self:
            if rec.question_type != 'choice':
                rec.choice_options = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('question_type', 'rating_5') != 'choice':
                vals['choice_options'] = False
        return super().create(vals_list)

    def write(self, vals):
        if 'question_type' in vals and vals['question_type'] != 'choice':
            vals = dict(vals, choice_options=False)
        elif 'choice_options' in vals and 'question_type' not in vals:
            for rec in self:
                if rec.question_type != 'choice' and vals.get('choice_options'):
                    raise ValidationError(_(
                        "Validation Error: Choice Options are only allowed when Response Type is 'Multiple Choice'."
                    ))
        return super().write(vals)

    @api.constrains('course_id', 'question', 'question_type', 'choice_options')
    def _check_feedback_question_rules(self):
        for rec in self:
            q_txt = (rec.question or '').strip()
            if not q_txt:
                raise ValidationError(_("Validation Error: Feedback Question Text cannot be empty."))
            if rec.course_id:
                dup = rec.course_id.feedback_question_ids.filtered(
                    lambda q: q.id != rec.id and (q.question or '').strip().lower() == q_txt.lower()
                )
                if dup:
                    raise ValidationError(_(
                        "Duplicate Feedback Question Blocked: '%s' is already defined on this course."
                    ) % q_txt)
            if rec.question_type == 'choice':
                opts = [o.strip() for o in (rec.choice_options or '').split(',') if o.strip()]
                if len(opts) < 2:
                    raise ValidationError(_(
                        "Validation Error: Multiple Choice question '%s' must define at least 2 comma-separated Choice Options."
                    ) % q_txt)
                lowered = [o.lower() for o in opts]
                if len(set(lowered)) != len(lowered):
                    raise ValidationError(_(
                        "Validation Error: Duplicate Choice Options found in '%s'. Each option must be distinct."
                    ) % q_txt)
            elif (rec.choice_options or '').strip():
                raise ValidationError(_(
                    "Validation Error: Choice Options can only be set for 'Multiple Choice' questions (not '%s')."
                ) % dict(rec._fields['question_type'].selection).get(rec.question_type, rec.question_type))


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

    @api.constrains('question_id', 'answer_yes_no', 'answer_true_false', 'answer_rating_5', 'answer_rating_10', 'answer_choice', 'answer_text')
    def _check_line_answer_validity(self):
        for rec in self:
            qt = rec.question_id.question_type if rec.question_id else False
            if qt == 'yes_no' and rec.answer_yes_no and rec.answer_yes_no not in ('yes', 'no'):
                raise ValidationError(_("Validation Error: Yes/No question '%s' only accepts Yes or No.") % rec.question_text)
            if qt == 'true_false' and rec.answer_true_false and rec.answer_true_false not in ('true', 'false'):
                raise ValidationError(_("Validation Error: True/False question '%s' only accepts True or False.") % rec.question_text)
            if qt == 'choice' and rec.answer_choice and rec.choice_options:
                allowed = [c.strip() for c in rec.choice_options.split(',') if c.strip()]
                if allowed and rec.answer_choice.strip() not in allowed:
                    raise ValidationError(_("Invalid choice '%s' for '%s'. Allowed options: %s") % (
                        rec.answer_choice, rec.question_text, ', '.join(allowed)
                    ))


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
            if rec.state == 'submitted':
                raise UserError(_("Feedback has already been submitted for this enrollment."))
            for line in rec.line_ids:
                qt = line.question_type
                has_val = False
                if qt == 'yes_no':
                    has_val = line.answer_yes_no in ('yes', 'no')
                elif qt == 'true_false':
                    has_val = line.answer_true_false in ('true', 'false')
                elif qt == 'rating_5':
                    has_val = line.answer_rating_5 in ('1', '2', '3', '4', '5')
                elif qt == 'rating_10':
                    has_val = line.answer_rating_10 in tuple(str(i) for i in range(1, 11))
                elif qt == 'choice':
                    has_val = bool((line.answer_choice or '').strip())
                else:
                    has_val = bool((line.answer_text or '').strip())

                if line.required and not has_val:
                    raise ValidationError(_("Please answer feedback question: '%s'") % line.question_text)
                if qt == 'choice' and has_val:
                    allowed = [c.strip() for c in (line.choice_options or '').split(',') if c.strip()]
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
            if rec.overall_star_rating and rec.overall_star_rating not in ('1', '2', '3', '4', '5'):
                raise ValidationError(_("Overall Course Star Rating must be between 1 and 5."))
            if not has_legacy and rec.overall_star_rating != '5' and (not rec.comments or not rec.comments.strip()):
                raise ValidationError(_("Please provide a Rating Reason for ratings below 5 stars."))
            rec.with_context(lms_feedback_workflow=True).write({'state': 'submitted', 'submitted_at': fields.Datetime.now()})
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
        if len(self) == 1:
            cert = False
            if self.enrollment_id:
                cert = self.env['lms.certificate.record'].sudo().search([
                    ('enrollment_id', '=', self.enrollment_id.id),
                ], order='id desc', limit=1)
            if not cert and self.employee_id and self.course_id:
                cert = self.env['lms.certificate.record'].sudo().search([
                    ('employee_id', '=', self.employee_id.id),
                    ('course_id', '=', self.course_id.id),
                ], order='id desc', limit=1)
            if cert:
                return {
                    'type': 'ir.actions.act_window',
                    'name': _('My Training Certificate'),
                    'res_model': 'lms.certificate.record',
                    'res_id': cert.id,
                    'views': [[False, 'form']],
                    'target': 'current',
                }

    def write(self, vals):
        if not self.env.su and not self.env.context.get('lms_feedback_workflow'):
            if any(rec.state == 'submitted' for rec in self):
                raise UserError(_("Submitted learner feedback is immutable and cannot be modified."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and any(rec.state == 'submitted' for rec in self):
            raise UserError(_("Submitted learner feedback cannot be deleted."))
        return super().unlink()
