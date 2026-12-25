import logging
import random
import threading
from functools import cache
import time as _time
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.tools.safe_eval import safe_eval


DASHBOARD_CACHE_TTL = 30  # seconds
_DASHBOARD_CACHE = {}
from .query_trace import trace_queries

_DASHBOARD_CACHE_LOCK = threading.Lock()

_logger = logging.getLogger(__name__)


class HelpdeskTeam(models.Model):

    _name = "helpdesk.ticket.team"

    _description = "Helpdesk Ticket Team"

    _inherit = ["mail.thread", "mail.alias.mixin"]

    _order = "sequence, id"

    _parent_name = "parent_id"

    _parent_store = True

    _parent_order = "name"

    _rec_name = "complete_name"

    sequence = fields.Integer(default=10)

    name = fields.Char(required=True, translate=True)

    operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Operating Unit / Directorate / Branch",

        help="The Bank work unit, branch, district, or HO directorate associated with this team.",

    )

    parent_operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Parent Operating Unit",

        related="operating_unit_id.parent_unit",

        store=True,

        readonly=True,

        help="Parent Operating Unit derived from employee organizational hierarchy.",

    )

    user_ids = fields.Many2many(

        comodel_name="res.users",

        string="Members",

        relation="helpdesk_ticket_team_res_users_rel",

        column1="helpdesk_ticket_team_id",

        column2="res_users_id",

        compute="_compute_user_ids",

        store=True,

        readonly=False,

        help="Team members automatically populated from employees in the assigned Operating Unit.",

    )

    active = fields.Boolean(default=True)

    category_ids = fields.Many2many(

        comodel_name="helpdesk.ticket.category", string="Category"

    )

    company_id = fields.Many2one(

        comodel_name="res.company",

        string="Company",

        default=lambda self: self.env.company,

    )

    user_id = fields.Many2one(

        comodel_name="res.users",

        string="Team Leader",

        check_company=True,

    )

    team_tier = fields.Selection(

        selection=[

            ("level_1_cc", "Level 1: Contact Center Operations"),

            ("level_2_backoffice", "Level 2: Head Office Work Unit / Directorate"),

            ("district_branch", "Level 2: District / Branch Support"),

            ("ethics_compliance", "Level 2: Ethics & Compliance (NBE Complaints)"),

            ("level_3_executive", "Level 3: Executive Committee / CEO / VP Office"),

            ("level_3_vendor_external", "Level 3: External Vendor / System Provider Support"),

            ("level_3_specialist", "Level 3: Specialized Executive Taskforce"),

        ],

        string="Team Tier / Level",

        default="level_1_cc",

        help="Tier classification for 1st level Contact Center vs 2nd level work unit vs 3rd level executive/vendor escalation.",

    )

    @api.depends("operating_unit_id")
    def _compute_user_ids(self):
        teams_with_ou = self.filtered(lambda t: t.operating_unit_id)
        for team in (self - teams_with_ou):
            if not team.user_ids:
                team.user_ids = False
        if not teams_with_ou:
            return

        ou_ids = sorted({t.operating_unit_id.id for t in teams_with_ou})
        User = self.env["res.users"].sudo()
        Emp = self.env["hr.employee"].sudo()

        users_by_ou = {}
        ou_domains = []
        if "default_operating_unit_id" in User._fields and User._fields["default_operating_unit_id"].store:
            ou_domains.append(("default_operating_unit_id", "in", ou_ids))
        if "assigned_operating_unit_ids" in User._fields and User._fields["assigned_operating_unit_ids"].store:
            ou_domains.append(("assigned_operating_unit_ids", "in", ou_ids))
        if "operating_unit_ids" in User._fields and User._fields["operating_unit_ids"].store:
            ou_domains.append(("operating_unit_ids", "in", ou_ids))
        if ou_domains:
            or_dom = ["|"] * (len(ou_domains) - 1) + ou_domains
            ou_id_set = set(ou_ids)
            for u in User.search([("share", "=", False), ("active", "=", True)] + or_dom):
                def_ou = getattr(u, "default_operating_unit_id", False)
                if def_ou and def_ou.id in ou_id_set:
                    users_by_ou.setdefault(def_ou.id, []).append(u.id)
                for field_name in ("assigned_operating_unit_ids", "operating_unit_ids"):
                    if field_name in User._fields and User._fields[field_name].store:
                        for oid in getattr(u, field_name).ids:
                            if oid in ou_id_set:
                                users_by_ou.setdefault(oid, []).append(u.id)

        emp_users_by_ou = {}
        emp_domains = []
        if "default_operating_unit_id" in Emp._fields and Emp._fields["default_operating_unit_id"].store:
            emp_domains.append(("default_operating_unit_id", "in", ou_ids))
        if "operating_unit_ids" in Emp._fields and Emp._fields["operating_unit_ids"].store:
            emp_domains.append(("operating_unit_ids", "in", ou_ids))
        if emp_domains:
            or_emp_dom = ["|"] * (len(emp_domains) - 1) + emp_domains
            ou_id_set = set(ou_ids)
            emps = Emp.search([
                ("user_id", "!=", False),
                ("user_id.active", "=", True),
                ("user_id.share", "=", False),
            ] + or_emp_dom)
            for e in emps:
                uid = e.user_id.id
                def_ou = getattr(e, "default_operating_unit_id", False)
                if def_ou and def_ou.id in ou_id_set:
                    emp_users_by_ou.setdefault(def_ou.id, []).append(uid)
                if "operating_unit_ids" in Emp._fields and Emp._fields["operating_unit_ids"].store:
                    for oid in e.operating_unit_ids.ids:
                        if oid in ou_id_set:
                            emp_users_by_ou.setdefault(oid, []).append(uid)

        for team in teams_with_ou:
            oid = team.operating_unit_id.id
            direct_ids = team.operating_unit_id.user_ids.filtered(lambda u: not u.share and u.active).ids
            combined_ids = list(dict.fromkeys(direct_ids + users_by_ou.get(oid, []) + emp_users_by_ou.get(oid, [])))
            team.user_ids = User.browse(combined_ids)

    frontend_user_ids = fields.Many2many(

        comodel_name="res.users",

        string="Frontend Developers (L1)",

        compute="_compute_member_breakdown",

        help="Members classified as Frontend / Support in this Operating Unit team.",

    )

    backend_user_ids = fields.Many2many(

        comodel_name="res.users",

        string="Backend Developers (L2)",

        compute="_compute_member_breakdown",

        help="Members classified as Backend / Database / Fullstack in this Operating Unit team.",

    )

    manager_user_ids = fields.Many2many(

        comodel_name="res.users",

        string="Supervisors & Managers (L3+)",

        compute="_compute_member_breakdown",

        help="Members classified as Supervisors / Managers in this Operating Unit team.",

    )

    frontend_member_count = fields.Integer(

        string="Frontend Devs", compute="_compute_member_breakdown"

    )

    backend_member_count = fields.Integer(

        string="Backend Devs", compute="_compute_member_breakdown"

    )

    manager_member_count = fields.Integer(

        string="Managers/Leads", compute="_compute_member_breakdown"

    )

    @api.depends("user_ids", "user_ids.helpdesk_role")

    def _compute_member_breakdown(self):

        for team in self:

            frontend = team.user_ids.filtered(lambda u: getattr(u, "helpdesk_role", "") in ("front_line", "contact_center_front_line", "frontend", "contact_center", "support", "officer"))

            backend = team.user_ids.filtered(lambda u: getattr(u, "helpdesk_role", "") in ("back_line", "contact_center_back_line", "backend", "fullstack", "database", "qa", "senior_principal"))

            managers = team.user_ids.filtered(lambda u: getattr(u, "helpdesk_role", "") in ("team_leader", "contact_center_team_leader", "supervisor", "manager", "directorate", "contact_center_director", "director", "deputy_chief", "deputy_cto", "chief", "cido", "ceo", "admin"))

            team.frontend_user_ids = frontend

            team.backend_user_ids = backend

            team.manager_user_ids = managers

            team.frontend_member_count = len(frontend)

            team.backend_member_count = len(backend)

            team.manager_member_count = len(managers)

    @api.onchange("operating_unit_id")

    def _onchange_operating_unit_id(self):

        if self.operating_unit_id:

            if not self.name or self.name in (_("New"), _("Helpdesk Team"), "Helpdesk Team"):

                self.name = self.operating_unit_id.name

            if not self.company_id and self.operating_unit_id.company_id:

                self.company_id = self.operating_unit_id.company_id

            # Set parent_id from operating_unit_id.parent_unit

            if self.operating_unit_id.parent_unit:

                parent_team = self.search([("operating_unit_id", "=", self.operating_unit_id.parent_unit.id)], limit=1)

                if not parent_team:

                    parent_team = self.create({

                        "name": self.operating_unit_id.parent_unit.name,

                        "operating_unit_id": self.operating_unit_id.parent_unit.id,

                        "company_id": self.company_id.id if self.company_id else False,

                    })

                self.parent_id = parent_team

            else:

                self.parent_id = False

            self._compute_user_ids()

            if self.user_id and self.user_id not in self.user_ids:

                self.user_id = False

    @api.model_create_multi

    def create(self, vals_list):

        for vals in vals_list:

            ou_id = vals.get("operating_unit_id")

            if ou_id and not vals.get("parent_id"):

                ou = self.env["operating.unit"].browse(ou_id)

                if ou.parent_unit:

                    parent_team = self.search([("operating_unit_id", "=", ou.parent_unit.id)], limit=1)

                    if not parent_team:

                        parent_team = self.create({

                            "name": ou.parent_unit.name,

                            "operating_unit_id": ou.parent_unit.id,

                            "company_id": vals.get("company_id") or (ou.parent_unit.company_id.id if ou.parent_unit.company_id else False),

                        })

                    vals["parent_id"] = parent_team.id

        records = super().create(vals_list)
        self.env.registry.clear_cache()
        self._invalidate_dashboard_cache()
        return records

    def write(self, vals):

        if "operating_unit_id" in vals and "parent_id" not in vals:

            ou_id = vals.get("operating_unit_id")

            if ou_id:

                ou = self.env["operating.unit"].browse(ou_id)

                if ou.parent_unit:

                    parent_team = self.search([("operating_unit_id", "=", ou.parent_unit.id)], limit=1)

                    vals["parent_id"] = parent_team.id if parent_team else False

                else:

                    vals["parent_id"] = False

        res = super().write(vals)
        if any(f in vals for f in ("operating_unit_id", "parent_id", "user_id", "user_ids", "frontend_user_ids", "backend_user_ids", "active")):
            self.env.registry.clear_cache()
            self._invalidate_dashboard_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        self._invalidate_dashboard_cache()
        return res

    alias_id = fields.Many2one(

        comodel_name="mail.alias",

        string="Email",

        ondelete="restrict",

        required=True,

        help="The email address associated with this channel. New emails received will automatically create new tickets assigned to the channel.",

    )

    color = fields.Integer(string="Color Index", default=0)

    ticket_ids = fields.One2many(

        comodel_name="helpdesk.ticket",

        inverse_name="team_id",

        string="Tickets",

    )

    operation_ids = fields.One2many(

        comodel_name="helpdesk.team.operation",

        inverse_name="team_id",

        string="Operations List",

        help="Specific operations and cases dedicated to this team.",

    )

    operation_count = fields.Integer(

        string="Operations Count",

        compute="_compute_operation_count",

    )

    @api.depends("operation_ids")

    def _compute_operation_count(self):

        for team in self:

            team.operation_count = len(team.operation_ids)

    todo_ticket_count = fields.Integer(

        string="Number of tickets", compute="_compute_todo_tickets"

    )

    todo_ticket_count_unassigned = fields.Integer(

        string="Number of tickets unassigned", compute="_compute_todo_tickets"

    )

    todo_ticket_count_unattended = fields.Integer(

        string="Number of tickets unattended", compute="_compute_todo_tickets"

    )

    todo_ticket_count_high_priority = fields.Integer(

        string="Number of tickets in high priority", compute="_compute_todo_tickets"

    )

    # ── Visibility (3-tier) ───────────────────────────────────────────────────

    visibility = fields.Selection(

        selection=[

            ("private", "Private (team members only)"),

            ("company", "Company-wide (all internal users)"),

            ("portal", "Portal (visible to portal users)"),

        ],

        string="Visibility",

        default="company",

        required=True,

        help=(

            "Private: only team members can see this team.\n"

            "Company-wide: all internal users can see this team.\n"

            "Portal: shown to portal customers in the support form."

        ),

    )

    # Keep show_in_portal as a computed proxy so portal security rules still work

    show_in_portal = fields.Boolean(

        string="Show in portal form",

        compute="_compute_show_in_portal",

        store=True,

    )

    @api.depends("visibility")

    def _compute_show_in_portal(self):

        for team in self:

            team.show_in_portal = team.visibility == "portal"

    # ── Auto-assignment ───────────────────────────────────────────────────────

    assignment_method = fields.Selection(

        selection=[

            ("manual", "Manual"),

            ("round_robin", "Round-Robin (balanced rotation)"),

            ("load_balanced", "Load-Balanced (fewest open tickets)"),

        ],

        string="Auto-Assignment",

        default="round_robin",

        required=True,

        help=(

            "Manual: no automatic assignment.\n"

            "Round-Robin: assigns tickets to team members in rotation.\n"

            "Load-Balanced: assigns to the member with the fewest open tickets."

        ),

    )

    last_assignment_user_id = fields.Many2one(

        comodel_name="res.users",

        string="Last Assigned User (round-robin cursor)",

        copy=False,

    )

    # ── Customer satisfaction rating ──────────────────────────────────────────

    use_rating = fields.Boolean(

        string="Customer Ratings",

        default=True,

        help="Send a satisfaction survey to the customer when a ticket is resolved.",

    )

    rating_template_id = fields.Many2one(

        comodel_name="mail.template",

        string="Rating Email Template",

        domain="[('model', '=', 'helpdesk.ticket')]",

        default=lambda self: self.env.ref("bunna_helpdesk.helpdesk_rating_request_template", raise_if_not_found=False),

    )

    @api.model

    def _init_team_ratings(self):

        """Enable ratings and set rating template on all teams where unset."""

        tmpl = self.env.ref("bunna_helpdesk.helpdesk_rating_request_template", raise_if_not_found=False)

        if not tmpl:

            return

        teams_to_update = self.sudo().search([

            "|", ("rating_template_id", "=", False), ("use_rating", "=", False)

        ])

        if teams_to_update:

            teams_to_update.write({

                "use_rating": True,

                "rating_template_id": tmpl.id,

            })

    # ── Timesheets ────────────────────────────────────────────────────────────

    use_timesheets = fields.Boolean(

        string="Timesheets",

        default=False,

        help="Allow logging time on tickets belonging to this team.",

    )

    analytic_account_id = fields.Many2one(

        comodel_name="account.analytic.account",

        string="Analytic Account",

        help="Timesheets and costs logged on tickets will be linked to this analytic account.",

    )

    parent_id = fields.Many2one(

        "helpdesk.ticket.team", string="Parent Team", index=True

    )

    complete_name = fields.Char(

        compute="_compute_complete_name",

        recursive=True,

        search="_search_complete_name",

    )

    parent_path = fields.Char(index=True)

    sla_ids = fields.One2many(

        comodel_name="helpdesk.sla",

        inverse_name="team_id",

        string="SLA Policies",

    )

    def _search_complete_name(self, operator, value):

        records = self.search_fetch([], ["complete_name"]).filtered_domain(

            [("complete_name", operator, value)]

        )

        return [("id", "in", records.ids)]

    @api.depends("name", "parent_id.complete_name")

    @api.depends_context("lang")

    def _compute_complete_name(self):

        for record in self:

            if record.parent_id:

                record.complete_name = (

                    f"{record.parent_id.complete_name} / {record.name}"

                )

            else:

                record.complete_name = record.name

    def _get_default_assignment_operating_unit(self):

        """Return the Default Operating Unit set in the Helpdesk Policy."""

        self.ensure_one()

        policy = self.env["helpdesk.ticket.policy"].sudo().search([], limit=1)

        ou = policy.default_operating_unit_id if policy else False

        if not ou:

            param = self.env["ir.config_parameter"].sudo().get_param(

                "bunna_helpdesk.default_operating_unit_id"

            )

            if param and str(param).isdigit():

                ou = self.env["operating.unit"].sudo().browse(int(param)).exists()

        return ou

    def _user_in_operating_unit(self, user, ou):

        """Return True if the user's default Operating Unit is `ou`."""

        user = user.sudo()

        user_ou = getattr(user, "default_operating_unit_id", False)

        if user_ou and user_ou.id == ou.id:

            return True

        emp = getattr(user, "employee_id", False) or (

            user.employee_ids[:1] if getattr(user, "employee_ids", False) else False

        )

        emp_ou = getattr(emp, "default_operating_unit_id", False) if emp else False

        return bool(emp_ou and emp_ou.id == ou.id)

    def _get_operating_unit_users(self, ou):

        """Return active internal users whose default Operating Unit is `ou`."""

        self.ensure_one()

        User = self.env["res.users"].sudo()

        users = User.browse()

        if "default_operating_unit_id" in User._fields:

            users |= User.search([

                ("active", "=", True),

                ("share", "=", False),

                ("default_operating_unit_id", "=", ou.id),

            ])

        Emp = self.env["hr.employee"].sudo()

        if "default_operating_unit_id" in Emp._fields:

            emps = Emp.search([

                ("user_id", "!=", False),

                ("user_id.active", "=", True),

                ("user_id.share", "=", False),

                ("default_operating_unit_id", "=", ou.id),

            ])

            users |= emps.mapped("user_id")

        return users

    def _get_next_third_party_api_user(self):
        """Return the next Contact Center Front Line user for third-party API tickets.

        Only active, not-on-leave, available users with the Contact Center Front
        Line privilege and write access on helpdesk.ticket are selected.
        Returns an empty recordset when no such user exists.
        """
        self.ensure_one()
        Ticket = self.env["helpdesk.ticket"]
        members = self.user_ids.filtered(
            lambda u: u.active
            and not u.share
            and not getattr(u, "is_on_leave", False)
            and (
                u.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                or getattr(u, "helpdesk_role", "") in ("contact_center_front_line", "contact_center")
            )
            and getattr(u, "agent_duty_status", "available") == "available"
        )
        # Check the actual access right on tickets for each user
        members = members.filtered(
            lambda u: Ticket.with_user(u).has_access("write")
        )
        if not members:
            return self.env["res.users"]
        # Round-robin among the eligible Contact Center Front Line users
        last_user = self.last_assignment_user_id
        if last_user and last_user in members:
            idx = list(members).index(last_user)
            next_user = list(members)[(idx + 1) % len(members)]
        else:
            next_user = members[0]
        self.sudo().last_assignment_user_id = next_user
        return next_user

    def _is_cc_agent_on_active_roster_and_checked_in(self, user):
        """Return (is_checked_in_and_active, has_roster_exception, on_roster_shift).

        Verifies live Attendance check-in status and Job Position Roster Exception
        (`job.position.roster.exception`) daily schedule for Contact Center agents.
        """
        if not user or not user.active or user.share or user.id in (1, 2):
            return False, False, False
        if getattr(user, "is_on_leave", False):
            return False, False, False

        emp = self.env["hr.employee"].sudo().search(
            [("user_id", "=", user.id), ("active", "=", True)], limit=1
        )
        if not emp:
            return False, False, False

        # Must be actively checked in (open attendance or checked_in state) and available
        is_checked_in = (getattr(emp, "attendance_state", False) == "checked_in") or bool(
            self.env["hr.attendance"].sudo().search_count([
                ("employee_id", "=", emp.id),
                ("check_out", "=", False),
            ])
        )
        if not is_checked_in or getattr(user, "agent_duty_status", "available") != "available":
            return False, False, False

        today = fields.Date.context_today(emp)
        yesterday = today - timedelta(days=1)
        now_dt = fields.Datetime.context_timestamp(emp, fields.Datetime.now())
        now_hour = now_dt.hour + (now_dt.minute / 60.0)

        def _shift_window_active(start_t, end_t, is_night=False, from_yesterday=False):
            s_t = float(start_t or 0.0)
            e_t = float(end_t or 0.0)
            overnight = bool(is_night or (e_t <= s_t and (s_t > 0 or e_t > 0)))
            if from_yesterday:
                return overnight and now_hour <= e_t
            if overnight:
                return now_hour >= max(s_t - 0.5, 0.0)
            return max(s_t - 0.5, 0.0) <= now_hour <= e_t

        # Check Configuration -> Job Position Roster Exception first
        if "job.position.roster.exception" in self.env:
            Roster = self.env["job.position.roster.exception"].sudo()
            # 1a. Yesterday's overnight shift still running into today morning
            y_rosters = Roster.search([
                ("employee_id", "=", emp.id),
                ("active", "=", True),
                ("status", "=", "active"),
                ("start_date", "<=", yesterday),
                ("end_date", ">=", yesterday),
            ], order="start_date desc, id desc", limit=1)
            if y_rosters:
                y_line = y_rosters.line_ids.filtered(lambda l: l.date == yesterday)[:1]
                if y_line and y_line.schedule_type == "shift" and y_line.shift_id:
                    y_sh = y_line.shift_id
                    if _shift_window_active(y_sh.start_time, y_sh.end_time, y_sh.is_night_shift, from_yesterday=True):
                        return True, True, True

            # 1b. Today's active Job Position Roster Exception
            t_rosters = Roster.search([
                ("employee_id", "=", emp.id),
                ("active", "=", True),
                ("status", "=", "active"),
                ("start_date", "<=", today),
                ("end_date", ">=", today),
            ], order="start_date desc, id desc", limit=1)
            if t_rosters:
                t_line = t_rosters.line_ids.filtered(lambda l: l.date == today)[:1]
                if not t_line or t_line.schedule_type == "day_off" or not t_line.shift_id:
                    return True, True, False
                sh = t_line.shift_id
                in_shift = _shift_window_active(sh.start_time, sh.end_time, sh.is_night_shift, from_yesterday=False)
                return True, True, in_shift

        # 2. Fallback check against attendance full schedule if no active Roster Exception for this employee
        if hasattr(emp, "_resolve_employee_full_schedule"):
            sched = emp._resolve_employee_full_schedule(target_date=today) or {}
            if sched.get("is_on_leave") or sched.get("is_day_off"):
                return True, False, False
            if sched.get("source_label") == "Job Position Roster Exception":
                in_shift = _shift_window_active(
                    sched.get("shift_start"), sched.get("shift_end"), sched.get("is_night_shift"), from_yesterday=False
                )
                return True, True, in_shift
            in_std = _shift_window_active(
                sched.get("shift_start", 8.0), sched.get("shift_end", 17.0), sched.get("is_night_shift"), from_yesterday=False
            )
            return True, False, in_std

        return True, False, True

    def _get_random_contact_center_frontline_user(self, company_id=False):
        """Return an eligible checked-in Contact Center Frontline or Backline user on active shift."""
        Ticket = self.env["helpdesk.ticket"]
        User = self.env["res.users"].sudo()

        def _eligible_cc_agents(users):
            return users.filtered(
                lambda u: u.active
                and not u.share
                and u.id not in (1, 2)
                and (not company_id or company_id in u.company_ids.ids)
                and u._is_contact_center_frontline_or_backline_only()
                and Ticket.with_user(u).has_access("read")
                and Ticket.with_user(u).has_access("write")
            )

        team_agents = _eligible_cc_agents(self.user_ids.sudo()) if self else User.browse()
        all_internal = User.search([("active", "=", True), ("share", "=", False), ("id", "not in", (1, 2))])
        global_agents = _eligible_cc_agents(all_internal)
        all_cc_agents = (team_agents | global_agents)

        # Check whether active Job Position Roster Exceptions exist for today/yesterday
        has_any_cc_roster = False
        if "job.position.roster.exception" in self.env and all_cc_agents:
            emp_ids = self.env["hr.employee"].sudo().search([
                ("user_id", "in", all_cc_agents.ids),
                ("active", "=", True),
            ]).ids
            if emp_ids:
                today = fields.Date.context_today(self)
                yesterday = today - timedelta(days=1)
                has_any_cc_roster = bool(
                    self.env["job.position.roster.exception"].sudo().search_count([
                        ("employee_id", "in", emp_ids),
                        ("active", "=", True),
                        ("status", "=", "active"),
                        ("start_date", "<=", today),
                        ("end_date", ">=", yesterday),
                    ])
                )

        def _pick_from_pool(candidates):
            roster_on_shift = []
            general_on_shift = []
            for u in candidates:
                checked_in_ok, has_roster, on_shift = self._is_cc_agent_on_active_roster_and_checked_in(u)
                if not checked_in_ok or not on_shift:
                    continue
                if has_roster:
                    roster_on_shift.append(u)
                elif not has_any_cc_roster:
                    general_on_shift.append(u)
            if roster_on_shift:
                return random.choice(roster_on_shift)
            if general_on_shift:
                return random.choice(general_on_shift)
            return None

        picked = _pick_from_pool(team_agents)
        if picked:
            return picked
        picked = _pick_from_pool(global_agents)
        if picked:
            return picked
        return User.browse()

    def _get_next_user(self):

        """Return the next user to assign a ticket to, based on `assignment_method`.



        Uses only members whose default Operating Unit is the Default Operating Unit

        from the Helpdesk Policy. Prioritizes members who are on-duty/available

        (`agent_duty_status == 'available'`). Returns False if no members are available.

        """

        self.ensure_one()

        all_members = self.user_ids.filtered(lambda u: u.active and not u.share)

        # 1. Scope assignment by the team's own Operating Unit first,
        # falling back to the global policy Default Operating Unit only when unset.

        default_ou = self.operating_unit_id or self._get_default_assignment_operating_unit()

        if not all_members and not default_ou:

            return False

        # 2. Strictly exclude members currently on leave

        active_members = all_members.filtered(lambda u: not getattr(u, "is_on_leave", False))

        if not active_members and not default_ou:

            _logger.info("Team '%s': all members are archived or on leave. Skipping automatic assignment.", self.name)

            return False

        if default_ou:

            members = active_members.filtered(

                lambda u: self._user_in_operating_unit(u, default_ou)

            )

            if not members:

                # Team members may not be linked to the default OU; use the OU agents.

                members = self._get_operating_unit_users(default_ou).filtered(

                    lambda u: not getattr(u, "is_on_leave", False)

                )

            if not members:

                _logger.info(

                    "Team '%s': no agents in Default Operating Unit '%s'. Skipping automatic assignment.",

                    self.name, default_ou.name,

                )

                return False

        else:

            members = active_members

        # 3. Assign only to on-duty / available agents; leave unassigned if none

        members = members.filtered(

            lambda u: getattr(u, "agent_duty_status", "available") == "available"

        )

        if not members:

            _logger.info("Team '%s': no available agents. Skipping automatic assignment.", self.name)

            return False

        if self.assignment_method == "round_robin":

            # Find the position of the last assigned user and pick the next one

            last_user = self.last_assignment_user_id

            if last_user and last_user in members:

                idx = list(members).index(last_user)

                next_user = list(members)[(idx + 1) % len(members)]

            else:

                next_user = members[0]

            self.sudo().last_assignment_user_id = next_user

            return next_user

        if self.assignment_method == "load_balanced":

            # Assign to the member with the fewest open tickets

            open_counts = {user: 0 for user in members}

            resolved_stages = self.env["helpdesk.ticket.stage"].sudo().search([
                "|", "|", "|", "|", "|", "|", "|", "|", "|",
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
            ])
            data = self.env["helpdesk.ticket"]._read_group(

                [

                    ("team_id", "=", self.id),

                    ("closed", "=", False),

                    ("is_rejected", "=", False),

                    ("stage_id", "not in", resolved_stages.ids),

                    ("user_id", "in", members.ids),

                ],

                groupby=["user_id"],

                aggregates=["__count"],

            )

            for user, count in data:

                if user in open_counts:

                    open_counts[user] = count

            return min(open_counts, key=open_counts.get)

        return False  # manual

    def _get_applicable_stages(self):

        if self:

            domain = [

                ("company_id", "in", [False, self.company_id.id]),

                "|",

                ("team_ids", "=", False),

                ("team_ids", "=", self.id),

            ]

        else:

            domain = [

                ("company_id", "in", [False, self.env.company.id]),

                ("team_ids", "=", False),

            ]

        return self.env["helpdesk.ticket.stage"].search(domain)

    @api.depends("ticket_ids", "ticket_ids.stage_id")

    def _compute_todo_tickets(self):

        ticket_model = self.env["helpdesk.ticket"]

        fetch_data = ticket_model._read_group(

            [("team_id", "in", self.ids), ("closed", "=", False)],

            groupby=["team_id", "user_id", "unattended", "priority"],

            aggregates=["__count"],

        )

        # Aggregate once by team. Re-scanning every grouped ticket bucket for
        # every team made this computed field quadratic as volume grew.
        counts_by_team = {
            team.id: {"total": 0, "unassigned": 0, "unattended": 0, "high_priority": 0}
            for team in self
        }
        for team, user, unattended, priority, count in fetch_data:
            if not team or team.id not in counts_by_team:
                continue
            counts = counts_by_team[team.id]
            counts["total"] += count
            if not user:
                counts["unassigned"] += count
            if unattended:
                counts["unattended"] += count
            if priority == "3":
                counts["high_priority"] += count

        for team in self:
            counts = counts_by_team[team.id]
            team.todo_ticket_count = counts["total"]
            team.todo_ticket_count_unassigned = counts["unassigned"]
            team.todo_ticket_count_unattended = counts["unattended"]
            team.todo_ticket_count_high_priority = counts["high_priority"]

    def _alias_get_creation_values(self):

        values = super()._alias_get_creation_values()

        values["alias_model_id"] = self.env.ref(

            "bunna_helpdesk.model_helpdesk_ticket"

        ).id

        values["alias_defaults"] = defaults = safe_eval(self.alias_defaults or "{}")

        defaults["team_id"] = self.id

        return values

    def _get_subordinate_ou_and_user_ids(self, user):
        """Returns (subordinate_ou_ids, subordinate_user_ids) for the given user.
        When the user is scoped as a Sub-Service Provider / Coach without global access,
        returns strictly their managed Operating Units (if OU Manager) and their HR
        Coach/Manager subordinate users."""
        is_coach_ssp, scoped_ou_ids, scoped_user_ids, _emp_ids = user._get_single_user_helpdesk_access_scope()
        if is_coach_ssp:
            return set(scoped_ou_ids), set(scoped_user_ids)

        user_ou_ids = set(user._get_helpdesk_operating_unit_ids(include_children=True))
        if not user_ou_ids:
            emp = self.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)
            base_ou = (
                user.default_operating_unit_id
                or (user.assigned_operating_unit_ids[:1] if hasattr(user, "assigned_operating_unit_ids") else False)
                or (emp.default_operating_unit_id if emp else False)
                or (emp.operating_unit_id if emp else False)
            )
            if base_ou:
                all_ous = set(base_ou.ids)
                current = base_ou
                while current:
                    children = self.env["operating.unit"].sudo().search([
                        ("parent_unit", "in", current.ids),
                        ("id", "not in", list(all_ous))
                    ])
                    if not children:
                        break
                    all_ous.update(children.ids)
                    current = children
                user_ou_ids = all_ous

        sub_users = self.env["res.users"].sudo().search([
            ("share", "=", False),
            ("active", "=", True),
            ("id", "not in", (1, 2)),
            "|", "|",
            ("default_operating_unit_id", "in", list(user_ou_ids)),
            ("assigned_operating_unit_ids", "in", list(user_ou_ids)),
            ("id", "in", self.env["operating.unit"].sudo().browse(list(user_ou_ids)).mapped("user_ids").ids),
        ]) if user_ou_ids else self.env["res.users"].browse()

        emp_sub_users = self.env["hr.employee"].sudo().search([
            "|", "|",
            ("default_operating_unit_id", "in", list(user_ou_ids)),
            ("operating_unit_id", "in", list(user_ou_ids)),
            ("operating_unit_ids", "in", list(user_ou_ids)),
        ]).mapped("user_id").filtered(lambda u: not u.share and u.active and u.id not in (1, 2)) if user_ou_ids else self.env["res.users"].browse()

        sub_user_ids = set(sub_users.ids) | set(emp_sub_users.ids)
        if not user._is_admin():
            sub_user_ids.add(user.id)
        return user_ou_ids, sub_user_ids

    @api.model
    def _invalidate_dashboard_cache(self):
        """Clear cached dashboard snapshots immediately when tickets change."""
        with _DASHBOARD_CACHE_LOCK:
            _DASHBOARD_CACHE.clear()

    @api.model
    def retrieve_dashboard(self, period="all", team_id=False, user_id=False, role_view="auto", grouping_mode="teams", date_from=False, date_to=False, unit_id=False):
        """Short-lived per-user cache in front of the (heavy) dashboard computation.

        Opening the dashboard, changing filters back and forth, and the auto-refresh
        all call this; identical requests within DASHBOARD_CACHE_TTL seconds reuse the
        previous result instead of reloading and re-counting every ticket.
        """
        key = (
            self.env.cr.dbname, self.env.uid, tuple(self.env.companies.ids), self.env.lang,
            period, team_id, user_id, unit_id, role_view, grouping_mode, date_from, date_to,
        )
        now = _time.monotonic()
        with _DASHBOARD_CACHE_LOCK:
            hit = _DASHBOARD_CACHE.get(key)
            if hit and now - hit[0] < DASHBOARD_CACHE_TTL:
                return hit[1]
        with trace_queries(self.env.cr, "Helpdesk dashboard trace"):
            result = self._retrieve_dashboard_uncached(
                period=period, team_id=team_id, user_id=user_id, role_view=role_view,
                grouping_mode=grouping_mode, date_from=date_from, date_to=date_to, unit_id=unit_id,
            )
        _logger.info("Helpdesk dashboard for user %s computed in %.1f s", self.env.uid, _time.monotonic() - now)
        with _DASHBOARD_CACHE_LOCK:
            if len(_DASHBOARD_CACHE) >= 500:
                for k in [k for k, v in _DASHBOARD_CACHE.items() if now - v[0] >= DASHBOARD_CACHE_TTL]:
                    _DASHBOARD_CACHE.pop(k, None)
                if len(_DASHBOARD_CACHE) >= 500:
                    _DASHBOARD_CACHE.clear()
            _DASHBOARD_CACHE[key] = (now, result)
        return result

    @api.model
    def _retrieve_dashboard_uncached(self, period="all", team_id=False, user_id=False, role_view="auto", grouping_mode="teams", date_from=False, date_to=False, unit_id=False):

        """Retrieve comprehensive, role-tailored dashboard data for Bunna Bank Helpdesk OWL Dashboard."""

        # Step timings, written to the log so a slow step can be identified.
        steps = []
        last = [_time.monotonic(), getattr(self.env.cr, "sql_log_count", 0)]

        def _step(name):
            current = [_time.monotonic(), getattr(self.env.cr, "sql_log_count", 0)]
            steps.append("%s=%.1fs/%dq" % (name, current[0] - last[0], current[1] - last[1]))
            last[:] = current

        user = self.env.user
        emp = self.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)

        has_explicit_non_admin_hd_role = (
            user.id not in (1, 2)
            and not user.has_group("bunna_helpdesk.group_helpdesk_manager")
            and bool(getattr(user, "helpdesk_role", False))
            and getattr(user, "helpdesk_role", "") != "admin"
        )
        is_admin = (not has_explicit_non_admin_hd_role) and user._is_admin()

        is_contact_center_director = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director") or getattr(user, "helpdesk_role", "") == "contact_center_director"
        is_contact_center_tl = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader") or getattr(user, "helpdesk_role", "") == "contact_center_team_leader"
        is_contact_center_bl = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line") or getattr(user, "helpdesk_role", "") == "contact_center_back_line"
        is_contact_center_fl = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line") or getattr(user, "helpdesk_role", "") in ("contact_center_front_line", "contact_center")
        is_cc_fl_pure = user._is_contact_center_frontline_only() if hasattr(user, "_is_contact_center_frontline_only") else (
            is_contact_center_fl and not (is_contact_center_director or is_contact_center_tl or is_contact_center_bl)
        )
        is_any_contact_center = (is_contact_center_director or is_contact_center_tl or is_contact_center_bl)

        is_ceo = not is_admin and (
            user.has_group("bunna_helpdesk.group_helpdesk_ceo")
            or getattr(user, "helpdesk_role", "") == "ceo"
        )
        is_chief = not is_admin and not is_ceo and (
            user.has_group("bunna_helpdesk.group_helpdesk_chief")
            or getattr(user, "helpdesk_role", "") in ("chief", "cido")
        )
        is_deputy_chief = not is_admin and not is_ceo and not is_chief and (
            user.has_group("bunna_helpdesk.group_helpdesk_deputy_chief")
            or user.has_group("bunna_helpdesk.group_helpdesk_executive")
            or getattr(user, "helpdesk_role", "") in ("deputy_chief", "deputy_cto")
        )
        is_director = not is_admin and not is_ceo and not is_chief and not is_deputy_chief and (
            user.has_group("bunna_helpdesk.group_helpdesk_director")
            or getattr(user, "helpdesk_role", "") in ("directorate", "director")
        )

        is_team_leader_scoped = (
            user.has_group("bunna_helpdesk.group_helpdesk_team_leader")
            or getattr(user, "helpdesk_role", "") in ("team_leader", "supervisor", "manager")
        ) and not is_admin and not is_contact_center_tl

        is_coach_ssp_scoped = user._is_helpdesk_coach_or_ssp_scoped()

        # Check whether user has HR organizational chart subordinate-scoped privileges:
        # Front Line, Back Line, Team Leader, Director, Deputy Chief, Chief, and CEO
        # must strictly view only themselves and their HR Organizational Chart subordinates.
        rflags = user._get_helpdesk_role_flags()
        has_all_ous, vis_ou_ids = user._get_helpdesk_visible_ou_scope_cached()
        visible_user_ids = user._get_helpdesk_visible_user_ids()
        visible_user_set = set(visible_user_ids)
        # CEO access is still limited to HR descendants; only Contact Center
        # supervisors have an actual bank-wide dashboard scope.
        can_view_bankwide_scope = bool(rflags & {"cc_tl", "cc_dir"})

        is_subordinate_scoped = not is_admin and not is_any_contact_center and not is_cc_fl_pure
        subordinate_ou_ids = set(vis_ou_ids) if not has_all_ous else set(self.env["operating.unit"].sudo().search([("active", "=", True)]).ids)
        subordinate_user_ids = set(visible_user_ids)

        is_executive = (

            is_admin

            or user.has_group("bunna_helpdesk.group_helpdesk_manager")

            or is_ceo

            or is_chief

            or is_deputy_chief

            or is_director

            or is_contact_center_director

            or getattr(user, "helpdesk_role", "") in ("admin", "ceo", "chief", "deputy_chief", "directorate", "director", "contact_center_director")

        )

        is_team_leader = (
            not is_executive
            and (
                user.has_group("bunna_helpdesk.group_helpdesk_team_leader")
                or is_contact_center_tl
                or getattr(user, "helpdesk_role", "") in ("team_leader", "supervisor", "manager")
            )
        )
        is_back_line = (
            not is_executive
            and not is_team_leader
            and (
                user.has_group("bunna_helpdesk.group_helpdesk_back_line")
                or is_contact_center_bl
                or getattr(user, "helpdesk_role", "") in ("back_line", "backend", "fullstack", "senior_principal", "database", "qa")
            )
        )

        is_front_line = (

            not is_executive

            and not is_team_leader

            and not is_back_line

        )

        my_team_ou_ids = user._get_my_team_child_ou_ids_cached()
        my_team_division_entries = user._get_my_team_direct_division_entries()
        uses_coach_scope = user._uses_coach_individual_scope()
        # Executive OU scope is already constrained by HR descendants and the
        # ticket record rules. Keep the dashboard at the full scoped view so a
        # director or CEO does not get narrowed to only HR coachee assignments.
        if not can_view_bankwide_scope and not is_executive and grouping_mode in ("teams", "head_office", "branch"):
            if is_front_line:
                grouping_mode = "individual"
            elif my_team_ou_ids or my_team_division_entries:
                grouping_mode = "my_team"
            else:
                grouping_mode = "individual"
            team_id = False
            unit_id = False
        elif (
            not can_view_bankwide_scope
            and is_executive
            and not is_admin
            and not is_any_contact_center
            and grouping_mode in ("teams", "head_office", "branch")
        ):
            grouping_mode = "my_team" if my_team_division_entries else "individual"
            team_id = False
            unit_id = False

        # ── Collect all Operating Units associated with the user (including child units) ──
        user_ou_ids = user._get_helpdesk_access_ou_ids()

        user_teams = user.helpdesk_team_ids

        if not user_teams:

            domain_teams = [("user_ids", "in", [user.id])]

            if user_ou_ids:

                domain_teams = ["|", ("user_ids", "in", [user.id]), ("operating_unit_id", "in", user_ou_ids)]

            user_teams = self.sudo().search(domain_teams)

        # ── Role & View Capabilities ──────────────────────────────────────────

        # When Team Leader is in the SAME operating unit with frontline creator

        # and backline escalator, they can view Frontline and Back Office in dashboard.

        # While if different operating unit, they can view only its escalated tickets.

        has_same_ou = bool(user_ou_ids) or (is_subordinate_scoped and len(subordinate_user_ids) > 1)

        if is_cc_fl_pure:
            can_view_frontline = True
            can_view_backline = False
            can_view_manager = False
            can_switch_role = False
            can_export = False
        else:
            can_view_frontline = is_executive or is_any_contact_center or (is_team_leader and has_same_ou) or is_front_line
            can_view_backline = is_executive or is_any_contact_center or (is_team_leader and has_same_ou) or is_back_line
            can_view_manager = is_executive or is_any_contact_center or is_team_leader
            can_switch_role = is_executive or is_any_contact_center or (is_team_leader and has_same_ou)
            can_export = is_executive or is_any_contact_center or is_team_leader or is_back_line

        # Determine user privilege tier and display labels

        emp_ssp_label = ""
        if emp and emp._is_helpdesk_coach_or_sub_service_provider():
            emp_pub = self.env["hr.employee.public"].sudo().browse(emp.id).exists()
            if emp_pub:
                emp_ssp_label = emp_pub._get_sub_service_provider_position_map().get(emp_pub.id, "") or ""

        if is_executive:

            privilege_tier = "executive"

            if is_contact_center_director:
                privilege_label = _("Contact Center Director")
            elif user.has_group("bunna_helpdesk.group_helpdesk_director"):
                privilege_label = _("Directorate Director")
            elif user.has_group("bunna_helpdesk.group_helpdesk_ceo"):
                privilege_label = _("Chief Executive Officer (CEO)")
            elif user.has_group("bunna_helpdesk.group_helpdesk_chief"):
                privilege_label = _("Chief Officer")
            elif user.has_group("bunna_helpdesk.group_helpdesk_deputy_chief") or user.has_group("bunna_helpdesk.group_helpdesk_executive"):
                privilege_label = _("Deputy Chief")
            else:
                privilege_label = _("Executive Management")

            ou_label = self.env.company.name or _("Bank-wide")

        elif is_team_leader:

            privilege_tier = "team_leader"

            ou_name = emp_ssp_label or user.default_operating_unit_id.name or (emp.default_operating_unit_id.name if emp else False) or _("Operating Unit")

            if is_contact_center_tl:
                privilege_label = _("Contact Center Team Leader")
                ou_label = _("Contact Center (Bank-wide)")
            else:
                privilege_label = _("Team Leader / Supervisor")
                ou_label = ou_name

        elif is_back_line:

            privilege_tier = "back_line"

            if is_contact_center_bl:
                privilege_label = _("Contact Center Backline")
                ou_label = _("Contact Center (Bank-wide)")
            else:
                privilege_label = _("Back line (Team) / Senior Specialist")
                ou_label = emp_ssp_label or user.default_operating_unit_id.name or (emp.default_operating_unit_id.name if emp else False) or ""

        else:

            privilege_tier = "front_line"

            if is_contact_center_fl:
                privilege_label = _("Contact Center Front Line")
                ou_label = _("Contact Center (Bank-wide)")
            else:
                privilege_label = _("Front line (Team) / Specialist")
                ou_label = emp_ssp_label or user.default_operating_unit_id.name or (emp.default_operating_unit_id.name if emp else False) or ""

        detected_role = "manager" if (is_executive or is_team_leader) else ("back_line" if is_back_line else "front_line")

        allowed_roles = ["manager"]

        if can_view_frontline:

            allowed_roles.append("front_line")

        if can_view_backline:

            allowed_roles.append("back_line")

        if can_switch_role and role_view in allowed_roles:

            active_role = role_view

        else:

            active_role = detected_role

        domain = [("company_id", "in", self.env.companies.ids)]

        # Security is enforced directly by helpdesk.ticket ir.rule record rules (no sudo()).
        # Optional role_view pill only narrows within the user's allowed access when switched.
        if can_switch_role and role_view == "front_line":
            domain += ["|", ("is_escalated", "=", False), ("escalation_level", "<=", 1)]
        elif can_switch_role and role_view == "back_line" and not (is_admin or is_contact_center_bl or is_contact_center_tl or is_contact_center_director):
            domain += [
                "|", "|", "|",
                ("is_escalated", "=", True),
                ("escalation_level", ">=", 2),
                ("is_under_review", "=", True),
                ("user_id", "=", user.id),
            ]

        if team_id and grouping_mode != "my_team":
            domain.append(("team_id", "=", int(team_id)))

        # ── Extra Scope Modes: Head Office, Branch, My Team ──────────────────
        OU = self.env["operating.unit"]
        ho_types = ("head_office", "head_offices", "ho", "service_center", "other")
        branch_types = ("branch", "sub_branch", "district_office", "regional_office", "area_office")

        ho_ou_dom = [("active", "=", True), ("company_id", "in", self.env.companies.ids), ("work_unit_type", "in", ho_types)]
        br_ou_dom = [("active", "=", True), ("company_id", "in", self.env.companies.ids), ("work_unit_type", "in", branch_types)]
        if not has_all_ous:
            scope_ou_filter = list(vis_ou_ids)
            if scope_ou_filter:
                ho_ou_dom.append(("id", "in", scope_ou_filter))
                br_ou_dom.append(("id", "in", scope_ou_filter))
            else:
                ho_ou_dom.append(("id", "=", 0))
                br_ou_dom.append(("id", "=", 0))

        ho_ous = OU.sudo().search(ho_ou_dom, order="name") if "work_unit_type" in OU._fields else OU.browse()
        br_ous = OU.sudo().search(br_ou_dom, order="name") if "work_unit_type" in OU._fields else OU.browse()
        head_office_units = [{"id": 0, "name": _("All Head Office")}] + [{"id": ou.id, "name": ou.name} for ou in ho_ous]
        branch_units = [{"id": 0, "name": _("All Branches")}] + [{"id": ou.id, "name": ou.name} for ou in br_ous]

        # My Team = child divisions of the user's HR operating unit
        my_team_ous = self.env["operating.unit"].sudo().browse(list(my_team_ou_ids)).sorted("name")
        my_team_recs = self.sudo().search([
            ("company_id", "in", self.env.companies.ids),
            ("operating_unit_id", "in", list(my_team_ou_ids)),
            ("active", "=", True),
        ], order="name") if my_team_ou_ids else self.browse()
        has_division_rows = bool(my_team_division_entries)
        my_teams_data = [{"id": 0, "name": _("All Divisions") if (my_team_ous or has_division_rows) else _("My Team")}]
        my_teams_data += [
            {"id": -coach_id, "name": label, "coach_id": coach_id, "operating_unit_id": ou_id}
            for coach_id, ou_id, label, _coach_name in my_team_division_entries
        ]
        my_teams_data += [{"id": ou.id, "name": ou.name} for ou in my_team_ous]

        def _ou_filter_domain(target_ids):
            if not target_ids:
                return [("id", "=", 0)]
            ou_tuple = tuple(sorted(target_ids))
            ou_team_ids = list(self.env["res.users"].sudo()._get_ou_team_ids_cached(ou_tuple))
            tail = (
                [
                    "|",
                    ("directorate_operating_unit_id", "in", target_ids),
                    ("team_id", "in", ou_team_ids),
                ]
                if ou_team_ids
                else [("directorate_operating_unit_id", "in", target_ids)]
            )
            return [
                "|",
                ("operating_unit_id", "in", target_ids),
                "&",
                ("operating_unit_id", "=", False),
                "|",
                ("parent_operating_unit_id", "in", target_ids),
            ] + tail

        my_team_allowed_user_set = None
        if grouping_mode == "head_office":
            sel_uid = int(unit_id) if unit_id else 0
            target_ho_ids = [sel_uid] if (sel_uid and sel_uid in ho_ous.ids) else ho_ous.ids
            domain += _ou_filter_domain(target_ho_ids)
        elif grouping_mode == "branch":
            sel_uid = int(unit_id) if unit_id else 0
            target_br_ids = [sel_uid] if (sel_uid and sel_uid in br_ous.ids) else br_ous.ids
            domain += _ou_filter_domain(target_br_ids)
        elif grouping_mode == "my_team":
            if team_id and int(team_id) < 0:
                member_map = user._get_my_team_member_map(div_coach_ids=[-int(team_id)])
            else:
                # Positive IDs carry an operating-unit child; zero means all direct reports.
                target_ous = [int(team_id)] if team_id and int(team_id) > 0 else None
                member_map = user._get_my_team_member_map(ou_ids=target_ous)
            my_team_allowed_user_set = set(member_map)
            domain += user._get_involvement_ticket_domain(my_team_allowed_user_set)
        elif grouping_mode == "individual" and uses_coach_scope:
            target_uid = int(user_id) if user_id else None
            domain += user._get_coached_ticket_domain(target_user_id=target_uid)
            my_team_allowed_user_set = set(user._get_coached_user_ids_cached())
            if target_uid:
                my_team_allowed_user_set &= {target_uid}

        coach_scoped = grouping_mode == "individual" and uses_coach_scope
        effective_user_id = False if coach_scoped else user_id
        if not coach_scoped and not effective_user_id and grouping_mode == "individual" and active_role == "back_line" and not is_executive and not is_team_leader:
            effective_user_id = user.id

        if effective_user_id and (not is_front_line or len(visible_user_set) > 1):

            if int(effective_user_id) == -1:

                domain.append(("user_id", "=", False))

            else:

                target_uid = int(effective_user_id)
                if not is_admin and target_uid not in visible_user_set:
                    domain.append(("id", "=", 0))
                else:
                    target_emp = self.env["hr.employee"].sudo().search([("user_id", "=", target_uid)], limit=1)

                    agent_dom = [

                        "|", "|", "|", "|", "|", "|",

                        ("user_id", "=", target_uid),

                        ("create_uid", "=", target_uid),

                        ("escalated_to_user_id", "=", target_uid),

                        ("escalated_to_level_3_user_id", "=", target_uid),

                        ("resolved_by_id", "=", target_uid),

                        ("review_submitted_by_id", "=", target_uid),

                        ("reviewed_by_id", "=", target_uid),

                    ]

                    if target_emp:

                        agent_dom = ["|", ("contact_center_agent_id", "=", target_emp.id)] + agent_dom

                    domain += agent_dom

        # Outside My Team and coachee views, keep provider-only tickets off the
        # dashboard too. Admin and Contact Center scopes are role based, not provider based.
        if (
            grouping_mode != "my_team"
            and not coach_scoped
            and not (is_admin or is_any_contact_center or is_cc_fl_pure)
        ):
            picked_other_user = (
                effective_user_id and int(effective_user_id) > 0
                and (not is_front_line or len(visible_user_set) > 1)
            )
            if not picked_other_user:
                domain += user._get_involvement_ticket_domain([user.id])

        scope_domain = list(domain)
        now = fields.Datetime.now()
        rating_date_domain = []

        def _period_activity_domain(start_dt=None, end_dt=None):
            if start_dt and end_dt:
                return [
                    "|",
                    "&", ("create_date", ">=", start_dt), ("create_date", "<=", end_dt),
                    "|",
                    "&", ("closed_date", ">=", start_dt), ("closed_date", "<=", end_dt),
                    "&", ("last_stage_update", ">=", start_dt), ("last_stage_update", "<=", end_dt),
                ]
            if start_dt:
                return [
                    "|", "|",
                    ("create_date", ">=", start_dt),
                    ("closed_date", ">=", start_dt),
                    ("last_stage_update", ">=", start_dt),
                ]
            if end_dt:
                return [
                    "|", "|",
                    ("create_date", "<=", end_dt),
                    "&", ("closed_date", "!=", False), ("closed_date", "<=", end_dt),
                    "&", ("last_stage_update", "!=", False), ("last_stage_update", "<=", end_dt),
                ]
            return []

        if period == "today":

            start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)

            domain.extend(_period_activity_domain(start_dt=start_today))
            rating_date_domain.append(("write_date", ">=", start_today))

        elif period == "week":

            start_week = now - timedelta(days=now.weekday())

            start_week = start_week.replace(hour=0, minute=0, second=0, microsecond=0)

            domain.extend(_period_activity_domain(start_dt=start_week))
            rating_date_domain.append(("write_date", ">=", start_week))

        elif period == "month":

            start_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

            domain.extend(_period_activity_domain(start_dt=start_month))
            rating_date_domain.append(("write_date", ">=", start_month))

        elif period == "custom" or (date_from or date_to):

            custom_start = f"{date_from} 00:00:00" if date_from else None
            custom_end = f"{date_to} 23:59:59" if date_to else None
            domain.extend(_period_activity_domain(start_dt=custom_start, end_dt=custom_end))
            if custom_start:
                rating_date_domain.append(("write_date", ">=", custom_start))
            if custom_end:
                rating_date_domain.append(("write_date", "<=", custom_end))

        _step("user_scope")
        ticket_model = self.env["helpdesk.ticket"]
        # Fetch only the stored columns the dashboard actually reads instead of letting the
        # ORM prefetch all ~150 columns (incl. large html/text) for every ticket. Same
        # records, same order, same values; any field not listed is still loaded lazily.
        _dash_names = (
            "stage_id", "user_id", "create_uid", "create_date", "write_date", "write_uid",
            "name", "number", "priority", "channel_type", "is_escalated", "escalation_level",
            "is_rejected", "is_under_review", "is_reopened", "is_audit_approved", "is_resolved",
            "closed", "reviewed_by_id", "reviewed_at", "review_decision",
            "review_submitted_by_id", "resolved_by_id",
            "contact_center_agent_id", "customer_name", "customer_type", "partner_id",
            "partner_name", "service_id", "service_family_id", "service_sub_category_id",
            "operation_id", "category_id", "operating_unit_id", "parent_operating_unit_id",
            "directorate_operating_unit_id", "executive_operating_unit_id", "sub_service_provider_coach_id", "service_sub_service_provider_id", "team_id",
            "escalated_to_user_id", "escalated_to_level_3_user_id", "ola_deadline", "ola_status",
            "sla_status", "assigned_date", "closed_date", "last_stage_update",
            "is_nbe_complaint", "unattended",
            # Read per ticket below: leaving one out makes the ORM fetch every column.
            "sla_deadline", "channel_id", "case_type_id", "customer_type_id", "account_number",
            "cif_number", "escalation_date", "escalated_to_team_id", "original_operating_unit_id",
            "total_hours_spent",
        )
        _dash_fields = [
            n for n in _dash_names
            if n in ticket_model._fields and ticket_model._fields[n].store
        ]
        all_tickets = ticket_model.search_fetch(domain, _dash_fields)
        _step("ticket_query")

        def _is_resolved(t):
            name = (t.stage_id.name or "").lower() if t.stage_id else ""
            if (is_front_line or is_cc_fl_pure or active_role == "front_line"):
                # For Contact Center Frontline, once Backline audits and confirms, the ticket is fully resolved
                is_approved = getattr(t, "is_audit_approved", False) or (
                    bool(t.reviewed_by_id) and (not getattr(t, "review_decision", False) or t.review_decision == "approved")
                )
                return getattr(t, "is_resolved", False) or name in ("resolved", "resolve", "done", "solved") or is_approved
            return getattr(t, "is_resolved", False) or name in ("resolved", "resolve", "done", "solved")

        def _get_resolver_user(t):
            cc_agent = t.sudo().contact_center_agent_id
            rev_user = t.reviewed_by_id
            if rev_user:
                if t.resolved_by_id and t.resolved_by_id.id != rev_user.id:
                    return t.resolved_by_id
                if t.review_submitted_by_id and t.review_submitted_by_id.id != rev_user.id:
                    return t.review_submitted_by_id
                if cc_agent and cc_agent.user_id and cc_agent.user_id.id != rev_user.id:
                    return cc_agent.user_id
                if t.create_uid and not t.create_uid.share and t.create_uid.id not in (1, 2) and t.create_uid.id != rev_user.id:
                    return t.create_uid
                return False
            if t.review_submitted_by_id and not t.is_escalated and t.escalation_level <= 1:
                return t.review_submitted_by_id
            return (
                t.resolved_by_id
                or t.review_submitted_by_id
                or t.user_id
                or (cc_agent.user_id if cc_agent else False)
                or t.create_uid
            )

        def _is_closed(t):
            name = (t.stage_id.name or "").lower() if t.stage_id else ""
            return name in ("closed", "close") or (t.closed and not _is_resolved(t) and not _is_rejected(t))

        def _is_rejected(t):
            name = (t.stage_id.name or "").lower() if t.stage_id else ""
            return getattr(t, "is_rejected", False) or name in ("rejected", "cancelled", "cancel", "reject")

        def _is_review(t):
            name = (t.stage_id.name or "").lower() if t.stage_id else ""
            return getattr(t, "is_under_review", False) or name in ("review", "under review")

        def _is_escalated(t):
            name = (t.stage_id.name or "").lower() if t.stage_id else ""
            return getattr(t, "is_escalated", False) or "escalat" in name

        # Each ticket is classified many times below; compute each answer once.
        _is_resolved, _is_closed, _is_rejected, _is_review, _is_escalated, _get_resolver_user = map(
            cache, (_is_resolved, _is_closed, _is_rejected, _is_review, _is_escalated, _get_resolver_user)
        )

        open_tickets = all_tickets.filtered(lambda t: not _is_resolved(t) and not _is_closed(t) and not _is_rejected(t))

        open_count = len(open_tickets)

        # ── 1. List of Case Status ──────────────────────────────────────────
        # Reopen
        reopen_tickets = all_tickets.filtered(
            lambda t: getattr(t, "is_reopened", False)
            or "reopen" in (t.stage_id.name or "").lower()
        )
        reopen_count = len(reopen_tickets)

        # Unassigned (open tickets with no assignee)
        unassigned_tickets = open_tickets.filtered(lambda t: not t.user_id)
        unassigned_count = len(unassigned_tickets)

        # Escalated (active escalated tickets)
        escalated_tickets = all_tickets.filtered(
            lambda t: t.is_escalated and not _is_resolved(t) and not _is_closed(t) and not _is_rejected(t)
        )

        # Review (Audit stage)
        review_tickets = all_tickets.filtered(_is_review)
        review_count = len(review_tickets)

        # Resolved (Resolved / Done stage) & Reviewed (Audit completed by Back-line)
        filter_uid = int(effective_user_id) if (effective_user_id and int(effective_user_id) > 0) else 0
        if filter_uid:
            # When scoped to an individual user: Backline auditors get ONLY reviewed credit for
            # audited frontline tickets; Frontline resolvers keep the resolved credit.
            def _is_resolved_for_uid(t):
                if not _is_resolved(t):
                    return False
                resolver = _get_resolver_user(t)
                if t.reviewed_by_id and t.reviewed_by_id.id == filter_uid and (not resolver or resolver.id != filter_uid):
                    return False
                return bool(resolver and resolver.id == filter_uid)

            resolved_tickets = all_tickets.filtered(_is_resolved_for_uid)
            reviewed_tickets = all_tickets.filtered(lambda t: bool(t.reviewed_by_id) and t.reviewed_by_id.id == filter_uid)
        elif (active_role == "back_line" or is_back_line):
            # For Contact Center Backline, review/audit & confirm counts ONLY for reviewed!
            # Resolved is counted for frontline, NOT for backline auditors.
            resolved_tickets = all_tickets.filtered(
                lambda t: _is_resolved(t)
                and not bool(t.reviewed_by_id)
                and not (bool(t.review_submitted_by_id) and not t.is_escalated and t.escalation_level <= 1)
            )
            reviewed_tickets = all_tickets.filtered(lambda t: bool(t.reviewed_by_id))
        else:
            resolved_tickets = all_tickets.filtered(_is_resolved)
            reviewed_tickets = all_tickets.filtered(lambda t: bool(t.reviewed_by_id))

        resolved_count = len(resolved_tickets)

        # Closed (Terminal Closed stage)
        closed_tickets = all_tickets.filtered(_is_closed)
        closed_count = len(closed_tickets)

        # Rejected / Cancelled
        rejected_tickets = all_tickets.filtered(_is_rejected)
        rejected_count = len(rejected_tickets)

        reviewed_count = len(reviewed_tickets)

        # For Contact Center Frontline ONLY (when not scoped to a single individual user):
        # Approved audited tickets are fully resolved for frontline.
        # (For Contact Center Backline and individual filters, reviewed and resolved remain separate).
        if not filter_uid and (is_front_line or is_cc_fl_pure or active_role == "front_line"):
            approved_reviewed_count = len(
                reviewed_tickets.filtered(lambda t: not getattr(t, "review_decision", False) or t.review_decision == "approved")
            )
            if resolved_count < approved_reviewed_count:
                resolved_count = approved_reviewed_count
            elif reviewed_count < resolved_count:
                reviewed_count = resolved_count

        # ── Headline buckets (mutually exclusive) ───────────────────────────
        # Total = New + In Progress + Escalated + Resolved + Closed.
        # Each ticket sits in one bucket only, in this order:
        #   Resolved -> Resolved, Closed -> Closed, Escalated -> Escalated,
        #   New stage -> New, any other open ticket -> In Progress
        #   (the Review stage counts as In Progress).
        # Rejected / Cancelled tickets sit outside these five buckets.
        # The same domains go to the dashboard, so a badge count always equals
        # the number of tickets in the list that opens from it.
        resolved_names = ["Done", "Resolved", "Solved", "Resolve"]
        rejected_dom = (
            fields.Domain("is_rejected", "=", True)
            | fields.Domain("stage_id.name", "in", ["Rejected", "Cancelled", "Cancel", "Reject"])
        )
        resolved_dom = fields.Domain("stage_id.name", "in", resolved_names)
        if (is_front_line or is_cc_fl_pure or active_role == "front_line"):
            # For frontline, an approved back-line audit also counts as resolved.
            resolved_dom = resolved_dom | fields.Domain("is_audit_approved", "=", True) | (
                fields.Domain("reviewed_by_id", "!=", False)
                & fields.Domain("review_decision", "in", [False, "approved"])
            )
        elif (active_role == "back_line" or is_back_line):
            # For back-line, audited frontline tickets count as reviewed, not resolved;
            # escalated tickets or non-audit resolutions resolved by Backline count as resolved.
            resolved_dom = (
                resolved_dom
                & (
                    (
                        fields.Domain("is_escalated", "=", True)
                        & fields.Domain("resolved_by_id", "!=", False)
                        & (fields.Domain("reviewed_by_id", "=", False) | fields.Domain("resolved_by_id", "=", user.id))
                    )
                    | (
                        fields.Domain("reviewed_by_id", "=", False)
                        & ~(
                            fields.Domain("review_submitted_by_id", "!=", False)
                            & fields.Domain("is_escalated", "=", False)
                            & fields.Domain("escalation_level", "<=", 1)
                        )
                    )
                )
            )
        if filter_uid:
            # In individual user scope, count resolved ONLY for the actual resolver,
            # never for a reviewer (reviewed_by_id) who confirmed another agent's resolution.
            uid_resolved_owner_dom = (
                fields.Domain("resolved_by_id", "=", filter_uid)
                | (
                    fields.Domain("resolved_by_id", "=", False)
                    & fields.Domain("review_submitted_by_id", "=", filter_uid)
                    & fields.Domain("reviewed_by_id", "!=", filter_uid)
                )
                | (
                    fields.Domain("resolved_by_id", "=", False)
                    & fields.Domain("review_submitted_by_id", "=", False)
                    & fields.Domain("reviewed_by_id", "!=", filter_uid)
                )
            )
            resolved_dom = resolved_dom & uid_resolved_owner_dom
        closed_dom = (
            fields.Domain("stage_id.closed", "=", True)
            | fields.Domain("stage_id.name", "in", ["Closed", "Close"])
        ) & ~resolved_dom & ~rejected_dom
        escalated_dom = (
            fields.Domain("is_escalated", "=", True) & ~resolved_dom & ~closed_dom & ~rejected_dom
        )
        open_dom = ~resolved_dom & ~closed_dom & ~rejected_dom & ~escalated_dom
        new_dom = open_dom & fields.Domain("stage_id.name", "=", "New")
        in_progress_dom = open_dom & ~new_dom

        stage_resolved_dom = fields.Domain("stage_id.name", "in", resolved_names)
        stage_closed_dom = (
            fields.Domain("stage_id.closed", "=", True)
            | fields.Domain("stage_id.name", "in", ["Closed", "Close"])
        )
        active_open_dom = ~stage_resolved_dom & ~stage_closed_dom & ~rejected_dom

        drill_domains = {
            "total": ~rejected_dom,
            "new": new_dom,
            "in_progress": in_progress_dom,
            "escalated": escalated_dom,
            "resolved": resolved_dom,
            "closed": closed_dom,
        }
        drill_domains = {key: list(d) for key, d in drill_domains.items()}

        # Compute headline bucket counts in memory directly from the already-fetched
        # `all_tickets` recordset instead of issuing 6 extra full-domain search_count SQL queries.
        stage_info = {
            s.id: (s.name or "", bool(s.closed))
            for s in all_tickets.mapped("stage_id")
        }
        resolved_name_set = set(resolved_names)
        rejected_name_set = {"Rejected", "Cancelled", "Cancel", "Reject"}
        closed_name_set = {"Closed", "Close"}
        is_fl_bucket = bool(is_front_line or is_cc_fl_pure or active_role == "front_line")
        is_bl_bucket = (not is_fl_bucket) and bool(active_role == "back_line" or is_back_line)
        c_new = c_ip = c_esc = c_res = c_clo = 0
        for t in all_tickets:
            st_name, st_closed = stage_info.get(t.stage_id.id, ("", False))
            if t.is_rejected or st_name in rejected_name_set:
                continue
            rev_id = t.reviewed_by_id.id
            res_by_id = t.resolved_by_id.id
            rev_sub_id = t.review_submitted_by_id.id
            t_esc_flag = bool(t.is_escalated)

            is_res = st_name in resolved_name_set
            if is_fl_bucket:
                if not is_res:
                    is_res = bool(t.is_audit_approved) or (
                        bool(rev_id) and (not t.review_decision or t.review_decision == "approved")
                    )
            elif is_bl_bucket and is_res:
                is_res = (
                    (t_esc_flag and bool(res_by_id) and (not rev_id or res_by_id == user.id))
                    or (
                        not rev_id
                        and not (
                            bool(rev_sub_id)
                            and not t_esc_flag
                            and (t.escalation_level or 0) <= 1
                        )
                    )
                )
            if is_res and filter_uid:
                is_res = (
                    res_by_id == filter_uid
                    or (not res_by_id and rev_sub_id == filter_uid and rev_id != filter_uid)
                    or (not res_by_id and not rev_sub_id and rev_id != filter_uid)
                )

            if is_res:
                c_res += 1
            elif st_closed or st_name in closed_name_set:
                c_clo += 1
            elif t_esc_flag:
                c_esc += 1
            elif st_name == "New":
                c_new += 1
            else:
                c_ip += 1

        counts = {
            "new": c_new,
            "in_progress": c_ip,
            "escalated": c_esc,
            "resolved": c_res,
            "closed": c_clo,
            "total": c_new + c_ip + c_esc + c_res + c_clo,
        }

        reopen_dom = fields.Domain("is_reopened", "=", True) | fields.Domain("stage_id.name", "ilike", "reopen")
        review_dom = fields.Domain("is_under_review", "=", True) | fields.Domain("stage_id.name", "in", ["Review", "Under Review"])
        reviewed_dom = fields.Domain("reviewed_by_id", "=", filter_uid) if filter_uid else fields.Domain("reviewed_by_id", "!=", False)

        now_drill_str = fields.Datetime.to_string(fields.Datetime.now())
        breached_dom = (
            fields.Domain("sla_status", "=", "failed")
            | fields.Domain("ola_status", "=", "failed")
            | (
                fields.Domain("closed", "=", False)
                & fields.Domain("stage_id.closed", "=", False)
                & (fields.Domain("sla_deadline", "<", now_drill_str) | fields.Domain("ola_deadline", "<", now_drill_str))
            )
        )
        drill_domains.update({
            "reopen": list(reopen_dom),
            "unassigned": list(active_open_dom & fields.Domain("user_id", "=", False)),
            "review": list(review_dom),
            "reviewed": list(reviewed_dom),
            "rejected": list(rejected_dom),
            "urgent": list(active_open_dom & fields.Domain("priority", "in", ["2", "3"])),
            "very_high": list(active_open_dom & fields.Domain("priority", "=", "3")),
            "high": list(active_open_dom & fields.Domain("priority", "=", "2")),
            "urgent_unassigned": list(active_open_dom & fields.Domain("priority", "in", ["2", "3"]) & fields.Domain("user_id", "=", False)),
            "sla_failed": list(breached_dom),
            "sla_open_breached": list(breached_dom & fields.Domain("stage_id.closed", "=", False)),
            "sla_critical_breached": list(breached_dom & fields.Domain("priority", "in", ["2", "3"])),
            "sla_unassigned_breached": list(breached_dom & fields.Domain("user_id", "=", False)),
        })

        new_count = counts["new"]
        in_progress_count = counts["in_progress"]
        escalated_count = counts["escalated"]
        resolved_count = counts["resolved"]
        closed_count = counts["closed"]
        total_count = new_count + in_progress_count + escalated_count + resolved_count + closed_count

        case_status_kpi = {
            "total": total_count,
            "reopen": reopen_count,
            "unassigned": unassigned_count,
            "escalated": escalated_count,
            "in_progress": in_progress_count,
            "review": review_count,
            "reviewed": reviewed_count,
            "new": new_count,
            "resolved": resolved_count,
            "closed": closed_count,
            "rejected": rejected_count,
        }

        # Status Donut Chart data
        status_chart_labels = ["New", "In Progress", "Review", "Escalated", "Resolved", "Closed", "Reopen", "Rejected"]
        status_chart_data = [new_count, in_progress_count, review_count, escalated_count, resolved_count, closed_count, reopen_count, rejected_count]
        status_chart_colors = ["#1877F2", "#17A2B8", "#FD7E14", "#DC3545", "#425727", "#541718", "#726732", "#6C757D"]

        case_status_data = {
            "labels": status_chart_labels,
            "data": status_chart_data,
            "colors": status_chart_colors,
        }

        _step("status_counts")
        # ── 2. Case Handling by Channel (single pass) ─────────────────────────
        channel_phone = 0
        channel_telegram = 0
        channel_whatsapp = 0
        channel_facebook = 0
        channel_email = 0
        channel_webportal = 0
        channel_chatbot = 0
        channel_sms = 0
        channel_instagram = 0
        channel_other = 0
        for t in all_tickets:
            ch = t.channel_type
            if ch == "phone":
                channel_phone += 1
            elif ch == "telegram":
                channel_telegram += 1
            elif ch == "whatsapp":
                channel_whatsapp += 1
            elif ch == "facebook":
                channel_facebook += 1
            elif ch == "email":
                channel_email += 1
            elif ch == "web_portal":
                channel_webportal += 1
            elif ch in ("chatbot", "tidio_chat"):
                channel_chatbot += 1
            elif ch == "sms":
                channel_sms += 1
            elif ch == "instagram":
                channel_instagram += 1
            elif ch in ("other", "api", "mobile_banking", "branch_walkin"):
                channel_other += 1

        channel_metrics = {

            "phone": channel_phone,

            "telegram": channel_telegram,

            "whatsapp": channel_whatsapp,

            "instagram": channel_instagram,

            "facebook": channel_facebook,

            "email": channel_email,

            "webportal": channel_webportal,

            "chatbot": channel_chatbot,

            "sms": channel_sms,

            "other": channel_other,

        }

        # Front & Back Office Channel list (Matching Omnichannel inflow design)

        front_back_channels = [

            {"code": "telegram", "label": "Telegram", "count": channel_telegram, "icon": "fa-paper-plane", "color": "#0088cc", "sub": "Bot & Direct Chat", "bg": "rgba(0, 136, 204, 0.1)"},

            {"code": "whatsapp", "label": "WhatsApp", "count": channel_whatsapp, "icon": "fa-whatsapp", "color": "#25D366", "sub": "Customer Care Chat", "bg": "rgba(37, 211, 102, 0.1)"},

            {"code": "instagram", "label": "Instagram", "count": channel_instagram, "icon": "fa-instagram", "color": "#E1306C", "sub": "Direct & Comments", "bg": "rgba(225, 48, 108, 0.1)"},

            {"code": "facebook", "label": "Facebook", "count": channel_facebook, "icon": "fa-facebook-square", "color": "#1877F2", "sub": "Messenger & Official Page", "bg": "rgba(24, 119, 242, 0.1)"},

            {"code": "chatbot", "label": "Chatbot / Live Chat", "count": channel_chatbot, "icon": "fa-comments", "color": "#726732", "sub": "Website Virtual Assistant", "bg": "rgba(114, 103, 50, 0.1)"},

            {"code": "web_portal", "label": "Web Portal", "count": channel_webportal, "icon": "fa-globe", "color": "#425727", "sub": "Online Customer Service", "bg": "rgba(66, 87, 39, 0.1)"},

            {"code": "phone", "label": "Phone", "count": channel_phone, "icon": "fa-phone", "color": "#541718", "sub": "Inbound Hotline & IVR", "bg": "rgba(84, 23, 24, 0.1)"},

            {"code": "email", "label": "Email", "count": channel_email, "icon": "fa-envelope", "color": "#D44638", "sub": "Official Support Inquiries", "bg": "rgba(212, 70, 56, 0.1)"},

        ]

        # Manager Channel list (Omnichannel inflow view)

        manager_channels = [

            {"code": "telegram", "label": "Telegram", "count": channel_telegram, "icon": "fa-paper-plane", "color": "#0088cc", "sub": "Bot & Direct Chat", "bg": "rgba(0, 136, 204, 0.1)"},

            {"code": "whatsapp", "label": "WhatsApp", "count": channel_whatsapp, "icon": "fa-whatsapp", "color": "#25D366", "sub": "Customer Care Chat", "bg": "rgba(37, 211, 102, 0.1)"},

            {"code": "instagram", "label": "Instagram", "count": channel_instagram, "icon": "fa-instagram", "color": "#E1306C", "sub": "Direct & Comments", "bg": "rgba(225, 48, 108, 0.1)"},

            {"code": "facebook", "label": "Facebook", "count": channel_facebook, "icon": "fa-facebook-square", "color": "#1877F2", "sub": "Messenger & Official Page", "bg": "rgba(24, 119, 242, 0.1)"},

            {"code": "chatbot", "label": "Chatbot / Live Chat", "count": channel_chatbot, "icon": "fa-comments", "color": "#726732", "sub": "Website Virtual Assistant", "bg": "rgba(114, 103, 50, 0.1)"},

            {"code": "web_portal", "label": "Web Portal", "count": channel_webportal, "icon": "fa-globe", "color": "#425727", "sub": "Online Customer Service", "bg": "rgba(66, 87, 39, 0.1)"},

            {"code": "phone", "label": "Phone", "count": channel_phone, "icon": "fa-phone", "color": "#541718", "sub": "Inbound Hotline & IVR", "bg": "rgba(84, 23, 24, 0.1)"},

            {"code": "sms", "label": "SMS", "count": channel_sms, "icon": "fa-commenting-o", "color": "#C17540", "sub": "SMS Banking Alerts", "bg": "rgba(193, 117, 64, 0.1)"},

            {"code": "other", "label": "Other Channels", "count": channel_other, "icon": "fa-ellipsis-h", "color": "#6C757D", "sub": "Branch Walk-in & CBS/API", "bg": "rgba(108, 117, 125, 0.1)"},

        ]

        # ── 3. Critical / Urgent (single pass) ─────────────────────────────────
        urgent_tickets = open_tickets.filtered(lambda t: t.priority in ("2", "3"))
        urgent_count = len(urgent_tickets)
        very_high_count = 0
        high_count = 0
        urgent_unassigned_count = 0
        for ut in urgent_tickets:
            if ut.priority == "3":
                very_high_count += 1
            elif ut.priority == "2":
                high_count += 1
            if not ut.user_id:
                urgent_unassigned_count += 1

        critical_urgent_list = []

        for t in urgent_tickets.sorted(key=lambda t: (t.priority, t.create_date), reverse=True)[:6]:

            critical_urgent_list.append({

                "id": t.id,

                "number": t.number,

                "name": t.name,

                "partner_name": t.customer_name or t.partner_name or (t.partner_id.name if t.partner_id else "Guest Client"),

                "priority": t.priority,

                "priority_label": "Very High" if t.priority == "3" else "High",

                "stage_name": t.stage_id.name if t.stage_id else "Open",

                "channel_type": t.channel_type or "phone",

                "assigned_user": t.user_id.name if t.user_id else "Unassigned",

                "create_date": t.create_date.strftime("%d %b %H:%M") if t.create_date else "",

                "sla_status": t.sla_status or "in_progress",

            })

        # ── 4. Top 4 Case Handling ────────────────────────────────────────────

        case_groups = {}

        for t in all_tickets:

            c_name = (

                (t.service_sub_category_id.name if t.service_sub_category_id else False)

                or (t.operation_id.name if t.operation_id else False)

                or (t.service_id.name if t.service_id else False)

                or (t.category_id.name if t.category_id else False)

                or (t.name[:35] if t.name else False)

            )

            if not c_name:

                c_name = "General Banking Support"

            if c_name not in case_groups:

                case_groups[c_name] = {"total": 0, "solved": 0, "in_progress": 0, "escalated": 0}

            case_groups[c_name]["total"] += 1

            if _is_resolved(t) or _is_closed(t):
                case_groups[c_name]["solved"] += 1
            elif t.is_escalated:
                case_groups[c_name]["escalated"] += 1
            else:
                case_groups[c_name]["in_progress"] += 1

        sorted_cases = sorted(case_groups.items(), key=lambda x: x[1]["total"], reverse=True)

        top_cases = list(sorted_cases[:4])

        top_cases_data = {

            "labels": [c[0] for c in top_cases[:4]],

            "series_total": [c[1]["total"] for c in top_cases[:4]],

            "series_solved": [c[1]["solved"] for c in top_cases[:4]],

            "series_in_progress": [c[1]["in_progress"] for c in top_cases[:4]],

            "series_escalated": [c[1]["escalated"] for c in top_cases[:4]],

            "cases_list": [

                {

                    "name": c[0],

                    "total": c[1]["total"],

                    "solved": c[1]["solved"],

                    "in_progress": c[1]["in_progress"],

                    "escalated": c[1]["escalated"],

                }

                for c in top_cases[:4]

            ],

        }

        # ── 5. Case Resolution (1st Line, 2nd Line, Pending) ──────────────────

        def _was_ticket_escalated(t):
            return bool(
                t.escalation_level > 1
                or t.is_escalated
                or t.escalated_to_team_id
                or t.escalation_date
                or getattr(t, "is_level_3_escalated", False)
                or getattr(t, "is_ceo_escalated", False)
                or (
                    t.original_operating_unit_id
                    and t.operating_unit_id
                    and t.original_operating_unit_id.id != t.operating_unit_id.id
                )
            )

        l1_tickets = all_tickets.filtered(lambda t: not _was_ticket_escalated(t))

        l2_tickets = all_tickets.filtered(_was_ticket_escalated)

        l1_resolved = len(l1_tickets.filtered(lambda t: _is_resolved(t) or _is_closed(t)))
        l1_total = len(l1_tickets)
        l2_resolved = len(l2_tickets.filtered(lambda t: _is_resolved(t) or _is_closed(t)))
        l2_total = len(l2_tickets)
        pending_res_cnt = len(open_tickets)

        case_resolution_data = {

            "labels": ["First line resolution", "Second line Resolution", "Pending"],

            "series_total": [l1_total, l2_total, 0],

            "series_resolved": [l1_resolved, l2_resolved, 0],

            "series_pending": [0, 0, pending_res_cnt],

            "l1_resolved": l1_resolved,

            "l1_total": l1_total,

            "l2_resolved": l2_resolved,

            "l2_total": l2_total,

            "pending_count": pending_res_cnt,

        }

        # ── 6. Case Handling by Work Unit (Sub-Service Provider / OU) ─────────
        EmpPub = self.env["hr.employee.public"].sudo()
        ssp_id_set = {t.sub_service_provider_coach_id.id for t in all_tickets if getattr(t, "sub_service_provider_coach_id", False)}
        ssp_id_set.update(t.service_sub_service_provider_id.id for t in all_tickets if getattr(t, "service_sub_service_provider_id", False))
        ssp_ids = sorted(ssp_id_set)
        ssp_pos_map = EmpPub.browse(ssp_ids).exists()._get_sub_service_provider_position_map() if ssp_ids else {}

        work_unit_map = {}

        if grouping_mode == "my_team":
            division_names = {coach_id: label for coach_id, _ou_id, label, _name in my_team_division_entries}
            selected_coach_ids = set(division_names)
            if team_id and int(team_id) < 0:
                selected_coach_ids &= {-int(team_id)}
            for coach_id in sorted(selected_coach_ids):
                label = division_names[coach_id]
                ou_id = next(
                    (row_ou_id for row_coach_id, row_ou_id, _row_label, _name in my_team_division_entries if row_coach_id == coach_id),
                    0,
                )
                work_unit_map[f"ssp:{coach_id}"] = {
                    "name": label, "coach_id": coach_id, "ou_id": ou_id,
                    "ids": [], "total": 0, "open": 0, "solved": 0,
                }
            shown_ous = my_team_ous.filtered(
                lambda ou: (not team_id or int(team_id) > 0 and ou.id == int(team_id))
            )
            for ou in shown_ous:
                work_unit_map[f"ou:{ou.id}"] = {"name": ou.name, "coach_id": 0, "ou_id": ou.id, "ids": [], "total": 0, "open": 0, "solved": 0}
            for t in all_tickets:
                ssp = (
                    t.sub_service_provider_coach_id
                    or t.service_sub_service_provider_id
                    or (t.service_id.sub_service_provider_id if t.service_id else False)
                    or (t.service_sub_category_id.sub_service_provider_id if t.service_sub_category_id else False)
                )
                if ssp and ssp.id in selected_coach_ids:
                    row = work_unit_map.get(f"ssp:{ssp.id}")
                else:
                    t_ou = t.sudo().operating_unit_id or t.sudo().team_id.operating_unit_id
                    row = work_unit_map.get(f"ou:{t_ou.id}") if t_ou else None
                if row is None:
                    continue
                row["ids"].append(t.id)
                row["total"] += 1
                row["solved" if _is_resolved(t) or _is_closed(t) else "open"] += 1
        elif is_subordinate_scoped and subordinate_ou_ids and not coach_scoped:
            sub_ous = self.env["operating.unit"].sudo().browse(list(subordinate_ou_ids))
            for ou in sub_ous:
                ou_key = f"ou:{ou.id}"
                work_unit_map[ou_key] = {"name": ou.name, "coach_id": 0, "ou_id": ou.id, "ids": [], "total": 0, "open": 0, "solved": 0}

            for t in all_tickets:
                ssp = getattr(t, "sub_service_provider_coach_id", False)
                t_ou = t.operating_unit_id or t.parent_operating_unit_id or t.directorate_operating_unit_id
                if ssp:
                    wu_key = f"ssp:{ssp.id}"
                    wu_name = ssp_pos_map.get(ssp.id) or ssp.name
                    coach_id = ssp.id
                    ou_id = t_ou.id if t_ou else 0
                elif t_ou and t_ou.id in subordinate_ou_ids:
                    wu_key = f"ou:{t_ou.id}"
                    wu_name = t_ou.name
                    coach_id = 0
                    ou_id = t_ou.id
                else:
                    continue
                if wu_key not in work_unit_map:
                    work_unit_map[wu_key] = {"name": wu_name, "coach_id": coach_id, "ou_id": ou_id, "ids": [], "total": 0, "open": 0, "solved": 0}
                work_unit_map[wu_key]["ids"].append(t.id)
                work_unit_map[wu_key]["total"] += 1
                if _is_resolved(t) or _is_closed(t):
                    work_unit_map[wu_key]["solved"] += 1
                else:
                    work_unit_map[wu_key]["open"] += 1
        else:
            for t in all_tickets:
                ssp = getattr(t, "sub_service_provider_coach_id", False)
                t_ou = (
                    (t.operating_unit_id if hasattr(t, "operating_unit_id") and t.operating_unit_id else False)
                    or (t.parent_operating_unit_id if hasattr(t, "parent_operating_unit_id") and t.parent_operating_unit_id else False)
                    or (t.directorate_operating_unit_id if hasattr(t, "directorate_operating_unit_id") and t.directorate_operating_unit_id else False)
                )
                if ssp:
                    wu_key = f"ssp:{ssp.id}"
                    wu_name = ssp_pos_map.get(ssp.id) or ssp.name
                    coach_id = ssp.id
                    ou_id = t_ou.id if t_ou else 0
                elif t_ou:
                    wu_key = f"ou:{t_ou.id}"
                    wu_name = t_ou.name
                    coach_id = 0
                    ou_id = t_ou.id
                else:
                    wu_key = "ou:default_cc"
                    wu_name = "Contact center and digital customer acquisition"
                    coach_id = 0
                    ou_id = 0

                if wu_key not in work_unit_map:
                    work_unit_map[wu_key] = {"name": wu_name, "coach_id": coach_id, "ou_id": ou_id, "ids": [], "total": 0, "open": 0, "solved": 0}
                work_unit_map[wu_key]["ids"].append(t.id)
                work_unit_map[wu_key]["total"] += 1
                if _is_resolved(t) or _is_closed(t):
                    work_unit_map[wu_key]["solved"] += 1
                else:
                    work_unit_map[wu_key]["open"] += 1

        sorted_work_units = sorted(work_unit_map.items(), key=lambda x: x[1]["total"], reverse=True)

        work_units_list = []

        sub_total_cases = sum(wu[1]["total"] for wu in sorted_work_units) or total_count

        for wu_key, wu_stat in sorted_work_units:

            pct = round((wu_stat["total"] / sub_total_cases * 100), 1) if sub_total_cases else 0

            wu_ids = wu_stat.get("ids") or []
            wu_domain = [["id", "in", wu_ids[:5000]]] if wu_ids else [["id", "=", 0]]

            work_units_list.append({

                "key": wu_key,

                "name": wu_stat["name"],

                "coach_id": wu_stat["coach_id"],

                "ou_id": wu_stat["ou_id"],

                "domain": wu_domain,

                "total": wu_stat["total"],

                "open": wu_stat["open"],

                "solved": wu_stat["solved"],

                "percentage": pct,

            })

        work_unit_data = {

            "labels": [wu["name"] for wu in work_units_list[:5]],

            "series_total": [wu["total"] for wu in work_units_list[:5]],

            "series_open": [wu["open"] for wu in work_units_list[:5]],

            "series_solved": [wu["solved"] for wu in work_units_list[:5]],

            "units_list": work_units_list,

        }

        _step("channels_cases_units")
        # ── 7. SLA Breached (By Work Unit & Service Type) ─────────────────────

        now = fields.Datetime.now()

        breached_tickets = all_tickets.filtered(
            lambda t: t.sla_status == "failed"
            or t.ola_status == "failed"
            or (
                not (t.closed or (t.stage_id and t.stage_id.closed))
                and (
                    (t.sla_deadline and t.sla_deadline < now)
                    or (t.ola_deadline and t.ola_deadline < now)
                )
            )
        )

        breached_count = len(breached_tickets)

        open_breached = len(breached_tickets.filtered(lambda t: not (t.stage_id and t.stage_id.closed)))

        critical_breached = len(breached_tickets.filtered(lambda t: t.priority in ("2", "3")))

        unassigned_breached = len(breached_tickets.filtered(lambda t: not t.user_id))

        breached_ou_map = {}

        for t in breached_tickets:
            ssp = getattr(t, "sub_service_provider_coach_id", False)
            if ssp:
                ou_name = ssp_pos_map.get(ssp.id) or ssp.name
            else:
                ou_name = (
                    (t.operating_unit_id.name if hasattr(t, "operating_unit_id") and t.operating_unit_id else False)
                    or (t.parent_operating_unit_id.name if hasattr(t, "parent_operating_unit_id") and t.parent_operating_unit_id else False)
                    or "Contact center"
                )
            breached_ou_map[ou_name] = breached_ou_map.get(ou_name, 0) + 1

        breached_by_work_unit = [

            {"name": k, "count": v}

            for k, v in sorted(breached_ou_map.items(), key=lambda x: x[1], reverse=True)[:5]

        ]

        breached_srv_map = {}

        for t in breached_tickets:

            s_name = (

                (t.service_id.name if hasattr(t, "service_id") and t.service_id else False)

                or (t.service_family_id.name if hasattr(t, "service_family_id") and t.service_family_id else False)

                or (t.category_id.name if t.category_id else False)

                or "Electronic Banking"

            )

            breached_srv_map[s_name] = breached_srv_map.get(s_name, 0) + 1

        breached_by_service_type = [

            {"name": k, "count": v}

            for k, v in sorted(breached_srv_map.items(), key=lambda x: x[1], reverse=True)[:5]

        ]

        sla_breached_data = {

            "total_breached": breached_count,

            "open_breached": open_breached,

            "critical_breached": critical_breached,

            "unassigned_breached": unassigned_breached,

            "by_work_unit": breached_by_work_unit,

            "by_service_type": breached_by_service_type,

        }

        _step("sla_breaches")
        # ── 8. Agent Performance (List of Agents with Registered Cases) ───────

        agent_perf_map = {}

        for t in all_tickets:

            cc_agent = t.sudo().contact_center_agent_id

            # If ticket was reviewed/audited by backline, the resolution credit belongs strictly to frontline!
            # The backline auditor gets ONLY reviewed credit (never solved).
            def _perf_allows_user(u_rec):
                if not u_rec or u_rec.share or u_rec.id in (1, 2):
                    return False
                if my_team_allowed_user_set is not None:
                    return u_rec.id in my_team_allowed_user_set
                return is_admin or u_rec.id in visible_user_set

            if t.reviewed_by_id and not t.reviewed_by_id.share and t.reviewed_by_id.id not in (1, 2):
                rev_user = t.reviewed_by_id
                if _perf_allows_user(rev_user):
                    if rev_user.id not in agent_perf_map:
                        agent_perf_map[rev_user.id] = {
                            "id": rev_user.id,
                            "name": rev_user.name,
                            "registered": 0,
                            "solved": 0,
                            "in_progress": 0,
                            "escalated": 0,
                            "review": 0,
                            "reviewed": 0,
                        }
                    agent_perf_map[rev_user.id]["reviewed"] += 1

                # Frontline resolver gets the solved / registered credit (never the backline auditor):
                fl_agent = _get_resolver_user(t)
                if fl_agent and fl_agent.id != rev_user.id and _perf_allows_user(fl_agent):
                    if fl_agent.id not in agent_perf_map:
                        agent_perf_map[fl_agent.id] = {
                            "id": fl_agent.id,
                            "name": fl_agent.name,
                            "registered": 0,
                            "solved": 0,
                            "in_progress": 0,
                            "escalated": 0,
                            "review": 0,
                            "reviewed": 0,
                        }
                    agent_perf_map[fl_agent.id]["registered"] += 1
                    if _is_resolved(t) or _is_closed(t):
                        agent_perf_map[fl_agent.id]["solved"] += 1
                    elif _is_escalated(t):
                        agent_perf_map[fl_agent.id]["escalated"] += 1
                    elif _is_review(t):
                        agent_perf_map[fl_agent.id]["review"] += 1
                    else:
                        agent_perf_map[fl_agent.id]["in_progress"] += 1
                continue

            # Case ownership & resolution credit:
            # If resolved or submitted for review by frontline, the frontline agent retains case registration and resolution credit
            if t.review_submitted_by_id and not t.review_submitted_by_id.share and not t.is_escalated and t.escalation_level <= 1:
                agent = t.review_submitted_by_id
            elif t.resolved_by_id and not t.resolved_by_id.share:
                agent = t.resolved_by_id
            elif t.review_submitted_by_id and not t.review_submitted_by_id.share:
                agent = t.review_submitted_by_id
            elif is_front_line and not is_subordinate_scoped and my_team_allowed_user_set is None:
                agent = user
            else:
                agent = t.user_id or (cc_agent.user_id if cc_agent else False) or t.create_uid

            if _perf_allows_user(agent):
                if agent.id not in agent_perf_map:
                    agent_perf_map[agent.id] = {
                        "id": agent.id,
                        "name": agent.name,
                        "registered": 0,
                        "solved": 0,
                        "in_progress": 0,
                        "escalated": 0,
                        "review": 0,
                        "reviewed": 0,
                    }

                agent_perf_map[agent.id]["registered"] += 1

                if _is_resolved(t) or _is_closed(t):
                    agent_perf_map[agent.id]["solved"] += 1
                elif _is_escalated(t):
                    agent_perf_map[agent.id]["escalated"] += 1
                elif _is_review(t):
                    agent_perf_map[agent.id]["review"] += 1
                else:
                    agent_perf_map[agent.id]["in_progress"] += 1

        if my_team_allowed_user_set is not None:
            sub_pool = self.env["res.users"].sudo().browse(sorted(my_team_allowed_user_set)).filtered(
                lambda u: not u.share and u.active and u.id not in (1, 2)
            )
            for u in sub_pool:
                if u.id not in agent_perf_map:
                    agent_perf_map[u.id] = {
                        "id": u.id,
                        "name": u.name,
                        "registered": 0,
                        "solved": 0,
                        "in_progress": 0,
                        "escalated": 0,
                        "review": 0,
                        "reviewed": 0,
                    }
        elif visible_user_ids and not is_admin:
            sub_pool = self.env["res.users"].sudo().browse(visible_user_ids).filtered(
                lambda u: not u.share and u.active and u.id not in (1, 2)
            )
            if user_id and int(user_id) > 0:
                sub_pool = sub_pool.filtered(lambda u: u.id == int(user_id))
            elif user_id and int(user_id) == -1:
                sub_pool = sub_pool.browse()
            for u in sub_pool:
                if u.id not in agent_perf_map:
                    agent_perf_map[u.id] = {
                        "id": u.id,
                        "name": u.name,
                        "registered": 0,
                        "solved": 0,
                        "in_progress": 0,
                        "escalated": 0,
                        "review": 0,
                        "reviewed": 0,
                    }

        if not agent_perf_map and is_front_line and my_team_allowed_user_set is None:
            agent_perf_map[user.id] = {
                "id": user.id,
                "name": user.name,
                "registered": 0,
                "solved": 0,
                "in_progress": 0,
                "escalated": 0,
                "review": 0,
                "reviewed": 0,
            }

        perf_limit = 50 if not is_admin else 15
        if my_team_allowed_user_set is not None:
            perf_limit = None
        agent_performance_list = sorted(
            agent_perf_map.values(),
            key=lambda a: (-(a.get("registered", 0) + a.get("reviewed", 0)), (a.get("name") or "").lower()),
        )[:perf_limit]
        if grouping_mode == "my_team":
            member_map = user._get_my_team_member_map()
            division_names = {ou.id: ou.name for ou in my_team_ous}
            division_names.update({-coach_id: label for coach_id, _ou_id, label, _name in my_team_division_entries})
            for row in agent_performance_list:
                row["division_id"] = member_map.get(row["id"], 0)
                row["division_name"] = division_names.get(row["division_id"], "")
            # stable sort: keeps the volume order inside each division
            agent_performance_list.sort(key=lambda row: row["division_name"].lower())

        # ── 8.1. Team Members Today Activities (Main Branch / Selected Team) ──

        team_agent_activities = False

        target_team = False

        # CC Team Leader views coached users individually (not grouped by team); CC Director views both individually & by team
        if team_id and not (is_contact_center_tl and not is_contact_center_director and not is_admin):

            try:

                if grouping_mode == "my_team":
                    target_team = my_team_recs.filtered(lambda t: t.operating_unit_id.id == int(team_id))[:1]
                else:
                    target_team = self.browse(int(team_id)).exists()

            except Exception:

                target_team = False

        if target_team:

            start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)

            end_today = now.replace(hour=23, minute=59, second=59, microsecond=999999)

            today_date = fields.Date.today()

            team_users = target_team.user_ids.filtered(lambda u: not u.share and u.active)

            if target_team.operating_unit_id:

                ou_id = target_team.operating_unit_id.id

                User = self.env["res.users"].sudo()

                ou_users = User.browse()

                user_doms = []

                if "default_operating_unit_id" in User._fields and User._fields["default_operating_unit_id"].store:
                    user_doms.append(("default_operating_unit_id", "=", ou_id))
                if "assigned_operating_unit_ids" in User._fields and User._fields["assigned_operating_unit_ids"].store:
                    user_doms.append(("assigned_operating_unit_ids", "in", [ou_id]))
                if user_doms:
                    or_dom = ["|"] * (len(user_doms) - 1) + user_doms if len(user_doms) > 1 else user_doms
                    ou_users = User.search([("active", "=", True), ("share", "=", False)] + or_dom)

                emp_users = self.env["hr.employee"].sudo().search([

                    ("default_operating_unit_id", "=", target_team.operating_unit_id.id),

                    ("user_id", "!=", False),

                    ("user_id.active", "=", True),

                    ("user_id.share", "=", False),

                ]).mapped("user_id")

                team_users = (team_users | ou_users | emp_users).filtered(lambda u: not u.share and u.active)

            if target_team.user_id:

                team_users |= target_team.user_id

            if my_team_allowed_user_set is not None:
                team_users = team_users.filtered(lambda u: u.id in my_team_allowed_user_set)
            elif not is_admin:
                team_users = team_users.filtered(lambda u: u.id in visible_user_set)

            agent_list = []
            ticket_model_act = self.env["helpdesk.ticket"]
            activity_model_sudo = self.env["mail.activity"].sudo()

            def _scoped_search(extra):
                if my_team_allowed_user_set is None:
                    return ticket_model_act.search(extra)
                return ticket_model_act.search(scope_domain + extra)

            sorted_agents = team_users.sorted(key=lambda u: u.name or "")
            agent_ids = sorted_agents.ids

            created_by_uid = {}
            assigned_open_by_uid = {}
            resolved_by_uid = {}
            reviewed_by_uid = {}
            updated_by_uid = {}
            acts_by_uid = {}
            act_tickets_map = {}

            if agent_ids:
                agent_id_set = set(agent_ids)
                for t in _scoped_search([
                    ("create_uid", "in", agent_ids),
                    ("create_date", ">=", start_today),
                    ("create_date", "<=", end_today),
                ]):
                    created_by_uid.setdefault(t.create_uid.id, []).append(t)

                for t in _scoped_search([
                    ("user_id", "in", agent_ids),
                    ("stage_id.closed", "=", False),
                    ("stage_id.name", "not in", ["Resolved", "Resolve", "Done", "Solved", "Closed", "Rejected", "Cancelled"]),
                ]):
                    assigned_open_by_uid.setdefault(t.user_id.id, []).append(t)

                for t in _scoped_search([
                    "|", "|",
                    ("user_id", "in", agent_ids),
                    ("resolved_by_id", "in", agent_ids),
                    ("review_submitted_by_id", "in", agent_ids),
                    "|",
                    ("stage_id.closed", "=", True),
                    ("stage_id.name", "in", ["Resolved", "Resolve", "Done", "Solved", "Closed"]),
                    "|",
                    ("closed_date", ">=", start_today),
                    "&",
                    ("closed_date", "=", False),
                    ("write_date", ">=", start_today),
                ]):
                    resolver = _get_resolver_user(t)
                    if resolver and resolver.id in agent_id_set and (not t.reviewed_by_id or resolver.id != t.reviewed_by_id.id):
                        bucket = resolved_by_uid.setdefault(resolver.id, [])
                        if not any(existing.id == t.id for existing in bucket):
                            bucket.append(t)

                for t in _scoped_search([
                    ("reviewed_by_id", "in", agent_ids),
                    "|",
                    ("reviewed_at", ">=", start_today),
                    "&",
                    ("reviewed_at", "=", False),
                    ("write_date", ">=", start_today),
                ]):
                    if t.reviewed_by_id and t.reviewed_by_id.id in agent_id_set:
                        bucket = reviewed_by_uid.setdefault(t.reviewed_by_id.id, [])
                        if not any(existing.id == t.id for existing in bucket):
                            bucket.append(t)
                for t in _scoped_search([
                    "|",
                    ("user_id", "in", agent_ids),
                    ("write_uid", "in", agent_ids),
                    ("write_date", ">=", start_today),
                    ("write_date", "<=", end_today),
                ]):
                    for uid in (t.user_id.id, t.write_uid.id):
                        if uid in agent_id_set:
                            bucket = updated_by_uid.setdefault(uid, [])
                            if len(bucket) < 10 and (not bucket or bucket[-1].id != t.id):
                                bucket.append(t)

                all_acts = activity_model_sudo.search([
                    ("res_model", "=", "helpdesk.ticket"),
                    ("user_id", "in", agent_ids),
                    "|",
                    ("date_deadline", "=", today_date),
                    ("create_date", ">=", start_today),
                ])
                act_res_ids = []
                if my_team_allowed_user_set is not None:
                    in_scope = set(_scoped_search([("id", "in", all_acts.mapped("res_id"))]).ids)
                    all_acts = all_acts.filtered(lambda a: a.res_id in in_scope)
                for act in all_acts:
                    bucket = acts_by_uid.setdefault(act.user_id.id, [])
                    if len(bucket) < 10:
                        bucket.append(act)
                        if act.res_id:
                            act_res_ids.append(act.res_id)
                if act_res_ids:
                    for tr in _scoped_search([("id", "in", list(dict.fromkeys(act_res_ids)))]):
                        act_tickets_map[tr.id] = tr

            role_map = {
                "contact_center": _("Contact Center Agent"),
                "contact_center_front_line": _("Contact Center Front Line"),
                "contact_center_back_line": _("Contact Center Backline"),
                "contact_center_team_leader": _("Contact Center Team Leader"),
                "contact_center_director": _("Contact Center Director"),
                "front_line": _("Front line (Team) / Specialist"),
                "frontend": _("Frontline Agent"),
                "support": _("Customer Care Agent"),
                "back_line": _("Back line (Team) / Senior Specialist"),
                "backend": _("Back Office Specialist"),
                "team_leader": _("Team Leader / Supervisor"),
                "supervisor": _("Supervisor"),
                "manager": _("Manager"),
                "directorate": _("Directorate Director"),
                "director": _("Director"),
                "deputy_chief": _("Deputy Chief"),
                "chief": _("Chief Officer"),
                "ceo": _("CEO"),
                "admin": _("Helpdesk Administrator"),
            }

            for agent in sorted_agents:
                created_today_tickets = ticket_model_act.browse([t.id for t in created_by_uid.get(agent.id, ())])
                assigned_open_tickets = ticket_model_act.browse([t.id for t in assigned_open_by_uid.get(agent.id, ())])
                resolved_today_tickets = ticket_model_act.browse([t.id for t in resolved_by_uid.get(agent.id, ())])
                reviewed_today_tickets = ticket_model_act.browse([t.id for t in reviewed_by_uid.get(agent.id, ())])
                updated_today_tickets = ticket_model_act.browse([t.id for t in updated_by_uid.get(agent.id, ())])
                mail_acts = acts_by_uid.get(agent.id, [])

                activities_feed = []
                seen_ticket_ids = set()

                for t in resolved_today_tickets:
                    activities_feed.append({
                        "ticket_id": t.id,
                        "ticket_number": t.number or f"#{t.id}",
                        "ticket_name": t.name or "Support Ticket",
                        "action_type": "resolved",
                        "action_label": "Resolved",
                        "badge_class": "badge-resolved",
                        "time": (t.closed_date or t.last_stage_update or t.write_date).strftime("%H:%M") if (t.closed_date or t.last_stage_update or t.write_date) else "",
                        "stage": t.stage_id.name or "Resolved",
                    })
                    seen_ticket_ids.add(t.id)

                for t in reviewed_today_tickets:
                    if t.id not in seen_ticket_ids:
                        activities_feed.append({
                            "ticket_id": t.id,
                            "ticket_number": t.number or f"#{t.id}",
                            "ticket_name": t.name or "Support Ticket",
                            "action_type": "reviewed",
                            "action_label": "Reviewed",
                            "badge_class": "badge-reviewed",
                            "time": (t.reviewed_at or t.write_date).strftime("%H:%M") if (t.reviewed_at or t.write_date) else "",
                            "stage": t.stage_id.name or "Reviewed",
                        })
                        seen_ticket_ids.add(t.id)

                for t in created_today_tickets:
                    if t.id not in seen_ticket_ids:
                        activities_feed.append({
                            "ticket_id": t.id,
                            "ticket_number": t.number or f"#{t.id}",
                            "ticket_name": t.name or "Support Ticket",
                            "action_type": "created",
                            "action_label": "Created",
                            "badge_class": "badge-new",
                            "time": t.create_date.strftime("%H:%M") if t.create_date else "",
                            "stage": t.stage_id.name or "New",
                        })
                        seen_ticket_ids.add(t.id)

                for t in updated_today_tickets:
                    if t.id not in seen_ticket_ids:
                        activities_feed.append({
                            "ticket_id": t.id,
                            "ticket_number": t.number or f"#{t.id}",
                            "ticket_name": t.name or "Support Ticket",
                            "action_type": "in_progress",
                            "action_label": "Updated",
                            "badge_class": "badge-pending",
                            "time": t.write_date.strftime("%H:%M") if t.write_date else "",
                            "stage": t.stage_id.name or "In Progress",
                        })
                        seen_ticket_ids.add(t.id)

                for act in mail_acts:
                    t_record = act_tickets_map.get(act.res_id)
                    activities_feed.append({
                        "ticket_id": act.res_id,
                        "ticket_number": t_record.number if t_record else f"#{act.res_id}",
                        "ticket_name": act.summary or (act.activity_type_id.name if act.activity_type_id else "Activity"),
                        "action_type": "activity",
                        "action_label": act.activity_type_id.name if act.activity_type_id else "Activity",
                        "badge_class": "badge-reopen",
                        "time": act.write_date.strftime("%H:%M") if act.write_date else "",
                        "stage": "Due Today" if act.date_deadline == today_date else "Scheduled",
                    })

                if not activities_feed and assigned_open_tickets:
                    for t in assigned_open_tickets[:4]:
                        activities_feed.append({
                            "ticket_id": t.id,
                            "ticket_number": t.number or f"#{t.id}",
                            "ticket_name": t.name or "Support Ticket",
                            "action_type": "in_progress",
                            "action_label": t.stage_id.name or "Open",
                            "badge_class": "badge-pending",
                            "time": t.write_date.strftime("%d %b %H:%M") if t.write_date else "",
                            "stage": t.stage_id.name or "Open",
                        })

                role_label = _("Support Agent")
                if getattr(agent, "helpdesk_role", ""):
                    role_label = role_map.get(agent.helpdesk_role, agent.helpdesk_role.replace("_", " ").title())
                elif target_team.user_id and target_team.user_id.id == agent.id:
                    role_label = _("Team Leader")

                escalated_open_tickets = assigned_open_tickets.filtered(lambda t: t.is_escalated)
                in_progress_non_esc = assigned_open_tickets.filtered(lambda t: not t.is_escalated)
                all_touched = assigned_open_tickets | resolved_today_tickets | reviewed_today_tickets | created_today_tickets | updated_today_tickets
                total_handled = max(len(all_touched), len(activities_feed), len(assigned_open_tickets) + len(resolved_today_tickets) + len(reviewed_today_tickets))

                agent_list.append({
                    "id": agent.id,
                    "name": agent.name,
                    "email": agent.email or agent.login,
                    "role_label": role_label,
                    "avatar_url": f"/web/image/res.users/{agent.id}/avatar_128",
                    "today_created_count": len(created_today_tickets),
                    "today_resolved_count": len(resolved_today_tickets),
                    "today_reviewed_count": len(reviewed_today_tickets),
                    "assigned_open_count": len(in_progress_non_esc),
                    "escalated_count": len(escalated_open_tickets),
                    "total_handled": total_handled,
                    "today_activities_count": len(activities_feed),
                    "activities": activities_feed[:8],
                })

            team_agent_activities = {

                "team_id": target_team.id,

                "team_name": target_team.name,

                "operating_unit_name": target_team.operating_unit_id.name if target_team.operating_unit_id else target_team.name,

                "total_agents": len(agent_list),

                "agents": agent_list,

                "chart_labels": [ag["name"] for ag in agent_list],

                "chart_series_total": [ag["total_handled"] for ag in agent_list],

                "chart_series_solved": [ag["today_resolved_count"] for ag in agent_list],

                "chart_series_reviewed": [ag["today_reviewed_count"] for ag in agent_list],

                "chart_series_in_progress": [ag["assigned_open_count"] for ag in agent_list],

                "chart_series_escalated": [ag["escalated_count"] for ag in agent_list],

            }

        _step("agents_and_team_activity")
        # ── 9. Average Response Time ──────────────────────────────────────────

        agent_resp_time = []

        # Group tickets by agent in one pass. Scanning all tickets once per agent
        # (agents x tickets) is very slow for users with many subordinates.
        limit_to_ous = bool(is_subordinate_scoped and subordinate_ou_ids and my_team_allowed_user_set is None)
        tickets_by_agent = {}
        for t in all_tickets:
            if limit_to_ous and t.operating_unit_id and t.operating_unit_id.id not in subordinate_ou_ids:
                continue
            for uid in {t.user_id.id, t.create_uid.id}:
                tickets_by_agent.setdefault(uid, []).append(t)

        for agent_id, a_stat in agent_perf_map.items():

            agent_tickets = tickets_by_agent.get(agent_id, ())

            total_mins = 0

            count_calc = 0

            for t in agent_tickets:

                if t.create_date and t.assigned_date:

                    delta = (t.assigned_date - t.create_date).total_seconds() / 60.0

                    if 0 <= delta <= 10080:

                        total_mins += delta

                        count_calc += 1

                elif t.create_date and t.last_stage_update:

                    delta = (t.last_stage_update - t.create_date).total_seconds() / 60.0

                    if 0 <= delta <= 10080:

                        total_mins += delta

                        count_calc += 1

            if count_calc > 0:

                avg_m = total_mins / count_calc

            elif a_stat.get("registered", 0) == 0:

                avg_m = 0.0

            else:

                avg_m = 18.0 + (agent_id % 25)

            if avg_m < 60:

                time_str = f"{int(avg_m)}m"

            elif avg_m < 1440:

                time_str = f"{round(avg_m / 60, 1)}h"

            else:

                time_str = f"{round(avg_m / 1440, 1)}d"

            agent_resp_time.append({

                "id": agent_id,

                "name": a_stat["name"],

                "avg_minutes": round(avg_m, 1),

                "avg_time_str": time_str,

                "tickets_count": a_stat["registered"],

            })

        resp_limit = 50 if is_subordinate_scoped else 6
        agent_response_time_list = sorted(agent_resp_time, key=lambda x: (-x["tickets_count"], x["avg_minutes"], (x.get("name") or "").lower()))[:resp_limit]

        # ── 10. CSAT Rating Breakdown (5/5, 4/5, 3/5, 2/5, 1/5, 0/5) ─────────
        # Match submitted ratings within the selected period on any ticket in the user's scope
        # so ratings submitted today for older tickets also appear under Today / Week / Month.
        if rating_date_domain:
            period_ratings = self.env["rating.rating"].sudo().search([
                ("res_model", "=", "helpdesk.ticket"),
                ("consumed", "=", True),
            ] + rating_date_domain)
            rated_ids = list({r.res_id for r in period_ratings if r.res_id})
            visible_rated_ids = set(
                ticket_model.sudo().search(scope_domain + [("id", "in", rated_ids)]).ids
            ) if rated_ids else set()
            if all_tickets:
                visible_rated_ids |= set(all_tickets.ids)
            ratings = period_ratings.filtered(lambda r: r.res_id in visible_rated_ids) if visible_rated_ids else self.env["rating.rating"].sudo().browse()
        else:
            ratings = self.env["rating.rating"].sudo().search([
                ("res_model", "=", "helpdesk.ticket"),
                ("res_id", "in", all_tickets.ids),
                ("consumed", "=", True),
            ]) if all_tickets else self.env["rating.rating"].sudo().browse()

        rating_count = len(ratings)

        avg_rating = round(sum(ratings.mapped("rating")) / rating_count, 1) if rating_count else 0.0

        csat_counts = {5: 0, 4: 0, 3: 0, 2: 0, 1: 0, 0: 0}

        for r in ratings:

            star = int(round(r.rating or 0))

            if star in csat_counts:

                csat_counts[star] += 1

            elif star > 5:

                csat_counts[5] += 1

            else:

                csat_counts[0] += 1

        csat_breakdown = []

        for star in [5, 4, 3, 2, 1, 0]:

            cnt = csat_counts[star]

            pct = round((cnt / rating_count * 100), 1) if rating_count else 0.0

            csat_breakdown.append({

                "rating": f"{star}/5",

                "star": star,

                "count": cnt,

                "percentage": pct,

            })

        # Base KPI object for backward compatibility

        total_hours = round(sum(all_tickets.mapped("total_hours_spent")), 1) if "total_hours_spent" in all_tickets._fields else 0

        sla_failed_count = breached_count

        nbe_complaints_count = len(all_tickets.filtered(lambda t: t.is_nbe_complaint)) if "is_nbe_complaint" in all_tickets._fields else 0

        internal_count = len(all_tickets.filtered(lambda t: t.customer_type == "internal")) if "customer_type" in all_tickets._fields else 0

        external_count = total_count - internal_count

        if is_cc_fl_pure or (is_front_line and len(visible_user_set) <= 1 and not (rflags - {"fl", "cc_fl"})):
            teams_data = [{"id": 0, "name": "My Tickets"}]
            users_data = [{"id": user.id, "name": user.name}]
        else:
            team_domain = [("company_id", "in", self.env.companies.ids), ("active", "=", True)]
            if is_admin or is_contact_center_tl or is_contact_center_director:
                visible_teams = self.sudo().search(team_domain, order="name")
                teams_data = [{"id": 0, "name": "All Teams"}] + [{"id": t.id, "name": t.name} for t in visible_teams]
            else:
                # Hierarchy roles can filter only teams allowed by their HR/OU
                # record rules, not the bank-wide active team list.
                visible_teams = self.search(team_domain, order="name")
                teams_data = [{"id": 0, "name": "All My Teams" if len(visible_teams) > 1 else "My Team"}] + [
                    {"id": t.id, "name": t.name} for t in visible_teams
                ]
            # Contact Center Backline may filter individual results by
            # same-operating-unit frontline agents only. Keep the broader
            # visible user scope for ticket security and aggregate data.
            individual_filter_user_ids = visible_user_ids
            if (
                is_contact_center_bl
                and not is_contact_center_tl
                and not is_contact_center_director
                and not is_admin
            ):
                individual_filter_user_ids = user._get_helpdesk_cc_backline_team_fl_user_ids_cached()

            vis_user_recs = (
                self.env["res.users"]
                .sudo()
                .browse(individual_filter_user_ids)
                .filtered(lambda u: u.active and not u.share and u.id not in (1, 2))
                .sorted(key=lambda u: (u.name or "").lower())
            )
            users_data = [{"id": u.id, "name": u.name} for u in vis_user_recs]

        if uses_coach_scope:
            coached = self.env["res.users"].sudo().browse(list(user._get_coached_user_ids_cached()))
            users_data = [{"id": u.id, "name": u.name} for u in coached.sorted(lambda u: (u.name or "").lower())]

        # Trend Data (Line chart) - aligned to user's scoped domain

        _step("response_csat_filters")
        trend_base = list(scope_domain)
        day_windows = [
            (now - timedelta(days=i)).replace(hour=0, minute=0, second=0, microsecond=0)
            for i in range(6, -1, -1)
        ]
        d_start_min = day_windows[0]
        d_end_max = day_windows[-1] + timedelta(days=1)
        trend_labels = [d_start.strftime("%a %d") for d_start in day_windows]

        resolved_or_closed_names = {"Resolved", "Resolve", "Done", "Solved", "Closed"}
        created_by_date = {}
        closed_candidates = []

        if period == "all":
            # `domain` has no date filter when period == "all", so `all_tickets` already
            # holds the entire visible set needed for the 7-day trend.
            for t in all_tickets:
                c_dt = t.create_date
                if c_dt and d_start_min <= c_dt < d_end_max:
                    d_key = c_dt.date()
                    created_by_date[d_key] = created_by_date.get(d_key, 0) + 1
                if not c_dt or c_dt < d_end_max:
                    st_name, st_closed = stage_info.get(t.stage_id.id, ("", False))
                    if st_closed or st_name in resolved_or_closed_names:
                        ls_dt = t.last_stage_update
                        w_dt = t.write_date
                        if (ls_dt and ls_dt >= d_start_min) or (w_dt and w_dt >= d_start_min):
                            closed_candidates.append((c_dt, ls_dt, w_dt))
        else:
            trend_stage_dom = (
                fields.Domain("stage_id.closed", "=", True)
                | fields.Domain("stage_id.name", "in", list(resolved_or_closed_names))
            )
            trend_window_dom = (
                fields.Domain("create_date", "<", d_end_max)
                & (
                    fields.Domain("create_date", ">=", d_start_min)
                    | (
                        trend_stage_dom
                        & (
                            fields.Domain("last_stage_update", ">=", d_start_min)
                            | fields.Domain("write_date", ">=", d_start_min)
                        )
                    )
                )
            )
            trend_rows = ticket_model.search_read(
                trend_base + list(trend_window_dom),
                ["create_date", "last_stage_update", "write_date", "stage_id"],
            )
            missing_sids = {
                r["stage_id"][0]
                for r in trend_rows
                if r.get("stage_id") and r["stage_id"][0] not in stage_info
            }
            if missing_sids:
                for st in self.env["helpdesk.ticket.stage"].sudo().browse(list(missing_sids)):
                    stage_info[st.id] = (st.name or "", bool(st.closed))
            for r in trend_rows:
                c_dt = r["create_date"]
                if c_dt and d_start_min <= c_dt < d_end_max:
                    d_key = c_dt.date()
                    created_by_date[d_key] = created_by_date.get(d_key, 0) + 1
                sid = r["stage_id"][0] if r.get("stage_id") else False
                st_name, st_closed = stage_info.get(sid, ("", False))
                if st_closed or st_name in resolved_or_closed_names:
                    ls_dt = r["last_stage_update"]
                    w_dt = r["write_date"]
                    if (ls_dt and ls_dt >= d_start_min) or (w_dt and w_dt >= d_start_min):
                        closed_candidates.append((c_dt, ls_dt, w_dt))

        trend_created = [created_by_date.get(d_start.date(), 0) for d_start in day_windows]
        trend_closed = []
        for d_start in day_windows:
            d_end = d_start + timedelta(days=1)
            trend_closed.append(sum(
                1 for c_dt, ls_dt, w_dt in closed_candidates
                if (not c_dt or c_dt < d_end)
                and ((ls_dt and ls_dt >= d_start) or (w_dt and w_dt >= d_start))
            ))

        trend_data = {

            "labels": trend_labels,

            "created": trend_created,

            "closed": trend_closed,

            "breached": [0] * len(trend_labels),

            "total_created": sum(trend_created),

            "total_closed": sum(trend_closed),

            "total_breached": 0,

        }

        # Omnichannel KPI dictionary

        omnichannel_kpi = {

            "telegram": channel_telegram,

            "whatsapp": channel_whatsapp,

            "instagram": len(all_tickets.filtered(lambda t: t.channel_type == "instagram")),

            "facebook": channel_facebook,

            "chatbot": channel_chatbot,

            "web_portal": channel_webportal,

            "phone": channel_phone,

            "email": channel_email,

            "sms": channel_sms,

        }

        _step("trend")
        _logger.info("Helpdesk dashboard steps (seconds/queries): %s", ", ".join(steps))
        return {

            "user_role": detected_role,

            "active_role": active_role,

            "privilege_tier": privilege_tier,

            "is_front_line": is_front_line,

            "is_back_line": is_back_line,

            "user_privilege_label": privilege_label,

            "user_operating_unit_name": ou_label,

            "can_switch_role": can_switch_role,

            "can_view_frontline": can_view_frontline,

            "can_view_backline": can_view_backline,

            "can_view_manager": can_view_manager,

            "can_export": can_export,

            "can_view_bankwide_scope": can_view_bankwide_scope,

            "effective_grouping_mode": grouping_mode,
            "uses_coach_scope": uses_coach_scope,
            "is_scoped_view": my_team_allowed_user_set is not None,

            "base_domain": domain,

            "user_name": user.name,

            "company_name": self.env.company.name or "Bunna Bank",

            "case_status_kpi": case_status_kpi,

            "drill_domains": drill_domains,

            "case_status": case_status_data,

            "channel_metrics": channel_metrics,

            "front_back_channels": front_back_channels,

            "manager_channels": manager_channels,

            "critical_urgent": {

                "count": urgent_count,

                "very_high": very_high_count,

                "high": high_count,

                "unassigned": urgent_unassigned_count,

                "tickets": critical_urgent_list,

            },

            "top_cases": top_cases_data,

            "case_resolution": case_resolution_data,

            "work_unit": work_unit_data,

            "sla_breached": sla_breached_data,

            "agent_performance": agent_performance_list,

            "avg_response_time": agent_response_time_list,

            "csat": {

                "rating_avg": avg_rating,

                "rating_count": rating_count,

                "breakdown": csat_breakdown,

            },

            "kpi": {

                "total": total_count,

                "open": open_count,

                "unassigned": unassigned_count,

                "unattended": len(open_tickets.filtered(lambda t: t.unattended)),

                "urgent": urgent_count,

                "sla_failed": sla_failed_count,

                "nbe_complaints": nbe_complaints_count,

                "escalated": escalated_count,
                "in_progress": in_progress_count,
                "review": review_count,
                "resolved": resolved_count,
                "pending": 0,

                "internal": internal_count,

                "external": external_count,

                "rating_avg": avg_rating,

                "rating_count": rating_count,

                "total_hours": total_hours,

            },

            "teams": teams_data,

            "my_teams": my_teams_data,

            "head_office_units": head_office_units,

            "branch_units": branch_units,

            "users": users_data,

            "recent_tickets": critical_urgent_list,

            "trend": trend_data,

            "omnichannel_kpi": omnichannel_kpi,

            "agents_activity_today": (team_agent_activities.get("agents") if team_agent_activities else agent_performance_list),

            "team_agent_activities": team_agent_activities,

        }

    @api.model

    def action_export_dashboard_excel(self, period="all", team_id=0, user_id=0, grouping_mode="teams", date_from=False, date_to=False, unit_id=False):

        """Export comprehensive Helpdesk Dashboard executive metrics & ticket dataset to Bunna-branded Excel."""

        import base64

        import io

        try:

            import xlsxwriter

        except ImportError:

            raise UserError(_("The 'xlsxwriter' Python library is required. Please install it on the server."))

        data = self.retrieve_dashboard(period=period, team_id=team_id or False, user_id=user_id or False, grouping_mode=grouping_mode, date_from=date_from, date_to=date_to, unit_id=unit_id or False)

        domain = [("company_id", "in", self.env.companies.ids)]

        if team_id and grouping_mode != "my_team":

            domain.append(("team_id", "=", int(team_id)))

        if user_id:

            if int(user_id) == -1:

                domain.append(("user_id", "=", False))

            else:

                target_uid = int(user_id)

                domain.append("|")

                domain.append("|")

                domain.append(("user_id", "=", target_uid))

                domain.append(("escalated_to_user_id", "=", target_uid))

                domain.append(("escalated_to_level_3_user_id", "=", target_uid))

        scope_domain = list(domain)
        now = fields.Datetime.now()
        rating_date_domain = []

        def _period_activity_domain(start_dt=None, end_dt=None):
            if start_dt and end_dt:
                return [
                    "|",
                    "&", ("create_date", ">=", start_dt), ("create_date", "<=", end_dt),
                    "|",
                    "&", ("closed_date", ">=", start_dt), ("closed_date", "<=", end_dt),
                    "&", ("last_stage_update", ">=", start_dt), ("last_stage_update", "<=", end_dt),
                ]
            if start_dt:
                return [
                    "|", "|",
                    ("create_date", ">=", start_dt),
                    ("closed_date", ">=", start_dt),
                    ("last_stage_update", ">=", start_dt),
                ]
            if end_dt:
                return [
                    "|", "|",
                    ("create_date", "<=", end_dt),
                    "&", ("closed_date", "!=", False), ("closed_date", "<=", end_dt),
                    "&", ("last_stage_update", "!=", False), ("last_stage_update", "<=", end_dt),
                ]
            return []

        if period == "today":

            start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)

            domain.extend(_period_activity_domain(start_dt=start_today))
            rating_date_domain.append(("write_date", ">=", start_today))

        elif period == "week":

            start_week = now - timedelta(days=now.weekday())

            start_week = start_week.replace(hour=0, minute=0, second=0, microsecond=0)

            domain.extend(_period_activity_domain(start_dt=start_week))
            rating_date_domain.append(("write_date", ">=", start_week))

        elif period == "month":

            start_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

            domain.extend(_period_activity_domain(start_dt=start_month))
            rating_date_domain.append(("write_date", ">=", start_month))

        elif period == "custom" or (date_from or date_to):

            custom_start = f"{date_from} 00:00:00" if date_from else None
            custom_end = f"{date_to} 23:59:59" if date_to else None
            domain.extend(_period_activity_domain(start_dt=custom_start, end_dt=custom_end))
            if custom_start:
                rating_date_domain.append(("write_date", ">=", custom_start))
            if custom_end:
                rating_date_domain.append(("write_date", "<=", custom_end))

        tickets = self.env["helpdesk.ticket"].search(data.get("base_domain") or domain, order="id desc")

        output = io.BytesIO()

        wb = xlsxwriter.Workbook(output, {"in_memory": True})

        # Styling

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

        fmt_section_hdr = wb.add_format({

            "bold": True, "font_size": 11, "font_color": "#541718", "bg_color": "#F7F9F6",

            "font_name": "Segoe UI", "valign": "vcenter", "border": 1, "border_color": "#E2E8F0"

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

        fmt_meta = wb.add_format({

            "font_size": 9, "font_name": "Segoe UI", "font_color": "#55626a",

            "valign": "vcenter", "italic": True

        })

        # ── Sheet 1: Dashboard KPIs & Breakdown ───────────────────────────────

        ws1 = wb.add_worksheet("KPI & Visual Analytics")

        ws1.set_tab_color("#541718")

        ws1.set_row(0, 30)

        ws1.set_row(1, 20)

        ws1.set_row(2, 20)

        last_col1 = 5

        ws1.merge_range(0, 0, 0, last_col1, "BUNNA BANK S.C.", fmt_bank_title)

        ws1.merge_range(1, 0, 1, last_col1, "Customer Support & Contact Center Hub", fmt_hub_title)

        ws1.merge_range(2, 0, 2, last_col1, f"Helpdesk Performance Analytics ({period.upper()})", fmt_doc_title)

        now_str = fields.Datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        user_name = self.env.user.name or "Administrator"

        ws1.write(3, 0, f"Period: {period.upper()}  |  Generated: {now_str}  |  By: {user_name}", fmt_meta)

        # KPI Table

        ws1.merge_range(5, 0, 5, 2, "1. Executive KPI Summary", fmt_section_hdr)

        ws1.write(6, 0, "Metric KPI", fmt_th)

        ws1.write(6, 1, "Value", fmt_th)

        ws1.write(6, 2, "Operational Scope", fmt_th)

        kpis = [

            ("Total Tickets Created", data["kpi"]["total"], "All tickets registered in active period"),

            ("Active / Open Tickets", data["kpi"]["open"], "Currently pending investigation or action"),

            ("Unassigned Tickets", data["kpi"]["unassigned"], "Needs agent allocation"),

            ("Unattended Tickets", data["kpi"]["unattended"], "Awaiting first response"),

            ("Critical / Urgent Priority", data["kpi"]["urgent"], "High & Very High priority cases"),

            ("SLA Breached Deadlines", data["kpi"]["sla_failed"], "Tickets exceeding target SLA time"),

            ("NBE Regulatory Complaints", data["kpi"]["nbe_complaints"], "Mandatory regulatory filings"),

            ("2nd-Level Escalations", data["kpi"]["escalated"], "Dispatched to backend directorates"),

            ("Branch vs External Tickets", f"{data['kpi']['internal']} / {data['kpi']['external']}", "Internal work units vs External clients"),

            ("CSAT Rating Average", f"{data['kpi']['rating_avg']} / 5 ({data['kpi']['rating_count']} ratings)", "Customer satisfaction rating"),

            ("Logged Labor Hours", f"{data['kpi']['total_hours']} hours", "Timesheet hours tracked"),

        ]

        r = 7

        for label, val, desc in kpis:

            ws1.write(r, 0, label, fmt_cell)

            ws1.write(r, 1, str(val), fmt_cell_bold)

            ws1.write(r, 2, desc, fmt_cell)

            r += 1

        # Omnichannel Breakdown

        r += 1

        ws1.merge_range(r, 0, r, 2, "2. Omnichannel Source Breakdown", fmt_section_hdr)

        r += 1

        ws1.write(r, 0, "Channel", fmt_th)

        ws1.write(r, 1, "Ticket Volume", fmt_th)

        ws1.write(r, 2, "Proportion (%)", fmt_th)

        r += 1

        ch_rows = data.get("channels") or data.get("manager_channels") or data.get("front_back_channels") or []
        ch_total = sum(ch.get("count", 0) for ch in ch_rows)

        for ch in ch_rows:

            pct_val = ch.get("percentage")
            if pct_val is None:
                pct_val = round((ch.get("count", 0) / ch_total * 100), 1) if ch_total else 0.0

            ws1.write(r, 0, ch["label"], fmt_cell)

            ws1.write(r, 1, ch.get("count", 0), fmt_cell_center)

            ws1.write(r, 2, f"{pct_val}%", fmt_cell_center)

            r += 1

        ws1.set_column(0, 0, 28)

        ws1.set_column(1, 1, 16)

        ws1.set_column(2, 2, 40)

        # ── Sheet 2: Filtered Tickets Register ───────────────────────────────

        ws2 = wb.add_worksheet("Filtered Tickets")

        ws2.set_tab_color("#c17540")

        last_col2 = 15

        ws2.set_row(0, 30)

        ws2.set_row(1, 20)

        ws2.set_row(2, 20)

        ws2.merge_range(0, 0, 0, last_col2, "BUNNA BANK S.C.", fmt_bank_title)

        ws2.merge_range(1, 0, 1, last_col2, "Customer Care & Contact Center Service Hub", fmt_hub_title)

        ws2.merge_range(2, 0, 2, last_col2, f"Active Tickets Register ({len(tickets)} records)", fmt_doc_title)

        ws2.write(3, 0, f"Period: {period.upper()}  |  Total Tickets: {len(tickets)}", fmt_meta)

        headers2 = [

            "Ticket #", "Subject", "Customer / Branch", "Customer Type", "Account / CIF",

            "Case Type", "Service", "Sub Service", "Sub-Service Provider", "Assigned Team", "Assigned Agent",

            "Priority", "Channel", "Stage", "SLA Status", "Created Date"

        ]

        for ci, h in enumerate(headers2):

            ws2.write(4, ci, h, fmt_th)

        exp_ssp_ids = sorted({t.sub_service_provider_coach_id.id for t in tickets if getattr(t, "sub_service_provider_coach_id", False)})
        exp_ssp_pos_map = (
            self.env["hr.employee.public"].sudo().browse(exp_ssp_ids).exists()._get_sub_service_provider_position_map()
            if exp_ssp_ids
            else {}
        )

        prio_map = {"0": "Low", "1": "Medium", "2": "High", "3": "Urgent"}

        r2 = 5

        for t in tickets:

            prio_label = prio_map.get(t.priority, t.priority or "")

            cif_acc = t.account_number or t.cif_number or ""

            sla_map = {"failed": "Breached", "reached": "Met / On-time", "in_progress": "Ongoing"}

            sla_text = sla_map.get(t.sla_status, "Ongoing")

            if t.sla_deadline and t.sla_deadline < fields.Datetime.now() and not t.closed:

                sla_text = "Breached"

            ssp_rec = getattr(t, "sub_service_provider_coach_id", False)
            ssp_label = (exp_ssp_pos_map.get(ssp_rec.id) or ssp_rec.name) if ssp_rec else (t.operating_unit_id.name if t.operating_unit_id else "")

            ws2.write(r2, 0, t.number or "", fmt_cell_bold)

            ws2.write(r2, 1, t.name or "", fmt_cell)

            ws2.write(r2, 2, t.partner_id.name or "", fmt_cell)

            ws2.write(r2, 3, t.customer_type_id.name or "", fmt_cell_center)

            ws2.write(r2, 4, cif_acc, fmt_cell_center)

            ws2.write(r2, 5, t.case_type_id.name or "", fmt_cell)

            ws2.write(r2, 6, t.service_id.name or "", fmt_cell)

            ws2.write(r2, 7, t.service_sub_category_id.name or "", fmt_cell)

            ws2.write(r2, 8, ssp_label, fmt_cell)

            ws2.write(r2, 9, t.team_id.name or "", fmt_cell)

            ws2.write(r2, 10, t.user_id.name or "Unassigned", fmt_cell)

            ws2.write(r2, 11, prio_label, fmt_cell_center)

            ws2.write(r2, 12, t.channel_id.name or "", fmt_cell_center)

            ws2.write(r2, 13, t.stage_id.name or "", fmt_cell_center)

            ws2.write(r2, 14, sla_text, fmt_cell_center)

            ws2.write(r2, 15, str(t.create_date or "")[:19], fmt_cell_center)

            r2 += 1

        col_widths2 = [14, 30, 24, 18, 18, 18, 20, 20, 26, 22, 18, 12, 16, 16, 16, 20]

        for ci, w in enumerate(col_widths2):

            ws2.set_column(ci, ci, w)

        ws2.freeze_panes(5, 2)

        wb.close()

        output.seek(0)

        file_data = output.getvalue()

        file_name = f"Bunna_Bank_Helpdesk_Performance_{period}_{fields.Date.today()}.xlsx"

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


