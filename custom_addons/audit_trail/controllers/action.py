# -*- coding: utf-8 -*-
import logging

from odoo import _, http
from odoo.exceptions import AccessError
from odoo.http import request
from odoo.addons.web.controllers.action import Action
from ..models.audit_module_access_policy import ADMIN_ONLY_MODELS

_logger = logging.getLogger(__name__)


class SecureAction(Action):
    """
    Server-side enforcement on /web/action/load, /web/action/run, and
    /web/action/load_breadcrumbs using centralized Module Access Policies,
    menu ancestor group inheritance, action group checks, and security logging.
    """

    @staticmethod
    def _log_denial(env, action_ref, check_res):
        if 'audit.log' not in env:
            return
        try:
            endpoint_path = request.httprequest.path if (request and request.httprequest) else '/web/action'
            env['audit.log'].sudo().log_module_access_denial(
                module_name=check_res.get('module') or '',
                action_ref=str(action_ref or ''),
                menu_id=check_res.get('menu_id') or False,
                requested_url=endpoint_path,
                reason=check_res.get('reason') or _("Access Denied"),
                user=env.user,
            )
        except Exception:
            _logger.exception("Failed to write module access denial audit log for %s", action_ref)

    @http.route('/web/action/load', type='jsonrpc', auth='user', readonly=False)
    def load(self, action_id, context=None, **kwargs):
        env = request.env
        if not env.is_superuser() and 'audit.module.access.policy' in env:
            menu_id = context.get('menu_id') if isinstance(context, dict) else None
            check_res = env['audit.module.access.policy'].sudo().authorize_action(
                action_id, user=env.user, menu_id=menu_id
            )
            if not check_res.get('allowed', True):
                _logger.warning(
                    "Action %s denied for user %s (id %s): %s",
                    action_id, env.user.login, env.uid, check_res.get('reason'),
                )
                self._log_denial(env, action_id, check_res)
                return self._denied_action(action_id)

        res = super().load(action_id, context=context, **kwargs)
        if isinstance(res, dict):
            res.setdefault('res_model', False)
        return res

    @http.route()
    def run(self, action_id, context=None):
        env = request.env
        if not env.is_superuser() and 'audit.module.access.policy' in env:
            menu_id = context.get('menu_id') if isinstance(context, dict) else None
            check_res = env['audit.module.access.policy'].sudo().authorize_action(
                action_id, user=env.user, menu_id=menu_id
            )
            if not check_res.get('allowed', True):
                reason = check_res.get('reason') or _("You don't have permission to execute this action.")
                _logger.warning(
                    "Server action %s denied for user %s (id %s): %s",
                    action_id, env.user.login, env.uid, reason,
                )
                self._log_denial(env, f"server:{action_id}", check_res)
                raise AccessError("[AUDIT_DENIED] " + str(reason))

        return super().run(action_id, context=context)

    @http.route('/web/action/load_breadcrumbs', type='jsonrpc', auth='user', readonly=False)
    def load_breadcrumbs(self, actions):
        env = request.env
        if not env.is_superuser() and not env.user.has_group('base.group_system') and actions:
            for item in actions:
                model_name = item.get('model') if isinstance(item, dict) else None
                if model_name and not item.get('action') and model_name in ADMIN_ONLY_MODELS:
                    self._log_denial(env, f"breadcrumb:{model_name}", {
                        'module': 'base',
                        'menu_id': False,
                        'reason': _("Breadcrumb model '%s' is restricted to Administrators.") % model_name,
                    })
                    raise AccessError(_("[AUDIT_DENIED] Access Denied"))
        return super().load_breadcrumbs(actions)

    # ------------------------------------------------------------------
    # Denied screen (client action rendered by access_denied.js)
    # ------------------------------------------------------------------
    @staticmethod
    def _denied_action(action_id):
        return {
            'type': 'ir.actions.client',
            'tag': 'audit_trail.access_denied',
            'name': _("Access Denied"),
            'target': 'current',
            'res_model': False,
            'params': {
                'title': _("Access Denied"),
                'message': _("You don't have permission to open this page. "
                             "If you think this is a mistake, contact your administrator."),
            },
        }