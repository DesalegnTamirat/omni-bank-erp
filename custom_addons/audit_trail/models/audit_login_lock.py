# -*- coding: utf-8 -*-
import logging
import math
from datetime import timedelta

from odoo import models, fields, api, SUPERUSER_ID, _
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)


class AuditLoginLock(models.Model):
    _name = 'audit.login.lock'
    _description = 'User Login Lockout State'
    _order = 'is_permanently_locked desc, locked_until desc, last_failed_at desc, id desc'
    _rec_name = 'user_name'

    user_id = fields.Many2one(
        'res.users',
        string='User',
        required=True,
        ondelete='cascade',
        index=True,
    )
    user_name = fields.Char(
        string='User Name',
        related='user_id.name',
        store=True,
        readonly=True,
    )
    user_login = fields.Char(
        string='Login',
        related='user_id.login',
        store=True,
        index=True,
        readonly=True,
    )
    failed_attempts = fields.Integer(
        string='Wrong Attempts',
        default=0,
        readonly=True,
    )
    last_failed_at = fields.Datetime(
        string='Last Failed Attempt',
        readonly=True,
    )
    locked_until = fields.Datetime(
        string='Locked Until',
        readonly=True,
        index=True,
    )
    is_permanently_locked = fields.Boolean(
        string='Until Admin Unlocks',
        default=False,
        readonly=True,
        index=True,
    )
    lock_reason = fields.Char(
        string='Lock Reason',
        readonly=True,
    )
    last_ip_address = fields.Char(
        string='Last IP Address',
        readonly=True,
    )
    is_locked = fields.Boolean(
        string='Currently Locked',
        compute='_compute_lock_status',
        search='_search_is_locked',
    )
    remaining_label = fields.Char(
        string='Remaining Lock Time',
        compute='_compute_lock_status',
    )

    _uniq_user_id = models.Constraint(
        'unique (user_id)',
        'Only one login lockout record can exist per user.',
    )

    @api.depends('is_permanently_locked', 'locked_until', 'failed_attempts')
    def _compute_lock_status(self):
        now = fields.Datetime.now()
        Users = self.env['res.users']
        for rec in self:
            if rec.is_permanently_locked:
                rec.is_locked = True
                rec.remaining_label = _('Until Admin Unlocks')
            elif rec.locked_until and rec.locked_until > now:
                rec.is_locked = True
                rem_secs = max(1, int(math.ceil((rec.locked_until - now).total_seconds())))
                rec.remaining_label = Users._format_audit_duration(rem_secs)
            else:
                rec.is_locked = False
                rec.remaining_label = _('Unlocked') if rec.failed_attempts == 0 else _('Not Locked (Has Failures)')

    @api.model
    def _search_is_locked(self, operator, value):
        vals = {bool(v) for v in (value if isinstance(value, (list, tuple, set)) else [value])}
        if operator == 'in':
            if vals == {True}:
                want_locked = True
            elif vals == {False}:
                want_locked = False
            elif vals == {True, False}:
                return []
            else:
                return [('id', '=', 0)]
        elif operator == '=':
            want_locked = bool(value)
        elif operator == '!=':
            want_locked = not bool(value)
        else:
            return NotImplemented

        now = fields.Datetime.now()
        if want_locked:
            return [
                '|',
                ('is_permanently_locked', '=', True),
                ('locked_until', '>', now),
            ]
        return [
            '&',
            ('is_permanently_locked', '=', False),
            '|',
            ('locked_until', '=', False),
            ('locked_until', '<=', now),
        ]

    def action_unlock_user(self):
        if not (
            self.env.is_superuser()
            or self.env.user.has_group('audit_trail.group_audit_manager')
            or self.env.user.has_group('base.group_system')
        ):
            raise AccessError(_('Only Audit Managers or System Administrators can unlock user accounts.'))

        if not self:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('No User Selected'),
                    'message': _('Select at least one locked user account to unlock.'),
                    'type': 'warning',
                    'sticky': False,
                },
            }

        req_obj, ip, req_url = self.env['res.users']._get_audit_http_request_info()
        unlocked_names = []
        for rec in self.sudo():
            prev_reason = rec.lock_reason or f"Failed attempts: {rec.failed_attempts}"
            rec.with_context(audit_skip=True).write({
                'failed_attempts': 0,
                'last_failed_at': False,
                'locked_until': False,
                'is_permanently_locked': False,
                'lock_reason': False,
            })
            u = rec.user_id.sudo()
            label = (u.login if u else '') or rec.user_login or rec.user_name or str(rec.id)
            unlocked_names.append(label)
            if 'audit.log' in self.env:
                self.env['audit.log'].sudo().log_login_security_event(
                    operation='account_unlocked',
                    user=u,
                    user_login=label,
                    ip_address=ip,
                    requested_url=req_url,
                    old_value=prev_reason,
                    new_value=_('Account unlocked by %s', self.env.user.login or self.env.user.name),
                    reason=_('Manual administrator unlock'),
                )
        self.invalidate_model()
        overrides = getattr(self.env.cr, '_audit_lock_overrides', None)
        if isinstance(overrides, dict):
            for rec in self.sudo():
                if rec.user_id:
                    overrides.pop(rec.user_id.id, None)
        self.env['res.users'].invalidate_model([
            'is_login_locked',
            'login_failed_attempts',
            'login_last_failed_at',
            'login_locked_until',
            'login_is_permanently_locked',
            'login_lock_reason',
        ])
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Account Unlocked'),
                'message': _('Unlocked user account(s): %s') % ', '.join(unlocked_names),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    @api.model
    def unlock_by_id(self, lock_id):
        rec = self.sudo().browse(int(lock_id))
        if not rec.exists():
            return {'ok': False, 'message': _('Lock record not found.')}
        rec.action_unlock_user()
        return {'ok': True}

    @api.model
    def get_dashboard_lock_summary(self, date_domain=None):
        """Return live summary metrics and currently locked users for the Audit Dashboard."""
        cfg = self.env['audit.config'].sudo()._get_login_lock_settings_cached()
        now = fields.Datetime.now()
        locked_domain = ['|', ('is_permanently_locked', '=', True), ('locked_until', '>', now)]

        Lock = self.sudo()
        locked_count = Lock.search_count(locked_domain)
        permanent_count = Lock.search_count([('is_permanently_locked', '=', True)])
        failures_user_count = Lock.search_count([('failed_attempts', '>', 0)])

        locked_rows = Lock.search(locked_domain, order='is_permanently_locked desc, locked_until desc, id desc', limit=10)
        locked_users = []
        for r in locked_rows:
            until_local = ''
            if r.locked_until:
                until_local = fields.Datetime.context_timestamp(self.env.user, r.locked_until).strftime('%Y-%m-%d %H:%M:%S')
            locked_users.append({
                'id': r.id,
                'user_id': r.user_id.id if r.user_id else False,
                'user_name': r.user_name or (r.user_id.name if r.user_id else ''),
                'user_login': r.user_login or (r.user_id.login if r.user_id else ''),
                'failed_attempts': r.failed_attempts,
                'is_permanently_locked': bool(r.is_permanently_locked),
                'locked_until': until_local,
                'remaining_label': r.remaining_label or '',
                'lock_reason': r.lock_reason or '',
                'last_ip_address': r.last_ip_address or '',
            })

        Log = self.env['audit.log'].sudo()
        base_log_domain = list(date_domain or []) + [('event_type', '=', 'login_security')]
        failed_events = Log.search_count(base_log_domain + [('operation', '=', 'login_failed')])
        lockout_events = Log.search_count(base_log_domain + [('operation', '=', 'account_locked')])

        is_manager = bool(
            self.env.is_superuser()
            or self.env.user.has_group('audit_trail.group_audit_manager')
            or self.env.user.has_group('base.group_system')
        )
        rules_summary = []
        for threshold, lock_type, duration_min in (cfg.get('rules') or ()):
            if lock_type == 'permanent':
                rules_summary.append(f"{threshold} tries -> Admin Unlock")
            else:
                rules_summary.append(f"{threshold} tries -> {duration_min} min")

        return {
            'enabled': bool(cfg.get('enabled')),
            'reset_minutes': int(cfg.get('reset_minutes') or 0),
            'rules_summary': rules_summary,
            'locked_count': locked_count,
            'permanent_count': permanent_count,
            'failures_user_count': failures_user_count,
            'failed_events': failed_events,
            'lockout_events': lockout_events,
            'locked_users': locked_users,
            'is_audit_manager': is_manager,
        }
