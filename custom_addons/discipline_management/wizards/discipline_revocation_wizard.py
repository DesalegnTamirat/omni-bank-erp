# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError


class DisciplineRevocationWizard(models.TransientModel):
    _name = 'discipline.revocation.wizard'
    _description = 'Disciplinary Case Formal Revocation Wizard'

    case_id = fields.Many2one('discipline.case', string='Case to Revoke', required=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', related='case_id.employee_id', readonly=True)
    
    # Mandatory Justification Requirement
    revocation_reason = fields.Text(string='Formal Revocation Justification & Legal Basis', required=True)
    approval_notes = fields.Text(string='Senior Management Approval Details', required=True)

    def action_confirm_revocation(self):
        """to: Revoke case with mandatory justification preserving original record."""
        self.ensure_one()
        case = self.case_id
        # Revocation Authority Check
        if not case._can_user_revoke_case():
            raise UserError(_('Revocation Authority Violation: Only CPCO, POMD / Committee Secretary, or HR Administrators can revoke disciplinary cases.'))
        if case.is_exonerated_case or case.punishment_type == 'exonerate' or case.appeal_outcome_type == 'exonerated':
            raise UserError(_('Invalid Action: Case "%s" has already been fully exonerated on appeal. An exonerated case has no active penalties and cannot be revoked.') % case.name)
        if not self.revocation_reason:
            raise UserError(_('Formal revocation justification is mandatory.'))

        today = fields.Date.context_today(self)

        # Mark case as revoked without deleting
        case.sudo().with_context(force_write=True).write({
            'state': 'revoked',
            'is_revoked': True,
            'revocation_reason': self.revocation_reason,
            'revoked_by_id': self.env.user.id,
            'revocation_date': today,
        })

        # Sync any active/pending suspensions linked to the revoked case before restoring employee status
        case.sudo()._sync_linked_suspensions('exonerate')

        # Revert employee disciplinary status
        emp = case.sudo().employee_id
        if emp:
            has_other_active_suspension = bool(self.env['discipline.suspension'].sudo().search_count([
                ('employee_id', '=', emp.id),
                ('state', 'in', ('active', 'extended')),
            ]))
            emp_vals = {
                'active_disciplinary_action': False,
                'disciplinary_warning_count': max(0, emp.disciplinary_warning_count - 1),
            }
            if not has_other_active_suspension:
                emp_vals.update({
                    'is_suspended': False,
                    'suspension_type': False,
                })
            if not emp.active:
                emp_vals['active'] = True
                if 'departure_reason_id' in emp._fields:
                    emp_vals['departure_reason_id'] = False
                if 'departure_date' in emp._fields:
                    emp_vals['departure_date'] = False
                if 'departure_description' in emp._fields:
                    emp_vals['departure_description'] = False
            emp.sudo().with_context(no_leave_resource_calendar_update=True, active_test=False).write(emp_vals)
            if emp.user_id and not emp.user_id.active and not has_other_active_suspension:
                emp.user_id.sudo().with_context(active_test=False).write({'active': True})
            if 'hr.version' in self.env and not has_other_active_suspension:
                versions = self.env['hr.version'].sudo().with_context(active_test=False).search([('employee_id', '=', emp.id)])
                if versions:
                    versions.write({'active': True})

        # Cancel unpaid payroll penalties; for already-deducted penalties, issue a normal next-month refund
        PayrollPenalty = self.env['discipline.payroll.penalty'].sudo()
        all_pens = case.sudo().payroll_penalty_ids
        unpaid_pens = all_pens.filtered(lambda p: p.transaction_type == 'deduction' and p.state in ('pending', 'transferred'))
        if unpaid_pens:
            unpaid_pens.write({'state': 'cancelled'})

        deducted_pens = all_pens.filtered(lambda p: p.transaction_type == 'deduction' and p.state == 'deducted')
        existing_refunds = all_pens.filtered(lambda p: p.transaction_type == 'refund' and p.state != 'cancelled')
        refund_created = False
        if deducted_pens and not existing_refunds:
            total_refund = sum(deducted_pens.mapped('calculated_amount'))
            if total_refund > 0:
                next_month_str = str((today.month % 12) + 1)
                PayrollPenalty.create({
                    'case_id': case.id,
                    'employee_id': case.employee_id.id,
                    'transaction_type': 'refund',
                    'penalty_type': 'reimbursement',
                    'refund_amount': total_refund,
                    'payroll_month': next_month_str,
                    'effective_date': today,
                    'state': 'pending',
                    'is_appeal_held': False,
                    'notes': _('Full reimbursement for revoked Case %s (originally deducted prior to revocation).') % case.name,
                })
                refund_created = True

        if refund_created or existing_refunds:
            case.with_context(force_write=True).write({'deduction_status': 'refund_scheduled'})
        elif unpaid_pens:
            case.with_context(force_write=True).write({'deduction_status': 'cancelled'})

        # Post immutable audit log in chatter
        case.message_post(
            body=_('CASE REVOKED by %s on %s.\nJustification: %s\nApproval Details: %s') % (
                self.env.user.name, today, self.revocation_reason, self.approval_notes
            )
        )
        return {'type': 'ir.actions.act_window_close'}
