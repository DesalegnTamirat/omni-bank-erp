# -*- coding: utf-8 -*-
import base64

from odoo import models, fields, api, tools, _
from odoo.exceptions import ValidationError
from odoo.tools import file_open
from .audit_delete_policy import DELETE_POLICY_SELECTION, invalidate_delete_policy_cache
from .res_config_settings import DEFAULT_PRIVACY_POLICY_HTML

DEFAULT_PROFILE_CONFIRMATION_HTML = """
<div class="bunna-profile-validation-intro">
    <p>Please carefully verify your current HR &amp; Payroll profile details shown below.</p>
    <ul>
        <li>If every field is accurate, click <strong>Confirm Data is Correct</strong>.</li>
        <li>If any value is outdated or incorrect, click <strong>Mark Incorrect &amp; Submit Discrepancy Notes</strong> and describe the needed correction so HR &amp; Audit can review it.</li>
    </ul>
</div>
""".strip()

DEFAULT_PROFILE_REVALIDATION_HTML = """
<div class="bunna-profile-revalidation-intro">
    <p><strong>Your profile data has been updated.</strong></p>
    <p>HR / Audit has reviewed and updated your employee record following your previous feedback or validation cycle update.
    Please inspect your refreshed values below and click <strong>Confirm Data is Correct</strong> if everything is now accurate,
    or submit further notes if any correction is still needed.</p>
</div>
""".strip()

DEFAULT_PROFILE_FIELD_NAMES = [
    'name',
    'identification_id',
    'job_position',
    'job_id',
    'default_operating_unit_id',
    'department_id',
    'grade_id',
    'level_id',
    'parent_id',
    'work_email',
    'work_phone',
]


class AuditConfig(models.Model):
    _name = 'audit.config'
    _description = 'Audit Trail Settings & Configuration'

    name = fields.Char(string="Configuration Name", default="Audit Trail Settings", required=True)

    # ── General & Log Retention ───────────────────────────────────────────
    audit_trail_enabled = fields.Boolean(
        string="Enable Audit Trail Logging",
        default=True,
        help="Master toggle switch for Audit Trail tracking across configured models.",
    )
    audit_exclude_odoobot_logs = fields.Boolean(
        string="Exclude OdooBot Automated Logs",
        default=True,
        help="Recommended: Skip high-volume automated ORM writes performed by OdooBot (ID=1) during background crons "
             "while still recording human user actions, cron history, retention runs, and module lifecycle events.",
    )
    audit_exclude_import_logs = fields.Boolean(
        string="Exclude CSV / Excel Import Logs",
        default=False,
        help="When disabled (recommended), bulk CSV/Excel imports are audited like regular user writes. "
             "Enable only during massive initial data migrations to reduce log volume.",
    )
    audit_retention_days = fields.Integer(
        string="Log Retention Period (Days)",
        default=365,
        help="Audit logs older than this number of days are archived into immutable Audit History (audit.log.archive).",
    )

    # ── Privacy Policy Gate ───────────────────────────────────────────────
    audit_privacy_policy_enabled = fields.Boolean(
        string="Enforce First-Login Privacy Policy",
        default=True,
        help="Require users to accept the Privacy Policy on first login or when the policy version changes.",
    )
    audit_privacy_policy_title = fields.Char(
        string="Privacy Policy Title",
        default="Bunna Bank Data Privacy & Acceptable Use Policy",
    )
    audit_privacy_policy_version = fields.Char(
        string="Privacy Policy Version",
        default="1.0",
    )
    audit_privacy_policy_content = fields.Html(
        string="Privacy Policy Content",
        sanitize=False,
        default=lambda self: DEFAULT_PRIVACY_POLICY_HTML,
    )
    audit_privacy_policy_logo = fields.Binary(
        string="Privacy Policy Screen Logo",
        default=lambda self: self._default_bunna_logo_base64(),
        attachment=False,
        help="Base64 logo displayed on the First-Login Privacy Policy screen. Defaults to the Bunna Bank Website header logo.",
    )

    # ── Employee Profile Data Confirmation ────────────────────────────────
    audit_profile_validation_enabled = fields.Boolean(
        string="Enforce Employee Profile Confirmation",
        default=True,
        help="After accepting the Privacy Policy, require employees to confirm their HR profile details or report discrepancies.",
    )
    audit_profile_chat_push_enabled = fields.Boolean(
        string="Enable Chat Push Notifications",
        default=True,
        help="Allow automated and manual Odoo Discuss chat reminders for unconfirmed employees.",
    )
    audit_profile_validation_cycle = fields.Integer(
        string="Current Validation Cycle",
        default=1,
        readonly=True,
    )
    audit_profile_confirmation_title = fields.Char(
        string="Confirmation Page Title",
        default="Employee Profile Data Validation",
    )
    audit_profile_confirmation_intro = fields.Html(
        string="Confirmation Page Instructions",
        sanitize=False,
        default=lambda self: DEFAULT_PROFILE_CONFIRMATION_HTML,
    )
    audit_profile_revalidation_title = fields.Char(
        string="Post-Update / Second-Time Title",
        default="Profile Updated — Please Re-Confirm Your Information",
    )
    audit_profile_revalidation_intro = fields.Html(
        string="Post-Update / Second-Time Message",
        sanitize=False,
        default=lambda self: DEFAULT_PROFILE_REVALIDATION_HTML,
    )
    audit_profile_show_salary = fields.Boolean(
        string="Display Basic Salary / Wage",
        default=True,
        help="Include current contract/version Basic Salary / Wage on the employee confirmation screen.",
    )
    audit_profile_confirmation_logo = fields.Binary(
        string="Profile Confirmation Screen Logo",
        default=lambda self: self._default_bunna_logo_base64(),
        attachment=False,
        help="Base64 logo displayed on the Employee Profile Confirmation screen. Defaults to the Bunna Bank Website header logo.",
    )
    audit_profile_field_ids = fields.Many2many(
        'ir.model.fields',
        'audit_config_profile_field_rel',
        'config_id',
        'field_id',
        string="Selectable Employee Fields to Revalidate",
        domain="[('model_id.model', '=', 'hr.employee'), ('ttype', 'not in', ('one2many', 'many2many', 'binary'))]",
        help="Select which hr.employee fields are displayed to employees for profile data confirmation.",
    )
    audit_discrepancy_recipient_ids = fields.Many2many(
        'hr.employee',
        'audit_config_discrepancy_recipient_rel',
        'config_id',
        'employee_id',
        string="Discrepancy Escalation Recipients",
        domain="[('active', '=', True), ('user_id', '!=', False)]",
        help="Employees who receive direct Odoo Chat notifications when any employee reports a profile discrepancy. "
             "Leave empty to notify all Audit & HR Managers.",
    )

    # ── Existing Deletion Policy Fields (kept intact) ─────────────────────
    deletion_policy_enabled = fields.Boolean(
        string="Enforce Centralized Deletion Policy",
        default=True,
    )
    default_delete_policy = fields.Selection(
        DELETE_POLICY_SELECTION,
        string="Default Deletion Policy",
        required=True,
        default='soft',
    )
    module_policy_ids = fields.One2many(
        'audit.delete.policy',
        'config_id',
        string="Module Deletion Policies",
    )

    # ── Wrong Password Login Lockout Configuration ────────────────────────
    login_lock_enabled = fields.Boolean(
        string="Enable Wrong Password Lock",
        default=True,
        help="Lock user accounts and block database access after repeated wrong password attempts according to the configured tiers.",
    )
    login_lock_reset_minutes = fields.Integer(
        string="Reset Failure Counter After (Minutes)",
        default=60,
        help="Automatically reset the user's failed attempt counter if no new wrong password occurs within this window (0 = reset only on successful login or admin unlock).",
    )
    login_lock_show_remaining_attempts = fields.Boolean(
        string="Show Remaining Attempts on Login",
        default=True,
        help="When a wrong password is entered (before lockout), warn the user how many attempts remain before the account is locked.",
    )
    login_lock_terminate_sessions = fields.Boolean(
        string="Terminate Active Sessions When Locked",
        default=True,
        help="Deactivate any existing active sessions for the user as soon as their account is locked.",
    )
    login_lock_rule_ids = fields.One2many(
        'audit.login.lock.rule',
        'config_id',
        string="Lockout Threshold Rules",
    )
    locked_user_count = fields.Integer(
        string="Currently Locked Users",
        compute="_compute_locked_user_count",
    )

    def _compute_locked_user_count(self):
        Lock = self.env['audit.login.lock'].sudo()
        count = Lock.search_count([('is_locked', '=', True)])
        for rec in self:
            rec.locked_user_count = count

    @api.model
    @tools.ormcache()
    def _get_login_lock_settings_cached(self):
        config = self.sudo().search([], limit=1)
        if not config:
            return {'enabled': False, 'reset_minutes': 60, 'show_remaining': True, 'terminate_sessions': True, 'rules': ()}
        rules = config.login_lock_rule_ids.sudo().filtered('active').sorted(
            key=lambda r: (r.failed_attempts, r.id)
        )
        return {
            'enabled': bool(config.login_lock_enabled),
            'reset_minutes': max(int(config.login_lock_reset_minutes or 0), 0),
            'show_remaining': bool(config.login_lock_show_remaining_attempts),
            'terminate_sessions': bool(config.login_lock_terminate_sessions),
            'rules': tuple(
                (
                    int(r.failed_attempts),
                    r.lock_type or 'temporary',
                    max(int(r.lock_duration_minutes or 1), 1),
                )
                for r in rules
            ),
        }

    @api.model
    def _invalidate_login_lock_cache(self):
        self.env.registry.clear_cache()

    @api.model
    def _default_bunna_logo_base64(self):
        """Return default Base64 logo from Website header Bunna Bank logo, falling back to res.company.logo."""
        for asset_path in (
            'bunna_custom_web_page/static/src/img/bunna_logo.png',
            'bunna_custom_web_page/static/src/img/bunna_logo.jpg',
        ):
            try:
                with file_open(asset_path, 'rb') as f:
                    return base64.b64encode(f.read())
            except Exception:
                continue

        if 'website' in self.env:
            try:
                website = self.env['website'].sudo().search([], limit=1)
                if website and website.logo:
                    return website.logo
            except Exception:
                pass

        for asset_path in (
            'audit_trail/static/src/img/bunna_logo.png',
            'audit_trail/static/src/img/bunna_logo.jpg',
        ):
            try:
                with file_open(asset_path, 'rb') as f:
                    return base64.b64encode(f.read())
            except Exception:
                continue

        if self.env.company and self.env.company.logo:
            return self.env.company.logo
        return False

    @staticmethod
    def _detect_image_mime(raw_bytes):
        if raw_bytes.startswith(b'\x89PNG\r\n\x1a\n'):
            return 'image/png'
        if raw_bytes.startswith(b'\xff\xd8\xff'):
            return 'image/jpeg'
        if raw_bytes.startswith((b'GIF87a', b'GIF89a')):
            return 'image/gif'
        if raw_bytes.startswith(b'RIFF') and b'WEBP' in raw_bytes[:16]:
            return 'image/webp'
        stripped = raw_bytes.lstrip()
        if stripped.startswith(b'<svg') or (stripped.startswith(b'<?xml') and b'<svg' in stripped[:256]):
            return 'image/svg+xml'
        return 'image/png'

    def get_logo_data_uri(self, screen='privacy'):
        """Return a data URI for the configured screen logo (privacy or profile), with fallback."""
        self.ensure_one()
        raw = (
            self.audit_privacy_policy_logo
            if screen == 'privacy'
            else self.audit_profile_confirmation_logo
        )
        if not raw:
            raw = self._default_bunna_logo_base64()
        if not raw:
            return ''
        b64_str = raw.decode('ascii') if isinstance(raw, bytes) else str(raw)
        mime = 'image/png'
        try:
            decoded = base64.b64decode(b64_str, validate=False)
            mime = self._detect_image_mime(decoded)
        except Exception:
            pass
        return f'data:{mime};base64,{b64_str}'

    @api.model
    def _default_profile_fields(self):
        Field = self.env['ir.model.fields'].sudo()
        emp_model = self.env['hr.employee']._fields if 'hr.employee' in self.env else {}
        selected_names = [f for f in DEFAULT_PROFILE_FIELD_NAMES if f in emp_model]
        # Avoid showing both job_position and job_id if job_position (Bunna custom) exists
        if 'job_position' in selected_names and 'job_id' in selected_names:
            selected_names.remove('job_id')
        if not selected_names:
            return Field
        return Field.search([
            ('model_id.model', '=', 'hr.employee'),
            ('name', 'in', selected_names),
        ])

    @staticmethod
    def _icp_bool(icp, key, default=True):
        raw = icp.get_param(key, str(default))
        return str(raw).strip().lower() not in ('false', '0', 'off', 'no', '')

    @api.model
    def get_config(self):
        config = self.sudo().search([], limit=1)
        icp = self.env['ir.config_parameter'].sudo()
        if not config:
            ret_raw = icp.get_param('audit.retention_days', '365')
            try:
                ret_days = max(int(ret_raw), 1)
            except (TypeError, ValueError):
                ret_days = 365
            cyc_raw = icp.get_param('audit.profile_validation_cycle', '1')
            try:
                cyc = max(int(cyc_raw), 1)
            except (TypeError, ValueError):
                cyc = 1

            default_fields = self._default_profile_fields()
            default_logo = self._default_bunna_logo_base64()
            config = self.sudo().create({
                'name': 'Audit Trail Settings',
                'audit_trail_enabled': self._icp_bool(icp, 'audit_trail.enabled', True),
                'audit_exclude_odoobot_logs': self._icp_bool(icp, 'audit.exclude_odoobot_logs', True),
                'audit_exclude_import_logs': self._icp_bool(icp, 'audit.exclude_import_logs', False),
                'audit_retention_days': ret_days,
                'audit_privacy_policy_enabled': self._icp_bool(icp, 'audit.privacy_policy_enabled', True),
                'audit_privacy_policy_title': icp.get_param('audit.privacy_policy_title', 'Bunna Bank Data Privacy & Acceptable Use Policy'),
                'audit_privacy_policy_version': icp.get_param('audit.privacy_policy_version', '1.0') or '1.0',
                'audit_privacy_policy_content': icp.get_param('audit.privacy_policy_content') or DEFAULT_PRIVACY_POLICY_HTML,
                'audit_privacy_policy_logo': default_logo,
                'audit_profile_validation_enabled': self._icp_bool(icp, 'audit.profile_validation_enabled', True),
                'audit_profile_chat_push_enabled': self._icp_bool(icp, 'audit.profile_chat_push_enabled', True),
                'audit_profile_validation_cycle': cyc,
                'audit_profile_confirmation_title': icp.get_param('audit.profile_confirmation_title', 'Employee Profile Data Validation'),
                'audit_profile_confirmation_intro': icp.get_param('audit.profile_confirmation_intro') or DEFAULT_PROFILE_CONFIRMATION_HTML,
                'audit_profile_revalidation_title': icp.get_param('audit.profile_revalidation_title', 'Profile Updated — Please Re-Confirm Your Information'),
                'audit_profile_revalidation_intro': icp.get_param('audit.profile_revalidation_intro') or DEFAULT_PROFILE_REVALIDATION_HTML,
                'audit_profile_show_salary': self._icp_bool(icp, 'audit.profile_show_salary', True),
                'audit_profile_confirmation_logo': default_logo,
                'audit_profile_field_ids': [(6, 0, default_fields.ids)],
                'deletion_policy_enabled': self._icp_bool(icp, 'audit_trail.deletion_policy_enabled', True),
                'default_delete_policy': icp.get_param('audit_trail.default_delete_policy', 'soft') or 'soft',
                'login_lock_enabled': self._icp_bool(icp, 'audit.login_lock_enabled', True),
                'login_lock_reset_minutes': max(int(icp.get_param('audit.login_lock_reset_minutes', '60') or 60), 0),
                'login_lock_show_remaining_attempts': self._icp_bool(icp, 'audit.login_lock_show_remaining_attempts', True),
                'login_lock_terminate_sessions': self._icp_bool(icp, 'audit.login_lock_terminate_sessions', True),
            })
            config._ensure_default_login_lock_rules()
        else:
            # Ensure profile fields & intro are populated after upgrade on existing singleton
            updates = {}
            if not config.audit_profile_field_ids:
                default_fields = self._default_profile_fields()
                if default_fields:
                    updates['audit_profile_field_ids'] = [(6, 0, default_fields.ids)]
            if not config.audit_privacy_policy_content:
                updates['audit_privacy_policy_content'] = icp.get_param('audit.privacy_policy_content') or DEFAULT_PRIVACY_POLICY_HTML
            if not config.audit_profile_confirmation_intro:
                updates['audit_profile_confirmation_intro'] = icp.get_param('audit.profile_confirmation_intro') or DEFAULT_PROFILE_CONFIRMATION_HTML
            if not config.audit_profile_revalidation_title:
                updates['audit_profile_revalidation_title'] = icp.get_param('audit.profile_revalidation_title', 'Profile Updated — Please Re-Confirm Your Information')
            if not config.audit_profile_revalidation_intro:
                updates['audit_profile_revalidation_intro'] = icp.get_param('audit.profile_revalidation_intro') or DEFAULT_PROFILE_REVALIDATION_HTML
            if not config.audit_retention_days or config.audit_retention_days < 1:
                updates['audit_retention_days'] = 365
            if updates:
                config.sudo().write(updates)
            config._ensure_default_login_lock_rules()
        return config

    def _ensure_default_login_lock_rules(self):
        self.ensure_one()
        icp = self.env['ir.config_parameter'].sudo()
        if self._icp_bool(icp, 'audit.login_lock_rules_initialized', False):
            return
        if not self.login_lock_rule_ids:
            self.env['audit.login.lock.rule'].sudo().create([
                {
                    'config_id': self.id,
                    'failed_attempts': 3,
                    'lock_type': 'temporary',
                    'lock_duration_minutes': 5,
                    'active': True,
                    'notes': 'First threshold: 3 wrong attempts locks account for 5 minutes',
                },
                {
                    'config_id': self.id,
                    'failed_attempts': 5,
                    'lock_type': 'temporary',
                    'lock_duration_minutes': 15,
                    'active': True,
                    'notes': 'Second threshold: 5 wrong attempts locks account for 15 minutes',
                },
                {
                    'config_id': self.id,
                    'failed_attempts': 8,
                    'lock_type': 'temporary',
                    'lock_duration_minutes': 60,
                    'active': True,
                    'notes': 'Third threshold: 8 wrong attempts locks account for 60 minutes',
                },
            ])
        icp.set_param('audit.login_lock_rules_initialized', 'True')

    def _sync_icp_params(self):
        icp = self.env['ir.config_parameter'].sudo()
        for rec in self:
            icp.set_param('audit_trail.enabled', str(bool(rec.audit_trail_enabled)))
            icp.set_param('audit.exclude_odoobot_logs', str(bool(rec.audit_exclude_odoobot_logs)))
            icp.set_param('audit.exclude_import_logs', str(bool(rec.audit_exclude_import_logs)))
            icp.set_param('audit.retention_days', str(max(int(rec.audit_retention_days or 365), 1)))
            icp.set_param('audit.privacy_policy_enabled', str(bool(rec.audit_privacy_policy_enabled)))
            icp.set_param('audit.privacy_policy_title', rec.audit_privacy_policy_title or 'Bunna Bank Data Privacy & Acceptable Use Policy')
            icp.set_param('audit.privacy_policy_version', (rec.audit_privacy_policy_version or '1.0').strip())
            icp.set_param('audit.privacy_policy_content', rec.audit_privacy_policy_content or DEFAULT_PRIVACY_POLICY_HTML)
            icp.set_param('audit.profile_validation_enabled', str(bool(rec.audit_profile_validation_enabled)))
            icp.set_param('audit.profile_chat_push_enabled', str(bool(rec.audit_profile_chat_push_enabled)))
            icp.set_param('audit.profile_validation_cycle', str(max(int(rec.audit_profile_validation_cycle or 1), 1)))
            icp.set_param('audit.profile_confirmation_title', rec.audit_profile_confirmation_title or 'Employee Profile Data Validation')
            icp.set_param('audit.profile_confirmation_intro', rec.audit_profile_confirmation_intro or DEFAULT_PROFILE_CONFIRMATION_HTML)
            icp.set_param('audit.profile_revalidation_title', rec.audit_profile_revalidation_title or 'Profile Updated — Please Re-Confirm Your Information')
            icp.set_param('audit.profile_revalidation_intro', rec.audit_profile_revalidation_intro or DEFAULT_PROFILE_REVALIDATION_HTML)
            icp.set_param('audit.profile_show_salary', str(bool(rec.audit_profile_show_salary)))
            icp.set_param('audit.profile_field_names', ','.join(rec.audit_profile_field_ids.mapped('name')))
            icp.set_param('audit.discrepancy_recipient_ids', ','.join(str(eid) for eid in rec.audit_discrepancy_recipient_ids.ids))
            icp.set_param('audit_trail.deletion_policy_enabled', str(bool(rec.deletion_policy_enabled)))
            icp.set_param('audit_trail.default_delete_policy', rec.default_delete_policy or 'soft')
            icp.set_param('audit.login_lock_enabled', str(bool(rec.login_lock_enabled)))
            icp.set_param('audit.login_lock_reset_minutes', str(max(int(rec.login_lock_reset_minutes or 0), 0)))
            icp.set_param('audit.login_lock_show_remaining_attempts', str(bool(rec.login_lock_show_remaining_attempts)))
            icp.set_param('audit.login_lock_terminate_sessions', str(bool(rec.login_lock_terminate_sessions)))

    @api.model
    def _ensure_default_delete_policy_config(self):
        config = self.get_config()
        logo_updates = {}
        if not config.audit_privacy_policy_logo or not config.audit_profile_confirmation_logo:
            default_logo = self._default_bunna_logo_base64()
            if default_logo:
                if not config.audit_privacy_policy_logo:
                    logo_updates['audit_privacy_policy_logo'] = default_logo
                if not config.audit_profile_confirmation_logo:
                    logo_updates['audit_profile_confirmation_logo'] = default_logo
        if logo_updates:
            config.sudo().write(logo_updates)
        config.sudo()._sync_icp_params()
        invalidate_delete_policy_cache(self.env)
        return True

    def write(self, vals):
        if 'audit_retention_days' in vals and (vals['audit_retention_days'] is None or vals['audit_retention_days'] < 1):
            raise ValidationError(_('Log Retention Period (Days) must be at least 1.'))
        if 'login_lock_reset_minutes' in vals and (vals['login_lock_reset_minutes'] is None or vals['login_lock_reset_minutes'] < 0):
            raise ValidationError(_('Reset Failure Counter After (Minutes) cannot be negative.'))
        res = super().write(vals)
        invalidate_delete_policy_cache(self.env)
        self._sync_icp_params()
        self._invalidate_login_lock_cache()
        if vals.get('audit_trail_enabled'):
            self.env['audit.rule'].sudo()._sync_models_internal()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        invalidate_delete_policy_cache(self.env)
        records._sync_icp_params()
        self._invalidate_login_lock_cache()
        for rec in records:
            if rec.audit_trail_enabled:
                self.env['audit.rule'].sudo()._sync_models_internal()
        return records

    # ── Settings Action Buttons ───────────────────────────────────────────
    def action_sync_models(self):
        return self.env['audit.rule'].action_sync_models()

    def action_sync_modules(self):
        return self.env['audit.delete.policy'].action_sync_modules()

    def action_open_module_policies(self):
        return self.env['audit.delete.policy'].action_open_module_policies()

    def action_open_locked_users(self):
        return self.env['ir.actions.actions']._for_xml_id('audit_trail.action_audit_locked_users')

    def action_archive_expired_logs_now(self):
        self.ensure_one()
        days = max(int(self.audit_retention_days or 365), 1)
        self._sync_icp_params()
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

    def action_archive_all_logs_now(self):
        """Immediately move ALL active audit logs to Audit History even before expiry date."""
        self.ensure_one()
        self._sync_icp_params()
        res = self.env['audit.log.archive'].archive_all_logs_now(trigger_type='manual')
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Immediate Archival Completed'),
                'message': res.get('summary') or _('All active audit logs moved to Audit History.'),
                'type': 'success' if res.get('records_processed') else 'info',
                'sticky': False,
            },
        }

    def action_require_privacy_reacceptance(self):
        self.ensure_one()
        self._sync_icp_params()
        icp = self.env['ir.config_parameter'].sudo()
        current_ver = icp.get_param('audit.privacy_policy_version', self.audit_privacy_policy_version or '1.0')
        new_ver = self.env['res.config.settings']._bump_version(current_ver)
        self.sudo().write({'audit_privacy_policy_version': new_ver})

        users = self.env['res.users'].sudo().search([('share', '=', False)])
        if users:
            users.write({'privacy_policy_accepted': False})

        self.env['audit.log'].sudo_create_log([{
            'event_type': 'privacy_acceptance',
            'module': 'audit_trail',
            'model_name': 'audit.config',
            'model_description': 'Privacy Policy Configuration',
            'res_id': self.id,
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

    def action_push_profile_chat_notifications(self):
        self.ensure_one()
        self._sync_icp_params()
        res = self.env['audit.profile.confirmation'].sudo().push_pending_chat_notifications(
            trigger_type='manual',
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

    def action_reset_profile_confirmation_cycle(self):
        self.ensure_one()
        self._sync_icp_params()
        res = self.env['audit.profile.confirmation'].sudo().reset_confirmation_cycle()
        self.sudo().write({'audit_profile_validation_cycle': res['cycle']})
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

    @api.model
    def action_open_audit_config(self):
        """Always opens the dedicated standalone Audit Trail Settings form (never General Settings)."""
        config = self.get_config()
        self.env['audit.delete.policy'].sudo()._sync_modules_internal()
        return {
            'name': _('Audit Trail Settings'),
            'type': 'ir.actions.act_window',
            'res_model': 'audit.config',
            'res_id': config.id,
            'view_mode': 'form',
            'target': 'current',
        }
