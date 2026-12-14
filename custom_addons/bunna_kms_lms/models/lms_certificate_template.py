# -*- coding: utf-8 -*-
from odoo import models, fields, api, _


class LmsCertificateTemplate(models.Model):
    """
    FR-LMS-018: Customizable Certificate Templates
    Configurable design, authorized signatories, validity rules, and multi-company branding.
    """
    _name = 'lms.certificate.template'
    _description = 'LMS Certificate Template'
    _order = 'sequence, name'

    name = fields.Char(string='Template Name', required=True)
    sequence = fields.Integer(string='Sequence', default=10)
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company, index=True)

    certificate_title = fields.Char(
        string='Certificate Heading / Title',
        default='CERTIFICATE OF ACHIEVEMENT',
        required=True,
    )
    subtitle = fields.Char(
        string='Subtitle / Presentation Line',
        default='This is proudly presented to',
        required=True,
    )
    body_text = fields.Text(
        string='Award Statement / Body Text',
        default='For successfully completing the required curriculum, adhering to organizational standards, and demonstrating proficiency in the associated competency assessment.',
        required=True,
    )

    # Authorized Signatories (Configurable per organization/company)
    signatory_1_name = fields.Char(
        string='Signatory 1: Name',
        default='Head of Learning & Development',
        required=True,
    )
    signatory_1_title = fields.Char(
        string='Signatory 1: Official Position',
        default='Director, Learning & Development',
        required=True,
    )
    signatory_1_signature = fields.Binary(string='Signatory 1: Digital Signature')

    signatory_2_name = fields.Char(
        string='Signatory 2: Name',
        default='Chief Human Resources Officer',
        required=True,
    )
    signatory_2_title = fields.Char(
        string='Signatory 2: Official Position',
        default='Chief People & Culture Officer',
        required=True,
    )
    signatory_2_signature = fields.Binary(string='Signatory 2: Digital Signature')

    header_logo = fields.Binary(string='Institutional Seal / Logo')
    primary_color = fields.Char(string='Primary Accent Color', default='#5A1E1E')
    secondary_color = fields.Char(string='Secondary Accent Color', default='#C59B27')

    validity_months = fields.Integer(
        string='Validity Duration (Months)',
        default=24,
        help='0 = Lifetime Certificate (no expiration date calculated)',
    )

    border_style = fields.Selection([
        ('gold_corporate', 'Corporate Gold & Maroon Border'),
        ('classic_formal', 'Classic Academic Guilloche Border'),
        ('modern_minimal', 'Modern Executive Minimal Border'),
    ], string='Border & Layout Style', default='gold_corporate', required=True)

    active = fields.Boolean(default=True)
    course_count = fields.Integer(string='Associated Courses', compute='_compute_course_count')

    def _compute_course_count(self):
        for rec in self:
            rec.course_count = self.env['lms.course'].search_count([('certificate_template_id', '=', rec.id)])
