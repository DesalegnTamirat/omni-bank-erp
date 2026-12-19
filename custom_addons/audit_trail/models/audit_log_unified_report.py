# -*- coding: utf-8 -*-
from odoo import models, fields, tools, _
from odoo.exceptions import ValidationError

from .audit_log import EVENT_TYPE_SELECTION, OPERATION_SELECTION


class AuditLogUnifiedReport(models.Model):
    """
    Read-only SQL UNION ALL view combining active audit.log and archived audit.log.archive,
    joined with hr.employee and hr.department for consolidated reporting.
    """
    _name = 'audit.log.unified.report'
    _description = 'Consolidated Audit Log Report (Current & Archived)'
    _auto = False
    _order = 'log_date desc, id desc'
    _rec_name = 'res_name'

    log_date = fields.Datetime(string='Date & Time', readonly=True)
    source = fields.Selection([
        ('current', 'Current'),
        ('archived', 'Archived'),
    ], string='Source', readonly=True)
    original_log_id = fields.Integer(string='Original Log ID', readonly=True)
    transaction_id = fields.Char(string='Transaction ID', readonly=True)
    batch_ref = fields.Char(string='Archive Batch Ref', readonly=True)
    archived_date = fields.Datetime(string='Archived On', readonly=True)

    event_type = fields.Selection(EVENT_TYPE_SELECTION, string='Event Type', readonly=True)
    operation = fields.Selection(OPERATION_SELECTION, string='Operation', readonly=True)

    module = fields.Char(string='Module', readonly=True)
    model_id = fields.Many2one('ir.model', string='Model', readonly=True)
    model_name = fields.Char(string='Technical Model', readonly=True)
    model_description = fields.Char(string='Model Label', readonly=True)
    res_id = fields.Integer(string='Record ID', readonly=True)
    res_name = fields.Char(string='Record Name', readonly=True)

    field_name = fields.Char(string='Field Technical', readonly=True)
    field_description = fields.Char(string='Field Label', readonly=True)
    old_value = fields.Text(string='Old Value', readonly=True)
    new_value = fields.Text(string='New Value', readonly=True)

    user_id = fields.Many2one('res.users', string='User', readonly=True)
    user_name = fields.Char(string='User Name', readonly=True)
    user_login = fields.Char(string='User Login', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True)
    employee_name = fields.Char(string='Employee Name', readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    department_name = fields.Char(string='Department Name', readonly=True)
    ip_address = fields.Char(string='IP Address', readonly=True)

    def write(self, vals):
        raise ValidationError(_('Consolidated audit report records are read-only.'))

    def unlink(self):
        raise ValidationError(_('Consolidated audit report records are read-only.'))

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        dept_field = self.env['hr.department']._fields.get('name')
        if dept_field and getattr(dept_field, 'translate', False):
            dept_name_sql = "COALESCE(hd.name->>'en_US', (SELECT value FROM jsonb_each_text(hd.name) LIMIT 1), '')"
        else:
            dept_name_sql = "COALESCE(hd.name::text, '')"

        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                SELECT
                    (al.id * 10 + 1) AS id,
                    al.create_date AS log_date,
                    'current'::varchar AS source,
                    al.id AS original_log_id,
                    al.transaction_id AS transaction_id,
                    NULL::varchar AS batch_ref,
                    NULL::timestamp AS archived_date,
                    COALESCE(al.event_type, 'data_change') AS event_type,
                    al.operation AS operation,
                    al.module AS module,
                    al.model_id AS model_id,
                    al.model_name AS model_name,
                    al.model_description AS model_description,
                    al.res_id AS res_id,
                    al.res_name AS res_name,
                    al.field_name AS field_name,
                    al.field_description AS field_description,
                    al.old_value AS old_value,
                    al.new_value AS new_value,
                    al.user_id AS user_id,
                    COALESCE(al.user_name, ru_partner.name) AS user_name,
                    COALESCE(al.user_login, ru.login) AS user_login,
                    COALESCE(al.employee_id, emp_u.id) AS employee_id,
                    COALESCE(al.employee_name, emp_direct.name, emp_u.name) AS employee_name,
                    COALESCE(emp_direct.department_id, emp_u.department_id) AS department_id,
                    {dept_name_sql} AS department_name,
                    al.ip_address AS ip_address
                FROM audit_log al
                LEFT JOIN res_users ru ON ru.id = al.user_id
                LEFT JOIN res_partner ru_partner ON ru_partner.id = ru.partner_id
                LEFT JOIN hr_employee emp_direct ON emp_direct.id = al.employee_id
                LEFT JOIN LATERAL (
                    SELECT he.id, he.name, he.department_id
                    FROM hr_employee he
                    WHERE he.user_id = al.user_id
                    ORDER BY he.active DESC, he.id ASC
                    LIMIT 1
                ) emp_u ON al.employee_id IS NULL AND al.user_id IS NOT NULL
                LEFT JOIN hr_department hd ON hd.id = COALESCE(emp_direct.department_id, emp_u.department_id)

                UNION ALL

                SELECT
                    (ala.id * 10 + 2) AS id,
                    ala.event_date AS log_date,
                    'archived'::varchar AS source,
                    ala.original_log_id AS original_log_id,
                    ala.transaction_id AS transaction_id,
                    ala.batch_ref AS batch_ref,
                    ala.archived_date AS archived_date,
                    COALESCE(ala.event_type, 'data_change') AS event_type,
                    ala.operation AS operation,
                    ala.module AS module,
                    ala.model_id AS model_id,
                    ala.model_name AS model_name,
                    ala.model_description AS model_description,
                    ala.res_id AS res_id,
                    ala.res_name AS res_name,
                    ala.field_name AS field_name,
                    ala.field_description AS field_description,
                    ala.old_value AS old_value,
                    ala.new_value AS new_value,
                    ala.user_id AS user_id,
                    COALESCE(ala.user_name, ru_partner2.name) AS user_name,
                    COALESCE(ala.user_login, ru2.login) AS user_login,
                    COALESCE(ala.employee_id, emp_u2.id) AS employee_id,
                    COALESCE(ala.employee_name, emp_direct2.name, emp_u2.name) AS employee_name,
                    COALESCE(emp_direct2.department_id, emp_u2.department_id) AS department_id,
                    {dept_name_sql.replace('hd.', 'hd2.')} AS department_name,
                    ala.ip_address AS ip_address
                FROM audit_log_archive ala
                LEFT JOIN res_users ru2 ON ru2.id = ala.user_id
                LEFT JOIN res_partner ru_partner2 ON ru_partner2.id = ru2.partner_id
                LEFT JOIN hr_employee emp_direct2 ON emp_direct2.id = ala.employee_id
                LEFT JOIN LATERAL (
                    SELECT he2.id, he2.name, he2.department_id
                    FROM hr_employee he2
                    WHERE he2.user_id = ala.user_id
                    ORDER BY he2.active DESC, he2.id ASC
                    LIMIT 1
                ) emp_u2 ON ala.employee_id IS NULL AND ala.user_id IS NOT NULL
                LEFT JOIN hr_department hd2 ON hd2.id = COALESCE(emp_direct2.department_id, emp_u2.department_id)
            )
        """)
