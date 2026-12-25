# -*- coding: utf-8 -*-
{
    'name': 'Audit Trail (CBS-Style)',
    'version': '19.0.2.0.0',
    'category': 'Tools',
    'summary': 'Bunna Bank Audit Trail — log retention, consolidated reporting, cron history, module lifecycle, privacy gate & profile validation',
    'description': """
        CBS-style Audit Trail & Compliance Suite for Odoo 19
        ======================================================
        - Tracks Create / Write / Unlink on configured models
        - Log Retention Policy (manual & daily cron) + immutable Audit History (audit.log.archive)
        - Consolidated Audit Report (SQL UNION ALL + PDF & Excel .xlsx with Bunna Bank headers)
        - Audit Cron Management & Execution History (audit.cron.history)
        - Module Lifecycle Auditing (ir.module.module install/upgrade/uninstall persisting across registry reloads)
        - First-Login User Privacy Policy Acceptance gate & compliance log
        - Employee Profile Data Validation Confirmation + Odoo Chat notifications + status views
        - Bunna Bank coffee-themed Dashboard & clean high-visibility end-user UI
    """,
    'author': 'Bunna Bank S.C.',
    'depends': ['base', 'mail', 'hr', 'web'],
    'data': [
        'security/audit_security.xml',
        'security/ir.model.access.csv',
        'data/audit_rule_data.xml',
        'data/audit_cron_data.xml',
        'data/audit_faq_data.xml',
        'views/audit_log_views.xml',
        'views/audit_log_archive_views.xml',
        'views/audit_log_unified_report_views.xml',
        'views/audit_report_wizard_views.xml',
        'views/audit_cron_views.xml',
        'views/audit_privacy_acceptance_views.xml',
        'views/audit_profile_confirmation_views.xml',
        'views/audit_archived_record_views.xml',
        'views/audit_delete_policy_views.xml',
        'views/audit_module_access_policy_views.xml',
        'views/audit_rule_views.xml',
        'views/audit_dashboard_views.xml',
        'views/audit_help_views.xml',
        'views/audit_login_lock_views.xml',
        'views/audit_config_views.xml',
        'views/audit_faq_views.xml',
        'views/audit_portal_templates.xml',
        'views/audit_menu.xml',
        'reports/audit_consolidated_report.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'audit_trail/static/src/scss/audit_dashboard.scss',
            'audit_trail/static/src/js/audit_dashboard.js',
            'audit_trail/static/src/js/audit_help.js',
            'audit_trail/static/src/js/user_profile_menu.js',
            'audit_trail/static/src/xml/audit_dashboard.xml',
            'audit_trail/static/src/xml/audit_help.xml',
            'audit_trail/static/src/access_denied/access_denied.js',
            'audit_trail/static/src/access_denied/access_denied.xml',
            'audit_trail/static/src/access_denied/access_denied.scss',
            'audit_trail/static/src/access_denied/access_denied_handler.js',
        ],
    },
    'installable': True,
    'auto_install': False,
    'license': 'LGPL-3',
    'post_init_hook': 'post_init_hook',
}
