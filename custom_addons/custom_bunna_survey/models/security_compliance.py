import base64
import logging
from cryptography.fernet import Fernet, InvalidToken

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

ENC_PREFIX = 'ENC:'
KEY_PARAM = 'custom_bunna_survey.encryption_key'


class BunnaEncryptionService(models.AbstractModel):
    """Symmetric encryption helper (Fernet AES-128-CBC + HMAC-SHA256) for data at rest."""

    _name = 'bunna.encryption.service'
    _description = "Bunna Encryption Service"

    @api.model
    def _get_fernet(self):
        Param = self.env['ir.config_parameter'].sudo()
        key = Param.get_param(KEY_PARAM)
        if not key:
            key = Fernet.generate_key().decode('ascii')
            Param.set_param(KEY_PARAM, key)
        return Fernet(key.encode('ascii'))

    @api.model
    def encrypt_text(self, value):
        if not value:
            return ''
        if isinstance(value, str) and value.startswith(ENC_PREFIX):
            return value
        token = self._get_fernet().encrypt(str(value).encode('utf-8')).decode('ascii')
        return f"{ENC_PREFIX}{token}"

    @api.model
    def decrypt_text(self, value):
        if not value:
            return ''
        if not isinstance(value, str) or not value.startswith(ENC_PREFIX):
            return value
        token = value[len(ENC_PREFIX):]
        try:
            return self._get_fernet().decrypt(token.encode('ascii')).decode('utf-8')
        except (InvalidToken, ValueError):
            _logger.warning("Failed to decrypt Bunna survey/feedback payload.")
            return ''


class BunnaAccessLog(models.Model):
    """Immutable log of read/export/report access to sensitive survey responses and feedback."""

    _name = 'bunna.access.log'
    _description = "Bunna Survey & Feedback Access Log"
    _order = 'timestamp desc, id desc'

    timestamp = fields.Datetime(required=True, default=fields.Datetime.now, readonly=True, index=True)
    user_id = fields.Many2one(
        'res.users', string="User", required=True, readonly=True,
        default=lambda self: self.env.user, index=True)
    resource_model = fields.Selection([
        ('survey.survey', 'Survey'),
        ('survey.user_input', 'Survey Response'),
        ('bunna.feedback', 'Anonymous Feedback'),
    ], string="Resource Type", required=True, readonly=True, index=True)
    resource_id = fields.Integer(string="Record ID", readonly=True)
    resource_name = fields.Char(string="Resource", readonly=True)
    access_type = fields.Selection([
        ('read', 'Read'),
        ('view_results', 'View Results'),
        ('export', 'Export'),
        ('report', 'Report'),
    ], string="Access Type", required=True, default='read', readonly=True, index=True)
    record_count = fields.Integer(string="Records Accessed", default=1, readonly=True)
    details = fields.Text(string="Details", readonly=True)

    def write(self, vals):
        raise UserError(_("Access logs are immutable and cannot be modified."))

    def unlink(self):
        if not self.env.context.get('bunna_retention_purge'):
            raise UserError(_("Access logs are immutable and cannot be deleted."))
        return super().unlink()

    @api.model
    def log_access(self, resource_model, records, access_type='read', details=''):
        if not records:
            return self.browse()
        names = []
        for rec in records[:5]:
            names.append(getattr(rec, 'display_name', False) or getattr(rec, 'name', False) or str(rec.id))
        summary = ', '.join(names)
        if len(records) > 5:
            summary = f"{summary} (+{len(records) - 5} more)"
        return self.sudo().create({
            'timestamp': fields.Datetime.now(),
            'user_id': self.env.user.id,
            'resource_model': resource_model,
            'resource_id': records[0].id if len(records) == 1 else 0,
            'resource_name': summary,
            'access_type': access_type,
            'record_count': len(records),
            'details': details or '',
        })
