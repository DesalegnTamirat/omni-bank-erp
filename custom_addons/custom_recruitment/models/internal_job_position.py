from odoo import api, models, fields, _
from odoo.exceptions import ValidationError
from odoo.exceptions import UserError
from datetime import date
from .clean_utils import get_employee_rejection_cooling_status


class InternalJobPosition(models.Model):
    _name = "employee.recruitment.available"
    _description = "Internal Job Position"
    _rec_name = "operating_unit"
    active = fields.Boolean(default=True)

    def unlink(self):
        """ Soft delete: Archive records instead of removing from DB """
        for rec in self:
            rec.write({'active': False})
        return True

    vacancy_reference = fields.Char(string="Vacancy Reference", readonly=True)
    vacancy_id = fields.Integer(string="Vacancy ID")
    recruitment_reference = fields.Char(string="Recruitment Reference", readonly=True)
    employee_applicant = fields.Char("Employee Applicant", readonly=True)
    operating_unit = fields.Char("Operating Unit", readonly=True)
    job_location = fields.Char("Work Unit")
    job_position = fields.Char("Job Position", readonly=True)
    employee_grade = fields.Char("Grade", readonly=True)
    employee_category = fields.Char("Employee Category", readonly=True)
    type_of_employment = fields.Char("Type of Employment")
    number_of_vacancies = fields.Integer("Number of Vacancies")
    vacancy_announced_on = fields.Date("Vacancy Announced On", readonly=True)
    last_date_to_apply = fields.Date("Last Date to Apply", readonly=True)
    is_expired = fields.Boolean("Is Expired", compute="_compute_is_expired", store=False)
    job_description = fields.Text("Job Description", readonly=True)
    application_reason = fields.Text("Application Reason")
    allowance_difference = fields.Float("Difference in Allowance")
    employee_id = fields.Integer("Employee Id")
    preferred_location = fields.Many2one('operating.unit', string="Preferred Location")
    employee_user_id = fields.Integer("Employee User Id")
    job_position_id = fields.Integer("Job Position Id")
    application_status = fields.Char("Application Status", default='New' , readonly=True)
    employee_vacancy_ids = fields.One2many('employee.vacancy.available', 'vacancy_id', 'Vacancy Info')
    rejection_reason = fields.Text("Rejection Reason")

    def _get_employee_active_discipline_cases(self, employee):
        case_names = []
        if not employee:
            return case_names

        # 1. Search discipline.case model (discipline_management module)
        if 'discipline.case' in self.env:
            cases = self.env['discipline.case'].search([
                ('employee_id', '=', employee.id),
                ('state', 'not in', ['revoked', 'closed']),
            ])
            for c in cases:
                sel = c._fields['punishment_type'].selection if 'punishment_type' in c._fields else False
                if callable(sel):
                    try:
                        sel = sel(c.env[c._name])
                    except Exception:
                        sel = False
                p_label = dict(sel).get(c.punishment_type, c.punishment_type or 'Active Offense') if sel and isinstance(sel, (list, tuple)) else (c.punishment_type or 'Active Offense')
                case_names.append("%s (%s - state: %s)" % (c.name or 'Case', p_label, c.state))

        # 2. Search discipline.action model (hr_employee_custom module)
        if 'discipline.action' in self.env:
            actions = self.env['discipline.action'].search([
                ('employee_name', '=', employee.id),
            ])
            for a in actions:
                a_name = getattr(a, 'ref_no', False) or getattr(a, 'name', False) or 'Disciplinary Action'
                case_names.append("Action: %s" % a_name)

        # 3. Search disciplinary.action model (hr_employee_custom module)
        if 'disciplinary.action' in self.env:
            d_actions = self.env['disciplinary.action'].search([
                ('employee_name', '=', employee.id),
            ])
            for da in d_actions:
                da_name = getattr(da, 'ref_no', False) or getattr(da, 'name', False) or 'Disciplinary Action'
                case_names.append("Disciplinary Action: %s" % da_name)

        return case_names

    @api.depends('last_date_to_apply')
    def _compute_is_expired(self):
        today = date.today()
        for rec in self:
            rec.is_expired = bool(rec.last_date_to_apply and rec.last_date_to_apply < today)

    def action_expired(self):
        """Non-clickable placeholder action when vacancy deadline has expired."""
        pass

    def apply(self):
        p_id = self.id
        today = date.today()
        if self.last_date_to_apply and self.last_date_to_apply < today:
            raise ValidationError(_('You cannot apply after the Last Date to Apply.'))

        # Auto-fill employee_id if missing from the available vacancy record
        for rec in self:
            if not rec.employee_id:
                emp = self.env['hr.employee'].search([('user_id', '=', self.env.uid)], limit=1)
                if not emp:
                    emp = self.env['hr.employee'].search([('create_uid', '=', self.env.uid)], limit=1)
                if emp:
                    rec.write({
                        'employee_id': emp.id,
                        'employee_user_id': self.env.uid,
                        'employee_applicant': emp.name,
                    })

            # Check active disciplinary cases
            emp_rec = self.env['hr.employee'].browse(rec.employee_id) if rec.employee_id else False
            if not emp_rec:
                emp_rec = self.env['hr.employee'].search([('user_id', '=', self.env.uid)], limit=1)
            if emp_rec:
                active_cases = rec._get_employee_active_discipline_cases(emp_rec)
                if active_cases:
                    raise ValidationError(_(
                        "You cannot apply for this vacancy because you have active disciplinary record(s):\n%s"
                    ) % "\n".join(active_cases))

                # Check 1-year tenure restriction on position and location for movements:
                # Promotion, Lateral Transfer, Transfer, Assignment, Placement
                CONSIDERED_MOVEMENTS = ['promotion', 'lateral_transfer', 'transfer', 'assignment', 'placement']
                pos_id = emp_rec.job_position.id if emp_rec.job_position else (emp_rec.job_id.id if getattr(emp_rec, 'job_id', False) else False)
                ou_id = emp_rec.default_operating_unit_id.id if getattr(emp_rec, 'default_operating_unit_id', False) else False
                pos_date = False
                loc_date = False
                if 'hr.job.history' in self.env:
                    if pos_id:
                        pos_hist = self.env['hr.job.history'].sudo().search([
                            ('employee_id', '=', emp_rec.id),
                            '|', ('to_job_id', '=', pos_id), ('job_id', '=', pos_id),
                            '|', ('reason_for_movement', 'in', CONSIDERED_MOVEMENTS), ('reason_for_change', 'in', CONSIDERED_MOVEMENTS),
                        ], order='job_history_start_date desc, id desc', limit=1)
                        if pos_hist and pos_hist.job_history_start_date:
                            pos_date = pos_hist.job_history_start_date
                    if not pos_date:
                        curr_hist = self.env['hr.job.history'].sudo().search([
                            ('employee_id', '=', emp_rec.id),
                            ('is_current', '=', True),
                            '|', ('reason_for_movement', 'in', CONSIDERED_MOVEMENTS), ('reason_for_change', 'in', CONSIDERED_MOVEMENTS),
                        ], order='job_history_start_date desc, id desc', limit=1)
                        if curr_hist and curr_hist.job_history_start_date:
                            pos_date = curr_hist.job_history_start_date

                    if ou_id:
                        loc_hist = self.env['hr.job.history'].sudo().search([
                            ('employee_id', '=', emp_rec.id),
                            '|', ('to_operating_unit_id', '=', ou_id), ('operating_unit_id', '=', ou_id),
                            '|', ('reason_for_movement', 'in', CONSIDERED_MOVEMENTS), ('reason_for_change', 'in', CONSIDERED_MOVEMENTS),
                        ], order='job_history_start_date desc, id desc', limit=1)
                        if loc_hist and loc_hist.job_history_start_date:
                            loc_date = loc_hist.job_history_start_date
                    if not loc_date:
                        curr_loc_hist = self.env['hr.job.history'].sudo().search([
                            ('employee_id', '=', emp_rec.id),
                            ('is_current', '=', True),
                            '|', ('reason_for_movement', 'in', CONSIDERED_MOVEMENTS), ('reason_for_change', 'in', CONSIDERED_MOVEMENTS),
                        ], order='job_history_start_date desc, id desc', limit=1)
                        if curr_loc_hist and curr_loc_hist.job_history_start_date:
                            loc_date = curr_loc_hist.job_history_start_date

                if not loc_date and ou_id and 'hr.employee.transfer.history' in self.env:
                    trans_hist = self.env['hr.employee.transfer.history'].sudo().search([
                        ('employee_id', '=', emp_rec.id),
                        ('to_operating_unit_id', '=', ou_id),
                        ('reason_for_movement', 'in', CONSIDERED_MOVEMENTS),
                    ], order='is_current desc, start_date desc, date desc, id desc', limit=1)
                    if trans_hist and (trans_hist.start_date or trans_hist.date):
                        loc_date = trans_hist.start_date or trans_hist.date

                if pos_date:
                    pos_years = round((today - pos_date).days / 365.25, 2)
                    if pos_years < 1.0:
                        raise ValidationError(_(
                            "You cannot apply for this vacancy. Employees must have at least 1 full year of service "
                            "in their current position following a Promotion, Lateral Transfer, Transfer, Assignment, or Placement. "
                            "Current position tenure: %.2f years (since %s)."
                        ) % (pos_years, pos_date))

                if loc_date:
                    loc_years = round((today - loc_date).days / 365.25, 2)
                    if loc_years < 1.0:
                        raise ValidationError(_(
                            "You cannot apply for this vacancy. Employees must have at least 1 full year of service "
                            "in their current location following a Promotion, Lateral Transfer, Transfer, Assignment, or Placement. "
                            "Current location tenure: %.2f years (since %s)."
                        ) % (loc_years, loc_date))

        self.env.cr.execute('SELECT internal_application(%s)', (p_id,))
        self.env.invalidate_all()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Application Submitted'),
                'message': _('Your application has been successfully submitted.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def accept_promotion(self):
        for rec in self:
            emp_id = rec.employee_id
            if emp_id:
                cand = self.env['new.internal.recruitment.selected.candidates'].search([
                    ('emp_name', '=', emp_id),
                    '|', ('new_int_sel_cand.vacancy_reference', '=', rec.vacancy_reference),
                         ('new_int_sel_cand.vacancy_id', '=', rec.vacancy_id)
                ], limit=1)
                if cand:
                    cand.action_accept_promotion()
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute('SELECT employee_notify_promotion_acceptance(%s)', (emp_id,))
            except Exception:
                pass
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Offer Accepted'),
                'message': _('You have successfully accepted the promotion/transfer offer.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def reject_promotion(self):
        for rec in self:
            emp_id = rec.employee_id
            if emp_id:
                cand = self.env['new.internal.recruitment.selected.candidates'].search([
                    ('emp_name', '=', emp_id),
                    '|', ('new_int_sel_cand.vacancy_reference', '=', rec.vacancy_reference),
                         ('new_int_sel_cand.vacancy_id', '=', rec.vacancy_id)
                ], limit=1)
                if cand:
                    cand.confirm_decline_promotion(_("Declined by employee via Internal Job Position portal."))
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute('SELECT employee_notify_promotion_rejection(%s)', (emp_id,))
            except Exception:
                pass
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Offer Declined'),
                'message': _('You have declined the promotion/transfer offer.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def init(self):
        self.env.cr.execute("""
            CREATE OR REPLACE FUNCTION public.internal_application(p_id integer)
             RETURNS void
             LANGUAGE plpgsql
            AS $function$
            DECLARE
                rec_h record;
                rec_e record;
                rec_edu record;
                rec_j record;
                max_loc_id integer;
                min_loc_id integer;
                max_vacancy_id integer;
                pref_loc_id integer;
                v_nirs_id integer;
                combined_pref_location Text;
            BEGIN
                SELECT MAX(COALESCE(location_preference,0)) INTO max_loc_id 
                FROM employee_vacancy_available eva
                WHERE vacancy_id = p_id; 
                
                SELECT MIN(location_preference) INTO min_loc_id 
                FROM employee_vacancy_available eva
                WHERE vacancy_id = p_id AND location_preference > 0;
                IF min_loc_id IS NULL THEN min_loc_id := 0; END IF;
            
                SELECT MAX(id) INTO max_vacancy_id 
                FROM employee_vacancy_available 
                WHERE vacancy_id = p_id;
            
                SELECT STRING_AGG(a.operating_unit, ',') INTO combined_pref_location
                FROM (
                    SELECT operating_unit
                    FROM employee_vacancy_available
                    WHERE COALESCE(location_preference,0) > 0
                      AND vacancy_id = p_id
                    ORDER BY location_preference
                ) a;
            
                IF max_loc_id = 0 THEN 
                    pref_loc_id := max_vacancy_id;
                ELSIF max_loc_id > 0 THEN
                    -- Added LIMIT 1 to prevent CardinalityViolation when multiple locations share min_loc_id
                    SELECT id INTO pref_loc_id
                    FROM employee_vacancy_available 
                    WHERE location_preference = min_loc_id
                      AND vacancy_id = p_id
                    ORDER BY id LIMIT 1;
                END IF;
            
                FOR rec_h IN 
                    SELECT DISTINCT ON (era.id)
                           era.id AS recruitment_available_id,
                           CONCAT(he.name, ' - ', COALESCE(hj.name->>'en_US', hj.name::text, era.job_position, 'Position')) AS application_name,
                           COALESCE(jv.job_position, era.job_position_id, hj.id) AS job_position_id,
                           CAST('Y' AS boolean) AS active, 
                           1 AS stage_id,
                           he.company_id,
                           COALESCE(era.employee_user_id, he.user_id) AS employee_user_id,
                           he.name AS partner_name,
                           he.work_phone,
                           he.mobile_phone,
                           he.department_id,
                           he.id AS emp_id,
                           he.job_position AS current_position_id,
                           he.job_grade AS current_grade_id,
                           he.default_operating_unit_id AS current_workunit_id,
                           'normal' AS kanban_state,
                           COALESCE(hj.create_date, NOW()) AS create_date,
                           COALESCE(he.create_uid, era.create_uid, era.employee_user_id, 1) AS create_uid,
                           COALESCE(hj.write_uid, he.write_uid, era.write_uid, era.employee_user_id, 1) AS write_uid,
                           he.write_date,
                           he_responsible.user_id AS user_id2,
                           he.birthday,
                           he.place_of_birth,
                           he.gender,
                           'Bunna Bank' AS current_company,
                           'Yes' AS working_status,
                           CAST('Y' AS boolean) AS willing_to_join_immediately,
                           NULL AS date_of_availability,
                           ou.name AS employee_work_unit,
                           he.employee_identification AS employee_number,
                           eg.grade_name AS employee_grade,
                           COALESCE(hj.name->>'en_US', hj.name::text, era.job_position) AS employee_position,
                           he.name AS internal_employee_name,
                           COALESCE((SELECT pms_score FROM internal_candidates_v WHERE employee_id = he.id LIMIT 1), 0.0) AS pms_score,
                           hd.name AS current_department,
                           COALESCE(era.vacancy_reference, jv.reference) AS vacancy_reference,
                           nirs.id AS new_int_sel_cand,
                           COALESCE(era.vacancy_id, jv.id) AS vacancy_id,
                           COALESCE(era.recruitment_reference, jv.recruitment_reference) AS recruitment_reference
                    FROM employee_recruitment_available era
                    JOIN hr_employee he ON (
                        (era.employee_id IS NOT NULL AND he.id = era.employee_id)
                        OR (era.employee_id IS NULL AND era.employee_user_id IS NOT NULL AND he.user_id = era.employee_user_id)
                        OR (era.employee_id IS NULL AND era.employee_user_id IS NULL AND (he.user_id = era.create_uid OR he.create_uid = era.create_uid))
                    )
                    LEFT JOIN hr_job hj ON he.job_position = hj.id
                    LEFT JOIN employee_grade eg ON he.job_grade = eg.id
                    LEFT JOIN hr_department hd ON he.department_id = hd.id
                    LEFT JOIN job_vacancy jv ON (era.vacancy_id = jv.id OR (era.vacancy_reference IS NOT NULL AND jv.reference = era.vacancy_reference))
                    LEFT JOIN hr_employee he_responsible ON jv.responsible = he_responsible.id
                    LEFT JOIN operating_unit ou ON he.default_operating_unit_id = ou.id
                    LEFT JOIN new_internal_recruitment_selected nirs ON (
                        (era.vacancy_reference IS NOT NULL AND nirs.vacancy_reference = era.vacancy_reference)
                        OR (era.vacancy_id IS NOT NULL AND nirs.vacancy_id = era.vacancy_id)
                    )
                    WHERE era.id = p_id
                LOOP
                    INSERT INTO hr_applicant (
                        id, job_id, active, stage_id, company_id, user_id,
                        partner_name, partner_phone, department_id, internal_employee_id, kanban_state,
                        create_uid, create_date, write_uid, write_date,
                        date_of_birth, place_of_birth, gender,
                        current_company, working_status, willing_to_join_immediately,
                        employee_grade, employee_position, internal_employee_name, application_type,
                        vacancy_reference, preferred_location
                    ) VALUES (
                        NEXTVAL('hr_applicant_id_seq'), rec_h.job_position_id,
                        rec_h.active, rec_h.stage_id, rec_h.company_id, rec_h.employee_user_id,
                        rec_h.partner_name, rec_h.mobile_phone, rec_h.department_id, rec_h.emp_id, rec_h.kanban_state,
                        rec_h.create_uid, (NOW()::TIMESTAMP(0)), rec_h.write_uid, (NOW()::TIMESTAMP(0)),
                        rec_h.birthday, rec_h.place_of_birth, rec_h.gender,
                        rec_h.current_company, rec_h.working_status, rec_h.willing_to_join_immediately,
                        rec_h.employee_grade, rec_h.employee_position,
                        rec_h.internal_employee_name, 'Internal', rec_h.vacancy_reference, combined_pref_location
                    );

                    -- Ensure header record exists in new_internal_recruitment_selected
                    v_nirs_id := rec_h.new_int_sel_cand;
                    IF v_nirs_id IS NULL THEN
                        SELECT id INTO v_nirs_id
                        FROM new_internal_recruitment_selected
                        WHERE (rec_h.vacancy_reference IS NOT NULL AND vacancy_reference = rec_h.vacancy_reference)
                           OR (rec_h.vacancy_id IS NOT NULL AND vacancy_id = rec_h.vacancy_id)
                        LIMIT 1;

                        IF v_nirs_id IS NULL THEN
                            v_nirs_id := NEXTVAL('new_internal_recruitment_selected_id_seq');
                            INSERT INTO new_internal_recruitment_selected (
                                id, vacancy_reference, vacancy_id, job_position, recruitment_reference,
                                create_uid, create_date, write_uid, write_date, active
                            ) VALUES (
                                v_nirs_id, rec_h.vacancy_reference, rec_h.vacancy_id, rec_h.job_position_id,
                                rec_h.recruitment_reference, rec_h.create_uid, (NOW()::TIMESTAMP(0)),
                                rec_h.write_uid, (NOW()::TIMESTAMP(0)), TRUE
                            );
                        END IF;
                    END IF;

                    IF NOT EXISTS (
                        SELECT 1 FROM new_internal_recruitment_selected_candidates
                        WHERE new_int_sel_cand = v_nirs_id AND emp_name = rec_h.emp_id
                    ) THEN
                        INSERT INTO new_internal_recruitment_selected_candidates (
                            id, new_int_sel_cand, emp_name, position_id, workunit_id,
                            grade_id, emp_grade, vacancy_id, pms_score,
                            create_uid, create_date, write_uid, write_date,
                            select_flag, preferred_location, active, selection_type
                        ) VALUES (
                            NEXTVAL('new_internal_recruitment_selected_candidates_id_seq'), v_nirs_id,
                            rec_h.emp_id, rec_h.current_position_id, rec_h.current_workunit_id,
                            rec_h.current_grade_id, rec_h.employee_grade, rec_h.vacancy_id, rec_h.pms_score,
                            COALESCE(rec_h.create_uid, 1), (NOW()::TIMESTAMP(0)), COALESCE(rec_h.write_uid, 1), (NOW()::TIMESTAMP(0)),
                            FALSE, combined_pref_location, TRUE, 'pending'
                        );
                    END IF;

                    -- Note: Education and previous occupation data remain on the employee record
                    -- and can be accessed via the hr.employee link (internal_employee_id)

                    UPDATE employee_recruitment_available 
                    SET application_status = 'Applied' 
                    WHERE id = rec_h.recruitment_available_id;
                END LOOP;
            END;
            $function$
        """)


class InternalJobVacancy(models.Model):
    _name = "employee.vacancy.available"
    _description = "Internal Job Vacancies"
    _rec_name = "operating_unit"
    active = fields.Boolean(default=True)

    def unlink(self):
        """ Soft delete: Archive records instead of removing from DB """
        for rec in self:
            rec.write({'active': False})
        return True

    vacancy_id = fields.Many2one('employee.recruitment.available', string="Employee Vacancy")
    employee_applicant = fields.Char("Employee Applicant")
    operating_unit = fields.Char("Work Unit", readonly=True)
    number_of_vacancies = fields.Integer("Number of Vacancies", readonly=True)
    location_preference = fields.Integer(string="Location Preference", help='Provide Location Preference')
