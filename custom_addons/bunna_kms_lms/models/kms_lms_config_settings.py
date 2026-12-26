# -*- coding: utf-8 -*-
from odoo import models, fields, api, _

POLICY_FIELD_NAMES = (
    'kms_org_short_code',
    'kms_default_review_frequency_months',
    'kms_enable_download_watermark',
    'kms_enable_download_encryption',
    'kms_bind_download_to_device',
    'kms_watermark_pattern',
    'kms_max_upload_size_mb',
    'kms_view_only_confidential',
    'kms_storage_warning_gb',
    'kms_storage_critical_gb',
    'lms_enforce_anti_skip',
    'lms_default_pass_score',
    'lms_default_max_attempts',
    'lms_default_exam_duration',
    'lms_auto_generate_certificates',
    'lms_certificate_validity_months',
    'lms_auto_recertify_on_expiry',
    'lms_certificate_stamp',
    'kms_points_approved_doc',
    'kms_points_library_upload',
    'kms_points_knowledge_capture',
    'kms_points_cop_discussion',
    'kms_points_mentoring_session',
    'lms_weight_assessment_score',
    'lms_weight_completion_speed',
    'gamification_min_qualify_score',
    'gamification_tie_breaker',
    'gamification_auto_publish',
    'lms_assignment_notify_email',
    'lms_reminder_days_before_due',
    'lms_overdue_escalate_days',
    'lms_cert_expiry_alert_days',
    'kms_doc_review_alert_days',
    'mobile_session_timeout_minutes',
    'mobile_max_offline_days',
    'mobile_allow_biometric',
    'mobile_enable_push',
)


class ResCompanyKmsLmsPolicy(models.Model):
    """Per-company policy backing fields kept synchronized with standalone kms.lms.config records."""
    _inherit = 'res.company'

    kms_org_short_code = fields.Char(string='KMS/LMS Organization Prefix', default='ORG')
    kms_default_review_frequency_months = fields.Integer(string='Default Document Review Cycle (Months)', default=12)
    kms_enable_download_watermark = fields.Boolean(string='Enforce Dynamic Download Watermarking', default=True)
    kms_enable_download_encryption = fields.Boolean(string='Enforce Download File Encryption (FR-KMS-017)', default=True)
    kms_bind_download_to_device = fields.Boolean(string='Bind Encrypted Downloads to Origin Device', default=True)
    kms_watermark_pattern = fields.Char(
        string='Watermark Stamp Pattern',
        default='{user} ({identification_id}) | {operating_unit} | {department} | {company} | {classification} | {timestamp}',
    )
    kms_max_upload_size_mb = fields.Integer(string='Maximum Document & Video Upload Size (MB)', default=10240)
    kms_view_only_confidential = fields.Boolean(string='Auto-Restrict Sensitive Documents to View-Only', default=True)
    kms_storage_warning_gb = fields.Float(string='Storage Warning Threshold (GB)', default=50.0)
    kms_storage_critical_gb = fields.Float(string='Storage Critical Alert Threshold (GB)', default=90.0)

    lms_enforce_anti_skip = fields.Boolean(string='Enforce Anti-Skip on All Video Lessons', default=True)
    lms_default_pass_score = fields.Float(string='Default Assessment Pass Score (%)', default=75.0)
    lms_default_max_attempts = fields.Integer(string='Default Maximum Exam Attempts', default=3)
    lms_default_exam_duration = fields.Integer(string='Default Exam Time Limit (Minutes)', default=30)
    lms_auto_generate_certificates = fields.Boolean(string='Automated Certificate Issuance on Pass', default=True)
    lms_certificate_validity_months = fields.Integer(string='Default Certificate Validity Period (Months)', default=24)
    lms_auto_recertify_on_expiry = fields.Boolean(string='Auto-Re-enroll on Certificate Expiry', default=True)
    lms_certificate_stamp = fields.Binary(string='Official Certificate Stamp', attachment=False)

    kms_points_approved_doc = fields.Float(string='Points: Approved Document Upload', default=10.0)
    kms_points_library_upload = fields.Float(string='Points: Digital Library Contribution', default=4.0)
    kms_points_knowledge_capture = fields.Float(string='Points: Knowledge Capture / Lessons Learned', default=8.0)
    kms_points_cop_discussion = fields.Float(string='Points: CoP Contribution / Verified Solution', default=3.0)
    kms_points_mentoring_session = fields.Float(string='Points: Mentoring Session Completed', default=5.0)
    lms_weight_assessment_score = fields.Float(string='LMS Best Scorer: Exam Score Weight (%)', default=60.0)
    lms_weight_completion_speed = fields.Float(string='LMS Best Scorer: On-Time Completion Weight (%)', default=40.0)
    gamification_min_qualify_score = fields.Float(string='Minimum Qualifying Assessment Score (%)', default=80.0)
    gamification_tie_breaker = fields.Selection([
        ('avg_score', 'Highest Average Assessment Score'),
        ('earliest_completion', 'Earliest / Fastest Course Completion'),
        ('courses_count', 'Highest Completed Course Count'),
        ('manual_review', 'Hold for HR / Governance Tie-Break Review'),
    ], string='Recognition Tie-Breaker Rule', default='avg_score')
    gamification_auto_publish = fields.Boolean(string='Auto-Publish Monthly Recognition', default=False)

    lms_assignment_notify_email = fields.Boolean(string='Send Immediate Enrollment Notification', default=True)
    lms_reminder_days_before_due = fields.Integer(string='Deadline Reminder Lead Time (Days)', default=3)
    lms_overdue_escalate_days = fields.Integer(string='Supervisor Escalation Window (Days Overdue)', default=2)
    lms_cert_expiry_alert_days = fields.Integer(string='Certification Expiration Alert Window (Days)', default=30)
    kms_doc_review_alert_days = fields.Integer(string='Document Periodic Review Alert (Days Before)', default=30)

    mobile_session_timeout_minutes = fields.Integer(string='Mobile Session Idle Timeout (Minutes)', default=30)
    mobile_max_offline_days = fields.Integer(string='Max Offline Sync Window (Days)', default=14)
    mobile_allow_biometric = fields.Boolean(string='Allow Biometric Mobile Authentication', default=True)
    mobile_enable_push = fields.Boolean(string='Enable Mobile Push Notifications', default=True)


class KmsLmsConfig(models.Model):
    """
    Standalone Normal Configuration Model for KMS & LMS.
    Does NOT inherit res.config.settings or appear inside Odoo's Administration General Settings.
    Managed directly under Knowledge & Learning -> Configuration -> Settings.
    """
    _name = 'kms.lms.config'
    _description = 'KMS & LMS System Configuration'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'company_id, id'

    name = fields.Char(string='Configuration Profile', compute='_compute_name', store=True)
    company_id = fields.Many2one(
        'res.company',
        string='Organization / Company',
        default=lambda self: self.env.company,
        required=True,
        index=True,
    )
    active = fields.Boolean(default=True)

    # 1. KMS Document Repository & Security Settings
    kms_org_short_code = fields.Char(
        string='Organization Reference Prefix',
        default='ORG',
        required=True,
        tracking=True,
        help='Short code prefix used on generated document reference numbers and certificate serials.',
    )
    kms_default_review_frequency_months = fields.Integer(
        string='Default Document Review Cycle (Months)',
        default=12,
        tracking=True,
        help='Frequency in months at which governed policies, SOPs, and manuals undergo periodic review.',
    )
    kms_enable_download_watermark = fields.Boolean(
        string='Dynamic Download Watermarking',
        default=True,
        tracking=True,
        help='FR-KMS-014: Applies traceable watermark (Name, User ID, Department, Timestamp) to downloaded PDFs.',
    )
    kms_enable_download_encryption = fields.Boolean(
        string='Download File Encryption (FR-KMS-017)',
        default=True,
        tracking=True,
        help='FR-KMS-017: Locks every download inside a zero-plaintext _Protected.pdf (AES-256-GCM) that auto-unlocks only for the authorized recipient in KMS and fails to open for others or on other devices.',
    )
    kms_bind_download_to_device = fields.Boolean(
        string='Bind Encrypted Downloads to Origin Device',
        default=True,
        tracking=True,
        help='FR-KMS-017: Binds downloaded encrypted packages to the origin browser/device token as well as the authorized user ID.',
    )
    kms_watermark_pattern = fields.Char(
        string='Watermark Stamp Pattern',
        default='{user} ({identification_id}) | {operating_unit} | {department} | {company} | {classification} | {timestamp}',
        help='Placeholders (ordered as configured): {user}, {identification_id}, {operating_unit}, {department}, {company}, {classification}, {timestamp}, {document}, {login}',
    )
    kms_max_upload_size_mb = fields.Integer(
        string='Maximum Document & Video Upload Size (MB)',
        default=10240,
        help='Maximum single file upload size in MB for KMS documents, digital library items, and LMS videos (e.g., 5120 = 5 GB, 10240 = 10 GB; 0 = unlimited).',
    )
    kms_view_only_confidential = fields.Boolean(
        string='Auto-Restrict Confidential Documents to View-Only',
        default=True,
        tracking=True,
        help='FR-KMS-017: Automatically marks Confidential/Restricted documents as View-Only.',
    )
    kms_storage_warning_gb = fields.Float(string='Storage Warning Threshold (GB)', default=50.0)
    kms_storage_critical_gb = fields.Float(string='Storage Critical Threshold (GB)', default=90.0)

    # 2. LMS Learning Controls & Assessment Defaults
    lms_enforce_anti_skip = fields.Boolean(
        string='Strict Sequential Progression & Anti-Skip',
        default=True,
        tracking=True,
        help='FR-LMS-007, FR-LMS-008: Prevents learners from fast-forwarding or skipping mandatory training modules.',
    )
    lms_default_pass_score = fields.Float(string='Default Assessment Pass Score (%)', default=75.0)
    lms_default_max_attempts = fields.Integer(string='Default Maximum Exam Attempts', default=3)
    lms_default_exam_duration = fields.Integer(string='Default Exam Time Limit (Minutes)', default=30)
    lms_auto_generate_certificates = fields.Boolean(string='Automated Certificate Issuance on Pass', default=True)
    lms_certificate_validity_months = fields.Integer(
        string='Default Certificate Validity Period (Months)',
        default=24,
        help='0 = Lifetime certificate (no expiry date).',
    )
    lms_auto_recertify_on_expiry = fields.Boolean(string='Auto-Re-enroll on Certificate Expiry', default=True)
    lms_certificate_stamp = fields.Binary(
        string='Official Certificate Stamp',
        attachment=False,
        help='Central institutional stamp image automatically placed at the bottom-center of all generated LMS course certificates.',
    )

    # 3. Gamification & Recognition Weights (FR-REC-006)
    kms_points_approved_doc = fields.Float(string='Points: Approved Document Upload', default=10.0)
    kms_points_library_upload = fields.Float(string='Points: Digital Library Contribution', default=4.0)
    kms_points_knowledge_capture = fields.Float(string='Points: Knowledge Capture / Lessons Learned', default=8.0)
    kms_points_cop_discussion = fields.Float(string='Points: CoP Verified Solution', default=3.0)
    kms_points_mentoring_session = fields.Float(string='Points: Mentoring Completion', default=5.0)
    lms_weight_assessment_score = fields.Float(string='LMS Best Scorer: Exam Score Weight', default=60.0)
    lms_weight_completion_speed = fields.Float(string='LMS Best Scorer: On-Time Speed Weight', default=40.0)
    gamification_min_qualify_score = fields.Float(string='Minimum Qualifying Assessment Score (%)', default=80.0)
    gamification_tie_breaker = fields.Selection([
        ('avg_score', 'Highest Average Assessment Score'),
        ('earliest_completion', 'Earliest / Fastest Course Completion'),
        ('courses_count', 'Highest Completed Course Count'),
        ('manual_review', 'Hold for HR / Governance Tie-Break Review'),
    ], string='Recognition Tie-Breaker Rule', default='avg_score')
    gamification_auto_publish = fields.Boolean(string='Auto-Publish Monthly Recognition', default=False)

    # 4. Automated Notification & SLA Lead Times
    lms_assignment_notify_email = fields.Boolean(string='Send Immediate Enrollment Notification', default=True)
    lms_reminder_days_before_due = fields.Integer(string='Deadline Reminder Lead Time (Days)', default=3)
    lms_overdue_escalate_days = fields.Integer(string='Supervisor Escalation Window (Days Overdue)', default=2)
    lms_cert_expiry_alert_days = fields.Integer(string='Certification Expiration Alert Window (Days)', default=30)
    kms_doc_review_alert_days = fields.Integer(string='Document Review Lead Alert (Days Before)', default=30)

    # 5. Mobile & Offline Learning Policies
    mobile_session_timeout_minutes = fields.Integer(string='Mobile Idle Timeout (Minutes)', default=30)
    mobile_max_offline_days = fields.Integer(string='Max Offline Access Window (Days)', default=14)
    mobile_allow_biometric = fields.Boolean(string='Allow Biometric Mobile Login', default=True)
    mobile_enable_push = fields.Boolean(string='Enable Mobile Push Notifications', default=True)

    _unique_company_config = models.Constraint(
        'unique(company_id)',
        'Only one KMS & LMS configuration record can exist per organization/company.',
    )

    @api.model
    def _reset_kms_rule_noupdate(self):
        """Ensure KMS/LMS record rules remain updatable across upgrades even if older DBs marked them noupdate."""
        self.env.cr.execute("""
            UPDATE ir_model_data
               SET noupdate = FALSE
             WHERE module = 'bunna_kms_lms'
               AND model = 'ir.rule'
               AND noupdate IS TRUE
        """)

    @api.model
    def _migrate_binary_attachments_to_base64(self):
        """Migrate legacy ir.attachment-backed KMS/LMS binary fields into inline Base64 columns."""
        targets = (
            ('res.company', 'lms_certificate_stamp'),
            ('kms.lms.config', 'lms_certificate_stamp'),
            ('lms.certificate.template', 'header_logo'),
            ('lms.certificate.template', 'signatory_1_signature'),
            ('lms.certificate.template', 'signatory_2_signature'),
            ('lms.course', 'thumbnail_image'),
            ('lms.video.asset', 'video_file'),
            ('lms.video.rendition', 'video_file'),
        )
        Attachment = self.env['ir.attachment'].sudo()
        for model_name, field_name in targets:
            if model_name not in self.env or field_name not in self.env[model_name]._fields:
                continue
            atts = Attachment.search([
                ('res_model', '=', model_name),
                ('res_field', '=', field_name),
                ('res_id', '>', 0),
            ])
            for att in atts:
                rec = self.env[model_name].sudo().with_context(active_test=False).browse(att.res_id).exists()
                if not rec:
                    att.unlink()
                    continue
                if not rec[field_name] and att.datas:
                    rec.with_context(skip_company_sync=True).write({field_name: att.datas})
                if rec[field_name] or not att.datas:
                    att.unlink()
        stale_exports = Attachment.search([('res_model', '=', 'lms.training.record.report.wizard')])
        if stale_exports:
            stale_exports.unlink()

    def init(self):
        new_default = '{user} ({identification_id}) | {operating_unit} | {department} | {company} | {classification} | {timestamp}'
        old_defaults = (
            '{company} | {classification} | {user} (ID: {user_id}) | Dept: {department} | {timestamp}',
            '{company} | {classification} | {name} ({login}) | {department} | {timestamp}',
            '{user} | {operating_unit} | {department} | {company} | {classification} | {timestamp}',
        )
        self.env.cr.execute("""
            UPDATE kms_lms_config
               SET active = TRUE
             WHERE active IS NULL
        """)
        self.env.cr.execute("""
            UPDATE kms_lms_config
               SET kms_watermark_pattern = %s
             WHERE kms_watermark_pattern IS NULL OR kms_watermark_pattern IN %s
        """, (new_default, old_defaults))
        self.env.cr.execute("""
            UPDATE res_company
               SET kms_watermark_pattern = %s
             WHERE kms_watermark_pattern IS NULL OR kms_watermark_pattern IN %s
        """, (new_default, old_defaults))
        self.env.cr.execute("""
            UPDATE kms_lms_config
               SET kms_bind_download_to_device = TRUE
             WHERE kms_bind_download_to_device IS NULL
        """)
        self.env.cr.execute("""
            UPDATE res_company
               SET kms_bind_download_to_device = TRUE
             WHERE kms_bind_download_to_device IS NULL
        """)
        self.env.cr.execute("""
            UPDATE kms_lms_config
               SET lms_enforce_anti_skip = TRUE
             WHERE lms_enforce_anti_skip IS NULL
        """)
        self.env.cr.execute("""
            UPDATE res_company
               SET lms_enforce_anti_skip = TRUE
             WHERE lms_enforce_anti_skip IS NULL
        """)
        self.env.cr.execute("""
            UPDATE kms_lms_config
               SET kms_max_upload_size_mb = 10240
             WHERE kms_max_upload_size_mb IS NULL OR kms_max_upload_size_mb IN (25, 50)
        """)
        self.env.cr.execute("""
            UPDATE res_company
               SET kms_max_upload_size_mb = 10240
             WHERE kms_max_upload_size_mb IS NULL OR kms_max_upload_size_mb IN (25, 50)
        """)

    @api.depends('company_id.name', 'kms_org_short_code')
    def _compute_name(self):
        for rec in self:
            comp_name = rec.company_id.name if rec.company_id else _('Default')
            prefix = (rec.kms_org_short_code or 'ORG').strip().upper()
            rec.name = f"{prefix} - {comp_name} Policy Configuration"

    def _sync_to_company(self):
        """Keep res.company policy backing fields synchronized with this configuration record."""
        for rec in self:
            if rec.company_id:
                vals = {fname: rec[fname] for fname in POLICY_FIELD_NAMES}
                rec.company_id.sudo().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_to_company()
        return records

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_company_sync') and (any(f in vals for f in POLICY_FIELD_NAMES) or 'company_id' in vals):
            self._sync_to_company()
        return res

    @api.model
    def action_open_configuration(self):
        """Open (or initialize) the standalone configuration record for the current company."""
        company = self.env.company
        config = self.sudo().with_context(active_test=False).search([('company_id', '=', company.id)], limit=1)
        if config:
            if not config.active:
                config.write({'active': True})
        else:
            tie_map = {
                'highest_score': 'avg_score',
                'fastest_completion': 'earliest_completion',
                'most_courses': 'courses_count',
            }
            valid_ties = {'avg_score', 'earliest_completion', 'courses_count', 'manual_review'}
            init_vals = {'company_id': company.id, 'active': True}
            for fname in POLICY_FIELD_NAMES:
                val = company[fname]
                if fname == 'gamification_tie_breaker':
                    val = tie_map.get(val, val)
                    if val not in valid_ties:
                        val = 'avg_score'
                init_vals[fname] = val
            config = self.create(init_vals)
        return {
            'type': 'ir.actions.act_window',
            'name': _('KMS & LMS Configuration'),
            'res_model': 'kms.lms.config',
            'res_id': config.id,
            'view_mode': 'form,list',
            'target': 'current',
        }
