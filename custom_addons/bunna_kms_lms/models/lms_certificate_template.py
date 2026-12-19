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
        default='Certificate of Completion',
        required=True,
    )
    certificate_subheading = fields.Char(
        string='Heading Line 2 (Optional)',
        help="Optional second line beneath the main heading. Leave empty for a single-line heading like 'Certificate of Completion'.",
    )
    subtitle = fields.Char(
        string='Subtitle / Presentation Line',
        default='THIS CERTIFICATE IS PROUDLY PRESENTED TO',
        required=True,
    )
    completion_phrase = fields.Char(
        string='Completion Phrase',
        default='In recognition of the successful completion of',
        required=True,
    )
    offered_by = fields.Char(
        string='Offered By Label',
        default='Bunna Bank S.C',
        help="Used in the offer line below the course title (e.g., 'Bunna Bank S.C IT Security Directorate'). Leave empty to use the course department and company name.",
    )
    offer_line_template = fields.Char(
        string='Offer & Date Line Format',
        default='offered by {offered_by} on {issue_date}.',
        help='Supports {offered_by}, {issue_date}, {course_name}, and {employee_name}. Leave empty to omit.',
    )
    body_text = fields.Text(
        string='Additional Statement / Body Text (Optional)',
        default='',
        required=False,
    )

    # Authorized Signatories (Linked to Employee Master for live Name, Position & Signature)
    signatory_1_employee_id = fields.Many2one(
        'hr.employee',
        string='Signatory 1 (Employee Master)',
        ondelete='set null',
        help='Select an employee from HR Employee Master to auto-populate their name, position, and digital signature.',
    )
    signatory_1_name = fields.Char(
        string='Signatory 1: Name',
        compute='_compute_signatory_1_details',
        store=True,
        readonly=False,
        default='WOLDEMEDHIN KIDANE',
        required=True,
    )
    signatory_1_title = fields.Char(
        string='Signatory 1: Official Position',
        compute='_compute_signatory_1_details',
        store=True,
        readonly=False,
        default='DIRECTOR, PEOPLE PERFORMANCE & DEVELOPMENT DIRECTORATE',
        required=True,
    )
    signatory_1_signature = fields.Binary(
        string='Signatory 1: Digital Signature',
        compute='_compute_signatory_1_details',
        store=True,
        readonly=False,
        attachment=False,
    )

    signatory_2_employee_id = fields.Many2one(
        'hr.employee',
        string='Signatory 2 (Employee Master)',
        ondelete='set null',
        help='Select an employee from HR Employee Master to auto-populate their name, position, and digital signature.',
    )
    signatory_2_name = fields.Char(
        string='Signatory 2: Name',
        compute='_compute_signatory_2_details',
        store=True,
        readonly=False,
        default='AYALEW WALELEGN',
        required=True,
    )
    signatory_2_title = fields.Char(
        string='Signatory 2: Official Position',
        compute='_compute_signatory_2_details',
        store=True,
        readonly=False,
        default='TEAM LEADER–LEARNING AND DEVELOPMENT',
        required=True,
    )
    signatory_2_signature = fields.Binary(
        string='Signatory 2: Digital Signature',
        compute='_compute_signatory_2_details',
        store=True,
        readonly=False,
        attachment=False,
    )

    header_logo = fields.Binary(string='Institutional Seal / Logo', attachment=False)
    company_stamp_preview = fields.Binary(
        string='Central Official Stamp',
        compute='_compute_company_stamp_preview',
        inverse='_inverse_company_stamp_preview',
        attachment=False,
        help='Upload or update the central institutional stamp used across all certificates and synced with System Policy Settings.',
    )

    @api.depends('company_id', 'company_id.lms_certificate_stamp')
    def _compute_company_stamp_preview(self):
        for rec in self:
            company = rec.company_id or self.env.company
            rec.company_stamp_preview = company.sudo().lms_certificate_stamp

    def _inverse_company_stamp_preview(self):
        for rec in self:
            company = rec.company_id or self.env.company
            stamp_val = rec.company_stamp_preview
            company.sudo().write({'lms_certificate_stamp': stamp_val})
            cfg = self.env['kms.lms.config'].sudo().with_context(active_test=False).search(
                [('company_id', '=', company.id)],
                limit=1,
            )
            if cfg:
                cfg.with_context(skip_company_sync=True).write({'lms_certificate_stamp': stamp_val})
    primary_color = fields.Char(string='Primary Accent Color', default='#6A0E14')
    secondary_color = fields.Char(string='Secondary Accent Color', default='#C79C46')

    @staticmethod
    def _extract_employee_signatory_vals(employee):
        emp = employee.sudo().with_context(bin_size=False)
        position = emp.job_id.name if emp.job_id else (emp.job_title or '')
        sig = emp.digital_signature if 'digital_signature' in emp._fields else False
        return emp.name or '', position, sig

    @api.depends(
        'signatory_1_employee_id',
        'signatory_1_employee_id.name',
        'signatory_1_employee_id.job_id',
        'signatory_1_employee_id.job_id.name',
        'signatory_1_employee_id.job_title',
    )
    def _compute_signatory_1_details(self):
        for rec in self:
            if rec.signatory_1_employee_id:
                name, title, sig = rec._extract_employee_signatory_vals(rec.signatory_1_employee_id)
                rec.signatory_1_name = name
                rec.signatory_1_title = title or rec.signatory_1_title or 'Authorized Signatory'
                rec.signatory_1_signature = sig

    @api.depends(
        'signatory_2_employee_id',
        'signatory_2_employee_id.name',
        'signatory_2_employee_id.job_id',
        'signatory_2_employee_id.job_id.name',
        'signatory_2_employee_id.job_title',
    )
    def _compute_signatory_2_details(self):
        for rec in self:
            if rec.signatory_2_employee_id:
                name, title, sig = rec._extract_employee_signatory_vals(rec.signatory_2_employee_id)
                rec.signatory_2_name = name
                rec.signatory_2_title = title or rec.signatory_2_title or 'Authorized Signatory'
                rec.signatory_2_signature = sig

    @api.onchange('signatory_1_employee_id')
    def _onchange_signatory_1_employee_id(self):
        if self.signatory_1_employee_id:
            name, title, sig = self._extract_employee_signatory_vals(self.signatory_1_employee_id)
            self.signatory_1_name = name
            self.signatory_1_title = title or self.signatory_1_title or 'Authorized Signatory'
            self.signatory_1_signature = sig

    @api.onchange('signatory_2_employee_id')
    def _onchange_signatory_2_employee_id(self):
        if self.signatory_2_employee_id:
            name, title, sig = self._extract_employee_signatory_vals(self.signatory_2_employee_id)
            self.signatory_2_name = name
            self.signatory_2_title = title or self.signatory_2_title or 'Authorized Signatory'
            self.signatory_2_signature = sig

    def _apply_employee_signatory_vals(self, vals):
        """Force Name, Official Position, and Digital Signature sync when an employee signatory is set."""
        vals = dict(vals)
        for idx in (1, 2):
            emp_key = f'signatory_{idx}_employee_id'
            if vals.get(emp_key):
                emp = self.env['hr.employee'].sudo().browse(vals[emp_key])
                if emp.exists():
                    name, title, sig = self._extract_employee_signatory_vals(emp)
                    vals[f'signatory_{idx}_name'] = name
                    vals[f'signatory_{idx}_title'] = title or vals.get(f'signatory_{idx}_title') or 'Authorized Signatory'
                    vals[f'signatory_{idx}_signature'] = sig
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        synced_list = [self._apply_employee_signatory_vals(vals) for vals in vals_list]
        return super().create(synced_list)

    def write(self, vals):
        return super().write(self._apply_employee_signatory_vals(vals))

    def _sync_employee_signatures_from_master(self):
        if self.env.context.get('skip_sig_sync'):
            return
        for rec in self.sudo().with_context(bin_size=False):
            updates = {}
            for idx in (1, 2):
                emp = rec[f'signatory_{idx}_employee_id'].with_context(bin_size=False)
                if emp and 'digital_signature' in emp._fields and emp.digital_signature:
                    if rec[f'signatory_{idx}_signature'] != emp.digital_signature:
                        updates[f'signatory_{idx}_signature'] = emp.digital_signature
            if updates:
                rec.with_context(skip_sig_sync=True, bin_size=False).write(updates)

    def read(self, fields=None, load='_classic_read'):
        self._sync_employee_signatures_from_master()
        return super().read(fields=fields, load=load)

    def web_read(self, specification):
        self._sync_employee_signatures_from_master()
        return super().web_read(specification)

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
        counts = dict(self.env['lms.course']._read_group(
            [('certificate_template_id', 'in', self.ids)], ['certificate_template_id'], ['__count']
        ))
        for rec in self:
            rec.course_count = counts.get(rec, 0)
