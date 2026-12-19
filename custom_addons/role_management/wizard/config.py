# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

CRON_XMLID = 'role_management.ir_cron_sync_auto_roles'
ADMIN_XMLID = 'role_management.group_role_admin'
NEVER_REVOKE_PARAM = 'role_management.never_revoke_group_ids'
BLOCK_SELF_ACCESS_PARAM = 'role_management.block_self_access_changes'


class HrAutoRoleConfig(models.TransientModel):
    _name = 'hr.auto.role.config'
    _description = 'Auto Access Roles Sync Settings'

    rule_text = fields.Text(string='How it works', readonly=True)
    cron_active = fields.Boolean(string='Scheduled Action Active')
    interval_number = fields.Integer(string='Run Every', default=1)
    interval_type = fields.Selection([
        ('minutes', 'Minutes'), ('hours', 'Hours'), ('days', 'Days'),
        ('weeks', 'Weeks'), ('months', 'Months'),
    ], string='Interval Unit', default='days')
    nextcall = fields.Datetime(string='Next Run')
    lastcall = fields.Datetime(string='Last Scheduled Run', readonly=True)
    last_change = fields.Char(string='Last Change Made', readonly=True)
    auto_user_count = fields.Integer(string='Auto-granted Accesses', readonly=True)
    auto_users = fields.Text(string='Auto-granted Users', readonly=True)
    never_revoke_group_ids = fields.Many2many(
        'res.groups', 'hr_auto_role_config_never_revoke_rel', 'config_id', 'group_id',
        string='Protected Roles (Never Auto-Revoke)',
        help="Roles listed here will never be automatically removed from active employees by automated rules when their criteria change.")
    block_self_access_changes = fields.Boolean(
        string='Block Self-Access Escalation / Revocation',
        default=True,
        help="When enabled, users (including Administrators) cannot escalate, revoke, or modify their own roles or active user status.")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        cron = self.env.ref(CRON_XMLID, raise_if_not_found=False)
        cron = cron.sudo() if cron else cron
        res['rule_text'] = _(
            "Each active rule grants its configured role to users whose employee meets the "
            "rule's condition, and removes it again when the condition stops being true. "
            "Only roles granted by this module are ever removed; roles given manually are "
            "never changed. Sync also runs immediately on employee, user, department, or "
            "operating unit changes (excluding rules set to 'No Scheduling').")
        if cron:
            res.update({
                'cron_active': cron.active,
                'interval_number': cron.interval_number,
                'interval_type': cron.interval_type,
                'nextcall': cron.nextcall,
                'lastcall': getattr(cron, 'lastcall', False) or False,
            })
        Grant = self.env['hr.auto.role.grant'].sudo()
        total_grants = Grant.search_count([])
        grants = Grant.search([], limit=200)
        res['auto_user_count'] = total_grants
        lines = ['%s: %s (%s)' % (g.rule_id.name, g.user_id.name, g.user_id.login) for g in grants]
        if total_grants > 200:
            lines.append(_('... and %d more (see Monitoring > Granted Users).', total_grants - 200))
        res['auto_users'] = '\n'.join(lines)
        raw = self.env['ir.config_parameter'].sudo().get_param('role_management.last_change', '')
        parts = raw.split('|')
        if len(parts) == 3:
            res['last_change'] = _('%(when)s: %(g)s granted, %(r)s revoked',
                                   when=parts[0], g=parts[1], r=parts[2])
        else:
            res['last_change'] = _('No grant or revoke recorded yet')
        never_gids = list(self.env['hr.auto.role.rule']._never_revoke_group_ids())
        existing_never = self.env['res.groups'].sudo().browse(never_gids).exists().ids if never_gids else []
        res['never_revoke_group_ids'] = [(6, 0, existing_never)]
        res['block_self_access_changes'] = self._is_self_access_blocked()
        return res

    @api.model
    def _is_self_access_blocked(self):
        val = self.env['ir.config_parameter'].sudo().get_param(BLOCK_SELF_ACCESS_PARAM, 'True')
        return str(val).strip().lower() not in ('0', 'false', 'no', 'off', '')

    @api.model
    def _check_self_access_change(self, target_users, action_label=None):
        """Block self-escalation or self-revocation when policy is active."""
        if (
            self.env.su
            or self.env.uid == 1
            or self.env.context.get('install_mode')
            or self.env.context.get('auto_role_sync')
            or not self._is_self_access_blocked()
        ):
            return
        actor_uid = self.env.uid
        self_hits = [u for u in target_users if u and u.id == actor_uid]
        if self_hits:
            login = self_hits[0].sudo().login or self.env.user.login
            verb = action_label or _('modify your own access roles or account status')
            raise AccessError(_(
                "Self-Access Policy Block: You are not allowed to %(verb)s (%(login)s). "
                "Ask another administrator to apply this change, or update "
                "'Block Self-Access Escalation / Revocation' in Sync Settings.",
                verb=verb, login=login,
            ))

    def _check_admin(self):
        if not self.env.user.has_group(ADMIN_XMLID):
            raise AccessError(_("Only Administrators can do this."))

    def _notify(self, message):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Auto Access Roles'),
                'message': message,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def action_save_schedule(self):
        self._check_admin()
        self.ensure_one()
        cron = self.env.ref(CRON_XMLID, raise_if_not_found=False)
        if not cron:
            raise UserError(_("The scheduled action was not found. Upgrade the module to recreate it."))
        if self.interval_number < 1:
            raise UserError(_("'Run Every' must be at least 1."))
        vals = {
            'active': self.cron_active,
            'interval_number': self.interval_number,
            'interval_type': self.interval_type,
        }
        if self.nextcall:
            vals['nextcall'] = self.nextcall
        cron.sudo().write(vals)
        self.env['ir.config_parameter'].sudo().set_param(
            NEVER_REVOKE_PARAM,
            ','.join(str(gid) for gid in self.never_revoke_group_ids.ids),
        )
        self.env['ir.config_parameter'].sudo().set_param(
            BLOCK_SELF_ACCESS_PARAM,
            'True' if self.block_self_access_changes else 'False',
        )
        protected_names = ', '.join(sorted(self.never_revoke_group_ids.mapped('display_name'))) or _('None')
        self_policy = _('Blocked') if self.block_self_access_changes else _('Allowed')
        self.env['hr.auto.role.log'].sudo()._log_security_event(
            target_label=_('Sync Settings & Access Policies'),
            old_state=_('Previous Settings'),
            new_state=_('Active=%s, Every %s %s | Block Self-Access=%s | Protected: %s',
                        self.cron_active, self.interval_number, self.interval_type, self_policy, protected_names),
            action='granted',
            source='config',
            details=_('Saved Sync Settings (Active=%(a)s, Every %(n)s %(t)s, Block Self-Access=%(s)s, Protected Roles: %(p)s).',
                      a=self.cron_active, n=self.interval_number, t=self.interval_type,
                      s=self_policy, p=protected_names),
        )
        return self._notify(_("Settings saved. Scheduled action is %(s)s, every %(n)s %(t)s.",
                              s=_('active') if self.cron_active else _('disabled'),
                              n=self.interval_number, t=self.interval_type))

    def action_run_sync(self):
        self._check_admin()
        result = self.env['hr.auto.role.rule'].sudo()._run_all(source='manual')
        return self._notify(_('Finished: %(g)s granted, %(r)s revoked.',
                              g=result.get('granted', 0), r=result.get('revoked', 0)))

    def action_view_log(self):
        self._check_admin()
        return self.env['ir.actions.act_window']._for_xml_id(
            'role_management.action_auto_role_log')
