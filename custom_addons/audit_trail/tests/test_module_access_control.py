# -*- coding: utf-8 -*-
import json

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged


def _ensure_test_employee(env, name, user):
    """Create a minimal valid hr.employee linked to user without mutating wage directly."""
    Emp = env['hr.employee'].sudo().with_context(
        skip_ad_provision=True,
        mail_create_nosubscribe=True,
        tracking_disable=True,
    )
    vals = {
        'name': name,
        'user_id': user.id,
        'work_email': user.email or f'{user.login}@bunnabanksc.com',
        'work_phone': '+251-11-158-0800',
    }
    for fname, default_vals in (
        ('grade_id', {'name': 'Grade X', 'code': 'GX'}),
        ('level_id', {'name': 'Level 1', 'code': 'L1'}),
        ('job_grade', {'name': 'Grade X'}),
    ):
        field = Emp._fields.get(fname)
        if field and field.type == 'many2one' and field.comodel_name in env:
            Co = env[field.comodel_name].sudo()
            rec = Co.search([], limit=1)
            if not rec and field.required:
                rec = Co.create({k: v for k, v in default_vals.items() if k in Co._fields})
            if rec:
                vals[fname] = rec.id
    return Emp.create(vals)


def _mark_user_compliant(env, user):
    """Satisfy first-login privacy & profile gates so HttpCase tests target module access control."""
    if 'audit.privacy.acceptance' in env:
        env['audit.privacy.acceptance'].sudo().record_user_decision(user, accepted=True)
    if 'audit.profile.confirmation' in env:
        icp = env['ir.config_parameter'].sudo()
        cycle = int(icp.get_param('audit.profile_validation_cycle', '1') or 1)
        emp = env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        if emp:
            Conf = env['audit.profile.confirmation'].sudo()
            rec = Conf.search([('employee_id', '=', emp.id), ('cycle_number', '=', cycle)], limit=1)
            if rec:
                rec.write({'status': 'confirmed'})
            else:
                Conf.create({
                    'employee_id': emp.id,
                    'cycle_number': cycle,
                    'status': 'confirmed',
                })


def _find_menu(env, complete_name):
    """Locate an ir.ui.menu by its computed complete_name without SQL on non-stored field."""
    leaf_name = complete_name.split('/')[-1]
    candidates = env['ir.ui.menu'].sudo().search([('name', '=', leaf_name)])
    return candidates.filtered(lambda m: m.complete_name == complete_name)[:1]


@tagged('post_install', '-at_install', 'audit_trail', 'module_access_control')
class TestModuleAccessSecurityUnit(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Policy = cls.env['audit.module.access.policy'].sudo()
        cls.AuditLog = cls.env['audit.log'].sudo()
        cls.Menu = cls.env['ir.ui.menu']
        cls.Users = cls.env['res.users'].sudo()

        cls.group_user = cls.env.ref('base.group_user')
        cls.group_system = cls.env.ref('base.group_system')
        cls.group_audit_mgr = cls.env.ref('audit_trail.group_audit_manager')

        cls.emp_user = cls.Users.with_context(no_reset_password=True).create({
            'name': 'Normal Staff Security Test',
            'login': 'mac_normal_emp',
            'email': 'mac_normal_emp@test.local',
            'group_ids': [(6, 0, [cls.group_user.id])],
        })
        cls.emp_rec = _ensure_test_employee(cls.env, 'Normal Staff Security Test', cls.emp_user)

        cls.admin_user = cls.Users.with_context(no_reset_password=True).create({
            'name': 'Sys Admin Security Test',
            'login': 'mac_sys_admin',
            'email': 'mac_sys_admin@test.local',
            'group_ids': [(6, 0, [cls.group_user.id, cls.group_system.id, cls.group_audit_mgr.id])],
        })
        cls.admin_emp = _ensure_test_employee(cls.env, 'Sys Admin Security Test', cls.admin_user)

    def test_01_menu_ancestor_downward_inheritance(self):
        """Restricted parent menu hides all un-grouped child menus for normal employees."""
        vis_emp = self.Menu.with_user(self.emp_user)._visible_menu_ids()
        vis_admin = self.Menu.with_user(self.admin_user)._visible_menu_ids()

        settings_root = self.env.ref('base.menu_administration')
        users_parent = self.env.ref('base.menu_users')
        users_leaf = self.env.ref('base.menu_action_res_users')

        self.assertNotIn(settings_root.id, vis_emp)
        self.assertNotIn(users_parent.id, vis_emp, "Un-grouped child menu under Settings must stay hidden")
        self.assertNotIn(users_leaf.id, vis_emp, "Users leaf menu under Settings must stay hidden")
        self.assertIn(users_leaf.id, vis_admin, "Admin must see Users menu")

        hr_cfg = self.env.ref('hr.menu_human_resources_configuration', raise_if_not_found=False)
        if hr_cfg:
            self.assertNotIn(hr_cfg.id, vis_emp)
            for child in self.Menu.sudo().search([('parent_id', 'child_of', hr_cfg.id)]):
                self.assertNotIn(
                    child.id, vis_emp,
                    f"Child config menu {child.complete_name} must not leak when Employees/Configuration is restricted",
                )

    def test_02_direct_action_authorization_without_menu_leak(self):
        """Actions with empty group_ids behind restricted menus are denied to normal employees."""
        act_users = self.env.ref('base.action_res_users')
        res_emp = self.Policy.authorize_action(act_users.id, user=self.emp_user)
        self.assertFalse(res_emp['allowed'], "base.action_res_users must be denied for normal employee")

        res_admin = self.Policy.authorize_action(act_users.id, user=self.admin_user)
        self.assertTrue(res_admin['allowed'], "base.action_res_users must be allowed for System Admin")

        # Self-service preferences dialog stays allowed
        act_prefs = self.env.ref('base.action_res_users_my', raise_if_not_found=False)
        if act_prefs:
            res_prefs = self.Policy.authorize_action(act_prefs.id, user=self.emp_user)
            self.assertTrue(res_prefs['allowed'], "Personal Preferences action must remain allowed for employee")

    def test_03_explicit_deny_overrides_allow_and_implied_groups(self):
        """Test 8: Denied Groups always overrides Allowed Groups and implied group inheritance."""
        role_mod = self.env['ir.module.module'].sudo().search([('name', '=', 'role_management'), ('state', '=', 'installed')], limit=1)
        if not role_mod:
            self.skipTest("role_management module not installed")

        grp_role_viewer = self.env.ref('role_management.group_role_viewer')
        grp_role_admin = self.env.ref('role_management.group_role_admin')

        # Isolated test group to avoid interfering with base.group_user on other tests
        test_denied_grp = self.env['res.groups'].sudo().create({'name': 'Test Denied Module Access'})
        test_implied_parent = self.env['res.groups'].sudo().create({
            'name': 'Test Implied Parent Group',
            'implied_ids': [(4, test_denied_grp.id)],
        })

        pol = self.Policy.search([('module_id', '=', role_mod.id)], limit=1)
        if not pol:
            pol = self.Policy.create({'module_id': role_mod.id})

        orig_vals = {
            'allowed_group_ids': [(6, 0, pol.allowed_group_ids.ids)],
            'denied_group_ids': [(6, 0, pol.denied_group_ids.ids)],
            'access_enabled': pol.access_enabled,
            'active': pol.active,
        }
        try:
            pol.write({
                'allowed_group_ids': [(6, 0, [grp_role_viewer.id, grp_role_admin.id])],
                'denied_group_ids': [(6, 0, [test_denied_grp.id])],
                'access_enabled': True,
                'active': True,
            })

            # Conflict case: user has BOTH allowed group_role_admin AND denied test_denied_grp (via implied group)
            conflict_user = self.Users.with_context(no_reset_password=True).create({
                'name': 'Conflict Inheritance User',
                'login': 'mac_conflict_usr',
                'email': 'mac_conflict@test.local',
                'group_ids': [(6, 0, [self.group_user.id, grp_role_admin.id, test_implied_parent.id])],
            })
            ok, reason = self.Policy.check_module_access('role_management', user=conflict_user)
            self.assertFalse(ok, "Explicit Denied Group (even implied) must override Allowed Groups")
            self.assertIn('Denied Groups', reason)

            # Unrelated group user lacks Allowed Group -> denied
            ok_emp, _r2 = self.Policy.check_module_access('role_management', user=self.emp_user)
            self.assertFalse(ok_emp)

            # Clean authorized user with role_admin (which implies role_viewer) and not denied -> allowed
            clean_mgr = self.Users.with_context(no_reset_password=True).create({
                'name': 'Clean Role Admin User',
                'login': 'mac_clean_role_admin',
                'email': 'mac_clean_role@test.local',
                'group_ids': [(6, 0, [self.group_user.id, grp_role_admin.id])],
            })
            ok_clean, _r3 = self.Policy.check_module_access('role_management', user=clean_mgr)
            self.assertTrue(ok_clean, "User holding allowed group without denied group must be allowed")
        finally:
            pol.write(orig_vals)

    def test_04_kms_and_lms_separation(self):
        """Tests 6 & 7: KMS/LMS administration restricted while employee learning & docs preserved."""
        kms_mod = self.env['ir.module.module'].sudo().search([('name', '=', 'bunna_kms_lms'), ('state', '=', 'installed')], limit=1)
        if not kms_mod:
            self.skipTest("bunna_kms_lms module not installed")

        vis_emp = self.Menu.with_user(self.emp_user)._visible_menu_ids()
        # KMS/LMS Configuration parent and leaves must be hidden
        cfg_menu = _find_menu(self.env, 'Knowledge & Learning (KMS / LMS)/Configuration')
        if cfg_menu:
            self.assertNotIn(cfg_menu.id, vis_emp)
            for child in self.Menu.sudo().search([('parent_id', 'child_of', cfg_menu.id)]):
                self.assertNotIn(child.id, vis_emp)
                if child.action:
                    check = self.Policy.authorize_action(child.action.id, user=self.emp_user)
                    self.assertFalse(check['allowed'], f"KMS admin action {child.complete_name} must be denied")

        # LMS Admin Course Setup must be denied for normal employee
        course_setup_menu = _find_menu(
            self.env,
            'Knowledge & Learning (KMS / LMS)/Learning Management (LMS)/Course Library & Course Setup',
        )
        if course_setup_menu and course_setup_menu.action:
            check = self.Policy.authorize_action(course_setup_menu.action.id, user=self.emp_user)
            self.assertFalse(check['allowed'])

        # Normal KMS Document Repository & Learning Hub stay visible and executable for normal employee
        doc_repo_menu = _find_menu(
            self.env,
            'Knowledge & Learning (KMS / LMS)/Knowledge Management (KMS)/Document Repository (SOPs & Policies)',
        )
        if doc_repo_menu:
            self.assertIn(doc_repo_menu.id, vis_emp, "Authorized KMS repository must stay visible")
            if doc_repo_menu.action:
                self.assertTrue(self.Policy.authorize_action(doc_repo_menu.action.id, user=self.emp_user)['allowed'])

        learning_hub = _find_menu(
            self.env,
            'Knowledge & Learning (KMS / LMS)/Learning Hub & Leaderboard',
        )
        if learning_hub:
            self.assertIn(learning_hub.id, vis_emp, "Employee Learning Hub must stay visible")

    def test_05_shared_models_and_res_users_acl_preservation(self):
        """Tests 4, 5 & 9: Record permissions preserved; normal employee cannot mutate res.users globally."""
        # Normal employee can still read own hr.employee record
        own_emp = self.env['hr.employee'].with_user(self.emp_user).browse(self.emp_rec.id)
        self.assertEqual(own_emp.read(['name'])[0]['name'], self.emp_rec.name)

        # Normal employee cannot create or write arbitrary res.users records
        with self.assertRaises(AccessError):
            self.env['res.users'].with_user(self.emp_user).create({
                'name': 'Unauthorized User',
                'login': 'unauth_mac_create',
            })

        # Shared model operating.unit: HR config menu restricted, yet model read/name_get for workflows untouched
        ou_admin_action = _find_menu(self.env, 'Employees/Configuration/Operating Unit')
        if ou_admin_action and ou_admin_action.action:
            res = self.Policy.authorize_action(ou_admin_action.action.id, user=self.emp_user)
            self.assertFalse(res['allowed'])

        # ESS My Career & Internal Job Position stay allowed
        vis_emp = self.Menu.with_user(self.emp_user)._visible_menu_ids()
        ess_job = _find_menu(self.env, 'Employees/Employee Service/Internal Job Position')
        if ess_job and ess_job.action:
            self.assertIn(ess_job.id, vis_emp)
            self.assertTrue(self.Policy.authorize_action(ess_job.action.id, user=self.emp_user)['allowed'])

    def test_06_security_logging_sanitization_and_immutability(self):
        """Section 9: Denied access logs sanitize secrets and remain immutable to normal users."""
        log = self.AuditLog.log_module_access_denial(
            module_name='base',
            action_ref='action-70',
            requested_url='/odoo/action-70?token=topsecret123&password=mypassword&page=1',
            reason='Denied test verification',
            user=self.emp_user,
        )
        self.assertEqual(log.event_type, 'module_access_denied')
        self.assertEqual(log.operation, 'access_denied')
        self.assertEqual(log.access_decision, 'denied')
        self.assertNotIn('topsecret123', log.requested_url)
        self.assertNotIn('mypassword', log.requested_url)
        self.assertIn('page=1', log.requested_url)

        # Normal employee cannot read, modify, or delete security audit logs
        with self.assertRaises(AccessError):
            log.with_user(self.emp_user).read(['requested_url'])
        with self.assertRaises(AccessError):
            log.with_user(self.emp_user).check_access('unlink')
        with self.assertRaises(ValidationError):
            log.with_user(self.emp_user).unlink()
        # Even Audit Manager cannot modify or delete audit logs
        with self.assertRaises(ValidationError):
            log.with_user(self.admin_user).write({'denial_reason': 'tampered'})
        with self.assertRaises(ValidationError):
            log.with_user(self.admin_user).unlink()


@tagged('post_install', '-at_install', 'audit_trail', 'module_access_control')
class TestModuleAccessSecurityHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].sudo()
        group_user = cls.env.ref('base.group_user')
        group_system = cls.env.ref('base.group_system')

        cls.emp_user = Users.with_context(no_reset_password=True).create({
            'name': 'HTTP Normal Employee',
            'login': 'http_mac_emp',
            'email': 'http_mac_emp@test.local',
            'password': 'emp_password_123',
            'group_ids': [(6, 0, [group_user.id])],
        })
        _ensure_test_employee(cls.env, 'HTTP Normal Employee', cls.emp_user)
        _mark_user_compliant(cls.env, cls.emp_user)

        cls.admin_user = Users.with_context(no_reset_password=True).create({
            'name': 'HTTP Sys Admin',
            'login': 'http_mac_admin',
            'email': 'http_mac_admin@test.local',
            'password': 'admin_password_123',
            'group_ids': [(6, 0, [group_user.id, group_system.id])],
        })
        _ensure_test_employee(cls.env, 'HTTP Sys Admin', cls.admin_user)
        _mark_user_compliant(cls.env, cls.admin_user)

    def _rpc(self, route, params):
        payload = {
            'jsonrpc': '2.0',
            'method': 'call',
            'params': params,
            'id': 1,
        }
        resp = self.url_open(
            route,
            data=json.dumps(payload),
            headers={'Content-Type': 'application/json'},
        )
        return resp, json.loads(resp.content.decode('utf-8'))

    def test_01_http_direct_url_and_action_rpc_enforcement(self):
        """Tests 1, 2 & 3: Direct HTTP URLs and /web/action/load are denied (403) for employee, allowed for admin."""
        act_users = self.env.ref('base.action_res_users')
        self.authenticate('http_mac_emp', 'emp_password_123')

        # Direct HTTP URLs blocked with 403
        for direct_url in (f'/odoo/action-{act_users.id}', '/odoo/settings', '/odoo/apps', '/odoo/res.users/2'):
            resp = self.url_open(direct_url)
            self.assertEqual(resp.status_code, 403, f"Expected 403 on {direct_url}, got {resp.status_code}")

        # Direct JSON-RPC /web/action/load denied with access_denied client action and NO res_model leak
        before_rpc_denials = self.env['audit.log'].sudo().search_count([
            ('event_type', '=', 'module_access_denied'),
            ('user_id', '=', self.emp_user.id),
        ])
        resp_rpc, data = self._rpc('/web/action/load', {'action_id': act_users.id})
        self.assertEqual(resp_rpc.status_code, 200)
        result = data.get('result', {})
        self.assertEqual(result.get('tag'), 'audit_trail.access_denied')
        self.assertFalse(result.get('res_model'))

        # Direct JSON-RPC /web/action/run on a menu-restricted server action denied
        srv_act = self.env.ref('audit_trail.action_open_audit_delete_policies', raise_if_not_found=False)
        if srv_act:
            resp_run, data_run = self._rpc('/web/action/run', {'action_id': srv_act.id})
            self.assertEqual(resp_run.status_code, 200)
            self.assertIn('error', data_run, "Restricted server action run must be rejected for normal employee")

        # Verify denials (HTTP + RPC) were persisted in audit.log
        denial_count = self.env['audit.log'].sudo().search_count([
            ('event_type', '=', 'module_access_denied'),
            ('user_id', '=', self.emp_user.id),
        ])
        self.assertGreater(denial_count, before_rpc_denials)
        self.assertGreaterEqual(denial_count, 5)

        # Administrator retains normal HTTP & RPC access
        self.authenticate('http_mac_admin', 'admin_password_123')
        resp_admin = self.url_open(f'/odoo/action-{act_users.id}')
        self.assertEqual(resp_admin.status_code, 200)
        resp_admin_rpc, data_admin = self._rpc('/web/action/load', {'action_id': act_users.id})
        self.assertEqual(resp_admin_rpc.status_code, 200)
        self.assertEqual(data_admin.get('result', {}).get('res_model'), 'res.users')
