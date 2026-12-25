# -*- coding: utf-8 -*-
import datetime
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError, AccessError
from odoo.tools import html2plaintext


MENTORING_TYPE_SELECTION = [
    ('technical', 'Technical (Competency / IDP Gap - 6m)'),
    ('developmental', 'Developmental / Career Growth (9-12m)'),
    ('new_joiner', 'New-Joiner & New-Role Integration (3-6m)'),
    ('peer', 'Peer Mentoring (Flexible)'),
    ('reverse', 'Reverse Mentoring (Digital Tools - 3-6m)'),
    ('group', 'Group Mentoring (3-5 Mentees)'),
    ('one_on_one', 'One-on-One Mentoring (Legacy)'),
    ('mentoring_circle', 'Mentoring Circle (Legacy)'),
]


class HrEmployeeMentoring(models.Model):
    _inherit = 'hr.employee'

    mentoring_orientation_done = fields.Boolean(string='Mentoring Orientation Completed', default=True)


class KmsMentoringProgram(models.Model):
    """
    FR-KMS-032, FR-KMS-033 (Configurable Program Structure):
    Allows KM/HR/L&D Administrators to define and adjust mentoring program types,
    durations, capacity limits, eligibility criteria, meeting cadences, and evaluation templates
    without code changes.
    """
    _name = 'kms.mentoring.program'
    _description = 'Configurable Mentoring Program Definition'
    _order = 'sequence, name'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Program Name', required=True)
    code = fields.Char(string='Program Code', required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    mentoring_type = fields.Selection(MENTORING_TYPE_SELECTION, string='Mentoring Type', required=True, default='one_on_one')
    delivery_format = fields.Selection([
        ('virtual', 'Virtual / Online'),
        ('in_person', 'In-Person'),
        ('hybrid', 'Hybrid (Virtual & In-Person)'),
    ], string='Default Delivery Format', default='hybrid', required=True)

    duration_months = fields.Integer(string='Standard Duration (Months)', default=6, required=True)
    meeting_frequency = fields.Selection([
        ('weekly', 'Weekly'),
        ('biweekly', 'Bi-Weekly'),
        ('monthly', 'Monthly'),
        ('as_needed', 'Milestone-Based / As Needed'),
    ], string='Expected Meeting Cadence', default='biweekly', required=True)
    session_duration_minutes = fields.Integer(string='Target Session Length (Minutes)', default=60)
    mentor_capacity = fields.Integer(string='Max Concurrent Active Mentees per Mentor', default=3, help='0 = unlimited')
    min_mentor_experience_years = fields.Integer(string='Min. Mentor Domain Experience (Years)', default=3)

    eligibility_criteria = fields.Text(string='Eligibility Criteria (Mentor & Mentee)')
    enforce_outside_reporting_line = fields.Boolean(string='Enforce Outside-Reporting-Line Rule', default=True)
    require_orientation = fields.Boolean(string='Require Mentor Orientation Completion', default=True)
    check_disciplinary_sanctions = fields.Boolean(string='Block Mentors With Active Disciplinary Sanctions', default=True)
    review_checkpoints = fields.Text(string='Periodic Review Checkpoints / Milestones')
    eval_question_ids = fields.One2many('kms.mentoring.eval.question', 'program_id', string='Evaluation Questionnaire Template')
    assignment_count = fields.Integer(string='Engagements Count', compute='_compute_assignment_count')

    def _compute_assignment_count(self):
        for rec in self:
            rec.assignment_count = self.env['kms.mentoring.assignment'].search_count([('program_id', '=', rec.id)])

    @api.constrains('duration_months', 'session_duration_minutes', 'mentor_capacity', 'min_mentor_experience_years')
    def _check_program_configuration(self):
        for rec in self:
            if rec.duration_months <= 0:
                raise ValidationError(_("Validation Error: Standard Duration (Months) must be greater than 0."))
            if rec.session_duration_minutes <= 0 or rec.session_duration_minutes > 480:
                raise ValidationError(_("Validation Error: Target Session Length (Minutes) must be between 1 and 480."))
            if rec.mentor_capacity < 0:
                raise ValidationError(_("Validation Error: Max Concurrent Active Mentees cannot be negative."))
            if rec.min_mentor_experience_years < 0:
                raise ValidationError(_("Validation Error: Minimum Mentor Domain Experience cannot be negative."))


class KmsMentoringEvalQuestion(models.Model):
    _name = 'kms.mentoring.eval.question'
    _description = 'Mentoring Program Evaluation Question'
    _order = 'sequence, id'

    program_id = fields.Many2one('kms.mentoring.program', string='Mentoring Program', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    question = fields.Char(string='Evaluation Prompt / Criterion', required=True)
    question_type = fields.Selection([
        ('rating', '1-5 Competency / Satisfaction Rating'),
        ('text', 'Qualitative Feedback'),
        ('yes_no', 'Yes / No'),
    ], string='Response Format', default='rating', required=True)
    required = fields.Boolean(default=True)

    @api.constrains('question')
    def _check_question_non_empty(self):
        for rec in self:
            if not (rec.question or '').strip():
                raise ValidationError(_("Validation Error: Evaluation Prompt / Criterion cannot be blank."))


class KmsMentoringAssignment(models.Model):
    """
    FR-KMS-030, FR-KMS-033: Mentoring & Knowledge Transfer Tracking between experienced and developing staff.
    Supports configurable program rules, group mentees, session tracking, and structured evaluations.
    """
    _name = 'kms.mentoring.assignment'
    _description = 'Staff Mentoring & Knowledge Transfer Assignment'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'kms.explicit.convertible.mixin']
    _order = 'start_date desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Mentoring Reference Code', copy=False, default=lambda self: _('New'))
    program_id = fields.Many2one('kms.mentoring.program', string='Mentoring Program', tracking=True)
    mentoring_type = fields.Selection(MENTORING_TYPE_SELECTION, string='Mentoring Type', default='technical', required=True, tracking=True)
    purpose = fields.Selection([
        ('technical_gap', 'Close 2–3 Level Technical Competency Gap (IDP)'),
        ('expertise_transfer', 'Transfer Institutional Expertise (Retirement / Role Change)'),
        ('succession_career', 'Succession Planning & Career Growth'),
        ('confidence_values', 'Build Confidence, Judgment & Professional Values'),
    ], string='Mentoring Purpose', default='technical_gap', required=True, tracking=True)
    initiator_source = fields.Selection([
        ('idp', 'IDP Development Need (PPDD / KMLID)'),
        ('mentee_request', 'Mentee Request'),
        ('psd_proposal', 'PSD Proposal (High-Priority Gap)'),
        ('retirement_transfer', 'Approaching Retirement / Role Change'),
    ], string='Initiation Trigger', default='idp', required=True, tracking=True)
    delivery_format = fields.Selection([
        ('virtual', 'Virtual / Online'),
        ('in_person', 'In-Person'),
        ('hybrid', 'Hybrid'),
    ], string='Delivery Format', default='hybrid', tracking=True)

    mentor_id = fields.Many2one('hr.employee', string='Senior Mentor / SME', required=True, tracking=True)
    mentee_id = fields.Many2one('hr.employee', string='Primary Mentee', required=True, tracking=True)
    line_manager_id = fields.Many2one('hr.employee', string='Mentee Line Manager', compute='_compute_line_manager', store=True, readonly=False)
    additional_mentee_ids = fields.Many2many('hr.employee', 'kms_mentoring_group_mentee_rel', 'assignment_id', 'employee_id', string='Additional Group / Circle Mentees')
    department_id = fields.Many2one('hr.department', string='Department / Unit', related='mentee_id.department_id', store=True)
    mentor_profile_id = fields.Many2one('kms.mentor.profile', string='Mentor Profile', ondelete='set null')
    competency_name = fields.Char(string='Target Competency Name')
    mentee_competency_level = fields.Integer(string='Mentee Level at Request', default=0)
    mentor_competency_level = fields.Integer(string='Mentor Level', default=0)

    # Stage 1 (Match & Eligibility)
    invitation_sent = fields.Boolean(string='Invitation Sent', default=False, tracking=True, copy=False)
    mentor_accepted = fields.Boolean(string='Mentor Accepted Match', default=False, tracking=True)
    mentee_accepted = fields.Boolean(string='Mentee Accepted Match', default=False, tracking=True)
    ppdd_eligibility_confirmed = fields.Boolean(string='PPDD Manual Eligibility Override', default=False, help='Confirm eligibility manually when Competency integration is unavailable.')
    target_competency_id = fields.Many2one('kms.expert.skill', string='Linked Competency / IDP Skill')
    rematch_requested = fields.Boolean(string='Change / Re-Match Requested', default=False, tracking=True)
    rematch_reason = fields.Text(string='Re-Match Request Notes (Blame-Free)')
    mentor_decline_reason = fields.Text(string='Mentor Decline Reason', tracking=True, readonly=True)

    start_date = fields.Date(string='Commencement Date', default=fields.Date.context_today, required=True)
    target_end_date = fields.Date(string='Target Completion Date', required=True)
    exit_target_date = fields.Date(string='Mentor Exit / Retirement Date', help='When mentor is retiring or transferring, milestones are scheduled ahead of exit.')
    actual_end_date = fields.Date(string='Actual Completion Date')

    # Stage 2 (Contract)
    contract_goals = fields.Html(string='Agreed Goals (Linked to IDP)')
    contract_ground_rules = fields.Text(string='Ground Rules & Confidentiality Terms', default='Mentoring is strictly mentee-led, confidential, and excluded from performance appraisal.')
    contract_confidentiality_agreed = fields.Boolean(string='Confidentiality & Non-Appraisal Acknowledged', default=False)
    contract_schedule = fields.Char(string='Agreed Meeting Cadence', default='Minimum once per month (1-2 hours)')
    contract_signed_date = fields.Date(string='Contract Agreed Date', readonly=True)

    transfer_goals = fields.Html(string='Knowledge Transfer Objectives & Milestones', required=True)
    midpoint_review_date = fields.Date(string='Mid-Point Review Date')
    midpoint_summary = fields.Text(string='Mid-Point Summary Shared with Line Manager & PPDD')
    final_evaluation = fields.Html(string='Final Review Summary & Learning Confirmation')
    closure_feedback_mentor = fields.Text(string='Mentor Final Reflection / Feedback')
    closure_feedback_mentee = fields.Text(string='Mentee Final Reflection / Feedback')
    continuation_plan = fields.Selection([
        ('closed', 'Conclude Relationship Formally'),
        ('informal', 'Continue Informally'),
        ('extend', 'Extend Engagement / Open New Phase'),
    ], string='Post-Closure Continuation', default='closed')
    reassessment_requested = fields.Boolean(string='Competency Reassessment / IDP Update Triggered', default=False, readonly=True)

    # FR-KMS-042 Knowledge Output Linkage
    related_document_ids = fields.Many2many('kms.document', 'kms_mentor_doc_rel', 'assign_id', 'doc_id', string='Linked Governed SOPs / Policies')
    related_library_ids = fields.Many2many('kms.digital.library', 'kms_mentor_lib_rel', 'assign_id', 'lib_id', string='Linked Digital Library Materials')
    related_cop_ids = fields.Many2many('kms.cop', 'kms_mentor_cop_rel', 'assign_id', 'cop_id', string='Linked Communities of Practice')
    related_course_ids = fields.Many2many('lms.course', 'kms_mentor_course_rel', 'assign_id', 'course_id', string='Linked LMS Courses')

    attachment_file = fields.Binary(string='Mentoring Plan / Evaluation Document (base64)', attachment=False)
    attachment_filename = fields.Char(string='Document Filename')

    state = fields.Selection([
        ('draft', 'Stage 1: Match & Mutual Consent'),
        ('contract', 'Stage 2: Contracting'),
        ('active', 'Stage 3: Meet & Practice'),
        ('under_review', 'Stage 4: Mid-Point Review'),
        ('completed', 'Stage 5: Closed & Completed'),
        ('terminated', 'Early Termination / Re-Matched')
    ], string='Mentoring Stage', default='draft', tracking=True)

    progress_percentage = fields.Float(string='Milestone Completion (%)', default=0.0, tracking=True)
    task_ids = fields.One2many('kms.mentoring.task', 'assignment_id', string='Mentoring Tasks & Action Plan')
    session_ids = fields.One2many('kms.mentoring.session', 'assignment_id', string='Mentoring Meetings Log')
    session_count = fields.Integer(string='Sessions Logged', compute='_compute_session_count')
    eval_response_ids = fields.One2many('kms.mentoring.eval.response', 'assignment_id', string='Structured Evaluation Responses')
    last_session_alert_sent = fields.Boolean(default=False, copy=False)
    is_current_mentor = fields.Boolean(compute='_compute_participant_roles')
    is_current_mentee = fields.Boolean(compute='_compute_participant_roles')
    is_hr_km_manager = fields.Boolean(compute='_compute_participant_roles')

    @api.depends('mentor_id', 'mentee_id', 'additional_mentee_ids')
    @api.depends_context('uid')
    def _compute_participant_roles(self):
        uid = self.env.user.id
        is_mgr = bool(
            self.env.su
            or self.env.user._is_superuser()
            or self.env.user.has_group('base.group_system')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        )
        for rec in self:
            rec_s = rec.sudo()
            rec.is_current_mentor = bool(rec_s.mentor_id and rec_s.mentor_id.user_id and rec_s.mentor_id.user_id.id == uid)
            mentee_uids = set()
            if rec_s.mentee_id and rec_s.mentee_id.user_id:
                mentee_uids.add(rec_s.mentee_id.user_id.id)
            mentee_uids.update(rec_s.additional_mentee_ids.mapped('user_id').ids)
            rec.is_current_mentee = uid in mentee_uids
            rec.is_hr_km_manager = is_mgr

    @api.depends('mentee_id.parent_id')
    def _compute_line_manager(self):
        for rec in self:
            if rec.mentee_id and rec.mentee_id.parent_id and not rec.line_manager_id:
                rec.line_manager_id = rec.mentee_id.parent_id

    def _compute_session_count(self):
        for rec in self:
            rec.session_count = len(rec.session_ids)

    @api.onchange('program_id', 'start_date')
    def _onchange_program_defaults(self):
        for rec in self:
            if rec.program_id:
                rec.mentoring_type = rec.program_id.mentoring_type
                rec.delivery_format = rec.program_id.delivery_format
                if rec.start_date and rec.program_id.duration_months:
                    rec.target_end_date = rec.start_date + datetime.timedelta(days=int(rec.program_id.duration_months * 30.4))

    @api.constrains(
        'start_date', 'target_end_date', 'exit_target_date',
        'actual_end_date', 'midpoint_review_date', 'progress_percentage',
        'mentee_competency_level', 'mentor_competency_level',
        'initiator_source', 'state',
    )
    def _check_timeline_and_metrics(self):
        for rec in self:
            if rec.start_date and rec.target_end_date and rec.target_end_date < rec.start_date:
                raise ValidationError(_("Date Validation Error: Target Completion Date cannot be earlier than Commencement Date."))
            if rec.start_date and rec.actual_end_date and rec.actual_end_date < rec.start_date:
                raise ValidationError(_("Date Validation Error: Actual Completion Date cannot be earlier than Commencement Date."))
            if rec.start_date and rec.midpoint_review_date and rec.midpoint_review_date < rec.start_date:
                raise ValidationError(_("Date Validation Error: Mid-Point Review Date cannot be earlier than Commencement Date."))
            if rec.target_end_date and rec.midpoint_review_date and rec.midpoint_review_date > rec.target_end_date:
                raise ValidationError(_("Date Validation Error: Mid-Point Review Date cannot be later than Target Completion Date."))
            if rec.exit_target_date and rec.start_date and rec.exit_target_date < rec.start_date:
                raise ValidationError(_("Date Validation Error: Mentor Exit / Retirement Date cannot be earlier than Commencement Date."))
            if rec.initiator_source == 'retirement_transfer' and rec.state in ('contract', 'active', 'under_review', 'completed') and not rec.exit_target_date:
                raise ValidationError(_("Validation Error: Mentor Exit / Retirement Date is required when Initiation Trigger is 'Approaching Retirement / Role Change'."))
            if rec.progress_percentage < 0.0 or rec.progress_percentage > 100.0:
                raise ValidationError(_("Validation Error: Milestone Completion (%) must be between 0% and 100%."))
            if rec.mentee_competency_level < 0 or rec.mentor_competency_level < 0:
                raise ValidationError(_("Validation Error: Competency proficiency levels cannot be negative."))

    @api.constrains('mentor_id', 'mentee_id', 'additional_mentee_ids', 'program_id')
    def _check_distinct_and_reporting_line(self):
        """FR-KMS-037: Mentor and Mentee must be distinct and outside each other's reporting line."""
        for rec in self:
            rec_s = rec.sudo()
            if rec_s.mentor_id == rec_s.mentee_id or rec_s.mentor_id in rec_s.additional_mentee_ids:
                raise ValidationError(_("Validation Error: Mentor and Mentee cannot be the same employee."))
            if rec_s.mentee_id and rec_s.mentee_id in rec_s.additional_mentee_ids:
                raise ValidationError(_("Validation Error: Primary Mentee cannot also be added in Additional Group / Circle Mentees."))
            enforce_line = rec_s.program_id.enforce_outside_reporting_line if rec_s.program_id else True
            if enforce_line and rec_s.mentor_id:
                all_mentees = rec_s.mentee_id | rec_s.additional_mentee_ids
                for mentee in all_mentees:
                    mgr = mentee.parent_id
                    seen = set()
                    while mgr and mgr.id not in seen:
                        seen.add(mgr.id)
                        if mgr == rec_s.mentor_id:
                            raise ValidationError(_(
                                "Reporting-Line Rule Violation (FR-KMS-037): Mentor '%s' is inside Mentee '%s' reporting line. Mentors must not oversee the mentee's appraisal or pay."
                            ) % (rec_s.mentor_id.name, mentee.name))
                        mgr = mgr.parent_id
                    if mentee.department_id and mentee.department_id.manager_id == rec_s.mentor_id:
                        raise ValidationError(_(
                            "Reporting-Line Rule Violation: Mentor '%s' is the Department Head / Immediate Director of Mentee '%s'."
                        ) % (rec_s.mentor_id.name, mentee.name))

    @api.constrains('state', 'mentor_id', 'mentoring_type', 'additional_mentee_ids', 'program_id')
    def _check_mentor_eligibility_and_capacity(self):
        """FR-KMS-034, FR-KMS-036: Type-specific capacity limits, active sanctions check & group size (3-5)."""
        today = fields.Date.context_today(self)
        for rec in self:
            rec_s = rec.sudo()
            if rec_s.mentoring_type in ('group', 'mentoring_circle') and rec_s.state in ('contract', 'active', 'under_review'):
                group_count = 1 + len(rec_s.additional_mentee_ids)
                if group_count < 3 or group_count > 5:
                    raise ValidationError(_("Group Mentoring Standard (FR-KMS-034): Group mentoring pairs must have 3 to 5 total mentees (currently %d).") % group_count)

            if rec_s.state in ('contract', 'active'):
                # Orientation & active disciplinary sanction checks
                req_orient = rec_s.program_id.require_orientation if rec_s.program_id else True
                if req_orient and not rec_s.ppdd_eligibility_confirmed and not rec_s.mentor_id.mentoring_orientation_done:
                    raise ValidationError(_("Mentor Eligibility Error: %s has not completed mentoring orientation (or enable PPDD manual override).") % rec_s.mentor_id.name)
                chk_disc = rec_s.program_id.check_disciplinary_sanctions if rec_s.program_id else True
                if chk_disc and 'discipline.case' in self.env:
                    active_sanction = self.env['discipline.case'].sudo().search_count([
                        ('employee_id', '=', rec_s.mentor_id.id),
                        ('active_penalty_end_date', '>=', today),
                    ])
                    if active_sanction and not rec_s.ppdd_eligibility_confirmed:
                        raise ValidationError(_("Mentor Eligibility Error (FR-KMS-036): %s has an active disciplinary sanction and cannot be confirmed as mentor.") % rec_s.mentor_id.name)

                # Type-based or program capacity limits (Technical max 3, Developmental max 2)
                cap = rec_s.program_id.mentor_capacity if rec_s.program_id else 0
                if not cap:
                    cap = 3 if rec_s.mentoring_type == 'technical' else (2 if rec_s.mentoring_type == 'developmental' else 0)
                if cap > 0:
                    active_count = self.sudo().search_count([
                        ('mentor_id', '=', rec_s.mentor_id.id),
                        ('mentoring_type', '=', rec_s.mentoring_type),
                        ('state', 'in', ('contract', 'active')),
                        ('id', '!=', rec_s.id),
                    ])
                    if active_count >= cap:
                        raise ValidationError(_(
                            "Mentor Capacity Exceeded: %s already has %s active '%s' assignments (max allowed: %s)."
                        ) % (rec_s.mentor_id.name, active_count, rec_s.mentoring_type, cap))

    def _is_participant_or_hr(self):
        self.ensure_one()
        if self.env.su or self.env.user._is_superuser() or self.env.user.has_group('base.group_system'):
            return True
        if self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager') or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid'):
            return True
        uid = self.env.user.id
        rec_s = self.sudo()
        if rec_s.mentor_id.user_id and rec_s.mentor_id.user_id.id == uid:
            return True
        if rec_s.mentee_id.user_id and rec_s.mentee_id.user_id.id == uid:
            return True
        if uid in rec_s.additional_mentee_ids.mapped('user_id').ids:
            return True
        return False

    def _is_hr_km_user(self):
        return bool(
            self.env.su
            or self.env.user._is_superuser()
            or self.env.user.has_group('base.group_system')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        )

    @staticmethod
    def _has_html_text(val):
        return bool(html2plaintext(val or '').strip())

    def write(self, vals):
        if not self.env.su and not self.env.context.get('kms_mentoring_transition'):
            system_only_fields = {
                'state', 'mentor_accepted', 'mentee_accepted', 'actual_end_date',
                'contract_signed_date', 'reassessment_requested', 'promoted_document_id',
                'mentor_decline_reason', 'last_session_alert_sent',
            }
            for rec in self:
                if rec.state in ('completed', 'terminated'):
                    raise ValidationError(_("This mentoring engagement (%s) is closed/terminated and cannot be modified.") % rec.name)
                if not rec._is_participant_or_hr():
                    raise AccessError(_("Only the assigned Mentor, Mentee, or HR/KM Managers can update this mentoring engagement."))
                if not rec._is_hr_km_user() and any(f in vals for f in system_only_fields):
                    raise AccessError(_("Workflow status fields must be updated through the workflow action buttons."))
                if (
                    'closure_feedback_mentor' in vals
                    and (vals.get('closure_feedback_mentor') or '') != (rec.closure_feedback_mentor or '')
                    and not rec.is_current_mentor
                ):
                    raise AccessError(_("Only the assigned Mentor can write in the Mentor Final Reflection / Feedback section."))
                if (
                    'closure_feedback_mentee' in vals
                    and (vals.get('closure_feedback_mentee') or '') != (rec.closure_feedback_mentee or '')
                    and not rec.is_current_mentee
                ):
                    raise AccessError(_("Only the assigned Mentee can write in the Mentee Final Reflection / Feedback section."))
                if rec.state != 'draft' and ('mentor_id' in vals or 'mentee_id' in vals):
                    raise ValidationError(_("Mentor and Primary Mentee cannot be changed after leaving Stage 1 (Match & Mutual Consent)."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            for rec in self:
                if rec.state in ('contract', 'active', 'under_review', 'completed'):
                    raise ValidationError(_("Active or Completed mentoring engagements (%s) cannot be deleted; use Early Termination / Re-Match instead.") % rec.name)
                if not rec._is_hr_km_user():
                    raise AccessError(_("Only HR / KM Administrators can delete mentoring assignments."))
        return super().unlink()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('kms.mentoring.sequence') or 'MENTOR-001'
            if vals.get('program_id') and not vals.get('mentoring_type'):
                prog = self.env['kms.mentoring.program'].browse(vals['program_id'])
                if prog.exists():
                    vals['mentoring_type'] = prog.mentoring_type
                    vals.setdefault('delivery_format', prog.delivery_format)
        records = super().create(vals_list)
        for rec in records:
            if rec.program_id and rec.program_id.eval_question_ids:
                rec.action_generate_eval_questions()
        return records

    def action_generate_eval_questions(self):
        for rec in self:
            if rec.state in ('completed', 'terminated'):
                raise ValidationError(_("Cannot modify evaluation questions on a closed or terminated mentoring engagement."))
            if not rec.program_id:
                continue
            existing_qids = rec.eval_response_ids.mapped('question_id').ids
            for q in rec.program_id.eval_question_ids:
                if q.id not in existing_qids:
                    self.env['kms.mentoring.eval.response'].sudo().create({
                        'assignment_id': rec.id,
                        'question_id': q.id,
                        'respondent_role': 'mentee',
                    })

    def action_send_invitation(self):
        """Mentee sends the mentoring invitation to the selected Mentor."""
        for rec in self:
            if rec.state != 'draft':
                raise ValidationError(_("Only Stage 1 draft requests can be sent as an invitation."))
            if not self.env.su and not rec.is_current_mentee and not rec.is_hr_km_manager:
                raise AccessError(_("Only the Primary Mentee or HR/KM Manager can send the mentoring invitation."))
            if rec.invitation_sent:
                raise ValidationError(_("Invitation has already been sent to the Mentor."))
            rec.sudo().write({'invitation_sent': True, 'mentee_accepted': True})
            mentor = rec.sudo().mentor_id
            mentee = rec.sudo().mentee_id
            rec.message_post(body=_("Mentoring invitation sent to %s by %s.") % (mentor.name, self.env.user.name))
            if mentor and mentor.user_id:
                self.env['kms.lms.audit.log'].notify_users(
                    rec, [mentor.user_id],
                    subject=_("New Mentoring Invitation from %s") % mentee.name,
                    message_text=_(
                        "%s invited you as a Mentor for competency '%s' (Your Level: %s, Mentee Level: %s). "
                        "Open the assignment to set Delivery Format, upload Mentoring Plan, and Accept or Decline."
                    ) % (mentee.name, rec.competency_name or '', rec.mentor_competency_level, rec.mentee_competency_level),
                    toast_type='info',
                )
                rec.sudo().activity_schedule(
                    'mail.mail_activity_data_todo',
                    summary=_('Accept / Review Mentoring Invitation from %s') % mentee.name,
                    note=_("Mentoring request for competency: %s") % (rec.competency_name or ''),
                    user_id=mentor.user_id.id,
                )

    def action_mentor_accept(self):
        """Mentor accepts request and is taken directly to the Tasks & Meetings workspace."""
        for rec in self:
            if rec.state != 'draft' or rec.mentor_accepted:
                raise ValidationError(_("Only pending Stage 1 mentoring requests can be accepted by the Mentor."))
            if not rec.invitation_sent:
                raise ValidationError(_("The mentee must click 'Send Invitation' before the mentor can accept."))
            if not self.env.su and (not rec.sudo().mentor_id.user_id or rec.sudo().mentor_id.user_id != self.env.user):
                raise AccessError(_("Only the assigned Mentor (%s) can accept this mentoring request.") % (rec.sudo().mentor_id.name or ''))
            rec.sudo().write({
                'mentor_accepted': True,
                'mentee_accepted': True,
                'state': 'active',
                'contract_signed_date': rec.contract_signed_date or fields.Date.context_today(rec),
            })
            rec.message_post(body=_("Mentor %s accepted the mentoring request. You can now plan tasks and log meetings.") % rec.sudo().mentor_id.name)
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.sudo().mentee_id.user_id, rec.sudo().mentor_id.user_id],
                subject=_("Mentoring Request Accepted: %s") % rec.name,
                message_text=_("Mentor %s accepted your mentoring request (%s).") % (rec.sudo().mentor_id.name, rec.name),
                toast_type='success',
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.act_window',
                'name': _('Mentoring Tasks & Meetings'),
                'res_model': 'kms.mentoring.assignment',
                'res_id': self.id,
                'view_mode': 'form',
                'target': 'current',
            }

    def action_mentor_decline(self):
        reason = (self.env.context.get('mentor_decline_reason') or '').strip()
        for rec in self:
            if rec.state != 'draft':
                raise ValidationError(_("Only Stage 1 (Match & Mutual Consent) requests can be declined."))
            if not self.env.su and (not rec.sudo().mentor_id.user_id or rec.sudo().mentor_id.user_id != self.env.user):
                raise AccessError(_("Only the assigned Mentor (%s) can decline this mentoring request.") % (rec.sudo().mentor_id.name or ''))
        if not reason:
            self.ensure_one()
            return {
                'type': 'ir.actions.act_window',
                'name': _('Decline Mentoring Request'),
                'res_model': 'kms.mentoring.decline.wizard',
                'view_mode': 'form',
                'target': 'new',
                'context': {'default_assignment_id': self.id},
            }
        for rec in self:
            rec.sudo().write({
                'state': 'terminated',
                'mentor_accepted': False,
                'actual_end_date': fields.Date.context_today(rec),
                'mentor_decline_reason': reason,
            })
            rec.message_post(body=_("Mentor %s declined the mentoring request. Reason: %s") % (rec.sudo().mentor_id.name, reason))
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.sudo().mentee_id.user_id],
                subject=_("Mentoring Request Declined: %s") % rec.name,
                message_text=_("Mentor %s declined your mentoring request (%s). Reason: %s. You may select another suggested mentor.") % (
                    rec.sudo().mentor_id.name, rec.name, reason
                ),
                toast_type='warning',
            )

    def action_mentee_accept(self):
        for rec in self:
            if rec.state != 'draft' or rec.mentee_accepted:
                raise ValidationError(_("Mentee acceptance can only be recorded in Stage 1 (Match & Mutual Consent)."))
            if not self.env.su and (not rec.sudo().mentee_id.user_id or rec.sudo().mentee_id.user_id != self.env.user):
                raise AccessError(_("Only the assigned Mentee (%s) can accept this mentoring match.") % (rec.sudo().mentee_id.name or ''))
            rec.sudo().write({'mentee_accepted': True})
            rec.message_post(body=_("Mentee %s accepted the mentoring match.") % rec.sudo().mentee_id.name)
            if rec.mentor_accepted and rec.mentee_accepted and rec.state == 'draft':
                rec.sudo().action_move_to_contract()

    def action_request_rematch(self):
        """FR-KMS-037: Either mentor or mentee may request a blame-free re-match handled by PPDD."""
        for rec in self:
            if rec.state not in ('draft', 'contract'):
                raise ValidationError(_("Re-Match can only be requested during Stage 1 (Match) or Stage 2 (Contracting)."))
            if not rec._is_participant_or_hr():
                raise AccessError(_("Only the Mentor, Mentee, or HR/KM Managers can request a re-match."))
            rec.sudo().write({'rematch_requested': True, 'mentor_accepted': False, 'mentee_accepted': False})
            rec.message_post(body=_("Blame-Free Re-Match Requested by %s. Notes: %s") % (
                self.env.user.name, rec.rematch_reason or _('Pending PPDD re-matching')
            ))

    def action_move_to_contract(self):
        """Transition Stage 1 (Match) -> Stage 2 (Contract) once both sides accept, notifying Line Manager."""
        for rec in self:
            if rec.state != 'draft':
                raise ValidationError(_("Only Stage 1 (Match & Mutual Consent) engagements can advance to Stage 2 (Contracting)."))
            if not rec._is_hr_km_user():
                raise AccessError(_("Only HR / KM Managers can confirm match advancement to Stage 2."))
            if not (rec.mentor_accepted and rec.mentee_accepted):
                raise ValidationError(_("Mutual Consent Required (FR-KMS-035): Both Mentor and Mentee must accept the match before contracting."))
            rec.sudo().write({'state': 'contract'})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.sudo().mentor_id.user_id, rec.sudo().mentee_id.user_id, rec.sudo().line_manager_id.user_id],
                subject=_("Mentoring Match Confirmed (Stage 2): %s") % rec.name,
                message_text=_("Mentoring match confirmed between %s and %s (%s). Proceed to Contracting.") % (
                    rec.sudo().mentor_id.name, rec.sudo().mentee_id.name, rec.name
                ),
                toast_type='info',
            )

    def action_start_program(self):
        """Stage 2 (Contract) -> Stage 3 (Meet): Requires agreed Mentoring Contract (FR-KMS-038)."""
        for rec in self:
            if rec.state != 'contract':
                raise ValidationError(_("Only Stage 2 (Contracting) engagements can be ratified to Stage 3 (Meet & Practice)."))
            if not rec._is_participant_or_hr():
                raise AccessError(_("Only the Mentor, Mentee, or HR/KM Managers can ratify the Mentoring Contract."))
            if (
                not rec.contract_confidentiality_agreed
                or not (rec.contract_ground_rules or '').strip()
                or not (rec.contract_schedule or '').strip()
                or not rec._has_html_text(rec.contract_goals)
                or not rec._has_html_text(rec.transfer_goals)
            ):
                raise ValidationError(_(
                    "Contract Validation Error (FR-KMS-038): Complete Contract Goals, Knowledge Transfer Objectives, Agreed Meeting Cadence, Ground Rules, and Confidentiality Acknowledgement before activating."
                ))
            if rec.initiator_source == 'retirement_transfer' and not rec.exit_target_date:
                raise ValidationError(_("Validation Error: Mentor Exit / Retirement Date is required for Approaching Retirement / Role Change mentoring."))
            rec.sudo().write({
                'state': 'active',
                'contract_signed_date': fields.Date.context_today(rec),
                'mentor_accepted': True,
                'mentee_accepted': True,
            })
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.sudo().mentor_id.user_id, rec.sudo().mentee_id.user_id],
                subject=_("Mentoring Active (Stage 3): %s") % rec.name,
                message_text=_("Mentoring Contract ratified; Stage 3 (Meet & Practice) commenced between %s and %s.") % (
                    rec.sudo().mentor_id.name, rec.sudo().mentee_id.name
                ),
                toast_type='success',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='create', subsystem='kms_mentoring', res_model='kms.mentoring.assignment',
                res_id=rec.id, document_name=rec.name, company_id=rec.company_id.id,
                details=f"Mentoring contract ratified and activated: {rec.sudo().mentor_id.name} -> {rec.sudo().mentee_id.name}",
            )

    def action_submit_for_review(self):
        for rec in self:
            if rec.state != 'active':
                raise ValidationError(_("Only Stage 3 (Meet & Practice) engagements can be submitted for Mid-Point Review."))
            if not (rec.is_current_mentor or rec._is_hr_km_user()):
                raise AccessError(_("Only the assigned Mentor or HR/KM Managers can submit for Mid-Point Review."))
            completed_sessions = rec.session_ids.filtered(lambda s: s.state == 'completed')
            progressed_tasks = rec.task_ids.filtered(lambda t: t.state in ('in_progress', 'done'))
            if not completed_sessions and not progressed_tasks:
                raise ValidationError(_(
                    "Stage 4 Readiness Validation: Complete at least one Meeting Session in 'Meetings Log' or progress/complete at least one Task in 'Tasks & Action Plan' before submitting for Mid-Point Review."
                ))
            review_date = rec.midpoint_review_date or fields.Date.context_today(rec)
            if rec.start_date and review_date < rec.start_date:
                raise ValidationError(_("Date Validation Error: Mid-Point Review Date cannot be earlier than Commencement Date."))
            rec.sudo().write({
                'state': 'under_review',
                'midpoint_review_date': review_date,
            })
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.sudo().mentor_id.user_id, rec.sudo().mentee_id.user_id, rec.sudo().line_manager_id.user_id],
                subject=_("Mentoring Mid-Point Review (Stage 4): %s") % rec.name,
                message_text=_("Stage 4: Submitted for Mid-Point Review with Mentee, Mentor, Line Manager & PPDD. Summary: %s") % (
                    rec.midpoint_summary or _('See meeting log summary.')
                ),
                toast_type='info',
            )

    def _check_explicit_conversion_access(self):
        self.ensure_one()
        if self.state not in ('active', 'under_review', 'completed'):
            raise ValidationError(_("Outputs can only be converted to an SOP/Document during or after Stage 3 (Meet & Practice)."))
        if not self._is_hr_km_user():
            raise AccessError(_("Only authorized HR / KM / L&D Administrators can convert mentoring outputs to a Knowledge Document."))
        return True

    def _prepare_explicit_conversion_defaults(self):
        self.ensure_one()
        rec_s = self.sudo()
        parts = [
            f"Knowledge captured from Mentoring {rec_s.name} ({rec_s.mentor_id.name} -> {rec_s.mentee_id.name})."
        ]
        if rec_s.midpoint_summary:
            parts.append(rec_s.midpoint_summary)
        for html_val in (rec_s.transfer_goals, rec_s.contract_goals):
            txt = self._clean_html_text(html_val)
            if txt:
                parts.append(txt)
        return {
            'document_title': f"Knowledge Transfer Guide: {rec_s.name}",
            'department_id': rec_s.department_id.id if rec_s.department_id else False,
            'company_id': (rec_s.company_id or self.env.company).id,
            'summary': "\n\n".join(parts).strip(),
            'attachment_file': rec_s.attachment_file or False,
            'attachment_filename': rec_s.attachment_filename or False,
            'source_reference': f"Mentoring Engagement: {rec_s.name}",
        }

    def _finalize_explicit_conversion(self, doc):
        self.ensure_one()
        self.with_context(kms_mentoring_transition=True).sudo().write({
            'promoted_document_id': doc.id,
            'related_document_ids': [(4, doc.id)],
        })
        self.message_post(
            body=_("Mentoring outputs converted to Explicit Draft Document '%s'.") % doc.name
        )

    def action_promote_to_knowledge_doc(self):
        """FR-KMS-042: Open Change to Explicit wizard to capture summary/attachment into a Draft KMS Document."""
        return self.action_open_convert_explicit_wizard()

    def action_complete_program(self):
        for rec in self:
            if rec.state != 'under_review':
                raise ValidationError(_("Only Stage 4 (Mid-Point Review) engagements can be closed and completed (Stage 5)."))
            if not rec._is_hr_km_user():
                raise AccessError(_("Only HR / KM Managers can close a mentoring engagement and trigger reassessment."))
            if not (rec.midpoint_summary or '').strip():
                raise ValidationError(_("Stage 4 & 5 Validation Error: Mid-Point Summary is required before closing the engagement."))
            if not rec._has_html_text(rec.final_evaluation):
                raise ValidationError(_("Stage 5 Validation Error: Final Review Summary & Learning Confirmation is required before closing."))
            if not (rec.closure_feedback_mentor or '').strip() or not (rec.closure_feedback_mentee or '').strip():
                raise ValidationError(_("Stage 5 Validation Error: Both Mentor Final Reflection and Mentee Final Reflection are required before closing."))
            unfinished_tasks = rec.task_ids.filtered(lambda t: t.state != 'done')
            if unfinished_tasks:
                raise ValidationError(_("Tasks Validation Error: All Mentoring Tasks (%d remaining) must be marked 'Done' before closing.") % len(unfinished_tasks))
            planned_sessions = rec.session_ids.filtered(lambda s: s.state == 'planned')
            if planned_sessions:
                raise ValidationError(_("Meetings Log Validation Error: Complete or Cancel all Planned meetings (%d remaining) before closing.") % len(planned_sessions))
            completed_sessions = rec.session_ids.filtered(lambda s: s.state == 'completed')
            if not completed_sessions and not rec.task_ids:
                raise ValidationError(_("Activity Validation Error: At least one completed Meeting Session or Task is required before closing the engagement."))
            for resp in rec.eval_response_ids:
                if resp.question_id.required:
                    if resp.question_type == 'rating' and not resp.rating:
                        raise ValidationError(_("Evaluation Validation Error: Please provide a rating for required question '%s'.") % resp.question_id.question)
                    if resp.question_type in ('text', 'yes_no') and not (resp.answer_text or '').strip():
                        raise ValidationError(_("Evaluation Validation Error: Please answer required question '%s'.") % resp.question_id.question)
            end_date = fields.Date.context_today(rec)
            if rec.start_date and end_date < rec.start_date:
                raise ValidationError(_("Date Validation Error: Actual Completion Date (%s) cannot be earlier than Commencement Date (%s).") % (end_date, rec.start_date))
            rec.sudo().write({
                'state': 'completed',
                'actual_end_date': end_date,
                'progress_percentage': 100.0,
                'reassessment_requested': True,
            })
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.sudo().mentor_id.user_id, rec.sudo().mentee_id.user_id, rec.sudo().line_manager_id.user_id],
                subject=_("Mentoring Completed (Stage 5): %s") % rec.name,
                message_text=_("Stage 5 Closed: Mentoring engagement '%s' completed. Competency reassessment / IDP update flagged.") % rec.name,
                toast_type='success',
            )
            company = rec.company_id or self.env.company
            pts = company.kms_points_mentoring_session
            if pts and rec.sudo().mentor_id and 'kms.lms.gamification.point' in self.env:
                self.env['kms.lms.gamification.point'].sudo().create({
                    'employee_id': rec.sudo().mentor_id.id,
                    'company_id': company.id,
                    'source_type': 'kms_mentoring',
                    'points': pts,
                    'description': f"Mentoring Engagement Completed: {rec.name}",
                    'res_model': 'kms.mentoring.assignment',
                    'res_id': rec.id,
                })
            if 'kms.lms.integration.queue' in self.env:
                self.env['kms.lms.integration.queue'].sudo().enqueue_mentoring_completion(rec)
            self.env['kms.lms.audit.log'].log_event(
                action='approve', subsystem='kms_mentoring', res_model='kms.mentoring.assignment',
                res_id=rec.id, document_name=rec.name, company_id=rec.company_id.id,
                details=f"Mentoring closed between {rec.sudo().mentor_id.name} and {rec.sudo().mentee_id.name}.",
            )

    def action_terminate_program(self):
        for rec in self:
            if rec.state not in ('draft', 'contract', 'active', 'under_review'):
                raise ValidationError(_("Only active/pending engagements can be terminated."))
            if not rec._is_hr_km_user():
                raise AccessError(_("Only HR / KM Managers can terminate a mentoring engagement."))
            rec.sudo().write({'state': 'terminated', 'actual_end_date': fields.Date.context_today(rec)})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.sudo().mentor_id.user_id, rec.sudo().mentee_id.user_id],
                subject=_("Mentoring Terminated / Re-Matched: %s") % rec.name,
                message_text=_("Mentoring engagement '%s' terminated early by %s.") % (rec.name, self.env.user.name),
                toast_type='warning',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='archive', subsystem='kms_mentoring', res_model='kms.mentoring.assignment',
                res_id=rec.id, document_name=rec.name, company_id=rec.company_id.id,
                details=f"Mentoring terminated early by {self.env.user.name}.",
            )


class KmsMentoringSession(models.Model):
    _name = 'kms.mentoring.session'
    _description = 'Mentoring Session Log'
    _order = 'session_date desc, id desc'

    assignment_id = fields.Many2one('kms.mentoring.assignment', string='Mentoring Assignment', required=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', related='assignment_id.company_id', store=True, index=True)
    session_date = fields.Datetime(string='Session Date / Time', default=fields.Datetime.now, required=True)
    duration_minutes = fields.Integer(string='Duration (Minutes)', default=60)
    delivery_format = fields.Selection([
        ('in_person', 'In-Person Meeting'),
        ('phone_call', 'Phone Call'),
        ('google_meet', 'Google Meet'),
        ('zoom', 'Zoom'),
        ('virtual', 'Other Virtual / Online'),
    ], string='Meeting Channel / Format', default='in_person', required=True)
    topic = fields.Char(string='Meeting Topic / Objective', required=True)
    agenda = fields.Text(string='Mentee Pre-Meeting Agenda (IDP Linked)')
    notes = fields.Text(string='Confidential Detailed Mentoring Log (Mentor & Mentee Only)')
    summary_notes = fields.Text(string='Non-Confidential Checkpoint Summary (Line Manager / PPDD)')
    next_actions = fields.Text(string='Agreed Actions Between Meetings')
    applied_actions = fields.Text(string='Mentee Applied Practice Log')
    logged_by_id = fields.Many2one('res.users', string='Logged By', default=lambda self: self.env.user, readonly=True)
    state = fields.Selection([
        ('planned', 'Planned'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    ], string='Status', default='planned', required=True)

    @api.constrains('session_date', 'duration_minutes', 'topic', 'assignment_id')
    def _check_session_validity(self):
        for rec in self:
            if not (rec.topic or '').strip():
                raise ValidationError(_("Validation Error: Meeting Topic / What Was Discussed cannot be blank."))
            if rec.duration_minutes <= 0 or rec.duration_minutes > 480:
                raise ValidationError(_("Validation Error: Meeting Duration (Minutes) must be between 1 and 480 minutes."))
            assign = rec.assignment_id
            if assign and rec.session_date:
                sess_dt = fields.Datetime.context_timestamp(rec, rec.session_date).date()
                if assign.start_date and sess_dt < assign.start_date:
                    raise ValidationError(_(
                        "Date Validation Error: Meeting Session Date (%s) cannot be earlier than Commencement Date (%s)."
                    ) % (sess_dt, assign.start_date))
                if assign.target_end_date and sess_dt > assign.target_end_date:
                    raise ValidationError(_(
                        "Date Validation Error: Meeting Session Date (%s) cannot be after Target Completion Date (%s)."
                    ) % (sess_dt, assign.target_end_date))

    def _check_session_permission(self):
        if self.env.su:
            return
        for rec in self:
            assign = rec.assignment_id
            if assign.state in ('draft', 'completed', 'terminated'):
                raise ValidationError(_("Meetings cannot be added or modified while the assignment is '%s'.") % dict(assign._fields['state'].selection).get(assign.state, assign.state))
            if not assign._is_participant_or_hr():
                raise AccessError(_("Only the assigned Mentor, Mentee, or HR/KM Managers can manage meeting sessions."))

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        if not self.env.su:
            recs._check_session_permission()
        return recs

    def write(self, vals):
        if not self.env.su and not self.env.context.get('kms_session_system_write'):
            self._check_session_permission()
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            self._check_session_permission()
        return super().unlink()

    def action_complete_session(self):
        for rec in self:
            if rec.state != 'planned':
                raise ValidationError(_("Only Planned meetings can be marked as Completed."))
            rec._check_session_permission()
            rec.sudo().with_context(kms_session_system_write=True).write({'state': 'completed'})
            assign = rec.assignment_id
            assign_vals = {'last_session_alert_sent': False}
            if not assign.task_ids:
                completed = len(assign.session_ids.filtered(lambda s: s.state == 'completed'))
                total = len(assign.session_ids.filtered(lambda s: s.state != 'cancelled')) or 1
                assign_vals['progress_percentage'] = round((completed / total) * 100.0, 2)
            assign.sudo().write(assign_vals)
            # Credit mentoring contribution toward Best Contributor (FR-KMS-044 / FR-REC-003)
            company = assign.company_id or self.env.company
            pts = (company.kms_points_mentoring_session or 5.0) * 0.5
            if pts and assign.sudo().mentor_id and 'kms.lms.gamification.point' in self.env:
                self.env['kms.lms.gamification.point'].sudo().create({
                    'employee_id': assign.sudo().mentor_id.id,
                    'company_id': company.id,
                    'source_type': 'kms_mentoring',
                    'points': pts,
                    'description': f"Mentoring Session Logged ({assign.name}): {rec.topic}",
                    'res_model': 'kms.mentoring.session',
                    'res_id': rec.id,
                })


class KmsMentoringEvalResponse(models.Model):
    _name = 'kms.mentoring.eval.response'
    _description = 'Mentoring Program Evaluation Response'

    assignment_id = fields.Many2one('kms.mentoring.assignment', string='Mentoring Assignment', required=True, ondelete='cascade')
    question_id = fields.Many2one('kms.mentoring.eval.question', string='Question', required=True)
    question_type = fields.Selection(related='question_id.question_type', readonly=True)
    respondent_role = fields.Selection([
        ('mentor', 'Mentor'),
        ('mentee', 'Mentee'),
        ('coordinator', 'Coordinator'),
    ], string='Respondent', default='mentee', required=True)
    rating = fields.Selection([
        ('1', '1 - Needs Improvement'),
        ('2', '2 - Fair'),
        ('3', '3 - Satisfactory'),
        ('4', '4 - Very Good'),
        ('5', '5 - Excellent'),
    ], string='Rating')
    answer_text = fields.Text(string='Response / Notes')

    @api.constrains('assignment_id', 'question_id', 'respondent_role')
    def _check_eval_response_validity(self):
        for rec in self:
            if rec.assignment_id.program_id and rec.question_id.program_id != rec.assignment_id.program_id:
                raise ValidationError(_("Validation Error: Evaluation question must belong to the selected Mentoring Program."))
            dup = self.sudo().search_count([
                ('assignment_id', '=', rec.assignment_id.id),
                ('question_id', '=', rec.question_id.id),
                ('respondent_role', '=', rec.respondent_role),
                ('id', '!=', rec.id),
            ])
            if dup:
                raise ValidationError(_("Duplicate Evaluation Response for '%s' (%s) on this assignment.") % (
                    rec.question_id.question, rec.respondent_role
                ))

    def _check_eval_permission(self):
        if self.env.su:
            return
        for rec in self:
            assign = rec.assignment_id
            if assign.state in ('draft', 'completed', 'terminated'):
                raise ValidationError(_("Evaluation responses cannot be modified while the assignment is '%s'.") % dict(assign._fields['state'].selection).get(assign.state, assign.state))
            if not assign._is_participant_or_hr():
                raise AccessError(_("Only the Mentor, Mentee, or HR/KM Managers can update evaluation responses."))

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        if not self.env.su:
            recs._check_eval_permission()
        return recs

    def write(self, vals):
        if not self.env.su:
            self._check_eval_permission()
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            self._check_eval_permission()
        return super().unlink()


class KmsMentoringTask(models.Model):
    """KMS #7: Actionable mentoring tasks created by Mentor with duration and live status updates."""
    _name = 'kms.mentoring.task'
    _description = 'Mentoring Action Task'
    _order = 'sequence, id'

    assignment_id = fields.Many2one('kms.mentoring.assignment', string='Mentoring Assignment', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Task / Deliverable', required=True)
    estimated_duration = fields.Char(string='Expected Time to Finish', default='1 Week', required=True)
    due_date = fields.Date(string='Target Due Date')
    state = fields.Selection([
        ('todo', 'To Do'),
        ('in_progress', 'In Progress'),
        ('done', 'Done'),
    ], string='Status', default='todo', required=True)
    notes = fields.Text(string='Task Instructions / Progress Notes')

    @api.constrains('name', 'estimated_duration', 'due_date', 'assignment_id')
    def _check_task_validity(self):
        for rec in self:
            if not (rec.name or '').strip():
                raise ValidationError(_("Validation Error: Task / Deliverable name cannot be blank."))
            if not (rec.estimated_duration or '').strip():
                raise ValidationError(_("Validation Error: Expected Time to Finish cannot be blank."))
            assign = rec.assignment_id
            if assign and rec.due_date:
                if assign.start_date and rec.due_date < assign.start_date:
                    raise ValidationError(_(
                        "Date Validation Error: Task Target Due Date (%s) cannot be earlier than Commencement Date (%s)."
                    ) % (rec.due_date, assign.start_date))
                if assign.target_end_date and rec.due_date > assign.target_end_date:
                    raise ValidationError(_(
                        "Date Validation Error: Task Target Due Date (%s) cannot be after Target Completion Date (%s)."
                    ) % (rec.due_date, assign.target_end_date))
                if assign.initiator_source == 'retirement_transfer' and assign.exit_target_date and rec.due_date > assign.exit_target_date:
                    raise ValidationError(_(
                        "Date Validation Error: Task Target Due Date (%s) must be scheduled on or before Mentor Exit / Retirement Date (%s)."
                    ) % (rec.due_date, assign.exit_target_date))

    def _check_task_permission(self):
        if self.env.su:
            return
        uid = self.env.user.id
        for rec in self:
            assign = rec.assignment_id
            if assign.state in ('draft', 'completed', 'terminated'):
                raise ValidationError(_("Tasks cannot be added or modified while the assignment is '%s'.") % dict(assign._fields['state'].selection).get(assign.state, assign.state))
            is_mentor = bool(assign.sudo().mentor_id.user_id and assign.sudo().mentor_id.user_id.id == uid)
            if not (is_mentor or assign._is_hr_km_user()):
                raise AccessError(_("Only the assigned Mentor or HR/KM Managers can create or update mentoring tasks."))

    def _recompute_assignment_progress(self, assignments=None):
        assignments = assignments or self.mapped('assignment_id')
        for assign in assignments:
            tasks = assign.task_ids
            if tasks:
                done = len(tasks.filtered(lambda t: t.state == 'done'))
                assign.sudo().write({'progress_percentage': round((done / len(tasks)) * 100.0, 2)})
            elif not assign.session_ids:
                assign.sudo().write({'progress_percentage': 0.0})

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        if not self.env.su:
            recs._check_task_permission()
        recs._recompute_assignment_progress()
        return recs

    def write(self, vals):
        if not self.env.su and not self.env.context.get('kms_task_system_write'):
            self._check_task_permission()
        res = super().write(vals)
        if 'state' in vals:
            self._recompute_assignment_progress()
        return res

    def unlink(self):
        if not self.env.su:
            self._check_task_permission()
        assignments = self.mapped('assignment_id')
        res = super().unlink()
        self._recompute_assignment_progress(assignments=assignments)
        return res

    def action_mark_in_progress(self):
        self._check_task_permission()
        for rec in self:
            if rec.state != 'todo':
                raise ValidationError(_("Only 'To Do' tasks can be started."))
        self.sudo().with_context(kms_task_system_write=True).write({'state': 'in_progress'})

    def action_mark_done(self):
        self._check_task_permission()
        for rec in self:
            if rec.state == 'done':
                raise ValidationError(_("Task '%s' is already Done.") % rec.name)
        self.sudo().with_context(kms_task_system_write=True).write({'state': 'done'})
        self._recompute_assignment_progress()


class KmsMentorProfile(models.Model):
    """
    KMS #7: Approved Mentor Directory & Self-Application Workflow.
    - HR / Admin adding a mentor auto-approves immediately ('approved').
    - Employees nominating/adding themselves enter 'pending' until HR / Admin approves.
    - Stores competency proficiencies synced from Competency Management or curated by HR.
    """
    _name = 'kms.mentor.profile'
    _description = 'Approved Mentor Profile'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'state asc, employee_id asc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', required=True, tracking=True,
        default=lambda self: False if self._is_mentor_admin() else self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1),
    )
    user_can_pick_employee = fields.Boolean(compute='_compute_user_can_pick_employee')
    name = fields.Char(related='employee_id.name', string='Mentor Name', store=True)
    employee_identification = fields.Char(compute='_compute_emp_profile_details', compute_sudo=True, string='Employee ID', store=True, readonly=True)
    department_id = fields.Many2one('hr.department', compute='_compute_emp_profile_details', compute_sudo=True, string='Department', store=True, readonly=True)
    operating_unit_id = fields.Many2one('operating.unit', compute='_compute_emp_profile_details', compute_sudo=True, string='Work Unit', store=True, readonly=True)
    job_id = fields.Many2one('hr.job', compute='_compute_emp_profile_details', compute_sudo=True, string='Job Position', store=True, readonly=True)
    job_category = fields.Char(compute='_compute_emp_profile_details', compute_sudo=True, string='Job Category', store=True, readonly=True)
    grade_id = fields.Many2one('employee.grade', compute='_compute_emp_profile_details', compute_sudo=True, string='Job Grade', store=True, readonly=True)
    work_email = fields.Char(compute='_compute_emp_profile_details', compute_sudo=True, string='Work Email', store=True, readonly=True)
    work_phone = fields.Char(compute='_compute_emp_profile_details', compute_sudo=True, string='Phone Number', store=True, readonly=True)
    company_experience_years = fields.Float(compute='_compute_emp_profile_details', compute_sudo=True, string='Company Experience (Years)', digits=(16, 1), store=True, readonly=True)
    previous_experience_years = fields.Float(compute='_compute_emp_profile_details', compute_sudo=True, string='Previous History (Years)', digits=(16, 1), store=True, readonly=True)
    experience_years = fields.Float(compute='_compute_emp_profile_details', compute_sudo=True, string='Total Experience (Years)', digits=(16, 1), store=True, readonly=True)
    bio = fields.Text(string='Mentoring Focus & Bio')

    state = fields.Selection([
        ('pending', 'Pending HR Acceptance'),
        ('approved', 'Approved & Active'),
        ('rejected', 'Rejected / Inactive'),
    ], string='Approval Status', default='pending', required=True, tracking=True, index=True)
    approved_by = fields.Many2one('res.users', string='Approved By', readonly=True)
    approval_date = fields.Datetime(string='Approved On', readonly=True)

    competency_line_ids = fields.One2many('kms.mentor.competency.line', 'profile_id', string='Competency Proficiency Levels')

    _unique_emp_company = models.Constraint(
        'unique(employee_id, company_id)',
        'Only one Mentor Profile can exist per employee per company.',
    )

    @api.model
    def _is_mentor_admin(self, user=None):
        user = user or self.env.user
        return bool(
            self.env.su
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
        )

    @api.model
    def _is_hr_or_admin(self, user=None):
        user = user or self.env.user
        return bool(
            self._is_mentor_admin(user)
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        )

    @api.model_create_multi
    def create(self, vals_list):
        is_admin = self._is_mentor_admin()
        is_hr = self._is_hr_or_admin()
        for vals in vals_list:
            if not is_admin:
                emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
                if emp:
                    vals['employee_id'] = emp.id
            if not is_hr:
                vals['state'] = 'pending'
            elif 'state' not in vals:
                vals['state'] = 'approved'
                vals['approved_by'] = self.env.user.id
                vals['approval_date'] = fields.Datetime.now()
        records = super().create(vals_list)
        records.action_sync_from_competency_engine()
        for rec in records:
            if rec.state == 'pending':
                hr_group = self.env.ref('bunna_kms_lms.group_kms_lms_kmlid', raise_if_not_found=False)
                mgr_group = self.env.ref('bunna_kms_lms.group_kms_lms_manager', raise_if_not_found=False)
                reviewers = (hr_group.user_ids if hr_group else self.env['res.users']) | (mgr_group.user_ids if mgr_group else self.env['res.users'])
                if reviewers:
                    self.env['kms.lms.audit.log'].notify_users(
                        rec, reviewers,
                        subject=_("New Mentor Approval Request: %s") % rec.employee_id.name,
                        message_text=_("%s applied to become a Mentor and is awaiting HR/Admin acceptance.") % rec.employee_id.name,
                        toast_type='info',
                    )
        return records

    def write(self, vals):
        if not self.env.su:
            if 'employee_id' in vals and not self._is_mentor_admin():
                raise ValidationError(_("Only Administrators can change the Mentor Employee."))
            if not self._is_hr_or_admin():
                if any(k in vals for k in ('state', 'approved_by', 'approval_date')):
                    raise ValidationError(_("Only HR / Admin / KMLID can approve or change mentor approval status."))
                emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
                for rec in self:
                    if not emp or rec.employee_id != emp:
                        raise ValidationError(_("You can only edit your own Mentor Profile."))
        return super().write(vals)

    @api.model
    def action_include_myself_as_mentor(self):
        """One-click self-application button/action for any employee to join the Mentor Profile approval queue."""
        emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if not emp:
            raise UserError(_("No active employee profile linked to your account."))
        existing = self.sudo().search([
            ('employee_id', '=', emp.id),
            ('company_id', '=', self.env.company.id),
        ], limit=1)
        if existing:
            if existing.state == 'rejected':
                existing.sudo().write({'state': 'pending'})
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'kms.mentor.profile',
                'res_id': existing.id,
                'view_mode': 'form',
                'views': [[False, 'form']],
                'target': 'current',
            }
        rec = self.create({
            'employee_id': emp.id,
            'company_id': self.env.company.id,
            'state': 'pending',
        })
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'kms.mentor.profile',
            'res_id': rec.id,
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'current',
        }

    def action_approve_mentor(self):
        if not self._is_hr_or_admin():
            raise ValidationError(_("Only HR / Admin / KMLID can approve Mentor applications."))
        for rec in self:
            if rec.state == 'approved':
                raise ValidationError(_("Mentor Profile for %s is already Approved.") % rec.employee_id.name)
            if not rec.employee_id.sudo().active:
                raise ValidationError(_("Cannot approve an inactive employee as a Mentor."))
            rec.write({
                'state': 'approved',
                'approved_by': self.env.user.id,
                'approval_date': fields.Datetime.now(),
            })
            if rec.employee_id.user_id:
                self.env['kms.lms.audit.log'].notify_users(
                    rec, [rec.employee_id.user_id],
                    subject=_("Mentor Profile Approved"),
                    message_text=_("Congratulations %s! Your Mentor Profile is now Approved & Active.") % rec.employee_id.name,
                    toast_type='success',
                )

    def action_reject_mentor(self):
        if not self._is_hr_or_admin():
            raise ValidationError(_("Only HR / Admin / KMLID can reject Mentor applications."))
        for rec in self:
            if rec.state != 'pending':
                raise ValidationError(_("Only Pending Mentor applications can be rejected."))
            rec.write({'state': 'rejected'})

    @api.depends_context('uid')
    def _compute_user_can_pick_employee(self):
        can_pick = self._is_mentor_admin()
        for rec in self:
            rec.user_can_pick_employee = can_pick

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        if 'competency_line_ids' in fields_list and defaults.get('employee_id') and not defaults.get('competency_line_ids'):
            emp = self.env['hr.employee'].sudo().browse(defaults['employee_id'])
            entries = self._get_competency_entries_for_employee(emp)
            if entries:
                defaults['competency_line_ids'] = [(0, 0, e) for e in entries]
        return defaults

    @api.depends(
        'employee_id', 'employee_id.department_id', 'employee_id.job_id',
        'employee_id.work_email', 'employee_id.work_phone', 'employee_id.mobile_phone',
    )
    def _compute_emp_profile_details(self):
        today = fields.Date.context_today(self)
        for rec in self:
            emp = rec.employee_id.sudo() if rec.employee_id else False
            if not emp or not emp.id:
                rec.employee_identification = False
                rec.department_id = False
                rec.operating_unit_id = False
                rec.job_id = False
                rec.job_category = False
                rec.grade_id = False
                rec.work_email = False
                rec.work_phone = False
                rec.company_experience_years = 0.0
                rec.previous_experience_years = 0.0
                rec.experience_years = 0.0
                continue
            emp_id = emp._origin.id if getattr(emp, '_origin', False) else emp.id
            emp = self.env['hr.employee'].sudo().browse(emp_id)

            dept = emp.department_id
            ou = (
                getattr(emp, 'default_operating_unit_id', False)
                or getattr(emp, 'operating_unit_id', False)
                or (getattr(dept, 'operating_unit_id', False) if dept else False)
            )
            job = getattr(emp, 'job_position', False) or emp.job_id
            grade = (
                getattr(emp, 'job_grade', False)
                or getattr(emp, 'grade_id', False)
                or (getattr(emp.version_id, 'job_grade', False) if emp.version_id else False)
            )
            job_cat = getattr(emp, 'job_categoryy', False) or ''
            if not job_cat and grade and getattr(grade, 'category', False):
                cat_name = (getattr(grade.category, 'category_name', False) or '').strip()
                if cat_name:
                    job_cat = 'Managerial' if 'manager' in cat_name.lower() else 'Non Managerial'
            if not job_cat and getattr(emp, 'employee_category', False):
                job_cat = getattr(emp.employee_category, 'name', False) or ''
            if not job_cat and getattr(emp, 'job_category', False):
                job_cat = getattr(emp.job_category, 'job_category', False) or getattr(emp.job_category, 'job_name', False) or ''

            email = emp.work_email or getattr(emp, 'email', False) or (emp.user_id.email if emp.user_id else '') or ''
            phone = (
                emp.work_phone
                or emp.mobile_phone
                or getattr(emp, 'phone_num', False)
                or getattr(emp, 'phone', False)
                or ''
            )

            # Company tenure
            start_dt = (
                getattr(emp, 'service_start_date', False)
                or getattr(emp, 'service_hire_date', False)
                or getattr(emp, 'first_contract_date', False)
                or getattr(emp, 'start_date', False)
            )
            if not start_dt and 'contract_ids' in emp._fields and emp.contract_ids:
                contracts = emp.contract_ids.filtered('date_start').sorted('date_start')
                if contracts:
                    start_dt = contracts[0].date_start
            end_dt = getattr(emp, 'service_termination_date', False) or today
            if start_dt and end_dt and end_dt >= start_dt:
                comp_yrs = round((end_dt - start_dt).days / 365.25, 1)
            else:
                comp_yrs = float(getattr(emp, 'service_duration_years', 0) or 0.0)

            # Previous occupation history
            prev_yrs = 0.0
            if 'previous_occupation_ids' in emp._fields and emp.previous_occupation_ids:
                for prev in emp.previous_occupation_ids.filtered(lambda p: getattr(p, 'active', True)):
                    dur = getattr(prev, 'duration_years', 0.0) or 0.0
                    if dur <= 0.0 and prev.from_date and prev.to_date and prev.to_date >= prev.from_date:
                        dur = (prev.to_date - prev.from_date).days / 365.25
                    prev_yrs += max(0.0, dur)
            prev_yrs = round(prev_yrs, 1)

            rec.employee_identification = getattr(emp, 'employee_identification', False) or ''
            rec.department_id = dept.id if dept else False
            rec.operating_unit_id = ou.id if ou else False
            rec.job_id = job.id if job else False
            rec.job_category = job_cat or False
            rec.grade_id = grade.id if grade else False
            rec.work_email = email or False
            rec.work_phone = phone or False
            rec.company_experience_years = comp_yrs
            rec.previous_experience_years = prev_yrs
            rec.experience_years = round(comp_yrs + prev_yrs, 1)

    @api.model
    def _get_competency_entries_for_employee(self, emp):
        """
        Resolve position-mapped competencies from Competency Management (`hr.job.get_required_competencies`
        / `competency.role.mapping`) enriched with the employee's actual assessed proficiency level from
        `competency.assessment.line`. Falls back to assessment lines if no position mapping exists.
        """
        if not emp:
            return []
        emp_s = emp.sudo()
        # Handle NewId in onchange gracefully
        emp_id = emp_s._origin.id if getattr(emp_s, '_origin', False) else emp_s.id
        if not emp_id:
            return []
        emp_s = self.env['hr.employee'].sudo().browse(emp_id)

        # 1. Gather assessed proficiency levels from Competency Management assessments
        assessed_approved = {}
        assessed_any = {}
        if 'competency.assessment.line' in self.env:
            lines = self.env['competency.assessment.line'].sudo().search([
                ('assessment_id.employee_id', '=', emp_s.id),
                ('current_level', '!=', False),
            ], order='id desc')
            for line in lines:
                comp = line.competency_id
                if not comp:
                    continue
                try:
                    lvl = int(float(line.current_level))
                except Exception:
                    continue
                if lvl <= 0:
                    continue
                cid = comp.id
                cname = (comp.name or '').strip()
                st = line.assessment_id.state if line.assessment_id else ''
                target_dict = assessed_approved if st in ('approved', 'locked') else assessed_any
                if cid not in target_dict or lvl > target_dict[cid][1]:
                    target_dict[cid] = (cname, lvl)
                if cid not in assessed_any or lvl > assessed_any[cid][1]:
                    assessed_any[cid] = (cname, lvl)

        def _best_assessed_level(cid, cname):
            if cid in assessed_approved:
                return assessed_approved[cid][1]
            if cid in assessed_any:
                return assessed_any[cid][1]
            cname_low = (cname or '').strip().lower()
            for source in (assessed_approved, assessed_any):
                for _k, (aname, alvl) in source.items():
                    if aname.lower() == cname_low:
                        return alvl
            return 0

        # 2. Fetch position-based competencies from employee's Job Position (or Grade fallback)
        emp_job = getattr(emp_s, 'job_position', False) or emp_s.job_id
        emp_grade = getattr(emp_s, 'grade_id', False) or getattr(emp_s, 'job_grade', False)
        grade_id = emp_grade.id if emp_grade else None

        entries = []
        seen_cids = set()
        seen_names = set()

        if emp_job and hasattr(emp_job, 'get_required_competencies'):
            try:
                req_list = emp_job.sudo().get_required_competencies(grade_id=grade_id)
            except Exception:
                req_list = []
            for item in req_list:
                cid = item.get('competency_id') or 0
                cname = (item.get('competency_name') or '').strip()
                if not cname:
                    continue
                cname_low = cname.lower()
                if (cid and cid in seen_cids) or cname_low in seen_names:
                    continue
                assessed_lvl = _best_assessed_level(cid, cname)
                if assessed_lvl > 0:
                    prof_lvl = assessed_lvl
                else:
                    try:
                        prof_lvl = int(float(item.get('required_proficiency') or 2))
                    except Exception:
                        prof_lvl = 2
                    prof_lvl = max(1, min(prof_lvl, 4))
                if cid:
                    seen_cids.add(cid)
                seen_names.add(cname_low)
                entries.append({
                    'ext_competency_id': cid,
                    'competency_name': cname,
                    'proficiency_level': prof_lvl,
                })

        # 3. Fallback: if no role mapping existed for the position, populate from assessment lines
        if not entries:
            source = assessed_approved or assessed_any
            for cid, (cname, lvl) in source.items():
                entries.append({
                    'ext_competency_id': cid,
                    'competency_name': cname,
                    'proficiency_level': lvl,
                })

        return entries

    @api.onchange('employee_id')
    def _onchange_employee_id_populate_competencies(self):
        for rec in self:
            if not rec.employee_id:
                rec.competency_line_ids = [(5, 0, 0)]
                continue
            entries = rec._get_competency_entries_for_employee(rec.employee_id)
            rec.competency_line_ids = [(5, 0, 0)] + [(0, 0, e) for e in entries]

    def action_sync_from_competency_engine(self):
        """Sync profile details, experience, position competencies, and assessed proficiency levels."""
        self.sudo()._compute_emp_profile_details()
        for rec in self:
            if not rec.employee_id:
                continue
            entries = rec._get_competency_entries_for_employee(rec.employee_id)
            for item in entries:
                cid = item['ext_competency_id']
                cname = item['competency_name']
                lvl = item['proficiency_level']
                existing = rec.competency_line_ids.filtered(
                    lambda l: (cid and l.ext_competency_id == cid)
                    or (l.competency_name or '').strip().lower() == cname.strip().lower()
                )
                if existing:
                    existing[:1].sudo().write({
                        'ext_competency_id': cid or existing[0].ext_competency_id,
                        'proficiency_level': max(existing[0].proficiency_level, lvl),
                    })
                else:
                    self.env['kms.mentor.competency.line'].sudo().create({
                        'profile_id': rec.id,
                        'ext_competency_id': cid,
                        'competency_name': cname,
                        'proficiency_level': lvl,
                    })


class KmsMentorCompetencyLine(models.Model):
    _name = 'kms.mentor.competency.line'
    _description = 'Mentor Competency Proficiency Line'

    profile_id = fields.Many2one('kms.mentor.profile', string='Mentor Profile', required=True, ondelete='cascade')
    ext_competency_id = fields.Integer(string='Competency Record ID')
    competency_name = fields.Char(string='Competency Name', required=True)
    proficiency_level = fields.Integer(string='Proficiency Level (1-4)', default=3, required=True)

    @api.constrains('proficiency_level')
    def _check_proficiency_level(self):
        for rec in self:
            if rec.proficiency_level < 1 or rec.proficiency_level > 4:
                raise ValidationError(_("Validation Error: Competency Proficiency Level must be between 1 and 4."))


class KmsMentorFinder(models.TransientModel):
    """
    KMS #7: Find a Mentor workflow.
    - Mentee can ONLY select a competency where they have an evaluated development gap
      (Current Level < Required Level in Competency Management).
    - Fetches ONLY approved Mentor Profiles whose proficiency on that competency
      is strictly higher than the mentee's current level AND not the mentee's
      immediate director (parent_id chain or department_id.manager_id).
    - Selecting a mentor creates a mentoring request and notifies the mentor.
    """
    _name = 'kms.mentor.finder'
    _description = 'Find a Competency-Matched Mentor'

    mentee_id = fields.Many2one(
        'hr.employee', string='Mentee (You)', required=True,
        default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1),
    )
    competency_key = fields.Selection(
        selection='_get_assigned_competency_selection',
        string='Competency with Gap',
        required=True,
        help='Lists only competencies from Competency Management where your evaluated level is below the required proficiency.',
    )
    suggestion_ids = fields.One2many('kms.mentor.suggestion', 'finder_id', string='Suggested Approved Mentors')
    eligible_mentor_employee_ids = fields.Many2many(
        'hr.employee', compute='_compute_eligible_mentors', store=False, string='Eligible Mentors',
    )
    selected_mentor_id = fields.Many2one(
        'hr.employee', string='Select Eligible Mentor',
        domain="[('id', 'in', eligible_mentor_employee_ids)]",
    )
    selected_mentor_department_id = fields.Many2one(
        'hr.department', related='selected_mentor_id.department_id', string='Mentor Department', readonly=True,
    )
    selected_mentor_job_id = fields.Many2one(
        'hr.job', related='selected_mentor_id.job_id', string='Mentor Job Position', readonly=True,
    )
    selected_mentor_level = fields.Integer(
        string='Mentor Proficiency Level', compute='_compute_selected_mentor_level', store=False,
    )

    @api.depends('mentee_id', 'competency_key')
    def _compute_eligible_mentors(self):
        for rec in self:
            emp_ids = set()
            if rec.mentee_id and rec.competency_key:
                assigned = rec._resolve_employee_assigned_competencies(rec.mentee_id)
                comp_info = assigned.get(rec.competency_key)
                if comp_info:
                    mentee_lvl = comp_info['level']
                    comp_ext_id = comp_info['ext_id']
                    comp_name = (comp_info['name'] or '').strip()
                    excluded_ids = list(rec._get_excluded_director_ids(rec.mentee_id))

                    # Single batch query on kms.mentor.competency.line (eliminates N+1 queries)
                    line_domain = [
                        ('profile_id.state', '=', 'approved'),
                        ('profile_id.employee_id', '!=', False),
                        ('profile_id.employee_id', 'not in', excluded_ids),
                        ('proficiency_level', '>', mentee_lvl),
                    ]
                    if comp_ext_id and comp_name:
                        line_domain += ['|', ('ext_competency_id', '=', comp_ext_id), ('competency_name', '=ilike', comp_name)]
                    elif comp_ext_id:
                        line_domain.append(('ext_competency_id', '=', comp_ext_id))
                    elif comp_name:
                        line_domain.append(('competency_name', '=ilike', comp_name))

                    matching_lines = self.env['kms.mentor.competency.line'].sudo().search_read(
                        line_domain, ['profile_id']
                    )
                    matched_prof_ids = [l['profile_id'][0] for l in matching_lines if l.get('profile_id')]
                    if matched_prof_ids:
                        profs = self.env['kms.mentor.profile'].sudo().browse(matched_prof_ids)
                        emp_ids.update(profs.mapped('employee_id').ids)

                    # Batch fallback from Competency Management for approved mentors without explicit line
                    if comp_ext_id and 'competency.assessment.line' in self.env:
                        all_approved = self.env['kms.mentor.profile'].sudo().search_read(
                            [('state', '=', 'approved'), ('employee_id', '!=', False), ('employee_id', 'not in', excluded_ids)],
                            ['employee_id'],
                        )
                        cand_emp_ids = [p['employee_id'][0] for p in all_approved if p.get('employee_id') and p['employee_id'][0] not in emp_ids]
                        if cand_emp_ids:
                            eval_lines = self.env['competency.assessment.line'].sudo().search([
                                ('assessment_id.employee_id', 'in', cand_emp_ids),
                                ('competency_id', '=', comp_ext_id),
                                ('current_level_num', '>', mentee_lvl),
                            ])
                            if eval_lines:
                                emp_ids.update(eval_lines.mapped('assessment_id.employee_id').ids)
            rec.eligible_mentor_employee_ids = [(6, 0, list(emp_ids))]

    @api.depends('selected_mentor_id', 'competency_key', 'mentee_id')
    def _compute_selected_mentor_level(self):
        for rec in self:
            lvl = 0
            if rec.selected_mentor_id and rec.competency_key and rec.mentee_id:
                assigned = rec._resolve_employee_assigned_competencies(rec.mentee_id)
                comp_info = assigned.get(rec.competency_key)
                if comp_info:
                    prof = self.env['kms.mentor.profile'].sudo().search([
                        ('employee_id', '=', rec.selected_mentor_id.id),
                        ('state', '=', 'approved'),
                    ], limit=1)
                    if prof:
                        lvl = rec._get_mentor_level_for_competency(prof, comp_info['ext_id'], comp_info['name'])
            rec.selected_mentor_level = lvl

    @api.onchange('competency_key')
    def _onchange_competency_key(self):
        self.selected_mentor_id = False

    def action_request_selected_mentor(self):
        self.ensure_one()
        if not self.competency_key:
            raise ValidationError(_("Please select a competency with a gap first."))
        if not self.selected_mentor_id:
            raise ValidationError(_("Please select an eligible mentor from the dropdown."))
        assigned = self._resolve_employee_assigned_competencies(self.mentee_id)
        if self.competency_key not in assigned:
            raise ValidationError(_("Validation Error: You can only search for mentors using competencies where you have a development gap."))
        comp_info = assigned[self.competency_key]
        prof = self.env['kms.mentor.profile'].sudo().search([
            ('employee_id', '=', self.selected_mentor_id.id),
            ('state', '=', 'approved'),
        ], limit=1)
        if not prof:
            raise ValidationError(_("Selected employee does not have an Approved Mentor Profile."))
        m_lvl = self._get_mentor_level_for_competency(prof, comp_info['ext_id'], comp_info['name'])
        if m_lvl <= comp_info['level']:
            raise ValidationError(_("Selected mentor's proficiency level (%s) must be higher than your current level (%s).") % (m_lvl, comp_info['level']))
        sug = self.env['kms.mentor.suggestion'].create({
            'finder_id': self.id,
            'profile_id': prof.id,
            'competency_name': comp_info['name'],
            'mentee_level': comp_info['level'],
            'mentor_level': m_lvl,
        })
        return sug.action_select_mentor()

    @api.model
    def _resolve_employee_assigned_competencies(self, emp):
        """
        Return dict keyed by string key -> {'name', 'ext_id', 'level', 'required_level', 'gap'}
        sourced directly from Competency Management (`My Competency Evaluation Results`:
        `competency.assessment.line` primary consolidated lines), keeping ONLY negative gaps (`gap < 0`).
        """
        result = {}
        if not emp or 'competency.assessment.line' not in self.env:
            return result

        emp_s = emp.sudo()
        Line = self.env['competency.assessment.line'].sudo()

        # Match `competency_management` My Competency Evaluation Results domain, anchored on assessment_id.employee_id
        base_domain = [
            ('assessment_id.employee_id', '=', emp_s.id),
            ('competency_id', '!=', False),
            ('is_primary_reporting_line', '=', True),
        ]
        lines = Line.search(
            base_domain + ['|', ('assessment_id.is_fully_assessed_notified', '=', True), ('cycle_id.state', '=', 'closed')],
            order='cycle_id desc, id desc',
        )
        if not lines:
            lines = Line.search(
                base_domain + [('assessment_id.state', 'in', ('approved', 'locked'))],
                order='cycle_id desc, id desc',
            )
        if not lines:
            return result

        # Take the latest consolidated evaluation per competency; skip unrated lines
        latest_by_comp = {}
        for line in lines:
            comp = line.competency_id
            if comp.id in latest_by_comp:
                continue
            cur_lvl = (
                line.current_level_num
                or (int(line.current_level) if (line.current_level and str(line.current_level).isdigit()) else 0)
                or (int(round(line.weighted_current_level)) if getattr(line, 'weighted_current_level', 0.0) else 0)
            )
            req_lvl = line.required_level_num or (int(line.required_level) if (line.required_level and str(line.required_level).isdigit()) else 0)
            if cur_lvl <= 0 or req_lvl <= 0:
                continue
            gap_val = line.gap
            if gap_val is False or gap_val is None:
                continue
            latest_by_comp[comp.id] = {
                'name': comp.name,
                'ext_id': comp.id,
                'level': cur_lvl,
                'required_level': req_lvl,
                'gap': int(gap_val),
            }

        # Keep ONLY negative gap numbers (gap < 0 means below required proficiency in Competency Management)
        gap_items = [info for info in latest_by_comp.values() if info['gap'] < 0]
        gap_items.sort(key=lambda item: (item['gap'], (item['name'] or '').lower()))
        for info in gap_items:
            result[f"comp_{info['ext_id']}"] = info
        return result

    @api.model
    def _get_assigned_competency_selection(self):
        emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        assigned = self._resolve_employee_assigned_competencies(emp)
        return [
            (k, f"{v['name']} (Current: {v['level']}, Required: {v['required_level']}, Gap: {v['gap']})")
            for k, v in assigned.items()
        ]

    @api.model
    def _get_excluded_director_ids(self, mentee):
        excluded = set()
        if not mentee:
            return excluded
        mentee = mentee.sudo()
        excluded.add(mentee.id)
        if mentee.department_id and mentee.department_id.manager_id:
            excluded.add(mentee.department_id.manager_id.id)
        mgr = mentee.parent_id
        seen = set()
        while mgr and mgr.id not in seen:
            seen.add(mgr.id)
            excluded.add(mgr.id)
            mgr = mgr.parent_id
        return excluded

    def _get_mentor_level_for_competency(self, profile, comp_ext_id, comp_name):
        best_lvl = 0
        for cline in profile.competency_line_ids:
            if (comp_ext_id and cline.ext_competency_id == comp_ext_id) or (
                comp_name and (cline.competency_name or '').strip().lower() == comp_name.strip().lower()
            ):
                best_lvl = max(best_lvl, cline.proficiency_level or 0)
        if best_lvl == 0 and 'competency.assessment.line' in self.env and profile.employee_id:
            lines = self.env['competency.assessment.line'].sudo().search([
                ('assessment_id.employee_id', '=', profile.employee_id.id),
                ('competency_id', '=', comp_ext_id),
                ('current_level', '!=', False),
            ], order='id desc', limit=1)
            if lines:
                try:
                    best_lvl = int(lines[0].current_level)
                except Exception:
                    best_lvl = 0
        return best_lvl

    def action_find_mentors(self):
        self.ensure_one()
        assigned = self._resolve_employee_assigned_competencies(self.mentee_id)
        if self.competency_key not in assigned:
            raise ValidationError(_("Validation Error: You can only search for mentors using competencies where you have a development gap."))
        comp_info = assigned[self.competency_key]
        mentee_lvl = comp_info['level']
        comp_ext_id = comp_info['ext_id']
        comp_name = comp_info['name']

        excluded_ids = self._get_excluded_director_ids(self.mentee_id)
        approved_profiles = self.env['kms.mentor.profile'].sudo().search([
            ('state', '=', 'approved'),
            ('employee_id', 'not in', list(excluded_ids)),
        ])

        self.suggestion_ids.unlink()
        lines = []
        for prof in approved_profiles:
            m_lvl = self._get_mentor_level_for_competency(prof, comp_ext_id, comp_name)
            if m_lvl > mentee_lvl:
                lines.append({
                    'finder_id': self.id,
                    'profile_id': prof.id,
                    'competency_name': comp_name,
                    'mentee_level': mentee_lvl,
                    'mentor_level': m_lvl,
                })
        if lines:
            self.env['kms.mentor.suggestion'].create(lines)
        return {
            'type': 'ir.actions.act_window',
            'name': _('Find a Mentor'),
            'res_model': 'kms.mentor.finder',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }


class KmsMentorSuggestion(models.TransientModel):
    _name = 'kms.mentor.suggestion'
    _description = 'Suggested Approved Mentor Option'

    finder_id = fields.Many2one('kms.mentor.finder', required=True, ondelete='cascade')
    profile_id = fields.Many2one('kms.mentor.profile', string='Mentor Profile', required=True)
    employee_id = fields.Many2one('hr.employee', related='profile_id.employee_id', string='Mentor', readonly=True)
    department_id = fields.Many2one('hr.department', related='profile_id.department_id', string='Department', readonly=True)
    job_id = fields.Many2one('hr.job', related='profile_id.job_id', string='Job Position', readonly=True)
    competency_name = fields.Char(string='Competency', readonly=True)
    mentee_level = fields.Integer(string='Your Level', readonly=True)
    mentor_level = fields.Integer(string='Mentor Level', readonly=True)

    def action_select_mentor(self):
        self.ensure_one()
        mentee = self.finder_id.mentee_id
        mentor = self.employee_id
        if not mentee or not mentor:
            raise ValidationError(_("Both Mentee and Mentor must be valid employees."))
        existing = self.env['kms.mentoring.assignment'].sudo().search([
            ('mentor_id', '=', mentor.id),
            ('mentee_id', '=', mentee.id),
            ('competency_name', '=', self.competency_name),
            ('state', 'in', ('draft', 'contract', 'active', 'under_review')),
        ], limit=1)
        if existing:
            raise ValidationError(_(
                "Duplicate Request Blocked: You already have an active or pending mentoring request (%s) with %s for '%s'."
            ) % (existing.name, mentor.name, self.competency_name))
        today = fields.Date.context_today(self)
        comp_prog = self.env['kms.mentoring.program'].sudo().search([('mentoring_type', '=', 'technical')], limit=1)
        if not comp_prog:
            comp_prog = self.env['kms.mentoring.program'].sudo().create({
                'company_id': (mentee.company_id or self.env.company).id,
                'name': 'Competency-Based Mentoring Program',
                'code': 'MPRG-COMP',
                'mentoring_type': 'technical',
                'delivery_format': 'hybrid',
            })
        assign = self.env['kms.mentoring.assignment'].sudo().create({
            'company_id': (mentee.company_id or self.env.company).id,
            'program_id': comp_prog.id,
            'mentoring_type': 'technical',
            'purpose': 'technical_gap',
            'initiator_source': 'mentee_request',
            'mentor_id': mentor.id,
            'mentor_profile_id': self.profile_id.id,
            'mentee_id': mentee.id,
            'mentee_accepted': True,
            'mentor_accepted': False,
            'invitation_sent': False,
            'competency_name': self.competency_name,
            'mentee_competency_level': self.mentee_level,
            'mentor_competency_level': self.mentor_level,
            'start_date': today,
            'target_end_date': today + datetime.timedelta(days=180),
            'transfer_goals': _("<p>Competency mentoring for <b>%s</b> (Current Level %s → Target Level %s).</p>") % (
                self.competency_name, self.mentee_level, self.mentor_level
            ),
            'state': 'draft',
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Mentoring Assignment'),
            'res_model': 'kms.mentoring.assignment',
            'res_id': assign.id,
            'view_mode': 'form',
            'target': 'current',
        }


class KmsMentoringDeclineWizard(models.TransientModel):
    _name = 'kms.mentoring.decline.wizard'
    _description = 'Decline Mentoring Request Reason Wizard'

    assignment_id = fields.Many2one('kms.mentoring.assignment', string='Mentoring Request', required=True, readonly=True)
    mentee_id = fields.Many2one('hr.employee', related='assignment_id.mentee_id', string='Mentee', readonly=True)
    reason = fields.Text(string='Reason for Declining', required=True)

    def action_confirm_decline(self):
        self.ensure_one()
        reason = (self.reason or '').strip()
        if not reason:
            raise ValidationError(_("Please provide a reason before declining this mentoring request."))
        self.assignment_id.with_context(mentor_decline_reason=reason).action_mentor_decline()
        return {'type': 'ir.actions.act_window_close'}
