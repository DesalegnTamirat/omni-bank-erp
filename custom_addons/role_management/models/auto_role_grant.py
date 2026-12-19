# -*- coding: utf-8 -*-
from odoo import fields, models


class HrAutoRoleGrant(models.Model):
    _name = 'hr.auto.role.grant'
    _description = 'Role granted automatically'
    _order = 'id desc'

    rule_id = fields.Many2one(
        'hr.auto.role.rule', required=True, ondelete='cascade', index=True, string='Rule')
    user_id = fields.Many2one(
        'res.users', required=True, ondelete='cascade', index=True, string='User')
    employee_id = fields.Many2one(
        'hr.employee', compute='_compute_employee_id', store=False, string='Employee')
    group_id = fields.Many2one(
        'res.groups', ondelete='cascade', index=True, string='Role Granted')
    date = fields.Datetime(default=fields.Datetime.now, readonly=True, string='Granted On')

    def init(self):
        self.env.cr.execute(
            """
            CREATE INDEX IF NOT EXISTS hr_auto_role_grant_user_group_idx
                ON hr_auto_role_grant (user_id, group_id)
            """
        )

    def _compute_employee_id(self):
        user_ids = self.user_id.ids
        if not user_ids:
            for rec in self:
                rec.employee_id = False
            return
        rows = self.env['hr.employee'].sudo().with_context(
            active_test=False, prefetch_fields=False
        ).search_read([('user_id', 'in', user_ids)], ['user_id'])
        emp_map = {
            r['user_id'][0]: r['id']
            for r in rows if r.get('user_id')
        }
        for rec in self:
            rec.employee_id = emp_map.get(rec.user_id.id, False)

    _unique_rule_user_group = models.Constraint(
        'UNIQUE (rule_id, user_id, group_id)',
        'This user is already tracked for this role under this rule.',
    )