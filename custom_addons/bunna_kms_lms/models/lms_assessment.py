# -*- coding: utf-8 -*-
import datetime
import random
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError
from odoo.tools import html2plaintext


class LmsQuestionPool(models.Model):
    """
    FR-LMS-012: Question Pools for Randomized Assessment Generation
    """
    _name = 'lms.question.pool'
    _description = 'LMS Assessment Question Pool'
    _order = 'category_id, sequence'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    course_id = fields.Many2one('lms.course', string='Course', ondelete='cascade', index=True)
    section_quiz_id = fields.Many2one('lms.assessment', string='Section Quiz', ondelete='cascade', index=True)
    category_id = fields.Many2one('lms.course.category', string='Domain Category', required=False,
                                  related='course_id.category_id', store=True, readonly=False)

    sequence = fields.Integer(string='Sequence', default=10)
    question_text = fields.Html(string='Question Text', required=True)
    question_type = fields.Selection([
        ('single', 'Single Choice (Radio)'),
        ('multi', 'Multiple Correct Answers (Checkbox)'),
        ('boolean', 'True / False')
    ], string='Question Type', default='single', required=True)
    learning_objective = fields.Char(string='Learning Objective / Topic', help='FR-LMS-016: Groups Pre/Post baseline scores by learning objective.')

    points = fields.Float(string='Score Weight / Points', default=1.0)
    option_ids = fields.One2many('lms.question.option', 'question_id', string='Answer Choices')
    answer_explanation = fields.Text(
        string='Answer Explanation',
        help='Optional explanation shown to learners after the quiz is finished explaining why the correct answer is right.',
    )

    @api.depends('question_text', 'learning_objective')
    def _compute_display_name(self):
        for rec in self:
            txt = (html2plaintext(rec.question_text or '') or '').strip().replace('\n', ' ')
            if txt:
                rec.display_name = txt[:110] + ('...' if len(txt) > 110 else '')
            else:
                rec.display_name = rec.learning_objective or f"Question #{rec.id}"

    @api.onchange('question_type')
    def _onchange_question_type_sync_options(self):
        for rec in self:
            if rec.question_type == 'boolean':
                true_correct = any(
                    o.is_correct and (o.option_text or '').strip().lower() == 'true'
                    for o in rec.option_ids
                )
                false_correct = (not true_correct) and any(
                    o.is_correct and (o.option_text or '').strip().lower() == 'false'
                    for o in rec.option_ids
                )
                rec.option_ids = [
                    (5, 0, 0),
                    (0, 0, {'sequence': 10, 'option_text': 'True', 'is_correct': true_correct}),
                    (0, 0, {'sequence': 20, 'option_text': 'False', 'is_correct': false_correct}),
                ]
            elif rec.question_type == 'single':
                correct_seen = False
                for opt in rec.option_ids:
                    if opt.is_correct:
                        if correct_seen:
                            opt.is_correct = False
                        else:
                            correct_seen = True

    @api.onchange('option_ids')
    def _onchange_option_ids_single_answer(self):
        for rec in self:
            if rec.question_type in ('single', 'boolean'):
                correct_opts = rec.option_ids.filtered(lambda o: o.is_correct)
                if len(correct_opts) > 1:
                    keep = correct_opts[:1]
                    for extra in (correct_opts - keep):
                        extra.is_correct = False
                    return {
                        'warning': {
                            'title': _('Single Correct Answer Only'),
                            'message': _(
                                "Only one correct answer can be selected for Single Choice or True/False questions. "
                                "Select 'Multiple Correct Answers (Checkbox)' if multiple options can be right."
                            ),
                        }
                    }

    def _sync_boolean_options(self):
        Option = self.env['lms.question.option'].with_context(kms_sync_boolean_options=True).sudo()
        for rec in self:
            if rec.question_type != 'boolean':
                continue
            existing_true = any(
                o.is_correct and (o.option_text or '').strip().lower() == 'true'
                for o in rec.option_ids
            )
            existing_false = (not existing_true) and any(
                o.is_correct and (o.option_text or '').strip().lower() == 'false'
                for o in rec.option_ids
            )
            texts = [(o.option_text or '').strip() for o in rec.option_ids]
            if len(rec.option_ids) == 2 and texts == ['True', 'False']:
                continue
            rec.option_ids.with_context(kms_sync_boolean_options=True).sudo().unlink()
            Option.create([
                {'question_id': rec.id, 'sequence': 10, 'option_text': 'True', 'is_correct': existing_true},
                {'question_id': rec.id, 'sequence': 20, 'option_text': 'False', 'is_correct': existing_false},
            ])

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('question_type') == 'boolean' and not vals.get('option_ids'):
                vals['option_ids'] = [
                    (0, 0, {'sequence': 10, 'option_text': 'True', 'is_correct': False}),
                    (0, 0, {'sequence': 20, 'option_text': 'False', 'is_correct': False}),
                ]
        records = super().create(vals_list)
        records.filtered(lambda r: r.question_type == 'boolean')._sync_boolean_options()
        return records

    def write(self, vals):
        if not self.env.su and not self.env.context.get('kms_sync_boolean_options'):
            Answer = self.env['lms.assessment.attempt.answer'].sudo()
            for rec in self:
                if rec.course_id and (rec.course_id.state in ('review', 'approved', 'archived') or (rec.course_id.state == 'published' and not rec.course_id.minor_correction_active)):
                    raise ValidationError(_(
                        "Locked Question: Course '%s' is '%s' and its question bank cannot be modified.")
                        % (rec.course_id.name, rec.course_id.state))
                if set(vals) & {'question_text', 'question_type', 'points', 'option_ids'} and Answer.search_count([('question_id', '=', rec.id)]):
                    raise ValidationError(_(
                        "Locked Question: '%s' has already been used in learner exam attempts and cannot be altered.")
                        % (rec.question_text or rec.id))
        if vals.get('question_type') == 'boolean' and 'option_ids' not in vals:
            for rec in self:
                texts = [(o.option_text or '').strip().lower() for o in rec.option_ids]
                if texts != ['true', 'false']:
                    true_c = any(o.is_correct and (o.option_text or '').strip().lower() == 'true' for o in rec.option_ids)
                    false_c = (not true_c) and any(o.is_correct and (o.option_text or '').strip().lower() == 'false' for o in rec.option_ids)
                    vals_for_rec = dict(vals, option_ids=[
                        (5, 0, 0),
                        (0, 0, {'sequence': 10, 'option_text': 'True', 'is_correct': true_c}),
                        (0, 0, {'sequence': 20, 'option_text': 'False', 'is_correct': false_c}),
                    ])
                    super(LmsQuestionPool, rec.with_context(kms_sync_boolean_options=True)).write(vals_for_rec)
                else:
                    super(LmsQuestionPool, rec).write(vals)
            return True
        res = super().write(vals)
        if 'question_type' in vals:
            self.filtered(lambda r: r.question_type == 'boolean')._sync_boolean_options()
        return res

    def unlink(self):
        if not self.env.su:
            Answer = self.env['lms.assessment.attempt.answer'].sudo()
            for rec in self:
                if rec.course_id and (rec.course_id.state in ('review', 'approved', 'archived') or (rec.course_id.state == 'published' and not rec.course_id.minor_correction_active)):
                    raise ValidationError(_("Locked Question: Cannot delete questions from a locked or published course."))
                if Answer.search_count([('question_id', '=', rec.id)]):
                    raise ValidationError(_("Locked Question: Cannot delete a question that already has learner exam attempts."))
        return super(LmsQuestionPool, self.with_context(kms_sync_boolean_options=True)).unlink()

    @api.constrains('question_type', 'option_ids')
    def _check_options(self):
        for rec in self:
            if len(rec.option_ids) < 2:
                raise ValidationError(_("Validation Error: Each question must have at least 2 answer choices."))
            texts = [(o.option_text or '').strip() for o in rec.option_ids]
            if any(not t for t in texts):
                raise ValidationError(_("Validation Error: Answer choice text cannot be empty."))
            lowered = [t.lower() for t in texts]
            if len(set(lowered)) != len(lowered):
                raise ValidationError(_("Validation Error: Answer choices must be distinct (duplicate option text found)."))
            correct_count = len(rec.option_ids.filtered(lambda o: o.is_correct))
            if correct_count < 1:
                raise ValidationError(_("Validation Error: Each question must have at least one marked correct answer."))
            if rec.question_type == 'boolean':
                if set(lowered) != {'true', 'false'} or len(rec.option_ids) != 2:
                    raise ValidationError(_("Validation Error: True / False questions must only have 'True' and 'False' options."))
                if correct_count != 1:
                    raise ValidationError(_("Validation Error: True / False questions must have exactly ONE correct answer selected."))
            elif rec.question_type == 'single' and correct_count != 1:
                raise ValidationError(_("Validation Error: Single Choice questions can only have ONE correct answer selected."))


class LmsQuestionOption(models.Model):
    _name = 'lms.question.option'
    _description = 'Question Option Choice'
    _order = 'sequence, id'

    question_id = fields.Many2one('lms.question.pool', string='Question', required=True, ondelete='cascade')
    sequence = fields.Integer(string='Order', default=10)
    option_text = fields.Char(string='Choice Text')
    is_correct = fields.Boolean(string='Correct Choice', default=False, groups='bunna_kms_lms.group_kms_lms_content_owner')

    @api.constrains('option_text')
    def _check_option_text_descriptive(self):
        for rec in self:
            if not (rec.option_text or '').strip():
                raise ValidationError(_(
                    "Answer Choice on question '%s' cannot be empty. Please enter Choice Text or delete the blank row."
                ) % (rec.question_id.display_name or _('New Question')))

    @api.onchange('is_correct')
    def _onchange_is_correct_single(self):
        for rec in self:
            if rec.is_correct and rec.question_id and rec.question_id.question_type in ('single', 'boolean'):
                other_correct = rec.question_id.option_ids.filtered(lambda o: o != rec and o.is_correct)
                if other_correct:
                    rec.is_correct = False
                    return {
                        'warning': {
                            'title': _('Single Correct Answer Only'),
                            'message': _(
                                "Only one correct answer can be selected for Single Choice or True/False questions."
                            ),
                        }
                    }

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('kms_sync_boolean_options'):
            for vals in vals_list:
                qid = vals.get('question_id')
                if qid:
                    q = self.env['lms.question.pool'].browse(qid)
                    if q.exists() and q.question_type == 'boolean' and len(q.option_ids) >= 2:
                        raise ValidationError(_("True / False questions automatically use 'True' and 'False' only and cannot accept new options."))
        return super().create(vals_list)

    def unlink(self):
        if not self.env.context.get('kms_sync_boolean_options'):
            for rec in self:
                if rec.question_id and rec.question_id.exists() and rec.question_id.question_type == 'boolean':
                    raise ValidationError(_("Cannot delete 'True' or 'False' options from a True / False question."))
        return super().unlink()

    @api.constrains('is_correct', 'option_text')
    def _check_question_option_constraints(self):
        self.mapped('question_id')._check_options()


class LmsAssessment(models.Model):
    """
    FR-LMS-010..FR-LMS-016:
    Pre-Training & Post-Training Assessment & Automated Grading Engine
    - Training completion gate (for post-training assessments)
    - Server-enforced timed assessments + auto-submit cron
    - Randomized or ordered question delivery from pools
    - Configurable attempt limits with escalation
    - Automated grading (single, boolean, and multi-choice) and certificate trigger
    """
    _name = 'lms.assessment'
    _description = 'Course Assessment & Exam'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'name'

    company_id = fields.Many2one('res.company', related='course_id.company_id', store=True, index=True)
    name = fields.Char(string='Assessment Title', required=True)
    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade', index=True)
    is_section_quiz = fields.Boolean(string='Is Section Quiz', default=False, index=True)
    quiz_question_ids = fields.One2many('lms.question.pool', 'section_quiz_id', string='Quiz Questions')
    course_state = fields.Selection(related='course_id.state', string='Course Status', readonly=True)
    course_minor_correction = fields.Boolean(related='course_id.minor_correction_active', readonly=True)
    assessment_role = fields.Selection([
        ('post', 'Post-Training Final Assessment'),
        ('pre', 'Pre-Training Baseline / Diagnostic'),
    ], string='Assessment Stage', default='post', required=True, tracking=True)
    prerequisite_module_id = fields.Many2one(
        'lms.course.module',
        string='Chapter (Filter)',
        domain="[('course_id', '=', course_id)]",
        ondelete='set null',
        help='Optional: select a Chapter to narrow down the Prerequisite Section list.',
    )
    prerequisite_lesson_id = fields.Many2one(
        'lms.lesson',
        string='Prerequisite Section',
        domain="[('course_id', '=', course_id)]",
        ondelete='set null',
        help='Select the Section after which this quiz is triggered.',
    )

    @api.onchange('prerequisite_module_id')
    def _onchange_prerequisite_module_id(self):
        for rec in self:
            if rec.prerequisite_module_id and rec.prerequisite_lesson_id and rec.prerequisite_lesson_id.module_id != rec.prerequisite_module_id:
                rec.prerequisite_lesson_id = False

    time_limit_minutes = fields.Integer(
        string='Time Limit (Minutes)',
        default=lambda self: self.env.company.lms_default_exam_duration or 30,
        required=True,
        help='Strict countdown limit; auto-submits on expiry.'
    )
    passing_score_percentage = fields.Float(
        string='Passing Mark (%)',
        default=lambda self: self.env.company.lms_default_pass_score or 75.0,
        required=False,
        help='Passing threshold for Post-Assessment only (not used on Pre-Assessment or Section Quizzes).',
    )
    max_attempts = fields.Integer(
        string='Maximum Allowed Attempts',
        default=lambda self: self.env.company.lms_default_max_attempts or 3,
        required=True,
        help='Upon exhausting attempts without passing, employee is flagged to Governance/HR.'
    )

    randomize_questions = fields.Boolean(string='Randomize Questions from Course question Bank', default=True)
    question_pool_ids = fields.Many2many(
        'lms.question.pool', string='Specific Question Subset (Empty = All Course Questions)',
        domain="[('course_id', '=', course_id)]",
    )
    sample_size = fields.Integer(string='Number of Questions to Deliver', default=10, required=True)

    # FR-LMS-016..018 & FR-LMS-024..026: Instructions, Disclaimer, Baseline & Integrity Rules
    instructions_html = fields.Html(
        string='Assessment Rules & Instructions',
        default='<p><b>Allowed:</b> Answer every question carefully within the timer limit.</p>'
                '<p><b>Not Allowed:</b> Switching browser tabs, minimizing the window, losing focus, right-clicking, copying, printing, or taking screenshots will immediately <b>Disqualify</b> your attempt.</p>',
    )
    disclaimer_text = fields.Text(
        string='Pre-Assessment Disclaimer',
        default='Baseline Knowledge Check Notice: This pre-assessment is NOT pass/fail, carries a single attempt, and does not affect certification. It measures your starting baseline to calculate Learning Gain.',
    )
    show_pre_score = fields.Boolean(string='Show Pre-Assessment Score to Learner', default=True)
    enforce_integrity_controls = fields.Boolean(
        string='Enforce Tab-Switch, Focus & Copy Protection',
        default=True,
        help='FR-LMS-024..026: Disqualifies attempt on tab switch, minimization, focus loss, or copy/print attempt.',
    )
    require_fullscreen = fields.Boolean(string='Require Fullscreen During Attempt', default=True)

    attempt_ids = fields.One2many('lms.assessment.attempt', 'assessment_id', string='Candidate Attempts')

    @api.onchange('assessment_role', 'is_section_quiz')
    def _onchange_assessment_role_passing_mark(self):
        for rec in self:
            if rec.assessment_role == 'pre' or rec.is_section_quiz:
                rec.passing_score_percentage = 0.0
            elif not rec.passing_score_percentage:
                rec.passing_score_percentage = self.env.company.lms_default_pass_score or 75.0

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('assessment_role') == 'pre' or vals.get('is_section_quiz'):
                vals['passing_score_percentage'] = 0.0
        return super().create(vals_list)

    def _effective_question_pool(self):
        self.ensure_one()
        if self.is_section_quiz:
            return self.quiz_question_ids
        return self.course_id.question_ids.filtered(lambda q: not q.section_quiz_id)

    @api.constrains('sample_size', 'quiz_question_ids', 'course_id', 'is_section_quiz')
    def _check_pool_size(self):
        for rec in self:
            if rec.sample_size <= 0:
                raise ValidationError(_("Validation Error: Sample size must be greater than zero."))
            pool = rec._effective_question_pool()
            if pool and rec.sample_size > len(pool):
                raise ValidationError(_("Validation Error: Question delivery sample size (%d) cannot exceed total available questions (%d).") % (
                    rec.sample_size, len(pool)
                ))

    @api.constrains('course_id', 'name', 'assessment_role', 'prerequisite_lesson_id', 'passing_score_percentage', 'max_attempts', 'is_section_quiz')
    def _check_assessment_uniqueness_and_limits(self):
        for rec in self:
            if rec.passing_score_percentage < 0 or rec.passing_score_percentage > 100:
                raise ValidationError(_("Validation Error: Passing score must be between 0%% and 100%%."))
            if rec.max_attempts < 1:
                raise ValidationError(_("Validation Error: Max allowed attempts must be at least 1."))
            if rec.prerequisite_lesson_id and rec.prerequisite_lesson_id.course_id != rec.course_id:
                raise ValidationError(_(
                    "Validation Error: Prerequisite Chapter '%s' must belong to Course '%s'."
                ) % (rec.prerequisite_lesson_id.name, rec.course_id.name))
            if not rec.is_section_quiz:
                if rec.prerequisite_lesson_id:
                    raise ValidationError(_(
                        "Assessment Gate cannot have a prerequisite lesson. Use the Quizzes tab for lesson-specific quizzes."
                    ))
                siblings = rec.course_id.assessment_ids.filtered(lambda a: a.id != rec.id and not a.is_section_quiz)
                if len(siblings) >= 2:
                    raise ValidationError(_(
                        "Assessment Gate Limit: Course '%s' can only have at most 2 assessments (1 Pre-Assessment and 1 Post-Assessment)."
                    ) % rec.course_id.name)
                same_role = siblings.filtered(lambda s: s.assessment_role == rec.assessment_role)
                if same_role:
                    role_label = dict(rec._fields['assessment_role'].selection).get(rec.assessment_role, rec.assessment_role)
                    raise ValidationError(_(
                        "Duplicate Assessment Gate Blocked: Course '%s' already has a '%s' ('%s')."
                    ) % (rec.course_id.name, role_label, same_role[0].name))
            else:
                siblings = rec.course_id.section_quiz_ids.filtered(lambda a: a.id != rec.id)
                norm_name = (rec.name or '').strip().lower()
                if norm_name and any((s.name or '').strip().lower() == norm_name for s in siblings):
                    raise ValidationError(_(
                        "Duplicate Quiz Blocked: Quiz '%s' is already configured on course '%s'."
                    ) % (rec.name, rec.course_id.name))
                if rec.prerequisite_lesson_id:
                    same_lesson = siblings.filtered(lambda s: s.prerequisite_lesson_id.id == rec.prerequisite_lesson_id.id)
                    if same_lesson:
                        raise ValidationError(_(
                            "Duplicate Section Quiz Blocked: Lesson '%s' already has quiz '%s'."
                        ) % (rec.prerequisite_lesson_id.name, same_lesson[0].name))

    def _is_submitted_for_enrollment(self, enrollment):
        """Return True if this enrollment has a finished (non-in-progress, non-disqualified) or passed attempt."""
        self.ensure_one()
        return bool(self.sudo().attempt_ids.filtered(
            lambda a: a.enrollment_id.id == enrollment.id
            and not a.reinstated
            and not a.reset_archived
            and (a.is_passed or a.state in ('graded', 'timed_out'))
        ))

    def _is_passed_for_enrollment(self, enrollment):
        """Return True if gate requirement is satisfied (Pre & Section Quiz = submitted; Post = passed)."""
        self.ensure_one()
        if self.is_section_quiz or self.assessment_role == 'pre':
            return self._is_submitted_for_enrollment(enrollment)
        return bool(self.sudo().attempt_ids.filtered(
            lambda a: a.enrollment_id.id == enrollment.id
            and not a.reinstated
            and not a.reset_archived
            and a.is_passed
        ))

    def _attempt_form_action(self, attempt_id):
        """Launch the candidate-focused OWL Exam Runner (keeping res_id for mobile API callers)."""
        return {
            'type': 'ir.actions.client',
            'tag': 'bunna_lms_exam_runner',
            'name': self.name,
            'res_id': attempt_id,
            'context': {'default_attempt_id': attempt_id},
            'params': {'attempt_id': attempt_id},
        }

    def action_start_exam(self, employee_id=False):
        """
        Gate check:
        - Pre-assessment without chapter runs at course start; with chapter runs before beginning that chapter.
        - Post-assessment with chapter runs immediately upon completing that chapter; without chapter runs after all modules & chapter quizzes finish.
        - Resumes an active in-progress attempt if within time limit; auto-submits if expired.
        """
        self.ensure_one()
        emp = self.sudo().env['hr.employee'].browse(employee_id) if employee_id else self.sudo().env['hr.employee'].search([('user_id', '=', self.env.user.id)], limit=1)
        if not emp:
            raise UserError(_("No active employee found for current session."))

        enrollment = self.sudo().env['lms.enrollment'].search([('course_id', '=', self.course_id.id), ('employee_id', '=', emp.id)], limit=1)
        if not enrollment:
            raise UserError(_("Access Gate Violation: You are not enrolled in the prerequisite course '%s'.") % self.course_id.name)

        appeal_act = enrollment._get_unappealed_pending_disqualification_action()
        if appeal_act:
            return appeal_act

        enrollment._check_disqualification_lock()
        enrollment._check_learning_path_prerequisite()

        # Resume or expire in-progress attempt
        in_progress = self.sudo().attempt_ids.filtered(
            lambda a: a.employee_id.id == emp.id and a.state == 'in_progress' and not a.reset_archived
        )[:1]
        if in_progress:
            if in_progress.deadline_time and fields.Datetime.now() > in_progress.deadline_time:
                has_answers = any(
                    ans.selected_option_id or ans.selected_option_ids
                    for ans in in_progress.sudo().answer_ids
                )
                if in_progress.enforce_integrity_controls and not in_progress.integrity_acknowledged and not has_answers:
                    in_progress.sudo().write({'start_time': fields.Datetime.now()})
                    return self._attempt_form_action(in_progress.id)
                in_progress.action_submit_answers(timed_out=True)
                return self._attempt_form_action(in_progress.id)
            else:
                return self._attempt_form_action(in_progress.id)

        # Enforce gate prerequisites by quiz role & chapter scope
        if self.assessment_role == 'post':
            if self.prerequisite_lesson_id:
                if self.prerequisite_lesson_id not in enrollment.completed_lesson_ids:
                    raise UserError(_(
                        "Assessment Gate Enforced: You must complete chapter '%s' before taking its Post-Quiz '%s'."
                    ) % (self.prerequisite_lesson_id.name, self.name))
            else:
                total_lessons = len(self.course_id.lesson_ids)
                completed_lessons = len(enrollment.completed_lesson_ids)
                if total_lessons > 0 and completed_lessons < total_lessons:
                    raise UserError(_(
                        "Assessment Gate Enforced: You must finish 100%% of all course modules and chapters before the final exam unlocks. Current progress: %d of %d chapters."
                    ) % (completed_lessons, total_lessons))
                pending_chapter_posts = self.course_id.assessment_ids.filtered(
                    lambda a: a.id != self.id and a.assessment_role == 'post' and a.prerequisite_lesson_id and not a._is_passed_for_enrollment(enrollment)
                )
                if pending_chapter_posts:
                    raise UserError(_(
                        "Assessment Gate Enforced: Pass chapter Post-Quiz '%s' (for '%s') before taking the Final Course Post-Quiz."
                    ) % (pending_chapter_posts[0].name, pending_chapter_posts[0].prerequisite_lesson_id.name))
        else:
            if self.prerequisite_lesson_id:
                enrollment._check_pre_assessment_gate()
                enrollment._check_pending_chapter_post_quiz(exclude_lesson=self.prerequisite_lesson_id)
                enrollment._check_lesson_prerequisites(self.prerequisite_lesson_id)

        # Check attempt count (FR-LMS-016: Pre-assessment = single attempt; FR-LMS-026: non-reinstated disqualified attempts count)
        effective_max = 1 if (self.is_section_quiz or self.assessment_role == 'pre') else self.max_attempts
        prior_attempts = self.sudo().attempt_ids.filtered(
            lambda a: a.employee_id.id == emp.id
            and a.state in ('graded', 'timed_out', 'disqualified')
            and not a.reinstated
            and not a.reset_archived
        )
        if (self.is_section_quiz or self.assessment_role == 'pre') and prior_attempts:
            raise UserError(_("Only a single attempt is permitted for this quiz/baseline."))
        if any(prior_attempts.mapped('is_passed')):
            raise UserError(_("You have already passed this assessment successfully."))
        if len(prior_attempts) >= effective_max:
            raise UserError(_("Assessment Locked: You have exhausted all %d allowed attempts on '%s'. Your profile has been flagged for PPDD/HR review.") % (effective_max, self.name))

        # Select questions: prioritize untaken random questions across previous attempts (LMS #2 & #4)
        effective_pool = self._effective_question_pool()
        if not effective_pool:
            raise UserError(_("Configuration Error: No questions have been added to course '%s' for assessment '%s'.") % (
                self.course_id.name, self.name
            ))
        count = min(self.sample_size, len(effective_pool))
        if self.randomize_questions:
            all_emp_attempts = self.sudo().attempt_ids.filtered(lambda a: a.employee_id.id == emp.id and not a.reset_archived)
            seen_qids = set(all_emp_attempts.mapped('question_ids').ids)
            unseen_qids = [qid for qid in effective_pool.ids if qid not in seen_qids]
            if len(unseen_qids) >= count:
                sampled_ids = random.sample(unseen_qids, count)
            else:
                sampled_ids = list(unseen_qids)
                random.shuffle(sampled_ids)
                remaining_pool = [qid for qid in effective_pool.ids if qid not in unseen_qids]
                needed = count - len(sampled_ids)
                if needed > 0 and remaining_pool:
                    sampled_ids.extend(random.sample(remaining_pool, min(needed, len(remaining_pool))))
        else:
            sampled_ids = effective_pool.sorted(lambda q: (q.sequence, q.id)).ids[:count]

        attempt_num = len(prior_attempts) + 1
        new_attempt = self.sudo().env['lms.assessment.attempt'].create({
            'assessment_id': self.id,
            'enrollment_id': enrollment.id,
            'employee_id': emp.id,
            'attempt_number': attempt_num,
            'start_time': fields.Datetime.now(),
            'state': 'in_progress',
            'question_ids': [(6, 0, sampled_ids)],
        })
        # Pre-create answer lines for smooth candidate UX
        answer_vals = [{'attempt_id': new_attempt.id, 'question_id': qid} for qid in sampled_ids]
        self.sudo().env['lms.attempt.answer'].create(answer_vals)

        self.env['kms.lms.audit.log'].log_event(
            action='exam_start',
            subsystem='lms_exam',
            res_model='lms.assessment.attempt',
            res_id=new_attempt.id,
            document_name=self.name,
            company_id=self.company_id.id,
            details=f"Assessment ({self.assessment_role}) started by {emp.name} (Attempt #{attempt_num})."
        )

        return self._attempt_form_action(new_attempt.id)


    def write(self, vals):
        if not self.env.su and not self.env.context.get('lms_course_workflow'):
            for rec in self:
                c = rec.course_id
                if c and (c.state in ('review', 'approved', 'archived') or (c.state == 'published' and not c.minor_correction_active)):
                    raise ValidationError(_(
                        "Locked Assessment: Course '%s' is '%s' and its assessment configuration cannot be modified directly.")
                        % (c.name, c.state))
        res = super().write(vals)
        no_pass_recs = self.filtered(lambda r: (r.assessment_role == 'pre' or r.is_section_quiz) and r.passing_score_percentage != 0.0)
        if no_pass_recs:
            super(LmsAssessment, no_pass_recs).write({'passing_score_percentage': 0.0})
        return res

    def unlink(self):
        if not self.env.su and not self.env.context.get('lms_course_workflow'):
            for rec in self:
                c = rec.course_id
                if c and (c.state in ('review', 'approved', 'archived') or (c.state == 'published' and not c.minor_correction_active)):
                    raise ValidationError(_(
                        "Locked Assessment: Cannot delete an assessment from course '%s' in status '%s'.")
                        % (c.name, c.state))
        return super().unlink()


class LmsAssessmentAttempt(models.Model):
    """
    Candidate individual attempt execution, answer recording, server-side timer enforcement,
    auto-grading (single/boolean/multi), escalation, and certificate triggering.
    """
    _name = 'lms.assessment.attempt'
    _description = 'Candidate Assessment Attempt'
    _order = 'start_time desc'

    company_id = fields.Many2one('res.company', related='assessment_id.company_id', store=True, index=True)
    assessment_id = fields.Many2one('lms.assessment', string='Assessment', required=True, ondelete='cascade', index=True)
    assessment_role = fields.Selection(related='assessment_id.assessment_role', store=True)
    is_section_quiz = fields.Boolean(related='assessment_id.is_section_quiz', readonly=True)
    prerequisite_lesson_id = fields.Many2one(related='assessment_id.prerequisite_lesson_id', readonly=True)
    enrollment_id = fields.Many2one('lms.enrollment', string='Enrollment Record', required=True, ondelete='cascade', index=True)
    employee_id = fields.Many2one('hr.employee', string='Candidate', required=True, index=True)
    attempt_number = fields.Integer(string='Attempt #', default=1)

    start_time = fields.Datetime(string='Start Timestamp', default=fields.Datetime.now, required=True)
    deadline_time = fields.Datetime(string='Expiry Deadline', compute='_compute_deadline_time', store=True)
    submit_time = fields.Datetime(string='Submission Timestamp')

    question_ids = fields.Many2many('lms.question.pool', string='Delivered Exam Questions')
    answer_ids = fields.One2many('lms.attempt.answer', 'attempt_id', string='Recorded Answers')

    score_percentage = fields.Float(string='Score Achieved (%)', default=0.0, readonly=True)
    is_passed = fields.Boolean(string='Passed', default=False, readonly=True)

    state = fields.Selection([
        ('in_progress', 'Exam In Progress (Timer Running)'),
        ('graded', 'Graded & Submitted'),
        ('timed_out', 'Auto-Submitted (Time Expired)'),
        ('disqualified', 'Disqualified (Integrity Violation)'),
    ], string='Status', default='in_progress', readonly=True, index=True)

    # FR-LMS-016..018 & FR-LMS-024..026 Fields
    integrity_acknowledged = fields.Boolean(string='Integrity Rules Acknowledged', default=False)
    disclaimer_text = fields.Text(related='assessment_id.disclaimer_text', readonly=True)
    instructions_html = fields.Html(related='assessment_id.instructions_html', readonly=True)
    enforce_integrity_controls = fields.Boolean(related='assessment_id.enforce_integrity_controls', readonly=True)
    show_pre_score = fields.Boolean(related='assessment_id.show_pre_score', readonly=True)
    objective_breakdown = fields.Text(string='Score by Learning Objective', readonly=True)

    violation_type = fields.Selection([
        ('tab_switch', 'Browser Tab Switched'),
        ('window_blur', 'Window Minimized / Focus Lost'),
        ('copy_attempt', 'Copy / Cut / Print / Screenshot Attempt'),
        ('right_click', 'Context Menu / Inspect Violation'),
        ('navigation_leave', 'Navigated Away / Back Button'),
    ], string='Violation Type', readonly=True)
    violation_timestamp = fields.Datetime(string='Violation Timestamp', readonly=True)
    violation_question_id = fields.Many2one('lms.question.pool', string='Question Reached', readonly=True)
    violation_device = fields.Char(string='Device / User Agent', readonly=True)

    reinstated = fields.Boolean(string='Reinstated by PPDD / HR', default=False, readonly=True)
    reinstated_by = fields.Many2one('res.users', string='Reinstated / Decided By', readonly=True)
    reinstated_at = fields.Datetime(string='Decision Timestamp', readonly=True)
    reinstate_justification = fields.Text(string='HR Decision Notes / Justification')
    appeal_comment = fields.Text(string='Learner Explanation / Appeal Comment')
    appeal_submitted = fields.Boolean(string='Appeal Already Submitted', default=False, readonly=True)
    course_reset_triggered = fields.Boolean(string='Exhausted Attempts triggered Course Restart', default=False, readonly=True)
    hr_decision = fields.Selection([
        ('pending', 'Pending HR Review'),
        ('reinstated', 'Reinstated (Retake Untaken Questions)'),
        ('confirmed_disqualified', 'Disqualification Confirmed (Disqualified Course)'),
    ], string='HR Disqualification Decision', default='pending', tracking=True)
    reset_archived = fields.Boolean(string='Superseded by Disqualification Reset', default=False)

    def write(self, vals):
        if not self.env.su and not self.env.context.get('lms_attempt_workflow'):
            edited = set(vals.keys()) - {'message_follower_ids', 'activity_ids'}
            if edited:
                for rec in self:
                    if rec.state in ('graded', 'timed_out'):
                        raise UserError(_("Finalized exam attempts (%s) are locked and cannot be modified.") % rec.state)
                    if rec.state == 'disqualified':
                        allowed = set()
                        if rec.hr_decision == 'pending':
                            if not rec.appeal_submitted:
                                allowed.add('appeal_comment')
                            if self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid') or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager'):
                                allowed.add('reinstate_justification')
                        if edited - allowed:
                            raise UserError(_("Disqualified exam attempts are locked except for pending appeal/HR review notes."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            for rec in self:
                if rec.state != 'in_progress':
                    raise UserError(_("Finalized or disqualified exam attempts cannot be deleted."))
        return super().unlink()

    def action_acknowledge_integrity(self):
        for rec in self:
            vals = {'integrity_acknowledged': True}
            if rec.state == 'in_progress' and not rec.integrity_acknowledged:
                vals['start_time'] = fields.Datetime.now()
            rec.sudo().write(vals)

    def action_submit_appeal(self):
        """Allow disqualified learner to submit a single explanation comment to HR / Reviewers."""
        for rec in self:
            if rec.state != 'disqualified':
                raise UserError(_("Appeals can only be submitted on disqualified attempts."))
            if rec.hr_decision != 'pending':
                raise UserError(_("HR has already recorded a decision on this disqualified attempt."))
            if rec.appeal_submitted:
                raise UserError(_(
                    "An explanation has already been submitted for this disqualified attempt. Only one submission is allowed while HR reviews your case."
                ))
            if not rec.appeal_comment or not rec.appeal_comment.strip():
                raise ValidationError(_("Please enter an explanation comment before submitting your appeal."))
            rec.sudo().write({'appeal_submitted': True})
            hr_grp = self.env.ref('bunna_kms_lms.group_kms_lms_kmlid', raise_if_not_found=False)
            mgr_grp = self.env.ref('bunna_kms_lms.group_kms_lms_manager', raise_if_not_found=False)
            reviewers = (rec.assessment_id.course_id.reviewer_id | (hr_grp.user_ids if hr_grp else self.env['res.users']) | (mgr_grp.user_ids if mgr_grp else self.env['res.users']))
            rec.enrollment_id.sudo().message_post(
                body=_("LEARNER DISQUALIFICATION APPEAL (%s on '%s'): %s") % (
                    rec.employee_id.name, rec.assessment_id.name, rec.appeal_comment
                )
            )
            self.env['kms.lms.audit.log'].notify_users(
                rec.enrollment_id, reviewers,
                subject=_("Disqualification Appeal Submitted: %s") % rec.employee_id.name,
                message_text=_("%s explained their disqualification on '%s': %s") % (
                    rec.employee_id.name, rec.assessment_id.name, rec.appeal_comment
                ),
                toast_type='warning',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'bunna_lms_learning_dashboard',
            'name': _('Learning Hub & Leaderboard'),
        }

    def action_record_violation(self, violation_type='tab_switch', question_id=False, device_info=''):
        """FR-LMS-024..026: Immediately disqualify attempt on integrity breach, log evidence, notify PPDD, and count against limit."""
        for rec in self:
            if rec.state != 'in_progress' or rec.assessment_id.is_section_quiz:
                continue
            now = fields.Datetime.now()
            rec.sudo().write({
                'state': 'disqualified',
                'score_percentage': 0.0,
                'is_passed': False,
                'submit_time': now,
                'violation_type': violation_type or 'tab_switch',
                'violation_timestamp': now,
                'violation_question_id': question_id or False,
                'violation_device': (device_info or '')[:200],
            })
            self.env['kms.lms.audit.log'].log_event(
                action='exam_violation',
                subsystem='lms_exam',
                res_model='lms.assessment.attempt',
                res_id=rec.id,
                document_name=rec.assessment_id.name,
                company_id=rec.company_id.id,
                details=f"DISQUALIFIED ({violation_type}) by {rec.employee_id.name}. Question={question_id or 'N/A'}. Device={device_info or 'Web'}",
            )
            enrollment = rec.enrollment_id.sudo()
            enrollment.message_post(body=_(
                "INTEGRITY VIOLATION: Attempt #%d by %s on '%s' was DISQUALIFIED (%s)."
            ) % (rec.attempt_number, rec.employee_id.name, rec.assessment_id.name, violation_type))

            # Count against attempt limit
            effective_max = 1 if rec.assessment_role == 'pre' else rec.assessment_id.max_attempts
            done_attempts = rec.assessment_id.attempt_ids.filtered(
                lambda a: a.employee_id.id == rec.employee_id.id and a.state in ('graded', 'timed_out', 'disqualified') and not a.reinstated and not a.reset_archived
            )
            if rec.assessment_role == 'post' and len(done_attempts) >= effective_max:
                enrollment.write({'attempt_exhausted': True})

            reviewer = rec.assessment_id.course_id.reviewer_id
            if reviewer:
                enrollment.activity_schedule(
                    'mail.mail_activity_data_todo',
                    summary=_('Integrity Violation Review: %s') % rec.employee_id.name,
                    note=_("Disqualified attempt #%d on '%s' (%s). Review or reinstate if accidental.") % (
                        rec.attempt_number, rec.assessment_id.name, violation_type
                    ),
                    user_id=reviewer.id,
                )

    def action_reinstate_attempt(self):
        """FR-LMS-026: Allow PPDD/KMLID/Manager to reinstate a disqualified attempt with mandatory justification."""
        is_priv = (
            self.env.is_admin()
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        )
        if not is_priv:
            raise UserError(_("Access Denied: Only PPDD / KMLID / LMS Administrators can reinstate a disqualified attempt."))
        for rec in self:
            if rec.state != 'disqualified':
                raise UserError(_("Only Disqualified attempts can be reinstated."))
            if not rec.reinstate_justification or not rec.reinstate_justification.strip():
                raise ValidationError(_("Validation Error: Enter a written Reinstatement Justification before reinstating this attempt."))
            rec.sudo().write({
                'reinstated': True,
                'hr_decision': 'reinstated',
                'reinstated_by': self.env.user.id,
                'reinstated_at': fields.Datetime.now(),
            })
            enr = rec.enrollment_id.sudo()
            still_exhausted = any(
                len(a.attempt_ids.filtered(
                    lambda att: att.enrollment_id.id == enr.id and att.state in ('graded', 'timed_out', 'disqualified') and not att.reinstated and not att.reset_archived
                )) >= a.max_attempts
                and not a._is_passed_for_enrollment(enr)
                for a in enr.course_id.assessment_ids.filtered(lambda a: a.assessment_role == 'post')
            )
            enr.write({'attempt_exhausted': still_exhausted})
            rec.enrollment_id.sudo().message_post(body=_(
                "DISQUALIFIED ATTEMPT REINSTATED: Attempt #%d for %s reinstated by %s. Justification: %s"
            ) % (rec.attempt_number, rec.employee_id.name, self.env.user.name, rec.reinstate_justification))
            self.env['kms.lms.audit.log'].notify_users(
                enr, [rec.employee_id.user_id],
                subject=_("Assessment Reinstated: %s") % rec.assessment_id.name,
                message_text=_("HR reinstated your disqualified attempt on '%s'. You may retake it now with fresh unseen questions.") % rec.assessment_id.name,
                toast_type='success',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='exam_reinstate', subsystem='lms_exam', res_model='lms.assessment.attempt',
                res_id=rec.id, document_name=rec.assessment_id.name, company_id=rec.company_id.id,
                details=f"Attempt #{rec.attempt_number} reinstated by {self.env.user.name}: {rec.reinstate_justification}",
            )

    def action_confirm_disqualification(self):
        """LMS #4: HR confirms cheating disqualification -> locks course enrollment as Disqualified Course."""
        is_priv = (
            self.env.is_admin()
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        )
        if not is_priv:
            raise UserError(_("Access Denied: Only HR / KMLID / LMS Administrators can confirm disqualification."))
        for rec in self:
            if rec.state != 'disqualified':
                raise UserError(_("Only Disqualified attempts can be confirmed."))
            rec.sudo().write({
                'reinstated': False,
                'hr_decision': 'confirmed_disqualified',
                'reinstated_by': self.env.user.id,
                'reinstated_at': fields.Datetime.now(),
            })
            enr = rec.enrollment_id.sudo()
            enr.attempt_ids.sudo().write({'reset_archived': True})
            enr.write({
                'state': 'disqualified',
                'progress_percentage': 0.0,
                'current_lesson_id': False,
                'completed_lesson_ids': [(5, 0, 0)],
                'last_video_seconds': 0,
                'max_watched_seconds': 0,
                'total_watch_seconds': 0,
                'pre_assessment_passed': False,
                'post_assessment_passed': False,
                'pre_assessment_score': 0.0,
                'post_assessment_score': 0.0,
                'attempt_exhausted': False,
                'completion_date': False,
            })
            enr.message_post(body=_(
                "DISQUALIFICATION CONFIRMED BY HR (%s): Course '%s' for %s has been marked as 'Disqualified Course' due to confirmed integrity violation."
            ) % (self.env.user.name, enr.course_id.name, rec.employee_id.name))
            self.env['kms.lms.audit.log'].notify_users(
                enr, [rec.employee_id.user_id],
                subject=_("Disqualified Course: %s") % enr.course_id.name,
                message_text=_("HR confirmed the integrity disqualification on '%s'. Your course status is now Disqualified Course.") % enr.course_id.name,
                toast_type='danger',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='exam_violation', subsystem='lms_exam', res_model='lms.assessment.attempt',
                res_id=rec.id, document_name=rec.assessment_id.name, company_id=rec.company_id.id,
                details=f"Disqualification confirmed by {self.env.user.name}; enrollment #{enr.id} marked as Disqualified Course.",
            )

    @api.depends('start_time', 'assessment_id.time_limit_minutes')
    def _compute_deadline_time(self):
        for rec in self:
            if rec.start_time and rec.assessment_id.time_limit_minutes:
                rec.deadline_time = rec.start_time + datetime.timedelta(minutes=rec.assessment_id.time_limit_minutes)
            else:
                rec.deadline_time = False

    def action_submit_answers(self, timed_out=False):
        """Automated grading and certificate/escalation trigger."""
        for rec in self:
            if rec.state in ('graded', 'timed_out', 'disqualified'):
                if timed_out:
                    continue
                raise UserError(_("This assessment attempt has already been closed or submitted."))

            now = fields.Datetime.now()
            is_expired = bool(rec.deadline_time and now > rec.deadline_time)
            final_state = 'timed_out' if (timed_out or is_expired) else 'graded'

            # Calculate score overall + by learning objective (supports single, boolean, multi)
            total_points = sum(rec.question_ids.mapped('points')) or 1.0
            earned_points = 0.0
            obj_stats = {}

            for q in rec.sudo().question_ids:
                cand_ans = rec.sudo().answer_ids.filtered(lambda a: a.question_id.id == q.id)
                correct_opts = q.sudo().option_ids.filtered(lambda o: o.is_correct)
                chosen_opts = cand_ans.mapped('selected_option_ids') | cand_ans.mapped('selected_option_id')
                obj_key = (q.learning_objective or _('General')).strip()
                bucket = obj_stats.setdefault(obj_key, [0.0, 0.0])
                bucket[1] += (q.points or 1.0)
                if set(correct_opts.ids) == set(chosen_opts.ids) and len(chosen_opts) > 0:
                    earned_points += q.points
                    bucket[0] += (q.points or 1.0)

            obj_lines = [f"{k}: {v[0]:.1f}/{v[1]:.1f} ({round(v[0] / (v[1] or 1.0) * 100.0, 1)}%)" for k, v in obj_stats.items()]
            pct = round((earned_points / total_points) * 100.0, 2)
            # Pre-assessment & Section Quizzes never fail (submitted = passed)
            passed = True if (rec.assessment_id.is_section_quiz or rec.assessment_id.assessment_role == 'pre') else (pct >= rec.assessment_id.passing_score_percentage)

            rec.sudo().write({
                'submit_time': now,
                'score_percentage': pct,
                'is_passed': passed,
                'objective_breakdown': '\n'.join(obj_lines),
                'state': final_state,
            })

            self.env['kms.lms.audit.log'].log_event(
                action='exam_submit',
                subsystem='lms_exam',
                res_model='lms.assessment.attempt',
                res_id=rec.id,
                document_name=rec.assessment_id.name,
                company_id=rec.company_id.id,
                details=f"Exam {final_state}. Score: {pct:.2f}%. Passed: {passed}."
            )

            enrollment = rec.enrollment_id.sudo()
            if rec.assessment_id.is_section_quiz:
                vals = {}
                if enrollment.state == 'enrolled':
                    vals['state'] = 'in_progress'
                if rec.assessment_id.prerequisite_lesson_id:
                    ordered_lessons = enrollment.course_id.lesson_ids.sorted(lambda l: (l.sequence, l.id))
                    gate_lesson = rec.assessment_id.prerequisite_lesson_id
                    next_uncompleted = ordered_lessons.filtered(
                        lambda l: l not in enrollment.completed_lesson_ids and (l.sequence, l.id) > (gate_lesson.sequence, gate_lesson.id)
                    ) or ordered_lessons.filtered(lambda l: l not in enrollment.completed_lesson_ids)
                    if next_uncompleted:
                        vals['current_lesson_id'] = next_uncompleted[0].id
                if vals:
                    enrollment.write(vals)
                enrollment._finalize_course_completion()
            elif rec.assessment_id.assessment_role == 'pre':
                course_pre_exams = enrollment.course_id.assessment_ids.filtered(
                    lambda a: a.assessment_role == 'pre' and not a.prerequisite_lesson_id
                )
                pre_done = all(a._is_submitted_for_enrollment(enrollment) for a in course_pre_exams) if course_pre_exams else True
                vals = {'pre_assessment_passed': pre_done}
                if enrollment.state == 'enrolled':
                    vals['state'] = 'in_progress'
                if not rec.assessment_id.prerequisite_lesson_id or not course_pre_exams:
                    vals['pre_assessment_score'] = pct
                enrollment.write(vals)
            elif passed:
                all_post = enrollment.course_id.assessment_ids.filtered(lambda a: a.assessment_role == 'post')
                all_post_passed = all(a._is_passed_for_enrollment(enrollment) for a in all_post) if all_post else True
                vals = {
                    'post_assessment_passed': all_post_passed,
                    'post_assessment_score': pct,
                }
                if len(enrollment.completed_lesson_ids) >= len(enrollment.course_id.lesson_ids):
                    vals['progress_percentage'] = 100.0
                if rec.assessment_id.prerequisite_lesson_id:
                    ordered_lessons = enrollment.course_id.lesson_ids.sorted(lambda l: (l.sequence, l.id))
                    gate_lesson = rec.assessment_id.prerequisite_lesson_id
                    next_uncompleted = ordered_lessons.filtered(
                        lambda l: l not in enrollment.completed_lesson_ids and (l.sequence, l.id) > (gate_lesson.sequence, gate_lesson.id)
                    ) or ordered_lessons.filtered(lambda l: l not in enrollment.completed_lesson_ids)
                    if next_uncompleted:
                        vals['current_lesson_id'] = next_uncompleted[0].id
                enrollment.write(vals)
                # FR-LMS-028: Final completion & certificate require all modules, all post quizzes, and feedback when enabled
                enrollment._finalize_course_completion()
            else:
                done_attempts = rec.assessment_id.attempt_ids.filtered(
                    lambda a: a.employee_id.id == rec.employee_id.id and a.state in ('graded', 'timed_out', 'disqualified') and not a.reinstated and not a.reset_archived
                )
                if len(done_attempts) >= rec.assessment_id.max_attempts:
                    rec.sudo().write({'course_reset_triggered': True})
                    # Archive non-pre attempts so pre-assessment stays completed with its first result
                    enrollment.attempt_ids.filtered(lambda a: a.assessment_role != 'pre').sudo().write({'reset_archived': True})
                    course_video_ids = enrollment.course_id.lesson_ids.mapped('video_asset_id').ids
                    if course_video_ids and rec.employee_id.user_id:
                        self.env['lms.video.watch.progress'].sudo().search([
                            ('video_asset_id', 'in', course_video_ids),
                            ('user_id', '=', rec.employee_id.user_id.id),
                        ]).write({'last_seconds': 0.0, 'max_watched_seconds': 0.0})
                    enrollment.write({
                        'state': 'enrolled',
                        'progress_percentage': 0.0,
                        'current_lesson_id': False,
                        'completed_lesson_ids': [(5, 0, 0)],
                        'last_video_seconds': 0,
                        'max_watched_seconds': 0,
                        'total_watch_seconds': 0,
                        'post_assessment_passed': False,
                        'post_assessment_score': 0.0,
                        'attempt_exhausted': False,
                        'completion_date': False,
                    })
                    enrollment.message_post(body=_(
                        "ATTEMPTS EXHAUSTED — COURSE RESET TO NOT TAKEN: %s failed all %d attempts on '%s' (Latest Score: %.2f%%). "
                        "Course reset to 'Not Started' for a fresh restart while preserving the first Pre-Assessment result (%.1f%%)."
                    ) % (
                        rec.employee_id.name,
                        rec.assessment_id.max_attempts,
                        rec.assessment_id.name,
                        pct,
                        enrollment.pre_assessment_score or 0.0,
                    ))
                    self.env['kms.lms.audit.log'].notify_users(
                        enrollment, [rec.employee_id.user_id],
                        subject=_("Course Restart Required: %s") % enrollment.course_id.name,
                        message_text=_(
                            "All %d attempts on '%s' were used without reaching the passing mark (%.1f%%). "
                            "Your course '%s' has been reset to Not Taken so you can restart fresh (your original Pre-Assessment result is preserved)."
                        ) % (rec.assessment_id.max_attempts, rec.assessment_id.name, rec.assessment_id.passing_score_percentage, enrollment.course_id.name),
                        toast_type='warning',
                    )
                    reviewer = rec.assessment_id.course_id.reviewer_id
                    if reviewer:
                        enrollment.activity_schedule(
                            'mail.mail_activity_data_todo',
                            summary=_('Exam Attempts Exhausted (Course Reset): %s') % rec.employee_id.name,
                            note=_("Employee %s exhausted %d attempts on '%s'; course reset to Not Started (pre-assessment preserved).") % (
                                rec.employee_id.name, rec.assessment_id.max_attempts, rec.assessment_id.name
                            ),
                            user_id=reviewer.id,
                        )
                else:
                    enrollment.write({'post_assessment_score': pct})

    @api.model
    def _cron_auto_submit_expired_attempts(self):
        """Scheduled job: automatically grades and closes any in-progress exam past its deadline."""
        now = fields.Datetime.now()
        expired = self.search([
            ('state', '=', 'in_progress'),
            ('deadline_time', '<', now),
        ])
        for attempt in expired:
            has_answers = any(
                ans.selected_option_id or ans.selected_option_ids
                for ans in attempt.sudo().answer_ids
            )
            if (
                attempt.assessment_role == 'pre'
                and attempt.enforce_integrity_controls
                and not attempt.integrity_acknowledged
                and not has_answers
            ):
                attempt.sudo().write({'state': 'timed_out', 'reset_archived': True, 'submit_time': now})
                continue
            attempt.action_submit_answers(timed_out=True)

    def _check_attempt_access(self, write_required=False):
        """Ensure only the candidate (or privileged LMS staff for read) can access/update this attempt."""
        self.ensure_one()
        is_priv = (
            self.env.is_admin()
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or (not write_required and self.env.user.has_group('bunna_kms_lms.group_kms_lms_auditor'))
        )
        is_owner = bool(self.employee_id.user_id and self.employee_id.user_id.id == self.env.user.id)
        if not (is_owner or is_priv):
            raise UserError(_("Access Denied: You do not have permission to access this assessment attempt."))

    def get_exam_workspace_data(self):
        """Return rules, countdown timer, and ordered questions/options for the OWL Exam Runner."""
        self._check_attempt_access(write_required=False)
        rec = self.sudo()
        now = fields.Datetime.now()

        if rec.state == 'in_progress' and rec.deadline_time and now > rec.deadline_time:
            has_answers = any(ans.selected_option_id or ans.selected_option_ids for ans in rec.answer_ids)
            if not rec.integrity_acknowledged and not has_answers:
                rec.write({'start_time': now})
            else:
                rec.action_submit_answers(timed_out=True)

        remaining_seconds = 0
        if rec.state == 'in_progress' and rec.deadline_time:
            remaining_seconds = max(0, int((rec.deadline_time - fields.Datetime.now()).total_seconds()))

        hide_question_results = bool(rec.assessment_role == 'pre' or rec.assessment_id.is_section_quiz)
        show_question_results = bool(
            rec.state in ('graded', 'timed_out')
            and not hide_question_results
            and rec.is_passed
        )
        hide_pre_score = rec.assessment_role == 'pre' and not rec.show_pre_score

        questions = []
        for idx, ans in enumerate(rec.answer_ids.sorted(lambda a: a.id), start=1):
            q = ans.question_id
            opts = [{
                'id': opt.id,
                'option_text': opt.option_text or '',
            } for opt in q.option_ids.sorted(lambda o: (o.sequence, o.id))]

            if q.question_type == 'multi':
                selected_ids = ans.selected_option_ids.ids
            elif ans.selected_option_id:
                selected_ids = [ans.selected_option_id.id]
            else:
                selected_ids = []

            q_payload = {
                'index': idx,
                'answer_id': ans.id,
                'question_id': q.id,
                'question_text': q.question_text or '',
                'question_type': q.question_type,
                'learning_objective': q.learning_objective or '',
                'points': q.points or 1.0,
                'options': opts,
                'selected_option_ids': selected_ids,
                'answered': bool(selected_ids),
            }
            if show_question_results:
                q_payload.update({
                    'candidate_answer_summary': ans.candidate_answer_summary or _('Not Answered'),
                    'correct_answer_summary': ans.correct_answer_summary or '',
                    'answer_status': ans.answer_status or 'unanswered',
                    'answer_explanation': ans.answer_explanation or '',
                })
            questions.append(q_payload)

        effective_max = 1 if (rec.assessment_id.is_section_quiz or rec.assessment_role == 'pre') else (rec.assessment_id.max_attempts or 1)
        if rec.course_reset_triggered:
            attempts_used = effective_max
            attempts_remaining = 0
        else:
            done_attempts = rec.assessment_id.attempt_ids.filtered(
                lambda a: a.employee_id.id == rec.employee_id.id
                and a.state in ('graded', 'timed_out', 'disqualified')
                and not a.reinstated
                and not a.reset_archived
            )
            attempts_used = len(done_attempts)
            attempts_remaining = max(0, effective_max - attempts_used)

        post_fail_action = False
        if rec.assessment_role == 'post' and rec.state in ('graded', 'timed_out') and not rec.is_passed:
            post_fail_action = 'restart_course' if (rec.course_reset_triggered or attempts_remaining == 0) else 'retake'

        return {
            'id': rec.id,
            'assessment_id': rec.assessment_id.id,
            'assessment_name': rec.assessment_id.name,
            'assessment_role': rec.assessment_role,
            'prerequisite_lesson_name': rec.prerequisite_lesson_id.name if rec.prerequisite_lesson_id else '',
            'course_id': rec.assessment_id.course_id.id,
            'course_name': rec.assessment_id.course_id.name,
            'enrollment_id': rec.enrollment_id.id,
            'enrollment_state': rec.enrollment_id.state if rec.enrollment_id else '',
            'feedback_required': bool(rec.assessment_id.course_id.feedback_required),
            'feedback_submitted': bool(rec.enrollment_id.feedback_submitted) if rec.enrollment_id else False,
            'employee_name': rec.employee_id.name,
            'attempt_number': rec.attempt_number,
            'max_attempts': effective_max,
            'attempts_used': attempts_used,
            'attempts_remaining': attempts_remaining,
            'post_fail_action': post_fail_action,
            'course_reset_triggered': bool(rec.course_reset_triggered),
            'state': rec.state,
            'is_section_quiz': bool(rec.assessment_id.is_section_quiz),
            'enforce_integrity_controls': False if rec.assessment_id.is_section_quiz else bool(rec.enforce_integrity_controls),
            'require_fullscreen': False if rec.assessment_id.is_section_quiz else bool(rec.assessment_id.require_fullscreen),
            'integrity_acknowledged': True if rec.assessment_id.is_section_quiz else bool(rec.integrity_acknowledged),
            'disclaimer_text': '' if rec.assessment_id.is_section_quiz else (rec.disclaimer_text or ''),
            'instructions_html': '' if rec.assessment_id.is_section_quiz else (rec.instructions_html or ''),
            'time_limit_minutes': rec.assessment_id.time_limit_minutes or 0,
            'remaining_seconds': remaining_seconds,
            'passing_score_percentage': 0.0 if hide_question_results else (rec.assessment_id.passing_score_percentage or 0.0),
            'show_question_results': show_question_results,
            'show_pre_score': bool(rec.show_pre_score),
            'hide_score': hide_pre_score,
            'score_percentage': 0.0 if hide_pre_score else round(rec.score_percentage or 0.0, 2),
            'is_passed': bool(rec.is_passed),
            'objective_breakdown': '' if hide_pre_score else (rec.objective_breakdown or ''),
            'violation_type': dict(rec._fields['violation_type'].selection).get(rec.violation_type, '') if rec.violation_type else '',
            'violation_timestamp': fields.Datetime.to_string(rec.violation_timestamp) if rec.violation_timestamp else '',
            'appeal_comment': rec.appeal_comment or '',
            'appeal_submitted': bool(rec.appeal_submitted or (rec.appeal_comment or '').strip()),
            'hr_decision': rec.hr_decision or 'pending',
            'questions': questions,
        }

    def action_save_player_answer(self, answer_id, option_ids):
        """Persist a single/boolean/multi answer selection immediately from the OWL Exam Runner."""
        self._check_attempt_access(write_required=True)
        rec = self.sudo()
        if rec.state != 'in_progress':
            raise UserError(_("This assessment attempt has already been submitted or closed."))
        if not rec.assessment_id.is_section_quiz and rec.enforce_integrity_controls and not rec.integrity_acknowledged:
            raise UserError(_("Please acknowledge the assessment rules first."))

        ans = rec.answer_ids.filtered(lambda a: a.id == int(answer_id))[:1]
        if not ans:
            raise UserError(_("Question line does not belong to this assessment attempt."))

        valid_opt_ids = set(ans.question_id.option_ids.ids)
        clean_ids = [int(oid) for oid in (option_ids or []) if int(oid) in valid_opt_ids]

        if ans.question_type == 'multi':
            ans.write({'selected_option_ids': [(6, 0, clean_ids)], 'selected_option_id': False})
        else:
            ans.write({'selected_option_id': clean_ids[0] if clean_ids else False, 'selected_option_ids': [(5, 0, 0)]})
        return {'ok': True, 'selected_option_ids': clean_ids}

    def action_submit_player_appeal(self, comment):
        """Save disqualification appeal explanation once, notify reviewers, and return Learning Dashboard action."""
        self._check_attempt_access(write_required=True)
        rec = self.sudo()
        if rec.state != 'disqualified':
            raise UserError(_("Appeals can only be submitted on disqualified attempts."))
        if rec.hr_decision != 'pending':
            raise UserError(_("HR has already recorded a decision on this disqualified attempt."))
        if rec.appeal_submitted or (rec.appeal_comment or '').strip():
            raise UserError(_(
                "An explanation has already been submitted for this disqualified attempt. Only one submission is allowed while HR reviews your case."
            ))
        clean = (comment or '').strip()
        if not clean:
            raise ValidationError(_("Please enter an explanation comment before submitting your appeal."))
        rec.write({'appeal_comment': clean})
        return self.action_submit_appeal()

    def action_back_to_course(self):
        """Return learner from completed quiz review directly to the Course Player (and inline feedback if pending)."""
        self.ensure_one()
        enr = self.enrollment_id
        return enr.action_open_player_ui()


class LmsAttemptAnswer(models.Model):
    _name = 'lms.attempt.answer'
    _description = 'Attempt Answer Line'

    attempt_id = fields.Many2one('lms.assessment.attempt', string='Attempt', required=True, ondelete='cascade')
    attempt_state = fields.Selection(related='attempt_id.state', readonly=True)
    question_id = fields.Many2one('lms.question.pool', string='Question', required=True)
    question_type = fields.Selection(related='question_id.question_type', readonly=True)
    selected_option_id = fields.Many2one('lms.question.option', string='Selected Option (Single)')
    selected_option_ids = fields.Many2many('lms.question.option', 'lms_attempt_answer_opt_rel', 'answer_id', 'option_id', string='Selected Choices (Multi)')

    candidate_answer_summary = fields.Char(string='Your Answer', compute='_compute_answer_review')
    correct_answer_summary = fields.Char(string='Correct Answer', compute='_compute_answer_review')
    answer_status = fields.Selection([
        ('correct', 'Correct'),
        ('wrong', 'Wrong'),
        ('unanswered', 'Not Answered'),
    ], string='Result', compute='_compute_answer_review')
    answer_explanation = fields.Text(string='Answer Explanation', compute='_compute_answer_review')

    @api.depends(
        'attempt_id.state',
        'attempt_id.is_passed',
        'question_id',
        'question_id.option_ids.is_correct',
        'question_id.option_ids.option_text',
        'question_id.answer_explanation',
        'selected_option_id',
        'selected_option_ids',
    )
    def _compute_answer_review(self):
        for rec in self:
            if (
                rec.attempt_id.state == 'in_progress'
                or not rec.question_id
                or rec.attempt_id.assessment_role == 'pre'
                or rec.attempt_id.assessment_id.is_section_quiz
                or not rec.attempt_id.is_passed
            ):
                rec.candidate_answer_summary = False
                rec.correct_answer_summary = False
                rec.answer_status = False
                rec.answer_explanation = False
                continue

            chosen_opts = rec.selected_option_ids | rec.selected_option_id
            correct_opts = rec.question_id.sudo().option_ids.filtered(lambda o: o.is_correct)

            rec.candidate_answer_summary = (
                ', '.join(chosen_opts.mapped('option_text')) if chosen_opts else _('Not Answered')
            )
            rec.correct_answer_summary = ', '.join(correct_opts.mapped('option_text')) or _('Not Configured')
            if not chosen_opts:
                rec.answer_status = 'unanswered'
            elif set(chosen_opts.ids) == set(correct_opts.ids):
                rec.answer_status = 'correct'
            else:
                rec.answer_status = 'wrong'
            rec.answer_explanation = rec.question_id.sudo().answer_explanation or False
