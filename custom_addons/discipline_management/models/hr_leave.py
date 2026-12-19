# -*- coding: utf-8 -*-
from odoo import models, api, fields


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    def _recheck_discipline_cases_for_leave(self):
        """Re-evaluate attendance cases and extend disciplinary/appeal deadlines for validated leaves."""
        AttCase = self.env['discipline.attendance.case'].sudo()
        DiscCase = self.env.get('discipline.case')
        Appeal = self.env.get('discipline.appeal')
        for leave in self:
            if not leave.employee_id or not leave.date_from or not leave.date_to:
                continue
            l_start = leave.date_from.date() if hasattr(leave.date_from, 'date') else leave.date_from
            l_end = leave.date_to.date() if hasattr(leave.date_to, 'date') else leave.date_to
            cases = AttCase.search([
                ('employee_id', '=', leave.employee_id.id),
                ('state', 'in', ['draft', 'coach_review', 'director_review', 'pomd_review']),
                ('date_from', '<=', l_end),
                ('date_to', '>=', l_start),
            ])
            for case in cases:
                try:
                    case.action_recheck_leave_coverage(silent=True)
                except Exception:
                    pass

            if leave.state == 'validate':
                if DiscCase is not None:
                    open_cases = DiscCase.sudo().search([
                        ('employee_id', '=', leave.employee_id.id),
                        ('state', 'in', ['enforced', 'appealed']),
                    ])
                    if open_cases:
                        open_cases._compute_appeal_deadline()
                if Appeal is not None:
                    open_appeals = Appeal.sudo().search([
                        ('employee_id', '=', leave.employee_id.id),
                        ('state', '=', 'decided'),
                        ('acceptance_state', '=', 'pending'),
                    ])
                    if open_appeals:
                        open_appeals._compute_appeal_window_deadline()

    def action_validate(self):
        """When a Time Off / Leave request is officially approved (validated),
        automatically re-evaluate attendance cases and extend appeal deadlines."""
        res = super().action_validate()
        self._recheck_discipline_cases_for_leave()
        return res

    def write(self, vals):
        res = super().write(vals)
        if vals.get('state') in ('validate', 'validate1') or vals.get('leave_request_status') == 'approved':
            self._recheck_discipline_cases_for_leave()
        return res
