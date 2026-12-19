# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import AccessError, UserError, ValidationError

class BunnaNotificationManager(models.Model):
    """
    EM-NOTIF-001: Centralized Bank-wide Notification Management & Control Center.
    Enforces privacy, strictly isolates notifications to individual recipients across all modules,
    and prevents noise pollution from broadcast role groups and system email failure alerts.
    """
    _name = 'bunna.notification.manager'
    _description = 'Bank Notification Control Center'
    _rec_name = 'name'

    name = fields.Char(string='Configuration Name', default='Bunna Bank Central Notification Policy', required=True)
    active = fields.Boolean(string='Active', default=True)

    strict_personal_isolation = fields.Boolean(
        string='Strict Personal Isolation',
        default=True,
        help="When enabled, non-admin users only ever see notifications addressed directly to their individual "
             "partner profile across ALL modules (Planning/PBMS, Attendance, Leaves, Master Data, Recruitment, etc.)."
    )

    suppress_email_failures = fields.Boolean(
        string='Suppress Email Failure Alerts',
        default=True,
        help="When enabled, email/SMTP delivery failure notifications (e.g. 'Email Failure: Time Off') "
             "are hidden from business users and restricted to System Administrators."
    )

    auto_filter_group_broadcasts = fields.Boolean(
        string='Filter Broad Group Broadcasts',
        default=True,
        help="When a workflow notification has a direct assigned reviewer, manager, or owner, "
             "prevents broadcasting to every member of the role group."
    )

    total_unread_count = fields.Integer(
        string='Bank Unread Notifications',
        compute='_compute_notification_metrics',
        help="Total unread notifications currently pending in the bank database."
    )

    my_unread_count = fields.Integer(
        string='My Unread Notifications',
        compute='_compute_notification_metrics',
        help="Unread notifications for the currently logged-in user."
    )

    total_failure_count = fields.Integer(
        string='Total Email/Delivery Failures',
        compute='_compute_notification_metrics',
        help="Total failed/bounced delivery notifications in the system."
    )

    # ── Scheduled Mail & Notification Archiving Configuration ──
    archiving_enabled = fields.Boolean(
        string='Enable Scheduled Archiving',
        default=True,
        help="Automatically archive eligible mail messages and notifications on schedule.",
    )
    archive_retention_days = fields.Integer(
        string='Retention Period (Days)',
        default=0,
        help="Set to 0 to archive ALL active mail messages and notifications immediately when executed. "
             "Set > 0 to keep messages created within the last N days active.",
    )
    archive_batch_size = fields.Integer(
        string='Batch Size',
        default=1000,
        help="Number of mail.message records processed per transaction batch (10 to 5000).",
    )
    archive_max_batches_per_run = fields.Integer(
        string='Max Batches Per Run',
        default=0,
        help="Maximum batches per execution. Set to 0 (recommended) for unlimited batches so the entire "
             "eligible active table is moved to history in one run.",
    )
    archive_interval_number = fields.Integer(
        string='Archiving Frequency',
        default=1,
        help="Interval number synchronized with the Mail Archiving Cron Job.",
    )
    archive_interval_type = fields.Selection(
        [('hours', 'Hours'), ('days', 'Days'), ('weeks', 'Weeks')],
        string='Frequency Unit',
        default='days',
        help="Interval unit synchronized with the Mail Archiving Cron Job.",
    )
    archive_only_read_notifications = fields.Boolean(
        string='Protect Unread Notifications',
        default=False,
        help="When enabled, messages with unread notifications are kept active until read. "
             "Leave disabled to move both read and unread notifications into history.",
    )
    archive_exclude_discuss_channels = fields.Boolean(
        string='Protect Discuss Channel Chats',
        default=False,
        help="When enabled, live Discuss channel conversations are excluded from automatic archiving.",
    )
    archive_protect_pending_emails = fields.Boolean(
        string='Protect Outgoing / Pending Emails',
        default=False,
        help="When enabled, messages with outgoing mail.mail or 'ready'/'process' notifications remain active.",
    )
    archive_protect_pinned = fields.Boolean(
        string='Protect Pinned Messages',
        default=False,
        help="When enabled, pinned chatter messages remain active.",
    )

    archived_messages_total = fields.Integer(
        string='Archived Messages',
        compute='_compute_archive_metrics',
    )
    archived_notifications_total = fields.Integer(
        string='Archived Notifications',
        compute='_compute_archive_metrics',
    )
    last_archive_date = fields.Datetime(
        string='Last Archive Execution',
        compute='_compute_archive_metrics',
    )
    last_archive_status = fields.Char(
        string='Last Archive Status',
        compute='_compute_archive_metrics',
    )

    @api.constrains('archive_retention_days', 'archive_batch_size', 'archive_max_batches_per_run', 'archive_interval_number')
    def _check_archive_settings(self):
        for rec in self:
            if rec.archive_retention_days is not None and rec.archive_retention_days < 0:
                raise ValidationError(_("Retention Period (Days) cannot be negative (use 0 to archive all active messages)."))
            if rec.archive_batch_size is not None and (rec.archive_batch_size < 10 or rec.archive_batch_size > 5000):
                raise ValidationError(_("Batch Size must be between 10 and 5000."))
            if rec.archive_max_batches_per_run is not None and rec.archive_max_batches_per_run < 0:
                raise ValidationError(_("Max Batches Per Run cannot be negative (use 0 for unlimited)."))
            if rec.archive_interval_number is not None and rec.archive_interval_number < 1:
                raise ValidationError(_("Archiving Frequency must be at least 1."))

    @api.model
    def _register_hook(self):
        super()._register_hook()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_emp_custom_notif_mgr'))")
                if not self.env.cr.fetchone()[0]:
                    return
                self._ensure_full_sweep_defaults_once()
        except Exception:
            pass

    @api.model
    def _ensure_full_sweep_defaults_once(self):
        """One-time migration hook on module load/upgrade to enable full-sweep archiving defaults."""
        cr = self.env.cr
        cr.execute("""
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'bunna_notification_manager'
              AND column_name = 'archive_protect_pending_emails'
        """)
        if not cr.fetchone():
            return
        ICP = self.env['ir.config_parameter'].sudo()
        flag_key = 'hr_employee_custom.mail_archive_full_sweep_v1'
        if ICP.get_param(flag_key):
            return
        cfg = self.sudo().get_config()
        cfg.write({
            'archiving_enabled': True,
            'archive_retention_days': 0,
            'archive_batch_size': 1000,
            'archive_max_batches_per_run': 0,
            'archive_only_read_notifications': False,
            'archive_exclude_discuss_channels': False,
            'archive_protect_pending_emails': False,
            'archive_protect_pinned': False,
        })
        cfg._sync_archive_cron()
        ICP.set_param(flag_key, '1')

    def _sync_archive_cron(self):
        cron = self.env.ref('hr_employee_custom.ir_cron_archive_mail_messages', raise_if_not_found=False)
        if not cron:
            return
        cfg = self.sudo().get_config()
        if cfg:
            cron.sudo().write({
                'active': bool(cfg.archiving_enabled),
                'interval_number': max(1, int(cfg.archive_interval_number or 1)),
                'interval_type': cfg.archive_interval_type or 'days',
            })

    def write(self, vals):
        res = super().write(vals)
        cron_fields = {'archiving_enabled', 'archive_interval_number', 'archive_interval_type', 'active'}
        if cron_fields & set(vals):
            self._sync_archive_cron()
        return res

    @api.model
    def get_config(self):
        """Returns the active notification configuration singleton."""
        config = self.sudo().search([('active', '=', True)], limit=1)
        if not config:
            config = self.sudo().create({
                'name': 'Bunna Bank Central Notification Policy',
                'strict_personal_isolation': True,
                'suppress_email_failures': True,
                'auto_filter_group_broadcasts': True,
            })
        return config

    def _compute_notification_metrics(self):
        """Computes bank-wide and user-specific notification metrics."""
        user_partner_id = self.env.user.partner_id.id
        Notif = self.env['mail.notification'].sudo()
        
        # Total unread bank-wide
        total_unread = Notif.search_count([('is_read', '=', False)])
        
        # User unread
        my_unread = Notif.search_count([('res_partner_id', '=', user_partner_id), ('is_read', '=', False)])
        
        # Total failures
        total_failures = Notif.search_count([('notification_status', 'in', ('bounce', 'exception', 'canceled'))])

        for rec in self:
            rec.total_unread_count = total_unread
            rec.my_unread_count = my_unread
            rec.total_failure_count = total_failures

    def _compute_archive_metrics(self):
        MsgHist = self.env['mail.message.history'].sudo() if 'mail.message.history' in self.env else False
        NotifHist = self.env['mail.notification.history'].sudo() if 'mail.notification.history' in self.env else False
        LogModel = self.env['mail.archive.execution.log'].sudo() if 'mail.archive.execution.log' in self.env else False

        arch_msgs = MsgHist.search_count([]) if MsgHist else 0
        arch_notifs = NotifHist.search_count([]) if NotifHist else 0
        last_log = LogModel.search([], order='execution_date desc, id desc', limit=1) if LogModel else False
        state_map = dict(LogModel._fields['state'].selection) if LogModel else {}
        last_dt = last_log.execution_date if last_log else False
        last_st = (
            f"{state_map.get(last_log.state, last_log.state)} "
            f"({last_log.archived_messages_count} msgs / {last_log.archived_notifications_count} notifs)"
            if last_log else _("Never Run")
        )
        for rec in self:
            rec.archived_messages_total = arch_msgs
            rec.archived_notifications_total = arch_notifs
            rec.last_archive_date = last_dt
            rec.last_archive_status = last_st

    def action_open_mail_message_history(self):
        """Open the read-only archived Mail Message History view."""
        if not (
            self.env.user.has_group('hr.group_hr_user')
            or self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('base.group_system')
            or self.env.su
        ):
            raise AccessError(_("You are not authorized to access Mail Message History."))
        return self.env['ir.actions.act_window']._for_xml_id('hr_employee_custom.action_mail_message_history')

    def action_open_archive_logs(self):
        """Open Mail Archiving Execution Logs."""
        if not (
            self.env.user.has_group('hr.group_hr_user')
            or self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('base.group_system')
            or self.env.su
        ):
            raise AccessError(_("You are not authorized to view Mail Archive Execution Logs."))
        return self.env['ir.actions.act_window']._for_xml_id('hr_employee_custom.action_mail_archive_execution_log')

    def action_run_mail_archiving_now(self):
        """Manually trigger one scheduled archiving cycle immediately."""
        if not (self.env.user.has_group('base.group_system') or self.env.user.has_group('hr.group_hr_manager')):
            raise AccessError(_("Only HR Managers or System Administrators can manually execute mail archiving."))
        log_rec = self.env['mail.message.history'].sudo()._run_scheduled_archiving(trigger_mode='manual')
        if not log_rec:
            raise UserError(_("Archiving could not start. Please ensure settings are valid."))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Mail Archiving Completed'),
                'message': _(
                    'Archived %(msgs)d messages and %(notifs)d notifications (Failed: %(fail)d).'
                ) % {
                    'msgs': log_rec.archived_messages_count,
                    'notifs': log_rec.archived_notifications_count,
                    'fail': log_rec.failed_records_count,
                },
                'type': 'warning' if log_rec.failed_records_count else 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_clear_my_backlog(self):
        """Marks all pending unread notifications for the current user as read."""
        user_partner_id = self.env.user.partner_id.id
        notifs = self.env['mail.notification'].sudo().search([
            ('res_partner_id', '=', user_partner_id),
            ('is_read', '=', False)
        ])
        count = len(notifs)
        if notifs:
            notifs.write({'is_read': True})

        # Also dismiss failure alerts for this partner
        failures = self.env['mail.notification'].sudo().search([
            ('res_partner_id', '=', user_partner_id),
            ('notification_status', 'in', ('bounce', 'exception', 'canceled'))
        ])
        if failures:
            failures.write({'notification_status': 'sent', 'is_read': True})

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Notification Backlog Cleared'),
                'message': _('Successfully cleared %d unread notifications for your account.') % count,
                'type': 'success',
                'sticky': False,
            }
        }

    def action_clear_all_failures(self):
        """System Administrator action to dismiss all bounced/exception failure alerts across the bank."""
        if not self.env.user.has_group('base.group_system'):
            raise UserError(_("Only System Administrators can clear bank-wide delivery failures."))
        failures = self.env['mail.notification'].sudo().search([
            ('notification_status', 'in', ('bounce', 'exception', 'canceled'))
        ])
        count = len(failures)
        if failures:
            failures.write({'notification_status': 'sent', 'is_read': True})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Email Failures Cleared'),
                'message': _('Successfully cleared %d delivery failure alerts across the bank.') % count,
                'type': 'success',
                'sticky': False,
            }
        }

    def action_clear_user_backlog_dialog(self):
        """Opens wizard to clear backlog for a specific employee or user."""
        return {
            'name': _('Clear Employee Notification Backlog'),
            'type': 'ir.actions.act_window',
            'res_model': 'bunna.notification.clear.wizard',
            'view_mode': 'form',
            'target': 'new',
        }


class BunnaNotificationClearWizard(models.TransientModel):
    _name = 'bunna.notification.clear.wizard'
    _description = 'Wizard to Clear Specific Employee Notification Backlog'

    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    clear_all_employees = fields.Boolean(string='Clear for ALL Bank Users', default=False)

    def action_execute_clear(self):
        self.ensure_one()
        Notif = self.env['mail.notification'].sudo()
        if self.clear_all_employees:
            if not self.env.user.has_group('base.group_system'):
                raise UserError(_("Only System Administrators can clear bank-wide notification backlogs."))
            unread_notifs = Notif.search([('is_read', '=', False)])
            count = len(unread_notifs)
            unread_notifs.write({'is_read': True})
            msg = _("Cleared %d unread notifications across the entire bank.") % count
        else:
            if not self.employee_id.user_id or not self.employee_id.user_id.partner_id:
                raise UserError(_("The selected employee does not have a linked system user or partner."))
            partner_id = self.employee_id.user_id.partner_id.id
            unread_notifs = Notif.search([('res_partner_id', '=', partner_id), ('is_read', '=', False)])
            count = len(unread_notifs)
            unread_notifs.write({'is_read': True})
            
            # Also clear any failure statuses
            failures = Notif.search([
                ('res_partner_id', '=', partner_id),
                ('notification_status', 'in', ('bounce', 'exception', 'canceled'))
            ])
            failures.write({'notification_status': 'sent', 'is_read': True})
            msg = _("Cleared %d unread notifications for %s.") % (count, self.employee_id.name)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Backlog Cleanup Completed'),
                'message': msg,
                'type': 'success',
                'sticky': False,
            }
        }
