# -*- coding: utf-8 -*-

from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError


class AssessmentResultPublication(models.Model):

    _name = "assessment.result.publication"
    _description = "Assessment Result Publication Batch"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "publication_date desc, id desc"

    name = fields.Char(string="Publication Title", required=True, tracking=True)
    code = fields.Char(string="Publication Code", readonly=True, default=lambda self: _("New"))

    publication_category = fields.Selection([
        ("recruitment_exam", "Written Exam Shortlist / Results"),
        ("interview_result", "Interview Evaluation Results"),
        ("final_selection", "Final Composite Selection List"),
        ("transfer_result", "Transfer Assessment Results"),
        ("promotion_result", "Promotion Assessment Results"),
    ], string="Publication Category", default="final_selection", required=True, tracking=True)

    job_id = fields.Many2one("hr.job", string="Job Position", required=False, index=True)
    vacancy_id = fields.Many2one("job.vacancy", string="Job Vacancy", index=True)
    vacancy_reference = fields.Char(related="vacancy_id.reference", string="Vacancy Reference", store=True, readonly=True)
    recruitment_type = fields.Selection([
        ("internal", "Internal Recruitment"),
        ("external", "External Recruitment"),
        ("lateral", "Lateral / Transfer"),
    ], string="Recruitment Type", compute="_compute_vacancy_metadata", store=True)
    assessment_completion_status = fields.Selection([
        ("in_progress", "Assessments In Progress"),
        ("ranking_completed", "Ranking Completed"),
        ("minute_pending", "Minute Pending Approval"),
        ("minute_approved", "Approved & Finalized"),
        ("selection_notified", "Selection Notified / Completed"),
    ], string="Assessment Status", default="ranking_completed", tracking=True)
    last_synced_at = fields.Datetime(string="Last Synced At", readonly=True)

    publication_date = fields.Datetime(string="Publish Date & Time", default=fields.Datetime.now, required=True, tracking=True)
    expiry_date = fields.Datetime(string="Auto-Expiry Date", help="FR-EXM-076: Automatically removes from portal on this date", tracking=True)

    # Line items (candidate assessment history & result rows)
    line_ids = fields.One2many("assessment.result.publication.line", "publication_id", string="Published Candidate Results", copy=True)
    total_candidates = fields.Integer(string="Published Candidates", compute="_compute_total_candidates", store=True)

    # View Tracking & Access Logs (FR-EXM-085)
    view_log_ids = fields.One2many("assessment.publication.view.log", "publication_id", string="Candidate View Logs")
    view_count = fields.Integer(string="Total Views", compute="_compute_view_count")

    # Withdrawal Management (FR-EXM-070)
    is_withdrawn = fields.Boolean(string="Withdrawn", default=False, readonly=True, tracking=True)
    withdrawal_reason = fields.Text(string="Withdrawal Reason", readonly=True, tracking=True)
    withdrawn_by_user_id = fields.Many2one("res.users", string="Withdrawn By", readonly=True)
    withdrawn_date = fields.Datetime(string="Withdrawn Date", readonly=True)

    share_peer_results = fields.Boolean(
        string="Allow Same-Vacancy Peer Results",
        default=False,
        tracking=True,
        help="When enabled by HR, employees who participated in this vacancy can view all candidates' results for this same vacancy only. Otherwise they see only their own result.",
    )

    state = fields.Selection([
        ("draft", "Draft / Scheduled"),
        ("published", "Published Live on Portal"),
        ("expired", "Expired / Public Access Closed"),
        ("withdrawn", "Withdrawn with Audit"),
    ], string="Status", default="draft", tracking=True, required=True)

    @api.depends("vacancy_id", "vacancy_id.recruitment_type", "vacancy_id.sourcing_type", "vacancy_id.internal_movement_type", "vacancy_id.reference")
    def _compute_vacancy_metadata(self):
        for rec in self:
            vac = rec.vacancy_id
            if not vac:
                rec.recruitment_type = "internal"
                continue
            ref = str(vac.reference or "").upper()
            r_type = str(vac.recruitment_type or "").lower()
            s_type = str(vac.sourcing_type or "").lower()
            m_type = str(getattr(vac, "internal_movement_type", "") or "").lower()
            if "ext" in r_type or "ext" in s_type or "EXT" in ref or m_type == "external":
                rec.recruitment_type = "external"
            elif "LAT" in ref or m_type in ("lateral", "transfer") or getattr(vac, "transfer_eval_mode", "") == "transfer_matrix_only":
                rec.recruitment_type = "lateral"
            else:
                rec.recruitment_type = "internal"

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("code", _("New")) == _("New"):
                vals["code"] = self.env["ir.sequence"].next_by_code("assessment.result.publication") or _("PUB/%05d") % self.search_count([])
            if vals.get("vacancy_id") and not vals.get("job_id"):
                vac = self.env["job.vacancy"].sudo().browse(vals["vacancy_id"])
                if vac.exists() and vac.job_position:
                    vals["job_id"] = vac.job_position.id
        return super().create(vals_list)

    @api.depends("line_ids")
    def _compute_total_candidates(self):
        for rec in self:
            rec.total_candidates = len(rec.line_ids)

    def _compute_view_count(self):
        for rec in self:
            rec.view_count = len(rec.view_log_ids)

    def action_publish(self):
        """Single action publication to HR Portal (FR-EXM-068)"""
        for rec in self:
            if not rec.line_ids and rec.vacancy_id:
                rec.sync_from_vacancy(rec.vacancy_id, auto_publish=False)
            if not rec.line_ids:
                raise UserError(_("Cannot publish: Please populate candidate results before publishing."))
            for line in rec.line_ids:
                vals = {}
                line._resolve_user_and_employee(vals)
                if vals:
                    line.sudo().write(vals)
            rec.write({
                "state": "published",
                "is_withdrawn": False,
                "publication_date": fields.Datetime.now(),
            })
            rec._notify_candidates_published()

    _HR_VISIBILITY_GROUPS = (
        "assessment_system.group_assessment_officer",
        "assessment_system.group_assessment_manager",
        "assessment_system.group_assessment_administrator",
        "custom_recruitment.group_recruitment_officer",
        "custom_recruitment.group_recruitment_manager",
        "custom_recruitment.group_recruitment_administrator",
        "hr.group_hr_user",
        "hr.group_hr_manager",
        "base.group_system",
    )

    @api.model
    def _is_hr_team_user(self, user=None):
        u = user or self.env.user
        return bool(u and not u._is_public() and any(u.has_group(g) for g in self._HR_VISIBILITY_GROUPS))

    def action_toggle_peer_visibility(self):
        """HR-only button: toggle whether employees see all candidates' results in this same vacancy."""
        if not self._is_hr_team_user():
            raise UserError(_("Only HR / Assessment team members can change same-vacancy result visibility."))
        for rec in self:
            rec.sudo().write({"share_peer_results": not rec.share_peer_results})

    def action_sync_vacancy_results(self):
        """Manually refresh assessment portal rows from the linked vacancy's actual assessment records."""
        for rec in self:
            if rec.vacancy_id:
                self.sync_from_vacancy(rec.vacancy_id, auto_publish=(rec.state != "withdrawn"))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Assessment Results Synchronized"),
                "message": _("Portal publication lines have been refreshed from actual exam, interview, PMS, and ranking records."),
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

    def action_withdraw(self, reason):
        """Withdraws publication with mandatory audit trail (FR-EXM-070)"""
        self.ensure_one()
        if not reason:
            raise UserError(_("A valid withdrawal justification reason is required."))
        self.write({
            "state": "withdrawn",
            "is_withdrawn": True,
            "withdrawal_reason": reason,
            "withdrawn_by_user_id": self.env.user.id,
            "withdrawn_date": fields.Datetime.now(),
        })
        self.env["assessment.audit.log"].log_event(
            event_type="publication_withdrawal",
            model_name="assessment.result.publication",
            res_id=self.id,
            description=_("Publication %s withdrawn by %s. Reason: %s") % (self.name, self.env.user.name, reason)
        )

    def _notify_candidates_published(self):
        for line in self.line_ids:
            if line.candidate_email:
                subject = _("Assessment Results Published: %s - Bunna Bank") % (self.job_id.name or "Position")
                body = _("""
                    <p>Dear Candidate,</p>
                    <p>Assessment results for <b>%s</b> have been published to the HR Portal.</p>
                    <p>You can check your status and scores using your Candidate ID: <b>%s</b>.</p>
                    <p>Best regards,<br/>Bunna Bank Assessment Team</p>
                """) % (self.job_id.name or _("Vacancy"), line.candidate_code)
                self.env["mail.mail"].sudo().create({
                    "subject": subject,
                    "body_html": body,
                    "email_to": line.candidate_email,
                }).send()

    @api.model
    def check_expired_publications_cron(self):
        """Auto-expires publications past their configured expiry date (FR-EXM-076)"""
        now = fields.Datetime.now()
        expired = self.search([
            ("state", "=", "published"),
            ("expiry_date", "!=", False),
            ("expiry_date", "<", now)
        ])
        for pub in expired:
            pub.state = "expired"

    # ------------------------------------------------------------------
    # Centralized Sync from Ranking & Assessment Stages
    # ------------------------------------------------------------------
    @api.model
    def _map_selection_to_portal_status(self, raw_status, total_score=0.0, exam_score=None, interview_score=None, is_disqualified=False):
        """Map recruitment selection statuses into canonical Assessment Result Portal statuses."""
        s = str(raw_status or "").strip().lower()
        if is_disqualified or s == "disqualified":
            return "disqualified"
        if s in ("selected",):
            return "selected"
        if s in ("reserve", "reserved"):
            return "reserve"
        if s in ("failed", "fail"):
            return "failed"
        if s in ("rejected",):
            if (
                (exam_score is not None and exam_score < 50.0)
                or (interview_score is not None and interview_score < 50.0)
                or (total_score and total_score < 50.0)
            ):
                return "failed"
            return "not_selected"
        if s in ("not_selected",):
            return "not_selected"
        if s in ("passed", "pass"):
            return "passed"
        if s in ("shortlisted", "exam", "interview", "pending"):
            return "under_review"
        return "passed" if (total_score or 0.0) >= 50.0 else "failed"

    @api.model
    def _get_canonical_employee_code(self, employee):
        if not employee:
            return False
        return (
            employee.identification_id
            or employee.barcode
            or getattr(employee, "emp_id", False)
            or f"EMP-{employee.id:05d}"
        )

    @api.model
    def _get_canonical_applicant_code(self, applicant):
        if not applicant:
            return False
        app_num = getattr(applicant, "applicant_number", False)
        if isinstance(app_num, str) and app_num.strip():
            return app_num.strip()
        return f"CAND-{applicant.id:05d}"

    @api.model
    def _build_stage_history_summary(self, vac, cand_data):
        """Build human-readable multi-stage assessment history from real source records."""
        parts = []
        exam_att = cand_data.get("exam_attempt")
        if exam_att:
            sess_name = exam_att.session_id.name if exam_att.session_id else _("Written Exam")
            st_label = dict(exam_att._fields["state"].selection).get(exam_att.state, exam_att.state)
            res_txt = _("Disqualified") if exam_att.state == "disqualified" else (
                _("Passed") if exam_att.is_passed else _("Below Floor")
            )
            parts.append(
                _("Written Exam (%(ref)s / %(sess)s): %(score).2f%% [%(st)s - %(res)s]") % {
                    "ref": exam_att.name or "",
                    "sess": sess_name,
                    "score": cand_data.get("exam_score") or 0.0,
                    "st": st_label,
                    "res": res_txt,
                }
            )
        elif cand_data.get("has_exam"):
            parts.append(_("Written Exam: %.2f%%") % (cand_data.get("exam_score") or 0.0))

        cbis_cand = cand_data.get("cbis_cand")
        if cbis_cand:
            cbis_sess = cbis_cand.session_id.name if cbis_cand.session_id else _("CBIS Interview")
            parts.append(
                _("CBIS Interview (%(sess)s, %(done)d/%(tot)d panelists): %(score).2f%% [%(st)s]") % {
                    "sess": cbis_sess,
                    "done": cbis_cand.submitted_eval_count or 0,
                    "tot": cbis_cand.panel_count or 0,
                    "score": cand_data.get("interview_score") or 0.0,
                    "st": dict(cbis_cand._fields["state"].selection).get(cbis_cand.state, cbis_cand.state),
                }
            )
        elif cand_data.get("has_interview"):
            parts.append(_("Interview Evaluation: %.2f%%") % (cand_data.get("interview_score") or 0.0))

        if cand_data.get("has_pms"):
            parts.append(_("PMS Evaluation: %.2f%%") % (cand_data.get("pms_score") or 0.0))

        if cand_data.get("transfer_additional_score"):
            parts.append(_("Transfer Criteria (Exp/Loc/Date/Rec): %.2f") % (cand_data.get("transfer_additional_score") or 0.0))

        rank_val = cand_data.get("rank") or 0
        rank_txt = f"#{rank_val}" if rank_val > 0 else _("Unranked")
        parts.append(
            _("Composite Ranking: %(total).2f%% (Rank: %(rank)s, Outcome: %(out)s)") % {
                "total": cand_data.get("total_score") or 0.0,
                "rank": rank_txt,
                "out": cand_data.get("outcome_label") or "",
            }
        )

        minute = cand_data.get("minute")
        if minute:
            m_state = dict(minute._fields["state"].selection).get(minute.state, minute.state)
            parts.append(_("Selection Minute %(ref)s: %(st)s") % {"ref": minute.name or "", "st": m_state})

        if cand_data.get("remarks"):
            parts.append(_("Notes: %s") % cand_data["remarks"])

        return "\n".join(parts)

    @api.model
    def _collect_vacancy_candidate_results(self, vacancy):
        """Gather deduplicated, complete assessment & ranking history for every candidate
        in `vacancy` directly from selection, scoring, exam, CBIS, and minute models."""
        vac = vacancy.sudo()
        ref = vac.reference or ""
        is_ext = (
            "ext" in str(vac.recruitment_type or "").lower()
            or "ext" in str(vac.sourcing_type or "").lower()
            or "EXT" in ref.upper()
            or getattr(vac, "internal_movement_type", False) == "external"
        )
        is_lat = (
            "LAT" in ref.upper()
            or getattr(vac, "internal_movement_type", False) in ("lateral", "transfer")
            or getattr(vac, "transfer_eval_mode", False) == "transfer_matrix_only"
        )

        # Authoritative selection minute (latest non-rejected, preferring approved)
        Minute = self.env["recruitment.selection.minute"].sudo()
        minutes = Minute.search([
            ("vacancy_id", "=", vac.id),
            ("state", "!=", "rejected"),
        ], order="id desc")
        minute = minutes.filtered(lambda m: m.state == "approved")[:1] or minutes[:1]

        minute_lines_by_emp = {}
        minute_lines_by_app = {}
        if minute:
            for ml in minute.ranking_line_ids:
                if ml.employee_id and ml.employee_id.id not in minute_lines_by_emp:
                    minute_lines_by_emp[ml.employee_id.id] = ml
                if ml.applicant_id and ml.applicant_id.id not in minute_lines_by_app:
                    minute_lines_by_app[ml.applicant_id.id] = ml

        # Written exam attempts for this vacancy
        ExamAttempt = self.env["exam.candidate.attempt"].sudo()
        exam_attempts = ExamAttempt.search([
            "|",
            ("vacancy_id", "=", vac.id),
            ("vacancy_reference", "=", ref) if ref else ("vacancy_id", "=", vac.id),
        ], order="id desc")
        exam_by_emp = {}
        exam_by_app = {}
        for att in exam_attempts:
            # Prefer completed/disqualified over merely assigned
            if att.employee_id:
                prev = exam_by_emp.get(att.employee_id.id)
                if not prev or (prev.state == "assigned" and att.state != "assigned"):
                    exam_by_emp[att.employee_id.id] = att
            if att.applicant_id:
                prev = exam_by_app.get(att.applicant_id.id)
                if not prev or (prev.state == "assigned" and att.state != "assigned"):
                    exam_by_app[att.applicant_id.id] = att

        # CBIS interview candidate records for this vacancy
        CbisCand = self.env["cbis.interview.candidate"].sudo()
        cbis_cands = CbisCand.search([
            "|",
            ("vacancy_id", "=", vac.id),
            ("session_id.vacancy_reference", "=", ref) if ref else ("vacancy_id", "=", vac.id),
        ], order="id desc")
        cbis_by_emp = {}
        cbis_by_app = {}
        for cc in cbis_cands:
            if cc.employee_id:
                prev = cbis_by_emp.get(cc.employee_id.id)
                if not prev or ((prev.submitted_eval_count or 0) == 0 and (cc.submitted_eval_count or 0) > 0):
                    cbis_by_emp[cc.employee_id.id] = cc
            if cc.applicant_id:
                prev = cbis_by_app.get(cc.applicant_id.id)
                if not prev or ((prev.submitted_eval_count or 0) == 0 and (cc.submitted_eval_count or 0) > 0):
                    cbis_by_app[cc.applicant_id.id] = cc

        # Determine overall assessment completion status for this vacancy
        if getattr(vac, "selection_notified", False) or getattr(vac, "recruitment_step", "") == "done":
            vac_completion = "selection_notified"
        elif minute and minute.state == "approved":
            vac_completion = "minute_approved"
        elif minute and minute.state == "pending_approval":
            vac_completion = "minute_pending"
        elif getattr(vac, "scores_computed", False) or minute:
            vac_completion = "ranking_completed"
        else:
            vac_completion = "in_progress"

        # Collect candidates from internal selection, external selection, and/or candidate scores
        candidates_map = {}  # key: ("emp", emp_id) or ("app", app_id) -> dict

        def _stage_priority(sel_type, weighted_score, rank_val):
            s = str(sel_type or "").lower()
            if s in ("selected",):
                base = 5
            elif s in ("reserve", "reserved"):
                base = 4
            elif s in ("rejected", "disqualified", "failed"):
                base = 3
            elif s in ("interview", "exam"):
                base = 2
            else:
                base = 1
            return (base, 1 if (rank_val or 0) > 0 else 0, weighted_score or 0.0)

        # 1. Internal selection candidates
        IntSel = self.env["new.internal.recruitment.selected"].sudo()
        int_sels = IntSel.search([
            "|",
            ("vacancy_id", "=", vac.id),
            ("vacancy_reference", "=", ref) if ref else ("vacancy_id", "=", vac.id),
        ], order="scores_computed desc, id desc")
        for header in int_sels:
            for c in header.new_int_rec_sel:
                if not c.emp_name:
                    continue
                emp = c.emp_name
                key = ("emp", emp.id)
                prio = _stage_priority(c.selection_type, c.weighted_score, c.rank)
                prev = candidates_map.get(key)
                if prev and prev["_prio"] >= prio:
                    continue

                ml = minute_lines_by_emp.get(emp.id)
                att = exam_by_emp.get(emp.id)
                cc = cbis_by_emp.get(emp.id)

                pms_val = c.pms_score if (c.pms_score or 0.0) > 0 else (ml.pms_score if ml else (c.pms_score or 0.0))
                exam_val = c.written_exam_score or 0.0
                if exam_val == 0.0 and ml and (ml.written_score or 0.0) > 0 and c.selection_type != "rejected":
                    exam_val = ml.written_score
                elif exam_val == 0.0 and att and att.state == "completed" and (att.score_percentage or 0.0) > 0 and c.selection_type != "rejected":
                    exam_val = att.score_percentage

                int_val = c.interview_score or 0.0
                if int_val == 0.0 and ml and (ml.interview_score or 0.0) > 0:
                    int_val = ml.interview_score
                elif int_val == 0.0 and cc and (cc.average_interview_score or 0.0) > 0:
                    int_val = cc.average_interview_score

                total_val = c.weighted_score or (ml.final_score if ml else 0.0) or 0.0
                rank_val = c.rank or (ml.rank if ml else 0) or 0
                raw_status = c.selection_type or (ml.selection_status if ml else "pending")
                # If minute is approved and line was later promoted/rejected, preserve minute vs latest selection
                if c.selection_type in ("selected", "reserve", "reserved", "rejected"):
                    raw_status = c.selection_type

                transfer_add = 0.0
                if is_lat:
                    transfer_add = round(
                        (getattr(c, "experience_score", 0.0) or 0.0) * 0.20
                        + (getattr(c, "location_score", 0.0) or 0.0) * 0.20
                        + (getattr(c, "app_date_score", 0.0) or 0.0) * 0.20
                        + (getattr(c, "supervisor_recommendation_score", 0.0) or 0.0) * 0.10,
                        2,
                    )

                candidates_map[key] = {
                    "_prio": prio,
                    "employee": emp,
                    "applicant": False,
                    "candidate_code": self._get_canonical_employee_code(emp),
                    "application_reference": emp.identification_id or emp.barcode or f"EMP-{emp.id:05d}",
                    "candidate_name": emp.name or "",
                    "candidate_email": emp.work_email or emp.private_email or (emp.user_id.email if emp.user_id else False),
                    "pms_score": round(pms_val or 0.0, 2),
                    "exam_score": round(exam_val or 0.0, 2),
                    "interview_score": round(int_val or 0.0, 2),
                    "transfer_additional_score": transfer_add,
                    "total_score": round(total_val or 0.0, 2),
                    "rank": int(rank_val or 0),
                    "raw_status": raw_status,
                    "is_disqualified": bool(getattr(c, "is_disqualified", False) or (att and att.state == "disqualified")),
                    "remarks": c.remarks or (ml.remarks if ml else ""),
                    "exam_attempt": att,
                    "cbis_cand": cc,
                    "minute": minute,
                    "has_exam": not is_lat and bool(att or exam_val > 0 or (header.written_weight or 0) > 0),
                    "has_interview": not is_lat and bool(cc or int_val > 0 or (header.interview_weight or 0) > 0),
                    "has_pms": True,
                }

        # 2. External selection candidates
        ExtSel = self.env["external.recruitment.selected"].sudo()
        ext_sels = ExtSel.search([
            "|",
            ("vacancy_id", "=", vac.id),
            ("vacancy_reference", "=", ref) if ref else ("vacancy_id", "=", vac.id),
        ], order="scores_computed desc, id desc")
        for header in ext_sels:
            for c in header.ext_rec_sel:
                app = c.applicant_name
                if not app:
                    continue
                key = ("app", app.id)
                prio = _stage_priority(c.selection_type, c.weighted_score, c.rank)
                prev = candidates_map.get(key)
                if prev and prev["_prio"] >= prio:
                    continue

                ml = minute_lines_by_app.get(app.id)
                att = exam_by_app.get(app.id)
                cc = cbis_by_app.get(app.id)

                exam_val = c.written_exam_score or 0.0
                if exam_val == 0.0 and ml and (ml.written_score or 0.0) > 0 and c.selection_type != "rejected":
                    exam_val = ml.written_score
                elif exam_val == 0.0 and att and att.state == "completed" and (att.score_percentage or 0.0) > 0 and c.selection_type != "rejected":
                    exam_val = att.score_percentage

                int_val = c.interview_score or 0.0
                if int_val == 0.0 and ml and (ml.interview_score or 0.0) > 0:
                    int_val = ml.interview_score
                elif int_val == 0.0 and cc and (cc.average_interview_score or 0.0) > 0:
                    int_val = cc.average_interview_score

                total_val = c.weighted_score or (ml.final_score if ml else 0.0) or 0.0
                rank_val = c.rank or (ml.rank if ml else 0) or 0
                raw_status = c.selection_type or (ml.selection_status if ml else "shortlisted")
                cand_name = (app.partner_name or c.emp_name or app.name or "").strip()
                cand_code = self._get_canonical_applicant_code(app)

                candidates_map[key] = {
                    "_prio": prio,
                    "employee": False,
                    "applicant": app,
                    "candidate_code": cand_code,
                    "application_reference": f"APP-{app.id:05d}",
                    "candidate_name": cand_name,
                    "candidate_email": app.email_from or c.applicant_email or False,
                    "pms_score": 0.0,
                    "exam_score": round(exam_val or 0.0, 2),
                    "interview_score": round(int_val or 0.0, 2),
                    "transfer_additional_score": 0.0,
                    "total_score": round(total_val or 0.0, 2),
                    "rank": int(rank_val or 0),
                    "raw_status": raw_status,
                    "is_disqualified": bool(getattr(c, "disqualified", False) or (att and att.state == "disqualified")),
                    "remarks": c.remarks or (ml.remarks if ml else ""),
                    "exam_attempt": att,
                    "cbis_cand": cc,
                    "minute": minute,
                    "has_exam": bool(att or exam_val > 0 or not is_lat),
                    "has_interview": bool(cc or int_val > 0 or not is_lat),
                    "has_pms": False,
                }

        # 3. Fallback / supplementation from recruitment.candidate.score
        Score = self.env["recruitment.candidate.score"].sudo()
        scores = Score.search([("vacancy_id", "=", vac.id)], order="rank asc, final_score desc")
        for sc in scores:
            emp_key = ("emp", sc.employee_id.id) if sc.employee_id else None
            app_key = ("app", sc.applicant_id.id) if sc.applicant_id else None
            if emp_key and emp_key in candidates_map:
                key = emp_key
            elif app_key and app_key in candidates_map:
                key = app_key
            elif is_ext and app_key:
                key = app_key
            elif emp_key:
                key = emp_key
            elif app_key:
                key = app_key
            else:
                continue
            if key in candidates_map:
                existing = candidates_map[key]
                # Only supplement missing scores/rank
                if not existing["total_score"] and sc.final_score:
                    existing["total_score"] = round(sc.final_score, 2)
                if not existing["rank"] and sc.rank:
                    existing["rank"] = sc.rank
                continue

            emp = sc.employee_id
            app = sc.applicant_id
            att = exam_by_emp.get(emp.id) if emp else (exam_by_app.get(app.id) if app else False)
            cc = cbis_by_emp.get(emp.id) if emp else (cbis_by_app.get(app.id) if app else False)
            cand_code = self._get_canonical_employee_code(emp) if emp else self._get_canonical_applicant_code(app)
            candidates_map[key] = {
                "_prio": (3, 1 if sc.rank else 0, sc.final_score or 0.0),
                "employee": emp,
                "applicant": app,
                "candidate_code": cand_code,
                "application_reference": f"APP-{app.id:05d}" if app else (emp.identification_id or emp.barcode or cand_code),
                "candidate_name": sc.candidate_name or (emp.name if emp else (app.partner_name if app else "")),
                "candidate_email": (emp.work_email or emp.private_email) if emp else (app.email_from if app else False),
                "pms_score": round(sc.pms_score or 0.0, 2),
                "exam_score": round(sc.written_score or 0.0, 2),
                "interview_score": round(sc.interview_score or 0.0, 2),
                "transfer_additional_score": 0.0,
                "total_score": round(sc.final_score or 0.0, 2),
                "rank": int(sc.rank or 0),
                "raw_status": sc.selection_status or "pending",
                "is_disqualified": bool(sc.disqualified),
                "remarks": sc.disqualification_reason or "",
                "exam_attempt": att,
                "cbis_cand": cc,
                "minute": minute,
                "has_exam": bool(att or (sc.written_score or 0) > 0),
                "has_interview": bool(cc or (sc.interview_score or 0) > 0),
                "has_pms": bool(emp),
            }

        # 4. Also supplement from recruitment.selection.minute.line if any candidate only existed in minute
        if minute:
            for ml in minute.ranking_line_ids:
                if ml.employee_id:
                    key = ("emp", ml.employee_id.id)
                elif ml.applicant_id:
                    key = ("app", ml.applicant_id.id)
                else:
                    continue
                if key in candidates_map:
                    continue
                emp = ml.employee_id
                app = ml.applicant_id
                att = exam_by_emp.get(emp.id) if emp else (exam_by_app.get(app.id) if app else False)
                cc = cbis_by_emp.get(emp.id) if emp else (cbis_by_app.get(app.id) if app else False)
                cand_code = self._get_canonical_employee_code(emp) if emp else self._get_canonical_applicant_code(app)
                candidates_map[key] = {
                    "_prio": (4, 1 if ml.rank else 0, ml.final_score or 0.0),
                    "employee": emp,
                    "applicant": app,
                    "candidate_code": cand_code,
                    "application_reference": f"APP-{app.id:05d}" if app else (emp.identification_id or emp.barcode or cand_code),
                    "candidate_name": ml.candidate_name or (emp.name if emp else (app.partner_name if app else "")),
                    "candidate_email": (emp.work_email or emp.private_email) if emp else (app.email_from if app else False),
                    "pms_score": round(ml.pms_score or 0.0, 2),
                    "exam_score": round(ml.written_score or 0.0, 2),
                    "interview_score": round(ml.interview_score or 0.0, 2),
                    "transfer_additional_score": 0.0,
                    "total_score": round(ml.final_score or 0.0, 2),
                    "rank": int(ml.rank or 0),
                    "raw_status": ml.selection_status or "reserve",
                    "is_disqualified": ml.selection_status in ("disqualified", "failed"),
                    "remarks": ml.remarks or "",
                    "exam_attempt": att,
                    "cbis_cand": cc,
                    "minute": minute,
                    "has_exam": not is_lat and bool(att or (ml.written_score or 0) > 0),
                    "has_interview": not is_lat and bool(cc or (ml.interview_score or 0) > 0),
                    "has_pms": bool(emp),
                }

        # Filter to only candidates with actual assessment/ranking results (never unranked placeholder drafts)
        ranked_entries = []
        has_computed_ranking = bool(getattr(vac, "scores_computed", False) or minute or any(
            d["total_score"] > 0 or d["rank"] > 0 or d["raw_status"] in ("selected", "reserve", "reserved", "rejected", "disqualified")
            for d in candidates_map.values()
        ))
        if not has_computed_ranking:
            return [], vac_completion

        status_sel = dict(self.env["assessment.result.publication.line"]._fields["status"].selection)
        for d in candidates_map.values():
            # Skip purely shortlisted/unassessed rows when others are ranked, unless scores exist
            if d["raw_status"] in ("shortlisted", "pending") and not d["total_score"] and not d["rank"] and not d["exam_score"] and not d["interview_score"]:
                continue

            portal_status = self._map_selection_to_portal_status(
                d["raw_status"],
                total_score=d["total_score"],
                exam_score=d["exam_score"] if d["has_exam"] else None,
                interview_score=d["interview_score"] if d["has_interview"] else None,
                is_disqualified=d["is_disqualified"],
            )
            d["portal_status"] = portal_status
            d["outcome_label"] = status_sel.get(portal_status, portal_status)

            # Stage result labels
            if not d["has_exam"]:
                d["exam_status_label"] = _("N/A (Matrix / Direct)") if is_lat else _("Not Taken")
            elif d["exam_attempt"] and d["exam_attempt"].state == "disqualified":
                d["exam_status_label"] = _("Disqualified (%.2f%%)") % d["exam_score"]
            elif d["exam_score"] >= 50.0:
                d["exam_status_label"] = _("Passed (%.2f%%)") % d["exam_score"]
            else:
                d["exam_status_label"] = _("Failed <50%% (%.2f%%)") % d["exam_score"]

            if not d["has_interview"]:
                d["interview_status_label"] = _("N/A (Matrix / Direct)") if is_lat else _("Not Evaluated")
            elif d["cbis_cand"] and d["cbis_cand"].state == "absent":
                d["interview_status_label"] = _("Absent (0.00%)")
            elif d["interview_score"] >= 50.0:
                d["interview_status_label"] = _("Passed (%.2f%%)") % d["interview_score"]
            elif d["interview_score"] > 0.0:
                d["interview_status_label"] = _("Failed <50%% (%.2f%%)") % d["interview_score"]
            else:
                d["interview_status_label"] = _("Pending / 0.00%")

            if not d["has_pms"]:
                d["pms_status_label"] = _("N/A (External)")
            elif d["pms_score"] > 0.0:
                d["pms_status_label"] = _("Recorded (%.2f%%)") % d["pms_score"]
            else:
                d["pms_status_label"] = _("Not Recorded")

            d["completion_status"] = vac_completion
            d["assessment_history_summary"] = self._build_stage_history_summary(vac, d)
            ranked_entries.append(d)

        # Sort consistently: ranked positive ranks ascending first, then total_score descending
        ranked_entries.sort(
            key=lambda x: (
                0 if x["rank"] > 0 else 1,
                x["rank"] if x["rank"] > 0 else 999999,
                -(x["total_score"] or 0.0),
            )
        )
        return ranked_entries, vac_completion

    @api.model
    def sync_from_vacancy(self, vacancies, auto_publish=True):
        """Idempotently create or update Assessment Portal publication batch(es)
        for ranked `job.vacancy` recordset `vacancies`."""
        if not vacancies:
            return self.browse()
        if isinstance(vacancies, int):
            vacancies = self.env["job.vacancy"].sudo().browse([vacancies])

        synced = self.browse()
        now = fields.Datetime.now()
        for vac in vacancies.sudo():
            if not vac.exists():
                continue
            entries, vac_completion = self._collect_vacancy_candidate_results(vac)
            if not entries:
                continue

            ref = vac.reference or ""
            is_ext = (
                "ext" in str(vac.recruitment_type or "").lower()
                or "ext" in str(vac.sourcing_type or "").lower()
                or "EXT" in ref.upper()
                or getattr(vac, "internal_movement_type", False) == "external"
            )
            is_lat = (
                "LAT" in ref.upper()
                or getattr(vac, "internal_movement_type", False) in ("lateral", "transfer")
                or getattr(vac, "transfer_eval_mode", False) == "transfer_matrix_only"
            )
            pub_cat = "transfer_result" if is_lat else ("final_selection" if not is_ext else "final_selection")
            job_title = vac.job_position.name if vac.job_position else _("Vacancy")
            pub_title = f"{ref} - {job_title}" if ref else job_title

            # Find existing non-withdrawn publication for this vacancy, or withdrawn check
            existing = self.sudo().search([
                ("vacancy_id", "=", vac.id),
                ("state", "!=", "withdrawn"),
            ], order="id desc", limit=1)

            if not existing:
                withdrawn = self.sudo().search([
                    ("vacancy_id", "=", vac.id),
                    ("state", "=", "withdrawn"),
                ], limit=1)
                if withdrawn:
                    # Respect intentional withdrawal
                    continue

            line_vals_list = []
            for d in entries:
                line_vals = {
                    "employee_id": d["employee"].id if d["employee"] else False,
                    "applicant_id": d["applicant"].id if d["applicant"] else False,
                    "candidate_code": d["candidate_code"],
                    "application_reference": d["application_reference"],
                    "candidate_name_private": d["candidate_name"],
                    "candidate_email": d["candidate_email"],
                    "exam_score": d["exam_score"],
                    "interview_score": d["interview_score"],
                    "pms_score": d["pms_score"],
                    "transfer_additional_score": d["transfer_additional_score"],
                    "total_score": d["total_score"],
                    "rank": d["rank"],
                    "status": d["portal_status"],
                    "exam_attempt_id": d["exam_attempt"].id if d["exam_attempt"] else False,
                    "exam_status_label": d["exam_status_label"],
                    "cbis_candidate_id": d["cbis_cand"].id if d["cbis_cand"] else False,
                    "interview_status_label": d["interview_status_label"],
                    "pms_status_label": d["pms_status_label"],
                    "selection_minute_id": d["minute"].id if d["minute"] else False,
                    "completion_status": d["completion_status"],
                    "assessment_history_summary": d["assessment_history_summary"],
                }
                line_vals_list.append((0, 0, line_vals))

            target_state = "published" if auto_publish else (existing.state if existing else "draft")
            pub_vals = {
                "name": pub_title,
                "publication_category": pub_cat,
                "job_id": vac.job_position.id if vac.job_position else False,
                "vacancy_id": vac.id,
                "assessment_completion_status": vac_completion,
                "last_synced_at": now,
                "state": target_state,
            }
            if target_state == "published" and (not existing or not existing.publication_date):
                pub_vals["publication_date"] = now

            if existing:
                existing.line_ids.sudo().unlink()
                pub_vals["line_ids"] = line_vals_list
                existing.sudo().write(pub_vals)
                synced |= existing
            else:
                pub_vals["line_ids"] = line_vals_list
                created = self.sudo().create(pub_vals)
                synced |= created

        return synced

    @api.model
    def sync_all_ranked_vacancies(self):
        """Backfill & synchronize Assessment Portal records for all ranked vacancies."""
        Vacancy = self.env["job.vacancy"].sudo()
        ranked_vac_ids = set(Vacancy.search([("scores_computed", "=", True)]).ids)
        minutes = self.env["recruitment.selection.minute"].sudo().search([
            ("vacancy_id", "!=", False),
            ("state", "!=", "rejected"),
        ])
        ranked_vac_ids.update(minutes.mapped("vacancy_id").ids)
        scores = self.env["recruitment.candidate.score"].sudo().search([
            ("vacancy_id", "!=", False),
            ("rank", ">", 0),
        ])
        ranked_vac_ids.update(scores.mapped("vacancy_id").ids)
        if not ranked_vac_ids:
            return self.browse()
        return self.sync_from_vacancy(Vacancy.browse(list(ranked_vac_ids)), auto_publish=True)

    def web_read(self, specification):
        res = super().web_read(specification)
        if not self.env.su and self:
            self.env["assessment.publication.view.log"].log_backend_candidate_views(
                self.mapped("line_ids"), user=self.env.user
            )
        return res


class AssessmentResultPublicationLine(models.Model):

    _name = "assessment.result.publication.line"
    _description = "Published Candidate Result Line"
    _order = "rank asc, total_score desc, id asc"

    publication_id = fields.Many2one("assessment.result.publication", string="Publication", required=True, ondelete="cascade", index=True)
    vacancy_id = fields.Many2one(related="publication_id.vacancy_id", string="Vacancy", store=True, index=True, readonly=True)
    vacancy_reference = fields.Char(related="publication_id.vacancy_reference", string="Vacancy Ref", store=True, readonly=True)
    job_id = fields.Many2one(related="publication_id.job_id", string="Job Position", store=True, readonly=True)

    # Candidate / Application Identifiers
    candidate_code = fields.Char(string="Candidate ID / Employee ID", required=True, index=True)
    application_reference = fields.Char(string="Application / Employee Ref", index=True)
    candidate_name_private = fields.Char(string="Candidate Name", help="Visible to authorized HR/Assessment users and the candidate themselves; hidden on anonymous public lookup")
    candidate_email = fields.Char(string="Candidate Email")

    # Component Scores & Labels
    exam_score = fields.Float(string="Written Exam (%)")
    exam_status_label = fields.Char(string="Written Exam Result")
    interview_score = fields.Float(string="Interview Score (%)")
    interview_status_label = fields.Char(string="Interview Result")
    pms_score = fields.Float(string="PMS Rating (%)")
    pms_status_label = fields.Char(string="PMS Result")
    transfer_additional_score = fields.Float(string="Transfer Criteria Score (%)")

    total_score = fields.Float(string="Composite Final Score (%)", required=True)
    rank = fields.Integer(string="Rank / Position", default=0)

    # Traceability links to real assessment / recruitment records
    employee_id = fields.Many2one("hr.employee", string="Related Employee", index=True)
    applicant_id = fields.Many2one("hr.applicant", string="Related Applicant", index=True)
    user_id = fields.Many2one("res.users", string="Related User", index=True)
    exam_attempt_id = fields.Many2one("exam.candidate.attempt", string="Written Exam Attempt", ondelete="set null")
    cbis_candidate_id = fields.Many2one("cbis.interview.candidate", string="CBIS Interview Record", ondelete="set null")
    selection_minute_id = fields.Many2one("recruitment.selection.minute", string="Selection Minute", ondelete="set null")

    completion_status = fields.Selection([
        ("in_progress", "Assessments In Progress"),
        ("ranking_completed", "Ranking Completed"),
        ("minute_pending", "Minute Pending Approval"),
        ("minute_approved", "Approved & Finalized"),
        ("selection_notified", "Selection Notified / Completed"),
    ], string="Completion Status", default="ranking_completed")
    assessment_history_summary = fields.Text(string="Assessment History")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._resolve_user_and_employee(vals)
        return super().create(vals_list)

    def write(self, vals):
        if any(k in vals for k in ("candidate_code", "candidate_email", "candidate_name_private", "employee_id", "applicant_id")):
            self._resolve_user_and_employee(vals)
        return super().write(vals)

    def _resolve_user_and_employee(self, vals):
        raw_code = vals.get("candidate_code") or (self.candidate_code if self else False) or ""
        raw_email = vals.get("candidate_email") or (self.candidate_email if self else False) or ""
        raw_name = vals.get("candidate_name_private") or (self.candidate_name_private if self else False) or ""
        code = raw_code.strip() if isinstance(raw_code, str) else ""
        email = raw_email.strip() if isinstance(raw_email, str) else ""
        name_priv = raw_name.strip() if isinstance(raw_name, str) else ""

        emp = False
        if not vals.get("employee_id") and not (self and self.employee_id):
            if code:
                emp = self.env["hr.employee"].sudo().search([
                    "|", "|", "|", ("identification_id", "=ilike", code), ("barcode", "=ilike", code), ("name", "=ilike", code), ("work_email", "=ilike", code)
                ], limit=1)
            if not emp and email:
                emp = self.env["hr.employee"].sudo().search([
                    "|", ("work_email", "=ilike", email), ("user_id.login", "=ilike", email)
                ], limit=1)
            if not emp and name_priv:
                emp = self.env["hr.employee"].sudo().search([
                    ("name", "=ilike", name_priv)
                ], limit=1)
            if emp:
                vals["employee_id"] = emp.id

        emp_obj = emp or (self.env["hr.employee"].sudo().browse(vals["employee_id"]) if vals.get("employee_id") else (self.employee_id if self else False))

        app_id = vals.get("applicant_id") or (self.applicant_id.id if self and self.applicant_id else False)
        app_obj = self.env["hr.applicant"].sudo().browse(app_id) if app_id else False

        if not vals.get("user_id") and not (self and self.user_id):
            if emp_obj and emp_obj.user_id:
                vals["user_id"] = emp_obj.user_id.id
            elif app_obj and app_obj.exists() and getattr(app_obj, "partner_id", False) and getattr(app_obj.partner_id, "user_ids", False):
                vals["user_id"] = app_obj.partner_id.user_ids[:1].id
            elif email:
                user = self.env["res.users"].sudo().search([
                    "|", ("login", "=ilike", email), ("email", "=ilike", email)
                ], limit=1)
                if user:
                    vals["user_id"] = user.id
            elif code:
                user = self.env["res.users"].sudo().search([
                    "|", "|", ("login", "=ilike", code), ("name", "=ilike", code), ("employee_id.identification_id", "=ilike", code)
                ], limit=1)
                if user:
                    vals["user_id"] = user.id
            elif name_priv and not app_obj:
                user = self.env["res.users"].sudo().search([
                    ("name", "=ilike", name_priv)
                ], limit=1)
                if user:
                    vals["user_id"] = user.id

    status = fields.Selection([
        ("selected", "Selected"),
        ("reserve", "Reserve Pool"),
        ("passed", "Passed / Shortlisted"),
        ("not_selected", "Not Selected"),
        ("failed", "Failed (<50% Threshold)"),
        ("disqualified", "Disqualified"),
        ("under_review", "Under Review"),
    ], string="Final Outcome", default="passed", required=True)

    def web_read(self, specification):
        res = super().web_read(specification)
        if not self.env.su and self:
            self.env["assessment.publication.view.log"].log_backend_candidate_views(self, user=self.env.user)
        return res

    @api.model
    def web_search_read(self, domain, specification, offset=0, limit=None, order=None, count_limit=None):
        res = super().web_search_read(
            domain, specification, offset=offset, limit=limit, order=order, count_limit=count_limit
        )
        if not self.env.su:
            ids = [r["id"] for r in (res.get("records") or []) if r.get("id")]
            if ids:
                self.env["assessment.publication.view.log"].log_backend_candidate_views(
                    self.browse(ids), user=self.env.user
                )
        return res


class AssessmentPublicationViewLog(models.Model):
    _name = "assessment.publication.view.log"
    _description = "Candidate Result Portal View Log"
    _order = "view_datetime desc, id desc"

    _PRIVILEGED_GROUPS = (
        "assessment_system.group_assessment_officer",
        "assessment_system.group_assessment_manager",
        "assessment_system.group_assessment_administrator",
        "custom_recruitment.group_recruitment_officer",
        "custom_recruitment.group_recruitment_manager",
        "custom_recruitment.group_recruitment_administrator",
        "hr.group_hr_user",
        "hr.group_hr_manager",
        "base.group_system",
    )

    publication_id = fields.Many2one("assessment.result.publication", string="Publication", required=True, ondelete="cascade", index=True)
    line_id = fields.Many2one("assessment.result.publication.line", string="Result Line", ondelete="set null", index=True)
    candidate_code = fields.Char(string="Candidate ID Looked Up", required=True, index=True)
    candidate_name_display = fields.Char(string="Candidate Name")
    user_id = fields.Many2one("res.users", string="Viewed By User", ondelete="set null", index=True)
    view_source = fields.Selection([
        ("portal_web", "Web Portal (Logged In)"),
        ("portal_public", "Public Portal Lookup"),
        ("backend_ui", "Odoo Workspace"),
    ], string="Access Channel", default="portal_public", required=True)
    ip_address = fields.Char(string="IP Address")
    view_datetime = fields.Datetime(string="Viewed At", default=fields.Datetime.now, required=True)
    verification_success = fields.Boolean(string="Secondary Verification Passed", default=True)

    @api.model
    def _is_privileged_viewer(self, user):
        if not user or user._is_public():
            return False
        return any(user.has_group(xmlid) for xmlid in self._PRIVILEGED_GROUPS)

    @api.model
    def _is_line_owned_by_user(self, line, user):
        if not user or user._is_public():
            return False
        emp = user.employee_id or self.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)
        if line.user_id and line.user_id.id == user.id:
            return True
        if line.employee_id and ((line.employee_id.user_id and line.employee_id.user_id.id == user.id) or (emp and line.employee_id.id == emp.id)):
            return True
        if line.applicant_id and getattr(line.applicant_id, "partner_id", False) and user.partner_id and line.applicant_id.partner_id.id == user.partner_id.id:
            return True
        for val in (user.login, user.email):
            if val and line.candidate_email and val.strip().lower() == line.candidate_email.strip().lower():
                return True
        return False

    @api.model
    def log_candidate_views(self, lines, *, viewed_code=None, ip_address=None, user=None, view_source="portal_web", debounce_seconds=0):
        """Record candidate view log entries cleanly across public, logged-in portal, and backend views."""
        if not lines:
            return self.browse()
        Log = self.sudo()
        now = fields.Datetime.now()
        cutoff = now - timedelta(seconds=debounce_seconds) if debounce_seconds else False
        vals_list = []
        seen_keys = set()
        user_rec = user if user and not user._is_public() else False

        for line in lines.sudo():
            pub = line.publication_id
            if not pub or pub.state != "published":
                continue
            code = (viewed_code or line.candidate_code or line.application_reference or "").strip() or _("UNKNOWN")
            dedup_key = (pub.id, code.lower(), user_rec.id if user_rec else 0, view_source)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            if cutoff:
                domain = [
                    ("publication_id", "=", pub.id),
                    ("candidate_code", "=ilike", code),
                    ("view_source", "=", view_source),
                    ("view_datetime", ">=", cutoff),
                ]
                if user_rec:
                    domain.append(("user_id", "=", user_rec.id))
                if Log.search_count(domain):
                    continue

            vals_list.append({
                "publication_id": pub.id,
                "line_id": line.id,
                "candidate_code": code,
                "candidate_name_display": line.candidate_name_private or (user_rec.name if user_rec else False),
                "user_id": user_rec.id if user_rec else False,
                "view_source": view_source,
                "ip_address": ip_address or False,
                "view_datetime": now,
                "verification_success": True,
            })

        return Log.create(vals_list) if vals_list else self.browse()

    @api.model
    def log_backend_candidate_views(self, lines, user=None):
        """Log Odoo Workspace result views only when viewed by the candidate themselves (never HR/system scans)."""
        user = user or self.env.user
        if not user or user._is_public() or self._is_privileged_viewer(user):
            return self.browse()
        own_lines = lines.sudo().filtered(lambda l: l.publication_id.state == "published" and self._is_line_owned_by_user(l, user))
        if not own_lines:
            return self.browse()
        ip_addr = False
        try:
            from odoo.http import request
            if request and getattr(request, "httprequest", None):
                fwd = request.httprequest.environ.get("HTTP_X_FORWARDED_FOR")
                ip_addr = fwd.split(",")[0].strip() if fwd else request.httprequest.remote_addr
        except Exception:
            ip_addr = False
        return self.log_candidate_views(
            own_lines,
            ip_address=ip_addr,
            user=user,
            view_source="backend_ui",
            debounce_seconds=300,
        )
