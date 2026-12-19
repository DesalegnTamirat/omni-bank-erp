# models/operating_unit_job_position.py
from odoo.exceptions import UserError, ValidationError
from odoo import api, fields, models, _


class OperatingUnitJobPosition(models.Model):
    _name = 'operating.unit.job.position'
    _description = 'Job Position Planning per Operating Unit'
    _rec_name = 'job_position_id'
    _order = 'operating_unit_id, job_position_id'

    active = fields.Boolean(default=True)

    _unique_job_position_per_operating_unit = models.Constraint(
        'unique(operating_unit_id, job_position_id)',
        'This Job Position has already been added for this Work Unit.',
    )

    operating_unit_id = fields.Many2one(
        comodel_name='operating.unit',
        string='Work Unit',
        required=True,
        ondelete='cascade',
        index=True,
    )
    job_position_id = fields.Many2one(
        comodel_name='hr.job',
        string='Job Position',
        required=True,
        index=True,
    )
    job_grade_id = fields.Many2one(
        comodel_name='employee.grade',
        string='Job Grade',
        compute='_compute_job_grade',
        store=True,
        readonly=False,
    )

    baseline_count = fields.Integer(
        string='Baseline Count',
        compute='_compute_baseline_count',
        store=True,
        help=(
            "Auto-computed: count of active employees with an active contract "
            "(state open or probation) for this job position and work unit."
        ),
    )
    approved_plan_count = fields.Integer(
        string='Approved Plan Count',
        default=0,
        help="Approved manpower plan additions from PBMS.",
    )
    total_headcount = fields.Integer(
        string='Total Headcount',
        compute='_compute_total_headcount',
        store=True,
        help="Total Target Establishment = Baseline + Approved Plan.",
    )
    active_employee_count = fields.Integer(
        string='Active Employee Count',
        compute='_compute_active_employee_count',
        store=True,
        help="Current live count of active employees on duty for this position and unit.",
    )
    vacant_position_count = fields.Integer(
        string='Vacant Position Count',
        compute='_compute_vacant_position_count',
        store=True,
        help="Vacant Posts = Total Headcount - Active Employees.",
    )
    pending_outgoing_count = fields.Integer(
        string='Pending Outgoing (Release)',
        compute='_compute_pending_movement_counts',
        store=True,
        help="Active employees currently in this position and unit who have been selected for movement and are awaiting official Release Form completion (replacement recruitment permitted).",
    )
    pending_incoming_count = fields.Integer(
        string='Pending Incoming (Preliminary)',
        compute='_compute_pending_movement_counts',
        store=True,
        help="Active employees whose preliminary movement assignment targets this position and work unit while awaiting official Release Form completion.",
    )

    # Movement / Lifecycle Counters
    lateral_count = fields.Integer(
        string='Lateral / Transfer Count',
        default=0,
        help="Number of lateral transfers into/out of this position.",
    )
    replacement_count = fields.Integer(
        string='Replacement Count',
        default=0,
        help="Number of replacement positions initiated.",
    )
    promotion_count = fields.Integer(
        string='Promotion Count',
        default=0,
        help="Number of promotions out of / into this position.",
    )
    resignation_count = fields.Integer(
        string='Resignation Count',
        default=0,
        help="Number of resignations / terminations.",
    )

    # Vacancy and Plan Fulfillment Fields
    vacancy_count = fields.Integer(
        string='Vacancies',
        compute='_compute_vacancy_count',
        help="Count of active job vacancies for this operating unit and job position.",
    )
    plan_fulfillment_promotion = fields.Integer(
        string='Approved Promotion Plan',
        default=0,
        help="Approved manpower plan quota for promotions.",
    )
    plan_fulfillment_lateral = fields.Integer(
        string='Approved Transfer Plan',
        default=0,
        help="Approved manpower plan quota for lateral transfers.",
    )
    plan_fulfillment_external = fields.Integer(
        string='Approved External Plan',
        default=0,
        help="Approved manpower plan quota for external recruitment.",
    )

    @api.depends('job_position_id', 'job_position_id.grade')
    def _compute_job_grade(self):
        for rec in self:
            if rec.job_position_id and getattr(rec.job_position_id, 'grade', False):
                rec.job_grade_id = rec.job_position_id.grade
            elif not rec.job_grade_id:
                rec.job_grade_id = False

    @api.depends('operating_unit_id', 'job_position_id')
    def _compute_baseline_count(self):
        """Auto-compute: count active employees whose default_operating_unit_id
        matches this work unit, whose job_position matches this position, and
        whose current contract (hr.version) has operating_unit_id = this work unit
        and state in open or probation."""
        HrVersion = self.env['hr.version']
        for rec in self:
            if rec.operating_unit_id and rec.job_position_id:
                rec.baseline_count = HrVersion.search_count([
                    ('state', 'in', ['open', 'probation']),
                    ('operating_unit_id', '=', rec.operating_unit_id.id),
                    ('employee_id.active', '=', True),
                    ('employee_id.job_position', '=', rec.job_position_id.id),
                    ('employee_id.default_operating_unit_id', '=', rec.operating_unit_id.id),
                ])
            else:
                rec.baseline_count = 0

    @api.depends('baseline_count', 'approved_plan_count')
    def _compute_total_headcount(self):
        for rec in self:
            rec.total_headcount = (rec.baseline_count or 0) + (rec.approved_plan_count or 0)

    @api.depends('operating_unit_id', 'job_position_id')
    def _compute_active_employee_count(self):
        Employee = self.env['hr.employee']
        for rec in self:
            if rec.operating_unit_id and rec.job_position_id:
                rec.active_employee_count = Employee.search_count([
                    ('active', '=', True),
                    '|',
                    ('job_position', '=', rec.job_position_id.id),
                    '&',
                    ('job_position', '=', False),
                    ('job_id', '=', rec.job_position_id.id),
                    '|',
                    ('default_operating_unit_id', '=', rec.operating_unit_id.id),
                    '&',
                    ('default_operating_unit_id', '=', False),
                    ('operating_unit_ids', 'in', rec.operating_unit_id.id),
                ])
            else:
                rec.active_employee_count = 0

    @api.depends('total_headcount', 'active_employee_count')
    def _compute_vacant_position_count(self):
        for rec in self:
            diff = (rec.total_headcount or 0) - (rec.active_employee_count or 0)
            rec.vacant_position_count = max(0, diff)

    @api.depends('operating_unit_id', 'job_position_id')
    def _compute_pending_movement_counts(self):
        Employee = self.env['hr.employee'].sudo()
        has_prelim = (
            'movement_status' in Employee._fields
            and 'preliminary_operating_unit_id' in Employee._fields
            and 'preliminary_job_position_id' in Employee._fields
        )
        if not has_prelim:
            for rec in self:
                rec.pending_outgoing_count = 0
                rec.pending_incoming_count = 0
            return

        pending_emps = Employee.search([
            ('active', '=', True),
            ('movement_status', '=', 'pending_release'),
        ])
        outgoing_map = {}
        incoming_map = {}
        for emp in pending_emps:
            pre_ou_id = emp.preliminary_operating_unit_id.id if emp.preliminary_operating_unit_id else False
            pre_job_id = emp.preliminary_job_position_id.id if emp.preliminary_job_position_id else False
            if pre_ou_id and pre_job_id:
                incoming_map[(pre_ou_id, pre_job_id)] = incoming_map.get((pre_ou_id, pre_job_id), 0) + 1

            cur_job_id = emp.job_position.id if emp.job_position else (emp.job_id.id if emp.job_id else False)
            cur_ou_ids = (
                [emp.default_operating_unit_id.id]
                if emp.default_operating_unit_id
                else list(emp.operating_unit_ids.ids)
            )
            if cur_job_id and cur_ou_ids:
                for cur_ou_id in cur_ou_ids:
                    if pre_ou_id != cur_ou_id or pre_job_id != cur_job_id:
                        outgoing_map[(cur_ou_id, cur_job_id)] = outgoing_map.get((cur_ou_id, cur_job_id), 0) + 1

        for rec in self:
            if rec.operating_unit_id and rec.job_position_id:
                key = (rec.operating_unit_id.id, rec.job_position_id.id)
                rec.pending_outgoing_count = outgoing_map.get(key, 0)
                rec.pending_incoming_count = incoming_map.get(key, 0)
            else:
                rec.pending_outgoing_count = 0
                rec.pending_incoming_count = 0

    def _recompute_all_counts(self):
        """Helper: recompute active, total, vacant, and pending movement counts without altering baseline establishment."""
        self._compute_active_employee_count()
        self._compute_total_headcount()
        self._compute_vacant_position_count()
        self._compute_pending_movement_counts()

    @api.constrains('operating_unit_id', 'job_position_id')
    def _check_unique_job_position(self):
        for rec in self:
            duplicate = self.search([
                ('id', '!=', rec.id),
                ('operating_unit_id', '=', rec.operating_unit_id.id),
                ('job_position_id', '=', rec.job_position_id.id),
            ], limit=1)
            if duplicate:
                raise ValidationError(_(
                    "Job Position '%s' is already added for Work Unit '%s'."
                ) % (rec.job_position_id.display_name, rec.operating_unit_id.display_name))

    def unlink(self):
        raise UserError(_(
            "Job Position lines cannot be deleted. Please archive them instead."
        ))

    def _compute_vacancy_count(self):
        for rec in self:
            if 'job.vacancy' in self.env and rec.operating_unit_id and rec.job_position_id:
                rec.vacancy_count = self.env['job.vacancy'].search_count([
                    ('operating_unit_id', '=', rec.operating_unit_id.id),
                    ('job_position', '=', rec.job_position_id.id),
                ])
            else:
                rec.vacancy_count = 0

    def action_create_vacancy(self):
        self.ensure_one()
        context = dict(self.env.context or {})
        ou_id = self.operating_unit_id.id if self.operating_unit_id else False
        context.update({
            'default_operating_unit_id': ou_id,
            'default_hiring_operating_unit_ids': [(6, 0, [ou_id])] if ou_id else False,
            'default_job_position': self.job_position_id.id if self.job_position_id else False,
        })
        if 'job.vacancy' not in self.env:
            raise UserError(_("The recruitment vacancy module is not installed."))
        return {
            'name': _('Create Vacancy'),
            'type': 'ir.actions.act_window',
            'res_model': 'job.vacancy',
            'view_mode': 'form',
            'target': 'current',
            'context': context,
        }

    def action_view_vacancies(self):
        self.ensure_one()
        domain = [
            ('operating_unit_id', '=', self.operating_unit_id.id),
            ('job_position', '=', self.job_position_id.id),
        ]
        return {
            'name': _('Vacancies - %s') % (self.job_position_id.display_name or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'job.vacancy' if 'job.vacancy' in self.env else 'operating.unit.job.position',
            'view_mode': 'list,form',
            'domain': domain if 'job.vacancy' in self.env else [('id', '=', self.id)],
            'context': {
                'default_operating_unit_id': self.operating_unit_id.id if self.operating_unit_id else False,
                'default_job_position': self.job_position_id.id if self.job_position_id else False,
            },
        }


class HrEmployeeJobPositionSync(models.Model):
    """Keeps operating.unit.job.position counts in sync whenever an
    employee's job, default operating unit, active state, or contract changes."""
    _inherit = 'hr.employee'

    def write(self, vals):
        if self.env.context.get('in_sync_job_position_counts'):
            return super().write(vals)

        # Collect previous states before write
        old_pairs = []
        for emp in self:
            old_job = emp.job_position.id if emp.job_position else (emp.job_id.id if emp.job_id else False)
            old_ou = emp.default_operating_unit_id.id if emp.default_operating_unit_id else False
            old_ou_ids = list(emp.operating_unit_ids.ids) if emp.operating_unit_ids else []
            old_active = emp.active
            old_prelim_job = emp.preliminary_job_position_id.id if getattr(emp, 'preliminary_job_position_id', False) else False
            old_prelim_ou = emp.preliminary_operating_unit_id.id if getattr(emp, 'preliminary_operating_unit_id', False) else False
            old_pairs.append((emp.id, old_job, old_ou, old_ou_ids, old_active, old_prelim_job, old_prelim_ou))

        res = super().write(vals)

        # Auto-sync operating_unit_ids when default_operating_unit_id is modified:
        # remove the previous default OU so transferred employees are never double-counted.
        if 'default_operating_unit_id' in vals:
            for emp_id, _old_job, old_ou, _old_ou_ids, _old_active, _opj, _opo in old_pairs:
                emp = self.browse(emp_id)
                new_ou = emp.default_operating_unit_id.id if emp.default_operating_unit_id else False
                ou_cmds = []
                if old_ou and old_ou != new_ou and old_ou in emp.operating_unit_ids.ids:
                    ou_cmds.append((3, old_ou))
                if new_ou and new_ou not in emp.operating_unit_ids.ids:
                    ou_cmds.append((4, new_ou))
                if ou_cmds:
                    emp.with_context(in_sync_job_position_counts=True).write({
                        'operating_unit_ids': ou_cmds
                    })

        official_changed = any(f in vals for f in ('job_position', 'job_id', 'default_operating_unit_id', 'operating_unit_ids', 'active'))
        prelim_changed = any(f in vals for f in ('movement_status', 'preliminary_operating_unit_id', 'preliminary_job_position_id'))

        if official_changed or prelim_changed:
            OUJobPosition = self.env['operating.unit.job.position']
            affected_pairs = set()

            for emp_id, old_job, old_ou, old_ou_ids, old_active, old_prelim_job, old_prelim_ou in old_pairs:
                emp = self.browse(emp_id)
                new_job = emp.job_position.id if emp.job_position else (emp.job_id.id if emp.job_id else False)
                new_ou = emp.default_operating_unit_id.id if emp.default_operating_unit_id else False
                new_active = emp.active
                new_prelim_job = emp.preliminary_job_position_id.id if getattr(emp, 'preliminary_job_position_id', False) else False
                new_prelim_ou = emp.preliminary_operating_unit_id.id if getattr(emp, 'preliminary_operating_unit_id', False) else False

                # Collect old and new (job, ou) pairs for recomputation
                if old_job:
                    if old_ou:
                        affected_pairs.add((old_job, old_ou))
                    for oid in old_ou_ids:
                        affected_pairs.add((old_job, oid))
                if new_job:
                    if new_ou:
                        affected_pairs.add((new_job, new_ou))
                    for oid in emp.operating_unit_ids.ids:
                        affected_pairs.add((new_job, oid))
                if old_prelim_job and old_prelim_ou:
                    affected_pairs.add((old_prelim_job, old_prelim_ou))
                if new_prelim_job and new_prelim_ou:
                    affected_pairs.add((new_prelim_job, new_prelim_ou))

                if official_changed:
                    # Track movement ONLY when official job or default OU changed
                    if old_active and (old_job != new_job or old_ou != new_ou):
                        if old_job and old_ou:
                            former_lines = OUJobPosition.search([
                                ('job_position_id', '=', old_job),
                                ('operating_unit_id', '=', old_ou),
                            ])
                            if old_job != new_job:
                                for fl in former_lines:
                                    fl.promotion_count = (fl.promotion_count or 0) + 1
                            else:
                                for fl in former_lines:
                                    fl.lateral_count = (fl.lateral_count or 0) + 1

                    # Track resignation / departure
                    if old_active and not new_active:
                        if old_job and old_ou:
                            former_lines = OUJobPosition.search([
                                ('job_position_id', '=', old_job),
                                ('operating_unit_id', '=', old_ou),
                            ])
                            for fl in former_lines:
                                fl.resignation_count = (fl.resignation_count or 0) + 1

            if affected_pairs:
                affected_job_ids = list({j for j, _ in affected_pairs})
                affected_ou_ids = list({o for _, o in affected_pairs})
                lines = OUJobPosition.search([
                    ('job_position_id', 'in', affected_job_ids),
                    ('operating_unit_id', 'in', affected_ou_ids),
                ])
                if lines:
                    ctx = {'in_sync_job_position_counts': True}
                    lines.with_context(**ctx)._recompute_all_counts()

        return res

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('in_sync_job_position_counts'):
            return super().create(vals_list)
        records = super().create(vals_list)
        for emp in records:
            if emp.default_operating_unit_id and emp.default_operating_unit_id not in emp.operating_unit_ids:
                emp.with_context(in_sync_job_position_counts=True).write({
                    'operating_unit_ids': [(4, emp.default_operating_unit_id.id)]
                })
        records.with_context(in_sync_job_position_counts=True)._sync_job_position_counts()
        return records

    def _sync_job_position_counts(self):
        OUJobPosition = self.env['operating.unit.job.position']
        job_ids = list({
            (emp.job_position.id if emp.job_position else emp.job_id.id)
            for emp in self
            if emp.job_position or emp.job_id
        })
        ou_ids = list({
            emp.default_operating_unit_id.id
            for emp in self
            if emp.default_operating_unit_id
        })
        if job_ids and ou_ids:
            lines = OUJobPosition.search([
                ('job_position_id', 'in', job_ids),
                ('operating_unit_id', 'in', ou_ids),
            ])
            if lines:
                lines._recompute_all_counts()


class HrVersionBaselineSync(models.Model):
    """Triggers active/total/vacant count recomputation on operating.unit.job.position
    whenever a contract (hr.version) changes its state or operating_unit_id,
    without altering the approved baseline establishment capacity."""
    _inherit = 'hr.version'

    def write(self, vals):
        if not any(f in vals for f in ('state', 'operating_unit_id')):
            return super().write(vals)

        # Capture affected (job_position_id, operating_unit_id) pairs before write
        affected_pairs = set()
        for version in self:
            emp = version.employee_id
            job = (emp.job_position or emp.job_id) if emp else False
            if emp and emp.active and job and emp.default_operating_unit_id:
                if version.operating_unit_id:
                    affected_pairs.add((job.id, version.operating_unit_id.id))
                affected_pairs.add((job.id, emp.default_operating_unit_id.id))

        res = super().write(vals)

        # After write: also pick up the new operating_unit_id if it changed
        for version in self:
            emp = version.employee_id
            job = (emp.job_position or emp.job_id) if emp else False
            if emp and emp.active and job and version.operating_unit_id:
                affected_pairs.add((job.id, version.operating_unit_id.id))

        if affected_pairs:
            OUJobPosition = self.env['operating.unit.job.position']
            for job_id, ou_id in affected_pairs:
                lines = OUJobPosition.search([
                    ('job_position_id', '=', job_id),
                    ('operating_unit_id', '=', ou_id),
                ])
                if lines:
                    lines._recompute_all_counts()

        return res

