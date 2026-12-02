# -*- coding: utf-8 -*-
from odoo import api, fields, models, _


class LmsMobileDevice(models.Model):
    """
    Mobile Device Registration & Session Revocation (FR-MOB-007, FR-MOB-009).
    Tracks registered iOS/Android push tokens and allows remote revocation on device loss or role change.
    """
    _name = 'lms.mobile.device'
    _description = 'LMS/KMS Registered Mobile Device'
    _order = 'last_active desc, id desc'

    user_id = fields.Many2one('res.users', string='User', required=True, ondelete='cascade', index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', related='user_id.employee_id', store=True)
    device_uuid = fields.Char(string='Device UUID', required=True, index=True)
    platform = fields.Selection([
        ('android', 'Android'),
        ('ios', 'iOS'),
    ], string='Platform', required=True, default='android')
    push_token = fields.Char(string='Push Notification Token (FCM/APNs)')
    is_revoked = fields.Boolean(string='Session Revoked', default=False, index=True)
    revoked_reason = fields.Char(string='Revocation Reason')
    last_active = fields.Datetime(string='Last Active', default=fields.Datetime.now)

    def action_revoke_device(self, reason='Admin/User remote revocation'):
        self.write({
            'is_revoked': True,
            'revoked_reason': reason,
        })
