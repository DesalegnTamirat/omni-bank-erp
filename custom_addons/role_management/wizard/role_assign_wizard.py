# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HrRoleAssignWizard(models.TransientModel):
    _name = 'hr.role.assign.wizard'
    _description = 'Assign Roles to Employee'

    employee_id = fields.Many2one(
        'hr.employee', string='Employee', required=True,
        domain="[('user_id', '!=', False)]")
    user_id = fields.Many2one(
        'res.users', related='employee_id.user_id', string='User Account', readonly=True)
    user_login = fields.Char(
        string='User Login', related='user_id.login', readonly=True)
    employee_identification = fields.Char(
        string='Employee Identification', compute='_compute_employee_details')
    operating_unit_id = fields.Many2one(
        'operating.unit', string='Operating Unit', compute='_compute_employee_details')
    department_id = fields.Many2one(
        'hr.department', string='Department', compute='_compute_employee_details')
    job_id = fields.Many2one(
        'hr.job', string='Job Position', compute='_compute_employee_details')
    work_email = fields.Char(
        string='Work Email', compute='_compute_employee_details')
    current_group_ids = fields.Many2many(
        'res.groups', 'hr_role_assign_current_groups_rel', 'wizard_id', 'group_id',
        string='Current Assigned Roles', readonly=True)
    bundle_ids = fields.Many2many(
        'hr.auto.role.bundle', 'hr_role_assign_bundle_rel', 'wizard_id', 'bundle_id',
        string='Apply Role Bundles / Profiles')
    new_group_ids = fields.Many2many(
        'res.groups', 'hr_role_assign_new_groups_rel', 'wizard_id', 'group_id',
        string='New Desired Roles')
    
    current_roles_display = fields.Text(string='Currently Assigned Roles', compute='_compute_current_roles_display')
    roles_to_add_display = fields.Char(string='Roles to Add', compute='_compute_diff')
    roles_to_remove_display = fields.Char(string='Roles to Remove', compute='_compute_diff')
    is_temporary = fields.Boolean(
        string='Temporary Access (Auto-Expire)', default=False,
        help="When enabled, newly added roles will automatically expire and be revoked at the specified Expiry Date & Time.")
    temp_date_end = fields.Datetime(
        string='Expiry Date & Time',
        help="Date and time when the newly granted temporary roles will automatically be removed.")
    grant_settings_admin = fields.Boolean(
        string='Settings Admin (Access Rights)', default=False,
        help="Grant or revoke Settings menu & User Access Rights administration (base.group_erp_manager).")
    grant_apps_admin = fields.Boolean(
        string='Apps & Full System Admin', default=False,
        help="Grant or revoke Apps management, technical settings, and full Administrator privileges (base.group_system).")
    note = fields.Text(string='Reason / Notes')

    @api.model
    def _admin_privilege_groups(self):
        sys_grp = self.env.ref('base.group_system', raise_if_not_found=False)
        erp_grp = self.env.ref('base.group_erp_manager', raise_if_not_found=False)
        return sys_grp, erp_grp

    def _sync_admin_flags_from_groups(self, groups):
        sys_grp, erp_grp = self._admin_privilege_groups()
        has_sys = bool(sys_grp and sys_grp in groups)
        has_erp = bool((erp_grp and erp_grp in groups) or has_sys)
        return has_sys, has_erp

    @api.depends('employee_id')
    def _compute_employee_details(self):
        for rec in self:
            emp = rec.employee_id.sudo().with_context(active_test=False)
            if not emp:
                rec.employee_identification = ''
                rec.operating_unit_id = False
                rec.department_id = False
                rec.job_id = False
                rec.work_email = ''
                continue
            info = emp._role_extract_details()
            rec.employee_identification = info['identification']
            rec.operating_unit_id = info['operating_unit']
            rec.department_id = info['department']
            rec.job_id = info['job']
            rec.work_email = info['work_email']

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id and self.employee_id.user_id:
            user_groups = self.employee_id.user_id.group_ids
            self.current_group_ids = [(6, 0, user_groups.ids)]
            desired = user_groups | self.bundle_ids.mapped('group_ids')
            self.new_group_ids = [(6, 0, desired.ids)]
            has_sys, has_erp = self._sync_admin_flags_from_groups(desired)
            self.grant_apps_admin = has_sys
            self.grant_settings_admin = has_erp
        else:
            self.current_group_ids = [(5, 0, 0)]
            desired = self.bundle_ids.mapped('group_ids') if self.bundle_ids else self.env['res.groups']
            self.new_group_ids = [(6, 0, desired.ids)] if desired else [(5, 0, 0)]
            has_sys, has_erp = self._sync_admin_flags_from_groups(desired)
            self.grant_apps_admin = has_sys
            self.grant_settings_admin = has_erp

    @api.onchange('bundle_ids')
    def _onchange_bundle_ids(self):
        if self.bundle_ids:
            self.new_group_ids |= self.bundle_ids.mapped('group_ids')
        has_sys, has_erp = self._sync_admin_flags_from_groups(self.new_group_ids)
        self.grant_apps_admin = has_sys
        self.grant_settings_admin = has_erp

    @api.onchange('new_group_ids')
    def _onchange_new_group_ids(self):
        has_sys, has_erp = self._sync_admin_flags_from_groups(self.new_group_ids)
        self.grant_apps_admin = has_sys
        self.grant_settings_admin = has_erp

    @api.onchange('grant_apps_admin')
    def _onchange_grant_apps_admin(self):
        sys_grp, erp_grp = self._admin_privilege_groups()
        desired = self.new_group_ids
        if self.grant_apps_admin:
            if sys_grp:
                desired |= sys_grp
            if erp_grp:
                desired |= erp_grp
            self.grant_settings_admin = True
        elif sys_grp and sys_grp in desired:
            desired -= sys_grp
        self.new_group_ids = [(6, 0, desired.ids)]

    @api.onchange('grant_settings_admin')
    def _onchange_grant_settings_admin(self):
        sys_grp, erp_grp = self._admin_privilege_groups()
        desired = self.new_group_ids
        if self.grant_settings_admin:
            if erp_grp:
                desired |= erp_grp
        else:
            # base.group_system implies base.group_erp_manager, so revoke both cleanly
            if erp_grp and erp_grp in desired:
                desired -= erp_grp
            if sys_grp and sys_grp in desired:
                desired -= sys_grp
            self.grant_apps_admin = False
        self.new_group_ids = [(6, 0, desired.ids)]

    @api.model_create_multi
    def create(self, vals_list):
        sys_grp, erp_grp = self._admin_privilege_groups()
        prepared = []
        Emp = self.env['hr.employee'].sudo().with_context(active_test=False)
        for vals in vals_list:
            v = dict(vals)
            has_new = 'new_group_ids' in v
            has_bundles = 'bundle_ids' in v
            has_apps_flag = 'grant_apps_admin' in v
            has_settings_flag = 'grant_settings_admin' in v
            if v.get('employee_id') and not has_new and (has_apps_flag or has_settings_flag):
                emp = Emp.browse(v['employee_id'])
                if emp.user_id:
                    base_gids = list(emp.user_id.group_ids.ids)
                    v['new_group_ids'] = [(6, 0, base_gids)]
                    v.setdefault('current_group_ids', [(6, 0, base_gids)])
            prepared.append((v, has_new or has_bundles, has_apps_flag, has_settings_flag))

        records = super().create([p[0] for p in prepared])
        for rec, (v, _had_groups, has_apps_flag, has_settings_flag) in zip(records, prepared):
            desired = rec.new_group_ids | rec.bundle_ids.mapped('group_ids')
            if has_apps_flag:
                if v.get('grant_apps_admin'):
                    if sys_grp:
                        desired |= sys_grp
                    if erp_grp:
                        desired |= erp_grp
                elif sys_grp and sys_grp in desired:
                    desired -= sys_grp
            if has_settings_flag:
                if v.get('grant_settings_admin'):
                    if erp_grp:
                        desired |= erp_grp
                else:
                    if erp_grp and erp_grp in desired:
                        desired -= erp_grp
                    if sys_grp and sys_grp in desired and not (has_apps_flag and v.get('grant_apps_admin')):
                        desired -= sys_grp
            update_vals = {}
            if set(desired.ids) != set(rec.new_group_ids.ids):
                update_vals['new_group_ids'] = [(6, 0, desired.ids)]
            has_sys, has_erp = rec._sync_admin_flags_from_groups(desired)
            if rec.grant_apps_admin != has_sys:
                update_vals['grant_apps_admin'] = has_sys
            if rec.grant_settings_admin != has_erp:
                update_vals['grant_settings_admin'] = has_erp
            if update_vals:
                rec.sudo().write(update_vals)
        return records

    @api.depends('current_group_ids')
    def _compute_current_roles_display(self):
        for rec in self:
            if rec.current_group_ids:
                names = sorted(rec.current_group_ids.mapped('display_name'))
                rec.current_roles_display = ', '.join(names)
            else:
                rec.current_roles_display = _('No roles assigned')

    @api.depends('current_group_ids', 'new_group_ids')
    def _compute_diff(self):
        for rec in self:
            cur = set(rec.current_group_ids)
            target = set(rec.new_group_ids)
            to_add = target - cur
            to_remove = cur - target
            rec.roles_to_add_display = ', '.join(sorted(g.display_name for g in to_add)) if to_add else _('None')
            rec.roles_to_remove_display = ', '.join(sorted(g.display_name for g in to_remove)) if to_remove else _('None')

    def action_apply_roles(self):
        self.ensure_one()
        user = self.user_id
        if not user:
            raise UserError(_("Selected employee has no related user account."))

        cur = set(user.sudo().group_ids)
        target = set(self.new_group_ids) | set(self.bundle_ids.mapped('group_ids'))
        to_add = target - cur
        to_remove = cur - target

        if not to_add and not to_remove:
            raise UserError(_("No role changes detected between current and selected roles."))

        # Block self-access escalation/revocation when policy is enabled
        self.env['hr.auto.role.config']._check_self_access_change(
            user, action_label=_('modify your own roles via Assign Employee Roles'))

        # Never strip System Admin rights from technical root account (id=1)
        sys_grp = self.env.ref('base.group_system', raise_if_not_found=False)
        if user.id == 1 and sys_grp and sys_grp in to_remove:
            raise UserError(_("You cannot revoke Apps & System Administrator access from the technical root user."))

        # Prevent non-system-admins from granting or revoking global Settings/Access Rights
        changed_groups = self.env['res.groups'].browse([g.id for g in (to_add | to_remove)])
        self.env['hr.auto.role.rule']._check_protected_groups(changed_groups)

        now = fields.Datetime.now()
        actor = self.env.user
        actor_name = actor.name if actor else 'System'

        if self.is_temporary:
            if not to_add:
                raise UserError(_("Select at least one new role to add when granting Temporary Access."))
            if not self.temp_date_end or self.temp_date_end <= now:
                raise UserError(_("Please select an Expiry Date & Time in the future."))

        # Apply changes to user (marked so res.users.write won't double-log as external)
        commands = []
        for g in to_add:
            commands.append((4, g.id))
        for g in to_remove:
            commands.append((3, g.id))
        user.sudo().with_context(role_management_manual_wizard=True).write({'group_ids': commands})

        TempRole = self.env['hr.auto.role.temporary'].sudo()
        temp_rec = TempRole
        if self.is_temporary and to_add:
            temp_rec = TempRole.create({
                'employee_id': self.employee_id.id,
                'bundle_ids': [(6, 0, self.bundle_ids.ids)],
                'group_ids': [(6, 0, [g.id for g in to_add])],
                'date_start': now,
                'date_end': self.temp_date_end,
                'state': 'active',
                'granted_by_id': actor.id if actor else False,
                'granted_date': now,
                'reason': self.note,
                'source': 'wizard',
            })

        # Keep auto-role and temporary grant tracking consistent when roles are removed manually
        if to_remove:
            removed_ids = [g.id for g in to_remove]
            self.env['hr.auto.role.grant'].sudo().search([
                ('user_id', '=', user.id),
                ('group_id', 'in', removed_ids),
            ]).unlink()
            TempRole._sync_manual_removals(user.id, removed_ids, actor=actor)

        # Register audit log
        log_entries = []
        add_source = 'temporary' if self.is_temporary else 'manual'
        expiry_label = fields.Datetime.to_string(self.temp_date_end) if (self.is_temporary and self.temp_date_end) else ''
        default_add_note = (
            _('Temporary access granted until %s via Role Assignment Wizard by %s', expiry_label, actor_name)
            if self.is_temporary else
            _('Manually granted via Role Assignment Wizard by %s', actor_name)
        )
        add_details = (
            ('%s (expires: %s)' % (self.note, expiry_label)) if (self.is_temporary and self.note)
            else (self.note or default_add_note)
        )

        for g in to_add:
            log_entries.append({
                'rule_name': False,
                'group_name': g.display_name,
                'old_role': _('None (No access)'),
                'new_role': g.display_name,
                'change_date': now,
                'source': add_source,
                'action': 'granted',
                'actor_id': actor.id if actor else False,
                'actor_name': actor_name,
                'user_id': user.id,
                'user_login': user.login,
                'employee_id': self.employee_id.id,
                'employee_name': self.employee_id.name,
                'details': add_details,
            })

        for g in to_remove:
            log_entries.append({
                'rule_name': False,
                'group_name': g.display_name,
                'old_role': g.display_name,
                'new_role': _('None (Revoked)'),
                'change_date': now,
                'source': 'manual',
                'action': 'revoked',
                'actor_id': actor.id if actor else False,
                'actor_name': actor_name,
                'user_id': user.id,
                'user_login': user.login,
                'employee_id': self.employee_id.id,
                'employee_name': self.employee_id.name,
                'details': self.note or _('Manually revoked via Role Assignment Wizard by %s', actor_name),
            })

        if log_entries:
            self.env['hr.auto.role.log'].sudo().create(log_entries)

        Notifier = self.env['hr.auto.role.notification.config'].sudo()
        if temp_rec:
            Notifier._notify_temporary_role_event(temp_rec, 'granted', actor=actor)
            if to_remove:
                Notifier._notify_user_role_change(
                    user, self.employee_id, [], sorted(to_remove, key=lambda g: g.display_name),
                    'manual', actor, note=self.note,
                )
        else:
            Notifier._notify_user_role_change(
                user, self.employee_id, sorted(to_add, key=lambda g: g.display_name),
                sorted(to_remove, key=lambda g: g.display_name), 'manual', actor, note=self.note,
            )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Role Assignment Updated'),
                'message': _('Successfully updated roles for %s (+%d added, -%d removed).',
                             self.employee_id.name, len(to_add), len(to_remove)),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
