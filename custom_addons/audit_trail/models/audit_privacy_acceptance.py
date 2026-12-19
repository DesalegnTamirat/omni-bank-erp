# -*- coding: utf-8 -*-
from odoo import models, fields, api, _


class AuditPrivacyAcceptance(models.Model):
    """
    Compliance log of user Privacy Policy acceptance / decline decisions.
    """
    _name = 'audit.privacy.acceptance'
    _description = 'Privacy Policy Acceptance Log'
    _order = 'accepted_date desc, id desc'
    _rec_name = 'display_name_computed'

    user_id = fields.Many2one(
        'res.users',
        string='User',
        required=True,
        ondelete='cascade',
        index=True,
        readonly=True,
    )
    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        ondelete='set null',
        index=True,
        readonly=True,
    )
    department_id = fields.Many2one(
        'hr.department',
        related='employee_id.department_id',
        string='Department',
        store=True,
        readonly=True,
    )
    accepted_date = fields.Datetime(
        string='Timestamp',
        required=True,
        default=fields.Datetime.now,
        readonly=True,
        index=True,
    )
    policy_version = fields.Char(
        string='Policy Version',
        required=True,
        readonly=True,
        index=True,
    )
    policy_title = fields.Char(
        string='Policy Title',
        readonly=True,
    )
    status = fields.Selection([
        ('accepted', 'Accepted'),
        ('declined', 'Declined'),
    ], string='Decision', required=True, default='accepted', readonly=True, index=True)
    ip_address = fields.Char(string='IP Address', readonly=True)

    display_name_computed = fields.Char(
        string='Display Name',
        compute='_compute_display_name_computed',
    )

    @api.depends('user_id', 'policy_version', 'status')
    def _compute_display_name_computed(self):
        for rec in self:
            uname = rec.user_id.name if rec.user_id else 'Unknown'
            rec.display_name_computed = f"{uname} - v{rec.policy_version} ({rec.status})"

    @api.model
    def record_user_decision(self, user, accepted=True, ip_address=''):
        icp = self.env['ir.config_parameter'].sudo()
        version = (icp.get_param('audit.privacy_policy_version', '1.0') or '1.0').strip()
        title = icp.get_param('audit.privacy_policy_title', 'Bunna Bank Data Privacy & Acceptable Use Policy')
        now = fields.Datetime.now()

        employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', user.id),
            ('active', '=', True),
        ], order='id asc', limit=1)

        status = 'accepted' if accepted else 'declined'
        acceptance = self.sudo().create({
            'user_id': user.id,
            'employee_id': employee.id if employee else False,
            'accepted_date': now,
            'policy_version': version,
            'policy_title': title,
            'status': status,
            'ip_address': ip_address or '',
        })

        if accepted:
            user.sudo().write({
                'privacy_policy_accepted': True,
                'privacy_policy_accepted_date': now,
                'privacy_policy_version': version,
            })
        else:
            user.sudo().write({
                'privacy_policy_accepted': False,
            })

        ir_model = self.env['ir.model'].sudo().search([('model', '=', 'audit.privacy.acceptance')], limit=1)
        self.env['audit.log'].sudo_create_log([{
            'event_type': 'privacy_acceptance',
            'module': 'audit_trail',
            'model_id': ir_model.id if ir_model else False,
            'model_name': 'audit.privacy.acceptance',
            'model_description': 'Privacy Policy Acceptance',
            'res_id': acceptance.id,
            'res_name': f"{user.name} (v{version})",
            'operation': 'accept' if accepted else 'decline',
            'field_name': 'status',
            'field_description': 'Privacy Policy Decision',
            'field_type': 'selection',
            'old_value': f'Policy v{version}',
            'new_value': f"{'Accepted' if accepted else 'Declined'} (v{version})",
            'user_id': user.id,
            'user_name': user.name,
            'user_login': user.login,
            'employee_id': employee.id if employee else False,
            'employee_name': employee.name if employee else False,
            'ip_address': ip_address or '',
        }])

        return acceptance
