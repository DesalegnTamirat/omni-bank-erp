# -*- coding: utf-8 -*-
from odoo import fields, models, api, _
from odoo.exceptions import ValidationError


class SuccessionReopenReassessmentWizard(models.TransientModel):
    _name = 'succession.reopen.reassessment.wizard'
    _description = 'Reopen Plan and Configure Reassessment'

    position_id = fields.Many2one(
        'succession.critical.position',
        string='Assessment Plan',
        required=True,
        readonly=True,
    )
    assessor_mode = fields.Selection([
        ('existing', 'Use Existing Assessors'),
        ('new', 'Assign New Assessors'),
    ], string='Assessor Configuration', default='existing', required=True)
    existing_assessor_ids = fields.Many2many(
        'res.users',
        'succession_reopen_wiz_existing_assessor_rel',
        string='Existing Assessors',
        readonly=True,
    )
    new_assessor_ids = fields.Many2many(
        'res.users',
        'succession_reopen_wiz_new_assessor_rel',
        string='New Reassessment Assessors',
    )
    reason = fields.Text(string='Reassessment Reason / Notes')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        pos_id = self.env.context.get('default_position_id') or self.env.context.get('active_id')
        if pos_id:
            pos = self.env['succession.critical.position'].browse(pos_id)
            if pos.exists():
                existing = pos.reassessment_assessor_ids or pos.spmc_assessor_ids
                res['position_id'] = pos.id
                res['existing_assessor_ids'] = [(6, 0, existing.ids)]
        return res

    def action_confirm_reopen_reassessment(self):
        self.ensure_one()
        pos = self.position_id
        if self.assessor_mode == 'new':
            if not self.new_assessor_ids:
                raise ValidationError(_('Please select at least one assessor when assigning new assessors.'))
            pos.reassessment_assessor_ids = [(6, 0, self.new_assessor_ids.ids)]
        else:
            existing = pos.reassessment_assessor_ids or pos.spmc_assessor_ids
            if existing and not pos.reassessment_assessor_ids:
                pos.reassessment_assessor_ids = [(6, 0, existing.ids)]

        pos.allow_reassessment = True
        if self.reason:
            pos.message_post(body=_('Reopened for Reassessment: %s') % self.reason)
        return pos.action_unlock_assessment_plan()
