# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError, AccessError
from odoo.fields import Domain
from odoo.tools import html2plaintext


class KmsCommunityOfPractice(models.Model):
    """
    FR-KMS-027, FR-KMS-031 + KMS #3 CoP Enhancement:
    Communities of Practice with Skill Tags & Directory Experts, Question & Charter Objectives,
    cascading Contributor & Viewer target groups, automated contributor notifications,
    contributor-only idea posting, and Creator Close/Summarize/Findings workflow.
    """
    _name = 'kms.cop'
    _description = 'Community of Practice (CoP)'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'kms.explicit.convertible.mixin']
    _order = 'name'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Community Name', required=True, tracking=True)
    code = fields.Char(string='Code', copy=False, default=lambda self: _('New'))
    category_id = fields.Many2one('kms.cop.category', string='Domain Practice Area', required=True, tracking=True)
    expert_match_by = fields.Selection([
        ('skill_tag', 'By Skill Tag / Expertise'),
        ('competency', 'By Competency'),
    ], string='Match Experts By', default='skill_tag', required=True, tracking=True)
    skill_ids = fields.Many2many('kms.expert.skill', 'kms_cop_skill_rel', 'cop_id', 'skill_id', string='Skill Tags')
    competency_ids = fields.Many2many(
        'competency.competency',
        'kms_cop_competency_rel',
        'cop_id',
        'competency_id',
        string='Target Competencies',
    )
    available_expert_ids = fields.Many2many(
        'kms.expert.directory',
        compute='_compute_available_expert_ids',
        store=False,
    )
    expert_ids = fields.Many2many('kms.expert.directory', 'kms_cop_expert_rel', 'cop_id', 'expert_id', string='Directory Experts')

    facilitator_id = fields.Many2one('hr.employee', string='Creator / Facilitator / Lead Expert', required=True, tracking=True,
                                     default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1))
    co_facilitator_id = fields.Many2one('hr.employee', string='Co-Facilitator')
    department_id = fields.Many2one('hr.department', string='Sponsoring Directorate')

    objective = fields.Text(string='Charter & Objectives', required=True)
    question_prompt = fields.Text(string='CoP Problem Statement / Guiding Question')

    # Cascading Contributor Target Group
    contrib_department_ids = fields.Many2many('hr.department', 'kms_cop_contrib_dept_rel', 'cop_id', 'dept_id', string='Contributor Departments')
    contrib_branch_ids = fields.Many2many('operating.unit', 'kms_cop_contrib_ou_rel', 'cop_id', 'ou_id', string='Contributor Work Units')
    contrib_job_ids = fields.Many2many('hr.job', 'kms_cop_contrib_job_rel', 'cop_id', 'job_id', string='Contributor Job Positions')
    contrib_employee_ids = fields.Many2many('hr.employee', 'kms_cop_contrib_emp_rel', 'cop_id', 'emp_id', string='Contributor Employees')

    # Cascading Viewer Target Group (empty = all employees can view)
    viewer_department_ids = fields.Many2many('hr.department', 'kms_cop_view_dept_rel', 'cop_id', 'dept_id', string='Viewer Departments')
    viewer_branch_ids = fields.Many2many('operating.unit', 'kms_cop_view_ou_rel', 'cop_id', 'ou_id', string='Viewer Work Units')
    viewer_job_ids = fields.Many2many('hr.job', 'kms_cop_view_job_rel', 'cop_id', 'job_id', string='Viewer Job Positions')
    viewer_employee_ids = fields.Many2many('hr.employee', 'kms_cop_view_emp_rel', 'cop_id', 'emp_id', string='Viewer Employees')

    contrib_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    contrib_domain_job_ids = fields.Many2many('hr.job', compute='_compute_scope_domains', store=False)
    contrib_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_scope_domains', store=False)
    viewer_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    viewer_domain_job_ids = fields.Many2many('hr.job', compute='_compute_scope_domains', store=False)
    viewer_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_scope_domains', store=False)

    member_ids = fields.Many2many('hr.employee', 'kms_cop_member_rel', 'cop_id', 'employee_id', string='Practitioner Members')
    public_member_ids = fields.Many2many(
        'hr.employee.public',
        compute='_compute_public_member_ids',
        compute_sudo=True,
        string='Joined Practitioner Members',
    )
    member_count = fields.Integer(string='Member Count', compute='_compute_member_count', store=True)

    idea_ids = fields.One2many('kms.cop.idea', 'cop_id', string='CoP Ideas & Attachments')
    idea_sort_by = fields.Selection([
        ('latest', 'Latest'),
        ('most_liked', 'Most Liked'),
    ], string='Sort Ideas By', default='latest', store=False)
    most_liked_idea_ids = fields.Many2many('kms.cop.idea', compute='_compute_most_liked_ideas', string='Most Liked Ideas')
    idea_count = fields.Integer(string='Ideas Count', compute='_compute_thread_count')
    thread_ids = fields.One2many('kms.cop.thread', 'cop_id', string='Discussion Threads / Q&A')
    thread_count = fields.Integer(string='Discussions Count', compute='_compute_thread_count')

    state = fields.Selection([
        ('draft', 'Draft'),
        ('open', 'Started & Active'),
        ('closed', 'Closed & Summarized'),
    ], string='Status', default='draft', required=True, tracking=True)
    closing_summary = fields.Html(string='Creator Summary & Final Insights')
    closing_attachment_file = fields.Binary(string='Attached Findings Report', attachment=False)
    closing_attachment_filename = fields.Char(string='Findings Filename')
    closed_by = fields.Many2one('res.users', string='Closed By', readonly=True)
    closed_date = fields.Datetime(string='Closed On', readonly=True)

    user_can_contribute = fields.Boolean(string='Current User Can Contribute', compute='_compute_user_permissions')
    user_can_manage = fields.Boolean(string='Current User Can Close / Summarize', compute='_compute_user_permissions')

    active = fields.Boolean(default=True)

    @api.depends(
        'contrib_department_ids', 'contrib_branch_ids', 'contrib_job_ids',
        'viewer_department_ids', 'viewer_branch_ids', 'viewer_job_ids',
    )
    def _compute_scope_domains(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            c_ou, c_job, c_emp = helper.resolve_cascading_scope_ids(
                rec.contrib_department_ids, rec.contrib_branch_ids, rec.contrib_job_ids
            )
            v_ou, v_job, v_emp = helper.resolve_cascading_scope_ids(
                rec.viewer_department_ids, rec.viewer_branch_ids, rec.viewer_job_ids
            )
            rec.contrib_domain_ou_ids = [(6, 0, c_ou)]
            rec.contrib_domain_job_ids = [(6, 0, c_job)]
            rec.contrib_domain_emp_ids = [(6, 0, c_emp)]
            rec.viewer_domain_ou_ids = [(6, 0, v_ou)]
            rec.viewer_domain_job_ids = [(6, 0, v_job)]
            rec.viewer_domain_emp_ids = [(6, 0, v_emp)]

    @api.depends('expert_match_by', 'skill_ids', 'competency_ids')
    def _compute_available_expert_ids(self):
        Expert = self.env['kms.expert.directory'].sudo()
        for rec in self:
            if rec.expert_match_by == 'competency' and rec.competency_ids:
                experts = Expert.search([
                    ('active', '=', True),
                    ('competency_ids', 'in', rec.competency_ids.ids),
                ])
                rec.available_expert_ids = [(6, 0, experts.ids)]
            elif rec.expert_match_by == 'skill_tag' and rec.skill_ids:
                experts = Expert.search([
                    ('active', '=', True),
                    ('skill_ids', 'in', rec.skill_ids.ids),
                ])
                rec.available_expert_ids = [(6, 0, experts.ids)]
            else:
                rec.available_expert_ids = [(5, 0, 0)]

    @api.depends('member_ids')
    def _compute_member_count(self):
        for rec in self:
            rec.member_count = len(rec.member_ids)

    def _compute_thread_count(self):
        for rec in self:
            rec.thread_count = len(rec.thread_ids)
            rec.idea_count = len(rec.idea_ids)

    @api.depends('idea_ids', 'idea_ids.like_count')
    def _compute_most_liked_ideas(self):
        for rec in self:
            sorted_ideas = rec.idea_ids.sorted(key=lambda i: (i.like_count, i.id), reverse=True)
            rec.most_liked_idea_ids = [(6, 0, sorted_ideas.ids)]

    def _is_user_privileged_mgr(self, user=None):
        is_explicit = user is not None
        user = user or self.env.user
        return bool(
            (not is_explicit and self.env.su)
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        )

    @api.depends('member_ids')
    def _compute_public_member_ids(self):
        for rec in self:
            rec.public_member_ids = [(6, 0, rec.sudo().member_ids.ids)]

    def _user_can_contribute_cop(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        rec_s = self.sudo()
        if self._is_user_privileged_mgr(user) or user == rec_s.create_uid:
            return True
        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        if emp and (emp == rec_s.facilitator_id or emp == rec_s.co_facilitator_id or emp in rec_s.member_ids):
            return True
        if emp and emp in rec_s.expert_ids.mapped('employee_id'):
            return True
        has_contrib_scope = bool(
            rec_s.contrib_department_ids or rec_s.contrib_branch_ids
            or rec_s.contrib_job_ids or rec_s.contrib_employee_ids
        )
        if has_contrib_scope:
            return self.env['kms.lms.scope.mixin'].matches_org_scope(
                emp, rec_s.contrib_department_ids, rec_s.contrib_branch_ids,
                rec_s.contrib_job_ids, rec_s.contrib_employee_ids,
            )
        return False

    def _user_can_view_cop(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        rec_s = self.sudo()
        if rec_s.state == 'draft':
            if self._is_user_privileged_mgr(user) or user == rec_s.create_uid:
                return True
            emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
            return bool(emp and (emp == rec_s.facilitator_id or emp == rec_s.co_facilitator_id))
        if self._is_user_privileged_mgr(user) or user.has_group('bunna_kms_lms.group_kms_lms_auditor') or self._user_can_contribute_cop(user):
            return True
        has_view_scope = bool(
            self.viewer_department_ids or self.viewer_branch_ids
            or self.viewer_job_ids or self.viewer_employee_ids
        )
        if not has_view_scope:
            return True
        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        return self.env['kms.lms.scope.mixin'].matches_org_scope(
            emp, self.viewer_department_ids, self.viewer_branch_ids,
            self.viewer_job_ids, self.viewer_employee_ids,
        )

    @api.depends('state', 'facilitator_id', 'co_facilitator_id', 'member_ids', 'contrib_department_ids', 'contrib_branch_ids', 'contrib_job_ids', 'contrib_employee_ids')
    @api.depends_context('uid')
    def _compute_user_permissions(self):
        for rec in self:
            rec_s = rec.sudo()
            is_mgr = rec._is_user_privileged_mgr() or self.env.user == rec_s.create_uid
            emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
            if emp and (emp == rec_s.facilitator_id or emp == rec_s.co_facilitator_id):
                is_mgr = True
            rec.user_can_manage = is_mgr
            rec.user_can_contribute = (rec.state == 'open') and rec._user_can_contribute_cop()

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if not bypass_access and not self.env.su and not self.env.context.get('bypass_kms_scope') and not self._is_user_privileged_mgr():
            all_recs = self.with_context(bypass_kms_scope=True).sudo().search(Domain(domain))
            visible_ids = [r.id for r in all_recs if r._user_can_view_cop(self.env.user)]
            domain = Domain(domain) & Domain('id', 'in', visible_ids)
        return super()._search(domain, offset=offset, limit=limit, order=order, active_test=active_test, bypass_access=bypass_access)

    def _notify_targeted_contributors(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            rec_s = rec.sudo()
            emps = rec_s.member_ids | rec_s.expert_ids.mapped('employee_id')
            has_contrib = bool(
                rec_s.contrib_department_ids or rec_s.contrib_branch_ids
                or rec_s.contrib_job_ids or rec_s.contrib_employee_ids
            )
            if has_contrib:
                emps |= helper.resolve_scope_employees(
                    rec_s.company_id.id, rec_s.contrib_department_ids, rec_s.contrib_branch_ids,
                    rec_s.contrib_job_ids, rec_s.contrib_employee_ids,
                )
            users = emps.mapped('user_id')
            if users:
                self.env['kms.lms.audit.log'].notify_users(
                    rec, users,
                    subject=_("Invited to Community of Practice: %s") % rec.name,
                    message_text=_("You have been invited to contribute to CoP '%s' (%s). Objective: %s") % (
                        rec.name, rec.code, rec.question_prompt or rec.objective or ''
                    ),
                    toast_type='info',
                )

    @api.model_create_multi
    def create(self, vals_list):
        emp_rel_fields = (
            'member_ids', 'contrib_employee_ids', 'viewer_employee_ids',
            'co_facilitator_id',
        )
        deferred_emp_vals = []
        clean_vals_list = []
        for vals in vals_list:
            v = dict(vals)
            if v.get('code', _('New')) == _('New'):
                v['code'] = self.env['ir.sequence'].next_by_code('kms.cop.sequence') or 'COP-001'
            emp_vals = {}
            for fname in emp_rel_fields:
                if fname in v:
                    emp_vals[fname] = v.pop(fname)
            deferred_emp_vals.append(emp_vals)
            clean_vals_list.append(v)
        records = super(KmsCommunityOfPractice, self.with_context(kms_employee_select=True)).create(clean_vals_list)
        for rec, emp_vals in zip(records, deferred_emp_vals):
            if emp_vals:
                rec.with_context(cop_internal_write=True).sudo().write(emp_vals)
        return records

    def write(self, vals):
        if not self.env.su and not self.env.context.get('cop_internal_write'):
            content_keys = set(vals.keys()) - {'message_follower_ids', 'activity_ids', 'idea_sort_by', 'most_liked_idea_ids'}
            if not content_keys and (set(vals.keys()) & {'idea_sort_by', 'most_liked_idea_ids'}):
                return True
            if content_keys and content_keys != {'member_ids'}:
                for rec in self:
                    rec_s = rec.sudo()
                    is_creator = (
                        rec._is_user_privileged_mgr()
                        or self.env.user == rec_s.create_uid
                        or (rec_s.facilitator_id and rec_s.facilitator_id.user_id == self.env.user)
                        or (rec_s.co_facilitator_id and rec_s.co_facilitator_id.user_id == self.env.user)
                    )
                    if content_keys <= {'idea_ids', 'thread_ids'}:
                        if rec.state != 'open':
                            raise UserError(_("Contributions can only be added when the Community of Practice is Started & Active."))
                        if not rec._user_can_contribute_cop():
                            raise AccessError(_("Access Denied: Only authorized CoP Contributors can add ideas or discussions."))
                    elif not is_creator:
                        raise AccessError(_("Access Denied: Viewers and non-creators cannot modify this Community of Practice."))
                    elif rec.state != 'draft':
                        allowed_after_start = {
                            'contrib_department_ids', 'contrib_branch_ids', 'contrib_job_ids', 'contrib_employee_ids',
                            'viewer_department_ids', 'viewer_branch_ids', 'viewer_job_ids', 'viewer_employee_ids',
                            'member_ids', 'closing_summary', 'closing_attachment_file', 'closing_attachment_filename',
                            'idea_ids', 'thread_ids',
                        }
                        if not (content_keys <= allowed_after_start):
                            raise UserError(_(
                                "Once a Community of Practice is started, charter and leadership fields are locked. "
                                "You can only update Contributor/Viewer target groups or closing findings."
                            ))
        emp_rel_fields = (
            'member_ids', 'contrib_employee_ids', 'viewer_employee_ids',
            'facilitator_id', 'co_facilitator_id',
        )
        regular_vals = dict(vals)
        emp_vals = {}
        for fname in emp_rel_fields:
            if fname in regular_vals:
                emp_vals[fname] = regular_vals.pop(fname)
        res = True
        if regular_vals:
            res = super(KmsCommunityOfPractice, self.with_context(kms_employee_select=True)).write(regular_vals)
        if emp_vals:
            super(KmsCommunityOfPractice, self.sudo()).write(emp_vals)
        if any(k in vals for k in ('member_ids', 'expert_ids', 'contrib_department_ids', 'contrib_branch_ids', 'contrib_job_ids', 'contrib_employee_ids')):
            self.filtered(lambda r: r.state == 'open')._notify_targeted_contributors()
        return res

    def action_start_cop(self):
        for rec in self:
            rec_s = rec.sudo()
            is_mgr = (
                rec._is_user_privileged_mgr()
                or self.env.user == rec_s.create_uid
                or (rec_s.facilitator_id and rec_s.facilitator_id.user_id == self.env.user)
                or (rec_s.co_facilitator_id and rec_s.co_facilitator_id.user_id == self.env.user)
            )
            if not is_mgr:
                raise AccessError(_("Only the CoP Creator, Facilitator, or HR/KM Administrator can start this Community of Practice."))
            if rec.state != 'draft':
                raise UserError(_("This Community of Practice has already been started."))
            rec.with_context(cop_internal_write=True).write({'state': 'open'})
            rec._notify_targeted_contributors()
            rec.message_post(body=_("Community of Practice started and contributors invited by %s.") % self.env.user.name)

    def action_close_cop(self):
        for rec in self:
            rec_s = rec.sudo()
            if not (rec._is_user_privileged_mgr() or self.env.user == rec_s.create_uid or (rec_s.facilitator_id and rec_s.facilitator_id.user_id == self.env.user)):
                raise AccessError(_("Only the CoP Creator, Facilitator, or HR/KM Administrator can close this Community of Practice."))
            if not rec.closing_summary and not rec.closing_attachment_file:
                raise ValidationError(_("Please add a Closing Summary or attach your Findings before closing this CoP."))
            rec.with_context(cop_internal_write=True).write({
                'state': 'closed',
                'closed_by': self.env.user.id,
                'closed_date': fields.Datetime.now(),
            })
            rec.message_post(body=_("Community of Practice closed and summarized by %s.") % self.env.user.name)

    def action_reopen_cop(self):
        for rec in self:
            rec_s = rec.sudo()
            if not (rec._is_user_privileged_mgr() or self.env.user == rec_s.create_uid or (rec_s.facilitator_id and rec_s.facilitator_id.user_id == self.env.user)):
                raise AccessError(_("Only the CoP Creator, Facilitator, or HR/KM Administrator can reopen this Community of Practice."))
            rec.with_context(cop_internal_write=True).write({'state': 'open'})

    def action_join_cop(self):
        """Current eligible employee joins the CoP."""
        self.ensure_one()
        if self.state != 'open':
            raise UserError(_("This Community of Practice is closed."))
        emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if not emp:
            raise ValidationError(_("Your user account is not linked to an active Employee profile."))
        rec_s = self.sudo()
        if not self._user_can_contribute_cop():
            has_contrib = bool(
                rec_s.contrib_department_ids or rec_s.contrib_branch_ids
                or rec_s.contrib_job_ids or rec_s.contrib_employee_ids
            )
            if has_contrib:
                raise AccessError(_("Only employees in the Contributor Target Group are eligible to join and contribute ideas."))
        if emp not in rec_s.member_ids:
            self.with_context(cop_internal_write=True).sudo().write({'member_ids': [(4, emp.id)]})
            self.message_post(body=_("Employee %s has joined the Community of Practice.") % emp.name)

    def _prepare_explicit_conversion_defaults(self):
        self.ensure_one()
        rec_s = self.sudo()
        parts = []
        closing_txt = self._clean_html_text(rec_s.closing_summary)
        if closing_txt:
            parts.append(closing_txt)
        if rec_s.question_prompt:
            parts.append(_("Guiding Question: %s") % rec_s.question_prompt)
        if rec_s.objective:
            parts.append(_("Charter & Objectives: %s") % rec_s.objective)
        for idea in rec_s.idea_ids:
            parts.append(f"- {idea.idea_title}: {idea.idea_body}")

        att_file = rec_s.closing_attachment_file or False
        att_name = rec_s.closing_attachment_filename or False
        if not att_file:
            with_att = rec_s.idea_ids.filtered(lambda i: i.attachment_file)[:1]
            if with_att:
                att_file = with_att.attachment_file
                att_name = with_att.attachment_filename

        return {
            'document_title': f"{rec_s.name}",
            'department_id': rec_s.department_id.id if rec_s.department_id else False,
            'company_id': (rec_s.company_id or self.env.company).id,
            'summary': "\n\n".join(parts).strip(),
            'attachment_file': att_file,
            'attachment_filename': att_name,
            'source_reference': f"CoP ({rec_s.code}): {rec_s.name}",
        }

    def _finalize_explicit_conversion(self, doc):
        self.ensure_one()
        self.with_context(cop_internal_write=True).sudo().write({'promoted_document_id': doc.id})
        self.message_post(
            body=_("Community of Practice converted to Explicit Draft Document '%s'.") % doc.name
        )


class KmsCopIdea(models.Model):
    _name = 'kms.cop.idea'
    _description = 'CoP Contributor Idea / Attachment'
    _order = 'create_date desc, id desc'

    cop_id = fields.Many2one('kms.cop', string='Community of Practice', required=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', related='cop_id.company_id', store=True, index=True)
    contributor_id = fields.Many2one(
        'hr.employee', string='Contributor',
        default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1),
        required=True, readonly=True,
    )
    idea_title = fields.Char(string='Idea Title / Key Point', required=True)
    idea_body = fields.Text(string='Detailed Idea / Practical Know-How', required=True)
    attachment_file = fields.Binary(string='Attachment (Optional)', attachment=False)
    attachment_filename = fields.Char(string='Attachment Filename')
    liked_user_ids = fields.Many2many('res.users', 'kms_cop_idea_like_rel', 'idea_id', 'user_id', string='Liked By')
    like_count = fields.Integer(string='Likes', compute='_compute_like_count', store=True, default=0)
    user_has_liked = fields.Boolean(string='Liked by Me', compute='_compute_user_has_liked')

    @api.depends('liked_user_ids')
    def _compute_like_count(self):
        for rec in self:
            rec.like_count = len(rec.liked_user_ids)

    @api.depends('liked_user_ids')
    @api.depends_context('uid')
    def _compute_user_has_liked(self):
        uid = self.env.user.id
        for rec in self:
            rec.user_has_liked = uid in rec.sudo().liked_user_ids.ids

    def action_toggle_like(self):
        uid = self.env.user.id
        for rec in self:
            rec_s = rec.sudo()
            if uid in rec_s.liked_user_ids.ids:
                rec_s.write({'liked_user_ids': [(3, uid)]})
            else:
                rec_s.write({'liked_user_ids': [(4, uid)]})

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                cop = self.env['kms.cop'].browse(vals.get('cop_id'))
                if cop.exists():
                    if cop.state != 'open':
                        raise UserError(_("This CoP is closed. Ideas cannot be submitted."))
                    if not cop._user_can_contribute_cop():
                        raise AccessError(_("Access Denied: View-only users cannot submit CoP ideas."))
        records = super().create(vals_list)
        for rec in records:
            if rec.cop_id and rec.contributor_id and rec.contributor_id not in rec.cop_id.sudo().member_ids:
                rec.cop_id.with_context(cop_internal_write=True).sudo().write({
                    'member_ids': [(4, rec.contributor_id.id)]
                })
        return records

    def write(self, vals):
        if not self.env.su:
            for rec in self:
                if rec.cop_id.state != 'open' or not rec.cop_id._user_can_contribute_cop():
                    raise AccessError(_("Access Denied: Cannot edit ideas on this CoP."))
        return super().write(vals)


class KmsCopThread(models.Model):
    """
    Q&A and Discussion Thread within a Community of Practice.
    """
    _name = 'kms.cop.thread'
    _description = 'CoP Discussion / Q&A Thread'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'kms.explicit.convertible.mixin']
    _order = 'create_date desc'

    cop_id = fields.Many2one('kms.cop', string='Community of Practice', required=True, ondelete='cascade', tracking=True)
    company_id = fields.Many2one('res.company', related='cop_id.company_id', store=True, index=True)
    title = fields.Char(string='Topic / Question', required=True, tracking=True)
    category_id = fields.Many2one('kms.cop.thread.category', string='Discussion Category', required=True, tracking=True)
    tag_ids = fields.Many2many('kms.cop.thread.tag', string='Tags / Search Keywords')
    author_id = fields.Many2one('hr.employee', string='Author', default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1), required=True, tracking=True)
    department_id = fields.Many2one('hr.department', string='Department / Branch', related='author_id.department_id', store=True)
    body = fields.Html(string='Discussion Context / Problem Statement', required=True)
    attachment_file = fields.Binary(string='Attachment / Evidence (base64)', attachment=False)
    attachment_filename = fields.Char(string='Attachment Filename')
    
    state = fields.Selection([
        ('open', 'Open for Discussion'),
        ('answered', 'Answered / Solved'),
        ('formalized', 'Formalized into Knowledge Asset')
    ], string='Status', default='open', tracking=True, index=True)

    response_ids = fields.One2many('kms.cop.response', 'thread_id', string='Contributions & Responses')
    response_count = fields.Integer(string='Replies Count', compute='_compute_response_count', store=True)
    best_response_id = fields.Many2one('kms.cop.response', string='Accepted Solution / Best Answer', tracking=True)
    views_count = fields.Integer(string='Views', default=0)
    knowledge_capture_id = fields.Many2one('kms.knowledge.capture', string='Linked Knowledge Asset', readonly=True)

    @api.depends('response_ids')
    def _compute_response_count(self):
        for rec in self:
            rec.response_count = len(rec.response_ids)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                cop = self.env['kms.cop'].browse(vals.get('cop_id'))
                if cop.exists() and (cop.state != 'open' or not cop._user_can_contribute_cop()):
                    raise AccessError(_("Access Denied: Only open CoP Contributors can start discussion threads."))
        return super().create(vals_list)

    def action_mark_open(self):
        self.ensure_one()
        if self.state == 'formalized':
            raise UserError(_("A thread already formalized into a Knowledge Asset cannot be reopened."))
        self.with_context(kms_cop_workflow=True).write({'state': 'open'})

    def write(self, vals):
        if not self.env.su and not self.env.context.get('kms_cop_workflow'):
            edited = set(vals.keys()) - {'message_follower_ids', 'activity_ids', 'views_count'}
            if edited:
                for rec in self:
                    if rec.state == 'formalized':
                        raise UserError(_("Thread '%s' has been formalized into a Knowledge Asset and is locked.") % rec.title)
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            for rec in self:
                if rec.state == 'formalized':
                    raise UserError(_("Formalized CoP threads cannot be deleted."))
        return super().unlink()

    def action_formalize_to_knowledge_asset(self):
        """Convert this solved discussion thread into a governed tacit knowledge capture asset."""
        self.ensure_one()
        rec_s = self.sudo()
        expert = rec_s.best_response_id.author_id or rec_s.author_id
        facilitator = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1) or rec_s.cop_id.facilitator_id or expert
        dept = rec_s.department_id or rec_s.cop_id.department_id or expert.department_id
        capture_type = self.env['kms.knowledge.capture.type'].search([], limit=1)

        all_contributors = (rec_s.author_id | rec_s.response_ids.mapped('author_id')).filtered(lambda e: e.exists())
        body_txt = html2plaintext(rec_s.body or '').strip()
        title_txt = (rec_s.title or '').strip()
        question_txt = f"{title_txt}\n{body_txt}" if body_txt and body_txt != title_txt else (title_txt or body_txt or _("CoP Discussion"))
        qa_lines = []
        for resp in rec_s.response_ids:
            if not resp.author_id:
                continue
            ans_txt = html2plaintext(resp.body or '').strip() or (resp.attachment_filename or _('(See attachment)'))
            if resp.is_solution:
                ans_txt = _("[Accepted Solution] %s") % ans_txt
            qa_lines.append((0, 0, {
                'contributor_id': resp.author_id.id,
                'question': question_txt,
                'answer': ans_txt,
                'attachment_file': resp.attachment_file or False,
                'attachment_filename': resp.attachment_filename or False,
            }))

        vals = {
            'name': _("Solved CoP Discussion: %s") % self.title,
            'company_id': (rec_s.company_id or rec_s.cop_id.company_id or self.env.company).id,
            'expert_id': expert.id if expert else False,
            'contributor_ids': [(6, 0, all_contributors.ids)] if all_contributors else False,
            'facilitator_id': facilitator.id if facilitator else False,
            'department_id': dept.id if dept else False,
            'context_background': rec_s.body,
            'key_findings': rec_s.best_response_id.body if rec_s.best_response_id else _("<p>Contributions from CoP: %s</p>") % rec_s.cop_id.name,
            'lessons_learned': _("<p>Identified via Community of Practice [%s]. Best verified solution accepted.</p>") % rec_s.cop_id.name,
            'qa_line_ids': qa_lines,
            'state': 'draft',
        }
        if capture_type:
            vals['capture_type_id'] = capture_type.id

        capture_env = self.env['kms.knowledge.capture'].with_context(kms_employee_select=True)
        if not capture_env.has_access('create'):
            capture_env = capture_env.sudo()
        capture = capture_env.create(vals)
        self.write({
            'state': 'formalized',
            'knowledge_capture_id': capture.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'kms.knowledge.capture',
            'res_id': capture.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _check_explicit_conversion_access(self):
        self.ensure_one()
        user = self.env.user
        rec_s = self.sudo()
        if (
            self.env.su
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
            or user == rec_s.create_uid
            or (rec_s.author_id and rec_s.author_id.user_id == user)
            or (rec_s.cop_id and (rec_s.cop_id.user_can_manage or rec_s.cop_id._user_can_contribute_cop(user)))
        ):
            return True
        raise AccessError(_("You do not have permission to convert this CoP discussion thread into an Explicit Draft Document."))

    def _prepare_explicit_conversion_defaults(self):
        self.ensure_one()
        rec_s = self.sudo()
        parts = []
        best_txt = self._clean_html_text(rec_s.best_response_id.body) if rec_s.best_response_id else ''
        if best_txt:
            parts.append(_("Accepted Solution: %s") % best_txt)
        body_txt = self._clean_html_text(rec_s.body)
        if body_txt:
            parts.append(_("Discussion Context: %s") % body_txt)
        for resp in rec_s.response_ids:
            if resp == rec_s.best_response_id:
                continue
            r_txt = self._clean_html_text(resp.body)
            if r_txt:
                author = resp.author_id.name if resp.author_id else _('Contributor')
                parts.append(f"- {author}: {r_txt}")

        att_file = False
        att_name = False
        if rec_s.best_response_id and rec_s.best_response_id.attachment_file:
            att_file = rec_s.best_response_id.attachment_file
            att_name = rec_s.best_response_id.attachment_filename
        elif rec_s.attachment_file:
            att_file = rec_s.attachment_file
            att_name = rec_s.attachment_filename
        else:
            with_att = rec_s.response_ids.filtered(lambda r: r.attachment_file)[:1]
            if with_att:
                att_file = with_att.attachment_file
                att_name = with_att.attachment_filename

        dept = rec_s.department_id or (rec_s.cop_id.department_id if rec_s.cop_id else False)
        return {
            'document_title': rec_s.title,
            'department_id': dept.id if dept else False,
            'company_id': (rec_s.company_id or rec_s.cop_id.company_id or self.env.company).id,
            'summary': "\n\n".join(parts).strip(),
            'attachment_file': att_file,
            'attachment_filename': att_name,
            'source_reference': f"CoP Thread: {rec_s.title}",
        }


class KmsCopResponse(models.Model):
    _name = 'kms.cop.response'
    _description = 'CoP Discussion Contribution'
    _order = 'is_solution desc, upvotes desc, create_date asc'

    thread_id = fields.Many2one('kms.cop.thread', string='Thread', required=True, ondelete='cascade')
    author_id = fields.Many2one('hr.employee', string='Contributor', default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1), required=True)
    body = fields.Html(string='Response / Know-How Shared', required=True)
    attachment_file = fields.Binary(string='Supporting Attachment / Screenshot (base64)', attachment=False)
    attachment_filename = fields.Char(string='Attachment Filename')
    is_solution = fields.Boolean(string='Marked as Verified Solution', default=False)
    upvotes = fields.Integer(string='Helpful Votes', default=0)
    upvoted_by_ids = fields.Many2many('hr.employee', 'kms_cop_response_upvote_rel', 'response_id', 'employee_id', string='Upvoted By')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                th = self.env['kms.cop.thread'].browse(vals.get('thread_id'))
                if th.exists() and th.cop_id and (th.cop_id.state != 'open' or not th.cop_id._user_can_contribute_cop()):
                    raise AccessError(_("Access Denied: Only open CoP Contributors can post discussion responses."))
        return super().create(vals_list)

    def action_mark_as_solution(self):
        self.ensure_one()
        # Reset any prior solution in this thread
        self.thread_id.response_ids.filtered(lambda r: r.id != self.id).write({'is_solution': False})
        self.is_solution = True
        self.thread_id.best_response_id = self.id
        self.thread_id.state = 'answered'
        company = self.thread_id.company_id or self.env.company
        pts = company.kms_points_cop_discussion
        if pts and self.author_id and 'kms.lms.gamification.point' in self.env:
            self.env['kms.lms.gamification.point'].sudo().create({
                'employee_id': self.author_id.id,
                'company_id': company.id,
                'source_type': 'kms_cop',
                'points': pts,
                'description': f"Verified CoP Solution: {self.thread_id.title}",
                'res_model': 'kms.cop.response',
                'res_id': self.id,
            })

    def action_upvote(self):
        self.ensure_one()
        emp = self.env.user.employee_id or self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if emp:
            if emp == self.author_id:
                raise UserError(_("You cannot upvote your own contribution."))
            if emp in self.upvoted_by_ids:
                raise UserError(_("You have already upvoted this contribution."))
            self.sudo().write({
                'upvoted_by_ids': [(4, emp.id)],
                'upvotes': self.upvotes + 1,
            })
        else:
            self.upvotes += 1


class KmsDiscussionForum(models.Model):
    """
    KMS #6: Standalone Discussion Forum with Question, Objectives,
    and configurable Maximum Allowed Ideas per Employee.
    """
    _name = 'kms.discussion.forum'
    _description = 'KMS Discussion Forum'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'kms.explicit.convertible.mixin']
    _order = 'create_date desc, id desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Forum Title', required=True, tracking=True)
    code = fields.Char(string='Forum Code', copy=False, default=lambda self: _('New'))
    creator_id = fields.Many2one('res.users', string='Forum Creator', default=lambda self: self.env.user, readonly=True)
    objective = fields.Text(string='Forum Objectives', required=True)
    question = fields.Html(string='Discussion Question / Prompt', required=True)
    max_ideas_per_employee = fields.Integer(
        string='Max Ideas Allowed Per Employee',
        default=3,
        required=True,
        help='Maximum number of idea lines each employee may contribute to this forum.',
    )

    # Optional cascading target group (empty = everyone can participate & view)
    target_department_ids = fields.Many2many('hr.department', 'kms_forum_dept_rel', 'forum_id', 'dept_id', string='Target Departments')
    target_branch_ids = fields.Many2many('operating.unit', 'kms_forum_ou_rel', 'forum_id', 'ou_id', string='Target Work Units')
    target_job_ids = fields.Many2many('hr.job', 'kms_forum_job_rel', 'forum_id', 'job_id', string='Target Job Positions')
    target_employee_ids = fields.Many2many('hr.employee', 'kms_forum_emp_rel', 'forum_id', 'emp_id', string='Target Employees')
    target_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_target_domains', store=False)
    target_domain_job_ids = fields.Many2many('hr.job', compute='_compute_target_domains', store=False)
    target_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_target_domains', store=False)

    idea_ids = fields.One2many('kms.discussion.idea', 'forum_id', string='Submitted Ideas')
    idea_sort_by = fields.Selection([
        ('latest', 'Latest'),
        ('most_liked', 'Most Liked'),
    ], string='Sort Ideas By', default='latest', store=False)
    most_liked_idea_ids = fields.Many2many('kms.discussion.idea', compute='_compute_most_liked_ideas', string='Most Liked Ideas')
    idea_count = fields.Integer(string='Total Ideas', compute='_compute_idea_stats')
    my_idea_count = fields.Integer(string='My Submitted Ideas', compute='_compute_idea_stats')
    user_can_add_idea = fields.Boolean(string='Can Submit Idea', compute='_compute_idea_stats')
    user_can_manage = fields.Boolean(string='Can Manage Forum', compute='_compute_idea_stats')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('open', 'Open for Ideas'),
        ('closed', 'Closed'),
    ], string='Status', default='draft', required=True, tracking=True)

    @api.constrains('max_ideas_per_employee')
    def _check_max_ideas_positive(self):
        for rec in self:
            if rec.max_ideas_per_employee < 1:
                raise ValidationError(_("Maximum ideas allowed per employee must be at least 1."))

    @api.depends('target_department_ids', 'target_branch_ids', 'target_job_ids')
    def _compute_target_domains(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            ou_ids, job_ids, emp_ids = helper.resolve_cascading_scope_ids(
                rec.target_department_ids, rec.target_branch_ids, rec.target_job_ids
            )
            rec.target_domain_ou_ids = [(6, 0, ou_ids)]
            rec.target_domain_job_ids = [(6, 0, job_ids)]
            rec.target_domain_emp_ids = [(6, 0, emp_ids)]

    @api.depends(
        'state', 'idea_ids', 'idea_ids.employee_id', 'max_ideas_per_employee', 'creator_id',
        'target_department_ids', 'target_branch_ids', 'target_job_ids', 'target_employee_ids',
    )
    @api.depends_context('uid')
    def _compute_idea_stats(self):
        emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        is_priv = (
            self.env.su
            or self.env.user._is_superuser()
            or self.env.user.has_group('base.group_system')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        )
        for rec in self:
            rec_s = rec.sudo()
            rec.user_can_manage = is_priv or (self.env.user == rec_s.creator_id) or (self.env.user == rec_s.create_uid)
            rec.idea_count = len(rec.idea_ids)
            mine = len(rec.idea_ids.filtered(lambda i: emp and i.employee_id == emp))
            rec.my_idea_count = mine
            in_scope = self.env['kms.lms.scope.mixin'].matches_org_scope(
                emp, rec.target_department_ids, rec.target_branch_ids,
                rec.target_job_ids, rec.target_employee_ids,
            )
            rec.user_can_add_idea = (rec.state == 'open') and bool(emp) and in_scope and (mine < rec.max_ideas_per_employee)

    @api.depends('idea_ids', 'idea_ids.like_count')
    def _compute_most_liked_ideas(self):
        for rec in self:
            sorted_ideas = rec.idea_ids.sorted(key=lambda i: (i.like_count, i.id), reverse=True)
            rec.most_liked_idea_ids = [(6, 0, sorted_ideas.ids)]

    @api.model_create_multi
    def create(self, vals_list):
        deferred_emps = []
        clean_vals = []
        for vals in vals_list:
            v = dict(vals)
            if v.get('code', _('New')) == _('New'):
                seq = self.env['ir.sequence'].next_by_code('kms.cop.sequence') or 'FRM-001'
                v['code'] = seq.replace('COP', 'FRM')
            deferred_emps.append(v.pop('target_employee_ids', None))
            clean_vals.append(v)
        records = super(KmsDiscussionForum, self.with_context(kms_employee_select=True)).create(clean_vals)
        for rec, target_emps in zip(records, deferred_emps):
            if target_emps is not None:
                rec.with_context(forum_internal_write=True).sudo().write({'target_employee_ids': target_emps})
        return records

    def write(self, vals):
        if not self.env.su and not self.env.context.get('forum_internal_write'):
            locked_fields = {'name', 'max_ideas_per_employee', 'objective', 'question'}
            content_keys = set(vals.keys()) - {'message_follower_ids', 'activity_ids', 'idea_sort_by', 'most_liked_idea_ids'}
            if not content_keys and (set(vals.keys()) & {'idea_sort_by', 'most_liked_idea_ids'}):
                return True
            if content_keys:
                emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
                is_priv = (
                    self.env.user._is_superuser()
                    or self.env.user.has_group('base.group_system')
                    or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
                    or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
                )
                for rec in self:
                    rec_s = rec.sudo()
                    is_manager = is_priv or (self.env.user == rec_s.creator_id) or (self.env.user == rec_s.create_uid)
                    if rec.state != 'draft' and (content_keys & locked_fields):
                        raise UserError(_("Forum Title, Max Ideas Allowed, Objectives, and Discussion Question are locked once the forum is started."))
                    if content_keys <= {'idea_ids'}:
                        if rec.state != 'open':
                            raise UserError(_("Ideas can only be submitted when Discussion Forum '%s' is Open for Ideas.") % rec.name)
                        in_scope = self.env['kms.lms.scope.mixin'].matches_org_scope(
                            emp, rec_s.target_department_ids, rec_s.target_branch_ids,
                            rec_s.target_job_ids, rec_s.target_employee_ids,
                        )
                        if not emp or not in_scope:
                            raise AccessError(_("Access Denied: You are outside this forum's target audience."))
                    elif not is_manager:
                        raise AccessError(_("Access Denied: Only the Forum Creator or KM/HR Administrator can modify forum settings."))
        vals_copy = dict(vals)
        target_emps = vals_copy.pop('target_employee_ids', None)
        res = True
        if vals_copy:
            res = super(KmsDiscussionForum, self.with_context(kms_employee_select=True)).write(vals_copy)
        if target_emps is not None:
            super(KmsDiscussionForum, self.sudo()).write({'target_employee_ids': target_emps})
        return res

    def _notify_targeted_participants(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            rec_s = rec.sudo()
            has_scope = bool(
                rec_s.target_department_ids or rec_s.target_branch_ids
                or rec_s.target_job_ids or rec_s.target_employee_ids
            )
            if not has_scope:
                continue
            emps = helper.resolve_scope_employees(
                rec_s.company_id.id, rec_s.target_department_ids, rec_s.target_branch_ids,
                rec_s.target_job_ids, rec_s.target_employee_ids,
            )
            users = emps.mapped('user_id')
            if users:
                self.env['kms.lms.audit.log'].notify_users(
                    rec, users,
                    subject=_("Discussion Forum Opened: %s") % rec.name,
                    message_text=_("You are invited to share ideas in Discussion Forum '%s' (%s).") % (rec.name, rec.code),
                    toast_type='info',
                )

    def action_start_forum(self):
        for rec in self:
            if not rec.user_can_manage:
                raise AccessError(_("Only the Forum Creator or KM/HR Administrator can start this Discussion Forum."))
            if rec.state != 'draft':
                raise UserError(_("This Discussion Forum has already been started."))
            rec.with_context(forum_internal_write=True).write({'state': 'open'})
            rec._notify_targeted_participants()
            rec.message_post(body=_("Discussion Forum started and opened for ideas by %s.") % self.env.user.name)

    def action_close_forum(self):
        for rec in self:
            rec.with_context(forum_internal_write=True).write({'state': 'closed'})

    def action_reopen_forum(self):
        for rec in self:
            rec.with_context(forum_internal_write=True).write({'state': 'open'})

    def _prepare_explicit_conversion_defaults(self):
        self.ensure_one()
        rec_s = self.sudo()
        parts = []
        if rec_s.objective:
            parts.append(_("Forum Objectives: %s") % rec_s.objective)
        q_txt = self._clean_html_text(rec_s.question)
        if q_txt:
            parts.append(_("Guiding Question: %s") % q_txt)
        for idea in rec_s.idea_ids:
            parts.append(f"- {idea.idea_title}: {idea.idea_details}")

        att_file = False
        att_name = False
        with_att = rec_s.idea_ids.filtered(lambda i: i.attachment_file)[:1]
        if with_att:
            att_file = with_att.attachment_file
            att_name = with_att.attachment_filename

        creator_emp = self.env['hr.employee'].sudo().search([('user_id', '=', rec_s.creator_id.id)], limit=1) if rec_s.creator_id else False
        dept_id = (
            creator_emp.department_id.id
            if creator_emp and creator_emp.department_id
            else (rec_s.target_department_ids[:1].id if rec_s.target_department_ids else False)
        )
        return {
            'document_title': rec_s.name,
            'department_id': dept_id,
            'company_id': (rec_s.company_id or self.env.company).id,
            'summary': "\n\n".join(parts).strip(),
            'attachment_file': att_file,
            'attachment_filename': att_name,
            'source_reference': f"Discussion Forum ({rec_s.code}): {rec_s.name}",
        }

    def _finalize_explicit_conversion(self, doc):
        self.ensure_one()
        self.with_context(forum_internal_write=True).sudo().write({'promoted_document_id': doc.id})
        self.message_post(
            body=_("Discussion Forum converted to Explicit Draft Document '%s'.") % doc.name
        )


class KmsDiscussionIdea(models.Model):
    _name = 'kms.discussion.idea'
    _description = 'Discussion Forum Idea Line'
    _order = 'create_date desc, id desc'

    forum_id = fields.Many2one('kms.discussion.forum', string='Discussion Forum', required=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', related='forum_id.company_id', store=True, index=True)
    employee_id = fields.Many2one(
        'hr.employee', string='Employee',
        default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1),
        required=True, readonly=True,
    )
    idea_title = fields.Char(string='Idea Summary', required=True)
    idea_details = fields.Text(string='Idea Explanation', required=True)
    attachment_file = fields.Binary(string='Supporting Attachment', attachment=False)
    attachment_filename = fields.Char(string='Filename')
    liked_user_ids = fields.Many2many('res.users', 'kms_discussion_idea_like_rel', 'idea_id', 'user_id', string='Liked By')
    like_count = fields.Integer(string='Likes', compute='_compute_like_count', store=True, default=0)
    user_has_liked = fields.Boolean(string='Liked by Me', compute='_compute_user_has_liked')

    @api.depends('liked_user_ids')
    def _compute_like_count(self):
        for rec in self:
            rec.like_count = len(rec.liked_user_ids)

    @api.depends('liked_user_ids')
    @api.depends_context('uid')
    def _compute_user_has_liked(self):
        uid = self.env.user.id
        for rec in self:
            rec.user_has_liked = uid in rec.sudo().liked_user_ids.ids

    def action_toggle_like(self):
        uid = self.env.user.id
        for rec in self:
            rec_s = rec.sudo()
            if uid in rec_s.liked_user_ids.ids:
                rec_s.write({'liked_user_ids': [(3, uid)]})
            else:
                rec_s.write({'liked_user_ids': [(4, uid)]})

    @api.constrains('forum_id', 'employee_id')
    def _check_employee_idea_limit(self):
        for rec in self:
            forum = rec.forum_id
            if not forum:
                continue
            if forum.state != 'open':
                raise ValidationError(_("Discussion Forum '%s' is closed.") % forum.name)
            emp_count = self.search_count([
                ('forum_id', '=', forum.id),
                ('employee_id', '=', rec.employee_id.id),
            ])
            if emp_count > (forum.max_ideas_per_employee or 1):
                raise ValidationError(_(
                    "Limit Reached: Employee %s can submit at most %d idea(s) in forum '%s'."
                ) % (rec.sudo().employee_id.name, forum.max_ideas_per_employee, forum.name))
