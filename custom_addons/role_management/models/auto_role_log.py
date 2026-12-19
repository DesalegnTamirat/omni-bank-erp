# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class HrAutoRoleLog(models.Model):
    _name = 'hr.auto.role.log'
    _description = 'Auto Access Role Log'
    _order = 'id desc'

    create_date = fields.Datetime(string='Date', readonly=True)
    change_date = fields.Datetime(string='Date & Time', readonly=True, index=True)
    rule_id = fields.Many2one('hr.auto.role.rule', string='Rule', ondelete='set null', readonly=True, index=True)
    rule_name = fields.Char(string='Rule Name', readonly=True)
    origin_type = fields.Selection([
        ('rule', 'Role Management (Rule)'),
        ('manual_wizard', 'Role Management (Manual)'),
        ('temporary', 'Role Management (Temporary)'),
        ('bundle', 'Role Management (Bundle)'),
        ('security', 'Security / ACL / Record Rule'),
        ('config', 'Role Management (Configuration)'),
        ('settings', 'Settings / External'),
        ('other', 'System / Other'),
    ], string='Changed Via', compute='_compute_origin_type', store=True, readonly=True, index=True)
    group_name = fields.Char(string='Role / Target', readonly=True, index=True)
    old_role = fields.Char(string='Previous Role / State', readonly=True)
    new_role = fields.Char(string='New Role / State', readonly=True)
    source = fields.Selection([
        ('cron', 'Scheduled Action'),
        ('employee', 'Employee Change'),
        ('user', 'User Change'),
        ('department', 'Department Change'),
        ('operating_unit', 'Operating Unit Change'),
        ('manual', 'Manual / Run Now'),
        ('temporary', 'Temporary Access'),
        ('bundle', 'Role Bundle Change'),
        ('security_acl', 'Model Access Control (ACL)'),
        ('security_rule', 'Record Rule'),
        ('config', 'Configuration Change'),
        ('rule', 'Rule Change'),
        ('settings', 'Settings / External'),
        ('upgrade', 'Module Install / Upgrade'),
        ('other', 'Other'),
    ], string='Triggered By', readonly=True, index=True)
    action = fields.Selection([
        ('granted', 'Granted'),
        ('revoked', 'Revoked'),
        ('dry_granted', 'Dry run: would grant'),
        ('dry_revoked', 'Dry run: would revoke'),
    ], string='Result', readonly=True, index=True)
    actor_id = fields.Many2one('res.users', string='Changed By', ondelete='set null', readonly=True, index=True)
    actor_name = fields.Char(string='Changed By', readonly=True)
    user_id = fields.Many2one('res.users', string='User', ondelete='set null', readonly=True, index=True)
    user_login = fields.Char(string='Login', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', ondelete='set null', readonly=True, index=True)
    employee_name = fields.Char(string='Employee Name', readonly=True)
    details = fields.Char(string='Reason', readonly=True)

    def init(self):
        self.env.cr.execute(
            """
            CREATE INDEX IF NOT EXISTS hr_auto_role_log_action_date_idx
                ON hr_auto_role_log (action, create_date DESC, rule_id, source);
            CREATE INDEX IF NOT EXISTS hr_auto_role_log_period_origin_idx
                ON hr_auto_role_log (create_date DESC, action, origin_type);
            """
        )

    @api.depends('rule_id', 'source', 'rule_name')
    def _compute_origin_type(self):
        for rec in self:
            if rec.rule_id or rec.source == 'rule':
                rec.origin_type = 'rule'
            elif rec.source in ('security_acl', 'security_rule'):
                rec.origin_type = 'security'
            elif rec.source == 'bundle':
                rec.origin_type = 'bundle'
            elif rec.source == 'config':
                rec.origin_type = 'config'
            elif rec.source == 'temporary':
                rec.origin_type = 'temporary'
            elif rec.source == 'settings' or (rec.rule_name or '').startswith('Settings'):
                rec.origin_type = 'settings'
            elif rec.source == 'manual' or rec.rule_name == 'Manual Assignment Wizard':
                rec.origin_type = 'manual_wizard'
            else:
                rec.origin_type = 'other'

    def _record_external_changes(self, changes_by_uid, origin_label='Settings / External'):
        """Log and notify role changes made outside Role Management (Settings / other modules)."""
        if not changes_by_uid:
            return
        try:
            uids = [uid for uid, ch in changes_by_uid.items() if ch.get('added') or ch.get('removed')]
            if not uids:
                return
            all_gids = set()
            for uid in uids:
                all_gids |= set(changes_by_uid[uid].get('added', ()))
                all_gids |= set(changes_by_uid[uid].get('removed', ()))

            users = self.env['res.users'].sudo().with_context(active_test=False).browse(uids).exists()
            user_map = {u.id: u for u in users}
            groups = self.env['res.groups'].sudo().browse(list(all_gids)).exists()
            group_map = {g.id: g for g in groups}
            emp_map = self.env['hr.auto.role.rule']._build_employee_map(uids)
            actor = self.env.user
            actor_name = actor.name if actor else 'System'
            now = fields.Datetime.now()
            stamp = now.strftime('%Y-%m-%d %H:%M:%S')

            # Clean up tracked auto-grants and active temporary grants if removed externally
            Grant = self.env['hr.auto.role.grant'].sudo()
            TempRole = self.env['hr.auto.role.temporary'].sudo()
            for uid in uids:
                removed = list(changes_by_uid[uid].get('removed', ()))
                if removed:
                    Grant.search([('user_id', '=', uid), ('group_id', 'in', removed)]).unlink()
                    TempRole._sync_manual_removals(uid, removed, actor=actor)

            entries = []
            Notifier = self.env['hr.auto.role.notification.config'].sudo()
            for uid in uids:
                user = user_map.get(uid)
                if not user or user.share:
                    continue
                emps = emp_map.get(uid) or self.env['hr.employee']
                emp = emps.filtered('active')[:1] or emps[:1]
                emp_name = emp.name or user.name or user.login
                added = sorted(
                    [group_map[g] for g in changes_by_uid[uid].get('added', ()) if g in group_map],
                    key=lambda g: g.display_name,
                )
                removed = sorted(
                    [group_map[g] for g in changes_by_uid[uid].get('removed', ()) if g in group_map],
                    key=lambda g: g.display_name,
                )
                if not added and not removed:
                    continue

                for grp in added:
                    entries.append({
                        'rule_name': False,
                        'group_name': grp.display_name,
                        'old_role': _('None (No access)'),
                        'new_role': grp.display_name,
                        'change_date': now,
                        'source': 'settings',
                        'action': 'granted',
                        'actor_id': actor.id if actor else False,
                        'actor_name': actor_name,
                        'user_id': user.id,
                        'user_login': user.login,
                        'employee_id': emp.id or False,
                        'employee_name': emp_name,
                        'details': '[%s] %s' % (
                            stamp,
                            _('Granted via %(origin)s by %(actor)s.', origin=origin_label, actor=actor_name),
                        ),
                    })
                for grp in removed:
                    entries.append({
                        'rule_name': False,
                        'group_name': grp.display_name,
                        'old_role': grp.display_name,
                        'new_role': _('None (Revoked)'),
                        'change_date': now,
                        'source': 'settings',
                        'action': 'revoked',
                        'actor_id': actor.id if actor else False,
                        'actor_name': actor_name,
                        'user_id': user.id,
                        'user_login': user.login,
                        'employee_id': emp.id or False,
                        'employee_name': emp_name,
                        'details': '[%s] %s' % (
                            stamp,
                            _('Revoked via %(origin)s by %(actor)s.', origin=origin_label, actor=actor_name),
                        ),
                    })

                Notifier._notify_user_role_change(
                    user, emp, added, removed, 'settings', actor,
                    note=_('Changed via %s', origin_label),
                )

            if entries:
                self.sudo().create(entries)
        except Exception:
            _logger.exception("Failed to log external role changes")

    @api.model
    def _record_user_status_changes(self, users, is_enable, source='settings', actor=None, emp_by_uid=None, details=None):
        """Record Role Activity Log entries when user accounts are enabled or disabled."""
        if not users:
            return
        now = fields.Datetime.now()
        actor = actor or self.env.user
        actor_name = actor.name if actor else 'System'
        action_label = _('Enabled') if is_enable else _('Disabled')
        emp_by_uid = emp_by_uid or {}
        missing_uids = [u.id for u in users if u.id not in emp_by_uid]
        if missing_uids:
            emp_map = self.env['hr.auto.role.rule']._build_employee_map(missing_uids)
            for uid, emps in emp_map.items():
                emp = emps.filtered('active')[:1] or emps[:1]
                if emp:
                    emp_by_uid[uid] = emp

        default_detail = (
            _('User account enabled via Settings / Users by %s.', actor_name)
            if (is_enable and source == 'settings') else
            _('User account archived via Settings / Users by %s.', actor_name)
            if (not is_enable and source == 'settings') else
            _('User account %s via Role Management by %s.', action_label.lower(), actor_name)
        )
        reason = details or default_detail
        entries = []
        for u in users:
            emp = emp_by_uid.get(u.id)
            entries.append({
                'rule_name': False,
                'group_name': _('User Account Login Access'),
                'old_role': _('Disabled') if is_enable else _('Enabled'),
                'new_role': action_label,
                'change_date': now,
                'source': source,
                'action': 'granted' if is_enable else 'revoked',
                'actor_id': actor.id if actor else False,
                'actor_name': actor_name,
                'user_id': u.id,
                'user_login': u.login,
                'employee_id': emp.id if emp else False,
                'employee_name': emp.name if emp else u.name,
                'details': reason,
            })
        if entries:
            self.sudo().create(entries)

    @api.model
    def _log_security_event(
        self, target_label, old_state, new_state, action, source, details,
        rule_id=False, rule_name=False,
    ):
        """Log configuration, bundle, rule-lifecycle, ACL, and record-rule events."""
        ctx = self.env.context
        if ctx.get('install_mode') or ctx.get('module_uninstall') or getattr(self.env.registry, '_init', False):
            return
        try:
            actor = self.env.user
            actor_name = actor.name if actor else 'System'
            now = fields.Datetime.now()
            self.sudo().create({
                'rule_id': rule_id or False,
                'rule_name': rule_name or False,
                'group_name': target_label,
                'old_role': old_state,
                'new_role': new_state,
                'change_date': now,
                'source': source,
                'action': action,
                'actor_id': actor.id if actor else False,
                'actor_name': actor_name,
                'employee_name': actor_name,
                'details': '[%s] %s' % (now.strftime('%Y-%m-%d %H:%M:%S'), details),
            })
        except Exception:
            _logger.exception("Could not write Role Activity Log security event (%s)", source)
