# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import AccessError


class HrAutoRolePreviewWizard(models.TransientModel):
    _name = 'hr.auto.role.preview.wizard'
    _description = 'Auto Access Role Simulation Preview'

    rule_id = fields.Many2one('hr.auto.role.rule', string='Rule', readonly=True)
    rule_state = fields.Selection(related='rule_id.state', string='Rule Status')
    to_grant_count = fields.Integer(string='Role Grants', readonly=True)
    to_revoke_count = fields.Integer(string='Role Revocations', readonly=True)
    grant_user_count = fields.Integer(string='Employees to Grant', readonly=True)
    revoke_user_count = fields.Integer(string='Employees to Revoke', readonly=True)
    unchanged_user_count = fields.Integer(string='Already Have Access', readonly=True)
    total_affected = fields.Integer(string='Total Changes', readonly=True)
    note = fields.Char(readonly=True)
    grant_line_ids = fields.One2many(
        'hr.auto.role.preview.line', 'wizard_id', string='To Grant',
        domain=[('action', '=', 'grant')])
    revoke_line_ids = fields.One2many(
        'hr.auto.role.preview.line', 'wizard_id', string='To Revoke',
        domain=[('action', '=', 'revoke')])
    unchanged_line_ids = fields.One2many(
        'hr.auto.role.preview.line', 'wizard_id', string='Already Have Access',
        domain=[('action', '=', 'unchanged')])

    def action_apply(self):
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group('role_management.group_role_admin'):
            raise AccessError(_("Only Role Management Administrators can activate or apply rules."))
        rule = self.rule_id
        if rule.state == 'draft':
            rule.action_create_rule()
        res = rule._sync_rule(source='manual')
        if rule.dry_run:
            msg = _(
                'Dry run for "%(name)s": %(g)s would be granted, %(r)s would be revoked.',
                name=rule.name, g=res.get('would_grant', 0), r=res.get('would_revoke', 0))
        else:
            msg = _(
                'Finished applying "%(name)s": %(g)s granted, %(r)s revoked.',
                name=rule.name, g=res.get('granted', 0), r=res.get('revoked', 0))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Rule Applied Successfully'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class HrAutoRolePreviewLine(models.TransientModel):
    _name = 'hr.auto.role.preview.line'
    _description = 'Auto Access Role Simulation Line'

    wizard_id = fields.Many2one('hr.auto.role.preview.wizard', ondelete='cascade', index=True)
    user_id = fields.Many2one('res.users', string='User', readonly=True)
    user_login = fields.Char(string='Login', readonly=True)
    employee_name = fields.Char(string='Employee', readonly=True)
    department_name = fields.Char(string='Department', readonly=True)
    group_id = fields.Many2one('res.groups', string='Role', readonly=True)
    current_roles = fields.Char(string='Current Roles (this rule)', readonly=True)
    resulting_roles = fields.Char(string='Roles After Apply', readonly=True)
    action = fields.Selection([
        ('grant', 'Will Grant'),
        ('revoke', 'Will Revoke'),
        ('unchanged', 'Already Have Access'),
    ], string='Action', readonly=True)
    details = fields.Char(string='Reason', readonly=True)
