# -*- coding: utf-8 -*-
from odoo.tests import common, tagged


@tagged("post_install", "-at_install", "bunna_helpdesk", "bunna_my_team")
class TestMyTeamFilter(common.TransactionCase):
    """Test 1-level hr.employee.coach_id 'My Team' filter across Tickets, Dashboard, and Agent Performance."""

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

        # Aster: Retail Operations manager (Director), coaches Abebe
        cls.user_aster = _make_user("Aster Test", "aster_myteam_test", grp_dir, cls.ou_retail)
        # Abebe: South District manager (Director), coaches Alemu
        cls.user_abebe = _make_user("Abebe Test", "abebe_myteam_test", grp_dir, cls.ou_south)
        # Alemu: Bole Branch user (Frontline), coaches no one
        cls.user_alemu = _make_user("Alemu Test", "alemu_myteam_test", grp_fl, cls.ou_bole)
        # Additional South District staff & CC Backline user & CC Team Leader
        cls.user_south_staff = _make_user("South Staff Test", "south_staff_test", grp_fl, cls.ou_south)
        cls.user_south_cc_bl = _make_user("South CC Backline Test", "south_cc_bl_test", grp_cc_bl, cls.ou_south)
        cls.user_south_cc_tl = _make_user("South CC TL Test", "south_cc_tl_test", grp_cc_tl, cls.ou_south)
        # Bole Branch second staff
        cls.user_bole_staff = _make_user("Bole Staff Test", "bole_staff_test", grp_fl, cls.ou_bole)
        # North District user (for multi-unit coaching & security boundary test)
        cls.user_north = _make_user("North Mgr Test", "north_mgr_test", grp_tl, cls.ou_north)
        # Restricted Team Leader who coaches North Mgr, but has no OU/subordinate access to North unassigned tickets
        cls.user_restricted_tl = _make_user("Restricted TL Test", "restricted_tl_myteam", grp_tl, cls.ou_retail)

        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = cls.env["hr.employee"].with_context(ctx_no_sync).sudo()
        cls.emp_aster = Emp.create({
            "name": "Aster Emp",
            "user_id": cls.user_aster.id,
            "default_operating_unit_id": cls.ou_retail.id,
        })
        cls.emp_abebe = Emp.create({
            "name": "Abebe Emp",
            "user_id": cls.user_abebe.id,
            "default_operating_unit_id": cls.ou_south.id,
        })
        cls.emp_alemu = Emp.create({
            "name": "Alemu Emp",
            "user_id": cls.user_alemu.id,
            "default_operating_unit_id": cls.ou_bole.id,
        })
        cls.emp_south_staff = Emp.create({
            "name": "South Staff Emp",
            "user_id": cls.user_south_staff.id,
            "default_operating_unit_id": cls.ou_south.id,
        })
        cls.emp_south_cc_bl = Emp.create({
            "name": "South CC BL Emp",
            "user_id": cls.user_south_cc_bl.id,
            "default_operating_unit_id": cls.ou_south.id,
        })
        cls.emp_south_cc_tl = Emp.create({
            "name": "South CC TL Emp",
            "user_id": cls.user_south_cc_tl.id,
            "default_operating_unit_id": cls.ou_south.id,
        })
        cls.emp_bole_staff = Emp.create({
            "name": "Bole Staff Emp",
            "user_id": cls.user_bole_staff.id,
            "default_operating_unit_id": cls.ou_bole.id,
        })
        cls.emp_north = Emp.create({
            "name": "North Mgr Emp",
            "user_id": cls.user_north.id,
            "default_operating_unit_id": cls.ou_north.id,
        })
        cls.emp_restricted_tl = Emp.create({
            "name": "Restricted TL Emp",
            "user_id": cls.user_restricted_tl.id,
            "default_operating_unit_id": cls.ou_retail.id,
        })

        OU = cls.env["operating.unit"].with_context(ctx_no_sync).sudo()
        # Note: use explicit ctx_no_sync so hr_employee_custom hierarchy sync does not
        # overwrite our test coach_id or default_operating_unit_id assignments.
        cls.ou_retail = OU.browse(cls.ou_retail.id)
        cls.ou_south = OU.browse(cls.ou_south.id)
        cls.ou_bole = OU.browse(cls.ou_bole.id)
        cls.ou_north = OU.browse(cls.ou_north.id)

        cls.emp_aster.write({"coach_id": False, "default_operating_unit_id": cls.ou_retail.id})
        cls.emp_abebe.write({"coach_id": cls.emp_aster.id, "parent_id": cls.emp_aster.id, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_alemu.write({"coach_id": cls.emp_abebe.id, "parent_id": cls.emp_abebe.id, "default_operating_unit_id": cls.ou_bole.id})
        cls.emp_south_staff.write({"coach_id": False, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_south_cc_bl.write({"coach_id": False, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_south_cc_tl.write({"coach_id": False, "default_operating_unit_id": cls.ou_south.id})
        cls.emp_bole_staff.write({"coach_id": False, "default_operating_unit_id": cls.ou_bole.id})
        cls.emp_north.write({"coach_id": cls.emp_restricted_tl.id, "default_operating_unit_id": cls.ou_north.id})
        cls.emp_restricted_tl.write({"coach_id": False, "default_operating_unit_id": cls.ou_retail.id})

        cls.ou_retail.write({"manager_id": cls.emp_aster.id})
        cls.ou_south.write({"manager_id": cls.emp_abebe.id})
        cls.ou_north.write({"manager_id": cls.emp_north.id})

        cls.ou_retail._sync_helpdesk_teams()
        cls.ou_south._sync_helpdesk_teams()
        cls.ou_bole._sync_helpdesk_teams()
        cls.ou_north._sync_helpdesk_teams()

        stage_new = cls.env["helpdesk.ticket.stage"].sudo().search([("name", "=", "New")], limit=1) or cls.env["helpdesk.ticket.stage"].sudo().search([], limit=1)
        category = cls.env["helpdesk.ticket.category"].sudo().search([], limit=1)
        if not category:
            category = cls.env["helpdesk.ticket.category"].sudo().create({"name": "General Test Category"})

        Ticket = cls.env["helpdesk.ticket"].with_context(
            bunna_skip_cbs_check=True,
            tracking_disable=True,
            mail_create_nolog=True,
        ).sudo()

        def _make_ticket(name, ou, assigned_user=False, reviewer=False):
            return Ticket.create({
                "name": name,
                "description": name,
                "customer_name": "Test Customer",
                "phone_number": "+251911000111",
                "stage_id": stage_new.id,
                "category_id": category.id,
                "operating_unit_id": ou.id,
                "team_id": ou.helpdesk_team_id.id if ou.helpdesk_team_id else False,
                "user_id": assigned_user.id if assigned_user else False,
                "reviewed_by_id": reviewer.id if reviewer else False,
            })

        cls.tkt_retail = _make_ticket("Retail Ticket", cls.ou_retail, cls.user_aster)
        cls.tkt_south_1 = _make_ticket("South Ticket 1", cls.ou_south, cls.user_abebe)
        cls.tkt_south_2 = _make_ticket("South Ticket 2 (Reviewed by CC BL)", cls.ou_south, cls.user_south_staff, reviewer=cls.user_south_cc_bl)
        cls.tkt_bole_1 = _make_ticket("Bole Ticket 1", cls.ou_bole, cls.user_alemu)
        cls.tkt_bole_2 = _make_ticket("Bole Ticket 2", cls.ou_bole, cls.user_bole_staff)
        cls.tkt_north_assigned = _make_ticket("North Assigned Ticket", cls.ou_north, cls.user_north)
        cls.tkt_north_unassigned = _make_ticket("North Unassigned Ticket", cls.ou_north, False)

    def test_01_aster_sees_only_south_district_one_level(self):
        """Aster coaches Abebe (South District) -> sees ONLY South District tickets & users, NOT Retail Ops or Bole Branch."""
        aster_env = self.env(user=self.user_aster)
        aster_tickets = aster_env["helpdesk.ticket"].search([("is_my_team_ticket", "=", True)])
        self.assertEqual(
            set(aster_tickets.ids),
            {self.tkt_south_1.id, self.tkt_south_2.id},
            "Aster My Team tickets must match only South District (1 level down).",
        )

        dash = aster_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team")
        self.assertEqual(dash["effective_grouping_mode"], "my_team")
        self.assertEqual(dash["case_status_kpi"]["total"], 2)

        drill_total = aster_env["helpdesk.ticket"].search(dash["base_domain"] + dash["drill_domains"]["total"])
        self.assertEqual(set(drill_total.ids), {self.tkt_south_1.id, self.tkt_south_2.id})

        perf_ids = {row["id"] for row in dash["agent_performance"]}
        self.assertIn(self.user_abebe.id, perf_ids)
        self.assertIn(self.user_south_staff.id, perf_ids)
        self.assertNotIn(self.user_aster.id, perf_ids, "Aster (own Retail Ops OU) must not be in South District Agent Performance.")
        self.assertNotIn(self.user_alemu.id, perf_ids, "Alemu (Bole Branch, 2nd level) must not appear in Aster My Team.")
        self.assertNotIn(self.user_south_cc_bl.id, perf_ids, "Exact Contact Center Backline user must be excluded from Agent Performance.")
        self.assertIn(self.user_south_cc_tl.id, perf_ids, "Contact Center Team Leader should NOT be treated as CC Backline for exclusion.")

    def test_02_abebe_sees_only_bole_branch_one_level(self):
        """Abebe coaches Alemu (Bole Branch) -> sees ONLY Bole Branch tickets & users, NOT South District."""
        abebe_env = self.env(user=self.user_abebe)
        abebe_tickets = abebe_env["helpdesk.ticket"].search([("is_my_team_ticket", "=", True)])
        self.assertEqual(
            set(abebe_tickets.ids),
            {self.tkt_bole_1.id, self.tkt_bole_2.id},
            "Abebe My Team tickets must match only Bole Branch.",
        )

        dash = abebe_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team")
        self.assertEqual(dash["effective_grouping_mode"], "my_team")
        self.assertEqual(dash["case_status_kpi"]["total"], 2)

        drill_total = abebe_env["helpdesk.ticket"].search(dash["base_domain"] + dash["drill_domains"]["total"])
        self.assertEqual(set(drill_total.ids), {self.tkt_bole_1.id, self.tkt_bole_2.id})

        perf_ids = {row["id"] for row in dash["agent_performance"]}
        self.assertEqual(perf_ids, {self.user_alemu.id, self.user_bole_staff.id})

    def test_03_alemu_coaches_no_one_gets_empty_result(self):
        """Alemu coaches no one -> My Team returns empty tickets and empty Agent Performance (never all records)."""
        alemu_env = self.env(user=self.user_alemu)
        alemu_my_team = alemu_env["helpdesk.ticket"].search([("is_my_team_ticket", "=", True)])
        self.assertFalse(alemu_my_team, "User coaching no one must get empty My Team ticket search.")

        dash = alemu_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team")
        self.assertEqual(dash["effective_grouping_mode"], "my_team")
        self.assertEqual(dash["case_status_kpi"]["total"], 0)
        self.assertEqual(dash["agent_performance"], [])
        drill_total = alemu_env["helpdesk.ticket"].search(dash["base_domain"] + dash["drill_domains"]["total"])
        self.assertFalse(drill_total)

    def test_04_multiple_coached_units_and_team_selector(self):
        """Coaching employees across multiple units includes all those units and allows narrowing to a single team."""
        self.emp_north.sudo().write({"coach_id": self.emp_aster.id})
        aster_env = self.env(user=self.user_aster)

        multi_tickets = aster_env["helpdesk.ticket"].search([("is_my_team_ticket", "=", True)])
        self.assertEqual(
            set(multi_tickets.ids),
            {self.tkt_south_1.id, self.tkt_south_2.id, self.tkt_north_assigned.id, self.tkt_north_unassigned.id},
        )

        dash_all = aster_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team")
        self.assertEqual(dash_all["case_status_kpi"]["total"], 4)
        perf_ids = {r["id"] for r in dash_all["agent_performance"]}
        self.assertIn(self.user_abebe.id, perf_ids)
        self.assertIn(self.user_north.id, perf_ids)

        south_team = self.ou_south.helpdesk_team_id
        dash_south = aster_env["helpdesk.ticket.team"].retrieve_dashboard(
            period="all", grouping_mode="my_team", team_id=south_team.id
        )
        self.assertEqual(dash_south["case_status_kpi"]["total"], 2)
        self.assertEqual({r["id"] for r in dash_south["agent_performance"]}, {self.user_abebe.id, self.user_south_staff.id, self.user_south_cc_tl.id})

    def test_05_my_team_respects_ir_rule_security(self):
        """My Team must never expose tickets or users blocked by ir.rule security rules."""
        tl_env = self.env(user=self.user_restricted_tl)
        # Restricted TL coaches North Mgr (so North District is a team unit),
        # but Restricted TL's ir.rule does not allow seeing unassigned North District tickets.
        visible_in_my_team = tl_env["helpdesk.ticket"].search([("is_my_team_ticket", "=", True)])
        self.assertNotIn(self.tkt_north_unassigned.id, visible_in_my_team.ids)

        dash = tl_env["helpdesk.ticket.team"].retrieve_dashboard(period="all", grouping_mode="my_team")
        drill_total = tl_env["helpdesk.ticket"].search(dash["base_domain"] + dash["drill_domains"]["total"])
        self.assertNotIn(self.tkt_north_unassigned.id, drill_total.ids)
