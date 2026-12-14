# -*- coding: utf-8 -*-
import datetime
import random
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError


class LmsQuestionPool(models.Model):
    """
    FR-LMS-012: Question Pools for Randomized Assessment Generation
    """
    _name = 'lms.question.pool'
    _description = 'LMS Assessment Question Pool'
    _order = 'category_id, sequence'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    course_id = fields.Many2one('lms.course', string='Course', ondelete='cascade', index=True)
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

    @api.constrains('option_ids')
    def _check_options(self):
        for rec in self:
            if len(rec.option_ids) < 2:
                raise ValidationError(_("Validation Error: Each question must have at least 2 answer choices."))
            if not any(rec.option_ids.mapped('is_correct')):
                raise ValidationError(_("Validation Error: Each question must have at least one marked correct answer."))


class LmsQuestionOption(models.Model):
    _name = 'lms.question.option'
    _description = 'Question Option Choice'
    _order = 'sequence, id'

    question_id = fields.Many2one('lms.question.pool', string='Question', required=True, ondelete='cascade')
    sequence = fields.Integer(string='Order', default=10)
    option_text = fields.Char(string='Choice Text', required=True)
    is_correct = fields.Boolean(string='Correct Choice', default=False, groups='bunna_kms_lms.group_kms_lms_content_owner')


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
    course_id = fields.Many2one('lms.course', string='Course', required=True, ondelete='cascade')
    assessment_role = fields.Selection([
        ('post', 'Post-Training Final Assessment'),
        ('pre', 'Pre-Training Baseline / Diagnostic'),
    ], string='Assessment Stage', default='post', required=True, tracking=True)
    prerequisite_lesson_id = fields.Many2one(
        'lms.lesson',
        string='Prerequisite Chapter',
        domain="[('course_id', '=', course_id)]",
        ondelete='set null',
        help='Leave empty for Course Start (Pre) or Course Completion (Post). '
             'Select a Chapter to gate entry into that chapter (Pre) or enforce passing immediately after completing that chapter (Post).',
    )

    time_limit_minutes = fields.Integer(
        string='Time Limit (Minutes)',
        default=lambda self: self.env.company.lms_default_exam_duration or 30,
        required=True,
        help='Strict countdown limit; auto-submits on expiry.'
    )
    passing_score_percentage = fields.Float(
        string='Passing Mark (%)',
        default=lambda self: self.env.company.lms_default_pass_score or 75.0,
        required=True
    )
    max_attempts = fields.Integer(
        string='Maximum Allowed Attempts',
        default=lambda self: self.env.company.lms_default_max_attempts or 3,
        required=True,
        help='Upon exhausting attempts without passing, employee is flagged to Governance/HR.'
    )

    randomize_questions = fields.Boolean(string='Randomize Questions from Course Bank', default=True)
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

    def _effective_question_pool(self):
        self.ensure_one()
        return self.question_pool_ids or self.course_id.question_ids

    @api.constrains('sample_size', 'question_pool_ids', 'course_id')
    def _check_pool_size(self):
        for rec in self:
            if rec.sample_size <= 0:
                raise ValidationError(_("Validation Error: Sample size must be greater than zero."))
            pool = rec._effective_question_pool()
            if pool and rec.sample_size > len(pool):
                raise ValidationError(_("Validation Error: Question delivery sample size (%d) cannot exceed total available course questions (%d).") % (
                    rec.sample_size, len(pool)
                ))

    @api.constrains('course_id', 'name', 'assessment_role', 'prerequisite_lesson_id', 'passing_score_percentage', 'max_attempts')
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
            siblings = rec.course_id.assessment_ids.filtered(lambda a: a.id != rec.id)
            norm_name = (rec.name or '').strip().lower()
            if norm_name and any((s.name or '').strip().lower() == norm_name for s in siblings):
                raise ValidationError(_(
                    "Duplicate Quiz Blocked: Quiz '%s' is already configured on course '%s'."
                ) % (rec.name, rec.course_id.name))
            same_slot = siblings.filtered(
                lambda s: s.assessment_role == rec.assessment_role
                and s.prerequisite_lesson_id.id == rec.prerequisite_lesson_id.id
            )
            if same_slot:
                scope_label = rec.prerequisite_lesson_id.name if rec.prerequisite_lesson_id else _('Entire Course')
                role_label = dict(rec._fields['assessment_role'].selection).get(rec.assessment_role, rec.assessment_role)
                raise ValidationError(_(
                    "Duplicate Quiz Gate Blocked: Course '%s' already has a '%s' quiz for '%s' ('%s')."
                ) % (rec.course_id.name, role_label, scope_label, same_slot[0].name))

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
        """Return True if gate requirement is satisfied (Pre = submitted; Post = passed)."""
        self.ensure_one()
        if self.assessment_role == 'pre':
            return self._is_submitted_for_enrollment(enrollment)
        return bool(self.sudo().attempt_ids.filtered(
            lambda a: a.enrollment_id.id == enrollment.id
            and not a.reinstated
            and not a.reset_archived
            and a.is_passed
        ))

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

        enrollment._check_learning_path_prerequisite()

        # Resume or expire in-progress attempt
        in_progress = self.sudo().attempt_ids.filtered(
            lambda a: a.employee_id.id == emp.id and a.state == 'in_progress' and not a.reset_archived
        )[:1]
        if in_progress:
            if in_progress.deadline_time and fields.Datetime.now() > in_progress.deadline_time:
                in_progress.action_submit_answers(timed_out=True)
            else:
                return {
                    'type': 'ir.actions.act_window',
                    'res_model': 'lms.assessment.attempt',
                    'res_id': in_progress.id,
                    'view_mode': 'form',
                    'target': 'current',
                }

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
        effective_max = 1 if self.assessment_role == 'pre' else self.max_attempts
        prior_attempts = self.sudo().attempt_ids.filtered(
            lambda a: a.employee_id.id == emp.id
            and a.state in ('graded', 'timed_out', 'disqualified')
            and not a.reinstated
            and not a.reset_archived
        )
        if any(prior_attempts.mapped('is_passed')):
            raise UserError(_("You have already passed this assessment successfully."))
        if self.assessment_role == 'pre' and prior_attempts:
            raise UserError(_("Pre-Assessment Policy: Only a single baseline attempt is permitted."))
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

        return {
            'type': 'ir.actions.act_window',
            'res_model': 'lms.assessment.attempt',
            'res_id': new_attempt.id,
            'view_mode': 'form',
            'target': 'current',
        }


class LmsAssessmentAttempt(models.Model):
    """
    Candidate individual attempt execution, answer recording, server-side timer enforcement,
    auto-grading (single/boolean/multi), escalation, and certificate triggering.
    """
    _name = 'lms.assessment.attempt'
    _description = 'Candidate Assessment Attempt'
    _order = 'start_time desc'

    company_id = fields.Many2one('res.company', related='assessment_id.company_id', store=True, index=True)
    assessment_id = fields.Many2one('lms.assessment', string='Assessment', required=True, ondelete='cascade')
    assessment_role = fields.Selection(related='assessment_id.assessment_role', store=True)
    prerequisite_lesson_id = fields.Many2one(related='assessment_id.prerequisite_lesson_id', readonly=True)
    enrollment_id = fields.Many2one('lms.enrollment', string='Enrollment Record', required=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Candidate', required=True)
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
    ], string='Status', default='in_progress', readonly=True)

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
    ], string='Violation Type', readonly=True)
    violation_timestamp = fields.Datetime(string='Violation Timestamp', readonly=True)
    violation_question_id = fields.Many2one('lms.question.pool', string='Question Reached', readonly=True)
    violation_device = fields.Char(string='Device / User Agent', readonly=True)

    reinstated = fields.Boolean(string='Reinstated by PPDD / HR', default=False, readonly=True)
    reinstated_by = fields.Many2one('res.users', string='Reinstated / Decided By', readonly=True)
    reinstated_at = fields.Datetime(string='Decision Timestamp', readonly=True)
    reinstate_justification = fields.Text(string='HR Decision Notes / Justification')
    appeal_comment = fields.Text(string='Learner Explanation / Appeal Comment')
    hr_decision = fields.Selection([
        ('pending', 'Pending HR Review'),
        ('reinstated', 'Reinstated (Retake Untaken Questions)'),
        ('confirmed_disqualified', 'Disqualification Confirmed (Course Reset)'),
    ], string='HR Disqualification Decision', default='pending', tracking=True)
    reset_archived = fields.Boolean(string='Superseded by Disqualification Reset', default=False)

    def action_acknowledge_integrity(self):
        for rec in self:
            rec.sudo().write({'integrity_acknowledged': True})

    def action_submit_appeal(self):
        """Allow disqualified learner to submit an explanation comment to HR / Reviewers."""
        for rec in self:
            if rec.state != 'disqualified':
                raise UserError(_("Appeals can only be submitted on disqualified attempts."))
            if not rec.appeal_comment or not rec.appeal_comment.strip():
                raise ValidationError(_("Please enter an explanation comment before submitting your appeal."))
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

    def action_record_violation(self, violation_type='tab_switch', question_id=False, device_info=''):
        """FR-LMS-024..026: Immediately disqualify attempt on integrity breach, log evidence, notify PPDD, and count against limit."""
        for rec in self:
            if rec.state != 'in_progress':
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
        """LMS #4: HR confirms cheating disqualification -> resets learner's entire course enrollment to Not Started."""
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
                'state': 'enrolled',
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
                "DISQUALIFICATION CONFIRMED BY HR (%s): Course '%s' for %s has been reset to 'Not Started' due to confirmed integrity violation."
            ) % (self.env.user.name, enr.course_id.name, rec.employee_id.name))
            self.env['kms.lms.audit.log'].notify_users(
                enr, [rec.employee_id.user_id],
                subject=_("Disqualification Confirmed — Course Reset: %s") % enr.course_id.name,
                message_text=_("HR confirmed the integrity disqualification on '%s'. Your course status has been reset to Not Started and must be retaken from the beginning.") % enr.course_id.name,
                toast_type='danger',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='exam_violation', subsystem='lms_exam', res_model='lms.assessment.attempt',
                res_id=rec.id, document_name=rec.assessment_id.name, company_id=rec.company_id.id,
                details=f"Disqualification confirmed by {self.env.user.name}; enrollment #{enr.id} reset to Not Started.",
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
            # Pre-assessment is baseline-only (never fail/pass gate)
            passed = True if rec.assessment_id.assessment_role == 'pre' else (pct >= rec.assessment_id.passing_score_percentage)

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
            if rec.assessment_id.assessment_role == 'pre':
                course_pre_exams = enrollment.course_id.assessment_ids.filtered(
                    lambda a: a.assessment_role == 'pre' and not a.prerequisite_lesson_id
                )
                pre_done = all(a._is_submitted_for_enrollment(enrollment) for a in course_pre_exams) if course_pre_exams else True
                vals = {'pre_assessment_passed': pre_done}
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
                    enrollment.write({'attempt_exhausted': True})
                    enrollment.message_post(body=_(
                        "ATTEMPT LIMIT EXHAUSTED: Employee %s has failed all %d attempts on '%s' (Latest Score: %.2f%%). Flagged for HR/Governance review."
                    ) % (rec.employee_id.name, rec.assessment_id.max_attempts, rec.assessment_id.name, pct))
                    reviewer = rec.assessment_id.course_id.reviewer_id
                    if reviewer:
                        enrollment.activity_schedule(
                            'mail.mail_activity_data_todo',
                            summary=_('Exam Attempts Exhausted: %s') % rec.employee_id.name,
                            note=_("Employee %s exhausted %d attempts on '%s'.") % (
                                rec.employee_id.name, rec.assessment_id.max_attempts, rec.assessment_id.name
                            ),
                            user_id=reviewer.id,
                        )

    @api.model
    def _cron_auto_submit_expired_attempts(self):
        """Scheduled job: automatically grades and closes any in-progress exam past its deadline."""
        now = fields.Datetime.now()
        expired = self.search([
            ('state', '=', 'in_progress'),
            ('deadline_time', '<', now),
        ])
        for attempt in expired:
            attempt.action_submit_answers(timed_out=True)

    def action_back_to_course(self):
        """Return learner from completed quiz review directly to Feedback (if passed & pending) or Enrollment."""
        self.ensure_one()
        enr = self.enrollment_id
        if enr.state == 'pending_feedback' or (
            enr.post_assessment_passed and not enr.feedback_submitted and len(enr.completed_lesson_ids) >= len(enr.course_id.lesson_ids)
        ):
            return enr.action_open_feedback_form()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Course Player & Progress'),
            'res_model': 'lms.enrollment',
            'res_id': enr.id,
            'view_mode': 'form',
            'target': 'current',
        }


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
        'question_id',
        'question_id.option_ids.is_correct',
        'question_id.option_ids.option_text',
        'question_id.answer_explanation',
        'selected_option_id',
        'selected_option_ids',
    )
    def _compute_answer_review(self):
        for rec in self:
            if rec.attempt_id.state == 'in_progress' or not rec.question_id:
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
