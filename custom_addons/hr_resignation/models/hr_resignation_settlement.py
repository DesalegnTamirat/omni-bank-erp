# -*- coding: utf-8 -*-
from odoo import api, fields, models, tools, _
from odoo.exceptions import UserError
import requests
import logging
import re
import threading
import time
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from .hr_resignation import _APPROVED_RESIGNATION_STATES

_logger = logging.getLogger(__name__)

_CBS_TOKEN_CACHE = {
    'token': None,
    'expiry': 0.0,
    'base_url': None,
    'fail_until': 0.0,
    'fail_reason': None,
}

class HrResignationSettlementAuditLog(models.Model):
    _name = 'hr.resignation.settlement.audit.log'
    _description = 'Settlement Modification Audit Log'
    _order = 'timestamp desc, id desc'

    settlement_id = fields.Many2one('hr.resignation.settlement', string='Settlement', required=True, ondelete='cascade', index=True)
    line_id = fields.Many2one('hr.resignation.settlement.line', string='Settlement Line', ondelete='set null')
    item_name = fields.Char(string='Item / Description', required=True)
    line_type = fields.Selection([
        ('earning', 'Entitlement'),
        ('deduction', 'Deduction'),
        ('tax', 'Tax'),
        ('summary', 'Summary'),
    ], string='Type', required=True)
    action_type = fields.Selection([
        ('edit', 'Amount Adjusted'),
        ('add', 'Custom Item Added'),
        ('delete', 'Custom Item Removed'),
    ], string='Action', default='edit', required=True)
    old_amount = fields.Float(string='Previous Amount (ETB)', digits=(16, 2))
    new_amount = fields.Float(string='New Amount (ETB)', digits=(16, 2), required=True)
    difference = fields.Float(string='Difference (ETB)', digits=(16, 2), compute='_compute_difference', store=True)
    justification = fields.Text(string='Mandatory Justification', required=True)
    user_id = fields.Many2one('res.users', string='Modified By', default=lambda self: self.env.user, required=True)
    timestamp = fields.Datetime(string='Date & Time', default=fields.Datetime.now, required=True)

    @api.depends('old_amount', 'new_amount')
    def _compute_difference(self):
        for rec in self:
            rec.difference = (rec.new_amount or 0.0) - (rec.old_amount or 0.0)


class HrResignationSettlementLine(models.Model):
    _name = 'hr.resignation.settlement.line'
    _description = 'Settlement Line'
    _order = 'sequence asc, id asc'

    sequence = fields.Integer(string='Sequence', default=900)
    settlement_id = fields.Many2one('hr.resignation.settlement', string='Settlement', ondelete='cascade', index=True)
    resignation_id = fields.Many2one('hr.resignation', string='Resignation', index=True, ondelete='cascade')
    settlement_state = fields.Selection(related='settlement_id.state', string='Settlement Status', readonly=True)
    name = fields.Char(string='Description', required=True)
    line_type = fields.Selection([
        ('earning', 'Entitlement'),
        ('deduction', 'Deduction'),
        ('tax', 'Tax'),
        ('summary', 'Summary'),
    ], string='Type', default='earning', required=True, index=True)
    is_taxable = fields.Boolean(string='Taxable?', default=False)
    amount = fields.Float(string='Amount', default=0.0, digits=(16, 2))
    account = fields.Char(string='Account')
    flag = fields.Char(string='Flag')
    notes = fields.Char(string='Notes')

    # Audit & Modification Tracking Fields
    is_manually_added = fields.Boolean(string='Manually Added', default=False, readonly=True)
    is_manually_edited = fields.Boolean(string='Manually Modified', default=False, readonly=True)

    line_status = fields.Selection([
        ('system', 'System Calculated'),
        ('modified', 'Modified'),
        ('added', 'Manually Added'),
    ], string='Origin', compute='_compute_line_status', store=True)

    @api.depends('is_manually_added', 'is_manually_edited')
    def _compute_line_status(self):
        for line in self:
            if line.is_manually_added:
                line.line_status = 'added'
            elif line.is_manually_edited:
                line.line_status = 'modified'
            else:
                line.line_status = 'system'

    original_amount = fields.Float(string='System / Original (ETB)', default=0.0, digits=(16, 2), readonly=True)

    difference = fields.Float(string='Diff (ETB)', compute='_compute_difference_amount', store=True, digits=(16, 2))

    @api.depends('amount', 'original_amount', 'line_status')
    def _compute_difference_amount(self):
        for line in self:
            if line.line_status == 'modified':
                line.difference = round(line.amount - line.original_amount, 2)
            elif line.line_status == 'added':
                line.difference = round(line.amount, 2)
            else:
                line.difference = 0.0

    handled_by_display = fields.Char(string='Handled By', compute='_compute_handled_by', store=True)

    @api.depends('edited_by_id', 'line_status')
    def _compute_handled_by(self):
        for line in self:
            if line.edited_by_id:
                line.handled_by_display = line.edited_by_id.name
            elif line.line_status == 'system':
                line.handled_by_display = 'System Calculated'
            else:
                line.handled_by_display = '—'

    edited_by_id = fields.Many2one('res.users', string='Modified By', readonly=True)
    edited_date = fields.Datetime(string='Modified Date', readonly=True)
    edit_justification = fields.Text(string='Modification Justification')

    display_notes = fields.Html(string='Notes', compute='_compute_display_notes', store=True, sanitize=False)

    @api.depends('notes', 'line_type', 'edited_by_id', 'edit_justification', 'is_manually_edited', 'is_manually_added', 'amount', 'original_amount', 'write_uid')
    def _compute_display_notes(self):
        # Resolve active logged-in officer name (never system OdooBot)
        env_user = self.env.user
        default_officer_name = env_user.name if env_user and env_user.id != 1 else 'Officer'

        for line in self:
            base_note = (line.notes or '').strip()
            if line.line_type == 'summary':
                line.display_notes = base_note
                continue

            # Prefer the actual human officer over system bot ID 1 (OdooBot)
            user_name = ''
            if line.edited_by_id and line.edited_by_id.id != 1:
                user_name = line.edited_by_id.name
            elif env_user and env_user.id != 1:
                user_name = env_user.name
            elif line.write_uid and line.write_uid.id != 1:
                user_name = line.write_uid.name
            elif line.create_uid and line.create_uid.id != 1:
                user_name = line.create_uid.name
            else:
                user_name = default_officer_name

            reason = (line.edit_justification or '').strip()
            amt_differs = bool(line.original_amount and abs(line.amount - line.original_amount) >= 0.01)

            if line.is_manually_added:
                # Requirement 2: "New settlement line added by <Officer Name>: <Justification>"
                # Requirement 1: Red text, no brackets []
                msg = f"New settlement line added by {user_name}: {reason}" if reason else f"New settlement line added by {user_name}"
                red_span = f'<span style="color: #dc3545; font-weight: bold;">{msg}</span>'
                line.display_notes = f"{red_span} &nbsp; {base_note}".strip() if base_note else red_span
            elif line.is_manually_edited or reason or amt_differs:
                # Requirement 1: "Edited by <Officer Name>: <Justification>" in red, no brackets []
                msg = f"Edited by {user_name}: {reason}" if reason else f"Edited by {user_name}"
                red_span = f'<span style="color: #dc3545; font-weight: bold;">{msg}</span>'
                line.display_notes = f"{red_span} &nbsp; {base_note}".strip() if base_note else red_span
            else:
                line.display_notes = base_note

    def init(self):
        super().init()
        # One-time backfill of sequence on existing non-manual settlement lines so
        # already-generated settlements match the standard Excel breakdown order.
        self.env.cr.execute(
            "SELECT 1 FROM hr_resignation_settlement_line "
            "WHERE (sequence IS NULL OR sequence = 900) AND COALESCE(is_manually_added, FALSE) = FALSE LIMIT 1"
        )
        if self.env.cr.fetchone():
            allowance_order = {label: 40 + idx for idx, (_col, label, _tax) in enumerate(HrResignationSettlement._ALLOWANCE_VIEW_COLUMNS)}
            fixed_order = {
                'Severance Pay': 10,
                'Severance Income Tax': 20,
                'Remaining Basic Salary': 30,
                **allowance_order,
                'Pension Deduction (7%)': 50,
                'Income Tax (Salary & Allowances)': 60,
                'Accrued Leave Pay': 70,
                'Leave Income Tax': 80,
                'Provident Fund': 90,
            }
            self.env.cr.execute(
                "SELECT id, settlement_id, name, is_manually_added "
                "FROM hr_resignation_settlement_line ORDER BY settlement_id, id"
            )
            rows = self.env.cr.fetchall()
            tail_seq_by_settlement = {}
            for line_id, s_id, line_name, is_manual in rows:
                if not is_manual and line_name in fixed_order:
                    seq = fixed_order[line_name]
                else:
                    next_seq = tail_seq_by_settlement.get(s_id, 100)
                    seq = 900 if is_manual else next_seq
                    if not is_manual:
                        tail_seq_by_settlement[s_id] = next_seq + 10
                self.env.cr.execute(
                    "UPDATE hr_resignation_settlement_line SET sequence = %s WHERE id = %s",
                    (seq, line_id),
                )

    def _check_draft_line_adjustment_access(self):
        """Ensure only authorized officers can adjust non-summary lines while settlement is in draft."""
        is_authorized = (
            self.env.user.has_group('hr_resignation.group_pomd_officer')
            or self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
            or self.env.user.has_group('hr_resignation.group_resignation_admin')
            or self.env.user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_(
                "Only POMD Officers, HR Managers, or System Administrators are authorized to adjust settlement items."
            ))
        for line in self:
            if line.line_type == 'summary':
                raise UserError(_(
                    "'Gross Salary', 'Total Income Tax', 'Total Taxable Income', 'Net Pay', 'Total Entitlements', 'Total Deduction', and 'Net Payment' are system summary lines computed automatically. "
                    "Please adjust the underlying salary, allowance, tax, or deduction lines instead."
                ))
            settlement = line.settlement_id or (line.resignation_id.settlement_id if line.resignation_id else False)
            if settlement and settlement.state != 'draft':
                raise UserError(_("Settlement items can only be modified while the settlement is in 'Draft' state."))

    def action_open_edit_wizard(self):
        self.ensure_one()
        self._check_draft_line_adjustment_access()
        settlement = self.settlement_id
        return {
            'name': _('Edit Settlement Line'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.settlement.line.edit.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_settlement_id': settlement.id if settlement else False,
                'default_line_id': self.id,
                'default_item_name': self.name,
                'default_line_type': self.line_type,
                'default_is_taxable': self.is_taxable,
                'default_current_amount': self.amount,
                'default_new_amount': self.amount,
                'default_notes': self.notes,
                'default_is_new_line': False,
            }
        }

    def action_delete_manual_line(self):
        """Allow removing an individual manually added settlement line while in Draft."""
        self.ensure_one()
        self._check_draft_line_adjustment_access()
        if not self.is_manually_added:
            raise UserError(_("Only manually added settlement lines can be removed directly."))
        settlement = self.settlement_id or (self.resignation_id.settlement_id if self.resignation_id else False)
        line_name = self.name
        line_amt = self.amount
        self.env['hr.resignation.settlement.audit.log'].sudo().search([('line_id', '=', self.id)]).unlink()
        self.with_context(allow_settlement_adjustment=True).unlink()
        if settlement:
            settlement._sync_salary_summary_lines()
            settlement._compute_total()
            settlement.message_post(
                body=_("Manually added settlement item <b>%s</b> (%.2f ETB) removed by <b>%s</b>.") % (
                    line_name, line_amt, self.env.user.name
                ),
                message_type='notification',
            )
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    @api.onchange('name', 'line_type')
    def _onchange_name_line_type_sequence(self):
        """Set canonical section sequence immediately when adding a line in the UI."""
        Settlement = self.env['hr.resignation.settlement']
        for line in self:
            if line.line_type != 'summary' and (not line._origin.id or line.is_manually_added):
                line.sequence = Settlement._get_default_line_sequence(
                    line.name, line.line_type or 'earning'
                )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('resignation_id') and not vals.get('settlement_id'):
                resignation = self.env['hr.resignation'].sudo().browse(vals['resignation_id'])
                if resignation.settlement_id:
                    vals['settlement_id'] = resignation.settlement_id.id
            elif vals.get('settlement_id') and not vals.get('resignation_id'):
                settlement = self.env['hr.resignation.settlement'].sudo().browse(vals['settlement_id'])
                if settlement.resignation_id:
                    vals['resignation_id'] = settlement.resignation_id.id

            # Manual line creation via UI (Add a line)
            if not self.env.context.get('allow_settlement_adjustment'):
                if vals.get('line_type') == 'summary':
                    raise UserError(_(
                        "Summary lines ('Gross Salary', 'Total Income Tax', 'Total Taxable Income', 'Net Pay', 'Total Entitlements', 'Total Deduction', 'Net Payment') are calculated automatically by the system and cannot be added manually."
                    ))
                is_authorized = (
                    self.env.user.has_group('hr_resignation.group_pomd_officer')
                    or self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
                    or self.env.user.has_group('base.group_system')
                )
                if not is_authorized:
                    raise UserError(_(
                        "Only POMD Officers, HR Managers, or System Administrators are authorized to add settlement items."
                    ))

                justification = (vals.get('edit_justification') or '').strip()
                if not justification or len(justification) < 5:
                    raise UserError(_(
                        "Mandatory Justification Required:\n\n"
                        "Please provide a meaningful justification (minimum 5 characters) explaining why '%(item)s' is being added."
                    ) % {'item': vals.get('name', 'this settlement item')})

                vals['is_manually_added'] = True
                vals['is_manually_edited'] = False
                vals['original_amount'] = 0.0
                vals['edited_by_id'] = self.env.user.id
                vals['edited_date'] = fields.Datetime.now()

            if vals.get('line_type') != 'summary' and vals.get('sequence') in (None, False, 900):
                vals['sequence'] = self.env['hr.resignation.settlement']._get_default_line_sequence(
                    vals.get('name'), vals.get('line_type', 'earning')
                )

            if (not vals.get('account') or not vals.get('flag')) and vals.get('settlement_id') and vals.get('name'):
                settlement_rec = self.env['hr.resignation.settlement'].sudo().browse(vals['settlement_id'])
                if settlement_rec.exists():
                    acc_no, acc_flag = settlement_rec._resolve_payroll_account_and_flag(
                        vals['name'],
                        line_type=vals.get('line_type', 'earning'),
                    )
                    if not vals.get('account') and acc_no:
                        vals['account'] = acc_no
                    if not vals.get('flag') and acc_flag:
                        vals['flag'] = acc_flag

        records = super().create(vals_list)

        settlements_to_sync = self.env['hr.resignation.settlement']
        for rec in records:
            if not self.env.context.get('allow_settlement_adjustment'):
                settlement = rec.settlement_id or (rec.resignation_id.settlement_id if rec.resignation_id else False)
                if settlement:
                    justification = rec.edit_justification or ''
                    self.env['hr.resignation.settlement.audit.log'].sudo().create({
                        'settlement_id': settlement.id,
                        'line_id': rec.id,
                        'user_id': self.env.user.id,
                        'timestamp': fields.Datetime.now(),
                        'item_name': rec.name,
                        'line_type': rec.line_type,
                        'action_type': 'add',
                        'old_amount': 0.0,
                        'new_amount': rec.amount,
                        'difference': rec.amount,
                        'justification': justification,
                    })
                    settlement.sudo().write({
                        'has_manual_edits': True,
                        'last_edited_by_id': self.env.user.id,
                        'last_edited_date': fields.Datetime.now(),
                        'last_edit_justification': justification,
                        'adjustments_approved': False,
                        'adjustments_approved_by_id': False,
                        'adjustments_approved_date': False,
                    })

                    type_label = dict(rec._fields['line_type'].selection).get(rec.line_type, rec.line_type)
                    body = f"""
                    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;">
                        <div style="padding: 6px 10px; background-color: #d1e7dd; border-left: 4px solid #198754; border-radius: 4px; margin-bottom: 8px;">
                            <strong style="color: #0f5132; font-size: 1.05em;">&#10010; New Settlement Item Added Manually</strong>
                        </div>
                        <table style="width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 4px;">
                            <tr><td style="width: 30%; color: #6c757d; padding: 3px 0;">Item:</td><td style="font-weight: bold;">{rec.name}</td></tr>
                            <tr><td style="color: #6c757d; padding: 3px 0;">Type:</td><td>{type_label}</td></tr>
                            <tr><td style="color: #6c757d; padding: 3px 0;">Amount:</td><td>{rec.amount:,.2f} ETB</td></tr>
                            <tr><td style="color: #6c757d; padding: 3px 0;">Taxable:</td><td>{'Yes' if rec.is_taxable else 'No'}</td></tr>
                            <tr><td style="color: #6c757d; padding: 3px 0;">Added By:</td><td><b>{self.env.user.name}</b></td></tr>
                            <tr><td style="color: #6c757d; padding: 3px 0; vertical-align: top;">Mandatory Justification:</td><td style="background-color: #f8f9fa; padding: 5px 8px; border-radius: 4px; border: 1px solid #e9ecef; color: #800020; font-weight: 500;">{justification}</td></tr>
                        </table>
                    </div>
                    """
                    settlement.message_post(body=body, message_type='notification')
                    settlements_to_sync |= settlement

        if settlements_to_sync:
            # Ensure newly created lines are visible in settlement.line_ids before syncing summary rows.
            settlements_to_sync.invalidate_recordset(['line_ids'])
            settlements_to_sync._sync_salary_summary_lines()

        return records

    def write(self, vals):
        # Check if financial or structural fields are being modified
        tracked_fields = {'amount', 'name', 'line_type', 'is_taxable', 'notes', 'edit_justification'}
        if tracked_fields.intersection(vals.keys()) and not self.env.context.get('allow_settlement_adjustment'):
            if vals.get('line_type') == 'summary' or any(l.line_type == 'summary' for l in self):
                raise UserError(_(
                    "'Gross Salary', 'Total Income Tax', 'Total Taxable Income', 'Net Pay', 'Total Entitlements', 'Total Deduction', and 'Net Payment' are system summary lines computed automatically. "
                    "Please adjust the underlying salary, allowance, tax, or deduction lines instead."
                ))
            is_authorized = (
                self.env.user.has_group('hr_resignation.group_pomd_officer')
                or self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
                or self.env.user.has_group('base.group_system')
            )
            if not is_authorized:
                raise UserError(_(
                    "Only POMD Officers, HR Managers, or System Administrators are authorized to adjust settlement items."
                ))

            for line in self:
                settlement = line.settlement_id or (line.resignation_id.settlement_id if line.resignation_id else False)
                if settlement and settlement.state != 'draft':
                    raise UserError(_(
                        "Settlement items can only be modified while the settlement is in 'Draft' state."
                    ))

                old_name = line.name
                new_name = vals.get('name', old_name)
                old_type = line.line_type
                new_type = vals.get('line_type', old_type)
                old_tax = line.is_taxable
                new_tax = vals.get('is_taxable', old_tax)
                old_amt = line.amount
                new_amt = float(vals.get('amount', old_amt))

                name_changed = 'name' in vals and new_name != old_name
                type_changed = 'line_type' in vals and new_type != old_type
                tax_changed = 'is_taxable' in vals and new_tax != old_tax
                amt_changed = 'amount' in vals and abs(new_amt - old_amt) >= 0.01
                notes_changed = 'notes' in vals and vals.get('notes') != line.notes
                just_changed = 'edit_justification' in vals and (vals.get('edit_justification') or '').strip() != (line.edit_justification or '').strip()

                is_changed = name_changed or type_changed or tax_changed or amt_changed or notes_changed or just_changed
                if is_changed:
                    justification = (vals.get('edit_justification') or line.edit_justification or '').strip()
                    if (amt_changed or name_changed or type_changed or tax_changed) and len(justification) < 5:
                        raise UserError(_(
                            "Mandatory Justification Required:\n\n"
                            "Please provide a meaningful justification (minimum 5 characters) explaining why '%(item)s' is being adjusted."
                        ) % {'item': old_name})

                    # Mark audit flags on the line
                    if not line.is_manually_added:
                        vals['is_manually_edited'] = True
                    if not line.original_amount and not line.is_manually_added:
                        vals['original_amount'] = old_amt
                    vals['edited_by_id'] = self.env.user.id
                    vals['edited_date'] = fields.Datetime.now()
                    if justification:
                        vals['edit_justification'] = justification

                    # Create permanent audit log entry
                    user_name = self.env.user.name
                    diff = new_amt - old_amt
                    diff_str = f"+{diff:,.2f}" if diff >= 0 else f"{diff:,.2f}"

                    self.env['hr.resignation.settlement.audit.log'].sudo().create({
                        'settlement_id': settlement.id if settlement else False,
                        'line_id': line.id,
                        'user_id': self.env.user.id,
                        'timestamp': fields.Datetime.now(),
                        'item_name': new_name,
                        'line_type': new_type,
                        'action_type': 'edit',
                        'old_amount': old_amt,
                        'new_amount': new_amt,
                        'difference': diff,
                        'justification': justification,
                    })

                    # Update parent settlement audit flags and chatter
                    if settlement:
                        settlement.sudo().write({
                            'has_manual_edits': True,
                            'last_edited_by_id': self.env.user.id,
                            'last_edited_date': fields.Datetime.now(),
                            'last_edit_justification': justification,
                            'adjustments_approved': False,
                            'adjustments_approved_by_id': False,
                            'adjustments_approved_date': False,
                        })

                        type_selection = dict(line._fields['line_type'].selection)
                        changes_list = []
                        if name_changed:
                            changes_list.append(f"<b>Description:</b> '{old_name}' &rarr; '{new_name}'")
                        if type_changed:
                            changes_list.append(f"<b>Type:</b> {type_selection.get(old_type, old_type)} &rarr; {type_selection.get(new_type, new_type)}")
                        if tax_changed:
                            changes_list.append(f"<b>Taxable:</b> {'Yes' if old_tax else 'No'} &rarr; {'Yes' if new_tax else 'No'}")
                        if amt_changed:
                            changes_list.append(f"<b>Amount:</b> {old_amt:,.2f} ETB &rarr; {new_amt:,.2f} ETB ({diff_str} ETB)")

                        changes_html = "".join(f"<li>{c}</li>" for c in changes_list)

                        body = f"""
                        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;">
                            <div style="padding: 6px 10px; background-color: #fff3cd; border-left: 4px solid #ffc107; border-radius: 4px; margin-bottom: 8px;">
                                <strong style="color: #664d03; font-size: 1.05em;">&#9888; Settlement Item Adjusted Manually</strong>
                            </div>
                            <table style="width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 4px;">
                                <tr><td style="width: 30%; color: #6c757d; padding: 3px 0;">Item:</td><td style="font-weight: bold;">{new_name}</td></tr>
                                <tr><td style="color: #6c757d; padding: 3px 0; vertical-align: top;">Modifications:</td><td><ul style="margin: 0; padding-left: 18px;">{changes_html}</ul></td></tr>
                                <tr><td style="color: #6c757d; padding: 3px 0;">Modified By:</td><td><b>{user_name}</b></td></tr>
                                <tr><td style="color: #6c757d; padding: 3px 0; vertical-align: top;">Mandatory Justification:</td><td style="background-color: #f8f9fa; padding: 5px 8px; border-radius: 4px; border: 1px solid #e9ecef; color: #800020; font-weight: 500;">{justification}</td></tr>
                            </table>
                        </div>
                        """
                        settlement.message_post(body=body, message_type='notification')

        if 'resignation_id' in vals and not 'settlement_id' in vals:
            resignation = self.env['hr.resignation'].sudo().browse(vals['resignation_id'])
            if resignation.settlement_id:
                vals['settlement_id'] = resignation.settlement_id.id
        elif 'settlement_id' in vals and not 'resignation_id' in vals:
            settlement = self.env['hr.resignation.settlement'].sudo().browse(vals['settlement_id'])
            if settlement.resignation_id:
                vals['resignation_id'] = settlement.resignation_id.id

        res = super().write(vals)

        # Trigger recomputation of settlement totals (and keep summary lines synced on user edits)
        if any(f in vals for f in ('amount', 'line_type', 'is_taxable', 'name')):
            settlements = self.mapped('settlement_id')
            if settlements:
                settlements.invalidate_recordset(['line_ids'])
                if not self.env.context.get('allow_settlement_adjustment'):
                    settlements._sync_salary_summary_lines()
                else:
                    settlements._compute_summary()
                settlements._compute_total()

        return res

    def unlink(self):
        if not self.env.context.get('allow_settlement_adjustment'):
            if self and all(l.is_manually_added and l.line_type != 'summary' for l in self):
                self._check_draft_line_adjustment_access()
                settlements = self.mapped('settlement_id')
                res = super().unlink()
                if settlements:
                    settlements.invalidate_recordset(['line_ids'])
                    settlements._sync_salary_summary_lines()
                    settlements._compute_total()
                return res
            raise UserError(_(
                "Direct deletion of settlement lines is restricted.\n\n"
                "Please use 'Reset Lines' to regenerate from policy, or use the 'Edit' action "
                "with mandatory justification to adjust amounts."
            ))
        return super().unlink()


class HrResignationSettlementJournalLine(models.Model):
    _name = 'hr.resignation.settlement.journal.line'
    _description = 'Settlement Journal Line'
    _order = 'sequence asc, id asc'

    sequence = fields.Integer(string='Sequence', default=900)
    settlement_id = fields.Many2one('hr.resignation.settlement', string='Settlement', required=True, ondelete='cascade', index=True)
    account = fields.Char(string='Account')
    flag = fields.Selection([
        ('D', 'D'),
        ('C', 'C'),
    ], string='Flag', required=True)
    amount = fields.Float(string='Amount', default=0.0, digits=(16, 2))
    entry_type = fields.Char(string='Type')
    remark = fields.Char(string='Remark')


class HrResignationSettlement(models.Model):
    _name = 'hr.resignation.settlement'
    _description = 'Resignation Final Settlement'
    _rec_name = 'employee_id'
    _order = 'id desc'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    resignation_id = fields.Many2one('hr.resignation', ondelete='cascade', index=True)
    employee_id    = fields.Many2one('hr.employee', required=True, index=True)
    
    def init(self):
        super().init()
        self.env.cr.execute(
            "CREATE INDEX IF NOT EXISTS hr_settlement_res_state_idx "
            "ON hr_resignation_settlement (resignation_id, state)"
        )
        # Backfill missing Confirmed By/Date from Audited By/Date on existing settlements
        self.env.cr.execute(
            "UPDATE hr_resignation_settlement "
            "SET confirmed_by_id = audited_by_id, confirmed_date = COALESCE(confirmed_date, audited_date) "
            "WHERE audited_by_id IS NOT NULL AND confirmed_by_id IS NULL"
        )
        # Backfill missing Processed By/Date from submission chatter logs on existing processed settlements
        self.env.cr.execute(
            "SELECT s.id, u.id, m.date "
            "FROM hr_resignation_settlement s "
            "JOIN mail_message m ON m.model = 'hr.resignation.settlement' AND m.res_id = s.id "
            "JOIN res_users u ON u.partner_id = m.author_id AND u.id != 1 "
            "WHERE s.is_processed = TRUE AND s.processed_by_id IS NULL "
            "AND m.body LIKE '%%submitted by the POMD Officer%%' "
            "ORDER BY s.id, m.id DESC"
        )
        seen_ids = set()
        for s_id, u_id, msg_dt in self.env.cr.fetchall():
            if s_id in seen_ids:
                continue
            seen_ids.add(s_id)
            self.env.cr.execute(
                "UPDATE hr_resignation_settlement "
                "SET processed_by_id = %s, processed_date = COALESCE(processed_date, %s) "
                "WHERE id = %s AND processed_by_id IS NULL",
                (u_id, msg_dt, s_id),
            )
    
    employee_sudo_name = fields.Char(
        string='Employee',
        compute='_compute_employee_sudo_name',
        help='Bypasses strict hierarchy rules to display employee name.'
    )
    
    @api.depends('employee_id')
    def _compute_employee_sudo_name(self):
        for rec in self:
            rec.employee_sudo_name = rec.employee_id.sudo().name if rec.employee_id else ''

    related_release_date = fields.Date(related='resignation_id.release_date')
    def _default_settlement_date(self):
        resignation_id = self.env.context.get('default_resignation_id')
        if resignation_id:
            resignation = self.env['hr.resignation'].sudo().browse(resignation_id)
            if resignation.release_date or resignation.expected_last_day:
                return resignation.release_date or resignation.expected_last_day
        return fields.Date.context_today(self)

    def _get_effective_release_date(self):
        """Return the authoritative release date for all settlement calculations."""
        self.ensure_one()
        res = self.resignation_id
        return (
            (res and res.release_date)
            or self.settlement_date
            or (res and res.expected_last_day)
            or fields.Date.today()
        )

    def _get_effective_calculation_date(self):
        """Return the calculation cutoff date (Release Date - 1 day, floored at joined_date)."""
        self.ensure_one()
        rel_date = self._get_effective_release_date()
        if not rel_date:
            return False
        calc_date = rel_date - timedelta(days=1)
        res = self.resignation_id
        joined = (res and res.joined_date) or self.joined_date
        if joined and calc_date < joined:
            return rel_date
        return calc_date

    settlement_date = fields.Date(
        string='Settlement Date',
        default=_default_settlement_date,
        help="Date used for final calculations. Defaults to the official Release Date."
    )
    date_change_justification = fields.Text(string='Date Change Justification')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            res_id = vals.get('resignation_id')
            if res_id:
                res = self.env['hr.resignation'].sudo().browse(res_id)
                if not vals.get('cbs_start_date') and res.application_date:
                    vals['cbs_start_date'] = res.application_date
                if not vals.get('cbs_end_date'):
                    end_base = res.release_date or vals.get('settlement_date')
                    if end_base:
                        end_date = fields.Date.to_date(end_base) - timedelta(days=1)
                        if res.application_date and end_date < res.application_date:
                            end_date = fields.Date.to_date(end_base)
                        vals['cbs_end_date'] = end_date
        records = super().create(vals_list)
        for rec in records:
            if rec.employee_id and rec.employee_id.employee_identification:
                try:
                    rec.action_fetch_cbs_employee_accounts()
                except Exception:
                    pass
        return records

    def _filter_onchange_summary_line_commands(self, commands):
        """Strip client-submitted summary line commands so live onchange updates save cleanly."""
        summary_ids = set(self.mapped('line_ids').filtered(lambda l: l.line_type == 'summary').ids)
        Line = self.env['hr.resignation.settlement.line'].sudo()
        filtered = []
        for cmd in commands:
            if not isinstance(cmd, (list, tuple)) or not cmd:
                filtered.append(cmd)
                continue
            op = cmd[0]
            if op == 0 and len(cmd) >= 3 and isinstance(cmd[2], dict) and cmd[2].get('line_type') == 'summary':
                continue
            if op in (1, 2, 3) and len(cmd) >= 2:
                target_id = cmd[1]
                is_summary = target_id in summary_ids
                if not is_summary and isinstance(target_id, int):
                    is_summary = Line.browse(target_id).line_type == 'summary'
                if is_summary:
                    continue
            filtered.append(cmd)
        return filtered

    def write(self, vals):
        if 'line_ids' in vals and not self.env.context.get('allow_settlement_adjustment'):
            vals = dict(vals)
            filtered_cmds = self._filter_onchange_summary_line_commands(vals['line_ids'])
            if filtered_cmds:
                vals['line_ids'] = filtered_cmds
            else:
                vals.pop('line_ids')
        res = super().write(vals)
        if 'net_posting_target' in vals and not self.env.context.get('skip_journal_sync'):
            self.with_context(skip_journal_sync=True)._sync_journal_lines(auto_select_rule=False)
        return res

    # CBS Integration Fields
    cbs_user_id = fields.Char(related='employee_id.employee_identification', string='CBS Employee ID', readonly=True, compute_sudo=True)
    cbs_start_date = fields.Date(string='Calculation Start Date', compute='_compute_cbs_dates', store=True, readonly=False)
    cbs_end_date = fields.Date(string='Calculation End Date', compute='_compute_cbs_dates', store=True, readonly=False)
    cbs_working_days = fields.Integer(string='Applicable Working Days', default=25)

    @api.depends('resignation_id.application_date', 'resignation_id.release_date', 'resignation_id.expected_last_day', 'settlement_date', 'date_change_justification')
    def _compute_cbs_dates(self):
        for rec in self:
            res = rec.resignation_id
            app_date = res.application_date if res and res.application_date else False
            rel_date = rec._get_effective_release_date()
            calc_date = rec._get_effective_calculation_date()
            if app_date and calc_date and calc_date < app_date:
                calc_date = rel_date
            if app_date:
                rec.cbs_start_date = app_date
            elif not rec.cbs_start_date:
                rec.cbs_start_date = fields.Date.today()
            if calc_date:
                rec.cbs_end_date = calc_date
            elif not rec.cbs_end_date:
                rec.cbs_end_date = fields.Date.today()

            # Clean up any legacy technical timeout/connection error messages
            if rec.cbs_sync_status and any(w in rec.cbs_sync_status for w in ['CBS Timeout', 'took >', '[Notice]', 'Connection Error']):
                rec.cbs_sync_status = False
            if rec.cbs_pf_sync_status and any(w in rec.cbs_pf_sync_status for w in ['CBS Timeout', 'took >', '[Notice]', 'Connection Error']):
                rec.cbs_pf_sync_status = False

    @api.onchange('resignation_id')
    def _onchange_resignation_id_cbs_dates(self):
        if self.resignation_id:
            if self.resignation_id.application_date:
                self.cbs_start_date = self.resignation_id.application_date
            end_base = self.resignation_id.release_date or self.settlement_date
            if end_base:
                calc_date = end_base - timedelta(days=1)
                if self.cbs_start_date and calc_date < self.cbs_start_date:
                    calc_date = end_base
                self.cbs_end_date = calc_date
    cbs_indemnity_amount = fields.Float(string='Calculated Indemnity Amount', readonly=True, copy=False)
    cbs_indemnity_balance = fields.Float(string='Cash Indemnity Balance', readonly=True, copy=False)
    cbs_sync_status = fields.Char(string='Verification Status', readonly=True, copy=False)
    cbs_indemnity_calculated = fields.Boolean(string='Cash Indemnity Calculated', default=False, copy=False, readonly=True)
    
    # CBS Provident Fund Integration
    cbs_pf_account = fields.Char(
        string='PF Account Number',
        compute='_compute_default_cbs_accounts',
        store=True,
        readonly=False,
        copy=False
    )
    cbs_pf_sync_status = fields.Char(string='PF Verification Status', readonly=True, copy=False)
    
    # CBS Cash Indemnity Integration
    cbs_indemnity_account = fields.Char(
        string='Cash Indemnity Account',
        compute='_compute_default_cbs_accounts',
        store=True,
        readonly=False,
        copy=False
    )

    # CBS OD / RSSA Account
    cbs_od_account = fields.Char(
        string='OD/RSSA Account Number',
        compute='_compute_default_cbs_accounts',
        store=True,
        readonly=False,
        copy=False
    )

    @api.depends('employee_id')
    def _compute_default_cbs_accounts(self):
        for rec in self:
            emp = rec.employee_id.sudo() if rec.employee_id else False
            ver = rec._resolve_employee_contract(employee=emp, resignation=rec.resignation_id)
            if not rec.cbs_pf_account:
                rec.cbs_pf_account = ver.pf_account if ver else False
            if not rec.cbs_indemnity_account:
                rec.cbs_indemnity_account = ver.indemnity_account if ver else False
            if not rec.cbs_od_account:
                rec.cbs_od_account = (
                    (ver and getattr(ver, 'od_account', False))
                    or (emp and getattr(emp, 'od_account', False))
                    or False
                )

    # Tracks whether the POMD Officer has explicitly clicked "Process Settlement"
    # Only when this is True does "Submit for Approval" become visible
    is_processed = fields.Boolean(string='Is Processed', default=False, copy=False)

    # reads authorization from resignation submission
    settlement_authorized = fields.Boolean(
        related='resignation_id.debt_settlement_authorized',
        string='Debt Settlement Authorized', readonly=True)

    # Debt Offsetting Workflow Tracking
    is_debt_offsetting = fields.Boolean(
        string='Initiated for Debt Offsetting',
        default=False,
        help='True if settlement was initiated prior to clearance completion to offset debts against separation benefits.'
    )
    debt_offsetting_justification = fields.Text(
        string='Debt Offsetting Justification',
        readonly=True,
        help='Officer justification provided when initiating early settlement for debt offsetting.'
    )

    # Service Period
    service_years = fields.Float(
        compute='_compute_service_years', store=True, digits=(16, 2),
        string='Years of Service')
    service_duration_display = fields.Char(
        compute='_compute_service_years', store=True,
        string='Years of Service')
    joined_date = fields.Date(related='resignation_id.joined_date', string='Joined Date', readonly=True)
    application_date = fields.Date(related='resignation_id.application_date', string='Resignation Application Date', readonly=True)
    release_date = fields.Date(related='resignation_id.release_date', string='Release Date', readonly=True)
    service_months_total = fields.Integer(
        compute='_compute_service_years', store=True,
        string='Total Months of Service')

    # Eligibility Context
    separation_reason       = fields.Char(compute='_compute_eligibility_context', store=True, string='Separation Reason')
    job_category            = fields.Char(compute='_compute_eligibility_context', store=True, string='Job Category')
    has_disciplinary_case   = fields.Boolean(compute='_compute_eligibility_context', store=True, string='Active Disciplinary Case')
    is_misconduct_dismissal = fields.Boolean(compute='_compute_eligibility_context', store=True, string='Dismissed for Misconduct')
    is_company_terminated   = fields.Boolean(compute='_compute_eligibility_context', store=True, string='Company Terminated')

    # Salary Parameters
    basic_salary = fields.Float(string='Basic Salary', related='resignation_id.basic_salary', readonly=True, digits=(16, 2))
    worked_days_final_month = fields.Integer(
        string='Worked Days in Final Month',
        compute='_compute_worked_days_default', store=True,
        help="Auto-filled from the employee's release date."
    )
    total_days_in_month = fields.Integer(string='Total Days in Month', default=30)  # kept for DB compatibility, not shown in view
    years_for_severance = fields.Float(string='Years for Severance', digits=(16, 2))

    # Provident Fund
    pf_eligible          = fields.Selection([('yes', 'Yes'), ('no', 'No')], compute='_compute_pf_eligible', store=True, string='PF Eligible')
    pf_ineligible_reason = fields.Char(compute='_compute_pf_eligible', store=True, string='PF Ineligibility Reason')
    pf_amount            = fields.Float(digits=(16, 2), string='Provident Fund', readonly=True)

    # Severance
    severance_eligible          = fields.Selection([('yes', 'Yes'), ('no', 'No')], compute='_compute_severance_eligible', store=True, string='Severance Eligible')
    severance_ineligible_reason = fields.Char(compute='_compute_severance_eligible', store=True, string='Severance Ineligibility Reason')
    severance_amount            = fields.Float(string='Severance Pay', compute='_compute_severance_amount', store=True, readonly=True, digits=(16, 2))
    net_severance_amount        = fields.Float(string='Net Severance Pay', compute='_compute_severance_amount', store=True, readonly=True, digits=(16, 2))
    severance_breakdown_html    = fields.Html(string='Severance Computation Details', compute='_compute_severance_amount', store=True, readonly=True, sanitize=False)

    # Accrued Leave
    accrued_leave_pay = fields.Float(string='Accrued leave pay', compute='_compute_accrued_leave_pay', store=True, readonly=True, digits=(16, 2))
    income_tax_leave = fields.Float(string='Income Tax (Leave)', compute='_compute_accrued_leave_pay', store=True, readonly=True, digits=(16, 2))
    net_accrued_leave_pay = fields.Float(string='Net Accrued Leave Pay', compute='_compute_accrued_leave_pay', store=True, readonly=True, digits=(16, 2))
    accrued_leave_breakdown_html = fields.Html(string='Accrued Leave Computation Details', compute='_compute_accrued_leave_pay', store=True, readonly=True, sanitize=False)

    # Financial Fields
    remaining_salary = fields.Float(string='Remaining Salary', compute='_compute_remaining_salary', store=True, readonly=True, digits=(16, 2))
    remaining_salary_notes = fields.Char(string='Remaining Salary Notes', compute='_compute_remaining_salary', store=True, readonly=True)
    cash_indemnity_working_days = fields.Integer(string='Cash Indemnity Working Days', compute='_compute_cash_indemnity_days', store=True, readonly=False)
    accrued_leave_notes = fields.Char(string='Accrued Leave Notes', readonly=True)
    rssa_payment = fields.Float(string='RSSA Payment', digits=(16, 2), readonly=True)
    other_benefits = fields.Float(string='Other Benefits', default=0.0, digits=(16, 2), readonly=True)
    
    notice_period_accepted = fields.Selection(related='resignation_id.notice_period_accepted', readonly=True)
    is_manual_payment = fields.Boolean(string='Recommend Manual Payment', default=False, tracking=True)
    manual_payment_reference = fields.Char(string='Manual Payment Reference', readonly=True, copy=False)
    manual_payment_reason = fields.Text(string='Manual Payment Justification', readonly=True, copy=False)

    def _check_not_own_settlement(self, action_label='process your own settlement'):
        for rec in self:
            if rec.employee_id and rec.employee_id.sudo().user_id == self.env.user:
                raise UserError(_('You are not authorized to %s.') % action_label)

    def action_open_manual_pay_wizard(self):
        self.ensure_one()
        self._check_not_own_settlement('manually pay your own settlement')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Manual Pay & Close Settlement'),
            'res_model': 'hr.settlement.manual.pay.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_settlement_id': self.id},
        }

    def action_confirm_manual_pay(self, reference='', reason=''):
        self._check_not_own_settlement('manually pay your own settlement')
        for rec in self:
            if rec.state != 'waiting_payment':
                raise UserError(_('Manual Pay & Close is only available in Waiting Payment state.'))
            combined_reason = reason or rec.manual_payment_reason or False
            if rec.manual_payment_reason and reason and rec.manual_payment_reason != reason:
                combined_reason = f"Auditor: {rec.manual_payment_reason}\nHR Manager: {reason}"
            now = fields.Datetime.now()
            if (rec.debt_guaranteed_loan or 0.0) > 0.0:
                rec._mark_covered_borrower_guarantees_paid()
            rec.write({
                'state': 'paid',
                'paid_by_id': rec.paid_by_id.id or self.env.user.id,
                'paid_date': rec.paid_date or now,
                'liability_subsequent_settled': True,
                'liability_settled_by_id': self.env.user.id,
                'liability_settled_date': now,
                'liability_settlement_notes': f"Settled via Manual Pay & Close by {self.env.user.name}",
                'debt_guaranteed_loan': 0.0,
                'debt_guaranteed_notes': False,
                'manual_payment_reference': reference or False,
                'manual_payment_reason': combined_reason,
            })
            msg = _('Settlement marked as Paid manually (without CBS posting).')
            if reference:
                msg += _(' Reference: %s.') % reference
            if reason:
                msg += _(' Justification: %s') % reason
            rec.message_post(body=msg)
            if rec.resignation_id:
                res = rec.resignation_id
                if res.state in ('cleared', 'settled'):
                    res.sudo().write({'state': 'completed'})
                elif res.state in ('approved', 'release_date_set', 'handover_completed', 'clearance_in_progress'):
                    res.sudo().write({'state': 'settled'})
                res.sudo()._sync_employee_resignation_fields()
        return True
    liability = fields.Float(related='resignation_id.liability', readonly=True, digits=(16, 2))
    
    # Unified Lines
    line_ids = fields.One2many('hr.resignation.settlement.line', 'settlement_id', string='Settlement Lines')
    net_posting_target = fields.Selection([
        ('salary_only', 'Pay All Net to Salary Account'),
        ('od_partial', 'Pay All Net to OD Loan (Loan Remains Open)'),
        ('od_first', 'Pay Full OD Loan, Remaining Balance to Salary Account'),
    ], string='Payment Rule', default='od_first', required=True, tracking=True)
    journal_line_ids = fields.One2many('hr.resignation.settlement.journal.line', 'settlement_id', string='Journal Entries', readonly=True)
    journal_total_debit = fields.Float(string='Total Debit', compute='_compute_journal_totals', digits=(16, 2))
    journal_total_credit = fields.Float(string='Total Credit', compute='_compute_journal_totals', digits=(16, 2))
    journal_balance_diff = fields.Float(string='Difference (D - C)', compute='_compute_journal_totals', digits=(16, 2))
    journal_available_net = fields.Float(string='Net Available (Before OD)', compute='_compute_journal_totals', digits=(16, 2))
    journal_initial_od = fields.Float(string='Initial OD Loan Balance', compute='_compute_journal_totals', digits=(16, 2))
    journal_posted_od = fields.Float(string='Paid to OD Loan Account', compute='_compute_journal_totals', digits=(16, 2))
    journal_posted_salary = fields.Float(string='Paid to Salary Account', compute='_compute_journal_totals', digits=(16, 2))
    journal_unpaid_od = fields.Float(string='Remaining Unpaid OD Loan', compute='_compute_journal_totals', digits=(16, 2))
    journal_od_remaining_after_pf = fields.Float(string='Remaining Loan After Staged PF', compute='_compute_journal_totals', digits=(16, 2))
    journal_staff_receivable = fields.Float(string='Employee Liability Shortfall (Staff Revolving)', compute='_compute_journal_totals', digits=(16, 2))
    employee_liability_remaining = fields.Float(string='Remaining Employee Liability (ETB)', compute='_compute_journal_totals', digits=(16, 2))
    od_recovery_status = fields.Selection([
        ('none', 'No OD Loan'),
        ('pending_journal', 'Pending Journal Calculation'),
        ('planned_full', 'Estimated Full OD Offset (Unpaid)'),
        ('planned_partial', 'Estimated Partial OD (Unpaid)'),
        ('full', 'OD Loan Paid in Full'),
        ('partial', 'Partial OD Paid — Loan Remaining'),
    ], string='OD Loan Status', compute='_compute_journal_totals')
    cbs_payment_status = fields.Selection([
        ('not_posted', 'Not Posted'),
        ('posted', 'Posted to CBS'),
        ('failed', 'Failed'),
    ], string='CBS Payment Status', default='not_posted', copy=False, tracking=True, readonly=True)
    cbs_request_ref = fields.Char(string='CBS Request Ref', copy=False, readonly=True)
    cbs_tran_id = fields.Char(string='CBS Transaction ID', copy=False, tracking=True, readonly=True)
    cbs_tran_date = fields.Char(string='CBS Transaction Date', copy=False, readonly=True)
    cbs_posted_amount = fields.Float(string='CBS Posted Amount', digits=(16, 2), copy=False, readonly=True)
    cbs_leg_count = fields.Integer(string='CBS Leg Count', copy=False, readonly=True)
    cbs_payment_response = fields.Text(string='CBS Payment Response', copy=False, readonly=True)
    cbs_posted_by_id = fields.Many2one('res.users', string='CBS Posted By', copy=False, readonly=True)
    cbs_posted_date = fields.Datetime(string='CBS Posted At', copy=False, readonly=True)
    od_subsequent_covered = fields.Boolean(string='Remaining OD Covered in CBS', default=False, copy=False, tracking=True, readonly=True)
    od_verified_live_balance = fields.Float(string='Latest CBS OD Balance (ETB)', digits=(16, 2), copy=False, readonly=True)
    od_clearance_verified_by_id = fields.Many2one('res.users', string='OD Clearance Verified By', copy=False, readonly=True)
    od_clearance_verified_date = fields.Datetime(string='OD Clearance Verified At', copy=False, readonly=True)
    od_clearance_notes = fields.Char(string='OD Clearance Verification Note', copy=False, readonly=True)
    liability_subsequent_settled = fields.Boolean(string='Employee Liability Settled', default=False, copy=False, tracking=True, readonly=True)
    liability_settled_by_id = fields.Many2one('res.users', string='Liability Confirmed By', copy=False, readonly=True)
    liability_settled_date = fields.Datetime(string='Liability Confirmed At', copy=False, readonly=True)
    liability_settlement_notes = fields.Char(string='Liability Recovery Note', copy=False, readonly=True)
    total_payment = fields.Float(string='Gross Total', compute='_compute_summary', store=True, digits=(16, 2))
    
    taxable_gross = fields.Float(string='Taxable Gross', compute='_compute_summary', store=True, digits=(16, 2))
    total_earnings = fields.Float(string='Total Earnings', compute='_compute_summary', store=True, digits=(16, 2))
    total_deductions_taxes = fields.Float(string='Total Deductions & Taxes', compute='_compute_summary', store=True, digits=(16, 2))
    gross_salary = fields.Float(string='Gross Salary', compute='_compute_summary', store=True, digits=(16, 2))
    taxable_income = fields.Float(string='Total Taxable Income', compute='_compute_summary', store=True, digits=(16, 2))
    net_pay = fields.Float(string='Net Pay', compute='_compute_summary', store=True, digits=(16, 2))
    
    # Deductions
    debt_mortgage_loan = fields.Float(string='Mortgage Loan Debt', default=0.0, digits=(16, 2), readonly=True)
    debt_personal_loan = fields.Float(string='Personal Loan Debt', default=0.0, digits=(16, 2), readonly=True)
    debt_rssa_loan = fields.Float(string='RSSA Loan Debt', default=0.0, digits=(16, 2), readonly=True)
    debt_guaranteed_loan = fields.Float(string='Guaranteed Loan Debt', default=0.0, digits=(16, 2), readonly=True)
    debt_guaranteed_notes = fields.Text(string='Guaranteed Loan Details', readonly=True)
    rssa_od_guarantor = fields.Char(
        string='OD/RSSA Loan Guarantor(s)',
        compute='_compute_guarantor_summary',
        store=False,
    )
    guaranteed_other_status = fields.Text(
        string='Loans Guaranteed for Others',
        compute='_compute_guarantor_summary',
        store=False,
    )
    guarantee_verification_state = fields.Selection([
        ('pending', 'Awaiting Officer Confirmation'),
        ('confirmed', 'Confirmed'),
    ], string='Guarantee Status', default='pending', copy=False, tracking=True, readonly=True)
    guarantee_verified_by_id = fields.Many2one('res.users', string='Guarantee Confirmed By', copy=False, readonly=True)
    guarantee_verified_date = fields.Datetime(string='Guarantee Confirmed At', copy=False, readonly=True)
    
    outstanding_debt_deduction = fields.Float(string='Total Outstanding Debt', compute='_compute_outstanding_debt', store=True, readonly=True, digits=(16, 2))
    income_tax_deduction = fields.Float(string='Income Tax Deduction', compute='_compute_salary_deductions', store=True, readonly=True, digits=(16, 2))
    income_tax_severance = fields.Float(string='Income Tax (Severance)', compute='_compute_severance_amount', store=True, readonly=True, digits=(16, 2))
    pension_deduction = fields.Float(string='Pension Deduction', compute='_compute_salary_deductions', store=True, readonly=True, digits=(16, 2))
    net_payment = fields.Float(string='Net Payment to Employee', compute='_compute_summary', store=True, digits=(16, 2))

    # Audit & Modification History
    audit_log_ids = fields.One2many('hr.resignation.settlement.audit.log', 'settlement_id', string='Modification History', readonly=True)
    has_manual_edits = fields.Boolean(string='Has Manual Modifications', compute='_compute_has_manual_edits', store=True)
    last_edited_by_id = fields.Many2one('res.users', string='Last Modified By', readonly=True)
    last_edited_date = fields.Datetime(string='Last Modified Date', readonly=True)
    last_edit_justification = fields.Text(string='Last Modification Justification', readonly=True)
    adjustments_approved = fields.Boolean(string='Manual Adjustments Approved', default=False, copy=False, tracking=True, readonly=True)
    adjustments_approved_by_id = fields.Many2one('res.users', string='Adjustments Approved By', copy=False, readonly=True)
    adjustments_approved_date = fields.Datetime(string='Adjustments Approved At', copy=False, readonly=True)
    needs_adjustment_approval = fields.Boolean(
        string='Needs Adjustment Approval',
        compute='_compute_needs_adjustment_approval',
    )

    @api.depends('state', 'has_manual_edits', 'audit_summary_html', 'adjustments_approved')
    def _compute_needs_adjustment_approval(self):
        for rec in self:
            has_changes = bool(rec.has_manual_edits or rec.audit_summary_html)
            rec.needs_adjustment_approval = bool(
                rec.state == 'waiting_payment' and has_changes and not rec.adjustments_approved
            )

    audit_summary_html = fields.Html(
        string='Settlement Adjustments Summary',
        compute='_compute_audit_summary_html',
        sanitize=False
    )
    show_adjustments_banner = fields.Boolean(
        string='Show Adjustments Banner',
        compute='_compute_show_adjustments_banner'
    )

    @api.depends_context('uid')
    @api.depends('state', 'audit_summary_html')
    def _compute_show_adjustments_banner(self):
        user = self.env.user
        is_auditor = user.has_group('hr_resignation.group_resignation_auditor')
        is_manager = (
            user.has_group('hr_resignation.group_resignation_hr_manager')
            or user.has_group('hr_resignation.group_resignation_admin')
            or user.has_group('base.group_system')
        )
        is_pomd_only = user.has_group('hr_resignation.group_pomd_officer') and not (is_auditor or is_manager)

        for rec in self:
            has_changes = bool(rec.audit_summary_html)
            if not has_changes:
                rec.show_adjustments_banner = False
                continue

            # 1. Do NOT display for POMD creator / maker
            if is_pomd_only:
                rec.show_adjustments_banner = False
                continue

            # 2. In draft state, settlement is still in preparation by creator; do not display on top
            if rec.state == 'draft':
                rec.show_adjustments_banner = False
                continue

            # 3. DO display for Auditor and Manager upon submission for audit and payment
            if is_auditor or is_manager:
                rec.show_adjustments_banner = True
            else:
                rec.show_adjustments_banner = False

    @api.depends(
        'state',
        'line_ids.is_manually_edited',
        'line_ids.is_manually_added',
        'line_ids.edit_justification',
        'line_ids.amount',
        'line_ids.original_amount',
        'line_ids.edited_by_id'
    )
    def _compute_audit_summary_html(self):
        for rec in self:
            detail_lines = rec.line_ids.filtered(lambda l: l.line_type != 'summary')
            edited_lines = detail_lines.filtered(
                lambda l: l.is_manually_edited or (l.edit_justification and not l.is_manually_added) or (l.original_amount and abs(l.amount - l.original_amount) >= 0.01 and not l.is_manually_added)
            )
            added_lines = detail_lines.filtered(lambda l: l.is_manually_added)

            if not edited_lines and not added_lines:
                rec.audit_summary_html = False
                continue

            html_parts = []
            html_parts.append(
                '<div style="background-color: #fff5f5; border: 2px solid #dc3545; border-radius: 8px; padding: 14px 18px; margin-bottom: 20px; box-shadow: 0 2px 4px rgba(220,53,69,0.08);">'
            )
            html_parts.append(
                '<div style="display: flex; align-items: center; margin-bottom: 8px; border-bottom: 1px solid #f5c2c7; padding-bottom: 8px;">'
                '<span style="font-size: 1.3em; margin-right: 8px;">⚠️</span>'
                '<h4 style="margin: 0; color: #dc3545; font-size: 15px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px;">'
                'Settlement Adjustments &amp; Manual Changes'
                '</h4>'
                '</div>'
                '<p style="margin: 0 0 10px 0; font-size: 12px; color: #555;">'
                'The following items have manual modifications or additions to system-computed amounts. Please review the recorded justifications before approving or processing payment.'
                '</p>'
            )

            # 1. Edited Lines Section
            if edited_lines:
                html_parts.append(
                    '<div style="margin-bottom: 12px;">'
                    '<p style="margin: 0 0 6px 0; color: #b02a37; font-weight: 700; font-size: 13px;">'
                    '✏️ Modified Settlement Items (Edited Computations):'
                    '</p>'
                    '<ul style="margin: 0; padding-left: 20px; color: #dc3545;">'
                )
                for line in edited_lines:
                    user_name = line.edited_by_id.name if line.edited_by_id and line.edited_by_id.id != 1 else (line.write_uid.name if line.write_uid and line.write_uid.id != 1 else 'Officer')
                    just = (line.edit_justification or 'No justification entered').strip()
                    old_amt = line.original_amount
                    new_amt = line.amount
                    diff = new_amt - old_amt
                    diff_sign = f"+{diff:,.2f}" if diff >= 0 else f"{diff:,.2f}"

                    amt_info = f"<b>{old_amt:,.2f} ETB &rarr; {new_amt:,.2f} ETB</b> ({diff_sign} ETB)" if old_amt else f"<b>{new_amt:,.2f} ETB</b>"

                    html_parts.append(
                        f'<li style="margin-bottom: 6px; font-size: 13px; line-height: 1.5; color: #333;">'
                        f'<span style="color: #dc3545; font-weight: 700;">{line.name}</span>: '
                        f'{amt_info} &mdash; '
                        f'<span style="color: #555;">Modified by <b>{user_name}</b></span><br/>'
                        f'<span style="color: #dc3545; font-weight: 600;">Justification:</span> '
                        f'<span style="color: #721c24; background-color: #f8d7da; padding: 2px 6px; border-radius: 4px; font-style: italic;">{just}</span>'
                        f'</li>'
                    )
                html_parts.append('</ul></div>')

            # 2. Additional Added Lines Section
            if added_lines:
                html_parts.append(
                    '<div>'
                    '<p style="margin: 0 0 6px 0; color: #b02a37; font-weight: 700; font-size: 13px;">'
                    '➕ Additional Settlement Items Added:'
                    '</p>'
                    '<ul style="margin: 0; padding-left: 20px; color: #dc3545;">'
                )
                for line in added_lines:
                    user_name = line.edited_by_id.name if line.edited_by_id and line.edited_by_id.id != 1 else (line.create_uid.name if line.create_uid and line.create_uid.id != 1 else 'Officer')
                    just = (line.edit_justification or 'No justification entered').strip()
                    type_label = dict(line._fields['line_type'].selection).get(line.line_type, line.line_type)

                    html_parts.append(
                        f'<li style="margin-bottom: 6px; font-size: 13px; line-height: 1.5; color: #333;">'
                        f'<span style="color: #dc3545; font-weight: 700;">New settlement line added: {line.name}</span> '
                        f'({type_label}) &mdash; <b>{line.amount:,.2f} ETB</b> &mdash; '
                        f'<span style="color: #555;">Added by <b>{user_name}</b></span><br/>'
                        f'<span style="color: #dc3545; font-weight: 600;">Justification:</span> '
                        f'<span style="color: #721c24; background-color: #f8d7da; padding: 2px 6px; border-radius: 4px; font-style: italic;">{just}</span>'
                        f'</li>'
                    )
                html_parts.append('</ul></div>')

            html_parts.append('</div>')
            rec.audit_summary_html = "".join(html_parts)

    @api.depends('audit_log_ids')
    def _compute_has_manual_edits(self):
        for rec in self:
            rec.has_manual_edits = bool(rec.audit_log_ids)

    def action_open_add_line_wizard(self):
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_("Items can only be added when settlement is in Draft state."))
        return {
            'name': _('Add Manual Settlement Item'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.settlement.line.edit.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_settlement_id': self.id,
                'default_is_new_line': True,
                'default_line_type': 'earning',
                'default_is_taxable': True,
                'default_current_amount': 0.0,
                'default_new_amount': 0.0,
            }
        }

    def action_open_bulk_edit_wizard(self):
        """Open a single general editor modal for all editable lines in this settlement."""
        self.ensure_one()
        is_authorized = (
            self.env.user.has_group('hr_resignation.group_pomd_officer')
            or self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
            or self.env.user.has_group('hr_resignation.group_resignation_admin')
            or self.env.user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_(
                "Only POMD Officers, HR Managers, or System Administrators are authorized to edit settlement items."
            ))
        if self.state != 'draft':
            raise UserError(_("Settlement items can only be modified while the settlement is in 'Draft' state."))

        editable_lines = self.line_ids.filtered(lambda l: l.line_type != 'summary').sorted(
            key=lambda l: (l.sequence, l.id)
        )
        wizard = self.env['hr.settlement.bulk.edit.wizard'].create({
            'settlement_id': self.id,
            'line_ids': [
                fields.Command.create({
                    'settlement_line_id': line.id,
                    'sequence': line.sequence,
                    'is_manually_added': line.is_manually_added,
                    'item_name': line.name,
                    'line_type': line.line_type,
                    'is_taxable': line.is_taxable,
                    'current_amount': line.amount,
                    'new_amount': line.amount,
                    'notes': line.notes or '',
                    'mark_delete': False,
                })
                for line in editable_lines
            ],
        })
        return {
            'name': _('Edit Settlement Lines'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.settlement.bulk.edit.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    # Audit trail
    eligibility_notes = fields.Text(compute='_compute_eligibility_notes', store=True, string='Eligibility Assessment')

    state = fields.Selection([
        ('draft', 'Draft'),
        ('waiting_audit', 'Waiting Audit'),
        ('waiting_payment', 'Waiting Payment'),
        ('liability_due', 'Liability Due (Employee Owes Bank)'),
        ('paid', 'Paid'),
    ], default='draft', tracking=True, index=True)
    notes = fields.Text(string='HR Notes')
    
    is_hr_manager = fields.Boolean(compute='_compute_is_hr_manager')

    # Tracking Fields
    processed_by_id = fields.Many2one('res.users', string='Processed By', readonly=True, tracking=True)
    processed_date = fields.Datetime(string='Date Processed', readonly=True)
    audited_by_id = fields.Many2one('res.users', string='Audited By', readonly=True, tracking=True)
    audited_date = fields.Datetime(string='Date Audited', readonly=True)
    confirmed_by_id = fields.Many2one('res.users', string='Confirmed By', readonly=True, tracking=True)
    confirmed_date = fields.Datetime(string='Date Confirmed', readonly=True)
    paid_by_id = fields.Many2one('res.users', string='Paid By', readonly=True, tracking=True)
    paid_date = fields.Datetime(string='Date Paid', readonly=True)

    def _compute_is_hr_manager(self):
        is_mgr = self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
        for rec in self:
            rec.is_hr_manager = is_mgr

    # ==================================================================
    # HELPER
    # ==================================================================

    def _get_active_contract(self, employee):
        if not employee:
            return False
        return self.env['hr.version'].with_context(active_test=False).sudo().search([
            ('employee_id', '=', employee.id),
            ('state', 'in', ('open', 'probation', 'close')),
        ], limit=1, order='active desc, contract_date_start desc')

    def _resolve_employee_contract(self, employee=None, resignation=None):
        """Return a sudo-ed hr.version contract for the settlement, resignation, or employee."""
        res_su = resignation.sudo() if resignation else (self.resignation_id.sudo() if len(self) == 1 and self.resignation_id else False)
        emp_su = employee.sudo() if employee else (self.employee_id.sudo() if len(self) == 1 and self.employee_id else False)
        ver = (
            (res_su and res_su.current_version_id)
            or (emp_su and emp_su.current_version_id)
            or (self._get_active_contract(emp_su) if emp_su else False)
        )
        return ver.sudo() if ver else False

    # ==================================================================
    # COMPUTES
    # ==================================================================

    @api.depends('settlement_date', 'date_change_justification', 'resignation_id', 'resignation_id.release_date', 'resignation_id.expected_last_day', 'resignation_id.joined_date')
    def _compute_service_years(self):
        for rec in self:
            emp = rec.employee_id.sudo()
            if not emp:
                rec.service_years = 0.0
                rec.service_months_total = 0
                rec.service_duration_display = '0 Days'
                continue
                
            start = rec.resignation_id.joined_date
            if not start:
                if hasattr(emp, 'first_contract_date') and emp.first_contract_date:
                    start = emp.first_contract_date
                elif hasattr(emp, 'contract_id') and emp.contract_id and emp.contract_id.date_start:
                    start = emp.contract_id.date_start
                elif emp.start_date:
                    start = emp.start_date
                else:
                    start = emp.create_date.date()
                    
            end = rec._get_effective_calculation_date()
            if start and end and end >= start:
                d = relativedelta(end + timedelta(days=1), start)
                rec.service_years = d.years + d.months / 12.0 + d.days / 365.0
                rec.service_months_total = d.years * 12 + d.months
                parts = []
                if d.years:
                    parts.append(f"{d.years} Year{'s' if d.years != 1 else ''}")
                if d.months:
                    parts.append(f"{d.months} Month{'s' if d.months != 1 else ''}")
                if d.days or not parts:
                    parts.append(f"{d.days} Day{'s' if d.days != 1 else ''}")
                rec.service_duration_display = ', '.join(parts)
            else:
                rec.service_years = 0.0
                rec.service_months_total = 0
                rec.service_duration_display = '0 Days'


    @api.depends(
        'resignation_id.resignation_type_id', 'resignation_id.initiated_by',
        'resignation_id.job_category',
        'employee_id', 'employee_id.job_position', 'employee_id.job_id',
        'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category',
    )
    def _compute_eligibility_context(self):
        for rec in self:
            sep = rec.resignation_id.resignation_type_id
            emp = rec.employee_id.sudo()
            rec.separation_reason       = sep.name if sep else ''
            job_pos = (
                emp.job_position
                if emp and 'job_position' in emp._fields and emp.job_position
                else (emp.job_id if emp and emp.job_id else False)
            )
            emp_cat = (
                job_pos.employee_category
                if job_pos and 'employee_category' in job_pos._fields and job_pos.employee_category
                else False
            )
            rec.job_category = emp_cat or (rec.resignation_id.job_category if rec.resignation_id and rec.resignation_id.job_category else False)
            rec.is_company_terminated   = rec.resignation_id.initiated_by == 'company' or bool(sep and getattr(sep, 'is_company_terminated', False))
            rec.is_misconduct_dismissal = bool(sep and getattr(sep, 'is_misconduct_dismissal', False))
            rec.has_disciplinary_case   = False
            if emp and 'hr.disciplinary.action' in self.env:
                rec.has_disciplinary_case = bool(self.env['hr.disciplinary.action'].sudo().search([('employee_name', '=', emp.id), ('state', 'not in', ('cancel', 'completed'))], limit=1))

    def _resolve_job_category_info(self):
        """
        Return normalized category key ('managerial' | 'non managerial' | None)
        and is_managerial boolean from the employee/settlement job category.
        Returns (None, False) when no Managerial / Non Managerial category is configured.
        """
        self.ensure_one()
        emp = self.employee_id.sudo() if self.employee_id else False
        job_pos = (
            emp.job_position
            if emp and 'job_position' in emp._fields and emp.job_position
            else (emp.job_id if emp and emp.job_id else False)
        )
        emp_cat = (
            job_pos.employee_category
            if job_pos and 'employee_category' in job_pos._fields and job_pos.employee_category
            else ''
        )
        cat_name = (emp_cat or self.job_category or (self.resignation_id.job_category if self.resignation_id else '') or '').strip()
        norm = re.sub(r'[-_\s]+', ' ', cat_name.lower()).strip()
        if not norm or norm == 'n/a':
            return None, False
        if 'non managerial' in norm:
            return 'non managerial', False
        if 'manager' in norm:
            return 'managerial', True
        return None, False

    @api.onchange('pf_eligible')
    def _onchange_pf_eligible(self):
        pass

    @api.onchange('severance_eligible')
    def _onchange_severance_eligible(self):
        pass

    @api.depends('resignation_id.payment_request_pf', 'resignation_id.resignation_type_id', 'service_years', 'employee_id')
    def _compute_pf_eligible(self):

        for rec in self:
            if rec.resignation_id and not rec.resignation_id.payment_request_pf:
                rec.pf_eligible = 'no'
                rec.pf_ineligible_reason = 'PF payment disabled by Gatekeeper configuration.'
                continue
                
            # Check probation completion via hr.version contract
            contract = self._get_active_contract(rec.employee_id)
            still_on_probation = contract and contract.state == 'probation'

            # Fetch minimum years from separation type, default to 2.0
            sep_type = rec.resignation_id.resignation_type_id
            min_years = sep_type.pf_min_service_years if sep_type else 2.0

            if sep_type and not sep_type.pays_provident_fund:
                rec.pf_eligible          = 'no'
                rec.pf_ineligible_reason = 'PF is disabled for this Separation Type.'
            elif rec.service_years < min_years:
                rec.pf_eligible          = 'no'
                rec.pf_ineligible_reason = (
                    'Minimum %.1f years required (Joined to Request date). '
                    'Actual: %.2f years.' % (min_years, rec.service_years)
                )
            elif still_on_probation:
                rec.pf_eligible          = 'no'
                rec.pf_ineligible_reason = (
                    'Employee has not completed probation — PF not yet eligible.'
                )
            else:
                rec.pf_eligible          = 'yes'
                rec.pf_ineligible_reason = ''



    @api.depends('debt_mortgage_loan', 'debt_personal_loan', 'debt_rssa_loan', 'debt_guaranteed_loan')
    def _compute_outstanding_debt(self):
        for rec in self:
            rec.outstanding_debt_deduction = (
                rec.debt_mortgage_loan +
                rec.debt_personal_loan +
                abs(rec.debt_rssa_loan) +
                rec.debt_guaranteed_loan
            )

    def _get_matching_severance_rule(self, sep_type, cat_key):
        if not sep_type or not sep_type.pays_severance or not sep_type.severance_rule_ids or not cat_key:
            return self.env['hr.separation.severance.rule']
        return sep_type.severance_rule_ids.filtered(
            lambda r: re.sub(r'[-_\s]+', ' ', (r.employee_category or '').strip().lower()) == cat_key
        )[:1]

    @api.depends(
        'service_years', 'is_misconduct_dismissal', 'has_disciplinary_case',
        'resignation_id.resignation_type_id',
        'resignation_id.resignation_type_id.pays_severance',
        'resignation_id.resignation_type_id.severance_rule_ids',
        'resignation_id.resignation_type_id.severance_rule_ids.employee_category',
        'resignation_id.resignation_type_id.severance_rule_ids.min_service_years',
        'job_category', 'resignation_id.job_category',
        'employee_id.job_position', 'employee_id.job_id',
        'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category',
    )
    def _compute_severance_eligible(self):
        for rec in self:
            sep_type = rec.resignation_id.resignation_type_id
            if not sep_type or not sep_type.pays_severance:
                rec.severance_eligible          = 'no'
                rec.severance_ineligible_reason = (
                    'Severance is disabled for this Separation Type.'
                    if sep_type else 'Separation Type is not set.'
                )
                continue

            # 1. Determine employee category (Managerial vs Non Managerial) first
            cat_key, is_mgr = rec._resolve_job_category_info()
            if not cat_key:
                rec.severance_eligible          = 'no'
                rec.severance_ineligible_reason = 'Employee Job Category (Managerial / Non Managerial) is not set.'
                continue

            # 2. Match severance rule for that category and verify minimum service years
            cat_label = 'Managerial' if is_mgr else 'Non-Managerial'
            rule = rec._get_matching_severance_rule(sep_type, cat_key)
            if not rule or not rule.min_service_years or rule.min_service_years <= 0:
                rec.severance_eligible          = 'no'
                rec.severance_ineligible_reason = (
                    'Minimum service years rule is not configured for %s under %s.' % (cat_label, sep_type.name)
                )
                continue

            min_years = rule.min_service_years
            if rec.service_years < min_years:
                rec.severance_eligible          = 'no'
                rec.severance_ineligible_reason = 'Minimum %.1f years required (%s). Actual: %.2f years.' % (
                    min_years, cat_label, rec.service_years
                )
            else:
                rec.severance_eligible          = 'yes'
                rec.severance_ineligible_reason = ''

    @api.depends(
        'severance_eligible', 'service_years', 'basic_salary', 'joined_date',
        'settlement_date', 'resignation_id.release_date', 'resignation_id.expected_last_day',
        'resignation_id.resignation_type_id',
        'resignation_id.resignation_type_id.pays_severance',
        'resignation_id.resignation_type_id.severance_rule_ids',
        'resignation_id.resignation_type_id.severance_rule_ids.employee_category',
        'resignation_id.resignation_type_id.severance_rule_ids.max_severance_months',
        'job_category', 'resignation_id.job_category',
        'employee_id.job_position', 'employee_id.job_id',
        'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category',
    )
    def _compute_severance_amount(self):
        for rec in self:
            if rec.severance_eligible != 'yes' or rec.basic_salary <= 0:
                rec.severance_amount = 0.0
                rec.income_tax_severance = 0.0
                rec.net_severance_amount = 0.0
                rec.years_for_severance = 0.0
                if rec.severance_ineligible_reason:
                    rec.severance_breakdown_html = f"""
                    <div class="alert alert-secondary text-center p-3 my-2" role="alert">
                        <h6 class="mb-1"><i class="fa fa-info-circle me-1"></i> Not Eligible for Severance Pay</h6>
                        <small class="text-muted">{rec.severance_ineligible_reason}</small>
                    </div>
                    """
                else:
                    rec.severance_breakdown_html = False
                continue

            emp = rec.employee_id
            sep_type = rec.resignation_id.resignation_type_id
            cat_key, is_manager = rec._resolve_job_category_info()
            category_label = 'Managerial Level' if is_manager else 'Non-Managerial Level'

            max_months = 12
            matching_rule = rec._get_matching_severance_rule(sep_type, cat_key)
            if matching_rule and matching_rule.max_severance_months:
                max_months = matching_rule.max_severance_months

            # Determine start and release / settlement dates
            start_date = rec.joined_date
            if not start_date and emp:
                start_date = getattr(emp, 'first_contract_date', False) or getattr(emp, 'start_date', False)
            end_date = rec._get_effective_calculation_date()

            if not start_date or not end_date or end_date < start_date:
                rec.severance_amount = 0.0
                rec.income_tax_severance = 0.0
                rec.net_severance_amount = 0.0
                rec.years_for_severance = 0.0
                rec.severance_breakdown_html = '<div class="alert alert-warning">Missing employment start date or settlement date.</div>'
                continue

            # Calculate tenure: full years and remaining calendar days (inclusive of end date)
            next_day = end_date + timedelta(days=1)
            rd = relativedelta(next_day, start_date)
            full_years = rd.years
            last_anniv = start_date + relativedelta(years=full_years)
            rem_days = (end_date - last_anniv).days + 1
            if rem_days < 0:
                rem_days = 0

            rec.years_for_severance = full_years + (rem_days / 365.0)
            basic = rec.basic_salary
            denom = 2.0 if is_manager else 3.0
            group_size = 2 if is_manager else 3
            rate_fraction_str = '1/2' if is_manager else '1/3'

            tranches = []

            # 1. First Full Year
            if full_years >= 1:
                y1_end = start_date + relativedelta(years=1) - timedelta(days=1)
                g1 = basic
                t1 = rec._calculate_tax_for_amount(g1)
                tranches.append({
                    'num': 1,
                    'desc': 'FOR THE SERVICE OF YEAR 1 (1st Full Year of service = 1 month salary)',
                    'period': f"{start_date.strftime('%b %d, %Y')} – {y1_end.strftime('%b %d, %Y')}",
                    'factor': '1.0 Month (30 Days)',
                    'gross': g1,
                    'tax': t1,
                    'net': g1 - t1,
                })

                subsequent_years = full_years - 1
                num_groups = subsequent_years // group_size
                odd_years = subsequent_years % group_size

                # Grouped subsequent years (pairs of 2 for Managerial, trios of 3 for Non-Managerial)
                for i in range(1, num_groups + 1):
                    if is_manager:
                        ys = 2 * i
                        ye = ys + 1
                        y_label = f"{ys}, {ye}"
                        factor_str = '2 Years × 15 Days = 1.0 Month'
                    else:
                        ys = 3 * i - 1
                        ye = ys + 2
                        y_label = f"{ys}, {ys+1} & {ye}"
                        factor_str = '3 Years × 10 Days = 1.0 Month'

                    p_start = start_date + relativedelta(years=ys - 1)
                    p_end = start_date + relativedelta(years=ye) - timedelta(days=1)
                    g = basic
                    t = rec._calculate_tax_for_amount(g)
                    tranches.append({
                        'num': len(tranches) + 1,
                        'desc': f"FOR THE SERVICE OF YEAR {y_label} ({rate_fraction_str} of basic salary each)",
                        'period': f"{p_start.strftime('%b %d, %Y')} – {p_end.strftime('%b %d, %Y')}",
                        'factor': factor_str,
                        'gross': g,
                        'tax': t,
                        'net': g - t,
                    })

                # Remaining years after full groups (odd_years) + fractional days (rem_days):
                # calculate in ONE final tranche by converting remaining years to days (365/yr)
                if odd_years > 0 or rem_days > 0:
                    ys = full_years - odd_years + 1 if odd_years > 0 else full_years + 1
                    p_start = start_date + relativedelta(years=ys - 1) if odd_years > 0 else last_anniv
                    p_end = end_date
                    total_rem_days = (odd_years * 365) + rem_days
                    g = round((basic / denom / 365.0) * total_rem_days, 2)
                    t = round(rec._calculate_tax_for_amount(g), 2)
                    if odd_years > 0 and rem_days > 0:
                        yr_lbl = f"{odd_years} Yr{'s' if odd_years > 1 else ''}"
                        year_span = f"{ys} to {full_years}" if odd_years > 1 else f"{ys}"
                        desc_str = (
                            f"FOR THE SERVICE OF YEAR {year_span} & remaining "
                            f"({rate_fraction_str} of basic salary for {total_rem_days} Days: {yr_lbl} × 365 + {rem_days} Days)"
                        )
                        factor_str = f"Prorated ({total_rem_days}/365 Days)"
                    elif odd_years > 0:
                        y_label = f"{ys}" if odd_years == 1 else f"{ys} & {full_years}"
                        days_awarded = (15 if is_manager else 10) * odd_years
                        desc_str = f"FOR THE SERVICE OF YEAR {y_label} ({rate_fraction_str} of basic salary each)"
                        factor_str = (
                            f"{odd_years} Year{'s' if odd_years > 1 else ''} × "
                            f"{15 if is_manager else 10} Days = {days_awarded} Days ({total_rem_days}/365 Days)"
                        )
                    else:
                        desc_str = f"FOR THE SERVICE OF YEAR {full_years} years & remaining ({rate_fraction_str} of basic salary for {rem_days} Days)"
                        factor_str = f"Prorated ({rem_days}/365 Days)"

                    tranches.append({
                        'num': len(tranches) + 1,
                        'desc': desc_str,
                        'period': f"{p_start.strftime('%b %d, %Y')} – {p_end.strftime('%b %d, %Y')}",
                        'factor': factor_str,
                        'gross': g,
                        'tax': t,
                        'net': g - t,
                    })
            elif rem_days > 0:
                # Less than 1 full year
                g = round((basic / 365.0) * rem_days, 2)
                t = rec._calculate_tax_for_amount(g)
                tranches.append({
                    'num': 1,
                    'desc': f"FOR THE SERVICE OF YEAR 1 ({rem_days} Days)",
                    'period': f"{start_date.strftime('%b %d, %Y')} – {end_date.strftime('%b %d, %Y')}",
                    'factor': f"Prorated ({rem_days}/365 Days)",
                    'gross': g,
                    'tax': t,
                    'net': g - t,
                })

            raw_gross = sum(t['gross'] for t in tranches)
            raw_tax = sum(t['tax'] for t in tranches)
            raw_net = raw_gross - raw_tax

            # Check statutory cap
            max_cap = basic * max_months
            is_capped = raw_gross > max_cap
            if is_capped:
                final_gross = max_cap
                tax_ratio = max_cap / raw_gross if raw_gross > 0 else 1.0
                final_tax = round(raw_tax * tax_ratio, 2)
                final_net = round(final_gross - final_tax, 2)
            else:
                final_gross = round(raw_gross, 2)
                final_tax = round(raw_tax, 2)
                final_net = round(raw_net, 2)

            rec.severance_amount = final_gross
            rec.income_tax_severance = final_tax
            rec.net_severance_amount = final_net

            # Render HTML breakdown table
            rows_html = ""
            for t in tranches:
                rows_html += f"""
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="text-align: center; font-weight: bold; color: #495057;">{t['num']}</td>
                    <td>
                        <div style="font-weight: 600; color: #212529;">{t['desc']}</div>
                    </td>
                    <td style="font-size: 0.9em; color: #6c757d; white-space: nowrap;">{t['period']}</td>
                    <td style="text-align: center;"><span class="badge bg-light text-dark border">{t['factor']}</span></td>
                    <td style="text-align: right; font-family: monospace;">{t['gross']:,.2f}</td>
                    <td style="text-align: right; font-family: monospace; color: #dc3545;">{t['tax']:,.2f}</td>
                    <td style="text-align: right; font-family: monospace; font-weight: bold; color: #198754;">{t['net']:,.2f}</td>
                </tr>
                """

            rec.severance_breakdown_html = f"""
            <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; padding: 5px 0;">
                <!-- Top Metrics Cards -->
                <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 16px;">
                    <div style="background: #f8f9fa; border: 1px solid #e9ecef; border-left: 4px solid #0d6efd; border-radius: 6px; padding: 10px 14px;">
                        <div style="font-size: 0.75em; text-transform: uppercase; color: #6c757d; font-weight: bold;">Employee Category</div>
                        <div style="font-size: 1.15em; font-weight: bold; color: #0d6efd; margin-top: 2px;">{category_label}</div>
                        <div style="font-size: 0.8em; color: #495057; margin-top: 3px;">
                            Formula: <strong>1 mo. Yr 1 + {rate_fraction_str} mo./yr</strong> (Severance.xlsx)
                        </div>
                    </div>
                    
                    <div style="background: #f8f9fa; border: 1px solid #e9ecef; border-left: 4px solid #0dcaf0; border-radius: 6px; padding: 10px 14px;">
                        <div style="font-size: 0.75em; text-transform: uppercase; color: #6c757d; font-weight: bold;">Tenure &amp; Dates</div>
                        <div style="font-size: 1.15em; font-weight: bold; color: #212529; margin-top: 2px;">{full_years} Yrs + {rem_days} Days</div>
                        <div style="font-size: 0.8em; color: #6c757d; margin-top: 3px;">
                            {start_date.strftime('%b %d, %Y')} to {end_date.strftime('%b %d, %Y')}
                        </div>
                    </div>

                    <div style="background: #f8f9fa; border: 1px solid #e9ecef; border-left: 4px solid #198754; border-radius: 6px; padding: 10px 14px;">
                        <div style="font-size: 0.75em; text-transform: uppercase; color: #6c757d; font-weight: bold;">Severance Summary</div>
                        <div style="display: flex; justify-content: space-between; margin-top: 2px;">
                            <span style="font-size: 0.85em; color: #495057;">Gross Entitlement:</span>
                            <strong style="font-family: monospace;">{final_gross:,.2f} ETB</strong>
                        </div>
                        <div style="display: flex; justify-content: space-between; margin-top: 2px;">
                            <span style="font-size: 0.85em; color: #dc3545;">Total Income Tax:</span>
                            <strong style="font-family: monospace; color: #dc3545;">- {final_tax:,.2f} ETB</strong>
                        </div>
                        <div style="display: flex; justify-content: space-between; margin-top: 3px; padding-top: 3px; border-top: 1px dashed #ced4da;">
                            <span style="font-weight: bold; color: #198754; font-size: 0.9em;">Net Severance:</span>
                            <strong style="font-family: monospace; color: #198754; font-size: 1.1em;">{final_net:,.2f} ETB</strong>
                        </div>
                    </div>
                </div>

                <!-- Tranche Table -->
                <div style="overflow-x: auto; border: 1px solid #dee2e6; border-radius: 6px;">
                    <table class="table table-hover table-sm mb-0" style="width: 100%; border-collapse: collapse; margin-bottom: 0;">
                        <thead style="background: #f1f3f5; border-bottom: 2px solid #dee2e6;">
                            <tr>
                                <th style="padding: 8px 10px; text-align: center; width: 35px;">#</th>
                                <th style="padding: 8px 10px;">Severance Computation Tranche</th>
                                <th style="padding: 8px 10px;">Calendar Interval</th>
                                <th style="padding: 8px 10px; text-align: center;">Factor / Days</th>
                                <th style="padding: 8px 10px; text-align: right;">Gross Severance (ETB)</th>
                                <th style="padding: 8px 10px; text-align: right;">Income Tax (ETB)</th>
                                <th style="padding: 8px 10px; text-align: right;">Net Severance (ETB)</th>
                            </tr>
                        </thead>
                        <tbody>
                            {rows_html}
                        </tbody>
                        <tfoot style="background: #e9ecef; font-weight: bold; border-top: 2px solid #adb5bd;">
                            <tr>
                                <td colspan="4" style="padding: 10px; text-align: right; text-transform: uppercase; letter-spacing: 0.5px;">
                                    Total Severance Entitlement
                                </td>
                                <td style="padding: 10px; text-align: right; font-family: monospace; font-size: 1.05em; color: #0d6efd;">
                                    {final_gross:,.2f}
                                </td>
                                <td style="padding: 10px; text-align: right; font-family: monospace; font-size: 1.05em; color: #dc3545;">
                                    {final_tax:,.2f}
                                </td>
                                <td style="padding: 10px; text-align: right; font-family: monospace; font-size: 1.1em; color: #198754; background: #d1e7dd;">
                                    {final_net:,.2f}
                                </td>
                            </tr>
                        </tfoot>
                    </table>
                </div>

                <!-- Footnote / Statutory Reference -->
                <div style="margin-top: 10px; font-size: 0.8em; color: #6c757d; line-height: 1.4; padding: 6px 10px; background: #f8f9fa; border-radius: 4px; border: 1px solid #e9ecef;">
                    <strong>Note:</strong> Severance tax is computed individually per full-month salary tranche under the Ethiopian Progressive Tax schedule <em>(Tax = Amount × 35% - 2,050.00 ETB)</em>, and remaining days are taxed at the applicable progressive bracket. Statutory {max_months}-month severance cap = <strong>{max_cap:,.2f} ETB</strong> ({'Cap Applied' if is_capped else 'Within statutory limit'}).
                </div>
            </div>
            """

    @api.depends(
        'resignation_id.total_accrued_leave', 'resignation_id.total_scheduled_leave',
        'basic_salary', 'resignation_id.payment_request_leave_pay', 'resignation_id.resignation_type_id'
    )
    def _compute_accrued_leave_pay(self):
        for rec in self:
            sep_type = rec.resignation_id.resignation_type_id if rec.resignation_id else False
            if sep_type and not sep_type.allow_leave_encashment:
                rec.accrued_leave_pay = 0.0
                rec.income_tax_leave = 0.0
                rec.net_accrued_leave_pay = 0.0
                rec.accrued_leave_notes = f"Leave encashment disabled for {sep_type.name}."
                rec.accrued_leave_breakdown_html = f"""
                <div class="alert alert-secondary text-center p-3 my-2" role="alert">
                    <h6 class="mb-1"><i class="fa fa-info-circle me-1"></i> Leave Encashment Not Applicable</h6>
                    <small class="text-muted">Leave encashment is disabled for separation type: <strong>{sep_type.name}</strong>.</small>
                </div>
                """
                continue

            if rec.resignation_id and not rec.resignation_id.payment_request_leave_pay:
                rec.accrued_leave_pay = 0.0
                rec.income_tax_leave = 0.0
                rec.net_accrued_leave_pay = 0.0
                rec.accrued_leave_notes = "Leave encashment not requested."
                rec.accrued_leave_breakdown_html = """
                <div class="alert alert-secondary text-center p-3 my-2" role="alert">
                    <h6 class="mb-1"><i class="fa fa-info-circle me-1"></i> Leave Encashment Disabled</h6>
                    <small class="text-muted">Payment request for accrued leave was not selected on the resignation request.</small>
                </div>
                """
                continue

            if rec.basic_salary <= 0:
                rec.accrued_leave_pay = 0.0
                rec.income_tax_leave = 0.0
                rec.net_accrued_leave_pay = 0.0
                rec.accrued_leave_notes = "Basic salary is 0.00 ETB."
                rec.accrued_leave_breakdown_html = """
                <div class="alert alert-warning text-center p-3 my-2" role="alert">
                    <h6 class="mb-1"><i class="fa fa-exclamation-triangle me-1"></i> Basic Salary Required</h6>
                    <small class="text-muted">Basic salary is 0.00 ETB. Please verify the active contract.</small>
                </div>
                """
                continue

            accrued_w_days = (rec.resignation_id.total_accrued_leave or 0.0) if rec.resignation_id else 0.0
            scheduled_w_days = (rec.resignation_id.total_scheduled_leave or 0.0) if rec.resignation_id else 0.0
            total_working_days = accrued_w_days + scheduled_w_days

            if total_working_days <= 0:
                rec.accrued_leave_pay = 0.0
                rec.income_tax_leave = 0.0
                rec.net_accrued_leave_pay = 0.0
                rec.accrued_leave_notes = "No accrued or scheduled leave days recorded."
                rec.accrued_leave_breakdown_html = """
                <div class="alert alert-info text-center p-3 my-2" role="alert">
                    <h6 class="mb-1"><i class="fa fa-info-circle me-1"></i> Zero Accrued Leave</h6>
                    <small class="text-muted">No accrued or scheduled leave days recorded for this employee.</small>
                </div>
                """
                continue

            # Ethiopian standard conversion factor: 1.3273 (converts working days to calendar days)
            from decimal import Decimal, ROUND_HALF_UP
            def _r2(val):
                return float(Decimal(str(val)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

            conversion_factor = 1.3273
            total_calendar_days = _r2(total_working_days * conversion_factor)
            daily_rate = _r2(rec.basic_salary / 30.0)

            # Build 30-day tranches / chunks
            chunks = []
            days_rem = total_calendar_days
            chunk_num = 1

            while days_rem > 0.0001:
                chunk_cal_days = _r2(min(30.0, days_rem))
                chunk_work_days = _r2(chunk_cal_days / conversion_factor)
                chunk_gross = _r2(daily_rate * chunk_cal_days)
                chunk_tax = _r2(rec._calculate_tax_for_amount(chunk_gross))
                chunk_net = _r2(chunk_gross - chunk_tax)

                is_full = chunk_cal_days >= 29.99
                desc = f"Tranche {chunk_num}: Full Month Chunk (30.00 Calendar Days)" if is_full else f"Tranche {chunk_num}: Remaining Prorated Chunk ({chunk_cal_days:.2f} Calendar Days)"

                chunks.append({
                    'num': chunk_num,
                    'desc': desc,
                    'cal_days': chunk_cal_days,
                    'work_days': chunk_work_days,
                    'daily_rate': daily_rate,
                    'gross': chunk_gross,
                    'tax': chunk_tax,
                    'net': chunk_net,
                })
                days_rem -= chunk_cal_days
                chunk_num += 1

            total_gross = sum(c['gross'] for c in chunks)
            total_tax = sum(c['tax'] for c in chunks)
            total_net = total_gross - total_tax

            rec.accrued_leave_pay = total_gross
            rec.income_tax_leave = total_tax
            rec.net_accrued_leave_pay = total_net
            rec.accrued_leave_notes = (
                f"{total_working_days:,.2f} working days ({accrued_w_days:,.2f} accrued + {scheduled_w_days:,.2f} sched) "
                f"× 1.3273 = {total_calendar_days:,.2f} cal. days × ({rec.basic_salary:,.2f} ÷ 30) = {total_gross:,.2f}"
            )

            # Render HTML breakdown table matching Severance styling
            rows_html = ""
            for c in chunks:
                rows_html += f"""
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="text-align: center; font-weight: bold; color: #495057;">{c['num']}</td>
                    <td>
                        <div style="font-weight: 600; color: #212529;">{c['desc']}</div>
                    </td>
                    <td style="text-align: center;"><span class="badge bg-light text-dark border">{c['cal_days']:.2f} Days</span></td>
                    <td style="text-align: center;"><span class="badge bg-light text-dark border">{c['work_days']:.2f} Days</span></td>
                    <td style="text-align: right; font-family: monospace;">{c['daily_rate']:,.2f}</td>
                    <td style="text-align: right; font-family: monospace;">{c['gross']:,.2f}</td>
                    <td style="text-align: right; font-family: monospace; color: #dc3545;">{c['tax']:,.2f}</td>
                    <td style="text-align: right; font-family: monospace; font-weight: bold; color: #198754;">{c['net']:,.2f}</td>
                </tr>
                """

            rec.accrued_leave_breakdown_html = f"""
            <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; padding: 5px 0;">
                <!-- Top Metrics Cards -->
                <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin-bottom: 16px;">
                    <div style="background: #f8f9fa; border: 1px solid #e9ecef; border-left: 4px solid #0d6efd; border-radius: 6px; padding: 10px 14px;">
                        <div style="font-size: 0.75em; text-transform: uppercase; color: #6c757d; font-weight: bold;">Leave Working Days</div>
                        <div style="font-size: 1.15em; font-weight: bold; color: #0d6efd; margin-top: 2px;">{total_working_days:,.2f} Days</div>
                        <div style="font-size: 0.8em; color: #495057; margin-top: 3px;">
                            Accrued: <strong>{accrued_w_days:,.2f}</strong> | Sched: <strong>{scheduled_w_days:,.2f}</strong>
                        </div>
                    </div>
                    
                    <div style="background: #f8f9fa; border: 1px solid #e9ecef; border-left: 4px solid #0dcaf0; border-radius: 6px; padding: 10px 14px;">
                        <div style="font-size: 0.75em; text-transform: uppercase; color: #6c757d; font-weight: bold;">Calendar Equivalent</div>
                        <div style="font-size: 1.15em; font-weight: bold; color: #055160; margin-top: 2px;">{total_calendar_days:,.2f} Days</div>
                        <div style="font-size: 0.8em; color: #495057; margin-top: 3px;">
                            Factor: <strong>{conversion_factor}</strong> ({total_working_days:,.2f} × 1.3273)
                        </div>
                    </div>

                    <div style="background: #f8f9fa; border: 1px solid #e9ecef; border-left: 4px solid #6f42c1; border-radius: 6px; padding: 10px 14px;">
                        <div style="font-size: 0.75em; text-transform: uppercase; color: #6c757d; font-weight: bold;">Daily Salary Rate</div>
                        <div style="font-size: 1.15em; font-weight: bold; color: #6f42c1; margin-top: 2px;">{daily_rate:,.2f} ETB</div>
                        <div style="font-size: 0.8em; color: #495057; margin-top: 3px;">
                            Basic Salary: <strong>{rec.basic_salary:,.2f}</strong> ÷ 30
                        </div>
                    </div>

                    <div style="background: #f8f9fa; border: 1px solid #e9ecef; border-left: 4px solid #198754; border-radius: 6px; padding: 10px 14px;">
                        <div style="font-size: 0.75em; text-transform: uppercase; color: #6c757d; font-weight: bold;">Leave Summary</div>
                        <table style="width: 100%; font-size: 0.82em; margin-top: 2px;">
                            <tr>
                                <td style="color: #6c757d;">Gross Entitlement:</td>
                                <td style="text-align: right; font-weight: bold; font-family: monospace;">{total_gross:,.2f} ETB</td>
                            </tr>
                            <tr>
                                <td style="color: #dc3545;">Total Income Tax:</td>
                                <td style="text-align: right; color: #dc3545; font-family: monospace;">- {total_tax:,.2f} ETB</td>
                            </tr>
                            <tr style="border-top: 1px dashed #ced4da;">
                                <td style="font-weight: bold; color: #198754; padding-top: 2px;">Net Leave Pay:</td>
                                <td style="text-align: right; font-weight: bold; color: #198754; font-family: monospace; padding-top: 2px;">{total_net:,.2f} ETB</td>
                            </tr>
                        </table>
                    </div>
                </div>

                <!-- Tranche Breakdown Table -->
                <div style="overflow-x: auto; border: 1px solid #dee2e6; border-radius: 6px; background: #fff;">
                    <table class="table table-sm table-hover mb-0" style="width: 100%; font-size: 0.88em; border-collapse: collapse;">
                        <thead style="background: #f1f3f5; border-bottom: 2px solid #dee2e6; color: #495057;">
                            <tr>
                                <th style="width: 40px; text-align: center; padding: 8px;">#</th>
                                <th style="padding: 8px;">Leave Computation Chunk / Tranche</th>
                                <th style="text-align: center; padding: 8px;">Calendar Days</th>
                                <th style="text-align: center; padding: 8px;">Working Equivalent</th>
                                <th style="text-align: right; padding: 8px;">Daily Rate (ETB)</th>
                                <th style="text-align: right; padding: 8px;">Gross Leave (ETB)</th>
                                <th style="text-align: right; padding: 8px;">Income Tax (ETB)</th>
                                <th style="text-align: right; padding: 8px;">Net Leave (ETB)</th>
                            </tr>
                        </thead>
                        <tbody>
                            {rows_html}
                        </tbody>
                        <tfoot style="background: #e9ecef; font-weight: bold; border-top: 2px solid #adb5bd;">
                            <tr>
                                <td colspan="2" style="text-align: right; padding: 8px; text-transform: uppercase;">TOTAL ACCRUED LEAVE PAY</td>
                                <td style="text-align: center; padding: 8px; font-family: monospace;">{total_calendar_days:,.2f}</td>
                                <td style="text-align: center; padding: 8px; font-family: monospace;">{total_working_days:,.2f}</td>
                                <td style="text-align: right; padding: 8px; font-family: monospace;">-</td>
                                <td style="text-align: right; padding: 8px; font-family: monospace; color: #0d6efd;">{total_gross:,.2f}</td>
                                <td style="text-align: right; padding: 8px; font-family: monospace; color: #dc3545;">{total_tax:,.2f}</td>
                                <td style="text-align: right; padding: 8px; font-family: monospace; color: #198754;">{total_net:,.2f}</td>
                            </tr>
                        </tfoot>
                    </table>
                </div>
                
                <div style="font-size: 0.78em; color: #6c757d; margin-top: 8px; font-style: italic;">
                    Note: Accrued leave working days are converted to calendar days using the statutory 1.3273 conversion factor. Tax is computed individually per 30-day monthly salary tranche under the Ethiopian Progressive Tax schedule.
                </div>
            </div>
            """
    @api.depends('settlement_date', 'date_change_justification', 'resignation_id.release_date', 'resignation_id.expected_last_day')
    def _compute_worked_days_default(self):
        """Auto-fill worked days from (Release Date - 1 day). POMD can override the stored value."""
        for rec in self:
            release_date = rec._get_effective_release_date()
            if release_date:
                rec.worked_days_final_month = min(30, max(0, release_date.day - 1))
            else:
                rec.worked_days_final_month = 30

    def _get_payroll_payment_date(self, target_date):
        """Return payment_date from hr.period containing target_date, or fallback to day 23."""
        if not target_date:
            return False
        if 'hr.period' in self.env:
            period = self.env['hr.period'].sudo().search([
                ('date_start', '<=', target_date),
                ('date_end', '>=', target_date),
            ], limit=1)
            if period and getattr(period, 'payment_date', False):
                return period.payment_date
        return target_date.replace(day=min(23, target_date.day)) if target_date.day < 23 else target_date.replace(day=23)

    def _is_salary_payment_allowed(self):
        """Return (allowed, reason) for final-month salary, allowances, and CBS cash indemnity."""
        self.ensure_one()
        res = self.resignation_id
        sep_type = res.resignation_type_id if res else False
        if sep_type and not sep_type.allow_salary_payment:
            return False, 'Salary payment disabled by Gatekeeper configuration.'
        is_company_sep = bool((res and res.initiated_by == 'company') or (sep_type and sep_type.is_company_terminated))
        if res and not is_company_sep and not res.payment_request_unpaid_salary:
            return False, 'Remaining salary payment not requested.'
        res_date = (res.release_date or res.expected_last_day or res.application_date) if res else False
        payment_date = self._get_payroll_payment_date(res_date) if res_date else False
        if res and res.notice_period_accepted == 'no' and res_date and payment_date and res_date > payment_date:
            return False, f"Full month salary already paid on {payment_date}."
        return True, ''

    @api.depends(
        'basic_salary', 'worked_days_final_month',
        'resignation_id.payment_request_unpaid_salary',
        'resignation_id.notice_period_accepted',
        'resignation_id.resignation_type_id',
        'resignation_id.resignation_type_id.allow_salary_payment',
    )
    def _compute_remaining_salary(self):
        for rec in self:
            allowed, reason = rec._is_salary_payment_allowed()
            if not allowed:
                rec.remaining_salary = 0.0
                rec.remaining_salary_notes = reason
                continue

            worked_days = rec.worked_days_final_month
            basic = rec.basic_salary
            if (not basic or basic <= 0) and rec.employee_id:
                view_data = rec._get_employee_allowance_view_data(rec.employee_id.sudo())
                if view_data and view_data.get('basic_salary', 0.0) > 0:
                    basic = view_data['basic_salary']

            if not worked_days or basic <= 0:
                rec.remaining_salary = 0.0
                rec.remaining_salary_notes = 'No worked days or salary entered.'
            else:
                # Fixed 30-day month basis
                daily_rate = basic / 30.0
                rec.remaining_salary = daily_rate * worked_days
                rec.remaining_salary_notes = f"{worked_days} days × ({basic:,.2f} ÷ 30) = {rec.remaining_salary:,.2f}"

    @api.depends('cbs_start_date', 'cbs_end_date')
    def _compute_cash_indemnity_days(self):
        """
        Placeholder logic for cash indemnity working days calculation.
        """
        for rec in self:
            if rec.cbs_start_date and rec.cbs_end_date and rec.cbs_end_date >= rec.cbs_start_date:
                rec.cash_indemnity_working_days = (rec.cbs_end_date - rec.cbs_start_date).days + 1
            else:
                rec.cash_indemnity_working_days = 0

    @api.depends('remaining_salary')
    def _compute_salary_deductions(self):
        for rec in self:
            if rec.remaining_salary > 0:
                rec.income_tax_deduction = rec._calculate_tax_for_amount(rec.remaining_salary)
                # Standard Ethiopian employee pension deduction is 7%
                rec.pension_deduction = rec.remaining_salary * 0.07
            else:
                rec.income_tax_deduction = 0.0
                rec.pension_deduction = 0.0

    def _get_tax_bracket_and_amount(self, amount):
        """Return (tax_amount, matched_bracket) for a taxable ETB amount."""
        if amount <= 0:
            return 0.0, False
        brackets = self.env['hr.resignation.tax.bracket'].sudo().search([])
        for bracket in brackets:
            if bracket.max_amount == 0.0:
                if amount >= bracket.min_amount:
                    return max(0.0, (amount * bracket.tax_rate) - bracket.deduction), bracket
            elif bracket.min_amount <= amount <= bracket.max_amount:
                return max(0.0, (amount * bracket.tax_rate) - bracket.deduction), bracket
        return 0.0, False

    def _calculate_tax_for_amount(self, amount):
        tax, _bracket = self._get_tax_bracket_and_amount(amount)
        return tax

    def _compute_income_tax_severance(self):
        """Handled directly inside _compute_severance_amount for exact per-tranche tax audit."""
        for rec in self:
            if not rec.income_tax_severance and rec.severance_amount > 0:
                rec._compute_severance_amount()

    def _get_salary_tax_exemption_details(self, basic_amt, gross_sal, fuel_amt=0.0, trans_amt=0.0):
        """Compute salary tax exemption strictly from view_position_allowances.total_tax_exemption."""
        self.ensure_one()
        if gross_sal <= 0:
            return 0.0, ''

        emp = self.employee_id.sudo() if self.employee_id else False
        view_data = self._get_employee_allowance_view_data(emp) if emp else None
        if not (view_data and view_data.get('has_total_tax_exemption_col')):
            return 0.0, ''

        v_total_ex = float(view_data.get('total_tax_exemption') or 0.0)
        if v_total_ex <= 0:
            return 0.0, ''

        total_exemption = round(min(gross_sal, v_total_ex), 2)
        return total_exemption, ''

    @api.model
    def _build_salary_summary_specs(self, totals, basic_account=False, basic_flag=False):
        """Return (name, sequence, amount, notes, account, flag) specs for settlement summary rows."""
        basic_amt = totals['basic_amt']
        allowance_amt = totals['allowance_amt']
        gross_sal = round(totals['gross_sal'], 2)
        tax_exemption = round(totals['tax_exemption'], 2)
        exempt_detail = totals['exempt_detail']
        taxable_income = round(totals['taxable_income'], 2)
        salary_tax = round(totals['salary_tax'], 2)
        salary_pension = round(totals['salary_pension'], 2)
        pf_2_amt = round(totals.get('pf_2_amt', 0.0), 2)
        net_pay = round(totals['net_pay'], 2)
        earnings = round(totals['earnings'], 2)
        total_deduction = round(totals['deductions'], 2)
        net_payment = round(earnings - total_deduction, 2)
        net_components = totals.get('net_component_parts') or []
        non_tax_ded_parts = totals.get('non_tax_ded_parts') or []

        gross_note = (
            f"Remaining Basic Salary ({basic_amt:,.2f}) + Allowances ({allowance_amt:,.2f}) = {gross_sal:,.2f}"
        )
        if tax_exemption > 0 and exempt_detail:
            taxable_note = (
                f"Gross Salary ({gross_sal:,.2f}) - Tax Exemption ({tax_exemption:,.2f}: {exempt_detail}) = {taxable_income:,.2f}"
            )
        else:
            taxable_note = (
                f"Gross Salary ({gross_sal:,.2f}) - Tax Exemption ({tax_exemption:,.2f}) = {taxable_income:,.2f}"
            )
        if pf_2_amt > 0:
            net_note = (
                f"Gross Salary ({gross_sal:,.2f}) - Income Tax ({salary_tax:,.2f}) "
                f"- Pension 7% ({salary_pension:,.2f}) + Provident Fund 2% ({pf_2_amt:,.2f}) = {net_pay:,.2f}"
            )
        else:
            net_note = (
                f"Gross Salary ({gross_sal:,.2f}) - Income Tax ({salary_tax:,.2f}) - Pension 7% ({salary_pension:,.2f}) = {net_pay:,.2f}"
            )

        pos_terms = []
        if net_pay or gross_sal:
            pos_terms.append(f"Net Pay ({net_pay:,.2f})")
        pos_terms.extend(net_components)
        pos_expr = ' + '.join(pos_terms) if pos_terms else "0.00"
        if non_tax_ded_parts:
            neg_expr = ' - '.join(non_tax_ded_parts)
            net_payment_note = f"{pos_expr} - {neg_expr} = {net_payment:,.2f}"
        else:
            net_payment_note = f"{pos_expr} = {net_payment:,.2f}"

        return [
            ('Gross Salary', self._SETTLEMENT_LINE_SEQUENCES.get('gross salary', 180), gross_sal, gross_note, False, False),
            ('Total Taxable Income', self._SETTLEMENT_LINE_SEQUENCES.get('total taxable income', 185), taxable_income, taxable_note, False, False),
            ('Net Pay', self._SETTLEMENT_LINE_SEQUENCES.get('net pay', 200), net_pay, net_note, False, False),
            ('Net Payment', self._SETTLEMENT_LINE_SEQUENCES.get('net payment', 500), net_payment, net_payment_note, basic_account or False, basic_flag or False),
        ]

    @api.model
    def _get_gross_allowance_line_names(self):
        """Return normalized earning line names included in Gross Salary and Income Tax (Salary & Allowances)."""
        names = {label.strip().lower() for _col, label, _tax in self._ALLOWANCE_VIEW_COLUMNS}
        names.update({'cash indemnity', 'acting allowance balance'})
        return names

    def _prepare_salary_tax_and_pension(self, basic_amt, allowance_amt, fuel_amt=0.0, trans_amt=0.0):
        """Compute Income Tax (Salary & Allowances), Pension 7%, and audit note from Gross Salary components."""
        self.ensure_one()
        basic_amt = round(basic_amt or 0.0, 2)
        allowance_amt = round(allowance_amt or 0.0, 2)
        gross_sal = round(basic_amt + allowance_amt, 2)
        tax_exemption, _exempt_detail = self._get_salary_tax_exemption_details(
            basic_amt, gross_sal, fuel_amt=round(fuel_amt or 0.0, 2), trans_amt=round(trans_amt or 0.0, 2)
        )
        taxable_salary_earnings = max(0.0, round(gross_sal - tax_exemption, 2))
        salary_tax_raw, matched_bracket = self._get_tax_bracket_and_amount(taxable_salary_earnings)
        salary_tax = round(salary_tax_raw, 2)
        pension_7 = round(basic_amt * 0.07, 2)
        if matched_bracket:
            rate_pct = matched_bracket.tax_rate * 100.0
            tax_note = (
                f"({taxable_salary_earnings:,.2f} × {rate_pct:g}%) - "
                f"{matched_bracket.deduction:,.2f} = {salary_tax:,.2f}"
            )
        elif taxable_salary_earnings > 0:
            tax_note = f"Tax-exempt bracket (Taxable Income {taxable_salary_earnings:,.2f}) = {salary_tax:,.2f}"
        else:
            tax_note = "No taxable salary/allowance income (Taxable Income = 0.00)"
        return salary_tax, pension_7, tax_note

    def _refresh_salary_income_tax_line(self):
        """Recompute Income Tax (Salary & Allowances) from current breakdown lines (e.g. after Cash Indemnity update)."""
        gross_allowance_names = self._get_gross_allowance_line_names()
        for rec in self:
            tax_line = rec.line_ids.filtered(
                lambda l: l.line_type == 'tax' and (l.name or '').strip().lower() == 'income tax (salary & allowances)'
            )
            if not tax_line and not rec.is_processed:
                continue
            basic_amt = 0.0
            allowance_amt = 0.0
            fuel_amt = 0.0
            trans_amt = 0.0
            for line in rec.line_ids:
                if line.line_type != 'earning':
                    continue
                lname = (line.name or '').strip().lower()
                if lname == 'remaining basic salary':
                    basic_amt += line.amount or 0.0
                elif lname in gross_allowance_names:
                    allowance_amt += line.amount or 0.0
                    if lname == 'fuel allowance':
                        fuel_amt += line.amount or 0.0
                    elif lname == 'transportation allowance':
                        trans_amt += line.amount or 0.0
            salary_tax, pension_7, tax_note = rec._prepare_salary_tax_and_pension(
                basic_amt, allowance_amt, fuel_amt=fuel_amt, trans_amt=trans_amt
            )
            rec.income_tax_deduction = salary_tax
            rec.pension_deduction = pension_7
            if tax_line:
                tax_vals = {
                    'amount': salary_tax,
                    'notes': tax_note,
                }
                if all(not l.is_manually_edited and not (l.edit_justification or '').strip() for l in tax_line):
                    tax_vals['original_amount'] = salary_tax
                tax_line.with_context(allow_settlement_adjustment=True).write(tax_vals)

    def _compute_breakdown_totals(self):
        """Compute settlement totals and summary figures from non-summary lines."""
        self.ensure_one()
        allowance_names = self._get_gross_allowance_line_names()
        taxable = 0.0
        earnings = 0.0
        deductions = 0.0
        basic_amt = 0.0
        allowance_amt = 0.0
        fuel_amt = 0.0
        trans_amt = 0.0
        pf_amt = 0.0
        pf_2_amt = 0.0
        leave_net = 0.0
        leave_tax = 0.0
        has_net_leave = False
        sev_net = 0.0
        sev_tax = 0.0
        has_net_sev = False
        net_component_parts = []
        salary_tax = 0.0
        total_tax = 0.0
        non_tax_ded_parts = []
        salary_pension = 0.0
        basic_account = False
        basic_flag = False
        for line in self.line_ids.sorted(key=lambda l: (l.sequence, l.id)):
            if line.line_type == 'summary':
                continue
            lname = (line.name or '').strip().lower()
            if line.line_type == 'earning':
                earnings += line.amount
                if line.is_taxable:
                    taxable += line.amount
                if lname == 'remaining basic salary':
                    basic_amt += line.amount
                    if line.account:
                        basic_account = line.account
                    if line.flag:
                        basic_flag = line.flag
                elif lname in allowance_names:
                    allowance_amt += line.amount
                    if lname == 'fuel allowance':
                        fuel_amt += line.amount
                    elif lname == 'transportation allowance':
                        trans_amt += line.amount
                elif lname == 'provident fund 2%':
                    pf_2_amt += line.amount
                else:
                    if lname == 'provident fund':
                        pf_amt += line.amount
                    elif lname == 'net accrued leave':
                        has_net_leave = True
                        leave_net += line.amount
                    elif lname == 'net severance':
                        has_net_sev = True
                        sev_net += line.amount
                    if line.amount:
                        net_component_parts.append(f"{line.name} ({line.amount:,.2f})")
            elif line.line_type == 'tax':
                deductions += line.amount
                total_tax += line.amount
                if lname == 'income tax (salary & allowances)':
                    salary_tax += line.amount
                elif lname == 'leave income tax':
                    leave_tax += line.amount
                elif lname == 'severance income tax':
                    sev_tax += line.amount
                else:
                    # Any custom/other non-salary tax not already netted out of Leave/Severance
                    if line.amount:
                        non_tax_ded_parts.append(f"{line.name} ({line.amount:,.2f})")
            elif line.line_type == 'deduction':
                deductions += line.amount
                if lname == 'pension deduction (7%)':
                    salary_pension += line.amount
                elif line.amount:
                    non_tax_ded_parts.append(f"{line.name} ({line.amount:,.2f})")

        # When Leave/Severance rows already store NET amounts, add their taxes back to
        # Gross Entitlements and Taxable Gross so Final Settlement Summary & Net Payment stay exact.
        gross_tax_addback = 0.0
        if has_net_leave and (leave_net > 0 or leave_tax > 0):
            gross_tax_addback += leave_tax
            taxable += leave_net + leave_tax
        if has_net_sev and (sev_net > 0 or sev_tax > 0):
            gross_tax_addback += sev_tax
            taxable += sev_net + sev_tax
        earnings = round(earnings + gross_tax_addback, 2)

        basic_amt = round(basic_amt, 2)
        allowance_amt = round(allowance_amt, 2)
        gross_sal = round(basic_amt + allowance_amt, 2)
        tax_exemption, exempt_detail = self._get_salary_tax_exemption_details(
            basic_amt, gross_sal, fuel_amt=round(fuel_amt, 2), trans_amt=round(trans_amt, 2)
        )
        taxable_income = max(0.0, round(gross_sal - tax_exemption, 2))
        pf_2_amt = round(pf_2_amt, 2)
        net_pay = round(gross_sal - salary_tax - salary_pension + pf_2_amt, 2)
        return {
            'taxable': round(taxable, 2),
            'earnings': earnings,
            'deductions': round(deductions, 2),
            'basic_amt': basic_amt,
            'allowance_amt': allowance_amt,
            'gross_sal': gross_sal,
            'pf_amt': round(pf_amt, 2),
            'pf_2_amt': pf_2_amt,
            'net_component_parts': net_component_parts,
            'non_tax_ded_parts': non_tax_ded_parts,
            'tax_exemption': tax_exemption,
            'exempt_detail': exempt_detail,
            'taxable_income': taxable_income,
            'salary_tax': round(salary_tax, 2),
            'total_tax': round(total_tax, 2),
            'salary_pension': round(salary_pension, 2),
            'net_pay': net_pay,
            'basic_account': basic_account,
            'basic_flag': basic_flag,
        }

    def _get_salary_summary_rows(self):
        """Return (totals_dict, summary_line_specs) for this settlement."""
        self.ensure_one()
        totals = self._compute_breakdown_totals()
        basic_account = totals['basic_account']
        basic_flag = totals['basic_flag']
        if not basic_account or not basic_flag:
            res_acc, res_flag = self._resolve_payroll_account_and_flag('Remaining Basic Salary', line_type='earning')
            basic_account = basic_account or res_acc
            basic_flag = basic_flag or res_flag
        specs = self._build_salary_summary_specs(
            totals, basic_account=basic_account, basic_flag=basic_flag
        )
        return totals, specs

    def _apply_summary_totals(self, totals):
        """Apply computed breakdown totals onto scalar summary fields."""
        self.ensure_one()
        self.taxable_gross = totals['taxable']
        self.total_earnings = totals['earnings']
        self.total_deductions_taxes = totals['deductions']
        self.net_payment = totals['earnings'] - totals['deductions']
        self.total_payment = totals['earnings']
        self.gross_salary = totals['gross_sal']
        self.taxable_income = totals['taxable_income']
        self.net_pay = totals['net_pay']

    @api.onchange('line_ids')
    def _onchange_line_ids_update_summary(self):
        """Recalculate in-table Summary rows and totals live in Draft before Save."""
        Line = self.env['hr.resignation.settlement.line']
        for rec in self:
            if rec.state != 'draft':
                continue
            detail_lines = rec.line_ids.filtered(lambda l: l.line_type != 'summary')
            if not detail_lines and not rec.line_ids:
                continue

            totals, specs = rec._get_salary_summary_rows()
            rec._apply_summary_totals(totals)

            if not detail_lines:
                for line in rec.line_ids.filtered(lambda l: l.line_type == 'summary'):
                    line.amount = 0.0
                    line.original_amount = 0.0
                    line.notes = False
                    line.display_notes = False
                continue

            resignation_id = rec.resignation_id.id if rec.resignation_id else False
            spec_names = {name.lower() for name, _s, _a, _n, _acc, _flg in specs}
            stale_dynamic = rec.line_ids.filtered(
                lambda l: l.line_type == 'summary'
                and (l.name or '').strip().lower() in (
                    'total income tax', 'total entitlements', 'total deduction',
                    'net accrued leave', 'net severance',
                )
                and (l.name or '').strip().lower() not in spec_names
            )
            if stale_dynamic:
                rec.line_ids -= stale_dynamic
            for name, seq, amt, note, acc_no, acc_flag in specs:
                targets = {name.lower()}
                if name == 'Total Taxable Income':
                    targets.add('taxable income')
                existing = rec.line_ids.filtered(
                    lambda l, t=targets: l.line_type == 'summary' and (l.name or '').strip().lower() in t
                )
                if existing:
                    sline = existing[0]
                    if sline.sequence != seq:
                        sline.sequence = seq
                    if abs((sline.amount or 0.0) - amt) >= 0.005:
                        sline.amount = amt
                    if abs((sline.original_amount or 0.0) - amt) >= 0.005:
                        sline.original_amount = amt
                    if (sline.notes or '') != (note or ''):
                        sline.notes = note
                        sline.display_notes = note
                    if (sline.account or False) != (acc_no or False):
                        sline.account = acc_no
                    if (sline.flag or False) != (acc_flag or False):
                        sline.flag = acc_flag
                else:
                    rec.line_ids |= Line.new({
                        'resignation_id': resignation_id,
                        'sequence': seq,
                        'name': name,
                        'line_type': 'summary',
                        'is_taxable': False,
                        'amount': amt,
                        'original_amount': amt,
                        'account': acc_no,
                        'flag': acc_flag,
                        'notes': note,
                        'display_notes': note,
                        'is_manually_added': False,
                        'is_manually_edited': False,
                    })

    def _sync_salary_summary_lines(self):
        """Keep Gross Salary, Total Income Tax, Total Taxable Income, Net Pay, Total Deduction, and Net Payment rows aligned."""
        Line = self.env['hr.resignation.settlement.line'].with_context(allow_settlement_adjustment=True).sudo()
        for rec in self:
            if not rec.line_ids.filtered(lambda l: l.line_type != 'summary'):
                rec._compute_summary()
                rec._sync_journal_lines()
                continue
            _totals, specs = rec._get_salary_summary_rows()
            resignation_id = rec.resignation_id.id if rec.resignation_id else False
            spec_names = {name.lower() for name, _s, _a, _n, _acc, _flg in specs}
            stale_dynamic = rec.line_ids.filtered(
                lambda l: l.line_type == 'summary'
                and (l.name or '').strip().lower() in (
                    'total income tax', 'total entitlements', 'total deduction',
                    'net accrued leave', 'net severance',
                )
                and (l.name or '').strip().lower() not in spec_names
            )
            if stale_dynamic:
                stale_dynamic.with_context(allow_settlement_adjustment=True).sudo().unlink()
            for name, seq, amt, note, acc_no, acc_flag in specs:
                targets = {name.lower()}
                if name == 'Total Taxable Income':
                    targets.add('taxable income')
                existing = rec.line_ids.filtered(
                    lambda l, t=targets: (l.line_type == 'summary' or (not l.is_manually_added and not l.is_manually_edited)) and (l.name or '').strip().lower() in t
                )
                vals = {
                    'sequence': seq,
                    'name': name,
                    'line_type': 'summary',
                    'is_taxable': False,
                    'amount': amt,
                    'original_amount': amt,
                    'account': acc_no,
                    'flag': acc_flag,
                    'notes': note,
                    'is_manually_added': False,
                    'is_manually_edited': False,
                }
                if existing:
                    existing[0].with_context(allow_settlement_adjustment=True).sudo().write(vals)
                    if len(existing) > 1:
                        existing[1:].with_context(allow_settlement_adjustment=True).sudo().unlink()
                else:
                    Line.create({
                        **vals,
                        'settlement_id': rec.id,
                        'resignation_id': resignation_id,
                    })
            rec.invalidate_recordset(['line_ids'])
            rec._compute_summary()
            rec._sync_journal_lines(auto_select_rule=True)

    @api.model
    def _is_guaranteed_loan_deduction_name(self, name):
        return (name or '').strip().lower().startswith('guaranteed loan deduction')

    @api.model
    def _is_personal_od_deduction_name(self, name):
        key = (name or '').strip().lower()
        return 'overdraft' in key or 'rssa' in key

    @api.depends(
        'journal_line_ids.amount', 'journal_line_ids.flag', 'journal_line_ids.entry_type',
        'line_ids.amount', 'line_ids.line_type', 'line_ids.name',
        'debt_rssa_loan', 'pf_amount', 'pf_eligible', 'net_posting_target',
        'od_subsequent_covered', 'od_verified_live_balance', 'od_clearance_verified_date',
        'liability_subsequent_settled', 'net_payment', 'resignation_id.liability', 'state',
    )
    def _compute_journal_totals(self):
        for rec in self:
            debit = sum(l.amount for l in rec.journal_line_ids if l.flag == 'D')
            credit = sum(l.amount for l in rec.journal_line_ids if l.flag == 'C')
            base_d = sum(
                l.amount for l in rec.journal_line_ids
                if l.flag == 'D' and l.entry_type != 'Staff Revolving Receivable'
            )
            base_c = sum(
                l.amount for l in rec.journal_line_ids
                if l.flag == 'C'
                and l.entry_type not in ('OD', 'Net Salary')
                and not rec._is_guaranteed_loan_deduction_name(l.entry_type)
            )
            posted_od = sum(
                l.amount for l in rec.journal_line_ids
                if l.flag == 'C' and l.entry_type == 'OD'
            )
            posted_salary = sum(
                l.amount for l in rec.journal_line_ids
                if l.flag == 'C' and l.entry_type == 'Net Salary'
            )
            staff_rec = round(sum(
                l.amount for l in rec.journal_line_ids
                if l.flag == 'D' and l.entry_type == 'Staff Revolving Receivable'
            ), 2)
            line_od = sum(
                (l.amount or 0.0) for l in rec.line_ids
                if l.line_type == 'deduction'
                and ('overdraft' in (l.name or '').strip().lower() or 'rssa' in (l.name or '').strip().lower())
            )
            full_od = line_od if line_od > 0 else abs(rec.debt_rssa_loan or 0.0)
            if rec.od_subsequent_covered:
                unpaid_od = 0.0
            elif rec.state in ('paid', 'liability_due') and rec.od_clearance_verified_date:
                unpaid_od = round(abs(rec.od_verified_live_balance), 2) if (rec.od_verified_live_balance or 0.0) < -0.005 else 0.0
            else:
                unpaid_od = round(max(0.0, full_od - posted_od), 2)
            if rec.liability_subsequent_settled or (rec.is_manual_payment and rec.state == 'paid'):
                emp_liab_rem = 0.0
            elif staff_rec >= 0.01:
                emp_liab_rem = staff_rec
            elif not rec.journal_line_ids and (rec.resignation_id.liability or 0.0) >= 0.01 and (rec.net_payment or 0.0) < -0.005:
                emp_liab_rem = round(max(0.0, abs(rec.net_payment or 0.0) - unpaid_od), 2)
            else:
                emp_liab_rem = 0.0
            pf_offset_d = sum(
                l.amount for l in rec.journal_line_ids
                if l.flag == 'D' and l.entry_type == 'Provident Fund (OD Offset)'
            )
            pf_offset = (rec.pf_amount or 0.0) if rec.pf_eligible == 'yes' else 0.0
            remaining_unused_pf = max(0.0, pf_offset - pf_offset_d)
            rec.journal_total_debit = round(debit, 2)
            rec.journal_total_credit = round(credit, 2)
            rec.journal_balance_diff = round(debit - credit, 2)
            rec.journal_available_net = round(max(0.0, base_d - pf_offset_d - base_c), 2)
            rec.journal_initial_od = round(full_od, 2)
            rec.journal_posted_od = round(posted_od, 2)
            rec.journal_posted_salary = round(posted_salary, 2)
            rec.journal_unpaid_od = unpaid_od
            rec.journal_od_remaining_after_pf = round(max(0.0, unpaid_od - remaining_unused_pf), 2)
            rec.journal_staff_receivable = staff_rec
            rec.employee_liability_remaining = emp_liab_rem
            if full_od < 0.01:
                rec.od_recovery_status = 'none'
            elif rec.state not in ('paid', 'liability_due'):
                if not rec.journal_line_ids and (rec.net_payment or 0.0) > 0.005:
                    rec.od_recovery_status = 'pending_journal'
                elif unpaid_od >= 0.01:
                    rec.od_recovery_status = 'planned_partial'
                else:
                    rec.od_recovery_status = 'planned_full'
            elif unpaid_od >= 0.01:
                rec.od_recovery_status = 'partial'
            else:
                rec.od_recovery_status = 'full'

    @api.model
    def _resolve_journal_entry_type(self, item_name, line_type='earning', cache=None):
        """Return the Payroll salary rule Name (e.g. Basic Salary, Income tax, OD, Net Salary) or settlement item name."""
        key = (item_name or '').strip().lower()
        if key.startswith('guaranteed loan deduction'):
            key = 'guaranteed loan deduction (separated staff)'
        rules_by_code = (cache or {}).get('rules_by_code', {})

        if key in ('net payment', 'net settlement'):
            net_rule = rules_by_code.get('NET')
            return (net_rule.name if net_rule and net_rule.name else 'Net Salary')

        if key in ('net accrued leave', 'accrued leave pay'):
            return 'Accrued Leave Pay'
        if key in ('net severance', 'severance pay'):
            return 'Severance Pay'
        if key.startswith('guaranteed loan deduction') or key in ('leave income tax', 'severance income tax', 'notice period liability (1 month salary)', 'overpaid salary', 'early release notice liability'):
            return item_name

        if key in self._PAYROLL_SETTLEMENT_MAP:
            for code in self._PAYROLL_SETTLEMENT_MAP[key][0]:
                rule = rules_by_code.get(code.upper())
                if rule and rule.name:
                    return rule.name

        for rule in rules_by_code.values():
            if (rule.name or '').strip().lower() == key and rule.name:
                return rule.name

        return item_name or ''

    def _build_journal_line_vals(self, auto_select_rule=False, recommended_out=None):
        """Build ordered list of dict vals (without settlement_id) for balanced Journal lines."""
        self.ensure_one()
        non_summary = self.line_ids.filtered(lambda l: l.line_type != 'summary')
        if not non_summary:
            return []

        sol_id, is_ifb = self._get_employee_sol_and_ifb()
        cache = self._build_payroll_lookup_cache()
        emp = self.employee_id.sudo() if self.employee_id else False
        ver = self._resolve_employee_contract(employee=emp, resignation=self.resignation_id)
        ref_str = (self.resignation_id.name or '').strip() if self.resignation_id else ''
        emp_id_str = (emp.employee_identification or '').strip() if emp else ''
        remark_value = '-'.join(part for part in (ref_str, sol_id, emp_id_str) if part)
        leave_tax_total = round(sum(
            (l.amount or 0.0) for l in self.line_ids
            if l.line_type == 'tax' and (l.name or '').strip().lower() == 'leave income tax'
        ), 2)
        sev_tax_total = round(sum(
            (l.amount or 0.0) for l in self.line_ids
            if l.line_type == 'tax' and (l.name or '').strip().lower() == 'severance income tax'
        ), 2)

        od_lines = [
            l for l in self.line_ids
            if l.line_type == 'deduction'
            and self._is_personal_od_deduction_name(l.name)
        ]
        guar_lines = [
            l for l in self.line_ids.sorted(key=lambda x: (x.sequence, x.id))
            if l.line_type == 'deduction'
            and self._is_guaranteed_loan_deduction_name(l.name)
            and (l.amount or 0.0) >= 0.005
        ]
        guar_total = round(sum((l.amount or 0.0) for l in guar_lines), 2)
        od_total = round(sum((l.amount or 0.0) for l in od_lines), 2)
        od_line_seq = min((l.sequence or 310) for l in od_lines) if od_lines else 310
        od_acc = (
            self.cbs_od_account
            or (ver and getattr(ver, 'od_account', False))
            or (emp and getattr(emp, 'od_account', False))
            or (od_lines[0].account if od_lines else False)
            or self._resolve_payroll_account_and_flag(
                'Personal RSSA Overdraft Loan', line_type='deduction', sol_id=sol_id, is_ifb=is_ifb, cache=cache, side='credit'
            )[0]
            or (f"{sol_id}0127020380" if sol_id else '0127020380')
        )

        leave_tax_added = False
        sev_tax_added = False
        pf_acc = (
            self.cbs_pf_account
            or (ver and getattr(ver, 'pf_account', False))
            or self._resolve_payroll_account_and_flag(
                'Provident Fund', line_type='earning', sol_id=sol_id, is_ifb=is_ifb, cache=cache, side='debit'
            )[0]
            or (f"{sol_id}0155010140" if sol_id else '0155010140')
        )
        journal_vals = []

        for line in self.line_ids.sorted(key=lambda l: (l.sequence, l.id)):
            amt = round(line.amount or 0.0, 2)
            name_key = (line.name or '').strip().lower()

            if line.line_type == 'earning' and name_key == 'provident fund':
                # Staged CBS PF balance is held in CBS PF account; exclude from payroll settlement journal.
                continue
            if line.line_type == 'deduction' and (
                self._is_personal_od_deduction_name(name_key)
                or self._is_guaranteed_loan_deduction_name(name_key)
            ):
                # Handled after pre-OD net calculation (Transferred Guarantee Debt first, then Personal OD).
                continue

            if line.line_type == 'earning' and name_key == 'net accrued leave' and not leave_tax_added:
                # Breakdown displays Net Accrued Leave; accounting posts Gross Leave Expense (D) alongside Leave Tax (C).
                amt = round(amt + leave_tax_total, 2)
                leave_tax_added = True
            elif line.line_type == 'earning' and name_key == 'net severance' and not sev_tax_added:
                # Breakdown displays Net Severance; accounting posts Gross Severance Expense (D) alongside Severance Tax (C).
                amt = round(amt + sev_tax_total, 2)
                sev_tax_added = True

            if abs(amt) < 0.005:
                continue

            if line.line_type == 'summary':
                # Employer 11% Pension posts as balanced D (Expense) / C (Payable) legs.
                if name_key == 'pension deduction (11%)':
                    deb_acc, _f = self._resolve_payroll_account_and_flag(
                        line.name, line_type='earning', sol_id=sol_id, is_ifb=is_ifb, cache=cache, side='debit'
                    )
                    cred_acc, _f2 = self._resolve_payroll_account_and_flag(
                        line.name, line_type='deduction', sol_id=sol_id, is_ifb=is_ifb, cache=cache, side='credit'
                    )
                    deb_acc = deb_acc or (f"{sol_id}0155010150" if sol_id else '0155010150')
                    cred_acc = cred_acc or (f"{sol_id}0127020260" if sol_id else '0127020260')
                    base_seq = line.sequence or 192
                    pension_11_type = self._resolve_journal_entry_type(
                        line.name, line_type='summary', cache=cache
                    )
                    journal_vals.append({
                        'sequence': base_seq * 10,
                        'account': deb_acc,
                        'flag': 'D' if amt > 0 else 'C',
                        'amount': abs(amt),
                        'entry_type': pension_11_type,
                        'remark': remark_value,
                    })
                    journal_vals.append({
                        'sequence': base_seq * 10 + 1,
                        'account': cred_acc,
                        'flag': 'C' if amt > 0 else 'D',
                        'amount': abs(amt),
                        'entry_type': pension_11_type,
                        'remark': remark_value,
                    })
                continue

            if line.line_type == 'earning':
                flag = 'D' if amt > 0 else 'C'
                acc = line.account or self._resolve_payroll_account_and_flag(
                    line.name, line_type='earning', sol_id=sol_id, is_ifb=is_ifb, cache=cache, side='debit'
                )[0]
            else:
                flag = 'C' if amt > 0 else 'D'
                acc = line.account or self._resolve_payroll_account_and_flag(
                    line.name, line_type=line.line_type, sol_id=sol_id, is_ifb=is_ifb, cache=cache, side='credit'
                )[0]

            journal_vals.append({
                'sequence': (line.sequence or 900) * 10,
                'account': acc or '',
                'flag': flag,
                'amount': abs(amt),
                'entry_type': self._resolve_journal_entry_type(line.name, line_type=line.line_type, cache=cache),
                'remark': remark_value,
            })

        base_d = round(sum(v['amount'] for v in journal_vals if v['flag'] == 'D'), 2)
        base_c = round(sum(v['amount'] for v in journal_vals if v['flag'] == 'C'), 2)
        pre_od_net = round(base_d - base_c, 2)
        avail_net = round(max(0.0, pre_od_net), 2)

        emp_salary_acc = (
            (ver and getattr(ver, 'salary_account', False))
            or (emp and getattr(emp, 'salary_account', False))
            or self._resolve_payroll_account_and_flag(
                'Remaining Basic Salary', line_type='earning', sol_id=sol_id, is_ifb=is_ifb, cache=cache
            )[0]
            or (f"{sol_id}0155010010" if sol_id else '0155010010')
        )
        staff_revolving_gl = (
            self._resolve_payroll_account_and_flag(
                'Personal RSSA Overdraft Loan', line_type='deduction', sol_id=sol_id, is_ifb=is_ifb, cache=cache, side='debit'
            )[0]
            or (f"{sol_id}0127020380" if sol_id else '0127020380')
        )

        pf_eligible_amt = round(self.pf_amount or 0.0, 2) if (self.pf_eligible == 'yes' and (self.pf_amount or 0.0) >= 0.01) else 0.0

        if (od_total + guar_total) < 0.01:
            recommended_mode = 'salary_only'
        elif (avail_net + pf_eligible_amt + 0.005) < (od_total + guar_total):
            recommended_mode = 'od_partial'
        else:
            recommended_mode = 'od_first'
        if recommended_out is not None:
            recommended_out['mode'] = recommended_mode

        mode = recommended_mode if auto_select_rule else (self.net_posting_target or 'od_first')
        od_entry_type = self._resolve_journal_entry_type('Personal RSSA Overdraft Loan', line_type='deduction', cache=cache)
        net_entry_type = self._resolve_journal_entry_type('Net Settlement', line_type='summary', cache=cache)

        if pre_od_net < -0.005:
            # Non-OD mandatory/other deductions exceed entitlements; route shortfall to Staff Revolving GL, never Salary A/C.
            journal_vals.append({
                'sequence': 9900,
                'account': staff_revolving_gl,
                'flag': 'D',
                'amount': round(abs(pre_od_net), 2),
                'entry_type': 'Staff Revolving Receivable',
                'remark': remark_value,
            })
        elif mode == 'salary_only':
            # Scenario 1: No OD / Guaranteed Loan (or Do Not Pay OD) — post 100% of Available Net + Staged PF to Salary A/C.
            salary_total = round((avail_net or 0.0) + (pf_eligible_amt or 0.0), 2)
            if pf_eligible_amt >= 0.005:
                journal_vals.append({
                    'sequence': 210 * 10 + 1,
                    'account': pf_acc,
                    'flag': 'D',
                    'amount': pf_eligible_amt,
                    'entry_type': 'Provident Fund',
                    'remark': remark_value,
                })
            if salary_total >= 0.005:
                journal_vals.append({
                    'sequence': 9900,
                    'account': emp_salary_acc,
                    'flag': 'C',
                    'amount': salary_total,
                    'entry_type': net_entry_type,
                    'remark': remark_value,
                })
        else:
            # Scenario 2 ('od_partial') & Scenario 3 ('od_first'):
            # Option B priority:
            #   1. Transferred Guarantee Debt (posted to each separated borrower's OD account)
            #   2. Personal RSSA Overdraft Loan (posted to employee's own OD account)
            #   3. Remaining surplus to employee's Salary A/C
            rem_payroll = avail_net
            rem_pf = pf_eligible_amt
            pf_to_od = 0.0

            for idx, gl in enumerate(guar_lines):
                gl_amt = round(gl.amount or 0.0, 2)
                gl_acc = (gl.account or '').strip() or staff_revolving_gl
                gl_from_payroll = round(min(gl_amt, rem_payroll), 2)
                rem_payroll = round(max(0.0, rem_payroll - gl_from_payroll), 2)
                gl_still = round(max(0.0, gl_amt - gl_from_payroll), 2)
                gl_from_pf = round(min(gl_still, rem_pf), 2) if (gl_still >= 0.005 and rem_pf >= 0.005) else 0.0
                rem_pf = round(max(0.0, rem_pf - gl_from_pf), 2)
                gl_credit = round(gl_from_payroll + gl_from_pf, 2)
                pf_to_od = round(pf_to_od + gl_from_pf, 2)
                if gl_credit >= 0.005:
                    journal_vals.append({
                        'sequence': (gl.sequence or 335) * 10 + idx,
                        'account': gl_acc,
                        'flag': 'C',
                        'amount': gl_credit,
                        'entry_type': gl.name or 'Guaranteed Loan Deduction (Separated Staff)',
                        'remark': remark_value,
                    })

            posted_od_payroll = round(min(od_total, rem_payroll), 2)
            rem_payroll = round(max(0.0, rem_payroll - posted_od_payroll), 2)
            od_after_payroll = round(max(0.0, od_total - posted_od_payroll), 2)
            od_from_pf = round(min(od_after_payroll, rem_pf), 2) if (od_after_payroll >= 0.005 and rem_pf >= 0.005) else 0.0
            rem_pf = round(max(0.0, rem_pf - od_from_pf), 2)
            total_od_credit = round(posted_od_payroll + od_from_pf, 2)
            pf_to_od = round(pf_to_od + od_from_pf, 2)

            if total_od_credit >= 0.005:
                journal_vals.append({
                    'sequence': od_line_seq * 10,
                    'account': od_acc,
                    'flag': 'C',
                    'amount': total_od_credit,
                    'entry_type': od_entry_type,
                    'remark': remark_value,
                })
            if pf_to_od >= 0.005:
                journal_vals.append({
                    'sequence': 210 * 10,
                    'account': pf_acc,
                    'flag': 'D',
                    'amount': pf_to_od,
                    'entry_type': 'Provident Fund (OD Offset)',
                    'remark': remark_value,
                })
            pf_to_salary = rem_pf
            if pf_to_salary >= 0.005:
                journal_vals.append({
                    'sequence': 210 * 10 + 1,
                    'account': pf_acc,
                    'flag': 'D',
                    'amount': pf_to_salary,
                    'entry_type': 'Provident Fund',
                    'remark': remark_value,
                })
            posted_salary = round(rem_payroll + pf_to_salary, 2)
            if posted_salary >= 0.005:
                journal_vals.append({
                    'sequence': 9900,
                    'account': emp_salary_acc,
                    'flag': 'C',
                    'amount': posted_salary,
                    'entry_type': net_entry_type,
                    'remark': remark_value,
                })

        journal_vals.sort(key=lambda v: v['sequence'])
        return journal_vals

    def _sync_journal_lines(self, auto_select_rule=False):
        """Rebuild balanced Debit (D) / Credit (C) journal rows from Settlement Breakdown."""
        JournalLine = self.env['hr.resignation.settlement.journal.line'].sudo()
        for rec in self:
            existing = rec.journal_line_ids.sudo()
            if existing:
                existing.unlink()
            use_auto = bool(auto_select_rule and rec.state == 'draft')
            rec_info = {} if use_auto else None
            vals_list = rec._build_journal_line_vals(
                auto_select_rule=use_auto,
                recommended_out=rec_info,
            )
            if use_auto and rec_info.get('mode') and rec.net_posting_target != rec_info['mode']:
                rec.with_context(skip_journal_sync=True).sudo().write({
                    'net_posting_target': rec_info['mode'],
                })
            if vals_list:
                JournalLine.create([{**v, 'settlement_id': rec.id} for v in vals_list])
            rec.invalidate_recordset(['journal_line_ids'])

    @api.onchange('net_posting_target')
    def _onchange_net_posting_target(self):
        for rec in self:
            vals_list = rec._build_journal_line_vals()
            rec.journal_line_ids = [fields.Command.clear()] + [
                fields.Command.create(v) for v in vals_list
            ]

    @api.depends('line_ids.amount', 'line_ids.line_type', 'line_ids.is_taxable', 'line_ids.name')
    def _compute_summary(self):
        for rec in self:
            totals = rec._compute_breakdown_totals()
            rec._apply_summary_totals(totals)



    def _compute_total(self):
        """Maintained for backwards-compatibility; delegates to _compute_summary."""
        self._compute_summary()

    _ALLOWANCE_VIEW_COLUMNS = (
        ('representation_allowance', 'Representation Allowance', True),
        ('housing_allowance', 'Housing Allowance', True),
        ('fuel_allowance', 'Fuel Allowance', True),
        ('transport_allowance', 'Transportation Allowance', False),
        ('hardship_allowance', 'Hardship Allowance', True),
        ('cash_indemnity_allowance', 'Cash Indemnity Allowance', True),
        ('mobile_allowance', 'Mobile Allowance', True),
        ('acting_allowance', 'Acting Allowance', True),
        ('disturbance_allowance', 'Disturbance Allowance', True),
    )

    # Sequence order aligned to Excel Salary -> Leave -> Severance -> Grand Summaries
    _SETTLEMENT_LINE_SEQUENCES = {
        'remaining basic salary': 50,
        'representation allowance': 60,
        'housing allowance': 70,
        'fuel allowance': 90,
        'transportation allowance': 100,
        'hardship allowance': 110,
        'cash indemnity allowance': 115,
        'cash indemnity': 115,
        'mobile allowance': 140,
        'acting allowance': 160,
        'acting allowance balance': 161,
        'disturbance allowance': 170,
        'gross salary': 180,
        'total taxable income': 185,
        'taxable income': 185,
        'income tax (salary & allowances)': 190,
        'pension deduction (11%)': 192,
        'provident fund 2%': 194,
        'pension deduction (7%)': 196,
        'net pay': 200,
        'provident fund': 210,
        'net accrued leave': 220,
        'accrued leave pay': 220,
        'leave income tax': 225,
        'net severance': 240,
        'severance pay': 240,
        'severance income tax': 245,
        'rssa payment': 260,
        'other benefits': 270,
        'personal rssa overdraft loan': 310,
        'notice period liability (1 month salary)': 315,
        'personal loan debt': 320,
        'mortgage loan debt': 325,
        'other outstanding debts': 330,
        'guaranteed loan deduction (separated staff)': 335,
        'total income tax': 415,
        'total entitlements': 485,
        'total deduction': 490,
        'net payment': 500,
    }

    @api.model
    def _get_default_line_sequence(self, name, line_type='earning'):
        """Return the canonical section sequence for a settlement line by name and type."""
        key = (name or '').strip().lower()
        if key in self._SETTLEMENT_LINE_SEQUENCES:
            return self._SETTLEMENT_LINE_SEQUENCES[key]
        if key.startswith('guaranteed loan deduction'):
            return 335
        if line_type == 'deduction':
            return 426
        if line_type == 'tax':
            return 412
        if line_type == 'summary':
            return 500
        return 235

    @api.model
    def _resolve_employee_pos_and_grade(self, emp, contract=False):
        """Resolve (job_position, employee_grade) recordsets from hr.employee."""
        if not emp:
            return False, False
        emp_su = emp.sudo()
        emp_pos = getattr(emp_su, 'job_position', False) or getattr(emp_su, 'job_id', False)
        emp_grade = getattr(emp_su, 'grade_id', False) or getattr(emp_su, 'job_grade', False)
        if not emp_grade and emp_pos and hasattr(emp_pos, 'grade'):
            emp_grade = emp_pos.grade
        return emp_pos, emp_grade

    @api.model
    def _fetch_allowance_view_row(self, table_name, where_clause, params, salary_col, source_key, source_label, order_clause=''):
        """Safely fetch one row from view_position_allowances."""
        col_names = [col for col, _label, _tax in self._ALLOWANCE_VIEW_COLUMNS]
        has_total_tax_exemption_col = False

        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("SELECT to_regclass(%s)", (f"public.{table_name}",))
                exists = self.env.cr.fetchone()
                if not exists or not exists[0]:
                    return None
                self.env.cr.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                    (table_name,),
                )
                available_cols = {r[0] for r in self.env.cr.fetchall()}
                has_total_tax_exemption_col = 'total_tax_exemption' in available_cols
                select_list = [salary_col, *col_names, 'job_position_id', 'grade_id', 'grade_code', 'grade_name']
                if has_total_tax_exemption_col:
                    select_list.append('total_tax_exemption')
                query = f"SELECT {', '.join(select_list)} FROM {table_name} WHERE {where_clause} {order_clause} LIMIT 1"
                self.env.cr.execute(query, params)
                row = self.env.cr.fetchone()
        except Exception as exc:
            _logger.warning("Failed querying %s: %s", table_name, exc)
            return None

        if not row:
            return None

        allowances = {
            col: float(row[idx + 1] or 0.0)
            for idx, col in enumerate(col_names)
        }
        offset = 1 + len(col_names)
        result = {
            'source': source_key,
            'source_label': source_label,
            'basic_salary': float(row[0] or 0.0),
            'allowances': allowances,
            'job_position_id': row[offset],
            'grade_id': row[offset + 1],
            'grade_code': row[offset + 2] or '',
            'grade_name': row[offset + 3] or '',
            'has_total_tax_exemption_col': has_total_tax_exemption_col,
            'total_tax_exemption': float(row[offset + 4] or 0.0) if has_total_tax_exemption_col else 0.0,
        }
        return result

    @api.model
    def _get_employee_allowance_view_data(self, emp, contract=False, job_pos=False, emp_grade=False):
        """
        Resolve salary, allowance, and total_tax_exemption strictly from view_position_allowances
        by job_position_id (preferring matching grade_id if present).
        Returns normalized dict or None when no matching position record exists.
        """
        if not emp:
            return None

        emp_su = emp.sudo()
        resolved_pos, resolved_grade = self._resolve_employee_pos_and_grade(emp_su)
        pos_rec = job_pos or resolved_pos
        grade_rec = emp_grade or resolved_grade

        pos_id = pos_rec.id if pos_rec else False
        grade_id = grade_rec.id if grade_rec else False
        if not pos_id:
            return None

        if grade_id:
            return self._fetch_allowance_view_row(
                table_name='view_position_allowances',
                where_clause='job_position_id = %s',
                params=(pos_id, grade_id),
                salary_col='base_salary',
                source_key='position',
                source_label='Position Allowance Table',
                order_clause='ORDER BY CASE WHEN grade_id = %s THEN 0 ELSE 1 END, base_salary DESC',
            )
        return self._fetch_allowance_view_row(
            table_name='view_position_allowances',
            where_clause='job_position_id = %s',
            params=(pos_id,),
            salary_col='base_salary',
            source_key='position',
            source_label='Position Allowance Table',
            order_clause='ORDER BY base_salary DESC',
        )

    def _get_payroll_allowances(self):
        """
        Calculate allowances strictly from the database allowance view tables:
          1. view_employee_allowances (matched by employee_id)
          2. view_position_allowances (matched by job_position_id / grade_id)
        Returns a list of dicts: [{'name': ..., 'amount': ..., 'is_taxable': ..., 'notes': ...}]
        Returns [] when no matching record exists in either table.
        """
        self.ensure_one()
        allowed, _reason = self._is_salary_payment_allowed()
        if not allowed:
            return []
        emp = self.employee_id
        if not emp:
            return []

        worked_days = self.worked_days_final_month or 0
        if worked_days <= 0:
            return []
        proportion = worked_days / 30.0

        emp_pos, emp_grade = self._resolve_employee_pos_and_grade(emp.sudo())

        view_data = self._get_employee_allowance_view_data(
            emp, job_pos=emp_pos, emp_grade=emp_grade
        )
        if not view_data:
            return []

        allowance_lines = []
        grade_lbl = view_data.get('grade_code') or view_data.get('grade_name') or (
            getattr(emp_grade, 'grade_code', '') or getattr(emp_grade, 'name', '') if emp_grade else ''
        )
        source_note = view_data['source_label']
        if grade_lbl:
            source_note = f"{source_note} (Grade {grade_lbl})"

        for col_name, label, is_taxable in self._ALLOWANCE_VIEW_COLUMNS:
            if col_name == 'cash_indemnity_allowance':
                continue  # Always handled via CBS calculation when assigned in payroll
            monthly_val = view_data['allowances'].get(col_name, 0.0)
            if monthly_val > 0:
                prorated = round(monthly_val * proportion, 2)
                allowance_lines.append({
                    'name': label,
                    'amount': prorated,
                    'is_taxable': is_taxable,
                    'notes': f"{source_note}: {worked_days}/30 days × {monthly_val:,.2f} = {prorated:,.2f}",
                })
        return allowance_lines

    # Settlement item -> (candidate hr.salary.rule codes, candidate hr.payroll.account keywords, preferred side, prepend_sol_id)
    _PAYROLL_SETTLEMENT_MAP = {
        'net severance': (('SEVERANCE', 'SEV'), ('severance',), 'debit', False),
        'severance pay': (('SEVERANCE', 'SEV'), ('severance',), 'debit', False),
        'severance income tax': (('IT',), ('income tax payable', 'income tax'), 'credit', True),
        'remaining basic salary': (('BASIC',), ('salary-clerical', 'basic salary'), 'debit', True),
        'housing allowance': (('HOUSERENT', 'HOUSING'), ('housing allowance',), 'debit', True),
        'fuel allowance': (('FUEL',), ('fuel allowance',), 'debit', True),
        'transportation allowance': (('TRANSPORT',), ('transportaion allowance', 'transportation allowance'), 'debit', True),
        'mobile allowance': (('MOBILE',), ('mobile allowance',), 'debit', True),
        'representation allowance': (('RA',), ('representaion allowance', 'representation allowance'), 'debit', True),
        'hardship allowance': (('HARDSHIP',), ('hardship allowance',), 'debit', True),
        'cash indemnity allowance': (('CIA',), ('cash indeminty allownace', 'cash indemnity allowance'), 'debit', True),
        'acting allowance': (('ACTING',), ('acting allowance',), 'debit', True),
        'acting allowance balance': (('ACTING',), ('acting allowance',), 'debit', True),
        'disturbance allowance': (('DISTURB',), ('disturbance allowance',), 'debit', True),
        'cash indemnity': (('CIAB', 'CIA'), ('cash indemnity allowance payable', 'cash indeminty'), 'debit', True),
        'pension deduction (11%)': (('PENSION_BNK',), ('pension fund payable', 'pension'), 'debit', True),
        'provident fund 2%': (('PF',), ('provident fund',), 'debit', True),
        'pension deduction (7%)': (('PENSION',), ('pension fund payable',), 'credit', True),
        'income tax (salary & allowances)': (('IT',), ('income tax payable', 'income tax'), 'credit', True),
        'net accrued leave': (('LEAVE', 'ACCRUED_LEAVE', 'ANNUAL_LEAVE', 'LEAVE_PAY', 'BASIC'), ('accrued leave', 'leave pay', 'leave', 'salary-clerical'), 'debit', True),
        'accrued leave pay': (('LEAVE', 'ACCRUED_LEAVE', 'ANNUAL_LEAVE', 'LEAVE_PAY', 'BASIC'), ('accrued leave', 'leave pay', 'leave', 'salary-clerical'), 'debit', True),
        'leave income tax': (('IT',), ('income tax payable', 'income tax'), 'credit', True),
        'provident fund': (('PF',), ('provident fund',), 'debit', True),
        'notice period liability (1 month salary)': (('NOTICE', 'NOTICE_LIABILITY', 'PENALTY'), ('notice period', 'notice liability', 'penaility', 'penalty'), 'credit', True),
        'early release notice liability': (('NOTICE', 'NOTICE_LIABILITY', 'PENALTY'), ('notice period', 'notice liability', 'penaility', 'penalty'), 'credit', True),
        'overpaid salary': (('BASIC', 'SALARY', 'OVERPAID_SALARY'), ('salary-clerical', 'basic salary', 'overpaid salary'), 'credit', True),
        'personal rssa overdraft loan': (('OD',), ('staff revolving', 'overdraft'), 'credit', True),
        'guaranteed loan deduction (separated staff)': (('GUARANTEED_LOAN', 'OD'), ('guaranteed loan', 'staff revolving'), 'credit', True),
        'personal loan debt': (('PERSONAL_LOAN',), ('personal loan',), 'credit', True),
        'mortgage loan debt': (('MORTGAGE_LOAN', 'MORTGAGE'), ('mortgage loan',), 'credit', True),
        'other outstanding debts': (('OTHER_DEBT',), ('other debt',), 'credit', True),
        'rssa payment': (('RSSA_PAYMENT',), ('rssa payment',), 'debit', True),
        'other benefits': (('OTHER_BENEFIT',), ('other benefit',), 'debit', True),
    }

    def _get_employee_sol_and_ifb(self):
        """Resolve the employee's Operating Unit SOL ID string and IFB flag."""
        self.ensure_one()
        emp = self.employee_id.sudo() if self.employee_id else False
        res = self.resignation_id.sudo() if self.resignation_id else False
        ver = self._resolve_employee_contract(employee=emp, resignation=res)
        ou = (
            (emp and getattr(emp, 'default_operating_unit_id', False))
            or (res and getattr(res, 'operating_unit_id', False))
            or (emp and getattr(emp, 'operating_unit_id', False))
            or (emp and emp.department_id and getattr(emp.department_id, 'operating_unit_id', False))
            or (ver and getattr(ver, 'operating_unit_id', False))
        )
        sol_id = str(ou.sol_id).strip() if (ou and hasattr(ou, 'sol_id') and ou.sol_id) else ''
        is_ifb = bool(ou and getattr(ou, 'is_ifb', False))
        return sol_id, is_ifb

    @api.model
    def _build_payroll_lookup_cache(self):
        """Preload active Payroll salary rules and GL accounts for fast batch resolution."""
        rules_by_code = {}
        if 'hr.salary.rule' in self.env:
            for rule in self.env['hr.salary.rule'].sudo().search([('active', '=', True)], order='sequence asc, id asc'):
                code_key = (rule.code or '').strip().upper()
                if code_key and code_key not in rules_by_code:
                    rules_by_code[code_key] = rule
        accounts = self.env['hr.payroll.account'].sudo().search([('active', '=', True)], order='id asc') if 'hr.payroll.account' in self.env else False
        return {'rules_by_code': rules_by_code, 'accounts': accounts}

    @api.model
    def _extract_payroll_account_code(self, payroll_account):
        """Return the numeric GL code from an hr.payroll.account (handles code/name swapped entries such as Severance)."""
        if not payroll_account:
            return False
        code_val = (payroll_account.code or '').strip()
        name_val = (payroll_account.name or '').strip()
        if re.fullmatch(r'\d+', code_val):
            return code_val
        if re.fullmatch(r'\d+', name_val):
            return name_val
        match = re.search(r'\d{6,}', code_val) or re.search(r'\d{6,}', name_val)
        return match.group(0) if match else (code_val or name_val or False)

    @api.model
    def _format_payroll_account_flag(self, payroll_account):
        """Return the Payroll Account Type label used as Flag (e.g. 'Debit / Expense')."""
        if not payroll_account or not payroll_account.account_type:
            return False
        selection = dict(payroll_account._fields['account_type'].selection)
        return selection.get(payroll_account.account_type, payroll_account.account_type)

    @api.model
    def _select_best_payroll_account(self, candidates, prefer_side='debit', is_ifb=False):
        """Rank matching hr.payroll.account records by banking_type (IFB/Conventional) and account_type."""
        if not candidates:
            return False
        allowed_bank = ('ifb', 'both', False) if is_ifb else ('conventional', 'both', False)
        bank_filtered = candidates.filtered(lambda a: a.banking_type in allowed_bank) or candidates
        if prefer_side == 'credit':
            side_order = {'credit': 0, 'both': 1, 'debit': 2}
        else:
            side_order = {'debit': 0, 'both': 1, 'credit': 2}
        bank_order = {'ifb': 0, 'both': 1, False: 1, 'conventional': 2} if is_ifb else {'conventional': 0, 'both': 1, False: 1, 'ifb': 2}
        return sorted(
            bank_filtered,
            key=lambda a: (bank_order.get(a.banking_type, 9), side_order.get(a.account_type, 9), a.id),
        )[0]

    def _resolve_payroll_account_and_flag(self, item_name, line_type='earning', sol_id=None, is_ifb=None, cache=None, side=None):
        """Resolve (concatenated account number, Payroll Account Type flag) for a settlement line."""
        self.ensure_one()
        if line_type == 'summary' or not item_name or 'hr.payroll.account' not in self.env:
            return False, False

        if sol_id is None or is_ifb is None:
            sol_resolved, ifb_resolved = self._get_employee_sol_and_ifb()
            if sol_id is None:
                sol_id = sol_resolved
            if is_ifb is None:
                is_ifb = ifb_resolved

        if cache is None:
            cache = self._build_payroll_lookup_cache()

        key = (item_name or '').strip().lower()
        if key.startswith('guaranteed loan deduction'):
            key = 'guaranteed loan deduction (separated staff)'
        default_side = 'debit' if line_type == 'earning' else 'credit'
        is_severance_item = 'severance' in key and 'tax' not in key

        if key in self._PAYROLL_SETTLEMENT_MAP:
            rule_codes, account_keywords, prefer_side, prepend_sol_id = self._PAYROLL_SETTLEMENT_MAP[key]
        else:
            rule_codes = ()
            account_keywords = (key,)
            prefer_side = default_side
            prepend_sol_id = not is_severance_item

        if side in ('debit', 'credit'):
            prefer_side = side

        # Never concatenate sol_id onto Severance
        if is_severance_item:
            prepend_sol_id = False

        payroll_acc = False
        rules_by_code = cache.get('rules_by_code', {})
        for code in rule_codes:
            rule = rules_by_code.get(code.upper())
            if not rule:
                continue
            if prefer_side == 'credit':
                payroll_acc = rule.get_rule_account_credit(is_ifb=is_ifb) or rule.get_rule_account_debit(is_ifb=is_ifb)
            else:
                payroll_acc = rule.get_rule_account_debit(is_ifb=is_ifb) or rule.get_rule_account_credit(is_ifb=is_ifb)
            if payroll_acc:
                break

        # Fallback: direct lookup in hr.payroll.account (e.g. Severance or newly added Payroll accounts)
        if not payroll_acc and cache.get('accounts'):
            all_accounts = cache['accounts']
            for kw in account_keywords:
                kw_low = kw.lower()
                matches = all_accounts.filtered(
                    lambda a, k=kw_low: k in (a.code or '').lower() or k in (a.name or '').lower()
                )
                if matches:
                    payroll_acc = self._select_best_payroll_account(matches, prefer_side=prefer_side, is_ifb=is_ifb)
                    if payroll_acc:
                        break

        if not payroll_acc:
            return False, False

        raw_code = self._extract_payroll_account_code(payroll_acc)
        if not raw_code:
            return False, self._format_payroll_account_flag(payroll_acc)

        full_account = f"{sol_id}{raw_code}" if (prepend_sol_id and sol_id) else raw_code
        flag_label = self._format_payroll_account_flag(payroll_acc)
        return full_account, flag_label

    def action_generate_lines(self):
        payroll_cache = self._build_payroll_lookup_cache()
        for rec in self:
            if rec.resignation_id and not rec.resignation_id.settlement_id:
                rec.resignation_id.sudo().write({'settlement_id': rec.id})
                
            rec.line_ids.with_context(allow_settlement_adjustment=True).unlink()
            
            line_vals_list = []
            settlement_id = rec.id
            resignation_id = rec.resignation_id.id if rec.resignation_id else False
            sol_id, is_ifb = rec._get_employee_sol_and_ifb()

            # Helper for adding lines
            def add_line(name, amount, line_type='earning', is_taxable=True, notes='', allow_zero=False, account_override=None):
                if amount > 0 or allow_zero:
                    seq = rec._get_default_line_sequence(name, line_type)
                    acc_no, acc_flag = rec._resolve_payroll_account_and_flag(
                        name,
                        line_type=line_type,
                        sol_id=sol_id,
                        is_ifb=is_ifb,
                        cache=payroll_cache,
                    )
                    if account_override:
                        acc_no = account_override
                    line_vals_list.append({
                        'sequence': seq,
                        'settlement_id': settlement_id,
                        'resignation_id': resignation_id,
                        'name': name,
                        'line_type': line_type,
                        'is_taxable': is_taxable,
                        'amount': round(amount, 2),
                        'original_amount': round(amount, 2),
                        'account': acc_no,
                        'flag': acc_flag,
                        'is_manually_added': False,
                        'is_manually_edited': False,
                        'notes': notes or False,
                    })

            # --- 1. FINAL MONTH BASIC SALARY (Payslip seq 5) ---
            rec._compute_remaining_salary()
            if rec.remaining_salary > 0:
                add_line('Remaining Basic Salary', rec.remaining_salary, line_type='earning', is_taxable=True, notes=rec.remaining_salary_notes)
            else:
                add_line('Remaining Basic Salary', 0.0, line_type='earning', is_taxable=True, notes=rec.remaining_salary_notes or 'Not Eligible: 0 worked days or disabled by policy', allow_zero=True)

            # --- 2. ALLOWANCES IN PAYSLIP SEQUENCE (seq 6..17) ---
            allowances = rec._get_payroll_allowances()
            for alw in allowances:
                add_line(alw['name'], alw['amount'], line_type='earning', is_taxable=alw.get('is_taxable', True), notes=alw.get('notes', ''))

            # --- 2b. SUPPLEMENTARY ROLE ACTING ALLOWANCE BALANCE ---
            if rec.employee_id and 'supplementary.role' in rec.env:
                res_rec = rec.resignation_id
                res_app_date = res_rec.application_date if res_rec else False
                res_rel_date = (res_rec.release_date or res_rec.expected_last_day) if res_rec else False
                supp_recs = rec.env['supplementary.role'].sudo().search([
                    '|',
                    ('employee_name', '=', rec.employee_id.id),
                    ('acting_employee', '=', rec.employee_id.id),
                    ('state', 'in', ('approved', 'revoked')),
                ])
                acting_bal_total = 0.0
                acting_refs = []
                for supp in supp_recs:
                    include_supp = False
                    if supp.state == 'revoked':
                        r_date = getattr(supp, 'revoked_date', False)
                        if r_date and res_app_date and res_rel_date and res_app_date <= r_date <= res_rel_date:
                            include_supp = True
                    elif supp.state == 'approved' and res_rel_date:
                        if hasattr(supp, 'action_revoke_acting_role'):
                            supp.sudo().action_revoke_acting_role(res_rel_date, 'Resignation')
                        else:
                            if hasattr(supp, '_cancel_or_prorate_payouts'):
                                supp.sudo()._cancel_or_prorate_payouts(res_rel_date)
                            supp.sudo().with_context(syncing_end_date=True, syncing_from_delegation=True).write({
                                'state': 'revoked',
                                'status': 'revoked',
                                'end_date': res_rel_date,
                                'revoked_date': res_rel_date,
                                'revoked_by_user_id': rec.env.user.id,
                                'revocation_reason': 'Resignation',
                            })
                        include_supp = True

                    if include_supp and getattr(supp, 'supplementary_payouts', False):
                        target_date = getattr(supp, 'revoked_date', False) or res_rel_date
                        unpaid = sum(
                            float(getattr(p, 'payout_value', 0.0) or getattr(p, 'allowance_amount', 0.0) or getattr(p, 'amount', 0.0) or 0.0)
                            for p in supp.supplementary_payouts
                            if getattr(p, 'status', False) and not getattr(p, 'is_paid', False)
                            and target_date
                            and getattr(p, 'start_date', False) and getattr(p, 'end_date', False)
                            and p.start_date <= target_date <= p.end_date
                        )
                        if unpaid > 0:
                            acting_bal_total += unpaid
                            acting_refs.append(supp.reference or supp.display_name or '')

                if acting_bal_total > 0:
                    ref_note = f"Supplementary Role ({', '.join(r for r in acting_refs if r)})" if acting_refs else 'Supplementary Role Acting Allowance Balance'
                    add_line('Acting Allowance Balance', round(acting_bal_total, 2), line_type='earning', is_taxable=True, notes=ref_note)

            # CBS Cash Indemnity sits at seq 11; only eligible when Cash Indemnity Allowance is assigned in payroll
            salary_allowed, _salary_reason = rec._is_salary_payment_allowed()
            has_payroll_indemnity = rec._has_payroll_cash_indemnity_allowance()
            if not has_payroll_indemnity:
                if rec.cbs_indemnity_amount:
                    rec.cbs_indemnity_amount = 0.0
                add_line(
                    'Cash Indemnity',
                    0.0,
                    line_type='earning',
                    is_taxable=True,
                    notes='Not Eligible: No Cash Indemnity Allowance assigned in payroll',
                    allow_zero=True,
                )
            elif salary_allowed and rec.cbs_indemnity_amount > 0:
                add_line(
                    'Cash Indemnity',
                    rec.cbs_indemnity_amount,
                    line_type='earning',
                    is_taxable=True,
                    notes=f"Calculated from CBS ({rec.cash_indemnity_working_days} working days)",
                )
            else:
                if not salary_allowed and rec.cbs_indemnity_amount:
                    rec.cbs_indemnity_amount = 0.0
                ind_note = (
                    _salary_reason
                    if not salary_allowed and _salary_reason
                    else 'No CBS cash indemnity balance (0.00)'
                )
                add_line(
                    'Cash Indemnity',
                    0.0,
                    line_type='earning',
                    is_taxable=True,
                    notes=ind_note,
                    allow_zero=True,
                )

            # --- 3. PROVIDENT FUND, ACCRUED LEAVE, SEVERANCE & OTHER ENTITLEMENTS (after Allowances) ---
            if rec.pf_eligible == 'yes' and rec.pf_amount > 0:
                pf_note = (
                    f"CBS Staged PF Account ({rec.cbs_pf_account}): {rec.pf_amount:,.2f}"
                    if rec.cbs_pf_account
                    else f"CBS Staged Provident Fund ({rec.service_duration_display or f'{rec.service_years:.2f} yrs'} service): {rec.pf_amount:,.2f}"
                )
                add_line('Provident Fund', rec.pf_amount, line_type='earning', is_taxable=False, notes=pf_note)

            accrued_w = (rec.resignation_id.total_accrued_leave or 0.0) if rec.resignation_id else 0.0
            sched_w = (rec.resignation_id.total_scheduled_leave or 0.0) if rec.resignation_id else 0.0
            tot_w = accrued_w + sched_w
            from decimal import Decimal, ROUND_HALF_UP
            cal_d = float(Decimal(str(tot_w * 1.3273)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
            if rec.accrued_leave_pay > 0:
                base_leave_note = rec.accrued_leave_notes or (
                    f"{tot_w:,.2f} working days ({accrued_w:,.2f} accrued + {sched_w:,.2f} sched) "
                    f"× 1.3273 = {cal_d:,.2f} cal. days × ({rec.basic_salary:,.2f} ÷ 30) = {rec.accrued_leave_pay:,.2f}"
                )
                leave_net_note = (
                    f"{base_leave_note} (Gross {rec.accrued_leave_pay:,.2f} - Tax {rec.income_tax_leave:,.2f} = {rec.net_accrued_leave_pay:,.2f})"
                )
                add_line('Net Accrued Leave', rec.net_accrued_leave_pay, line_type='earning', is_taxable=False, notes=leave_net_note, allow_zero=True)
            else:
                leave_reason = 'Not Eligible: No accrued leave days or encashment disabled'
                if rec.resignation_id and rec.resignation_id.resignation_type_id and not rec.resignation_id.resignation_type_id.allow_leave_encashment:
                    leave_reason = 'Not Eligible: Leave encashment disabled by Separation Type'
                add_line('Net Accrued Leave', 0.0, line_type='earning', is_taxable=False, notes=leave_reason, allow_zero=True)

            if rec.severance_eligible == 'yes' and rec.severance_amount > 0:
                sev_net_note = (
                    f"{rec.years_for_severance:.2f} yrs service × Basic {rec.basic_salary:,.2f} "
                    f"(Gross {rec.severance_amount:,.2f} - Tax {rec.income_tax_severance:,.2f} = {rec.net_severance_amount:,.2f})"
                )
                add_line('Net Severance', rec.net_severance_amount, line_type='earning', is_taxable=False, notes=sev_net_note, allow_zero=True)
            else:
                reason = rec.severance_ineligible_reason or 'Not Eligible for Severance'
                add_line('Net Severance', 0.0, line_type='earning', is_taxable=False, notes=f"Not Eligible: {reason}", allow_zero=True)

            if rec.rssa_payment:
                add_line('RSSA Payment', rec.rssa_payment, line_type='earning', is_taxable=True, notes='Additional RSSA payment entitlement')
            if rec.other_benefits:
                add_line('Other Benefits', rec.other_benefits, line_type='earning', is_taxable=True, notes='Additional separation benefit')

            # --- 4. INCOME TAXES (Payslip seq 40 — before Pension seq 42) ---
            gross_allowance_names = rec._get_gross_allowance_line_names()
            basic_amt = round(rec.remaining_salary or 0.0, 2)
            allowance_amt = round(sum(
                round(v.get('amount') or 0.0, 2)
                for v in line_vals_list
                if v.get('line_type') == 'earning'
                and (v.get('name') or '').strip().lower() in gross_allowance_names
            ), 2)
            fuel_amt = round(
                sum(round(alw['amount'], 2) for alw in allowances if (alw.get('name') or '').strip().lower() == 'fuel allowance'),
                2,
            )
            trans_amt = round(
                sum(round(alw['amount'], 2) for alw in allowances if (alw.get('name') or '').strip().lower() == 'transportation allowance'),
                2,
            )
            salary_tax, pension_7, tax_note = rec._prepare_salary_tax_and_pension(
                basic_amt, allowance_amt, fuel_amt=fuel_amt, trans_amt=trans_amt
            )
            rec.income_tax_deduction = salary_tax
            rec.pension_deduction = pension_7
            add_line('Income Tax (Salary & Allowances)', rec.income_tax_deduction, line_type='tax', is_taxable=False, notes=tax_note, allow_zero=True)

            if rec.accrued_leave_pay > 0 and rec.income_tax_leave > 0:
                tranche_count = max(1, int(-(-cal_d // 30.0))) if cal_d > 0 else 1
                leave_tax_note = (
                    f"Progressive tax across {tranche_count} × 30-day tranche(s) "
                    f"on {rec.accrued_leave_pay:,.2f} = {rec.income_tax_leave:,.2f}"
                )
                add_line('Leave Income Tax', rec.income_tax_leave, line_type='tax', is_taxable=False, notes=leave_tax_note)

            if rec.severance_eligible == 'yes' and rec.severance_amount > 0 and rec.income_tax_severance > 0:
                sev_tax_note = (
                    f"Progressive tax per tranche on Severance Pay "
                    f"({rec.severance_amount:,.2f}) = {rec.income_tax_severance:,.2f}"
                )
                add_line('Severance Income Tax', rec.income_tax_severance, line_type='tax', is_taxable=False, notes=sev_tax_note)

            # --- 5. PENSION 11%, PROVIDENT FUND 2%, AND PENSION DEDUCTION 7% ---
            contract = rec._resolve_employee_contract()
            on_probation = bool(contract and contract.state == 'probation')
            pension_11_amt = 0.0 if on_probation else round(basic_amt * 0.11, 2)
            pf_2_amt = 0.0 if (on_probation or rec.pf_eligible != 'yes') else round(basic_amt * 0.02, 2)
            if pension_11_amt > 0:
                add_line(
                    'Pension Deduction (11%)',
                    pension_11_amt,
                    line_type='summary',
                    is_taxable=False,
                    notes=f"11% × {basic_amt:,.2f} (Remaining Basic Salary, Employer Contribution) = {pension_11_amt:,.2f}",
                )
            if pf_2_amt > 0:
                add_line(
                    'Provident Fund 2%',
                    pf_2_amt,
                    line_type='earning',
                    is_taxable=False,
                    notes=f"2% × {basic_amt:,.2f} (Remaining Basic Salary) = {pf_2_amt:,.2f}",
                )
            if rec.pension_deduction > 0:
                pension_note = f"7% × {rec.remaining_salary:,.2f} (Remaining Basic Salary) = {rec.pension_deduction:,.2f}"
                add_line('Pension Deduction (7%)', rec.pension_deduction, line_type='deduction', is_taxable=False, notes=pension_note)

            # --- 6. OTHER DEDUCTIONS & OD/RSSA LIABILITIES (Payslip seq 47..48) ---
            liability_amount = rec.resignation_id.liability or 0.0
            if liability_amount > 0:
                add_line(
                    'Notice Period Liability (1 Month Salary)',
                    liability_amount,
                    line_type='deduction',
                    is_taxable=False,
                    notes=f"1 month basic salary ({rec.basic_salary:,.2f}) — notice period not accepted",
                )

            if (
                rec.resignation_id
                and rec.resignation_id.notice_period_accepted == 'yes'
                and rec.resignation_id.early_release_requested_by == 'employee'
                and rec.resignation_id.release_date
                and rec.resignation_id.expected_last_day
                and rec.resignation_id.release_date < rec.resignation_id.expected_last_day
            ):
                if rec.basic_salary > 0:
                    early_ded = round(rec.basic_salary, 2)
                    add_line(
                        'Early Release Notice Liability',
                        early_ded,
                        line_type='deduction',
                        is_taxable=False,
                        notes=f"1 month basic salary ({rec.basic_salary:,.2f}) — early release requested by employee",
                    )

            res_date = (rec.resignation_id.release_date or rec.resignation_id.expected_last_day or rec.resignation_id.application_date) if rec.resignation_id else False
            payment_date = rec._get_payroll_payment_date(res_date) if res_date else False
            if rec.resignation_id and rec.resignation_id.notice_period_accepted == 'no' and res_date and payment_date and res_date > payment_date:
                earned_days = min(30, max(0, res_date.day - 1))
                unearned_days = max(0, 30 - earned_days)
                if unearned_days > 0:
                    from decimal import Decimal, ROUND_HALF_UP
                    monthly_alw = 0.0
                    if rec.employee_id:
                        vdata = rec._get_employee_allowance_view_data(rec.employee_id.sudo())
                        if vdata and vdata.get('allowances'):
                            monthly_alw = sum(float(v or 0.0) for v in vdata['allowances'].values())
                    monthly_total = (rec.basic_salary or 0.0) + monthly_alw
                    recovery_amt = float(
                        (Decimal(str(monthly_total)) * Decimal(unearned_days) / Decimal('30')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                    )
                    if recovery_amt > 0:
                        add_line(
                            'Overpaid Salary',
                            recovery_amt,
                            line_type='deduction',
                            is_taxable=False,
                            notes=(
                                f"{unearned_days} unearned day{'s' if unearned_days != 1 else ''} "
                                f"(30-day month minus {earned_days} worked days before release on day {res_date.day}, after {payment_date} payroll) "
                                f"× ({monthly_total:,.2f} ÷ 30) = {recovery_amt:,.2f}"
                            ),
                        )

            if (rec.settlement_authorized or rec.is_debt_offsetting) and rec.outstanding_debt_deduction > 0:
                od_debt_amt = abs(rec.debt_rssa_loan)
                if rec.debt_personal_loan > 0:
                    add_line('Personal Loan Debt', rec.debt_personal_loan, line_type='deduction', is_taxable=False, notes='Outstanding personal loan balance')
                if rec.debt_mortgage_loan > 0:
                    add_line('Mortgage Loan Debt', rec.debt_mortgage_loan, line_type='deduction', is_taxable=False, notes='Outstanding mortgage loan balance')
                other_debt = rec.outstanding_debt_deduction - (od_debt_amt + rec.debt_guaranteed_loan + rec.debt_personal_loan + rec.debt_mortgage_loan)
                if other_debt > 0.01:
                    add_line('Other Outstanding Debts', other_debt, line_type='deduction', is_taxable=False, notes='Additional outstanding separation debts')
                if od_debt_amt > 0:
                    od_acc_display = rec.cbs_od_account or (
                        rec.employee_id and rec.employee_id.sudo().current_version_id and getattr(rec.employee_id.sudo().current_version_id, 'od_account', False)
                    )
                    od_note = f"CBS Live Overdraft (A/C: {od_acc_display})" if od_acc_display else 'CBS Live Overdraft'
                    add_line('Personal RSSA Overdraft Loan', od_debt_amt, line_type='deduction', is_taxable=False, notes=od_note)
                if rec.debt_guaranteed_loan > 0:
                    prefetched = (self.env.context.get('prefetched_guar_items') or {}).get(rec.id)
                    guar_items = prefetched if prefetched is not None else self.env['hr.resignation']._get_transferred_guarantee_debt_items(rec.employee_id)
                    if len(guar_items) == 1:
                        it = guar_items[0]
                        add_line(
                            'Guaranteed Loan Deduction (Separated Staff)',
                            rec.debt_guaranteed_loan,
                            line_type='deduction',
                            is_taxable=False,
                            notes=rec.debt_guaranteed_notes or it.get('note') or 'Transferred liability for separated borrower',
                            account_override=it.get('od_account') or None,
                        )
                    elif len(guar_items) > 1:
                        for it in guar_items:
                            add_line(
                                f"Guaranteed Loan Deduction ({it['borrower_name']})",
                                it['amount'],
                                line_type='deduction',
                                is_taxable=False,
                                notes=it.get('note') or 'Transferred liability for separated borrower',
                                account_override=it.get('od_account') or None,
                            )
                    else:
                        add_line(
                            'Guaranteed Loan Deduction (Separated Staff)',
                            rec.debt_guaranteed_loan,
                            line_type='deduction',
                            is_taxable=False,
                            notes=rec.debt_guaranteed_notes or 'Transferred liability for separated borrower',
                        )

            line_vals_list.sort(key=lambda v: v['sequence'])

            if line_vals_list:
                self.env['hr.resignation.settlement.line'].with_context(allow_settlement_adjustment=True).sudo().create(line_vals_list)
            rec.invalidate_recordset(['line_ids'])
            # --- 7. SUMMARY LINES: Total Entitlements (250), Total Taxable Income (390),
            #        Total Income Tax (415), Total Deduction (490), Net Payment (500) ---
            rec._sync_salary_summary_lines()
            rec.is_processed = True

    @api.depends('pf_eligible', 'pf_ineligible_reason', 'severance_eligible', 'severance_ineligible_reason',
                 'service_years', 'service_duration_display', 'has_disciplinary_case', 'job_category', 'joined_date', 'separation_reason', 'settlement_authorized')
    def _compute_eligibility_notes(self):
        for rec in self:
            rec.eligibility_notes = '\n'.join([
                '-- Separation Context',
                'Separation Reason : %s' % (rec.separation_reason or 'N/A'),
                'Job Category      : %s' % (rec.job_category or 'N/A'),
                'Joined Date       : %s' % (rec.joined_date or 'N/A'),
                'Years of Service  : %s' % (rec.service_duration_display or f'{rec.service_years:.2f}'),
                'Disciplinary Case : %s' % ('Yes' if rec.has_disciplinary_case else 'No'),
                'Misconduct Dismiss: %s' % ('Yes' if rec.is_misconduct_dismissal else 'No'),
                'Company Terminated: %s' % ('Yes' if rec.is_company_terminated else 'No'),
                '',
                '-- Eligibility Results',
                'PF Eligible       : %s' % ('Yes' if rec.pf_eligible == 'yes' else 'No -- ' + (rec.pf_ineligible_reason or '')),
                'Severance Eligible: %s' % ('Yes' if rec.severance_eligible == 'yes' else 'No -- ' + (rec.severance_ineligible_reason or '')),
                '',
                '-- Authorization',
                'Debt Settlement Authorized: %s' % ('Yes' if rec.settlement_authorized else 'No -- deductions will NOT be applied'),
            ])

    # ==================================================================
    # ACTIONS & NOTIFICATIONS
    # ==================================================================

    def _show_success_message(self, message, sticky=False, next_action=None):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Success'),
                'message': message,
                'type': 'success',
                'sticky': sticky,
                'next': next_action or {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            }
        }

    def action_recalculate(self):
        self._check_not_own_settlement('recalculate your own settlement')
        guarantee_warnings = []
        for rec in self:
            # 0. Force refresh of basic salary, contract & accrued leave (as of release date) from resignation record
            if rec.resignation_id:
                rec.resignation_id._compute_employee_info()
                rec.resignation_id._compute_joined_date()
                rec.resignation_id._compute_leave_balances()
                if not rec.resignation_id.settlement_id:
                    rec.resignation_id.sudo().write({'settlement_id': rec.id})

            # 0.1 Synchronize settlement_date with official Release Date (no override)
            if rec.resignation_id and rec.resignation_id.release_date:
                rec.settlement_date = rec.resignation_id.release_date

            rel_date = rec._get_effective_release_date()
            calc_date = rec._get_effective_calculation_date()

            # 0.2 Auto-populate Cash Indemnity calculation date range:
            # startdate = resignation applied date, end date = Release Date - 1 day
            if rec.resignation_id:
                if rec.resignation_id.application_date:
                    rec.cbs_start_date = rec.resignation_id.application_date
                if calc_date:
                    if rec.resignation_id.application_date and calc_date < rec.resignation_id.application_date:
                        rec.cbs_end_date = rel_date
                    else:
                        rec.cbs_end_date = calc_date
            if not rec.cbs_end_date:
                rec.cbs_end_date = calc_date or rel_date
            if not rec.cbs_start_date:
                rec.cbs_start_date = (rec.resignation_id and rec.resignation_id.application_date) or calc_date or rel_date
            rec._compute_cash_indemnity_days()

            # 1. Fetch live CBS accounts and balances (PF, Cash Indemnity, Personal OD, Guaranteed Loans)
            try:
                rec.action_fetch_cbs_employee_accounts()
            except Exception as e:
                _logger.warning("Error fetching CBS accounts in recalculate: %s", e)

            # 2. Run internal Odoo HR calculations
            rec._compute_service_years()
            rec._compute_eligibility_context()
            rec._compute_pf_eligible()
            rec._compute_severance_eligible()
            rec._compute_severance_amount()
            guar_errs, guar_items_by_id = rec._sync_guaranteed_loan_liability(return_items=True)
            guarantee_warnings.extend(guar_errs or [])
            rec._compute_outstanding_debt()
            rec._compute_worked_days_default()
            rec._compute_remaining_salary()
            rec._compute_accrued_leave_pay()
            rec._compute_salary_deductions()

            # 3. Generate standard HR lines and set is_processed (runs instantly in ~0.05s)
            rec.with_context(prefetched_guar_items=guar_items_by_id).action_generate_lines()
            
            # 3. Sum up the summary and totals
            rec._sync_salary_summary_lines()
            rec._compute_total()
            rec.is_processed = True
            rec.processed_by_id = self.env.user.id
            rec.processed_date = fields.Datetime.now()

        if guarantee_warnings:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Warning'),
                    'message': _(
                        'Settlement lines calculated, but CBS verification failed/timed out for guaranteed loan(s): %s. '
                        'Please click Recalculate again.'
                    ) % '; '.join(guarantee_warnings),
                    'type': 'warning',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
                },
            }
        return self._show_success_message(_("Standard settlement lines calculated successfully!"))

    def action_set_draft(self):
        self._check_not_own_settlement('reset your own settlement to draft')
        is_hr = (
            self.env.user.has_group('hr_resignation.group_pomd_officer')
            or self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
            or self.env.user.has_group('hr_resignation.group_resignation_admin')
            or self.env.user.has_group('base.group_system')
        )
        if not is_hr:
            raise UserError(_('Only a POMD Officer, HR Manager, or Administrator can reset a settlement to draft.'))
        for rec in self:
            if rec.cbs_payment_status == 'posted':
                raise UserError(_(
                    'Cannot reset to Draft: This settlement has already been posted to CBS (Tran ID: %s).'
                ) % (rec.cbs_tran_id or 'N/A'))
            rec.state = 'draft'
            rec.processed_by_id = False
            rec.processed_date = False
            rec.audited_by_id = False
            rec.audited_date = False
            rec.confirmed_by_id = False
            rec.confirmed_date = False
            rec.paid_by_id = False
            rec.paid_date = False
            rec.adjustments_approved = False
            rec.adjustments_approved_by_id = False
            rec.adjustments_approved_date = False
            rec.od_subsequent_covered = False
            rec.od_verified_live_balance = 0.0
            rec.od_clearance_verified_by_id = False
            rec.od_clearance_verified_date = False
            rec.od_clearance_notes = False
            # Revert resignation status from settled to cleared if settlement is reset
            if rec.resignation_id and rec.resignation_id.state in ('settled', 'completed'):
                rec.resignation_id.state = 'cleared'
                rec.resignation_id.message_post(
                    body=_("Settlement was reset to Draft by %s. Resignation status reverted from Settled to <b>Cleared</b>.") % self.env.user.name,
                    subtype_xmlid='mail.mt_note'
                )
        return self._show_success_message(_("Settlement successfully reset to draft."))

    def action_reset_lines(self):
        """Clear all generated lines and reset is_processed so POMD can regenerate."""
        self._check_not_own_settlement('reset your own settlement lines')
        is_hr = (
            self.env.user.has_group('hr_resignation.group_pomd_officer')
            or self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
            or self.env.user.has_group('base.group_system')
        )
        if not is_hr:
            raise UserError(_('Only POMD or HR Manager can reset settlement lines.'))
        for rec in self:
            rec.line_ids.with_context(allow_settlement_adjustment=True).unlink()
            rec.audit_log_ids.sudo().unlink()
            rec.last_edited_by_id = False
            rec.last_edited_date = False
            rec.last_edit_justification = False
            rec.adjustments_approved = False
            rec.adjustments_approved_by_id = False
            rec.adjustments_approved_date = False
            rec.invalidate_recordset(['line_ids', 'audit_log_ids'])
            rec.is_processed = False
            rec.processed_by_id = False
            rec.processed_date = False
            rec.paid_date = False
            rec.cbs_indemnity_amount = 0.0
            rec.cbs_indemnity_balance = 0.0
            rec.cbs_indemnity_calculated = False
            rec.guarantee_verification_state = 'pending'
            rec.guarantee_verified_by_id = False
            rec.guarantee_verified_date = False
            rec.pf_amount = 0.0
            rec.cbs_sync_status = False
            rec.cbs_pf_sync_status = False
            rec.severance_amount = 0.0
            rec.income_tax_severance = 0.0
            rec.net_severance_amount = 0.0
            rec.severance_breakdown_html = False
            rec.accrued_leave_pay = 0.0
            rec.income_tax_leave = 0.0
            rec.net_accrued_leave_pay = 0.0
            rec.accrued_leave_breakdown_html = False
            rec._sync_salary_summary_lines()
            rec._compute_total()
        return self._show_success_message(_("Settlement lines successfully reset."))


    def _get_cbs_api_token(self, feature_name="CBS", force_refresh=False):
        """
        Authenticate with CBS API and return (base_url, token).
        Uses memory cache to avoid redundant login HTTP requests on every single action.
        """
        global _CBS_TOKEN_CACHE
        now = time.time()
        if not force_refresh and now < _CBS_TOKEN_CACHE.get('fail_until', 0.0):
            raise Exception(_CBS_TOKEN_CACHE.get('fail_reason') or "The external CBS system is temporarily unreachable (cooldown active).")
        if not force_refresh and _CBS_TOKEN_CACHE.get('token') and _CBS_TOKEN_CACHE.get('base_url') and now < _CBS_TOKEN_CACHE.get('expiry', 0):
            return _CBS_TOKEN_CACHE['base_url'], _CBS_TOKEN_CACHE['token']

        base_url = ''
        username = ''
        password = ''
        
        try:
            with self.env.cr.savepoint():
                # Check if table cbs_integration exists safely
                self.env.cr.execute("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'cbs_integration')")
                table_exists = self.env.cr.fetchone()[0]
                if not table_exists:
                    raise Exception("Table 'cbs_integration' does not exist in the database.")

                # Check if required columns exist safely
                self.env.cr.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'cbs_integration'")
                cols = [row[0] for row in self.env.cr.fetchall()]
                required_cols = ['username', 'password', 'endpoint', 'status', 'environment']
                missing_cols = [c for c in required_cols if c not in cols]
                if missing_cols:
                    raise Exception(f"Missing column(s) {', '.join(missing_cols)} in cbs_integration table.")

                self.env.cr.execute(
                    "SELECT username, cbs_decode(password), endpoint, environment FROM cbs_integration WHERE environment = 'CBS' AND (status = 'true' OR status = 't') LIMIT 1")
                row = self.env.cr.fetchone()
                if row:
                    username = (row[0] or '').strip()
                    password = row[1] or ''
                    base_url = (row[2] or '').strip().rstrip('/')
                else:
                    raise Exception("No active CBS Integration found (environment='CBS' and status=True).")
        except Exception as e:
            err_str = str(e)
            if 'cbs_decode' in err_str:
                err_str = "PostgreSQL function 'cbs_decode()' is missing from database."
            raise Exception(err_str)
            
        if not base_url:
            raise Exception("The API endpoint is not configured in cbs_integration.")

        # Login to CBS with 5s connect / 20s read timeout (matching Payroll CBS client)
        login_url = f"{base_url}/api/auth/login"
        try:
            login_resp = requests.post(
                login_url,
                params={'username': username, 'password': password},
                headers={'Content-Type': 'application/json'},
                timeout=(5.0, 20.0),
            )
            if login_resp.status_code == 401:
                _CBS_TOKEN_CACHE['token'] = None
                raise Exception("Unable to confirm permission to load CBS data (401 Unauthorized).")
            login_resp.raise_for_status()
            token = login_resp.json().get('accessToken')
            if not token:
                raise Exception("No accessToken received from CBS authentication response.")
            
            # Cache token for 15 minutes and clear any failure cooldown
            _CBS_TOKEN_CACHE['token'] = token
            _CBS_TOKEN_CACHE['base_url'] = base_url
            _CBS_TOKEN_CACHE['expiry'] = now + 900
            _CBS_TOKEN_CACHE['fail_until'] = 0.0
            _CBS_TOKEN_CACHE['fail_reason'] = None
            return base_url, token
        except requests.exceptions.Timeout:
            msg = "The external CBS system took too long to respond (connection timeout)."
            _CBS_TOKEN_CACHE['fail_until'] = time.time() + 60.0
            _CBS_TOKEN_CACHE['fail_reason'] = msg
            raise Exception(msg)
        except requests.exceptions.ConnectionError:
            msg = "Unable to connect to the external CBS system (server unreachable)."
            _CBS_TOKEN_CACHE['fail_until'] = time.time() + 60.0
            _CBS_TOKEN_CACHE['fail_reason'] = msg
            raise Exception(msg)
        except requests.exceptions.HTTPError:
            raise Exception(f"Unable to load CBS data from the external system (HTTP {login_resp.status_code}).")
        except Exception as e:
            raise Exception(f"Unable to connect to the external CBS system: {str(e)}")

    def _sync_guaranteed_loan_liability(self, return_items=False):
        """Scan for accepted/separated loan guarantees and check borrower OD/RSSA balance in CBS directly.
        Apportions liability dynamically across active/unseparated guarantors (e.g. 50/50 for 2 guarantors).
        Returns any CBS verification error notices (or (errors, items_by_id) when return_items=True).
        """
        Resignation = self.env['hr.resignation']
        all_errors = []
        items_by_id = {}
        for rec in self:
            old_debt = rec.debt_guaranteed_loan or 0.0
            old_notes = rec.debt_guaranteed_notes or ''
            guaranteed_debt, items, error_notes = Resignation._scan_transferred_guarantee_debt(
                rec.employee_id,
                timeout=(2.0, 5.0),
            )
            items_by_id[rec.id] = items
            guarantee_notes = [it['note'] for it in items]
            if error_notes:
                all_errors.extend(error_notes)
                # Preserve any already-fetched non-zero debt rather than overwriting with 0.00 on CBS failure
                if (rec.debt_guaranteed_loan or 0.0) <= 0.0 or guaranteed_debt > 0.0:
                    rec.debt_guaranteed_loan = guaranteed_debt
                combined_notes = guarantee_notes + error_notes
                rec.debt_guaranteed_notes = "; ".join(combined_notes)
            else:
                rec.debt_guaranteed_loan = guaranteed_debt
                rec.debt_guaranteed_notes = "; ".join(guarantee_notes) if guarantee_notes else False
            new_notes = rec.debt_guaranteed_notes or ''
            if error_notes or abs((rec.debt_guaranteed_loan or 0.0) - old_debt) >= 0.01 or new_notes != old_notes:
                rec.guarantee_verification_state = 'pending'
                rec.guarantee_verified_by_id = False
                rec.guarantee_verified_date = False
        if return_items:
            return all_errors, items_by_id
        return all_errors

    @api.depends('employee_id', 'resignation_id', 'resignation_id.rssa_od_guarantier', 'debt_guaranteed_loan', 'debt_guaranteed_notes')
    def _compute_guarantor_summary(self):
        """Describe both (1) who guarantees this employee's OD/RSSA loan and
        (2) any loans this employee is guaranteeing for other staff."""
        Resignation = self.env['hr.resignation']
        for rec in self:
            emp = rec.employee_id.sudo()
            if not emp:
                rec.rssa_od_guarantor = 'None'
                rec.guaranteed_other_status = 'None'
                continue

            # 1. Guarantors covering this employee's own OD/RSSA loan(s)
            own_info = []
            if 'resl.loan' in self.env:
                my_loans = self.env['resl.loan'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('status', 'not in', ['rejected']),
                ])
                for l in my_loans.mapped('guarantor_line_ids').filtered(lambda x: x.state in ('pending', 'accepted', 'separated')):
                    g = l.guarantor_id
                    if not g:
                        continue
                    is_resigned = Resignation._is_employee_separated(g)
                    own_info.append(f"{g.name} (Resigned)" if is_resigned else g.name)
            if own_info:
                rec.rssa_od_guarantor = ', '.join(sorted(set(own_info)))
            elif rec.resignation_id and rec.resignation_id.rssa_od_guarantier:
                rec.rssa_od_guarantor = rec.resignation_id.rssa_od_guarantier
            else:
                rec.rssa_od_guarantor = 'None'

            # 2. Loans this employee guaranteed for other staff
            if rec.debt_guaranteed_notes:
                rec.guaranteed_other_status = rec.debt_guaranteed_notes
            elif 'resl.loan.guarantee' in self.env:
                given_lines = self.env['resl.loan.guarantee'].sudo().search([
                    ('guarantor_id', '=', emp.id),
                    ('state', 'in', ['accepted', 'pending', 'separated']),
                    ('replaced_by_id', '=', False),
                ])
                given_notes = []
                for gl in given_lines:
                    if getattr(gl, 'del_flag', False):
                        continue
                    if gl.replacement_line_ids.filtered(lambda rl: rl.state == 'accepted' and not getattr(rl, 'del_flag', False)):
                        continue
                    loan = gl.loan_id
                    if not loan or getattr(loan, 'status', False) == 'rejected' or getattr(loan, 'del_flag', False):
                        continue
                    b_emp = loan.employee_id if loan else False
                    if not b_emp or b_emp.id == emp.id:
                        continue
                    is_b_sep = Resignation._is_borrower_separated(b_emp)
                    if is_b_sep:
                        status_lbl = 'Borrower Separated'
                    else:
                        status_lbl = 'Active (guarantor must be replaced in RESL)'
                    given_notes.append(f"{b_emp.name} ({loan.name or 'OD Loan'}): {status_lbl}")
                rec.guaranteed_other_status = '; '.join(given_notes) if given_notes else 'None'
            else:
                rec.guaranteed_other_status = 'None'

    def _check_guarantee_verify_access(self):
        """Ensure only authorized settlement officers (and not own settlement) can verify guarantee status."""
        self._check_not_own_settlement('verify guarantee status on your own settlement')
        user = self.env.user
        is_authorized = (
            user.has_group('hr_resignation.group_pomd_officer')
            or user.has_group('hr_resignation.group_resignation_hr_manager')
            or user.has_group('hr_resignation.group_resignation_admin')
            or user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_('Only a POMD Officer, HR Manager, or Administrator can verify guarantee status.'))

    def action_confirm_guarantee_data(self):
        """Confirm that Transferred Guarantee Debt (ETB) and Loans Guaranteed for Others are accurate."""
        self._check_guarantee_verify_access()
        now = fields.Datetime.now()
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Guarantee status can only be confirmed while the settlement is in Draft state.'))
            if rec.debt_guaranteed_notes and 'CBS verification failed/timed out' in rec.debt_guaranteed_notes:
                raise UserError(_(
                    'Cannot confirm while CBS verification timed out or failed.\n\n'
                    'Please check the connection and click "Refresh Live Guarantee Data (RESL & CBS)" first.'
                ))
            rec.write({
                'guarantee_verification_state': 'confirmed',
                'guarantee_verified_by_id': self.env.user.id,
                'guarantee_verified_date': now,
            })
            rec.message_post(
                body=_(
                    "<b>Guarantee Debt &amp; Status Confirmed</b> by <b>%(user)s</b>.<br/>"
                    "• <b>Transferred Guarantee Debt:</b> %(debt).2f ETB<br/>"
                    "• <b>Loans Guaranteed for Others:</b> %(status)s"
                ) % {
                    'user': self.env.user.name,
                    'debt': rec.debt_guaranteed_loan or 0.0,
                    'status': rec.guaranteed_other_status or 'None',
                },
                message_type='notification',
            )
        return self._show_success_message(_('Guarantee status confirmed as correct.'))

    def action_refresh_guarantee_data(self):
        """Re-check RESL guarantees and live CBS borrower balances without wiping other lines."""
        self._check_guarantee_verify_access()
        all_warnings = []
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Guarantee data can only be refreshed while the settlement is in Draft state.'))
            errs = rec._sync_guaranteed_loan_liability()
            if errs:
                all_warnings.extend(errs)
            rec._compute_outstanding_debt()
            rec._compute_guarantor_summary()
            rec.write({
                'guarantee_verification_state': 'pending',
                'guarantee_verified_by_id': False,
                'guarantee_verified_date': False,
            })
            if rec.is_processed:
                rec.action_generate_lines()
                rec._sync_salary_summary_lines()
                rec._compute_total()
        if all_warnings:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Guarantee Refresh Warning'),
                    'message': '; '.join(all_warnings),
                    'type': 'warning',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
                },
            }
        return self._show_success_message(_('Live guarantee data refreshed from RESL & CBS. Please review and confirm.'))

    def action_fetch_cbs_employee_accounts(self):
        """Fetch all CBS accounts (Provident Fund, Cash Indemnity) in a single API call
        from /api/cbs/employee-accounts/{employeeId}.
        """
        global _CBS_TOKEN_CACHE
        for rec in self:
            cbs_user_id = (
                getattr(rec.employee_id.sudo(), 'employee_identification', False)
                or getattr(rec.employee_id.sudo(), 'identification_id', False)
            )
            if not cbs_user_id:
                rec.cbs_pf_sync_status = False
                rec.cbs_sync_status = False
                if rec.resignation_id and rec.resignation_id.rssa:
                    rec.debt_rssa_loan = -abs(rec.resignation_id.rssa)
                rec._sync_guaranteed_loan_liability()
                rec._compute_outstanding_debt()
                continue

            emp_id = str(cbs_user_id).strip()
            try:
                base_url, token = self._get_cbs_api_token("Accounts")
                fetch_url = f"{base_url.rstrip('/')}/api/cbs/employee-accounts/{emp_id}"
                headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}

                resp = requests.get(fetch_url, headers=headers, timeout=(2.0, 5.0))
                if resp.status_code == 401:
                    _CBS_TOKEN_CACHE['token'] = None
                    base_url, token = self._get_cbs_api_token("Accounts", force_refresh=True)
                    headers['Authorization'] = f'Bearer {token}'
                    resp = requests.get(fetch_url, headers=headers, timeout=(2.0, 5.0))

                if resp.status_code == 200:
                    data = resp.json() or {}

                    # 1. Provident Fund Account & Balance
                    pf_data = data.get('pf_account') or {}
                    if pf_data.get('ACCOUNT_NUMBER'):
                        rec.cbs_pf_account = str(pf_data.get('ACCOUNT_NUMBER')).strip()
                    clr_pf = pf_data.get('CLR_BAL_AMT')
                    rec.pf_amount = float(clr_pf) if clr_pf is not None else 0.0

                    # PF Response: If PF balance or account is present, keep it hidden (False).
                    # Only show if there's a specific message from API when no PF account is assigned.
                    if not rec.cbs_pf_account and isinstance(pf_data, dict) and pf_data.get('message'):
                        rec.cbs_pf_sync_status = pf_data.get('message')
                    else:
                        rec.cbs_pf_sync_status = False

                    # 2. Cash Indemnity Account & Balance
                    cia_data = data.get('cash_indemnity_account') or {}
                    if isinstance(cia_data, dict) and cia_data.get('status') == 'not_assigned':
                        rec.cbs_indemnity_account = False
                        rec.cbs_indemnity_balance = 0.0
                    elif isinstance(cia_data, dict):
                        if cia_data.get('ACCOUNT_NUMBER'):
                            rec.cbs_indemnity_account = str(cia_data.get('ACCOUNT_NUMBER')).strip()
                        clr_cia = cia_data.get('CLR_BAL_AMT')
                        rec.cbs_indemnity_balance = float(clr_cia) if clr_cia is not None else 0.0

                    # On initial view / account fetch, Cash Indemnity Response is hidden (False)
                    rec.cbs_sync_status = False

                    # 3. OD / RSSA Loan Balance (Only deduct if negative debt < 0; 0 or positive is NOT a loan debt)
                    od_data = data.get('od_account') or {}
                    if isinstance(od_data, dict) and od_data.get('status') == 'not_assigned':
                        rec.cbs_od_account = False
                        rec.debt_rssa_loan = 0.0
                    elif isinstance(od_data, dict):
                        if od_data.get('ACCOUNT_NUMBER'):
                            rec.cbs_od_account = str(od_data.get('ACCOUNT_NUMBER')).strip()
                        if od_data.get('CLR_BAL_AMT') is not None:
                            try:
                                bal_od = float(od_data.get('CLR_BAL_AMT'))
                                if bal_od < 0:
                                    rec.debt_rssa_loan = bal_od
                                else:
                                    rec.debt_rssa_loan = 0.0
                            except (ValueError, TypeError):
                                rec.debt_rssa_loan = 0.0
                        elif rec.resignation_id and rec.resignation_id.rssa:
                            rec.debt_rssa_loan = -abs(rec.resignation_id.rssa)
                        else:
                            rec.debt_rssa_loan = 0.0
                    elif rec.resignation_id and rec.resignation_id.rssa:
                        rec.debt_rssa_loan = -abs(rec.resignation_id.rssa)
                    else:
                        rec.debt_rssa_loan = 0.0

                    # 3.1 Check Guaranteed Defaulted Loans for separated employees
                    rec._sync_guaranteed_loan_liability()
                    rec._compute_outstanding_debt()

                    # 4. Synchronize Account Numbers back to Employee Current Version if available
                    vals_to_update = {}
                    if rec.cbs_pf_account:
                        vals_to_update['pf_account'] = rec.cbs_pf_account
                    if rec.cbs_indemnity_account:
                        vals_to_update['indemnity_account'] = rec.cbs_indemnity_account
                    if rec.cbs_od_account:
                        vals_to_update['od_account'] = rec.cbs_od_account

                    emp_ver = rec.employee_id.sudo().current_version_id if rec.employee_id else False
                    if vals_to_update and emp_ver:
                        try:
                            emp_ver.sudo().write(vals_to_update)
                        except Exception:
                            pass

                elif resp.status_code == 404:
                    if rec.resignation_id and rec.resignation_id.rssa:
                        rec.debt_rssa_loan = -abs(rec.resignation_id.rssa)
                    rec._sync_guaranteed_loan_liability()
                    rec._compute_outstanding_debt()
                    # Do not show technical notices to users
                    rec.cbs_pf_sync_status = False
                    rec.cbs_sync_status = False
                else:
                    if rec.resignation_id and rec.resignation_id.rssa:
                        rec.debt_rssa_loan = -abs(rec.resignation_id.rssa)
                    rec._sync_guaranteed_loan_liability()
                    rec._compute_outstanding_debt()
                    rec.cbs_pf_sync_status = False
                    rec.cbs_sync_status = False
            except Exception as e:
                _logger.warning("CBS fetch employee accounts error: %s", e)
                if rec.resignation_id and rec.resignation_id.rssa:
                    rec.debt_rssa_loan = -abs(rec.resignation_id.rssa)
                rec._sync_guaranteed_loan_liability()
                rec._compute_outstanding_debt()
                # Never show technical timeouts or host URLs to users
                rec.cbs_pf_sync_status = False
                rec.cbs_sync_status = False

    def _has_payroll_cash_indemnity_allowance(self):
        """Return True when the employee's job position has Cash Indemnity Allowance assigned in view_position_allowances."""
        self.ensure_one()
        emp = self.employee_id
        if not emp:
            return False
        emp_pos, emp_grade = self._resolve_employee_pos_and_grade(emp.sudo())
        view_data = self._get_employee_allowance_view_data(
            emp, job_pos=emp_pos, emp_grade=emp_grade
        )
        return bool(view_data and (view_data.get('allowances', {}).get('cash_indemnity_allowance', 0.0) or 0.0) > 0.0)

    def _upsert_cash_indemnity_line(self, amount, note):
        """Create or update the Cash Indemnity line in Settlement Breakdown."""
        self.ensure_one()
        acc_no, acc_flag = self._resolve_payroll_account_and_flag('Cash Indemnity', line_type='earning')
        existing_line = self.line_ids.filtered(lambda l: l.name == 'Cash Indemnity')
        amt_val = round(amount or 0.0, 2)
        vals = {
            'amount': amt_val,
            'account': acc_no,
            'flag': acc_flag,
            'notes': note,
        }
        if existing_line:
            if all(not l.is_manually_edited and not (l.edit_justification or '').strip() for l in existing_line):
                vals['original_amount'] = amt_val
            existing_line.with_context(allow_settlement_adjustment=True).write(vals)
        else:
            self.env['hr.resignation.settlement.line'].with_context(allow_settlement_adjustment=True).sudo().create({
                **vals,
                'original_amount': amt_val,
                'sequence': self._SETTLEMENT_LINE_SEQUENCES.get('cash indemnity', 115),
                'settlement_id': self.id,
                'resignation_id': self.resignation_id.id if self.resignation_id else False,
                'name': 'Cash Indemnity',
                'line_type': 'earning',
                'is_taxable': True,
                'is_manually_added': False,
                'is_manually_edited': False,
            })

    def action_fetch_cbs_indemnity(self):
        global _CBS_TOKEN_CACHE
        for rec in self:
            salary_allowed, salary_reason = rec._is_salary_payment_allowed()
            if not salary_allowed:
                rec.cbs_indemnity_amount = 0.0
                rec.cbs_sync_status = f"Not Eligible: {salary_reason}"
                rec.cbs_indemnity_calculated = True
                rec._upsert_cash_indemnity_line(0.0, salary_reason)
                rec._refresh_salary_income_tax_line()
                rec._sync_salary_summary_lines()
                rec._compute_total()
                continue

            if not rec._has_payroll_cash_indemnity_allowance():
                rec.cbs_indemnity_amount = 0.0
                rec.cbs_sync_status = "Not Eligible: No Cash Indemnity Allowance assigned in payroll."
                rec.cbs_indemnity_calculated = True
                rec._upsert_cash_indemnity_line(0.0, "Not Eligible: No Cash Indemnity Allowance assigned in payroll")
                rec._refresh_salary_income_tax_line()
                rec._sync_salary_summary_lines()
                rec._compute_total()
                continue

            cbs_user_id = (
                getattr(rec.employee_id.sudo(), 'employee_identification', False)
                or getattr(rec.employee_id.sudo(), 'identification_id', False)
            )
            if not cbs_user_id:
                rec.cbs_indemnity_amount = 0.0
                rec.cbs_sync_status = "No CBS Employee ID on profile."
                rec.cbs_indemnity_calculated = True
                continue

            # 1. Start Date = Resignation Applied Date, End Date = Release Date
            if rec.resignation_id and rec.resignation_id.application_date:
                rec.cbs_start_date = rec.resignation_id.application_date
            elif not rec.cbs_start_date:
                rec.cbs_start_date = fields.Date.today()

            rel_date = rec._get_effective_release_date()
            calc_date = rec._get_effective_calculation_date()
            if rec.cbs_start_date and calc_date and calc_date < rec.cbs_start_date:
                calc_date = rel_date
            if calc_date:
                rec.cbs_end_date = calc_date
            elif not rec.cbs_end_date:
                rec.cbs_end_date = rel_date
            rec._compute_cash_indemnity_days()

            emp_id = str(cbs_user_id).strip()
            base_url = ""
            cia_data = {}
            # 2. Check CBS Employee Accounts for cash indemnity account status first
            try:
                base_url, token = self._get_cbs_api_token("Accounts")
                acc_url = f"{base_url.rstrip('/')}/api/cbs/employee-accounts/{emp_id}"
                headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
                acc_resp = requests.get(acc_url, headers=headers, timeout=(2.0, 10.0))
                if acc_resp.status_code == 401:
                    _CBS_TOKEN_CACHE['token'] = None
                    base_url, token = self._get_cbs_api_token("Accounts", force_refresh=True)
                    headers['Authorization'] = f'Bearer {token}'
                    acc_resp = requests.get(acc_url, headers=headers, timeout=(2.0, 10.0))

                if acc_resp.status_code == 200:
                    acc_data = acc_resp.json() or {}
                    cia_data = acc_data.get('cash_indemnity_account') or {}
                    if isinstance(cia_data, dict):
                        if cia_data.get('ACCOUNT_NUMBER'):
                            rec.cbs_indemnity_account = str(cia_data.get('ACCOUNT_NUMBER')).strip()
                        clr_cia = cia_data.get('CLR_BAL_AMT')
                        if clr_cia is not None:
                            rec.cbs_indemnity_balance = float(clr_cia)
                        if cia_data.get('status') == 'not_assigned' or not rec.cbs_indemnity_account:
                            rec.cbs_indemnity_account = False
                            rec.cbs_indemnity_balance = 0.0
                            # If CBS reports not assigned, show the exact message from the API
                            api_msg = cia_data.get('message') or "No account number on file for this employee."
                            rec.cbs_indemnity_amount = 0.0
                            rec.cbs_sync_status = api_msg
                            rec.cbs_indemnity_calculated = True
                            # Remove indemnity line if exists
                            existing_line = rec.line_ids.filtered(lambda l: l.name == 'Cash Indemnity')
                            if existing_line:
                                existing_line.with_context(allow_settlement_adjustment=True).unlink()
                            rec._refresh_salary_income_tax_line()
                            rec._sync_salary_summary_lines()
                            rec._compute_total()
                            continue
            except Exception as e:
                _logger.warning("CBS check account error before indemnity calculation: %s", e)

            # 3. Call CBS Cash Indemnity Calculation Endpoint
            indemnity_calc_ok = False
            try:
                base_url, token = self._get_cbs_api_token("Cash Indemnity")
                fetch_url = f"{base_url.rstrip('/')}/api/cbs/cash-indemnity"
                api_working_days = rec.cash_indemnity_working_days or 25
                params = {
                    'empId': emp_id,
                    'formDate': rec.cbs_start_date.strftime('%Y-%m-%d'),
                    'toDate': rec.cbs_end_date.strftime('%Y-%m-%d'),
                    'workingDays': api_working_days
                }
                headers = {'Authorization': f'Bearer {token}'}

                resp = requests.get(fetch_url, params=params, headers=headers, timeout=(5.0, 30.0))
                if resp.status_code == 401:
                    _CBS_TOKEN_CACHE['token'] = None
                    base_url, token = self._get_cbs_api_token("Cash Indemnity", force_refresh=True)
                    headers['Authorization'] = f'Bearer {token}'
                    resp = requests.get(fetch_url, params=params, headers=headers, timeout=(5.0, 30.0))

                if resp.status_code == 200:
                    indemnity_calc_ok = True
                    data = resp.json() or {}
                    safe_data = {k.lower(): v for k, v in data.items()} if isinstance(data, dict) else {}
                    fetched_amount = data.get('AMOUNT') if 'AMOUNT' in data else (safe_data.get('amount') or safe_data.get('computedindemnity') or safe_data.get('indemnityamount') or 0.0)
                    try:
                        fetched_amount = float(fetched_amount)
                    except (ValueError, TypeError):
                        fetched_amount = 0.0

                    if fetched_amount > 0:
                        rec.cbs_indemnity_amount = fetched_amount
                        # When calculated, it displays in Calculated Indemnity (ETB) and Response is hidden
                        rec.cbs_sync_status = False
                    else:
                        rec.cbs_indemnity_amount = 0.0
                        api_msg = data.get('message') or data.get('error') or data.get('detail') or safe_data.get('message')
                        if not api_msg and isinstance(cia_data, dict) and cia_data.get('message'):
                            api_msg = cia_data.get('message')
                        rec.cbs_sync_status = api_msg or "No cash indemnity amount calculated for this period."

                elif resp.status_code == 404:
                    indemnity_calc_ok = True
                    rec.cbs_indemnity_amount = 0.0
                    api_msg = False
                    try:
                        err_json = resp.json()
                        api_msg = err_json.get('message') or err_json.get('error')
                    except Exception:
                        pass
                    if not api_msg and isinstance(cia_data, dict) and cia_data.get('message'):
                        api_msg = cia_data.get('message')
                    rec.cbs_sync_status = api_msg or "No indemnity records found in CBS for this employee."
                else:
                    rec.cbs_indemnity_amount = 0.0
                    api_msg = False
                    try:
                        err_json = resp.json()
                        api_msg = err_json.get('message') or err_json.get('error')
                    except Exception:
                        pass
                    rec.cbs_sync_status = api_msg or "Unable to calculate cash indemnity in CBS."

            except requests.exceptions.Timeout:
                rec.cbs_indemnity_amount = 0.0
                rec.cbs_sync_status = "CBS request timed out. Please try again."
            except requests.exceptions.ConnectionError:
                rec.cbs_indemnity_amount = 0.0
                rec.cbs_sync_status = "Unable to connect to CBS. Please check network connection."
            except Exception as e:
                rec.cbs_indemnity_amount = 0.0
                clean_err = str(e).replace("\n", " ")[:60]
                rec.cbs_sync_status = f"CBS Notice: {clean_err}"

            rec.cbs_indemnity_calculated = indemnity_calc_ok

            # 4. Insert or Update the Line in the Settlement Breakdown
            if rec.cbs_indemnity_amount > 0:
                rec._upsert_cash_indemnity_line(
                    rec.cbs_indemnity_amount,
                    f"Calculated from CBS ({rec.cash_indemnity_working_days} working days)",
                )
            else:
                rec._upsert_cash_indemnity_line(0.0, "No CBS cash indemnity balance (0.00)")

            rec._refresh_salary_income_tax_line()
            rec._sync_salary_summary_lines()
            rec._compute_total()

    def action_confirm_settlement(self):
        self._check_not_own_settlement('submit your own settlement for audit')
        if (not self.env.user.has_group('hr_resignation.group_pomd_officer') and not self.env.user.has_group('hr_resignation.group_resignation_hr_manager') and not self.env.user.has_group('base.group_system')
                and not self.env.user.has_group('hr_resignation.group_resignation_admin')):
            raise UserError(_('Only a POMD Officer or HR Manager can confirm the settlement amount.'))
        for rec in self:
            if not rec.cbs_indemnity_calculated and (rec.cbs_indemnity_amount or 0.0) <= 0.0:
                raise UserError(_(
                    'Cash Indemnity must be calculated before proceeding.\n\n'
                    'Please open the "Indemnity, PF & Loans" tab and click "Calculate Cash Indemnity" first.'
                ))
            if rec.guarantee_verification_state != 'confirmed':
                raise UserError(_(
                    'Guaranteed Loan & Guarantee Status must be confirmed before proceeding.\n\n'
                    'Please open the "Indemnity, PF & Loans" tab, check "Transferred Guarantee Debt (ETB)" '
                    'and "Loans Guaranteed for Others" against the employee data (Employee Master / RESL / CBS), '
                    'and click "Transferred Guarantee Debt and Loans Guaranteed for Others Above is Correct" first.'
                ))
            if rec.resignation_id and rec.resignation_id.release_date and rec.settlement_date != rec.resignation_id.release_date:
                rec.settlement_date = rec.resignation_id.release_date
            if rec.outstanding_debt_deduction > 0 and not (rec.settlement_authorized or rec.is_debt_offsetting):
                raise UserError(_('Cannot submit: Outstanding debts must be settled first.'))
            if not rec.journal_line_ids and rec.line_ids.filtered(lambda l: l.line_type != 'summary'):
                rec._sync_journal_lines()
            if rec.journal_line_ids and abs(rec.journal_balance_diff) >= 0.01:
                raise UserError(_(
                    'Journal entries are out of balance (D - C = %.2f). Please recalculate standard lines before submitting.'
                ) % rec.journal_balance_diff)

            rec.state = 'waiting_audit'
            if not rec.processed_by_id:
                rec.processed_by_id = self.env.user.id
            if not rec.processed_date:
                rec.processed_date = fields.Datetime.now()

            # Notify Auditor and HR Manager
            partners = []
            auditor_group = self.env.ref('hr_resignation.group_resignation_auditor', raise_if_not_found=False)
            if auditor_group:
                partners.extend(auditor_group.sudo().user_ids.mapped('partner_id').ids)
            hr_manager_group = self.env.ref('hr_resignation.group_resignation_hr_manager', raise_if_not_found=False)
            if hr_manager_group:
                partners.extend(hr_manager_group.sudo().user_ids.mapped('partner_id').ids)
            
            if partners:
                subject = _('Settlement Submitted for Audit: %s') % rec.employee_id.sudo().name
                body = _('The settlement process for %s has been submitted by the POMD Officer and is awaiting your Audit.') % rec.employee_id.sudo().name
                rec.message_post(body=body, message_type='notification')
                rec.resignation_id._send_notification(list(set(partners)), subject, body)

        return self._show_success_message(_("Settlement successfully submitted for audit!"))

    def action_open_audit_confirm_wizard(self):
        self.ensure_one()
        self._check_not_own_settlement('audit-confirm your own settlement')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Confirm Audit & Send for Payment'),
            'res_model': 'hr.settlement.audit.confirm.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_settlement_id': self.id},
        }

    def action_audit_confirm(self):
        self._check_not_own_settlement('audit-confirm your own settlement')
        is_auditor = (
            self.env.user.has_group('hr_resignation.group_resignation_auditor')
            or self.env.user.has_group('hr_resignation.group_resignation_admin')
            or self.env.user.has_group('base.group_system')
        )
        if not is_auditor:
            raise UserError(_('Only an Auditor or Administrator can audit-confirm a settlement.'))

        for rec in self:
            if rec.state != 'waiting_audit':
                raise UserError(_('Only settlements in Waiting Audit state can be audit-confirmed.'))
            now = fields.Datetime.now()
            is_manual = bool(self.env.context.get('audit_manual_payment'))
            manual_reason = (self.env.context.get('audit_manual_reason') or '').strip()
            rec.write({
                'state': 'waiting_payment',
                'audited_by_id': self.env.user.id,
                'audited_date': now,
                'confirmed_by_id': self.env.user.id,
                'confirmed_date': now,
                'is_manual_payment': is_manual,
                'manual_payment_reason': manual_reason if is_manual else False,
            })

            # Send notification to HR Manager group for payment execution
            manager_group = self.env.ref('hr_resignation.group_resignation_hr_manager', raise_if_not_found=False)
            managers = manager_group.user_ids.filtered(lambda u: u.active) if manager_group else []
            partners = [m.partner_id.id for m in managers if m.partner_id]
            body = f"The settlement for {rec.employee_id.sudo().name} has been AUDITED and submitted for your payment execution."
            if is_manual:
                body += f" [Manual Payment Recommended — Reason: {manual_reason}]"
            rec.message_post(body=body, message_type='notification')
            if partners:
                rec.resignation_id._send_notification(partners, 'Settlement Audited', body)

        return self._show_success_message(_("Settlement audit confirmed and submitted for payment!"))

    def action_open_return_wizard(self):
        """Open the wizard to capture the return reason."""
        self.ensure_one()
        self._check_not_own_settlement('return your own settlement')
        return {
            'name': 'Return Settlement for Revision',
            'type': 'ir.actions.act_window',
            'res_model': 'hr.settlement.return.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_settlement_id': self.id},
        }

    def action_return_to_draft(self, reason):
        """Auditor or HR Manager sends settlement back to draft with a reason."""
        self._check_not_own_settlement('return your own settlement')
        for rec in self:
            if rec.state not in ('waiting_audit', 'waiting_payment'):
                continue
            
            pomd_partner = rec.processed_by_id.partner_id.id if rec.processed_by_id else False
            
            rec.state = 'draft'
            rec.is_processed = False
            rec.processed_by_id = False
            rec.processed_date = False
            rec.audited_by_id = False
            rec.audited_date = False
            rec.confirmed_by_id = False
            rec.confirmed_date = False
            rec.adjustments_approved = False
            rec.adjustments_approved_by_id = False
            rec.adjustments_approved_date = False
            if rec.resignation_id and rec.resignation_id.state in ('settled', 'completed'):
                rec.resignation_id.state = 'cleared'
            
            # Post reason and notify POMD officer
            msg = f"<b>Settlement Returned for Revision</b><br/><b>Reason:</b> {reason}"
            partners = [pomd_partner] if pomd_partner else []
            rec.message_post(body=msg, message_type='notification')
            if partners and rec.resignation_id:
                rec.resignation_id._send_notification(partners, 'Settlement Returned', msg)

    def _build_cbs_resignation_payment_payload(self):
        """Build validated multi-leg JSON payload for POST /api/resignation/payment (2..20 balanced legs)."""
        self.ensure_one()
        if not self.journal_line_ids and self.line_ids.filtered(lambda l: l.line_type != 'summary'):
            self._sync_journal_lines()
        if not self.journal_line_ids:
            raise UserError(_('Cannot post to CBS: No Journal entries exist for this settlement.'))
        if abs(self.journal_balance_diff) >= 0.01:
            raise UserError(_(
                'Cannot post to CBS: Journal entries are out of balance (D - C = %.2f).'
            ) % self.journal_balance_diff)

        sol_id, _is_ifb = self._get_employee_sol_and_ifb()
        emp = self.employee_id
        ref_str = (self.resignation_id.name or '').strip() if self.resignation_id else f'SETTLE-{self.id}'
        emp_id_str = (emp.employee_identification or '').strip() if emp else ''
        default_remark = '-'.join(part for part in (ref_str, sol_id, emp_id_str) if part) or ref_str
        request_ref = self.cbs_request_ref or ref_str

        raw_legs = []
        for jl in self.journal_line_ids.sorted(key=lambda l: (l.sequence, l.id)):
            amt = round(jl.amount or 0.0, 2)
            if amt < 0.01:
                continue
            acc = (jl.account or '').strip()
            if not acc:
                raise UserError(_(
                    "Cannot post to CBS: Journal line '%s' (%s %.2f) is missing an Account number."
                ) % (jl.entry_type or 'Entry', jl.flag, amt))
            cr_dr = (jl.flag or '').strip().upper()
            if cr_dr not in ('D', 'C'):
                raise UserError(_("Invalid Flag '%s' on Journal account %s.") % (jl.flag, acc))
            raw_legs.append({
                'account': acc,
                'crDr': cr_dr,
                'amount': amt,
                'particular': (jl.remark or default_remark)[:120],
            })

        # Finacle endpoint enforces between 2 and 20 legs; merge matching (account, crDr) only when over 20.
        if len(raw_legs) > 20:
            merged = {}
            for leg in raw_legs:
                key = (leg['account'], leg['crDr'])
                if key not in merged:
                    merged[key] = dict(leg)
                else:
                    merged[key]['amount'] = round(merged[key]['amount'] + leg['amount'], 2)
            legs = list(merged.values())
        else:
            legs = raw_legs

        if not (2 <= len(legs) <= 20):
            raise UserError(_(
                'CBS Resignation Payment requires between 2 and 20 legs (prepared %s leg(s)).'
            ) % len(legs))

        deb_sum = round(sum(l['amount'] for l in legs if l['crDr'] == 'D'), 2)
        cred_sum = round(sum(l['amount'] for l in legs if l['crDr'] == 'C'), 2)
        if abs(deb_sum - cred_sum) >= 0.01:
            raise UserError(_(
                'Cannot post to CBS: Prepared legs do not balance (Debit %.2f != Credit %.2f).'
            ) % (deb_sum, cred_sum))

        return {
            'requestRef': request_ref,
            'particular': f'Final Settlement - {default_remark}'[:120],
            'legs': legs,
        }

    def _post_settlement_to_cbs(self, payload):
        """Send multi-leg transaction payload to POST /api/resignation/payment and return parsed response."""
        self.ensure_one()
        try:
            base_url, token = self._get_cbs_api_token('Resignation Payment')
        except Exception as e:
            raise UserError(_('CBS Authentication Failed:\n%s') % str(e))

        post_url = f"{base_url.rstrip('/')}/api/resignation/payment"
        headers = {
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        }

        try:
            resp = requests.post(post_url, json=payload, headers=headers, timeout=(5.0, 30.0))
            if resp.status_code == 401:
                base_url, token = self._get_cbs_api_token('Resignation Payment', force_refresh=True)
                headers['Authorization'] = f'Bearer {token}'
                resp = requests.post(post_url, json=payload, headers=headers, timeout=(5.0, 30.0))
        except requests.exceptions.Timeout:
            raise UserError(_(
                'CBS Payment request timed out while waiting for Finacle response. '
                'Please verify CBS transaction status for %s before retrying.'
            ) % payload.get('requestRef'))
        except requests.exceptions.ConnectionError:
            raise UserError(_('Unable to connect to CBS server at %s.') % post_url)
        except Exception as e:
            raise UserError(_('Failed to send CBS Resignation Payment request:\n%s') % str(e))

        res_data = {}
        try:
            if resp.text:
                res_data = resp.json() or {}
        except Exception:
            res_data = {}

        status_str = str(res_data.get('status') or '').strip().lower()
        msg = (
            res_data.get('message')
            or res_data.get('error')
            or (resp.text[:300] if resp.text else f'HTTP {resp.status_code}')
        )
        tran_id = str(res_data.get('tranId') or '').strip()
        is_success_status = status_str in ('success', 'ok', 'completed')
        is_already_posted_ok = (
            resp.status_code == 409
            and is_success_status
            and bool(tran_id)
        )
        if is_already_posted_ok or (resp.status_code in (200, 201) and 'already posted' in msg.lower() and bool(tran_id)):
            expected_amt = round(sum(l['amount'] for l in payload.get('legs', []) if l.get('crDr') == 'D'), 2)
            resp_amt = res_data.get('totalAmount')
            if resp_amt is not None and expected_amt > 0:
                try:
                    if abs(float(resp_amt) - expected_amt) >= 0.05:
                        raise UserError(_(
                            'CBS Reference Collision (%s, Tran ID: %s):\n'
                            'CBS reports this requestRef was already posted for %s ETB, '
                            'which does not match this settlement total (%s ETB). '
                            'Please verify with CBS before retrying.'
                        ) % (
                            payload.get('requestRef'),
                            tran_id,
                            f"{float(resp_amt):,.2f}",
                            f"{expected_amt:,.2f}",
                        ))
                except (ValueError, TypeError):
                    pass

        is_ok = (
            (resp.status_code in (200, 201) or is_already_posted_ok)
            and status_str not in ('failure', 'failed', 'error')
            and (bool(tran_id) or is_success_status)
        )
        if not is_ok:
            if resp.status_code == 409:
                raise UserError(_(
                    'CBS Payment Conflict (%s, HTTP 409):\n%s\n\n'
                    'If this transaction is awaiting verification in Finacle, complete verification there and click Pay again to sync the Tran ID.'
                ) % (payload.get('requestRef'), msg))
            raise UserError(_('CBS Payment Rejected (%s, HTTP %s):\n%s') % (
                payload.get('requestRef'), resp.status_code, msg
            ))
        return res_data

    def action_approve_adjustments(self):
        """HR Manager / Admin approves manual breakdown additions or adjustments prior to executing payment."""
        self._check_not_own_settlement('approve adjustments on your own settlement')
        is_authorized = (
            self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
            or self.env.user.has_group('hr_resignation.group_resignation_admin')
            or self.env.user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_('Only an HR Manager or Administrator can approve manual settlement adjustments.'))

        now = fields.Datetime.now()
        for rec in self:
            if rec.state != 'waiting_payment':
                raise UserError(_('Manual adjustments can only be approved while the settlement is in Waiting Payment state.'))
            rec.write({
                'adjustments_approved': True,
                'adjustments_approved_by_id': self.env.user.id,
                'adjustments_approved_date': now,
            })
            rec.message_post(
                body=f"<b>Manual Settlement Adjustments Approved</b> by <b>{self.env.user.name}</b>. Payment is now unlocked.",
                message_type='notification',
            )
        return self._show_success_message(_('Manual settlement adjustments approved! You can now execute Pay.'))

    def action_mark_paid(self):
        """HR Manager / Authorized Officer checks all details, posts Journal to CBS, and marks Paid."""
        self._check_not_own_settlement('execute payment for your own settlement')
        is_authorized = (
            self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
            or self.env.user.has_group('hr_resignation.group_resignation_admin')
            or self.env.user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_('Only an HR Manager or Administrator can execute the payment (segregation of duties from POMD maker).'))

        zero_posting_recs = []
        synced_already_posted_recs = []
        liability_due_recs = []
        for rec in self:
            if rec.state != 'waiting_payment':
                raise UserError(_('Only settlements in Waiting Payment state can be paid.'))
            if rec.needs_adjustment_approval:
                raise UserError(_(
                    'Manual Adjustments Approval Required:\n\n'
                    'One or more items in Settlement Breakdown were manually added or adjusted. '
                    'Please review them under the "Settlement Breakdown" tab and click "Approve Changes" first before clicking Pay.'
                ))

            now = fields.Datetime.now()
            tran_note = ''
            if rec.cbs_payment_status == 'posted' and rec.cbs_tran_id:
                tran_note = f"<br/><b>CBS Tran ID:</b> {rec.cbs_tran_id} (Already Posted)"
            else:
                if not rec.journal_line_ids and rec.line_ids.filtered(lambda l: l.line_type != 'summary'):
                    rec._sync_journal_lines()
                if not rec.journal_line_ids and abs(rec.journal_total_debit or 0.0) < 0.01 and abs(rec.journal_total_credit or 0.0) < 0.01:
                    zero_posting_recs.append(rec)
                    if (rec.journal_unpaid_od or 0.0) >= 0.01 or (rec.outstanding_debt_deduction or 0.0) >= 0.01:
                        tran_note = (
                            "<br/><b>CBS Posting:</b> No payable settlement entitlements (0.00 ETB); "
                            "unpaid OD/debt remains active in CBS for direct, PF, or guarantor recovery."
                        )
                    else:
                        tran_note = "<br/><b>CBS Posting:</b> No payable settlement entitlements (0.00 ETB); no CBS transaction required."
                else:
                    payload = rec._build_cbs_resignation_payment_payload()
                    res_data = rec._post_settlement_to_cbs(payload)
                    tran_id = str(res_data.get('tranId') or '').strip()
                    tran_date = str(res_data.get('tranDate') or '').strip()
                    posted_amt = float(res_data.get('totalAmount') or rec.journal_total_debit or 0.0)
                    leg_cnt = int(res_data.get('legCount') or len(payload.get('legs', [])))
                    resp_msg = str(res_data.get('message') or 'Posted successfully')
                    if 'already posted' in resp_msg.lower():
                        synced_already_posted_recs.append(rec)
                    rec.write({
                        'cbs_payment_status': 'posted',
                        'cbs_request_ref': str(res_data.get('requestRef') or payload.get('requestRef') or ''),
                        'cbs_tran_id': tran_id,
                        'cbs_tran_date': tran_date,
                        'cbs_posted_amount': posted_amt,
                        'cbs_leg_count': leg_cnt,
                        'cbs_payment_response': resp_msg,
                        'cbs_posted_by_id': self.env.user.id,
                        'cbs_posted_date': now,
                    })
                    tran_note = (
                        f"<br/><b>CBS Tran ID:</b> {tran_id or 'N/A'}"
                        f" | <b>Date:</b> {tran_date or 'N/A'}"
                        f" | <b>Legs:</b> {leg_cnt}"
                    )

            has_emp_liability = not rec.liability_subsequent_settled and (rec.employee_liability_remaining or 0.0) >= 0.01
            if has_emp_liability:
                rec.state = 'liability_due'
                liability_due_recs.append(rec)
            else:
                rec._finalize_guaranteed_loan_after_payment()
                rec.write({
                    'state': 'paid',
                    'paid_by_id': self.env.user.id,
                    'paid_date': now,
                })
            if rec.resignation_id and rec.resignation_id.state in (
                'approved', 'handover_completed', 'release_date_set',
                'clearance_in_progress', 'cleared', 'completed',
            ):
                rec.resignation_id.state = 'settled'

            # Flush & commit immediately once CBS confirms posting so post-commit UI/chatter work cannot roll back a paid CBS transaction
            if (
                not self.env.context.get('skip_cbs_commit')
                and not tools.config.get('test_enable')
                and not getattr(threading.current_thread(), 'testing', False)
                and not getattr(self.env.registry, '_init', False)
            ):
                self.env.cr.commit()

            loan_summary = ""
            if has_emp_liability:
                loan_summary = (
                    f"<br/><b>Employee Liability Due:</b> <b>{rec.employee_liability_remaining:,.2f} ETB</b> "
                    f"receivable from employee (Notice Liability / deductions exceed entitlements; <b>0.00 ETB</b> paid to Salary A/C)."
                )
            elif rec.od_recovery_status == 'partial':
                loan_summary = (
                    f"<br/><b>OD Recovery:</b> Partial — Offset <b>{rec.journal_posted_od:,.2f} ETB</b> to OD A/C "
                    f"(<b>{rec.cbs_od_account or 'N/A'}</b>); <b>{rec.journal_unpaid_od:,.2f} ETB</b> remains unpaid."
                )
            elif rec.od_recovery_status == 'full':
                loan_summary = (
                    f"<br/><b>OD Recovery:</b> Fully Settled (<b>{rec.journal_posted_od:,.2f} ETB</b> to OD A/C); "
                    f"Net to Salary A/C: <b>{rec.journal_posted_salary:,.2f} ETB</b>."
                )
            else:
                loan_summary = f"<br/><b>Net to Salary A/C:</b> <b>{rec.journal_posted_salary:,.2f} ETB</b>."
            action_verb = "Employee liability / notice penalty recorded" if has_emp_liability else "Settlement payment executed"
            try:
                rec.message_post(
                    body=f"{action_verb} by <b>{self.env.user.name}</b>.{tran_note}{loan_summary}",
                    message_type='notification',
                )
            except Exception as exc:
                _logger.warning("Post-payment chatter notification failed for settlement %s: %s", rec.id, exc)

        if liability_due_recs:
            due_total = sum(r.employee_liability_remaining or 0.0 for r in liability_due_recs)
            return self._show_success_message(_(
                "Recorded in CBS (%s ETB Employee Liability Due). Employee owes the Bank — Certificate of Release stays locked until repayment is confirmed."
            ) % f"{due_total:,.2f}")
        if zero_posting_recs:
            unpaid_list = [r.journal_unpaid_od for r in zero_posting_recs if (r.journal_unpaid_od or 0.0) >= 0.01]
            if unpaid_list:
                return self._show_success_message(_(
                    "Settlement confirmed (0.00 ETB payable). Unpaid OD loan remains open — verify in CBS once cleared to unlock Certificate of Release."
                ))
            return self._show_success_message(_("Settlement confirmed with 0.00 ETB payable entitlements."))
        if synced_already_posted_recs:
            tran_refs = ', '.join(r.cbs_tran_id for r in synced_already_posted_recs if r.cbs_tran_id)
            return self._show_success_message(_(
                "CBS transaction was already posted (%s). Odoo settlement synced and marked Paid!"
            ) % (tran_refs or 'Ref confirmed'))
        return self._show_success_message(_("Settlement payment successfully posted to CBS and marked Paid!"))

    @api.model
    def _fetch_live_od_debt_safe(self, employee):
        """Best-effort live CBS OD debt check (returns positive ETB debt if negative balance exists, else 0.0)."""
        if not employee:
            return 0.0
        emp = employee.sudo()
        cbs_user_id = getattr(emp, 'employee_identification', False) or getattr(emp, 'identification_id', False)
        if not cbs_user_id:
            return 0.0
        try:
            base_url, token = self._get_cbs_api_token('Accounts')
            fetch_url = f"{base_url.rstrip('/')}/api/cbs/employee-accounts/{str(cbs_user_id).strip()}"
            headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
            resp = requests.get(fetch_url, headers=headers, timeout=(0.5, 1.2))
            if resp.status_code == 200:
                data = resp.json() or {}
                od_data = data.get('od_account') or {}
                if isinstance(od_data, dict) and od_data.get('status') != 'not_assigned':
                    bal = od_data.get('CLR_BAL_AMT')
                    if bal is not None and float(bal) < -0.005:
                        return round(abs(float(bal)), 2)
        except Exception as e:
            _logger.debug("Live CBS OD pre-check skipped (%s): %s", cbs_user_id, e)
        return 0.0

    def action_verify_cbs_od_clearance(self):
        """Re-check employee's live OD balance in CBS; unlock Certificate of Release only once remaining balance is 0."""
        self._check_not_own_settlement('verify OD clearance on your own settlement')
        user = self.env.user
        is_authorized = (
            user.has_group('hr_resignation.group_resignation_hr_manager')
            or user.has_group('hr_resignation.group_pomd_officer')
            or user.has_group('hr_resignation.group_resignation_auditor')
            or user.has_group('hr_resignation.group_resignation_admin')
            or user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_('Only HR, POMD, Auditor, or Administrator can verify CBS OD clearance.'))

        still_unpaid_msgs = []
        cleared_count = 0
        for rec in self:
            emp = rec.employee_id.sudo()
            cbs_user_id = (
                getattr(emp, 'employee_identification', False)
                or getattr(emp, 'identification_id', False)
            )
            if not cbs_user_id:
                raise UserError(_('Employee CBS Identification is missing; cannot verify live OD balance in CBS.'))

            try:
                base_url, token = rec._get_cbs_api_token('Accounts')
                fetch_url = f"{base_url.rstrip('/')}/api/cbs/employee-accounts/{str(cbs_user_id).strip()}"
                headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
                resp = requests.get(fetch_url, headers=headers, timeout=(5.0, 15.0))
                if resp.status_code == 401:
                    base_url, token = rec._get_cbs_api_token('Accounts', force_refresh=True)
                    headers['Authorization'] = f'Bearer {token}'
                    resp = requests.get(fetch_url, headers=headers, timeout=(5.0, 15.0))
                resp.raise_for_status()
                data = resp.json() or {}
            except Exception as e:
                raise UserError(_('Unable to verify live CBS OD balance:\n%s') % str(e))

            od_data = data.get('od_account') or {}
            bal_od = 0.0
            if isinstance(od_data, dict) and od_data.get('status') != 'not_assigned':
                if od_data.get('ACCOUNT_NUMBER'):
                    rec.cbs_od_account = str(od_data.get('ACCOUNT_NUMBER')).strip()
                if od_data.get('CLR_BAL_AMT') is not None:
                    try:
                        bal_od = float(od_data.get('CLR_BAL_AMT'))
                    except (ValueError, TypeError):
                        bal_od = 0.0

            now = fields.Datetime.now()
            remaining_cbs = round(abs(bal_od), 2) if bal_od < -0.005 else 0.0
            if remaining_cbs < 0.01:
                cleared_count += 1
                rec.write({
                    'od_subsequent_covered': True,
                    'od_verified_live_balance': bal_od,
                    'od_clearance_verified_by_id': user.id,
                    'od_clearance_verified_date': now,
                    'od_clearance_notes': f'Verified in CBS: OD balance cleared ({bal_od:,.2f} ETB)',
                })
                msg = (
                    f"<b>OD Loan Fully Covered (Verified in CBS)</b><br/>"
                    f"OD A/C: <b>{rec.cbs_od_account or 'N/A'}</b> | "
                    f"Posted via Settlement: <b>{rec.journal_posted_od:,.2f} ETB</b> | "
                    f"Live CBS Remaining Balance: <b>0.00 ETB</b>.<br/>"
                    f"Certificate of Release is now unlocked."
                )
                rec.message_post(body=msg, message_type='notification')
                if rec.resignation_id:
                    rec.resignation_id.message_post(body=msg, message_type='notification')
            else:
                rec.write({
                    'od_subsequent_covered': False,
                    'od_verified_live_balance': bal_od,
                    'od_clearance_verified_by_id': user.id,
                    'od_clearance_verified_date': now,
                    'od_clearance_notes': f'Still unpaid in CBS: {remaining_cbs:,.2f} ETB',
                })
                msg = (
                    f"<b>CBS OD Check — Balance Still Unpaid</b><br/>"
                    f"OD A/C: <b>{rec.cbs_od_account or 'N/A'}</b> | "
                    f"Initial OD: <b>{rec.journal_initial_od:,.2f} ETB</b> | "
                    f"Posted via Settlement: <b>{rec.journal_posted_od:,.2f} ETB</b> | "
                    f"Remaining Unpaid in CBS: <b>{remaining_cbs:,.2f} ETB</b>.<br/>"
                    f"Certificate of Release remains locked until the remaining balance is covered."
                )
                rec.message_post(body=msg, message_type='notification')
                still_unpaid_msgs.append(
                    f"{rec.employee_id.name}: Posted {rec.journal_posted_od:,.2f} ETB, Remaining in CBS {remaining_cbs:,.2f} ETB"
                )

        if still_unpaid_msgs:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('OD Loan Still Unpaid in CBS'),
                    'message': '; '.join(still_unpaid_msgs) + '. Certificate of Release stays locked.',
                    'type': 'warning',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
                },
            }
        return self._show_success_message(
            _('CBS confirmed OD balance is cleared (0.00 ETB). Certificate of Release is now unlocked!')
        )

    def _finalize_guaranteed_loan_after_payment(self):
        """Mark covered borrower guarantees paid when fully settled, or keep remaining unpaid balance."""
        for rec in self:
            if (rec.debt_guaranteed_loan or 0.0) <= 0.0:
                continue
            guar_total = round(sum(
                (l.amount or 0.0) for l in rec.line_ids
                if l.line_type == 'deduction' and rec._is_guaranteed_loan_deduction_name(l.name)
            ), 2) or round(rec.debt_guaranteed_loan or 0.0, 2)
            guar_posted = round(sum(
                (l.amount or 0.0) for l in rec.journal_line_ids
                if l.flag == 'C' and rec._is_guaranteed_loan_deduction_name(l.entry_type)
            ), 2)
            if guar_posted + 0.01 >= guar_total:
                rec._mark_covered_borrower_guarantees_paid()
                rec.write({
                    'debt_guaranteed_loan': 0.0,
                    'debt_guaranteed_notes': False,
                })
            else:
                rec.write({
                    'debt_guaranteed_loan': round(max(0.0, guar_total - guar_posted), 2),
                })

    def _mark_covered_borrower_guarantees_paid(self):
        """When a guarantor settles transferred guarantee debt in full, mark any 100%-covered
        separated borrower's settlement as covered so remaining balances drop to 0.00."""
        if 'resl.loan.guarantee' not in self.env:
            return
        Resignation = self.env['hr.resignation']
        now = fields.Datetime.now()
        for rec in self:
            emp = rec.employee_id
            if not emp:
                continue
            guaranteed_lines = self.env['resl.loan.guarantee'].sudo().search([
                ('guarantor_id', '=', emp.id),
                ('state', 'in', ['accepted', 'separated']),
                ('replaced_by_id', '=', False),
            ])
            for g_line in guaranteed_lines:
                if getattr(g_line, 'del_flag', False):
                    continue
                if g_line.replacement_line_ids.filtered(lambda rl: rl.state == 'accepted' and not getattr(rl, 'del_flag', False)):
                    continue
                loan = g_line.loan_id
                if not loan or getattr(loan, 'status', False) == 'rejected' or getattr(loan, 'del_flag', False):
                    continue
                b_emp = loan.employee_id.with_context(active_test=False).sudo() if loan.employee_id else False
                if not b_emp or b_emp.id == emp.id or not Resignation._is_borrower_separated(b_emp):
                    continue
                live_guarantors = loan.guarantor_line_ids.filtered(
                    lambda l: l.guarantor_id
                    and l.state in ('accepted', 'separated')
                    and not l.replaced_by_id
                    and not getattr(l, 'del_flag', False)
                )
                unseparated = live_guarantors.filtered(
                    lambda l: l.guarantor_id.id == emp.id or not Resignation._is_employee_separated(l.guarantor_id)
                )
                if len(unseparated) > 1:
                    continue
                b_res = Resignation.sudo().search([
                    ('employee_id', '=', b_emp.id),
                    ('deleted_date', '=', False),
                    ('state', 'in', _APPROVED_RESIGNATION_STATES),
                ], order='id desc', limit=1)
                if b_res and b_res.settlement_id:
                    bs = b_res.settlement_id.sudo()
                    b_vals = {
                        'od_subsequent_covered': True,
                        'od_verified_live_balance': 0.0,
                        'od_clearance_verified_by_id': self.env.user.id,
                        'od_clearance_verified_date': now,
                        'od_clearance_notes': f"Covered via guarantor {emp.name} settlement",
                        'liability_subsequent_settled': True,
                        'liability_settled_by_id': self.env.user.id,
                        'liability_settled_date': now,
                        'liability_settlement_notes': f"Covered via guarantor {emp.name} settlement",
                    }
                    if bs.state == 'liability_due':
                        b_vals['state'] = 'paid'
                        b_vals['paid_by_id'] = bs.paid_by_id.id or self.env.user.id
                        b_vals['paid_date'] = bs.paid_date or now
                    bs.write(b_vals)

    def action_confirm_liability_settled(self):
        """Confirm employee repaid Notice Liability / Staff Revolving shortfall owed to the Bank."""
        self._check_not_own_settlement('confirm liability repayment on your own settlement')
        user = self.env.user
        is_authorized = (
            user.has_group('hr_resignation.group_resignation_hr_manager')
            or user.has_group('hr_resignation.group_pomd_officer')
            or user.has_group('hr_resignation.group_resignation_auditor')
            or user.has_group('hr_resignation.group_resignation_admin')
            or user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_('Only HR Manager, POMD Officer, Auditor, or Administrator can confirm employee liability repayment.'))

        now = fields.Datetime.now()
        for rec in self:
            settled_amt = rec.employee_liability_remaining or rec.journal_staff_receivable or 0.0
            vals = {
                'liability_subsequent_settled': True,
                'liability_settled_by_id': user.id,
                'liability_settled_date': now,
                'liability_settlement_notes': f'Employee liability of {settled_amt:,.2f} ETB confirmed settled by {user.name}',
            }
            if rec.state == 'liability_due':
                vals['state'] = 'paid'
                if not rec.paid_by_id:
                    vals['paid_by_id'] = user.id
                    vals['paid_date'] = now
            rec.write(vals)
            msg = (
                f"<b>Employee Liability Confirmed Settled</b><br/>"
                f"Confirmed Amount: <b>{settled_amt:,.2f} ETB</b> by <b>{user.name}</b>."
            )
            rec.message_post(body=msg, message_type='notification')
            if rec.resignation_id:
                rec.resignation_id.message_post(body=msg, message_type='notification')
        return self._show_success_message(_('Employee liability confirmed as settled.'))

    def action_print_settlement_statement(self):
        """Print the Settlement Statement PDF only after the settlement is Paid."""
        self.ensure_one()
        if self.state != 'paid':
            raise UserError(_('Settlement Statement can only be printed after the settlement is Paid.'))
        return self.env.ref('hr_resignation.action_report_settlement_statement').report_action(self)
