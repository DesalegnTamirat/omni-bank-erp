# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class HrSettlementLineEditWizard(models.TransientModel):
    _name = 'hr.settlement.line.edit.wizard'
    _description = 'Settlement Line Modification Wizard'

    settlement_id = fields.Many2one('hr.resignation.settlement', string='Settlement', required=True)
    line_id = fields.Many2one('hr.resignation.settlement.line', string='Settlement Line')
    is_new_line = fields.Boolean(string='Is New Item', default=False)
    settlement_state = fields.Selection(related='settlement_id.state', readonly=True, string='Settlement Status')
    
    item_name = fields.Char(string='Item Description', required=True)
    line_type = fields.Selection([
        ('earning', 'Entitlement'),
        ('deduction', 'Deduction'),
        ('tax', 'Tax')
    ], string='Item Type', default='earning', required=True)
    is_taxable = fields.Boolean(string='Taxable?', default=True)
    current_amount = fields.Float(string='Current Amount (ETB)', readonly=True, digits=(16, 2))
    new_amount = fields.Float(string='Adjusted Amount (ETB)', required=True, digits=(16, 2))
    notes = fields.Char(string='Notes')
    
    justification = fields.Text(
        string='Mandatory Justification / Reason',
        required=True,
        help='Explain why this settlement amount is being modified or added. This will be permanently recorded in the audit trail.'
    )

    @api.constrains('justification', 'settlement_state')
    def _check_justification(self):
        for rec in self:
            if rec.settlement_state == 'draft' and (not rec.justification or len(rec.justification.strip()) < 5):
                raise ValidationError(_("Mandatory Justification is required and must be at least 5 characters long."))

    def action_apply_edit(self):
        self.ensure_one()
        settlement = self.settlement_id
        if not settlement:
            raise UserError(_("No settlement record found."))

        is_authorized = (
            self.env.user.has_group('hr_resignation.group_pomd_officer')
            or self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
            or self.env.user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_("Only POMD Officers, HR Managers, or Administrators are authorized to adjust settlement amounts."))

        if settlement.state != 'draft':
            raise UserError(_("Settlement items can only be modified while the settlement is in Draft state."))

        user_name = self.env.user.name
        justification_clean = (self.justification or '').strip()
        if len(justification_clean) < 5:
            raise ValidationError(_("Mandatory Justification is required and must be at least 5 characters long."))

        if self.is_new_line or not self.line_id:
            # Create new line with allow_settlement_adjustment context
            line = self.env['hr.resignation.settlement.line'].with_context(allow_settlement_adjustment=True).sudo().create({
                'settlement_id': settlement.id,
                'resignation_id': settlement.resignation_id.id if settlement.resignation_id else False,
                'name': self.item_name,
                'line_type': self.line_type,
                'is_taxable': self.is_taxable,
                'amount': self.new_amount,
                'is_manually_edited': True,
                'original_amount': 0.0,
                'edited_by_id': self.env.user.id,
                'edited_date': fields.Datetime.now(),
                'edit_justification': justification_clean,
                'notes': self.notes or f"Added manually by {user_name}: {justification_clean}",
            })
            action_type = 'add'
            old_amt = 0.0
        else:
            line = self.line_id
            old_amt = line.amount
            orig_amt = line.original_amount if line.is_manually_edited else old_amt

            note_entry = f"[Adjusted from {old_amt:,.2f} to {self.new_amount:,.2f} by {user_name}: {justification_clean}]"
            new_notes = f"{self.notes or line.notes or ''}; {note_entry}" if (self.notes or line.notes) else note_entry

            line.with_context(allow_settlement_adjustment=True).write({
                'name': self.item_name,
                'line_type': self.line_type,
                'is_taxable': self.is_taxable,
                'amount': self.new_amount,
                'is_manually_edited': True,
                'original_amount': orig_amt,
                'edited_by_id': self.env.user.id,
                'edited_date': fields.Datetime.now(),
                'edit_justification': justification_clean,
                'notes': new_notes,
            })
            action_type = 'edit'

        # Create audit log record
        diff = self.new_amount - old_amt
        self.env['hr.resignation.settlement.audit.log'].sudo().create({
            'settlement_id': settlement.id,
            'line_id': line.id,
            'item_name': self.item_name,
            'line_type': self.line_type,
            'action_type': action_type,
            'old_amount': old_amt,
            'new_amount': self.new_amount,
            'difference': diff,
            'justification': justification_clean,
            'user_id': self.env.user.id,
            'timestamp': fields.Datetime.now(),
        })

        # Update settlement header audit fields
        settlement.sudo().write({
            'last_edited_by_id': self.env.user.id,
            'last_edited_date': fields.Datetime.now(),
            'last_edit_justification': justification_clean,
        })

        # Recompute settlement totals
        settlement._compute_summary()
        settlement._compute_total()

        # Post audit note to chatter
        action_label = "Added" if action_type == 'add' else "Adjusted"
        body = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;">
            <div style="padding: 6px 10px; background-color: #fff3cd; border-left: 4px solid #ffc107; border-radius: 4px; margin-bottom: 8px;">
                <strong style="color: #664d03; font-size: 1.05em;">&#9888; Settlement Item {action_label} Manually</strong>
            </div>
            <table style="width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 4px;">
                <tr><td style="width: 30%; color: #6c757d; padding: 3px 0;">Item Description:</td><td style="font-weight: bold;">{self.item_name}</td></tr>
                <tr><td style="color: #6c757d; padding: 3px 0;">Type:</td><td>{dict(self._fields['line_type'].selection).get(self.line_type, self.line_type)}</td></tr>
                <tr><td style="color: #6c757d; padding: 3px 0;">Previous Amount:</td><td style="font-family: monospace;">{old_amt:,.2f} ETB</td></tr>
                <tr><td style="color: #6c757d; padding: 3px 0;">New Amount:</td><td style="font-family: monospace; font-weight: bold; color: #0d6efd;">{self.new_amount:,.2f} ETB</td></tr>
                <tr><td style="color: #6c757d; padding: 3px 0;">Difference:</td><td style="font-family: monospace; font-weight: bold; color: {'#198754' if diff >= 0 else '#dc3545'};">{diff:+,.2f} ETB</td></tr>
                <tr><td style="color: #6c757d; padding: 3px 0;">Modified By:</td><td><b>{user_name}</b></td></tr>
                <tr><td style="color: #6c757d; padding: 3px 0; vertical-align: top;">Mandatory Justification:</td><td style="background-color: #f8f9fa; padding: 5px 8px; border-radius: 4px; border: 1px solid #e9ecef; color: #800020; font-weight: 500;">{justification_clean}</td></tr>
            </table>
        </div>
        """
        settlement.message_post(body=body, message_type='notification')

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Adjustment Saved'),
                'message': _('Settlement item "%s" has been successfully updated with audit trail.') % self.item_name,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            }
        }
