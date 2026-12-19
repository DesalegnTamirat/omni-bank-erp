# -*- coding: utf-8 -*-
{
    'name': 'Role Management',
    'version': '19.0.2.1.0',
    'author': 'Custom / Internal',
    'summary': 'Role Module: automatically grant and revoke application roles based on employee structure and criteria',
    'description': """
Automatically grants and revokes security-group roles based on configurable
criteria drawn from the employee hierarchy and organization structure.

Targeting Options:
  • Specific Employees / Individuals
  • Specific Departments
  • Specific Job Positions
  • Specific Operating Units (Branches / Work Units)
  • Specific Job Grades
  • Managerial / Coaching Hierarchy (Coach, Direct Manager, Department Manager, OU Manager)
  • Default Base Roles for All Active Employees
  • Custom Odoo Domain Filter

Features:
  • Multi-Role Support: Select multiple roles from different modules per rule
  • High-Performance Simulation & Preview: See exact list of employees to grant or revoke before applying live
  • Real-time triggers on employee changes & Cron scheduler
  • Full audit log history and auto-granted user tracking
  • Access dashboard: employees with access per module
  • Rules are created explicitly (Create Rule) and archived, never deleted
""",
    'category': 'Human Resources',
    'sequence': 90,
    'depends': ['hr', 'hr_employee_custom', 'mail'],
    'data': [
        'security/role_management_security.xml',
        'security/ir.model.access.csv',
        'data/cron.xml',
        'views/role_bundle_views.xml',
        'views/rule_views.xml',
        'views/temporary_role_views.xml',
        'views/log_views.xml',
        'views/notification_config_views.xml',
        'views/security_management_views.xml',
        'views/dashboard_views.xml',
        'wizard/config_views.xml',
        'wizard/preview_views.xml',
        'wizard/role_assign_views.xml',
        'wizard/offboard_views.xml',
        'wizard/dashboard_date_views.xml',
        'wizard/user_status_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'role_management/static/src/scss/chat_apps_menu_fix.scss',
            'role_management/static/src/scss/role_dashboard.scss',
            'role_management/static/src/js/chat_apps_menu_fix.js',
            'role_management/static/src/js/role_crud_toast.js',
        ],
    },
    'license': 'LGPL-3',
    'installable': True,
    'application': True,
}