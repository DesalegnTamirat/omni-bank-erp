# -*- coding: utf-8 -*-

import base64
import io
import re
from datetime import date, datetime

import openpyxl
from odoo import api, fields, models, _


def _to_record_id(val):
    return val.id if hasattr(val, "id") else (val if isinstance(val, int) and val else False)


def _as_date(val):
    if not val:
        return False
    return val.date() if isinstance(val, datetime) else val


def _as_local_date(env, val):
    """Convert a Date or Datetime to the current user's local Date safely."""
    if not val:
        return False
    if isinstance(val, datetime):
        return fields.Datetime.context_timestamp(env.user, val).date()
    return val


def _days_between(start_dt, end_dt):
    """Return calendar day difference when both dates exist, else None (never fabricate 0)."""
    if not start_dt or not end_dt:
        return None
    return (end_dt - start_dt).days


def _fiscal_year(dt):
    """Return Ethiopian banking fiscal start year (Jul 1 - Jun 30), e.g. 2026-12 -> 2026 (FY26/27)."""
    if not dt:
        return 0
    return dt.year if dt.month >= 7 else dt.year - 1


def _date_quarter(dt):
    """Return fiscal quarter (1..4) starting July 1: Q1=Jul-Sep, Q2=Oct-Dec, Q3=Jan-Mar, Q4=Apr-Jun."""
    if not dt:
        return 0
    return ((dt.month - 7) % 12) // 3 + 1


def _quarter_bounds(year, quarter):
    """Return (start_date, end_date) for fiscal year (Jul 1 - Jun 30) and fiscal quarter 1..4."""
    if not year:
        return None, None
    y = int(year)
    if quarter and int(quarter) in (1, 2, 3, 4):
        q = int(quarter)
        if q == 1:
            return date(y, 7, 1), date(y, 9, 30)
        if q == 2:
            return date(y, 10, 1), date(y, 12, 31)
        if q == 3:
            return date(y + 1, 1, 1), date(y + 1, 3, 31)
        return date(y + 1, 4, 1), date(y + 1, 6, 30)
    return date(y, 7, 1), date(y + 1, 6, 30)


class JobVacancyEfficiency(models.Model):
    """Non-intrusive Time-to-Fill & Recruitment Efficiency computed fields (FR-REC-084)."""
    _inherit = "job.vacancy"

    efficiency_department_id = fields.Many2one(
        "hr.department",
        string="Directorate / Department",
        compute="_compute_efficiency_metrics",
        store=False,
    )
    vacancy_filled_date = fields.Date(
        string="Vacancy Filled Date",
        compute="_compute_efficiency_metrics",
        store=False,
    )
    time_to_fill_days = fields.Integer(
        string="Time-to-Fill (Days)",
        compute="_compute_efficiency_metrics",
        store=False,
    )
    efficiency_status = fields.Selection(
        [
            ("filled", "Filled"),
            ("in_progress", "In Progress"),
            ("cancelled_closed", "Cancelled / Closed"),
        ],
        string="Efficiency Status",
        compute="_compute_efficiency_metrics",
        store=False,
    )

    @api.depends(
        "state", "vacancy_status", "recruitment_step", "employees_promoted",
        "opening_date", "release_date", "write_date",
        "operating_unit_id", "operating_unit_id.department",
        "job_position", "job_position.department_id",
        "recruitment_request_id", "recruitment_request_id.department_id",
    )
    def _compute_efficiency_metrics(self):
        vac_ids = [vid for vid in self.ids if isinstance(vid, int)]
        int_date_map = {}
        letter_date_map = {}
        app_date_map = {}

        if vac_ids:
            IntCand = self.env.get("new.internal.recruitment.selected.candidates")
            if IntCand is not None:
                cands = IntCand.sudo().search([
                    "|",
                    ("vacancy_id", "in", vac_ids),
                    ("new_int_sel_cand.vacancy_id", "in", vac_ids),
                    "|",
                    ("promotion_status", "in", ["promoted", "released"]),
                    ("transfer_status", "in", ["transferred", "released"]),
                ])
                for c in cands:
                    vid = _to_record_id(c.vacancy_id) or (
                        _to_record_id(c.new_int_sel_cand.vacancy_id) if c.new_int_sel_cand else False
                    )
                    dt = _as_date(c.release_date or c.promotion_date or c.acceptance_date)
                    if vid and dt and (vid not in int_date_map or dt > int_date_map[vid]):
                        int_date_map[vid] = dt

            EmpLetter = self.env.get("recruitment.employment.letter")
            if EmpLetter is not None:
                letters = EmpLetter.sudo().search([
                    ("vacancy_id", "in", vac_ids),
                    ("state", "in", ["issued", "approved", "sent"]),
                ])
                for l in letters:
                    vid = _to_record_id(l.vacancy_id)
                    dt = _as_date(l.effective_date or l.letter_date)
                    if vid and dt and (vid not in letter_date_map or dt > letter_date_map[vid]):
                        letter_date_map[vid] = dt

            apps = self.env["hr.applicant"].sudo().search([
                ("app_reference", "in", vac_ids),
                ("employee_id", "!=", False),
                ("job_offer_status", "=", "accepted"),
            ])
            for a in apps:
                vid = _to_record_id(a.app_reference)
                dt = _as_date(
                    getattr(a, "employment_start_date", False)
                    or getattr(a.employee_id, "service_start_date", False)
                    or a.date_closed
                )
                if vid and dt and (vid not in app_date_map or dt > app_date_map[vid]):
                    app_date_map[vid] = dt

        for vac in self:
            ous = (
                vac.get_hiring_operating_units()
                if hasattr(vac, "get_hiring_operating_units")
                else vac.operating_unit_id
            )
            primary_ou = vac.operating_unit_id or (ous[:1] if ous else False)
            dept = (
                (primary_ou.department if primary_ou and getattr(primary_ou, "department", False) else False)
                or (vac.recruitment_request_id.department_id if vac.recruitment_request_id else False)
                or (vac.job_position.department_id if vac.job_position else False)
            )
            vac.efficiency_department_id = dept.id if dept else False

            vid = vac.id if isinstance(vac.id, int) else False
            cand_dt = int_date_map.get(vid) if vid else False
            let_dt = letter_date_map.get(vid) if vid else False
            app_dt = app_date_map.get(vid) if vid else False

            is_filled = bool(
                vac.state != "cancel"
                and (vac.employees_promoted or vac.recruitment_step == "done" or cand_dt or let_dt or app_dt)
            )

            if is_filled:
                dates = [d for d in (cand_dt, let_dt, app_dt) if d]
                filled_dt = max(dates) if dates else (
                    vac.release_date
                    or (vac.write_date.date() if vac.write_date else vac.opening_date)
                )
                vac.vacancy_filled_date = filled_dt
                if filled_dt and vac.opening_date:
                    vac.time_to_fill_days = max(0, (filled_dt - vac.opening_date).days)
                else:
                    vac.time_to_fill_days = 0
                vac.efficiency_status = "filled"
            elif vac.state == "cancel" or vac.vacancy_status == "closed":
                vac.vacancy_filled_date = False
                vac.time_to_fill_days = 0
                vac.efficiency_status = "cancelled_closed"
            else:
                vac.vacancy_filled_date = False
                vac.time_to_fill_days = 0
                vac.efficiency_status = "in_progress"


class RecruitmentEfficiencyExportWizard(models.TransientModel):
    _name = "recruitment.efficiency.export.wizard"
    _description = "Recruitment Efficiency Export File Holder"

    excel_file = fields.Binary(string="Excel File", readonly=True)
    file_name = fields.Char(string="File Name", readonly=True)


class RecruitmentEfficiencyDashboardService(models.AbstractModel):
    _name = "recruitment.efficiency.dashboard.service"
    _inherit = ["hr.bunna.excel.report.mixin"]
    _description = "Recruitment Efficiency & Time-to-Fill Analytics Service"

    _FULL_ACCESS_GROUPS = (
        "base.group_system",
        "hr.group_hr_user",
        "hr.group_hr_manager",
        "custom_recruitment.group_recruitment_officer",
        "custom_recruitment.group_recruitment_manager",
        "custom_recruitment.group_recruitment_administrator",
    )

    @api.model
    def _get_allowed_ou_ids(self):
        """Return None for full bank-wide HR/Recruitment access, or restricted OU IDs for unit users."""
        if self.env.su or any(self.env.user.has_group(g) for g in self._FULL_ACCESS_GROUPS):
            return None
        user = self.env.user
        emp = user.employee_id
        ous = self.env["operating.unit"]
        if getattr(user, "default_operating_unit_id", False):
            ous |= user.default_operating_unit_id
        if getattr(user, "operating_unit_ids", False):
            ous |= user.operating_unit_ids
        if emp and getattr(emp, "default_operating_unit_id", False):
            ous |= emp.default_operating_unit_id
        if emp and getattr(emp, "operating_unit_ids", False):
            ous |= emp.operating_unit_ids
        if ous:
            child_ous = self.env["operating.unit"].sudo().search([("parent_unit", "in", ous.ids)])
            ous |= child_ous
        return ous.ids

    @api.model
    def _get_vac_operating_units(self, vac):
        """Return all unique operating units linked to a vacancy without duplicating the vacancy."""
        if hasattr(vac, "get_hiring_operating_units"):
            ous = vac.get_hiring_operating_units()
            if ous:
                return ous
        ous = vac.hiring_operating_unit_ids | vac.hiring_details.mapped("work_unit")
        if not ous and vac.operating_unit_id:
            ous = vac.operating_unit_id
        return ous

    @api.model
    def _get_vac_grade(self, vac):
        return vac.job_grade or (vac.job_position.grade if vac.job_position else False)

    @api.model
    def _classify_vacancy_scope(self, vac):
        """
        Restrict reporting strictly to:
          - 'internal_promotion'
          - 'external'
        Exclude lateral transfers, transfer requests, other internal categories, and archived vacancies.
        """
        if not vac or not vac.active:
            return None
        ref_up = (vac.reference or "").strip().upper()
        mv = (vac.internal_movement_type or "").strip().lower()
        src = (vac.sourcing_type or "").strip().lower()

        if vac.is_lateral_transfer or mv in ("transfer", "lateral") or "LAT" in ref_up:
            return None

        if src == "external" or mv == "external" or "EXT" in ref_up:
            return "external"

        if mv == "promotion" or src in ("internal", "both") or "INT" in ref_up:
            return "internal_promotion"

        return None

    @api.model
    def _get_base_scoped_vacancies(self, allowed_ou_ids=None):
        """Fetch active scoped vacancies deduplicated by job.vacancy ID."""
        vacs = self.env["job.vacancy"].sudo().search(
            [("active", "=", True)],
            order="opening_date desc, id desc",
        )
        allowed_set = set(allowed_ou_ids) if allowed_ou_ids is not None else None
        scoped = self.env["job.vacancy"].sudo()
        for vac in vacs:
            if not self._classify_vacancy_scope(vac):
                continue
            if allowed_set is not None:
                vac_ou_ids = set(self._get_vac_operating_units(vac).ids)
                if not (vac_ou_ids & allowed_set):
                    continue
            scoped |= vac
        return scoped

    @api.model
    def get_filter_options(self):
        allowed_ou_ids = self._get_allowed_ou_ids()
        vacs = self._get_base_scoped_vacancies(allowed_ou_ids=allowed_ou_ids)

        years = sorted(
            {_fiscal_year(v.opening_date) for v in vacs if v.opening_date}
            | {_fiscal_year(_as_local_date(self.env, v.create_date)) for v in vacs if v.create_date}
            | {_fiscal_year(fields.Date.context_today(self))},
            reverse=True,
        )

        ou_domain = [("active", "=", True)]
        if allowed_ou_ids is not None:
            ou_domain.append(("id", "in", allowed_ou_ids or [-1]))
        ous = self.env["operating.unit"].sudo().search(ou_domain, order="name asc")
        depts = self.env["hr.department"].sudo().search([("active", "=", True)], order="name asc")

        pos_map = {}
        grade_map = {}
        vac_ref_options = []
        for v in vacs:
            if v.job_position and v.job_position.id not in pos_map:
                pos_map[v.job_position.id] = v.job_position.name
            grade = self._get_vac_grade(v)
            if grade and grade.id not in grade_map:
                grade_name = getattr(grade, "grade_name", False) or getattr(grade, "name", False) or getattr(grade, "grade_code", False) or str(grade.id)
                grade_map[grade.id] = grade_name
            ref_txt = (v.reference or "").strip()
            if ref_txt and ref_txt.upper() != "NEW":
                pos_lbl = v.job_position.name if v.job_position else _("Unassigned")
                vac_ref_options.append({
                    "id": v.id,
                    "reference": ref_txt,
                    "scope_type": self._classify_vacancy_scope(v),
                    "label": f"{ref_txt} — {pos_lbl}",
                })

        positions = sorted(
            [{"id": k, "name": val} for k, val in pos_map.items()],
            key=lambda x: (x["name"] or "").lower(),
        )
        grades = sorted(
            [{"id": k, "name": val} for k, val in grade_map.items()],
            key=lambda x: (x["name"] or "").lower(),
        )

        return {
            "years": years,
            "quarters": [
                {"value": "1", "label": _("Q1 (Jul - Sep)")},
                {"value": "2", "label": _("Q2 (Oct - Dec)")},
                {"value": "3", "label": _("Q3 (Jan - Mar)")},
                {"value": "4", "label": _("Q4 (Apr - Jun)")},
            ],
            "vacancy_types": [
                {"value": "internal_promotion", "label": _("Internal Promotion Vacancy")},
                {"value": "external", "label": _("External Vacancy")},
            ],
            "statuses": [
                {"value": "filled", "label": _("Filled")},
                {"value": "in_progress", "label": _("In Progress")},
                {"value": "cancelled_closed", "label": _("Cancelled / Closed")},
            ],
            "departments": [{"id": d.id, "name": d.name} for d in depts],
            "operating_units": [{"id": u.id, "name": u.name} for u in ous],
            "vacancy_references": vac_ref_options,
            "positions": positions,
            "grades": grades,
        }

    @api.model
    def _matches_year_cycle(self, cycle, year_int):
        if not cycle or not year_int:
            return True
        if cycle.date_start:
            if _fiscal_year(cycle.date_start) == year_int:
                return True
            if cycle.date_end and cycle.date_start.year == year_int <= cycle.date_end.year:
                return True
        return str(year_int) in (cycle.name or "") or str(year_int)[-2:] in re.findall(r"\d{2,4}", cycle.name or "")

    @api.model
    def _get_pbms_targets(self, year=None, quarter=None, ou_ids=None, dept_id=None):
        """Retrieve PBMS approved manpower plan + approved exceptional target counts
        for the period (returns total_target, quarterly_target_map {1:..,2:..,3:..,4:..})."""
        q_targets = {1: 0, 2: 0, 3: 0, 4: 0}
        year_int = int(year) if year else None
        q_int = int(quarter) if quarter else None

        target_ous = None
        if ou_ids is not None:
            target_ous = list(ou_ids)
        elif dept_id:
            dept_ous = self.env["operating.unit"].sudo().search([("department", "=", int(dept_id))])
            target_ous = dept_ous.ids or [-1]

        PlanLine = self.env.get("pbms.plan.category.line")
        if PlanLine is not None:
            dom = [("line_type", "=", "manpower"), ("plan_id.state", "=", "approved")]
            if target_ous is not None:
                dom.append(("org_unit_id", "in", target_ous or [-1]))
            lines = PlanLine.sudo().search(dom)
            for l in lines:
                if year_int and not self._matches_year_cycle(l.cycle_id, year_int):
                    continue
                q_vals = {
                    1: int(round(l.quarter1_total or l.q1 or 0)),
                    2: int(round(l.quarter2_total or l.q2 or 0)),
                    3: int(round(l.quarter3_total or l.q3 or 0)),
                    4: int(round(l.quarter4_total or l.q4 or 0)),
                }
                if sum(q_vals.values()) <= 0:
                    q_vals[1] = int(round(l.approved_annual_total or l.quantity or 0))
                for q_k, val in q_vals.items():
                    if not q_int or q_int == q_k:
                        q_targets[q_k] += val

        ExcReq = self.env.get("pbms.exceptional.workforce.request")
        if ExcReq is not None:
            dom = [("state", "=", "approved")]
            if target_ous is not None:
                dom.append(("operating_unit_id", "in", target_ous or [-1]))
            for exc in ExcReq.sudo().search(dom):
                dt = exc.ceo_decision_date.date() if exc.ceo_decision_date else exc.request_date
                if year_int and (not dt or _fiscal_year(dt) != year_int):
                    continue
                q_k = _date_quarter(dt) or 1
                if not q_int or q_int == q_k:
                    q_targets[q_k] += int(round(exc.headcount or 0))

        return sum(q_targets.values()), q_targets

    @api.model
    def _filter_vacancies(
        self, year=None, quarter=None, vacancy_type=None,
        department_id=None, operating_unit_id=None, status=None,
        vacancy_id=None, vacancy_ref=None, job_position_id=None, job_grade_id=None,
    ):
        allowed_ou_ids = self._get_allowed_ou_ids()
        vacancies = self._get_base_scoped_vacancies(allowed_ou_ids=allowed_ou_ids)
        start_dt, end_dt = _quarter_bounds(year, quarter)

        ou_int = int(operating_unit_id) if operating_unit_id else None
        dept_int = int(department_id) if department_id else None
        vac_int = int(vacancy_id) if vacancy_id else None
        pos_int = int(job_position_id) if job_position_id else None
        grade_int = int(job_grade_id) if job_grade_id else None
        ref_needle = (vacancy_ref or "").strip().lower()

        normalized_vtype = vacancy_type
        if vacancy_type in ("internal", "promotion"):
            normalized_vtype = "internal_promotion"

        filtered = self.env["job.vacancy"].sudo()
        for vac in vacancies:
            scope = self._classify_vacancy_scope(vac)
            if not scope:
                continue
            if normalized_vtype in ("internal_promotion", "external") and scope != normalized_vtype:
                continue
            if vac_int and vac.id != vac_int:
                continue
            if ref_needle and ref_needle not in (vac.reference or "").lower():
                continue
            if ou_int and ou_int not in self._get_vac_operating_units(vac).ids:
                continue
            if dept_int and vac.efficiency_department_id.id != dept_int:
                continue
            if pos_int and vac.job_position.id != pos_int:
                continue
            if grade_int:
                v_grade = self._get_vac_grade(vac)
                if not v_grade or v_grade.id != grade_int:
                    continue
            if status and vac.efficiency_status != status:
                continue

            ref_dt = _as_local_date(self.env, vac.create_date) or vac.opening_date
            q_int_f = int(quarter) if quarter else None
            if start_dt and end_dt:
                in_open = bool(ref_dt and start_dt <= ref_dt <= end_dt)
                in_open_orig = bool(vac.opening_date and start_dt <= vac.opening_date <= end_dt)
                in_fill = bool(vac.vacancy_filled_date and start_dt <= vac.vacancy_filled_date <= end_dt)
                if not (in_open or in_open_orig or in_fill):
                    continue
            elif q_int_f:
                in_open_q = bool(ref_dt and _date_quarter(ref_dt) == q_int_f)
                in_orig_q = bool(vac.opening_date and _date_quarter(vac.opening_date) == q_int_f)
                in_fill_q = bool(vac.vacancy_filled_date and _date_quarter(vac.vacancy_filled_date) == q_int_f)
                if not (in_open_q or in_orig_q or in_fill_q):
                    continue
            filtered |= vac
        return filtered

    @api.model
    def _update_min_date(self, target_map, vid, dt):
        if vid and dt and (vid not in target_map or dt < target_map[vid]):
            target_map[vid] = dt

    @api.model
    def _preload_vacancy_milestones(self, vacancies):
        """
        Batch-load transaction-based milestone dates for all filtered vacancies so no N+1 queries occur.
        Returns dict keyed by vacancy ID.
        """
        if not vacancies:
            return {}

        vac_ids = vacancies.ids
        ref_to_vid = {}
        vac_refs = []
        for v in vacancies:
            if v.reference and v.reference != "New":
                ref_to_vid[v.reference] = v.id
                vac_refs.append(v.reference)

        today = fields.Date.context_today(self)
        exam_attempt_dt = {}
        exam_session_dt = {}
        cbis_eval_dt = {}
        cbis_session_dt = {}
        int_session_dt = {}
        app_assess_dt = {}
        sel_int_exam_dt = {}
        sel_int_interview_dt = {}
        sel_ext_exam_dt = {}
        sel_ext_interview_dt = {}
        minute_info = {}
        promo_letter_dt = {}
        offer_send_dt = {}
        emp_letter_dt = {}

        # 1. Written Exam: actual candidate attempts & active/completed sessions
        Attempt = self.env.get("exam.candidate.attempt")
        if Attempt is not None:
            dom = [("state", "!=", "assigned"), ("start_datetime", "!=", False)]
            if vac_refs:
                dom.extend(["|", ("vacancy_id", "in", vac_ids), ("vacancy_reference", "in", vac_refs)])
            else:
                dom.append(("vacancy_id", "in", vac_ids))
            for att in Attempt.sudo().search(dom):
                vid = _to_record_id(att.vacancy_id) or ref_to_vid.get(att.vacancy_reference)
                self._update_min_date(exam_attempt_dt, vid, _as_local_date(self.env, att.start_datetime))

        ExamSess = self.env.get("exam.session")
        if ExamSess is not None:
            dom = [("state", "in", ["active", "completed"]), ("start_datetime", "!=", False)]
            if vac_refs:
                dom.extend(["|", ("vacancy_id", "in", vac_ids), ("vacancy_reference", "in", vac_refs)])
            else:
                dom.append(("vacancy_id", "in", vac_ids))
            for ses in ExamSess.sudo().search(dom):
                vid = _to_record_id(ses.vacancy_id) or ref_to_vid.get(ses.vacancy_reference)
                self._update_min_date(exam_session_dt, vid, _as_local_date(self.env, ses.start_datetime))

        # 2. Interview Assessment: CBIS evaluations, CBIS sessions, legacy Interview Session, Applicant Assessment
        CbisEval = self.env.get("cbis.interviewer.evaluation")
        if CbisEval is not None:
            for ev in CbisEval.sudo().search([
                "|", ("vacancy_id", "in", vac_ids), ("session_id.vacancy_id", "in", vac_ids),
                ("submission_datetime", "!=", False),
                ("session_id.state", "!=", "cancelled"),
            ]):
                vid = _to_record_id(ev.vacancy_id) or (_to_record_id(ev.session_id.vacancy_id) if ev.session_id else False)
                self._update_min_date(cbis_eval_dt, vid, _as_local_date(self.env, ev.submission_datetime))

        CbisSess = self.env.get("cbis.interview.session")
        if CbisSess is not None:
            dom = [("state", "!=", "cancelled")]
            if vac_refs:
                dom.extend(["|", ("vacancy_id", "in", vac_ids), ("vacancy_reference", "in", vac_refs)])
            else:
                dom.append(("vacancy_id", "in", vac_ids))
            for cs in CbisSess.sudo().search(dom):
                if (cs.completed_count or 0) <= 0 and cs.state != "confirmed":
                    continue
                vid = _to_record_id(cs.vacancy_id) or ref_to_vid.get(cs.vacancy_reference)
                self._update_min_date(cbis_session_dt, vid, _as_date(cs.interview_date))

        IntSess = self.env.get("interview.session")
        if IntSess is not None:
            for ises in IntSess.sudo().search([("vacancy_id", "in", vac_ids), ("state", "in", ["in_progress", "completed"])]):
                vid = _to_record_id(ises.vacancy_id)
                self._update_min_date(int_session_dt, vid, _as_date(ises.assessment_date))

        AppAssess = self.env.get("applicant.assessment")
        if AppAssess is not None and vac_refs:
            for aa in AppAssess.sudo().search([("vacancy_reference", "in", vac_refs), ("active", "=", True)]):
                vid = ref_to_vid.get(aa.vacancy_reference)
                self._update_min_date(app_assess_dt, vid, _as_date(aa.assessment_date))

        # 3. Selection Summaries & Historical Offline Exam/Interview + Internal Promotion Letters
        SelInt = self.env.get("new.internal.recruitment.selected")
        sel_int_to_vid = {}
        int_exam_evidenced = set()
        int_interview_evidenced = set()
        if SelInt is not None:
            dom = ["|", ("vacancy_id", "in", vac_ids), ("vacancy_reference", "in", vac_refs)] if vac_refs else [("vacancy_id", "in", vac_ids)]
            for si in SelInt.sudo().search(dom):
                vid = _to_record_id(si.vacancy_id) or ref_to_vid.get(si.vacancy_reference)
                if not vid:
                    continue
                sel_int_to_vid[si.id] = vid
                if getattr(si, "exam_scores_fetched", False):
                    int_exam_evidenced.add(vid)
                if getattr(si, "interview_scores_fetched", False):
                    int_interview_evidenced.add(vid)
                if si.written_exam_date:
                    self._update_min_date(sel_int_exam_dt, vid, _as_local_date(self.env, si.written_exam_date))
                if si.interview_date:
                    self._update_min_date(sel_int_interview_dt, vid, _as_local_date(self.env, si.interview_date))

        IntCand = self.env.get("new.internal.recruitment.selected.candidates")
        if IntCand is not None:
            sel_int_ids = list(sel_int_to_vid.keys())
            if sel_int_ids:
                cand_dom = ["|", ("vacancy_id", "in", vac_ids), ("new_int_sel_cand", "in", sel_int_ids)]
            else:
                cand_dom = [("vacancy_id", "in", vac_ids)]
            cands = IntCand.sudo().search([("active", "=", True)] + cand_dom)
            cand_to_vid = {}
            for c in cands:
                vid = _to_record_id(c.vacancy_id) or (sel_int_to_vid.get(c.new_int_sel_cand.id) if c.new_int_sel_cand else False)
                if not vid:
                    continue
                cand_to_vid[c.id] = vid
                if (getattr(c, "written_exam_score", 0.0) or 0.0) > 0:
                    int_exam_evidenced.add(vid)
                if (getattr(c, "interview_score", 0.0) or 0.0) > 0:
                    int_interview_evidenced.add(vid)
                if getattr(c, "promotion_letter_issue_date", False):
                    self._update_min_date(promo_letter_dt, vid, _as_date(c.promotion_letter_issue_date))

            cand_ids = list(cand_to_vid.keys())
            if cand_ids:
                for att in self.env["ir.attachment"].sudo().search([
                    ("res_model", "=", "new.internal.recruitment.selected.candidates"),
                    ("res_id", "in", cand_ids),
                    ("name", "ilike", "Internal_Promotion_Letter%"),
                ]):
                    vid = cand_to_vid.get(att.res_id)
                    self._update_min_date(promo_letter_dt, vid, _as_local_date(self.env, att.create_date))

            msg_cands = []
            if cand_ids:
                msg_cands.extend(
                    self.env["mail.message"].sudo().search([
                        ("model", "=", "new.internal.recruitment.selected.candidates"),
                        ("res_id", "in", cand_ids),
                    ])
                )
            if sel_int_ids:
                msg_cands.extend(
                    self.env["mail.message"].sudo().search([
                        ("model", "=", "new.internal.recruitment.selected"),
                        ("res_id", "in", sel_int_ids),
                    ])
                )
            for msg in msg_cands:
                subj = (msg.subject or "").lower()
                body = (msg.body or "").lower()
                is_promo_letter_msg = (
                    "official promotion letter" in body
                    or "official promotion letter" in subj
                    or "[cc notification] promotion" in subj
                )
                if not is_promo_letter_msg:
                    continue
                if msg.model == "new.internal.recruitment.selected.candidates":
                    vid = cand_to_vid.get(msg.res_id)
                else:
                    vid = sel_int_to_vid.get(msg.res_id)
                self._update_min_date(promo_letter_dt, vid, _as_local_date(self.env, msg.date))

        SelExt = self.env.get("external.recruitment.selected")
        ext_exam_evidenced = set()
        ext_interview_evidenced = set()
        if SelExt is not None:
            dom = ["|", ("vacancy_id", "in", vac_ids), ("vacancy_reference", "in", vac_refs)] if vac_refs else [("vacancy_id", "in", vac_ids)]
            for se in SelExt.sudo().search(dom):
                vid = _to_record_id(se.vacancy_id) or ref_to_vid.get(se.vacancy_reference)
                if not vid:
                    continue
                if se.written_exam_date:
                    self._update_min_date(sel_ext_exam_dt, vid, _as_local_date(self.env, se.written_exam_date))
                if se.interview_date:
                    self._update_min_date(sel_ext_interview_dt, vid, _as_local_date(self.env, se.interview_date))

        ExtCand = self.env.get("external.recruitment.selected.candidates")
        if ExtCand is not None:
            for ec in ExtCand.sudo().search([("vacancy_id", "in", vac_ids)]):
                vid = _to_record_id(ec.vacancy_id)
                if (getattr(ec, "written_exam_score", 0.0) or 0.0) > 0:
                    ext_exam_evidenced.add(vid)
                if (getattr(ec, "interview_score", 0.0) or 0.0) > 0:
                    ext_interview_evidenced.add(vid)

        # 4. Generate Minute Date (both Internal Promotion and External Vacancy)
        Minute = self.env.get("recruitment.selection.minute")
        if Minute is not None:
            for m in Minute.sudo().search([
                ("vacancy_id", "in", vac_ids),
                ("active", "=", True),
                ("state", "!=", "rejected"),
            ]):
                vid = _to_record_id(m.vacancy_id)
                m_dt = _as_local_date(self.env, m.create_date) or _as_date(m.meeting_date)
                if not vid or not m_dt:
                    continue
                prev = minute_info.get(vid)
                if not prev or m_dt < prev["date"]:
                    minute_info[vid] = {
                        "date": m_dt,
                        "state": m.state,
                        "is_fully_signed": bool(m.is_fully_signed),
                        "name": m.name,
                    }

        # 5. Offer Send Date (External)
        Offer = self.env.get("recruitment.offer.letter")
        if Offer is not None:
            dom = [("state", "in", ["sent", "accepted", "declined", "expired"])]
            if vac_refs:
                dom.extend(["|", ("vacancy_id", "in", vac_ids), ("vacancy_reference", "in", vac_refs)])
            else:
                dom.append(("vacancy_id", "in", vac_ids))
            for rol in Offer.sudo().search(dom):
                vid = _to_record_id(rol.vacancy_id) or ref_to_vid.get(rol.vacancy_reference)
                o_dt = _as_date(getattr(rol, "offer_sent_date", False) or rol.offer_date)
                self._update_min_date(offer_send_dt, vid, o_dt)

        # 6. Employment Letter Date (External)
        EmpLetter = self.env.get("recruitment.employment.letter")
        if EmpLetter is not None:
            for rel in EmpLetter.sudo().search([
                ("vacancy_id", "in", vac_ids),
                ("state", "in", ["sent", "approved", "issued"]),
            ]):
                vid = _to_record_id(rel.vacancy_id)
                l_dt = _as_date(rel.letter_date) or _as_local_date(self.env, rel.create_date)
                self._update_min_date(emp_letter_dt, vid, l_dt)

        # Assemble per-vacancy milestone dictionary
        result = {}
        for vac in vacancies:
            vid = vac.id
            scope = self._classify_vacancy_scope(vac)
            v_create_dt = _as_local_date(self.env, vac.create_date) or vac.opening_date
            v_end_dt = vac.last_date_to_apply or False

            minute_rec = minute_info.get(vid)
            gen_minute_dt = minute_rec["date"] if minute_rec else False
            letter_issue_dt = promo_letter_dt.get(vid, False) if scope == "internal_promotion" else False
            offer_dt = offer_send_dt.get(vid, False) if scope == "external" else False
            emp_lt_dt = emp_letter_dt.get(vid, False) if scope == "external" else False

            # Interview fallback is allowed when transaction, score evidence, or downstream minute/letter/closed exists
            raw_int_fallback = sel_int_interview_dt.get(vid) or sel_ext_interview_dt.get(vid) or _as_local_date(self.env, vac.interview_date) or vac.date_of_interview
            int_evidenced = bool(
                vid in int_interview_evidenced
                or vid in ext_interview_evidenced
                or getattr(vac, "interview_scores_fetched", False)
                or gen_minute_dt
                or letter_issue_dt
                or offer_dt
                or emp_lt_dt
                or (vac.vacancy_status == "closed" and raw_int_fallback and raw_int_fallback <= today)
            )
            interview_dt = (
                cbis_eval_dt.get(vid)
                or cbis_session_dt.get(vid)
                or int_session_dt.get(vid)
                or app_assess_dt.get(vid)
                or (raw_int_fallback if int_evidenced else False)
            )

            # Written Exam fallback is allowed when online attempt/session or score evidence/downstream exists
            exam_required = bool(getattr(vac, "has_written_exam", True))
            raw_exam_fallback = sel_int_exam_dt.get(vid) or sel_ext_exam_dt.get(vid) or _as_local_date(self.env, vac.written_exam_date)
            exam_evidenced = bool(
                vid in int_exam_evidenced
                or vid in ext_exam_evidenced
                or getattr(vac, "exam_scores_fetched", False)
                or interview_dt
                or gen_minute_dt
                or letter_issue_dt
                or offer_dt
                or emp_lt_dt
                or (vac.vacancy_status == "closed" and raw_exam_fallback and raw_exam_fallback <= today)
            )
            if not exam_required:
                written_dt = False
            else:
                written_dt = (
                    exam_attempt_dt.get(vid)
                    or exam_session_dt.get(vid)
                    or (raw_exam_fallback if exam_evidenced else False)
                )

            result[vid] = {
                "scope": scope,
                "written_exam_required": exam_required,
                "vacancy_date": v_create_dt,
                "vacancy_end_date": v_end_dt,
                "assessment_date": written_dt,
                "interview_assessment_date": interview_dt,
                "generate_minute_date": gen_minute_dt,
                "minute_state": minute_rec["state"] if minute_rec else "",
                "minute_signed": minute_rec["is_fully_signed"] if minute_rec else False,
                "letter_issue_date": letter_issue_dt,
                "offer_send_date": offer_dt,
                "employment_letter_date": emp_lt_dt,
            }
        return result

    @api.model
    def _build_vacancy_lifecycle(self, vac, m, today):
        """Build lifecycle step tracking, durations, missing milestones, and delay flags."""
        scope = m["scope"]
        st = vac.efficiency_status
        exam_req = m["written_exam_required"]

        if scope == "internal_promotion":
            ordered_defs = [
                ("vacancy_date", _("Vacancy Creation"), m["vacancy_date"], True),
                ("vacancy_end_date", _("Vacancy Closing"), m["vacancy_end_date"], True),
                ("assessment_date", _("Written Exam"), m["assessment_date"], exam_req),
                ("interview_assessment_date", _("Interview Assessment"), m["interview_assessment_date"], True),
                ("generate_minute_date", _("Generate Minute"), m["generate_minute_date"], True),
                ("letter_issue_date", _("Promotion Letter Issued"), m["letter_issue_date"], True),
            ]
            is_complete = bool(st != "cancelled_closed" and m["letter_issue_date"])
        else:
            ordered_defs = [
                ("vacancy_date", _("Vacancy Creation"), m["vacancy_date"], True),
                ("vacancy_end_date", _("Vacancy Closing"), m["vacancy_end_date"], True),
                ("assessment_date", _("Written Exam"), m["assessment_date"], exam_req),
                ("interview_assessment_date", _("Interview Assessment"), m["interview_assessment_date"], True),
                ("generate_minute_date", _("Generate Minute"), m["generate_minute_date"], True),
                ("offer_send_date", _("Offer Issued"), m["offer_send_date"], True),
                ("employment_letter_date", _("Employment Letter Issued"), m["employment_letter_date"], True),
            ]
            is_complete = bool(st != "cancelled_closed" and m["employment_letter_date"])

        # Durations (None whenever either milestone is missing)
        dur_creation_closing = _days_between(m["vacancy_date"], m["vacancy_end_date"])
        dur_closing_exam = _days_between(m["vacancy_end_date"], m["assessment_date"]) if exam_req else None
        dur_exam_interview = _days_between(m["assessment_date"], m["interview_assessment_date"]) if exam_req else None
        dur_interview_minute = _days_between(m["interview_assessment_date"], m["generate_minute_date"])

        if scope == "internal_promotion":
            dur_total_lifecycle = _days_between(m["vacancy_date"], m["letter_issue_date"])
            dur_interview_promo = _days_between(m["interview_assessment_date"], m["letter_issue_date"])
            dur_minute_promo = _days_between(m["generate_minute_date"], m["letter_issue_date"])
            dur_interview_offer = None
            dur_minute_offer = None
            dur_offer_emp = None
        else:
            dur_total_lifecycle = _days_between(m["vacancy_date"], m["employment_letter_date"])
            dur_interview_promo = None
            dur_minute_promo = None
            dur_interview_offer = _days_between(m["interview_assessment_date"], m["offer_send_date"])
            dur_minute_offer = _days_between(m["generate_minute_date"], m["offer_send_date"])
            dur_offer_emp = _days_between(m["offer_send_date"], m["employment_letter_date"])

        # Determine furthest completed index to spot missing prior milestones vs pending later stages
        last_completed_idx = -1
        for idx, (_key, _lbl, dt, req) in enumerate(ordered_defs):
            if req and dt:
                last_completed_idx = idx

        missing_milestones = []
        pending_stages = []
        lifecycle_steps = []
        for idx, (key, lbl, dt, req) in enumerate(ordered_defs):
            if not req:
                step_status = "not_required"
            elif dt:
                step_status = "completed"
            elif st == "cancelled_closed":
                step_status = "cancelled"
                if idx <= last_completed_idx or vac.vacancy_status == "closed":
                    missing_milestones.append(lbl)
            elif idx < last_completed_idx:
                step_status = "missing"
                missing_milestones.append(lbl)
            else:
                step_status = "pending"
                pending_stages.append(lbl)

            lifecycle_steps.append({
                "key": key,
                "label": lbl,
                "date": str(dt) if dt else "",
                "required": req,
                "status": step_status,
            })

        if is_complete:
            current_stage = ordered_defs[-1][1]
        elif st == "cancelled_closed":
            current_stage = _("Cancelled / Closed Unfilled")
        elif pending_stages:
            current_stage = _("Awaiting %s") % pending_stages[0]
        elif last_completed_idx >= 0:
            current_stage = ordered_defs[last_completed_idx][1]
        else:
            current_stage = _("Vacancy Creation")

        # Delay detection: overdue pending stage or excessive stage duration (> 7 days post-closing/assessment/offer)
        delay_reasons = []
        STAGE_SLA_DAYS = 7
        if st != "cancelled_closed" and not is_complete:
            if m["vacancy_end_date"] and today > m["vacancy_end_date"]:
                last_dt = ordered_defs[last_completed_idx][2] if last_completed_idx >= 0 else m["vacancy_end_date"]
                anchor_dt = max(m["vacancy_end_date"], last_dt) if last_dt else m["vacancy_end_date"]
                idle_days = (today - anchor_dt).days
                if idle_days > STAGE_SLA_DAYS:
                    next_lbl = pending_stages[0] if pending_stages else _("Completion")
                    delay_reasons.append(_("Overdue %(days)sd awaiting %(stage)s") % {"days": idle_days, "stage": next_lbl})

        for lbl, dur_val in (
            (_("Closing → Written Exam"), dur_closing_exam),
            (_("Written Exam → Interview"), dur_exam_interview),
            (_("Interview → Minute"), dur_interview_minute),
            (_("Interview → Promotion Letter"), dur_interview_promo),
            (_("Interview → Offer"), dur_interview_offer),
            (_("Offer → Employment Letter"), dur_offer_emp),
        ):
            if dur_val is not None and dur_val > STAGE_SLA_DAYS:
                delay_reasons.append(_("%(stage)s took %(days)sd") % {"stage": lbl, "days": dur_val})

        return {
            "is_process_complete": is_complete,
            "current_stage": current_stage,
            "lifecycle_steps": lifecycle_steps,
            "missing_milestones": missing_milestones,
            "pending_stages": pending_stages,
            "has_missing_milestones": bool(missing_milestones),
            "is_delayed": bool(delay_reasons),
            "delay_reason": "; ".join(delay_reasons),
            "durations": {
                "total_lifecycle": dur_total_lifecycle,
                "creation_to_closing": dur_creation_closing,
                "closing_to_exam": dur_closing_exam,
                "exam_to_interview": dur_exam_interview,
                "interview_to_minute": dur_interview_minute,
                "minute_to_promo_letter": dur_minute_promo,
                "interview_to_promo_letter": dur_interview_promo,
                "minute_to_offer": dur_minute_offer,
                "interview_to_offer": dur_interview_offer,
                "offer_to_emp_letter": dur_offer_emp,
            },
        }

    @api.model
    def get_efficiency_metrics(
        self, year=None, quarter=None, vacancy_type=None,
        department_id=None, operating_unit_id=None, status=None,
        vacancy_id=None, vacancy_ref=None, job_position_id=None, job_grade_id=None,
    ):
        year_int = int(year) if year else None
        q_int = int(quarter) if quarter else None
        start_dt, end_dt = _quarter_bounds(year_int, q_int)
        vacancies = self._filter_vacancies(
            year=year_int, quarter=q_int, vacancy_type=vacancy_type,
            department_id=department_id, operating_unit_id=operating_unit_id,
            status=status, vacancy_id=vacancy_id, vacancy_ref=vacancy_ref,
            job_position_id=job_position_id, job_grade_id=job_grade_id,
        )

        # Scope OUs for PBMS target matching
        allowed_ou_ids = self._get_allowed_ou_ids()
        ou_scope = [int(operating_unit_id)] if operating_unit_id else allowed_ou_ids
        pbms_total_target, pbms_q_targets = self._get_pbms_targets(
            year=year_int, quarter=q_int, ou_ids=ou_scope, dept_id=department_id,
        )

        today = fields.Date.context_today(self)
        milestones_by_vid = self._preload_vacancy_milestones(vacancies)

        total_opened = 0
        total_filled = 0
        total_in_progress = 0
        total_cancelled_closed = 0
        opened_target_sum = 0
        filled_durations = []

        promo_count = 0
        external_count = 0
        promo_opened = 0
        promo_filled = 0
        external_opened = 0
        external_filled = 0
        complete_lifecycle_count = 0
        missing_milestone_vac_count = 0
        delayed_vac_count = 0

        # Stage duration accumulators (include only valid non-negative milestone intervals)
        stage_defs = [
            ("total_lifecycle", _("Total Lifecycle (Creation → Letter Issue / Emp. Letter)"), "both"),
            ("creation_to_closing", _("Vacancy Creation → Closing"), "both"),
            ("closing_to_exam", _("Closing → Written Exam"), "both"),
            ("exam_to_interview", _("Written Exam → Interview"), "both"),
            ("interview_to_minute", _("Interview → Generate Minute"), "both"),
            ("minute_to_promo_letter", _("Generate Minute → Promotion Letter"), "internal_promotion"),
            ("interview_to_promo_letter", _("Interview → Promotion Letter (Internal)"), "internal_promotion"),
            ("minute_to_offer", _("Generate Minute → Offer Send"), "external"),
            ("interview_to_offer", _("Interview → Offer Send (External)"), "external"),
            ("offer_to_emp_letter", _("Offer Send → Employment Letter (External)"), "external"),
        ]
        stage_durs = {k: [] for k, _lbl, _sc in stage_defs}
        stage_anomalies = {k: 0 for k, _lbl, _sc in stage_defs}

        def _new_bucket(extra=None):
            b = {
                "opened": 0,
                "filled": 0,
                "in_progress": 0,
                "cancelled_closed": 0,
                "targeted": 0,
                "durations": [],
                "vac_refs": [],
                "positions": [],
                "departments": [],
                "operating_units": [],
                "m_vacancy_date": [],
                "m_vacancy_end_date": [],
                "m_assessment_date": [],
                "m_interview_assessment_date": [],
                "m_generate_minute_date": [],
                "m_letter_issue_date": [],
                "m_offer_send_date": [],
                "m_employment_letter_date": [],
            }
            if extra:
                b.update(extra)
            return b

        def _record_bucket_meta(bucket, vac_ref, job_title, d_name, ou_objs, m_dict):
            if vac_ref and vac_ref not in bucket["vac_refs"]:
                bucket["vac_refs"].append(vac_ref)
            if job_title and job_title not in bucket["positions"]:
                bucket["positions"].append(job_title)
            if d_name and d_name not in bucket["departments"]:
                bucket["departments"].append(d_name)
            for u_nm in [u.name for u in ou_objs if u.name]:
                if u_nm not in bucket["operating_units"]:
                    bucket["operating_units"].append(u_nm)
            for mkey in (
                "vacancy_date", "vacancy_end_date", "assessment_date",
                "interview_assessment_date", "generate_minute_date",
                "letter_issue_date", "offer_send_date", "employment_letter_date",
            ):
                if m_dict.get(mkey):
                    bucket[f"m_{mkey}"].append(m_dict[mkey])

        def _fmt_names(items, max_show=2):
            uniq = list(dict.fromkeys([x for x in items if x]))
            if not uniq:
                return "-", ""
            full = ", ".join(uniq)
            short = full if len(uniq) <= max_show else f"{', '.join(uniq[:max_show])} (+{len(uniq) - max_show})"
            return short, full

        def _fmt_dates(dt_list):
            if not dt_list:
                return "-"
            mn, mx, cnt = min(dt_list), max(dt_list), len(dt_list)
            if mn == mx:
                return f"{mn}" if cnt == 1 else f"{mn} ({cnt})"
            return f"{mn} .. {mx} ({cnt})"

        def _bucket_milestone_fields(bucket):
            v_short, v_full = _fmt_names(bucket["vac_refs"])
            p_short, p_full = _fmt_names(bucket["positions"])
            d_short, d_full = _fmt_names(bucket["departments"])
            u_short, u_full = _fmt_names(bucket["operating_units"])
            return {
                "vacancies_summary": v_short,
                "vacancies_full": v_full,
                "positions_summary": p_short,
                "positions_full": p_full,
                "departments_summary": d_short,
                "departments_full": d_full,
                "operating_units_summary": u_short,
                "operating_units_full": u_full,
                "vacancy_date": _fmt_dates(bucket["m_vacancy_date"]),
                "vacancy_end_date": _fmt_dates(bucket["m_vacancy_end_date"]),
                "assessment_date": _fmt_dates(bucket["m_assessment_date"]),
                "interview_assessment_date": _fmt_dates(bucket["m_interview_assessment_date"]),
                "generate_minute_date": _fmt_dates(bucket["m_generate_minute_date"]),
                "letter_issue_date": _fmt_dates(bucket["m_letter_issue_date"]),
                "offer_send_date": _fmt_dates(bucket["m_offer_send_date"]),
                "employment_letter_date": _fmt_dates(bucket["m_employment_letter_date"]),
            }

        q_stats = {
            q: _new_bucket({"quarter": q, "label": f"Q{q}"})
            for q in (1, 2, 3, 4)
        }
        month_stats = {}
        ou_stats = {}
        dept_stats = {}
        vacancy_rows = []

        st_labels = dict(self.env["job.vacancy"]._fields["efficiency_status"].selection)
        scope_labels = {
            "internal_promotion": _("Internal Promotion"),
            "external": _("External Vacancy"),
        }

        for vac in vac_ids_iter(vacancies):
            m = milestones_by_vid[vac.id]
            lc = self._build_vacancy_lifecycle(vac, m, today)
            scope = m["scope"]
            open_dt = m["vacancy_date"] or vac.opening_date
            terminal_letter_dt = m["letter_issue_date"] if scope == "internal_promotion" else m["employment_letter_date"]
            fill_dt = terminal_letter_dt or vac.vacancy_filled_date
            raw_total_dur = lc["durations"]["total_lifecycle"]
            total_dur_days = max(0, raw_total_dur) if (raw_total_dur is not None and vac.efficiency_status != "cancelled_closed") else None
            st = vac.efficiency_status
            cnt = vac.no_of_vacancies or 1

            if start_dt and end_dt:
                open_in_period = bool(
                    (open_dt and start_dt <= open_dt <= end_dt)
                    or (vac.opening_date and start_dt <= vac.opening_date <= end_dt)
                )
                fill_in_period = (st == "filled") and bool(fill_dt and start_dt <= fill_dt <= end_dt)
            elif q_int:
                open_in_period = bool(
                    (open_dt and _date_quarter(open_dt) == q_int)
                    or (vac.opening_date and _date_quarter(vac.opening_date) == q_int)
                )
                fill_in_period = (st == "filled") and bool(fill_dt and _date_quarter(fill_dt) == q_int)
            else:
                open_in_period = True
                fill_in_period = (st == "filled")

            if scope == "internal_promotion":
                promo_count += 1
            else:
                external_count += 1
            if lc["is_process_complete"]:
                complete_lifecycle_count += 1
            if lc["has_missing_milestones"]:
                missing_milestone_vac_count += 1
            if lc["is_delayed"]:
                delayed_vac_count += 1

            for skey, sval in lc["durations"].items():
                if sval is not None:
                    if sval >= 0:
                        stage_durs[skey].append(sval)
                    else:
                        stage_anomalies[skey] += 1

            if open_in_period:
                total_opened += 1
                opened_target_sum += cnt
                if scope == "internal_promotion":
                    promo_opened += 1
                else:
                    external_opened += 1
                if st == "in_progress":
                    total_in_progress += 1
                elif st == "cancelled_closed":
                    total_cancelled_closed += 1
            if fill_in_period:
                total_filled += 1
                if scope == "internal_promotion":
                    promo_filled += 1
                else:
                    external_filled += 1
                if total_dur_days is not None:
                    filled_durations.append(total_dur_days)

            # Quarterly stats (using period open date, fallback opening_date)
            q_open_dt = open_dt or vac.opening_date
            if open_in_period and q_open_dt:
                oq = _date_quarter(q_open_dt)
                q_stats[oq]["opened"] += 1
                q_stats[oq]["targeted"] += cnt
                if st == "in_progress":
                    q_stats[oq]["in_progress"] += 1
                elif st == "cancelled_closed":
                    q_stats[oq]["cancelled_closed"] += 1
            if fill_in_period and fill_dt:
                fq = _date_quarter(fill_dt)
                q_stats[fq]["filled"] += 1
                if total_dur_days is not None:
                    q_stats[fq]["durations"].append(total_dur_days)
                m_key = fill_dt.strftime("%Y-%m")
                if m_key not in month_stats:
                    month_stats[m_key] = {"durations": [], "filled": 0}
                month_stats[m_key]["filled"] += 1
                if total_dur_days is not None:
                    month_stats[m_key]["durations"].append(total_dur_days)

            # Multi-unit display string; attribute to primary OU in ou_rows so unit sums never double count vacancies
            all_ous = self._get_vac_operating_units(vac)
            ou_display = ", ".join(dict.fromkeys([u.name for u in all_ous if u.name])) or _("Unassigned Unit")
            primary_ou = vac.operating_unit_id or (all_ous[:1] if all_ous else False)
            if operating_unit_id and int(operating_unit_id) in all_ous.ids:
                primary_ou = all_ous.filtered(lambda u: u.id == int(operating_unit_id))[:1]
            primary_ou_name = primary_ou.name if primary_ou else _("Unassigned Unit")
            dept_name = vac.efficiency_department_id.name if vac.efficiency_department_id else _("Unassigned Directorate")
            vac_ref_str = vac.reference or vac.display_name or _("New")
            pos_str = vac.job_position.name if vac.job_position else _("Unassigned")

            # Record metadata & milestones for the open quarter bucket
            if open_in_period and q_open_dt:
                oq = _date_quarter(q_open_dt)
                _record_bucket_meta(q_stats[oq], vac_ref_str, pos_str, dept_name, all_ous, m)
            elif fill_in_period and fill_dt:
                fq = _date_quarter(fill_dt)
                _record_bucket_meta(q_stats[fq], vac_ref_str, pos_str, dept_name, all_ous, m)

            for bucket_map, b_name in ((ou_stats, primary_ou_name), (dept_stats, dept_name)):
                if b_name not in bucket_map:
                    bucket_map[b_name] = _new_bucket({"name": b_name})
                _record_bucket_meta(bucket_map[b_name], vac_ref_str, pos_str, dept_name, all_ous, m)
                if open_in_period:
                    bucket_map[b_name]["opened"] += 1
                    bucket_map[b_name]["targeted"] += cnt
                    if st == "in_progress":
                        bucket_map[b_name]["in_progress"] += 1
                    elif st == "cancelled_closed":
                        bucket_map[b_name]["cancelled_closed"] += 1
                if fill_in_period:
                    bucket_map[b_name]["filled"] += 1
                    if total_dur_days is not None:
                        bucket_map[b_name]["durations"].append(total_dur_days)

            grade = self._get_vac_grade(vac)
            grade_name = (
                getattr(grade, "grade_name", False)
                or getattr(grade, "name", False)
                or getattr(grade, "grade_code", False)
                or ""
            ) if grade else ""

            vacancy_rows.append({
                "id": vac.id,
                "reference": vac.reference or vac.display_name or _("New"),
                "job_title": vac.job_position.name if vac.job_position else _("Unassigned"),
                "job_grade": grade_name or "-",
                "operating_unit": ou_display,
                "hiring_unit_count": len(all_ous),
                "department": dept_name,
                "scope_type": scope,
                "vacancy_type": scope_labels.get(scope, scope),
                "opening_date": str(vac.opening_date or open_dt or ""),
                "vacancy_date": str(m["vacancy_date"] or ""),
                "vacancy_end_date": str(m["vacancy_end_date"] or ""),
                "assessment_date": str(m["assessment_date"] or "") if m["written_exam_required"] else "N/A",
                "written_exam_required": m["written_exam_required"],
                "interview_assessment_date": str(m["interview_assessment_date"] or ""),
                "generate_minute_date": str(m["generate_minute_date"] or ""),
                "minute_state": m["minute_state"],
                "letter_issue_date": str(m["letter_issue_date"] or ""),
                "offer_send_date": str(m["offer_send_date"] or ""),
                "employment_letter_date": str(m["employment_letter_date"] or ""),
                "filled_date": str(fill_dt or ""),
                "time_to_fill_days": total_dur_days,
                "total_duration_days": total_dur_days,
                "durations": lc["durations"],
                "lifecycle_steps": lc["lifecycle_steps"],
                "current_stage": lc["current_stage"],
                "missing_milestones": lc["missing_milestones"],
                "pending_stages": lc["pending_stages"],
                "has_missing_milestones": lc["has_missing_milestones"],
                "is_process_complete": lc["is_process_complete"],
                "is_delayed": lc["is_delayed"],
                "delay_reason": lc["delay_reason"],
                "no_of_vacancies": cnt,
                "status": st,
                "status_label": st_labels.get(st, st),
            })

        total_targeted = pbms_total_target if pbms_total_target > 0 else opened_target_sum
        target_efficiency_rate = round((total_filled / total_targeted * 100.0), 1) if total_targeted > 0 else 0.0
        vacancy_fill_rate = round((total_filled / total_opened * 100.0), 1) if total_opened > 0 else 0.0
        promo_efficiency_rate = round((promo_filled / promo_opened * 100.0), 1) if promo_opened > 0 else 0.0
        external_efficiency_rate = round((external_filled / external_opened * 100.0), 1) if external_opened > 0 else 0.0
        if vacancy_type in ("internal_promotion", "internal", "promotion"):
            efficiency_rate = promo_efficiency_rate
        elif vacancy_type == "external":
            efficiency_rate = external_efficiency_rate
        else:
            efficiency_rate = target_efficiency_rate
        avg_ttf = round(sum(filled_durations) / len(filled_durations), 1) if filled_durations else 0.0
        min_ttf = min(filled_durations) if filled_durations else 0
        max_ttf = max(filled_durations) if filled_durations else 0

        milestone_stages = []
        for skey, s_label, s_scope in stage_defs:
            vals = stage_durs[skey]
            milestone_stages.append({
                "key": skey,
                "label": s_label,
                "scope": s_scope,
                "sample_count": len(vals),
                "avg_days": round(sum(vals) / len(vals), 1) if vals else None,
                "min_days": min(vals) if vals else None,
                "max_days": max(vals) if vals else None,
                "anomaly_count": stage_anomalies[skey],
            })

        q_period_names = {1: "Jul-Sep", 2: "Oct-Dec", 3: "Jan-Mar", 4: "Apr-Jun"}
        quarterly_rows = []
        for q in (1, 2, 3, 4):
            if q_int and q_int != q:
                continue
            qs = q_stats[q]
            q_tgt = pbms_q_targets[q] if pbms_total_target > 0 else qs["targeted"]
            q_durs = qs["durations"]
            q_fy = f" FY{str(year_int)[-2:]}/{str(year_int + 1)[-2:]}" if year_int else ""
            q_row = {
                "quarter": q,
                "label": f"Q{q} ({q_period_names[q]}){q_fy}",
                "opened": qs["opened"],
                "filled": qs["filled"],
                "in_progress": qs["in_progress"],
                "cancelled_closed": qs["cancelled_closed"],
                "targeted": q_tgt,
                "efficiency_rate": round((qs["filled"] / q_tgt * 100.0), 1) if q_tgt > 0 else 0.0,
                "avg_ttf": round(sum(q_durs) / len(q_durs), 1) if q_durs else 0.0,
                "min_ttf": min(q_durs) if q_durs else 0,
                "max_ttf": max(q_durs) if q_durs else 0,
            }
            q_row.update(_bucket_milestone_fields(qs))
            quarterly_rows.append(q_row)

        def _finalize_org_rows(stats_dict):
            res = []
            for row in stats_dict.values():
                durs = row["durations"]
                tgt = row["targeted"]
                item = {
                    "name": row["name"],
                    "opened": row["opened"],
                    "filled": row["filled"],
                    "in_progress": row["in_progress"],
                    "cancelled_closed": row["cancelled_closed"],
                    "targeted": tgt,
                    "efficiency_rate": round((row["filled"] / tgt * 100.0), 1) if tgt > 0 else 0.0,
                    "avg_ttf": round(sum(durs) / len(durs), 1) if durs else 0.0,
                }
                item.update(_bucket_milestone_fields(row))
                res.append(item)
            res.sort(key=lambda r: (-r["opened"], -r["filled"], r["name"]))
            return res

        sorted_months = sorted(month_stats.keys())
        ou_rows = _finalize_org_rows(ou_stats)
        dept_rows = _finalize_org_rows(dept_stats)

        return {
            "summary": {
                "total_opened": total_opened,
                "total_filled": total_filled,
                "total_in_progress": total_in_progress,
                "total_cancelled_closed": total_cancelled_closed,
                "total_targeted": total_targeted,
                "target_source": _("PBMS Approved Plan") if pbms_total_target > 0 else _("Opened Vacancy Targets"),
                "efficiency_rate": efficiency_rate,
                "target_efficiency_rate": target_efficiency_rate,
                "vacancy_fill_rate": vacancy_fill_rate,
                "promo_efficiency_rate": promo_efficiency_rate,
                "external_efficiency_rate": external_efficiency_rate,
                "promo_opened": promo_opened,
                "promo_filled": promo_filled,
                "external_opened": external_opened,
                "external_filled": external_filled,
                "avg_time_to_fill": avg_ttf,
                "min_time_to_fill": min_ttf,
                "max_time_to_fill": max_ttf,
                "promo_count": promo_count,
                "external_count": external_count,
                "complete_lifecycle_count": complete_lifecycle_count,
                "missing_milestone_vac_count": missing_milestone_vac_count,
                "delayed_vac_count": delayed_vac_count,
            },
            "milestone_stages": milestone_stages,
            "quarterly_rows": quarterly_rows,
            "ou_rows": ou_rows,
            "dept_rows": dept_rows,
            "vacancy_rows": vacancy_rows,
            "charts": {
                "ttf_trend": {
                    "labels": sorted_months or [r["label"] for r in quarterly_rows],
                    "avg_days": (
                        [round(sum(month_stats[m]["durations"]) / len(month_stats[m]["durations"]), 1) for m in sorted_months]
                        if sorted_months else [r["avg_ttf"] for r in quarterly_rows]
                    ),
                    "filled_counts": (
                        [month_stats[m]["filled"] for m in sorted_months]
                        if sorted_months else [r["filled"] for r in quarterly_rows]
                    ),
                },
                "target_vs_actual": {
                    "labels": [r["label"] for r in quarterly_rows],
                    "targeted": [r["targeted"] for r in quarterly_rows],
                    "filled": [r["filled"] for r in quarterly_rows],
                },
                "status_distribution": {
                    "labels": [_("Filled"), _("In Progress"), _("Cancelled / Closed")],
                    "data": [total_filled, total_in_progress, total_cancelled_closed],
                    "colors": ["#425727", "#c17540", "#541718"],
                },
                "org_comparison": {
                    "labels": [r["name"] for r in dept_rows[:10]],
                    "opened": [r["opened"] for r in dept_rows[:10]],
                    "filled": [r["filled"] for r in dept_rows[:10]],
                    "avg_ttf": [r["avg_ttf"] for r in dept_rows[:10]],
                },
            },
        }

    @api.model
    def export_efficiency_excel(
        self, year=None, quarter=None, vacancy_type=None,
        department_id=None, operating_unit_id=None, status=None,
        vacancy_id=None, vacancy_ref=None, job_position_id=None, job_grade_id=None,
    ):
        """Export Time-to-Fill & Recruitment Lifecycle Analytics in Bunna Bank .xlsx template."""
        data = self.get_efficiency_metrics(
            year=year, quarter=quarter, vacancy_type=vacancy_type,
            department_id=department_id, operating_unit_id=operating_unit_id,
            status=status, vacancy_id=vacancy_id, vacancy_ref=vacancy_ref,
            job_position_id=job_position_id, job_grade_id=job_grade_id,
        )
        wb = openpyxl.Workbook()
        styles = self._get_table_styles()
        period_lbl = f"Reporting Period: FY {year or 'All'}" + (f" | Q{quarter}" if quarter else " | All Quarters")

        # Single Sheet matching Dashboard: Vacancy Time-to-Fill Details
        ws_v = wb.active
        ws_v.title = "Vacancy Time-to-Fill"
        v_cols = ["No.", "Vacancy"]
        if not vacancy_type:
            v_cols.append("Recruitment Type")
        v_cols.extend([
            "Position", "Department / Directorate", "Operating Unit",
            "Vacancy Creation (Open Date)", "Vacancy End Date", "Assessment Date",
            "Interview Date", "Minute Generate Date",
        ])
        if vacancy_type != "external":
            v_cols.append("Issue Letter Date")
        if vacancy_type != "internal_promotion":
            v_cols.extend(["Offer Letter Send Date", "Permanent Letter Date"])
        v_cols.extend(["Total Duration (Days)", "Current Stage", "Status"])

        self._apply_header_banner(
            ws_v,
            "RECRUITMENT EFFICIENCY & TIME-TO-FILL REPORT",
            "Vacancy Time-to-Fill Details (Filtered View)",
            len(v_cols),
            period_str=period_lbl,
        )
        self._style_header_row(ws_v, 10, v_cols, styles=styles)
        r_idx = 11
        date_start_col = 7 if not vacancy_type else 6
        dur_col = len(v_cols) - 2
        status_col = len(v_cols)
        center_idx = tuple([1, 2] + list(range(date_start_col, dur_col)) + [status_col])
        for num, vr in enumerate(data["vacancy_rows"], 1):
            row_vals = [num, vr["reference"]]
            if not vacancy_type:
                row_vals.append(vr["vacancy_type"])
            row_vals.extend([
                vr["job_title"], vr["department"], vr["operating_unit"],
                vr["vacancy_date"] or vr["opening_date"] or "-",
                vr["vacancy_end_date"] or "-",
                vr["assessment_date"] or "-",
                vr["interview_assessment_date"] or "-",
                vr["generate_minute_date"] or "-",
            ])
            if vacancy_type != "external":
                row_vals.append(vr["letter_issue_date"] or ("N/A" if vr["scope_type"] == "external" else "-"))
            if vacancy_type != "internal_promotion":
                row_vals.extend([
                    vr["offer_send_date"] or ("N/A" if vr["scope_type"] == "internal_promotion" else "-"),
                    vr["employment_letter_date"] or ("N/A" if vr["scope_type"] == "internal_promotion" else "-"),
                ])
            row_vals.extend([
                vr["time_to_fill_days"] if vr["time_to_fill_days"] is not None else "",
                vr["current_stage"],
                vr["status_label"],
            ])
            self._write_table_row(
                ws_v, r_idx, row_vals,
                styles=styles,
                center_cols=center_idx,
                int_cols=(dur_col,),
                zebra=bool(num % 2 == 0),
            )
            r_idx += 1
        self._auto_fit_columns(ws_v, max_col=len(v_cols), min_row=10)

        out = io.BytesIO()
        wb.save(out)
        out.seek(0)
        fname = f"Recruitment_Efficiency_TimeToFill_{fields.Date.today().strftime('%Y%m%d')}.xlsx"
        holder = self.env["recruitment.efficiency.export.wizard"].create({
            "excel_file": base64.b64encode(out.getvalue()),
            "file_name": fname,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/?model=recruitment.efficiency.export.wizard&id={holder.id}&field=excel_file&filename={fname}&download=true",
            "target": "self",
        }


def vac_ids_iter(vacancies):
    return vacancies
