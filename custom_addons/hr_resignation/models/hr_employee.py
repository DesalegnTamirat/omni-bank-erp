# -*- coding: utf-8 -*-
from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    resignation_release_date = fields.Date(
        string='Resignation Release Date',
        readonly=True,
        copy=False,
        default=False,
        help='Automatically synced from the employee resignation Release Date.',
    )
