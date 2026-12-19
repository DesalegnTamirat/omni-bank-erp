# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError

DEFAULT_PRIVACY_POLICY_HTML = """
<div class="bunna-privacy-policy-body">
    <p><strong>Welcome to Bunna Bank S.C. Enterprise Portal.</strong></p>
    <p>By accessing and using this system, you acknowledge and agree to comply with Bunna Bank S.C.'s
    Information Security, Data Privacy, and Acceptable Use Policies:</p>
    <ul>
        <li>All system activities, record creations, updates, deletions, and administrative actions are subject to continuous audit logging and monitoring.</li>
        <li>Your user credentials are strictly personal and confidential. You must never share your password or active session with any other individual.</li>
        <li>Customer, employee, and financial data accessed through this platform must be handled in strict accordance with banking confidentiality regulations and may only be used for authorized business duties.</li>
        <li>Any suspected security incident, unauthorized access, or data discrepancy must be reported immediately to Information Security / HR / Audit.</li>
    </ul>
    <p>Click <strong>Accept &amp; Continue</strong> to record your acknowledgement and proceed to your workspace.</p>
</div>
""".strip()


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # ── Master Audit Control ──────────────────────────────────────────────
    audit_trail_enabled = fields.Boolean(
        string='Enable Audit Trail Logging',
        config_parameter='audit_trail.enabled',
        default=True,
    )

    # ── Feature 1: Log Retention ──────────────────────────────────────────
    audit_retention_days = fields.Integer(
        string='Audit Log Retention (Days)',
        config_parameter='audit.retention_days',
        default=365,
        help='Audit logs older than this number of days are archived into Audit History.',
    )

    # ── Feature 5: Privacy Policy Acceptance ──────────────────────────────
    audit_privacy_policy_enabled = fields.Boolean(
        string='Enforce First-Login Privacy Policy',
        config_parameter='audit.privacy_policy_enabled',
        default=True,
        help='Require users to accept the Privacy Policy on first login or when the policy version changes.',
    )
    audit_privacy_policy_title = fields.Char(
        string='Privacy Policy Title',
        config_parameter='audit.privacy_policy_title',
        default='Bunna Bank Data Privacy & Acceptable Use Policy',
    )
    audit_privacy_policy_content = fields.Html(
        string='Privacy Policy Content',
        sanitize=False,
        help='HTML content presented to users on the blocking Privacy Policy gate.',
    )
    audit_privacy_policy_version = fields.Char(
        string='Privacy Policy Version',
        config_parameter='audit.privacy_policy_version',
        default='1.0',
    )

    # ── Feature 6: Employee Profile Data Validation ───────────────────────
    audit_profile_validation_enabled = fields.Boolean(
        string='Enforce Employee Profile Confirmation',
        config_parameter='audit.profile_validation_enabled',
        default=True,
        help='Require employees (after Privacy Policy acceptance) to confirm or flag discrepancies on their HR profile.',
    )
    audit_profile_chat_push_enabled = fields.Boolean(
        string='Enable Profile Validation Chat Push Notifications',
        config_parameter='audit.profile_chat_push_enabled',
        default=True,
        help='Allow automated and manual Odoo Discuss chat reminders for unconfirmed employees.',
    )
    audit_profile_validation_cycle = fields.Integer(
        string='Current Profile Validation Cycle',
        config_parameter='audit.profile_validation_cycle',
        default=1,
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        icp = self.env['ir.config_parameter'].sudo()
        content = icp.get_param('audit.privacy_policy_content')
        res['audit_privacy_policy_content'] = content if content else DEFAULT_PRIVACY_POLICY_HTML
        return res

    def set_values(self):
        super().set_values()
        icp = self.env['ir.config_parameter'].sudo()
        for rec in self:
            if rec.audit_retention_days is not None and rec.audit_retention_days < 1:
                raise ValidationError(_('Audit Log Retention (Days) must be at least 1.'))
            icp.set_param(
                'audit.privacy_policy_content',
                rec.audit_privacy_policy_content or DEFAULT_PRIVACY_POLICY_HTML,
            )

    # ── Action Buttons ────────────────────────────────────────────────────
    def action_sync_audit_models(self):
        return self.env['audit.rule'].action_sync_models()

    def action_archive_expired_logs_now(self):
        self.ensure_one()
        days = self.audit_retention_days or 365
        if days < 1:
            raise ValidationError(_('Audit Log Retention (Days) must be at least 1.'))
        self.env['ir.config_parameter'].sudo().set_param('audit.retention_days', str(days))
        res = self.env['audit.log.archive'].archive_expired_logs(
            retention_days=days,
            trigger_type='manual',
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Log Retention Completed'),
                'message': res.get('summary') or _('Log archival completed.'),
                'type': 'success' if res.get('records_processed') else 'info',
                'sticky': False,
            },
        }

    @staticmethod
    def _bump_version(current_version):
        ver = (current_version or '1.0').strip()
        parts = ver.split('.')
        if parts and parts[-1].isdigit():
            parts[-1] = str(int(parts[-1]) + 1)
            return '.'.join(parts)
        return f'{ver}.1'

    def _save_audit_settings_params(self):
        icp = self.env['ir.config_parameter'].sudo()
        for rec in self:
            icp.set_param('audit.privacy_policy_enabled', str(bool(rec.audit_privacy_policy_enabled)))
            if rec.audit_privacy_policy_title:
                icp.set_param('audit.privacy_policy_title', rec.audit_privacy_policy_title)
            if rec.audit_privacy_policy_content:
                icp.set_param('audit.privacy_policy_content', rec.audit_privacy_policy_content)
            if rec.audit_privacy_policy_version:
                icp.set_param('audit.privacy_policy_version', rec.audit_privacy_policy_version.strip())
            icp.set_param('audit.profile_validation_enabled', str(bool(rec.audit_profile_validation_enabled)))
            icp.set_param('audit.profile_chat_push_enabled', str(bool(rec.audit_profile_chat_push_enabled)))

    def action_require_privacy_reacceptance(self):
        self.ensure_one()
        self._save_audit_settings_params()
        icp = self.env['ir.config_parameter'].sudo()
        current_ver = icp.get_param('audit.privacy_policy_version', self.audit_privacy_policy_version or '1.0')
        new_ver = self._bump_version(current_ver)
        icp.set_param('audit.privacy_policy_version', new_ver)

        # Reset acceptance flag on all internal/active users
        users = self.env['res.users'].sudo().search([('share', '=', False)])
        if users:
            users.write({'privacy_policy_accepted': False})

        self.env['audit.log'].sudo_create_log([{
            'event_type': 'privacy_acceptance',
            'module': 'audit_trail',
            'model_name': 'res.config.settings',
            'model_description': 'Privacy Policy Configuration',
            'res_id': 0,
            'res_name': f'Policy Version {new_ver}',
            'operation': 'write',
            'field_name': 'audit_privacy_policy_version',
            'field_description': 'Privacy Policy Version',
            'old_value': current_ver,
            'new_value': f'{new_ver} (Re-acceptance required for all users)',
            'user_id': self.env.user.id,
            'user_name': self.env.user.name,
            'user_login': self.env.user.login,
        }])

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Privacy Re-Acceptance Required'),
                'message': _('Policy version updated from %s to %s. All users must re-accept on next login.') % (
                    current_ver, new_ver
                ),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_reset_profile_confirmation_cycle(self):
        self.ensure_one()
        self._save_audit_settings_params()
        res = self.env['audit.profile.confirmation'].sudo().reset_confirmation_cycle()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Confirmation Cycle Reset'),
                'message': _('Started Profile Validation Cycle #%s for %s active employee(s).') % (
                    res['cycle'], res['employee_count']
                ),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_push_profile_chat_notifications(self):
        self.ensure_one()
        self._save_audit_settings_params()
        res = self.env['audit.profile.confirmation'].sudo().push_pending_chat_notifications(
            trigger_type='manual'
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Chat Notifications Pushed'),
                'message': res.get('summary') or _('Chat reminders dispatched.'),
                'type': 'success' if res.get('records_processed') else 'info',
                'sticky': False,
            },
        }
