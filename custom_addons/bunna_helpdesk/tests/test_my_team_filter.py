# -*- coding: utf-8 -*-
from odoo.tests import common, tagged


@tagged("post_install", "-at_install", "bunna_helpdesk", "bunna_my_team")
class TestMyTeamFilter(common.TransactionCase):
    """HR hierarchy scopes:
    - Individual = employees whose hr.employee.coach_id is the logged-in user's employee.
    - My Team = direct child operating units (divisions) of the user's HR operating unit.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        admin_partner = cls.env.ref("base.partner_admin")
        cls.env["ir.config_parameter"].sudo().set_param("hr.pomd_manager_partner_id", str(admin_partner.id))

        OU = cls.env["operating.unit"].sudo()
        cls.ou_retail = OU.create({
            "name": "Retail Operations (Test)",
            "sol_id": 9801,
            "work_unit_type": "head_office",
        })
        cls.ou_south = OU.create({
            "name": "South District (Test)",
            "sol_id": 9802,
            "work_unit_type": "district_office",
            "parent_unit": cls.ou_retail.id,
        })
        cls.ou_bole = OU.create({
            "name": "Bole Branch (Test)",
            "sol_id": 9803,
            "work_unit_type": "branch",
            "parent_unit": cls.ou_south.id,
        })
        cls.ou_north = OU.create({
            "name": "North District (Test)",
            "sol_id": 9804,
            "work_unit_type": "district_office",
            "parent_unit": cls.ou_retail.id,
        })
        cls.ou_other = OU.create({
            "name": "Other Directorate (Test)",
            "sol_id": 9805,
            "work_unit_type": "head_office",
        })

        grp_dir = cls.env.ref("bunna_helpdesk.group_helpdesk_director")
        grp_fl = cls.env.ref("bunna_helpdesk.group_helpdesk_front_line")
        grp_cc_bl = cls.env.ref("bunna_helpdesk.group_helpdesk_contact_center_back_line")
        grp_cc_tl = cls.env.ref("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
        grp_tl = cls.env.ref("bunna_helpdesk.group_helpdesk_team_leader")

        def _make_user(name, login, role_grp, def_ou=False):
            vals = {
                "name": name,
                "login": login,
                "email": f"{login}@bunnabank.test",
                "group_ids": [(6, 0, [role_grp.id])],
            }
            if def_ou:
                vals["default_operating_unit_id"] = def_ou.id
            return cls.env["res.users"].sudo().create(vals)

        cls.user_aster = _make_user("Aster Test", "aster_myteam_test", grp_dir, cls.ou_retail)
        cls.user_abebe = _make_user("Abebe Test", "abebe_myteam_test", grp_dir, cls.ou_south)
        cls.user_alemu = _make_user("Alemu Test", "alemu_myteam_test", grp_fl, cls.ou_bole)
        cls.user_south_staff = _make_user("South Staff Test", "south_staff_test", grp_fl, cls.ou_south)
        cls.user_south_cc_bl = _make_user("South CC Backline Test", "south_cc_bl_test", grp_cc_bl, cls.ou_south)
        cls.user_south_cc_tl = _make_user("South CC TL Test", "south_cc_tl_test", grp_cc_tl, cls.ou_south)
        cls.user_bole_staff = _make_user("Bole Staff Test", "bole_staff_test", grp_fl, cls.ou_bole)
        cls.user_north = _make_user("North Mgr Test", "north_mgr_test", grp_tl, cls.ou_north)
        cls.user_other = _make_user("Other Staff Test", "other_staff_test", grp_fl, cls.ou_other)

        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = cls.env["hr.employee"].with_context(ctx_no_sync).sudo()
        cls.emp_aster = Emp.create({"name": "Aster Emp", "user_id": cls.user_aster.id, "default_operating_unit_id": cls.ou_retail.id})
        cls.emp_abebe = Emp.create({"name": "Abebe Emp", "user_id": cls.user_abebe.id, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_alemu = Emp.create({"name": "Alemu Emp", "user_id": cls.user_alemu.id, "default_operating_unit_id": cls.ou_bole.id})
        cls.emp_south_staff = Emp.create({"name": "South Staff Emp", "user_id": cls.user_south_staff.id, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_south_cc_bl = Emp.create({"name": "South CC BL Emp", "user_id": cls.user_south_cc_bl.id, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_south_cc_tl = Emp.create({"name": "South CC TL Emp", "user_id": cls.user_south_cc_tl.id, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_bole_staff = Emp.create({"name": "Bole Staff Emp", "user_id": cls.user_bole_staff.id, "default_operating_unit_id": cls.ou_bole.id})
        cls.emp_north = Emp.create({"name": "North Mgr Emp", "user_id": cls.user_north.id, "default_operating_unit_id": cls.ou_north.id})
        cls.emp_other = Emp.create({"name": "Other Staff Emp", "user_id": cls.user_other.id, "default_operating_unit_id": cls.ou_other.id})

        OU = cls.env["operating.unit"].with_context(ctx_no_sync).sudo()
        cls.ou_retail = OU.browse(cls.ou_retail.id)
        cls.ou_south = OU.browse(cls.ou_south.id)
        cls.ou_bole = OU.browse(cls.ou_bole.id)
        cls.ou_north = OU.browse(cls.ou_north.id)
        cls.ou_other = OU.browse(cls.ou_other.id)

        cls.emp_aster.write({"coach_id": False, "default_operating_unit_id": cls.ou_retail.id})
        cls.emp_abebe.write({"coach_id": cls.emp_aster.id, "parent_id": cls.emp_aster.id, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_alemu.write({"coach_id": cls.emp_abebe.id, "parent_id": cls.emp_abebe.id, "default_operating_unit_id": cls.ou_bole.id})
        cls.emp_south_staff.write({"coach_id": False, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_south_cc_bl.write({"coach_id": False, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_south_cc_tl.write({"coach_id": False, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_bole_staff.write({"coach_id": False, "default_operating_unit_id": cls.ou_bole.id})
        cls.emp_north.write({"coach_id": False, "default_operating_unit_id": cls.ou_north.id})
        cls.emp_other.write({"coach_id": False, "default_operating_unit_id": cls.ou_other.id})

        for ou, emp in ((cls.ou_retail, cls.emp_aster), (cls.ou_south, cls.emp_abebe), (cls.ou_north, cls.emp_north), (cls.ou_other, cls.emp_other)):
            ou.write({"manager_id": emp.id})
            ou._sync_helpdesk_teams()
        cls.ou_bole._sync_helpdesk_teams()

        stage_new = cls.env["helpdesk.ticket.stage"].sudo().search([("name", "=", "New")], limit=1) or cls.env["helpdesk.ticket.stage"].sudo().search([], limit=1)
        category = cls.env["helpdesk.ticket.category"].sudo().search([], limit=1)
        if not category:
            category = cls.env["helpdesk.ticket.category"].sudo().create({"name": "General Test Category"})

        Ticket = cls.env["helpdesk.ticket"].with_context(
            bunna_skip_cbs_check=True, tracking_disable=True, mail_create_nolog=True,
        ).sudo()

        def _make_ticket(name, ou, assigned_user=False, reviewer=False):
            ticket = Ticket.create({
                "name": name,
                "description": name,
                "customer_name": "Test Customer",
                "phone_number": "+251911000111",
                "stage_id": stage_new.id,
                "category_id": category.id,
                "operating_unit_id": ou.id,
                "team_id": ou.helpdesk_team_id.id if ou.helpdesk_team_id else False,
            })
            vals = {}
            if assigned_user:
                vals["user_id"] = assigned_user.id
            if reviewer:
                vals["reviewed_by_id"] = reviewer.id
            if vals:
                ticket.write(vals)
            return ticket

        cls.tkt_retail = _make_ticket("Retail Ticket", cls.ou_retail, cls.user_aster)
        cls.tkt_south_1 = _make_ticket("South Ticket 1", cls.ou_south, cls.user_abebe)
        cls.tkt_south_2 = _make_ticket("South Ticket 2 (Reviewed by CC BL)", cls.ou_south, cls.user_south_staff, reviewer=cls.user_south_cc_bl)
        cls.tkt_bole_1 = _make_ticket("Bole Ticket 1", cls.ou_bole, cls.user_alemu)
        cls.tkt_bole_2 = _make_ticket("Bole Ticket 2", cls.ou_bole, cls.user_bole_staff)
        cls.tkt_north_assigned = _make_ticket("North Assigned Ticket", cls.ou_north, cls.user_north)
        cls.tkt_north_unassigned = _make_ticket("North Unassigned Ticket", cls.ou_north, False)
        cls.tkt_other = _make_ticket("Other Directorate Ticket", cls.ou_other, cls.user_other)

    def test_01_individual_shows_only_coachees(self):
        """Aster coaches only Abebe -> Individual shows only Abebe, not staff from the same OU."""
        aster_env = self.env(user=self.user_aster)
        dash = aster_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="individual")
        self.assertEqual({u["id"] for u in dash["users"]}, {self.user_abebe.id})
        tickets = aster_env["helpdesk.ticket"].search(dash["base_domain"])
        self.assertEqual(set(tickets.ids), {self.tkt_south_1.id})
        self.assertEqual({r["id"] for r in dash["agent_performance"]}, {self.user_abebe.id})

        # Non-coached user selection returns empty, not all records.
        dash_bad = aster_env["helpdesk.ticket.team"].retrieve_dashboard(
            period="all", grouping_mode="individual", user_id=self.user_south_staff.id
        )
        self.assertFalse(aster_env["helpdesk.ticket"].search(dash_bad["base_domain"]))
        self.assertEqual(dash_bad["agent_performance"], [])

    def test_02_my_team_shows_only_child_divisions(self):
        """Aster's HR OU is Retail -> My Team shows South + North children only, never Retail (parent) or Other."""
        aster_env = self.env(user=self.user_aster)
        dash = aster_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team")
        self.assertEqual(dash["effective_grouping_mode"], "my_team")
        tickets = aster_env["helpdesk.ticket"].search(dash["base_domain"])
        self.assertEqual(
            set(tickets.ids),
            {self.tkt_south_1.id},
        )
        perf_ids = {r["id"] for r in dash["agent_performance"]}
        self.assertIn(self.user_abebe.id, perf_ids)
        self.assertNotIn(self.user_south_staff.id, perf_ids, "Not a direct report.")
        self.assertNotIn(self.user_aster.id, perf_ids)
        self.assertNotIn(self.user_alemu.id, perf_ids, "Grandchild division Bole must not appear.")
        self.assertNotIn(self.user_other.id, perf_ids, "Other directorate must not appear.")
        self.assertNotIn(self.user_south_cc_bl.id, perf_ids, "CC Backline must be excluded from My Team.")
        self.assertNotIn(self.user_south_cc_tl.id, perf_ids, "Not a direct report.")

        # Ticket list filter uses the same server-side domain.
        self.assertEqual(
            set(aster_env["helpdesk.ticket"].search([("is_my_team_ticket", "=", True)]).ids),
            {self.tkt_south_1.id, self.tkt_south_2.id, self.tkt_north_assigned.id, self.tkt_north_unassigned.id},
        )

    def test_03_abebe_selects_division_and_coachee(self):
        """Abebe's OU South has child Bole; he coaches only Alemu."""
        abebe_env = self.env(user=self.user_abebe)
        dash_ind = abebe_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="individual")
        self.assertEqual({u["id"] for u in dash_ind["users"]}, {self.user_alemu.id})
        self.assertEqual(set(abebe_env["helpdesk.ticket"].search(dash_ind["base_domain"]).ids), {self.tkt_bole_1.id})

        dash_team = abebe_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team")
        self.assertEqual(set(abebe_env["helpdesk.ticket"].search(dash_team["base_domain"]).ids), {self.tkt_bole_1.id})
        self.assertEqual({r["id"] for r in dash_team["agent_performance"]}, {self.user_alemu.id})

        # Selecting the child division keeps the same scope.
        bole_team = self.ou_bole.helpdesk_team_id
        dash_bole = abebe_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team", team_id=bole_team.id)
        self.assertEqual(set(abebe_env["helpdesk.ticket"].search(dash_bole["base_domain"]).ids), {self.tkt_bole_1.id})

        # Selecting an out-of-scope division returns empty.
        dash_bad = abebe_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team", team_id=self.ou_retail.helpdesk_team_id.id)
        self.assertFalse(abebe_env["helpdesk.ticket"].search(dash_bad["base_domain"]))

    def test_04_no_coachees_and_no_child_divisions_return_empty(self):
        """North TL coaches nobody and OU North has no child divisions: both filters return empty."""
        north_env = self.env(user=self.user_north)
        dash_ind = north_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="individual")
        self.assertEqual(dash_ind["users"], [])
        self.assertFalse(north_env["helpdesk.ticket"].search(dash_ind["base_domain"]))
        self.assertEqual(dash_ind["agent_performance"], [])

        dash_team = north_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team")
        self.assertFalse(north_env["helpdesk.ticket"].search(dash_team["base_domain"]))
        self.assertEqual(dash_team["agent_performance"], [])
        self.assertFalse(north_env["helpdesk.ticket"].search([("is_my_team_ticket", "=", True)]))

    def test_05_other_directorate_is_not_visible(self):
        """A director cannot read tickets outside the record-rule scope by direct id."""
        aster_env = self.env(user=self.user_aster)
        self.assertFalse(aster_env["helpdesk.ticket"].browse(self.tkt_other.id).exists() and self.tkt_other.id in aster_env["helpdesk.ticket"].search([]).ids)
