# -*- coding: utf-8 -*-
from datetime import datetime, timedelta
import pytz

from odoo import _, api, fields, models, tools
from odoo.tools.sql import column_exists, table_exists

from .access_report import _detail_cte


class RoleOverviewDashboard(models.Model):
    """Whole Role Management Overview Dashboard."""
    _name = 'role.overview.dashboard'
    _description = 'Role Management Overview'
    _auto = False
    _order = 'sequence, name'

    name = fields.Char(string='Section / Metric', readonly=True)
    sequence = fields.Integer(string='Sequence', readonly=True)
    category = fields.Selection([
        ('kpi', 'Executive KPI Card'),
        ('activity', 'Role Activity Log Summary'),
        ('module', 'Application Access Breakdown'),
        ('dept', 'Department Access Breakdown'),
        ('ou', 'Operating Unit Access Breakdown'),
    ], string='Category', readonly=True)

    total_active_rules = fields.Integer(string='Active Rules', readonly=True)
    total_draft_rules = fields.Integer(string='Draft Rules', readonly=True)
    total_granted_records = fields.Integer(string='Managed Role Assignments', readonly=True)
    total_managed_users = fields.Integer(string='Users with Managed Roles', readonly=True)
    total_managed_employees = fields.Integer(string='Employees with Access', readonly=True)
    recent_changes_count = fields.Integer(string='Changes in Last 7 Days', readonly=True)

    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    operating_unit_id = fields.Many2one('operating.unit', string='Operating Unit', readonly=True)
    module_name = fields.Char(string='Application / Module', readonly=True)
    roles_count = fields.Integer(string='Active Roles', readonly=True)
    users_count = fields.Integer(string='Total Users', readonly=True)
    auto_granted_count = fields.Integer(string='Auto-Granted Users', readonly=True)
    manual_granted_count = fields.Integer(string='Direct/Manual Users', readonly=True)

    # ------------------------------------------------------------------
    # SQL VIEW
    # ------------------------------------------------------------------
    def init(self):
        cr = self.env.cr
        tools.drop_view_if_exists(cr, self._table)

        # Ensure fast index coverage for dashboard queries on large databases
        cr.execute("""
            CREATE INDEX IF NOT EXISTS hr_auto_role_log_create_date_idx
                ON hr_auto_role_log (create_date DESC);
            CREATE INDEX IF NOT EXISTS hr_auto_role_log_action_date_idx
                ON hr_auto_role_log (action, create_date);
            CREATE INDEX IF NOT EXISTS hr_employee_user_active_idx
                ON hr_employee (user_id, active);
            CREATE INDEX IF NOT EXISTS res_users_active_share_idx
                ON res_users (active, share);
            CREATE INDEX IF NOT EXISTS res_partner_lower_email_idx
                ON res_partner (LOWER(BTRIM(email)))
                WHERE email IS NOT NULL AND BTRIM(email) <> '';
            CREATE INDEX IF NOT EXISTS res_users_lower_login_idx
                ON res_users (LOWER(BTRIM(login)))
                WHERE login IS NOT NULL AND BTRIM(login) <> '';
        """)

        # Match the employee OU field priority used by hr.auto.role.rule.
        if column_exists(cr, 'hr_employee', 'default_operating_unit_id'):
            ou_expr = 'emp.default_operating_unit_id'
        elif column_exists(cr, 'hr_employee', 'operating_unit_id'):
            ou_expr = 'emp.operating_unit_id'
        elif column_exists(cr, 'res_users', 'default_operating_unit_id'):
            ou_expr = 'u.default_operating_unit_id'
        else:
            ou_expr = 'NULL::integer'
        has_ou = ou_expr != 'NULL::integer' and table_exists(cr, 'operating_unit')

        ou_section_sql = ""
        if has_ou:
            ou_section_sql = f"""
                UNION ALL

                -- 4. Operating Unit Breakdown
                SELECT
                    (3000000 + os.operating_unit_id)::integer AS id,
                    ou.name::varchar AS name,
                    30 AS sequence,
                    'ou'::varchar AS category,
                    0 AS total_active_rules,
                    0 AS total_draft_rules,
                    0 AS total_granted_records,
                    0 AS total_managed_users,
                    0 AS total_managed_employees,
                    0 AS recent_changes_count,
                    NULL::integer AS department_id,
                    os.operating_unit_id AS operating_unit_id,
                    NULL::varchar AS module_name,
                    os.roles_cnt::integer AS roles_count,
                    os.users_cnt::integer AS users_count,
                    os.auto_cnt::integer AS auto_granted_count,
                    os.manual_cnt::integer AS manual_granted_count
                FROM (
                    {_detail_cte(self.env, ou_expr=ou_expr)}
                    SELECT
                        d.operating_unit_id,
                        COUNT(DISTINCT d.group_id) AS roles_cnt,
                        COUNT(DISTINCT d.user_id) AS users_cnt,
                        COUNT(DISTINCT CASE WHEN d.auto_granted THEN d.user_id END) AS auto_cnt,
                        COUNT(DISTINCT CASE WHEN NOT d.auto_granted THEN d.user_id END) AS manual_cnt
                    FROM detail d
                    WHERE d.operating_unit_id IS NOT NULL
                    GROUP BY d.operating_unit_id
                ) os
                JOIN operating_unit ou ON ou.id = os.operating_unit_id
            """

        detail_cte_no_ou = _detail_cte(self.env, ou_expr='NULL::integer')
        lang = self.env.lang or 'en_US'

        cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                -- 1. KPI Card Row (no recursive CTE -> instant load)
                SELECT
                    1 AS id,
                    'Overview Metrics'::varchar AS name,
                    1 AS sequence,
                    'kpi'::varchar AS category,
                    (SELECT COUNT(*) FROM hr_auto_role_rule WHERE active AND state = 'active')::integer AS total_active_rules,
                    (SELECT COUNT(*) FROM hr_auto_role_rule WHERE active AND state = 'draft')::integer AS total_draft_rules,
                    (SELECT COUNT(*) FROM hr_auto_role_grant)::integer AS total_granted_records,
                    (SELECT COUNT(DISTINCT user_id) FROM hr_auto_role_grant)::integer AS total_managed_users,
                    (SELECT COUNT(DISTINCT emp.id)
                       FROM hr_employee emp
                       JOIN res_users u ON u.id = emp.user_id
                       JOIN hr_auto_role_grant ag ON ag.user_id = u.id
                      WHERE emp.active AND u.active AND NOT u.share)::integer AS total_managed_employees,
                    (SELECT COUNT(*) FROM hr_auto_role_log
                      WHERE action IN ('granted', 'revoked')
                        AND create_date >= (NOW() - INTERVAL '7 days'))::integer AS recent_changes_count,
                    NULL::integer AS department_id,
                    NULL::integer AS operating_unit_id,
                    NULL::varchar AS module_name,
                    0::integer AS roles_count,
                    0::integer AS users_count,
                    0::integer AS auto_granted_count,
                    0::integer AS manual_granted_count

                UNION ALL

                -- 2. Module Breakdown
                SELECT
                    (1000000 + ('x' || SUBSTR(MD5(ms.module_name), 1, 7))::bit(28)::int)::integer AS id,
                    ms.module_name::varchar AS name,
                    10 AS sequence,
                    'module'::varchar AS category,
                    0 AS total_active_rules,
                    0 AS total_draft_rules,
                    0 AS total_granted_records,
                    0 AS total_managed_users,
                    0 AS total_managed_employees,
                    0 AS recent_changes_count,
                    NULL::integer AS department_id,
                    NULL::integer AS operating_unit_id,
                    ms.module_name::varchar AS module_name,
                    ms.roles_cnt::integer AS roles_count,
                    ms.users_cnt::integer AS users_count,
                    ms.auto_cnt::integer AS auto_granted_count,
                    ms.manual_cnt::integer AS manual_granted_count
                FROM (
                    {detail_cte_no_ou}
                    SELECT
                        d.module_name,
                        COUNT(DISTINCT d.group_id) AS roles_cnt,
                        COUNT(DISTINCT d.user_id) AS users_cnt,
                        COUNT(DISTINCT CASE WHEN d.auto_granted THEN d.user_id END) AS auto_cnt,
                        COUNT(DISTINCT CASE WHEN NOT d.auto_granted THEN d.user_id END) AS manual_cnt
                    FROM detail d
                    WHERE d.module_name != 'base'
                    GROUP BY d.module_name
                ) ms

                UNION ALL

                -- 3. Department Breakdown
                SELECT
                    (2000000 + ds.department_id)::integer AS id,
                    COALESCE(
                        dp.name->>%s,
                        dp.name->>'en_US',
                        (SELECT value FROM jsonb_each_text(dp.name) LIMIT 1)
                    )::varchar AS name,
                    20 AS sequence,
                    'dept'::varchar AS category,
                    0 AS total_active_rules,
                    0 AS total_draft_rules,
                    0 AS total_granted_records,
                    0 AS total_managed_users,
                    0 AS total_managed_employees,
                    0 AS recent_changes_count,
                    ds.department_id AS department_id,
                    NULL::integer AS operating_unit_id,
                    NULL::varchar AS module_name,
                    ds.roles_cnt::integer AS roles_count,
                    ds.users_cnt::integer AS users_count,
                    ds.auto_cnt::integer AS auto_granted_count,
                    ds.manual_cnt::integer AS manual_granted_count
                FROM (
                    {detail_cte_no_ou}
                    SELECT
                        d.department_id,
                        COUNT(DISTINCT d.group_id) AS roles_cnt,
                        COUNT(DISTINCT d.user_id) AS users_cnt,
                        COUNT(DISTINCT CASE WHEN d.auto_granted THEN d.user_id END) AS auto_cnt,
                        COUNT(DISTINCT CASE WHEN NOT d.auto_granted THEN d.user_id END) AS manual_cnt
                    FROM detail d
                    WHERE d.department_id IS NOT NULL
                    GROUP BY d.department_id
                ) ds
                JOIN hr_department dp ON dp.id = ds.department_id
                {ou_section_sql}

                UNION ALL

                -- 5. Role Activity Log Summary Cards
                SELECT
                    vals.id::integer AS id,
                    vals.name::varchar AS name,
                    5 AS sequence,
                    'activity'::varchar AS category,
                    0 AS total_active_rules,
                    0 AS total_draft_rules,
                    0 AS total_granted_records,
                    0 AS total_managed_users,
                    0 AS total_managed_employees,
                    0 AS recent_changes_count,
                    NULL::integer AS department_id,
                    NULL::integer AS operating_unit_id,
                    vals.code::varchar AS module_name,
                    0::integer AS roles_count,
                    0::integer AS users_count,
                    0::integer AS auto_granted_count,
                    0::integer AS manual_granted_count
                FROM (VALUES
                    (4001, 'Automated Rules', 'rule'),
                    (4002, 'Manual Assignments', 'manual_wizard'),
                    (4003, 'Temporary Access', 'temporary'),
                    (4004, 'Settings / External', 'settings'),
                    (4005, 'User Enable / Disable', 'user_status'),
                    (4006, 'Dry Run Simulations', 'dry_run')
                ) AS vals(id, name, code)
            )
        """, [lang])

    # ------------------------------------------------------------------
    # CLICK-THROUGH ACTIONS
    # ------------------------------------------------------------------
    def _open_model(self, name, model, domain=None, context=None):
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': model,
            'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': domain or [],
            'context': context or {},
        }

    def _open_group_access(self, name, domain, context=None):
        """Open the 'Employees by Role' action with an extra domain."""
        action = self.env['ir.actions.actions']._for_xml_id(
            'role_management.action_auto_role_group_access')
        action['name'] = name
        action['domain'] = domain
        action['context'] = context or {}
        return action

    def action_open_details(self):
        """Whole-card click: open the employees/roles/logs behind this card."""
        self.ensure_one()
        if self.category == 'activity':
            _df, _dt, dt_from, dt_to_excl, label = self._get_period_utc_window()
            base = [('create_date', '>=', dt_from), ('create_date', '<', dt_to_excl)]
            extra = {
                'rule': [('origin_type', '=', 'rule'), ('action', 'in', ('granted', 'revoked'))],
                'manual_wizard': [('origin_type', '=', 'manual_wizard'), ('action', 'in', ('granted', 'revoked'))],
                'temporary': [('origin_type', '=', 'temporary'), ('action', 'in', ('granted', 'revoked'))],
                'settings': [('origin_type', '=', 'settings'), ('action', 'in', ('granted', 'revoked'))],
                'user_status': [('group_name', '=', 'User Account Login Access'), ('action', 'in', ('granted', 'revoked'))],
                'dry_run': [('action', 'in', ('dry_granted', 'dry_revoked'))],
            }.get(self.module_name, [])
            return self._open_model(
                '%s (%s)' % (self.name, label), 'hr.auto.role.log', base + extra)
        if self.category == 'module':
            return self._open_group_access(
                self.module_name,
                [('module_name', '=', self.module_name)],
                {'group_by': ['group_id']})
        if self.category == 'dept':
            return self._open_group_access(
                self.name,
                [('department_id', '=', self.department_id.id)],
                {'group_by': ['module_name']})
        if self.category == 'ou':
            employee = self.env['hr.employee']
            if 'default_operating_unit_id' in employee._fields:
                path = 'employee_id.default_operating_unit_id'
            elif 'operating_unit_id' in employee._fields:
                path = 'employee_id.operating_unit_id'
            else:
                path = 'user_id.default_operating_unit_id'
            return self._open_group_access(
                self.name,
                [(path, '=', self.operating_unit_id.id)],
                {'group_by': ['employee_id', 'module_name']})
        return self.action_open_active_rules()

    # KPI tiles
    def action_open_active_rules(self):
        return self._open_model(
            'Active Rules', 'hr.auto.role.rule', [('state', '=', 'active')])

    def action_open_draft_rules(self):
        return self._open_model(
            'Draft Rules', 'hr.auto.role.rule', [('state', '=', 'draft')])

    def action_open_employees(self):
        return self._open_group_access(
            'Employees Covered',
            [('auto_granted', '=', True)],
            {'group_by': ['employee_id']})

    def action_open_users(self):
        return self._open_model(
            'Users with Roles', 'hr.auto.role.grant',
            context={'group_by': ['user_id']})

    def action_open_grants(self):
        return self._open_model('Role Grants', 'hr.auto.role.grant')

    def action_open_recent_changes(self):
        _df, _dt, dt_from, dt_to_excl, label = self._get_period_utc_window()
        return self._open_model(
            'Changes (%s)' % label, 'hr.auto.role.log',
            [('action', 'in', ('granted', 'revoked')),
             ('create_date', '>=', dt_from),
             ('create_date', '<', dt_to_excl)])


class RoleOverviewDashboardAttention(models.Model):
    """'Needs attention' counters, channel breakdowns, activity feed & insights."""
    _inherit = 'role.overview.dashboard'

    # Selected date filter summary
    att_period_key = fields.Char(string="Period Key", compute='_compute_attention')
    att_period_label = fields.Char(string="Summary Period", compute='_compute_attention')
    att_period_changes_count = fields.Integer(string="Changes (Period)", compute='_compute_attention')

    # Activity Log Summary Card metrics
    act_card_total = fields.Integer(string="Total Events", compute='_compute_activity_cards')
    act_card_granted = fields.Integer(string="Granted / Enabled", compute='_compute_activity_cards')
    act_card_revoked = fields.Integer(string="Revoked / Disabled", compute='_compute_activity_cards')
    act_card_users = fields.Integer(string="Users Affected", compute='_compute_activity_cards')
    act_card_period = fields.Char(string="Card Period", compute='_compute_activity_cards')

    # Channel breakdown (filtered by selected date window)
    att_rule_changes_7d = fields.Integer(
        string="Rule Changes", compute='_compute_attention')
    att_manual_changes_7d = fields.Integer(
        string="Manual Wizard Changes", compute='_compute_attention')
    att_temp_changes_period = fields.Integer(
        string="Temporary Role Changes", compute='_compute_attention')
    att_settings_changes_7d = fields.Integer(
        string="Settings / External Changes", compute='_compute_attention')

    # Needs-attention monitoring scenarios
    att_no_role_count = fields.Integer(
        string="Employees without role", compute='_compute_attention')
    att_offboarded_count = fields.Integer(
        string="Archived employees with roles", compute='_compute_attention')
    att_disabled_emp_active_user_count = fields.Integer(
        string="Archived employees with active user", compute='_compute_attention')
    att_active_emp_disabled_user_count = fields.Integer(
        string="Active employees with disabled user", compute='_compute_attention')
    att_missing_details_count = fields.Integer(
        string="Employees missing key details", compute='_compute_attention')
    att_admin_count = fields.Integer(
        string="Administrators", compute='_compute_attention')
    att_active_temp_count = fields.Integer(
        string="Active temporary roles", compute='_compute_attention')
    att_expiring_temp_count = fields.Integer(
        string="Temporary roles expiring soon", compute='_compute_attention')
    att_user_no_employee_count = fields.Integer(
        string="Users without employee", compute='_compute_attention')
    att_employee_no_user_count = fields.Integer(
        string="Employees without user", compute='_compute_attention')
    att_invalid_user_count = fields.Integer(
        string="Invalid / stale users", compute='_compute_attention')
    att_dup_unconsumed_user_count = fields.Integer(
        string="Duplicate unconsumed users", compute='_compute_attention')
    att_invalid_partner_count = fields.Integer(
        string="Invalid / stale contacts", compute='_compute_attention')
    att_dup_unconsumed_partner_count = fields.Integer(
        string="Duplicate unconsumed contacts", compute='_compute_attention')
    att_total = fields.Integer(
        string="Items needing attention", compute='_compute_attention')

    # Insights & feed
    att_activity_feed = fields.Json(
        string="Recent activity", compute='_compute_activity_feed')
    att_trend = fields.Json(
        string="Changes per day", compute='_compute_insights')
    att_top_roles = fields.Json(
        string="Top roles", compute='_compute_insights')
    att_unused_roles = fields.Json(
        string="Unused roles", compute='_compute_insights')
    att_unused_count = fields.Integer(
        string="Unused roles count", compute='_compute_insights')

    _ACTIVITY_LIMIT = 10
    _TREND_DAYS = 14
    _TOP_ROLES_LIMIT = 5

    # ------------------------------------------------------------------
    # Helpers (shared by the counters and the click-through actions)
    # ------------------------------------------------------------------
    @api.model
    def _att_access(self):
        return self.env['hr.auto.role.group.access'].with_context(active_test=False)

    @api.model
    def _group_rel_meta(self):
        users_f = self.env['res.users']._fields['group_ids']
        implied_f = self.env['res.groups']._fields['implied_ids']
        return {
            'rel': users_f.relation or 'res_groups_users_rel',
            'c_uid': users_f.column1 or 'uid',
            'c_gid': users_f.column2 or 'gid',
            'irel': implied_f.relation or 'res_groups_implied_rel',
            'i_gid': implied_f.column1 or 'gid',
            'i_hid': implied_f.column2 or 'hid',
        }

    _USER_NON_CONSUMING_TABLES = {
        'res_groups_users_rel',
        'res_company_users_rel',
        'res_users_settings',
        'res_users_settings_volumes',
        'res_users_deletion',
        'res_users_identitycheck',
        'res_users_apikeys',
        'res_users_apikeys_description',
        'digest_digest_res_users_rel',
        'operating_unit_users_rel',
        'change_password_user',
        'change_password_wizard',
        'hr_auto_role_log',
        'hr_role_assign_wizard',
        'hr_auto_role_config',
    }
    _USER_AUDIT_CONSUMPTION_TABLES = {
        'res_users_log',
        'mail_message',
        'mail_activity',
        'sale_order',
        'purchase_order',
        'account_move',
        'account_payment',
        'stock_picking',
        'crm_lead',
        'project_task',
        'hr_expense',
        'helpdesk_ticket',
    }
    _PARTNER_NON_CONSUMING_TABLES = {
        'res_partner_res_partner_category_rel',
        'discuss_channel_member',
        'hr_auto_role_log',
    }
    _IGNORED_FK_PREFIXES = (
        'audit_', 'ir_logging', 'ir_cron', 'ir_ui_', 'ir_model', 'ir_act_',
        'ir_filters', 'ir_rule', 'web_', 'bus_',
    )
    _PLACEHOLDER_NAMES = (
        'test', 'temp', 'dummy', 'unknown', 'na', 'n/a', 'none', 'invalid', '-',
    )
    _EMAIL_REGEX = r'^[^@\s]+@[^@\s]+\.[^@\s]+$'

    @api.model
    def _att_covered_employee_ids(self):
        """Employees that hold at least one non-technical role."""
        m = self._group_rel_meta()
        self.env.cr.execute(
            f"""
            WITH RECURSIVE group_closure(root_gid, gid) AS (
                SELECT id, id FROM res_groups
                UNION
                SELECT gc.root_gid, i.{m['i_hid']}
                  FROM group_closure gc
                  JOIN {m['irel']} i ON i.{m['i_gid']} = gc.gid
            ),
            non_base_roots AS (
                SELECT DISTINCT gc.root_gid
                  FROM group_closure gc
                 WHERE NOT EXISTS (
                     SELECT 1 FROM ir_model_data imd
                      WHERE imd.model = 'res.groups'
                        AND imd.module = 'base'
                        AND imd.res_id = gc.gid
                 )
            )
            SELECT DISTINCT emp.id
              FROM hr_employee emp
              JOIN res_users u ON u.id = emp.user_id
              JOIN {m['rel']} r ON r.{m['c_uid']} = u.id
              JOIN non_base_roots nbr ON nbr.root_gid = r.{m['c_gid']}
             WHERE emp.active AND u.active AND NOT u.share
            """
        )
        return [row[0] for row in self.env.cr.fetchall()]

    @api.model
    def _att_no_role_ids(self):
        covered = self._att_covered_employee_ids()
        if covered:
            self.env.cr.execute(
                "SELECT id FROM hr_employee WHERE active = TRUE AND NOT (id = ANY(%s))",
                [covered],
            )
        else:
            self.env.cr.execute("SELECT id FROM hr_employee WHERE active = TRUE")
        return [r[0] for r in self.env.cr.fetchall()]

    @api.model
    def _att_offboarded_ids(self):
        """Archived employees whose active internal user still holds non-base or tracked roles."""
        m = self._group_rel_meta()
        self.env.cr.execute(
            f"""
            WITH RECURSIVE group_closure(root_gid, gid) AS (
                SELECT id, id FROM res_groups
                UNION
                SELECT gc.root_gid, i.{m['i_hid']}
                  FROM group_closure gc
                  JOIN {m['irel']} i ON i.{m['i_gid']} = gc.gid
            ),
            non_base_roots AS (
                SELECT DISTINCT gc.root_gid
                  FROM group_closure gc
                 WHERE NOT EXISTS (
                     SELECT 1 FROM ir_model_data imd
                      WHERE imd.model = 'res.groups'
                        AND imd.module = 'base'
                        AND imd.res_id = gc.gid
                 )
            )
            SELECT DISTINCT emp.id
              FROM hr_employee emp
              JOIN res_users u ON u.id = emp.user_id
             WHERE NOT emp.active
               AND u.active
               AND NOT u.share
               AND (
                   EXISTS (SELECT 1 FROM hr_auto_role_grant ag WHERE ag.user_id = u.id)
                   OR EXISTS (
                       SELECT 1 FROM {m['rel']} r
                       JOIN non_base_roots nbr ON nbr.root_gid = r.{m['c_gid']}
                      WHERE r.{m['c_uid']} = u.id
                   )
               )
            """
        )
        return [row[0] for row in self.env.cr.fetchall()]

    @api.model
    def _system_excluded_ids(self):
        """Return (excluded_user_ids, excluded_partner_ids) for Odoo built-in templates/bots/companies."""
        cr = self.env.cr
        cr.execute(
            """
            SELECT model, res_id
              FROM ir_model_data
             WHERE module = 'base'
               AND ((model = 'res.users' AND name IN ('user_root', 'public_user', 'default_user', 'template_portal_user_id'))
                 OR (model = 'res.partner' AND name IN ('partner_root', 'public_partner')))
            """
        )
        excl_uids = {1}
        excl_pids = set()
        for mdl, rid in cr.fetchall():
            if mdl == 'res.users' and rid:
                excl_uids.add(int(rid))
            elif mdl == 'res.partner' and rid:
                excl_pids.add(int(rid))
        if excl_uids:
            cr.execute("SELECT partner_id FROM res_users WHERE id = ANY(%s) AND partner_id IS NOT NULL", [list(excl_uids)])
            excl_pids.update(r[0] for r in cr.fetchall() if r[0])
        cr.execute("SELECT partner_id FROM res_company WHERE partner_id IS NOT NULL")
        excl_pids.update(r[0] for r in cr.fetchall() if r[0])
        return sorted(excl_uids), sorted(excl_pids)

    @api.model
    def _fk_references_to(self, target_table, exclude_tables=()):
        """Discover single-column consuming FKs in current schema referencing target_table(id)."""
        self.env.cr.execute(
            """
            SELECT DISTINCT cls.relname AS tbl, att.attname AS col
              FROM pg_constraint con
              JOIN pg_class target ON target.oid = con.confrelid
              JOIN pg_namespace tn ON tn.oid = target.relnamespace
              JOIN pg_class cls ON cls.oid = con.conrelid
              JOIN pg_namespace cn ON cn.oid = cls.relnamespace
              JOIN pg_attribute att
                ON att.attrelid = cls.oid
               AND att.attnum = ANY(con.conkey)
             WHERE con.contype = 'f'
               AND target.relname = %s
               AND tn.nspname = current_schema()
               AND cn.nspname = current_schema()
               AND cls.relkind = 'r'
               AND pg_relation_size(cls.oid) > 0
               AND array_length(con.conkey, 1) = 1
             ORDER BY cls.relname, att.attname
            """,
            (target_table,),
        )
        excl = set(exclude_tables or ())
        result = []
        for tbl, col in self.env.cr.fetchall():
            if tbl in excl or tbl.startswith(self._IGNORED_FK_PREFIXES):
                continue
            # Avoid scanning ~900+ unindexed create_uid/write_uid columns across all Odoo tables
            if target_table == 'res_users' and col in ('create_uid', 'write_uid') and tbl not in self._USER_AUDIT_CONSUMPTION_TABLES:
                continue
            result.append((tbl, col))
        return result

    @api.model
    def _consumed_ids_from_fks(self, target_table, candidate_ids, exclude_tables=()):
        """Return subset of candidate_ids actively referenced by FK columns."""
        self.env.flush_all()
        remaining = {int(i) for i in candidate_ids if i}
        if not remaining:
            return set()
        fks = self._fk_references_to(target_table, exclude_tables=exclude_tables)
        consumed = set()
        cr = self.env.cr

        # Check active Discuss channel engagement (ignoring auto-joined #general without read messages)
        if target_table == 'res_partner' and table_exists(cr, 'discuss_channel_member'):
            cr.execute(
                """
                SELECT DISTINCT partner_id
                  FROM discuss_channel_member
                 WHERE partner_id = ANY(%s)
                   AND seen_message_id IS NOT NULL
                """,
                [sorted(remaining)],
            )
            hit = {row[0] for row in cr.fetchall() if row[0] in remaining}
            consumed |= hit
            remaining -= hit
        if not fks or not remaining:
            return consumed

        priority = (
            'hr_employee', 'res_users', 'res_users_log', 'mail_message',
            'mail_followers', 'mail_activity', 'mail_notification',
            'sale_order', 'purchase_order', 'account_move',
            'account_payment', 'stock_picking', 'crm_lead',
            'ir_attachment', 'res_partner_bank',
        )
        prio_rank = {name: idx for idx, name in enumerate(priority)}
        fks.sort(key=lambda pair: (prio_rank.get(pair[0], len(priority)), pair[0], pair[1]))

        batch_size = 25
        for start in range(0, len(fks), batch_size):
            if not remaining:
                break
            batch = fks[start:start + batch_size]
            rem_list = sorted(remaining)
            unions = []
            params = []
            for tbl, col in batch:
                if tbl == target_table:
                    unions.append(
                        f'SELECT DISTINCT "{col}" AS ref_id FROM "{tbl}" '
                        f'WHERE "{col}" = ANY(%s) AND id <> "{col}"'
                    )
                else:
                    unions.append(
                        f'SELECT DISTINCT "{col}" AS ref_id FROM "{tbl}" '
                        f'WHERE "{col}" = ANY(%s)'
                    )
                params.append(rem_list)
            cr.execute(" UNION ".join(unions), params)
            found = {row[0] for row in cr.fetchall() if row[0] in remaining}
            consumed |= found
            remaining -= found
        return consumed

    @api.model
    def _att_invalid_user_ids(self):
        """Detect invalid/stale res.users (bad/missing email, blank/placeholder login/name, or >90d stale)."""
        self.env.flush_all()
        excl_uids, _excl_pids = self._system_excluded_ids()
        self.env.cr.execute(
            f"""
            WITH last_login AS (
                SELECT create_uid AS uid, MAX(create_date) AS last_dt
                  FROM res_users_log
                 GROUP BY create_uid
            )
            SELECT u.id
              FROM res_users u
              LEFT JOIN res_partner p ON p.id = u.partner_id
              LEFT JOIN last_login ll ON ll.uid = u.id
             WHERE NOT (u.id = ANY(%s))
               AND (
                   p.id IS NULL
                   OR BTRIM(COALESCE(p.name, '')) = ''
                   OR BTRIM(COALESCE(u.login, '')) = ''
                   OR LOWER(BTRIM(u.login)) = ANY(%s)
                   OR (
                       p.email IS NOT NULL
                       AND BTRIM(p.email) <> ''
                       AND BTRIM(p.email) !~* %s
                   )
                   OR (
                       u.id <> 2
                       AND COALESCE(NULLIF(BTRIM(p.email), ''), '') !~* %s
                       AND BTRIM(COALESCE(u.login, '')) !~* %s
                   )
                   OR (
                       u.active = TRUE
                       AND COALESCE(u.share, FALSE) = FALSE
                       AND u.id <> 2
                       AND COALESCE(ll.last_dt, u.create_date) < (NOW() - INTERVAL '90 days')
                   )
               )
             ORDER BY u.id
            """,
            [
                excl_uids,
                list(self._PLACEHOLDER_NAMES),
                self._EMAIL_REGEX,
                self._EMAIL_REGEX,
                self._EMAIL_REGEX,
            ],
        )
        return [r[0] for r in self.env.cr.fetchall()]

    @api.model
    def _att_dup_unconsumed_user_ids(self):
        """Detect duplicate res.users (by email, phone, or normalized name) with no active consumption."""
        self.env.flush_all()
        excl_uids, _excl_pids = self._system_excluded_ids()
        has_mobile = column_exists(self.env.cr, 'res_partner', 'mobile')
        phone_expr = (
            "COALESCE(NULLIF(p.phone, ''), p.mobile, '')"
            if has_mobile else "COALESCE(p.phone, '')"
        )
        self.env.cr.execute(
            f"""
            WITH base_users AS (
                SELECT u.id AS uid,
                       u.partner_id AS pid,
                       NULLIF(LOWER(BTRIM(COALESCE(
                           NULLIF(BTRIM(p.email), ''),
                           CASE WHEN u.login LIKE '%%@%%' THEN BTRIM(u.login) ELSE '' END
                       ))), '') AS norm_email,
                       CASE
                           WHEN LENGTH(regexp_replace({phone_expr}, '\\D', '', 'g')) >= 7
                           THEN regexp_replace({phone_expr}, '\\D', '', 'g')
                           ELSE NULL
                       END AS norm_phone,
                       NULLIF(LOWER(regexp_replace(BTRIM(COALESCE(p.name, '')), '\\s+', ' ', 'g')), '') AS norm_name
                  FROM res_users u
                  LEFT JOIN res_partner p ON p.id = u.partner_id
                 WHERE NOT (u.id = ANY(%s))
            ),
            dup_email AS (
                SELECT norm_email FROM base_users WHERE norm_email IS NOT NULL GROUP BY norm_email HAVING COUNT(*) > 1
            ),
            dup_phone AS (
                SELECT norm_phone FROM base_users WHERE norm_phone IS NOT NULL GROUP BY norm_phone HAVING COUNT(*) > 1
            ),
            dup_name AS (
                SELECT norm_name FROM base_users WHERE norm_name IS NOT NULL GROUP BY norm_name HAVING COUNT(*) > 1
            )
            SELECT bu.uid, bu.pid
              FROM base_users bu
             WHERE bu.norm_email IN (SELECT norm_email FROM dup_email)
                OR bu.norm_phone IN (SELECT norm_phone FROM dup_phone)
                OR bu.norm_name IN (SELECT norm_name FROM dup_name)
             ORDER BY bu.uid
            """,
            [excl_uids],
        )
        candidates = self.env.cr.fetchall()
        if not candidates:
            return []
        cand_uids = [r[0] for r in candidates]
        consumed_uids = self._consumed_ids_from_fks(
            'res_users', cand_uids, exclude_tables=self._USER_NON_CONSUMING_TABLES,
        )
        # Also mark a user consumed if its partner is actively consumed elsewhere
        rem_partners = {r[1]: r[0] for r in candidates if r[0] not in consumed_uids and r[1]}
        if rem_partners:
            p_consumed = self._consumed_ids_from_fks(
                'res_partner',
                list(rem_partners.keys()),
                exclude_tables=self._PARTNER_NON_CONSUMING_TABLES | {'res_users'},
            )
            consumed_uids |= {rem_partners[pid] for pid in p_consumed if pid in rem_partners}
        return [uid for uid in cand_uids if uid not in consumed_uids]

    @api.model
    def _att_invalid_partner_ids(self):
        """Detect invalid/stale res.partner records (blank/placeholder name, malformed email/phone, archived)."""
        self.env.flush_all()
        _excl_uids, excl_pids = self._system_excluded_ids()
        self.env.cr.execute(
            """
            SELECT p.id
              FROM res_partner p
             WHERE NOT (p.id = ANY(%s))
               AND (
                   BTRIM(COALESCE(p.name, '')) = ''
                   OR LOWER(BTRIM(p.name)) = ANY(%s)
                   OR (
                       p.email IS NOT NULL
                       AND BTRIM(p.email) <> ''
                       AND BTRIM(p.email) !~* %s
                   )
                   OR (
                       p.phone IS NOT NULL
                       AND BTRIM(p.phone) <> ''
                       AND LENGTH(regexp_replace(p.phone, '\\D', '', 'g')) < 5
                   )
                   OR p.active = FALSE
               )
             ORDER BY p.id
            """,
            [excl_pids or [0], list(self._PLACEHOLDER_NAMES), self._EMAIL_REGEX],
        )
        return [r[0] for r in self.env.cr.fetchall()]

    @api.model
    def _att_dup_unconsumed_partner_ids(self):
        """Detect duplicate res.partner records (by email, phone, or normalized name) with no references."""
        self.env.flush_all()
        _excl_uids, excl_pids = self._system_excluded_ids()
        has_mobile = column_exists(self.env.cr, 'res_partner', 'mobile')
        phone_expr = (
            "COALESCE(NULLIF(p.phone, ''), p.mobile, '')"
            if has_mobile else "COALESCE(p.phone, '')"
        )
        self.env.cr.execute(
            f"""
            WITH base_partners AS (
                SELECT p.id AS pid,
                       NULLIF(LOWER(BTRIM(COALESCE(p.email, ''))), '') AS norm_email,
                       CASE
                           WHEN LENGTH(regexp_replace({phone_expr}, '\\D', '', 'g')) >= 7
                           THEN regexp_replace({phone_expr}, '\\D', '', 'g')
                           ELSE NULL
                       END AS norm_phone,
                       NULLIF(LOWER(regexp_replace(BTRIM(COALESCE(p.name, '')), '\\s+', ' ', 'g')), '') AS norm_name
                  FROM res_partner p
                 WHERE NOT (p.id = ANY(%s))
            ),
            dup_email AS (
                SELECT norm_email FROM base_partners WHERE norm_email IS NOT NULL GROUP BY norm_email HAVING COUNT(*) > 1
            ),
            dup_phone AS (
                SELECT norm_phone FROM base_partners WHERE norm_phone IS NOT NULL GROUP BY norm_phone HAVING COUNT(*) > 1
            ),
            dup_name AS (
                SELECT norm_name FROM base_partners WHERE norm_name IS NOT NULL GROUP BY norm_name HAVING COUNT(*) > 1
            )
            SELECT bp.pid
              FROM base_partners bp
             WHERE bp.norm_email IN (SELECT norm_email FROM dup_email)
                OR bp.norm_phone IN (SELECT norm_phone FROM dup_phone)
                OR bp.norm_name IN (SELECT norm_name FROM dup_name)
             ORDER BY bp.pid
            """,
            [excl_pids or [0]],
        )
        cand_pids = [r[0] for r in self.env.cr.fetchall()]
        if not cand_pids:
            return []
        consumed_pids = self._consumed_ids_from_fks(
            'res_partner', cand_pids, exclude_tables=self._PARTNER_NON_CONSUMING_TABLES,
        )
        return [pid for pid in cand_pids if pid not in consumed_pids]

    @api.model
    def _att_disabled_emp_active_user_domain(self):
        return [
            ('active', '=', False),
            ('user_id', '!=', False),
            ('user_id.active', '=', True),
            ('user_id.share', '=', False),
        ]

    @api.model
    def _att_active_emp_disabled_user_domain(self):
        return [
            ('active', '=', True),
            ('user_id', '!=', False),
            ('user_id.active', '=', False),
        ]

    @api.model
    def _att_missing_details_domain(self):
        """Active employees with a user missing Department, Job, Work Email, or OU."""
        Emp = self.env['hr.employee']
        missing_clauses = [
            ('department_id', '=', False),
            ('job_id', '=', False),
            ('work_email', 'in', (False, '')),
        ]
        if 'default_operating_unit_id' in Emp._fields:
            missing_clauses.append(('default_operating_unit_id', '=', False))
        elif 'operating_unit_id' in Emp._fields:
            missing_clauses.append(('operating_unit_id', '=', False))
        # Build OR across missing clauses: ['|', '|', ..., c1, c2, ...]
        or_domain = ['|'] * (len(missing_clauses) - 1) + missing_clauses
        return [('active', '=', True), ('user_id', '!=', False)] + or_domain

    @api.model
    def _att_admin_ids(self):
        admin_group = self.env.ref('base.group_system', raise_if_not_found=False)
        if not admin_group:
            return []
        m = self._group_rel_meta()
        self.env.cr.execute(
            f"""
            WITH RECURSIVE rev_closure(root_gid, gid) AS (
                SELECT id, id FROM res_groups WHERE id = %s
                UNION
                SELECT i.{m['i_gid']}, rc.gid
                  FROM rev_closure rc
                  JOIN {m['irel']} i ON i.{m['i_hid']} = rc.root_gid
            )
            SELECT DISTINCT u.id
              FROM res_users u
              JOIN {m['rel']} r ON r.{m['c_uid']} = u.id
              JOIN rev_closure rc ON rc.root_gid = r.{m['c_gid']}
             WHERE u.active = TRUE AND COALESCE(u.share, FALSE) = FALSE
             ORDER BY u.id
            """,
            (admin_group.id,),
        )
        return [row[0] for row in self.env.cr.fetchall()]

    @api.model
    def _dash_period_param_key(self):
        return 'role_management.dash_period.%s' % (self.env.uid or 0)

    @api.model
    def _format_period_label(self, d_from, d_to, preset_key):
        labels = {
            'today': _('Today'),
            '7d': _('Last 7 Days'),
            'month': _('This Month'),
            '30d': _('Last 30 Days'),
            '90d': _('Last 90 Days'),
            'all': _('All Time'),
        }
        if preset_key in labels:
            return labels[preset_key]
        if d_from == d_to:
            return d_from.strftime('%d %b %Y')
        return '%s – %s' % (d_from.strftime('%d %b'), d_to.strftime('%d %b %Y'))

    @api.model
    def _get_period_bounds(self):
        """Return (date_from, date_to, preset_key, label) for the current user."""
        today = fields.Date.context_today(self)
        default_from = today - timedelta(days=6)
        raw = self.env['ir.config_parameter'].sudo().get_param(self._dash_period_param_key(), '')
        if raw:
            parts = raw.split('|')
            if len(parts) >= 3:
                try:
                    d_from = fields.Date.to_date(parts[0])
                    d_to = fields.Date.to_date(parts[1])
                    key = parts[2]
                    if key == 'all':
                        all_start = fields.Date.to_date('2000-01-01')
                        return all_start, today, 'all', self._format_period_label(all_start, today, 'all')
                    if key == 'month':
                        m_start = today.replace(day=1)
                        return m_start, today, 'month', self._format_period_label(m_start, today, 'month')
                    if d_from and d_to and d_from <= d_to:
                        return d_from, d_to, key, self._format_period_label(d_from, d_to, key)
                except Exception:
                    pass
        return default_from, today, '7d', self._format_period_label(default_from, today, '7d')

    @api.model
    def _get_period_utc_window(self):
        """Return (d_from, d_to, dt_from_utc_naive, dt_to_excl_utc_naive, label)."""
        d_from, d_to, _key, label = self._get_period_bounds()
        tz_name = self.env.user.tz or 'UTC'
        try:
            tz = pytz.timezone(tz_name)
        except Exception:
            tz = pytz.UTC
        local_start = tz.localize(datetime.combine(d_from, datetime.min.time()))
        local_end_excl = tz.localize(datetime.combine(d_to + timedelta(days=1), datetime.min.time()))
        return (
            d_from,
            d_to,
            local_start.astimezone(pytz.UTC).replace(tzinfo=None),
            local_end_excl.astimezone(pytz.UTC).replace(tzinfo=None),
            label,
        )

    @api.model
    def _set_period_bounds(self, date_from, date_to, preset_key='custom'):
        val = '%s|%s|%s' % (
            fields.Date.to_string(date_from),
            fields.Date.to_string(date_to),
            preset_key,
        )
        self.env['ir.config_parameter'].sudo().set_param(self._dash_period_param_key(), val)

    def _set_preset_period(self, days_back, key):
        today = fields.Date.context_today(self)
        self._set_period_bounds(today - timedelta(days=days_back), today, key)
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_set_period_today(self):
        return self._set_preset_period(0, 'today')

    def action_set_period_7d(self):
        return self._set_preset_period(6, '7d')

    def action_set_period_month(self):
        today = fields.Date.context_today(self)
        self._set_period_bounds(today.replace(day=1), today, 'month')
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_set_period_30d(self):
        return self._set_preset_period(29, '30d')

    def action_set_period_90d(self):
        return self._set_preset_period(89, '90d')

    def action_set_period_all(self):
        today = fields.Date.context_today(self)
        self._set_period_bounds(fields.Date.to_date('2000-01-01'), today, 'all')
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_open_date_filter_wizard(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Filter Summary by Date'),
            'res_model': 'hr.role.dashboard.date.wizard',
            'view_mode': 'form',
            'target': 'new',
        }

    @api.model
    def _channel_domains_7d(self):
        _df, _dt, dt_from, dt_to_excl, _label = self._get_period_utc_window()
        base = [
            ('action', 'in', ('granted', 'revoked')),
            ('create_date', '>=', dt_from),
            ('create_date', '<', dt_to_excl),
        ]
        return {
            'rule': base + [('rule_id', '!=', False)],
            'manual': base + [('rule_id', '=', False), ('source', '=', 'manual')],
            'temporary': base + [('source', '=', 'temporary')],
            'settings': base + [('source', '=', 'settings')],
        }

    # ------------------------------------------------------------------
    # Compute (only the KPI record needs the numbers)
    # ------------------------------------------------------------------
    @api.depends('category', 'module_name')
    def _compute_activity_cards(self):
        act_recs = self.filtered(lambda r: r.category == 'activity')
        for rec in self - act_recs:
            rec.act_card_total = 0
            rec.act_card_granted = 0
            rec.act_card_revoked = 0
            rec.act_card_users = 0
            rec.act_card_period = ''
        if not act_recs:
            return

        _df, _dt, dt_from, dt_to_excl, label = self._get_period_utc_window()
        self.env.cr.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE origin_type = 'rule' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE origin_type = 'rule' AND action = 'granted'),
                COUNT(*) FILTER (WHERE origin_type = 'rule' AND action = 'revoked'),
                COUNT(DISTINCT user_id) FILTER (WHERE origin_type = 'rule' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE origin_type = 'manual_wizard' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE origin_type = 'manual_wizard' AND action = 'granted'),
                COUNT(*) FILTER (WHERE origin_type = 'manual_wizard' AND action = 'revoked'),
                COUNT(DISTINCT user_id) FILTER (WHERE origin_type = 'manual_wizard' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE origin_type = 'temporary' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE origin_type = 'temporary' AND action = 'granted'),
                COUNT(*) FILTER (WHERE origin_type = 'temporary' AND action = 'revoked'),
                COUNT(DISTINCT user_id) FILTER (WHERE origin_type = 'temporary' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE origin_type = 'settings' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE origin_type = 'settings' AND action = 'granted'),
                COUNT(*) FILTER (WHERE origin_type = 'settings' AND action = 'revoked'),
                COUNT(DISTINCT user_id) FILTER (WHERE origin_type = 'settings' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE group_name = 'User Account Login Access' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE group_name = 'User Account Login Access' AND action = 'granted'),
                COUNT(*) FILTER (WHERE group_name = 'User Account Login Access' AND action = 'revoked'),
                COUNT(DISTINCT user_id) FILTER (WHERE group_name = 'User Account Login Access' AND action IN ('granted', 'revoked')),
                COUNT(*) FILTER (WHERE action IN ('dry_granted', 'dry_revoked')),
                COUNT(*) FILTER (WHERE action = 'dry_granted'),
                COUNT(*) FILTER (WHERE action = 'dry_revoked'),
                COUNT(DISTINCT user_id) FILTER (WHERE action IN ('dry_granted', 'dry_revoked'))
              FROM hr_auto_role_log
             WHERE create_date >= %s AND create_date < %s
            """,
            (dt_from, dt_to_excl),
        )
        r = self.env.cr.fetchone() or (0,) * 24
        buckets = {
            'rule': r[0:4],
            'manual_wizard': r[4:8],
            'temporary': r[8:12],
            'settings': r[12:16],
            'user_status': r[16:20],
            'dry_run': r[20:24],
        }
        for rec in act_recs:
            tot, gr, rv, us = buckets.get(rec.module_name, (0, 0, 0, 0))
            rec.act_card_total = tot
            rec.act_card_granted = gr
            rec.act_card_revoked = rv
            rec.act_card_users = us
            rec.act_card_period = label

    @api.depends('category')
    def _compute_attention(self):
        kpi = self.filtered(lambda r: r.category == 'kpi')
        zero_fields = (
            'att_period_changes_count',
            'att_rule_changes_7d', 'att_manual_changes_7d',
            'att_temp_changes_period', 'att_settings_changes_7d',
            'att_no_role_count', 'att_offboarded_count',
            'att_disabled_emp_active_user_count', 'att_active_emp_disabled_user_count',
            'att_missing_details_count', 'att_admin_count',
            'att_active_temp_count', 'att_expiring_temp_count',
            'att_user_no_employee_count', 'att_employee_no_user_count',
            'att_invalid_user_count', 'att_dup_unconsumed_user_count',
            'att_invalid_partner_count', 'att_dup_unconsumed_partner_count',
            'att_total',
        )
        for rec in self - kpi:
            rec.att_period_key = ''
            rec.att_period_label = ''
            for fname in zero_fields:
                rec[fname] = 0
        if not kpi:
            return

        Emp = self.env['hr.employee'].sudo()
        _df, _dt, period_key, period_label = self._get_period_bounds()
        _df2, _dt2, dt_from, dt_to_excl, _lbl = self._get_period_utc_window()
        self.env.cr.execute(
            """
            SELECT
                COUNT(*),
                COUNT(*) FILTER (WHERE rule_id IS NOT NULL),
                COUNT(*) FILTER (WHERE rule_id IS NULL AND source = 'manual'),
                COUNT(*) FILTER (WHERE source = 'temporary'),
                COUNT(*) FILTER (WHERE source = 'settings')
              FROM hr_auto_role_log
             WHERE action IN ('granted', 'revoked')
               AND create_date >= %s
               AND create_date < %s
            """,
            (dt_from, dt_to_excl),
        )
        total_period, rule_cnt, manual_cnt, temp_cnt, settings_cnt = self.env.cr.fetchone() or (0, 0, 0, 0, 0)

        no_role = len(self._att_no_role_ids())
        offboarded = len(self._att_offboarded_ids())
        self.env.cr.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE NOT emp.active AND u.id IS NOT NULL AND u.active AND NOT u.share),
                COUNT(*) FILTER (WHERE emp.active AND u.id IS NOT NULL AND NOT u.active),
                COUNT(*) FILTER (WHERE emp.active AND emp.user_id IS NULL)
              FROM hr_employee emp
              LEFT JOIN res_users u ON u.id = emp.user_id
            """
        )
        disabled_emp_active_user, active_emp_disabled_user, emp_no_user = self.env.cr.fetchone() or (0, 0, 0)
        missing_details = Emp.search_count(self._att_missing_details_domain())
        admins = len(self._att_admin_ids())
        self.env.cr.execute(
            """
            SELECT COUNT(*)
              FROM res_users u
             WHERE u.active = TRUE
               AND u.share = FALSE
               AND NOT EXISTS (SELECT 1 FROM hr_employee e WHERE e.user_id = u.id)
            """
        )
        user_no_emp = self.env.cr.fetchone()[0] or 0
        now_dt = fields.Datetime.now()
        soon_dt = now_dt + timedelta(hours=24)
        self.env.cr.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE state = 'active'),
                COUNT(*) FILTER (WHERE state = 'active' AND date_end <= %s)
              FROM hr_auto_role_temporary
            """,
            (soon_dt,),
        )
        active_temp, expiring_temp = self.env.cr.fetchone() or (0, 0)
        invalid_users = len(self._att_invalid_user_ids())
        dup_users = len(self._att_dup_unconsumed_user_ids())
        invalid_partners = len(self._att_invalid_partner_ids())
        dup_partners = len(self._att_dup_unconsumed_partner_ids())
        total = (
            no_role + offboarded + disabled_emp_active_user
            + active_emp_disabled_user + missing_details
            + user_no_emp + emp_no_user + expiring_temp
            + invalid_users + dup_users + invalid_partners + dup_partners
        )

        for rec in kpi:
            rec.att_period_key = period_key
            rec.att_period_label = period_label
            rec.att_period_changes_count = total_period
            rec.att_rule_changes_7d = rule_cnt
            rec.att_manual_changes_7d = manual_cnt
            rec.att_temp_changes_period = temp_cnt
            rec.att_settings_changes_7d = settings_cnt
            rec.att_no_role_count = no_role
            rec.att_offboarded_count = offboarded
            rec.att_disabled_emp_active_user_count = disabled_emp_active_user
            rec.att_active_emp_disabled_user_count = active_emp_disabled_user
            rec.att_missing_details_count = missing_details
            rec.att_admin_count = admins
            rec.att_active_temp_count = active_temp
            rec.att_expiring_temp_count = expiring_temp
            rec.att_user_no_employee_count = user_no_emp
            rec.att_employee_no_user_count = emp_no_user
            rec.att_invalid_user_count = invalid_users
            rec.att_dup_unconsumed_user_count = dup_users
            rec.att_invalid_partner_count = invalid_partners
            rec.att_dup_unconsumed_partner_count = dup_partners
            rec.att_total = total

    # ------------------------------------------------------------------
    # Click-through actions
    # ------------------------------------------------------------------
    def action_open_rule_changes(self):
        _df, _dt, _f, _t, label = self._get_period_utc_window()
        return self._open_model(
            'Rule Role Changes (%s)' % label, 'hr.auto.role.log',
            self._channel_domains_7d()['rule'])

    def action_open_manual_changes(self):
        _df, _dt, _f, _t, label = self._get_period_utc_window()
        return self._open_model(
            'Manual Role Changes (%s)' % label, 'hr.auto.role.log',
            self._channel_domains_7d()['manual'])

    def action_open_temp_changes(self):
        _df, _dt, _f, _t, label = self._get_period_utc_window()
        return self._open_model(
            'Temporary Role Changes (%s)' % label, 'hr.auto.role.log',
            self._channel_domains_7d()['temporary'])

    def action_open_settings_changes(self):
        _df, _dt, _f, _t, label = self._get_period_utc_window()
        return self._open_model(
            'Settings / External Role Changes (%s)' % label, 'hr.auto.role.log',
            self._channel_domains_7d()['settings'])

    def action_open_att_no_role(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Employees without a role',
            'res_model': 'hr.employee',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._att_no_role_ids())],
        }

    def action_open_att_offboarded(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Archived employees that still hold roles',
            'res_model': 'hr.employee',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._att_offboarded_ids())],
            'context': {'active_test': False},
        }

    def action_open_att_disabled_emp_active_user(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Archived employees with active user',
            'res_model': 'hr.employee',
            'view_mode': 'list,form',
            'domain': self._att_disabled_emp_active_user_domain(),
            'context': {'active_test': False},
        }

    def action_open_att_active_emp_disabled_user(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Active employees with disabled user',
            'res_model': 'hr.employee',
            'view_mode': 'list,form',
            'domain': self._att_active_emp_disabled_user_domain(),
            'context': {'active_test': False},
        }

    def action_open_att_missing_details(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Employees missing Department, Job, Email or OU',
            'res_model': 'hr.employee',
            'view_mode': 'list,form',
            'domain': self._att_missing_details_domain(),
        }

    def action_open_att_admins(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Administrators',
            'res_model': 'res.users',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._att_admin_ids())],
        }

    def action_open_active_temp_roles(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Active Temporary Roles',
            'res_model': 'hr.auto.role.temporary',
            'view_mode': 'list,form',
            'domain': [('state', '=', 'active')],
        }

    def action_open_expiring_temp_roles(self):
        soon_dt = fields.Datetime.now() + timedelta(hours=24)
        return {
            'type': 'ir.actions.act_window',
            'name': 'Temporary Roles Expiring Soon',
            'res_model': 'hr.auto.role.temporary',
            'view_mode': 'list,form',
            'domain': [('state', '=', 'active'), ('date_end', '<=', soon_dt)],
        }

    def action_open_offboard_wizard(self):
        self.env['hr.auto.role.rule']._ensure_role_admin()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Offboarding Access Cleanup',
            'res_model': 'hr.role.offboard.wizard',
            'view_mode': 'form',
            'target': 'new',
        }

    def action_open_user_status_wizard(self):
        self.env['hr.auto.role.rule']._ensure_role_admin()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Enable / Disable Employee Users',
            'res_model': 'hr.role.user.status.wizard',
            'view_mode': 'form',
            'target': 'new',
        }

    def _open_dashboard_scope(self, title, category_code):
        action = self.env['ir.actions.actions']._for_xml_id(
            'role_management.action_role_overview_dashboard')
        action['name'] = title
        action['domain'] = [('category', '=', category_code)]
        action['context'] = {'search_default_overview': 0}
        return action

    def action_view_modules_scope(self):
        return self._open_dashboard_scope(_('Application Access Breakdown'), 'module')

    def action_view_departments_scope(self):
        return self._open_dashboard_scope(_('Department Access Breakdown'), 'dept')

    def action_view_ous_scope(self):
        return self._open_dashboard_scope(_('Operating Unit Access Breakdown'), 'ou')

    def action_open_att_user_no_employee(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Users without an employee',
            'res_model': 'res.users',
            'view_mode': 'list,form',
            'domain': [('share', '=', False), ('employee_ids', '=', False)],
        }

    def action_open_att_employee_no_user(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Employees without a user',
            'res_model': 'hr.employee',
            'view_mode': 'list,form',
            'domain': [('user_id', '=', False)],
        }

    def action_open_att_invalid_users(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Invalid / Stale User Accounts',
            'res_model': 'res.users',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._att_invalid_user_ids())],
            'context': {'active_test': False},
        }

    def action_open_att_dup_unconsumed_users(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Duplicate Unconsumed Users',
            'res_model': 'res.users',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._att_dup_unconsumed_user_ids())],
            'context': {'active_test': False},
        }

    def action_open_att_invalid_partners(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Invalid / Stale Contacts',
            'res_model': 'res.partner',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._att_invalid_partner_ids())],
            'context': {'active_test': False},
        }

    def action_open_att_dup_unconsumed_partners(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Duplicate Unconsumed Contacts',
            'res_model': 'res.partner',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._att_dup_unconsumed_partner_ids())],
            'context': {'active_test': False},
        }

    # ------------------------------------------------------------------
    # Recent activity feed (from hr.auto.role.log)
    # ------------------------------------------------------------------
    @api.depends('category')
    def _compute_activity_feed(self):
        kpi = self.filtered(lambda r: r.category == 'kpi')
        for rec in self - kpi:
            rec.att_activity_feed = []
        if not kpi:
            return
        _df, _dt, dt_from, dt_to_excl, _lbl = self._get_period_utc_window()
        Log = self.env['hr.auto.role.log'].sudo()
        origin_sel = dict(Log._fields['origin_type'].selection)
        self.env.cr.execute(
            """
            SELECT l.action,
                   l.group_name,
                   l.new_role,
                   l.old_role,
                   l.employee_name,
                   l.user_login,
                   l.actor_name,
                   l.source,
                   l.rule_id,
                   l.origin_type,
                   COALESCE(r.name, l.rule_name) AS rec_rule_name,
                   COALESCE(l.change_date, l.create_date) AS dt
              FROM hr_auto_role_log l
              LEFT JOIN hr_auto_role_rule r ON r.id = l.rule_id
             WHERE l.create_date >= %s AND l.create_date < %s
             ORDER BY l.id DESC
             LIMIT %s
            """,
            (dt_from, dt_to_excl, self._ACTIVITY_LIMIT),
        )
        action_labels = {
            'granted': ('Granted', 'fa-plus-circle'),
            'revoked': ('Revoked', 'fa-minus-circle'),
            'dry_granted': ('Dry run grant', 'fa-eye'),
            'dry_revoked': ('Dry run revoke', 'fa-eye'),
        }
        feed = []
        for (act, grp_name, new_r, old_r, emp_name, u_login, actor_name,
             source, rule_id, origin_type, rec_rule_name, dt) in self.env.cr.fetchall():
            verb, icon = action_labels.get(act, ('Updated', 'fa-pencil'))
            role = grp_name or new_r or old_r or 'Role'
            target = emp_name or u_login or 'User'
            actor = actor_name or 'System'
            channel = (
                'Settings' if source == 'settings'
                else ('Manual' if (source == 'manual' and not rule_id) else 'Rule')
            )
            origin_label = origin_sel.get(origin_type, 'Role Management')
            when = fields.Datetime.context_timestamp(self, dt).strftime('%d %b %H:%M') if dt else ''
            feed.append({
                'who': actor,
                'target': target,
                'channel': channel,
                'what': '%s: %s (%s)' % (verb, role, target),
                'record': rec_rule_name or origin_label,
                'when': when,
                'icon': icon,
            })
        for rec in kpi:
            rec.att_activity_feed = feed

    @api.model
    def _activity_item(self, log):
        action_labels = {
            'granted': ('Granted', 'fa-plus-circle'),
            'revoked': ('Revoked', 'fa-minus-circle'),
            'dry_granted': ('Dry run grant', 'fa-eye'),
            'dry_revoked': ('Dry run revoke', 'fa-eye'),
        }
        verb, icon = action_labels.get(log.action, ('Updated', 'fa-pencil'))
        role = log.group_name or log.new_role or log.old_role or 'Role'
        target = log.employee_name or log.user_login or 'User'
        actor = log.actor_name or 'System'
        channel = (
            'Settings' if log.source == 'settings'
            else ('Manual' if (log.source == 'manual' and not log.rule_id) else 'Rule')
        )
        origin_label = dict(log._fields['origin_type'].selection).get(log.origin_type, 'Role Management')
        dt = log.change_date or log.create_date
        when = fields.Datetime.context_timestamp(self, dt).strftime('%d %b %H:%M') if dt else ''
        return {
            'who': actor,
            'target': target,
            'channel': channel,
            'what': '%s: %s (%s)' % (verb, role, target),
            'record': log.rule_id.name or origin_label,
            'when': when,
            'icon': icon,
        }

    def action_open_activity_log(self):
        _df, _dt, dt_from, dt_to_excl, label = self._get_period_utc_window()
        action = self.env['ir.actions.actions']._for_xml_id(
            'role_management.action_auto_role_log')
        action['name'] = 'Role Activity Logs (%s)' % label
        action['domain'] = [('create_date', '>=', dt_from), ('create_date', '<', dt_to_excl)]
        return action

    # ------------------------------------------------------------------
    # Insights: trend chart, top roles, unused roles
    # ------------------------------------------------------------------
    @api.model
    def _trend_data(self):
        """Real role grants/revocations per day across the selected date filter."""
        start, today, dt_from, dt_to_excl, _lbl = self._get_period_utc_window()
        days = max(1, (today - start).days + 1)
        if days > 90:
            start = today - timedelta(days=89)
            days = 90
            tz_name = self.env.user.tz or 'UTC'
            try:
                tz = pytz.timezone(tz_name)
            except Exception:
                tz = pytz.UTC
            dt_from = tz.localize(datetime.combine(start, datetime.min.time())).astimezone(pytz.UTC).replace(tzinfo=None)
        counts = {}
        domain = [
            ('action', 'in', ('granted', 'revoked')),
            ('create_date', '>=', dt_from),
            ('create_date', '<', dt_to_excl),
        ]
        rows = self.env['hr.auto.role.log'].sudo()._read_group(
            domain, groupby=['create_date:day'], aggregates=['__count'])
        for day, cnt in rows:
            key = day.date() if isinstance(day, datetime) else day
            counts[key] = cnt
        series = [counts.get(start + timedelta(days=i), 0) for i in range(days)]
        peak = max(series) or 1
        if days == 1:
            pts = ['0.0,%.1f' % (76 - (series[0] / peak) * 70), '300.0,%.1f' % (76 - (series[0] / peak) * 70)]
        else:
            step = 300.0 / (days - 1)
            pts = ['%.1f,%.1f' % (i * step, 76 - (v / peak) * 70)
                   for i, v in enumerate(series)]
        line = ' '.join(pts)
        half = days // 2
        last = sum(series[half:]) if half else sum(series)
        prev = sum(series[:half]) if half else 0
        peak_day = start + timedelta(days=series.index(max(series)))
        return {
            'line': line,
            'area': '0,80 %s 300,80' % line,
            'total': sum(series),
            'last': last,
            'delta': last - prev,
            'peak': max(series),
            'peak_day': peak_day.strftime('%d %b') if max(series) else '',
            'start': start.strftime('%d %b'),
            'end': today.strftime('%d %b'),
            'days': days,
            'half': half,
        }

    @api.model
    def _top_roles_data(self):
        m = self._group_rel_meta()
        self.env.cr.execute(
            f"""
            WITH RECURSIVE group_closure(root_gid, gid) AS (
                SELECT id, id FROM res_groups
                UNION
                SELECT gc.root_gid, i.{m['i_hid']}
                  FROM group_closure gc
                  JOIN {m['irel']} i ON i.{m['i_gid']} = gc.gid
            ),
            active_emp_users AS (
                SELECT DISTINCT emp.id AS emp_id, u.id AS uid
                  FROM hr_employee emp
                  JOIN res_users u ON u.id = emp.user_id
                 WHERE emp.active AND u.active AND NOT u.share
            ),
            non_base_groups AS (
                SELECT g.id
                  FROM res_groups g
                 WHERE NOT EXISTS (
                     SELECT 1 FROM ir_model_data imd
                      WHERE imd.model = 'res.groups'
                        AND imd.module = 'base'
                        AND imd.res_id = g.id
                 )
            )
            SELECT gc.gid, COUNT(DISTINCT a.emp_id) AS emp_cnt
              FROM active_emp_users a
              JOIN {m['rel']} r ON r.{m['c_uid']} = a.uid
              JOIN group_closure gc ON gc.root_gid = r.{m['c_gid']}
              JOIN non_base_groups nbg ON nbg.id = gc.gid
             GROUP BY gc.gid
             ORDER BY emp_cnt DESC, gc.gid
             LIMIT %s
            """,
            (self._TOP_ROLES_LIMIT,),
        )
        raw_rows = self.env.cr.fetchall()
        if not raw_rows:
            return []
        grp_map = {
            g.id: g
            for g in self.env['res.groups'].sudo().browse([r[0] for r in raw_rows])
        }
        rows = [(grp_map[gid], cnt) for gid, cnt in raw_rows if gid in grp_map]
        top = rows[0][1] if rows else 1
        return [{
            'name': g.full_name or g.name,
            'count': c,
            'pct': round(100.0 * c / (top or 1)),
        } for g, c in rows]

    @api.model
    def _unused_role_group_ids(self):
        """IDs of role groups (from the modules in use) nobody holds."""
        m = self._group_rel_meta()
        self.env.cr.execute(
            f"""
            WITH RECURSIVE group_closure(root_gid, gid) AS (
                SELECT id, id FROM res_groups
                UNION
                SELECT gc.root_gid, i.{m['i_hid']}
                  FROM group_closure gc
                  JOIN {m['irel']} i ON i.{m['i_gid']} = gc.gid
            ),
            active_emp_users AS (
                SELECT DISTINCT u.id AS uid
                  FROM hr_employee emp
                  JOIN res_users u ON u.id = emp.user_id
                 WHERE emp.active AND u.active AND NOT u.share
            ),
            eff_gids AS (
                SELECT DISTINCT gc.gid
                  FROM {m['rel']} r
                  JOIN active_emp_users a ON a.uid = r.{m['c_uid']}
                  JOIN group_closure gc ON gc.root_gid = r.{m['c_gid']}
            ),
            gmod AS (
                SELECT res_id AS gid, MIN(module) AS module
                  FROM ir_model_data
                 WHERE model = 'res.groups'
              GROUP BY res_id
            ),
            used_modules AS (
                SELECT DISTINCT COALESCE(gm.module, 'custom') AS module
                  FROM eff_gids eg
                  LEFT JOIN gmod gm ON gm.gid = eg.gid
                 WHERE COALESCE(gm.module, 'custom') != 'base'
            )
            SELECT DISTINCT g.id
              FROM res_groups g
              JOIN ir_model_data imd
                ON imd.res_id = g.id AND imd.model = 'res.groups'
              JOIN used_modules um
                ON um.module = imd.module
             WHERE NOT EXISTS (
                 SELECT 1 FROM {m['rel']} r WHERE r.{m['c_gid']} = g.id
             )
             ORDER BY g.id
            """
        )
        return [row[0] for row in self.env.cr.fetchall()]

    @api.model
    def _unused_role_groups(self):
        """Role groups (from the modules your rules manage) nobody holds."""
        return self.env['res.groups'].sudo().browse(self._unused_role_group_ids())

    @api.depends('category')
    def _compute_insights(self):
        kpi = self.filtered(lambda r: r.category == 'kpi')
        for rec in self - kpi:
            rec.att_trend = {}
            rec.att_top_roles = []
            rec.att_unused_roles = []
            rec.att_unused_count = 0
        if not kpi:
            return
        trend = self._trend_data()
        top = self._top_roles_data()
        unused_ids = self._unused_role_group_ids()
        names = [g.full_name or g.name for g in self.env['res.groups'].sudo().browse(unused_ids[:8])]
        for rec in kpi:
            rec.att_trend = trend
            rec.att_top_roles = top
            rec.att_unused_roles = names
            rec.att_unused_count = len(unused_ids)

    def action_open_top_roles(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Employees by Role',
            'res_model': 'hr.auto.role.group.access',
            'view_mode': 'pivot,list,kanban',
            'context': {'search_default_hide_base': 1,
                        'search_default_g_group': 1},
        }

    def action_open_unused_roles(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Unused roles',
            'res_model': 'res.groups',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._unused_role_groups().ids)],
        }
