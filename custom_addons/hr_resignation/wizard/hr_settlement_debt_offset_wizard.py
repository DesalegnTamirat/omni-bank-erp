# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class HrSettlementDebtOffsetWizard(models.TransientModel):
    _name = 'hr.settlement.debt.offset.wizard'
    _description = 'Initiate Settlement for Debt Offsetting Wizard'

    resignation_id = fields.Many2one(
        'hr.resignation',
        string='Resignation Request',
        required=True,
        readonly=True,
        ondelete='cascade'
    )
    employee_id = fields.Many2one(
        'hr.employee',
        related='resignation_id.employee_id',
        string='Employee',
        readonly=True
    )
    pending_liability_info = fields.Html(
        string='Clearance & Liability Summary',
        compute='_compute_pending_liability_info',
        readonly=True
    )
    justification = fields.Text(
        string='Mandatory Justification / Reason',
        required=True,
        help='Explain why this settlement is being processed before clearance completion (e.g. employee departed with unpaid loan, advance, or unreturned asset).'
    )

    @api.depends('resignation_id')
    def _compute_pending_liability_info(self):
        for rec in self:
            if not rec.resignation_id:
                rec.pending_liability_info = False
                continue

            lines = rec.resignation_id.clearance_line_ids
            unresolved = lines.filtered(lambda l: l.state not in ('cleared',))
            
            html_parts = [
                '<div style="font-size: 13px; line-height: 1.5;">',
                '<p><b>Notice:</b> You are initiating settlement calculation before handover/clearance completion. '
                'Terminal entitlements (Salary, Leave Pay, Allowances, Severance) will be computed and balanced '
                'against outstanding liabilities and staff loans.</p>'
            ]

            if unresolved:
                html_parts.append('<div style="margin-top: 8px; padding: 8px; background-color: #fff3cd; border: 1px solid #ffeeba; border-radius: 4px;">')
                html_parts.append('<b>Pending / Unresolved Clearance Departments:</b><ul style="margin: 4px 0 0 16px; padding: 0;">')
                for l in unresolved:
                    dept_name = l.work_unit_id.name if l.work_unit_id else _('General Task')
                    reason = f" - {l.notes}" if l.notes else ""
                    html_parts.append(f'<li><b>{dept_name}</b> ({l.state.capitalize()}){reason}</li>')
                html_parts.append('</ul></div>')
            elif rec.resignation_id.state in ('approved', 'release_date_set'):
                html_parts.append('<div style="margin-top: 8px; padding: 8px; background-color: #e2e3e5; border: 1px solid #d6d8db; border-radius: 4px;">')
                html_parts.append('<b>Stage:</b> Resignation is approved. Settlement is being initiated <b>before handover completion</b> to offset liabilities.')
                html_parts.append('</div>')

            html_parts.append('</div>')
            rec.pending_liability_info = ''.join(html_parts)

    def action_confirm_debt_offset(self):
        self.ensure_one()
        is_pomd = self.env.user.has_group('hr_resignation.group_pomd_officer')
        is_admin = self.env.user.has_group('base.group_system') or self.env.user.has_group('hr_resignation.group_resignation_admin')
        if not (is_pomd or is_admin):
            raise UserError(_('Only POMD is authorized to initiate settlement for debt offsetting.'))
        if not self.justification or len(self.justification.strip()) < 5:
            raise ValidationError(_('Please provide a valid justification of at least 5 characters.'))

        return self.resignation_id.action_process_settlement_for_debt_offsetting(self.justification.strip())
