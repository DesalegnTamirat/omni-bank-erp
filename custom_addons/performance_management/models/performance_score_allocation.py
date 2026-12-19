# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError


def _get_open_fiscal_year_ids(env):
    """Return active fiscal years whose date range includes today."""
    return env['performance.fiscal.year']._get_open_fiscal_year_ids()


class PerformanceScoreAllocation(models.Model):
    _name = 'performance.score.allocation'
    _description = 'Performance Score Allocation Configuration'
    _order = 'work_unit_type'

    name = fields.Char(
        string='Name',
        compute='_compute_name',
        store=True,
    )
    work_unit_type = fields.Selection(
        selection=[
            ('branch', 'Branch'),
            ('sub_branch', 'Sub-Branch'),
            ('head_office', 'Head Office'),
            ('regional_office', 'Regional Office'),
            ('district_office', 'District Office'),
            ('area_office', 'Area Office'),
            ('service_center', 'Service Center'),
            ('other', 'Other'),
        ],
        string='Work Unit Type',
        required=True,
        index=True,
        help='Operating unit classification type (e.g. Branch, Head Office, District).',
    )
    work_unit_weight = fields.Float(
        string='Operating Unit Share (%)',
        required=True,
        default=50.0,
        digits=(5, 2),
        help='Percentage weight of the Operating Unit / Work Unit score in the final Tier 3 average score.',
    )
    employee_weight = fields.Float(
        string='Employee Share (%)',
        compute='_compute_employee_weight',
        store=True,
        readonly=False,
        required=True,
        digits=(5, 2),
        help='Percentage weight of the Employee Individual score in the final Tier 3 average score.',
    )
    active = fields.Boolean(
        string='Active',
        default=True,
    )
    description = fields.Text(
        string='Description',
        help='Optional explanatory notes for this allocation rule.',
    )

    @api.depends('work_unit_weight')
    def _compute_employee_weight(self):
        for rec in self:
            if rec.work_unit_weight is not False and rec.work_unit_weight is not None:
                rec.employee_weight = max(0.0, min(100.0, round(100.0 - (rec.work_unit_weight or 0.0), 2)))
            else:
                rec.employee_weight = 50.0

    @api.onchange('work_unit_weight')
    def _onchange_work_unit_weight(self):
        if self.work_unit_weight is not False and self.work_unit_weight is not None:
            self.employee_weight = max(0.0, min(100.0, round(100.0 - (self.work_unit_weight or 0.0), 2)))

    @api.onchange('employee_weight')
    def _onchange_employee_weight(self):
        if self.employee_weight is not False and self.employee_weight is not None:
            self.work_unit_weight = max(0.0, min(100.0, round(100.0 - (self.employee_weight or 0.0), 2)))

    @api.depends('work_unit_type', 'work_unit_weight', 'employee_weight')
    def _compute_name(self):
        type_dict = dict(self._fields['work_unit_type'].selection)
        for rec in self:
            type_label = type_dict.get(rec.work_unit_type, rec.work_unit_type or 'General')
            rec.name = f"{type_label} (OU: {rec.work_unit_weight:.0f}% / Individual: {rec.employee_weight:.0f}%)"

    @api.constrains('work_unit_type')
    def _check_unique_work_unit_type(self):
        for rec in self:
            dup = self.search([
                ('id', '!=', rec.id),
                ('work_unit_type', '=', rec.work_unit_type),
            ], limit=1)
            if dup:
                type_label = dict(self._fields['work_unit_type'].selection).get(rec.work_unit_type, rec.work_unit_type)
                raise ValidationError(f"A score allocation configuration already exists for work unit type '{type_label}'.")

    @api.constrains('work_unit_weight', 'employee_weight')
    def _check_weights(self):
        for rec in self:
            if rec.work_unit_weight < 0.0 or rec.work_unit_weight > 100.0:
                raise ValidationError("Operating Unit Share (%) must be between 0% and 100%.")
            if rec.employee_weight < 0.0 or rec.employee_weight > 100.0:
                raise ValidationError("Employee Share (%) must be between 0% and 100%.")
            if round(rec.work_unit_weight + rec.employee_weight, 2) != 100.0:
                raise ValidationError(
                    f"The sum of Operating Unit Share ({rec.work_unit_weight}%) and Employee Share ({rec.employee_weight}%) must equal 100%."
                )

    def _recompute_t3_appraisals(self):
        open_fy_ids = _get_open_fiscal_year_ids(self.env)
        if not open_fy_ids:
            return
        appraisals = self.env['t3.appraisal'].sudo().search([
            ('fiscal_year_id', 'in', open_fy_ids),
        ])
        if appraisals:
            appraisals._compute_work_unit_score()
            appraisals._compute_average_score()
            appraisals._compute_performance_rating()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'work_unit_weight' in vals and 'employee_weight' not in vals:
                vals['employee_weight'] = max(0.0, min(100.0, round(100.0 - (vals['work_unit_weight'] or 0.0), 2)))
            elif 'employee_weight' in vals and 'work_unit_weight' not in vals:
                vals['work_unit_weight'] = max(0.0, min(100.0, round(100.0 - (vals['employee_weight'] or 0.0), 2)))
        records = super().create(vals_list)
        records._recompute_t3_appraisals()
        return records

    def write(self, vals):
        res = super().write(vals)
        self._recompute_t3_appraisals()
        return res

    def unlink(self):
        res = super().unlink()
        self._recompute_t3_appraisals()
        return res


class PerformanceT2ScoreAllocation(models.Model):
    _name = 'performance.t2.score.allocation'
    _description = 'Tier 2 Score Allocation Configuration'
    _order = 'target_operating_unit_id, target_job_id, id'

    name = fields.Char(
        string='Rule Name',
        compute='_compute_name',
        store=True,
    )
    target_job_id = fields.Many2one(
        'hr.job',
        string='Target Job Position',
        index=True,
        help='Tier 2 Job Position receiving the score allocation (leave empty to match any position in the Target Operating Unit).',
    )
    target_operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Target Operating Unit',
        index=True,
        help='Tier 2 Operating Unit receiving the score allocation (leave empty to match any Operating Unit with the Target Job Position).',
    )
    source_tier = fields.Selection(
        selection=[
            ('auto', 'Auto (Tier 2 or Tier 1 Corporate)'),
            ('tier2', 'Tier 2 Appraisal'),
            ('tier1', 'Tier 1 (Corporate Appraisal)'),
        ],
        string='Source Appraisal Tier',
        default='auto',
        required=True,
        help='Which appraisal tier supplies the source score.',
    )
    source_job_id = fields.Many2one(
        'hr.job',
        string='Source Job Position',
        help='Job Position whose appraisal supplies the source score.',
    )
    source_operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Source Operating Unit',
        help='Operating Unit whose appraisal supplies the source score.',
    )
    eligible_target_job_ids = fields.Many2many(
        'hr.job',
        compute='_compute_eligible_job_ids',
        string='Eligible Target Positions',
    )
    eligible_source_job_ids = fields.Many2many(
        'hr.job',
        compute='_compute_eligible_job_ids',
        string='Eligible Source Positions',
    )
    source_weight = fields.Float(
        string='Source Share (%)',
        required=True,
        default=50.0,
        digits=(5, 2),
        help='Percentage weight taken from the Source Position / Operating Unit appraisal.',
    )
    own_weight = fields.Float(
        string='Own Score Share (%)',
        compute='_compute_own_weight',
        precompute=True,
        store=True,
        readonly=False,
        required=True,
        default=50.0,
        digits=(5, 2),
        help='Percentage weight kept from this Tier 2 appraisal own KPI score.',
    )
    active = fields.Boolean(
        string='Active',
        default=True,
    )
    description = fields.Text(
        string='Description',
        help='Optional explanatory notes for this Tier 2 allocation rule.',
    )

    @api.model
    def _same_name_job_ids(self, job):
        """Return all hr.job records sharing the same trimmed job title (handles duplicate department jobs)."""
        if not job or not job.name:
            return job.ids if job else []
        norm = job.name.strip().lower()
        candidates = self.env['hr.job'].sudo().search([('name', '=ilike', job.name.strip())])
        matched = candidates.filtered(lambda j: (j.name or '').strip().lower() == norm)
        return matched.ids or [job.id]

    @api.model
    def _get_deduplicated_job_ids(self, include_corporate_sources=False, extra_jobs=None):
        """Collect eligible managerial / scorecard job positions and deduplicate identical titles."""
        Job = self.env['hr.job'].sudo()
        OU = self.env['operating.unit'].sudo()
        Emp = self.env['hr.employee'].sudo()
        T2Sc = self.env['t2.scorecard'].sudo()
        T2App = self.env['t2.appraisal'].sudo()

        ous = OU.search([('active', '=', True)])
        t2_sc = T2Sc.search([])
        t2_app = T2App.search([])

        preferred_jobs = (
            ous.mapped('manager_id.job_id')
            | t2_sc.mapped('job_id')
            | t2_sc.mapped('employee_id.job_id')
            | t2_app.mapped('job_id')
            | t2_app.mapped('employee_id.job_id')
        )
        if 'is_managerial' in Job._fields:
            preferred_jobs |= Job.search([('is_managerial', '=', True)])

        if include_corporate_sources:
            CorpSc = self.env['corporate.scorecard'].sudo()
            CorpApp = self.env['corporate.appraisal'].sudo()
            corp_sc = CorpSc.search([])
            corp_app = CorpApp.search([])
            preferred_jobs |= (
                corp_sc.mapped('job_id')
                | corp_sc.mapped('employee_id.job_id')
                | corp_app.mapped('job_id')
                | corp_app.mapped('employee_id.job_id')
            )
            target_names = {(j.name or '').strip().lower() for j in preferred_jobs if j.name}
            if target_names:
                matching_emps = Emp.search([('active', '=', True), ('job_id', '!=', False)]).filtered(
                    lambda e: (e.job_id.name or '').strip().lower() in target_names
                )
                preferred_jobs |= matching_emps.mapped('parent_id.job_id') | matching_emps.mapped('coach_id.job_id')
            if 'parent_unit' in OU._fields:
                preferred_jobs |= ous.mapped('parent_unit.manager_id.job_id')

        if extra_jobs:
            preferred_jobs = extra_jobs | preferred_jobs

        if not preferred_jobs:
            preferred_jobs = Job.search([])

        seen_names = set()
        unique_ids = []
        for job in preferred_jobs:
            key = (job.name or '').strip().lower()
            if not key or key in seen_names:
                continue
            seen_names.add(key)
            unique_ids.append(job.id)
        return unique_ids

    @api.depends('target_job_id', 'source_job_id')
    def _compute_eligible_job_ids(self):
        base_target_ids = self._get_deduplicated_job_ids(include_corporate_sources=False)
        base_source_ids = self._get_deduplicated_job_ids(include_corporate_sources=True)
        for rec in self:
            if rec.target_job_id and rec.target_job_id.id not in base_target_ids:
                rec.eligible_target_job_ids = [(6, 0, self._get_deduplicated_job_ids(
                    include_corporate_sources=False, extra_jobs=rec.target_job_id
                ))]
            else:
                rec.eligible_target_job_ids = [(6, 0, base_target_ids)]

            if rec.source_job_id and rec.source_job_id.id not in base_source_ids:
                rec.eligible_source_job_ids = [(6, 0, self._get_deduplicated_job_ids(
                    include_corporate_sources=True, extra_jobs=rec.source_job_id
                ))]
            else:
                rec.eligible_source_job_ids = [(6, 0, base_source_ids)]

    def _canonicalize_job(self, job, eligible_jobs):
        """Return the deduplicated job record matching `job` by id or normalized title."""
        if not job:
            return self.env['hr.job'].browse()
        if job.id in eligible_jobs.ids:
            return job
        norm = (job.name or '').strip().lower()
        match = eligible_jobs.filtered(lambda j: (j.name or '').strip().lower() == norm)[:1]
        return match or job

    def _detect_source_tier(self, src_emps, src_job):
        """Infer whether a source position/employee belongs to Tier 1 Corporate or Tier 2."""
        CorpApp = self.env['corporate.appraisal'].sudo()
        CorpSc = self.env['corporate.scorecard'].sudo()
        T2App = self.env['t2.appraisal'].sudo()
        T2Sc = self.env['t2.scorecard'].sudo()

        same_job_ids = self._same_name_job_ids(src_job) if src_job else []
        if src_emps:
            if CorpApp.search_count([('employee_id', 'in', src_emps.ids)]) or CorpSc.search_count([('employee_id', 'in', src_emps.ids)]):
                return 'tier1'
        if same_job_ids:
            corp_job_dom = ['|', ('job_id', 'in', same_job_ids), ('employee_id.job_id', 'in', same_job_ids)]
            if CorpApp.search_count(corp_job_dom) or CorpSc.search_count(corp_job_dom):
                return 'tier1'
            t2_job_dom = ['|', ('job_id', 'in', same_job_ids), ('employee_id.job_id', 'in', same_job_ids)]
            if T2App.search_count(t2_job_dom) or T2Sc.search_count(t2_job_dom):
                return 'tier2'
        if src_emps:
            if T2App.search_count([('employee_id', 'in', src_emps.ids)]) or T2Sc.search_count([('employee_id', 'in', src_emps.ids)]):
                return 'tier2'
            # Top-level executive (no manager above them) maps to Corporate Tier 1
            if not any(src_emps.mapped('parent_id')):
                return 'tier1'
            return 'tier2'
        return 'auto'

    def _infer_target_and_source_context(self, job=None, ou=None):
        """Resolve employees for target position/OU, their unique OU, and their manager's position/OU/tier."""
        Emp = self.env['hr.employee'].sudo()
        OU = self.env['operating.unit'].sudo()
        T2Sc = self.env['t2.scorecard'].sudo()
        T2App = self.env['t2.appraisal'].sudo()

        same_job_ids = self._same_name_job_ids(job) if job else []
        target_emps = Emp.browse()
        target_ous = OU.browse()

        if ou:
            target_ous |= ou
            if ou.manager_id:
                target_emps |= ou.manager_id
            ou_emps = Emp.search([('active', '=', True), ('default_operating_unit_id', '=', ou.id)])
            if same_job_ids:
                ou_emps = ou_emps.filtered(lambda e: e.job_id.id in same_job_ids)
            target_emps |= ou_emps
            target_emps |= (
                T2Sc.search([('operating_unit_id', '=', ou.id)]).mapped('employee_id')
                | T2App.search([('operating_unit_id', '=', ou.id)]).mapped('employee_id')
            )
            if same_job_ids:
                filtered = target_emps.filtered(lambda e: e.job_id.id in same_job_ids)
                if filtered:
                    target_emps = filtered
        elif same_job_ids:
            target_emps |= Emp.search([('active', '=', True), ('job_id', 'in', same_job_ids)])
            t2_sc_recs = T2Sc.search(['|', ('job_id', 'in', same_job_ids), ('employee_id.job_id', 'in', same_job_ids)])
            t2_app_recs = T2App.search(['|', ('job_id', 'in', same_job_ids), ('employee_id.job_id', 'in', same_job_ids)])
            target_emps |= t2_sc_recs.mapped('employee_id') | t2_app_recs.mapped('employee_id')
            if target_emps:
                target_ous |= OU.search([('active', '=', True), ('manager_id', 'in', target_emps.ids)])
                target_ous |= target_emps.mapped('default_operating_unit_id').filtered('active')
            target_ous |= (t2_sc_recs.mapped('operating_unit_id') | t2_app_recs.mapped('operating_unit_id')).filtered('active')

        target_emps = target_emps.filtered('active')

        # Find managers/coaches for those target employees (and fallback to parent OU manager / scorecard manager)
        mgr_emps = Emp.browse()
        for emp in target_emps:
            if emp.parent_id:
                mgr_emps |= emp.parent_id
            elif emp.coach_id:
                mgr_emps |= emp.coach_id
        if 'parent_unit' in OU._fields and target_ous:
            for unit in target_ous:
                if unit.parent_unit and unit.parent_unit.manager_id:
                    mgr_emps |= unit.parent_unit.manager_id
        if not mgr_emps and (target_emps or target_ous):
            dom = [('employee_id', 'in', target_emps.ids)] if target_emps else [('operating_unit_id', 'in', target_ous.ids)]
            mgr_emps |= T2Sc.search(dom).mapped('manager_id') | T2App.search(dom).mapped('manager_id')

        mgr_emps = mgr_emps.filtered('active')
        return target_emps, target_ous, mgr_emps

    def _autofill_source_from_managers(self, mgr_emps):
        OU = self.env['operating.unit'].sudo()
        mgr_job_names = {
            (emp.job_id.name or '').strip().lower(): emp.job_id
            for emp in mgr_emps if emp.job_id and emp.job_id.name
        }
        src_job = False
        if len(mgr_job_names) == 1:
            raw_job = next(iter(mgr_job_names.values()))
            src_job = self._canonicalize_job(raw_job, self.eligible_source_job_ids)
            self.source_job_id = src_job.id
        elif len(mgr_job_names) > 1:
            # Multiple distinct manager titles exist; do not pick an ambiguous one
            self.source_job_id = False
        else:
            src_job = self.source_job_id

        src_ous = OU.search([('active', '=', True), ('manager_id', 'in', mgr_emps.ids)]) if mgr_emps else OU.browse()
        if mgr_emps:
            src_ous |= mgr_emps.mapped('default_operating_unit_id').filtered('active')
        if len(src_ous) == 1:
            self.source_operating_unit_id = src_ous.id
        elif len(src_ous) > 1:
            # Multiple manager OUs (e.g. different District Offices): keep blank so each unit resolves its own manager
            self.source_operating_unit_id = False

        if mgr_emps or src_job:
            self.source_tier = self._detect_source_tier(mgr_emps, src_job)

    @api.onchange('target_job_id')
    def _onchange_target_job_id(self):
        if not self.target_job_id:
            return
        self._compute_eligible_job_ids()
        target_emps, target_ous, mgr_emps = self._infer_target_and_source_context(job=self.target_job_id)
        if len(target_ous) == 1:
            self.target_operating_unit_id = target_ous.id
        elif len(target_ous) > 1:
            # Position spans multiple branches/units: leave Target OU blank so one rule applies to all of them
            self.target_operating_unit_id = False
        if mgr_emps:
            self._autofill_source_from_managers(mgr_emps)

    @api.onchange('target_operating_unit_id')
    def _onchange_target_operating_unit_id(self):
        if not self.target_operating_unit_id:
            return
        self._compute_eligible_job_ids()
        ou = self.target_operating_unit_id.sudo()
        if not self.target_job_id and ou.manager_id and ou.manager_id.job_id:
            self.target_job_id = self._canonicalize_job(ou.manager_id.job_id, self.eligible_target_job_ids).id
        _emps, _ous, mgr_emps = self._infer_target_and_source_context(job=self.target_job_id, ou=ou)
        if mgr_emps:
            self._autofill_source_from_managers(mgr_emps)

    @api.onchange('source_job_id')
    def _onchange_source_job_id(self):
        if not self.source_job_id:
            return
        Emp = self.env['hr.employee'].sudo()
        OU = self.env['operating.unit'].sudo()
        same_job_ids = self._same_name_job_ids(self.source_job_id)
        src_emps = Emp.search([('active', '=', True), ('job_id', 'in', same_job_ids)])
        src_ous = OU.search([('active', '=', True), ('manager_id', 'in', src_emps.ids)]) if src_emps else OU.browse()
        if src_emps:
            src_ous |= src_emps.mapped('default_operating_unit_id').filtered('active')
        if len(src_ous) == 1:
            self.source_operating_unit_id = src_ous.id
        elif len(src_ous) > 1:
            self.source_operating_unit_id = False
        self.source_tier = self._detect_source_tier(src_emps, self.source_job_id)

    @api.depends('source_weight')
    def _compute_own_weight(self):
        for rec in self:
            if rec.source_weight is not False and rec.source_weight is not None:
                rec.own_weight = max(0.0, min(100.0, round(100.0 - (rec.source_weight or 0.0), 2)))
            else:
                rec.own_weight = 50.0

    @api.onchange('source_weight')
    def _onchange_source_weight(self):
        if self.source_weight is not False and self.source_weight is not None:
            self.own_weight = max(0.0, min(100.0, round(100.0 - (self.source_weight or 0.0), 2)))

    @api.onchange('own_weight')
    def _onchange_own_weight(self):
        if self.own_weight is not False and self.own_weight is not None:
            self.source_weight = max(0.0, min(100.0, round(100.0 - (self.own_weight or 0.0), 2)))

    @api.depends(
        'target_job_id',
        'target_operating_unit_id',
        'source_job_id',
        'source_operating_unit_id',
        'source_tier',
        'source_weight',
        'own_weight',
    )
    def _compute_name(self):
        for rec in self:
            target_parts = [p for p in (rec.target_job_id.name, rec.target_operating_unit_id.name) if p]
            target_lbl = ' @ '.join(target_parts) or 'Unassigned Target'
            source_parts = [p for p in (rec.source_job_id.name, rec.source_operating_unit_id.name) if p]
            if not source_parts and rec.source_tier == 'tier1':
                source_lbl = 'Corporate (Tier 1)'
            else:
                source_lbl = ' @ '.join(source_parts) or 'Source'
            rec.name = f"{target_lbl} <- {rec.source_weight:.0f}% {source_lbl} / {rec.own_weight:.0f}% Own"

    @api.constrains('target_job_id', 'target_operating_unit_id', 'source_job_id', 'source_operating_unit_id', 'source_tier')
    def _check_target_and_source(self):
        for rec in self:
            if not rec.target_job_id and not rec.target_operating_unit_id:
                raise ValidationError("Please select at least a Target Job Position or Target Operating Unit.")
            if rec.source_tier != 'tier1' and not rec.source_job_id and not rec.source_operating_unit_id:
                raise ValidationError("Please select at least a Source Job Position or Source Operating Unit (or set Source Tier to Tier 1 Corporate).")
            if (
                rec.source_tier == 'tier2'
                and rec.target_job_id == rec.source_job_id
                and rec.target_operating_unit_id == rec.source_operating_unit_id
            ):
                raise ValidationError("Target and Source cannot be identical on a Tier 2 score allocation rule.")

    @api.constrains('target_job_id', 'target_operating_unit_id')
    def _check_unique_target(self):
        for rec in self:
            dup = self.search([
                ('id', '!=', rec.id),
                ('target_job_id', '=', rec.target_job_id.id if rec.target_job_id else False),
                ('target_operating_unit_id', '=', rec.target_operating_unit_id.id if rec.target_operating_unit_id else False),
            ], limit=1)
            if dup:
                raise ValidationError(
                    f"A Tier 2 score allocation rule already exists for '{dup.name}'."
                )

    @api.constrains('source_weight', 'own_weight')
    def _check_weights(self):
        for rec in self:
            if rec.source_weight < 0.0 or rec.source_weight > 100.0:
                raise ValidationError("Source Share (%) must be between 0% and 100%.")
            if rec.own_weight < 0.0 or rec.own_weight > 100.0:
                raise ValidationError("Own Score Share (%) must be between 0% and 100%.")
            if round(rec.source_weight + rec.own_weight, 2) != 100.0:
                raise ValidationError(
                    f"The sum of Source Share ({rec.source_weight}%) and Own Score Share ({rec.own_weight}%) must equal 100%."
                )

    @api.model
    def find_matching_rule(self, job_id=False, operating_unit_id=False):
        """Resolve the most specific active Tier 2 allocation rule for a job position and/or operating unit.

        Matches exact job IDs first, then falls back to any hr.job sharing the same trimmed title so a single
        rule on a deduplicated job position covers all employees holding that title across departments.
        """
        same_job_ids = []
        if job_id:
            job = self.env['hr.job'].sudo().browse(job_id)
            same_job_ids = self._same_name_job_ids(job) if job.exists() else [job_id]

        if job_id and operating_unit_id:
            rule = self.search([
                ('active', '=', True),
                ('target_job_id', '=', job_id),
                ('target_operating_unit_id', '=', operating_unit_id),
            ], limit=1)
            if rule:
                return rule
            if same_job_ids:
                rule = self.search([
                    ('active', '=', True),
                    ('target_job_id', 'in', same_job_ids),
                    ('target_operating_unit_id', '=', operating_unit_id),
                ], limit=1)
                if rule:
                    return rule
        if operating_unit_id:
            rule = self.search([
                ('active', '=', True),
                ('target_job_id', '=', False),
                ('target_operating_unit_id', '=', operating_unit_id),
            ], limit=1)
            if rule:
                return rule
        if job_id:
            rule = self.search([
                ('active', '=', True),
                ('target_job_id', '=', job_id),
                ('target_operating_unit_id', '=', False),
            ], limit=1)
            if rule:
                return rule
            if same_job_ids:
                rule = self.search([
                    ('active', '=', True),
                    ('target_job_id', 'in', same_job_ids),
                    ('target_operating_unit_id', '=', False),
                ], limit=1)
                if rule:
                    return rule
        return self.browse()

    def _recompute_t2_appraisals(self):
        open_fy_ids = _get_open_fiscal_year_ids(self.env)
        if not open_fy_ids:
            return
        appraisals = self.env['t2.appraisal'].with_context(recomputing_t2_allocations=True).sudo().search([
            ('fiscal_year_id', 'in', open_fy_ids),
        ])
        if appraisals:
            appraisals._compute_source_allocation_score()
            appraisals._compute_average_score()
            appraisals._compute_performance_rating()

    @api.model
    def _recompute_t2_appraisals_for_sources(self, records, exclude_t2=False):
        """Recompute dependent open-fiscal-year Tier 2 appraisals when a source appraisal is created/updated."""
        if self.env.context.get('recomputing_t2_allocations'):
            return
        open_fy_ids = set(_get_open_fiscal_year_ids(self.env))
        if not open_fy_ids:
            return
        pairs = {
            (rec.fiscal_year_id.id, rec.appraisal_period_id.id)
            for rec in records
            if rec.fiscal_year_id and rec.fiscal_year_id.id in open_fy_ids and rec.appraisal_period_id
        }
        if not pairs:
            return
        T2App = self.env['t2.appraisal'].with_context(recomputing_t2_allocations=True).sudo()
        for fy_id, period_id in pairs:
            dependents = T2App.search([
                ('fiscal_year_id', '=', fy_id),
                ('appraisal_period_id', '=', period_id),
            ])
            if exclude_t2:
                dependents = dependents - records
            if dependents:
                dependents._compute_source_allocation_score()
                dependents._compute_average_score()
                dependents._compute_performance_rating()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'source_weight' in vals and 'own_weight' not in vals:
                vals['own_weight'] = max(0.0, min(100.0, round(100.0 - (vals['source_weight'] or 0.0), 2)))
            elif 'own_weight' in vals and 'source_weight' not in vals:
                vals['source_weight'] = max(0.0, min(100.0, round(100.0 - (vals['own_weight'] or 0.0), 2)))
        records = super().create(vals_list)
        records._recompute_t2_appraisals()
        return records

    def write(self, vals):
        guarded = self.with_context(skip_closed_fy_allocation_recompute=True)
        res = super(PerformanceT2ScoreAllocation, guarded).write(vals)
        guarded.env.flush_all()
        self._recompute_t2_appraisals()
        return res

    def unlink(self):
        guarded = self.with_context(skip_closed_fy_allocation_recompute=True)
        res = super(PerformanceT2ScoreAllocation, guarded).unlink()
        guarded.env.flush_all()
        self._recompute_t2_appraisals()
        return res
