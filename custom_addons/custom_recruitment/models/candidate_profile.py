# -*- coding: utf-8 -*-
"""
candidate_profile.py
====================
External Vacancy Application Tracking System (ATS) - Master Candidate Profile / Electronic CV.

Provides master candidate profile management, electronic CV data structure,
and automatic profile-to-application synchronization engine for external vacancies.
"""

import logging
import re
_logger = logging.getLogger(__name__)

from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError
from datetime import date


class CandidateProfile(models.Model):
    _name = 'candidate.profile'
    _description = 'Master Candidate Profile / Electronic CV'
    _rec_name = 'name'
    _order = 'create_date desc'

    # ---------------------------------------------------------------
    # Authentication & User Link
    # ---------------------------------------------------------------
    partner_id = fields.Many2one(
        'res.partner',
        string='Contact Partner',
        ondelete='cascade',
        required=True,
        index=True,
    )
    user_id = fields.Many2one(
        'res.users',
        string='User Account',
        ondelete='set null',
        index=True,
    )
    cv_file = fields.Binary(
        string='Master CV Document',
        attachment=True,
    )
    cv_filename = fields.Char(
        string='CV Filename',
    )
    cv_preview_html = fields.Html(
        string='CV Document In-Browser Preview',
        compute='_compute_cv_preview_html',
        sanitize=False,
    )
    profile_summary_html = fields.Html(
        string='Electronic CV Summary Sheet',
        compute='_compute_profile_summary_html',
        sanitize=False,
    )
    cover_letter_file = fields.Binary(string='Cover Letter Document', attachment=True)
    cover_letter_filename = fields.Char(string='Cover Letter Filename')
    linkedin_url = fields.Char(string='LinkedIn Profile URL')
    portfolio_url = fields.Char(string='Portfolio Website URL')
    github_url = fields.Char(string='GitHub / GitLab URL')
    # ── Bunna Bank Account Information (CBS Integration) ───────────────────
    has_bunna_account = fields.Boolean(string='Has Bunna Bank Account', default=False)
    bunna_account_number = fields.Char(string='Bunna Account Number')
    bunna_account_name = fields.Char(string='Bunna Account Holder Name')
    bunna_account_type = fields.Char(string='Bunna Account Type', default='Saving Account')
    bunna_account_status = fields.Char(string='Bunna Account Status', default='Active')
    bunna_branch_name = fields.Char(string='Bunna Branch Name')
    bunna_account_phone = fields.Char(string='Bunna Account Phone')
    bunna_account_verified_at = fields.Datetime(string='Bunna Account Verified At')

    active = fields.Boolean(
        string='Active',
        default=True,
    )
    activation_token = fields.Char(
        string='Activation Token',
        index=True,
    )
    activation_token_expiry = fields.Datetime(
        string='Activation Token Expiration',
        index=True,
    )

    def generate_activation_token(self, validity_minutes=None):
        """Generates a fresh unique activation token with an expiration datetime (default: 5 minutes).
        Any previous token is superseded and invalidated immediately.
        """
        self.ensure_one()
        import uuid
        from datetime import timedelta
        if validity_minutes is None:
            config_val = self.env['ir.config_parameter'].sudo().get_param('ats.activation_token_expiry_minutes', '5')
            try:
                validity_minutes = int(config_val)
            except (ValueError, TypeError):
                validity_minutes = 5
        token = str(uuid.uuid4())
        expiry = fields.Datetime.now() + timedelta(minutes=validity_minutes)
        self.sudo().write({
            'activation_token': token,
            'activation_token_expiry': expiry,
        })
        return token
    reset_token = fields.Char(
        string='Reset Token',
        index=True,
    )

    def is_internal_employee(self):
        """Check if candidate profile belongs to an employee registered in hr.employee master or hired."""
        self.ensure_one()
        emp_model = self.env['hr.employee'].sudo()

        # 1. User Account check
        if self.user_id:
            u = self.user_id
            if hasattr(u, 'employee_id') and u.employee_id:
                return True
            if hasattr(u, 'employee_ids') and u.employee_ids:
                return True
            if emp_model.search([('user_id', '=', u.id)], limit=1):
                return True

        # 2. Partner Link check
        if self.partner_id:
            partner_domain = []
            if 'work_contact_id' in emp_model._fields:
                partner_domain.append(('work_contact_id', '=', self.partner_id.id))
            if 'user_partner_id' in emp_model._fields:
                partner_domain.append(('user_partner_id', '=', self.partner_id.id))
            if 'user_id' in emp_model._fields:
                partner_domain.append(('user_id.partner_id', '=', self.partner_id.id))
            if partner_domain:
                if len(partner_domain) > 1:
                    partner_domain = ['|'] * (len(partner_domain) - 1) + partner_domain
                if emp_model.search(partner_domain, limit=1):
                    return True

        # 3. Email check (case-insensitive)
        emails = {e.strip().lower() for e in [self.email, self.user_id.email if self.user_id else False, self.user_id.login if self.user_id else False] if e and '@' in e}
        for em in emails:
            email_domain = []
            if 'work_email' in emp_model._fields:
                email_domain.append(('work_email', '=ilike', em))
            if 'private_email' in emp_model._fields:
                email_domain.append(('private_email', '=ilike', em))
            if email_domain:
                if len(email_domain) > 1:
                    email_domain = ['|'] * (len(email_domain) - 1) + email_domain
                if emp_model.search(email_domain, limit=1):
                    return True

        # 4. Phone number check (last 9 digits)
        clean_phone = re.sub(r'[\s\-\(\)\+]', '', str(self.phone or '')).strip()
        if clean_phone and len(clean_phone) >= 9:
            last9 = clean_phone[-9:]
            phone_domain = []
            if 'mobile_phone' in emp_model._fields:
                phone_domain.append(('mobile_phone', 'ilike', last9))
            if 'work_phone' in emp_model._fields:
                phone_domain.append(('work_phone', 'ilike', last9))
            if phone_domain:
                if len(phone_domain) > 1:
                    phone_domain = ['|'] * (len(phone_domain) - 1) + phone_domain
                if emp_model.search(phone_domain, limit=1):
                    return True

        # 5. National ID check
        nid = (self.national_id or '').strip()
        if nid:
            nid_domain = []
            if 'identification_id' in emp_model._fields:
                nid_domain.append(('identification_id', '=ilike', nid))
            if 'national_id' in emp_model._fields:
                nid_domain.append(('national_id', '=ilike', nid))
            if 'employee_id_number' in emp_model._fields:
                nid_domain.append(('employee_id_number', '=ilike', nid))
            if nid_domain:
                if len(nid_domain) > 1:
                    nid_domain = ['|'] * (len(nid_domain) - 1) + nid_domain
                if emp_model.search(nid_domain, limit=1):
                    return True

        # 6. Check existing applications
        for app in self.application_ids:
            if app.employee_id or app.contract_created_new or app.bunna_app_status == 'hired':
                return True
            stage_name = (app.stage_id.name or '').strip().lower() if app.stage_id else ''
            if any(k in stage_name for k in ['contract signed', 'contract proposal', 'hired', 'signed']):
                return True

        return False

    @api.model
    def _find_employee_for_user(self, user=None, partner=None, email=None):
        """Return matching hr.employee record for a user, partner, or email."""
        emp_model = self.env['hr.employee'].sudo()
        if user and user.exists():
            if hasattr(user, 'employee_id') and user.employee_id:
                return user.employee_id.sudo()
            if hasattr(user, 'employee_ids') and user.employee_ids:
                return user.employee_ids[:1].sudo()
            emp = emp_model.search([('user_id', '=', user.id)], limit=1)
            if emp:
                return emp
            partner = partner or user.partner_id
            email = email or user.email or user.login

        if partner and partner.exists():
            partner_domain = []
            for fname in ('work_contact_id', 'user_partner_id'):
                if fname in emp_model._fields:
                    partner_domain.append((fname, '=', partner.id))
            if partner_domain:
                if len(partner_domain) > 1:
                    partner_domain = ['|'] * (len(partner_domain) - 1) + partner_domain
                emp = emp_model.search(partner_domain, limit=1)
                if emp:
                    return emp

        if email and '@' in str(email):
            em = str(email).strip()
            email_domain = []
            for fname in ('work_email', 'private_email'):
                if fname in emp_model._fields:
                    email_domain.append((fname, '=ilike', em))
            if email_domain:
                if len(email_domain) > 1:
                    email_domain = ['|'] * (len(email_domain) - 1) + email_domain
                emp = emp_model.search(email_domain, limit=1)
                if emp:
                    return emp
        return emp_model.browse()

    @api.model
    def _normalize_valid_ethiopian_phone(self, raw_val):
        """Return a cleaned phone string if it passes _check_phone_number, else ''."""
        if not raw_val:
            return ''
        cleaned = re.sub(r'[\s\-\(\)]', '', str(raw_val).strip())
        if re.match(r'^(9|7)\d{8}$', cleaned):
            cleaned = '0' + cleaned
        if re.match(r'^(\+251|00251|251|0)(9|7|1|2|3|4|5)\d{7,8}$', cleaned):
            return cleaned
        return ''

    @api.model
    def resolve_user_phone(self, user=None, partner=None, email=None):
        """Resolve a valid phone number from Employee Master first, then user/partner."""
        candidates = []
        emp = self._find_employee_for_user(user=user, partner=partner, email=email)
        if emp:
            for fname in ('mobile_phone', 'work_phone', 'phone_num', 'personal_phone', 'private_phone'):
                if fname in emp._fields:
                    val = (getattr(emp, fname) or '').strip()
                    if val:
                        candidates.append(val)
        if user and user.exists():
            for val in (user.phone, user.partner_id.phone if user.partner_id else False):
                if val and str(val).strip():
                    candidates.append(str(val).strip())
        if partner and partner.exists() and partner.phone and str(partner.phone).strip():
            candidates.append(str(partner.phone).strip())
        for raw in candidates:
            normalized = self._normalize_valid_ethiopian_phone(raw)
            if normalized:
                return normalized
        return ''

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not (vals.get('phone') or '').strip():
                user = self.env['res.users'].sudo().browse(vals['user_id']) if vals.get('user_id') else None
                partner = self.env['res.partner'].sudo().browse(vals['partner_id']) if vals.get('partner_id') else None
                emp = self._find_employee_for_user(user=user, partner=partner, email=vals.get('email'))
                if emp:
                    resolved = self.resolve_user_phone(user=user, partner=partner, email=vals.get('email'))
                    vals['phone'] = resolved or ''
        return super().create(vals_list)

    # ---------------------------------------------------------------
    # Personal & Contact Information
    # ---------------------------------------------------------------
    name = fields.Char(
        string='Full Name',
        required=True,
    )
    email = fields.Char(
        string='Email Address',
        required=True,
    )
    phone = fields.Char(
        string='Mobile Phone Number',
        required=True,
    )
    national_id = fields.Char(
        string='National ID',
    )
    secondary_id_type = fields.Selection([
        ('passport', 'Passport'),
        ('kebele_id', 'Kebele ID'),
        ('driver_id', 'Driver ID'),
    ], string='Personal Identification ID Type')
    secondary_id_number = fields.Char(
        string='Personal Identification ID',
    )

    # ── User Requested Personal Info Fields ──────────────────────────────────
    dob = fields.Date(string='Date of Birth')
    age = fields.Integer(string='Age', compute='_compute_age', store=True)
    place_of_birth = fields.Char(string='Place of Birth')
    father_name = fields.Char(string='Father Name')
    grand_father_name = fields.Char(string='Grand Father Name')
    mother_name = fields.Char(string='Mother Name')
    blood_group = fields.Char(string='Blood Group')
    house_number = fields.Char(string='House Number')
    sub_city = fields.Char(string='Sub City')
    region = fields.Char(string='Region')
    woreda = fields.Char(string='Woreda')
    kebele = fields.Char(string='Kebele')
    alternative_mobile = fields.Char(string='Alternate Mobile')

    # ── User Requested Bunna Bank Experience Fields ─────────────────────────
    has_work_experience = fields.Boolean(string='I Have Professional Work Experience', default=False)
    worked_in_bunna_earlier = fields.Selection([('yes', 'Yes'), ('no', 'No')], string='Previously Worked in Bunna Bank?', default='no')
    last_position_held = fields.Char(string='Last Position Held')
    last_department = fields.Char(string='Last Department')
    reporting_manager = fields.Char(string='Reporting Manager')
    length_of_service = fields.Float(string='Length of Service (Years)')
    termination_reason = fields.Text(string='Reason for Leaving / Termination Reason')

    # ── User Requested Experience Computation Fields ──────────────────────
    banking_experience = fields.Float(string='Banking Experience (Years)', compute='_compute_experience_totals', store=True)
    non_banking_experience = fields.Float(string='Non-Banking Experience (Years)', compute='_compute_experience_totals', store=True)
    supervisory_experience = fields.Float(string='Supervisory Experience (Years)')
    total_experience = fields.Float(string='Total Experience (Years)', compute='_compute_experience_totals', store=True)

    # ── User Requested Application-Time Fields ────────────────────────────
    working_status = fields.Selection([
        ('employed', 'Active'),
        ('unemployed', 'Unemployed'),
        ('notice_period', 'Serving Notice Period'),
    ], string='Working Status', default='employed')
    current_company = fields.Char(string='Current Employer / Company')
    join_immediately = fields.Boolean(string='Willing to Join Immediately?', default=False)
    current_salary = fields.Float(string='Current Monthly Gross Salary (ETB)')

    @api.depends('dob', 'birth_date')
    def _compute_age(self):
        today = date.today()
        for rec in self:
            d = rec.dob or rec.birth_date
            if d:
                rec.age = today.year - d.year - ((today.month, today.day) < (d.month, d.day))
            else:
                rec.age = 0

    @api.constrains('dob', 'birth_date')
    def _check_candidate_minimum_age(self):
        today = date.today()
        for rec in self:
            d = rec.dob or rec.birth_date
            if d:
                if d > today:
                    raise ValidationError(_("Date of Birth cannot be in the future."))
                age = today.year - d.year - ((today.month, today.day) < (d.month, d.day))
                if age < 18:
                    raise ValidationError(_("Candidates must be at least 18 years old to register and apply. The specified Date of Birth (%s) corresponds to an age of %d years.") % (d.strftime('%Y-%m-%d'), age))


    @api.depends('experience_ids.duration_years', 'experience_ids.sector_type', 'experience_ids.experience_type')
    def _compute_experience_totals(self):
        for rec in self:
            b_exp = 0.0
            nb_exp = 0.0
            for exp in rec.experience_ids:
                if exp.sector_type == 'banking' or exp.experience_type == 'banking':
                    b_exp += exp.duration_years
                else:
                    nb_exp += exp.duration_years
            rec.banking_experience = round(b_exp, 2)
            rec.non_banking_experience = round(nb_exp, 2)
            rec.total_experience = round(b_exp + nb_exp, 2)
            rec.total_experience_years = round(b_exp + nb_exp, 2)

    gender = fields.Selection([
        ('male', 'Male'),
        ('female', 'Female'),
    ], string='Gender')
    birth_date = fields.Date(
        string='Birth Date',
    )
    city = fields.Char(
        string='City / Town',
    )
    address = fields.Text(
        string='Current Address',
    )
    country_id = fields.Many2one(
        'res.country',
        string='Country',
    )
    state_id = fields.Many2one(
        'res.country.state',
        string='State / Region',
        domain="[('country_id', '=', country_id)]",
    )

    @api.constrains('cv_filename')
    def _check_cv_format(self):
        for rec in self:
            if rec.cv_filename:
                ext = rec.cv_filename.split('.')[-1].lower() if '.' in rec.cv_filename else ''
                if ext != 'pdf':
                    raise ValidationError(_("Curriculum Vitae (CV) must strictly be a PDF file (.pdf)."))

    @api.constrains('linkedin_url', 'github_url', 'portfolio_url')
    def _check_professional_urls(self):
        import re
        for rec in self:
            if rec.linkedin_url:
                url = rec.linkedin_url.strip()
                if not re.match(r'^https?://([a-zA-Z0-9-]+\.)*linkedin\.com(/.*)?$', url, re.IGNORECASE):
                    raise ValidationError(_("LinkedIn Profile URL must be a valid LinkedIn link (e.g., https://www.linkedin.com/in/yourprofile)."))
            if rec.github_url:
                url = rec.github_url.strip()
                if not re.match(r'^https?://([a-zA-Z0-9-]+\.)*(github\.com|gitlab\.com)(/.*)?$', url, re.IGNORECASE):
                    raise ValidationError(_("GitHub / GitLab URL must be a valid GitHub or GitLab link (e.g., https://github.com/yourusername)."))
            if rec.portfolio_url:
                url = rec.portfolio_url.strip()
                if not re.match(r'^https?://[a-zA-Z0-9][-a-zA-Z0-9]*(\.[a-zA-Z0-9][-a-zA-Z0-9]*)+(:\d+)?(/.*)?$', url, re.IGNORECASE) or any(bad in url.lower() for bad in ['javascript:', 'data:', '<script']):
                    raise ValidationError(_("Portfolio Website URL must be a valid web URL starting with http:// or https://."))

    @api.constrains('name', 'email', 'phone')
    def _check_required_candidate_fields(self):
        for rec in self:
            missing = []
            if not rec.name or not rec.name.strip():
                missing.append(_("Full Name"))
            if not rec.email or not rec.email.strip():
                missing.append(_("Email Address"))
            if (not rec.phone or not rec.phone.strip()) and not rec.is_internal_employee():
                missing.append(_("Mobile Phone Number"))
            if missing:
                raise ValidationError(_("Missing required information for Candidate Profile:\n• %s\n\nPlease fill all required fields.") % "\n• ".join(missing))


    # ---------------------------------------------------------------
    # Electronic CV Sub-tables (One2many)
    # ---------------------------------------------------------------
    education_ids = fields.One2many(
        'candidate.education',
        'candidate_id',
        string='Educational Qualifications',
    )
    experience_ids = fields.One2many(
        'candidate.experience',
        'candidate_id',
        string='Professional Experience',
    )
    certification_ids = fields.One2many(
        'candidate.certification',
        'candidate_id',
        string='Professional Certifications',
    )
    skill_ids = fields.One2many(
        'candidate.skill',
        'candidate_id',
        string='Skills & Competencies',
    )
    language_ids = fields.One2many(
        'candidate.language',
        'candidate_id',
        string='Languages',
    )
    reference_ids = fields.One2many(
        'candidate.reference',
        'candidate_id',
        string='References',
    )
    document_ids = fields.One2many(
        'candidate.document',
        'candidate_id',
        string='Supporting Documents',
    )
    application_ids = fields.One2many(
        'hr.applicant',
        'candidate_profile_id',
        string='Job Applications',
    )

    # ---------------------------------------------------------------
    # Computed Profile Summaries
    # ---------------------------------------------------------------
    banking_experience = fields.Float(
        string='Banking Experience (Years)',
        compute='_compute_profile_summaries',
        store=True,
    )
    non_banking_experience = fields.Float(
        string='Non-Banking Experience (Years)',
        compute='_compute_profile_summaries',
        store=True,
    )
    total_experience_years = fields.Float(
        string='Total Experience In Years',
        compute='_compute_profile_summaries',
        store=True,
    )
    highest_education = fields.Char(
        string='Highest Education Obtained',
        compute='_compute_profile_summaries',
        store=True,
    )
    latest_cgpa = fields.Float(
        string='Latest CGPA',
        compute='_compute_profile_summaries',
        store=True,
    )
    profile_completeness = fields.Integer(
        string='Profile Completeness (%)',
        compute='_compute_profile_completeness',
        store=True,
    )
    application_count = fields.Integer(
        string='Applications Count',
        compute='_compute_application_count',
    )

    @api.depends('name', 'phone', 'gender', 'education_ids', 'cv_file')
    def _compute_profile_completeness(self):
        for rec in self:
            score = 0
            names = (rec.name or '').strip().split(' ')
            first_name = names[0] if len(names) > 0 else ''
            middle_name = names[1] if len(names) > 1 else ''
            if rec.name and first_name and middle_name and rec.phone and rec.gender:
                score += 34
            if rec.education_ids:
                score += 33
            if rec.cv_file:
                score += 33
            rec.profile_completeness = min(100, score)

    @api.depends(
        'experience_ids.duration_years',
        'experience_ids.sector_type',
        'experience_ids.experience_type',
        'education_ids.qualification_name',
        'education_ids.cgpa'
    )
    def _compute_profile_summaries(self):
        for rec in self:
            banking_exp = 0.0
            non_banking_exp = 0.0
            for exp in rec.experience_ids:
                is_bank = (getattr(exp, 'sector_type', '') == 'banking') or (getattr(exp, 'experience_type', '') == 'banking')
                if is_bank:
                    banking_exp += exp.duration_years
                else:
                    non_banking_exp += exp.duration_years
            rec.banking_experience = round(banking_exp, 2)
            rec.non_banking_experience = round(non_banking_exp, 2)
            rec.total_experience_years = round(banking_exp + non_banking_exp, 2)
            highest_edu = rec.education_ids.sorted('end_date', reverse=True)
            rec.highest_education = highest_edu[0].qualification_name if highest_edu else False
            rec.latest_cgpa = highest_edu[0].cgpa if highest_edu else 0.0

    @api.depends('application_ids')
    def _compute_application_count(self):
        for rec in self:
            rec.application_count = len(rec.application_ids)

    @api.depends('cv_file', 'cv_filename')
    def _compute_cv_preview_html(self):
        import html
        for rec in self:
            if rec.cv_file:
                fn = rec.cv_filename or 'CV_Document.pdf'
                url = f"/web/content?model=candidate.profile&id={rec.id}&field=cv_file&filename={html.escape(fn)}"
                rec.cv_preview_html = f"""
                <div style="width: 100%; min-height: 750px; height: 80vh; background: #2c3e50; border-radius: 10px; overflow: hidden; box-shadow: 0 4px 15px rgba(0,0,0,0.15); display: flex; flex-direction: column;">
                    <div style="background: #1a252f; color: #ffffff; padding: 10px 18px; display: flex; justify-content: space-between; align-items: center; font-size: 14px; font-weight: 600;">
                        <span><i class="fa fa-file-pdf-o" style="margin-right: 8px; color: #e74c3c;"></i> {html.escape(fn)}</span>
                        <div>
                            <a href="{url}" target="_blank" class="btn btn-sm btn-outline-light" style="font-size: 12px; margin-right: 8px;"><i class="fa fa-external-link"></i> Full Screen</a>
                            <a href="{url}&download=true" class="btn btn-sm btn-primary" style="font-size: 12px;"><i class="fa fa-download"></i> Download</a>
                        </div>
                    </div>
                    <iframe src="{url}#toolbar=1&navpanes=1" style="width: 100%; height: 100%; flex-grow: 1; border: none;" allowfullscreen="true"></iframe>
                </div>
                """
            else:
                rec.cv_preview_html = """
                <div style="padding: 40px; text-align: center; background: #f8f9fa; border: 2px dashed #ced4da; border-radius: 10px; margin: 20px 0;">
                    <i class="fa fa-file-text-o" style="font-size: 48px; color: #6c757d; margin-bottom: 15px; display: block;"></i>
                    <h5 style="color: #495057; font-weight: 600;">No Uploaded CV File Attached</h5>
                    <p style="color: #6c757d; font-size: 13px; max-width: 450px; margin: 0 auto 15px auto;">The candidate profile was entered electronically or without an uploaded PDF attachment. You can review their full structured resume under the <strong>Electronic CV Summary</strong> tab.</p>
                </div>
                """

    @api.depends('education_ids', 'experience_ids', 'skill_ids', 'language_ids', 'name', 'email', 'phone', 'city', 'region')
    def _compute_profile_summary_html(self):
        import html
        for rec in self:
            edu_rows = ""
            for edu in rec.education_ids:
                edu_rows += f"""
                <div style="margin-bottom: 12px; padding-bottom: 8px; border-bottom: 1px solid #f0f0f0;">
                    <strong style="color: #2c3e50; font-size: 14px;">{html.escape(edu.qualification_name or '')}</strong>
                    <span style="color: #7f8c8d; font-size: 12px; float: right;">{edu.start_date or ''} - {edu.end_date or 'Present'}</span>
                    <div style="color: #34495e; font-size: 13px;">{html.escape(edu.institution or '')} {f'— {html.escape(edu.field_of_study)}' if edu.field_of_study else ''}</div>
                    {f'<div style="color: #8e44ad; font-size: 12px; font-weight: bold; margin-top:2px;">CGPA: {edu.cgpa}</div>' if edu.cgpa else ''}
                </div>
                """
            if not edu_rows:
                edu_rows = "<p style='color:#95a5a6; font-style:italic;'>No education history recorded.</p>"

            exp_rows = ""
            for exp in rec.experience_ids:
                exp_rows += f"""
                <div style="margin-bottom: 12px; padding-bottom: 8px; border-bottom: 1px solid #f0f0f0;">
                    <strong style="color: #2c3e50; font-size: 14px;">{html.escape(exp.position or '')}</strong>
                    <span style="color: #7f8c8d; font-size: 12px; float: right;">{exp.start_date or ''} - {exp.end_date or ('Present' if exp.is_current else '')} ({exp.duration_years} yrs)</span>
                    <div style="color: #34495e; font-size: 13px; font-weight: 500;">{html.escape(exp.organization or '')}</div>
                    {f'<span class="badge bg-info text-white" style="font-size:10px; margin-top:3px;">{html.escape(exp.experience_type or "General")}</span>' if exp.experience_type else ''}
                </div>
                """
            if not exp_rows:
                exp_rows = "<p style='color:#95a5a6; font-style:italic;'>No work experience history recorded.</p>"

            skills_badges = "".join([f"<span class='badge' style='background:#4a1515; color:#fff; font-size:12px; padding:6px 12px; margin:3px 4px; border-radius:12px;'>{html.escape(s.name or '')} ({html.escape(s.level or '')})</span>" for s in rec.skill_ids])
            if not skills_badges:
                skills_badges = "<span style='color:#95a5a6; font-style:italic;'>None</span>"

            lang_badges = "".join([f"<span class='badge' style='background:#b38b59; color:#fff; font-size:12px; padding:6px 12px; margin:3px 4px; border-radius:12px;'>{html.escape(l.name or '')} ({html.escape(l.proficiency or '')})</span>" for l in rec.language_ids])
            if not lang_badges:
                lang_badges = "<span style='color:#95a5a6; font-style:italic;'>None</span>"

            rec.profile_summary_html = f"""
            <div style="background:#ffffff; border:1px solid #e0e0e0; border-radius:12px; padding:30px; box-shadow:0 2px 10px rgba(0,0,0,0.05); font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
                <div style="border-bottom: 2px solid #4a1515; padding-bottom: 18px; margin-bottom: 20px; display:flex; justify-content:space-between; align-items:flex-start;">
                    <div>
                        <h2 style="color: #4a1515; margin:0 0 6px 0; font-weight:700;">{html.escape(rec.name or '')}</h2>
                        <div style="color: #555; font-size: 13px;">
                            <span><i class="fa fa-envelope" style="color:#b38b59;"></i> {html.escape(rec.email or '')}</span> &nbsp;|&nbsp; 
                            <span><i class="fa fa-phone" style="color:#b38b59;"></i> {html.escape(rec.phone or '')}</span> &nbsp;|&nbsp; 
                            <span><i class="fa fa-map-marker" style="color:#b38b59;"></i> {html.escape(rec.city or '')}, {html.escape(rec.region or '')}</span>
                        </div>
                    </div>
                    <div style="text-align:right;">
                        <span class="badge" style="background:#4a1515; color:#fff; font-size:12px; padding:6px 14px; border-radius:20px;">Total Exp: {rec.total_experience} Yrs</span>
                    </div>
                </div>

                <div style="display:grid; grid-template-columns: 1fr 1fr; gap: 24px; margin-bottom: 20px;">
                    <div>
                        <h4 style="color:#4a1515; border-bottom:1px solid #ddd; padding-bottom:6px; font-weight:600;"><i class="fa fa-graduation-cap"></i> Education &amp; Qualifications</h4>
                        {edu_rows}
                    </div>
                    <div>
                        <h4 style="color:#4a1515; border-bottom:1px solid #ddd; padding-bottom:6px; font-weight:600;"><i class="fa fa-briefcase"></i> Work Experience</h4>
                        {exp_rows}
                    </div>
                </div>

                <div style="display:grid; grid-template-columns: 1fr 1fr; gap: 24px; margin-top: 15px; padding-top: 15px; border-top: 1px solid #eee;">
                    <div>
                        <h5 style="color:#4a1515; font-weight:600;"><i class="fa fa-cogs"></i> Skills &amp; Competencies</h5>
                        <div style="margin-top:8px;">{skills_badges}</div>
                    </div>
                    <div>
                        <h5 style="color:#4a1515; font-weight:600;"><i class="fa fa-language"></i> Languages</h5>
                        <div style="margin-top:8px;">{lang_badges}</div>
                    </div>
                </div>
            </div>
            """

    def action_preview_cv(self):
        self.ensure_one()
        if not self.cv_file:
            raise UserError(_("No CV document file uploaded for candidate %s.") % self.name)
        fn = self.cv_filename or 'CV_Document.pdf'
        return {
            'type': 'ir.actions.act_url',
            'url': f"/web/content?model=candidate.profile&id={self.id}&field=cv_file&filename={fn}",
            'target': 'new',
        }

    # ---------------------------------------------------------------
    # Soft Delete
    # ---------------------------------------------------------------
    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True

    # ---------------------------------------------------------------
    # Synchronization Engine: Profile -> Application Snapshot
    # ---------------------------------------------------------------
    def sync_to_application(self, applicant):
        """Automatically synchronizes & snapshots candidate's master profile onto hr.applicant."""
        self.ensure_one()
        applicant.write({
            'candidate_profile_id': self.id,
            'partner_name': self.name,
            'email_from': self.email,
            'partner_phone': self.phone,
        })
        if self.has_bunna_account:
            applicant.write({
                'bunna_account_number': self.bunna_account_number,
                'bunna_account_name': self.bunna_account_name,
                'bunna_account_type': self.bunna_account_type,
                'bunna_account_status': self.bunna_account_status,
                'bunna_branch_name': self.bunna_branch_name,
                'bunna_account_phone': self.bunna_account_phone,
            })
        applicant._sync_from_candidate_profile()

    def sync_from_application(self, applicant):
        """Populates master profile fields, education, and experience from hr.applicant if missing."""
        self.ensure_one()
        vals = {}
        if not self.email and applicant.email_from:
            vals['email'] = applicant.email_from.strip()
        if not self.phone and applicant.partner_phone:
            vals['phone'] = applicant.partner_phone.strip()
        if not self.gender and hasattr(applicant, 'gender') and applicant.gender:
            vals['gender'] = applicant.gender
        if not self.birth_date and hasattr(applicant, 'date_of_birth') and applicant.date_of_birth:
            vals['birth_date'] = applicant.date_of_birth
            vals['dob'] = applicant.date_of_birth
        if vals:
            self.write(vals)

        # Sync qualifications from applicant.qualification_id to candidate.education
        if hasattr(applicant, 'qualification_id'):
            for q_line in applicant.qualification_id:
                q_name = q_line.qualification.qualification if q_line.qualification else ''
                if q_name and not self.education_ids.filtered(lambda e: (e.qualification_name or '').lower() == q_name.lower()):
                    self.env['candidate.education'].create({
                        'candidate_id': self.id,
                        'qualification_name': q_name,
                        'field_of_study': q_name,
                        'institution': 'Unspecified',
                        'cgpa': float(q_line.response or 0.0) if hasattr(q_line, 'response') and str(q_line.response).replace('.','',1).isdigit() else 0.0,
                    })

        # Sync experience from applicant.experiance_id to candidate.experience
        if hasattr(applicant, 'experiance_id'):
            for e_line in applicant.experiance_id:
                e_name = e_line.experience.experience if e_line.experience else ''
                if e_name and not self.experience_ids.filtered(lambda ex: (ex.position or '').lower() == e_name.lower()):
                    dur = float(e_line.response or 0.0) if hasattr(e_line, 'response') and str(e_line.response).replace('.','',1).isdigit() else 0.0
                    self.env['candidate.experience'].create({
                        'candidate_id': self.id,
                        'position': e_name,
                        'organization': 'Unspecified',
                        'start_date': fields.Date.today(),
                    })

    # def _auto_init(self):
    #     super()._auto_init()
    #     try:
    #         self.env['candidate.profile'].sudo().action_sync_all_unlinked_applicants()
    #     except Exception as e:
    #         _logger.warning("Auto sync candidate profiles on init/startup failed: %s", str(e))

    def action_sync_all_unlinked_applicants(self, *args, **kwargs):
        """Retroactively finds or creates Master Candidate Profiles for all unlinked hr.applicant records."""
        unlinked_applicants = self.env['hr.applicant'].sudo().search([('candidate_profile_id', '=', False)])
        count = 0
        for app in unlinked_applicants:
            email = (app.email_from or '').strip().lower()
            name = app.partner_name or app.name or 'Unnamed Candidate'
            phone = (app.partner_phone or '').strip()

            candidate = False
            if email:
                candidate = self.env['candidate.profile'].sudo().search([('email', '=ilike', email)], limit=1)
            if not candidate and phone:
                candidate = self.env['candidate.profile'].sudo().search([('phone', '=', phone)], limit=1)
            if not candidate and app.partner_id:
                candidate = self.env['candidate.profile'].sudo().search([('partner_id', '=', app.partner_id.id)], limit=1)

            if not candidate:
                partner = app.partner_id
                if not partner and email:
                    partner = self.env['res.partner'].sudo().search([('email', '=ilike', email)], limit=1)
                if not partner:
                    partner = self.env['res.partner'].sudo().create({
                        'name': name,
                        'email': email or False,
                        'phone': phone or False,
                    })
                candidate = self.env['candidate.profile'].sudo().create({
                    'name': name,
                    'email': email or f'candidate_{app.id}@placeholder.com',
                    'phone': phone or '',
                    'partner_id': partner.id,
                })

            app.sudo().write({'candidate_profile_id': candidate.id})
            candidate.sync_from_application(app)
            count += 1

        # Also populate and compute all demographics, work status, and notebook tabs from CV profile for all applicants
        all_apps = self.env['hr.applicant'].sudo().search([])
        for app in all_apps:
            try:
                app._sync_from_candidate_profile()
                if app.employee_id:
                    app._populate_employee_from_applicant_and_profile(app.employee_id)
            except Exception as e:
                _logger.warning("Error syncing applicant %s from profile: %s", app.id, str(e))

        _logger.info("Master Candidate Profiles auto-synced %s unlinked applicant records.", count)
        return True

    @api.constrains('phone', 'alternative_mobile')
    def _check_phone_number(self):
        for record in self:
            for phone_val, label in [(record.phone, _("Mobile Phone Number")), (record.alternative_mobile, _("Alternate Mobile"))]:
                if phone_val:
                    cleaned = re.sub(r'[\s\-\(\)]', '', str(phone_val).strip())
                    if not re.match(r'^(\+251|00251|251|0)(9|7|1|2|3|4|5)\d{7,8}$', cleaned):
                        raise ValidationError(_(
                            "Invalid Ethiopian phone number '%s' for %s. "
                            "Please enter a valid Ethiopian mobile phone number starting with 09, 07, 011, or +251 (e.g. 0911223344, 0711223344, or +251911223344)."
                        ) % (phone_val, label))



# -----------------------------------------------------------------------
# Candidate Education
# -----------------------------------------------------------------------
class CandidateEducation(models.Model):
    _name = 'candidate.education'
    _description = 'Candidate Educational Qualification'
    _order = 'end_date desc, id desc'

    education_level = fields.Selection([
        ('highschool', 'High School'),
        ('diploma', 'Diploma'),
        ('ba', 'Bachelor of Arts (BA)'),
        ('bsc', 'Bachelor of Science (BSc)'),
        ('ma_msc', 'Master Degree (MA/MSc)'),
        ('phd', 'Doctorate (PhD)'),
        ('other', 'Other'),
    ], string='Education Level', default='bsc')
    other_field_of_study = fields.Char(string='Custom Field of Study')
    other_institution = fields.Char(string='Custom Institution')
    program_type = fields.Selection([
        ('regular', 'Regular'),
        ('extension', 'Extension / Evening'),
        ('distance', 'Distance / Online'),
        ('weekend', 'Weekend'),
        ('summer', 'Summer'),
    ], string='Program Type', default='regular')
    has_cost_sharing = fields.Boolean(string='Have Cost Sharing?', default=False)
    cost_sharing_file = fields.Binary(string='Cost Sharing Agreement Document', attachment=True)
    cost_sharing_filename = fields.Char(string='Cost Sharing Filename')
    education_doc_file = fields.Binary(string='Education Certificate Document', attachment=True)
    education_doc_filename = fields.Char(string='Education Doc Filename')
    graduation_year = fields.Date(string='Graduation Year')

    def _auto_init(self):
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("""
                    SELECT data_type FROM information_schema.columns 
                    WHERE table_name = %s AND column_name = 'graduation_year'
                """, (self._table,))
                res = self.env.cr.fetchone()
                if res and res[0].lower() != 'date':
                    self.env.cr.execute(f"""
                        ALTER TABLE {self._table} 
                        ALTER COLUMN graduation_year TYPE date 
                        USING (
                            CASE 
                                WHEN graduation_year IS NULL THEN NULL 
                                WHEN graduation_year::text ~ '^\\d{{4}}-\\d{{2}}-\\d{{2}}' THEN substring(graduation_year::text from 1 for 10)::date 
                                WHEN graduation_year::text ~ '^\\d{{4}}' THEN (substring(graduation_year::text from 1 for 4) || '-01-01')::date 
                                ELSE NULL 
                            END
                        );
                    """)
        except Exception as e:
            _logger.warning("Safe migration on %s.graduation_year: %s", self._table, e)
        super()._auto_init()

    candidate_id = fields.Many2one(
        'candidate.profile',
        string='Candidate',
        required=True,
        ondelete='cascade',
        index=True,
    )
    qualification_name = fields.Char(
        string='Qualification / Degree',
        required=True,
        help='e.g. Bachelor\'s Degree, Master\'s Degree, Diploma, PhD',
    )
    field_of_study = fields.Char(
        string='Field of Study / Major',
        required=True,
        help='e.g. Computer Science, Accounting, Finance, Management',
    )
    institution = fields.Char(
        string='School / College / University',
        required=True,
    )
    start_date = fields.Date(string='Start Date')
    end_date = fields.Date(string='Graduation Date')
    cgpa = fields.Float(
        string='CGPA / Percentage',
        digits=(5, 2),
    )
    active = fields.Boolean(default=True)

    @api.constrains('field_of_study', 'institution')
    def _check_required_education_fields(self):
        for rec in self:
            missing = []
            if not rec.field_of_study or not str(rec.field_of_study).strip():
                missing.append(_("Field of Study / Major"))
            if not rec.institution or not str(rec.institution).strip():
                missing.append(_("School / College / University"))
            if missing:
                raise ValidationError(_("Missing required information for Education Entry:\n• %s\n\nPlease specify all required education details.") % "\n• ".join(missing))

    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True


# -----------------------------------------------------------------------
# Candidate Experience
# -----------------------------------------------------------------------
class CandidateExperience(models.Model):
    sector_type = fields.Selection([('banking', 'Banking Sector'), ('non_banking', 'Non Banking Sector')], string='Company Sector', default='banking', required=True)
    _name = 'candidate.experience'
    _description = 'Candidate Professional Experience'
    _order = 'start_date desc, id desc'

    candidate_id = fields.Many2one(
        'candidate.profile',
        string='Candidate',
        required=True,
        ondelete='cascade',
        index=True,
    )
    position = fields.Char(string='Job Title / Position')
    organization = fields.Char(string='Company / Organization')
    employment_type = fields.Selection([
        ('full_time', 'Full Time'),
        ('permanent', 'Permanent'),
        ('contract', 'Contract'),
        ('internship', 'Internship'),
        ('part_time', 'Part Time'),
        ('freelance', 'Freelance / Temporary'),
    ], string='Employment Type', default='full_time')

    experience_type = fields.Selection([
        ('banking', 'Banking Sector'),
        ('non_banking_accountable', 'Non Banking - Accountable'),
        ('government', 'Government'),
        ('ngo', 'NGO / International'),
        ('other', 'Other'),
    ], string='Experience Type', default='banking')

    start_date = fields.Date(string='Start Date')
    end_date = fields.Date(string='End Date')
    is_current = fields.Boolean(string='Currently Working Here', default=False)
    exp_file = fields.Binary(string='Experience Attachment', attachment=True)
    exp_filename = fields.Char(string='Experience Filename')

    duration_years = fields.Float(
        string='Duration (Years)',
        compute='_compute_duration_years',
        store=True,
    )
    responsibilities = fields.Text(string='Key Responsibilities')
    active = fields.Boolean(default=True)

    @api.depends('start_date', 'end_date', 'is_current')
    def _compute_duration_years(self):
        for rec in self:
            if rec.start_date:
                stop = fields.Date.today() if rec.is_current or not rec.end_date else rec.end_date
                days = (stop - rec.start_date).days
                rec.duration_years = max(0.0, round(days / 365.25, 2))
            else:
                rec.duration_years = 0.0

    @api.constrains('candidate_id', 'start_date', 'end_date', 'is_current')
    def _check_experience_vs_graduation(self):
        today = fields.Date.today()
        for rec in self:
            if not rec.candidate_id or not rec.active:
                continue
            edus = rec.candidate_id.education_ids.filtered(lambda e: e.active and (e.graduation_year or e.end_date))
            if not edus:
                continue
            grad_dates = [e.graduation_year if e.graduation_year else e.end_date for e in edus if (e.graduation_year or e.end_date)]
            if not grad_dates:
                continue
            earliest_grad = min(grad_dates)
            earliest_year = earliest_grad.year
            max_years = max(0, today.year - earliest_year)

            if rec.start_date and rec.start_date.year < earliest_year:
                raise ValidationError(_(
                    "Work experience start date (%(start)s) cannot precede your graduation year (%(yr)d). "
                    "Professional experience must be acquired after graduation.",
                    start=rec.start_date,
                    yr=earliest_year,
                ))

            total_exp = sum(
                exp.duration_years for exp in rec.candidate_id.experience_ids
                if exp.active and exp.id != rec.id
            ) + (rec.duration_years or 0.0)
            if total_exp > (max_years + 1.0):
                raise ValidationError(_(
                    "Total experience (%(exp).1f years) cannot exceed the maximum years elapsed since graduation (%(max)d years based on graduation year %(yr)d).",
                    exp=total_exp,
                    max=max_years,
                    yr=earliest_year,
                ))

    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True


# -----------------------------------------------------------------------
# Candidate Certification
# -----------------------------------------------------------------------
class CandidateCertification(models.Model):
    _name = 'candidate.certification'
    _description = 'Candidate Certification'

    candidate_id = fields.Many2one(
        'candidate.profile',
        string='Candidate',
        required=True,
        ondelete='cascade',
        index=True,
    )
    name = fields.Char(string='Certification Title', required=True)
    issuing_organization = fields.Char(string='Issuing Organization')
    issue_date = fields.Date(string='Issue Date')
    has_expiry = fields.Boolean(string='Has Expiry Date', default=False)
    expiry_date = fields.Date(string='Expiration Date')
    cert_file = fields.Binary(string='Certificate Attachment', attachment=True)
    cert_filename = fields.Char(string='Certificate Filename')
    cert_url = fields.Char(string='Verification Link / URL')
    active = fields.Boolean(default=True)

    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True


# -----------------------------------------------------------------------
# Candidate Skill
# -----------------------------------------------------------------------
class CandidateSkill(models.Model):
    _name = 'candidate.skill'
    _description = 'Candidate Skill & Competency'

    candidate_id = fields.Many2one(
        'candidate.profile',
        string='Candidate',
        required=True,
        ondelete='cascade',
        index=True,
    )
    name = fields.Char(string='Skill Name', required=True)
    skill_name = fields.Char(string='Skill', compute='_compute_skill_name', inverse='_inverse_skill_name')
    level = fields.Selection([
        ('beginner', 'Beginner'),
        ('intermediate', 'Intermediate'),
        ('advanced', 'Advanced'),
        ('expert', 'Expert'),
    ], string='Proficiency Level', default='intermediate')
    proficiency = fields.Char(string='Proficiency', compute='_compute_proficiency', inverse='_inverse_proficiency')

    @api.depends('name')
    def _compute_skill_name(self):
        for rec in self:
            rec.skill_name = rec.name

    def _inverse_skill_name(self):
        for rec in self:
            rec.name = rec.skill_name

    @api.depends('level')
    def _compute_proficiency(self):
        level_labels = dict(self._fields['level'].selection)
        for rec in self:
            rec.proficiency = level_labels.get(rec.level, rec.level or 'Intermediate')

    def _inverse_proficiency(self):
        for rec in self:
            if rec.proficiency:
                val = rec.proficiency.lower()
                for k, v in self._fields['level'].selection:
                    if val in (k.lower(), v.lower()):
                        rec.level = k
                        break
    active = fields.Boolean(default=True)

    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True


# -----------------------------------------------------------------------
# Candidate Language
# -----------------------------------------------------------------------
class CandidateLanguage(models.Model):
    _name = 'candidate.language'
    _description = 'Candidate Language Proficiency'

    candidate_id = fields.Many2one(
        'candidate.profile',
        string='Candidate',
        required=True,
        ondelete='cascade',
        index=True,
    )
    name = fields.Char(string='Language', required=True)
    proficiency = fields.Selection([
        ('basic', 'Basic'),
        ('fluent', 'Fluent'),
        ('native', 'Native / Mother Tongue'),
    ], string='Proficiency', default='fluent')
    active = fields.Boolean(default=True)

    @api.constrains('candidate_id', 'name', 'active')
    def _check_unique_language(self):
        for rec in self:
            if not rec.active or not rec.name:
                continue
            duplicate = self.search([
                ('id', '!=', rec.id),
                ('candidate_id', '=', rec.candidate_id.id),
                ('name', '=ilike', rec.name.strip()),
                ('active', '=', True)
            ], limit=1)
            if duplicate:
                raise ValidationError(_("The language '%s' has already been added to your profile. Each language must be distinct.") % rec.name)

    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True


# -----------------------------------------------------------------------
# Candidate Reference
# -----------------------------------------------------------------------
class CandidateReference(models.Model):
    _name = 'candidate.reference'
    _description = 'Candidate Referee'

    candidate_id = fields.Many2one(
        'candidate.profile',
        string='Candidate',
        required=True,
        ondelete='cascade',
        index=True,
    )
    name = fields.Char(string='Referee Name', required=True)
    position = fields.Char(string='Position / Title')
    organization = fields.Char(string='Organization')
    phone = fields.Char(string='Phone Number')
    email = fields.Char(string='Email Address')
    active = fields.Boolean(default=True)

    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True


# -----------------------------------------------------------------------
# Candidate Document
# -----------------------------------------------------------------------
class CandidateDocument(models.Model):
    _name = 'candidate.document'
    _description = 'Candidate Supporting Document'

    candidate_id = fields.Many2one(
        'candidate.profile',
        string='Candidate',
        required=True,
        ondelete='cascade',
        index=True,
    )
    name = fields.Char(string='Document Title', required=True)
    attachment = fields.Binary(string='File Content', attachment=False)
    filename = fields.Char(string='Filename')
    document_url = fields.Char(string='Document Link / URL')
    active = fields.Boolean(default=True)

    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True
