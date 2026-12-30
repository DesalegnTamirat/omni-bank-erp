# -*- coding: utf-8 -*-
import html
from odoo import api, fields, models, _
from odoo.exceptions import UserError

MODEL_ASSESSMENT = 'competency.assessment'
MODEL_ASSESSMENT_LINE = 'competency.assessment.line'
MODEL_ASSESSMENT_CYCLE = 'competency.assessment.cycle'
MODEL_ROLE_MAPPING = 'competency.role.mapping'
MODEL_HR_EMPLOYEE = 'hr.employee'
MODEL_HR_DEPARTMENT = 'hr.department'
MODEL_HR_JOB = 'hr.job'
MODEL_OPERATING_UNIT = 'operating.unit'

GROUP_COMPETENCY_ADMIN = 'competency_management.group_competency_admin'
ACTION_WINDOW_TYPE = 'ir.actions.act_window'
ORDER_ID_DESC = 'id desc'
DATE_DISPLAY_FORMAT = '%b %d, %Y'
DEPT_OU_FIELD = 'department_id.operating_unit_id'
JOB_POSITION_ID_FIELD = 'job_position_id.id'
TNA_REPORT_VIEW_MODE = 'list,graph,pivot,form'
TNA_REPORT_VIEW_REFS = (
    ('competency_management.view_competency_assessment_line_report_list', 'list'),
    ('competency_management.view_competency_assessment_line_report_graph', 'graph'),
    ('competency_management.view_competency_assessment_line_report_pivot', 'pivot'),
    ('competency_management.view_competency_assessment_line_report_form', 'form'),
)


class CompetencyDashboard(models.TransientModel):
    """Executive & Employee Self-Service Competency Dashboard."""
    _name = 'competency.dashboard'
    _description = 'Executive & Employee Competency Dashboard'

    name = fields.Char(string='Dashboard Title', default='Bunna Bank Competency & Talent Capability Dashboard')

    # Selected Assessment Cycle for Dynamic Dashboard Filtering
    cycle_id = fields.Many2one(
        MODEL_ASSESSMENT_CYCLE, string='Select Assessment Cycle',
        default=lambda self: self._default_cycle_id(),
    )
    # Admin Filter & Role Access Flags
    filter_department_id = fields.Many2one(MODEL_HR_DEPARTMENT, string='Filter Department')
    is_admin_user = fields.Boolean(string='Is Admin User', compute='_compute_user_access')
    is_hr_admin = fields.Boolean(string='Is HR Admin', compute='_compute_user_access')
    is_supervisor_user = fields.Boolean(string='Is Supervisor User', compute='_compute_user_access')
    is_employee_only = fields.Boolean(string='Is Employee Only', compute='_compute_user_access')
    persona_role = fields.Selection([
        ('executive', 'Executive'),
        ('manager', 'Manager'),
        ('hrbp', 'HRBP'),
        ('employee', 'Employee'),
    ], string='Persona Role', compute='_compute_user_access')

    def _default_cycle_id(self):
        cycle_model = self.env[MODEL_ASSESSMENT_CYCLE].sudo()
        cycles = cycle_model.search([('active', '=', True)], order=ORDER_ID_DESC)
        open_cycles = cycles.filtered(lambda cycle: cycle.state == 'open')
        user = self.env.user
        if user.has_group(GROUP_COMPETENCY_ADMIN):
            return open_cycles[:1] or cycles[:1]
        employee = user.sudo().employee_id
        if employee:
            for cycle in open_cycles:
                if cycle._includes_employee(employee):
                    return cycle
            self.env.cr.execute(
                "SELECT DISTINCT cycle_id FROM competency_assessment WHERE employee_id = %s AND active = TRUE",
                (employee.id,),
            )
            assessed_cycle_ids = {row[0] for row in self.env.cr.fetchall()}
            for cycle in cycles:
                if cycle.id in assessed_cycle_ids:
                    return cycle
        return cycle_model.browse()

    @api.depends_context('uid')
    def _compute_user_access(self):
        user = self.env.user
        is_admin = user.has_group(GROUP_COMPETENCY_ADMIN)
        is_supervisor = user.is_competency_supervisor()
        has_reports = self.env[MODEL_HR_EMPLOYEE].search_count([('parent_id.user_id', '=', user.id)]) > 0

        if is_admin:
            default_role = 'executive'
        elif is_supervisor and has_reports:
            default_role = 'manager'
        elif is_supervisor:
            default_role = 'hrbp'
        else:
            default_role = 'employee'

        for rec in self:
            rec.is_hr_admin = is_admin
            rec.is_admin_user = is_admin
            rec.is_supervisor_user = is_supervisor or is_admin
            rec.is_employee_only = not (is_admin or is_supervisor)
            if not rec.persona_role:
                rec.persona_role = default_role

    def _validate_self_assessment_context(self):
        """Validate that the current user has an employee record and an eligible open cycle."""
        user = self.env.user
        emp = user.employee_id
        if not emp:
            raise UserError(_("No employee record found for user %s.") % user.name)

        cycle = self.cycle_id or self._default_cycle_id()
        if not cycle:
            raise UserError(_('There is currently no open Assessment Cycle for you. Please contact HR.'))
        if cycle.state != 'open' or not cycle.active:
            raise UserError(_('Select an open Assessment Cycle before starting your self-assessment.'))
        if not cycle.sudo()._includes_employee(emp):
            raise UserError(_('You are not included in the selected Assessment Cycle.'))
        return user, emp, cycle

    def action_start_self_assessment(self):
        """Action: Create or open self-assessment for current employee."""
        self.ensure_one()
        user, emp, cycle = self._validate_self_assessment_context()

        existing = self.env[MODEL_ASSESSMENT].search([
            ('employee_id', '=', emp.id),
            ('cycle_id', '=', cycle.id),
            ('assessment_type', '=', 'self')
        ], limit=1)

        if existing:
            res_id = existing.id
        else:
            new_asm = self.env[MODEL_ASSESSMENT].create({
                'employee_id': emp.id,
                'cycle_id': cycle.id,
                'assessment_type': 'self',
                'assessor_id': user.id,
                'state': 'draft',
            })
            res_id = new_asm.id

        return {
            'type': ACTION_WINDOW_TYPE,
            'name': 'My Self-Assessment',
            'res_model': MODEL_ASSESSMENT,
            'res_id': res_id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_print_my_report(self):
        self.ensure_one()
        if self.latest_assessment_id:
            return self.env.ref('competency_management.action_report_competency_assessment_individual').report_action(self.latest_assessment_id)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('No Assessment Available'),
                'message': _('Complete your assessment first to generate a PDF profile report.'),
                'type': 'warning',
            }
        }

    def action_view_my_gap_chart(self):
        """Action: Open graph/pivot view of employee's competency gaps."""
        self.ensure_one()
        emp = self.env.user.employee_id
        domain = [('assessment_id.employee_id', '=', emp.id)] if emp else []
        return {
            'type': ACTION_WINDOW_TYPE,
            'name': 'My Competency Gap Graph & Breakdown',
            'res_model': MODEL_ASSESSMENT_LINE,
            'view_mode': 'graph,pivot,list',
            'domain': domain,
            'target': 'current',
        }

    @api.model
    def _build_tna_lines_action(self, name, domain, ctx, include_search_view=False):
        """Build an act_window dictionary for TNA assessment line reports."""
        action = {
            'type': ACTION_WINDOW_TYPE,
            'name': name,
            'res_model': MODEL_ASSESSMENT_LINE,
            'views': [(self.env.ref(xml_id).id, view_type) for xml_id, view_type in TNA_REPORT_VIEW_REFS],
            'view_mode': TNA_REPORT_VIEW_MODE,
            'domain': domain,
            'context': ctx,
            'target': 'current',
        }
        if include_search_view:
            action['search_view_id'] = [
                self.env.ref('competency_management.view_competency_assessment_line_report_search').id,
                'search',
            ]
        return action

    def _open_tna_status_analytics(self, name, status_value, filter_key):
        """Open detailed TNA Analytics pre-filtered for a specific achievement status."""
        self.ensure_one()
        ctx = dict(self.env.context)
        ctx['search_default_filter_primary_reporting'] = 1
        ctx[filter_key] = 1
        ctx['create'] = False
        ctx['edit'] = False
        ctx['delete'] = False
        domain = [('is_primary_reporting_line', '=', True), ('achievement_status', '=', status_value)]
        if self.cycle_id:
            domain.append(('cycle_id', '=', self.cycle_id.id))
        return self._build_tna_lines_action(name, domain, ctx)

    def action_open_tna_analytics_below(self):
        """Open detailed TNA Analytics pre-filtered for Underqualified (Below Target)."""
        return self._open_tna_status_analytics(
            'Underqualified Competency Lines (Training Needed)',
            'below',
            'search_default_filter_below',
        )

    def action_open_tna_analytics_meets(self):
        """Open detailed TNA Analytics pre-filtered for Fit / Qualified."""
        return self._open_tna_status_analytics(
            'Fit / Qualified Competency Lines',
            'meets',
            'search_default_filter_meets',
        )

    def action_open_tna_analytics_exceeds(self):
        """Open detailed TNA Analytics pre-filtered for Overqualified."""
        return self._open_tna_status_analytics(
            'Overqualified Competency Lines',
            'exceeds',
            'search_default_filter_exceeds',
        )

    def action_employee_primary_action(self):
        """Contextual single primary action button for Employee hero area."""
        self.ensure_one()
        user, emp, cycle = self._validate_self_assessment_context()
        asm = self.env[MODEL_ASSESSMENT].search([
            ('employee_id', '=', emp.id),
            ('cycle_id', '=', cycle.id)
        ], limit=1)

        if not asm:
            asm = self.env[MODEL_ASSESSMENT].create({
                'employee_id': emp.id,
                'cycle_id': cycle.id,
                'assessment_type': 'self',
                'assessor_id': user.id,
            })

        return {
            'type': ACTION_WINDOW_TYPE,
            'name': _('My Competency Assessment'),
            'res_model': MODEL_ASSESSMENT,
            'res_id': asm.id,
            'views': [[False, 'form']],
            'view_mode': 'form',
            'target': 'current',
        }

    @api.model
    def _resolve_cycle_and_scope_from_domain(self, cycle_id, asm_domain):
        """Extract cycle_id and optional employee_id tuple from an assessment domain."""
        cid = cycle_id
        scoped_emp_ids = None
        for item in (asm_domain or []):
            if not isinstance(item, (list, tuple)) or len(item) != 3:
                continue
            if not cid and item[0] == 'cycle_id' and item[1] == '=':
                cid = item[2]
            elif scoped_emp_ids is None and item[0] == 'employee_id' and item[1] == 'in':
                scoped_emp_ids = tuple(item[2])
        return cid, scoped_emp_ids

    @api.model
    def _get_fully_assessed_employee_ids(self, cycle_id=False, asm_domain=None):
        """Return the set of employee IDs where every assessment assigned to them in this cycle
        is in a non-draft state (i.e. all raters have submitted).
        Uses a single SQL GROUP BY/HAVING query instead of loading all assessment rows into memory.
        """
        if not cycle_id and not asm_domain:
            return set()

        cid, scoped_emp_ids = self._resolve_cycle_and_scope_from_domain(cycle_id, asm_domain)
        if not cid or (scoped_emp_ids is not None and not scoped_emp_ids):
            return set()

        where_clauses = ["cycle_id = %s", "active = true"]
        params = [cid]
        if scoped_emp_ids:
            where_clauses.append("employee_id IN %s")
            params.append(scoped_emp_ids)

        query = f"""
            SELECT employee_id
            FROM competency_assessment
            WHERE {' AND '.join(where_clauses)}
            GROUP BY employee_id
            HAVING COUNT(CASE WHEN state = 'draft' THEN 1 END) = 0
        """
        self.env.cr.execute(query, params)
        return {row[0] for row in self.env.cr.fetchall()}

    def action_open_tna_analytics_all(self):
        """Open full TNA Analytics and Assessment Line Report grouped by employee."""
        self.ensure_one()
        ctx = dict(self.env.context)
        ctx['search_default_group_by_employee'] = 1
        ctx['search_default_filter_primary_reporting'] = 1
        ctx['create'] = False
        ctx['edit'] = False
        ctx['delete'] = False
        domain = [('is_primary_reporting_line', '=', True), '|', ('weighted_current_level', '>', 0), ('achievement_status', '!=', False)]
        if self.cycle_id:
            domain.append(('cycle_id', '=', self.cycle_id.id))
            fully_assessed_ids = self._get_fully_assessed_employee_ids(cycle_id=self.cycle_id.id)
            domain.append(('employee_id', 'in', list(fully_assessed_ids)))
        return self._build_tna_lines_action(
            'Assessed Employees Competency Reporting', domain, ctx, include_search_view=True
        )

    @api.model
    def action_open_assessed_employees(self, cycle_id=False, department_id=False, operating_unit_id=False):
        """Open Assessed Employees Competency Reporting, strictly scoped to employees
        where all assigned evaluations are submitted."""
        domain = [('is_primary_reporting_line', '=', True), '|', ('weighted_current_level', '>', 0), ('achievement_status', '!=', False)]
        if cycle_id:
            domain.append(('cycle_id', '=', int(cycle_id)))
            fully_assessed_ids = self._get_fully_assessed_employee_ids(cycle_id=int(cycle_id))
            domain.append(('employee_id', 'in', list(fully_assessed_ids)))
        if department_id:
            domain.append(('department_id', '=', int(department_id)))
        if operating_unit_id:
            ou_emp_ids = self.env[MODEL_HR_EMPLOYEE].sudo().search(
                self._ou_employee_domain(int(operating_unit_id))
            ).ids
            domain.append(('employee_id', 'in', ou_emp_ids))
        ctx = {
            'search_default_group_by_employee': 1,
            'search_default_filter_primary_reporting': 1,
            'create': False,
            'edit': False,
            'delete': False,
        }
        return self._build_tna_lines_action(
            'Assessed Employees Competency Reporting', domain, ctx, include_search_view=True
        )

    @api.model
    def _ou_employee_domain(self, ou_target):
        """Return employee domain matching either single operating unit ID or list of IDs."""
        op = 'in' if isinstance(ou_target, (list, tuple, set)) else '='
        val = list(ou_target) if isinstance(ou_target, (list, tuple, set)) else ou_target
        return ['|', ('default_operating_unit_id', op, val), (DEPT_OU_FIELD, op, val)]

    @api.model
    def _get_non_admin_ou_ids(self):
        """Return operating unit IDs assigned to the current user if not an admin."""
        user = self.env.user
        if user.has_group(GROUP_COMPETENCY_ADMIN):
            return []
        if getattr(user, 'assigned_operating_unit_ids', False):
            return user.assigned_operating_unit_ids.ids
        if getattr(user, 'operating_unit_ids', False):
            return user.operating_unit_ids.ids
        return []

    @api.model
    def _get_ceo_employee_ids(self):
        """Return IDs of active CEO / Acting CEO employees (naturally have no supervisor)."""
        self.env.cr.execute("""
            SELECT e.id
            FROM hr_employee e
            JOIN hr_job j ON j.id = e.job_position
            WHERE e.active = true
              AND LOWER(TRIM(COALESCE(j.name->>'en_US', ''))) IN (
                  'chief executive officer',
                  'acting chief executive officer',
                  'ceo'
              )
        """)
        return [r[0] for r in self.env.cr.fetchall()]

    @api.model
    def _get_unmapped_active_job_ids(self, employee_ids=None):
        """Return IDs of active job positions that have >= 1 active employee (hr_version.job_id) and no approved role mapping."""
        if employee_ids is not None:
            if not employee_ids:
                return []
            self.env.cr.execute("""
                SELECT DISTINCT v.job_id
                FROM hr_version v
                JOIN hr_employee e ON e.id = v.employee_id
                JOIN hr_job j ON j.id = v.job_id
                LEFT JOIN competency_role_mapping m
                  ON m.job_position_id = v.job_id
                 AND m.state = 'approved'
                WHERE v.active = true
                  AND e.active = true
                  AND j.active = true
                  AND v.job_id IS NOT NULL
                  AND e.id = ANY(%s)
                  AND m.id IS NULL
            """, (list(employee_ids),))
        else:
            self.env.cr.execute("""
                SELECT DISTINCT v.job_id
                FROM hr_version v
                JOIN hr_employee e ON e.id = v.employee_id
                JOIN hr_job j ON j.id = v.job_id
                LEFT JOIN competency_role_mapping m
                  ON m.job_position_id = v.job_id
                 AND m.state = 'approved'
                WHERE v.active = true
                  AND e.active = true
                  AND j.active = true
                  AND v.job_id IS NOT NULL
                  AND m.id IS NULL
            """)
        return [r[0] for r in self.env.cr.fetchall()]

    @api.model
    def action_open_unmapped_positions(self):
        """Open list of job positions with active employees that do not have an approved competency role mapping."""
        user_ou_ids = self._get_non_admin_ou_ids()
        if user_ou_ids:
            ou_employee_ids = self.env[MODEL_HR_EMPLOYEE].sudo().search(self._ou_employee_domain(user_ou_ids)).ids
            unmapped_job_ids = self._get_unmapped_active_job_ids(ou_employee_ids)
        else:
            unmapped_job_ids = self._get_unmapped_active_job_ids()

        return {
            'type': ACTION_WINDOW_TYPE,
            'name': _('Unmapped Job Positions (Active Employees Only)'),
            'res_model': MODEL_HR_JOB,
            'views': [[False, 'list'], [False, 'kanban'], [False, 'form']],
            'view_mode': 'list,kanban,form',
            'domain': [('id', 'in', unmapped_job_ids)],
            'target': 'current',
        }

    @api.model
    def action_open_missing_supervisors(self):
        """Open list of active employees missing an assigned supervisor (excluding the CEO)."""
        user_ou_ids = self._get_non_admin_ou_ids()
        ceo_ids = self._get_ceo_employee_ids()
        domain = [('active', '=', True), ('parent_id', '=', False)]
        if ceo_ids:
            domain.append(('id', 'not in', ceo_ids))
        if user_ou_ids:
            domain.extend(self._ou_employee_domain(user_ou_ids))

        return {
            'type': ACTION_WINDOW_TYPE,
            'name': _('Employees Missing Assigned Supervisor'),
            'res_model': MODEL_HR_EMPLOYEE,
            'views': [[False, 'list'], [False, 'kanban'], [False, 'form']],
            'view_mode': 'list,kanban,form',
            'domain': domain,
            'target': 'current',
        }

    @api.model
    def action_open_matrix_config(self):
        """Action: Open Proficiency Matrix Settings configuration form."""
        config = self.env['competency.matrix.config'].get_active_config()
        view_id = self.env.ref('competency_management.view_competency_matrix_config_form').id
        return {
            'type': ACTION_WINDOW_TYPE,
            'name': _('Competency Proficiency Matrix Configuration'),
            'res_model': 'competency.matrix.config',
            'res_id': config.id,
            'view_mode': 'form',
            'views': [(view_id, 'form')],
            'target': 'current',
        }

    def action_open_dashboard(self):
        """Action method to open the dashboard Singleton form view or client action."""
        return {
            'type': 'ir.actions.client',
            'tag': 'competency_dashboard_action',
            'name': 'Competency & TNA Dashboard',
        }

    @api.model
    def _extract_assessed_level(self, line, prefer_current=False):
        """Extract integer assessed level from a competency assessment line."""
        if prefer_current:
            if line.current_level and str(line.current_level).isdigit():
                return int(line.current_level)
            return int(round(line.weighted_current_level)) if line.weighted_current_level else 0
        if line.weighted_current_level:
            return int(round(line.weighted_current_level))
        if line.current_level and str(line.current_level).isdigit():
            return int(line.current_level)
        return 0

    @api.model
    def _get_emp_operating_unit(self, emp, user):
        """Resolve the effective operating unit record for an employee or user."""
        emp_ou = False
        if emp:
            emp_ou = getattr(emp, 'default_operating_unit_id', False) or getattr(emp.department_id, 'operating_unit_id', False)
        if not emp_ou and user.default_operating_unit_id:
            emp_ou = user.default_operating_unit_id
        return emp_ou

    @api.model
    def _get_viewer_access_context(self, user, emp):
        """Compute role and leadership flags for the current dashboard viewer."""
        is_admin = bool(self.env.user.has_group(GROUP_COMPETENCY_ADMIN))

        managed_depts = self.env[MODEL_HR_DEPARTMENT].sudo().browse()
        if emp:
            managed_depts = self.env[MODEL_HR_DEPARTMENT].sudo().search([('manager_id', '=', emp.id)])
            if not managed_depts and emp.department_id and emp.department_id.manager_id.id == emp.id:
                managed_depts = emp.department_id
        is_dept_manager = bool(managed_depts)

        has_subordinates = bool(emp and self.env[MODEL_HR_EMPLOYEE].sudo().search_count([('parent_id', '=', emp.id)]) > 0)
        is_supervisor = bool(
            user.is_competency_supervisor()
            or (emp and bool(emp.child_ids))
            or has_subordinates
            or is_dept_manager
        )

        emp_ou = self._get_emp_operating_unit(emp, user)
        is_ou_leader = False
        if emp and emp_ou and emp_ou.manager_id and emp_ou.manager_id.id == emp.id:
            has_superior_in_ou = bool(
                (emp.parent_id and (emp.parent_id.default_operating_unit_id == emp_ou or emp.parent_id.department_id.operating_unit_id == emp_ou))
                or (emp.coach_id and (emp.coach_id.default_operating_unit_id == emp_ou or emp.coach_id.department_id.operating_unit_id == emp_ou))
            )
            is_ou_leader = not has_superior_in_ou

        return {
            'is_admin': is_admin,
            'is_dept_manager': is_dept_manager,
            'managed_depts': managed_depts,
            'is_supervisor': is_supervisor,
            'emp_ou': emp_ou,
            'is_ou_leader': is_ou_leader,
        }

    @api.model
    def _get_admin_departments(self, operating_unit_id):
        """Return department options for an admin, optionally filtered by operating unit."""
        if not operating_unit_id:
            return self.env[MODEL_HR_DEPARTMENT].sudo().search_read([], ['id', 'name'], order='name asc')
        ou_id_int = int(operating_unit_id)
        direct_depts = self.env[MODEL_HR_DEPARTMENT].sudo().search([
            '|', ('operating_unit_id', '=', ou_id_int),
            ('operating_unit', '=', ou_id_int)
        ])
        ou_emps = self.env[MODEL_HR_EMPLOYEE].sudo().search(self._ou_employee_domain(ou_id_int))
        dept_pool = (direct_depts | ou_emps.mapped('department_id')).filtered(lambda d: d.id)
        return [{'id': d.id, 'name': d.name} for d in dept_pool.sorted(key=lambda d: d.name or '')]

    @api.model
    def _get_admin_operating_units(self, dept_id_int):
        """Return operating unit options for an admin, optionally filtered by department."""
        if not dept_id_int:
            return self.env[MODEL_OPERATING_UNIT].sudo().search_read([], ['id', 'name'], order='name asc')
        dept_rec = self.env[MODEL_HR_DEPARTMENT].sudo().browse(dept_id_int)
        ou_direct = self.env[MODEL_OPERATING_UNIT].sudo().search([('department', '=', dept_id_int)])
        ou_from_dept = dept_rec.operating_unit_id | dept_rec.operating_unit
        dept_emps = self.env[MODEL_HR_EMPLOYEE].sudo().search([('department_id', '=', dept_id_int)])
        allowed_ous = (ou_direct | ou_from_dept | dept_emps.mapped('default_operating_unit_id')).filtered(lambda u: u.id)
        return [{'id': u.id, 'name': u.name} for u in allowed_ous.sorted(key=lambda u: u.name or '')]

    @api.model
    def _get_dept_manager_operating_units(self, managed_depts):
        """Return operating units associated with a department manager's departments."""
        ou_direct = self.env[MODEL_OPERATING_UNIT].sudo().search([('department', 'in', managed_depts.ids)])
        ou_from_dept = managed_depts.mapped('operating_unit_id')
        dept_emps = self.env[MODEL_HR_EMPLOYEE].sudo().search([('department_id', 'in', managed_depts.ids)])
        allowed_ous = (ou_direct | ou_from_dept | dept_emps.mapped('default_operating_unit_id')).filtered(lambda u: u.id)
        return [{'id': u.id, 'name': u.name} for u in allowed_ous]

    @api.model
    def _resolve_scope_filters(self, emp, access_ctx, department_id, operating_unit_id):
        """Resolve persona, filter readonly flags, and allowed department/OU dropdown options."""
        managed_depts = access_ctx['managed_depts']
        emp_ou = access_ctx['emp_ou']

        if access_ctx['is_admin']:
            is_dept_readonly = False
            is_ou_readonly = False
            persona = 'executive'
            dept_id_int = int(department_id) if department_id else False
            all_departments = self._get_admin_departments(operating_unit_id)
            all_operating_units = self._get_admin_operating_units(dept_id_int)
        elif access_ctx['is_dept_manager']:
            is_dept_readonly = True
            is_ou_readonly = False
            persona = 'manager'
            department_id = managed_depts[:1].id
            all_departments = [{'id': d.id, 'name': d.name} for d in managed_depts]
            all_operating_units = self._get_dept_manager_operating_units(managed_depts)
        elif access_ctx['is_ou_leader'] and emp_ou:
            is_dept_readonly = False
            is_ou_readonly = True
            persona = 'manager'
            operating_unit_id = emp_ou.id
            all_operating_units = [{'id': emp_ou.id, 'name': emp_ou.name}]
            ou_emps = self.env[MODEL_HR_EMPLOYEE].sudo().search(self._ou_employee_domain(emp_ou.id))
            ou_depts = ou_emps.mapped('department_id').filtered(lambda d: d.id)
            all_departments = [{'id': d.id, 'name': d.name} for d in ou_depts]
        else:
            is_dept_readonly = True
            is_ou_readonly = True
            persona = 'manager' if access_ctx['is_supervisor'] else 'employee'
            user_dept = emp.department_id if emp else False
            department_id = user_dept.id if user_dept else False
            all_departments = [{'id': user_dept.id, 'name': user_dept.name}] if user_dept else []
            operating_unit_id = emp_ou.id if emp_ou else False
            all_operating_units = [{'id': emp_ou.id, 'name': emp_ou.name}] if emp_ou else []

        if operating_unit_id and int(operating_unit_id) not in [u['id'] for u in all_operating_units]:
            operating_unit_id = False

        return {
            'persona': persona,
            'is_dept_readonly': is_dept_readonly,
            'is_ou_readonly': is_ou_readonly,
            'department_id': department_id,
            'operating_unit_id': operating_unit_id,
            'all_departments': all_departments,
            'all_operating_units': all_operating_units,
        }

    @api.model
    def _filter_non_admin_cycles(self, available_cycles, user, emp, access_ctx):
        """Restrict cycles to those relevant to the viewer or their managed employees."""
        visible_employee_ids = {emp.id} if emp else set()
        if emp and access_ctx['is_supervisor']:
            visible_employee_ids.update(self.env[MODEL_HR_EMPLOYEE].sudo().search([
                '|', ('parent_id', '=', emp.id), ('coach_id', '=', emp.id)
            ]).ids)
            if access_ctx['is_dept_manager'] and access_ctx['managed_depts']:
                visible_employee_ids.update(self.env[MODEL_HR_EMPLOYEE].sudo().search([
                    ('department_id', 'in', access_ctx['managed_depts'].ids)
                ]).ids)
            elif access_ctx['is_ou_leader'] and access_ctx['emp_ou']:
                visible_employee_ids.update(self.env[MODEL_HR_EMPLOYEE].sudo().search(
                    self._ou_employee_domain(access_ctx['emp_ou'].id)
                ).ids)

        self.env.cr.execute("""
            SELECT DISTINCT cycle_id
            FROM competency_assessment
            WHERE (assessor_id = %s OR employee_id = ANY(%s))
              AND active = TRUE
        """, (user.id, list(visible_employee_ids) or [0]))
        assigned_cycle_ids = {row[0] for row in self.env.cr.fetchall()}

        return available_cycles.filtered(
            lambda c: c.id in assigned_cycle_ids or (
                c.state == 'open' and bool(visible_employee_ids) and (
                    not c.is_targeted or bool(visible_employee_ids.intersection(c.scoped_employee_ids.ids))
                )
            )
        )

    @api.model
    def _build_active_cycle_info(self, open_cycle):
        """Build campaign banner metadata for the active open cycle."""
        if not open_cycle:
            return {'has_active': False}
        p_start = open_cycle.period_start.strftime(DATE_DISPLAY_FORMAT) if open_cycle.period_start else 'N/A'
        p_end = open_cycle.period_end.strftime(DATE_DISPLAY_FORMAT) if open_cycle.period_end else 'N/A'
        deadline = open_cycle.assessment_deadline.strftime(DATE_DISPLAY_FORMAT) if open_cycle.assessment_deadline else 'N/A'
        today = fields.Date.context_today(self)
        is_deadline_passed = bool(open_cycle.assessment_deadline and today > open_cycle.assessment_deadline)
        return {
            'has_active': True,
            'id': open_cycle.id,
            'name': open_cycle.name,
            'state': open_cycle.state,
            'is_targeted': open_cycle.is_targeted,
            'participant_count': open_cycle.scope_employee_count,
            'is_deadline_passed': is_deadline_passed,
            'state_label': 'Deadline Passed' if is_deadline_passed else 'Open for Submissions',
            'period_start': p_start,
            'period_end': p_end,
            'deadline': deadline,
        }

    @api.model
    def _get_viewer_cycles(self, user, emp, access_ctx, cycle_id):
        """Return available cycles, selected cycle, banner info, and cycle selector payload."""
        cycle_model = self.env[MODEL_ASSESSMENT_CYCLE].sudo()
        available_cycles = cycle_model.search([('active', '=', True)], order=ORDER_ID_DESC)
        if not access_ctx['is_admin']:
            available_cycles = self._filter_non_admin_cycles(available_cycles, user, emp, access_ctx)

        selected_id = int(cycle_id) if cycle_id else False
        selected = available_cycles.filtered(lambda c: c.id == selected_id)[:1] if selected_id else cycle_model.browse()
        open_cycles = available_cycles.filtered(lambda c: c.state == 'open')
        cycle = selected or open_cycles[:1] or available_cycles[:1]

        open_cycle = cycle if cycle and cycle.state == 'open' else open_cycles[:1]
        active_cycle_info = self._build_active_cycle_info(open_cycle)
        all_cycles = [{
            'id': c.id,
            'name': c.name,
            'state': c.state,
            'assessment_deadline': str(c.assessment_deadline) if c.assessment_deadline else False,
            'is_targeted': c.is_targeted,
        } for c in available_cycles]
        return cycle, active_cycle_info, all_cycles

    @api.model
    def _build_assessment_domains(self, cycle, emp, access_ctx, persona, department_id, operating_unit_id):
        """Build assessment line and assessment domains scoped to viewer permissions and filters."""
        line_domain = [('cycle_id', '=', cycle.id if cycle else 0)]
        asm_domain = [('cycle_id', '=', cycle.id if cycle else 0)]

        subordinate_emp_ids = []
        if emp and access_ctx['is_supervisor']:
            subordinate_emp_ids = self.env[MODEL_HR_EMPLOYEE].sudo().search([
                '|', ('parent_id', '=', emp.id),
                ('coach_id', '=', emp.id)
            ]).ids

        scoped_emp_ids = False
        if persona == 'employee' and emp:
            scoped_emp_ids = [emp.id]
        elif persona == 'manager' and emp:
            if access_ctx['is_dept_manager'] and access_ctx['managed_depts']:
                dept_emp_ids = self.env[MODEL_HR_EMPLOYEE].sudo().search([
                    ('department_id', 'in', access_ctx['managed_depts'].ids)
                ]).ids
                scoped_emp_ids = list(set(subordinate_emp_ids + dept_emp_ids + [emp.id]))
            elif access_ctx['is_ou_leader'] and access_ctx['emp_ou']:
                ou_emp_ids = self.env[MODEL_HR_EMPLOYEE].sudo().search(
                    self._ou_employee_domain(access_ctx['emp_ou'].id)
                ).ids
                scoped_emp_ids = list(set(subordinate_emp_ids + ou_emp_ids + [emp.id]))
            else:
                # Subordinate coach: only their direct/indirect subordinates and themselves.
                # Strictly prevents viewing OU total data, department peers, or their boss's assessment data.
                scoped_emp_ids = list(set(subordinate_emp_ids + [emp.id]))

        if scoped_emp_ids:
            line_domain.append(('employee_id', 'in', scoped_emp_ids))
            asm_domain.append(('employee_id', 'in', scoped_emp_ids))

        is_admin = access_ctx['is_admin']
        is_dept_manager = access_ctx['is_dept_manager']
        if department_id and (is_admin or (is_dept_manager and len(access_ctx['managed_depts']) > 1) or access_ctx['is_ou_leader']):
            line_domain.append(('department_id', 'child_of', int(department_id)))
            asm_domain.append(('department_id', 'child_of', int(department_id)))

        if operating_unit_id and (is_admin or is_dept_manager):
            ou_emp_ids = self.env[MODEL_HR_EMPLOYEE].sudo().search(
                self._ou_employee_domain(int(operating_unit_id))
            ).ids
            line_domain.append(('employee_id', 'in', ou_emp_ids))
            asm_domain.append(('employee_id', 'in', ou_emp_ids))

        return line_domain, asm_domain

    @api.model
    def _get_cycle_kpi_metrics(self, fully_assessed_emp_ids, cycle_id_val, dept_filter_val):
        """Aggregate cycle-level KPI counts and averages via a single SQL query."""
        defaults = {
            'asms_total': 0,
            'below_cnt': 0, 'meets_cnt': 0, 'exceeds_cnt': 0,
            'core_avg': 0.0, 'lead_avg': 0.0, 'tech_avg': 0.0, 'bank_avg': 0.0,
            'core_below': 0, 'lead_below': 0, 'tech_below': 0,
            'core_meets': 0, 'lead_meets': 0, 'tech_meets': 0,
            'core_exceeds': 0, 'lead_exceeds': 0, 'tech_exceeds': 0,
            'has_real_data': False,
        }
        if not fully_assessed_emp_ids:
            return defaults

        asms_total = len(fully_assessed_emp_ids)
        extra_filter = ""
        params = [cycle_id_val, tuple(fully_assessed_emp_ids)]
        if dept_filter_val:
            extra_filter += " AND department_id = %s"
            params.append(dept_filter_val)

        self.env.cr.execute(f"""
            SELECT
                COUNT(CASE WHEN achievement_status = 'below' THEN 1 END)      AS below_cnt,
                COUNT(CASE WHEN achievement_status = 'meets' THEN 1 END)       AS meets_cnt,
                COUNT(CASE WHEN achievement_status = 'exceeds' THEN 1 END)     AS exceeds_cnt,
                ROUND(AVG(CASE WHEN pillar = 'core'       THEN gap END)::numeric, 2) AS core_avg,
                ROUND(AVG(CASE WHEN pillar = 'leadership' THEN gap END)::numeric, 2) AS lead_avg,
                ROUND(AVG(CASE WHEN pillar = 'technical'  THEN gap END)::numeric, 2) AS tech_avg,
                ROUND(AVG(gap)::numeric, 2)                                    AS bank_avg,
                COUNT(*)                                                        AS total_lines,
                COUNT(CASE WHEN pillar = 'core' AND achievement_status = 'below' THEN 1 END) AS core_below,
                COUNT(CASE WHEN pillar = 'leadership' AND achievement_status = 'below' THEN 1 END) AS lead_below,
                COUNT(CASE WHEN pillar = 'technical' AND achievement_status = 'below' THEN 1 END) AS tech_below,
                COUNT(CASE WHEN pillar = 'core' AND achievement_status = 'meets' THEN 1 END) AS core_meets,
                COUNT(CASE WHEN pillar = 'leadership' AND achievement_status = 'meets' THEN 1 END) AS lead_meets,
                COUNT(CASE WHEN pillar = 'technical' AND achievement_status = 'meets' THEN 1 END) AS tech_meets,
                COUNT(CASE WHEN pillar = 'core' AND achievement_status = 'exceeds' THEN 1 END) AS core_exceeds,
                COUNT(CASE WHEN pillar = 'leadership' AND achievement_status = 'exceeds' THEN 1 END) AS lead_exceeds,
                COUNT(CASE WHEN pillar = 'technical' AND achievement_status = 'exceeds' THEN 1 END) AS tech_exceeds
            FROM competency_assessment_line
            WHERE cycle_id = %s
              AND employee_id IN %s
              AND is_primary_reporting_line = true
              AND active = true
              AND (weighted_current_level > 0 OR achievement_status IS NOT NULL)
              {extra_filter}
        """, params)

        row = self.env.cr.fetchone()
        if not row:
            defaults['asms_total'] = asms_total
            return defaults

        (below_cnt, meets_cnt, exceeds_cnt, core_avg, lead_avg, tech_avg, bank_avg, _total,
         core_below, lead_below, tech_below,
         core_meets, lead_meets, tech_meets,
         core_exceeds, lead_exceeds, tech_exceeds) = row
        return {
            'asms_total': asms_total,
            'below_cnt': below_cnt or 0,
            'meets_cnt': meets_cnt or 0,
            'exceeds_cnt': exceeds_cnt or 0,
            'core_avg': float(core_avg or 0.0),
            'lead_avg': float(lead_avg or 0.0),
            'tech_avg': float(tech_avg or 0.0),
            'bank_avg': float(bank_avg or 0.0),
            'core_below': core_below or 0,
            'lead_below': lead_below or 0,
            'tech_below': tech_below or 0,
            'core_meets': core_meets or 0,
            'lead_meets': lead_meets or 0,
            'tech_meets': tech_meets or 0,
            'core_exceeds': core_exceeds or 0,
            'lead_exceeds': lead_exceeds or 0,
            'tech_exceeds': tech_exceeds or 0,
            'has_real_data': asms_total > 0,
        }

    @api.model
    def _get_data_quality_counts(self, operating_unit_id):
        """Return counts of unmapped job positions (with active employees only) and employees missing supervisors (excluding CEO)."""
        ceo_ids = set(self._get_ceo_employee_ids())
        if operating_unit_id:
            ou_employees = self.env[MODEL_HR_EMPLOYEE].sudo().search(
                self._ou_employee_domain([int(operating_unit_id)])
            )
            unmapped_cnt = len(self._get_unmapped_active_job_ids(ou_employees.ids))
            missing_sups_cnt = len(ou_employees.filtered(lambda e: e.active and not e.parent_id and e.id not in ceo_ids))
            return unmapped_cnt, missing_sups_cnt

        unmapped_cnt = len(self._get_unmapped_active_job_ids())
        sup_domain = [('active', '=', True), ('parent_id', '=', False)]
        if ceo_ids:
            sup_domain.append(('id', 'not in', list(ceo_ids)))
        missing_sups_cnt = self.env[MODEL_HR_EMPLOYEE].search_count(sup_domain)
        return unmapped_cnt, missing_sups_cnt

    @api.model
    def _get_personal_assessment(self, emp, cycle):
        """Return the primary personal assessment record for an employee in the selected cycle."""
        if not emp:
            return False
        asm_model = self.env[MODEL_ASSESSMENT].sudo()
        if cycle:
            my_asm = asm_model.search([
                ('employee_id', '=', emp.id),
                ('cycle_id', '=', cycle.id),
                ('assessment_type', '=', 'self')
            ], limit=1)
            if my_asm:
                return my_asm
            asms = asm_model.search([('employee_id', '=', emp.id), ('cycle_id', '=', cycle.id)])
            return max(asms, key=lambda a: len(a.line_ids)) if asms else False

        my_asm = asm_model.search([
            ('employee_id', '=', emp.id),
            ('assessment_type', '=', 'self')
        ], order=ORDER_ID_DESC, limit=1)
        if my_asm:
            return my_asm
        asms = asm_model.search([('employee_id', '=', emp.id)])
        return max(asms, key=lambda a: len(a.line_ids)) if asms else False

    @api.model
    def _get_employee_role_mapping(self, emp):
        """Resolve the most specific competency role mapping for an employee's job position."""
        if not emp:
            return False
        job_pos = getattr(emp, 'job_position', False) or emp.job_id
        if not job_pos:
            return False

        mapping_model = self.env[MODEL_ROLE_MAPPING].sudo()
        emp_ou = getattr(emp, 'default_operating_unit_id', False) or getattr(emp.department_id, 'operating_unit_id', False)
        search_domains = []
        if emp_ou:
            search_domains.append([
                ('job_position_id', '=', job_pos.id),
                ('state', '=', 'approved'),
                ('is_operating_unit_specific', '=', True),
                ('operating_unit_ids', 'in', [emp_ou.id]),
            ])
        search_domains.extend([
            [('job_position_id', '=', job_pos.id), ('state', '=', 'approved'), ('is_operating_unit_specific', '=', False)],
            [('job_position_id', '=', job_pos.id), ('state', '=', 'approved')],
            [('job_position_id', '=', job_pos.id)],
        ])
        for domain in search_domains:
            mapping = mapping_model.search(domain, order=ORDER_ID_DESC, limit=1)
            if mapping:
                return mapping
        return False

    @api.model
    def _get_assessed_levels_by_comp(self, emp, cycle):
        """Pre-fetch assessed levels keyed by competency ID for an employee in a cycle."""
        assessed_levels = {}
        if not emp:
            return assessed_levels

        line_model = self.env[MODEL_ASSESSMENT_LINE].sudo()
        if cycle:
            p_lines = line_model.search([
                ('employee_id', '=', emp.id),
                ('cycle_id', '=', cycle.id),
                ('is_primary_reporting_line', '=', True)
            ])
            for pl in p_lines:
                if pl.competency_id:
                    c_val = self._extract_assessed_level(pl)
                    if c_val > 0:
                        assessed_levels[pl.competency_id.id] = c_val

        asm_lines = line_model.search([('employee_id', '=', emp.id), ('cycle_id', '=', cycle.id if cycle else 0)])
        for al in asm_lines:
            if al.competency_id and al.competency_id.id not in assessed_levels:
                c_val = self._extract_assessed_level(al)
                if c_val > 0:
                    assessed_levels[al.competency_id.id] = c_val

        return assessed_levels

    @api.model
    def _get_personal_radar_data(self, emp, cycle, my_asm):
        """Build employee radar chart payload from role mapping and assessment lines."""
        radar_labels = []
        radar_assessed = []
        radar_required = []
        radar_pillars = []

        mapping = self._get_employee_role_mapping(emp)
        assessed_levels = self._get_assessed_levels_by_comp(emp, cycle)

        if mapping and mapping.line_ids:
            for mline in mapping.line_ids:
                if mline.competency_id and mline.competency_id.name not in radar_labels:
                    radar_labels.append(mline.competency_id.name)
                    m_req = getattr(mline, 'required_proficiency', False) or getattr(mline, 'required_level', False)
                    req = int(m_req) if m_req and str(m_req).isdigit() else 1
                    radar_required.append(req)
                    radar_assessed.append(assessed_levels.get(mline.competency_id.id, 0))
                    radar_pillars.append(mline.competency_id.pillar or 'core')

        if my_asm and my_asm.line_ids:
            for line in my_asm.line_ids:
                if line.competency_id and line.competency_id.name not in radar_labels:
                    radar_labels.append(line.competency_id.name)
                    c_val = assessed_levels.get(
                        line.competency_id.id,
                        self._extract_assessed_level(line, prefer_current=True),
                    )
                    r_val = int(line.required_level) if line.required_level and str(line.required_level).isdigit() else 1
                    radar_assessed.append(c_val)
                    radar_required.append(r_val)
                    radar_pillars.append(line.competency_id.pillar or 'core')

        return {
            # Real per-competency ratings only — never fabricate sample values here.
            # An empty payload means "no assessment recorded yet"; the widget must show
            # an explicit empty state rather than invented numbers.
            'has_data': bool(radar_labels),
            'labels': radar_labels,
            'assessed': radar_assessed,
            'required': radar_required,
            'pillars': radar_pillars,
        }

    @api.model
    def _get_personal_trend_data(self, emp):
        """Build multi-cycle trend history payload for the current employee."""
        trend_cycles = self.env[MODEL_ASSESSMENT_CYCLE].sudo().search([], order='id asc', limit=5)
        trend_labels = [c.name for c in trend_cycles]
        trend_values = []
        asm_model = self.env[MODEL_ASSESSMENT].sudo()
        emp_id = emp.id if emp else 0
        for c in trend_cycles:
            casm = asm_model.search([
                ('employee_id', '=', emp_id),
                ('cycle_id', '=', c.id),
                ('assessment_type', '=', 'self')
            ], limit=1)
            if not casm:
                casm = asm_model.search([
                    ('employee_id', '=', emp_id),
                    ('cycle_id', '=', c.id)
                ], limit=1)
            trend_values.append(casm.average_gap if casm else 0.0)
        return {'labels': trend_labels, 'data': trend_values}

    @api.model
    def _format_team_member_row(self, sub, sub_p_lines, sub_asms):
        """Format a single subordinate row for the manager team roster."""
        submitted_asms = [a for a in sub_asms if a.state != 'draft']
        is_sub_fully_assessed = bool(sub_asms and len(submitted_asms) == len(sub_asms))

        if is_sub_fully_assessed:
            status_str = _('Fully Assessed (%d/%d raters)') % (len(submitted_asms), len(sub_asms))
        elif submitted_asms:
            status_str = _('In Progress (%d/%d raters submitted)') % (len(submitted_asms), len(sub_asms))
        elif sub_asms:
            status_str = _('Pending (%d raters assigned)') % len(sub_asms)
        else:
            status_str = _('Not Started')

        top_gaps = sorted(
            [l for l in sub_p_lines if l.achievement_status == 'below'],
            key=lambda l: abs(l.gap or 0),
            reverse=True
        )[:2]
        if is_sub_fully_assessed and top_gaps:
            top_gaps_str = ", ".join([l.competency_id.name for l in top_gaps])
        elif is_sub_fully_assessed:
            top_gaps_str = 'Fit / Qualified'
        elif sub_asms:
            top_gaps_str = 'Awaiting Evaluation'
        else:
            top_gaps_str = 'Not Assigned'

        return {
            'id': sub.id,
            'name': sub.name,
            'job': sub.job_id.name if sub.job_id else 'N/A',
            'assessment_id': submitted_asms[0].id if submitted_asms else (sub_p_lines[0].assessment_id.id if sub_p_lines else False),
            'status': status_str,
            'top_gaps': top_gaps_str,
        }

    @api.model
    def _get_team_metrics(self, emp, cycle):
        """Compute team roster and average gap for a supervisor or manager."""
        if not emp:
            return [], 0.0

        subordinates = self.env[MODEL_HR_EMPLOYEE].sudo().search([
            '|', ('parent_id', '=', emp.id),
            ('coach_id', '=', emp.id)
        ])
        if not subordinates:
            return [], 0.0

        cycle_id_val = cycle.id if cycle else 0
        t_lines = self.env[MODEL_ASSESSMENT_LINE].sudo().search([
            ('employee_id', 'in', subordinates.ids),
            ('cycle_id', '=', cycle_id_val),
            ('is_primary_reporting_line', '=', True)
        ])
        t_gaps = [l.gap for l in t_lines if l.gap is not None and ((l.weighted_current_level or 0) > 0 or l.achievement_status)]
        team_avg_gap = round(sum(t_gaps) / len(t_gaps), 2) if t_gaps else 0.0

        all_sub_asms = self.env[MODEL_ASSESSMENT].sudo().search([
            ('employee_id', 'in', subordinates.ids),
            ('cycle_id', '=', cycle_id_val),
        ])
        sub_asms_map = {}
        for a in all_sub_asms:
            sub_asms_map.setdefault(a.employee_id.id, []).append(a)

        sub_lines_map = {}
        for l in t_lines:
            sub_lines_map.setdefault(l.employee_id.id, []).append(l)

        team_roster = [
            self._format_team_member_row(sub, sub_lines_map.get(sub.id, []), sub_asms_map.get(sub.id, []))
            for sub in subordinates
        ]
        return team_roster, team_avg_gap

    @api.model
    def _get_heatmap_rows(self, persona, has_real_data, fully_assessed_emp_ids, cycle_id_val, dept_filter_val):
        """Build department heatmap data matrix via SQL aggregation."""
        if persona == 'employee' or not has_real_data or not fully_assessed_emp_ids:
            return []

        dept_extra_filter = ""
        dept_params = [cycle_id_val, tuple(fully_assessed_emp_ids)]
        if dept_filter_val:
            dept_extra_filter += " AND cal.department_id = %s"
            dept_params.append(dept_filter_val)

        self.env.cr.execute(f"""
            SELECT
                d.id,
                d.name,
                ROUND(AVG(CASE WHEN cal.pillar = 'core' THEN cal.gap END)::numeric, 2) AS core_avg,
                ROUND(AVG(CASE WHEN cal.pillar = 'leadership' THEN cal.gap END)::numeric, 2) AS lead_avg,
                ROUND(AVG(CASE WHEN cal.pillar = 'technical' THEN cal.gap END)::numeric, 2) AS tech_avg
            FROM competency_assessment_line cal
            JOIN hr_department d ON cal.department_id = d.id
            WHERE cal.cycle_id = %s
              AND cal.employee_id IN %s
              AND cal.is_primary_reporting_line = true
              AND cal.active = true
              AND (cal.weighted_current_level > 0 OR cal.achievement_status IS NOT NULL)
              AND cal.gap IS NOT NULL
              {dept_extra_filter}
            GROUP BY d.id, d.name
            ORDER BY d.name
            LIMIT 15;
        """, dept_params)

        heatmap_rows = []
        for d_id, d_name_raw, c_val, l_val, t_val in self.env.cr.fetchall():
            c_val = float(c_val or 0.0)
            l_val = float(l_val or 0.0)
            t_val = float(t_val or 0.0)
            if isinstance(d_name_raw, dict):
                clean_name = d_name_raw.get(self.env.lang) or d_name_raw.get('en_US') or (next(iter(d_name_raw.values()), '') if d_name_raw else '')
            else:
                clean_name = str(d_name_raw or '')
            heatmap_rows.append({
                'dept_id': d_id,
                'dept_name': html.escape(clean_name),
                'core': c_val,
                'leadership': l_val,
                'technical': t_val,
                'overall': round((c_val + l_val + t_val) / 3.0, 2),
            })
        return heatmap_rows

    @api.model
    def get_dashboard_data(self, cycle_id=None, department_id=None, operating_unit_id=None):
        """RPC API endpoint supplying structured JSON metrics and Chart.js datasets to the OWL frontend."""
        user = self.env.user.sudo()
        emp = user.employee_id
        access_ctx = self._get_viewer_access_context(user, emp)
        scope = self._resolve_scope_filters(emp, access_ctx, department_id, operating_unit_id)

        persona = scope['persona']
        department_id = scope['department_id']
        operating_unit_id = scope['operating_unit_id']

        cycle, active_cycle_info, all_cycles = self._get_viewer_cycles(user, emp, access_ctx, cycle_id)
        _line_domain, asm_domain = self._build_assessment_domains(
            cycle, emp, access_ctx, persona, department_id, operating_unit_id
        )

        # Fully Assessed Employees: Only employees where ALL assigned raters (self, supervisor, peers, subordinates)
        # have submitted their results in this cycle. If any evaluation is still in 'draft', the employee is NOT counted.
        fully_assessed_emp_ids = self._get_fully_assessed_employee_ids(
            cycle_id=cycle.id if cycle else False,
            asm_domain=asm_domain
        )
        cycle_id_val = cycle.id if cycle else 0
        dept_filter_val = int(department_id) if department_id else None

        kpi = self._get_cycle_kpi_metrics(fully_assessed_emp_ids, cycle_id_val, dept_filter_val)
        unmapped_cnt, missing_sups_cnt = self._get_data_quality_counts(operating_unit_id)
        my_asm = self._get_personal_assessment(emp, cycle)
        employee_radar = self._get_personal_radar_data(emp, cycle, my_asm)
        employee_trend = self._get_personal_trend_data(emp)
        team_roster, team_avg_gap = self._get_team_metrics(emp, cycle)
        heatmap_rows = self._get_heatmap_rows(
            persona, kpi['has_real_data'], fully_assessed_emp_ids, cycle_id_val, dept_filter_val
        )

        emp_job = (getattr(emp, 'job_position', False) or emp.job_id) if emp else False
        return {
            'persona': persona,
            'is_dept_readonly': scope['is_dept_readonly'],
            'is_ou_readonly': scope['is_ou_readonly'],
            'selected_department_id': int(department_id) if department_id else False,
            'selected_operating_unit_id': int(operating_unit_id) if operating_unit_id else False,
            'all_departments': scope['all_departments'],
            'all_operating_units': scope['all_operating_units'],
            'fully_assessed_emp_ids': list(fully_assessed_emp_ids),
            'user': {
                'name': user.name,
                'is_admin': access_ctx['is_admin'],
                'is_supervisor': access_ctx['is_supervisor'],
                'has_subordinates': bool(emp and self.env[MODEL_HR_EMPLOYEE].search_count([('parent_id', '=', emp.id)])),
                'employee_name': emp.name if emp else user.name,
                'job_name': emp_job.name if emp_job else 'N/A',
            },
            'cycle': {
                'id': cycle.id if cycle else False,
                'name': cycle.name if cycle else 'No Cycle Selected',
                'deadline': str(cycle.assessment_deadline) if cycle and cycle.assessment_deadline else '',
                'is_targeted': bool(cycle and cycle.is_targeted),
                'participant_count': cycle.scope_employee_count if cycle else 0,
            },
            'active_cycle_info': active_cycle_info,
            'all_cycles': all_cycles,
            'stats': {
                'has_data': kpi['has_real_data'],
                'bank_avg_gap': kpi['bank_avg'],
                'below_cnt': kpi['below_cnt'],
                'meets_cnt': kpi['meets_cnt'],
                'exceeds_cnt': kpi['exceeds_cnt'],
                'total_assessments': kpi['asms_total'],
                'core_avg': kpi['core_avg'],
                'lead_avg': kpi['lead_avg'],
                'tech_avg': kpi['tech_avg'],
                'unmapped_cnt': unmapped_cnt,
                'missing_sups_cnt': missing_sups_cnt,
                'team_avg_gap': team_avg_gap,
                'my_avg_gap': my_asm.average_gap if my_asm else 0.0,
                'my_status': dict(my_asm._fields['state'].selection).get(my_asm.state, 'Not Started') if my_asm else 'Not Started',
                'my_asm_id': my_asm.id if my_asm else False,
            },
            'charts': {
                'tna_donut': {
                    'labels': ['Underqualified (Training Needed)', 'Fit / Qualified', 'Overqualified'],
                    'data': [kpi['below_cnt'], kpi['meets_cnt'], kpi['exceeds_cnt']],
                    'colors': ['#541718', '#425727', '#c17540']
                },
                'pillar_bar': {
                    'labels': ['Core Pillar', 'Leadership Pillar', 'Technical Pillar'],
                    'datasets': [
                        {
                            'label': 'Below Target',
                            'data': [kpi['core_below'], kpi['lead_below'], kpi['tech_below']],
                            'backgroundColor': '#541718',
                        },
                        {
                            'label': 'Meets Target',
                            'data': [kpi['core_meets'], kpi['lead_meets'], kpi['tech_meets']],
                            'backgroundColor': '#425727',
                        },
                        {
                            'label': 'Exceeds Target',
                            'data': [kpi['core_exceeds'], kpi['lead_exceeds'], kpi['tech_exceeds']],
                            'backgroundColor': '#c17540',
                        }
                    ]
                },
                'employee_radar': employee_radar,
                'employee_trend': employee_trend,
            },
            'team_roster': team_roster,
            'heatmap_rows': heatmap_rows,
        }
