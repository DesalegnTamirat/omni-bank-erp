# -*- coding: utf-8 -*-
import datetime
import time
import pytz
from odoo import http, fields, _
from odoo.http import request

from odoo.addons.hr_attendance.controllers.main import HrAttendance
from odoo.addons.web.controllers.home import Home


class AttendanceHome(Home):
    @http.route(['/web', '/odoo', '/odoo/<path:subpath>', '/scoped_app/<path:subpath>'], type='http', auth="none")
    def web_client(self, s_action=None, **kw):
        # Strict ERP Access Gate: block direct URL navigation to any module/record for un-checked-in employees
        session = getattr(request, 'session', None)
        if session and getattr(session, 'uid', None):
            path = request.httprequest.path or ''
            exempt_web_paths = (
                '/odoo/attendances',
                '/odoo/check-in-out',
                '/web/login',
                '/web/logout',
            )
            if not any(path.startswith(p) for p in exempt_web_paths):
                try:
                    now_ts = time.time()
                    cached_exempt = session.get('attendance_gate_exempt')
                    last_exempt_ts = session.get('attendance_gate_exempt_at', 0)
                    cached_checked_in = session.get('attendance_checked_in')
                    last_check_ts = session.get('attendance_gate_checked_at', 0)

                    # Fast path 1: user already validated as exempt
                    if cached_exempt is True and (now_ts - last_exempt_ts < 120):
                        return super().web_client(s_action=s_action, **kw)

                    # Fast path 2: user already confirmed checked in within 30s
                    if cached_checked_in is True and (now_ts - last_check_ts < 30):
                        return super().web_client(s_action=s_action, **kw)

                    # Slow path: resolve exemption and check-in state
                    user = request.env['res.users'].sudo().browse(session.uid)
                    if user and not user._is_public() and user.employee_id:
                        IrHttpModel = request.env['ir.http']
                        if IrHttpModel._attendance_gate_enabled():
                            is_exempt = IrHttpModel._is_user_gate_exempt(user)
                            session['attendance_gate_exempt'] = is_exempt
                            session['attendance_gate_exempt_at'] = now_ts
                            if not is_exempt:
                                is_in = (user.employee_id.attendance_state == 'checked_in')
                                session['attendance_checked_in'] = is_in
                                session['attendance_gate_checked_at'] = now_ts
                                if not is_in:
                                    return request.redirect('/odoo/check-in-out', code=303)
                except Exception:
                    pass
        return super().web_client(s_action=s_action, **kw)


class BunnaMyAttendance(http.Controller):

    def _float_to_time_str(self, float_time):
        if float_time is None or float_time is False:
            return ""
        hours = int(float_time)
        minutes = int(round((float_time - hours) * 60))
        if minutes >= 60:
            hours += 1
            minutes = 0
        hours_12 = hours % 12
        if hours_12 == 0:
            hours_12 = 12
        period = "AM" if hours < 12 else "PM"
        return f"{hours_12:02d}:{minutes:02d} {period}"

    def _get_employee_shift_info(self, employee, target_date=None):
        if not employee:
            return None
        return employee._get_employee_shift_info(target_date=target_date)

    def _build_weekly_breakdown(self, employee, target_date=None):
        """
        Builds daily attendance breakdown for a given target_date's week (Mon-Sun).
        Harmonizes expected scheduled hours per day and calculates completion percentage.
        """
        if not employee:
            return {}

        user = employee.user_id or employee.env.user
        today = fields.Date.context_today(user)
        target_date = target_date or today

        start_of_week = target_date - datetime.timedelta(days=target_date.weekday())
        end_of_week = start_of_week + datetime.timedelta(days=6)

        week_schedules = employee._resolve_schedules_batch(start_of_week, end_of_week)

        tz_name = user.tz or employee.env.user.tz or (employee.resource_calendar_id and employee.resource_calendar_id.tz) or 'Africa/Nairobi'
        try:
            local_tz = pytz.timezone(tz_name)
        except Exception:
            local_tz = pytz.timezone('Africa/Nairobi')

        search_start_utc = local_tz.localize(
            datetime.datetime.combine(start_of_week - datetime.timedelta(days=1), datetime.time.min)
        ).astimezone(pytz.utc).replace(tzinfo=None)
        search_end_utc = local_tz.localize(
            datetime.datetime.combine(end_of_week + datetime.timedelta(days=1), datetime.time.max)
        ).astimezone(pytz.utc).replace(tzinfo=None)

        attendances = employee.env['hr.attendance'].sudo().search([
            ('employee_id', '=', employee.id),
            ('check_in', '>=', search_start_utc),
            ('check_in', '<=', search_end_utc)
        ], order='check_in asc')

        day_names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        daily_hours = {d: 0.0 for d in range(7)}
        daily_checked_in = {d: False for d in range(7)}
        weekly_completed_hours = 0.0
        weekly_target_hours = 0.0

        for att in attendances:
            check_in_local_dt = fields.Datetime.context_timestamp(employee, att.check_in)
            check_in_local_date = check_in_local_dt.date()

            if not (start_of_week <= check_in_local_date <= end_of_week):
                continue

            day_idx = check_in_local_dt.weekday()

            if att.check_out:
                duration = att.worked_hours or 0.0
                weekly_completed_hours += duration
            else:
                now_dt = fields.Datetime.context_timestamp(employee, fields.Datetime.now())
                live_ref_dt = att.check_in if (att.check_in_status == 'Normal' and att.check_in) else (att.actual_check_in or att.check_in)
                live_start_dt = fields.Datetime.context_timestamp(employee, live_ref_dt)

                shift_end_f = att.shift_end_float
                if not shift_end_f:
                    att_date = live_start_dt.date()
                    s_info = week_schedules.get(att_date) or employee._get_employee_shift_info(target_date=att_date)
                    shift_end_f = s_info.get('end_time', 17.0) if s_info else 17.0
                    shift_start_f = s_info.get('start_time', 8.0) if s_info else 8.0
                else:
                    shift_start_f = att.shift_start_float or 8.0

                is_overnight = (shift_end_f <= shift_start_f)
                shift_end_utc = employee._float_to_utc_datetime(shift_end_f, live_start_dt, is_next_day=is_overnight)
                shift_end_local = fields.Datetime.context_timestamp(employee, shift_end_utc)

                effective_now = min(now_dt, shift_end_local)
                if effective_now >= live_start_dt:
                    duration = max(0.0, (effective_now - live_start_dt).total_seconds() / 3600.0)
                else:
                    duration = 0.0
                daily_checked_in[day_idx] = True

            daily_hours[day_idx] += duration

        total_weekly_hours = sum(daily_hours.values())
        daily_breakdown = []

        for d in range(7):
            cur_date = start_of_week + datetime.timedelta(days=d)
            hrs = round(daily_hours[d], 2)
            hours_int = int(hrs)
            mins_int = int(round((hrs - hours_int) * 60))

            day_shift = week_schedules.get(cur_date, {})
            is_day_off = day_shift.get('is_day_off', False)
            is_on_leave = day_shift.get('is_on_leave', False)
            is_half_day_leave = day_shift.get('is_half_day_leave', False)
            is_public_holiday = day_shift.get('is_public_holiday', False)
            leave_name = day_shift.get('leave_name', 'Time Off')

            # Calculate expected scheduled hours for this day
            if is_day_off or is_on_leave:
                expected_hours = 0.0
            else:
                s_start = day_shift.get('start_time', 8.0)
                s_end = day_shift.get('end_time', 17.0)
                raw_span = (s_end + 24.0 - s_start) if s_end <= s_start else (s_end - s_start)
                lunch_dur = day_shift.get('lunch_duration', 1.0) if day_shift.get('enable_lunch', True) else 0.0
                net_span = max(1.0, raw_span - lunch_dur) if raw_span > 5.0 else raw_span
                expected_hours = round(net_span, 2)

            weekly_target_hours += expected_hours

            pct = 0
            if expected_hours > 0:
                pct = min(100, int(round((hrs / expected_hours) * 100)))

            if is_public_holiday and hrs == 0:
                hours_formatted = f"🌴 {leave_name}"
            elif is_on_leave and hrs == 0:
                hours_formatted = f"🌴 {leave_name}"
            elif is_half_day_leave and hrs == 0:
                hours_formatted = f"🌴 ½ {leave_name}"
            elif is_day_off and hrs == 0:
                hours_formatted = 'Day Off'
            else:
                hours_formatted = f"{hours_int:02d}h {mins_int:02d}m"

            exp_int = int(expected_hours)
            exp_mins = int(round((expected_hours - exp_int) * 60))

            daily_breakdown.append({
                'day_name': day_names[d],
                'date_str': cur_date.strftime('%b %d'),
                'hours': hrs,
                'hours_formatted': hours_formatted,
                'expected_hours': expected_hours,
                'expected_hours_formatted': f"{exp_int:02d}h {exp_mins:02d}m",
                'percentage': pct,
                'is_completed': (hrs >= expected_hours and expected_hours > 0),
                'is_today': (cur_date == today),
                'checked_in': daily_checked_in[d],
                'is_day_off': is_day_off,
                'is_on_leave': is_on_leave,
                'is_half_day_leave': is_half_day_leave,
                'is_public_holiday': is_public_holiday,
                'leave_name': leave_name,
            })

        wk_hours_int = int(total_weekly_hours)
        wk_mins_int = int(round((total_weekly_hours - wk_hours_int) * 60))
        target_hours_int = int(weekly_target_hours)
        target_mins_int = int(round((weekly_target_hours - target_hours_int) * 60))

        week_range_label = f"{start_of_week.strftime('%b %d')} - {end_of_week.strftime('%b %d, %Y')}"

        return {
            'daily_breakdown': daily_breakdown,
            'weekly_hours_formatted': f"{wk_hours_int:02d}h {wk_mins_int:02d}m",
            'weekly_hours_float': round(total_weekly_hours, 2),
            'weekly_target_hours_formatted': f"{target_hours_int:02d}h {target_mins_int:02d}m",
            'weekly_target_hours_float': round(weekly_target_hours, 2),
            'week_range_label': week_range_label,
            'is_current_week': (start_of_week <= today <= end_of_week),
            'hours_weekly_completed': round(weekly_completed_hours, 6),
        }

    def _enrich_attendance_data(self, employee, data):
        if not employee or not data:
            return data

        user = employee.user_id or employee.env.user
        today = fields.Date.context_today(user)
        # Week starts on Monday
        start_of_week = today - datetime.timedelta(days=today.weekday())
        end_of_week = start_of_week + datetime.timedelta(days=6)

        # Batch resolve full weekly schedule in a single pass (3-4 bulk queries total)
        week_schedules = employee._resolve_schedules_batch(start_of_week, end_of_week)

        data['job_title'] = employee.job_title or (employee.job_id.name if employee.job_id else "") or ""

        try:
            emp_sudo = employee.sudo()
            img_raw = emp_sudo.image_128
            if not img_raw:
                read_res = emp_sudo.read(['image_128'])
                if read_res:
                    img_raw = read_res[0].get('image_128')
            if img_raw:
                img_b64 = img_raw.decode('ascii') if isinstance(img_raw, bytes) else str(img_raw)
                mime = 'image/jpeg' if img_b64.startswith('/9j/') else 'image/png'
                data['employee_avatar'] = f"data:{mime};base64,{img_b64}"
            else:
                data['employee_avatar'] = ""
        except Exception:
            data['employee_avatar'] = ""
        
        # Resolve exact physical location badge (Branch for branch staff, exact directorate/division for HO)
        ou = employee.default_operating_unit_id
        dept = employee.department_id
        unit_type = getattr(ou, 'work_unit_type', False) if ou else False

        if ou and unit_type == 'branch':
            location_label = ou.name
        elif ou and unit_type in ('head_office', 'head_offices', 'ho'):
            if ou.name and ou.name.lower() not in ('head office', 'head_office', 'ho'):
                location_label = ou.name
            elif dept and dept.name and dept.name.lower() not in ('head office', 'head_office', 'ho'):
                location_label = dept.name
            else:
                location_label = ou.name or "Head Office"
        elif ou:
            location_label = ou.name
        elif dept:
            location_label = dept.name
        else:
            location_label = ""

        data['department_name'] = location_label
        data['operating_unit_name'] = ou.name if ou else ""
        data['shift_info'] = dict(week_schedules.get(today, employee._get_employee_shift_info(target_date=today)) or {})
        active_del = employee._get_active_delegation(target_date=today) if hasattr(employee, '_get_active_delegation') else False
        if active_del:
            data['shift_info']['is_delegated'] = True
            data['shift_info']['delegation_info'] = (
                f"Delegated to {active_del.delegate_id.name or 'another employee'} "
                f"({active_del.start_date} to {active_del.end_date})"
            )
        cfg = employee._get_attendance_config_params()

        # Month calculation
        start_of_month = today.replace(day=1)
        if today.month == 12:
            next_month = today.replace(year=today.year + 1, month=1, day=1)
        else:
            next_month = today.replace(month=today.month + 1, day=1)
        end_of_month = next_month - datetime.timedelta(days=1)

        search_start_date = min(start_of_week, start_of_month) - datetime.timedelta(days=1)
        search_end_date = max(end_of_week, end_of_month) + datetime.timedelta(days=1)

        tz_name = user.tz or employee.env.user.tz or (employee.resource_calendar_id and employee.resource_calendar_id.tz) or 'Africa/Nairobi'
        try:
            local_tz = pytz.timezone(tz_name)
        except Exception:
            local_tz = pytz.timezone('Africa/Nairobi')

        search_start_utc = local_tz.localize(
            datetime.datetime.combine(search_start_date, datetime.time.min)
        ).astimezone(pytz.utc).replace(tzinfo=None)
        search_end_utc = local_tz.localize(
            datetime.datetime.combine(search_end_date, datetime.time.max)
        ).astimezone(pytz.utc).replace(tzinfo=None)

        attendances = employee.env['hr.attendance'].sudo().search([
            ('employee_id', '=', employee.id),
            ('check_in', '>=', search_start_utc),
            ('check_in', '<=', search_end_utc)
        ], order='check_in asc')

        total_monthly_hours = 0.0
        today_completed_hours = 0.0
        monthly_completed_hours = 0.0

        for att in attendances:
            check_in_local_dt = fields.Datetime.context_timestamp(employee, att.check_in)
            check_in_local_date = check_in_local_dt.date()

            in_month = (start_of_month <= check_in_local_date <= end_of_month)
            is_today_att = (check_in_local_date == today)

            if att.check_out:
                duration = att.worked_hours or 0.0
                if is_today_att:
                    today_completed_hours += duration
                if in_month:
                    monthly_completed_hours += duration
                    total_monthly_hours += duration
            else:
                now_dt = fields.Datetime.context_timestamp(employee, fields.Datetime.now())
                live_ref_dt = att.check_in if (att.check_in_status == 'Normal' and att.check_in) else (att.actual_check_in or att.check_in)
                live_start_dt = fields.Datetime.context_timestamp(employee, live_ref_dt)

                shift_end_f = att.shift_end_float
                if not shift_end_f:
                    att_date = live_start_dt.date()
                    s_info = week_schedules.get(att_date) or employee._get_employee_shift_info(target_date=att_date)
                    shift_end_f = s_info.get('end_time', 17.0) if s_info else 17.0
                    shift_start_f = s_info.get('start_time', 8.0) if s_info else 8.0
                else:
                    shift_start_f = att.shift_start_float or 8.0

                is_overnight = (shift_end_f <= shift_start_f)
                shift_end_utc = employee._float_to_utc_datetime(shift_end_f, live_start_dt, is_next_day=is_overnight)
                shift_end_local = fields.Datetime.context_timestamp(employee, shift_end_utc)

                effective_now = min(now_dt, shift_end_local)
                if effective_now >= live_start_dt:
                    duration = max(0.0, (effective_now - live_start_dt).total_seconds() / 3600.0)
                else:
                    duration = 0.0

                if in_month:
                    total_monthly_hours += duration

        # Populate structured weekly breakdown
        wk_breakdown = self._build_weekly_breakdown(employee, target_date=today)
        data.update(wk_breakdown)

        mo_hours_int = int(total_monthly_hours)
        mo_mins_int = int(round((total_monthly_hours - mo_hours_int) * 60))
        data['monthly_hours_formatted'] = f"{mo_hours_int:02d}h {mo_mins_int:02d}m"
        data['monthly_hours_float'] = round(total_monthly_hours, 2)

        # Send completed hours as float hours so JS can format live timer accurately
        data['hours_today_completed'] = round(today_completed_hours, 6)
        data['hours_monthly_completed'] = round(monthly_completed_hours, 6)
        data['hours_today'] = round(today_completed_hours, 6)

        # Determine real-time check-in state directly from active open attendance record
        open_att = employee.env['hr.attendance'].sudo().search([
            ('employee_id', '=', employee.id),
            ('check_out', '=', False)
        ], order='check_in desc', limit=1)

        if open_att and open_att.check_in:
            data['attendance_state'] = 'checked_in'
            # For Normal check-in snapped to official shift start, timer starts from official check_in
            live_check_in = open_att.check_in if (open_att.check_in_status == 'Normal' and open_att.check_in) else (open_att.actual_check_in or open_att.check_in)
            data['check_in_raw'] = fields.Datetime.to_string(live_check_in).replace(' ', 'T') + 'Z'
            check_in_local = fields.Datetime.context_timestamp(employee, open_att.check_in)
            data['check_in_time_str'] = check_in_local.strftime('%I:%M %p')

            # Calculate and pass shift_end_raw so frontend freezes counter as well
            shift_end_f = open_att.shift_end_float
            if not shift_end_f:
                check_in_date = check_in_local.date()
                s_info = week_schedules.get(check_in_date) or employee._get_employee_shift_info(target_date=check_in_date)
                shift_end_f = s_info.get('end_time', 17.0) if s_info else 17.0
                shift_start_f = s_info.get('start_time', 8.0) if s_info else 8.0
            else:
                shift_start_f = open_att.shift_start_float or 8.0

            is_overnight = (shift_end_f <= shift_start_f)
            shift_end_utc = employee._float_to_utc_datetime(shift_end_f, check_in_local, is_next_day=is_overnight)
            data['shift_end_raw'] = fields.Datetime.to_string(shift_end_utc).replace(' ', 'T') + 'Z'

            # Dynamic Shift Punctuality Check (Shift-Specific)
            check_in_date = check_in_local.date()
            shift_info = week_schedules.get(check_in_date) or employee._get_employee_shift_info(target_date=check_in_date)
            shift_start = shift_info.get('start_time', 8.0) if shift_info else 8.0
            grace_time = cfg.get('checkin_grace_period', cfg.get('grace_time', 0.25))
            grace_mins = int(round(grace_time * 60.0))
            normal_cutoff = shift_start + (grace_mins / 60.0) + (59.999 / 3600.0)

            check_in_float = check_in_local.hour + (check_in_local.minute / 60.0) + (check_in_local.second / 3600.0)
            data['check_in_status'] = open_att.check_in_status or ('Late' if check_in_float > normal_cutoff else 'Normal')
        else:
            data['attendance_state'] = 'checked_out'
            data['check_in_raw'] = False
            data['check_in_time_str'] = False
            data['check_in_status'] = False
            data['shift_end_raw'] = False

        # Dual-Session Status Breakdown for Today
        now_dt = fields.Datetime.context_timestamp(employee, fields.Datetime.now())
        current_float = now_dt.hour + (now_dt.minute / 60.0) + (now_dt.second / 3600.0)
        today_shift = week_schedules.get(today) or employee._get_employee_shift_info(target_date=today)
        has_lunch = today_shift.get('has_lunch_break', False) if today_shift else False

        today_start_utc = local_tz.localize(datetime.datetime.combine(today, datetime.time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        today_end_utc = local_tz.localize(datetime.datetime.combine(today, datetime.time.max)).astimezone(pytz.utc).replace(tzinfo=None)

        today_atts = employee.env['hr.attendance'].sudo().search([
            ('employee_id', '=', employee.id),
            ('check_in', '>=', today_start_utc),
            ('check_in', '<=', today_end_utc)
        ], order='check_in asc')

        sessions_info = []
        if today_shift and today_shift.get('is_on_leave') and not today_shift.get('is_half_day_leave'):
            l_name = today_shift.get('leave_name', 'Time Off')
            badge_prefix = "Public Holiday" if today_shift.get('is_public_holiday') else "Approved Time Off"
            sessions_info = [
                {
                    'session_name': 'Morning Session',
                    'icon': 'fa-sun-o',
                    'time_range': '08:00 - 12:00',
                    'status': 'leave',
                    'badge': f"{badge_prefix} ({l_name})"
                },
                {
                    'session_name': 'Afternoon Session',
                    'icon': 'fa-cloud-sun-o',
                    'time_range': '13:00 - 17:00',
                    'status': 'leave',
                    'badge': f"{badge_prefix} ({l_name})"
                }
            ]
        elif has_lunch and not today_shift.get('is_day_off'):
            m_start = today_shift.get('start_time', 8.0)
            m_end = today_shift.get('lunch_out_time', 12.0)
            a_start = m_end + today_shift.get('lunch_duration', 1.0)
            a_end = today_shift.get('end_time', 17.0)

            enable_checkin_restriction = employee.env['ir.config_parameter'].sudo().get_param(
                'hr_attendance.enable_checkin_restriction', 'False').lower() in ('true', '1')
            dead_time = float(employee.env['ir.config_parameter'].sudo().get_param('hr_attendance.dead_time', 0.50))
            checkin_grace = float(employee.env['ir.config_parameter'].sudo().get_param('hr_attendance.checkin_grace_period', 0.25))
            checkin_buffer = float(employee.env['ir.config_parameter'].sudo().get_param('hr_attendance.checkin_buffer', 0.50))

            grace_mins = int(round(checkin_grace * 60.0))
            dead_mins = int(round(dead_time * 60.0))
            m_cutoff = m_start + ((grace_mins + dead_mins) / 60.0) + (59.999 / 3600.0)
            a_cutoff = a_start + (dead_mins / 60.0) + (59.999 / 3600.0)

            def _att_in_hour(a):
                if not a.check_in:
                    return 0.0
                ts = fields.Datetime.context_timestamp(employee, a.check_in)
                return ts.hour + ts.minute / 60.0 + ts.second / 3600.0

            # Morning Session Check
            m_att = today_atts.filtered(lambda a: (a.shift_end_float and a.shift_end_float <= (m_end + 0.1)) or (a.check_in and _att_in_hour(a) < (m_end - 0.01)))
            if m_att:
                m_att = m_att[0]
                if m_att.check_out:
                    m_status = 'completed'
                    m_badge = f"Completed ({m_att.worked_hours:.2f}h)"
                else:
                    m_status = 'active'
                    m_badge = "Active (Shift Ended)" if current_float >= m_end else "Active (Live)"
            else:
                if not enable_checkin_restriction:
                    if current_float < (m_start - checkin_buffer):
                        m_status = 'upcoming'
                        m_badge = "Upcoming"
                    elif current_float >= m_end:
                        m_status = 'absent'
                        m_badge = "Absent (Missed)"
                    else:
                        m_status = 'ready'
                        m_badge = "Ready to Check In"
                else:
                    if current_float < (m_start - checkin_buffer):
                        m_status = 'upcoming'
                        m_badge = "Upcoming"
                    elif current_float <= m_cutoff:
                        m_status = 'ready'
                        m_badge = "Ready to Check In"
                    elif current_float > m_cutoff and current_float < m_end:
                        m_status = 'absent'
                        m_badge = "Window Closed (Missed)"
                    else:
                        m_status = 'absent'
                        m_badge = "Absent (Missed)"

            # Afternoon Session Check (opens 15 minutes before afternoon shift start)
            lunch_gap = max(0.0, a_start - m_end)
            max_buf = min(0.25, lunch_gap / 2.0 if lunch_gap > 0 else 0.0)
            a_buffer_start = max(m_end, a_start - max_buf)

            a_att = today_atts.filtered(lambda a: (a.shift_start_float and a.shift_start_float >= (m_end - 0.1)) or (a.check_in and _att_in_hour(a) >= (m_end - 0.01)))
            if a_att:
                a_att = a_att[0]
                if a_att.check_out:
                    a_status = 'completed'
                    a_badge = f"Completed ({a_att.worked_hours:.2f}h)"
                else:
                    a_status = 'active'
                    a_badge = "Active (Shift Ended)" if current_float >= a_end else "Active (Live)"
            else:
                if current_float < a_buffer_start:
                    a_status = 'upcoming'
                    a_badge = "Upcoming"
                elif not enable_checkin_restriction:
                    if current_float >= a_end:
                        a_status = 'absent'
                        a_badge = "Absent (Missed)"
                    elif m_status == 'active':
                        a_status = 'ready'
                        a_badge = "Ready to Transition"
                    else:
                        a_status = 'ready'
                        a_badge = "Ready to Check In"
                else:
                    if current_float <= a_cutoff:
                        if m_status == 'active':
                            a_status = 'ready'
                            a_badge = "Ready to Transition"
                        else:
                            a_status = 'ready'
                            a_badge = "Ready to Check In"
                    elif current_float > a_cutoff and current_float < a_end:
                        a_status = 'absent'
                        a_badge = "Window Closed (Missed)"
                    else:
                        a_status = 'absent'
                        a_badge = "Absent (Missed)"

            m_start_fmt = f"{int(m_start):02d}:{int(round((m_start % 1) * 60)):02d}"
            m_end_fmt = f"{int(m_end):02d}:{int(round((m_end % 1) * 60)):02d}"
            a_start_fmt = f"{int(a_start):02d}:{int(round((a_start % 1) * 60)):02d}"
            a_end_fmt = f"{int(a_end):02d}:{int(round((a_end % 1) * 60)):02d}"

            sessions_info = [
                {
                    'session_name': 'Morning Session',
                    'icon': 'fa-sun-o',
                    'time_range': f"{m_start_fmt} - {m_end_fmt}",
                    'status': m_status,
                    'badge': m_badge
                },
                {
                    'session_name': 'Afternoon Session',
                    'icon': 'fa-cloud-sun-o',
                    'time_range': f"{a_start_fmt} - {a_end_fmt}",
                    'status': a_status,
                    'badge': a_badge
                }
            ]
        elif not today_shift.get('is_day_off'):
            # Single Session (e.g. Saturday Half Day or Continuous Shift)
            s_start = today_shift.get('start_time', 8.0)
            s_end = today_shift.get('end_time', 12.0)
            enable_checkin_restriction = employee.env['ir.config_parameter'].sudo().get_param(
                'hr_attendance.enable_checkin_restriction', 'False').lower() in ('true', '1')
            dead_time = float(employee.env['ir.config_parameter'].sudo().get_param('hr_attendance.dead_time', 0.50))
            checkin_grace = float(employee.env['ir.config_parameter'].sudo().get_param('hr_attendance.checkin_grace_period', 0.25))
            checkin_buffer = float(employee.env['ir.config_parameter'].sudo().get_param('hr_attendance.checkin_buffer', 0.50))
            grace_mins = int(round(checkin_grace * 60.0))
            dead_mins = int(round(dead_time * 60.0))
            s_cutoff = s_start + ((grace_mins + dead_mins) / 60.0) + (59.999 / 3600.0)

            if open_att:
                s_status = 'active'
                s_badge = "Active (Live)"
            elif today_atts:
                latest = today_atts[-1]
                if latest.check_out:
                    s_status = 'completed'
                    s_badge = f"Completed ({latest.worked_hours:.2f}h)"
                else:
                    s_status = 'active'
                    s_badge = "Active (Live)"
            else:
                if not enable_checkin_restriction:
                    if current_float < (s_start - checkin_buffer):
                        s_status = 'upcoming'
                        s_badge = "Upcoming"
                    elif current_float >= s_end:
                        s_status = 'absent'
                        s_badge = "Absent (Missed)"
                    else:
                        s_status = 'ready'
                        s_badge = "Ready to Check In"
                else:
                    if current_float < (s_start - checkin_buffer):
                        s_status = 'upcoming'
                        s_badge = "Upcoming"
                    elif current_float <= s_cutoff:
                        s_status = 'ready'
                        s_badge = "Ready to Check In"
                    elif current_float > s_cutoff and current_float < s_end:
                        s_status = 'absent'
                        s_badge = "Window Closed (Missed)"
                    else:
                        s_status = 'absent'
                        s_badge = "Absent (Missed)"

            is_saturday = bool(today and today.weekday() == 5)
            shift_is_exception = bool(today_shift.get('is_custom_exception'))

            if is_saturday and not shift_is_exception and (s_end <= 12.0 or (s_end - s_start) <= 5.0):
                s_name = 'Saturday Half Day'
            else:
                s_name = today_shift.get('name') or 'Scheduled Shift'
            s_start_fmt = f"{int(s_start):02d}:{int(round((s_start % 1) * 60)):02d}"
            s_end_fmt = f"{int(s_end):02d}:{int(round((s_end % 1) * 60)):02d}"
            sessions_info = [
                {
                    'session_name': s_name,
                    'icon': 'fa-clock-o',
                    'time_range': f"{s_start_fmt} - {s_end_fmt}",
                    'status': s_status,
                    'badge': s_badge
                }
            ]
        data['today_sessions'] = sessions_info

        # Determine whether all required sessions for today have been completed
        if has_lunch and not today_shift.get('is_day_off'):
            is_workday_completed = bool(a_att and a_att[0].check_out and not open_att)
        elif not today_shift.get('is_day_off'):
            is_workday_completed = bool(today_atts and any(att.check_out for att in today_atts) and not open_att)
        else:
            is_workday_completed = False

        data['is_workday_completed'] = is_workday_completed

        return data

    @http.route('/custom_hr_attendance/my_attendance_data', type='jsonrpc', auth='user', readonly=True)
    def my_attendance_data(self):
        """Read-only snapshot for the current user's employee."""
        employee = request.env.user.employee_id
        res = HrAttendance._get_employee_info_response(employee)
        return self._enrich_attendance_data(employee, res)

    @http.route('/custom_hr_attendance/get_weekly_breakdown', type='jsonrpc', auth='user', readonly=True)
    def get_weekly_breakdown(self, week_offset=0):
        """Fetch weekly attendance breakdown for a given week offset (e.g. 0=current, -1=last week)."""
        employee = request.env.user.employee_id
        if not employee:
            return {'error': 'No linked employee found'}
        user = employee.user_id or employee.env.user
        today = fields.Date.context_today(user)
        target_date = today + datetime.timedelta(weeks=int(week_offset or 0))
        return self._build_weekly_breakdown(employee, target_date=target_date)

    @http.route('/custom_hr_attendance/my_attendance_toggle', type='jsonrpc', auth='user')
    def my_attendance_toggle(self, latitude=False, longitude=False):
        """Check the current user's employee in or out instantly with tailored greetings/goodbyes."""
        employee = request.env.user.employee_id
        if not employee:
            return {'error': 'No linked employee found'}

        # Execute attendance action
        employee._attendance_action_change()
        
        # Enrich and prepare response payload
        res = HrAttendance._get_employee_info_response(employee)
        enriched = self._enrich_attendance_data(employee, res)

        # Build personalized greeting / goodbye confirmation payload
        now_dt = fields.Datetime.context_timestamp(employee, fields.Datetime.now())
        emp_name = employee.name or "Colleague"
        first_name = emp_name.split()[0] if emp_name else "Colleague"
        current_time_str = now_dt.strftime('%I:%M %p')
        current_hour = now_dt.hour
        shift_info = enriched.get('shift_info') or {}
        has_lunch = bool(shift_info.get('has_lunch'))
        lunch_start_float = shift_info.get('lunch_start', 12.0)
        lunch_end_float = shift_info.get('lunch_end', 13.0)

        def _fmt_h(val):
            if val is None:
                return "--:--"
            h = int(val)
            m = int(round((val - h) * 60))
            if m >= 60:
                h += 1
                m = 0
            h12 = h % 12 or 12
            period = "AM" if h < 12 else "PM"
            return f"{h12:02d}:{m:02d} {period}"

        action_type = getattr(employee, '_last_attendance_action', None)
        if not action_type:
            action_type = 'check_in' if enriched.get('attendance_state') == 'checked_in' else 'check_out'

        if action_type == 'dual_transition':
            # 1-Click Dual Transition (Late Lunch Force Checkout + Afternoon Check-In)
            notif_title = f"Welcome Back, {first_name}!"
            notif_subtitle = f"Checked In at {current_time_str} • Afternoon Shift"
            notif_msg = "Morning session finalized at lunch. Afternoon shift is active."
            notif_icon = "fa-check"
            badge_style = "width: 52px; height: 52px; background: #eff6ff; color: #2563eb;"
            btn_text = "Continue"

        elif action_type == 'jit_auto_heal_checkin':
            notif_title = f"Welcome, {first_name}!"
            notif_subtitle = f"Checked In at {current_time_str}"
            notif_msg = "Previous unclosed shift was finalized automatically."
            notif_icon = "fa-check"
            badge_style = "width: 52px; height: 52px; background: #eff6ff; color: #2563eb;"
            btn_text = "Continue"

        elif action_type == 'check_out':
            # Check if this checkout is for lunch break or end of day
            h_today = enriched.get('hours_today') or enriched.get('hours_today_completed') or 0.0
            if h_today > 0:
                h_int = int(h_today)
                m_int = int(round((h_today - h_int) * 60))
                hours_str = f"Total: {h_int:02d}h {m_int:02d}m"
            else:
                hours_str = ""

            # If shift has lunch and checkout occurs around lunch time (before 2:00 PM / 14:00)
            if has_lunch and current_hour < 14:
                lunch_gap = max(0.0, lunch_end_float - lunch_start_float)
                max_afternoon_buf = min(0.25, lunch_gap / 2.0 if lunch_gap > 0 else 0.0)
                afternoon_buffer_start = lunch_end_float - max_afternoon_buf
                return_window_str = _fmt_h(afternoon_buffer_start)
                notif_title = "Lunch Break Started"
                notif_subtitle = f"Checked Out at {current_time_str}"
                notif_msg = f"Enjoy your lunch! ERP modules are locked during lunch break. Afternoon check-in opens at {return_window_str}."
                notif_icon = "fa-cutlery"
                badge_style = "width: 52px; height: 52px; background: #fffbeb; color: #d97706;"
                btn_text = "Enjoy Lunch"
            else:
                notif_title = f"Goodbye, {first_name}!"
                notif_subtitle = f"Checked Out at {current_time_str} • {hours_str}" if hours_str else f"Checked Out at {current_time_str}"
                notif_msg = "Have a wonderful and restful evening!"
                notif_icon = "fa-check"
                badge_style = "width: 52px; height: 52px; background: #f8fafc; color: #0f172a;"
                btn_text = "Done"

        else:
            # Regular Check-In
            if has_lunch and current_hour >= 12:
                # Afternoon Check-in
                notif_title = f"Welcome Back, {first_name}!"
                notif_subtitle = f"Checked In at {current_time_str} • Afternoon Shift"
                notif_msg = "Have a productive afternoon session!"
                notif_icon = "fa-check"
                badge_style = "width: 52px; height: 52px; background: #dcfce7; color: #16a34a;"
                btn_text = "Continue"
            elif current_hour < 12:
                # Morning Check-in
                notif_title = f"Good Morning, {first_name}!"
                notif_subtitle = f"Checked In at {current_time_str}"
                notif_msg = "Have a productive and successful day ahead!"
                notif_icon = "fa-check"
                badge_style = "width: 52px; height: 52px; background: #dcfce7; color: #16a34a;"
                btn_text = "Continue"
            else:
                # Evening / Night shift Check-in
                notif_title = f"Good Evening, {first_name}!"
                notif_subtitle = f"Checked In at {current_time_str} • Night Shift"
                notif_msg = "Have a safe and productive night!"
                notif_icon = "fa-check"
                badge_style = "width: 52px; height: 52px; background: #dcfce7; color: #16a34a;"
                btn_text = "Continue"

        # Update session immediately so ERP gate recognizes check-in state in real time
        now_ts = time.time()
        is_now_checked_in = (enriched.get('attendance_state') == 'checked_in')
        if getattr(request, 'session', None):
            request.session['attendance_checked_in'] = is_now_checked_in
            request.session['attendance_gate_checked_at'] = now_ts

        enriched['notification'] = {
            'title': notif_title,
            'subtitle': notif_subtitle,
            'message': notif_msg,
            'icon': notif_icon,
            'badge_style': badge_style,
            'button_text': btn_text,
            'type': 'success',
        }
        return enriched

    @http.route('/custom_hr_attendance/get_settings', type='jsonrpc', auth='user', readonly=True)
    def get_settings(self):
        """Return current attendance config parameters and whether the user is an attendance admin."""
        params = request.env['ir.config_parameter'].sudo()
        is_admin = request.env.user.has_group('hr_attendance.group_hr_attendance_manager') or request.env.user.has_group('base.group_system')


        def _bool(key, default=True):
            val = params.get_param(key)
            if val is False or val is None:
                return default
            return val.lower() in ('true', '1', 'yes')

        def _float(key, default=0.0):
            val = params.get_param(key)
            if val is False or val is None or val == '':
                return default
            try:
                return float(val)
            except (ValueError, TypeError):
                return default

        def _int(key, default=0):
            val = params.get_param(key)
            if val is False or val is None or val == '':
                return default
            try:
                return int(val)
            except (ValueError, TypeError):
                return default

        return {
            'is_admin': is_admin,
            'settings': {
                'enable_checkin_restriction': _bool('hr_attendance.enable_checkin_restriction', False),
                'enable_checkin_grace': _bool('hr_attendance.enable_checkin_grace', False),
                'checkin_grace_period': _float('hr_attendance.checkin_grace_period', 0.0),
                'enable_checkout_restriction': _bool('hr_attendance.enable_checkout_restriction', True),
                'enable_saturday_halfday': _bool('hr_attendance.enable_saturday_halfday', True),
                'saturday_halfday_district': _bool('hr_attendance.saturday_halfday_district', True),
                'enable_lunch_break': _bool('hr_attendance.enable_lunch_break', True),
                'enable_auto_absence': _bool('hr_attendance.enable_auto_absence', True),
                'enable_checkin_gate': _bool('hr_attendance.enable_checkin_gate', False),
                'morning_time': _float('hr_attendance.morning_time', 8.0),
                'exit_time': _float('hr_attendance.exit_time', 17.0),
                'dead_time': _float('hr_attendance.dead_time', 0.0),
                'checkin_buffer': _float('hr_attendance.checkin_buffer', 1.0),
                'post_shift_grace_hours': _float('hr_attendance.post_shift_grace_hours', 3.0),
                'saturday_exit_time': _float('hr_attendance.saturday_exit_time', 12.0),
                'lunch_out_time': _float('hr_attendance.lunch_out_time', 12.0),
                'lunch_duration': _float('hr_attendance.lunch_duration', 1.0),
                'lunch_grace_time': _float('hr_attendance.lunch_grace_time', 0.25),
                'lateness_hours_violation_threshold': _float('hr_attendance.lateness_hours_violation_threshold', 4.0),
                'lateness_eval_window_months': _int('hr_attendance.lateness_eval_window_months', 3),
                'force_checkout_violation_threshold': _int('hr_attendance.force_checkout_violation_threshold', 2),
            }
        }

    @http.route('/custom_hr_attendance/save_settings', type='jsonrpc', auth='user')
    def save_settings(self, settings=None, env=None):
        """Persist attendance config parameters with strict business validation. Attendance Manager or Admin."""
        if not env:
            try:
                env = request.env
            except Exception:
                env = None

        if not env:
            return {'error': 'No environment context'}

        if not (env.user.has_group('hr_attendance.group_hr_attendance_manager') or env.user.has_group('base.group_system') or env.is_superuser()):
            return {'error': env._('Permission denied: Only Attendance Administrators can modify system configuration.')}

        if not settings:
            return {'error': env._('No settings provided.')}

        params = env['ir.config_parameter'].sudo()

        def _fmt_time(flt):
            total_sec = int(round(float(flt) * 3600.0))
            h = (total_sec % 86400) // 3600
            m = (total_sec % 3600) // 60
            am_pm = 'AM' if (h % 24) < 12 else 'PM'
            h12 = (h % 24) % 12
            if h12 == 0:
                h12 = 12
            return f"{h12:02d}:{m:02d} {am_pm}"

        # Extract current or proposed values for cross-validation
        def _get_val(key, default, val_type=float):
            if key in settings:
                try:
                    return val_type(settings[key])
                except Exception:
                    return default
            raw = params.get_param(f'hr_attendance.{key}')
            if raw is None or raw is False:
                return default
            if val_type == bool:
                return str(raw).lower() in ('true', '1', 'yes')
            try:
                return val_type(raw)
            except Exception:
                return default

        morning_time = _get_val('morning_time', 8.00, float)
        exit_time = _get_val('exit_time', 17.00, float)
        saturday_exit_time = _get_val('saturday_exit_time', 12.00, float)
        lunch_out_time = _get_val('lunch_out_time', 12.00, float)
        lunch_duration = _get_val('lunch_duration', 1.00, float)
        checkin_grace_period = _get_val('checkin_grace_period', 0.25, float)
        dead_time = _get_val('dead_time', 0.33, float)
        checkin_buffer = _get_val('checkin_buffer', 0.50, float)

        enable_checkin_grace = _get_val('enable_checkin_grace', True, bool)
        enable_checkin_restriction = _get_val('enable_checkin_restriction', False, bool)
        enable_lunch_break = _get_val('enable_lunch_break', False, bool)
        enable_saturday_halfday = _get_val('enable_saturday_halfday', True, bool)

        # 1. Non-negative validation
        for label, val in [
            ('Morning Time', morning_time),
            ('Exit Time', exit_time),
            ('Saturday Exit Time', saturday_exit_time),
            ('Lunch Start Time', lunch_out_time),
            ('Lunch Duration', lunch_duration),
            ('Check-In Grace Period', checkin_grace_period),
            ('Dead Time (Late Tolerance)', dead_time),
            ('Check-In Buffer', checkin_buffer),
        ]:
            if val < 0:
                return {'error': env._("Negative values are not allowed for %s.") % label}

        # 2. Shift bounds
        if morning_time >= exit_time:
            return {
                'error': env._("Morning Start Time (%s) must be earlier than Shift Exit Time (%s).") % (
                    _fmt_time(morning_time), _fmt_time(exit_time)
                )
            }

        grace = checkin_grace_period if enable_checkin_grace else 0.0
        dead = dead_time if enable_checkin_restriction else 0.0
        late_cutoff = morning_time + grace + dead

        if late_cutoff >= exit_time:
            return {
                'error': env._(
                    "Check-In Cutoff window (%s) cannot be equal to or greater than Shift Exit Time (%s)."
                ) % (_fmt_time(late_cutoff), _fmt_time(exit_time))
            }

        # 3. Lunch Break Validations
        if enable_lunch_break:
            if lunch_duration <= 0:
                return {'error': env._("Lunch break duration must be greater than 0.")}

            if lunch_out_time <= morning_time:
                return {
                    'error': env._(
                        "Lunch Start Time (%s) must be strictly after Morning Start Time (%s)."
                    ) % (_fmt_time(lunch_out_time), _fmt_time(morning_time))
                }

            lunch_end_time = lunch_out_time + lunch_duration
            if lunch_end_time >= exit_time:
                return {
                    'error': env._(
                        "Lunch End Time (%s) must be before Shift Exit Time (%s)."
                    ) % (_fmt_time(lunch_end_time), _fmt_time(exit_time))
                }

            if late_cutoff >= lunch_out_time:
                return {
                    'error': env._(
                        "Morning Check-in Cutoff window (%s) cannot reach or exceed Lunch Start Time (%s). "
                        "Please adjust Morning Start Time, Grace/Tolerance, or Lunch Start Time."
                    ) % (_fmt_time(late_cutoff), _fmt_time(lunch_out_time))
                }

        # 4. Saturday Shift Validations
        if enable_saturday_halfday:
            if saturday_exit_time <= morning_time:
                return {
                    'error': env._(
                        "Saturday Exit Time (%s) must be after Morning Start Time (%s)."
                    ) % (_fmt_time(saturday_exit_time), _fmt_time(morning_time))
                }
            if late_cutoff >= saturday_exit_time:
                return {
                    'error': env._(
                        "Saturday Check-in Cutoff window (%s) cannot reach or exceed Saturday Exit Time (%s)."
                    ) % (_fmt_time(late_cutoff), _fmt_time(saturday_exit_time))
                }

        bool_keys = [
            'enable_checkin_restriction', 'enable_checkin_grace', 'enable_checkout_restriction',
            'enable_saturday_halfday', 'saturday_halfday_district',
            'enable_lunch_break', 'enable_auto_absence', 'enable_checkin_gate',
        ]
        float_keys = [
            'morning_time', 'exit_time', 'checkin_grace_period', 'dead_time', 'checkin_buffer',
            'post_shift_grace_hours', 'saturday_exit_time',
            'lunch_out_time', 'lunch_duration', 'lunch_grace_time',
            'lateness_hours_violation_threshold'
        ]
        int_keys = [
            'lateness_eval_window_months', 'force_checkout_violation_threshold'
        ]
        for key in bool_keys:
            if key in settings:
                params.set_param(f'hr_attendance.{key}', str(bool(settings[key])))
        for key in float_keys:
            if key in settings:
                params.set_param(f'hr_attendance.{key}', str(round(float(settings[key]), 4)))
        for key in int_keys:
            if key in settings:
                params.set_param(f'hr_attendance.{key}', str(int(settings[key])))
        request.env.registry.clear_cache()
        return {'status': 'success'}

