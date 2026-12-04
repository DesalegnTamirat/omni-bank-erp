# -*- coding: utf-8 -*-
from odoo import fields, models


class HrVersion(models.Model):
    _inherit = 'hr.version'

    has_approved_resignation = fields.Boolean(
        string='Has Approved Resignation',
        default=False,
        copy=False,
        help='Automatically set to True when HR approves a resignation for this contract version.',
    )
