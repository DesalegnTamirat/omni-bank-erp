# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class AuditFaq(models.Model):
    _name = 'audit.faq'
    _description = 'Portal Frequently Asked Questions'
    _order = 'sequence asc, id asc'
    _rec_name = 'question'

    question = fields.Char(string='Question', required=True)
    answer = fields.Text(string='Answer', required=True)
    sequence = fields.Integer(string='Sequence', default=10)
    is_published = fields.Boolean(string='Published on Website', default=True)
    active = fields.Boolean(string='Active', default=True)

    @api.constrains('question', 'answer')
    def _check_non_empty_faq_fields(self):
        for rec in self:
            if not (rec.question or '').strip():
                raise ValidationError(_("FAQ Question cannot be empty or whitespace only."))
            if not (rec.answer or '').strip():
                raise ValidationError(_("FAQ Answer cannot be empty or whitespace only."))
