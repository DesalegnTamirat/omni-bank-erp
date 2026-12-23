# -*- coding: utf-8 -*-
"""A boss or coach decides whether a rejected invitation needs a replacement."""

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from ..models.eds_action_notification import (
    clear_action_activities, notify_action, role_users,
)
from ..models.eds_employee_projection import safe_employee_web_read


class EdsEnrollmentReplacementWizard(models.TransientModel):
    _name = 'eds.enrollment.replacement.wizard'
    _description = 'Manager Training Replacement Decision'

    def web_read(self, specification):
        return safe_employee_web_read(
            self, specification, super().web_read,
            ('replacement_employee_id',))

    enrollment_id = fields.Many2one('eds.enrollment', required=True, readonly=True)
    decision = fields.Selection([
        ('replace', 'Choose a replacement'),
        ('none', 'No replacement'),
    ], required=True, default='replace')
    replacement_employee_id = fields.Many2one(
        'hr.employee', string='Replacement Employee')
    allowed_replacement_employee_ids = fields.Many2many(
        'hr.employee', compute='_compute_allowed_replacement_employee_ids')
    decision_note = fields.Text(string='Manager Note')

    @api.depends('enrollment_id')
    @api.depends_context('uid')
    def _compute_allowed_replacement_employee_ids(self):
        Employee = self.env['hr.employee'].sudo()
        for wizard in self:
            source = wizard.enrollment_id
            if source:
                source.check_access('read')
            enrollment = source.sudo()
            if not enrollment:
                wizard.allowed_replacement_employee_ids = Employee.browse()
                continue
            active_selected = enrollment.session_id.enrollment_ids.filtered(
                lambda e: e.state in ('enrolled', 'invited', 'waitlisted')
            ).mapped('employee_id').ids
            excluded_ids = list(set(active_selected + [enrollment.employee_id.id]))
            company_id = enrollment.session_id.company_id.id
            domain = [
                ('active', '=', True),
                ('id', 'not in', excluded_ids),
            ]
            if company_id:
                domain.append(('company_id', 'in', [company_id, False]))
            is_officer = bool(
                self.env.user.has_group('employee_development_system.group_eds_officer')
                or self.env.user.has_group('employee_development_system.group_eds_manager')
                or self.env.user.has_group('employee_development_system.group_eds_admin')
                or self.env.user.has_group('base.group_system')
                or self.env.su
                or self.env.is_superuser()
            )
            if not is_officer:
                user_emp_children = self.env.user.employee_ids.child_ids.ids if self.env.user.employee_ids else []
                user_emp_ids = self.env.user.employee_ids.ids if self.env.user.employee_ids else []
                domain += ['|', '|', '|', '|',
                    ('parent_id.user_id', '=', self.env.uid),
                    ('coach_id.user_id', '=', self.env.uid),
                    ('parent_id', 'in', user_emp_ids),
                    ('coach_id', 'in', user_emp_ids),
                    ('id', 'in', user_emp_children)
                ]
            wizard.allowed_replacement_employee_ids = Employee.search(domain)

    def _check_manager(self, enrollment):
        enrollment.check_access('read')
        employee = enrollment.employee_id.sudo()
        if employee.user_id and self.env.uid == employee.user_id.id:
            raise UserError(_(
                'You cannot choose a replacement for your own declined invitation. '
                'Your immediate supervisor or manager must decide on a replacement.'))
        is_officer = bool(
            self.env.user.has_group('employee_development_system.group_eds_officer')
            or self.env.user.has_group('employee_development_system.group_eds_manager')
            or self.env.user.has_group('employee_development_system.group_eds_admin')
            or self.env.su
            or self.env.is_superuser()
        )
        if is_officer:
            return
        decision_user = employee.parent_id.user_id or employee.coach_id.user_id
        user_emp_children = self.env.user.employee_ids.child_ids.ids if self.env.user.employee_ids else []
        user_emp_ids = self.env.user.employee_ids.ids if self.env.user.employee_ids else []
        is_boss = bool(
            (employee.parent_id.user_id and self.env.uid == employee.parent_id.user_id.id)
            or (employee.coach_id.user_id and self.env.uid == employee.coach_id.user_id.id)
            or (decision_user and self.env.uid == decision_user.id)
            or (employee.id in user_emp_children)
            or (employee.parent_id and employee.parent_id.id in user_emp_ids)
            or (employee.coach_id and employee.coach_id.id in user_emp_ids)
            or (employee.department_id.manager_id and employee.department_id.manager_id.user_id.id == self.env.uid)
        )
        if not is_boss:
            raise UserError(_(
                'Only this employee’s boss can decide on a replacement '
                '(or the coach when no boss account exists).'))

    def _validate_replacement(self, enrollment):
        replacement = self.replacement_employee_id.sudo()
        original = enrollment.employee_id.sudo()
        session = enrollment.session_id.sudo()
        if not replacement or not replacement.active or replacement == original:
            raise UserError(_('Choose a different active employee from your team.'))
        if replacement.company_id != session.company_id:
            raise UserError(_('The replacement must belong to the session company.'))
        is_officer = bool(
            self.env.user.has_group('employee_development_system.group_eds_officer')
            or self.env.user.has_group('employee_development_system.group_eds_manager')
            or self.env.user.has_group('employee_development_system.group_eds_admin')
            or self.env.user.has_group('base.group_system')
            or self.env.su
            or self.env.is_superuser()
        )
        if not is_officer and replacement not in self.allowed_replacement_employee_ids:
            raise UserError(_('The replacement must belong to your own team.'))
        user = replacement.user_id
        if not user or not user.active or user.share or not user.partner_id:
            raise UserError(_(
                'The replacement needs an active internal user account to receive an invitation.'))
        if self.env['eds.enrollment'].sudo().search_count([
                ('session_id', '=', session.id),
                ('employee_id', '=', replacement.id),
                ('state', 'in', ('enrolled', 'invited', 'waitlisted'))]):
            raise UserError(_(
                'This employee is already enrolled or invited for this session.'))
        if self.env['eds.nomination'].sudo().search_count([
                ('session_id', '=', session.id),
                ('employee_id', '=', replacement.id),
                ('state', 'not in', ('cancelled', 'rejected', 'withdrawn', 'declined', 'expired'))]):
            raise UserError(_('This employee already has a nomination for the session.'))
        return replacement

    def action_submit(self):
        self.ensure_one()
        enrollment = self.enrollment_id
        self._check_manager(enrollment)
        # Prevent two managers from replacing the same rejected seat at once.
        self.env.cr.execute(
            'SELECT id FROM eds_enrollment WHERE id = %s FOR UPDATE', (enrollment.id,))
        enrollment.invalidate_recordset()
        if (enrollment.state not in ('declined', 'expired')
                or enrollment.manager_replacement_decision not in (False, 'pending')):
            raise UserError(_('This rejected or expired invitation already has a manager decision.'))
        if self.decision not in ('replace', 'none'):
            raise UserError(_('Choose a replacement or No replacement.'))
        if self.decision == 'none' and self.replacement_employee_id:
            raise UserError(_('Clear the replacement employee when choosing No replacement.'))
        if self.decision == 'none' and not (self.decision_note or '').strip():
            raise UserError(_('Explain why no replacement is needed.'))

        now = fields.Datetime.now()
        session = enrollment.session_id.sudo()
        if self.decision == 'replace':
            replacement = self._validate_replacement(enrollment)
            existing_replacement = self.env['eds.enrollment'].sudo().search([
                ('session_id', '=', session.id),
                ('employee_id', '=', replacement.id),
            ], limit=1)
            if existing_replacement:
                existing_replacement.with_context(eds_manual_roster=True).write({
                    'state': 'replacement',
                    'selected': True,
                    'replaces_enrollment_id': enrollment.id,
                    'source_summary': _('Manager replacement for %s') % (
                        enrollment.employee_id.sudo().name),
                })
                new_enrollment = existing_replacement
            else:
                new_enrollment = self.env['eds.enrollment'].sudo().with_context(
                    eds_manual_roster=True).create({
                        'session_id': session.id,
                        'employee_id': replacement.id,
                        'state': 'replacement',
                        'selected': True,
                        'replaces_enrollment_id': enrollment.id,
                        'source_summary': _('Manager replacement for %s') % (
                            enrollment.employee_id.sudo().name),
                    })
            enrollment.sudo().write({
                'state': 'replaced', 'selected': False,
                'replacement_employee_id': replacement.id,
                'manager_replacement_decision': 'replace',
                'manager_replacement_decided_by_id': self.env.uid,
                'manager_replacement_decided_at': now,
                'manager_replacement_note': (self.decision_note or '').strip(),
            })
            notify_action(
                new_enrollment.sudo(), role_users(session, 'group_eds_officer'),
                _('Invite manager-selected replacement'),
                _('%s replaced %s on session %s. Course: %s. '
                  'Review this suggested participant and send the invitation.') % (
                      replacement.name, enrollment.employee_id.sudo().name,
                      session.name, session.course_id.name or session.program_name or ''),
                map_url=session.google_maps_url)
        else:
            enrollment.sudo().write({
                'manager_replacement_decision': 'none',
                'manager_replacement_decided_by_id': self.env.uid,
                'manager_replacement_decided_at': now,
                'manager_replacement_note': self.decision_note.strip(),
            })
            notify_action(
                enrollment.sudo(), role_users(session, 'group_eds_officer'),
                _('No replacement for rejected invitation'),
                _('%s decided not to replace %s for session %s.') % (
                    self.env.user.name, enrollment.employee_id.sudo().name,
                    session.name),
                action_required=False, map_url=session.google_maps_url)
        clear_action_activities(enrollment.sudo())
        return {'type': 'ir.actions.act_window_close'}
