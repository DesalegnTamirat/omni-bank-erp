# -*- coding: utf-8 -*-
from datetime import timedelta
import os
import re

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged


def _create_test_employee(env, name, user, department=None):
    """Create hr.employee compatible with both standard hr and hr_employee_custom."""
    Emp = env['hr.employee'].sudo().with_context(skip_ad_provision=True, mail_create_nosubscribe=True)
    vals = {
        'name': name,
        'user_id': user.id,
        'work_email': user.email or f'{user.login}@bunnabanksc.com',
        'work_phone': '+251-11-158-0800',
    }
    if department:
        vals['department_id'] = department.id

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

    emp = Emp.create(vals)

    # Ensure valid hr.version if present (used by hr_employee_custom & wage display)
    if 'hr.version' in env:
        Ver = env['hr.version'].sudo()
        existing = Ver.search([('employee_id', '=', emp.id)], limit=1)
        if existing:
            if 'wage' in existing._fields:
                existing.write({'wage': 25000.0})
        else:
            ver_vals = {'employee_id': emp.id}
            if 'wage' in Ver._fields:
                ver_vals['wage'] = 25000.0
            if 'state' in Ver._fields:
                ver_vals['state'] = 'open'
            Ver.create(ver_vals)

    return emp


@tagged('post_install', '-at_install', 'audit_trail')
class TestAuditFeatures(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager_group = cls.env.ref('audit_trail.group_audit_manager')
        cls.viewer_group = cls.env.ref('audit_trail.group_audit_user')

        cls.dept = cls.env['hr.department'].sudo().create({'name': 'Internal Audit Compliance'})

        cls.manager_user = cls.env['res.users'].sudo().create({
            'name': 'Audit Manager Test',
            'login': 'audit_mgr_test',
            'email': 'audit_mgr_test@bunnabanksc.com',
            'group_ids': [(6, 0, [
                cls.env.ref('base.group_user').id,
                cls.manager_group.id,
            ])],
        })
        cls.staff_user = cls.env['res.users'].sudo().create({
            'name': 'Staff Employee Test',
            'login': 'audit_staff_test',
            'email': 'audit_staff_test@bunnabanksc.com',
            'group_ids': [(6, 0, [
                cls.env.ref('base.group_user').id,
            ])],
        })
        cls.staff_emp = _create_test_employee(cls.env, 'Abebe Bikila', cls.staff_user, department=cls.dept)
        cls.manager_emp = _create_test_employee(cls.env, 'Tigist Tufa', cls.manager_user, department=cls.dept)

    # ── Feature 1 & Feature 3: Log Retention + Immutable Archive + Cron History ──
    def test_01_log_retention_and_cron_history(self):
        AuditLog = self.env['audit.log'].sudo()
        Archive = self.env['audit.log.archive'].sudo()
        CronHistory = self.env['audit.cron.history'].sudo()

        old_log = AuditLog.sudo_create_log([{
            'event_type': 'data_change',
            'module': 'hr',
            'model_name': 'hr.employee',
            'model_description': 'Employee',
            'res_id': self.staff_emp.id,
            'res_name': self.staff_emp.name,
            'operation': 'write',
            'field_name': 'work_phone',
            'field_description': 'Work Phone',
            'old_value': '111',
            'new_value': '222',
            'user_id': self.staff_user.id,
            'user_name': self.staff_user.name,
            'user_login': self.staff_user.login,
        }])
        recent_log = AuditLog.sudo_create_log([{
            'event_type': 'data_change',
            'module': 'hr',
            'model_name': 'hr.employee',
            'model_description': 'Employee',
            'res_id': self.staff_emp.id,
            'res_name': self.staff_emp.name,
            'operation': 'create',
            'new_value': 'Record created',
            'user_id': self.staff_user.id,
            'user_name': self.staff_user.name,
            'user_login': self.staff_user.login,
        }])

        # Backdate old_log by 400 days
        cutoff_dt = fields.Datetime.now() - timedelta(days=400)
        self.env.cr.execute(
            "UPDATE audit_log SET create_date = %s WHERE id = %s",
            (cutoff_dt, old_log.id),
        )
        old_log.invalidate_recordset()

        # Run manual retention from res.config.settings (retention = 365 days)
        settings = self.env['res.config.settings'].with_user(self.manager_user).sudo().create({
            'audit_retention_days': 365,
        })
        settings.action_archive_expired_logs_now()

        self.assertFalse(old_log.exists(), 'Expired audit.log must be removed after archival.')
        self.assertTrue(recent_log.exists(), 'Recent audit.log must stay active.')

        archived = Archive.search([('original_log_id', '=', old_log.id)])
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived.res_name, self.staff_emp.name)
        self.assertTrue(archived.batch_ref.startswith('RET-'))
        self.assertEqual(archived.employee_id.id, self.staff_emp.id)

        # Immutability checks on audit.log.archive
        with self.assertRaises(ValidationError):
            archived.write({'new_value': 'tampered'})
        with self.assertRaises(ValidationError):
            archived.unlink()

        # Cron history recorded manual run
        hist = CronHistory.search([('trigger_type', '=', 'manual'), ('status', '=', 'success')], order='id desc', limit=1)
        self.assertTrue(hist)
        self.assertGreaterEqual(hist.records_processed, 1)

        # Scheduled cron execution logs trigger_type='scheduled'
        Archive._cron_archive_expired_logs()
        sched_hist = CronHistory.search([('trigger_type', '=', 'scheduled'), ('status', '=', 'success')], order='id desc', limit=1)
        self.assertTrue(sched_hist)

        # Archive All Active Logs Now (even unexpired recent logs before expiry date)
        cfg = self.env['audit.config'].sudo().get_config()
        cfg.action_archive_all_logs_now()
        self.assertFalse(recent_log.exists(), 'Unexpired recent log must be archived when forcing archive all.')
        self.assertTrue(Archive.search([('original_log_id', '=', recent_log.id)]))

        # Failed cron callback records traceback and status='failed'
        # (Catch directly instead of Odoo assertRaises so savepoint rollback does not undo the history record)
        def _boom():
            raise RuntimeError('Simulated retention failure')

        caught = False
        try:
            CronHistory.execute_tracked_job('Test Failing Job', _boom, trigger_type='manual')
        except RuntimeError:
            caught = True
        self.assertTrue(caught)
        failed = CronHistory.search([('name', '=', 'Test Failing Job'), ('status', '=', 'failed')], limit=1)
        self.assertTrue(failed)
        self.assertIn('Simulated retention failure', failed.traceback)

    # ── Feature 2: Consolidated SQL Report, PDF & Excel Export ──
    def test_02_consolidated_report_sql_pdf_excel(self):
        AuditLog = self.env['audit.log'].sudo()
        Archive = self.env['audit.log.archive'].sudo()

        old_log = AuditLog.sudo_create_log([{
            'event_type': 'data_change',
            'module': 'hr',
            'model_name': 'hr.employee',
            'model_description': 'Employee',
            'res_id': self.staff_emp.id,
            'res_name': 'Archived Event Row',
            'operation': 'write',
            'old_value': 'A',
            'new_value': 'B',
            'user_id': self.staff_user.id,
            'user_name': self.staff_user.name,
        }])
        self.env.cr.execute(
            "UPDATE audit_log SET create_date = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(days=500), old_log.id),
        )
        Archive.archive_expired_logs(retention_days=365, trigger_type='manual')

        curr_log = AuditLog.sudo_create_log([{
            'event_type': 'profile_confirmation',
            'module': 'audit_trail',
            'model_name': 'audit.profile.confirmation',
            'model_description': 'Profile Confirmation',
            'res_id': 99,
            'res_name': 'Current Event Row',
            'operation': 'confirm',
            'new_value': 'Confirmed',
            'user_id': self.staff_user.id,
            'user_name': self.staff_user.name,
        }])

        Unified = self.env['audit.log.unified.report'].sudo()
        self.assertTrue(Unified.search([('original_log_id', '=', old_log.id), ('source', '=', 'archived')]))
        self.assertTrue(Unified.search([('original_log_id', '=', curr_log.id), ('source', '=', 'current')]))

        Wizard = self.env['audit.report.wizard'].with_user(self.manager_user)
        wiz_both = Wizard.create({
            'employee_ids': [(6, 0, [self.staff_emp.id])],
            'source': 'both',
        })
        data_both = wiz_both._get_report_data()
        sources = {r['source'] for r in data_both['detail_rows']}
        self.assertIn('Current', sources)
        self.assertIn('Archived', sources)
        self.assertTrue(data_both['by_event_type'])
        self.assertTrue(data_both['by_employee'])

        wiz_arch = Wizard.create({
            'employee_ids': [(6, 0, [self.staff_emp.id])],
            'source': 'archived',
        })
        data_arch = wiz_arch._get_report_data()
        self.assertTrue(all(r['source'] == 'Archived' for r in data_arch['detail_rows']))

        # Excel (.xlsx) export
        xlsx_bytes, filename = wiz_both._build_excel_bytes()
        self.assertTrue(filename.endswith('.xlsx'))
        self.assertTrue(xlsx_bytes.startswith(b'PK'))
        self.assertGreater(len(xlsx_bytes), 1000)

        # PDF export via _build_pdf_bytes() (works with wkhtmltopdf or ReportLab fallback)
        pdf_action = wiz_both.action_export_pdf()
        self.assertEqual(pdf_action.get('type'), 'ir.actions.act_url')
        pdf_bytes, pdf_name = wiz_both._build_pdf_bytes()
        self.assertTrue(pdf_name.endswith('.pdf'))
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))

        # View on Page renders preview_html directly on wizard
        wiz_both.action_view_on_page()
        self.assertTrue(wiz_both.has_preview)
        self.assertIn('BUNNA BANK S.C.', wiz_both.preview_html)
        self.assertIn('Totals by Event Type', wiz_both.preview_html)

        # Mutual employee <-> user auto-fill & lock mode
        wiz_emp = Wizard.new({'employee_ids': [(6, 0, [self.staff_emp.id])]})
        wiz_emp._onchange_employee_ids()
        self.assertEqual(wiz_emp.user_ids.ids, [self.staff_user.id])
        self.assertEqual(wiz_emp.lock_mode, 'lock_users')
        wiz_emp.employee_ids = [(5, 0, 0)]
        wiz_emp._onchange_employee_ids()
        self.assertEqual(wiz_emp.lock_mode, 'none')
        self.assertFalse(wiz_emp.user_ids)

        wiz_usr = Wizard.new({'user_ids': [(6, 0, [self.staff_user.id])]})
        wiz_usr._onchange_user_ids()
        self.assertEqual(wiz_usr.employee_ids.ids, [self.staff_emp.id])
        self.assertEqual(wiz_usr.lock_mode, 'lock_employees')

    # ── Feature 4: Module Lifecycle Auditing (ir.module.module) ──
    def test_04_module_lifecycle_auditing(self):
        IrModule = self.env['ir.module.module'].sudo()
        AuditLog = self.env['audit.log'].sudo()

        uninstalled_mod = IrModule.create({
            'name': 'audit_dummy_lifecycle_mod',
            'shortdesc': 'Dummy Lifecycle Test Module',
            'state': 'uninstalled',
            'latest_version': '19.0.1.0.0',
        })

        # Simulate install -> upgrade -> uninstall action hooks
        uninstalled_mod.with_user(self.manager_user).sudo().button_install()
        log_inst = AuditLog.search([
            ('event_type', '=', 'module_lifecycle'),
            ('module', '=', uninstalled_mod.name),
            ('operation', '=', 'install'),
        ], order='id desc', limit=1)
        self.assertTrue(log_inst)
        self.assertEqual(log_inst.state_before, 'uninstalled')
        self.assertEqual(log_inst.state_after, 'to install')

        uninstalled_mod.write({'state': 'installed'})
        uninstalled_mod.with_user(self.manager_user).sudo().button_upgrade()
        log_upg = AuditLog.search([
            ('event_type', '=', 'module_lifecycle'),
            ('module', '=', uninstalled_mod.name),
            ('operation', '=', 'upgrade'),
        ], order='id desc', limit=1)
        self.assertTrue(log_upg)
        self.assertEqual(log_upg.state_after, 'to upgrade')

        uninstalled_mod.write({'state': 'installed'})
        uninstalled_mod.with_user(self.manager_user).sudo().button_uninstall()
        log_uninst = AuditLog.search([
            ('event_type', '=', 'module_lifecycle'),
            ('module', '=', uninstalled_mod.name),
            ('operation', '=', 'uninstall'),
        ], order='id desc', limit=1)
        self.assertTrue(log_uninst)
        self.assertEqual(log_uninst.state_after, 'to remove')

    # ── Feature 6: Profile Data Extraction, Confirmation, Discrepancy & Chat Push ──
    def test_06_profile_validation_and_chat_notifications(self):
        Confirmation = self.env['audit.profile.confirmation'].sudo()
        AuditLog = self.env['audit.log'].sudo()

        # Before privacy policy acceptance, profile validation must NOT be enforced
        self.env['ir.config_parameter'].sudo().set_param('audit.privacy_policy_enabled', 'True')
        self.env['ir.config_parameter'].sudo().set_param('audit.profile_validation_enabled', 'True')
        self.staff_user.sudo().write({'privacy_policy_accepted': False})
        self.assertFalse(self.staff_user.needs_profile_validation_confirmation())

        # After privacy policy acceptance, profile validation IS enforced
        self.env['audit.privacy.acceptance'].sudo().record_user_decision(self.staff_user, accepted=True, ip_address='127.0.0.1')
        self.assertTrue(self.staff_user.needs_profile_validation_confirmation())

        profile_data = Confirmation.get_employee_profile_data(self.staff_emp)
        self.assertEqual(profile_data['employee_name'], 'Abebe Bikila')
        self.assertIn('Internal Audit Compliance', profile_data['department'])

        rec = Confirmation.get_or_create_for_employee(self.staff_emp)
        self.assertEqual(rec.status, 'pending')

        # Push chat reminder while pending
        self.env['ir.config_parameter'].sudo().set_param('audit.profile_chat_push_enabled', 'True')
        push_res = Confirmation.push_pending_chat_notifications(
            trigger_type='manual',
            employee_ids=[self.staff_emp.id],
        )
        self.assertGreaterEqual(push_res['records_processed'], 1)
        self.assertGreaterEqual(rec.notification_count, 1)
        self.assertTrue(rec.last_notified_date)

        # Configure Discrepancy Escalation Recipient & Post-Update Confirmation content
        cfg = self.env['audit.config'].sudo().get_config()
        cfg.write({
            'audit_discrepancy_recipient_ids': [(6, 0, [self.manager_emp.id])],
            'audit_profile_confirmation_title': 'First Visit Verification',
            'audit_profile_confirmation_intro': '<p>First-time verification message.</p>',
            'audit_profile_revalidation_title': 'Updated Profile Re-Verification',
            'audit_profile_revalidation_intro': '<p>Your profile was updated after resolution.</p>',
        })

        # First visit shows standard confirmation content
        pdata_first = Confirmation.get_employee_profile_data(self.staff_emp, confirmation=rec)
        self.assertFalse(pdata_first['is_second_visit'])
        self.assertEqual(pdata_first['confirmation_title'], 'First Visit Verification')

        # Submit discrepancy and verify configured recipient receives Discuss chat message with record link
        msg_count_before = self.env['mail.message'].sudo().search_count([
            ('model', '=', 'discuss.channel'),
            ('body', 'ilike', 'Profile Data Discrepancy Reported'),
        ])
        rec.submit_confirmation(confirmed=False, discrepancy_notes='Incorrect operating unit assignment', ip_address='10.1.1.5')
        self.assertEqual(rec.status, 'discrepancy')
        self.assertFalse(self.staff_user.needs_profile_validation_confirmation())

        disc_log = AuditLog.search([
            ('event_type', '=', 'profile_discrepancy'),
            ('employee_id', '=', self.staff_emp.id),
            ('operation', '=', 'discrepancy'),
        ], order='id desc', limit=1)
        self.assertTrue(disc_log)
        self.assertIn('Incorrect operating unit assignment', disc_log.new_value)

        esc_log = AuditLog.search([
            ('event_type', '=', 'profile_discrepancy'),
            ('employee_id', '=', self.staff_emp.id),
            ('operation', '=', 'write'),
        ], order='id desc', limit=1)
        self.assertTrue(esc_log)
        self.assertIn(self.manager_user.name, esc_log.new_value)

        msg_count_after = self.env['mail.message'].sudo().search_count([
            ('model', '=', 'discuss.channel'),
            ('body', 'ilike', 'Profile Data Discrepancy Reported'),
        ])
        self.assertGreater(msg_count_after, msg_count_before)
        latest_esc_msg = self.env['mail.message'].sudo().search([
            ('model', '=', 'discuss.channel'),
            ('body', 'ilike', f'id={rec.id}&amp;model=audit.profile.confirmation'),
        ], limit=1)
        self.assertTrue(latest_esc_msg)

        # Resolve & Notify Employee resets status to pending re-confirmation, logs event, sends DM, and switches to post-update copy
        rec.with_user(self.manager_user).sudo().action_resolve_and_notify_employee()
        self.assertEqual(rec.status, 'pending')
        self.assertTrue(rec.discrepancy_resolved)
        self.assertTrue(rec.is_post_update)
        self.assertTrue(rec.resolved_date)
        self.assertTrue(self.staff_user.needs_profile_validation_confirmation())

        emp_notified_msg = self.env['mail.message'].sudo().search([
            ('model', '=', 'discuss.channel'),
            ('body', 'ilike', 'employee data has been updated'),
        ], limit=1)
        self.assertTrue(emp_notified_msg)

        pdata_second = Confirmation.get_employee_profile_data(self.staff_emp, confirmation=rec)
        self.assertTrue(pdata_second['is_second_visit'])
        self.assertEqual(pdata_second['confirmation_title'], 'Updated Profile Re-Verification')
        self.assertIn('Your profile was updated after resolution', pdata_second['confirmation_intro'])

        # Reset cycle via Settings action and confirm data is correct
        settings = self.env['res.config.settings'].sudo().create({})
        settings.action_reset_profile_confirmation_cycle()
        new_cycle = Confirmation._get_current_cycle()
        self.assertGreaterEqual(new_cycle, 2)
        self.assertTrue(self.staff_user.needs_profile_validation_confirmation())

        new_rec = Confirmation.get_or_create_for_employee(self.staff_emp, cycle=new_cycle)
        # Discrepancy-reported state IS eligible for chat reminder
        new_rec.submit_confirmation(confirmed=False, discrepancy_notes='Check grade level', ip_address='10.1.1.5')
        self.assertEqual(new_rec.status, 'discrepancy')
        push_disc = Confirmation.push_pending_chat_notifications(
            trigger_type='manual',
            employee_ids=[self.staff_emp.id],
        )
        self.assertEqual(push_disc['records_processed'], 1)

        # Resolve then confirm; once confirmed, NO chat reminder may be sent
        new_rec.with_user(self.manager_user).sudo().action_resolve_and_notify_employee()
        new_rec.submit_confirmation(confirmed=True, ip_address='10.1.1.5')
        self.assertEqual(new_rec.status, 'confirmed')
        self.assertFalse(self.staff_user.needs_profile_validation_confirmation())
        notifs_before = new_rec.notification_count
        push_conf = Confirmation.push_pending_chat_notifications(
            trigger_type='manual',
            employee_ids=[self.staff_emp.id],
        )
        self.assertEqual(push_conf['records_processed'], 0)
        new_rec.action_send_chat_reminder()
        self.assertEqual(new_rec.notification_count, notifs_before)

    # ── Feature 7 & 8: Coffee Dashboard, Compliance KPIs, Standalone Config, Cron Controls & Menu Visibility ──
    def test_07_coffee_dashboard_and_ui_assets(self):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        scss_path = os.path.join(base_dir, 'static', 'src', 'scss', 'audit_dashboard.scss')
        self.assertTrue(os.path.exists(scss_path))
        with open(scss_path, 'r', encoding='utf-8') as f:
            scss = f.read()
        for hex_color in ('#3B2F2F', '#A07855', '#D4B996', '#FDFBF7'):
            self.assertIn(hex_color, scss)

        icon_path = os.path.join(base_dir, 'static', 'description', 'icon.png')
        self.assertTrue(os.path.exists(icon_path))

        # Standalone Settings UI opens audit.config (not General Settings)
        cfg_action = self.env['audit.config'].action_open_audit_config()
        self.assertEqual(cfg_action.get('res_model'), 'audit.config')
        cfg = self.env['audit.config'].get_config()
        self.assertTrue(cfg.audit_exclude_odoobot_logs)
        self.assertTrue(cfg.audit_profile_field_ids)

        # Configurable profile confirmation title/intro & dynamic fields
        cfg.write({
            'audit_profile_confirmation_title': 'Bunna Custom Profile Verification',
            'audit_profile_confirmation_intro': '<p>Verify your official HR fields carefully.</p>',
        })
        pdata = self.env['audit.profile.confirmation'].get_employee_profile_data(self.staff_emp)
        self.assertEqual(pdata['confirmation_title'], 'Bunna Custom Profile Verification')
        self.assertIn('Verify your official HR fields carefully', pdata['confirmation_intro'])
        self.assertTrue(pdata['dynamic_fields'])

        # Dashboard Expected vs Accepted/Confirmed KPIs
        kpis = self.env['audit.profile.confirmation'].get_dashboard_compliance_kpis()
        self.assertGreaterEqual(kpis['expected_employees'], 2)
        self.assertIn('privacy_accepted_employees', kpis)
        self.assertIn('profile_confirmed_employees', kpis)

        # Scheduled Cron Job view actions & toggle
        cron_job = self.env.ref('audit_trail.ir_cron_audit_log_retention')
        orig_active = cron_job.active
        cron_job.action_toggle_cron_active()
        self.assertEqual(cron_job.active, not orig_active)
        cron_job.action_toggle_cron_active()
        self.assertEqual(cron_job.active, orig_active)
        hist_act = cron_job.action_view_cron_history()
        self.assertEqual(hist_act.get('res_model'), 'audit.cron.history')

        # Overall Scheduled Cron Jobs action includes all system crons (domain = [])
        cron_act = self.env.ref('audit_trail.action_audit_cron_jobs')
        self.assertEqual(cron_act.domain, '[]')
        all_crons_count = self.env['ir.cron'].sudo().with_context(active_test=False).search_count([])
        self.assertGreater(all_crons_count, 2)

        # Audit root menu is hidden from regular employees (only Audit Viewers/Managers)
        root_menu = self.env.ref('audit_trail.menu_audit_root')
        self.assertEqual(root_menu.group_ids.ids, [self.viewer_group.id])

        self.assertTrue(self.env.ref('audit_trail.action_audit_dashboard_client'))
        self.assertTrue(self.env.ref('audit_trail.action_audit_help_client'))
        help_menu = self.env.ref('audit_trail.menu_audit_help')
        self.assertEqual(help_menu.parent_id, self.env.ref('audit_trail.menu_audit_config'))
        self.assertTrue(os.path.exists(os.path.join(base_dir, 'static', 'src', 'js', 'audit_help.js')))
        self.assertTrue(os.path.exists(os.path.join(base_dir, 'static', 'src', 'xml', 'audit_help.xml')))
        self.assertTrue(self.env.ref('audit_trail.menu_audit_history'))
        self.assertTrue(self.env.ref('audit_trail.menu_audit_privacy_acceptances'))
        self.assertTrue(self.env.ref('audit_trail.menu_audit_profile_status'))
        self.assertTrue(self.env.ref('audit_trail.menu_audit_cron_history'))

    def test_08_ui_enhancements_access_and_discrepancy_fields(self):
        Confirmation = self.env['audit.profile.confirmation']
        # 1. action_sync_employee_statuses accepts positional & keyword args from header buttons
        sync_res = Confirmation.action_sync_employee_statuses([])
        self.assertEqual(sync_res.get('type'), 'ir.actions.client')

        # 2. Configurable Base64 logos & header button removal on audit.config
        cfg = self.env['audit.config'].sudo().get_config()
        self.assertTrue(cfg.audit_privacy_policy_logo)
        self.assertTrue(cfg.audit_profile_confirmation_logo)
        self.assertTrue(cfg.get_logo_data_uri('privacy').startswith('data:image/'))
        self.assertTrue(cfg.get_logo_data_uri('profile').startswith('data:image/'))

        cfg_view = self.env.ref('audit_trail.view_audit_config_form')
        self.assertNotIn('header>\n                    <button name="action_push_profile_chat_notifications"', cfg_view.arch_db)
        self.assertNotIn('<button name="action_push_profile_chat_notifications"\n                            string="Push Chat Notifications Now"\n                            type="object"\n                            class="btn-secondary"', cfg_view.arch_db)

        # 3. Clean Audit Log Detail View, Compact List Views & Report Wizard Discard / Open behavior
        log_view = self.env.ref('audit_trail.view_audit_log_form')
        self.assertIn('Before / After Value Diff', log_view.arch_db)
        log_list = self.env.ref('audit_trail.view_audit_log_list')
        self.assertIn('o_audit_compact_list', log_list.arch_db)
        self.assertIn('name="old_value" string="Old Value" optional="hide"', log_list.arch_db)
        arch_list = self.env.ref('audit_trail.view_audit_log_archive_list')
        self.assertIn('o_audit_compact_list', arch_list.arch_db)
        self.assertIn('name="batch_ref" string="Batch Ref" optional="hide"', arch_list.arch_db)

        open_act = self.env['audit.report.wizard'].with_user(self.manager_user).action_open_report_wizard()
        self.assertTrue(open_act.get('res_id'))
        self.assertEqual(open_act.get('target'), 'current')
        wiz = self.env['audit.report.wizard'].with_user(self.manager_user).browse(open_act['res_id'])
        discard_act = wiz.action_discard_wizard()
        self.assertTrue(discard_act.get('type'))
        self.assertNotEqual(discard_act.get('type'), 'ir.actions.act_window_close')

        # 4. Dashboard Cron Summary (running, upcoming, active, failed)
        now = fields.Datetime.now()
        running_hist = self.env['audit.cron.history'].sudo().create({
            'name': 'Test Running Audit Job',
            'trigger_type': 'manual',
            'start_time': now,
            'status': 'running',
        })
        retention_cron = self.env.ref('audit_trail.ir_cron_audit_log_retention')
        orig_nextcall = retention_cron.nextcall
        retention_cron.sudo().write({'nextcall': now + timedelta(minutes=5)})
        try:
            cron_summary = self.env['audit.cron.history'].with_user(self.manager_user).get_dashboard_cron_summary(15)
            self.assertEqual(cron_summary['upcoming_window_label'], '15 Min')
            self.assertGreaterEqual(cron_summary['active_cron_count'], 1)
            self.assertGreaterEqual(cron_summary['running_count'], 1)
            self.assertTrue(any(r['id'] == running_hist.id for r in cron_summary['running_crons']))
            self.assertGreaterEqual(cron_summary['upcoming_count'], 1)
            self.assertTrue(any(u['id'] == retention_cron.id for u in cron_summary['upcoming_crons']))
            self.assertEqual(len(cron_summary['upcoming_cron_ids']), cron_summary['upcoming_count'])
            self.assertIn(retention_cron.id, cron_summary['upcoming_cron_ids'])
            self.assertIsInstance(cron_summary['failed_cron_ids'], list)

            upcoming_act = self.env['audit.cron.history'].with_user(self.manager_user).action_open_cron_jobs(
                [['id', 'in', cron_summary['upcoming_cron_ids']]],
                'Due Within Next 15 Min',
            )
            self.assertEqual(upcoming_act['domain'], [['id', 'in', cron_summary['upcoming_cron_ids']]])
            single_act = self.env['audit.cron.history'].with_user(self.manager_user).action_open_cron_jobs(
                None, retention_cron.name, retention_cron.id
            )
            self.assertEqual(single_act['res_id'], retention_cron.id)
            self.assertEqual(single_act['view_mode'], 'form')

            retention_cron.sudo().write({'nextcall': now + timedelta(hours=3)})
            summary_60m = self.env['audit.cron.history'].with_user(self.manager_user).get_dashboard_cron_summary(60)
            self.assertEqual(summary_60m['upcoming_window_label'], '1 Hour')
            self.assertFalse(any(u['id'] == retention_cron.id for u in summary_60m['upcoming_crons']))

            summary_24h = self.env['audit.cron.history'].with_user(self.manager_user).get_dashboard_cron_summary(1440)
            self.assertEqual(summary_24h['upcoming_window_label'], '1 Day')
            self.assertGreater(summary_24h['upcoming_count'], summary_60m['upcoming_count'])
            self.assertTrue(any(u['id'] == retention_cron.id for u in summary_24h['upcoming_crons']))

            summary_2d = self.env['audit.cron.history'].with_user(self.manager_user).get_dashboard_cron_summary(2880)
            self.assertEqual(summary_2d['upcoming_window_label'], '2 Days')
        finally:
            retention_cron.sudo().write({'nextcall': orig_nextcall})
            running_hist.sudo().write({'status': 'success', 'end_time': now})

        # 5. Multi-select discrepancy fields + readable clickable links
        cfg.write({'audit_discrepancy_recipient_ids': [(6, 0, [self.manager_emp.id])]})
        rec = Confirmation.sudo().get_or_create_for_employee(self.staff_emp)
        dept_field = self.env['ir.model.fields'].sudo().search([
            ('model_id.model', '=', 'hr.employee'),
            ('name', '=', 'department_id'),
        ], limit=1)
        rec.submit_confirmation(
            confirmed=False,
            discrepancy_notes='Department and salary need update',
            discrepancy_field_ids=[dept_field.id],
            discrepancy_field_names=['salary'],
            ip_address='10.0.0.15',
        )
        self.assertIn(dept_field.id, rec.discrepancy_field_ids.ids)
        self.assertIn('Department', rec.discrepancy_field_labels)
        self.assertIn('Basic Salary / Wage', rec.discrepancy_field_labels)

        reminder_html = rec._build_chat_reminder_html()
        self.assertIn('Please click here to open and confirm your profile', reminder_html)
        self.assertNotIn('>/audit/profile_confirmation<', reminder_html)

        esc_msg = self.env['mail.message'].sudo().search([
            ('model', '=', 'discuss.channel'),
            ('body', 'ilike', f'id={rec.id}&amp;model=audit.profile.confirmation'),
        ], order='id desc', limit=1)
        self.assertTrue(esc_msg)
        self.assertIn('Basic Salary / Wage', esc_msg.body)
        self.assertIn('Please click here to open Profile Confirmation Record', esc_msg.body)

        # 6. Audit Viewer is strictly read-only on non-report records
        viewer_user = self.env['res.users'].sudo().create({
            'name': 'Audit Viewer RO Test',
            'login': 'audit_viewer_ro_test',
            'email': 'audit_viewer_ro@bunnabanksc.com',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.viewer_group.id,
            ])],
        })
        # Can read logs, confirmations, archived records, and create report wizard
        self.assertGreaterEqual(self.env['audit.log'].with_user(viewer_user).search_count([]), 0)
        self.assertGreaterEqual(Confirmation.with_user(viewer_user).search_count([]), 1)
        viewer_wiz = self.env['audit.report.wizard'].with_user(viewer_user).create({'source': 'both'})
        self.assertTrue(viewer_wiz.id)
        # Cannot write other employee's profile confirmation or archived records
        with self.assertRaises(AccessError):
            rec.with_user(viewer_user).write({'discrepancy_notes': 'Tampered by viewer'})
        arch_rec = self.env['audit.archived.record'].sudo().create({
            'model_name': 'hr.department',
            'model_description': 'Department',
            'module': 'hr',
            'res_id': self.dept.id,
            'res_name': self.dept.name,
        })
        with self.assertRaises(AccessError):
            arch_rec.with_user(viewer_user).write({'active': False})

    def test_09_config_model_auditing_and_sync_notification(self):
        AuditRule = self.env['audit.rule'].sudo()
        AuditLog = self.env['audit.log'].sudo()

        # 1. Configuration models are included in audit rules (and ensured on install/upgrade & sync)
        AuditRule._ensure_config_audit_rules()
        for mname in ('audit.config', 'audit.rule', 'audit.delete.policy'):
            rule = AuditRule.search([('model_name', '=', mname)], limit=1)
            self.assertTrue(rule, f'Audit rule must exist for {mname}')
            self.assertTrue(rule.active)

        # Removing one config rule and calling _sync_models_internal re-creates it
        cfg_rule = AuditRule.search([('model_name', '=', 'audit.config')], limit=1)
        cfg_rule.unlink()
        AuditRule._sync_models_internal()
        self.assertTrue(AuditRule.search([('model_name', '=', 'audit.config')], limit=1))

        # 2. action_sync_models returns display_notification without a full-page reload 'next' action
        sync_act = AuditRule.action_sync_models()
        self.assertEqual(sync_act.get('type'), 'ir.actions.client')
        self.assertEqual(sync_act.get('tag'), 'display_notification')
        self.assertNotIn('next', sync_act.get('params', {}))

        # 3. _get_active_rule enables auditing on config models while blocking log/archive tables
        from ..models.base_patch import _get_active_rule
        from ..models.audit_delete_policy import invalidate_delete_policy_cache
        invalidate_delete_policy_cache(self.env)
        clean_env = self.env(user=self.manager_user.id, context={**self.env.context, 'test_enable': False})
        self.assertTrue(_get_active_rule(clean_env, 'audit.config'))
        self.assertTrue(_get_active_rule(clean_env, 'audit.rule'))
        self.assertTrue(_get_active_rule(clean_env, 'audit.delete.policy'))
        self.assertIsNone(_get_active_rule(clean_env, 'audit.log'))
        self.assertIsNone(_get_active_rule(clean_env, 'audit.log.archive'))

        # 4. Writing to audit.config and creating/writing/unlinking audit.rule logs changes to audit.log
        cfg = self.env['audit.config'].with_env(clean_env).sudo().get_config()
        orig_days = cfg.audit_retention_days
        new_days = orig_days + 5
        cfg.with_env(clean_env).write({'audit_retention_days': new_days})
        cfg_log = AuditLog.search([
            ('model_name', '=', 'audit.config'),
            ('operation', '=', 'write'),
            ('field_name', '=', 'audit_retention_days'),
            ('new_value', '=', str(new_days)),
        ], order='id desc', limit=1)
        self.assertTrue(cfg_log)
        cfg.with_env(clean_env).write({'audit_retention_days': orig_days})

        # Test create/write/unlink on audit.rule using an un-ruled model
        dummy_model = self.env['ir.model'].sudo().search([('model', '=', 'ir.ui.view')], limit=1)
        self.assertTrue(dummy_model)
        existing_dummy_rule = AuditRule.search([('model_id', '=', dummy_model.id)], limit=1)
        if existing_dummy_rule:
            existing_dummy_rule.unlink()
        test_rule = AuditRule.with_env(clean_env).create({
            'name': 'Test Config Audit Rule',
            'model_id': dummy_model.id,
        })
        self.assertTrue(AuditLog.search([
            ('model_name', '=', 'audit.rule'),
            ('res_id', '=', test_rule.id),
            ('operation', '=', 'create'),
        ], limit=1))
        test_rule.with_env(clean_env).write({'log_write': False})
        self.assertTrue(AuditLog.search([
            ('model_name', '=', 'audit.rule'),
            ('res_id', '=', test_rule.id),
            ('operation', '=', 'write'),
            ('field_name', '=', 'log_write'),
        ], limit=1))
        test_rule_id = test_rule.id
        test_rule.with_env(clean_env).unlink()
        self.assertTrue(AuditLog.search([
            ('model_name', '=', 'audit.rule'),
            ('res_id', '=', test_rule_id),
            ('operation', '=', 'unlink'),
        ], limit=1))

    def test_10_immutability_transaction_id_import_and_soft_reload(self):
        AuditLog = self.env['audit.log'].sudo()
        Archive = self.env['audit.log.archive'].sudo()
        Unified = self.env['audit.log.unified.report'].sudo()
        from ..models.base_patch import _get_active_rule, _is_line_model_or_parent_ctx, _is_audit_installed
        from ..models.audit_delete_policy import invalidate_delete_policy_cache

        self.assertTrue(_is_audit_installed(self.env))

        # 1. Active audit.log cannot be manually unlinked even by Audit Manager
        clean_env = self.env(user=self.manager_user.id, context={**self.env.context, 'test_enable': False})
        cfg = self.env['audit.config'].with_env(clean_env).sudo().get_config()
        orig_days = cfg.audit_retention_days
        cfg.with_env(clean_env).write({'audit_retention_days': orig_days + 7, 'audit_exclude_odoobot_logs': False})
        logs = AuditLog.search([
            ('model_name', '=', 'audit.config'),
            ('operation', '=', 'write'),
        ], order='id desc', limit=2)
        self.assertEqual(len(logs), 2)
        self.assertTrue(logs[0].transaction_id)
        self.assertEqual(logs[0].transaction_id, logs[1].transaction_id)

        with self.assertRaises(AccessError):
            logs[0].with_user(self.manager_user).unlink()

        # Restoring config & verifying transaction_id persists across archival + unified SQL view
        cfg.with_env(clean_env).write({'audit_retention_days': orig_days, 'audit_exclude_odoobot_logs': True})
        tx_val = logs[0].transaction_id
        Archive.archive_all_logs_now(trigger_type='manual')
        arch = Archive.search([('original_log_id', '=', logs[0].id)], limit=1)
        self.assertTrue(arch)
        self.assertEqual(arch.transaction_id, tx_val)
        uni = Unified.search([('original_log_id', '=', logs[0].id), ('source', '=', 'archived')], limit=1)
        self.assertTrue(uni)
        self.assertEqual(uni.transaction_id, tx_val)

        # 2. Import auditing toggle: audited by default, skipped only when audit.exclude_import_logs is True
        import_env = self.env(user=self.manager_user.id, context={**self.env.context, 'test_enable': False, 'import_file': True})
        self.env['ir.config_parameter'].sudo().set_param('audit.exclude_import_logs', 'False')
        invalidate_delete_policy_cache(self.env)
        self.assertTrue(_get_active_rule(import_env, 'audit.config'))
        self.env['ir.config_parameter'].sudo().set_param('audit.exclude_import_logs', 'True')
        invalidate_delete_policy_cache(self.env)
        self.assertIsNone(_get_active_rule(import_env, 'audit.config'))
        self.env['ir.config_parameter'].sudo().set_param('audit.exclude_import_logs', 'False')
        invalidate_delete_policy_cache(self.env)

        # 3. Parent-write context only treats actual child models (with M2O to parent) as line deletes
        unrelated_recs = self.env['res.partner'].sudo()
        self.assertFalse(_is_line_model_or_parent_ctx(unrelated_recs, {'audit_parent_write_model': 'hr.department'}))
        child_recs = self.env['hr.employee'].sudo()
        self.assertTrue(_is_line_model_or_parent_ctx(child_recs, {'audit_parent_write_model': 'hr.department'}))

        # 4. Remaining notification actions use soft_reload (not full browser reload)
        sync_mod_act = self.env['audit.delete.policy'].action_sync_modules()
        self.assertEqual(sync_mod_act.get('params', {}).get('next', {}).get('tag'), 'soft_reload')
        sync_emp_act = self.env['audit.profile.confirmation'].action_sync_employee_statuses()
        self.assertEqual(sync_emp_act.get('params', {}).get('next', {}).get('tag'), 'soft_reload')


@tagged('post_install', '-at_install', 'audit_trail')
class TestAuditHttpGates(HttpCase):

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].sudo().set_param('audit.privacy_policy_enabled', 'True')
        self.env['ir.config_parameter'].sudo().set_param('audit.privacy_policy_version', '1.0')
        self.env['ir.config_parameter'].sudo().set_param('audit.profile_validation_enabled', 'True')

        self.dept = self.env['hr.department'].sudo().create({'name': 'Retail Banking'})
        self.user = self.env['res.users'].sudo().create({
            'name': 'HTTP Gate User',
            'login': 'http_gate_user',
            'password': 'http_gate_user_pass_123',
            'email': 'http_gate_user@bunnabanksc.com',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        self.emp = _create_test_employee(self.env, 'Kebede Michael', self.user, department=self.dept)

    def _get_csrf(self, html_text):
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
        return match.group(1) if match else ''

    def test_05_http_privacy_gate_and_profile_gate(self):
        self.authenticate('http_gate_user', 'http_gate_user_pass_123')

        # 1. Accessing /web must block and redirect to /audit/privacy_policy
        res = self.url_open('/web', allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        self.assertIn('/audit/privacy_policy', res.headers.get('Location', ''))

        # 1b. Direct RPC call while privacy policy is not accepted must be denied
        rpc_res = self.url_open(
            '/web/dataset/call_kw/res.partner/search_read',
            data='{"jsonrpc":"2.0","method":"call","params":{"model":"res.partner","method":"search_read","args":[[]],"kwargs":{"limit":1}},"id":1}',
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(rpc_res.status_code, 200)
        self.assertIn('Privacy Policy acceptance is required', rpc_res.text)

        # 2. Privacy gate page renders Accept & Continue and Decline & Logout + spinner + configured logo + scroll-end gate
        gate = self.url_open('/audit/privacy_policy')
        self.assertEqual(gate.status_code, 200)
        self.assertIn('Accept & Continue', gate.text)
        self.assertIn('Decline & Logout', gate.text)
        self.assertIn('bb_privacy_loading_overlay', gate.text)
        self.assertIn('bb-privacy-card', gate.text)
        self.assertIn('bb_privacy_end_sentinel', gate.text)
        self.assertIn('bb_privacy_accept_input', gate.text)
        self.assertIn('bb_privacy_accept_btn', gate.text)
        self.assertIn('data:image/', gate.text)

        csrf = self._get_csrf(gate.text)
        # 3. Accept policy -> proceeds to /audit/profile_confirmation
        acc = self.url_open(
            '/audit/privacy_policy/accept',
            data={'csrf_token': csrf},
            allow_redirects=False,
        )
        self.assertIn(acc.status_code, (302, 303))
        self.assertIn('/audit/profile_confirmation', acc.headers.get('Location', ''))

        self.user.invalidate_recordset()
        self.assertTrue(self.user.privacy_policy_accepted)
        self.assertEqual(self.user.privacy_policy_version, '1.0')

        # 4. Accessing /web before profile confirmation redirects to /audit/profile_confirmation
        res2 = self.url_open('/web', allow_redirects=False)
        self.assertIn(res2.status_code, (302, 303))
        self.assertIn('/audit/profile_confirmation', res2.headers.get('Location', ''))

        # 5. Profile Confirmation page renders employee profile values, spinner, logo, and multi-select discrepancy fields
        prof = self.url_open('/audit/profile_confirmation')
        self.assertEqual(prof.status_code, 200)
        self.assertIn('Kebede Michael', prof.text)
        self.assertIn('Confirm Data is Correct', prof.text)
        self.assertIn('bb_profile_loading_overlay', prof.text)
        self.assertIn('bb_discrepancy_fields_widget', prof.text)
        self.assertIn('data:image/', prof.text)

        csrf2 = self._get_csrf(prof.text)
        # 5a. Submitting discrepancy without selecting at least one incorrect field must fail validation
        disc_missing_fields = self.url_open(
            '/audit/profile_confirmation/submit',
            data={'csrf_token': csrf2, 'decision': 'discrepancy', 'discrepancy_notes': 'Salary is wrong'},
            allow_redirects=False,
        )
        self.assertEqual(disc_missing_fields.status_code, 200)
        self.assertIn('Please select at least one incorrect profile field', disc_missing_fields.text)
        self.assertIn('Salary is wrong', disc_missing_fields.text)
        rec_pending = self.env['audit.profile.confirmation'].sudo().get_or_create_for_employee(self.emp)
        self.assertEqual(rec_pending.status, 'pending')

        # 5b. Submitting discrepancy WITH at least one selected field succeeds
        disc_with_field = self.url_open(
            '/audit/profile_confirmation/submit',
            data={
                'csrf_token': csrf2,
                'decision': 'discrepancy',
                'discrepancy_field_names': 'salary',
                'discrepancy_notes': 'Salary needs correction',
            },
            allow_redirects=False,
        )
        self.assertIn(disc_with_field.status_code, (302, 303))
        rec_disc = self.env['audit.profile.confirmation'].sudo().get_or_create_for_employee(self.emp)
        self.assertEqual(rec_disc.status, 'discrepancy')
        self.assertIn('Basic Salary / Wage', rec_disc.discrepancy_field_labels)

        # Confirm profile via POST
        prof_again = self.url_open('/audit/profile_confirmation')
        csrf2_again = self._get_csrf(prof_again.text)
        conf_res = self.url_open(
            '/audit/profile_confirmation/submit',
            data={'csrf_token': csrf2_again, 'decision': 'confirm'},
            allow_redirects=False,
        )
        self.assertIn(conf_res.status_code, (302, 303))
        self.assertIn('/odoo', conf_res.headers.get('Location', ''))

        # 6. Now /web loads normally without gate redirect!
        res3 = self.url_open('/web', allow_redirects=False)
        self.assertEqual(res3.status_code, 200)

        # 6b. Re-visiting /audit/profile_confirmation when already confirmed shows Already Confirmed + Date Confirmed and NO active decision buttons
        prof_confirmed = self.url_open('/audit/profile_confirmation')
        self.assertEqual(prof_confirmed.status_code, 200)
        self.assertIn('Already Confirmed', prof_confirmed.text)
        self.assertIn('Date Confirmed:', prof_confirmed.text)
        self.assertNotIn('Confirm Data is Correct', prof_confirmed.text)
        self.assertNotIn('Submit Discrepancy Notes', prof_confirmed.text)

        # Re-posting discrepancy cannot overwrite an already-confirmed cycle
        self.url_open(
            '/audit/profile_confirmation/submit',
            data={'csrf_token': csrf2, 'decision': 'discrepancy', 'discrepancy_notes': 'Should be ignored'},
            allow_redirects=False,
        )
        rec_after = self.env['audit.profile.confirmation'].sudo().get_or_create_for_employee(self.emp)
        self.assertEqual(rec_after.status, 'confirmed')

        # 7. Requiring privacy re-acceptance bumps version and blocks /web again
        settings = self.env['res.config.settings'].sudo().create({})
        settings.action_require_privacy_reacceptance()
        res4 = self.url_open('/web', allow_redirects=False)
        self.assertIn(res4.status_code, (302, 303))
        self.assertIn('/audit/privacy_policy', res4.headers.get('Location', ''))

        # 8. Decline & Logout logs decline and clears session
        gate2 = self.url_open('/audit/privacy_policy')
        csrf3 = self._get_csrf(gate2.text)
        dec = self.url_open(
            '/audit/privacy_policy/decline',
            data={'csrf_token': csrf3},
            allow_redirects=False,
        )
        self.assertIn(dec.status_code, (302, 303))
        self.assertIn('/web/login', dec.headers.get('Location', ''))
        declined_rec = self.env['audit.privacy.acceptance'].sudo().search([
            ('user_id', '=', self.user.id),
            ('status', '=', 'declined'),
        ], limit=1)
        self.assertTrue(declined_rec)

        # 9. Verify HTTP PDF & Excel report endpoints for Audit Viewer
        self.user.sudo().write({
            'group_ids': [(4, self.env.ref('audit_trail.group_audit_user').id)],
            'privacy_policy_accepted': True,
            'privacy_policy_version': self.env['ir.config_parameter'].sudo().get_param('audit.privacy_policy_version', '1.0'),
        })
        self.env['audit.profile.confirmation'].sudo().get_or_create_for_employee(self.emp).submit_confirmation(confirmed=True)
        if 'user.active.session' in self.env:
            self.env['user.active.session'].sudo().search([('user_id', '=', self.user.id)]).write({'is_active': False})
        self.authenticate('http_gate_user', 'http_gate_user_pass_123')
        wiz = self.env['audit.report.wizard'].with_user(self.user).create({'source': 'both', 'max_rows': 100})
        pdf_http = self.url_open(f'/audit_trail/report/pdf/{wiz.id}', timeout=60)
        self.assertEqual(pdf_http.status_code, 200)
        self.assertEqual(pdf_http.headers.get('Content-Type'), 'application/pdf')
        self.assertTrue(pdf_http.content.startswith(b'%PDF'))
        xls_http = self.url_open(f'/audit_trail/report/excel/{wiz.id}', timeout=60)
        self.assertEqual(xls_http.status_code, 200)
        self.assertTrue(xls_http.content.startswith(b'PK'))
