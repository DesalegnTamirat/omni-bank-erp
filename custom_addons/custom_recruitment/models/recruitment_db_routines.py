# -*- coding: utf-8 -*-
import logging
from odoo import fields, models, tools

_logger = logging.getLogger(__name__)


class InternalCandidatesView(models.Model):
    """Odoo Model mapping to SQL View internal_candidates_v.
    
    Ensures the SQL view and its ORM fields are automatically created
    and maintained upon module install and upgrades across any database environment.
    """
    _name = "internal.candidates.v"
    _description = "Internal Candidates View"
    _auto = False

    employee_id = fields.Many2one('hr.employee', string="Employee", readonly=True)
    supervisory_experience = fields.Float(string="Supervisory Experience", readonly=True)
    current_position = fields.Char(string="Current Position", readonly=True)
    service_in_company = fields.Float(string="Service in Company", readonly=True)
    employment_experience = fields.Float(string="Employment Experience", readonly=True)
    total_experience = fields.Float(string="Total Experience", readonly=True)
    educational_qualification = fields.Char(string="Educational Qualification", readonly=True)
    name = fields.Char(string="Department Name", readonly=True)
    last_promotion = fields.Float(string="Last Promotion (Months)", readonly=True)
    pms_score = fields.Float(string="PMS Score", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, "internal_candidates_v")
        self.env.cr.execute("""
CREATE OR REPLACE VIEW internal_candidates_v AS
SELECT he.id,
    he.id AS employee_id,
    COALESCE(( SELECT sum(hr_experience_info_job.response) AS sum
           FROM hr_experience_info_job
          WHERE ((hr_experience_info_job.employee_id = he.id) AND (hr_experience_info_job.experience = 2))), (0.0)::double precision) AS supervisory_experience,
    COALESCE((hj.name ->> 'en_US'::text), (hv.job_title)::text) AS current_position,
    COALESCE((EXTRACT(year FROM age(now(), (COALESCE(he.service_start_date, he.start_date, (he.create_date)::date))::timestamp with time zone)) + (EXTRACT(month FROM age(now(), (COALESCE(he.service_start_date, he.start_date, (he.create_date)::date))::timestamp with time zone)) / 12.0)), 0.0) AS service_in_company,
    COALESCE(( SELECT sum(hr_experience_info_job.response) AS sum
           FROM hr_experience_info_job
          WHERE ((hr_experience_info_job.employee_id = he.id) AND (hr_experience_info_job.experience = 1))), (0.0)::double precision) AS employment_experience,
    ((COALESCE((EXTRACT(year FROM age(now(), (COALESCE(he.service_start_date, he.start_date, (he.create_date)::date))::timestamp with time zone)) + (EXTRACT(month FROM age(now(), (COALESCE(he.service_start_date, he.start_date, (he.create_date)::date))::timestamp with time zone)) / 12.0)), 0.0))::double precision + COALESCE(( SELECT sum(hr_experience_info_job.response) AS sum
           FROM hr_experience_info_job
          WHERE ((hr_experience_info_job.employee_id = he.id) AND (hr_experience_info_job.experience = 1))), (0.0)::double precision)) AS total_experience,
    COALESCE(( SELECT rq.qualification
           FROM (hr_qualification_info_job hq
             JOIN recruitment_qualification rq ON ((hq.qualification = rq.id)))
          WHERE (hq.employee_id = he.id)
          ORDER BY hq.id DESC
         LIMIT 1), 'None'::character varying) AS educational_qualification,
    COALESCE(( SELECT (hr_department.name ->> 'en_US'::text)
           FROM hr_department
          WHERE (hr_department.id = he.department_id)), 'None'::text) AS name,
    COALESCE(( SELECT ((EXTRACT(year FROM age(now(), (jh.job_history_start_date)::timestamp with time zone)) * (12)::numeric) + EXTRACT(month FROM age(now(), (jh.job_history_start_date)::timestamp with time zone)))
           FROM hr_job_history jh
          WHERE ((jh.employee_id = he.id) AND (lower(TRIM(BOTH FROM (jh.reason_for_change)::text)) = 'promotion'::text))
          ORDER BY jh.job_history_start_date DESC
         LIMIT 1), (999)::numeric) AS last_promotion,
    COALESCE(hv.pms_score, 0.0) AS pms_score
   FROM ((hr_employee he
     LEFT JOIN hr_job hj ON ((he.job_position = hj.id)))
     LEFT JOIN hr_version hv ON ((hv.employee_id = he.id)));
        """)
        _logger.info("SQL View 'internal_candidates_v' successfully verified/created.")


class RecruitmentDatabaseRoutines(models.AbstractModel):
    """Database Stored Procedures Manager for Recruitment.
    
    Ensures raw PL/pgSQL database functions called by recruitment processes
    are automatically created on module install, module upgrade, or dynamically
    on runtime so they are never missing when moving between databases.
    """
    _name = "recruitment.database.routines"
    _description = "Recruitment Stored Database Functions"

    def init(self):
        self._ensure_all_recruitment_routines()
        self._ensure_all_recruitment_indexes()

    def _ensure_all_recruitment_routines(self):
        """Creates or updates all raw PL/pgSQL procedures in PostgreSQL."""
        try:
            self._create_get_vacancy_locations()
            self._create_internal_applicant()
            self._create_external_applicant()
            self._create_internal_candidates_criteria()
            _logger.info("Recruitment database stored procedures successfully verified/created.")
        except Exception as e:
            _logger.error("Failed to initialize recruitment stored procedures: %s", e)

    def _create_get_vacancy_locations(self):
        self.env.cr.execute("""
CREATE OR REPLACE FUNCTION public.get_vacancy_locations(p_vacancy_id integer)
 RETURNS text
 LANGUAGE plpgsql
AS $function$

DECLARE

    v_locations text;

BEGIN

    SELECT string_agg(ou.name, ', ') INTO v_locations

    FROM hiring_status hs

    JOIN operating_unit ou ON hs.work_unit = ou.id

    WHERE hs.hiring_id = p_vacancy_id;



    RETURN COALESCE(v_locations, 'Head Office');

END;

$function$
        """)

    def _create_internal_applicant(self):
        self.env.cr.execute("""
CREATE OR REPLACE FUNCTION public.internal_applicant(p_id integer)
 RETURNS void
 LANGUAGE plpgsql
AS $function$ DECLARE rec_h record; rec_s record; rec_l record; v_header text; v_body text; n_message_id integer; begin select id into n_message_id from mail_message where subject = 'Bunna Bank Internal Applicants' limit 1; FOR rec_h IN select jv.id vacancy_id, jv.reference vacancy_reference, eri.recruitment_reference, ou.name job_location, hj.name job_position, eg.grade_name employee_grade, jv.vacancy_announced_on, jv.last_date_to_apply, hj.employee_category, eri.no_of_vacancies number_of_vacancies, he.name employee_name, rr.user_id employee_user_id, hj.description job_description, iree.emp_name employee_id, he.name employee_applicant, eri.create_uid, eri.create_date, eri.write_uid, eri.write_date, hj.id job_position_id, get_vacancy_locations(jv.id) vacancy_location from employee_recruitment_internal eri, internal_recruitment_eligible_employees iree, job_vacancy jv, hr_job hj, employee_grade eg, operating_unit ou, hr_employee he, resource_resource rr where iree.internal_recruitment_id = eri.id and (iree.select_flag IS TRUE OR iree.select_flag::text IN ('Y', 'true', 't', '1')) and iree.emp_name = he.id and eri.job_position = hj.id and jv.job_position = hj.id and eri.vacancy_id = jv.id and jv.vacancy_status = 'published' and eri.job_grade_id = eg.id and he.resource_id = rr.id and eri.id = p_id and eri.workunit_id = ou.id and iree.emp_name is not null and he.id not in (select distinct coalesce(ha.employee_id, 999999) from hr_applicant ha, employee_recruitment_internal eri where ha.job_id = eri.job_position and ha.vacancy_reference = eri.vacancy_reference and eri.id = p_id) and rr.user_id not in (select distinct employee_user_id from employee_recruitment_available where vacancy_reference = eri.vacancy_reference AND employee_user_id IS NOT NULL) LOOP insert into employee_recruitment_available (id, job_location, job_position, employee_grade, employee_category, number_of_vacancies, recruitment_reference, vacancy_announced_on, last_date_to_apply, job_description, employee_id, employee_user_id, employee_applicant, job_position_id, application_status, create_uid, create_date, write_uid, write_date, vacancy_reference, vacancy_id) values (NEXTVAL('employee_recruitment_available_id_seq'), rec_h.job_Location, rec_h.job_position, rec_h.employee_grade, rec_h.employee_category, rec_h.number_of_vacancies, rec_h.recruitment_reference, rec_h.vacancy_announced_on, rec_h.last_date_to_apply, rec_h.job_description, rec_h.employee_id, rec_h.employee_user_id, rec_h.employee_applicant, rec_h.job_position_id, 'New', rec_h.create_uid, (NOW()::TIMESTAMP(0)), rec_h.write_uid, (NOW()::TIMESTAMP(0)), rec_h.vacancy_reference, rec_h.vacancy_id); select concat('You have been shortlisted for an Internal Recruitment position of ', rec_h.job_position, '.') into v_header; select concat('If you are interested, please apply before ', rec_h.last_date_to_apply, ' - The Vacancy is available in ', rec_h.vacancy_location) into v_body; PERFORM create_discuss_notification(n_message_id, rec_h.employee_id, v_header, v_body); FOR rec_s IN select jv.id vacancy_id, jv.job_position, jv.recruitment_reference, jv.reference vacancy_reference, jv.create_uid, jv.write_uid from job_vacancy jv where jv.id = rec_h.vacancy_id and jv.vacancy_status = 'published' and jv.id not in (select distinct coalesce(vacancy_id, 99999) from new_internal_recruitment_selected) LOOP insert into new_internal_recruitment_selected (id, vacancy_reference, vacancy_id, job_position, recruitment_reference, create_uid, create_date, write_uid, write_date) values (NEXTVAL('new_internal_recruitment_selected_id_seq'), rec_s.vacancy_reference, rec_s.vacancy_id, rec_s.job_position, rec_s.recruitment_reference, rec_s.create_uid, (NOW()::TIMESTAMP(0)), rec_s.write_uid, (NOW()::TIMESTAMP(0))); END LOOP; FOR rec_l IN select ou.name operating_unit, hs.number_of_openings number_of_vacancies, jv.create_uid, jv.write_uid from job_vacancy jv, hiring_status hs, operating_unit ou where jv.id = hs.hiring_id and hs.work_unit = ou.id and jv.id = rec_h.vacancy_id and jv.vacancy_status = 'published' LOOP insert into employee_vacancy_available (id, vacancy_id, operating_unit, number_of_vacancies, create_uid, create_date, write_uid, write_date) values (NEXTVAL('employee_vacancy_available_id_seq'), CURRVAL('employee_recruitment_available_id_seq'), rec_l.operating_unit, rec_l.number_of_vacancies, rec_l.create_uid, (NOW()::TIMESTAMP(0)), rec_l.write_uid, (NOW()::TIMESTAMP(0))); END LOOP; END LOOP; END; $function$
        """)

    def _create_external_applicant(self):
        self.env.cr.execute("""
CREATE OR REPLACE FUNCTION public.external_applicant(p_id integer)
 RETURNS void
 LANGUAGE plpgsql
AS $function$

DECLARE

    rec_h record;

    rec_s record;

    rec_l record;

   v_header text;

   v_body text;

  n_message_id integer;

begin

 FOR rec_h IN 

     select jv.job_position, jv.recruitment_reference ,jv.reference vacancy_reference,

     jv.create_uid,jv.write_uid  

   from  job_vacancy jv ,employee_recruitment_external ere 

   where  jv.id=ere.vacancy_id

   and  jv.vacancy_status ='published'

   and  jv.recruitment_type ='External'

   and  ere.id=p_id

   and   (jv.recruitment_reference , jv.job_position) not in (select distinct recruitment_reference , job_position from external_recruitment_selected )



    LOOP

  insert into external_recruitment_selected ( id, vacancy_reference ,job_position, recruitment_reference ,create_uid ,

              create_date ,write_uid ,write_date)

     values          ( NEXTVAL('external_recruitment_selected_id_seq'),rec_h.vacancy_reference,rec_h.job_position,rec_h.recruitment_reference ,

                rec_h.create_uid ,(NOW()::TIMESTAMP(0)),

              rec_h.write_uid ,(NOW()::TIMESTAMP(0)));   



 END LOOP;

    FOR rec_s IN

    select  eree.applicant_name ,eree.applicant_email,eree.create_uid ,eree.create_date ,

     eree.write_uid ,eree.write_date ,eree.job_position ,eree.preferred_location 

            from  external_recruitment_eligible_employees eree , job_vacancy jv 

            where  jv.job_position =eree.job_position 

            and  jv.vacancy_status ='published'

            and  jv.recruitment_type ='External'

            and  eree.select_flag ='Y'

            and  jv.reference=rec_h.vacancy_reference

            and  jv.job_position =rec_h.job_position

    LOOP

        insert into external_recruitment_selected_candidates ( id, ext_rec_sel_cand, applicant_name,applicant_email , 

                 create_uid ,create_date ,write_uid ,write_date,select_flag,

                 preferred_location)

  values              (NEXTVAL('external_recruitment_selected_candidates_id_seq'),

                CURRVAL('external_recruitment_selected_id_seq'),

                rec_s.applicant_name,rec_s.applicant_email,

                rec_s.create_uid ,rec_s.create_date,rec_s.write_uid ,

                rec_s.write_date,cast('Y' as boolean), rec_s.preferred_location);

        

 

 end loop;

END;

$function$
        """)

    def _create_internal_candidates_criteria(self):
        self.env.cr.execute("""
CREATE OR REPLACE FUNCTION public.internal_candidates_criteria(p_id integer DEFAULT NULL::integer)
 RETURNS void
 LANGUAGE plpgsql
AS $function$

DECLARE

    rec_h  record;

    rec_l  record;

    v_int_id integer;

    v_target_vacancy_id integer;

BEGIN

    v_target_vacancy_id := NULL;

    IF p_id IS NOT NULL THEN

        -- Check if p_id is directly a job_vacancy ID

        SELECT id INTO v_target_vacancy_id

        FROM job_vacancy

        WHERE id = p_id;



        -- If not a direct job_vacancy ID, check if p_id is an employee_recruitment_internal ID

        IF v_target_vacancy_id IS NULL THEN

            SELECT vacancy_id INTO v_target_vacancy_id

            FROM employee_recruitment_internal

            WHERE id = p_id AND vacancy_id IS NOT NULL;

        END IF;

    END IF;



    FOR rec_h IN

        SELECT DISTINCT

            jv.id               AS vacancy_id,

            hj.id               AS job_position,

            jv.reference        AS vacancy_reference,

            ou."name"           AS job_location,

            eg.grade_name       AS job_grade,

            hj.employee_category AS job_category,

            COALESCE(jv.opening_date, hj.vacancy_announced_on) AS vacancy_announced_on,

            jv.recruitment_reference,

            ou.id               AS workunit_id,

            eg.id               AS job_grade_id,

            COALESCE(MAX(hqij.requirement), 0)   AS highest_cgpa,

            COALESCE(MAX(heij.requirement), 0)   AS relevant_experience,

            COALESCE(MAX(CASE WHEN re.experience ILIKE '%supervis%' THEN heij.requirement ELSE NULL END), 0) AS supervisory_experience,

            hj.minimum_number_years_in_company,

            hj.no_of_months_since_last_written_notice,

            hj.no_of_months_since_last_promotion,

            hj.minimum_pms_score,

            jv.responsible,

            jv.no_of_vacancies,

            jv.create_uid, jv.create_date,

            jv.write_uid, jv.write_date,

            jv.last_date_to_apply

        FROM job_vacancy jv

        LEFT JOIN hr_job         hj    ON jv.job_position        = hj.id

        LEFT JOIN operating_unit ou    ON jv.operating_unit_id   = ou.id

        LEFT JOIN employee_grade eg    ON hj.grade               = eg.id

        LEFT JOIN hr_qualification_info_job hqij ON hj.id        = hqij.job_id

        LEFT JOIN hr_experience_info_job    heij ON hj.id        = heij.job_id

        LEFT JOIN recruitment_experience    re   ON heij.experience = re.id

        WHERE (v_target_vacancy_id IS NULL OR jv.id = v_target_vacancy_id)

        GROUP BY

            hj.id, jv.reference, ou."name", eg.grade_name,

            hj.employee_category, jv.opening_date, hj.vacancy_announced_on,

            jv.recruitment_reference, jv.no_of_vacancies,

            ou.id, eg.id, jv.responsible, jv.last_date_to_apply,

            jv.create_uid, jv.create_date,

            jv.write_uid, jv.write_date, jv.id

    LOOP

        -- Strictly lookup existing record by vacancy_id or vacancy_reference to prevent duplicate inserts

        SELECT id INTO v_int_id

        FROM employee_recruitment_internal

        WHERE vacancy_id = rec_h.vacancy_id

           OR (rec_h.vacancy_reference IS NOT NULL AND rec_h.vacancy_reference != 'New' AND vacancy_reference = rec_h.vacancy_reference)

        ORDER BY id DESC LIMIT 1;



        IF v_int_id IS NOT NULL THEN

            UPDATE employee_recruitment_internal SET

                job_position                         = rec_h.job_position,

                job_location                         = rec_h.job_location,

                job_grade                            = rec_h.job_grade,

                job_category                         = rec_h.job_category,

                vacancy_announced_on                 = rec_h.vacancy_announced_on,

                recruitment_reference                = rec_h.recruitment_reference,

                minimum_number_years_in_company      = rec_h.minimum_number_years_in_company,

                no_of_months_since_last_written_notice = rec_h.no_of_months_since_last_written_notice,

                no_of_months_since_last_promotion    = rec_h.no_of_months_since_last_promotion,

                minimum_pms_score                    = rec_h.minimum_pms_score,

                no_of_vacancies                      = rec_h.no_of_vacancies,

                workunit_id                          = rec_h.workunit_id,

                job_grade_id                         = rec_h.job_grade_id,

                highest_cgpa                         = rec_h.highest_cgpa,

                relevant_experience                  = rec_h.relevant_experience,

                last_date_to_apply                   = rec_h.last_date_to_apply,

                vacancy_reference                    = rec_h.vacancy_reference,

                responsible                          = rec_h.responsible,

                vacancy_id                           = rec_h.vacancy_id,

                active                               = TRUE

            WHERE id = v_int_id;

        ELSE

            v_int_id := NEXTVAL('employee_recruitment_internal_id_seq');

            INSERT INTO employee_recruitment_internal (

                id, job_position, job_location, job_grade, job_category,

                vacancy_announced_on, recruitment_reference,

                minimum_number_years_in_company,

                no_of_months_since_last_written_notice,

                no_of_months_since_last_promotion, minimum_pms_score,

                no_of_vacancies, workunit_id, job_grade_id,

                highest_cgpa, relevant_experience, last_date_to_apply,

                create_uid, create_date, write_uid, write_date,

                vacancy_reference, responsible, vacancy_id, active

            ) VALUES (

                v_int_id,

                rec_h.job_position,   rec_h.job_location,

                rec_h.job_grade,      rec_h.job_category,

                rec_h.vacancy_announced_on,

                rec_h.recruitment_reference,

                rec_h.minimum_number_years_in_company,

                rec_h.no_of_months_since_last_written_notice,

                rec_h.no_of_months_since_last_promotion,

                rec_h.minimum_pms_score,

                rec_h.no_of_vacancies,

                rec_h.workunit_id,    rec_h.job_grade_id,

                rec_h.highest_cgpa,   rec_h.relevant_experience,

                rec_h.last_date_to_apply,

                rec_h.create_uid, rec_h.create_date,

                rec_h.write_uid, rec_h.write_date,

                rec_h.vacancy_reference, rec_h.responsible, rec_h.vacancy_id, TRUE

            );

        END IF;



        -- Clean up duplicate rows for the same vacancy

        DELETE FROM employee_recruitment_internal

        WHERE (vacancy_id = rec_h.vacancy_id OR vacancy_reference = rec_h.vacancy_reference)

          AND id != v_int_id;



        -- Delete existing eligible employee lines for clean re-population

        DELETE FROM internal_recruitment_eligible_employees

        WHERE internal_recruitment_id = v_int_id;



        FOR rec_l IN

            SELECT DISTINCT

                he.id                           AS emp_name,

                rec_h.job_position              AS target_position_id,

                eg.grade_code                   AS emp_grade,

                hj.name->>'en_US'               AS emp_position,

                hj.employee_category            AS emp_category,

                hj.type_of_employment           AS emp_type,

                he.gender                       AS emp_gender,

                ou."name"                       AS current_work_unit,

                ic.supervisory_experience,

                ic.current_position,

                ic.service_in_company,

                ic.employment_experience,

                ic.educational_qualification,

                85                              AS cgpa,

                ic.name                         AS current_department,

                ic.last_promotion               AS last_promotion,

                CAST('N' AS boolean)            AS demoted,

                ic.pms_score,

                'HO'                            AS preferred_location,

                CASE 

                    WHEN upper(hj.name->>'en_US') LIKE '%ACTING%' THEN (

                        SELECT current_job_position 

                        FROM supplementary_role sr 

                        WHERE employee_name = he.id AND state = 'approve' 

                        LIMIT 1

                    )

                    ELSE hj.id

                END                             AS position_id,

                eg.id                           AS grade_id,

                ou.id                           AS workunit_id,

                he.create_uid, he.create_date,

                he.write_uid,  he.write_date

            FROM hr_employee          he

            LEFT JOIN hr_job               hj  ON he.job_position              = hj.id

            LEFT JOIN employee_grade        eg  ON he.job_grade                 = eg.id

            LEFT JOIN operating_unit        ou  ON he.default_operating_unit_id = ou.id

            JOIN internal_candidates_v ic  ON he.id                        = ic.employee_id

            WHERE (he.active IS TRUE OR he.active IS NULL)

              AND he.job_position IS NOT NULL

              AND he.job_grade IS NOT NULL

              -- ── Grade Eligibility Filter (Target Grade OR Configured Eligible Grades) ──

              AND (

                  eg.id = rec_h.job_grade_id

                  OR (

                      EXISTS (

                          SELECT 1 FROM employee_recruitment_grade

                          WHERE employee_id = rec_h.job_position

                            AND job_grade IS NOT NULL

                            AND (status IS TRUE OR status IS NULL)

                      )

                      AND eg.id IN (

                          SELECT job_grade

                          FROM employee_recruitment_grade

                          WHERE employee_id = rec_h.job_position

                            AND job_grade IS NOT NULL

                            AND (status IS TRUE OR status IS NULL)

                      )

                  )

              )

              -- ── Position Eligibility Filter (Target Position OR Configured Eligible Positions) ──

              AND (

                  hj.id = rec_h.job_position

                  OR (

                      EXISTS (

                          SELECT 1 FROM employee_recruitment_position

                          WHERE employee_id = rec_h.job_position

                            AND position IS NOT NULL

                            AND (status IS TRUE OR status IS NULL)

                      )

                      AND hj.id IN (

                          SELECT position

                          FROM employee_recruitment_position

                          WHERE employee_id = rec_h.job_position

                            AND position IS NOT NULL

                            AND (status IS TRUE OR status IS NULL)

                      )

                  )

                  OR (

                      NOT EXISTS (

                          SELECT 1 FROM employee_recruitment_position

                          WHERE employee_id = rec_h.job_position

                            AND position IS NOT NULL

                            AND (status IS TRUE OR status IS NULL)

                      )

                      AND (

                          rec_h.job_category IS NULL 

                          OR rec_h.job_category = '' 

                          OR hj.employee_category = rec_h.job_category

                      )

                  )

              )

              -- ── HR-policy numeric criteria ──────────────────

              AND (rec_h.minimum_pms_score IS NULL OR rec_h.minimum_pms_score = 0 OR ic.pms_score >= rec_h.minimum_pms_score)

              AND (rec_h.no_of_months_since_last_promotion IS NULL OR rec_h.no_of_months_since_last_promotion = 0 OR ic.last_promotion >= rec_h.no_of_months_since_last_promotion)

              AND (rec_h.relevant_experience IS NULL OR rec_h.relevant_experience = 0 OR ic.total_experience >= rec_h.relevant_experience)

              AND (rec_h.minimum_number_years_in_company IS NULL OR rec_h.minimum_number_years_in_company = 0 OR ic.service_in_company >= rec_h.minimum_number_years_in_company)

              AND (rec_h.supervisory_experience IS NULL OR rec_h.supervisory_experience = 0 OR ic.supervisory_experience >= rec_h.supervisory_experience)

        LOOP

            INSERT INTO internal_recruitment_eligible_employees (

                id, internal_recruitment_id, emp_name, target_position_id,

                emp_grade, emp_position, emp_category, emp_type, emp_gender,

                current_work_unit, service_in_company, job_experience,

                employment_experience, total_experience,

                educational_qualification, cgpa, relevant_experience,

                supervisory_experience, last_promotion, pms_score,

                preferred_location, written_warning, demoted,

                grade_id, position_id, workunit_id, current_department,

                create_uid, create_date, write_uid, write_date, active

            ) VALUES (

                NEXTVAL('internal_recruitment_eligible_employees_id_seq'),

                v_int_id,

                rec_l.emp_name,

                rec_l.target_position_id,

                rec_l.emp_grade,

                rec_l.emp_position,

                rec_l.emp_category,

                rec_l.emp_type,

                rec_l.emp_gender,

                rec_l.current_work_unit,

                rec_l.service_in_company,

                rec_l.service_in_company,

                rec_l.employment_experience,

                (rec_l.service_in_company + COALESCE(rec_l.employment_experience, 0)),

                rec_l.educational_qualification,

                rec_l.cgpa::float,

                0.0,

                rec_l.supervisory_experience,

                rec_l.last_promotion,

                rec_l.pms_score,

                rec_l.preferred_location,

                0.0,

                rec_l.demoted,

                rec_l.grade_id,

                rec_l.position_id,

                rec_l.workunit_id,

                rec_l.current_department,

                rec_l.create_uid, rec_l.create_date,

                rec_l.write_uid, rec_l.write_date,

                TRUE

            );

        END LOOP;

    END LOOP;

END;

$function$
        """)

    def _ensure_all_recruitment_indexes(self):
        """Creates or verifies performance indexes for recruitment tables, views, and routines."""
        composite_indexes = [
            ('idx_hr_exp_info_emp_exp', 'hr_experience_info_job', '(employee_id, experience)'),
            ('idx_hr_qual_info_emp_id_qual', 'hr_qualification_info_job', '(employee_id, qualification)'),
            ('idx_hr_job_hist_emp_date_desc', 'hr_job_history', '(employee_id, job_history_start_date DESC)'),
            ('idx_hr_job_hist_emp_promo', 'hr_job_history', "(employee_id, job_history_start_date DESC) WHERE lower(trim(reason_for_change)) = 'promotion'"),
            ('idx_emp_rec_avail_vac_user', 'employee_recruitment_available', '(vacancy_id, employee_user_id, application_status)'),
            ('idx_job_vac_pos_ou_state', 'job_vacancy', '(job_position, operating_unit_id, state, vacancy_status)'),
            ('idx_iree_rec_emp_flag', 'internal_recruitment_eligible_employees', '(internal_recruitment_id, emp_name, select_flag)'),
            ('idx_eri_vac_pos_grade', 'employee_recruitment_internal', '(vacancy_id, job_position, job_grade_id, active)'),
            ('idx_cand_edu_cand_id', 'candidate_education', '(candidate_id)'),
            ('idx_cand_exp_cand_id', 'candidate_experience', '(candidate_id)'),
            ('idx_emp_rec_grade_emp_grade', 'employee_recruitment_grade', '(employee_id, job_grade, status)'),
            ('idx_emp_rec_pos_emp_pos', 'employee_recruitment_position', '(employee_id, position, status)'),
        ]
        self._ensure_module_performance_indexes('custom_recruitment', composite_indexes)

    def _ensure_module_performance_indexes(self, module_name, composite_indexes=None):
        cr = self.env.cr
        if composite_indexes:
            for iname, tbl, cols in composite_indexes:
                try:
                    with cr.savepoint():
                        cr.execute(f"CREATE INDEX IF NOT EXISTS {iname} ON {tbl} {cols};")
                except Exception as e:
                    _logger.debug("Composite index %s skipped: %s", iname, e)

        try:
            cr.execute("""
                SELECT replace(im.model, '.', '_') as table_name
                FROM ir_model im
                JOIN ir_model_data imd ON imd.res_id = im.id AND imd.model = 'ir.model'
                WHERE imd.module = %s;
            """, (module_name,))
            tables = [r[0] for r in cr.fetchall()]
            if not tables:
                return

            cr.execute("""
                SELECT table_name 
                FROM information_schema.tables 
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name = ANY(%s);
            """, (tables,))
            valid_tables = [r[0] for r in cr.fetchall()]

            cr.execute("""
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = ANY(%s)
                  AND (
                      column_name LIKE '%%_id'
                      OR column_name IN ('job_position', 'job_grade', 'operating_unit', 'employee_id',
                                         'department_id', 'workunit_id', 'candidate_id', 'vacancy_id',
                                         'plan_id', 'exam_id', 'session_id', 'employee_name', 'interviewer_id')
                      OR (column_name IN ('state', 'active', 'application_status', 'vacancy_status', 'status', 'stage_id') AND data_type IN ('character varying', 'boolean', 'integer'))
                      OR (column_name IN ('start_date', 'end_date', 'reference_date', 'opening_date', 'last_date_to_apply', 'sent_date', 'effective_date', 'job_history_start_date') AND data_type IN ('date', 'timestamp without time zone'))
                  );
            """, (valid_tables,))
            candidates = cr.fetchall()
            for tbl, col, dtype in candidates:
                short_tbl = tbl[:25]
                short_col = col[:25]
                idx_name = f"idx_{short_tbl}_{short_col}"
                if len(idx_name) > 63:
                    idx_name = idx_name[:63]
                try:
                    with cr.savepoint():
                        cr.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {tbl} ({col});")
                except Exception as e:
                    _logger.debug("Index %s on %s.%s skipped: %s", idx_name, tbl, col, e)
            _logger.info("Performance indexes for module '%s' verified/created.", module_name)
        except Exception as e:
            _logger.error("Failed to generate dynamic indexes for module '%s': %s", module_name, e)
