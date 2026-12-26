# -*- coding: utf-8 -*-
import base64
import hashlib
import hmac
import logging
import os
import uuid
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from markupsafe import Markup, escape
from odoo import models, fields, api, _, SUPERUSER_ID
from odoo.exceptions import UserError, AccessError

_logger = logging.getLogger(__name__)


class KmsLmsAuditLog(models.Model):
    """
    FR-KMS-021, FR-KMS-022, FR-KMS-016, Section 6 & 10:
    Audit and Logging Engine: Strictly immutable, non-editable, non-deletable
    log of all user activities across KMS, LMS, and Mobile sessions.
    """
    _name = 'kms.lms.audit.log'
    _description = 'KMS & LMS Immutable Audit Log'
    _order = 'timestamp desc, id desc'
    _rec_name = 'action'

    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
        readonly=True,
        index=True,
    )
    user_id = fields.Many2one('res.users', string='User', required=True, index=True, readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    timestamp = fields.Datetime(string='Timestamp', default=fields.Datetime.now, required=True, readonly=True, index=True)

    subsystem = fields.Selection([
        ('kms_doc', 'Document Repository (SOP/Policy)'),
        ('kms_lib', 'Digital Library'),
        ('kms_tacit', 'Tacit Knowledge / CoP'),
        ('kms_mentoring', 'Mentoring & Knowledge Transfer'),
        ('lms_course', 'LMS Course / Video'),
        ('lms_exam', 'LMS Assessment'),
        ('lms_cert', 'Certification'),
        ('mobile_api', 'Mobile / Offline Access'),
        ('integration', 'IDP / Competency / EDS Integration'),
    ], string='Subsystem', required=True, readonly=True, index=True)

    action = fields.Selection([
        ('view', 'View / Read'),
        ('download', 'Secure Download (Watermarked & Protected)'),
        ('stream_video', 'Stream Video Chunk'),
        ('create', 'Create Record'),
        ('modify', 'Modify / Update'),
        ('submit', 'Submit for Review'),
        ('approve', 'Approve & Publish'),
        ('return', 'Return with Feedback'),
        ('archive', 'Archive / Supersede'),
        ('exam_start', 'Assessment Started'),
        ('exam_submit', 'Assessment Submitted'),
        ('exam_violation', 'Assessment Disqualified (Integrity Violation)'),
        ('exam_reinstate', 'Disqualified Assessment Reinstated'),
        ('feedback_submit', 'Course Reaction / Feedback Submitted'),
        ('cert_issued', 'Certificate Generated'),
        ('cert_revoked', 'Certificate Revoked'),
        ('recog_award', 'Recognition Awarded'),
        ('recog_revoke', 'Recognition Revoked'),
        ('mobile_revoke', 'Mobile Session Revoked'),
        ('integration_sync', 'Cross-Module / External Sync'),
        ('denied', 'Access Denied / Unauthorized Attempt'),
    ], string='Action Type', required=True, readonly=True, index=True)

    res_model = fields.Char(string='Related Model', readonly=True)
    res_id = fields.Integer(string='Record ID', readonly=True)
    document_name = fields.Char(string='Resource / Document Name', readonly=True)
    version_label = fields.Char(string='Version', readonly=True)
    ip_address = fields.Char(string='Client IP Address', readonly=True)
    device_info = fields.Char(string='Client Device / Browser', readonly=True)
    details = fields.Text(string='Event Details', readonly=True)

    def write(self, vals):
        """Non-configurable business rule (Section 6 & 10): Audit logs are strictly non-editable."""
        raise UserError(_("Compliance Violation: KMS/LMS Audit log records are immutable and cannot be modified."))

    def unlink(self):
        """Non-configurable business rule (Section 6 & 10): Audit logs cannot be deleted."""
        raise UserError(_("Compliance Violation: KMS/LMS Audit log records are immutable and cannot be deleted."))

    @api.model
    def log_event(self, action, subsystem, res_model=False, res_id=False, document_name=False, version_label=False, details=False, company_id=False):
        """Record an audit log event safely using elevated privileges."""
        user = self.env.user
        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        resolved_company_id = (
            company_id
            or (emp.company_id.id if emp and emp.company_id else False)
            or (self.env.company.id if self.env.company else False)
        )

        ip_addr = '127.0.0.1'
        dev_info = 'Odoo Server / Web'
        try:
            from odoo.http import request
            if request and hasattr(request, 'httprequest'):
                ip_addr = request.httprequest.headers.get('X-Forwarded-For') or request.httprequest.remote_addr or '127.0.0.1'
                if ',' in str(ip_addr):
                    ip_addr = str(ip_addr).split(',')[0].strip()
                ua = request.httprequest.user_agent
                dev_info = ua.string[:200] if ua and ua.string else 'Unknown'
        except Exception:
            pass

        return self.sudo().create({
            'company_id': resolved_company_id,
            'user_id': user.id,
            'employee_id': emp.id if emp else False,
            'department_id': emp.department_id.id if emp and emp.department_id else False,
            'timestamp': fields.Datetime.now(),
            'subsystem': subsystem,
            'action': action,
            'res_model': res_model,
            'res_id': res_id,
            'document_name': document_name,
            'version_label': version_label,
            'ip_address': ip_addr,
            'device_info': dev_info,
            'details': details or '',
        })

    @api.model
    def notify_users(self, record, users, subject, message_text, toast_type='info', post_chatter=True):
        """
        Deliver reliable in-app notifications across Chatter (mt_comment), 1-on-1 Discuss DM,
        and live bus.bus popup toast regardless of per-user email vs inbox preferences.
        """
        if not record:
            return
        unique_users = self.env['res.users']
        for u in (users or ()):
            if u and u.active and u.partner_id:
                unique_users |= u

        partner_ids = unique_users.mapped('partner_id').ids
        safe_subject = str(subject or record.display_name or _('Notification'))
        safe_msg = str(message_text or '')

        if post_chatter and hasattr(record, 'message_post'):
            try:
                with self.env.cr.savepoint():
                    if partner_ids and hasattr(record, 'message_subscribe'):
                        record.sudo().message_subscribe(partner_ids=partner_ids)
                    record.sudo().message_post(
                        subject=safe_subject,
                        body=Markup("<p>%s</p>") % escape(safe_msg),
                        message_type='comment',
                        subtype_xmlid='mail.mt_comment',
                        partner_ids=partner_ids,
                    )
            except Exception as exc:
                _logger.warning("KMS/LMS chatter notify failed on %s(%s): %s", record._name, record.id, exc)

        if not unique_users:
            return

        record_url = f"/odoo/{record._name}/{record.id}"
        dm_body = Markup(
            "<div><b>%s</b><p style='margin:4px 0;'>%s</p>"
            "<a href='%s' target='_blank' style='display:inline-block;padding:5px 10px;"
            "background:#714B67;color:#fff;text-decoration:none;border-radius:4px;font-weight:600;'>Open Record</a></div>"
        ) % (escape(safe_subject), escape(safe_msg), escape(record_url))

        sender_partner = self.env.user.partner_id
        # Avoid synchronous 1-on-1 DM floods when targeting large bank/department groups (> 30 users),
        # which caused 120s+ saves and concurrent Discuss channel lock contention.
        has_discuss = 'discuss.channel' in self.env and len(unique_users) <= 30
        bus_model = self.env['bus.bus'].sudo()
        for target_user in unique_users:
            target_partner = target_user.partner_id
            if has_discuss:
                try:
                    with self.env.cr.savepoint():
                        channel_env = self.env['discuss.channel'].sudo()
                        if target_partner == sender_partner:
                            channel_env = channel_env.with_user(SUPERUSER_ID)
                        channel = channel_env._get_or_create_chat(partners_to=[target_partner.id])
                        if channel:
                            if target_partner == sender_partner:
                                channel = channel.with_user(SUPERUSER_ID)
                            channel.with_context(mail_notify_noemail=True).message_post(
                                body=dm_body,
                                message_type='comment',
                                subtype_xmlid='mail.mt_comment',
                            )
                except Exception as exc:
                    _logger.warning("KMS/LMS Discuss DM failed for partner %s: %s", target_partner.id, exc)
            try:
                with self.env.cr.savepoint():
                    bus_model._sendone(target_partner, 'simple_notification', {
                        'title': safe_subject,
                        'message': safe_msg,
                        'type': toast_type,
                        'sticky': False,
                    })
            except Exception as exc:
                _logger.warning("KMS/LMS bus toast failed for partner %s: %s", target_partner.id, exc)


class KmsStorageMonitor(models.TransientModel):
    """
    FR-KMS-023, FR-KMS-024, FR-KMS-025 & User Journey 1.7:
    Repository Storage & Capacity Monitoring Dashboard + Threshold Alerting.
    """
    _name = 'kms.storage.monitor'
    _description = 'KMS & LMS Repository Storage Monitor'

    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company, readonly=True)
    doc_storage_mb = fields.Float(string='Governed Documents Storage (MB)', readonly=True)
    library_storage_mb = fields.Float(string='Digital Library Storage (MB)', readonly=True)
    video_storage_mb = fields.Float(string='Internal Video & Renditions Storage (MB)', readonly=True)
    attachment_storage_mb = fields.Float(string='KMS/LMS Attachments Storage (MB)', readonly=True)
    total_storage_gb = fields.Float(string='Total Used Storage (GB)', readonly=True)
    warning_threshold_gb = fields.Float(string='Warning Threshold (GB)', readonly=True)
    critical_threshold_gb = fields.Float(string='Critical Threshold (GB)', readonly=True)
    utilization_percent = fields.Float(string='Capacity Utilization (%)', readonly=True)
    health_status = fields.Selection([
        ('healthy', 'Healthy (Within Capacity)'),
        ('warning', 'Warning (Approaching Limit)'),
        ('critical', 'Critical (Expansion Required)'),
    ], string='Storage Status', readonly=True)
    document_count = fields.Integer(string='Total Governed Documents', readonly=True)
    version_count = fields.Integer(string='Total Stored Versions', readonly=True)
    video_count = fields.Integer(string='Total Video Assets', readonly=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        stats = self._compute_storage_metrics(self.env.company)
        res.update(stats)
        return res

    @api.model
    def _compute_storage_metrics(self, company):
        cr = self.env.cr
        cr.execute("""
            SELECT COALESCE(SUM(COALESCE(octet_length(file_binary), 0)), 0)
            FROM kms_document_version
        """)
        doc_bytes = cr.fetchone()[0] or 0

        cr.execute("""
            SELECT COALESCE(SUM(COALESCE(octet_length(file_binary), 0)), 0)
            FROM kms_digital_library
        """)
        lib_bytes = cr.fetchone()[0] or 0

        cr.execute("""
            SELECT COALESCE(SUM(
                CASE
                    WHEN COALESCE(kms_file_size_bytes, 0) > 0 THEN kms_file_size_bytes
                    ELSE COALESCE(file_size, 0)
                END
            ), 0)
            FROM ir_attachment
            WHERE res_model LIKE 'kms.%' OR res_model LIKE 'lms.%'
        """)
        att_bytes = cr.fetchone()[0] or 0

        # Estimate video bytes from attachment-backed video_file sizes or MB summary
        videos = self.env['lms.video.asset'].sudo().search([])
        vid_mb = sum(videos.mapped('file_size_mb'))
        if self.env['ir.model'].sudo().search([('model', '=', 'lms.video.rendition')], limit=1):
            renditions = self.env['lms.video.rendition'].sudo().search([])
            vid_mb += sum(renditions.mapped('file_size_mb'))

        doc_mb = round(doc_bytes / (1024.0 * 1024.0), 2)
        lib_mb = round(lib_bytes / (1024.0 * 1024.0), 2)
        att_mb = round(att_bytes / (1024.0 * 1024.0), 2)
        vid_mb = round(vid_mb, 2)
        total_gb = round((doc_mb + lib_mb + vid_mb + att_mb) / 1024.0, 4)

        warn_gb = company.kms_storage_warning_gb or 50.0
        crit_gb = company.kms_storage_critical_gb or 90.0
        util_pct = min(100.0, round((total_gb / crit_gb) * 100.0, 2)) if crit_gb > 0 else 0.0
        status = 'healthy'
        if total_gb >= crit_gb:
            status = 'critical'
        elif total_gb >= warn_gb:
            status = 'warning'

        return {
            'company_id': company.id,
            'doc_storage_mb': doc_mb,
            'library_storage_mb': lib_mb,
            'video_storage_mb': vid_mb,
            'attachment_storage_mb': att_mb,
            'total_storage_gb': total_gb,
            'warning_threshold_gb': warn_gb,
            'critical_threshold_gb': crit_gb,
            'utilization_percent': util_pct,
            'health_status': status,
            'document_count': self.env['kms.document'].sudo().search_count([]),
            'version_count': self.env['kms.document.version'].sudo().search_count([]),
            'video_count': len(videos),
        }

    def action_refresh_and_check_alerts(self):
        self.ensure_one()
        stats = self._compute_storage_metrics(self.company_id or self.env.company)
        self.write({k: v for k, v in stats.items() if k != 'company_id'})
        if stats['health_status'] in ('warning', 'critical'):
            mgr_group = self.env.ref('bunna_kms_lms.group_kms_lms_manager', raise_if_not_found=False)
            admins = mgr_group.user_ids if mgr_group else self.env['res.users'].sudo().browse(2)
            for u in admins:
                self.env['mail.activity'].sudo().create({
                    'res_model_id': self.env['ir.model']._get_id('res.company'),
                    'res_id': (self.company_id or self.env.company).id,
                    'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
                    'summary': _('KMS/LMS Storage %s Alert (%.2f GB)') % (stats['health_status'].upper(), stats['total_storage_gb']),
                    'note': _('Repository utilization reached %.1f%% (%.2f GB / %.1f GB threshold). Please review archiving or expand storage.') % (
                        stats['utilization_percent'], stats['total_storage_gb'], stats['critical_threshold_gb']
                    ),
                    'user_id': u.id,
                })
        return True


class KmsProtectedPackage(models.Model):
    """
    FR-KMS-017: Identity- and Session-Bound Download Encryption Registry.
    Stores wrapped per-download AES-256-GCM keys bound cryptographically to the
    authorized recipient user ID and company so decryption is automatic/invisible
    inside the KMS viewer for the intended user, and impossible if copied/forwarded.
    """
    _name = 'kms.protected.package'
    _description = 'KMS Session-Bound Encrypted Download Package'
    _order = 'downloaded_at desc, id desc'
    _rec_name = 'resource_name'

    pkg_uuid = fields.Char(string='Package UUID', required=True, index=True, readonly=True, copy=False)
    company_id = fields.Many2one('res.company', string='Organization', required=True, readonly=True, index=True)
    user_id = fields.Many2one('res.users', string='Authorized Recipient', required=True, readonly=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Recipient Employee', readonly=True)
    res_model = fields.Char(string='Source Model', required=True, readonly=True, index=True)
    res_id = fields.Integer(string='Source Record ID', required=True, readonly=True, index=True)
    resource_name = fields.Char(string='Document / Material Title', required=True, readonly=True)
    file_name = fields.Char(string='Source File Name', readonly=True)

    wrapped_dek = fields.Char(string='Wrapped DEK (Base64)', required=True, readonly=True, groups='base.group_system')
    wrap_nonce = fields.Char(string='Wrap Nonce (Base64)', required=True, readonly=True, groups='base.group_system')
    payload_nonce = fields.Char(string='Payload Nonce (Base64)', required=True, readonly=True, groups='base.group_system')

    downloaded_at = fields.Datetime(string='Downloaded At', default=fields.Datetime.now, readonly=True)
    last_opened_at = fields.Datetime(string='Last Opened At', readonly=True)
    download_ip = fields.Char(string='Download IP', readonly=True)
    device_token_hash = fields.Char(string='Origin Device Token Hash', readonly=True, index=True, groups='base.group_system')
    device_bound = fields.Boolean(string='Device-Bound', default=False, readonly=True)
    active = fields.Boolean(string='Active / Valid', default=True)

    @api.model
    def _get_vault_master_key(self):
        Param = self.env['ir.config_parameter'].sudo()
        b64_key = Param.get_param('bunna_kms_lms.vault_master_key')
        if not b64_key:
            key = AESGCM.generate_key(bit_length=256)
            b64_key = base64.b64encode(key).decode('ascii')
            Param.set_param('bunna_kms_lms.vault_master_key', b64_key)
        return base64.b64decode(b64_key)

    @api.model
    def _hash_device_token(self, raw_token):
        if not raw_token:
            return ''
        return hashlib.sha256(str(raw_token).encode('utf-8')).hexdigest()

    @api.model
    def _build_aad(self, company_id, user_id, res_model, res_id, pkg_uuid, device_token_hash=''):
        return f"{company_id}|{user_id}|{res_model}|{res_id}|{pkg_uuid}|{device_token_hash or ''}".encode('utf-8')

    @api.model
    def create_encrypted_package(self, raw_payload_bytes, user, company, res_model, res_id, resource_name, file_name='', ip_address='', device_token=''):
        """Encrypt payload with per-download AES-256-GCM DEK bound to recipient user, company & device."""
        pkg_uuid = str(uuid.uuid4())
        dek = AESGCM.generate_key(bit_length=256)
        payload_nonce = os.urandom(12)
        wrap_nonce = os.urandom(12)
        bind_device = bool(getattr(company, 'kms_bind_download_to_device', True) and device_token)
        dev_hash = self._hash_device_token(device_token) if bind_device else ''
        aad = self._build_aad(company.id, user.id, res_model, res_id, pkg_uuid, dev_hash)

        ciphertext = AESGCM(dek).encrypt(payload_nonce, raw_payload_bytes, aad)
        master_key = self._get_vault_master_key()
        wrapped_dek = AESGCM(master_key).encrypt(wrap_nonce, dek, aad)

        emp = self.env['hr.employee'].sudo().search([
            ('user_id', '=', user.id),
            '|', ('company_id', '=', company.id), ('company_id', '=', False),
        ], limit=1) or user.sudo().employee_id

        pkg = self.sudo().create({
            'pkg_uuid': pkg_uuid,
            'company_id': company.id,
            'user_id': user.id,
            'employee_id': emp.id if emp else False,
            'res_model': res_model,
            'res_id': res_id,
            'resource_name': resource_name or 'Protected Document',
            'file_name': file_name or '',
            'wrapped_dek': base64.b64encode(wrapped_dek).decode('ascii'),
            'wrap_nonce': base64.b64encode(wrap_nonce).decode('ascii'),
            'payload_nonce': base64.b64encode(payload_nonce).decode('ascii'),
            'download_ip': ip_address or '',
            'device_token_hash': dev_hash,
            'device_bound': bind_device,
        })
        return pkg, base64.b64encode(payload_nonce).decode('ascii'), base64.b64encode(ciphertext).decode('ascii')

    def verify_recipient_and_access(self, user, device_token=''):
        """Strictly verify package active status, identity match, origin device binding, and live governance access."""
        self.ensure_one()
        if not self.active:
            return False, _("Protected file has been revoked by KMS Governance.")
        if not user or user.id != self.user_id.id:
            return False, _(
                "Access Denied: This encrypted file is locked to verified recipient %s and cannot be opened by %s."
            ) % (self.user_id.name, user.name if user else _('Unknown'))

        if self.device_bound and (not self.company_id or getattr(self.company_id, 'kms_bind_download_to_device', True)):
            expected_hash = self.device_token_hash or ''
            actual_hash = self._hash_device_token(device_token)
            if not expected_hash or not actual_hash or not hmac.compare_digest(actual_hash, expected_hash):
                return False, _(
                    "Access Denied: This encrypted file is bound to the authorized recipient's original download device "
                    "and remains locked on other devices or browsers."
                )

        if self.res_model == 'kms.document':
            doc = self.env['kms.document'].sudo().browse(self.res_id)
            if not doc.exists():
                return False, _("Source governed document no longer exists.")
            allowed, reason = doc._check_document_access(user=user, check_download=True)
            if not allowed:
                return False, reason
        elif self.res_model == 'kms.digital.library':
            lib = self.env['kms.digital.library'].sudo().browse(self.res_id)
            if not lib.exists():
                return False, _("Source digital library material no longer exists.")
            allowed, reason = lib._check_library_access(user=user, check_download=True)
            if not allowed:
                return False, reason
        return True, ''

    def decrypt_ciphertext_for_user(self, user, nonce_b64, ciphertext_b64, device_token=''):
        """Decrypt uploaded AES-256-GCM ciphertext strictly after identity, device & permission verification."""
        self.ensure_one()
        ok, reason = self.verify_recipient_and_access(user, device_token=device_token)
        if not ok:
            raise AccessError(reason)

        aad = self._build_aad(
            self.company_id.id, self.user_id.id, self.res_model, self.res_id, self.pkg_uuid,
            self.device_token_hash if self.device_bound else '',
        )
        master_key = self._get_vault_master_key()
        dek = AESGCM(master_key).decrypt(
            base64.b64decode(self.wrap_nonce),
            base64.b64decode(self.wrapped_dek),
            aad,
        )
        plaintext = AESGCM(dek).decrypt(
            base64.b64decode(nonce_b64),
            base64.b64decode(ciphertext_b64),
            aad,
        )
        self.sudo().write({'last_opened_at': fields.Datetime.now()})
        return plaintext

    def action_revoke_package(self):
        for rec in self:
            rec.sudo().write({'active': False})
            self.env['kms.lms.audit.log'].log_event(
                action='archive',
                subsystem='kms_doc' if rec.res_model == 'kms.document' else 'kms_lib',
                res_model=rec.res_model,
                res_id=rec.res_id,
                document_name=rec.resource_name,
                company_id=rec.company_id.id,
                details=f"Revoked encrypted download package {rec.pkg_uuid} for {rec.user_id.name} by {self.env.user.name}.",
            )
