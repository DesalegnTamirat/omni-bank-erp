# -*- coding: utf-8 -*-
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


EVENT_TYPE_SELECTION = [
    ('data_change', 'Data Change'),
    ('module_lifecycle', 'Module Lifecycle'),
    ('privacy_acceptance', 'Privacy Policy Acceptance'),
    ('profile_confirmation', 'Profile Confirmation'),
    ('profile_discrepancy', 'Profile Discrepancy'),
    ('retention_archive', 'Log Retention / Archive'),
    ('cron_execution', 'Cron Execution'),
    ('module_access_denied', 'Module Access Denied'),
    ('login_security', 'Login Security / Lockout'),
]

OPERATION_SELECTION = [
    ('create', 'Create'),
    ('write', 'Write / Update'),
    ('unlink', 'Delete'),
    ('install', 'Module Install'),
    ('upgrade', 'Module Upgrade'),
    ('uninstall', 'Module Uninstall'),
    ('accept', 'Policy Accepted'),
    ('decline', 'Policy Declined'),
    ('confirm', 'Profile Confirmed'),
    ('discrepancy', 'Discrepancy Reported'),
    ('archive', 'Retention Archive'),
    ('cron', 'Cron Execution'),
    ('access_denied', 'Access Denied'),
    ('login_failed', 'Wrong Password'),
    ('account_locked', 'Account Locked'),
    ('account_unlocked', 'Account Unlocked'),
]

_SENSITIVE_QUERY_KEYS = frozenset({
    'password', 'passwd', 'pwd', 'token', 'access_token', 'refresh_token',
    'session_id', 'sid', 'secret', 'api_key', 'apikey', 'key', 'auth', 'csrf_token',
})


class AuditLog(models.Model):
    """
    CBS-style Audit Log Table.
    One row per field change (write) or one row per record / compliance / lifecycle event.
    """
    _name = 'audit.log'
    _description = 'Audit Log'
    _order = 'create_date desc, id desc'
    _rec_name = 'display_name_computed'

    # ── Event classification ──────────────────────────────────────────────
    event_type = fields.Selection(
        EVENT_TYPE_SELECTION,
        string='Event Type',
        default='data_change',
        required=True,
        index=True,
    )
    transaction_id = fields.Char(
        string='Transaction ID',
        index=True,
        readonly=True,
        help='Shared identifier correlating multiple field/record changes saved in the same ORM operation.',
    )

    # ── What was changed ──────────────────────────────────────────────────
    module = fields.Char(
        string='Module', index=True,
        help='Odoo module that owns the changed model or lifecycle event'
    )
    model_id = fields.Many2one(
        'ir.model', string='Model', ondelete='set null', index=True
    )
    model_name = fields.Char(string='Model (Technical)', index=True)
    model_description = fields.Char(string='Model Label')
    res_id = fields.Integer(string='Record ID', index=True)
    res_name = fields.Char(string='Record Name')

    # ── What operation ────────────────────────────────────────────────────
    operation = fields.Selection(
        OPERATION_SELECTION,
        string='Operation', required=True, index=True
    )

    # ── Field-level detail (for write operations) ─────────────────────────
    field_id = fields.Many2one(
        'ir.model.fields', string='Field', ondelete='set null'
    )
    field_name = fields.Char(string='Field (Technical)')
    field_description = fields.Char(string='Field Label')
    field_type = fields.Char(string='Field Type')
    old_value = fields.Text(string='Old Value')
    new_value = fields.Text(string='New Value')

    # ── Module lifecycle metadata ─────────────────────────────────────────
    version_before = fields.Char(string='Version Before')
    version_after = fields.Char(string='Version After')
    state_before = fields.Char(string='State Before')
    state_after = fields.Char(string='State After')

    # ── Who / When / Where ────────────────────────────────────────────────
    user_id = fields.Many2one(
        'res.users', string='User', ondelete='set null', index=True
    )
    user_name = fields.Char(string='User Name')
    user_login = fields.Char(string='User Login')
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', ondelete='set null', index=True
    )
    employee_name = fields.Char(string='Employee Name')
    ip_address = fields.Char(string='IP Address')
    create_date = fields.Datetime(
        string='Date & Time', readonly=True, index=True
    )

    # ── Security access audit metadata ────────────────────────────────────
    requested_url = fields.Char(string='Requested URL / Endpoint', index=True)
    action_ref = fields.Char(string='Action Reference', index=True)
    menu_id = fields.Many2one('ir.ui.menu', string='Restricted Menu', ondelete='set null')
    access_decision = fields.Selection(
        [('allowed', 'Allowed'), ('denied', 'Denied')],
        string='Access Decision',
        index=True,
    )
    denial_reason = fields.Text(string='Reason for Denial')

    # ── Computed display ──────────────────────────────────────────────────
    display_name_computed = fields.Char(
        string='Audit Display Name', compute='_compute_display_name_field', store=False
    )

    @api.depends('operation', 'model_description', 'model_name', 'res_name', 'field_description')
    def _compute_display_name_field(self):
        for log in self:
            parts = [(log.operation or 'event').upper(), log.model_description or log.model_name or 'System']
            if log.res_name:
                parts.append(f'"{log.res_name}"')
            if log.field_description and log.operation == 'write':
                parts.append(f'[{log.field_description}]')
            log.display_name_computed = ' / '.join(parts)

    # ── Prevent any modification of audit logs ────────────────────────────
    def write(self, vals):
        raise ValidationError(
            _('Audit logs are immutable and cannot be modified.')
        )

    def unlink(self):
        # Active audit logs can only be removed internally (e.g. by retention/archival running as superuser)
        if not self.env.su:
            raise ValidationError(
                _('Active audit logs are immutable and can only be purged by the system archival process.')
            )
        return super().unlink()

    # ── Utility: bulk create (bypass ORM overhead) ────────────────────────
    @api.model
    def sudo_create_log(self, vals_list):
        """
        Fast log creation that enriches employee linkage and bypasses write restrictions.
        """
        if not vals_list:
            return self.browse()

        # Enrich employee_id / employee_name from user_id when not provided
        user_ids = {
            v['user_id'] for v in vals_list
            if v.get('user_id') and not v.get('employee_id')
        }
        emp_by_user = {}
        if user_ids and 'hr.employee' in self.env:
            try:
                employees = self.env['hr.employee'].sudo().with_context(active_test=False).search(
                    [('user_id', 'in', list(user_ids))],
                    order='active desc, id asc',
                )
                for emp in employees:
                    if emp.user_id and emp.user_id.id not in emp_by_user:
                        emp_by_user[emp.user_id.id] = (emp.id, emp.name)
            except Exception:
                pass

        enriched = []
        for vals in vals_list:
            row = dict(vals)
            if not row.get('event_type'):
                row['event_type'] = 'data_change'
            uid = row.get('user_id')
            if uid and not row.get('employee_id') and uid in emp_by_user:
                emp_id, emp_name = emp_by_user[uid]
                row['employee_id'] = emp_id
                row.setdefault('employee_name', emp_name)
            elif row.get('employee_id') and not row.get('employee_name') and 'hr.employee' in self.env:
                emp = self.env['hr.employee'].sudo().browse(row['employee_id'])
                if emp.exists():
                    row['employee_name'] = emp.name
            enriched.append(row)

        return super(AuditLog, self.sudo()).create(enriched)

    @api.model
    def _sanitize_url(self, raw_url):
        """Strip query parameters that could contain passwords, tokens, or session secrets."""
        if not raw_url:
            return ''
        try:
            parts = urlsplit(str(raw_url))
            if not parts.query:
                return parts.path or str(raw_url)
            safe_params = [
                (k, '***' if k.lower() in _SENSITIVE_QUERY_KEYS else v)
                for k, v in parse_qsl(parts.query, keep_blank_values=True)
            ]
            return urlunsplit(('', '', parts.path, urlencode(safe_params), ''))
        except Exception:
            return str(raw_url).split('?', 1)[0]

    @api.model
    def log_module_access_denial(
        self,
        module_name='',
        action_ref='',
        menu_id=False,
        requested_url='',
        reason='',
        user=None,
        ip_address='',
    ):
        """Record an immutable security audit entry whenever unauthorized module access is blocked."""
        u = (user or self.env.user).sudo()
        if not ip_address:
            try:
                from odoo.http import request as http_req
                if http_req and http_req.httprequest:
                    ip_address = (
                        http_req.httprequest.headers.get('X-Forwarded-For', '').split(',')[0].strip()
                        or http_req.httprequest.remote_addr
                        or ''
                    )
            except Exception:
                ip_address = ''

        safe_url = self._sanitize_url(requested_url)
        menu_name = ''
        valid_menu_id = False
        if menu_id:
            try:
                menu_rec = self.env['ir.ui.menu'].sudo().browse(int(menu_id))
                if menu_rec.exists():
                    valid_menu_id = menu_rec.id
                    menu_name = menu_rec.complete_name or menu_rec.name or ''
            except Exception:
                valid_menu_id = False

        res_name = str(action_ref or menu_name or safe_url or module_name or 'Restricted Entry')
        return self.sudo_create_log([{
            'event_type': 'module_access_denied',
            'operation': 'access_denied',
            'module': module_name or 'unknown',
            'model_name': 'audit.module.access.policy',
            'model_description': 'Module Access Security',
            'res_id': valid_menu_id or 0,
            'res_name': res_name[:250],
            'user_id': u.id if u and u.exists() else False,
            'user_name': u.name if u and u.exists() else '',
            'user_login': u.login if u and u.exists() else '',
            'ip_address': ip_address,
            'requested_url': safe_url[:500] if safe_url else '',
            'action_ref': str(action_ref or '')[:250],
            'menu_id': valid_menu_id,
            'access_decision': 'denied',
            'denial_reason': reason or _('Access Denied'),
            'new_value': reason or _('Access Denied'),
        }])

    @api.model
    def log_login_security_event(
        self,
        operation='login_failed',
        user=None,
        user_login='',
        ip_address='',
        requested_url='',
        old_value='',
        new_value='',
        reason='',
    ):
        """Record login failure, account lock, or admin unlock events in audit.log."""
        u = user.sudo() if (user and user.exists()) else False
        login_val = (u.login if u else '') or (user_login or '')
        name_val = (u.name if u else '') or login_val or 'Unknown'
        return self.sudo_create_log([{
            'event_type': 'login_security',
            'operation': operation,
            'module': 'audit_trail',
            'model_name': 'res.users',
            'model_description': 'User Authentication Security',
            'res_id': u.id if u else 0,
            'res_name': login_val[:250] if login_val else 'Unknown User',
            'field_name': 'login_locked_until',
            'field_description': 'Login Lock State',
            'old_value': old_value or '',
            'new_value': new_value or reason or '',
            'user_id': u.id if u else False,
            'user_name': name_val,
            'user_login': login_val,
            'ip_address': ip_address or '',
            'requested_url': self._sanitize_url(requested_url)[:500] if requested_url else '',
            'access_decision': 'allowed' if operation == 'account_unlocked' else 'denied',
            'denial_reason': reason or new_value or '',
        }])
