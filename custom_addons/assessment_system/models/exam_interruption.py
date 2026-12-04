# -*- coding: utf-8 -*-

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError


class ExamInterruptionLog(models.Model):
    """
    =============================================================================
    Exam Reopening and Resumption Management (Interrupted Exam Review Engine)
    =============================================================================
    Identifies, records, and manages unexpected examination interruptions (such as
    power outages, internet disconnections, browser crashes, system shutdowns, or
    proctoring false positives). Allows authorized HR team members to review the
    circumstances, restore remaining time, and safely authorize resumption or
    grant a new attempt without compromising exam integrity.
    """
    _name = "exam.interruption.log"
    _description = "Exam Interruption & Resumption Log"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "interruption_datetime desc, id desc"

    name = fields.Char(string="Interruption Reference", readonly=True, default=lambda self: _("New"), copy=False)
    attempt_id = fields.Many2one("exam.candidate.attempt", string="Candidate Exam Attempt", required=True, ondelete="cascade", index=True)
    session_id = fields.Many2one(related="attempt_id.session_id", string="Exam Session", store=True, readonly=True, index=True)
    exam_id = fields.Many2one(related="attempt_id.exam_id", string="Exam Definition", store=True, readonly=True)
    job_id = fields.Many2one(related="attempt_id.job_id", string="Job Position", store=True, readonly=True)
    vacancy_reference = fields.Char(related="attempt_id.vacancy_reference", string="Vacancy Reference", store=True, readonly=True)

    candidate_name = fields.Char(related="attempt_id.candidate_name", string="Candidate Name", store=True, readonly=True)
    candidate_code = fields.Char(related="attempt_id.candidate_code", string="Candidate / Employee ID", store=True, readonly=True)
    candidate_email = fields.Char(related="attempt_id.candidate_email", string="Candidate Email", readonly=True)
    candidate_type = fields.Selection(related="attempt_id.candidate_type", string="Candidate Type", readonly=True)
    employee_id = fields.Many2one(related="attempt_id.employee_id", string="Internal Employee", store=True, readonly=True)
    applicant_id = fields.Many2one(related="attempt_id.applicant_id", string="Recruitment Applicant", store=True, readonly=True)

    interruption_datetime = fields.Datetime(
        string="Interruption Timestamp",
        required=True,
        readonly=True,
        default=fields.Datetime.now,
        tracking=True,
        index=True
    )

    interruption_type = fields.Selection([
        ("power_failure", "Power Outage / System Shutdown"),
        ("network_disconnection", "Network / Internet Disconnection"),
        ("browser_crash", "Browser Crash / Sudden Window Closure"),
        ("system_issue", "Hardware / Operating System Technical Issue"),
        ("proctor_false_positive", "Proctoring Flag during Technical Glitch"),
        ("other", "Other Technical Interruption"),
    ], string="Interruption Type", required=True, default="network_disconnection", tracking=True)

    detection_source = fields.Selection([
        ("client_telemetry", "Automatic Client Telemetry (Offline/Unload Signal)"),
        ("heartbeat_timeout", "Server Heartbeat Watchdog Timeout"),
        ("candidate_reported", "Reported by Candidate / Helpdesk"),
        ("hr_reported", "Identified by HR / Invigilator"),
    ], string="Detection Source", default="client_telemetry", required=True, tracking=True)

    exam_status_at_interruption = fields.Selection([
        ("assigned", "Assigned / Pending Invitation"),
        ("invited", "Invited / Not Started"),
        ("in_progress", "Exam In Progress"),
        ("interrupted", "Interrupted"),
        ("completed", "Completed / Auto-Submitted"),
        ("disqualified", "Disqualified (Anti-Cheating Triggered)"),
    ], string="Status at Interruption", readonly=True)

    remaining_time_seconds = fields.Integer(string="Remaining Time (Seconds)", readonly=True)
    remaining_time_display = fields.Char(string="Remaining Time", compute="_compute_remaining_time_display", store=True)

    total_questions_count = fields.Integer(string="Total Questions", readonly=True)
    answered_questions_count = fields.Integer(string="Answered Questions", readonly=True)
    last_answered_sequence = fields.Integer(string="Last Active Question No.", readonly=True)
    last_saved_datetime = fields.Datetime(string="Last Saved Answer Time", readonly=True)
    details = fields.Text(string="Interruption Details & Technical Logs")

    disqualification_log_id = fields.Many2one("exam.disqualification.log", string="Linked Disqualification Record", readonly=True)

    # HR Authorization & Review Fields
    state = fields.Selection([
        ("detected", "Detected / Pending HR Review"),
        ("approved_resume", "Authorized: Resumed (Same Attempt)"),
        ("approved_new_attempt", "Authorized: Reopened (New Attempt Granted)"),
        ("rejected", "Rejected: Resumption Denied"),
    ], string="Review Status", default="detected", tracking=True, required=True, index=True)

    action_taken = fields.Selection([
        ("none", "Pending Action"),
        ("resume_current", "Resumed Current Attempt from Last Saved Question"),
        ("grant_new_attempt", "Granted New Clean Attempt"),
        ("reject", "Denied Resumption (Submission/Disqualification Upheld)"),
    ], string="Action Taken", default="none", readonly=True, tracking=True)

    hr_user_id = fields.Many2one("res.users", string="Reviewed & Authorized By", readonly=True, tracking=True)
    hr_decision_date = fields.Datetime(string="Decision Timestamp", readonly=True, tracking=True)
    hr_decision_reason = fields.Text(string="HR Decision Justification", tracking=True)
    grace_time_minutes = fields.Integer(
        string="Additional Grace Time (Minutes)",
        default=5,
        help="Extra minutes granted to compensate for network re-connection and login delays."
    )

    can_review = fields.Boolean(
        string="Can Review",
        compute="_compute_can_review"
    )

    @api.depends("remaining_time_seconds")
    def _compute_remaining_time_display(self):
        for rec in self:
            secs = max(0, rec.remaining_time_seconds or 0)
            hrs = secs // 3600
            mins = (secs % 3600) // 60
            remaining_secs = secs % 60
            if hrs > 0:
                rec.remaining_time_display = f"{hrs:02d}:{mins:02d}:{remaining_secs:02d} ({mins + (hrs * 60)} mins)"
            else:
                rec.remaining_time_display = f"{mins:02d}:{remaining_secs:02d} ({mins} mins)"

    def _compute_can_review(self):
        is_reviewer = (
            self.env.user.has_group("hr.group_hr_user")
            or self.env.user.has_group("hr.group_hr_manager")
            or self.env.user.has_group("custom_recruitment.group_recruitment_officer")
            or self.env.user.has_group("custom_recruitment.group_recruitment_manager")
            or self.env.user.has_group("custom_recruitment.group_recruitment_administrator")
            or self.env.user.has_group("assessment_system.group_assessment_officer")
            or self.env.user.has_group("assessment_system.group_assessment_manager")
            or self.env.user.has_group("assessment_system.group_assessment_administrator")
            or self.env.is_admin()
        )
        for rec in self:
            rec.can_review = is_reviewer

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code("exam.interruption.log") or _("INT/%05d") % self.search_count([])
        return super().create(vals_list)

    def _check_hr_authorization(self):
        self.ensure_one()
        is_authorized = (
            self.env.user.has_group("hr.group_hr_user")
            or self.env.user.has_group("hr.group_hr_manager")
            or self.env.user.has_group("custom_recruitment.group_recruitment_officer")
            or self.env.user.has_group("custom_recruitment.group_recruitment_manager")
            or self.env.user.has_group("custom_recruitment.group_recruitment_administrator")
            or self.env.user.has_group("assessment_system.group_assessment_officer")
            or self.env.user.has_group("assessment_system.group_assessment_manager")
            or self.env.user.has_group("assessment_system.group_assessment_administrator")
            or self.env.is_admin()
        )
        if not is_authorized:
            raise UserError(_("Security Violation: Only authorized HR and Assessment team members can review and authorize exam resumptions."))

    def action_authorize_resume(self):
        """
        Authorizes the candidate to resume the exact same attempt from the last saved
        question and restores the remaining time plus any approved grace minutes.
        Also clears unfair disqualification logs if triggered by the technical failure.
        """
        for rec in self:
            rec._check_hr_authorization()
            if not rec.hr_decision_reason or not rec.hr_decision_reason.strip():
                raise UserError(_("Please provide a valid HR Decision Justification before authorizing examination resumption."))

            attempt = rec.attempt_id
            if not attempt:
                raise UserError(_("No candidate attempt linked to this interruption record."))

            # Execute resumption on attempt
            attempt.action_resume_interrupted_exam(
                interruption_log=rec,
                extra_minutes=rec.grace_time_minutes or 0,
                reason=rec.hr_decision_reason
            )

            # Update interruption log status
            rec.write({
                "state": "approved_resume",
                "action_taken": "resume_current",
                "hr_user_id": self.env.user.id,
                "hr_decision_date": fields.Datetime.now(),
            })

            # Append to immutable audit log
            self.env["assessment.audit.log"].log_event(
                event_type="exam_resumed",
                model_name="exam.interruption.log",
                res_id=rec.id,
                description=_(
                    "Exam Resumption Authorized: Candidate '%(cand)s' (Attempt: %(att)s) authorized to resume exam by %(hr)s. "
                    "Restored Time: %(secs)d seconds (+%(grace)d mins grace). Reason: %(reason)s"
                ) % {
                    "cand": rec.candidate_name,
                    "att": attempt.name,
                    "hr": self.env.user.name,
                    "secs": rec.remaining_time_seconds,
                    "grace": rec.grace_time_minutes or 0,
                    "reason": rec.hr_decision_reason,
                }
            )

            # Post chatter updates
            rec.message_post(
                body=_(
                    "Exam resumption <b>AUTHORIZED</b> by %s.<br/>"
                    "Candidate restored to 'In Progress' with remaining time restored.<br/>"
                    "<b>HR Justification:</b> %s"
                ) % (self.env.user.name, rec.hr_decision_reason),
                subtype_xmlid="mail.mt_comment",
            )

    def action_authorize_new_attempt(self):
        """
        Grants the candidate a fresh, clean examination attempt with full duration,
        used when the interruption caused irreparable session damage or elapsed beyond
        recovery while maintaining complete audit history of the initial attempt.
        """
        for rec in self:
            rec._check_hr_authorization()
            if not rec.hr_decision_reason or not rec.hr_decision_reason.strip():
                raise UserError(_("Please provide a valid HR Decision Justification before granting a new exam attempt."))

            attempt = rec.attempt_id
            if not attempt:
                raise UserError(_("No candidate attempt linked to this interruption record."))

            new_attempt = attempt.action_grant_new_attempt(
                interruption_log=rec,
                reason=rec.hr_decision_reason
            )

            rec.write({
                "state": "approved_new_attempt",
                "action_taken": "grant_new_attempt",
                "hr_user_id": self.env.user.id,
                "hr_decision_date": fields.Datetime.now(),
            })

            # Append to immutable audit log
            self.env["assessment.audit.log"].log_event(
                event_type="new_attempt_granted",
                model_name="exam.interruption.log",
                res_id=rec.id,
                description=_(
                    "New Exam Attempt Granted: Candidate '%(cand)s' granted new attempt (New Ref: %(new_att)s, Previous: %(old_att)s) by %(hr)s. Reason: %(reason)s"
                ) % {
                    "cand": rec.candidate_name,
                    "new_att": new_attempt.name if new_attempt else "N/A",
                    "old_att": attempt.name,
                    "hr": self.env.user.name,
                    "reason": rec.hr_decision_reason,
                }
            )

            rec.message_post(
                body=_(
                    "New exam attempt <b>GRANTED</b> by %s.<br/>"
                    "New Attempt Reference: %s<br/>"
                    "<b>HR Justification:</b> %s"
                ) % (self.env.user.name, new_attempt.name if new_attempt else "N/A", rec.hr_decision_reason),
                subtype_xmlid="mail.mt_comment",
            )

    def action_reject_resumption(self):
        """
        Rejects resumption request, keeping the examination submitted or disqualified.
        """
        for rec in self:
            rec._check_hr_authorization()
            if not rec.hr_decision_reason or not rec.hr_decision_reason.strip():
                raise UserError(_("Please provide a valid HR Decision Justification for denying resumption."))

            rec.write({
                "state": "rejected",
                "action_taken": "reject",
                "hr_user_id": self.env.user.id,
                "hr_decision_date": fields.Datetime.now(),
            })

            self.env["assessment.audit.log"].log_event(
                event_type="exam_interrupted",
                model_name="exam.interruption.log",
                res_id=rec.id,
                description=_(
                    "Exam Resumption Rejected: Candidate '%(cand)s' resumption request denied by %(hr)s. Reason: %(reason)s"
                ) % {
                    "cand": rec.candidate_name,
                    "hr": self.env.user.name,
                    "reason": rec.hr_decision_reason,
                }
            )

            rec.message_post(
                body=_(
                    "Exam resumption <b>DENIED</b> by %s.<br/>"
                    "Original status remains in effect.<br/>"
                    "<b>HR Justification:</b> %s"
                ) % (self.env.user.name, rec.hr_decision_reason),
                subtype_xmlid="mail.mt_comment",
            )
