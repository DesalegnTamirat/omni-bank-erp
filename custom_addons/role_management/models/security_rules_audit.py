# -*- coding: utf-8 -*-
import logging

from odoo import _, api, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

CORE_PROTECTED_GROUP_XMLIDS = (
    'base.group_system',
    'base.group_erp_manager',
    'role_management.group_role_admin',
    'role_management.group_role_user',
    'role_management.group_role_viewer',
)

CORE_PROTECTED_MODELS = {
    'res.users',
    'res.groups',
    'res.groups.privilege',
    'ir.model',
    'ir.model.access',
    'ir.rule',
    'ir.module.module',
    'ir.config_parameter',
}


def _is_core_protected_model_name(model_name):
    return bool(model_name) and (
        model_name in CORE_PROTECTED_MODELS
        or model_name.startswith('hr.auto.role.')
        or model_name.startswith('hr.role.')
        or model_name.startswith('role.overview.')
    )


def _format_perms(rec):
    flags = []
    if rec.perm_read:
        flags.append('R')
    if rec.perm_write:
        flags.append('W')
    if rec.perm_create:
        flags.append('C')
    if rec.perm_unlink:
        flags.append('D')
    return '/'.join(flags) or 'None'


def _should_log_security(env):
    ctx = env.context
    if ctx.get('install_mode') or ctx.get('module_uninstall') or getattr(env.registry, '_init', False):
        return False
    return 'hr.auto.role.log' in env


class IrModelAccessAudit(models.Model):
    _inherit = 'ir.model.access'

    @api.model
    def _protected_group_ids(self):
        gids = set()
        for xmlid in CORE_PROTECTED_GROUP_XMLIDS:
            grp = self.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                gids.add(grp.id)
        return gids

    def _check_security_boundary(self):
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        protected_gids = self._protected_group_ids()
        for rec in self:
            model_name = rec.model_id.model
            if _is_core_protected_model_name(model_name):
                raise AccessError(_(
                    "Only System Administrators (Settings) may modify Model Access Rights on '%s'.",
                    model_name,
                ))
            if rec.group_id and rec.group_id.id in protected_gids:
                raise AccessError(_(
                    "Only System Administrators (Settings) may modify Model Access Rights for group '%s'.",
                    rec.group_id.display_name,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._check_security_boundary()
        if _should_log_security(self.env):
            Log = self.env['hr.auto.role.log'].sudo()
            for rec in records.sudo():
                grp = rec.group_id.display_name if rec.group_id else _('All Users (Global)')
                perms = _format_perms(rec)
                Log._log_security_event(
                    target_label=_('ACL: %(model)s [%(grp)s]', model=rec.model_id.model, grp=grp),
                    old_state=_('None'),
                    new_state='%s (%s)' % (rec.name, perms),
                    action='granted' if rec.active else 'revoked',
                    source='security_acl',
                    details=_('Created Model Access "%(name)s" on %(model)s for %(grp)s [%(perms)s].',
                              name=rec.name, model=rec.model_id.model, grp=grp, perms=perms),
                )
        return records

    def write(self, vals):
        self._check_security_boundary()
        snap = {}
        log_it = _should_log_security(self.env)
        if log_it:
            for rec in self.sudo():
                snap[rec.id] = {
                    'active': rec.active,
                    'perms': _format_perms(rec),
                    'grp': rec.group_id.display_name if rec.group_id else _('All Users (Global)'),
                    'model': rec.model_id.model,
                    'name': rec.name,
                }
        res = super().write(vals)
        self._check_security_boundary()
        if log_it:
            Log = self.env['hr.auto.role.log'].sudo()
            for rec in self.sudo():
                prev = snap.get(rec.id, {})
                new_perms = _format_perms(rec)
                new_grp = rec.group_id.display_name if rec.group_id else _('All Users (Global)')
                old_desc = '%s (%s)%s' % (
                    prev.get('name', ''), prev.get('perms', ''),
                    '' if prev.get('active', True) else ' [Archived]',
                )
                new_desc = '%s (%s)%s' % (
                    rec.name, new_perms,
                    '' if rec.active else ' [Archived]',
                )
                Log._log_security_event(
                    target_label=_('ACL: %(model)s [%(grp)s]', model=rec.model_id.model, grp=new_grp),
                    old_state=old_desc,
                    new_state=new_desc,
                    action='revoked' if vals.get('active') is False else 'granted',
                    source='security_acl',
                    details=_('Updated Model Access "%(name)s" on %(model)s [%(old)s → %(new)s].',
                              name=rec.name, model=rec.model_id.model, old=old_desc, new=new_desc),
                )
        return res

    def unlink(self):
        self._check_security_boundary()
        snap = []
        if _should_log_security(self.env):
            for rec in self.sudo():
                snap.append({
                    'label': _('ACL: %(model)s [%(grp)s]',
                               model=rec.model_id.model,
                               grp=rec.group_id.display_name if rec.group_id else _('All Users (Global)')),
                    'old': '%s (%s)' % (rec.name, _format_perms(rec)),
                    'name': rec.name,
                    'model': rec.model_id.model,
                })
        res = super().unlink()
        if snap:
            Log = self.env['hr.auto.role.log'].sudo()
            for item in snap:
                Log._log_security_event(
                    target_label=item['label'],
                    old_state=item['old'],
                    new_state=_('Deleted'),
                    action='revoked',
                    source='security_acl',
                    details=_('Deleted Model Access "%(name)s" on %(model)s.',
                              name=item['name'], model=item['model']),
                )
        return res


class IrRuleAudit(models.Model):
    _inherit = 'ir.rule'

    def _check_security_boundary(self):
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        protected_gids = self.env['ir.model.access']._protected_group_ids()
        for rec in self:
            model_name = rec.model_id.model
            if _is_core_protected_model_name(model_name):
                raise AccessError(_(
                    "Only System Administrators (Settings) may modify Record Rules on '%s'.",
                    model_name,
                ))
            if any(g.id in protected_gids for g in rec.groups):
                raise AccessError(_(
                    "Only System Administrators (Settings) may modify Record Rules targeting protected system groups.",
                ))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._check_security_boundary()
        if _should_log_security(self.env):
            Log = self.env['hr.auto.role.log'].sudo()
            for rec in records.sudo():
                grps = ', '.join(rec.groups.mapped('display_name')) if rec.groups else _('Global (All Users)')
                perms = _format_perms(rec)
                Log._log_security_event(
                    target_label=_('Record Rule: %(model)s — %(name)s',
                                   model=rec.model_id.model, name=rec.name or ''),
                    old_state=_('None'),
                    new_state='%s (%s)' % (grps, perms),
                    action='granted' if rec.active else 'revoked',
                    source='security_rule',
                    details=_('Created Record Rule "%(name)s" on %(model)s [%(perms)s] domain=%(dom)s.',
                              name=rec.name, model=rec.model_id.model, perms=perms,
                              dom=rec.domain_force or '[]'),
                )
        return records

    def write(self, vals):
        self._check_security_boundary()
        snap = {}
        log_it = _should_log_security(self.env)
        if log_it:
            for rec in self.sudo():
                snap[rec.id] = {
                    'active': rec.active,
                    'perms': _format_perms(rec),
                    'dom': rec.domain_force or '[]',
                    'name': rec.name or '',
                    'model': rec.model_id.model,
                }
        res = super().write(vals)
        self._check_security_boundary()
        if log_it:
            Log = self.env['hr.auto.role.log'].sudo()
            for rec in self.sudo():
                prev = snap.get(rec.id, {})
                new_perms = _format_perms(rec)
                old_desc = '%s %s%s' % (
                    prev.get('perms', ''), prev.get('dom', ''),
                    '' if prev.get('active', True) else ' [Archived]',
                )
                new_desc = '%s %s%s' % (
                    new_perms, rec.domain_force or '[]',
                    '' if rec.active else ' [Archived]',
                )
                Log._log_security_event(
                    target_label=_('Record Rule: %(model)s — %(name)s',
                                   model=rec.model_id.model, name=rec.name or ''),
                    old_state=old_desc,
                    new_state=new_desc,
                    action='revoked' if vals.get('active') is False else 'granted',
                    source='security_rule',
                    details=_('Updated Record Rule "%(name)s" on %(model)s [%(old)s → %(new)s].',
                              name=rec.name, model=rec.model_id.model, old=old_desc, new=new_desc),
                )
        return res

    def unlink(self):
        self._check_security_boundary()
        snap = []
        if _should_log_security(self.env):
            for rec in self.sudo():
                snap.append({
                    'label': _('Record Rule: %(model)s — %(name)s',
                               model=rec.model_id.model, name=rec.name or ''),
                    'old': '%s (%s)' % (_format_perms(rec), rec.domain_force or '[]'),
                    'name': rec.name or '',
                    'model': rec.model_id.model,
                })
        res = super().unlink()
        if snap:
            Log = self.env['hr.auto.role.log'].sudo()
            for item in snap:
                Log._log_security_event(
                    target_label=item['label'],
                    old_state=item['old'],
                    new_state=_('Deleted'),
                    action='revoked',
                    source='security_rule',
                    details=_('Deleted Record Rule "%(name)s" on %(model)s.',
                              name=item['name'], model=item['model']),
                )
        return res
