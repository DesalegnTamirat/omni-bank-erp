# -*- coding: utf-8 -*-
{
    'name': 'Enterprise Integrated KMS & LMS',
    'version': '19.0.2.0.0',
    'category': 'Knowledge & Learning',
    'summary': 'Multi-Company Integrated Knowledge Management System (KMS) and Learning Management System (LMS)',
    'description': """
Bunna Bank S.C. Integrated KMS & LMS Module
============================================
Developed strictly according to the Bunna Bank BRD and Detailed User Journey & Use Case Document.

Key Capabilities:
-----------------
1. Knowledge Management System (KMS):
   - Document Repository: Governed SOPs, policies, manuals, regulatory content with Draft -> Review -> Approved -> Archived workflow.
   - Version Control & Lifecycle Management.
   - Digital Library: Curated reference materials (e-books, whitepapers, research journals) linked directly to LMS courses.
   - Dynamic Traceability: Role-based downloads with dynamic real-time watermarking (Employee ID, Name, Department, Timestamp).
   - Tacit Knowledge Capture: Communities of Practice (CoPs), Expert & Skill Directory, Structured Debrief Sessions, Lessons Learned.
   - Mentoring and Knowledge Transfer Tracking between experienced staff and new joiners.

2. Learning Management System (LMS):
   - Structured Courses & Learning Paths with mandatory completion sequencing.
   - Zero External Dependency: Internal secure video hosting with chunked streaming and anti-skip / fast-forward prevention.
   - Assessment Engine: Timed exams, randomized question pools, attempt limit enforcement, and automatic grading.
   - Certification Management: Automated certificate generation, unique verification serial numbers, and validity monitoring.
   - Dashboard Filtering: Default view restricted to assigned/in-progress courses with separate historical Course Library.
   - Superseded version archiving for audit review only.

3. Cross-Cutting Systems:
   - Unified Gamification: Monthly recognition for 'Best Scorer of the Month' (LMS) and 'Best Contributor of the Month' (KMS).
   - Compliance & Audit Trail: Immutable logging of all view, download, modify, and delete actions.
   - Multi-tier Notifications: In-app chatter, email alerts, supervisor escalation, and deadline reminders.
   - System Configuration: Comprehensive parameters for document governance, learning rules, certificate templates, skill taxonomies, and recognition weights.
    """,
    'author': 'Bunna Bank S.C. / PPDD & IT Wing',
    'website': 'https://www.bunnabanksc.com',
    'license': 'LGPL-3',
    'depends': [
        'base',
        'mail',
        'hr',
        'hr_employee_custom',
        'competency_management',
    ],
    'data': [
        'security/kms_lms_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/gamification_cron.xml',
        'data/kms_lms_initial_config_data.xml',
        'views/kms_document_category_views.xml',
        'views/kms_lms_taxonomy_views.xml',
        'views/kms_expert_skill_views.xml',
        'views/kms_lms_config_settings_views.xml',
        'views/kms_document_views.xml',
        'views/kms_digital_library_views.xml',
        'views/kms_cop_views.xml',
        'views/kms_tacit_knowledge_views.xml',
        'views/kms_mentoring_views.xml',
        'views/lms_training_record_report_views.xml',
        'views/lms_course_views.xml',
        'views/lms_certificate_template_views.xml',
        'views/lms_assessment_views.xml',
        'views/lms_certificate_views.xml',
        'views/kms_lms_gamification_views.xml',
        'views/kms_lms_audit_views.xml',
        'report/lms_certificate_report.xml',
        'views/kms_lms_extended_views.xml',
        'views/kms_lms_integration_views.xml',
        'views/hr_career_idp_integration_views.xml',
        'views/kms_viewer_templates.xml',
        'views/kms_lms_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'bunna_kms_lms/static/src/css/kms_lms_style.css',
            'bunna_kms_lms/static/src/xml/idp_resource_selector.xml',
            'bunna_kms_lms/static/src/js/idp_resource_selector.js',
            'bunna_kms_lms/static/src/xml/idp_award_cert_selector.xml',
            'bunna_kms_lms/static/src/js/idp_award_cert_selector.js',
            'bunna_kms_lms/static/src/xml/lms_video_player.xml',
            'bunna_kms_lms/static/src/js/lms_video_player.js',
            'bunna_kms_lms/static/src/xml/lms_exam_guard.xml',
            'bunna_kms_lms/static/src/js/lms_exam_guard.js',
            'bunna_kms_lms/static/src/xml/lms_exam_runner.xml',
            'bunna_kms_lms/static/src/js/lms_exam_runner.js',
            'bunna_kms_lms/static/src/js/lms_autosave_x2many.js',
            'bunna_kms_lms/static/src/js/lms_question_options.js',
            'bunna_kms_lms/static/src/xml/lms_learning_hub.xml',
            'bunna_kms_lms/static/src/js/lms_learning_hub.js',
            'bunna_kms_lms/static/src/xml/kms_dashboard.xml',
            'bunna_kms_lms/static/src/js/kms_dashboard.js',
            'bunna_kms_lms/static/src/js/kms_download_wizard_action.js',
            'bunna_kms_lms/static/src/js/kms_keep_menu.js',
            'bunna_kms_lms/static/src/xml/kms_chunked_uploader.xml',
            'bunna_kms_lms/static/src/js/kms_chunked_uploader.js',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
}
