# -*- coding: utf-8 -*-

import base64
import logging

from odoo import api, fields, models, _

_logger = logging.getLogger(__name__)


def _build_dashboard_avatar_data_url(cr, emp, user):
    """Resolve logged-in user photo as a data URL without touching non-dashboard models."""
    raw_bytes = None
    if emp:
        try:
            try:
                from odoo.addons.hr_employee_custom.models.employee_profile import _clean_b64
            except Exception:
                _clean_b64 = None
            cr.execute(
                """
                SELECT profile_picture
                FROM employee_profile_photo
                WHERE employee_id = %s
                  AND profile_picture IS NOT NULL
                  AND length(profile_picture) > 0
                LIMIT 1
                """,
                (emp.id,),
            )
            row = cr.fetchone()
            if row and row[0]:
                cleaned = _clean_b64(row[0]) if _clean_b64 else str(row[0]).strip()
                if cleaned:
                    raw_bytes = base64.b64decode(cleaned)
        except Exception as exc:
            _logger.debug("Dashboard employee_profile_photo lookup skipped: %s", exc)

    if not raw_bytes:
        b64_data = (
            (emp.image_128 or emp.image_1920 or emp.avatar_128) if emp else False
        ) or user.image_128 or user.image_1920 or user.avatar_128
        if b64_data:
            try:
                raw_bytes = base64.b64decode(b64_data)
            except Exception:
                raw_bytes = None

    if not raw_bytes:
        return ""

    if raw_bytes.lstrip().startswith((b"<svg", b"<?xml")):
        mimetype = "image/svg+xml"
    else:
        if len(raw_bytes) > 32768:
            try:
                from odoo.tools.image import ImageProcess
                resized = ImageProcess(raw_bytes).crop_resize(160, 160).image_quality()
                if resized:
                    raw_bytes = resized
            except Exception:
                pass
        if raw_bytes.startswith(b"\x89PNG"):
            mimetype = "image/png"
        elif raw_bytes.startswith(b"GIF8"):
            mimetype = "image/gif"
        elif raw_bytes.startswith(b"RIFF"):
            mimetype = "image/webp"
        else:
            mimetype = "image/jpeg"

    return f"data:{mimetype};base64,{base64.b64encode(raw_bytes).decode('ascii')}"


class RecruitmentManpowerDashboardService(models.AbstractModel):
    _name = "recruitment.manpower.dashboard.service"
    _description = "Recruitment Request & Manpower Tracking Dashboard Service"

    @api.model
    def get_logged_user_profile(self):
        """Return logged-in user photo, name, role badge, and work unit for Recruitment dashboards."""
        user = self.env.user
        emp = self.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)
        is_admin = bool(
            self.env.su
            or user._is_superuser()
            or user.has_group("base.group_system")
            or user.has_group("custom_recruitment.group_recruitment_administrator")
        )
        is_manager = bool(is_admin or user.has_group("custom_recruitment.group_recruitment_manager"))
        is_officer = bool(is_manager or user.has_group("custom_recruitment.group_recruitment_officer"))
        is_committee = bool(user.has_group("custom_recruitment.group_recruitment_approval_committee"))

        role_label = (
            _("Recruitment Administrator") if is_admin else
            _("HR / Recruitment Manager") if is_manager else
            _("Recruitment Officer") if is_officer else
            _("Approval Committee Member") if is_committee else
            _("Employee (Self-Service)")
        )
        dept_name = (
            (emp.default_operating_unit_id.name if emp and getattr(emp, "default_operating_unit_id", False) else False)
            or (emp.department_id.name if emp and emp.department_id else False)
            or _("Recruitment Management")
        )
        return {
            "name": emp.name if emp else user.name,
            "department": dept_name,
            "role_label": role_label,
            "avatar_url": _build_dashboard_avatar_data_url(self.env.cr, emp, user),
        }

    @api.model
    def get_filter_hierarchy(self):
        """Return structured filter options for Bank-wide, Department (Head Office & Districts), and Work Units."""
        Cycle = self.env["pbms.planning.cycle"] if "pbms.planning.cycle" in self.env else None
        OU = self.env["operating.unit"]

        cycles = []
        if Cycle is not None:
            cycle_domain = [("active", "=", True)]
            if "state" in Cycle._fields:
                cycle_domain.append(("state", "!=", "closed"))
            active_cycles = Cycle.search(cycle_domain, order="id desc")
            for c in active_cycles:
                is_curr = getattr(c, "is_current", False) or (getattr(c, "state", "") == "open")
                cycles.append({
                    "id": c.id,
                    "name": c.name,
                    "is_current": is_curr,
                })
            # Ensure at least the top active cycle is flagged current if none had state open
            if cycles and not any(c["is_current"] for c in cycles):
                cycles[0]["is_current"] = True

        # 1. Department List: Head Office Directorates + All District Offices
        dept_units = OU.search([
            ("active", "=", True),
            "|",
            ("work_unit_type", "in", ["district_office", "head_office", "department"]),
            ("parent_unit", "=", False),
        ], order="work_unit_type desc, name asc")

        departments = []
        for d in dept_units:
            type_label = "Head Office" if d.work_unit_type == "head_office" else ("District" if d.work_unit_type == "district_office" else "Department")
            departments.append({
                "id": d.id,
                "name": d.name,
                "code": (getattr(d.code, "name", False) or getattr(d.code, "code", False) or "") if d.code else (d.sol_id or ""),
                "type": type_label,
                "display_name": f"[{type_label}] {d.name}",
            })

        # 2. Work Unit List: All operational units / branches
        all_work_units = OU.search([("active", "=", True)], order="name asc")
        work_units = []
        for u in all_work_units:
            work_units.append({
                "id": u.id,
                "name": u.name,
                "sol_id": u.sol_id or "",
                "parent_id": u.parent_unit.id if u.parent_unit else False,
                "work_unit_type": u.work_unit_type or "",
                "display_name": f"{u.name} ({u.sol_id})" if u.sol_id else u.name,
            })

        return {
            "cycles": cycles,
            "departments": departments,
            "work_units": work_units,
        }

    @api.model
    def _ensure_operating_unit_positions(self, matched_ou_ids):
        """Ensure operating.unit.job.position exists for all active employees,
        PBMS plan lines, recruitment requests, and job positions within matched operating units."""
        if not matched_ou_ids:
            return
        OUJobPos = self.env["operating.unit.job.position"].sudo()
        existing = OUJobPos.search([("operating_unit_id", "in", matched_ou_ids)])
        existing_pairs = {(p.operating_unit_id.id, p.job_position_id.id) for p in existing if p.job_position_id and p.operating_unit_id}

        ou_tuple = tuple(matched_ou_ids)
        discovered_pairs = set()

        # 1. From hr.employee (active employees)
        emp_domain = [
            ("active", "=", True),
            ("default_operating_unit_id", "in", matched_ou_ids),
            "|",
            ("job_position", "!=", False),
            ("job_id", "!=", False),
        ]
        employees = self.env["hr.employee"].sudo().search(emp_domain)
        for e in employees:
            job = e.job_position or e.job_id
            if e.default_operating_unit_id and job:
                discovered_pairs.add((e.default_operating_unit_id.id, job.id))

        # 3. From pbms.plan.category.line (manpower plan lines)
        PlanLine = self.env.get("pbms.plan.category.line")
        if PlanLine is not None:
            plan_lines = PlanLine.sudo().search([
                ("line_type", "=", "manpower"),
                ("org_unit_id", "in", matched_ou_ids),
                ("job_id", "!=", False),
            ])
            for pl in plan_lines:
                discovered_pairs.add((pl.org_unit_id.id, pl.job_id.id))

        # 3b. From pbms.exceptional.workforce.request (approved exceptional requests)
        ExcReq = self.env.get("pbms.exceptional.workforce.request")
        if ExcReq is not None:
            exc_reqs = ExcReq.sudo().search([
                ("state", "=", "approved"),
                ("operating_unit_id", "in", matched_ou_ids),
                ("job_id", "!=", False),
            ])
            for exc in exc_reqs:
                discovered_pairs.add((exc.operating_unit_id.id, exc.job_id.id))

        # 4. From recruitment.request
        RecReq = self.env.get("recruitment.request")
        if RecReq is not None:
            reqs = RecReq.sudo().search([
                ("operating_unit_id", "in", matched_ou_ids),
                ("job_position_id", "!=", False),
            ])
            for req in reqs:
                discovered_pairs.add((req.operating_unit_id.id, req.job_position_id.id))

        # Create missing pairs
        to_create = [
            {"operating_unit_id": ou_id, "job_position_id": job_id, "active": True}
            for ou_id, job_id in discovered_pairs
            if (ou_id, job_id) not in existing_pairs
        ]

        if to_create:
            OUJobPos.create(to_create)

    @api.model
    def get_dashboard_metrics(self, level="corporate", department_id=None, workunit_id=None, cycle_id=None, search_term=""):
        """Calculate aggregated manpower & recruitment metrics based on the 2-level filter:
        - level='corporate' (Bank-wide): aggregates the whole bank across all work units.
        - level='department': aggregates all units under the selected Head Office Directorate or District.
        - level='workunit': aggregates specifically for the selected Work Unit / Branch.
        """
        OU = self.env["operating.unit"].sudo()
        OUJobPos = self.env["operating.unit.job.position"].sudo()
        RecRequest = self.env["recruitment.request"].sudo()

        # 1. Determine target operating unit IDs
        target_ou_domain = [("active", "=", True)]

        if level == "workunit" and workunit_id:
            target_ou_domain.append(("id", "=", int(workunit_id)))
        elif level == "department" and department_id:
            dept_id = int(department_id)
            selected_ou = OU.browse(dept_id)
            if selected_ou and selected_ou.department:
                target_ou_domain += [
                    "|", "|",
                    ("id", "=", dept_id),
                    ("parent_unit", "=", dept_id),
                    ("department", "=", selected_ou.department.id),
                ]
            else:
                target_ou_domain += [
                    "|",
                    ("id", "=", dept_id),
                    ("parent_unit", "=", dept_id),
                ]
        # 'corporate' includes all units without extra filter

        matched_ous = OU.search(target_ou_domain)
        matched_ou_ids = matched_ous.ids

        if not matched_ou_ids:
            return self._empty_dashboard_response()

        # Ensure operating.unit.job.position exists for all active employees and approved plans
        self._ensure_operating_unit_positions(matched_ou_ids)

        # 2. Query operating.unit.job.position records
        pos_domain = [
            ("operating_unit_id", "in", matched_ou_ids),
            ("active", "=", True),
        ]
        if search_term:
            pos_domain.append("|")
            pos_domain.append(("job_position_id.name", "ilike", search_term))
            pos_domain.append(("operating_unit_id.name", "ilike", search_term))

        raw_lines = OUJobPos.search(pos_domain, order="operating_unit_id, job_position_id")
        seen_keys = set()
        establishment_lines = []
        for line in raw_lines:
            k = (line.operating_unit_id.id, line.job_position_id.id if line.job_position_id else False)
            if k not in seen_keys:
                seen_keys.add(k)
                establishment_lines.append(line)

        # 3. Query in-flight recruitment requests
        eff_cycle_id = int(cycle_id) if cycle_id else False

        rec_req_domain = [
            ("operating_unit_id", "in", matched_ou_ids),
            ("request_type", "=", "planned"),
            ("state", "in", ["submitted", "under_review", "approved"]),
        ]
        if eff_cycle_id:
            rec_req_domain.append(("workforce_plan_id.cycle_id", "=", eff_cycle_id))
        rec_requests = RecRequest.search(rec_req_domain)
        inflight_map = {}
        for req in rec_requests:
            key = (req.operating_unit_id.id, req.job_position_id.id if req.job_position_id else False)
            inflight_map[key] = inflight_map.get(key, 0) + (req.required_headcount or 0)

        # 4. Fetch Approved Plan from pbms_plan_category_line (approved capacity additions)
        PbmsPlanLine = self.env.get("pbms.plan.category.line")
        approved_plan_map = {}
        if PbmsPlanLine is not None:
            plan_domain = [
                ("line_type", "=", "manpower"),
                ("org_unit_id", "in", matched_ou_ids),
                ("plan_id.state", "=", "approved"),
            ]
            if eff_cycle_id:
                plan_domain.append(("cycle_id", "=", eff_cycle_id))
            plan_lines = PbmsPlanLine.sudo().search(plan_domain)
            for pl in plan_lines:
                if pl.org_unit_id and pl.job_id:
                    k = (pl.org_unit_id.id, pl.job_id.id)
                    approved_total = getattr(pl, "approved_annual_total", 0.0) or (getattr(pl, "quantity", 0.0) or 0.0)
                    approved_plan_map[k] = approved_plan_map.get(k, 0.0) + (approved_total or 0.0)

        # 4b. Fetch Approved Exceptional Workforce headcount by (operating_unit_id, job_id)
        ExcRequest = self.env.get("pbms.exceptional.workforce.request")
        exceptional_approved_map = {}
        if ExcRequest is not None:
            exc_domain = [
                ("state", "=", "approved"),
                ("operating_unit_id", "in", matched_ou_ids),
                ("job_id", "!=", False),
            ]
            for exc in ExcRequest.sudo().search(exc_domain):
                k = (exc.operating_unit_id.id, exc.job_id.id)
                exceptional_approved_map[k] = exceptional_approved_map.get(k, 0) + int(round(exc.headcount or 0))

        # 5. Fetch Active Employees from hr.employee using ORM (aligned with operating.unit.job.position)
        active_emp_map = {}
        emp_domain = [
            ("active", "=", True),
            "|",
            ("default_operating_unit_id", "in", matched_ou_ids),
            "&",
            ("default_operating_unit_id", "=", False),
            ("operating_unit_ids", "in", matched_ou_ids),
        ]
        employees = self.env["hr.employee"].sudo().search(emp_domain)
        for e in employees:
            job = e.job_position or e.job_id
            ou = e.default_operating_unit_id or (e.operating_unit_ids[:1] if e.operating_unit_ids else False)
            if ou and job and ou.id in matched_ou_ids:
                k = (ou.id, job.id)
                active_emp_map[k] = active_emp_map.get(k, 0) + 1

        scope_total_active = sum(active_emp_map.values())
        if scope_total_active == 0:
            all_emps = self.env["hr.employee"].sudo().search([
                ("active", "=", True),
                ("default_operating_unit_id", "in", matched_ou_ids),
            ])
            scope_total_active = len(all_emps)

        # 6. Process establishment lines and compute aggregated metrics
        table_rows = []
        total_authorized = 0
        total_baseline = 0
        total_approved_plan = 0
        total_exceptional_approved = 0
        total_active = 0
        total_vacant = 0
        total_inflight = 0
        total_lateral = 0
        total_replacement = 0
        total_promotion = 0
        total_resignation = 0

        unit_summary = {}

        for line in establishment_lines:
            ou = line.operating_unit_id
            job = line.job_position_id
            grade = line.job_grade_id

            key = (ou.id, job.id if job else False)

            # 1) Active employee count: live count matching operating.unit.job.position domain
            act = active_emp_map.get(key, line.active_employee_count or 0)
            # 2) Approved plan additions: prefer PBMS approved plan if mapped, else position approved_plan_count
            if key in approved_plan_map:
                plan = int(round(approved_plan_map[key]))
                if not eff_cycle_id and line.approved_plan_count != plan:
                    line.sudo().write({'approved_plan_count': plan})
            elif not eff_cycle_id:
                plan = int(round(line.approved_plan_count or 0))
            else:
                plan = 0
            # 3) Headcount & Baseline (total_headcount = baseline_count + approved_plan)
            base = line.baseline_count or 0
            tot = base + plan

            # 4) Vacant positions: Total Headcount - Active Employees
            vac = max(0, tot - act)

            inflight = inflight_map.get(key, 0)
            exc_approved = exceptional_approved_map.get(key, 0)
            exc_vacant = max(0, exc_approved - max(0, act - (base + plan)))

            lat = line.lateral_count or 0
            rep = line.replacement_count or 0
            prm = line.promotion_count or 0
            res = line.resignation_count or 0

            # Running totals
            total_authorized += tot
            total_baseline += base
            total_approved_plan += plan
            total_exceptional_approved += exc_vacant
            total_active += act
            if vac > 0:
                total_vacant += vac
            total_inflight += inflight
            total_lateral += lat
            total_replacement += rep
            total_promotion += prm
            total_resignation += res

            # Determine badge status
            if vac > 0:
                status_type = "danger"
                status_label = _("%s Vacant") % vac
            elif vac == 0:
                status_type = "success"
                status_label = _("Fully Staffed")
            else:
                status_type = "info"
                status_label = _("+%s Surplus") % abs(vac)

            table_rows.append({
                "id": line.id,
                "operating_unit_id": ou.id,
                "operating_unit_name": ou.name,
                "district_name": ou.department.name if ou.department else (ou.parent_unit.name if ou.parent_unit else (ou.name if ou.work_unit_type in ["district_office", "head_office"] else "-")),
                "sol_id": ou.sol_id or "",
                "job_position_id": job.id if job else False,
                "job_position_name": job.name if job else _("Unassigned"),
                "grade_name": grade.grade_name if grade and hasattr(grade, "grade_name") else (grade.name if grade else "-"),
                "baseline_count": base,
                "approved_plan_count": plan,
                "exceptional_approved_count": exc_approved,
                "exceptional_vacant_count": exc_vacant,
                "total_headcount": tot,
                "active_employee_count": act,
                "vacant_position_count": vac,
                "inflight_recruitment": inflight,
                "status_type": status_type,
                "status_label": status_label,
                "lateral_count": lat,
                "replacement_count": rep,
                "promotion_count": prm,
                "resignation_count": res,
            })

            # Unit aggregation for bar chart
            if ou.name not in unit_summary:
                unit_summary[ou.name] = {"total": 0, "active": 0, "vacant": 0}
            unit_summary[ou.name]["total"] += tot
            unit_summary[ou.name]["active"] += act
            if vac > 0:
                unit_summary[ou.name]["vacant"] += vac

        # Sort top units with highest vacancies for chart (up to top 10)
        sorted_units = sorted(unit_summary.items(), key=lambda x: x[1]["vacant"], reverse=True)[:10]
        unit_labels = [u[0] for u in sorted_units]
        unit_totals = [u[1]["total"] for u in sorted_units]
        unit_actives = [u[1]["active"] for u in sorted_units]
        unit_vacants = [u[1]["vacant"] for u in sorted_units]

        # Ensure total_active reflects all active employees in scope when unfiltered,
        # without altering total_baseline / total_authorized establishment capacity.
        if not search_term:
            total_active = max(total_active, scope_total_active)
        total_authorized = total_baseline + total_approved_plan

        # Sort establishment rows so positions with vacant posts come first (descending by vacant_position_count)
        table_rows.sort(
            key=lambda r: (
                -(r.get("vacant_position_count") or 0),
                -(r.get("approved_plan_count") or 0),
                -(r.get("inflight_recruitment") or 0),
                r.get("operating_unit_name") or "",
                r.get("job_position_name") or "",
            )
        )

        # Calculate fulfillment rate
        fulfillment_rate = round((total_active / total_authorized * 100), 1) if total_authorized > 0 else 100.0
        vacancy_rate = round((total_vacant / total_authorized * 100), 1) if total_authorized > 0 else 0.0

        uninitiated_gap = max(0, total_vacant - total_inflight)

        exc_list_view = self.env.ref(
            "custom_recruitment.view_operating_unit_job_position_exceptional_list",
            raise_if_not_found=False,
        )

        return {
            "matched_ou_ids": matched_ou_ids,
            "exceptional_list_view_id": exc_list_view.id if exc_list_view else False,
            "summary": {
                "total_authorized": total_authorized,
                "total_baseline": total_baseline,
                "total_approved_plan": total_approved_plan,
                "total_exceptional_approved": total_exceptional_approved,
                "total_active": total_active,
                "total_vacant": total_vacant,
                "total_inflight": total_inflight,
                "uninitiated_gap": uninitiated_gap,
                "total_lateral": total_lateral,
                "total_replacement": total_replacement,
                "total_promotion": total_promotion,
                "total_resignation": total_resignation,
                "fulfillment_rate": fulfillment_rate,
                "vacancy_rate": vacancy_rate,
                "total_positions_tracked": len(table_rows),
            },
            "table_rows": table_rows,
            "tableRows": table_rows,
            "charts": {
                "fulfillment_donut": {
                    "labels": [_("Active Staff"), _("In-Flight Recruitment"), _("Uninitiated Vacancy Gap")],
                    "data": [total_active, total_inflight, uninitiated_gap],
                    "colors": ["#425727", "#c17540", "#541718"],
                },
                "unit_comparison_bar": {
                    "labels": unit_labels,
                    "totals": unit_totals,
                    "actives": unit_actives,
                    "vacants": unit_vacants,
                },
            },
        }

    @api.model
    def _empty_dashboard_response(self):
        return {
            "matched_ou_ids": [],
            "exceptional_list_view_id": False,
            "summary": {
                "total_authorized": 0, "total_baseline": 0, "total_approved_plan": 0,
                "total_exceptional_approved": 0,
                "total_active": 0, "total_vacant": 0, "total_inflight": 0, "uninitiated_gap": 0,
                "total_lateral": 0, "total_replacement": 0, "total_promotion": 0, "total_resignation": 0,
                "fulfillment_rate": 0.0, "vacancy_rate": 0.0, "total_positions_tracked": 0,
            },
            "table_rows": [],
            "charts": {
                "fulfillment_donut": {"labels": [], "data": [], "colors": []},
                "unit_comparison_bar": {"labels": [], "totals": [], "actives": [], "vacants": []},
            },
        }
