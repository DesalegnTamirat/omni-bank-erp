# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError, AccessError
from odoo.fields import Domain

class KmsExpertDirectory(models.Model):
    """
    FR-KMS-026: Searchable directory of subject matter experts and their areas of expertise.
    Extends or profiles employee tacit capability without delegating reads to restricted hr.version records.
    """
    _name = 'kms.expert.directory'
    _description = 'Organization Subject Matter Expert Directory'
    _order = 'name'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee Profile', required=True, ondelete='cascade')
    name = fields.Char(string='Expert Name', related='employee_id.name', store=True, compute_sudo=True, readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', related='employee_id.department_id', store=True, compute_sudo=True, readonly=True)
    job_id = fields.Many2one('hr.job', string='Job Position', related='employee_id.job_id', store=True, compute_sudo=True, readonly=True)
    work_email = fields.Char(string='Work Email', related='employee_id.work_email', store=True, compute_sudo=True, readonly=True)
    mobile_phone = fields.Char(string='Work Phone', related='employee_id.mobile_phone', store=True, compute_sudo=True, readonly=True)
    active = fields.Boolean(string='Active', default=True)
    expertise_domain_id = fields.Many2one('kms.expert.domain', string='Primary Area of Expertise', required=True)

    skills_summary = fields.Text(string='Technical Competencies & Experience Highlights', required=True)
    skill_ids = fields.Many2many('kms.expert.skill', 'kms_expert_skill_rel', 'expert_id', 'skill_id', string='Skill Tags')
    competency_ids = fields.Many2many(
        'competency.competency',
        'kms_expert_competency_rel',
        'expert_id',
        'competency_id',
        string='Expert Competencies',
        help='Competencies in which this employee is a recognized subject matter expert.',
    )
    years_in_banking = fields.Integer(string='Years of Domain Experience', default=5)
    willing_to_mentor = fields.Boolean(string='Available for Mentoring Staff', default=True)
    endorsements_count = fields.Integer(string='Peer Endorsements', default=0, readonly=True)
    endorsed_by_ids = fields.Many2many('res.users', 'kms_expert_endorse_rel', 'expert_id', 'user_id', string='Endorsed By', readonly=True)
    user_has_endorsed = fields.Boolean(string='Already Endorsed by Me', compute='_compute_user_endorse_flags')
    is_own_profile = fields.Boolean(string='Own Profile', compute='_compute_user_endorse_flags')
    user_can_manage = fields.Boolean(string='Can Edit Profile', compute='_compute_user_can_manage')

    knowledge_capture_ids = fields.One2many('kms.knowledge.capture', 'expert_id', string='Contributed Knowledge Assets')

    def _is_manager_or_profile_owner(self):
        user = self.env.user
        if (
            self.env.su
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
        ):
            return True
        if not self.id:
            return user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
        return bool(self.sudo().employee_id.user_id == user)

    @api.depends('endorsed_by_ids', 'employee_id.user_id')
    @api.depends_context('uid')
    def _compute_user_endorse_flags(self):
        uid = self.env.user.id
        for rec in self:
            rec_s = rec.sudo()
            rec.user_has_endorsed = uid in rec_s.endorsed_by_ids.ids
            rec.is_own_profile = bool(rec_s.employee_id and rec_s.employee_id.user_id.id == uid)

    @api.depends_context('uid')
    def _compute_user_can_manage(self):
        for rec in self:
            rec.user_can_manage = rec._is_manager_or_profile_owner()

    def write(self, vals):
        if not self.env.su:
            for rec in self:
                if not rec._is_manager_or_profile_owner():
                    raise AccessError(_("You can only view and endorse other experts' profiles; editing requires HR / KMLID, Manager, or profile ownership."))
        return super().write(vals)

    def action_endorse_expert(self):
        self.ensure_one()
        if self.sudo().employee_id.user_id == self.env.user:
            raise UserError(_("You cannot endorse your own SME profile."))
        if self.env.user in self.sudo().endorsed_by_ids:
            raise UserError(_("You have already endorsed this Subject Matter Expert."))
        self.sudo().write({
            'endorsed_by_ids': [(4, self.env.user.id)],
            'endorsements_count': (self.endorsements_count or 0) + 1,
        })

    def action_unendorse_expert(self):
        self.ensure_one()
        if self.sudo().employee_id.user_id == self.env.user:
            raise UserError(_("You cannot un-endorse your own SME profile."))
        if self.env.user not in self.sudo().endorsed_by_ids:
            raise UserError(_("You have not endorsed this Subject Matter Expert yet."))
        self.sudo().write({
            'endorsed_by_ids': [(3, self.env.user.id)],
            'endorsements_count': max(0, (self.endorsements_count or 0) - 1),
        })


class KmsKnowledgeCapture(models.Model):
    """
    FR-KMS-028, FR-KMS-029 + KMS #4 Knowledge Capture & Sharing:
    HR creates session, mentions employee contributor(s) to share ideas via Q&A lines and attachments,
    synthesizes into Organized Explicit Knowledge, and controls visibility via cascading Target Group.
    """
    _name = 'kms.knowledge.capture'
    _description = 'Knowledge Capture & Sharing Record'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'kms.explicit.convertible.mixin']
    _order = 'capture_date desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Session / Knowledge Title', required=True, tracking=True)
    capture_code = fields.Char(string='Reference ID', copy=False, default=lambda self: _('New'))

    capture_type_id = fields.Many2one('kms.knowledge.capture.type', string='Capture Methodology', required=True, tracking=True)

    expert_id = fields.Many2one('hr.employee', string='Primary Knowledge Source / Expert', tracking=True)
    contributor_ids = fields.Many2many('hr.employee', 'kms_capture_contrib_rel', 'capture_id', 'employee_id', string='Mentioned Employees / Contributors')
    facilitator_id = fields.Many2one('hr.employee', string='Created By (HR / KM Facilitator)', default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1), required=True)
    capture_date = fields.Date(string='Capture Date', default=fields.Date.context_today)

    department_id = fields.Many2one('hr.department', string='Originating Department')
    context_background = fields.Html(string='Background & Topic Context', required=True)
    key_findings = fields.Html(string='Tacit Insights & Synthesized Summary')
    lessons_learned = fields.Html(string='Organized Explicit Knowledge & Key Takeaways')
    qa_line_ids = fields.One2many('kms.knowledge.capture.qa', 'capture_id', string='Q&A & Idea Sharing Lines')

    # Cascading Viewer Target Group (empty = visible to all employees once published)
    target_department_ids = fields.Many2many('hr.department', 'kms_capture_tgt_dept_rel', 'capture_id', 'dept_id', string='Target Departments')
    target_branch_ids = fields.Many2many('operating.unit', 'kms_capture_tgt_ou_rel', 'capture_id', 'ou_id', string='Target Work Units')
    target_job_ids = fields.Many2many('hr.job', 'kms_capture_tgt_job_rel', 'capture_id', 'job_id', string='Target Job Positions')
    target_employee_ids = fields.Many2many('hr.employee', 'kms_capture_tgt_emp_rel', 'capture_id', 'emp_id', string='Target Employees')
    target_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_target_domains', store=False)
    target_domain_job_ids = fields.Many2many('hr.job', compute='_compute_target_domains', store=False)
    target_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_target_domains', store=False)
    qa_allowed_contributor_ids = fields.Many2many('hr.employee', compute='_compute_qa_allowed_contributors', store=False)

    state = fields.Selection([
        ('draft', 'Draft'),
        ('reviewed', 'Synthesizing / Governance Review'),
        ('published', 'Published (Open for Sharing)'),
        ('converted', 'Converted to Explicit Document')
    ], string='Status', default='draft', tracking=True)

    attachment_file = fields.Binary(string='Attachment / Evidence File (PDF/DOCX/Audio/Video)', attachment=False)
    attachment_filename = fields.Char(string='Attachment Filename')
    attachment_ids = fields.Many2many(
        'ir.attachment',
        'kms_capture_attachment_rel',
        'capture_id',
        'attachment_id',
        string='Additional Files / Videos',
        help='Upload multiple PDFs, documents, audio, or video files captured in this session.',
    )
    video_asset_ids = fields.Many2many(
        'lms.video.asset',
        'kms_capture_video_rel',
        'capture_id',
        'video_id',
        string='Captured Video Assets',
        help='Optional internal video assets linked to this knowledge capture session.',
    )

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

    @api.depends('contributor_ids', 'expert_id', 'facilitator_id')
    def _compute_qa_allowed_contributors(self):
        for rec in self:
            allowed = rec.contributor_ids | rec.expert_id | rec.facilitator_id
            rec.qa_allowed_contributor_ids = [(6, 0, allowed.ids)]

    def _is_user_hr_or_admin(self, user=None):
        is_explicit = user is not None
        user = user or self.env.user
        return bool(
            (not is_explicit and self.env.su)
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
            or user.has_group('bunna_kms_lms.group_kms_lms_auditor')
        )

    def _user_can_view_capture(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        if self._is_user_hr_or_admin(user) or user == self.create_uid:
            return True
        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        if emp and (emp == self.expert_id or emp == self.facilitator_id or emp in self.contributor_ids):
            return True
        if self.state not in ('published', 'converted'):
            return False
        return self.env['kms.lms.scope.mixin'].matches_org_scope(
            emp, self.target_department_ids, self.target_branch_ids,
            self.target_job_ids, self.target_employee_ids,
        )

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if not bypass_access and not self.env.su and not self.env.context.get('bypass_kms_scope') and not self._is_user_hr_or_admin():
            all_recs = self.with_context(bypass_kms_scope=True).sudo().search(Domain(domain))
            visible_ids = [r.id for r in all_recs if r._user_can_view_capture(self.env.user)]
            domain = Domain(domain) & Domain('id', 'in', visible_ids)
        return super()._search(domain, offset=offset, limit=limit, order=order, active_test=active_test, bypass_access=bypass_access)

    def _notify_mentioned_contributors(self):
        for rec in self:
            rec_s = rec.sudo()
            emps = rec_s.contributor_ids | rec_s.expert_id
            users = emps.mapped('user_id')
            if users:
                self.env['kms.lms.audit.log'].notify_users(
                    rec, users,
                    subject=_("Knowledge Capture Contribution Requested: %s") % rec.name,
                    message_text=_("HR/KM mentioned you on Knowledge Capture session '%s' (%s). Please add your Q&A, insights, or attachments.") % (
                        rec.name, rec.capture_code
                    ),
                    toast_type='info',
                )

    @api.model_create_multi
    def create(self, vals_list):
        emp_rel_fields = ('contributor_ids', 'target_employee_ids')
        deferred_emps = []
        clean_vals = []
        for vals in vals_list:
            v = dict(vals)
            if v.get('capture_code', _('New')) == _('New'):
                v['capture_code'] = self.env['ir.sequence'].next_by_code('kms.capture.sequence') or 'KAP-001'
            emp_vals = {}
            for fname in emp_rel_fields:
                if fname in v:
                    emp_vals[fname] = v.pop(fname)
            deferred_emps.append(emp_vals)
            clean_vals.append(v)
        records = super(KmsKnowledgeCapture, self.with_context(kms_employee_select=True)).create(clean_vals)
        for rec, emp_vals in zip(records, deferred_emps):
            if emp_vals:
                rec.sudo().write(emp_vals)
        records._notify_mentioned_contributors()
        return records

    def write(self, vals):
        if not self.env.su and not self.env.context.get('kms_tacit_workflow'):
            always_editable_scope = {
                'target_department_ids', 'target_branch_ids', 'target_job_ids',
                'target_employee_ids', 'competency_ids', 'competency_line_ids',
            }
            edited = set(vals.keys()) - {'message_follower_ids', 'activity_ids', 'promoted_document_id'} - always_editable_scope
            if edited:
                for rec in self:
                    if rec.state == 'converted':
                        raise UserError(_(
                            "Locked Knowledge Asset: '%s' is '%s' and cannot be modified directly.")
                            % (rec.name, rec.state))
        vals_copy = dict(vals)
        emp_vals = {}
        for fname in ('contributor_ids', 'target_employee_ids'):
            if fname in vals_copy:
                emp_vals[fname] = vals_copy.pop(fname)
        res = True
        if vals_copy:
            res = super(KmsKnowledgeCapture, self.with_context(kms_employee_select=True)).write(vals_copy)
        if emp_vals:
            super(KmsKnowledgeCapture, self.sudo()).write(emp_vals)
        if 'contributor_ids' in vals or 'expert_id' in vals:
            self._notify_mentioned_contributors()
        return res

    def unlink(self):
        if not self.env.su:
            for rec in self:
                if rec.state == 'converted':
                    raise UserError(_("Converted knowledge captures cannot be deleted."))
        return super().unlink()

    def action_validate(self):
        """Publish & open the session so employees/target group can view and still contribute ideas/attachments."""
        self.ensure_one()
        return self.action_publish()

    def action_publish(self):
        self.ensure_one()
        self.with_context(kms_tacit_workflow=True).write({'state': 'published'})
        helper = self.env['kms.lms.scope.mixin']
        has_target = bool(
            self.target_department_ids or self.target_branch_ids
            or self.target_job_ids or self.target_employee_ids
        )
        notify_users = (self.contributor_ids | self.expert_id | self.facilitator_id).mapped('user_id') | self.create_uid
        if has_target:
            target_emps = helper.resolve_scope_employees(
                self.company_id.id, self.target_department_ids, self.target_branch_ids,
                self.target_job_ids, self.target_employee_ids,
            )
            notify_users |= target_emps.mapped('user_id')
        self.env['kms.lms.audit.log'].notify_users(
            self,
            notify_users,
            subject=_("Organized Explicit Knowledge Published: %s") % self.name,
            message_text=_("Organized explicit knowledge '%s' (%s) was published by %s.") % (
                self.name, self.capture_code, self.env.user.name
            ),
            toast_type='success',
        )
        self.env['kms.lms.audit.log'].log_event(
            action='approve',
            subsystem='kms_tacit',
            res_model='kms.knowledge.capture',
            res_id=self.id,
            document_name=self.name,
            company_id=self.company_id.id,
            details=f"Tacit Knowledge published as organized explicit knowledge (contributors: {', '.join((self.contributor_ids | self.expert_id).mapped('name'))})."
        )
        company = self.company_id or self.env.company
        pts = company.kms_points_knowledge_capture
        rewarded = (self.contributor_ids | self.expert_id)
        if pts and rewarded and 'kms.lms.gamification.point' in self.env:
            for emp in rewarded:
                self.env['kms.lms.gamification.point'].sudo().create({
                    'employee_id': emp.id,
                    'company_id': company.id,
                    'source_type': 'kms_tacit',
                    'points': pts,
                    'description': f"Published Knowledge Capture: {self.name}",
                    'res_model': 'kms.knowledge.capture',
                    'res_id': self.id,
                })

    def _prepare_explicit_conversion_defaults(self):
        self.ensure_one()
        rec_s = self.sudo()
        parts = []
        for val in (rec_s.lessons_learned, rec_s.key_findings, rec_s.context_background):
            txt = self._clean_html_text(val)
            if txt:
                parts.append(txt)
        for line in rec_s.qa_line_ids:
            q = (line.question or '').strip()
            a = (line.answer or '').strip()
            if q or a:
                parts.append(f"Q: {q}\nA: {a}" if q else a)
        contributors = ', '.join((rec_s.contributor_ids | rec_s.expert_id).mapped('name'))
        if contributors:
            parts.append(_("Contributors: %s") % contributors)

        att_file = rec_s.attachment_file or False
        att_name = rec_s.attachment_filename or False
        if not att_file:
            with_att = rec_s.qa_line_ids.filtered(lambda l: l.attachment_file)[:1]
            if with_att:
                att_file = with_att.attachment_file
                att_name = with_att.attachment_filename

        extra_atts = rec_s.attachment_ids
        video_assets = rec_s.video_asset_ids
        media_summary = []
        if att_name:
            media_summary.append(att_name)
        media_summary.extend(extra_atts.mapped('name'))
        media_summary.extend([l.attachment_filename for l in rec_s.qa_line_ids if l.attachment_file and l.attachment_filename])
        media_summary.extend(video_assets.mapped('name'))

        return {
            'document_title': f"SOP: {rec_s.name}",
            'department_id': rec_s.department_id.id if rec_s.department_id else False,
            'company_id': (rec_s.company_id or self.env.company).id,
            'summary': "\n\n".join(parts).strip(),
            'attachment_file': att_file,
            'attachment_filename': att_name,
            'source_reference': f"Knowledge Capture ({rec_s.capture_code}): {rec_s.name}",
            'source_media_summary': ', '.join(dict.fromkeys(m for m in media_summary if m)) or False,
        }

    def _finalize_explicit_conversion(self, doc):
        self.ensure_one()
        self.sudo().write({'state': 'converted', 'promoted_document_id': doc.id})
        self.message_post(
            body=_("Promoted to Explicit Draft Document '%s' in the Document Repository.") % doc.name
        )

    def action_promote_to_governed_doc(self):
        """Open the Change to Explicit wizard so summary/attachment flow into a draft Document Repository record."""
        return self.action_open_convert_explicit_wizard()


class KmsKnowledgeCaptureQa(models.Model):
    _name = 'kms.knowledge.capture.qa'
    _description = 'Knowledge Capture Q&A & Idea Line'
    _order = 'id asc'

    capture_id = fields.Many2one('kms.knowledge.capture', string='Knowledge Capture', required=True, ondelete='cascade')
    contributor_id = fields.Many2one(
        'hr.employee', string='Employee / Contributor',
        default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1),
        required=True,
    )
    question = fields.Text(string='Question / Prompt', required=True)
    answer = fields.Text(string='Shared Idea / Answer', required=True)
    attachment_file = fields.Binary(string='Attachment (Optional)', attachment=False)
    attachment_filename = fields.Char(string='Attachment Filename')


class KmsLessonLearned(models.Model):
    """
    KMS #5: Dedicated Project Lessons Learned repository.
    Creator sets Project Title + Contributor Target Group + Viewer Target Group (empty = all see).
    Targeted contributors log lesson text or attachments.
    """
    _name = 'kms.lesson.learned'
    _description = 'Project Lessons Learned'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'kms.explicit.convertible.mixin']
    _order = 'create_date desc, id desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Project Title', required=True, tracking=True)
    code = fields.Char(string='Project Code', copy=False, default=lambda self: _('New'))
    creator_id = fields.Many2one('res.users', string='Created By', default=lambda self: self.env.user, readonly=True)
    department_id = fields.Many2one('hr.department', string='Sponsoring Department')
    operating_unit_id = fields.Many2one('operating.unit', string='Sponsoring Work Unit', tracking=True)
    project_overview = fields.Text(string='Project Summary & Objectives')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('open', 'Open for Lesson Contributions'),
        ('closed', 'Closed & Archived'),
    ], string='Status', default='draft', required=True, tracking=True)

    # Contributor Target Group
    contrib_department_ids = fields.Many2many('hr.department', 'kms_ll_contrib_dept_rel', 'll_id', 'dept_id', string='Contributor Departments')
    contrib_branch_ids = fields.Many2many('operating.unit', 'kms_ll_contrib_ou_rel', 'll_id', 'ou_id', string='Contributor Work Units')
    contrib_job_ids = fields.Many2many('hr.job', 'kms_ll_contrib_job_rel', 'll_id', 'job_id', string='Contributor Job Positions')
    contrib_employee_ids = fields.Many2many('hr.employee', 'kms_ll_contrib_emp_rel', 'll_id', 'emp_id', string='Contributor Employees')

    # Viewer Target Group (empty = all employees can see)
    viewer_department_ids = fields.Many2many('hr.department', 'kms_ll_view_dept_rel', 'll_id', 'dept_id', string='Viewer Departments')
    viewer_branch_ids = fields.Many2many('operating.unit', 'kms_ll_view_ou_rel', 'll_id', 'ou_id', string='Viewer Work Units')
    viewer_job_ids = fields.Many2many('hr.job', 'kms_ll_view_job_rel', 'll_id', 'job_id', string='Viewer Job Positions')
    viewer_employee_ids = fields.Many2many('hr.employee', 'kms_ll_view_emp_rel', 'll_id', 'emp_id', string='Viewer Employees')

    originating_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    contrib_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    contrib_domain_job_ids = fields.Many2many('hr.job', compute='_compute_scope_domains', store=False)
    contrib_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_scope_domains', store=False)
    viewer_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    viewer_domain_job_ids = fields.Many2many('hr.job', compute='_compute_scope_domains', store=False)
    viewer_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_scope_domains', store=False)

    entry_ids = fields.One2many('kms.lesson.learned.entry', 'lesson_learned_id', string='Submitted Lessons Learned')
    entry_count = fields.Integer(string='Lessons Count', compute='_compute_entry_count')
    user_can_contribute = fields.Boolean(string='Can Add Lesson', compute='_compute_permissions')
    user_can_manage = fields.Boolean(string='Can Manage Project', compute='_compute_permissions')

    @api.depends(
        'department_id',
        'contrib_department_ids', 'contrib_branch_ids', 'contrib_job_ids',
        'viewer_department_ids', 'viewer_branch_ids', 'viewer_job_ids',
    )
    def _compute_scope_domains(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            o_ou, _, _ = helper.resolve_cascading_scope_ids(rec.department_id, None, None)
            c_ou, c_job, c_emp = helper.resolve_cascading_scope_ids(
                rec.contrib_department_ids, rec.contrib_branch_ids, rec.contrib_job_ids
            )
            v_ou, v_job, v_emp = helper.resolve_cascading_scope_ids(
                rec.viewer_department_ids, rec.viewer_branch_ids, rec.viewer_job_ids
            )
            rec.originating_domain_ou_ids = [(6, 0, o_ou)]
            rec.contrib_domain_ou_ids = [(6, 0, c_ou)]
            rec.contrib_domain_job_ids = [(6, 0, c_job)]
            rec.contrib_domain_emp_ids = [(6, 0, c_emp)]
            rec.viewer_domain_ou_ids = [(6, 0, v_ou)]
            rec.viewer_domain_job_ids = [(6, 0, v_job)]
            rec.viewer_domain_emp_ids = [(6, 0, v_emp)]

    @api.onchange('department_id')
    def _onchange_department_id_clear_ou(self):
        if self.department_id and self.operating_unit_id:
            o_ou, _, _ = self.env['kms.lms.scope.mixin'].resolve_cascading_scope_ids(self.department_id, None, None)
            if self.operating_unit_id.id not in o_ou:
                self.operating_unit_id = False

    def _compute_entry_count(self):
        for rec in self:
            rec.entry_count = len(rec.entry_ids)

    def _is_priv(self, user=None):
        is_explicit = user is not None
        user = user or self.env.user
        return bool(
            (not is_explicit and self.env.su)
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        )

    def _user_can_contribute_ll(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        if self._is_priv(user) or user == self.creator_id or user == self.create_uid:
            return True
        has_contrib = bool(
            self.contrib_department_ids or self.contrib_branch_ids
            or self.contrib_job_ids or self.contrib_employee_ids
        )
        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        if not has_contrib:
            return bool(emp)
        return self.env['kms.lms.scope.mixin'].matches_org_scope(
            emp, self.contrib_department_ids, self.contrib_branch_ids,
            self.contrib_job_ids, self.contrib_employee_ids,
        )

    def _user_can_view_ll(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        rec_s = self.sudo()
        if rec_s.state == 'draft':
            return bool(self._is_priv(user) or user == rec_s.creator_id or user == rec_s.create_uid)
        if self._is_priv(user) or user.has_group('bunna_kms_lms.group_kms_lms_auditor') or user == self.creator_id or self._user_can_contribute_ll(user):
            return True
        has_view = bool(
            self.viewer_department_ids or self.viewer_branch_ids
            or self.viewer_job_ids or self.viewer_employee_ids
        )
        if not has_view:
            return True
        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        return self.env['kms.lms.scope.mixin'].matches_org_scope(
            emp, self.viewer_department_ids, self.viewer_branch_ids,
            self.viewer_job_ids, self.viewer_employee_ids,
        )

    @api.depends('state', 'creator_id', 'contrib_department_ids', 'contrib_branch_ids', 'contrib_job_ids', 'contrib_employee_ids')
    @api.depends_context('uid')
    def _compute_permissions(self):
        for rec in self:
            rec_s = rec.sudo()
            rec.user_can_manage = (
                rec._is_priv()
                or self.env.user == rec_s.creator_id
                or self.env.user == rec_s.create_uid
            )
            rec.user_can_contribute = (rec.state == 'open') and rec._user_can_contribute_ll()

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if not bypass_access and not self.env.su and not self.env.context.get('bypass_kms_scope') and not self._is_priv():
            all_recs = self.with_context(bypass_kms_scope=True).sudo().search(Domain(domain))
            visible_ids = [r.id for r in all_recs if r._user_can_view_ll(self.env.user)]
            domain = Domain(domain) & Domain('id', 'in', visible_ids)
        return super()._search(domain, offset=offset, limit=limit, order=order, active_test=active_test, bypass_access=bypass_access)

    def _notify_contributors(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            has_contrib = bool(
                rec.contrib_department_ids or rec.contrib_branch_ids
                or rec.contrib_job_ids or rec.contrib_employee_ids
            )
            if not has_contrib:
                continue
            emps = helper.resolve_scope_employees(
                rec.company_id.id, rec.contrib_department_ids, rec.contrib_branch_ids,
                rec.contrib_job_ids, rec.contrib_employee_ids,
            )
            users = emps.mapped('user_id')
            if users:
                self.env['kms.lms.audit.log'].notify_users(
                    rec, users,
                    subject=_("Lessons Learned Contribution Requested: %s") % rec.name,
                    message_text=_("Please share your lessons learned and attachments for project '%s' (%s).") % (rec.name, rec.code),
                    toast_type='info',
                )

    @api.model_create_multi
    def create(self, vals_list):
        emp_rel_fields = ('contrib_employee_ids', 'viewer_employee_ids')
        deferred_emps = []
        clean_vals = []
        for vals in vals_list:
            v = dict(vals)
            if v.get('code', _('New')) == _('New'):
                seq = self.env['ir.sequence'].next_by_code('kms.capture.sequence') or 'LL-001'
                v['code'] = seq.replace('KAP', 'LL')
            emp_vals = {}
            for fname in emp_rel_fields:
                if fname in v:
                    emp_vals[fname] = v.pop(fname)
            deferred_emps.append(emp_vals)
            clean_vals.append(v)
        records = super(KmsLessonLearned, self.with_context(kms_employee_select=True)).create(clean_vals)
        for rec, emp_vals in zip(records, deferred_emps):
            if emp_vals:
                rec.with_context(ll_internal_write=True).sudo().write(emp_vals)
        return records

    def write(self, vals):
        if not self.env.su and not self.env.context.get('ll_internal_write'):
            content_keys = set(vals.keys()) - {'message_follower_ids', 'activity_ids'}
            if content_keys:
                for rec in self:
                    rec_s = rec.sudo()
                    is_manager = (
                        rec._is_priv()
                        or self.env.user == rec_s.creator_id
                        or self.env.user == rec_s.create_uid
                    )
                    if content_keys <= {'entry_ids'}:
                        if rec.state != 'open':
                            raise UserError(_("Lessons can only be added when the project is Open for Lesson Contributions."))
                        if not rec._user_can_contribute_ll():
                            raise AccessError(_("Access Denied: Only employees in the Contributor Target Group can add lessons learned."))
                    elif not is_manager:
                        raise AccessError(_("Access Denied: Only the Project Creator or KM/HR Administrator can edit project details."))
                    elif rec.state != 'draft':
                        allowed_after_start = {
                            'contrib_department_ids', 'contrib_branch_ids', 'contrib_job_ids', 'contrib_employee_ids',
                            'viewer_department_ids', 'viewer_branch_ids', 'viewer_job_ids', 'viewer_employee_ids',
                            'entry_ids',
                        }
                        if not (content_keys <= allowed_after_start):
                            raise UserError(_(
                                "Once a Lessons Learned project is started, only the Contributor and Viewer target groups can be updated."
                            ))
        vals_copy = dict(vals)
        emp_vals = {}
        for fname in ('contrib_employee_ids', 'viewer_employee_ids'):
            if fname in vals_copy:
                emp_vals[fname] = vals_copy.pop(fname)
        res = True
        if vals_copy:
            res = super(KmsLessonLearned, self.with_context(kms_employee_select=True)).write(vals_copy)
        if emp_vals:
            super(KmsLessonLearned, self.sudo()).write(emp_vals)
        if any(k in vals for k in ('contrib_department_ids', 'contrib_branch_ids', 'contrib_job_ids', 'contrib_employee_ids')):
            self.filtered(lambda r: r.state == 'open')._notify_contributors()
        return res

    def action_start_lessons(self):
        for rec in self:
            if not rec.user_can_manage:
                raise AccessError(_("Only the Project Creator or KM/HR Administrator can start this Lessons Learned project."))
            if rec.state != 'draft':
                raise UserError(_("This Lessons Learned project has already been started."))
            rec.with_context(ll_internal_write=True).write({'state': 'open'})
            rec._notify_contributors()
            rec.message_post(body=_("Lessons Learned project started and opened for contributions by %s.") % self.env.user.name)

    def action_close_lessons(self):
        for rec in self:
            rec.with_context(ll_internal_write=True).write({'state': 'closed'})

    def action_reopen_lessons(self):
        for rec in self:
            rec.with_context(ll_internal_write=True).write({'state': 'open'})

    def _prepare_explicit_conversion_defaults(self):
        self.ensure_one()
        rec_s = self.sudo()
        parts = []
        if rec_s.project_overview:
            parts.append(_("Project Overview: %s") % rec_s.project_overview)
        for entry in rec_s.entry_ids:
            author = entry.employee_id.name if entry.employee_id else _('Contributor')
            if entry.lesson_text:
                parts.append(f"- {author}: {entry.lesson_text}")

        att_file = False
        att_name = False
        with_att = rec_s.entry_ids.filtered(lambda e: e.attachment_file)[:1]
        if with_att:
            att_file = with_att.attachment_file
            att_name = with_att.attachment_filename

        return {
            'document_title': rec_s.name,
            'department_id': rec_s.department_id.id if rec_s.department_id else False,
            'company_id': (rec_s.company_id or self.env.company).id,
            'summary': "\n\n".join(parts).strip(),
            'attachment_file': att_file,
            'attachment_filename': att_name,
            'source_reference': f"Lessons Learned ({rec_s.code}): {rec_s.name}",
        }

    def _finalize_explicit_conversion(self, doc):
        self.ensure_one()
        self.with_context(ll_internal_write=True).sudo().write({'promoted_document_id': doc.id})
        self.message_post(
            body=_("Lessons Learned converted to Explicit Draft Document '%s'.") % doc.name
        )


class KmsLessonLearnedEntry(models.Model):
    _name = 'kms.lesson.learned.entry'
    _description = 'Submitted Project Lesson Learned Line'
    _order = 'create_date desc, id desc'

    lesson_learned_id = fields.Many2one('kms.lesson.learned', string='Project Lessons Learned', required=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', related='lesson_learned_id.company_id', store=True, index=True)
    employee_id = fields.Many2one(
        'hr.employee', string='Contributor',
        default=lambda self: self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1),
        required=True, readonly=True,
    )
    lesson_text = fields.Text(string='Lesson Learned', required=True)
    attachment_file = fields.Binary(string='Supporting Attachment', attachment=False)
    attachment_filename = fields.Char(string='Attachment Filename')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                ll = self.env['kms.lesson.learned'].browse(vals.get('lesson_learned_id'))
                if ll.exists():
                    if ll.state != 'open':
                        raise UserError(_("This Lessons Learned project is closed."))
                    if not ll._user_can_contribute_ll():
                        raise AccessError(_("Access Denied: Only employees in the Contributor Target Group can add lessons learned."))
        return super().create(vals_list)
