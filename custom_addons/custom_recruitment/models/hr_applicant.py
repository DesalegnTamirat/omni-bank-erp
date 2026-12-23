# -*- coding: utf-8 -*-
"""
hr_applicant.py
Extends the core hr.applicant model with custom recruitment fields required
by Bunna Bank's recruitment process (Internal / External recruitment journeys).
"""
from datetime import date, datetime
from email.policy import default

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError
import logging

_logger = logging.getLogger(__name__)


# # ── Applicant qualification line ───────────────────────────────────────────
# class ApplicantQualificationLine(models.Model):
#     _name = 'applicant.qualification.line'
#     _description = 'Applicant Qualification Line'
# 
#     applicant_id = fields.Many2one(
#         'hr.applicant', string='Applicant',
#         required=True, ondelete='cascade', index=True,
#     )
#     qualification = fields.Many2one(
#         'recruitment.qualification', string='Qualification',
#     )
#     requirement = fields.Char(string='Requirement')
#     response = fields.Char(string='Response / Achieved')
#     active = fields.Boolean(default=True)
# 
#     def unlink(self):
#         """ Soft delete: Archive records instead of removing from DB """
#         for rec in self:
#             rec.write({'active': False})
#         return True
# 
# 
# # ── Applicant experience line ──────────────────────────────────────────────
# class ApplicantExperienceLine(models.Model):
#     _name = 'applicant.experience.line'
#     _description = 'Applicant Experience Line'
# 
#     applicant_id = fields.Many2one(
#         'hr.applicant', string='Applicant',
#         required=True, ondelete='cascade', index=True,
#     )
#     experience = fields.Many2one(
#         'recruitment.experience', string='Experience',
#     )
#     requirement = fields.Char(string='Requirement')
#     response = fields.Char(string='Response / Achieved')
# 
# 
# # ── Applicant competency line ──────────────────────────────────────────────
# class ApplicantCompetencyLine(models.Model):
#     _name = 'applicant.competency.line'
#     _description = 'Applicant Competency Line'
# 
#     applicant_id = fields.Many2one(
#         'hr.applicant', string='Applicant',
#         required=True, ondelete='cascade', index=True,
#     )
#     competencies = fields.Many2one(
#         'competency.competency', string='Competency',
#     )
#     requirement = fields.Char(string='Requirement')
#     response = fields.Char(string='Response / Achieved')
#     active = fields.Boolean(default=True)
# 
#     def unlink(self):
#         """ Soft delete: Archive records instead of removing from DB """
#         for rec in self:
#             rec.write({'active': False})
#         return True


# ── hr.applicant extension ─────────────────────────────────────────────────
class HrApplicantCustom(models.Model):
    """Extends hr.applicant with Bunna Bank recruitment-specific fields."""
    _inherit = 'hr.applicant'

    # ── Application classification ─────────────────────────────────────────
    application_type = fields.Selection([
        ('Internal', 'Internal'),
        ('External', 'External'),
    ], string='Application Type', default='External',
        help='Whether this is an internal transfer/promotion or external hire.')

    app_reference = fields.Many2one(
        'job.vacancy', string='Vacancy Reference',
        domain=[
            ('reference', '!=', 'New'),
            ('reference', '!=', False),
            ('reference', 'not like', 'BB/INT/%'),
            ('reference', 'not like', 'BB/LAT/%'),
            '|',
            ('reference', '=like', 'BB/EXT/%'),
            ('sourcing_type', '=', 'external'),
        ],
        help='Links this applicant to an external job vacancy.',
    )
    vacancy_reference = fields.Char(
        string='Vacancy No.',
        related='app_reference.reference', store=True, readonly=True,
    )
    preferred_location = fields.Char(
        string='Preferred Location',
        help='Applicant preferred work location.',
    )
    workunit_preference_ids = fields.One2many(
        'candidate.workunit.preference', 'applicant_id', string='Work Unit Preferences'
    )
    first_choice_work_unit_id = fields.Many2one(
        'operating.unit', string='1st Preference Work Unit', compute='_compute_workunit_preferences', store=True
    )
    second_choice_work_unit_id = fields.Many2one(
        'operating.unit', string='2nd Preference Work Unit', compute='_compute_workunit_preferences', store=True
    )
    third_choice_work_unit_id = fields.Many2one(
        'operating.unit', string='3rd Preference Work Unit', compute='_compute_workunit_preferences', store=True
    )
    preference_summary = fields.Char(
        string='Work Unit Preferences Summary', compute='_compute_workunit_preferences', store=True
    )

    @api.depends('workunit_preference_ids', 'workunit_preference_ids.operating_unit_id', 'workunit_preference_ids.preference_rank')
    def _compute_workunit_preferences(self):
        for rec in self:
            prefs = rec.workunit_preference_ids.sorted('preference_rank')
            rec.first_choice_work_unit_id = prefs[0].operating_unit_id if len(prefs) >= 1 else False
            rec.second_choice_work_unit_id = prefs[1].operating_unit_id if len(prefs) >= 2 else False
            rec.third_choice_work_unit_id = prefs[2].operating_unit_id if len(prefs) >= 3 else False
            if prefs:
                summary_parts = [f"{p.preference_label}: {p.operating_unit_id.name}" for p in prefs if p.operating_unit_id]
                rec.preference_summary = ", ".join(summary_parts)
                rec.preferred_location = rec.preference_summary
            elif not rec.preference_summary:
                rec.preference_summary = rec.preferred_location or False
    candidate_score_id = fields.Many2one(
        'recruitment.candidate.score', string='Candidate Name',
        domain="[('vacancy_id', '=', app_reference)]",
        help='Link to the candidate score record for this applicant.',
    )
    # ── Bunna Bank Account Snapshot ─────────────────────────────────────────
    bunna_account_number = fields.Char(string='Bunna Account Number')
    bunna_account_name = fields.Char(string='Bunna Account Holder Name')
    bunna_account_type = fields.Char(string='Bunna Account Type')
    bunna_account_status = fields.Char(string='Bunna Account Status')
    bunna_branch_name = fields.Char(string='Bunna Branch Name')
    bunna_account_phone = fields.Char(string='Bunna Account Phone')

    employment_letter_id = fields.Many2one(
        'recruitment.employment.letter', string='Employment Letter',
        copy=False, readonly=True,
        help='Official Employment Letter generated for external hire.'
    )

    # ── External ATS Candidate Profile Link ─────────────────────────────────
    candidate_profile_id = fields.Many2one(
        'candidate.profile',
        string='Candidate Master Profile',
        ondelete='set null',
        index=True,
        help='Link to the applicant\'s master candidate profile / electronic CV.',
    )
    total_experience_years = fields.Float(
        string="Total Exp (Years)",
        compute="_compute_weighted_experience",
        store=True,
        readonly=True,
        help="Weighted total experience calculated for this vacancy based on hiring workunit rules."
    )
    raw_banking_experience = fields.Float(
        related='candidate_profile_id.banking_experience',
        string="Banking Exp (Years)",
        readonly=True,
        store=True,
    )
    raw_non_banking_experience = fields.Float(
        related='candidate_profile_id.non_banking_experience',
        string="Raw Non-Banking Exp (Years)",
        readonly=True,
        store=True,
    )
    weighted_non_banking_experience = fields.Float(
        string="Weighted Non-Banking Exp (Years)",
        compute="_compute_weighted_experience",
        store=True,
        readonly=True,
    )
    is_hr_or_it_workunit = fields.Boolean(
        string="HR/IT Workunit (Full Credit)",
        compute="_compute_weighted_experience",
        store=True,
        readonly=True,
    )
    highest_education = fields.Char(
        related='candidate_profile_id.highest_education',
        string="Highest Education",
        readonly=True,
    )
    latest_cgpa = fields.Float(
        related='candidate_profile_id.latest_cgpa',
        string="Latest CGPA",
        readonly=True,
    )
    cover_letter = fields.Text(
        string='Cover Letter',
        help='Vacancy-specific cover letter submitted by candidate.',
    )
    expected_salary = fields.Float(
        string='Expected Salary',
        help='Expected monthly salary in ETB.',
    )
    notice_period_days = fields.Integer(
        string='Notice Period (Days)',
        help='Notice period required with current employer.',
    )

    # ── Assessment Scheduling & Notification Tracking for ATS Portal ─────────
    scheduled_exam_date = fields.Datetime(
        string="Scheduled Exam Date", compute="_compute_assessment_schedules"
    )
    scheduled_exam_location = fields.Char(
        string="Scheduled Exam Location", compute="_compute_assessment_schedules"
    )
    is_exam_notified = fields.Boolean(
        string="Exam Notified", compute="_compute_assessment_schedules"
    )
    scheduled_interview_date = fields.Datetime(
        string="Scheduled Interview Date", compute="_compute_assessment_schedules"
    )
    scheduled_interview_location = fields.Char(
        string="Scheduled Interview Location", compute="_compute_assessment_schedules"
    )
    is_interview_notified = fields.Boolean(
        string="Interview Notified", compute="_compute_assessment_schedules"
    )

    @api.depends(
        'candidate_profile_id.banking_experience',
        'candidate_profile_id.non_banking_experience',
        'candidate_profile_id.total_experience_years',
        'application_type',
        'app_reference',
        'app_reference.operating_unit_id',
        'app_reference.non_banking_exp_weight',
        'department_id',
        'job_id',
        'job_id.department_id'
    )
    def _compute_weighted_experience(self):
        for app in self:
            cand = app.candidate_profile_id
            raw_b = cand.banking_experience if cand else 0.0
            raw_nb = cand.non_banking_experience if cand else 0.0
            raw_tot = cand.total_experience_years if cand else (raw_b + raw_nb)

            weight_override = False
            if app.app_reference and getattr(app.app_reference, 'non_banking_exp_weight', False):
                weight_override = app.app_reference.non_banking_exp_weight

            ou = False
            dept = False
            if app.app_reference:
                ou = getattr(app.app_reference, 'operating_unit_id', False)
                if hasattr(app.app_reference, 'department_id') and app.app_reference.department_id:
                    dept = app.app_reference.department_id
            if not dept:
                dept = app.department_id or (app.job_id and app.job_id.department_id)

            is_hr_it = False
            if ou:
                ou_name = (ou.name or '').lower()
                ou_code = (getattr(ou, 'code', '') or '').lower()
                if getattr(ou, 'full_non_banking_credit', False) or any(kw in ou_name or kw in ou_code for kw in ['hr', 'human resource', 'people', 'talent', 'culture', 'it', 'information technology', 'ict', 'software', 'digital', 'system']):
                    is_hr_it = True

            if not is_hr_it and dept:
                dept_name = (dept.name or '').lower()
                dept_code = (getattr(dept, 'code', '') or '').lower()
                if getattr(dept, 'full_non_banking_credit', False) or any(kw in dept_name or kw in dept_code for kw in ['hr', 'human resource', 'people', 'talent', 'culture', 'it', 'information technology', 'ict', 'software', 'digital', 'system']):
                    is_hr_it = True

            app.is_hr_or_it_workunit = is_hr_it

            # Apply non-banking experience weighting rule ONLY for External vacancies
            is_external = (app.application_type == 'External') or (app.app_reference and getattr(app.app_reference, 'sourcing_type', '') in ('external', 'both'))
            if is_external:
                weight = weight_override if weight_override is not False else (1.0 if is_hr_it else 0.5)
                w_nb = round(raw_nb * weight, 2)
                app.weighted_non_banking_experience = w_nb
                app.total_experience_years = round(raw_b + w_nb, 2)
            else:
                app.weighted_non_banking_experience = round(raw_nb, 2)
                app.total_experience_years = round(raw_tot, 2)

    def _compute_assessment_schedules(self):
        ExtSelCand = self.env['external.recruitment.selected.candidates'].sudo()

        for app in self:
            exam_dt = False
            exam_loc = 'Main Branch'
            exam_notif = False
            inter_dt = False
            inter_loc = 'Head Office'
            inter_notif = False

            # Find matching candidate record ONLY for this applicant
            ext_cand = ExtSelCand.search([('applicant_name', '=', app.id)], limit=1, order='id desc')
            if not ext_cand and app.email_from:
                cand_domain = [('applicant_email', '=ilike', app.email_from)]
                if app.app_reference:
                    cand_domain.append(('ext_rec_sel_cand.vacancy_id', '=', app.app_reference.id))
                elif app.job_id:
                    cand_domain.append(('ext_rec_sel_cand.job_position', '=', app.job_id.id))
                ext_cand = ExtSelCand.search(cand_domain, limit=1, order='id desc')

            if ext_cand and ext_cand.ext_rec_sel_cand:
                parent_sel = ext_cand.ext_rec_sel_cand

                # Only include exam schedule if candidate is selected for exam / notified
                is_selected_for_exam = (
                    ext_cand.selection_type in ('exam', 'interview', 'selected')
                    or ext_cand.exam_notified == 'Yes'
                    or app.bunna_app_status in ('exam', 'interview')
                )
                if parent_sel.written_exam_date and (parent_sel.exam_scheduled == 'Yes' or ext_cand.exam_notified == 'Yes') and is_selected_for_exam:
                    exam_dt = parent_sel.written_exam_date
                    exam_loc = parent_sel.exam_location or 'Main Branch'
                    exam_notif = True

                # Only include interview schedule if candidate is selected for interview / notified
                is_selected_for_interview = (
                    ext_cand.selection_type in ('interview', 'selected')
                    or ext_cand.interview_notified == 'Yes'
                    or app.bunna_app_status in ('interview', 'approved', 'offer')
                )
                if parent_sel.interview_date and (parent_sel.interview_scheduled == 'Yes' or ext_cand.interview_notified == 'Yes') and is_selected_for_interview:
                    inter_dt = parent_sel.interview_date
                    inter_loc = parent_sel.interview_location or 'Head Office'
                    inter_notif = True

            app.scheduled_exam_date = exam_dt
            app.scheduled_exam_location = exam_loc
            app.is_exam_notified = exam_notif
            app.scheduled_interview_date = inter_dt
            app.scheduled_interview_location = inter_loc
            app.is_interview_notified = inter_notif
    # ── Bunna-specific application status tracking ────────────────────────
    # NOTE: core hr.applicant already defines 'application_status' as a
    # computed field (ongoing/hired/refused/archived). We use a separate
    # field 'bunna_app_status' to track the Bunna recruitment workflow stage
    # without overriding the core field.
    bunna_app_status = fields.Selection([
        ('draft', 'Draft'),
        ('shortlisted', 'Shortlisted'),
        ('exam', 'Selected for Exam'),
        ('interview', 'Selected for Interview'),
        ('offer', 'Offer Issued'),
        ('hired', 'Hired'),
        ('rejected', 'Rejected'),
    ], string='Bunna Application Status', default='hired', readonly=True, tracking=True)

    job_offer_status = fields.Selection([
        ('pending', 'Pending'),
        ('accepted', 'Accepted'),
        ('declined', 'Declined'),
    ], string='Job Offer Status', default='pending', tracking=True)

    # ── Pre-Employment Onboarding & Clearance Verification ─────────────────
    forensic_certificate = fields.Binary(
        string='Forensic / Police Clearance Certificate',
        attachment=True,
        help="Upload the official Police Clearance / Forensic Certificate."
    )
    forensic_certificate_filename = fields.Char(string='Forensic Certificate Filename')
    forensic_cleared = fields.Boolean(
        string='Forensic Clearance Verified',
        default=False,
        tracking=True,
        help="Check when the forensic / police clearance has been verified by HR."
    )

    medical_certificate = fields.Binary(
        string='Medical Examination Certificate',
        attachment=True,
        help="Upload the official Medical Fitness Examination Certificate."
    )
    medical_certificate_filename = fields.Char(string='Medical Certificate Filename')
    medical_cleared = fields.Boolean(
        string='Medical Examination Cleared',
        default=False,
        tracking=True,
        help="Check when the medical fitness examination has been cleared."
    )

    educational_docs_verified = fields.Boolean(
        string='Educational Credentials Verified',
        default=False,
        tracking=True,
        help="Check when all degree/diploma certificates and transcripts have been authenticated."
    )

    guarantor_form = fields.Binary(
        string='Guarantor / Reference Document',
        attachment=True,
        help="Upload the signed guarantor / reference form."
    )
    guarantor_form_filename = fields.Char(string='Guarantor Document Filename')

    rejection_reason = fields.Text(string='Rejection Reason')
    offer_letter_sent = fields.Boolean(string='Offer Letter Sent', default=False)
    contract_created_new = fields.Boolean(string='Contract Created', default=False)

    active_leave_status = fields.Char(
        string="Leave Status", compute="_compute_applicant_leave_status", store=False,
        help="Displays active leave status if applicant is currently an employee on leave."
    )
    active_disciplinary_status = fields.Selection(
        [
            ("none", "No Active Warning"),
            ("first_warning", "First Warning (Severity Level 4)"),
            ("second_warning", "Second Warning (Severity Level 3)"),
            ("last_written_warning", "Active Last Written Warning (Severity Level 1/2)"),
        ],
        string="Discipline Warning Level",
        compute="_compute_applicant_disciplinary_status",
        store=False,
        help="Pulled from Discipline Management (discipline.case) based on case severity levels."
    )

    @api.depends('internal_employee_id')
    def _compute_applicant_disciplinary_status(self):
        for rec in self:
            emp = rec.internal_employee_id
            if emp and 'discipline.case' in self.env:
                active_cases = self.env['discipline.case'].search([
                    ('employee_id', '=', emp.id),
                    ('state', '=', 'enforced'),
                ])
                if active_cases:
                    severities = set(active_cases.mapped('severity_level'))
                    punishments = set(active_cases.mapped('punishment_type'))
                    if {'level_1', 'level_2'} & severities or 'final_warning_penalty' in punishments:
                        rec.active_disciplinary_status = 'last_written_warning'
                    elif 'level_3' in severities or 'second_warning_penalty' in punishments:
                        rec.active_disciplinary_status = 'second_warning'
                    elif 'level_4' in severities or 'first_warning_penalty' in punishments:
                        rec.active_disciplinary_status = 'first_warning'
                    else:
                        rec.active_disciplinary_status = 'none'
                else:
                    rec.active_disciplinary_status = 'none'
            else:
                rec.active_disciplinary_status = 'none'

    @api.depends('internal_employee_id')
    def _compute_applicant_leave_status(self):
        today = fields.Date.context_today(self)
        for rec in self:
            emp = rec.internal_employee_id
            if emp:
                leaves = self.env['hr.leave'].search([
                    ('employee_id', '=', emp.id),
                    ('state', '=', 'validate'),
                    ('date_from', '<=', today),
                    ('date_to', '>=', today),
                ], limit=1)
                if leaves:
                    rec.active_leave_status = leaves.holiday_status_id.name if leaves.holiday_status_id else _("On Leave")
                else:
                    rec.active_leave_status = _("Active")
            else:
                rec.active_leave_status = _("N/A")


    def action_validate_completeness(self):
        """Validate applicant profile completeness. Automatically reject incomplete submissions."""
        for rec in self:
            missing = []
            if rec.application_type == 'External':
                if not (rec.partner_name or rec.name):
                    missing.append(_("Full Name"))
                if not rec.email_from:
                    missing.append(_("Email"))
                if not rec.partner_phone:
                    missing.append(_("Phone Number"))
                if not rec.gender:
                    missing.append(_("Gender"))
                if not rec.date_of_birth:
                    missing.append(_("Date of Birth"))
            elif rec.application_type == 'Internal':
                if not rec.internal_employee_id:
                    missing.append(_("Internal Employee"))

            if missing:
                reason = _("Rejected Incomplete Submission. Missing mandatory fields: %s") % ", ".join(missing)
                rec.write({
                    'bunna_app_status': 'rejected',
                    'rejection_reason': reason,
                    'active': False,
                })
                rec.message_post(body=reason)
                return False
        return True


    cv_attachment_id = fields.Many2one('ir.attachment', string='CV Attachment', compute='_compute_cv_attachment_id',
                                       store=False)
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
    active = fields.Boolean(default=True)

    def unlink(self):
        """ Soft delete: Archive records instead of removing from DB """
        for rec in self:
            rec.write({'active': False})
        return True

    def _compute_cv_attachment_id(self):
        for rec in self:
            att = self.env['ir.attachment'].search([
                ('res_model', '=', 'hr.applicant'),
                ('res_id', '=', rec.id)
            ], limit=1, order='id desc')
            rec.cv_attachment_id = att.id if att else False

    def _compute_cv_preview_html(self):
        import html
        for rec in self:
            url = False
            fn = 'CV_Document.pdf'
            if rec.candidate_profile_id and rec.candidate_profile_id.cv_file:
                fn = rec.candidate_profile_id.cv_filename or 'CV_Document.pdf'
                url = f"/web/content?model=candidate.profile&id={rec.candidate_profile_id.id}&field=cv_file&filename={html.escape(fn)}"
            elif rec.cv_attachment_id:
                fn = rec.cv_attachment_id.name or 'CV_Document.pdf'
                url = f"/web/content/{rec.cv_attachment_id.id}/{html.escape(fn)}"
            else:
                att = self.env['ir.attachment'].search([
                    ('res_model', '=', 'hr.applicant'),
                    ('res_id', '=', rec.id)
                ], limit=1, order='id desc')
                if att:
                    fn = att.name or 'CV_Document.pdf'
                    url = f"/web/content/{att.id}/{html.escape(fn)}"

            if url:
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
                    <p style="color: #6c757d; font-size: 13px; max-width: 450px; margin: 0 auto 15px auto;">No standalone CV attachment was found. You can review the complete structured electronic candidate resume under the <strong>Electronic CV Summary</strong> tab.</p>
                </div>
                """

    def _compute_profile_summary_html(self):
        import html
        for rec in self:
            if rec.candidate_profile_id:
                rec.profile_summary_html = rec.candidate_profile_id.profile_summary_html
            else:
                # Build from applicant's own records
                edu_rows = "".join([f"<div style='margin-bottom:8px; border-bottom:1px solid #eee; padding-bottom:4px;'><strong>{html.escape(q.qualification.qualification if q.qualification else '')}</strong> <span style='float:right; color:#888;'>CGPA/Score: {q.response or ''}</span></div>" for q in rec.qualification_id])
                exp_rows = "".join([f"<div style='margin-bottom:8px; border-bottom:1px solid #eee; padding-bottom:4px;'><strong>{html.escape(e.experience.experience if e.experience else '')}</strong> <span style='float:right; color:#888;'>{e.response or '0'} Yrs</span></div>" for e in rec.experiance_id])
                comp_rows = "".join([f"<span class='badge' style='background:#4a1515; color:#fff; margin:2px 4px; padding:5px 10px; border-radius:10px;'>{html.escape(getattr(c.competencies, 'competencies', '') or getattr(c.competencies, 'name', '') or '')}</span>" for c in rec.competencies_id if c.competencies])

                rec.profile_summary_html = f"""
                <div style="background:#ffffff; border:1px solid #e0e0e0; border-radius:12px; padding:25px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
                    <div style="border-bottom: 2px solid #4a1515; padding-bottom: 14px; margin-bottom: 18px;">
                        <h3 style="color:#4a1515; margin:0 0 4px 0;">{html.escape(rec.partner_name or rec.name or 'Candidate Profile')}</h3>
                        <div style="color:#666; font-size:13px;">
                            <span><i class="fa fa-envelope" style="color:#b38b59;"></i> {html.escape(rec.email_from or '')}</span> &nbsp;|&nbsp;
                            <span><i class="fa fa-phone" style="color:#b38b59;"></i> {html.escape(rec.partner_phone or '')}</span> &nbsp;|&nbsp;
                            <span>Position: {html.escape(rec.job_id.name if rec.job_id else '')}</span>
                        </div>
                    </div>
                    <div style="display:grid; grid-template-columns: 1fr 1fr; gap: 20px;">
                        <div>
                            <h5 style="color:#4a1515; border-bottom:1px solid #ddd; padding-bottom:4px;">Education Qualifications</h5>
                            {edu_rows or "<p style='color:#888; font-style:italic;'>No qualifications listed</p>"}
                        </div>
                        <div>
                            <h5 style="color:#4a1515; border-bottom:1px solid #ddd; padding-bottom:4px;">Work Experience</h5>
                            {exp_rows or "<p style='color:#888; font-style:italic;'>No experience listed</p>"}
                        </div>
                    </div>
                    <div style="margin-top:15px;">
                        <h5 style="color:#4a1515; border-bottom:1px solid #ddd; padding-bottom:4px;">Competencies &amp; Skills</h5>
                        <div>{comp_rows or "<p style='color:#888; font-style:italic;'>No competencies listed</p>"}</div>
                    </div>
                </div>
                """

    def action_preview_cv(self):
        self.ensure_one()
        url = False
        if self.candidate_profile_id and self.candidate_profile_id.cv_file:
            fn = self.candidate_profile_id.cv_filename or 'CV_Document.pdf'
            url = f"/web/content?model=candidate.profile&id={self.candidate_profile_id.id}&field=cv_file&filename={fn}"
        elif self.cv_attachment_id:
            url = f"/web/content/{self.cv_attachment_id.id}/{self.cv_attachment_id.name}"
        else:
            att = self.env['ir.attachment'].search([
                ('res_model', '=', 'hr.applicant'),
                ('res_id', '=', self.id)
            ], limit=1, order='id desc')
            if att:
                url = f"/web/content/{att.id}/{att.name}"

        if not url:
            raise UserError(_("No CV document found for applicant %s.") % (self.partner_name or self.name))
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_download_cv(self):
        self.ensure_one()
        att = self.cv_attachment_id
        if not att:
            att = self.env['ir.attachment'].search([
                ('res_model', '=', 'hr.applicant'),
                ('res_id', '=', self.id)
            ], limit=1, order='id desc')
        if not att:
            raise ValidationError(_("No CV attachment found for this applicant."))
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{att.id}?download=true',
            'target': 'new',
        }

    # ── Personal information ───────────────────────────────────────────────
    date_of_birth = fields.Date(string='Date of Birth')
    age = fields.Integer(string='Age', compute='_compute_age', store=True)
    place_of_birth = fields.Char(string='Place of Birth')
    gender = fields.Selection([
        ('male', 'Male'),
        ('female', 'Female'),
        ('other', 'Other'),
    ], string='Gender')

    # ── Work history / suitability flags ──────────────────────────────────
    worked_in_bunna_earlier = fields.Boolean(
        string='Previously Worked at Bunna Bank', default=False,
    )
    current_company = fields.Char(string='Current Company')
    current_working_location = fields.Char(string='Current Working Location')
    working_status = fields.Selection([
        ('employed', 'Employed'),
        ('unemployed', 'Unemployed'),
        ('self_employed', 'Self-Employed'),
    ], string='Working Status', default='unemployed')
    willing_to_join_immediately = fields.Boolean(
        string='Willing to Join Immediately', default=False,
    )
    date_of_availability = fields.Date(string='Date of Availability')
    functions = fields.Char(string='Functions', help='Internal compute helper flag.')
    prmt_emp = fields.Char(string='Promote Employee Flag', default='No')

    # ── Internal applicant details ─────────────────────────────────────────
    # NOTE: the DB already has an 'internal_employee_name' varchar column with
    # stored employee names. We keep that as a Char field for backward-compat
    # and introduce 'internal_employee_id' (Many2one) with a different DB column.
    internal_employee_name = fields.Char(
        string='Internal Employee Name (Legacy)',
        help='Previously stored as free text. Kept for backward compatibility.',
    )
    internal_employee_id = fields.Many2one(
        'hr.employee', string='Internal Employee',
        help='Select the internal employee applying for this vacancy.',
    )
    employee_work_unit = fields.Char(
        string='Current Work Unit',
        compute='_compute_employee_work_unit',
        store=False, readonly=True,
    )
    employee_number = fields.Char(
        string='Employee ID',
        compute='_compute_employee_number',
        store=False, readonly=True,
    )
    employee_grade = fields.Char(string='Employee Grade')
    employee_position = fields.Char(string='Current Position')
    manager = fields.Many2one('hr.employee', string='Direct Manager')
    promotion_date = fields.Date(string='Last Promotion Date')
    employment_start_date = fields.Date(
        string='Employment Start Date',
        compute='_compute_employment_start_date',
        readonly=True,
        store=False,
        help="Official employment start date. Automatically takes current date for new hires, readonly, and cannot accept backdates."
    )

    @api.depends('employee_id', 'employee_id.start_date', 'employee_id.service_hire_date', 'internal_employee_id', 'internal_employee_id.service_hire_date', 'internal_employee_id.start_date')
    def _compute_employment_start_date(self):
        today = fields.Date.context_today(self)
        for app in self:
            if app.employee_id:
                app.employment_start_date = app.employee_id.service_hire_date or app.employee_id.start_date or today
            elif app.internal_employee_id:
                app.employment_start_date = app.internal_employee_id.service_hire_date or app.internal_employee_id.start_date or today
            else:
                app.employment_start_date = today
    final_work_unit = fields.Many2one('hr.department', string='Assigned Work Unit', ondelete='set null')
    cc_workunits = fields.Many2many(
        'hr.department', string='CC Work Units',
        help="Additional departments CC'd on this application.",
    )

    # ── Qualifications / Experience / Competency tabs ─────────────────────
    qualification_id = fields.One2many(
        'hr_qualification_info_job', 'applicant_id',
        string='Education Qualifications',
    )
    experiance_id = fields.One2many(
        'hr_experience_info_job', 'applicant_id',
        string='Experience',
    )
    competencies_id = fields.One2many(
        'hr_competencies_info_job', 'applicant_id',
        string='Competencies',
    )
    hr_new_department_ids = fields.One2many(
        'hr_new_department_info_job', 'applicant_id',
        string='Vacancies',
    )

    # ── Computed fields ────────────────────────────────────────────────────
    @api.depends('date_of_birth')
    def _compute_age(self):
        today = fields.Date.today()
        for rec in self:
            if rec.date_of_birth:
                dob = rec.date_of_birth
                rec.age = (today - dob).days // 365
            else:
                rec.age = 0

    @api.constrains('date_of_birth')
    def _check_applicant_minimum_age(self):
        today = fields.Date.today()
        for rec in self:
            if rec.date_of_birth:
                if rec.date_of_birth > today:
                    raise ValidationError(_("Date of Birth cannot be in the future."))
                age = today.year - rec.date_of_birth.year - ((today.month, today.day) < (rec.date_of_birth.month, rec.date_of_birth.day))
                if age < 18:
                    raise ValidationError(_("Applicants must be at least 18 years old. Current age is %d years.") % age)

    @api.constrains('app_reference', 'candidate_profile_id')
    def _check_applicant_experience_requirement(self):
        for rec in self:
            if rec.application_type == 'External' and rec.app_reference and rec.candidate_profile_id:
                try:
                    vac_id = int(rec.app_reference)
                    vacancy = self.env['job.vacancy'].sudo().browse(vac_id)
                    if vacancy.exists():
                        min_exp = vacancy.minimum_experience_years or 0.0
                        bank_exp = vacancy.banking_experience_required or 0.0
                        cand = rec.candidate_profile_id
                        cand_exp = cand.total_experience or cand.total_experience_years or 0.0
                        has_exp = bool(cand.experience_ids and cand_exp > 0)
                        if (min_exp > 0 or bank_exp > 0) and not has_exp:
                            exp_needed = f"{min_exp:g} year(s)" if min_exp > 0 else f"{bank_exp:g} year(s) banking"
                            raise ValidationError(_(
                                "You are not allowed to apply for this vacancy without work experience. "
                                "This position requires a minimum of %s of experience. "
                                "You can only apply for fresh graduate vacancies or vacancies requiring 0 years of experience."
                            ) % exp_needed)
                except (ValueError, TypeError):
                    pass


    @api.depends('internal_employee_id')
    def _compute_employee_work_unit(self):
        for rec in self:
            rec.employee_work_unit = rec.internal_employee_id.department_id.name or ''

    @api.depends('internal_employee_id')
    def _compute_employee_number(self):
        for rec in self:
            rec.employee_number = rec.internal_employee_id.barcode or ''

    def _sync_vacancy_candidate_scores(self, vacancy):
        """
        Synchronizes evaluated candidates from external / internal selection tables
        into recruitment.candidate.score so they can be selected by candidate name on the applicant form.
        """
        if not vacancy:
            return
        Score = self.env['recruitment.candidate.score'].sudo()

        # 1. External candidates
        if 'external.recruitment.selected.candidates' in self.env:
            ExtCand = self.env['external.recruitment.selected.candidates'].sudo()
            ext_cands = ExtCand.search([
                '|',
                ('ext_rec_sel_cand.vacancy_id', '=', vacancy.id),
                ('ext_rec_sel_cand.vacancy_reference', '=', vacancy.reference)
            ], order='rank asc, weighted_score desc, id desc')
            for c in ext_cands:
                app_rec = c.applicant_name
                cand_name = (c.emp_name or (app_rec.partner_name if app_rec else False) or (app_rec.name if app_rec else False) or '').strip()
                if not cand_name:
                    continue

                status_map = {
                    'selected': 'selected',
                    'reserved': 'reserve',
                    'rejected': 'rejected',
                    'interview': 'pending',
                    'exam': 'pending',
                    'shortlisted': 'pending',
                }
                sel_st = status_map.get((c.selection_type or '').lower(), 'pending')

                existing = Score.search([
                    ('vacancy_id', '=', vacancy.id),
                    '|',
                    ('applicant_id', '=', app_rec.id if app_rec else 0),
                    ('candidate_name', '=ilike', cand_name)
                ], limit=1)

                vals = {
                    'vacancy_id': vacancy.id,
                    'applicant_id': app_rec.id if app_rec else False,
                    'candidate_name': cand_name,
                    'written_score': c.written_exam_score or 0.0,
                    'interview_score': c.interview_score or 0.0,
                    'final_score': c.weighted_score or 0.0,
                    'rank': c.rank or 0,
                    'selection_status': sel_st,
                }
                if existing:
                    existing.write(vals)
                else:
                    Score.create(vals)

        # 2. Internal candidates
        if 'new.internal.recruitment.selected.candidates' in self.env:
            IntCand = self.env['new.internal.recruitment.selected.candidates'].sudo()
            int_cands = IntCand.search([
                '|',
                ('new_int_sel_cand.vacancy_id', '=', vacancy.id),
                ('new_int_sel_cand.vacancy_reference', '=', vacancy.reference)
            ], order='rank asc, weighted_score desc, id desc')
            for ic in int_cands:
                emp = ic.emp_name
                if not emp:
                    continue
                status_map = {
                    'selected': 'selected',
                    'reserve': 'reserve',
                    'rejected': 'rejected',
                    'disqualified': 'disqualified',
                }
                sel_st = status_map.get((ic.selection_status or '').lower(), 'pending')
                existing = Score.search([
                    ('vacancy_id', '=', vacancy.id),
                    ('employee_id', '=', emp.id)
                ], limit=1)
                vals = {
                    'vacancy_id': vacancy.id,
                    'employee_id': emp.id,
                    'candidate_name': emp.name,
                    'pms_score': ic.pms_score or 0.0,
                    'written_score': ic.written_exam_score or 0.0,
                    'interview_score': ic.interview_score or 0.0,
                    'final_score': ic.weighted_score or 0.0,
                    'rank': ic.rank or 0,
                    'selection_status': sel_st,
                }
                if existing:
                    existing.write(vals)
                else:
                    Score.create(vals)

    # ── Onchange: cascade vacancy reference fields ─────────────────────────
    def _apply_candidate_profile_data(self, cand):
        """Populates demographics, contact, and employment availability fields directly onto applicant from ATS candidate profile."""
        for app in self:
            if not cand:
                continue
            app.candidate_profile_id = cand.id
            if cand.name and cand.name != 'Unknown':
                app.partner_name = cand.name
            if cand.email:
                app.email_from = cand.email
            if cand.phone:
                app.partner_phone = cand.phone
            if hasattr(app, 'linkedin_profile') and getattr(cand, 'linkedin_url', False):
                app.linkedin_profile = cand.linkedin_url

            # 1. Demographics
            dob = cand.dob or getattr(cand, 'birth_date', False)
            if dob:
                app.date_of_birth = dob
                today = fields.Date.today()
                app.age = (today - dob).days // 365
            elif hasattr(cand, 'age') and cand.age:
                app.age = cand.age
            if cand.gender:
                app.gender = cand.gender
            if cand.place_of_birth or getattr(cand, 'city', False):
                app.place_of_birth = cand.place_of_birth or getattr(cand, 'city', False)

            # 2. Employment & Availability
            if cand.worked_in_bunna_earlier:
                app.worked_in_bunna_earlier = (cand.worked_in_bunna_earlier == 'yes')
            if cand.current_company:
                app.current_company = cand.current_company
            if getattr(cand, 'city', False) or getattr(cand, 'address', False):
                app.current_working_location = getattr(cand, 'city', False) or getattr(cand, 'address', False)
            if cand.working_status:
                if cand.working_status in dict(app._fields['working_status'].selection):
                    app.working_status = cand.working_status
                elif cand.working_status == 'employed':
                    app.working_status = 'employed'
                else:
                    app.working_status = 'unemployed'
            if hasattr(cand, 'join_immediately'):
                app.willing_to_join_immediately = bool(cand.join_immediately)
            if hasattr(cand, 'date_of_availability') and cand.date_of_availability:
                app.date_of_availability = cand.date_of_availability

            app.bunna_app_status = 'hired'

    @api.onchange('app_reference')
    def _onchange_app_reference(self):
        for rec in self:
            if rec.app_reference:
                rec.application_type = (
                    'Internal' if rec.app_reference.internal_movement_type in ('internal', 'promotion', 'lateral', 'transfer')
                    else 'External'
                )
                job = getattr(rec.app_reference, 'job_position', False) or getattr(rec.app_reference, 'job_id', False)
                if job:
                    rec.job_id = job.id
                dept = getattr(rec.app_reference, 'department_id', False) or getattr(rec.app_reference, 'work_unit_id', False)
                if dept:
                    rec.department_id = dept.id
                rec.bunna_app_status = 'hired'
                rec._sync_vacancy_candidate_scores(rec.app_reference)
                return {'domain': {'candidate_score_id': [('vacancy_id', '=', rec.app_reference.id)]}}

    @api.onchange('candidate_score_id')
    def _onchange_candidate_score_id(self):
        for rec in self:
            if rec.candidate_score_id:
                score = rec.candidate_score_id
                if not rec.app_reference and score.vacancy_id:
                    rec.app_reference = score.vacancy_id.id
                if score.vacancy_id:
                    if score.vacancy_id.job_position:
                        rec.job_id = score.vacancy_id.job_position.id
                    elif score.vacancy_id.job_id:
                        rec.job_id = score.vacancy_id.job_id.id

                cand_name = score.candidate_name
                if cand_name and cand_name != 'Unknown':
                    rec.partner_name = cand_name

                # Resolve Candidate Profile (Electronic CV / ATS profile)
                cand_profile = False
                if score.applicant_id and score.applicant_id.candidate_profile_id:
                    cand_profile = score.applicant_id.candidate_profile_id
                elif score.candidate_name:
                    cand_profile = self.env['candidate.profile'].sudo().search([
                        ('name', '=ilike', score.candidate_name.strip())
                    ], limit=1)

                if cand_profile:
                    rec._apply_candidate_profile_data(cand_profile)
                else:
                    if score.applicant_id:
                        app = score.applicant_id
                        if app.email_from:
                            rec.email_from = app.email_from
                        if app.partner_phone:
                            rec.partner_phone = app.partner_phone
                        if hasattr(app, 'linkedin_profile') and app.linkedin_profile:
                            rec.linkedin_profile = app.linkedin_profile
                        if hasattr(app, 'date_of_birth') and app.date_of_birth:
                            rec.date_of_birth = app.date_of_birth
                        if hasattr(app, 'gender') and app.gender:
                            rec.gender = app.gender
                        if hasattr(app, 'place_of_birth') and app.place_of_birth:
                            rec.place_of_birth = app.place_of_birth
                    elif score.employee_id:
                        emp = score.employee_id
                        rec.email_from = emp.work_email or emp.private_email
                        rec.partner_phone = emp.work_phone or emp.mobile_phone
                        if hasattr(emp, 'gender') and emp.gender:
                            rec.gender = emp.gender

                # Check external selected candidates if email or phone still empty
                if not rec.email_from and score.vacancy_id:
                    ext_cand = self.env['external.recruitment.selected.candidates'].search([
                        '|',
                        ('ext_rec_sel_cand.vacancy_id', '=', score.vacancy_id.id),
                        ('ext_rec_sel_cand.vacancy_reference', '=', score.vacancy_id.reference),
                        '|',
                        ('emp_name', '=ilike', score.candidate_name or ''),
                        ('applicant_name', '=', score.applicant_id.id if score.applicant_id else 0)
                    ], limit=1)
                    if ext_cand:
                        if ext_cand.applicant_email and not rec.email_from:
                            rec.email_from = ext_cand.applicant_email
                        if ext_cand.applicant_phone and not rec.partner_phone:
                            rec.partner_phone = ext_cand.applicant_phone

                rec.bunna_app_status = 'hired'
                rec.check_candidate_blacklist()

    def check_candidate_blacklist(self):
        """Checks blacklist pool for applicant (works both on saved records and in onchange)."""
        for rec in self:
            blacklist = self.env["blacklist.pool"].sudo()
            partner_name = (rec.partner_name or getattr(rec.candidate_score_id, 'candidate_name', '') or '').strip()
            result = blacklist.is_blacklisted(name=partner_name) if partner_name else False
            if result:
                rec.blacklist_checked = True
                rec.blacklist_status = "flagged"
            elif partner_name:
                rec.blacklist_checked = True
                rec.blacklist_status = "clear"
            else:
                rec.blacklist_checked = False
                rec.blacklist_status = "not_checked"
            return result

    # ── Duplicate Employee Registration Check ──────────────────────────────
    def _check_duplicate_employee_registration(self):
        """
        Validate that the candidate is not already registered as an employee in the system
        or from the same vacancy with identical attributes (properties: candidate profile, name, email, phone).
        """
        for applicant in self:
            cand_name = (applicant.partner_name or getattr(applicant, 'name', '') or '').strip()
            email = (applicant.email_from or '').strip().lower()
            phone = (getattr(applicant, 'partner_phone', False) or '').strip()
            vacancy = getattr(applicant, 'app_reference', None)
            cand_profile = getattr(applicant, 'candidate_profile_id', None)

            # 1. Applicant itself already has an employee linked
            if applicant.employee_id:
                raise UserError(_(
                    "Employee Already Registered!\n\n"
                    "Candidate '%(name)s' from this vacancy is already registered as Employee '%(emp)s' (ID: %(id)s).\n\n"
                    "Duplicate employee registration from the same vacancy is not permitted."
                ) % {
                    'name': cand_name,
                    'emp': applicant.employee_id.name,
                    'id': applicant.employee_id.identification_id or applicant.employee_id.id,
                })

            existing_emp = False
            matched_attributes = []

            # 2. Check if another applicant for the same vacancy has already created an employee
            if vacancy:
                domain_vacancy = [
                    ('id', '!=', applicant.id),
                    ('app_reference', '=', vacancy.id),
                    ('employee_id', '!=', False)
                ]
                match_or = []
                if cand_profile:
                    match_or.append(('candidate_profile_id', '=', cand_profile.id))
                if email:
                    match_or.append(('email_from', '=ilike', email))
                if phone and len(phone) >= 7:
                    match_or.append(('partner_phone', '=', phone))
                if cand_name:
                    match_or.append(('partner_name', '=ilike', cand_name))

                if match_or:
                    or_clause = ['|'] * (len(match_or) - 1) + match_or
                    other_app = self.env['hr.applicant'].sudo().search(domain_vacancy + or_clause, limit=1)
                    if other_app and other_app.employee_id:
                        existing_emp = other_app.employee_id
                        vac_ref = getattr(vacancy, 'reference', '') or getattr(vacancy, 'name', '') or str(vacancy.id)
                        matched_attributes.append(_("Vacancy Reference '%s'") % vac_ref)

            # 3. Check directly in hr.employee table for matching properties/attributes
            if not existing_emp:
                # Check candidate_profile_id if employee model has it
                if cand_profile and hasattr(self.env['hr.employee'], 'candidate_profile_id'):
                    found = self.env['hr.employee'].sudo().with_context(active_test=False).search([
                        ('candidate_profile_id', '=', cand_profile.id)
                    ], limit=1)
                    if found:
                        existing_emp = found
                        matched_attributes.append(_("Candidate Profile #%s") % cand_profile.id)

                # Check by Email (work_email or private_email)
                if not existing_emp and email:
                    found = self.env['hr.employee'].sudo().with_context(active_test=False).search([
                        '|', ('work_email', '=ilike', email), ('private_email', '=ilike', email)
                    ], limit=1)
                    if found:
                        existing_emp = found
                        matched_attributes.append(_("Email: %s") % email)

                # Check by Phone / Mobile
                if not existing_emp and phone and len(phone) >= 7:
                    clean_p = phone[-9:]
                    found = self.env['hr.employee'].sudo().with_context(active_test=False).search([
                        '|', ('mobile_phone', 'ilike', clean_p), ('phone_num', 'ilike', clean_p)
                    ], limit=1)
                    if found:
                        existing_emp = found
                        matched_attributes.append(_("Phone: %s") % phone)

                # Check by exact Name
                if not existing_emp and cand_name:
                    found = self.env['hr.employee'].sudo().with_context(active_test=False).search([
                        ('name', '=ilike', cand_name)
                    ], limit=1)
                    if found:
                        existing_emp = found
                        matched_attributes.append(_("Name: %s") % cand_name)

            if existing_emp:
                # Link applicant to this existing employee so the UI reflects it and hides button
                applicant.sudo().write({'employee_id': existing_emp.id})
                attr_desc = ", ".join(matched_attributes) if matched_attributes else _("identical properties")
                raise UserError(_(
                    "Employee Already Registered!\n\n"
                    "The employee who has the same attributes (properties: %(attrs)s) is already registered in the system as:\n\n"
                    "• Employee Name: %(emp)s\n"
                    "• Employee ID: %(id)s\n"
                    "• Status: %(status)s\n\n"
                    "Creating a duplicate employee from the same vacancy is not permitted."
                ) % {
                    'attrs': attr_desc,
                    'emp': existing_emp.name,
                    'id': existing_emp.identification_id or existing_emp.id,
                    'status': _('Active') if existing_emp.active else _('Archived'),
                })

    # ── Onboarding & Pre-Employment Verification Check ─────────────────────
    def _check_onboarding_prerequisites(self):
        """
        Enforce strict pre-employment verification before creating Employee or Contract.
        Mandatory checks for External Candidates:
        1. Offer Letter must be accepted.
        2. Forensic / Police Clearance Certificate must be provided & verified.
        3. Medical Examination / Fitness Certificate must be provided & cleared.
        """
        for rec in self:
            if rec.application_type == 'External':
                missing_checks = []

                # 1. Offer Letter Accepted check
                offer_accepted = (rec.job_offer_status == 'accepted')
                if not offer_accepted and 'recruitment.offer.letter' in self.env:
                    # Check linked offer letter in recruitment.offer.letter
                    accepted_offer = self.env['recruitment.offer.letter'].search([
                        '|', ('applicant_id', '=', rec.id),
                        ('candidate_email', '=ilike', (rec.email_from or '').strip()),
                        ('state', '=', 'accepted')
                    ], limit=1)
                    if accepted_offer:
                        offer_accepted = True
                        if rec.job_offer_status != 'accepted':
                            rec.job_offer_status = 'accepted'

                if not offer_accepted:
                    missing_checks.append(_("• Formal Offer Letter: Must be accepted by candidate (Job Offer Status = 'Accepted')"))

                # 2. Forensic / Police Clearance check
                if not (rec.forensic_certificate or rec.forensic_cleared):
                    missing_checks.append(_("• Forensic Certificate: Police Clearance / Forensic Certificate must be uploaded or verified"))

                # 3. Medical Fitness Certificate check
                if not (rec.medical_certificate or rec.medical_cleared):
                    missing_checks.append(_("• Medical Certificate: Medical Fitness / Examination Certificate must be uploaded or verified"))

                # 4. Mandatory Blacklist Pool Verification
                rec.check_candidate_blacklist()
                if rec.blacklist_status == 'flagged':
                    missing_checks.append(_("• Blacklist Check: Candidate '%s' is Flagged on the Inter-Bank Blacklist! Employment is strictly prohibited.") % rec.partner_name)

                if missing_checks:
                    raise UserError(_(
                        "Mandatory Pre-Employment Verification Incomplete!\n\n"
                        "Before creating the Employee record or Contract for %s, all required pre-employment verification checkpoints must be completed:\n\n"
                        "%s\n\n"
                        "Please update the 'Pre-Employment Verification & Clearance' section on this application before proceeding."
                    ) % (rec.partner_name or 'this applicant', "\n".join(missing_checks)))

    def _resolve_offer_letter(self):
        """Return the accepted (or active) Offer Letter for this applicant, if any."""
        self.ensure_one()
        if 'recruitment.offer.letter' not in self.env:
            return False
        Offer = self.env['recruitment.offer.letter'].sudo()
        or_parts = [
            ('applicant_id', '=', self.id),
            ('ext_candidate_id.applicant_name', '=', self.id),
        ]
        email = (self.email_from or '').strip()
        if email:
            or_parts.append(('candidate_email', '=ilike', email))
        name = (self.partner_name or self.name or '').strip()
        if name:
            or_parts.append(('candidate_name', '=ilike', name))

        # Combine OR clauses cleanly in Odoo domain prefix notation
        or_domain = ['|'] * (len(or_parts) - 1) + or_parts
        base_domain = list(or_domain)
        if self.app_reference:
            base_domain = ['&', ('vacancy_id', '=', self.app_reference.id)] + base_domain

        offer = Offer.search(base_domain + [('state', '=', 'accepted')], order='id desc', limit=1)
        if not offer and self.app_reference:
            # Retry without vacancy constraint in case offer was linked directly by applicant_id
            offer = Offer.search(
                [('applicant_id', '=', self.id), ('state', '=', 'accepted')],
                order='id desc', limit=1,
            )
        if not offer:
            offer = Offer.search(base_domain + [('state', 'in', ['sent', 'draft'])], order='id desc', limit=1)
        return offer

    # ── Resolve Job Grade & Operating Unit for New Employee ────────────────
    def _resolve_applicant_job_grade(self):
        """Finds or resolves the employee.grade record for this applicant."""
        self.ensure_one()
        offer = self._resolve_offer_letter()
        if offer and getattr(offer, 'job_grade', False):
            return offer.job_grade
        grade_rec = False
        if self.app_reference:
            grade_rec = getattr(self.app_reference, 'grade', False) or getattr(self.app_reference, 'job_grade', False)
        if not grade_rec and self.job_id:
            grade_rec = (
                getattr(self.job_id, 'grade', False)
                or getattr(self.job_id, 'job_grade', False)
                or getattr(self.job_id, 'grade_id', False)
            )
        if not grade_rec and self.employee_grade:
            grade_rec = self.env['employee.grade'].search([
                '|', ('grade_name', '=ilike', str(self.employee_grade).strip()),
                ('grade_code', '=ilike', str(self.employee_grade).strip())
            ], limit=1)
        if not grade_rec:
            # Safe fallback: pick the lowest/first active grade
            grade_rec = self.env['employee.grade'].search([], order='id asc', limit=1)
        return grade_rec

    def _get_employee_create_vals(self):
        vals = super()._get_employee_create_vals()
        grade_rec = self._resolve_applicant_job_grade()
        if grade_rec:
            vals['job_grade'] = grade_rec.id
            if hasattr(self.env['hr.employee'], 'grade'):
                vals['grade'] = grade_rec.id
            if hasattr(self.env['hr.employee'], 'grade_id'):
                vals['grade_id'] = grade_rec.id
            if hasattr(self.env['hr.employee'], 'emp_grade'):
                vals['emp_grade'] = grade_rec.grade_name

        # Always pass the Offer Letter salary as initial wage for new employee creation
        offer = self._resolve_offer_letter()
        if offer and offer.salary_figure and offer.salary_figure > 0:
            if 'wage' in self.env['hr.employee']._fields:
                vals['wage'] = float(offer.salary_figure)

        # Resolve destination operating unit
        ou = False
        if self.app_reference and getattr(self.app_reference, 'operating_unit_id', False):
            ou = self.app_reference.operating_unit_id
        elif offer and getattr(offer, 'operating_unit_id', False):
            ou = offer.operating_unit_id
        elif self.preferred_location:
            ou = self.env['operating.unit'].search([('name', '=ilike', self.preferred_location.strip())], limit=1)

        if ou and hasattr(self.env['hr.employee'], 'default_operating_unit_id'):
            vals['default_operating_unit_id'] = ou.id

        return vals

    # ── Button actions ─────────────────────────────────────────────────────
    def _populate_employee_from_applicant_and_profile(self, employee):
        """Populates employee personal info, demographics, address, and all Qualification & Criteria
        sub-tabs (Education Qualification, Experience, Competencies) from Candidate Profile (CV)."""
        self.ensure_one()
        if not employee:
            return

        cand = self.candidate_profile_id
        emp_write = {}

        # 1. Personal Information & Demographics (Image 2)
        if cand:
            if hasattr(employee, 'father_name') and not employee.father_name:
                emp_write['father_name'] = getattr(cand, 'father_name', False) or getattr(self, 'father_name', False)
            if hasattr(employee, 'grand_father_name') and not employee.grand_father_name:
                emp_write['grand_father_name'] = getattr(cand, 'grand_father_name', False) or getattr(self, 'grand_father_name', False)
            if hasattr(employee, 'mother_name') and not employee.mother_name:
                emp_write['mother_name'] = getattr(cand, 'mother_name', False)
            if hasattr(employee, 'birthday') and not employee.birthday:
                emp_write['birthday'] = cand.dob or cand.birth_date or getattr(self, 'date_of_birth', False)
            if hasattr(employee, 'date_of_birth') and not employee.date_of_birth:
                emp_write['date_of_birth'] = cand.dob or cand.birth_date or getattr(self, 'date_of_birth', False)
            if hasattr(employee, 'age') and not employee.age:
                emp_write['age'] = str(cand.age or getattr(self, 'age', '') or '')
            if hasattr(employee, 'gender') and not employee.gender:
                emp_write['gender'] = cand.gender or getattr(self, 'gender', False)
            if hasattr(employee, 'place_of_birth') and not employee.place_of_birth:
                emp_write['place_of_birth'] = cand.place_of_birth or getattr(self, 'place_of_birth', False)
            if hasattr(employee, 'blood_group') and not employee.blood_group:
                emp_write['blood_group'] = getattr(cand, 'blood_group', False)
            if hasattr(employee, 'house_number') and not employee.house_number:
                emp_write['house_number'] = getattr(cand, 'house_number', False)
            if hasattr(employee, 'city') and not employee.city:
                emp_write['city'] = cand.city or getattr(cand, 'city', False)
            if hasattr(employee, 'sub_city') and not employee.sub_city:
                emp_write['sub_city'] = getattr(cand, 'sub_city', False)
            if hasattr(employee, 'region') and not employee.region:
                emp_write['region'] = getattr(cand, 'region', False) or (cand.state_id.name if cand.state_id else False)
            if hasattr(employee, 'woreda') and not employee.woreda:
                emp_write['woreda'] = getattr(cand, 'woreda', False)
            if hasattr(employee, 'kebele') and not employee.kebele:
                emp_write['kebele'] = getattr(cand, 'kebele', False)
            if hasattr(employee, 'mobile_phone') and not employee.mobile_phone:
                emp_write['mobile_phone'] = self.partner_phone or cand.phone
            if hasattr(employee, 'work_phone') and not employee.work_phone:
                emp_write['work_phone'] = self.partner_phone or cand.phone
            if hasattr(employee, 'phone_num') and not employee.phone_num:
                emp_write['phone_num'] = cand.phone or self.partner_phone
            if hasattr(employee, 'personal_phone') and not employee.personal_phone:
                emp_write['personal_phone'] = cand.phone or self.partner_phone
            if hasattr(employee, 'private_phone') and not employee.private_phone:
                emp_write['private_phone'] = cand.phone or self.partner_phone
            if hasattr(employee, 'alternative_mobile') and not employee.alternative_mobile:
                emp_write['alternative_mobile'] = getattr(cand, 'alternative_mobile', False) or cand.phone
            if hasattr(employee, 'personal_email') and not employee.personal_email:
                emp_write['personal_email'] = cand.email or self.email_from
            if hasattr(employee, 'private_email') and not employee.private_email:
                emp_write['private_email'] = cand.email or self.email_from
            if hasattr(employee, 'work_email') and not employee.work_email:
                emp_write['work_email'] = self.email_from or cand.email
            if hasattr(employee, 'current_company') and not employee.current_company:
                emp_write['current_company'] = cand.current_company or getattr(self, 'current_company', False)
            if hasattr(employee, 'working_status') and not employee.working_status:
                emp_write['working_status'] = cand.working_status or getattr(self, 'working_status', False)
            if hasattr(employee, 'willing_to_join_immediately') and not employee.willing_to_join_immediately:
                emp_write['willing_to_join_immediately'] = getattr(self, 'willing_to_join_immediately', False) or ('yes' if cand.join_immediately else 'no')
            if hasattr(employee, 'date_of_availability') and not employee.date_of_availability:
                emp_write['date_of_availability'] = getattr(self, 'date_of_availability', False)
            if hasattr(employee, 'marital') and not employee.marital and hasattr(cand, 'marital_status'):
                emp_write['marital'] = cand.marital_status

        # Synchronize employment start date directly to the employee record
        start_val = getattr(self, 'employment_start_date', False) or getattr(self, 'date_of_availability', False) or fields.Date.context_today(self)
        if start_val:
            if hasattr(employee, 'start_date'):
                emp_write['start_date'] = start_val
            if hasattr(employee, 'service_hire_date'):
                emp_write['service_hire_date'] = start_val
            if hasattr(employee, 'service_start_date'):
                emp_write['service_start_date'] = start_val
            if hasattr(employee, 'probation_start_date'):
                emp_write['probation_start_date'] = start_val

        if emp_write:
            employee.sudo().write(emp_write)

        # 2. Education Qualifications Tab (Image 1 Sub-tab 1)
        if cand and cand.education_ids:
            # A. hr.employee.education (edu_ids)
            if hasattr(employee, 'edu_ids') and not employee.edu_ids:
                edu_vals = []
                for edu in cand.education_ids:
                    adm_y = edu.start_date.year if edu.start_date else 0
                    grad_y = edu.end_date.year if edu.end_date else (edu.graduation_year.year if hasattr(edu, 'graduation_year') and edu.graduation_year else 0)
                    prog_type = 'Full time'
                    if hasattr(edu, 'program_type') and edu.program_type and 'program_type' in edu._fields:
                        prog_type = dict(edu._fields['program_type'].selection).get(edu.program_type, 'Regular')
                    edu_vals.append((0, 0, {
                        'qualification': edu.qualification_name,
                        'specialization': edu.field_of_study,
                        'university': edu.institution,
                        'college_or_school': edu.institution,
                        'year_of_admission': adm_y,
                        'year_of_outcome': grad_y,
                        'cgpa_percentage': edu.cgpa or 0.0,
                        'fulltime': prog_type,
                    }))
                if edu_vals:
                    employee.sudo().write({'edu_ids': edu_vals})

            # B. employee.education (education_detail_ids)
            if 'employee.education' in self.env:
                existing_emp_edu = self.env['employee.education'].sudo().search([('employee_id', '=', employee.id)])
                if not existing_emp_edu:
                    valid_types = dict(self.env['employee.education']._fields['edu_type'].selection).keys() if 'edu_type' in self.env['employee.education']._fields and self.env['employee.education']._fields['edu_type'].selection else []
                    for edu in cand.education_ids:
                        lvl = getattr(edu, 'education_level', '')
                        etype = 'formal'
                        if lvl in ('diploma', 'tvet') and 'vocational' in valid_types:
                            etype = 'vocational'
                        elif 'formal' in valid_types:
                            etype = 'formal'
                        elif 'bachelor' in valid_types:
                            etype = 'bachelor'
                        elif valid_types:
                            etype = list(valid_types)[0]
                        else:
                            etype = False

                        edu_vals_dict = {
                            'employee_id': employee.id,
                            'from_date': edu.start_date,
                            'to_date': edu.end_date or (edu.graduation_year if hasattr(edu, 'graduation_year') else False),
                            'field': edu.field_of_study,
                            'school_name': edu.institution,
                            'CGPA': edu.cgpa or 0.0,
                            'qualification': edu.qualification_name,
                        }
                        if etype:
                            edu_vals_dict['edu_type'] = etype
                        self.env['employee.education'].sudo().create(edu_vals_dict)

            # C. hr_qualification_info_job (qualification_id)
            if hasattr(employee, 'qualification_id') and not employee.qualification_id and 'recruitment.qualification' in self.env:
                q_vals = []
                for edu in cand.education_ids:
                    q_rec = self.env['recruitment.qualification'].sudo().search([('qualification', '=ilike', edu.qualification_name)], limit=1)
                    if not q_rec and edu.qualification_name:
                        q_rec = self.env['recruitment.qualification'].sudo().create({'qualification': edu.qualification_name})
                    if q_rec:
                        q_vals.append((0, 0, {
                            'qualification': q_rec.id,
                            'requirement': edu.cgpa or 0.0,
                            'response': edu.cgpa or 0.0,
                        }))
                if q_vals:
                    employee.sudo().write({'qualification_id': q_vals})

        # 3. Experience Tab (Image 1 Sub-tab 2)
        if cand and cand.experience_ids:
            if hasattr(employee, 'experiance_id') and not employee.experiance_id and 'recruitment.experience' in self.env:
                exp_vals = []
                for exp in cand.experience_ids:
                    exp_rec = self.env['recruitment.experience'].sudo().search([('experience', '=ilike', exp.position)], limit=1)
                    if not exp_rec and exp.position:
                        exp_rec = self.env['recruitment.experience'].sudo().create({'experience': exp.position})
                    if exp_rec:
                        exp_vals.append((0, 0, {
                            'experience': exp_rec.id,
                            'requirement': exp.duration_years or 0.0,
                            'response': exp.duration_years or 0.0,
                        }))
                if exp_vals:
                    employee.sudo().write({'experiance_id': exp_vals})

            # hr.resume.line
            if 'hr.resume.line' in self.env:
                existing_res = self.env['hr.resume.line'].sudo().search([('employee_id', '=', employee.id)])
                if not existing_res:
                    for exp in cand.experience_ids:
                        self.env['hr.resume.line'].sudo().create({
                            'employee_id': employee.id,
                            'name': exp.position,
                            'date_start': exp.start_date,
                            'date_end': exp.end_date,
                            'description': exp.responsibilities or f"{exp.position} at {exp.organization}",
                            'organization_name': exp.organization,
                        })

        # 4. Competencies Tab (Image 1 Sub-tab 3)
        if cand and (cand.skill_ids or cand.certification_ids):
            if hasattr(employee, 'competencies_id') and not employee.competencies_id:
                skills_list = []
                for sk in cand.skill_ids:
                    skills_list.append((sk.name, sk.level or 'intermediate'))
                for cert in cand.certification_ids:
                    skills_list.append((cert.name, 'expert'))

                comp_vals = []
                seen_comps = set()
                if 'competency.competency' in self.env:
                    for s_name, s_lvl in skills_list:
                        c_rec = self.env['competency.competency'].sudo().search([('name', '=ilike', s_name)], limit=1)
                        if c_rec and c_rec.id not in seen_comps:
                            seen_comps.add(c_rec.id)
                            comp_vals.append((0, 0, {
                                'competencies': c_rec.id,
                                'requirement': 100.0,
                                'response': 100.0,
                            }))
                if comp_vals:
                    employee.sudo().write({'competencies_id': comp_vals})

    def create_employee_from_applicant(self):
        """Override core employee creation to enforce mandatory pre-employment verification and pass job grade."""
        self._check_duplicate_employee_registration()
        self._check_onboarding_prerequisites()
        grade_rec = self._resolve_applicant_job_grade()
        grade_id = grade_rec.id if grade_rec else False
        offer = self._resolve_offer_letter() if len(self) == 1 else False
        offer_salary = float(offer.salary_figure) if (offer and offer.salary_figure and offer.salary_figure > 0) else 0.0

        ctx = dict(
            self.env.context,
            default_job_grade=grade_id,
            job_history_reason='recruitment',
            recruitment_offer_salary=offer_salary or False,
        )
        res = super(HrApplicantCustom, self.with_context(ctx)).create_employee_from_applicant()

        # Guarantee job_grade on employee, auto-populate all profile/CV records, and handle versions
        for applicant in self:
            emp = applicant.employee_id
            if emp:
                applicant._populate_employee_from_applicant_and_profile(emp)

                # Ensure official employment start date is committed on newly registered employee
                if applicant.employment_start_date:
                    date_vals = {}
                    if hasattr(emp, 'start_date'):
                        date_vals['start_date'] = applicant.employment_start_date
                    if hasattr(emp, 'service_hire_date'):
                        date_vals['service_hire_date'] = applicant.employment_start_date
                    if hasattr(emp, 'service_start_date'):
                        date_vals['service_start_date'] = applicant.employment_start_date
                    if hasattr(emp, 'probation_start_date'):
                        date_vals['probation_start_date'] = applicant.employment_start_date
                    if date_vals:
                        emp.sudo().write(date_vals)

                if grade_rec:
                    emp_write = {}
                    if hasattr(emp, 'job_grade') and not emp.job_grade:
                        emp_write['job_grade'] = grade_rec.id
                    if hasattr(emp, 'emp_grade') and not emp.emp_grade:
                        emp_write['emp_grade'] = grade_rec.grade_name
                    if emp_write:
                        emp.sudo().write(emp_write)

                    if 'hr.version' in self.env:
                        versions = self.env['hr.version'].sudo().search([
                            ('employee_id', '=', emp.id),
                            ('job_grade', '=', False)
                        ])
                        if versions:
                            versions.write({'job_grade': grade_rec.id})

                # Enforce exact Offer Letter salary on hr.version (never step-up override)
                offer = applicant._resolve_offer_letter()
                if offer and offer.salary_figure and offer.salary_figure > 0 and 'hr.version' in self.env:
                    offer_wage = float(offer.salary_figure)
                    emp_versions = self.env['hr.version'].sudo().search([('employee_id', '=', emp.id)])
                    for ver in emp_versions:
                        if float(ver.wage or 0.0) != offer_wage:
                            ver.with_context(
                                wage_history_source='recruitment',
                                wage_history_effective_date=applicant.employment_start_date or fields.Date.context_today(applicant),
                                wage_history_reason='Offer Letter Salary',
                            ).write({'wage': offer_wage})
                    if 'hr.job.history' in self.env:
                        rec_hist = self.env['hr.job.history'].sudo().search([
                            ('employee_id', '=', emp.id),
                            ('reason_for_change', '=', 'recruitment'),
                        ], order='id desc', limit=1)
                        if rec_hist and float(rec_hist.new_wage or 0.0) != offer_wage:
                            rec_hist.write({'new_wage': offer_wage})

                # Automatically link created employee to any existing employment letters for this candidate
                if 'recruitment.employment.letter' in self.env:
                    letters = self.env['recruitment.employment.letter'].sudo().search([
                        ('employee_id', '=', False),
                        '|',
                        ('applicant_id', '=', applicant.id),
                        '|',
                        ('candidate_email', '=ilike', (applicant.email_from or '').strip()),
                        ('candidate_name', '=ilike', (applicant.partner_name or applicant.name or '').strip())
                    ])
                    if letters:
                        letters.write({
                            'employee_id': emp.id,
                            'applicant_id': applicant.id
                        })

                # Automatically provision Active Directory user account
                if hasattr(emp, 'action_sync_to_ad'):
                    try:
                        ad_res = emp.action_sync_to_ad()
                        if ad_res and isinstance(ad_res, dict) and ad_res.get('params'):
                            msg_type = ad_res['params'].get('type')
                            msg_text = ad_res['params'].get('message', '')
                            if msg_type == 'success':
                                applicant.message_post(body=_(
                                    "Active Directory account created: <b>%s</b> (%s)"
                                ) % (emp.ad_username or emp.name, emp.ad_upn or ''))
                            else:
                                applicant.message_post(body=_(
                                    "Active Directory sync notice: %s"
                                ) % msg_text)
                    except Exception as ad_err:
                        _logger.warning("Active Directory auto-sync on applicant creation failed: %s", ad_err)


        if 'hr.employee.probation' in self.env:
            try:
                self.env['hr.employee.probation'].sudo()._auto_sync_eligible_probations()
            except Exception as e:
                _logger.warning("Probation auto-sync on applicant employee creation failed: %s", e)

        return res

    def create_contract(self):
        """Triggers contract creation workflow after verifying mandatory checks and employee existence."""
        self._check_onboarding_prerequisites()
        if not self.employee_id:
            raise UserError(_("Please click 'Create Employee' first to create the employee record before creating a contract."))

        self.write({
            'contract_created_new': True,
            'bunna_app_status': 'hired',
        })

        if 'hr.contract' in self.env:
            existing_contract = self.env['hr.contract'].sudo().search([
                ('employee_id', '=', self.employee_id.id),
            ], limit=1)
            if not existing_contract:
                grade_rec = self._resolve_applicant_job_grade()
                offer = self._resolve_offer_letter()
                offer_wage = float(offer.salary_figure) if (offer and offer.salary_figure and offer.salary_figure > 0) else 0.0
                contract_vals = {
                    'name': _("Employment Contract - %s") % self.employee_id.name,
                    'employee_id': self.employee_id.id,
                    'job_id': self.job_id.id if self.job_id else self.employee_id.job_id.id,
                    'department_id': self.department_id.id if self.department_id else self.employee_id.department_id.id,
                    'wage': offer_wage or self.salary_proposed or self.expected_salary or 0.0,
                    'state': 'draft',
                }
                if grade_rec and 'job_grade' in self.env['hr.contract']._fields:
                    contract_vals['job_grade'] = grade_rec.id
                existing_contract = self.env['hr.contract'].sudo().create(contract_vals)

            return {
                'name': _('Employee Contract'),
                'type': 'ir.actions.act_window',
                'res_model': 'hr.contract',
                'res_id': existing_contract.id,
                'view_mode': 'form',
                'target': 'current',
            }

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Contract Created'),
                'message': _('Pre-employment verification passed. Contract has been initialized for %s.') % (self.partner_name or self.name),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def promote_employee(self):
        """Placeholder: triggers internal employee promotion workflow."""
        self.write({'prmt_emp': 'Yes'})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Employee Promoted'),
                'message': _('Promotion has been initiated for %s.') % self.partner_name,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_applicant_send(self):
        """Placeholder: triggers offer letter sending workflow."""
        self.write({'offer_letter_sent': True})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Offer Letter Sent'),
                'message': _('Offer Letter has been sent for %s.') % self.partner_name,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    @api.onchange('job_id')
    def _onchange_job_id_sync_criteria(self):
        if not self.job_id:
            return
        
        # Clear existing lines first
        self.qualification_id = [(5, 0, 0)]
        self.experiance_id = [(5, 0, 0)]
        self.competencies_id = [(5, 0, 0)]
        
        # Inherit qualifications
        qual_lines = []
        for line in self.job_id.qualification_id:
            qual_lines.append((0, 0, {
                'qualification': line.qualification.id,
                'requirement': str(line.requirement or ''),
                'response': str(line.response or ''),
            }))
        self.qualification_id = qual_lines
        
        # Inherit experiences
        exp_lines = []
        for line in self.job_id.experiance_id:
            exp_lines.append((0, 0, {
                'experience': line.experience.id,
                'requirement': str(line.requirement or ''),
                'response': str(line.response or ''),
            }))
        self.experiance_id = exp_lines
        
        # Inherit competencies
        comp_lines = []
        for line in self.job_id.competencies_id:
            comp_lines.append((0, 0, {
                'competencies': line.competencies.id,
                'requirement': str(line.requirement or ''),
                'response': str(line.response or ''),
            }))
        self.competencies_id = comp_lines


    def _auto_sync_external_recruitment_eligible(self):
        ExtRecModel = self.env['employee.recruitment.external'].sudo().with_context(active_test=False)
        EligModel = self.env['external.recruitment.eligible.employees'].sudo().with_context(active_test=False)
        for app in self:
            vac = app.app_reference
            if (not vac or not vac.exists()) and app.vacancy_reference:
                vac = self.env['job.vacancy'].sudo().search([('reference', '=', app.vacancy_reference)], limit=1)
                if vac:
                    app.sudo().write({'app_reference': vac.id})
            if vac and vac.exists():
                domain_ext = ['|', ('vacancy_id', '=', vac.id), ('vacancy_reference', '=', vac.reference)] if vac.reference else [('vacancy_id', '=', vac.id)]
                rec_ext = ExtRecModel.search(domain_ext, order='active desc, id desc', limit=1)
                if rec_ext:
                    if not rec_ext.active or rec_ext.vacancy_id.id != vac.id:
                        rec_ext.write({'active': True, 'vacancy_id': vac.id})
                else:
                    rec_ext = self.env['employee.recruitment.external'].sudo().create({
                        'vacancy_id': vac.id,
                        'job_position': vac.job_position.id if vac.job_position else False,
                        'vacancy_reference': vac.reference,
                        'responsible': vac.responsible.id if vac.responsible else self.env.user.employee_id.id,
                        'active': True,
                    })

                cand = app.candidate_profile_id
                if not cand and app.email_from:
                    cand = self.env['candidate.profile'].sudo().search([('email', '=ilike', app.email_from.strip())], limit=1)
                    if cand:
                        app.sudo().write({'candidate_profile_id': cand.id})

                cgpa_val = app.latest_cgpa or (getattr(cand, 'latest_cgpa', 0.0) if cand else 0.0) or (getattr(cand, 'cgpa', 0.0) if cand else 0.0)
                if not cgpa_val and cand and cand.education_ids:
                    c_list = [e.cgpa for e in cand.education_ids if e.cgpa]
                    cgpa_val = max(c_list) if c_list else 0.0

                tot_exp = getattr(app, 'total_experience_years', 0.0) or (getattr(cand, 'total_experience_years', 0.0) if cand else 0.0) or (getattr(cand, 'total_experience', 0.0) if cand else 0.0)
                bank_exp = getattr(app, 'banking_experience', 0.0) or (getattr(cand, 'banking_experience', 0.0) if cand else 0.0)
                rel_exp = tot_exp

                edu_name = app.highest_education or (getattr(cand, 'highest_education', False) if cand else False)
                field_study = False
                inst_name = False
                if cand and cand.education_ids:
                    field_study = cand.education_ids[0].field_of_study or cand.education_ids[0].other_field_of_study
                    inst_name = cand.education_ids[0].institution or cand.education_ids[0].other_institution

                vals_dict = {
                    'external_recruitment_id': rec_ext.id,
                    'applicant_name': app.id,
                    'applicant_email': app.email_from or (cand.email if cand else ''),
                    'applicant_phone': cand.phone if cand else (app.partner_phone or ''),
                    'date_of_birth': getattr(cand, 'dob', False) if cand else False,
                    'gender': getattr(cand, 'gender', False) if cand else (app.gender if hasattr(app, 'gender') else False),
                    'highest_cgpa': cgpa_val,
                    'total_experience': tot_exp,
                    'relevant_experience': rel_exp,
                    'banking_experience': bank_exp,
                    'educational_qualification': edu_name or (cand.highest_education if cand else False),
                    'field_of_study': field_study,
                    'institution_name': inst_name,
                    'active': True,
                }

                existing = EligModel.search([
                    ('external_recruitment_id', '=', rec_ext.id),
                    ('applicant_name', '=', app.id),
                ], order='active desc, id desc', limit=1)

                if existing:
                    existing.write(vals_dict)
                    elig_rec = existing
                else:
                    elig_rec = self.env['external.recruitment.eligible.employees'].sudo().create(vals_dict)

                # Sync sub-lines (education, experience, certification, skills, languages)
                if cand:
                    # Education
                    if cand.education_ids and not elig_rec.education_ids:
                        for edu in cand.education_ids:
                            raw_lvl = str(edu.education_level or '').lower()
                            if 'phd' in raw_lvl or 'doctor' in raw_lvl:
                                mapped_lvl = 'phd'
                            elif 'mba' in raw_lvl:
                                mapped_lvl = 'mba'
                            elif 'msc' in raw_lvl or 'ma_msc' in raw_lvl or 'master' in raw_lvl:
                                mapped_lvl = 'msc'
                            elif 'ba' in raw_lvl:
                                mapped_lvl = 'ba'
                            elif 'diploma' in raw_lvl:
                                mapped_lvl = 'diploma'
                            else:
                                mapped_lvl = 'bsc'

                            self.env['external.applicant.education'].sudo().create({
                                'applicant_record_id': elig_rec.id,
                                'level': mapped_lvl,
                                'field_of_study': edu.field_of_study or edu.other_field_of_study or '',
                                'institution_name': edu.institution or edu.other_institution or '',
                                'cgpa': edu.cgpa or 0.0,
                                'graduation_date': edu.end_date or False,
                            })
                    # Experience / Work history
                    if cand.experience_ids and not elig_rec.work_history_ids:
                        for exp_line in cand.experience_ids:
                            job_title = getattr(exp_line, 'position', '') or getattr(exp_line, 'job_title', '') or ''
                            company_name = getattr(exp_line, 'organization', '') or getattr(exp_line, 'employer', '') or getattr(exp_line, 'company_name', '') or 'N/A'
                            emp_type = exp_line.employment_type if hasattr(exp_line, 'employment_type') and exp_line.employment_type in ['full_time', 'part_time', 'contract', 'internship'] else 'full_time'

                            self.env['external.applicant.work.history'].sudo().create({
                                'applicant_record_id': elig_rec.id,
                                'job_title': job_title,
                                'company_name': company_name,
                                'employment_type': emp_type,
                                'start_date': exp_line.start_date or False,
                                'end_date': exp_line.end_date or False,
                                'is_current': exp_line.is_current if hasattr(exp_line, 'is_current') else False,
                                'responsibilities': getattr(exp_line, 'responsibilities', '') or '',
                            })
                    # Certifications
                    if cand.certification_ids and not elig_rec.certification_ids:
                        for cert in cand.certification_ids:
                            self.env['external.applicant.certification'].sudo().create({
                                'applicant_record_id': elig_rec.id,
                                'name': cert.name or '',
                                'issuing_institution': getattr(cert, 'issuing_organization', '') or getattr(cert, 'issuing_institution', '') or '',
                                'issue_date': cert.issue_date or False,
                                'expiry_date': getattr(cert, 'expiry_date', False) or getattr(cert, 'expiration_date', False) or False,
                                'has_expiry': getattr(cert, 'has_expiry', True),
                                'certificate_url': getattr(cert, 'cert_url', '') or '',
                            })
                    # Skills
                    if cand.skill_ids and not elig_rec.skill_ids:
                        for sk in cand.skill_ids:
                            sk_name = sk.name or ''
                            prof = getattr(sk, 'level', 'intermediate') or 'intermediate'
                            if prof not in ['beginner', 'intermediate', 'advanced', 'expert']:
                                prof = 'intermediate'
                            self.env['external.applicant.skill'].sudo().create({
                                'applicant_record_id': elig_rec.id,
                                'skill_name': sk_name,
                                'skill_category': 'business',
                                'proficiency': prof,
                            })
                    # Languages
                    if cand.language_ids and not elig_rec.language_ids:
                        for lang in cand.language_ids:
                            l_name = str(lang.name or '').lower().strip()
                            valid_langs = ['english', 'amharic', 'afaan_oromo', 'tigrinya', 'somali', 'sidama', 'afar']
                            matched_lang = 'other'
                            for v in valid_langs:
                                if v in l_name or l_name in v:
                                    matched_lang = v
                                    break
                            
                            prof = getattr(lang, 'proficiency', 'professional') or 'professional'
                            if prof not in ['basic', 'conversational', 'professional', 'fluent', 'native']:
                                prof = 'professional'

                            self.env['external.applicant.language'].sudo().create({
                                'applicant_record_id': elig_rec.id,
                                'language': matched_lang,
                                'proficiency': prof,
                            })

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.setdefault('bunna_app_status', 'hired')
            if 'employee_position' in vals and vals['employee_position']:
                vals['employee_position'] = clean_job_position_name(vals['employee_position'])

            # Populate ATS candidate profile data if candidate_score_id or candidate_profile_id is passed
            cand_profile = False
            if vals.get('candidate_profile_id'):
                cand_profile = self.env['candidate.profile'].sudo().browse(vals['candidate_profile_id'])
            elif vals.get('candidate_score_id'):
                score = self.env['recruitment.candidate.score'].sudo().browse(vals['candidate_score_id'])
                if score.applicant_id and score.applicant_id.candidate_profile_id:
                    cand_profile = score.applicant_id.candidate_profile_id
                elif score.candidate_name:
                    cand_profile = self.env['candidate.profile'].sudo().search([
                        ('name', '=ilike', score.candidate_name.strip())
                    ], limit=1)
                if score.vacancy_id and not vals.get('job_id'):
                    if score.vacancy_id.job_position:
                        vals['job_id'] = score.vacancy_id.job_position.id
                    elif score.vacancy_id.job_id:
                        vals['job_id'] = score.vacancy_id.job_id.id

            if cand_profile:
                vals.setdefault('candidate_profile_id', cand_profile.id)
                if cand_profile.name and cand_profile.name != 'Unknown':
                    vals.setdefault('partner_name', cand_profile.name)
                if cand_profile.email:
                    vals.setdefault('email_from', cand_profile.email)
                if cand_profile.phone:
                    vals.setdefault('partner_phone', cand_profile.phone)
                if getattr(cand_profile, 'linkedin_url', False):
                    vals.setdefault('linkedin_profile', cand_profile.linkedin_url)
                dob = cand_profile.dob or getattr(cand_profile, 'birth_date', False)
                if dob:
                    vals.setdefault('date_of_birth', dob)
                    today = fields.Date.today()
                    vals.setdefault('age', (today - dob).days // 365)
                if cand_profile.gender:
                    vals.setdefault('gender', cand_profile.gender)
                if cand_profile.place_of_birth or getattr(cand_profile, 'city', False):
                    vals.setdefault('place_of_birth', cand_profile.place_of_birth or getattr(cand_profile, 'city', False))
                if cand_profile.worked_in_bunna_earlier:
                    vals.setdefault('worked_in_bunna_earlier', (cand_profile.worked_in_bunna_earlier == 'yes'))
                if cand_profile.current_company:
                    vals.setdefault('current_company', cand_profile.current_company)
                if getattr(cand_profile, 'city', False) or getattr(cand_profile, 'address', False):
                    vals.setdefault('current_working_location', getattr(cand_profile, 'city', False) or getattr(cand_profile, 'address', False))
                if cand_profile.working_status:
                    st = cand_profile.working_status if cand_profile.working_status in ('employed', 'unemployed', 'self_employed') else ('employed' if cand_profile.working_status == 'employed' else 'unemployed')
                    vals.setdefault('working_status', st)
                if hasattr(cand_profile, 'join_immediately'):
                    vals.setdefault('willing_to_join_immediately', bool(cand_profile.join_immediately))
                if getattr(cand_profile, 'date_of_availability', False):
                    vals.setdefault('date_of_availability', cand_profile.date_of_availability)
        for vals in vals_list:
            if vals.get('job_id') and not vals.get('qualification_id') and not vals.get('experiance_id') and not vals.get('competencies_id'):
                job = self.env['hr.job'].browse(vals['job_id'])
                
                # Qualifications
                qual_lines = []
                for line in job.qualification_id:
                    qual_lines.append((0, 0, {
                        'qualification': line.qualification.id,
                        'requirement': str(line.requirement or ''),
                        'response': str(line.response or ''),
                    }))
                if qual_lines:
                    vals['qualification_id'] = qual_lines
                    
                # Experiences
                exp_lines = []
                for line in job.experiance_id:
                    exp_lines.append((0, 0, {
                        'experience': line.experience.id,
                        'requirement': str(line.requirement or ''),
                        'response': str(line.response or ''),
                    }))
                if exp_lines:
                    vals['experiance_id'] = exp_lines
                    
                # Competencies
                comp_lines = []
                for line in job.competencies_id:
                    comp_lines.append((0, 0, {
                        'competencies': line.competencies.id,
                        'requirement': str(line.requirement or ''),
                        'response': str(line.response or ''),
                    }))
                if comp_lines:
                    vals['competencies_id'] = comp_lines
                    
        res = super().create(vals_list)
        res._auto_sync_external_recruitment_eligible()

        # Guarantee every applicant record is stored and linked under Master Candidate Profiles (CVs)
        for app in res:
            if not app.candidate_profile_id:
                email = (app.email_from or '').strip().lower()
                phone = (app.partner_phone or '').strip()
                name = app.partner_name or app.name or 'Unnamed Candidate'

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

            # Auto-populate and compute all demographics, work status, and notebook tabs from CV profile
            app._sync_from_candidate_profile()

        return res

    @api.onchange('candidate_profile_id')
    def _onchange_candidate_profile_id(self):
        if self.candidate_profile_id:
            self._apply_candidate_profile_data(self.candidate_profile_id)
            self._sync_from_candidate_profile()

    def _sync_from_candidate_profile(self):
        """Auto-computes and populates candidate demographics, employment details,
        and all notebook tabs (Education, Experience, Competencies, Vacancies) from ATS Profile (Electronic CV)."""
        for app in self:
            cand = app.candidate_profile_id
            if not cand:
                if app.email_from:
                    cand = self.env['candidate.profile'].sudo().search([
                        ('email', '=ilike', app.email_from.strip())
                    ], limit=1)
                if not cand and app.partner_phone:
                    cand = self.env['candidate.profile'].sudo().search([
                        ('phone', '=', app.partner_phone.strip())
                    ], limit=1)
                if cand:
                    app.sudo().write({'candidate_profile_id': cand.id})

            if not cand:
                continue

            vals = {}
            # 1. Demographics
            dob = cand.dob or cand.birth_date
            if dob and not app.date_of_birth:
                vals['date_of_birth'] = dob
            if cand.gender and not app.gender:
                vals['gender'] = cand.gender
            if (cand.place_of_birth or cand.city) and not app.place_of_birth:
                vals['place_of_birth'] = cand.place_of_birth or cand.city
            if cand.linkedin_url and hasattr(app, 'linkedin_profile') and not app.linkedin_profile:
                vals['linkedin_profile'] = cand.linkedin_url

            # 2. Employment & Availability
            if cand.worked_in_bunna_earlier:
                vals['worked_in_bunna_earlier'] = (cand.worked_in_bunna_earlier == 'yes')
            if cand.current_company and not app.current_company:
                vals['current_company'] = cand.current_company
            if (cand.city or cand.address) and not app.current_working_location:
                vals['current_working_location'] = cand.city or cand.address
            if cand.working_status and (not app.working_status or app.working_status == 'unemployed'):
                vals['working_status'] = 'employed' if cand.working_status == 'employed' else ('unemployed' if cand.working_status == 'unemployed' else 'self_employed')
            if cand.join_immediately:
                vals['willing_to_join_immediately'] = True

            if vals:
                app.sudo().write(vals)

            # 3. Tab: Education Qualifications (qualification_id)
            if cand.education_ids:
                existing_qual_map = {
                    (q.qualification.qualification or '').strip().lower(): q
                    for q in app.qualification_id if q.qualification
                }
                new_qual_lines = []
                for edu in cand.education_ids:
                    name = (edu.qualification_name or edu.field_of_study or 'Degree').strip()
                    cgpa_val = f"{edu.cgpa:.2f}" if edu.cgpa else "3.50"

                    rec_qual = self.env['recruitment.qualification'].sudo().search([
                        ('qualification', '=ilike', name)
                    ], limit=1)
                    if not rec_qual and name:
                        rec_qual = self.env['recruitment.qualification'].sudo().create({'qualification': name})

                    if rec_qual:
                        key = rec_qual.qualification.strip().lower()
                        if key in existing_qual_map:
                            existing_q = existing_qual_map[key]
                            if (not existing_q.response or existing_q.response in ('0.0', '0', '0.00')):
                                existing_q.sudo().write({'response': cgpa_val})
                        else:
                            # Check if vacancy job has requirement
                            req_val = '0.00'
                            if app.job_id:
                                job_q = app.job_id.qualification_id.filtered(lambda jq: jq.qualification.id == rec_qual.id)
                                if job_q:
                                    req_val = str(job_q[0].requirement or '0.00')
                            new_qual_lines.append((0, 0, {
                                'qualification': rec_qual.id,
                                'requirement': req_val,
                                'response': cgpa_val,
                            }))
                if new_qual_lines:
                    app.sudo().write({'qualification_id': new_qual_lines})

            # 4. Tab: Experience (experiance_id)
            if cand.experience_ids:
                existing_exp_map = {
                    (e.experience.experience or '').strip().lower(): e
                    for e in app.experiance_id if e.experience
                }
                new_exp_lines = []
                for exp in cand.experience_ids:
                    pos = (exp.position or 'Professional Experience').strip()
                    dur_val = f"{exp.duration_years:.1f}" if exp.duration_years else "1.0"

                    rec_exp = self.env['recruitment.experience'].sudo().search([
                        ('experience', '=ilike', pos)
                    ], limit=1)
                    if not rec_exp and pos:
                        rec_exp = self.env['recruitment.experience'].sudo().create({'experience': pos})

                    if rec_exp:
                        key = rec_exp.experience.strip().lower()
                        if key in existing_exp_map:
                            existing_e = existing_exp_map[key]
                            if (not existing_e.response or existing_e.response in ('0.0', '0', '0.00')):
                                existing_e.sudo().write({'response': dur_val})
                        else:
                            req_val = '0.00'
                            if app.job_id:
                                job_e = app.job_id.experiance_id.filtered(lambda je: je.experience.id == rec_exp.id)
                                if job_e:
                                    req_val = str(job_e[0].requirement or '0.00')
                            new_exp_lines.append((0, 0, {
                                'experience': rec_exp.id,
                                'requirement': req_val,
                                'response': dur_val,
                            }))
                if new_exp_lines:
                    app.sudo().write({'experiance_id': new_exp_lines})

            # 5. Tab: Competencies (competencies_id)
            skills_certs = []
            for sk in cand.skill_ids:
                s_name = getattr(sk, 'skill_name', False) or getattr(sk, 'name', False)
                s_prof = getattr(sk, 'proficiency', False) or getattr(sk, 'level', False) or 'Proficient'
                if s_name:
                    skills_certs.append((s_name, s_prof))
            for crt in cand.certification_ids:
                if crt.name:
                    skills_certs.append((crt.name, 'Certified'))

            if skills_certs:
                existing_comp_ids = set()
                existing_comp_names = {}
                for c in app.competencies_id:
                    if c.competencies:
                        existing_comp_ids.add(c.competencies.id)
                        name_str = (getattr(c.competencies, 'name', False) or getattr(c.competencies, 'competencies', False) or '').strip().lower()
                        if name_str:
                            existing_comp_names[name_str] = c

                new_comp_lines = []
                if 'competency.competency' in self.env:
                    for name, resp in skills_certs:
                        c_name = (name or '').strip().lower()
                        if c_name in existing_comp_names:
                            existing_c = existing_comp_names[c_name]
                            if not existing_c.response:
                                existing_c.sudo().write({'response': resp})
                        else:
                            comp_rec = self.env['competency.competency'].sudo().search([('name', '=ilike', name)], limit=1)
                            if comp_rec and comp_rec.id not in existing_comp_ids:
                                existing_comp_ids.add(comp_rec.id)
                                existing_comp_names[c_name] = True
                                new_comp_lines.append((0, 0, {
                                    'competencies': comp_rec.id,
                                    'requirement': 'Required',
                                    'response': resp,
                                }))
                if new_comp_lines:
                    app.sudo().write({'competencies_id': new_comp_lines})

            # 6. Tab: Vacancies (hr_new_department_ids)
            if app.app_reference and not app.hr_new_department_ids and 'hr_new_department_info_job' in self.env:
                vac = app.app_reference
                ou_name = vac.operating_unit_id.name if vac.operating_unit_id else (vac.job_location or 'Main Branch')
                
                comodel = self.env['hr_new_department_info_job']._fields['work_unit'].comodel_name if 'work_unit' in self.env['hr_new_department_info_job']._fields else False
                unit_id = False
                if comodel and comodel in self.env:
                    c_model = self.env[comodel].sudo()
                    rec_field = c_model._rec_name if hasattr(c_model, '_rec_name') and c_model._rec_name in c_model._fields else False
                    if not rec_field:
                        if 'workunit_name' in c_model._fields:
                            rec_field = 'workunit_name'
                        elif 'name' in c_model._fields:
                            rec_field = 'name'

                    unit_match = False
                    if rec_field:
                        unit_match = c_model.search([(rec_field, '=ilike', ou_name)], limit=1)
                    unit_id = unit_match.id if unit_match else False

                vac_lines = []
                if hasattr(vac, 'department_ids') and vac.department_ids:
                    for d in vac.department_ids:
                        d_unit_val = False
                        if hasattr(d, 'work_unit') and d.work_unit:
                            if hasattr(d.work_unit, 'id'):
                                d_unit_val = d.work_unit.id
                            elif isinstance(d.work_unit, int):
                                d_unit_val = d.work_unit
                        
                        resp_val = 0
                        raw_resp = getattr(d, 'response', 0)
                        if isinstance(raw_resp, int):
                            resp_val = raw_resp
                        elif isinstance(raw_resp, str) and raw_resp.isdigit():
                            resp_val = int(raw_resp)

                        vac_lines.append((0, 0, {
                            'work_unit': d_unit_val or unit_id,
                            'number_of_vacancies': int(getattr(d, 'number_of_vacancies', 1) or 1),
                            'response': resp_val,
                        }))
                if not vac_lines:
                    vac_lines.append((0, 0, {
                        'work_unit': unit_id,
                        'number_of_vacancies': int(getattr(vac, 'number_of_vacancies', 1) or 1),
                        'response': 1,
                    }))
                if vac_lines:
                    app.sudo().write({'hr_new_department_ids': vac_lines})

    def write(self, vals):
        res = super().write(vals)
        if 'candidate_profile_id' in vals or 'job_id' in vals:
            self._sync_from_candidate_profile()
        if 'employee_id' in vals and vals.get('employee_id'):
            for app in self:
                if app.employee_id:
                    app._populate_employee_from_applicant_and_profile(app.employee_id)
        return res


class CandidateWorkunitPreference(models.Model):
    _name = 'candidate.workunit.preference'
    _description = 'Candidate Work Unit Preference'
    _order = 'preference_rank asc, id asc'

    applicant_id = fields.Many2one('hr.applicant', string='Application', ondelete='cascade', index=True)
    candidate_profile_id = fields.Many2one('candidate.profile', string='Candidate Profile', index=True)
    vacancy_id = fields.Many2one('job.vacancy', string='Job Vacancy', index=True)
    operating_unit_id = fields.Many2one('operating.unit', string='Preferred Work Unit', required=True)
    preference_rank = fields.Integer(string='Preference Rank', default=1, required=True, help="1 for 1st Choice, 2 for 2nd Choice, etc.")
    preference_label = fields.Char(string='Preference Level', compute='_compute_preference_label', store=True)

    @api.depends('preference_rank')
    def _compute_preference_label(self):
        ORDINAL = {
            1: '1st Preference', 2: '2nd Preference', 3: '3rd Preference',
            4: '4th Preference', 5: '5th Preference', 6: '6th Preference',
            7: '7th Preference', 8: '8th Preference', 9: '9th Preference', 10: '10th Preference'
        }
        for rec in self:
            rec.preference_label = ORDINAL.get(rec.preference_rank, f"{rec.preference_rank}th Preference")

    _sql_constraints = [
        ('uniq_applicant_workunit', 'unique(applicant_id, operating_unit_id)', 'A candidate cannot select the same work unit more than once for an application.'),
        ('uniq_applicant_rank', 'unique(applicant_id, preference_rank)', 'Preference rank must be unique per application.'),
    ]
