# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class KmsLmsMobileDevice(models.Model):
    """
    FR-MOB-001..FR-MOB-009: Mobile Device Session Registry, Offline Bundle Tracking,
    Push Notification Tokens, and Remote Session Revocation.
    """
    _name = 'kms.lms.mobile.device'
    _description = 'KMS & LMS Mobile Device Session'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'last_active_at desc, id desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    user_id = fields.Many2one('res.users', string='User', required=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Employee', related='user_id.employee_id', store=True)
    device_uuid = fields.Char(string='Device Unique Identifier', required=True, index=True)
    device_name = fields.Char(string='Device Model / Label', required=True)
    platform = fields.Selection([
        ('android', 'Android App'),
        ('ios', 'iOS App'),
        ('web', 'Mobile Web / PWA'),
    ], string='Platform', default='android', required=True)
    biometric_enabled = fields.Boolean(string='Biometric Auth Active', default=False)
    push_token = fields.Char(string='Push Notification Token')
    last_active_at = fields.Datetime(string='Last Activity Timestamp', default=fields.Datetime.now)
    last_offline_sync_at = fields.Datetime(string='Last Offline Sync')
    offline_course_ids = fields.Many2many('lms.course', 'kms_mobile_offline_course_rel', 'device_id', 'course_id', string='Cached Offline Courses')
    state = fields.Selection([
        ('active', 'Active / Authorized'),
        ('revoked', 'Remotely Revoked'),
    ], string='Session Status', default='active', required=True, tracking=True)

    _unique_device_user = models.Constraint(
        'unique(user_id, device_uuid)',
        'Device identifier must be unique per user.',
    )

    def write(self, vals):
        if not self.env.su and not self.env.context.get('kms_mobile_workflow'):
            edited = set(vals.keys()) - {'message_follower_ids', 'activity_ids'}
            if edited and any(rec.state == 'revoked' for rec in self):
                raise UserError(_("A remotely revoked mobile session cannot be modified."))
        return super().write(vals)

    def action_revoke_device(self):
        for rec in self:
            rec.with_context(kms_mobile_workflow=True).write({'state': 'revoked', 'offline_course_ids': [(5, 0, 0)]})
            rec.message_post(body=_("Mobile device '%s' remotely revoked by %s.") % (rec.device_name, self.env.user.name))
            self.env['kms.lms.audit.log'].log_event(
                action='mobile_revoke',
                subsystem='mobile_api',
                res_model='kms.lms.mobile.device',
                res_id=rec.id,
                document_name=rec.device_name,
                company_id=rec.company_id.id,
                details=f"Mobile device session revoked for {rec.user_id.name}.",
            )
