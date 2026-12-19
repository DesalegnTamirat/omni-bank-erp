# -*- coding: utf-8 -*-
from collections import defaultdict
from datetime import timedelta
import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)

LAST_CHANGE_PARAM = 'role_management.last_change'
NEVER_REVOKE_PARAM = 'role_management.never_revoke_group_ids'

PREVIEW_LIMIT = 500
PROTECTED_GROUP_XMLIDS = ('base.group_system', 'base.group_erp_manager')

# Fields that define WHO gets WHAT. Changing one of them on an active rule
# sends it back to draft: it is not evaluated until "Create Rule" is clicked.
PENDING_FIELDS = {
    'rule_type', 'bundle_ids', 'group_ids', 'condition_mode',
    'default_filter_contract', 'default_contract_states', 'default_employee_types',
    'target_employee_ids', 'target_department_ids', 'target_job_ids',
    'target_operating_unit_ids', 'target_grade_ids', 'excluded_employee_ids',
    'criteria_coach', 'min_coached_employees',
    'criteria_direct_manager', 'min_direct_reports',
    'criteria_department_manager', 'criteria_operating_unit_manager',
    'employee_domain',
}


class HrAutoRoleRule(models.Model):
    _name = 'hr.auto.role.rule'
    _description = 'Auto Access Role Rule'
    _order = 'sequence, id'

    def init(self):
        self.env.cr.execute(
            """
            CREATE INDEX IF NOT EXISTS hr_auto_role_emp_user_active_idx
                ON hr_employee (user_id, active) WHERE user_id IS NOT NULL;
            CREATE INDEX IF NOT EXISTS hr_auto_role_emp_coach_active_idx
                ON hr_employee (coach_id, active) WHERE coach_id IS NOT NULL;
            CREATE INDEX IF NOT EXISTS hr_auto_role_emp_parent_active_idx
                ON hr_employee (parent_id, active) WHERE parent_id IS NOT NULL;
            """
        )

    name = fields.Char(required=True, string='Rule Name')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, index=True)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('active', 'Active'),
    ], string='Status', default='draft', required=True, readonly=True, copy=False, index=True,
       help="A rule only grants or revokes roles once it is created (Active). "
            "Draft rules, and rules whose criteria were changed, are ignored by "
            "the scheduler and real-time triggers until 'Create Rule' is clicked.")
    rule_type = fields.Selection([
        ('default', 'Default Access (All Active Employees)'),
        ('exception', 'Exception / Targeted Access (Conditional)'),
    ], string='Rule Category', default='exception', required=True,
       help="• Default Access: Automatically grants all selected roles to every active employee.\n"
            "• Exception / Targeted Access: Grants selected roles conditionally based on targets and criteria.")

    bundle_ids = fields.Many2many(
        'hr.auto.role.bundle', 'hr_auto_role_rule_bundle_rel', 'rule_id', 'bundle_id',
        string='Role Bundles / Profiles',
        help="Select reusable role bundles/job profiles. Their included roles are added below and kept in sync when the bundle changes.")

    group_ids = fields.Many2many(
        'res.groups', 'hr_auto_role_rule_group_rel', 'rule_id', 'group_id',
        string='Roles (Groups) to Grant',
        help="Select one or more security groups/roles to automatically grant.")

    dry_run = fields.Boolean(
        string='Dry Run (Test Only)',
        help="Enabled (Test Mode): Writes 'Dry run: would grant/revoke' entries into Role Activity Logs without modifying real user permissions or notifying employees.\n"
             "Disabled (Live Mode): Actually grants and revokes real security groups on employee user accounts.")
    grant_ids = fields.One2many(
        'hr.auto.role.grant', 'rule_id', string='Auto-granted Users')
    granted_count = fields.Integer(compute='_compute_counts', string='Auto-granted Users')

    log_ids = fields.One2many(
        'hr.auto.role.log', 'rule_id', string='Activity Logs')
    log_count = fields.Integer(compute='_compute_counts', string='Logs')

    note = fields.Text(string='Internal Notes')

    # ------------------------------------------------------------------
    # Scheduling Options (Per Rule + Global)
    # ------------------------------------------------------------------
    schedule_mode = fields.Selection([
        ('global', 'Use Global Schedule (Sync Settings)'),
        ('custom', 'Custom Rule Interval'),
        ('manual', 'No Scheduling (Run Manually Only)'),
    ], string='Scheduling', default='global', required=True,
       help="• Use Global Schedule: Run automatically with the global cron.\n"
            "• Custom Rule Interval: Run at custom defined frequency.\n"
            "• No Scheduling: Excluded from background cron schedules; run manually on demand via 'Apply Live Directly'.")
    custom_interval_number = fields.Integer(
        string='Run Every', default=1)
    custom_interval_type = fields.Selection([
        ('hours', 'Hours'),
        ('days', 'Days'),
        ('weeks', 'Weeks'),
    ], string='Interval Unit', default='days')
    last_sync_date = fields.Datetime(string='Last Synced On', readonly=True)

    # ------------------------------------------------------------------
    # Default Access Criteria Options
    # ------------------------------------------------------------------
    default_filter_contract = fields.Boolean(
        string='Require Valid Contract / HR Version (hr.version)',
        default=True,
        help="Technical Table: hr_version (model: hr.version / hr.contract).\n"
             "Requires the employee to have a valid contract version (not cancelled) "
             "matching the standard validation logic (_has_valid_employee_and_contract).")
    default_contract_states = fields.Selection([
        ('running_probation', 'Running or Probation (open, probation)'),
        ('not_cancelled', 'Any Active / Non-cancelled (draft, probation, open, close)'),
        ('open_only', 'Running Only (open)'),
    ], string='Contract Status Required', default='not_cancelled',
       help="Filter employees based on their hr.version 'state' column.")
    default_employee_types = fields.Selection([
        ('all', 'All Employee Types'),
        ('regular_only', 'Regular Employees Only (employee)'),
        ('internal', 'Internal Staff (employee, worker, trainee)'),
    ], string='Allowed Employee Type', default='all',
       help="Technical Table: hr_version (field: employee_type).")

    # ------------------------------------------------------------------
    # Targeting Options (Specific Entities)
    # ------------------------------------------------------------------
    target_employee_ids = fields.Many2many(
        'hr.employee', 'hr_auto_role_rule_employee_rel', 'rule_id', 'employee_id',
        string='Specific Employees',
        help="Target specific individual employees who should receive these roles.")

    target_department_ids = fields.Many2many(
        'hr.department', 'hr_auto_role_rule_department_rel', 'rule_id', 'department_id',
        string='Departments',
        help="Target all employees belonging to these departments.")

    target_job_ids = fields.Many2many(
        'hr.job', 'hr_auto_role_rule_job_rel', 'rule_id', 'job_id',
        string='Job Positions',
        help="Target all employees holding these job positions.")

    target_operating_unit_ids = fields.Many2many(
        'operating.unit', 'hr_auto_role_rule_ou_rel', 'rule_id', 'operating_unit_id',
        string='Operating Units (Branches)',
        help="Target all employees assigned to these Operating Units.")

    target_grade_ids = fields.Many2many(
        'employee.grade', 'hr_auto_role_rule_grade_rel', 'rule_id', 'grade_id',
        string='Job Grades',
        help="Target all employees holding these employee grades (employee_grade table).")

    excluded_employee_ids = fields.Many2many(
        'hr.employee', 'hr_auto_role_rule_excluded_emp_rel', 'rule_id', 'employee_id',
        string='Excluded Employees',
        help="Employees listed here are explicitly excluded from receiving roles from this rule, even if they match all criteria.")

    # ------------------------------------------------------------------
    # Hierarchy & Managerial Criteria
    # ------------------------------------------------------------------
    condition_mode = fields.Selection([
        ('any', 'Match ANY target / criterion (OR)'),
        ('all', 'Match ALL targets / criteria (AND)'),
    ], string='Matching Logic', required=True, default='any',
       help="Choose whether an employee must satisfy all selected targets/criteria (AND) "
            "or at least one of them (OR).")

    criteria_coach = fields.Boolean(
        string='Is Coach of Active Employees', default=False,
        help="Technical Details:\n"
             "• Table: hr_employee\n"
             "• Target Field: coach_id (Many2one -> hr.employee)\n"
             "• Condition: Employee is set as coach on at least N active employee records (sub.coach_id = mgr.id AND sub.active = TRUE).")
    min_coached_employees = fields.Integer(
        string='Minimum Coached Employees', default=1,
        help="Minimum number of active employees this coach must supervise (hr_employee.coach_id).")

    criteria_direct_manager = fields.Boolean(
        string='Is Direct Manager (Parent)', default=False,
        help="Technical Details:\n"
             "• Table: hr_employee\n"
             "• Target Field: parent_id (Many2one -> hr.employee)\n"
             "• Condition: Employee is set as manager on at least N active employee records (sub.parent_id = mgr.id AND sub.active = TRUE).")
    min_direct_reports = fields.Integer(
        string='Minimum Direct Reports', default=1,
        help="Minimum number of active direct reports (hr_employee.parent_id).")

    criteria_department_manager = fields.Boolean(
        string='Is Department Manager', default=False,
        help="Technical Details:\n"
             "• Table: hr_department\n"
             "• Target Field: manager_id (Many2one -> hr.employee)\n"
             "• Condition: Employee is assigned as manager_id of an active department (hr_department.manager_id = mgr.id AND hr_department.active = TRUE).")

    criteria_operating_unit_manager = fields.Boolean(
        string='Is Operating Unit Manager', default=False,
        help="Technical Details:\n"
             "• Table: operating_unit\n"
             "• Target Field: manager_id (Many2one -> hr.employee)\n"
             "• Condition: Employee is assigned as manager_id of an active Operating Unit (operating_unit.manager_id = mgr.id).")

    employee_domain = fields.Char(
        string='Extra Employee Filter (Domain)',
        help="Optional domain filter on hr.employee, e.g. [('company_id', '=', 1)]")

    condition_summary = fields.Char(
        string='Configured Criteria', compute='_compute_condition_summary')

    @api.depends('grant_ids', 'log_ids')
    def _compute_counts(self):
        if not self.ids:
            for rule in self:
                rule.granted_count = 0
                rule.log_count = 0
            return
        cr = self.env.cr
        cr.execute(
            'SELECT rule_id, COUNT(DISTINCT user_id) FROM hr_auto_role_grant WHERE rule_id = ANY(%s) GROUP BY rule_id',
            [self.ids],
        )
        grant_map = dict(cr.fetchall())
        cr.execute(
            'SELECT rule_id, COUNT(*) FROM hr_auto_role_log WHERE rule_id = ANY(%s) GROUP BY rule_id',
            [self.ids],
        )
        log_map = dict(cr.fetchall())
        for rule in self:
            rule.granted_count = grant_map.get(rule.id, 0)
            rule.log_count = log_map.get(rule.id, 0)

    @api.depends(
        'rule_type', 'condition_mode',
        'default_filter_contract', 'default_contract_states', 'default_employee_types',
        'target_employee_ids', 'target_department_ids', 'target_job_ids',
        'target_operating_unit_ids', 'target_grade_ids', 'excluded_employee_ids',
        'criteria_coach', 'min_coached_employees',
        'criteria_direct_manager', 'min_direct_reports',
        'criteria_department_manager', 'criteria_operating_unit_manager',
        'employee_domain'
    )
    def _compute_condition_summary(self):
        for rule in self:
            if rule.rule_type == 'default':
                parts = [_("Active Internal Employees")]
                if rule.default_filter_contract:
                    state_desc = {
                        'open_only': _("Running Contract"),
                        'running_probation': _("Running / Probation Contract"),
                        'not_cancelled': _("Valid Contract (hr.version)"),
                    }.get(rule.default_contract_states, _("Valid Contract"))
                    parts.append(state_desc)
                if rule.default_employee_types == 'regular_only':
                    parts.append(_("Regular Employees Only"))
                elif rule.default_employee_types == 'internal':
                    parts.append(_("Internal Staff Only"))
                if rule.employee_domain:
                    parts.append(_("Extra Domain"))
                if rule.excluded_employee_ids:
                    parts.append(_("Except %d Emp(s)", len(rule.excluded_employee_ids)))
                rule.condition_summary = " + ".join(parts)
                continue

            parts = []
            if rule.target_employee_ids:
                parts.append(_("%d Employee(s)", len(rule.target_employee_ids)))
            if rule.target_department_ids:
                parts.append(_("%d Dept(s)", len(rule.target_department_ids)))
            if rule.target_job_ids:
                parts.append(_("%d Job(s)", len(rule.target_job_ids)))
            if rule.target_operating_unit_ids:
                parts.append(_("%d OU(s)", len(rule.target_operating_unit_ids)))
            if rule.target_grade_ids:
                parts.append(_("%d Grade(s)", len(rule.target_grade_ids)))
            if rule.criteria_coach:
                parts.append(_("Coach (≥%d)", max(1, rule.min_coached_employees or 1)))
            if rule.criteria_direct_manager:
                parts.append(_("Direct Mgr (≥%d)", max(1, rule.min_direct_reports or 1)))
            if rule.criteria_department_manager:
                parts.append(_("Dept Mgr"))
            if rule.criteria_operating_unit_manager:
                parts.append(_("OU Mgr"))
            if rule.employee_domain:
                parts.append(_("Domain Filter"))
            glue = " OR " if rule.condition_mode == 'any' else " AND "
            summary = glue.join(parts) if parts else _("No criteria enabled")
            if rule.excluded_employee_ids:
                summary += _(" (Except %d Emp(s))", len(rule.excluded_employee_ids))
            rule.condition_summary = summary

    @api.constrains(
        'rule_type',
        'target_employee_ids', 'target_department_ids', 'target_job_ids',
        'target_operating_unit_ids', 'target_grade_ids',
        'criteria_coach', 'criteria_direct_manager',
        'criteria_department_manager', 'criteria_operating_unit_manager',
        'employee_domain'
    )
    def _check_at_least_one_criterion(self):
        for rule in self:
            if rule.rule_type == 'default':
                continue
            has_criterion = (
                rule.target_employee_ids or rule.target_department_ids or
                rule.target_job_ids or rule.target_operating_unit_ids or
                rule.target_grade_ids or rule.criteria_coach or
                rule.criteria_direct_manager or rule.criteria_department_manager or
                rule.criteria_operating_unit_manager or rule.employee_domain
            )
            if not has_criterion:
                raise ValidationError(_(
                    "Rule '%s' must have at least one target (employee, dept, job, OU, grade) "
                    "or criteria (coach, manager) defined.",
                    rule.name
                ))

    @api.constrains('employee_domain')
    def _check_employee_domain(self):
        Emp = self.env['hr.employee'].sudo()
        for rule in self:
            if not rule.employee_domain:
                continue
            try:
                domain = safe_eval(rule.employee_domain)
                if not isinstance(domain, list):
                    raise ValidationError(_("Extra Employee Filter must evaluate to a list domain."))
                Emp.search(domain, limit=1)
            except ValidationError:
                raise
            except Exception as err:
                raise ValidationError(_(
                    "Invalid Extra Employee Filter on rule '%(name)s': %(err)s",
                    name=rule.name, err=err,
                ))

    @api.constrains('schedule_mode', 'custom_interval_number')
    def _check_custom_interval(self):
        for rule in self:
            if rule.schedule_mode == 'custom' and (rule.custom_interval_number or 0) < 1:
                raise ValidationError(_(
                    "Custom interval 'Run Every' must be at least 1 on rule '%s'.",
                    rule.name,
                ))

    # ------------------------------------------------------------------
    # Dynamic Condition Evaluation (Safe & High Performance)
    # ------------------------------------------------------------------
    def _qualifying_user_ids(self):
        """Return the set of qualifying res.users IDs based on configured rule."""
        self.ensure_one()
        Emp = self.env['hr.employee'].sudo()

        if self.rule_type == 'default':
            self.env.cr.execute("""
                SELECT DISTINCT u.id, emp.id
                FROM res_users u
                JOIN hr_employee emp ON emp.user_id = u.id
                WHERE emp.active = TRUE
                  AND u.active = TRUE
                  AND u.share = FALSE
            """)
            rows = self.env.cr.fetchall()
            all_emp_users = {r[0] for r in rows if r[0]}

            # Apply HR Version (contract) requirement if enabled
            if self.default_filter_contract and 'hr.version' in self.env:
                if self.default_contract_states == 'open_only':
                    allowed_states = ('open',)
                elif self.default_contract_states == 'running_probation':
                    allowed_states = ('open', 'probation')
                else:
                    allowed_states = ('draft', 'probation', 'open', 'close')

                type_clause = ""
                type_params = []
                if self.default_employee_types == 'regular_only':
                    type_clause = "AND v.employee_type = %s"
                    type_params = ['employee']
                elif self.default_employee_types == 'internal':
                    type_clause = "AND v.employee_type IN %s"
                    type_params = [('employee', 'worker', 'trainee')]

                sql = f"""
                    SELECT DISTINCT u.id
                    FROM res_users u
                    JOIN hr_employee emp ON emp.user_id = u.id
                    JOIN hr_version v ON v.employee_id = emp.id
                    WHERE emp.active = TRUE
                      AND u.active = TRUE
                      AND u.share = FALSE
                      AND v.active = TRUE
                      AND (v.state IS NULL OR v.state IN %s)
                      {type_clause}
                """
                self.env.cr.execute(sql, [allowed_states] + type_params)
                valid_contract_users = {r[0] for r in self.env.cr.fetchall() if r[0]}
                all_emp_users &= valid_contract_users

            if self.employee_domain:
                try:
                    domain = safe_eval(self.employee_domain)
                    if isinstance(domain, list):
                        emps = Emp.search(domain)
                        domain_uids = {e.user_id.id for e in emps if e.user_id}
                        all_emp_users &= domain_uids
                    else:
                        return set()
                except Exception:
                    _logger.exception("Invalid employee domain on rule %s", self.name)
                    return set()
            return self._exclude_users(all_emp_users)

        criteria_sets = []
        cr = self.env.cr

        # 1. Target Specific Employees
        if self.target_employee_ids:
            cr.execute("""
                SELECT DISTINCT user_id FROM hr_employee
                WHERE id = ANY(%s) AND active = TRUE AND user_id IS NOT NULL
            """, [self.target_employee_ids.ids])
            criteria_sets.append({r[0] for r in cr.fetchall()})

        # 2. Target Specific Departments
        if self.target_department_ids:
            cr.execute("""
                SELECT DISTINCT user_id FROM hr_employee
                WHERE department_id = ANY(%s) AND active = TRUE AND user_id IS NOT NULL
            """, [self.target_department_ids.ids])
            criteria_sets.append({r[0] for r in cr.fetchall()})

        # 3. Target Specific Job Positions
        if self.target_job_ids:
            cr.execute("""
                SELECT DISTINCT user_id FROM hr_employee
                WHERE job_id = ANY(%s) AND active = TRUE AND user_id IS NOT NULL
            """, [self.target_job_ids.ids])
            criteria_sets.append({r[0] for r in cr.fetchall()})

        # 4. Target Specific Operating Units
        if self.target_operating_unit_ids:
            ou_field = (
                'default_operating_unit_id' if 'default_operating_unit_id' in Emp._fields
                else ('operating_unit_id' if 'operating_unit_id' in Emp._fields else None)
            )
            if ou_field:
                cr.execute(f"""
                    SELECT DISTINCT user_id FROM hr_employee
                    WHERE {ou_field} = ANY(%s) AND active = TRUE AND user_id IS NOT NULL
                """, [self.target_operating_unit_ids.ids])
                criteria_sets.append({r[0] for r in cr.fetchall()})

        # 5. Target Specific Job Grades (employee_grade table via employee.grade)
        if self.target_grade_ids:
            grade_field = (
                'job_grade' if 'job_grade' in Emp._fields
                else ('grade_id' if 'grade_id' in Emp._fields else None)
            )
            if grade_field:
                cr.execute(f"""
                    SELECT DISTINCT user_id FROM hr_employee
                    WHERE {grade_field} = ANY(%s) AND active = TRUE AND user_id IS NOT NULL
                """, [self.target_grade_ids.ids])
                criteria_sets.append({r[0] for r in cr.fetchall()})

        # 6. Coach criterion
        if self.criteria_coach:
            min_n = max(1, self.min_coached_employees or 1)
            self.env.cr.execute("""
                SELECT DISTINCT mgr.user_id
                FROM hr_employee mgr
                WHERE mgr.active = TRUE
                  AND mgr.user_id IS NOT NULL
                  AND (
                      SELECT COUNT(*) FROM hr_employee sub
                      WHERE sub.coach_id = mgr.id
                        AND sub.active = TRUE
                        AND sub.id <> mgr.id
                  ) >= %s
            """, [min_n])
            criteria_sets.append({r[0] for r in self.env.cr.fetchall() if r[0]})

        # 7. Direct Manager criterion (parent_id)
        if self.criteria_direct_manager:
            min_n = max(1, self.min_direct_reports or 1)
            self.env.cr.execute("""
                SELECT DISTINCT mgr.user_id
                FROM hr_employee mgr
                WHERE mgr.active = TRUE
                  AND mgr.user_id IS NOT NULL
                  AND (
                      SELECT COUNT(*) FROM hr_employee sub
                      WHERE sub.parent_id = mgr.id
                        AND sub.active = TRUE
                        AND sub.id <> mgr.id
                  ) >= %s
            """, [min_n])
            criteria_sets.append({r[0] for r in self.env.cr.fetchall() if r[0]})

        # 8. Department Manager criterion
        if self.criteria_department_manager:
            self.env.cr.execute("""
                SELECT DISTINCT mgr.user_id
                FROM hr_department dep
                JOIN hr_employee mgr ON mgr.id = dep.manager_id
                WHERE dep.active = TRUE
                  AND mgr.active = TRUE
                  AND mgr.user_id IS NOT NULL
                  AND EXISTS (
                      SELECT 1 FROM hr_employee sub
                      WHERE sub.department_id = dep.id
                        AND sub.active = TRUE
                        AND sub.id <> mgr.id
                  )
            """)
            criteria_sets.append({r[0] for r in self.env.cr.fetchall() if r[0]})

        # 9. Operating Unit Manager criterion
        if self.criteria_operating_unit_manager:
            self.env.cr.execute("""
                SELECT DISTINCT mgr.user_id
                FROM operating_unit ou
                JOIN hr_employee mgr ON mgr.id = ou.manager_id
                WHERE ou.active = TRUE
                  AND mgr.active = TRUE
                  AND mgr.user_id IS NOT NULL
            """)
            criteria_sets.append({r[0] for r in self.env.cr.fetchall() if r[0]})

        # 10. Optional extra employee domain
        if self.employee_domain:
            try:
                domain = safe_eval(self.employee_domain)
                if isinstance(domain, list):
                    emps = Emp.search(domain)
                    uids = {e.user_id.id for e in emps if e.user_id}
                    criteria_sets.append(uids)
            except Exception:
                _logger.exception("Invalid employee domain on rule %s: %s", self.name, self.employee_domain)
                if self.condition_mode == 'all':
                    criteria_sets.append(set())

        if not criteria_sets:
            return set()

        if self.condition_mode == 'all':
            return self._exclude_users(set.intersection(*criteria_sets))
        else:
            return self._exclude_users(set.union(*criteria_sets))

    def _exclude_users(self, uids):
        """Remove users belonging to excluded_employee_ids from qualifying set."""
        if not uids or not self.excluded_employee_ids:
            return uids
        self.env.cr.execute(
            "SELECT DISTINCT user_id FROM hr_employee WHERE id = ANY(%s) AND user_id IS NOT NULL",
            [self.excluded_employee_ids.ids],
        )
        excluded_uids = {r[0] for r in self.env.cr.fetchall() if r[0]}
        return uids - excluded_uids

    @api.model
    def _never_revoke_group_ids(self):
        """Return set of group IDs configured globally as Protected (never auto-revoked by rules)."""
        raw = self.env['ir.config_parameter'].sudo().get_param(NEVER_REVOKE_PARAM, '') or ''
        gids = set()
        for tok in raw.split(','):
            tok = tok.strip()
            if tok.isdigit():
                gids.add(int(tok))
        return gids

    @api.model
    def _other_rule_protected_pairs(self, rule_id, candidate_uids, candidate_gids):
        """Return {(uid, gid): other_rule_id} for roles covered by another active live rule."""
        if not candidate_uids or not candidate_gids:
            return {}
        other_rules = self.sudo().search([
            ('id', '!=', rule_id),
            ('active', '=', True),
            ('state', '=', 'active'),
            ('dry_run', '=', False),
            ('group_ids', 'in', list(candidate_gids)),
        ])
        protected = {}
        for other in other_rules:
            other_gids = set(other.group_ids.ids) & candidate_gids
            if not other_gids:
                continue
            other_qual = other._qualifying_user_ids()
            overlap_uids = candidate_uids & other_qual
            if not overlap_uids:
                continue
            for uid in overlap_uids:
                for gid in other_gids:
                    protected.setdefault((uid, gid), other.id)
        return protected

    # ------------------------------------------------------------------
    # Batched Helpers (bulk SQL / prefetch only: no per-user queries)
    # ------------------------------------------------------------------
    @api.model
    def _build_employee_map(self, user_ids):
        """Return {user_id: hr.employee recordset} for the given user IDs with batched prefetch."""
        if not user_ids:
            return {}
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search_fetch(
            [('user_id', 'in', list(user_ids))],
            ['name', 'active', 'user_id', 'department_id'],
        )
        result = {}
        for emp in employees:
            result.setdefault(emp.user_id.id, self.env['hr.employee'])
            result[emp.user_id.id] |= emp
        return result

    @api.model
    def _held_group_map(self, user_ids, group_ids):
        """Return {user_id: set(group ids among group_ids the user holds now)}.

        Uses the effective group field (including implied groups) when the
        model has one, read in a few bulk queries.
        """
        Users = self.env['res.users'].sudo().with_context(active_test=False)
        fname = 'all_group_ids' if 'all_group_ids' in Users._fields else 'group_ids'
        wanted = set(group_ids)
        held = {}
        user_ids = list(user_ids)
        for start in range(0, len(user_ids), 2000):
            chunk = user_ids[start:start + 2000]
            for rec in Users.browse(chunk).read([fname]):
                held[rec['id']] = wanted & set(rec[fname])
        return held

    @api.model
    def _load_context(self, user_ids, group_ids):
        """Bulk-load user info, group names and employees in 3 queries."""
        user_ids = {u for u in user_ids if u}
        group_ids = {g for g in group_ids if g}
        info = {}
        if user_ids:
            self.env.cr.execute(
                'SELECT id, login, active, share FROM res_users WHERE id = ANY(%s)',
                [list(user_ids)])
            info = {
                r[0]: {'login': r[1], 'active': r[2], 'share': r[3]}
                for r in self.env.cr.fetchall()}
        groups = self.env['res.groups'].sudo().browse(list(group_ids)).exists()
        return {
            'info': info,
            'gnames': {g.id: g.display_name for g in groups},
            'emp_map': self._build_employee_map(user_ids),
        }

    @api.model
    def _emp_info(self, emp_map, info, uid):
        """Return (employee name, employee id, department name) for a user."""
        emps = emp_map.get(uid) or self.env['hr.employee']
        emp = emps.filtered('active')[:1] or emps[:1]
        name = ', '.join(emps.mapped('name')) or info.get(uid, {}).get('login') or ''
        return name, emp.id or False, emp.department_id.name or ''

    def _log_batch(self, entries):
        """Create log records in a single batch."""
        if entries:
            self.env['hr.auto.role.log'].sudo().create(entries)

    def _log_vals(self, rule, uid, gid, action, source, details, old_role, new_role, ctx):
        name, emp_id, _dept = self._emp_info(ctx['emp_map'], ctx['info'], uid)
        now = fields.Datetime.now()
        actor = self.env.user
        return {
            'rule_id': rule.id,
            'rule_name': rule.name,
            'group_name': ctx['gnames'].get(gid, ''),
            'old_role': old_role,
            'new_role': new_role,
            'change_date': now,
            'source': source if source in (
                'cron', 'employee', 'user', 'department', 'operating_unit',
                'manual', 'rule', 'settings', 'upgrade') else 'other',
            'action': action,
            'actor_id': actor.id if actor else False,
            'actor_name': actor.name if actor else 'System',
            'user_id': uid,
            'user_login': ctx['info'].get(uid, {}).get('login', ''),
            'employee_id': emp_id,
            'employee_name': name,
            'details': '[%s] %s' % (now.strftime('%Y-%m-%d %H:%M:%S'), details),
        }

    def _grant_reason(self):
        self.ensure_one()
        if self.rule_type == 'default':
            return _("Default role granted to active employee.")
        return _("Met criteria [%(summary)s].", summary=self.condition_summary)

    @api.model
    def _revoke_reason(self, uid, gid, gid_set, qualifying, ctx, excluded_uids=None):
        inf = ctx['info'].get(uid) or {}
        if gid not in gid_set:
            return _("Role was removed from rule configuration.")
        if not inf.get('active'):
            return _('User account archived.')
        if inf.get('share'):
            return _('User is not an internal user.')
        emps = ctx['emp_map'].get(uid)
        if not emps or not emps.filtered('active'):
            return _('Employee archived or no longer linked to user.')
        if excluded_uids and uid in excluded_uids:
            return _('Employee is excluded from this rule.')
        return _('No longer meets configured rule criteria.')

    # ------------------------------------------------------------------
    # Plan: single source of truth for both Simulation and Apply
    # ------------------------------------------------------------------
    def _compute_plan(self):
        """Compute what a sync would change, without writing anything.

        Returns a dict with:
          grants:  [(user_id, group_id)]
          revokes: [{'uid', 'gid', 'grant_id', 'reason'}]
          stale:   [grant row ids pointing to deleted users/groups]
          held:    {user_id: set(group ids currently held)}
          unchanged_users: number of matching users that already have everything
          info / gnames / emp_map: lookup data for display and logging
        """
        self.ensure_one()
        self.env.flush_all()
        rule = self.sudo()
        cr = self.env.cr
        gid_list = rule.group_ids.ids
        gid_set = set(gid_list)
        qualifying = set(rule._qualifying_user_ids()) if gid_set else set()

        cr.execute(
            'SELECT id, user_id, group_id FROM hr_auto_role_grant WHERE rule_id = %s',
            [rule.id])
        tracked = {}
        stale = []
        for rid, uid, gid in cr.fetchall():
            if uid and gid:
                tracked[(uid, gid)] = rid
            else:
                stale.append(rid)

        rel_gids = gid_set | {g for (_u, g) in tracked}
        all_uids = qualifying | {u for (u, _g) in tracked}
        ctx = rule._load_context(all_uids, rel_gids)
        held = rule._held_group_map(all_uids, rel_gids)
        temp_protected = self.env['hr.auto.role.temporary'].sudo()._active_protected_pairs(all_uids)
        never_revoke_gids = rule._never_revoke_group_ids()
        excluded_uids = set()
        if rule.excluded_employee_ids:
            cr.execute(
                "SELECT DISTINCT user_id FROM hr_employee WHERE id = ANY(%s) AND user_id IS NOT NULL",
                [rule.excluded_employee_ids.ids],
            )
            excluded_uids = {r[0] for r in cr.fetchall() if r[0]}
        info = ctx['info']

        grants = []
        valid = set()
        for uid in sorted(qualifying):
            inf = info.get(uid)
            if not inf or not inf['active'] or inf['share']:
                continue
            valid.add(uid)
            for gid in gid_list:
                if (uid, gid) in tracked or gid in held.get(uid, ()):
                    continue
                grants.append((uid, gid))

        candidates = []
        for (uid, gid), rid in tracked.items():
            inf = info.get(uid)
            if not inf or gid not in ctx['gnames']:
                stale.append(rid)
                continue
            if inf['active'] and not inf['share'] and uid in qualifying and gid in gid_set:
                continue
            if (uid, gid) in temp_protected:
                stale.append(rid)
                continue
            emps = ctx['emp_map'].get(uid)
            emp_active = bool(emps and emps.filtered('active'))
            if gid in never_revoke_gids and inf['active'] and not inf['share'] and emp_active:
                stale.append(rid)
                continue
            candidates.append((uid, gid, rid))

        other_protected = {}
        if candidates:
            other_protected = rule._other_rule_protected_pairs(
                rule.id,
                {c[0] for c in candidates},
                {c[1] for c in candidates},
            )

        revokes = []
        transfer_grants = []
        for uid, gid, rid in candidates:
            other_rid = other_protected.get((uid, gid))
            if other_rid:
                stale.append(rid)
                transfer_grants.append((other_rid, uid, gid))
                continue
            revokes.append({
                'uid': uid, 'gid': gid, 'grant_id': rid,
                'reason': rule._revoke_reason(uid, gid, gid_set, qualifying, ctx, excluded_uids=excluded_uids),
            })

        unchanged_uids = sorted(valid - {u for u, _g in grants})
        unchanged = []
        for uid in unchanged_uids:
            for gid in gid_list:
                if (uid, gid) in tracked:
                    reason = _('Already granted by this rule.')
                elif (uid, gid) in temp_protected:
                    reason = _('Already granted via Temporary Role Access.')
                else:
                    reason = _('Already has this role (manual / implied / another rule).')
                unchanged.append({'uid': uid, 'gid': gid, 'reason': reason})

        plan = dict(ctx)
        plan.update({
            'grants': grants,
            'revokes': revokes,
            'unchanged': unchanged,
            'stale': stale,
            'transfer_grants': transfer_grants,
            'held': held,
            'unchanged_users': len(unchanged_uids),
        })
        return plan

    # ------------------------------------------------------------------
    # Engine
    # ------------------------------------------------------------------
    def _sync_rule(self, source='cron'):
        """Apply the plan of a single rule (one write per role, not per user)."""
        self.ensure_one()
        rule = self.sudo()
        if not rule.group_ids:
            return {'granted': 0, 'revoked': 0}
        plan = rule._compute_plan()
        dry = rule.dry_run
        Users = self.env['res.users'].sudo().with_context(
            active_test=False, auto_role_sync=True)
        cr = self.env.cr

        if not dry:
            by_gid = defaultdict(list)
            for uid, gid in plan['grants']:
                by_gid[gid].append(uid)
            for gid, uids in by_gid.items():
                Users.browse(uids).write({'group_ids': [(4, gid)]})
            if plan['grants']:
                self.env['hr.auto.role.grant'].sudo().create([
                    {'rule_id': rule.id, 'user_id': uid, 'group_id': gid}
                    for uid, gid in plan['grants']])

            by_gid = defaultdict(list)
            delete_ids = list(plan['stale'])
            for r in plan['revokes']:
                by_gid[r['gid']].append(r['uid'])
                delete_ids.append(r['grant_id'])
            for gid, uids in by_gid.items():
                Users.browse(uids).write({'group_ids': [(3, gid)]})
            if delete_ids:
                cr.execute(
                    'DELETE FROM hr_auto_role_grant WHERE id = ANY(%s)', [delete_ids])
            rule._transfer_grant_ownership(plan.get('transfer_grants'))
            rule.invalidate_recordset(['grant_ids', 'granted_count'])

        log_entries = []
        g_action = 'dry_granted' if dry else 'granted'
        r_action = 'dry_revoked' if dry else 'revoked'
        reason = rule._grant_reason()
        for uid, gid in plan['grants']:
            log_entries.append(rule._log_vals(
                rule, uid, gid, g_action, source, reason,
                _('None (No access)'), plan['gnames'].get(gid, ''), plan))
        for r in plan['revokes']:
            log_entries.append(rule._log_vals(
                rule, r['uid'], r['gid'], r_action, source, r['reason'],
                plan['gnames'].get(r['gid'], ''), _('None (Revoked)'), plan))
        try:
            self._log_batch(log_entries)
        except Exception:
            _logger.exception("Could not write auto access role log")

        rule.last_sync_date = fields.Datetime.now()

        if not dry and (plan['grants'] or plan['revokes']):
            self.env['hr.auto.role.notification.config'].sudo()._notify_rule_sync(
                rule, source, plan['grants'], plan['revokes'], plan)

        granted, revoked = len(plan['grants']), len(plan['revokes'])
        if dry:
            return {'granted': 0, 'revoked': 0,
                    'would_grant': granted, 'would_revoke': revoked}
        return {'granted': granted, 'revoked': revoked}

    @api.model
    def _transfer_grant_ownership(self, transfers):
        """Ensure grant rows exist on overlapping rules inheriting ownership of retained roles."""
        if not transfers:
            return
        now = fields.Datetime.now()
        self.env.cr.executemany(
            """
            INSERT INTO hr_auto_role_grant (rule_id, user_id, group_id, date, create_uid, create_date, write_uid, write_date)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (rule_id, user_id, group_id) DO NOTHING
            """,
            [
                (other_rid, uid, gid, now, self.env.uid or 1, now, self.env.uid or 1, now)
                for other_rid, uid, gid in transfers
            ],
        )

    def _revoke_all(self, source='rule'):
        """Revoke all auto-granted roles of the given rules (used on archive)."""
        Users = self.env['res.users'].sudo().with_context(
            active_test=False, auto_role_sync=True)
        cr = self.env.cr
        self.env.flush_all()

        never_revoke_gids = self._never_revoke_group_ids()
        for rule in self.sudo():
            cr.execute(
                'SELECT user_id, group_id FROM hr_auto_role_grant WHERE rule_id = %s',
                [rule.id])
            rows = [r for r in cr.fetchall() if r[0] and r[1]]
            if rows:
                all_uids = {r[0] for r in rows}
                all_gids = {r[1] for r in rows}
                ctx = rule._load_context(all_uids, all_gids)
                temp_protected = self.env['hr.auto.role.temporary'].sudo()._active_protected_pairs(all_uids)
                other_protected = rule._other_rule_protected_pairs(rule.id, all_uids, all_gids)

                revoke_rows = []
                transfers = []
                for uid, gid in rows:
                    if (uid, gid) in temp_protected:
                        continue
                    inf = ctx['info'].get(uid) or {}
                    emps = ctx['emp_map'].get(uid)
                    emp_active = bool(emps and emps.filtered('active'))
                    if gid in never_revoke_gids and inf.get('active') and not inf.get('share') and emp_active:
                        continue
                    other_rid = other_protected.get((uid, gid))
                    if other_rid:
                        transfers.append((other_rid, uid, gid))
                        continue
                    revoke_rows.append((uid, gid))

                if revoke_rows:
                    by_gid = defaultdict(list)
                    for uid, gid in revoke_rows:
                        by_gid[gid].append(uid)
                    for gid, uids in by_gid.items():
                        Users.browse(uids).write({'group_ids': [(3, gid)]})
                    entries = [
                        rule._log_vals(
                            rule, uid, gid, 'revoked', source,
                            _('Rule was archived.'),
                            ctx['gnames'].get(gid, ''), _('None (Revoked)'), ctx)
                        for uid, gid in revoke_rows if gid in ctx['gnames']]
                    try:
                        self._log_batch(entries)
                    except Exception:
                        _logger.exception("Could not write auto access role revoke log")
                    if entries:
                        rev_list = [{'uid': uid, 'gid': gid} for uid, gid in revoke_rows if gid in ctx['gnames']]
                        self.env['hr.auto.role.notification.config'].sudo()._notify_rule_sync(
                            rule, source, [], rev_list, ctx)
                rule._transfer_grant_ownership(transfers)
            cr.execute('DELETE FROM hr_auto_role_grant WHERE rule_id = %s', [rule.id])
            rule.invalidate_recordset(['grant_ids', 'granted_count'])

    def _is_due_for_cron(self, now):
        """Return True when a rule should run during a scheduled cron pass."""
        self.ensure_one()
        if self.schedule_mode == 'manual':
            return False
        if self.schedule_mode != 'custom' or not self.last_sync_date:
            return True
        interval = max(1, self.custom_interval_number or 1)
        unit = self.custom_interval_type or 'days'
        delta = timedelta(**{unit: interval})
        # Allow a 60s grace window so slight cron jitter does not skip a full cycle.
        return now >= (self.last_sync_date + delta - timedelta(seconds=60))

    @api.model
    def _run_all(self, source='cron'):
        """Run all active rules that have been created (state = active)."""
        self.env.flush_all()

        lock_id = abs(hash('role_management_sync')) % (2**31)
        self.env.cr.execute('SELECT pg_try_advisory_xact_lock(%s)', [lock_id])
        if not self.env.cr.fetchone()[0]:
            _logger.info("Auto access roles sync skipped: another transaction holds lock")
            return {'granted': 0, 'revoked': 0}

        total_g = total_r = 0
        rules = self.sudo().search([('active', '=', True), ('state', '=', 'active')])
        # 'manual' rules only run when explicitly invoked manually or on upgrade,
        # not from background cron or automatic model triggers.
        if source not in ('manual', 'upgrade'):
            rules = rules.filtered(lambda r: r.schedule_mode != 'manual')
        if source == 'department':
            rules = rules.filtered(
                lambda r: r.rule_type == 'default' or r.target_department_ids
                or r.criteria_department_manager or r.employee_domain
            )
        elif source == 'operating_unit':
            rules = rules.filtered(
                lambda r: r.rule_type == 'default' or r.target_operating_unit_ids
                or r.criteria_operating_unit_manager or r.employee_domain
            )
        if source == 'cron':
            now = fields.Datetime.now()
            rules = rules.filtered(lambda r: r._is_due_for_cron(now))

        for rule in rules:
            res = rule._sync_rule(source=source)
            total_g += res.get('granted', 0)
            total_r += res.get('revoked', 0)

        if total_g or total_r:
            _logger.info("Auto access roles: granted=%s revoked=%s", total_g, total_r)
            self.env['ir.config_parameter'].sudo().set_param(
                LAST_CHANGE_PARAM,
                '%s|%s|%s' % (fields.Datetime.now(), total_g, total_r))
        return {'granted': total_g, 'revoked': total_r}

    @api.model
    def _cron_sync(self):
        self.env['hr.auto.role.temporary'].sudo()._process_due_grants()
        return self._run_all(source='cron')

    @api.model
    def _trigger_sync(self, source='employee'):
        """Safe non-blocking entry point for triggers."""
        ctx = self.env.context
        if ctx.get('install_mode') or ctx.get('auto_role_sync'):
            return
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.flush_all()
                self._run_all(source=source)
        except Exception:
            self.env.invalidate_all()
            _logger.exception("Auto access roles sync failed")

    # ------------------------------------------------------------------
    # Simulation Preview (read-only, bulk, uses the same plan as Apply)
    # ------------------------------------------------------------------
    def action_preview_simulation(self):
        """Open a preview of exactly what Create Rule / Apply would change."""
        self.ensure_one()
        if not self.group_ids:
            raise UserError(_(
                "Please select at least one role in 'Roles (Groups) to Grant' "
                "before simulating."))

        plan = self._compute_plan()
        gnames, held = plan['gnames'], plan['held']
        rule_gids = set(gnames)
        none_txt = _('None (no access)')

        add = defaultdict(set)
        remove = defaultdict(set)
        for uid, gid in plan['grants']:
            add[uid].add(gid)
        for r in plan['revokes']:
            remove[r['uid']].add(r['gid'])

        def role_names(gids):
            return ', '.join(sorted(gnames[g] for g in gids if g in gnames)) or none_txt

        user_cache = {}

        def user_vals(uid):
            if uid not in user_cache:
                name, _eid, dept = self._emp_info(plan['emp_map'], plan['info'], uid)
                current = held.get(uid, set()) & rule_gids
                after = (current | add.get(uid, set())) - remove.get(uid, set())
                user_cache[uid] = {
                    'user_id': uid,
                    'user_login': plan['info'].get(uid, {}).get('login', ''),
                    'employee_name': name,
                    'department_name': dept,
                    'current_roles': role_names(current),
                    'resulting_roles': role_names(after),
                }
            return user_cache[uid]

        grant_reason = self._grant_reason()
        grant_lines = [
            dict(user_vals(uid), group_id=gid, action='grant', details=grant_reason)
            for uid, gid in plan['grants']]
        revoke_lines = [
            dict(user_vals(r['uid']), group_id=r['gid'], action='revoke', details=r['reason'])
            for r in plan['revokes']]
        unchanged_lines = [
            dict(user_vals(r['uid']), group_id=r['gid'], action='unchanged', details=r['reason'])
            for r in plan.get('unchanged', ())]
        grant_lines.sort(key=lambda v: (v['employee_name'].lower(), v['group_id']))
        revoke_lines.sort(key=lambda v: (v['employee_name'].lower(), v['group_id']))
        unchanged_lines.sort(key=lambda v: (v['employee_name'].lower(), v['group_id']))

        note = False
        if (
            len(grant_lines) > PREVIEW_LIMIT
            or len(revoke_lines) > PREVIEW_LIMIT
            or len(unchanged_lines) > PREVIEW_LIMIT
        ):
            note = _(
                "Showing the first %(limit)s lines of each list. Total role grants: %(g)s, "
                "total role revocations: %(r)s, already have access: %(u)s. Applying the rule processes all changes.",
                limit=PREVIEW_LIMIT, g=len(grant_lines), r=len(revoke_lines), u=len(unchanged_lines))

        wizard = self.env['hr.auto.role.preview.wizard'].create({
            'rule_id': self.id,
            'to_grant_count': len(grant_lines),
            'to_revoke_count': len(revoke_lines),
            'grant_user_count': len({v['user_id'] for v in grant_lines}),
            'revoke_user_count': len({v['user_id'] for v in revoke_lines}),
            'unchanged_user_count': plan['unchanged_users'],
            'total_affected': len(grant_lines) + len(revoke_lines),
            'note': note,
        })
        vals_list = [
            dict(v, wizard_id=wizard.id)
            for v in (
                grant_lines[:PREVIEW_LIMIT]
                + revoke_lines[:PREVIEW_LIMIT]
                + unchanged_lines[:PREVIEW_LIMIT]
            )
        ]
        if vals_list:
            self.env['hr.auto.role.preview.line'].create(vals_list)

        return {
            'name': _('Simulation Preview: %s', self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.auto.role.preview.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    # ------------------------------------------------------------------
    # CRUD & Security: nothing is applied on save, rules cannot be deleted
    # ------------------------------------------------------------------
    @api.model
    def _check_protected_groups(self, groups):
        """Block non-system-admins from managing global Settings / Access Rights groups."""
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        protected = self.env['res.groups']
        for xmlid in PROTECTED_GROUP_XMLIDS:
            grp = self.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                protected |= grp
        bad = groups & protected
        if bad:
            raise AccessError(_(
                "Only System Administrators (Settings) may assign or remove: %s",
                ', '.join(bad.mapped('display_name')),
            ))

    @api.model
    def _ensure_role_admin(self):
        if not self.env.su and not self.env.user.has_group('role_management.group_role_admin'):
            raise AccessError(_("Only Role Management Administrators can perform this action."))

    @api.onchange('bundle_ids')
    def _onchange_bundle_ids(self):
        if self.bundle_ids:
            self.group_ids |= self.bundle_ids.mapped('group_ids')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            if rec.bundle_ids:
                bundle_gids = set(rec.bundle_ids.mapped('group_ids').ids)
                missing = bundle_gids - set(rec.group_ids.ids)
                if missing:
                    rec.sudo().write({'group_ids': [(4, gid) for gid in sorted(missing)]})
        if not self.env.su:
            records._check_protected_groups(records.mapped('group_ids'))
        Log = self.env['hr.auto.role.log'].sudo()
        for rec in records:
            Log._log_security_event(
                target_label=_('Rule Lifecycle: %s', rec.name),
                old_state=_('None'),
                new_state=_('Draft'),
                action='granted',
                source='rule',
                rule_id=rec.id,
                rule_name=rec.name,
                details=_('Created Rule "%s" in Draft status.', rec.name),
            )
        return records

    def write(self, vals):
        if not self.env.su and not self.env.user.has_group('role_management.group_role_admin'):
            if 'state' in vals or 'active' in vals:
                raise AccessError(_("Only Role Management Administrators can activate, disable, or archive rules."))
            if any(r.state == 'active' for r in self):
                raise AccessError(_("Only Role Management Administrators can modify an active rule."))
        track_bundles = 'bundle_ids' in vals and not self.env.context.get('auto_role_bundle_sync')
        old_bundle_gids = {
            r.id: set(r.bundle_ids.mapped('group_ids').ids) for r in self
        } if track_bundles else {}

        archiving = vals.get('active') is False
        pending = any(k in vals for k in PENDING_FIELDS)
        if (archiving or pending) and 'state' not in vals:
            # Changed or archived rules go back to draft: nothing is
            # evaluated for them until "Activate Rule" is clicked again.
            vals = dict(vals, state='draft')
        res = super().write(vals)

        if track_bundles:
            for rec in self:
                new_bundle_gids = set(rec.bundle_ids.mapped('group_ids').ids)
                cur_gids = set(rec.group_ids.ids)
                if 'group_ids' in vals:
                    merged = cur_gids | new_bundle_gids
                else:
                    removed = old_bundle_gids.get(rec.id, set()) - new_bundle_gids
                    merged = (cur_gids - removed) | new_bundle_gids
                if merged != cur_gids:
                    rec.sudo().write({'group_ids': [(6, 0, sorted(merged))], 'state': rec.state})

        if ('group_ids' in vals or 'bundle_ids' in vals) and not self.env.su:
            self._check_protected_groups(self.mapped('group_ids'))
        if archiving:
            self._revoke_all('rule')
            Log = self.env['hr.auto.role.log'].sudo()
            for rule in self:
                Log._log_security_event(
                    target_label=_('Rule Lifecycle: %s', rule.name),
                    old_state=_('Active / Draft'),
                    new_state=_('Archived'),
                    action='revoked',
                    source='rule',
                    rule_id=rule.id,
                    rule_name=rule.name,
                    details=_('Archived Rule "%s".', rule.name),
                )
        return res

    def unlink(self):
        raise UserError(_(
            "Rules cannot be deleted. Archive the rule instead "
            "(Actions menu > Archive); its auto-granted roles are revoked "
            "and its history is kept."))

    def action_create_rule(self):
        """Activate the rule without forcing an immediate live sync."""
        self._ensure_role_admin()
        for rule in self:
            if not rule.active:
                raise UserError(_("Unarchive rule '%s' before activating it.", rule.name))
            if not rule.group_ids:
                raise UserError(_("Rule '%s' needs at least one role to grant.", rule.name))
            rule.write({'state': 'active'})
            self.env['hr.auto.role.log'].sudo()._log_security_event(
                target_label=_('Rule Lifecycle: %s', rule.name),
                old_state=_('Draft'),
                new_state=_('Active'),
                action='granted',
                source='rule',
                rule_id=rule.id,
                rule_name=rule.name,
                details=_('Activated Rule "%s".', rule.name),
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Rule Activated'),
                'message': _('Rule has been activated. You can now run it using "Apply Live Now" or let the scheduler run it.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_disable_rule(self):
        """Disable an active rule and set it back to draft."""
        self._ensure_role_admin()
        for rule in self:
            rule.write({'state': 'draft'})
            self.env['hr.auto.role.log'].sudo()._log_security_event(
                target_label=_('Rule Lifecycle: %s', rule.name),
                old_state=_('Active'),
                new_state=_('Draft'),
                action='revoked',
                source='rule',
                rule_id=rule.id,
                rule_name=rule.name,
                details=_('Disabled Rule "%s" (returned to Draft).', rule.name),
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Rule Disabled'),
                'message': _('Rule status set back to Draft. Scheduler and triggers will ignore this rule.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_run_now(self):
        self._ensure_role_admin()
        total_g = total_r = would_g = would_r = 0
        for rule in self:
            if rule.state != 'active':
                raise UserError(_("Activate the rule first (button 'Activate Rule')."))
            res = rule._sync_rule(source='manual')
            total_g += res.get('granted', 0)
            total_r += res.get('revoked', 0)
            would_g += res.get('would_grant', 0)
            would_r += res.get('would_revoke', 0)

        if any(self.mapped('dry_run')):
            msg = _("Dry run completed: %d role(s) would be granted, %d revoked.", would_g, would_r)
        else:
            msg = _("Execution completed: %d role(s) granted, %d revoked.", total_g, total_r)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Rule Execution Completed'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_view_grants(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Auto-granted Roles: %s', self.name),
            'res_model': 'hr.auto.role.grant',
            'view_mode': 'list',
            'domain': [('rule_id', '=', self.id)],
            'context': {'default_rule_id': self.id},
        }

    def action_view_logs(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Activity Logs: %s', self.name),
            'res_model': 'hr.auto.role.log',
            'view_mode': 'list',
            'domain': [('rule_id', '=', self.id)],
            'context': {'default_rule_id': self.id},
        }
