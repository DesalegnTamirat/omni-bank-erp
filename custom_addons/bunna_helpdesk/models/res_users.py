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
        if any(f in vals for f in ("group_ids", "helpdesk_role", "default_operating_unit_id", "assigned_operating_unit_ids", "active", "share", "operating_unit_ids")):
            self.env.registry.clear_cache()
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

    @tools.ormcache("self.id", "include_children")
    def _get_single_user_helpdesk_ou_ids(self, include_children=True):
        self.ensure_one()
        if self._is_contact_center_frontline_only():
            return ()

        user_base_ous = self.assigned_operating_unit_ids | self.default_operating_unit_id
        if not user_base_ous:
            u_sudo = self.sudo()
            emp = getattr(u_sudo, "employee_id", None) or (u_sudo.employee_ids[0] if getattr(u_sudo, "employee_ids", None) else None)
            if emp:
                emp_sudo = emp.sudo()
                if hasattr(emp_sudo, "default_operating_unit_id") and emp_sudo.default_operating_unit_id:
                    user_base_ous |= emp_sudo.default_operating_unit_id
                elif hasattr(emp_sudo, "operating_unit_id") and emp_sudo.operating_unit_id:
                    user_base_ous |= emp_sudo.operating_unit_id
                elif hasattr(emp_sudo, "operating_unit_ids") and emp_sudo.operating_unit_ids:
                    user_base_ous |= emp_sudo.operating_unit_ids
        if not user_base_ous and self.operating_unit_ids:
            user_base_ous |= self.operating_unit_ids

        if not include_children or not user_base_ous:
            return tuple(user_base_ous.ids)

        all_ous = user_base_ous
        current = user_base_ous
        while current:
            children = self.env["operating.unit"].sudo().search([
                ("parent_unit", "in", current.ids),
                ("id", "not in", all_ous.ids)
            ])
            if not children:
                break
            all_ous |= children
            current = children

        return tuple(all_ous.ids)

    def _get_helpdesk_operating_unit_ids(self, include_children=True):
        """Returns all Operating Unit IDs assigned to this user and their linked employee,
        including all child operating units down the hierarchy."""
        res = set()
        for u in self:
            res.update(u._get_single_user_helpdesk_ou_ids(include_children=include_children))
        return list(res)

    def _is_helpdesk_global_access_role(self):
        """Return True ONLY for Helpdesk Administrator and bank-wide Contact Center
        Backline/Team Leader/Director roles.
        Front Line, Back Line, Team Leader, Director, Deputy Chief, Chief, and CEO
        are all scoped strictly by their HR Organizational Chart subordinates.
        """
        self.ensure_one()
        if self._is_admin():
            return True
        for xmlid in (
            "bunna_helpdesk.group_helpdesk_manager",
            "bunna_helpdesk.group_helpdesk_contact_center_back_line",
            "bunna_helpdesk.group_helpdesk_contact_center_team_leader",
            "bunna_helpdesk.group_helpdesk_contact_center_director",
        ):
            if self.has_group(xmlid):
                return True
        return getattr(self, "helpdesk_role", "") in (
            "admin",
            "contact_center_back_line",
            "contact_center_team_leader",
            "contact_center_director",
        )

    @tools.ormcache("self.id")
    def _get_single_user_helpdesk_access_scope(self):
        """Compute HR Organizational Chart access scope for a single user.
        Returns (is_org_scoped, ou_ids_tuple, sub_user_ids_tuple, sub_emp_ids_tuple).
        - Non-global privileges (Front Line, Back Line, Team Leader, Director,
          Deputy Chief, Chief, CEO) see ONLY themselves and their HR Organizational
          Chart descendant subordinates (parent_id / coach_id tree) in both
          Subordinates/Agent Performance views and Tickets views.
        - Pure Contact Center Front Line remains restricted to self only.
        """
        self.ensure_one()
        Emp = self.env["hr.employee"].sudo()

        user_emps = Emp.search([("user_id", "=", self.id), ("active", "=", True)])
        if not user_emps and getattr(self.sudo(), "employee_ids", False):
            user_emps = self.sudo().employee_ids.filtered(lambda e: e.active)

        if self._is_contact_center_frontline_only():
            return (
                True,
                (),
                (self.id,),
                tuple(sorted(user_emps.ids)),
            )

        if not self._is_helpdesk_global_access_role():
            sub_emp_ids = set(Emp._get_org_chart_descendant_emp_ids(user_emps.ids)) if user_emps else set()
            sub_emp_ids.update(user_emps.ids)
            sub_users = (
                Emp.browse(list(sub_emp_ids))
                .mapped("user_id")
                .filtered(lambda u: u.active and not u.share and u.id not in (1, 2))
            ) if sub_emp_ids else self.env["res.users"].browse()
            sub_user_ids = set(sub_users.ids) | {self.id}
            return (
                True,
                (),
                tuple(sorted(sub_user_ids)),
                tuple(sorted(sub_emp_ids)),
            )

        ou_ids = set(self._get_single_user_helpdesk_ou_ids(include_children=True))
        return (
            False,
            tuple(sorted(ou_ids)),
            (self.id,),
            tuple(sorted(user_emps.ids)),
        )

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
        ou_ids = self._get_single_user_helpdesk_access_scope()[1]
        if not ou_ids:
            return ()
        return tuple(
            self.env["helpdesk.ticket.team"]
            .sudo()
            .search([("operating_unit_id", "in", list(ou_ids))])
            .ids
        )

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


