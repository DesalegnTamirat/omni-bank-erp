# -*- coding: utf-8 -*-
{
    'name': 'Bunna Custom Website Module',
    'version': '19.0.1.0.1',
    'summary': 'Adds a dynamic frontend page and custom website menu.',
    'category': 'Website',
    'author': 'EAD Team',
    'depends': ['base', 'web', 'website', 'auth_signup', 'custom_recruitment', 'documents_lite', 'audit_trail'],
    'data': [
        'views/templates.xml',
        'data/website_cleanup_data.xml',
    ],

    'assets': {
        'web.assets_backend': [
            'bunna_custom_web_page/static/src/user_menu_patch.js',
            ('before', 'web/static/src/scss/primary_variables.scss',
             'bunna_custom_web_page/static/src/scss/primary_variables.scss'),
            'bunna_custom_web_page/static/src/scss/website_overrides.scss',
            'bunna_custom_web_page/static/src/xml/navbar_custom.xml',
        ],
        'web._assets_primary_variables': [
            ('after', 'website/static/src/scss/primary_variables.scss',
             'bunna_custom_web_page/static/src/scss/no_google_fonts.scss'),
        ],
        'web.assets_frontend': [
            ('before', 'website/static/src/scss/primary_variables.scss',
             'bunna_custom_web_page/static/src/scss/primary_variables.scss'),
            'bunna_custom_web_page/static/src/scss/website_overrides.scss',
            'bunna_custom_web_page/static/src/js/bunna_web_frontend.js',
        ],
    },

    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}