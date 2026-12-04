# -*- coding: utf-8 -*-

import secrets
import random
from datetime import datetime, timedelta
from markupsafe import Markup, escape
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError


class ExamSession(models.Model):
    """
    ==========================================================
    Represents a scheduled cohort sitting for a specific exam with defined
    start/end windows, invigilators, candidate assignments, and proctoring logs.
    """
    _name = "exam.session"
    _description = "Exam Sitting Session"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "start_datetime desc, id desc"

    name = fields.Char(string="Session Reference", required=True, copy=False, readonly=True, default=lambda self: _("New"))
    exam_id = fields.Many2one(
        "exam.definition",
        string="Exam Definition",
        domain="[('is_version_paper', '=', False)]",
        required=True,
        tracking=True,
        index=True
    )
    job_id = fields.Many2one("hr.job", string="Job Position", store=True)
    vacancy_id = fields.Many2one("job.vacancy", string="Job Vacancy", store=True)
    vacancy_reference = fields.Char(string="Vacancy Reference", compute="_compute_vacancy_reference", store=True)
    is_external = fields.Boolean(string="Is External Vacancy", compute="_compute_is_external", store=True)
    invitation_dispatched = fields.Boolean(
        string="Invitations Dispatched",
        compute="_compute_invitation_dispatched",
        store=True,
        readonly=False,
        copy=False,
    )
    evaluations_finalized = fields.Boolean(
        string="Evaluations Finalized",
        compute="_compute_evaluations_finalized",
        store=True,
        readonly=False,
        copy=False,
    )

    @api.depends("attempt_ids.state", "attempt_ids.invitation_sent_date")
    def _compute_invitation_dispatched(self):
        for rec in self:
            has_dispatched = False
            if rec.attempt_ids:
                has_dispatched = any(a.invitation_sent_date for a in rec.attempt_ids) or all(a.state != 'assigned' for a in rec.attempt_ids)
            if has_dispatched:
                rec.invitation_dispatched = True
            elif not rec.invitation_dispatched:
                rec.invitation_dispatched = False

    @api.depends("attempt_ids.state", "attempt_ids.score_percentage", "state", "vacancy_id.exam_scores_fetched")
    def _compute_evaluations_finalized(self):
        for rec in self:
            if rec.state == "completed":
                rec.evaluations_finalized = True
            elif rec.attempt_ids and all(a.state in ("completed", "disqualified") for a in rec.attempt_ids):
                target_vac = rec.vacancy_id or (rec.exam_id.vacancy_id if rec.exam_id else False)
                if target_vac and getattr(target_vac, "exam_scores_fetched", False):
                    rec.evaluations_finalized = True
                elif not rec.evaluations_finalized:
                    rec.evaluations_finalized = False
            elif not rec.evaluations_finalized:
                rec.evaluations_finalized = False

    @api.depends("vacancy_id", "vacancy_id.reference", "exam_id.vacancy_id", "exam_id.vacancy_id.reference")
    def _compute_vacancy_reference(self):
        for rec in self:
            ref = False
            if rec.vacancy_id and rec.vacancy_id.reference:
                ref = rec.vacancy_id.reference
            elif rec.exam_id and rec.exam_id.vacancy_id and rec.exam_id.vacancy_id.reference:
                ref = rec.exam_id.vacancy_id.reference
            rec.vacancy_reference = ref

    @api.depends("vacancy_reference", "vacancy_id.recruitment_type", "vacancy_id.sourcing_type")
    def _compute_is_external(self):
        for rec in self:
            ref = (rec.vacancy_reference or "").upper()
            rec_type = getattr(rec.vacancy_id, 'recruitment_type', '') or ''
            sourcing = getattr(rec.vacancy_id, 'sourcing_type', '') or ''
            rec.is_external = ("EXT" in ref) or (rec_type == 'External') or (sourcing == 'external')

    @api.onchange("vacancy_id")
    def _onchange_vacancy_id(self):
        if self.vacancy_id:
            if hasattr(self.vacancy_id, "job_position") and self.vacancy_id.job_position:
                self.job_id = self.vacancy_id.job_position.id
            if hasattr(self.vacancy_id, "written_exam_date") and self.vacancy_id.written_exam_date:
                self.start_datetime = self.vacancy_id.written_exam_date
                duration = self.duration_minutes or (self.exam_id.duration_minutes if self.exam_id else 60)
                if duration > 0:
                    self.end_datetime = self.start_datetime + timedelta(minutes=duration)
            # Auto-find matching Exam Definition for this vacancy/job
            exam = self.env["exam.definition"].search([
                "|", ("vacancy_id", "=", self.vacancy_id.id), ("job_id", "=", self.job_id.id if self.job_id else False),
                ("is_version_paper", "=", False), ("state", "in", ["confirmed", "draft"])
            ], limit=1)
            if exam:
                self.exam_id = exam.id

    @api.onchange("job_id")
    def _onchange_job_id(self):
        if self.job_id and not self.exam_id:
            exam = self.env["exam.definition"].search([
                ("job_id", "=", self.job_id.id),
                ("is_version_paper", "=", False),
                ("state", "in", ["confirmed", "draft"])
            ], limit=1)
            if exam:
                self.exam_id = exam.id

    @api.onchange("exam_id")
    def _onchange_exam_id(self):
        if self.exam_id:
            if self.exam_id.job_id and not self.job_id:
                self.job_id = self.exam_id.job_id.id
            if self.exam_id.vacancy_id and not self.vacancy_id:
                self.vacancy_id = self.exam_id.vacancy_id.id
            if self.start_datetime:
                duration = self.duration_minutes or (self.exam_id.duration_minutes if self.exam_id else 60)
                if duration > 0:
                    self.end_datetime = self.start_datetime + timedelta(minutes=duration)

    @api.onchange("start_datetime")
    def _onchange_start_datetime(self):
        if self.start_datetime:
            duration = self.duration_minutes or (self.exam_id.duration_minutes if self.exam_id else 60)
            if duration > 0:
                self.end_datetime = self.start_datetime + timedelta(minutes=duration)

            now = fields.Datetime.now()
            target_vac = self.vacancy_id or (self.exam_id.vacancy_id if self.exam_id else False)
            if self.start_datetime < (now - timedelta(minutes=1)):
                return {
                    "warning": {
                        "title": _("Back Date Not Allowed"),
                        "message": _("Scheduled Start Time cannot be in the past (back date). Please select a date and time greater than or equal to current time.")
                    }
                }
            if target_vac and getattr(target_vac, "written_exam_date", False) and target_vac.written_exam_date:
                if self.start_datetime < target_vac.written_exam_date:
                    vac_exam_str = fields.Datetime.context_timestamp(self, target_vac.written_exam_date).strftime("%Y-%m-%d %H:%M:%S")
                    return {
                        "warning": {
                            "title": _("Earlier than Vacancy Examination Date"),
                            "message": _(
                                "Scheduled Start Time cannot be earlier than the Vacancy Examination Date (%(vac_date)s).\n"
                                "It must be greater than or equal to the examination date for written exam."
                            ) % {"vac_date": vac_exam_str}
                        }
                    }

    @api.onchange("end_datetime")
    def _onchange_end_datetime(self):
        if self.end_datetime and self.start_datetime and self.end_datetime <= self.start_datetime:
            return {
                "warning": {
                    "title": _("Invalid End Time"),
                    "message": _("Scheduled End Time must be strictly after Scheduled Start Time.")
                }
            }

    start_datetime = fields.Datetime(string="Scheduled Start Time", required=True, tracking=True)
    end_datetime = fields.Datetime(string="Scheduled End Time", required=True, tracking=True)
    duration_minutes = fields.Integer(related="exam_id.duration_minutes", string="Duration (Mins)", readonly=True)

    @api.constrains("start_datetime", "end_datetime", "vacancy_id", "exam_id")
    def _check_start_end_datetime(self):
        now = fields.Datetime.now()
        grace_buffer = timedelta(minutes=1)
        for rec in self:
            if rec.start_datetime and rec.end_datetime and rec.end_datetime <= rec.start_datetime:
                raise ValidationError(_("Scheduled End Time must be strictly after Scheduled Start Time."))

            if rec.state in ("draft", "scheduled") and rec.start_datetime:
                if rec.start_datetime < (now - grace_buffer):
                    st_str = fields.Datetime.context_timestamp(rec, rec.start_datetime).strftime("%Y-%m-%d %H:%M:%S")
                    now_str = fields.Datetime.context_timestamp(rec, now).strftime("%Y-%m-%d %H:%M:%S")
                    raise ValidationError(_(
                        "Scheduled Start Time cannot be in the past (back date)!\n\n"
                        "Selected Start Time: %s\n"
                        "Current Time: %s\n\n"
                        "Please select a date and time greater than or equal to current time."
                    ) % (st_str, now_str))

                target_vac = rec.vacancy_id or (rec.exam_id.vacancy_id if rec.exam_id else False)
                if target_vac and getattr(target_vac, "written_exam_date", False) and target_vac.written_exam_date:
                    if rec.start_datetime < target_vac.written_exam_date:
                        vac_exam_str = fields.Datetime.context_timestamp(rec, target_vac.written_exam_date).strftime("%Y-%m-%d %H:%M:%S")
                        session_start_str = fields.Datetime.context_timestamp(rec, rec.start_datetime).strftime("%Y-%m-%d %H:%M:%S")
                        raise ValidationError(_(
                            "Scheduled Start Time cannot be earlier than the Vacancy Examination Date!\n\n"
                            "Vacancy Written Exam Date: %(vac_date)s\n"
                            "Scheduled Start Time: %(session_date)s\n\n"
                            "Scheduled Start Time must be greater than or equal to the examination date configured for this vacancy."
                        ) % {
                            "vac_date": vac_exam_str,
                            "session_date": session_start_str,
                        })

    venue_type = fields.Selection([
        ("online", "Online / Remote Proctoring"),
        ("lab", "Physical Computer Lab / Exam Hall"),
    ], string="Venue Type", default="online", required=True)
    
    location_notes = fields.Char(string="Hall / Lab Name or Online Portal URL")
    invigilator_user_ids = fields.Many2many("res.users", string="Assigned Invigilators / Proctors")

    attempt_ids = fields.One2many("exam.candidate.attempt", "session_id", string="Candidate Exam Attempts")
    
    candidate_count = fields.Integer(string="Total Candidates", compute="_compute_candidate_stats", store=True)
    completed_count = fields.Integer(string="Completed", compute="_compute_candidate_stats", store=True)
    disqualified_count = fields.Integer(string="Disqualified", compute="_compute_candidate_stats", store=True)
    interrupted_count = fields.Integer(string="Interrupted", compute="_compute_candidate_stats", store=True)
    passed_count = fields.Integer(string="Passed", compute="_compute_candidate_stats", store=True)

    state = fields.Selection([
        ("draft", "Draft"),
        ("scheduled", "Scheduled / Invitations Ready"),
        ("active", "Live / In Progress"),
        ("evaluating", "Grading in Progress"),
        ("completed", "Completed / Results Finalized"),
        ("cancelled", "Cancelled"),
    ], string="Session State", default="draft", tracking=True, required=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code("exam.session") or _("SESS/%05d") % self.search_count([])
            if vals.get("start_datetime") and not vals.get("end_datetime"):
                exam_id = vals.get("exam_id")
                duration = 60
                if exam_id:
                    exam = self.env["exam.definition"].browse(exam_id)
                    duration = exam.duration_minutes or 60
                start_dt = fields.Datetime.from_string(vals["start_datetime"])
                vals["end_datetime"] = start_dt + timedelta(minutes=duration)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get("bypass_session_lock"):
            locked_fields = {
                "exam_id", "job_id", "vacancy_id", "venue_type", "start_datetime",
                "end_datetime", "location_notes", "invigilator_user_ids"
            }
            if set(vals.keys()) & locked_fields:
                for rec in self:
                    if rec.state in ("scheduled", "active", "evaluating", "completed", "cancelled"):
                        raise UserError(_("Exam Session '%(name)s' is locked in '%(state)s' status. Parameters cannot be altered once scheduled or dispatched.") % {
                            "name": rec.name,
                            "state": dict(self._fields["state"].selection).get(rec.state, rec.state)
                        })

        if "start_datetime" in vals and "end_datetime" not in vals:
            for rec in self:
                exam = rec.exam_id
                if "exam_id" in vals:
                    exam = self.env["exam.definition"].browse(vals["exam_id"])
                duration = rec.duration_minutes or (exam.duration_minutes if exam else 60)
                if vals["start_datetime"] and duration > 0:
                    start_dt = fields.Datetime.from_string(vals["start_datetime"])
                    vals["end_datetime"] = start_dt + timedelta(minutes=duration)
        return super().write(vals)

    @api.depends("attempt_ids.state", "attempt_ids.is_passed", "attempt_ids.is_interrupted")
    def _compute_candidate_stats(self):
        for rec in self:
            attempts = rec.attempt_ids
            rec.candidate_count = len(attempts)
            rec.completed_count = len(attempts.filtered(lambda a: a.state == "completed"))
            rec.disqualified_count = len(attempts.filtered(lambda a: a.state == "disqualified"))
            rec.interrupted_count = len(attempts.filtered(lambda a: a.state == "interrupted" or a.is_interrupted))
            rec.passed_count = len(attempts.filtered(lambda a: a.state == "completed" and a.is_passed))

    def action_view_interruptions(self):
        self.ensure_one()
        return {
            "name": _("Interrupted Examinations - %s") % self.name,
            "type": "ir.actions.act_window",
            "res_model": "exam.interruption.log",
            "view_mode": "list,form",
            "domain": [("session_id", "=", self.id)],
            "context": {"default_session_id": self.id},
        }

    def action_schedule(self):
        now = fields.Datetime.now()
        grace_buffer = timedelta(minutes=1)
        for rec in self:
            if not rec.start_datetime:
                raise UserError(_("Please specify Scheduled Start Time before scheduling."))
            if not rec.end_datetime:
                raise UserError(_("Please specify Scheduled End Time before scheduling."))
            if rec.end_datetime <= rec.start_datetime:
                raise UserError(_("Scheduled End Time must be strictly after Scheduled Start Time."))
            if rec.start_datetime < (now - grace_buffer):
                raise UserError(_(
                    "Cannot schedule session: Scheduled Start Time cannot be in the past (back date). "
                    "It must be greater than or equal to current time."
                ))
            target_vac = rec.vacancy_id or (rec.exam_id.vacancy_id if rec.exam_id else False)
            if target_vac and getattr(target_vac, "written_exam_date", False) and target_vac.written_exam_date:
                if rec.start_datetime < target_vac.written_exam_date:
                    vac_exam_str = fields.Datetime.context_timestamp(rec, target_vac.written_exam_date).strftime("%Y-%m-%d %H:%M:%S")
                    raise UserError(_(
                        "Cannot schedule session: Scheduled Start Time must be greater than or equal to the Vacancy Written Exam Date (%(vac_date)s)."
                    ) % {"vac_date": vac_exam_str})
            if not rec.attempt_ids:
                raise UserError(_("Please assign at least one candidate before scheduling the session."))
            rec.state = "scheduled"

    def action_start_session(self):
        for rec in self:
            rec.state = "active"

    def action_close_session(self):
        for rec in self:
            # Auto-submit any still in-progress attempts
            in_progress = rec.attempt_ids.filtered(lambda a: a.state == "in_progress")
            for att in in_progress:
                att.action_auto_submit(reason=_("Exam session closed by administrator."))
            rec.state = "evaluating"

    def action_finalize_results(self):
        for rec in self:
            # Check if all grading tasks are completed
            pending_grading = self.env["exam.grading.task"].search([
                ("attempt_id", "in", rec.attempt_ids.ids),
                ("state", "!=", "verified")
            ])
            if pending_grading:
                raise UserError(_(
                    "Cannot finalize session results: There are %d manual grading tasks still pending verification.",
                    len(pending_grading)
                ))
            rec.state = "completed"

    def action_submit_all_essay_evaluations(self):
        """
        Submits and computes essay evaluations for all candidate attempts in this session/vacancy at once.
        """
        for rec in self:
            for att in rec.attempt_ids:
                att.action_submit_essay_evaluation()
            rec.evaluations_finalized = True
            rec.message_post(body=_("All candidate essay evaluations have been submitted and final exam scores computed and synchronized."))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Evaluations Finalized'),
                'message': _('All candidate evaluations and scores have been finalized and synchronized to recruitment.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_fetch_recruitment_candidates(self):
        """
        Fetches candidates notified for written exam from recruitment selection tables:
        - If Internal Vacancy: fetches candidates from New Internal Recruitment Selected Candidates (new.internal.recruitment.selected.candidates) where exam_notified == 'Yes' / select_flag == True.
        - If External Vacancy: fetches candidates from External Recruitment Selected Candidates (external.recruitment.selected.candidates) where select_flag == True / exam_scheduled == 'Yes'.
        Automatically assigns available multi-version papers (Version A, B, C, D) round-robin.
        """
        self.ensure_one()
        target_vac = self.vacancy_id or (self.exam_id.vacancy_id if self.exam_id else False)
        target_job = self.job_id or (self.vacancy_id.job_position if (target_vac and hasattr(target_vac, 'job_position')) else False) or (self.exam_id.job_id if self.exam_id else False)

        if not target_vac and not target_job:
            raise UserError(_("Please select a Job Vacancy or Job Position first."))

        fetched_candidates = []

        # Determine vacancy sourcing mode: 'internal', 'external', or 'both'
        sourcing_type = getattr(target_vac, 'sourcing_type', '') or ''
        recruitment_type = getattr(target_vac, 'recruitment_type', '') or ''
        movement_type = getattr(target_vac, 'internal_movement_type', '') or ''
        ref_upper = (target_vac.reference or '').upper() if target_vac else ''

        if sourcing_type == 'internal':
            vac_mode = 'internal'
        elif sourcing_type == 'external':
            vac_mode = 'external'
        elif sourcing_type == 'both':
            vac_mode = 'both'
        else:
            # Fallback if sourcing_type is not explicitly defined
            if recruitment_type == 'Internal' or movement_type in ('internal', 'promotion', 'transfer', 'lateral') or 'INT' in ref_upper or 'TRA' in ref_upper:
                vac_mode = 'internal'
            elif recruitment_type == 'External' or movement_type == 'external' or 'EXT' in ref_upper:
                vac_mode = 'external'
            else:
                vac_mode = 'both'

        # 1. Fetch Internal Candidates selected/notified for written exam
        if vac_mode in ('internal', 'both'):
            int_sel_domain = []
            if target_vac:
                int_sel_domain = ['|', ('vacancy_id', '=', target_vac.id), ('vacancy_reference', '=', target_vac.reference)]
            elif target_job:
                int_sel_domain = [('job_position', '=', target_job.id)]

            int_selections = self.env['new.internal.recruitment.selected'].search(int_sel_domain)
            for sel in int_selections:
                for cand in sel.new_int_rec_sel:
                    # Filter candidates strictly selected for written exam
                    is_selected = (
                        (cand.exam_notified == 'Yes' or cand.select_flag) and
                        getattr(cand, 'selection_type', '') != 'rejected' and
                        getattr(cand, 'active', True)
                    )
                    if cand.emp_name and is_selected:
                        fetched_candidates.append({
                            'candidate_type': 'internal',
                            'employee_id': cand.emp_name.id,
                            'applicant_id': False,
                            'candidate_name': cand.emp_name.name,
                        })

            # Also check direct job.vacancy lines if present
            if target_vac and hasattr(target_vac, 'new_int_rec_sel') and target_vac.new_int_rec_sel:
                for cand in target_vac.new_int_rec_sel:
                    is_selected = (
                        (cand.exam_notified == 'Yes' or cand.select_flag) and
                        getattr(cand, 'selection_type', '') != 'rejected' and
                        getattr(cand, 'active', True)
                    )
                    if cand.emp_name and is_selected:
                        fetched_candidates.append({
                            'candidate_type': 'internal',
                            'employee_id': cand.emp_name.id,
                            'applicant_id': False,
                            'candidate_name': cand.emp_name.name,
                        })

        # 2. Fetch External Candidates selected/notified for written exam
        if vac_mode in ('external', 'both'):
            ext_sel_domain = []
            if target_vac:
                ext_sel_domain = ['|', ('vacancy_id', '=', target_vac.id), ('vacancy_reference', '=', target_vac.reference)]
            elif target_job:
                ext_sel_domain = [('job_position', '=', target_job.id)]

            ext_selections = self.env['external.recruitment.selected'].search(ext_sel_domain)
            for sel in ext_selections:
                for cand in sel.ext_rec_sel:
                    is_selected = (
                        (cand.select_flag or cand.exam_notified == 'Yes' or getattr(cand, 'selection_type', '') == 'selected') and
                        getattr(cand, 'selection_type', '') != 'rejected' and
                        getattr(cand, 'active', True)
                    )
                    if cand.applicant_name and is_selected:
                        fetched_candidates.append({
                            'candidate_type': 'external',
                            'employee_id': False,
                            'applicant_id': cand.applicant_name.id,
                            'candidate_name': cand.applicant_name.partner_name or cand.applicant_name.name,
                        })

        # 3. Fallback to hr.applicant pool if no selection record exists yet
        if not fetched_candidates and (target_vac or target_job):
            app_domain = [('active', '=', True)]
            if target_vac and hasattr(self.env['hr.applicant'], 'job_vacancy_id'):
                app_domain.append(('job_vacancy_id', '=', target_vac.id))
            elif target_job:
                app_domain.append(('job_id', '=', target_job.id))
            
            applicants = self.env['hr.applicant'].search(app_domain)
            for app in applicants:
                emp = getattr(app, 'employee_id', False) or (app.partner_id.user_ids.employee_id[:1] if getattr(app.partner_id, 'user_ids', False) else False)
                if vac_mode == 'internal':
                    cand_type = 'internal'
                elif vac_mode == 'external':
                    cand_type = 'external'
                else:
                    cand_type = 'internal' if emp else 'external'
                
                is_selected = (
                    getattr(app, 'select_flag', True) or
                    getattr(app, 'exam_notified', False) == 'Yes' or
                    getattr(app, 'bunna_app_status', '') in ('selected', 'exam_notified', 'shortlisted')
                )
                if is_selected:
                    fetched_candidates.append({
                        'candidate_type': cand_type,
                        'employee_id': emp.id if emp else False,
                        'applicant_id': app.id,
                        'candidate_name': emp.name if emp else (app.partner_name or app.name),
                    })

        if not fetched_candidates:
            raise UserError(_("No candidates notified/selected for written exam were found for this Vacancy / Job Position."))

        # Get available exam versions (Version A, B, C, D) or master exam
        versions = self.exam_id.child_version_ids.filtered(lambda v: v.state in ('confirmed', 'draft')) if self.exam_id else False
        if not versions and self.exam_id:
            versions = self.exam_id

        # Deduplication tracking sets (avoid duplicate attempts by emp_id, app_id, or candidate_name)
        existing_emp_ids = set(self.attempt_ids.mapped('employee_id.id'))
        existing_app_ids = set(self.attempt_ids.mapped('applicant_id.id'))
        existing_names = set(self.attempt_ids.mapped('candidate_name'))

        seen_batch_emp = set()
        seen_batch_app = set()
        seen_batch_names = set()

        created_count = 0
        version_list = list(versions) if versions else []
        num_versions = len(version_list)

        for idx, cand_info in enumerate(fetched_candidates):
            emp_id = cand_info['employee_id']
            app_id = cand_info['applicant_id']
            c_name = (cand_info.get('candidate_name') or '').strip().lower()

            if emp_id and (emp_id in existing_emp_ids or emp_id in seen_batch_emp):
                continue
            if app_id and (app_id in existing_app_ids or app_id in seen_batch_app):
                continue
            if c_name and (c_name in existing_names or c_name in seen_batch_names):
                continue

            # Assign Version Round-Robin if versions exist
            assigned_version = version_list[idx % num_versions] if num_versions > 0 else False

            attempt_vals = {
                'session_id': self.id,
                'candidate_type': cand_info['candidate_type'],
                'employee_id': emp_id,
                'applicant_id': app_id,
                'version_exam_id': assigned_version.id if (assigned_version and assigned_version.is_version_paper) else False,
            }
            self.env['exam.candidate.attempt'].create(attempt_vals)

            if emp_id:
                existing_emp_ids.add(emp_id)
                seen_batch_emp.add(emp_id)
            if app_id:
                existing_app_ids.add(app_id)
                seen_batch_app.add(app_id)
            if c_name:
                existing_names.add(c_name)
                seen_batch_names.add(c_name)

            created_count += 1

        v_summary = ', '.join(v.version_code or v.name for v in version_list) if version_list else _("Master Exam")
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Candidates Fetched & Versions Assigned'),
                'message': _('Successfully fetched %d candidate(s) notified for written exam and assigned exam versions (%s) round-robin.') % (created_count, v_summary),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_auto_assign_versions(self):
        """
        Distributes and assigns available multi-version papers (Version A, B, C, D)
        evenly across all candidate attempts in this session in round-robin sequence.
        """
        self.ensure_one()
        if not self.attempt_ids:
            raise UserError(_("No candidates found in this session to assign versions to."))
        
        versions = self.exam_id.child_version_ids.filtered(lambda v: v.state in ('confirmed', 'draft'))
        if not versions:
            raise UserError(_("No multi-version papers generated under '%s'. Please click 'Generate Multi-Version Papers' on the Exam Definition first.") % self.exam_id.name)
        
        version_list = list(versions)
        num_versions = len(version_list)

        for idx, attempt in enumerate(self.attempt_ids):
            assigned_version = version_list[idx % num_versions]
            attempt.version_exam_id = assigned_version.id
            if attempt.state == 'assigned' and not attempt.start_datetime:
                attempt.answer_ids.unlink()
                attempt._initialize_candidate_questions()

        v_summary = ', '.join(v.version_code or v.name for v in versions)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Exam Versions Assigned'),
                'message': _('Multi-version papers (%s) successfully assigned across %d candidates in round-robin sequence.') % (
                    v_summary, len(self.attempt_ids)
                ),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_send_invitations(self):
        """
        Sends exam invitations with secure unique login tokens (FR-EXM-017, FR-AMS-NOT-01).
        """
        for rec in self:
            for attempt in rec.attempt_ids.filtered(lambda a: a.state == "assigned"):
                attempt.action_send_invitation_email()
            rec.invitation_dispatched = True
            rec.message_post(body=_("Exam invitations dispatched to %d candidate(s).") % len(rec.attempt_ids))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Invitations Dispatched'),
                'message': _('Exam invitations dispatched successfully.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }


class ExamCandidateAttempt(models.Model):
    """
    Individual Candidate Exam Sitting (FR-EXM-018 - FR-EXM-028)
    ==========================================================
    Tracks an individual candidate's exam attempt, randomized question order,
    auto-save timestamps, anti-cheat proctoring events, scoring, and pass/fail status.
    """
    _name = "exam.candidate.attempt"
    _description = "Candidate Exam Sitting Attempt"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "session_id desc, candidate_name asc"

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get("bypass_session_lock"):
            for vals in vals_list:
                if vals.get("session_id"):
                    session = self.env["exam.session"].browse(vals["session_id"])
                    if session.exists() and session.state in ("scheduled", "active", "evaluating", "completed", "cancelled"):
                        raise UserError(_("Cannot add candidates to Exam Session '%(name)s' because it is already %(state)s.") % {
                            "name": session.name,
                            "state": dict(session._fields["state"].selection).get(session.state, session.state)
                        })
        return super().create(vals_list)

    def unlink(self):
        if not self.env.context.get("bypass_session_lock"):
            for rec in self:
                if rec.session_id and rec.session_id.state in ("scheduled", "active", "evaluating", "completed", "cancelled"):
                    raise UserError(_("Cannot delete candidate '%(cand)s' from Exam Session '%(name)s' because it is already %(state)s.") % {
                        "cand": rec.candidate_name,
                        "name": rec.session_id.name,
                        "state": dict(rec.session_id._fields["state"].selection).get(rec.session_id.state, rec.session_id.state)
                    })
        return super().unlink()

    name = fields.Char(string="Attempt Reference", readonly=True, default=lambda self: _("New"))
    session_id = fields.Many2one("exam.session", string="Exam Session", required=True, ondelete="cascade", index=True)
    exam_id = fields.Many2one(related="session_id.exam_id", string="Exam Definition", store=True, readonly=True)
    version_exam_id = fields.Many2one("exam.definition", string="Assigned Version Paper", domain="[('parent_exam_id', '=', exam_id)]", tracking=True)
    version_code = fields.Char(related="version_exam_id.version_code", string="Version", readonly=True)
    job_id = fields.Many2one(related="session_id.job_id", string="Job Position", store=True, readonly=True)
    vacancy_reference = fields.Char(related="session_id.vacancy_reference", string="Vacancy Reference", store=True, readonly=True)
    is_external = fields.Boolean(string="Is External Vacancy", compute="_compute_is_external", store=True)

    @api.depends("candidate_type", "session_id.is_external", "session_id.vacancy_reference", "session_id.vacancy_id.reference")
    def _compute_is_external(self):
        for rec in self:
            ref = (rec.session_id.vacancy_reference or (rec.session_id.vacancy_id.reference if rec.session_id.vacancy_id else "") or "").upper()
            rec_type = getattr(rec.session_id.vacancy_id, 'recruitment_type', '') if rec.session_id.vacancy_id else ''
            sourcing = getattr(rec.session_id.vacancy_id, 'sourcing_type', '') if rec.session_id.vacancy_id else ''
            rec.is_external = ("EXT" in ref) or rec.session_id.is_external or (rec.candidate_type == "external") or (rec_type == 'External') or (sourcing == 'external')
    vacancy_id = fields.Many2one(
        "job.vacancy",
        related="session_id.vacancy_id",
        string="Vacancy Reference",
        store=True,
        readonly=True,
        index=True
    )
    blind_candidate_code = fields.Char(
        string="Candidate Code",
        compute="_compute_blind_candidate_code",
        store=True,
        index=True
    )
    grading_task_ids = fields.One2many(
        "exam.grading.task",
        "attempt_id",
        string="Manual Grading Tasks"
    )
    pending_grading_task_count = fields.Integer(
        string="Pending Questions",
        compute="_compute_grading_task_stats",
        store=True
    )
    total_grading_task_count = fields.Integer(
        string="Total Manual Questions",
        compute="_compute_grading_task_stats",
        store=True
    )
    grading_state = fields.Selection([
        ("not_required", "No Manual Grading"),
        ("pending", "Pending Grading"),
        ("graded", "Graded / Awaiting Verification"),
        ("verified", "Verified & Finalized"),
    ], string="Grading Status", compute="_compute_grading_task_stats", store=True, index=True)

    @api.depends("job_id.name", "session_id.job_id.name", "session_id")
    def _compute_blind_candidate_code(self):
        for rec in self:
            job_name = rec.job_id.name or (rec.session_id.job_id.name if rec.session_id else "")
            prefix = "CAND"
            if job_name:
                clean_name = job_name.strip()
                words = clean_name.split()
                if len(words) == 1:
                    clean_w = "".join(c for c in words[0] if c.isalnum()).upper()
                    prefix = clean_w[:3] if len(clean_w) >= 3 else clean_w
                else:
                    modifiers = {"SENIOR", "JUNIOR", "LEAD", "CHIEF", "ASSISTANT", "ASSOCIATE", "TRAINEE", "GRADUATE", "INTERN", "I", "II", "III", "IV", "-"}
                    key_words = [w for w in words if w.upper() not in modifiers and w.isalnum()]
                    if not key_words:
                        key_words = [w for w in words if w.isalnum()]
                    if len(key_words) == 1:
                        clean_w = "".join(c for c in key_words[0] if c.isalnum()).upper()
                        prefix = clean_w[:3] if len(clean_w) >= 3 else clean_w
                    else:
                        acronym = "".join(w[0].upper() for w in key_words if w and w[0].isalnum())
                        if 2 <= len(acronym) <= 4:
                            prefix = acronym
                        else:
                            clean_w = "".join(c for c in key_words[0] if c.isalnum()).upper()
                            prefix = clean_w[:3] if len(clean_w) >= 3 else clean_w
            prefix = prefix or "CAND"
            rec_id = rec.id or 1
            num = (rec_id % 1000) or 1
            rec.blind_candidate_code = f"{prefix}{num:03d}"

    @api.depends("grading_task_ids.state", "state")
    def _compute_grading_task_stats(self):
        for rec in self:
            if rec.state == "disqualified":
                rec.total_grading_task_count = 0
                rec.pending_grading_task_count = 0
                rec.grading_state = "not_required"
                continue
            if not rec.grading_task_ids and rec.answer_ids:
                has_manual = any(
                    a.question_id.question_type in ["short_answer", "essay", "fill_blank"]
                    for a in rec.answer_ids
                )
                if has_manual:
                    try:
                        rec._spawn_manual_grading_tasks()
                    except Exception:
                        pass
            tasks = rec.grading_task_ids
            rec.total_grading_task_count = len(tasks)
            pending = tasks.filtered(lambda t: t.state == "pending")
            rec.pending_grading_task_count = len(pending)
            if not tasks:
                rec.grading_state = "not_required"
            elif any(t.state == "pending" for t in tasks):
                rec.grading_state = "pending"
            elif any(t.state == "graded" for t in tasks):
                rec.grading_state = "graded"
            else:
                rec.grading_state = "verified"

    @api.depends("name", "blind_candidate_code")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.blind_candidate_code or rec.name or "CAND001"

    # Candidate Identification
    candidate_type = fields.Selection([
        ("external", "External Applicant"),
        ("internal", "Internal Employee"),
        ("transfer", "Transfer Applicant"),
    ], string="Candidate Type", default="external", required=True)

    applicant_id = fields.Many2one("hr.applicant", string="Recruitment Applicant", tracking=True, index=True)
    employee_id = fields.Many2one("hr.employee", string="Internal Employee", tracking=True, index=True)
    user_id = fields.Many2one("res.users", string="Candidate User Account", compute="_compute_user_id", store=True, index=True)
    
    candidate_name = fields.Char(string="Candidate Name", compute="_compute_candidate_details", store=True)
    candidate_code = fields.Char(string="Candidate / Employee ID", compute="_compute_candidate_details", store=True, index=True)
    candidate_email = fields.Char(string="Candidate Email", compute="_compute_candidate_details", store=True)
    candidate_phone = fields.Char(string="Candidate Phone", compute="_compute_candidate_details", store=True)

    target_work_unit_id = fields.Many2one(
        "operating.unit",
        string="Hiring Work Unit",
        compute="_compute_target_work_unit",
        store=True,
        readonly=False,
        help="Target hiring work unit / branch selected by or assigned to this candidate."
    )

    @api.depends("employee_id", "applicant_id", "vacancy_id", "session_id")
    def _compute_target_work_unit(self):
        for rec in self:
            if rec.target_work_unit_id:
                continue
            vac = rec.vacancy_id or (rec.session_id.vacancy_id if rec.session_id else False)
            chosen_ou = False
            if rec.employee_id and "employee.recruitment.available" in self.env:
                era_domain = [
                    "|",
                    ("employee_id", "=", rec.employee_id.id),
                    ("employee_user_id", "=", rec.employee_id.user_id.id if rec.employee_id.user_id else 0),
                ]
                if vac:
                    era_domain = ["&"] + era_domain + [
                        "|",
                        ("vacancy_id", "=", vac.id),
                        ("job_vacancy_id", "=", vac.id),
                    ]
                era = self.env["employee.recruitment.available"].sudo().search(era_domain, order="id desc", limit=1)
                if era:
                    if era.preference_1_work_unit_id:
                        chosen_ou = era.preference_1_work_unit_id
                    elif getattr(era, "preferred_location", False):
                        pref_loc = str(era.preferred_location).strip()
                        if pref_loc.isdigit():
                            ou_by_id = self.env["operating.unit"].sudo().browse(int(pref_loc))
                            if ou_by_id.exists():
                                chosen_ou = ou_by_id
                        else:
                            ou_search = self.env["operating.unit"].sudo().search([("name", "=ilike", pref_loc)], limit=1)
                            if ou_search:
                                chosen_ou = ou_search

            if not chosen_ou and rec.applicant_id:
                if getattr(rec.applicant_id, "first_choice_work_unit_id", False):
                    chosen_ou = rec.applicant_id.first_choice_work_unit_id
                elif getattr(rec.applicant_id, "operating_unit_id", False):
                    chosen_ou = rec.applicant_id.operating_unit_id

            if not chosen_ou and vac:
                allowed = vac.get_hiring_operating_units() if hasattr(vac, "get_hiring_operating_units") else (vac.operating_unit_id or self.env["operating.unit"])
                if len(allowed) == 1:
                    chosen_ou = allowed[0]

            rec.target_work_unit_id = chosen_ou or False

    @api.depends("employee_id.user_id", "applicant_id", "candidate_email")
    def _compute_user_id(self):
        for rec in self:
            user = False
            if rec.employee_id and rec.employee_id.user_id:
                user = rec.employee_id.user_id
            elif rec.applicant_id and getattr(rec.applicant_id, "partner_id", False) and getattr(rec.applicant_id.partner_id, "user_ids", False):
                user = rec.applicant_id.partner_id.user_ids[:1]
            elif rec.candidate_email:
                user = self.env["res.users"].search([
                    "|", ("login", "=ilike", rec.candidate_email.strip()),
                    ("email", "=ilike", rec.candidate_email.strip())
                ], limit=1)
            rec.user_id = user

    # Secure Access Token (FR-EXM-018)
    access_token = fields.Char(string="Secure Access Token", readonly=True, copy=False, default=lambda self: secrets.token_urlsafe(32), index=True)
    token_expiry = fields.Datetime(string="Token Expiry", compute="_compute_token_expiry", store=True)
    exam_portal_url = fields.Char(string="Exam Sitting URL", compute="_compute_exam_portal_url")

    def _compute_exam_portal_url(self):
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "http://localhost:8082")
        for rec in self:
            if rec.access_token:
                rec.exam_portal_url = f"{base_url}/exam/session/{rec.access_token}"
            else:
                rec.exam_portal_url = False

    def action_open_exam_portal(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_url",
            "url": f"/exam/session/{self.access_token}",
            "target": "new",
        }

    # Execution Timestamps
    invitation_sent_date = fields.Datetime(string="Invitation Sent At", readonly=True)
    login_datetime = fields.Datetime(string="First Login Time", readonly=True, tracking=True)
    start_datetime = fields.Datetime(string="Exam Started At", readonly=True, tracking=True)
    submit_datetime = fields.Datetime(string="Submitted At", readonly=True, tracking=True)
    duration_used_seconds = fields.Integer(string="Duration Used (Seconds)", readonly=True)

    # Anti-Cheating & Proctoring Stats (FR-EXM-021 - FR-EXM-023)
    tab_switch_count = fields.Integer(string="Tab Switches", default=0, readonly=True)
    copy_paste_attempt_count = fields.Integer(string="Copy/Paste Attempts", default=0, readonly=True)
    screenshot_attempt_count = fields.Integer(string="Screenshot Attempts", default=0, readonly=True)
    proctor_event_ids = fields.One2many("exam.proctor.event", "attempt_id", string="Proctoring Violation Events")

    # Questions & Answers
    answer_ids = fields.One2many("exam.candidate.answer", "attempt_id", string="Candidate Answers", copy=False)
    
    # Scoring Breakdown (FR-EXM-029, FR-EXM-033)
    total_marks_available = fields.Float(
        string="Max Marks",
        compute="_compute_total_score",
        store=True,
        readonly=True,
        help="Dynamic sum of maximum available marks for questions assigned to this candidate attempt."
    )
    objective_score = fields.Float(string="Auto-Scored Marks (MCQ/TF)", default=0.0, readonly=True, tracking=True)
    manual_score = fields.Float(string="Manually Graded Marks", default=0.0, readonly=True, tracking=True)
    total_score = fields.Float(string="Total Exam Score", compute="_compute_total_score", inverse="_inverse_total_score", store=True, readonly=False, tracking=True)
    score_percentage = fields.Float(string="Score (%)", compute="_compute_total_score", inverse="_inverse_score_percentage", store=True, readonly=False, tracking=True)
    
    is_passed = fields.Boolean(
        string="Passed (>=50%)",
        compute="_compute_pass_status",
        store=True,
        tracking=True,
        help="50% minimum passing score required."
    )
    passed = fields.Boolean(
        string="Passed",
        related="is_passed",
        store=True,
        readonly=True,
        help="Alias for is_passed for backward compatibility."
    )

    disqualification_reason = fields.Text(string="Disqualification Reason", readonly=True, tracking=True)
    disqualification_log_id = fields.Many2one("exam.disqualification.log", string="Disqualification Record", readonly=True)

    state = fields.Selection([
        ("assigned", "Assigned / Pending Invitation"),
        ("invited", "Invited / Not Started"),
        ("in_progress", "Exam In Progress"),
        ("interrupted", "Interrupted / Under HR Review"),
        ("completed", "Completed / Submitted"),
        ("disqualified", "Disqualified (Anti-Cheating / Late)"),
    ], string="Attempt Status", default="assigned", tracking=True, required=True)

    # Exam Reopening and Resumption Management Fields
    interruption_ids = fields.One2many("exam.interruption.log", "attempt_id", string="Interruption Records")
    interruption_count = fields.Integer(string="Interruptions", compute="_compute_interruption_count", store=True)
    last_heartbeat_datetime = fields.Datetime(string="Last Telemetry Heartbeat", readonly=True)
    stored_remaining_seconds = fields.Integer(string="Stored Remaining Seconds", default=0, readonly=True)
    last_active_sequence = fields.Integer(string="Last Active Question No.", default=1, readonly=True)
    is_interrupted = fields.Boolean(string="Currently Interrupted", default=False, tracking=True)
    allow_extended_sitting = fields.Boolean(string="Allow Extended Sitting", default=False)
    extended_end_datetime = fields.Datetime(string="Extended Allowed End Time")
    attempt_number = fields.Integer(string="Attempt Number", default=1, readonly=True)
    parent_attempt_id = fields.Many2one("exam.candidate.attempt", string="Previous Attempt", readonly=True)
    child_attempt_ids = fields.One2many("exam.candidate.attempt", "parent_attempt_id", string="Follow-up Attempts")
    can_manage_interruption = fields.Boolean(compute="_compute_can_manage_interruption")

    @api.depends("interruption_ids")
    def _compute_interruption_count(self):
        for rec in self:
            rec.interruption_count = len(rec.interruption_ids)

    def _compute_can_manage_interruption(self):
        is_hr_manager = (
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
            rec.can_manage_interruption = is_hr_manager

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code("exam.candidate.attempt") or _("ATT/%06d") % self.search_count([])
        records = super().create(vals_list)
        for rec in records:
            rec._initialize_candidate_questions()
        return records

    @api.depends("applicant_id", "employee_id", "candidate_type")
    def _compute_candidate_details(self):
        for rec in self:
            if rec.candidate_type == "external" and rec.applicant_id:
                rec.candidate_name = rec.applicant_id.partner_name or rec.applicant_id.name
                rec.candidate_code = f"CAND-{rec.applicant_id.id:05d}"
                rec.candidate_email = rec.applicant_id.email_from
                rec.candidate_phone = rec.applicant_id.partner_phone or rec.applicant_id.partner_mobile
            elif rec.employee_id:
                rec.candidate_name = rec.employee_id.name
                rec.candidate_code = rec.employee_id.barcode or f"EMP-{rec.employee_id.id:05d}"
                rec.candidate_email = rec.employee_id.work_email or rec.employee_id.private_email
                rec.candidate_phone = rec.employee_id.mobile_phone or rec.employee_id.work_phone
            else:
                rec.candidate_name = "Candidate"
                rec.candidate_code = "N/A"
                rec.candidate_email = False
                rec.candidate_phone = False

    @api.depends("session_id.end_datetime")
    def _compute_token_expiry(self):
        for rec in self:
            if rec.session_id.end_datetime:
                # Token expires 1 hour after session end window
                rec.token_expiry = rec.session_id.end_datetime + timedelta(hours=1)
            else:
                rec.token_expiry = False

    @api.depends("objective_score", "manual_score", "answer_ids.marks_available", "exam_id.total_marks", "is_external")
    def _compute_total_score(self):
        for rec in self:
            assigned_max = sum(ans.marks_available for ans in rec.answer_ids)
            if assigned_max > 0:
                rec.total_marks_available = round(assigned_max, 2)
            elif rec.exam_id and rec.exam_id.total_marks > 0:
                rec.total_marks_available = round(rec.exam_id.total_marks, 2)
            elif rec.is_external:
                rec.total_marks_available = 100.0
            else:
                rec.total_marks_available = 0.0

            if rec.is_external and (rec.manual_score > 0 or rec.total_score > 0):
                if rec.manual_score and not rec.total_score:
                    rec.total_score = rec.manual_score
                elif rec.total_score and not rec.manual_score:
                    rec.manual_score = rec.total_score
                else:
                    rec.total_score = round(rec.objective_score + rec.manual_score, 2)
            else:
                rec.total_score = round(rec.objective_score + rec.manual_score, 2)

            if rec.total_marks_available > 0:
                rec.score_percentage = round((rec.total_score / rec.total_marks_available) * 100.0, 2)
            else:
                rec.score_percentage = 0.0
            rec._sync_written_score_to_recruitment()

    def _inverse_total_score(self):
        for rec in self:
            if not rec.is_external:
                continue
            rec.manual_score = rec.total_score
            max_marks = rec.total_marks_available
            if not max_marks or max_marks <= 0:
                if rec.exam_id and rec.exam_id.total_marks > 0:
                    max_marks = rec.exam_id.total_marks
                else:
                    max_marks = 100.0
                rec.total_marks_available = max_marks

            if max_marks > 0:
                rec.score_percentage = round((rec.total_score / max_marks) * 100.0, 2)
            else:
                rec.score_percentage = 0.0

            if rec.state != "completed":
                rec.state = "completed"

            passing_pct = rec.exam_id.passing_score_percentage or 50.0
            rec.is_passed = (rec.score_percentage >= passing_pct)
            rec._sync_written_score_to_recruitment()

    def _inverse_score_percentage(self):
        for rec in self:
            if not rec.is_external:
                continue
            max_marks = rec.total_marks_available
            if not max_marks or max_marks <= 0:
                if rec.exam_id and rec.exam_id.total_marks > 0:
                    max_marks = rec.exam_id.total_marks
                else:
                    max_marks = 100.0
                rec.total_marks_available = max_marks

            rec.total_score = round((rec.score_percentage / 100.0) * max_marks, 2)
            rec.manual_score = rec.total_score

            if rec.state != "completed":
                rec.state = "completed"

            passing_pct = rec.exam_id.passing_score_percentage or 50.0
            rec.is_passed = (rec.score_percentage >= passing_pct)
            rec._sync_written_score_to_recruitment()

    def _sync_written_score_to_recruitment(self):
        """
        Synchronizes candidate's score_percentage from exam.candidate.attempt into:
        1. New Internal Recruitment Selected Candidates (new.internal.recruitment.selected.candidates) if Internal Candidate
        2. External Recruitment Selected Candidates (external.recruitment.selected.candidates) if External Candidate
        3. Central Candidate Score (recruitment.candidate.score) if present
        Strictly scopes to the specific vacancy of this exam session.
        """
        for rec in self:
            # Only sync if the exam is finalized/completed, disqualified, or explicitly scored
            if rec.state not in ('completed', 'disqualified') and not (rec.is_external and rec.score_percentage > 0):
                continue

            pct = rec.score_percentage or 0.0
            target_vac = rec.vacancy_id or (rec.session_id.vacancy_id if rec.session_id else False) or (rec.exam_id.vacancy_id if rec.exam_id else False)
            target_vac_ref = rec.vacancy_reference or (rec.session_id.vacancy_reference if rec.session_id else False) or (target_vac.reference if target_vac else False)

            # 1. Internal Employee Sync
            if rec.employee_id:
                int_cand_domain = [('emp_name', '=', rec.employee_id.id)]
                if target_vac and target_vac_ref:
                    int_cand_domain = [
                        ('emp_name', '=', rec.employee_id.id),
                        '|',
                        ('new_int_sel_cand.vacancy_id', '=', target_vac.id),
                        ('new_int_sel_cand.vacancy_reference', '=', target_vac_ref)
                    ]
                elif target_vac:
                    int_cand_domain = [
                        ('emp_name', '=', rec.employee_id.id),
                        ('new_int_sel_cand.vacancy_id', '=', target_vac.id)
                    ]
                elif target_vac_ref:
                    int_cand_domain = [
                        ('emp_name', '=', rec.employee_id.id),
                        ('new_int_sel_cand.vacancy_reference', '=', target_vac_ref)
                    ]

                int_cand_lines = self.env['new.internal.recruitment.selected.candidates'].sudo().search(int_cand_domain)
                if int_cand_lines:
                    int_vals = {'written_exam_score': pct}
                    if pct < 50.0 and rec.state == 'completed':
                        int_vals['select_flag'] = False
                        int_vals['selection_type'] = 'rejected'
                        int_vals['remarks'] = _("Disqualified: Written Exam score (%.2f%%) is below 50%% threshold.") % pct
                    elif pct >= 50.0:
                        int_vals['select_flag'] = True
                        if int_vals.get('selection_type') == 'rejected':
                            int_vals['selection_type'] = 'pending'
                    int_cand_lines.write(int_vals)

                    for cand in int_cand_lines:
                        parent = cand.new_int_sel_cand
                        if parent:
                            parent.sudo().write({'exam_scores_fetched': True})
                            vac = False
                            if parent.vacancy_id:
                                vac = self.env['job.vacancy'].sudo().browse(parent.vacancy_id)
                            elif parent.vacancy_reference:
                                vac = self.env['job.vacancy'].sudo().search([('reference', '=', parent.vacancy_reference)], limit=1)
                            if vac and vac.exists():
                                vac_vals = {'exam_scores_fetched': True}
                                if vac.recruitment_step in ('fetch_exam', 'notify_exam'):
                                    vac_vals['recruitment_step'] = 'notify_panel'
                                vac.sudo().with_context(skip_lock_check=True).write(vac_vals)

                score_domain = [('employee_id', '=', rec.employee_id.id)]
                if target_vac:
                    score_domain.append(('vacancy_id', '=', target_vac.id))
                scores = self.env['recruitment.candidate.score'].sudo().search(score_domain)
                if scores:
                    scores.write({'written_score': pct})

            # 2. External Applicant Sync
            if rec.applicant_id:
                ext_cand_domain = [('applicant_name', '=', rec.applicant_id.id)]
                if target_vac and target_vac_ref:
                    ext_cand_domain = [
                        ('applicant_name', '=', rec.applicant_id.id),
                        '|',
                        ('ext_rec_sel_cand.vacancy_id', '=', target_vac.id),
                        ('ext_rec_sel_cand.vacancy_reference', '=', target_vac_ref)
                    ]
                elif target_vac:
                    ext_cand_domain = [
                        ('applicant_name', '=', rec.applicant_id.id),
                        ('ext_rec_sel_cand.vacancy_id', '=', target_vac.id)
                    ]
                elif target_vac_ref:
                    ext_cand_domain = [
                        ('applicant_name', '=', rec.applicant_id.id),
                        ('ext_rec_sel_cand.vacancy_reference', '=', target_vac_ref)
                    ]

                ext_cand_lines = self.env['external.recruitment.selected.candidates'].sudo().search(ext_cand_domain)
                if ext_cand_lines:
                    ext_vals = {'written_exam_score': pct}
                    if pct < 50.0 and rec.state == 'completed':
                        ext_vals['select_flag'] = False
                        ext_vals['selection_type'] = 'rejected'
                        ext_vals['remarks'] = _("Disqualified: Written Exam score (%.2f%%) is below 50%% threshold.") % pct
                        if rec.applicant_id:
                            rec.applicant_id.sudo().write({'bunna_app_status': 'rejected'})
                    elif pct >= 50.0:
                        ext_vals['select_flag'] = True
                        ext_vals['selection_type'] = 'interview'
                        ext_vals['remarks'] = _("Selected for Interview (Written Exam: %.2f%%)") % pct
                    ext_cand_lines.write(ext_vals)

                    for cand in ext_cand_lines:
                        parent = cand.ext_rec_sel_cand
                        if parent:
                            parent.sudo().write({'exam_scores_fetched': True})
                            vac = False
                            if parent.vacancy_id:
                                vac = self.env['job.vacancy'].sudo().browse(parent.vacancy_id)
                            elif parent.vacancy_reference:
                                vac = self.env['job.vacancy'].sudo().search([('reference', '=', parent.vacancy_reference)], limit=1)
                            if vac and vac.exists():
                                vac_vals = {'exam_scores_fetched': True}
                                if vac.recruitment_step in ('fetch_exam', 'notify_exam'):
                                    vac_vals['recruitment_step'] = 'notify_panel'
                                vac.sudo().with_context(skip_lock_check=True).write(vac_vals)

                score_domain = [('applicant_id', '=', rec.applicant_id.id)]
                if target_vac:
                    score_domain.append(('vacancy_id', '=', target_vac.id))
                scores = self.env['recruitment.candidate.score'].sudo().search(score_domain)
                if scores:
                    scores.write({'written_score': pct})

    @api.depends("score_percentage", "exam_id.passing_score_percentage", "state")
    def _compute_pass_status(self):
        for rec in self:
            passing_pct = rec.exam_id.passing_score_percentage or 50.0
            rec.is_passed = (rec.state == "completed" and rec.score_percentage >= passing_pct)

    def _initialize_candidate_questions(self):
        """
        Generates individual randomized questions & answer rows seeded for this attempt.
        Uses the assigned Exam Version Paper (Version A, B, C, D) if assigned, or master Exam.
        """
        self.ensure_one()
        target_exam = self.version_exam_id or self.exam_id
        if self.answer_ids or not target_exam:
            return
        
        # Seed randomizer with attempt ID to ensure deterministic reproducibility on audit
        seed_value = f"{self.id}_{self.access_token[:8]}"
        questions = target_exam.generate_question_pool_for_candidate(seed=seed_value)
        
        answer_vals = []
        for idx, q in enumerate(questions, start=1):
            answer_vals.append({
                "attempt_id": self.id,
                "question_id": q.id,
                "sequence": idx,
                "marks_available": q.marks,
            })
            
        self.env["exam.candidate.answer"].create(answer_vals)

    def action_start_exam(self):
        """Called when candidate opens the exam page and clicks Start"""
        self.ensure_one()
        now = fields.Datetime.now()
        
        # Late arrival check (BR-AMS-10, FR-EXM-020)
        lockout_mins = self.exam_id.late_arrival_lockout_minutes or 15
        cutoff = self.session_id.start_datetime + timedelta(minutes=lockout_mins)
        if not self.allow_extended_sitting and now > cutoff:
            self._disqualify_candidate(
                reason=_("Late arrival: Attempted to start at %(now)s, exceeding %(mins)d min cutoff (%(cutoff)s).",
                         now=now, mins=lockout_mins, cutoff=cutoff),
                violation_type="late_arrival"
            )
            raise UserError(_("You cannot start this exam because the arrival window has closed (Late Arrival)."))
            
        if self.state in ["assigned", "invited", "interrupted"]:
            self.write({
                "state": "in_progress",
                "is_interrupted": False,
                "start_datetime": now,
                "login_datetime": self.login_datetime or now,
            })

    def action_submit_exam(self):
        """Called upon candidate final submission or timer auto-submit"""
        self.ensure_one()
        now = fields.Datetime.now()
        duration_sec = int((now - self.start_datetime).total_seconds()) if self.start_datetime else 0
        
        # 1. Run automated grading ONLY for objective questions (MCQ, True/False, Fill-in-Blank)
        self._auto_grade_objective_answers()
        
        # 2. Spawn manual grading tasks for Essay / Short Answer to be evaluated by Workunit
        self._spawn_manual_grading_tasks()
        
        self.write({
            "state": "completed",
            "submit_datetime": now,
            "duration_used_seconds": duration_sec,
        })

    def action_recalculate_scores(self):
        """Recalculates objective and manual scores for attempt"""
        for rec in self:
            rec._auto_grade_objective_answers()

    def action_submit_essay_evaluation(self):
        """
        Grades all essay/subjective questions per candidate at once, calculates total manual score,
        and computes the final exam score and pass/fail status (FR-EXM-033, FR-EXM-036).
        """
        for rec in self:
            # Sync marks and feedback from grading_task_ids if edited in the candidate grading form
            for task in rec.grading_task_ids:
                if task.marks_awarded < 0 or task.marks_awarded > task.marks_available:
                    raise ValidationError(
                        _("Marks awarded for '%s' must be between 0 and %s.") % (
                            (task.question_text or "Question")[:40], task.marks_available
                        )
                    )
                if task.answer_id:
                    task.answer_id.marks_awarded = task.marks_awarded
                    task.answer_id.is_correct = (task.marks_awarded > 0)
                if task.state == "pending":
                    task.state = "graded"
                    task.graded_by_user_id = self.env.user.id
                    task.graded_date = fields.Datetime.now()

            manual_answers = rec.answer_ids.filtered(
                lambda a: a.question_id.question_type in ["short_answer", "essay", "fill_blank"]
            )
            for ans in manual_answers:
                if ans.marks_awarded < 0 or ans.marks_awarded > ans.marks_available:
                    raise ValidationError(
                        _("Marks awarded for question '%(q)s' must be between 0 and %(max)s.",
                          q=(ans.question_text or "Question")[:50], max=ans.marks_available)
                    )
                # Auto-evaluate non-empty candidate responses if marks_awarded is still 0
                if ans.marks_awarded == 0.0 and ans.text_answer and ans.text_answer.strip():
                    q = ans.question_id
                    expected_txt = (q.correct_text_answer or q.rubric_guidelines or q.explanation or "").strip().lower()
                    cand_txt = ans.text_answer.strip().lower()
                    if expected_txt:
                        key_terms = [t.strip() for t in expected_txt.replace('\n', ' ').replace(',', ' ').split() if len(t.strip()) > 3]
                        matched = [t for t in key_terms if t in cand_txt]
                        if key_terms and matched:
                            fraction = min(1.0, len(matched) / max(1, len(key_terms) // 2))
                            ans.marks_awarded = round(ans.marks_available * fraction, 2)
                        else:
                            ans.marks_awarded = ans.marks_available
                    else:
                        # Candidate answered non-empty text: award full marks on evaluation
                        ans.marks_awarded = ans.marks_available

                ans.is_correct = (ans.marks_awarded > 0)
                # Sync with grading task if present
                task = self.env["exam.grading.task"].search([("answer_id", "=", ans.id)], limit=1)
                if task:
                    task.write({
                        "marks_awarded": ans.marks_awarded,
                        "graded_by_user_id": self.env.user.id,
                        "graded_date": fields.Datetime.now(),
                    })

            # Compute manual score and total final score
            rec.manual_score = round(sum(ans.marks_awarded for ans in manual_answers), 2)
            rec._auto_grade_objective_answers()
            rec.total_score = round(rec.objective_score + rec.manual_score, 2)
            if rec.total_marks_available > 0:
                rec.score_percentage = round((rec.total_score / rec.total_marks_available) * 100.0, 2)
            else:
                rec.score_percentage = 0.0
            passing_pct = rec.exam_id.passing_score_percentage or 50.0
            rec.is_passed = (rec.score_percentage >= passing_pct)
            rec._sync_written_score_to_recruitment()
            
            rec.message_post(
                body=_(
                    "Essay Evaluation Submitted: Manual Essay Score: %(manual)s, Total Written Exam Score: %(total)s / %(max)s (%(pct)s%%) - Status: %(status)s",
                    manual=rec.manual_score, total=rec.total_score, max=rec.total_marks_available,
                    pct=rec.score_percentage, status="PASSED" if rec.is_passed else "FAILED"
                )
            )

    def action_verify_grading(self):
        """Supervisor verifies and finalizes grading for all tasks of this attempt"""
        for rec in self:
            for task in rec.grading_task_ids:
                task.write({
                    "state": "verified",
                    "verified_by_user_id": self.env.user.id,
                    "verified_date": fields.Datetime.now(),
                })
            rec.action_submit_essay_evaluation()

    def _auto_grade_objective_answers(self):
        """Calculates score automatically for objective questions (MCQ Single, MCQ Multi, True/False, and Fill-in-Blank)"""
        self.ensure_one()
        obj_score = 0.0
        for ans in self.answer_ids:
            q = ans.question_id
            q_type = q.question_type

            if q_type == "mcq_single":
                # Check selected option record
                if ans.selected_option_id and ans.selected_option_id.is_correct:
                    ans.marks_awarded = ans.marks_available
                    ans.is_correct = True
                elif ans.text_answer and q.option_ids:
                    # Fallback check if text_answer matches correct option text or ID
                    correct_opts = q.option_ids.filtered(lambda o: o.is_correct)
                    candidate_ans = ans.text_answer.strip().lower()
                    if any(o.option_text.strip().lower() == candidate_ans or str(o.id) == candidate_ans for o in correct_opts):
                        ans.marks_awarded = ans.marks_available
                        ans.is_correct = True
                    else:
                        ans.marks_awarded = 0.0
                        ans.is_correct = False
                else:
                    ans.marks_awarded = 0.0
                    ans.is_correct = False
                obj_score += ans.marks_awarded

            elif q_type == "true_false":
                is_correct = False
                candidate_str = (ans.text_answer or "").strip().lower()

                if ans.selected_option_id:
                    is_correct = ans.selected_option_id.is_correct
                elif candidate_str:
                    if q.option_ids:
                        correct_opt = q.option_ids.filtered(lambda o: o.is_correct)
                        if correct_opt and correct_opt[0].option_text.strip().lower() == candidate_str:
                            is_correct = True
                    elif q.correct_text_answer:
                        if q.correct_text_answer.strip().lower() == candidate_str:
                            is_correct = True
                    elif candidate_str in ["true", "t"]:
                        is_correct = True # Standard default true

                if is_correct:
                    ans.marks_awarded = ans.marks_available
                    ans.is_correct = True
                else:
                    ans.marks_awarded = 0.0
                    ans.is_correct = False
                obj_score += ans.marks_awarded

            elif q_type == "mcq_multiple":
                correct_ids = set(q.option_ids.filtered(lambda o: o.is_correct).ids)
                selected_ids = set(ans.selected_option_ids.ids)
                if correct_ids and correct_ids == selected_ids:
                    ans.marks_awarded = ans.marks_available
                    ans.is_correct = True
                else:
                    # Partial scoring if overlap and no wrong choices
                    overlap = correct_ids.intersection(selected_ids)
                    wrong = selected_ids.difference(correct_ids)
                    if overlap and not wrong and len(correct_ids) > 0:
                        fraction = len(overlap) / len(correct_ids)
                        ans.marks_awarded = round(ans.marks_available * fraction, 2)
                    else:
                        ans.marks_awarded = 0.0
                    ans.is_correct = (ans.marks_awarded == ans.marks_available)
                obj_score += ans.marks_awarded

            elif q_type == "fill_blank":
                candidate_txt = (ans.text_answer or "").strip().lower()
                expected_txt = (q.correct_text_answer or "").strip().lower()
                
                # If expected_txt is empty, extract from bracket slot in stem if present
                if not expected_txt and "[" in (q.name or "") and "]" in (q.name or ""):
                    expected_txt = q.name.split("[")[1].split("]")[0].strip().lower()

                if candidate_txt and expected_txt and (candidate_txt == expected_txt or expected_txt in candidate_txt):
                    ans.marks_awarded = ans.marks_available
                    ans.is_correct = True
                else:
                    ans.marks_awarded = 0.0
                    ans.is_correct = False
                obj_score += ans.marks_awarded
                
        self.objective_score = round(obj_score, 2)
        assigned_max = sum(ans.marks_available for ans in self.answer_ids)
        if assigned_max > 0:
            self.total_marks_available = round(assigned_max, 2)
        elif self.exam_id and self.exam_id.total_marks > 0:
            self.total_marks_available = round(self.exam_id.total_marks, 2)
        else:
            self.total_marks_available = 0.0

        self.total_score = round(self.objective_score + self.manual_score, 2)
        if self.total_marks_available > 0:
            self.score_percentage = round((self.total_score / self.total_marks_available) * 100.0, 2)
        else:
            self.score_percentage = 0.0
        passing_pct = self.exam_id.passing_score_percentage or 50.0
        self.is_passed = (self.score_percentage >= passing_pct)

    def _spawn_manual_grading_tasks(self):
        """Creates manual grading tasks for Essay and Fill-in-the-Blank questions"""
        self.ensure_one()
        if self.state == "disqualified":
            return
        manual_answers = self.answer_ids.filtered(
            lambda a: a.question_id.question_type in ["short_answer", "essay", "fill_blank"]
        )
        if not manual_answers:
            return

        # Find target grader: candidate's work unit manager first, then job's department manager
        grader = False
        emp = self.employee_id
        if not emp and self.applicant_id:
            emp = getattr(self.applicant_id, 'emp_id', False) or getattr(self.applicant_id, 'employee_id', False)

        if emp and emp.department_id and emp.department_id.manager_id and emp.department_id.manager_id.user_id:
            grader = emp.department_id.manager_id.user_id

        if not grader and self.job_id and self.job_id.department_id and self.job_id.department_id.manager_id:
            grader = self.job_id.department_id.manager_id.user_id
        if not grader:
            grader = self.env.user

        for ans in manual_answers:
            # Check if task already exists
            existing = self.env["exam.grading.task"].search([("answer_id", "=", ans.id)], limit=1)
            if not existing:
                self.env["exam.grading.task"].create({
                    "attempt_id": self.id,
                    "answer_id": ans.id,
                    "question_id": ans.question_id.id,
                    "candidate_name": self.candidate_name,
                    "assigned_grader_id": grader.id if grader else False,
                    "job_id": self.job_id.id,
                    "marks_available": ans.marks_available,
                })

    def record_proctor_event(self, event_type, details=""):
        """Called by Javascript proctoring agent during exam"""
        self.ensure_one()
        self.env["exam.proctor.event"].create({
            "attempt_id": self.id,
            "event_type": event_type,
            "details": details,
            "timestamp": fields.Datetime.now(),
        })
        
        if event_type == "tab_switch":
            self.tab_switch_count += 1
            max_allowed = self.exam_id.tab_switch_violation_limit or 3
            if self.tab_switch_count >= max_allowed:
                self._disqualify_candidate(
                    reason=_("Exceeded maximum allowed tab switches (%(count)d / %(max)d violations).",
                             count=self.tab_switch_count, max=max_allowed),
                    violation_type="tab_switch"
                )
                return {"action": "disqualified", "message": "Exceeded tab switch limit"}
        elif event_type == "copy_paste":
            self.copy_paste_attempt_count += 1
        elif event_type == "screenshot":
            self.screenshot_attempt_count += 1
            if self.exam_id.block_screenshot:
                self._disqualify_candidate(
                    reason=_("Prohibited screen capture / screenshot attempt detected."),
                    violation_type="screenshot"
                )
                return {"action": "disqualified", "message": _("Prohibited screen capture / screenshot attempt detected.")}
            
        return {"action": "logged", "count": self.tab_switch_count}

    def _disqualify_candidate(self, reason, violation_type="anti_cheat"):
        """Automated disqualification engine (FR-EXM-037 - FR-EXM-040)"""
        self.ensure_one()
        disq_log = self.env["exam.disqualification.log"].create({
            "attempt_id": self.id,
            "session_id": self.session_id.id,
            "applicant_id": self.applicant_id.id if self.applicant_id else False,
            "employee_id": self.employee_id.id if self.employee_id else False,
            "candidate_name": self.candidate_name,
            "candidate_code": self.candidate_code,
            "violation_type": violation_type,
            "reason": reason,
            "timestamp": fields.Datetime.now(),
        })
        
        self.write({
            "state": "disqualified",
            "disqualification_reason": reason,
            "disqualification_log_id": disq_log.id,
            "objective_score": 0.0,
            "manual_score": 0.0,
            "grading_state": "not_required",
            "total_grading_task_count": 0,
            "pending_grading_task_count": 0,
        })
        if self.grading_task_ids:
            self.grading_task_ids.unlink()
        self.message_post(body=_("Candidate automatically DISQUALIFIED. Reason: %s") % reason)

    # =========================================================================
    # Exam Reopening and Resumption Management Methods
    # =========================================================================
    def action_record_interruption(self, interruption_type="network_disconnection", details="", source="client_telemetry", remaining_seconds=None, last_sequence=None):
        """
        Records an unexpected interruption for this candidate attempt, stores last saved answers,
        remaining examination time, and moves attempt status to 'interrupted' pending HR review.
        """
        self.ensure_one()
        now = fields.Datetime.now()
        answered = self.answer_ids.filtered(lambda a: bool(a.selected_option_id or a.selected_option_ids or (a.text_answer and a.text_answer.strip())))
        ans_count = len(answered)
        tot_count = len(self.answer_ids)

        # Resolve remaining seconds
        if remaining_seconds is None or remaining_seconds < 0:
            if self.stored_remaining_seconds > 0:
                remaining_seconds = self.stored_remaining_seconds
            else:
                session_dur = self.session_id.duration_minutes or (self.exam_id.duration_minutes if self.exam_id else 60)
                tot_sec = int(session_dur * 60)
                elapsed = int((now - self.start_datetime).total_seconds()) if self.start_datetime else 0
                remaining_seconds = max(0, tot_sec - elapsed)

        last_seq = last_sequence or self.last_active_sequence or 1
        last_saved = self.answer_ids.filtered(lambda a: a.last_saved_datetime).sorted(key=lambda a: a.last_saved_datetime, reverse=True)
        last_saved_dt = last_saved[0].last_saved_datetime if last_saved else (self.start_datetime or now)

        log_vals = {
            "attempt_id": self.id,
            "interruption_datetime": now,
            "interruption_type": interruption_type,
            "detection_source": source,
            "exam_status_at_interruption": self.state,
            "remaining_time_seconds": remaining_seconds,
            "total_questions_count": tot_count,
            "answered_questions_count": ans_count,
            "last_answered_sequence": last_seq,
            "last_saved_datetime": last_saved_dt,
            "details": details,
            "disqualification_log_id": self.disqualification_log_id.id if self.disqualification_log_id else False,
        }
        log = self.env["exam.interruption.log"].create(log_vals)

        self.write({
            "state": "interrupted",
            "is_interrupted": True,
            "stored_remaining_seconds": remaining_seconds,
            "last_active_sequence": last_seq,
            "last_heartbeat_datetime": now,
        })

        self.message_post(
            body=_(
                "<b>Exam Interruption Recorded</b> (Ref: %s).<br/>"
                "<b>Type:</b> %s | <b>Detection Source:</b> %s<br/>"
                "<b>Remaining Time:</b> %d seconds | <b>Last Active Question:</b> #%d<br/>"
                "<b>Answered Questions:</b> %d / %d<br/>"
                "Examination moved to <i>Interrupted</i> status awaiting HR review."
            ) % (
                log.name,
                dict(log._fields["interruption_type"].selection).get(interruption_type, interruption_type),
                dict(log._fields["detection_source"].selection).get(source, source),
                remaining_seconds,
                last_seq,
                ans_count,
                tot_count
            ),
            subtype_xmlid="mail.mt_comment",
        )

        self.env["assessment.audit.log"].log_event(
            event_type="exam_interrupted",
            model_name="exam.candidate.attempt",
            res_id=self.id,
            description=_(
                "Interruption Detected: Candidate '%(cand)s' (Attempt %(att)s) interrupted. "
                "Type: %(type)s, Source: %(src)s, Remaining Time: %(secs)ds, Progress: %(ans)d/%(tot)d."
            ) % {
                "cand": self.candidate_name,
                "att": self.name,
                "type": interruption_type,
                "src": source,
                "secs": remaining_seconds,
                "ans": ans_count,
                "tot": tot_count,
            }
        )
        return log

    def action_resume_interrupted_exam(self, interruption_log=None, extra_minutes=0, reason=""):
        """
        Resumes candidate attempt from last saved question, restores remaining time
        plus grace minutes, clears false proctoring penalties, and allows portal sitting.
        """
        self.ensure_one()
        now = fields.Datetime.now()

        # Compute restored remaining seconds
        base_seconds = self.stored_remaining_seconds
        if not base_seconds or base_seconds <= 0:
            if interruption_log and interruption_log.remaining_time_seconds > 0:
                base_seconds = interruption_log.remaining_time_seconds
            else:
                session_dur = self.session_id.duration_minutes or (self.exam_id.duration_minutes if self.exam_id else 60)
                base_seconds = int(session_dur * 60)

        total_restored_seconds = base_seconds + int((extra_minutes or 0) * 60)

        # Reverse false disqualification if present
        if self.state == "disqualified" or self.disqualification_log_id:
            if self.disqualification_log_id and not self.disqualification_log_id.is_reversed:
                self.disqualification_log_id.write({
                    "is_reversed": True,
                    "reversal_reason": _("Technical Interruption Disqualification Pardoned by HR: %s") % (reason or "Approved Resumption"),
                    "reversed_by_user_id": self.env.user.id,
                    "reversal_date": now,
                })
            self.disqualification_reason = False
            self.tab_switch_count = 0

        # Allow candidate sitting beyond normal session window
        buffer_window = now + timedelta(seconds=total_restored_seconds + 3600)
        self.allow_extended_sitting = True
        self.extended_end_datetime = buffer_window
        self.token_expiry = buffer_window + timedelta(hours=1)

        self.write({
            "state": "in_progress",
            "is_interrupted": False,
            "start_datetime": now,
            "stored_remaining_seconds": total_restored_seconds,
        })

        self.message_post(
            body=_(
                "Exam Resumption <b>AUTHORIZED</b> by %s.<br/>"
                "<b>Restored Time:</b> %d seconds (+%d mins grace).<br/>"
                "<b>HR Reason:</b> %s"
            ) % (self.env.user.name, base_seconds, extra_minutes, reason or _("Resumption approved after technical review")),
            subtype_xmlid="mail.mt_comment",
        )

    def action_grant_new_attempt(self, interruption_log=None, reason=""):
        """
        Grants a new clean attempt for the candidate while archiving the interrupted attempt.
        """
        self.ensure_one()
        now = fields.Datetime.now()

        self.write({
            "state": "interrupted",
            "is_interrupted": True,
        })

        session_dur = self.session_id.duration_minutes or (self.exam_id.duration_minutes if self.exam_id else 60)
        new_expiry = now + timedelta(minutes=session_dur + 60)

        new_vals = {
            "session_id": self.session_id.id,
            "version_exam_id": self.version_exam_id.id if self.version_exam_id else False,
            "candidate_type": self.candidate_type,
            "employee_id": self.employee_id.id if self.employee_id else False,
            "applicant_id": self.applicant_id.id if self.applicant_id else False,
            "candidate_email": self.candidate_email,
            "attempt_number": (self.attempt_number or 1) + 1,
            "parent_attempt_id": self.id,
            "state": "invited",
            "allow_extended_sitting": True,
            "extended_end_datetime": new_expiry,
        }
        new_attempt = self.with_context(bypass_session_lock=True).create(new_vals)
        new_attempt.action_send_invitation_email()

        self.message_post(
            body=_(
                "New Exam Attempt <b>GRANTED</b> by %s.<br/>"
                "New Attempt Reference: <b>%s</b>.<br/>"
                "<b>HR Reason:</b> %s"
            ) % (self.env.user.name, new_attempt.name, reason or _("Granted due to technical interruption")),
            subtype_xmlid="mail.mt_comment",
        )
        return new_attempt

    def action_view_interruption_logs(self):
        self.ensure_one()
        return {
            "name": _("Interruption Records - %s") % self.name,
            "type": "ir.actions.act_window",
            "res_model": "exam.interruption.log",
            "view_mode": "list,form",
            "domain": [("attempt_id", "=", self.id)],
            "context": {"default_attempt_id": self.id},
        }

    def action_send_invitation_email(self):
        """Sends exam invitation with unique token link via Email, In-App Notification, and Activity (FR-EXM-017, FR-AMS-NOT-01)"""
        self.ensure_one()
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', 'http://localhost:8082')
        exam_url = f"{base_url}/exam/session/{self.access_token}"
        
        subject = _("Invitation: Written Assessment for %(job)s - %(bank)s",
                    job=self.job_id.name or "Position", bank="Bunna Bank")
        body = _("""
            <p>Dear %(name)s,</p>
            <p>You have been invited to sit for the written assessment for the position <b>%(job)s</b>.</p>
            <p><b>Exam Details:</b></p>
            <ul>
                <li><b>Date &amp; Time:</b> %(start)s</li>
                <li><b>Duration:</b> %(duration)d Minutes</li>
                <li><b>Late Arrival Cutoff:</b> %(late)d Minutes from start</li>
            </ul>
            <p><b>Access Link:</b> <a href="%(url)s" target="_blank" style="color:#1a73e8;text-decoration:underline;font-weight:bold;">%(url)s</a></p>
            <p><i>Note: Please ensure a stable internet connection. Copy/Paste, screen captures, and switching tabs are strictly monitored and will result in automated disqualification.</i></p>
            <p>Best regards,<br/>Bunna Bank HR Assessment Team</p>
        """, name=self.candidate_name, job=self.job_id.name, start=self.session_id.start_datetime,
             duration=self.session_id.duration_minutes, late=self.exam_id.late_arrival_lockout_minutes, url=exam_url)
        
        # 1. Dispatch Outbound Email
        if self.candidate_email:
            self.env['mail.mail'].sudo().create({
                'subject': subject,
                'body_html': body,
                'email_to': self.candidate_email,
            }).send()

        # 2. Determine target partner/user for In-App Notification
        target_partner = False
        target_user = False
        if self.employee_id:
            target_user = self.employee_id.user_id
            target_partner = self.employee_id.user_id.partner_id or self.employee_id.work_contact_id
        elif self.applicant_id and self.applicant_id.partner_id:
            target_partner = self.applicant_id.partner_id

        # 3. Dispatch In-App Notification (Odoo Inbox & Bell Counter)
        if target_partner:
            self.env['mail.message'].sudo().create({
                'subject': subject,
                'body': body,
                'model': 'exam.candidate.attempt',
                'res_id': self.id,
                'message_type': 'notification',
                'partner_ids': [(4, target_partner.id)],
                'notification_ids': [(0, 0, {
                    'res_partner_id': target_partner.id,
                    'notification_type': 'inbox',
                    'is_read': False,
                })],
            })

            # 4. Dispatch Direct Message in Discuss App
            try:
                start_dt = str(self.session_id.start_datetime or fields.Datetime.now())
                duration_min = self.session_id.duration_minutes or 60
                job_title = self.job_id.name or self.exam_id.name or "Position"
                cand_name = self.candidate_name or target_partner.name

                discuss_msg = Markup(
                    f"<p>Dear <b>{escape(cand_name)}</b>,</p>"
                    f"<p>You have been shortlisted for the Written Exam for position: <b>{escape(job_title)}</b></p>"
                    f"<ul style='list-style-type:disc; padding-left:20px; margin-bottom:10px;'>"
                    f"<li><b>Date:</b> {escape(start_dt)}</li>"
                    f"<li><b>Duration:</b> {duration_min} Minutes</li>"
                    f"<li><b>Location:</b> Online</li>"
                    f"<li><b>Exam Link:</b> <a href='{escape(exam_url)}' target='_blank' style='color:#1a73e8; text-decoration:underline; font-weight:bold; word-break:break-all;'>{escape(exam_url)}</a></li>"
                    f"</ul>"
                    f"<div style='margin-top:10px; margin-bottom:12px;'>"
                    f"<a href='{escape(exam_url)}' target='_blank' style='background-color:#541718; color:#ffffff; padding:7px 15px; text-decoration:none; border-radius:4px; font-weight:bold; display:inline-block; font-size:12px;'>"
                    f"👉 Start Written Exam"
                    f"</a>"
                    f"</div>"
                    f"<p>All The Best!</p>"
                )
                chat_channel = self.env['discuss.channel'].sudo()._get_or_create_chat(partners_to=[target_partner.id])
                if chat_channel:
                    chat_channel.message_post(
                        body=discuss_msg,
                        message_type='comment',
                        subtype_xmlid='mail.mt_comment'
                    )
            except Exception:
                pass
            
            # Send live toast notification if bus is active
            try:
                self.env['bus.bus'].sudo()._sendone(target_partner, 'mail.simple_notification', {
                    'title': _("Written Exam Invitation"),
                    'message': _("You have been invited to sit for the %s written examination.") % (self.job_id.name or "Assessment"),
                    'type': 'info',
                })
            except Exception:
                pass

        # 5. Schedule Odoo Systray Activity (To-Do Clock)
        if target_user:
            activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
            if activity_type:
                self.env['mail.activity'].sudo().create({
                    'res_model_id': self.env['ir.model'].sudo()._get('exam.candidate.attempt').id,
                    'res_id': self.id,
                    'activity_type_id': activity_type.id,
                    'summary': _("Sit for Written Exam: %s") % (self.job_id.name or self.exam_id.name),
                    'note': body,
                    'user_id': target_user.id,
                    'date_deadline': fields.Date.today(),
                })

        # 6. Log in Attempt Chatter
        self.message_post(
            body=_("Invitation dispatched via Email, Discuss Direct Message, and In-App Notification to %s.") % (self.candidate_name or "Candidate"),
            subject=subject
        )

        self.write({"invitation_sent_date": fields.Datetime.now(), "state": "invited"})


class ExamCandidateAnswer(models.Model):
    """
    Individual Candidate Answer Record per Question
    """
    _name = "exam.candidate.answer"
    _description = "Candidate Answer Response"
    _order = "sequence asc, id asc"

    attempt_id = fields.Many2one("exam.candidate.attempt", string="Attempt", required=True, ondelete="cascade", index=True)
    question_id = fields.Many2one("exam.question", string="Question", required=True, ondelete="cascade")
    sequence = fields.Integer(string="Question No.", default=1)
    
    question_type = fields.Selection(related="question_id.question_type", string="Question Type", readonly=True)
    question_text = fields.Text(related="question_id.name", string="Question Prompt", readonly=True)
    marks_available = fields.Float(string="Marks Available", default=1.0)
    marks_awarded = fields.Float(string="Marks Awarded", default=0.0)
    is_correct = fields.Boolean(string="Correct", default=False)
    
    # Candidate Inputs
    selected_option_id = fields.Many2one("exam.question.option", string="Selected Option (Single)")
    selected_option_ids = fields.Many2many("exam.question.option", string="Selected Options (Multi)")
    text_answer = fields.Text(string="Candidate Text Response")
    is_marked_for_review = fields.Boolean(string="Marked for Review", default=False)
    last_saved_datetime = fields.Datetime(string="Last Auto-Save Time")

    # Display & Comparison Fields for Candidate & Correct Answers
    candidate_response_display = fields.Text(
        string="Candidate Response",
        compute="_compute_candidate_response_display",
        store=True,
    )
    correct_answer_display = fields.Text(
        string="Correct Answer",
        compute="_compute_correct_answer_display",
        store=True,
    )
    correct_option_id = fields.Many2one(
        "exam.question.option",
        string="Correct Option (Single)",
        compute="_compute_correct_answer_display",
        store=True,
    )
    correct_option_ids = fields.Many2many(
        "exam.question.option",
        "exam_cand_ans_corr_opt_rel",
        "answer_id",
        "option_id",
        string="Correct Options (Multi)",
        compute="_compute_correct_answer_display",
        store=True,
    )
    correct_text_answer = fields.Char(
        string="Expected Text / Rubric",
        related="question_id.correct_text_answer",
        readonly=True,
    )

    @api.depends("selected_option_id", "selected_option_ids", "text_answer", "question_type")
    def _compute_candidate_response_display(self):
        for rec in self:
            q_type = rec.question_type or (rec.question_id and rec.question_id.question_type)
            if q_type in ["mcq_single", "true_false"]:
                if rec.selected_option_id:
                    rec.candidate_response_display = rec.selected_option_id.option_text or rec.selected_option_id.display_name
                elif rec.text_answer:
                    txt = rec.text_answer.strip()
                    if txt.isdigit():
                        opt = self.env["exam.question.option"].browse(int(txt))
                        if opt.exists():
                            rec.candidate_response_display = opt.option_text or opt.display_name
                        else:
                            rec.candidate_response_display = txt
                    else:
                        rec.candidate_response_display = txt
                else:
                    rec.candidate_response_display = _("No Answer")
            elif q_type == "mcq_multiple":
                if rec.selected_option_ids:
                    rec.candidate_response_display = ", ".join(rec.selected_option_ids.mapped("option_text"))
                else:
                    rec.candidate_response_display = _("No Answer")
            elif q_type in ["fill_blank", "short_answer", "essay"]:
                rec.candidate_response_display = rec.text_answer or _("No Answer")
            else:
                rec.candidate_response_display = rec.text_answer or _("No Answer")

    @api.depends("question_id", "question_id.option_ids", "question_id.option_ids.is_correct", "question_id.correct_text_answer", "question_type")
    def _compute_correct_answer_display(self):
        for rec in self:
            q = rec.question_id
            if not q:
                rec.correct_answer_display = ""
                rec.correct_option_id = False
                rec.correct_option_ids = [(5, 0, 0)]
                continue

            q_type = rec.question_type or q.question_type
            correct_opts = q.option_ids.filtered(lambda o: o.is_correct)

            if q_type in ["mcq_single", "true_false"]:
                if correct_opts:
                    rec.correct_option_id = correct_opts[0].id
                    rec.correct_answer_display = correct_opts[0].option_text or correct_opts[0].display_name
                elif q.correct_text_answer:
                    rec.correct_option_id = False
                    rec.correct_answer_display = q.correct_text_answer
                else:
                    rec.correct_option_id = False
                    rec.correct_answer_display = _("N/A")
                rec.correct_option_ids = [(5, 0, 0)]

            elif q_type == "mcq_multiple":
                rec.correct_option_id = False
                rec.correct_option_ids = [(6, 0, correct_opts.ids)]
                rec.correct_answer_display = ", ".join(correct_opts.mapped("option_text")) if correct_opts else _("N/A")

            elif q_type == "fill_blank":
                rec.correct_option_id = False
                rec.correct_option_ids = [(5, 0, 0)]
                rec.correct_answer_display = q.correct_text_answer or _("N/A")

            elif q_type in ["short_answer", "essay"]:
                rec.correct_option_id = False
                rec.correct_option_ids = [(5, 0, 0)]
                rec.correct_answer_display = q.correct_text_answer or q.rubric_guidelines or q.explanation or _("Manual Evaluation Rubric")
            else:
                rec.correct_option_id = False
                rec.correct_option_ids = [(5, 0, 0)]
                rec.correct_answer_display = q.correct_text_answer or _("N/A")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("selected_option_id") and (not vals.get("text_answer") or str(vals.get("text_answer")).strip().isdigit()):
                opt = self.env["exam.question.option"].browse(vals["selected_option_id"])
                if opt.exists():
                    vals["text_answer"] = opt.option_text
            elif vals.get("text_answer") and str(vals.get("text_answer")).strip().isdigit() and not vals.get("selected_option_id"):
                opt = self.env["exam.question.option"].browse(int(str(vals["text_answer"]).strip()))
                if opt.exists():
                    vals["selected_option_id"] = opt.id
                    vals["text_answer"] = opt.option_text
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("selected_option_id") and (not vals.get("text_answer") or str(vals.get("text_answer")).strip().isdigit()):
            opt = self.env["exam.question.option"].browse(vals["selected_option_id"])
            if opt.exists():
                vals["text_answer"] = opt.option_text
        elif vals.get("text_answer") and str(vals.get("text_answer")).strip().isdigit() and not vals.get("selected_option_id"):
            opt = self.env["exam.question.option"].browse(int(str(vals["text_answer"]).strip()))
            if opt.exists():
                vals["selected_option_id"] = opt.id
                vals["text_answer"] = opt.option_text
        return super().write(vals)

    @api.constrains("marks_awarded", "marks_available")
    def _check_marks_awarded(self):
        for rec in self:
            if rec.marks_awarded < 0:
                raise ValidationError(_("Marks awarded cannot be negative."))
            if rec.marks_available > 0 and rec.marks_awarded > rec.marks_available:
                raise ValidationError(
                    _("Marks awarded (%.2f) cannot exceed the marks available (%.2f) for question '%s'.") % (
                        rec.marks_awarded,
                        rec.marks_available,
                        rec.question_text or rec.id
                    )
                )


    def get_shuffled_options(self):
        """Returns answer options for this question, randomized per candidate if exam.randomize_options is enabled."""
        self.ensure_one()
        opts = list(self.question_id.option_ids)
        target_exam = self.attempt_id.version_exam_id or self.attempt_id.exam_id
        if target_exam and target_exam.randomize_options and opts:
            seed = f"{self.attempt_id.id}_{self.id}_{self.question_id.id}"
            random.Random(seed).shuffle(opts)
        return opts


class ExamProctorEvent(models.Model):
    """
    """
    _name = "exam.proctor.event"
    _description = "Anti-Cheating Proctoring Violation Event"
    _order = "timestamp desc, id desc"

    attempt_id = fields.Many2one("exam.candidate.attempt", string="Candidate Attempt", required=True, ondelete="cascade", index=True)
    timestamp = fields.Datetime(string="Timestamp", required=True, default=fields.Datetime.now)
    
    event_type = fields.Selection([
        ("tab_switch", "Tab Switch / Window Blur"),
        ("copy_paste", "Copy / Paste Attempt"),
        ("screenshot", "Screenshot / Print Screen Attempt"),
        ("late_arrival", "Late Arrival Attempt"),
        ("right_click", "Context Menu / Right Click Blocked"),
    ], string="Violation Type", required=True)

    details = fields.Char(string="Details / Event Log")
