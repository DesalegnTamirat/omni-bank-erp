# -*- coding: utf-8 -*-
from datetime import timedelta
import re
import unittest

from odoo import fields
from odoo.exceptions import AccessDenied, AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged


@tagged('post_install', '-at_install', 'audit_trail', 'audit_login_lock')
class TestAuditLoginLock(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.config = cls.env['audit.config'].sudo().get_config()
        cls.config.login_lock_rule_ids.sudo().unlink()
        cls.config.sudo().write({
            'login_lock_enabled': True,
            'login_lock_reset_minutes': 60,
            'login_lock_show_remaining_attempts': True,
            'login_lock_terminate_sessions': True,
        })
        cls.Rule = cls.env['audit.login.lock.rule'].sudo()
        cls.Rule.create([
            {
                'config_id': cls.config.id,
                'failed_attempts': 2,
                'lock_type': 'temporary',
                'lock_duration_minutes': 5,
                'active': True,
            },
            {
                'config_id': cls.config.id,
                'failed_attempts': 4,
                'lock_type': 'temporary',
                'lock_duration_minutes': 15,
                'active': True,
            },
            {
                'config_id': cls.config.id,
                'failed_attempts': 6,
                'lock_type': 'permanent',
                'lock_duration_minutes': 0,
                'active': True,
            },
        ])

        cls.test_user = cls.env['res.users'].sudo().create({
            'name': 'Lock Test User',
            'login': 'lock_test_user',
            'email': 'lock_test_user@example.com',
            'password': 'CorrectPassword#2026',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])],
        })
        cls.regular_user = cls.env['res.users'].sudo().create({
            'name': 'Regular Non-Admin',
            'login': 'lock_non_admin',
            'email': 'lock_non_admin@example.com',
            'password': 'OtherPassword#2026',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])],
        })
        cls.audit_manager = cls.env['res.users'].sudo().create({
            'name': 'Lock Audit Manager',
            'login': 'lock_audit_mgr',
            'email': 'lock_audit_mgr@example.com',
            'password': 'MgrPassword#2026',
            'group_ids': [(6, 0, [
                cls.env.ref('base.group_user').id,
                cls.env.ref('audit_trail.group_audit_manager').id,
            ])],
        })

    def test_01_rule_constraints(self):
        with self.assertRaises(ValidationError):
            self.Rule.create({
                'config_id': self.config.id,
                'failed_attempts': 0,
                'lock_type': 'temporary',
                'lock_duration_minutes': 5,
            })
        with self.assertRaises(ValidationError):
            self.Rule.create({
                'config_id': self.config.id,
                'failed_attempts': 3,
                'lock_type': 'temporary',
                'lock_duration_minutes': 0,
            })

    def test_02_tiered_lockout_blocks_db_and_resets_on_unlock(self):
        with self.enter_registry_test_mode():
            self._run_tiered_lockout_assertions()

    def _expect_access_denied(self, fn):
        # Use stdlib unittest.TestCase.assertRaises so Odoo's BaseCase.assertRaises savepoint
        # does not roll back the TestCursor-emulated independent commit of lock_cr.
        return unittest.TestCase.assertRaises(self, AccessDenied)

    def _run_tiered_lockout_assertions(self):
        Users = self.env['res.users']
        user = self.test_user

        # Attempt 1 (wrong): warning shown, not locked
        with self._expect_access_denied(Users) as cm1:
            Users.authenticate(
                {'type': 'password', 'login': user.login, 'password': 'WrongPassword1'},
                {'interactive': True},
            )
        self.assertIn('1 attempt(s) remaining', str(cm1.exception))
        LockCheck = self.env['audit.login.lock'].sudo()
        LockCheck.invalidate_model()
        user.invalidate_recordset()
        self.assertEqual(user.login_failed_attempts, 1)
        self.assertFalse(user.is_login_locked)

        # Attempt 2 (wrong): hits tier 1 -> locked 5 minutes
        with self._expect_access_denied(Users) as cm2:
            Users.authenticate(
                {'type': 'password', 'login': user.login, 'password': 'WrongPassword2'},
                {'interactive': True},
            )
        self.assertIn('5 minute(s)', str(cm2.exception))
        user.invalidate_recordset()
        self.assertEqual(user.login_failed_attempts, 2)
        self.assertTrue(user.is_login_locked)

        # Even CORRECT password must fail & block DB access while locked
        with self._expect_access_denied(Users) as cm_valid:
            Users.authenticate(
                {'type': 'password', 'login': user.login, 'password': 'CorrectPassword#2026'},
                {'interactive': True},
            )
        self.assertIn('locked', str(cm_valid.exception).lower())

        # Direct credential check (XML-RPC/API path) must also fail while locked
        with self._expect_access_denied(Users):
            Users._check_uid_passwd(user.id, 'CorrectPassword#2026')

        # Verify audit.login.lock filter returns ONLY locked users & dashboard summary shows locked details
        Lock = self.env['audit.login.lock'].sudo()
        locked_only = Lock.search([('is_locked', '=', True)])
        self.assertIn(user.id, locked_only.mapped('user_id').ids)
        self.assertNotIn(self.regular_user.id, locked_only.mapped('user_id').ids)
        act = self.env['ir.actions.actions']._for_xml_id('audit_trail.action_audit_locked_users')
        self.assertEqual(act.get('res_model'), 'audit.login.lock')
        self.assertEqual(act.get('context'), "{'search_default_filter_currently_locked': 1}")
        dash = Lock.get_dashboard_lock_summary([])
        self.assertGreaterEqual(dash['locked_count'], 1)
        self.assertTrue(dash.get('rules_summary'))
        self.assertTrue(any(u['user_login'] == user.login for u in dash['locked_users']))

        # Simulate lock expiration: 3rd wrong warns, 4th wrong triggers 15 min tier
        self.env.cr.execute(
            "UPDATE audit_login_lock SET locked_until = %s WHERE user_id = %s",
            (fields.Datetime.now() - timedelta(minutes=1), user.id),
        )
        Lock.invalidate_model()
        user.invalidate_recordset()
        with self._expect_access_denied(Users) as cm3:
            Users.authenticate(
                {'type': 'password', 'login': user.login, 'password': 'WrongPassword3'},
                {'interactive': True},
            )
        self.assertIn('1 attempt(s) remaining', str(cm3.exception))

        with self._expect_access_denied(Users) as cm4:
            Users.authenticate(
                {'type': 'password', 'login': user.login, 'password': 'WrongPassword4'},
                {'interactive': True},
            )
        self.assertIn('15 minute(s)', str(cm4.exception))
        user.invalidate_recordset()
        self.assertEqual(user.login_failed_attempts, 4)
        self.assertTrue(user.is_login_locked)

        # Non-manager cannot unlock
        with self.assertRaises(AccessError):
            user.with_user(self.regular_user).action_unlock_user()

        # Audit Manager can unlock from audit.login.lock list (specific user selection), allowing valid login again
        lock_rec = Lock.search([('user_id', '=', user.id)], limit=1)
        self.assertTrue(lock_rec.exists())
        lock_rec.with_user(self.audit_manager).action_unlock_user()
        Lock.invalidate_model()
        user.invalidate_recordset()
        self.assertFalse(user.is_login_locked)
        self.assertEqual(user.login_failed_attempts, 0)
        self.assertNotIn(user.id, Lock.search([('is_locked', '=', True)]).mapped('user_id').ids)

        auth_info = Users.authenticate(
            {'type': 'password', 'login': user.login, 'password': 'CorrectPassword#2026'},
            {'interactive': True},
        )
        self.assertEqual(auth_info.get('uid'), user.id)

        # Verify audit logs recorded lockout and unlock
        lock_logs = self.env['audit.log'].sudo().search([
            ('event_type', '=', 'login_security'),
            ('user_id', '=', user.id),
        ])
        ops = set(lock_logs.mapped('operation'))
        self.assertIn('login_failed', ops)
        self.assertIn('account_locked', ops)
        self.assertIn('account_unlocked', ops)


@tagged('post_install', '-at_install', 'audit_trail', 'audit_login_lock')
class TestAuditLoginLockHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls.env['audit.config'].sudo().get_config()
        cls.config.login_lock_rule_ids.sudo().unlink()
        cls.config.sudo().write({
            'login_lock_enabled': True,
            'login_lock_reset_minutes': 60,
            'login_lock_show_remaining_attempts': True,
            'login_lock_terminate_sessions': True,
        })
        cls.env['audit.login.lock.rule'].sudo().create({
            'config_id': cls.config.id,
            'failed_attempts': 2,
            'lock_type': 'temporary',
            'lock_duration_minutes': 5,
            'active': True,
        })
        cls.http_user = cls.env['res.users'].sudo().create({
            'name': 'HTTP Lock User',
            'login': 'http_lock_user',
            'email': 'http_lock_user@example.com',
            'password': 'HttpSecret#2026',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])],
        })

    def _get_csrf(self):
        resp = self.url_open('/web/login')
        self.assertEqual(resp.status_code, 200)
        m = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', resp.text)
        return m.group(1) if m else ''

    def test_01_web_login_shows_lock_duration_and_blocks_access(self):
        csrf = self._get_csrf()

        # Submit 1st wrong password (must count only once even if hr_employee_custom is installed)
        r1 = self.url_open('/web/login', data={
            'csrf_token': csrf,
            'login': 'http_lock_user',
            'password': 'BadPassword1',
        })
        self.assertEqual(r1.status_code, 200)
        self.assertIn('1 attempt(s) remaining', r1.text)
        self.http_user.invalidate_recordset()
        self.assertEqual(self.http_user.login_failed_attempts, 1)

        # Submit 2nd wrong password -> triggers 5 min lock and displays clearly on login page
        csrf = self._get_csrf()
        r2 = self.url_open('/web/login', data={
            'csrf_token': csrf,
            'login': 'http_lock_user',
            'password': 'BadPassword2',
        })
        self.assertEqual(r2.status_code, 200)
        self.assertIn('5 minute(s)', r2.text)
        self.assertIn('Database access is blocked', r2.text)

        # Submit CORRECT password while locked -> still blocked on /web/login (not redirected to /odoo)
        csrf = self._get_csrf()
        r3 = self.url_open('/web/login', data={
            'csrf_token': csrf,
            'login': 'http_lock_user',
            'password': 'HttpSecret#2026',
        })
        self.assertEqual(r3.status_code, 200)
        self.assertIn('temporarily locked', r3.text.lower())
        self.assertNotIn('o_web_client', r3.text)
