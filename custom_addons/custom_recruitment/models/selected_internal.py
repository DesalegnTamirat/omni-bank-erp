import os
import base64
import logging
from email.policy import default
from datetime import date, datetime, timedelta

from odoo import api, models, fields, _
from odoo.fields import Command
from odoo.exceptions import UserError, ValidationError
from markupsafe import Markup, escape
from .recruitment_offer_letter import amount_to_words_birr
from .clean_utils import clean_job_position_name, get_sender_signoff_html, get_sender_signoff_text

# Initialize the logger
_logger = logging.getLogger(__name__)


def _format_clean_text(val):
    if not val:
        return ""
    if hasattr(val, 'grade_name') and val.grade_name:
        return clean_job_position_name(val.grade_name)
    return clean_job_position_name(val)

def _update_employee_job_grade(emp, grade_val):
    if not emp or not grade_val:
        return
    
    vals = {}
    grade_rec = False

    if isinstance(grade_val, int):
        grade_rec = emp.env['employee.grade'].browse(grade_val)
    elif isinstance(grade_val, str) and grade_val.isdigit():
        grade_rec = emp.env['employee.grade'].browse(int(grade_val))
    
    if not grade_rec and isinstance(grade_val, str):
        g_str = grade_val.strip()
        grade_rec = emp.env['employee.grade'].search([
            '|', ('grade_name', '=ilike', g_str), ('grade_code', '=ilike', g_str)
        ], limit=1)
        if not grade_rec and 'grade' in g_str.lower():
            clean_str = g_str.lower().replace('grade', '').strip()
            grade_rec = emp.env['employee.grade'].search([
                '|', ('grade_name', '=ilike', clean_str), ('grade_code', '=ilike', clean_str)
            ], limit=1)

    if grade_rec and grade_rec.exists():
        if hasattr(emp, 'job_grade'):
            vals['job_grade'] = grade_rec.id
        if hasattr(emp, 'grade'):
            vals['grade'] = grade_rec.id

    if hasattr(emp, 'emp_grade'):
        vals['emp_grade'] = str(grade_val)

    if vals:
        emp.write(vals)


def _update_pbms_and_operating_unit_counts(env, operating_unit_id, job_id, count=1, old_ou=None, old_job=None):
    """
    Increments fulfilled_quantity on pbms.plan.category.line
    and recomputes operating.unit.job.position active/total/vacant metrics
    for both the destination (operating_unit_id, job_id) and source (old_ou, old_job).
    """
    if 'pbms.plan.category.line' in env and operating_unit_id and job_id:
        PbmsLine = env['pbms.plan.category.line'].sudo()
        if 'fulfilled_quantity' in PbmsLine._fields:
            ou_id = operating_unit_id.id if hasattr(operating_unit_id, 'id') else operating_unit_id
            j_id = job_id.id if hasattr(job_id, 'id') else job_id
            lines = PbmsLine.search([
                ('line_type', '=', 'manpower'),
                ('org_unit_id', '=', ou_id),
                ('job_id', '=', j_id),
            ])
            for line in lines:
                curr_fulfilled = line.fulfilled_quantity or 0
                line.with_context(bypass_plan_lock=True).write({'fulfilled_quantity': curr_fulfilled + count})

    if 'operating.unit.job.position' in env:
        OUJobPos = env['operating.unit.job.position'].sudo()
        pairs = []
        if operating_unit_id and job_id:
            pairs.append((
                operating_unit_id.id if hasattr(operating_unit_id, 'id') else operating_unit_id,
                job_id.id if hasattr(job_id, 'id') else job_id,
            ))
        if old_ou and old_job:
            pairs.append((
                old_ou.id if hasattr(old_ou, 'id') else old_ou,
                old_job.id if hasattr(old_job, 'id') else old_job,
            ))
        for p_ou, p_job in set(pairs):
            pos_lines = OUJobPos.search([
                ('operating_unit_id', '=', p_ou),
                ('job_position_id', '=', p_job),
            ])
            if pos_lines:
                pos_lines._recompute_all_counts()


class NewInternalRecruitmentSelected(models.Model):
    _name = "new.internal.recruitment.selected"
    _description = "New Internal Recruitment Selected"
    _inherit = "mail.thread"
    _rec_name = "job_position"
    active = fields.Boolean(default=True)

    def unlink(self):
        """ Prohibit hard deletion of recruitment selection records for compliance """
        raise UserError(_("Deletion of recruitment selection records is strictly prohibited for audit integrity. You may archive records instead."))

    def _compute_display_name(self):
        for rec in self:
            rec.display_name = clean_job_position_name(rec.job_position) or str(rec.id)

    job_position = fields.Many2one("hr.job", string="Job Position")
    job_location = fields.Char(string="Work Unit")
    job_grade = fields.Char(string="Grade")
    workunit_id = fields.Integer(string="Work Unit Id")
    job_grade_id = fields.Integer(string="Job Grade Id")
    job_category = fields.Char(string="Category")
    emp_type = fields.Char(string="Employment Type")
    recruitment_reference = fields.Char(string="Recruitment Reference")
    relevant_experience = fields.Integer(string="Relevant Experience")
    highest_cgpa = fields.Integer(string="Highest CGPA")
    vacancy_announced_on = fields.Date(string="Vacancy Announced On")
    no_of_vacancies = fields.Integer(string="Number of Vacancies")
    minimum_number_years_in_company = fields.Integer(string="Minimum Number of Years in the Company", default=1)
    no_of_months_since_last_written_notice = fields.Integer(string="No of Months since last Written notice", default=12)
    no_of_months_since_last_promotion = fields.Integer(string="No of Months since last Promotion", default=12)
    minimum_pms_score = fields.Float(string="Minimum PMS Score", default=75.0)
    transfer_eval_mode = fields.Selection([
        ('standard', 'Standard (Exam + Interview)'),
        ('interview_only', 'Interview Only'),
        ('transfer_matrix_only', 'Transfer Matrix Only'),
    ], string='Transfer Evaluation Mode', default='transfer_matrix_only')
    supervisor_rec_requested = fields.Boolean(string="Supervisor Recommendation Requested", default=False)
    app_date_weight = fields.Float(string="Application Date Weight (%)", default=20.0)
    experience_weight = fields.Float(string="Experience Weight (%)", default=20.0)
    location_weight = fields.Float(string="Location Weight (%)", default=20.0)
    recommendation_weight = fields.Float(string="Recommendation Weight (%)", default=10.0)
    status = fields.Selection([('draft', 'Draft'), ('shortlist', 'Shortlisted'), ('notify', 'Notified'), ('evaluate', 'Evaluate'), ('approved', 'Approved')], string="Status", default='draft')
    state = fields.Selection([('draft', 'Draft'), ('shortlist', 'Shortlisted'), ('notify', 'Notified'), ('evaluate', 'Evaluate'), ('approved', 'Approved')], string="State", default='draft')
    exam_candidate_summary = fields.Text(
        string="Exam & Selected Candidates Summary",
        help="Summary regarding exams (written & interview) and selected candidates for the Approval Committee review."
    )

    committee_notified = fields.Boolean(string="Committee Notified", default=False)
    minute_signed = fields.Boolean(string="Minute Signed", default=False)
    employees_promoted = fields.Boolean(string="Employees Promoted", default=False)

    allowed_hiring_operating_unit_ids = fields.Many2many(
        'operating.unit',
        string="Allowed Hiring Work Units",
        compute="_compute_allowed_hiring_work_units"
    )

    @api.depends('vacancy_id', 'recruitment_reference')
    def _compute_allowed_hiring_work_units(self):
        for rec in self:
            vac = False
            if rec.vacancy_id and isinstance(rec.vacancy_id, int):
                vac = self.env['job.vacancy'].browse(rec.vacancy_id)
            elif rec.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', rec.vacancy_reference)], limit=1)
            if vac and vac.exists():
                rec.allowed_hiring_operating_unit_ids = vac.get_hiring_operating_units()
            else:
                rec.allowed_hiring_operating_unit_ids = self.env['operating.unit']

    def _auto_init(self):
        res = super()._auto_init()
        from odoo.tools.sql import table_exists, column_exists

        # --- Statement 1: Add missing columns ---
        try:
            if table_exists(self.env.cr, 'new_internal_recruitment_selected'):
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute("""
                        ALTER TABLE new_internal_recruitment_selected
                        ADD COLUMN IF NOT EXISTS approval_hierarchy_type VARCHAR
                    """)
                for col in ('chairperson_id INT4', 'panel_member_id INT4', 'secretary_id INT4', 'observer_id INT4'):
                    col_name = col.split()[0]
                    col_type = col.split()[1]
                    try:
                        with self.env.cr.savepoint(flush=False):
                            self.env.cr.execute(
                                "ALTER TABLE new_internal_recruitment_selected ADD COLUMN IF NOT EXISTS %s %s" % (col_name, col_type)
                            )
                    except Exception as e:
                        _logger.warning("_auto_init col %s: %s", col_name, e)
        except Exception as e:
            _logger.warning("_auto_init col approval_hierarchy_type: %s", e)

        # --- Statement 2: Set default state/status ---
        try:
            if table_exists(self.env.cr, 'new_internal_recruitment_selected'):
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute("""
                        UPDATE new_internal_recruitment_selected
                        SET state = 'notify',
                            status = 'notify'
                        WHERE state IS NULL OR state IN ('', 'draft')
                           OR status IS NULL OR status IN ('', 'draft')
                    """)
        except Exception as e:
            _logger.warning("_auto_init state update: %s", e)

        # --- Statement 3: Strip JSON-style en_US wrapping from emp_position (dollar-quoted to avoid escaping) ---
        try:
            if (
                table_exists(self.env.cr, 'new_internal_recruitment_selected_candidates')
                and column_exists(self.env.cr, 'new_internal_recruitment_selected_candidates', 'emp_position')
            ):
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute(r"""
                        UPDATE new_internal_recruitment_selected_candidates
                        SET emp_position = regexp_replace(
                            regexp_replace(emp_position, $$^\{"en_US":\s*"$$, ''),
                            $$"\}$$, ''
                        )
                        WHERE emp_position LIKE '%en_US%'
                    """)
        except Exception as e:
            _logger.warning("_auto_init emp_position strip: %s", e)

        # --- Statement 4: Fix promotion_status / selection_type defaults ---
        try:
            if table_exists(self.env.cr, 'new_internal_recruitment_selected_candidates'):
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute("""
                        UPDATE new_internal_recruitment_selected_candidates
                        SET promotion_status = COALESCE(NULLIF(promotion_status, ''), 'draft'),
                            selection_type = 'pending'
                        WHERE selection_type IS NULL
                           OR selection_type = ''
                           OR (
                               selection_type IN ('selected', 'Selected')
                               AND (rank IS NULL OR rank = 0)
                               AND (weighted_score IS NULL OR weighted_score = 0)
                           );

                        UPDATE new_internal_recruitment_selected_candidates
                        SET transfer_status = 'transferred'
                        WHERE transfer_type = 'same_unit'
                          AND acceptance_status = 'accepted'
                          AND transfer_status in ('pending_release', 'draft');

                        UPDATE new_internal_recruitment_selected_candidates
                        SET promotion_status = 'promoted'
                        WHERE promotion_type = 'same_unit'
                          AND acceptance_status = 'accepted'
                          AND promotion_status in ('pending_release', 'draft');
                    """)
        except Exception as e:
            _logger.warning("_auto_init promotion_status defaults: %s", e)

        return res
    panel_notified = fields.Boolean(string="Panel Notified", default=False)
    exam_scores_fetched = fields.Boolean(string="Exam Scores Fetched", default=False)
    interview_scores_fetched = fields.Boolean(string="Interview Scores Fetched", default=False)
    scores_computed = fields.Boolean(string="Scores Computed", default=False)
    selection_notified = fields.Boolean(string="Selection Notified", default=False)
    selection_notified_by_user_id = fields.Many2one('res.users', string="Selection Notified By User")
    vacancy_reference = fields.Char(string="Vacancy Reference")
    vacancy_id = fields.Integer(string="Vacancy ID")
    is_lateral_transfer = fields.Boolean(
        string="Is Lateral Transfer",
        compute="_compute_is_lateral_transfer",
        store=True,
    )

    @api.depends('vacancy_id', 'vacancy_reference', 'recruitment_reference')
    def _compute_is_lateral_transfer(self):
        for rec in self:
            vac = False
            if rec.vacancy_id and isinstance(rec.vacancy_id, int):
                vac = self.env['job.vacancy'].browse(rec.vacancy_id)
            elif hasattr(rec.vacancy_id, 'vacancy_status'):
                vac = rec.vacancy_id
            if not vac and rec.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', rec.vacancy_reference)], limit=1)
            if vac and vac.exists():
                rec.is_lateral_transfer = vac.is_lateral_transfer
            else:
                ref = (rec.vacancy_reference or rec.recruitment_reference or '').upper()
                rec.is_lateral_transfer = bool('LAT' in ref and 'INT' not in ref)

    has_delegation_requests = fields.Boolean(
        compute='_compute_has_delegation_requests',
        string="Has Delegation Requests"
    )

    @api.depends('new_int_rec_panel.delegation_state', 'new_int_rec_panel.response_status')
    def _compute_has_delegation_requests(self):
        for rec in self:
            rec.has_delegation_requests = any(
                (line.delegation_state and line.delegation_state != 'draft') or line.response_status == 'delegation_requested'
                for line in rec.new_int_rec_panel
            )

    show_reschedule_button = fields.Boolean(
        compute='_compute_show_reschedule_button',
        string="Show Reschedule Button"
    )

    @api.depends('panel_notified', 'new_int_rec_panel.response_status')
    def _compute_show_reschedule_button(self):
        for rec in self:
            if not rec.panel_notified or not rec.new_int_rec_panel:
                rec.show_reschedule_button = False
            else:
                rec.show_reschedule_button = any(
                    line.response_status in ['unavailable', 'reschedule_requested']
                    for line in rec.new_int_rec_panel
                )

    # ── Per-vacancy configurable assessment weights ─────────────────────────
    # HR configures these BEFORE computing the final score.
    # They override the global weight matrix for this specific vacancy.
    pms_weight = fields.Float(
        string="PMS Weight (%)", default=40.0, digits=(5, 2),
        help="Weight % for PMS score in the final weighted score formula."
    )
    written_weight = fields.Float(
        string="Written Exam Weight (%)", default=30.0, digits=(5, 2),
        help="Weight % for Written Exam score in the final weighted score formula."
    )
    interview_weight = fields.Float(
        string="Interview Weight (%)", default=30.0, digits=(5, 2),
        help="Weight % for Interview score in the final weighted score formula."
    )

    @api.onchange("job_category", "job_position", "transfer_eval_mode")
    def _onchange_set_internal_brd_default_weights(self):
        """
        BRD Matrix Default Auto-Population:
        - Transfer / Lateral: 30% PMS + 20% App Date + 20% Exp + 20% Loc + 10% Rec
        - Managerial: 60% PMS + 40% Interview (0% Exam)
        - Non-Managerial: 40% PMS + 30% Exam + 30% Interview
        - Junior: 50% PMS + 25% Exam + 25% Interview
        """
        is_transfer = self.transfer_eval_mode == 'transfer_matrix_only' or (
            self.vacancy_id and getattr(self.vacancy_id, 'internal_movement_type', False) in ('lateral', 'transfer')
        )
        if is_transfer:
            self.pms_weight = 30.0
            self.app_date_weight = 20.0
            self.experience_weight = 20.0
            self.location_weight = 20.0
            self.recommendation_weight = 10.0
            self.written_weight = 0.0
            self.interview_weight = 0.0
            return

        cat_str = (self.job_category or "").lower()
        if "managerial" in cat_str and "non" not in cat_str:
            self.pms_weight = 60.0
            self.written_weight = 0.0
            self.interview_weight = 40.0
        elif "junior" in cat_str:
            self.pms_weight = 50.0
            self.written_weight = 25.0
            self.interview_weight = 25.0
        else:
            self.pms_weight = 40.0
            self.written_weight = 30.0
            self.interview_weight = 30.0
    written_exam_date = fields.Datetime(string="Written Exam Date")
    exam_location=fields.Text(string="Exam Location")
    interview_accepted_count = fields.Float(string="Interview Accepted Count")
    exam_scheduled = fields.Selection([('Yes', 'Yes'),
                                            ('No', 'No')], string="Exam Scheduled", default='No')
    interview_scheduled = fields.Selection([('Yes', 'Yes'),
                                       ('No', 'No')], string="Interview Scheduled",default='No')
    interview_date = fields.Datetime(string="Interview Date")
    interview_location = fields.Text(string="Interview Location")
    promotion_revocation_days=fields.Date(string="Promotion Revocation Days")

    @api.onchange('written_exam_date')
    def _onchange_written_exam_date(self):
        if not self.written_exam_date:
            return
        now = fields.Datetime.now()
        warning_msgs = []
        if self.written_exam_date <= now:
            warning_msgs.append(_("Written Exam Date cannot be in the past or back-dated. It must be greater than current date and time."))
            self.written_exam_date = False
        else:
            vac = False
            if self.vacancy_id:
                vac = self.env['job.vacancy'].browse(self.vacancy_id)
            elif self.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
            if vac and vac.exists() and vac.last_date_to_apply:
                local_exam_date = fields.Datetime.context_timestamp(self, self.written_exam_date).date()
                if local_exam_date <= vac.last_date_to_apply:
                    warning_msgs.append(_(
                        "Written Exam Date (%(exam_date)s) must be greater than Last Date To Apply (%(deadline)s)."
                    ) % {
                        'exam_date': local_exam_date.strftime('%Y-%m-%d'),
                        'deadline': vac.last_date_to_apply.strftime('%Y-%m-%d'),
                    })
                    self.written_exam_date = False
        if warning_msgs:
            return {
                'warning': {
                    'title': _("Invalid Written Exam Date"),
                    'message': "\n".join(warning_msgs),
                }
            }

    @api.onchange('interview_date', 'written_exam_date')
    def _onchange_interview_date(self):
        if not self.interview_date:
            return
        now = fields.Datetime.now()
        warning_msgs = []
        if self.interview_date <= now:
            warning_msgs.append(_("Interview Date cannot be in the past or back-dated. It must be greater than current date and time."))
            self.interview_date = False
        else:
            vac = False
            if self.vacancy_id:
                vac = self.env['job.vacancy'].browse(self.vacancy_id)
            elif self.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
            if vac and vac.exists() and vac.last_date_to_apply:
                local_inter_date = fields.Datetime.context_timestamp(self, self.interview_date).date()
                if local_inter_date <= vac.last_date_to_apply:
                    warning_msgs.append(_(
                        "Interview Date (%(interview_date)s) must be greater than Last Date To Apply (%(deadline)s)."
                    ) % {
                        'interview_date': local_inter_date.strftime('%Y-%m-%d'),
                        'deadline': vac.last_date_to_apply.strftime('%Y-%m-%d'),
                    })
                    self.interview_date = False
            if self.written_exam_date and self.interview_date and self.interview_date < self.written_exam_date:
                warning_msgs.append(_("Interview Date cannot be earlier than Written Exam Date."))
                self.interview_date = False
        if warning_msgs:
            return {
                'warning': {
                    'title': _("Invalid Interview Date"),
                    'message': "\n".join(warning_msgs),
                }
            }
    new_int_rec_sel = fields.One2many("new.internal.recruitment.selected.candidates", "new_int_sel_cand", string="Selected candidates for Recruitment")
    new_int_rec_panel = fields.One2many("new.internal.recruitment.panel", "new_int_panel",string="Selected Panel for Recruitment")
    recr_selected_team_id = fields.One2many("new.recrt.delegation.team", "new_rec_del_id", string="Internal Recruitment Selected Delegation Team")

    @api.constrains('new_int_rec_panel')
    def _check_duplicate_internal_panel_members(self):
        for rec in self:
            active_panels = rec.new_int_rec_panel.filtered(lambda p: p.active and p.emp_name)
            emp_ids = active_panels.mapped('emp_name.id')
            if len(emp_ids) != len(set(emp_ids)):
                seen = set()
                dups = set()
                for p in active_panels:
                    if p.emp_name.id in seen:
                        dups.add(p.emp_name.name)
                    else:
                        seen.add(p.emp_name.id)
                raise ValidationError(_(
                    "The following employee(s) are already added as panel members: %s. Duplicate panel members are not allowed for the same vacancy."
                ) % (", ".join(dups)))

    approval_hierarchy_type = fields.Selection(
        [
            ("ho_district_grade2_plus", "Head Office & District Grade II and above"),
            ("non_managerial_ho", "For all non-managerial head office"),
            ("non_managerial_district", "For all non-managerial district"),
        ],
        string="Approval Hierarchy Category",
        tracking=True,
    )
    chairperson_id = fields.Many2one("res.users", string="Chairperson", tracking=True)
    panel_member_id = fields.Many2one("res.users", string="Panel Member", tracking=True)
    secretary_id = fields.Many2one("res.users", string="Panel Member & Secretary", tracking=True)
    observer_id = fields.Many2one(
        "res.users", string="Labor Representative (Observer)", tracking=True,
        help="Observer role (optional to sign)"
    )
    allowed_chairperson_user_ids = fields.Many2many(
        "res.users",
        compute="_compute_allowed_committee_users",
        string="Allowed Chairperson Users",
    )
    allowed_panel_member_user_ids = fields.Many2many(
        "res.users",
        compute="_compute_allowed_committee_users",
        string="Allowed Panel Member Users",
    )
    allowed_secretary_user_ids = fields.Many2many(
        "res.users",
        compute="_compute_allowed_committee_users",
        string="Allowed Secretary Users",
    )
    allowed_observer_user_ids = fields.Many2many(
        "res.users",
        compute="_compute_allowed_committee_users",
        string="Allowed Observer Users",
    )

    @api.depends("approval_hierarchy_type", "workunit_id", "vacancy_id")
    def _compute_allowed_committee_users(self):
        ConfigModel = self.env["committee.role.config"]
        for rec in self:
            htype = rec.approval_hierarchy_type or "ho_district_grade2_plus"
            cfg = ConfigModel.get_config_for_hierarchy(htype, scope="internal")
            ou = False
            vac = False
            if rec.vacancy_id:
                vac = self.env["job.vacancy"].browse(rec.vacancy_id) if isinstance(rec.vacancy_id, int) else rec.vacancy_id
            if vac and hasattr(vac, "operating_unit_id"):
                ou = vac.operating_unit_id
            elif rec.workunit_id:
                ou = self.env["operating.unit"].browse(rec.workunit_id) if isinstance(rec.workunit_id, int) else rec.workunit_id
            dept = (getattr(vac.operating_unit_id, "department", False) or (vac.job_position.department_id if vac and vac.job_position else False)) if vac else False
            if cfg:
                rec.allowed_chairperson_user_ids = cfg.get_allowed_users_for_role("chairperson", operating_unit=ou, department=dept)
                rec.allowed_panel_member_user_ids = cfg.get_allowed_users_for_role("panel_member", operating_unit=ou, department=dept)
                rec.allowed_secretary_user_ids = cfg.get_allowed_users_for_role("secretary", operating_unit=ou, department=dept)
                rec.allowed_observer_user_ids = cfg.get_allowed_users_for_role("observer", operating_unit=ou, department=dept)
            else:
                rec.allowed_chairperson_user_ids = False
                rec.allowed_panel_member_user_ids = False
                rec.allowed_secretary_user_ids = False
                rec.allowed_observer_user_ids = False

    @api.onchange("approval_hierarchy_type", "workunit_id", "vacancy_id")
    def _onchange_committee_hierarchy_roles(self):
        ConfigModel = self.env["committee.role.config"]
        htype = self.approval_hierarchy_type or "ho_district_grade2_plus"
        cfg = ConfigModel.get_config_for_hierarchy(htype, scope="internal")
        ou = False
        vac = False
        if self.vacancy_id:
            vac = self.env["job.vacancy"].browse(self.vacancy_id) if isinstance(self.vacancy_id, int) else self.vacancy_id
        if vac and hasattr(vac, "operating_unit_id"):
            ou = vac.operating_unit_id
        elif self.workunit_id:
            ou = self.env["operating.unit"].browse(self.workunit_id) if isinstance(self.workunit_id, int) else self.workunit_id
        dept = (getattr(vac.operating_unit_id, "department", False) or (vac.job_position.department_id if vac and vac.job_position else False)) if vac else False

        if cfg:
            c_users = cfg.get_allowed_users_for_role("chairperson", operating_unit=ou, department=dept)
            p_users = cfg.get_allowed_users_for_role("panel_member", operating_unit=ou, department=dept)
            s_users = cfg.get_allowed_users_for_role("secretary", operating_unit=ou, department=dept)
            o_users = cfg.get_allowed_users_for_role("observer", operating_unit=ou, department=dept)

            self.allowed_chairperson_user_ids = c_users
            self.allowed_panel_member_user_ids = p_users
            self.allowed_secretary_user_ids = s_users
            self.allowed_observer_user_ids = o_users

            if c_users:
                if self.chairperson_id and self.chairperson_id.id not in c_users.ids:
                    self.chairperson_id = c_users[0] if len(c_users) == 1 else False
                elif not self.chairperson_id and len(c_users) == 1:
                    self.chairperson_id = c_users[0]
            else:
                self.chairperson_id = False

            if p_users:
                if self.panel_member_id and self.panel_member_id.id not in p_users.ids:
                    self.panel_member_id = p_users[0] if len(p_users) == 1 else False
                elif not self.panel_member_id and len(p_users) == 1:
                    self.panel_member_id = p_users[0]
            else:
                self.panel_member_id = False

            if s_users:
                if self.secretary_id and self.secretary_id.id not in s_users.ids:
                    self.secretary_id = s_users[0] if len(s_users) == 1 else False
                elif not self.secretary_id and len(s_users) == 1:
                    self.secretary_id = s_users[0]
            else:
                self.secretary_id = False

            if o_users:
                if self.observer_id and self.observer_id.id not in o_users.ids:
                    self.observer_id = o_users[0] if len(o_users) == 1 else False
                elif not self.observer_id and len(o_users) == 1:
                    self.observer_id = o_users[0]
            else:
                self.observer_id = False

            self._onchange_committee_hierarchy_roles_sync_lines()
            return {
                "domain": {
                    "chairperson_id": [("id", "in", c_users.ids)] if c_users else [("id", "=", False)],
                    "panel_member_id": [("id", "in", p_users.ids)] if p_users else [("id", "=", False)],
                    "secretary_id": [("id", "in", s_users.ids)] if s_users else [("id", "=", False)],
                    "observer_id": [("id", "in", o_users.ids)] if o_users else [("id", "=", False)],
                }
            }

    @api.onchange("chairperson_id", "panel_member_id", "secretary_id", "observer_id")
    def _onchange_committee_hierarchy_roles_sync_lines(self):
        if self.env.context.get("syncing_committee_roles"):
            return
        lines = self.recr_selected_team_id
        role_users = {
            "chairperson": self.chairperson_id,
            "panel_member": self.panel_member_id,
            "secretary": self.secretary_id,
            "observer": self.observer_id,
        }
        remaining_lines = []
        seen_roles = set()
        for line in lines:
            r = line.role
            if r in role_users:
                u = role_users[r]
                if u:
                    if line.employee_name != u:
                        line.employee_name = u
                    seen_roles.add(r)
                    remaining_lines.append(line)
            else:
                remaining_lines.append(line)

        new_cmds = []
        for r, u in role_users.items():
            if u and r not in seen_roles:
                new_cmds.append(Command.create({
                    "role": r,
                    "employee_name": u.id,
                    "status": "active",
                    "is_mandatory": (r != "observer"),
                }))

        if new_cmds:
            existing_cmds = [Command.link(l.id.origin or l.id) for l in remaining_lines if (l.id.origin or l.id)]
            self.recr_selected_team_id = existing_cmds + new_cmds
        else:
            self.recr_selected_team_id = remaining_lines

    @api.onchange("recr_selected_team_id")
    def _onchange_committee_lines_sync_hierarchy(self):
        if self.env.context.get("syncing_committee_roles"):
            return
        role_to_user = {}
        for line in self.recr_selected_team_id:
            if getattr(line, "active", True) and line.role and line.role not in role_to_user:
                role_to_user[line.role] = line.employee_name

        self.chairperson_id = role_to_user.get("chairperson", False)
        self.panel_member_id = role_to_user.get("panel_member", False)
        self.secretary_id = role_to_user.get("secretary", False)
        self.observer_id = role_to_user.get("observer", False)

    def _sync_committee_lines_from_hierarchy(self):
        for rec in self:
            lines = rec.recr_selected_team_id
            role_users = {
                "chairperson": rec.chairperson_id,
                "panel_member": rec.panel_member_id,
                "secretary": rec.secretary_id,
                "observer": rec.observer_id,
            }

            commands = []
            existing_roles = set()
            for line in lines:
                r = line.role
                if r in role_users:
                    u = role_users[r]
                    if u:
                        existing_roles.add(r)
                        if line.employee_name != u:
                            commands.append(Command.update(line.id, {"employee_name": u.id, "status": "active"}))
                    else:
                        commands.append(Command.delete(line.id))

            for r, u in role_users.items():
                if u and r not in existing_roles:
                    commands.append(Command.create({
                        "role": r,
                        "employee_name": u.id,
                        "status": "active",
                        "is_mandatory": (r != "observer"),
                    }))

            if commands:
                rec.with_context(syncing_committee_roles=True).write({"recr_selected_team_id": commands})

            if rec.vacancy_id:
                vac = self.env["job.vacancy"].browse(rec.vacancy_id) if isinstance(rec.vacancy_id, int) else rec.vacancy_id
                if vac and vac.exists():
                    v_vals = {
                        "chairperson_id": rec.chairperson_id.id if rec.chairperson_id else False,
                        "panel_member_id": rec.panel_member_id.id if rec.panel_member_id else False,
                        "secretary_id": rec.secretary_id.id if rec.secretary_id else False,
                        "observer_id": rec.observer_id.id if rec.observer_id else False,
                    }
                    vac.with_context(syncing_committee_roles=True).write(v_vals)

    def _sync_hierarchy_from_committee_lines(self):
        for rec in self:
            lines = rec.recr_selected_team_id.filtered(lambda l: l.active)
            role_to_user = {}
            for line in lines:
                if line.role and line.role not in role_to_user:
                    role_to_user[line.role] = line.employee_name.id if line.employee_name else False

            vals_to_write = {}
            for r_name, f_name in [
                ("chairperson", "chairperson_id"),
                ("panel_member", "panel_member_id"),
                ("secretary", "secretary_id"),
                ("observer", "observer_id"),
            ]:
                target_u_id = role_to_user.get(r_name, False)
                curr_u_id = getattr(rec, f_name).id if getattr(rec, f_name) else False
                if curr_u_id != target_u_id:
                    vals_to_write[f_name] = target_u_id

            if vals_to_write:
                rec.with_context(syncing_committee_roles=True).write(vals_to_write)
                if rec.vacancy_id:
                    vac = self.env["job.vacancy"].browse(rec.vacancy_id) if isinstance(rec.vacancy_id, int) else rec.vacancy_id
                    if vac and vac.exists():
                        vac.with_context(syncing_committee_roles=True).write(vals_to_write)

    def _get_partner_for_employee(self, emp):
        if not emp:
            return False
        emp_sudo = emp.sudo()
        if getattr(emp_sudo, 'user_id', False) and emp_sudo.user_id.partner_id:
            return emp_sudo.user_id.partner_id
        if getattr(emp_sudo, 'work_contact_id', False):
            return emp_sudo.work_contact_id
        if getattr(emp_sudo, 'name', False):
            partner = self.env["res.partner"].sudo().search([("name", "=", emp_sudo.name)], limit=1)
            if partner:
                return partner
        return False

    def _get_partner_for_user(self, user):
        if not user:
            return False
        user_sudo = user.sudo()
        if getattr(user_sudo, 'partner_id', False):
            return user_sudo.partner_id
        if getattr(user_sudo, 'name', False):
            partner = self.env["res.partner"].sudo().search([("name", "=", user_sudo.name)], limit=1)
            if partner:
                return partner
        return False

    total_candidates_count = fields.Integer(string="Total Applicants", compute="_compute_candidate_counts")
    selected_candidates_count = fields.Integer(string="Selected", compute="_compute_candidate_counts")
    reserve_candidates_count = fields.Integer(string="Reserve Pool", compute="_compute_candidate_counts")
    disqualified_candidates_count = fields.Integer(string="Disqualified", compute="_compute_candidate_counts")

    @api.depends("new_int_rec_sel", "new_int_rec_sel.selection_type")
    def _compute_candidate_counts(self):
        for rec in self:
            cands = rec.new_int_rec_sel
            rec.total_candidates_count = len(cands)
            rec.selected_candidates_count = len(cands.filtered(lambda c: c.selection_type in ('selected', 'Selected')))
            rec.reserve_candidates_count = len(cands.filtered(lambda c: c.selection_type in ('reserve', 'reserved', 'Reserve', 'Reserved')))
            rec.disqualified_candidates_count = len(cands.filtered(lambda c: c.selection_type in ('rejected', 'Disqualified')))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            vac = self.env['job.vacancy'].browse(rec.vacancy_id) if rec.vacancy_id else False
            if (not vac or not vac.exists()) and rec.vacancy_reference and rec.vacancy_reference != 'New':
                vac = self.env['job.vacancy'].search([('reference', '=', rec.vacancy_reference)], limit=1)
            if vac and vac.exists() and vac.selected_recruitment_id != rec:
                vac.sudo().write({'selected_recruitment_id': rec.id})
            rec._sync_committee_lines_from_hierarchy()
        return records

    def write(self, vals):
        res = super().write(vals)
        for rec in self:
            vac = self.env['job.vacancy'].browse(rec.vacancy_id) if rec.vacancy_id else False
            if (not vac or not vac.exists()) and rec.vacancy_reference and rec.vacancy_reference != 'New':
                vac = self.env['job.vacancy'].search([('reference', '=', rec.vacancy_reference)], limit=1)
            if vac and vac.exists() and vac.selected_recruitment_id != rec:
                vac.sudo().write({'selected_recruitment_id': rec.id})

        if not self.env.context.get('syncing_committee_roles'):
            h_keys = {'chairperson_id', 'panel_member_id', 'secretary_id', 'observer_id'}
            l_keys = {'recr_selected_team_id'}
            if h_keys.intersection(vals.keys()):
                for rec in self:
                    rec.with_context(syncing_committee_roles=True)._sync_committee_lines_from_hierarchy()
            elif l_keys.intersection(vals.keys()):
                for rec in self:
                    rec.with_context(syncing_committee_roles=True)._sync_hierarchy_from_committee_lines()
        return res

    def notify(self):
        if not self.scores_computed:
            raise UserError(_("Sequence Error: You must compute & rank final scores ('Compute Final Scores') before notifying approvers."))
        selected_cands = self.new_int_rec_sel.filtered(lambda c: c.selection_type in ('selected', 'Selected'))
        if not selected_cands:
            raise UserError(_("No candidates have passed both the examination and interview assessments (minimum 50% required in each stage). Cannot proceed to notify the approval committee."))
        if not self.recr_selected_team_id or not self.recr_selected_team_id.filtered(lambda t: t.employee_name or t.alternate_committee_member):
            raise UserError(_("Please add committee members in the Committee / Delegation Team tab before notifying approvers."))
        p_id = self.id
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute('SELECT job_vacancy_minute(%s)', (p_id,))
        except Exception as e:
            _logger.warning("Stored procedure job_vacancy_minute failed: %s", e)
        for com in self.recr_selected_team_id:
            usr = False
            if com.employee_name:
                usr = self._get_partner_for_user(com.employee_name)
            elif com.alternate_committee_member:
                usr = self._get_partner_for_user(com.alternate_committee_member)
            if usr:
                self.mail_channel_msgs(usr.id, self.vacancy_reference or '', self.job_position.name if self.job_position else '')
        self.status = "notify"
        self.state = "notify"
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Approvers Notified'),
                'message': _('Committee members have been notified for internal vacancy selection approval.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def mail_channel_msgs(self, rec_id, ref, arg1):
        channel = self.env['discuss.channel']._get_or_create_chat(partners_to=[rec_id])
        pos_title = arg1 or self._get_position_title()
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        sel_url = f"{base_url.rstrip('/')}/web#id={self.id}&model=new.internal.recruitment.selected&view_type=form" if base_url else f"/web#id={self.id}&model=new.internal.recruitment.selected&view_type=form"
        message = Markup(
            f"<p>Dear Committee Member,</p>"
            f"<p>Candidates have been shortlisted for internal selection:</p>"
            f"<ul>"
            f"<li><b>Position:</b> {escape(pos_title)}</li>"
            f"<li><b>Reference:</b> {escape(ref or '')}</li>"
            f"</ul>"
            f"<div style='margin-top: 10px; margin-bottom: 12px;'>"
            f"<a href='{sel_url}' target='_blank' style='display: inline-block; padding: 8px 16px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
            f"👉 Open Selection Record to Review &amp; Approve"
            f"</a>"
            f"</div>"
            f"<p>Kindly review and approve.</p>"
        )
        channel.message_post(body=message, message_type='comment', subtype_xmlid='mail.mt_comment')

    def evaluate(self):
        if self.state not in ('notify', 'evaluate', 'approved'):
            raise UserError(_("Sequence Error: You must notify approvers ('Notify Approvers') before approving the selection."))
        selected_cands = self.new_int_rec_sel.filtered(lambda c: c.selection_type in ('selected', 'Selected'))
        if not selected_cands:
            raise UserError(_("Cannot approve selection because no candidates passed the examination and interview assessments."))
        n = 0
        usr_name = self.env.user.name
        for val in self.recr_selected_team_id:
            if val.status == "unavailable":
                if val.alternate_committee_member and val.alternate_committee_member.name == usr_name:
                    n += 1
                    val.approve = True
                    break
            else:
                if val.employee_name and val.employee_name.name == usr_name:
                    n += 1
                    val.approve = True
                    break
        if n == 0 and self.recr_selected_team_id:
            if self.env.user.has_group('hr.group_hr_manager'):
                for val in self.recr_selected_team_id:
                    val.approve = True
            else:
                raise ValidationError(_("Sorry!! You are not assigned as an evaluator for this selection."))
        self.status = "evaluate"
        self.state = "evaluate"
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Approved'),
                'message': _('Internal selection process has been successfully approved!'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def _format_date_time_parts(self, dt):
        if not dt:
            return ('TBD', 'TBD')
        try:
            if isinstance(dt, str):
                dt = fields.Datetime.to_datetime(dt)
            return (dt.strftime('%b %d, %Y'), dt.strftime('%I:%M %p'))
        except Exception:
            return (str(dt), '')

    def mail_channel_msgs_exam(self, rec_id, emp, position, date, location, work_unit=None):
        channel = self.env['discuss.channel'].with_context(
            mail_post_autofollow=False, mail_create_nosubscribe=True, mail_notrack=True, tracking_disable=True
        )._get_or_create_chat(partners_to=[rec_id])
        pos_title = position or self._get_position_title()
        unit_str = work_unit or self._get_hiring_work_units()
        date_part, time_part = self._format_date_time_parts(date)
        loc_str = location or 'Main Branch'
        message = (
            f"Dear {emp},\n\n"
            f"You have been selected for written exam assessment for the position of {pos_title} for {unit_str} work unit. "
            f"Your exam is scheduled for {date_part} at {time_part} at {loc_str}. "
            f"Please confirm your attendance through the ERP portal.\n\n"
            f"Best of luck!"
        )
        channel.message_post(body=message, message_type='comment', subtype_xmlid='mail.mt_comment')

    def mail_channel_msgs_interview(self, rec_id, emp, position, date, location, work_unit=None):
        channel = self.env['discuss.channel'].with_context(
            mail_post_autofollow=False, mail_create_nosubscribe=True, mail_notrack=True, tracking_disable=True
        )._get_or_create_chat(partners_to=[rec_id])
        pos_title = position or self._get_position_title()
        unit_str = work_unit or self._get_hiring_work_units()
        date_part, time_part = self._format_date_time_parts(date)
        loc_str = location or 'Head Office'
        message = (
            f"Dear {emp},\n\n"
            f"You have been selected for an interview assessment for the position of {pos_title} for {unit_str} work unit. "
            f"Your interview is scheduled for {date_part} at {time_part} at {loc_str}.\n\n"
            f"Best of luck!"
        )
        channel.message_post(body=message, message_type='comment', subtype_xmlid='mail.mt_comment')

    def notify_written_exam(self):
        if not self.new_int_rec_sel:
            raise UserError(_("No candidates found in the shortlisted selection list. Please shortlist candidates first."))
        registered_cands = self.new_int_rec_sel.filtered(lambda c: c.emp_name and c.select_flag and c.selection_type != 'rejected')
        if not registered_cands:
            raise UserError(_("No registered/eligible candidates found to notify for the written exam. Please shortlist active candidates first."))
        vac = False
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)

        if not self.written_exam_date:
            if vac and vac.exists() and vac.written_exam_date:
                self.written_exam_date = vac.written_exam_date
                if not self.exam_location and vac.exam_location:
                    self.exam_location = vac.exam_location
        if not self.written_exam_date or not self.exam_location:
            raise UserError(_('Please specify both the Written Exam Date and Exam Location before sending notifications.'))
        now = fields.Datetime.now()
        if self.written_exam_date <= now:
            raise UserError(_("Written Exam Date cannot be in the past. It must be greater than current date and time."))
        if vac and vac.exists() and vac.last_date_to_apply:
            local_exam_date = fields.Datetime.context_timestamp(self, self.written_exam_date).date()
            if local_exam_date <= vac.last_date_to_apply:
                raise UserError(_("Written Exam Date must be greater than Last Date To Apply (%s).") % vac.last_date_to_apply.strftime('%Y-%m-%d'))
        count = 0
        position_name = self.job_position.name if self.job_position else ''
        location_name = self.exam_location or 'Main Branch'
        unit_name = self._get_hiring_work_units()

        notified_cand_recs = self.env['new.internal.recruitment.selected.candidates']
        for val in registered_cands:
            partner = self._get_partner_for_employee(val.emp_name)
            if partner:
                _logger.info("[notify_written_exam] Sending written exam notification to %s (Partner ID=%s)", val.emp_name.name, partner.id)
                self.mail_channel_msgs_exam(partner.id, val.emp_name.name, position_name, self.written_exam_date, location_name, work_unit=unit_name)
                notified_cand_recs |= val
                count += 1
            else:
                _logger.warning("[notify_written_exam] Could not locate res.partner for employee: %s (ID=%s)", val.emp_name.name, val.emp_name.id)
        if notified_cand_recs:
            notified_cand_recs.with_context(tracking_disable=True).write({'exam_notified': 'Yes', 'select_flag': True})

        try:
            with self.env.cr.savepoint():
                self.env.cr.execute('SELECT internal_hr_applicant(%s)', (self.id,))
                self.env.cr.execute('SELECT employee_notify_written_exam(%s)', (self.id,))
                self.env.cr.execute('SELECT populate_exam_evaluation_sheet(%s)', (self.id,))
        except Exception as e:
            _logger.warning("Stored procedures for written exam failed: %s", e)

        self.exam_scheduled = 'Yes'
        if vac and vac.exists():
            vac.sudo().write({'exam_scheduled': 'Yes', 'exam_notified': True})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Exam Notification Sent'),
                'message': _('Written Exam notifications dispatched to %s internal candidate(s).') % count,
                'type': 'success' if count > 0 else 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_select_all_candidates(self):
        """ Select all candidate records at once """
        for rec in self:
            if rec.new_int_rec_sel:
                rec.new_int_rec_sel.write({'select_flag': True})

    def action_deselect_all_candidates(self):
        """ Deselect all candidate records at once """
        for rec in self:
            if rec.new_int_rec_sel:
                rec.new_int_rec_sel.write({'select_flag': False})

    def fetch_exam_score(self):
        if self.exam_scheduled != 'Yes':
            raise UserError(_("Sequence Error: You must notify candidates for the Written Exam ('Notify Written Exam') before fetching exam scores."))
        
        # 1. Fetch written exam scores from Assessment Module (exam.candidate.attempt)
        attempt_model = self.env['exam.candidate.attempt']
        vac_id = self.vacancy_id
        vac_ref = self.vacancy_reference
        job_id = self.job_position.id if self.job_position else False
        fetched_count = 0

        for cand in self.new_int_rec_sel:
            if not cand.emp_name:
                continue

            emp = cand.emp_name
            # Domain to match written exam attempt in assessment system
            domain = [('employee_id', '=', emp.id)]
            if vac_id:
                domain.append('|')
                domain.append(('session_id.vacancy_id', '=', vac_id))
                domain.append(('session_id.vacancy_id.reference', '=', vac_ref or ''))
            elif job_id:
                domain.append(('session_id.job_id', '=', job_id))

            attempt = attempt_model.search(domain, order='id desc', limit=1)
            if not attempt and job_id:
                attempt = attempt_model.search([('employee_id', '=', emp.id), ('session_id.job_id', '=', job_id)], order='id desc', limit=1)
            if not attempt:
                attempt = attempt_model.search([('employee_id', '=', emp.id)], order='id desc', limit=1)

            if attempt:
                cand.written_exam_score = attempt.score_percentage
                if getattr(attempt, 'target_work_unit_id', False):
                    cand.assigned_work_unit_id = attempt.target_work_unit_id
                fetched_count += 1

        # 2. Legacy SQL procedure fallback (only if function exists in Postgres DB)
        try:
            self.env.cr.execute("SELECT 1 FROM pg_proc WHERE proname = 'employee_exam_score'")
            if self.env.cr.fetchone():
                with self.env.cr.savepoint():
                    self.env.cr.execute('SELECT employee_exam_score(%s)', (self.id,))
        except Exception as e:
            _logger.warning("Stored procedure employee_exam_score error: %s", e)

        if not self.new_int_rec_sel:
            raise UserError(_("No candidates found in the shortlisted selection list. Please shortlist candidates first."))

        # Check if any candidate actually took the exam / has a score
        has_any_score = any(cand.written_exam_score and cand.written_exam_score > 0 for cand in self.new_int_rec_sel)
        if fetched_count == 0 and not has_any_score:
            raise UserError(_("No exam scores found. None of the shortlisted candidates have completed their written exam assessment yet."))

        # 3. Evaluate 50% written exam threshold for candidate selection
        for cand in self.new_int_rec_sel:
            score = cand.written_exam_score or 0.0
            if score < 50.0:
                cand.select_flag = False
                cand.selection_type = 'rejected'
                cand.remarks = _("Disqualified: Written Exam score (%.2f%%) is below 50%% threshold.") % score

        self.exam_scores_fetched = True
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Exam Scores Fetched'),
                'message': _('Written Exam scores fetched successfully for %d candidate(s) from Written Assessment Module.') % (fetched_count or len([c for c in self.new_int_rec_sel if c.written_exam_score])),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def _get_position_title(self):
        self.ensure_one()
        if self.job_position and self.job_position.name:
            return self.job_position.name
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
            if vac.exists() and vac.job_position and vac.job_position.name:
                return vac.job_position.name
        if self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
            if vac and vac.job_position and vac.job_position.name:
                return vac.job_position.name
        return _("N/A")

    def _get_hiring_work_units(self):
        self.ensure_one()
        vac = False
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)

        if vac and vac.exists():
            if vac.hiring_details:
                units = [hd.work_unit.name for hd in vac.hiring_details if hd.work_unit and hd.work_unit.name]
                if units:
                    return ", ".join(dict.fromkeys(units))
            if vac.operating_unit_id and vac.operating_unit_id.name:
                return vac.operating_unit_id.name

        if self.job_location:
            return self.job_location
        return _("Head Office")

    def notify_interview_panel(self):
        if not self.new_int_rec_panel or not self.new_int_rec_panel.filtered(lambda p: p.emp_name):
            raise UserError(_("Please add at least one panel member in the Panel Members tab before notifying the panel."))
        
        # Validate that at least one candidate passed the written exam (>= 50%)
        if self.new_int_rec_sel:
            passing_cands = self.new_int_rec_sel.filtered(lambda c: (c.written_exam_score or 0.0) >= 50.0 and c.selection_type != 'rejected')
            if not passing_cands:
                raise UserError(_("No candidates have passed the written examination (minimum 50% score required). Cannot proceed to notify the interview panel."))

        vac = False
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)

        if not self.interview_date:
            if vac and vac.exists() and vac.interview_date:
                self.interview_date = vac.interview_date
                if not self.interview_location and vac.interview_location:
                    self.interview_location = vac.interview_location
        if not self.interview_date or not self.interview_location:
            raise UserError(_('Please specify both the Interview Date and Interview Location before notifying the panel.'))
        pos_title = self._get_position_title()
        work_unit_str = self._get_hiring_work_units()
        for val in self.new_int_rec_panel:
            if val.emp_name:
                val.write({'response_status': 'pending'})
                usr = self._get_partner_for_employee(val.emp_name)
                if usr:
                    self.mail_channel_msgs_panel(usr.id, val.emp_name.name, pos_title, self.interview_date, self.interview_location, work_unit=work_unit_str)
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute('SELECT notify_panel_internal_interview(%s)', (self.id,))
        except Exception as e:
            _logger.warning("Stored procedure notify_panel_internal_interview failed: %s", e)
        self.panel_notified = True
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Panel Notified'),
                'message': _('Interview Panel members have been notified.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_notify_panel_members(self):
        """Alias for notify_interview_panel to ensure consistent proxy delegation."""
        return self.notify_interview_panel()

    def action_open_reschedule_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reschedule Interview & Reassign Panel'),
            'res_model': 'reschedule.interview.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_internal_selected_id': self.id,
                'default_new_interview_date': self.interview_date or fields.Date.today(),
                'default_new_interview_location': self.interview_location or '',
            }
        }

    def action_open_supervisor_evaluation_wizard(self):
        """Opens supervisor evaluation wizard for candidates in this selection process using the Transfer Request style form."""
        self.ensure_one()
        cands = self.new_int_rec_sel.filtered(lambda c: c.emp_name)
        if not cands:
            raise UserError(_("No candidates found to evaluate."))

        # Filter candidates by current user's direct subordinates if user is not HR manager
        is_hr = self.env.user.has_group('custom_recruitment.group_recruitment_officer') or self.env.user.has_group('custom_recruitment.group_recruitment_manager') or self.env.user.has_group('base.group_system')
        if not is_hr:
            user_emp = self.env.user.employee_id or self.env['hr.employee'].search([('user_id', '=', self.env.uid)], limit=1)
            subordinates = cands.filtered(lambda c: (c.emp_name.parent_id and c.emp_name.parent_id.id == user_emp.id) or (c.emp_name.coach_id and c.emp_name.coach_id.id == user_emp.id))
            if subordinates:
                cands = subordinates

        vac = False
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)

        first_cand = cands[0]
        emp = first_cand.emp_name
        sup = emp.coach_id or emp.parent_id if emp else False
        prev_exp = first_cand.previous_experience or ((first_cand.banking_experience or 0.0) + (first_cand.non_banking_experience or 0.0))
        tot_exp = (first_cand.service_in_company or 0.0) + (prev_exp or 0.0)
        app_date = first_cand.application_date or (first_cand._find_application_date() if hasattr(first_cand, '_find_application_date') else False)

        return {
            'type': 'ir.actions.act_window',
            'name': _('Provide Supervisor Recommendation Score'),
            'res_model': 'supervisor.recommendation.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_vacancy_id': vac.id if vac and vac.exists() else False,
                'default_selected_recruitment_id': self.id,
                'default_candidate_ids': [(6, 0, cands.ids)],
                'default_candidate_id': first_cand.id,
                'default_employee_id': emp.id if emp else False,
                'default_current_position': first_cand.emp_position or (emp.job_id.name if emp and emp.job_id else ''),
                'default_current_grade': first_cand.emp_grade or (emp.job_grade.grade_name if emp and emp.job_grade else ''),
                'default_current_work_unit': first_cand.current_work_unit or (emp.default_operating_unit_id.name if emp and emp.default_operating_unit_id else ''),
                'default_current_department': first_cand.current_department or (emp.department_id.name if emp and emp.department_id else ''),
                'default_service_in_current_position': first_cand.service_in_current_position or 0.0,
                'default_service_in_current_location': first_cand.service_in_current_location or 0.0,
                'default_service_in_company': first_cand.service_in_company or 0.0,
                'default_total_experience': tot_exp,
                'default_pms_score': first_cand.pms_score or 0.0,
                'default_job_position': vac.job_position.name if vac and vac.job_position else (self.job_position.name if self.job_position else ''),
                'default_requested_operating_unit': vac.operating_unit_id.name if vac and vac.operating_unit_id else '',
                'default_vacancy_reference': vac.reference if vac else (self.vacancy_reference or ''),
                'default_application_date': app_date,
                'default_supervisor_id': sup.id if sup else (self.env.user.employee_id.id if self.env.user.employee_id else False),
                'default_recommendation_score': first_cand.supervisor_recommendation_score or 0.0,
                'default_recommendation_remarks': first_cand.supervisor_remarks or '',
            }
        }

    def action_request_supervisor_recommendation(self):
        """Request supervisor recommendation for eligible transfer/lateral candidates."""
        self.ensure_one()
        vac = False
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
        if vac and vac.exists():
            return vac.action_request_supervisor_recommendation()

        cands = self.new_int_rec_sel.filtered(lambda c: c.emp_name) if hasattr(self, 'new_int_rec_sel') else []
        if not cands:
            raise UserError(_("No eligible candidates found to request supervisor recommendation."))

        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url') or ''
        pos_title = self.job_position.name if self.job_position else _('Job Position')
        ref_str = self.vacancy_reference or _('TBD')

        supervisor_cands = {}
        for cand in cands:
            emp = cand.emp_name.sudo() if cand.emp_name else False
            sup = (emp.parent_id or emp.coach_id) if emp else False
            sup_sudo = sup.sudo() if sup else False
            if sup_sudo and sup_sudo.user_id and sup_sudo.user_id.partner_id:
                supervisor_cands.setdefault(sup_sudo, []).append(cand)

        if not supervisor_cands:
            raise UserError(_("None of the eligible candidates have a direct supervisor/coach linked to an active user account."))

        todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        notified_supervisors = []
        eval_url = f"{base_url.rstrip('/')}/recruitment/supervisor_evaluation/{vac.id if vac else self.id}"

        for sup, sup_c_list in supervisor_cands.items():
            partner_id = sup.sudo().user_id.partner_id.id
            channel = self.env['discuss.channel'].sudo()._get_or_create_chat(partners_to=[partner_id])
            c_names = ", ".join(c.emp_name.name for c in sup_c_list)

            if len(sup_c_list) > 1:
                cand_links_html = "".join([
                    f"<div style='margin-bottom: 6px;'>"
                    f"• <b>{escape(c.emp_name.name)}:</b> "
                    f"<a href='{eval_url}?candidate_id={c.id}' target='_blank' style='display: inline-block; padding: 4px 10px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-size: 12px; margin-left: 6px;'>"
                    f"👉 Evaluate {escape(c.emp_name.name)}"
                    f"</a>"
                    f"</div>"
                    for c in sup_c_list
                ])
                action_block = (
                    f"<div style='margin-top: 10px; margin-bottom: 12px;'>"
                    f"{cand_links_html}"
                    f"<div style='margin-top: 10px;'>"
                    f"<a href='{eval_url}' target='_blank' style='display: inline-block; padding: 9px 18px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
                    f"👉 Open Supervisor Evaluation ({len(sup_c_list)} Subordinates)"
                    f"</a>"
                    f"</div>"
                    f"</div>"
                )
            else:
                first_c = sup_c_list[0]
                single_eval_url = f"{eval_url}?candidate_id={first_c.id}"
                action_block = (
                    f"<div style='margin-top: 12px; margin-bottom: 14px;'>"
                    f"<a href='{single_eval_url}' target='_blank' style='display: inline-block; padding: 9px 18px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
                    f"👉 Open Supervisor Evaluation"
                    f"</a>"
                    f"</div>"
                )

            signoff_html = get_sender_signoff_html(self.env, self.env.user)
            msg = Markup(
                f"<p>Dear <b>{escape(sup.name)}</b>,</p>"
                f"<p>Your subordinate(s) <b>{escape(c_names)}</b> have applied for the vacancy: <b>{escape(pos_title)}</b> (Ref: {escape(ref_str)}).</p>"
                f"<p>Kindly evaluate and grant their Supervisor Recommendation Marks (0 - 100%) and evaluation comments in the system before candidate ranking:</p>"
                f"{action_block}"
                f"<p style='margin-top: 14px;'>Best regards,<br/>{signoff_html}</p>"
            )
            channel.message_post(body=msg, message_type='comment', subtype_xmlid='mail.mt_comment')

            if sup.user_id:
                try:
                    existing_act = self.env['mail.activity'].sudo().search([
                        ('res_model', '=', 'new.internal.recruitment.selected'),
                        ('res_id', '=', self.id),
                        ('user_id', '=', sup.user_id.id),
                        ('summary', 'ilike', 'Supervisor Recommendation'),
                    ], limit=1)
                    if not existing_act:
                        self.activity_schedule(
                            activity_type_id=todo_type.id if todo_type else False,
                            summary=_('Supervisor Recommendation: %s (%s)') % (pos_title, c_names),
                            note=Markup(_("<p>Please evaluate recommendation marks for: <b>%s</b></p><p><a href='%s'>Click here to evaluate</a></p>") % (c_names, eval_url)),
                            user_id=sup.user_id.id
                        )
                except Exception:
                    pass

            if sup.name not in notified_supervisors:
                notified_supervisors.append(sup.name)

        self.supervisor_rec_requested = True
        msg_body = _("Supervisor recommendation requested for %d candidate(s). Notified Supervisors: %s") % (
            len(cands), ", ".join(notified_supervisors)
        )
        try:
            self.message_post(body=msg_body)
        except Exception:
            pass

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Supervisor Evaluation Links Sent'),
                'message': _('Supervisor evaluation notification links sent successfully to: %s') % (
                    ", ".join(notified_supervisors)
                ),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def _format_datetime_friendly(self, dt):
        if not dt:
            return 'TBD'
        try:
            if isinstance(dt, str):
                dt = fields.Datetime.to_datetime(dt)
            return dt.strftime("%b %d, %Y %I:%M %p")
        except Exception:
            return str(dt)

    def mail_channel_msgs_panel(self, rec_id, emp, position, date, loc, work_unit=None):
        channel = self.env['discuss.channel'].with_context(
            mail_post_autofollow=False, mail_create_nosubscribe=True, mail_notrack=True, tracking_disable=True
        )._get_or_create_chat(partners_to=[rec_id])
        pos_title = position or self._get_position_title()
        unit_str = work_unit or self._get_hiring_work_units()
        date_str = self._format_datetime_friendly(date)
        loc_str = loc or 'Head Office'
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        panel_url = f"{base_url.rstrip('/')}/odoo/action-2256" if base_url else "/odoo/action-2256"
        message = Markup(
            f"<p>Dear <b>{escape(emp)}</b>,</p>"
            f"<p>You are selected as an <b>Interview Panel Member</b> for:</p>"
            f"<ul>"
            f"<li><b>Position:</b> {escape(pos_title)}</li>"
            f"<li><b>Work Unit:</b> {escape(unit_str)}</li>"
            f"<li><b>Date:</b> {escape(date_str)}</li>"
            f"<li><b>Location:</b> {escape(loc_str)}</li>"
            f"</ul>"
            f"<div style='margin-top: 10px; margin-bottom: 12px;'>"
            f"<a href='{panel_url}' target='_blank' style='display: inline-block; padding: 8px 16px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
            f"👉 Open Panel Interview Dashboard"
            f"</a>"
            f"</div>"
            f"<p>Please navigate to Assessment System Management Module -&gt; Competency Based System -&gt; Panel Interview Invitation to view assigned candidates.</p>"
        )
        channel.message_post(body=message, message_type='comment', subtype_xmlid='mail.mt_comment')

    def notify_exam_panel(self):
        if not self.new_int_rec_panel or not self.new_int_rec_panel.filtered(lambda p: p.emp_name):
            raise UserError(_("Please add at least one panel member in the Panel Members tab before notifying the panel."))
        if not self.written_exam_date:
            raise UserError(_('Please specify the Written Exam Date.'))
        pos_title = self._get_position_title()
        work_unit_str = self._get_hiring_work_units()
        for val in self.new_int_rec_panel:
            if val.emp_name:
                usr = self._get_partner_for_employee(val.emp_name)
                if usr:
                    self.mail_channel_msgs_exam_panel(usr.id, val.emp_name.name, pos_title, self.written_exam_date, self.exam_location or 'Main Office', work_unit=work_unit_str)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Exam Panel Notified'),
                'message': _('Exam Panel members have been notified.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def mail_channel_msgs_exam_panel(self, rec_id, emp, position, date, loc, work_unit=None):
        channel = self.env['discuss.channel'].with_context(
            mail_post_autofollow=False, mail_create_nosubscribe=True, mail_notrack=True, tracking_disable=True
        )._get_or_create_chat(partners_to=[rec_id])
        pos_title = position or self._get_position_title()
        unit_str = work_unit or self._get_hiring_work_units()
        date_str = self._format_datetime_friendly(date)
        loc_str = loc or 'Main Office'
        message = (
            f"Dear {emp},\n\n"
            f"You are selected as an Exam Panel Member for:\n\n"
            f"• Position: {pos_title}\n"
            f"• Work Unit: {unit_str}\n"
            f"• Date: {date_str}\n"
            f"• Location: {loc_str}"
        )
        channel.message_post(body=message, message_type='comment', subtype_xmlid='mail.mt_comment')

    def notify_interview(self):
        if not self.exam_scores_fetched:
            raise UserError(_("Sequence Error: You must fetch written exam scores ('Fetch Exam Score') before sending interview invitations to candidates."))
        if not self.panel_notified:
            raise UserError(_("Sequence Error: You must notify the Interview Panel ('Notify Interview Panel') before sending interview invitations to candidates."))

        active_panels = self.new_int_rec_panel.filtered(lambda p: p.active and p.emp_name) if hasattr(self, 'new_int_rec_panel') else False
        if not active_panels:
            raise UserError(_("Please assign panel members under the 'Panel Members' tab before notifying candidates for interview."))
        unaccepted_panels = active_panels.filtered(lambda p: not (getattr(p, 'accepted', False) or getattr(p, 'response_status', False) == 'accepted'))
        if unaccepted_panels:
            pending_names = "\n• " + "\n• ".join([p.emp_name.name for p in unaccepted_panels if p.emp_name])
            raise UserError(_(
                "All assigned interview panel members must accept the interview date before you can notify candidates.\n\n"
                "The following panel member(s) have not accepted yet:%s\n\n"
                "Please ensure all panel members accept the interview invitation before proceeding."
            ) % pending_names)
        vac = False
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)

        if not self.interview_date:
            if vac and vac.exists() and vac.interview_date:
                self.interview_date = vac.interview_date
                if not self.interview_location and vac.interview_location:
                    self.interview_location = vac.interview_location
        if not self.interview_date or not self.interview_location:
            raise UserError(_('Please specify both the Interview Date and Interview Location before sending candidate invitations.'))
        now = fields.Datetime.now()
        if self.interview_date <= now:
            raise UserError(_("Interview Date cannot be in the past. It must be greater than current date and time."))
        if vac and vac.exists() and vac.last_date_to_apply:
            local_inter_date = fields.Datetime.context_timestamp(self, self.interview_date).date()
            if local_inter_date <= vac.last_date_to_apply:
                raise UserError(_("Interview Date must be greater than Last Date To Apply (%s).") % vac.last_date_to_apply.strftime('%Y-%m-%d'))
        if self.written_exam_date and self.interview_date < self.written_exam_date:
            raise UserError(_("Interview Date cannot be earlier than Written Exam Date."))

        passing_cands = self.new_int_rec_sel.filtered(lambda c: (c.written_exam_score or 0.0) >= 50.0 and c.selection_type != 'rejected')
        if not passing_cands:
            raise UserError(_("No candidates have passed the written examination (minimum 50% score required). Cannot proceed with interview notification."))
        notified_interview_cands = self.env['new.internal.recruitment.selected.candidates']
        for val in self.new_int_rec_sel:
            score = val.written_exam_score or 0.0
            if score < 50.0:
                val.select_flag = False
                val.selection_type = 'rejected'
                val.remarks = _("Disqualified: Written Exam score (%.2f%%) is below 50%% threshold.") % score
            else:
                if val.emp_name and val.selection_type != 'rejected':
                    usr = self._get_partner_for_employee(val.emp_name)
                    if usr:
                        self.mail_channel_msgs_interview(
                            usr.id, val.emp_name.name, self.job_position.name if self.job_position else '',
                            self.interview_date, self.interview_location,
                            work_unit=self._get_hiring_work_units()
                        )
                        notified_interview_cands |= val
        if notified_interview_cands:
            notified_interview_cands.with_context(tracking_disable=True).write({'interview_notified': 'Yes'})
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute('SELECT update_interview_panel_acceptance(%s)', (self.id,))
                self.env.cr.execute('SELECT internal_hr_applicant(%s)', (self.id,))
                self.env.cr.execute('SELECT employee_notify_interview(%s)', (self.id,))
                self.env.cr.execute('SELECT populate_interview_evaluation_sheet(%s)', (self.id,))
        except Exception as e:
            _logger.warning("Stored procedures for interview failed: %s", e)
        self.interview_scheduled = 'Yes'
        vac = False
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
        if vac and vac.exists():
            vac.sudo().write({'interview_scheduled': 'Yes'})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Interview Notifications Sent'),
                'message': _('Interview notifications dispatched to candidates.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def fetch_interview_score(self):
        FinalResult = self.env["interview.final.result"]
        CBISCand = self.env["cbis.interview.candidate"]
        CandScore = self.env["recruitment.candidate.score"]

        for rec in self:
            rec.interview_scheduled = 'Yes'
            vac_obj = rec.vacancy_id
            vac_id_int = vac_obj.id if hasattr(vac_obj, 'id') and not isinstance(vac_obj, int) else (vac_obj if isinstance(vac_obj, int) else False)
            vac_ref = rec.vacancy_reference
            pms_w, exam_w, int_w = rec._get_internal_weights()

            # Eligible candidates for interview (not disqualified at exam stage)
            cands_to_evaluate = rec.new_int_rec_sel.filtered(lambda c: c.selection_type != 'rejected' or (c.written_exam_score or 0.0) >= 50.0)
            if not cands_to_evaluate:
                cands_to_evaluate = rec.new_int_rec_sel

            if not cands_to_evaluate:
                raise UserError(_("No candidates found in the selection list. Please shortlist candidates first."))

            cand_eval_info = []

            for cand in cands_to_evaluate:
                emp = cand.emp_name if hasattr(cand, 'emp_name') and cand.emp_name else False
                emp_id_int = emp.id if emp and hasattr(emp, 'id') and not isinstance(emp, int) else (emp if isinstance(emp, int) else False)

                raw_name = False
                if emp:
                    raw_name = emp.name if hasattr(emp, 'name') and emp.name else str(emp)
                elif hasattr(cand, 'display_name') and cand.display_name:
                    raw_name = str(cand.display_name)
                elif hasattr(cand, 'candidate_name') and cand.candidate_name:
                    raw_name = str(cand.candidate_name)

                clean_name = raw_name.split('(')[0].strip() if raw_name else False
                emp_code = getattr(emp, 'barcode', False) or getattr(emp, 'identification_id', False) or (f"EMP-{emp.id:05d}" if emp and hasattr(emp, 'id') else False)

                cbis_res = False

                # 1. Search cbis.interview.candidate by employee_id
                if emp_id_int:
                    cbis_res = CBISCand.search([('employee_id', '=', emp_id_int)], order='average_interview_score desc, submitted_eval_count desc, id desc', limit=1)

                # 2. Search cbis.interview.candidate by candidate_code
                if not cbis_res and emp_code:
                    cbis_res = CBISCand.search([('candidate_code', '=ilike', emp_code)], order='average_interview_score desc, submitted_eval_count desc, id desc', limit=1)

                # 3. Search cbis.interview.candidate by exact candidate_name (=ilike)
                if not cbis_res and clean_name:
                    cbis_res = CBISCand.search([('candidate_name', '=ilike', clean_name)], order='average_interview_score desc, submitted_eval_count desc, id desc', limit=1)

                # 4. Search cbis.interview.candidate by partial candidate_name (ilike)
                if not cbis_res and clean_name:
                    cbis_res = CBISCand.search([('candidate_name', 'ilike', clean_name)], order='average_interview_score desc, submitted_eval_count desc, id desc', limit=1)

                # 5. Search cbis.interview.candidate by first + last name keywords
                if not cbis_res and clean_name:
                    parts = clean_name.split()
                    if len(parts) >= 2:
                        first_last = f"{parts[0]}%{parts[-1]}"
                        cbis_res = CBISCand.search([('candidate_name', '=ilike', first_last)], order='average_interview_score desc, submitted_eval_count desc, id desc', limit=1)

                is_absent = False
                is_evaluated = False
                fetched_score = 0.0

                if cbis_res:
                    if cbis_res.is_absent or cbis_res.state == 'absent':
                        is_absent = True
                        fetched_score = 0.0
                    elif cbis_res.submitted_eval_count > 0 or cbis_res.state in ('evaluated', 'locked') or (cbis_res.average_interview_score and cbis_res.average_interview_score > 0):
                        is_evaluated = True
                        fetched_score = cbis_res.average_interview_score or 0.0
                else:
                    # Fallback to interview.final.result
                    final_res = False
                    if emp_id_int:
                        final_res = FinalResult.search([('employee_id', '=', emp_id_int)], order='id desc', limit=1)
                    if not final_res and clean_name:
                        final_res = FinalResult.search([('candidate_name', '=ilike', clean_name)], order='id desc', limit=1)
                    if not final_res and clean_name:
                        final_res = FinalResult.search([('candidate_name', 'ilike', clean_name)], order='id desc', limit=1)

                    if final_res:
                        score_val = getattr(final_res, 'final_score', 0.0) or getattr(final_res, 'average_score', 0.0) or getattr(final_res, 'interview_score', 0.0) or 0.0
                        if score_val > 0:
                            is_evaluated = True
                            fetched_score = score_val
                    else:
                        # Fallback to recruitment.candidate.score
                        score_rec = False
                        if emp_id_int:
                            score_rec = CandScore.search([('employee_id', '=', emp_id_int)], limit=1)
                        if not score_rec and clean_name:
                            score_rec = CandScore.search([('candidate_name', '=ilike', clean_name)], limit=1)
                        if score_rec:
                            score_val = getattr(score_rec, 'interview_score', 0.0) or 0.0
                            if score_val > 0:
                                is_evaluated = True
                                fetched_score = score_val

                cand_eval_info.append({
                    'cand': cand,
                    'is_absent': is_absent,
                    'is_evaluated': is_evaluated,
                    'fetched_score': fetched_score,
                })

            total_cands = len(cand_eval_info)
            absent_cands = [info for info in cand_eval_info if info['is_absent']]
            evaluated_cands = [info for info in cand_eval_info if info['is_evaluated']]
            pending_cands = [info for info in cand_eval_info if not info['is_absent'] and not info['is_evaluated']]

            # Validation: Detect if all candidates were absent or no evaluations conducted
            if len(absent_cands) == total_cands and total_cands > 0:
                raise UserError(_("All candidates were marked absent for the interview assessment in CBIS. No candidates were present to take the interview examination."))

            if not evaluated_cands:
                if len(absent_cands) > 0:
                    raise UserError(_("No candidates have completed their interview evaluation yet in CBIS (%d candidate(s) marked absent, %d pending).") % (len(absent_cands), len(pending_cands)))
                else:
                    raise UserError(_("Interview evaluations have not been completed yet in CBIS. None of the candidates have submitted interview evaluations."))

            # Apply scores to candidates
            for info in cand_eval_info:
                cand = info['cand']
                pms = cand.pms_score or 0.0
                exam = cand.written_exam_score or 0.0
                fetched_score = info['fetched_score']
                weighted = round((pms * pms_w / 100.0) + (exam * exam_w / 100.0) + (fetched_score * int_w / 100.0), 2)

                if info['is_absent']:
                    cand.write({
                        'interview_score': 0.0,
                        'weighted_score': weighted,
                        'select_flag': False,
                        'selection_type': 'rejected',
                        'remarks': _("Disqualified: Marked absent during interview assessment."),
                    })
                elif info['is_evaluated']:
                    if fetched_score < 50.0:
                        cand.write({
                            'interview_score': fetched_score,
                            'weighted_score': weighted,
                            'select_flag': False,
                            'selection_type': 'rejected',
                            'remarks': _("Disqualified: Interview score (%.2f%%) is below 50%% threshold.") % fetched_score,
                        })
                    else:
                        cand.write({
                            'interview_score': fetched_score,
                            'weighted_score': weighted,
                            'select_flag': True,
                            'selection_type': 'interview',
                            'remarks': _("Interview Completed (Score: %.2f%%)") % fetched_score,
                        })
                else:
                    # Pending candidate without evaluation
                    cand.write({
                        'interview_score': 0.0,
                        'weighted_score': weighted,
                        'select_flag': False,
                        'selection_type': 'rejected',
                        'remarks': _("Disqualified: No interview evaluation submitted in CBIS."),
                    })

            rec.interview_scores_fetched = True

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Interview Scores Fetched'),
                'message': _('Interview scores fetched successfully (%d evaluated, %d absent). Proceed to Compute & Rank Scores.') % (len(evaluated_cands), len(absent_cands)),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def _get_internal_weights(self):
        """
        Fetches PMS, Written Exam, and Interview weight percentages directly from the 
        Assessment module Weight Profiles (assessment.weight.profile).
        """
        self.ensure_one()
        pms_w, exam_w, int_w = (40.0, 30.0, 30.0)

        if "assessment.weight.profile" in self.env:
            role_lvl = "non_managerial"
            vac = self.env["job.vacancy"].browse(self.vacancy_id) if self.vacancy_id else False
            if vac and getattr(vac, "interview_type", False):
                role_lvl = vac.interview_type

            profile = self.env["assessment.weight.profile"].sudo().get_profile_for_candidate("internal", role_lvl)
            if profile and profile.line_ids:
                pms_w, exam_w, int_w = 0.0, 0.0, 0.0
                for line in profile.line_ids:
                    if line.component == "pms":
                        pms_w = line.weight_percentage
                    elif line.component == "exam":
                        exam_w = line.weight_percentage
                    elif line.component == "interview":
                        int_w = line.weight_percentage

        return (pms_w, exam_w, int_w)

    def _compute_scores_on_lines(self):
        """
        Compute weighted_score and rank for all candidate lines using the
        vacancy-configured weights (PMS %, Written %, Interview %) or Transfer Matrix weights.
        Returns list of (cand_line, weighted_score) tuples sorted by score desc.
        """
        vac = False
        if self.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)

        is_lateral_transfer = False
        if self.transfer_eval_mode == 'transfer_matrix_only':
            is_lateral_transfer = True
        elif vac and vac.exists():
            if vac.transfer_eval_mode == 'transfer_matrix_only' or vac.internal_movement_type in ('lateral', 'transfer') or 'LAT' in (vac.reference or '').upper():
                is_lateral_transfer = True

        all_candidates = [
            cand for cand in self.new_int_rec_sel
            if cand.emp_name
        ]

        # Ensure candidate experience and service metrics are computed for all internal & lateral candidates
        today = fields.Date.context_today(self)
        for cand in all_candidates:
            emp = cand.emp_name
            if not cand.application_date:
                cand.application_date = cand._find_application_date()

            # 1. Company Experience (duration in company starting from hire date)
            comp_years = 0.0
            hire_date = False
            if emp:
                hire_date = (
                    getattr(emp, 'service_start_date', False)
                    or getattr(emp, 'service_hire_date', False)
                    or getattr(emp, 'first_contract_date', False)
                    or getattr(emp, 'joining_date', False)
                )
                if hire_date:
                    comp_years = round((today - hire_date).days / 365.25, 2)
                elif getattr(emp, 'months_of_service', False):
                    comp_years = round(emp.months_of_service / 12.0, 2)
            cand.service_in_company = comp_years

            # 2. Previous Experience & Banking vs Non-Banking breakdown
            prev_banking_years = 0.0
            prev_non_banking_years = 0.0
            if emp and hasattr(emp, 'previous_occupation_ids') and emp.previous_occupation_ids:
                for occ in emp.previous_occupation_ids:
                    dur = 0.0
                    if occ.from_date and occ.to_date and occ.to_date > occ.from_date:
                        dur = (occ.to_date - occ.from_date).days / 365.25
                    elif getattr(occ, 'duration_years', False):
                        dur = occ.duration_years

                    is_banking = bool(
                        getattr(occ, 'banking_experience', False)
                        or getattr(occ, 'experience_type', '') == 'banking'
                        or 'bank' in (getattr(occ, 'organization', '') or '').lower()
                    )
                    if is_banking:
                        prev_banking_years += dur
                    else:
                        prev_non_banking_years += dur

            prev_banking_years = round(prev_banking_years, 2)
            prev_non_banking_years = round(prev_non_banking_years, 2)
            prev_years = round(prev_banking_years + prev_non_banking_years, 2)
            cand.banking_experience = round(comp_years + prev_banking_years, 2)
            cand.non_banking_experience = prev_non_banking_years
            cand.previous_experience = prev_years

            # Non-banking multiplier: 100% (1.0) if full_non_banking_credit else 50% (0.5)
            full_credit = getattr(vac, 'full_non_banking_credit', False) if (vac and vac.exists()) else False
            nb_weight = 1.0 if full_credit else 0.5
            if is_lateral_transfer:
                cand.relevant_experience = comp_years
            else:
                tot_exp = round(comp_years + prev_banking_years + (prev_non_banking_years * nb_weight), 2)
                cand.relevant_experience = tot_exp

            # 3. Service in Current Position
            pos_years = 0.0
            pos_date = False
            job_pos_id = emp.job_position.id if emp and emp.job_position else (emp.job_id.id if emp and getattr(emp, 'job_id', False) else False)
            if job_pos_id and 'hr.job.history' in self.env:
                j_hist = self.env['hr.job.history'].sudo().search([
                    ('employee_id', '=', emp.id),
                    '|', ('to_job_id', '=', job_pos_id), ('job_id', '=', job_pos_id),
                ], order='job_history_start_date desc, id desc', limit=1)
                if j_hist and j_hist.job_history_start_date:
                    pos_date = j_hist.job_history_start_date
            if not pos_date:
                pos_date = hire_date if emp else False
            if pos_date:
                pos_years = round((today - pos_date).days / 365.25, 2)
            cand.service_in_current_position = pos_years

            # 4. Service in Current Location (Branch / Operating Unit)
            # Continuous service in current location regardless of position changes or promotions
            loc_date = False
            ou_id = emp.default_operating_unit_id.id if emp and getattr(emp, 'default_operating_unit_id', False) else False
            if ou_id and 'hr.job.history' in self.env:
                jhs = self.env['hr.job.history'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('job_history_start_date', '!=', False),
                ], order='job_history_start_date desc, id desc')
                started_matching = False
                for h in jhs:
                    h_ou = (h.to_operating_unit_id.id if h.to_operating_unit_id else False) or (h.operating_unit_id.id if h.operating_unit_id else False)
                    if h_ou == ou_id:
                        loc_date = h.job_history_start_date
                        started_matching = True
                    elif started_matching:
                        break

            if not loc_date:
                loc_date = pos_date or (hire_date if emp else False)
            cand.service_in_current_location = round((today - loc_date).days / 365.25, 2) if loc_date else 0.0

            # Ensure PMS Score is populated
            if (not cand.pms_score or cand.pms_score <= 0.0) and emp:
                ver = self.env['hr.version'].search([('employee_id', '=', emp.id)], order='id desc', limit=1)
                if ver and ver.pms_score:
                    cand.pms_score = ver.pms_score
                elif getattr(emp, 'contract_id', False) and getattr(emp.contract_id, 'pms_score', False):
                    cand.pms_score = emp.contract_id.pms_score

        scored = []
        if is_lateral_transfer:
            w_pms = self.pms_weight or 0.0
            w_app = self.app_date_weight or 0.0
            w_exp = self.experience_weight or 0.0
            w_loc = self.location_weight or 0.0
            w_rec = self.recommendation_weight or 0.0
            if (w_pms + w_app + w_exp + w_loc + w_rec) == 0.0:
                w_pms, w_app, w_exp, w_loc, w_rec = 30.0, 20.0, 20.0, 20.0, 10.0

            max_exp = max([cand.service_in_company or cand.relevant_experience or 1.0 for cand in all_candidates] or [1.0]) or 1.0
            max_loc = max([cand.service_in_current_location or 1.0 for cand in all_candidates] or [1.0]) or 1.0

            for cand in all_candidates:
                pms = cand.pms_score or 0.0
                rec_score = cand.supervisor_recommendation_score or 0.0
                exp_val = cand.service_in_company if is_lateral_transfer else (cand.relevant_experience or cand.service_in_company or 0.0)
                exp_score = min(100.0, (exp_val / max_exp * 100.0)) if max_exp else 100.0
                loc_val = cand.service_in_current_location or 0.0
                loc_score = min(100.0, (loc_val / max_loc * 100.0)) if max_loc else 100.0

                # During a transfer vacancy, all registered candidates get 100% for application date regardless of registration day.
                app_score = 100.0

                deduction = cand.written_warning or 0.0
                ws = round(
                    (pms * w_pms / 100.0)
                    + (app_score * w_app / 100.0)
                    + (exp_score * w_exp / 100.0)
                    + (loc_score * w_loc / 100.0)
                    + (rec_score * w_rec / 100.0)
                    - deduction,
                    2
                )
                ws = max(0.0, ws)
                cand.app_date_score = round(app_score, 2)
                cand.experience_score = round(exp_score, 2)
                cand.location_score = round(loc_score, 2)
                cand.weighted_score = ws
                scored.append((cand, ws))
        else:
            pms_w, exam_w, int_w = self._get_internal_weights()
            for cand in all_candidates:
                pms  = cand.pms_score or 0.0
                exam = cand.written_exam_score or 0.0
                intv = cand.interview_score or 0.0
                ws = round((pms * pms_w / 100.0) + (exam * exam_w / 100.0) + (intv * int_w / 100.0), 2)
                cand.weighted_score = ws
                scored.append((cand, ws))

        # Sort: descending score, female priority tie-breaker, PMS tie-breaker
        def sort_key(item):
            c, ws = item
            gender_priority = 0 if (c.emp_gender or '').lower() == 'female' else 1
            return (-ws, gender_priority, -(c.pms_score or 0.0))

        sorted_scored = sorted(scored, key=sort_key)
        for cand, ws in sorted_scored:
            cand.rank = False

        return sorted_scored

    def action_compute_and_rank(self):
        """
        Computes weighted final scores directly on the candidates in new.internal.recruitment.selected,
        ranks them based on score & female priority, and assigns selection decisions:
        - Top N (up to no_of_vacancies) with score >= 50% are set to 'selected'
        - Remaining candidates with score >= 50% are set to 'reserve'
        - Candidates with score < 50% are set to 'rejected' (Disqualified)
        No score transfer to external recruitment scoring model is needed for internal vacancies.
        """
        for rec in self:
            vac = False
            if rec.vacancy_id:
                vac = self.env['job.vacancy'].browse(rec.vacancy_id)
            elif rec.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', rec.vacancy_reference)], limit=1)

            is_lateral_transfer = False
            if rec.transfer_eval_mode == 'transfer_matrix_only':
                is_lateral_transfer = True
            elif vac and vac.exists():
                if vac.transfer_eval_mode == 'transfer_matrix_only' or vac.internal_movement_type in ('lateral', 'transfer') or 'LAT' in (vac.reference or '').upper():
                    is_lateral_transfer = True

            if is_lateral_transfer:
                w_pms = rec.pms_weight or 0.0
                w_app = rec.app_date_weight or 0.0
                w_exp = rec.experience_weight or 0.0
                w_loc = rec.location_weight or 0.0
                w_rec = rec.recommendation_weight or 0.0
                tot = w_pms + w_app + w_exp + w_loc + w_rec
                if tot == 0.0:
                    w_pms, w_app, w_exp, w_loc, w_rec = 30.0, 20.0, 20.0, 20.0, 10.0
                    tot = 100.0
                elif abs(tot - 100.0) > 0.01:
                    raise UserError(_(
                        "Transfer Evaluation weights must sum to 100%%.\n"
                        "Currently: PMS %(pms)s%% + App Date %(app)s%% + Experience %(exp)s%% + Location %(loc)s%% + Recommendation %(rec)s%% = %(total)s%%\n"
                        "Please correct the weights before computing scores."
                    ) % {'pms': w_pms, 'app': w_app, 'exp': w_exp, 'loc': w_loc, 'rec': w_rec, 'total': tot})

                # Enforce supervisor recommendation requirement before ranking
                cands = rec.new_int_rec_sel.filtered(lambda c: c.emp_name)
                has_supervisor_scores = any(c.supervisor_recommendation_score and c.supervisor_recommendation_score > 0 for c in cands)
                is_req = getattr(rec, 'supervisor_rec_requested', False) or (vac and getattr(vac, 'supervisor_rec_requested', False))
                if not is_req and not has_supervisor_scores:
                    raise UserError(_(
                        "Cannot compute candidate ranks yet!\n\n"
                        "For lateral transfer vacancies, Supervisor Recommendation marks (10%% weight) must be requested before computing final ranks.\n"
                        "Please click 'Request Supervisor Recommendation' in the header to dispatch evaluation notifications to candidate managers, or enter marks via '⭐ Rate' in Selected Employees."
                    ))
            else:
                pms_w, exam_w, int_w = rec._get_internal_weights()
                total_weight = pms_w + exam_w + int_w
                if abs(total_weight - 100.0) > 0.01:
                    raise UserError(_(
                        "Assessment weights must sum to 100%%.\n"
                        "Currently: PMS %(pms)s%% + Written %(exam)s%% + Interview %(intv)s%% = %(total)s%%\n"
                        "Please correct the weights before computing scores."
                    ) % {'pms': pms_w, 'exam': exam_w, 'intv': int_w, 'total': total_weight})

            # Sort and compute scores on active candidate lines
            results = rec._compute_scores_on_lines()
            rec.scores_computed = True

            # Determine number of vacancies
            vac_slots = rec.no_of_vacancies or 1
            if vac and vac.no_of_vacancies > 0:
                vac_slots = vac.no_of_vacancies

            selected_count = 0
            reserve_count = 0
            disqualified_count = 0

            # Rank and assign selection_type & rank strictly for passed candidates:
            # Both Written Exam (>= 50%) and Interview Exam (>= 50%) must meet the passing floor.
            passed_cands = []
            has_exam = not is_lateral_transfer and ((rec.written_weight or 0.0) > 0.0 or getattr(rec, 'exam_scores_fetched', False))
            has_interview = (rec.interview_weight or 0.0) > 0.0 or getattr(rec, 'interview_scores_fetched', False)

            for cand, score in results:
                is_disq = getattr(cand, 'is_disqualified', False)
                written_score = cand.written_exam_score or 0.0
                interview_score = cand.interview_score or 0.0

                if is_disq:
                    cand.rank = False
                    cand.selection_type = 'rejected'
                    cand.select_flag = False
                    disqualified_count += 1
                    cand.remarks = cand.remarks or _("Disqualified")
                elif has_exam and cand.written_exam_score is not False and written_score < 50.0:
                    cand.rank = False
                    cand.selection_type = 'rejected'
                    cand.select_flag = False
                    disqualified_count += 1
                    cand.remarks = _("Disqualified: Written exam score (%.2f%%) is below 50%% passing mark.") % written_score
                elif has_interview and cand.interview_score is not False and interview_score < 50.0:
                    cand.rank = False
                    cand.selection_type = 'rejected'
                    cand.select_flag = False
                    disqualified_count += 1
                    cand.remarks = _("Disqualified: Interview score (%.2f%%) is below 50%% passing mark.") % interview_score
                elif score < 50.0:
                    cand.rank = False
                    cand.selection_type = 'rejected'
                    cand.select_flag = False
                    disqualified_count += 1
                    cand.remarks = _("Disqualified: Weighted score (%.2f%%) is below 50%% threshold.") % score
                else:
                    passed_cands.append((cand, score))

            # Build hiring work unit quotas from vac.hiring_details
            unit_quotas = {}
            if vac and vac.exists() and vac.hiring_details:
                for hd in vac.hiring_details:
                    if hd.work_unit:
                        unit_quotas[hd.work_unit.id] = hd.number_of_openings or 1
            elif vac and vac.exists() and vac.operating_unit_id:
                unit_quotas[vac.operating_unit_id.id] = vac_slots

            # Ensure all passed candidates have their assigned hiring work unit resolved
            for cand, score in passed_cands:
                if not cand.assigned_work_unit_id:
                    cand._compute_assigned_work_unit_id()

            # Group candidates by their chosen hiring work unit
            unit_groups = {}
            for cand, score in passed_cands:
                ou_id = cand.assigned_work_unit_id.id if cand.assigned_work_unit_id else 0
                unit_groups.setdefault(ou_id, []).append((cand, score))

            if len(unit_groups) > 1 or (unit_quotas and len(unit_quotas) > 1):
                # Work Unit-based Segmented Ranking:
                # Each hiring work unit ranks its own candidates, selecting top N up to that unit's quota
                for ou_id, group in unit_groups.items():
                    quota = unit_quotas.get(ou_id, 1) if ou_id else 1
                    for rank_idx, (cand, score) in enumerate(group):
                        cand.rank = rank_idx + 1
                        if rank_idx < quota:
                            cand.selection_type = 'selected'
                            cand.select_flag = True
                            cand.remarks = _("Selected (Rank %s)") % (rank_idx + 1)
                            selected_count += 1
                        else:
                            cand.selection_type = 'reserve'
                            cand.select_flag = True
                            cand.remarks = _("Reserved (Rank %s)") % (rank_idx + 1)
                            reserve_count += 1
            else:
                for rank_idx, (cand, score) in enumerate(passed_cands):
                    cand.rank = rank_idx + 1
                    if rank_idx < vac_slots:
                        cand.selection_type = 'selected'
                        cand.select_flag = True
                        cand.remarks = _("Selected (Rank %s)") % (rank_idx + 1)
                        selected_count += 1
                    else:
                        cand.selection_type = 'reserve'
                        cand.select_flag = True
                        cand.remarks = _("Reserved (Rank %s)") % (rank_idx + 1)
                        reserve_count += 1

            total = len(results)

            if selected_count == 0:
                raise UserError(_("No candidates have passed the evaluation. All candidates scored below the 50% threshold. Cannot proceed to candidate ranking or committee approval."))

        if is_lateral_transfer:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Transfer Evaluation Scores Computed & Selection Decisions Applied'),
                    'message': _(
                        'Transfer Weights: PMS %(pms)s%% · App Date %(app)s%% · Experience %(exp)s%% · Location %(loc)s%% · Rec %(rec)s%%\n'
                        '%(total)s candidates ranked for %(slots)s transfer vacancy slot(s):\n'
                        '• %(sel)s Selected\n'
                        '• %(res)s Reserved\n'
                        '• %(disq)s Disqualified (<50%%)\n'
                        'You can now proceed to "Notify Approval Committee".'
                    ) % {
                        'pms': w_pms, 'app': w_app, 'exp': w_exp, 'loc': w_loc, 'rec': w_rec,
                        'total': total, 'slots': vac_slots,
                        'sel': selected_count, 'res': reserve_count, 'disq': disqualified_count
                    },
                    'type': 'success',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Final Scores Computed & Selection Decisions Applied'),
                'message': _(
                    'Weights: PMS %(pms)s%% · Written %(exam)s%% · Interview %(intv)s%%\n'
                    '%(total)s candidates ranked for %(slots)s vacancy slot(s):\n'
                    '• %(sel)s Selected\n'
                    '• %(res)s Reserved\n'
                    '• %(disq)s Disqualified (<50%%)\n'
                    'You can now proceed to "Notify Approval Committee".'
                ) % {
                    'pms': pms_w, 'exam': exam_w, 'intv': int_w,
                    'total': total, 'slots': vac_slots,
                    'sel': selected_count, 'res': reserve_count, 'disq': disqualified_count
                },
                'type': 'success',
                'sticky': True,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_generate_minute(self):
        """
        Generates printable Internal Selection Committee Minute report containing
        ONLY candidates who are finally Selected (excluding Reserved & Disqualified).
        Requires all committee members to have digitally signed and approved first.
        """
        self.ensure_one()
        self.env["recruitment.selection.minute"].verify_selection_minute_fully_approved(
            vacancy_id=self.vacancy_id, vacancy_ref=self.vacancy_reference, action_verb=_("generate the Selection Committee Minute report")
        )
        return self.env.ref('custom_recruitment.action_report_internal_recruitment_minute').report_action(self)

    # ==============================================================
    # TRANSFER / LATERAL VACANCY MINUTE HELPER METHODS (ዝውውር Min.docx)
    # ==============================================================
    def is_transfer_or_lateral(self):
        self.ensure_one()
        if self.is_lateral_transfer:
            return True
        ref = (self.vacancy_reference or self.recruitment_reference or '').upper()
        if 'LAT' in ref or 'TRANS' in ref:
            return True
        vac = False
        if self.vacancy_id and isinstance(self.vacancy_id, int):
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif hasattr(self.vacancy_id, 'vacancy_status'):
            vac = self.vacancy_id
        if not vac and self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
        if vac and vac.exists():
            return getattr(vac, 'is_lateral_transfer', False) or (getattr(vac, 'internal_movement_type', False) in ('lateral', 'transfer'))
        return False

    def get_transfer_minute_number_display(self):
        self.ensure_one()
        vac = False
        if self.vacancy_id and isinstance(self.vacancy_id, int):
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
        if vac and vac.exists():
            min_rec = self.env['recruitment.selection.minute'].search([('vacancy_id', '=', vac.id)], order='id desc', limit=1)
            if min_rec and min_rec.name:
                return min_rec.get_transfer_minute_number_display()
        ref = self.recruitment_reference or self.vacancy_reference or ""
        if "/" in ref:
            return ref.split("/")[-1]
        return ref or "001"

    def get_transfer_fiscal_year_display(self):
        self.ensure_one()
        d = fields.Date.context_today(self)
        year = d.year
        if d.month >= 7:
            return f"{year}/{str(year + 1)[-2:]}"
        else:
            return f"{year - 1}/{str(year)[-2:]}"

    def get_transfer_ethiopic_meeting_date(self):
        self.ensure_one()
        d = fields.Date.context_today(self)
        eth_m = ["", "መስከረም", "ጥቅምት", "ህዳር", "ታህሳስ", "ጥር", "የካቲት", "መጋቢት", "ሚያዝያ", "ግንቦት", "ሰኔ", "ሐምሌ", "ነሐሴ", "ጳጉሜ"]
        try:
            year, month, day = d.year, d.month, d.day
            a = (14 - month) // 12
            y = year + 4800 - a
            m = month + 12 * a - 3
            jdn = day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045
            r = (jdn - 1723856) % 1461
            n = (r % 365) + 365 * (r // 1460)
            eth_year = 4 * ((jdn - 1723856) // 1461) + (r // 365) - (r // 1460)
            eth_month = (n // 30) + 1
            eth_day = (n % 30) + 1
            if 1 <= eth_month <= 13:
                return f"{eth_m[eth_month]} {eth_day} ቀን {eth_year} ዓ.ም"
        except Exception:
            pass
        return str(d)

    def get_transfer_meeting_time_display(self):
        return "ከጠዋቱ በ3፡00 ሰዓት"

    def get_transfer_meeting_end_time_display(self):
        return "ከቀኑ በ 6፡00 ሰዓት"

    def get_transfer_job_position_name(self):
        self.ensure_one()
        return self.job_position.name if self.job_position else (self.job_title or "")

    def get_transfer_job_grade_name(self):
        self.ensure_one()
        if self.job_grade:
            return str(self.job_grade)
        if self.job_position and getattr(self.job_position, 'grade', False):
            return getattr(self.job_position.grade, 'grade_name', False) or getattr(self.job_position.grade, 'name', False) or str(self.job_position.grade)
        return "VIII"

    def get_transfer_work_unit_name(self):
        self.ensure_one()
        vac = False
        if self.vacancy_id and isinstance(self.vacancy_id, int):
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
        if vac and vac.exists():
            ous = vac.get_hiring_operating_units() if hasattr(vac, 'get_hiring_operating_units') else False
            if ous:
                ou_names = [ou.name for ou in ous if ou.name]
                if len(ou_names) == 1:
                    return ou_names[0]
                elif len(ou_names) == 2:
                    return f"{ou_names[0]} እና {ou_names[1]}"
                elif len(ou_names) > 2:
                    return ", ".join(ou_names[:-1]) + f" እና {ou_names[-1]}"
            if vac.operating_unit_id:
                return vac.operating_unit_id.name
        if self.workunit_id:
            ou = self.env['operating.unit'].browse(self.workunit_id)
            if ou.exists():
                return ou.name
        return "ዋናው መ/ቤት"

    @staticmethod
    def _format_name_with_gender_am(emp_or_user):
        if not emp_or_user:
            return ""
        emp = False
        if emp_or_user._name == 'hr.employee':
            emp = emp_or_user
        elif emp_or_user._name == 'res.users':
            emp = getattr(emp_or_user, 'employee_id', False) or (emp_or_user.employee_ids[0] if getattr(emp_or_user, 'employee_ids', False) and len(emp_or_user.employee_ids) > 0 else False)
            if not emp:
                emp = emp_or_user.env['hr.employee'].sudo().search([('user_id', '=', emp_or_user.id)], limit=1)
        gender = (getattr(emp, 'gender', '') or '').lower() if emp else ''
        sal = "ወ/ይ" if gender in ('female', 'f', 'woman', 'w') else "አቶ"
        name = ""
        if emp:
            name = (getattr(emp, 'name_amharic', False) or emp.name or "").strip()
        if not name:
            name = (emp_or_user.name or "").strip()
        for p in ("አቶ", "ወ/ይ", "ወ/ት", "ወ/ሮ", "ወ/ሪት", "ዶ/ር", "Ato", "W/o", "W/t", "W/ro", "W/rit", "Mr.", "Mrs.", "Ms.", "Dr."):
            if name.startswith(p + " ") or name.startswith(p + "."):
                name = name[len(p):].lstrip(". ")
                break
        return f"{sal} {name}"

    def get_transfer_committee_members_list(self):
        self.ensure_one()
        parts = []
        if self.chairperson_id:
            parts.append(f"{self._format_name_with_gender_am(self.chairperson_id)} --------------------- ሰብሳቢ ----------------------------")
        if self.panel_member_id:
            parts.append(f"{self._format_name_with_gender_am(self.panel_member_id)} ------------------------------ አባል -------------------------------")
        if self.secretary_id:
            parts.append(f"{self._format_name_with_gender_am(self.secretary_id)} ------------------------------- አባል እና ፀሐፊ ------------------------")
        if self.observer_id and self.approval_hierarchy_type != 'ho_district_grade2_plus':
            parts.append(f"{self._format_name_with_gender_am(self.observer_id)} ------------------------------- የሰራተኛ ተወካይ (ታዛቢ) -------------------")
        if not parts and self.recr_selected_team_id:
            for team in self.recr_selected_team_id:
                u = team.employee_name or getattr(team, 'alternate_committee_member', False)
                if u:
                    u_name = self._format_name_with_gender_am(u)
                    r_str = str(team.role or '').lower()
                    r_am = "ሰብሳቢ" if 'chair' in r_str else ("አባል እና ፀሐፊ" if 'sec' in r_str else ("ታዛቢ" if 'obs' in r_str else "አባል"))
                    parts.append(f"{u_name} --------------------- {r_am} ----------------------------")
        return parts

    def get_transfer_predecessor_narrative(self):
        return "ሲሰሩ የነበሩት ሰራተኛ በደረጃ እድገት / ዝውውር በማግኘታቸው ምክንያት"

    def get_transfer_vacancy_announcement_date_display(self):
        self.ensure_one()
        vac = False
        if self.vacancy_id and isinstance(self.vacancy_id, int):
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
        if vac and vac.exists():
            d = getattr(vac, 'announcement_date', False) or getattr(vac, 'vacancy_announced_on', False) or getattr(vac, 'opening_date', False)
            if d:
                return d.strftime('%d/%m/%Y')
        d = fields.Date.context_today(self)
        return d.strftime('%d/%m/%Y')

    def get_transfer_vacancy_reference_display(self):
        self.ensure_one()
        return self.vacancy_reference or self.recruitment_reference or ""

    def get_transfer_candidate_count_amharic(self):
        self.ensure_one()
        return str(len(self.new_int_rec_sel) or 1)

    def get_transfer_selection_adjective(self):
        self.ensure_one()
        if len(self.new_int_rec_sel) <= 1:
            return "ብቸኛ ተወዳዳሪ የሆኑትን"
        return "ከፍተኛ ውጤት ያስመዘገቡት ተወዳዳሪ የሆኑትን"

    def get_transfer_selected_candidate_names(self):
        self.ensure_one()
        names = []
        selected_cands = self.new_int_rec_sel.filtered(lambda c: c.selection_type in ('selected', 'Selected'))
        if not selected_cands:
            selected_cands = self.new_int_rec_sel.sorted(key=lambda c: (c.rank or 999, -(c.weighted_score or 0.0)))[:1]
        for c in selected_cands:
            if c.emp_name:
                names.append(self._format_name_with_gender_am(c.emp_name))
        return ", ".join(names) if names else "ተወዳዳሪውን"

    def get_transfer_table_data(self):
        self.ensure_one()
        res = []
        vac_slots = self.no_of_vacancies or 1
        sorted_cands = self.new_int_rec_sel.sorted(key=lambda c: (c.rank or 999, -(c.weighted_score or 0.0)))
        for idx, cand in enumerate(sorted_cands, start=1):
            name_str = self._format_name_with_gender_am(cand.emp_name) if cand.emp_name else "ተወዳዳሪ"

            pms_raw = cand.pms_score or 0.0
            pms_val = pms_raw * 0.30 if pms_raw > 30.0 else pms_raw

            exp_raw = cand.experience_score or 0.0
            exp_val = exp_raw * 0.20 if exp_raw > 20.0 else exp_raw

            loc_raw = cand.location_score or 0.0
            loc_val = loc_raw * 0.20 if loc_raw > 20.0 else loc_raw

            app_raw = cand.app_date_score or 0.0
            app_val = app_raw * 0.20 if app_raw > 20.0 else app_raw

            rec_raw = cand.supervisor_recommendation_score or 0.0
            rec_val = rec_raw * 0.10 if rec_raw > 10.0 else rec_raw

            total_val = cand.weighted_score or (pms_val + exp_val + loc_val + app_val + rec_val)

            sel_type = cand.selection_type or ''
            if sel_type in ('selected', 'Selected'):
                decision_str = "ተመርጠዋል"
            elif sel_type in ('rejected', 'Disqualified') or cand.acceptance_status == 'rejected':
                decision_str = "ውድቅ አድርገዋል" if cand.acceptance_status == 'rejected' else "አልተመረጡም"
            elif sel_type in ('reserve', 'reserved', 'Reserve', 'Reserved'):
                decision_str = "ተጠባባቂ"
            elif cand.rank and cand.rank <= vac_slots:
                decision_str = "ተመርጠዋል"
            else:
                decision_str = "ተጠባባቂ"

            res.append({
                'rank': cand.rank or idx,
                'name': name_str,
                'pms': f"{pms_val:.2f}",
                'exp': f"{exp_val:.2f}",
                'loc': f"{loc_val:.2f}",
                'app': f"{app_val:.2f}",
                'rec': f"{rec_val:.2f}",
                'total': f"{total_val:.2f}",
                'decision': decision_str,
            })
        return res

    def get_committee_signatures_list(self):
        self.ensure_one()
        sigs = []
        vac = False
        if self.vacancy_id and isinstance(self.vacancy_id, int):
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
        elif self.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.vacancy_reference)], limit=1)
        if vac and vac.exists():
            min_rec = self.env['recruitment.selection.minute'].search([('vacancy_id', '=', vac.id)], order='id desc', limit=1)
            if min_rec and min_rec.committee_signature_ids:
                for sig in min_rec.committee_signature_ids:
                    u = sig.user_id
                    u_name = ''
                    if u:
                        emp = getattr(u, 'employee_id', False) or (u.employee_ids[0] if getattr(u, 'employee_ids', False) and len(u.employee_ids) > 0 else False)
                        if not emp:
                            emp = self.env['hr.employee'].sudo().search([('user_id', '=', u.id)], limit=1)
                        u_name = (getattr(emp, 'name_amharic', False) or u.name or '').strip()
                        gender = (getattr(emp, 'gender', '') or '').lower() if emp else ''
                        sal = "ወ/ይ" if gender in ('female', 'f', 'woman', 'w') else "አቶ"
                        if u_name and not u_name.startswith(("አቶ", "ወ/ይ", "ወ/ት", "ወ/ሮ", "ወ/ሪት", "ዶ/ር")):
                            u_name = f"{sal} {u_name}"
                    sigs.append({
                        'name': u_name,
                        'role_amharic': min_rec.get_amharic_role(sig.role_label or sig.role),
                        'signature_img': sig.signature_img or sig.digital_signature,
                    })
                return sigs

        # Build fallback signature items from recr_selected_team_id
        if self.recr_selected_team_id:
            for t in self.recr_selected_team_id:
                u = t.employee_name or getattr(t, 'alternate_committee_member', False)
                if u:
                    emp = getattr(u, 'employee_id', False) or (u.employee_ids[0] if getattr(u, 'employee_ids', False) and len(u.employee_ids) > 0 else False)
                    if not emp:
                        emp = self.env['hr.employee'].sudo().search([('user_id', '=', u.id)], limit=1)
                    u_name = (getattr(emp, 'name_amharic', False) or u.name or '').strip()
                    gender = (getattr(emp, 'gender', '') or '').lower() if emp else ''
                    sal = "ወ/ይ" if gender in ('female', 'f', 'woman', 'w') else "አቶ"
                    if u_name and not u_name.startswith(("አቶ", "ወ/ይ", "ወ/ት", "ወ/ሮ", "ወ/ሪት", "ዶ/ር")):
                        u_name = f"{sal} {u_name}"
                    r_str = str(t.role or '').lower()
                    r_am = "ሰብሳቢ" if 'chair' in r_str else ("አባል እና ፀሐፊ" if 'sec' in r_str else ("ታዛቢ" if 'obs' in r_str else "አባል"))
                    sig_img = getattr(u, 'digital_signature', False) or getattr(u, 'signature_img', False)
                    sigs.append({
                        'name': u_name,
                        'role_amharic': r_am,
                        'signature_img': sig_img,
                    })
        return sigs

    def action_open_digital_minute(self):
        """
        Opens or creates the digital committee selection minute record
        for internal recruitment selection process.
        """
        self.ensure_one()
        Minute = self.env["recruitment.selection.minute"]

        vac_id = False
        if self.vacancy_id:
            vac = self.env["job.vacancy"].browse(self.vacancy_id)
            if vac.exists():
                vac_id = vac.id
        if not vac_id and self.vacancy_reference:
            vac = self.env["job.vacancy"].search([("reference", "=", self.vacancy_reference)], limit=1)
            if vac:
                vac_id = vac.id

        minute_rec = False
        if vac_id:
            minute_rec = Minute.search([("vacancy_id", "=", vac_id)], order="id desc", limit=1)

        signature_vals = []
        added_uids = set()

        # 1. Panel Members from Process Record (checking approved delegation)
        if self.new_int_rec_panel:
            for panel in self.new_int_rec_panel:
                emp = panel.delegate_employee_id if (panel.delegation_state == 'approved' and panel.delegate_employee_id) else panel.emp_name
                user = emp.user_id if (emp and getattr(emp, 'user_id', False)) else False
                if not user and emp:
                    user = self.env['res.users'].search([('employee_id', '=', emp.id)], limit=1)
                if user and user.id not in added_uids:
                    added_uids.add(user.id)
                    signature_vals.append((0, 0, {
                        'user_id': user.id,
                        'role': panel.selection_criteria or 'Panel Member',
                        'state': 'pending',
                    }))

        # 2. Delegation Team from Process Record
        if self.recr_selected_team_id:
            for member in self.recr_selected_team_id:
                user = member.employee_name or member.alternate_committee_member
                if user and user.id not in added_uids:
                    added_uids.add(user.id)
                    role_label = dict(member._fields['role'].selection).get(member.role, 'Committee Member') if member.role else 'Committee Member'
                    signature_vals.append((0, 0, {
                        'user_id': user.id,
                        'role': role_label,
                        'state': 'pending',
                    }))

        # 3. Vacancy Panel Members
        if vac and vac.memb_panel_vac:
            for pm in vac.memb_panel_vac:
                u_id = pm.user_id.id if pm.user_id else (pm.employee_id.user_id.id if pm.employee_id and pm.employee_id.user_id else False)
                if not u_id and pm.panel_member_name:
                    emp = self.env['hr.employee'].search([('name', '=ilike', pm.panel_member_name)], limit=1)
                    u_id = emp.user_id.id if emp and emp.user_id else False
                if u_id and u_id not in added_uids:
                    added_uids.add(u_id)
                    signature_vals.append((0, 0, {
                        'user_id': u_id,
                        'role': pm.role or pm.panel_type or 'Panel Member',
                        'state': 'pending',
                    }))

        # 4. Vacancy Responsible
        if vac and vac.responsible and vac.responsible.user_id:
            resp_u_id = vac.responsible.user_id.id
            if resp_u_id not in added_uids:
                added_uids.add(resp_u_id)
                signature_vals.append((0, 0, {
                    'user_id': resp_u_id,
                    'role': 'Recruitment Responsible / HR',
                    'state': 'pending',
                }))

        line_vals = []
        for cand in self.new_int_rec_sel:
            if not cand.emp_name:
                continue
            # Exclude disqualified or rejected candidates from the Minute
            if cand.selection_type == 'rejected' or getattr(cand, 'is_disqualified', False):
                continue
            status_val = 'selected' if cand.selection_type in ('selected', 'Selected') else 'reserve'
            line_vals.append((0, 0, {
                'employee_id': cand.emp_name.id,
                'candidate_name': cand.emp_name.name,
                'pms_score': cand.pms_score or 0.0,
                'written_score': cand.written_exam_score or 0.0,
                'interview_score': cand.interview_score or 0.0,
                'final_score': cand.weighted_score or 0.0,
                'rank': cand.rank or 1,
                'selection_status': status_val,
            }))

        vac_chair = getattr(vac, 'chairperson_id', False) or getattr(self, 'chairperson_id', False)
        vac_panel = getattr(vac, 'panel_member_id', False) or getattr(self, 'panel_member_id', False)
        vac_sec = getattr(vac, 'secretary_id', False) or getattr(self, 'secretary_id', False)
        vac_obs = getattr(vac, 'observer_id', False) or getattr(self, 'observer_id', False)
        vac_htype = getattr(vac, 'approval_hierarchy_type', False) or getattr(self, 'approval_hierarchy_type', False) or 'ho_district_grade2_plus'
        has_approval_committee = bool(vac_chair or vac_panel or vac_sec or (vac and vac.vac_del_team_id))

        if minute_rec:
            if has_approval_committee:
                minute_rec.action_load_panel_members_from_vacancy()
            elif minute_rec.state in ('draft', 'pending_approval'):
                if signature_vals:
                    minute_rec.committee_signature_ids.with_context(line_unlink=True).unlink()
                    minute_rec.write({'committee_signature_ids': signature_vals})
            if minute_rec.state in ('draft', 'pending_approval') and line_vals:
                minute_rec.ranking_line_ids.with_context(line_unlink=True).unlink()
                minute_rec.write({'ranking_line_ids': line_vals})
        else:
            if not vac_id:
                raise UserError(_("Cannot create Selection Minute without a valid Target Vacancy."))

            pos_name = self.job_position.name if self.job_position else (self.vacancy_reference or 'Vacancy')
            summary = _(
                "Internal Recruitment Selection Minute for position '%s'.\n"
                "Total Candidates: %s | Vacancy Slots: %s"
            ) % (pos_name, len(self.new_int_rec_sel), self.no_of_vacancies or 1)

            minute_vals = {
                'vacancy_id': vac_id,
                'meeting_date': fields.Date.context_today(self),
                'decision_summary': summary,
                'approval_hierarchy_type': vac_htype,
                'chairperson_id': vac_chair.id if vac_chair else False,
                'panel_member_id': vac_panel.id if vac_panel else False,
                'secretary_id': vac_sec.id if vac_sec else False,
                'observer_id': vac_obs.id if vac_obs else False,
                'ranking_line_ids': line_vals,
            }
            if not has_approval_committee:
                minute_vals['committee_signature_ids'] = signature_vals

            minute_rec = Minute.create(minute_vals)
            if has_approval_committee:
                minute_rec.action_load_panel_members_from_vacancy()
            if not line_vals:
                minute_rec.action_load_candidates_from_vacancy()

        if minute_rec and minute_rec.state == 'draft':
            try:
                minute_rec.action_submit_to_committee()
            except Exception as e:
                _logger.warning("Could not auto-submit minute in action_open_digital_minute: %s", e)

        return {
            'name': _('Digital Selection Minute'),
            'type': 'ir.actions.act_window',
            'res_model': 'recruitment.selection.minute',
            'res_id': minute_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_notify_panel_digital_sign(self):
        """
        Ensures the Digital Selection Minute is created/populated, then dispatches
        digital signature request notifications exclusively to panel members.
        """
        self.ensure_one()
        if not self.scores_computed:
            raise UserError(_("Sequence Error: You must compute & rank candidate scores ('Compute & Rank Scores') before notifying the panel for digital sign-off."))

        res_action = self.action_open_digital_minute()
        minute_id = res_action.get('res_id')
        if minute_id:
            minute_rec = self.env["recruitment.selection.minute"].browse(minute_id)
            if minute_rec.state == 'draft':
                minute_rec.action_submit_to_committee()
            else:
                minute_rec.action_notify_panel_members()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Panel Members Notified for Digital Sign-Off'),
                'message': _('Digital sign-off request notifications successfully sent to interview panel members.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    @api.model
    def _parse_numeric_grade(self, grade_val):
        if not grade_val:
            return 0
        if hasattr(grade_val, 'get_grade_level_num'):
            lvl = grade_val.get_grade_level_num()
            if lvl:
                return lvl
        s = str(getattr(grade_val, 'grade_code', '') or getattr(grade_val, 'grade_name', '') or grade_val).strip().upper()
        roman_map = {'I': 1, 'V': 5, 'X': 10, 'L': 50, 'C': 100, 'D': 500, 'M': 1000}
        m = re.search(r'\b([IVXLCDM]+)\b', s)
        if m:
            total = 0
            prev = 0
            for ch in reversed(m.group(1)):
                val = roman_map.get(ch, 0)
                total += -val if val < prev else val
                prev = max(prev, val)
            if total > 0:
                return total
        d = re.search(r'\d+', s)
        if d:
            return int(d.group(0))
        return 0

    def action_promote_selected_employees(self):
        """
        Promotes selected candidates:
        - Same Work Unit candidates: Automatically updates job position & grade on hr.employee.
        - Different Work Unit candidates: Flags as 'Pending Release' — requires Coach/Manager Release Form.
        """
        for rec in self:
            vac = False
            if rec.vacancy_id and isinstance(rec.vacancy_id, int):
                vac = self.env['job.vacancy'].browse(rec.vacancy_id)
            elif hasattr(rec.vacancy_id, 'vacancy_status'):
                vac = rec.vacancy_id
            if not vac and rec.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', rec.vacancy_reference)], limit=1)

            is_vac_published = bool(vac and vac.exists() and vac.vacancy_status == 'published')
            if rec.state not in ('evaluate', 'approved', 'published') and rec.status not in ('evaluate', 'approved', 'published') and not is_vac_published:
                raise UserError(_("Sequence Error: Selection process must be approved before promoting employees."))

            selected_lines = rec.new_int_rec_sel.filtered(
                lambda c: c.selection_type in ('selected', 'Selected') and c.emp_name
            )
            if not selected_lines:
                raise UserError(_("No selected candidates found to promote."))

            # 1. Check if any selected candidate rejected
            rejected_lines = selected_lines.filtered(lambda c: c.acceptance_status == 'rejected')
            if rejected_lines:
                replaced_names = []
                for rc in rejected_lines:
                    rc.confirm_decline_promotion(rc.rejection_reason or _("Declined by candidate."))
                    replaced_names.append(rc.emp_name.name if rc.emp_name else _("Candidate"))
                raise ValidationError(_(
                    "Cannot promote candidate(s) %s because they have DECLINED/REJECTED the offer.\n\n"
                    "The rejected candidate(s) have been replaced with the next eligible candidate(s) from the Reserve Pool. "
                    "Please have the new candidate(s) accept the offer before proceeding with promotion."
                ) % (", ".join(replaced_names)))

            # 2. Check if any selected candidate has not yet accepted
            pending_lines = selected_lines.filtered(lambda c: c.acceptance_status != 'accepted')
            if pending_lines:
                names = ", ".join([c.emp_name.name for c in pending_lines if c.emp_name])
                raise ValidationError(_(
                    "Validation Error: Cannot promote selected candidate(s): %s.\n\n"
                    "Their offer acceptance status is currently 'Pending Response'. "
                    "Selected employee(s) must formally accept the promotion/transfer offer before HR can promote them."
                ) % names)

            same_unit_count = 0
            diff_unit_count = 0

            # 3. Check for valid promotion grade progression (prevent demotion or same-grade movement under promotion)
            is_lat = rec.is_lateral_transfer
            if not is_lat:
                tgt_grade = (vac.job_grade if (vac and vac.exists() and vac.job_grade) else False) or (rec.job_position.grade if rec.job_position else False)
                tgt_grade_num = self._parse_numeric_grade(tgt_grade)
                tgt_grade_name = tgt_grade.grade_name if tgt_grade else (tgt_grade.grade_code if hasattr(tgt_grade, 'grade_code') else str(tgt_grade or 'Unknown'))

                for cand in selected_lines:
                    emp = cand.emp_name
                    curr_grade = emp.job_grade or (emp.job_id.grade if emp.job_id else False)
                    if not curr_grade and cand.grade_id:
                        curr_grade = self.env['employee.grade'].browse(cand.grade_id)
                    curr_grade_num = self._parse_numeric_grade(curr_grade or cand.emp_grade)
                    curr_grade_name = curr_grade.grade_name if hasattr(curr_grade, 'grade_name') else str(cand.emp_grade or curr_grade or 'Unknown')

                    if tgt_grade_num > 0 and curr_grade_num > 0:
                        if tgt_grade_num < curr_grade_num:
                            raise ValidationError(_(
                                "Promotion Policy Violation: Demotion Detected!\n\n"
                                "Candidate '%(emp)s' currently holds Grade %(curr)s, which is HIGHER than the "
                                "target vacancy position '%(pos)s' of Grade %(tgt)s.\n\n"
                                "An employee cannot be promoted to a lower grade position. "
                                "Please verify and correct the vacancy Job Position / Grade before proceeding."
                            ) % {
                                'emp': emp.name if emp else _('Candidate'),
                                'curr': curr_grade_name,
                                'pos': (vac.job_position.name if (vac and vac.exists() and vac.job_position) else (rec.job_position.name if rec.job_position else _('Target Position'))),
                                'tgt': tgt_grade_name,
                            })
                        elif tgt_grade_num == curr_grade_num:
                            raise ValidationError(_(
                                "Promotion Policy Violation: Same Grade Movement!\n\n"
                                "Candidate '%(emp)s' currently holds Grade %(curr)s, which is IDENTICAL to the "
                                "target vacancy position '%(pos)s' of Grade %(tgt)s.\n\n"
                                "Movement within the same grade is a Lateral Transfer, not a Promotion. "
                                "Please process this under 'Lateral Transfer' or correct the Job Position."
                            ) % {
                                'emp': emp.name if emp else _('Candidate'),
                                'curr': curr_grade_name,
                                'pos': (vac.job_position.name if (vac and vac.exists() and vac.job_position) else (rec.job_position.name if rec.job_position else _('Target Position'))),
                                'tgt': tgt_grade_name,
                            })
            for cand in selected_lines:
                if is_lat:
                    cand._ensure_transfer_letter()
                else:
                    # Ensure sequence & promotion date are populated
                    if not cand.promotion_ref_no:
                        seq_val = self.env['ir.sequence'].next_by_code('bunna.internal.promotion.letter')
                        cand.promotion_ref_no = seq_val or ('BB/TAOD/%04d/%s' % (cand.id, fields.Date.today().year))
                    if not cand.promotion_date:
                        cand.promotion_date = fields.Date.context_today(self)
                    if not cand.promoted_salary or cand.promoted_salary <= 0:
                        cand.promoted_salary = cand.get_promoted_salary_figure()

                is_same_unit_cand = (cand.transfer_type == 'same_unit') if is_lat else (cand.promotion_type == 'same_unit')
                cand_curr_status = cand.transfer_status if is_lat else cand.promotion_status
                if is_same_unit_cand:
                    emp = cand.emp_name
                    job_pos = rec.job_position or (vac.job_position if vac and vac.exists() and vac.job_position else False)
                    needs_update = bool(
                        cand_curr_status not in ('promoted', 'transferred', 'released')
                        or (emp and job_pos and (
                            (getattr(emp, 'job_position', False) and emp.job_position.id != job_pos.id)
                            or (getattr(emp, 'job_id', False) and emp.job_id.id != job_pos.id)
                        ))
                    )
                    if needs_update:
                        cand._apply_same_unit_movement()
                        same_unit_count += 1
                        if is_lat:
                            cand.action_send_transfer_notification()
                        else:
                            cand.action_send_promotion_notification()
                else:
                    if (cand.transfer_status if is_lat else cand.promotion_status) not in ('released', 'promoted', 'transferred'):
                        if is_lat:
                            cand.transfer_status = 'pending_release'
                            cand.promotion_status = 'pending_release'
                            cand._apply_preliminary_assignment()
                            diff_unit_count += 1
                            cand.action_send_transfer_notification()
                            cand._notify_releasing_manager_to_release()
                        else:
                            cand.promotion_status = 'pending_release'
                            cand._apply_preliminary_assignment()
                            diff_unit_count += 1
                            cand.action_send_promotion_notification()
                            # Notify the releasing manager via Discuss + email
                            cand._notify_releasing_manager_to_release()

            if is_lat:
                message = _(
                    "Transfer Processing Completed:\n"
                    "• %s employee(s) in Same Work Unit transferred automatically (position & grade updated, no release form required).\n"
                    "• %s employee(s) in Different Work Unit marked as Pending Release (requires Coach/Manager Release Form)."
                ) % (same_unit_count, diff_unit_count)
            else:
                message = _(
                    "Promotion Processing Completed:\n"
                    "• %s employee(s) in Same Work Unit promoted automatically (position & grade updated, no release form required).\n"
                    "• %s employee(s) in Different Work Unit marked as Pending Release (requires Coach/Manager Release Form)."
                ) % (same_unit_count, diff_unit_count)

            rec.message_post(body=message)

            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Selected Employees Promotion Processed'),
                    'message': message,
                    'type': 'success' if same_unit_count > 0 else 'warning',
                    'sticky': True if diff_unit_count > 0 else False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_print_all_promotion_letters(self):
        self.ensure_one()
        if self.is_lateral_transfer:
            return self.action_print_all_transfer_letters()
        selected_candidates = self.new_int_rec_sel.filtered(
            lambda c: c.selection_type in ('selected', 'Selected') and c.emp_name
        )
        if not selected_candidates:
            raise UserError(_("No selected candidates found to print promotion letters."))
        for cand in selected_candidates:
            if not cand.promotion_ref_no:
                seq_val = self.env['ir.sequence'].next_by_code('bunna.internal.promotion.letter')
                cand.promotion_ref_no = seq_val or ('BB/TAOD/%04d/%s' % (cand.id, fields.Date.today().year))
            if not cand.promotion_date:
                cand.promotion_date = fields.Date.context_today(self)
            if not cand.promoted_salary or cand.promoted_salary <= 0:
                cand.promoted_salary = cand.get_promoted_salary_figure()
        return self.env.ref('custom_recruitment.action_report_internal_promotion_letter').report_action(selected_candidates)

    def action_print_all_transfer_letters(self):
        self.ensure_one()
        selected_candidates = self.new_int_rec_sel.filtered(
            lambda c: c.selection_type in ('selected', 'Selected') and c.emp_name
        )
        if not selected_candidates:
            raise UserError(_("No selected candidates found to print transfer letters."))
        letters = self.env['transfer.letter']
        for cand in selected_candidates:
            letter = cand._ensure_transfer_letter()
            letters |= letter
        return self.env.ref('custom_recruitment.action_report_lateral_transfer_letter').report_action(letters)

    def action_transfer_to_candidate_scores(self):
        """
        Transfers internal candidates and their scores (PMS, written exam, interview)
        plus the vacancy-configured weights (PMS %, Written %, Interview %) to the central
        recruitment.candidate.score model, then automatically runs disqualification check
        and auto-selection ranking in recruitment.candidate.score.
        """
        for rec in self:
            pms_w, exam_w, int_w = rec._get_internal_weights()
            total_weight = pms_w + exam_w + int_w
            if abs(total_weight - 100.0) > 0.01:
                raise UserError(_(
                    "Assessment weights must sum to 100%%.\n"
                    "Currently: PMS %(pms)s%% + Written %(exam)s%% + Interview %(intv)s%% = %(total)s%%\n"
                    "Please correct the weights before transferring."
                ) % {'pms': pms_w, 'exam': exam_w, 'intv': int_w, 'total': total_weight})

            vac = False
            if rec.vacancy_id:
                vac = self.env["job.vacancy"].browse(rec.vacancy_id)
            if not vac and rec.vacancy_reference:
                vac = self.env["job.vacancy"].search([("reference", "=", rec.vacancy_reference)], limit=1)

            if not vac.no_of_vacancies or vac.no_of_vacancies <= 0:
                if rec.no_of_vacancies and rec.no_of_vacancies > 0:
                    vac.no_of_vacancies = rec.no_of_vacancies
                else:
                    vac.no_of_vacancies = 1

            # Make sure weighted scores are computed on candidate lines
            rec._compute_scores_on_lines()

            Score = self.env["recruitment.candidate.score"]
            transferred_scores = self.env["recruitment.candidate.score"]

            for cand in rec.new_int_rec_sel:
                if cand.emp_name and (cand.select_flag or cand.select_flag is None):
                    existing = Score.search([
                        ("vacancy_id", "=", vac.id),
                        ("employee_id", "=", cand.emp_name.id),
                    ], limit=1)

                    vals = {
                        "vacancy_id": vac.id,
                        "employee_id": cand.emp_name.id,
                        "pms_score": cand.pms_score or 0.0,
                        "written_score": cand.written_exam_score or 0.0,
                        "interview_score": cand.interview_score or 0.0,
                        "pms_weight": pms_w,
                        "written_weight": exam_w,
                        "interview_weight": int_w,
                        "weights_manually_set": True,
                        "gender": cand.emp_name.gender or False,
                    }

                    if existing:
                        existing.write(vals)
                        transferred_scores |= existing
                    else:
                        new_score = Score.create(vals)
                        transferred_scores |= new_score

            if transferred_scores:
                all_vac_scores = Score.search([("vacancy_id", "=", vac.id)])
                all_vac_scores.action_apply_disqualification_check()
                all_vac_scores.action_auto_select_candidates()

            rec.scores_computed = True
            return {
                "name": _("Candidate Scores & Ranking"),
                "type": "ir.actions.act_window",
                "res_model": "recruitment.candidate.score",
                "view_mode": "list,form",
                "domain": [("vacancy_id", "=", vac.id)],
                "context": {
                    "default_vacancy_id": vac.id,
                    "search_default_vacancy_id": vac.id,
                },
            }


    def compute_weighted_score(self):
        """Delegates to action_compute_and_rank for vacancy-weighted scoring and ranking."""
        return self.action_compute_and_rank()

    def notify_selection(self):
        vac_id = False
        if getattr(self, 'vacancy_id', False):
            vac_id = self.vacancy_id if isinstance(self.vacancy_id, int) else getattr(self.vacancy_id, 'id', False)
        vac_ref = getattr(self, 'vacancy_reference', False) or getattr(self, 'recruitment_reference', False)
        if not vac_id and vac_ref:
            vac = self.env["job.vacancy"].search([("reference", "=", vac_ref)], limit=1)
            if vac:
                vac_id = vac.id

        # Strictly verify that Selection Committee Minute exists and is approved with all committee signatures completed
        self.env["recruitment.selection.minute"].verify_selection_minute_fully_approved(
            vacancy_id=vac_id, vacancy_ref=vac_ref
        )

        vac = self.env["job.vacancy"].browse(vac_id) if vac_id else False
        self.selection_notified_by_user_id = self.env.user.id
        if vac and vac.exists() and hasattr(vac, 'selection_notified_by_user_id'):
            vac.selection_notified_by_user_id = self.env.user.id

        is_lateral = (
            (vac and getattr(vac, 'internal_movement_type', False) in ('lateral', 'transfer'))
            or (vac and getattr(vac, 'transfer_eval_mode', False) == 'transfer_matrix_only')
            or (vac_ref and 'LAT' in str(vac_ref).upper())
            or (getattr(self, 'transfer_eval_mode', False) == 'transfer_matrix_only')
        )

        for val in self.new_int_rec_sel:
            if val.emp_name and (val.select_flag or val.select_flag is None):
                val.notified_by_user_id = self.env.user.id
                usr = self._get_partner_for_employee(val.emp_name)
                pos_title = self.job_position.name if self.job_position else ''
                if val.selection_type in ['selected', 'Selected']:
                    # Ensure candidate offer acceptance_status and deadline_date are initialized
                    deadline_days = int(self.env['ir.config_parameter'].sudo().get_param('custom_recruitment.internal_offer_deadline_days', '5'))
                    init_vals = {}
                    if val.acceptance_status not in ('accepted', 'rejected'):
                        init_vals['acceptance_status'] = 'pending'
                    if not val.deadline_date or val.deadline_date <= fields.Date.today():
                        init_vals['deadline_date'] = fields.Date.today() + timedelta(days=deadline_days)
                    if init_vals:
                        val.sudo().write(init_vals)

                    val._sync_employee_available_status(
                        'Selected for Lateral Transfer' if is_lateral else 'Selected for Promotion'
                    )
                    if usr:
                        if is_lateral:
                            msg1 = _("We are pleased to inform you that you have been Selected for Lateral Transfer to the position of ")
                        else:
                            msg1 = _("We are pleased to inform you that you have been Selected for Internal Promotion to the position of ")

                        msg2 = _("\n\nPlease review and submit your decision (Accept or Decline) using the Offer Response Wizard link below.\n\nCongratulations!")
                        self.mail_channel_msgs_selection(
                            usr.id, val.emp_name.name, msg1,
                            pos_title,
                            msg2, candidate_id=val.id, is_lateral=is_lateral,
                            sender_user=self.env.user
                        )
                    self._schedule_offer_response_activity(val, is_lateral, pos_title, sender_user=self.env.user)
                    val.decision_notified = 'Yes'
                elif val.selection_type in ['reserve', 'reserved', 'Reserve', 'Reserved']:
                    val._sync_employee_available_status('Reserve Pool')
                    if usr:
                        msg1 = _("We are pleased to inform you that you have been placed in the Reserve Pool for the position of ")
                        msg2 = _("\n\nYour status is valid for 6 months.")
                        self.mail_channel_msgs_selection(
                            usr.id, val.emp_name.name, msg1,
                            pos_title,
                            msg2, is_lateral=is_lateral, sender_user=self.env.user
                        )
                    val.decision_notified = 'Yes'
            elif val.emp_name and val.selection_type in ('rejected', 'Disqualified'):
                val._sync_employee_available_status('Not Selected')
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute('SELECT employee_notify_result(%s)', (self.id,))
        except Exception as e:
            _logger.warning("Stored procedure employee_notify_result failed: %s", e)
        self.selection_notified = True
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Selection Notified'),
                'message': _('Selection results dispatched to internal candidates.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }
    
    def _schedule_offer_response_activity(self, cand, is_lateral, pos_title, sender_user=None):
        """Creates an Odoo To-Do activity assigned to the selected employee with a direct Offer Response Wizard link."""
        if not cand or not cand.emp_name or not cand.emp_name.user_id:
            return False
        user_id = cand.emp_name.user_id.id
        todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        p_url = f"{base_url.rstrip('/')}/recruitment/transfer_acceptance/{cand.id}" if base_url else f"/recruitment/transfer_acceptance/{cand.id}"
        if is_lateral:
            summary_msg = _('Action Required: Respond to Transfer Offer (%s)') % pos_title
            note_text = _("<p>Congratulations! You have been selected for Lateral Transfer.</p><p><a href='%s'>👉 Open Transfer Offer Response Wizard (Accept / Decline)</a></p>")
        else:
            summary_msg = _('Action Required: Respond to Promotion Offer (%s)') % pos_title
            note_text = _("<p>Congratulations! You have been selected for Internal Promotion.</p><p><a href='%s'>👉 Open Promotion Offer Response Wizard (Accept / Decline)</a></p>")

        # Prefer scheduling on the candidate selection record itself (or employee fallback)
        target_rec = cand if hasattr(cand, 'activity_schedule') else cand.emp_name
        if not hasattr(target_rec, 'activity_schedule'):
            return False

        existing = self.env['mail.activity'].sudo().search([
            ('res_model', '=', target_rec._name),
            ('res_id', '=', target_rec.id),
            ('user_id', '=', user_id),
            ('summary', '=', summary_msg),
        ], limit=1)
        if existing:
            return existing

        try:
            act_vals = {
                'res_model_id': self.env['ir.model']._get_id(target_rec._name),
                'res_id': target_rec.id,
                'activity_type_id': todo_type.id if todo_type else False,
                'summary': summary_msg,
                'note': Markup(note_text % p_url),
                'user_id': user_id,
                'date_deadline': cand.deadline_date or fields.Date.context_today(self),
            }
            ctx_user = sender_user or self.env.user
            return self.env['mail.activity'].sudo().with_user(ctx_user).create(act_vals)
        except Exception as e:
            _logger.warning("Could not schedule offer response activity for candidate %s: %s", cand.id, e)
            return False

    def mail_channel_msgs_selection(self, rec_id, emp, msg1, position, msg2, candidate_id=None, is_lateral=False, sender_user=None):
        if not sender_user:
            sender_user = (
                getattr(self, 'selection_notified_by_user_id', False)
                or (self.write_uid and self.write_uid.id != 1 and self.write_uid)
                or (self.create_uid and self.create_uid.id != 1 and self.create_uid)
                or self.env.user
            )
        if isinstance(sender_user, int):
            sender_user = self.env['res.users'].browse(sender_user)

        channel = self.env['discuss.channel'].sudo().with_user(sender_user)._get_or_create_chat(partners_to=[rec_id])
        portal_btn_html = ""
        deadline_notice_html = ""
        if candidate_id:
            base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
            portal_url = f"{base_url.rstrip('/')}/recruitment/transfer_acceptance/{candidate_id}" if base_url else f"/recruitment/transfer_acceptance/{candidate_id}"
            btn_title = _("Review & Respond to Transfer Offer") if is_lateral else _("Review & Respond to Promotion Offer")
            cand = self.env['new.internal.recruitment.selected.candidates'].sudo().browse(candidate_id)
            if cand.exists() and cand.deadline_date:
                d_str = cand.deadline_date.strftime('%B %d, %Y')
                deadline_notice_html = (
                    f"<p style='margin-top: 10px; margin-bottom: 8px; color: #b91c1c; font-weight: bold;'>"
                    f"⚠️ Response Deadline: Please submit your acceptance or decline on or before <u>{d_str}</u>."
                    f"</p>"
                )
            portal_btn_html = (
                f"<div style='margin-top: 14px; margin-bottom: 16px;'>"
                f"{deadline_notice_html}"
                f"<p style='margin-bottom: 6px; font-weight: bold;'>👉 {btn_title}:</p>"
                f"<p style='margin-bottom: 10px;'><a href='{portal_url}' target='_blank' style='color: #0d6efd; text-decoration: underline; font-weight: bold; word-break: break-all;'>{portal_url}</a></p>"
                f"<a href='{portal_url}' target='_blank' style='display: inline-block; padding: 10px 20px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 5px; font-weight: bold; font-size: 13px; box-shadow: 0 2px 4px rgba(0,0,0,0.15);'>"
                f"👉 {btn_title}"
                f"</a>"
                f"</div>"
            )

        clean_msg1 = (msg1 or "").strip()
        clean_msg2 = (msg2 or "").replace("\n\n", "<br/><br/>").replace("\n", "<br/>").strip()
        emp_name = escape(emp or "")
        pos_title = escape(position or "")

        # Resolve sender name and their default operating unit
        sender_emp = sender_user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', sender_user.id)], limit=1)
        sender_name = (sender_emp.name if sender_emp else sender_user.name) or _('People Operation Management Directorate')
        sender_ou = (
            (sender_emp.default_operating_unit_id.name if sender_emp and sender_emp.default_operating_unit_id else False)
            or (sender_user.default_operating_unit_id.name if getattr(sender_user, 'default_operating_unit_id', False) else False)
            or _('People Operation Management Directorate')
        )
        safe_sender_name = escape(sender_name)
        safe_sender_ou = escape(sender_ou)
        signoff_html = f"<b>{safe_sender_name}</b>"
        if safe_sender_ou and safe_sender_ou != safe_sender_name:
            signoff_html += f"<br/><b>{safe_sender_ou}</b>"

        msg_body = Markup(
            f"<p>Dear <b>{emp_name}</b>,</p>"
            f"<p>{clean_msg1} <b>{pos_title}</b>.</p>"
            f"<p>{clean_msg2}</p>"
            f"{portal_btn_html}"
            f"<p style='margin-top: 14px;'>Best regards,<br/>{signoff_html}</p>"
        )
        channel.sudo().with_user(sender_user).message_post(
            body=msg_body,
            message_type='comment',
            subtype_xmlid='mail.mt_comment',
            author_id=sender_user.partner_id.id,
        )

    def notify_rejection(self):
        sender_user = (
            getattr(self, 'selection_notified_by_user_id', False)
            or (self.write_uid and self.write_uid.id != 1 and self.write_uid)
            or (self.create_uid and self.create_uid.id != 1 and self.create_uid)
            or self.env.user
        )
        for val in self.new_int_rec_sel:
            if val.emp_name and (val.select_flag or val.select_flag is None):
                usr = self._get_partner_for_employee(val.emp_name)
                if usr:
                    msg1 = _("Thank you for your interest in the position of ")
                    msg2 = _("\n\nWe regret to inform you that you were not selected for this position.\nWe wish you all the best in your future career endeavors.")
                    self.mail_channel_msgs_selection(
                        usr.id, val.emp_name.name, msg1,
                        self.job_position.name if self.job_position else '',
                        msg2, sender_user=sender_user
                    )
                    val.decision_notified = 'Rejected'

		
class NewInternalRecruitmentSelectedDelegation(models.Model):
    _name = "new.recrt.delegation.team"
    _description = "New Recrt Delegation Team"

    def _auto_init(self):
        super()._auto_init()
        _migration_sqls = [
            ('chairperson role rename',
             "UPDATE new_recrt_delegation_team SET role = 'chairperson' WHERE role = 'chair_person'"),
            ('secretary role rename',
             "UPDATE new_recrt_delegation_team SET role = 'secretary' WHERE role IN ('secretary', 'member_secretary')"),
            ('panel_member role default',
             "UPDATE new_recrt_delegation_team SET role = 'panel_member' WHERE role IN ('member', 'approver') OR role IS NULL"),
            ('status active default',
             "UPDATE new_recrt_delegation_team SET status = 'active' WHERE status IS NULL OR status = ''"),
        ]
        for label, sql in _migration_sqls:
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute(sql)
            except Exception as e:
                _logger.warning('Migration %s: %s', label, e)

    role = fields.Selection([
        ("chairperson", "Chairperson"),
        ("panel_member", "Panel Member"),
        ("secretary", "Panel Member & Secretary"),
        ("observer", "Labor Representative (Observer)"),
    ], string="Role")
    employee_name = fields.Many2one("res.users", string="Employee Name")
    active = fields.Boolean(default=True)
    eligible_user_ids = fields.Many2many(
        'res.users',
        compute='_compute_eligible_user_ids',
        string='Eligible Approvers'
    )

    @api.depends('role', 'new_rec_del_id', 'new_rec_del_id.vacancy_id', 'new_rec_del_id.workunit_id')
    def _compute_eligible_user_ids(self):
        for rec in self:
            domain = rec._get_role_user_domain(rec.role)
            rec.eligible_user_ids = self.env['res.users'].search(domain)

    def unlink(self):
        """ Soft delete: Archive records instead of removing from DB """
        for rec in self:
            rec.write({'active': False})
        return True

    @api.onchange('role', 'new_rec_del_id')
    def _onchange_role_get_user_domain(self):
        """
        Dynamically filters employee_name and alternate_committee_member based on the role:
        - 'panel_member': Strictly from Vacancy's Hiring Work Unit.
        - 'secretary': Strictly from Vacancy Responsible Officer's Work Unit (HR / Recruitment).
        - 'chairperson' / 'observer': Across company.
        """
        domain = self._get_role_user_domain(self.role)
        self.eligible_user_ids = self.env['res.users'].search(domain)
        if self.employee_name and self.employee_name.id not in self.eligible_user_ids.ids:
            self.employee_name = False
        if self.alternate_committee_member and self.alternate_committee_member.id not in self.eligible_user_ids.ids:
            self.alternate_committee_member = False
        return {
            'domain': {
                'employee_name': domain,
                'alternate_committee_member': domain,
            }
        }

    def _get_role_user_domain(self, role=None):
        role_val = role or self.role or 'panel_member'
        sel = self.new_rec_del_id
        vac = False
        if sel:
            vac_id = getattr(sel, 'vacancy_id', False)
            if isinstance(vac_id, int) and vac_id > 0:
                vac = self.env['job.vacancy'].browse(vac_id)
            elif hasattr(vac_id, 'operating_unit_id') and vac_id:
                vac = vac_id
            if not vac and getattr(sel, 'vacancy_reference', False):
                vac = self.env['job.vacancy'].search([('reference', '=', sel.vacancy_reference)], limit=1)

        # 1. Panel Member: From Vacancy's Hiring Work Unit (and its parent District) AND Vacancy Responsible Officer's Work Unit
        if role_val == 'panel_member':
            ou_set = set()

            def _is_district_or_branch_ou(ou_ref):
                if not ou_ref:
                    return False
                try:
                    curr = ou_ref
                    if isinstance(ou_ref, int) and ou_ref > 0:
                        curr = self.env['operating.unit'].browse(ou_ref)
                    if not curr or not curr.exists():
                        return False
                    w_type = getattr(curr, 'work_unit_type', False)
                    if w_type in ('district_office', 'branch', 'sub_branch', 'regional_office', 'service_center'):
                        return True
                    name_str = str(getattr(curr, 'name', '') or '').lower()
                    code_str = str(getattr(curr, 'code', '') or '').lower()
                    return 'branch' in name_str or 'district' in name_str or 'branch' in code_str or 'district' in code_str
                except Exception:
                    return False

            def _get_ho_root_and_children(ou_ref):
                res = set()
                if not ou_ref:
                    return res
                curr = ou_ref
                if isinstance(ou_ref, int) and ou_ref > 0:
                    curr = self.env['operating.unit'].browse(ou_ref)
                if not curr or not curr.exists():
                    return res
                while curr.parent_unit and curr.parent_unit.exists() and not _is_district_or_branch_ou(curr.parent_unit):
                    curr = curr.parent_unit
                res.add(curr.id)
                frontier = [curr.id]
                while frontier:
                    children = self.env['operating.unit'].search([('parent_unit', 'in', frontier)])
                    new_ids = set(children.ids) - res
                    if not new_ids:
                        break
                    res.update(new_ids)
                    frontier = list(new_ids)
                return res

            hiring_ou = False
            if vac and hasattr(vac, 'operating_unit_id') and vac.operating_unit_id:
                hiring_ou = vac.operating_unit_id
            elif sel and getattr(sel, 'workunit_id', False):
                w_id = sel.workunit_id
                hiring_ou = self.env['operating.unit'].browse(w_id) if isinstance(w_id, int) else w_id
            elif sel and getattr(sel, 'job_location', False):
                ou = self.env['operating.unit'].search([('name', '=ilike', str(sel.job_location).strip())], limit=1)
                if ou:
                    hiring_ou = ou
            elif self.env.context.get('parent_operating_unit_id'):
                p_ou = self.env.context.get('parent_operating_unit_id')
                hiring_ou = self.env['operating.unit'].browse(p_ou) if isinstance(p_ou, int) else p_ou
            elif self.env.context.get('parent_workunit_id'):
                p_wu = self.env.context.get('parent_workunit_id')
                hiring_ou = self.env['operating.unit'].browse(p_wu) if isinstance(p_wu, int) else p_wu

            if hiring_ou and hiring_ou.exists():
                if not _is_district_or_branch_ou(hiring_ou):
                    ou_set.update(_get_ho_root_and_children(hiring_ou))
                else:
                    ou_set.add(hiring_ou.id)
                    parent = getattr(hiring_ou, 'parent_unit', False)
                    if parent and parent.exists():
                        ou_set.add(parent.id)
                    else:
                        district_name = getattr(hiring_ou, 'district', False)
                        if district_name and isinstance(district_name, str) and district_name.strip() and district_name.lower() not in ('false', 'none', 'n/a'):
                            dist_ou = self.env['operating.unit'].search([('name', '=ilike', district_name.strip())], limit=1)
                            if dist_ou and dist_ou.exists():
                                ou_set.add(dist_ou.id)

            # Responsible Person's Operating Unit (for both Head Office and District)
            if vac and getattr(vac, 'responsible', False) and vac.responsible and getattr(vac.responsible, 'default_operating_unit_id', False):
                ou_set.add(vac.responsible.default_operating_unit_id.id)
            if vac and getattr(vac, 'responsible_employee', False) and vac.responsible_employee and getattr(vac.responsible_employee, 'default_operating_unit_id', False):
                ou_set.add(vac.responsible_employee.default_operating_unit_id.id)
            if sel and getattr(sel, 'responsible_employee', False) and sel.responsible_employee and getattr(sel.responsible_employee, 'default_operating_unit_id', False):
                ou_set.add(sel.responsible_employee.default_operating_unit_id.id)
            if self.env.context.get('parent_responsible_id'):
                r_id = self.env.context.get('parent_responsible_id')
                emp = self.env['hr.employee'].browse(r_id) if isinstance(r_id, int) else r_id
                if emp and hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id:
                    ou_set.add(emp.default_operating_unit_id.id)

            if ou_set:
                employees = self.env['hr.employee'].search([
                    ('default_operating_unit_id', 'in', list(ou_set)),
                    ('active', '=', True),
                    ('user_id', '!=', False)
                ])
                user_ids = employees.mapped('user_id').ids
                if user_ids:
                    return [('id', 'in', user_ids)]

        # 2. Panel Member & Secretary: Strictly from Vacancy Responsible Officer's Work Unit (HR / Recruitment)
        elif role_val == 'secretary':
            resp_ou = False
            if vac and hasattr(vac, 'responsible') and vac.responsible and vac.responsible.default_operating_unit_id:
                resp_ou = vac.responsible.default_operating_unit_id.id
            elif self.env.context.get('parent_responsible_id'):
                r_id = self.env.context.get('parent_responsible_id')
                emp = self.env['hr.employee'].browse(r_id) if isinstance(r_id, int) else r_id
                if emp and hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id:
                    resp_ou = emp.default_operating_unit_id.id
            if not resp_ou:
                ou = self.env['operating.unit'].search([('name', 'ilike', 'Onboarding and Recruitment')], limit=1)
                if not ou:
                    ou = self.env['operating.unit'].search([('name', 'ilike', 'Recruitment')], limit=1)
                if ou:
                    resp_ou = ou.id
            if resp_ou:
                employees = self.env['hr.employee'].search([
                    ('default_operating_unit_id', '=', resp_ou),
                    ('active', '=', True),
                    ('user_id', '!=', False)
                ])
                user_ids = employees.mapped('user_id').ids
                if user_ids:
                    return [('id', 'in', user_ids)]

        # 3. Chairperson / Observer / Default: All active employees linked to users
        all_emps = self.env['hr.employee'].search([
            ('active', '=', True),
            ('user_id', '!=', False)
        ])
        user_ids = all_emps.mapped('user_id').ids
        return [('id', 'in', user_ids)] if user_ids else []

    operating_unit = fields.Char(string="Operating Unit", related="employee_name.employee_id.default_operating_unit_id.name")
    status = fields.Selection([("active", "Active"), ("unavailable", "Un Available")], string="Status", default="active")
    alternate_committee_member = fields.Many2one("res.users", string="Alternate Approver")
    alter_operating_unit = fields.Char(string="Alt. Operating Unit",
                                       related="alternate_committee_member.employee_id.default_operating_unit_id.name")
    is_mandatory = fields.Boolean(string="Mandatory?", default=True)
    digital_signature = fields.Binary(string="Digital Signature", copy=False)
    signed_on = fields.Datetime(string="Signed Date & Time", readonly=True, copy=False)
    approve = fields.Boolean(string="Approve", readonly=True)
    new_rec_del_id = fields.Many2one("new.internal.recruitment.selected", string="Internal Recruitment Selected Delegation Team")

    def action_sign_digitally(self):
        """Open the signature modal wizard for this committee member line, delegating to the selection minute."""
        self.ensure_one()
        user = self.employee_name or self.alternate_committee_member
        if not user:
            raise UserError(_("No user is assigned to this committee role."))

        if user != self.env.user and not self.env.is_superuser() and not self.env.user.has_group('base.group_system'):
            raise UserError(_(
                "Unauthorized Signature Access: The signature line for '%s' is strictly designated for '%s'. "
                "You are currently logged in as '%s'. Only '%s' can digitally sign this line."
            ) % (self.get_committee_role(), user.name, self.env.user.name, user.name))

        vac = False
        if self.new_rec_del_id:
            vac_id = self.new_rec_del_id.vacancy_id
            if isinstance(vac_id, int):
                vac = self.env['job.vacancy'].browse(vac_id)
            elif vac_id:
                vac = vac_id
            if (not vac or not vac.exists()) and self.new_rec_del_id.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', self.new_rec_del_id.vacancy_reference)], limit=1)

        if not vac or not vac.exists():
            raise UserError(_("No linked vacancy found for this committee delegation."))

        minute = self.env['recruitment.selection.minute'].search([('vacancy_id', '=', vac.id)], order='id desc', limit=1)
        if not minute:
            raise UserError(_("No selection committee minute found for this vacancy. Please generate/open the Digital Minute first."))

        sig_line = minute.committee_signature_ids.filtered(lambda s: s.user_id.id == user.id)
        if not sig_line:
            sig_line = minute.committee_signature_ids.filtered(lambda s: (s.role == self.role) or (s.role_label == self.role))
        if not sig_line:
            raise UserError(_("No corresponding minute signature assignment found for '%s'.") % user.name)

        return sig_line[0].action_sign_digitally()

    def get_signature_image(self):
        """Returns binary signature image, falling back to selection minute record if not directly set."""
        self.ensure_one()
        if self.digital_signature:
            return self.digital_signature
        user = self.employee_name or self.alternate_committee_member
        if user and self.new_rec_del_id:
            vac = False
            vac_id = self.new_rec_del_id.vacancy_id
            if isinstance(vac_id, int):
                vac = self.env['job.vacancy'].browse(vac_id)
            elif vac_id:
                vac = vac_id
            if (not vac or not vac.exists()) and self.new_rec_del_id.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', self.new_rec_del_id.vacancy_reference)], limit=1)
            if vac and vac.exists():
                minute = self.env['recruitment.selection.minute'].search([('vacancy_id', '=', vac.id)], order='id desc', limit=1)
                if minute:
                    sig = minute.committee_signature_ids.filtered(lambda s: s.user_id.id == user.id)
                    if sig:
                        return sig[0].digital_signature or sig[0].signature_img
        return False

    def get_committee_role(self):
        """Returns human-readable committee role."""
        self.ensure_one()
        if self.role:
            role_dict = dict(self._fields['role']._description_selection(self.env)) if hasattr(self._fields.get('role', None), '_description_selection') else {}
            return role_dict.get(self.role, self.role.replace('_', ' ').title() if isinstance(self.role, str) else self.role)
        user = self.employee_name or self.alternate_committee_member
        if user and self.new_rec_del_id:
            vac = False
            vac_id = self.new_rec_del_id.vacancy_id
            if isinstance(vac_id, int):
                vac = self.env['job.vacancy'].browse(vac_id)
            elif vac_id:
                vac = vac_id
            if (not vac or not vac.exists()) and self.new_rec_del_id.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', self.new_rec_del_id.vacancy_reference)], limit=1)
            if vac and vac.exists():
                if getattr(vac, 'chairperson_id', False) == user:
                    return "Chairperson"
                elif getattr(vac, 'panel_member_id', False) == user:
                    return "Panel Member"
                elif getattr(vac, 'secretary_id', False) == user:
                    return "Panel Member & Secretary"
                elif getattr(vac, 'observer_id', False) == user:
                    return "Labor Representative (Observer)"
        return "Committee Member"



class InternalRecruitmentSelectedCandidates(models.Model):
    _name = "new.internal.recruitment.selected.candidates"
    _inherit = ['mail.thread', 'mail.activity.mixin']

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'emp_position' in vals and vals['emp_position']:
                vals['emp_position'] = clean_job_position_name(vals['emp_position'])
        return super().create(vals_list)

    def write(self, vals):
        if 'emp_position' in vals and vals['emp_position']:
            vals['emp_position'] = clean_job_position_name(vals['emp_position'])
        return super().write(vals)
    _description = "New Internal Recruitment Selected Candidates"
    _order = "rank asc, weighted_score desc, id asc"

    rank = fields.Integer(string="Rank", default=1)
    emp_name = fields.Many2one("hr.employee", string="Name")
    active = fields.Boolean(default=True)

    def unlink(self):
        """ Soft delete: Archive records instead of removing from DB """
        for rec in self:
            rec.write({'active': False})
        return True


    active_leave_status = fields.Char(
        string="Leave Status",
        compute="_compute_leave_status",
        store=False,
        help="Cross-references the Time Off module. Shows leave type (Annual, Medical, Maternity, etc.) "
             "if the employee has an approved leave covering today's date.",
    )

    @api.depends('emp_name')
    def _compute_leave_status(self):
        today = fields.Date.context_today(self)
        for rec in self:
            emp = rec.emp_name
            if emp:
                leave = self.env['hr.leave'].search([
                    ('employee_id', '=', emp.id),
                    ('state', '=', 'validate'),
                    ('date_from', '<=', today),
                    ('date_to', '>=', today),
                ], limit=1)
                if leave:
                    rec.active_leave_status = leave.holiday_status_id.name if leave.holiday_status_id else _("On Leave")
                else:
                    rec.active_leave_status = _("Active")
            else:
                rec.active_leave_status = _("N/A")
    emp_grade = fields.Char(string="Grade")
    emp_position = fields.Char(string="Position", compute="_compute_employee_details", store=False)
    grade_id = fields.Integer(string="Grade Id")
    position_id = fields.Integer(string="Position Id")
    workunit_id = fields.Integer(string="Workunit Id")
    vacancy_id = fields.Integer(string="Vacancy ID")
    emp_category = fields.Char(string="Category")
    emp_type = fields.Char(string="Employment Type")
    emp_gender = fields.Char(string="Gender")
    current_work_unit = fields.Char(string="Current Location", compute="_compute_employee_details", store=False)
    current_department = fields.Char(string="Current Department", compute="_compute_employee_details", store=False)
    service_in_company = fields.Float(string="Service in Company")
    previous_experience = fields.Float(string="Previous Experience (Years)")
    banking_experience = fields.Float(string="Banking Experience (Years)")
    non_banking_experience = fields.Float(string="Non-Banking Experience (Years)")
    service_in_current_position = fields.Float(string="Service in Current Position (Years)")
    service_in_current_location = fields.Float(string="Service in Current Location (Years)")
    educational_qualification = fields.Char(string="Educational Qualification")
    cgpa = fields.Float(string="CGPA")
    relevant_experience = fields.Float(string="Relevant Experience")
    supervisory_experience = fields.Float(string="Supervisory Experience")
    last_promotion = fields.Float(string="Months since last Promotion")
    pms_score = fields.Float(
        string="PMS Score",
        store=True,
        help="Pre-filled from the employee's active contract PMS score. Can be manually overridden by HR."
    )
    preferred_location = fields.Char(string="Preferred Location")
    assigned_work_unit_id = fields.Many2one(
        'operating.unit',
        string="Hiring Work Unit",
        compute="_compute_assigned_work_unit_id",
        store=True,
        readonly=False,
        help="The specific hiring work unit/branch assigned to this candidate for ranking and appointment."
    )
    allowed_hiring_operating_unit_ids = fields.Many2many(
        'operating.unit',
        string="Allowed Hiring Work Units",
        compute="_compute_allowed_hiring_work_units"
    )

    @api.depends('new_int_sel_cand', 'new_int_sel_cand.vacancy_id', 'vacancy_id')
    def _compute_allowed_hiring_work_units(self):
        for rec in self:
            vac = rec._get_parent_vacancy()
            if vac and vac.exists():
                rec.allowed_hiring_operating_unit_ids = vac.get_hiring_operating_units()
            elif rec.new_int_sel_cand and rec.new_int_sel_cand.allowed_hiring_operating_unit_ids:
                rec.allowed_hiring_operating_unit_ids = rec.new_int_sel_cand.allowed_hiring_operating_unit_ids
            else:
                rec.allowed_hiring_operating_unit_ids = self.env['operating.unit']

    @api.depends('preferred_location', 'emp_name', 'new_int_sel_cand', 'vacancy_id')
    def _compute_assigned_work_unit_id(self):
        for rec in self:
            if rec.assigned_work_unit_id:
                continue
            vac = rec._get_parent_vacancy()
            allowed = vac.get_hiring_operating_units() if vac and vac.exists() else self.env['operating.unit']
            chosen_ou = False

            # 1. Lookup from employee.recruitment.available (Internal Job Position preferences)
            if rec.emp_name and 'employee.recruitment.available' in self.env:
                era_domain = [
                    '|',
                    ('employee_id', '=', rec.emp_name.id),
                    ('employee_user_id', '=', rec.emp_name.user_id.id if rec.emp_name.user_id else 0),
                ]
                if vac and vac.exists():
                    era_domain = ['&'] + era_domain + [
                        '|',
                        ('vacancy_id', '=', vac.id),
                        ('job_vacancy_id', '=', vac.id),
                    ]
                era = self.env['employee.recruitment.available'].sudo().search(era_domain, order='id desc', limit=1)
                if era:
                    if era.preference_1_work_unit_id:
                        chosen_ou = era.preference_1_work_unit_id
                    elif getattr(era, 'preferred_location', False):
                        pref_loc = str(era.preferred_location).strip()
                        if pref_loc.isdigit():
                            ou_by_id = self.env['operating.unit'].sudo().browse(int(pref_loc))
                            if ou_by_id.exists():
                                chosen_ou = ou_by_id
                        elif allowed:
                            matched = allowed.filtered(lambda u: u.name and u.name.strip().lower() == pref_loc.lower())
                            if matched:
                                chosen_ou = matched[0]

            # 2. Check candidate attempt target_work_unit_id if exists in assessment_system
            if not chosen_ou and rec.emp_name and 'exam.candidate.attempt' in self.env:
                attempt = self.env['exam.candidate.attempt'].sudo().search([
                    ('employee_id', '=', rec.emp_name.id),
                    ('vacancy_id', '=', vac.id if vac else False),
                ], order='id desc', limit=1)
                if attempt and getattr(attempt, 'target_work_unit_id', False):
                    chosen_ou = attempt.target_work_unit_id

            # 3. Match preferred_location string against allowed operating units
            if not chosen_ou and rec.preferred_location and allowed:
                pref_clean = str(rec.preferred_location).strip().lower()
                matched = allowed.filtered(lambda u: u.name and u.name.strip().lower() == pref_clean)
                if matched:
                    chosen_ou = matched[0]
                else:
                    ou_search = self.env['operating.unit'].sudo().search([('name', '=ilike', str(rec.preferred_location).strip())], limit=1)
                    if ou_search and ou_search in allowed:
                        chosen_ou = ou_search

            # 4. If vacancy has only 1 hiring work unit, default to it
            if not chosen_ou and allowed and len(allowed) == 1:
                chosen_ou = allowed[0]

            rec.assigned_work_unit_id = chosen_ou or False

    @api.onchange('assigned_work_unit_id')
    def _onchange_assigned_work_unit_id(self):
        if self.assigned_work_unit_id:
            self.preferred_location = self.assigned_work_unit_id.name
    written_warning = fields.Float(string="Months since Written Warning")
    demoted = fields.Boolean(string='Demoted Employee', default=False)
    written_exam_score = fields.Float(string="Written Exam Score")
    interview_score = fields.Float(string="Interview Score")
    supervisor_recommendation_score = fields.Float(string="Supervisor Recommendation Score", default=0.0)

    @api.constrains('supervisor_recommendation_score')
    def _check_supervisor_recommendation_score(self):
        for rec in self:
            if rec.supervisor_recommendation_score < 0.0 or rec.supervisor_recommendation_score > 100.0:
                raise ValidationError(_("Supervisor Recommendation Score must be between 0 and 100% (non-negative)."))
    supervisor_remarks = fields.Text(string="Supervisor Recommendation Remarks")
    notified_by_user_id = fields.Many2one('res.users', string="Notified By HR User")
    application_date = fields.Date(
        string="Application Date",
        compute="_compute_application_date",
        store=True,
        readonly=False,
    )
    app_date_score = fields.Float(string="App Date Score", default=0.0)
    experience_score = fields.Float(string="Experience Score", default=0.0)
    location_score = fields.Float(string="Location Score", default=0.0)

    def _find_application_date(self):
        """Lookup candidate application date from linked transfer request, vacancy application, or fallback."""
        self.ensure_one()
        if self.transfer_request_id and self.transfer_request_id.request_date:
            return self.transfer_request_id.request_date

        emp = self.emp_name
        if not emp:
            return self.create_date.date() if self.create_date else fields.Date.context_today(self)

        vac_id = self.vacancy_id or (self.new_int_sel_cand.vacancy_id if self.new_int_sel_cand else False)

        # 1. Search employee.transfer.request targeted for this vacancy
        if vac_id and 'employee.transfer.request' in self.env:
            tr = self.env['employee.transfer.request'].search([
                ('employee_id', '=', emp.id),
                ('target_vacancy_id', '=', vac_id)
            ], order='id desc', limit=1)
            if tr and tr.request_date:
                self.transfer_request_id = tr.id
                return tr.request_date

        # 2. Search any active/submitted employee.transfer.request for this employee
        if 'employee.transfer.request' in self.env:
            tr = self.env['employee.transfer.request'].search([
                ('employee_id', '=', emp.id),
                ('state', 'not in', ('draft', 'withdrawn', 'refused'))
            ], order='request_date desc, id desc', limit=1)
            if tr and tr.request_date:
                self.transfer_request_id = tr.id
                return tr.request_date

        # 3. Search employee.recruitment.available (when applied via portal/dashboard)
        if 'employee.recruitment.available' in self.env:
            era_domain = [('employee_id', '=', emp.id)]
            if vac_id:
                era_domain.append(('vacancy_id', '=', vac_id))
            era = self.env['employee.recruitment.available'].search(era_domain, order='create_date desc, id desc', limit=1)
            if era and era.create_date:
                return era.create_date.date()

        # 4. Fallback to candidate creation date
        return self.create_date.date() if self.create_date else fields.Date.context_today(self)

    @api.depends('create_date', 'emp_name', 'transfer_request_id')
    def _compute_application_date(self):
        for rec in self:
            if not rec.application_date:
                rec.application_date = rec._find_application_date()

    # pms_score = fields.Float(string="PMS Score")
    weighted_score = fields.Float(string="Weighted Score")
    rank = fields.Integer(string="Rank", default=0)
    # selection_type = fields.Char(string="Selection Type")
    exam_notified =fields.Char(string="exam_notified")
    interview_notified = fields.Char(string="interview_notified")
    decision_notified = fields.Char(string="decision_notified")
    selection_type = fields.Selection([
        ('pending', 'Pending Evaluation'),
        ('shortlisted', 'Shortlisted'),
        ('exam', 'Selected for Exam'),
        ('interview', 'Selected for Interview'),
        ('selected', 'Selected to hire'),
        ('reserve', 'Reserved'),
        ('rejected', 'Disqualified')
    ], string="Result", default='pending')
    remarks = fields.Char(string="Remarks")
    select_flag = fields.Boolean(string="Select",default=True)
    new_int_sel_cand = fields.Many2one("new.internal.recruitment.selected", string="Selected candidates for Recruitment")
    transfer_request_id = fields.Many2one(
        "employee.transfer.request",
        string="Lateral Transfer Request",
        ondelete="cascade",
        index=True,
    )

    promotion_type = fields.Selection([
        ('same_unit', 'Same Work Unit'),
        ('diff_unit', 'Different Work Unit')
    ], string="Promotion Type", compute="_compute_promotion_type", store=True)

    promotion_status = fields.Selection([
        ('draft', 'Draft'),
        ('pending_release', 'Pending Promotion'),
        ('promoted', 'Done'),
        ('released', 'Done')
    ], string="Promotion Status", default='draft')

    is_lateral_transfer = fields.Boolean(
        string="Is Lateral Transfer",
        compute="_compute_is_lateral_transfer",
        store=True,
    )
    transfer_type = fields.Selection([
        ('same_unit', 'Same Work Unit'),
        ('diff_unit', 'Different Work Unit'),
    ], string="Transfer Type", compute="_compute_transfer_type", store=True)

    transfer_status = fields.Selection([
        ('draft', 'Draft'),
        ('pending_release', 'Pending Transfer'),
        ('transferred', 'Done'),
        ('released', 'Done')
    ], string="Transfer Status", default='draft')

    transfer_ref_no = fields.Char(string="Transfer Ref No", compute="_compute_transfer_ref_no", store=True, readonly=False)

    @api.depends('new_int_sel_cand', 'new_int_sel_cand.is_lateral_transfer', 'new_int_sel_cand.vacancy_reference')
    def _compute_is_lateral_transfer(self):
        for rec in self:
            parent_rec = rec.new_int_sel_cand
            if parent_rec and hasattr(parent_rec, 'is_lateral_transfer'):
                rec.is_lateral_transfer = bool(parent_rec.is_lateral_transfer)
            elif parent_rec and parent_rec.vacancy_reference:
                rec.is_lateral_transfer = bool('LAT' in str(parent_rec.vacancy_reference).upper())
            else:
                rec.is_lateral_transfer = False

    @api.depends('transfer_letter_id', 'transfer_letter_id.name', 'promotion_ref_no')
    def _compute_transfer_ref_no(self):
        for rec in self:
            if rec.transfer_letter_id and rec.transfer_letter_id.name:
                rec.transfer_ref_no = rec.transfer_letter_id.name.replace('TMD', 'POMD').lstrip('-')
            elif rec.promotion_ref_no and ('POMD' in rec.promotion_ref_no or 'TMD' in rec.promotion_ref_no or 'TRANS' in rec.promotion_ref_no or 'LAT' in rec.promotion_ref_no):
                rec.transfer_ref_no = rec.promotion_ref_no.replace('TMD', 'POMD').lstrip('-')
            else:
                rec.transfer_ref_no = False

    @api.depends(
        'assigned_work_unit_id', 'new_int_sel_cand.workunit_id', 'new_int_sel_cand.job_location',
        'emp_name', 'emp_name.default_operating_unit_id',
        'acceptance_status'
    )
    def _compute_transfer_type(self):
        for rec in self:
            cand_unit = rec.get_current_work_unit_name()
            if not cand_unit and rec.emp_name and getattr(rec.emp_name, 'default_operating_unit_id', False):
                cand_unit = rec.emp_name.default_operating_unit_id.name or ''
            cand_unit = (cand_unit or '').strip().lower()

            target_unit = rec.get_target_work_unit_name()
            if not target_unit and rec.new_int_sel_cand and rec.new_int_sel_cand.job_location:
                target_unit = rec.new_int_sel_cand.job_location or ''
            target_unit = (target_unit or '').strip().lower()

            if cand_unit and target_unit and cand_unit != target_unit:
                rec.transfer_type = 'diff_unit'
            else:
                rec.transfer_type = 'same_unit'

            if rec.acceptance_status == 'accepted':
                if rec.transfer_type == 'same_unit':
                    rec.transfer_status = 'transferred'
                elif rec.transfer_type == 'diff_unit' and rec.transfer_status not in ('transferred', 'released'):
                    rec.transfer_status = 'pending_release'
            elif rec.acceptance_status == 'rejected':
                rec.transfer_status = 'draft'
            elif not rec.transfer_status:
                rec.transfer_status = 'draft'

    coach_id = fields.Many2one("hr.employee", string="Coach / Manager", compute="_compute_coach_id", store=True, readonly=False)
    release_date = fields.Date(string="Release Date")
    release_remarks = fields.Text(string="Release Remarks")
    release_handover = fields.Selection([
        ('completed', 'Handover Completed'),
        ('pending', 'Pending Handover')
    ], string="Handover Status")

    acceptance_status = fields.Selection([
        ('pending', 'Pending Response'),
        ('accepted', 'Accepted'),
        ('rejected', 'Declined')
    ], string="Offer Acceptance Status", default='pending')
    acceptance_date = fields.Date(string="Response Date")
    deadline_date = fields.Date(
        string="Response Deadline",
        compute="_compute_deadline_date",
        store=True,
        readonly=False,
        help="Date by which candidate must respond before offer auto-expires."
    )
    rejection_reason = fields.Text(string="Reason for Declining")

    @api.depends('selection_type', 'create_date')
    def _compute_deadline_date(self):
        days = int(self.env['ir.config_parameter'].sudo().get_param('custom_recruitment.internal_offer_deadline_days', '5'))
        today = fields.Date.today()
        for rec in self:
            if not rec.deadline_date or rec.deadline_date <= today:
                base_d = rec.create_date.date() if rec.create_date else today
                rec.deadline_date = base_d + timedelta(days=days)

    def _check_current_user_is_candidate(self):
        """
        Validates that only the selected candidate employee themselves can accept or decline this offer.
        Throws a validation error if any other employee, manager, or HR user attempts to respond on their behalf.
        """
        if self.env.context.get('skip_candidate_check'):
            return
        current_user = self.env.user
        current_emp = current_user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', current_user.id)], limit=1)
        for rec in self:
            cand_emp = getattr(rec, 'emp_name', False)
            if not cand_emp:
                continue
            is_candidate = bool(
                (cand_emp.user_id and cand_emp.user_id.id == current_user.id) or
                (current_emp and current_emp.id == cand_emp.id) or
                (hasattr(current_user, 'employee_ids') and cand_emp in current_user.employee_ids)
            )
            if not is_candidate:
                raise ValidationError(_(
                    "Permission Denied: You cannot accept or decline this offer on behalf of '%s'. "
                    "Only the selected employee (%s) can accept or decline their own promotion/transfer offer."
                ) % (cand_emp.name, cand_emp.name))

    def _resolve_target_movement_details(self):
        """Resolve destination operating unit, job position, grade, movement type,
        and vacancy reference for this candidate without altering employee records."""
        self.ensure_one()
        cand = self
        emp = cand.emp_name
        parent_rec = cand.new_int_sel_cand
        vac = False
        if parent_rec and getattr(parent_rec, 'vacancy_id', False):
            vac_id = parent_rec.vacancy_id if isinstance(parent_rec.vacancy_id, int) else parent_rec.vacancy_id.id
            vac = self.env['job.vacancy'].browse(vac_id)
        if not vac and getattr(cand, 'vacancy_id', False):
            vac_id = cand.vacancy_id if isinstance(cand.vacancy_id, int) else cand.vacancy_id.id
            vac = self.env['job.vacancy'].browse(vac_id)
        if not vac and parent_rec and getattr(parent_rec, 'vacancy_reference', False):
            vac = self.env['job.vacancy'].search([('reference', '=', parent_rec.vacancy_reference)], limit=1)

        is_lat = bool(
            getattr(cand, 'is_lateral_transfer', False)
            or (parent_rec and (getattr(parent_rec, 'is_lateral_transfer', False) or 'LAT' in (getattr(parent_rec, 'vacancy_reference', '') or '').upper()))
            or (vac and vac.exists() and (getattr(vac, 'is_lateral_transfer', False) or getattr(vac, 'internal_movement_type', False) in ('lateral', 'transfer')))
            or (cand.transfer_type == 'same_unit')
        )

        if getattr(cand, 'transfer_request_id', False) and cand.transfer_request_id:
            tr = cand.transfer_request_id.sudo()
            target_ou = tr.target_operating_unit_id or tr.requested_operating_unit_id
            job_pos = tr.target_job_position_id or (emp.job_position if emp and emp.job_position else (emp.job_id if emp else False))
            grade_rec = tr.target_job_grade_id or tr.current_job_grade_id
            vac_ref = tr.name or (parent_rec.vacancy_reference if parent_rec else False)
        else:
            job_pos = (parent_rec.job_position if parent_rec and parent_rec.job_position else False) or (vac.job_position if vac and vac.exists() and vac.job_position else False)
            grade_val = (parent_rec.job_grade if parent_rec and hasattr(parent_rec, 'job_grade') else False) or getattr(parent_rec, 'job_grade_id', False) or (vac.job_grade if vac and vac.exists() else False) or (job_pos.grade if job_pos and getattr(job_pos, 'grade', False) else False)
            grade_rec = False
            if grade_val:
                if hasattr(grade_val, 'id'):
                    grade_rec = grade_val
                elif isinstance(grade_val, int):
                    grade_rec = self.env['employee.grade'].browse(grade_val)
                else:
                    g_str = _format_clean_text(grade_val)
                    if g_str and str(g_str).strip().isdigit():
                        grade_rec = self.env['employee.grade'].browse(int(str(g_str).strip()))
                    elif g_str:
                        grade_rec = self.env['employee.grade'].search([
                            '|', ('grade_name', '=ilike', str(g_str).strip()), ('grade_code', '=ilike', str(g_str).strip())
                        ], limit=1)
            target_ou = cand.assigned_work_unit_id
            if not target_ou and cand.preferred_location:
                target_ou = self.env['operating.unit'].sudo().search([('name', '=ilike', cand.preferred_location.strip())], limit=1)
            if not target_ou and vac and vac.exists() and vac.operating_unit_id:
                target_ou = vac.operating_unit_id
            if not target_ou and parent_rec and hasattr(parent_rec, 'operating_unit_id') and parent_rec.operating_unit_id:
                target_ou = parent_rec.operating_unit_id
            if not target_ou and emp:
                target_ou = emp.default_operating_unit_id
            vac_ref = (vac.reference if vac and vac.exists() else False) or (parent_rec.vacancy_reference if parent_rec else False)

        old_grade_id = emp.job_grade.id if emp and emp.job_grade else False
        new_grade_id = grade_rec.id if grade_rec and grade_rec.exists() else old_grade_id
        old_pos_id = emp.job_position.id if emp and emp.job_position else (emp.job_id.id if emp and emp.job_id else False)
        new_pos_id = job_pos.id if job_pos else old_pos_id
        old_ou_id = emp.default_operating_unit_id.id if emp and emp.default_operating_unit_id else False
        new_ou_id = target_ou.id if target_ou else old_ou_id

        grade_changed = bool(old_grade_id and new_grade_id and old_grade_id != new_grade_id)
        pos_changed = bool(old_pos_id != new_pos_id)
        ou_changed = bool(old_ou_id != new_ou_id)

        if grade_changed and not is_lat:
            movement_type = 'promotion'
        elif not pos_changed and not grade_changed and ou_changed:
            movement_type = 'transfer'
        elif is_lat or pos_changed:
            movement_type = 'lateral_transfer'
        else:
            movement_type = 'promotion' if not is_lat else 'transfer'

        return {
            'vac': vac,
            'is_lat': is_lat,
            'target_ou': target_ou,
            'job_pos': job_pos,
            'grade_rec': grade_rec,
            'movement_type': movement_type,
            'vac_ref': vac_ref or f"CAND-{cand.id}",
        }

    def _apply_preliminary_assignment(self):
        """Updates the employee's preliminary Operating Unit, Position, and Grade upon selection
        for cross-unit promotion/transfer without altering official assignment, salary, or history."""
        for cand in self:
            emp = cand.emp_name
            if not emp or not hasattr(emp, '_set_preliminary_assignment'):
                continue
            details = cand._resolve_target_movement_details()
            emp._set_preliminary_assignment(
                operating_unit=details['target_ou'],
                job_position=details['job_pos'],
                job_grade=details['grade_rec'],
                movement_type=details['movement_type'],
                selection_date=fields.Date.context_today(cand),
                source_model=cand._name,
                source_ref=details['vac_ref'],
            )
            if getattr(cand, 'transfer_request_id', False) and cand.transfer_request_id:
                tr = cand.transfer_request_id.sudo()
                if tr.state not in ('transferred', 'pending_release', 'rejected', 'withdrawn', 'refused'):
                    tr.with_context(skip_transfer_write_check=True).write({'state': 'pending_release'})
        return True

    def _apply_same_unit_movement(self):
        """Executes position, grade, and contract updates for candidates within the same Operating Unit.
        Called automatically on offer acceptance or when HR clicks Complete Transfer / Promote Selected Employees.
        """
        for cand in self:
            emp = cand.emp_name
            if not emp:
                continue
            old_ou = emp.default_operating_unit_id
            old_job = (emp.job_position if hasattr(emp, 'job_position') and emp.job_position else False) or emp.job_id
            parent_rec = cand.new_int_sel_cand
            vac = False
            if parent_rec and getattr(parent_rec, 'vacancy_id', False):
                vac_id = parent_rec.vacancy_id if isinstance(parent_rec.vacancy_id, int) else parent_rec.vacancy_id.id
                vac = self.env['job.vacancy'].browse(vac_id)
            if not vac and getattr(cand, 'vacancy_id', False):
                vac_id = cand.vacancy_id if isinstance(cand.vacancy_id, int) else cand.vacancy_id.id
                vac = self.env['job.vacancy'].browse(vac_id)

            is_lat = bool(
                getattr(cand, 'is_lateral_transfer', False)
                or (parent_rec and (getattr(parent_rec, 'is_lateral_transfer', False) or 'LAT' in (getattr(parent_rec, 'vacancy_reference', '') or '').upper()))
                or (vac and (getattr(vac, 'is_lateral_transfer', False) or getattr(vac, 'internal_movement_type', False) in ('lateral', 'transfer')))
                or (cand.transfer_type == 'same_unit')
            )

            job_pos = (parent_rec.job_position if parent_rec and parent_rec.job_position else False) or (vac.job_position if vac and vac.exists() and vac.job_position else False)
            grade_val = (parent_rec.job_grade if parent_rec and hasattr(parent_rec, 'job_grade') else False) or getattr(parent_rec, 'job_grade_id', False) or (vac.job_grade if vac and vac.exists() else False) or (job_pos.grade if job_pos and getattr(job_pos, 'grade', False) else False)

            grade_rec = False
            if grade_val:
                if hasattr(grade_val, 'id'):
                    grade_rec = grade_val
                elif isinstance(grade_val, int):
                    grade_rec = self.env['employee.grade'].browse(grade_val)
                else:
                    g_str = _format_clean_text(grade_val)
                    if g_str and str(g_str).strip().isdigit():
                        grade_rec = self.env['employee.grade'].browse(int(str(g_str).strip()))
                    elif g_str:
                        grade_rec = self.env['employee.grade'].search([
                            '|', ('grade_name', '=ilike', str(g_str).strip()), ('grade_code', '=ilike', str(g_str).strip())
                        ], limit=1)

            target_ou = cand.assigned_work_unit_id or (vac.operating_unit_id if vac and vac.exists() and vac.operating_unit_id else False) or (parent_rec.operating_unit_id if parent_rec and hasattr(parent_rec, 'operating_unit_id') and parent_rec.operating_unit_id else False) or emp.default_operating_unit_id
            vals = {}
            if target_ou:
                if hasattr(emp, 'default_operating_unit_id'):
                    vals['default_operating_unit_id'] = target_ou.id
                if hasattr(emp, 'operating_unit_id'):
                    vals['operating_unit_id'] = target_ou.id

            if job_pos:
                if hasattr(emp, 'job_id'):
                    vals['job_id'] = job_pos.id
                if hasattr(emp, 'job_position'):
                    vals['job_position'] = job_pos.id
                if hasattr(emp, 'job_name'):
                    vals['job_name'] = job_pos.name

            if target_ou:
                dept, new_mgr = emp._resolve_workunit_manager_and_department(target_ou, job_pos or emp.job_id, emp) if hasattr(emp, '_resolve_workunit_manager_and_department') else (False, False)
                if not dept and getattr(target_ou, 'department', False):
                    dept = target_ou.department
                if not dept and job_pos and getattr(job_pos, 'department_id', False):
                    dept = job_pos.department_id
                if dept and hasattr(emp, 'department_id'):
                    vals['department_id'] = dept.id
                if not new_mgr:
                    new_mgr = target_ou.manager_id if getattr(target_ou, 'manager_id', False) else (job_pos.department_id.manager_id if job_pos and getattr(job_pos, 'department_id', False) and getattr(job_pos.department_id, 'manager_id', False) else False)
                if new_mgr and new_mgr.id != emp.id:
                    if hasattr(emp, 'coach_id'):
                        vals['coach_id'] = new_mgr.id
                    if hasattr(emp, 'parent_id'):
                        vals['parent_id'] = new_mgr.id
                    if hasattr(emp, 'planning_parent_id'):
                        vals['planning_parent_id'] = new_mgr.id
            elif job_pos and hasattr(emp, 'department_id') and getattr(job_pos, 'department_id', False):
                vals['department_id'] = job_pos.department_id.id

            if grade_rec and grade_rec.exists():
                if hasattr(emp, 'job_grade'):
                    vals['job_grade'] = grade_rec.id
                if hasattr(emp, 'grade'):
                    vals['grade'] = grade_rec.id
                if hasattr(emp, 'emp_grade'):
                    vals['emp_grade'] = grade_rec.grade_name or str(grade_val)
            elif grade_val and hasattr(emp, 'emp_grade'):
                vals['emp_grade'] = str(grade_val)

            old_grade_id = emp.job_grade.id if emp.job_grade else False
            new_grade_id = grade_rec.id if grade_rec and grade_rec.exists() else old_grade_id
            old_pos_id = emp.job_position.id if emp.job_position else (emp.job_id.id if emp.job_id else False)
            new_pos_id = job_pos.id if job_pos else old_pos_id
            old_ou_id = emp.default_operating_unit_id.id if emp.default_operating_unit_id else False
            new_ou_id = target_ou.id if target_ou else old_ou_id

            grade_changed = bool(old_grade_id and new_grade_id and old_grade_id != new_grade_id)
            pos_changed = bool(old_pos_id != new_pos_id)
            ou_changed = bool(old_ou_id != new_ou_id)

            if grade_changed:
                determined_movement = 'promotion'
            elif not pos_changed and ou_changed:
                determined_movement = 'transfer'
            elif pos_changed:
                determined_movement = 'lateral_transfer'
            else:
                determined_movement = 'transfer' if ou_changed else 'lateral_transfer'

            determined_change_reason = 'transfer' if determined_movement in ('transfer', 'lateral_transfer') else determined_movement
            if hasattr(emp, 'movement_status') and emp.movement_status == 'pending_release':
                vals.update({
                    'movement_status': 'none',
                    'preliminary_operating_unit_id': False,
                    'preliminary_job_position_id': False,
                    'preliminary_job_grade_id': False,
                    'preliminary_movement_type': False,
                    'preliminary_selection_date': False,
                    'preliminary_source_model': False,
                    'preliminary_source_ref': False,
                })
            eff_date = cand.promotion_date or fields.Date.context_today(self)
            if vals:
                emp.sudo().with_context(
                    job_history_reason=determined_movement,
                    reason_for_movement=determined_movement,
                    reason_for_change=determined_change_reason,
                    movement_effective_date=eff_date,
                    movement_new_wage=(cand.promoted_salary if not is_lat and cand.promoted_salary and cand.promoted_salary > 0 else False),
                ).write(vals)

            # Update salary, job position & grade on hr.version & contract
            v_vals = {}
            if cand.promoted_salary and cand.promoted_salary > 0:
                v_vals['wage'] = cand.promoted_salary
                if 'salary' in self.env['hr.version']._fields:
                    v_vals['salary'] = cand.promoted_salary
            if job_pos:
                v_vals['job_id'] = job_pos.id
            if grade_rec and grade_rec.exists() and 'job_grade' in self.env['hr.version']._fields:
                v_vals['job_grade'] = grade_rec.id
            if target_ou and 'operating_unit_id' in self.env['hr.version']._fields:
                v_vals['operating_unit_id'] = target_ou.id
            if vals.get('department_id') and 'department_id' in self.env['hr.version']._fields:
                v_vals['department_id'] = vals['department_id']

            if v_vals:
                w_ctx = {
                    'wage_history_source': 'promotion' if not is_lat else 'workflow',
                    'wage_history_effective_date': eff_date,
                    'wage_history_reason': 'Internal Promotion / Movement',
                }
                if hasattr(emp, 'version_id') and emp.version_id:
                    try:
                        emp.version_id.with_context(**w_ctx).sudo().write(v_vals)
                    except Exception as e:
                        _logger.warning("Could not update version_id on same unit movement: %s", e)
                elif 'hr.version' in self.env:
                    ver = self.env['hr.version'].sudo().search([('employee_id', '=', emp.id)], limit=1)
                    if ver:
                        try:
                            ver.with_context(**w_ctx).write(v_vals)
                        except Exception as e:
                            _logger.warning("Could not update hr.version on same unit movement: %s", e)

            if hasattr(emp, 'contract_id') and emp.contract_id:
                c_vals = {}
                if cand.promoted_salary and cand.promoted_salary > 0:
                    c_vals['wage'] = cand.promoted_salary
                if job_pos:
                    c_vals['job_id'] = job_pos.id
                if c_vals:
                    try:
                        emp.contract_id.sudo().write(c_vals)
                    except Exception as e:
                        _logger.warning("Could not update contract wage: %s", e)

            # Log department.history (deduped)
            today = eff_date
            if 'department.history' in self.env:
                try:
                    dh_job_id = job_pos.id if job_pos else (emp.job_id.id if emp.job_id else False)
                    dh_grade_id = grade_rec.id if grade_rec and grade_rec.exists() else (emp.job_grade.id if hasattr(emp, 'job_grade') and emp.job_grade else False)
                    dh_ou_id = emp.default_operating_unit_id.id if emp.default_operating_unit_id else False
                    existing_dh = self.env['department.history'].sudo().search([
                        ('employee_id', '=', emp.id),
                        ('new_job_title', '=', dh_job_id),
                        ('job_grade', '=', dh_grade_id),
                        ('job_history_start_date', '=', today),
                        ('operating_unit', '=', dh_ou_id),
                    ], limit=1)
                    if not existing_dh:
                        self.env['department.history'].sudo().create({
                            'employee_id': emp.id,
                            'employee_name': emp.name,
                            'new_job_title': dh_job_id,
                            'job_grade': dh_grade_id,
                            'job_history_start_date': today,
                            'reason': _('Lateral Transfer via Internal Recruitment') if is_lat else _('Promotion via Internal Recruitment'),
                            'operating_unit': dh_ou_id,
                        })
                except Exception as e:
                    _logger.warning("Failed to create department.history: %s", e)

            cand.sudo().write({
                'transfer_status': 'transferred' if is_lat else cand.transfer_status,
                'promotion_status': 'promoted',
            })
            _update_pbms_and_operating_unit_counts(
                self.env,
                emp.default_operating_unit_id or emp.operating_unit_id,
                job_pos or emp.job_position or emp.job_id,
                count=1,
                old_ou=old_ou,
                old_job=old_job,
            )
        return True

    def _sync_employee_available_status(self, status_label, rejection_reason=False):
        """Syncs application_status (and optional rejection_reason) to matching employee.recruitment.available rows."""
        ERA = self.env['employee.recruitment.available'].sudo()
        for rec in self:
            if not rec.emp_name:
                continue
            parent = rec.new_int_sel_cand
            vac_id = (parent.vacancy_id if parent else False) or getattr(rec, 'vacancy_id', False)
            vac_ref = (parent.vacancy_reference if parent else False) or getattr(rec, 'vacancy_reference', False)
            domain = [('employee_id', '=', rec.emp_name.id)]
            if vac_id and vac_ref:
                domain.extend(['|', ('vacancy_id', '=', vac_id), ('vacancy_reference', '=', vac_ref)])
            elif vac_id:
                domain.append(('vacancy_id', '=', vac_id))
            elif vac_ref:
                domain.append(('vacancy_reference', '=', vac_ref))
            else:
                continue
            eras = ERA.search(domain)
            if eras:
                vals = {'application_status': status_label}
                if rejection_reason:
                    vals['rejection_reason'] = rejection_reason
                eras.write(vals)

    def _mark_offer_activities_done(self):
        """Marks pending offer-response To-Do activities for this candidate as done."""
        Activity = self.env['mail.activity'].sudo()
        for rec in self:
            acts = Activity.search([
                ('res_model', '=', 'new.internal.recruitment.selected.candidates'),
                ('res_id', '=', rec.id),
                ('summary', 'ilike', 'Respond to'),
            ])
            if rec.emp_name and rec.emp_name.user_id:
                acts |= Activity.search([
                    ('res_model', '=', 'hr.employee'),
                    ('res_id', '=', rec.emp_name.id),
                    ('user_id', '=', rec.emp_name.user_id.id),
                    ('summary', 'ilike', 'Respond to'),
                ])
            if acts:
                try:
                    acts.action_done()
                except Exception:
                    acts.unlink()

    def action_open_offer_response_wizard(self):
        """Opens the interactive Offer Response Wizard (Accept or Decline) for the selected candidate."""
        self.ensure_one()
        self._check_current_user_is_candidate()
        is_lat = bool(self.is_lateral_transfer or (self.new_int_sel_cand and self.new_int_sel_cand.is_lateral_transfer))
        return {
            'name': _('Respond to Transfer Offer') if is_lat else _('Respond to Promotion Offer'),
            'type': 'ir.actions.act_window',
            'res_model': 'internal.selection.decline.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_candidate_id': self.id,
                'default_response_action': 'accept',
                'default_promotion_response_action': 'accept',
            }
        }

    def action_accept_promotion(self):
        """Candidate accepts the promotion/transfer offer."""
        self._check_current_user_is_candidate()
        for rec in self:
            if rec.acceptance_status == 'accepted':
                continue
            is_lat = rec.is_lateral_transfer or (rec.new_int_sel_cand and rec.new_int_sel_cand.is_lateral_transfer)
            cand_unit = (rec.get_current_work_unit_name() or (rec.emp_name.default_operating_unit_id.name if rec.emp_name and rec.emp_name.default_operating_unit_id else '')).strip().lower()
            target_unit = (rec.get_target_work_unit_name() or '').strip().lower()
            is_same = bool(cand_unit and target_unit and cand_unit == target_unit) or (
                (rec.transfer_type == 'same_unit') if is_lat else (rec.promotion_type == 'same_unit')
            )
            new_trans_status = 'transferred' if is_same else 'pending_release'
            new_prom_status = 'promoted' if is_same else 'pending_release'
            rec.write({
                'acceptance_status': 'accepted',
                'acceptance_date': fields.Date.context_today(self),
                'transfer_status': new_trans_status,
                'promotion_status': new_prom_status,
            })
            rec._sync_employee_available_status('Offer Accepted')
            rec._mark_offer_activities_done()
            if is_same:
                try:
                    rec._apply_same_unit_movement()
                except Exception as e:
                    _logger.warning("Could not auto-apply same unit movement on offer accept: %s", e)
            emp_name = rec.emp_name.name if rec.emp_name else _('Candidate')
            parent_rec = rec.new_int_sel_cand
            if parent_rec:
                parent_rec.message_post(
                    body=_("<b>Offer Accepted:</b> Candidate <b>%s</b> has ACCEPTED the promotion/transfer offer.") % emp_name
                )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Offer Accepted'),
                'message': _('Promotion/Transfer offer accepted successfully.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_decline_promotion(self):
        """Opens decline wizard to capture reason for declining promotion/transfer offer."""
        self.ensure_one()
        self._check_current_user_is_candidate()
        is_lat = bool(self.is_lateral_transfer or (self.new_int_sel_cand and self.new_int_sel_cand.is_lateral_transfer))
        return {
            'name': _('Decline Lateral Transfer Offer') if is_lat else _('Decline Promotion Offer'),
            'type': 'ir.actions.act_window',
            'res_model': 'internal.selection.decline.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_candidate_id': self.id,
            }
        }

    def confirm_decline_promotion(self, reason):
        """
        Executed when a candidate declines the promotion/transfer offer.
        Marks candidate as rejected/declined, then automatically promotes the next
        highest-ranked candidate from the Reserve Pool (score >= 50%) and dispatches notification.
        """
        self._check_current_user_is_candidate()
        ICPSudo = self.env['ir.config_parameter'].sudo()
        try:
            penalty_months = int(ICPSudo.get_param('custom_recruitment.rejection_cooling_months',
                                 ICPSudo.get_param('custom_recruitment.transfer_refusal_penalty_months', '12')))
        except (ValueError, TypeError):
            penalty_months = 12
        cooling_until = fields.Date.today() + timedelta(days=penalty_months * 30)

        for rec in self:
            emp_name = rec.emp_name.name if rec.emp_name else _('Candidate')
            parent_rec = rec.new_int_sel_cand

            rec.sudo().write({
                'acceptance_status': 'rejected',
                'acceptance_date': fields.Date.context_today(self),
                'rejection_reason': reason,
                'selection_type': 'rejected',
                'select_flag': False,
                'remarks': _("Offer Declined: %s") % reason,
                'transfer_status': 'draft',
                'promotion_status': 'draft',
            })
            rec._sync_employee_available_status('Offer Declined', rejection_reason=reason)
            rec._mark_offer_activities_done()

            # Record 1-year (12-month) waiting period on the employee record and clear any preliminary assignment
            if rec.emp_name:
                rec.emp_name.sudo().write({'offer_rejection_ineligible_until': cooling_until})
                if hasattr(rec.emp_name, '_clear_preliminary_assignment'):
                    rec.emp_name._clear_preliminary_assignment(source_model=rec._name)

            if parent_rec:
                parent_rec.sudo().message_post(
                    body=Markup(_("<b>Offer Declined:</b> Candidate <b>%s</b> has declined the promotion/transfer offer.<br/><b>Reason:</b> %s") % (emp_name, reason))
                )

                # ── AUTO-REPLACEMENT FROM RESERVE POOL ──
                auto_escalate = self.env['ir.config_parameter'].sudo().get_param('custom_recruitment.auto_escalate_reserve_pool', 'True') == 'True'
                if auto_escalate:
                    reserve_cands = parent_rec.new_int_rec_sel.filtered(
                        lambda c: c.id != rec.id
                        and c.selection_type in ('reserve', 'reserved', 'Reserve', 'Reserved')
                        and (c.weighted_score or 0.0) >= 50.0
                        and c.emp_name
                    ).sorted(key=lambda c: (c.rank or 9999, -(c.weighted_score or 0.0)))

                    if reserve_cands:
                        next_cand = reserve_cands[0]
                        next_name = next_cand.emp_name.name

                        vac_id = parent_rec.vacancy_id if isinstance(parent_rec.vacancy_id, int) else getattr(parent_rec.vacancy_id, 'id', False)
                        vac_ref = getattr(parent_rec, 'vacancy_reference', False) or getattr(parent_rec, 'recruitment_reference', False)
                        vac = parent_rec.env["job.vacancy"].browse(vac_id) if vac_id else (parent_rec.env["job.vacancy"].search([("reference", "=", vac_ref)], limit=1) if vac_ref else False)

                        # Determine the HR user who should be the author and sender of this reserve pool selection
                        hr_user = (
                            rec.notified_by_user_id
                            or getattr(parent_rec, 'selection_notified_by_user_id', False)
                            or (vac and getattr(vac, 'selection_notified_by_user_id', False))
                            or (parent_rec.write_uid and parent_rec.write_uid.id != self.env.user.id and parent_rec.write_uid.id != 1 and parent_rec.write_uid)
                            or (parent_rec.create_uid and parent_rec.create_uid.id != self.env.user.id and parent_rec.create_uid.id != 1 and parent_rec.create_uid)
                            or (vac and vac.write_uid and vac.write_uid.id != self.env.user.id and vac.write_uid.id != 1 and vac.write_uid)
                            or (vac and vac.responsible and vac.responsible.user_id and vac.responsible.user_id.id != self.env.user.id and vac.responsible.user_id)
                        )
                        if not hr_user or hr_user.id == self.env.user.id:
                            officer_grp = self.env.ref('custom_recruitment.group_recruitment_officer', raise_if_not_found=False)
                            mgr_grp = self.env.ref('custom_recruitment.group_recruitment_manager', raise_if_not_found=False)
                            grp_ids = [g.id for g in (officer_grp, mgr_grp) if g]
                            hr_users = self.env['res.users'].sudo().search([
                                ('groups_id', 'in', grp_ids),
                                ('id', '!=', self.env.user.id),
                                ('active', '=', True),
                            ], order='id asc', limit=1) if grp_ids else False
                            if hr_users:
                                hr_user = hr_users[0]
                        if not hr_user or hr_user.id == self.env.user.id:
                            hr_user = self.env.ref('base.user_admin')

                        deadline_days = int(self.env['ir.config_parameter'].sudo().get_param('custom_recruitment.internal_offer_deadline_days', '5'))
                        next_cand.sudo().write({
                            'selection_type': 'selected',
                            'select_flag': True,
                            'acceptance_status': 'pending',
                            'deadline_date': fields.Date.today() + timedelta(days=deadline_days),
                            'notified_by_user_id': hr_user.id,
                            'remarks': _("Promoted from Reserve Pool following decline by %s (Rank: %s, Score: %.2f%%).") % (
                                emp_name, next_cand.rank, next_cand.weighted_score or 0.0
                            )
                        })

                        is_lat = (
                            (vac and getattr(vac, 'internal_movement_type', False) in ('lateral', 'transfer'))
                            or (vac and getattr(vac, 'transfer_eval_mode', False) == 'transfer_matrix_only')
                            or (vac_ref and 'LAT' in str(vac_ref).upper())
                            or (getattr(parent_rec, 'transfer_eval_mode', False) == 'transfer_matrix_only')
                        )
                        next_cand._sync_employee_available_status(
                            'Selected for Lateral Transfer' if is_lat else 'Selected for Promotion'
                        )

                        usr = parent_rec._get_partner_for_employee(next_cand.emp_name)
                        pos_title = parent_rec.job_position.name if parent_rec.job_position else (parent_rec._get_position_title() if hasattr(parent_rec, '_get_position_title') else '')
                        if usr:
                            if is_lat:
                                msg1 = _("We are pleased to inform you that you have been Selected for Lateral Transfer from the Reserve Pool for the position of ")
                            else:
                                msg1 = _("We are pleased to inform you that you have been Selected for Internal Promotion from the Reserve Pool for the position of ")

                            msg2 = _("\n\nPlease review and submit your decision (Accept or Decline) using the Offer Response Wizard link below.\n\nCongratulations!")
                            parent_rec.sudo().mail_channel_msgs_selection(
                                usr.id, next_name, msg1, pos_title, msg2,
                                candidate_id=next_cand.id, is_lateral=is_lat,
                                sender_user=hr_user
                            )
                        parent_rec.sudo()._schedule_offer_response_activity(next_cand, is_lat, pos_title, sender_user=hr_user)

                        parent_rec.sudo().with_user(hr_user).message_post(
                            body=Markup(_(
                                "<b>Automatic Reserve Promotion:</b> Candidate <b>%s</b> has been automatically promoted from the Reserve Pool to <b>Selected</b> (Rank: %s, Score: %.2f%%) and notified to accept/decline."
                            ) % (next_name, next_cand.rank, next_cand.weighted_score or 0.0))
                        )
                        if vac and vac.exists():
                            vac.sudo().with_user(hr_user).message_post(
                                body=Markup(_(
                                    "<b>Automatic Reserve Promotion:</b> Candidate <b>%s</b> has been automatically promoted from the Reserve Pool to <b>Selected</b> (Rank: %s, Score: %.2f%%) and notified to accept/decline."
                                ) % (next_name, next_cand.rank, next_cand.weighted_score or 0.0))
                            )
                else:
                    parent_rec.sudo().message_post(
                        body=_("Reserve pool auto-escalation is disabled in settings. Reserve candidates were not automatically promoted.")
                    )
        return True

    @api.model
    def _cron_expire_pending_internal_offers(self):
        """
        Automated Cron Task (Runs Daily):
        Expires internal promotion/transfer offers that have exceeded their configured response deadline_date
        without candidate response, and automatically escalates/promotes the top Reserve Candidate!
        Respects 'custom_recruitment.internal_auto_reject_enabled' and 'custom_recruitment.auto_escalate_reserve_pool'.
        """
        ICPSudo = self.env['ir.config_parameter'].sudo()
        auto_reject_enabled = ICPSudo.get_param('custom_recruitment.internal_auto_reject_enabled', 'True') == 'True'
        if not auto_reject_enabled:
            return

        today = fields.Date.today()
        expired_candidates = self.search([
            ('selection_type', 'in', ('selected', 'Selected')),
            ('acceptance_status', '=', 'pending'),
            ('deadline_date', '!=', False),
            ('deadline_date', '<', today),
        ])
        _logger.info("Cron: Found %d expired internal candidate offers to process.", len(expired_candidates))
        for cand in expired_candidates:
            reason = _("Auto-expired: Candidate failed to respond within deadline (%s).") % cand.deadline_date
            cand.with_context(skip_candidate_check=True).confirm_decline_promotion(reason)

    def action_open_supervisor_rec_wizard(self):
        """Opens modal wizard to grade / grant supervisor recommendation marks for this candidate."""
        self.ensure_one()
        vac = False
        if self.new_int_sel_cand and self.new_int_sel_cand.vacancy_id:
            vac = self.env['job.vacancy'].browse(self.new_int_sel_cand.vacancy_id)
        elif self.new_int_sel_cand and self.new_int_sel_cand.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', self.new_int_sel_cand.vacancy_reference)], limit=1)

        emp = self.emp_name
        sup = emp.coach_id or emp.parent_id if emp else False
        prev_exp = self.previous_experience or ((self.banking_experience or 0.0) + (self.non_banking_experience or 0.0))
        tot_exp = (self.service_in_company or 0.0) + (prev_exp or 0.0)
        app_date = self.application_date or (self._find_application_date() if hasattr(self, '_find_application_date') else False)

        return {
            'type': 'ir.actions.act_window',
            'name': _('Provide Supervisor Recommendation Score'),
            'res_model': 'supervisor.recommendation.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_candidate_ids': [(6, 0, [self.id])],
                'default_candidate_id': self.id,
                'default_vacancy_id': vac.id if vac and vac.exists() else False,
                'default_selected_recruitment_id': self.new_int_sel_cand.id if self.new_int_sel_cand else False,
                'default_employee_id': emp.id if emp else False,
                'default_job_position': vac.job_position.name if vac and vac.job_position else (self.new_int_sel_cand.job_position.name if self.new_int_sel_cand and self.new_int_sel_cand.job_position else ''),
                'default_requested_operating_unit': vac.operating_unit_id.name if vac and vac.operating_unit_id else '',
                'default_vacancy_reference': vac.reference if vac else (self.new_int_sel_cand.vacancy_reference if self.new_int_sel_cand else ''),
                'default_application_date': app_date,
                'default_current_position': self.emp_position or (emp.job_id.name if emp and emp.job_id else ''),
                'default_current_grade': self.emp_grade or (emp.job_grade.grade_name if emp and emp.job_grade else ''),
                'default_current_work_unit': self.current_work_unit or (emp.default_operating_unit_id.name if emp and emp.default_operating_unit_id else ''),
                'default_current_department': self.current_department or (emp.department_id.name if emp and emp.department_id else ''),
                'default_service_in_current_position': self.service_in_current_position or 0.0,
                'default_service_in_current_location': self.service_in_current_location or 0.0,
                'default_service_in_company': self.service_in_company or 0.0,
                'default_total_experience': tot_exp,
                'default_pms_score': self.pms_score or 0.0,
                'default_supervisor_id': sup.id if sup else (self.env.user.employee_id.id if self.env.user.employee_id else False),
                'default_recommendation_score': self.supervisor_recommendation_score or 0.0,
                'default_recommendation_remarks': self.supervisor_remarks or '',
            }
        }

    # ── Promotion Letter Fields (Official Bunna Bank Stationery) ──────────
    transfer_letter_id = fields.Many2one('transfer.letter', string="Lateral Transfer Letter", copy=False)
    promotion_ref_no = fields.Char(string="Promotion Reference No", copy=False, readonly=True)
    salutation = fields.Selection([
        ('ato', 'Ato'),
        ('woy', 'W/y'),
        ('wro', 'W/ro')
    ], string="Salutation", compute="_compute_salutation", store=True, readonly=False)
    promoted_salary = fields.Float(string="Promoted Monthly Salary (ETB)", default=0.0)
    promotion_date = fields.Date(string="Promotion Date", default=fields.Date.context_today)
    promotion_letter_issue_date = fields.Date(
        string="Promotion Letter Issue Date",
        copy=False,
        readonly=True,
        help="Official date the internal promotion letter notification was issued to the selected employee.",
    )
    signatory_config_id = fields.Many2one('recruitment.signatory.config', string="Signatory Configuration")


    @api.depends('emp_name', 'emp_name.gender')
    def _compute_salutation(self):
        for rec in self:
            gender = rec.emp_name.gender if rec.emp_name else False
            if gender == 'female':
                rec.salutation = 'woy'
            elif gender == 'male':
                rec.salutation = 'ato'
            elif not rec.salutation:
                rec.salutation = 'ato'

    def get_salutation_label(self):
        self.ensure_one()
        # Direct check on employee gender for 100% accuracy
        if self.emp_name and self.emp_name.gender:
            g = str(self.emp_name.gender).strip().lower()
            if g == 'female':
                return 'W/y'
            elif g == 'male':
                return 'Ato'
        if self.salutation:
            labels = dict(self._fields['salutation'].selection)
            return labels.get(self.salutation, 'Ato/W/y')
        return 'Ato/W/y'

    def get_first_name(self):
        self.ensure_one()
        if self.emp_name and self.emp_name.name:
            parts = self.emp_name.name.strip().split()
            if parts:
                return parts[0]
        return ""

    def get_salutation_first_name(self):
        self.ensure_one()
        sal = self.get_salutation_label()
        fn = self.get_first_name()
        if sal and fn:
            return f"{sal} {fn}"
        return fn or (self.emp_name.name if self.emp_name else "")

    def _get_grade_base_salary(self):
        """Retrieve the official monthly base salary defined for the candidate's target employee grade."""
        self.ensure_one()
        grade_val = False
        if self.new_int_sel_cand:
            grade_val = self.new_int_sel_cand.job_grade or getattr(self.new_int_sel_cand, 'job_grade_id', False)
        if not grade_val and getattr(self, 'vacancy_id', False):
            vac = self.env['job.vacancy'].browse(self.vacancy_id)
            if vac and vac.exists():
                grade_val = getattr(vac, 'job_grade', False) or getattr(vac, 'grade', False)

        salary = 0.0
        # 1. Look up via employee.grade ORM model
        if grade_val and 'employee.grade' in self.env:
            grade_rec = False
            if isinstance(grade_val, int):
                grade_rec = self.env['employee.grade'].browse(grade_val)
            elif hasattr(grade_val, 'base_salary'):
                grade_rec = grade_val
            else:
                g_str = _format_clean_text(grade_val)
                grade_rec = self.env['employee.grade'].search([
                    '|', ('grade_name', '=ilike', str(g_str).strip()), ('grade_code', '=ilike', str(g_str).strip())
                ], limit=1)
                if not grade_rec and 'grade' in str(g_str).lower():
                    clean_str = str(g_str).lower().replace('grade', '').strip()
                    grade_rec = self.env['employee.grade'].search([
                        '|', ('grade_name', '=ilike', clean_str), ('grade_code', '=ilike', clean_str)
                    ], limit=1)
            if grade_rec and grade_rec.exists():
                salary = getattr(grade_rec, 'base_salary', 0.0) or getattr(grade_rec, 'starting_salary', 0.0) or 0.0

        # 2. Look up via hr.employee.grade ORM model
        if not salary and grade_val and 'hr.employee.grade' in self.env:
            grade_rec = False
            if isinstance(grade_val, int):
                grade_rec = self.env['hr.employee.grade'].browse(grade_val)
            else:
                g_str = _format_clean_text(grade_val)
                grade_rec = self.env['hr.employee.grade'].search([
                    '|', ('name', '=ilike', str(g_str).strip()), ('code', '=ilike', str(g_str).strip())
                ], limit=1)
            if grade_rec and grade_rec.exists():
                salary = getattr(grade_rec, 'base_salary', 0.0) or 0.0

        # 3. Direct SQL query fallback on employee_grade table (covers custom DB setups)
        if not salary and grade_val:
            g_str = _format_clean_text(grade_val)
            clean_code = str(g_str).replace('Grade', '').replace('grade', '').strip()
            try:
                self.env.cr.execute("""
                    SELECT base_salary FROM employee_grade 
                    WHERE base_salary > 0 AND (
                        grade_name ILIKE %s OR grade_code ILIKE %s OR 
                        grade_code ILIKE %s OR grade_name ILIKE %s
                    )
                    ORDER BY id DESC LIMIT 1
                """, (f"%{g_str}%", f"%{g_str}%", f"{clean_code}", f"%{clean_code}%"))
                row = self.env.cr.fetchone()
                if row and row[0]:
                    salary = float(row[0])
            except Exception:
                pass

        return salary or 0.0

    def compute_promoted_salary_from_grade_and_version(self):
        """
        Computes promoted salary step based on:
        1. Candidate's current wage from hr_versions / contract / employee (W_current).
        2. Target grade base salary and increment steps (S_0, S_1, S_2, ..., S_10).
        3. Algorithm:
           - S_0 = target_grade.base_salary
           - Step increments S_1..S_10 from target_grade.increment_id (amount_1..amount_10) 
             or dynamically computed using salary_factor.
           - Iterate through steps S_0, S_1, S_2, ...
             - If step S <= W_current: skip step (current wage already >= S).
             - If step S > W_current:
               - Calculate diff = S - W_current.
               - If diff < 2000 ETB: skip step (raise gain is less than 2000 ETB threshold).
               - If diff >= 2000 ETB: select step S.
        """
        self.ensure_one()
        emp = self.emp_name
        current_wage = 0.0

        if emp:
            if hasattr(emp, 'version_id') and emp.version_id and getattr(emp.version_id, 'wage', False):
                current_wage = float(emp.version_id.wage or 0.0)
            if not current_wage and 'hr.version' in self.env:
                ver = self.env['hr.version'].sudo().search([('employee_id', '=', emp.id)], limit=1)
                if ver and getattr(ver, 'wage', False):
                    current_wage = float(ver.wage or 0.0)
            if not current_wage and hasattr(emp, 'contract_id') and emp.contract_id and getattr(emp.contract_id, 'wage', False):
                current_wage = float(emp.contract_id.wage or 0.0)
            if not current_wage and hasattr(emp, 'wage') and emp.wage:
                current_wage = float(emp.wage or 0.0)

        grade_val = False
        if self.new_int_sel_cand:
            grade_val = self.new_int_sel_cand.job_grade or getattr(self.new_int_sel_cand, 'job_grade_id', False)
        if not grade_val and getattr(self, 'vacancy_id', False):
            vac_id = self.vacancy_id.id if hasattr(self.vacancy_id, 'id') else self.vacancy_id
            vac = self.env['job.vacancy'].browse(vac_id)
            if vac and vac.exists():
                grade_val = getattr(vac.job_id, 'job_grade', False) or getattr(vac, 'job_grade', False) or getattr(vac, 'grade', False)

        grade_rec = False
        if grade_val and 'employee.grade' in self.env:
            if isinstance(grade_val, int):
                grade_rec = self.env['employee.grade'].browse(grade_val)
            elif hasattr(grade_val, 'base_salary') or hasattr(grade_val, 'salary_factor'):
                grade_rec = grade_val
            else:
                g_str = _format_clean_text(grade_val)
                if g_str:
                    grade_rec = self.env['employee.grade'].search([
                        '|', ('grade_name', '=ilike', str(g_str).strip()), ('grade_code', '=ilike', str(g_str).strip())
                    ], limit=1)

        base_salary = 0.0
        salary_factor = 1.05

        if grade_rec and grade_rec.exists():
            base_salary = float(getattr(grade_rec, 'base_salary', 0.0) or getattr(grade_rec, 'starting_salary', 0.0) or 0.0)
            salary_factor = float(getattr(grade_rec, 'salary_factor', 1.05) or 1.05)

        if not base_salary:
            base_salary = float(self._get_grade_base_salary() or 0.0)

        steps = []
        if base_salary > 0:
            steps.append(base_salary)

        if grade_rec and grade_rec.exists() and hasattr(grade_rec, 'increment_id') and grade_rec.increment_id:
            inc = grade_rec.increment_id
            for seq in range(1, 11):
                amt = float(getattr(inc, f'amount_{seq}', 0.0) or 0.0)
                if amt > 0:
                    steps.append(amt)

        if len(steps) <= 1 and base_salary > 0 and salary_factor > 1.0:
            from odoo.addons.hr_employee_custom.models.hr_wage_history import round_half_up_wage
            curr_step = float(getattr(grade_rec, 'actual_base_salary', 0.0) or 0.0) or base_salary
            for _ in range(1, 11):
                curr_step = curr_step * salary_factor
                steps.append(round_half_up_wage(curr_step))

        if not steps:
            return current_wage or 0.0

        steps = sorted(list(set(steps)))

        if current_wage <= 0:
            return steps[0]

        chosen_salary = False
        for step_val in steps:
            if step_val <= current_wage:
                continue
            diff = step_val - current_wage
            if diff >= 2000.0:
                chosen_salary = step_val
                break

        if not chosen_salary:
            highest_step = steps[-1]
            factor = salary_factor if salary_factor > 1.0 else 1.05
            curr_step = max(highest_step, current_wage)
            while True:
                curr_step = round(curr_step * factor, 2)
                if (curr_step - current_wage) >= 2000.0:
                    chosen_salary = curr_step
                    break

        return chosen_salary or current_wage or 0.0

    def get_promoted_salary_figure(self):
        """Returns the monthly salary figure, resolving automatically from target grade steps & hr_versions wage."""
        self.ensure_one()
        sal = self.compute_promoted_salary_from_grade_and_version()
        if sal and sal > 0 and self.promoted_salary != sal:
            try:
                self.sudo().write({'promoted_salary': sal})
            except Exception:
                pass
        return sal or self.promoted_salary or 0.0

    def get_promoted_salary_step_amharic(self):
        """Resolves the exact salary step in Amharic (e.g. '1ኛ እርከን', '7ኛ እርከን')
        corresponding to the candidate's promoted_salary against their target grade scale."""
        self.ensure_one()
        sal = self.promoted_salary or self.get_promoted_salary_figure() or 0.0
        if sal <= 0:
            return "1ኛ እርከን"

        grade_val = False
        if self.new_int_sel_cand:
            grade_val = self.new_int_sel_cand.job_grade or getattr(self.new_int_sel_cand, 'job_grade_id', False)
        if not grade_val and getattr(self, 'vacancy_id', False):
            vac = self.vacancy_id
            if isinstance(vac, int):
                vac = self.env['job.vacancy'].browse(vac)
            if vac and vac.exists():
                grade_val = getattr(vac.job_id, 'job_grade', False) or getattr(vac, 'job_grade', False) or getattr(vac, 'grade', False)

        grade_rec = False
        if grade_val and 'employee.grade' in self.env:
            if isinstance(grade_val, int):
                grade_rec = self.env['employee.grade'].browse(grade_val)
            elif hasattr(grade_val, 'base_salary') or hasattr(grade_val, 'salary_factor'):
                grade_rec = grade_val
            else:
                g_str = str(grade_val).strip()
                if g_str:
                    grade_rec = self.env['employee.grade'].search([
                        '|', ('grade_name', '=ilike', g_str), ('grade_code', '=ilike', g_str)
                    ], limit=1)

        base_salary = float(getattr(grade_rec, 'base_salary', 0.0) or getattr(grade_rec, 'starting_salary', 0.0) or 0.0) if grade_rec else 0.0
        salary_factor = float(getattr(grade_rec, 'salary_factor', 1.05) or 1.05) if grade_rec else 1.05
        if not base_salary:
            base_salary = float(self._get_grade_base_salary() or 0.0)

        steps = []
        if base_salary > 0:
            steps.append(base_salary)

        if grade_rec and grade_rec.exists() and hasattr(grade_rec, 'increment_id') and grade_rec.increment_id:
            inc = grade_rec.increment_id
            for seq in range(1, 15):
                amt = float(getattr(inc, f'amount_{seq}', 0.0) or 0.0)
                if amt > 0:
                    steps.append(amt)

        if len(steps) <= 1 and base_salary > 0 and salary_factor > 1.0:
            curr_step = base_salary
            for _ in range(1, 15):
                curr_step = round(curr_step * salary_factor, 2)
                steps.append(curr_step)

        if steps:
            for idx, s in enumerate(steps):
                if abs(s - sal) <= 1.0:
                    return f"{idx + 1}ኛ እርከን"

            diffs = [abs(s - sal) for s in steps]
            min_diff = min(diffs)
            if min_diff <= 50.0:
                closest_idx = diffs.index(min_diff)
                return f"{closest_idx + 1}ኛ እርከን"

            if sal > steps[-1] and salary_factor > 1.0:
                curr = steps[-1]
                idx = len(steps)
                while curr < sal and idx < 25:
                    curr = round(curr * salary_factor, 2)
                    idx += 1
                    if abs(curr - sal) <= 50.0:
                        return f"{idx}ኛ እርከን"

        return "1ኛ እርከን"

    def get_promoted_salary_in_words(self):
        self.ensure_one()
        sal = self.get_promoted_salary_figure()
        if sal and sal > 0:
            words = amount_to_words_birr(sal)
            for suffix in [" Birr only", " birr only", " Birr", " only"]:
                if words.endswith(suffix):
                    words = words[:-len(suffix)].strip()
            return words
        return ""

    def get_formatted_promotion_date(self):
        self.ensure_one()
        d = self.promotion_date or fields.Date.context_today(self)
        if d:
            return d.strftime('%B %d, %Y')
        return ""

    def get_formatted_promotion_date_body(self):
        self.ensure_one()
        d = self.promotion_date or fields.Date.context_today(self)
        if d:
            return f"{d.strftime('%B')} {d.day}, {d.year}"
        return ""

    def get_recipient_location(self):
        self.ensure_one()
        curr_unit = self.get_current_work_unit_name()
        if curr_unit:
            return curr_unit
        if self.emp_name:
            if getattr(self.emp_name, 'work_location_id', False) and self.emp_name.work_location_id.name:
                return self.emp_name.work_location_id.name
            if getattr(self.emp_name, 'address_id', False) and self.emp_name.address_id.city:
                return self.emp_name.address_id.city
        return "Addis Ababa"

    def _get_parent_vacancy(self):
        self.ensure_one()
        if getattr(self, 'vacancy_id', False):
            vac_id = self.vacancy_id
            if isinstance(vac_id, int):
                vac = self.env['job.vacancy'].browse(vac_id)
                if vac.exists():
                    return vac
            elif hasattr(vac_id, 'job_position'):
                return vac_id
        parent_rec = self.new_int_sel_cand
        if parent_rec:
            if getattr(parent_rec, 'vacancy_id', False):
                vac_id = parent_rec.vacancy_id
                if isinstance(vac_id, int):
                    vac = self.env['job.vacancy'].browse(vac_id)
                    if vac.exists():
                        return vac
                elif hasattr(vac_id, 'job_position'):
                    return vac_id
            if getattr(parent_rec, 'vacancy_reference', False):
                vac = self.env['job.vacancy'].search([('reference', '=', parent_rec.vacancy_reference)], limit=1)
                if vac.exists():
                    return vac
        return False

    def get_new_job_position_name(self):
        self.ensure_one()
        vac = self._get_parent_vacancy()
        if vac and vac.job_position:
            return vac.job_position.name
        if self.new_int_sel_cand and self.new_int_sel_cand.job_position:
            return self.new_int_sel_cand.job_position.name
        return ""

    def get_new_job_grade_name(self):
        self.ensure_one()
        vac = self._get_parent_vacancy()
        if vac:
            # 1. Vacancy job_grade (Many2one to employee.grade)
            if getattr(vac, 'job_grade', False):
                g = vac.job_grade
                g_str = getattr(g, 'grade_name', False) or getattr(g, 'name', False) or (g if isinstance(g, str) else False)
                if g_str:
                    clean = _format_clean_text(g_str)
                    if clean and not clean.startswith('employee.grade'):
                        return clean
            # 2. Vacancy job_grade_id
            if getattr(vac, 'job_grade_id', False):
                g = vac.job_grade_id
                g_str = getattr(g, 'grade_name', False) or getattr(g, 'name', False) or (g if isinstance(g, str) else False)
                if g_str:
                    clean = _format_clean_text(g_str)
                    if clean and not clean.startswith('employee.grade'):
                        return clean
            # 3. Vacancy job_position.grade / job_position.job_grade_id
            if vac.job_position:
                g = getattr(vac.job_position, 'grade', False) or getattr(vac.job_position, 'job_grade_id', False)
                if g:
                    g_str = getattr(g, 'grade_name', False) or getattr(g, 'name', False) or (g if isinstance(g, str) else False)
                    if g_str:
                        clean = _format_clean_text(g_str)
                        if clean and not clean.startswith('employee.grade'):
                            return clean
        # 4. Fallback to parent selected candidate record
        if self.new_int_sel_cand:
            grade_val = getattr(self.new_int_sel_cand, 'job_grade', False) or getattr(self.new_int_sel_cand, 'job_grade_id', False)
            if grade_val:
                g_str = getattr(grade_val, 'grade_name', False) or getattr(grade_val, 'name', False) or (grade_val if isinstance(grade_val, str) else False)
                if g_str:
                    clean = _format_clean_text(g_str)
                    if clean and not clean.startswith('employee.grade'):
                        return clean
        return ""

    def get_target_work_unit_name(self):
        self.ensure_one()
        if self.assigned_work_unit_id:
            return _format_clean_text(self.assigned_work_unit_id.name)
        if self.preferred_location:
            return _format_clean_text(self.preferred_location)
        vac = self._get_parent_vacancy()
        if vac and vac.operating_unit_id:
            return _format_clean_text(vac.operating_unit_id.name)
        parent_rec = self.new_int_sel_cand
        if parent_rec and parent_rec.job_location:
            return _format_clean_text(parent_rec.job_location)
        return ""

    def get_current_work_unit_name(self):
        self.ensure_one()
        if self.current_work_unit:
            return _format_clean_text(self.current_work_unit)
        if self.emp_name:
            unit = getattr(self.emp_name, 'default_operating_unit_id', False) or getattr(self.emp_name, 'operating_unit_id', False)
            if unit:
                return _format_clean_text(unit.name)
        return ""

    def is_candidate_in_pomd(self):
        self.ensure_one()
        curr_dept = (self.current_department or (self.emp_name.department_id.name if self.emp_name and self.emp_name.department_id else '')).lower()
        curr_unit = (self.current_work_unit or (self.emp_name.default_operating_unit_id.name if self.emp_name and getattr(self.emp_name, 'default_operating_unit_id', False) else '')).lower()
        return (
            'pomd' in curr_dept or 'people' in curr_dept or 'human resource' in curr_dept or
            'pomd' in curr_unit or 'people' in curr_unit or 'human resource' in curr_unit
        )

    def get_letter_subject(self):
        self.ensure_one()
        parent_rec = self.new_int_sel_cand
        vac = False
        if parent_rec and parent_rec.vacancy_id:
            vac = self.env['job.vacancy'].browse(parent_rec.vacancy_id)
        elif parent_rec and parent_rec.vacancy_reference:
            vac = self.env['job.vacancy'].search([('reference', '=', parent_rec.vacancy_reference)], limit=1)
        if (parent_rec and parent_rec.transfer_eval_mode == 'transfer_matrix_only') or (vac and (vac.transfer_eval_mode == 'transfer_matrix_only' or vac.internal_movement_type in ('lateral', 'transfer'))):
            return "Lateral Transfer"
        return "Promotion"

    def get_letter_action_verb(self):
        self.ensure_one()
        if self.get_letter_subject() == "Lateral Transfer":
            return "transferred"
        return "promoted"

    def get_signatory_config(self):
        self.ensure_one()
        if self.signatory_config_id:
            return self.signatory_config_id
        target_unit = self.get_target_work_unit_name() or self.get_current_work_unit_name()
        sig = False
        if 'recruitment.signatory.config' in self.env:
            sig = self.env['recruitment.signatory.config'].get_signatory_for_unit(
                work_unit=target_unit, doc_type='promotion_letter'
            )
            if not sig:
                sig = self.env['recruitment.signatory.config'].get_signatory_for_unit(
                    work_unit=target_unit, doc_type='employment_letter'
                )
            if not sig:
                sig = self.env['recruitment.signatory.config'].search([('active', '=', True)], limit=1)
        return sig or False

    def get_signatory_name(self):
        self.ensure_one()
        sig = self.signatory_config_id or self.get_signatory_config()
        if sig and sig.signatory_name:
            return sig.signatory_name
        return ""

    def get_signatory_title(self):
        self.ensure_one()
        sig = self.signatory_config_id or self.get_signatory_config()
        if sig and sig.signatory_title:
            title = sig.signatory_title.strip()
            if title.lower() == 'head office' or 'talent' in title.lower():
                return "Director, People Operation Management Directorate"
            if not any(title.lower().startswith(p) for p in ['director', 'acting', 'chief', 'manager']):
                return f"Director, {title}"
            return title
        return "Director, People Operation Management Directorate"

    def get_signatory_company(self):
        self.ensure_one()
        sig = self.signatory_config_id or self.get_signatory_config()
        if sig and sig.signatory_company:
            return sig.signatory_company
        return "Bunna Bank S.C"

    @api.model
    def get_official_bunna_logo_base64(self):
        """Returns base64 string of the official Bunna Bank logo for reliable QWeb PDF rendering."""
        logo_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), '..', 'static', 'src', 'img', 'bunna_bank_official_logo.png')
        )
        if os.path.exists(logo_path):
            with open(logo_path, 'rb') as f:
                return base64.b64encode(f.read()).decode('utf-8')
        return ""

    @api.model
    def get_barlow_font_faces(self):
        """Loads and base64-embeds the official Barlow Medium font family from Promotion assume.docx & Promotion Effective.docx."""
        module_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        font_dir = os.path.join(module_dir, "static", "src", "fonts")

        medium_path = os.path.join(font_dir, "Barlow-Medium.ttf")
        reg_path = os.path.join(font_dir, "Barlow-Regular.ttf")
        bold_path = os.path.join(font_dir, "Barlow-Bold.ttf")

        if not os.path.exists(medium_path):
            medium_path = r"C:\Windows\Fonts\Barlow-Medium.ttf"
        if not os.path.exists(reg_path):
            reg_path = r"C:\Windows\Fonts\barlow.regular.ttf"
        if not os.path.exists(bold_path):
            bold_path = r"C:\Windows\Fonts\barlow.bold.ttf"

        medium_b64 = ""
        reg_b64 = ""
        bold_b64 = ""

        if os.path.exists(medium_path):
            with open(medium_path, "rb") as f:
                medium_b64 = base64.b64encode(f.read()).decode("utf-8")
        if os.path.exists(reg_path):
            with open(reg_path, "rb") as f:
                reg_b64 = base64.b64encode(f.read()).decode("utf-8")
        if os.path.exists(bold_path):
            with open(bold_path, "rb") as f:
                bold_b64 = base64.b64encode(f.read()).decode("utf-8")

        css = []
        if medium_b64:
            css.append(f"""
@font-face {{
    font-family: 'Barlow Medium';
    src: url('data:font/truetype;charset=utf-8;base64,{medium_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Barlow Medium';
    src: url('data:font/truetype;charset=utf-8;base64,{bold_b64 or medium_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
        if reg_b64:
            css.append(f"""
@font-face {{
    font-family: 'Barlow';
    src: url('data:font/truetype;charset=utf-8;base64,{reg_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
""")
        if bold_b64:
            css.append(f"""
@font-face {{
    font-family: 'Barlow';
    src: url('data:font/truetype;charset=utf-8;base64,{bold_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
        css.append("""
body, div, p, span, strong, td, th, li, a, h1, h2, h3, h4, h5, h6 {
    font-family: 'Barlow Medium', 'Barlow', Arial, sans-serif !important;
}
""")
        return Markup("".join(css))

    def _get_district_for_unit(self, unit_name_or_rec):
        """Resolves the parent or associated District for a given operating unit or unit name."""
        if not unit_name_or_rec:
            return ""
        ou = False
        if isinstance(unit_name_or_rec, str):
            ou = self.env['operating.unit'].search([('name', '=ilike', unit_name_or_rec.strip())], limit=1)
            if not ou and 'branch' in unit_name_or_rec.lower():
                clean_name = unit_name_or_rec.lower().replace('branch', '').strip()
                ou = self.env['operating.unit'].search([('name', '=ilike', clean_name)], limit=1)
        elif hasattr(unit_name_or_rec, 'name'):
            ou = unit_name_or_rec

        if ou:
            if getattr(ou, 'work_unit_type', '') == 'district_office' or 'district' in (ou.name or '').lower():
                return ou.name
            curr = getattr(ou, 'parent_unit', False)
            while curr and curr.exists():
                if getattr(curr, 'work_unit_type', '') == 'district_office' or 'district' in (curr.name or '').lower():
                    return curr.name
                curr = getattr(curr, 'parent_unit', False)
            d_field = getattr(ou, 'district', False)
            if d_field:
                d_str = str(d_field).strip()
                if d_str:
                    return d_str if 'district' in d_str.lower() else f"{d_str} District"
        return ""

    def get_release_clause_forward_targets(self):
        self.ensure_one()
        curr_unit = self.get_current_work_unit_name()
        target_unit = self.get_target_work_unit_name()
        curr_dist = self._get_district_for_unit(curr_unit)
        target_dist = self._get_district_for_unit(target_unit)

        targets = []
        for item in [curr_unit, target_dist, curr_dist, target_unit]:
            if item and item not in targets:
                targets.append(item)
        if not targets:
            targets = [target_unit or curr_unit or "the relevant work unit"]
        return ", ".join(targets)

    def get_letter_signature_data(self):
        """Returns structured dictionary with separate signature & stamp base64 data URIs."""
        self.ensure_one()
        sig = self.signatory_config_id or self.get_signatory_config()
        if sig and hasattr(sig, 'get_letter_signature_data'):
            data = sig.get_letter_signature_data()
            name = self.get_signatory_name()
            title = self.get_signatory_title()
            comp = self.get_signatory_company()
            if name:
                data['signatory_name'] = name
            if title:
                data['signatory_title'] = title
            if comp:
                data['signatory_company'] = comp
            return data
        legacy = self.get_signature_stamp_base64()
        return {
            'has_split': False,
            'signature_b64': '',
            'stamp_b64': '',
            'stamp_position': 'right',
            'legacy_b64': legacy,
            'signatory_name': self.get_signatory_name(),
            'signatory_title': self.get_signatory_title(),
            'signatory_company': self.get_signatory_company(),
        }

    def get_signature_stamp_base64(self):
        self.ensure_one()
        sig = self.signatory_config_id or self.get_signatory_config()
        if sig:
            b64 = sig.get_signature_stamp_base64()
            if b64:
                return b64

        static_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), '..', 'static', 'src', 'img', 'default_signatory_stamp.png')
        )
        if os.path.exists(static_path):
            with open(static_path, 'rb') as f:
                return f"data:image/png;base64,{base64.b64encode(f.read()).decode('utf-8')}"
        return ""

    def get_promotion_letter_cc_lines(self):
        self.ensure_one()
        lines = ["IT Security Management Directorate"]
        curr_unit = self.get_current_work_unit_name()
        target_unit = self.get_target_work_unit_name()

        if self.promotion_type == 'diff_unit':
            curr_dist = self._get_district_for_unit(curr_unit)
            target_dist = self._get_district_for_unit(target_unit)

            districts = []
            for d in [curr_dist, target_dist]:
                if d and d not in districts:
                    districts.append(d)

            units = []
            for u in [curr_unit, target_unit]:
                if u and u not in districts and u not in units:
                    units.append(u)

            lines.extend(districts)
            lines.extend(units)
        else:
            curr_dist = self._get_district_for_unit(curr_unit)
            if curr_dist and curr_dist != curr_unit:
                lines.append(curr_dist)
            elif curr_unit:
                lines.append(curr_unit)

        return lines

    def _ensure_transfer_letter(self):
        """Ensures a lateral transfer letter exists for this selected internal candidate, creating it if needed."""
        self.ensure_one()
        if self.transfer_letter_id:
            return self.transfer_letter_id

        parent_rec = self.new_int_sel_cand
        vac = False
        if parent_rec:
            if parent_rec.vacancy_id and isinstance(parent_rec.vacancy_id, int):
                vac = self.env['job.vacancy'].browse(parent_rec.vacancy_id)
            elif hasattr(parent_rec.vacancy_id, 'vacancy_status'):
                vac = parent_rec.vacancy_id
            if not vac and parent_rec.vacancy_reference:
                vac = self.env['job.vacancy'].search([('reference', '=', parent_rec.vacancy_reference)], limit=1)

        domain = [('employee_id', '=', self.emp_name.id)]
        if vac:
            domain.append(('vacancy_id', '=', vac.id))
        existing = self.env['transfer.letter'].search(domain, limit=1)
        if existing:
            self.transfer_letter_id = existing.id
            self.transfer_ref_no = existing.name
            if not self.promotion_ref_no or 'PROM' in (self.promotion_ref_no or ''):
                self.promotion_ref_no = existing.name
            upd_vals = {}
            if existing.signatory_title != 'People Operation Management Directorate':
                upd_vals['signatory_title'] = 'People Operation Management Directorate'
            if hasattr(existing, 'is_same_unit'):
                is_same = bool(self.transfer_type == 'same_unit')
                if existing.is_same_unit != is_same:
                    upd_vals['is_same_unit'] = is_same
            if upd_vals:
                existing.write(upd_vals)
            return existing

        emp = self.emp_name
        title = 'Ato'
        gender = (emp.gender or '').lower() if emp else ''
        if gender in ['female', 'f'] or self.salutation in ['woy', 'wro']:
            title = 'W/ro' if self.salutation == 'wro' else 'W/t'

        cur_unit = self.current_work_unit or (emp.operating_unit.name if emp and emp.operating_unit else _('Current Branch'))
        cur_pos = self.emp_position or (emp.job_title or (emp.job_id.name if emp and emp.job_id else _('Current Position')))
        new_unit = (self.assigned_work_unit_id.name if self.assigned_work_unit_id else False) or (vac.operating_unit_id.name if vac and vac.operating_unit_id else False) or self.preferred_location or (parent_rec.job_location if parent_rec else False) or cur_unit
        new_pos = (vac.job_position.name if vac and vac.job_position else False) or (parent_rec.job_position.name if parent_rec and parent_rec.job_position else False) or cur_pos
        grade_name = (vac.job_grade.grade_name if vac and vac.job_grade else False) or (vac.job_position.grade.grade_name if vac and vac.job_position and vac.job_position.grade else False) or self.emp_grade or (getattr(emp, 'emp_grade', False) and emp.emp_grade.grade_name or 'Grade')
        salary = emp.contract_id.wage if (emp and emp.contract_id and emp.contract_id.wage) else (getattr(emp, 'monthly_salary', 0.0) or (self.promoted_salary or 0.0))

        id_num = getattr(emp, 'identification_id', False) or getattr(emp, 'employee_id_number', False) or getattr(emp, 'barcode', '') or ''

        letter_vals = {
            'vacancy_id': vac.id if vac else False,
            'employee_id': emp.id,
            'employee_name': emp.name,
            'employee_title': title,
            'employee_email': (emp.work_email or emp.private_email or '').strip(),
            'employee_id_number': id_num,
            'employee_address': cur_unit or _('Addis Ababa'),
            'letter_date': fields.Date.today(),
            'effective_date': fields.Date.today(),
            'current_work_unit_name': cur_unit,
            'current_position_name': cur_pos,
            'new_work_unit_name': new_unit,
            'new_position_name': new_pos,
            'job_grade_name': grade_name,
            'monthly_salary': salary,
            'signatory_title': 'People Operation Management Directorate',
            'signatory_company': 'Bunna Bank S.C.',
            'state': 'draft',
        }
        letter = self.env['transfer.letter'].create(letter_vals)
        self.transfer_letter_id = letter.id
        self.transfer_ref_no = letter.name
        self.promotion_ref_no = letter.name
        return letter

    def action_print_transfer_letter(self):
        self.ensure_one()
        letter = self._ensure_transfer_letter()
        return letter.action_print_transfer_letter()

    def action_send_transfer_notification(self):
        for rec in self:
            if not rec.emp_name:
                continue
            letter = rec._ensure_transfer_letter()
            if letter:
                letter.action_send_transfer_letter()
                if rec.acceptance_status == 'accepted':
                    rec.transfer_status = 'transferred' if rec.transfer_type == 'same_unit' else 'pending_release'
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Transfer Letter & Notifications Sent'),
                'message': _('Official lateral transfer letter and notifications dispatched.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_print_promotion_letter(self):
        self.ensure_one()
        parent_rec = self.new_int_sel_cand
        is_lat = False
        if parent_rec and getattr(parent_rec, 'is_lateral_transfer', False):
            is_lat = True
        elif parent_rec and parent_rec.vacancy_reference and 'LAT' in parent_rec.vacancy_reference.upper():
            is_lat = True
        if is_lat:
            return self.action_print_transfer_letter()

        if not self.promotion_ref_no:
            seq_val = self.env['ir.sequence'].next_by_code('bunna.internal.promotion.letter')
            self.promotion_ref_no = seq_val or ('BB/POMD/%04d/%s' % (self.id, fields.Date.today().year))
        if not self.promotion_date:
            self.promotion_date = fields.Date.context_today(self)
        if not self.promoted_salary or self.promoted_salary <= 0:
            self.promoted_salary = self.get_promoted_salary_figure()
        if not self.signatory_config_id:
            sig = self.get_signatory_config()
            if sig:
                self.signatory_config_id = sig.id
        return self.env.ref('custom_recruitment.action_report_internal_promotion_letter').report_action(self)

    def action_send_promotion_notification(self):
        from .cc_dispatch_service import dispatch_letter_cc_notifications
        for rec in self:
            if not rec.emp_name:
                continue
            if not rec.promotion_ref_no:
                seq_val = rec.env['ir.sequence'].next_by_code('bunna.internal.promotion.letter')
                rec.promotion_ref_no = seq_val or ('BB/POMD/%04d/%s' % (rec.id, fields.Date.today().year))
            if not rec.promotion_date:
                rec.promotion_date = fields.Date.context_today(rec)
            if not rec.promoted_salary or rec.promoted_salary <= 0:
                rec.promoted_salary = rec.get_promoted_salary_figure()
            if not rec.signatory_config_id:
                sig = rec.get_signatory_config()
                if sig:
                    rec.signatory_config_id = sig.id

            ref_no = rec.promotion_ref_no or 'N/A'
            unit_type_msg = _("Same Work Unit") if rec.promotion_type == 'same_unit' else _("Different Work Unit (Pending Release)")
            letter_type_msg = _("Different Work Unit with Release Clause") if rec.promotion_type == 'diff_unit' else _("Same Work Unit")
            pos_title = rec.get_new_job_position_name() or 'N/A'
            job_grade = rec.get_new_job_grade_name() or 'N/A'
            target_unit = rec.get_target_work_unit_name() or 'N/A'

            # 1. Generate official PDF attachment
            attachments = []
            report = rec.env.ref('custom_recruitment.action_report_internal_promotion_letter', raise_if_not_found=False)
            if report:
                try:
                    pdf_content, _dummy = rec.env['ir.actions.report']._render_qweb_pdf(
                        'custom_recruitment.action_report_internal_promotion_letter', [rec.id]
                    )
                    clean_name = (rec.emp_name.name or 'Employee').replace(' ', '_')
                    attachment = rec.env['ir.attachment'].sudo().create({
                        'name': f"Internal_Promotion_Letter_{clean_name}.pdf",
                        'type': 'binary',
                        'raw': pdf_content,
                        'res_model': 'new.internal.recruitment.selected.candidates',
                        'res_id': rec.id,
                        'mimetype': 'application/pdf',
                    })
                    attachments.append(attachment.id)
                except Exception as e:
                    _logger.warning("Failed to render PDF for promotion letter: %s", e)

            # 2. Email & Discuss notification to the promoted employee
            emp_email = (rec.emp_name.work_email or rec.emp_name.private_email or '').strip()
            mail_server = rec.env['ir.mail_server'].sudo().search([('active', '=', True)], order='sequence, id', limit=1)
            cfg_from = rec.env['ir.config_parameter'].sudo().get_param('mail.default.from')
            sender_email = (cfg_from or (mail_server.smtp_user if mail_server else False) or 'natnael.negussie@bunnabanksc.com').strip()
            sender_formatted = f'"Bunna Bank Recruitment" <{sender_email}>'

            details_html = (
                f"• Promoted Employee: <b>{rec.emp_name.name}</b><br/>"
                f"• Promotion Reference: <b>{ref_no}</b><br/>"
                f"• New Position: <b>{pos_title}</b><br/>"
                f"• Job Grade: <b>{job_grade}</b><br/>"
                f"• Target Work Unit: <b>{target_unit}</b><br/>"
                f"• Movement Type: <i>{unit_type_msg}</i>"
            )

            if emp_email:
                emp_body = _(
                    "<div style='font-family: Arial, sans-serif; font-size: 14px; color: #222222; line-height: 1.6; max-width: 650px;'>"
                    "<p>Dear <strong>%s</strong>,</p>"
                    "<p>Congratulations! Management is pleased to inform you of your official promotion at Bunna Bank S.C.<br/>"
                    "You are promoted to <strong>%s</strong> (Grade: <strong>%s</strong>) assigned to <strong>%s</strong>.</p>"
                    "<div style='background-color: #f8f9fa; border-left: 4px solid #4A2E1A; padding: 12px; margin: 15px 0;'>"
                    "%s"
                    "</div>"
                    "<p>Please find attached your official <strong>Promotion Letter</strong> for your records and onboarding.</p>"
                    "<br/>"
                    "<p style='margin-bottom: 2px;'>Sincerely yours,</p>"
                    "<strong>%s</strong><br/>"
                    "<strong>Bunna Bank S.C.</strong>"
                    "</div>"
                ) % (rec.emp_name.name, pos_title, job_grade, target_unit, details_html, rec.get_signatory_name() or 'People Operation Management Directorate')

                mail_vals = {
                    'subject': _("Official Promotion Letter - %s - Bunna Bank S.C.") % rec.emp_name.name,
                    'body_html': emp_body,
                    'email_from': sender_formatted,
                    'email_to': emp_email,
                    'reply_to': sender_formatted,
                    'mail_server_id': mail_server.id if mail_server else False,
                    'attachment_ids': [(6, 0, attachments)] if attachments else [],
                }
                try:
                    mail = rec.env['mail.mail'].sudo().create(mail_vals)
                    mail.send()
                except Exception as mail_ex:
                    _logger.warning("Promotion letter email dispatch to employee warning: %s", mail_ex)

            # Discuss message on employee & selection record
            if not rec.promotion_letter_issue_date:
                rec.promotion_letter_issue_date = fields.Date.context_today(rec)
            body_html = Markup(
                "<b>%(title)s: %(emp_name)s</b><br/>"
                "%(details)s<br/>"
                "• Official Promotion Letter has been issued and dispatched."
            ) % {
                'title': _("Internal Promotion Notification"),
                'emp_name': rec.emp_name.name,
                'details': Markup(details_html),
            }
            if rec.new_int_sel_cand:
                rec.new_int_sel_cand.message_post(body=body_html, message_type='notification', attachment_ids=attachments)
            if hasattr(rec.emp_name, 'message_post'):
                rec.emp_name.message_post(body=body_html, message_type='notification', attachment_ids=attachments)

            # 3. DISPATCH CC NOTIFICATIONS (Discuss + Email) TO RESPECTIVE WORK UNIT MANAGERS
            cc_lines = rec.get_promotion_letter_cc_lines()
            if cc_lines:
                dispatch_letter_cc_notifications(
                    rec,
                    cc_lines,
                    letter_title=_("Internal Promotion Letter"),
                    letter_subject=_("Promotion of %s to %s") % (rec.emp_name.name, pos_title),
                    details_html=details_html,
                    attachment_ids=attachments,
                    candidate_emp=rec.emp_name,
                    target_ou=rec.assigned_work_unit_id or (getattr(rec, 'vacancy_id', False) and getattr(rec.vacancy_id, 'operating_unit_id', False))
                )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Promotion Notifications & CC Dispatched'),
                'message': _('Official promotion letters and CC notifications were successfully dispatched via Discuss and Work Email to candidate(s) and respective CC work unit managers.'),
                'type': 'success',
                'sticky': False,
            }
        }

    @api.depends(
        'assigned_work_unit_id', 'current_work_unit', 'preferred_location',
        'vacancy_id',
        'new_int_sel_cand.job_location', 'new_int_sel_cand.vacancy_id',
        'emp_name', 'emp_name.default_operating_unit_id',
        'acceptance_status'
    )
    def _compute_promotion_type(self):
        for rec in self:
            cand_unit = rec.get_current_work_unit_name()
            if not cand_unit and rec.emp_name and getattr(rec.emp_name, 'default_operating_unit_id', False):
                cand_unit = rec.emp_name.default_operating_unit_id.name or ''
            cand_unit = (cand_unit or '').strip().lower()

            target_unit = rec.get_target_work_unit_name()
            if not target_unit and rec.vacancy_id:
                vac = rec.vacancy_id
                if isinstance(vac, int):
                    vac = self.env['job.vacancy'].browse(vac)
                if vac and vac.exists():
                    target_unit = (vac.operating_unit_id.name if getattr(vac, 'operating_unit_id', False) else '') or vac.job_location or ''
            if not target_unit and rec.new_int_sel_cand and rec.new_int_sel_cand.job_location:
                target_unit = rec.new_int_sel_cand.job_location or ''
            if not target_unit and rec.new_int_sel_cand and getattr(rec.new_int_sel_cand, 'vacancy_id', False):
                vac = rec.new_int_sel_cand.vacancy_id
                if isinstance(vac, int) and vac > 0:
                    vac = self.env['job.vacancy'].browse(vac)
                if vac and hasattr(vac, 'operating_unit_id') and vac.operating_unit_id:
                    target_unit = vac.operating_unit_id.name or ''
            target_unit = (target_unit or '').strip().lower()

            if cand_unit and target_unit and cand_unit != target_unit:
                rec.promotion_type = 'diff_unit'
            else:
                rec.promotion_type = 'same_unit'

            if rec.acceptance_status == 'accepted':
                if rec.promotion_type == 'same_unit':
                    rec.promotion_status = 'promoted'
                elif rec.promotion_type == 'diff_unit' and rec.promotion_status not in ('promoted', 'released'):
                    rec.promotion_status = 'pending_release'
            elif rec.acceptance_status == 'rejected':
                rec.promotion_status = 'draft'
            elif not rec.promotion_status:
                rec.promotion_status = 'draft'

    @api.depends('emp_name')
    def _compute_coach_id(self):
        for rec in self:
            if rec.emp_name:
                rec.coach_id = rec.emp_name.coach_id or rec.emp_name.parent_id or (rec.emp_name.department_id.manager_id if rec.emp_name.department_id else False)
            else:
                rec.coach_id = False

    def _get_releasing_managers(self):
        """Return hr.employee recordset of all authorized releasing managers for this candidate."""
        self.ensure_one()
        emp = self.emp_name
        managers = self.env['hr.employee']
        if not emp:
            return managers
        if self.coach_id:
            managers |= self.coach_id
        if emp.coach_id:
            managers |= emp.coach_id
        if emp.parent_id:
            managers |= emp.parent_id
        if getattr(emp, 'department_id', False) and emp.department_id.manager_id:
            managers |= emp.department_id.manager_id
        if getattr(emp, 'default_operating_unit_id', False) and getattr(emp.default_operating_unit_id, 'manager_id', False) and emp.default_operating_unit_id.manager_id:
            managers |= emp.default_operating_unit_id.manager_id
        if getattr(self, 'transfer_request_id', False) and self.transfer_request_id and self.transfer_request_id.releasing_manager_id:
            managers |= self.transfer_request_id.releasing_manager_id
        return managers


    def _notify_releasing_manager_to_release(self):
        """
        Send Discuss Inbox notification + work email to the releasing manager
        (coach_id / parent_id) of the selected employee, instructing them to
        complete the Release Form via:
          Employees → Employee Service → Release Form
        """
        self.ensure_one()
        try:
            emp = self.sudo().emp_name
            if not emp:
                return

            releasing_managers = self.sudo()._get_releasing_managers()
            if not releasing_managers:
                _logger.warning(
                    "[_notify_releasing_manager_to_release] No releasing manager found for employee %s",
                    emp.name
                )
                return

            pos_title = self.get_new_job_position_name() or 'N/A'
            target_unit = self.get_target_work_unit_name() or 'N/A'
            ref_no = self.promotion_ref_no or 'N/A'

            # Build navigation URL: /odoo/employees → Employee Service → Release Form
            base_url = (self.get_base_url() or self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')
            release_form_url = "%s/odoo/employees" % base_url if base_url else "/odoo/employees"

            # Try to get the specific action URL for the Release Form menu
            release_action = self.env.ref(
                'custom_recruitment.action_candidate_release_forms',
                raise_if_not_found=False
            )
            if release_action:
                release_form_url = "%s/odoo/action-%s" % (base_url, release_action.id)

            nav_path = "Employees → Employee Service → Release Form"

            subject = _("Action Required: Please Release Employee %s for Promotion") % emp.name

            signoff_html = get_sender_signoff_html(self.env, self.env.user)
            signoff_text = get_sender_signoff_text(self.env, self.env.user)

            body_html = Markup(
                "<p>Dear <b>%(mgr_name)s</b>,</p>"
                "<p>This is to inform you that your employee <b>%(emp_name)s</b> has been officially "
                "selected and promoted to the position of <b>%(position)s</b> at "
                "<b>%(target_unit)s</b> (Ref: %(ref_no)s).</p>"
                "<p>As the releasing manager, you are kindly requested to complete the "
                "<b>Release Form</b> to officially release the employee from your work unit.</p>"
                "<div style='background-color:#f8f9fa;border-left:4px solid #4A2E1A;padding:12px;margin:15px 0;'>"
                "<b>How to access the Release Form:</b><br/>"
                "Navigation: <b>%(nav_path)s</b><br/>"
                "<a href='%(url)s' style='color:#4A2E1A;font-weight:bold;'>Click here to open Release Form</a>"
                "</div>"
                "<p>Please complete this process at the earliest to allow the employee to assume "
                "their new responsibilities.</p>"
                f"<p>Thank you,<br/>{signoff_html}</p>"
            ) % {
                'mgr_name': '%(mgr_name)s',   # replaced per manager below
                'emp_name': emp.name,
                'position': pos_title,
                'target_unit': target_unit,
                'ref_no': ref_no,
                'nav_path': nav_path,
                'url': release_form_url,
            }

            mail_server = self.env['ir.mail_server'].sudo().search([('active', '=', True)], order='sequence, id', limit=1)
            cfg_from = self.env['ir.config_parameter'].sudo().get_param('mail.default.from')
            sender_email = (cfg_from or (mail_server.smtp_user if mail_server else False) or 'natnael.negussie@bunnabanksc.com').strip()
            sender_formatted = f'"Bunna Bank Recruitment" <{sender_email}>'

            for mgr in releasing_managers:
                mgr_name = mgr.name or 'Manager'
                per_mgr_body = Markup(
                    "<p>Dear <b>%(mgr_name)s</b>,</p>"
                    "<p>This is to inform you that your employee <b>%(emp_name)s</b> has been officially "
                    "selected and promoted to the position of <b>%(position)s</b> at "
                    "<b>%(target_unit)s</b> (Ref: %(ref_no)s).</p>"
                    "<p>As the releasing manager, you are kindly requested to complete the "
                    "<b>Release Form</b> to officially release the employee from your work unit.</p>"
                    "<div style='background-color:#f8f9fa;border-left:4px solid #4A2E1A;padding:12px;margin:15px 0;'>"
                    "<b>How to access the Release Form:</b><br/>"
                    "Navigation: <b>%(nav_path)s</b><br/>"
                    "<a href='%(url)s' style='color:#4A2E1A;font-weight:bold;'>Click here to open Release Form</a>"
                    "</div>"
                    "<p>Please complete this process at the earliest to allow the employee to assume "
                    "their new responsibilities.</p>"
                    f"<p>Thank you,<br/>{signoff_html}</p>"
                ) % {
                    'mgr_name': mgr_name,
                    'emp_name': emp.name,
                    'position': pos_title,
                    'target_unit': target_unit,
                    'ref_no': ref_no,
                    'nav_path': nav_path,
                    'url': release_form_url,
                }

                # 1. Discuss Inbox notification (personal message to manager's user)
                if mgr.user_id:
                    try:
                        discuss_body = (
                            f"Dear {mgr_name},\n\n"
                            f"This is to inform you that your employee {emp.name} has been officially "
                            f"selected and promoted to the position of {pos_title} at "
                            f"{target_unit} (Ref: {ref_no}).\n\n"
                            f"As the releasing manager, you are kindly requested to complete the "
                            f"Release Form to officially release the employee from your work unit.\n\n"
                            f"• How to access the Release Form: {nav_path}\n"
                            f"• Direct link: {release_form_url}\n\n"
                            f"Please complete this process at the earliest to allow the employee to assume "
                            f"their new responsibilities.\n\n"
                            f"Thank you,\n"
                            f"{signoff_text}"
                        )
                        mgr_sudo = mgr.sudo()
                        mgr_partner_id = mgr_sudo.user_id.partner_id.id if (mgr_sudo.user_id and mgr_sudo.user_id.partner_id) else False
                        if mgr_partner_id:
                            self.env['mail.message'].sudo().create({
                                'message_type': 'notification',
                                'subtype_id': self.env.ref('mail.mt_comment').id,
                                'body': discuss_body,
                                'subject': subject,
                                'author_id': self.env.user.partner_id.id,
                                'partner_ids': [(4, mgr_partner_id)],
                                'notification_ids': [(0, 0, {
                                    'res_partner_id': mgr_partner_id,
                                    'notification_type': 'inbox',
                                    'notification_status': 'ready',
                                })],
                                'model': self._name,
                                'res_id': self.id,
                            })
                    except Exception as dm_err:
                        _logger.warning("[_notify_releasing_manager] Discuss inbox failed for %s: %s", mgr_name, dm_err)

                # 2. Work email to the manager
                mgr_work_email = (mgr.work_email or '').strip()
                if mgr_work_email:
                    try:
                        mail = self.env['mail.mail'].sudo().create({
                            'subject': subject,
                            'body_html': per_mgr_body,
                            'email_from': sender_formatted,
                            'email_to': mgr_work_email,
                            'reply_to': sender_formatted,
                            'mail_server_id': mail_server.id if mail_server else False,
                        })
                        mail.send()
                    except Exception as mail_err:
                        _logger.warning("[_notify_releasing_manager] Email failed for %s (%s): %s", mgr_name, mgr_work_email, mail_err)

            # 3. Post chatter note on the selection record
            if self.new_int_sel_cand:
                mgr_names = ", ".join(filter(None, releasing_managers.mapped('name'))) or 'N/A'
                try:
                    self.new_int_sel_cand.sudo().message_post(
                        body=Markup(
                            "<b>📋 Release Notification Sent</b><br/>"
                            "Employee: <b>%(emp)s</b> (Pending Release)<br/>"
                            "Releasing Manager(s) Notified: <b>%(mgrs)s</b><br/>"
                            "Navigation sent: %(nav)s"
                        ) % {
                            'emp': emp.name,
                            'mgrs': mgr_names,
                            'nav': nav_path,
                        },
                        message_type='notification',
                    )
                except Exception as chatter_err:
                    _logger.warning("[_notify_releasing_manager] Chatter post failed: %s", chatter_err)

        except Exception as e:
            _logger.warning("[_notify_releasing_manager_to_release] Unexpected error: %s", e)

    def _check_current_user_is_releasing_manager(self):
        """Enforce that ONLY the respective manager/coach of the selected employee can open and complete the release form."""
        self.ensure_one()
        current_user = self.env.user
        emp = self.sudo().emp_name
        if not emp:
            return True

        # 1. Candidate cannot release themselves
        if emp.user_id and emp.user_id.id == current_user.id:
            raise ValidationError(_(
                "Permission Denied: Employee '%s' cannot complete their own release form. "
                "Only their respective manager is authorized to complete the release form."
            ) % (emp.name or emp.display_name))

        # 2. Collect authorized releasing manager employee records
        mgr_employees = self.sudo()._get_releasing_managers()
        authorized_user_ids = {m.user_id.id for m in mgr_employees if m.user_id}
        current_emps = self.env['hr.employee'].sudo().search([('user_id', '=', current_user.id)])
        is_authorized = (current_user.id in authorized_user_ids) or bool(current_emps and any(e in mgr_employees for e in current_emps))

        if not is_authorized:
            mgr_names = ", ".join(filter(None, mgr_employees.mapped('name'))) or _("the assigned coach/manager")
            raise ValidationError(_(
                "Permission Denied: Only the respective manager (%s) of employee '%s' can complete and confirm the release form."
            ) % (mgr_names, emp.name or emp.display_name))
        return True

    def action_open_release_wizard(self):
        self.ensure_one()
        self._check_current_user_is_releasing_manager()
        self = self.sudo()
        if self.is_lateral_transfer:
            if self.transfer_type == 'same_unit':
                raise UserError(_("This candidate is transferred within the Same Work Unit. No release form is required as employee master data is updated automatically."))
        elif self.promotion_type == 'same_unit':
            raise UserError(_("This candidate is promoted within the Same Work Unit. No release form is required as employee master data and versioned contract records are updated automatically."))

        emp = self.emp_name.sudo() if self.emp_name else False
        if emp and self.acceptance_status == 'accepted' and getattr(emp, 'movement_status', 'none') != 'pending_release':
            self._apply_preliminary_assignment()
        parent_rec = self.new_int_sel_cand.sudo() if self.new_int_sel_cand else False

        if self.transfer_request_id:
            tr = self.transfer_request_id.sudo()
            curr_pos = tr.current_job_position_id.name if tr.current_job_position_id else (emp.job_position.name if emp and emp.job_position else False)
            curr_unit = tr.current_operating_unit_id.name if tr.current_operating_unit_id else (emp.default_operating_unit_id.name if emp and emp.default_operating_unit_id else False)
            target_unit = tr.target_operating_unit_id.name or tr.requested_operating_unit_id.name or 'Target Branch'
            new_job = tr.target_job_position_id
            new_grade_str = tr.target_job_grade_id.grade_name if tr.target_job_grade_id else (tr.current_job_grade_id.grade_name if tr.current_job_grade_id else False)
            coach = self.coach_id or tr.releasing_manager_id or (emp.coach_id or emp.parent_id if emp else False)
            return {
                'name': _('Candidate Release Form (Lateral Transfer)'),
                'type': 'ir.actions.act_window',
                'res_model': 'new.internal.recruitment.release.wizard',
                'view_mode': 'form',
                'target': 'new',
                'context': {
                    'default_candidate_id': self.id,
                    'default_employee_id': emp.id if emp else False,
                    'default_current_position': _format_clean_text(curr_pos) or 'N/A',
                    'default_current_work_unit': _format_clean_text(curr_unit) or 'N/A',
                    'default_target_work_unit': _format_clean_text(target_unit) or 'N/A',
                    'default_new_job_position_id': new_job.id if new_job else False,
                    'default_new_job_grade': _format_clean_text(new_grade_str) or 'N/A',
                    'default_coach_id': coach.id if coach else False,
                    'active_id': self.id,
                    'active_model': self._name,
                }
            }

        # 1. Current Position (Ref #1)
        curr_pos = self.emp_position
        if not curr_pos and emp:
            curr_pos = (
                (emp.job_position.name if hasattr(emp, 'job_position') and emp.job_position else False) or
                (emp.job_id.name if hasattr(emp, 'job_id') and emp.job_id else False) or
                (emp.job_name if hasattr(emp, 'job_name') and emp.job_name else False) or
                getattr(emp, 'job_title', False)
            )

        # 2. Current Work Unit (Ref #1)
        curr_unit = self.current_work_unit
        if not curr_unit and emp:
            curr_unit = (
                (emp.default_operating_unit_id.name if getattr(emp, 'default_operating_unit_id', False) and emp.default_operating_unit_id else False) or
                (emp.department_id.operating_unit_id.name if getattr(emp, 'department_id', False) and emp.department_id and getattr(emp.department_id, 'operating_unit_id', False) and emp.department_id.operating_unit_id else False) or
                (emp.operating_unit_ids[0].name if getattr(emp, 'operating_unit_ids', False) and emp.operating_unit_ids else False)
            )

        # 3. Target Placement Work Unit (Ref #2)
        target_unit = self.preferred_location or (parent_rec.job_location if parent_rec else False)

        # 4. Vacancy Lookup
        vac = False
        if parent_rec:
            vac_id = getattr(parent_rec, 'vacancy_id', False)
            if isinstance(vac_id, int) and vac_id > 0:
                vac = self.env['job.vacancy'].browse(vac_id)
            elif hasattr(vac_id, 'operating_unit_id'):
                vac = vac_id
            if not vac and getattr(parent_rec, 'vacancy_reference', False):
                vac = self.env['job.vacancy'].search([('reference', '=', parent_rec.vacancy_reference)], limit=1)

        if not vac and getattr(self, 'vacancy_id', False):
            c_vac_id = self.vacancy_id
            if isinstance(c_vac_id, int) and c_vac_id > 0:
                vac = self.env['job.vacancy'].browse(c_vac_id)

        if not target_unit and vac and vac.exists():
            if hasattr(vac, 'hiring_details') and vac.hiring_details:
                units = [hd.work_unit.name for hd in vac.hiring_details if hd.work_unit and hd.work_unit.name]
                if units:
                    target_unit = ", ".join(dict.fromkeys(units))
            if not target_unit and vac.operating_unit_id and vac.operating_unit_id.name:
                target_unit = vac.operating_unit_id.name

        # 5. New Job Position & Grade
        new_job = parent_rec.job_position if parent_rec and parent_rec.job_position else (vac.job_position if vac and vac.exists() else False)

        new_grade_str = False
        if vac and vac.exists():
            if getattr(vac, 'grade', False) and vac.grade and vac.grade.grade_name:
                new_grade_str = vac.grade.grade_name
            elif getattr(vac, 'job_grade', False) and vac.job_grade and vac.job_grade.grade_name:
                new_grade_str = vac.job_grade.grade_name
        if not new_grade_str and new_job:
            if getattr(new_job, 'grade', False) and new_job.grade and new_job.grade.grade_name:
                new_grade_str = new_job.grade.grade_name
            elif getattr(new_job, 'job_grade', False) and new_job.job_grade and new_job.job_grade.grade_name:
                new_grade_str = new_job.job_grade.grade_name
        if not new_grade_str and parent_rec and parent_rec.job_grade:
            new_grade_str = parent_rec.job_grade

        # 6. Coach / Manager
        coach = self.coach_id or (
            emp.coach_id or emp.parent_id if emp else False
        )

        return {
            'name': _('Candidate Release Form (Different Work Unit)'),
            'type': 'ir.actions.act_window',
            'res_model': 'new.internal.recruitment.release.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_candidate_id': self.id,
                'default_employee_id': emp.id if emp else False,
                'default_current_position': _format_clean_text(curr_pos) or 'N/A',
                'default_current_work_unit': _format_clean_text(curr_unit) or 'N/A',
                'default_target_work_unit': _format_clean_text(target_unit) or 'N/A',
                'default_new_job_position_id': new_job.id if new_job else False,
                'default_new_job_grade': _format_clean_text(new_grade_str) or 'N/A',
                'default_coach_id': coach.id if coach else False,
                'active_id': self.id,
                'active_model': self._name,
            }
        }
    
    @api.depends('emp_name', 'emp_name.job_position', 'emp_name.job_id', 'emp_name.department_id', 'emp_name.default_operating_unit_id')
    def _compute_employee_details(self):
        for record in self:
            if record.emp_name:
                pos_val = record.emp_name.job_position.name if record.emp_name.job_position else (record.emp_name.job_id.name if record.emp_name.job_id else False)
                dept_val = record.emp_name.department_id.name if record.emp_name.department_id else False
                unit_val = record.emp_name.default_operating_unit_id.name if getattr(record.emp_name, 'default_operating_unit_id', False) else False

                record.emp_position = _format_clean_text(pos_val)
                record.current_department = _format_clean_text(dept_val)
                record.current_work_unit = _format_clean_text(unit_val)
            else:
                record.emp_position = False
                record.current_department = False
                record.current_work_unit = False

    @api.onchange('emp_name')
    def _onchange_emp_name_prefill_pms(self):
        """Pre-fill PMS score, experience, service, and application date when employee is selected.
        HR can freely override the values afterward."""
        today = fields.Date.context_today(self)
        for record in self:
            if record.emp_name:
                emp = record.emp_name
                contract_pms = emp.contract_id.pms_score if emp.contract_id else 0.0
                if not record.pms_score:
                    record.pms_score = contract_pms or 0.0
                if not record.application_date:
                    record.application_date = record._find_application_date()

                # 1. Company Experience (starting from hire date)
                comp_years = 0.0
                hire_date = (
                    getattr(emp, 'service_start_date', False)
                    or getattr(emp, 'service_hire_date', False)
                    or getattr(emp, 'first_contract_date', False)
                    or getattr(emp, 'joining_date', False)
                )
                if hire_date:
                    comp_years = round((today - hire_date).days / 365.25, 2)
                elif getattr(emp, 'months_of_service', False):
                    comp_years = round(emp.months_of_service / 12.0, 2)
                record.service_in_company = comp_years

                # 2. Previous Experience & Banking vs Non-Banking breakdown
                prev_banking_years = 0.0
                prev_non_banking_years = 0.0
                if hasattr(emp, 'previous_occupation_ids') and emp.previous_occupation_ids:
                    for occ in emp.previous_occupation_ids:
                        dur = 0.0
                        if occ.from_date and occ.to_date and occ.to_date > occ.from_date:
                            dur = (occ.to_date - occ.from_date).days / 365.25
                        elif getattr(occ, 'duration_years', False):
                            dur = occ.duration_years

                        is_banking = bool(
                            getattr(occ, 'banking_experience', False)
                            or getattr(occ, 'experience_type', '') == 'banking'
                            or 'bank' in (getattr(occ, 'organization', '') or '').lower()
                        )
                        if is_banking:
                            prev_banking_years += dur
                        else:
                            prev_non_banking_years += dur

                prev_banking_years = round(prev_banking_years, 2)
                prev_non_banking_years = round(prev_non_banking_years, 2)
                prev_years = round(prev_banking_years + prev_non_banking_years, 2)

                vac = False
                if getattr(record, 'vacancy_id', False):
                    vac = self.env['job.vacancy'].browse(record.vacancy_id)
                if not vac or not vac.exists():
                    parent_sel = record.new_int_sel_cand if hasattr(record, 'new_int_sel_cand') else False
                    if parent_sel and getattr(parent_sel, 'vacancy_id', False):
                        vac = self.env['job.vacancy'].browse(parent_sel.vacancy_id)
                    elif parent_sel and getattr(parent_sel, 'vacancy_reference', False):
                        vac = self.env['job.vacancy'].search([('reference', '=', parent_sel.vacancy_reference)], limit=1)

                is_lat = False
                if parent_sel and getattr(parent_sel, 'is_lateral_transfer', False):
                    is_lat = True
                elif vac and vac.exists():
                    is_lat = vac.transfer_eval_mode == 'transfer_matrix_only' or vac.internal_movement_type in ('lateral', 'transfer') or 'LAT' in (vac.reference or '').upper()

                full_credit = getattr(vac, 'full_non_banking_credit', False) if (vac and vac.exists()) else False
                nb_weight = 1.0 if full_credit else 0.5

                record.banking_experience = round(comp_years + prev_banking_years, 2)
                record.non_banking_experience = prev_non_banking_years
                record.previous_experience = prev_years

                # 3. Total Credited Experience = Banking Experience + (Non-Banking Experience * Weight)
                # For transfer vacancies, Total Experience strictly focuses on current company experience only
                if is_lat:
                    record.relevant_experience = comp_years
                else:
                    record.relevant_experience = round(comp_years + prev_banking_years + (prev_non_banking_years * nb_weight), 2)

                # 4. Service in Current Position
                pos_years = 0.0
                pos_date = False
                job_pos_id = emp.job_position.id if emp.job_position else (emp.job_id.id if getattr(emp, 'job_id', False) else False)
                if job_pos_id and 'hr.job.history' in self.env:
                    j_hist = self.env['hr.job.history'].sudo().search([
                        ('employee_id', '=', emp.id),
                        '|', ('to_job_id', '=', job_pos_id), ('job_id', '=', job_pos_id),
                    ], order='job_history_start_date desc, id desc', limit=1)
                    if j_hist and j_hist.job_history_start_date:
                        pos_date = j_hist.job_history_start_date
                if not pos_date:
                    pos_date = hire_date
                if pos_date:
                    pos_years = round((today - pos_date).days / 365.25, 2)
                record.service_in_current_position = pos_years

                # 5. Service in Current Location (Branch / Operating Unit)
                # Continuous service in current location regardless of position changes or promotions
                loc_date = False
                ou_id = emp.default_operating_unit_id.id if emp and getattr(emp, 'default_operating_unit_id', False) else False
                if ou_id and 'hr.job.history' in self.env:
                    jhs = self.env['hr.job.history'].sudo().search([
                        ('employee_id', '=', emp.id),
                        ('job_history_start_date', '!=', False),
                    ], order='job_history_start_date desc, id desc')
                    started_matching = False
                    for h in jhs:
                        h_ou = (h.to_operating_unit_id.id if h.to_operating_unit_id else False) or (h.operating_unit_id.id if h.operating_unit_id else False)
                        if h_ou == ou_id:
                            loc_date = h.job_history_start_date
                            started_matching = True
                        elif started_matching:
                            break

                if not loc_date:
                    loc_date = pos_date or (hire_date if emp else False)
                record.service_in_current_location = round((today - loc_date).days / 365.25, 2) if loc_date else 0.0

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        today = fields.Date.context_today(self)
        for cand in records:
            if cand.emp_name and (not cand.service_in_company or not cand.service_in_current_location or not cand.relevant_experience):
                emp = cand.emp_name
                hire_date = (
                    getattr(emp, 'service_start_date', False)
                    or getattr(emp, 'service_hire_date', False)
                    or getattr(emp, 'first_contract_date', False)
                    or getattr(emp, 'joining_date', False)
                )
                comp_years = round((today - hire_date).days / 365.25, 2) if hire_date else (round(emp.months_of_service / 12.0, 2) if getattr(emp, 'months_of_service', False) else 0.0)
                prev_banking_years = 0.0
                prev_non_banking_years = 0.0
                if hasattr(emp, 'previous_occupation_ids') and emp.previous_occupation_ids:
                    for occ in emp.previous_occupation_ids:
                        dur = 0.0
                        if occ.from_date and occ.to_date and occ.to_date > occ.from_date:
                            dur = (occ.to_date - occ.from_date).days / 365.25
                        elif getattr(occ, 'duration_years', False):
                            dur = occ.duration_years

                        is_banking = bool(
                            getattr(occ, 'banking_experience', False)
                            or getattr(occ, 'experience_type', '') == 'banking'
                            or 'bank' in (getattr(occ, 'organization', '') or '').lower()
                        )
                        if is_banking:
                            prev_banking_years += dur
                        else:
                            prev_non_banking_years += dur

                prev_banking_years = round(prev_banking_years, 2)
                prev_non_banking_years = round(prev_non_banking_years, 2)
                prev_years = round(prev_banking_years + prev_non_banking_years, 2)

                vac = False
                parent_sel = cand.new_int_sel_cand if hasattr(cand, 'new_int_sel_cand') else False
                if getattr(cand, 'vacancy_id', False):
                    vac = self.env['job.vacancy'].browse(cand.vacancy_id)
                if not vac or not vac.exists():
                    if parent_sel and getattr(parent_sel, 'vacancy_id', False):
                        vac = self.env['job.vacancy'].browse(parent_sel.vacancy_id)
                    elif parent_sel and getattr(parent_sel, 'vacancy_reference', False):
                        vac = self.env['job.vacancy'].search([('reference', '=', parent_sel.vacancy_reference)], limit=1)

                is_lat = False
                if parent_sel and getattr(parent_sel, 'is_lateral_transfer', False):
                    is_lat = True
                elif vac and vac.exists():
                    is_lat = vac.transfer_eval_mode == 'transfer_matrix_only' or vac.internal_movement_type in ('lateral', 'transfer') or 'LAT' in (vac.reference or '').upper()

                full_credit = getattr(vac, 'full_non_banking_credit', False) if (vac and vac.exists()) else False
                nb_weight = 1.0 if full_credit else 0.5
                tot_exp = comp_years if is_lat else round(comp_years + prev_banking_years + (prev_non_banking_years * nb_weight), 2)
                cand_banking = comp_years if is_lat else round(comp_years + prev_banking_years, 2)
                cand_non_banking = 0.0 if is_lat else prev_non_banking_years

                TransferReq = self.env.get('employee.transfer.request')
                pos_date = False
                job_pos_id = emp.job_position.id if emp.job_position else (emp.job_id.id if getattr(emp, 'job_id', False) else False)
                if job_pos_id and 'hr.job.history' in self.env:
                    j_hist = self.env['hr.job.history'].sudo().search([
                        ('employee_id', '=', emp.id),
                        '|', ('to_job_id', '=', job_pos_id), ('job_id', '=', job_pos_id),
                    ], order='job_history_start_date desc, id desc', limit=1)
                    if j_hist and j_hist.job_history_start_date:
                        pos_date = j_hist.job_history_start_date
                if not pos_date:
                    pos_date = hire_date
                pos_years = round((today - pos_date).days / 365.25, 2) if pos_date else 0.0

                loc_date = False
                ou_id = emp.default_operating_unit_id if emp and getattr(emp, 'default_operating_unit_id', False) else False
                if TransferReq and hasattr(TransferReq, '_get_employee_continuous_location_date'):
                    loc_date = TransferReq._get_employee_continuous_location_date(emp, ou_id)
                if not loc_date:
                    loc_date = pos_date or hire_date
                loc_years = round((today - loc_date).days / 365.25, 2) if loc_date else 0.0

                vals_to_write = {}
                if not cand.service_in_company:
                    vals_to_write['service_in_company'] = comp_years
                if not cand.previous_experience:
                    vals_to_write['previous_experience'] = prev_years
                if not cand.banking_experience:
                    vals_to_write['banking_experience'] = cand_banking
                if not cand.non_banking_experience:
                    vals_to_write['non_banking_experience'] = cand_non_banking
                if not cand.relevant_experience:
                    vals_to_write['relevant_experience'] = tot_exp
                if not cand.service_in_current_position:
                    vals_to_write['service_in_current_position'] = pos_years
                if not cand.service_in_current_location:
                    vals_to_write['service_in_current_location'] = loc_years
                if vals_to_write:
                    cand.write(vals_to_write)
        return records

class InternalRecruitmentPanel(models.Model):
    _name = "new.internal.recruitment.panel"
    _description = "New Internal Recruitment Panel"

    emp_name = fields.Many2one("hr.employee", string="Name")
    active = fields.Boolean(default=True)

    def _grant_panel_member_group(self):
        group_panel = self.env.ref("assessment_system.group_assessment_panel_member", raise_if_not_found=False)
        if not group_panel:
            return
        for rec in self:
            if rec.emp_name and rec.emp_name.user_id:
                user = rec.emp_name.user_id
                groups = getattr(user, 'group_ids', False) or getattr(user, 'groups_id', False)
                if groups is not False and group_panel not in groups:
                    field_name = 'group_ids' if 'group_ids' in user._fields else 'groups_id'
                    user.sudo().write({field_name: [(4, group_panel.id)]})

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._grant_panel_member_group()
        return records

    def _check_current_user_is_panel_member(self):
        """Ensure that only the assigned employee (or approved delegate) can accept, reject, or respond."""
        current_user = self.env.user
        current_emp = current_user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', current_user.id)], limit=1)
        for rec in self:
            assigned_emp = getattr(rec, 'emp_name', False) or getattr(rec, 'employee_id', False)
            if not assigned_emp:
                continue
            is_assigned = (
                (assigned_emp.user_id and assigned_emp.user_id == current_user) or
                (current_emp and current_emp == assigned_emp) or
                (hasattr(current_user, 'employee_ids') and assigned_emp in current_user.employee_ids)
            )
            delegate_emp = getattr(rec, 'delegate_employee_id', False)
            if not is_assigned and delegate_emp:
                is_assigned = (
                    (delegate_emp.user_id and delegate_emp.user_id == current_user) or
                    (current_emp and current_emp == delegate_emp) or
                    (hasattr(current_user, 'employee_ids') and delegate_emp in current_user.employee_ids)
                )
            if not is_assigned:
                emp_name_str = assigned_emp.name if hasattr(assigned_emp, 'name') else str(assigned_emp)
                raise ValidationError(_(
                    "Validation Error: You cannot accept or respond to this interview invitation on behalf of employee '%s'. "
                    "Only '%s' is authorized to respond to this assignment."
                ) % (emp_name_str, emp_name_str))

    def write(self, vals):
        if not self.env.su and not self.env.context.get('bypass_panel_check'):
            if vals.get('response_status') in ('accepted', 'unavailable', 'reschedule_requested', 'delegation_requested') or vals.get('accepted') is True:
                self._check_current_user_is_panel_member()
        res = super().write(vals)
        if "emp_name" in vals:
            self._grant_panel_member_group()
        return res

    def unlink(self):
        """ Soft delete: Archive records instead of removing from DB """
        for rec in self:
            rec.write({'active': False})
        return True

    @api.constrains('emp_name', 'new_int_panel', 'active')
    def _check_duplicate_panel_member(self):
        for rec in self:
            if not rec.active or not rec.emp_name:
                continue
            if rec.new_int_panel:
                duplicates = rec.new_int_panel.new_int_rec_panel.filtered(
                    lambda l: l.active and l != rec and l.emp_name == rec.emp_name
                )
                if duplicates:
                    raise ValidationError(_(
                        "The employee '%s' is already assigned as a panel member. Duplicate panel members are not allowed for the same vacancy."
                    ) % rec.emp_name.name)
            elif rec.vacancy_id:
                duplicates = self.search([
                    ('id', '!=', rec.id),
                    ('active', '=', True),
                    ('vacancy_id', '=', rec.vacancy_id),
                    ('emp_name', '=', rec.emp_name.id),
                ])
                if duplicates:
                    raise ValidationError(_(
                        "The employee '%s' is already assigned as a panel member. Duplicate panel members are not allowed for the same vacancy."
                    ) % rec.emp_name.name)

    @api.onchange('emp_name')
    def _onchange_emp_name_prevent_duplicate(self):
        if not self.emp_name:
            return
        if self.new_int_panel and self.new_int_panel.new_int_rec_panel:
            duplicates = [
                p for p in self.new_int_panel.new_int_rec_panel
                if p != self and p.emp_name == self.emp_name
            ]
            if duplicates:
                emp_name = self.emp_name.name
                self.emp_name = False
                return {
                    'warning': {
                        'title': _("Duplicate Panel Member"),
                        'message': _("The employee '%s' is already assigned as a panel member. You cannot add the same employee multiple times.") % emp_name,
                    }
                }

    emp_position = fields.Char(string="Position")
    position_id = fields.Integer(string="Position Id")
    vacancy_id = fields.Integer(string="Vacancy ID")
    workunit_id = fields.Integer(string="Workunit Id")
    selection_criteria = fields.Selection([
                                       ('Interview', 'Interview')], string="Assessment Type", default='Interview')
    accepted = fields.Boolean(string="Accepted" ,default=False)
    panel_status= fields.Char(string="panel_status")
    select_flag = fields.Boolean(string="Select")
    new_int_panel = fields.Many2one("new.internal.recruitment.selected", string="Select Panel for Recruitment")

    job_position_id = fields.Many2one('hr.job', string="Job Position", related='new_int_panel.job_position', readonly=True)
    interview_date = fields.Datetime(string="Scheduled Date & Time", related='new_int_panel.interview_date', readonly=True)
    interview_location = fields.Text(string="Interview Location", related='new_int_panel.interview_location', readonly=True)
    vacancy_reference = fields.Char(string="Vacancy Reference", related='new_int_panel.vacancy_reference', readonly=True)

    eligible_employee_ids = fields.Many2many(
        'hr.employee',
        compute='_compute_eligible_employee_ids',
        string='Eligible Panel Employees'
    )

    def _get_eligible_panel_info(self, vac=False, sel=False):
        target_ou_ids = set()
        resp_ou_ids = set()

        def _is_district_or_branch_ou(ou_ref):
            if not ou_ref:
                return False
            try:
                curr = ou_ref
                if isinstance(ou_ref, int) and ou_ref > 0:
                    curr = self.env['operating.unit'].browse(ou_ref)
                if not curr or not curr.exists():
                    return False
                w_type = getattr(curr, 'work_unit_type', False)
                if w_type in ('district_office', 'branch', 'sub_branch', 'regional_office', 'service_center'):
                    return True
                name_str = str(getattr(curr, 'name', '') or '').lower()
                code_str = str(getattr(curr, 'code', '') or '').lower()
                return 'branch' in name_str or 'district' in name_str or 'branch' in code_str or 'district' in code_str
            except Exception:
                return False

        def _get_ho_root_and_children(ou_ref):
            res = set()
            if not ou_ref:
                return res
            curr = ou_ref
            if isinstance(ou_ref, int) and ou_ref > 0:
                curr = self.env['operating.unit'].browse(ou_ref)
            if not curr or not curr.exists():
                return res
            while curr.parent_unit and curr.parent_unit.exists() and not _is_district_or_branch_ou(curr.parent_unit):
                curr = curr.parent_unit
            res.add(curr.id)
            frontier = [curr.id]
            while frontier:
                children = self.env['operating.unit'].search([('parent_unit', 'in', frontier)])
                new_ids = set(children.ids) - res
                if not new_ids:
                    break
                res.update(new_ids)
                frontier = list(new_ids)
            return res

        # 1. Hiring Work Unit
        hiring_ou = False
        if vac and getattr(vac, 'operating_unit_id', False):
            hiring_ou = vac.operating_unit_id
        elif sel and getattr(sel, 'workunit_id', False):
            w_id = sel.workunit_id
            hiring_ou = self.env['operating.unit'].browse(w_id) if isinstance(w_id, int) else w_id
        elif sel and getattr(sel, 'job_location', False):
            ou = self.env['operating.unit'].search([('name', '=ilike', str(sel.job_location).strip())], limit=1)
            if ou:
                hiring_ou = ou
        elif self.env.context.get('parent_operating_unit_id'):
            p_ou = self.env.context.get('parent_operating_unit_id')
            hiring_ou = self.env['operating.unit'].browse(p_ou) if isinstance(p_ou, int) else p_ou
        elif self.env.context.get('parent_workunit_id'):
            p_wu = self.env.context.get('parent_workunit_id')
            hiring_ou = self.env['operating.unit'].browse(p_wu) if isinstance(p_wu, int) else p_wu

        if hiring_ou and hiring_ou.exists():
            dept = getattr(hiring_ou, 'department', False)
            dept_name = dept.name if dept else ''

            is_ho = False
            if dept_name and 'head office' in dept_name.lower():
                is_ho = True
            elif not _is_district_or_branch_ou(hiring_ou):
                is_ho = True

            if is_ho:
                # Rule 1 (Head Office): Include ONLY the Hiring Work Unit operating unit itself
                target_ou_ids.add(hiring_ou.id)
            else:
                # Rule 2 (District/Branch - Out of Head Office): Target ONLY the District operating unit
                dist_ou = False
                if dept:
                    dist_ou = self.env['operating.unit'].search([
                        ('name', '=ilike', dept.name),
                        ('work_unit_type', '=', 'district_office')
                    ], limit=1)
                    if not dist_ou:
                        dist_ou = self.env['operating.unit'].search([('name', '=ilike', dept.name)], limit=1)

                if not dist_ou and getattr(hiring_ou, 'parent_unit', False):
                    p = hiring_ou.parent_unit
                    if getattr(p, 'work_unit_type', '') == 'district_office' or 'district' in (p.name or '').lower():
                        dist_ou = p

                if not dist_ou and getattr(hiring_ou, 'district', False):
                    dist_name = hiring_ou.district
                    dist_ou = self.env['operating.unit'].search([('name', '=ilike', dist_name)], limit=1)

                if dist_ou and dist_ou.exists():
                    target_ou_ids.add(dist_ou.id)
                else:
                    target_ou_ids.add(hiring_ou.id)

        # 2. Responsible Person's Operating Unit (for both Head Office and District)
        sources = [s for s in (vac, sel) if s]
        for src in sources:
            if getattr(src, 'responsible', False) and src.responsible:
                resp_emp = src.responsible.sudo()
                if getattr(resp_emp, 'default_operating_unit_id', False):
                    resp_ou_ids.add(resp_emp.default_operating_unit_id.id)
                if getattr(resp_emp, 'user_id', False) and getattr(resp_emp.user_id, 'employee_id', False):
                    resp_user_emp = resp_emp.user_id.employee_id
                    if getattr(resp_user_emp, 'default_operating_unit_id', False):
                        resp_ou_ids.add(resp_user_emp.default_operating_unit_id.id)
            if getattr(src, 'responsible_employee', False) and src.responsible_employee:
                resp_emp = src.responsible_employee.sudo()
                if getattr(resp_emp, 'default_operating_unit_id', False):
                    resp_ou_ids.add(resp_emp.default_operating_unit_id.id)

            del_teams = getattr(src, 'vac_del_team_id', False) or getattr(src, 'new_recrt_delegation_team', False) or getattr(src, 'external_recrt_delegation_team', False)
            if del_teams:
                for del_line in del_teams:
                    emp_user = getattr(del_line, 'employee_name', False)
                    emp_user = emp_user.sudo() if emp_user else False
                    if emp_user and getattr(emp_user, 'employee_id', False):
                        emp = emp_user.employee_id
                        if getattr(emp, 'default_operating_unit_id', False):
                            resp_ou_ids.add(emp.default_operating_unit_id.id)
                    alt_user = getattr(del_line, 'alternate_committee_member', False)
                    alt_user = alt_user.sudo() if alt_user else False
                    if alt_user and getattr(alt_user, 'employee_id', False):
                        alt_emp = alt_user.employee_id
                        if getattr(alt_emp, 'default_operating_unit_id', False):
                            resp_ou_ids.add(alt_emp.default_operating_unit_id.id)

            hierarchy_users = [
                getattr(src, 'chairperson_id', False),
                getattr(src, 'panel_member_id', False),
                getattr(src, 'secretary_id', False),
                getattr(src, 'observer_id', False),
            ]
            for user in hierarchy_users:
                if user and getattr(user, 'employee_id', False):
                    emp = user.employee_id
                    if getattr(emp, 'default_operating_unit_id', False):
                        resp_ou_ids.add(emp.default_operating_unit_id.id)

        return list(target_ou_ids), list(resp_ou_ids)

    def _get_eligible_operating_units(self, vac=False, sel=False):
        target_ou_ids, resp_ou_ids = self._get_eligible_panel_info(vac=vac, sel=sel)
        return list(set(target_ou_ids) | set(resp_ou_ids))

    def _get_eligible_employees(self, vac=False, sel=False):
        return self.env['hr.employee'].search([('active', '=', True)])

    @api.depends(
        'new_int_panel',
        'new_int_panel.workunit_id',
        'new_int_panel.chairperson_id',
        'new_int_panel.panel_member_id',
        'new_int_panel.secretary_id',
        'new_int_panel.observer_id',
    )
    def _compute_eligible_employee_ids(self):
        ConfigModel = self.env['recruitment.panel.member.config']
        for rec in self:
            rec.eligible_employee_ids = ConfigModel.get_eligible_panel_employees(
                sourcing_type='internal',
                vacancy=rec.new_int_panel.vacancy_id if rec.new_int_panel else False
            )

    @api.onchange('new_int_panel', 'selection_criteria')
    def _onchange_new_int_panel_domain(self):
        """Filter panel members to configured panel members from configurations."""
        ConfigModel = self.env['recruitment.panel.member.config']
        eligible = ConfigModel.get_eligible_panel_employees(
            sourcing_type='internal',
            vacancy=self.new_int_panel.vacancy_id if self.new_int_panel else False
        )
        self.eligible_employee_ids = eligible
        domain = [('id', 'in', eligible.ids)]
        return {'domain': {'emp_name': domain}}

    # Rescheduling & Delegation fields
    response_status = fields.Selection([
        ('pending', 'Pending Response'),
        ('accepted', 'Accepted'),
        ('unavailable', 'Unavailable'),
        ('reschedule_requested', 'Reschedule Requested'),
        ('delegation_requested', 'Delegation Requested')
    ], string="Response Status", default='pending')

    response_reason = fields.Text(string="Response Reason / Notes")
    proposed_interview_date = fields.Datetime(string="Proposed Date & Time")
    delegate_employee_id = fields.Many2one("hr.employee", string="Proposed Alternate Member")
    delegation_state = fields.Selection([
        ('draft', 'Draft'),
        ('pending_hr', 'Pending HR Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected')
    ], string="Delegation Status", default='draft')

    def action_open_response_wizard(self):
        self.ensure_one()
        self._check_current_user_is_panel_member()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Panel Member Interview Response'),
            'res_model': 'panel.member.response.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_panel_member_id': self.id,
                'default_internal_selected_id': self.new_int_panel.id if self.new_int_panel else False,
            }
        }

    def action_accept_assignment(self):
        """Allow panel member to directly accept panel invitation in Assessment System."""
        self._check_current_user_is_panel_member()
        for rec in self:
            rec.sudo().write({
                'response_status': 'accepted',
                'accepted': True,
                'response_reason': _("Accepted by panel member"),
            })
            if rec.new_int_panel:
                rec.new_int_panel.sudo().message_post(body=_(
                    "Interview Panel Member <b>%s</b> accepted the interview assignment."
                ) % (rec.emp_name.name if rec.emp_name else _("Panel Member")))

    def action_reject_assignment(self):
        """Allow panel member to declare unavailability / reject panel invitation in Assessment System."""
        self._check_current_user_is_panel_member()
        for rec in self:
            rec.sudo().write({
                'response_status': 'unavailable',
                'accepted': False,
                'response_reason': _("Declared unavailable / rejected by panel member"),
            })
            if rec.new_int_panel:
                rec.new_int_panel.sudo().message_post(body=_(
                    "Interview Panel Member <b>%s</b> declared unavailability / rejected the interview assignment."
                ) % (rec.emp_name.name if rec.emp_name else _("Panel Member")))

    def action_approve_delegation(self):
        for rec in self:
            if rec.delegation_state != 'pending_hr' or not rec.delegate_employee_id:
                raise UserError(_("No pending delegation request found for approval."))
            old_name = rec.emp_name.name if rec.emp_name else _("Panel Member")
            new_emp = rec.delegate_employee_id
            rec.sudo().write({
                'emp_name': new_emp.id,
                'accepted': True,
                'delegation_state': 'approved',
                'response_status': 'accepted',
                'response_reason': _("Delegated from %s (Approved by HR)") % old_name,
            })
            if rec.new_int_panel:
                rec.new_int_panel.sudo().message_post(body=_(
                    "HR approved interview panel delegation: <b>%s</b> replaced by <b>%s</b>."
                ) % (old_name, new_emp.name))

    def action_reject_delegation(self):
        for rec in self:
            rec.sudo().write({
                'delegation_state': 'rejected',
                'response_status': 'unavailable',
            })
            if rec.new_int_panel:
                rec.new_int_panel.sudo().message_post(body=_(
                    "HR rejected panel delegation request for <b>%s</b>."
                ) % (rec.emp_name.name if rec.emp_name else _("Panel Member")))





