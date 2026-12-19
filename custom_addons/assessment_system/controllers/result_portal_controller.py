# -*- coding: utf-8 -*-

from urllib.parse import urlencode
from werkzeug.exceptions import Forbidden

from odoo import http, fields, _
from odoo.http import request


class ResultPortalController(http.Controller):
    """
    Assessment Result Portal
    ========================
    - Authorized HR / Assessment / Recruitment users: full interactive Assessment Portal
      with vacancy filtering, candidate comparison, complete assessment history (Written Exam,
      CBIS Interview, PMS, Total Score, Rank, Final Outcome, Completion Status).
    - Logged-in Candidates / Employees: automatically see only their own assessment history
      and results across published vacancies (zero cross-candidate data exposure).
    - Public / Anonymous visitors: strict anonymized lookup by Candidate ID / Employee ID
      only (candidate names and other candidates are never exposed).
    """

    _HR_PORTAL_GROUPS = (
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

    def _is_hr_portal_user(self, user):
        if not user or user._is_public():
            return False
        return any(user.has_group(xmlid) for xmlid in self._HR_PORTAL_GROUPS)

    def _serialize_line(self, line, expose_private=False):
        status_sel = dict(line._fields["status"].selection)
        comp_sel = dict(line._fields["completion_status"].selection)
        pub = line.publication_id
        vac = line.vacancy_id or pub.vacancy_id

        history_lines = [h.strip() for h in (line.assessment_history_summary or "").splitlines() if h.strip()]
        return {
            "id": line.id,
            "publication_id": pub.id,
            "share_peer_results": bool(pub.share_peer_results),
            "publication_title": pub.name,
            "publication_date": pub.publication_date,
            "vacancy_id": vac.id if vac else False,
            "vacancy_reference": line.vacancy_reference or (vac.reference if vac else ""),
            "job_title": (line.job_id.name if line.job_id else (vac.job_position.name if vac and vac.job_position else pub.name)) or "",
            "recruitment_type": dict(pub._fields["recruitment_type"].selection).get(pub.recruitment_type, pub.recruitment_type or ""),
            "candidate_code": line.candidate_code or "",
            "application_reference": line.application_reference or line.candidate_code or "",
            "candidate_name": (line.candidate_name_private or "") if expose_private else "",
            "exam_score": line.exam_score,
            "exam_status_label": line.exam_status_label or f"{line.exam_score:.2f}%",
            "exam_attempt_ref": line.exam_attempt_id.name if line.exam_attempt_id else "",
            "interview_score": line.interview_score,
            "interview_status_label": line.interview_status_label or f"{line.interview_score:.2f}%",
            "cbis_session_ref": line.cbis_candidate_id.session_id.name if line.cbis_candidate_id and line.cbis_candidate_id.session_id else "",
            "pms_score": line.pms_score,
            "pms_status_label": line.pms_status_label or "",
            "transfer_additional_score": line.transfer_additional_score,
            "total_score": line.total_score,
            "rank": line.rank,
            "status_key": line.status,
            "status": status_sel.get(line.status, line.status),
            "completion_status_key": line.completion_status,
            "completion_status": comp_sel.get(line.completion_status, line.completion_status or ""),
            "minute_ref": line.selection_minute_id.name if line.selection_minute_id else "",
            "history_lines": history_lines,
        }

    def _build_own_candidate_domain(self, user, active_publications):
        emp = user.employee_id or request.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)
        code_tokens = set()
        for val in (user.login, user.email, user.name):
            if val:
                code_tokens.add(val.strip())
        if emp:
            for val in (emp.identification_id, emp.barcode, getattr(emp, "emp_id", False), f"EMP-{emp.id:05d}"):
                if val:
                    code_tokens.add(str(val).strip())

        or_branches = [
            ("user_id", "=", user.id),
            ("employee_id.user_id", "=", user.id),
            ("applicant_id.partner_id.user_ids", "in", [user.id]),
        ]
        if emp:
            or_branches.append(("employee_id", "=", emp.id))
        if user.login:
            or_branches.append(("candidate_email", "=ilike", user.login.strip()))
        if user.email:
            or_branches.append(("candidate_email", "=ilike", user.email.strip()))
        if code_tokens:
            or_branches.append(("candidate_code", "in", list(code_tokens)))

        # Prefix with '|' for len(or_branches) - 1
        domain = [("publication_id", "in", active_publications.ids)]
        if len(or_branches) > 1:
            domain.extend(["|"] * (len(or_branches) - 1))
        domain.extend(or_branches)
        return domain

    def _get_client_ip(self):
        fwd = request.httprequest.environ.get("HTTP_X_FORWARDED_FOR")
        if fwd:
            return fwd.split(",")[0].strip()
        return request.httprequest.remote_addr

    @http.route("/portal/assessment/results", type="http", auth="public", website=True, sitemap=False)
    def render_result_portal(self, candidate_code=None, vacancy_id=None, status=None, q=None, **kwargs):
        user = request.env.user
        is_logged_in = bool(user and not user._is_public())
        is_hr_user = self._is_hr_portal_user(user)

        active_publications = request.env["assessment.result.publication"].sudo().search([
            ("state", "=", "published")
        ], order="publication_date desc, id desc")

        results = []
        searched = False
        selected_vacancy_id = 0
        if vacancy_id and str(vacancy_id).isdigit():
            selected_vacancy_id = int(vacancy_id)
        status_filter = (status or "").strip()
        search_query = (q or candidate_code or "").strip()

        Line = request.env["assessment.result.publication.line"].sudo()

        if is_hr_user:
            # Authorized HR / Assessment user: automatically display organized vacancy & candidate results
            searched = True
            domain = [("publication_id", "in", active_publications.ids)]
            if selected_vacancy_id:
                domain.append(("vacancy_id", "=", selected_vacancy_id))
            if status_filter:
                domain.append(("status", "=", status_filter))
            if search_query:
                domain.extend([
                    "|", "|", "|", "|", "|", "|",
                    ("candidate_name_private", "ilike", search_query),
                    ("candidate_code", "ilike", search_query),
                    ("application_reference", "ilike", search_query),
                    ("vacancy_reference", "ilike", search_query),
                    ("job_id.name", "ilike", search_query),
                    ("employee_id.identification_id", "ilike", search_query),
                    ("employee_id.barcode", "ilike", search_query),
                ])

            matching_lines = Line.search(domain, order="vacancy_id desc, rank asc, total_score desc, id asc")
            for line in matching_lines:
                results.append(self._serialize_line(line, expose_private=True))

        elif is_logged_in:
            # Authenticated Employee / Candidate: show own results, plus same-vacancy peers ONLY where HR enabled sharing
            searched = True
            own_domain = self._build_own_candidate_domain(user, active_publications)
            own_lines = Line.search(own_domain, order="publication_id desc, rank asc, id desc")
            shared_pubs = own_lines.mapped("publication_id").filtered(lambda p: p.share_peer_results)
            if shared_pubs:
                shared_vacs = own_lines.filtered(lambda l: l.vacancy_id and l.publication_id in shared_pubs).mapped("vacancy_id")
                if shared_vacs:
                    vis_domain = [
                        ("publication_id", "in", active_publications.ids),
                        "|",
                        ("id", "in", own_lines.ids),
                        "&",
                        ("publication_id.share_peer_results", "=", True),
                        "|",
                        ("publication_id", "in", shared_pubs.ids),
                        ("vacancy_id", "in", shared_vacs.ids),
                    ]
                else:
                    vis_domain = [
                        ("publication_id", "in", active_publications.ids),
                        "|",
                        ("id", "in", own_lines.ids),
                        ("publication_id", "in", shared_pubs.ids),
                    ]
            else:
                vis_domain = [("id", "in", own_lines.ids)]

            if selected_vacancy_id:
                vis_domain.append(("vacancy_id", "=", selected_vacancy_id))
            if status_filter:
                vis_domain.append(("status", "=", status_filter))
            matching_lines = Line.search(vis_domain, order="vacancy_id desc, rank asc, total_score desc, id asc")
            for line in matching_lines:
                results.append(self._serialize_line(line, expose_private=True))
            own_viewed = matching_lines & own_lines
            if own_viewed:
                request.env["assessment.publication.view.log"].sudo().log_candidate_views(
                    own_viewed,
                    ip_address=self._get_client_ip(),
                    user=user,
                    view_source="portal_web",
                    debounce_seconds=0,
                )

        elif candidate_code and candidate_code.strip():
            # Public / Anonymous visitor: strictly anonymized lookup by Candidate ID / Employee ID
            searched = True
            cleaned_code = candidate_code.strip()
            matching_lines = Line.search([
                ("publication_id", "in", active_publications.ids),
                "|", "|", "|",
                ("candidate_code", "=ilike", cleaned_code),
                ("application_reference", "=ilike", cleaned_code),
                ("employee_id.identification_id", "=ilike", cleaned_code),
                ("employee_id.barcode", "=ilike", cleaned_code),
            ], order="publication_id desc, rank asc")

            for line in matching_lines:
                results.append(self._serialize_line(line, expose_private=False))
            if matching_lines:
                request.env["assessment.publication.view.log"].sudo().log_candidate_views(
                    matching_lines,
                    viewed_code=cleaned_code,
                    ip_address=self._get_client_ip(),
                    user=None,
                    view_source="portal_public",
                    debounce_seconds=0,
                )

        # Build vacancy filter list & grouped vacancy sections for organized display
        vacancy_options = []
        seen_vacs = set()
        for pub in active_publications:
            if pub.vacancy_id and pub.vacancy_id.id not in seen_vacs:
                seen_vacs.add(pub.vacancy_id.id)
                vacancy_options.append({
                    "id": pub.vacancy_id.id,
                    "label": f"{pub.vacancy_reference or ''} - {pub.job_id.name if pub.job_id else pub.name}".strip(" -"),
                })

        vacancy_groups = []
        groups_map = {}
        for res in results:
            gkey = res["vacancy_id"] or f"pub_{res['publication_id']}"
            if gkey not in groups_map:
                grp = {
                    "key": gkey,
                    "publication_id": res["publication_id"],
                    "share_peer_results": res["share_peer_results"],
                    "vacancy_reference": res["vacancy_reference"],
                    "job_title": res["job_title"],
                    "publication_title": res["publication_title"],
                    "recruitment_type": res["recruitment_type"],
                    "completion_status": res["completion_status"],
                    "publication_date": res["publication_date"],
                    "candidates": [],
                }
                groups_map[gkey] = grp
                vacancy_groups.append(grp)
            elif res["share_peer_results"]:
                groups_map[gkey]["share_peer_results"] = True
            groups_map[gkey]["candidates"].append(res)

        scoped_pubs = active_publications.filtered(lambda p: p.vacancy_id.id == selected_vacancy_id) if selected_vacancy_id else active_publications
        all_shared_enabled = bool(scoped_pubs) and all(p.share_peer_results for p in scoped_pubs)
        any_shared_enabled = any(p.share_peer_results for p in scoped_pubs)

        kpi = {
            "batches": len(active_publications),
            "total": len(results),
            "selected": sum(1 for r in results if r["status_key"] == "selected"),
            "reserve": sum(1 for r in results if r["status_key"] == "reserve"),
            "failed": sum(1 for r in results if r["status_key"] in ("failed", "disqualified", "not_selected")),
        }

        return request.render("assessment_system.portal_results_dashboard", {
            "is_logged_in": is_logged_in,
            "is_hr_user": is_hr_user,
            "searched": searched,
            "candidate_code": candidate_code or "",
            "search_query": search_query,
            "selected_vacancy_id": selected_vacancy_id,
            "status_filter": status_filter,
            "vacancy_options": vacancy_options,
            "results": results,
            "vacancy_groups": vacancy_groups,
            "all_shared_enabled": all_shared_enabled,
            "any_shared_enabled": any_shared_enabled,
            "kpi": kpi,
            "publications": active_publications,
        })

    @http.route("/portal/assessment/results/toggle_peer_visibility", type="http", auth="user", methods=["POST"], website=True, sitemap=False)
    def toggle_peer_visibility(self, publication_id=None, target_state=None, vacancy_id=None, status=None, q=None, **kwargs):
        user = request.env.user
        if not self._is_hr_portal_user(user):
            raise Forbidden()

        Pub = request.env["assessment.result.publication"].sudo()
        if publication_id and str(publication_id).isdigit():
            pubs = Pub.browse(int(publication_id)).exists()
        else:
            dom = [("state", "=", "published")]
            if vacancy_id and str(vacancy_id).isdigit():
                dom.append(("vacancy_id", "=", int(vacancy_id)))
            pubs = Pub.search(dom)

        if pubs:
            if target_state in ("1", "true", "True"):
                pubs.write({"share_peer_results": True})
            elif target_state in ("0", "false", "False"):
                pubs.write({"share_peer_results": False})
            else:
                for p in pubs:
                    p.write({"share_peer_results": not p.share_peer_results})

        params = {}
        if vacancy_id and str(vacancy_id).isdigit():
            params["vacancy_id"] = vacancy_id
        if status:
            params["status"] = status
        if q:
            params["q"] = q
        redirect_url = "/portal/assessment/results"
        if params:
            redirect_url = f"{redirect_url}?{urlencode(params)}"
        return request.redirect(redirect_url)
