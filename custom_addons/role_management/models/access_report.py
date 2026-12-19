# -*- coding: utf-8 -*-
from odoo import _, fields, models, tools


def _detail_cte(env, ou_expr='NULL::integer'):
    """CTEs returning one row per (employee, effective group).

    Effective = directly assigned groups plus everything they imply, so the
    result is the same whichever way this Odoo version stores user groups.
    """
    users_f = env['res.users']._fields['group_ids']
    implied_f = env['res.groups']._fields['implied_ids']
    rel = users_f.relation or 'res_groups_users_rel'
    c_uid = users_f.column1 or 'uid'
    c_gid = users_f.column2 or 'gid'
    irel = implied_f.relation or 'res_groups_implied_rel'
    i_gid = implied_f.column1 or 'gid'
    i_hid = implied_f.column2 or 'hid'
    return """
        WITH RECURSIVE active_emp_users AS (
            SELECT DISTINCT emp.id AS emp_id, u.id AS uid,
                   emp.department_id AS department_id,
                   emp.company_id AS company_id,
                   {ou_expr} AS operating_unit_id
              FROM hr_employee emp
              JOIN res_users u ON u.id = emp.user_id
             WHERE emp.active AND u.active AND NOT u.share
        ),
        group_closure(root_gid, gid) AS (
            SELECT id, id FROM res_groups
            UNION
            SELECT gc.root_gid, i.{i_hid}
              FROM group_closure gc
              JOIN {irel} i ON i.{i_gid} = gc.gid
        ),
        eff AS (
            SELECT DISTINCT r.{c_uid} AS uid, gc.gid
              FROM {rel} r
              JOIN (SELECT DISTINCT uid FROM active_emp_users) au ON au.uid = r.{c_uid}
              JOIN group_closure gc ON gc.root_gid = r.{c_gid}
        ),
        gmod AS (
            SELECT res_id AS gid, MIN(module) AS module
              FROM ir_model_data
             WHERE model = 'res.groups'
          GROUP BY res_id
        ),
        detail AS (
            SELECT a.emp_id AS employee_id,
                   a.uid AS user_id,
                   a.department_id AS department_id,
                   a.company_id AS company_id,
                   a.operating_unit_id AS operating_unit_id,
                   e.gid AS group_id,
                   COALESCE(gm.module, 'custom') AS module_name,
                   EXISTS (SELECT 1 FROM hr_auto_role_grant ag
                            WHERE ag.user_id = a.uid AND ag.group_id = e.gid) AS auto_granted
              FROM active_emp_users a
              JOIN eff e ON e.uid = a.uid
              LEFT JOIN gmod gm ON gm.gid = e.gid
        )
    """.format(
        rel=rel, c_uid=c_uid, c_gid=c_gid,
        irel=irel, i_gid=i_gid, i_hid=i_hid,
        ou_expr=ou_expr,
    )


class HrAutoRoleGroupAccess(models.Model):
    """Detail: which employee holds which role (one row per employee+role)."""
    _name = 'hr.auto.role.group.access'
    _description = 'Employees with Access per Role'
    _auto = False
    _order = 'module_name, group_id, employee_id'

    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True)
    user_id = fields.Many2one('res.users', string='User', readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    company_id = fields.Many2one('res.company', string='Company', readonly=True)
    group_id = fields.Many2one('res.groups', string='Role', readonly=True)
    module_name = fields.Char(string='Module', readonly=True)
    auto_granted = fields.Boolean(string='Auto-granted', readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %s AS (
                %s
                SELECT row_number() OVER (ORDER BY d.employee_id, d.group_id) AS id,
                       d.employee_id, d.user_id, d.department_id, d.company_id,
                       d.group_id, d.module_name, d.auto_granted
                  FROM detail d
            )
        """ % (self._table, _detail_cte(self.env)))


class HrAutoRoleEmployeeSummary(models.Model):
    """Paginated employee summary: 1 row per employee, click to inspect their Role Cards."""
    _name = 'hr.auto.role.employee.summary'
    _description = 'Employee Role Summary'
    _auto = False
    _order = 'employee_id asc, id'

    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True)
    user_id = fields.Many2one('res.users', string='User Account', readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    module_count = fields.Integer(string='Apps', readonly=True)
    roles_count = fields.Integer(string='Total Roles', readonly=True)
    auto_granted_count = fields.Integer(string='Rule-Granted', readonly=True)
    manual_granted_count = fields.Integer(string='Direct / Manual', readonly=True)
    module_summary = fields.Char(string='Applications', readonly=True)
    role_summary = fields.Char(string='Roles Held', readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        lang = self.env.lang or 'en_US'
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                {_detail_cte(self.env)}
                SELECT d.employee_id AS id,
                       d.employee_id,
                       MIN(d.user_id) AS user_id,
                       MIN(d.department_id) AS department_id,
                       COUNT(DISTINCT d.module_name)::integer AS module_count,
                       COUNT(DISTINCT d.group_id)::integer AS roles_count,
                       COUNT(DISTINCT CASE WHEN d.auto_granted THEN d.group_id END)::integer AS auto_granted_count,
                       COUNT(DISTINCT CASE WHEN NOT d.auto_granted THEN d.group_id END)::integer AS manual_granted_count,
                       STRING_AGG(DISTINCT d.module_name, ', ' ORDER BY d.module_name)::varchar AS module_summary,
                       STRING_AGG(
                           DISTINCT COALESCE(g.name->>%s, g.name->>'en_US', ''),
                           ', '
                       )::varchar AS role_summary
                  FROM detail d
                  JOIN res_groups g ON g.id = d.group_id
                 WHERE d.module_name != 'base'
              GROUP BY d.employee_id
            )
        """, [lang])

    def action_open_employee_cards(self):
        """Open the Role Cards Kanban view filtered specifically to the clicked employee."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('%s — Assigned Role Cards', self.employee_id.name),
            'res_model': 'hr.auto.role.group.access',
            'view_mode': 'kanban,list,pivot',
            'domain': [('employee_id', '=', self.employee_id.id), ('module_name', '!=', 'base')],
            'context': {'search_default_hide_base': 1},
            'target': 'current',
        }
