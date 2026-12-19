# -*- coding: utf-8 -*-
from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, UserError


class HrRoleUserStatusLine(models.TransientModel):
    _name = 'hr.role.user.status.line'
    _description = 'Enable / Disable User Preview Line'

    wizard_id = fields.Many2one('hr.role.user.status.wizard', ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True)
    employee_identification = fields.Char(string='Employee ID', readonly=True)
    user_login = fields.Char(string='User Login', readonly=True)
    operating_unit_id = fields.Many2one('operating.unit', string='Operating Unit', readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    job_id = fields.Many2one('hr.job', string='Job Position', readonly=True)
    employee_status = fields.Selection([
        ('active', 'Active'),
        ('archived', 'Archived'),
    ], string='Employee Status', readonly=True)
    user_status = fields.Selection([
        ('enabled', 'Enabled'),
        ('disabled', 'Disabled'),
    ], string='Account Status', readonly=True)


class HrRoleUserStatusWizard(models.TransientModel):
    _name = 'hr.role.user.status.wizard'
    _description = 'Enable / Disable Employee User Accounts'

    action_mode = fields.Selection([
        ('disable', 'Disable User Account(s)'),
        ('enable', 'Enable User Account(s)'),
    ], string='Action', default='disable', required=True)

    employee_ids = fields.Many2many(
        'hr.employee', 'hr_role_user_status_emp_rel', 'wizard_id', 'employee_id',
        string='Employee(s)', required=True,
        context={'active_test': False},
        domain="[('user_id', '!=', False), ('user_id.share', '=', False)]")

    selected_count = fields.Integer(string='Selected Employees', compute='_compute_preview')
    preview_line_ids = fields.One2many(
        'hr.role.user.status.line', 'wizard_id',
        string='Selected User Details', compute='_compute_preview')
    preview_summary = fields.Text(string='Selected Accounts Summary', compute='_compute_preview')
    note = fields.Text(string='Reason / Notes')

    @api.onchange('action_mode')
    def _onchange_action_mode(self):
        self.employee_ids = [(5, 0, 0)]

    @api.depends('employee_ids', 'action_mode')
    def _compute_preview(self):
        for rec in self:
            emps = rec.employee_ids.sudo().with_context(active_test=False)
            rec.selected_count = len(emps)
            if not emps:
                rec.preview_summary = _('Select one or more employees above to inspect their user account status.')
                rec.preview_line_ids = [Command.clear()]
                continue
            lines = []
            line_cmds = [Command.clear()]
            for emp in emps:
                info = emp._role_extract_details()
                u = info['user'].sudo() if info['user'] else False
                if not u:
                    continue
                u_status = _('Enabled') if u.active else _('Disabled')
                e_status = _('Active Emp') if emp.active else _('Archived Emp')
                emp_id_code = info['identification'] or '-'
                ou = info['operating_unit']
                dept = info['department']
                job = info['job']
                lines.append(
                    '%s [ID: %s] (%s) — OU: %s | Dept: %s | Job: %s | %s | User: %s'
                    % (
                        emp.name,
                        emp_id_code,
                        u.login,
                        ou.name if ou else '-',
                        dept.name if dept else '-',
                        job.name if job else '-',
                        e_status,
                        u_status,
                    )
                )
                line_cmds.append(Command.create({
                    'employee_id': emp.id,
                    'employee_identification': info['identification'],
                    'user_login': u.login,
                    'operating_unit_id': ou.id if ou else False,
                    'department_id': dept.id if dept else False,
                    'job_id': job.id if job else False,
                    'employee_status': 'active' if emp.active else 'archived',
                    'user_status': 'enabled' if u.active else 'disabled',
                }))
            rec.preview_summary = '\n'.join(lines) if lines else _('No internal user accounts found.')
            rec.preview_line_ids = line_cmds

    def action_apply_status(self):
        self.ensure_one()
        self.env['hr.auto.role.rule']._ensure_role_admin()
        emps = self.employee_ids.with_context(active_test=False)
        if not emps:
            raise UserError(_("Please select at least one employee."))

        target_active = self.action_mode == 'enable'
        users = emps.mapped('user_id').sudo()
        if not users:
            raise UserError(_("Selected employees have no linked user accounts."))

        # Protect root, default admin, and current actor from self-lockout
        for u in users:
            if u.id in (1, 2) or u.id == self.env.uid:
                raise UserError(_(
                    "You cannot enable or disable this protected system or current user account (%s).",
                    u.login,
                ))

        # Only System Administrators (base.group_system) may toggle System/Settings Admins
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            sys_grp = self.env.ref('base.group_system', raise_if_not_found=False)
            erp_grp = self.env.ref('base.group_erp_manager', raise_if_not_found=False)
            for u in users:
                if (sys_grp and sys_grp in u.group_ids) or (erp_grp and erp_grp in u.group_ids):
                    raise AccessError(_(
                        "Only System Administrators (Settings) may enable or disable Administrator account '%s'.",
                        u.login,
                    ))

        to_update = users.filtered(lambda u: bool(u.active) != target_active)
        if not to_update:
            state_txt = _('enabled') if target_active else _('disabled')
            raise UserError(_("All selected user accounts are already %s.", state_txt))

        to_update.with_context(auto_role_sync=True).write({'active': target_active})
        updated_uids = set(to_update.ids)

        if not target_active:
            self.env['hr.auto.role.grant'].sudo().search([('user_id', 'in', list(updated_uids))]).unlink()
            TempRole = self.env['hr.auto.role.temporary'].sudo()
            for u in to_update:
                TempRole._sync_manual_removals(u.id, u.group_ids.ids, actor=self.env.user)
        else:
            if any(e.active and e.user_id.id in updated_uids for e in emps):
                self.env['hr.auto.role.rule']._trigger_sync('user')

        now = fields.Datetime.now()
        actor = self.env.user
        actor_name = actor.name if actor else 'System'
        action_label = _('Enabled') if target_active else _('Disabled')
        reason = self.note or _('User account %s via Role Management by %s', action_label.lower(), actor_name)

        emp_by_uid = {}
        for emp in emps:
            if emp.user_id:
                emp_by_uid.setdefault(emp.user_id.id, emp)

        self.env['hr.auto.role.log'].sudo()._record_user_status_changes(
            to_update,
            is_enable=target_active,
            source='manual',
            actor=actor,
            emp_by_uid=emp_by_uid,
            details=reason,
        )

        self.env['hr.auto.role.notification.config'].sudo()._notify_user_status_change(
            to_update,
            is_enable=target_active,
            actor=actor,
            emp_by_uid=emp_by_uid,
            note=reason,
        )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('User Accounts %s', action_label),
                'message': _('Successfully %s %d user account(s).', action_label.lower(), len(to_update)),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }
