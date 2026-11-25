# -*- coding: utf-8 -*-
import logging
from odoo import tools

_logger = logging.getLogger(__name__)


def safe_create_column(cr, table, column, col_type):
    if not tools.sql.column_exists(cr, table, column):
        tools.sql.create_column(cr, table, column, col_type)


def migrate(cr, version):
    _logger.info("Running hr_employee_custom pre-migration to 19.0.1.0.1...")

    # 1. Ensure required database columns exist safely
    safe_create_column(cr, "hr_employee", "age", "varchar")
    safe_create_column(cr, "hr_employee", "phone_num", "varchar")
    safe_create_column(cr, "hr_employee", "personal_phone", "varchar")
    safe_create_column(cr, "hr_employee", "private_email", "varchar")
    safe_create_column(cr, "hr_employee", "personal_email", "varchar")
    safe_create_column(cr, "hr_employee", "marital", "varchar")

    # 2. Sync marital status from hr_version if empty, default to single
    try:
        with cr.savepoint():
            cr.execute("""
                UPDATE hr_employee e
                SET marital = v.marital
                FROM hr_version v
                WHERE v.employee_id = e.id
                  AND (e.marital IS NULL OR e.marital = '')
                  AND v.marital IS NOT NULL;

                UPDATE hr_employee
                SET marital = 'single'
                WHERE marital IS NULL OR marital = '';
            """)
    except Exception as e:
        _logger.warning("pre-migrate: could not sync marital from hr_version: %s", e)

    # 3. Two-way sync phone_num and personal_phone / private_phone
    try:
        with cr.savepoint():
            cr.execute("""
                UPDATE hr_employee
                SET phone_num = COALESCE(personal_phone, private_phone)
                WHERE (phone_num IS NULL OR phone_num = '')
                  AND COALESCE(personal_phone, private_phone) IS NOT NULL;
                UPDATE hr_employee
                SET personal_phone = phone_num
                WHERE (personal_phone IS NULL OR personal_phone = '')
                  AND phone_num IS NOT NULL;
            """)
    except Exception as e:
        _logger.warning("pre-migrate: could not sync phone_num: %s", e)

    # 4. Two-way sync private_email and personal_email
    try:
        with cr.savepoint():
            cr.execute("""
                UPDATE hr_employee
                SET private_email = personal_email
                WHERE (private_email IS NULL OR private_email = '')
                  AND personal_email IS NOT NULL;
                UPDATE hr_employee
                SET personal_email = private_email
                WHERE (personal_email IS NULL OR personal_email = '')
                  AND private_email IS NOT NULL;
            """)
    except Exception as e:
        _logger.warning("pre-migrate: could not sync private_email: %s", e)

    # 5. Populate age column for all records with a birthday
    try:
        with cr.savepoint():
            cr.execute("""
                UPDATE hr_employee
                SET age = EXTRACT(YEAR FROM age(CURRENT_DATE, birthday))::varchar
                WHERE birthday IS NOT NULL;
            """)
    except Exception as e:
        _logger.warning("pre-migrate: could not calculate age: %s", e)

    # 6. Restore substantive grade for employees in active acting/supplementary roles
    # (Acting changes position only; employee substantive grade must not change)
    try:
        with cr.savepoint():
            cr.execute("""
                UPDATE hr_employee he
                SET job_grade = sr.job_grade
                FROM supplementary_role sr
                WHERE (sr.employee_name = he.id OR sr.acting_employee = he.id)
                  AND sr.state = 'approved'
                  AND sr.job_grade IS NOT NULL
                  AND he.job_grade = sr.job_grade1
                  AND sr.job_grade != sr.job_grade1;

                UPDATE hr_version hv
                SET job_grade = sr.job_grade
                FROM supplementary_role sr
                WHERE (sr.employee_name = hv.employee_id OR sr.acting_employee = hv.employee_id)
                  AND sr.state = 'approved'
                  AND sr.job_grade IS NOT NULL
                  AND hv.job_grade = sr.job_grade1
                  AND sr.job_grade != sr.job_grade1
                  AND hv.state IN ('open', 'draft', 'probation');
            """)
    except Exception as e:
        _logger.warning("pre-migrate: could not restore substantive grade for acting employees: %s", e)

    _logger.info("hr_employee_custom pre-migration completed successfully.")
