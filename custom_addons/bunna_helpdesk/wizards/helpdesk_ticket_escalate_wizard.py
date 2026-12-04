# -*- coding: utf-8 -*-
import logging
import threading

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)







TARGET_STAGE_ROLES = {
    # Primary Track
    "contact_center_front_line": ("contact_center_front_line", "contact_center"),
    "contact_center_back_line": ("contact_center_back_line",),
    "contact_center_team_leader": ("contact_center_team_leader",),
    "contact_center_director": ("contact_center_director",),
    "contact_center": ("contact_center_front_line", "contact_center"),
    "front_line": ("front_line", "frontend", "support", "officer"),
    "frontend": ("front_line", "frontend", "support", "officer"),
    "back_line": ("back_line", "backend", "fullstack", "database", "qa", "senior_principal"),
    "backend": ("back_line", "backend", "fullstack", "database", "qa", "senior_principal"),
    "peer_backend": ("back_line", "backend", "fullstack", "database", "qa", "senior_principal"),
    "team_leader": ("team_leader", "supervisor", "manager"),
    "line_manager": ("team_leader", "supervisor", "manager"),
    "manager": ("team_leader", "supervisor", "manager"),
    "team_leader_to_deputy_chief": ("deputy_chief", "deputy_cto"),
    "directorate": ("directorate", "director"),
    "director": ("directorate", "director"),
    "deputy_chief": ("deputy_chief", "deputy_cto"),
    "chief": ("chief", "cido"),
    "ceo": ("ceo",),
    # Other Track
    "other_work": None,
    "other_officer": ("front_line", "frontend", "support", "officer"),
    "other_senior_principal": ("back_line", "backend", "fullstack", "database", "qa", "senior_principal"),
    "other_manager_team_leader": ("team_leader", "supervisor", "manager"),
    "other_directorate": ("directorate", "director"),
    "other_deputy_chief_chief": ("deputy_chief", "deputy_cto", "chief", "cido"),
    "other_ceo": ("ceo",),
}



class HelpdeskTicketEscalateWizard(models.TransientModel):

    TYPE_ALIASES = {

        "peer_backend": "back_line",

        "backend": "back_line",

        "frontend": "front_line",

        "line_manager": "team_leader",

        "manager": "team_leader",

        "director": "directorate",

        "deputy_cto": "deputy_chief",

        "cido": "chief",

    }



    @api.model_create_multi

    def create(self, vals_list):

        for vals in vals_list:

            if "escalation_type" in vals:

                raw_type = vals["escalation_type"]

                mapped_primary = self.TYPE_ALIASES.get(raw_type, raw_type)

                journey = vals.get("escalation_journey", "primary_journey")

                if journey == "primary_journey" and "escalation_type_primary" not in vals:

                    if mapped_primary in dict(self.PRIMARY_ESCALATION_SELECTION):

                        vals["escalation_type_primary"] = mapped_primary

                elif journey == "other_work_journey" and "escalation_type_other" not in vals:

                    if raw_type in dict(self.OTHER_ESCALATION_SELECTION):

                        vals["escalation_type_other"] = raw_type

            elif "escalation_type_primary_cc_frontline" in vals and vals.get("escalation_journey", "primary_journey") == "primary_journey":
                vals["escalation_type"] = vals["escalation_type_primary_cc_frontline"]
            elif "escalation_type_primary_cc_backline" in vals and vals.get("escalation_journey", "primary_journey") == "primary_journey":
                vals["escalation_type"] = vals["escalation_type_primary_cc_backline"]
            elif "escalation_type_primary_frontline" in vals and vals.get("escalation_journey", "primary_journey") == "primary_journey":
                vals["escalation_type"] = vals["escalation_type_primary_frontline"]
            elif "escalation_type_primary_cc_team_leader" in vals and vals.get("escalation_journey", "primary_journey") == "primary_journey":
                vals["escalation_type"] = vals["escalation_type_primary_cc_team_leader"]
            elif "escalation_type_primary_non_director" in vals and vals.get("escalation_journey", "primary_journey") == "primary_journey":
                vals["escalation_type"] = vals["escalation_type_primary_non_director"]
            elif "escalation_type_primary" in vals and vals.get("escalation_journey") == "primary_journey":
                vals["escalation_type"] = vals["escalation_type_primary"]
            elif "escalation_type_other_non_director" in vals and vals.get("escalation_journey") == "other_work_journey":
                vals["escalation_type"] = vals["escalation_type_other_non_director"]
            elif "escalation_type_other" in vals and vals.get("escalation_journey") == "other_work_journey":
                vals["escalation_type"] = vals["escalation_type_other"]

        return super().create(vals_list)



    _name = "helpdesk.ticket.escalate.wizard"

    _description = "Escalate Ticket Hierarchically (Bunna Journey Map)"



    ticket_id = fields.Many2one(

        comodel_name="helpdesk.ticket",

        string="Ticket",

        required=True,

    )

    current_user_id = fields.Many2one(

        comodel_name="res.users",

        string="Current Assignee",

        compute="_compute_current_assignee",

        readonly=True,

    )

    current_assignee_name = fields.Char(

        string="Current Assignee Display",

        compute="_compute_current_assignee",

        readonly=True,

    )

    current_role = fields.Char(

        string="Current Assignee Role",

        compute="_compute_current_assignee",

        readonly=True,

    )



    @api.depends("ticket_id", "ticket_id.user_id")

    def _compute_current_assignee(self):

        for wiz in self:

            t = wiz.ticket_id.sudo() if wiz.ticket_id else False

            user = False

            role_str = ""

            name_str = ""

            if t:

                if t.user_id:

                    user = t.user_id

                    name_str = t.user_id.name

                    role_code = t.user_id.helpdesk_role

                    role_str = dict(self.env["res.users"]._fields["helpdesk_role"].selection).get(role_code, role_code or "Specialist / Officer")

                elif t.sudo().contact_center_agent_id:
                    cc_emp = t.sudo().contact_center_agent_id
                    cc_user = cc_emp.user_id or False
                    user = cc_user
                    name_str = f"{cc_emp.name} (Contact Center Agent)"
                    role_code = cc_user.helpdesk_role if cc_user else False
                    role_str = dict(self.env["res.users"]._fields["helpdesk_role"].selection).get(role_code, "Front line / Contact Center Agent") if role_code else "Front line / Contact Center Agent"

                elif t.create_uid and not t.create_uid.share:

                    user = t.create_uid

                    name_str = t.create_uid.name

                    role_code = t.create_uid.helpdesk_role

                    role_str = dict(self.env["res.users"]._fields["helpdesk_role"].selection).get(role_code, role_code or "Front line (Team)")

            if not user and not name_str:

                user = self.env.user

                name_str = self.env.user.name

                role_code = self.env.user.helpdesk_role

                role_str = dict(self.env["res.users"]._fields["helpdesk_role"].selection).get(role_code, role_code or "Front line (Team)")



            wiz.current_user_id = user

            wiz.current_assignee_name = name_str

            wiz.current_role = role_str

    operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Responsible Operating Unit",

        related="ticket_id.operating_unit_id",

        readonly=True,

    )

    escalation_journey = fields.Selection(

        selection=[

            ("primary_journey", "1. Primary Operating Unit Journey Track"),

            ("other_work_journey", "2. Other Operating Unit Journey Track (Cross-Unit Transfer)"),

        ],

        string="Escalation Journey Track",

        default="primary_journey",

        required=True,

        help="Choose between Primary Operating Unit escalation path or transferring to another Operating Unit / Department.",

    )

    hide_other_journey = fields.Boolean(

        string="Hide Other Operating Unit Journey",

        compute="_compute_hide_other_journey",

    )



    @api.depends("ticket_id", "is_contact_center_frontline")
    def _compute_hide_other_journey(self):
        for wiz in self:
            # Contact Center Frontline cannot escalate across operating units
            wiz.hide_other_journey = bool(wiz.is_contact_center_frontline)



    PRIMARY_ESCALATION_SELECTION = [
        ("front_line", "Front line (Level 1)"),
        ("back_line", "Back line (Level 2)"),
        ("team_leader", "Team Leader (Level 3)"),
        ("team_leader_to_deputy_chief", "Team Leader ➔ Deputy Chief (Direct Bypass)"),
        ("directorate", "Directorate (Level 4)"),
        ("deputy_chief", "Deputy Chief (Level 5)"),
        ("chief", "Chief (Level 6)"),
        ("ceo", "CEO (Level 7)"),
    ]

    PRIMARY_ESCALATION_SELECTION_NON_DIRECTOR = [
        ("front_line", "Front line (Level 1)"),
        ("back_line", "Back line (Level 2)"),
        ("team_leader", "Team Leader (Level 3)"),
        ("directorate", "Directorate (Level 4)"),
    ]

    CC_FRONTLINE_PRIMARY_ESCALATION_SELECTION = [
        ("contact_center_back_line", "Contact Center Backline (Level 1)"),
        ("contact_center_team_leader", "Contact Center Team Leader (Level 2)"),
    ]

    CC_BACKLINE_PRIMARY_ESCALATION_SELECTION = [
        ("contact_center_front_line", "Contact Center Front Line"),
        ("contact_center_back_line", "Contact Center Backline (Level 1)"),
        ("contact_center_team_leader", "Contact Center Team Leader (Level 2)"),
        ("contact_center_director", "Contact Center Director (Level 3)"),
    ]

    CC_TEAM_LEADER_PRIMARY_ESCALATION_SELECTION = [
        ("contact_center_director", "Contact Center Director (Level 3)"),
    ]

    REGULAR_FRONTLINE_PRIMARY_ESCALATION_SELECTION = [
        ("back_line", "Back line (Level 2)"),
        ("team_leader", "Team Leader (Level 3)"),
    ]

    FRONTLINE_PRIMARY_ESCALATION_SELECTION = REGULAR_FRONTLINE_PRIMARY_ESCALATION_SELECTION



    OTHER_ESCALATION_SELECTION = [

        ("other_work", "Other Operating Unit / Transfer (Bridge)"),

        ("other_officer", "Other Operating Unit: Front line (Level 1)"),

        ("other_senior_principal", "Other Operating Unit: Back line (Level 2)"),

        ("other_manager_team_leader", "Other Operating Unit: Team Leader (Level 3)"),

        ("other_directorate", "Other Operating Unit: Directorate (Level 4)"),

        ("other_deputy_chief_chief", "Other Operating Unit: Deputy Chief / Chief (Level 5)"),

        ("other_ceo", "Other Operating Unit: CEO (Level 7)"),

    ]



    OTHER_ESCALATION_SELECTION_NON_DIRECTOR = [

        ("other_work", "Other Operating Unit / Transfer (Bridge)"),

        ("other_officer", "Other Operating Unit: Front line (Level 1)"),

        ("other_senior_principal", "Other Operating Unit: Back line (Level 2)"),

        ("other_manager_team_leader", "Other Operating Unit: Team Leader (Level 3)"),

        ("other_directorate", "Other Operating Unit: Directorate (Level 4)"),

    ]



    is_frontline = fields.Boolean(

        string="Is Frontline Privilege",

        compute="_compute_is_frontline",

    )

    is_contact_center_frontline = fields.Boolean(

        string="Is Contact Center Frontline",

        compute="_compute_is_frontline",

    )

    is_regular_frontline = fields.Boolean(

        string="Is Regular Frontline",

        compute="_compute_is_frontline",

    )

    is_contact_center_backline = fields.Boolean(
        string="Is Contact Center Backline",
        compute="_compute_is_frontline",
    )

    is_contact_center_team_leader = fields.Boolean(
        string="Is Contact Center Team Leader",
        compute="_compute_is_frontline",
    )



    @api.depends("ticket_id")

    def _compute_is_frontline(self):
        user = self.env.user
        is_admin_or_mgr = (
            user.has_group("bunna_helpdesk.group_helpdesk_manager")
            or user.has_group("base.group_erp_manager")
            or user.has_group("base.group_system")
            or getattr(user, "helpdesk_role", "") in ("admin", "manager")
            or self.env.is_admin()
        )
        BACKLINE_PLUS_ROLES = (
            "back_line", "backend", "fullstack", "database", "qa", "senior_principal",
            "team_leader", "supervisor", "manager", "directorate", "director",
            "deputy_chief", "deputy_cto", "chief", "cido", "ceo",
            "contact_center_back_line", "contact_center_team_leader", "contact_center_director",
        )
        CC_FRONTLINE_ROLES = ("contact_center_front_line",)
        REG_FRONTLINE_ROLES = ("front_line", "frontend", "support", "officer")

        for wiz in self:
            t = wiz.ticket_id
            ticket_role = (t.user_id.helpdesk_role if t and t.user_id else "") or ""
            user_role = getattr(user, "helpdesk_role", "") or ""
            escalater_ous = wiz._get_escalater_operating_units(user, t)
            is_cc_ou = any("contact center" in (ou.name or "").lower() for ou in escalater_ous) or (t and t.sudo().contact_center_agent_id and t.sudo().contact_center_agent_id.user_id == user)

            assignee_has_cc_bl = (t.user_id.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line") if t and t.user_id else False)
            user_has_cc_bl = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
            is_cc_bl = bool(
                user_role == "contact_center_back_line"
                or user_has_cc_bl
                or ticket_role == "contact_center_back_line"
                or assignee_has_cc_bl
                or (is_cc_ou and user_role in ("back_line", "backend", "fullstack", "database", "qa", "senior_principal"))
            )
            wiz.is_contact_center_backline = is_cc_bl

            assignee_has_cc_tl = (t.user_id.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader") if t and t.user_id else False)
            user_has_cc_tl = user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
            is_cc_tl = bool(
                user_role == "contact_center_team_leader"
                or user_has_cc_tl
                or ticket_role == "contact_center_team_leader"
                or assignee_has_cc_tl
                or (is_cc_ou and user_role in ("team_leader", "supervisor", "manager"))
            )
            wiz.is_contact_center_team_leader = is_cc_tl
            if is_cc_bl or is_cc_tl:
                wiz.is_contact_center_frontline = False
                wiz.is_regular_frontline = False
                wiz.is_frontline = False
                continue

            if is_admin_or_mgr:
                wiz.is_contact_center_frontline = False
                wiz.is_regular_frontline = False
                wiz.is_frontline = False
                continue

            # Check if user is backline+ by role or explicit groups first
            if user_role in BACKLINE_PLUS_ROLES or (
                user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                or user.has_group("bunna_helpdesk.group_helpdesk_back_line")
                or user.has_group("bunna_helpdesk.group_helpdesk_team_leader")
                or user.has_group("bunna_helpdesk.group_helpdesk_director")
            ):
                wiz.is_contact_center_frontline = False
                wiz.is_regular_frontline = False
                wiz.is_frontline = False
            elif user_role in CC_FRONTLINE_ROLES or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line"):
                wiz.is_contact_center_frontline = True
                wiz.is_regular_frontline = False
                wiz.is_frontline = True
            elif user_role in REG_FRONTLINE_ROLES or user.has_group("bunna_helpdesk.group_helpdesk_front_line"):
                wiz.is_contact_center_frontline = False
                wiz.is_regular_frontline = True
                wiz.is_frontline = True
            elif ticket_role in BACKLINE_PLUS_ROLES:
                wiz.is_contact_center_frontline = False
                wiz.is_regular_frontline = False
                wiz.is_frontline = False
            elif ticket_role in CC_FRONTLINE_ROLES or (t and t.sudo().contact_center_agent_id):
                wiz.is_contact_center_frontline = True
                wiz.is_regular_frontline = False
                wiz.is_frontline = True
            elif not t or not t.user_id or ticket_role in REG_FRONTLINE_ROLES:
                wiz.is_contact_center_frontline = False
                wiz.is_regular_frontline = True
                wiz.is_frontline = True
            else:
                wiz.is_contact_center_frontline = False
                wiz.is_regular_frontline = False
                wiz.is_frontline = False



    is_director = fields.Boolean(

        string="Is Directorate Privilege",

        compute="_compute_is_director",

    )



    @api.depends("ticket_id")

    def _compute_is_director(self):

        user = self.env.user

        emp_obj = self.env["hr.employee"].sudo()

        user_emp = emp_obj.search([("user_id", "=", user.id)], limit=1)

        user_role = getattr(user, "helpdesk_role", "") or (user_emp.helpdesk_role if user_emp and hasattr(user_emp, "helpdesk_role") else "") or ""

        for wiz in self:

            t = wiz.ticket_id

            assignee = t.user_id if t else False

            assignee_role = getattr(assignee, "helpdesk_role", "") if assignee else ""

            # STRICT: Only users with Directorate / Director role have Directorate privilege.

            # Helpdesk Administrators and other roles do NOT see or escalate to Deputy Chief / Chief / CEO.

            if (
                user_role in ("directorate", "director", "contact_center_director")
                or assignee_role in ("directorate", "director", "contact_center_director")
                or user.has_group("bunna_helpdesk.group_helpdesk_director")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
            ):
                wiz.is_director = True
            else:
                wiz.is_director = False



    escalation_type_primary_cc_frontline = fields.Selection(

        selection=CC_FRONTLINE_PRIMARY_ESCALATION_SELECTION,

        string="Contact Center Escalation Level",

        default="contact_center_back_line",

    )



    @api.onchange("escalation_type_primary_cc_frontline")

    def _onchange_escalation_type_primary_cc_frontline(self):

        if self.escalation_type_primary_cc_frontline:
            self.escalation_type = self.escalation_type_primary_cc_frontline
            self._compute_operating_unit_user_ids()
            self._onchange_escalation_type_and_targets()
            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:
                self.target_user_id = False

    escalation_type_primary_cc_backline = fields.Selection(
        selection=CC_BACKLINE_PRIMARY_ESCALATION_SELECTION,
        string="Contact Center Backline Escalation Level",
        default="contact_center_team_leader",
    )

    @api.onchange("escalation_type_primary_cc_backline")
    def _onchange_escalation_type_primary_cc_backline(self):
        if self.escalation_type_primary_cc_backline:
            self.escalation_type = self.escalation_type_primary_cc_backline
            self._compute_operating_unit_user_ids()
            self._onchange_escalation_type_and_targets()
            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:
                self.target_user_id = False

    escalation_type_primary_frontline = fields.Selection(
        selection=REGULAR_FRONTLINE_PRIMARY_ESCALATION_SELECTION,
        string="Frontline Escalation Target / Stage",
        default="back_line",
    )

    @api.onchange("escalation_type_primary_frontline")
    def _onchange_escalation_type_primary_frontline(self):
        if self.escalation_type_primary_frontline:
            self.escalation_type = self.escalation_type_primary_frontline
            self._compute_operating_unit_user_ids()
            self._onchange_escalation_type_and_targets()
            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:
                self.target_user_id = False

    escalation_type_primary_cc_team_leader = fields.Selection(
        selection=CC_TEAM_LEADER_PRIMARY_ESCALATION_SELECTION,
        string="Contact Center Team Leader Escalation Level",
        default="contact_center_director",
    )

    @api.onchange("escalation_type_primary_cc_team_leader")
    def _onchange_escalation_type_primary_cc_team_leader(self):
        if self.escalation_type_primary_cc_team_leader:
            self.escalation_type = self.escalation_type_primary_cc_team_leader
            self._compute_operating_unit_user_ids()
            self._onchange_escalation_type_and_targets()
            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:
                self.target_user_id = False

    escalation_type_primary_non_director = fields.Selection(
        selection=PRIMARY_ESCALATION_SELECTION_NON_DIRECTOR,
        string="Non-Director Primary Escalation Target",
        default="team_leader",
    )

    @api.onchange("escalation_type_primary_non_director")
    def _onchange_escalation_type_primary_non_director(self):
        if self.escalation_type_primary_non_director:
            self.escalation_type = self.escalation_type_primary_non_director
            self._compute_operating_unit_user_ids()
            self._onchange_escalation_type_and_targets()
            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:
                self.target_user_id = False

            self._onchange_escalation_type_and_targets()

            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:

                self.target_user_id = False



    escalation_type_primary = fields.Selection(

        selection=PRIMARY_ESCALATION_SELECTION,

        string="Primary Escalation Target",

        default="team_leader",

    )



    @api.onchange("escalation_type_primary")

    def _onchange_escalation_type_primary(self):

        if self.escalation_type_primary:

            self.escalation_type = self.escalation_type_primary

            self._compute_operating_unit_user_ids()

            self._onchange_escalation_type_and_targets()

            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:

                self.target_user_id = False



    escalation_type_other_non_director = fields.Selection(

        selection=OTHER_ESCALATION_SELECTION_NON_DIRECTOR,

        string="Non-Director Other Escalation Target",

        default="other_work",

    )



    @api.onchange("escalation_type_other_non_director")

    def _onchange_escalation_type_other_non_director(self):

        if self.escalation_type_other_non_director:

            self.escalation_type = self.escalation_type_other_non_director

            self.escalation_type_other = self.escalation_type_other_non_director

            self._compute_operating_unit_user_ids()

            self._onchange_escalation_type_and_targets()

            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:

                self.target_user_id = False



    escalation_type_other = fields.Selection(

        selection=OTHER_ESCALATION_SELECTION,

        string="Other Escalation Target",

        default="other_work",

    )



    @api.onchange("escalation_type_other")

    def _onchange_escalation_type_other(self):

        if self.escalation_type_other:

            self.escalation_type = self.escalation_type_other

            self._compute_operating_unit_user_ids()

            self._onchange_escalation_type_and_targets()

            if self.target_user_id and self.target_user_id not in self.operating_unit_user_ids and self.target_user_id.id not in self.operating_unit_user_ids.ids:

                self.target_user_id = False

    @api.model

    def _default_escalation_type(self):

        ticket_id = self.env.context.get("default_ticket_id") or self.env.context.get("active_id")

        if ticket_id:

            ticket = self.env["helpdesk.ticket"].browse(ticket_id)

            if not ticket:
                return "back_line"
            t_sudo = ticket.sudo()

            cc_emp = t_sudo.contact_center_agent_id

            cc_user = cc_emp.user_id if cc_emp else False

            role = (ticket.user_id.helpdesk_role if ticket.user_id else False) or (cc_user.helpdesk_role if cc_user else False) or getattr(self.env.user, "helpdesk_role", False) or ""

            if role in ("contact_center", "support"):

                return "front_line"

            elif not ticket.user_id or role in ("front_line", "frontend", "officer"):

                return "back_line"

            elif role in ("back_line", "backend", "senior_principal", "fullstack", "database", "qa"):

                return "team_leader"

            elif role in ("team_leader", "supervisor", "manager"):

                return "directorate"

            elif role in ("directorate", "director"):

                return "deputy_chief"

            elif role in ("deputy_chief", "deputy_cto"):

                return "chief"

            elif role in ("chief", "cido"):

                return "ceo"

        role = getattr(self.env.user, "helpdesk_role", False) or ""

        if role in ("contact_center", "support"):

            return "front_line"

        return "back_line"



    escalation_type = fields.Selection(

        selection=[

            # Left Track: Primary Operating Unit Journey Map

            ("contact_center_front_line", "Contact Center Front Line"),

            ("contact_center_back_line", "Contact Center Backline (Level 1)"),

            ("contact_center_team_leader", "Contact Center Team Leader (Level 2)"),

            ("contact_center_director", "Contact Center Director (Level 3)"),

            ("contact_center", "Contact Center (Level 1)"),

            ("front_line", "Front line (Level 1)"),

            ("back_line", "Back line (Level 2)"),

            ("team_leader", "Team Leader (Level 3)"),

            ("team_leader_to_deputy_chief", "Team Leader ➔ Deputy Chief (Direct Bypass)"),

            ("directorate", "Directorate (Level 4)"),

            ("deputy_chief", "Deputy Chief (Level 5)"),

            ("chief", "Chief (Level 6)"),

            ("ceo", "CEO (Level 7)"),



            # Bridge & Right Track: Other Operating Unit Escalation Journey

            ("other_work", "Other Operating Unit / Transfer (Bridge)"),

            ("other_officer", "Other Operating Unit: Front line (Level 1)"),

            ("other_senior_principal", "Other Operating Unit: Back line (Level 2)"),

            ("other_manager_team_leader", "Other Operating Unit: Team Leader (Level 3)"),

            ("other_directorate", "Other Operating Unit: Directorate (Level 4)"),

            ("other_deputy_chief_chief", "Other Operating Unit: Deputy Chief / Chief (Level 5)"),

            ("other_ceo", "Other Operating Unit: CEO (Level 7)"),



            # Legacy aliases

            ("peer_backend", "Back line (Tier 2) / Specialist"),

            ("line_manager", "Team Leader (Tier 3) / Division Manager"),

            ("manager", "Manager / Team Leader"),

            ("director", "Directorate Director"),

            ("deputy_cto", "Deputy Chief"),

            ("cido", "Chief"),

            ("team_transfer", "Other Operating Unit Transfer"),

        ],

        string="Escalation Target",

        default=lambda self: self._default_escalation_type(),

        required=True,

    )

    target_operating_unit_id = fields.Many2one(

        comodel_name="operating.unit",

        string="Target Responsible Operating Unit",

        help="Operating Unit from HR Employee to transfer this ticket to.",

    )

    target_team_id = fields.Many2one(

        comodel_name="helpdesk.ticket.team",

        string="Target Unit Team",

        compute="_compute_target_team_id",

        store=True,

        readonly=False,

    )

    operating_unit_user_ids = fields.Many2many(

        comodel_name="res.users",

        string="Operating Unit Users",

        compute="_compute_operating_unit_user_ids",

    )

    target_user_id = fields.Many2one(

        comodel_name="res.users",

        string="Assign To",

        domain="[('share', '=', False), ('id', 'in', operating_unit_user_ids)]",

        help="Designated team member, specialist, manager, director, or executive from the Operating Unit.",

    )



    @api.depends("operating_unit_id", "target_operating_unit_id", "escalation_journey", "escalation_type", "escalation_type_primary", "escalation_type_primary_non_director", "escalation_type_primary_frontline", "escalation_type_primary_cc_frontline", "escalation_type_primary_cc_backline", "is_frontline", "is_contact_center_frontline", "is_contact_center_backline", "is_regular_frontline", "is_director", "escalation_type_other", "escalation_type_other_non_director", "ticket_id", "ticket_id.create_uid")

    def _get_escalater_operating_units(self, user=None, ticket=None):
        """
        Identify the operating unit(s) of the person performing / initiating the escalation.
        Inspects:
        - Contact Center Agent on ticket if applicable
        - hr.employee operating units of the escalater user (operating_unit_ids and default_operating_unit_id)
        - User operating unit records (operating_unit_ids, default_operating_unit_id, assigned_operating_unit_ids)
        - Excludes generic Main Operating Unit (id=1) if specific units are assigned
        """
        emp_obj = self.env["hr.employee"].sudo()
        ou_obj = self.env["operating.unit"].sudo()
        ous = ou_obj.browse()

        users_to_check = self.env["res.users"].browse()
        if user and not user.share:
            users_to_check |= user
        elif self.env.user and not self.env.user.share:
            users_to_check |= self.env.user
        elif ticket and ticket.user_id and not ticket.user_id.share:
            users_to_check |= ticket.user_id
        if ticket and not users_to_check:
            if ticket.sudo().contact_center_agent_id and ticket.sudo().contact_center_agent_id.user_id:
                users_to_check |= ticket.sudo().contact_center_agent_id.user_id

        non_admin_users = users_to_check.filtered(lambda u: u.id not in (1, 2) and not u.share)
        target_users = non_admin_users if non_admin_users else users_to_check.filtered(lambda u: not u.share)

        for u in target_users:
            emp = emp_obj.search([("user_id", "=", u.id), ("active", "=", True)], limit=1)
            if emp:
                if hasattr(emp, "operating_unit_ids") and emp.operating_unit_ids:
                    ous |= emp.operating_unit_ids
                if hasattr(emp, "default_operating_unit_id") and emp.default_operating_unit_id:
                    ous |= emp.default_operating_unit_id
            if hasattr(u, "operating_unit_ids") and u.operating_unit_ids:
                ous |= u.operating_unit_ids
            if hasattr(u, "default_operating_unit_id") and u.default_operating_unit_id:
                ous |= u.default_operating_unit_id
            if hasattr(u, "assigned_operating_unit_ids") and u.assigned_operating_unit_ids:
                ous |= u.assigned_operating_unit_ids

        if not ous and ticket and ticket.create_uid and not ticket.create_uid.share:
            c_emp = emp_obj.search([("user_id", "=", ticket.create_uid.id), ("active", "=", True)], limit=1)
            if c_emp:
                ous |= c_emp.operating_unit_ids or c_emp.default_operating_unit_id
            if hasattr(ticket.create_uid, "default_operating_unit_id") and ticket.create_uid.default_operating_unit_id:
                ous |= ticket.create_uid.default_operating_unit_id

        specific_ous = ous.filtered(lambda o: o.id != 1)
        if specific_ous:
            return specific_ous
        if ous:
            return ous
        return ticket.operating_unit_id if ticket and ticket.operating_unit_id else ou_obj.browse()

    def _get_ou_users(self, ou):
        if not ou:
            return self.env["res.users"]
        User = self.env["res.users"].sudo()
        emp_obj = self.env["hr.employee"].sudo()
        ou_ids = ou.ids if hasattr(ou, "ids") else [ou.id]
        is_main_ou = (ou_ids == [1] or (len(ou_ids) == 1 and 1 in ou_ids))

        # 1. Users whose primary default operating unit is in ou_ids
        users = User.search([
            ("active", "=", True),
            ("share", "=", False),
            ("id", "not in", (1, 2)),
            ("default_operating_unit_id", "in", ou_ids),
        ])

        # 2. Employees whose default operating unit is in ou_ids
        emp_users = emp_obj.search([
            ("active", "=", True),
            ("user_id", "!=", False),
            ("user_id.active", "=", True),
            ("user_id.share", "=", False),
            ("user_id.id", "not in", (1, 2)),
            ("default_operating_unit_id", "in", ou_ids),
        ]).mapped("user_id")

        # 3. For specific branch / departmental units (not generic Main Operating Unit),
        # also check assigned operating units for users belonging to that branch
        if not is_main_ou:
            assigned_users = User.search([
                ("active", "=", True),
                ("share", "=", False),
                ("id", "not in", (1, 2)),
                ("assigned_operating_unit_ids", "in", ou_ids),
            ])
            assigned_emp_users = emp_obj.search([
                ("active", "=", True),
                ("user_id", "!=", False),
                ("user_id.active", "=", True),
                ("user_id.share", "=", False),
                ("user_id.id", "not in", (1, 2)),
                ("operating_unit_ids", "in", ou_ids),
            ]).mapped("user_id")
            users |= assigned_users | assigned_emp_users

        # 4. Direct user_ids on operating unit record
        direct_users = self.env["res.users"]
        if hasattr(ou, "user_ids") and ou.user_ids:
            direct_users = ou.user_ids.filtered(lambda u: not u.share and u.active and u.id not in (1, 2))

        all_ou_users = (users | emp_users | direct_users).filtered(lambda u: not u.share and u.active and u.id not in (1, 2))

        # If target OU is Main Operating Unit, exclude any user who has a different specific default operating unit (e.g. retail operation, south district, etc.)
        if is_main_ou:
            all_ou_users = all_ou_users.filtered(
                lambda u: not u.default_operating_unit_id or u.default_operating_unit_id.id == 1
            )
        else:
            all_ou_users = all_ou_users.filtered(
                lambda u: u.default_operating_unit_id.id in ou_ids
                or (set(ou_ids) & set(u.operating_unit_ids.ids))
                or (set(ou_ids) & set(getattr(u, "assigned_operating_unit_ids", self.env["operating.unit"]).ids))
                or (ou and hasattr(ou, "user_ids") and u in ou.user_ids)
                or (emp_obj.search([("user_id", "=", u.id), ("default_operating_unit_id", "in", ou_ids)], limit=1))
                or (emp_obj.search([("user_id", "=", u.id), ("operating_unit_ids", "in", ou_ids)], limit=1))
            )
        return all_ou_users

    def _get_helpdesk_admin_users(self):
        """Return active internal users with the Helpdesk Administrator privilege,
        excluding System Administrators (base.group_system and uid 1/2)."""
        admin_group = self.env.ref("bunna_helpdesk.group_helpdesk_manager", raise_if_not_found=False)
        system_group = self.env.ref("base.group_system", raise_if_not_found=False)
        domain = [
            ("active", "=", True),
            ("share", "=", False),
            ("id", "not in", [1, 2]),
        ]
        if system_group:
            domain.append(("group_ids", "not in", [system_group.id]))
        if admin_group:
            domain.extend(["|", ("group_ids", "in", [admin_group.id]), ("helpdesk_role", "=", "admin")])
        else:
            domain.append(("helpdesk_role", "=", "admin"))
        return self.env["res.users"].sudo().search(domain)

    def _compute_operating_unit_user_ids(self):
        """
        Compute eligible users for the escalation target:
        - Primary Journey: Strictly filtered by the Sub Service Provider (responsible Operating Unit).
          When the escalater is a Contact Center user, candidates MUST strictly belong to the Contact Center Operating Unit (the same operating unit as the escalater).
        - Other Journey: Strictly filtered by the target Operating Unit.
        - Filtered strictly by the selected Escalation Target / Stage role.
        """
        for wiz in self:
            ticket = wiz.ticket_id
            escalater_user = wiz.current_user_id or self.env.user
            escalater_ous = wiz._get_escalater_operating_units(escalater_user, ticket)

            escalater_is_cc = bool(
                wiz.is_contact_center_frontline
                or wiz.is_contact_center_backline
                or wiz.is_contact_center_team_leader
                or getattr(escalater_user, "helpdesk_role", "").startswith("contact_center")
                or escalater_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                or escalater_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                or escalater_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                or escalater_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                or any("contact center" in (ou.name or "").lower() for ou in escalater_ous)
                or (hasattr(escalater_user, "default_operating_unit_id") and "contact center" in (escalater_user.default_operating_unit_id.name or "").lower())
                or (ticket and ticket.sudo().contact_center_agent_id and ticket.sudo().contact_center_agent_id.user_id == escalater_user)
            )

            if wiz.escalation_journey == "primary_journey":
                # Primary Journey: Candidates in Assign To MUST strictly be from the SAME Operating Unit as the escalater!
                target_primary_ou = escalater_ous if escalater_ous else (
                    (escalater_user.default_operating_unit_id if hasattr(escalater_user, "default_operating_unit_id") and escalater_user.default_operating_unit_id else False)
                    or (escalater_user.operating_unit_ids[:1] if hasattr(escalater_user, "operating_unit_ids") and escalater_user.operating_unit_ids else False)
                    or (ticket.operating_unit_id if ticket else False)
                )

                base_users = wiz._get_ou_users(target_primary_ou)

                if wiz.is_contact_center_frontline and wiz.escalation_type_primary_cc_frontline:
                    eff_type = wiz.escalation_type_primary_cc_frontline
                elif wiz.is_contact_center_backline and wiz.escalation_type_primary_cc_backline:
                    eff_type = wiz.escalation_type_primary_cc_backline
                elif wiz.is_contact_center_team_leader and wiz.escalation_type_primary_cc_team_leader:
                    eff_type = wiz.escalation_type_primary_cc_team_leader
                elif wiz.is_regular_frontline and wiz.escalation_type_primary_frontline:
                    eff_type = wiz.escalation_type_primary_frontline
                elif not wiz.is_director and wiz.escalation_type_primary_non_director:
                    eff_type = wiz.escalation_type_primary_non_director
                else:
                    eff_type = wiz.escalation_type_primary or wiz.escalation_type or "team_leader"
            else:
                div_ou = wiz.target_operating_unit_id or wiz.operating_unit_id or (ticket.operating_unit_id if ticket else False)
                base_users = wiz._get_ou_users(div_ou)
                if not wiz.is_director and wiz.escalation_type_other_non_director:
                    eff_type = wiz.escalation_type_other_non_director
                else:
                    eff_type = wiz.escalation_type_other or wiz.escalation_type or "other_work"

            # Filter base_users strictly by stage role
            allowed_roles = TARGET_STAGE_ROLES.get(eff_type)
            if allowed_roles:
                if eff_type and eff_type.startswith("contact_center"):
                    if eff_type == "contact_center_back_line":
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) == "contact_center_back_line"
                            or (
                                u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                            )
                        )
                    elif eff_type == "contact_center_team_leader":
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) == "contact_center_team_leader"
                            or (
                                u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                            )
                        )
                    elif eff_type == "contact_center_director":
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) == "contact_center_director"
                            or (
                                u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_manager")
                            )
                        )
                    elif eff_type == "contact_center_front_line":
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) in ("contact_center_front_line", "contact_center")
                            or (
                                u.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                            )
                        )
                    else:
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) in allowed_roles
                        )
                elif escalater_is_cc and wiz.escalation_journey == "primary_journey":
                    cc_role_map = {
                        "front_line": ("contact_center_front_line",),
                        "back_line": ("contact_center_back_line",),
                        "team_leader": ("contact_center_team_leader",),
                        "director": ("contact_center_director",),
                        "directorate": ("contact_center_director",),
                    }
                    mapped_roles = cc_role_map.get(eff_type, allowed_roles)
                    if eff_type in ("back_line", "contact_center_back_line"):
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) in mapped_roles
                            or (
                                u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                            )
                        )
                    elif eff_type in ("team_leader", "contact_center_team_leader"):
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) in mapped_roles
                            or (
                                u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                            )
                        )
                    elif eff_type in ("director", "directorate", "contact_center_director"):
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) in mapped_roles
                            or (
                                u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                                and not u.has_group("bunna_helpdesk.group_helpdesk_manager")
                            )
                        )
                    else:
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) in mapped_roles
                        )
                else:
                    if eff_type in ("other_senior_principal", "back_line", "backend", "peer_backend"):
                        filtered_users = base_users.filtered(
                            lambda u: (
                                (
                                    getattr(u, "helpdesk_role", False) in allowed_roles
                                    or (
                                        u.has_group("bunna_helpdesk.group_helpdesk_back_line")
                                        and not u.has_group("bunna_helpdesk.group_helpdesk_team_leader")
                                        and not u.has_group("bunna_helpdesk.group_helpdesk_director")
                                    )
                                )
                                and getattr(u, "helpdesk_role", False) != "contact_center_back_line"
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                            )
                        )
                    elif eff_type in ("other_officer", "front_line", "frontend"):
                        filtered_users = base_users.filtered(
                            lambda u: (
                                (
                                    getattr(u, "helpdesk_role", False) in allowed_roles
                                    or (
                                        u.has_group("bunna_helpdesk.group_helpdesk_front_line")
                                        and not u.has_group("bunna_helpdesk.group_helpdesk_back_line")
                                    )
                                )
                                and getattr(u, "helpdesk_role", False) != "contact_center_front_line"
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                            )
                        )
                    elif eff_type in ("other_manager_team_leader", "team_leader", "line_manager", "manager"):
                        filtered_users = base_users.filtered(
                            lambda u: (
                                (
                                    getattr(u, "helpdesk_role", False) in allowed_roles
                                    or (
                                        u.has_group("bunna_helpdesk.group_helpdesk_team_leader")
                                        and not u.has_group("bunna_helpdesk.group_helpdesk_director")
                                    )
                                )
                                and getattr(u, "helpdesk_role", False) != "contact_center_team_leader"
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                            )
                        )
                    elif eff_type in ("other_directorate", "directorate", "director"):
                        filtered_users = base_users.filtered(
                            lambda u: (
                                (
                                    getattr(u, "helpdesk_role", False) in allowed_roles
                                    or (
                                        u.has_group("bunna_helpdesk.group_helpdesk_director")
                                        and not u.has_group("bunna_helpdesk.group_helpdesk_manager")
                                    )
                                )
                                and getattr(u, "helpdesk_role", False) != "contact_center_director"
                                and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                            )
                        )
                    else:
                        filtered_users = base_users.filtered(
                            lambda u: getattr(u, "helpdesk_role", False) in allowed_roles
                        )
            else:
                filtered_users = base_users

            # STRICT: When escalater is a Contact Center user in Primary Journey, ensure candidates ONLY come from that same operating unit!
            if wiz.escalation_journey == "primary_journey" and escalater_is_cc:
                pass
            elif not filtered_users:
                if wiz.escalation_journey == "other_work_journey":
                    if eff_type in ("team_leader", "line_manager", "manager", "directorate", "director", "deputy_chief", "chief", "ceo") or (eff_type and eff_type.startswith("contact_center")):
                        _all_users = self.env["res.users"].sudo().search([
                            ("share", "=", False),
                            ("active", "=", True),
                            ("id", "not in", [1, 2]),
                        ])
                        if eff_type and eff_type.startswith("contact_center"):
                            filtered_users = _all_users.filtered(
                                lambda u: getattr(u, "helpdesk_role", False) in allowed_roles
                                or (eff_type == "contact_center_front_line" and u.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line"))
                                or (eff_type == "contact_center_back_line" and u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line"))
                                or (eff_type == "contact_center_team_leader" and u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader"))
                                or (eff_type == "contact_center_director" and u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director"))
                            )
                        else:
                            _target_roles = allowed_roles or (eff_type,)
                            filtered_users = _all_users.filtered(
                                lambda u: getattr(u, "helpdesk_role", False) in _target_roles
                            )
                elif eff_type in ("deputy_chief", "chief", "ceo"):
                    _all_users = self.env["res.users"].sudo().search([
                        ("share", "=", False),
                        ("active", "=", True),
                        ("id", "not in", [1, 2]),
                    ])
                    _target_roles = allowed_roles or (eff_type,)
                    filtered_users = _all_users.filtered(
                        lambda u: getattr(u, "helpdesk_role", False) in _target_roles
                    )

            # Include Helpdesk Administrator users ONLY in Primary Operating Unit Journey Track
            # for Contact Center privileges (Front Line, Back Line, Team Leader, Director)
            include_hd_admins = (
                wiz.escalation_journey == "primary_journey"
                and (
                    eff_type in (
                        "contact_center_front_line",
                        "contact_center_back_line",
                        "contact_center_team_leader",
                        "contact_center_director",
                        "contact_center",
                    )
                    or (
                        escalater_is_cc
                        and eff_type in ("front_line", "back_line", "team_leader", "director", "directorate")
                    )
                )
            )
            if include_hd_admins:
                filtered_users |= wiz._get_helpdesk_admin_users()

            # Never include Odoo System Administrators (base.group_system / uid 1 & 2) via base OU/role lookups
            sys_group = self.env.ref("base.group_system", raise_if_not_found=False)
            if sys_group:
                filtered_users = filtered_users.filtered(
                    lambda u: u.id not in (1, 2) and sys_group not in u.sudo().group_ids
                )
            else:
                filtered_users = filtered_users.filtered(lambda u: u.id not in (1, 2))

            # Always exclude current assignee / user so ticket is not escalated to oneself
            if ticket and ticket.user_id:
                filtered_users = filtered_users.filtered(lambda u: u.id != ticket.user_id.id)
            if wiz.current_user_id:
                filtered_users = filtered_users.filtered(lambda u: u.id != wiz.current_user_id.id)
            if self.env.user:
                filtered_users = filtered_users.filtered(lambda u: u.id != self.env.user.id)

            wiz.operating_unit_user_ids = filtered_users

    target_user_position = fields.Char(
        string="Current Position",
        compute="_compute_target_user_info",
        readonly=True,
        help="Current job title or role of the selected assignee.",
    )
    target_user_phone = fields.Char(
        string="Phone Number",
        compute="_compute_target_user_info",
        readonly=True,
        help="Registered contact number of the selected assignee.",
    )
    target_user_status = fields.Char(
        string="Status",
        compute="_compute_target_user_info",
        readonly=True,
        help="Active or inactive status of the selected assignee.",
    )

    @api.depends("target_user_id")
    def _compute_target_user_info(self):
        for wiz in self:
            if not wiz.target_user_id:
                wiz.target_user_position = False
                wiz.target_user_phone = False
                wiz.target_user_status = False
                continue
            user = wiz.target_user_id
            emp = self.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)
            if not emp:
                emp = self.env["hr.employee"].sudo().search([("name", "=ilike", user.name)], limit=1)

            # 1. Position from HR Employee
            pos = False
            if emp:
                pos = (
                    emp.job_title
                    or (emp.job_id.name if emp.job_id else False)
                    or (getattr(emp.job_position, "name", False) if hasattr(emp, "job_position") and emp.job_position else False)
                    or (getattr(emp, "job_name", False))
                    or (getattr(emp.job_category, "name", False) if hasattr(emp, "job_category") and emp.job_category else False)
                    or (f"{emp.department_id.name} Officer" if emp.department_id else False)
                )
            if not pos:
                role_dict = dict(user._fields["helpdesk_role"].selection) if "helpdesk_role" in user._fields else {}
                pos = role_dict.get(user.helpdesk_role) or getattr(user.partner_id, "function", False) or _("Staff / Specialist")

            # 2. Phone from HR Employee
            phone = False
            if emp:
                phone = (
                    getattr(emp, "work_phone", False)
                    or getattr(emp, "mobile_phone", False)
                    or getattr(emp, "phone", False)
                    or getattr(emp, "phone_num", False)
                    or getattr(emp, "personal_phone", False)
                    or getattr(emp, "private_phone", False)
                    or getattr(emp, "alternative_mobile", False)
                )
            if not phone:
                phone = getattr(user.partner_id, "phone", False) or getattr(user.partner_id, "mobile", False) or _("N/A")

            # 3. Status from HR Employee
            status = _("Active")
            if emp:
                is_leave = (
                    getattr(emp, "is_on_leave", False)
                    or getattr(user, "is_on_leave", False)
                    or bool(getattr(emp, "current_leave_id", False))
                )
                if is_leave:
                    leave_label = getattr(user, "leave_status_text", False) or _("On Leave")
                    status = f"On Leave ({leave_label})"
                elif not emp.active or not user.active:
                    status = _("Inactive")
                else:
                    presence = getattr(emp, "hr_presence_state", False)
                    attendance = getattr(emp, "attendance_state", False)
                    if presence in ("present", "online") or attendance == "checked_in":
                        status = _("Active (Online)")
                    else:
                        status = _("Active")
            else:
                status = _("Active") if user.active else _("Inactive")

            wiz.target_user_position = pos
            wiz.target_user_phone = phone or _("N/A")
            wiz.target_user_status = status

    target_user_is_on_leave = fields.Boolean(

        related="target_user_id.is_on_leave",

        string="Target User is on Leave",

    )

    target_user_leave_status = fields.Char(

        related="target_user_id.leave_status_text",

        string="Target User Leave Status",

    )

    suggested_recipient_name = fields.Char(

        string="Auto-Detected Candidate",

        compute="_compute_suggested_recipient",

    )

    reason = fields.Text(

        string="Escalation Reason",

        required=False,

        help="Explain findings, root cause, and reason why this case requires higher-level or cross-unit resolution.",

    )
    notify_customer = fields.Boolean(
        string="Notify Customer",
        default=False,
        help="Button ON/OFF: If enabled, dispatches an SMS or Email notification to the customer informing them that their issue has been registered, accepted, and is being processed.",
    )
    notification_channel = fields.Selection(
        selection=[
            ("sms", "SMS"),
            ("email", "Email"),
        ],
        string="Notification Channel",
        default="sms",
        help="Drop-down SMS and email: Select whether to dispatch notification via SMS or Email.",
    )



    @api.depends("target_operating_unit_id", "ticket_id")

    def _compute_target_team_id(self):

        for wiz in self:

            ou = wiz.target_operating_unit_id or (wiz.ticket_id.operating_unit_id if wiz.ticket_id else False)

            if ou:

                team = self.env["helpdesk.ticket.team"].search([("operating_unit_id", "=", ou.id)], limit=1)

                wiz.target_team_id = team.id if team else (wiz.ticket_id.team_id.id if wiz.ticket_id else False)

            else:

                wiz.target_team_id = wiz.ticket_id.team_id.id if wiz.ticket_id else False



    @api.model

    def default_get(self, fields_list):

        res = super().default_get(fields_list)

        ticket_id = res.get("ticket_id") or self.env.context.get("default_ticket_id") or self.env.context.get("active_id")

        ticket = self.env["helpdesk.ticket"].browse(ticket_id) if ticket_id else False

        ctx_def_type = self.env.context.get("default_escalation_type")



        if ticket and ticket.exists():

            res["ticket_id"] = ticket.id



            t_sudo = ticket.sudo()

            cc_emp = t_sudo.contact_center_agent_id

            cc_user = cc_emp.user_id if cc_emp else False

            current_assignee = ticket.user_id or cc_user or False

            role = (ticket.user_id.helpdesk_role if ticket.user_id else False) or (cc_user.helpdesk_role if cc_user else False) or getattr(self.env.user, "helpdesk_role", False) or ""



            if ctx_def_type:

                def_type = ctx_def_type

            else:

                user_is_dir = (

                    role in ("directorate", "director")

                    or getattr(self.env.user, "helpdesk_role", "") in ("directorate", "director")

                )

                if role in ("contact_center", "support"):

                    def_type = "front_line"

                elif not current_assignee or role in ("front_line", "frontend", "officer"):

                    def_type = "back_line"

                elif role in ("back_line", "backend", "senior_principal", "fullstack", "database", "qa"):

                    def_type = "team_leader"

                elif role in ("team_leader", "supervisor", "manager"):

                    def_type = "directorate"

                elif role in ("directorate", "director"):

                    def_type = "deputy_chief" if user_is_dir else "directorate"

                elif role in ("deputy_chief", "deputy_cto"):

                    def_type = "chief" if user_is_dir else "directorate"

                elif role in ("chief", "cido"):

                    def_type = "ceo" if user_is_dir else "directorate"

                else:

                    def_type = "team_leader" if current_assignee else "back_line"



            res["escalation_type"] = def_type

            if def_type.startswith("other_") or def_type == "team_transfer":

                res["escalation_journey"] = "other_work_journey"

                res["escalation_type_other"] = def_type if any(def_type == k for k, _ in self.OTHER_ESCALATION_SELECTION) else "other_work"

                res["escalation_type_other_non_director"] = def_type if any(def_type == k for k, _ in self.OTHER_ESCALATION_SELECTION_NON_DIRECTOR) else "other_directorate"

                res["escalation_type_primary"] = False

                res["escalation_type_primary_non_director"] = False

                res["escalation_type_primary_frontline"] = False

            else:

                res["escalation_journey"] = "primary_journey"

                res["escalation_type_primary"] = def_type if any(def_type == k for k, _ in self.PRIMARY_ESCALATION_SELECTION) else "team_leader"

                res["escalation_type_primary_non_director"] = def_type if any(def_type == k for k, _ in self.PRIMARY_ESCALATION_SELECTION_NON_DIRECTOR) else "directorate"

                res["escalation_type_primary_frontline"] = def_type if def_type in ("back_line", "team_leader") else "back_line"

                res["escalation_type_primary_cc_frontline"] = def_type if def_type in ("contact_center_back_line", "contact_center_team_leader") else "contact_center_back_line"

                res["escalation_type_primary_cc_backline"] = def_type if def_type in ("contact_center_front_line", "contact_center_back_line", "contact_center_team_leader", "contact_center_director") else "contact_center_team_leader"
                res["escalation_type_primary_cc_team_leader"] = "contact_center_director"
                res["escalation_type_other"] = False

                res["escalation_type_other_non_director"] = False



            # Enforce frontline restriction: contact center frontline users can never default to other operating unit
        user = self.env.user
        is_admin_or_mgr = (
            user.has_group("bunna_helpdesk.group_helpdesk_manager")
            or user.has_group("base.group_erp_manager")
            or user.has_group("base.group_system")
            or getattr(user, "helpdesk_role", "") in ("admin", "manager")
            or self.env.is_admin()
        )
        user_role = getattr(user, "helpdesk_role", "") or ""
        ticket_role = (ticket.user_id.helpdesk_role if ticket and ticket.user_id else "") or ""
        BACKLINE_PLUS_ROLES = (
            "back_line", "backend", "fullstack", "database", "qa", "senior_principal",
            "team_leader", "supervisor", "manager", "directorate", "director",
            "deputy_chief", "deputy_cto", "chief", "cido", "ceo",
            "contact_center_back_line", "contact_center_team_leader", "contact_center_director",
        )
        is_cc_fl_user = False
        is_reg_fl_user = False
        if not is_admin_or_mgr:
            if user_role in BACKLINE_PLUS_ROLES or (
                user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                or user.has_group("bunna_helpdesk.group_helpdesk_back_line")
                or user.has_group("bunna_helpdesk.group_helpdesk_team_leader")
                or user.has_group("bunna_helpdesk.group_helpdesk_director")
            ):
                pass
            elif user_role in ("contact_center_front_line",) or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line"):
                is_cc_fl_user = True
            elif user_role in ("front_line", "frontend", "support", "officer") or user.has_group("bunna_helpdesk.group_helpdesk_front_line"):
                is_reg_fl_user = True
            elif ticket_role in BACKLINE_PLUS_ROLES:
                pass
            elif ticket_role in ("contact_center_front_line",) or (ticket and ticket.sudo().contact_center_agent_id):
                is_cc_fl_user = True
            elif not ticket or not ticket.user_id or ticket_role in ("front_line", "frontend", "support", "officer"):
                is_reg_fl_user = True

        is_cc_bl_user = (
            user_role == "contact_center_back_line"
            or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
            or ticket_role == "contact_center_back_line"
            or (ticket and ticket.user_id and ticket.user_id.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line"))
        )

        if is_cc_fl_user:
            res["escalation_journey"] = "primary_journey"
            res["hide_other_journey"] = True
            def_type = "contact_center_back_line"
            res["escalation_type"] = def_type
            res["escalation_type_primary_cc_frontline"] = def_type
            res["escalation_type_primary_frontline"] = False
            res["escalation_type_primary_cc_backline"] = False
            res["escalation_type_primary_cc_team_leader"] = False
            res["escalation_type_primary"] = "team_leader"
            res["escalation_type_primary_non_director"] = "team_leader"
            res["escalation_type_other"] = False
            res["escalation_type_other_non_director"] = False
            res["target_operating_unit_id"] = False
        elif is_cc_bl_user:
            res["escalation_journey"] = "primary_journey"
            res["hide_other_journey"] = False
            def_type = "contact_center_team_leader"
            res["escalation_type"] = def_type
            res["escalation_type_primary_cc_backline"] = def_type
            res["escalation_type_primary"] = "team_leader"
            res["escalation_type_primary_non_director"] = "team_leader"
            res["escalation_type_primary_frontline"] = False
            res["escalation_type_primary_cc_frontline"] = False
            res["escalation_type_primary_cc_team_leader"] = False
            res["escalation_type_other"] = "other_manager_team_leader"
            res["escalation_type_other_non_director"] = "other_manager_team_leader"
            res["target_operating_unit_id"] = False
        elif is_reg_fl_user:
            res["escalation_journey"] = "primary_journey"
            res["hide_other_journey"] = False
            def_type = "back_line"
            res["escalation_type"] = def_type
            res["escalation_type_primary_frontline"] = def_type
            res["escalation_type_primary_cc_frontline"] = False
            res["escalation_type_primary_cc_backline"] = False

        # Pre-populate suggested user and operating unit based on resolved type and journey track
        journey = res.get("escalation_journey", "primary_journey")
        cur_def_type = res.get("escalation_type") or def_type

        if ticket:
            suggested_user, suggested_team, suggested_ou = self._resolve_target(ticket, cur_def_type, journey=journey)
        else:
            suggested_user, suggested_team, suggested_ou = False, False, False

        if suggested_user:
            res["target_user_id"] = suggested_user.id
        if suggested_team:
            res["target_team_id"] = suggested_team.id
        elif ticket and ticket.team_id:
            res["target_team_id"] = ticket.team_id.id

        if suggested_ou and res.get("escalation_journey") != "other_work_journey":
            res["target_operating_unit_id"] = suggested_ou.id
        elif ticket and ticket.operating_unit_id and res.get("escalation_journey") != "other_work_journey":
            res["target_operating_unit_id"] = ticket.operating_unit_id.id
        else:
            res["target_operating_unit_id"] = False

        return res



    @api.onchange("escalation_journey")

    def _onchange_escalation_journey(self):
        if self.is_contact_center_frontline and self.escalation_journey == "other_work_journey":
            self.escalation_journey = "primary_journey"
            return {
                "warning": {
                    "title": _("Restricted Escalation Track"),
                    "message": _("Contact Center Frontline agents can only escalate within Contact Center (Contact Center Backline / Team Leader)."),
                }
            }
        role = ""

        if self.ticket_id and self.ticket_id.user_id and self.ticket_id.user_id.helpdesk_role:

            role = self.ticket_id.user_id.helpdesk_role

        elif getattr(self.env.user, "helpdesk_role", False):

            role = self.env.user.helpdesk_role



        if self.escalation_journey == "primary_journey":

            self.target_operating_unit_id = False

            if role in ("contact_center_front_line", "contact_center", "support"):
                self.escalation_type = "contact_center_back_line"
            elif not self.ticket_id.user_id or role in ("front_line", "frontend", "officer"):
                self.escalation_type = "back_line"
            elif role in ("contact_center_back_line", "back_line", "backend", "senior_principal", "fullstack", "database", "qa"):
                self.escalation_type = "contact_center_team_leader" if "contact_center" in role else "team_leader"
            elif role in ("contact_center_team_leader", "team_leader", "supervisor", "manager"):
                self.escalation_type = "contact_center_director" if "contact_center" in role else "directorate"
            elif role in ("contact_center_director", "directorate", "director"):
                self.escalation_type = "deputy_chief" if self.is_director else "directorate"
            elif role in ("deputy_chief", "deputy_cto"):
                self.escalation_type = "chief" if self.is_director else "directorate"
            elif role in ("chief", "cido"):
                self.escalation_type = "ceo" if self.is_director else "directorate"
            else:
                self.escalation_type = "team_leader"
            self.escalation_type_primary = self.escalation_type if any(self.escalation_type == k for k, _ in self.PRIMARY_ESCALATION_SELECTION) else "team_leader"
            self.escalation_type_primary_non_director = self.escalation_type if any(self.escalation_type == k for k, _ in self.PRIMARY_ESCALATION_SELECTION_NON_DIRECTOR) else "directorate"
            self.escalation_type_primary_frontline = self.escalation_type if self.escalation_type in ("back_line", "team_leader") else "back_line"
            self.escalation_type_primary_cc_frontline = self.escalation_type if self.escalation_type in ("contact_center_back_line", "contact_center_team_leader") else "contact_center_back_line"
            self.escalation_type_primary_cc_backline = self.escalation_type if self.escalation_type in ("contact_center_front_line", "contact_center_back_line", "contact_center_team_leader", "contact_center_director") else "contact_center_team_leader"
            self.escalation_type_primary_cc_team_leader = "contact_center_director"
            self.escalation_type_other = False
            self.escalation_type_other_non_director = False

        elif self.escalation_journey == "other_work_journey":
            self.target_operating_unit_id = False
            self.target_user_id = False
            if role in ("contact_center_front_line", "contact_center", "support"):
                self.escalation_type = "other_officer"
            elif role in ("front_line", "frontend", "officer"):
                self.escalation_type = "other_senior_principal"
            elif role in ("contact_center_back_line", "back_line", "backend", "senior_principal", "fullstack", "database", "qa"):
                self.escalation_type = "other_manager_team_leader"
            elif role in ("contact_center_team_leader", "team_leader", "supervisor", "manager"):
                self.escalation_type = "other_directorate"
            elif role in ("contact_center_director", "directorate", "director"):
                self.escalation_type = "other_deputy_chief_chief" if self.is_director else "other_directorate"
            elif role in ("deputy_chief", "deputy_cto", "chief", "cido"):
                self.escalation_type = "other_ceo" if self.is_director else "other_directorate"
            else:
                self.escalation_type = "other_work"

            self.escalation_type_other = self.escalation_type

            self.escalation_type_other_non_director = self.escalation_type if any(self.escalation_type == k for k, _ in self.OTHER_ESCALATION_SELECTION_NON_DIRECTOR) else "other_directorate"

            self.escalation_type_primary = False

            self.escalation_type_primary_non_director = False

            self.escalation_type_primary_frontline = False

            self.escalation_type_primary_cc_frontline = False

            self.escalation_type_primary_cc_backline = False



        self.target_user_id = False

        self._compute_operating_unit_user_ids()

        self._onchange_escalation_type_and_targets()



    @api.depends("escalation_type", "escalation_type_primary", "escalation_type_primary_non_director", "escalation_type_primary_frontline", "escalation_type_primary_cc_frontline", "escalation_type_primary_cc_backline", "is_frontline", "is_contact_center_frontline", "is_contact_center_backline", "is_regular_frontline", "is_director", "escalation_type_other", "escalation_type_other_non_director", "escalation_journey", "ticket_id", "target_operating_unit_id")

    def _compute_suggested_recipient(self):

        for wiz in self:

            eff_type = wiz.escalation_type

            if wiz.escalation_journey == "primary_journey":

                if wiz.is_contact_center_frontline and wiz.escalation_type_primary_cc_frontline:
                    eff_type = wiz.escalation_type_primary_cc_frontline
                elif wiz.is_contact_center_backline and wiz.escalation_type_primary_cc_backline:
                    eff_type = wiz.escalation_type_primary_cc_backline
                elif wiz.is_contact_center_team_leader and wiz.escalation_type_primary_cc_team_leader:
                    eff_type = wiz.escalation_type_primary_cc_team_leader
                elif wiz.is_regular_frontline and wiz.escalation_type_primary_frontline:
                    eff_type = wiz.escalation_type_primary_frontline
                elif not wiz.is_director and wiz.escalation_type_primary_non_director:
                    eff_type = wiz.escalation_type_primary_non_director

                else:

                    eff_type = wiz.escalation_type_primary or wiz.escalation_type

            elif wiz.escalation_journey == "other_work_journey":

                if not wiz.is_director and wiz.escalation_type_other_non_director:

                    eff_type = wiz.escalation_type_other_non_director

                else:

                    eff_type = wiz.escalation_type_other or wiz.escalation_type



            if wiz.ticket_id and eff_type:

                user, team, ou = wiz._resolve_target(

                    wiz.ticket_id,

                    eff_type,

                    target_ou=wiz.target_operating_unit_id,

                    journey=wiz.escalation_journey,

                )

                parts = []

                if user and (user in wiz.operating_unit_user_ids or user.id in wiz.operating_unit_user_ids.ids):

                    parts.append(user.name)

                    if ou:

                        parts.append(f"[{ou.name}]")

                wiz.suggested_recipient_name = " ".join(parts) if parts else _("None identified")

            else:

                wiz.suggested_recipient_name = ""



    @api.onchange("target_user_id")

    def _onchange_target_user_id(self):

        if self.target_user_id and getattr(self.target_user_id, "is_on_leave", False):

            leave_status = getattr(self.target_user_id, "leave_status_text", "") or _("Currently on Leave")

            return {

                "warning": {

                    "title": _("Agent Currently on Leave"),

                    "message": _(

                        "Warning: %s is %s.\n"

                        "If you proceed with escalation to this user, ticket resolution may be delayed. "

                        "Please consider assigning to an active and available colleague instead."

                    ) % (self.target_user_id.name, leave_status),

                }

            }



    @api.onchange("escalation_type", "target_operating_unit_id")

    def _onchange_escalation_type_and_targets(self):

        if self.ticket_id and self.escalation_type:

            self._compute_operating_unit_user_ids()

            user, team, ou = self._resolve_target(

                self.ticket_id,

                self.escalation_type,

                target_ou=self.target_operating_unit_id,

                journey=self.escalation_journey,

            )

            if user and (user in self.operating_unit_user_ids or user.id in self.operating_unit_user_ids.ids):

                self.target_user_id = user

            else:

                self.target_user_id = False

            if team:

                self.target_team_id = team

            if ou and self.escalation_journey == "other_work_journey" and not self.target_operating_unit_id:

                self.target_operating_unit_id = ou



    def _resolve_target(self, ticket, escalation_type, target_ou=None, target_team=None, journey=None):

        """

        Resolve target user, team, and operating unit according to the Escalation Journey Map:

        - Primary Path: Contact Center ➔ Front line ➔ Back line ➔ Team Leader ➔ Directorate ➔ Deputy Chief ➔ Chief ➔ CEO

          Candidates resolved from the Contact Center Operating Unit.

        - Other Operating Unit Path: Other OU ➔ Officer ➔ Senior/Principal ➔ Manager/Team Leader ➔ Directorate ➔ Deputy Chief/Chief ➔ CEO

          Candidates resolved from the Division Operating Unit (or target_ou).

        Always prioritizes candidates who are not currently on leave.

        """

        if not ticket:
            return False, False, False
        t_sudo = ticket.sudo()

        cc_emp = t_sudo.contact_center_agent_id

        cc_user = cc_emp.user_id if cc_emp else False

        current_user = ticket.user_id or cc_user or self.env.user

        emp_obj = self.env["hr.employee"].sudo()

        current_emp = emp_obj.search([("user_id", "=", current_user.id)], limit=1) if current_user else False



        params = self.env["ir.config_parameter"].sudo()

        ceo_param = params.get_param("bunna_helpdesk.ceo_user_id")

        ceo_user = False

        if ceo_param and str(ceo_param).isdigit():

            ceo_user = self.env["res.users"].sudo().browse(int(ceo_param))

            if not ceo_user.exists() or not ceo_user.active:

                ceo_user = False



        is_primary = (journey == "primary_journey") or (not journey and not (escalation_type.startswith("other_") or escalation_type == "team_transfer"))
        if is_primary:
            escalater_user = current_user or self.env.user
            escalater_ous = self._get_escalater_operating_units(escalater_user, ticket)
            escalater_is_cc = bool(
                self.is_contact_center_frontline
                or self.is_contact_center_backline
                or self.is_contact_center_team_leader
                or getattr(escalater_user, "helpdesk_role", "").startswith("contact_center")
                or escalater_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                or escalater_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                or escalater_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                or escalater_user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                or any("contact center" in (o.name or "").lower() for o in escalater_ous)
                or (ticket and ticket.sudo().contact_center_agent_id and ticket.sudo().contact_center_agent_id.user_id == escalater_user)
            )
            ou = escalater_ous[:1] if escalater_ous else (
                (escalater_user.default_operating_unit_id if hasattr(escalater_user, "default_operating_unit_id") and escalater_user.default_operating_unit_id else False)
                or (escalater_user.operating_unit_ids[:1] if hasattr(escalater_user, "operating_unit_ids") and escalater_user.operating_unit_ids else False)
                or (ticket.operating_unit_id if ticket else False)
            )
            team = self.env["helpdesk.ticket.team"].search([("operating_unit_id", "=", ou.id)], limit=1) if ou else ticket.team_id
        else:
            ou = target_ou or ticket.operating_unit_id
            team = self.env["helpdesk.ticket.team"].search([("operating_unit_id", "=", ou.id)], limit=1) if ou else ticket.team_id
        ou_users = self._get_ou_users(ou)

        def _pick_best(recordset):
            if not recordset:
                return False
            valid_set = recordset.filtered(lambda u: u.id != current_user.id and u.id != self.env.user.id)
            if not valid_set:
                valid_set = recordset.filtered(lambda u: u.id != current_user.id)
            if not valid_set:
                return False
            avail = valid_set.filtered(lambda u: not getattr(u, "is_on_leave", False))
            pool = avail if avail else valid_set
            regular = pool.filtered(lambda u: u.id not in (1, 2) and not getattr(u, "is_admin", lambda: False)())
            return regular[0] if regular else pool[0]

        # ── Primary Track ─────────────────────────────────────────────────────
        if escalation_type in ("contact_center", "contact_center_front_line"):
            cc_users = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    getattr(u, "helpdesk_role", "") in ("contact_center_front_line", "contact_center")
                    or (
                        u.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                        and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                    )
                )
            )
            return _pick_best(cc_users), team, ou

        elif escalation_type == "contact_center_back_line":
            cc_users = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    getattr(u, "helpdesk_role", "") == "contact_center_back_line"
                    or (
                        u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                        and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                        and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                    )
                )
            )
            return _pick_best(cc_users), team, ou

        elif escalation_type == "contact_center_team_leader":
            cc_users = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    getattr(u, "helpdesk_role", "") == "contact_center_team_leader"
                    or (
                        u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                        and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                    )
                )
            )
            return _pick_best(cc_users), team, ou

        elif escalation_type == "contact_center_director":
            cc_users = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    getattr(u, "helpdesk_role", "") == "contact_center_director"
                    or u.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
                )
            )
            return _pick_best(cc_users), team, ou



        elif escalation_type in ("front_line", "frontend"):
            users = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    (getattr(u, "helpdesk_role", "") in ("front_line", "frontend", "support", "officer") or u.has_group("bunna_helpdesk.group_helpdesk_front_line"))
                    and getattr(u, "helpdesk_role", "") != "contact_center_front_line"
                    and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                    and not u.has_group("bunna_helpdesk.group_helpdesk_back_line")
                )
            )
            return _pick_best(users), team, ou

        elif escalation_type in ("back_line", "backend", "peer_backend"):
            backend_users = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    (getattr(u, "helpdesk_role", "") in ("back_line", "backend", "fullstack", "database", "qa", "senior_principal") or u.has_group("bunna_helpdesk.group_helpdesk_back_line"))
                    and getattr(u, "helpdesk_role", "") != "contact_center_back_line"
                    and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                    and not u.has_group("bunna_helpdesk.group_helpdesk_team_leader")
                    and not u.has_group("bunna_helpdesk.group_helpdesk_director")
                )
            )
            return _pick_best(backend_users), team, ou



        elif escalation_type in ("team_leader", "line_manager", "manager"):

            # 1. Check direct manager in hr.employee hierarchy if in target operating unit and not current assignee

            if current_emp and current_emp.parent_id and current_emp.parent_id.user_id:

                mgr = current_emp.parent_id.user_id

                if mgr != current_user and mgr in ou_users and not getattr(mgr, "is_on_leave", False):

                    return mgr, team, ou

            # 2. Check operating unit users with team leader / manager role

            leaders = ou_users.filtered(

                lambda u: u.id != current_user.id and getattr(u, "helpdesk_role", "") in ("team_leader", "supervisor", "manager")

            )

            best_leader = _pick_best(leaders)

            if best_leader:

                return best_leader, team, ou

            # 3. Check operating unit users with admin role or manager privileges

            admin_leaders = ou_users.filtered(

                lambda u: u.id != current_user.id and (getattr(u, "helpdesk_role", "") == "admin" or u.has_group("bunna_helpdesk.group_helpdesk_manager"))

            )

            best_admin = _pick_best(admin_leaders)

            if best_admin:

                return best_admin, team, ou

            # 4. Fallback to direct parent manager if in operating unit

            if current_emp and current_emp.parent_id and current_emp.parent_id.user_id:

                mgr = current_emp.parent_id.user_id

                if mgr != current_user and mgr in ou_users:

                    return mgr, team, ou

            return False, team, ou



        elif escalation_type in ("directorate", "director"):

            # Manager-based hierarchy: Director = Team Leader's actual manager (parent_id)

            _emp, mgr_user, _rel, err = ticket._get_manager_escalation_target(current_emp, "directorate")

            if err:

                return False, team, ou

            if mgr_user and not getattr(mgr_user, "is_on_leave", False):

                return mgr_user, team, ou

            # Fallback: walk up 1 level from current assignee

            if current_emp and current_emp.parent_id and current_emp.parent_id.user_id:

                parent_user = current_emp.parent_id.user_id

                if parent_user != current_user:

                    return parent_user, team, ou

            return False, team, ou



        elif escalation_type in ("team_leader_to_deputy_chief", "deputy_chief", "deputy_cto"):

            # Manager-based hierarchy: Deputy Chief / Chief = Director's actual manager

            esc_key = "team_leader_to_deputy_chief" if escalation_type == "team_leader_to_deputy_chief" else "deputy_chief"

            _emp, mgr_user, _rel, err = ticket._get_manager_escalation_target(current_emp, esc_key)

            if err:

                return False, team, ou

            if mgr_user and not getattr(mgr_user, "is_on_leave", False):

                return mgr_user, team, ou

            # Fallback: walk up hierarchy

            if current_emp:

                curr = current_emp

                steps = 2 if esc_key == "team_leader_to_deputy_chief" else 1

                for _step in range(steps):

                    if curr and curr.parent_id:

                        curr = curr.parent_id

                if curr and curr.user_id and curr.user_id != current_user:

                    return curr.user_id, team, ou

            return False, team, ou



        elif escalation_type in ("chief", "cido"):

            # Manager-based hierarchy: Chief = Director's or Deputy Chief's actual manager

            _emp, mgr_user, _rel, err = ticket._get_manager_escalation_target(current_emp, "chief")

            if err:

                return False, team, ou

            if mgr_user and not getattr(mgr_user, "is_on_leave", False):

                return mgr_user, team, ou

            # Fallback: walk up 1 level

            if current_emp and current_emp.parent_id and current_emp.parent_id.user_id:

                parent_user = current_emp.parent_id.user_id

                if parent_user != current_user:

                    return parent_user, team, ou

            return False, team, ou



        elif escalation_type in ("ceo", "other_ceo"):

            if ceo_user and not getattr(ceo_user, "is_on_leave", False):

                return ceo_user, team, ou

            if current_emp:

                curr = current_emp

                while curr and curr.parent_id:

                    curr = curr.parent_id

                if curr and curr.user_id and not getattr(curr.user_id, "is_on_leave", False):

                    return curr.user_id, team, ou

            ceo_role_users = self.env["res.users"].sudo().search([("helpdesk_role", "=", "ceo"), ("active", "=", True)])

            return (_pick_best(ceo_role_users) or ceo_user or False), team, ou



        # ── Cross-Operating Unit Track ────────────────────────────────────────

        elif escalation_type in ("other_work", "team_transfer"):

            target_o = ou

            if not target_ou and ticket.service_id and ticket.service_id.operating_unit_id:

                target_o = ticket.service_id.operating_unit_id

            target_ou_users = self._get_ou_users(target_o)

            target_u = _pick_best(target_ou_users)

            target_t = self.env["helpdesk.ticket.team"].search([("operating_unit_id", "=", target_o.id)], limit=1) if target_o else team

            return target_u, target_t, target_o



        elif escalation_type == "other_officer":
            officers = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    (getattr(u, "helpdesk_role", "") in ("officer", "front_line", "frontend", "support") or u.has_group("bunna_helpdesk.group_helpdesk_front_line"))
                    and getattr(u, "helpdesk_role", "") != "contact_center_front_line"
                    and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
                    and not u.has_group("bunna_helpdesk.group_helpdesk_back_line")
                )
            )
            return _pick_best(officers), team, ou

        elif escalation_type == "other_senior_principal":
            seniors = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    (getattr(u, "helpdesk_role", "") in ("senior_principal", "back_line", "backend", "fullstack", "database", "qa") or u.has_group("bunna_helpdesk.group_helpdesk_back_line"))
                    and getattr(u, "helpdesk_role", "") != "contact_center_back_line"
                    and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
                    and not u.has_group("bunna_helpdesk.group_helpdesk_team_leader")
                    and not u.has_group("bunna_helpdesk.group_helpdesk_director")
                )
            )
            return _pick_best(seniors), team, ou

        elif escalation_type == "other_manager_team_leader":
            managers = ou_users.filtered(
                lambda u: u.id != current_user.id and (
                    (getattr(u, "helpdesk_role", "") in ("team_leader", "manager", "supervisor") or u.has_group("bunna_helpdesk.group_helpdesk_team_leader"))
                    and getattr(u, "helpdesk_role", "") != "contact_center_team_leader"
                    and not u.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
                    and not u.has_group("bunna_helpdesk.group_helpdesk_director")
                )
            )
            target_u = _pick_best(managers) or (team.user_id if team and team.user_id else False)
            return target_u, team, ou



        elif escalation_type == "other_directorate":

            # 1. Check director users in the target operating unit

            dir_users = ou_users.filtered(lambda u: getattr(u, "helpdesk_role", "") in ("directorate", "director"))

            if dir_users:

                return _pick_best(dir_users), team, ou

            # 2. Check parent operating unit (e.g. Directorate OU above a Branch/District)

            dir_ou = ou.parent_unit if ou and ou.parent_unit else ticket.directorate_operating_unit_id

            if dir_ou and dir_ou != ou:

                parent_dir_users = self._get_ou_users(dir_ou).filtered(lambda u: getattr(u, "helpdesk_role", "") in ("directorate", "director"))

                if parent_dir_users:

                    return _pick_best(parent_dir_users), team, dir_ou

            # 3. Manager-based hierarchy fallback: director = team leader's actual manager

            _emp, mgr_user, _rel, err = ticket._get_manager_escalation_target(current_emp, "other_directorate")

            if not err and mgr_user and not getattr(mgr_user, "is_on_leave", False):

                return mgr_user, team, ou

            return False, team, ou



        elif escalation_type == "other_deputy_chief_chief":

            # Manager-based: Chief = Director's actual manager in the other OU journey

            _emp, mgr_user, _rel, err = ticket._get_manager_escalation_target(current_emp, "other_deputy_chief_chief")

            if err:

                dep_chief_users = self.env["res.users"].sudo().search([("helpdesk_role", "in", ("deputy_chief", "deputy_cto")), ("active", "=", True)])

                return (_pick_best(dep_chief_users) or False), team, ou

            if mgr_user and not getattr(mgr_user, "is_on_leave", False):

                return mgr_user, team, ou

            return False, team, ou



        return False, team, ou



    def action_escalate(self):
        self.ensure_one()
        if self.is_contact_center_frontline and self.escalation_journey == "other_work_journey":
            raise ValidationError(_("Contact Center Frontline agents cannot escalate to other operating units. Please escalate within Contact Center."))
        # Creator of a rejected ticket can re-escalate to re-route it
        if self.ticket_id.is_rejected or (self.ticket_id.stage_id and "reject" in (self.ticket_id.stage_id.name or "").lower()):
            if self.ticket_id.create_uid.id != self.env.uid and not self.env.user.has_group("bunna_helpdesk.group_helpdesk_manager"):
                raise ValidationError(_("Only the ticket creator or a Helpdesk Administrator can escalate a rejected ticket."))
        # Synchronize escalation_type from active journey proxy field
        if self.is_contact_center_frontline and self.escalation_journey == "primary_journey" and self.escalation_type_primary_cc_frontline:
            self.escalation_type = self.escalation_type_primary_cc_frontline
        elif self.is_contact_center_backline and self.escalation_journey == "primary_journey" and self.escalation_type_primary_cc_backline:
            self.escalation_type = self.escalation_type_primary_cc_backline
        elif self.is_contact_center_team_leader and self.escalation_journey == "primary_journey" and self.escalation_type_primary_cc_team_leader:
            self.escalation_type = self.escalation_type_primary_cc_team_leader
        elif self.is_regular_frontline and self.escalation_journey == "primary_journey" and self.escalation_type_primary_frontline:
            self.escalation_type = self.escalation_type_primary_frontline
        elif not self.is_director and self.escalation_journey == "primary_journey" and self.escalation_type_primary_non_director:
            self.escalation_type = self.escalation_type_primary_non_director
        elif not self.is_director and self.escalation_journey == "other_work_journey" and self.escalation_type_other_non_director:
            self.escalation_type = self.escalation_type_other_non_director
        elif self.is_director and self.escalation_journey == "primary_journey" and self.escalation_type_primary:
            self.escalation_type = self.escalation_type_primary
        elif self.is_director and self.escalation_journey == "other_work_journey" and self.escalation_type_other:
            self.escalation_type = self.escalation_type_other


        # Strict security enforcement: Only users with Directorate privilege can escalate to Deputy Chief / Chief / CEO
        director_only_types = ("deputy_chief", "chief", "ceo", "team_leader_to_deputy_chief", "other_deputy_chief_chief", "other_ceo")
        if self.escalation_type in director_only_types:
            if not self.is_director:
                raise ValidationError(_("Only users with Directorate privilege can escalate to Deputy Chief, Chief Officer, or CEO."))

        if not self.reason:
            stage_dict = dict(self.PRIMARY_ESCALATION_SELECTION + self.CC_BACKLINE_PRIMARY_ESCALATION_SELECTION + self.CC_FRONTLINE_PRIMARY_ESCALATION_SELECTION + self.OTHER_ESCALATION_SELECTION)
            stage_name = stage_dict.get(self.escalation_type, self.escalation_type) or "Next Stage"
            self.reason = _("Escalated to %s") % stage_name

        if not self.target_user_id:
            raise ValidationError(_("Please select an Assigned User (team member) in the 'Assign To' field before escalating."))

        if self.escalation_journey == "other_work_journey" or (self.escalation_type and self.escalation_type.startswith("other_")):
            if not self.target_operating_unit_id:
                raise ValidationError(_("Please select the Target Responsible Work Unit before escalating to another Work Unit."))

        # ── Server-side validation: ensure target user is in the eligible OU users ──
        if self.target_user_id and self.operating_unit_user_ids:
            if self.target_user_id not in self.operating_unit_user_ids:
                if self.escalation_journey == "primary_journey":
                    escalater_ous = self._get_escalater_operating_units(self.current_user_id or self.env.user, self.ticket_id)
                    ou_name = escalater_ous[:1].name if escalater_ous else _("the primary operating unit")
                else:
                    ou_name = (
                        self.target_operating_unit_id.name
                        if (self.escalation_journey == "other_work_journey" and self.target_operating_unit_id)
                        else (self.operating_unit_id.name or _("the responsible division operating unit"))
                    )
                raise ValidationError(_(
                    "The selected assignee '%s' is not a member of %s. "
                    "Please select a valid team member from the operating unit."
                ) % (self.target_user_id.name, ou_name))

        target_ou = self.target_operating_unit_id
        if self.escalation_journey == "primary_journey" or (self.escalation_type and self.escalation_type.startswith("contact_center_")):
            # STRICT: Sub Service Provider (ticket.operating_unit_id) must NEVER be altered during Primary Journey / Contact Center escalations
            target_ou = self.ticket_id.operating_unit_id or self.target_operating_unit_id

        self.ticket_id.sudo().action_perform_hierarchical_escalation(
            escalation_type=self.escalation_type,
            target_user_id=self.target_user_id,
            target_team_id=self.target_team_id,
            target_operating_unit_id=target_ou,
            reason=self.reason,
            escalation_journey=self.escalation_journey,
        )

        if self.notify_customer:
            channel = self.notification_channel or "sms"
            self.ticket_id._bunna_dispatch_after_commit("acceptance", channels=(channel,), reset_flags=True)

        return {"type": "ir.actions.act_window_close"}
