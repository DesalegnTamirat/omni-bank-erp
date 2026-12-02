# -*- coding: utf-8 -*-
from odoo import api, fields, models


class HrEmployee(models.Model):
    """
    Exposes Recognition Awards & Points directly on Employee Profile (FR-REC-005).
    """
    _inherit = 'hr.employee'

    recognition_award_ids = fields.One2many(
        'recognition.monthly.award',
        'employee_id',
        string='Monthly Recognition Awards',
        readonly=True,
    )
    recognition_point_ids = fields.One2many(
        'recognition.point',
        'employee_id',
        string='Recognition Points Ledger',
        readonly=True,
    )
    recognition_award_count = fields.Integer(
        string='Awards Count',
        compute='_compute_recognition_summary',
    )
    recognition_total_points = fields.Integer(
        string='Total Recognition Points',
        compute='_compute_recognition_summary',
    )

    @api.depends('recognition_award_ids', 'recognition_point_ids.points')
    def _compute_recognition_summary(self):
        for emp in self:
            emp.recognition_award_count = len(emp.recognition_award_ids)
            emp.recognition_total_points = sum(emp.recognition_point_ids.mapped('points'))
