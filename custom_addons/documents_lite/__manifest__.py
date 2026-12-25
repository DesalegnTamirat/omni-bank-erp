{
    'name': 'Bunna Documents Lite',
    'version': '19.0.1.2.0',
    'category': 'Productivity/Documents',
    'summary': 'Folders with access rules, tags, versions and auto-filing of attachments for company documents.',
    'description': """
Documents for Odoo Community
============================

* Folder tree with read / write access per user and group, inherited by sub-folders and enforced by record rules.
* Tags, full-text search on name, tags, description and file contents.
* Multi-file drag-and-drop upload, kanban with thumbnails, list view, preview of images, PDF, text, audio and video.
* Version history: replacing a file keeps the old one, one-click restore.
* Link a document to any record, with a Documents smart button on contacts, products, sales, purchases, projects, tasks, leads, invoices and employees when those apps are installed.
* Two roles: Admin (upload, edit, disable, manage folders, tags, rules and document restrictions) and read-only Viewer (browse and preview, honouring the allow-download and password settings).
* Rules that auto-file chatter attachments into folders.
""",
    'author': 'EAD Team',
    'support': 'support@viyuginfotech.com',
    'website': 'https://viyuginfotech.com',
    'license': 'LGPL-3',
    'depends': ['mail', 'attachment_indexation', 'hr', 'hr_employee_custom'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'security/dms_rules.xml',
        'data/dms_data.xml',
        'wizard/dms_upload_wizard_views.xml',
        'views/dms_folder_views.xml',
        'views/dms_document_views.xml',
        'views/dms_rule_views.xml',
        'views/dms_config_settings_views.xml',
        'views/res_config_settings_views.xml',
        'views/menus.xml',
    ],
    'demo': ['demo/dms_demo.xml'],
    'assets': {
        'web.assets_backend': [
            'documents_lite/static/src/**/*',
        ],
    },
    'images': ['static/description/cover.gif'],
    'installable': True,
    'application': True,
}
