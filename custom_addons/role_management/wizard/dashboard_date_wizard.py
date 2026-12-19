# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class HrRoleDashboardDateWizard(models.TransientModel):
    _name = 'hr.role.dashboard.date.wizard'
    _description = 'Dashboard Date Range Filter'

    preset = fields.Selection([
        ('today', 'Today'),
        ('7d', 'Last 7 Days'),
        ('month', 'This Month'),
        ('30d', 'Last 30 Days'),
        ('90d', 'Last 90 Days'),
        ('all', 'All Time'),
        ('custom', 'Custom Date Range'),
    ], string='Date Period', default='7d', required=True)
    date_from = fields.Date(string='Start Date', required=True)
    date_to = fields.Date(string='End Date', required=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        d_from, d_to, key, _label = self.env['role.overview.dashboard']._get_period_bounds()
        valid_keys = {'today', '7d', 'month', '30d', '90d', 'all', 'custom'}
        res.setdefault('preset', key if key in valid_keys else 'custom')
        res.setdefault('date_from', d_from)
        res.setdefault('date_to', d_to)
        return res

    @api.onchange('preset')
    def _onchange_preset(self):
        today = fields.Date.context_today(self)
        if self.preset == 'today':
            self.date_from = today
            self.date_to = today
        elif self.preset == '7d':
            self.date_from = today - timedelta(days=6)
            self.date_to = today
        elif self.preset == 'month':
            self.date_from = today.replace(day=1)
            self.date_to = today
        elif self.preset == '30d':
            self.date_from = today - timedelta(days=29)
            self.date_to = today
        elif self.preset == '90d':
            self.date_from = today - timedelta(days=89)
            self.date_to = today
        elif self.preset == 'all':
            self.date_from = fields.Date.to_date('2000-01-01')
            self.date_to = today

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for rec in self:
            if rec.date_from and rec.date_to and rec.date_from > rec.date_to:
                raise ValidationError(_("Start Date cannot be after End Date."))

    def action_apply(self):
        self.ensure_one()
        key = self.preset or 'custom'
        today = fields.Date.context_today(self)
        expected = {
            'today': (today, today),
            '7d': (today - timedelta(days=6), today),
            'month': (today.replace(day=1), today),
            '30d': (today - timedelta(days=29), today),
            '90d': (today - timedelta(days=89), today),
        }
        if key in expected and (self.date_from, self.date_to) != expected[key]:
            key = 'custom'
        d_from = fields.Date.to_date('2000-01-01') if key == 'all' else self.date_from
        d_to = today if key == 'all' else self.date_to
        self.env['role.overview.dashboard']._set_period_bounds(d_from, d_to, key)
        return {
            'type': 'ir.actions.client',
            'tag': 'soft_reload',
        }

    def action_reset_default(self):
        today = fields.Date.context_today(self)
        self.env['role.overview.dashboard']._set_period_bounds(
            today - timedelta(days=6), today, '7d',
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'soft_reload',
        }
