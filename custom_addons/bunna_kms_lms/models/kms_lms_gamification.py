# -*- coding: utf-8 -*-
import calendar
import datetime
from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.fields import Domain


_KMS_SELECTOR_DOMAIN_FIELDS = frozenset({
    'id', 'company_id', 'department_id',
    'default_operating_unit_id', 'operating_unit_id',
    'job_id', 'job_position', 'parent_id', 'coach_id',
    'name', 'display_name', 'work_phone', 'work_email', 'user_id',
})
_KMS_SELECTOR_NAME_OPERATORS = frozenset({'ilike', '=ilike', 'like', '=like', '='})
_KMS_SELECTOR_READ_FIELDS = frozenset({
    'id', 'name', 'display_name', 'work_phone', 'work_email',
    'department_id', 'job_id', 'job_position', 'parent_id', 'coach_id',
    'default_operating_unit_id', 'operating_unit_id', 'company_id',
    'active', 'avatar_128', 'image_128', 'user_id',
    'address_id', 'work_location_id', 'work_location_name',
    'employee_type', 'resource_calendar_id', '__last_update',
    'write_date', 'create_date',
})
_KMS_PUBLIC_READ_FIELDS = frozenset({
    'id', 'name', 'display_name', 'work_phone', 'work_email',
    'department_id', 'job_id', 'parent_id', 'coach_id',
    'default_operating_unit_id', 'company_id', 'active',
    'avatar_128', 'image_128', 'user_id', '__last_update',
    'write_date', 'create_date',
})


def _safe_kms_selector_domain_term(term):
    if isinstance(term, str):
        return term in ('&', '|', '!')
    if not isinstance(term, (list, tuple)) or len(term) != 3:
        return False
    field_name, operator, value = term
    if field_name == 'active':
        return operator in ('=', '!=') and type(value) in (bool, int)
    if field_name not in _KMS_SELECTOR_DOMAIN_FIELDS:
        return False
    if operator in _KMS_SELECTOR_NAME_OPERATORS:
        return isinstance(value, str) or value is False
    if operator in ('=', '!='):
        return type(value) in (bool, int) or value is False
    if operator in ('in', 'not in'):
        return (
            isinstance(value, (list, tuple, set))
            and len(value) <= 10000
            and all(type(item) is int and item >= 0 for item in value)
        )
    return False


def _is_kms_lms_ctx_scoped(env):
    ctx = env.context
    if (
        ctx.get('kms_employee_select')
        or ctx.get('lms_employee_select')
        or str(ctx.get('active_model') or '').startswith(('kms.', 'lms.'))
    ):
        return True

    params = ctx.get('params') or {}
    params_model = str(params.get('model') or '')
    params_active_model = str(params.get('active_model') or '')
    if params_model.startswith(('kms.', 'lms.')) or params_active_model.startswith(('kms.', 'lms.')):
        return True

    try:
        from odoo.http import request
        if request and hasattr(request, 'params'):
            req_model = str(request.params.get('model') or '')
            if req_model.startswith(('kms.', 'lms.')):
                return True
    except Exception:
        pass

    return False


class KmsLmsBadge(models.Model):
    """
    FR-REC-004, FR-REC-006: Configurable Recognition Badges across Organizations.
    """
    _name = 'kms.lms.badge'
    _description = 'KMS & LMS Recognition Badge Definition'
    _order = 'min_points, name'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Badge Title', required=True)
    code = fields.Char(string='Badge Code', required=True)
    category = fields.Selection([
        ('lms', 'Learning Excellence (LMS)'),
        ('kms', 'Knowledge Sharing (KMS)'),
        ('both', 'Integrated KMS + LMS'),
    ], string='Category', default='both', required=True)
    min_points = fields.Float(string='XP Needed to Reach Level', default=50.0)
    badge_level = fields.Integer(string='Level Tier', default=1)
    stars = fields.Integer(string='Stars Count', default=1)
    badge_image = fields.Binary(string='Badge Emblem / Image Attachment', attachment=False)
    icon_class = fields.Char(string='FontAwesome Icon', default='fa-trophy')
    description = fields.Text(string='Criteria & Significance')
    active = fields.Boolean(default=True)


class KmsLmsEmployeeBadge(models.Model):
    _name = 'kms.lms.employee.badge'
    _description = 'Awarded Employee Badge'
    _order = 'award_date desc, id desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, ondelete='cascade')
    badge_id = fields.Many2one('kms.lms.badge', string='Badge', required=True)
    award_date = fields.Date(string='Award Date', default=fields.Date.context_today, required=True)
    reason = fields.Char(string='Award Reason')
    state = fields.Selection([
        ('active', 'Active'),
        ('revoked', 'Revoked'),
    ], default='active', required=True)


class KmsLmsGamificationPoint(models.Model):
    """
    Auditable Gamification Points Ledger aggregating KMS & LMS contributions per employee.
    """
    _name = 'kms.lms.gamification.point'
    _description = 'KMS & LMS Gamification Points Ledger'
    _order = 'date_awarded desc, id desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, ondelete='cascade', index=True)
    department_id = fields.Many2one('hr.department', related='employee_id.department_id', store=True)
    source_type = fields.Selection([
        ('kms_doc', 'Approved Governed Document'),
        ('kms_library', 'Digital Library Upload'),
        ('kms_tacit', 'Published Tacit Knowledge'),
        ('kms_cop', 'Verified CoP Solution'),
        ('kms_mentoring', 'Mentoring Session / Completion'),
        ('lms_completion', 'Course / Assessment Excellence'),
        ('manual_adjustment', 'Manual Adjustment'),
    ], string='Contribution Source', required=True)
    points = fields.Float(string='Points Earned', required=True)
    date_awarded = fields.Date(string='Date', default=fields.Date.context_today, required=True, index=True)
    description = fields.Char(string='Activity Reference')
    res_model = fields.Char(string='Source Model')
    res_id = fields.Integer(string='Source Record ID')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_employee_level_badges()
        return records

    def _sync_employee_level_badges(self):
        Badge = self.env['kms.lms.badge'].sudo()
        EmpBadge = self.env['kms.lms.employee.badge'].sudo()
        for emp in self.mapped('employee_id'):
            total_xp = sum(self.sudo().search([('employee_id', '=', emp.id)]).mapped('points'))
            comp = emp.company_id or self.env.company
            eligible = Badge.search([
                ('company_id', '=', comp.id),
                ('active', '=', True),
                ('min_points', '<=', total_xp),
            ])
            already = set(EmpBadge.search([
                ('employee_id', '=', emp.id),
                ('state', '=', 'active'),
            ]).mapped('badge_id.id'))
            for b in eligible:
                if b.id not in already:
                    EmpBadge.create({
                        'company_id': comp.id,
                        'employee_id': emp.id,
                        'badge_id': b.id,
                        'reason': _("Reached XP Level '%s' (%s XP)") % (b.name, int(total_xp)),
                    })


class HrEmployeeGamification(models.Model):
    _inherit = 'hr.employee'

    kms_lms_badge_ids = fields.One2many('kms.lms.employee.badge', 'employee_id', string='Earned KMS/LMS Badges')
    kms_lms_points_total = fields.Float(string='Total XP', compute='_compute_kms_lms_points_total')
    kms_lms_current_badge_id = fields.Many2one('kms.lms.badge', string='Current Badge Level', compute='_compute_kms_lms_points_total')
    kms_lms_badge_stars = fields.Integer(string='Stars', compute='_compute_kms_lms_points_total')

    def _compute_kms_lms_points_total(self):
        Point = self.env['kms.lms.gamification.point'].sudo()
        Badge = self.env['kms.lms.badge'].sudo()
        for emp in self:
            pts = Point.search([('employee_id', '=', emp.id)])
            total = sum(pts.mapped('points'))
            emp.kms_lms_points_total = total
            comp_id = emp.company_id.id if emp.company_id else self.env.company.id
            top_badge = Badge.search([
                ('company_id', '=', comp_id),
                ('active', '=', True),
                ('min_points', '<=', total),
            ], order='min_points desc, badge_level desc', limit=1)
            emp.kms_lms_current_badge_id = top_badge.id if top_badge else False
            emp.kms_lms_badge_stars = top_badge.stars if top_badge else 0

    @api.model
    def get_gamification_leaderboard_data(self, period='month'):
        """Return rich XP leaderboard & employee badge progression data for dashboard/profile UI."""
        company = self.env.company
        today = fields.Date.context_today(self)
        Point = self.env['kms.lms.gamification.point'].sudo()
        Badge = self.env['kms.lms.badge'].sudo()

        domain_all = [('company_id', '=', company.id)]
        domain_period = list(domain_all)
        if period == 'month':
            domain_period.append(('date_awarded', '>=', today.replace(day=1)))
        elif period == 'year':
            domain_period.append(('date_awarded', '>=', today.replace(month=1, day=1)))

        all_pts = Point.search(domain_all)
        period_pts = Point.search(domain_period) if domain_period != domain_all else all_pts

        totals = {}
        periods = {}
        for p in all_pts:
            totals[p.employee_id.id] = totals.get(p.employee_id.id, 0.0) + (p.points or 0.0)
        for p in period_pts:
            periods[p.employee_id.id] = periods.get(p.employee_id.id, 0.0) + (p.points or 0.0)

        badges = Badge.search([('company_id', '=', company.id), ('active', '=', True)], order='min_points asc, badge_level asc')
        badge_levels = [{
            'id': b.id,
            'name': b.name,
            'level': b.badge_level,
            'stars': b.stars,
            'min_points': b.min_points,
            'has_image': bool(b.badge_image),
            'image_url': f'/web/image/kms.lms.badge/{b.id}/badge_image' if b.badge_image else '',
            'description': b.description or '',
        } for b in badges]

        def _badge_for_xp(xp):
            cur = None
            nxt = None
            for bl in badge_levels:
                if xp >= (bl['min_points'] or 0):
                    cur = bl
                elif nxt is None:
                    nxt = bl
            return cur, nxt

        emps = self.sudo().search([('active', '=', True), ('company_id', 'in', [company.id, False])])
        rows = []
        for e in emps:
            tot = round(totals.get(e.id, 0.0), 1)
            per = round(periods.get(e.id, 0.0), 1)
            if tot <= 0 and per <= 0:
                continue
            cur_b, nxt_b = _badge_for_xp(tot)
            rows.append({
                'employee_id': e.id,
                'name': e.name,
                'department': e.department_id.name if e.department_id else '',
                'job': e.job_id.name if e.job_id else '',
                'avatar_url': f'/web/image/hr.employee/{e.id}/image_128',
                'total_xp': tot,
                'period_xp': per,
                'badge': cur_b,
                'next_badge': nxt_b,
            })

        rows.sort(key=lambda r: (r['period_xp'], r['total_xp']), reverse=True)
        for idx, r in enumerate(rows, 1):
            r['rank'] = idx

        overall_max_xp = max((r['total_xp'] for r in rows), default=0.0)
        period_max_xp = max((r['period_xp'] for r in rows), default=0.0)

        cur_emp = self.sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        my_tot = round(totals.get(cur_emp.id, 0.0), 1) if cur_emp else 0.0
        my_per = round(periods.get(cur_emp.id, 0.0), 1) if cur_emp else 0.0
        my_cur_b, my_nxt_b = _badge_for_xp(my_tot)
        my_rank = next((r['rank'] for r in rows if cur_emp and r['employee_id'] == cur_emp.id), 0)

        return {
            'my_profile': {
                'employee_id': cur_emp.id if cur_emp else 0,
                'name': cur_emp.name if cur_emp else self.env.user.name,
                'department': cur_emp.department_id.name if cur_emp and cur_emp.department_id else '',
                'avatar_url': f'/web/image/hr.employee/{cur_emp.id}/image_128' if cur_emp else '',
                'total_xp': my_tot,
                'period_xp': my_per,
                'rank': my_rank,
                'current_badge': my_cur_b,
                'next_badge': my_nxt_b,
                'xp_to_next': max(0.0, round((my_nxt_b['min_points'] - my_tot), 1)) if my_nxt_b else 0.0,
            },
            'overall_max_xp': overall_max_xp,
            'period_max_xp': period_max_xp,
            'leaderboard': rows[:50],
            'badge_levels': badge_levels,
        }

    def _is_kms_lms_scoped_context(self):
        """Return True only inside KMS/LMS UI selectors or server-side KMS relational writes."""
        return _is_kms_lms_ctx_scoped(self.env)

    def _can_kms_selector_read(self):
        return (
            self._is_kms_lms_scoped_context()
            and self.env.user.has_group('bunna_kms_lms.group_kms_lms_employee')
        )

    def _check_access(self, operation: str):
        if operation == 'read' and self._can_kms_selector_read():
            return None
        return super()._check_access(operation)

    def check_access(self, operation: str) -> None:
        if operation == 'read' and self._can_kms_selector_read():
            return None
        return super().check_access(operation)

    def check_access_rule(self, operation):
        if operation == 'read' and self._can_kms_selector_read():
            return None
        return super().check_access_rule(operation)

    def _filter_access_rules_python(self, operation='read'):
        if operation == 'read' and self._can_kms_selector_read():
            return self
        return super()._filter_access_rules_python(operation=operation)

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if not bypass_access and self._can_kms_selector_read():
            bypass_access = True
        return super()._search(
            domain, offset=offset, limit=limit, order=order,
            active_test=active_test, bypass_access=bypass_access,
        )

    def read(self, fields=None, load='_classic_read'):
        if self.env.su:
            return super().read(fields=fields, load=load)
        if self._can_kms_selector_read():
            requested = set(fields or [])
            if not requested or requested.issubset(_KMS_SELECTOR_READ_FIELDS):
                return super(HrEmployeeGamification, self.sudo()).read(fields=fields, load=load)
            safe_fields = [f for f in requested if f in _KMS_SELECTOR_READ_FIELDS]
            if safe_fields:
                return super(HrEmployeeGamification, self.sudo()).read(fields=safe_fields, load=load)
        return super().read(fields=fields, load=load)

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100, **kwargs):
        if not self._can_kms_selector_read():
            return super().name_search(
                name=name, domain=domain, operator=operator, limit=limit, **kwargs
            )
        requested_domain = list(domain or [])
        if not all(_safe_kms_selector_domain_term(term) for term in requested_domain) or operator not in _KMS_SELECTOR_NAME_OPERATORS:
            return super().name_search(
                name=name, domain=domain, operator=operator, limit=limit, **kwargs
            )
        try:
            employee_domain = Domain([('active', '=', True)]) & Domain(requested_domain)
        except (TypeError, ValueError):
            return super().name_search(
                name=name, domain=domain, operator=operator, limit=limit, **kwargs
            )
        if name:
            employee_domain = employee_domain & Domain([('name', operator, name)])
        employees = self.sudo().search(employee_domain, limit=min(limit or 100, 100))
        return [(employee.id, employee.name or '') for employee in employees]

    def web_read(self, specification):
        if self.env.su:
            return super().web_read(specification)
        if self._can_kms_selector_read():
            requested_fields = set(specification or {})
            if requested_fields.issubset(_KMS_SELECTOR_READ_FIELDS):
                return self.sudo().web_read(specification)
            safe_spec = {k: v for k, v in (specification or {}).items() if k in _KMS_SELECTOR_READ_FIELDS}
            if safe_spec:
                return self.sudo().web_read(safe_spec)
        return super().web_read(specification)

    @api.model
    def web_search_read(self, domain=None, specification=None, offset=0, limit=None, order=None, count_limit=None):
        if self.env.su:
            return super().web_search_read(
                domain=domain, specification=specification, offset=offset,
                limit=limit, order=order, count_limit=count_limit,
            )
        if not self._can_kms_selector_read():
            return super().web_search_read(
                domain=domain, specification=specification, offset=offset,
                limit=limit, order=order, count_limit=count_limit,
            )
        clean_domain = list(domain or [])
        if not all(_safe_kms_selector_domain_term(term) for term in clean_domain):
            return super().web_search_read(
                domain=domain, specification=specification, offset=offset,
                limit=limit, order=order, count_limit=count_limit,
            )
        try:
            full_domain = Domain([('active', '=', True)]) & Domain(clean_domain)
        except (TypeError, ValueError):
            return super().web_search_read(
                domain=domain, specification=specification, offset=offset,
                limit=limit, order=order, count_limit=count_limit,
            )
        requested_fields = set(specification or {})
        if requested_fields.issubset(_KMS_SELECTOR_READ_FIELDS):
            return self.sudo().web_search_read(
                domain=full_domain, specification=specification, offset=offset,
                limit=limit, order=order, count_limit=count_limit,
            )
        safe_spec = {k: v for k, v in (specification or {}).items() if k in _KMS_SELECTOR_READ_FIELDS}
        if not safe_spec:
            safe_spec = {'id': {}, 'display_name': {}}
        return self.sudo().web_search_read(
            domain=full_domain, specification=safe_spec, offset=offset,
            limit=limit, order=order, count_limit=count_limit,
        )

    @api.model
    def search_read(self, domain=None, fields=None, offset=0, limit=None, order=None):
        if self.env.su:
            return super().search_read(
                domain=domain, fields=fields, offset=offset, limit=limit, order=order,
            )
        if not self._can_kms_selector_read():
            return super().search_read(
                domain=domain, fields=fields, offset=offset, limit=limit, order=order,
            )
        clean_domain = list(domain or [])
        if not all(_safe_kms_selector_domain_term(term) for term in clean_domain):
            return super().search_read(
                domain=domain, fields=fields, offset=offset, limit=limit, order=order,
            )
        try:
            full_domain = Domain([('active', '=', True)]) & Domain(clean_domain)
        except (TypeError, ValueError):
            return super().search_read(
                domain=domain, fields=fields, offset=offset, limit=limit, order=order,
            )
        requested_fields = set(fields or [])
        if requested_fields and requested_fields.issubset(_KMS_SELECTOR_READ_FIELDS):
            return self.sudo().search_read(
                domain=full_domain, fields=fields, offset=offset, limit=limit, order=order,
            )
        safe_fields = [f for f in (fields or []) if f in _KMS_SELECTOR_READ_FIELDS]
        if not safe_fields:
            safe_fields = ['id', 'display_name']
        return self.sudo().search_read(
            domain=full_domain, fields=safe_fields, offset=offset, limit=limit, order=order,
        )


class HrEmployeePublicKms(models.Model):
    _inherit = 'hr.employee.public'

    def _can_kms_public_read(self):
        return (
            _is_kms_lms_ctx_scoped(self.env)
            and self.env.user.has_group('bunna_kms_lms.group_kms_lms_employee')
        )

    def _check_access(self, operation: str):
        if operation == 'read' and self._can_kms_public_read():
            return None
        return super()._check_access(operation)

    def check_access(self, operation: str) -> None:
        if operation == 'read' and self._can_kms_public_read():
            return None
        return super().check_access(operation)

    def check_access_rule(self, operation):
        if operation == 'read' and self._can_kms_public_read():
            return None
        return super().check_access_rule(operation)

    def _filter_access_rules_python(self, operation='read'):
        if operation == 'read' and self._can_kms_public_read():
            return self
        return super()._filter_access_rules_python(operation=operation)

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if not bypass_access and self._can_kms_public_read():
            bypass_access = True
        return super()._search(
            domain, offset=offset, limit=limit, order=order,
            active_test=active_test, bypass_access=bypass_access,
        )

    def read(self, fields=None, load='_classic_read'):
        if self.env.su:
            return super().read(fields=fields, load=load)
        if self._can_kms_public_read():
            requested = set(fields or [])
            if not requested or requested.issubset(_KMS_PUBLIC_READ_FIELDS):
                return super(HrEmployeePublicKms, self.sudo()).read(fields=fields, load=load)
            safe_fields = [f for f in requested if f in _KMS_PUBLIC_READ_FIELDS]
            if safe_fields:
                return super(HrEmployeePublicKms, self.sudo()).read(fields=safe_fields, load=load)
        return super().read(fields=fields, load=load)

    def web_read(self, specification):
        if self.env.su:
            return super().web_read(specification)
        if self._can_kms_public_read():
            requested_fields = set(specification or {})
            if requested_fields.issubset(_KMS_PUBLIC_READ_FIELDS):
                return self.sudo().web_read(specification)
            safe_spec = {k: v for k, v in (specification or {}).items() if k in _KMS_PUBLIC_READ_FIELDS}
            if safe_spec:
                return self.sudo().web_read(safe_spec)
        return super().web_read(specification)


class KmsLmsMonthlyRecognition(models.Model):
    """
    FR-REC-001..FR-REC-008
    Cross-Cutting Recognition & Gamification Engine:
    - Monthly Best Scorer (LMS) with configurable score/speed weights, qualifying floor & tie-breakers
    - Monthly Best Contributor (KMS) summing all KMS contribution channels from configured weights
    - Governance review, publish, revoke, badge awarding, and broadcasting.
    """
    _name = 'kms.lms.monthly.recognition'
    _description = 'KMS & LMS Monthly Recognition Record'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'year desc, month desc, award_type asc, score_achieved desc, id desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Recognition Title', compute='_compute_name', store=True)
    award_type = fields.Selection([
        ('lms_scorer', 'Best Scorer of the Month (LMS Learning Top Performer)'),
        ('kms_contributor', 'Best Contributor of the Month (KMS Knowledge Champion)')
    ], string='Award Category', required=True, tracking=True)

    month = fields.Selection([
        ('1', 'January'), ('2', 'February'), ('3', 'March'), ('4', 'April'),
        ('5', 'May'), ('6', 'June'), ('7', 'July'), ('8', 'August'),
        ('9', 'September'), ('10', 'October'), ('11', 'November'), ('12', 'December')
    ], string='Reporting Month', required=True)
    year = fields.Integer(string='Reporting Year', default=lambda self: fields.Date.today().year, required=True)

    winner_employee_id = fields.Many2one('hr.employee', string='Recognized Employee', required=True, tracking=True)
    department_id = fields.Many2one('hr.department', string='Department / Unit', related='winner_employee_id.department_id', store=True)

    score_achieved = fields.Float(string='Evaluation Score / Points', required=True)
    rank = fields.Integer(string='Rank', compute='_compute_rank')
    metrics_summary = fields.Text(string='Performance Highlights / Activity Metrics', required=True)
    supervisor_id = fields.Many2one('hr.employee', string='Direct Supervisor', related='winner_employee_id.parent_id', store=True)

    state = fields.Selection([
        ('draft', 'Calculated Draft'),
        ('reviewed', 'Reviewed by Governance'),
        ('published', 'Officially Published & Broadcasted'),
        ('revoked', 'Revoked / Adjusted'),
    ], string='Status', default='draft', tracking=True)

    @api.depends('award_type', 'month', 'year', 'winner_employee_id')
    def _compute_name(self):
        for rec in self:
            award = "Best Scorer" if rec.award_type == 'lms_scorer' else "Best Contributor"
            emp = rec.winner_employee_id.name if rec.winner_employee_id else "TBD"
            rec.name = f"{award} - {rec.month}/{rec.year}: {emp}"

    @api.depends('score_achieved', 'award_type', 'month', 'year')
    def _compute_rank(self):
        for rec in self:
            if not rec.id:
                rec.rank = 0
                continue
            higher = self.sudo().search_count([
                ('year', '=', rec.year),
                ('month', '=', rec.month),
                ('award_type', '=', rec.award_type),
                '|',
                ('score_achieved', '>', rec.score_achieved),
                '&', ('score_achieved', '=', rec.score_achieved), ('id', '<', rec.id),
            ])
            rec.rank = higher + 1

    def action_mark_reviewed(self):
        for rec in self:
            rec.write({'state': 'reviewed'})
            rec.message_post(body=_("Recognition shortlist reviewed and verified by %s.") % self.env.user.name)

    def action_publish_recognition(self):
        """Publishes award to dashboard, awards eligible badges, and notifies employee & supervisor."""
        for rec in self:
            rec.write({'state': 'published'})

            rec.message_post(
                body=_("CONGRATULATIONS! Employee %s has been officially recognized as the '%s' for %s/%s.") % (
                    rec.winner_employee_id.name,
                    "Best Scorer of the Month (LMS)" if rec.award_type == 'lms_scorer' else "Best Contributor of the Month (KMS)",
                    rec.month, rec.year
                ),
                partner_ids=[rec.winner_employee_id.user_id.partner_id.id] if rec.winner_employee_id.user_id else []
            )
            if rec.supervisor_id and rec.supervisor_id.user_id:
                rec.message_post(
                    body=_("Notice to Supervisor: Your team member %s has been awarded '%s'.") % (
                        rec.winner_employee_id.name, rec.name
                    ),
                    partner_ids=[rec.supervisor_id.user_id.partner_id.id]
                )

            # Award matching company badge if defined
            cat = 'lms' if rec.award_type == 'lms_scorer' else 'kms'
            badge = self.env['kms.lms.badge'].sudo().search([
                ('company_id', '=', rec.company_id.id),
                ('category', 'in', (cat, 'both')),
                ('active', '=', True),
            ], order='min_points desc', limit=1)
            if badge:
                self.env['kms.lms.employee.badge'].sudo().create({
                    'company_id': rec.company_id.id,
                    'employee_id': rec.winner_employee_id.id,
                    'badge_id': badge.id,
                    'reason': rec.name,
                })

            self.env['kms.lms.audit.log'].log_event(
                action='recog_award',
                subsystem='lms_course' if rec.award_type == 'lms_scorer' else 'kms_doc',
                res_model='kms.lms.monthly.recognition',
                res_id=rec.id,
                document_name=rec.name,
                company_id=rec.company_id.id,
                details=f"Monthly recognition published for {rec.winner_employee_id.name} (score: {rec.score_achieved}).",
            )

    def action_revoke_recognition(self):
        for rec in self:
            rec.write({'state': 'revoked'})
            rec.message_post(body=_("Recognition '%s' revoked by %s.") % (rec.name, self.env.user.name))
            self.env['kms.lms.audit.log'].log_event(
                action='recog_revoke',
                subsystem='lms_course' if rec.award_type == 'lms_scorer' else 'kms_doc',
                res_model='kms.lms.monthly.recognition',
                res_id=rec.id,
                document_name=rec.name,
                company_id=rec.company_id.id,
                details=f"Monthly recognition revoked by {self.env.user.name}.",
            )

    @api.model
    def _previous_month_bounds(self, ref_date=None):
        today = ref_date or fields.Date.today()
        first_of_this_month = today.replace(day=1)
        last_month_end = first_of_this_month - datetime.timedelta(days=1)
        last_month_start = last_month_end.replace(day=1)
        return last_month_start, first_of_this_month, str(last_month_end.month), last_month_end.year

    @api.model
    def cron_calculate_monthly_recognition(self):
        """
        Scheduled Action: calculates previous calendar month winners per organization
        using configurable weights, qualifying threshold, tie-breaker, and publish mode.
        """
        start_d, end_d, calc_month, calc_year = self._previous_month_bounds()
        start_dt = datetime.datetime.combine(start_d, datetime.time.min)
        end_dt = datetime.datetime.combine(end_d, datetime.time.min)

        for company in self.env['res.company'].sudo().search([]):
            w_score = company.lms_weight_assessment_score if company.lms_weight_assessment_score is not None else 0.7
            w_speed = company.lms_weight_completion_speed if company.lms_weight_completion_speed is not None else 0.3
            min_qual = company.gamification_min_qualify_score or 0.0
            tie_breaker = company.gamification_tie_breaker or 'avg_score'
            auto_pub = bool(company.gamification_auto_publish)

            # 1. LMS Best Scorer Calculation for this company (FR-REC-002 / FR-REC-006)
            attempts = self.env['lms.assessment.attempt'].sudo().search([
                ('company_id', '=', company.id),
                ('state', 'in', ('graded', 'timed_out')),
                ('is_passed', '=', True),
                ('assessment_role', '=', 'post'),
                ('submit_time', '>=', start_dt),
                ('submit_time', '<', end_dt),
            ])

            emp_scores = {}
            for att in attempts:
                course = att.assessment_id.course_id
                if not course or not course.leaderboard_eligible:
                    continue
                enr = att.enrollment_id
                # Exclude enrollments holding an active non-reinstated integrity disqualification
                if any(a.state == 'disqualified' and not a.reinstated for a in enr.attempt_ids):
                    continue
                emp_id = att.employee_id.id
                course_weight = (course.monthly_score_weight / 100.0) if (course.use_custom_gamification and course.monthly_score_weight > 0) else 1.0

                # Completion speed index (0..100): earlier completion before deadline yields higher score
                speed_score = 100.0
                if enr.enrollment_date and enr.deadline_date and enr.completion_date:
                    total_window = max((enr.deadline_date - enr.enrollment_date).days, 1)
                    days_used = max((enr.completion_date - enr.enrollment_date).days, 0)
                    speed_score = max(0.0, min(100.0, (1.0 - (days_used / total_window)) * 100.0))

                entry = emp_scores.setdefault(emp_id, {
                    'passed_count': 0,
                    'total_score': 0.0,
                    'weighted_score_sum': 0.0,
                    'weight_sum': 0.0,
                    'total_speed': 0.0,
                    'earliest_submit': att.submit_time,
                })
                entry['passed_count'] += 1
                entry['total_score'] += att.score_percentage
                entry['weighted_score_sum'] += (att.score_percentage * course_weight)
                entry['weight_sum'] += course_weight
                entry['total_speed'] += speed_score
                if att.submit_time and (not entry['earliest_submit'] or att.submit_time < entry['earliest_submit']):
                    entry['earliest_submit'] = att.submit_time

            best_lms_emp = False
            best_tuple = None
            best_metric = 0.0
            for emp_id, data in emp_scores.items():
                avg_score = data['weighted_score_sum'] / max(data['weight_sum'], 1e-6)
                if avg_score < min_qual:
                    continue
                avg_speed = data['total_speed'] / data['passed_count']
                composite = round((avg_score * w_score) + (avg_speed * w_speed) + (data['passed_count'] * 5.0), 2)
                if tie_breaker == 'earliest_completion':
                    ts = data['earliest_submit'].timestamp() if data['earliest_submit'] else 0.0
                    rank_key = (composite, -ts, avg_score)
                elif tie_breaker == 'courses_count':
                    rank_key = (composite, data['passed_count'], avg_score)
                else:
                    rank_key = (composite, avg_score, data['passed_count'])
                if best_tuple is None or rank_key > best_tuple:
                    best_tuple = rank_key
                    best_metric = composite
                    best_lms_emp = emp_id

            if best_lms_emp:
                existing = self.search([
                    ('company_id', '=', company.id),
                    ('award_type', '=', 'lms_scorer'),
                    ('month', '=', calc_month),
                    ('year', '=', calc_year),
                ], limit=1)
                if not existing:
                    rec = self.create({
                        'company_id': company.id,
                        'award_type': 'lms_scorer',
                        'month': calc_month,
                        'year': calc_year,
                        'winner_employee_id': best_lms_emp,
                        'score_achieved': best_metric,
                        'metrics_summary': (
                            f"Passed {emp_scores[best_lms_emp]['passed_count']} assessment(s) "
                            f"with average score {emp_scores[best_lms_emp]['total_score'] / emp_scores[best_lms_emp]['passed_count']:.2f}%."
                        ),
                        'state': 'draft',
                    })
                    if auto_pub:
                        rec.action_publish_recognition()

            # 2. KMS Best Contributor Calculation (ledger-backed across all KMS channels)
            ledger_rows = self.env['kms.lms.gamification.point'].sudo().search([
                ('company_id', '=', company.id),
                ('source_type', 'in', ('kms_doc', 'kms_library', 'kms_tacit', 'kms_cop', 'kms_mentoring')),
                ('date_awarded', '>=', start_d),
                ('date_awarded', '<', end_d),
            ])
            kms_contrib = {}
            for row in ledger_rows:
                kms_contrib[row.employee_id.id] = kms_contrib.get(row.employee_id.id, 0.0) + row.points

            best_kms_emp = False
            max_contrib = 0.0
            for emp_id, pts in kms_contrib.items():
                if pts > max_contrib:
                    max_contrib = pts
                    best_kms_emp = emp_id

            if best_kms_emp:
                existing = self.search([
                    ('company_id', '=', company.id),
                    ('award_type', '=', 'kms_contributor'),
                    ('month', '=', calc_month),
                    ('year', '=', calc_year),
                ], limit=1)
                if not existing:
                    rec = self.create({
                        'company_id': company.id,
                        'award_type': 'kms_contributor',
                        'month': calc_month,
                        'year': calc_year,
                        'winner_employee_id': best_kms_emp,
                        'score_achieved': round(max_contrib, 2),
                        'metrics_summary': "Highest weighted KMS contributions across approved documents, library references, tacit captures, CoP solutions, and mentoring.",
                        'state': 'draft',
                    })
                    if auto_pub:
                        rec.action_publish_recognition()
