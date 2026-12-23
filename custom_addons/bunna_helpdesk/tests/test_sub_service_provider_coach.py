# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import common, tagged


@tagged("post_install", "-at_install", "bunna_helpdesk", "bunna_sub_service_provider")
class TestSubServiceProviderCoach(common.TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Prevent pre-existing hr_employee_custom._notify_pomd_manager_on_creation fallback bug
        # and avoid AD LDAP calls during unit tests
        admin_partner = cls.env.ref("base.partner_admin")
        cls.env["ir.config_parameter"].sudo().set_param("hr.pomd_manager_partner_id", str(admin_partner.id))

        cls.ou_ead = cls.env["operating.unit"].sudo().create({
            "name": "Enterprise App Dev Test OU",
            "sol_id": 9901,
            "work_unit_type": "head_office",
        })
        cls.ou_other = cls.env["operating.unit"].sudo().create({
            "name": "Other Test OU",
            "sol_id": 9902,
            "work_unit_type": "head_office",
        })

        grp_tl = cls.env.ref("bunna_helpdesk.group_helpdesk_team_leader")
        grp_fl = cls.env.ref("bunna_helpdesk.group_helpdesk_front_line")

        def _make_user(name, login, role_grp=grp_tl):
            vals = {
                "name": name,
                "login": login,
                "email": f"{login}@bunnabank.test",
            }
            if role_grp:
                vals["group_ids"] = [(6, 0, [role_grp.id])]
            return cls.env["res.users"].sudo().create(vals)

        cls.user_mgr = _make_user("Unit Manager Test", "ssp_mgr_test", grp_tl)
        cls.user_c1 = _make_user("Division Coach 1", "ssp_c1_test", grp_tl)
        cls.user_c2 = _make_user("Division Coach 2", "ssp_c2_test", grp_tl)
        cls.user_c3 = _make_user("Division Coach 3", "ssp_c3_test", grp_tl)
        cls.user_dev = _make_user("Developer Staff", "ssp_dev_test", grp_fl)
        cls.user_unauth_coach = _make_user("Unauthorized Coach", "ssp_unauth_coach", role_grp=None)
        # Ensure unauthorized user has no helpdesk groups
        cls.user_unauth_coach.sudo()._cleanup_orphaned_helpdesk_groups(force_all=True)
        cls.user_other_coach = _make_user("Other OU Coach", "ssp_other_coach", grp_tl)

        # Create employees without triggering OU manager hierarchy overwrite or AD sync during setup
        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = cls.env["hr.employee"].with_context(ctx_no_sync).sudo()
        Job = cls.env["hr.job"].sudo()
        cls.job_ead_mgr = Job.create({"name": "Enterprise Application Manager"})
        cls.job_c1 = Job.create({"name": "Application Support Lead"})
        cls.job_c2 = Job.create({"name": "Core Systems Lead"})
        cls.job_c3 = Job.create({"name": "Integration Lead"})
        cls.job_dev = Job.create({"name": "Software Developer"})
        cls.job_other = Job.create({"name": "Other Unit Division Lead"})
        cls.job_no_hd = Job.create({"name": "Operations Division Lead"})

        cls.emp_mgr = Emp.create({
            "name": "Unit Manager Emp",
            "user_id": cls.user_mgr.id,
            "default_operating_unit_id": cls.ou_ead.id,
            "job_id": cls.job_ead_mgr.id,
            "job_title": "Legacy Title",
        })
        cls.ou_ead.with_context(ctx_no_sync).sudo().write({"manager_id": cls.emp_mgr.id})

        cls.emp_c1 = Emp.create({
            "name": "Division Coach 1 Emp",
            "user_id": cls.user_c1.id,
            "default_operating_unit_id": cls.ou_ead.id,
            "job_id": cls.job_c1.id,
            "coach_id": cls.emp_mgr.id,
        })
        cls.emp_c2 = Emp.create({
            "name": "Division Coach 2 Emp",
            "user_id": cls.user_c2.id,
            "default_operating_unit_id": cls.ou_ead.id,
            "job_id": cls.job_c2.id,
            "coach_id": cls.emp_mgr.id,
        })
        cls.emp_c3 = Emp.create({
            "name": "Division Coach 3 Emp",
            "user_id": cls.user_c3.id,
            "default_operating_unit_id": cls.ou_ead.id,
            "job_id": cls.job_c3.id,
            "coach_id": cls.emp_mgr.id,
        })

        # Staff coached by the 3 division coaches
        # Note: assign coach_id via write() after creation because hr_employee_custom.create()
        # defaults coach_id to ou.manager_id when default_operating_unit_id is in create vals.
        cls.emp_dev1 = Emp.create({
            "name": "Dev 1 Emp",
            "user_id": cls.user_dev.id,
            "default_operating_unit_id": cls.ou_ead.id,
            "job_id": cls.job_dev.id,
        })
        cls.emp_dev1.write({"coach_id": cls.emp_c1.id})
        cls.emp_dev2 = Emp.create({
            "name": "Dev 2 Emp",
            "default_operating_unit_id": cls.ou_ead.id,
        })
        cls.emp_dev2.write({"coach_id": cls.emp_c2.id})
        cls.emp_dev3 = Emp.create({
            "name": "Dev 3 Emp",
            "default_operating_unit_id": cls.ou_ead.id,
        })
        cls.emp_dev3.write({"coach_id": cls.emp_c3.id})

        # Coach in EAD WITH job position & subordinate, WITHOUT Helpdesk groups -> IS in Divisions tab
        cls.emp_div_no_hd = Emp.create({
            "name": "Division Coach Without Helpdesk Group",
            "user_id": cls.user_unauth_coach.id,
            "default_operating_unit_id": cls.ou_ead.id,
            "job_id": cls.job_no_hd.id,
        })
        cls.emp_div_no_hd_sub = Emp.create({
            "name": "Division Sub Without Helpdesk Group",
            "default_operating_unit_id": cls.ou_ead.id,
        })
        cls.emp_div_no_hd_sub.write({"coach_id": cls.emp_div_no_hd.id})

        # Coach in EAD with coachee but NO job position -> NOT in Divisions tab
        cls.emp_no_pos_coach = Emp.create({
            "name": "No Position Coach Emp",
            "default_operating_unit_id": cls.ou_ead.id,
        })
        cls.emp_no_pos_sub = Emp.create({
            "name": "No Position Sub Emp",
            "default_operating_unit_id": cls.ou_ead.id,
        })
        cls.emp_no_pos_sub.write({"coach_id": cls.emp_no_pos_coach.id})

        # Coach in another Operating Unit
        cls.emp_other_coach = Emp.create({
            "name": "Other OU Coach Emp",
            "user_id": cls.user_other_coach.id,
            "default_operating_unit_id": cls.ou_other.id,
            "job_id": cls.job_other.id,
        })
        cls.emp_other_sub = Emp.create({
            "name": "Other OU Sub Emp",
            "default_operating_unit_id": cls.ou_other.id,
        })
        cls.emp_other_sub.write({"coach_id": cls.emp_other_coach.id})

    def test_01_coach_eligibility_and_ou_scoping(self):
        """Eligibility matches Operating Unit Divisions tab strictly (same-OU coach with position, excluding OU Manager)."""
        self.assertFalse(self.emp_mgr.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_c1.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_c2.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_c3.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_div_no_hd.is_eligible_sub_service_provider)
        self.assertFalse(self.emp_dev1.is_eligible_sub_service_provider)
        self.assertFalse(self.emp_no_pos_coach.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_other_coach.is_eligible_sub_service_provider)

        # Coach in ou_ead whose subordinate belongs to ou_other does NOT appear in ou_ead Divisions
        Emp = self.env["hr.employee"].with_context({"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}).sudo()
        emp_cross_coach = Emp.create({
            "name": "Cross OU Coach Emp",
            "default_operating_unit_id": self.ou_ead.id,
            "job_id": self.job_c1.id,
        })
        emp_cross_sub = Emp.create({
            "name": "Cross OU Sub Emp",
            "default_operating_unit_id": self.ou_other.id,
        })
        emp_cross_sub.write({"coach_id": emp_cross_coach.id})

        svc = self.env["helpdesk.service"].sudo().create({
            "name": "EAD Application Support",
            "operating_unit_id": self.ou_ead.id,
        })
        eligible_ids = svc.eligible_sub_service_provider_ids.ids
        # Exactly coaches listed in ou_ead's Divisions tab appear (including non-helpdesk-group division coaches)
        for coach in (self.emp_c1, self.emp_c2, self.emp_c3, self.emp_div_no_hd):
            self.assertIn(coach.id, eligible_ids)
        # OU Manager, leaf staff, cross-OU coach, no-position coach, and other-OU coach are excluded
        self.assertNotIn(self.emp_mgr.id, eligible_ids)
        self.assertNotIn(self.emp_dev1.id, eligible_ids)
        self.assertNotIn(emp_cross_coach.id, eligible_ids)
        self.assertNotIn(self.emp_no_pos_coach.id, eligible_ids)
        self.assertNotIn(self.emp_other_coach.id, eligible_ids)

        # Match operating.unit.division rows directly for ou_ead
        divisions = self.env["operating.unit.division"].sudo().search([("operating_unit_id", "=", self.ou_ead.id)])
        self.assertEqual(
            set(divisions.mapped("job_position_id").ids),
            {self.job_c1.id, self.job_c2.id, self.job_c3.id, self.job_no_hd.id},
        )

    def test_02_dynamic_coach_assignment_and_removal(self):
        """Assigning or removing coach_id dynamically updates Sub-Service Provider eligibility."""
        svc = self.env["helpdesk.service"].sudo().create({
            "name": "Dynamic Coach Service",
            "operating_unit_id": self.ou_ead.id,
        })
        # Remove emp_c3 as coach of emp_dev3
        self.emp_dev3.with_context(_in_ou_hierarchy_sync=True).sudo().write({
            "coach_id": self.emp_c1.id,
            "parent_id": self.emp_c1.id,
        })
        svc.invalidate_recordset(["eligible_sub_service_provider_ids"])
        self.assertFalse(self.emp_c3.is_eligible_sub_service_provider)
        self.assertNotIn(self.emp_c3.id, svc.eligible_sub_service_provider_ids.ids)

        # Assign emp_dev1 as coach of emp_dev3 -> emp_dev1 becomes eligible dynamically
        self.emp_dev3.with_context(_in_ou_hierarchy_sync=True).sudo().write({
            "coach_id": self.emp_dev1.id,
            "parent_id": self.emp_dev1.id,
        })
        svc.invalidate_recordset(["eligible_sub_service_provider_ids"])
        self.assertTrue(self.emp_dev1.is_eligible_sub_service_provider)
        self.assertIn(self.emp_dev1.id, svc.eligible_sub_service_provider_ids.ids)

    def test_03_validation_blocks_non_division_and_wrong_ou(self):
        """Backend constraints prevent non-coaches, missing-position coaches, OU Managers, or cross-OU coaches."""
        with self.assertRaises(ValidationError):
            self.env["helpdesk.service"].sudo().create({
                "name": "Invalid Non-Coach Service",
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_id": self.emp_dev1.id,
            })
        with self.assertRaises(ValidationError):
            self.env["helpdesk.service"].sudo().create({
                "name": "Invalid No Position Coach Service",
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_id": self.emp_no_pos_coach.id,
            })
        with self.assertRaises(ValidationError):
            self.env["helpdesk.service"].sudo().create({
                "name": "Invalid Wrong-OU Coach Service",
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_id": self.emp_other_coach.id,
            })
        with self.assertRaises(ValidationError):
            self.env["helpdesk.service"].sudo().create({
                "name": "Invalid OU Manager Self Service",
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_id": self.emp_mgr.id,
            })

        # Valid selection succeeds
        svc = self.env["helpdesk.service"].sudo().create({
            "name": "Valid Coach Service",
            "operating_unit_id": self.ou_ead.id,
            "sub_service_provider_id": self.emp_c1.id,
        })
        self.assertEqual(svc.sub_service_provider_id.id, self.emp_c1.id)

        # Ticket and OLA validation & onchange propagation
        ticket = self.env["helpdesk.ticket"].sudo().new({
            "name": "Test Coach Ticket",
            "service_id": svc.id,
        })
        ticket._onchange_service_id()
        self.assertEqual(ticket.operating_unit_id, self.ou_ead)
        self.assertEqual(ticket.sub_service_provider_coach_id.id, self.emp_c1.id)

        ola = self.env["helpdesk.ola"].sudo().new({
            "name": "Test Coach OLA",
            "service_id": svc.id,
        })
        ola._onchange_service_id()
        self.assertEqual(ola.operating_unit_id, self.ou_ead)
        self.assertEqual(ola.sub_service_provider_coach_id.id, self.emp_c1.id)

        with self.assertRaises(ValidationError):
            self.env["helpdesk.ticket"].sudo().create({
                "name": "Invalid Ticket Coach",
                "service_id": svc.id,
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_coach_id": self.emp_other_coach.id,
            })

        with self.assertRaises(ValidationError):
            self.env["helpdesk.ola"].sudo().create({
                "name": "Invalid OLA Coach",
                "service_id": svc.id,
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_coach_id": self.emp_dev1.id,
            })

    def test_04_backward_compatibility_existing_records(self):
        """Existing services/tickets without sub_service_provider or after coach change can update unrelated fields."""
        svc = self.env["helpdesk.service"].sudo().create({
            "name": "Legacy Service",
            "operating_unit_id": self.ou_ead.id,
            "sub_service_provider_id": self.emp_c3.id,
        })
        # Remove coach eligibility later
        self.emp_dev3.with_context(_in_ou_hierarchy_sync=True).sudo().write({
            "coach_id": False,
            "parent_id": False,
        })
        # Updating unrelated field (default_sdt_hours) must still succeed
        svc.write({"default_sdt_hours": 16.0})
        self.assertEqual(svc.default_sdt_hours, 16.0)

    def test_05_access_rights_helpdesk_user_reads_division_coaches_only(self):
        """Helpdesk user without HR officer privilege can read Division coaches on hr.employee.public, not non-division employees."""
        pub_ids = self.env["hr.employee.public"].with_user(self.user_dev).search([]).ids
        self.assertIn(self.emp_c1.id, pub_ids)
        self.assertIn(self.emp_c2.id, pub_ids)
        self.assertIn(self.emp_div_no_hd.id, pub_ids)
        self.assertNotIn(self.emp_no_pos_coach.id, pub_ids)
        self.assertNotIn(self.emp_dev2.id, pub_ids)

    def test_06_sub_service_provider_displays_and_searches_by_position(self):
        """Sub-Service Provider dropdowns display and search by Division Position (hr.job), while default display stays unchanged."""
        job_core = self.env["hr.job"].sudo().create({"name": "Division Lead - Core Banking"})
        self.emp_c1.current_version_id.sudo().write({"job_id": job_core.id})

        Public = self.env["hr.employee.public"].with_user(self.user_dev)
        c1_pub = Public.browse(self.emp_c1.id)
        c2_pub = Public.browse(self.emp_c2.id)

        # Default context still displays personal name (HR / Contact Center Agent unchanged)
        c1_pub.invalidate_recordset(["display_name"])
        self.assertEqual(c1_pub.display_name, self.emp_c1.name)

        # Sub-Service Provider context displays exact Divisions Position (hr.job name), never OU name or personal name
        c1_pos_pub = c1_pub.with_context(
            show_sub_service_provider_position=True,
            sub_service_provider_parent_ou_id=self.ou_ead.id,
        )
        c2_pos_pub = c2_pub.with_context(
            show_sub_service_provider_position=True,
            sub_service_provider_parent_ou_id=self.ou_ead.id,
        )
        c1_pos_pub.invalidate_recordset(["display_name"])
        c2_pos_pub.invalidate_recordset(["display_name"])
        self.assertEqual(c1_pos_pub.display_name, "Division Lead - Core Banking")
        self.assertEqual(c2_pos_pub.display_name, self.job_c2.name)

        # name_search in position context matches and returns Division job position
        svc = self.env["helpdesk.service"].sudo().create({
            "name": "Position Search Service",
            "operating_unit_id": self.ou_ead.id,
            "sub_service_provider_id": self.emp_c1.id,
        })
        res = Public.with_context(
            show_sub_service_provider_position=True,
            sub_service_provider_parent_ou_id=self.ou_ead.id,
        ).name_search(
            name="Core Banking",
            domain=[("id", "in", svc.eligible_sub_service_provider_ids.ids)],
        )
        self.assertEqual(res, [(self.emp_c1.id, "Division Lead - Core Banking")])

        # Ticket relational display respects show_sub_service_provider_position
        ticket = self.env["helpdesk.ticket"].sudo().create({
            "name": "Position Display Ticket",
            "operating_unit_id": self.ou_ead.id,
            "sub_service_provider_coach_id": self.emp_c1.id,
        })
        read_res = ticket.web_read({
            "sub_service_provider_coach_id": {
                "fields": {"display_name": {}},
                "context": {
                    "show_sub_service_provider_position": True,
                    "sub_service_provider_parent_ou_id": self.ou_ead.id,
                },
            }
        })
        self.assertEqual(read_res[0]["sub_service_provider_coach_id"]["display_name"], "Division Lead - Core Banking")

    def test_07_parent_id_without_division_entry_excluded(self):
        """Employees with only parent_id (not coach_id -> not in Divisions tab) are excluded from Sub-Service Provider."""
        grp_fl = self.env.ref("bunna_helpdesk.group_helpdesk_front_line")
        user_parent_only = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "Parent Only Manager User",
            "login": "ssp_parent_only_test",
            "email": "ssp_parent_only_test@bunnabank.test",
            "group_ids": [(6, 0, [grp_fl.id])],
        })

        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = self.env["hr.employee"].with_context(ctx_no_sync).sudo()
        job_div_mgr = self.env["hr.job"].sudo().create({"name": "Manager - Integration Division"})
        emp_parent_mgr = Emp.create({
            "name": "Parent Only Div Manager",
            "user_id": user_parent_only.id,
            "default_operating_unit_id": self.ou_ead.id,
            "job_id": job_div_mgr.id,
            "parent_id": self.emp_mgr.id,
        })
        emp_sub_staff = Emp.create({
            "name": "Parent Only Sub Staff",
            "default_operating_unit_id": self.ou_ead.id,
            "parent_id": emp_parent_mgr.id,
        })
        # Clear coach_id in DB directly so no row exists in operating.unit.division
        self.env.cr.execute(
            "UPDATE hr_employee SET coach_id = NULL WHERE id IN %s",
            ((emp_parent_mgr.id, emp_sub_staff.id),),
        )
        (emp_parent_mgr | emp_sub_staff).invalidate_recordset(["coach_id", "parent_id"])

        svc = self.env["helpdesk.service"].sudo().new({
            "name": "Division Only Scoped Service",
            "operating_unit_id": self.ou_ead.id,
        })
        svc._onchange_operating_unit_id_sub_service_provider()
        self.assertNotIn(emp_parent_mgr.id, svc.eligible_sub_service_provider_ids.ids)
        self.assertNotIn(emp_sub_staff.id, svc.eligible_sub_service_provider_ids.ids)
        with self.assertRaises(ValidationError):
            self.env["helpdesk.service"].sudo().create({
                "name": "Blocked Parent Only Service",
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_id": emp_parent_mgr.id,
            })

    def test_08_selecting_sub_service_provider_autofills_service_provider(self):
        """Selecting Sub-Service Provider on blank Service, Ticket, or OLA auto-fills the Division's Work Unit OU."""
        # 1. Service Catalogue (helpdesk.service)
        svc_form = self.env["helpdesk.service"].sudo().new({"name": "Auto Fill Service"})
        self.assertIn(self.emp_c1.id, svc_form.eligible_sub_service_provider_ids.ids)
        self.assertNotIn(self.emp_mgr.id, svc_form.eligible_sub_service_provider_ids.ids)
        svc_form.sub_service_provider_id = self.emp_c1.id
        svc_form._onchange_sub_service_provider_id()
        self.assertEqual(svc_form.operating_unit_id, self.ou_ead)
        # Saving with auto-filled OU must succeed constraints
        created_svc = self.env["helpdesk.service"].sudo().create({
            "name": svc_form.name,
            "operating_unit_id": svc_form.operating_unit_id.id,
            "sub_service_provider_id": svc_form.sub_service_provider_id.id,
        })
        self.assertEqual(created_svc.operating_unit_id, self.ou_ead)

        # 2. Ticket (helpdesk.ticket)
        ticket_form = self.env["helpdesk.ticket"].sudo().new({"name": "Auto Fill Ticket"})
        ticket_form.sub_service_provider_coach_id = self.emp_c1.id
        ticket_form._onchange_sub_service_provider_coach_id()
        self.assertEqual(ticket_form.operating_unit_id, self.ou_ead)
        self.assertFalse(ticket_form.parent_operating_unit_id)

        # 3. OLA (helpdesk.ola)
        ola_form = self.env["helpdesk.ola"].sudo().new({"name": "Auto Fill OLA"})
        ola_form.sub_service_provider_coach_id = self.emp_c1.id
        ola_form._onchange_sub_service_provider_coach_id()
        self.assertEqual(ola_form.operating_unit_id, self.ou_ead)
        self.assertEqual(ola_form.providing_team_id, self.ou_ead)

    def test_09_privilege_access_coach_sub_service_provider_sees_only_own_employees(self):
        """Coach/Sub-Service Provider users (non-OU-managers) see only their own & their coached/managed employees' tickets and SSP tickets."""
        Ticket = self.env["helpdesk.ticket"].sudo()
        # Ensure user_c1 and user_c2 both have OU team membership in ou_ead to prove OU leakage is prevented
        (self.user_c1 | self.user_c2).sudo().write({"default_operating_unit_id": self.ou_ead.id})

        # Ticket handled by emp_dev1 (coached by emp_c1) in ou_ead
        t_c1_sub = Ticket.create({
            "name": "C1 Subordinate Ticket",
            "operating_unit_id": self.ou_ead.id,
            "user_id": self.user_dev.id,
        })
        # Ticket assigned to Sub-Service Provider emp_c1 (even with user_mgr as assignee)
        t_c1_ssp = Ticket.create({
            "name": "C1 Sub-Service Provider Ticket",
            "operating_unit_id": self.ou_ead.id,
            "user_id": self.user_mgr.id,
            "sub_service_provider_coach_id": self.emp_c1.id,
        })
        # Peer ticket in same ou_ead handled by sibling coach emp_c2
        t_c2_peer = Ticket.create({
            "name": "C2 Peer Ticket",
            "operating_unit_id": self.ou_ead.id,
            "user_id": self.user_c2.id,
            "sub_service_provider_coach_id": self.emp_c2.id,
        })
        # General ou_ead ticket created by unit manager with no coach c1 involvement
        t_ou_mgr = Ticket.create({
            "name": "OU Manager Ticket",
            "operating_unit_id": self.ou_ead.id,
            "user_id": self.user_mgr.id,
        })

        all_test_ids = [t_c1_sub.id, t_c1_ssp.id, t_c2_peer.id, t_ou_mgr.id]

        # user_c1 sees ONLY t_c1_sub and t_c1_ssp (not sibling t_c2_peer or t_ou_mgr in same OU)
        c1_visible = self.env["helpdesk.ticket"].with_user(self.user_c1).search([("id", "in", all_test_ids)]).ids
        self.assertIn(t_c1_sub.id, c1_visible)
        self.assertIn(t_c1_ssp.id, c1_visible)
        self.assertNotIn(t_c2_peer.id, c1_visible)
        self.assertNotIn(t_ou_mgr.id, c1_visible)

        # user_c2 sees ONLY t_c2_peer (not t_c1_sub or t_c1_ssp)
        c2_visible = self.env["helpdesk.ticket"].with_user(self.user_c2).search([("id", "in", all_test_ids)]).ids
        self.assertIn(t_c2_peer.id, c2_visible)
        self.assertNotIn(t_c1_sub.id, c2_visible)
        self.assertNotIn(t_c1_ssp.id, c2_visible)

        # OU Manager (user_mgr) sees ALL tickets in ou_ead and under all his subordinate coaches
        mgr_visible = self.env["helpdesk.ticket"].with_user(self.user_mgr).search([("id", "in", all_test_ids)]).ids
        for tid in all_test_ids:
            self.assertIn(tid, mgr_visible)

        # Dashboard user filter & Agent Performance for user_c1 includes user_dev/user_c1, excludes user_c2
        dash_c1 = self.env["helpdesk.ticket.team"].with_user(self.user_c1).retrieve_dashboard()
        dash_user_ids = [u["id"] for u in (dash_c1.get("users") or [])]
        self.assertIn(self.user_dev.id, dash_user_ids)
        self.assertNotIn(self.user_c2.id, dash_user_ids)

        # Reassign emp_dev1 from emp_c1 to emp_c2 -> visibility updates dynamically
        self.emp_dev1.with_context(_in_ou_hierarchy_sync=True).sudo().write({
            "coach_id": self.emp_c2.id,
            "parent_id": self.emp_c2.id,
        })
        c1_after = self.env["helpdesk.ticket"].with_user(self.user_c1).search([("id", "in", all_test_ids)]).ids
        c2_after = self.env["helpdesk.ticket"].with_user(self.user_c2).search([("id", "in", all_test_ids)]).ids
        self.assertNotIn(t_c1_sub.id, c1_after)
        self.assertIn(t_c1_sub.id, c2_after)

        # Non-executive Back-Line Coach (not Team Leader) is equally restricted to own employees
        grp_bl = self.env.ref("bunna_helpdesk.group_helpdesk_back_line")
        self.user_c2.sudo().write({"group_ids": [(6, 0, [grp_bl.id])]})
        c2_bl_visible = self.env["helpdesk.ticket"].with_user(self.user_c2).search([("id", "in", all_test_ids)]).ids
        self.assertIn(t_c1_sub.id, c2_bl_visible)
        self.assertIn(t_c2_peer.id, c2_bl_visible)
        self.assertNotIn(t_c1_ssp.id, c2_bl_visible)
        self.assertNotIn(t_ou_mgr.id, c2_bl_visible)

        # Stage/Escalate check: t_c2_peer is inaccessible for stage actions/write by user_c1
        with self.assertRaises(AccessError):
            self.env["helpdesk.ticket"].with_user(self.user_c1).browse(t_c2_peer.id).write({"name": "Blocked"})

        # Escalated ticket handled previously by employee moved to user_c2 remains visible via escalation_history_ids
        t_esc_hist = Ticket.create({
            "name": "Escalated History Ticket",
            "operating_unit_id": self.ou_ead.id,
            "user_id": self.user_mgr.id,
            "is_escalated": True,
            "escalation_level": 2,
            "escalation_history_ids": [(0, 0, {
                "escalation_level": 2,
                "escalation_type": "team_leader",
                "escalated_by_user_id": self.user_dev.id,
                "previous_user_id": self.user_dev.id,
                "new_user_id": self.user_mgr.id,
            })],
        })
        self.assertIn(t_esc_hist.id, self.env["helpdesk.ticket"].with_user(self.user_c2).search([("id", "=", t_esc_hist.id)]).ids)
        self.assertNotIn(t_esc_hist.id, self.env["helpdesk.ticket"].with_user(self.user_c1).search([("id", "=", t_esc_hist.id)]).ids)

    def test_10_escalation_wizard_includes_helpdesk_admins_across_all_filters(self):
        """Helpdesk Administrator users (not System Admins) appear only in Primary Journey Contact Center filters."""
        grp_admin = self.env.ref("bunna_helpdesk.group_helpdesk_manager")
        grp_sys = self.env.ref("base.group_system")
        grp_cc_fl = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_front_line")
        grp_cc_bl = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_back_line")
        grp_cc_tl = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
        grp_cc_dir = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_director")
        grp_tl = self.env.ref("bunna_helpdesk.group_helpdesk_team_leader")

        ou_cc = self.env["operating.unit"].sudo().create({
            "name": "Contact Center Test OU",
            "sol_id": 9909,
            "work_unit_type": "head_office",
        })
        user_cc_fl = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "CC Frontline Test",
            "login": "cc_fl_esc_test",
            "email": "cc_fl_esc_test@bunnabank.test",
            "default_operating_unit_id": ou_cc.id,
            "operating_unit_ids": [(6, 0, [ou_cc.id])],
            "group_ids": [(6, 0, [grp_cc_fl.id])],
        })
        user_cc_bl = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "CC Backline Test",
            "login": "cc_bl_esc_test",
            "email": "cc_bl_esc_test@bunnabank.test",
            "default_operating_unit_id": ou_cc.id,
            "operating_unit_ids": [(6, 0, [ou_cc.id])],
            "group_ids": [(6, 0, [grp_cc_bl.id])],
        })
        user_cc_tl = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "CC Team Leader Test",
            "login": "cc_tl_esc_test",
            "email": "cc_tl_esc_test@bunnabank.test",
            "default_operating_unit_id": ou_cc.id,
            "operating_unit_ids": [(6, 0, [ou_cc.id])],
            "group_ids": [(6, 0, [grp_cc_tl.id])],
        })
        user_cc_dir = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "CC Director Test",
            "login": "cc_dir_esc_test",
            "email": "cc_dir_esc_test@bunnabank.test",
            "default_operating_unit_id": ou_cc.id,
            "operating_unit_ids": [(6, 0, [ou_cc.id])],
            "group_ids": [(6, 0, [grp_cc_dir.id])],
        })
        user_hd_admin = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "Helpdesk Admin Only Test",
            "login": "hd_admin_esc_test",
            "email": "hd_admin_esc_test@bunnabank.test",
            "default_operating_unit_id": self.ou_other.id,
            "operating_unit_ids": [(6, 0, [self.ou_other.id])],
            "group_ids": [(6, 0, [grp_admin.id])],
        })
        user_sys_admin = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "System Admin Test",
            "login": "sys_admin_esc_test",
            "email": "sys_admin_esc_test@bunnabank.test",
            "default_operating_unit_id": ou_cc.id,
            "operating_unit_ids": [(6, 0, [ou_cc.id])],
            "group_ids": [(6, 0, [grp_sys.id, grp_admin.id])],
        })
        user_ead_tl = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "EAD Team Leader Test",
            "login": "ead_tl_esc_test",
            "email": "ead_tl_esc_test@bunnabank.test",
            "default_operating_unit_id": self.ou_ead.id,
            "operating_unit_ids": [(6, 0, [self.ou_ead.id])],
            "group_ids": [(6, 0, [grp_tl.id])],
        })

        ticket = self.env["helpdesk.ticket"].sudo().create({
            "name": "Admin Escalation Filter Ticket",
            "operating_unit_id": ou_cc.id,
            "user_id": user_cc_fl.id,
        })

        # Primary Journey CC Backline -> Frontline / Team Leader include Helpdesk Admin ONLY (not System Admin)
        ticket_bl = self.env["helpdesk.ticket"].sudo().create({
            "name": "Admin Escalation Filter Ticket BL",
            "operating_unit_id": ou_cc.id,
            "user_id": user_cc_bl.id,
        })
        WizBL = self.env["helpdesk.ticket.escalate.wizard"].with_user(user_cc_bl)
        for cc_target, exp_user in (
            ("contact_center_front_line", user_cc_fl),
            ("contact_center_team_leader", user_cc_tl),
        ):
            wiz = WizBL.create({
                "ticket_id": ticket_bl.id,
                "escalation_journey": "primary_journey",
                "escalation_type_primary_cc_backline": cc_target,
                "escalation_type": cc_target,
            })
            wiz._compute_operating_unit_user_ids()
            self.assertIn(exp_user.id, wiz.operating_unit_user_ids.ids)
            self.assertIn(user_hd_admin.id, wiz.operating_unit_user_ids.ids)
            self.assertNotIn(user_sys_admin.id, wiz.operating_unit_user_ids.ids, "System Administrators must NOT appear")
            self.assertNotIn(user_ead_tl.id, wiz.operating_unit_user_ids.ids)

        # Primary Journey CC Team Leader -> Director includes Helpdesk Admin ONLY (not System Admin)
        ticket_tl = self.env["helpdesk.ticket"].sudo().create({
            "name": "Admin Escalation Filter Ticket TL",
            "operating_unit_id": ou_cc.id,
            "user_id": user_cc_tl.id,
        })
        wiz_tl = self.env["helpdesk.ticket.escalate.wizard"].with_user(user_cc_tl).create({
            "ticket_id": ticket_tl.id,
            "escalation_journey": "primary_journey",
            "escalation_type_primary_cc_team_leader": "contact_center_director",
            "escalation_type": "contact_center_director",
        })
        wiz_tl._compute_operating_unit_user_ids()
        self.assertIn(user_cc_dir.id, wiz_tl.operating_unit_user_ids.ids)
        self.assertIn(user_hd_admin.id, wiz_tl.operating_unit_user_ids.ids)
        self.assertNotIn(user_sys_admin.id, wiz_tl.operating_unit_user_ids.ids, "System Administrators must NOT appear")
        self.assertNotIn(user_ead_tl.id, wiz_tl.operating_unit_user_ids.ids)

        wiz_cc_bl = self.env["helpdesk.ticket.escalate.wizard"].with_user(user_cc_fl).create({
            "ticket_id": ticket.id,
            "escalation_journey": "primary_journey",
            "escalation_type_primary_cc_frontline": "contact_center_back_line",
            "escalation_type": "contact_center_back_line",
        })
        wiz_cc_bl._compute_operating_unit_user_ids()
        self.assertIn(user_cc_bl.id, wiz_cc_bl.operating_unit_user_ids.ids)
        self.assertIn(user_hd_admin.id, wiz_cc_bl.operating_unit_user_ids.ids)
        self.assertNotIn(user_sys_admin.id, wiz_cc_bl.operating_unit_user_ids.ids)

        # Other Operating Unit Journey -> must NOT inject Helpdesk Admin
        wiz2 = self.env["helpdesk.ticket.escalate.wizard"].with_user(user_cc_fl).create({
            "ticket_id": ticket.id,
            "escalation_journey": "other_work_journey",
            "target_operating_unit_id": self.ou_ead.id,
            "escalation_type_other": "other_manager_team_leader",
            "escalation_type": "other_manager_team_leader",
        })
        wiz2._compute_operating_unit_user_ids()
        self.assertIn(user_ead_tl.id, wiz2.operating_unit_user_ids.ids)
        self.assertNotIn(user_hd_admin.id, wiz2.operating_unit_user_ids.ids, "Other journey must NOT inject Helpdesk Admin")
        self.assertNotIn(user_sys_admin.id, wiz2.operating_unit_user_ids.ids)
        self.assertNotIn(user_cc_tl.id, wiz2.operating_unit_user_ids.ids)

        # Non-Contact Center Primary Journey -> must NOT inject Helpdesk Admin
        ticket_ead = self.env["helpdesk.ticket"].sudo().create({
            "name": "EAD Primary Filter Ticket",
            "operating_unit_id": self.ou_ead.id,
            "user_id": self.user_dev.id,
        })
        wiz3 = self.env["helpdesk.ticket.escalate.wizard"].with_user(self.user_dev).create({
            "ticket_id": ticket_ead.id,
            "escalation_journey": "primary_journey",
            "escalation_type_primary_frontline": "team_leader",
            "escalation_type": "team_leader",
        })
        wiz3._compute_operating_unit_user_ids()
        self.assertIn(user_ead_tl.id, wiz3.operating_unit_user_ids.ids)
        self.assertNotIn(user_hd_admin.id, wiz3.operating_unit_user_ids.ids, "Non-CC primary journey must NOT inject Helpdesk Admin")
        self.assertNotIn(user_sys_admin.id, wiz3.operating_unit_user_ids.ids)

    def test_11_notification_stage_preservation_and_email_gateway_fallback(self):
        """Manual notify preserves Escalated stage, checks SMTP availability, and overlays dynamic SMS settings."""
        from odoo.addons.bunna_helpdesk.models.cbs_sms_service import clear_sms_service_caches

        clear_sms_service_caches()
        self.env.cr.execute(
            """
            CREATE TABLE IF NOT EXISTS cbs_integration (
                username varchar, password varchar, endpoint varchar,
                environment varchar, status varchar
            )
            """
        )
        self.env.cr.execute(
            "INSERT INTO cbs_integration (username, password, endpoint, environment, status) "
            "VALUES ('test_u', 'test_p', 'http://table-host.invalid/sms', 'SMS_UNIT_TEST', 'true')"
        )
        self.env["ir.config_parameter"].sudo().set_param("bunna_helpdesk.sms_endpoint", "")
        cfg_table = self.env["cbs.integration.config"].sudo().get_config("SMS_UNIT_TEST")
        self.assertEqual(cfg_table["endpoint"], "http://table-host.invalid/sms")
        self.env["ir.config_parameter"].sudo().set_param("bunna_helpdesk.sms_endpoint", "http://prod-override.invalid/sms")
        cfg_override = self.env["cbs.integration.config"].sudo().get_config("SMS_UNIT_TEST")
        self.assertEqual(cfg_override["endpoint"], "http://prod-override.invalid/sms")

        stage_escalated = self.env.ref("bunna_helpdesk.helpdesk_ticket_stage_escalated", raise_if_not_found=False)
        if not stage_escalated:
            stage_escalated = self.env["helpdesk.ticket.stage"].sudo().create({
                "name": "Escalated",
                "sms_template_type": "escalated",
            })

        partner = self.env["res.partner"].sudo().create({
            "name": "Notify Test Customer",
            "phone": "0911223344",
            "email": "notify.test@bunnabank.test",
        })
        ticket = self.env["helpdesk.ticket"].sudo().create({
            "name": "Notification Stage Check",
            "partner_id": partner.id,
            "partner_phone": "0911223344",
            "partner_email": "notify.test@bunnabank.test",
            "operating_unit_id": self.ou_ead.id,
            "stage_id": stage_escalated.id,
        })

        with patch(
            "odoo.addons.bunna_helpdesk.models.cbs_sms_service.BunnaSmsService.send_sms",
            return_value={"success": True, "detail": "SMS accepted by gateway.", "mobile": "251911223344"},
        ):
            ticket._bunna_dispatch_after_commit("acceptance", channels=("sms",), reset_flags=True)

        self.assertEqual(ticket.stage_id, stage_escalated)
        self.assertTrue(ticket.acceptance_sms_sent)

        # If Email Gateway fails and no SMTP mail server exists, _bunna_do_email must return success=False
        self.env["ir.mail_server"].sudo().search([]).write({"active": False})
        with patch(
            "odoo.addons.bunna_helpdesk.models.cbs_sms_service.BunnaSmsService.send_email",
            return_value={"success": False, "detail": "Cannot connect to the Notification Email Gateway."},
        ):
            email_res = ticket._bunna_do_email("completion")
        self.assertFalse(email_res["success"])

        clear_sms_service_caches()

    def test_12_escalation_notifies_only_target_user(self):
        """Escalation popups, activities, Inbox/Mail notifications, and bus events target ONLY the escalated user."""
        ticket = self.env["helpdesk.ticket"].sudo().create({
            "name": "Isolated Escalation Notify Check",
            "operating_unit_id": self.ou_ead.id,
            "user_id": self.user_dev.id,
        })
        # Subscribe an unrelated bystander user + previous assignee to ticket notes
        note_subtype = self.env.ref("mail.mt_note")
        ticket.sudo().message_subscribe(
            partner_ids=[self.user_dev.partner_id.id, self.user_c2.partner_id.id],
            subtype_ids=[note_subtype.id],
        )
        # Clear notifications created prior to escalation
        notifs_before = set(self.env["mail.notification"].sudo().search([]).ids)

        bus_targets = []
        bus_cls = type(self.env["bus.bus"])
        orig_sendone = bus_cls._sendone

        def _capture_sendone(bus_self, target, notification_type, message):
            bus_targets.append((
                getattr(target, "_name", type(target).__name__),
                getattr(target, "id", target),
                notification_type,
            ))
            return orig_sendone(bus_self, target, notification_type, message)

        with patch.object(bus_cls, "_sendone", _capture_sendone):
            ticket.with_user(self.user_dev).sudo().action_perform_hierarchical_escalation(
                escalation_type="team_leader",
                target_user_id=self.user_c1.id,
                target_operating_unit_id=self.ou_ead.id,
                reason="Escalating only to user_c1",
                escalation_journey="primary_journey",
            )

        # 1. Popup exists unacknowledged ONLY for target user_c1
        unack_popups = self.env["helpdesk.ticket.escalation.popup"].sudo().search([
            ("ticket_id", "=", ticket.id),
            ("is_acknowledged", "=", False),
        ])
        self.assertEqual(unack_popups.mapped("user_id").ids, [self.user_c1.id])

        # 2. Open activity exists ONLY for target user_c1
        self.assertEqual(ticket.activity_ids.mapped("user_id").ids, [self.user_c1.id])

        # 3. Alert bus events (popup trigger, toast, inbox) target ONLY user_c1.partner_id
        alert_types = {"bunna_helpdesk.ticket_escalated", "simple_notification", "mail.message/inbox"}
        alert_targets = [(model, tid, ntype) for model, tid, ntype in bus_targets if ntype in alert_types]
        self.assertTrue(alert_targets)
        for model, target_pid, _ntype in alert_targets:
            self.assertEqual(model, "res.partner")
            self.assertEqual(target_pid, self.user_c1.partner_id.id)

        # Bystander user_c2 receives zero bus messages of any kind
        self.assertNotIn(("res.partner", self.user_c2.partner_id.id), [(m, tid) for m, tid, _ in bus_targets])

        # 4. Any ticket mail.notification created during escalation targets ONLY user_c1.partner_id
        new_notifs = self.env["mail.notification"].sudo().search([
            ("id", "not in", list(notifs_before)),
            ("mail_message_id.model", "=", "helpdesk.ticket"),
            ("mail_message_id.res_id", "=", ticket.id),
        ])
        self.assertEqual(set(new_notifs.mapped("res_partner_id").ids), {self.user_c1.partner_id.id})

    def test_13_agent_performance_and_tickets_strict_hr_org_chart_all_privileges(self):
        """Front Line, Back Line, Team Leader, Director, Chief, and CEO only see themselves and HR Org Chart subordinates in Subordinates & Tickets views."""
        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = self.env["hr.employee"].with_context(ctx_no_sync).sudo()
        Users = self.env["res.users"].with_context(no_reset_password=True).sudo()
        Ticket = self.env["helpdesk.ticket"].sudo()

        grp_fl = self.env.ref("bunna_helpdesk.group_helpdesk_front_line")
        grp_bl = self.env.ref("bunna_helpdesk.group_helpdesk_back_line")
        grp_tl = self.env.ref("bunna_helpdesk.group_helpdesk_team_leader")
        grp_dir = self.env.ref("bunna_helpdesk.group_helpdesk_director")
        grp_chief = self.env.ref("bunna_helpdesk.group_helpdesk_chief")
        grp_ceo = self.env.ref("bunna_helpdesk.group_helpdesk_ceo")

        # Build two independent HR Org Chart branches inside the SAME Operating Unit (ou_ead)
        # Branch A: CEO -> Chief -> Director -> Team Leader -> Back Line -> Front Line (parent) -> Junior Leaf
        u_ceo = Users.create({"name": "HR CEO", "login": "hr_ceo_t", "email": "hr_ceo@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_ceo.id])]})
        u_chief = Users.create({"name": "HR Chief", "login": "hr_chief_t", "email": "hr_chief@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_chief.id])]})
        u_dir = Users.create({"name": "HR Director", "login": "hr_dir_t", "email": "hr_dir@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_dir.id])]})
        u_tl = Users.create({"name": "HR TeamLeader", "login": "hr_tl_t", "email": "hr_tl@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_bl = Users.create({"name": "HR BackLine", "login": "hr_bl_t", "email": "hr_bl@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_bl.id])]})
        u_fl = Users.create({"name": "HR FrontLine", "login": "hr_fl_t", "email": "hr_fl@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_fl.id])]})
        u_leaf = Users.create({"name": "HR Leaf", "login": "hr_leaf_t", "email": "hr_leaf@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_fl.id])]})
        # Branch B (completely outside Branch A, same OU!): Peer Chief -> Peer FrontLine
        u_peer_chief = Users.create({"name": "Peer Chief", "login": "hr_pchief_t", "email": "hr_pchief@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_chief.id])]})
        u_peer_fl = Users.create({"name": "Peer FrontLine", "login": "hr_pfl_t", "email": "hr_pfl@b.test", "default_operating_unit_id": self.ou_ead.id, "group_ids": [(6, 0, [grp_fl.id])]})

        e_ceo = Emp.create({"name": "Emp CEO", "user_id": u_ceo.id})
        e_chief = Emp.create({"name": "Emp Chief", "user_id": u_chief.id, "parent_id": e_ceo.id})
        e_dir = Emp.create({"name": "Emp Dir", "user_id": u_dir.id, "parent_id": e_chief.id})
        e_tl = Emp.create({"name": "Emp TL", "user_id": u_tl.id, "parent_id": e_dir.id})
        e_bl = Emp.create({"name": "Emp BL", "user_id": u_bl.id, "parent_id": e_tl.id})
        e_fl = Emp.create({"name": "Emp FL", "user_id": u_fl.id, "parent_id": e_bl.id})
        Emp.create({"name": "Emp Leaf", "user_id": u_leaf.id, "parent_id": e_fl.id})

        e_pchief = Emp.create({"name": "Emp Peer Chief", "user_id": u_peer_chief.id})
        Emp.create({"name": "Emp Peer FL", "user_id": u_peer_fl.id, "parent_id": e_pchief.id})

        self.env.registry.clear_cache()

        t_leaf = Ticket.create({"name": "Leaf Ticket", "operating_unit_id": self.ou_ead.id, "user_id": u_leaf.id})
        t_bl = Ticket.create({"name": "BL Ticket", "operating_unit_id": self.ou_ead.id, "user_id": u_bl.id})
        t_ceo = Ticket.create({"name": "CEO Ticket", "operating_unit_id": self.ou_ead.id, "user_id": u_ceo.id})
        t_peer = Ticket.create({"name": "Peer Branch Ticket", "operating_unit_id": self.ou_ead.id, "user_id": u_peer_fl.id})
        all_tids = [t_leaf.id, t_bl.id, t_ceo.id, t_peer.id]

        # Every privilege (CEO, Chief, Director, Team Leader, Back Line, Front Line) sees ONLY own + HR subordinates in BOTH Tickets and Agent Performance
        checks = [
            (u_ceo, [u_leaf.id, u_bl.id, u_ceo.id], [u_peer_fl.id, u_peer_chief.id], [t_leaf.id, t_bl.id, t_ceo.id], [t_peer.id]),
            (u_chief, [u_leaf.id, u_bl.id, u_chief.id], [u_ceo.id, u_peer_fl.id, u_peer_chief.id], [t_leaf.id, t_bl.id], [t_ceo.id, t_peer.id]),
            (u_dir, [u_leaf.id, u_bl.id, u_dir.id], [u_chief.id, u_ceo.id, u_peer_fl.id], [t_leaf.id, t_bl.id], [t_ceo.id, t_peer.id]),
            (u_tl, [u_leaf.id, u_bl.id, u_tl.id], [u_dir.id, u_peer_fl.id], [t_leaf.id, t_bl.id], [t_ceo.id, t_peer.id]),
            (u_bl, [u_leaf.id, u_bl.id], [u_tl.id, u_peer_fl.id], [t_leaf.id, t_bl.id], [t_ceo.id, t_peer.id]),
            (u_fl, [u_leaf.id, u_fl.id], [u_bl.id, u_peer_fl.id], [t_leaf.id], [t_bl.id, t_ceo.id, t_peer.id]),
            (u_leaf, [u_leaf.id], [u_fl.id, u_peer_fl.id], [t_leaf.id], [t_bl.id, t_ceo.id, t_peer.id]),
            (u_peer_chief, [u_peer_chief.id, u_peer_fl.id], [u_ceo.id, u_chief.id, u_leaf.id], [t_peer.id], [t_leaf.id, t_bl.id, t_ceo.id]),
        ]
        for test_user, exp_perf, forb_perf, exp_tids, forb_tids in checks:
            vis_tickets = self.env["helpdesk.ticket"].with_user(test_user).search([("id", "in", all_tids)]).ids
            for tid in exp_tids:
                self.assertIn(tid, vis_tickets, f"{test_user.name} should see subordinate/own ticket {tid}")
            for tid in forb_tids:
                self.assertNotIn(tid, vis_tickets, f"{test_user.name} must NOT see non-subordinate ticket {tid}")

            dash = self.env["helpdesk.ticket.team"].with_user(test_user).retrieve_dashboard()
            perf_ids = {a["id"] for a in (dash.get("agent_performance") or [])}
            user_dd_ids = {u["id"] for u in (dash.get("users") or [])}
            for uid in exp_perf:
                self.assertIn(uid, perf_ids, f"{test_user.name} Agent Performance missing subordinate {uid}")
                self.assertIn(uid, user_dd_ids, f"{test_user.name} Users dropdown missing subordinate {uid}")
            for uid in forb_perf:
                self.assertNotIn(uid, perf_ids, f"{test_user.name} Agent Performance must NOT include non-subordinate {uid}")
                self.assertNotIn(uid, user_dd_ids, f"{test_user.name} Users dropdown must NOT include non-subordinate {uid}")

    def test_14_operating_unit_divisions_tab_direct_match(self):
        """Even when operating.unit.manager_id is empty, Sub-Service Provider matches that OU's Divisions tab directly."""
        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = self.env["hr.employee"].with_context(ctx_no_sync).sudo()
        OU = self.env["operating.unit"].with_context(ctx_no_sync).sudo()
        Job = self.env["hr.job"].sudo()
        Service = self.env["helpdesk.service"]
        Ticket = self.env["helpdesk.ticket"]
        OLA = self.env["helpdesk.ola"]

        ou_parent = OU.create({
            "name": "Chief Information and Digital Office T14",
            "sol_id": 9914,
            "work_unit_type": "head_office",
        })
        ou_tech = OU.create({
            "name": "Deputy Chief-Technology Office T14",
            "sol_id": 9915,
            "parent_unit": ou_parent.id,
            "work_unit_type": "head_office",
        })
        self.assertFalse(ou_tech.manager_id)

        j_infra = Job.create({"name": "Director - Infrastructure"})
        j_core = Job.create({"name": "Director - Core Banking"})
        j_ent = Job.create({"name": "Director - Enterprise Systems"})
        j_ea = Job.create({"name": "Executive Assistant"})

        e_adm = Emp.create({"name": "Admasie T14", "default_operating_unit_id": ou_tech.id, "job_id": j_infra.id})
        e_der = Emp.create({"name": "Derese T14", "default_operating_unit_id": ou_tech.id, "job_id": j_core.id})
        e_seb = Emp.create({"name": "Seblewongale T14", "default_operating_unit_id": ou_tech.id, "job_id": j_ent.id})
        e_sel = Emp.create({"name": "Selamawit T14", "default_operating_unit_id": ou_tech.id, "job_id": j_ea.id})

        e_sub1 = Emp.create({"name": "Tech Sub 1", "default_operating_unit_id": ou_tech.id})
        e_sub1.write({"coach_id": e_adm.id})
        e_sub2 = Emp.create({"name": "Tech Sub 2", "default_operating_unit_id": ou_tech.id})
        e_sub2.write({"coach_id": e_der.id})
        e_sub3 = Emp.create({"name": "Tech Sub 3", "default_operating_unit_id": ou_tech.id})
        e_sub3.write({"coach_id": e_seb.id})

        divisions = self.env["operating.unit.division"].sudo().search([("operating_unit_id", "=", ou_tech.id)])
        self.assertEqual(set(divisions.mapped("job_position_id").ids), {j_infra.id, j_core.id, j_ent.id})

        srv_new = Service.new({"name": "CXCC", "operating_unit_id": ou_tech.id})
        srv_new._onchange_operating_unit_id_sub_service_provider()
        self.assertEqual(set(srv_new.eligible_sub_service_provider_ids.ids), {e_adm.id, e_der.id, e_seb.id})
        self.assertNotIn(e_sel.id, srv_new.eligible_sub_service_provider_ids.ids)

        srv = Service.create({"name": "CXCC Saved", "operating_unit_id": ou_tech.id, "sub_service_provider_id": e_adm.id})
        self.assertEqual(srv.parent_operating_unit_id, ou_parent)

        ticket = Ticket.new({"name": "CXCC Ticket", "operating_unit_id": ou_tech.id})
        self.assertEqual(set(ticket.eligible_sub_service_provider_coach_ids.ids), {e_adm.id, e_der.id, e_seb.id})

        ola = OLA.new({"name": "CXCC OLA", "operating_unit_id": ou_tech.id})
        self.assertEqual(set(ola.eligible_sub_service_provider_coach_ids.ids), {e_adm.id, e_der.id, e_seb.id})

        # Picking Sub-Service Provider first on Service auto-fills ou_tech
        srv_pick = Service.new({"name": "Auto Fill Service", "sub_service_provider_id": e_der.id})
        srv_pick._onchange_sub_service_provider_id()
        self.assertEqual(srv_pick.operating_unit_id, ou_tech)

        # Parent OU without its own Division rows shows empty (no child OU leakage)
        srv_parent = Service.new({"name": "CIDO Empty Divisions", "operating_unit_id": ou_parent.id})
        srv_parent._onchange_operating_unit_id_sub_service_provider()
        self.assertFalse(srv_parent.eligible_sub_service_provider_ids)

    def test_15_selected_ou_does_not_leak_child_ou_divisions_or_managers(self):
        """Selecting a parent Operating Unit uses strictly its own Divisions tab without child OU managers or child divisions."""
        Users = self.env["res.users"].with_context(no_reset_password=True)
        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = self.env["hr.employee"].with_context(ctx_no_sync).sudo()
        OU = self.env["operating.unit"].with_context(ctx_no_sync).sudo()
        Job = self.env["hr.job"].sudo()
        Service = self.env["helpdesk.service"]
        grp_tl = self.env.ref("bunna_helpdesk.group_helpdesk_team_leader")
        grp_dir = self.env.ref("bunna_helpdesk.group_helpdesk_director")

        ou_retail = OU.create({"name": "Retail Operation T15", "sol_id": 9920, "work_unit_type": "head_office"})
        ou_south = OU.create({"name": "South District T15", "sol_id": 9921, "parent_unit": ou_retail.id, "work_unit_type": "head_office"})
        ou_bole = OU.create({"name": "Bole Branch T15", "sol_id": 9922, "parent_unit": ou_south.id, "work_unit_type": "branch"})

        j_dist_mgr = Job.create({"name": "Director - South District"})
        j_dist_div = Job.create({"name": "Division Lead - South Ops"})
        j_bole_mgr = Job.create({"name": "Manager - Bole Branch"})
        j_bole_div = Job.create({"name": "Supervisor - Bole Cash"})

        u_dist = Users.create({"name": "South Mgr T15", "login": "dist_t15", "email": "dist15@b.test", "default_operating_unit_id": ou_south.id, "group_ids": [(6, 0, [grp_dir.id])]})
        u_dist_div = Users.create({"name": "South Div T15", "login": "sdiv_t15", "email": "sdiv15@b.test", "default_operating_unit_id": ou_south.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_bole = Users.create({"name": "Bole Mgr T15", "login": "bole_t15", "email": "bole15@b.test", "default_operating_unit_id": ou_bole.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_bole_div = Users.create({"name": "Bole Div T15", "login": "bdiv_t15", "email": "bdiv15@b.test", "default_operating_unit_id": ou_bole.id, "group_ids": [(6, 0, [grp_tl.id])]})

        e_dist = Emp.create({"name": "South Dist Emp", "user_id": u_dist.id, "default_operating_unit_id": ou_south.id, "job_id": j_dist_mgr.id})
        e_dist_div = Emp.create({"name": "South Div Emp", "user_id": u_dist_div.id, "default_operating_unit_id": ou_south.id, "job_id": j_dist_div.id})
        e_dist_sub = Emp.create({"name": "South Leaf Emp", "default_operating_unit_id": ou_south.id})
        e_dist_sub.write({"coach_id": e_dist_div.id})

        e_bole = Emp.create({"name": "Bole Mgr Emp", "user_id": u_bole.id, "default_operating_unit_id": ou_bole.id, "job_id": j_bole_mgr.id})
        e_bole_div = Emp.create({"name": "Bole Div Emp", "user_id": u_bole_div.id, "default_operating_unit_id": ou_bole.id, "job_id": j_bole_div.id})
        e_bole_sub = Emp.create({"name": "Bole Leaf Emp", "default_operating_unit_id": ou_bole.id})
        e_bole_sub.write({"coach_id": e_bole_div.id})

        ou_south.write({"manager_id": e_dist.id})
        ou_bole.write({"manager_id": e_bole.id})

        # Selecting South District populates ONLY South District's Divisions tab
        srv_south = Service.new({"name": "south srv", "operating_unit_id": ou_south.id})
        srv_south._onchange_operating_unit_id_sub_service_provider()
        self.assertEqual(srv_south.eligible_sub_service_provider_ids.ids, [e_dist_div.id])
        self.assertNotIn(e_bole.id, srv_south.eligible_sub_service_provider_ids.ids)
        self.assertNotIn(e_bole_div.id, srv_south.eligible_sub_service_provider_ids.ids)
        self.assertNotIn(e_dist.id, srv_south.eligible_sub_service_provider_ids.ids)

        # Selecting Bole Branch populates ONLY Bole Branch's Divisions tab
        srv_bole = Service.new({"name": "bole srv", "operating_unit_id": ou_bole.id})
        srv_bole._onchange_operating_unit_id_sub_service_provider()
        self.assertEqual(srv_bole.eligible_sub_service_provider_ids.ids, [e_bole_div.id])
        self.assertNotIn(e_bole.id, srv_bole.eligible_sub_service_provider_ids.ids)
        self.assertNotIn(e_dist_div.id, srv_bole.eligible_sub_service_provider_ids.ids)

        # Dropdown displays Position from Divisions tab (not Operating Unit names)
        Public = self.env["hr.employee.public"].with_user(u_dist).with_context(
            show_sub_service_provider_position=True,
            sub_service_provider_parent_ou_id=ou_south.id,
        )
        dd_south = Public.name_search(name="", domain=[("id", "in", srv_south.eligible_sub_service_provider_ids.ids)])
        self.assertEqual(dd_south, [(e_dist_div.id, "Division Lead - South Ops")])

        # Ticket form matches Service form strictly
        Ticket = self.env["helpdesk.ticket"]
        tkt_south = Ticket.new({"name": "South Ticket", "operating_unit_id": ou_south.id})
        tkt_south._compute_eligible_sub_service_provider_coach_ids()
        self.assertEqual(tkt_south.eligible_sub_service_provider_coach_ids.ids, [e_dist_div.id])

    def test_16_ticket_creation_without_hr_employee_rights(self):
        """Users without HR Employee rights can open, onchange, save, and read tickets without AccessError."""
        grp_user = self.env.ref("base.group_user")
        grp_fl = self.env.ref("bunna_helpdesk.group_helpdesk_front_line")

        # Create a brand-new Front Line user with NO HR groups and NO employee record
        u_brand_new = self.env["res.users"].sudo().create({
            "name": "Brand New No HR User T16",
            "login": "brand_new_no_hr_t16",
            "email": "brand_new_no_hr_t16@bunnabank.test",
            "group_ids": [(6, 0, [grp_user.id, grp_fl.id])],
            "default_operating_unit_id": self.ou_ead.id,
            "operating_unit_ids": [(6, 0, [self.ou_ead.id])],
        })

        # Ensure there is an unrelated Contact Center user + employee whom u_brand_new cannot read on hr.employee.public
        cc_unreadable_user = self.env["res.users"].sudo().create({
            "name": "Unreadable CC Agent T16",
            "login": "unreadable_cc_t16",
            "email": "unreadable_cc_t16@bunnabank.test",
            "group_ids": [(6, 0, [grp_user.id])],
            "helpdesk_role": "contact_center_front_line",
            "default_operating_unit_id": self.ou_other.id,
            "operating_unit_ids": [(6, 0, [self.ou_other.id])],
        })
        cc_unreadable_emp = self.env["hr.employee"].sudo().create({
            "name": "Unreadable CC Emp T16",
            "user_id": cc_unreadable_user.id,
            "operating_unit_ids": [(6, 0, [self.ou_other.id])],
            "default_operating_unit_id": self.ou_other.id,
        })

        TicketUser = self.env["helpdesk.ticket"].with_user(u_brand_new)
        TicketUser.get_views([(False, "form"), (False, "list")], {"toolbar": True})
        spec = {
            "name": {},
            "operating_unit_id": {"fields": {"display_name": {}}},
            "parent_operating_unit_id": {"fields": {"display_name": {}}},
            "sub_service_provider_coach_id": {"fields": {"display_name": {}}},
            "eligible_sub_service_provider_coach_ids": {"fields": {"display_name": {}}},
            "contact_center_agent_id": {"fields": {"display_name": {}}},
            "contact_center_agent_ids": {"fields": {"display_name": {}}},
        }
        onchange_res = TicketUser.onchange({}, [], spec)
        self.assertIn("value", onchange_res)
        cc_agent_ids = [
            cmd[1] for cmd in onchange_res["value"].get("contact_center_agent_ids", []) if len(cmd) > 1 and cmd[0] == 4
        ]
        # Unreadable employee must not leak into computed helper fields read by the UI snapshot
        self.assertNotIn(cc_unreadable_emp.id, cc_agent_ids)

        save_spec = {
            "id": {},
            "name": {},
            "operating_unit_id": {"fields": {"display_name": {}}},
            "contact_center_agent_ids": {"fields": {"display_name": {}}},
            "eligible_sub_service_provider_coach_ids": {"fields": {"display_name": {}}},
        }
        saved = TicketUser.web_save(
            {
                "name": "No HR Rights Ticket",
                "operating_unit_id": self.ou_ead.id,
                "customer_name": "Walkin Customer T16",
                "phone": "+251911001122",
                "cbs_searched": True,
            },
            save_spec,
        )
        self.assertTrue(saved and saved[0]["id"])
        read_res = TicketUser.browse(saved[0]["id"]).web_read(save_spec)
        self.assertEqual(read_res[0]["name"], "No HR Rights Ticket")

    def test_17_batch_compute_performance_and_consistency(self):
        """Batch computing list-view fields across many tickets avoids N+1 queries and matches single reads."""
        Ticket = self.env["helpdesk.ticket"].sudo()
        tickets = Ticket.create([
            {
                "name": f"Batch Perf Ticket {idx}",
                "operating_unit_id": self.ou_ead.id if idx % 2 == 0 else self.ou_other.id,
                "user_id": self.user_c1.id if idx % 2 == 0 else self.user_dev.id,
                "customer_name": f"Customer {idx}",
                "phone": "+251911000000",
                "cbs_searched": True,
            }
            for idx in range(15)
        ])
        tickets.invalidate_recordset([
            "eligible_sub_service_provider_coach_ids",
            "contact_center_agent_ids",
            "user_is_on_leave",
        ])

        start_queries = self.env.cr.sql_log_count
        tickets.mapped("eligible_sub_service_provider_coach_ids")
        tickets.mapped("contact_center_agent_ids")
        tickets.mapped("user_is_on_leave")
        batch_queries = self.env.cr.sql_log_count - start_queries
        self.assertLessEqual(
            batch_queries,
            90,
            f"Expected batched compute across 15 tickets to stay under 90 queries, got {batch_queries}",
        )

        # Consistency check against single-record compute
        for t in (tickets[0], tickets[1]):
            batch_coaches = set(t.eligible_sub_service_provider_coach_ids.ids)
            batch_agents = set(t.contact_center_agent_ids.ids)
            t.invalidate_recordset(["eligible_sub_service_provider_coach_ids", "contact_center_agent_ids"])
            self.assertEqual(set(t.eligible_sub_service_provider_coach_ids.ids), batch_coaches)
            self.assertEqual(set(t.contact_center_agent_ids.ids), batch_agents)

    def test_18_sequential_escalation_level_per_journey_track(self):
        """Escalation level counts sequentially per journey track and resets to 1 on Cross-Unit Transfer."""
        Users = self.env["res.users"].with_context(no_reset_password=True).sudo()
        Emp = self.env["hr.employee"].with_context({"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}).sudo()
        OU = self.env["operating.unit"].with_context({"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}).sudo()
        Ticket = self.env["helpdesk.ticket"].sudo()
        Wiz = self.env["helpdesk.ticket.escalate.wizard"]

        grp_cc_fl = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_front_line")
        grp_cc_tl = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
        grp_cc_dir = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_director")
        grp_tl = self.env.ref("bunna_helpdesk.group_helpdesk_team_leader")
        grp_dir = self.env.ref("bunna_helpdesk.group_helpdesk_director")

        ou_cc = OU.create({"name": "Contact Center T18", "sol_id": 9930, "work_unit_type": "head_office"})
        ou_other_u = OU.create({"name": "Digital Ops T18", "sol_id": 9931, "work_unit_type": "head_office"})
        ou_third_u = OU.create({"name": "Cards Ops T18", "sol_id": 9932, "work_unit_type": "head_office"})

        u_cc_fl = Users.create({"name": "CC FL T18", "login": "cc_fl_18", "email": "ccfl18@b.test", "default_operating_unit_id": ou_cc.id, "operating_unit_ids": [(6, 0, [ou_cc.id])], "group_ids": [(6, 0, [grp_cc_fl.id])]})
        u_cc_tl = Users.create({"name": "CC TL T18", "login": "cc_tl_18", "email": "cctl18@b.test", "default_operating_unit_id": ou_cc.id, "operating_unit_ids": [(6, 0, [ou_cc.id])], "group_ids": [(6, 0, [grp_cc_tl.id])]})
        u_cc_dir = Users.create({"name": "CC Dir T18", "login": "cc_dir_18", "email": "ccdir18@b.test", "default_operating_unit_id": ou_cc.id, "operating_unit_ids": [(6, 0, [ou_cc.id])], "group_ids": [(6, 0, [grp_cc_dir.id])]})
        u_ou2_tl = Users.create({"name": "OU2 TL T18", "login": "ou2_tl_18", "email": "ou2tl18@b.test", "default_operating_unit_id": ou_other_u.id, "operating_unit_ids": [(6, 0, [ou_other_u.id])], "group_ids": [(6, 0, [grp_tl.id])]})
        u_ou2_dir = Users.create({"name": "OU2 Dir T18", "login": "ou2_dir_18", "email": "ou2dir18@b.test", "default_operating_unit_id": ou_other_u.id, "operating_unit_ids": [(6, 0, [ou_other_u.id])], "group_ids": [(6, 0, [grp_dir.id])]})
        u_ou3_tl = Users.create({"name": "OU3 TL T18", "login": "ou3_tl_18", "email": "ou3tl18@b.test", "default_operating_unit_id": ou_third_u.id, "operating_unit_ids": [(6, 0, [ou_third_u.id])], "group_ids": [(6, 0, [grp_tl.id])]})

        e_cc_dir = Emp.create({"name": "Emp CC Dir 18", "user_id": u_cc_dir.id, "default_operating_unit_id": ou_cc.id})
        e_cc_tl = Emp.create({"name": "Emp CC TL 18", "user_id": u_cc_tl.id, "default_operating_unit_id": ou_cc.id, "parent_id": e_cc_dir.id})
        Emp.create({"name": "Emp CC FL 18", "user_id": u_cc_fl.id, "default_operating_unit_id": ou_cc.id, "parent_id": e_cc_tl.id})

        e_ou2_dir = Emp.create({"name": "Emp OU2 Dir 18", "user_id": u_ou2_dir.id, "default_operating_unit_id": ou_other_u.id})
        Emp.create({"name": "Emp OU2 TL 18", "user_id": u_ou2_tl.id, "default_operating_unit_id": ou_other_u.id, "parent_id": e_ou2_dir.id})
        Emp.create({"name": "Emp OU3 TL 18", "user_id": u_ou3_tl.id, "default_operating_unit_id": ou_third_u.id})

        ou_cc.write({"user_ids": [(4, u_cc_fl.id), (4, u_cc_tl.id), (4, u_cc_dir.id)]})
        ou_other_u.write({"user_ids": [(4, u_ou2_tl.id), (4, u_ou2_dir.id)]})
        ou_third_u.write({"user_ids": [(4, u_ou3_tl.id)]})
        self.env.registry.clear_cache()

        ticket = Ticket.create({
            "name": "Journey Count Test T18",
            "operating_unit_id": ou_cc.id,
            "user_id": u_cc_fl.id,
        })
        self.assertEqual(ticket.escalation_level, 0)

        # 1. Contact Center Frontline -> Contact Center Team Leader (Primary Track) => Level 1
        w1 = Wiz.with_user(u_cc_fl).with_context(active_id=ticket.id).create({
            "ticket_id": ticket.id,
            "escalation_journey": "primary_journey",
            "escalation_type": "contact_center_team_leader",
            "escalation_type_primary_cc_frontline": "contact_center_team_leader",
            "target_user_id": u_cc_tl.id,
            "reason": "Escalating from CC Frontline to CC Team Leader",
        })
        w1.action_escalate()
        ticket.invalidate_recordset(["escalation_history_ids"])
        self.assertEqual(ticket.escalation_level, 1)
        self.assertEqual(ticket.escalation_journey, "primary_journey")
        self.assertEqual(ticket.escalation_history_ids[0].previous_escalation_level, 0)
        self.assertEqual(ticket.escalation_history_ids[0].level_name, "Contact Center Team Leader (Level 1)")

        # 2. Contact Center Team Leader -> Contact Center Director (Primary Track) => Level 2
        w2 = Wiz.with_user(u_cc_tl).with_context(active_id=ticket.id).create({
            "ticket_id": ticket.id,
            "escalation_journey": "primary_journey",
            "escalation_type": "contact_center_director",
            "escalation_type_primary_cc_team_leader": "contact_center_director",
            "target_user_id": u_cc_dir.id,
            "reason": "Escalating from CC Team Leader to CC Director",
        })
        w2.action_escalate()
        ticket.invalidate_recordset(["escalation_history_ids"])
        self.assertEqual(ticket.escalation_level, 2)
        self.assertEqual(ticket.escalation_history_ids[0].previous_escalation_level, 1)
        self.assertEqual(ticket.escalation_history_ids[0].level_name, "Contact Center Director (Level 2)")

        # 3. Contact Center Director -> Other Operating Unit Journey Track (Team Leader in ou_other_u) => Resets to Level 1
        w3 = Wiz.with_user(u_cc_dir).with_context(active_id=ticket.id).create({
            "ticket_id": ticket.id,
            "escalation_journey": "other_work_journey",
            "escalation_type": "other_manager_team_leader",
            "escalation_type_other": "other_manager_team_leader",
            "target_operating_unit_id": ou_other_u.id,
            "target_user_id": u_ou2_tl.id,
            "reason": "Cross-unit transfer to Digital Ops Team Leader",
        })
        w3.action_escalate()
        ticket.invalidate_recordset(["escalation_history_ids"])
        self.assertEqual(ticket.operating_unit_id, ou_other_u)
        self.assertEqual(ticket.escalation_journey, "other_work_journey")
        self.assertEqual(ticket.escalation_level, 1)
        self.assertEqual(ticket.escalation_history_ids[0].previous_escalation_level, 2)
        self.assertEqual(ticket.escalation_history_ids[0].level_name, "Other Operating Unit: Team Leader (Level 1)")

        # 4. Digital Ops Team Leader -> Digital Ops Director (within same OU) => Increments to Level 2
        w4 = Wiz.with_user(u_ou2_tl).with_context(active_id=ticket.id).create({
            "ticket_id": ticket.id,
            "escalation_journey": "primary_journey",
            "escalation_type": "directorate",
            "escalation_type_primary_non_director": "directorate",
            "target_user_id": u_ou2_dir.id,
            "reason": "Escalating within Digital Ops to Director",
        })
        w4.action_escalate()
        ticket.invalidate_recordset(["escalation_history_ids"])
        self.assertEqual(ticket.escalation_level, 2)
        self.assertEqual(ticket.escalation_history_ids[0].previous_escalation_level, 1)
        self.assertEqual(ticket.escalation_history_ids[0].level_name, "Directorate Director Escalation (Level 2)")

        # 5. Digital Ops Director -> Third Operating Unit (Cards Ops) via Cross-Unit Transfer => Resets to Level 1
        w5 = Wiz.with_user(u_ou2_dir).with_context(active_id=ticket.id).create({
            "ticket_id": ticket.id,
            "escalation_journey": "other_work_journey",
            "escalation_type": "other_manager_team_leader",
            "escalation_type_other": "other_manager_team_leader",
            "target_operating_unit_id": ou_third_u.id,
            "target_user_id": u_ou3_tl.id,
            "reason": "Transferring to Cards Ops Team Leader",
        })
        w5.action_escalate()
        ticket.invalidate_recordset(["escalation_history_ids"])
        self.assertEqual(ticket.operating_unit_id, ou_third_u)
        self.assertEqual(ticket.escalation_level, 1)
        self.assertEqual(ticket.escalation_history_ids[0].previous_escalation_level, 2)

    def test_19_external_rating_api(self):
        """External Rating API methods on helpdesk.ticket work end-to-end by ticket ref and token."""
        from odoo.exceptions import ValidationError

        Ticket = self.env["helpdesk.ticket"].sudo()
        partner = self.env["res.partner"].sudo().create({
            "name": "External API Customer",
            "email": "ext_cust@b.test",
            "phone": "0911223344",
        })
        ticket = Ticket.create({
            "name": "External Rating API Case",
            "partner_id": partner.id,
        })

        # 1. Generate survey URL via api_send_rating_survey(send_email=False)
        survey_res = Ticket.api_send_rating_survey(ticket_ref=ticket.number, send_email=False)
        self.assertEqual(survey_res["status"], "success")
        self.assertEqual(survey_res["ticket_id"], ticket.id)
        self.assertFalse(survey_res["email_sent"])
        self.assertFalse(survey_res["is_rated"])
        self.assertTrue(survey_res["access_token"])
        self.assertIn(f"/rate/{survey_res['access_token']}/5", survey_res["survey_url"])

        # 2. Submit rating using ticket number
        submit_res = Ticket.api_submit_rating(
            ticket_ref=ticket.number,
            rate=4,
            feedback="Very helpful support",
        )
        self.assertEqual(submit_res["status"], "success")
        self.assertTrue(submit_res["is_rated"])
        self.assertEqual(submit_res["rating_count"], 1)
        self.assertEqual(submit_res["applied_rate"], 4.0)
        self.assertEqual(submit_res["applied_feedback"], "Very helpful support")
        self.assertEqual(ticket.rating_last_value, 4.0)

        # 3. Read back rating details using numeric ID
        get_res = Ticket.api_get_rating(ticket_ref=str(ticket.id))
        self.assertTrue(get_res["is_rated"])
        self.assertEqual(get_res["rating_avg"], 4.0)
        self.assertEqual(get_res["ratings"][0]["feedback"], "Very helpful support")

        # 4. Submit rating using access token
        tok_res = Ticket.api_submit_rating(
            token=survey_res["access_token"],
            rate=5,
            feedback="Updated via token",
        )
        self.assertEqual(tok_res["applied_rate"], 5.0)
        self.assertEqual(tok_res["applied_feedback"], "Updated via token")

        # 5. Reject out-of-range rating scores
        with self.assertRaises(ValidationError):
            Ticket.api_submit_rating(ticket_ref=ticket.number, rate=0)
        with self.assertRaises(ValidationError):
            Ticket.api_submit_rating(ticket_ref=ticket.number, rate=6)

        # 6. Odoo built-in rating_apply (shown under 'rating' in Runtime Doc) works with ids + token=None or token + ids=[]
        applied_by_id = ticket.rating_apply("5", token=None, rating=None, feedback="Direct rating_apply via ids")
        self.assertEqual(applied_by_id.rating, 5.0)
        self.assertEqual(applied_by_id.feedback, "Direct rating_apply via ids")
        tok_r = ticket.sudo()._rating_get_access_token(ticket.partner_id)
        applied_by_tok = Ticket.browse().rating_apply(3, token=tok_r, feedback="Direct rating_apply via token")
        self.assertEqual(applied_by_tok.rating, 3.0)
        self.assertEqual(applied_by_tok.res_id, ticket.id)

    def test_20_rating_link_in_done_notifications_and_public_feedback(self):
        """Resolved/Done SMS & email include survey URL, Send Rating Survey works via Bunna gateway, and public feedback saves."""
        from unittest.mock import patch

        Ticket = self.env["helpdesk.ticket"].sudo()
        ticket = Ticket.create({
            "name": "ATM Dispenser Resolved Case",
            "partner_name": "Solomon Bekele",
            "partner_phone": "0912345678",
            "partner_email": "solomon.test@b.test",
        })

        # 1. Resolved/Done SMS body automatically includes /rate/<token>/5
        sms_body = ticket._bunna_sms_body("completion")
        _tok, expected_url = ticket._get_or_create_rating_survey_url()
        self.assertTrue(_tok)
        self.assertIn(expected_url, sms_body)

        # 2. Completion email template and Rating email template render cleanly even without partner_id
        done_tmpl = self.env.ref("bunna_helpdesk.email_template_service_request_completed")
        done_html = done_tmpl._render_field("body_html", [ticket.id])[ticket.id]
        self.assertIn(f"/rate/{_tok}/5", done_html)
        self.assertIn(f"/rate/{_tok}/1", done_html)

        rating_tmpl = self.env.ref("bunna_helpdesk.helpdesk_rating_request_template")
        rating_html = rating_tmpl._render_field("body_html", [ticket.id])[ticket.id]
        self.assertIn(f"/rate/{_tok}/5", rating_html)

        # 3. action_send_rating dispatches via Bunna Email & SMS gateways without requiring partner_id
        SmsSvc = type(self.env["bunna.sms.service"])
        with patch.object(SmsSvc, "send_email", return_value={"success": True, "detail": "mock email"}) as m_email, \
             patch.object(SmsSvc, "send_sms", return_value={"success": True, "mobile": "251912345678", "detail": "mock sms"}) as m_sms:
            notif = ticket.action_send_rating()
            self.assertEqual(notif["params"]["type"], "success")
            self.assertTrue(m_email.called)
            self.assertTrue(m_sms.called)
            self.assertIn(expected_url, m_sms.call_args[0][1])

        # 4. Public user opens /rate/<token>/4 and submits feedback -> exact 4.0 rating & feedback saved
        public_user = self.env.ref("base.public_user")
        rating_rec = self.env["rating.rating"].sudo().search([("access_token", "=", _tok)], limit=1)
        self.assertTrue(rating_rec.exists())
        record_sudo = self.env["helpdesk.ticket"].sudo().browse(rating_rec.res_id)
        record_sudo.rating_apply(4.0, rating=rating_rec, feedback="Resolved fast via SMS link", subtype_xmlid=None)
        self.assertEqual(rating_rec.rating, 4.0)
        self.assertTrue(rating_rec.consumed)
        self.assertEqual(rating_rec.feedback, "Resolved fast via SMS link")
        self.assertEqual(ticket.rating_last_value, 4.0)

        # 5. Verify public QWeb templates and controller route definitions exist cleanly
        tmpl_form = self.env.ref("bunna_helpdesk.public_rating_form")
        tmpl_thanks = self.env.ref("bunna_helpdesk.public_rating_thank_you")
        self.assertTrue(tmpl_form.exists())
        self.assertTrue(tmpl_thanks.exists())
        self.assertIn("submit_feedback", tmpl_form.arch_db)
        self.assertIn("Thank You for Your Feedback", tmpl_thanks.arch_db)

        # 6. Verify rating auto-dispatch & button target Resolved stage (not Closed stage)
        Stage = self.env["helpdesk.ticket.stage"].sudo()
        resolved_stage = Stage.search([("closed", "=", False), ("name", "ilike", "resolv")], limit=1) or Stage.create({
            "name": "Resolved",
            "closed": False,
        })
        closed_stage = Stage.search([("closed", "=", True)], limit=1) or Stage.create({
            "name": "Closed",
            "closed": True,
        })
        # Reset sent flags to verify stage triggers cleanly
        ticket.with_context(bunna_skip_notifications=True).write({
            "rating_email_sent": False,
            "rating_sms_sent": False,
            "completion_email_sent": False,
            "completion_sms_sent": False,
        })
        with patch.object(SmsSvc, "send_email", return_value={"success": True, "detail": "ok"}) as m_res_email, \
             patch.object(SmsSvc, "send_sms", return_value={"success": True, "mobile": "251912345678", "detail": "ok"}) as m_res_sms:
            ticket.write({"stage_id": resolved_stage.id})
            self.env.flush_all()
            self.assertTrue(ticket.is_resolved)
            self.assertTrue(m_res_email.called or m_res_sms.called)

        ticket.with_context(bunna_skip_notifications=True).write({
            "rating_email_sent": False,
            "rating_sms_sent": False,
            "completion_email_sent": False,
            "completion_sms_sent": False,
        })
        with patch.object(SmsSvc, "send_email", return_value={"success": True, "detail": "ok"}) as m_cls_email, \
             patch.object(SmsSvc, "send_sms", return_value={"success": True, "mobile": "251912345678", "detail": "ok"}) as m_cls_sms:
            ticket.write({"stage_id": closed_stage.id})
            self.env.flush_all()
            self.assertFalse(ticket.is_resolved)
            self.assertFalse(m_cls_email.called)
            self.assertFalse(m_cls_sms.called)

        form_view = self.env.ref("bunna_helpdesk.ticket_view_form", raise_if_not_found=False)
        if form_view:
            self.assertIn("not id or not is_resolved", form_view.arch_db)

    def test_21_sub_service_autofills_sub_service_provider_on_onchange_and_create(self):
        """Selecting Sub Service or creating a ticket with Sub Service auto-fills Sub-Service Provider."""
        Service = self.env["helpdesk.service"].sudo()
        SubCat = self.env["helpdesk.service.sub.category"].sudo()
        OLA = self.env["helpdesk.ola"].sudo()
        Ticket = self.env["helpdesk.ticket"].sudo()

        # 1. Sub Service inheriting Sub-Service Provider from Service
        svc_with_coach = Service.create({
            "name": "Service With Coach",
            "operating_unit_id": self.ou_ead.id,
            "sub_service_provider_id": self.emp_c1.id,
        })
        sub_with_coach = SubCat.create({
            "name": "Sub Service With Coach",
            "service_id": svc_with_coach.id,
        })

        t_form = Ticket.new({
            "name": "Onchange Sub Service Test",
            "service_sub_category_id": sub_with_coach.id,
        })
        t_form._onchange_service_sub_category_id()
        self.assertEqual(t_form.service_id, svc_with_coach)
        self.assertEqual(t_form.operating_unit_id, self.ou_ead)
        self.assertEqual(t_form.sub_service_provider_coach_id.id, self.emp_c1.id)

        t_created = Ticket.create({
            "name": "Create Sub Service Test",
            "service_sub_category_id": sub_with_coach.id,
        })
        self.assertEqual(t_created.service_id, svc_with_coach)
        self.assertEqual(t_created.operating_unit_id, self.ou_ead)
        self.assertEqual(t_created.sub_service_provider_coach_id.id, self.emp_c1.id)

        # 2. Sub Service without coach on Service, resolved via matching OLA
        svc_via_ola = Service.create({
            "name": "Service With OLA Coach",
            "operating_unit_id": self.ou_ead.id,
        })
        sub_via_ola = SubCat.create({
            "name": "Sub Service OLA Coach",
            "service_id": svc_via_ola.id,
        })
        OLA.create({
            "name": "OLA Sub Service Coach",
            "service_id": svc_via_ola.id,
            "sub_category_id": sub_via_ola.id,
            "operating_unit_id": self.ou_ead.id,
            "sub_service_provider_coach_id": self.emp_c2.id,
        })

        t_ola_form = Ticket.new({
            "name": "Onchange OLA Sub Service Test",
            "service_sub_category_id": sub_via_ola.id,
        })
        t_ola_form._onchange_service_sub_category_id()
        self.assertEqual(t_ola_form.sub_service_provider_coach_id.id, self.emp_c2.id)

        t_ola_created = Ticket.create({
            "name": "Create OLA Sub Service Test",
            "service_sub_category_id": sub_via_ola.id,
        })
        self.assertEqual(t_ola_created.sub_service_provider_coach_id.id, self.emp_c2.id)

        # 3. OU with a single eligible coach auto-fills even without explicit coach on Service/OLA
        svc_single_ou = Service.create({
            "name": "Single Coach OU Service",
            "operating_unit_id": self.ou_other.id,
        })
        sub_single_ou = SubCat.create({
            "name": "Single Coach OU Sub Service",
            "service_id": svc_single_ou.id,
        })
        t_single = Ticket.create({
            "name": "Create Single Coach OU Test",
            "service_sub_category_id": sub_single_ou.id,
        })
        self.assertEqual(t_single.operating_unit_id, self.ou_other)
        self.assertEqual(t_single.sub_service_provider_coach_id.id, self.emp_other_coach.id)

    def test_22_helpdesk_admin_escalation_wizard_non_director_and_cc_routing(self):
        """Helpdesk Administrator never gets is_director=True and resolves CC candidates on CC tickets."""
        from odoo.exceptions import ValidationError

        Users = self.env["res.users"].with_context(no_reset_password=True).sudo()
        OU = self.env["operating.unit"].with_context({"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}).sudo()
        Ticket = self.env["helpdesk.ticket"].sudo()

        grp_admin = self.env.ref("bunna_helpdesk.group_helpdesk_manager")
        grp_cc_fl = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_front_line")
        grp_cc_bl = self.env.ref("bunna_helpdesk.group_helpdesk_contact_center_back_line")
        grp_dir = self.env.ref("bunna_helpdesk.group_helpdesk_director")

        ou_cc = OU.create({"name": "Contact Center T22", "sol_id": 9940, "work_unit_type": "head_office"})
        u_cc_fl = Users.create({
            "name": "CC FL T22", "login": "cc_fl_22", "email": "ccfl22@b.test",
            "default_operating_unit_id": ou_cc.id, "operating_unit_ids": [(6, 0, [ou_cc.id])],
            "group_ids": [(6, 0, [grp_cc_fl.id])],
        })
        u_cc_bl = Users.create({
            "name": "CC BL T22", "login": "cc_bl_22", "email": "ccbl22@b.test",
            "default_operating_unit_id": ou_cc.id, "operating_unit_ids": [(6, 0, [ou_cc.id])],
            "group_ids": [(6, 0, [grp_cc_bl.id])],
        })
        u_hd_admin = Users.create({
            "name": "HD Admin T22", "login": "hd_admin_22", "email": "hdadmin22@b.test",
            "default_operating_unit_id": self.ou_other.id, "operating_unit_ids": [(6, 0, [self.ou_other.id])],
            "group_ids": [(6, 0, [grp_admin.id])],
        })
        u_dir = Users.create({
            "name": "Real Director T22", "login": "real_dir_22", "email": "realdir22@b.test",
            "default_operating_unit_id": self.ou_ead.id, "operating_unit_ids": [(6, 0, [self.ou_ead.id])],
            "group_ids": [(6, 0, [grp_dir.id])],
        })
        ou_cc.write({"user_ids": [(4, u_cc_fl.id), (4, u_cc_bl.id)]})
        self.env.registry.clear_cache()

        ticket = Ticket.create({
            "name": "CC Ticket T22",
            "operating_unit_id": ou_cc.id,
            "user_id": u_cc_fl.id,
        })

        WizAdmin = self.env["helpdesk.ticket.escalate.wizard"].with_user(u_hd_admin).with_context(active_id=ticket.id)
        defaults = WizAdmin.default_get(list(WizAdmin._fields))
        self.assertEqual(defaults.get("escalation_journey"), "primary_journey")
        self.assertEqual(defaults.get("escalation_type_primary_non_director"), "back_line")
        self.assertEqual(defaults.get("target_user_id"), u_cc_bl.id)

        wiz = WizAdmin.create({"ticket_id": ticket.id})
        self.assertFalse(wiz.is_director, "Helpdesk Administrator must NOT see Deputy Chief/Chief/CEO")
        self.assertFalse(wiz.is_frontline)
        self.assertIn(u_cc_bl.id, wiz.operating_unit_user_ids.ids)
        self.assertNotIn(u_hd_admin.id, wiz.operating_unit_user_ids.ids)

        # Attempting to force a director-only escalation as Helpdesk Admin must raise ValidationError
        wiz.write({
            "escalation_type": "deputy_chief",
            "escalation_type_primary": "deputy_chief",
            "escalation_type_primary_non_director": False,
            "reason": "Blocked test",
        })
        with self.assertRaises(ValidationError):
            wiz.action_escalate()

        # Real Directorate Director must still have is_director=True
        wiz_dir = self.env["helpdesk.ticket.escalate.wizard"].with_user(u_dir).with_context(active_id=ticket.id).create({"ticket_id": ticket.id})
        self.assertTrue(wiz_dir.is_director)

    def test_23_escalation_notification_unread_high_priority_first(self):
        """Escalation notifications order unread first, then highest priority first."""
        Ticket = self.env["helpdesk.ticket"].sudo()
        Popup = self.env["helpdesk.ticket.escalation.popup"].sudo()

        t_low = Ticket.create({"name": "Notif Low T23", "priority": "1"})
        t_high = Ticket.create({"name": "Notif High T23", "priority": "2"})
        t_urgent = Ticket.create({"name": "Notif Urgent T23", "priority": "3"})
        t_read_urgent = Ticket.create({"name": "Notif Read Urgent T23", "priority": "3"})

        p_read_urgent = Popup.create({"ticket_id": t_read_urgent.id, "user_id": self.user_c1.id, "is_acknowledged": True})
        p_low = Popup.create({"ticket_id": t_low.id, "user_id": self.user_c1.id, "is_acknowledged": False})
        p_high = Popup.create({"ticket_id": t_high.id, "user_id": self.user_c1.id, "is_acknowledged": False})
        p_urgent = Popup.create({"ticket_id": t_urgent.id, "user_id": self.user_c1.id, "is_acknowledged": False})

        ordered = Popup.search([("user_id", "=", self.user_c1.id), ("id", "in", [p_read_urgent.id, p_low.id, p_high.id, p_urgent.id])])
        self.assertEqual(ordered.ids, [p_urgent.id, p_high.id, p_low.id, p_read_urgent.id])

    def test_24_auto_finacle_cbs_search_on_create(self):
        """Ticket creation with identifiers automatically searches Finacle CBS; missing identifiers still raises ValidationError."""
        from unittest.mock import patch
        from odoo.exceptions import ValidationError

        grp_base = self.env.ref("base.group_user")
        grp_user = self.env.ref("bunna_helpdesk.group_helpdesk_user_own")
        u_agent = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "API CBS Agent T24",
            "login": "api_cbs_agent_24",
            "email": "apicbs24@b.test",
            "group_ids": [(6, 0, [grp_base.id, grp_user.id])],
        })
        Ticket = self.env["helpdesk.ticket"].with_user(u_agent)

        mock_customer = {
            "name": "Abebe Finacle Verified",
            "account_number": "99990011223344",
            "cif_number": "CIF889900",
            "fayda_number": "FAN778899",
            "phone": "+251911223344",
            "email": "abebe.cbs@b.test",
            "account_type": "Savings Account",
            "customer_type": "Individual",
        }
        with patch(
            "odoo.addons.bunna_helpdesk.models.cbs_service.query_cbs_api",
            return_value=(True, mock_customer, "Finacle CBS profile retrieved"),
        ) as m_cbs:
            ticket = Ticket.create({
                "name": "ATM Card Retained via API",
                "account_number": "99990011223344",
                "channel_type": "",
                "company_id": False,
                "customer_inquires": None,
            })
            self.assertTrue(m_cbs.called)
            self.assertTrue(ticket.cbs_searched)
            self.assertEqual(ticket.cbs_lookup_status, "verified")
            self.assertEqual(ticket.customer_status, "existing")
            self.assertEqual(ticket.cif_number, "CIF889900")
            self.assertEqual(ticket.partner_id.name, "Abebe Finacle Verified")
            self.assertTrue(ticket.channel_type)
            self.assertTrue(ticket.company_id)
            self.assertFalse(ticket.description)

        with self.assertRaises(ValidationError):
            Ticket.create({"name": "Missing Customer Identifiers"})

    def test_25_rating_appears_in_dashboard_satisfaction_and_ticket(self):
        """Customer ratings sync ticket fields, attribute agent/team, and appear in Dashboard Today + Satisfaction Analysis."""
        from datetime import timedelta
        from odoo import fields

        Ticket = self.env["helpdesk.ticket"].sudo()
        Team = self.env["helpdesk.ticket.team"].sudo()
        team = Team.create({"name": "Rating Dashboard Team T25", "use_rating": True})
        ticket = Ticket.create({
            "name": "Older Ticket Rated Today T25",
            "operating_unit_id": self.ou_ead.id,
            "team_id": team.id,
            "user_id": self.user_c1.id,
        })
        # Backdate ticket create_date by 10 days to verify Dashboard 'Today' still counts ratings submitted today
        old_dt = fields.Datetime.now() - timedelta(days=10)
        self.env.cr.execute("UPDATE helpdesk_ticket SET create_date = %s WHERE id = %s", (old_dt, ticket.id))
        ticket.invalidate_recordset(["create_date"])

        # Create an unconsumed token on another ticket to verify Satisfaction domain excludes unsubmitted 0.0 rows
        unrated = Ticket.create({"name": "Unrated Token T25", "team_id": team.id})
        unrated.sudo()._rating_get_access_token(unrated.partner_id)

        applied = ticket.rating_apply(5, token=None, feedback="Great work on Dashboard CSAT")
        self.assertEqual(ticket.customer_rating, "very_satisfied")
        self.assertEqual(ticket.customer_feedback, "Great work on Dashboard CSAT")
        self.assertEqual(applied.rated_partner_id, self.user_c1.partner_id)
        self.assertEqual(applied.parent_res_id, team.id)
        self.assertTrue(applied.rated_on)

        # Satisfaction Analysis action domain must include applied rating and exclude unconsumed token
        sat_action = self.env.ref("bunna_helpdesk.helpdesk_satisfaction_analysis_action")
        found_ratings = self.env["rating.rating"].sudo().search([
            ("res_model", "=", "helpdesk.ticket"),
            ("consumed", "=", True),
            ("res_id", "in", [ticket.id, unrated.id]),
        ])
        self.assertEqual(found_ratings.ids, [applied.id])
        self.assertIn("kanban", sat_action.view_mode)

        # Dashboard 'Today' must surface the rating submitted today for the 10-day-old ticket
        dash = Team.retrieve_dashboard(period="today", team_id=team.id)
        self.assertGreaterEqual(dash["csat"]["rating_count"], 1)
        self.assertEqual(dash["csat"]["rating_avg"], 5.0)
        self.assertGreaterEqual(dash["kpi"]["rating_count"], 1)

    def test_26_escalate_wizard_with_unset_helpdesk_role(self):
        """Opening escalate wizard must not fail when escalater or assignee has helpdesk_role=False."""
        Users = self.env["res.users"].sudo()
        Ticket = self.env["helpdesk.ticket"].sudo()
        Wiz = self.env["helpdesk.ticket.escalate.wizard"]

        plain_user = Users.create({
            "name": "Plain No Role User T26",
            "login": "plain_no_role_t26@test.local",
            "email": "plain_no_role_t26@test.local",
            "default_operating_unit_id": self.ou_ead.id,
            "assigned_operating_unit_ids": [(6, 0, [self.ou_ead.id])],
            "group_ids": [(6, 0, [
                self.env.ref("base.group_user").id,
                self.env.ref("bunna_helpdesk.group_helpdesk_user_own").id,
            ])],
        })
        self.assertFalse(plain_user.helpdesk_role)

        ticket = Ticket.create({
            "name": "Escalate Unset Role T26",
            "operating_unit_id": self.ou_ead.id,
            "user_id": plain_user.id,
        })
        field_names = list(Wiz._fields)

        # Case 1: non-admin escalater with helpdesk_role=False (line 1059)
        defaults_user = Wiz.with_user(plain_user).with_context(default_ticket_id=ticket.id).default_get(field_names)
        self.assertEqual(defaults_user.get("ticket_id"), ticket.id)

        # Case 2: admin escalater on ticket whose assignee has helpdesk_role=False (line 1075)
        defaults_admin = Wiz.sudo().with_context(default_ticket_id=ticket.id).default_get(field_names)
        self.assertEqual(defaults_admin.get("ticket_id"), ticket.id)

    def test_27_reporting_menu_visibility_for_team_leaders(self):
        """Reporting menu must be visible to CC Team Leader, Team Leader, and Helpdesk Admin, but hidden from Backline."""
        Users = self.env["res.users"].sudo()
        reporting_menu = self.env.ref("bunna_helpdesk.helpdesk_ticket_reporting_menu")

        def _visible_menus_for(group_xmlid, suffix):
            u = Users.create({
                "name": f"Menu User {suffix}",
                "login": f"menu_user_{suffix}@test.local",
                "email": f"menu_user_{suffix}@test.local",
                "group_ids": [(6, 0, [
                    self.env.ref("base.group_user").id,
                    self.env.ref(group_xmlid).id,
                ])],
            })
            return self.env["ir.ui.menu"].with_user(u).load_web_menus(False)

        cc_tl_menus = _visible_menus_for("bunna_helpdesk.group_helpdesk_contact_center_team_leader", "cc_tl")
        self.assertIn(reporting_menu.id, cc_tl_menus)

        tl_menus = _visible_menus_for("bunna_helpdesk.group_helpdesk_team_leader", "tl")
        self.assertIn(reporting_menu.id, tl_menus)

        adm_menus = _visible_menus_for("bunna_helpdesk.group_helpdesk_manager", "adm")
        self.assertIn(reporting_menu.id, adm_menus)

        bl_menus = _visible_menus_for("bunna_helpdesk.group_helpdesk_back_line", "bl")
        self.assertNotIn(reporting_menu.id, bl_menus)

        cc_bl_menus = _visible_menus_for("bunna_helpdesk.group_helpdesk_contact_center_back_line", "cc_bl")
        self.assertNotIn(reporting_menu.id, cc_bl_menus)

    def test_28_api_optional_customer_name_and_empty_inquiries(self):
        """API ticket creation keeps customer_name empty unless given a real name, and keeps inquiries/description optional."""
        import json
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from odoo.http import Response
        from odoo.addons.bunna_helpdesk.controllers.api import HelpdeskApiController

        Ticket = self.env["helpdesk.ticket"].sudo()

        # 1. Direct model create (JSON-2 RPC path): phone only, no customer_name, no description
        t_rpc = Ticket.with_context(bunna_skip_cbs_check=True).create({
            "partner_phone": "+251988225757",
            "channel_type": "phone",
        })
        self.assertFalse(t_rpc.customer_name)
        self.assertFalse(t_rpc.description)
        self.assertFalse(t_rpc.customer_inquires)

        # 2. Phone number passed as customer_name must be rejected -> empty customer_name
        t_phone_as_name = Ticket.with_context(bunna_skip_cbs_check=True).create({
            "customer_name": "+251988225757",
            "partner_phone": "+251988225757",
            "channel_type": "phone",
        })
        self.assertFalse(t_phone_as_name.customer_name)

        # 3. Real customer_name is preserved
        t_real_name = Ticket.with_context(bunna_skip_cbs_check=True).create({
            "customer_name": "Almaz Tadesse",
            "partner_phone": "+251988225758",
            "channel_type": "phone",
        })
        self.assertEqual(t_real_name.customer_name, "Almaz Tadesse")
        self.assertFalse(t_real_name.description)

        # 4. REST API (/api/v1/helpdesk/ticket/create) via controller
        ctrl = HelpdeskApiController()
        fake_env = MagicMock(wraps=self.env)
        fake_env.cr = MagicMock()
        fake_env.cr.commit = MagicMock()
        fake_env.cr.rollback = MagicMock()
        fake_env.__getitem__ = lambda _s, k: self.env[k]

        def _call_api_create(body_dict):
            fake_req = SimpleNamespace(
                env=fake_env,
                httprequest=SimpleNamespace(
                    host_url="http://localhost:8069/",
                    headers={},
                ),
                params={},
                make_response=lambda body, headers=None, status=200: Response(body, headers=headers, status=status),
            )
            with patch("odoo.addons.bunna_helpdesk.controllers.api.request", fake_req), \
                 patch.object(ctrl, "_authenticate_request", return_value=(self.env.user, None, 200)), \
                 patch.object(ctrl, "_parse_json_payload", return_value=body_dict), \
                 patch("odoo.addons.bunna_helpdesk.models.cbs_service.query_cbs_api", return_value=(False, None, "Not found")):
                resp = ctrl.api_ticket_create()
                return resp.status_code, json.loads(resp.get_data(as_text=True))

        # 4a. Phone only, no customer_name, no description, no subject -> 201 with empty name & empty inquiries
        status_a, resp_a = _call_api_create({
            "phone_number": "+251988225759",
            "channel_type": "phone",
        })
        self.assertEqual(status_a, 201)
        t_api_a = Ticket.browse(resp_a["ticket"]["id"])
        self.assertFalse(t_api_a.customer_name)
        self.assertFalse(t_api_a.description)
        self.assertFalse(t_api_a.customer_inquires)
        self.assertIsNone(resp_a["ticket"]["customer"]["name"])

        # 4b. Subject without description -> description stays empty (no subject copy into Customer Inquiries)
        status_b, resp_b = _call_api_create({
            "subject": "Incoming Call from +251988225760",
            "phone_number": "+251988225760",
            "customer_name": "+251988225760",
            "channel_type": "phone",
        })
        self.assertEqual(status_b, 201)
        t_api_b = Ticket.browse(resp_b["ticket"]["id"])
        self.assertFalse(t_api_b.customer_name)
        self.assertFalse(t_api_b.description)

        # 4c. Real customer name provided in REST API -> preserved
        status_c, resp_c = _call_api_create({
            "phone_number": "+251988225761",
            "customer_name": "Dawit Mekonnen",
            "channel_type": "api",
        })
        self.assertEqual(status_c, 201)
        t_api_c = Ticket.browse(resp_c["ticket"]["id"])
        self.assertEqual(t_api_c.customer_name, "Dawit Mekonnen")
        self.assertEqual(resp_c["ticket"]["customer"]["name"], "Dawit Mekonnen")
        self.assertFalse(t_api_c.description)
