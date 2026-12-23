# -*- coding: utf-8 -*-


def post_init_hook(env):
    """
    Post-installation hook:
    1. Removes the string 'False' placeholder from Attendance privilege.
    2. Automatically synchronizes Attendance security groups for all existing users based on
       whether they manage employees.
    """
    # 1. Clear placeholder string 'False' on Attendance privilege
    priv = env.ref('hr_attendance.res_groups_privilege_attendances', raise_if_not_found=False)
    if priv:
        priv.sudo().write({'placeholder': False})

    # 2. Sync attendance groups for all non-share (internal) users
    users = env['res.users'].sudo().search([('share', '=', False)])
    users._sync_attendance_manager_groups()

    # 3. Clean up any remaining mail activities for attendance preapprovals
    try:
        env['mail.activity'].sudo().search([('res_model', '=', 'attendance.preapproval')]).unlink()
    except Exception:
        pass

    # 4. Seed default global shift and policy parameters if not already configured
    params = env['ir.config_parameter'].sudo()
    default_params = {
        'hr_attendance.enable_checkin_restriction': 'False',
        'hr_attendance.enable_checkin_grace': 'False',
        'hr_attendance.enable_checkout_restriction': 'True',
        'hr_attendance.enable_lunch_break': 'True',
        'hr_attendance.enable_checkin_gate': 'False',
        'hr_attendance.enable_saturday_halfday': 'True',
        'hr_attendance.saturday_halfday_district': 'True',
        'hr_attendance.enable_auto_absence': 'True',
        'hr_attendance.morning_time': '8.0',
        'hr_attendance.exit_time': '17.0',
        'hr_attendance.saturday_exit_time': '12.0',
        'hr_attendance.checkin_buffer': '1.0',
        'hr_attendance.checkin_grace_period': '0.0',
        'hr_attendance.dead_time': '0.0',
        'hr_attendance.post_shift_grace_hours': '3.0',
        'hr_attendance.lunch_out_time': '12.0',
        'hr_attendance.lunch_duration': '1.0',
        'hr_attendance.lunch_grace_time': '0.25',
    }
    for key, val in default_params.items():
        if params.get_param(key) in (False, None, ''):
            params.set_param(key, val)

    try:
        env['hr.employee']._get_attendance_config_params.clear_cache(env['hr.employee'])
    except Exception:
        pass

    # 5. Standardize Calendar and Timezone to Africa/Nairobi on fresh installation
    env.cr.execute("""
        UPDATE res_partner
        SET tz = 'Africa/Nairobi'
        WHERE id IN (
            SELECT partner_id
            FROM res_users
            WHERE partner_id IS NOT NULL
        );

        UPDATE res_partner
        SET tz = 'Africa/Nairobi'
        WHERE id IN (
            SELECT work_contact_id
            FROM hr_employee
            WHERE work_contact_id IS NOT NULL
        );

        UPDATE resource_resource
        SET tz = 'Africa/Nairobi';

        UPDATE resource_calendar
        SET tz = 'Africa/Nairobi';

        UPDATE resource_resource r
        SET calendar_id = COALESCE(
            (SELECT c.resource_calendar_id FROM res_company c WHERE c.id = r.company_id),
            1
        )
        WHERE r.calendar_id IS NULL;
    """)
