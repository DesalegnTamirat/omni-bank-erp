# -*- coding: utf-8 -*-
import logging
from datetime import timedelta
from odoo import api, fields, models, _

_logger = logging.getLogger(__name__)


class HrAttendanceDisciplineDecoupled(models.Model):
    _inherit = 'hr.attendance'

    def _process_attendance_violation_counters(self):
        """
        Increment rolling violation counters on hr.employee.discipline.profile
        and trigger supervisor mail.activity notifications.
        Protected by try/except to never block or roll back the check-in transaction.
        """
        for attendance in self:
            try:
                employee = attendance.employee_id
                if not employee:
                    continue

                # Skip technical failure or operational disruption
                if attendance.check_in_status in ('Technical Failure', 'Operational Disruption') or \
                   attendance.check_out_status in ('Technical Failure', 'Operational Disruption'):
                    continue

                # 1. Late or Very Late Check-in counter increment
                if attendance.check_in_status in ('Late', 'Very Late'):
                    employee._increment_late_count()

                # 2. Force Checkout counter increment
                if attendance.is_force_checkout:
                    employee._increment_force_checkout_count()

                # 3. Trigger supervisor notifications
                attendance._check_attendance_violations()
            except Exception as e:
                _logger.exception("Error processing attendance violation counters for attendance %s: %s", attendance.id, e)

    def _check_attendance_violations(self):
        """Pure attendance violation logger and supervisor notification engine.
        Does NOT directly create discipline cases or modify payroll payloads.
        Discipline cases and payroll deductions are handled strictly in their respective modules.
        """
        for attendance in self:
            employee = attendance.employee_id
            if not employee:
                continue

            # Skip technical failure or operational disruption
            if attendance.check_in_status in ('Technical Failure', 'Operational Disruption') or \
               attendance.check_out_status in ('Technical Failure', 'Operational Disruption'):
                continue

            notif_log = self.env['hr.attendance.notification.log'].sudo()
            mgr_user = employee.parent_id.user_id if (employee.parent_id and employee.parent_id.user_id) else False
            if not mgr_user:
                continue
            emp_sender = employee.user_id if (employee.user_id and employee.user_id.partner_id) else None

            # Supervisor Discuss DM on late / very late check-in
            if attendance.check_in_status in ('Late', 'Very Late', 'Acknowledged Lateness'):
                if notif_log.log_and_check(employee.id, 'late_supervisor'):
                    today = fields.Date.context_today(self)
                    status_label = attendance.check_in_status
                    late_mins = int(round((attendance.late_time_hour or 0.0) * 60))
                    dm_body = (
                        f"<p><b>Attendance Alert: {employee.name} ({status_label})</b></p>"
                        f"<p>Employee <b>{employee.name}</b> checked in <b>{status_label.lower()}</b> on <b>{today}</b> "
                        f"(Delay: {late_mins} min(s)).</p>"
                        f"<p><a href=\"/odoo/hr.attendance/{attendance.id}\">View Attendance</a></p>"
                    )
                    self.env['hr.attendance']._send_discuss_dm(mgr_user, dm_body, sender_user=emp_sender)

            # Supervisor Discuss DM on force checkout
            if attendance.is_force_checkout:
                if notif_log.log_and_check(employee.id, 'force_checkout_supervisor'):
                    dm_body = (
                        f"<p><b>Attendance Alert: {employee.name} (Force Checkout)</b></p>"
                        f"<p>Employee <b>{employee.name}</b> was automatically force checked out.</p>"
                        f"<p><a href=\"/odoo/hr.attendance/{attendance.id}\">View Attendance</a></p>"
                    )
                    self.env['hr.attendance']._send_discuss_dm(mgr_user, dm_body, sender_user=emp_sender)
