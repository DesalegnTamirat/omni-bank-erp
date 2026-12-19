import logging
from odoo import models, fields, api

_logger = logging.getLogger(__name__)


class HrEmployeeCustom(models.Model):
    _inherit = 'hr.employee'

    cap_stopped_since = fields.Date(
        string='Carryover Cap Stopped Since',
        copy=False,
        help="Date when this employee's leave balance reached the carryover cap and accrual paused. "
             "Automatically cleared (reset to 0 days) once balance drops below the cap.",
    )

    @api.model
    def get_employee_leave_balances(self, employee_id=None):
        """Direct RPC method to fetch accrued and scheduled leave balances."""
        employee = None
        if employee_id:
            try:
                employee = self.browse(int(employee_id)).exists()
            except Exception:
                employee = None

        if not employee or not employee.exists():
            employee = self.env['hr.leave']._get_current_employee()

        if not employee or not employee.exists():
            employee = self.env.user.employee_id or self.env['hr.employee'].sudo().search(
                [('user_id', '=', self.env.user.id)], limit=1
            )

        if not employee or not employee.exists():
            _logger.warning("get_employee_leave_balances: No employee found for user %s", self.env.user.id)
            return {'accrued': 0.0, 'scheduled': 0.0}

        try:
            balances = self.env['hr.leave']._get_leave_balances(employee)
            accrued = round(float(balances.get('accrued', 0.0)), 2)
            scheduled = round(float(balances.get('scheduled', 0.0)), 2)
            _logger.info("get_employee_leave_balances: Employee %s (#%s) -> Accrued: %s, Scheduled: %s",
                         employee.name, employee.id, accrued, scheduled)
            return {
                'accrued': accrued,
                'scheduled': scheduled,
                'employee_id': employee.id,
                'employee_name': employee.name,
            }
        except Exception as e:
            _logger.exception("Error computing leave balances in get_employee_leave_balances: %s", e)
            return {'accrued': 0.0, 'scheduled': 0.0}

    @api.model
    def get_time_off_dashboard_data(self, target_date=None):
        dashboard_data = super().get_time_off_dashboard_data(target_date=target_date)

        ctx_employee_id = self.env.context.get('employee_id') or self.env.context.get('default_employee_id')
        balances = self.get_employee_leave_balances(employee_id=ctx_employee_id)
        dashboard_data['accrued_leave_balance'] = balances.get('accrued', 0.0)
        dashboard_data['scheduled_leave_balance'] = balances.get('scheduled', 0.0)
        return dashboard_data

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        employees._sync_coach_manager_approval_group()
        return employees

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ('coach_id', 'parent_id', 'user_id')):
            self._sync_coach_manager_approval_group()
        return res

    def _sync_coach_manager_approval_group(self):
        """Ensure any user who is a coach (Priority 1) or manager (Priority 2)
        has the Time Off Manager Approver security group automatically.
        """
        try:
            group = self.env.ref('hr_leave_request_custom.group_hr_holidays_manager_approver', raise_if_not_found=False)
            if not group:
                return

            # Collect coach and manager employees from current records
            target_emp_ids = set()
            for emp in self:
                if emp.coach_id:
                    target_emp_ids.add(emp.coach_id.id)
                if emp.parent_id:
                    target_emp_ids.add(emp.parent_id.id)
                if emp.id:
                    target_emp_ids.add(emp.id)

            if not target_emp_ids:
                return

            # Find all relevant employees and their linked users
            target_employees = self.sudo().browse(list(target_emp_ids)).exists()
            for leader in target_employees:
                user = leader.user_id
                if not user:
                    user = self.env['res.users'].sudo().search([('employee_ids', 'in', [leader.id])], limit=1)
                if not user:
                    continue

                # Check Priority 1: Coach of any employee; Priority 2: Manager of any employee
                is_coach = bool(self.sudo().search_count([('coach_id', '=', leader.id)]))
                is_manager = bool(self.sudo().search_count([('parent_id', '=', leader.id)]))

                if is_coach or is_manager:
                    if group not in user.all_group_ids:
                        user.sudo().write({'group_ids': [(4, group.id)]})
                        _logger.info("Automatically granted Time Off Manager Approver group to user %s (%s) [Coach: %s, Manager: %s]",
                                     user.login, leader.name, is_coach, is_manager)
                elif group in user.group_ids:
                    user.sudo().write({'group_ids': [(3, group.id)]})
                    _logger.info("Removed Time Off Manager Approver group from user %s (%s) [no longer Coach/Manager]",
                                 user.login, leader.name)
        except Exception as e:
            _logger.warning("Failed to auto-sync Time Off Manager Approver group: %s", e)

    @api.model
    def sync_all_coach_manager_approval_groups(self):
        """Backfill / sync Time Off Manager group for all existing coaches and managers."""
        try:
            group = self.env.ref('hr_leave_request_custom.group_hr_holidays_manager_approver', raise_if_not_found=False)
            if not group:
                return
            rows = self.sudo().search_read(
                ['|', ('coach_id', '!=', False), ('parent_id', '!=', False)],
                ['coach_id', 'parent_id'],
            )
            leader_ids = set()
            for r in rows:
                if r.get('coach_id'):
                    leader_ids.add(r['coach_id'][0])
                if r.get('parent_id'):
                    leader_ids.add(r['parent_id'][0])
            if not leader_ids:
                return
            leaders = self.sudo().browse(list(leader_ids)).exists()
            users_to_grant = self.env['res.users']
            for leader in leaders:
                user = leader.user_id or self.env['res.users'].sudo().search(
                    [('employee_ids', 'in', [leader.id])], limit=1
                )
                if user and group not in user.all_group_ids:
                    users_to_grant |= user
            if users_to_grant:
                users_to_grant.sudo().write({'group_ids': [(4, group.id)]})
                _logger.info(
                    "Synced Time Off Manager Approver group for %s existing coach/manager user(s).",
                    len(users_to_grant),
                )
        except Exception as e:
            _logger.warning("Failed to backfill Time Off Manager Approver group: %s", e)
