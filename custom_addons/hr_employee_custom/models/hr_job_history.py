# -*- coding: utf-8 -*-
from datetime import date, timedelta
from odoo import api, models, fields, _
from odoo.exceptions import ValidationError
from dateutil.relativedelta import relativedelta
from .hr_wage_history import round_half_up_wage


# Mapping dictionary consolidated from 'Reason fo change  types.xlsx'
REASON_CHANGE_TO_MOVEMENT_MAPPING = {
    # Acting Assignment
    'acing assignment': 'acting_assignment',
    'actig assignment': 'acting_assignment',
    'acting': 'acting_assignment',
    'acting  assignment': 'acting_assignment',
    'acting assginment': 'acting_assignment',
    'acting assigment': 'acting_assignment',
    'acting assignement': 'acting_assignment',
    'acting assignemnt': 'acting_assignment',
    'acting assignm,ent': 'acting_assignment',
    'acting assignment': 'acting_assignment',
    'acting assignmnet': 'acting_assignment',
    'acting assignmrent': 'acting_assignment',
    'acting position title change': 'acting_assignment',
    'acting start': 'acting_assignment',
    'actng assignment': 'acting_assignment',
    'acting_role': 'acting_assignment',
    # Acting Termination
    'acting atermination': 'acting_termination',
    'acting end': 'acting_termination',
    'acting termibnation': 'acting_termination',
    'acting termination': 'acting_termination',
    'acting termination & assignment': 'acting_termination',
    'acting terminaton': 'acting_termination',
    'revocation of acting': 'acting_termination',
    'termination acting assignment': 'acting_termination',
    'termination of acting assignment': 'acting_termination',
    'termination of acting termination': 'acting_termination',
    # Placement and Adjustment
    'adjustment': 'placement_and_adjustment',
    # Alteration of Job Title
    'alteraion of job title': 'alteration_of_job_title',
    'alteration of job naming': 'alteration_of_job_title',
    'alteration of job titel': 'alteration_of_job_title',
    'alteration of job title': 'alteration_of_job_title',
    'alteration of job title change': 'alteration_of_job_title',
    'alteration of job title naming': 'alteration_of_job_title',
    'alteration of job tittle naming': 'alteration_of_job_title',
    'alternation job title': 'alteration_of_job_title',
    'alternation job title naming': 'alteration_of_job_title',
    'alternation of job title naming': 'alteration_of_job_title',
    'change job postion': 'alteration_of_job_title',
    'change of job position': 'alteration_of_job_title',
    'job name change': 'alteration_of_job_title',
    'job name changed': 'alteration_of_job_title',
    'job position change': 'alteration_of_job_title',
    'job title alteration': 'alteration_of_job_title',
    'job title chagne': 'alteration_of_job_title',
    'job title change': 'alteration_of_job_title',
    'job title change & transfer': 'alteration_of_job_title',
    'job title changed': 'alteration_of_job_title',
    'job title chnage': 'alteration_of_job_title',
    'job title chnge': 'alteration_of_job_title',
    'job title name change': 'alteration_of_job_title',
    'job title naming': 'alteration_of_job_title',
    'job titlechange': 'alteration_of_job_title',
    'job tittle change': 'alteration_of_job_title',
    'revised position': 'alteration_of_job_title',
    'tile change': 'alteration_of_job_title',
    'title chagne': 'alteration_of_job_title',
    'title chan': 'alteration_of_job_title',
    'title chaneg': 'alteration_of_job_title',
    'title change': 'alteration_of_job_title',
    'title chnage': 'alteration_of_job_title',
    'titlechange': 'alteration_of_job_title',
    'tktle change': 'alteration_of_job_title',
    # Appointment
    'appointment': 'appointment',
    # Assignment
    'assginment': 'assignment',
    'assigned': 'assignment',
    'assignment': 'assignment',
    'assignmnet': 'assignment',
    # Placement
    'demotion': 'placement',
    'placemenet': 'placement',
    'placement': 'placement',
    'placment': 'placement',
    'placement & adjustment': 'placement',
    'placement and adjustment': 'placement',
    'discipline': 'placement',
    # Job Reclassification
    'job classification': 'job_reclassification',
    'job grading': 'job_reclassification',
    'job re-classification': 'job_reclassification',
    'job re-classified': 'job_reclassification',
    'job reclasfication': 'job_reclassification',
    'job reclassification': 'job_reclassification',
    'job reclassified': 'job_reclassification',
    'job title reclassified': 'job_reclassification',
    'new job grading': 'job_reclassification',
    'reclassification': 'job_reclassification',
    'reclassification of position': 'job_reclassification',
    'reclassified': 'job_reclassification',
    'renaming and job reclassification': 'job_reclassification',
    # Job Rotation
    'job rotation': 'job_rotation',
    # Lateral Transfer
    'latera transfer': 'lateral_transfer',
    'lateral transfer': 'lateral_transfer',
    'lateral transfer transfer': 'lateral_transfer',
    'laterally transferred': 'lateral_transfer',
    'laterar transfer': 'lateral_transfer',
    'laterla transfer': 'lateral_transfer',
    'latteral transfer': 'lateral_transfer',
    # Promotion
    'pomotion': 'promotion',
    'position': 'promotion',
    'promoted': 'promotion',
    'promotio': 'promotion',
    'promotion': 'promotion',
    'promotiom': 'promotion',
    'promoton': 'promotion',
    'promtion': 'promotion',
    'prpmotion': 'promotion',
    'romotion': 'promotion',
    # Re-Assignment
    're assignment': 're_assignment',
    're-assignment': 're_assignment',
    # Temporary Assignment
    'temporarily assignment': 'temporary_assignment',
    'temporary assignment': 'temporary_assignment',
    # Transfer
    'transfer': 'transfer',
}


def _compute_grade_step_salary(new_grade, old_wage):
    """Determine the salary step for new_grade enforcing a +1,000 minimum step-up."""
    old_val = round_half_up_wage(old_wage)
    if not new_grade:
        return old_val

    steps = []
    if getattr(new_grade, 'base_salary', False) and new_grade.base_salary > 0:
        steps.append(round_half_up_wage(new_grade.base_salary))

    inc = getattr(new_grade, 'increment_id', False)
    if inc:
        inc_rec = inc[0] if len(inc) > 0 else inc
        for i in range(1, 11):
            amt = getattr(inc_rec, f'amount_{i}', 0.0)
            if amt and amt > 0:
                steps.append(round_half_up_wage(amt))

    if not steps:
        return old_val

    steps = sorted(set(steps))

    if not old_val or old_val <= 0:
        return steps[0]

    # Mandatory minimum salary increase threshold (+1,000)
    target_min_wage = old_val + 1000.0
    for step_val in steps:
        if step_val >= target_min_wage:
            return step_val

    return steps[-1]


class HrJobHistory(models.Model):
    _name = 'hr.job.history'
    _description = 'Employee Job History'
    _order = 'job_history_start_date desc, id desc'
    _rec_name = 'employee_id'

    employee_id = fields.Many2one(
        'hr.employee', string='Employee Name', required=True,
        ondelete='cascade', index=True,
    )
    delegation_id = fields.Many2one(
        'hr.employee.delegation',
        string='Delegation Request',
        readonly=True,
        copy=False,
        ondelete='set null',
        index=True,
    )
    currency_id = fields.Many2one(
        'res.currency', string='Currency',
        default=lambda self: self.env.company.currency_id,
    )
    old_wage = fields.Monetary(string='Old Wage', currency_field='currency_id', readonly=True)
    new_wage = fields.Monetary(string='New Wage', currency_field='currency_id', readonly=True)
    disturbance_payment = fields.Monetary(
        string='Disturbance Payment',
        currency_field='currency_id',
        compute='_compute_disturbance_payment',
        store=True,
        readonly=True,
        help="Disturbance payment for Bank-Initiated transfers: 15% of basic salary for outline branch, 10% for city branch.",
    )

    from_operating_unit_id = fields.Many2one('operating.unit', string='From Operating Unit')
    to_operating_unit_id = fields.Many2one('operating.unit', string='To Operating Unit')
    operating_unit_id = fields.Many2one(
        'operating.unit', string='Operating Unit',
        related='to_operating_unit_id', store=True, readonly=False,
    )

    from_department_id = fields.Many2one('hr.department', string='From Department')
    to_department_id = fields.Many2one('hr.department', string='To Department')
    department_id = fields.Many2one(
        'hr.department', string='Department',
        related='to_department_id', store=True, readonly=False,
    )

    from_grade_id = fields.Many2one('employee.grade', string='From Grade')
    to_grade_id = fields.Many2one('employee.grade', string='To Grade')
    grade_id = fields.Many2one(
        'employee.grade', string='Grade',
        related='to_grade_id', store=True, readonly=False,
    )

    from_job_id = fields.Many2one('hr.job', string='From Position')
    to_job_id = fields.Many2one('hr.job', string='To Position')
    job_id = fields.Many2one(
        'hr.job', string='Job Name',
        related='to_job_id', store=True, readonly=False,
    )

    position = fields.Char(string='Position')
    job_history_start_date = fields.Date(string='Job History Start Date')
    job_history_end_date = fields.Date(string='Job History End Date')
    duration = fields.Char(
        string='Duration', compute='_compute_duration', store=False,
        help="Difference between end date (or today if ongoing) and start date."
    )
    reason_for_change = fields.Selection([
        ('promotion', 'Promotion'),
        ('transfer', 'Transfer'),
        ('lateral_transfer', 'Lateral Transfer'),
        ('demotion', 'Demotion'),
        ('acting_role', 'Acting Role'),
        ('recruitment', 'Recruitment / New Hire'),
        ('resignation', 'Resignation'),
        ('termination', 'Termination'),
        ('other', 'Other'),
    ], string='Reason for Change', default='other')
    reason_for_movement = fields.Selection([
        ('promotion', 'Promotion'),
        ('acting_assignment', 'Acting Assignment'),
        ('acting_termination', 'Acting Termination'),
        ('assignment', 'Assignment'),
        ('lateral_transfer', 'Lateral Transfer'),
        ('transfer', 'Transfer'),
        ('placement', 'Placement'),
        ('job_reclassification', 'Job Reclassification'),
        ('placement_and_adjustment', 'Placement and Adjustment'),
        ('re_assignment', 'Re-Assignment'),
        ('alteration_of_job_title', 'Alteration of Job Title'),
        ('appointment', 'Appointment'),
        ('job_rotation', 'Job Rotation'),
        ('temporary_assignment', 'Temporary Assignment'),
    ], string='Reason for Movement', index=True)
    transfer_initiation_type = fields.Selection([
        ('self_initiated', 'Self-Initiated'),
        ('bank_initiated', 'Bank-Initiated'),
    ], string='Transfer Initiation Type', default='self_initiated', index=True)
    transfer_reason = fields.Char(string='Transfer Reason')
    is_current = fields.Boolean(
        string='Current Position', compute='_compute_is_current', store=True,
        help="True when this row has no end date, i.e. it is the employee's active position.",
    )

    @api.depends('transfer_initiation_type', 'to_operating_unit_id', 'new_wage', 'old_wage', 'employee_id')
    def _compute_disturbance_payment(self):
        for rec in self:
            if rec.transfer_initiation_type != 'bank_initiated':
                rec.disturbance_payment = 0.0
                continue

            wage = rec.new_wage or rec.old_wage or 0.0
            if not wage and rec.employee_id:
                emp = rec.employee_id
                if hasattr(emp, 'contract_id') and emp.contract_id and getattr(emp.contract_id, 'wage', False):
                    wage = float(emp.contract_id.wage or 0.0)
                elif hasattr(emp, 'wage') and emp.wage:
                    wage = float(emp.wage or 0.0)
                elif hasattr(emp, 'current_wage') and emp.current_wage:
                    wage = float(emp.current_wage or 0.0)

            dest = rec.to_operating_unit_id
            rate = 0.0
            if dest:
                loc_type = (dest.location_type or '').strip().lower()
                dist = (dest.district or '').strip().lower()
                reg = (dest.region or '').strip().lower()
                name = (dest.name or '').strip().lower()

                if loc_type == 'outline' or 'outline' in dist or 'outlying' in dist or 'outline' in name or 'outlying' in name:
                    rate = 0.15
                elif loc_type == 'city_branch' or 'city' in dist or 'addis' in dist or 'city' in name or 'addis' in reg:
                    rate = 0.10
                else:
                    if dist and any(x in dist for x in ('bahir dar', 'adama', 'hawassa', 'jimma', 'mekelle', 'dessie', 'dire dawa')):
                        rate = 0.15
                    else:
                        rate = 0.10

            rec.disturbance_payment = round(wage * rate, 2)

    @api.onchange('transfer_initiation_type', 'to_operating_unit_id', 'new_wage', 'old_wage', 'employee_id')
    def _onchange_disturbance_payment(self):
        self._compute_disturbance_payment()

    @api.depends('job_history_end_date')
    def _compute_is_current(self):
        for rec in self:
            rec.is_current = not rec.job_history_end_date

    @api.model
    def map_reason_for_change_to_movement(self, reason_str):
        """Maps freeform or historical reason_for_change strings to standard reason_for_movement keys."""
        if not reason_str:
            return False
        clean = str(reason_str).strip().lower()
        return REASON_CHANGE_TO_MOVEMENT_MAPPING.get(clean, False)

    def _get_employee_version_wage(self, emp):
        """Resolve the employee's wage primarily from hr.version."""
        if not emp:
            return 0.0
        if 'hr.version' in self.env:
            HrVersion = self.env['hr.version'].sudo()
            active_versions = HrVersion.search([
                ('employee_id', '=', emp.id),
                ('state', 'in', ['open', 'probation', 'draft']),
            ], order='id desc')
            for ver in active_versions:
                if getattr(ver, 'wage', 0.0):
                    return ver.wage
                if getattr(ver, 'base_salary', 0.0):
                    return ver.base_salary
            all_versions = HrVersion.search([
                ('employee_id', '=', emp.id),
            ], order='id desc')
            for ver in all_versions:
                if getattr(ver, 'wage', 0.0):
                    return ver.wage
                if getattr(ver, 'base_salary', 0.0):
                    return ver.base_salary
        for attr in ('current_version_id', 'version_id'):
            ver = getattr(emp, attr, False)
            if ver and getattr(ver, 'wage', 0.0):
                return ver.wage
        if getattr(emp, 'wage', 0.0):
            return emp.wage
        if hasattr(emp, 'contract_id') and emp.contract_id and getattr(emp.contract_id, 'wage', 0.0):
            return emp.contract_id.wage
        if getattr(emp, 'current_wage', 0.0):
            return emp.current_wage
        return 0.0

    def _resolve_operating_unit_department(self, operating_unit):
        """Resolve hr.department associated with an operating.unit."""
        if not operating_unit:
            return False
        if getattr(operating_unit, 'department', False):
            return operating_unit.department
        Department = self.env['hr.department'].sudo()
        dept = Department.search([('operating_unit_id', '=', operating_unit.id)], limit=1)
        if not dept:
            dept = Department.search([('name', '=ilike', operating_unit.name)], limit=1)
        if not dept and getattr(operating_unit, 'parent_unit', False):
            parent = operating_unit.parent_unit
            dept = getattr(parent, 'department', False) or Department.search(
                [('operating_unit_id', '=', parent.id)], limit=1
            )
        return dept or False

    def _resolve_position_grade(self, job, operating_unit=False):
        """Resolve employee.grade for an hr.job (with operating.unit.job.position fallback)."""
        if not job:
            return False
        if getattr(job, 'grade', False):
            return job.grade
        if 'operating.unit.job.position' in self.env:
            OUJob = self.env['operating.unit.job.position'].sudo()
            if operating_unit:
                line = OUJob.search([
                    ('operating_unit_id', '=', operating_unit.id),
                    ('job_position_id', '=', job.id),
                    ('job_grade_id', '!=', False),
                ], limit=1)
                if line and line.job_grade_id:
                    return line.job_grade_id
            line = OUJob.search([
                ('job_position_id', '=', job.id),
                ('job_grade_id', '!=', False),
            ], limit=1)
            if line and line.job_grade_id:
                return line.job_grade_id
        return False

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        emp_id = res.get('employee_id')
        if emp_id:
            emp = self.env['hr.employee'].sudo().browse(emp_id)
            if emp.exists():
                if 'from_operating_unit_id' in fields_list and not res.get('from_operating_unit_id') and emp.default_operating_unit_id:
                    res['from_operating_unit_id'] = emp.default_operating_unit_id.id
                if 'from_department_id' in fields_list and not res.get('from_department_id') and emp.department_id:
                    res['from_department_id'] = emp.department_id.id
                from_job = emp.job_position or emp.job_id
                if 'from_job_id' in fields_list and not res.get('from_job_id') and from_job:
                    res['from_job_id'] = from_job.id
                if 'from_grade_id' in fields_list and not res.get('from_grade_id') and emp.job_grade:
                    res['from_grade_id'] = emp.job_grade.id
                if 'old_wage' in fields_list and not res.get('old_wage'):
                    res['old_wage'] = self._get_employee_version_wage(emp)
                if 'job_history_start_date' in fields_list and not res.get('job_history_start_date'):
                    res['job_history_start_date'] = fields.Date.context_today(self)
        return res

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            emp = self.employee_id
            self.from_operating_unit_id = emp.default_operating_unit_id
            self.from_department_id = emp.department_id
            self.from_job_id = emp.job_position or emp.job_id
            self.from_grade_id = emp.job_grade
            self.old_wage = self._get_employee_version_wage(emp)
            if not self.job_history_start_date:
                self.job_history_start_date = fields.Date.context_today(self)
            self._onchange_to_grade_id_calculate_wage()

    @api.onchange('to_operating_unit_id')
    def _onchange_to_operating_unit_id(self):
        if self.to_operating_unit_id:
            dept = self._resolve_operating_unit_department(self.to_operating_unit_id)
            self.to_department_id = dept
            if self.to_job_id:
                grade = self._resolve_position_grade(self.to_job_id, self.to_operating_unit_id)
                if grade:
                    self.to_grade_id = grade
                    self._onchange_to_grade_id_calculate_wage()
        else:
            self.to_department_id = False

    @api.onchange('to_job_id')
    def _onchange_to_job_id(self):
        if self.to_job_id:
            if not self.to_department_id and self.to_job_id.department_id:
                self.to_department_id = self.to_job_id.department_id
            grade = self._resolve_position_grade(self.to_job_id, self.to_operating_unit_id)
            self.to_grade_id = grade
            self.position = self.to_job_id.name
        else:
            self.to_grade_id = False
            self.position = False
        self._onchange_to_grade_id_calculate_wage()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            emp_id = vals.get('employee_id')
            if emp_id:
                emp = self.env['hr.employee'].sudo().browse(emp_id)
                if emp.exists():
                    if not vals.get('from_operating_unit_id') and emp.default_operating_unit_id:
                        vals['from_operating_unit_id'] = emp.default_operating_unit_id.id
                    if not vals.get('from_department_id') and emp.department_id:
                        vals['from_department_id'] = emp.department_id.id
                    from_job = emp.job_position or emp.job_id
                    if not vals.get('from_job_id') and from_job:
                        vals['from_job_id'] = from_job.id
                    if not vals.get('from_grade_id') and emp.job_grade:
                        vals['from_grade_id'] = emp.job_grade.id
                    if not vals.get('old_wage'):
                        vals['old_wage'] = self._get_employee_version_wage(emp)
            ou = self.env['operating.unit'].sudo().browse(vals['to_operating_unit_id']) if vals.get('to_operating_unit_id') else False
            if ou and 'to_department_id' not in vals:
                dept = self._resolve_operating_unit_department(ou)
                if dept:
                    vals['to_department_id'] = dept.id
            job = self.env['hr.job'].sudo().browse(vals['to_job_id']) if vals.get('to_job_id') else False
            if job and 'to_grade_id' not in vals:
                grade = self._resolve_position_grade(job, ou)
                if grade:
                    vals['to_grade_id'] = grade.id
            if 'old_wage' in vals and vals['old_wage'] not in (None, False):
                vals['old_wage'] = round_half_up_wage(vals['old_wage'])
            if 'new_wage' in vals and vals['new_wage'] not in (None, False):
                vals['new_wage'] = round_half_up_wage(vals['new_wage'])
        return super().create(vals_list)

    @api.model
    def _calculate_grade_step_salary(self, new_grade, old_wage):
        """Determine the appropriate salary step for new_grade given old_wage."""
        return _compute_grade_step_salary(new_grade, old_wage)

    @api.onchange('to_grade_id', 'reason_for_movement', 'reason_for_change', 'old_wage')
    def _onchange_to_grade_id_calculate_wage(self):
        is_promo = (self.reason_for_movement == 'promotion' or self.reason_for_change == 'promotion')
        if is_promo:
            if self.to_grade_id and self.old_wage:
                self.new_wage = round_half_up_wage(self._calculate_grade_step_salary(self.to_grade_id, self.old_wage))
            elif self.to_grade_id and getattr(self.to_grade_id, 'base_salary', False):
                self.new_wage = round_half_up_wage(self.to_grade_id.base_salary)
            else:
                self.new_wage = round_half_up_wage(self.old_wage)
        elif self.reason_for_movement in ('transfer', 'lateral_transfer') or self.reason_for_change in ('transfer', 'lateral_transfer'):
            self.new_wage = round_half_up_wage(self.old_wage)
        else:
            self.new_wage = round_half_up_wage(self.old_wage)

    @api.onchange('reason_for_movement')
    def _onchange_reason_for_movement(self):
        if self.reason_for_movement:
            movement_to_change = {
                'promotion': 'promotion',
                'acting_assignment': 'acting_role',
                'acting_termination': 'acting_role',
                'transfer': 'transfer',
                'lateral_transfer': 'transfer',
                'assignment': 'other',
                'demotion': 'demotion',
                'recruitment': 'recruitment',
            }
            if not self.reason_for_change or self.reason_for_change == 'other':
                self.reason_for_change = movement_to_change.get(self.reason_for_movement, 'other')

    @api.onchange('reason_for_change')
    def _onchange_reason_for_change(self):
        if self.reason_for_change and not self.reason_for_movement:
            mapped = self.map_reason_for_change_to_movement(self.reason_for_change)
            if mapped:
                self.reason_for_movement = mapped

    def init(self):
        """Migrate any legacy hr_employee_transfer_history rows into hr_job_history idempotently."""
        cr = self.env.cr
        cr.execute("SELECT to_regclass('public.hr_employee_transfer_history')")
        if not cr.fetchone()[0]:
            return
        cr.execute("""
            INSERT INTO hr_job_history (
                employee_id,
                job_history_start_date,
                job_history_end_date,
                reason_for_change,
                reason_for_movement,
                transfer_initiation_type,
                transfer_reason,
                from_operating_unit_id,
                to_operating_unit_id,
                operating_unit_id,
                from_department_id,
                to_department_id,
                department_id,
                from_job_id,
                to_job_id,
                job_id,
                from_grade_id,
                to_grade_id,
                grade_id,
                is_current,
                create_uid,
                create_date,
                write_uid,
                write_date
            )
            SELECT
                th.employee_id,
                COALESCE(th.start_date, th.date),
                th.end_date,
                'transfer',
                COALESCE(NULLIF(th.reason_for_movement, ''), 'transfer'),
                COALESCE(NULLIF(th.transfer_initiation_type, ''), 'bank_initiated'),
                th.transfer_reason,
                th.from_operating_unit_id,
                th.to_operating_unit_id,
                th.to_operating_unit_id,
                th.from_department_id,
                th.to_department_id,
                th.to_department_id,
                th.from_job_id,
                th.to_job_id,
                th.to_job_id,
                th.from_grade_id,
                th.to_grade_id,
                th.to_grade_id,
                (th.end_date IS NULL),
                COALESCE(th.create_uid, 1),
                COALESCE(th.create_date, NOW()),
                COALESCE(th.write_uid, 1),
                COALESCE(th.write_date, NOW())
            FROM hr_employee_transfer_history th
            WHERE th.employee_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM hr_job_history jh
                  WHERE jh.employee_id = th.employee_id
                    AND jh.job_history_start_date = COALESCE(th.start_date, th.date)
                    AND COALESCE(jh.to_operating_unit_id, 0) = COALESCE(th.to_operating_unit_id, 0)
                    AND COALESCE(jh.to_job_id, 0) = COALESCE(th.to_job_id, 0)
                    AND (
                        jh.reason_for_movement IN ('transfer', 'lateral_transfer')
                        OR jh.reason_for_change IN ('transfer', 'lateral_transfer')
                    )
              )
        """)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('reason_for_movement') and vals.get('reason_for_change'):
                mapped = self.map_reason_for_change_to_movement(vals['reason_for_change'])
                if mapped:
                    vals['reason_for_movement'] = mapped
        return super().create(vals_list)

    def write(self, vals):
        if 'reason_for_change' in vals and not vals.get('reason_for_movement'):
            mapped = self.map_reason_for_change_to_movement(vals['reason_for_change'])
            if mapped:
                vals['reason_for_movement'] = mapped
        return super().write(vals)

    @api.depends('job_history_start_date', 'job_history_end_date')
    def _compute_duration(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if not rec.job_history_start_date:
                rec.duration = ''
                continue
            start = rec.job_history_start_date
            end = rec.job_history_end_date or today
            if end < start:
                rec.duration = '0 Days'
                continue
            diff = relativedelta(end, start)
            parts = []
            if diff.years > 0:
                parts.append(f"{diff.years} Year{'s' if diff.years > 1 else ''}")
            if diff.months > 0:
                parts.append(f"{diff.months} Month{'s' if diff.months > 1 else ''}")
            if diff.days > 0 or not parts:
                parts.append(f"{diff.days} Day{'s' if diff.days != 1 else ''}")
            rec.duration = ", ".join(parts)

    @api.constrains('job_history_start_date', 'job_history_end_date')
    def _check_start_end_dates(self):
        for rec in self:
            if rec.job_history_start_date and rec.job_history_end_date:
                if rec.job_history_start_date > rec.job_history_end_date:
                    raise ValidationError(
                        _("Start Date (%s) cannot be greater than End Date (%s). "
                          "End Date cannot be below Start Date.")
                        % (rec.job_history_start_date, rec.job_history_end_date)
                    )

    @api.onchange('job_history_start_date', 'job_history_end_date')
    def _onchange_start_end_dates(self):
        if self.job_history_start_date and self.job_history_end_date:
            if self.job_history_start_date > self.job_history_end_date:
                return {
                    'warning': {
                        'title': _("Invalid Date Range"),
                        'message': _("Start Date cannot be greater than End Date, and End Date cannot be below Start Date."),
                    }
                }



class HrEmployeeJobHistory(models.Model):
    """Automatically maintains hr.job.history whenever an employee's
    position, grade, department, or operating unit changes — regardless
    of which flow triggers the change (promotion, demotion, transfer,
    acting role, recruitment, or a direct edit on the employee form).
    """
    _inherit = 'hr.employee'

    job_history_ids = fields.One2many(
        'hr.job.history', 'employee_id',
        string='Job History',
        help="Chronological list of job positions and transfers — used by the Experience Letter report.",
    )

    def action_view_job_history(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('hr_employee_custom.action_hr_job_history')
        action['domain'] = [('employee_id', '=', self.id)]
        action['context'] = {'default_employee_id': self.id}
        return action

    def action_view_transfer_history(self):
        """Backward-compatible redirect during view upgrades if stale views still reference it."""
        return self.action_view_job_history()

    def action_view_contract_history(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('hr_employee_custom.action_hr_employee_contract_history')
        action['domain'] = [('employee_id', '=', self.id)]
        action['context'] = {'default_employee_id': self.id}
        return action

    def action_view_training_history(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('hr_employee_custom.action_hr_training_history')
        action['domain'] = [('employee_id', '=', self.id)]
        action['context'] = {'default_employee_id': self.id}
        return action

    def action_view_reinstated_history(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('hr_employee_custom.action_hr_reinstated_history')
        action['domain'] = [('employee_id', '=', self.id)]
        action['context'] = {'default_employee_id': self.id}
        return action

    _JOB_HISTORY_TRACKED_FIELDS = (
        'job_position',
        'job_id',
        'job_grade',
        'default_operating_unit_id',
        'department_id',
    )

    def _get_job_id(self, emp, vals=None):
        """Extracts job position ID from employee record or incoming write vals."""
        if vals:
            if 'job_id' in vals and vals['job_id']:
                return vals['job_id']
            if 'job_position' in vals and vals['job_position']:
                return vals['job_position']
        if hasattr(emp, 'job_id') and emp.job_id:
            return emp.job_id.id
        if hasattr(emp, 'job_position') and emp.job_position:
            return emp.job_position.id
        return False

    def _get_employee_current_wage(self, emp):
        """Finds the current wage of the employee from contract (hr.version) or grade structure."""
        wage = self.env['hr.job.history']._get_employee_version_wage(emp)
        if wage:
            return wage

        if emp.job_grade:
            return self._calculate_grade_step_salary(emp.job_grade, 0.0)

        return 0.0

    def write(self, vals):
        if self.env.context.get('in_job_history_logging') or self.env.context.get('skip_job_history'):
            return super().write(vals)

        if ('job_id' in vals or 'job_position' in vals) and not self.env.context.get('skip_job_grade_sync'):
            vals = dict(vals)
            new_job_id = vals.get('job_id') if 'job_id' in vals else vals.get('job_position')
            if new_job_id:
                vals.setdefault('job_id', new_job_id)
                vals.setdefault('job_position', new_job_id)
                if 'job_grade' not in vals:
                    job = self.env['hr.job'].sudo().browse(new_job_id)
                    ou = self.env['operating.unit'].sudo().browse(vals['default_operating_unit_id']) if vals.get('default_operating_unit_id') else (self[0].default_operating_unit_id if len(self) == 1 else False)
                    grade = self.env['hr.job.history']._resolve_position_grade(job, ou)
                    if grade:
                        vals['job_grade'] = grade.id
            elif 'job_grade' not in vals:
                vals['job_grade'] = False

        # ── Auto-sync hierarchy ───────────────────────────────────────────
        # Direction 1: work unit changed → update manager hierarchy fields.
        # Direction 2: manager changed (no explicit work unit) → update work unit.
        # This runs before the job-history snapshot so the "before" state is
        # captured correctly from the DB, and the "after" state reflects the
        # fully synced record.
        if not self.env.context.get('_hierarchy_sync_in_progress'):
            ctx = dict(self.env.context, _hierarchy_sync_in_progress=True)
            env = self.env(context=ctx)
            OperatingUnit = env['operating.unit']

            new_ou_id = vals.get('default_operating_unit_id')
            new_parent_id = vals.get('parent_id')

            if new_ou_id:
                # Direction 1: resolve manager of the new operating unit
                ou = OperatingUnit.browse(new_ou_id)
                manager = ou.manager_id if ou else False
                if manager:
                    for emp in self:
                        if manager.id != emp.id:
                            # Only inject if not already explicitly provided
                            vals.setdefault('parent_id', manager.id)
                            vals.setdefault('coach_id', manager.id)
                            vals.setdefault('planning_parent_id', manager.id)
                            break  # same manager applies to all emps in set

            elif new_parent_id and 'default_operating_unit_id' not in vals:
                # Direction 2: resolve operating unit managed by the new manager
                # Only when unambiguous (manager runs exactly one active unit)
                managed_units = OperatingUnit.search(
                    [('manager_id', '=', new_parent_id), ('active', '=', True)],
                    limit=2,
                )
                if len(managed_units) == 1:
                    vals.setdefault('default_operating_unit_id', managed_units[0].id)
        # ── End auto-sync ─────────────────────────────────────────────────

        tracked_fields = [f for f in self._JOB_HISTORY_TRACKED_FIELDS if f in vals]

        before = {}
        if tracked_fields:
            for emp in self:
                old_wage = self._get_employee_current_wage(emp)
                old_job_id = emp.job_id.id if emp.job_id else (emp.job_position.id if emp.job_position else False)
                before[emp.id] = {
                    'job_position': old_job_id,
                    'job_grade': emp.job_grade.id if emp.job_grade else False,
                    'default_operating_unit_id': emp.default_operating_unit_id.id if emp.default_operating_unit_id else False,
                    'department_id': emp.department_id.id if emp.department_id else False,
                    'wage': old_wage,
                }

        res = super().write(vals)

        if tracked_fields:
            self.with_context(in_job_history_logging=True)._log_job_history_changes(before)

        return res

    def _calculate_grade_step_salary(self, new_grade, old_wage):
        """Determines the appropriate salary step for a new grade based on the
        salary structure (base_salary and increment steps amount_1..10).

        Mandatory Rule: The new salary MUST exceed the old salary by at least 1,000.
        If current salary >= base salary of new grade, it finds the next step in new_grade
        where step_salary >= old_wage + 1000.
        """
        return _compute_grade_step_salary(new_grade, old_wage)

    def _log_job_history_changes(self, before):
        JobHistory = self.env['hr.job.history']
        ctx_eff = self.env.context.get('movement_effective_date')
        eff_date = fields.Date.to_date(ctx_eff) if ctx_eff else fields.Date.context_today(self)
        reason = self.env.context.get('job_history_reason', 'other')
        ctx_new_wage = self.env.context.get('movement_new_wage')

        for emp in self:
            old = before.get(emp.id)
            if old is None:
                continue

            # Prioritize whichever field changed from the before snapshot
            if emp.job_position and emp.job_position.id != old['job_position']:
                new_job_id = emp.job_position.id
            elif emp.job_id and emp.job_id.id != old['job_position']:
                new_job_id = emp.job_id.id
            else:
                new_job_id = emp.job_id.id if emp.job_id else (emp.job_position.id if emp.job_position else False)
            new_grade_id = emp.job_grade.id if emp.job_grade else False
            new_ou_id = emp.default_operating_unit_id.id if emp.default_operating_unit_id else False
            new_dept_id = emp.department_id.id if emp.department_id else False

            new = {
                'job_position': new_job_id,
                'job_grade': new_grade_id,
                'default_operating_unit_id': new_ou_id,
                'department_id': new_dept_id,
            }

            if (old['job_position'] == new['job_position'] and
                old['job_grade'] == new['job_grade'] and
                old['default_operating_unit_id'] == new['default_operating_unit_id'] and
                old['department_id'] == new['department_id']):
                continue

            job_obj = self.env['hr.job'].browse(new_job_id) if new_job_id else False
            position_name = job_obj.name if job_obj else False

            # Synchronize job_position, job_id, and job_name on hr.employee
            emp_vals = {}
            if new_job_id:
                if 'job_position' in emp._fields and (not emp.job_position or emp.job_position.id != new_job_id):
                    emp_vals['job_position'] = new_job_id
                if 'job_id' in emp._fields and (not emp.job_id or emp.job_id.id != new_job_id):
                    emp_vals['job_id'] = new_job_id
                if 'job_name' in emp._fields and position_name and emp.job_name != position_name:
                    emp_vals['job_name'] = position_name
            if emp_vals:
                emp.with_context(in_job_history_logging=True).write(emp_vals)

            old_wage = round_half_up_wage(old.get('wage', 0.0))
            new_grade = emp.job_grade
            grade_changed = (old['job_grade'] != new_grade_id)
            ctx_offer_wage = self.env.context.get('recruitment_offer_salary')

            if ctx_offer_wage and float(ctx_offer_wage) > 0:
                new_wage = round_half_up_wage(ctx_offer_wage)
            elif grade_changed and new_grade:
                if reason == 'demotion':
                    new_wage = old_wage
                elif reason == 'recruitment':
                    new_wage = old_wage if old_wage > 0 else round_half_up_wage(self._calculate_grade_step_salary(new_grade, 0.0))
                elif ctx_new_wage and float(ctx_new_wage) > 0:
                    new_wage = round_half_up_wage(ctx_new_wage)
                else:
                    new_wage = round_half_up_wage(self._calculate_grade_step_salary(new_grade, old_wage))
            else:
                new_wage = old_wage

            contracts = self.env['hr.version'].search([
                ('employee_id', '=', emp.id),
                ('state', 'in', ['open', 'probation', 'draft'])
            ])
            if not contracts and hasattr(emp, 'contract_id') and emp.contract_id:
                contracts = emp.contract_id

            if contracts:
                contract_vals = {}
                version_fields = self.env['hr.version']._fields
                if reason != 'demotion' and new_wage and 'wage' in version_fields:
                    contract_vals['wage'] = new_wage
                if new_grade_id and 'job_grade' in version_fields:
                    contract_vals['job_grade'] = new_grade_id
                if new_job_id and 'job_id' in version_fields:
                    contract_vals['job_id'] = new_job_id
                if new_job_id and 'job_position' in version_fields:
                    contract_vals['job_position'] = new_job_id
                if new_ou_id and 'operating_unit_id' in version_fields:
                    contract_vals['operating_unit_id'] = new_ou_id
                if new_dept_id and 'department_id' in version_fields:
                    contract_vals['department_id'] = new_dept_id

                if contract_vals:
                    w_source = reason if reason in ('promotion', 'demotion', 'recruitment') else ('promotion' if grade_changed else 'workflow')
                    contracts.with_context(
                        wage_history_source=w_source,
                        wage_history_effective_date=eff_date,
                        wage_history_reason=f"Job History ({reason})",
                    ).write(contract_vals)

            # Determine reason_for_movement and transfer_initiation_type
            pos_changed = (old['job_position'] != new_job_id)
            ou_changed = (old['default_operating_unit_id'] != new_ou_id)

            ctx_mov_reason = self.env.context.get('reason_for_movement') or self.env.context.get('movement_reason')
            if ctx_mov_reason:
                determined_movement_reason = ctx_mov_reason
            elif reason and self.env['hr.job.history'].map_reason_for_change_to_movement(reason):
                determined_movement_reason = self.env['hr.job.history'].map_reason_for_change_to_movement(reason)
            elif reason == 'demotion' or self.env.context.get('demotion'):
                determined_movement_reason = 'placement'
            elif grade_changed and pos_changed:
                determined_movement_reason = 'promotion'
            elif not grade_changed and pos_changed:
                determined_movement_reason = 'lateral_transfer'
            elif not grade_changed and not pos_changed and ou_changed:
                determined_movement_reason = 'transfer'
            elif grade_changed:
                determined_movement_reason = 'promotion'
            else:
                determined_movement_reason = 'transfer' if ou_changed else 'lateral_transfer'

            ctx_init_type = self.env.context.get('transfer_initiation_type')
            if ctx_init_type:
                determined_init_type = ctx_init_type
            elif (self.env.context.get('transfer_request_id') or
                  self.env.context.get('from_transfer_request') or
                  self.env.context.get('from_transfer_vacancy')):
                determined_init_type = 'self_initiated'
            else:
                determined_init_type = 'bank_initiated'

            # 1. Job History ALWAYS logs ALL movements (Promotion, Lateral Transfer, Transfer, Assignment, Placement, etc.)
            existing_jh = JobHistory.search([
                ('employee_id', '=', emp.id),
                ('job_history_start_date', '=', eff_date),
                ('to_operating_unit_id', '=', new_ou_id or False),
                ('to_job_id', '=', new_job_id or False),
                ('to_grade_id', '=', new_grade_id or False),
                ('reason_for_movement', '=', determined_movement_reason),
            ], limit=1)
            if not existing_jh:
                open_history = JobHistory.search([
                    ('employee_id', '=', emp.id),
                    ('job_history_end_date', '=', False),
                ], order='job_history_start_date desc', limit=1)

                if open_history:
                    end_d = eff_date
                    if open_history.job_history_start_date and open_history.job_history_start_date > end_d:
                        end_d = open_history.job_history_start_date
                    open_history.job_history_end_date = end_d

                JobHistory.create({
                    'employee_id': emp.id,
                    'from_job_id': old['job_position'],
                    'to_job_id': new_job_id,
                    'from_grade_id': old['job_grade'],
                    'to_grade_id': new_grade_id,
                    'from_operating_unit_id': old['default_operating_unit_id'],
                    'to_operating_unit_id': new_ou_id,
                    'from_department_id': old['department_id'],
                    'to_department_id': new_dept_id,
                    'old_wage': old_wage,
                    'new_wage': new_wage,
                    'position': position_name,
                    'job_history_start_date': eff_date,
                    'reason_for_change': (
                        reason if reason in ('promotion', 'transfer', 'lateral_transfer', 'demotion', 'acting_role', 'recruitment', 'resignation', 'termination')
                        else ('promotion' if grade_changed else ('lateral_transfer' if pos_changed else 'transfer'))
                    ),
                    'reason_for_movement': determined_movement_reason,
                    'transfer_initiation_type': determined_init_type,
                    'transfer_reason': self.env.context.get('transfer_reason') or False,
                })

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            new_job_id = vals.get('job_id') or vals.get('job_position')
            if new_job_id:
                vals.setdefault('job_id', new_job_id)
                vals.setdefault('job_position', new_job_id)
                if 'job_grade' not in vals:
                    job = self.env['hr.job'].sudo().browse(new_job_id)
                    ou = self.env['operating.unit'].sudo().browse(vals['default_operating_unit_id']) if vals.get('default_operating_unit_id') else False
                    grade = self.env['hr.job.history']._resolve_position_grade(job, ou)
                    if grade:
                        vals['job_grade'] = grade.id
        employees = super().create(vals_list)
        for emp in employees:
            job_id = self._get_job_id(emp)
            version_wage = self.env['hr.job.history']._get_employee_version_wage(emp)
            ctx_offer_wage = self.env.context.get('recruitment_offer_salary')
            if job_id or emp.job_grade or version_wage or ctx_offer_wage:
                initial_wage = 0.0
                if ctx_offer_wage and float(ctx_offer_wage) > 0:
                    new_wage = round_half_up_wage(ctx_offer_wage)
                elif version_wage and version_wage > 0:
                    # Preserve initial salary explicitly supplied at creation (e.g. Offer Letter salary)
                    new_wage = round_half_up_wage(version_wage)
                else:
                    new_wage = self._calculate_grade_step_salary(emp.job_grade, 0.0) if emp.job_grade else 0.0

                contracts = self.env['hr.version'].search([
                    ('employee_id', '=', emp.id),
                    ('state', 'in', ['open', 'probation', 'draft'])
                ])
                if not contracts and hasattr(emp, 'contract_id') and emp.contract_id:
                    contracts = emp.contract_id

                if contracts and (new_wage or emp.job_grade or job_id or emp.default_operating_unit_id or emp.department_id):
                    version_fields = self.env['hr.version']._fields
                    for contract in contracts:
                        contract_vals = {}
                        if new_wage and 'wage' in version_fields:
                            cur_c_wage = round_half_up_wage(getattr(contract, 'wage', 0.0))
                            if cur_c_wage != new_wage:
                                contract_vals['wage'] = new_wage
                        if emp.job_grade and 'job_grade' in version_fields and contract.job_grade != emp.job_grade:
                            contract_vals['job_grade'] = emp.job_grade.id
                        if job_id and 'job_id' in version_fields and contract.job_id.id != job_id:
                            contract_vals['job_id'] = job_id
                        if emp.default_operating_unit_id and 'operating_unit_id' in version_fields and contract.operating_unit_id != emp.default_operating_unit_id:
                            contract_vals['operating_unit_id'] = emp.default_operating_unit_id.id
                        if emp.department_id and 'department_id' in version_fields and contract.department_id != emp.department_id:
                            contract_vals['department_id'] = emp.department_id.id
                        if contract_vals:
                            contract.with_context(
                                wage_history_source='recruitment',
                                wage_history_effective_date=fields.Date.context_today(self),
                                wage_history_reason='Initial Employee Onboarding',
                            ).write(contract_vals)

                job_obj = self.env['hr.job'].browse(job_id) if job_id else False
                position_name = job_obj.name if job_obj else False

                self.env['hr.job.history'].create({
                    'employee_id': emp.id,
                    'to_job_id': job_id,
                    'to_grade_id': emp.job_grade.id if emp.job_grade else False,
                    'to_operating_unit_id': emp.default_operating_unit_id.id if emp.default_operating_unit_id else False,
                    'to_department_id': emp.department_id.id if emp.department_id else False,
                    'old_wage': initial_wage,
                    'new_wage': new_wage,
                    'position': position_name,
                    'job_history_start_date': fields.Date.context_today(self),
                    'reason_for_change': 'recruitment',
                })
                if new_wage and new_wage > 0 and 'hr.wage.history' in self.env:
                    WageHist = self.env['hr.wage.history'].sudo()
                    if not WageHist.search([('employee_id', '=', emp.id)], limit=1):
                        WageHist._record_wage_change(
                            employee=emp,
                            old_wage=0.0,
                            new_wage=new_wage,
                            start_date=fields.Date.context_today(self),
                            source_type='recruitment',
                            reason='Initial Employee Onboarding',
                        )
        return employees

    # ── Experience Letter Helper Methods ─────────────────────────
    def get_experience_letter_salutation(self):
        """Determine employee salutation based on gender and marital status."""
        self.ensure_one()
        gender = (self.gender or '').strip().lower()
        if gender in ('female', 'f'):
            return 'W/y'
        return 'Ato' 

    def get_experience_letter_pronouns(self):
        """Returns pronouns dictionary based on employee gender."""
        self.ensure_one()
        gender = (self.gender or '').strip().lower()
        if gender in ('female', 'f'):
            return {
                'subj': 'She',
                'subj_lower': 'she',
                'obj': 'her',
                'poss': 'her',
                'poss_cap': 'Her',
            }
        return {
            'subj': 'He',
            'subj_lower': 'he',
            'obj': 'him',
            'poss': 'his',
            'poss_cap': 'His',
        }

    def get_experience_letter_ref_no(self):
        """Returns official formatted reference number for experience letter."""
        self.ensure_one()
        seq = self.env['ir.sequence'].next_by_code('employee.experience.letter')
        if seq:
            ref_no = seq
        else:
            digits = ''.join(filter(str.isdigit, str(self.identification_id or self.barcode or self.id))) or str(self.id)
            year_suffix = fields.Date.context_today(self).strftime('%y')
            ref_no = f"BB/POMD-PSR/{digits}/0{year_suffix}"
        ref_map = self.env.context.get('_exp_letter_ref_map')
        if isinstance(ref_map, dict):
            ref_map.setdefault(self.id, []).append(ref_no)
        return ref_no

    def get_sorted_job_history(self):
        """Returns employee's job history records sorted in ascending chronological order,
        including the active/current position ending with 'To date.' without duplicating
        or re-appending the current position."""
        self.ensure_one()

        class _JobHistoryItem:
            def __init__(self, job_id, position, start_date, end_date):
                self.job_id = job_id
                self.position = position or (job_id.name if job_id else '')
                self.job_history_start_date = start_date
                self.job_history_end_date = end_date

            def __bool__(self):
                return True

        raw_histories = []
        if hasattr(self, 'job_history_ids') and self.job_history_ids:
            raw_histories = list(self.job_history_ids.sorted(
                key=lambda h: (h.job_history_start_date or date.min, h.id or 0)
            ))

        items = []
        for h in raw_histories:
            pos_name = (h.job_id and h.job_id.name) or getattr(h, 'position', '') or ''
            items.append(_JobHistoryItem(
                job_id=h.job_id,
                position=pos_name,
                start_date=h.job_history_start_date,
                end_date=h.job_history_end_date
            ))

        # Merge consecutive entries for the exact same position
        merged_items = []
        for itm in items:
            pos_key = (itm.position or '').strip().lower()
            if not pos_key:
                continue
            if merged_items and (merged_items[-1].position or '').strip().lower() == pos_key:
                prev = merged_items[-1]
                if itm.job_history_start_date and (not prev.job_history_start_date or itm.job_history_start_date < prev.job_history_start_date):
                    prev.job_history_start_date = itm.job_history_start_date
                if not itm.job_history_end_date or not prev.job_history_end_date:
                    prev.job_history_end_date = False
                elif itm.job_history_end_date > prev.job_history_end_date:
                    prev.job_history_end_date = itm.job_history_end_date
            else:
                merged_items.append(itm)

        current_job = self.job_id or self.env['hr.job']
        current_pos = (
            (self.job_id and self.job_id.name)
            or getattr(self, 'job_title', False)
            or (getattr(self, 'job_position', False) and self.job_position.name)
            or ''
        ).strip()

        if not merged_items:
            current_start = False
            if hasattr(self, 'first_contract_date') and self.first_contract_date:
                current_start = self.first_contract_date
            elif hasattr(self, 'contract_id') and self.contract_id and self.contract_id.date_start:
                current_start = self.contract_id.date_start
            elif self.create_date:
                current_start = self.create_date.date()
            else:
                current_start = fields.Date.context_today(self)

            merged_items.append(_JobHistoryItem(
                job_id=current_job,
                position=current_pos,
                start_date=current_start,
                end_date=False
            ))
        else:
            last_item = merged_items[-1]
            last_pos_lower = (last_item.position or '').strip().lower()
            curr_pos_lower = current_pos.lower()
            is_same_position = (
                (last_item.job_id and self.job_id and last_item.job_id == self.job_id)
                or (last_pos_lower and curr_pos_lower and last_pos_lower == curr_pos_lower)
            )

            if is_same_position:
                # Already in this position - keep its original start date, set end date to "To date."
                last_item.job_history_end_date = False
                if current_job and not last_item.job_id:
                    last_item.job_id = current_job
                if current_pos:
                    last_item.position = current_pos
            else:
                current_start = False
                if last_item.job_history_end_date:
                    current_start = last_item.job_history_end_date + timedelta(days=1)

                if hasattr(self, 'employee_transfer_ids') and self.employee_transfer_ids:
                    transfers = self.employee_transfer_ids.sorted(
                        key=lambda t: t.start_date or t.date or fields.Date.min
                    )
                    if transfers:
                        t_date = transfers[-1].start_date or transfers[-1].date
                        if t_date and (not current_start or t_date > current_start):
                            current_start = t_date

                if not current_start:
                    if hasattr(self, 'first_contract_date') and self.first_contract_date:
                        current_start = self.first_contract_date
                    elif hasattr(self, 'contract_id') and self.contract_id and self.contract_id.date_start:
                        current_start = self.contract_id.date_start
                    elif self.create_date:
                        current_start = self.create_date.date()
                    else:
                        current_start = fields.Date.context_today(self)

                merged_items.append(_JobHistoryItem(
                    job_id=current_job,
                    position=current_pos,
                    start_date=current_start,
                    end_date=False
                ))

        # Close intermediate open dates if any item before the last one is open
        for i in range(len(merged_items) - 1):
            if not merged_items[i].job_history_end_date and merged_items[i+1].job_history_start_date:
                merged_items[i].job_history_end_date = merged_items[i+1].job_history_start_date - timedelta(days=1)

        return merged_items

    def get_experience_letter_start_date(self):
        """Returns the earliest start date formatted as YYYY-MM-DD."""
        self.ensure_one()
        if hasattr(self, 'first_contract_date') and self.first_contract_date:
            return self.first_contract_date.strftime('%Y-%m-%d')
        histories = self.get_sorted_job_history()
        if histories and histories[0].job_history_start_date:
            return histories[0].job_history_start_date.strftime('%Y-%m-%d')
        if hasattr(self, 'contract_id') and self.contract_id and self.contract_id.date_start:
            return self.contract_id.date_start.strftime('%Y-%m-%d')
        if self.create_date:
            return self.create_date.strftime('%Y-%m-%d')
        return fields.Date.context_today(self).strftime('%Y-%m-%d')

    def _amount_to_words_title_en(self, amt):
        """Convert a numerical amount to English words in Title Case."""
        ones = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
                'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
                'Seventeen', 'Eighteen', 'Nineteen']
        tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']

        def helper(num):
            if num < 20:
                return ones[num]
            elif num < 100:
                rem = num % 10
                return tens[num // 10] + ('-' + ones[rem] if rem else '')
            elif num < 1000:
                rem = num % 100
                return ones[num // 100] + ' Hundred' + (' ' + helper(rem) if rem else '')
            elif num < 1000000:
                thousands = num // 1000
                rem = num % 1000
                return helper(thousands) + ' Thousand' + (' ' + helper(rem) if rem else '')
            elif num < 1000000000:
                millions = num // 1000000
                rem = num % 1000000
                return helper(millions) + ' Million' + (' ' + helper(rem) if rem else '')
            else:
                billions = num // 1000000000
                rem = num % 1000000000
                return helper(billions) + ' Billion' + (' ' + helper(rem) if rem else '')

        amt = round(float(amt), 2)
        int_part = int(amt)
        cents = int(round((amt - int_part) * 100))
        res = helper(int_part).strip() if int_part > 0 else 'Zero'
        if cents > 0:
            res += f' and {cents:02d}/100'
        return res

    def get_experience_letter_salary_info(self):
        """Fetches employee's monthly gross wage from contract, grade, or history,
        returning both formatted numeric string and Title Case words."""
        self.ensure_one()
        wage = 0.0

        # 1. From hr.version contract
        if 'hr.version' in self.env:
            contracts = self.env['hr.version'].search([
                ('employee_id', '=', self.id),
                ('state', 'in', ['open', 'probation', 'draft'])
            ], order='id desc', limit=1)
            if contracts:
                if getattr(contracts, 'wage', 0.0):
                    wage = contracts.wage
                elif getattr(contracts, 'base_salary', 0.0):
                    wage = contracts.base_salary

        # 2. From standard hr.contract
        if not wage and hasattr(self, 'contract_id') and self.contract_id and getattr(self.contract_id, 'wage', 0.0):
            wage = self.contract_id.wage

        # 3. From job grade structure
        if not wage:
            grade = getattr(self, 'job_grade', False) or getattr(self, 'grade_id', False)
            if grade:
                if hasattr(self, '_calculate_grade_step_salary'):
                    wage = self._calculate_grade_step_salary(grade, 0.0)
                elif getattr(grade, 'base_salary', False):
                    wage = grade.base_salary

        # 4. From latest job history row
        if not wage and hasattr(self, 'job_history_ids') and self.job_history_ids:
            latest = self.job_history_ids.sorted(
                key=lambda h: (h.job_history_start_date or fields.Date.min, h.id or 0),
                reverse=True
            )[:1]
            if latest and latest.new_wage:
                wage = latest.new_wage

        fig_str = f"{wage:,.2f}" if wage else "0.00"
        words_str = self._amount_to_words_title_en(wage) if wage else "Zero"
        return {
            'amount': wage,
            'figure': fig_str,
            'words': words_str,
        }

    def get_experience_letter_signatory_name(self):
        """Returns signatory name from system parameter, signatory config, or default."""
        param_name = self.env['ir.config_parameter'].sudo().get_param('hr_experience_letter_signatory')
        if param_name:
            return param_name
        if 'recruitment.signatory.config' in self.env:
            try:
                sig = self.env['recruitment.signatory.config'].sudo().get_active_signatory(doc_type='experience_letter')
                if not sig:
                    sig = self.env['recruitment.signatory.config'].sudo().search([('active', '=', True)], limit=1)
                if sig and sig.signatory_name:
                    return sig.signatory_name
            except Exception:
                pass
        return 'Melesse Leykun'

    def get_experience_letter_signatory_title(self):
        """Returns signatory title from system parameter, signatory config, or default."""
        param_title = self.env['ir.config_parameter'].sudo().get_param('hr_experience_letter_signatory_title')
        if param_title:
            return param_title
        if 'recruitment.signatory.config' in self.env:
            try:
                sig = self.env['recruitment.signatory.config'].sudo().get_active_signatory(doc_type='experience_letter')
                if not sig:
                    sig = self.env['recruitment.signatory.config'].sudo().search([('active', '=', True)], limit=1)
                if sig and sig.signatory_title:
                    return sig.signatory_title
            except Exception:
                pass
        return 'Manager- People Service and Reward Division'

    def get_experience_letter_signature_stamp(self):
        """Returns Base64 data URI of authorized signature and official rubber stamp."""
        self.ensure_one()
        if 'recruitment.signatory.config' in self.env:
            try:
                sig = self.env['recruitment.signatory.config'].sudo().get_active_signatory(doc_type='experience_letter')
                if not sig:
                    sig = self.env['recruitment.signatory.config'].sudo().search([('active', '=', True)], limit=1)
                if sig and hasattr(sig, 'get_signature_stamp_base64'):
                    b64 = sig.get_signature_stamp_base64()
                    if b64:
                        return b64
            except Exception:
                pass

        comp = self.company_id or self.env.company
        if hasattr(comp, 'certificate_signature') and comp.certificate_signature:
            raw = comp.certificate_signature
            b64_str = raw.decode('utf-8') if isinstance(raw, bytes) else str(raw)
            return f"data:image/png;base64,{b64_str}"

        return ""

    def get_experience_letter_logo_data_uri(self):
        """Returns base64 data URI of the official Bunna Bank logo for experience letters."""
        import base64
        import os
        try:
            curr_dir = os.path.dirname(os.path.abspath(__file__))
            module_dir = os.path.dirname(curr_dir)
            logo_path = os.path.join(module_dir, 'static', 'src', 'img', 'bunna_logo.jpg')
            if os.path.exists(logo_path):
                with open(logo_path, 'rb') as f:
                    encoded = base64.b64encode(f.read()).decode('utf-8')
                    return f"data:image/jpeg;base64,{encoded}"
        except Exception:
            pass
        if hasattr(self, 'company_id') and self.company_id and self.company_id.logo:
            raw = self.company_id.logo
            b64_str = raw.decode('utf-8') if isinstance(raw, bytes) else str(raw)
            return f"data:image/png;base64,{b64_str}"
        return "/hr_employee_custom/static/src/img/bunna_logo.jpg"