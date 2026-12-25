# -*- coding: utf-8 -*-
from odoo import models, fields, api, tools, _
from odoo.exceptions import ValidationError


class AuditLoginLockRule(models.Model):
    _name = 'audit.login.lock.rule'
    _description = 'Wrong Password Login Lock Rule'
    _order = 'failed_attempts asc, id asc'

    config_id = fields.Many2one(
        'audit.config',
        string='Audit Configuration',
        required=True,
        ondelete='cascade',
        index=True,
    )
    failed_attempts = fields.Integer(
        string='Wrong Attempts Threshold',
        required=True,
        default=3,
        help='Number of consecutive wrong password attempts before triggering this lock rule.',
    )
    lock_type = fields.Selection(
        [
            ('temporary', 'Temporary Lock (Minutes)'),
            ('permanent', 'Lock Until Admin Unlocks'),
        ],
        string='Lock Mode',
        required=True,
        default='temporary',
    )
    lock_duration_minutes = fields.Integer(
        string='Lock Duration (Minutes)',
        default=5,
        help='Minutes the account remains locked (and blocked from DB access) when Lock Mode is Temporary.',
    )
    active = fields.Boolean(string='Active', default=True)
    notes = fields.Char(string='Notes')

    _uniq_config_attempts = models.Constraint(
        'unique (config_id, failed_attempts)',
        'Each Wrong Attempts Threshold must be unique within the configuration.',
    )

    @api.constrains('failed_attempts', 'lock_type', 'lock_duration_minutes')
    def _check_rule_values(self):
        for rec in self:
            if rec.failed_attempts < 1:
                raise ValidationError(_('Wrong Attempts Threshold must be at least 1.'))
            if rec.lock_type == 'temporary' and rec.lock_duration_minutes < 1:
                raise ValidationError(_('Lock Duration (Minutes) must be at least 1 for temporary locks.'))

    @api.model_create_multi
    def create(self, vals_list):
        res = super().create(vals_list)
        self.env['audit.config']._invalidate_login_lock_cache()
        return res

    def write(self, vals):
        res = super().write(vals)
        self.env['audit.config']._invalidate_login_lock_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env['audit.config']._invalidate_login_lock_cache()
        return res
