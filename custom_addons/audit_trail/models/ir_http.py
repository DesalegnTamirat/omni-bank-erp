# -*- coding: utf-8 -*-
import json
import logging

from odoo import models, api, SUPERUSER_ID
from odoo.exceptions import AccessDenied
from odoo.http import request

_logger = logging.getLogger(__name__)

_AUDIT_LOCK_EXEMPT_PREFIXES = (
    '/web/login',
    '/web/session/logout',
    '/web/static',
    '/web/assets',
    '/web/image',
    '/web/binary',
    '/web/health',
    '/favicon.ico',
)

_AUDIT_EXEMPT_PREFIXES = (
    '/audit/privacy_policy',
    '/audit/profile_confirmation',
    '/audit_trail/',
    '/web/login',
    '/web/session',
    '/web/static',
    '/web/assets',
    '/web/image',
    '/web/binary',
    '/web/unregistered_employee',
    '/web/health',
    '/favicon.ico',
)

_AUDIT_FRONTEND_EXEMPT_PREFIXES = (
    '/jobs',
    '/job',
    '/my',
    '/ats',
    '/tender',
    '/policies',
    '/faqs',
    '/contactus',
    '/contact',
    '/aboutus',
    '/website',
)


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _dispatch(cls, endpoint):
        uid = request.session.uid if (request and hasattr(request, 'session') and request.session) else None
        if uid and uid != SUPERUSER_ID and request and request.httprequest:
            path = request.httprequest.path or ''
            if (
                'audit.login.lock' in request.env
                and not any(path.startswith(p) for p in _AUDIT_LOCK_EXEMPT_PREFIXES)
                and not path.startswith('/web/assets')
            ):
                cfg = request.env['audit.config'].sudo()._get_login_lock_settings_cached()
                if cfg.get('enabled'):
                    request.env.cr.execute(
                        """
                        SELECT locked_until, is_permanently_locked
                          FROM audit_login_lock
                         WHERE user_id = %s
                           AND (is_permanently_locked = TRUE OR locked_until > NOW() AT TIME ZONE 'UTC')
                         LIMIT 1
                        """,
                        (uid,),
                    )
                    if request.env.cr.fetchone():
                        lock_user = request.env['res.users'].sudo().browse(uid)
                        locked, lock_msg = lock_user._is_audit_login_locked_now()
                        if locked:
                            request.session.logout()
                            content_type = request.httprequest.content_type or ''
                            is_ajax = (
                                getattr(request.httprequest, 'is_json', False)
                                or 'json' in content_type
                                or path.startswith(('/web/dataset', '/web/webclient', '/web/action', '/web/session', '/jsonrpc'))
                            )
                            if is_ajax:
                                from werkzeug.wrappers import Response
                                body = json.dumps({
                                    'jsonrpc': '2.0',
                                    'id': None,
                                    'error': {
                                        'code': 401,
                                        'message': 'Account Locked',
                                        'data': {'message': lock_msg},
                                    },
                                })
                                return Response(body, status=200, content_type='application/json')
                            from werkzeug.utils import redirect
                            return redirect('/web/login', code=302)

            routing = getattr(endpoint, 'routing', {}) or {}
            is_backend_entry = (
                path == '/web'
                or path == '/odoo'
                or path.startswith('/odoo/')
                or path.startswith('/scoped_app/')
            )
            if (
                is_backend_entry
                and not routing.get('website', False)
                and not any(path.startswith(p) for p in _AUDIT_EXEMPT_PREFIXES)
                and not any(path.startswith(p) for p in _AUDIT_FRONTEND_EXEMPT_PREFIXES)
            ):
                user = request.env['res.users'].sudo().browse(uid)
                if user.exists() and not user._is_public() and not user.share:
                    from werkzeug.utils import redirect
                    if user.needs_privacy_policy_acceptance():
                        return redirect('/audit/privacy_policy', code=302)
                    if user.needs_profile_validation_confirmation():
                        return redirect('/audit/profile_confirmation', code=302)
                    if 'audit.module.access.policy' in request.env:
                        check = request.env['audit.module.access.policy'].sudo().check_direct_path_access(
                            path, user=user
                        )
                        if not check.get('allowed', True):
                            reason = check.get('reason') or "Access Denied"
                            if 'audit.log' in request.env:
                                request.env['audit.log'].sudo().log_module_access_denial(
                                    module_name=check.get('module') or '',
                                    action_ref=check.get('action_ref') or '',
                                    menu_id=check.get('menu_id') or False,
                                    requested_url=request.httprequest.full_path or path,
                                    reason=reason,
                                    user=user,
                                )
                            return cls._make_access_denied_http_response(reason)
            elif (
                (path.startswith('/web/dataset/call_kw')
                 or path.startswith('/web/dataset/call_button')
                 or path == '/jsonrpc')
                and not any(path.startswith(p) for p in _AUDIT_EXEMPT_PREFIXES)
            ):
                user = request.env['res.users'].sudo().browse(uid)
                if user.exists() and not user._is_public() and not user.share:
                    if user.needs_privacy_policy_acceptance():
                        raise AccessDenied("Privacy Policy acceptance is required before accessing system APIs.")

        return super()._dispatch(endpoint)

    @classmethod
    def _make_access_denied_http_response(cls, reason=''):
        """Return a clean HTTP 403 Access Denied response without exposing internal metadata."""
        html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <title>403 Access Denied</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
           background: #f6f4f1; color: #3b2f2f; margin: 0; display: flex; align-items: center;
           justify-content: center; min-height: 100vh; }
    .card { background: #fff; border: 1px solid #d4b996; border-top: 5px solid #8b2626;
            border-radius: 10px; max-width: 520px; padding: 32px 36px; box-shadow: 0 8px 24px rgba(0,0,0,.08); }
    h1 { margin: 0 0 12px; font-size: 22px; color: #8b2626; }
    p { margin: 0 0 20px; line-height: 1.5; color: #4a3f3a; }
    a { display: inline-block; padding: 9px 18px; background: #3b2f2f; color: #fff;
        text-decoration: none; border-radius: 6px; font-weight: 600; font-size: 14px; }
  </style>
</head>
<body>
  <div class="card">
    <h1>403 &mdash; Access Denied</h1>
    <p>You do not have permission to access this module or page. This attempt has been logged for security auditing.</p>
    <a href="/odoo">Return to Home</a>
  </div>
</body>
</html>"""
        return request.make_response(
            html,
            headers=[
                ('Content-Type', 'text/html; charset=utf-8'),
                ('Cache-Control', 'no-store'),
            ],
            status=403,
        )

    @api.model
    def session_info(self):
        info = super().session_info()
        user = self.env.user
        if user and not user._is_public() and user.id != SUPERUSER_ID and not user.share:
            info['audit_privacy_required'] = bool(user.needs_privacy_policy_acceptance())
            info['audit_profile_validation_required'] = bool(user.needs_profile_validation_confirmation())
        else:
            info['audit_privacy_required'] = False
            info['audit_profile_validation_required'] = False
        return info
