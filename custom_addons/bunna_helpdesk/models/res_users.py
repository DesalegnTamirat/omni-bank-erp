# -*- coding: utf-8 -*-
from odoo import api, fields, models, tools
from odoo.tools.translate import _


class ResUsers(models.Model):
    _inherit = "res.users"

    # Records come from user_ids field of helpdesk.ticket.team.
    helpdesk_team_ids = fields.Many2many(
        comodel_name="helpdesk.ticket.team",
        relation="helpdesk_ticket_team_res_users_rel",
        column1="res_users_id",
        column2="helpdesk_ticket_team_id",
        string="Helpdesk Teams",
    )
    agent_manual_duty_status = fields.Selection(
        selection=[
            ("available", "Available / On Duty"),
            ("busy", "Busy / Handling Call"),
            ("on_break", "On Break"),
            ("offline", "Offline / Absent"),
        ],
        string="Agent Manual Preference",
        default="available",
        help="Manual status preference set by agent or supervisor while checked in.",
    )
    agent_duty_status = fields.Selection(
        selection=[
            ("available", "Available / On Duty"),
            ("busy", "Busy / Handling Call"),
            ("on_break", "On Break"),
            ("offline", "Offline / Absent"),
        ],
        string="Agent Duty Status",
        compute="_compute_agent_duty_status",
        compute_sudo=True,
        inverse="_inverse_agent_duty_status",
        search="_search_agent_duty_status",
        help="Dynamically checked against Time Off (hr.leave) and Attendance (hr.attendance).",
    )
    agent_duty_status_reason = fields.Char(
        string="Duty Status Reason",
        compute="_compute_agent_duty_status",
        compute_sudo=True,
        readonly=True,
        help="Explanation of current duty status derived from Time Off and Attendance.",
    )
    is_on_leave = fields.Boolean(
        string="Is on Leave",
        compute="_compute_is_on_leave",
        compute_sudo=True,
        readonly=True,
        search="_search_is_on_leave",
        help="Indicates whether the agent is currently on approved Time Off.",
    )
    leave_status_text = fields.Char(
        string="Leave Status",
        compute="_compute_is_on_leave",
        compute_sudo=True,
        readonly=True,
        help="Description of leave status and end date.",
    )
    cc_phone_extension = fields.Char(string="CC Phone / Extension")
    helpdesk_role = fields.Selection(
        selection=[
            # Primary Journey Roles
            ("admin", "Helpdesk Administrator"),
            ("contact_center", "Contact Center Agent (Tier 1)"),
            ("contact_center_front_line", "Contact Center Front Line"),
            ("contact_center_back_line", "Contact Center Backline"),
            ("contact_center_team_leader", "Contact Center Team Leader"),
            ("contact_center_director", "Contact Center Director"),
            ("front_line", "Front line (Team) / Specialist"),
            ("back_line", "Back line (Team) / Senior Specialist"),
            ("team_leader", "Team Leader / Supervisor"),
            ("directorate", "Directorate Director"),
            ("deputy_chief", "Deputy Chief"),
            ("chief", "Chief Officer"),
            ("ceo", "Chief Executive Officer (CEO)"),
            # Cross-Workunit Roles
            ("officer", "Officer"),
            ("senior_principal", "Senior / Principal Officer"),
            ("manager", "Manager / Team Leader"),
            # Technical / Specialty Roles (Aliases)
            ("frontend", "Front line / Frontend Developer"),
            ("backend", "Back line / Backend Developer"),
            ("fullstack", "Fullstack Developer / Specialist"),
            ("database", "Database Administrator / Developer"),
            ("qa", "QA / Tester"),
            ("support", "Support Officer / Specialist"),
            ("supervisor", "Supervisor / Team Lead"),
            ("director", "Directorate Director"),
            ("deputy_cto", "Deputy CTO / Deputy Chief"),
            ("cido", "Chief Information & Digital Officer (CIDO)"),
        ],
        string="Helpdesk Role / Specialization",
        compute="_compute_helpdesk_role",
        inverse="_inverse_helpdesk_role",
        store=True,
        help="Role in Helpdesk Escalation Journey synchronized with Helpdesk Access Rights.",
    )

    @api.depends("group_ids")
    def _compute_helpdesk_role(self):
        group_defs = self.env["res.groups"]._get_group_definitions()
        role_checks = (
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_manager"), "admin"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_ceo"), "ceo"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_chief"), "chief"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_deputy_chief"), "deputy_chief"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_executive"), "deputy_chief"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_contact_center_director"), "contact_center_director"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_director"), "directorate"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_contact_center_team_leader"), "contact_center_team_leader"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_team_leader"), "team_leader"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_contact_center_back_line"), "contact_center_back_line"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_back_line"), "back_line"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_contact_center_front_line"), "contact_center_front_line"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_front_line"), "front_line"),
            (group_defs.get_id("bunna_helpdesk.group_helpdesk_contact_center"), "contact_center"),
        )
        for user in self:
            gids = user._get_group_ids() if user.id else user.all_group_ids._origin._ids
            matched_role = False
            for gid, role_val in role_checks:
                if gid and gid in gids:
                    matched_role = role_val
                    break
            user.helpdesk_role = matched_role

    def _inverse_helpdesk_role(self):
        role_to_group = {
            "admin": "bunna_helpdesk.group_helpdesk_manager",
            "contact_center": "bunna_helpdesk.group_helpdesk_contact_center_front_line",
            "contact_center_front_line": "bunna_helpdesk.group_helpdesk_contact_center_front_line",
            "contact_center_back_line": "bunna_helpdesk.group_helpdesk_contact_center_back_line",
            "contact_center_team_leader": "bunna_helpdesk.group_helpdesk_contact_center_team_leader",
            "contact_center_director": "bunna_helpdesk.group_helpdesk_contact_center_director",
            "front_line": "bunna_helpdesk.group_helpdesk_front_line",
            "frontend": "bunna_helpdesk.group_helpdesk_front_line",
            "support": "bunna_helpdesk.group_helpdesk_front_line",
            "officer": "bunna_helpdesk.group_helpdesk_front_line",
            "back_line": "bunna_helpdesk.group_helpdesk_back_line",
            "backend": "bunna_helpdesk.group_helpdesk_back_line",
            "fullstack": "bunna_helpdesk.group_helpdesk_back_line",
            "database": "bunna_helpdesk.group_helpdesk_back_line",
            "qa": "bunna_helpdesk.group_helpdesk_back_line",
            "senior_principal": "bunna_helpdesk.group_helpdesk_back_line",
            "team_leader": "bunna_helpdesk.group_helpdesk_team_leader",
            "supervisor": "bunna_helpdesk.group_helpdesk_team_leader",
            "manager": "bunna_helpdesk.group_helpdesk_manager",
            "directorate": "bunna_helpdesk.group_helpdesk_director",
            "director": "bunna_helpdesk.group_helpdesk_director",
            "deputy_chief": "bunna_helpdesk.group_helpdesk_deputy_chief",
            "deputy_cto": "bunna_helpdesk.group_helpdesk_deputy_chief",
            "chief": "bunna_helpdesk.group_helpdesk_chief",
            "cido": "bunna_helpdesk.group_helpdesk_chief",
            "ceo": "bunna_helpdesk.group_helpdesk_ceo",
        }
        all_hd_priv_groups = set(role_to_group.values())
        for user in self:
            if user.helpdesk_role:
                xmlid = role_to_group.get(user.helpdesk_role)
                if xmlid:
                    target_group = self.env.ref(xmlid, raise_if_not_found=False)
                    if target_group:
                        # FIX: replace the previous Helpdesk role instead of only adding.
                        # Previously old (higher) groups stayed, so _compute_helpdesk_role
                        # snapped the role back and downgrades never saved.
                        keep = target_group
                        if "all_implied_ids" in target_group._fields:
                            keep |= target_group.all_implied_ids
                        elif "trans_implied_ids" in target_group._fields:
                            keep |= target_group.trans_implied_ids
                        priv = self.env.ref("bunna_helpdesk.res_groups_privilege_helpdesk", raise_if_not_found=False)
                        hd_groups = self.env["res.groups"]
                        if priv:
                            hd_groups = self.env["res.groups"].search([("privilege_id", "=", priv.id)])
                        for xid in set(role_to_group.values()):
                            g = self.env.ref(xid, raise_if_not_found=False)
                            if g:
                                hd_groups |= g
                        to_remove = (user.group_ids & hd_groups) - keep
                        cmds = [(3, g.id) for g in to_remove]
                        if target_group not in user.group_ids:
                            cmds.append((4, target_group.id))
                        if cmds:
                            user.with_context(skip_helpdesk_group_cleanup=True).group_ids = cmds
            else:
                # Role explicitly cleared: remove all Helpdesk groups
                user._cleanup_orphaned_helpdesk_groups(force_all=True)

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        users.with_context(skip_helpdesk_group_cleanup=True)._cleanup_orphaned_helpdesk_groups()
        return users

    def write(self, vals):
        # FIX: the form re-computes helpdesk_role on every group change and sends both
        # fields; running the inverse then re-added the old group. Groups are the source of truth.
        if "group_ids" in vals and "helpdesk_role" in vals:
            vals = {k: v for k, v in vals.items() if k != "helpdesk_role"}
        res = super().write(vals)
        if ("group_ids" in vals or "helpdesk_role" in vals) and not self.env.context.get("skip_helpdesk_group_cleanup"):
            self.with_context(skip_helpdesk_group_cleanup=True)._cleanup_orphaned_helpdesk_groups()
        if any(
            f in vals
            for f in (
                "group_ids",
                "helpdesk_role",
                "default_operating_unit_id",
                "assigned_operating_unit_ids",
                "active",
                "share",
                "operating_unit_ids",
                "helpdesk_team_ids",
            )
        ):
            self.env.registry.clear_cache()
            if "helpdesk.ticket.team" in self.env:
                self.env["helpdesk.ticket.team"]._invalidate_dashboard_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        if "helpdesk.ticket.team" in self.env:
            self.env["helpdesk.ticket.team"]._invalidate_dashboard_cache()
        return res

    def _cleanup_orphaned_helpdesk_groups(self, force_all=False):
        """Ensure users without a Helpdesk privilege (Helpdesk: No) do not retain any Helpdesk groups or access."""
        privilege = self.env.ref("bunna_helpdesk.res_groups_privilege_helpdesk", raise_if_not_found=False)
        if not privilege:
            return

        priv_groups = self.env["res.groups"].search([("privilege_id", "=", privilege.id)])
        base_groups = self.env["res.groups"]
        for xmlid in (
            "bunna_helpdesk.group_helpdesk_user_own",
            "bunna_helpdesk.group_helpdesk_user_team",
            "bunna_helpdesk.group_helpdesk_user",
            "bunna_helpdesk.group_helpdesk_contact_center",
        ):
            g = self.env.ref(xmlid, raise_if_not_found=False)
            if g:
                base_groups |= g

        all_hd_groups = priv_groups | base_groups

        for user in self:
            if user.id in (1, 2) or user._is_admin():
                continue
            has_priv = bool(priv_groups & user.group_ids) and not force_all
            if not has_priv:
                # User has Helpdesk: No (no Helpdesk privilege assigned)
                # Strip all Helpdesk groups so the Helpdesk app is completely hidden
                leftover = user.group_ids & all_hd_groups
                if leftover:
                    user.with_context(skip_helpdesk_group_cleanup=True).write({
                        "group_ids": [(3, g.id) for g in leftover]
                    })

    def _get_leave_status_map(self):
        """Return {user_id: (on_leave, leave_desc)} without mutating res.users fields."""
        result = {}
        if not self:
            return result
        now = fields.Datetime.now()
        today = fields.Date.today()
        leave_model = self.env.get("hr.leave")
        Emp = self.env["hr.employee"].sudo()

        emp_by_uid = {}
        for emp in Emp.search([("user_id", "in", self.ids)]):
            if emp.user_id.id not in emp_by_uid:
                emp_by_uid[emp.user_id.id] = emp
        for user in self:
            if user.id not in emp_by_uid:
                u_sudo = user.sudo()
                emp = getattr(u_sudo, "employee_id", False) or (
                    u_sudo.employee_ids[0] if getattr(u_sudo, "employee_ids", False) else False
                )
                if emp:
                    emp_by_uid[user.id] = emp

        active_leave_by_emp_id = {}
        if leave_model and emp_by_uid:
            emp_ids = [e.id for e in emp_by_uid.values() if getattr(e, "id", None)]
            if emp_ids:
                active_leaves = leave_model.sudo().search([
                    ("employee_id", "in", emp_ids),
                    ("date_from", "<=", now),
                    ("date_to", ">=", now),
                    ("state", "in", ("validate", "validate1")),
                ])
                for al in active_leaves:
                    eid = al.employee_id.id
                    if eid not in active_leave_by_emp_id:
                        active_leave_by_emp_id[eid] = al

        for user in self:
            emp = emp_by_uid.get(user.id, False)
            on_leave = False
            leave_desc = ""

            # 1. Direct standard Odoo user.leave_date_to
            user_leave_to = getattr(user.sudo(), "leave_date_to", False)
            if user_leave_to and user_leave_to >= today:
                on_leave = True
                leave_desc = _("On Leave until %s") % user_leave_to.strftime("%Y-%m-%d")

            # 2. Check linked employee
            if emp:
                if getattr(emp, "is_absent", False):
                    on_leave = True
                emp_leave_to = getattr(emp, "leave_date_to", False)
                if emp_leave_to and emp_leave_to >= today:
                    on_leave = True
                    leave_desc = _("On Leave until %s") % emp_leave_to.strftime("%Y-%m-%d")

                # 3. Check hr.leave directly (also fills detailed leave_desc when emp.is_absent is True)
                if leave_model and getattr(emp, "id", None) and (not on_leave or not leave_desc):
                    active_leave = active_leave_by_emp_id.get(emp.id)
                    if active_leave:
                        on_leave = True
                        h_name = active_leave.holiday_status_id.name if active_leave.holiday_status_id else _("Leave")
                        to_date = active_leave.date_to.strftime("%Y-%m-%d") if active_leave.date_to else ""
                        leave_desc = f"{h_name} (until {to_date})" if to_date else h_name

            result[user.id] = (on_leave, leave_desc or (_("On Leave") if on_leave else ""))
        return result

    @api.depends("agent_manual_duty_status")
    def _compute_is_on_leave(self):
        if not self:
            return
        leave_map = self._get_leave_status_map()
        for user in self:
            on_leave, leave_desc = leave_map.get(user.id, (False, ""))
            user.is_on_leave = on_leave
            user.leave_status_text = leave_desc

    def _search_is_on_leave(self, operator, value):
        now = fields.Datetime.now()
        today = fields.Date.today()
        leave_model = self.env.get("hr.leave")
        user_ids = set()
        if leave_model:
            active_leaves = leave_model.sudo().search([
                ("date_from", "<=", now),
                ("date_to", ">=", now),
                ("state", "in", ("validate", "validate1")),
            ])
            if active_leaves:
                user_ids.update(active_leaves.sudo().mapped("employee_id.user_id").ids)

        Emp = self.env["hr.employee"].sudo()
        if "leave_date_to" in Emp._fields:
            if Emp._fields["leave_date_to"].store:
                emps_with_leave = Emp.search([
                    ("leave_date_to", ">=", today),
                    ("user_id", "!=", False),
                ])
                user_ids |= set(emps_with_leave.mapped("user_id").ids)
            elif not leave_model:
                emps_with_leave = Emp.search([
                    ("user_id", "!=", False),
                    ("active", "=", True),
                ]).filtered(lambda e: e.leave_date_to and e.leave_date_to >= today)
                user_ids |= set(emps_with_leave.mapped("user_id").ids)

        user_ids.discard(False)

        is_true = (operator in ("=", "==") and value) or (operator in ("!=", "<>") and not value)
        if is_true:
            return [("id", "in", list(user_ids))]
        else:
            return [("id", "not in", list(user_ids))]

    @api.depends("is_on_leave", "leave_status_text")
    def _compute_display_name(self):
        super()._compute_display_name()
        # Only customize display_name in Helpdesk contexts so other modules (HR, Accounting, Project, etc.) are never affected
        ctx = self.env.context
        is_helpdesk_ctx = (
            ctx.get("is_helpdesk")
            or ctx.get("helpdesk_ticket_id")
            or ctx.get("default_helpdesk_team_id")
            or ctx.get("params", {}).get("model") in ("helpdesk.ticket", "helpdesk.ticket.team", "helpdesk.service")
        )
        if not is_helpdesk_ctx:
            return

        for user in self:
            if user.is_on_leave:
                desc = user.leave_status_text or _("On Leave")
                user.display_name = f"{user.display_name} ({desc})"
            elif user.agent_duty_status in ("offline", "busy", "on_break"):
                duty_labels = dict(user._fields["agent_duty_status"].selection)
                desc = user.agent_duty_status_reason or duty_labels.get(user.agent_duty_status) or user.agent_duty_status
                user.display_name = f"{user.display_name} ({desc})"

    @api.depends("agent_manual_duty_status", "is_on_leave")
    def _compute_agent_duty_status(self):
        leave_map = self._get_leave_status_map()
        for user in self:
            # 1. Leave check takes top precedence
            on_leave, leave_desc = leave_map.get(user.id, (False, ""))
            if on_leave:
                user.agent_duty_status = "offline"
                user.agent_duty_status_reason = _("On Time Off: %s") % (leave_desc or _("Leave"))
                continue

            emp = getattr(user.sudo(), "employee_id", None) or (user.sudo().employee_ids[0] if getattr(user.sudo(), "employee_ids", None) else None)
            if not emp:
                user.agent_duty_status = user.agent_manual_duty_status or "available"
                user.agent_duty_status_reason = _("No employee record linked")
                continue

            # 2. Check Attendance (Check-in / Check-out)
            att_state = getattr(emp, "attendance_state", "checked_out")
            if att_state == "checked_out":
                user.agent_duty_status = "offline"
                user.agent_duty_status_reason = _("Offline (Checked Out in Attendance)")
                continue

            if att_state == "checked_in":
                last_att = getattr(emp, "last_attendance_id", None)
                check_in = getattr(last_att, "check_in", None) if last_att else None
                check_in_str = check_in.strftime("%H:%M") if check_in else ""
                manual = user.agent_manual_duty_status or "available"
                if manual == "busy":
                    user.agent_duty_status = "busy"
                    user.agent_duty_status_reason = _("Busy / Handling Call (Checked In)")
                elif manual == "on_break":
                    user.agent_duty_status = "on_break"
                    user.agent_duty_status_reason = _("On Break (Checked In)")
                elif manual == "offline":
                    user.agent_duty_status = "offline"
                    user.agent_duty_status_reason = _("Manually Offline (Checked In)")
                else:
                    user.agent_duty_status = "available"
                    user.agent_duty_status_reason = _("Available / On Duty%s") % (
                        f" (Checked In at {check_in_str})" if check_in_str else ""
                    )
                continue

            # Fallback if employee has no attendance tracking configured
            user.agent_duty_status = user.agent_manual_duty_status or "available"
            user.agent_duty_status_reason = _("Active Duty")

    def _inverse_agent_duty_status(self):
        for user in self:
            user.agent_manual_duty_status = user.agent_duty_status

    def _search_agent_duty_status(self, operator, value):
        users = self.search([("share", "=", False)])
        if operator in ("=", "=="):
            matched = users.filtered(lambda u: u.agent_duty_status == value)
        elif operator in ("!=", "<>"):
            matched = users.filtered(lambda u: u.agent_duty_status != value)
        elif operator == "in":
            matched = users.filtered(lambda u: u.agent_duty_status in value)
        elif operator == "not in":
            matched = users.filtered(lambda u: u.agent_duty_status not in value)
        else:
            matched = users.filtered(lambda u: u.agent_duty_status == value)
        return [("id", "in", matched.ids)]

    def _is_contact_center_frontline_only(self):
        """Returns True if user is exclusively Contact Center Frontline (no higher management or branch roles)."""
        self.ensure_one()
        is_cc_fl = (
            self.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
            or getattr(self, "helpdesk_role", "") in ("contact_center_front_line", "contact_center")
        )
        if not is_cc_fl:
            return False
        has_higher = (
            self.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
            or self.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
            or self.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
            or self.has_group("bunna_helpdesk.group_helpdesk_back_line")
            or self.has_group("bunna_helpdesk.group_helpdesk_team_leader")
            or self.has_group("bunna_helpdesk.group_helpdesk_director")
            or self.has_group("bunna_helpdesk.group_helpdesk_manager")
            or self.has_group("bunna_helpdesk.group_helpdesk_executive")
            or self._is_admin()
            or getattr(self, "helpdesk_role", "") in (
                "contact_center_back_line", "contact_center_team_leader", "contact_center_director",
                "back_line", "team_leader", "directorate", "director", "admin", "manager"
            )
        )
        is_branch_fl = (
            getattr(self, "helpdesk_role", "") == "front_line"
            and not (self.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line") and getattr(self, "helpdesk_role", "") == "contact_center_front_line")
        )
        return not has_higher and not is_branch_fl

    def _is_contact_center_frontline_or_backline_only(self):
        """Returns True if user has Contact Center Frontline or Contact Center Backline privilege (no TL/Director/Manager roles)."""
        self.ensure_one()
        is_cc_agent = (
            self.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
            or self.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
            or getattr(self, "helpdesk_role", "") in ("contact_center_front_line", "contact_center", "contact_center_back_line")
        )
        if not is_cc_agent:
            return False
        if self.id in (1, 2):
            return False
        has_higher = (
            self.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
            or self.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
            or self.has_group("bunna_helpdesk.group_helpdesk_team_leader")
            or self.has_group("bunna_helpdesk.group_helpdesk_director")
            or self.has_group("bunna_helpdesk.group_helpdesk_manager")
            or self.has_group("bunna_helpdesk.group_helpdesk_executive")
            or getattr(self, "helpdesk_role", "") in (
                "contact_center_team_leader", "contact_center_director",
                "team_leader", "directorate", "director", "admin", "manager",
                "deputy_chief", "deputy_cto", "chief", "cido", "ceo",
            )
        )
        return not has_higher

    @tools.ormcache("self.id")
    def _get_helpdesk_role_flags_tuple(self):
        """Return sorted tuple of active Helpdesk role keys derived from user groups."""
        self.ensure_one()
        flags = []
        if self._is_admin() or self.has_group("bunna_helpdesk.group_helpdesk_manager"):
            flags.append("admin")
        if self.has_group("bunna_helpdesk.group_helpdesk_contact_center_director"):
            flags.append("cc_dir")
        if self.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader"):
            flags.append("cc_tl")
        if self.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line"):
            flags.append("cc_bl")
        if self.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line") or self.has_group("bunna_helpdesk.group_helpdesk_contact_center"):
            flags.append("cc_fl")
        if self.has_group("bunna_helpdesk.group_helpdesk_ceo"):
            flags.append("ceo")
        if self.has_group("bunna_helpdesk.group_helpdesk_chief"):
            flags.append("chief")
        if self.has_group("bunna_helpdesk.group_helpdesk_deputy_chief") or self.has_group("bunna_helpdesk.group_helpdesk_executive"):
            flags.append("deputy")
        if self.has_group("bunna_helpdesk.group_helpdesk_director"):
            flags.append("dir")
        if self.has_group("bunna_helpdesk.group_helpdesk_team_leader"):
            flags.append("tl")
        if self.has_group("bunna_helpdesk.group_helpdesk_back_line"):
            flags.append("bl")
        if self.has_group("bunna_helpdesk.group_helpdesk_front_line"):
            flags.append("fl")
        return tuple(flags)

    def _get_helpdesk_role_flags(self):
        self.ensure_one()
        return set(self._get_helpdesk_role_flags_tuple())

    @tools.ormcache("self.id")
    def _get_user_active_emp_ids_cached(self):
        self.ensure_one()
        Emp = self.env["hr.employee"].sudo()
        emps = Emp.search([("user_id", "=", self.id), ("active", "=", True)])
        if not emps and getattr(self.sudo(), "employee_ids", False):
            emps = self.sudo().employee_ids.filtered(lambda e: e.active)
        return tuple(sorted(emps.ids))

    @tools.ormcache("self.id")
    def _get_user_base_ou_ids_cached(self):
        """Return (managed_ou_ids | default_operating_unit_id) for this user."""
        self.ensure_one()
        OU = self.env["operating.unit"].sudo()
        emp_ids = self._get_user_active_emp_ids_cached()
        ou_dom = [("active", "=", True), ("manager_id.user_id", "=", self.id)]
        if emp_ids:
            ou_dom = [("active", "=", True), "|", ("manager_id", "in", list(emp_ids)), ("manager_id.user_id", "=", self.id)]
        base_ous = OU.search(ou_dom)
        if self.sudo().default_operating_unit_id and self.sudo().default_operating_unit_id.active:
            base_ous |= self.sudo().default_operating_unit_id
        elif emp_ids:
            Emp = self.env["hr.employee"].sudo()
            for emp in Emp.browse(list(emp_ids)):
                if getattr(emp, "default_operating_unit_id", False) and emp.default_operating_unit_id.active:
                    base_ous |= emp.default_operating_unit_id
                elif getattr(emp, "operating_unit_id", False) and emp.operating_unit_id.active:
                    base_ous |= emp.operating_unit_id
        return tuple(sorted(base_ous.ids))

    def _get_descendant_ou_ids_tuple(self, seed_ou_ids, include_base=True):
        """Traverse operating.unit.parent_unit downward (active units only)."""
        seed = [int(x) for x in (seed_ou_ids or ()) if x]
        if not seed:
            return ()
        OU = self.env["operating.unit"].sudo()
        all_ids = set(seed)
        frontier = list(seed)
        while frontier:
            children = OU.search([
                ("active", "=", True),
                ("parent_unit", "in", frontier),
                ("id", "not in", list(all_ids)),
            ])
            if not children:
                break
            all_ids.update(children.ids)
            frontier = children.ids
        if not include_base:
            all_ids -= set(seed)
        return tuple(sorted(all_ids))

    @tools.ormcache("self.id")
    def _get_hr_subordinate_emp_ids_cached(self):
        """All direct & indirect active hr.employee IDs under this user via Manager (parent_id), excluding self."""
        self.ensure_one()
        emp_ids = self._get_user_active_emp_ids_cached()
        if not emp_ids:
            return ()
        desc = set(self.env["hr.employee"].sudo()._get_org_chart_descendant_emp_ids(list(emp_ids)))
        desc -= set(emp_ids)
        return tuple(sorted(desc))

    @tools.ormcache("self.id")
    def _get_subordinate_user_tiers_cached(self):
        """Return (all_sub_uids, fl_sub_uids, bl_sub_uids) along hr.employee.parent_id."""
        self.ensure_one()
        sub_emp_ids = self._get_hr_subordinate_emp_ids_cached()
        if not sub_emp_ids:
            return ((), (), ())
        sub_users = (
            self.env["hr.employee"]
            .sudo()
            .browse(list(sub_emp_ids))
            .mapped("user_id")
            .filtered(lambda u: u.active and not u.share and u.id not in (1, 2) and u.id != self.id)
        )
        all_uids = sorted(sub_users.ids)
        fl_uids = []
        bl_uids = []
        for su in sub_users:
            rflags = su._get_helpdesk_role_flags()
            has_higher_than_fl = bool(rflags & {"bl", "cc_bl", "tl", "cc_tl", "dir", "cc_dir", "deputy", "chief", "ceo", "admin"})
            has_higher_than_bl = bool(rflags & {"tl", "cc_tl", "dir", "cc_dir", "deputy", "chief", "ceo", "admin"})
            if ("fl" in rflags or "cc_fl" in rflags) and not has_higher_than_fl:
                fl_uids.append(su.id)
            elif ("bl" in rflags or "cc_bl" in rflags) and not has_higher_than_bl:
                bl_uids.append(su.id)
        return (tuple(all_uids), tuple(sorted(fl_uids)), tuple(sorted(bl_uids)))

    @tools.ormcache("self.id", "ou_ids_tuple")
    def _get_ou_division_coach_ids_cached(self, ou_ids_tuple):
        """Return Division Coach / Sub-Service Provider employee IDs within ou_ids_tuple."""
        ou_list = [int(x) for x in (ou_ids_tuple or ()) if x]
        if not ou_list:
            return ()
        coach_ids = set()
        Emp = self.env["hr.employee"].sudo()
        if hasattr(Emp, "_get_ou_division_coach_entries"):
            for entry in Emp._get_ou_division_coach_entries(operating_unit_ids=ou_list):
                if entry.get("coach_id"):
                    coach_ids.add(entry["coach_id"])
        if "helpdesk.service" in self.env:
            coach_ids.update(
                self.env["helpdesk.service"]
                .sudo()
                .search([
                    ("sub_service_provider_id", "!=", False),
                    "|",
                    ("operating_unit_id", "in", ou_list),
                    ("parent_operating_unit_id", "in", ou_list),
                ])
                .mapped("sub_service_provider_id")
                .ids
            )
        if "helpdesk.service.sub.category" in self.env:
            coach_ids.update(
                self.env["helpdesk.service.sub.category"]
                .sudo()
                .search([
                    ("sub_service_provider_id", "!=", False),
                    ("service_id.operating_unit_id", "in", ou_list),
                ])
                .mapped("sub_service_provider_id")
                .ids
            )
        if "helpdesk.ticket" in self.env:
            coach_ids.update(
                self.env["helpdesk.ticket"]
                .sudo()
                .search([
                    ("sub_service_provider_coach_id", "!=", False),
                    "|",
                    ("operating_unit_id", "in", ou_list),
                    ("directorate_operating_unit_id", "in", ou_list),
                ])
                .mapped("sub_service_provider_coach_id")
                .ids
            )
        for policy_model in ("helpdesk.ola", "helpdesk.sla"):
            if policy_model in self.env:
                coach_ids.update(
                    self.env[policy_model]
                    .sudo()
                    .search([
                        ("sub_service_provider_coach_id", "!=", False),
                        "|",
                        ("operating_unit_id", "in", ou_list),
                        ("providing_team_id", "in", ou_list),
                    ])
                    .mapped("sub_service_provider_coach_id")
                    .ids
                )
        return tuple(sorted(coach_ids))

    @tools.ormcache("ou_ids_tuple")
    def _get_ou_member_user_ids_cached(self, ou_ids_tuple):
        """Return active internal user IDs whose managed/default Operating Units intersect ou_ids_tuple."""
        ou_list = [int(x) for x in (ou_ids_tuple or ()) if x]
        if not ou_list:
            return ()
        ou_set = set(ou_list)
        Users = self.env["res.users"].sudo()
        Emp = self.env["hr.employee"].sudo()
        OU = self.env["operating.unit"].sudo()

        matched = set()
        # 1. Managers of these OUs
        mgr_emps = OU.browse(ou_list).mapped("manager_id")
        for u in mgr_emps.mapped("user_id").filtered(lambda u: u.active and not u.share and u.id not in (1, 2)):
            matched.add(u.id)

        # 2. Users whose default_operating_unit_id is in ou_set
        for u in Users.search([
            ("active", "=", True),
            ("share", "=", False),
            ("id", "not in", (1, 2)),
            ("default_operating_unit_id", "in", ou_list),
        ]):
            matched.add(u.id)

        # 3. Employees whose default_operating_unit_id is in ou_set when linked user has no default OU
        for emp in Emp.search([
            ("active", "=", True),
            ("user_id", "!=", False),
            ("user_id.active", "=", True),
            ("user_id.share", "=", False),
            ("user_id", "not in", (1, 2)),
            "|",
            ("default_operating_unit_id", "in", ou_list),
            ("operating_unit_id", "in", ou_list),
        ]):
            u = emp.user_id
            if not u.default_operating_unit_id or u.default_operating_unit_id.id in ou_set:
                matched.add(u.id)

        return tuple(sorted(matched))

    def _get_role_ou_scope(self, role_key):
        """Compute Operating Unit IDs tuple for a specific role."""
        self.ensure_one()
        base_ous = self._get_user_base_ou_ids_cached()
        if role_key in ("dir", "deputy", "chief"):
            return self._get_descendant_ou_ids_tuple(base_ous, include_base=True)
        if role_key == "ceo":
            seed = set(base_ous)
            sub_emp_ids = self._get_hr_subordinate_emp_ids_cached()
            if sub_emp_ids:
                Emp = self.env["hr.employee"].sudo()
                OU = self.env["operating.unit"].sudo()
                for emp in Emp.browse(list(sub_emp_ids)):
                    u = emp.user_id
                    if u and u.default_operating_unit_id and u.default_operating_unit_id.active:
                        seed.add(u.default_operating_unit_id.id)
                    elif getattr(emp, "default_operating_unit_id", False) and emp.default_operating_unit_id.active:
                        seed.add(emp.default_operating_unit_id.id)
                managed = OU.search([("active", "=", True), ("manager_id", "in", list(sub_emp_ids))])
                seed.update(managed.ids)
            return self._get_descendant_ou_ids_tuple(tuple(sorted(seed)), include_base=True)
        if role_key == "cc_bl":
            ous = set(base_ous)
            team_ous = self.sudo().helpdesk_team_ids.mapped("operating_unit_id").filtered("active").ids
            ous.update(team_ous)
            return tuple(sorted(ous))
        return base_ous

    @staticmethod
    def _combine_or_domains(clauses):
        if not clauses:
            return [(0, "=", 1)]
        if len(clauses) == 1:
            return list(clauses)
        return ["|"] * (len(clauses) - 1) + list(clauses)

    @tools.ormcache("ou_ids_tuple")
    def _get_ou_team_ids_cached(self, ou_ids_tuple):
        if not ou_ids_tuple:
            return ()
        return tuple(
            sorted(
                self.env["helpdesk.ticket.team"]
                .sudo()
                .search([("operating_unit_id", "in", list(ou_ids_tuple))])
                .ids
            )
        )

    @tools.ormcache()
    def _get_no_ou_team_ids_cached(self):
        return tuple(
            sorted(
                self.env["helpdesk.ticket.team"]
                .sudo()
                .search([("operating_unit_id", "=", False)])
                .ids
            )
        )

    def _get_ou_ticket_clauses(self, ou_ids):
        if not ou_ids:
            return []
        ou_tuple = tuple(sorted(ou_ids))
        ou_list = list(ou_tuple)
        clauses = [
            ("operating_unit_id", "in", ou_list),
            ("parent_operating_unit_id", "in", ou_list),
            ("directorate_operating_unit_id", "in", ou_list),
            ("executive_operating_unit_id", "in", ou_list),
        ]
        team_ids = self._get_ou_team_ids_cached(ou_tuple)
        if team_ids:
            clauses.append(("team_id", "in", list(team_ids)))
        return clauses

    # ── Per-Role Record Rule Domains for helpdesk.ticket ──────────────────────

    @tools.ormcache("self.id")
    def _get_internal_user_fallback_ticket_domain(self):
        """Used on base.group_user so Helpdesk users are never widened by base.group_user."""
        self.ensure_one()
        if self._get_helpdesk_role_flags_tuple():
            return [(0, "=", 1)]
        return ["|", ("create_uid", "=", self.id), ("user_id", "=", self.id)]

    @tools.ormcache("self.id")
    def _get_cc_frontline_ticket_domain(self):
        """1. Contact Center Frontline: tickets they created or are assigned to them."""
        self.ensure_one()
        if self._get_helpdesk_role_flags() & {"admin", "cc_bl", "cc_tl", "cc_dir"}:
            return [(0, "=", 1)]
        clauses = [("create_uid", "=", self.id), ("user_id", "=", self.id)]
        emp_ids = self._get_user_active_emp_ids_cached()
        if emp_ids:
            clauses.append(("contact_center_agent_id", "in", list(emp_ids)))
        return self._combine_or_domains(clauses)

    @tools.ormcache("self.id")
    def _get_other_frontline_ticket_domain(self):
        """1 (Other Units). Frontline: only tickets assigned to them within their own division."""
        self.ensure_one()
        if self._get_helpdesk_role_flags() & {
            "admin", "cc_bl", "cc_tl", "cc_dir", "bl", "tl", "dir", "deputy", "chief", "ceo"
        }:
            return [(0, "=", 1)]
        base_ous = self._get_user_base_ou_ids_cached()
        emp_ids = self._get_user_active_emp_ids_cached()
        domain = [("user_id", "=", self.id)]
        if base_ous:
            ou_tuple = tuple(sorted(base_ous))
            ou_list = list(ou_tuple)
            team_ids = self._get_ou_team_ids_cached(ou_tuple)
            if team_ids:
                domain += [
                    "|",
                    ("operating_unit_id", "in", ou_list),
                    "&",
                    ("operating_unit_id", "=", False),
                    ("team_id", "in", list(team_ids)),
                ]
            else:
                domain.append(("operating_unit_id", "in", ou_list))
        else:
            domain.append(("operating_unit_id", "=", False))
            no_ou_teams = self._get_no_ou_team_ids_cached()
            if no_ou_teams:
                domain += ["|", ("team_id", "=", False), ("team_id", "in", list(no_ou_teams))]
            else:
                domain.append(("team_id", "=", False))
        if emp_ids:
            Emp = self.env["hr.employee"].sudo()
            coach_ids = {cid for cid in Emp.browse(list(emp_ids)).mapped("coach_id").ids if cid} | set(emp_ids)
            if coach_ids:
                domain += [
                    "|",
                    ("sub_service_provider_coach_id", "=", False),
                    ("sub_service_provider_coach_id", "in", sorted(coach_ids)),
                ]
        return domain

    @tools.ormcache("self.id")
    def _get_other_backline_ticket_domain(self):
        """2 (Other Units). Backline: their assigned tickets, plus the frontline users under them and their tickets."""
        self.ensure_one()
        if self._get_helpdesk_role_flags() & {
            "admin", "cc_bl", "cc_tl", "cc_dir", "tl", "dir", "deputy", "chief", "ceo"
        }:
            return [(0, "=", 1)]
        _all_sub, fl_sub, _bl_sub = self._get_subordinate_user_tiers_cached()
        allowed_uids = sorted({self.id} | set(fl_sub))
        return [("user_id", "in", allowed_uids)]

    @tools.ormcache("self.id")
    def _get_other_team_leader_ticket_domain(self):
        """3 (Other Units). Team Leader: their assigned tickets, plus the frontline and backline users they coach and their tickets."""
        self.ensure_one()
        if self._get_helpdesk_role_flags() & {
            "admin", "cc_bl", "cc_tl", "cc_dir", "dir", "deputy", "chief", "ceo"
        }:
            return [(0, "=", 1)]
        _all_sub, fl_sub, bl_sub = self._get_subordinate_user_tiers_cached()
        allowed_uids = sorted({self.id} | set(fl_sub) | set(bl_sub))
        return [("user_id", "in", allowed_uids)]

    @tools.ormcache("self.id")
    def _get_director_ticket_domain(self):
        """4 (Other Units). Director: tickets of their OU and all its divisions + all direct & indirect subordinates."""
        self.ensure_one()
        if self._get_helpdesk_role_flags() & {
            "admin", "cc_bl", "cc_tl", "cc_dir", "deputy", "chief", "ceo"
        }:
            return [(0, "=", 1)]
        dir_ous = self._get_role_ou_scope("dir")
        div_coaches = self._get_ou_division_coach_ids_cached(dir_ous)
        all_sub_uids, _fl, _bl = self._get_subordinate_user_tiers_cached()
        uid_list = sorted({self.id} | set(all_sub_uids))

        clauses = list(self._get_ou_ticket_clauses(dir_ous))
        if div_coaches:
            coach_list = list(div_coaches)
            clauses.extend([
                ("sub_service_provider_coach_id", "in", coach_list),
                ("service_sub_service_provider_id", "in", coach_list),
            ])
        clauses.extend([
            ("user_id", "in", uid_list),
            ("create_uid", "in", uid_list),
            ("escalated_to_user_id", "in", uid_list),
            ("escalated_to_level_3_user_id", "in", uid_list),
        ])
        return self._combine_or_domains(clauses)

    @tools.ormcache("self.id")
    def _get_deputy_ticket_domain(self):
        """5 (Other Units). Deputy: their child operating units, with those units' users and tickets."""
        self.ensure_one()
        if self._get_helpdesk_role_flags() & {
            "admin", "cc_bl", "cc_tl", "cc_dir", "chief", "ceo"
        }:
            return [(0, "=", 1)]
        dep_ous = self._get_role_ou_scope("deputy")
        dep_ou_uids = self._get_ou_member_user_ids_cached(dep_ous)
        all_sub_uids, _fl, _bl = self._get_subordinate_user_tiers_cached()
        uid_list = sorted({self.id} | set(dep_ou_uids) | set(all_sub_uids))
        div_coaches = self._get_ou_division_coach_ids_cached(dep_ous)

        clauses = list(self._get_ou_ticket_clauses(dep_ous))
        if div_coaches:
            coach_list = list(div_coaches)
            clauses.extend([
                ("sub_service_provider_coach_id", "in", coach_list),
                ("service_sub_service_provider_id", "in", coach_list),
            ])
        clauses.extend([
            ("user_id", "in", uid_list),
            ("create_uid", "in", uid_list),
            ("escalated_to_user_id", "in", uid_list),
            ("escalated_to_level_3_user_id", "in", uid_list),
        ])
        return self._combine_or_domains(clauses)

    @tools.ormcache("self.id")
    def _get_chief_ticket_domain(self):
        """6 (Other Units). Chief: all descendant units, users and tickets."""
        self.ensure_one()
        if self._get_helpdesk_role_flags() & {"admin", "cc_bl", "cc_tl", "cc_dir", "ceo"}:
            return [(0, "=", 1)]
        chief_ous = self._get_role_ou_scope("chief")
        chief_ou_uids = self._get_ou_member_user_ids_cached(chief_ous)
        all_sub_uids, _fl, _bl = self._get_subordinate_user_tiers_cached()
        uid_list = sorted({self.id} | set(chief_ou_uids) | set(all_sub_uids))
        div_coaches = self._get_ou_division_coach_ids_cached(chief_ous)

        clauses = list(self._get_ou_ticket_clauses(chief_ous))
        if div_coaches:
            coach_list = list(div_coaches)
            clauses.extend([
                ("sub_service_provider_coach_id", "in", coach_list),
                ("service_sub_service_provider_id", "in", coach_list),
            ])
        clauses.extend([
            ("user_id", "in", uid_list),
            ("create_uid", "in", uid_list),
            ("escalated_to_user_id", "in", uid_list),
            ("escalated_to_level_3_user_id", "in", uid_list),
        ])
        return self._combine_or_domains(clauses)

    @tools.ormcache("self.id")
    def _get_ceo_ticket_domain(self):
        """7 (Other Units). CEO: everything under the CEO in the hierarchy."""
        self.ensure_one()
        if self._get_helpdesk_role_flags() & {"admin", "cc_bl", "cc_tl", "cc_dir"}:
            return [(0, "=", 1)]
        ceo_ous = self._get_role_ou_scope("ceo")
        ceo_ou_uids = self._get_ou_member_user_ids_cached(ceo_ous)
        all_sub_uids, _fl, _bl = self._get_subordinate_user_tiers_cached()
        uid_list = sorted({self.id} | set(ceo_ou_uids) | set(all_sub_uids))
        div_coaches = self._get_ou_division_coach_ids_cached(ceo_ous)

        clauses = list(self._get_ou_ticket_clauses(ceo_ous))
        if div_coaches:
            coach_list = list(div_coaches)
            clauses.extend([
                ("sub_service_provider_coach_id", "in", coach_list),
                ("service_sub_service_provider_id", "in", coach_list),
            ])
        clauses.extend([
            ("user_id", "in", uid_list),
            ("create_uid", "in", uid_list),
            ("escalated_to_user_id", "in", uid_list),
            ("escalated_to_level_3_user_id", "in", uid_list),
        ])
        return self._combine_or_domains(clauses)

    # ── Operating Unit, Team & User Visibility Unions ─────────────────────────

    @tools.ormcache("self.id")
    def _get_helpdesk_visible_ou_scope_cached(self):
        """Return (has_all_ous, ou_ids_tuple) as the union across all user Helpdesk roles."""
        self.ensure_one()
        rflags = self._get_helpdesk_role_flags()
        if rflags & {"admin", "cc_tl", "cc_dir"}:
            return (True, ())
        ou_ids = set()
        if "ceo" in rflags:
            ou_ids.update(self._get_role_ou_scope("ceo"))
        if "chief" in rflags:
            ou_ids.update(self._get_role_ou_scope("chief"))
        if "deputy" in rflags:
            ou_ids.update(self._get_role_ou_scope("deputy"))
        if "dir" in rflags:
            ou_ids.update(self._get_role_ou_scope("dir"))
        if "cc_bl" in rflags:
            ou_ids.update(self._get_role_ou_scope("cc_bl"))
        if rflags & {"tl", "bl", "fl", "cc_fl"}:
            ou_ids.update(self._get_user_base_ou_ids_cached())
        return (False, tuple(sorted(ou_ids)))

    @tools.ormcache("self.id")
    def _get_helpdesk_ou_rule_domain(self):
        """Record-rule domain on operating.unit for Helpdesk users."""
        self.ensure_one()
        has_all, ou_ids = self._get_helpdesk_visible_ou_scope_cached()
        if has_all:
            return [(1, "=", 1)]
        if ou_ids:
            return [("id", "in", list(ou_ids))]
        return [(0, "=", 1)]

    @tools.ormcache("self.id")
    def _get_helpdesk_team_rule_domain(self):
        """Record-rule domain on helpdesk.ticket.team for Helpdesk users."""
        self.ensure_one()
        has_all, ou_ids = self._get_helpdesk_visible_ou_scope_cached()
        if has_all:
            return ["|", ("visibility", "!=", "private"), ("user_ids", "in", [self.id])]
        rflags = self._get_helpdesk_role_flags()
        clauses = [("user_id", "=", self.id), ("user_ids", "in", [self.id])]
        if "cc_bl" in rflags and self.sudo().helpdesk_team_ids:
            clauses.append(("id", "in", self.sudo().helpdesk_team_ids.ids))
        if ou_ids:
            clauses.append(("operating_unit_id", "in", list(ou_ids)))
        scope_dom = self._combine_or_domains(clauses)
        return ["&", "|", ("visibility", "!=", "private"), ("user_ids", "in", [self.id])] + scope_dom

    @tools.ormcache("self.id")
    def _get_helpdesk_cc_backline_team_fl_user_ids_cached(self):
        """CC Frontline users belonging to the CC Backline user's team(s)."""
        self.ensure_one()
        Team = self.env["helpdesk.ticket.team"].sudo()
        teams = self.sudo().helpdesk_team_ids
        if not teams:
            base_ous = self._get_user_base_ou_ids_cached()
            dom = ["|", ("user_ids", "in", [self.id]), ("user_id", "=", self.id)]
            if base_ous:
                dom = ["|", ("operating_unit_id", "in", list(base_ous))] + dom
            teams = Team.search(dom)
        candidates = (teams.mapped("user_ids") | teams.mapped("frontend_user_ids")).filtered(
            lambda u: u.active and not u.share and u.id not in (1, 2)
        )
        fl_ids = [u.id for u in candidates if u._is_contact_center_frontline_only()]
        return tuple(sorted(fl_ids))

    @tools.ormcache("self.id")
    def _get_helpdesk_visible_user_ids_cached(self):
        """Return tuple of visible user IDs (union across all held Helpdesk roles) or None for all."""
        self.ensure_one()
        rflags = self._get_helpdesk_role_flags()
        if "admin" in rflags:
            return None

        visible = {self.id}
        all_sub_uids, fl_sub_uids, bl_sub_uids = self._get_subordinate_user_tiers_cached()

        if "cc_dir" in rflags or "cc_tl" in rflags:
            visible.update(all_sub_uids)
        if "cc_bl" in rflags:
            visible.update(self._get_helpdesk_cc_backline_team_fl_user_ids_cached())
        if "ceo" in rflags:
            visible.update(all_sub_uids)
            visible.update(self._get_ou_member_user_ids_cached(self._get_role_ou_scope("ceo")))
        if "chief" in rflags:
            visible.update(all_sub_uids)
            visible.update(self._get_ou_member_user_ids_cached(self._get_role_ou_scope("chief")))
        if "deputy" in rflags:
            visible.update(all_sub_uids)
            visible.update(self._get_ou_member_user_ids_cached(self._get_role_ou_scope("deputy")))
        if "dir" in rflags:
            visible.update(all_sub_uids)
            visible.update(self._get_ou_member_user_ids_cached(self._get_role_ou_scope("dir")))
        if "tl" in rflags:
            visible.update(fl_sub_uids)
            visible.update(bl_sub_uids)
        if "bl" in rflags:
            visible.update(fl_sub_uids)

        return tuple(sorted(visible))

    def _get_helpdesk_visible_user_ids(self):
        """Return sorted list of visible internal user IDs for Helpdesk (or all if Admin)."""
        res = set()
        for u in self:
            vis = u._get_helpdesk_visible_user_ids_cached()
            if vis is None:
                return (
                    self.env["res.users"]
                    .sudo()
                    .search([("active", "=", True), ("share", "=", False), ("id", "not in", (1, 2))], order="name")
                    .ids
                )
            res.update(vis)
        return sorted(res)

    @tools.ormcache("self.id", "include_children")
    def _get_single_user_helpdesk_ou_ids(self, include_children=True):
        self.ensure_one()
        if include_children:
            has_all, ou_ids = self._get_helpdesk_visible_ou_scope_cached()
            if has_all:
                return tuple(sorted(self.env["operating.unit"].sudo().search([("active", "=", True)]).ids))
            return ou_ids
        return self._get_user_base_ou_ids_cached()

    def _get_helpdesk_operating_unit_ids(self, include_children=True):
        """Returns Operating Unit IDs accessible to this user per role hierarchy."""
        res = set()
        for u in self:
            res.update(u._get_single_user_helpdesk_ou_ids(include_children=include_children))
        return list(res)

    def _is_helpdesk_global_access_role(self):
        """Return True for Helpdesk Administrator and Contact Center Backline/TL/Director."""
        self.ensure_one()
        rflags = self._get_helpdesk_role_flags()
        return bool(rflags & {"admin", "cc_bl", "cc_tl", "cc_dir"})

    @tools.ormcache("self.id")
    def _get_single_user_helpdesk_access_scope(self):
        """Return (is_scoped, ou_ids_tuple, user_ids_tuple, emp_ids_tuple) aligned with role rules."""
        self.ensure_one()
        rflags = self._get_helpdesk_role_flags()
        emp_ids = self._get_user_active_emp_ids_cached()
        is_global = bool(rflags & {"admin", "cc_bl", "cc_tl", "cc_dir"})
        has_all, ou_ids = self._get_helpdesk_visible_ou_scope_cached()
        if has_all and is_global:
            return (False, (), (self.id,), emp_ids)
        vis_uids = self._get_helpdesk_visible_user_ids_cached()
        user_tuple = vis_uids if vis_uids is not None else (self.id,)
        vis_emp_ids = set(emp_ids)
        if user_tuple:
            vis_emp_ids.update(
                self.env["hr.employee"].sudo().search([("user_id", "in", list(user_tuple)), ("active", "=", True)]).ids
            )
        if ou_ids and rflags & {"dir", "deputy", "chief", "ceo"}:
            vis_emp_ids.update(self._get_ou_division_coach_ids_cached(ou_ids))
        return (not is_global, ou_ids, user_tuple, tuple(sorted(vis_emp_ids)))

    def _is_helpdesk_coach_or_ssp_scoped(self):
        return any(u._get_single_user_helpdesk_access_scope()[0] for u in self)

    def _get_helpdesk_access_ou_ids(self):
        res = set()
        for u in self:
            res.update(u._get_single_user_helpdesk_access_scope()[1])
        return list(res)

    def _get_helpdesk_access_user_ids(self):
        res = set()
        for u in self:
            res.update(u._get_single_user_helpdesk_access_scope()[2])
        return list(res)

    @tools.ormcache("self.id")
    def _get_single_user_helpdesk_team_ids(self):
        self.ensure_one()
        has_all, ou_ids = self._get_helpdesk_visible_ou_scope_cached()
        if has_all:
            return tuple(self.env["helpdesk.ticket.team"].sudo().search([("active", "=", True)]).ids)
        team_ids = set(self.sudo().helpdesk_team_ids.ids)
        if ou_ids:
            team_ids.update(
                self.env["helpdesk.ticket.team"]
                .sudo()
                .search([("operating_unit_id", "in", list(ou_ids))])
                .ids
            )
        return tuple(sorted(team_ids))

    def _get_helpdesk_access_team_ids(self):
        res = set()
        for u in self:
            res.update(u._get_single_user_helpdesk_team_ids())
        return list(res)

    def _get_helpdesk_access_emp_ids(self):
        res = set()
        for u in self:
            res.update(u._get_single_user_helpdesk_access_scope()[3])
        return list(res)

    def _is_exact_contact_center_backline(self):
        """Return True when the user's Helpdesk role is specifically Contact Center Backline
        (not Contact Center Team Leader, Contact Center Director, or Helpdesk Admin).
        """
        self.ensure_one()
        rflags = self._get_helpdesk_role_flags()
        return "cc_bl" in rflags and not bool(rflags & {"cc_tl", "cc_dir", "admin"})

    @tools.ormcache("self.id")
    def _get_my_team_unit_ids_cached(self):
        """Return tuple of active operating.unit IDs ('team units') of employees directly coached by this user (1 level only)."""
        self.ensure_one()
        Emp = self.env["hr.employee"].sudo()
        OU = self.env["operating.unit"].sudo()

        my_emps = Emp.search([("user_id", "=", self.id), ("active", "=", True)])
        if not my_emps and getattr(self.sudo(), "employee_ids", False):
            my_emps = self.sudo().employee_ids.filtered(lambda e: e.active)
        if not my_emps:
            return ()

        # Strictly 1 level down via hr.employee.coach_id (exclude self-coaching)
        coached_emps = Emp.search([
            ("coach_id", "in", my_emps.ids),
            ("id", "not in", my_emps.ids),
            ("active", "=", True),
        ])
        if not coached_emps:
            return ()

        managed_by_emp = {}
        for ou in OU.search([("manager_id", "in", coached_emps.ids), ("active", "=", True)]):
            managed_by_emp.setdefault(ou.manager_id.id, set()).add(ou.id)

        team_ou_ids = set()
        for cemp in coached_emps:
            c_ous = set(managed_by_emp.get(cemp.id, ()))
            def_ou = getattr(cemp, "default_operating_unit_id", False)
            if def_ou and def_ou.active:
                c_ous.add(def_ou.id)
            op_ou = getattr(cemp, "operating_unit_id", False)
            if op_ou and op_ou.active:
                c_ous.add(op_ou.id)
            if getattr(cemp, "operating_unit_ids", False):
                c_ous.update(cemp.operating_unit_ids.filtered("active").ids)

            if not c_ous and cemp.user_id and cemp.user_id.active and not cemp.user_id.share:
                u_sudo = cemp.user_id.sudo()
                if getattr(u_sudo, "default_operating_unit_id", False) and u_sudo.default_operating_unit_id.active:
                    c_ous.add(u_sudo.default_operating_unit_id.id)
                elif getattr(u_sudo, "assigned_operating_unit_ids", False):
                    c_ous.update(u_sudo.assigned_operating_unit_ids.filtered("active").ids)
            team_ou_ids.update(c_ous)

        return tuple(sorted(team_ou_ids))

    def _get_my_team_unit_ids(self):
        """Return tuple of active operating.unit IDs for the current user's 1-level coached team units."""
        res = set()
        for u in self:
            res.update(u._get_my_team_unit_ids_cached())
        return tuple(sorted(res))

    def _get_my_team_ticket_domain(self, target_ou_ids=None, target_team_ids=None):
        """Server-side domain for 'My Team': direct operating_unit_id / team_id of 1-level coached employees' OUs.

        Matches only direct unit links (operating_unit_id or operating_unit_id=False + team_id) so child
        branches are never leaked through ancestor fields (parent_operating_unit_id / directorate_operating_unit_id).
        Returns [('id', '=', 0)] when coaching no one or when no matching team unit exists.
        """
        self.ensure_one()
        my_ou_ids = set(self._get_my_team_unit_ids_cached())
        if not my_ou_ids:
            return [("id", "=", 0)]
        allowed_ous = sorted(my_ou_ids & set(target_ou_ids)) if target_ou_ids is not None else sorted(my_ou_ids)
        if not allowed_ous:
            return [("id", "=", 0)]
        ou_tuple = tuple(allowed_ous)
        ou_team_ids = list(target_team_ids) if target_team_ids else list(self._get_ou_team_ids_cached(ou_tuple))
        if ou_team_ids:
            return [
                "|",
                ("operating_unit_id", "in", allowed_ous),
                "&",
                ("operating_unit_id", "=", False),
                ("team_id", "in", ou_team_ids),
            ]
        return [("operating_unit_id", "in", allowed_ous)]

    @api.model
    def _get_ou_direct_user_ids(self, ou_ids, exclude_cc_backline=False):
        """Return active internal user IDs directly belonging to `ou_ids` (no ancestor/descendant traversal)."""
        ou_list = sorted({int(x) for x in (ou_ids or []) if x})
        if not ou_list:
            return []

        User = self.env["res.users"].sudo()
        Emp = self.env["hr.employee"].sudo()
        OU = self.env["operating.unit"].sudo()

        matched_uids = set()
        # 1. Managers of the operating units
        for ou in OU.search([("id", "in", ou_list), ("active", "=", True)]):
            u = ou.manager_id.user_id if (ou.manager_id and ou.manager_id.active) else False
            if u and u.active and not u.share and u.id not in (1, 2):
                matched_uids.add(u.id)

        # 2. Employees directly in those operating units
        emp_or = fields.Domain.FALSE
        has_emp_def = "default_operating_unit_id" in Emp._fields and Emp._fields["default_operating_unit_id"].store
        if has_emp_def:
            emp_or |= fields.Domain("default_operating_unit_id", "in", ou_list)
        if "operating_unit_id" in Emp._fields and Emp._fields["operating_unit_id"].store:
            emp_or |= fields.Domain("operating_unit_id", "in", ou_list)
        if "operating_unit_ids" in Emp._fields and Emp._fields["operating_unit_ids"].store:
            m2m_dom = fields.Domain("operating_unit_ids", "in", ou_list)
            if has_emp_def:
                m2m_dom = fields.Domain("default_operating_unit_id", "=", False) & m2m_dom
            emp_or |= m2m_dom
        if emp_or != fields.Domain.FALSE:
            emp_dom = (
                fields.Domain([
                    ("active", "=", True),
                    ("user_id", "!=", False),
                    ("user_id.active", "=", True),
                    ("user_id.share", "=", False),
                ])
                & emp_or
            )
            for emp in Emp.search(list(emp_dom)):
                if emp.user_id.id not in (1, 2):
                    matched_uids.add(emp.user_id.id)

        # 3. Users directly assigned to those operating units
        user_or = fields.Domain.FALSE
        has_u_def = "default_operating_unit_id" in User._fields and User._fields["default_operating_unit_id"].store
        if has_u_def:
            user_or |= fields.Domain("default_operating_unit_id", "in", ou_list)
        if "assigned_operating_unit_ids" in User._fields and User._fields["assigned_operating_unit_ids"].store:
            asg_dom = fields.Domain("assigned_operating_unit_ids", "in", ou_list)
            if has_u_def:
                asg_dom = fields.Domain("default_operating_unit_id", "=", False) & asg_dom
            user_or |= asg_dom
        if user_or != fields.Domain.FALSE:
            user_dom = (
                fields.Domain([("active", "=", True), ("share", "=", False), ("id", "not in", (1, 2))])
                & user_or
            )
            matched_uids.update(User.search(list(user_dom)).ids)

        if not matched_uids:
            return []

        users = User.browse(sorted(matched_uids)).exists().filtered(lambda u: u.active and not u.share and u.id not in (1, 2))
        if exclude_cc_backline:
            users = users.filtered(lambda u: not u._is_exact_contact_center_backline())
        return sorted(users.ids)


