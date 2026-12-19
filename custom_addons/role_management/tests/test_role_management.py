# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestRoleManagement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ldap_patcher = patch('ldap.initialize', side_effect=RuntimeError('AD mocked in test'))
        ldap_patcher.start()
        cls.addClassCleanup(ldap_patcher.stop)

        cls.Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.Employees = cls.env['hr.employee']
        cls.Departments = cls.env['hr.department']
        cls.Rule = cls.env['hr.auto.role.rule']
        cls.Grant = cls.env['hr.auto.role.grant']
        cls.Log = cls.env['hr.auto.role.log']

        cls.group_a = cls.env['res.groups'].create({'name': 'Test Role A'})
        cls.group_b = cls.env['res.groups'].create({'name': 'Test Role B'})
        cls.group_manual = cls.env['res.groups'].create({'name': 'Test Manual Role'})

        cls.dept_eng = cls.Departments.create({'name': 'Test Engineering'})
        cls.dept_hr = cls.Departments.create({'name': 'Test HR'})
        cls.test_grade = cls.env['employee.grade'].search([], limit=1) or cls.env['employee.grade'].create({
            'grade_name': 'Role Test Grade',
            'grade_code': 'RTG01',
            'base_salary': 1000.0,
            'salary_factor': 1.5,
        })

        base_user = cls.env.ref('base.group_user')
        cls.user_1 = cls.Users.create({
            'name': 'Role Test User 1',
            'login': 'role_test_user_1@example.com',
            'group_ids': [(6, 0, [base_user.id, cls.group_manual.id])],
        })
        cls.user_2 = cls.Users.create({
            'name': 'Role Test User 2',
            'login': 'role_test_user_2@example.com',
            'group_ids': [(6, 0, [base_user.id])],
        })

        cls.emp_1 = cls.Employees.create({
            'name': 'Role Test Emp 1',
            'user_id': cls.user_1.id,
            'department_id': cls.dept_eng.id,
            'job_grade': cls.test_grade.id,
        })
        cls.emp_2 = cls.Employees.create({
            'name': 'Role Test Emp 2',
            'user_id': cls.user_2.id,
            'department_id': cls.dept_hr.id,
            'job_grade': cls.test_grade.id,
        })

    def test_01_preview_and_apply_draft_rule_and_preserve_manual(self):
        rule = self.Rule.create({
            'name': 'Eng Rule',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_department_ids': [(6, 0, [self.dept_eng.id])],
        })
        self.assertEqual(rule.state, 'draft')

        act = rule.action_preview_simulation()
        wizard = self.env['hr.auto.role.preview.wizard'].browse(act['res_id'])
        self.assertEqual(wizard.to_grant_count, 1)
        self.assertEqual(wizard.grant_line_ids.user_id, self.user_1)

        wizard.action_apply()
        self.assertEqual(rule.state, 'active')
        self.assertIn(self.group_a, self.user_1.group_ids)
        self.assertIn(self.group_manual, self.user_1.group_ids)
        self.assertNotIn(self.group_a, self.user_2.group_ids)
        self.assertEqual(
            self.Grant.search_count([('rule_id', '=', rule.id), ('user_id', '=', self.user_1.id)]),
            1,
        )

        # Move emp_1 out of dept_eng -> trigger revokes group_a but preserves group_manual
        self.emp_1.write({'department_id': self.dept_hr.id})
        self.assertNotIn(self.group_a, self.user_1.group_ids)
        self.assertIn(self.group_manual, self.user_1.group_ids)
        self.assertEqual(
            self.Grant.search_count([('rule_id', '=', rule.id), ('user_id', '=', self.user_1.id)]),
            0,
        )

    def test_02_log_sources_user_and_department(self):
        self.dept_eng.write({'manager_id': self.emp_2.id})
        rule = self.Rule.create({
            'name': 'Dept Manager Rule',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_b.id])],
            'criteria_department_manager': True,
        })
        rule.action_create_rule()
        self.Rule._run_all(source='department')
        logs = self.Log.search([('rule_id', '=', rule.id), ('source', '=', 'department')])
        self.assertTrue(logs)

        self.user_2.write({'active': False})
        rev_logs = self.Log.search([
            ('rule_id', '=', rule.id),
            ('source', '=', 'user'),
            ('action', '=', 'revoked'),
        ])
        self.assertTrue(rev_logs)

    def test_03_custom_and_manual_scheduling(self):
        rule_custom = self.Rule.create({
            'name': 'Custom Schedule Rule',
            'rule_type': 'exception',
            'schedule_mode': 'custom',
            'custom_interval_number': 2,
            'custom_interval_type': 'days',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_employee_ids': [(6, 0, [self.emp_1.id])],
        })
        rule_manual = self.Rule.create({
            'name': 'Manual Only Rule',
            'rule_type': 'exception',
            'schedule_mode': 'manual',
            'group_ids': [(6, 0, [self.group_b.id])],
            'target_employee_ids': [(6, 0, [self.emp_2.id])],
        })
        rule_custom.action_create_rule()
        rule_manual.action_create_rule()

        # Simulate custom rule synced 1 hour ago -> not due yet; manual rule skipped on cron & triggers
        rule_custom.last_sync_date = fields.Datetime.now() - timedelta(hours=1)
        self.Rule._cron_sync()
        self.assertNotIn(self.group_a, self.user_1.group_ids)
        self.assertNotIn(self.group_b, self.user_2.group_ids)

        self.Rule._trigger_sync('employee')
        self.assertNotIn(self.group_b, self.user_2.group_ids)

        # Backdate beyond 2 days -> custom rule now runs on cron
        rule_custom.last_sync_date = fields.Datetime.now() - timedelta(days=3)
        self.Rule._cron_sync()
        self.assertIn(self.group_a, self.user_1.group_ids)
        self.assertNotIn(self.group_b, self.user_2.group_ids)

    def test_04_domain_validation_and_assign_wizard(self):
        with self.assertRaises(ValidationError):
            self.Rule.create({
                'name': 'Bad Domain Rule',
                'rule_type': 'default',
                'group_ids': [(6, 0, [self.group_a.id])],
                'employee_domain': "invalid python (",
            })

        rule = self.Rule.create({
            'name': 'Tracked Grant Rule',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_employee_ids': [(6, 0, [self.emp_1.id])],
        })
        rule.action_create_rule()
        rule.action_run_now()
        self.assertIn(self.group_a, self.user_1.group_ids)

        # Manual wizard can add group_b and revoke group_a without needing current_group_ids from UI
        base_user = self.env.ref('base.group_user')
        wiz = self.env['hr.role.assign.wizard'].create({
            'employee_id': self.emp_1.id,
            'new_group_ids': [(6, 0, [base_user.id, self.group_b.id])],
            'note': 'Swap roles manually',
        })
        wiz.action_apply_roles()
        self.assertNotIn(self.group_a, self.user_1.group_ids)
        self.assertIn(self.group_b, self.user_1.group_ids)
        self.assertEqual(
            self.Grant.search_count([('rule_id', '=', rule.id), ('user_id', '=', self.user_1.id)]),
            0,
        )

    def test_05_dashboard_metrics_and_activity_feed(self):
        rule = self.Rule.create({
            'name': 'Dashboard Feed Rule',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_employee_ids': [(6, 0, [self.emp_1.id])],
        })
        rule.action_create_rule()
        rule.action_run_now()

        kpi = self.env['role.overview.dashboard'].search([('category', '=', 'kpi')], limit=1)
        self.assertTrue(kpi)
        self.assertTrue(kpi.att_activity_feed)
        self.assertGreaterEqual(kpi.att_trend.get('total', 0), 1)
        self.assertGreaterEqual(kpi.att_admin_count, 0)

        # Archive emp_1 while user_1 remains active -> detected in offboarded attention check
        self.emp_1.write({'active': False})
        self.assertIn(self.emp_1.id, kpi._att_offboarded_ids())

        # Rules cannot be unlinked
        with self.assertRaises(UserError):
            rule.unlink()

    def test_06_external_settings_monitoring_and_dashboard_scenarios(self):
        # 1. External change via res.users (Settings -> Users)
        self.user_2.write({'group_ids': [(4, self.group_a.id)]})
        log_add = self.Log.search([
            ('user_id', '=', self.user_2.id),
            ('source', '=', 'settings'),
            ('action', '=', 'granted'),
            ('group_name', '=', self.group_a.display_name),
        ], limit=1)
        self.assertTrue(log_add)
        self.assertEqual(log_add.actor_id, self.env.user)
        self.assertEqual(log_add.origin_type, 'settings')

        # 2. External change via res.groups (Settings -> Groups)
        self.group_a.write({'user_ids': [(3, self.user_2.id)]})
        log_rem = self.Log.search([
            ('user_id', '=', self.user_2.id),
            ('source', '=', 'settings'),
            ('action', '=', 'revoked'),
            ('group_name', '=', self.group_a.display_name),
        ], limit=1)
        self.assertTrue(log_rem)

        # 3. Dashboard monitoring scenarios & channel counters
        kpi = self.env['role.overview.dashboard'].search([('category', '=', 'kpi')], limit=1)
        self.assertGreaterEqual(kpi.att_settings_changes_7d, 2)
        # emp_1 / emp_2 were created without work_email / job_id / OU -> missing details detected
        self.assertGreaterEqual(kpi.att_missing_details_count, 2)

        # Disabled user with active employee
        self.user_2.write({'active': False})
        self.assertGreaterEqual(kpi.att_active_emp_disabled_user_count, 1)

        # Disabled employee with active user
        self.emp_1.write({'active': False})
        self.assertGreaterEqual(kpi.att_disabled_emp_active_user_count, 1)

    def test_07_chat_notification_configuration(self):
        cfg_action = self.env['hr.auto.role.notification.config'].action_open_config()
        cfg = self.env['hr.auto.role.notification.config'].browse(cfg_action['res_id'])
        self.assertTrue(cfg.exists())

        sent_calls = []

        def fake_send(partner_ids, html_body):
            sent_calls.append((list(partner_ids), str(html_body)))

        NotifModel = self.env['hr.auto.role.notification.config'].__class__
        with patch.object(NotifModel, '_send_chat', side_effect=fake_send):
            # Explicitly disabled -> sends nothing
            cfg.write({'notifications_enabled': False})
            self.user_2.write({'group_ids': [(4, self.group_a.id)]})
            self.assertEqual(len(sent_calls), 0)

            # Enable notifications, add watcher emp_1, enable rule/external + affected employee
            cfg.write({
                'notifications_enabled': True,
                'watcher_employee_ids': [(6, 0, [self.emp_1.id])],
                'notify_on_rule': True,
                'notify_on_manual': True,
                'notify_on_external': True,
                'notify_affected_employee': True,
                'employee_msg_title': 'Welcome Access Update',
                'employee_msg_body': 'Hi {employee}, your permissions were updated.',
                'employee_msg_footer': 'Contact IT Helpdesk if needed.',
                'rule_msg_title': 'Custom Rule Report',
                'rule_msg_body': 'Rule {rule} granted {granted_count} to {granted_users}.',
                'admin_alert_title': 'Admin Watch: {channel}',
                'admin_alert_body': '{employee} changed by {updated_by}.',
            })

            # External role change -> notifies watcher (emp_1) and affected user (user_2)
            self.user_2.write({'group_ids': [(4, self.group_b.id)]})
            pids = [p for call_pids, _ in sent_calls for p in call_pids]
            self.assertIn(self.user_1.partner_id.id, pids)
            self.assertIn(self.user_2.partner_id.id, pids)
            watcher_ext = [b for p, b in sent_calls if self.user_1.partner_id.id in p]
            self.assertTrue(any('Admin Watch: Settings / External' in b and 'Access Added:' in b for b in watcher_ext))
            affected_ext = [b for p, b in sent_calls if self.user_2.partner_id.id in p]
            self.assertTrue(any(
                'Welcome Access Update' in b and 'Hi Role Test Emp 2' in b and 'Access Added:' in b
                for b in affected_ext
            ))

            # Rule sync summary -> notifies watcher once with rule summary + affected user
            sent_calls.clear()
            rule = self.Rule.create({
                'name': 'Notif Summary Rule',
                'rule_type': 'exception',
                'group_ids': [(6, 0, [self.group_manual.id])],
                'target_employee_ids': [(6, 0, [self.emp_2.id])],
            })
            rule.action_create_rule()
            rule.action_run_now()
            watcher_msgs = [b for p, b in sent_calls if self.user_1.partner_id.id in p]
            self.assertTrue(any('Custom Rule Report' in b and 'Rule Notif Summary Rule granted 1 to 1.' in b for b in watcher_msgs))
            affected_msgs = [b for p, b in sent_calls if self.user_2.partner_id.id in p]
            self.assertTrue(any('Welcome Access Update' in b and 'Access Added:' in b for b in affected_msgs))
            self.assertTrue(any(self.emp_2.name in b for b in affected_msgs))
            self.assertFalse(any('Source:' in b for b in affected_msgs))

    def test_08_role_management_access_levels(self):
        base_user = self.env.ref('base.group_user')
        grp_viewer = self.env.ref('role_management.group_role_viewer')
        grp_user = self.env.ref('role_management.group_role_user')
        grp_admin = self.env.ref('role_management.group_role_admin')
        sys_admin = self.env.ref('base.group_system')

        # 1. No access (plain employee user_2)
        with self.assertRaises(AccessError):
            self.Rule.with_user(self.user_2).search([])
        with self.assertRaises(AccessError):
            self.Log.with_user(self.user_2).search([])

        # 2. Viewer: read-only Dashboard, Rules, Logs; cannot create rules or open config
        self.user_2.write({'group_ids': [(6, 0, [base_user.id, grp_viewer.id])]})
        kpi = self.env['role.overview.dashboard'].with_user(self.user_2).search(
            [('category', '=', 'kpi')], limit=1)
        self.assertTrue(kpi)
        _ = kpi.att_total
        self.Rule.with_user(self.user_2).search([], limit=1)
        self.Log.with_user(self.user_2).search([], limit=1)
        with self.assertRaises(AccessError):
            self.Rule.with_user(self.user_2).create({
                'name': 'Viewer Blocked',
                'group_ids': [(6, 0, [self.group_a.id])],
                'target_employee_ids': [(6, 0, [self.emp_1.id])],
            })

        # 3. User: can draft + simulate rules and use assign wizard; cannot activate/run or escalate
        self.user_2.write({'group_ids': [(6, 0, [base_user.id, grp_user.id])]})
        draft_rule = self.Rule.with_user(self.user_2).create({
            'name': 'Operator Draft Rule',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_employee_ids': [(6, 0, [self.emp_1.id])],
        })
        draft_rule.with_user(self.user_2).action_preview_simulation()
        with self.assertRaises(AccessError):
            draft_rule.with_user(self.user_2).action_create_rule()
        with self.assertRaises(AccessError):
            self.env['hr.auto.role.notification.config'].with_user(self.user_2).search([])
        with self.assertRaises(AccessError):
            self.Rule.with_user(self.user_2).create({
                'name': 'Escalation Blocked',
                'group_ids': [(6, 0, [sys_admin.id])],
                'target_employee_ids': [(6, 0, [self.emp_1.id])],
            })

        # 4. Role Management Administrator (without base.group_system): full module control, no sys_admin escalation
        self.user_2.write({'group_ids': [(6, 0, [base_user.id, grp_admin.id])]})
        self.assertFalse(self.user_2.has_group('base.group_system'))
        draft_rule.with_user(self.user_2).action_create_rule()
        draft_rule.with_user(self.user_2).action_run_now()
        self.assertIn(self.group_a, self.user_1.group_ids)
        notif_cfg = self.env['hr.auto.role.notification.config'].with_user(self.user_2).get_config()
        notif_cfg.with_user(self.user_2).write({'employee_msg_title': 'Admin Updated Title'})
        with self.assertRaises(AccessError):
            self.env['hr.role.assign.wizard'].with_user(self.user_2).create({
                'employee_id': self.emp_1.id,
                'new_group_ids': [(6, 0, [base_user.id, sys_admin.id])],
            }).action_apply_roles()

    def test_09_temporary_role_auto_expiry(self):
        TempRole = self.env['hr.auto.role.temporary']
        base_user = self.env.ref('base.group_user')
        now = fields.Datetime.now()

        # Reset user_2 to base_user only
        self.user_2.write({'group_ids': [(6, 0, [base_user.id])]})

        # 1. Invalid dates blocked
        with self.assertRaises(ValidationError):
            TempRole.create({
                'employee_id': self.emp_2.id,
                'group_ids': [(6, 0, [self.group_a.id])],
                'date_start': now + timedelta(days=2),
                'date_end': now + timedelta(days=1),
            })

        # 2. Protected group escalation blocked for Role Management Admin without base.group_system
        grp_admin = self.env.ref('role_management.group_role_admin')
        sys_admin = self.env.ref('base.group_system')
        self.user_1.write({'group_ids': [(6, 0, [base_user.id, grp_admin.id])]})
        with self.assertRaises(AccessError):
            TempRole.with_user(self.user_1).create({
                'employee_id': self.emp_2.id,
                'group_ids': [(6, 0, [sys_admin.id])],
                'date_start': now,
                'date_end': now + timedelta(days=1),
            })

        # 3. Assign temporary roles via Assign Employee Roles Wizard (group_a + group_b)
        wizard = self.env['hr.role.assign.wizard'].with_user(self.user_1).create({
            'employee_id': self.emp_2.id,
            'current_group_ids': [(6, 0, self.user_2.group_ids.ids)],
            'new_group_ids': [(6, 0, [base_user.id, self.group_a.id, self.group_b.id])],
            'is_temporary': True,
            'temp_date_end': now + timedelta(hours=12),
            'note': 'Acting coverage',
        })
        wizard.with_user(self.user_1).action_apply_roles()
        self.assertIn(self.group_a, self.user_2.group_ids)
        self.assertIn(self.group_b, self.user_2.group_ids)

        temp_rec = TempRole.search([('employee_id', '=', self.emp_2.id), ('state', '=', 'active')], limit=1)
        self.assertTrue(temp_rec)
        self.assertTrue(temp_rec.expiring_soon)
        grant_log = self.Log.search([
            ('user_id', '=', self.user_2.id),
            ('source', '=', 'temporary'),
            ('action', '=', 'granted'),
        ])
        self.assertEqual(len(grant_log), 2)
        self.assertEqual(grant_log[0].origin_type, 'temporary')

        # 4. Overlapping active Rule on group_a must NOT be stripped when temp_rec expires,
        #    while group_b (temp-only) MUST be revoked on expiry.
        overlap_rule = self.Rule.create({
            'name': 'Temp Overlap Rule A',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_employee_ids': [(6, 0, [self.emp_2.id])],
        })
        overlap_rule.action_create_rule()
        self.Grant.create({'rule_id': overlap_rule.id, 'user_id': self.user_2.id, 'group_id': self.group_a.id})

        # Expiring-soon reminder & auto-expiry simulation
        NotifCfg = self.env['hr.auto.role.notification.config']
        cfg = NotifCfg.get_config()
        cfg.write({
            'notifications_enabled': True,
            'notify_on_temporary': True,
            'notify_affected_employee': True,
            'temp_reminder_hours': 24,
            'watcher_employee_ids': [(6, 0, [self.emp_1.id])],
        })
        sent_msgs = []
        with patch.object(type(NotifCfg), '_send_chat', side_effect=lambda pids, html: sent_msgs.append((list(pids), str(html)))):
            # Trigger reminder 1h from now
            TempRole._process_due_grants(now=now + timedelta(hours=1))
            self.assertTrue(temp_rec.reminder_sent)
            self.assertEqual(temp_rec.state, 'active')
            self.assertTrue(any('Expiring Soon' in m[1] or 'Access Update' in m[1] for m in sent_msgs))

            # Advance clock past expiry -> auto-revoke group_b, keep group_a (held by overlap_rule)
            sent_msgs.clear()
            TempRole._process_due_grants(now=now + timedelta(hours=13))
            self.assertEqual(temp_rec.state, 'expired')
            self.assertIn(self.group_a, self.user_2.group_ids)
            self.assertNotIn(self.group_b, self.user_2.group_ids)
            exp_logs = self.Log.search([
                ('user_id', '=', self.user_2.id),
                ('source', '=', 'temporary'),
                ('action', '=', 'revoked'),
            ])
            self.assertEqual(len(exp_logs), 1)
            self.assertEqual(exp_logs.group_name, self.group_b.display_name)
            self.assertTrue(any('Auto-Expired' in m[1] or 'Access Removed:' in m[1] for m in sent_msgs))

        # 5. Scheduled future start -> Cron activates -> Extend +1d -> Revoke early
        sched = TempRole.with_user(self.user_1).create({
            'employee_id': self.emp_2.id,
            'group_ids': [(6, 0, [self.group_b.id])],
            'date_start': now + timedelta(days=1),
            'date_end': now + timedelta(days=3),
            'reason': 'Upcoming audit',
        })
        self.assertEqual(sched.state, 'scheduled')
        TempRole._process_due_grants(now=now + timedelta(days=1, hours=1))
        self.assertEqual(sched.state, 'active')
        self.assertIn(self.group_b, self.user_2.group_ids)

        prev_end = sched.date_end
        sched.with_user(self.user_1).action_extend_1d()
        self.assertEqual(sched.date_end, prev_end + timedelta(days=1))

        sched.with_user(self.user_1).action_revoke_early()
        self.assertEqual(sched.state, 'revoked')
        self.assertNotIn(self.group_b, self.user_2.group_ids)

    def test_10_role_bundles_profiles(self):
        Bundle = self.env['hr.auto.role.bundle']
        TempRole = self.env['hr.auto.role.temporary']
        base_user = self.env.ref('base.group_user')
        grp_user = self.env.ref('role_management.group_role_user')
        grp_admin = self.env.ref('role_management.group_role_admin')
        sys_admin = self.env.ref('base.group_system')

        self.user_2.write({'group_ids': [(6, 0, [base_user.id])]})

        # 1. User cannot create bundle (read-only); Admin can create; protected groups blocked without base.group_system
        self.user_1.write({'group_ids': [(6, 0, [base_user.id, grp_user.id])]})
        with self.assertRaises(AccessError):
            Bundle.with_user(self.user_1).create({
                'name': 'User Forbidden Bundle',
                'group_ids': [(6, 0, [self.group_a.id])],
            })

        self.user_1.write({'group_ids': [(6, 0, [base_user.id, grp_admin.id])]})
        with self.assertRaises(AccessError):
            Bundle.with_user(self.user_1).create({
                'name': 'Escalated Bundle',
                'group_ids': [(6, 0, [sys_admin.id])],
            })

        # 2. Create bundle -> attach to rule -> activate -> live sync grants group_a
        bundle = Bundle.with_user(self.user_1).create({
            'name': 'Engineering Lead Bundle',
            'code': 'ENG_LEAD',
            'group_ids': [(6, 0, [self.group_a.id])],
        })
        rule = self.Rule.with_user(self.user_1).create({
            'name': 'Bundle Rule',
            'rule_type': 'exception',
            'bundle_ids': [(6, 0, [bundle.id])],
            'target_employee_ids': [(6, 0, [self.emp_2.id])],
        })
        self.assertIn(self.group_a, rule.group_ids)
        rule.with_user(self.user_1).action_create_rule()
        rule.with_user(self.user_1).action_run_now()
        self.assertIn(self.group_a, self.user_2.group_ids)

        # 3. Updating bundle groups automatically updates & re-syncs active linked rule
        bundle.with_user(self.user_1).write({
            'group_ids': [(6, 0, [self.group_b.id])],
        })
        self.assertEqual(rule.state, 'active')
        self.assertIn(self.group_b, rule.group_ids)
        self.assertNotIn(self.group_a, rule.group_ids)
        self.assertIn(self.group_b, self.user_2.group_ids)
        self.assertNotIn(self.group_a, self.user_2.group_ids)

        # 4. Temporary access & Manual wizard can pick bundles directly
        now = fields.Datetime.now()
        temp_b = TempRole.with_user(self.user_1).create({
            'employee_id': self.emp_2.id,
            'bundle_ids': [(6, 0, [bundle.id])],
            'date_start': now,
            'date_end': now + timedelta(days=2),
        })
        self.assertIn(self.group_b, temp_b.group_ids)

        bundle_a = Bundle.create({
            'name': 'Extra Profile A',
            'group_ids': [(6, 0, [self.group_a.id])],
        })
        wiz = self.env['hr.role.assign.wizard'].with_user(self.user_1).create({
            'employee_id': self.emp_2.id,
            'current_group_ids': [(6, 0, self.user_2.group_ids.ids)],
            'new_group_ids': [(6, 0, self.user_2.group_ids.ids)],
            'bundle_ids': [(6, 0, [bundle_a.id])],
            'note': 'Bundle assignment',
        })
        wiz.with_user(self.user_1).action_apply_roles()
        self.assertIn(self.group_a, self.user_2.group_ids)

        # 5. Simulation Preview lists details for unchanged ("Already Have Access") users
        prev_action = rule.action_preview_simulation()
        preview = self.env['hr.auto.role.preview.wizard'].browse(prev_action['res_id'])
        self.assertEqual(preview.unchanged_user_count, 1)
        self.assertEqual(len(preview.unchanged_line_ids), 1)
        self.assertEqual(preview.unchanged_line_ids.user_id, self.user_2)
        self.assertEqual(preview.unchanged_line_ids.action, 'unchanged')

    def test_11_overlap_exclusions_protected_and_offboarding(self):
        base_user = self.env.ref('base.group_user')
        grp_admin = self.env.ref('role_management.group_role_admin')
        self.user_1.write({'group_ids': [(6, 0, [base_user.id, grp_admin.id])]})
        self.user_2.write({'group_ids': [(6, 0, [base_user.id])]})

        # 1. Multi-rule overlap protection & grant ownership transfer
        r1 = self.Rule.create({
            'name': 'Overlap Rule 1',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_employee_ids': [(6, 0, [self.emp_2.id])],
        })
        r2 = self.Rule.create({
            'name': 'Overlap Rule 2',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_department_ids': [(6, 0, [self.dept_hr.id])],
        })
        (r1 | r2).action_create_rule()
        r1.action_run_now()
        self.assertIn(self.group_a, self.user_2.group_ids)

        # Archive r1 -> r2 still qualifies for emp_2, so user_2 keeps group_a and grant transfers to r2
        r1.write({'active': False})
        self.assertIn(self.group_a, self.user_2.group_ids)
        self.assertTrue(self.Grant.search([('rule_id', '=', r2.id), ('user_id', '=', self.user_2.id), ('group_id', '=', self.group_a.id)]))

        # 2. Excluded employees cannot receive/keep rule roles
        r2.write({'excluded_employee_ids': [(6, 0, [self.emp_2.id])]})
        r2.action_create_rule()
        r2.action_run_now()
        self.assertNotIn(self.group_a, self.user_2.group_ids)

        # 3. Protected Roles (Never Auto-Revoke) keeps role when employee leaves rule criteria
        cfg_wiz = self.env['hr.auto.role.config'].with_user(self.user_1).create({
            'never_revoke_group_ids': [(6, 0, [self.group_b.id])],
        })
        cfg_wiz.with_user(self.user_1).action_save_schedule()

        r3 = self.Rule.create({
            'name': 'Protected Role Rule',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_b.id])],
            'target_employee_ids': [(6, 0, [self.emp_2.id])],
        })
        r3.action_create_rule()
        r3.action_run_now()
        self.assertIn(self.group_b, self.user_2.group_ids)

        r3.write({'target_employee_ids': [(6, 0, [self.emp_1.id])]})
        r3.action_create_rule()
        r3.action_run_now()
        # Active user_2 keeps group_b because it is in Never Auto-Revoke
        self.assertIn(self.group_b, self.user_2.group_ids)

        # 4. One-Click Offboarding Cleanup Wizard
        self.emp_2.write({'active': False})
        off_wiz = self.env['hr.role.offboard.wizard'].with_user(self.user_1).create({})
        target_line = off_wiz.line_ids.filtered(lambda l: l.employee_id == self.emp_2)
        self.assertTrue(target_line)
        self.assertIn(self.group_b, target_line.removable_group_ids)
        target_line.write({'action_mode': 'revoke_and_disable'})
        off_wiz.with_user(self.user_1).action_apply_cleanup()
        self.assertNotIn(self.group_b, self.user_2.group_ids)
        self.assertFalse(self.user_2.active)

    def test_12_dashboard_date_filter_and_user_enable_disable(self):
        base_user = self.env.ref('base.group_user')
        grp_admin = self.env.ref('role_management.group_role_admin')
        sys_admin = self.env.ref('base.group_system')
        self.user_1.write({'group_ids': [(6, 0, [base_user.id, grp_admin.id])]})
        self.user_2.write({'active': True, 'group_ids': [(6, 0, [base_user.id])]})
        self.emp_2.write({'active': True})

        # 1. Dashboard date filter presets and custom date wizard
        kpi = self.env['role.overview.dashboard'].with_user(self.user_1).search(
            [('category', '=', 'kpi')], limit=1)
        self.assertTrue(kpi)
        kpi.with_user(self.user_1).action_set_period_today()
        kpi.invalidate_recordset()
        self.assertEqual(kpi.att_period_key, 'today')

        today = fields.Date.context_today(self.user_1)
        date_wiz = self.env['hr.role.dashboard.date.wizard'].with_user(self.user_1).create({
            'date_from': today - timedelta(days=10),
            'date_to': today,
        })
        date_wiz.with_user(self.user_1).action_apply()
        kpi.invalidate_recordset()
        self.assertEqual(kpi.att_period_key, 'custom')
        self.assertEqual(kpi.att_trend['days'], 11)

        # 2. User Enable / Disable wizard & security boundary
        status_wiz = self.env['hr.role.user.status.wizard'].with_user(self.user_1).create({
            'action_mode': 'disable',
            'employee_ids': [(6, 0, [self.emp_2.id])],
            'note': 'Leave suspension test',
        })
        status_wiz.with_user(self.user_1).action_apply_status()
        self.assertFalse(self.user_2.active)

        enable_wiz = self.env['hr.role.user.status.wizard'].with_user(self.user_1).create({
            'action_mode': 'enable',
            'employee_ids': [(6, 0, [self.emp_2.id])],
            'note': 'Returned from leave',
        })
        enable_wiz.with_user(self.user_1).action_apply_status()
        self.assertTrue(self.user_2.active)

        # Non-system-admin Role Admin cannot disable a base.group_system user
        self.user_2.write({'group_ids': [(6, 0, [base_user.id, sys_admin.id])]})
        blk_wiz = self.env['hr.role.user.status.wizard'].with_user(self.user_1).create({
            'action_mode': 'disable',
            'employee_ids': [(6, 0, [self.emp_2.id])],
        })
        with self.assertRaises(AccessError):
            blk_wiz.with_user(self.user_1).action_apply_status()

    def test_13_user_status_notifications(self):
        base_user = self.env.ref('base.group_user')
        grp_admin = self.env.ref('role_management.group_role_admin')
        self.user_1.write({'group_ids': [(6, 0, [base_user.id, grp_admin.id])]})
        self.user_2.write({'active': True, 'group_ids': [(6, 0, [base_user.id])]})
        self.emp_1.write({'active': True})
        self.emp_2.write({'active': True})

        NotifCfg = self.env['hr.auto.role.notification.config']
        cfg = NotifCfg.get_config()
        cfg.write({
            'notifications_enabled': True,
            'notify_on_user_status': True,
            'user_status_notify_watchers': False,
            'user_status_notify_affected': True,
            'user_status_employee_ids': [(6, 0, [self.emp_1.id])],
            'user_enable_msg_title': 'Welcome Back {employee}',
            'user_enable_msg_body': 'Account {login} activated by {updated_by}.',
            'user_disable_msg_title': 'Suspended {employee}',
            'user_disable_msg_body': 'Account {login} deactivated by {updated_by}.',
        })

        sent = []
        with patch.object(type(NotifCfg), '_send_chat', side_effect=lambda pids, html: sent.append((list(pids), str(html)))):
            self.env['hr.role.user.status.wizard'].with_user(self.user_1).create({
                'action_mode': 'disable',
                'employee_ids': [(6, 0, [self.emp_2.id])],
                'note': 'Extended absence',
            }).with_user(self.user_1).action_apply_status()

            self.assertTrue(any(
                self.user_1.partner_id.id in pids and 'Suspended Role Test Emp 2' in body and 'Extended absence' in body
                for pids, body in sent
            ))
            # Affected user_2 is NOT sent chat when disabled
            self.assertFalse(any(self.user_2.partner_id.id in pids for pids, _b in sent))

            sent.clear()
            self.env['hr.role.user.status.wizard'].with_user(self.user_1).create({
                'action_mode': 'enable',
                'employee_ids': [(6, 0, [self.emp_2.id])],
                'note': 'Access restored',
            }).with_user(self.user_1).action_apply_status()

            self.assertTrue(any(
                self.user_1.partner_id.id in pids and self.user_2.partner_id.id in pids
                and 'Welcome Back Role Test Emp 2' in body and 'Access restored' in body
                for pids, body in sent
            ))

    def test_14_activity_cards_and_settings_user_status_logs(self):
        base_user = self.env.ref('base.group_user')
        self.user_2.write({'active': True, 'group_ids': [(6, 0, [base_user.id])]})
        self.emp_2.write({'active': True})

        # Direct user archive / enable (simulates Settings -> Users)
        self.user_2.write({'active': False})
        self.user_2.write({'active': True})

        status_logs = self.Log.search([
            ('user_id', '=', self.user_2.id),
            ('source', '=', 'settings'),
            ('group_name', '=', 'User Account Login Access'),
        ])
        self.assertEqual(set(status_logs.mapped('action')), {'granted', 'revoked'})
        self.assertEqual(set(status_logs.mapped('origin_type')), {'settings'})

        # Dashboard Role Activity Log Summary cards
        cards = self.env['role.overview.dashboard'].search([('category', '=', 'activity')])
        self.assertEqual(len(cards), 6)
        user_card = cards.filtered(lambda c: c.module_name == 'user_status')
        self.assertTrue(user_card)
        self.assertGreaterEqual(user_card.act_card_total, 2)
        self.assertGreaterEqual(user_card.act_card_granted, 1)
        self.assertGreaterEqual(user_card.act_card_revoked, 1)
        action = user_card.action_open_details()
        self.assertEqual(action['res_model'], 'hr.auto.role.log')

    def test_15_emp_summary_acl_rules_and_universal_audit_log(self):
        base_user = self.env.ref('base.group_user')
        role_admin_group = self.env.ref('role_management.group_role_admin')
        system_group = self.env.ref('base.group_system')
        role_admin_user = self.Users.create({
            'name': 'Delegated Role Admin',
            'login': 'delegated_role_admin@example.com',
            'group_ids': [(6, 0, [base_user.id, role_admin_group.id])],
        })

        # 1. Employee Role Summary (1 row per employee, alphabetical ascending, opens cards on click)
        Summary = self.env['hr.auto.role.employee.summary']
        self.assertEqual(Summary._order, 'employee_id asc, id')
        ordered = Summary.search([('employee_id', 'in', [self.emp_1.id, self.emp_2.id])])
        self.assertEqual(ordered.mapped('employee_id.name'), ['Role Test Emp 1', 'Role Test Emp 2'])
        emp_summary = Summary.search([('employee_id', '=', self.emp_1.id)])
        self.assertEqual(len(emp_summary), 1)
        self.assertGreaterEqual(emp_summary.roles_count, 1)
        cards_act = emp_summary.action_open_employee_cards()
        self.assertEqual(cards_act['res_model'], 'hr.auto.role.group.access')
        self.assertEqual(cards_act['view_mode'], 'kanban,list,pivot')
        self.assertIn(('employee_id', '=', self.emp_1.id), cards_act['domain'])

        # 2. Delegated Role Admin can manage business ACLs & Record Rules and logs everything
        dept_model = self.env['ir.model']._get('hr.department')
        AclEnv = self.env['ir.model.access'].with_user(role_admin_user)
        RuleEnv = self.env['ir.rule'].with_user(role_admin_user)

        acl = AclEnv.create({
            'name': 'Test Dept Role A Read ACL',
            'model_id': dept_model.id,
            'group_id': self.group_a.id,
            'perm_read': True,
        })
        acl.write({'perm_write': True, 'active': False})
        acl.unlink()

        acl_logs = self.Log.search([('source', '=', 'security_acl')])
        self.assertGreaterEqual(len(acl_logs), 3)
        self.assertEqual(set(acl_logs.mapped('origin_type')), {'security'})

        ir_rule = RuleEnv.create({
            'name': 'Test Dept Role A Rule',
            'model_id': dept_model.id,
            'groups': [(6, 0, [self.group_a.id])],
            'domain_force': "[(1, '=', 1)]",
        })
        ir_rule.write({'domain_force': "[('id', '>', 0)]", 'active': False})
        ir_rule.unlink()

        rule_sec_logs = self.Log.search([('source', '=', 'security_rule')])
        self.assertGreaterEqual(len(rule_sec_logs), 3)
        self.assertEqual(set(rule_sec_logs.mapped('origin_type')), {'security'})

        # 3. Core security / Role Management models and system groups stay protected from non-Settings users
        users_model = self.env['ir.model']._get('res.users')
        with self.assertRaises(AccessError):
            AclEnv.create({
                'name': 'Blocked Users ACL',
                'model_id': users_model.id,
                'group_id': self.group_a.id,
                'perm_read': True,
            })
        with self.assertRaises(AccessError):
            AclEnv.create({
                'name': 'Blocked System Group ACL',
                'model_id': dept_model.id,
                'group_id': system_group.id,
                'perm_read': True,
            })
        with self.assertRaises(AccessError):
            RuleEnv.create({
                'name': 'Blocked System Group Rule',
                'model_id': dept_model.id,
                'groups': [(6, 0, [system_group.id])],
                'domain_force': "[(1, '=', 1)]",
            })

        # 4. Bundle, Rule lifecycle, and Sync Config all log to hr.auto.role.log
        bundle = self.env['hr.auto.role.bundle'].create({
            'name': 'Audit Test Bundle',
            'group_ids': [(6, 0, [self.group_a.id])],
        })
        bundle.write({'group_ids': [(6, 0, [self.group_a.id, self.group_b.id])]})
        bundle.unlink()
        bundle_logs = self.Log.search([('source', '=', 'bundle')])
        self.assertGreaterEqual(len(bundle_logs), 3)
        self.assertEqual(set(bundle_logs.mapped('origin_type')), {'bundle'})

        rule = self.Rule.create({
            'name': 'Audit Lifecycle Rule',
            'rule_type': 'exception',
            'group_ids': [(6, 0, [self.group_a.id])],
            'target_department_ids': [(6, 0, [self.dept_eng.id])],
        })
        rule.action_disable_rule()
        rule.action_create_rule()
        rule_logs = self.Log.search([('rule_id', '=', rule.id), ('source', '=', 'rule')])
        self.assertGreaterEqual(len(rule_logs), 3)

        cfg = self.env['hr.auto.role.config'].with_user(role_admin_user).create({
            'never_revoke_group_ids': [(6, 0, [self.group_b.id])],
        })
        cfg.action_save_schedule()
        cfg_logs = self.Log.search([('source', '=', 'config')])
        self.assertGreaterEqual(len(cfg_logs), 1)
        self.assertEqual(set(cfg_logs.mapped('origin_type')), {'config'})

    def test_16_dashboard_date_filter_summary_details(self):
        Dashboard = self.env['role.overview.dashboard']
        kpi = Dashboard.search([('category', '=', 'kpi')], limit=1)
        self.assertTrue(kpi)

        kpi.action_set_period_month()
        kpi.invalidate_recordset()
        self.assertEqual(kpi.att_period_key, 'month')
        self.assertEqual(kpi.att_period_label, 'This Month')

        kpi.action_set_period_all()
        kpi.invalidate_recordset()
        self.assertEqual(kpi.att_period_key, 'all')
        self.assertEqual(kpi.att_period_label, 'All Time')
        self.assertEqual(kpi.att_trend.get('days'), 90)

        wiz = self.env['hr.role.dashboard.date.wizard'].create({'preset': 'today'})
        wiz._onchange_preset()
        wiz.action_apply()
        rule_card = Dashboard.search([('category', '=', 'activity'), ('module_name', '=', 'rule')], limit=1)
        self.assertEqual(rule_card.act_card_period, 'Today')
        details_act = rule_card.action_open_details()
        self.assertEqual(details_act['res_model'], 'hr.auto.role.log')
        self.assertTrue(any(leaf[0] == 'create_date' for leaf in details_act['domain']))

    def test_17_employee_details_on_assign_temp_and_user_status(self):
        job = self.env['hr.job'].create({'name': 'Test Security Analyst'})
        self.emp_1.write({
            'identification_id': 'EMP-ID-1001',
            'job_id': job.id,
        })

        # 1. Assign Employee Roles wizard shows identification, job, department, login
        assign_wiz = self.env['hr.role.assign.wizard'].create({
            'employee_id': self.emp_1.id,
        })
        self.assertEqual(assign_wiz.employee_identification, 'EMP-ID-1001')
        self.assertEqual(assign_wiz.job_id, job)
        self.assertEqual(assign_wiz.department_id, self.emp_1.department_id)
        self.assertEqual(assign_wiz.user_login, self.user_1.login)

        # 2. Temporary Roles form/list shows identification, job, department, login
        now = fields.Datetime.now()
        temp_rec = self.env['hr.auto.role.temporary'].create({
            'employee_id': self.emp_1.id,
            'group_ids': [(6, 0, [self.group_a.id])],
            'date_start': now,
            'date_end': now + timedelta(days=2),
        })
        self.assertEqual(temp_rec.employee_identification, 'EMP-ID-1001')
        self.assertEqual(temp_rec.job_id, job)
        self.assertEqual(temp_rec.user_login, self.user_1.login)

        # 3. Enable / Disable Users wizard preview lines show identification, job, dept, login
        status_wiz = self.env['hr.role.user.status.wizard'].create({
            'action_mode': 'disable',
            'employee_ids': [(6, 0, [self.emp_1.id])],
        })
        self.assertEqual(len(status_wiz.preview_line_ids), 1)
        line = status_wiz.preview_line_ids[0]
        self.assertEqual(line.employee_identification, 'EMP-ID-1001')
        self.assertEqual(line.job_id, job)
        self.assertEqual(line.department_id, self.emp_1.department_id)
        self.assertEqual(line.user_login, self.user_1.login)
        self.assertEqual(line.user_status, 'enabled')
        self.assertIn('EMP-ID-1001', status_wiz.preview_summary)
        self.assertIn(job.name, status_wiz.preview_summary)

    def test_18_assign_wizard_apps_and_settings_admin(self):
        base_user = self.env.ref('base.group_user')
        sys_grp = self.env.ref('base.group_system')
        erp_grp = self.env.ref('base.group_erp_manager')
        role_admin_grp = self.env.ref('role_management.group_role_admin')

        self.user_1.write({'group_ids': [(6, 0, [base_user.id, sys_grp.id])]})
        self.user_2.write({'group_ids': [(6, 0, [base_user.id])]})

        # 1. System admin grants Apps & Full System Admin (implies Settings Admin)
        wiz_grant = self.env['hr.role.assign.wizard'].with_user(self.user_1).create({
            'employee_id': self.emp_2.id,
            'grant_apps_admin': True,
            'note': 'Temporary full sysadmin promotion',
        })
        self.assertTrue(wiz_grant.grant_apps_admin)
        self.assertTrue(wiz_grant.grant_settings_admin)
        wiz_grant.with_user(self.user_1).action_apply_roles()
        self.assertIn(sys_grp, self.user_2.group_ids)
        self.assertTrue(self.user_2.has_group('base.group_erp_manager'))

        # 2. Downgrade from Apps Admin to Settings (Access Rights) Admin only
        wiz_downgrade = self.env['hr.role.assign.wizard'].with_user(self.user_1).create({
            'employee_id': self.emp_2.id,
            'grant_apps_admin': False,
            'grant_settings_admin': True,
        })
        self.assertFalse(wiz_downgrade.grant_apps_admin)
        self.assertTrue(wiz_downgrade.grant_settings_admin)
        wiz_downgrade.with_user(self.user_1).action_apply_roles()
        self.assertNotIn(sys_grp, self.user_2.group_ids)
        self.assertIn(erp_grp, self.user_2.group_ids)

        # 3. Revoke Settings Admin as well
        wiz_revoke = self.env['hr.role.assign.wizard'].with_user(self.user_1).create({
            'employee_id': self.emp_2.id,
            'grant_settings_admin': False,
        })
        wiz_revoke.with_user(self.user_1).action_apply_roles()
        self.assertNotIn(erp_grp, self.user_2.group_ids)
        self.assertNotIn(sys_grp, self.user_2.group_ids)

        # 4. Non-system Role Admin still cannot grant Apps or Settings admin
        self.user_2.write({'group_ids': [(6, 0, [base_user.id, role_admin_grp.id])]})
        with self.assertRaises(AccessError):
            self.env['hr.role.assign.wizard'].with_user(self.user_2).create({
                'employee_id': self.emp_1.id,
                'grant_settings_admin': True,
            }).action_apply_roles()

    def test_19_configurable_block_self_access_changes(self):
        base_user = self.env.ref('base.group_user')
        sys_grp = self.env.ref('base.group_system')
        role_admin_grp = self.env.ref('role_management.group_role_admin')

        self.user_1.write({'group_ids': [(6, 0, [base_user.id, sys_grp.id])]})
        self.user_2.write({'group_ids': [(6, 0, [base_user.id, role_admin_grp.id])]})

        # Default policy blocks self-access escalation/revocation
        self.assertTrue(self.env['hr.auto.role.config']._is_self_access_blocked())

        with self.assertRaises(AccessError):
            self.env['hr.role.assign.wizard'].with_user(self.user_1).create({
                'employee_id': self.emp_1.id,
                'new_group_ids': [(6, 0, [base_user.id, sys_grp.id, self.group_a.id])],
            }).action_apply_roles()

        now = fields.Datetime.now()
        with self.assertRaises(AccessError):
            self.env['hr.auto.role.temporary'].with_user(self.user_1).create({
                'employee_id': self.emp_1.id,
                'group_ids': [(6, 0, [self.group_a.id])],
                'date_start': now,
                'date_end': now + timedelta(days=1),
            })

        with self.assertRaises(AccessError):
            self.user_1.with_user(self.user_1).write({
                'group_ids': [(4, self.group_a.id)],
            })

        with self.assertRaises(AccessError):
            self.group_a.with_user(self.user_1).write({
                'user_ids': [(4, self.user_1.id)],
            })

        # Updating own non-security preferences stays allowed
        self.user_1.with_user(self.user_1).write({'lang': self.user_1.lang or 'en_US'})

        # Disable policy via Sync Settings -> self-modification is now allowed
        cfg = self.env['hr.auto.role.config'].with_user(self.user_2).create({
            'block_self_access_changes': False,
        })
        cfg.action_save_schedule()
        self.assertFalse(self.env['hr.auto.role.config']._is_self_access_blocked())

        self.env['hr.role.assign.wizard'].with_user(self.user_1).create({
            'employee_id': self.emp_1.id,
            'new_group_ids': [(6, 0, [base_user.id, sys_grp.id, self.group_a.id])],
        }).action_apply_roles()
        self.assertIn(self.group_a, self.user_1.group_ids)

        # Re-enable policy for subsequent tests
        cfg_re = self.env['hr.auto.role.config'].with_user(self.user_2).create({
            'block_self_access_changes': True,
        })
        cfg_re.action_save_schedule()
        self.assertTrue(self.env['hr.auto.role.config']._is_self_access_blocked())

    def test_20_invalid_and_unconsumed_duplicate_monitoring(self):
        base_user = self.env.ref('base.group_user')
        Dashboard = self.env['role.overview.dashboard']
        Partner = self.env['res.partner'].sudo()

        # 1. Invalid user (bad email & placeholder login)
        bad_user = self.Users.create({
            'name': 'Bad Email User',
            'login': 'dummy',
            'email': 'not-an-email',
            'group_ids': [(6, 0, [base_user.id])],
        })

        # 2. Duplicate users sharing normalized email:
        #    - dup_consumed has an active mail message authored by its partner (consumed)
        #    - dup_unconsumed has zero business/mail/transaction references (unconsumed)
        dup_consumed = self.Users.create({
            'name': 'Dup Check Person',
            'login': 'dup_consumed_u1@example.com',
            'email': 'shared.dup@example.com',
            'group_ids': [(6, 0, [base_user.id])],
        })
        self.env['mail.message'].sudo().create({
            'model': 'res.partner',
            'res_id': dup_consumed.partner_id.id,
            'author_id': dup_consumed.partner_id.id,
            'body': 'Consumed activity',
            'message_type': 'comment',
        })
        dup_unconsumed = self.Users.create({
            'name': 'Dup  Check   Person ',
            'login': 'dup_unconsumed_u2@example.com',
            'email': 'SHARED.DUP@example.com ',
            'group_ids': [(6, 0, [base_user.id])],
        })

        # 3. Invalid partner (malformed email)
        bad_partner = Partner.create({
            'name': 'Invalid Contact Record',
            'email': 'broken_email_format',
        })

        # 4. Duplicate partners by normalized phone / name:
        #    - p_consumed is linked to an employee work_contact_id (consumed)
        #    - p_unconsumed has zero FK references (unconsumed)
        p_consumed = Partner.create({
            'name': 'Dup Partner Alpha',
            'email': 'alpha.dup@example.com',
            'phone': '+251911889900',
        })
        self.emp_2.sudo().write({'work_contact_id': p_consumed.id})
        p_unconsumed = Partner.create({
            'name': 'dup  partner  alpha',
            'email': 'ALPHA.DUP@example.com',
            'phone': '+251 911 889 900',
        })

        invalid_uids = Dashboard._att_invalid_user_ids()
        dup_unconsumed_uids = Dashboard._att_dup_unconsumed_user_ids()
        invalid_pids = Dashboard._att_invalid_partner_ids()
        dup_unconsumed_pids = Dashboard._att_dup_unconsumed_partner_ids()

        self.assertIn(bad_user.id, invalid_uids)
        self.assertIn(dup_unconsumed.id, dup_unconsumed_uids)
        self.assertNotIn(dup_consumed.id, dup_unconsumed_uids)
        self.assertIn(bad_partner.id, invalid_pids)
        self.assertIn(p_unconsumed.id, dup_unconsumed_pids)
        self.assertNotIn(p_consumed.id, dup_unconsumed_pids)

        kpi = Dashboard.search([('category', '=', 'kpi')], limit=1)
        kpi.invalidate_recordset()
        self.assertGreaterEqual(kpi.att_invalid_user_count, 1)
        self.assertGreaterEqual(kpi.att_dup_unconsumed_user_count, 1)
        self.assertGreaterEqual(kpi.att_invalid_partner_count, 1)
        self.assertGreaterEqual(kpi.att_dup_unconsumed_partner_count, 1)

        act_iu = kpi.action_open_att_invalid_users()
        act_du = kpi.action_open_att_dup_unconsumed_users()
        act_ip = kpi.action_open_att_invalid_partners()
        act_dp = kpi.action_open_att_dup_unconsumed_partners()
        self.assertEqual(act_iu['res_model'], 'res.users')
        self.assertEqual(act_du['res_model'], 'res.users')
        self.assertEqual(act_ip['res_model'], 'res.partner')
        self.assertEqual(act_dp['res_model'], 'res.partner')
        self.assertIn(dup_unconsumed.id, act_du['domain'][0][2])
        self.assertIn(p_unconsumed.id, act_dp['domain'][0][2])

    def test_21_dashboard_query_performance_and_indexes(self):
        self.env.cr.execute(
            """
            SELECT indexname
              FROM pg_indexes
             WHERE schemaname = current_schema()
               AND indexname = ANY(%s)
            """,
            [[
                'hr_auto_role_log_create_date_idx',
                'hr_auto_role_log_action_date_idx',
                'hr_employee_user_active_idx',
                'res_users_active_share_idx',
                'res_partner_lower_email_idx',
                'res_users_lower_login_idx',
            ]],
        )
        found = {r[0] for r in self.env.cr.fetchall()}
        self.assertEqual(len(found), 6)

        Dashboard = self.env['role.overview.dashboard']
        recs = Dashboard.search([('category', 'in', ('kpi', 'activity'))])
        self.assertTrue(recs)
        kpi = recs.filtered(lambda r: r.category == 'kpi')[:1]
        self.assertTrue(kpi)
        _ = (
            kpi.att_total,
            kpi.att_top_roles,
            kpi.att_unused_count,
            kpi.att_activity_feed,
            recs.mapped('act_card_total'),
        )
