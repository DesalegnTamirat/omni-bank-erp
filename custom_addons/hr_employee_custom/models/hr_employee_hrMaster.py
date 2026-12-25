# -*- coding: utf-8 -*-
from datetime import datetime, timedelta
from odoo import models, fields, _, api
import datetime
import re
from odoo.exceptions import ValidationError
from datetime import datetime
from odoo import models, fields
from odoo.exceptions import UserError
import logging

_logger = logging.getLogger(__name__)


# DisciplinaryActionRecord (emp.discipline.action.record) REMOVED — Disciplinary feature removed


class HrEmployeeFamilyInfo(models.Model):
    """Table for keep employee family information"""

    _name = 'hr.employee.family'
    _description = 'HR Employee Family'

    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    # MODEL NOT DEFINED — 'hr.employee.relation' does not exist anywhere in this
    # module (no model, no view usage found). Looks like an unfinished feature.
    # Uncomment once that model is created (e.g. a Selection field listing
    # relationship types, or a proper hr.employee.relation model).
    # relation_id = fields.Many2one('hr.employee.relation', string="Relation", help="Relationship with the employee")
    member_name = fields.Char(string='Name')
    member_contact = fields.Char(string='Contact No')
    birth_date = fields.Date(string="DOB")
    address = fields.Char(string='Address')


class HrEmployeeEducationInfo(models.Model):
    """Table for keep employee family information"""

    _name = 'hr.employee.education'
    _description = 'HR Employee Education'

    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    qualification = fields.Char(string='Qualification')
    specialization = fields.Char(string='Specialization')
    place_of_study = fields.Char(string="Place of Study")
    college_or_school = fields.Char(string="College / School Name")
    university = fields.Char(string="University")
    year_of_admission = fields.Integer(string="Year of Admission")
    year_of_outcome = fields.Integer(string="Year of Outcome")
    cgpa_percentage = fields.Float(string="CGPA/Percentage")
    fulltime = fields.Char(string="Full time/Part time")
    other_information = fields.Char(string="Other Information")


class Hr_third_party_Info(models.Model):
    """Table for keep employee family information"""

    _name = 'hr.due'
    _description = 'HR Third Party Dues'

    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    organization_name = fields.Char(string='Organization Name')
    location = fields.Char(string='Location')
    deduction_type = fields.Char(string="Deduction Type")
    total_amount = fields.Integer(string="Total amount")
    monthly_deduction = fields.Integer(string="Monthly Deduction")
    date_from = fields.Date(string="Date From")
    Date_to = fields.Date(string="Date To")
    payable_in_favor_of = fields.Char(string="Payable in favor of")
    Bank = fields.Char(string="Bank")
    Branch = fields.Char(string="Branch")
    Account_No = fields.Integer(string="A/c No")
    IFSC_Code = fields.Integer(string="IFSC Code")
    Reference = fields.Char(string="Reference")


class HrEmployeeLanguageInfo(models.Model):
    _name = 'hr.languages'
    _description = 'HR language details'

    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    language_id = fields.Many2one('res.lang', string='Language')
    language = fields.Char(string='Language Name')
    speaking_proficiency = fields.Selection([
        ('excellent', 'Excellent'),
        ('very_good', 'Very Good'),
        ('good', 'Good'),
        ('fair', 'Fair'),
        ('poor', 'Poor'),
    ], string='Speaking Proficiency', default='excellent')
    reading_proficiency = fields.Selection([
        ('excellent', 'Excellent'),
        ('very_good', 'Very Good'),
        ('good', 'Good'),
        ('fair', 'Fair'),
        ('poor', 'Poor'),
    ], string='Reading Proficiency', default='excellent')
    writing_proficiency = fields.Selection([
        ('excellent', 'Excellent'),
        ('very_good', 'Very Good'),
        ('good', 'Good'),
        ('fair', 'Fair'),
        ('poor', 'Poor'),
    ], string='Writing Proficiency', default='excellent')
    communication_proficiency = fields.Selection([
        ('excellent', 'Excellent'),
        ('very_good', 'Very Good'),
        ('good', 'Good'),
        ('fair', 'Fair'),
        ('poor', 'Poor'),
    ], string='Communication Proficiency', default='excellent')
    is_mother_tongue = fields.Boolean(string='Mother Tongue', default=False)
    proficiency = fields.Selection([
        ('excellent', 'Excellent'),
        ('very_good', 'Very Good'),
        ('good', 'Good'),
        ('fair', 'Fair'),
    ], string='Overall Proficiency', default='excellent')
    name = fields.Char()
    ability_language = fields.Many2many("hr.ability.languages", string="Ability")

    @api.onchange('language_id')
    def _onchange_language_id(self):
        if self.language_id:
            self.language = self.language_id.name


class ability_of_languages(models.Model):
    _name = 'hr.ability.languages'
    _description = 'Employee Language Ability'
    name = fields.Char(string="Ability")


class part_time_employement(models.Model):
    _name = "part.time.employment"
    _description = "Part Time Employement"
    _rec_name = "employee_name"

    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    employee_name = fields.Char("Employer Name")
    address = fields.Char("Address")
    Job_title = fields.Char("Job Title")
    start_date = fields.Date("Start Date")
    end_date = fields.Date("End Date")
    other_info = fields.Char('Other info')
    state = fields.Selection(
        [('draft', 'Draft'), ('approved', 'Approved')],
        string="Status", default='draft')

    def approve(self):
        part_time_employement = self.env["hr.employee"].search(
            [("user_id", "=", self.env.uid)]
        )
        vals = {
            "employee_id": part_time_employement.id,
            "employee_name": self.employee_name,
            "address": self.address,
            "Job_title": self.Job_title,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "other_info": self.other_info,
        }
        # for val2 in part_time_employement
        self.env["part.time.employment"].create(vals)
        # print("part_time_employement",part_time_employement)
        self.state = "approved"


class grade_multi_Supplementory(models.Model):
    _name = "supplementary.multi.role"
    _description = "Supplementary Role Details"
    _rec_name = "reference_no"
    # grade_code = fields.Many2one("employee.grade", "Grade Code")
    supplementary_position = fields.Char("Supplementary Position")
    reason_for_assignment = fields.Char("Reason for Assignment")
    reference_no = fields.Integer("Reference No")
    start_date = fields.Date("Start Date")
    end_date = fields.Date("End Date")
    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    other_info = fields.Char('Other Information')


class organization_name_fields(models.Model):
    _inherit = 'hr.resume.line'

    organization_name = fields.Char(
        string='Organization Name'
    )
    ctc = fields.Char(
        string=' CTC (PA)'
    )
    reason_for_leaving = fields.Char(
        string=' Reason for Leaving'
    )
    payment_tax = fields.Char(
        string='Payment of Tax Confirmation'
    )


class Hr_department_Fields(models.Model):
    _inherit = "hr.department"
    operating_unit = fields.Many2one('operating.unit', 'Department Operating Unit')


#
#
# class late_by(models.Model):
#     _inherit = "hr.attendance"
#     late_by = fields.Char(string="Late By")
#
# class alternate_mobile_fields_new(models.Model):
#     _inherit = "res.partner"
#
#

class hr_job_updated(models.Model):
    _inherit = "hr.job"

    active = fields.Boolean(string="Active", default=True)

    # operating_unit = fields.Many2one('operating.unit', string="Operating Unit")
    vacancy_announced_on = fields.Date(string="Vacancy Announced on")
    employee_category = fields.Selection(
        [('Managerial', 'Managerial'), ('Non Managerial', 'Non Managerial')],
        string='Job Category', default='Non Managerial')
    type_of_employment = fields.Selection(
        [('Permanent', 'Permanent'), ('Contractual', 'Contractual')],
        string='Type of Employment', default='Permanent')
    last_date_to_apply = fields.Date(string="Last Date To Apply")
    analytic_tag = fields.Char(string="Analytic Tag")
    probation_period = fields.Integer(string="Probation Period")
    job_code = fields.Many2one("hr.job", string="Job Code")
    grade = fields.Many2one("employee.grade", "Grade")
    minimum_number_years_in_company = fields.Integer(string="Minimum Number of Years in the Company", default=1)
    current_location_exp = fields.Float(string="Current Location Experience", default=1.0,
                                        help="Minimum experience in current location required (from bunna_hr_addons).")
    no_of_months_since_last_written_notice = fields.Integer(string="No of Months since last Written notice", default=12)
    no_of_months_since_last_promotion = fields.Integer(string="No of Months since last Promotion", default=12)
    minimum_pms_score = fields.Float(string="Minimum PMS Score", default=75.0)
    demoted_employee = fields.Boolean(string="Demoted Employee")
    promotion_revoked = fields.Boolean(string="Promotion Revoked")
    weightage_written_exam = fields.Float(string="Weightage Written Exam")
    weightage_interview = fields.Float(string="Weightage Interview")
    weightage_pms = fields.Float(string="Weightage PMS")
    non_experienced_applicant = fields.Boolean(string="Non Experienced Applicant")

    internal_recruitment_status = fields.Char(string="Internal Recruitment Status", default='New')

    survey_id2 = fields.Char(string="Interview Form")


sql_constraints = [
    ('job_name_uniq', 'unique(name)',
     'A job position with this name already exists! Job names must be unique.'),
]


@api.constrains('name')
def _check_job_name_unique(self):
    for job in self:
        if not job.name:
            continue
        if self.env['hr.job'].search_count([
            ('id', '!=', job.id),
            ('name', '=', job.name),
        ]):
            raise ValidationError(
                "A job position named '%s' already exists. "
                "Job position names must be unique." % job.name
            )


class Hr(models.Model):
    _inherit = "hr.job"

    instruction = fields.Text(string="Instructions")


class late_by(models.Model):
    _inherit = "hr.attendance"
    late_by = fields.Char(string="Late By")


class EducationFeeSponsorship(models.Model):
    _name = 'education.fee.sponsorship'
    _description = 'Education Fee Sponsorship'
    sponsorship_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    sponsorhip_reference = fields.Char("Sponsorhip Reference")
    amount = fields.Float("Amount")
    start_date = fields.Date(string="Start Date")
    end_date = fields.Date(string="End Date")


class TrainingCommitment(models.Model):
    _name = 'training.commitment'
    _description = 'Training Commitment'
    commitment_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    training_reference = fields.Char("Training Reference")
    training_type = fields.Char("Training Type")
    amount = fields.Float("Amount")
    commitment_duration = fields.Float("Commitment Duration")
    start_date = fields.Date(string="Start Date")
    end_date = fields.Date(string="End Date")
    outstanding_amount = fields.Date(string="Outstanding Amount")


# NOTE: the 'hr.awards' model previously defined here was removed to avoid
# a duplicate _name declaration conflicting with hr_awards.py, which is the
# authoritative definition (see hr_awards.py).


class pension_multi(models.Model):
    _name = "pension.multi.record"
    _description = "Pension Info"
    _rec_name = "name_of_employer"
    name_of_employer = fields.Char(string="Name of Employer")
    date_of_resignation = fields.Date(string="Date of Resignation")
    pension_contribution_rate = fields.Float(string="Pension Contribution Rate")
    pension_contribution_type = fields.Selection(
        [('employee contribution', 'Employee Contribution'), ('employer contribution', 'Employer Contribution')],
        string='pension_contribution_type', default='employee contribution')
    referance_latter_name = fields.Char(string="Reference letter Name")
    doc_attachment_id10 = fields.Many2many('ir.attachment', 'doc_attach_rel4', 'doc_id11', 'attach_id12',
                                           string="Attachment",
                                           help='You can attach the copy of your document', copy=False)
    retrirement_age = fields.Integer("Retirement Age")

    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')


class HrEmployeeAttachment_data(models.Model):
    _inherit = 'ir.attachment'
    doc_attach_rel4 = fields.Many2many('pension.multi.record', 'doc_attachment_id10', 'attach_id12', 'doc_id11',
                                       string="Pension Attachment")
    # DOCUMENT MANAGEMENT MODULE NOT INSTALLED — 'hr.document' model does not
    # exist in this database. Uncomment once that module is installed.
    # attach_rel = fields.Many2many('hr.document', 'attach_id', 'attachment_id3', 'document_id',
    #                               string="Attachment")


class Bank_info(models.Model):
    _name = "bank.info"
    _description = "Bank Info"
    _rec_name = "account_type"
    employee_id = fields.Many2one('hr.version', string="Employee Contract",
                                  help='Select corresponding Employee')
    bank_name = fields.Char(string='Bank Name')
    branch_name = fields.Char(string='Branch Name')
    location = fields.Char(string='Location')
    account_no = fields.Integer(string="Account No")
    ifsc_code = fields.Char(string="IFSC Code")
    account_type = fields.Char(string="Account Type")


class Hr_contact_Fields(models.Model):
    _inherit = "hr.version"
    # company_name = fields.Char(string='Company Name',required=True)

    job_grade = fields.Many2one('employee.grade', 'Job Grade', required=True)
    job_category = fields.Many2one('employee.job', 'Job Name')
    probation_period = fields.Integer(string="Probation Period (months)", help="Probation Period")
    job_description = fields.Text(string="Job Description", help="Job Description")
    employee_tin = fields.Char(string="Employee TIN", help="Employee TIN")
    probation_start_date = fields.Date(string="Probation Start date", help="Probation Start date")
    probation_end_date = fields.Date(
        string="Probation End Date",
        compute="_compute_probation_end_date",
        store=True,
        readonly=False,
        help="Probation End Date",
    )
    salary_account = fields.Char(string="Salary Account", help="salary_account")
    od_account = fields.Char(string="OD Account", help="OD Account")
    pf_account = fields.Char(string="PF Account", help="PF Account")
    asbeza_account = fields.Char(string="ASBEZA Account", help="ASBEZA Account")
    indemnity_account = fields.Char(string="Indemnity Account", help="Indemnity Account")
    indemnity_account_balance = fields.Float(string="Indemnity Account Balance", help="Indemnity Account Balance")
    pf_contribution_balance = fields.Float(string="PF Contribution Balance", help="PF Contribution Balance")
    company_car_provided = fields.Selection([('Yes', 'Yes'),
                                             ('No', 'No')], default='No', string="Company Car Provided")
    union_member = fields.Selection([('Yes', 'Yes'),
                                     ('No', 'No')], default='No', string="Union Member")
    cost_sharing_balance = fields.Float(string="Cost Sharing Balance", help="Cost Sharing Balance")
    cost_sharing_period = fields.Integer(string="Cost Sharing Period", help="Cost Sharing Period")
    total_tax_exemption = fields.Float(string="Total Tax Exemption", help="Total Tax Exemption")
    wrapping_applicable = fields.Boolean(string='Wrapping Applicable')
    pms_score = fields.Float(string="PMS Score")
    pms_rank = fields.Selection([('Outstanding', 'Outstanding'),
                                 ('Excellent', 'Excellent'),
                                 ('Satisfactory', 'Satisfactory'),
                                 ('Unsatisfactory', 'Unsatisfactory'),
                                 ('A', 'A'),
                                 ('B', 'B'),
                                 ('C', 'C'),
                                 ('D', 'D')], string="PMS Rank")
    base_salary = fields.Float(string="Base Salary", help="Employee's monthly gross Base Salary")
    factor = fields.Float(string="Factor", help="Employee's monthly gross factor", digits=(16, 3))
    # JOb Position = fields.Many2one('operating.unit', string="JOb Position")
    salary_multi_id = fields.One2many("hr_salary_breakup", 'salary_id', 'Salary Breakup')
    job_categoryy = fields.Char(string="Job Category", compute="_compute_job_categoryy", store=True)
    non_monetary_benefits = fields.One2many("non_monetary_benefits", 'benefits_id', 'Non-Monetary Benefits')
    contract_multi_id = fields.One2many("hr.contract.salary", 'contract_salary_id', 'salary Details')
    cash_indemnity_applicable = fields.Boolean(string="Cash Indemnity Applicable")
    fuel_exempted = fields.Boolean(string="Fuel Exempted (Custom)")
    fuel_exempted_1 = fields.Integer(string="Fuel Exempted 1")

    def start_survey(self):
        # Placeholder method for view button compatibility; survey integration managed via recruitment module
        pass

    @api.depends('employee_id', 'employee_id.grade_id', 'employee_id.grade_id.category', 'job_grade', 'job_grade.category')
    def _compute_job_categoryy(self):
        for rec in self:
            grade = rec.job_grade or (rec.employee_id.grade_id if rec.employee_id else False)
            cat_name = (grade.category.category_name or '').strip().lower() if (grade and grade.category) else ''
            if 'manager' in cat_name:
                rec.job_categoryy = 'Managerial'
            elif cat_name:
                rec.job_categoryy = 'Non Managerial'
            else:
                rec.job_categoryy = False

    @api.onchange('job_grade')
    def _onchange_job_grade_category(self):
        if self.job_grade and self.job_grade.category:
            cat_name = (self.job_grade.category.category_name or '').strip().lower()
            is_managerial = 'manager' in cat_name
            self.job_categoryy = 'Managerial' if is_managerial else 'Non Managerial'
            default_days = 75 if is_managerial else 60
            if not self.probation_period or self.probation_period in (60, 75):
                self.probation_period = default_days
            if self.probation_start_date and hasattr(self, '_calculate_working_days_end_date'):
                self.probation_end_date = self._calculate_working_days_end_date(self.probation_start_date, self.probation_period or default_days)

    # @api.onchange("date_end")
    # def date_difference(self):
    #     start_date =datetime.strptime(self.date_start, "%m/%d/%Y")
    #     end_date =datetime.strptime(self.date_end, "%m/%d/%Y")
    #     self.trial_date_end=(end_date-start_date).days


class job_multi_record(models.Model):
    _name = "hr.contract.salary"
    _description = "salary  Details"
    # PAYROLL MODULE NOT INSTALLED — _rec_name was "contract_salary_rule", but that
    # field is commented out below (depends on hr.salary.rule). Odoo requires
    # _rec_name to point at a field that exists, so it's commented out here too.
    # Restore as _rec_name = "contract_salary_rule" once the payroll module is
    # installed and the field below is uncommented.
    # _rec_name = "contract_salary_rule"
    contract_salary_id = fields.Many2one('hr.version', string="Employee Contract",
                                         help='Select corresponding Employee')
    # PAYROLL MODULE NOT INSTALLED — uncomment once a payroll module providing
    # hr.salary.rule (e.g. hr_payroll_community) is installed.
    # contract_salary_rule = fields.Many2one("hr.salary.rule", string="Salary Rule", help='Salary Rule')
    # contract_internal_name = fields.Char(string='Internal Name', help='Internal Name',
    #                                      related="contract_salary_rule.internal_name")
    contract_value = fields.Float("Value")
    contract_start_date = fields.Date("Start Date", required=True)
    contract_end_date = fields.Date("End Date", required=True)


class hr_salary_breakup(models.Model):
    _name = "hr_salary_breakup"
    _description = "Salary Breakup"
    _rec_name = "pay_elements"
    # employee_contract_new_id = fields.Many2one('hr.contract', string="Employee Contract", help='Select corresponding Employee',
    #                               invisible=1)
    salary_id = fields.Many2one('hr.version', string="Employee Contract", help='Select corresponding Employee')
    pay_elements = fields.Char(string='Pay Elements', required=True)
    category = fields.Char(string='Category', required=True)
    value = fields.Char(string='Value', required=True)
    start_date = fields.Date(string="Start Date")
    end_date = fields.Date(string="End Date")


#
class non_monetary_benefits(models.Model):
    _name = "non_monetary_benefits"
    _description = "Non-Monetary Benefits"
    _rec_name = "period_of_issue"
    benefits_id = fields.Many2one('hr.version', string="Employee Contract",
                                  help='Select corresponding Employee')
    period_of_issue = fields.Char(string='Period of Issue', required=True)
    material_issued = fields.Char(string='Material Issued', required=True)
    date_of_issue = fields.Char(string='Date of Issue', required=True)
    remarks = fields.Char(string="Remarks")


class Job(models.Model):
    _inherit = "hr.job"
    _description = "Job Position"
    qualification_id = fields.One2many('hr_qualification_info_job', 'job_id', 'Education Qualification')
    experiance_id = fields.One2many('hr_experience_info_job', 'job_id', 'Experiance')
    competencies_id = fields.One2many('hr_competencies_info_job', 'job_id', 'Competencies')
    grade_recruitment_id = fields.One2many('employee.recruitment.grade', 'employee_id', 'Eligible Grades')
    position_id = fields.One2many('employee.recruitment.position', 'employee_id', 'Eligible Positions')
    hr_new_department_ids = fields.One2many('hr_new_department_info_job', 'job_id', 'Department Info')
    # hr_policy_id = fields.One2many("hr.job.policies", "hr_job_id", string="Hr Policies")
    user_id = fields.Many2one('res.users', "Responsible", tracking=True, default=lambda self: self.env.uid)

    def _sync_competencies_from_competency_module(self, force=False):
        """Auto-sync competencies from approved or active competency.role.mapping or competency.competency."""
        level_map = {
            '1': 'basic',
            '2': 'intermediate',
            '3': 'advanced',
            '4': 'expert',
            'basic': 'basic',
            'intermediate': 'intermediate',
            'advanced': 'advanced',
            'expert': 'expert',
        }
        for job in self:
            if not job.id or not isinstance(job.id, int):
                continue
            if 'competency.role.mapping' not in self.env:
                continue

            # 1. Look up role mapping for this job position
            mapping = False
            if hasattr(job, 'competency_role_mapping_ids') and job.competency_role_mapping_ids:
                mapping = job.competency_role_mapping_ids.filtered(lambda m: m.state == 'approved')[:1]
                if not mapping:
                    mapping = job.competency_role_mapping_ids[:1]
            if not mapping:
                mapping = self.env['competency.role.mapping'].search([
                    ('job_position_id', '=', job.id),
                    ('state', '=', 'approved')
                ], limit=1)
            if not mapping:
                mapping = self.env['competency.role.mapping'].search([
                    ('job_position_id', '=', job.id)
                ], order='id desc', limit=1)

            # Fallback to grade-level mapping if no position mapping exists
            if not mapping or not mapping.line_ids:
                grade_obj = getattr(job, 'grade', False) or getattr(job, 'grade_id', False)
                if grade_obj:
                    g_id = grade_obj.id if hasattr(grade_obj, 'id') else False
                    if g_id:
                        mapping = self.env['competency.role.mapping'].search([
                            ('grade_id', '=', g_id),
                            ('state', '=', 'approved')
                        ], limit=1)
                        if not mapping:
                            mapping = self.env['competency.role.mapping'].search([
                                ('grade_id', '=', g_id)
                            ], order='id desc', limit=1)

            if mapping and mapping.line_ids:
                existing_lines = {c.competencies.id: c for c in job.competencies_id if c.competencies}
                comp_cmds = []
                seen_comp_ids = set()

                for line in mapping.line_ids:
                    if not line.competency_id or line.competency_id.id in seen_comp_ids:
                        continue
                    cid = line.competency_id.id
                    seen_comp_ids.add(cid)
                    req_lvl = level_map.get(str(line.required_proficiency), 'intermediate')

                    # Compute indicator/definition for Requirement column
                    ind = getattr(line, f'indicator_level_{line.required_proficiency}', False)
                    req_desc = ind or line.competency_definition or getattr(line.competency_id, 'definition', '') or getattr(line.competency_id, 'name', '') or ''
                    if req_desc and len(req_desc) > 250:
                        req_desc = req_desc[:247] + '...'

                    if cid in existing_lines:
                        rec_line = existing_lines[cid]
                        vals = {}
                        if rec_line.required_level != req_lvl:
                            vals['required_level'] = req_lvl
                        if not rec_line.requirement and req_desc:
                            vals['requirement'] = req_desc
                        if vals:
                            comp_cmds.append((1, rec_line.id, vals))
                    else:
                        comp_cmds.append((0, 0, {
                            'competencies': cid,
                            'required_level': req_lvl,
                            'requirement': req_desc,
                        }))

                if force:
                    for cid, rec_line in existing_lines.items():
                        if cid not in seen_comp_ids:
                            comp_cmds.append((2, rec_line.id, 0))

                if comp_cmds:
                    job.write({'competencies_id': comp_cmds})

            elif not job.competencies_id and 'competency.competency' in self.env:
                comps = self.env['competency.competency'].search([
                    ('applicable_job_ids', 'in', [job.id]),
                    ('status', '=', 'active')
                ])
                comp_cmds = []
                seen_comp_ids = set()
                for comp in comps:
                    if comp.id not in seen_comp_ids:
                        seen_comp_ids.add(comp.id)
                        req_desc = comp.definition or comp.name or ''
                        if req_desc and len(req_desc) > 250:
                            req_desc = req_desc[:247] + '...'
                        comp_cmds.append((0, 0, {
                            'competencies': comp.id,
                            'required_level': 'intermediate',
                            'requirement': req_desc,
                        }))
                if comp_cmds:
                    job.write({'competencies_id': comp_cmds})

    def action_sync_competencies(self):
        """Action button to manually sync competencies from Competency Management."""
        self._sync_competencies_from_competency_module(force=True)
        return True

    def read(self, fields=None, load='_classic_read'):
        if fields and 'competencies_id' in fields:
            for job in self:
                if not job.id or not isinstance(job.id, int):
                    continue
                try:
                    job._sync_competencies_from_competency_module()
                except Exception as e:
                    _logger.warning("Auto-sync competencies during read failed for job %s: %s", job.id, e)
        return super().read(fields=fields, load=load)

    def web_read(self, specification):
        # Only sync when competencies_id is explicitly requested; empty {} specs (e.g. M2M diffs) must stay lightweight.
        if specification and 'competencies_id' in specification:
            for job in self:
                if not job.id or not isinstance(job.id, int):
                    continue
                try:
                    job._sync_competencies_from_competency_module()
                except Exception as e:
                    _logger.warning("Auto-sync competencies during web_read failed for job %s: %s", job.id, e)
        return super().web_read(specification)

    @api.constrains('competencies_id')
    def _check_unique_competencies(self):
        for job in self:
            comp_ids = [c.competencies.id for c in job.competencies_id if c.competencies]
            if len(comp_ids) != len(set(comp_ids)):
                raise ValidationError(_(
                    "Duplicate competencies found on Job Position '%s'. Each competency can only be added once."
                ) % job.name)

    @api.onchange('grade_recruitment_id')
    def _onchange_grade_recruitment_id_sync_positions(self):
        """Automatically add positions belonging to added eligible grades, and remove positions when a grade is removed."""
        for job in self:
            selected_grade_ids = set()
            for g in job.grade_recruitment_id:
                if g.job_grade:
                    selected_grade_ids.add(g.job_grade.id)

            # 1. Keep only positions whose grade is still selected (or positions without grade)
            kept_positions = self.env['employee.recruitment.position']
            for p in job.position_id:
                pos_job = p.position
                if pos_job and pos_job.grade:
                    if pos_job.grade.id in selected_grade_ids:
                        kept_positions += p
                else:
                    kept_positions += p

            # 2. Add positions belonging to all selected grades that aren't already present
            existing_pos_ids = set(p.position.id for p in kept_positions if p.position)
            current_job_id = job._origin.id if job._origin else (job.id or 0)

            new_pos_lines = kept_positions
            if selected_grade_ids:
                matching_jobs = self.env['hr.job'].search([
                    ('grade', 'in', list(selected_grade_ids)),
                    ('id', '!=', current_job_id),
                ])
                for m_job in matching_jobs:
                    if m_job.id not in existing_pos_ids:
                        existing_pos_ids.add(m_job.id)
                        new_pos_lines += self.env['employee.recruitment.position'].new({
                            'position': m_job.id,
                            'status': True,
                        })

            job.position_id = new_pos_lines

    @api.onchange('position_id')
    def _onchange_position_id_sync_grades(self):
        """Automatically populate Eligible Grades when Eligible Positions are added or selected."""
        for job in self:
            existing_grade_ids = set()
            for g in job.grade_recruitment_id:
                if g.job_grade:
                    existing_grade_ids.add(g.job_grade.id)

            for pos_line in job.position_id:
                if pos_line.position and pos_line.position.grade:
                    grade_id = pos_line.position.grade.id
                    if grade_id not in existing_grade_ids:
                        existing_grade_ids.add(grade_id)
                        job.grade_recruitment_id += self.env['employee.recruitment.grade'].new({
                            'job_grade': grade_id,
                            'status': True,
                        })

    def _sync_eligible_grades_from_positions(self):
        """Ensure all grades of eligible positions exist in grade_recruitment_id."""
        GradeRecruitment = self.env['employee.recruitment.grade']
        for job in self:
            existing_grade_ids = set(job.grade_recruitment_id.mapped('job_grade.id'))
            for pos_line in job.position_id:
                if pos_line.position and pos_line.position.grade:
                    grade_id = pos_line.position.grade.id
                    if grade_id not in existing_grade_ids:
                        existing_grade_ids.add(grade_id)
                        GradeRecruitment.create({
                            'employee_id': job.id,
                            'job_grade': grade_id,
                            'status': True,
                        })

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_eligible_grades_from_positions()
        return records

    def _sync_positions_from_grades(self):
        """Ensure all jobs of eligible grades exist in position_id, and jobs of removed grades are pruned."""
        PositionRecruitment = self.env['employee.recruitment.position']
        for job in self:
            current_grades = job.grade_recruitment_id.mapped('job_grade')
            current_grade_ids = set(g.id for g in current_grades if g)

            # 1. Prune positions belonging to grades that are no longer eligible
            if current_grade_ids:
                positions_to_remove = job.position_id.filtered(
                    lambda p: p.position and p.position.grade and p.position.grade.id not in current_grade_ids
                )
                if positions_to_remove:
                    positions_to_remove.unlink()
            elif not current_grade_ids and job.grade_recruitment_id:
                pass
            elif not job.grade_recruitment_id and job.position_id:
                positions_to_remove = job.position_id.filtered(lambda p: p.position and p.position.grade)
                if positions_to_remove:
                    positions_to_remove.unlink()

            # 2. Add missing positions for eligible grades
            if current_grade_ids:
                existing_pos_ids = set(job.position_id.mapped('position.id'))
                matching_jobs = self.env['hr.job'].search([
                    ('grade', 'in', list(current_grade_ids)),
                    ('id', '!=', job.id),
                ])
                to_create = []
                for m_job in matching_jobs:
                    if m_job.id not in existing_pos_ids:
                        existing_pos_ids.add(m_job.id)
                        to_create.append({
                            'employee_id': job.id,
                            'position': m_job.id,
                            'status': True,
                        })
                if to_create:
                    PositionRecruitment.create(to_create)

    def write(self, vals):
        res = super().write(vals)
        if 'position_id' in vals:
            self._sync_eligible_grades_from_positions()
        if 'grade_recruitment_id' in vals:
            self._sync_positions_from_grades()
        return res


class res_users_hr_applicant_responsible(models.Model):
    _inherit = 'res.users'

    @api.onchange('login')
    def validate_mail(self):
        if self.login:
            match = re.match(r'^[_a-z0-9-]+(\.[_a-z0-9-]+)*@[a-z0-9-]+(\.[a-z0-9-]+)*(\.[a-z]{2,4})$', self.login)
            if match == None:
                raise ValidationError('Not a valid E-mail ID')


class res_partner_hr_applicant_responsible(models.Model):
    _inherit = 'res.partner'


class attachment_file(models.Model):
    _inherit = 'ir.attachment'


class qualification_multi_record_job(models.Model):
    _name = "hr_qualification_info_job"
    _description = "qualification Profile "
    _rec_name = "qualification"
    job_id = fields.Many2one('hr.job', string="Job Position", help='Select corresponding Job Position')
    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    applicant_id = fields.Many2one('hr.applicant', string="Applicant", help='Select corresponding Applicant')

    qualification = fields.Many2one('recruitment.qualification', string="Recruitment Qualification")
    requirement = fields.Float(string="Requirement(CGPA)")
    response = fields.Float(string="Response")
    smart_search = fields.Selection([('yes', 'Y'), ('no', 'N')], string='Smart Search', default='yes')


class EligibleGrades(models.Model):
    _name = "employee.recruitment.grade"
    _description = "Eligible Grades"
    _rec_name = "job_grade"
    employee_id = fields.Many2one('hr.job', string="Employee", help='Select corresponding Employee')

    job_grade = fields.Many2one("employee.grade", string="Job Grade")
    status = fields.Boolean(string="Status", default=True)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            rec._sync_positions_from_grade()
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'job_grade' in vals or 'employee_id' in vals:
            for rec in self:
                rec._sync_positions_from_grade()
        return res

    def unlink(self):
        for rec in self:
            if rec.employee_id and rec.job_grade:
                matching_jobs = self.env['hr.job'].search([
                    ('grade', '=', rec.job_grade.id),
                    ('id', '!=', rec.employee_id.id),
                ])
                if matching_jobs:
                    self.env['employee.recruitment.position'].search([
                        ('employee_id', '=', rec.employee_id.id),
                        ('position', 'in', matching_jobs.ids),
                    ]).unlink()
        return super().unlink()

    def _sync_positions_from_grade(self):
        self.ensure_one()
        if self.employee_id and self.job_grade:
            # Find all active job positions that belong to this grade
            matching_jobs = self.env['hr.job'].search([
                ('grade', '=', self.job_grade.id),
                ('id', '!=', self.employee_id.id),
            ])
            existing_positions = self.env['employee.recruitment.position'].search([
                ('employee_id', '=', self.employee_id.id),
            ]).mapped('position.id')

            to_create = []
            for job in matching_jobs:
                if job.id not in existing_positions:
                    to_create.append({
                        'employee_id': self.employee_id.id,
                        'position': job.id,
                        'status': True,
                    })
            if to_create:
                self.env['employee.recruitment.position'].create(to_create)


class EligiblePositions(models.Model):
    _name = "employee.recruitment.position"
    _description = "Eligible Positions"
    _rec_name = "position"
    employee_id = fields.Many2one('hr.job', string="Employee", help='Select corresponding Employee')

    position = fields.Many2one("hr.job", string="Position")
    status = fields.Boolean(string="Status", default=True)


class hr_recruitment_stage2(models.Model):
    _inherit = "hr.recruitment.stage"


#
class mail_thread2(models.AbstractModel):
    _inherit = "mail.thread"


class mail_activitymixin2(models.AbstractModel):
    _inherit = "mail.activity.mixin"


class mail_followers2(models.Model):
    _inherit = 'mail.followers'


class res_partner3(models.Model):
    _inherit = 'res.partner'



class experience_multi_record_job(models.Model):
    _name = "hr_experience_info_job"
    _description = "experience Profile"
    _rec_name = "experience"
    job_id = fields.Many2one('hr.job', string="Job Position", help='Select corresponding Job Position')
    applicant_id = fields.Many2one('hr.applicant', string="Applicant", help='Select corresponding Applicant')
    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    # experience = fields.Char(string="Experience")
    experience = fields.Many2one('recruitment.experience', string="Experience")
    requirement = fields.Float(string="Requirement(Years)")
    response = fields.Float(string="Response")
    smart_search = fields.Selection([('yes', 'Y'), ('no', 'N')], string='Smart Search', default='yes')


class competencies_multi_record_job(models.Model):
    _name = "hr_competencies_info_job"
    _description = "Competencies Profile"
    _rec_name = "competencies"

    job_id = fields.Many2one('hr.job', string="Job Position", help='Select corresponding Job Position')
    applicant_id = fields.Many2one('hr.applicant', string="Applicant", help='Select corresponding Applicant')
    employee_id = fields.Many2one('hr.employee', string="Employee", help='Select corresponding Employee')
    competencies = fields.Many2one('competency.competency', string="Competency", ondelete='set null')
    required_level = fields.Selection([
        ('basic', 'Basic'),
        ('intermediate', 'Intermediate'),
        ('advanced', 'Advanced'),
        ('expert', 'Expert'),
    ], string='Required Level', default='intermediate')
    requirement = fields.Char(string="Requirement")
    response = fields.Char(string="Response")
    smart_search = fields.Selection([('yes', 'Y'), ('no', 'N')], string='Smart Search', default='yes')

    @api.constrains('job_id', 'competencies')
    def _check_unique_job_competency(self):
        for rec in self:
            if rec.job_id and rec.competencies:
                duplicates = self.search([
                    ('id', '!=', rec.id),
                    ('job_id', '=', rec.job_id.id),
                    ('competencies', '=', rec.competencies.id)
                ], limit=1)
                if duplicates:
                    comp_name = getattr(rec.competencies, 'display_name', False) or getattr(rec.competencies, 'name', False) or getattr(rec.competencies, 'competency', False) or str(rec.competencies.id)
                    raise ValidationError(_(
                        "The competency '%s' is already assigned to Job Position '%s'. Duplicate competencies are not allowed."
                    ) % (comp_name, rec.job_id.name))

    @api.constrains('employee_id', 'competencies')
    def _check_unique_employee_competency(self):
        for rec in self:
            if rec.employee_id and rec.competencies:
                duplicates = self.search([
                    ('id', '!=', rec.id),
                    ('employee_id', '=', rec.employee_id.id),
                    ('competencies', '=', rec.competencies.id)
                ], limit=1)
                if duplicates:
                    comp_name = getattr(rec.competencies, 'display_name', False) or getattr(rec.competencies, 'name', False) or getattr(rec.competencies, 'competency', False) or str(rec.competencies.id)
                    raise ValidationError(_(
                        "The competency '%s' is already assigned to Employee '%s'. Duplicate competencies are not allowed."
                    ) % (comp_name, rec.employee_id.name))

    @api.constrains('applicant_id', 'competencies')
    def _check_unique_applicant_competency(self):
        for rec in self:
            if rec.applicant_id and rec.competencies:
                duplicates = self.search([
                    ('id', '!=', rec.id),
                    ('applicant_id', '=', rec.applicant_id.id),
                    ('competencies', '=', rec.competencies.id)
                ], limit=1)
                if duplicates:
                    raise ValidationError(_(
                        "The competency '%s' is already assigned to this applicant. Duplicate competencies are not allowed."
                    ) % (rec.competencies.display_name or rec.competencies.name))


class hr_department_job(models.Model):
    _name = "hr_new_department_info_job"
    _description = "HR Department Job Info"
    _rec_name = "work_unit"
    job_id = fields.Many2one('hr.job', string="Employee", help='Select corresponding Employee')
    applicant_id = fields.Many2one('hr.applicant', string="Applicant", help='Select corresponding Applicant')
    # work_unit = fields.Many2one('operating.unit', string="Work Unit", help='Select Work Unit')
    work_unit = fields.Many2one('vacancy.workunit', string="Work Unit", help='Select Work Unit')
    # recruitment_name = fields.Char("Recruitment Name")
    # requirement_start_date = fields.Date("Recruitment Start date")
    # requirement_end_date = fields.Date("Recruitment End date")
    last_date_to_apply = fields.Date("Last Date To Apply")
    number_of_vacancies = fields.Integer("Number of Vacancies")
    # special_conditions = fields.Integer("Special Conditions")
    # analytic_tag = fields.Char("Analytic tag")
    response = fields.Integer(string="Response")

    def unpublish_jobs(self):
        get_list = self.env["hr_new_department_info_job"].search([])
        for val in get_list:
            if val.last_date_to_apply:
                if (val.last_date_to_apply < datetime.date.today()):
                    val.job_id.write({"is_published": False})

    # url_field = fields.Char('Interview Form', default='https://www.odoo.com')
    def interview_form(self):
        pass
        # survey_id = fields.Char("Interview Form")
    # class time_off(models.Model):



class AllTimeOff(models.Model):
    _inherit = "hr.leave"

    job_grade = fields.Many2one('employee.grade', 'Job Grade', required=True)
    job_category = fields.Many2one('employee.job', 'Job Category')
    job_position = fields.Many2one("hr.job", string="Job Position", help="Job Position")
    operating_unit = fields.Many2one('operating.unit', 'Operating Unit')
    gender = fields.Selection([('male', 'Male'), ('female', 'Female'), ('other', 'Other')],
                              string='Gender', default='male')

    @api.onchange('employee_id')
    def _onchange_acting_employee_info(self):
        self.job_grade = self.employee_id.job_grade.id
        self.job_category = self.employee_id.contract_id.job_category.id
        self.job_position = self.employee_id.job_position.id
        self.operating_unit = self.employee_id.default_operating_unit_id.id

