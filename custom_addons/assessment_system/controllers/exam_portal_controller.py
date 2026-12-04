# -*- coding: utf-8 -*-

import json
from datetime import datetime, timedelta
from odoo import http, fields, _
from odoo.http import request


class ExamPortalController(http.Controller):
    """
    Secure Online Exam Delivery & Proctoring Engine (FR-EXM-018 - FR-EXM-028)
    ========================================================================
    Renders clean, distraction-free candidate assessment UI outside backend chrome,
    handles client-server timer synchronization, auto-save (every 30s), anti-cheat
    event logging, automated submission, and interruption/resumption management.
    """

    @http.route("/exam/session/<string:token>", type="http", auth="public", website=True, sitemap=False)
    def render_exam_session(self, token, **kwargs):
        attempt = request.env["exam.candidate.attempt"].sudo().search([
            ("access_token", "=", token)
        ], limit=1)

        if not attempt:
            return request.render("assessment_system.exam_error_page", {
                "error_title": _("Invalid Access Link"),
                "error_message": _("This assessment access link is invalid or does not exist. Please contact Bunna Bank HR."),
            })

        # Check session state
        session = attempt.session_id
        now = fields.Datetime.now()

        if attempt.state == "completed":
            return request.render("assessment_system.exam_completed_page", {
                "attempt": attempt,
                "message": _("Your examination has already been successfully submitted. Thank you."),
            })
        elif attempt.state == "disqualified":
            return request.render("assessment_system.exam_disqualified_page", {
                "attempt": attempt,
                "reason": attempt.disqualification_reason or _("Anti-cheating violation threshold exceeded."),
            })
        elif attempt.state == "interrupted":
            latest_interruption = attempt.interruption_ids[:1]
            ans_count = len(attempt.answer_ids.filtered(lambda a: bool(a.selected_option_id or a.selected_option_ids or (a.text_answer and a.text_answer.strip()))))
            return request.render("assessment_system.exam_interrupted_page", {
                "attempt": attempt,
                "session": session,
                "interruption": latest_interruption,
                "remaining_seconds": attempt.stored_remaining_seconds,
                "answered_count": ans_count,
                "total_count": len(attempt.answer_ids),
                "message": _("Your examination was interrupted due to a technical interruption. Your progress and remaining time are securely saved. Please contact the HR Assessment Team to resume your exam."),
            })

        # Check if exam window is active or not yet started
        vac = attempt.vacancy_id or (session.vacancy_id if session else False) or (attempt.exam_id.vacancy_id if attempt.exam_id else False)
        
        # Retrieve candidate's preferred hiring work units selected during application
        candidate_pref_units = request.env["operating.unit"]
        candidate_default_unit = False

        if attempt.employee_id and "employee.recruitment.available" in request.env:
            era_domain = [
                "|",
                ("employee_id", "=", attempt.employee_id.id),
                ("employee_user_id", "=", attempt.employee_id.user_id.id if attempt.employee_id.user_id else 0),
            ]
            if vac:
                era_domain = ["&"] + era_domain + [
                    "|",
                    ("vacancy_id", "=", vac.id),
                    ("job_vacancy_id", "=", vac.id),
                ]
            era = request.env["employee.recruitment.available"].sudo().search(era_domain, order="id desc", limit=1)
            if era:
                pref_units = []
                for i in range(1, 11):
                    ou = getattr(era, f"preference_{i}_work_unit_id", False)
                    if ou and ou.exists() and ou.id not in [u.id for u in pref_units]:
                        pref_units.append(ou)
                if not pref_units and getattr(era, "preferred_location", False):
                    pref_loc = str(era.preferred_location).strip()
                    if pref_loc.isdigit():
                        ou_by_id = request.env["operating.unit"].sudo().browse(int(pref_loc))
                        if ou_by_id.exists():
                            pref_units.append(ou_by_id)
                    else:
                        ou_search = request.env["operating.unit"].sudo().search([("name", "=ilike", pref_loc)], limit=1)
                        if ou_search:
                            pref_units.append(ou_search)

                if pref_units:
                    candidate_pref_units = request.env["operating.unit"].sudo().browse([u.id for u in pref_units])
                    candidate_default_unit = pref_units[0]

        elif attempt.applicant_id and "hr.applicant" in request.env:
            app = attempt.applicant_id
            app_units = []
            if getattr(app, "first_choice_work_unit_id", False) and app.first_choice_work_unit_id.exists():
                app_units.append(app.first_choice_work_unit_id)
            if getattr(app, "operating_unit_id", False) and app.operating_unit_id.exists() and app.operating_unit_id not in app_units:
                app_units.append(app.operating_unit_id)
            if app_units:
                candidate_pref_units = request.env["operating.unit"].sudo().browse([u.id for u in app_units])
                candidate_default_unit = app_units[0]

        # Target hiring work units to list for candidate:
        # Strictly show what the employee selected during application!
        if candidate_pref_units:
            available_work_units = candidate_pref_units
        elif vac:
            available_work_units = vac.get_hiring_operating_units() if hasattr(vac, "get_hiring_operating_units") else (vac.operating_unit_id or request.env["operating.unit"])
        elif attempt.target_work_unit_id:
            available_work_units = attempt.target_work_unit_id
        else:
            available_work_units = request.env["operating.unit"]

        # Ensure attempt target_work_unit_id is initialized from the candidate's application choice
        if not attempt.target_work_unit_id:
            init_unit = candidate_default_unit or (available_work_units[0] if available_work_units else False)
            if init_unit:
                attempt.sudo().write({"target_work_unit_id": init_unit.id})

        if (session.start_datetime and now < session.start_datetime) or session.state in ["draft", "scheduled"]:
            start_iso = session.start_datetime.isoformat() if session.start_datetime else ""
            now_iso = now.isoformat()
            return request.render("assessment_system.exam_waiting_page", {
                "attempt": attempt,
                "session": session,
                "exam": attempt.exam_id,
                "start_time_iso": start_iso,
                "server_time_iso": now_iso,
                "duration_minutes": session.duration_minutes or (attempt.exam_id.duration_minutes if attempt.exam_id else 60),
                "available_work_units": available_work_units,
                "message": _("This examination session has not started yet. It is scheduled to start on %s.") % (session.start_datetime or "Soon"),
            })
        elif session.end_datetime and now > session.end_datetime and attempt.state not in ["in_progress", "completed", "interrupted"]:
            if not (attempt.allow_extended_sitting and attempt.extended_end_datetime and now <= attempt.extended_end_datetime):
                return request.render("assessment_system.exam_error_page", {
                    "error_title": _("Exam Window Closed"),
                    "error_message": _("The scheduled time window for this examination has closed."),
                })

        # Auto-initialize questions if not yet populated
        if not attempt.answer_ids:
            attempt._initialize_candidate_questions()

        # Check total allocated duration
        total_duration_minutes = session.duration_minutes or (attempt.exam_id.duration_minutes if attempt.exam_id else 60)
        total_duration_seconds = int(total_duration_minutes * 60)

        # If candidate state is assigned/invited, activate exam attempt directly
        if attempt.state in ["assigned", "invited"]:
            attempt.write({
                "state": "in_progress",
                "start_datetime": now,
                "login_datetime": attempt.login_datetime or now,
                "stored_remaining_seconds": total_duration_seconds,
            })
            start_time = now
            remaining_seconds = total_duration_seconds
        else:
            start_time = attempt.start_datetime or now
            if attempt.stored_remaining_seconds > 0:
                elapsed_seconds = (now - start_time).total_seconds()
                remaining_seconds = max(0, int(attempt.stored_remaining_seconds - elapsed_seconds))
            else:
                elapsed_seconds = (now - start_time).total_seconds()
                remaining_seconds = max(0, int(total_duration_seconds - elapsed_seconds))

        if remaining_seconds <= 0 and attempt.state == "in_progress":
            attempt.action_submit_exam()
            return request.render("assessment_system.exam_completed_page", {
                "attempt": attempt,
                "message": _("Time has expired. Your examination has been automatically finalized and submitted."),
            })

        # Determine initial question index (e.g. from last active sequence or first unanswered)
        initial_question_index = max(0, (attempt.last_active_sequence or 1) - 1)
        if initial_question_index >= len(attempt.answer_ids):
            initial_question_index = 0

        # Render active exam interface
        return request.render("assessment_system.exam_portal_interface", {
            "attempt": attempt,
            "session": session,
            "exam": attempt.exam_id,
            "answers": attempt.answer_ids.sorted(key=lambda a: a.sequence),
            "remaining_seconds": remaining_seconds,
            "total_duration_seconds": total_duration_seconds,
            "initial_question_index": initial_question_index,
            "available_work_units": available_work_units,
        })

    @http.route("/exam/session/<string:token>/update_target_work_unit", type="jsonrpc", auth="public", methods=["POST"])
    def update_target_work_unit(self, token, target_work_unit_id=None, **kwargs):
        attempt = request.env["exam.candidate.attempt"].sudo().search([("access_token", "=", token)], limit=1)
        if not attempt:
            return {"status": "error", "message": "Invalid examination access token."}
        if not target_work_unit_id:
            return {"status": "error", "message": "Please select a valid work unit."}

        try:
            unit_id = int(target_work_unit_id)
        except (ValueError, TypeError):
            return {"status": "error", "message": "Invalid work unit ID."}

        ou = request.env["operating.unit"].sudo().browse(unit_id)
        if not ou.exists():
            return {"status": "error", "message": "Work unit not found."}

        # 1. Update attempt target_work_unit_id
        attempt.write({"target_work_unit_id": ou.id})

        # 2. Sync to Selected Candidates (new.internal.recruitment.selected.candidates)
        vac = attempt.vacancy_id or (attempt.session_id.vacancy_id if attempt.session_id else False) or (attempt.exam_id.vacancy_id if attempt.exam_id else False)
        if attempt.employee_id and "new.internal.recruitment.selected.candidates" in request.env:
            Cand = request.env["new.internal.recruitment.selected.candidates"].sudo()
            cand_domain = [("emp_name", "=", attempt.employee_id.id)]
            if vac:
                cand_domain.append("|")
                cand_domain.append(("vacancy_id", "=", vac.id))
                cand_domain.append(("new_int_sel_cand.vacancy_id", "=", vac.id))
            cands = Cand.search(cand_domain)
            if cands:
                cands.write({"assigned_work_unit_id": ou.id})

        # 3. Sync to Internal Job Position preferences (employee.recruitment.available)
        if attempt.employee_id and "employee.recruitment.available" in request.env:
            Era = request.env["employee.recruitment.available"].sudo()
            era_domain = [("employee_id", "=", attempt.employee_id.id)]
            if vac:
                era_domain.append(("vacancy_id", "=", vac.id))
            eras = Era.search(era_domain)
            for era in eras:
                era_vals = {}
                for i in range(2, 11):
                    field_name = f"preference_{i}_work_unit_id"
                    if getattr(era, field_name).id == ou.id:
                        era_vals[field_name] = era.preference_1_work_unit_id.id or False
                era_vals["preference_1_work_unit_id"] = ou.id
                era.write(era_vals)

        # 4. Sync to External Applicant if applicable
        if attempt.applicant_id:
            app_vals = {}
            if "first_choice_work_unit_id" in attempt.applicant_id._fields:
                app_vals["first_choice_work_unit_id"] = ou.id
            if "operating_unit_id" in attempt.applicant_id._fields:
                app_vals["operating_unit_id"] = ou.id
            if app_vals:
                attempt.applicant_id.sudo().write(app_vals)

        return {
            "status": "success",
            "work_unit_id": ou.id,
            "work_unit_name": ou.name,
        }

    @http.route("/exam/session/<string:token>/start", type="jsonrpc", auth="public", methods=["POST"])
    def start_exam(self, token, **kwargs):
        attempt = request.env["exam.candidate.attempt"].sudo().search([("access_token", "=", token)], limit=1)
        if not attempt:
            return {"status": "error", "message": "Invalid token"}
        try:
            attempt.action_start_exam()
            return {"status": "success", "start_datetime": str(attempt.start_datetime)}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    @http.route("/exam/session/<string:token>/save", type="jsonrpc", auth="public", methods=["POST"])
    def auto_save_answers(self, token, **kwargs):
        """Auto-save endpoint called every 30s and before final submission (FR-EXM-027)"""
        attempt = request.env["exam.candidate.attempt"].sudo().search([("access_token", "=", token)], limit=1)
        if not attempt or attempt.state == "completed":
            return {"status": "error", "message": "Attempt not active or already completed"}
        if attempt.state == "disqualified":
            return {"status": "disqualified", "action": "disqualified", "message": attempt.disqualification_reason or _("Candidate is disqualified")}
        if attempt.state == "interrupted":
            return {"status": "interrupted", "action": "interrupted", "message": _("Examination is interrupted pending HR review.")}

        # Track telemetry & remaining seconds
        now = fields.Datetime.now()
        attempt_vals = {"last_heartbeat_datetime": now}
        remaining_seconds = kwargs.get("remaining_seconds")
        last_seq = kwargs.get("last_sequence")
        if remaining_seconds is not None:
            attempt_vals["stored_remaining_seconds"] = max(0, int(remaining_seconds))
        if last_seq:
            attempt_vals["last_active_sequence"] = int(last_seq)
        attempt.write(attempt_vals)

        answers_payload = kwargs.get("answers", [])
        for ans_data in answers_payload:
            ans_id = ans_data.get("answer_id")
            answer = attempt.answer_ids.filtered(lambda a: a.id == ans_id)
            if not answer:
                continue

            vals = {"last_saved_datetime": now}
            if "selected_option_id" in ans_data:
                opt_id = ans_data["selected_option_id"]
                vals["selected_option_id"] = int(opt_id) if opt_id else False
                if vals["selected_option_id"]:
                    opt = request.env["exam.question.option"].sudo().browse(vals["selected_option_id"])
                    if opt.exists():
                        vals["text_answer"] = opt.option_text
            if "selected_option_ids" in ans_data:
                vals["selected_option_ids"] = [(6, 0, ans_data["selected_option_ids"] or [])]
            if "text_answer" in ans_data and not vals.get("selected_option_id"):
                vals["text_answer"] = ans_data["text_answer"] or ""
            if "is_marked_for_review" in ans_data:
                vals["is_marked_for_review"] = bool(ans_data["is_marked_for_review"])

            answer.write(vals)

        return {"status": "saved", "saved_at": str(now)}

    @http.route("/exam/session/<string:token>/report_interruption", type="jsonrpc", auth="public", methods=["POST"])
    def report_interruption(self, token, **kwargs):
        """Called by client telemetry when an interruption is detected (e.g. offline, unexpected closure)"""
        attempt = request.env["exam.candidate.attempt"].sudo().search([("access_token", "=", token)], limit=1)
        if not attempt:
            return {"status": "error", "message": "Invalid token"}
        if attempt.state in ["completed", "disqualified"]:
            return {"status": "ignored"}

        interruption_type = kwargs.get("interruption_type", "network_disconnection")
        details = kwargs.get("details", "Client reported interruption")
        remaining_seconds = kwargs.get("remaining_seconds")
        last_seq = kwargs.get("last_sequence")

        log = attempt.action_record_interruption(
            interruption_type=interruption_type,
            details=details,
            source="client_telemetry",
            remaining_seconds=remaining_seconds,
            last_sequence=last_seq
        )
        return {"status": "interrupted", "interruption_ref": log.name}

    @http.route("/exam/session/<string:token>/beacon", type="http", auth="public", methods=["POST"], csrf=False)
    def receive_unload_beacon(self, token, **kwargs):
        """Receives navigator.sendBeacon payload on sudden window close or browser crash"""
        attempt = request.env["exam.candidate.attempt"].sudo().search([("access_token", "=", token)], limit=1)
        if attempt and attempt.state == "in_progress":
            try:
                raw_data = request.httprequest.data
                payload = json.loads(raw_data.decode("utf-8")) if raw_data else {}
                remaining_sec = payload.get("remaining_seconds")
                last_seq = payload.get("last_sequence")
                details = payload.get("details", "Browser window closed unexpectedly.")
                attempt.action_record_interruption(
                    interruption_type="browser_crash",
                    details=details,
                    source="client_telemetry",
                    remaining_seconds=remaining_sec,
                    last_sequence=last_seq
                )
            except Exception:
                pass
        return http.Response("OK", status=200)

    @http.route("/exam/session/<string:token>/event", type="jsonrpc", auth="public", methods=["POST"])
    def record_proctor_event(self, token, **kwargs):
        """Receives anti-cheating violation signals from client agent (FR-EXM-021 - FR-EXM-023)"""
        attempt = request.env["exam.candidate.attempt"].sudo().search([("access_token", "=", token)], limit=1)
        if not attempt:
            return {"status": "error", "message": "Invalid token"}
        if attempt.state == "completed":
            return {"status": "ignored"}
        if attempt.state == "disqualified":
            return {"action": "disqualified", "message": attempt.disqualification_reason or _("You have been disqualified.")}
        if attempt.state == "interrupted":
            return {"action": "interrupted", "message": _("Examination is interrupted pending HR review.")}

        event_type = kwargs.get("event_type", "tab_switch")
        details = kwargs.get("details", "")
        res = attempt.record_proctor_event(event_type, details)
        return res

    @http.route("/exam/session/<string:token>/submit", type="jsonrpc", auth="public", methods=["POST"])
    def submit_exam(self, token, **kwargs):
        """Final submission triggered by candidate or timer auto-submit (FR-EXM-024)"""
        attempt = request.env["exam.candidate.attempt"].sudo().search([("access_token", "=", token)], limit=1)
        if not attempt:
            return {"status": "error", "message": "Invalid token"}

        # Save final answers payload first
        answers_payload = kwargs.get("answers", [])
        if answers_payload:
            self.auto_save_answers(token, answers=answers_payload)

        # Execute automated grading & status update
        attempt.action_submit_exam()
        return {
            "status": "submitted",
            "objective_score": attempt.objective_score,
            "total_score": attempt.total_score,
            "score_percentage": attempt.score_percentage,
            "is_passed": attempt.is_passed,
        }
