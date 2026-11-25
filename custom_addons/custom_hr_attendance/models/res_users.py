from odoo import models, api
from odoo.exceptions import ValidationError


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.constrains('group_ids')
    def _check_attendance_role_rules(self):
        job_position = self.env.ref(
            'custom_hr_attendance.group_hr_attendance_job_position_Officer',
            raise_if_not_found=False
        )
        it_driver = self.env.ref(
            'custom_hr_attendance.group_hr_attendance_it_driver_Officer',
            raise_if_not_found=False
        )
        attendance_officer = self.env.ref(
            'hr_attendance.group_hr_attendance_officer',
            raise_if_not_found=False
        )

        # SAFETY GUARD
        if not job_position or not it_driver or not attendance_officer:
            return

        for user in self:
            groups = user.group_ids

            # Mutually exclusive roles
            if job_position in groups and it_driver in groups:
                raise ValidationError(
                    "A user cannot have both "
                    "Job Position Officer and "
                    "IT and Driver Officer roles at the same time."
                )

            # Job Position Officer requires Attendance Officer
            if job_position in groups and attendance_officer not in groups:
                raise ValidationError(
                    "Job Position Officer role requires "
                    "Attendance Officer role."
                )

            #  IT & Driver Officer requires Attendance Officer
            if it_driver in groups and attendance_officer not in groups:
                raise ValidationError(
                    "IT and Driver Officer role requires "
                    "Attendance Officer role."
                )

    def _get_default_home_action(self):
        """
        When ERP Access Gate is enabled, force non-checked-in employees to
        open the Check In / Check Out Attendance Dashboard upon login.
        """
        self.ensure_one()
        param = self.env['ir.config_parameter'].sudo().get_param('hr_attendance.enable_checkin_gate', 'False')
        gate_enabled = param.lower() in ('true', '1')

        if gate_enabled and not self.has_group('base.group_system') and self.employee_id:
            if self.employee_id.attendance_state != 'checked_in':
                my_att_action = self.env.ref('custom_hr_attendance.action_my_attendance', raise_if_not_found=False)
                if my_att_action:
                    return my_att_action

        return super()._get_default_home_action()

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        users._sync_attendance_manager_groups()
        return users

    def write(self, vals):
        res = super().write(vals)
        if 'employee_id' in vals or 'employee_ids' in vals:
            self._sync_attendance_manager_groups()
        return res

    def _sync_attendance_manager_groups(self):
        """
        Synchronizes attendance security groups based on employee hierarchy:
        - Non-managers: Manual Attendance (custom_hr_attendance.group_hr_attendance_manual_user)
        - Managers/Coaches (has direct report employees via parent_id, coach_id, attendance_manager_id, or operating unit manager): Manager (hr_attendance.group_hr_attendance_user)
        Preserves higher administrative/specialized manager roles if explicitly assigned.
        """
        group_manual = self.env.ref('custom_hr_attendance.group_hr_attendance_manual_user', raise_if_not_found=False)
        group_manager = self.env.ref('hr_attendance.group_hr_attendance_user', raise_if_not_found=False)
        group_officer = self.env.ref('hr_attendance.group_hr_attendance_officer', raise_if_not_found=False)
        group_admin = self.env.ref('hr_attendance.group_hr_attendance_manager', raise_if_not_found=False)
        group_job_pos = self.env.ref('custom_hr_attendance.group_hr_attendance_job_position_user', raise_if_not_found=False)
        group_it_driver = self.env.ref('custom_hr_attendance.group_hr_attendance_it_driver_user', raise_if_not_found=False)
        group_sysadmin = self.env.ref('base.group_system', raise_if_not_found=False)

        if not group_manager:
            return

        higher_groups = [g for g in [group_officer, group_admin, group_job_pos, group_it_driver, group_sysadmin] if g]

        for user in self:
            if not user.has_group('base.group_user'):
                continue

            # Strict Security: Never downgrade or alter system administrators or attendance administrators / officers
            if user.id == 2 or any(g in user.group_ids for g in higher_groups):
                continue

            linked_employees = user.employee_ids.filtered('active') or (
                user.employee_id if (user.employee_id and user.employee_id.active) else self.env['hr.employee']
            )
            if not linked_employees:
                continue

            emp_ids = linked_employees.ids
            has_subordinates_or_coachees = bool(
                self.env['hr.employee'].sudo().search_count([
                    '|', '|',
                    ('parent_id', 'in', emp_ids),
                    ('coach_id', 'in', emp_ids),
                    ('attendance_manager_id', '=', user.id),
                    ('active', '=', True)
                ])
            )
            if not has_subordinates_or_coachees and 'operating.unit' in self.env:
                has_subordinates_or_coachees = bool(
                    self.env['operating.unit'].sudo().search_count([
                        ('manager_id', 'in', emp_ids)
                    ])
                )

            if has_subordinates_or_coachees:
                vals = []
                if group_manager not in user.group_ids:
                    vals.append((4, group_manager.id))
                if group_manual and group_manual in user.group_ids:
                    vals.append((3, group_manual.id))
                if vals:
                    user.sudo().write({'group_ids': vals})
            else:
                vals = []
                if group_manager in user.group_ids:
                    vals.append((3, group_manager.id))
                if group_manual and group_manual not in user.group_ids:
                    vals.append((4, group_manual.id))
                if vals:
                    user.sudo().write({'group_ids': vals})

    @api.model
    def sync_all_attendance_managers(self):
        """
        Batch synchronizes attendance manager role for all users in the system
        whose linked employee has direct subordinates (parent_id) or coachees (coach_id).
        """
        users = self.search([('share', '=', False)])
        users._sync_attendance_manager_groups()
        return True

    def _get_allowed_job_shift_ids(self, target_employee=None, target_operating_unit=None):
        """
        Returns list of job.shift IDs allowed for the target employee or target operating unit,
        considering both target employee/OU and the assigning coach/manager's OU and department.
        """
        self.ensure_one()
        user_sudo = self.sudo()
        shifts = self.env['job.shift'].sudo().search([('active', '=', True)])

        assigner_emp = user_sudo.employee_id or (user_sudo.employee_ids[0] if user_sudo.employee_ids else False)
        assigner_ou = assigner_emp.default_operating_unit_id if assigner_emp else False
        assigner_dept = assigner_emp.department_id if assigner_emp else False

        # For location-based lookups, do not contaminate with the assigner's personal employee/department
        target_emp = target_employee if target_employee else (assigner_emp if not target_operating_unit else False)
        target_ou = target_operating_unit or (target_emp.default_operating_unit_id if target_emp else False)
        target_dept = target_emp.department_id if target_emp else (getattr(target_ou, 'department', False) if target_ou else False)

        if target_ou:
            target_ou = getattr(target_ou, '_origin', target_ou) or target_ou
        if assigner_ou:
            assigner_ou = getattr(assigner_ou, '_origin', assigner_ou) or assigner_ou

        allowed = shifts.filtered(lambda s: s.is_applicable_for(
            operating_unit=target_ou,
            department=target_dept,
            assigner_operating_unit=assigner_ou,
            assigner_department=assigner_dept
        ))
        return allowed.ids


