import logging
import re
import threading

from datetime import datetime, timedelta

from odoo import _, api, fields, http, models, tools
from odoo.fields import Domain
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.modules import module as odoo_module


_logger = logging.getLogger(__name__)


class HelpdeskTicket(models.Model):

    _name = "helpdesk.ticket"

    _description = "Helpdesk Ticket"

    _rec_name = "number"

    _rec_names_search = ["number", "name"]

    _order = "create_date desc, id desc"

    _mail_post_access = "read"

    _inherit = [

        "mail.thread.cc",

        "mail.activity.mixin",

        "portal.mixin",

        "mail.tracking.duration.mixin",

        "rating.mixin",

    ]

    _track_duration_field = "stage_id"

    def init(self):
        super().init()
        # High-performance composite indexes for helpdesk_ticket and related tables
        # Indexes backing the columns used by the ticket record rules (see helpdesk_security.xml)
        queries = [
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_create_date_idx ON helpdesk_ticket (create_date);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_company_create_idx ON helpdesk_ticket (company_id, create_date);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_team_create_idx ON helpdesk_ticket (team_id, create_date);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_user_create_idx ON helpdesk_ticket (user_id, create_date);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_ou_create_idx ON helpdesk_ticket (operating_unit_id, create_date);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_last_stage_update_active_idx ON helpdesk_ticket (last_stage_update) WHERE (active IS TRUE);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_reviewed_at_idx ON helpdesk_ticket (reviewed_at) WHERE (reviewed_at IS NOT NULL);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_reopened_idx ON helpdesk_ticket (id) WHERE (is_reopened IS TRUE);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_audit_approved_idx ON helpdesk_ticket (id) WHERE (is_audit_approved IS TRUE);",
            "CREATE INDEX IF NOT EXISTS helpdesk_rating_report_idx ON rating_rating (res_id, write_date) WHERE res_model = 'helpdesk.ticket' AND consumed IS TRUE;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_channel_id_idx ON helpdesk_ticket (channel_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_category_id_idx ON helpdesk_ticket (category_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_customer_status_idx ON helpdesk_ticket (customer_status);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_customer_type_idx ON helpdesk_ticket (customer_type);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_account_branch_id_idx ON helpdesk_ticket (account_branch_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_cbs_lookup_status_idx ON helpdesk_ticket (cbs_lookup_status);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_branch_operating_unit_id_idx ON helpdesk_ticket (branch_operating_unit_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_district_operating_unit_id_idx ON helpdesk_ticket (district_operating_unit_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_grandparent_operating_unit_id_idx ON helpdesk_ticket (grandparent_operating_unit_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_original_operating_unit_id_idx ON helpdesk_ticket (original_operating_unit_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_internal_unit_id_idx ON helpdesk_ticket (internal_unit_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_ola_id_idx ON helpdesk_ticket (ola_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_ola_status_idx ON helpdesk_ticket (ola_status);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_sla_status_idx ON helpdesk_ticket (sla_status);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_kb_article_id_idx ON helpdesk_ticket (kb_article_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_channel_type_idx ON helpdesk_ticket (channel_type);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_case_type_idx ON helpdesk_ticket (case_type);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_customer_rating_idx ON helpdesk_ticket (customer_rating);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_escalation_journey_idx ON helpdesk_ticket (escalation_journey);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_pending_date_idx ON helpdesk_ticket (pending_date);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_is_under_review_idx ON helpdesk_ticket (is_under_review) WHERE is_under_review IS TRUE;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_is_nbe_complaint_idx ON helpdesk_ticket (is_nbe_complaint) WHERE is_nbe_complaint IS TRUE;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_resolved_by_idx ON helpdesk_ticket (resolved_by_id) WHERE resolved_by_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_review_submitted_by_idx ON helpdesk_ticket (review_submitted_by_id) WHERE review_submitted_by_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_reviewed_by_idx ON helpdesk_ticket (reviewed_by_id) WHERE reviewed_by_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_esc_hist_by_user_idx ON helpdesk_ticket_escalation_history (escalated_by_user_id) WHERE escalated_by_user_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_esc_hist_prev_user_idx ON helpdesk_ticket_escalation_history (previous_user_id) WHERE previous_user_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_esc_hist_new_user_idx ON helpdesk_ticket_escalation_history (new_user_id) WHERE new_user_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_esc_hist_cur_ou_idx ON helpdesk_ticket_escalation_history (current_operating_unit_id) WHERE current_operating_unit_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_service_ssp_idx ON helpdesk_service (sub_service_provider_id) WHERE sub_service_provider_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_directorate_ou_idx ON helpdesk_ticket (directorate_operating_unit_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_executive_ou_idx ON helpdesk_ticket (executive_operating_unit_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_ou_user_idx ON helpdesk_ticket (operating_unit_id, user_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_ou_stage_idx ON helpdesk_ticket (operating_unit_id, stage_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_parent_ou_stage_idx ON helpdesk_ticket (parent_operating_unit_id, stage_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_dir_ou_stage_idx ON helpdesk_ticket (directorate_operating_unit_id, stage_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_exec_ou_stage_idx ON helpdesk_ticket (executive_operating_unit_id, stage_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_esc_stage_idx ON helpdesk_ticket (is_escalated, stage_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_user_stage_idx ON helpdesk_ticket (user_id, stage_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_create_uid_stage_idx ON helpdesk_ticket (create_uid, stage_id);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_active_create_id_desc_idx ON helpdesk_ticket (create_date DESC, id DESC) WHERE active IS TRUE;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_active_stage_team_idx ON helpdesk_ticket (stage_id, team_id, user_id) WHERE active IS TRUE;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_active_company_idx ON helpdesk_ticket (company_id, stage_id) WHERE active IS TRUE;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_write_date_idx ON helpdesk_ticket (write_date DESC);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_closed_date_idx ON helpdesk_ticket (closed_date) WHERE closed_date IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_service_active_idx ON helpdesk_ticket (service_id) WHERE active IS TRUE;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_coach_active_idx ON helpdesk_ticket (sub_service_provider_coach_id) WHERE sub_service_provider_coach_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_stage_closed_idx ON helpdesk_ticket_stage (closed);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ticket_stage_seq_idx ON helpdesk_ticket_stage (sequence);",
            "CREATE INDEX IF NOT EXISTS operating_unit_parent_active_idx ON operating_unit (parent_unit, active);",
            "CREATE INDEX IF NOT EXISTS helpdesk_esc_hist_ticket_dt_idx ON helpdesk_ticket_escalation_history (ticket_id, escalation_datetime DESC);",
            "CREATE INDEX IF NOT EXISTS helpdesk_esc_popup_user_ack_idx ON helpdesk_ticket_escalation_popup (user_id, is_acknowledged);",
            "CREATE INDEX IF NOT EXISTS helpdesk_esc_popup_pending_idx ON helpdesk_ticket_escalation_popup (user_id, escalation_date DESC, id DESC) WHERE is_acknowledged IS NOT TRUE;",
            "CREATE INDEX IF NOT EXISTS helpdesk_service_ou_active_idx ON helpdesk_service (operating_unit_id, active);",
            "CREATE INDEX IF NOT EXISTS helpdesk_ola_svc_ou_active_idx ON helpdesk_ola (service_id, operating_unit_id, active);",
            "CREATE INDEX IF NOT EXISTS helpdesk_team_ou_idx ON helpdesk_ticket_team (operating_unit_id) WHERE operating_unit_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS hr_employee_user_active_idx ON hr_employee (user_id) WHERE active IS TRUE AND user_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS hr_employee_coach_active_idx ON hr_employee (coach_id) WHERE active IS TRUE AND coach_id IS NOT NULL;",
            "CREATE INDEX IF NOT EXISTS hr_employee_parent_active_idx ON hr_employee (parent_id) WHERE active IS TRUE AND parent_id IS NOT NULL;",
        ]
        try:
            self.env.cr.execute(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name IN ('res_users', 'hr_employee', 'helpdesk_ticket', 'operating_unit', "
                "'helpdesk_service', 'helpdesk_sla', 'helpdesk_ola')"
            )
            existing_cols = set(self.env.cr.fetchall())
            for table, column in (
                ("hr_employee", "work_email"), ("hr_employee", "operating_unit_id"),
                ("res_users", "helpdesk_role"), ("operating_unit", "manager_id"),
                ("helpdesk_service", "sub_service_provider_id"),
                ("helpdesk_sla", "sub_service_provider_coach_id"),
                ("helpdesk_ola", "sub_service_provider_coach_id"),
            ):
                if (table, column) in existing_cols:
                    queries.append(f"CREATE INDEX IF NOT EXISTS {table}_{column}_hd_idx ON {table} ({column});")
            if ("res_users", "default_operating_unit_id") in existing_cols:
                queries.append(
                    "CREATE INDEX IF NOT EXISTS res_users_default_ou_idx "
                    "ON res_users (default_operating_unit_id) WHERE default_operating_unit_id IS NOT NULL;"
                )
            if ("hr_employee", "default_operating_unit_id") in existing_cols:
                queries.append(
                    "CREATE INDEX IF NOT EXISTS hr_employee_def_ou_active_idx "
                    "ON hr_employee (default_operating_unit_id) WHERE active IS TRUE AND default_operating_unit_id IS NOT NULL;"
                )
            if ("helpdesk_ticket", "closed") in existing_cols:
                queries.extend([
                    "CREATE INDEX IF NOT EXISTS helpdesk_ticket_open_stage_team_idx "
                    "ON helpdesk_ticket (stage_id, team_id, user_id) WHERE active IS TRUE AND (closed IS NOT TRUE);",
                    "CREATE INDEX IF NOT EXISTS helpdesk_ticket_closed_company_idx "
                    "ON helpdesk_ticket (closed, company_id) WHERE active IS TRUE;",
                ])
            if ("helpdesk_ticket", "service_sub_service_provider_id") in existing_cols:
                queries.append(
                    "CREATE INDEX IF NOT EXISTS helpdesk_ticket_svc_ssp_idx "
                    "ON helpdesk_ticket (service_sub_service_provider_id) "
                    "WHERE service_sub_service_provider_id IS NOT NULL;"
                )
        except Exception as exc:
            _logger.debug("Skipped optional column index inspection: %s", exc)
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
                if self.env.cr.fetchone():
                    queries.extend([
                        "CREATE INDEX IF NOT EXISTS helpdesk_ticket_number_trgm_idx ON helpdesk_ticket USING gin (number gin_trgm_ops);",
                        "CREATE INDEX IF NOT EXISTS helpdesk_ticket_name_trgm_idx ON helpdesk_ticket USING gin (name gin_trgm_ops);",
                        "CREATE INDEX IF NOT EXISTS helpdesk_ticket_account_number_trgm_idx ON helpdesk_ticket USING gin (account_number gin_trgm_ops);",
                        "CREATE INDEX IF NOT EXISTS helpdesk_ticket_cif_number_trgm_idx ON helpdesk_ticket USING gin (cif_number gin_trgm_ops);",
                        "CREATE INDEX IF NOT EXISTS helpdesk_ticket_fayda_number_trgm_idx ON helpdesk_ticket USING gin (fayda_number gin_trgm_ops);",
                        "CREATE INDEX IF NOT EXISTS helpdesk_ticket_customer_name_trgm_idx ON helpdesk_ticket USING gin (customer_name gin_trgm_ops);",
                        "CREATE INDEX IF NOT EXISTS helpdesk_ticket_partner_phone_trgm_idx ON helpdesk_ticket USING gin (partner_phone gin_trgm_ops);",
                        "CREATE INDEX IF NOT EXISTS helpdesk_ticket_partner_phone_secondary_trgm_idx ON helpdesk_ticket USING gin (partner_phone_secondary gin_trgm_ops);",
                    ])
        except Exception as exc:
            _logger.debug("Skipped pg_trgm index check: %s", exc)
        existing_indexes = set()
        try:
            self.env.cr.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
            )
            existing_indexes = {row[0] for row in self.env.cr.fetchall()}
        except Exception as exc:
            _logger.debug("Skipped pg_indexes check: %s", exc)

        pending_queries = []
        pending_tables = set()
        for q in queries:
            m = re.search(r"CREATE\s+INDEX\s+IF\s+NOT\s+EXISTS\s+(\S+)\s+ON\s+(\S+)", q, re.I)
            if m:
                idx_name, tbl_name = m.group(1), m.group(2).strip('"')
                if idx_name in existing_indexes:
                    continue
                pending_queries.append((idx_name, tbl_name, q))
                pending_tables.add(tbl_name)
            else:
                pending_queries.append((None, None, q))

        locked_tables = set()
        if pending_tables:
            try:
                self.env.cr.execute(
                    """
                    SELECT DISTINCT c.relname
                    FROM pg_locks l
                    JOIN pg_class c ON c.oid = l.relation
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relname = ANY(%s)
                      AND l.pid <> pg_backend_pid()
                      AND l.mode IN (
                          'RowExclusiveLock',
                          'ShareUpdateExclusiveLock',
                          'ShareRowExclusiveLock',
                          'ExclusiveLock',
                          'AccessExclusiveLock'
                      )
                    """,
                    (list(pending_tables),),
                )
                locked_tables = {row[0] for row in self.env.cr.fetchall()}
            except Exception as exc:
                _logger.debug("Skipped pg_locks check: %s", exc)

        if pending_queries:
            try:
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('bunna_helpdesk_init_indexes'))")
                    if self.env.cr.fetchone()[0]:
                        for idx_name, tbl_name, q in pending_queries:
                            if tbl_name and tbl_name in locked_tables:
                                _logger.debug("Deferred index creation %s on busy table %s", idx_name, tbl_name)
                                continue
                            try:
                                with self.env.cr.savepoint(flush=False):
                                    self.env.cr.execute("SET LOCAL lock_timeout = '3s';")
                                    self.env.cr.execute(q)
                            except Exception as exc:
                                if tbl_name and "lock timeout" in str(exc).lower():
                                    locked_tables.add(tbl_name)
                                _logger.debug("Skipped index creation (%s): %s", q, exc)
            except Exception as exc:
                _logger.debug("Skipped helpdesk index batch: %s", exc)

    def _register_hook(self):
        super()._register_hook()
        self._cleanup_dangling_public_employee_refs()

    @api.model
    def _cleanup_dangling_public_employee_refs(self):
        """Clear dangling employee references ONLY when the base hr.employee row no longer exists.

        Previously this checked ``hr_employee_public`` (a SQL view inner-joining ``hr_version``),
        which silently nulled out saved Sub-Service Providers on ``helpdesk_service`` whenever an
        employee lacked ``current_version_id`` or the view was being rebuilt.
        """
        cleanup_specs = [
            ("helpdesk_service", "sub_service_provider_id"),
            ("helpdesk_service_sub_category", "sub_service_provider_id"),
            ("helpdesk_ola", "sub_service_provider_coach_id"),
            ("helpdesk_ticket", "sub_service_provider_coach_id"),
            ("helpdesk_ticket", "service_sub_service_provider_id"),
        ]
        cr = self.env.cr
        try:
            with cr.savepoint(flush=False):
                cr.execute("SELECT to_regclass('hr_employee') IS NOT NULL")
                if not cr.fetchone()[0]:
                    return
                cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('bunna_helpdesk_cleanup_emp_refs'))")
                if not cr.fetchone()[0]:
                    return
                for tbl_name, col_name in cleanup_specs:
                    try:
                        with cr.savepoint(flush=False):
                            cr.execute(
                                f"SELECT 1 FROM {tbl_name} "
                                f"WHERE {col_name} IS NOT NULL "
                                f"AND NOT EXISTS (SELECT 1 FROM hr_employee e WHERE e.id = {tbl_name}.{col_name}) "
                                f"LIMIT 1;"
                            )
                            if cr.fetchone():
                                cr.execute("SET LOCAL lock_timeout = '3s';")
                                cr.execute(
                                    f"UPDATE {tbl_name} SET {col_name} = NULL "
                                    f"WHERE {col_name} IS NOT NULL "
                                    f"AND NOT EXISTS (SELECT 1 FROM hr_employee e WHERE e.id = {tbl_name}.{col_name});"
                                )
                    except Exception:
                        pass
        except Exception:
            pass

    # ── Compute helpers ───────────────────────────────────────────────────────

    @api.depends("team_id")

    def _compute_stage_id(self):

        for ticket in self:

            # Stage selection is internal routing metadata. A frontline user
            # can create a ticket for a private team that is intentionally
            # hidden by team visibility rules, so read its stages as sudo.
            ticket.stage_id = ticket.sudo().team_id._get_applicable_stages()[:1]

    @api.depends("user_id")

    def _compute_team_id(self):

        for ticket in self:

            if not ticket.team_id and ticket.user_id.helpdesk_team_ids:

                ticket.team_id = ticket.user_id.helpdesk_team_ids[0]

    @api.depends("user_id", "user_id.is_on_leave", "user_id.leave_status_text")

    def _compute_user_is_on_leave(self):

        for ticket in self:

            if ticket.user_id and getattr(ticket.user_id, "is_on_leave", False):

                ticket.user_is_on_leave = True

                ticket.user_leave_status = ticket.user_id.leave_status_text or _("On Leave")

            else:

                ticket.user_is_on_leave = False

                ticket.user_leave_status = False

    def _search_user_is_on_leave(self, operator, value):

        users_on_leave = self.env["res.users"].sudo().search([("is_on_leave", "=", True)])

        is_true = (operator in ("=", "==") and value) or (operator in ("!=", "<>") and not value)

        if is_true:

            return [("user_id", "in", users_on_leave.ids)]

        else:

            return ["|", ("user_id", "=", False), ("user_id", "not in", users_on_leave.ids)]

    @api.depends("user_id", "escalated_to_user_id", "escalated_to_level_3_user_id")

    def _compute_is_assigned_to_me(self):

        uid = self.env.uid

        for ticket in self:

            ticket.is_assigned_to_me = bool(

                (ticket.user_id and ticket.user_id.id == uid)

                or (ticket.escalated_to_user_id and ticket.escalated_to_user_id.id == uid)

                or (ticket.escalated_to_level_3_user_id and ticket.escalated_to_level_3_user_id.id == uid)

            )

    def _search_is_assigned_to_me(self, operator, value):

        uid = self.env.uid

        is_true = (operator in ("=", "==") and value) or (operator in ("!=", "<>") and not value)

        my_domain = ["|", "|", ("user_id", "=", uid), ("escalated_to_user_id", "=", uid), ("escalated_to_level_3_user_id", "=", uid)]

        if is_true:

            return my_domain

        else:

            return ["!", "&", "&", ("user_id", "=", uid), ("escalated_to_user_id", "=", uid), ("escalated_to_level_3_user_id", "=", uid)]

    def _compute_is_coached_ticket(self):
        domain = self.env.user._get_coached_ticket_domain()
        matched = set(self.sudo().search([("id", "in", self.ids)] + domain).ids)
        for ticket in self:
            ticket.is_coached_ticket = ticket.id in matched

    def _search_is_coached_ticket(self, operator, value):
        if operator in ("in", "not in"):
            vals = set(value)
            wants_true = True in vals if operator == "in" else False in vals
            wants_false = False in vals if operator == "in" else True in vals
        else:
            wants_true = (operator == "=") == bool(value)
            wants_false = not wants_true
        if wants_true and wants_false:
            return []
        if not (wants_true or wants_false):
            return [("id", "=", 0)]
        domain = fields.Domain(self.env.user._get_coached_ticket_domain())
        return list(domain if wants_true else ~domain)

    def _compute_is_my_team_ticket(self):
        user = self.env.user
        child_ou_ids = set(user._get_my_team_child_ou_ids_cached())
        cc_bl_ids = set(user._get_contact_center_backline_user_ids_cached())
        for ticket in self:
            matched = False
            if child_ou_ids:
                ou_id = (
                    ticket.operating_unit_id.id if ticket.operating_unit_id
                    else (
                        ticket.team_id.operating_unit_id.id
                        if ticket.team_id and ticket.team_id.operating_unit_id else False
                    )
                )
                if ou_id in child_ou_ids:
                    if not (ticket.user_id and ticket.user_id.id in cc_bl_ids):
                        matched = True
            ticket.is_my_team_ticket = matched

    def _search_is_my_team_ticket(self, operator, value):
        if operator in ("in", "not in"):
            vals = set(value)
            if operator == "in":
                if True in vals and False in vals:
                    return []
                if not vals or (True not in vals and False not in vals):
                    return [("id", "=", 0)]
                is_true = True in vals
            else:
                if True in vals and False in vals:
                    return [("id", "=", 0)]
                if not vals or (True not in vals and False not in vals):
                    return []
                is_true = False in vals
        else:
            is_true = (operator in ("=", "==") and bool(value)) or (operator in ("!=", "<>") and not bool(value))

        my_dom = self.env.user._get_my_team_ticket_domain()
        if is_true:
            return my_dom
        if my_dom == [("id", "=", 0)]:
            return []
        return list(~fields.Domain(my_dom))

    @api.model

    def _read_group_stage_ids(self, stages, domain):

        """Show always the stages without team, or stages of the default/context team."""

        team_id = self.env.context.get("default_team_id")

        if not team_id:

            default_vals = self.default_get(["team_id"])

            team_id = default_vals.get("team_id") if isinstance(default_vals, dict) else False

        search_domain = ["|", ("id", "in", stages.ids), ("team_ids", "=", False)]

        if team_id:

            search_domain = ["|", ("team_ids", "=", team_id)] + search_domain

        stage_ids = stages.sudo()._search(search_domain, order=stages._order)

        return stages.browse(stage_ids)

    @api.depends("duplicate_ids")

    def _compute_duplicate_count(self):

        for record in self:

            record.duplicate_count = len(record.duplicate_ids)

    @api.depends("sla_status_ids.deadline", "sla_status_ids.status", "sla_status_ids.reached_datetime", "stage_id.closed", "stage_id.name", "closed", "ola_deadline", "ola_status")

    def _compute_sla_fields(self):

        now = fields.Datetime.now()

        for ticket in self:

            statuses = ticket.sla_status_ids

            deadlines = statuses.filtered("deadline").mapped("deadline")

            ticket.sla_deadline = min(deadlines) if deadlines else False

            stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""

            is_done_or_closed = ticket.closed or (ticket.stage_id and (ticket.stage_id.closed or any(w in stage_name for w in ("done", "resolved", "resolve", "solved", "closed", "close", "rejected", "reject", "cancelled", "cancel"))))

            sla_failed = False

            for s in statuses:

                if s.reached_datetime:

                    continue

                if s.status == "failed" or (s.deadline and now > s.deadline):

                    sla_failed = True

                    break

            # Also check if OLA deadline has passed on an open ticket

            ola_failed = False

            if ticket.ola_deadline and now > ticket.ola_deadline and not is_done_or_closed:

                ola_failed = True

            if sla_failed or ola_failed:

                ticket.sla_status = "failed"

            elif any(s.status == "in_progress" for s in statuses) or (ticket.ola_status == "in_progress" and not is_done_or_closed):

                ticket.sla_status = "reached" if is_done_or_closed else "in_progress"

            elif statuses or ticket.ola_status in ("reached", "failed"):

                ticket.sla_status = "reached"

            else:

                ticket.sla_status = "reached" if is_done_or_closed else "in_progress"

    # ── Core fields ───────────────────────────────────────────────────────────

    number = fields.Char(string="Ticket number", default="/", readonly=True, index=True)

    name = fields.Char(string="Title", default="/", required=False)

    description = fields.Html(required=False, sanitize_style=True)

    user_id = fields.Many2one(

        comodel_name="res.users",

        string="Assigned user",

        readonly=True,

        tracking=True,

        index=True,

        domain="[('share', '=', False)]",

    )

    user_is_on_leave = fields.Boolean(

        string="Assigned Agent on Leave",

        compute="_compute_user_is_on_leave",

        search="_search_user_is_on_leave",

        help="Indicates whether the assigned agent is currently on approved leave.",

    )

    user_leave_status = fields.Char(

        string="Agent Leave Status",

        compute="_compute_user_is_on_leave",

        help="Leave details and return date of the assigned agent.",

    )

    is_assigned_to_me = fields.Boolean(

        string="Assigned to Me",

        compute="_compute_is_assigned_to_me",

        search="_search_is_assigned_to_me",

        help="Indicates whether the ticket is assigned or escalated to the current user.",

    )

    is_coached_ticket = fields.Boolean(
        string="Coachee Tickets",
        compute="_compute_is_coached_ticket",
        search="_search_is_coached_ticket",
        help="The ticket belongs to an employee whose HR coach is the current user.",
    )

    is_my_team_ticket = fields.Boolean(

        string="My Team Tickets",

        compute="_compute_is_my_team_ticket",

        search="_search_is_my_team_ticket",

        help="The ticket belongs to a child division of the current user's HR operating unit.",

    )

    user_ids = fields.Many2many(

        comodel_name="res.users", related="team_id.user_ids", string="Users"

    )

    stage_id = fields.Many2one(

        comodel_name="helpdesk.ticket.stage",

        string="Stage",

        compute="_compute_stage_id",

        store=True,

        readonly=False,

        ondelete="restrict",
        tracking=True,

        group_expand="_read_group_stage_ids",

        copy=False,

        index=True,

        domain="['|',('team_ids', '=', team_id),('team_ids','=',False)]",

    )

    partner_id = fields.Many2one(comodel_name="res.partner", string="Contact", index=True)

    commercial_partner_id = fields.Many2one(

        string="Commercial Partner",

        store=True,

        related="partner_id.commercial_partner_id",

    )

    partner_name = fields.Char()

    customer_name = fields.Char(

        string="Customer Name",

        required=False,

        store=True,

        index=True,

        tracking=True,

        help="Full name of the customer (optional for API/automated creation; left empty if not provided).",

    )

    @api.model
    def _is_valid_customer_name(self, name, phone_candidates=()):
        """Return True when name is a real customer name (no digits, not phone-like or generic placeholder)."""
        s = str(name).strip() if name and not isinstance(name, bool) else ""
        if not s:
            return False
        s_low = s.lower()
        if s_low in ("customer", "api customer", "guest customer") or "bunna customer (" in s_low:
            return False
        if re.search(r"\d", s):
            return False
        s_digits = re.sub(r"[\s\-\.\(\)]", "", s)
        for p in phone_candidates or ():
            p_str = str(p).strip() if p and not isinstance(p, bool) else ""
            if p_str and (s == p_str or (s_digits and s_digits == re.sub(r"[\s\-\.\(\)]", "", p_str))):
                return False
        return True

    phone_number = fields.Char(

        string="Phone Number",

        compute="_compute_phone_number",

        inverse="_inverse_phone_number",

        search="_search_phone_number",

        help="Customer primary phone number (synced with partner_phone).",

    )

    customer_email = fields.Char(

        string="Customer Email",

        compute="_compute_customer_email",

        inverse="_inverse_customer_email",

        search="_search_customer_email",

        help="Customer email address (synced with partner_email).",

    )

    customer_inquires = fields.Text(

        string="Customer Inquiries",

        compute="_compute_customer_inquires",

        inverse="_inverse_customer_inquires",

        search="_search_customer_inquires",

        help="Customer inquiry details (synced with customer_request_details).",

    )

    @api.depends("partner_phone")

    def _compute_phone_number(self):

        for ticket in self:

            ticket.phone_number = ticket.partner_phone

    def _inverse_phone_number(self):

        for ticket in self:

            ticket.partner_phone = ticket.phone_number

    def _search_phone_number(self, operator, value):

        return [("partner_phone", operator, value)]

    @api.depends("partner_email")

    def _compute_customer_email(self):

        for ticket in self:

            ticket.customer_email = ticket.partner_email

    def _inverse_customer_email(self):

        for ticket in self:

            ticket.partner_email = ticket.customer_email

    def _search_customer_email(self, operator, value):

        return [("partner_email", operator, value)]

    @api.depends("customer_request_details", "description")

    def _compute_customer_inquires(self):

        for ticket in self:

            ticket.customer_inquires = ticket.customer_request_details or (tools.html2plaintext(ticket.description).strip() if ticket.description else False)

    def _inverse_customer_inquires(self):

        for ticket in self:

            ticket.customer_request_details = ticket.customer_inquires

            if not ticket.description and ticket.customer_inquires:

                ticket.description = f"<p>{ticket.customer_inquires}</p>"

    def _search_customer_inquires(self, operator, value):

        return [("customer_request_details", operator, value)]

    @api.onchange("customer_name")

    def _onchange_customer_name_sync(self):

        if self.customer_name:

            self.partner_name = self.customer_name

    partner_email = fields.Char(string="Email", index=True)

    last_stage_update = fields.Datetime(default=fields.Datetime.now, index=True)

    assigned_date = fields.Datetime(copy=False)

    closed_date = fields.Datetime(copy=False)

    closed = fields.Boolean(related="stage_id.closed", store=True, index=True)

    unattended = fields.Boolean(related="stage_id.unattended", store=True)

    is_reopened = fields.Boolean(

        string="Is Reopened",

        default=False,

        copy=False,

        tracking=True,

        help="Flag indicating if this ticket was reopened after closure.",

    )

    reopen_reason = fields.Text(

        string="Reopen Reason",

        copy=False,

        tracking=True,

        help="Reason provided when this ticket was reopened.",

    )

    is_under_review = fields.Boolean(

        string="Under Review",

        compute="_compute_is_under_review",

        store=True,

        tracking=True,

        help="Flag indicating ticket was resolved by Front-line and is awaiting Back-line audit.",

    )

    is_audit_approved = fields.Boolean(
        string="Audit Approved",
        default=False,
        copy=False,
        tracking=True,
        help="Flag indicating that Back-line audit has confirmed and approved the ticket resolution.",
    )

    resolved_by_id = fields.Many2one(
        "res.users",
        string="Resolved By (Agent)",
        copy=False,
        tracking=True,
        help="The front-line agent or specialist who officially resolved the ticket.",
    )

    review_submitted_by_id = fields.Many2one("res.users", string="Review Submitted By", copy=False)

    review_submitted_at = fields.Datetime(string="Review Submitted At", copy=False)

    reviewed_by_id = fields.Many2one("res.users", string="Audited By (Back-line)", copy=False, tracking=True)

    reviewed_at = fields.Datetime(string="Audit Date", copy=False)

    review_decision = fields.Selection(

        selection=[

            ("approved", "Approved & Marked as Resolved"),

            ("returned", "Returned to Front-Line for Correction"),

        ],

        string="Audit Decision",

        copy=False,

        tracking=True,

    )

    review_registration_feedback = fields.Text(

        string="Feedback on Case Registration",

        copy=False,

        tracking=True,

        help="Back-line feedback on customer info, service classification, and inquiry documentation.",

    )

    review_root_cause_feedback = fields.Text(

        string="Feedback on Root Cause",

        copy=False,

        tracking=True,

        help="Back-line feedback on the root cause identified by the front-line agent.",

    )

    review_resolution_feedback = fields.Text(

        string="Feedback on Resolution",

        copy=False,

        tracking=True,

        help="Back-line feedback on the resolution and explanation provided to the customer.",

    )

    review_comments = fields.Text(

        string="Back-Line Review Comments",

        copy=False,

        tracking=True,

        help="General audit comments and recommendations from the Back-line support team.",

    )

    can_confirm_frontline_resolve = fields.Boolean(
        string="Can Confirm & Resolve",
        compute="_compute_can_confirm_frontline_resolve",
        help="True only while the ticket is in Review stage after Back-line audit approval.",
    )

    @api.depends("stage_id", "stage_id.name", "is_audit_approved")
    def _compute_is_under_review(self):
        for ticket in self:
            stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""
            ticket.is_under_review = ("review" in stage_name) and not ticket.is_audit_approved

    @api.depends("is_audit_approved", "is_resolved", "closed", "is_rejected", "stage_id.name", "stage_id.closed")
    def _compute_can_confirm_frontline_resolve(self):
        for ticket in self:
            stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""
            ticket.can_confirm_frontline_resolve = bool(
                ticket.is_audit_approved
                and not ticket.is_resolved
                and not ticket.closed
                and not (ticket.stage_id and ticket.stage_id.closed)
                and not ticket.is_rejected
                and "review" in stage_name
            )

    def action_frontline_confirm_resolve(self):
        """
        Officially resolve the ticket after Back-line audit approval.
        Moves stage from Review to Resolved and records resolved_by_id.
        """
        self.ensure_one()
        self.ensure_one()
        self._check_escalation_action_allowed(_("confirm resolution on"))
        if not self.is_audit_approved and (self.stage_id and "review" in (self.stage_id.name or "").lower()):
            raise ValidationError(_("This ticket cannot be resolved yet. It is awaiting Back-line audit and approval."))

        resolved_stage = self.env["helpdesk.ticket.stage"].search(
            ["|", ("name", "=ilike", "Resolved"), ("name", "=ilike", "Resolve")], limit=1
        )
        if not resolved_stage:
            resolved_stage = self.env["helpdesk.ticket.stage"].search([("name", "=ilike", "Done")], limit=1)

        user = self.env.user
        resolver = self.review_submitted_by_id or user
        vals = {
            "is_resolved": True,
            "is_under_review": False,
            "resolved_by_id": resolver.id,
            "closed_date": fields.Datetime.now(),
        }
        if resolved_stage:
            vals["stage_id"] = resolved_stage.id

        if self.review_submitted_by_id:
            vals["user_id"] = self.review_submitted_by_id.id

        self.sudo().with_context(bypass_stage_guard=True, skip_ou_user_constraint=True).write(vals)

        auditor_name = self.reviewed_by_id.name if self.reviewed_by_id else "Back-Line"
        root_case = self.inquiry_summary or getattr(self, "root_case", None) or "N/A"
        resolution = self.resolution or self.agent_action_taken or "N/A"

        self.sudo().message_post(
            body=_(
                "<div><strong>🎉 Ticket Officially Resolved by Front-line Agent %s</strong><br/>"
                "• <strong>Resolved By:</strong> %s (Front-line)<br/>"
                "• <strong>Audit Verified &amp; Approved By:</strong> %s (Back-line)<br/>"
                "• <strong>Root Case:</strong> %s<br/>"
                "• <strong>Resolution:</strong> %s<br/>"
                "• <strong>Status:</strong> Case transitioned to <strong>Resolved</strong>.</div>"
            ) % (resolver.name, resolver.name, auditor_name, root_case, resolution),
            author_id=user.partner_id.id,
            subtype_xmlid="mail.mt_comment",
            body_is_html=True,
        )

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Ticket Resolved"),
                "message": _("Ticket %s has been successfully resolved.") % (self.number or self.name),
                "type": "success",
                "sticky": False,
            },
        }

    cancel_reason = fields.Text(

        string="Cancellation Reason",

        copy=False,

        tracking=True,

        help="Reason provided when this ticket was cancelled.",

    )

    is_closed_or_resolved = fields.Boolean(

        string="Is Closed, Done, Cancelled, or Rejected",

        compute="_compute_is_closed_or_resolved",

    )

    is_resolved = fields.Boolean(

        string="Is Resolved",

        compute="_compute_is_resolved",

        help="True specifically when the ticket is in the Resolved stage (not yet Closed).",

    )

    can_escalate = fields.Boolean(

        string="Can Escalate",

        compute="_compute_can_escalate",

        help="Controls visibility and eligibility to escalate this ticket without duplicates.",

    )

    is_auto_escalation_locked = fields.Boolean(

        string="Locked by Escalation",

        compute="_compute_is_auto_escalation_locked",

        help="True when this ticket has already been escalated to another assignee and actions are locked for the current user.",

    )

    is_rejected = fields.Boolean(

        string="Is Rejected",

        default=False,

        copy=False,

        index=True,

        tracking=True,

        help="Flag indicating if this ticket was rejected by Back Office or Manager.",

    )

    is_creator_viewing = fields.Boolean(

        string="Is Ticket Creator",

        compute="_compute_is_creator_viewing",

        help="True if the current user is the creator of this ticket.",

    )

    can_act_on_rejected = fields.Boolean(

        string="Can Act on Rejected Ticket",

        compute="_compute_can_act_on_rejected",

        help="True if the current user is the creator and ticket is rejected, allowing reassignment or escalation.",

    )

    can_accept_ticket = fields.Boolean(
        string="Can Accept Ticket",
        compute="_compute_can_accept_ticket",
        help="True when the current user may move this ticket from New to In Progress.",
    )

    rejection_reason = fields.Text(

        string="Rejection Reason",

        tracking=True,

        copy=False,

        help="Reason why this ticket was rejected by Back Office or Manager.",

    )

    closure_reason = fields.Char(

        string="Rejection / Cancellation Reason",

        compute="_compute_closure_reason",

        store=True,

        help="Unified reason for ticket cancellation or rejection.",

    )

    @api.depends("rejection_reason", "cancel_reason", "is_rejected", "stage_id")

    def _compute_closure_reason(self):

        for ticket in self:

            ticket.closure_reason = ticket.rejection_reason or ticket.cancel_reason or False

    tag_ids = fields.Many2many(comodel_name="helpdesk.ticket.tag", string="Tags")

    company_id = fields.Many2one(

        comodel_name="res.company",

        string="Company",

        required=False,

        index=True,

        default=lambda self: self.env.company,

    )

    channel_id = fields.Many2one(

        comodel_name="helpdesk.ticket.channel",

        string="Channel",

        help="Channel indicates where the source of a ticket"

        "comes from (it could be a phone call, an email...)",

    )

    category_id = fields.Many2one(

        comodel_name="helpdesk.ticket.category",

        string="Category",

    )

    team_id = fields.Many2one(

        comodel_name="helpdesk.ticket.team",

        string="Responsible Operating Unit",

        index=True,

        compute="_compute_team_id",

        store=True,

        readonly=False,

    )

    priority = fields.Selection(

        selection=[

            ("0", "Low"),

            ("1", "Medium"),

            ("2", "High"),

            ("3", "Critical"),

        ],

        default="1",

        index=True,

    )

    attachment_ids = fields.One2many(

        comodel_name="ir.attachment",

        inverse_name="res_id",

        domain=[("res_model", "=", "helpdesk.ticket")],

        string="Media Attachments",

    )

    color = fields.Integer(string="Color Index")

    kanban_state = fields.Selection(

        selection=[

            ("normal", "Default"),

            ("done", "Ready for next stage"),

            ("blocked", "Blocked"),

        ],

    )

    sequence = fields.Integer(

        index=True,

        default=10,

        help="Gives the sequence order when displaying a list of tickets.",

    )

    active = fields.Boolean(default=True, index=True)

    # ── Duplicate tracking ────────────────────────────────────────────────────

    duplicate_id = fields.Many2one(

        "helpdesk.ticket", string="Duplicate of", tracking=True, copy=False

    )

    duplicate_ids = fields.One2many(

        "helpdesk.ticket", "duplicate_id", string="Duplicate tickets"

    )

    duplicate_count = fields.Integer(compute="_compute_duplicate_count")

    duplicate_tracking_enabled = fields.Boolean(

        related="company_id.helpdesk_mgmt_duplicate_tracking"

    )

    # ── Bunna Bank Customer Profile & Core Banking (CBS) Fields ──────────────

    customer_status = fields.Selection(

        selection=[

            ("existing", "Existing Customer"),

            ("new", "New Customer / Prospect"),

        ],

        string="Customer Status",

        default=False,

        tracking=True,

    )

    customer_type = fields.Selection(

        selection=[

            ("internal", "Internal Staff"),

            ("external", "External Customer"),

        ],

        string="Customer Type",

        default=False,

        tracking=True,

    )

    customer_type_id = fields.Many2one(

        comodel_name="helpdesk.ticket.customer.type",

        string="Customer Classification",

        index=True,

        tracking=True,

    )

    internal_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Originating Branch / Work Unit",

        help="Branch or Head Office work unit that submitted or reported this request.",

    )

    account_number = fields.Char(string="Account Number", tracking=True, index=True)

    cif_number = fields.Char(string="CIF Number", tracking=True, index=True)

    fayda_number = fields.Char(string="Fayda / National ID", tracking=True, index=True)

    partner_phone = fields.Char(string="Phone / Mobile", tracking=True, index=True)

    partner_phone_secondary = fields.Char(

        string="Caller Phone",

        tracking=True,

        help="Secondary or alternative telephone number for customer contact.",

    )

    account_type = fields.Char(string="Account Type / Product")

    account_status = fields.Selection(

        selection=[

            ("active", "Active"),

            ("dormant", "Dormant"),

            ("frozen", "Frozen / Inactive"),

            ("closed", "Closed"),

        ],

        string="Account Status",

        tracking=True,

    )

    account_branch_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Managing Branch / SOL",

        help="Core Banking home branch (SOL) where the customer's account is maintained.",

    )

    cbs_lookup_status = fields.Selection(

        selection=[

            ("verified", "Verified CBS Customer"),

            ("not_found", "Unverified / New Prospect"),

            ("pending", "Not Queried"),

        ],

        string="CBS Verification Status",

        default="pending",
    )

    cbs_searched = fields.Boolean(
        string="Finacle CBS Searched",
        default=False,
        tracking=True,
        copy=False,
        help="Indicates whether the Finacle CBS lookup search button has been clicked.",
    )

    customer_segment = fields.Selection(

        selection=[

            ("retail", "Retail Banking"),

            ("sme", "SME / Commercial"),

            ("corporate", "Corporate"),

            ("vip", "VIP / High Net Worth"),

            ("youth", "Youth / Student"),

            ("staff", "Bunna Bank Staff"),

        ],

        string="Customer Segment",

        tracking=True,

    )

    preferred_language = fields.Selection(

        selection=[

            ("amharic", "Amharic"),

            ("english", "English"),

            ("afan_oromo", "Afan Oromo"),

            ("tigrigna", "Tigrigna"),

            ("somali", "Somali"),

        ],

        string="Communication Language",

        tracking=True,

    )

    customer_age = fields.Integer(string="Age", tracking=True)

    customer_district = fields.Char(string="District Name", tracking=True)

    account_branch_name = fields.Char(string="Branch Name", tracking=True)

    customer_type_name = fields.Char(string="Customer Type Name", tracking=True)

    sol_id = fields.Char(string="SOL ID", tracking=True)

    acct_opn_date = fields.Date(string="Account Opening Date", tracking=True)

    mode_of_oper_code = fields.Char(string="Mode of Operation", tracking=True)

    account_ownership = fields.Char(string="Account Ownership", tracking=True)

    # ── 3-Tier Product & Service Catalogue ────────────────────────────────────

    service_family_id = fields.Many2one(

        comodel_name="helpdesk.service.family",

        string="Service Family",

        tracking=True,

        index=True,

    )

    service_id = fields.Many2one(

        comodel_name="helpdesk.service",

        string="Service",

        tracking=True,

        index=True,

    )

    service_sub_category_id = fields.Many2one(

        comodel_name="helpdesk.service.sub.category",

        string="Sub Service",

        domain="[('service_id', '=', service_id)] if service_id else []",

        tracking=True,

        index=True,

    )

    parent_operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Parent Service Provider",

        store=True,

        readonly=False,

        tracking=True,

        index=True,

        help="Parent Operating Unit above the selected Service Provider (e.g. Retail Operation above South District).",

    )

    operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Service Provider",

        tracking=True,

        index=True,

        help="Bank work unit or directorate providing this service and resolving this ticket.",

    )

    eligible_sub_service_provider_coach_ids = fields.Many2many(
        comodel_name="hr.employee.public",
        string="Eligible Sub-Service Providers",
        compute="_compute_eligible_sub_service_provider_coach_ids",
        compute_sudo=True,
        help="Coach employees listed in the Divisions tab of the selected Service Provider Operating Unit.",
    )

    sub_service_provider_coach_id = fields.Many2one(
        comodel_name="hr.employee.public",
        string="Sub-Service Provider",
        context={"show_sub_service_provider_position": True},
        tracking=True,
        index=True,
        help="Division Coach employee serving as Sub-Service Provider for this ticket's Operating Unit.",
    )
    service_sub_service_provider_id = fields.Many2one(
        comodel_name="hr.employee.public",
        string="Service Sub-Service Provider",
        related="service_id.sub_service_provider_id",
        store=True,
        index=True,
        compute_sudo=True,
        readonly=True,
        help="Denormalized Sub-Service Provider from the selected Service for fast ticket access checks.",
    )

    branch_operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Branch / Base Work Unit",

        compute="_compute_parent_operating_units",

        store=True,

        readonly=False,

        help="Branch or base work unit level.",

    )

    district_operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="District Office / Division",

        compute="_compute_parent_operating_units",

        store=True,

        readonly=False,

        help="District office or operational division level.",

    )

    directorate_operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Directorate / Head Office Unit",

        compute="_compute_parent_operating_units",

        store=True,
        index=True,
        readonly=False,
        help="Directorate or Head Office department level.",
    )

    executive_operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Executive Management / CEO Office",
        compute="_compute_parent_operating_units",
        store=True,
        index=True,
        readonly=False,
        help="Top-level executive office / CEO Office level.",

    )

    grandparent_operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Top / Executive Unit (CEO Office)",

        compute="_compute_parent_operating_units",

        store=True,

        readonly=False,

        help="Top-level parent operating unit up to CEO Office.",

    )

    parent_operating_unit_ids = fields.Many2many(

        comodel_name="operating.unit",

        relation="helpdesk_ticket_parent_operating_unit_rel",

        column1="ticket_id",

        column2="operating_unit_id",

        string="All Parent Operating Units",

        compute="_compute_parent_operating_units",

        store=True,

        help="All ancestral parent operating units up to CEO.",

    )

    operating_unit_hierarchy = fields.Char(

        string="Operating Unit Chain (to CEO)",

        compute="_compute_parent_operating_units",

        store=True,

        help="Complete hierarchical organizational path up to CEO.",

    )

    operating_unit_user_ids = fields.Many2many(

        comodel_name="res.users",

        string="Operating Unit Members",

        compute="_compute_operating_unit_user_ids",

        help="All eligible users belonging to the selected Operating Unit / Directorate.",

    )

    user_helpdesk_role = fields.Selection(

        related="user_id.helpdesk_role",

        string="Assignee Role / Specialization",

        readonly=True,

    )

    service_sop = fields.Html(

        string="Resolution SOP",

        compute="_compute_service_sop",

        readonly=True,

    )

    @api.depends("service_sub_category_id.resolution_sop", "kb_article_id.content")

    def _compute_service_sop(self):

        for ticket in self:

            ticket.service_sop = (

                (ticket.service_sub_category_id and ticket.service_sub_category_id.resolution_sop)

                or (ticket.kb_article_id and ticket.kb_article_id.content)

                or False

            )

    # ── Team Operation / Dedicated Case List ──────────────────────────────────

    operation_id = fields.Many2one(

        comodel_name="helpdesk.team.operation",

        string="Operation / Case",

        domain="[('team_id', '=', team_id)] if team_id else []",

        tracking=True,

        index=True,

        help="Select the specific operation or case. The ticket will automatically be routed to the team owning this operation.",

    )

    # ── Case Type & Multi-Channel ─────────────────────────────────────────────

    case_type_id = fields.Many2one(

        comodel_name="helpdesk.ticket.case.type",

        string="Case Type",

        index=True,

        tracking=True,

    )

    case_type = fields.Char(

        string="Case Type Code",

        compute="_compute_case_type",

        inverse="_inverse_case_type",

        store=True,

    )

    channel_type = fields.Selection(

        selection=[

            ("api", "REST API / External Integration"),

            ("phone", "Phone Call / IVR (Contact Center)"),

            ("email", "Email (CC Helpdesk)"),

            ("tidio_chat", "Tidio Website Chat"),

            ("web_portal", "Customer Web Portal"),

            ("telegram", "Telegram Bot"),

            ("whatsapp", "WhatsApp"),

            ("instagram", "Instagram Direct / Comments"),

            ("facebook", "Facebook Messenger / Page"),

            ("chatbot", "AI Chatbot / Live Chat"),

            ("mobile_banking", "Mobile Banking App"),

            ("branch_walkin", "Branch Walk-in"),

            ("sms", "SMS / USSD"),

            ("other", "Other Channels"),

        ],

        string="Communication Channel",

        default="phone",

        required=True,

        tracking=True,

    )

    social_chat_id = fields.Char(

        string="Social Chat / Phone ID",

        index=True,

        help="Telegram Chat ID or WhatsApp Phone Number from which this ticket originated.",

    )

    social_message_id = fields.Char(

        string="Originating Social Message ID",

        help="Telegram or WhatsApp incoming message identifier.",

    )

    contact_center_agent_ids = fields.Many2many(

        comodel_name="hr.employee.public",

        string="Eligible Contact Center Agents",

        compute="_compute_contact_center_agent_ids",

        compute_sudo=True,

        help="All employees belonging to Contact Center Operating Unit.",

    )

    contact_center_agent_id = fields.Many2one(

        comodel_name="hr.employee.public",

        string="Contact Center Agent",

        index=True,

        default=lambda self: self._default_contact_center_agent_id(),

        tracking=True,

        help="Contact Center agent / employee who received or registered this customer inquiry.",

    )

    @api.depends_context("uid")
    @api.depends("create_uid", "company_id")
    def _compute_contact_center_agent_ids(self):
        """Cached wrapper for single-creator batches; multi-creator batches compute in one pass."""
        if not self:
            return
        by_creator = {}
        for ticket in self:
            cid = (ticket.create_uid.id if ticket.create_uid else 0) or self.env.uid
            by_creator.setdefault(cid, self.browse())
            by_creator[cid] |= ticket
        if len(by_creator) > 1:
            self._compute_contact_center_agent_ids_uncached()
            return
        for cid, tickets in by_creator.items():
            ids = self._get_cached_contact_center_agent_ids(cid, self.env.uid)
            for ticket in tickets:
                ticket.contact_center_agent_ids = [(6, 0, list(ids))]

    @api.model
    @tools.ormcache("creator_id", "uid")
    def _get_cached_contact_center_agent_ids(self, creator_id, uid):
        rec = self.new({"create_uid": creator_id})
        rec._compute_contact_center_agent_ids_uncached()
        return tuple(rec.contact_center_agent_ids.ids)

    def _compute_contact_center_agent_ids_uncached(self):
        """Filter Contact Center Agents strictly to employees belonging to the SAME
        operating unit(s) as the ticket creator, and ALWAYS including the creator's employee.
        """
        if not self:
            return
        Emp = self.env["hr.employee"].sudo()
        EmpPub = self.env["hr.employee.public"].sudo()
        ResUsers = self.env["res.users"].sudo()

        creator_by_ticket = {}
        creators_map = {}
        for ticket in self:
            creator = ticket.create_uid or self.env.user
            creator_by_ticket[ticket] = creator
            if creator:
                creators_map[creator.id] = creator

        emp_by_uid = {}
        creator_ids = list(creators_map.keys())
        if creator_ids:
            for e in Emp.search([("user_id", "in", creator_ids)]):
                if e.user_id.id not in emp_by_uid:
                    emp_by_uid[e.user_id.id] = e
            missing = [u for uid, u in creators_map.items() if uid not in emp_by_uid]
            for u in missing:
                e = getattr(u.sudo(), "employee_id", False)
                if e:
                    emp_by_uid[u.id] = e
            missing = [u for uid, u in creators_map.items() if uid not in emp_by_uid and u.email]
            if missing:
                emp_by_email = {}
                for e in Emp.search([("work_email", "in", [u.email for u in missing])]):
                    if e.work_email and e.work_email not in emp_by_email:
                        emp_by_email[e.work_email] = e
                for u in missing:
                    if u.email in emp_by_email:
                        emp_by_uid[u.id] = emp_by_email[u.email]
            missing = [u for uid, u in creators_map.items() if uid not in emp_by_uid and u.name]
            if missing:
                emp_by_name = {}
                for e in Emp.search([("name", "in", [u.name for u in missing])]):
                    if e.name and e.name not in emp_by_name:
                        emp_by_name[e.name] = e
                for u in missing:
                    if u.name in emp_by_name:
                        emp_by_uid[u.id] = emp_by_name[u.name]

        creator_ou_ids_by_uid = {}
        all_ou_ids = set()
        has_empty_ou = False
        for uid, u in creators_map.items():
            ous = self.env["operating.unit"]
            if u.default_operating_unit_id:
                ous |= u.default_operating_unit_id
            if u.assigned_operating_unit_ids:
                ous |= u.assigned_operating_unit_ids
            c_emp = emp_by_uid.get(uid)
            if c_emp:
                if c_emp.default_operating_unit_id:
                    ous |= c_emp.default_operating_unit_id
                if c_emp.operating_unit_ids:
                    ous |= c_emp.operating_unit_ids
            active_ou_ids = tuple(sorted(ous.filtered(lambda o: o.active).ids))
            creator_ou_ids_by_uid[uid] = active_ou_ids
            if active_ou_ids:
                all_ou_ids.update(active_ou_ids)
            else:
                has_empty_ou = True

        fallback_cand_ids = []
        if has_empty_ou or not creators_map:
            cc_ous = self.env["operating.unit"].sudo().search([("name", "ilike", "contact center")])
            if cc_ous:
                fallback_cand_ids = Emp.search([
                    ("active", "=", True),
                    "|",
                    ("default_operating_unit_id", "in", cc_ous.ids),
                    ("operating_unit_ids", "in", cc_ous.ids),
                ]).ids
            else:
                fallback_cand_ids = Emp.search([("active", "=", True)], limit=50).ids

        emps_by_ou = {}
        emps_via_user_by_ou = {}
        if all_ou_ids:
            all_ou_list = sorted(all_ou_ids)
            emps_direct_all = Emp.search([
                ("active", "=", True),
                "|",
                ("default_operating_unit_id", "in", all_ou_list),
                ("operating_unit_ids", "in", all_ou_list),
            ])
            for e in emps_direct_all:
                if e.default_operating_unit_id and e.default_operating_unit_id.id in all_ou_ids:
                    emps_by_ou.setdefault(e.default_operating_unit_id.id, []).append(e.id)
                for oid in e.operating_unit_ids.ids:
                    if oid in all_ou_ids:
                        emps_by_ou.setdefault(oid, []).append(e.id)

            users_in_ou_all = ResUsers.search([
                ("active", "=", True),
                ("share", "=", False),
                "|",
                ("default_operating_unit_id", "in", all_ou_list),
                ("assigned_operating_unit_ids", "in", all_ou_list),
            ])
            if users_in_ou_all:
                emps_by_linked_uid = {}
                for e in Emp.search([("active", "=", True), ("user_id", "in", users_in_ou_all.ids)]):
                    emps_by_linked_uid.setdefault(e.user_id.id, []).append(e.id)
                for u in users_in_ou_all:
                    u_emp_ids = emps_by_linked_uid.get(u.id, [])
                    if not u_emp_ids:
                        continue
                    if u.default_operating_unit_id and u.default_operating_unit_id.id in all_ou_ids:
                        emps_via_user_by_ou.setdefault(u.default_operating_unit_id.id, []).extend(u_emp_ids)
                    for oid in u.assigned_operating_unit_ids.ids:
                        if oid in all_ou_ids:
                            emps_via_user_by_ou.setdefault(oid, []).extend(u_emp_ids)

        raw_by_creator_key = {}
        all_candidate_ids = []
        for creator in set(creator_by_ticket.values()):
            uid = creator.id if creator else 0
            c_emp = emp_by_uid.get(uid)
            ou_key = creator_ou_ids_by_uid.get(uid, ())
            cache_key = (ou_key, c_emp.id if c_emp else 0)
            if cache_key in raw_by_creator_key:
                continue
            if not ou_key:
                raw_ids = list(dict.fromkeys(fallback_cand_ids + ([c_emp.id] if c_emp else [])))
            else:
                merged = []
                for oid in ou_key:
                    merged.extend(emps_by_ou.get(oid, ()))
                    merged.extend(emps_via_user_by_ou.get(oid, ()))
                if c_emp:
                    merged.append(c_emp.id)
                raw_ids = list(dict.fromkeys(merged))
            raw_by_creator_key[cache_key] = raw_ids
            all_candidate_ids.extend(raw_ids)

        readable_set = set(Emp._filter_readable_public_employee_ids(all_candidate_ids))
        recs_by_key = {
            k: EmpPub.browse([cid for cid in ids_list if cid in readable_set])
            for k, ids_list in raw_by_creator_key.items()
        }
        for ticket, creator in creator_by_ticket.items():
            uid = creator.id if creator else 0
            c_emp = emp_by_uid.get(uid)
            ou_key = creator_ou_ids_by_uid.get(uid, ())
            ticket.contact_center_agent_ids = recs_by_key[(ou_key, c_emp.id if c_emp else 0)]

    @api.onchange("contact_center_agent_id")

    def _onchange_contact_center_agent_id(self):

        """Only auto-assign user on existing non-New tickets when user_id is unset and CC agent is in division."""

        if not self._origin or self._is_new_stage(self.stage_id):

            return

        cc_agent = self.sudo().contact_center_agent_id

        if cc_agent and cc_agent.user_id:

            if not self.user_id and self.operating_unit_id and cc_agent.user_id in self.operating_unit_user_ids:

                self.user_id = cc_agent.user_id

    @api.model

    def _default_contact_center_agent_id(self):

        """







        Default to the ticket creator's employee record.







        """

        uid = self.env.uid

        emp = self.env["hr.employee"].sudo().search([("user_id", "=", uid)], limit=1)

        if not emp:

            emp = getattr(self.env.user.sudo(), "employee_id", False)

        if not emp and self.env.user.email:

            emp = self.env["hr.employee"].sudo().search([("work_email", "=", self.env.user.email)], limit=1)

        if not emp:

            emp = self.env["hr.employee"].sudo().search([("name", "=", self.env.user.name)], limit=1)

        if emp:
            readable_ids = self.env["hr.employee"]._filter_readable_public_employee_ids([emp.id])
            return readable_ids[0] if readable_ids else False
        return False

    @api.constrains("customer_name")
    def _check_customer_name(self):
        """Ensure customer_name contains no digits."""
        for ticket in self:
            if ticket.customer_name and re.search(r"\d", str(ticket.customer_name)):
                raise ValidationError(_("Customer Name '%s' cannot contain numbers.") % ticket.customer_name)

    @api.onchange("customer_name")
    def _onchange_customer_name(self):
        """Strip numbers from customer_name and warn the user immediately."""
        if self.customer_name and re.search(r"\d", str(self.customer_name)):
            cleaned = re.sub(r"\d+", "", str(self.customer_name)).strip()
            self.customer_name = cleaned or False
            return {
                "warning": {
                    "title": _("Invalid Customer Name"),
                    "message": _("Customer Name cannot contain numbers."),
                }
            }

    @api.constrains("partner_phone", "partner_phone_secondary")

    def _check_phone_numbers(self):

        """Phone fields must contain only digits (or leading '+') and be 10 or 13 characters."""

        for ticket in self:

            for field_name, label in [

                ("partner_phone", _("Phone / Mobile")),

                ("partner_phone_secondary", _("Caller Phone")),

            ]:

                val = getattr(ticket, field_name, False)

                if val:

                    val_str = str(val).strip()

                    if not re.fullmatch(r"\+?\d+", val_str):

                        raise ValidationError(_(

                            "Invalid %s '%s'. Phone numbers cannot contain letters or special characters "

                            "(only digits 0-9 and an optional leading '+' are allowed)."

                        ) % (label, val))

                    if not self._is_valid_ticket_phone(val_str):

                        raise ValidationError(_(

                            "Invalid %s '%s'. The phone number field must accept only 10- or 13-digit numbers "

                            "(e.g., 10 digits: 0919166920 or 13 characters: +251919166920) "

                            "and prevent submission if the entered number does not meet either requirement."

                        ) % (label, val))

    @api.onchange("partner_phone", "partner_phone_secondary")

    def _onchange_phone_numbers(self):

        for field_name, label in [

            ("partner_phone", _("Phone / Mobile")),

            ("partner_phone_secondary", _("Caller Phone")),

        ]:

            val = getattr(self, field_name, False)

            if val:

                val_str = str(val).strip()

                if not re.fullmatch(r"\+?\d*", val_str):

                    lead_plus = val_str.startswith("+")

                    cleaned = ("+" if lead_plus else "") + re.sub(r"\D+", "", val_str)

                    setattr(self, field_name, cleaned or False)

                    return {

                        "warning": {

                            "title": _("Invalid Phone Number"),

                            "message": _(

                                "The %s cannot contain letters or special characters "

                                "(only digits 0-9 and an optional leading '+' are allowed)."

                            ) % label,

                        }

                    }

                # Only warn if the phone number is 10 or more characters and doesn't match standard patterns

                if len(val_str) >= 10 and not self._is_valid_ticket_phone(val_str):

                    return {

                        "warning": {

                            "title": _("Invalid Phone Number"),

                            "message": _(

                                "The %s must be either 10 digits (e.g. 0919166920) or 13 digits (e.g. +251919166920). "

                                "Entered value: '%s'"

                            ) % (label, val),

                        }

                    }

    @api.constrains("stage_id", "is_rejected", "rejection_reason")

    def _check_rejection_reason(self):

        for ticket in self:

            is_rejected_stage = bool(ticket.stage_id and "reject" in (ticket.stage_id.name or "").lower())

            if ticket.is_rejected or is_rejected_stage:

                if not ticket.rejection_reason or not ticket.rejection_reason.strip():

                    raise ValidationError(_(

                        "A Rejection Reason is required when rejecting a ticket. "

                        "Please use the 'Reject' button or provide a detailed rejection reason."

                    ))

    @api.constrains("contact_center_agent_id", "operating_unit_id")

    def _check_contact_center_agent_valid(self):

        """Prevent assigning a contact center agent outside the creator's operating unit."""

        if self.env.context.get("skip_ou_user_constraint"):

            return

        req_path = ""
        try:
            if http.request and getattr(http.request, "httprequest", None):
                req_path = http.request.httprequest.path or ""
        except RuntimeError:
            pass
        is_api_ctx = bool(self.env.context.get("bunna_third_party_api") or req_path.startswith("/json/2/"))

        for ticket in self:

            if not ticket.sudo().contact_center_agent_id:

                continue

            if ticket.channel_type in ("web_portal", "api") or is_api_ctx:

                continue

            creator = ticket.create_uid or self.env.user

            if ticket.sudo().contact_center_agent_id.user_id and ticket.sudo().contact_center_agent_id.user_id == creator:

                continue

            if (
                ticket.sudo().contact_center_agent_id.user_id
                and ticket.user_id
                and ticket.sudo().contact_center_agent_id.user_id == ticket.user_id
            ):

                continue

            eligible = ticket.sudo().with_context(uid=creator.id).contact_center_agent_ids

            if eligible and (ticket.sudo().contact_center_agent_id._origin not in eligible._origin and ticket.sudo().contact_center_agent_id.id not in eligible.ids):

                raise ValidationError(_(

                    "Contact Center Agent '%s' does not belong to the operating unit "

                    "of the ticket creator. Please select an eligible agent."

                ) % ticket.sudo().contact_center_agent_id.name)

    @api.model
    def _is_contact_center_assigned_user(self, user):
        if not user:
            return False
        role = getattr(user, "helpdesk_role", "") or ""
        if role:
            return role in (
                "contact_center_front_line",
                "contact_center_back_line",
                "contact_center_team_leader",
                "contact_center_director",
                "contact_center",
            )
        return bool(
            (
                user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center")
            )
            and not user.has_group("bunna_helpdesk.group_helpdesk_front_line")
        )

    @api.constrains("user_id", "operating_unit_id")

    def _check_assigned_user_in_division(self):

        """Prevent assigning a user who is not in the ticket's responsible division."""

        req_path = ""
        try:
            if http.request and getattr(http.request, "httprequest", None):
                req_path = http.request.httprequest.path or ""
        except RuntimeError:
            pass
        is_api_ctx = bool(self.env.context.get("bunna_third_party_api") or req_path.startswith("/json/2/"))

        for ticket in self:

            if not ticket.user_id or not ticket.operating_unit_id:

                continue

            if (
                (is_api_ctx or ticket.channel_type == "api")
                and ticket.sudo().contact_center_agent_id
                and ticket.sudo().contact_center_agent_id.user_id == ticket.user_id
            ):

                continue

            if ticket.user_id.id in (1, 2) or getattr(ticket.user_id, "is_admin", lambda: False)():

                continue

            # Allow when ticket is under audit review or assigned to Contact Center Backline auditor
            if ticket.is_under_review or (ticket.stage_id and (ticket.stage_id.name or "").lower() in ("review", "under review")):
                continue
            if self._is_contact_center_assigned_user(ticket.user_id):
                continue

            if ticket.user_id in ticket.operating_unit_user_ids:

                continue

            # Allow if user is an authorized contact center agent for this ticket

            if ticket.sudo().contact_center_agent_ids and ticket.user_id in ticket.sudo().contact_center_agent_ids.mapped("user_id"):

                continue

            # Allow when the write is performed within the escalation engine context

            if self.env.context.get("skip_ou_user_constraint"):

                continue

            # Allow manager-hierarchy escalations (directorate level and above).

            # At these levels the assignee is determined by the org reporting chain

            # and may belong to a different operating unit (e.g. a corporate/executive OU).

            if ticket.is_escalated and (ticket.escalation_level or 0) >= 4:

                continue

            # Allow when the assigned user is an organizational manager of

            # someone who belongs to the ticket's operating unit.

            mgr_emp = self.env["hr.employee"].sudo().search(

                [("user_id", "=", ticket.user_id.id)], limit=1

            )

            if mgr_emp:

                ou_emps = self.env["hr.employee"].sudo().search([

                    ("active", "=", True),

                    ("user_id", "!=", False),

                    "|",

                    ("default_operating_unit_id", "=", ticket.operating_unit_id.id),

                    ("operating_unit_ids", "in", ticket.operating_unit_id.id),

                ])

                is_manager = False

                for emp in ou_emps:

                    curr = emp.parent_id

                    depth = 0

                    while curr and depth < 10:

                        if curr.id == mgr_emp.id:

                            is_manager = True

                            break

                        curr = curr.parent_id

                        depth += 1

                    if is_manager:

                        break

                if is_manager:

                    continue

            raise ValidationError(_(

                "Assigned user '%s' does not belong to the division '%s'. "

                "Please select a user from the responsible division."

            ) % (ticket.user_id.name, ticket.operating_unit_id.name))

    is_nbe_complaint = fields.Boolean(

        string="NBE Regulated Complaint",

        compute="_compute_is_nbe_complaint",

        store=True,

        tracking=True,

    )

    nbe_reference_number = fields.Char(string="NBE Complaint Ref #", tracking=True)

    complaint_root_cause = fields.Text(string="Root Cause Analysis")

    corrective_action_plan = fields.Text(string="Corrective Action")

    preventive_action_plan = fields.Text(string="Preventive Action")

    ethics_officer_id = fields.Many2one(

        comodel_name="res.users",

        string="Ethics / Compliance Officer",

        tracking=True,

    )

    # ── Operational Level Agreement (OLA) & Multi-Tier Escalation ─────────────

    ola_id = fields.Many2one(

        comodel_name="helpdesk.ola",

        string="Applicable OLA Policy",

        compute="_compute_ola_policy",

        store=True,

    )

    ola_sdt_hours = fields.Float(

        string="OLA Target (Hours)",

        compute="_compute_ola_policy",

        store=True,

    )

    ola_deadline = fields.Datetime(

        string="OLA Deadline",

        index=True,

        tracking=True,

        copy=False,

    )

    ola_status = fields.Selection(

        selection=[

            ("none", "Not Escalated"),

            ("in_progress", "OLA In Progress"),

            ("reached", "OLA Met"),

            ("failed", "OLA Breached"),

        ],

        string="OLA Status",

        default="none",

        copy=False,

    )

    original_operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Original Operating Unit",

        readonly=True,

        copy=False,

        help="Operating unit where the ticket originally entered the system.",

    )

    escalation_journey = fields.Selection(

        selection=[

            ("primary_journey", "1. Primary Operating Unit Journey Track"),

            ("other_work_journey", "2. Other Operating Unit Journey Track (Cross-Unit Transfer)"),

        ],

        string="Escalation Journey Track",

        default="primary_journey",

        tracking=True,

        copy=False,

        help="Current active escalation journey track (Primary vs Cross-Operating Unit).",

    )

    is_escalated = fields.Boolean(

        string="Escalated to 2nd Level",

        default=False,

        tracking=True,

        index=True,

        copy=False,

    )

    escalated_to_team_id = fields.Many2one(

        comodel_name="helpdesk.ticket.team",

        string="Escalated Operating Unit (2nd Level)",

        tracking=True,

        index=True,

        copy=False,

    )

    escalated_to_user_id = fields.Many2one(

        comodel_name="res.users",

        string="Escalated Specialist",

        tracking=True,

        index=True,

        copy=False,

    )

    escalation_date = fields.Datetime(string="Escalated On", copy=False)

    escalation_reason = fields.Text(string="Escalation Reason", copy=False)

    escalation_level = fields.Integer(string="Escalation Level", default=0, tracking=True, index=True)

    # ── 3rd Level Escalation Fields ──────────────────────────────────────────

    is_level_3_escalated = fields.Boolean(

        string="Escalated to 3rd Level",

        default=False,

        tracking=True,

        index=True,

        copy=False,

    )

    escalated_to_level_3_team_id = fields.Many2one(

        comodel_name="helpdesk.ticket.team",

        string="Escalated Operating Unit (3rd Level)",

        tracking=True,

        index=True,

        copy=False,

    )

    escalated_to_level_3_user_id = fields.Many2one(

        comodel_name="res.users",

        string="3rd Level Specialist / Executive",

        tracking=True,

        index=True,

        copy=False,

    )

    level_3_escalation_date = fields.Datetime(string="3rd Level Escalated On", copy=False)

    level_3_escalation_reason = fields.Text(string="3rd Level Escalation Reason", copy=False)

    is_ceo_escalated = fields.Boolean(string="CEO Level Escalated", default=False, tracking=True, index=True)

    is_sla_expired = fields.Boolean(string="SLA Escalation Time Expired", default=False, tracking=True, copy=False)

    sla_expired_at = fields.Datetime(string="SLA Expired At", copy=False)

    last_escalation_date = fields.Datetime(string="Last Escalated Date", tracking=True)

    escalation_history_ids = fields.One2many(

        comodel_name="helpdesk.ticket.escalation.history",

        inverse_name="ticket_id",

        string="Escalation Audit Trail",

    )

    # ── Pending Stage Tracking ────────────────────────────────────────────────

    pending_reason = fields.Char(

        string="In-Progress Reason",

        tracking=True,

        copy=False,

        help="Reason why this ticket is currently in progress and cannot yet be fully resolved.",

    )

    pending_reason_details = fields.Text(

        string="In-Progress Details",

        tracking=True,

        copy=False,

        help="Detailed explanation, context, and findings for why the ticket is pending.",

    )

    pending_date = fields.Datetime(

        string="Pending Since",

        tracking=True,

        copy=False,

    )

    is_pending = fields.Boolean(

        string="Is Pending",

        compute="_compute_is_pending",

        store=True,

        index=True,

        tracking=True,

    )

    @api.depends("stage_id", "stage_id.name")

    def _compute_is_pending(self):

        for ticket in self:

            ticket.is_pending = bool(ticket.stage_id and "pending" in (ticket.stage_id.name or "").lower())

    # ── Customer Inquiry Formulation & KB Integration ────────────────────────

    # ── Ticket Module Enhancement Fields (Customer Rating & Case Resolution) ──

    customer_rating = fields.Selection(

        [

            ("very_dissatisfied", "Very Dissatisfied"),

            ("dissatisfied", "Dissatisfied"),

            ("neutral", "Neutral"),

            ("satisfied", "Satisfied"),

            ("very_satisfied", "Very Satisfied"),

        ],

        string="Customer Rating",

        tracking=True,

        help="Customer satisfaction rating collected during ticket handling at any stage.",

    )

    customer_feedback = fields.Text(

        string="Customer Feedback",

        tracking=True,

        help="Direct customer feedback and suggestions collected across stages.",

    )

    resolution = fields.Text(

        string="Case Resolution",

        tracking=True,

        copy=False,

        help="Resolution details including the reason for resolving the issue and actions taken.",

    )

    inquiry_summary = fields.Char(string="Root Case")

    customer_request_details = fields.Text(

        string="Customer Inquired Details",

        compute="_compute_customer_request_details",

        store=True,

        readonly=False,

        tracking=True,

    )

    @api.depends("description")

    def _compute_customer_request_details(self):

        for ticket in self:

            if not ticket.customer_request_details and ticket.description:

                ticket.customer_request_details = tools.html2plaintext(ticket.description).strip()

    agent_action_taken = fields.Text(string="Agent Response", tracking=True)

    escalated_agent_response = fields.Text(

        string="Escalated Agent Response",

        tracking=True,

        copy=False,

        help="Resolution steps and response provided by the escalated specialist/operating unit.",

    )

    kb_article_id = fields.Many2one(

        comodel_name="helpdesk.knowledge.article",

        string="Knowledge Base SOP / Article",

        compute="_compute_kb_article_id",

        store=True,

        readonly=False,

        help="Automatically populated from the selected Service, Sub Service, or Sub-Category.",

    )

    @api.onchange("kb_article_id")

    def _onchange_kb_article_id(self):

        if self.kb_article_id:

            if self.kb_article_id.agent_response:

                self.agent_action_taken = self.kb_article_id.agent_response

            elif self.kb_article_id.content:

                plain_text = tools.html2plaintext(self.kb_article_id.content).strip()

                if plain_text:

                    self.agent_action_taken = plain_text

    @api.onchange("agent_action_taken")

    def _onchange_agent_action_taken_match_kb(self):

        """When agent writes in Agent Response, check Knowledge Base for a match and load the response."""

        if not self.agent_action_taken:

            return

        text = self.agent_action_taken.strip()

        if len(text) < 3:

            return

        if self.kb_article_id and self.kb_article_id.agent_response and self.kb_article_id.agent_response.strip() == text:

            return

        domain_base = [("state", "=", "published")]

        article = False

        # 1. Search in matching service / sub-category first if selected

        service_domain = []

        if self.service_sub_category_id:

            service_domain = [("sub_category_id", "=", self.service_sub_category_id.id)]

        elif self.service_id:

            service_domain = [("service_id", "=", self.service_id.id)]

        elif self.service_family_id:

            service_domain = [("service_family_id", "=", self.service_family_id.id)]

        if service_domain:

            article = self.env["helpdesk.knowledge.article"].search(

                domain_base + service_domain + [("agent_response", "=ilike", text)], limit=1

            )

            if not article:

                article = self.env["helpdesk.knowledge.article"].search(

                    domain_base + service_domain + [("agent_response", "ilike", text)], limit=1

                )

        # 2. Search all published articles for agent_response match

        if not article:

            article = self.env["helpdesk.knowledge.article"].search(

                domain_base + [("agent_response", "=ilike", text)], limit=1

            )

        if not article:

            article = self.env["helpdesk.knowledge.article"].search(

                domain_base + [("agent_response", "ilike", text)], limit=1

            )

        # 3. Check if text contains any KB agent_response phrase or keyword

        if not article and len(text) >= 6:

            candidates = self.env["helpdesk.knowledge.article"].search(

                domain_base + [("agent_response", "!=", False)], limit=50

            )

            text_lower = text.lower()

            for cand in candidates:

                c_resp = cand.agent_response.strip().lower() if cand.agent_response else ""

                if c_resp and (c_resp in text_lower or text_lower in c_resp):

                    article = cand

                    break

                if c_resp and any(w in c_resp for w in text_lower.split() if len(w) >= 4):

                    article = cand

                    break

        # 4. Search by article name / content if no agent_response matched

        if not article:

            article = self.env["helpdesk.knowledge.article"].search(

                domain_base + ["|", ("name", "ilike", text), ("content", "ilike", text)], limit=1

            )

        if article:

            self.kb_article_id = article.id

            resp = article.agent_response or (tools.html2plaintext(article.content).strip() if article.content else False)

            if resp and resp.strip() != text:

                self.agent_action_taken = resp

                return {

                    "warning": {

                        "title": _("Knowledge Base Match Found!"),

                        "message": _("Matched Knowledge Base Article '%s'. Verified standard response has been loaded into Agent Response.") % article.name,

                    }

                }

    @api.onchange("inquiry_summary")

    def _onchange_inquiry_summary_load_kb(self):

        if self.inquiry_summary and not self.kb_article_id:

            article = self.env["helpdesk.knowledge.article"].search([

                ("state", "=", "published"),

                "|",

                ("name", "ilike", self.inquiry_summary.strip()),

                ("content", "ilike", self.inquiry_summary.strip()),

            ], limit=1)

            if article:

                self.kb_article_id = article

                if not self.agent_action_taken and article.content:

                    self.agent_action_taken = tools.html2plaintext(article.content).strip()

    @api.depends("service_sub_category_id", "service_id", "service_family_id", "inquiry_summary", "name")

    def _compute_kb_article_id(self):

        for ticket in self:

            article = False

            if ticket.service_sub_category_id:

                article = self.env["helpdesk.knowledge.article"].search([

                    ("sub_category_id", "=", ticket.service_sub_category_id.id),

                    ("state", "=", "published"),

                ], limit=1)

                if not article and ticket.service_sub_category_id.resolution_sop:

                    art_name = f"SOP: {ticket.service_sub_category_id.name}"

                    article = self.env["helpdesk.knowledge.article"].search([

                        ("name", "=", art_name),

                    ], limit=1)

                    if not article:

                        article = self.env["helpdesk.knowledge.article"].sudo().create({

                            "name": art_name,

                            "service_family_id": ticket.service_family_id.id if ticket.service_family_id else False,

                            "service_id": ticket.service_id.id if ticket.service_id else False,

                            "sub_category_id": ticket.service_sub_category_id.id,

                            "content": ticket.service_sub_category_id.resolution_sop,

                            "state": "published",

                        })

            if not article and ticket.service_id:

                article = self.env["helpdesk.knowledge.article"].search([

                    ("service_id", "=", ticket.service_id.id),

                    ("state", "=", "published"),

                ], limit=1)

            if not article and ticket.service_family_id:

                article = self.env["helpdesk.knowledge.article"].search([

                    ("service_family_id", "=", ticket.service_family_id.id),

                    ("state", "=", "published"),

                ], limit=1)

            ticket.kb_article_id = article

    # ── SLA ───────────────────────────────────────────────────────────────────

    sla_status_ids = fields.One2many(

        comodel_name="helpdesk.sla.status",

        inverse_name="ticket_id",

        string="SLA Statuses",

    )

    sla_deadline = fields.Datetime(

        string="SLA Deadline",

        compute="_compute_sla_fields",

        store=True,

        index=True,

        help="Earliest SLA deadline on this ticket.",

    )

    sla_status = fields.Selection(

        selection=[

            ("in_progress", "In Progress"),

            ("reached", "Reached"),

            ("failed", "Failed"),

        ],

        string="SLA Status",

        compute="_compute_sla_fields",

        store=True,

    )

    # ── Wizard flags (invisible fields) ──────────────────────────────────────

    # used by views to know whether crm / repair / loyalty are installed

    has_crm = fields.Boolean(compute="_compute_installed_modules")

    has_repair = fields.Boolean(compute="_compute_installed_modules")

    has_loyalty = fields.Boolean(compute="_compute_installed_modules")

    @api.depends_context("uid")

    @api.model
    @tools.ormcache()
    def _get_installed_optional_modules(self):
        """Installed state of crm/repair/loyalty. Cached in the registry cache:
        installing/uninstalling a module reloads the registry, which clears it."""
        return tuple(
            self.env["ir.module.module"].sudo().search(
                [("name", "in", ["crm", "repair", "loyalty"]), ("state", "=", "installed")]
            ).mapped("name")
        )

    def _compute_installed_modules(self):
        installed = self._get_installed_optional_modules()

        for ticket in self:

            ticket.has_crm = "crm" in installed

            ticket.has_repair = "repair" in installed

            ticket.has_loyalty = "loyalty" in installed

    # ── Actions ───────────────────────────────────────────────────────────────

    def action_open_duplicate_wizard(self):

        self.ensure_one()

        target_stage = self.env.company.helpdesk_mgmt_duplicate_ticket_stage_id

        return {

            "name": "Mark as Duplicate",

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.duplicate.wizard",

            "view_mode": "form",

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

                "default_target_stage_id": target_stage.id,

            },

        }

    def action_view_duplicates(self):

        self.ensure_one()

        return {

            "name": "Duplicates",

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket",

            "view_mode": "list",

            "target": "new",

            "domain": [("duplicate_id", "=", self.id)],

        }

    def action_open_merge_wizard(self):

        self.ensure_one()

        return {

            "name": "Merge Tickets",

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.merge.wizard",

            "view_mode": "form",

            "target": "new",

            "context": {

                "default_target_ticket_id": self.id,

                "active_ids": self.env.context.get("active_ids", [self.id]),

            },

        }

    def action_open_convert_wizard(self):

        self.ensure_one()

        return {

            "name": "Convert Ticket",

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.convert.wizard",

            "view_mode": "form",

            "target": "new",

            "context": {"default_ticket_id": self.id},

        }

    def action_view_rating(self):
        self.ensure_one()
        return {
            "name": "Ratings",
            "type": "ir.actions.act_window",
            "res_model": "rating.rating",
            "view_mode": "kanban,list,form",
            "domain": [
                ("res_model", "=", "helpdesk.ticket"),
                ("res_id", "=", self.id),
                ("consumed", "=", True),
            ],
        }

    def _get_or_create_rating_survey_url(self):
        """Return (access_token, survey_url) for this ticket's CSAT rating."""
        self.ensure_one()
        base_url = (self.get_base_url() or "http://localhost:8069").rstrip("/")
        try:
            token = self.sudo()._rating_get_access_token(self.partner_id)
            return token, f"{base_url}/rate/{token}/5"
        except Exception:
            return "", f"{base_url}/my/ticket/{self.id}"

    def _dispatch_rating_survey_notifications(self, channels=("email", "sms"), post_chatter=True):
        """Deliver CSAT rating survey link via Bunna Email & SMS gateways (with SMTP fallback)."""
        sent_channels = []
        failed_details = []
        last_url = ""
        for ticket in self:
            _tok, access_url = ticket._get_or_create_rating_survey_url()
            last_url = access_url
            flag_updates = {}
            for ch in channels:
                try:
                    with self.env.cr.savepoint():
                        res = (
                            ticket._bunna_do_sms("rating")
                            if ch == "sms"
                            else ticket._bunna_do_email("rating")
                        )
                except Exception as exc:
                    _logger.exception("Rating survey %s failed for ticket %s", ch, ticket.number)
                    res = {"success": False, "skipped": False, "detail": str(exc)}
                if res.get("success"):
                    sent_channels.append(ch.upper())
                    flag_updates[f"rating_{ch}_sent"] = True
                elif not res.get("skipped") and res.get("detail"):
                    failed_details.append(f"{ch.upper()}: {res['detail']}")

            if flag_updates:
                ticket.with_context(mail_notrack=True, bunna_skip_notifications=True).sudo().write(flag_updates)

            if post_chatter:
                recipient_label = ticket.partner_id.name or ticket.partner_name or _("Customer")
                contact_info = (
                    ticket.partner_email
                    or (ticket.partner_id.email if ticket.partner_id else "")
                    or ticket._bunna_sms_phone()[0]
                    or _("no contact")
                )
                channel_note = ", ".join(sent_channels) if sent_channels else _("chatter link only")
                ticket.message_post(
                    body=_(
                        "<div>⭐ <strong>Customer Satisfaction Survey Sent</strong><br/>"
                        "• Recipient: %s (%s)<br/>"
                        "• Channels: %s<br/>"
                        "• Direct Survey Link: <a href='%s' target='_blank'>Open Survey</a></div>"
                    ) % (recipient_label, contact_info, channel_note, access_url),
                    message_type="notification",
                )
        return sent_channels, failed_details, last_url

    def action_send_rating(self):
        """Send or re-send CSAT satisfaction rating survey to customer via Email & SMS."""
        self.ensure_one()
        has_email = bool(
            tools.email_normalize(self.partner_email or "")
            or tools.email_normalize((self.partner_id.email if self.partner_id else "") or "")
        )
        has_phone = bool(self._bunna_sms_phone()[0])
        if not self.partner_id and not has_email and not has_phone:
            raise ValidationError(_("Cannot send rating survey: Please specify a customer email or phone number on this ticket."))

        sent_channels, failed_details, _url = self._dispatch_rating_survey_notifications(
            channels=("email", "sms"),
            post_chatter=True,
        )
        recipient_name = (
            self.partner_id.name
            or self.partner_name
            or self.partner_email
            or self._bunna_sms_phone()[0]
            or _("Customer")
        )
        if sent_channels:
            msg = _("Customer rating survey was sent to %s via %s.") % (recipient_name, ", ".join(sent_channels))
            notif_type = "success"
        elif failed_details:
            msg = _("Survey link logged on chatter, but delivery reported: %s") % "; ".join(failed_details)
            notif_type = "warning"
        else:
            msg = _("Survey link generated on chatter (missing valid customer email or phone for delivery).")
            notif_type = "warning"

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Rating Survey Sent"),
                "message": msg,
                "type": notif_type,
                "sticky": bool(failed_details),
            },
        }

    # ── Bunna Bank Contact Center Actions & Computes ──────────────────────────

    @api.depends("case_type_id", "case_type_id.code")

    def _compute_case_type(self):

        for ticket in self:

            ticket.case_type = ticket.case_type_id.code if ticket.case_type_id else False

    def _inverse_case_type(self):

        for ticket in self:

            if ticket.case_type and (not ticket.case_type_id or ticket.case_type_id.code != ticket.case_type):

                ct = self.env["helpdesk.ticket.case.type"].search([("code", "=", ticket.case_type)], limit=1)

                if ct:

                    ticket.case_type_id = ct

    @api.depends("account_number", "partner_id.account_number")

    def _compute_customer_status(self):

        for ticket in self:

            has_acct = bool(

                (ticket.account_number and str(ticket.account_number).strip())

                or (ticket.partner_id and ticket.partner_id.account_number and str(ticket.partner_id.account_number).strip())

            )

            if has_acct:

                ticket.customer_status = "existing"

            elif not ticket.account_number and not (ticket.partner_id and ticket.partner_id.account_number):

                ticket.customer_status = False

            else:

                ticket.customer_status = "new"

    @api.onchange("customer_status")

    def _onchange_customer_status(self):

        self._sync_customer_type_id()

    @api.onchange("customer_type")

    def _onchange_customer_type(self):

        self._sync_customer_type_id()

    @api.onchange("account_ownership")

    def _onchange_account_ownership(self):

        for ticket in self:

            if not ticket.account_ownership:

                continue

            ownership = str(ticket.account_ownership or "").strip().lower()

            segment = str(ticket.customer_segment or "").strip().lower()

            has_acct = bool(

                (ticket.account_number and str(ticket.account_number).strip())

                or (ticket.partner_id and ticket.partner_id.account_number and str(ticket.partner_id.account_number).strip())

            )

            if "employee" in ownership or "staff" in ownership or segment == "staff":

                ticket.customer_type = "internal"

                if has_acct:

                    ticket.customer_status = "existing"

            elif has_acct:

                ticket.customer_type = "external"

                ticket.customer_status = "existing"

            ticket._sync_customer_type_id()

    def _sync_customer_type_id(self):

        """Synchronize customer_type_id record with customer_status and customer_type."""

        for ticket in self:

            if not ticket.customer_status or not ticket.customer_type:

                ticket.customer_type_id = False

                continue

            type_model = self.env["helpdesk.ticket.customer.type"]

            if ticket.customer_status == "new":

                if ticket.customer_type == "internal":

                    int_type = type_model.search([("code", "=", "internal")], limit=1)

                    ticket.customer_type_id = int_type or type_model.search([("code", "=", "external_prospective")], limit=1)

                else:

                    new_type = type_model.search([("code", "=", "external_prospective")], limit=1)

                    ticket.customer_type_id = new_type

            elif ticket.customer_status == "existing":

                if ticket.customer_type == "internal":

                    int_type = type_model.search([("code", "=", "internal")], limit=1)

                    if int_type:

                        ticket.customer_type_id = int_type

                elif ticket.customer_type == "external":

                    ext_type = type_model.search([("code", "=", "external_existing")], limit=1)

                    if ext_type:

                        ticket.customer_type_id = ext_type

    @api.depends("case_type_id", "case_type_id.is_nbe_complaint", "case_type")

    def _compute_is_nbe_complaint(self):

        for ticket in self:

            ticket.is_nbe_complaint = bool(

                (ticket.case_type_id and ticket.case_type_id.is_nbe_complaint)

                or ticket.case_type == "complaint"

            )

    @api.onchange("case_type_id")

    def _onchange_case_type_id(self):

        if self.case_type_id and self.case_type_id.default_priority:

            self.priority = self.case_type_id.default_priority

    @api.depends("service_id", "service_sub_category_id", "operating_unit_id", "parent_operating_unit_id", "priority")

    def _compute_ola_policy(self):

        ola_obj = self.env["helpdesk.ola"]

        for ticket in self:

            ola = False
            ou_id = ticket.operating_unit_id.id if ticket.operating_unit_id else False
            parent_ou_id = ticket.parent_operating_unit_id.id if ticket.parent_operating_unit_id else False
            prio_domain = ["|", ("priority", "=", False), ("priority", "<=", str(ticket.priority or "0"))]

            def _find_matching_ola(base_domain):
                res = ola_obj.browse()
                if ou_id:
                    res = ola_obj.search(
                        base_domain + [
                            "|",
                            ("operating_unit_id", "=", ou_id),
                            "&", ("operating_unit_id", "=", False), ("providing_team_id", "=", ou_id),
                        ] + prio_domain,
                        order="priority desc, id desc",
                        limit=1,
                    )
                if not res and parent_ou_id:
                    res = ola_obj.search(
                        base_domain + [
                            ("operating_unit_id", "=", False),
                            ("providing_team_id", "=", parent_ou_id),
                        ] + prio_domain,
                        order="priority desc, id desc",
                        limit=1,
                    )
                if not res:
                    res = ola_obj.search(
                        base_domain + [
                            ("operating_unit_id", "=", False),
                            ("providing_team_id", "=", False),
                        ] + prio_domain,
                        order="priority desc, id desc",
                        limit=1,
                    )
                return res

            if ticket.service_sub_category_id:
                ola = _find_matching_ola([("sub_category_id", "=", ticket.service_sub_category_id.id), ("active", "=", True)])

            if not ola and ticket.service_id:
                ola = _find_matching_ola([("service_id", "=", ticket.service_id.id), ("active", "=", True)])

            ticket.ola_id = ola

            ticket.ola_sdt_hours = (

                ola.target_hours if ola else (ticket.service_id.default_sdt_hours if ticket.service_id else 24.0)

            )

    # ── Automatic Ticket Title Generation ─────────────────────────────────────

    def _generate_ticket_title(self):

        """Generate ticket title automatically using customer profile and selected service."""

        self.ensure_one()

        service_part = ""

        if self.service_sub_category_id:

            service_part = self.service_sub_category_id.name

        elif self.service_id:

            service_part = self.service_id.name

        elif self.service_family_id:

            service_part = self.service_family_id.name

        customer_part = ""

        if self.partner_id and self.partner_id.name:

            customer_part = self.partner_id.name

        elif self.partner_name:

            customer_part = self.partner_name

        elif self.account_number:

            customer_part = f"A/C: {self.account_number}"

        elif self.cif_number:

            customer_part = f"CIF: {self.cif_number}"

        elif self.partner_phone:

            customer_part = f"Tel: {self.partner_phone}"

        if service_part and customer_part:

            return f"[{service_part}] {customer_part}"

        elif service_part:

            ref = self.number if self.number and self.number != "/" else _("New")

            return f"{service_part} ({ref})"

        elif customer_part:

            return f"Ticket for {customer_part}"

        elif self.number and self.number != "/":

            return f"Ticket {self.number}"

        return _("New Service Ticket")

    def _update_ticket_title_if_auto(self):

        """Update ticket title if current title is default, empty, or previously generated."""

        for ticket in self:

            cur = (ticket.name or "").strip()

            if not cur or cur in ("/", "New", _("New"), _("New Ticket"), _("New Service Ticket")) or cur.startswith("[") or cur.startswith("Ticket"):

                ticket.name = ticket._generate_ticket_title()

    # ── Finacle Core Banking (CBS) Integration ────────────────────────────────

    def _apply_customer_profile(self, partner, cbs_verified=None):

        """Populate ticket customer profile from partner/CBS; mark verified only when a CBS account/CIF exists."""

        acct_no = partner.account_number or self.account_number or False

        cif_no = partner.cif_number or self.cif_number or False

        fayda_no = partner.fayda_number or self.fayda_number or False

        has_account = bool(acct_no and str(acct_no).strip())

        has_cif = bool(cif_no and str(cif_no).strip())

        is_cbs_partner = bool(cbs_verified) if cbs_verified is not None else (has_account or has_cif)

        cust_status = "existing" if (has_account or has_cif or cbs_verified) else "new"

        ownership_str = str(getattr(partner, "account_ownership", "") or getattr(self, "account_ownership", "") or "").strip().lower()

        segment_str = str(partner.customer_segment or self.customer_segment or "").strip().lower()

        if "employee" in ownership_str or "staff" in ownership_str or segment_str == "staff":

            cust_type = "internal"

        elif getattr(partner, "customer_type", False) in ("internal", "external"):

            cust_type = partner.customer_type

        else:

            cust_type = self.customer_type or "external"

        phone_cands = (self.partner_phone, self.partner_phone_secondary, partner.phone)
        valid_p_name = partner.name if self._is_valid_customer_name(partner.name, phone_cands) else False

        vals = {

            "partner_id": partner.id,

            "partner_name": valid_p_name or self.partner_name or False,

            "partner_email": (self.partner_email or "").strip() or partner.email or False,

            "partner_phone": (self.partner_phone or "").strip() or partner.phone or (getattr(partner, "mobile", False) if "mobile" in partner._fields else False) or False,

            "customer_status": cust_status,

            "customer_type": cust_type,

            "account_number": acct_no,

            "cif_number": cif_no,

            "fayda_number": fayda_no,

            "account_type": (partner.account_type or self.account_type or False) if is_cbs_partner else False,

            "account_status": (partner.account_status or self.account_status or False) if is_cbs_partner else False,

            "account_branch_id": partner.branch_id.id if partner.branch_id else (self.account_branch_id.id if self.account_branch_id else False),

            "account_branch_name": partner.branch_name or (partner.branch_id.name if partner.branch_id else False) or getattr(self, "account_branch_name", False),

            "sol_id": getattr(partner, "sol_id", False) or getattr(self, "sol_id", False),

            "customer_district": partner.district_name or getattr(self, "customer_district", False),

            "customer_age": partner.age or getattr(self, "customer_age", 0),

            "customer_type_name": (partner.customer_type or getattr(self, "customer_type_name", False)) if is_cbs_partner else False,

            "customer_segment": (partner.customer_segment or self.customer_segment or False) if is_cbs_partner else (self.customer_segment or False),

            "preferred_language": (partner.preferred_language or self.preferred_language or False) if is_cbs_partner else (self.preferred_language or False),

            "acct_opn_date": getattr(partner, "acct_opn_date", False) or getattr(self, "acct_opn_date", False),

            "mode_of_oper_code": getattr(partner, "mode_of_oper_code", False) or getattr(self, "mode_of_oper_code", False),

            "account_ownership": getattr(partner, "account_ownership", False) or getattr(self, "account_ownership", False),

            "cbs_lookup_status": "verified" if is_cbs_partner else "not_found",

        }

        if valid_p_name and not self._is_valid_customer_name(self.customer_name, phone_cands):

            vals["customer_name"] = valid_p_name

        for k, v in vals.items():

            setattr(self, k, v)

        self._sync_customer_type_id()

        self._update_ticket_title_if_auto()

        return vals

    @api.model

    def _fetch_or_create_finacle_cbs_partner(self, query_str, id_type="account"):

        """Query real Finacle Core Banking API (or mock fallback) and sync customer into res.partner."""

        from .cbs_service import query_cbs_api

        success, matched_cust, msg = query_cbs_api(self.env, query_str, id_type)

        if not success or not matched_cust:

            return False, msg

        partner_obj = self.env["res.partner"].sudo()

        domain = []

        if matched_cust.get("account_number"):

            domain.append(("account_number", "=ilike", str(matched_cust["account_number"]).strip()))

        if matched_cust.get("cif_number"):

            domain.append(("cif_number", "=ilike", str(matched_cust["cif_number"]).strip()))

        if matched_cust.get("fayda_number"):

            domain.append(("fayda_number", "=ilike", str(matched_cust["fayda_number"]).strip()))

        if matched_cust.get("phone"):

            domain.append(("phone", "=ilike", str(matched_cust["phone"]).strip()))

        partner = False

        if domain:

            or_domain = ["|"] * (len(domain) - 1) + domain if len(domain) > 1 else domain

            partner = partner_obj.search(or_domain, limit=1)

        # Match operating.unit branch

        branch = False

        if matched_cust.get("sol_id"):

            try:

                sol_int = int(str(matched_cust["sol_id"]).strip())

                branch = self.env["operating.unit"].sudo().search([

                    ("sol_id", "=", sol_int)

                ], limit=1)

            except (ValueError, TypeError):

                pass

        if not branch and matched_cust.get("branch_name"):

            branch = self.env["operating.unit"].sudo().search([

                ("name", "=ilike", str(matched_cust["branch_name"]).strip())

            ], limit=1)

        if not branch:

            branch = self.env["operating.unit"].sudo().search([], limit=1)

        partner_vals = {}

        for k in ("name", "account_number", "cif_number", "fayda_number", "phone", "email",

                  "account_type", "account_status", "customer_segment", "preferred_language",

                  "age", "district_name", "branch_name", "customer_type",

                  "sol_id", "acct_opn_date", "mode_of_oper_code", "account_ownership"):

            val = matched_cust.get(k)

            if val is not None and val is not False and val != "":

                partner_vals[k] = val

        if branch and not partner_vals.get("branch_id"):

            partner_vals["branch_id"] = branch.id

        partner_vals["comment"] = "Verified Core Banking System (Finacle) customer profile."

        if partner:

            # Avoid overwriting valid customer data with empty responses

            partner.write(partner_vals)

        else:

            partner = partner_obj.create(partner_vals)

        return partner, msg

    def _lookup_and_apply_cbs(self, identifier, id_type="account", mark_searched=False):

        """Search local CBS cache or query Finacle CBS service, then populate ticket fields."""

        if not identifier:

            return False, _("No identifier provided.")

        q = str(identifier).strip()

        partner_obj = self.env["res.partner"].sudo()

        partner = False

        if id_type == "account":

            partner = partner_obj.search([("account_number", "=ilike", q)], limit=1)

        elif id_type == "cif":

            partner = partner_obj.search([("cif_number", "=ilike", q)], limit=1)

        elif id_type == "fayda":

            partner = partner_obj.search([("fayda_number", "=ilike", q)], limit=1)

        elif id_type == "phone":

            digits = re.sub(r"\D", "", q)

            if len(digits) < 9:

                return False, _("Phone number too short for lookup.")

            digits_suffix = digits[-9:]

            has_mobile = "mobile" in partner_obj._fields

            domain = [

                "|", "|",

                ("phone", "=ilike", q),

                ("phone", "=ilike", f"%{digits_suffix}"),

                ("mobile", "=ilike", f"%{digits_suffix}"),

            ] if has_mobile else [

                "|",

                ("phone", "=ilike", q),

                ("phone", "=ilike", f"%{digits_suffix}"),

            ]

            partner = partner_obj.search(domain, limit=1)

        msg = _("Found in local database.")

        from_cbs = False
        if id_type == "phone":
            # Always query Finacle CBS via phone-accounts to fetch live Account, CIF, Fayda and customer details
            cbs_partner, cbs_msg = self._fetch_or_create_finacle_cbs_partner(q, "phone")
            if cbs_partner:
                partner = cbs_partner
                from_cbs = True
                msg = cbs_msg
            elif partner:
                msg = _("Customer found in local CRM (Phone: %s); no Core Banking account found.") % q
            else:
                partner = False
                msg = _("Finacle CBS search completed. No existing account found for phone %s. Customer marked as New Customer / Prospect.") % q
        else:
            # If not found in local DB, or partner lacks core banking account details or age, query the Finacle CBS
            if not partner or not partner.account_number or not partner.age:
                cbs_partner, cbs_msg = self._fetch_or_create_finacle_cbs_partner(q, id_type)
                if cbs_partner:
                    partner = cbs_partner
                    from_cbs = True
                    msg = cbs_msg
                elif not partner:
                    msg = cbs_msg

        if partner:
            cbs_verified = bool(from_cbs or partner.account_number or partner.cif_number)
            if mark_searched:
                self.cbs_searched = True
            self._apply_customer_profile(partner, cbs_verified=cbs_verified)
            return partner, msg
        else:
            if mark_searched:
                self.cbs_searched = True
                self.cbs_lookup_status = "not_found"
                if not self.customer_status:
                    self.customer_status = "new"
                if not self.customer_type:
                    self.customer_type = "external"
            return False, msg

    # ── Onchange Triggers for Customer Identifiers & Service Catalogue ────────

    @api.onchange("account_number")

    def _onchange_account_number(self):

        val = (self.account_number or "").strip()
        digits = re.sub(r"\D", "", val)

        if val:

            self.customer_status = "existing"
            partner_acct = (self.partner_id.account_number or "").strip().lower() if self.partner_id else ""
            if len(digits) == 13 and partner_acct != digits.lower():
                self.cbs_searched = False
                try:
                    self._lookup_and_apply_cbs(digits, "account", mark_searched=True)
                except Exception:
                    _logger.warning("Automatic Finacle search failed for account %s", digits, exc_info=True)
            elif self.cbs_searched and partner_acct != digits.lower():
                self.cbs_searched = False
        elif self.cbs_searched and not self.partner_id:
            self.cbs_searched = False

        self._sync_customer_type_id()

    @api.onchange("cif_number")

    def _onchange_cif_number(self):

        val = (self.cif_number or "").strip()

        if val and len(val) >= 3:

            if self.partner_id and (self.partner_id.cif_number or "").strip().lower() == val.lower():

                return

            self._lookup_and_apply_cbs(val, "cif")

    @api.onchange("fayda_number")

    def _onchange_fayda_number(self):

        val = (self.fayda_number or "").strip()

        if val and len(val) >= 3:

            if self.partner_id and (self.partner_id.fayda_number or "").strip().lower() == val.lower():

                return

            self._lookup_and_apply_cbs(val, "fayda")

    @api.onchange("partner_phone_secondary")

    def _onchange_partner_phone_secondary_sync(self):

        if self.partner_phone_secondary and not self.partner_phone:

            self.partner_phone = self.partner_phone_secondary

    @api.onchange("partner_phone")

    def _onchange_partner_phone_sync(self):

        if self.partner_phone and not self.partner_phone_secondary:

            self.partner_phone_secondary = self.partner_phone

    @api.onchange("partner_phone", "partner_phone_secondary")

    def _onchange_partner_phone(self):

        val = (self.partner_phone or self.partner_phone_secondary or "").strip()

        # Run automatically only for a complete phone number (10 digits or 13 chars, e.g. +251...)
        if not val or not self._is_valid_ticket_phone(val):
            if self.cbs_searched and not self.partner_id:
                self.cbs_searched = False
            return

        if self.partner_id:

            partner_phone = (self.partner_id.phone or "").strip()

            partner_mob = (getattr(self.partner_id, "mobile", "") or "").strip() if "mobile" in self.partner_id._fields else ""

            if partner_phone == val or partner_mob == val:

                return

        self.cbs_searched = False
        try:
            self._lookup_and_apply_cbs(val, "phone", mark_searched=True)
        except Exception:
            _logger.warning("Automatic Finacle search failed for phone %s", val, exc_info=True)

    @api.onchange("partner_id")

    def _onchange_partner_id_banking(self):

        if self.partner_id:

            self._apply_customer_profile(self.partner_id)

        self._sync_customer_type_id()

    def _get_hr_provider_operating_unit_chain(self, provider_ou):
        """Return the provider OU followed by distinct OUs in its HR manager chain."""
        self.ensure_one()
        Emp = self.env["hr.employee"].sudo()
        candidates = [
            self.sudo().sub_service_provider_coach_id.id
            if self.sudo().sub_service_provider_coach_id else False,
            self.sudo().service_sub_service_provider_id.id
            if self.sudo().service_sub_service_provider_id else False,
            provider_ou.manager_id.id if provider_ou.manager_id else False,
        ]
        anchor = Emp.browse(next((candidate for candidate in candidates if candidate), False)).exists()
        if not anchor:
            employees = Emp.search([
                ("active", "=", True),
                "|",
                ("default_operating_unit_id", "=", provider_ou.id),
                ("operating_unit_id", "=", provider_ou.id),
            ], order="id asc")
            anchor = next(
                (
                    employee for employee in employees
                    if "director" in str(getattr(employee, "job_title", "") or "").lower()
                ),
                Emp.browse(),
            )

        employee_chain = []
        unit_chain = [provider_ou]
        seen_emp_ids = set()
        seen_ou_ids = {provider_ou.id}
        employee = anchor[:1]
        while employee and employee.id not in seen_emp_ids:
            seen_emp_ids.add(employee.id)
            employee_chain.append(employee)
            employee_ou = (
                getattr(employee, "default_operating_unit_id", False)
                or getattr(employee, "operating_unit_id", False)
            )
            if employee_ou and employee_ou.active and employee_ou.id not in seen_ou_ids:
                seen_ou_ids.add(employee_ou.id)
                unit_chain.append(employee_ou)
            employee = employee.parent_id
        return employee_chain, unit_chain

    @api.depends(
        "operating_unit_id",
        "service_sub_category_id",
        "service_id",
        "service_family_id",
        "sub_service_provider_coach_id",
        "service_sub_service_provider_id",
        "service_id.sub_service_provider_id",
    )

    def _compute_parent_operating_units(self):

        for ticket in self:

            ou = ticket.operating_unit_id or ticket.parent_operating_unit_id

            if not ou:

                ou = (

                    (ticket.service_sub_category_id and ticket.service_sub_category_id.operating_unit_id)

                    or (ticket.service_id and ticket.service_id.operating_unit_id)

                    or (ticket.service_family_id and ticket.service_family_id.operating_unit_id)

                )

            if ou:

                chain = []

                parents = []

                curr = ou

                visited = set()

                while curr and curr.id not in visited:

                    visited.add(curr.id)

                    chain.append(curr)

                    if curr != ou:

                        parents.append(curr)

                    curr = curr.parent_unit if curr.parent_unit and curr.parent_unit != curr else False

                if not ticket.operating_unit_id and (ticket.service_sub_category_id or ticket.service_id or ticket.service_family_id):

                    ticket.operating_unit_id = ou

                # Keep Parent Service Provider synchronized with Service Provider (same as helpdesk.service)
                if ticket.operating_unit_id:
                    ticket.parent_operating_unit_id = ticket.operating_unit_id.parent_unit
                elif ou:
                    ticket.parent_operating_unit_id = ou.parent_unit
                else:
                    ticket.parent_operating_unit_id = False

                ticket.grandparent_operating_unit_id = parents[-1] if parents else False

                ticket.parent_operating_unit_ids = self.env["operating.unit"].browse([p.id for p in parents]) if parents else self.env["operating.unit"]

                ticket.operating_unit_hierarchy = " ➔ ".join([c.name for c in chain])

                # Assign distinct hierarchical levels

                if len(chain) >= 4:

                    ticket.branch_operating_unit_id = chain[0]

                    ticket.district_operating_unit_id = chain[1]

                    ticket.directorate_operating_unit_id = chain[2]

                    ticket.executive_operating_unit_id = chain[-1]

                elif len(chain) == 3:

                    ticket.branch_operating_unit_id = False

                    ticket.district_operating_unit_id = chain[0]

                    ticket.directorate_operating_unit_id = chain[1]

                    ticket.executive_operating_unit_id = chain[-1]

                elif len(chain) == 2:

                    ticket.branch_operating_unit_id = False

                    ticket.district_operating_unit_id = False

                    ticket.directorate_operating_unit_id = chain[0]

                    ticket.executive_operating_unit_id = chain[1]

                elif len(chain) == 1:

                    ticket.branch_operating_unit_id = False

                    ticket.district_operating_unit_id = False

                    ticket.directorate_operating_unit_id = False

                    ticket.executive_operating_unit_id = False

                # HR reporting records supply the actual operating-unit chain
                # when the OU parent_unit tree is empty or incomplete. The
                # service provider remains the selected OU; its director and
                # executive offices come from the division provider's managers.
                hr_employees, hr_units = ticket._get_hr_provider_operating_unit_chain(ou)
                if len(hr_units) > 1:
                    ancestors = hr_units[1:]
                    directorate_ou = False
                    for employee in hr_employees:
                        title = str(getattr(employee, "job_title", "") or "").lower()
                        employee_ou = (
                            getattr(employee, "default_operating_unit_id", False)
                            or getattr(employee, "operating_unit_id", False)
                        )
                        if "director" in title and employee_ou:
                            directorate_ou = employee_ou
                            break
                    if not directorate_ou and "directorate" in (ou.name or "").lower():
                        directorate_ou = ou

                    executive_ou = False
                    for employee in reversed(hr_employees):
                        title = str(getattr(employee, "job_title", "") or "").lower()
                        employee_ou = (
                            getattr(employee, "default_operating_unit_id", False)
                            or getattr(employee, "operating_unit_id", False)
                        )
                        if employee_ou and any(
                            marker in title
                            for marker in ("chief executive", "chief executive officer", "ceo", "president")
                        ):
                            executive_ou = employee_ou
                            break
                    if not executive_ou:
                        executive_ou = ancestors[-1]

                    ticket.parent_operating_unit_id = ancestors[0]
                    ticket.grandparent_operating_unit_id = executive_ou
                    ticket.parent_operating_unit_ids = self.env["operating.unit"].browse(
                        [parent.id for parent in ancestors]
                    )
                    ticket.operating_unit_hierarchy = " âž” ".join(unit.name for unit in hr_units)
                    ticket.branch_operating_unit_id = next(
                        (unit for unit in hr_units if "branch" in (unit.name or "").lower()), False
                    )
                    ticket.district_operating_unit_id = next(
                        (unit for unit in hr_units if "district" in (unit.name or "").lower()), False
                    )
                    ticket.directorate_operating_unit_id = directorate_ou
                    ticket.executive_operating_unit_id = executive_ou if executive_ou != ou else False

            else:

                # Clear parent_operating_unit_id when operating_unit_id is empty (same as helpdesk.service)
                ticket.parent_operating_unit_id = False
                ticket.grandparent_operating_unit_id = False

                ticket.parent_operating_unit_ids = self.env["operating.unit"]

                ticket.operating_unit_hierarchy = False

                ticket.branch_operating_unit_id = False

                ticket.district_operating_unit_id = False

                ticket.directorate_operating_unit_id = False

                ticket.executive_operating_unit_id = False

    @api.depends("operating_unit_id")

    def _compute_operating_unit_user_ids(self):

        """







        Compute users belonging to the ticket's responsible division (operating_unit_id).







        No fallback to all users ? if the division is unset or has no members, returns empty.







        """

        # One lookup per distinct operating unit (was: 3 searches per ticket).
        users_by_ou = {}
        for ou in self.mapped("operating_unit_id"):
            # 1. Users directly on the OU record (many2many, stored)
            direct_users = ou.user_ids.filtered(lambda u: not u.share and u.active)
            # 2. Users linked via hr.employee stored OU fields
            emp_users = self.env["hr.employee"].sudo().search([
                ("active", "=", True),
                ("user_id", "!=", False),
                ("user_id.active", "=", True),
                ("user_id.share", "=", False),
                "|",
                ("default_operating_unit_id", "=", ou.id),
                ("operating_unit_ids", "in", ou.id),
            ]).mapped("user_id")
            # 3. Users directly assigned to this OU in res.users (stored fields)
            users_in_ou = self.env["res.users"].sudo().search([
                ("active", "=", True),
                ("share", "=", False),
                "|",
                ("default_operating_unit_id", "=", ou.id),
                ("assigned_operating_unit_ids", "in", ou.id),
            ])
            users_by_ou[ou.id] = (direct_users | emp_users | users_in_ou).filtered(
                lambda u: not u.share and u.active
            )
        for ticket in self:
            ou = ticket.operating_unit_id
            ticket.operating_unit_user_ids = users_by_ou[ou.id] if ou else self.env["res.users"]

    @api.onchange("parent_operating_unit_id")

    def _onchange_parent_operating_unit_id(self):

        if self.parent_operating_unit_id:

            children = self.env["operating.unit"].search([

                "|", ("parent_unit", "=", self.parent_operating_unit_id.id),

                ("id", "=", self.parent_operating_unit_id.id)

            ])

            # Keep operating_unit_id if it's already part of the chosen hierarchy

            if self.operating_unit_id:

                curr = self.operating_unit_id

                is_valid = False

                visited = set()

                while curr and curr.id not in visited:

                    visited.add(curr.id)

                    if curr.id == self.parent_operating_unit_id.id:

                        is_valid = True

                        break

                    curr = curr.parent_unit

                if not is_valid and self.operating_unit_id not in children:

                    self.operating_unit_id = False

            self._compute_eligible_sub_service_provider_coach_ids()
            if self.sub_service_provider_coach_id and self.sub_service_provider_coach_id.id not in self.eligible_sub_service_provider_coach_ids.ids:
                self.sub_service_provider_coach_id = False

            return {"domain": {"operating_unit_id": ["|", ("parent_unit", "=", self.parent_operating_unit_id.id), ("id", "=", self.parent_operating_unit_id.id)]}}

        else:

            self._compute_eligible_sub_service_provider_coach_ids()
            if self.sub_service_provider_coach_id and self.sub_service_provider_coach_id.id not in self.eligible_sub_service_provider_coach_ids.ids:
                self.sub_service_provider_coach_id = False

            return {"domain": {"operating_unit_id": []}}

    @api.onchange("operating_unit_id")

    def _onchange_operating_unit_id(self):

        if self.operating_unit_id:
            self.parent_operating_unit_id = self.operating_unit_id.parent_unit

            self._compute_parent_operating_units()

            self._compute_operating_unit_user_ids()

            if self.user_id and not self._is_contact_center_assigned_user(self.user_id) and self.user_id not in self.operating_unit_user_ids:

                self.user_id = False

            creator_emp_id = self._default_contact_center_agent_id()

            if self.sudo().contact_center_agent_id and self.sudo().contact_center_agent_id._origin not in self.sudo().contact_center_agent_ids._origin and self.sudo().contact_center_agent_id.id not in self.sudo().contact_center_agent_ids.ids:

                if not (creator_emp_id and (self.sudo().contact_center_agent_id.id == creator_emp_id or self.sudo().contact_center_agent_id._origin.id == creator_emp_id)):

                    self.contact_center_agent_id = False

            if not self.sudo().contact_center_agent_id and creator_emp_id:
                is_existing_portal_without_agent = bool(
                    self._origin
                    and self.channel_type == "web_portal"
                    and not self._origin.sudo().contact_center_agent_id
                )
                if not is_existing_portal_without_agent and (
                    not self._origin
                    or not self.create_uid
                    or self.create_uid == self.env.user
                    or creator_emp_id in self.sudo().contact_center_agent_ids.ids
                    or self._is_contact_center_assigned_user(self.env.user)
                ):
                    self.contact_center_agent_id = creator_emp_id
                elif is_existing_portal_without_agent and self.create_uid and self.create_uid != self.env.user:
                    self.contact_center_agent_id = creator_emp_id

            if not self.team_id or self.team_id.operating_unit_id != self.operating_unit_id:

                matching_team = self.env["helpdesk.ticket.team"].search([

                    ("operating_unit_id", "=", self.operating_unit_id.id)

                ], limit=1)

                if matching_team:

                    self.team_id = matching_team.id

            # Only reset service / sub-service if they truly do not belong to the OU hierarchy

            if self.service_id and self.service_id.operating_unit_id:

                allowed_ous = {self.operating_unit_id.id}

                if self.parent_operating_unit_id:

                    allowed_ous.add(self.parent_operating_unit_id.id)

                if self.parent_operating_unit_ids:

                    allowed_ous.update(self.parent_operating_unit_ids.ids)

                # Also allow child units under operating_unit_id or parent_operating_unit_id

                child_ous = self.env["operating.unit"].search([

                    "|", ("parent_unit", "=", self.operating_unit_id.id),

                    ("parent_unit", "=", self.parent_operating_unit_id.id if self.parent_operating_unit_id else 0)

                ])

                allowed_ous.update(child_ous.ids)

                if self.service_id.operating_unit_id.id not in allowed_ous:

                    self.service_id = False

                    self.service_sub_category_id = False

            if self.service_family_id:

                has_matching_service = self.env["helpdesk.service"].search_count([

                    ("family_id", "=", self.service_family_id.id),

                    ("operating_unit_id", "=", self.operating_unit_id.id),

                ])

                if self.service_family_id.operating_unit_id and self.service_family_id.operating_unit_id != self.operating_unit_id:

                    self.service_family_id = False

                    self.service_id = False

                    self.service_sub_category_id = False

                elif not self.service_family_id.operating_unit_id and not has_matching_service:

                    self.service_family_id = False

                    self.service_id = False

                    self.service_sub_category_id = False

            self._compute_kb_article_id()
            self._compute_eligible_sub_service_provider_coach_ids()
            if self.sub_service_provider_coach_id and self.sub_service_provider_coach_id.id not in self.eligible_sub_service_provider_coach_ids.ids:
                self.sub_service_provider_coach_id = False

            if self._is_contact_center_assigned_user(self.user_id):
                return {"domain": {"user_id": [("share", "=", False), "|", ("id", "in", self.operating_unit_user_ids.ids), ("id", "=", self.user_id.id)]}}
            return {"domain": {"user_id": [("share", "=", False), ("id", "in", self.operating_unit_user_ids.ids)]}}

        else:

            self.operating_unit_user_ids = self.env["res.users"]

            if self.user_id and not self._is_contact_center_assigned_user(self.user_id):
                self.user_id = False
            self.parent_operating_unit_id = False
            self.grandparent_operating_unit_id = False

            self.parent_operating_unit_ids = False

            self.operating_unit_hierarchy = False

            self._compute_eligible_sub_service_provider_coach_ids()
            if self.sub_service_provider_coach_id and self.sub_service_provider_coach_id.id not in self.eligible_sub_service_provider_coach_ids.ids:
                self.sub_service_provider_coach_id = False

            return {"domain": {"user_id": [("id", "=", 0)]}}

    def _get_sub_service_provider_scope_ous(self):
        self.ensure_one()
        return self.operating_unit_id

    @api.depends("operating_unit_id")
    def _compute_eligible_sub_service_provider_coach_ids(self):
        Emp = self.env["hr.employee"].sudo()
        scope_by_ticket = {
            ticket: tuple(sorted(ticket._get_sub_service_provider_scope_ous().ids))
            for ticket in self
        }
        coaches_by_scope = Emp._get_eligible_coach_records_map(scope_by_ticket.values())
        for ticket, scope_key in scope_by_ticket.items():
            ticket.eligible_sub_service_provider_coach_ids = coaches_by_scope[scope_key]

    @api.onchange("sub_service_provider_coach_id")
    def _onchange_sub_service_provider_coach_id(self):
        if not self.sub_service_provider_coach_id:
            return
        Emp = self.env["hr.employee"].sudo()
        emp = Emp.browse(self.sub_service_provider_coach_id.id).exists()
        if not emp:
            return
        scope_ou = self._get_sub_service_provider_scope_ous()
        needs_fill = not self.operating_unit_id
        if not needs_fill and scope_ou:
            valid_ids = Emp._get_helpdesk_authorized_coach_ids(operating_unit_ids=scope_ou.ids)
            needs_fill = emp.id not in valid_ids
        if needs_fill:
            target_ou = emp._get_default_helpdesk_service_provider_ou()
            if target_ou:
                self.operating_unit_id = target_ou
                self.parent_operating_unit_id = target_ou.parent_unit
                self._onchange_operating_unit_id()
                self._compute_eligible_sub_service_provider_coach_ids()

    @api.constrains("sub_service_provider_coach_id", "operating_unit_id")
    def _check_sub_service_provider_coach_id(self):
        Emp = self.env["hr.employee"].sudo()
        for ticket in self:
            if ticket.sub_service_provider_coach_id:
                scope_ou = ticket._get_sub_service_provider_scope_ous()
                Emp._validate_helpdesk_sub_service_provider(
                    ticket.sub_service_provider_coach_id,
                    operating_units=scope_ou or None,
                )

    @api.onchange("user_id")

    def _onchange_user_id(self):

        if self.user_id:

            emp = self.env["hr.employee"].sudo().search([("user_id", "=", self.user_id.id)], limit=1)

            ou = (emp.default_operating_unit_id if emp else False) or getattr(self.user_id, "default_operating_unit_id", False)

            if ou and (not self.operating_unit_id or self.operating_unit_id != ou):

                self.operating_unit_id = ou

                self._onchange_operating_unit_id()

            if getattr(self.user_id, "is_on_leave", False):

                status_desc = self.user_id.leave_status_text or _("on leave")

                return {

                    "warning": {

                        "title": _("⚠️ Assigned Agent is Currently on Leave!"),

                        "message": _(

                            "Notice: %s is currently %s.\n\n"

                            "Assigning this ticket to an absent agent may delay customer resolution and lead to SLA/OLA breaches.\n"

                            "Please verify or consider assigning an active team member."

                        ) % (self.user_id.name, status_desc),

                    }

                }

    @api.onchange("branch_operating_unit_id")

    def _onchange_branch_operating_unit_id(self):

        if self.branch_operating_unit_id:

            self.operating_unit_id = self.branch_operating_unit_id

            self._onchange_operating_unit_id()

    @api.onchange("district_operating_unit_id")

    def _onchange_district_operating_unit_id(self):

        if self.district_operating_unit_id and not self.branch_operating_unit_id:

            self.operating_unit_id = self.district_operating_unit_id

            self._onchange_operating_unit_id()

    @api.onchange("directorate_operating_unit_id")

    def _onchange_directorate_operating_unit_id(self):

        if self.directorate_operating_unit_id and not self.branch_operating_unit_id and not self.district_operating_unit_id:

            self.operating_unit_id = self.directorate_operating_unit_id

            self._onchange_operating_unit_id()

    @api.onchange("executive_operating_unit_id")

    def _onchange_executive_operating_unit_id(self):

        if self.executive_operating_unit_id and not self.operating_unit_id:

            self.operating_unit_id = self.executive_operating_unit_id

            self._onchange_operating_unit_id()

    @api.onchange("service_family_id")

    def _onchange_service_family_id(self):

        if self.service_family_id:

            if self.service_id and self.service_id.family_id != self.service_family_id:

                self.service_id = False

                self.service_sub_category_id = False

            if self.service_family_id.operating_unit_id:

                self.operating_unit_id = self.service_family_id.operating_unit_id

                self._onchange_operating_unit_id()

        else:

            self.service_id = False

            self.service_sub_category_id = False

            self._onchange_operating_unit_id()

        self._compute_kb_article_id()

        self._update_ticket_title_if_auto()

    @api.model
    def _resolve_service_catalogue_provider_info(self, sub=False, srv=False, current_ou=False):
        """Resolve (ou, parent_ou, coach_emp_pub, team) from Sub Service, Service, or matching OLA."""
        if sub and not srv:
            srv = sub.service_id

        OLA = self.env["helpdesk.ola"].sudo()
        ola = OLA.browse()
        if sub:
            ola = OLA.search([
                ("active", "=", True),
                ("sub_category_id", "=", sub.id),
                ("sub_service_provider_coach_id", "!=", False),
            ], limit=1)
        if not ola and srv:
            ola = OLA.search([
                ("active", "=", True),
                ("service_id", "=", srv.id),
                ("sub_category_id", "=", False),
                ("sub_service_provider_coach_id", "!=", False),
            ], limit=1)
        if not ola and srv:
            ola = OLA.search([
                ("active", "=", True),
                ("service_id", "=", srv.id),
                ("sub_service_provider_coach_id", "!=", False),
            ], limit=1)

        PubEmp = self.env["hr.employee.public"]
        svc_coach = False
        for candidate in (
            sub and sub.sub_service_provider_id,
            srv and srv.sub_service_provider_id,
            ola and ola.sub_service_provider_coach_id,
        ):
            if candidate and PubEmp.sudo().browse(candidate.id).exists() and PubEmp.browse(candidate.id).exists():
                svc_coach = candidate
                break

        sub_ou = (
            (sub and sub.operating_unit_id)
            or (srv and srv.operating_unit_id)
            or (srv and srv.family_id and srv.family_id.operating_unit_id)
            or (ola and (ola.operating_unit_id or ola.providing_team_id))
            or False
        )

        Emp = self.env["hr.employee"].sudo()
        if svc_coach:
            coach_emp = Emp.browse(svc_coach.id).exists()
            if coach_emp:
                if not sub_ou:
                    sub_ou = coach_emp._get_default_helpdesk_service_provider_ou(
                        preferred_parent_ou=current_ou or None
                    )
                else:
                    valid_ids = Emp._get_cached_authorized_coach_ids((sub_ou.id,))
                    if svc_coach.id not in valid_ids:
                        coach_ou = coach_emp._get_default_helpdesk_service_provider_ou(
                            preferred_parent_ou=sub_ou
                        )
                        if coach_ou:
                            sub_ou = coach_ou

        parent_ou = (
            (sub and sub.parent_operating_unit_id)
            or (srv and getattr(srv, "parent_operating_unit_id", False))
            or (sub_ou and sub_ou.parent_unit)
            or (current_ou and current_ou.parent_unit)
            or False
        )

        team = (
            (sub and sub.responsible_team_id)
            or (srv and srv.responsible_team_id)
            or False
        )
        effective_ou = sub_ou or current_ou
        if not team and effective_ou:
            team = self.env["helpdesk.ticket.team"].sudo().search([
                ("operating_unit_id", "=", effective_ou.id),
            ], limit=1)

        return sub_ou, parent_ou, svc_coach, team

    def _apply_service_catalogue_coach(self, svc_coach):
        self.ensure_one()
        self._compute_eligible_sub_service_provider_coach_ids()
        eligible_ids = self.eligible_sub_service_provider_coach_ids.ids
        PubEmp = self.env["hr.employee.public"]
        if (
            svc_coach
            and svc_coach.id in eligible_ids
            and PubEmp.sudo().browse(svc_coach.id).exists()
            and PubEmp.browse(svc_coach.id).exists()
        ):
            self.sub_service_provider_coach_id = svc_coach
        elif not svc_coach and len(eligible_ids) == 1 and PubEmp.sudo().browse(eligible_ids[0]).exists():
            self.sub_service_provider_coach_id = self.eligible_sub_service_provider_coach_ids[0]
        elif self.sub_service_provider_coach_id and (
            self.sub_service_provider_coach_id.id not in eligible_ids
            or not PubEmp.sudo().browse(self.sub_service_provider_coach_id.id).exists()
        ):
            self.sub_service_provider_coach_id = False

    @api.onchange("service_id")

    def _onchange_service_id(self):

        if self.service_id:

            srv = self.service_id

            if srv.family_id and self.service_family_id != srv.family_id:

                self.service_family_id = srv.family_id

            if self.service_sub_category_id and self.service_sub_category_id.service_id != srv:

                self.service_sub_category_id = False

            sub_match = (
                self.service_sub_category_id
                if self.service_sub_category_id and self.service_sub_category_id.service_id == srv
                else False
            )
            ou, parent_ou, svc_coach, team = self._resolve_service_catalogue_provider_info(
                sub=sub_match, srv=srv, current_ou=self.operating_unit_id
            )

            if ou and (not self.operating_unit_id or self.operating_unit_id != ou):

                self.operating_unit_id = ou

            self.parent_operating_unit_id = parent_ou

            if self.operating_unit_id:

                self._compute_parent_operating_units()

                self._compute_operating_unit_user_ids()

            self._apply_service_catalogue_coach(svc_coach)

            if team:

                self.team_id = team

        else:

            self.service_sub_category_id = False

        self._compute_kb_article_id()

        self._update_ticket_title_if_auto()

    @api.onchange("service_sub_category_id")

    def _onchange_service_sub_category_id(self):

        if self.service_sub_category_id:

            sub = self.service_sub_category_id

            # 1. ALWAYS populate service_id automatically from selected subservice

            if sub.service_id:

                self.service_id = sub.service_id

                if sub.service_id.family_id:

                    self.service_family_id = sub.service_id.family_id

            # 2-4. Populate Service Provider, Parent Service Provider, Sub-Service Provider, and Team
            sub_ou, parent_ou, svc_coach, team = self._resolve_service_catalogue_provider_info(
                sub=sub, srv=sub.service_id, current_ou=self.operating_unit_id
            )

            if sub_ou and (not self.operating_unit_id or self.operating_unit_id != sub_ou):

                self.operating_unit_id = sub_ou

            self.parent_operating_unit_id = parent_ou

            if self.operating_unit_id:

                self._compute_parent_operating_units()

                self._compute_operating_unit_user_ids()

            self._apply_service_catalogue_coach(svc_coach)

            if sub.default_priority:

                self.priority = sub.default_priority

            if team:

                self.team_id = team

        self._compute_kb_article_id()

        self._update_ticket_title_if_auto()

    @api.onchange("operation_id")

    def _onchange_operation_id(self):

        if self.operation_id:

            if self.operation_id.team_id:

                self.team_id = self.operation_id.team_id

            if self.operation_id.default_priority:

                self.priority = self.operation_id.default_priority

            if self.operation_id.case_type_id and not self.case_type_id:

                self.case_type_id = self.operation_id.case_type_id

            if self.operation_id.service_id and not self.service_id:

                self.service_id = self.operation_id.service_id

                if self.operation_id.service_id.family_id:

                    self.service_family_id = self.operation_id.service_id.family_id

            if self.operation_id.service_sub_category_id and not self.service_sub_category_id:

                self.service_sub_category_id = self.operation_id.service_sub_category_id

    @api.onchange("team_id")

    def _onchange_team_id(self):

        if self.team_id:

            if self.operation_id and self.operation_id.team_id != self.team_id:

                self.operation_id = False

            if self.operating_unit_id:

                self._compute_operating_unit_user_ids()

                if self.user_id and not self._is_contact_center_assigned_user(self.user_id) and self.user_id not in self.operating_unit_user_ids:

                    self.user_id = False

    @api.model
    def rpc_lookup_cbs(self, vals):
        """Lookup customer profile from Core Banking (CBS / Finacle) or CRM for draft ticket form."""
        account_no = (vals.get("account_number") or "").strip()
        cif_no = (vals.get("cif_number") or "").strip()
        fayda_no = (vals.get("fayda_number") or "").strip()
        phone_no = (vals.get("partner_phone") or vals.get("partner_phone_secondary") or "").strip()

        query_val = account_no or cif_no or fayda_no or phone_no
        if not query_val:
            return {
                "success": False,
                "found": False,
                "message": _("Please enter an Account Number, Phone, CIF, or Fayda ID before searching Finacle CBS."),
                "data": {},
            }

        if account_no:
            id_type = "account"
            q = account_no
        elif cif_no:
            id_type = "cif"
            q = cif_no
        elif fayda_no:
            id_type = "fayda"
            q = fayda_no
        else:
            id_type = "phone"
            q = phone_no

        dummy = self.new({
            "account_number": account_no,
            "cif_number": cif_no,
            "fayda_number": fayda_no,
            "partner_phone": phone_no,
            "customer_status": vals.get("customer_status"),
            "customer_type": vals.get("customer_type"),
        })
        partner, msg = dummy._lookup_and_apply_cbs(q, id_type, mark_searched=True)

        is_cbs_verified = bool(
            partner and (dummy.cbs_lookup_status == "verified" or partner.account_number or partner.cif_number)
        )
        res_data = {
            "cbs_searched": True,
            "cbs_lookup_status": "verified" if is_cbs_verified else "not_found",
        }
        if partner:
            res_data["partner_id"] = partner.id
            cand_name = dummy.customer_name or partner.name
            if self._is_valid_customer_name(cand_name, (phone_no, partner.phone)):
                res_data["customer_name"] = cand_name
            res_data["customer_status"] = "existing" if is_cbs_verified else "new"
            acct = partner.account_number or dummy.account_number
            if acct:
                res_data["account_number"] = acct
            cif = partner.cif_number or dummy.cif_number
            if cif:
                res_data["cif_number"] = cif
            fayda = getattr(partner, "fayda_number", False) or dummy.fayda_number
            if fayda:
                res_data["fayda_number"] = fayda
            phone = partner.phone or dummy.partner_phone
            if phone:
                res_data["partner_phone"] = phone
            if is_cbs_verified:
                if partner.account_type or dummy.account_type:
                    res_data["account_type"] = partner.account_type or dummy.account_type
                if partner.account_status or dummy.account_status:
                    res_data["account_status"] = partner.account_status or dummy.account_status
            if dummy.customer_type in ("internal", "external"):
                res_data["customer_type"] = dummy.customer_type
            elif getattr(partner, "customer_type", False) in ("internal", "external"):
                res_data["customer_type"] = partner.customer_type
        else:
            res_data["cbs_lookup_status"] = "not_found"
            res_data["customer_status"] = "new"
            res_data["customer_type"] = "external"

        return {
            "success": True,
            "found": is_cbs_verified,
            "message": msg or (_("Finacle CBS lookup completed.") if is_cbs_verified else _("No record found in Finacle CBS. Customer marked as New Customer / Prospect.")),
            "data": res_data,
        }

    def action_lookup_cbs_account(self):

        """Lookup customer profile from Core Banking (CBS / Finacle) or CRM."""

        self.ensure_one()

        phone_val = (self.partner_phone or "").strip() or (self.partner_phone_secondary or "").strip()

        account_val = (self.account_number or "").strip()

        phone_filled_no_account = bool(phone_val and not account_val)

        query_val = (

            self.account_number

            or self.cif_number

            or self.fayda_number

            or self.partner_phone

            or self.partner_phone_secondary

            or (self.partner_id and (self.partner_id.account_number or self.partner_id.cif_number or self.partner_id.phone))

        )

        if not query_val:

            return {

                "type": "ir.actions.client",

                "tag": "display_notification",

                "params": {

                    "title": _("Core Banking (Finacle) Lookup"),

                    "message": _("Please enter an Account Number, CIF, Fayda ID, or Phone to query Finacle CBS."),

                    "type": "warning",

                    "sticky": False,

                },

            }

        q = str(query_val).strip()

        id_type = "account"

        if self.account_number and self.account_number.strip() == q:

            id_type = "account"

        elif self.cif_number and self.cif_number.strip() == q:

            id_type = "cif"

        elif self.fayda_number and self.fayda_number.strip() == q:

            id_type = "fayda"

        elif (self.partner_phone and self.partner_phone.strip() == q) or (self.partner_phone_secondary and self.partner_phone_secondary.strip() == q):

            id_type = "phone"

        partner, msg = self._lookup_and_apply_cbs(q, id_type, mark_searched=True)

        if partner:

            is_cbs_verified = bool(self.cbs_lookup_status == "verified" or partner.account_number or partner.cif_number)
            vals = self._apply_customer_profile(partner, cbs_verified=is_cbs_verified)

            if phone_filled_no_account and not partner.account_number:

                vals["customer_status"] = "new"

                vals["customer_type"] = "external"

                self.customer_status = "new"

                self.customer_type = "external"

            vals["cbs_searched"] = True
            self.sudo().write(vals)

            self._sync_customer_type_id()

            if not is_cbs_verified:
                return {
                    "type": "ir.actions.client",
                    "tag": "display_notification",
                    "params": {
                        "title": _("Finacle CBS Lookup"),
                        "message": msg or _("Matched local contact %s, but no Core Banking account was found in Finacle CBS.") % partner.name,
                        "type": "info",
                        "sticky": False,
                        "next": {"type": "ir.actions.client", "tag": "reload"},
                    },
                }

            return {

                "type": "ir.actions.client",

                "tag": "display_notification",

                "params": {

                    "title": _("Finacle CBS Verified"),

                    "message": _("Customer profile for %s (A/C: %s, CIF: %s, Age: %s, District: %s) verified: %s") % (

                        partner.name, partner.account_number or "N/A", partner.cif_number or "N/A",

                        partner.age or "N/A", partner.district_name or "N/A", msg

                    ),

                    "type": "success",

                    "sticky": False,

                    "next": {"type": "ir.actions.client", "tag": "reload"},

                },

            }

        else:

            self.cbs_lookup_status = "not_found"

            if phone_filled_no_account:

                vals = {

                    "customer_status": "new",

                    "customer_type": "external",

                    "cbs_lookup_status": "not_found",

                }

                self.customer_status = "new"

                self.customer_type = "external"

                vals["cbs_searched"] = True
                self.sudo().write(vals)

                self._sync_customer_type_id()

                return {

                    "type": "ir.actions.client",

                    "tag": "display_notification",

                    "params": {

                        "title": _("Finacle CBS Lookup"),

                        "message": _("No Core Banking account found for phone %s. Customer status set to New Customer / Prospect (External Customer).") % phone_val,

                        "type": "info",

                        "sticky": False,

                        "next": {"type": "ir.actions.client", "tag": "reload"},

                    },

                }

            return {

                "type": "ir.actions.client",

                "tag": "display_notification",

                "params": {

                    "title": _("Finacle CBS Lookup"),

                    "message": msg or (_("No customer found in Core Banking matching identifier: %s.") % q),

                    "type": "warning",

                    "sticky": False,

                },

            }

    def action_format_inquiry_description(self):

        """Synthesize agent caller notes into clean, readable plain text ticket description."""

        self.ensure_one()

        sections = []

        if self.inquiry_summary:

            sections.append(f"Customer Issue Summary: {self.inquiry_summary.strip()}")

        if self.customer_request_details:

            sections.append(f"Inquiry / Request Details:\n{self.customer_request_details.strip()}")

        if self.agent_action_taken:

            sections.append(f"Initial Agent Response / Guidance:\n{self.agent_action_taken.strip()}")

        if self.escalated_agent_response:

            sections.append(f"Escalated Agent Response:\n{self.escalated_agent_response.strip()}")

        if sections:

            formatted_text = "\n\n".join(sections)

            current = (self.description or "").strip()

            # Clean any legacy raw html tags from current description

            clean_current = re.sub(r'<[^>]+>', '\n', current).strip()

            clean_current = re.sub(r'\n{3,}', '\n\n', clean_current)

            if clean_current:

                self.description = f"{clean_current}\n\n{formatted_text}"

            else:

                self.description = formatted_text

            return {

                "type": "ir.actions.client",

                "tag": "display_notification",

                "params": {

                    "title": _("Inquiry Structured"),

                    "message": _("Formatted inquiry details appended as plain text."),

                    "type": "success",

                    "sticky": False,

                },

            }

    def action_assign_contact_center_agent_to_me(self):

        """Assign current user's employee as the Contact Center / Frontline Agent."""

        self.ensure_one()

        emp = self.env["hr.employee"].sudo().search([("user_id", "=", self.env.uid)], limit=1)

        if emp:

            self.contact_center_agent_id = emp.id

        return True

    def action_load_kb_sop_to_notes(self):

        """Pull Knowledge Base Article response / guidelines directly into Agent Response."""

        self.ensure_one()

        sop_text = ""

        article_title = ""

        if self.kb_article_id:

            sop_text = self.kb_article_id.agent_response or self.kb_article_id.content or ""

            article_title = self.kb_article_id.name

        elif self.service_sub_category_id and self.service_sub_category_id.resolution_sop:

            sop_text = self.service_sub_category_id.resolution_sop

            article_title = self.service_sub_category_id.name

        else:

            # Auto-search matching Knowledge Base article

            domain = [("state", "=", "published")]

            if self.service_sub_category_id:

                domain.append(("sub_category_id", "=", self.service_sub_category_id.id))

            elif self.service_id:

                domain.append(("service_id", "=", self.service_id.id))

            elif self.service_family_id:

                domain.append(("service_family_id", "=", self.service_family_id.id))

            match = self.env["helpdesk.knowledge.article"]._find_for_ticket(self) or self.env["helpdesk.knowledge.article"].search(domain, limit=1)

            if match:

                self.kb_article_id = match.id

                sop_text = match.content or ""

                article_title = match.name

        if not sop_text:

            return {

                "type": "ir.actions.client",

                "tag": "display_notification",

                "params": {

                    "title": _("Knowledge Base Lookup"),

                    "message": _("No matching Knowledge Base response found. Please select an article or enter guidance."),

                    "type": "warning",

                    "sticky": False,

                },

            }

        # Convert HTML content to clean plain text for agent response

        clean_text = tools.html2plaintext(sop_text).strip()

        existing_text = self.escalated_agent_response if self.is_escalated else self.agent_action_taken

        formatted_notes = f"--- [KB: {article_title}] ---\n{clean_text}" if existing_text else clean_text

        if self.is_escalated:

            if self.escalated_agent_response:

                self.escalated_agent_response = self.escalated_agent_response + "\n\n" + formatted_notes

            else:

                self.escalated_agent_response = formatted_notes

        else:

            if self.agent_action_taken:

                self.agent_action_taken = self.agent_action_taken + "\n\n" + formatted_notes

            else:

                self.agent_action_taken = formatted_notes

        return {

            "type": "ir.actions.client",

            "tag": "display_notification",

            "params": {

                "title": _("Response Loaded from Knowledge Base"),

                "message": _("Knowledge Base response loaded into %s.") % (_("Escalated Agent Response") if self.is_escalated else _("Agent Response")),

                "type": "success",

                "sticky": False,

            },

        }

    def action_publish_notes_to_kb(self):

        """Publish Contact Center Assistant Notes into a new Knowledge Base Article."""

        self.ensure_one()

        title = self.inquiry_summary or self.display_name

        if not title:

            raise UserError(_("Please provide a Customer Issue Summary or Ticket Title before publishing to Knowledge Base."))

        content_parts = []

        if self.customer_request_details:

            details_html = tools.html_escape(self.customer_request_details).replace("\n", "<br/>")

            content_parts.append(f"<h3>Customer Inquiry / Issue Context</h3><p>{details_html}</p>")

        if self.is_escalated and self.escalated_agent_response:

            action_html = tools.html_escape(self.escalated_agent_response.strip()).replace("\n", "<br/>")

            content_parts.append(f"<h3>Escalated Specialist Resolution</h3><p>{action_html}</p>")

            if self.agent_action_taken:

                escalater_html = tools.html_escape(self.agent_action_taken.strip()).replace("\n", "<br/>")

                content_parts.append(f"<h3>Initial Agent Response (Escalater)</h3><p>{escalater_html}</p>")

        elif self.agent_action_taken:

            action_html = tools.html_escape(self.agent_action_taken).replace("\n", "<br/>")

            content_parts.append(f"<h3>Standard Resolution Steps / Guidance</h3><p>{action_html}</p>")

        elif self.description:

            content_parts.append(f"<h3>Resolution Description</h3>{self.description}")

        if not content_parts:

            raise UserError(_("Please enter Action Taken / Resolution Notes before publishing to Knowledge Base."))

        meta_info = f"<hr/><p><small><em>Authored from Ticket {self.display_name} on {fields.Datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</em></small></p>"

        full_content = "".join(content_parts) + meta_info

        author_user = self.user_id or self.env.user

        emp = self.env["hr.employee"].sudo().search([("user_id", "=", author_user.id)], limit=1)

        authoring_ou = self.operating_unit_id or (emp.default_operating_unit_id if emp else False)

        res_agent_response = (self.escalated_agent_response if self.is_escalated and self.escalated_agent_response else self.agent_action_taken) or ""

        article = self.env["helpdesk.knowledge.article"].create({

            "name": title,

            "agent_response": res_agent_response.strip(),

            "service_family_id": self.service_family_id.id if self.service_family_id else False,

            "service_id": self.service_id.id if self.service_id else False,

            "sub_category_id": self.service_sub_category_id.id if self.service_sub_category_id else False,

            "operating_unit_id": authoring_ou.id if authoring_ou else False,

            "tag_ids": [(6, 0, self.tag_ids.ids)] if self.tag_ids else False,

            "author_id": author_user.id,

            "content": full_content,

            "state": "published",

        })

        self.kb_article_id = article.id

        # Post chatter note

        self.message_post(

            body=_("<strong>Bookmarked Knowledge Base Article Created:</strong> <a href='#id=%s&amp;model=helpdesk.knowledge.article'>%s</a>") % (article.id, article.name),

            subtype_xmlid="mail.mt_note",

        )

        return {

            "name": _("Knowledge Base Article"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.knowledge.article",

            "res_id": article.id,

            "view_mode": "form",

            "target": "current",

        }

    def action_escalate_to_level_2(self, target_team_id=None, target_user_id=None, reason=None):

        """Escalate ticket to 2nd Level Work Unit and activate OLA tracking."""

        self.ensure_one()


        now = fields.Datetime.now()

        vals = {

            "is_escalated": True,

            "escalation_level": 2 if self.escalation_level < 2 else self.escalation_level,

            "escalation_date": now,

            "last_escalation_date": now,

            "ola_status": "in_progress",

        }

        if target_team_id:

            vals["escalated_to_team_id"] = target_team_id.id if hasattr(target_team_id, "id") else target_team_id

            vals["team_id"] = target_team_id.id if hasattr(target_team_id, "id") else target_team_id

        if target_user_id:

            vals["escalated_to_user_id"] = target_user_id.id if hasattr(target_user_id, "id") else target_user_id

            vals["user_id"] = target_user_id.id if hasattr(target_user_id, "id") else target_user_id

        if reason:

            vals["escalation_reason"] = reason

        # Compute OLA deadline

        sdt = self.ola_sdt_hours or (self.service_id.default_sdt_hours if self.service_id else 24.0)

        vals["ola_deadline"] = now + timedelta(hours=sdt)

        self.write(vals)

        # Log Escalation History

        target_team_rec = self.env["helpdesk.ticket.team"].browse(vals.get("escalated_to_team_id")) if vals.get("escalated_to_team_id") else False

        target_user_rec = self.env["res.users"].browse(vals.get("escalated_to_user_id")) if vals.get("escalated_to_user_id") else False

        self.env["helpdesk.ticket.escalation.history"].sudo().create({

            "ticket_id": self.id,

            "escalation_level": 2,

            "previous_user_id": self.user_id.id if self.user_id else False,

            "new_user_id": target_user_rec.id if target_user_rec else (target_team_rec.user_id.id if target_team_rec and target_team_rec.user_id else False),

            "escalation_datetime": now,

            "sla_deadline": self.sla_deadline,

            "new_sla_deadline": vals["ola_deadline"],

            "is_ceo_level": False,

            "reason": _("2nd Level Work Unit Escalation: %s") % (reason or _("Transferred to specialized 2nd level unit")),

        })

        # Notify 2nd level team / user

        recipient = self.escalated_to_user_id or (self.escalated_to_team_id.user_id if self.escalated_to_team_id else False)

        if recipient and recipient.partner_id:

            author_name = self.env.user.name or _("System")

            team_or_user = self.escalated_to_team_id.name if self.escalated_to_team_id else recipient.name

            subject = _('"%s: 2nd Level Escalation" assigned to you') % self.display_name

            items = [

                (_("Document"), f'"{self.display_name}" ({_("Helpdesk Ticket")})'),

                (_("Escalated To"), team_or_user),

                (_("Reason"), reason or _("Requires 2nd-level specialized resolution")),

                (_("Service"), self.service_id.name if self.service_id else _("General")),

                (_("OLA Deadline"), str(vals.get("ola_deadline", ""))),

            ]

            body = self._format_ticket_notification_body(

                recipient_name=recipient.name,

                action_statement=_("%s has just escalated the following ticket to you") % author_name,

                items=items,

            )

            self.message_notify(

                partner_ids=[recipient.partner_id.id],

                subject=subject,

                body=body,

                email_layout_xmlid="mail.mail_notification_light",

            )

        return True

    def action_escalate_to_level_3(self, target_team_id=None, target_user_id=None, reason=None):

        """Escalate ticket to 3rd Level Executive Committee / Vendor Support / Specialist Taskforce."""

        self.ensure_one()


        now = fields.Datetime.now()

        team_id_val = target_team_id.id if hasattr(target_team_id, "id") else target_team_id

        user_id_val = target_user_id.id if hasattr(target_user_id, "id") else target_user_id

        vals = {

            "is_escalated": True,

            "is_level_3_escalated": True,

            "escalation_level": 3,

            "level_3_escalation_date": now,

            "level_3_escalation_reason": reason or "",

            "last_escalation_date": now,

            "ola_status": "in_progress",

            "priority": "3",  # Critical Priority for 3rd level escalation

        }

        if team_id_val:

            vals["escalated_to_level_3_team_id"] = team_id_val

            vals["team_id"] = team_id_val

        if user_id_val:

            vals["escalated_to_level_3_user_id"] = user_id_val

            vals["user_id"] = user_id_val

        if reason:

            vals["escalation_reason"] = reason

        # Extend OLA deadline for 3rd level resolution

        sdt = (self.ola_sdt_hours or 24.0) * 1.5

        vals["ola_deadline"] = now + timedelta(hours=sdt)

        self.write(vals)

        # Log Escalation History

        target_team_rec = self.env["helpdesk.ticket.team"].browse(team_id_val) if team_id_val else False

        target_user_rec = self.env["res.users"].browse(user_id_val) if user_id_val else False

        self.env["helpdesk.ticket.escalation.history"].sudo().create({

            "ticket_id": self.id,

            "escalation_level": 3,

            "previous_user_id": self.user_id.id if self.user_id else False,

            "new_user_id": target_user_rec.id if target_user_rec else (target_team_rec.user_id.id if target_team_rec and target_team_rec.user_id else False),

            "escalation_datetime": now,

            "sla_deadline": self.sla_deadline,

            "new_sla_deadline": vals["ola_deadline"],

            "is_ceo_level": bool(target_team_rec and target_team_rec.team_tier in ("level_3_executive", "ethics_compliance")),

            "reason": _("3rd Level Escalation: %s") % (reason or _("Escalated to Executive / External Vendor Taskforce")),

        })

        # Post Chatter Note

        author_name = self.env.user.name or _("System")

        target_str = target_team_rec.name if target_team_rec else (target_user_rec.name if target_user_rec else _("3rd Level Unit"))

        msg = _(

            "<strong>🚨 Escalated to 3rd Level Executive / Vendor Unit</strong><br/>"

            "<b>Escalated By:</b> %s<br/>"

            "<b>Target 3rd Level Unit:</b> %s<br/>"

            "<b>Reason &amp; Findings:</b> %s<br/>"

            "<b>OLA Extension:</b> Extended to %s"

        ) % (author_name, target_str, reason or _("Executive intervention required"), vals["ola_deadline"])

        self.message_post(body=msg, subtype_xmlid="mail.mt_comment")

        # Send Discuss Notification to 3rd level recipient

        recipient = target_user_rec or (target_team_rec.user_id if target_team_rec else False)

        if recipient and recipient.partner_id:

            subject = _('"[3rd Level Escalation] %s" assigned for Executive Resolution') % self.display_name

            items = [

                (_("Document"), f'"{self.display_name}" ({_("Helpdesk Ticket")})'),

                (_("Escalated To (3rd Level)"), target_str),

                (_("Reason"), reason or _("Requires executive / vendor resolution")),

                (_("Service"), self.service_id.name if self.service_id else _("General")),

                (_("OLA Deadline"), str(vals["ola_deadline"])),

            ]

            body = self._format_ticket_notification_body(

                recipient_name=recipient.name,

                action_statement=_("%s has escalated this ticket to 3rd Level Executive Resolution") % author_name,

                items=items,

            )

            self.message_notify(

                partner_ids=[recipient.partner_id.id],

                subject=subject,

                body=body,

                email_layout_xmlid="mail.mail_notification_light",

            )

        return True

    @api.depends_context("uid")

    @api.depends("create_uid")

    def _compute_is_creator_viewing(self):

        uid = self.env.uid

        for ticket in self:

            ticket.is_creator_viewing = ticket.create_uid.id == uid

    @api.depends_context("uid")

    @api.depends("create_uid", "contact_center_agent_id", "is_rejected", "stage_id.name")

    def _compute_can_act_on_rejected(self):

        uid = self.env.uid

        for ticket in self:

            cc_user = ticket.sudo().contact_center_agent_id.user_id if ticket.sudo().contact_center_agent_id else False

            is_creator = (

                ticket.create_uid.id == uid

                or (cc_user and cc_user.id == uid)

                or self.env.user.has_group("bunna_helpdesk.group_helpdesk_manager")

                or self.env.is_admin()

            )

            is_rejected_stage = bool(ticket.stage_id and "reject" in (ticket.stage_id.name or "").lower())

            ticket.can_act_on_rejected = is_creator and (ticket.is_rejected or is_rejected_stage)

    @api.depends("stage_id.name", "closed", "is_rejected")

    def _compute_is_closed_or_resolved(self):

        for ticket in self:

            stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""

            ticket.is_closed_or_resolved = (

                ticket.closed

                or ticket.is_rejected

                or any(term in stage_name for term in ("cancel", "reject", "done", "resolved", "close"))

            )

    @api.depends("stage_id.name", "stage_id.closed")

    def _compute_is_resolved(self):

        for ticket in self:

            stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""

            ticket.is_resolved = (

                not ticket.stage_id.closed

                and any(w in stage_name for w in ("resolve", "resolved"))

            )

    @api.depends_context("uid")

    @api.model
    def _is_true_helpdesk_admin(self, user=None):
        """Return True only for OdooBot/Admin (1, 2) or Helpdesk Administrator without a lower explicit role."""
        user = user or self.env.user
        if not user:
            return False
        if self.env.su or user.id in (1, 2):
            return True
        if user.has_group("bunna_helpdesk.group_helpdesk_manager"):
            return True
        role = getattr(user, "helpdesk_role", "") or ""
        if role and role != "admin":
            return False
        return (
            user.has_group("base.group_erp_manager")
            or user.has_group("base.group_system")
            or user._is_admin()
        )

    def _is_locked_by_auto_escalation(self, user=None):
        """Return True if ticket is escalated to another assignee and user is locked from acting on it."""
        self.ensure_one()
        user = user or self.env.user
        if self.env.su or not user or user.id == 1:
            return False
        if self._is_true_helpdesk_admin(user):
            return False
        stage_name = (self.stage_id.name or "").lower() if self.stage_id else ""
        if self.is_rejected or "reject" in stage_name:
            return False
        t_sudo = self.sudo()
        is_auto_or_esc = bool(
            t_sudo.is_sla_expired
            or t_sudo.is_escalated
            or "escalat" in stage_name
        )
        if not is_auto_or_esc:
            return False
        if t_sudo.user_id and t_sudo.user_id.id != user.id:
            return True
        return any(
            h.previous_user_id
            and h.previous_user_id.id == user.id
            and h.new_user_id
            and h.new_user_id.id != user.id
            for h in t_sudo.escalation_history_ids
        )

    def _check_escalation_action_allowed(self, action_label=None):
        """Raise UserError if an escalated ticket is locked for the current user."""
        for ticket in self:
            if ticket._is_locked_by_auto_escalation():
                assignee_name = ticket.sudo().user_id.name if ticket.sudo().user_id else _("a higher authority")
                action_text = action_label or _("perform actions on")
                raise UserError(_(
                    "Ticket '%s' has already been escalated to %s. You cannot %s this ticket anymore."
                ) % (ticket.number or ticket.name, assignee_name, action_text))

    @api.depends_context("uid")
    @api.depends("is_sla_expired", "is_escalated", "user_id", "is_rejected", "stage_id.name", "escalation_history_ids")
    def _compute_is_auto_escalation_locked(self):
        for ticket in self:
            ticket.is_auto_escalation_locked = ticket._is_locked_by_auto_escalation()

    @api.depends_context("uid")
    @api.depends("is_escalated", "is_sla_expired", "user_id", "is_ceo_escalated", "closed", "is_rejected", "stage_id.name")

    def _compute_can_escalate(self):

        user = self.env.user

        current_uid = user.id

        is_admin_or_mgr = self._is_true_helpdesk_admin(user)

        for ticket in self:

            if ticket._is_locked_by_auto_escalation(user):
                ticket.can_escalate = False
                continue

            stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""

            is_creator = ticket.create_uid.id == current_uid

            # Rejected tickets: only creator can escalate to re-route the ticket

            if ticket.is_rejected or any(term in stage_name for term in ("reject",)):

                ticket.can_escalate = is_creator or is_admin_or_mgr

                continue

            if (

                ticket.is_ceo_escalated

                or any(term in stage_name for term in ("cancel",))

            ):

                ticket.can_escalate = False

                continue

            if not ticket.is_escalated:

                ticket.can_escalate = True

            else:

                # Already escalated: current assignee or admin/manager can

                # escalate further — allowing unlimited chain (2nd, 3rd, Nth level).

                ticket.can_escalate = is_admin_or_mgr or bool(ticket.user_id and ticket.user_id.id == current_uid)

    def action_already_escalated(self):

        """No-op action for the disabled 'Escalated' state button."""

        self.ensure_one()

        return False

    def action_open_cancel_wizard(self):

        """Open wizard to enter cancellation reason."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("cancel"))

        if self.env.user.id != 1 and self._is_new_stage(self.stage_id):

            self._check_mandatory_fields_before_leaving_new(_("Cancelled"))

        return {

            "name": _("Cancel Ticket"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.cancel.wizard",

            "view_mode": "form",

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

            },

        }

    def action_set_pending(self, reason, notes=""):

        """Move ticket to Pending stage with a captured reason and audit note."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("place on pending"))

        pending_stage = self.env["helpdesk.ticket.stage"].search(

            ["|", ("name", "ilike", "pending"), ("name", "ilike", "in progress"), ("closed", "=", False)], limit=1

        )

        if not pending_stage:

            pending_stage = self.env["helpdesk.ticket.stage"].create({

                "name": "In Progress",

                "sequence": 4,

                "closed": False,

                "fold": False,

            })

        vals = {

            "stage_id": pending_stage.id,

            "pending_reason": str(reason).strip() if reason else "Pending Resolution",

            "pending_reason_details": str(notes).strip() if notes else "",

            "pending_date": fields.Datetime.now(),

            "is_audit_approved": False,

            "is_under_review": False,

            "is_resolved": False,

        }

        self.write(vals)

        reason_msg = f"<br/>• <strong>Pending Reason:</strong> {reason.strip()}" if reason else ""

        notes_msg = f"<br/>• <strong>Details &amp; Findings:</strong> {notes.strip()}" if notes else ""

        self.message_post(

            body=f"<div><strong>⏸️ Ticket Placed on Pending</strong><br/>"

                 f"• <strong>Updated By:</strong> {self.env.user.name}"

                 f"{reason_msg}{notes_msg}</div>",

            subtype_xmlid="mail.mt_note",

        )

        return True

    def action_open_pending_wizard(self):

        """Open wizard to enter pending reason."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("place on pending"))

        if self.env.user.id != 1 and self._is_new_stage(self.stage_id):

            self._check_mandatory_fields_before_leaving_new(_("Pending"))

        return {

            "name": _("Ticket Pending - Escalated Pending Resolution"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.pending.wizard",

            "views": [[False, "form"]],

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

                "default_target_stage_id": self.stage_id.id,

            },

        }

    def action_cancel_ticket(self, reason=None):

        """Allow users to cancel a ticket with a required reason."""

        cancel_stage = self.env["helpdesk.ticket.stage"].search(

            [("name", "ilike", "cancel")], limit=1

        )

        if not cancel_stage:

            cancel_stage = self.env["helpdesk.ticket.stage"].search(

                [("closed", "=", True)], limit=1

            )

        for ticket in self:

            ticket._check_escalation_action_allowed(_("cancel"))

            vals = {
                "is_audit_approved": False,
                "is_under_review": False,
            }

            if reason:

                vals["cancel_reason"] = str(reason).strip()

            if cancel_stage:

                vals["stage_id"] = cancel_stage.id

            ticket.with_context(bypass_stage_guard=True).write(vals)

            reason_msg = f"<br/>• <strong>Reason:</strong> {reason.strip()}" if reason else ""

            ticket.message_post(

                body=f"<div><strong>🚫 Ticket Cancelled</strong><br/>"

                     f"• <strong>Cancelled By:</strong> {self.env.user.name}"

                     f"{reason_msg}</div>",

                subtype_xmlid="mail.mt_note",

                body_is_html=True,

            )

        return True

    def _is_reopenable_ticket(self):
        """Return True only for Resolved, Rejected, Cancelled, or Closed tickets."""
        self.ensure_one()
        stage_name = (self.stage_id.name or "").lower() if self.stage_id else ""
        return (
            self.closed
            or bool(self.stage_id and self.stage_id.closed)
            or self.is_rejected
            or any(term in stage_name for term in ("done", "resolv", "clos", "reject", "cancel"))
        )

    def action_open_reopen_wizard(self):

        """Open wizard to enter reopen reason."""
        self.ensure_one()
        self._check_escalation_action_allowed(_("reopen"))
        if not self._is_reopenable_ticket():
            raise UserError(_(
                "Ticket '%s' is in stage '%s'. Only Resolved, Rejected, Cancelled, or Closed tickets can be reopened."
            ) % (self.number or self.name, self.stage_id.name or _("No Stage")))

        self.ensure_one()

        return {

            "name": _("Reopen Ticket"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.reopen.wizard",

            "view_mode": "form",

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

            },

        }

    def action_open_escalate_wizard(self):

        """Open the Hierarchical Escalation Wizard."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("escalate"))

        if self.env.user.id != 1 and self._is_new_stage(self.stage_id):

            self._check_mandatory_fields_before_leaving_new(_("Escalated"))

        stage_name = (self.stage_id.name or "").lower() if self.stage_id else ""

        is_rejected_ticket = self.is_rejected or any(term in stage_name for term in ("reject",))

        is_resolved_ticket = any(term in stage_name for term in ("resolve", "resolved", "done"))

        is_closed_ticket = self.closed or (self.stage_id and self.stage_id.closed) or any(term in stage_name for term in ("close", "closed"))

        if is_resolved_ticket:

            raise UserError(_("Ticket '%s' is marked as Resolved. You must first Reopen the ticket before it can be escalated.") % (self.number or self.name))

        if is_closed_ticket:

            raise UserError(_("Ticket '%s' is Closed. You must first Reopen the ticket before it can be escalated.") % (self.number or self.name))

        if is_rejected_ticket:

            raise UserError(_("Ticket '%s' is Rejected. You must first Reopen the ticket before it can be escalated.") % (self.number or self.name))

        if any(term in stage_name for term in ("cancel", "cancelled")):

            raise UserError(_("Ticket '%s' is Cancelled. You must first Reopen the ticket before it can be escalated.") % (self.number or self.name))

        user = self.env.user

        is_admin_or_mgr = self._is_true_helpdesk_admin(user)

        if not self.can_escalate and not self.can_act_on_rejected and not is_admin_or_mgr:

            if self.is_escalated and self.user_id and self.user_id.id == self.env.uid:

                # Current assignee on an escalated ticket is always allowed to escalate further

                pass

            else:

                raise UserError(_("You are not eligible to escalate this ticket."))

        current_role = (self.user_id.helpdesk_role if self.user_id else False) or getattr(self.env.user, "helpdesk_role", False) or ""

        default_type = "back_line"

        if current_role in ("contact_center", "support"):

            default_type = "front_line"

        elif not self.user_id or current_role in ("front_line", "frontend", "officer"):

            default_type = "back_line"

        elif current_role in ("back_line", "backend", "senior_principal", "fullstack", "database", "qa"):

            default_type = "team_leader"

        elif current_role in ("team_leader", "supervisor", "manager"):

            default_type = "directorate"

        elif current_role in ("directorate", "director"):

            default_type = "deputy_chief"

        elif current_role in ("deputy_chief", "deputy_cto"):

            default_type = "chief"

        elif current_role in ("chief", "cido"):

            default_type = "ceo"

        return {

            "name": _("Escalate Ticket"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.escalate.wizard",

            "view_mode": "form",

            "views": [(False, "form")],

            "target": "new",

            "context": {

                "active_id": self.id,

                "default_ticket_id": self.id,

                "default_escalation_type": default_type,

            },

        }

    def action_open_escalate_level_3_wizard(self):

        """Open the Executive / Directorate Escalation Wizard."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("escalate"))

        return {

            "name": _("Escalate Ticket to Directorate / Deputy Chief"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.escalate.wizard",

            "view_mode": "form",

            "views": [(False, "form")],

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

                "default_escalation_type": "directorate",

            },

        }

    def action_open_escalate_chief_wizard(self):

        """Open the Chief Escalation Wizard."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("escalate"))

        return {

            "name": _("Escalate Ticket to Chief Officer (C-Level / CIDO)"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.escalate.wizard",

            "view_mode": "form",

            "views": [(False, "form")],

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

                "default_escalation_type": "chief",

            },

        }

    def action_open_escalate_ceo_wizard(self):

        """Open the CEO Escalation Wizard."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("escalate"))

        return {

            "name": _("Escalate Ticket to Chief Executive Officer (CEO)"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.escalate.wizard",

            "view_mode": "form",

            "views": [(False, "form")],

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

                "default_escalation_type": "ceo",

            },

        }

    def _get_current_escalation_employee(self):

        """







        Identify the hr.employee record of the current escalation recipient / assignee







        responsible for escalating the ticket to the next level.







        """

        self.ensure_one()

        emp_obj = self.env["hr.employee"].sudo()

        if self.user_id:

            emp = emp_obj.search([("user_id", "=", self.user_id.id)], limit=1)

            if emp:

                return emp

        if self.escalated_to_user_id:

            emp = emp_obj.search([("user_id", "=", self.escalated_to_user_id.id)], limit=1)

            if emp:

                return emp

        cc_agent = self.sudo().contact_center_agent_id

        if cc_agent:

            return cc_agent

        if self.create_uid and not self.create_uid.share:

            emp = emp_obj.search([("user_id", "=", self.create_uid.id)], limit=1)

            if emp:

                return emp

        return emp_obj.search([("user_id", "=", self.env.user.id)], limit=1)

    def _get_manager_escalation_target(self, current_emp, escalation_type):

        """







        Determine the eligible next manager through the organizational reporting hierarchy (parent_id)







        from Team Leader upwards:







        - Team Leader -> Director: Director must be the team leader's direct manager.







        - Director -> Chief: Chief must be the director's direct manager.







        - Chief -> Higher Manager (CEO): Higher manager must be the chief's direct manager (or top of hierarchy).







        - Direct Bypass (team_leader_to_deputy_chief): 2nd-level manager of the team leader.















        Returns: (manager_emp, manager_user, manager_rel_string, error_message)







        """

        MANAGER_STAGES = {

            "directorate": "Director",

            "director": "Director",

            "other_directorate": "Director",

            "deputy_chief": "Deputy Chief / Chief",

            "chief": "Chief",

            "other_deputy_chief_chief": "Chief",

            "ceo": "Higher-Level Manager (CEO)",

            "other_ceo": "Higher-Level Manager (CEO)",

            "team_leader_to_deputy_chief": "Deputy Chief (Direct Bypass)",

        }

        if escalation_type not in MANAGER_STAGES:

            return None, None, "", None

        stage_title = MANAGER_STAGES[escalation_type]

        if not current_emp:

            return None, None, "", _("Cannot identify the current assignee's employee record in the HR organizational hierarchy.")

        target_emp = False

        rel = ""

        if escalation_type in ("directorate", "director", "other_directorate"):

            is_tl = (
                getattr(current_emp.user_id, "helpdesk_role", "") in ("team_leader", "manager", "supervisor", "admin")
                or current_emp.user_id.has_group("bunna_helpdesk.group_helpdesk_team_leader")
                or (self.escalation_level or 0) >= 3
            )

            if is_tl or not current_emp.parent_id or not current_emp.parent_id.parent_id:

                target_emp = current_emp.parent_id

                rel = f"Director: Direct organizational manager of Team Leader '{current_emp.name}'"

            else:

                target_emp = current_emp.parent_id.parent_id

                rel = f"Director: Manager of Team Leader '{current_emp.parent_id.name}' (reporting manager of '{current_emp.name}')"

            if not target_emp:

                return None, None, "", _("Cannot escalate to Director: Employee '%s' does not have a reporting manager assigned in the organizational hierarchy.") % current_emp.name

        elif escalation_type in ("deputy_chief", "chief", "other_deputy_chief_chief", "team_leader_to_deputy_chief"):

            is_dir = (
                getattr(current_emp.user_id, "helpdesk_role", "") in ("directorate", "director")
                or current_emp.user_id.has_group("bunna_helpdesk.group_helpdesk_director")
                or (self.escalation_level or 0) >= 4
            )

            is_tl = getattr(current_emp.user_id, "helpdesk_role", "") in ("team_leader", "manager", "supervisor", "admin")

            if is_dir:

                target_emp = current_emp.parent_id

                rel = f"Chief: Direct organizational manager of Director '{current_emp.name}'"

            elif is_tl and current_emp.parent_id:

                target_emp = current_emp.parent_id.parent_id or current_emp.parent_id

                dir_name = current_emp.parent_id.name

                rel = f"Chief: Manager of Director '{dir_name}' (reporting manager of Team Leader '{current_emp.name}')"

            else:

                curr = current_emp

                for _i in range(3):

                    if curr and curr.parent_id:

                        curr = curr.parent_id

                target_emp = curr or current_emp.parent_id

                rel = f"Chief: Higher-level manager in organizational reporting hierarchy from '{current_emp.name}'"

            if not target_emp:

                return None, None, "", _("Cannot escalate to Chief: Employee '%s' does not have a reporting manager assigned in the organizational hierarchy.") % current_emp.name

        elif escalation_type in ("ceo", "other_ceo"):

            curr = current_emp

            chain = [curr]

            while curr and curr.parent_id:

                curr = curr.parent_id

                chain.append(curr)

            if len(chain) > 1:

                target_emp = chain[-1]

                via_name = chain[-2].name if len(chain) > 2 else current_emp.name

                rel = f"Higher-Level Manager (CEO): Top executive in reporting chain from '{current_emp.name}' via '{via_name}'"

            else:

                target_emp = False

                rel = ""

            if not target_emp:

                return None, None, "", _("Cannot escalate to Higher-Level Manager: Employee '%s' has no higher-level manager in the organizational hierarchy.") % current_emp.name

        elif escalation_type == "team_leader_to_deputy_chief":

            p1 = current_emp.parent_id

            p2 = p1.parent_id if p1 else False

            target_emp = p2

            if not target_emp:

                return None, None, "", _("Cannot escalate via direct bypass: Team Leader '%s' does not have a 2nd-level manager (Deputy Chief) in the organizational hierarchy.") % current_emp.name

            rel = f"Deputy Chief (Direct Bypass): Manager of Director '{p1.name}' from Team Leader '{current_emp.name}'"

        if not target_emp.user_id:

            return None, None, "", _("Cannot escalate to %s: Manager '%s' has no linked Odoo user account.") % (stage_title, target_emp.name)

        if not target_emp.user_id.active:

            return None, None, "", _("Cannot escalate to %s: Manager '%s' user account is inactive.") % (stage_title, target_emp.name)

        return target_emp, target_emp.user_id, rel, None

    def action_perform_hierarchical_escalation(

        self,

        escalation_type="manager",

        target_user_id=None,

        target_team_id=None,

        target_operating_unit_id=None,

        reason=None,

        escalation_journey=None,
        target_sub_service_provider_coach_id=None,
    ):

        """







        Unified multi-level hierarchical escalation engine (Bunna Journey Map):







        - Left Track: Contact Center ➔ Front line ➔ Back line ➔ Team Leader ➔ Directorate ➔ Deputy Chief ➔ Chief ➔ CEO







          (plus Team Leader ➔ Deputy Chief direct bypass option)







        - Bridge & Right Track: Other Workunit ➔ Officer ➔ Senior/Principal ➔ Manager/Team Leader ➔ Directorate ➔ Deputy Chief/Chief ➔ CEO







        """

        self.ensure_one()


        now = fields.Datetime.now()

        level_map = {
            # Left Track: Primary Helpdesk Escalation Journey
            "contact_center_front_line": (_("Contact Center Front Line"), False, False),
            "contact_center_back_line": (_("Contact Center Backline"), False, False),
            "contact_center_team_leader": (_("Contact Center Team Leader"), False, False),
            "contact_center_director": (_("Contact Center Director"), True, False),
            "contact_center": (_("Contact Center"), False, False),
            "front_line": (_("Front line Escalation"), False, False),
            "back_line": (_("Back line Escalation"), False, False),
            "team_leader": (_("Team Leader Escalation"), False, False),
            "directorate": (_("Directorate Director Escalation"), True, False),
            "team_leader_to_deputy_chief": (_("Deputy Chief Escalation (Direct from Team Leader)"), True, False),
            "deputy_chief": (_("Deputy Chief Escalation"), True, False),
            "chief": (_("Chief Officer Escalation"), True, False),
            "ceo": (_("Chief Executive Officer (CEO) Escalation"), True, True),

            # Bridge & Right Track: Other Workunit Escalation Journey
            "other_work": (_("Other Workunit Transfer Escalation"), False, False),
            "other_officer": (_("Other Operating Unit: Front line"), False, False),
            "other_senior_principal": (_("Other Operating Unit: Back line"), False, False),
            "other_manager_team_leader": (_("Other Operating Unit: Team Leader"), False, False),
            "other_directorate": (_("Other Operating Unit: Directorate"), True, False),
            "other_deputy_chief_chief": (_("Other Operating Unit: Deputy Chief/Chief"), True, False),
            "other_ceo": (_("Other Operating Unit: CEO"), True, True),

            # Legacy / Alias compatibility
            "peer_backend": (_("Peer Escalation (Frontend → Backend Specialist)"), False, False),
            "line_manager": (_("Division Manager Escalation"), False, False),
            "manager": (_("Manager / Team Leader Escalation"), False, False),
            "director": (_("Directorate Director Escalation"), True, False),
            "deputy_cto": (_("Deputy CTO Escalation"), True, False),
            "cido": (_("Chief Information & Digital Officer (CIDO) Escalation"), True, False),
            "team_transfer": (_("Work Unit Transfer Escalation"), False, False),
        }

        base_title, is_lvl3, is_ceo = level_map.get(
            escalation_type,
            (_("Hierarchical Escalation"), False, False)
        )

        user_rec = self.env["res.users"].browse(target_user_id.id if hasattr(target_user_id, "id") else target_user_id) if target_user_id else False
        team_rec = self.env["helpdesk.ticket.team"].browse(target_team_id.id if hasattr(target_team_id, "id") else target_team_id) if target_team_id else False
        ou_rec = self.env["operating.unit"].browse(target_operating_unit_id.id if hasattr(target_operating_unit_id, "id") else target_operating_unit_id) if target_operating_unit_id else False

        prev_level = self.escalation_level or 0
        prev_journey = self.escalation_journey or "primary_journey"
        is_cross_unit_type = (
            escalation_journey == "other_work_journey"
            or escalation_type == "other_work"
            or str(escalation_type or "").startswith("other_")
            or escalation_type == "team_transfer"
        )
        new_journey = escalation_journey or ("other_work_journey" if is_cross_unit_type else prev_journey)
        is_switching_to_other = (
            new_journey == "other_work_journey"
            and (
                prev_journey != "other_work_journey"
                or (ou_rec and self.operating_unit_id and ou_rec != self.operating_unit_id)
            )
        )
        if not self.is_escalated or prev_level <= 0 or is_switching_to_other:
            level_int = 1
        else:
            level_int = prev_level + 1
        level_title = _("%s (Level %d)") % (base_title, level_int)

        user = self.env.user

        is_admin_or_mgr = self._is_true_helpdesk_admin(user)

        # 0. Prevent escalation of cancelled, rejected, done, or closed tickets and duplicate escalations

        stage_name = (self.stage_id.name or "").lower() if self.stage_id else ""

        if not (self.is_rejected or "reject" in stage_name):
            self._check_escalation_action_allowed(_("escalate"))

        is_rejected_ticket = self.is_rejected or any(term in stage_name for term in ("reject",))

        # Rejected tickets: only the original creator can re-escalate to re-route

        if is_rejected_ticket:

            if not self.can_act_on_rejected and not is_admin_or_mgr:

                raise UserError(_("Only the ticket creator can escalate a rejected ticket to re-route it."))

        elif any(term in stage_name for term in ("cancel",)):

            raise UserError(_("Cancelled tickets cannot be escalated."))

        if not self.can_escalate and not self.can_act_on_rejected and not is_admin_or_mgr:

            if self.is_escalated and self.user_id and self.user_id.id == self.env.uid:

                # Current assignee on an already-escalated ticket can escalate further (2nd, 3rd, Nth level)

                pass

            else:

                raise UserError(_("You are not eligible to escalate this ticket."))

        # 1. Prevent self-escalation

        cc_agent = self.sudo().contact_center_agent_id

        current_assignee = self.user_id or (cc_agent.user_id if cc_agent else False)

        if user_rec and (user_rec == self.env.user or (current_assignee and user_rec == current_assignee)):

            raise ValidationError(_("Self-escalation is not allowed. A ticket cannot be escalated to yourself or the current assignee."))

        # 1b. Directorate Privilege check: Only users with Directorate privilege can escalate to Deputy Chief / Chief / CEO

        director_only_types = ("deputy_chief", "chief", "ceo", "team_leader_to_deputy_chief", "other_deputy_chief_chief", "other_ceo")

        if escalation_type in director_only_types:

            user = self.env.user

            user_role = getattr(user, "helpdesk_role", "") or ""

            emp_obj = self.env["hr.employee"].sudo()

            user_emp = emp_obj.search([("user_id", "=", user.id)], limit=1)

            emp_role = getattr(user_emp, "helpdesk_role", "") if user_emp and hasattr(user_emp, "helpdesk_role") else ""

            is_dir = (

                user_role in ("directorate", "director")

                or emp_role in ("directorate", "director")

                or (self.user_id and getattr(self.user_id, "helpdesk_role", "") in ("directorate", "director"))

            )

            if not is_dir:

                raise ValidationError(_("Only users with Directorate privilege can escalate to Deputy Chief, Chief Officer, or CEO."))

        # 2. Prevent duplicate escalation

        if (
            self.is_escalated
            and self.escalated_to_user_id == user_rec
            and self.user_id == user_rec
            and prev_journey == new_journey
            and (not ou_rec or ou_rec == self.operating_unit_id)
        ):
            raise ValidationError(_("This ticket has already been escalated to '%s' at level %s.") % (user_rec.name, self.escalation_level or level_int))

        # 3. Manager-Based Hierarchy Validation (Primary Journey Track)

        # In Other Operating Unit track (Cross-Unit Transfer), the ticket is transferred to another

        # unit, so the recipient belongs to the target OU and is NOT required to be the direct HR manager of the transferring agent.

        is_cross_unit = (

            escalation_journey == "other_work_journey"

            or escalation_type.startswith("other_")

            or escalation_type == "team_transfer"

        )

        mgr_rel = ""

        if is_cross_unit:

            if not ou_rec:

                raise ValidationError(_("Please select the Target Responsible Work Unit for cross-unit escalation."))

            if not user_rec:

                raise ValidationError(_("Please select an Assigned User (team member) in the target Work Unit before escalating."))

            if ou_rec and ou_rec != self.operating_unit_id:

                mgr_rel = f"Cross-Unit Transfer: Handover to {ou_rec.name}" 

        if not is_cross_unit or (ou_rec and ou_rec == self.operating_unit_id):

            subordinate_emp = self._get_current_escalation_employee()

            mgr_emp, mgr_user, mgr_rel, mgr_err = self._get_manager_escalation_target(subordinate_emp, escalation_type)

            if mgr_err:

                raise ValidationError(mgr_err)

            if mgr_user:

                if user_rec and user_rec != mgr_user:

                    raise ValidationError(_(

                        "Invalid escalation: '%s' is not the designated manager of '%s' in the organizational hierarchy. "

                        "Escalation to %s must follow the reporting hierarchy and be assigned to '%s'."

                    ) % (user_rec.name, subordinate_emp.name, level_title, mgr_user.name))

                user_rec = mgr_user

        prev_user = self.user_id

        prev_display_name = prev_user.name if prev_user else (

            f"{self.sudo().contact_center_agent_id.name} (Contact Center Agent)"

            if self.sudo().contact_center_agent_id

            else _("Unassigned")

        )

        # Compute OLA deadline

        sdt = self.ola_sdt_hours or (self.service_id.default_sdt_hours if self.service_id else 24.0)

        if is_lvl3:

            sdt = sdt * 1.5

        new_deadline = now + timedelta(hours=sdt)

        vals = {

            "is_escalated": True,

            "is_level_3_escalated": is_lvl3 or self.is_level_3_escalated,

            "is_ceo_escalated": is_ceo or self.is_ceo_escalated,

            "escalation_level": level_int,

            "escalation_date": now,

            "last_escalation_date": now,

            "escalation_reason": reason or "",

            "ola_status": "in_progress",

            "ola_deadline": new_deadline,

            "escalated_agent_response": False,

        }

        if not self.original_operating_unit_id and self.operating_unit_id:

            vals["original_operating_unit_id"] = self.operating_unit_id.id

        vals["escalation_journey"] = new_journey

        is_other_journey = (new_journey == "other_work_journey")
        if is_other_journey and ou_rec and self.operating_unit_id and ou_rec != self.operating_unit_id:
            vals["operating_unit_id"] = ou_rec.id
        elif self.operating_unit_id:
            vals["operating_unit_id"] = self.operating_unit_id.id
        elif ou_rec:
            vals["operating_unit_id"] = ou_rec.id

        if is_other_journey and target_sub_service_provider_coach_id:
            ssp_coach_id = (
                target_sub_service_provider_coach_id.id
                if hasattr(target_sub_service_provider_coach_id, "id")
                else int(target_sub_service_provider_coach_id)
            )
            ssp_coach_rec = self.env["hr.employee.public"].sudo().browse(ssp_coach_id).exists()
            if ssp_coach_rec:
                vals["sub_service_provider_coach_id"] = ssp_coach_rec.id

        is_primary_track = (vals["escalation_journey"] == "primary_journey")

        if user_rec:

            vals["escalated_to_user_id"] = user_rec.id

            if is_lvl3:

                vals["escalated_to_level_3_user_id"] = user_rec.id

            # Contact Center Agent escalation: update contact_center_agent_id for contact_center stages

            if escalation_type in ("contact_center", "contact_center_front_line", "contact_center_back_line", "contact_center_team_leader", "contact_center_director"):

                emp = self.env["hr.employee"].sudo().search([("user_id", "=", user_rec.id)], limit=1)

                if emp:

                    vals["contact_center_agent_id"] = emp.id

            # Set assigned user to the escalated specialist/manager

            vals["user_id"] = user_rec.id

        if team_rec:

            vals["team_id"] = team_rec.id

            vals["escalated_to_team_id"] = team_rec.id

            if is_lvl3:

                vals["escalated_to_level_3_team_id"] = team_rec.id

        if is_ceo:

            vals["priority"] = "3"  # Critical

        # Set ticket stage to 'Escalated' upon escalation

        escalated_stage = self.env["helpdesk.ticket.stage"].search(

            [("name", "ilike", "escalat"), ("closed", "=", False)], limit=1

        )

        if not escalated_stage:

            escalated_stage = self.env["helpdesk.ticket.stage"].search(

                [("name", "ilike", "progress"), ("closed", "=", False)], limit=1

            )

        if escalated_stage:

            vals["stage_id"] = escalated_stage.id

        # If the ticket was rejected and the creator is now re-routing/escalating it,

        # clear the rejection flags so it returns to active workflow

        if self.is_rejected or (self.stage_id and "reject" in (self.stage_id.name or "").lower()):

            vals["is_rejected"] = False

            vals["rejection_reason"] = False

        # Any escalation invalidates previous audit approval so Confirm & Resolve disappears
        vals["is_audit_approved"] = False
        vals["is_under_review"] = False
        vals["is_resolved"] = False

        cc_agent = self.sudo().contact_center_agent_id

        prev_uid = prev_user.id if prev_user else (cc_agent.user_id.id if (cc_agent and cc_agent.user_id) else False)

        self.with_context(

            skip_ou_user_constraint=True,

            skip_assign_notification=True,

            skip_team_notification=True,

            mail_auto_subscribe_no_notify=True,

            bunna_suppress_follower_notify=True,

        ).write(vals)

        # Log Escalation History Audit Trail

        self.env["helpdesk.ticket.escalation.history"].sudo().create({

            "ticket_id": self.id,

            "escalation_journey": vals["escalation_journey"],

            "original_operating_unit_id": self.original_operating_unit_id.id if self.original_operating_unit_id else (self.operating_unit_id.id if self.operating_unit_id else False),

            "current_operating_unit_id": ou_rec.id if ou_rec else (self.operating_unit_id.id if self.operating_unit_id else False),

            "previous_escalation_level": prev_level,

            "escalation_level": vals["escalation_level"],

            "escalation_type": escalation_type,

            "level_name": level_title,

            "escalated_by_user_id": self.env.user.id,

            "previous_user_id": prev_uid,

            "new_user_id": user_rec.id if user_rec else (team_rec.user_id.id if team_rec and team_rec.user_id else self.env.user.id),

            "escalation_datetime": now,

            "sla_deadline": self.sla_deadline,

            "new_sla_deadline": new_deadline,

            "is_ceo_level": is_ceo,

            "manager_relationship": mgr_rel or "",

            "escalation_status": "escalated",

            "reason": reason or _("%s: Escalated by %s") % (level_title, self.env.user.name),

        })

        # Post Chatter Note

        author_name = self.env.user.name or _("System")

        target_str = user_rec.name if user_rec else (team_rec.name if team_rec else _("Specialist Unit"))

        chatter_msg = (

            f"<div><strong>🚨 Escalated: {level_title}</strong><br/>"

            f"• <strong>Initiated By:</strong> {author_name}<br/>"

            f"• <strong>Previous Assignee:</strong> {prev_display_name}<br/>"

            f"• <strong>New Assignee:</strong> {target_str}<br/>"

            f"• <strong>Reason &amp; Findings:</strong> {reason or _('Requires higher-level intervention')}<br/>"

            f"• <strong>Target OLA Deadline:</strong> {new_deadline.strftime('%Y-%m-%d %H:%M:%S')}</div>"

        )

        self.with_context(
            bunna_suppress_follower_notify=True,
            mail_post_autofollow=False,
            mail_notify_noemail=True,
        ).message_post(body=chatter_msg, subtype_xmlid="mail.mt_note", body_is_html=True)

        # Notify ONLY the assigned user during escalation (strictly avoid notifying unassigned parties)
        recipient = user_rec or (team_rec.user_id if team_rec else False)
        target_partner = recipient.partner_id if (recipient and recipient.partner_id) else False

        items = [
            (_("Document"), f'"{self.display_name}" ({_("Helpdesk Ticket")})'),
            (_("Escalation Stage"), level_title),
            (_("Initiated By"), author_name),
            (_("Previous Assignee"), prev_display_name),
            (_("New Assignee"), target_str),
            (_("Reason"), reason or _("Requires resolution")),
            (_("Service"), self.service_id.name if self.service_id else _("General")),
            (_("OLA Deadline"), str(new_deadline)),
        ]

        if target_partner:
            subject_target = _("🚨 [%s] Ticket %s Escalated to You") % (level_title, self.display_name)
            body_target = self._format_ticket_notification_body(
                recipient_name=target_partner.name,
                action_statement=_("%s has escalated this ticket to you for %s") % (author_name, level_title),
                items=items,
            )
            self.with_context(
                mail_notify_force_send=False,
                bunna_only_notify_partner_id=target_partner.id,
            ).message_notify(
                partner_ids=[target_partner.id],
                subject=subject_target,
                body=body_target,
                email_layout_xmlid="mail.mail_notification_light",
                force_send=False,
            )

            # Direct Chat & Discuss Notification to escalated recipient
            self._send_discuss_chat_notification(
                target_user=recipient,
                title=subject_target,
                items=items,
                author_user=self.env.user,
                schedule_activity=False,
            )

        # ── Trigger Pop-Up Notification for Concerned Person / Work Unit ──

        concerned_user = recipient or self.user_id

        if concerned_user:

            try:

                # 1. Create persistent popup record for desktop / PC webclient startup

                Popup = self.env["helpdesk.ticket.escalation.popup"].sudo()
                # Acknowledge older unacknowledged popups for this ticket from prior assignees
                other_popups = Popup.search([
                    ("ticket_id", "=", self.id),
                    ("user_id", "!=", concerned_user.id),
                    ("is_acknowledged", "=", False),
                ])
                if other_popups:
                    other_popups.action_acknowledge()

                # Deduplicate: if an unacknowledged popup already exists for this user and ticket, update it
                existing_popup = Popup.search([
                    ("ticket_id", "=", self.id),
                    ("user_id", "=", concerned_user.id),
                    ("is_acknowledged", "=", False),
                ], limit=1)
                if existing_popup:
                    existing_popup.write({
                        "escalation_level_name": level_title,
                        "escalated_by_id": self.env.user.id,
                        "escalation_date": now,
                    })
                else:
                    Popup.create({
                        "ticket_id": self.id,
                        "user_id": concerned_user.id,
                        "escalation_level_name": level_title,
                        "escalated_by_id": self.env.user.id,
                        "escalation_date": now,
                    })

            except Exception as e:

                _logger.warning("Could not create escalation popup record: %s", e)

            # 2. Real-time Desktop / Browser bus notification

            if concerned_user.partner_id:

                try:

                    popup_msg = _(

                        "📌 Ticket #: %s\n"

                        "👤 Customer: %s (%s)\n"

                        "🏢 Unit: %s\n"

                        "🚨 Stage: %s\n"

                        "👤 Escalated By: %s\n"

                        "🕒 Date: %s\n"

                        "📝 Issue: %s"

                    ) % (

                        self.number or self.name,

                        self.customer_name or self.partner_name or _("N/A"),

                        self.partner_phone or _("N/A"),

                        self.operating_unit_id.name if self.operating_unit_id else _("Responsible Unit"),

                        level_title,

                        self.env.user.name,

                        now.strftime("%Y-%m-%d %H:%M:%S"),

                        (self.customer_request_details or self.name or "")[:140],

                    )

                    self.env["bus.bus"].sudo()._sendone(
                        concerned_user.partner_id,
                        "bunna_helpdesk.ticket_escalated",
                        {
                            "ticket_id": self.id,
                            "ticket_number": self.number or self.name,
                        },
                    )

                except Exception as e:

                    _logger.warning("Could not dispatch bus escalation pop-up: %s", e)

            # 3. Handle Activities during escalation:
            # - Mark any previous open activities on this ticket as done silently so previous assignees don't see stale activities or extra alerts
            try:
                prev_acts = self.activity_ids.filtered(lambda a: a.user_id != concerned_user)
                if prev_acts:
                    prev_acts.with_context(
                        bunna_suppress_follower_notify=True,
                        mail_notify_noemail=True,
                    ).sudo().action_feedback(feedback=_("Ticket escalated to %s") % (concerned_user.name or _("next stage")))
            except Exception as e:
                _logger.warning("Could not mark previous activities as done: %s", e)

            # - Schedule single Activity for the new assignee if not already scheduled
            try:
                existing_act = self.activity_ids.filtered(lambda a: a.user_id == concerned_user)
                if not existing_act:
                    act_type = self.env.ref("mail.mail_activity_data_warning", raise_if_not_found=False) or self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
                    if act_type:
                        act_ctx = {"mail_notify_force_send": False}
                        if concerned_user.partner_id:
                            act_ctx["bunna_only_notify_partner_id"] = concerned_user.partner_id.id
                        self.with_context(**act_ctx).sudo().activity_schedule(
                            activity_type_id=act_type.id,
                            summary=_("🚨 Escalated Ticket: %s - Requires Attention") % (self.number or self.name),
                            note=_(
                                "<b>New Ticket Escalated to You</b><br/>"
                                "• <b>Ticket:</b> %s<br/>"
                                "• <b>Customer:</b> %s (%s)<br/>"
                                "• <b>Stage:</b> %s<br/>"
                                "• <b>Escalated By:</b> %s<br/>"
                                "• <b>Date:</b> %s<br/>"
                                "• <b>Issue:</b> %s"
                            ) % (
                                self.number or self.name,
                                self.customer_name or self.partner_name or "N/A",
                                self.partner_phone or "N/A",
                                level_title,
                                self.env.user.name,
                                now.strftime("%Y-%m-%d %H:%M:%S"),
                                self.customer_request_details or self.name or "",
                            ),
                            user_id=concerned_user.id,
                            date_deadline=new_deadline.date() if new_deadline else fields.Date.today(),
                        )
            except Exception as e:
                _logger.warning("Could not schedule escalation activity: %s", e)

        return True

    # ── Automatic Hierarchical SLA-Based Escalation ───────────────────────────

    def _get_next_escalation_manager(self):

        """







        Traverse the organizational reporting hierarchy to identify the next manager







        eligible for SLA escalation, progressing up to the CEO level along the Journey Map:







        Contact Center ➔ Front line ➔ Back line ➔ Team Leader ➔ Directorate ➔ Deputy Chief ➔ Chief ➔ CEO







        Returns:







            tuple: (manager_user: res.users, is_ceo: bool, level_title: str, escalation_type: str, level_int: int)







        """

        self.ensure_one()

        if self.is_ceo_escalated:

            return False, True, _("CEO Level"), "ceo", 7

        params = self.env["ir.config_parameter"].sudo()

        ceo_param = params.get_param("bunna_helpdesk.ceo_user_id")

        ceo_user = False

        if ceo_param and str(ceo_param).isdigit():

            ceo_user = self.env["res.users"].sudo().browse(int(ceo_param))

            if not ceo_user.exists() or not ceo_user.active:

                ceo_user = False

        current_user = self.user_id

        if not current_user and self.team_id and self.team_id.user_id:

            current_user = self.team_id.user_id

        # If ticket has no assigned user (unassigned ticket breached SLA):

        # Automatically escalate to the Responsible Unit Manager, Team Leader, or Unit Officer

        if not current_user:

            ou_mgr_user = False

            if self.operating_unit_id:

                ou_sudo = self.operating_unit_id.sudo()

                if hasattr(ou_sudo, "manager_id") and ou_sudo.manager_id:

                    mgr_emp = ou_sudo.manager_id

                    if hasattr(mgr_emp, "user_id") and mgr_emp.user_id and mgr_emp.user_id.active:

                        ou_mgr_user = mgr_emp.user_id

                if not ou_mgr_user and hasattr(ou_sudo, "user_id") and ou_sudo.user_id and ou_sudo.user_id.active:

                    ou_mgr_user = ou_sudo.user_id

            if not ou_mgr_user and self.team_id and self.team_id.user_id and self.team_id.user_id.active:

                ou_mgr_user = self.team_id.user_id

            if not ou_mgr_user and self.operating_unit_user_ids:

                leaders = self.operating_unit_user_ids.filtered(

                    lambda u: getattr(u, "helpdesk_role", "") in ("team_leader", "manager", "supervisor", "directorate", "director")

                )

                if leaders:

                    ou_mgr_user = leaders[0]

                else:

                    ou_mgr_user = self.operating_unit_user_ids[0]

            if not ou_mgr_user and self.team_id and self.team_id.user_ids:

                ou_mgr_user = self.team_id.user_ids[0]

            if ou_mgr_user:

                role = getattr(ou_mgr_user, "helpdesk_role", "team_leader")

                title = _("Responsible Unit Manager / Team Leader Escalation")

                return ou_mgr_user, False, title, role or "team_leader", 3

        curr_role = getattr(current_user, "helpdesk_role", "") if current_user else ""

        # 1. Direct Journey step lookup for Contact Center / Front line

        if current_user and curr_role == "contact_center":

            # Escalate to Front line or Back line in operating unit / team

            target = False

            if self.operating_unit_id:

                target = self.operating_unit_user_ids.filtered(

                    lambda u: u.id != current_user.id and getattr(u, "helpdesk_role", "") in ("front_line", "frontend", "support", "officer", "back_line", "backend")

                )

            if not target and self.team_id:

                target = self.team_id.user_ids.filtered(

                    lambda u: u.id != current_user.id and getattr(u, "helpdesk_role", "") in ("front_line", "frontend", "support", "officer", "back_line", "backend")

                )

            if target:

                t_user = target[0]

                t_role = getattr(t_user, "helpdesk_role", "front_line")

                return t_user, False, _("Front line / Specialist Escalation"), t_role, 2

        if current_user and curr_role in ("front_line", "frontend", "support", "officer"):

            backend_user = False

            if self.operating_unit_id:

                backend_user = self.operating_unit_user_ids.filtered(

                    lambda u: u.id != current_user.id and getattr(u, "helpdesk_role", "") in ("back_line", "backend", "fullstack", "database", "senior_principal", "qa")

                )

            if not backend_user and self.team_id:

                backend_user = self.team_id.user_ids.filtered(

                    lambda u: u.id != current_user.id and getattr(u, "helpdesk_role", "") in ("back_line", "backend", "fullstack", "database", "senior_principal", "qa")

                )

            if backend_user:

                return backend_user[0], False, _("Back line (Team) Escalation"), "back_line", 2

        # 2. Traverse employee hierarchy (parent_id)

        emp_obj = self.env["hr.employee"].sudo()

        current_emp = False

        if current_user:

            current_emp = emp_obj.search([("user_id", "=", current_user.id)], limit=1)

        visited_emps = set()

        if current_emp:

            visited_emps.add(current_emp.id)

        curr = current_emp

        while curr and curr.parent_id:

            parent = curr.parent_id

            if parent.id in visited_emps:

                _logger.warning("Circular reporting detected in employee hierarchy for %s (id: %s)", curr.name, curr.id)

                break

            visited_emps.add(parent.id)

            if parent.active and parent.user_id and parent.user_id.active and parent.user_id != current_user:

                next_user = parent.user_id

                job_title = parent.job_title or (parent.job_id.name if parent.job_id else "") or ""

                job_lower = job_title.lower()

                words = set(job_lower.replace("-", " ").replace("/", " ").split())

                role = getattr(next_user, "helpdesk_role", "")

                is_ceo = bool((ceo_user and next_user == ceo_user) or not parent.parent_id or role == "ceo" or "ceo" in words or "chief executive" in job_lower)

                if is_ceo or role == "ceo":

                    return next_user, True, _("Chief Executive Officer (CEO) Escalation"), "ceo", 7

                elif role in ("chief", "cido") or "cido" in words or "digital officer" in job_lower:

                    return next_user, False, _("Chief Officer Escalation"), "chief", 6

                elif role in ("deputy_chief", "deputy_cto") or "deputy" in words or "cto" in words or "technology officer" in job_lower:

                    return next_user, False, _("Deputy Chief Escalation"), "deputy_chief", 5

                elif role in ("directorate", "director") or "director" in words or "directorate" in words:

                    return next_user, False, _("Directorate Director Escalation"), "directorate", 4

                elif role in ("team_leader", "manager", "supervisor") or "leader" in words or "manager" in words or "division" in words:

                    return next_user, False, _("Team Leader / Supervisor Escalation"), "team_leader", 3

                else:

                    return next_user, False, _("Manager / Supervisor Escalation"), "team_leader", 3

            curr = parent

        # 3. Role-based fallback across organizational levels

        if curr_role in ("back_line", "backend", "fullstack", "database", "senior_principal", "qa"):

            mgr = self.env["res.users"].sudo().search([("helpdesk_role", "in", ("team_leader", "manager", "supervisor", "admin")), ("active", "=", True)], limit=1)

            if mgr and mgr != current_user:

                return mgr, False, _("Team Leader / Supervisor Escalation"), "team_leader", 3

        if curr_role in ("team_leader", "manager", "supervisor"):

            dir_user = self.env["res.users"].sudo().search([("helpdesk_role", "in", ("directorate", "director")), ("active", "=", True)], limit=1)

            if dir_user and dir_user != current_user:

                return dir_user, False, _("Directorate Director Escalation"), "directorate", 4

        if curr_role in ("directorate", "director"):

            dep_chief = self.env["res.users"].sudo().search([("helpdesk_role", "in", ("deputy_chief", "deputy_cto")), ("active", "=", True)], limit=1)

            if dep_chief and dep_chief != current_user:

                return dep_chief, False, _("Deputy Chief Escalation"), "deputy_chief", 5

        if curr_role in ("deputy_chief", "deputy_cto"):

            chief_user = self.env["res.users"].sudo().search([("helpdesk_role", "in", ("chief", "cido")), ("active", "=", True)], limit=1)

            if chief_user and chief_user != current_user:

                return chief_user, False, _("Chief Officer Escalation"), "chief", 6

        if curr_role in ("chief", "cido"):

            if ceo_user and current_user != ceo_user:

                return ceo_user, True, _("Chief Executive Officer (CEO) Escalation"), "ceo", 7

            ceo_role_user = self.env["res.users"].sudo().search([("helpdesk_role", "=", "ceo"), ("active", "=", True)], limit=1)

            if ceo_role_user and ceo_role_user != current_user:

                return ceo_role_user, True, _("Chief Executive Officer (CEO) Escalation"), "ceo", 7

        # 4. Fallback to CEO or Administrator if top reached or unassigned

        if ceo_user and current_user != ceo_user:

            return ceo_user, True, _("Chief Executive Officer (CEO) Escalation"), "ceo", 7

        admin_user = self.env.ref("base.user_admin", raise_if_not_found=False)

        if admin_user and admin_user != current_user:

            return admin_user, False, _("Administrator Escalation"), "admin", 3

        return False, False, "", "", 0

    def _escalate_ticket_sla(self, reason=None):

        """







        Execute automatic hierarchical SLA escalation:







        Reassigns ticket to next manager up to CEO, updates target SLA deadline,







        resets SLA status to in_progress, records audit trail, and notifies assignee.







        """

        self.ensure_one()

        stage_lower = (self.stage_id.name or "").lower() if self.stage_id else ""
        if (
            self.closed
            or self.is_resolved
            or self.is_rejected
            or (self.stage_id and (self.stage_id.closed or any(w in stage_lower for w in ("done", "resolved", "resolve", "solved", "closed", "close", "rejected", "reject", "cancelled", "cancel"))))
        ):

            return False

        if self.is_ceo_escalated:

            _logger.info("Ticket %s is already escalated to CEO level. Skipping further escalation.", self.number)

            return False

        res = self._get_next_escalation_manager()

        if not res or not res[0]:

            _logger.warning("No escalation manager found for ticket %s (current user: %s).", self.number, self.user_id.name if self.user_id else "None")

            return False

        next_manager, is_ceo, level_title, escalation_type, level_int = res

        prev_user = self.user_id

        prev_display_name = prev_user.name if prev_user else _("Unassigned")

        new_level = level_int or ((self.escalation_level or 0) + 1)

        now = fields.Datetime.now()

        breached_deadline = self.sla_deadline or now

        # Determine next SLA target duration from applicable SLA policy

        applicable_slas = self._get_applicable_slas()

        next_deadline = False

        if applicable_slas:

            sla_policy = applicable_slas[0]

            next_deadline = sla_policy._get_deadline(now)

        else:


            # Default to service SDT hours or 24 hours

            hours = self.service_id.default_sdt_hours if self.service_id and self.service_id.default_sdt_hours else 24.0

            next_deadline = now + timedelta(hours=hours)

        escalated_stage = self.env["helpdesk.ticket.stage"].search(
            [("name", "ilike", "escalat"), ("closed", "=", False)], limit=1
        )
        if not escalated_stage:
            escalated_stage = self.env["helpdesk.ticket.stage"].search(
                [("name", "ilike", "progress"), ("closed", "=", False)], limit=1
            )

        vals = {

            "user_id": next_manager.id,

            "escalated_to_user_id": next_manager.id,

            "escalation_level": new_level,

            "escalation_date": self.escalation_date or now,

            "last_escalation_date": now,

            "sla_deadline": next_deadline,

            "sla_status": "in_progress",

            "is_escalated": True,

            "is_ceo_escalated": is_ceo,

            "is_sla_expired": True,

            "sla_expired_at": now,

            "is_audit_approved": False,

            "is_under_review": False,

            "is_resolved": False,

        }

        if escalated_stage:

            vals["stage_id"] = escalated_stage.id

        if new_level >= 3 or is_ceo:

            vals["is_level_3_escalated"] = True

            vals["escalated_to_level_3_user_id"] = next_manager.id

        if is_ceo:

            vals["priority"] = "3"

        if self.ola_deadline and self.ola_deadline < now:
            ola_hours = self.ola_sdt_hours or (self.service_id.default_sdt_hours if self.service_id and self.service_id.default_sdt_hours else 24.0)
            vals["ola_deadline"] = now + timedelta(hours=ola_hours)
            vals["ola_status"] = "in_progress"

        open_breached_statuses = self.sla_status_ids.filtered(
            lambda s: not s.reached_datetime and s.deadline and s.deadline < now
        )
        if open_breached_statuses:
            open_breached_statuses.sudo().write({"deadline": next_deadline})

        self.with_context(
            bypass_stage_guard=True,
            skip_ou_user_constraint=True,
            skip_assign_notification=True,
            skip_team_notification=True,
            mail_auto_subscribe_no_notify=True,
            bunna_suppress_follower_notify=True,
        ).write(vals)

        # Record audit history

        HistModel = self.env["helpdesk.ticket.escalation.history"].sudo()
        valid_esc_types = set(dict(HistModel._fields["escalation_type"].selection).keys())
        safe_esc_type = escalation_type if escalation_type in valid_esc_types else "sla_breach"

        HistModel.create({

            "ticket_id": self.id,

            "escalation_level": new_level,

            "escalation_type": safe_esc_type,

            "level_name": level_title or (_("Level %d") % new_level),

            "escalated_by_user_id": self.env.user.id,

            "previous_user_id": prev_user.id if prev_user else False,

            "new_user_id": next_manager.id,

            "escalation_datetime": now,

            "sla_deadline": breached_deadline,

            "new_sla_deadline": next_deadline,

            "is_ceo_level": is_ceo,

            "reason": reason or _("Automatic hierarchical escalation due to SLA deadline breach: %s") % (level_title or ""),

        })

        # Post rich message in Chatter

        level_label = level_title or (_("CEO / Executive Authority Level") if is_ceo else _("Level %d") % new_level)

        chatter_msg = (

            f"<div><strong>🚨 SLA Breached &amp; Automatically Escalated ({level_label})</strong><br/>"

            f"• <strong>Previous Assignee:</strong> {prev_display_name}<br/>"

            f"• <strong>New Assignee:</strong> {next_manager.name}<br/>"

            f"• <strong>Escalation Time:</strong> {now.strftime('%Y-%m-%d %H:%M:%S')}<br/>"

            f"• <strong>Breached SLA Deadline:</strong> {breached_deadline.strftime('%Y-%m-%d %H:%M:%S') if breached_deadline else 'N/A'}<br/>"

            f"• <strong>New Target Deadline:</strong> {next_deadline.strftime('%Y-%m-%d %H:%M:%S') if next_deadline else 'N/A'}</div>"

        )

        self.with_context(
            bunna_suppress_follower_notify=True,
            mail_post_autofollow=False,
            mail_notify_noemail=True,
        ).message_post(body=chatter_msg, subtype_xmlid="mail.mt_note", body_is_html=True)

        # Acknowledge any stale escalation popups & previous activities for non-target users
        try:
            Popup = self.env["helpdesk.ticket.escalation.popup"].sudo()
            old_popups = Popup.search([
                ("ticket_id", "=", self.id),
                ("user_id", "!=", next_manager.id),
                ("is_acknowledged", "=", False),
            ])
            if old_popups:
                old_popups.action_acknowledge()
            prev_acts = self.activity_ids.filtered(lambda a: a.user_id != next_manager)
            if prev_acts:
                prev_acts.with_context(
                    bunna_suppress_follower_notify=True,
                    mail_notify_noemail=True,
                ).sudo().action_feedback(feedback=_("Ticket SLA escalated to %s") % next_manager.name)
        except Exception as e:
            _logger.warning("Could not clean up previous SLA activities/popups: %s", e)

        # Notify the newly assigned manager

        if next_manager.partner_id:

            subject = _("⚠️ Escalation (%s): Ticket %s Assigned to You") % (level_label, self.display_name)

            items = [

                (_("Ticket"), f'"{self.display_name}"'),

                (_("Escalation Level"), level_label),

                (_("Previous Assignee"), prev_display_name),

                (_("New SLA Deadline"), str(next_deadline)),

                (_("Service"), self.service_id.name if self.service_id else _("General")),

            ]

            body = self._format_ticket_notification_body(

                recipient_name=next_manager.name,

                action_statement=_("Ticket %s has breached SLA and has been escalated to you for management resolution") % self.number,

                items=items,

            )

            self.with_context(
                mail_notify_force_send=False,
                bunna_only_notify_partner_id=next_manager.partner_id.id,
            ).message_notify(

                partner_ids=[next_manager.partner_id.id],

                subject=subject,

                body=body,

                email_layout_xmlid="mail.mail_notification_light",

            )

            # Direct Chat & Discuss Notification to SLA escalated manager

            self._send_discuss_chat_notification(

                target_user=next_manager,

                title=subject,

                items=items,

                author_user=False,

            )

            # Real-time popup & bus notification ONLY for the escalated manager
            try:
                Popup = self.env["helpdesk.ticket.escalation.popup"].sudo()
                if not Popup.search([("ticket_id", "=", self.id), ("user_id", "=", next_manager.id), ("is_acknowledged", "=", False)], limit=1):
                    Popup.create({
                        "ticket_id": self.id,
                        "user_id": next_manager.id,
                        "escalation_level_name": level_label,
                        "escalated_by_id": self.env.user.id,
                        "escalation_date": now,
                    })
                self.env["bus.bus"].sudo()._sendone(
                    next_manager.partner_id,
                    "bunna_helpdesk.ticket_escalated",
                    {
                        "ticket_id": self.id,
                        "ticket_number": self.number or self.name,
                    },
                )
            except Exception as e:
                _logger.warning("Could not dispatch SLA escalation popup to %s: %s", next_manager.name, e)

        return True

    @api.model

    def _cron_evaluate_sla_escalation(self):

        """







        Scheduled action: scan open tickets that have breached SLA/OLA deadline,







        mark breach statuses, and automatically escalate them up the organizational reporting hierarchy.







        """

        now = fields.Datetime.now()

        # 1. Exclude terminal stages when evaluating expired helpdesk.sla.status records

        closed_stages = self.env["helpdesk.ticket.stage"].search([
            "|", "|", "|", "|", "|", "|", "|", "|", "|", "|",
            ("closed", "=", True),
            ("name", "=ilike", "Resolved"),
            ("name", "=ilike", "Resolve"),
            ("name", "=ilike", "Done"),
            ("name", "=ilike", "Solved"),
            ("name", "=ilike", "Closed"),
            ("name", "=ilike", "Close"),
            ("name", "=ilike", "Rejected"),
            ("name", "=ilike", "Reject"),
            ("name", "=ilike", "Cancelled"),
            ("name", "=ilike", "Cancel"),
        ])

        expired_statuses = self.env["helpdesk.sla.status"].search([

            ("reached_datetime", "=", False),

            ("deadline", "<", now),

            ("status", "!=", "failed"),

            ("ticket_id.stage_id", "not in", closed_stages.ids),

            ("ticket_id.is_rejected", "=", False),

        ])

        if expired_statuses:

            expired_statuses.write({"status": "failed"})

        # 2. Mark breached open tickets (exclude Resolved/Done/Rejected/Cancelled/Closed)

        breached_open = self.search([

            ("stage_id.closed", "=", False),

            ("stage_id", "not in", closed_stages.ids),

            ("is_rejected", "=", False),

            "|",

            "&", ("sla_deadline", "!=", False), ("sla_deadline", "<", now),

            "&", ("ola_deadline", "!=", False), ("ola_deadline", "<", now),

        ])

        for t in breached_open:

            vals = {}

            if t.sla_status != "failed":

                vals["sla_status"] = "failed"

            if t.ola_deadline and t.ola_deadline < now and t.ola_status not in ("failed", "reached"):

                vals["ola_status"] = "failed"

            if vals:

                t.with_context(bypass_stage_guard=True).write(vals)

        domain = [

            ("closed", "=", False),

            ("stage_id", "not in", closed_stages.ids),

            ("is_rejected", "=", False),

            ("is_ceo_escalated", "=", False),

            "|",

            "&", ("sla_deadline", "!=", False), ("sla_deadline", "<", now),

            "&", ("ola_deadline", "!=", False), ("ola_deadline", "<", now),

        ]

        breached_tickets = self.search(domain)

        _logger.info("Evaluating SLA escalations: found %d candidate tickets.", len(breached_tickets))

        count = 0

        for ticket in breached_tickets:

            st_lower = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""
            if (
                ticket.closed
                or ticket.is_resolved
                or ticket.is_rejected
                or (ticket.stage_id and (ticket.stage_id.closed or any(w in st_lower for w in ("done", "resolved", "resolve", "solved", "closed", "close", "rejected", "reject", "cancelled", "cancel"))))
            ):

                continue

            try:

                ticket._escalate_ticket_sla()

                count += 1

            except Exception as e:

                _logger.error("Failed to escalate ticket %s (id %s): %s", ticket.number, ticket.id, e)

        return count

    # ── Auto-assignment ───────────────────────────────────────────────────────

    @api.model

    def default_get(self, flds):

        defaults = super().default_get(flds)

        company_id = defaults.get("company_id") or self.env.company.id or self.env.user.company_id.id or 1

        defaults["company_id"] = company_id

        defaults["user_id"] = False

        defaults["team_id"] = False

        defaults["operating_unit_id"] = False

        defaults["parent_operating_unit_id"] = False

        defaults["sub_service_provider_coach_id"] = False

        if "case_type_id" in flds and not defaults.get("case_type_id"):

            default_case_code = self.env.context.get("default_case_type") or "inquiry"

            case_type = self.env["helpdesk.ticket.case.type"].search([("code", "=", default_case_code)], limit=1)

            if not case_type:

                case_type = self.env["helpdesk.ticket.case.type"].search([], limit=1)

            if case_type:

                defaults["case_type_id"] = case_type.id

                if "priority" in flds and not defaults.get("priority") and case_type.default_priority:

                    defaults["priority"] = case_type.default_priority

        if "customer_status" in flds and not defaults.get("customer_status"):

            defaults["customer_status"] = False

        if "customer_type" in flds and not defaults.get("customer_type"):

            defaults["customer_type"] = False

        if "customer_type_id" in flds and not defaults.get("customer_type_id"):

            defaults["customer_type_id"] = False

        if "customer_name" in flds:

            defaults["customer_name"] = False

        if "partner_name" in flds:

            defaults["partner_name"] = False

        if "partner_id" in flds and not defaults.get("partner_id"):

            defaults["partner_id"] = False

        return defaults

    @api.depends("name")

    def _compute_display_name(self):

        for ticket in self:

            ticket.display_name = f"{ticket.number} - {ticket.name}"

    def assign_to_me(self):

        for ticket in self:

            vals = {"user_id": self.env.user.id}

            if ticket.is_escalated or ticket.escalated_to_team_id:

                vals["escalated_to_user_id"] = self.env.user.id

            if ticket.escalated_to_level_3_team_id:

                vals["escalated_to_level_3_user_id"] = self.env.user.id

            ticket.with_context(bypass_stage_guard=True).write(vals)

    @api.onchange("channel_id")

    def _onchange_channel_id_sync_type(self):

        if self.channel_id and self.channel_id.name:

            ch_map = {

                "api": "api",

                "phone": "phone",

                "email": "email",

                "web": "web_portal",

                "telegram": "telegram",

                "whatsapp": "whatsapp",

                "chatbot": "chatbot",

            }

            mapped = ch_map.get(self.channel_id.name.lower().strip())

            if mapped:

                self.channel_type = mapped

    @api.onchange("partner_id")

    def _onchange_partner_id(self):

        if self.partner_id:
            phone_cands = (self.partner_phone, self.partner_phone_secondary, self.partner_id.phone)
            valid_p_name = self.partner_id.name if self._is_valid_customer_name(self.partner_id.name, phone_cands) else False
            self.partner_name = valid_p_name or False
            if valid_p_name and not self._is_valid_customer_name(self.customer_name, phone_cands):
                self.customer_name = valid_p_name
            self.partner_email = self.partner_id.email

    # ── SLA helpers ───────────────────────────────────────────────────────────

    def _get_applicable_slas(self):
        """Return all active SLA policies matching this ticket (by team or service/operating unit)."""
        self.ensure_one()
        return self.env["helpdesk.sla"].sudo().search([("active", "=", True)]).filtered(
            lambda s: s._is_applicable(self)
        )

    def _sla_apply(self):

        """Compute and attach/update SLA statuses for each ticket."""

        for ticket in self:

            applicable_slas = ticket._get_applicable_slas()

            existing = {s.sla_id: s for s in ticket.sla_status_ids}

            vals_list = []

            for sla in applicable_slas:

                deadline = sla._get_deadline(

                    ticket.assigned_date or ticket.create_date or fields.Datetime.now()

                )

                if sla in existing:

                    status = existing[sla]

                    if not status.reached_datetime:

                        status.deadline = deadline

                else:

                    vals_list.append({

                        "ticket_id": ticket.id,

                        "sla_id": sla.id,

                        "deadline": deadline,

                    })

            # Remove statuses for SLAs no longer applicable

            for sla, status in existing.items():

                if sla not in applicable_slas:

                    status.sudo().unlink()

            if vals_list:

                self.env["helpdesk.sla.status"].create(vals_list)

    def _sla_mark_reached(self, stage_id):

        """Mark SLA statuses as reached when their target stage is met or when the ticket is completed."""

        now = fields.Datetime.now()

        stage = self.env["helpdesk.ticket.stage"].browse(stage_id) if stage_id else False

        is_done_stage = stage and (stage.closed or (stage.name and stage.name.lower() in ("done", "resolved", "resolve", "solved", "closed", "close", "rejected", "reject", "cancelled", "cancel")))

        for ticket in self:

            for status in ticket.sla_status_ids:

                if not status.reached_datetime:

                    if status.sla_id.stage_id.id == stage_id or is_done_stage:

                        status.reached_datetime = now

            if is_done_stage and ticket.ola_status == "in_progress":

                ticket.ola_status = "reached"

    # ── CRUD ─────────────────────────────────────────────────────────────────

    def _creation_subtype(self):

        return self.env.ref("bunna_helpdesk.hlp_tck_created")

    @api.model
    def _is_valid_ticket_phone(self, val):
        """Return True when phone contains only optional leading '+' and 10 or 13 total digits."""
        if not val:
            return False
        s = str(val).strip()
        return bool(re.fullmatch(r"(\d{10}|\d{13}|\+\d{12})", s))

    @api.model
    def _resolve_employee_for_cbs_vals(self, vals):
        """Find the hr.employee linked to ticket partner_id (or current portal user)."""
        Emp = self.env["hr.employee"].sudo()
        if vals.get("partner_id"):
            try:
                pid = int(vals["partner_id"])
                domain = [("user_id.partner_id", "=", pid)]
                if "work_contact_id" in Emp._fields:
                    domain = ["|", ("work_contact_id", "=", pid)] + domain
                emp = Emp.search(domain, limit=1)
                if emp:
                    return emp
            except (TypeError, ValueError):
                pass
        if self.env.context.get("bunna_allow_portal_without_cbs") and self.env.user and not self.env.user._is_public():
            return Emp.search([("user_id", "=", self.env.user.id)], limit=1)
        return Emp

    @api.model
    def _get_employee_cbs_phone(self, emp):
        """Return (phone, is_valid_ticket_format) from an hr.employee record for CBS lookup."""
        if not emp:
            return "", False
        candidates = []
        for fname in ("mobile_phone", "work_phone", "phone", "private_phone", "personal_phone", "phone_num"):
            if fname in emp._fields:
                raw = (getattr(emp, fname, False) or "").strip()
                if raw:
                    candidates.append(re.sub(r"\s+", "", raw))
        for cand in candidates:
            if self._is_valid_ticket_phone(cand):
                return cand, True
        for cand in candidates:
            if len(re.sub(r"\D", "", cand)) >= 9:
                return cand, False
        return "", False

    def _auto_search_finacle_cbs_vals(self, vals):
        """Run Finacle CBS lookup using customer identifiers in vals, partner, or linked hr.employee."""
        account_no = (vals.get("account_number") or "").strip()
        cif_no = (vals.get("cif_number") or "").strip()
        fayda_no = (vals.get("fayda_number") or "").strip()
        phone_no = (
            vals.get("partner_phone")
            or vals.get("phone_number")
            or vals.get("phone")
            or vals.get("partner_phone_secondary")
            or vals.get("secondary_phone")
            or ""
        ).strip()

        if not (account_no or cif_no or fayda_no or phone_no) and vals.get("partner_id"):
            try:
                p = self.env["res.partner"].sudo().browse(int(vals["partner_id"])).exists()
                if p:
                    account_no = (p.account_number or "").strip()
                    cif_no = (p.cif_number or "").strip()
                    fayda_no = (getattr(p, "fayda_number", False) or "").strip()
                    phone_no = (p.phone or (getattr(p, "mobile", False) if "mobile" in p._fields else "") or "").strip()
            except (TypeError, ValueError):
                pass

        if not (account_no or cif_no or fayda_no or phone_no):
            emp = self._resolve_employee_for_cbs_vals(vals)
            emp_phone, emp_phone_valid = self._get_employee_cbs_phone(emp)
            if emp_phone:
                phone_no = emp_phone
                if emp_phone_valid and not vals.get("partner_phone"):
                    vals["partner_phone"] = emp_phone

        if not (account_no or cif_no or fayda_no or phone_no):
            return False

        cbs_res = self.sudo().rpc_lookup_cbs({
            "account_number": account_no,
            "cif_number": cif_no,
            "fayda_number": fayda_no,
            "partner_phone": phone_no,
            "customer_status": vals.get("customer_status"),
            "customer_type": vals.get("customer_type"),
        })
        data = cbs_res.get("data") or {}
        if not cbs_res.get("success") or not data.get("cbs_searched"):
            return False

        vals["cbs_searched"] = True
        if not vals.get("cbs_lookup_status") and data.get("cbs_lookup_status"):
            vals["cbs_lookup_status"] = data["cbs_lookup_status"]
        if data.get("customer_status") and not vals.get("customer_status"):
            vals["customer_status"] = data["customer_status"]
        if data.get("customer_type") in ("internal", "external") and not vals.get("customer_type"):
            vals["customer_type"] = data["customer_type"]

        if data.get("partner_id"):
            if not vals.get("partner_id"):
                vals["partner_id"] = data["partner_id"]
            partner = self.env["res.partner"].sudo().browse(data["partner_id"]).exists()
            if partner:
                phone_cands = (phone_no, partner.phone)
                valid_name = (
                    data.get("customer_name")
                    if self._is_valid_customer_name(data.get("customer_name"), phone_cands)
                    else (partner.name if self._is_valid_customer_name(partner.name, phone_cands) else False)
                )
                raw_phone = partner.phone or data.get("partner_phone")
                has_cbs_acct = bool(
                    partner.account_number or data.get("account_number") or partner.cif_number or data.get("cif_number")
                )
                field_map = {
                    "customer_name": valid_name,
                    "partner_name": valid_name,
                    "account_number": partner.account_number or data.get("account_number"),
                    "cif_number": partner.cif_number or data.get("cif_number"),
                    "fayda_number": getattr(partner, "fayda_number", False) or data.get("fayda_number"),
                    "partner_phone": raw_phone if self._is_valid_ticket_phone(raw_phone) else False,
                    "partner_email": partner.email,
                    "account_type": (data.get("account_type") or getattr(partner, "account_type", False)) if has_cbs_acct else False,
                    "account_status": (data.get("account_status") or getattr(partner, "account_status", False)) if has_cbs_acct else False,
                    "customer_segment": getattr(partner, "customer_segment", False) if has_cbs_acct else False,
                    "preferred_language": getattr(partner, "preferred_language", False) if has_cbs_acct else False,
                    "account_branch_id": partner.branch_id.id if getattr(partner, "branch_id", False) else False,
                    "account_branch_name": getattr(partner, "branch_name", False) or (partner.branch_id.name if getattr(partner, "branch_id", False) else False),
                    "sol_id": getattr(partner, "sol_id", False),
                    "customer_district": getattr(partner, "district_name", False),
                    "customer_age": getattr(partner, "age", 0),
                    "customer_type_name": getattr(partner, "customer_type", False) if has_cbs_acct else False,
                    "acct_opn_date": getattr(partner, "acct_opn_date", False),
                    "mode_of_oper_code": getattr(partner, "mode_of_oper_code", False),
                    "account_ownership": getattr(partner, "account_ownership", False),
                }
                for k, v in field_map.items():
                    if v not in (None, False, "") and not vals.get(k):
                        vals[k] = v
        return True

    @api.model_create_multi

    def create(self, vals_list):

        default_team_param = self.env["ir.config_parameter"].sudo().get_param("bunna_helpdesk.default_team_id")

        # Fallback: if no default team is configured, use the Contact Center team,
        # or the first active team, so auto-assignment can run for tickets without a team.
        if not default_team_param or not str(default_team_param).isdigit():
            fallback_team = self.env["helpdesk.ticket.team"].sudo().search(
                [("name", "=ilike", "Contact Center")], limit=1
            )
            if not fallback_team:
                fallback_team = self.env["helpdesk.ticket.team"].sudo().search(
                    [("active", "=", True)], order="id asc", limit=1
                )
            if fallback_team:
                default_team_param = str(fallback_team.id)
        else:
            # Validate configured default team still exists
            if not self.env["helpdesk.ticket.team"].sudo().browse(int(default_team_param)).exists():
                fallback_team = self.env["helpdesk.ticket.team"].sudo().search(
                    [("name", "=ilike", "Contact Center")], limit=1
                )
                if not fallback_team:
                    fallback_team = self.env["helpdesk.ticket.team"].sudo().search(
                        [("active", "=", True)], order="id asc", limit=1
                    )
                if fallback_team:
                    default_team_param = str(fallback_team.id)
                else:
                    default_team_param = False

        for vals in vals_list:
            # Perform automatic Finacle CBS lookup when not already searched (unless explicitly automated system flow)
            is_automated_source = bool(
                self.env.context.get("bunna_skip_cbs_check")
                or self.env.context.get("mail_create_nolog")
                or self.env.context.get("fetchmail_cron_running")
                or self.env.user.id == 1  # root / OdooBot
                or (vals.get("name") and any(str(vals["name"]).startswith(p) for p in ("Telegram:", "Email:", "System:")))
            )
            if not is_automated_source and not vals.get("cbs_searched"):
                if self.env.context.get("bunna_require_cbs_button"):
                    raise ValidationError(_("The Finacle search is not made. First search in Finacle!"))
                self._auto_search_finacle_cbs_vals(vals)
                if not vals.get("cbs_searched") and not self.env.context.get("bunna_allow_portal_without_cbs"):
                    raise ValidationError(_("The Finacle search is not made. First search in Finacle!"))

            # Safely strip "company_id": False / null and empty "channel_type" so defaults take effect
            if "company_id" in vals and not vals["company_id"]:
                vals.pop("company_id", None)
            if "channel_type" in vals and not vals["channel_type"]:
                vals.pop("channel_type", None)

            # Map frontend aliases gracefully

            if "subject" in vals and not vals.get("name"):

                vals["name"] = vals.pop("subject")

            elif "subject" in vals:

                vals.pop("subject")

            # Map phone aliases

            if vals.get("phone_number"):

                if not vals.get("partner_phone"):

                    vals["partner_phone"] = vals["phone_number"]

            if "phone" in vals and not vals.get("partner_phone"):

                vals["partner_phone"] = vals.pop("phone")

            elif "phone" in vals:

                vals.pop("phone")

            if vals.get("partner_phone") and not vals.get("phone_number"):

                vals["phone_number"] = vals["partner_phone"]

            if "secondary_phone" in vals and not vals.get("partner_phone_secondary"):

                vals["partner_phone_secondary"] = vals.pop("secondary_phone")

            elif "secondary_phone" in vals:

                vals.pop("secondary_phone")

            if "communication_channel" in vals and not vals.get("channel_type"):

                vals["channel_type"] = vals.pop("communication_channel")

            elif "communication_channel" in vals:

                vals.pop("communication_channel")

            # Map email aliases

            if vals.get("customer_email"):

                if not vals.get("partner_email"):

                    vals["partner_email"] = vals["customer_email"]

            if "email" in vals and not vals.get("partner_email"):

                vals["partner_email"] = vals.pop("email")

            elif "email" in vals:

                vals.pop("email")

            if vals.get("partner_email") and not vals.get("customer_email"):

                vals["customer_email"] = vals["partner_email"]

            # Map customer inquires aliases

            inq_val = vals.get("customer_inquires") or vals.get("customer_inquiries") or vals.get("customer_inquiry")

            if inq_val:

                vals["customer_inquires"] = inq_val

                if not vals.get("customer_request_details"):

                    vals["customer_request_details"] = inq_val

                if not vals.get("description"):

                    vals["description"] = f"<p>{inq_val}</p>"

            # Keep customer_name only when it is a genuine name; never fall back to phone/account/placeholder.
            phone_cands = (vals.get("partner_phone"), vals.get("phone_number"), vals.get("partner_phone_secondary"))
            raw_cust = vals.get("customer_name")
            raw_part = vals.get("partner_name")
            if raw_cust and not self._is_valid_customer_name(raw_cust, phone_cands):
                raw_cust = False
            if raw_part and not self._is_valid_customer_name(raw_part, phone_cands):
                raw_part = False
            if not raw_cust and raw_part:
                raw_cust = raw_part
            if not raw_cust and vals.get("partner_id"):
                p_rec = self.env["res.partner"].sudo().browse(vals["partner_id"]).exists()
                if p_rec and self._is_valid_customer_name(p_rec.name, phone_cands + (p_rec.phone,)):
                    raw_cust = p_rec.name
                    if not raw_part:
                        raw_part = p_rec.name
            vals["customer_name"] = raw_cust or False
            vals["partner_name"] = raw_part or raw_cust or False

            if not vals.get("company_id"):

                company_id = False

                if vals.get("team_id"):

                    # Ticket creation can legitimately route to a configured team
                    # outside the creator's team visibility domain. Read the
                    # routing metadata internally; the ticket record rules still
                    # control which tickets the user can access after creation.
                    team = self.env["helpdesk.ticket.team"].sudo().browse(vals["team_id"])

                    if team.company_id:

                        company_id = team.company_id.id

                if not company_id and vals.get("operating_unit_id"):

                    ou = self.env["operating.unit"].sudo().browse(vals["operating_unit_id"])

                    if ou.company_id:

                        company_id = ou.company_id.id

                if not company_id:

                    company = self.env.company or self.env.user.company_id or self.env.ref("base.main_company", raise_if_not_found=False)

                    company_id = company.id if company else 1

                vals["company_id"] = company_id

            if vals.get("operating_unit_id") and not vals.get("original_operating_unit_id"):

                vals["original_operating_unit_id"] = vals["operating_unit_id"]

            # Operation routing: All cases/operations strictly route to their assigned team

            if vals.get("operation_id"):

                op = self.env["helpdesk.team.operation"].browse(vals["operation_id"])

                if op.team_id:

                    vals["team_id"] = op.team_id.id

                if op.default_priority and not vals.get("priority"):

                    vals["priority"] = op.default_priority

                if op.case_type_id and not vals.get("case_type_id"):

                    vals["case_type_id"] = op.case_type_id.id

                if op.service_id and not vals.get("service_id"):

                    vals["service_id"] = op.service_id.id

                    if op.service_id.family_id and not vals.get("service_family_id"):

                        vals["service_family_id"] = op.service_id.family_id.id

                if op.service_sub_category_id and not vals.get("service_sub_category_id"):

                    vals["service_sub_category_id"] = op.service_sub_category_id.id

            # Auto-fill Service, Service Provider, and Sub-Service Provider from Sub Service / Service
            sub_rec = (
                self.env["helpdesk.service.sub.category"].sudo().browse(vals["service_sub_category_id"]).exists()
                if vals.get("service_sub_category_id")
                else False
            )
            srv_rec = (
                self.env["helpdesk.service"].sudo().browse(vals["service_id"]).exists()
                if vals.get("service_id")
                else False
            )
            if sub_rec:
                if sub_rec.service_id and not vals.get("service_id"):
                    srv_rec = sub_rec.service_id
                    vals["service_id"] = srv_rec.id
                if sub_rec.default_priority and not vals.get("priority"):
                    vals["priority"] = sub_rec.default_priority
            if srv_rec and srv_rec.family_id and not vals.get("service_family_id"):
                vals["service_family_id"] = srv_rec.family_id.id

            if sub_rec or srv_rec:
                curr_ou = (
                    self.env["operating.unit"].sudo().browse(vals["operating_unit_id"]).exists()
                    if vals.get("operating_unit_id")
                    else False
                )
                sub_ou, parent_ou, svc_coach, team = self._resolve_service_catalogue_provider_info(
                    sub=sub_rec, srv=srv_rec, current_ou=curr_ou
                )
                if sub_ou and not vals.get("operating_unit_id"):
                    vals["operating_unit_id"] = sub_ou.id
                    if not vals.get("original_operating_unit_id"):
                        vals["original_operating_unit_id"] = sub_ou.id
                if parent_ou and not vals.get("parent_operating_unit_id"):
                    vals["parent_operating_unit_id"] = parent_ou.id
                if team and not vals.get("team_id"):
                    vals["team_id"] = team.id
                if not vals.get("sub_service_provider_coach_id"):
                    target_ou_id = vals.get("operating_unit_id")
                    Emp = self.env["hr.employee"].sudo()
                    PubEmp = self.env["hr.employee.public"].sudo()
                    if target_ou_id:
                        raw_coach_ids = list(Emp._get_cached_authorized_coach_ids((int(target_ou_id),)))
                    else:
                        raw_coach_ids = list(Emp._get_cached_all_authorized_coach_ids())
                    # Only allow coach IDs that actually exist in hr.employee.public for active company scope
                    valid_coach_ids = (
                        PubEmp.sudo().search([("id", "in", raw_coach_ids)]).ids
                        if raw_coach_ids
                        else []
                    )
                    if (
                        svc_coach
                        and svc_coach.id in valid_coach_ids
                        and PubEmp.browse(svc_coach.id).exists()
                    ):
                        vals["sub_service_provider_coach_id"] = svc_coach.id
                    elif not svc_coach and target_ou_id and len(valid_coach_ids) == 1 and PubEmp.browse(valid_coach_ids[0]).exists():
                        vals["sub_service_provider_coach_id"] = valid_coach_ids[0]

            if not vals.get("team_id") and default_team_param and str(default_team_param).isdigit():

                vals["team_id"] = int(default_team_param)

            # Auto-sync Communication Channel (channel_type) from channel_id

            if vals.get("channel_id") and (not vals.get("channel_type") or vals.get("channel_type") == "phone"):

                ch = self.env["helpdesk.ticket.channel"].browse(vals["channel_id"])

                if ch.exists() and ch.name:

                    ch_map = {

                        "api": "api",

                        "phone": "phone",

                        "email": "email",

                        "web": "web_portal",

                        "telegram": "telegram",

                        "whatsapp": "whatsapp",

                        "chatbot": "chatbot",

                    }

                    if ch.name.lower().strip() in ch_map:

                        vals["channel_type"] = ch_map[ch.name.lower().strip()]

            if not vals.get("customer_request_details") and vals.get("description"):

                vals["customer_request_details"] = tools.html2plaintext(vals["description"]).strip()

            if vals.get("stage_id") and not self.env.context.get("bypass_stage_guard"):
                target_stage = self.env["helpdesk.ticket.stage"].sudo().browse(int(vals["stage_id"]))
                if self._is_closed_stage(target_stage):
                    raise ValidationError(_(
                        "Direct or unauthorized transition from 'New' to 'Closed' is not allowed. "
                        "A new ticket must be processed and resolved before it can be closed."
                    ))
                if self._is_review_stage(target_stage) and not self.env.context.get("from_done_wizard"):
                    raise ValidationError(_(
                        "Direct or unauthorized transition from 'New' to 'Review' is not allowed. "
                        "Please process the ticket and use 'Resolve' to submit for Review."
                    ))
                if self._is_in_progress_stage(target_stage) and not (
                    self.env.su or self.env.user.id == 1
                ):
                    raise ValidationError(_(
                        "Direct or unauthorized transition from 'New' to 'In Progress' is not allowed. "
                        "Save the ticket in 'New' first, then accept it."
                    ))

            explicit_cc_agent_id = vals.get("contact_center_agent_id")
            cc_emp_user = False
            if explicit_cc_agent_id:
                cc_emp = self.env["hr.employee"].sudo().search(
                    [("id", "=", int(explicit_cc_agent_id)), ("active", "=", True)], limit=1
                )
                if cc_emp and cc_emp.user_id and cc_emp.user_id.active and not cc_emp.user_id.share:
                    cc_emp_user = cc_emp.user_id

            req_path = ""
            try:
                if http.request and getattr(http.request, "httprequest", None):
                    req_path = http.request.httprequest.path or ""
            except RuntimeError:
                pass

            is_api_ticket = bool(
                self.env.context.get("bunna_third_party_api")
                or vals.get("channel_type") == "api"
                or req_path.startswith("/json/2/")
            )

            is_frontline = (

                not self.env.user.has_group("bunna_helpdesk.group_helpdesk_back_line")

                or getattr(self.env.user, "helpdesk_role", "") in ("contact_center", "front_line", "support")

            )

            web_channel = self.env.ref("bunna_helpdesk.helpdesk_ticket_channel_web", raise_if_not_found=False)

            is_portal_ticket = bool(
                self.env.context.get("bunna_allow_portal_without_cbs")
                or vals.get("channel_type") == "web_portal"
                or (web_channel and vals.get("channel_id") == web_channel.id)
            )

            is_manual_create = bool(
                not is_api_ticket
                and not is_portal_ticket
                and not self.env.context.get("install_mode")
                and not self.env.context.get("fetchmail_cron_running")
            )

            if is_manual_create or (is_frontline and not (is_api_ticket and (vals.get("user_id") or cc_emp_user))):

                vals["user_id"] = False
                if is_manual_create:
                    vals.pop("assigned_date", None)

            if is_portal_ticket:
                if not vals.get("channel_type"):
                    vals["channel_type"] = "web_portal"
                if not explicit_cc_agent_id:
                    vals["contact_center_agent_id"] = False
            elif explicit_cc_agent_id:
                if is_api_ticket and cc_emp_user:
                    vals["user_id"] = cc_emp_user.id
            elif not self.env.context.get("bunna_third_party_api"):

                cc_agent = self._default_contact_center_agent_id()

                if cc_agent:

                    vals["contact_center_agent_id"] = cc_agent

            if vals.get("user_id") and not vals.get("assigned_date"):

                vals["assigned_date"] = fields.Datetime.now()

            if vals.get("team_id"):

                # Use the same privileged routing lookup as above so frontline
                # users can save tickets routed to a team hidden by team rules.
                team = self.env["helpdesk.ticket.team"].sudo().browse([vals["team_id"]])

                if team.company_id:

                    vals["company_id"] = team.company_id.id

                if "stage_id" not in vals:

                    vals["stage_id"] = team._get_applicable_stages()[:1].id

                # Auto-assign on create (if not already set)

                if not vals.get("user_id"):

                    if is_portal_ticket:

                        # Portal tickets: assign randomly to an eligible
                        # Contact Center Front Line user with ticket access right.

                        next_user = team._get_random_contact_center_frontline_user(
                            company_id=vals.get("company_id") or team.company_id.id
                        )

                    elif is_api_ticket:

                        # Third-party API tickets: assign only to an eligible
                        # Contact Center Front Line user with ticket access right.

                        next_user = team._get_next_third_party_api_user()

                    elif is_manual_create:

                        # Manual tickets remain unassigned in New stage until escalated
                        next_user = False

                    elif team.assignment_method != "manual":

                        next_user = team._get_next_user()

                    elif (
                        not is_frontline
                        and getattr((team.company_id or self.env.company), "helpdesk_mgmt_ticket_auto_assign", False)
                        and self.env.user.active
                        and not self.env.user.share
                        and self.env.user in team.user_ids
                    ):

                        next_user = self.env.user

                    else:

                        next_user = False

                    if next_user:

                        vals["user_id"] = next_user.id

                        if is_api_ticket and not explicit_cc_agent_id and not is_portal_ticket:
                            next_cc_emp_id = self.with_user(next_user)._default_contact_center_agent_id()
                            if next_cc_emp_id:
                                vals["contact_center_agent_id"] = next_cc_emp_id

                        if not vals.get("assigned_date"):

                            vals["assigned_date"] = fields.Datetime.now()

            if is_portal_ticket and not vals.get("user_id"):

                next_user = self.env["helpdesk.ticket.team"]._get_random_contact_center_frontline_user(
                    company_id=vals.get("company_id") or self.env.company.id
                )

                if next_user:

                    vals["user_id"] = next_user.id

                    if not vals.get("assigned_date"):

                        vals["assigned_date"] = fields.Datetime.now()

            if self.env.context.get("fetchmail_cron_running") and not vals.get("channel_id"):

                channel_email_id = self.env.ref(

                    "bunna_helpdesk.helpdesk_ticket_channel_email",

                    raise_if_not_found=False,

                )

                if channel_email_id:

                    vals["channel_id"] = channel_email_id.id

        ch_map = {

            "mobile app": "mobile_banking",

            "mobile_app": "mobile_banking",

            "mobile": "mobile_banking",

            "mobile banking": "mobile_banking",

            "mobile_banking": "mobile_banking",

            "app": "mobile_banking",

            "web": "web_portal",

            "web portal": "web_portal",

            "web_portal": "web_portal",

            "website": "web_portal",

            "portal": "web_portal",

            "tidio": "tidio_chat",

            "tidio chat": "tidio_chat",

            "tidio_chat": "tidio_chat",

            "call": "phone",

            "phone": "phone",

            "ivr": "phone",

            "phone call": "phone",

            "contact center": "phone",

            "email": "email",

            "mail": "email",

            "telegram": "telegram",

            "tg": "telegram",

            "whatsapp": "whatsapp",

            "wa": "whatsapp",

            "instagram": "instagram",

            "ig": "instagram",

            "facebook": "facebook",

            "fb": "facebook",

            "messenger": "facebook",

            "chatbot": "chatbot",

            "bot": "chatbot",

            "chat": "chatbot",

            "branch": "branch_walkin",

            "branch walkin": "branch_walkin",

            "branch walk-in": "branch_walkin",

            "walkin": "branch_walkin",

            "walk-in": "branch_walkin",

            "branch_walkin": "branch_walkin",

            "sms": "sms",

            "ussd": "sms",

            "sms / ussd": "sms",

            "api": "api",

            "rest": "api",

            "rest api": "api",

            "rest_api": "api",

            "integration": "api",

            "other": "other",

        }

        for v in vals_list:

            if not v.get("channel_type"):

                v["channel_type"] = "phone"

            else:

                raw_ch = str(v["channel_type"]).strip().lower()

                v["channel_type"] = ch_map.get(raw_ch, raw_ch)

            valid_channel_keys = dict(self._fields["channel_type"].selection).keys()

            if v["channel_type"] not in valid_channel_keys:

                v["channel_type"] = "phone"

            if not v.get("description"):
                alt_desc = v.get("customer_request_details") or v.get("inquiry_summary")
                if alt_desc:
                    v["description"] = alt_desc

            if v.get("partner_phone_secondary") and not v.get("partner_phone"):

                v["partner_phone"] = v["partner_phone_secondary"]

            if v.get("partner_phone") and not v.get("partner_phone_secondary"):

                v["partner_phone_secondary"] = v["partner_phone"]

            if v.get("number", "/") == "/":

                v["number"] = self._prepare_ticket_number(v)

            if not v.get("name") or v.get("name") in ("/", "New", "New Ticket", False):

                v["name"] = v.get("number") or "/"

        tickets = super().create(vals_list)

        tickets._sla_apply()

        for ticket in tickets:

            if ticket.stage_id:

                ticket._sla_mark_reached(ticket.stage_id.id)

        for ticket in tickets:

            if not ticket.name or ticket.name in ("/", "New", ticket.number):
                auto_title = ticket._generate_ticket_title()
                if auto_title and auto_title != ticket.name:
                    ticket.with_context(
                        mail_notrack=True,
                        skip_ou_user_constraint=True,
                        bunna_skip_auto_cc_agent=True,
                    ).write({"name": auto_title})

            if ticket.team_id:

                ticket._notify_ticket_created_team(reassigned=False)

            if ticket.user_id:

                ticket._notify_ticket_assigned()

            if ticket.priority in ("2", "3"):

                ticket._notify_ticket_urgent()

        self.env["helpdesk.ticket.team"].sudo()._invalidate_dashboard_cache()

        return tickets

    def copy(self, default=None):

        self.ensure_one()

        if default is None:

            default = {}

        if "number" not in default:

            default["number"] = self._prepare_ticket_number(default)

        res = super().copy(default)

        return res

    def write(self, vals):

        if (
            not vals.get("contact_center_agent_id")
            and not self.env.su
            and not self.env.context.get("bunna_allow_portal_without_cbs")
            and not self.env.context.get("bunna_skip_auto_cc_agent")
            and not self.env.context.get("mail_notrack")
            and not self.env.context.get("tracking_disable")
            and not self.env.context.get("install_mode")
            and self.env.user
            and self.env.user.id != 1
            and not self.env.user.share
        ):
            system_only_fields = {
                "sla_ids", "sla_status", "ola_status", "sla_reached_date",
                "ola_reached_date", "message_main_attachment_id",
                "message_follower_ids", "activity_ids",
            }
            if vals and not (set(vals.keys()) <= system_only_fields):
                portal_without_agent = self.filtered(
                    lambda t: (
                        (vals.get("channel_type") or t.channel_type) == "web_portal"
                        and not t.sudo().contact_center_agent_id
                    )
                )
                if portal_without_agent:
                    editor_emp_id = self._default_contact_center_agent_id()
                    if editor_emp_id:
                        if len(portal_without_agent) == len(self):
                            vals["contact_center_agent_id"] = editor_emp_id
                        else:
                            portal_without_agent.with_context(
                                bunna_skip_auto_cc_agent=True
                            ).write({"contact_center_agent_id": editor_emp_id})

        if "phone_number" in vals and not vals.get("partner_phone"):

            vals["partner_phone"] = vals["phone_number"]

        if "customer_email" in vals and not vals.get("partner_email"):

            vals["partner_email"] = vals["customer_email"]

        inq_val = vals.get("customer_inquires") or vals.get("customer_inquiries") or vals.get("customer_inquiry")

        if inq_val:

            if not vals.get("customer_request_details"):

                vals["customer_request_details"] = inq_val

            if not vals.get("description"):

                vals["description"] = f"<p>{inq_val}</p>"

        if "customer_name" in vals and not vals.get("partner_name"):

            vals["partner_name"] = vals["customer_name"]

        elif "partner_name" in vals and not vals.get("customer_name"):

            if self._is_valid_customer_name(vals["partner_name"]):
                vals["customer_name"] = vals["partner_name"]

        if "description" in vals and not vals.get("customer_request_details"):

            vals["customer_request_details"] = (
                tools.html2plaintext(vals["description"]).strip() if vals["description"] else False
            )

        if "company_id" in vals and not vals["company_id"]:

            vals.pop("company_id")

        now = fields.Datetime.now()

        if "name" in vals and (not vals["name"] or vals["name"] in ("/", "New")):

            vals.pop("name")

        # Route team if operation is changed

        if "operation_id" in vals and vals.get("operation_id"):

            op = self.env["helpdesk.team.operation"].browse(vals["operation_id"])

            if op.team_id:

                vals["team_id"] = op.team_id.id

        # Lock escalated tickets for users who are no longer the active assignee
        if (
            not self.env.su
            and not self.env.context.get("bypass_stage_guard")
            and not self.env.context.get("bunna_allow_portal_without_cbs")
            and not self.env.context.get("mail_notrack")
            and not self.env.context.get("tracking_disable")
            and self.env.user
            and self.env.user.id != 1
            and vals
            and not (set(vals.keys()) <= {
                "sla_ids", "sla_status", "ola_status", "sla_reached_date",
                "ola_reached_date", "message_main_attachment_id",
                "message_follower_ids", "activity_ids",
            })
        ):
            self._check_escalation_action_allowed(_("modify or perform actions on"))

        # Front-line resolving ticket redirection: Front-line users cannot directly resolve;

        # resolving a ticket moves it to Review stage for Back-Line audit.

        if vals.get("stage_id") and not self.env.context.get("bypass_stage_guard"):

            self._check_escalation_action_allowed(_("change the stage of"))

            target_stage = self.env["helpdesk.ticket.stage"].browse(vals["stage_id"])

            for _ticket in self:
                curr_stage = _ticket.stage_id
                if curr_stage and target_stage and target_stage.id != curr_stage.id:
                    if self._is_new_stage(curr_stage) and self._is_closed_stage(target_stage):
                        raise ValidationError(_(
                            "Direct transition from 'New' to 'Closed' is not allowed for ticket '%s'. "
                            "Please process and resolve the ticket before closing it."
                        ) % (_ticket.number or _ticket.name))
                    if self._is_new_stage(curr_stage) and self._is_review_stage(target_stage) and not self.env.context.get("from_done_wizard"):
                        raise ValidationError(_(
                            "Direct or unauthorized transition from 'New' to 'Review' is not allowed for ticket '%s'. "
                            "Please accept the ticket ('In Progress') and use 'Resolve' to submit for Review."
                        ) % (_ticket.number or _ticket.name))
                    if self._is_new_stage(curr_stage) and self._is_in_progress_stage(target_stage):
                        if not _ticket._user_can_accept_ticket():
                            if (
                                not self.env.su
                                and self.env.user.id != 1
                                and _ticket.create_uid
                                and _ticket.create_uid.id == self.env.user.id
                            ):
                                raise ValidationError(_(
                                    "The ticket creator is not allowed to move ticket '%s' from 'New' to 'In Progress'."
                                ) % (_ticket.number or _ticket.name))
                            raise ValidationError(_(
                                "You are not authorized to move ticket '%s' from 'New' to 'In Progress'."
                            ) % (_ticket.number or _ticket.name))
                    if self._is_new_stage(curr_stage) and self.env.user.id != 1:
                        _ticket._check_mandatory_fields_before_leaving_new(target_stage.name, vals=vals)

            target_name = (target_stage.name or "").lower()

            if not self._is_closed_stage(target_stage) and (target_stage.closed or any(kw in target_name for kw in ("resolve", "resolved", "done"))):

                curr_user = self.env.user

                is_fl = (

                    curr_user.has_group("bunna_helpdesk.group_helpdesk_front_line")

                    or curr_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")

                    or curr_user.has_group("bunna_helpdesk.group_helpdesk_contact_center")

                    or getattr(curr_user, "helpdesk_role", "") in ("contact_center", "contact_center_front_line", "front_line", "support")

                )

                is_bl = (

                    curr_user.has_group("bunna_helpdesk.group_helpdesk_back_line")

                    or curr_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")

                    or curr_user.has_group("bunna_helpdesk.group_helpdesk_team_leader")

                    or curr_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")

                    or curr_user.has_group("bunna_helpdesk.group_helpdesk_manager")

                    or curr_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")

                    or curr_user.has_group("base.group_erp_manager")

                    or getattr(curr_user, "helpdesk_role", "") in ("back_line", "contact_center_back_line", "team_leader", "contact_center_team_leader", "contact_center_director", "manager", "admin")

                )

                # A user has exactly one Helpdesk role. The role decides the route, so a Front-line
                # user who also holds a Back-line group still sends the ticket to Review.

                role = getattr(curr_user, "helpdesk_role", "") or ""

                routes_to_review = (

                    role in ("contact_center", "contact_center_front_line", "front_line")

                    if role

                    else (is_fl and not is_bl)

                )

                if routes_to_review:
                    if not self.is_audit_approved and not self.env.context.get("from_frontline_resolve"):
                        review_stage = self.env["helpdesk.ticket.stage"].search(
                            ["|", ("name", "=ilike", "Review"), ("name", "=ilike", "Under Review")], limit=1
                        )
                        if not review_stage:
                            review_stage = self.env["helpdesk.ticket.stage"].create({
                                "name": "Review",
                                "sequence": 4,
                                "closed": False,
                                "company_id": self.env.company.id or 1,
                            })
                        vals["stage_id"] = review_stage.id
                        vals["is_under_review"] = True
                        vals["is_audit_approved"] = False
                        vals["review_submitted_by_id"] = curr_user.id
                        vals["review_submitted_at"] = fields.Datetime.now()
                        bl_user = self._find_target_backline_user()
                        if bl_user:
                            vals["user_id"] = bl_user.id
                    else:
                        vals["resolved_by_id"] = curr_user.id
                        vals["is_resolved"] = True
                elif is_bl and not self.env.context.get("from_done_wizard") and len(self) == 1:
                    is_review_case = bool(
                        self.is_under_review
                        or (self.stage_id and "review" in (self.stage_id.name or "").lower())
                        or self.review_submitted_by_id
                    )
                    if is_review_case and not self.is_escalated and self.escalation_level <= 1:
                        fl_agent = (
                            self.review_submitted_by_id
                            or (
                                self.contact_center_agent_id.user_id
                                if self.contact_center_agent_id and self.contact_center_agent_id.user_id
                                else False
                            )
                            or (
                                self.create_uid
                                if self.create_uid and not self.create_uid.share and self.create_uid.id not in (1, 2)
                                else False
                            )
                        )
                        if fl_agent and fl_agent.id != curr_user.id:
                            vals.setdefault("reviewed_by_id", curr_user.id)
                            vals.setdefault("reviewed_at", fields.Datetime.now())
                            vals.setdefault("review_decision", "approved")
                            vals.setdefault("is_audit_approved", True)
                            vals.setdefault("is_under_review", False)
                            vals.setdefault("is_resolved", True)
                            vals.setdefault("resolved_by_id", fl_agent.id)
                            vals.setdefault("user_id", fl_agent.id)
                            vals.setdefault("closed_date", fields.Datetime.now())

        stage_changed = "stage_id" in vals

        user_changed = "user_id" in vals

        prio_changed = "priority" in vals

        team_changed = "team_id" in vals

        old_data = {}

        if stage_changed or user_changed or prio_changed or team_changed:

            old_data = {

                t.id: {

                    "stage_id": t.stage_id,

                    "user_id": t.user_id,

                    "priority": t.priority,

                    "team_id": t.team_id,

                }

                for t in self

            }

        for _ticket in self:

            if vals.get("stage_id"):

                stage = self.env["helpdesk.ticket.stage"].browse([vals["stage_id"]])

                current_stage = _ticket.stage_id

                # Enforce rule: Resolved, Closed, and Rejected tickets can only be Reopened (or Closed if Resolved)

                if current_stage and stage and stage.id != current_stage.id and not self.env.context.get("bypass_stage_guard"):

                    curr_name = (current_stage.name or "").lower()

                    target_name = (stage.name or "").lower()

                    is_target_reopen = "reopen" in target_name
                    is_current_reopenable = (
                        current_stage.closed
                        or _ticket.closed
                        or "done" in curr_name
                        or "resolv" in curr_name
                        or "clos" in curr_name
                        or "reject" in curr_name
                        or "cancel" in curr_name
                        or getattr(_ticket, "is_rejected", False)
                    )
                    if is_target_reopen and not is_current_reopenable:
                        raise ValidationError(_(
                            "Ticket '%s' is in stage '%s'. Only Resolved, Rejected, Cancelled, or Closed tickets can be reopened."
                        ) % (_ticket.number or _ticket.name, current_stage.name or ""))
                    # 1. Resolved tickets: can only transition to Reopen or Closed

                    if "done" in curr_name or "resolved" in curr_name or "resolve" in curr_name:

                        is_allowed = (

                            "reopen" in target_name

                            or "close" in target_name

                            or stage.closed

                        )

                        if not is_allowed:

                            raise ValidationError(_(

                                "Ticket '%s' is already marked as Resolved. Once a ticket is Resolved, it can only be Closed or Reopened. "

                                "To change its stage to '%s', you must first Reopen the ticket."

                            ) % (_ticket.number or _ticket.name, stage.name))

                    # 2. Cancelled tickets: can only transition to Reopen
                    elif "cancel" in curr_name:
                        is_allowed = "reopen" in target_name
                        if not is_allowed:
                            raise ValidationError(_(
                                "Ticket '%s' is Cancelled. Once a ticket is Cancelled, it can only be Reopened. "
                                "To change its stage to '%s', you must first Reopen the ticket."
                            ) % (_ticket.number or _ticket.name, stage.name))
                    # 3. Closed tickets: can only transition to Reopen

                    elif "close" in curr_name or current_stage.closed or _ticket.closed:

                        is_allowed = "reopen" in target_name

                        if not is_allowed:

                            raise ValidationError(_(

                                "Ticket '%s' is Closed. Once a ticket is Closed, it can only be Reopened. "

                                "To change its stage to '%s', you must first Reopen the ticket."

                            ) % (_ticket.number or _ticket.name, stage.name))

                    # 4. Rejected tickets: can only transition to Reopen

                    elif "reject" in curr_name or getattr(_ticket, "is_rejected", False):

                        is_allowed = "reopen" in target_name

                        if not is_allowed:

                            raise ValidationError(_(

                                "Ticket '%s' is Rejected. Once a ticket is Rejected, it can only be Reopened. "

                                "To change its stage to '%s', you must first Reopen the ticket."

                            ) % (_ticket.number or _ticket.name, stage.name))

                vals["last_stage_update"] = now

                st_lower_pre = (stage.name or "").lower()
                is_resolved_target = any(w in st_lower_pre for w in ("resolved", "resolve", "done", "solved")) and not any(w in st_lower_pre for w in ("reopen", "reject", "cancel"))
                if stage.closed or is_resolved_target:

                    vals.setdefault("closed_date", now)

                if is_resolved_target and not stage.closed and "resolved_by_id" not in vals and not any(t.resolved_by_id for t in self):

                    vals["resolved_by_id"] = self.env.user.id

                if stage and "reject" in (stage.name or "").lower():

                    reason = vals.get("rejection_reason") or _ticket.rejection_reason

                    if not reason or not str(reason).strip():

                        raise ValidationError(_(

                            "A Rejection Reason is required to reject a ticket. "

                            "Please use the 'Reject' button to provide the rejection reason."

                        ))

                    vals["is_rejected"] = True

                if stage and "escalat" in (stage.name or "").lower():

                    vals["is_escalated"] = True

                if stage and not stage.closed and "done" not in (stage.name or "").lower() and "resolved" not in (stage.name or "").lower() and "resolve" not in (stage.name or "").lower():

                    if "escalated_agent_response" not in vals:

                        vals["escalated_agent_response"] = False

                if stage:
                    st_lower = (stage.name or "").lower()
                    keep_audit = (
                        not any(t in st_lower for t in ("reopen", "reject", "cancel"))
                        and (
                            "review" in st_lower
                            or "resolve" in st_lower
                            or "done" in st_lower
                            or "solved" in st_lower
                            or "close" in st_lower
                            or bool(stage.closed)
                        )
                    )
                    if not keep_audit:
                        vals.setdefault("is_audit_approved", False)
                        vals.setdefault("is_under_review", False)
                        if not stage.closed and not any(t in st_lower for t in ("reject", "cancel")):
                            vals.setdefault("is_resolved", False)

            if vals.get("user_id"):

                vals["assigned_date"] = now

        res = super().write(vals)

        if any(k in vals for k in ("service_id", "service_sub_category_id", "service_family_id", "partner_id", "account_number")):

            self._update_ticket_title_if_auto()

        # SLA: re-apply when team/priority/tags/service/operating unit change

        if any(k in vals for k in (
            "team_id",
            "priority",
            "tag_ids",
            "service_id",
            "service_sub_category_id",
            "operating_unit_id",
            "parent_operating_unit_id",
            "sub_service_provider_coach_id",
            "escalated_to_team_id",
        )):

            self._sla_apply()

        # SLA: mark reached when stage changes

        if stage_changed and vals.get("stage_id"):

            self._sla_mark_reached(vals["stage_id"])

        # Rating: send survey via Bunna Email & SMS gateway when ticket is resolved (not closed) and team uses ratings
        if stage_changed and vals.get("stage_id"):
            stage = self.env["helpdesk.ticket.stage"].browse(vals["stage_id"])
            stage_name = (stage.name or "").lower()
            is_resolved_stage = (not stage.closed) and any(w in stage_name for w in ("resolve", "resolved", "done"))
            if is_resolved_stage:
                eligible_ids = []
                for ticket in self:
                    if ticket.team_id and not ticket.team_id.use_rating:
                        continue
                    if ticket.rating_email_sent or ticket.rating_sms_sent or ticket.completion_email_sent or ticket.completion_sms_sent:
                        continue
                    has_contact = bool(
                        ticket.partner_email
                        or (ticket.partner_id and ticket.partner_id.email)
                        or ticket._bunna_sms_phone()[0]
                    )
                    if has_contact:
                        eligible_ids.append(ticket.id)

                if eligible_ids:
                    if odoo_module.current_test or getattr(threading.current_thread(), "testing", False):
                        self.browse(eligible_ids)._dispatch_rating_survey_notifications(
                            channels=("email", "sms"),
                            post_chatter=False,
                        )
                    else:
                        db_name = self.env.cr.dbname

                        def _bg_send_resolved_rating():
                            try:
                                from odoo import SUPERUSER_ID, api
                                from odoo.modules.registry import Registry
                                with Registry(db_name).cursor() as fresh_cr:
                                    f_env = api.Environment(fresh_cr, SUPERUSER_ID, {})
                                    t_recs = f_env["helpdesk.ticket"].browse(eligible_ids).exists()
                                    if t_recs:
                                        t_recs._dispatch_rating_survey_notifications(
                                            channels=("email", "sms"),
                                            post_chatter=False,
                                        )
                                        fresh_cr.commit()
                            except Exception as err:
                                _logger.warning("Failed to auto-send resolved rating survey: %s", err)

                        self.env.cr.postcommit.add(lambda: threading.Thread(target=_bg_send_resolved_rating, daemon=True).start())

        # ── Notifications for Discuss / Chatter ──────────────────────────────

        for ticket in self:

            old = old_data.get(ticket.id, {})

            # 1. Assignment notification

            if user_changed and not self.env.context.get("skip_assign_notification"):

                old_user = old.get("user_id")

                if ticket.user_id and ticket.user_id != old_user:

                    ticket._notify_ticket_assigned(previous_user=old_user)

                    if getattr(ticket.user_id, "is_on_leave", False):

                        status_str = ticket.user_id.leave_status_text or _("on leave")

                        ticket.message_post(

                            body=(

                                f"<div><strong>⚠️ Agent on Leave Notice:</strong> "

                                f"This ticket has been assigned to <strong>{ticket.user_id.name}</strong> "

                                f"who is currently <em>{status_str}</em>. "

                                f"Please consider reassigning to an active agent to avoid resolution delays.</div>"

                            ),

                            subtype_xmlid="mail.mt_note",

                            body_is_html=True,

                        )

            # 2. Team reassignment notification

            if team_changed and not self.env.context.get("skip_team_notification"):

                old_team = old.get("team_id")

                if ticket.team_id and ticket.team_id != old_team:

                    ticket._notify_ticket_created_team(reassigned=True, previous_team=old_team)

            # 3. Stage change / resolution notification

            if stage_changed:

                old_stage = old.get("stage_id")

                new_stage = ticket.stage_id

                if new_stage and old_stage != new_stage:

                    if new_stage.closed and (not old_stage or not old_stage.closed):

                        ticket._notify_ticket_resolved(new_stage)

                    elif old_stage and old_stage.closed and not new_stage.closed:

                        ticket._notify_ticket_reopened(new_stage)

            # 4. Priority escalation

            if prio_changed and vals.get("priority") in ("2", "3"):

                old_prio = old.get("priority")

                if old_prio != ticket.priority:

                    ticket._notify_ticket_urgent()

        if any(k in vals for k in ("stage_id", "is_resolved", "is_audit_approved", "resolved_by_id", "review_submitted_by_id", "reviewed_by_id", "user_id", "team_id", "priority", "is_escalated", "is_rejected", "closed_date", "active")):
            self.env["helpdesk.ticket.team"].sudo()._invalidate_dashboard_cache()

        return res

    def action_duplicate_tickets(self):

        for ticket in self.browse(self.env.context["active_ids"]):

            ticket.copy()

    @api.model

    def name_search(self, name="", domain=None, operator="ilike", limit=100):

        if name:

            search_domain = [

                "|", "|", "|", "|", "|", "|",

                ("number", operator, name),

                ("name", operator, name),

                ("account_number", operator, name),

                ("partner_phone", operator, name),

                ("phone_number", operator, name),

                ("partner_phone_secondary", operator, name),

                ("customer_name", operator, name),

            ]

            if domain:

                search_domain = Domain.AND([search_domain, domain])

            records = self.search(search_domain, limit=limit)

            return [(r.id, r.display_name) for r in records.sudo()]

        return super().name_search(name=name, domain=domain, operator=operator, limit=limit)

    def _check_mandatory_fields_before_leaving_new(self, target_stage_name="", vals=None):
        """Ensure all mandatory form fields are filled before moving a ticket out of New stage."""
        vals = vals or {}
        mandatory_fields = [
            ("service_id", _("Service")),
            ("category_id", _("Category")),
            ("channel_type", _("Communication Channel")),
            ("partner_phone", _("Phone / Mobile")),
            ("partner_phone_secondary", _("Caller Phone")),
            ("customer_name", _("Customer Name")),
        ]
        for ticket in self:
            missing = []
            for fname, label in mandatory_fields:
                val = vals[fname] if fname in vals else getattr(ticket, fname, False)
                if isinstance(val, str):
                    val = val.strip()
                if not val:
                    missing.append(str(label))
            if missing:
                raise ValidationError(_(
                    "Cannot move ticket '%s' from 'New' to '%s' without filling all mandatory fields: %s."
                ) % (ticket.number or ticket.name, target_stage_name or _("next stage"), ", ".join(missing)))

    @api.model
    def _is_new_stage(self, stage):
        """Return True if stage represents the initial New / unattended stage."""
        if not stage:
            return False
        name = (stage.name or "").strip().lower()
        return bool(stage.unattended or name == "new" or name.startswith("new "))

    @api.model
    def _is_closed_stage(self, stage):
        """Return True if stage represents the Closed stage (excluding Resolved/Done/Cancelled/Rejected)."""
        if not stage:
            return False
        name = (stage.name or "").strip().lower()
        if any(k in name for k in ("resolv", "done", "reject", "cancel")):
            return False
        return bool("close" in name or stage.closed)

    @api.model
    def _is_review_stage(self, stage):
        """Return True if stage represents the Review stage."""
        if not stage:
            return False
        return "review" in (stage.name or "").strip().lower()

    @api.depends_context("uid")
    @api.depends("user_id", "contact_center_agent_id", "create_uid")
    def _compute_can_accept_ticket(self):
        for ticket in self:
            ticket.can_accept_ticket = ticket._user_can_accept_ticket()

    def _user_can_accept_ticket(self, user=None):
        """Return True when user may move this ticket from New to In Progress."""
        user = user or self.env.user
        if not user or user._is_public() or user.share:
            return False
        if self.env.su or user.id == 1:
            return True
        if len(self) > 1:
            return all(rec._user_can_accept_ticket(user=user) for rec in self)
        # Ticket creator cannot move their own ticket from New to In Progress regardless of privilege.
        if self and self.create_uid and self.create_uid.id == user.id:
            return False
        if self and self._is_locked_by_auto_escalation(user):
            return False
        if self._is_true_helpdesk_admin(user):
            return True
        group_xmlids = (
            "bunna_helpdesk.group_helpdesk_manager",
            "bunna_helpdesk.group_helpdesk_ceo",
            "bunna_helpdesk.group_helpdesk_chief",
            "bunna_helpdesk.group_helpdesk_deputy_chief",
            "bunna_helpdesk.group_helpdesk_executive",
            "bunna_helpdesk.group_helpdesk_contact_center_director",
            "bunna_helpdesk.group_helpdesk_director",
            "bunna_helpdesk.group_helpdesk_contact_center_team_leader",
            "bunna_helpdesk.group_helpdesk_team_leader",
            "bunna_helpdesk.group_helpdesk_contact_center_back_line",
            "bunna_helpdesk.group_helpdesk_back_line",
            "bunna_helpdesk.group_helpdesk_front_line",
        )
        # Contact Center Front Line (without a higher role) cannot move tickets from New to In Progress.
        if (
            user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
            or user.has_group("bunna_helpdesk.group_helpdesk_contact_center")
        ) and not any(user.has_group(xid) for xid in group_xmlids):
            return False
        if self and self.user_id and self.user_id.id == user.id:
            return True
        return any(user.has_group(xid) for xid in group_xmlids)

    @api.model
    def _is_in_progress_stage(self, stage):
        """Return True if stage represents the In Progress stage."""
        if not stage:
            return False
        return "in progress" in (stage.name or "").strip().lower()

    def _prepare_ticket_number(self, values):

        seq = self.env["ir.sequence"]

        if values.get("company_id"):

            seq = seq.with_company(values["company_id"])

        return seq.next_by_code("helpdesk.ticket.sequence") or "/"

    def _compute_access_url(self):

        res = super()._compute_access_url()

        for item in self:

            item.access_url = f"/my/ticket/{item.id}"

        return res

    # ── Mail gateway ──────────────────────────────────────────────────────────

    def _track_template(self, tracking):

        res = super()._track_template(tracking)

        ticket = self[0]

        if "stage_id" in tracking and ticket.stage_id.mail_template_id:

            res["stage_id"] = (

                ticket.stage_id.mail_template_id,

                {

                    "composition_mode": "mass_mail",

                    "auto_delete_keep_log": False,

                    "subtype_id": self.env["ir.model.data"]._xmlid_to_res_id(

                        "mail.mt_note"

                    ),

                    "email_layout_xmlid": "mail.mail_notification_light",

                },

            )

        return res

    @api.model

    def message_new(self, msg, custom_values=None):

        """Override message_new from mail gateway so we can set correct







        default values.







        """

        if custom_values is None:

            custom_values = {}

        defaults = {

            "name": msg.get("subject") or self.env._("No Subject"),

            "number": "/",

            "description": msg.get("body"),

            "partner_email": msg.get("from"),

            "partner_id": msg.get("author_id"),

        }

        defaults.update(custom_values)

        ticket = super().message_new(msg, custom_values=defaults)

        email_list = tools.email_split(

            (msg.get("to") or "") + "," + (msg.get("cc") or "")

        )

        partner_ids = [

            p.id

            for p in self.env["mail.thread"]._mail_find_partner_from_emails(

                email_list, records=ticket, force_create=False

            )

            if p

        ]

        ticket.message_subscribe(partner_ids)

        return ticket

    def message_update(self, msg, update_vals=None):

        """Override message_update to subscribe partners"""

        email_list = tools.email_split(

            (msg.get("to") or "") + "," + (msg.get("cc") or "")

        )

        partner_ids = [

            p.id

            for p in self.env["mail.thread"]._mail_find_partner_from_emails(

                email_list, records=self, force_create=False

            )

            if p

        ]

        self.message_subscribe(partner_ids)

        return super().message_update(msg, update_vals=update_vals)

    def _message_get_suggested_recipients(self, **kwargs):

        recipients = super()._message_get_suggested_recipients(**kwargs)

        try:

            for ticket in self:

                if ticket.partner_id:

                    if not any(r.get("partner_id") == ticket.partner_id.id for r in recipients):

                        recipients.append({

                            "name": ticket.partner_id.name,

                            "email": ticket.partner_id.email_normalized or ticket.partner_id.email,

                            "partner_id": ticket.partner_id.id,

                            "reason": self.env._("Customer"),

                            "create_values": {},

                        })

                elif ticket.partner_email:

                    if not any(r.get("email") == ticket.partner_email for r in recipients):

                        recipients.append({

                            "name": ticket.partner_name or ticket.partner_email,

                            "email": ticket.partner_email,

                            "partner_id": False,

                            "reason": self.env._("Customer Email"),

                            "create_values": {},

                        })

        except AccessError:

            return recipients

        return recipients

    def _notify_get_reply_to(self, default=None, author_id=False):

        """Override to set alias of tasks to their team if any."""

        aliases = self.sudo().mapped("team_id")._notify_get_reply_to(default=default, author_id=author_id)

        res = {ticket.id: aliases.get(ticket.team_id.id) for ticket in self}

        leftover = self.filtered(lambda rec: not rec.team_id)

        if leftover:

            res.update(

                super(HelpdeskTicket, leftover)._notify_get_reply_to(default=default, author_id=author_id)

            )

        return res

    # ── Rating mixin override ─────────────────────────────────────────────────

    def _rating_get_parent_field_name(self):
        """Link helpdesk.ticket ratings to the ticket's team or responsible operating unit."""
        if self and self[:1].team_id:
            return "team_id"
        if self and self[:1].operating_unit_id:
            return "operating_unit_id"
        return "team_id"

    def _rating_get_operator(self):
        """Return the agent partner credited for handling the ticket."""
        self.ensure_one()
        if self.user_id and self.user_id.partner_id:
            return self.user_id.partner_id
        if self.resolved_by_id and self.resolved_by_id.partner_id:
            return self.resolved_by_id.partner_id
        cc_emp = self.sudo().contact_center_agent_id
        if cc_emp and cc_emp.user_id and cc_emp.user_id.partner_id:
            return cc_emp.user_id.partner_id
        return super()._rating_get_operator()

    def rating_get_partner_id(self):

        """Return the partner to whom the rating request is sent."""

        return self.partner_id or super().rating_get_partner_id()

    def rating_get_access_url(self, rating=None):
        self.ensure_one()
        return self._get_or_create_rating_survey_url()[1]

    def rating_send_request(self, template=False, lang=False, force_send=True):
        """Allow JSON-2 / API callers to omit template or pass template ID, defaulting to the Bunna rating template."""
        if isinstance(template, int):
            template = self.env["mail.template"].browse(template).exists()
        if not template:
            template = (
                self[:1].team_id.rating_template_id
                if self[:1].team_id and self[:1].team_id.rating_template_id
                else self.env.ref("bunna_helpdesk.helpdesk_rating_request_template", raise_if_not_found=False)
            )
        if not template:
            raise ValidationError(_("Rating email template could not be found."))
        return super().rating_send_request(template, lang=lang, force_send=force_send)

    def rating_apply(self, rate, token=None, rating=None, feedback=None, subtype_xmlid=None, notify_delay_send=False):
        """Allow JSON-2 rating_apply calls with ticket ids (auto-token when token/rating omitted) or token without ids."""
        try:
            rate_val = float(rate)
        except (TypeError, ValueError) as exc:
            raise ValidationError(_("Invalid rating value '%s'. Please provide a number between 1 and 5.") % rate) from exc

        if isinstance(rating, int):
            rating = self.env["rating.rating"].sudo().browse(rating).exists()

        target = self
        if not target and token:
            rating_rec = self.env["rating.rating"].sudo().search(
                [("access_token", "=", str(token).strip()), ("res_model", "=", "helpdesk.ticket")],
                limit=1,
            )
            if rating_rec and rating_rec.res_id:
                target = self.browse(rating_rec.res_id).exists()
                target.check_access("read")
                if not rating:
                    rating = rating_rec

        if target and len(target) == 1 and not token and not rating:
            token = target.sudo()._rating_get_access_token(target.partner_id)

        if target and not target.env.su:
            target.check_access("read")
            applied = super(HelpdeskTicket, target.sudo()).rating_apply(
                rate_val,
                token=token,
                rating=rating,
                feedback=feedback,
                subtype_xmlid=subtype_xmlid,
                notify_delay_send=notify_delay_send,
            )
        else:
            applied = super(HelpdeskTicket, target).rating_apply(
                rate_val,
                token=token,
                rating=rating,
                feedback=feedback,
                subtype_xmlid=subtype_xmlid,
                notify_delay_send=notify_delay_send,
            )

        # Backfill parent holder, rated agent, and ticket customer_rating / customer_feedback fields
        if target and applied:
            t_sudo = target[:1].sudo()
            r_sudo = applied.sudo()
            rating_updates = {}
            if not r_sudo.rated_partner_id:
                op_partner = t_sudo._rating_get_operator()
                if op_partner:
                    rating_updates["rated_partner_id"] = op_partner.id
            if not r_sudo.parent_res_id:
                parent_field = t_sudo._rating_get_parent_field_name()
                parent_rec = getattr(t_sudo, parent_field, False) if parent_field else False
                if parent_rec:
                    rating_updates["parent_res_model_id"] = self.env["ir.model"].sudo()._get_id(parent_rec._name)
                    rating_updates["parent_res_id"] = parent_rec.id
            if not r_sudo.rated_on:
                rating_updates["rated_on"] = fields.Datetime.now()
            if rating_updates:
                r_sudo.write(rating_updates)

            star = max(1, min(5, int(round(rate_val or 5))))
            selection_map = {
                1: "very_dissatisfied",
                2: "dissatisfied",
                3: "neutral",
                4: "satisfied",
                5: "very_satisfied",
            }
            ticket_updates = {"customer_rating": selection_map[star]}
            if feedback is not None and str(feedback).strip():
                ticket_updates["customer_feedback"] = str(feedback).strip()
            t_sudo.with_context(mail_notrack=True, bunna_skip_notifications=True).write(ticket_updates)
        return applied

    # ── External Integration Rating API (Runtime Doc / JSON-2 & REST) ─────────

    def _resolve_api_ticket(self, ticket_ref="", token=""):
        """Resolve a single helpdesk ticket by recordset, access token, numeric ID, or ticket number."""
        ticket = self[:1] if self else self.browse()
        rating_rec = self.env["rating.rating"].sudo().browse()

        clean_token = str(token or "").strip()
        if clean_token:
            rating_rec = self.env["rating.rating"].sudo().search(
                [("access_token", "=", clean_token), ("res_model", "=", "helpdesk.ticket")],
                limit=1,
            )
            if not rating_rec or not rating_rec.res_id:
                raise ValidationError(_("Invalid or unknown rating access token."))
            if not ticket:
                ticket = self.browse(rating_rec.res_id).exists()

        clean_ref = str(ticket_ref or "").strip()
        if not ticket and clean_ref:
            if clean_ref.isdigit():
                ticket = self.browse(int(clean_ref)).exists()
            if not ticket:
                ticket = self.search([("number", "=ilike", clean_ref)], limit=1)

        if not ticket or not ticket.exists():
            raise ValidationError(_("Helpdesk ticket '%s' could not be found.") % (clean_ref or clean_token or ""))
        ticket.check_access("read")
        return ticket, rating_rec

    def _serialize_rating_payload(self, ticket, token=None, extra=None):
        """Build a standardized JSON payload describing a ticket's CSAT rating status and survey URL."""
        rating_obj = self.env["rating.rating"].sudo()
        consumed_ratings = rating_obj.search(
            [
                ("res_model", "=", "helpdesk.ticket"),
                ("res_id", "=", ticket.id),
                ("consumed", "=", True),
            ],
            order="write_date desc, id desc",
        )
        active_token = token or ""
        if not active_token:
            try:
                active_token = ticket._rating_get_access_token(ticket.partner_id)
            except Exception:
                active_token = ""
        base_url = (ticket.get_base_url() or "").rstrip("/")
        survey_url = f"{base_url}/rate/{active_token}/5" if active_token else f"{base_url}/my/ticket/{ticket.id}"

        payload = {
            "status": "success",
            "ticket_id": ticket.id,
            "ticket_number": ticket.number,
            "ticket_subject": ticket.name,
            "stage": ticket.stage_id.name if ticket.stage_id else None,
            "is_closed": bool(ticket.closed),
            "customer_id": ticket.partner_id.id if ticket.partner_id else None,
            "customer_name": ticket.partner_name or (ticket.partner_id.name if ticket.partner_id else None),
            "customer_phone": ticket.partner_phone or None,
            "customer_email": ticket.partner_email or None,
            "assigned_user": ticket.user_id.name if ticket.user_id else None,
            "is_rated": bool(consumed_ratings),
            "rating_count": len(consumed_ratings),
            "rating_avg": round(float(ticket.rating_avg or 0.0), 2),
            "rating_last_value": float(ticket.rating_last_value or 0.0),
            "access_token": active_token or None,
            "survey_url": survey_url,
            "ratings": [
                {
                    "id": r.id,
                    "rate": float(r.rating or 0.0),
                    "rating_text": r.rating_text or None,
                    "feedback": r.feedback or "",
                    "rated_by": r.partner_id.name if r.partner_id else None,
                    "rated_agent": r.rated_partner_id.name if r.rated_partner_id else None,
                    "submitted_at": r.write_date.strftime("%Y-%m-%d %H:%M:%S") if r.write_date else None,
                }
                for r in consumed_ratings
            ],
        }
        if extra:
            payload.update(extra)
        return payload

    @api.model
    @api.readonly
    def api_get_rating(self, ticket_ref: str = "", token: str = "") -> dict:
        """Retrieve CSAT rating status, scores, feedback history, and public survey URL for a ticket.

        :param str ticket_ref: Ticket numeric ID (e.g. ``"267"``) or ticket number (e.g. ``"HT00267"``).
        :param str token: Optional rating access token if ``ticket_ref`` is omitted.
        :returns: Ticket rating summary, submitted feedback list, and public survey URL.
        :rtype: dict
        """
        ticket, rating_rec = self._resolve_api_ticket(ticket_ref=ticket_ref, token=token)
        return self._serialize_rating_payload(
            ticket,
            token=(rating_rec.access_token if rating_rec else None),
        )

    @api.model
    def api_submit_rating(
        self,
        ticket_ref: str = "",
        rate: float = 5.0,
        feedback: str = "",
        token: str = "",
    ) -> dict:
        """Submit a customer satisfaction (CSAT) rating from an external application.

        :param str ticket_ref: Ticket numeric ID (e.g. ``"267"``) or ticket number (e.g. ``"HT00267"``).
        :param float rate: Rating score between ``1`` (Very Poor) and ``5`` (Excellent).
        :param str feedback: Optional customer comment or feedback text.
        :param str token: Optional rating access token (can be supplied instead of ``ticket_ref``).
        :returns: Applied rating record metadata alongside updated ticket rating summary.
        :rtype: dict
        """
        try:
            rate_val = float(rate)
        except (TypeError, ValueError) as exc:
            raise ValidationError(_("Invalid rating value '%s'. Must be a number between 1 and 5.") % rate) from exc

        if rate_val < 1.0 or rate_val > 5.0:
            raise ValidationError(_("Rating value must be between 1 and 5 (received %s).") % rate_val)

        ticket, rating_rec = self._resolve_api_ticket(ticket_ref=ticket_ref, token=token)
        clean_feedback = (feedback or "").strip()

        if rating_rec:
            applied = ticket.sudo().rating_apply(
                rate_val,
                rating=rating_rec,
                feedback=clean_feedback,
                subtype_xmlid=None,
            )
        else:
            active_token = ticket._rating_get_access_token(ticket.partner_id)
            applied = ticket.sudo().rating_apply(
                rate_val,
                token=active_token,
                feedback=clean_feedback,
                subtype_xmlid=None,
            )

        return self._serialize_rating_payload(
            ticket,
            token=applied.access_token,
            extra={
                "message": _("Rating submitted successfully for ticket %s.") % (ticket.number or ticket.id),
                "rating_id": applied.id,
                "applied_rate": float(applied.rating or rate_val),
                "applied_feedback": applied.feedback or "",
            },
        )

    @api.model
    def api_send_rating_survey(self, ticket_ref: str, send_email: bool = True) -> dict:
        """Generate a rating survey link and optionally email the CSAT survey to the customer.

        :param str ticket_ref: Ticket numeric ID (e.g. ``"267"``) or ticket number (e.g. ``"HT00267"``).
        :param bool send_email: Whether to send the email rating template when a customer partner exists.
        :returns: Survey URL, access token, and email dispatch status.
        :rtype: dict
        """
        ticket, _unused_rating = self._resolve_api_ticket(ticket_ref=ticket_ref)
        email_sent = False
        if send_email:
            ticket.action_send_rating()
            email_sent = True

        active_token = ticket.sudo()._rating_get_access_token(ticket.partner_id)
        return self._serialize_rating_payload(
            ticket,
            token=active_token,
            extra={
                "message": _("Rating survey link prepared for ticket %s.") % (ticket.number or ticket.id),
                "email_sent": email_sent,
            },
        )

    # ── Discuss & Chatter Notifications ───────────────────────────────────────

    def _format_ticket_notification_body(

        self,

        recipient_name,

        action_statement,

        items=None,

    ):

        """Format ticket notification cleanly as normal plain text without raw HTML tags."""

        self.ensure_one()

        lines = [

            f"{_('Dear')} {recipient_name},",

            "",

            f"{action_statement}:",

        ]

        if items:

            for label, val in items:

                if not val:

                    continue

                clean_val = (

                    str(val)

                    .replace("&quot;", '"')

                    .replace("&amp;", "&")

                    .replace("&lt;", "<")

                    .replace("&gt;", ">")

                )

                lines.append(f"• {label}: {clean_val}")

        return tools.plaintext2html("\n".join(lines))

    def _notify_ticket_created_team(self, reassigned=False, previous_team=None):

        """Notify team leader and members when a ticket arrives or is assigned to a team."""

        notify_enabled = self.env["ir.config_parameter"].sudo().get_param(

            "bunna_helpdesk.notify_team_members", "True"

        )

        if notify_enabled not in (True, "True", "true", "1", 1):

            return

        for ticket in self:

            team = ticket.team_id

            if not team:

                continue

            recipient_users = self.env["res.users"]

            if team.user_ids:

                recipient_users |= team.user_ids

            if team.user_id:

                recipient_users |= team.user_id

            if not recipient_users:

                continue

            recipient_partners = recipient_users.mapped("partner_id")

            if not recipient_partners:

                continue

            follower_users = self.env["res.users"]
            if team.user_id:
                follower_users |= team.user_id
            if ticket.user_id:
                follower_users |= ticket.user_id
            if not follower_users and team.user_ids:
                follower_users |= team.user_ids[:1]
            follower_partners = follower_users.mapped("partner_id")
            if follower_partners:
                ticket.message_subscribe(partner_ids=follower_partners.ids)

            channel_label = dict(ticket._fields["channel_type"].selection).get(

                ticket.channel_type, ticket.channel_type or "General"

            )

            customer_str = ticket.partner_name or (ticket.partner_id.name if ticket.partner_id else _("Customer"))

            phone_str = ticket.partner_phone or (ticket.partner_id.phone if ticket.partner_id else "")

            account_str = ticket.account_number or ""

            prio_label = dict(ticket._fields["priority"].selection).get(ticket.priority, ticket.priority)

            author_name = self.env.user.name or _("System")

            cust_display = f"{customer_str} ({phone_str})" if phone_str else customer_str

            account_display = f"{account_str}" if account_str else ""

            if ticket.cif_number:

                account_display = f"{account_str} (CIF: {ticket.cif_number})" if account_str else f"CIF: {ticket.cif_number}"

            items = [

                (_("Document"), f'"{ticket.display_name}" ({_("Helpdesk Ticket")})'),

                (_("Team"), team.name),

                (_("Customer"), cust_display),

            ]

            if account_display:

                items.append((_("Account No"), account_display))

            items.append((_("Channel"), channel_label))

            items.append((_("Priority"), prio_label))

            if ticket.stage_id:

                items.append((_("Stage"), ticket.stage_id.name))

            if reassigned:

                subject = _('"%s: Ticket Reassigned" assigned to your team') % ticket.display_name

                action_stmt = _("%s has just reassigned the following ticket to your team") % author_name

            else:

                subject = _('"%s: New Ticket" assigned to your team') % ticket.display_name

                action_stmt = _("%s has just assigned a new ticket to your team") % author_name

            body = ticket._format_ticket_notification_body(

                recipient_name=_("Team Member"),

                action_statement=action_stmt,

                items=items,

            )

            # 2. Send Discuss inbox notification & email

            ticket.with_context(mail_notify_force_send=False).message_notify(
                partner_ids=recipient_partners.ids,
                subject=subject,
                body=body,
                email_layout_xmlid="mail.mail_notification_light",
                force_send=False,
            )

            # 3. Real-time toast alert to active web client sessions

            toast_title = _("New Ticket: %s") % ticket.number

            toast_msg = _("[%s] %s for team %s") % (channel_label, customer_str, team.name)

            bus_items = [

                (partner, "simple_notification", {

                    "type": "info",

                    "title": toast_title,

                    "message": toast_msg,

                    "sticky": False,

                })

                for partner in recipient_partners

            ]

            if bus_items:

                try:

                    self.env["bus.bus"]._sendmany(bus_items)

                except Exception as e:

                    _logger.debug("Bus notification failed: %s", str(e))

            # 4. Schedule Activity for the assigned user, team leader, or first member

            target_user = ticket.user_id or team.user_id or (team.user_ids[:1] if team.user_ids else False)

            if target_user:

                try:

                    ticket.activity_schedule(

                        "mail.mail_activity_data_todo",

                        user_id=target_user.id,

                        summary=_("New Ticket: %s") % ticket.number,

                        note=_("Incoming %s ticket from %s (%s).") % (

                            channel_label, customer_str, phone_str

                        ),

                    )

                except Exception as act_err:

                    _logger.debug("Activity scheduling error: %s", str(act_err))

            # 5. Direct Chat notification to team leader if no specific assignee is set

            if target_user and not ticket.user_id:

                ticket._send_discuss_chat_notification(

                    target_user=target_user,

                    title=subject,

                    items=items,

                    author_user=self.env.user,

                )

    def _send_discuss_chat_notification(self, target_user, title, items, author_user=None, schedule_activity=True):

        """







        Send a direct 1-on-1 Chat message in Discuss to target_user,







        along with real-time web bus toast notification and activity scheduling.







        Appears in Discuss sidebar under Direct messages and the top-right Chat systray.







        """

        self.ensure_one()

        if not target_user or not target_user.partner_id:

            return

        recipient_partner = target_user.partner_id

        author = author_user or self.env.user

        sender_user = author if author != target_user else self.env.ref("base.user_root", raise_if_not_found=False)

        if not sender_user:

            sender_user = self.env.user

        # 1. Format rich HTML message with clickable ticket link

        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "http://localhost:8069")

        ticket_url = f"{base_url}/odoo/action-bunna_helpdesk.action_helpdesk_ticket/{self.id}"

        lines = [title, ""]

        lines.append(f"Ticket: {self.display_name}")

        for k, v in items:

            if not v:

                continue

            clean_v = re.sub(r"<[^>]+>", "", str(v)).strip()

            clean_v = (

                clean_v.replace("&quot;", '"')

                .replace("&amp;", "&")

                .replace("&lt;", "<")

                .replace("&gt;", ">")

                .replace("&nbsp;", " ")

            )

            if str(k).strip() == "Document" and self.display_name in clean_v:

                continue

            lines.append(f"{k}: {clean_v}")

        lines.append("")

        lines.append(f"Open Ticket: {ticket_url}")

        chat_body = tools.plaintext2html("\n".join(lines))

        # 2. Direct Chat (discuss.channel of type 'chat')

        try:

            # Get or create 1-on-1 private chat channel with target user

            chat = self.env["discuss.channel"].with_user(sender_user).sudo()._get_or_create_chat(

                partners_to=[recipient_partner.id]

            )

            if chat:

                chat.with_context(
                    mail_notify_force_send=False,
                    mail_auto_subscribe_no_notify=True,
                    mail_create_nosubscribe=True,
                ).with_user(sender_user).sudo().message_post(

                    body=chat_body,

                    message_type="comment",

                    subtype_xmlid="mail.mt_comment",

                )

        except Exception as e:

            _logger.warning("Failed to post direct chat message for ticket %s: %s", self.number, str(e))

        # 3. Real-time web bus toast alert

        try:

            toast_item = [

                (recipient_partner, "simple_notification", {

                    "type": "info",

                    "title": title,

                    "message": f"[{self.number}] {self.name or ''}",

                    "sticky": False,

                })

            ]

            self.env["bus.bus"].sudo()._sendone(recipient_partner, "simple_notification", toast_item[0][2] if toast_item else {})

        except Exception as e:

            _logger.debug("Bus notification failed: %s", str(e))

        # 4. Schedule Activity for assigned user

        try:

            if not schedule_activity:
                return
            existing = self.env["mail.activity"].sudo().search([

                ("res_model", "=", "helpdesk.ticket"),

                ("res_id", "=", self.id),

                ("user_id", "=", target_user.id),

                ("activity_type_id", "=", self.env.ref("mail.mail_activity_data_todo").id),

            ], limit=1)

            if not existing:

                deadline = fields.Date.today()

                if self.sla_deadline:

                    deadline = fields.Date.to_date(self.sla_deadline)

                self.sudo().activity_schedule(

                    "mail.mail_activity_data_todo",

                    user_id=target_user.id,

                    summary=title,

                    note=f"Assigned Ticket: {self.display_name}. Customer: {self.partner_name or self.partner_id.name or 'N/A'}",

                    date_deadline=deadline,

                )

        except Exception as e:

            _logger.debug("Activity schedule failed: %s", str(e))

    def _notify_ticket_assigned(self, previous_user=None):

        """Send Discuss inbox notification when ticket is assigned to a user."""

        for ticket in self:

            if not ticket.user_id or not ticket.user_id.partner_id:

                continue

            recipient = ticket.user_id.partner_id

            ticket.message_subscribe(partner_ids=[recipient.id])

            author_name = self.env.user.name or _("System")

            subject = _('"%s: Ticket Assignment" assigned to you') % ticket.display_name

            prio_label = dict(ticket._fields["priority"].selection).get(ticket.priority, ticket.priority)

            items = [

                (_("Document"), f'"{ticket.display_name}" ({_("Helpdesk Ticket")})'),

                (_("Team"), ticket.team_id.name if ticket.team_id else _("General")),

            ]

            if ticket.partner_id or ticket.partner_name:

                cust = ticket.partner_name or ticket.partner_id.name

                items.append((_("Customer"), cust))

            if ticket.account_number:

                items.append((_("Account No"), ticket.account_number))

            if ticket.service_id:

                items.append((_("Service"), ticket.service_id.name))

            if ticket.parent_operating_unit_id:

                items.append((_("Operating Unit"), ticket.parent_operating_unit_id.name))

            items.append((_("Priority"), prio_label))

            if ticket.stage_id:

                items.append((_("Stage"), ticket.stage_id.name))

            if ticket.sla_deadline:

                items.append((_("SLA Deadline"), str(ticket.sla_deadline)))

            body = ticket._format_ticket_notification_body(

                recipient_name=ticket.user_id.name,

                action_statement=_("%s has just assigned you the following ticket") % author_name,

                items=items,

            )

            ticket.with_context(mail_notify_force_send=False).message_notify(
                partner_ids=[recipient.id],
                subject=subject,
                body=body,
                email_layout_xmlid="mail.mail_notification_light",
                force_send=False,
            )

            # Direct Chat & Discuss Notification (yellow circled: top Chat systray & Discuss Direct Messages)

            chat_title = _("🎫 New Ticket Assigned to You: %s") % ticket.number

            ticket._send_discuss_chat_notification(

                target_user=ticket.user_id,

                title=chat_title,

                items=items,

                author_user=self.env.user,

            )

            if previous_user and previous_user != ticket.user_id and previous_user.partner_id:

                prev_partner = previous_user.partner_id

                prev_subject = _('"%s" reassigned') % ticket.display_name

                prev_items = [

                    (_("Document"), f'"{ticket.display_name}" ({_("Helpdesk Ticket")})'),

                    (_("Reassigned To"), ticket.user_id.name),

                    (_("Team"), ticket.team_id.name if ticket.team_id else _("General")),

                ]

                prev_body = ticket._format_ticket_notification_body(

                    recipient_name=previous_user.name,

                    action_statement=_("%s has reassigned the following ticket to %s") % (author_name, ticket.user_id.name),

                    items=prev_items,

                )

                ticket.message_notify(

                    partner_ids=[prev_partner.id],

                    subject=prev_subject,

                    body=prev_body,

                    email_layout_xmlid="mail.mail_notification_light",

                )

                ticket._send_discuss_chat_notification(

                    target_user=previous_user,

                    title=_("ℹ️ Ticket Reassigned: %s") % ticket.number,

                    items=prev_items,

                    author_user=self.env.user,

                )

    def _notify_ticket_resolved(self, stage):

        """Send Discuss notification when ticket issue is resolved/closed."""

        for ticket in self:

            # Internal users only: the customer already receives the dedicated

            # completion SMS/email (see helpdesk_ticket_notification.py).

            partners = set()

            if ticket.create_uid and ticket.create_uid.partner_id:

                partners.add(ticket.create_uid.partner_id)

            if ticket.user_id and ticket.user_id.partner_id:

                partners.add(ticket.user_id.partner_id)

            partners -= {ticket.partner_id}

            author_name = self.env.user.name or _("System")

            subject = _('"%s: Resolved"') % ticket.display_name

            items = [

                (_("Document"), f'"{ticket.display_name}" ({_("Helpdesk Ticket")})'),

                (_("Resolution Stage"), stage.name),

                (_("Resolved By"), ticket.user_id.name if ticket.user_id else _("Support Team")),

                (_("Team"), ticket.team_id.name if ticket.team_id else ""),

            ]

            for partner in partners:

                body = ticket._format_ticket_notification_body(

                    recipient_name=partner.name,

                    action_statement=_("%s has marked the following ticket as resolved") % author_name,

                    items=items,

                )

                ticket.with_context(mail_notify_force_send=False).message_notify(
                    partner_ids=[partner.id],
                    subject=subject,
                    body=body,
                    email_layout_xmlid="mail.mail_notification_light",
                    force_send=False,
                )

    def _notify_ticket_reopened(self, stage):

        """Send Discuss notification when a resolved ticket is reopened."""

        for ticket in self:

            partners = set()

            if ticket.user_id and ticket.user_id.partner_id:

                partners.add(ticket.user_id.partner_id)

            if ticket.create_uid and ticket.create_uid.partner_id:

                partners.add(ticket.create_uid.partner_id)

            author_name = self.env.user.name or _("System")

            subject = _('"%s: Reopened"') % ticket.display_name

            items = [

                (_("Document"), f'"{ticket.display_name}" ({_("Helpdesk Ticket")})'),

                (_("Stage"), stage.name),

                (_("Responsible Agent"), ticket.user_id.name if ticket.user_id else _("Unassigned")),

                (_("Team"), ticket.team_id.name if ticket.team_id else ""),

            ]

            for partner in partners:

                body = ticket._format_ticket_notification_body(

                    recipient_name=partner.name,

                    action_statement=_("%s has reopened the following ticket") % author_name,

                    items=items,

                )

                ticket.with_context(mail_notify_force_send=False).message_notify(
                    partner_ids=[partner.id],
                    subject=subject,
                    body=body,
                    email_layout_xmlid="mail.mail_notification_light",
                    force_send=False,
                )

    def _notify_ticket_urgent(self):

        """Send Discuss notification when ticket is escalated to High or Very High priority."""

        for ticket in self:

            partners = set()

            if ticket.user_id and ticket.user_id.partner_id:

                partners.add(ticket.user_id.partner_id)

            elif ticket.team_id and ticket.team_id.user_id and ticket.team_id.user_id.partner_id:

                partners.add(ticket.team_id.user_id.partner_id)

            elif ticket.team_id:

                for u in ticket.team_id.user_ids[:3]:

                    if u.partner_id:

                        partners.add(u.partner_id)

            prio_label = dict(ticket._fields["priority"].selection).get(ticket.priority, ticket.priority)

            subject = _('"%s: Urgent Priority Alert"') % ticket.display_name

            items = [

                (_("Document"), f'"{ticket.display_name}" ({_("Helpdesk Ticket")})'),

                (_("Priority"), prio_label),

                (_("Team"), ticket.team_id.name if ticket.team_id else ""),

                (_("Customer"), ticket.partner_name or (ticket.partner_id.name if ticket.partner_id else "")),

            ]

            for partner in partners:

                body = ticket._format_ticket_notification_body(

                    recipient_name=partner.name,

                    action_statement=_("Urgent Priority Alert: The following ticket requires immediate attention"),

                    items=items,

                )

                ticket.with_context(mail_notify_force_send=False).message_notify(
                    partner_ids=[partner.id],
                    subject=subject,
                    body=body,
                    email_layout_xmlid="mail.mail_notification_light",
                    force_send=False,
                )

    def _notify_sla_failed(self, sla_name=None):

        """Send Discuss notification when ticket has breached its SLA policy."""

        for ticket in self:

            partners = set()

            if ticket.user_id and ticket.user_id.partner_id:

                partners.add(ticket.user_id.partner_id)

            if ticket.team_id and ticket.team_id.user_id and ticket.team_id.user_id.partner_id:

                partners.add(ticket.team_id.user_id.partner_id)

            subject = _('"%s: SLA Target Exceeded"') % ticket.display_name

            items = [

                (_("Document"), f'"{ticket.display_name}" ({_("Helpdesk Ticket")})'),

                (_("Breached Policy"), sla_name or _("Service Level Agreement")),

                (_("Stage"), ticket.stage_id.name if ticket.stage_id else ""),

                (_("Responsible Agent"), ticket.user_id.name if ticket.user_id else _("Unassigned")),

            ]

            for partner in partners:

                body = ticket._format_ticket_notification_body(

                    recipient_name=partner.name,

                    action_statement=_("SLA Target Exceeded: The following ticket has breached its resolution deadline"),

                    items=items,

                )

                ticket.with_context(mail_notify_force_send=False).message_notify(
                    partner_ids=[partner.id],
                    subject=subject,
                    body=body,
                    email_layout_xmlid="mail.mail_notification_light",
                    force_send=False,
                )

    # ── Cron actions ──────────────────────────────────────────────────────────

    @api.model

    def _cron_auto_close_tickets(self):

        """Automatically close Resolved/Done tickets after grace period, and close stale inactive tickets if enabled."""

        icp = self.env["ir.config_parameter"].sudo()

        now = fields.Datetime.now()

        # 1. Resolve fallback Closed stage

        closed_stage_id = icp.get_param("bunna_helpdesk.closed_stage_id")

        closed_stage = False

        if closed_stage_id and str(closed_stage_id).isdigit():

            closed_stage = self.env["helpdesk.ticket.stage"].browse(int(closed_stage_id)).exists()

        if not closed_stage:

            closed_stage = self.env.ref("bunna_helpdesk.helpdesk_ticket_stage_closed", raise_if_not_found=False)

        if not closed_stage:

            closed_stage = self.env["helpdesk.ticket.stage"].search([

                ("name", "ilike", "Closed"),

                ("closed", "=", True),

            ], limit=1)

        # ── Part A: Auto-Close Resolved/Done Tickets after Notification Grace Period ──

        enabled = str(icp.get_param("bunna_helpdesk.auto_close_tickets", "True")).strip().lower() in ("true", "1")

        if enabled and closed_stage:

            try:

                delay = max(int(icp.get_param("bunna_helpdesk.auto_close_delay", "3")), 0)

            except (ValueError, TypeError):

                delay = 3

            unit = icp.get_param("bunna_helpdesk.auto_close_unit", "days")

            cutoff = now - timedelta(hours=delay) if unit == "hours" else now - timedelta(days=delay)

            done_stages = self.env["helpdesk.ticket.stage"].search([

                "|", "|", "|",

                ("name", "=ilike", "Done"),

                ("name", "=ilike", "Resolved"),

                ("name", "=ilike", "Resolve"),

                ("name", "=ilike", "Solved"),

                ("id", "!=", closed_stage.id),

            ])

            if done_stages:

                domain = [

                    ("stage_id", "in", done_stages.ids),

                    "|",

                    ("done_notification_date", "<=", cutoff),

                    "&",

                    ("done_notification_date", "=", False),

                    ("last_stage_update", "<=", cutoff),

                ]

                tickets_to_close = self.search(domain)

                _logger.info("Auto-close cron: Found %s resolved tickets to auto-close.", len(tickets_to_close))

                for ticket in tickets_to_close:

                    try:
                        with self.env.cr.savepoint():
                            ticket.with_context(bypass_stage_guard=True).write({"stage_id": closed_stage.id})

                            ticket.message_post(

                                body=_(

                                    "<strong>Ticket Auto-Closed:</strong> Automatically moved from Resolved to Closed stage "

                                    "after %s %s following resolution and notification."

                                ) % (delay, unit),

                                subtype_xmlid="mail.mt_note",

                            )
                    except Exception as err:
                        _logger.error("Auto-close failed for resolved ticket %s (id %s): %s", ticket.number, ticket.id, err)

        elif enabled and not closed_stage:

            _logger.warning("Auto-close cron: No Closed stage found in database.")

        # ── Part B: Auto-Close Inactive Open Tickets (Company Setting / Auto-Close Policy) ──

        inactive_companies = self.env["res.company"].sudo().search([
            ("helpdesk_mgmt_auto_close_active", "=", True),
        ])

        terminal_stages = self.env["helpdesk.ticket.stage"].search([
            "|", "|", "|", "|", "|", "|", "|", "|", "|", "|",
            ("closed", "=", True),
            ("name", "=ilike", "Done"),
            ("name", "=ilike", "Resolved"),
            ("name", "=ilike", "Resolve"),
            ("name", "=ilike", "Solved"),
            ("name", "=ilike", "Closed"),
            ("name", "=ilike", "Close"),
            ("name", "=ilike", "Rejected"),
            ("name", "=ilike", "Reject"),
            ("name", "=ilike", "Cancelled"),
            ("name", "=ilike", "Cancel"),
        ])

        for comp in inactive_companies:

            days = max(int(comp.helpdesk_mgmt_auto_close_days or 0), 1)

            target_stage = comp.helpdesk_mgmt_auto_close_stage_id or closed_stage

            if not target_stage or not target_stage.exists():

                continue

            inactivity_cutoff = now - timedelta(days=days)

            stale_tickets = self.search([

                ("company_id", "=", comp.id),

                ("closed", "=", False),

                ("is_rejected", "=", False),

                ("stage_id", "!=", target_stage.id),

                ("stage_id", "not in", terminal_stages.ids),

                ("stage_id.closed", "=", False),

                "|",

                ("last_stage_update", "<=", inactivity_cutoff),

                "&",

                ("last_stage_update", "=", False),

                ("write_date", "<=", inactivity_cutoff),

            ])

            _logger.info(
                "Auto-close inactive cron (%s): Found %s inactive tickets after %s days.",
                comp.name, len(stale_tickets), days,
            )

            for ticket in stale_tickets:

                try:
                    with self.env.cr.savepoint():
                        ticket.with_context(bypass_stage_guard=True).write({"stage_id": target_stage.id})

                        ticket.message_post(

                            body=_(

                                "<strong>Ticket Auto-Closed (Inactivity Policy):</strong> Automatically moved to '%s' "

                                "after %s days with no stage update."

                            ) % (target_stage.name, days),

                            subtype_xmlid="mail.mt_note",

                        )
                except Exception as err:
                    _logger.error("Auto-close inactive failed for ticket %s (id %s): %s", ticket.number, ticket.id, err)

    def _get_batch_close_stage(self):

        """Return the stage that the batch close action uses."""

        icp = self.env["ir.config_parameter"].sudo()

        closed_stage = False

        closed_stage_id = icp.get_param("bunna_helpdesk.closed_stage_id")

        if closed_stage_id and str(closed_stage_id).isdigit():

            closed_stage = self.env["helpdesk.ticket.stage"].browse(int(closed_stage_id)).exists()

        if not closed_stage:

            closed_stage = self.env.ref("bunna_helpdesk.helpdesk_ticket_stage_closed", raise_if_not_found=False)

        if not closed_stage:

            closed_stage = self.env["helpdesk.ticket.stage"].search(

                [("name", "ilike", "Closed"), ("closed", "=", True)], limit=1

            )

        return closed_stage

    def action_close_tickets(self):

        """Close several selected tickets in one step.

        Tickets in New, Closed, Cancelled or Rejected stages are skipped.
        """

        tickets = self.browse(self.env.context.get("active_ids") or self.ids)

        closed_stage = self._get_batch_close_stage()

        if not closed_stage:

            raise UserError(_("No Closed stage found. Set the target closed stage in Helpdesk settings."))

        def _is_closable(ticket):

            if self._is_new_stage(ticket.stage_id):

                return False

            stage_name = (ticket.stage_id.name or "").strip().lower()

            if "reject" in stage_name or "cancel" in stage_name:

                return False

            if ticket.stage_id.closed and not ticket.is_resolved:

                return False

            return True

        closable = tickets.filtered(
            lambda t: t.stage_id.id != closed_stage.id
            and _is_closable(t)
            and not t._is_locked_by_auto_escalation()
        )

        skipped = tickets - closable

        for ticket in closable:

            ticket.with_context(bypass_stage_guard=True).write({

                "stage_id": closed_stage.id,

                "closed_date": fields.Datetime.now(),

            })

            ticket.message_post(

                body=_(

                    "<strong>Ticket Closed:</strong> Closed in batch by %s."

                ) % (self.env.user.name or ""),

                subtype_xmlid="mail.mt_note",

                body_is_html=True,

            )

        message = _("%s ticket(s) closed.") % len(closable)

        if skipped:

            message += " " + _(
                "%s ticket(s) skipped because they are already Closed, Cancelled or Rejected."
            ) % len(skipped)

        return {

            "type": "ir.actions.client",

            "tag": "display_notification",

            "params": {

                "title": _("Close Tickets"),

                "message": message,

                "type": "success" if closable else "warning",

                "sticky": False,

                "next": {"type": "ir.actions.client", "tag": "soft_reload"},

            },

        }

    # ── Bunna customer notifications: see helpdesk_ticket_notification.py ─────

    def _get_customer_sms_phone(self):

        """Extract recipient phone number from ticket or partner profile."""

        self.ensure_one()

        phone = (

            self.partner_phone

            or (self.partner_id and getattr(self.partner_id, "phone", False))

            or (self.partner_id and getattr(self.partner_id, "mobile", False))

        )

        if phone:

            phone_str = str(phone).strip()

            if "/" in phone_str:

                phone_str = phone_str.split("/")[0].strip()

            if "," in phone_str:

                phone_str = phone_str.split(",")[0].strip()

            return phone_str

        return False

    def action_export_bunna_excel(self):

        """Export selected or active tickets to a high-definition Excel (.xlsx) file with official Bunna Bank branding."""

        import base64

        import io

        try:

            import xlsxwriter

        except ImportError:

            raise UserError(_("The 'xlsxwriter' Python library is required. Please install it on the server."))

        tickets = self

        if not tickets:

            active_ids = self.env.context.get("active_ids")

            if active_ids:

                tickets = self.browse(active_ids)

            else:

                active_id = self.env.context.get("active_id")

                if active_id:

                    tickets = self.browse([active_id])

                else:

                    tickets = self.search([], order="id desc", limit=1000)

        if not tickets:

            raise UserError(_("No helpdesk tickets selected for export."))

        output = io.BytesIO()

        wb = xlsxwriter.Workbook(output, {"in_memory": True})

        ws = wb.add_worksheet("Tickets Register")

        ws.set_tab_color("#541718")

        # Bunna Bank official branding styles (#541718 maroon, #c17540 gold)

        fmt_bank_title = wb.add_format({

            "bold": True, "font_size": 15, "font_color": "#FFFFFF", "bg_color": "#541718",

            "font_name": "Segoe UI", "align": "center", "valign": "vcenter"

        })

        fmt_hub_title = wb.add_format({

            "bold": True, "font_size": 11, "font_color": "#f3d7c5", "bg_color": "#3a0d0e",

            "font_name": "Segoe UI", "align": "center", "valign": "vcenter"

        })

        fmt_doc_title = wb.add_format({

            "bold": True, "font_size": 10, "font_color": "#FFFFFF", "bg_color": "#c17540",

            "font_name": "Segoe UI", "align": "center", "valign": "vcenter"

        })

        fmt_meta = wb.add_format({

            "font_size": 9, "font_name": "Segoe UI", "font_color": "#55626a",

            "valign": "vcenter", "italic": True

        })

        fmt_th = wb.add_format({

            "bold": True, "bg_color": "#541718", "font_color": "#FFFFFF",

            "font_size": 10, "font_name": "Segoe UI", "align": "center", "valign": "vcenter",

            "text_wrap": True, "border": 1, "border_color": "#3D1011"

        })

        fmt_cell = wb.add_format({

            "font_size": 9, "font_name": "Segoe UI", "valign": "vcenter",

            "border": 1, "border_color": "#E2E8F0"

        })

        fmt_cell_center = wb.add_format({

            "font_size": 9, "font_name": "Segoe UI", "valign": "vcenter", "align": "center",

            "border": 1, "border_color": "#E2E8F0"

        })

        fmt_cell_bold = wb.add_format({

            "bold": True, "font_size": 9, "font_name": "Segoe UI", "valign": "vcenter",

            "font_color": "#541718", "border": 1, "border_color": "#E2E8F0"

        })

        fmt_tot = wb.add_format({

            "bold": True, "bg_color": "#541718", "font_color": "#FFFFFF",

            "font_size": 10, "font_name": "Segoe UI", "align": "left", "valign": "vcenter",

            "border": 1, "border_color": "#3D1011"

        })

        # Corporate Header Banner (Merged 16 columns)

        last_col = 14

        ws.set_row(0, 30)

        ws.set_row(1, 20)

        ws.set_row(2, 20)

        ws.set_row(4, 24)

        ws.merge_range(0, 0, 0, last_col, "BUNNA BANK S.C.", fmt_bank_title)

        ws.merge_range(1, 0, 1, last_col, "Customer Care & Contact Center Service Hub", fmt_hub_title)

        ws.merge_range(2, 0, 2, last_col, "Helpdesk Tickets Performance & Register Export", fmt_doc_title)

        now_str = fields.Datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        user_name = self.env.user.name or "Administrator"

        ws.write(3, 0, f"Generated: {now_str}  |  Exported By: {user_name}  |  Total Tickets: {len(tickets)}", fmt_meta)

        headers = [

            "Ticket #", "Subject", "Customer / Branch", "Customer Type",

            "Account / CIF", "Case Type", "Service", "Sub Service", "Assigned Team",

            "Assigned Agent", "Priority", "Channel", "Stage", "SLA Status", "Created Date"

        ]

        for ci, h in enumerate(headers):

            ws.write(4, ci, h, fmt_th)

        prio_map = {"0": "Low", "1": "Medium", "2": "High", "3": "Urgent"}

        row_idx = 5

        for t in tickets:

            prio_label = prio_map.get(t.priority, t.priority or "")

            cif_acc = t.account_number or t.cif_number or ""

            sla_map = {"failed": "Breached", "reached": "Met / On-time", "in_progress": "Ongoing"}

            sla_text = sla_map.get(t.sla_status, "Ongoing")

            if t.sla_deadline and t.sla_deadline < fields.Datetime.now() and not t.closed:

                sla_text = "Breached"

            ws.write(row_idx, 0, t.number or "", fmt_cell_bold)

            ws.write(row_idx, 1, t.name or "", fmt_cell)

            ws.write(row_idx, 2, t.partner_id.name or "", fmt_cell)

            ws.write(row_idx, 3, t.customer_type_id.name or "", fmt_cell_center)

            ws.write(row_idx, 4, cif_acc, fmt_cell_center)

            ws.write(row_idx, 5, t.case_type_id.name or "", fmt_cell)

            ws.write(row_idx, 6, t.service_family_id.name or t.category_id.name or "", fmt_cell)

            ws.write(row_idx, 7, t.service_id.name or "", fmt_cell)

            ws.write(row_idx, 8, t.team_id.name or "", fmt_cell)

            ws.write(row_idx, 9, t.user_id.name or "Unassigned", fmt_cell)

            ws.write(row_idx, 10, prio_label, fmt_cell_center)

            ws.write(row_idx, 11, t.channel_id.name or "", fmt_cell_center)

            ws.write(row_idx, 12, t.stage_id.name or "", fmt_cell_center)

            ws.write(row_idx, 13, sla_text, fmt_cell_center)

            ws.write(row_idx, 14, str(t.create_date or "")[:19], fmt_cell_center)

            row_idx += 1

        # Summary total row

        ws.set_row(row_idx, 22)

        ws.merge_range(row_idx, 0, row_idx, 2, f"Total Tickets Exported: {len(tickets)}", fmt_tot)

        for ci in range(3, last_col + 1):

            ws.write(row_idx, ci, "", fmt_tot)

        # Set clean column widths

        col_widths = [14, 32, 24, 18, 18, 18, 20, 20, 22, 18, 12, 16, 16, 16, 20]

        for ci, w in enumerate(col_widths):

            ws.set_column(ci, ci, w)

            ws.set_column(ci, ci, w)

        ws.freeze_panes(5, 3)

        wb.close()

        output.seek(0)

        file_data = output.getvalue()

        file_name = f"Bunna_Bank_Helpdesk_Tickets_{fields.Date.today()}.xlsx"

        attachment = self.env["ir.attachment"].create({

            "name": file_name,

            "type": "binary",

            "datas": base64.b64encode(file_data),

            "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",

        })

        return {

            "type": "ir.actions.act_url",

            "url": f"/web/content/{attachment.id}?download=true",

            "target": "self",

        }

    def action_reopen_ticket(self, reason=None):

        """Allow Frontline, Backline, and Managers to reopen a Resolved, Rejected, Cancelled, or Closed ticket with a reason."""
        for ticket in self:
            ticket._check_escalation_action_allowed(_("reopen"))
            if not ticket._is_reopenable_ticket():
                raise UserError(_(
                    "Ticket '%s' is in stage '%s'. Only Resolved, Rejected, Cancelled, or Closed tickets can be reopened."
                ) % (ticket.number or ticket.name, ticket.stage_id.name or _("No Stage")))

        reopen_stage = self.env["helpdesk.ticket.stage"].search(

            [("name", "ilike", "reopen")], limit=1

        )

        if not reopen_stage:

            reopen_stage = self.env["helpdesk.ticket.stage"].search(

                [("closed", "=", False), ("name", "ilike", "progress")], limit=1

            )

        if not reopen_stage:

            reopen_stage = self.env["helpdesk.ticket.stage"].search(

                [("closed", "=", False)], limit=1

            )

        for ticket in self:

            vals = {

                "is_reopened": True,

                "is_rejected": False,

                "is_escalated": False,

                "is_resolved": False,

                "is_audit_approved": False,

                "is_under_review": False,

                "ola_status": "none",

                "ola_deadline": False,

                "escalation_level": 0,

                "user_id": False,  # Clear assignee so creator can pick a new one

                "escalated_agent_response": False,

            }

            if reason:

                vals["reopen_reason"] = str(reason).strip()

            if reopen_stage:

                vals["stage_id"] = reopen_stage.id

            ticket.with_context(bypass_stage_guard=True).write(vals)

            reason_msg = f"<br/>• <strong>Reason:</strong> {reason.strip()}" if reason else ""

            ticket.message_post(

                body=f"<div><strong>🔄 Ticket Reopened</strong><br/>"

                     f"• <strong>Reopened By:</strong> {self.env.user.name}"

                     f"{reason_msg}</div>",

                subtype_xmlid="mail.mt_note",

                body_is_html=True,

            )

        return True

    def action_open_reject_wizard(self):

        """Open wizard to enter rejection reason."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("reject"))

        if self.env.user.id != 1 and self._is_new_stage(self.stage_id):

            self._check_mandatory_fields_before_leaving_new(_("Rejected"))

        stage_name = (self.stage_id.name or "").lower() if self.stage_id else ""

        if self.closed or (self.stage_id and self.stage_id.closed) or any(term in stage_name for term in ("resolve", "resolved", "done", "close", "reject")):

            raise UserError(_("Ticket '%s' is %s. A resolved, closed, or rejected ticket cannot be rejected. You must first Reopen the ticket.") % (self.number or self.name, self.stage_id.name or "terminal"))

        user = self.env.user

        is_authorized = (

            user._is_admin()

            or user.has_group("bunna_helpdesk.group_helpdesk_back_line")

            or user.has_group("bunna_helpdesk.group_helpdesk_team_leader")

            or user.has_group("bunna_helpdesk.group_helpdesk_director")

            or user.has_group("bunna_helpdesk.group_helpdesk_manager")

            or user.has_group("bunna_helpdesk.group_helpdesk_front_line")

        )

        if not is_authorized:

            raise UserError(_("You are not authorized to reject this ticket."))

        return {

            "name": _("Reject Ticket"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.reject.wizard",

            "view_mode": "form",

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

            },

        }

    def action_reject_ticket(self, reason=None):

        """Allow Back Office, Front Office, and Managers to reject a ticket with a required reason."""

        for ticket in self:

            ticket._check_escalation_action_allowed(_("reject"))

            stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""

            if ticket.closed or (ticket.stage_id and ticket.stage_id.closed) or any(term in stage_name for term in ("resolve", "resolved", "done", "close", "reject")):

                raise ValidationError(_("Ticket '%s' is %s. A resolved, closed, or rejected ticket cannot be rejected. You must first Reopen the ticket.") % (ticket.number or ticket.name, ticket.stage_id.name or "terminal"))

            if not reason or not str(reason).strip():

                raise ValidationError(_("A Rejection Reason is required to reject a ticket."))

            reject_stage = self.env["helpdesk.ticket.stage"].search(

                [("name", "ilike", "reject")], limit=1

            )

            if not reject_stage:

                reject_stage = self.env["helpdesk.ticket.stage"].search(

                    [("name", "ilike", "cancel")], limit=1

                )

            vals = {

                "is_rejected": True,

                "is_audit_approved": False,

                "is_under_review": False,

                "rejection_reason": reason.strip(),

                "user_id": ticket.create_uid.id if ticket.create_uid else False,  # Return ticket back to frontline creator

                "is_escalated": False,

                "escalation_level": 0,

            }

            if reject_stage:

                vals["stage_id"] = reject_stage.id

            ticket.with_context(skip_ou_user_constraint=True).write(vals)

            ticket.message_post(

                body=f"<div><strong>❌ Ticket Rejected</strong><br/>"

                     f"• <strong>Rejected By:</strong> {self.env.user.name}<br/>"

                     f"• <strong>Rejection Reason:</strong> {reason.strip()}</div>",

                subtype_xmlid="mail.mt_note",

                body_is_html=True,

            )

            ticket._notify_ticket_rejected(reason.strip())

        return True

    def _notify_ticket_rejected(self, rejection_reason):

        """Notify both Front Office and Back Office parties when a ticket is rejected."""

        for ticket in self:

            recipients = ticket.env["res.partner"]

            # Front Office: ticket creator, contact center agent, assigned user

            if ticket.create_uid and ticket.create_uid.partner_id:

                recipients |= ticket.create_uid.partner_id

            cc_agent = ticket.sudo().contact_center_agent_id

            if cc_agent and cc_agent.user_id and cc_agent.user_id.partner_id:

                recipients |= cc_agent.user_id.partner_id

            if ticket.user_id and ticket.user_id.partner_id:

                recipients |= ticket.user_id.partner_id

            # Back Office: rejecting user and team leader

            if ticket.env.user.partner_id:

                recipients |= ticket.env.user.partner_id

            if ticket.team_id and ticket.team_id.user_id and ticket.team_id.user_id.partner_id:

                recipients |= ticket.team_id.user_id.partner_id

            author_name = ticket.env.user.name or _("System")

            for p in recipients:

                subject = _("❌ Ticket %s Rejected") % ticket.display_name

                items = [

                    (_("Document"), f'"{ticket.display_name}" ({_("Helpdesk Ticket")})'),

                    (_("Status"), _("Rejected")),

                    (_("Rejected By"), author_name),

                    (_("Rejection Reason"), rejection_reason or _("No reason provided")),

                    (_("Service"), ticket.service_id.name if ticket.service_id else _("General")),

                    (_("Operating Unit"), ticket.operating_unit_id.name if ticket.operating_unit_id else _("N/A")),

                ]

                body = ticket._format_ticket_notification_body(

                    recipient_name=p.name,

                    action_statement=_("Ticket %s has been rejected by %s") % (ticket.display_name, author_name),

                    items=items,

                )

                ticket.with_context(mail_notify_force_send=False).message_notify(
                    partner_ids=[p.id],
                    subject=subject,
                    body=body,
                    email_layout_xmlid="mail.mail_notification_light",
                    force_send=False,
                )

    def _find_target_backline_user(self):
        """
        Find and return the appropriate Contact Center Backline user for audit review.
        Picks the least-loaded active Backline agent from the Contact Center operating unit.
        """
        self.ensure_one()
        User = self.env["res.users"].sudo()
        ou_obj = self.env["operating.unit"].sudo()
        cc_ou = ou_obj.search([("name", "ilike", "Contact Center")], limit=1)

        bl_users = User.search([
            ("active", "=", True),
            ("share", "=", False),
            ("id", "not in", (1, 2)),
        ]).filtered(
            lambda u: getattr(u, "helpdesk_role", "") in ("contact_center_back_line", "back_line")
            or u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
        )

        if cc_ou:
            cc_bl_users = bl_users.filtered(
                lambda u: u.default_operating_unit_id == cc_ou
                or cc_ou in u.operating_unit_ids
                or (hasattr(cc_ou, "user_ids") and u in cc_ou.user_ids)
            )
            if cc_bl_users:
                bl_users = cc_bl_users

        curr_uid = self.env.uid
        candidate_pool = bl_users.filtered(lambda u: u.id != curr_uid) or bl_users
        if not candidate_pool and cc_ou and hasattr(cc_ou, "user_ids"):
            candidate_pool = cc_ou.user_ids.filtered(lambda u: not u.share and u.active and u.id not in (1, 2) and u.id != curr_uid)

        if candidate_pool:
            counts = {
                u.id: self.env["helpdesk.ticket"].sudo().search_count([
                    ("user_id", "=", u.id),
                    ("stage_id.closed", "=", False),
                ]) for u in candidate_pool
            }
            return min(candidate_pool, key=lambda u: counts.get(u.id, 0))

        return False

    def action_open_review_wizard(self):

        """Open Back-Line Review Wizard for tickets in Review stage."""

        self.ensure_one()

        self._check_escalation_action_allowed(_("review or audit"))

        return {

            "name": _("Back-Line Audit & Review"),

            "type": "ir.actions.act_window",

            "res_model": "helpdesk.ticket.review.wizard",

            "view_mode": "form",

            "target": "new",

            "context": {

                "default_ticket_id": self.id,

            },

        }

    def action_approve_review(self):

        """Action for Back-line Team to audit and review a ticket resolved by Front-line."""

        self.ensure_one()
        return self.action_open_review_wizard()

    def _auto_acknowledge_pending_popups(self):
        """Acknowledge pending escalation popups for the active user only if cached pending."""
        if not (self.env.uid and len(self) == 1 and self.ids):
            return
        try:
            Popup = self.env["helpdesk.ticket.escalation.popup"].sudo()
            if self.id not in Popup._get_pending_ticket_ids_for_user(self.env.uid):
                return
            popups = Popup.search([
                ("ticket_id", "=", self.id),
                ("user_id", "=", self.env.uid),
                ("is_acknowledged", "=", False),
            ])
            if popups:
                popups.action_acknowledge()
        except Exception as exc:
            _logger.debug("Skipped popup auto-acknowledge for ticket %s: %s", self.id, exc)

    def web_read(self, specification: dict[str, dict]) -> list[dict]:
        """Automatically acknowledge pending escalation notifications when a single ticket is opened/viewed."""
        res = super().web_read(specification)
        self._auto_acknowledge_pending_popups()
        return res

    def read(self, fields=None, load='_classic_read'):
        """Automatically acknowledge pending escalation notification when ticket is viewed."""
        res = super().read(fields=fields, load=load)
        self._auto_acknowledge_pending_popups()
        return res


