# -*- coding: utf-8 -*-
from odoo import api, fields, models, _


class RecognitionCriteriaConfig(models.Model):
    """
    Configurable Recognition Criteria & Scoring Weights (FR-REC-006).
    Allows PPDD / KMLID to configure recognition categories, eligibility thresholds,
    and scoring weights without code changes.
    """
    _name = 'recognition.criteria.config'
    _description = 'Recognition Criteria & Scoring Weights'
    _order = 'award_type, id'

    name = fields.Char(string='Criteria Name', required=True)
    active = fields.Boolean(default=True)
    award_type = fields.Selection([
        ('best_learner', 'Best Learner of the Month (LMS)'),
        ('best_contributor', 'Best Knowledge Contributor of the Month (KMS)'),
    ], string='Recognition Category', required=True, default='best_learner')
    min_points_required = fields.Integer(
        string='Minimum Monthly Points Required',
        default=10,
        help='Minimum points an employee must earn in the period to be eligible for this award.'
    )
    points_weight = fields.Float(string='Activity Points Weight (%)', default=60.0)
    assessment_score_weight = fields.Float(string='Assessment Score Weight (%)', default=30.0)
    completion_speed_weight = fields.Float(string='Completion Speed Weight (%)', default=10.0)
    notify_supervisor = fields.Boolean(string='Notify Direct Supervisor', default=True)
    notes = fields.Text(string='Governance Notes')
