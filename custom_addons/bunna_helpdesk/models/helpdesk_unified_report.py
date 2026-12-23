# -*- coding: utf-8 -*-
import base64
import io
import logging
from datetime import datetime, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_VOID_STAGE_TERMS = ("cancel", "reject")
_RESOLVED_STAGE_NAMES = ("resolved", "resolve", "done", "solved")


def _safe_pct(numerator, denominator):
    if not denominator:
        return 0.0
    return round((numerator * 100.0) / denominator, 1)


def _safe_parse_date(date_str):
    if not date_str:
        return None
    try:
        return datetime.strptime(str(date_str)[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


class HelpdeskUnifiedReport(models.Model):
    _inherit = "helpdesk.ticket.team"

    @api.model
    def _get_unified_report_user_scope(self):
        """Build base role/hierarchy ticket domain and filter scope info for current user."""
        user = self.env.user
        emp = self.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)

        is_admin = user._is_admin()
        role_code = getattr(user, "helpdesk_role", "") or ""

        is_cc_director = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director") or role_code == "contact_center_director"
        is_cc_tl = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader") or role_code == "contact_center_team_leader"
        is_cc_bl = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line") or role_code == "contact_center_back_line"
        is_cc_fl = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line") or role_code in ("contact_center_front_line", "contact_center")
        is_cc_fl_pure = (
            user._is_contact_center_frontline_only()
            if hasattr(user, "_is_contact_center_frontline_only")
            else (is_cc_fl and not (is_cc_director or is_cc_tl or is_cc_bl))
        )
        is_any_cc = is_cc_director or is_cc_tl or is_cc_bl

        is_full_bank_mgr = (
            is_admin
            or user.has_group("bunna_helpdesk.group_helpdesk_manager")
            or role_code == "admin"
            or is_any_cc
        )
        is_subordinate_scoped = not is_full_bank_mgr and not is_cc_fl_pure

        subordinate_ou_ids, subordinate_user_ids = (
            self._get_subordinate_ou_and_user_ids(user)
            if is_subordinate_scoped
            else (set(), set())
        )
        user_ou_ids = user._get_helpdesk_access_ou_ids() if hasattr(user, "_get_helpdesk_access_ou_ids") else []

        domain = [("company_id", "in", self.env.companies.ids)]

        if is_cc_fl_pure:
            agent_clause = [("contact_center_agent_id", "=", emp.id)] if emp else []
            base_or = [
                ("user_id", "=", user.id),
                ("create_uid", "=", user.id),
                ("escalated_to_user_id", "=", user.id),
                ("escalated_to_level_3_user_id", "=", user.id),
                ("review_submitted_by_id", "=", user.id),
                ("resolved_by_id", "=", user.id),
            ]
            clauses = base_or + agent_clause
            if len(clauses) > 1:
                domain += ["|"] * (len(clauses) - 1) + clauses
            else:
                domain += clauses
        elif is_subordinate_scoped:
            sub_user_list = list(subordinate_user_ids) or [user.id]
            sub_emp_list = (
                user._get_helpdesk_access_emp_ids()
                if hasattr(user, "_get_helpdesk_access_emp_ids")
                else (emp.ids if emp else [])
            )
            if not sub_emp_list and emp:
                sub_emp_list = emp.ids

            sub_tree_clauses = [
                ("user_id", "in", sub_user_list),
                ("create_uid", "in", sub_user_list),
                ("escalated_to_user_id", "in", sub_user_list),
                ("escalated_to_level_3_user_id", "in", sub_user_list),
                ("escalation_history_ids.escalated_by_user_id", "in", sub_user_list),
                ("escalation_history_ids.previous_user_id", "in", sub_user_list),
                ("escalation_history_ids.new_user_id", "in", sub_user_list),
                ("review_submitted_by_id", "in", sub_user_list),
                ("resolved_by_id", "in", sub_user_list),
                ("reviewed_by_id", "in", sub_user_list),
            ]
            if sub_emp_list:
                sub_tree_clauses.extend([
                    ("contact_center_agent_id", "in", sub_emp_list),
                    ("sub_service_provider_coach_id", "in", sub_emp_list),
                    ("service_id.sub_service_provider_id", "in", sub_emp_list),
                ])

            all_scope_clauses = list(sub_tree_clauses)
            if subordinate_ou_ids:
                ou_list = list(subordinate_ou_ids)
                all_scope_clauses.extend([
                    ("operating_unit_id", "in", ou_list),
                    ("parent_operating_unit_id", "in", ou_list),
                    ("directorate_operating_unit_id", "in", ou_list),
                    ("executive_operating_unit_id", "in", ou_list),
                ])
            if len(all_scope_clauses) > 1:
                domain += ["|"] * (len(all_scope_clauses) - 1) + all_scope_clauses
            else:
                domain += all_scope_clauses

        return {
            "user": user,
            "emp": emp,
            "is_full_bank_scope": is_full_bank_mgr,
            "is_subordinate_scoped": is_subordinate_scoped,
            "is_cc_fl_pure": is_cc_fl_pure,
            "subordinate_ou_ids": subordinate_ou_ids,
            "subordinate_user_ids": subordinate_user_ids,
            "user_ou_ids": user_ou_ids,
            "base_domain": domain,
        }

    @api.model
    def _build_unified_date_filter(self, period="month", date_from=False, date_to=False):
        """Return ticket/rating date domains and normalized YYYY-MM-DD bounds."""
        now = fields.Datetime.now()
        today = fields.Date.context_today(self)
        start_dt = None
        end_dt = None
        eff_from = ""
        eff_to = ""

        if period == "today":
            start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end_dt = now.replace(hour=23, minute=59, second=59, microsecond=999999)
            eff_from = today.strftime("%Y-%m-%d")
            eff_to = eff_from
        elif period == "week":
            start_dt = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
            end_dt = now.replace(hour=23, minute=59, second=59, microsecond=999999)
            eff_from = (today - timedelta(days=today.weekday())).strftime("%Y-%m-%d")
            eff_to = today.strftime("%Y-%m-%d")
        elif period == "month":
            start_dt = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            end_dt = now.replace(hour=23, minute=59, second=59, microsecond=999999)
            eff_from = today.replace(day=1).strftime("%Y-%m-%d")
            eff_to = today.strftime("%Y-%m-%d")
        elif period == "quarter":
            q_month = ((today.month - 1) // 3) * 3 + 1
            start_d = today.replace(month=q_month, day=1)
            start_dt = datetime.combine(start_d, datetime.min.time())
            end_dt = now.replace(hour=23, minute=59, second=59, microsecond=999999)
            eff_from = start_d.strftime("%Y-%m-%d")
            eff_to = today.strftime("%Y-%m-%d")
        elif period == "year":
            start_d = today.replace(month=1, day=1)
            start_dt = datetime.combine(start_d, datetime.min.time())
            end_dt = now.replace(hour=23, minute=59, second=59, microsecond=999999)
            eff_from = start_d.strftime("%Y-%m-%d")
            eff_to = today.strftime("%Y-%m-%d")
        elif period == "custom" or date_from or date_to:
            d_from = _safe_parse_date(date_from)
            d_to = _safe_parse_date(date_to)
            if d_from and d_to and d_from > d_to:
                d_from, d_to = d_to, d_from
            if d_from:
                eff_from = d_from.strftime("%Y-%m-%d")
                start_dt = f"{eff_from} 00:00:00"
            if d_to:
                eff_to = d_to.strftime("%Y-%m-%d")
                end_dt = f"{eff_to} 23:59:59"

        ticket_date_dom = []
        rating_date_dom = []
        if start_dt:
            start_str = start_dt.strftime("%Y-%m-%d %H:%M:%S") if isinstance(start_dt, datetime) else str(start_dt)
            ticket_date_dom.append(("create_date", ">=", start_str))
            rating_date_dom.append(("write_date", ">=", start_str))
        if end_dt:
            end_str = end_dt.strftime("%Y-%m-%d %H:%M:%S") if isinstance(end_dt, datetime) else str(end_dt)
            ticket_date_dom.append(("create_date", "<=", end_str))
            rating_date_dom.append(("write_date", "<=", end_str))

        return ticket_date_dom, rating_date_dom, eff_from, eff_to

    @api.model
    def _get_unified_pivot_view_ids(self):
        """Resolve ir.ui.view IDs for native Odoo Pivot views embedded in the report."""
        def _ref_id(xmlid):
            rec = self.env.ref(xmlid, raise_if_not_found=False)
            return rec.id if rec else False

        return {
            "tickets_search": _ref_id("bunna_helpdesk.helpdesk_ticket_report_search"),
            "tickets_main_search": _ref_id("bunna_helpdesk.helpdesk_ticket_view_search"),
            "sla_search": _ref_id("bunna_helpdesk.helpdesk_sla_status_view_search"),
            "csat_search": _ref_id("bunna_helpdesk.helpdesk_rating_view_search"),
            "tickets": {
                "provider": _ref_id("bunna_helpdesk.helpdesk_report_pivot_provider"),
                "sub_provider": _ref_id("bunna_helpdesk.helpdesk_report_pivot_sub_provider"),
                "resolution": _ref_id("bunna_helpdesk.helpdesk_report_pivot_resolution"),
                "top_cases": _ref_id("bunna_helpdesk.helpdesk_report_pivot_top_cases"),
                "service": _ref_id("bunna_helpdesk.helpdesk_report_pivot_service"),
                "channel": _ref_id("bunna_helpdesk.helpdesk_report_pivot_channel"),
                "category": _ref_id("bunna_helpdesk.helpdesk_report_pivot_category"),
                "agent": _ref_id("bunna_helpdesk.helpdesk_report_pivot_agent"),
                "resolution_time": _ref_id("bunna_helpdesk.helpdesk_report_pivot_resolution_time"),
            },
            "sla": {
                "overview": _ref_id("bunna_helpdesk.helpdesk_sla_status_view_pivot"),
            },
            "csat": {
                "overview": _ref_id("bunna_helpdesk.helpdesk_rating_view_pivot"),
                "provider": _ref_id("bunna_helpdesk.helpdesk_rating_pivot_provider"),
                "service": _ref_id("bunna_helpdesk.helpdesk_rating_pivot_service"),
                "channel": _ref_id("bunna_helpdesk.helpdesk_rating_pivot_channel"),
            },
            "list_views": {
                "tickets": _ref_id("bunna_helpdesk.ticket_view_tree"),
                "sla": _ref_id("bunna_helpdesk.helpdesk_sla_status_reporting_view_list"),
                "csat": _ref_id("bunna_helpdesk.helpdesk_rating_view_list"),
            },
        }

    @api.model
    def _build_unified_scope_filter(self, scope_by="all", scope_value=False):
        """Translate report UI scope filter into a helpdesk.ticket domain."""
        if not scope_by or scope_by == "all" or not scope_value:
            return []

        if scope_by == "service_provider":
            sid = int(scope_value)
            return [
                "|",
                ("operating_unit_id", "=", sid),
                "&",
                ("operating_unit_id", "=", False),
                ("parent_operating_unit_id", "=", sid),
            ]
        if scope_by == "sub_service_provider":
            return [("sub_service_provider_coach_id", "=", int(scope_value))]
        if scope_by == "team":
            return [("team_id", "=", int(scope_value))]
        if scope_by == "service":
            return [("service_id", "=", int(scope_value))]
        if scope_by == "channel":
            return [("channel_type", "=", str(scope_value))]
        if scope_by == "case_type":
            return [("case_type_id", "=", int(scope_value))]
        if scope_by == "agent":
            uid = int(scope_value)
            emp = self.env["hr.employee"].sudo().search([("user_id", "=", uid)], limit=1)
            clauses = [
                ("user_id", "=", uid),
                ("create_uid", "=", uid),
                ("resolved_by_id", "=", uid),
                ("review_submitted_by_id", "=", uid),
                ("reviewed_by_id", "=", uid),
                ("escalated_to_user_id", "=", uid),
                ("escalated_to_level_3_user_id", "=", uid),
            ]
            if emp:
                clauses.append(("contact_center_agent_id", "=", emp.id))
            return ["|"] * (len(clauses) - 1) + clauses
        return []

    @staticmethod
    def _classify_unified_ticket(t):
        """Return (ratio_bucket, stage_bucket, pending_subbucket) for a ticket."""
        stage_name = (t.stage_id.name or "").strip().lower() if t.stage_id else ""
        is_void = bool(
            getattr(t, "is_rejected", False)
            or any(term in stage_name for term in _VOID_STAGE_TERMS)
        )
        if is_void:
            return None, "void", None

        is_resolved_stage = bool(
            getattr(t, "is_resolved", False) or stage_name in _RESOLVED_STAGE_NAMES
        )
        is_closed_stage = bool(
            stage_name == "closed"
            or (
                (getattr(t, "closed", False) or (t.stage_id and t.stage_id.closed))
                and not is_resolved_stage
            )
        )
        is_done = is_resolved_stage or is_closed_stage

        was_escalated = bool(
            getattr(t, "is_escalated", False)
            or (getattr(t, "escalation_level", 0) or 0) > 1
            or getattr(t, "escalated_to_team_id", False)
            or getattr(t, "escalation_date", False)
            or getattr(t, "is_level_3_escalated", False)
            or getattr(t, "is_ceo_escalated", False)
            or (
                getattr(t, "original_operating_unit_id", False)
                and getattr(t, "operating_unit_id", False)
                and t.original_operating_unit_id.id != t.operating_unit_id.id
            )
        )

        if is_closed_stage:
            stage_bucket = "closed"
        elif is_resolved_stage:
            stage_bucket = "resolved"
        elif getattr(t, "is_escalated", False) or "escalat" in stage_name or (getattr(t, "escalation_level", 0) or 0) >= 2:
            stage_bucket = "escalated"
        else:
            stage_bucket = "in_progress"

        if is_done:
            ratio_bucket = "second" if was_escalated else "first"
            return ratio_bucket, stage_bucket, None

        if stage_bucket == "escalated":
            pending_sub = "escalated"
        elif "progress" in stage_name or "pending" in stage_name:
            pending_sub = "in_progress"
        else:
            pending_sub = "other"
        return "pending", stage_bucket, pending_sub

    @api.model
    def _build_unified_filter_options(self, scope_ctx, scoped_no_date_tickets):
        """Return dropdown options scoped to the current user's authorized domain."""
        Ticket = self.env["helpdesk.ticket"]
        EmpPub = self.env["hr.employee.public"].sudo()

        # Channels from field selection
        chan_sel = Ticket._fields["channel_type"].selection
        if callable(chan_sel):
            chan_sel = chan_sel(Ticket)
        channel_options = [{"id": key, "name": label} for key, label in (chan_sel or [])]
        channel_label_map = {key: label for key, label in (chan_sel or [])}

        if scope_ctx["is_full_bank_scope"]:
            ous = self.env["operating.unit"].sudo().search(
                [("active", "=", True), ("company_id", "in", self.env.companies.ids)],
                order="name",
            )
            teams = self.search([("company_id", "in", self.env.companies.ids)], order="name")
            services = self.env["helpdesk.service"].sudo().search([("active", "=", True)], order="name")
            case_types = self.env["helpdesk.ticket.case.type"].sudo().search([("active", "=", True)], order="name")
            agents = self.env["res.users"].sudo().search(
                [("active", "=", True), ("share", "=", False), ("id", "not in", (1, 2))],
                order="name",
            )
        else:
            allowed_ou_ids = set(scope_ctx["subordinate_ou_ids"] or []) | set(scope_ctx["user_ou_ids"] or [])
            for t in scoped_no_date_tickets:
                if t.operating_unit_id:
                    allowed_ou_ids.add(t.operating_unit_id.id)
            ous = self.env["operating.unit"].sudo().browse(sorted(allowed_ou_ids)).exists().sorted("name") if allowed_ou_ids else self.env["operating.unit"].browse()

            team_ids = {t.team_id.id for t in scoped_no_date_tickets if t.team_id}
            teams = self.browse(sorted(team_ids)).exists().sorted("name") if team_ids else self.browse()

            service_ids = {t.service_id.id for t in scoped_no_date_tickets if t.service_id}
            services = self.env["helpdesk.service"].sudo().browse(sorted(service_ids)).exists().sorted("name") if service_ids else self.env["helpdesk.service"].browse()

            case_type_ids = {t.case_type_id.id for t in scoped_no_date_tickets if t.case_type_id}
            case_types = self.env["helpdesk.ticket.case.type"].sudo().browse(sorted(case_type_ids)).exists().sorted("name") if case_type_ids else self.env["helpdesk.ticket.case.type"].browse()

            allowed_user_ids = set(scope_ctx["subordinate_user_ids"] or [scope_ctx["user"].id])
            for t in scoped_no_date_tickets:
                if t.user_id:
                    allowed_user_ids.add(t.user_id.id)
            agents = self.env["res.users"].sudo().browse(sorted(allowed_user_ids)).filtered(
                lambda u: u.exists() and u.active and not u.share and u.id not in (1, 2)
            ).sorted("name")

        ssp_ids = sorted({
            t.sub_service_provider_coach_id.id
            for t in scoped_no_date_tickets
            if getattr(t, "sub_service_provider_coach_id", False)
        })
        ssp_pos_map = {}
        if ssp_ids:
            ssp_recs = EmpPub.browse(ssp_ids).exists()
            if hasattr(ssp_recs, "_get_sub_service_provider_position_map"):
                ssp_pos_map = ssp_recs._get_sub_service_provider_position_map()
            ssp_options = sorted(
                [{"id": s.id, "name": ssp_pos_map.get(s.id) or s.name} for s in ssp_recs],
                key=lambda x: (x["name"] or "").lower(),
            )
        else:
            ssp_options = []

        return {
            "channel_label_map": channel_label_map,
            "ssp_pos_map": ssp_pos_map,
            "options": {
                "service_providers": [{"id": o.id, "name": o.name} for o in ous],
                "sub_service_providers": ssp_options,
                "teams": [{"id": tm.id, "name": tm.name} for tm in teams],
                "services": [{"id": sv.id, "name": sv.name} for sv in services],
                "channels": channel_options,
                "case_types": [{"id": ct.id, "name": ct.name} for ct in case_types],
                "agents": [{"id": u.id, "name": u.name} for u in agents],
            },
        }

    @api.model
    def retrieve_unified_report(
        self,
        period="month",
        date_from=False,
        date_to=False,
        scope_by="all",
        scope_value=False,
    ):
        """Return unified Tickets + Resolution Ratio + Top 4 Case Handling + SLA + CSAT report."""
        scope_ctx = self._get_unified_report_user_scope()
        ticket_date_dom, rating_date_dom, eff_from, eff_to = self._build_unified_date_filter(
            period=period, date_from=date_from, date_to=date_to
        )
        ui_scope_dom = self._build_unified_scope_filter(scope_by=scope_by, scope_value=scope_value)

        Ticket = self.env["helpdesk.ticket"]
        no_date_domain = list(scope_ctx["base_domain"]) + ui_scope_dom
        full_domain = no_date_domain + ticket_date_dom

        read_fields = (
            "name", "number", "stage_id", "user_id", "create_uid", "create_date",
            "write_date", "closed_date", "closed", "is_resolved", "is_rejected",
            "is_reopened", "is_escalated", "escalation_level", "escalated_to_team_id",
            "escalation_date", "is_level_3_escalated", "is_ceo_escalated",
            "operating_unit_id", "original_operating_unit_id", "parent_operating_unit_id",
            "sub_service_provider_coach_id", "team_id", "service_id",
            "service_sub_category_id", "operation_id", "case_type_id", "category_id",
            "channel_type", "priority", "sla_status", "sla_deadline",
            "ola_status", "ola_deadline", "resolution_hours", "partner_id",
            "customer_name", "partner_name",
        )
        valid_fields = [f for f in read_fields if f in Ticket._fields and Ticket._fields[f].store]

        all_tickets = Ticket.search_fetch(full_domain, valid_fields)
        scoped_no_date_ids = Ticket.search(scope_ctx["base_domain"]).ids
        scoped_no_date_tickets = Ticket.browse(scoped_no_date_ids)

        meta = self._build_unified_filter_options(scope_ctx, scoped_no_date_tickets)
        channel_label_map = meta["channel_label_map"]
        ssp_pos_map = meta["ssp_pos_map"]

        # Supplement ssp_pos_map with any SSP on the filtered set
        extra_ssp_ids = {
            t.sub_service_provider_coach_id.id
            for t in all_tickets
            if getattr(t, "sub_service_provider_coach_id", False)
            and t.sub_service_provider_coach_id.id not in ssp_pos_map
        }
        if extra_ssp_ids:
            extra_recs = self.env["hr.employee.public"].sudo().browse(sorted(extra_ssp_ids)).exists()
            if hasattr(extra_recs, "_get_sub_service_provider_position_map"):
                ssp_pos_map.update(extra_recs._get_sub_service_provider_position_map())

        # ── 1. Tickets Classification, Resolution Ratio & Breakdowns ─────────
        first_ids = []
        second_ids = []
        pending_ids = []
        void_ids = []
        active_ids = []

        pending_in_progress = 0
        pending_escalated = 0
        pending_other = 0

        stage_counts = {
            "escalated": 0,
            "in_progress": 0,
            "resolved": 0,
            "closed": 0,
            "void": 0,
        }
        reopened_count = 0
        total_res_hours = 0.0
        res_hours_count = 0

        case_groups = {}
        provider_map = {}
        provider_children = {}
        sub_provider_map = {}
        sub_provider_children = {}
        team_map = {}
        service_map = {}
        service_children = {}
        channel_map = {}
        category_map = {}
        agent_map = {}
        agent_channel_map = {}

        def _format_hours_hm(hours_val):
            total_mins = int(round((hours_val or 0.0) * 60.0))
            hrs, mins = divmod(max(total_mins, 0), 60)
            return f"{hrs}h {mins:02d}m"

        def _accumulate_ticket_pivot(bucket_map, row_key, row_name, stage_b, ratio_b, tid, hours_val=0.0, is_reopened=False, extra=None):
            row = bucket_map.setdefault(
                row_key,
                {
                    "id": row_key,
                    "key": str(row_key),
                    "name": row_name,
                    "escalated": 0,
                    "in_progress": 0,
                    "resolved": 0,
                    "closed": 0,
                    "reopened": 0,
                    "first": 0,
                    "second": 0,
                    "pending": 0,
                    "resolved_closed": 0,
                    "total": 0,
                    "hours_sum": 0.0,
                    "hours_cnt": 0,
                    "ticket_ids": [],
                    "ids_escalated": [],
                    "ids_in_progress": [],
                    "ids_resolved": [],
                    "ids_closed": [],
                    **(extra or {}),
                },
            )
            row[stage_b] += 1
            row[ratio_b] += 1
            if is_reopened:
                row["reopened"] += 1
            if stage_b in ("resolved", "closed"):
                row["resolved_closed"] += 1
            row["total"] += 1
            if hours_val > 0:
                row["hours_sum"] += hours_val
                row["hours_cnt"] += 1
            row["ticket_ids"].append(tid)
            row[f"ids_{stage_b}"].append(tid)

        now = fields.Datetime.now()
        ola_breached_count = 0

        for t in all_tickets:
            ratio_bucket, stage_bucket, pending_sub = self._classify_unified_ticket(t)
            stage_counts[stage_bucket] += 1

            if getattr(t, "is_reopened", False):
                reopened_count += 1

            res_h = getattr(t, "resolution_hours", 0.0) or 0.0
            if res_h <= 0 and stage_bucket in ("resolved", "closed"):
                end_dt = getattr(t, "closed_date", False) or t.write_date
                if t.create_date and end_dt and end_dt > t.create_date:
                    res_h = (end_dt - t.create_date).total_seconds() / 3600.0
            if res_h > 0:
                total_res_hours += res_h
                res_hours_count += 1

            if (
                getattr(t, "ola_status", False) == "failed"
                or (
                    stage_bucket in ("escalated", "in_progress")
                    and getattr(t, "ola_deadline", False)
                    and t.ola_deadline < now
                )
            ):
                ola_breached_count += 1

            if ratio_bucket is None:
                void_ids.append(t.id)
                continue

            active_ids.append(t.id)
            if ratio_bucket == "first":
                first_ids.append(t.id)
            elif ratio_bucket == "second":
                second_ids.append(t.id)
            else:
                pending_ids.append(t.id)
                if pending_sub == "escalated":
                    pending_escalated += 1
                elif pending_sub == "in_progress":
                    pending_in_progress += 1
                else:
                    pending_other += 1

            # Case label for Top 4 Case Handling (aligned with Dashboard top_cases)
            case_label = (
                (t.service_sub_category_id.name if getattr(t, "service_sub_category_id", False) else False)
                or (t.operation_id.name if getattr(t, "operation_id", False) else False)
                or (t.service_id.name if getattr(t, "service_id", False) else False)
                or (t.category_id.name if getattr(t, "category_id", False) else False)
                or (t.name[:45] if t.name else False)
                or _("General Banking Support")
            )
            is_reopen_flag = bool(getattr(t, "is_reopened", False))
            _accumulate_ticket_pivot(case_groups, case_label, case_label, stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag)

            ou_rec = getattr(t, "operating_unit_id", False) or getattr(t, "parent_operating_unit_id", False)
            ou_key = ou_rec.id if ou_rec else 0
            _accumulate_ticket_pivot(
                provider_map,
                ou_key,
                ou_rec.name if ou_rec else _("Unassigned / Contact Center"),
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            srv_rec = getattr(t, "service_id", False)
            srv_key = srv_rec.id if srv_rec else 0
            srv_name = srv_rec.name if srv_rec else _("Unspecified Service")
            _accumulate_ticket_pivot(
                provider_children.setdefault(ou_key, {}),
                srv_key,
                srv_name,
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            ssp_rec = getattr(t, "sub_service_provider_coach_id", False)
            ssp_key = ssp_rec.id if ssp_rec else 0
            _accumulate_ticket_pivot(
                sub_provider_map,
                ssp_key,
                (ssp_pos_map.get(ssp_rec.id) or ssp_rec.name) if ssp_rec else _("Unassigned"),
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            _accumulate_ticket_pivot(
                sub_provider_children.setdefault(ssp_key, {}),
                srv_key,
                srv_name,
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            tm_rec = getattr(t, "team_id", False)
            _accumulate_ticket_pivot(
                team_map,
                tm_rec.id if tm_rec else 0,
                tm_rec.name if tm_rec else _("Unassigned Team"),
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            _accumulate_ticket_pivot(
                service_map,
                srv_key,
                srv_name,
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            sub_srv_rec = getattr(t, "service_sub_category_id", False) or getattr(t, "operation_id", False)
            _accumulate_ticket_pivot(
                service_children.setdefault(srv_key, {}),
                f"{sub_srv_rec._name}:{sub_srv_rec.id}" if sub_srv_rec else "0",
                sub_srv_rec.name if sub_srv_rec else _("General"),
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            ch_key = getattr(t, "channel_type", False) or "other"
            ch_name = channel_label_map.get(ch_key, ch_key.replace("_", " ").title())
            _accumulate_ticket_pivot(
                channel_map,
                ch_key,
                ch_name,
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            ct_rec = getattr(t, "case_type_id", False)
            _accumulate_ticket_pivot(
                category_map,
                ct_rec.id if ct_rec else 0,
                ct_rec.name if ct_rec else _("General / Uncategorized"),
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )

            ag_rec = t.user_id or t.create_uid
            ag_id = ag_rec.id if ag_rec else 0
            ag_name = ag_rec.name if ag_rec else _("Unassigned")
            _accumulate_ticket_pivot(
                agent_map,
                ag_id,
                ag_name,
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
            )
            _accumulate_ticket_pivot(
                agent_channel_map,
                f"{ag_id}:{ch_key}",
                ag_name,
                stage_bucket, ratio_bucket, t.id, res_h, is_reopen_flag,
                extra={"channel_name": ch_name},
            )

        total_cases_active = len(active_ids)
        first_cnt = len(first_ids)
        second_cnt = len(second_ids)
        pending_cnt = len(pending_ids)

        resolution_ratio = {
            "total_cases": total_cases_active,
            "total_all_tickets": len(all_tickets),
            "void_count": len(void_ids),
            "first": {
                "count": first_cnt,
                "pct": _safe_pct(first_cnt, total_cases_active),
                "ticket_ids": first_ids[:2000],
            },
            "second": {
                "count": second_cnt,
                "pct": _safe_pct(second_cnt, total_cases_active),
                "ticket_ids": second_ids[:2000],
            },
            "pending": {
                "count": pending_cnt,
                "pct": _safe_pct(pending_cnt, total_cases_active),
                "in_progress": pending_in_progress,
                "escalated": pending_escalated,
                "other": pending_other,
                "ticket_ids": pending_ids[:2000],
            },
            "total_ticket_ids": active_ids[:2000],
        }

        # Top 4 Case Handling
        sorted_cases = sorted(case_groups.values(), key=lambda x: (-x["total"], x["name"].lower()))
        top4_rows = []
        top4_totals = {"escalated": 0, "in_progress": 0, "resolved": 0, "closed": 0, "total": 0}
        for row in sorted_cases[:4]:
            top4_totals["escalated"] += row["escalated"]
            top4_totals["in_progress"] += row["in_progress"]
            top4_totals["resolved"] += row["resolved"]
            top4_totals["closed"] += row["closed"]
            top4_totals["total"] += row["total"]
            top4_rows.append({
                "name": row["name"],
                "escalated": row["escalated"],
                "in_progress": row["in_progress"],
                "resolved": row["resolved"],
                "closed": row["closed"],
                "total": row["total"],
                "ids_all": row["ticket_ids"][:2000],
                "ids_escalated": row["ids_escalated"][:2000],
                "ids_in_progress": row["ids_in_progress"][:2000],
                "ids_resolved": row["ids_resolved"][:2000],
                "ids_closed": row["ids_closed"][:2000],
            })

        def _trim_rows(d, limit=20):
            rows = sorted(d.values(), key=lambda x: (-x["total"], (x.get("name") or "").lower()))[:limit]
            for r in rows:
                avg_h = (r["hours_sum"] / r["hours_cnt"]) if r["hours_cnt"] else 0.0
                r["avg_hours"] = round(avg_h, 1)
                r["total_taken_label"] = _format_hours_hm(r["hours_sum"])
                r["avg_taken_label"] = _format_hours_hm(avg_h)
                r["ticket_ids"] = r["ticket_ids"][:2000]
                r["ids_escalated"] = r["ids_escalated"][:2000]
                r["ids_in_progress"] = r["ids_in_progress"][:2000]
                r["ids_resolved"] = r["ids_resolved"][:2000]
                r["ids_closed"] = r["ids_closed"][:2000]
            return rows

        def _sum_ticket_pivot(rows):
            tot = {
                "escalated": 0, "in_progress": 0, "resolved": 0, "closed": 0, "reopened": 0,
                "first": 0, "second": 0, "pending": 0, "resolved_closed": 0, "total": 0,
                "hours_sum": 0.0, "hours_cnt": 0,
            }
            for r in rows:
                for k in tot:
                    tot[k] += r.get(k, 0)
            avg_h = (tot["hours_sum"] / tot["hours_cnt"]) if tot["hours_cnt"] else 0.0
            tot["total_taken_label"] = _format_hours_hm(tot["hours_sum"])
            tot["avg_taken_label"] = _format_hours_hm(avg_h)
            return tot

        provider_rows = _trim_rows(provider_map, limit=25)
        for pv_row in provider_rows:
            pv_row["children"] = _trim_rows(provider_children.get(pv_row["id"], {}), limit=15)
        sub_provider_rows = _trim_rows(sub_provider_map, limit=25)
        for sp_row in sub_provider_rows:
            sp_row["children"] = _trim_rows(sub_provider_children.get(sp_row["id"], {}), limit=15)
        team_rows = _trim_rows(team_map, limit=25)
        service_rows = _trim_rows(service_map, limit=25)
        for sv_row in service_rows:
            sv_row["children"] = _trim_rows(service_children.get(sv_row["id"], {}), limit=15)
        channel_rows = _trim_rows(channel_map, limit=20)
        category_rows = _trim_rows(category_map, limit=20)
        agent_rows = _trim_rows(agent_map, limit=25)
        agent_channel_rows = _trim_rows(agent_channel_map, limit=50)

        tickets_section = {
            "kpi": {
                "total_tickets": len(all_tickets),
                "active_cases": total_cases_active,
                "escalated": stage_counts["escalated"],
                "in_progress": stage_counts["in_progress"],
                "resolved": stage_counts["resolved"],
                "closed": stage_counts["closed"],
                "void": stage_counts["void"],
                "reopened": reopened_count,
                "ola_breached": ola_breached_count,
                "avg_resolution_hours": round(total_res_hours / res_hours_count, 1) if res_hours_count else 0.0,
            },
            "by_service_provider": provider_rows,
            "by_sub_service_provider": sub_provider_rows,
            "by_team": team_rows,
            "by_service": service_rows,
            "by_channel": channel_rows,
            "by_case_type": category_rows,
            "by_agent": agent_rows,
            "by_agent_channel": agent_channel_rows,
            "pivot_totals": {
                "service_provider": _sum_ticket_pivot(provider_rows),
                "sub_service_provider": _sum_ticket_pivot(sub_provider_rows),
                "team": _sum_ticket_pivot(team_rows),
                "service": _sum_ticket_pivot(service_rows),
                "channel": _sum_ticket_pivot(channel_rows),
                "case_type": _sum_ticket_pivot(category_rows),
                "agent": _sum_ticket_pivot(agent_rows),
                "agent_channel": _sum_ticket_pivot(agent_channel_rows),
            },
        }

        # ── 2. SLA Analysis Section (Scoped to Matched Tickets) ──────────────
        SlaStatus = self.env["helpdesk.sla.status"].sudo()
        sla_records = (
            SlaStatus.search([("ticket_id", "in", all_tickets.ids)])
            if all_tickets
            else SlaStatus.browse()
        )
        sla_reached = 0
        sla_in_progress = 0
        sla_failed = 0
        policy_map = {}
        sla_provider_map = {}
        sla_team_map = {}
        breached_sla_list = []

        def _acc_sla(bucket_map, key, name, st_val, extra=None):
            entry = bucket_map.get(key)
            if not entry:
                entry = {"id": key, "name": name, "reached": 0, "in_progress": 0, "failed": 0, "total": 0}
                if extra:
                    entry.update(extra)
                bucket_map[key] = entry
            if st_val in ("reached", "in_progress", "failed"):
                entry[st_val] += 1
            entry["total"] += 1

        for s in sla_records:
            st = s.status or "in_progress"
            if st == "reached":
                sla_reached += 1
            elif st == "failed":
                sla_failed += 1
            else:
                sla_in_progress += 1

            pol = s.sla_id
            _acc_sla(
                policy_map,
                pol.id if pol else 0,
                pol.name if pol else _("SLA Policy"),
                st,
                {
                    "team_name": pol.team_id.name if pol and pol.team_id else "",
                    "stage_name": pol.stage_id.name if pol and pol.stage_id else "",
                },
            )

            tk = s.ticket_id
            ou_rec = (tk.operating_unit_id or tk.parent_operating_unit_id) if tk else False
            _acc_sla(
                sla_provider_map,
                ou_rec.id if ou_rec else 0,
                ou_rec.name if ou_rec else _("Unassigned / Contact Center"),
                st,
            )

            tm_rec = tk.team_id if tk and tk.team_id else False
            _acc_sla(
                sla_team_map,
                tm_rec.id if tm_rec else 0,
                tm_rec.name if tm_rec else _("Unassigned Team"),
                st,
            )

            if st == "failed" and len(breached_sla_list) < 15:
                breached_sla_list.append({
                    "id": s.id,
                    "ticket_id": tk.id if tk else 0,
                    "ticket_number": (tk.number or f"#{tk.id}") if tk else "",
                    "ticket_name": tk.name if tk else "",
                    "sla_name": pol.name if pol else "",
                    "service_provider": ou_rec.name if ou_rec else _("Unassigned"),
                    "assignee": tk.user_id.name if tk and tk.user_id else _("Unassigned"),
                    "deadline": s.deadline.strftime("%Y-%m-%d %H:%M") if s.deadline else "",
                    "status": st,
                })

        def _finalize_sla_rows(bucket_map, limit=25):
            rows = sorted(bucket_map.values(), key=lambda x: (-x["total"], x["name"].lower()))[:limit]
            tot = {"reached": 0, "in_progress": 0, "failed": 0, "total": 0}
            for r in rows:
                decided = r["reached"] + r["failed"]
                r["compliance_pct"] = _safe_pct(r["reached"], decided) if decided else _safe_pct(r["reached"], r["total"])
                tot["reached"] += r["reached"]
                tot["in_progress"] += r["in_progress"]
                tot["failed"] += r["failed"]
                tot["total"] += r["total"]
            tot_dec = tot["reached"] + tot["failed"]
            tot["compliance_pct"] = _safe_pct(tot["reached"], tot_dec) if tot_dec else _safe_pct(tot["reached"], tot["total"])
            return rows, tot

        policy_rows, policy_tot = _finalize_sla_rows(policy_map, limit=25)
        sla_ou_rows, sla_ou_tot = _finalize_sla_rows(sla_provider_map, limit=25)
        sla_team_rows, sla_team_tot = _finalize_sla_rows(sla_team_map, limit=25)

        sla_total = len(sla_records)
        sla_decided = sla_reached + sla_failed
        sla_section = {
            "kpi": {
                "total": sla_total,
                "reached": sla_reached,
                "reached_pct": _safe_pct(sla_reached, sla_total),
                "in_progress": sla_in_progress,
                "in_progress_pct": _safe_pct(sla_in_progress, sla_total),
                "failed": sla_failed,
                "failed_pct": _safe_pct(sla_failed, sla_total),
                "compliance_rate": _safe_pct(sla_reached, sla_decided) if sla_decided else 0.0,
                "ola_breached": ola_breached_count,
            },
            "by_policy": policy_rows,
            "by_service_provider": sla_ou_rows,
            "by_team": sla_team_rows,
            "pivot_totals": {
                "policy": policy_tot,
                "service_provider": sla_ou_tot,
                "team": sla_team_tot,
            },
            "recent_breached": breached_sla_list,
            "sla_status_ids": sla_records.ids[:2000],
        }

        # ── 3. Customer Satisfaction (CSAT) Section ───────────────────────────
        Rating = self.env["rating.rating"].sudo()
        if rating_date_dom:
            no_date_matched_ids = Ticket.search(no_date_domain).ids
            rated_scope_ids = list(set(no_date_matched_ids) | set(all_tickets.ids))
            ratings = (
                Rating.search([
                    ("res_model", "=", "helpdesk.ticket"),
                    ("consumed", "=", True),
                    ("res_id", "in", rated_scope_ids),
                ] + rating_date_dom, order="write_date desc, id desc")
                if rated_scope_ids
                else Rating.browse()
            )
        else:
            ratings = (
                Rating.search([
                    ("res_model", "=", "helpdesk.ticket"),
                    ("consumed", "=", True),
                    ("res_id", "in", all_tickets.ids),
                ], order="write_date desc, id desc")
                if all_tickets
                else Rating.browse()
            )

        rated_ticket_ids = list({r.res_id for r in ratings if r.res_id})
        rated_tickets_map = (
            {tk.id: tk for tk in Ticket.sudo().browse(rated_ticket_ids).exists()}
            if rated_ticket_ids
            else {}
        )

        rating_total = len(ratings)
        rating_sum = 0.0
        star_counts = {5: 0, 4: 0, 3: 0, 2: 0, 1: 0}
        satisfied_cnt = 0
        neutral_cnt = 0
        dissatisfied_cnt = 0

        csat_provider_map = {}
        csat_service_map = {}
        csat_channel_map = {}
        csat_agent_map = {}
        recent_feedback = []

        star_labels = {
            5: ("excellent", _("5/5 — Excellent")),
            4: ("good", _("4/5 — Good")),
            3: ("average", _("3/5 — Average")),
            2: ("poor", _("2/5 — Poor")),
            1: ("very_poor", _("1/5 — Very Poor")),
        }

        for r in ratings:
            raw_val = float(r.rating or 0.0)
            rating_sum += raw_val
            star = min(max(int(round(raw_val or 1)), 1), 5)
            star_counts[star] += 1
            level_key, _label = star_labels[star]

            if star >= 4:
                satisfied_cnt += 1
            elif star == 3:
                neutral_cnt += 1
            else:
                dissatisfied_cnt += 1

            tk = rated_tickets_map.get(r.res_id)
            ou_rec = (tk.operating_unit_id if tk and tk.operating_unit_id else False)
            ou_key = ou_rec.id if ou_rec else 0
            ou_name = ou_rec.name if ou_rec else _("Unassigned / Contact Center")
            srv_rec = (tk.service_id if tk and tk.service_id else False)
            srv_key = srv_rec.id if srv_rec else 0
            srv_name = srv_rec.name if srv_rec else _("Unspecified Service")
            ch_key = (tk.channel_type if tk and tk.channel_type else False) or "other"
            ch_name = channel_label_map.get(ch_key, ch_key.replace("_", " ").title())
            ag_rec = (r.rated_partner_id if r.rated_partner_id else False)
            ag_key = ag_rec.id if ag_rec else (tk.user_id.id if tk and tk.user_id else 0)
            ag_name = (ag_rec.name if ag_rec else False) or (tk.user_id.name if tk and tk.user_id else _("Unassigned"))

            for bucket_map, b_key, b_name in (
                (csat_provider_map, ou_key, ou_name),
                (csat_service_map, srv_key, srv_name),
                (csat_channel_map, ch_key, ch_name),
                (csat_agent_map, ag_key, ag_name),
            ):
                bm = bucket_map.setdefault(
                    b_key,
                    {
                        "id": b_key,
                        "name": b_name,
                        "excellent": 0,
                        "good": 0,
                        "average": 0,
                        "poor": 0,
                        "very_poor": 0,
                        "score_sum": 0.0,
                        "total": 0,
                        "ticket_ids": [],
                    },
                )
                bm[level_key] += 1
                bm["score_sum"] += raw_val
                bm["total"] += 1
                if tk and tk.id:
                    bm["ticket_ids"].append(tk.id)

            if len(recent_feedback) < 12:
                recent_feedback.append({
                    "id": r.id,
                    "ticket_id": tk.id if tk else (r.res_id or 0),
                    "ticket_number": (tk.number or f"#{tk.id}") if tk else (r.res_name or ""),
                    "customer_name": (r.partner_id.name if r.partner_id else False) or (tk.customer_name if tk else "") or _("Customer"),
                    "agent_name": ag_name,
                    "service_provider": ou_name,
                    "service_name": srv_name,
                    "rating": round(raw_val, 1),
                    "star": star,
                    "level": level_key,
                    "feedback": (r.feedback or "").strip(),
                    "rated_on": (r.rated_on or r.write_date).strftime("%Y-%m-%d %H:%M") if (r.rated_on or r.write_date) else "",
                })

        def _finalize_csat_rows(bucket_map, limit=20):
            rows = sorted(bucket_map.values(), key=lambda x: (-x["total"], -x["score_sum"], x["name"].lower()))[:limit]
            tot = {"excellent": 0, "good": 0, "average": 0, "poor": 0, "very_poor": 0, "score_sum": 0.0, "total": 0}
            for row in rows:
                row["avg_score"] = round(row["score_sum"] / row["total"], 1) if row["total"] else 0.0
                row["ticket_ids"] = list(dict.fromkeys(row.get("ticket_ids") or []))[:2000]
                for k in ("excellent", "good", "average", "poor", "very_poor", "score_sum", "total"):
                    tot[k] += row[k]
            tot["avg_score"] = round(tot["score_sum"] / tot["total"], 1) if tot["total"] else 0.0
            return rows, tot

        csat_ou_rows, csat_ou_tot = _finalize_csat_rows(csat_provider_map, limit=20)
        csat_srv_rows, csat_srv_tot = _finalize_csat_rows(csat_service_map, limit=20)
        csat_ch_rows, csat_ch_tot = _finalize_csat_rows(csat_channel_map, limit=20)
        csat_ag_rows, csat_ag_tot = _finalize_csat_rows(csat_agent_map, limit=20)

        distribution = []
        for s_val in (5, 4, 3, 2, 1):
            lvl_key, lvl_label = star_labels[s_val]
            cnt = star_counts[s_val]
            distribution.append({
                "star": s_val,
                "level": lvl_key,
                "label": lvl_label,
                "count": cnt,
                "pct": _safe_pct(cnt, rating_total),
            })

        satisfaction_section = {
            "kpi": {
                "total_ratings": rating_total,
                "avg_rating": round(rating_sum / rating_total, 2) if rating_total else 0.0,
                "satisfied_count": satisfied_cnt,
                "satisfied_pct": _safe_pct(satisfied_cnt, rating_total),
                "neutral_count": neutral_cnt,
                "neutral_pct": _safe_pct(neutral_cnt, rating_total),
                "dissatisfied_count": dissatisfied_cnt,
                "dissatisfied_pct": _safe_pct(dissatisfied_cnt, rating_total),
            },
            "distribution": distribution,
            "by_service_provider": csat_ou_rows,
            "by_service": csat_srv_rows,
            "by_channel": csat_ch_rows,
            "by_agent": csat_ag_rows,
            "pivot_totals": {
                "service_provider": csat_ou_tot,
                "service": csat_srv_tot,
                "channel": csat_ch_tot,
                "agent": csat_ag_tot,
            },
            "recent_feedback": recent_feedback,
            "rating_ids": ratings.ids[:2000],
            "domain": [("id", "in", ratings.ids[:5000])] if ratings else [("id", "=", 0)],
        }

        sla_section["domain"] = [("id", "in", sla_records.ids[:5000])] if sla_records else [("id", "=", 0)]

        return {
            "meta": {
                "company_name": self.env.company.name or "Bunna Bank",
                "user_name": scope_ctx["user"].name,
                "is_full_bank_scope": scope_ctx["is_full_bank_scope"],
                "period": period,
                "date_from": eff_from,
                "date_to": eff_to,
                "scope_by": scope_by or "all",
                "scope_value": scope_value or 0,
                "base_domain": full_domain,
            },
            "pivot_views": self._get_unified_pivot_view_ids(),
            "filter_options": meta["options"],
            "resolution_ratio": resolution_ratio,
            "top_4_cases": {
                "rows": top4_rows,
                "totals": top4_totals,
            },
            "tickets": tickets_section,
            "sla": sla_section,
            "satisfaction": satisfaction_section,
        }

    @api.model
    def action_export_unified_report_excel(
        self,
        period="month",
        date_from=False,
        date_to=False,
        scope_by="all",
        scope_value=False,
    ):
        """Export unified Tickets, SLA Analysis, and Satisfaction report to multi-sheet Excel."""
        try:
            import xlsxwriter
        except ImportError:
            raise UserError(_("The 'xlsxwriter' Python library is required. Please install it on the server."))

        report = self.retrieve_unified_report(
            period=period,
            date_from=date_from,
            date_to=date_to,
            scope_by=scope_by,
            scope_value=scope_value,
        )

        output = io.BytesIO()
        wb = xlsxwriter.Workbook(output, {"in_memory": True})

        fmt_title = wb.add_format({"bold": True, "font_size": 14, "font_color": "#541718"})
        fmt_sub = wb.add_format({"italic": True, "font_size": 10, "font_color": "#4A5568"})
        fmt_hdr = wb.add_format({"bold": True, "bg_color": "#541718", "font_color": "#FFFFFF", "border": 1, "align": "center"})
        fmt_cell = wb.add_format({"border": 1})
        fmt_num = wb.add_format({"border": 1, "align": "center"})
        fmt_tot = wb.add_format({"bold": True, "bg_color": "#F3ECE6", "border": 1, "align": "center"})
        fmt_tot_lbl = wb.add_format({"bold": True, "bg_color": "#F3ECE6", "border": 1})

        date_lbl = f"{report['meta']['date_from'] or 'Start'} to {report['meta']['date_to'] or 'Today'}"

        # Sheet 1: Resolution Ratio & Top 4 Case Handling
        ws1 = wb.add_worksheet("Tickets & Ratio")
        ws1.write(0, 0, f"{report['meta']['company_name']} — Unified Helpdesk Report", fmt_title)
        ws1.write(1, 0, f"Date Range: {date_lbl} | Scope: {scope_by}", fmt_sub)

        ratio = report["resolution_ratio"]
        ws1.write(3, 0, "Resolution Category", fmt_hdr)
        ws1.write(3, 1, "Cases", fmt_hdr)
        ws1.write(3, 2, "Percentage (%)", fmt_hdr)
        ws1.write(3, 3, "Business Definition", fmt_hdr)

        ratio_rows = [
            ("Total Case", ratio["total_cases"], 100.0 if ratio["total_cases"] else 0.0, "Active tickets in selected range and filter"),
            ("1st Resolution", ratio["first"]["count"], ratio["first"]["pct"], "Resolved by the work unit that first received it, with no escalation."),
            ("2nd Resolution", ratio["second"]["count"], ratio["second"]["pct"], "Escalated to another work unit, which resolved it."),
            ("Pending", ratio["pending"]["count"], ratio["pending"]["pct"], "Status is In Progress or Escalated (open resolution)."),
        ]
        for idx, (lbl, cnt, pct, desc) in enumerate(ratio_rows, start=4):
            ws1.write(idx, 0, lbl, fmt_cell)
            ws1.write(idx, 1, cnt, fmt_num)
            ws1.write(idx, 2, f"{pct}%", fmt_num)
            ws1.write(idx, 3, desc, fmt_cell)

        ws1.write(9, 0, "Top 4 Case Handling", fmt_title)
        top4_headers = ["Case type", "Escalated", "In progress", "Resolved", "Closed", "Total"]
        for ci, h in enumerate(top4_headers):
            ws1.write(10, ci, h, fmt_hdr)

        r_idx = 11
        for row in report["top_4_cases"]["rows"]:
            ws1.write(r_idx, 0, row["name"], fmt_cell)
            ws1.write(r_idx, 1, row["escalated"], fmt_num)
            ws1.write(r_idx, 2, row["in_progress"], fmt_num)
            ws1.write(r_idx, 3, row["resolved"], fmt_num)
            ws1.write(r_idx, 4, row["closed"], fmt_num)
            ws1.write(r_idx, 5, row["total"], fmt_num)
            r_idx += 1

        t4t = report["top_4_cases"]["totals"]
        ws1.write(r_idx, 0, "Total", fmt_tot_lbl)
        ws1.write(r_idx, 1, t4t["escalated"], fmt_tot)
        ws1.write(r_idx, 2, t4t["in_progress"], fmt_tot)
        ws1.write(r_idx, 3, t4t["resolved"], fmt_tot)
        ws1.write(r_idx, 4, t4t["closed"], fmt_tot)
        ws1.write(r_idx, 5, t4t["total"], fmt_tot)
        ws1.set_column(0, 0, 34)
        ws1.set_column(1, 2, 16)
        ws1.set_column(3, 5, 22)

        # Sheet 2: All Ticket Categorized Breakdowns
        ws2 = wb.add_worksheet("Tickets Breakdown")

        def _write_matrix(ws, start_r, title, col1_hdr, rows, totals_row, include_channel=False, include_reopened=False):
            ws.write(start_r, 0, title, fmt_title)
            hdrs = [col1_hdr]
            if include_channel:
                hdrs.append("Channel")
            hdrs.extend(["Escalated", "In progress", "Resolved", "Closed"])
            if include_reopened:
                hdrs.append("Reopened")
            hdrs.append("Total")
            hdr_r = start_r + 1
            for ci, h in enumerate(hdrs):
                ws.write(hdr_r, ci, h, fmt_hdr)
            r_cur = hdr_r + 1
            for rw in rows:
                c = 0
                ws.write(r_cur, c, rw["name"], fmt_cell); c += 1
                if include_channel:
                    ws.write(r_cur, c, rw.get("channel_name", ""), fmt_cell); c += 1
                ws.write(r_cur, c, rw["escalated"], fmt_num); c += 1
                ws.write(r_cur, c, rw["in_progress"], fmt_num); c += 1
                ws.write(r_cur, c, rw["resolved"], fmt_num); c += 1
                ws.write(r_cur, c, rw["closed"], fmt_num); c += 1
                if include_reopened:
                    ws.write(r_cur, c, rw.get("reopened", 0), fmt_num); c += 1
                ws.write(r_cur, c, rw["total"], fmt_num)
                r_cur += 1
            c = 0
            ws.write(r_cur, c, "Total", fmt_tot_lbl); c += 1
            if include_channel:
                ws.write(r_cur, c, "", fmt_tot); c += 1
            ws.write(r_cur, c, totals_row.get("escalated", 0), fmt_tot); c += 1
            ws.write(r_cur, c, totals_row.get("in_progress", 0), fmt_tot); c += 1
            ws.write(r_cur, c, totals_row.get("resolved", 0), fmt_tot); c += 1
            ws.write(r_cur, c, totals_row.get("closed", 0), fmt_tot); c += 1
            if include_reopened:
                ws.write(r_cur, c, totals_row.get("reopened", 0), fmt_tot); c += 1
            ws.write(r_cur, c, totals_row.get("total", 0), fmt_tot)
            return r_cur + 3

        pt = report["tickets"]["pivot_totals"]
        nr = 0
        nr = _write_matrix(ws2, nr, "Agent Performance", "Agent", report["tickets"]["by_agent_channel"], pt["agent_channel"], include_channel=True, include_reopened=True)
        nr = _write_matrix(ws2, nr, "Case by Service Provider", "Service provider", report["tickets"]["by_service_provider"], pt["service_provider"])
        nr = _write_matrix(ws2, nr, "Case by Sub Service Provider", "Sub service provider", report["tickets"]["by_sub_service_provider"], pt["sub_service_provider"])
        nr = _write_matrix(ws2, nr, "Case by Service", "Service", report["tickets"]["by_service"], pt["service"])
        nr = _write_matrix(ws2, nr, "Case Handling by Channel", "Channel", report["tickets"]["by_channel"], pt["channel"])
        nr = _write_matrix(ws2, nr, "Classification by Case Category", "Classification", report["tickets"]["by_case_type"], pt["case_type"])

        ws2.write(nr, 0, "Case Resolution Time by Agent", fmt_title)
        for ci, h in enumerate(["Agent", "Total Taken Time", "Average Taken Time"]):
            ws2.write(nr + 1, ci, h, fmt_hdr)
        r_res = nr + 2
        for rw in report["tickets"]["by_agent"]:
            ws2.write(r_res, 0, rw["name"], fmt_cell)
            ws2.write(r_res, 1, rw.get("total_taken_label", "0h 00m"), fmt_num)
            ws2.write(r_res, 2, rw.get("avg_taken_label", "0h 00m"), fmt_num)
            r_res += 1
        ws2.write(r_res, 0, "Total", fmt_tot_lbl)
        ws2.write(r_res, 1, pt["agent"].get("total_taken_label", "0h 00m"), fmt_tot)
        ws2.write(r_res, 2, pt["agent"].get("avg_taken_label", "0h 00m"), fmt_tot)
        ws2.set_column(0, 0, 34)
        ws2.set_column(1, 7, 18)

        # Sheet 3: SLA Analysis
        ws3 = wb.add_worksheet("SLA Analysis")
        sla_headers = ["SLA Policy", "Team", "Target Stage", "Reached", "In Progress", "Failed", "Total", "Compliance %"]
        for ci, h in enumerate(sla_headers):
            ws3.write(0, ci, h, fmt_hdr)
        for ri, row in enumerate(report["sla"]["by_policy"], start=1):
            ws3.write(ri, 0, row["name"], fmt_cell)
            ws3.write(ri, 1, row["team_name"], fmt_cell)
            ws3.write(ri, 2, row["stage_name"], fmt_cell)
            ws3.write(ri, 3, row["reached"], fmt_num)
            ws3.write(ri, 4, row["in_progress"], fmt_num)
            ws3.write(ri, 5, row["failed"], fmt_num)
            ws3.write(ri, 6, row["total"], fmt_num)
            ws3.write(ri, 7, f"{row['compliance_pct']}%", fmt_num)
        ws3.set_column(0, 2, 26)
        ws3.set_column(3, 7, 14)

        # Sheet 4: Satisfaction (CSAT) — By Service, By Channel, By Service Provider
        ws4 = wb.add_worksheet("Satisfaction (CSAT)")

        def _write_csat_matrix(ws, start_r, title, col1_hdr, rows, tot):
            ws.write(start_r, 0, title, fmt_title)
            hdrs = [col1_hdr, "Excellent", "Good", "Average", "Poor", "Very poor", "Total", "Avg rating"]
            for ci, h in enumerate(hdrs):
                ws.write(start_r + 1, ci, h, fmt_hdr)
            r_cur = start_r + 2
            for rw in rows:
                ws.write(r_cur, 0, rw["name"], fmt_cell)
                ws.write(r_cur, 1, rw["excellent"], fmt_num)
                ws.write(r_cur, 2, rw["good"], fmt_num)
                ws.write(r_cur, 3, rw["average"], fmt_num)
                ws.write(r_cur, 4, rw["poor"], fmt_num)
                ws.write(r_cur, 5, rw["very_poor"], fmt_num)
                ws.write(r_cur, 6, rw["total"], fmt_num)
                ws.write(r_cur, 7, rw["avg_score"], fmt_num)
                r_cur += 1
            ws.write(r_cur, 0, "Total", fmt_tot_lbl)
            ws.write(r_cur, 1, tot.get("excellent", 0), fmt_tot)
            ws.write(r_cur, 2, tot.get("good", 0), fmt_tot)
            ws.write(r_cur, 3, tot.get("average", 0), fmt_tot)
            ws.write(r_cur, 4, tot.get("poor", 0), fmt_tot)
            ws.write(r_cur, 5, tot.get("very_poor", 0), fmt_tot)
            ws.write(r_cur, 6, tot.get("total", 0), fmt_tot)
            ws.write(r_cur, 7, tot.get("avg_score", 0.0), fmt_tot)
            return r_cur + 3

        cpt = report["satisfaction"]["pivot_totals"]
        cr_r = 0
        cr_r = _write_csat_matrix(ws4, cr_r, "Customer Rating by Service", "Service", report["satisfaction"]["by_service"], cpt["service"])
        cr_r = _write_csat_matrix(ws4, cr_r, "Customer Rating by Channel", "Channel", report["satisfaction"]["by_channel"], cpt["channel"])
        cr_r = _write_csat_matrix(ws4, cr_r, "Customer Rating by Service Provider", "Service provider", report["satisfaction"]["by_service_provider"], cpt["service_provider"])
        ws4.set_column(0, 0, 34)
        ws4.set_column(1, 7, 14)

        wb.close()
        output.seek(0)
        file_name = f"Bunna_Helpdesk_Unified_Report_{fields.Date.today()}.xlsx"
        attachment = self.env["ir.attachment"].create({
            "name": file_name,
            "type": "binary",
            "datas": base64.b64encode(output.getvalue()),
            "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
        }
