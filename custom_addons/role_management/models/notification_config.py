# -*- coding: utf-8 -*-
from collections import defaultdict
import logging
from markupsafe import Markup, escape

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

DEFAULT_EMP_TITLE = 'Access Update Notification'
DEFAULT_EMP_BODY = (
    'Hello {employee},\n\n'
    'Your system access permissions have been updated.'
)
DEFAULT_EMP_FOOTER = (
    'If you have any questions or did not expect this change, '
    'please contact your IT or System Administrator.'
)

DEFAULT_RULE_TITLE = 'Role Rule Execution Summary'
DEFAULT_RULE_BODY = (
    'Rule "{rule}" ran via {trigger} ({updated_by}).\n'
    'Granted: {granted_count} role(s) to {granted_users} employee(s).\n'
    'Revoked: {revoked_count} role(s) from {revoked_users} employee(s).'
)
DEFAULT_RULE_FOOTER = 'Review full details under Role Management → Role Activity Logs.'

DEFAULT_ADMIN_TITLE = 'Access Change Alert — {channel}'
DEFAULT_ADMIN_BODY = (
    'System access was updated for {employee} ({login}) by {updated_by}.'
)
DEFAULT_ADMIN_FOOTER = 'Please follow up or review this entry in Role Activity Logs if unexpected.'

DEFAULT_USER_ENABLE_TITLE = 'User Account Activated — {employee}'
DEFAULT_USER_ENABLE_BODY = (
    'The user account for {employee} ({login}) has been activated by {updated_by}.'
)
DEFAULT_USER_ENABLE_FOOTER = 'Sign-in access is now enabled.'

DEFAULT_USER_DISABLE_TITLE = 'User Account Deactivated — {employee}'
DEFAULT_USER_DISABLE_BODY = (
    'The user account for {employee} ({login}) has been deactivated by {updated_by}.'
)
DEFAULT_USER_DISABLE_FOOTER = 'Sign-in access is blocked until re-enabled.'


class HrAutoRoleNotificationConfig(models.Model):
    _name = 'hr.auto.role.notification.config'
    _description = 'Role Notification Configuration'

    name = fields.Char(default='Role Notification Settings', required=True, readonly=True)
    notifications_enabled = fields.Boolean(
        string='Enable Chat Notifications',
        default=False,
        help="Master switch to enable or disable all Odoo Discuss chat notifications for role changes.",
    )
    watcher_employee_ids = fields.Many2many(
        'hr.employee',
        'hr_auto_role_notif_watcher_rel',
        'config_id',
        'employee_id',
        string='Monitoring Employees / Admins to Notify',
        domain="[('user_id', '!=', False), ('user_id.share', '=', False)]",
        help="Selected employees (with internal user accounts) who will receive Discuss chat "
             "notifications when roles are granted or revoked for monitoring and follow-up.",
    )
    notify_on_rule = fields.Boolean(
        string='Rule Sync Summary to Watchers',
        default=True,
        help="Send a rule execution summary (total employees/roles granted and revoked) "
             "to the configured monitoring employees whenever a live rule makes changes.",
    )
    notify_on_manual = fields.Boolean(
        string='Manual Role Assignment Alerts to Watchers',
        default=True,
        help="Notify monitoring employees on chat when roles are granted or revoked "
             "manually via Role Management's Assign Employee Roles wizard.",
    )
    notify_on_external = fields.Boolean(
        string='Settings / External Role Change Alerts to Watchers',
        default=True,
        help="Notify monitoring employees on chat whenever roles are granted or revoked "
             "outside Role Management (e.g., via Settings -> Users or Groups).",
    )
    notify_on_temporary = fields.Boolean(
        string='Temporary Role Grant / Expiry Alerts to Watchers',
        default=True,
        help="Notify monitoring employees on chat when temporary access is activated, "
             "expiring soon, auto-expired, or revoked early.",
    )
    notify_on_user_status = fields.Boolean(
        string='User Account Activate / Deactivate Alerts',
        default=True,
        help="Send Discuss chat notifications whenever an employee user account is enabled (activated) "
             "or disabled (deactivated) in Role Management or Settings.",
    )
    user_status_notify_watchers = fields.Boolean(
        string='Include Monitoring Admins / Watchers',
        default=True,
        help="When enabled, all employees listed in Monitoring Employees / Admins also receive User Activate/Deactivate notifications.",
    )
    user_status_notify_affected = fields.Boolean(
        string='Notify Employee on Activation',
        default=False,
        help="When enabled, also sends the configured Activation message to the employee when their account is re-enabled.",
    )
    user_status_employee_ids = fields.Many2many(
        'hr.employee',
        'hr_auto_role_notif_user_status_rel',
        'config_id',
        'employee_id',
        string='Specific Users / Admins to Notify (Enable / Disable)',
        domain="[('user_id', '!=', False), ('user_id.share', '=', False)]",
        help="Select specific administrators or HR/IT staff to notify whenever a user account is enabled or disabled.",
    )
    temp_reminder_hours = fields.Integer(
        string='Temporary Expiry Reminder (Hours Before)',
        default=24,
        help="Hours before expiry to send an upcoming expiration reminder on chat. Set 0 to disable reminders.",
    )
    notify_affected_employee = fields.Boolean(
        string='Notify Affected Employee on Chat',
        default=False,
        help="When enabled, also send a Discuss chat notification directly to the employee "
             "whose roles were granted or revoked.",
    )

    # 1. Employee notification template
    employee_msg_title = fields.Char(
        string='Message Heading',
        default=DEFAULT_EMP_TITLE,
    )
    employee_msg_body = fields.Text(
        string='Message Content',
        default=DEFAULT_EMP_BODY,
    )
    employee_msg_footer = fields.Text(
        string='Closing / Support Note',
        default=DEFAULT_EMP_FOOTER,
    )
    employee_msg_show_actor = fields.Boolean(
        string='Show Who Updated Access',
        default=False,
    )
    employee_msg_preview = fields.Html(
        string='Employee Message Preview',
        compute='_compute_previews',
        sanitize=False,
    )

    # 2. Admin / Watcher: Rule Summary template
    rule_msg_title = fields.Char(
        string='Summary Heading',
        default=DEFAULT_RULE_TITLE,
    )
    rule_msg_body = fields.Text(
        string='Summary Content',
        default=DEFAULT_RULE_BODY,
    )
    rule_msg_footer = fields.Text(
        string='Closing Note',
        default=DEFAULT_RULE_FOOTER,
    )
    rule_msg_preview = fields.Html(
        string='Rule Summary Preview',
        compute='_compute_previews',
        sanitize=False,
    )

    # 3. Admin / Watcher: Manual & Settings Alert template
    admin_alert_title = fields.Char(
        string='Alert Heading',
        default=DEFAULT_ADMIN_TITLE,
    )
    admin_alert_body = fields.Text(
        string='Alert Content',
        default=DEFAULT_ADMIN_BODY,
    )
    admin_alert_footer = fields.Text(
        string='Closing Note',
        default=DEFAULT_ADMIN_FOOTER,
    )
    admin_alert_show_details = fields.Boolean(
        string='Include Reason / Details',
        default=True,
    )
    admin_alert_preview = fields.Html(
        string='Admin Alert Preview',
        compute='_compute_previews',
        sanitize=False,
    )

    # 4. User Enable (Activate) & Disable (Deactivate) templates
    user_enable_msg_title = fields.Char(
        string='Activate Heading',
        default=DEFAULT_USER_ENABLE_TITLE,
    )
    user_enable_msg_body = fields.Text(
        string='Activate Content',
        default=DEFAULT_USER_ENABLE_BODY,
    )
    user_enable_msg_footer = fields.Text(
        string='Activate Footer Note',
        default=DEFAULT_USER_ENABLE_FOOTER,
    )
    user_enable_msg_preview = fields.Html(
        string='Activate Message Preview',
        compute='_compute_previews',
        sanitize=False,
    )
    user_disable_msg_title = fields.Char(
        string='Deactivate Heading',
        default=DEFAULT_USER_DISABLE_TITLE,
    )
    user_disable_msg_body = fields.Text(
        string='Deactivate Content',
        default=DEFAULT_USER_DISABLE_BODY,
    )
    user_disable_msg_footer = fields.Text(
        string='Deactivate Footer Note',
        default=DEFAULT_USER_DISABLE_FOOTER,
    )
    user_disable_msg_preview = fields.Html(
        string='Deactivate Message Preview',
        compute='_compute_previews',
        sanitize=False,
    )

    @api.depends(
        'employee_msg_title', 'employee_msg_body', 'employee_msg_footer', 'employee_msg_show_actor',
        'rule_msg_title', 'rule_msg_body', 'rule_msg_footer',
        'admin_alert_title', 'admin_alert_body', 'admin_alert_footer', 'admin_alert_show_details',
        'user_enable_msg_title', 'user_enable_msg_body', 'user_enable_msg_footer',
        'user_disable_msg_title', 'user_disable_msg_body', 'user_disable_msg_footer',
    )
    def _compute_previews(self):
        for cfg in self:
            cfg.employee_msg_preview = Markup(cfg._build_employee_message(
                employee_name='Abebe Kebede',
                added_names=['Leave / User', 'Helpdesk / User'],
                removed_names=['Recruitment / Officer'],
                actor_name='System Administrator',
            ))
            cfg.rule_msg_preview = Markup(cfg._build_rule_summary_message(
                rule_name='Branch Managers Access',
                trigger_label='Scheduled Action',
                actor_name='OdooBot',
                granted_count=4,
                granted_users=2,
                revoked_count=1,
                revoked_users=1,
            ))
            cfg.admin_alert_preview = Markup(cfg._build_admin_alert_message(
                channel_label='Settings / Users',
                employee_name='Abebe Kebede',
                user_login='abebe.kebede',
                actor_name='System Administrator',
                added_names=['Helpdesk / Administrator'],
                removed_names=['Employees / Officer'],
                note='Changed via Settings / Users',
            ))
            cfg.user_enable_msg_preview = Markup(cfg._build_user_status_message(
                is_enable=True,
                employee_name='Abebe Kebede',
                user_login='abebe.kebede',
                actor_name='System Administrator',
                note='Returned from leave',
            ))
            cfg.user_disable_msg_preview = Markup(cfg._build_user_status_message(
                is_enable=False,
                employee_name='Abebe Kebede',
                user_login='abebe.kebede',
                actor_name='System Administrator',
                note='Employee offboarded',
            ))

    @api.model
    def _render_text(self, text, replacements, multiline=True):
        """Safely substitute placeholders and escape HTML."""
        rendered = text or ''
        for key, val in replacements.items():
            rendered = rendered.replace('{%s}' % key, str(val if val is not None else ''))
        if not multiline:
            return str(escape(rendered))
        return '<br/>'.join(str(escape(line)) for line in rendered.splitlines())

    def _build_employee_message(self, employee_name, added_names, removed_names, actor_name):
        """Build a clean, non-technical HTML chat message for an affected employee."""
        self.ensure_one()
        repl = {
            'employee': employee_name or 'Team Member',
            'updated_by': actor_name or 'System Administrator',
            'granted_roles': ', '.join(added_names) if added_names else 'None',
            'revoked_roles': ', '.join(removed_names) if removed_names else 'None',
        }
        title = self.employee_msg_title or DEFAULT_EMP_TITLE
        body_text = self.employee_msg_body or DEFAULT_EMP_BODY
        footer_text = self.employee_msg_footer or ''

        parts = ['<p><b>%s</b></p>' % self._render_text(title, repl, multiline=False)]
        parts.append('<p>%s</p>' % self._render_text(body_text, repl))

        access_lines = []
        if added_names:
            access_lines.append('<b>Access Added:</b> %s' % escape(', '.join(added_names)))
        if removed_names:
            access_lines.append('<b>Access Removed:</b> %s' % escape(', '.join(removed_names)))
        if self.employee_msg_show_actor and actor_name:
            access_lines.append('<b>Updated By:</b> %s' % escape(actor_name))
        if access_lines:
            parts.append('<p>%s</p>' % '<br/>'.join(access_lines))

        if footer_text.strip():
            parts.append(
                '<p class="text-muted">%s</p>' % self._render_text(footer_text, repl)
            )
        return ''.join(parts)

    def _build_rule_summary_message(
        self, rule_name, trigger_label, actor_name,
        granted_count, granted_users, revoked_count, revoked_users,
    ):
        """Build configurable rule execution summary message for monitoring admins."""
        self.ensure_one()
        repl = {
            'rule': rule_name or 'Role Rule',
            'trigger': trigger_label or 'Rule Sync',
            'updated_by': actor_name or 'System',
            'granted_count': granted_count,
            'granted_users': granted_users,
            'revoked_count': revoked_count,
            'revoked_users': revoked_users,
        }
        title = self.rule_msg_title or DEFAULT_RULE_TITLE
        body_text = self.rule_msg_body or DEFAULT_RULE_BODY
        footer_text = self.rule_msg_footer or ''

        parts = ['<p><b>%s</b></p>' % self._render_text(title, repl, multiline=False)]
        parts.append('<p>%s</p>' % self._render_text(body_text, repl))
        if footer_text.strip():
            parts.append(
                '<p class="text-muted">%s</p>' % self._render_text(footer_text, repl)
            )
        return ''.join(parts)

    def _build_admin_alert_message(
        self, channel_label, employee_name, user_login, actor_name,
        added_names, removed_names, note=False,
    ):
        """Build configurable manual/external role change alert for monitoring admins."""
        self.ensure_one()
        repl = {
            'channel': channel_label or 'Role Change',
            'employee': employee_name or 'User',
            'login': user_login or '',
            'updated_by': actor_name or 'System',
            'granted_roles': ', '.join(added_names) if added_names else 'None',
            'revoked_roles': ', '.join(removed_names) if removed_names else 'None',
            'details': note or '',
        }
        title = self.admin_alert_title or DEFAULT_ADMIN_TITLE
        body_text = self.admin_alert_body or DEFAULT_ADMIN_BODY
        footer_text = self.admin_alert_footer or ''

        parts = ['<p><b>%s</b></p>' % self._render_text(title, repl, multiline=False)]
        parts.append('<p>%s</p>' % self._render_text(body_text, repl))

        detail_lines = []
        if added_names:
            detail_lines.append('<b>Access Added:</b> %s' % escape(', '.join(added_names)))
        if removed_names:
            detail_lines.append('<b>Access Removed:</b> %s' % escape(', '.join(removed_names)))
        if self.admin_alert_show_details and note:
            detail_lines.append('<b>Details:</b> %s' % escape(note))
        if detail_lines:
            parts.append('<p>%s</p>' % '<br/>'.join(detail_lines))

        if footer_text.strip():
            parts.append(
                '<p class="text-muted">%s</p>' % self._render_text(footer_text, repl)
            )
        return ''.join(parts)

    @api.model
    def get_config(self):
        """Return the singleton persistent notification config record."""
        cfg = self.sudo().search([], order='id asc', limit=1)
        if not cfg:
            cfg = self.sudo().create({'name': 'Role Notification Settings'})
        return cfg

    def write(self, vals):
        res = super().write(vals)
        changed = ', '.join(sorted(k for k in vals if k != 'write_date'))
        if changed:
            self.env['hr.auto.role.log'].sudo()._log_security_event(
                target_label=_('Role Notification Configuration'),
                old_state=_('Updated'),
                new_state=_('Enabled=%s', self[:1].notifications_enabled),
                action='granted' if self[:1].notifications_enabled else 'revoked',
                source='config',
                details=_('Updated Role Notification Configuration fields: %s.', changed),
            )
        return res

    @api.model
    def action_open_config(self):
        """Open the singleton notification configuration form directly."""
        cfg = self.get_config()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Role Notification Configuration'),
            'res_model': self._name,
            'res_id': cfg.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _watcher_partner_ids(self):
        self.ensure_one()
        return [
            emp.user_id.partner_id.id
            for emp in self.watcher_employee_ids
            if emp.active and emp.user_id and emp.user_id.active and emp.user_id.partner_id
        ]

    @api.model
    def _send_chat(self, partner_ids, html_body):
        """Post a Discuss chat message to each unique partner ID."""
        if self.env.context.get('install_mode'):
            return
        Channel = self.env['discuss.channel'].sudo()
        body = Markup(html_body)
        for pid in dict.fromkeys(p for p in partner_ids if p):
            try:
                chat = Channel._get_or_create_chat(partners_to=[pid])
                if chat:
                    chat.message_post(
                        body=body,
                        message_type='comment',
                        subtype_xmlid='mail.mt_comment',
                    )
            except Exception:
                _logger.exception("Could not dispatch role notification chat to partner %s", pid)

    @api.model
    def _notify_rule_sync(self, rule, source, grants, revokes, ctx):
        """Notify watchers with a rule summary and optionally notify affected employees."""
        if rule.dry_run or (not grants and not revokes):
            return
        cfg = self.get_config()
        if not cfg.notifications_enabled:
            return

        source_label = dict(
            self.env['hr.auto.role.log']._fields['source'].selection
        ).get(source, source or 'Rule Sync')
        actor_name = self.env.user.name if self.env.user else 'System'

        if cfg.notify_on_rule:
            watcher_pids = cfg._watcher_partner_ids()
            if watcher_pids:
                grant_users = len({uid for uid, _gid in grants})
                revoke_users = len({r['uid'] for r in revokes})
                body = cfg._build_rule_summary_message(
                    rule_name=rule.name,
                    trigger_label=source_label,
                    actor_name=actor_name,
                    granted_count=len(grants),
                    granted_users=grant_users,
                    revoked_count=len(revokes),
                    revoked_users=revoke_users,
                )
                self._send_chat(watcher_pids, body)

        if cfg.notify_affected_employee:
            gnames = ctx.get('gnames', {})
            emp_map = ctx.get('emp_map', {})
            by_uid = defaultdict(lambda: {'granted': [], 'revoked': []})
            for uid, gid in grants:
                if gid in gnames:
                    by_uid[uid]['granted'].append(gnames[gid])
            for rev in revokes:
                gid = rev.get('gid')
                if gid in gnames:
                    by_uid[rev['uid']]['revoked'].append(gnames[gid])

            if by_uid:
                users = self.env['res.users'].sudo().with_context(
                    active_test=False).browse(list(by_uid)).exists()
                for user in users:
                    if not user.partner_id:
                        continue
                    emps = emp_map.get(user.id)
                    emp_name = (emps.filtered('active')[:1] or emps[:1]).name if emps else user.name
                    items = by_uid[user.id]
                    body = cfg._build_employee_message(
                        employee_name=emp_name or user.name,
                        added_names=sorted(items['granted']),
                        removed_names=sorted(items['revoked']),
                        actor_name=actor_name,
                    )
                    self._send_chat([user.partner_id.id], body)

    @api.model
    def _notify_user_role_change(self, user, employee, added_groups, removed_groups, channel, actor, note=False):
        """Notify watchers and/or affected employee for manual wizard or Settings/external changes."""
        if not added_groups and not removed_groups:
            return
        cfg = self.get_config()
        if not cfg.notifications_enabled:
            return

        channel_label = (
            _('Manual Role Assignment') if channel == 'manual'
            else _('Settings / External')
        )
        actor_name = actor.name if actor else 'System'
        emp_label = employee.name if employee else (user.name or user.login)
        added_list = [g.display_name for g in added_groups] if added_groups else []
        removed_list = [g.display_name for g in removed_groups] if removed_groups else []

        should_watch = (
            (channel == 'manual' and cfg.notify_on_manual)
            or (channel == 'settings' and cfg.notify_on_external)
        )
        if should_watch:
            watcher_pids = cfg._watcher_partner_ids()
            if watcher_pids:
                body = cfg._build_admin_alert_message(
                    channel_label=channel_label,
                    employee_name=emp_label,
                    user_login=user.login or '',
                    actor_name=actor_name,
                    added_names=added_list,
                    removed_names=removed_list,
                    note=note,
                )
                self._send_chat(watcher_pids, body)

        if cfg.notify_affected_employee and user.partner_id:
            body = cfg._build_employee_message(
                employee_name=emp_label,
                added_names=added_list,
                removed_names=removed_list,
                actor_name=actor_name,
            )
            self._send_chat([user.partner_id.id], body)

    @api.model
    def _notify_temporary_role_event(self, temp_rec, event, revoked_groups=None, actor=None):
        """Send chat notifications for temporary role grant, expiry, early revoke, or reminder."""
        cfg = self.get_config()
        if not cfg.notifications_enabled or not temp_rec or not temp_rec.user_id:
            return
        user = temp_rec.user_id
        emp = temp_rec.employee_id
        emp_label = emp.name if emp else (user.name or user.login)
        actor_name = actor.name if actor else 'System (Auto-Expiry)'
        expiry_str = fields.Datetime.to_string(temp_rec.date_end) if temp_rec.date_end else ''
        role_names = sorted((revoked_groups or temp_rec.group_ids).mapped('display_name'))
        if not role_names:
            return

        added_list = []
        removed_list = []
        if event == 'granted':
            added_list = role_names
            channel_label = _('Temporary Access Granted (until %s)') % expiry_str
            note = _('Temporary roles granted until %s.%s') % (
                expiry_str, (' ' + temp_rec.reason) if temp_rec.reason else '')
        elif event == 'expiring_soon':
            added_list = role_names
            channel_label = _('Temporary Access Expiring Soon (%s)') % expiry_str
            note = _('Temporary roles are scheduled to auto-expire on %s.') % expiry_str
        elif event == 'expired':
            removed_list = role_names
            channel_label = _('Temporary Access Auto-Expired')
            note = _('Temporary roles expired automatically (scheduled end: %s).') % expiry_str
        else:
            removed_list = role_names
            channel_label = _('Temporary Access Revoked Early')
            note = _('Temporary roles were revoked early by %s (scheduled end: %s).') % (
                actor_name, expiry_str)

        if cfg.notify_on_temporary:
            watcher_pids = cfg._watcher_partner_ids()
            if watcher_pids:
                body = cfg._build_admin_alert_message(
                    channel_label=channel_label,
                    employee_name=emp_label,
                    user_login=user.login or '',
                    actor_name=actor_name,
                    added_names=added_list,
                    removed_names=removed_list,
                    note=note,
                )
                self._send_chat(watcher_pids, body)

        if cfg.notify_affected_employee and user.partner_id:
            body = cfg._build_employee_message(
                employee_name=emp_label,
                added_names=added_list,
                removed_names=removed_list,
                actor_name=actor_name,
            )
            self._send_chat([user.partner_id.id], body)

    def _build_user_status_message(self, is_enable, employee_name, user_login, actor_name, note=False):
        """Build configurable HTML chat message for user account activation/deactivation."""
        self.ensure_one()
        repl = {
            'employee': employee_name or 'User',
            'login': user_login or '',
            'updated_by': actor_name or 'System Administrator',
            'status': _('Activated') if is_enable else _('Deactivated'),
            'details': note or '',
        }
        title = (
            (self.user_enable_msg_title or DEFAULT_USER_ENABLE_TITLE) if is_enable
            else (self.user_disable_msg_title or DEFAULT_USER_DISABLE_TITLE)
        )
        body_text = (
            (self.user_enable_msg_body or DEFAULT_USER_ENABLE_BODY) if is_enable
            else (self.user_disable_msg_body or DEFAULT_USER_DISABLE_BODY)
        )
        footer_text = (
            (self.user_enable_msg_footer or '') if is_enable
            else (self.user_disable_msg_footer or '')
        )

        parts = ['<p><b>%s</b></p>' % self._render_text(title, repl, multiline=False)]
        parts.append('<p>%s</p>' % self._render_text(body_text, repl))
        if note:
            parts.append('<p><b>%s:</b> %s</p>' % (escape(_('Reason')), escape(note)))
        if footer_text.strip():
            parts.append('<p class="text-muted">%s</p>' % self._render_text(footer_text, repl))
        return ''.join(parts)

    def _user_status_recipient_partner_ids(self):
        self.ensure_one()
        emps = self.user_status_employee_ids
        if self.user_status_notify_watchers:
            emps = emps | self.watcher_employee_ids
        return list(dict.fromkeys(
            emp.user_id.partner_id.id
            for emp in emps
            if emp.active and emp.user_id and emp.user_id.active and emp.user_id.partner_id
        ))

    @api.model
    def _notify_user_status_change(self, users, is_enable, actor=None, emp_by_uid=None, note=False):
        """Send configured Discuss chat notifications when user accounts are enabled or disabled."""
        if not users:
            return
        cfg = self.get_config()
        if not cfg.notifications_enabled or not cfg.notify_on_user_status:
            return

        recipient_pids = cfg._user_status_recipient_partner_ids()
        notify_self = is_enable and (cfg.user_status_notify_affected or cfg.notify_affected_employee)
        if not recipient_pids and not notify_self:
            return

        actor = actor or self.env.user
        actor_name = actor.name if actor else 'System'
        emp_by_uid = emp_by_uid or {}
        Emp = self.env['hr.employee'].sudo().with_context(active_test=False)

        missing_uids = [u.id for u in users if u.id not in emp_by_uid]
        if missing_uids:
            for e in Emp.search([('user_id', 'in', missing_uids)]):
                emp_by_uid.setdefault(e.user_id.id, e)

        for u in users:
            emp = emp_by_uid.get(u.id)
            emp_name = emp.name if emp else (u.name or u.login)
            html_body = cfg._build_user_status_message(
                is_enable=is_enable,
                employee_name=emp_name,
                user_login=u.login or '',
                actor_name=actor_name,
                note=note,
            )
            pids = list(recipient_pids)
            if notify_self and u.active and u.partner_id and u.partner_id.id not in pids:
                pids.append(u.partner_id.id)
            if pids:
                self._send_chat(pids, html_body)
