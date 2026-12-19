# -*- coding: utf-8 -*-
import logging

from odoo import models, fields, api, modules, _
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)


def _get_client_ip():
    try:
        from odoo.http import request
        if request and request.httprequest:
            xff = request.httprequest.environ.get('HTTP_X_FORWARDED_FOR', '')
            return xff.split(',')[0].strip() if xff else (request.httprequest.remote_addr or '')
    except Exception:
        pass
    return ''


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    # ------------------------------------------------------------------
    # Access guard: only system admins may browse Apps via RPC
    # ------------------------------------------------------------------
    def _audit_require_admin(self):
        if self.env.is_superuser():
            return
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_("[AUDIT_DENIED] You are not allowed to access Apps."))

    @api.model
    def web_search_read(self, *args, **kwargs):
        self._audit_require_admin()
        return super().web_search_read(*args, **kwargs)

    def web_read(self, *args, **kwargs):
        self._audit_require_admin()
        return super().web_read(*args, **kwargs)

    @api.model
    def web_read_group(self, *args, **kwargs):
        self._audit_require_admin()
        return super().web_read_group(*args, **kwargs)

    @api.model
    def search_panel_select_range(self, *args, **kwargs):
        self._audit_require_admin()
        return super().search_panel_select_range(*args, **kwargs)

    # ------------------------------------------------------------------
    # Module lifecycle audit logging (unchanged)
    # ------------------------------------------------------------------
    def _snapshot_module_states(self):
        return {
            mod.id: {
                'name': mod.name,
                'shortdesc': mod.shortdesc or mod.name,
                'state_before': mod.state or '',
                'version_before': mod.installed_version or mod.latest_version or '',
            }
            for mod in self
        }

    @api.model
    def _write_module_lifecycle_logs(self, action_type, snapshots, after_records=None):
        if 'audit.log' not in self.env or not snapshots:
            return
        after_map = {m.id: m for m in after_records} if after_records is not None else {}
        user = self.env.user
        ip_addr = _get_client_ip()
        ir_model = self.env['ir.model'].sudo().search([('model', '=', 'ir.module.module')], limit=1)
        logs = []
        for mod_id, snap in snapshots.items():
            after_mod = after_map.get(mod_id)
            if after_mod is None:
                after_mod = self.sudo().browse(mod_id)
            state_after = after_mod.state if after_mod.exists() else snap['state_before']
            version_after = (
                (after_mod.installed_version or after_mod.latest_version or '')
                if after_mod.exists()
                else snap['version_before']
            )
            if action_type == 'uninstall' and state_after == 'uninstalled':
                version_after = ''

            logs.append({
                'event_type': 'module_lifecycle',
                'module': snap['name'],
                'model_id': ir_model.id if ir_model else False,
                'model_name': 'ir.module.module',
                'model_description': 'Module',
                'res_id': mod_id,
                'res_name': f"{snap['shortdesc']} ({snap['name']})",
                'operation': action_type,
                'field_name': 'state',
                'field_description': 'Module Lifecycle',
                'field_type': 'selection',
                'version_before': snap['version_before'],
                'version_after': version_after,
                'state_before': snap['state_before'],
                'state_after': state_after,
                'old_value': f"State: {snap['state_before']} | Version: {snap['version_before'] or 'N/A'}",
                'new_value': f"State: {state_after} | Version: {version_after or 'N/A'}",
                'user_id': user.id if user else False,
                'user_name': user.name if user else 'System',
                'user_login': user.login if user else 'system',
                'ip_address': ip_addr,
            })

        if logs:
            self.env['audit.log'].sudo_create_log(logs)

    def _button_immediate_function(self, function):
        snapshots = self._snapshot_module_states()
        fname = getattr(function, '__name__', '')
        if 'uninstall' in fname:
            action_type = 'uninstall'
        elif 'upgrade' in fname:
            action_type = 'upgrade'
        else:
            action_type = 'install'

        res = super(
            IrModuleModule,
            self.with_context(audit_skip_module_lifecycle=True),
        )._button_immediate_function(function)

        # Runs on the newly reloaded registry; write & commit so record persists across reloads
        try:
            if 'audit.log' in self.env:
                after_mods = self.env['ir.module.module'].sudo().browse(list(snapshots.keys()))
                self.env['ir.module.module']._write_module_lifecycle_logs(
                    action_type, snapshots, after_records=after_mods
                )
                if not modules.module.current_test:
                    self.env.cr.commit()
        except Exception as exc:
            _logger.warning('audit_trail: Failed to log module lifecycle after registry reload: %s', exc)
        return res

    def button_install(self):
        if self.env.context.get('audit_skip_module_lifecycle'):
            return super().button_install()
        snapshots = self._snapshot_module_states()
        res = super().button_install()
        self._write_module_lifecycle_logs('install', snapshots, after_records=self)
        return res

    def button_upgrade(self):
        if self.env.context.get('audit_skip_module_lifecycle'):
            return super().button_upgrade()
        snapshots = self._snapshot_module_states()
        res = super().button_upgrade()
        self._write_module_lifecycle_logs('upgrade', snapshots, after_records=self)
        return res

    def button_uninstall(self):
        if self.env.context.get('audit_skip_module_lifecycle'):
            return super().button_uninstall()
        snapshots = self._snapshot_module_states()
        res = super().button_uninstall()
        self._write_module_lifecycle_logs('uninstall', snapshots, after_records=self)
        return res