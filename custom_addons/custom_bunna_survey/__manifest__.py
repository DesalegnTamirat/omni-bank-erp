{
    'name': 'Bunna Survey',
    'version': '19.0.1.0.0',
    'category': 'Marketing/Surveys',
    'summary': 'Audience targeting, assignment, notifications, closure, response management '
               'and anonymous feedback on top of Odoo Survey',
    'author': 'Bunna',
    'license': 'LGPL-3',
    'depends': ['survey', 'hr', 'mail', 'portal'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence.xml',
        'data/mail_template.xml',
        'data/ir_cron.xml',
        'data/feedback_data.xml',
        'views/survey_survey_views.xml',
        'views/survey_user_input_views.xml',
        'views/question_bank_views.xml',
        'wizard/survey_export_wizard_views.xml',
        'wizard/question_bank_wizard_views.xml',
        'report/survey_executive_report.xml',
        'views/feedback_views.xml',
        'views/feedback_templates.xml',
        'views/survey_templates_bunna.xml',
        'views/menus.xml',
        'views/security_compliance_views.xml',
    ],
    'assets': {
        'survey.survey_assets': [
            'custom_bunna_survey/static/src/scss/bunna_survey_public.scss',
        ],
        'web.assets_backend': [
            'custom_bunna_survey/static/src/scss/bunna_survey_dashboard.scss',
            'custom_bunna_survey/static/src/js/bunna_survey_dashboard.js',
            'custom_bunna_survey/static/src/xml/bunna_survey_dashboard.xml',
        ],
        'web.assets_frontend': [
            'custom_bunna_survey/static/src/scss/bunna_survey_frontend.scss',
        ],
    },
    'installable': True,
    'application': False,
}
