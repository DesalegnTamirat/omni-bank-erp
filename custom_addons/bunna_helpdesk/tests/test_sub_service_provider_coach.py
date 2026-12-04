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
        cls.job_ead_mgr = cls.env["hr.job"].sudo().create({"name": "Enterprise Application Manager"})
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
            "coach_id": cls.emp_mgr.id,
        })
        cls.emp_c2 = Emp.create({
            "name": "Division Coach 2 Emp",
            "user_id": cls.user_c2.id,
            "default_operating_unit_id": cls.ou_ead.id,
            "coach_id": cls.emp_mgr.id,
        })
        cls.emp_c3 = Emp.create({
            "name": "Division Coach 3 Emp",
            "user_id": cls.user_c3.id,
            "default_operating_unit_id": cls.ou_ead.id,
            "coach_id": cls.emp_mgr.id,
        })

        # Staff coached by the 3 division coaches
        # Note: assign coach_id via write() after creation because hr_employee_custom.create()
        # defaults coach_id to ou.manager_id when default_operating_unit_id is in create vals.
        cls.emp_dev1 = Emp.create({
            "name": "Dev 1 Emp",
            "user_id": cls.user_dev.id,
            "default_operating_unit_id": cls.ou_ead.id,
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

        # Unauthorized coach in EAD (has coachee, but no Helpdesk access)
        cls.emp_unauth_coach = Emp.create({
            "name": "Unauthorized Coach Emp",
            "user_id": cls.user_unauth_coach.id,
            "default_operating_unit_id": cls.ou_ead.id,
        })
        cls.emp_unauth_sub = Emp.create({
            "name": "Unauthorized Sub Emp",
            "default_operating_unit_id": cls.ou_ead.id,
            "coach_id": cls.emp_unauth_coach.id,
        })

        # Coach in another Operating Unit
        cls.emp_other_coach = Emp.create({
            "name": "Other OU Coach Emp",
            "user_id": cls.user_other_coach.id,
            "default_operating_unit_id": cls.ou_other.id,
        })
        cls.emp_other_sub = Emp.create({
            "name": "Other OU Sub Emp",
            "default_operating_unit_id": cls.ou_other.id,
            "coach_id": cls.emp_other_coach.id,
        })

    def test_01_coach_eligibility_and_ou_scoping(self):
        """Only authorized Coach/Manager subordinates strictly below the OU Manager are eligible."""
        self.assertTrue(self.emp_mgr.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_c1.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_c2.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_c3.is_eligible_sub_service_provider)
        self.assertFalse(self.emp_dev1.is_eligible_sub_service_provider)
        self.assertFalse(self.emp_unauth_coach.is_eligible_sub_service_provider)
        self.assertTrue(self.emp_other_coach.is_eligible_sub_service_provider)

        # Create an authorized coach in the SAME OU who is NOT a subordinate of emp_mgr
        grp_tl = self.env.ref("bunna_helpdesk.group_helpdesk_team_leader")
        user_peer = self.env["res.users"].sudo().create({
            "name": "Same OU Non-Sub Coach",
            "login": "ssp_peer_nonsub",
            "email": "ssp_peer_nonsub@bunnabank.test",
            "group_ids": [(6, 0, [grp_tl.id])],
        })
        Emp = self.env["hr.employee"].with_context({"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}).sudo()
        emp_peer_coach = Emp.create({
            "name": "Same OU Non-Sub Emp",
            "user_id": user_peer.id,
            "operating_unit_ids": [(6, 0, [self.ou_ead.id])],
        })
        emp_peer_sub = Emp.create({
            "name": "Same OU Non-Sub Leaf",
            "default_operating_unit_id": self.ou_ead.id,
        })
        emp_peer_sub.write({"coach_id": emp_peer_coach.id, "parent_id": emp_peer_coach.id})

        svc = self.env["helpdesk.service"].sudo().create({
            "name": "EAD Application Support",
            "operating_unit_id": self.ou_ead.id,
        })
        eligible_ids = svc.eligible_sub_service_provider_ids.ids
        # Only subordinate Coaches/Managers below ou_ead.manager_id (emp_mgr) appear
        for coach in (self.emp_c1, self.emp_c2, self.emp_c3):
            self.assertIn(coach.id, eligible_ids)
        # OU Manager himself, leaf staff, non-subordinate same-OU coach, unauthorized coach, and other-OU coach are excluded
        self.assertNotIn(self.emp_mgr.id, eligible_ids)
        self.assertNotIn(self.emp_dev1.id, eligible_ids)
        self.assertNotIn(emp_peer_coach.id, eligible_ids)
        self.assertNotIn(self.emp_unauth_coach.id, eligible_ids)
        self.assertNotIn(self.emp_other_coach.id, eligible_ids)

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

    def test_03_validation_blocks_unauthorized_non_coach_and_wrong_ou(self):
        """Backend constraints prevent non-coaches, unauthorized coaches, or cross-OU coaches."""
        with self.assertRaises(ValidationError):
            self.env["helpdesk.service"].sudo().create({
                "name": "Invalid Non-Coach Service",
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_id": self.emp_dev1.id,
            })
        with self.assertRaises(ValidationError):
            self.env["helpdesk.service"].sudo().create({
                "name": "Invalid Unauthorized Coach Service",
                "operating_unit_id": self.ou_ead.id,
                "sub_service_provider_id": self.emp_unauth_coach.id,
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

    def test_05_access_rights_helpdesk_user_reads_authorized_coaches_only(self):
        """Helpdesk user without HR officer privilege can read authorized coaches on hr.employee.public, not unauthorized ones."""
        pub_ids = self.env["hr.employee.public"].with_user(self.user_dev).search([]).ids
        self.assertIn(self.emp_c1.id, pub_ids)
        self.assertIn(self.emp_mgr.id, pub_ids)
        self.assertNotIn(self.emp_unauth_coach.id, pub_ids)

    def test_06_sub_service_provider_displays_and_searches_by_position(self):
        """Sub-Service Provider dropdowns display and search by employee job position, while default employee display stays unchanged."""
        self.emp_c1.sudo().write({"job_title": "Division Lead - Core Banking"})

        Public = self.env["hr.employee.public"].with_user(self.user_dev)
        mgr_pub = Public.browse(self.emp_mgr.id)
        c1_pub = Public.browse(self.emp_c1.id)

        # Default context still displays personal name (HR / Contact Center Agent unchanged)
        mgr_pub.invalidate_recordset(["display_name"])
        self.assertEqual(mgr_pub.display_name, self.emp_mgr.name)

        # Sub-Service Provider context displays Operating Unit for OU Managers and job position for non-OU-Managers
        mgr_pos_pub = mgr_pub.with_context(show_sub_service_provider_position=True)
        c1_pos_pub = c1_pub.with_context(show_sub_service_provider_position=True)
        mgr_pos_pub.invalidate_recordset(["display_name"])
        c1_pos_pub.invalidate_recordset(["display_name"])
        self.assertEqual(mgr_pos_pub.display_name, self.ou_ead.name)
        self.assertEqual(c1_pos_pub.display_name, "Division Lead - Core Banking")

        # name_search in position context matches and returns job position
        svc = self.env["helpdesk.service"].sudo().create({
            "name": "Position Search Service",
            "operating_unit_id": self.ou_ead.id,
            "sub_service_provider_id": self.emp_c1.id,
        })
        res = Public.with_context(show_sub_service_provider_position=True).name_search(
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
                "context": {"show_sub_service_provider_position": True},
            }
        })
        self.assertEqual(read_res[0]["sub_service_provider_coach_id"]["display_name"], "Division Lead - Core Banking")

    def test_07_manager_parent_id_and_org_chart_downward_scoping(self):
        """Managers via parent_id under OU Manager's Org Chart are eligible and return Org Chart hierarchy data."""
        grp_fl = self.env.ref("bunna_helpdesk.group_helpdesk_front_line")
        grp_own = self.env.ref("bunna_helpdesk.group_helpdesk_user_own")
        user_div_mgr = self.env["res.users"].with_context(no_reset_password=True).sudo().create({
            "name": "Division Manager User",
            "login": "ssp_div_mgr_test",
            "email": "ssp_div_mgr_test@bunnabank.test",
            "group_ids": [(6, 0, [grp_fl.id, grp_own.id])],
        })

        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = self.env["hr.employee"].with_context(ctx_no_sync).sudo()
        # Division manager has no OU set directly, but sits under ou_ead's manager (emp_mgr) in Org Chart
        emp_div_mgr = Emp.create({
            "name": "Org Chart Div Manager",
            "user_id": user_div_mgr.id,
            "job_title": "Manager - Integration Division",
            "parent_id": self.emp_mgr.id,
        })
        emp_sub_staff = Emp.create({
            "name": "Org Chart Sub Staff",
            "parent_id": emp_div_mgr.id,
        })
        # Clear coach_id in DB directly to guarantee parent_id-only manager detection is verified
        self.env.cr.execute(
            "UPDATE hr_employee SET coach_id = NULL WHERE id IN %s",
            ((emp_div_mgr.id, emp_sub_staff.id),),
        )
        (emp_div_mgr | emp_sub_staff).invalidate_recordset(["coach_id", "parent_id"])

        svc = self.env["helpdesk.service"].sudo().create({
            "name": "Org Chart Scoped Service",
            "operating_unit_id": self.ou_ead.id,
            "sub_service_provider_id": emp_div_mgr.id,
        })
        self.assertIn(emp_div_mgr.id, svc.eligible_sub_service_provider_ids.ids)
        self.assertEqual(svc.sub_service_provider_id.id, emp_div_mgr.id)
        self.assertNotIn(emp_sub_staff.id, svc.eligible_sub_service_provider_ids.ids)

    def test_08_selecting_sub_service_provider_autofills_service_provider(self):
        """Selecting Sub-Service Provider on blank Service, Ticket, or OLA auto-fills the Manager's Service Provider OU."""
        # Make sure even if emp_c1 has an unrelated OU in operating_unit_ids, auto-fill chooses ou_ead (managed by emp_mgr)
        self.emp_c1.with_context(_in_ou_hierarchy_sync=True).sudo().write({
            "operating_unit_ids": [(4, self.ou_other.id)],
        })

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

        # Primary Journey CC Backline -> Frontline / Team Leader / Director include Helpdesk Admin ONLY (not System Admin)
        ticket_bl = self.env["helpdesk.ticket"].sudo().create({
            "name": "Admin Escalation Filter Ticket BL",
            "operating_unit_id": ou_cc.id,
            "user_id": user_cc_bl.id,
        })
        WizBL = self.env["helpdesk.ticket.escalate.wizard"].with_user(user_cc_bl)
        for cc_target, exp_user in (
            ("contact_center_front_line", user_cc_fl),
            ("contact_center_team_leader", user_cc_tl),
            ("contact_center_director", user_cc_dir),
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

    def test_14_ou_without_manager_id_resolves_subordinate_coaches_by_job_and_hierarchy(self):
        """When operating.unit.manager_id is empty, Sub-Service Provider resolves the OU Manager
        from HR job title/department/OU leadership and returns their subordinate coaches (plus auto-fill)."""
        Users = self.env["res.users"].with_context(no_reset_password=True)
        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = self.env["hr.employee"].with_context(ctx_no_sync).sudo()
        OU = self.env["operating.unit"].with_context(ctx_no_sync).sudo()
        Service = self.env["helpdesk.service"]
        Ticket = self.env["helpdesk.ticket"]
        OLA = self.env["helpdesk.ola"]
        grp_tl = self.env.ref("bunna_helpdesk.group_helpdesk_team_leader")
        grp_chief = self.env.ref("bunna_helpdesk.group_helpdesk_chief")

        ou_top = OU.create({
            "name": "Executive Office T14",
            "sol_id": 9913,
            "work_unit_type": "head_office",
        })
        ou_parent = OU.create({
            "name": "Chief Information and Digital Office",
            "sol_id": 9914,
            "parent_unit": ou_top.id,
            "work_unit_type": "head_office",
        })
        ou_tech = OU.create({
            "name": "Deputy Chief-Technology Office",
            "sol_id": 9915,
            "parent_unit": ou_parent.id,
            "work_unit_type": "head_office",
        })
        self.assertFalse(ou_tech.manager_id)
        self.assertFalse(ou_parent.manager_id)

        u_mulu = Users.create({"name": "Mulugeta T14", "login": "mulu_t14", "email": "mulu14@b.test", "default_operating_unit_id": ou_top.id, "group_ids": [(6, 0, [grp_chief.id])]})
        u_yesh = Users.create({"name": "Yeshanew T14", "login": "yesh_t14", "email": "yesh14@b.test", "default_operating_unit_id": ou_parent.id, "group_ids": [(6, 0, [grp_chief.id])]})
        u_tad = Users.create({"name": "Tadesse Dabi T14", "login": "tad_t14", "email": "tad14@b.test", "default_operating_unit_id": ou_tech.id, "group_ids": [(6, 0, [grp_chief.id])]})
        u_adm = Users.create({"name": "Admasie T14", "login": "adm_t14", "email": "adm14@b.test", "default_operating_unit_id": ou_tech.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_der = Users.create({"name": "Derese T14", "login": "der_t14", "email": "der14@b.test", "default_operating_unit_id": ou_tech.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_seb = Users.create({"name": "Seblewongale T14", "login": "seb_t14", "email": "seb14@b.test", "default_operating_unit_id": ou_tech.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_sel = Users.create({"name": "Selamawit T14", "login": "sel_t14", "email": "sel14@b.test", "default_operating_unit_id": ou_tech.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_sub1 = Users.create({"name": "Sub Admasie", "login": "sub_adm14", "email": "subadm14@b.test", "default_operating_unit_id": ou_tech.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_sub2 = Users.create({"name": "Sub Derese", "login": "sub_der14", "email": "subder14@b.test", "default_operating_unit_id": ou_tech.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_sub3 = Users.create({"name": "Sub Seb", "login": "sub_seb14", "email": "subseb14@b.test", "default_operating_unit_id": ou_tech.id, "group_ids": [(6, 0, [grp_tl.id])]})

        e_mulu = Emp.create({"name": "Mulugeta Alemayehu", "user_id": u_mulu.id, "job_title": "Chief Executive Officer"})
        e_yesh = Emp.create({"name": "Yeshanew Ayalew", "user_id": u_yesh.id, "parent_id": e_mulu.id, "job_title": "Chief Information and Digital Officer"})
        e_tad = Emp.create({"name": "Tadesse Dabi Abebe", "user_id": u_tad.id, "parent_id": e_yesh.id, "job_title": "Deputy Chief-Technology Office"})
        e_adm = Emp.create({"name": "Admasie Weiza Wenta", "user_id": u_adm.id, "parent_id": e_tad.id, "job_title": "Director - Infrastructure"})
        e_der = Emp.create({"name": "Derese Wudu Mekonen", "user_id": u_der.id, "parent_id": e_tad.id, "job_title": "Director - Core Banking"})
        e_seb = Emp.create({"name": "Seblewongale Zerihun Tamirat", "user_id": u_seb.id, "parent_id": e_tad.id, "job_title": "Director - Enterprise Systems"})
        e_sel = Emp.create({"name": "Selamawit Biratu Asfaw", "user_id": u_sel.id, "parent_id": e_tad.id, "job_title": "Executive Assistant"})
        Emp.create({"name": "Tech Sub 1", "user_id": u_sub1.id, "parent_id": e_adm.id})
        Emp.create({"name": "Tech Sub 2", "user_id": u_sub2.id, "parent_id": e_der.id})
        Emp.create({"name": "Tech Sub 3", "user_id": u_sub3.id, "parent_id": e_seb.id})

        # Unsaved helpdesk.service form with Service Provider = Deputy Chief-Technology Office
        srv_new = Service.new({"name": "CXCC", "operating_unit_id": ou_tech.id})
        srv_new._onchange_operating_unit_id_sub_service_provider()
        eligible_ids = set(srv_new.eligible_sub_service_provider_ids.ids)
        self.assertIn(e_adm.id, eligible_ids)
        self.assertIn(e_der.id, eligible_ids)
        self.assertIn(e_seb.id, eligible_ids)
        self.assertNotIn(e_sel.id, eligible_ids, "Leaf employee without subordinates must not appear")
        self.assertNotIn(e_tad.id, eligible_ids, "OU Manager themselves must not appear")
        self.assertNotIn(e_yesh.id, eligible_ids, "Upper boss must not appear")
        self.assertNotIn(e_mulu.id, eligible_ids, "Top CEO must not appear")

        # Saved Service, Ticket, and OLA share the exact same eligible list
        srv = Service.create({"name": "CXCC Saved", "operating_unit_id": ou_tech.id, "sub_service_provider_id": e_adm.id})
        self.assertEqual(srv.parent_operating_unit_id, ou_parent)
        self.assertEqual(set(srv.eligible_sub_service_provider_ids.ids) & {e_adm.id, e_der.id, e_seb.id, e_sel.id, e_tad.id}, {e_adm.id, e_der.id, e_seb.id})

        ticket = Ticket.new({"name": "CXCC Ticket", "operating_unit_id": ou_tech.id})
        self.assertTrue({e_adm.id, e_der.id, e_seb.id}.issubset(set(ticket.eligible_sub_service_provider_coach_ids.ids)))
        self.assertNotIn(e_tad.id, ticket.eligible_sub_service_provider_coach_ids.ids)

        ola = OLA.new({"name": "CXCC OLA", "operating_unit_id": ou_tech.id})
        self.assertTrue({e_adm.id, e_der.id, e_seb.id}.issubset(set(ola.eligible_sub_service_provider_coach_ids.ids)))

        # Picking Sub-Service Provider first on Service auto-fills Deputy Chief-Technology Office
        srv_pick = Service.new({"name": "Auto Fill Service", "sub_service_provider_id": e_der.id})
        srv_pick._onchange_sub_service_provider_id()
        self.assertEqual(srv_pick.operating_unit_id, ou_tech)
        self.assertEqual(srv_pick.parent_operating_unit_id, ou_parent)

        # Tier 2 (no job title match, topmost leader belongs to OU) and Tier 3 (child OU fallback on parent OU)
        ou_tier2 = OU.create({"name": "Operations Analytics Unit", "sol_id": 9916, "parent_unit": ou_parent.id, "work_unit_type": "head_office"})
        u_t2_head = Users.create({"name": "T2 Head", "login": "t2h14", "email": "t2h14@b.test", "default_operating_unit_id": ou_tier2.id, "group_ids": [(6, 0, [grp_chief.id])]})
        u_t2_coach = Users.create({"name": "T2 Coach", "login": "t2c14", "email": "t2c14@b.test", "default_operating_unit_id": ou_tier2.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_t2_leaf = Users.create({"name": "T2 Leaf", "login": "t2l14", "email": "t2l14@b.test", "default_operating_unit_id": ou_tier2.id, "group_ids": [(6, 0, [grp_tl.id])]})
        e_t2_head = Emp.create({"name": "T2 Head Emp", "user_id": u_t2_head.id, "parent_id": e_yesh.id})
        e_t2_coach = Emp.create({"name": "T2 Coach Emp", "user_id": u_t2_coach.id, "parent_id": e_t2_head.id})
        Emp.create({"name": "T2 Leaf Emp", "user_id": u_t2_leaf.id, "parent_id": e_t2_coach.id})

        srv_t2 = Service.new({"name": "OAU Srv", "operating_unit_id": ou_tier2.id})
        srv_t2._onchange_operating_unit_id_sub_service_provider()
        self.assertIn(e_t2_coach.id, srv_t2.eligible_sub_service_provider_ids.ids)
        self.assertNotIn(e_t2_head.id, srv_t2.eligible_sub_service_provider_ids.ids)

        # Parent OU without manager_id resolves Yeshanew (topmost leader in ou_parent) -> includes Tadesse & Admasie
        srv_parent = Service.new({"name": "CIDO Srv", "operating_unit_id": ou_parent.id})
        srv_parent._onchange_operating_unit_id_sub_service_provider()
        self.assertIn(e_tad.id, srv_parent.eligible_sub_service_provider_ids.ids)
        self.assertIn(e_adm.id, srv_parent.eligible_sub_service_provider_ids.ids)
        self.assertNotIn(e_yesh.id, srv_parent.eligible_sub_service_provider_ids.ids)

    def test_15_parent_ou_includes_child_ou_managers_like_branches_and_sub_units(self):
        """Selecting a District/Parent Service Provider includes authorized Managers of its child
        Operating Units (e.g., branches/main units) and their deeper coaches, even with 0 direct HR children."""
        Users = self.env["res.users"].with_context(no_reset_password=True)
        ctx_no_sync = {"_in_ou_hierarchy_sync": True, "skip_ad_provision": True}
        Emp = self.env["hr.employee"].with_context(ctx_no_sync).sudo()
        OU = self.env["operating.unit"].with_context(ctx_no_sync).sudo()
        Service = self.env["helpdesk.service"]
        grp_tl = self.env.ref("bunna_helpdesk.group_helpdesk_team_leader")
        grp_dir = self.env.ref("bunna_helpdesk.group_helpdesk_director")
        grp_fl = self.env.ref("bunna_helpdesk.group_helpdesk_front_line")

        ou_retail = OU.create({"name": "Retail Operation T15", "sol_id": 9920, "work_unit_type": "head_office"})
        ou_south = OU.create({"name": "South District T15", "sol_id": 9921, "parent_unit": ou_retail.id, "work_unit_type": "head_office"})
        ou_bole = OU.create({"name": "Bole Branch T15", "sol_id": 9922, "parent_unit": ou_south.id, "work_unit_type": "branch"})
        ou_main = OU.create({"name": "Main Operating Unit T15", "sol_id": 9923, "parent_unit": ou_south.id, "work_unit_type": "head_office"})
        ou_cmc = OU.create({"name": "CMC Branch T15", "sol_id": 9924, "parent_unit": ou_south.id, "work_unit_type": "branch"})

        u_upper = Users.create({"name": "Upper Boss T15", "login": "up_t15", "email": "up15@b.test", "default_operating_unit_id": ou_retail.id, "group_ids": [(6, 0, [grp_dir.id])]})
        u_dist = Users.create({"name": "South Mgr T15", "login": "dist_t15", "email": "dist15@b.test", "default_operating_unit_id": ou_south.id, "group_ids": [(6, 0, [grp_dir.id])]})
        u_bole = Users.create({"name": "Bole Mgr T15", "login": "bole_t15", "email": "bole15@b.test", "default_operating_unit_id": ou_bole.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_main = Users.create({"name": "Main Mgr T15", "login": "main_t15", "email": "main15@b.test", "default_operating_unit_id": ou_main.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_cmc = Users.create({"name": "CMC Mgr T15", "login": "cmc_t15", "email": "cmc15@b.test", "default_operating_unit_id": ou_cmc.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_sub_coach = Users.create({"name": "Main Coach T15", "login": "mcoach_t15", "email": "mcoach15@b.test", "default_operating_unit_id": ou_main.id, "group_ids": [(6, 0, [grp_tl.id])]})
        u_sub_leaf = Users.create({"name": "Main Leaf T15", "login": "mleaf_t15", "email": "mleaf15@b.test", "default_operating_unit_id": ou_main.id, "group_ids": [(6, 0, [grp_fl.id])]})

        # Create cycle on u_cmc -> u_upper -> u_dist similar to real branch/unit data, and leave e_bole with 0 HR children
        e_cmc = Emp.create({"name": "CMC Mgr Emp", "user_id": u_cmc.id, "job_title": "Manager - CMC Branch"})
        e_upper = Emp.create({"name": "Upper Boss Emp", "user_id": u_upper.id, "parent_id": e_cmc.id, "job_title": "Director - Retail"})
        e_dist = Emp.create({"name": "South Dist Emp", "user_id": u_dist.id, "parent_id": e_upper.id, "job_title": "Director - South District"})
        e_bole = Emp.create({"name": "Bole Mgr Emp", "user_id": u_bole.id, "job_title": "Manager - Bole Branch"})
        e_main = Emp.create({"name": "Main Mgr Emp", "user_id": u_main.id, "parent_id": e_dist.id, "job_title": "Manager - Main OU"})
        e_sub_coach = Emp.create({"name": "Main Coach Emp", "user_id": u_sub_coach.id, "parent_id": e_main.id, "job_title": "Team Leader - Main"})
        e_sub_leaf = Emp.create({"name": "Main Leaf Emp", "user_id": u_sub_leaf.id, "parent_id": e_sub_coach.id, "job_title": "Front Line Staff"})

        ou_retail.write({"manager_id": e_upper.id})
        ou_south.write({"manager_id": e_dist.id})
        ou_bole.write({"manager_id": e_bole.id})
        ou_main.write({"manager_id": e_main.id})
        ou_cmc.write({"manager_id": e_cmc.id})

        srv = Service.new({"name": "atm", "operating_unit_id": ou_south.id})
        srv._onchange_operating_unit_id_sub_service_provider()
        eligible_ids = set(srv.eligible_sub_service_provider_ids.ids)
        self.assertIn(e_bole.id, eligible_ids, "Child OU manager (Bole Branch) must appear under South District")
        self.assertIn(e_main.id, eligible_ids, "Child OU manager (Main OU) must appear under South District")
        self.assertIn(e_cmc.id, eligible_ids, "Child OU manager (CMC Branch) must appear despite upper cycle")
        self.assertIn(e_sub_coach.id, eligible_ids, "Deeper coach inside child OU must appear under South District")
        self.assertNotIn(e_sub_leaf.id, eligible_ids, "Non-leader staff must not appear")
        self.assertNotIn(e_dist.id, eligible_ids, "South District own manager must not appear")
        self.assertNotIn(e_upper.id, eligible_ids, "Retail upper manager must remain blocked")

        # Saving Service with Bole Branch Manager as Sub-Service Provider of South District succeeds
        saved = Service.create({"name": "atm saved", "operating_unit_id": ou_south.id, "sub_service_provider_id": e_bole.id})
        self.assertEqual(saved.parent_operating_unit_id, ou_retail)

        # Selecting Bole Branch itself excludes Bole Branch's own manager
        srv_bole = Service.new({"name": "bole atm", "operating_unit_id": ou_bole.id})
        srv_bole._onchange_operating_unit_id_sub_service_provider()
        self.assertNotIn(e_bole.id, srv_bole.eligible_sub_service_provider_ids.ids)

        # Selecting Bole Branch Manager first auto-fills parent OU (South District) even without HR parent_id
        srv_auto = Service.new({"name": "auto south", "sub_service_provider_id": e_bole.id})
        srv_auto._onchange_sub_service_provider_id()
        self.assertEqual(srv_auto.operating_unit_id, ou_south)

        # Dropdown displays Operating Unit name for OU Managers and Job Position for non-OU-Manager coaches
        ou_extra_top = OU.create({"name": "Unrelated Top OU T15", "sol_id": 9925, "work_unit_type": "head_office", "manager_id": e_cmc.id})
        self.assertTrue(ou_extra_top)
        Public = self.env["hr.employee.public"].with_user(u_dist).with_context(
            show_sub_service_provider_position=True,
            sub_service_provider_parent_ou_id=ou_south.id,
        )
        dd_map = dict(Public.name_search(name="", domain=[("id", "in", list(eligible_ids))]))
        self.assertEqual(dd_map.get(e_bole.id), "Bole Branch T15")
        self.assertEqual(dd_map.get(e_main.id), "Main Operating Unit T15")
        self.assertEqual(dd_map.get(e_cmc.id), "CMC Branch T15")
        self.assertEqual(dd_map.get(e_sub_coach.id), "Team Leader - Main")
        bole_search = Public.name_search(name="Bole Branch", domain=[("id", "in", list(eligible_ids))])
        self.assertEqual(bole_search, [(e_bole.id, "Bole Branch T15")])

        # Ticket form fields behave identically to Service form fields
        Ticket = self.env["helpdesk.ticket"]
        tkt_new = Ticket.new({"name": "Ticket Match Service", "operating_unit_id": ou_south.id})
        tkt_new._onchange_operating_unit_id()
        self.assertEqual(tkt_new.parent_operating_unit_id, ou_retail)
        self.assertEqual(set(tkt_new.eligible_sub_service_provider_coach_ids.ids), eligible_ids)

        tkt_pick = Ticket.new({"name": "Ticket Pick Coach", "sub_service_provider_coach_id": e_bole.id})
        tkt_pick._onchange_sub_service_provider_coach_id()
        self.assertEqual(tkt_pick.operating_unit_id, ou_south)
        self.assertEqual(tkt_pick.parent_operating_unit_id, ou_retail)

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
