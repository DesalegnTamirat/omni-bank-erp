# -*- coding: utf-8 -*-
import logging
from odoo import api, fields, models, _

_logger = logging.getLogger(__name__)


class HrCareerIdp(models.Model):
    _inherit = 'hr.career.idp'

    def _sync_active_lms_kms_lines(self):
        for rec in self:
            if rec.employee_id and rec.line_ids:
                try:
                    rec.line_ids._sync_line_from_lms_kms()
                except Exception as exc:
                    _logger.warning("Auto LMS/KMS sync skipped on IDP %s: %s", rec.name, exc)

    def action_manager_approve(self):
        res = super().action_manager_approve()
        self.filtered(lambda r: r.state == 'active')._sync_active_lms_kms_lines()
        return res

    def action_ppdd_approve(self):
        res = super().action_ppdd_approve()
        self.filtered(lambda r: r.state == 'active')._sync_active_lms_kms_lines()
        return res

    def action_sync_lms_kms_progress(self):
        """Sync employee progress on Development Activities from linked LMS courses,
        KMS mentoring engagements, and KMS governed documents / digital library."""
        for rec in self:
            if not rec.employee_id:
                continue
            rec.line_ids._sync_line_from_lms_kms()
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('LMS/KMS Progress Synced'),
                    'message': _('Development activities have been synchronized with LMS course and KMS mentoring progress.'),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                },
            }
        return True


class HrCareerIdpLine(models.Model):
    _inherit = 'hr.career.idp.line'

    activity_type = fields.Selection(
        selection_add=[
            ('document_sop', 'Document Repository (SOPs & Policies)'),
            ('digital_library', 'Digital Library (E-Books & Research)'),
        ],
        ondelete={
            'document_sop': 'set default',
            'digital_library': 'set default',
        },
    )

    # Dynamic candidate domains filtered by selected competency & employee current level
    eligible_course_ids = fields.Many2many(
        'lms.course',
        compute='_compute_eligible_resources',
        string='Eligible LMS Courses',
    )
    eligible_mentoring_ids = fields.Many2many(
        'kms.mentoring.assignment',
        compute='_compute_eligible_resources',
        string='Eligible Mentoring Assignments',
    )
    eligible_document_ids = fields.Many2many(
        'kms.document',
        compute='_compute_eligible_resources',
        string='Eligible Documents / SOPs',
    )
    eligible_library_ids = fields.Many2many(
        'kms.digital.library',
        compute='_compute_eligible_resources',
        string='Eligible E-Books / Library Materials',
    )

    # Relational resource links surfaced inside Resource / Support
    lms_course_id = fields.Many2one(
        'lms.course',
        string='LMS Course',
        domain="[('id', 'in', eligible_course_ids)]",
        ondelete='set null',
    )
    mentoring_id = fields.Many2one(
        'kms.mentoring.assignment',
        string='Mentorship',
        domain="[('id', 'in', eligible_mentoring_ids)]",
        ondelete='set null',
    )
    kms_document_id = fields.Many2one(
        'kms.document',
        string='Document / SOP',
        domain="[('id', 'in', eligible_document_ids)]",
        ondelete='set null',
    )
    digital_library_id = fields.Many2one(
        'kms.digital.library',
        string='E-Book / Digital Library',
        domain="[('id', 'in', eligible_library_ids)]",
        ondelete='set null',
    )
    is_other_resource = fields.Boolean(
        string='Other Resource',
        default=False,
    )

    # Progress & sync metadata
    lms_kms_progress = fields.Float(
        string='LMS/KMS Progress (%)',
        default=0.0,
        readonly=True,
        help='Completion percentage pulled from the linked LMS/KMS module via Sync Progress (LMS/KMS): '
             'LMS Course = (completed chapters / total chapters) x 100; '
             'Mentoring = (done tasks / total tasks) x 100 (100% when closed); '
             'Document SOP / E-Book = 100% once viewed/downloaded in KMS, else 0%.',
    )
    lms_kms_sync_status = fields.Char(
        string='LMS/KMS Sync Status',
        readonly=True,
        help='Live status text fetched from the linked LMS enrollment, Mentoring engagement, or KMS read log.',
    )
    last_synced_at = fields.Datetime(
        string='Last Synced',
        readonly=True,
    )

    def _get_employee_competency_current_level(self, employee, competency):
        """Return employee's latest evaluated proficiency level (float) for the given competency."""
        if not employee or not competency or 'competency.assessment' not in self.env:
            return 0.0
        idp = self.idp_id or self.env['hr.career.idp']
        assessment = idp._get_latest_rated_assessment(employee)
        if not assessment or not assessment.line_ids:
            return 0.0
        matching = assessment.line_ids.filtered(lambda l: l.competency_id.id == competency.id)
        if not matching:
            return 0.0
        curr_score, _req_lvl, _is_gap, _gap_val, _exceeds = idp._extract_assessment_line_metrics(matching[0])
        return float(curr_score or 0.0)

    @staticmethod
    def _parse_target_level(val):
        try:
            return float(val) if val else 0.0
        except (TypeError, ValueError):
            return 0.0

    def _find_eligible_courses(self, employee, competency, curr_lvl):
        if not employee or not competency:
            return self.env['lms.course']
        domain = [
            ('competency_id', '=', competency.id),
            ('course_id.state', '=', 'published'),
            ('course_id.is_superseded', '=', False),
        ]
        if employee.company_id:
            domain += ['|', ('course_id.company_id', '=', False), ('course_id.company_id', '=', employee.company_id.id)]
        comp_lines = self.env['lms.course.competency.line'].sudo().search(domain)
        courses = self.env['lms.course']
        for cline in comp_lines:
            if self._parse_target_level(cline.target_level) > curr_lvl:
                courses |= cline.course_id
        if not courses:
            return courses
        # Respect LMS catalog visibility (enrolled, role learning path, or target audience)
        enrolled_cids = set(
            self.env['lms.enrollment'].sudo().search([('employee_id', '=', employee.id)]).mapped('course_id').ids
        )
        path_cids = courses._get_role_learning_path_course_ids(employee)
        return courses.filtered(
            lambda c: c.id in enrolled_cids or c.id in path_cids or c.is_employee_in_target_group(employee)
        )

    def _find_matching_mentorships(self, employee, competency):
        if not employee or not competency:
            return self.env['kms.mentoring.assignment']
        domain = [
            ('state', '!=', 'terminated'),
            '|', ('mentee_id', '=', employee.id), ('additional_mentee_ids', 'in', [employee.id]),
        ]
        if employee.company_id:
            domain += ['|', ('company_id', '=', False), ('company_id', '=', employee.company_id.id)]
        assignments = self.env['kms.mentoring.assignment'].sudo().search(domain, order='id desc')
        comp_name = (competency.name or '').strip().lower()
        comp_code = (getattr(competency, 'code', '') or '').strip().lower()
        matched = assignments.filtered(
            lambda m: (
                (m.competency_name and m.competency_name.strip().lower() == comp_name)
                or (m.target_competency_id and (m.target_competency_id.name or '').strip().lower() == comp_name)
                or (comp_code and m.target_competency_id and (m.target_competency_id.code or '').strip().lower() == comp_code)
            )
        )
        # Prioritize active/under_review/contract/completed engagements ahead of draft
        state_rank = {
            'active': 0,
            'under_review': 1,
            'contract': 2,
            'completed': 3,
            'draft': 4,
        }
        return matched.sorted(key=lambda m: (state_rank.get(m.state, 9), -m.id))

    def _find_eligible_documents(self, employee, competency, curr_lvl):
        if not employee or not competency:
            return self.env['kms.document']
        domain = [
            ('competency_id', '=', competency.id),
            ('document_id.state', '=', 'approved'),
            ('document_id.active', '=', True),
        ]
        if employee.company_id:
            domain += ['|', ('document_id.company_id', '=', False), ('document_id.company_id', '=', employee.company_id.id)]
        comp_lines = self.env['kms.document.competency.line'].sudo().search(domain)
        docs = self.env['kms.document']
        for dline in comp_lines:
            if self._parse_target_level(dline.target_level) > curr_lvl:
                docs |= dline.document_id
        if docs and employee.user_id:
            docs = docs.filtered(lambda d: d.sudo()._check_document_access(user=employee.user_id, check_download=False)[0])
        return docs

    def _find_eligible_libraries(self, employee, competency, curr_lvl):
        if not employee or not competency:
            return self.env['kms.digital.library']
        domain = [
            ('competency_id', '=', competency.id),
        ]
        if employee.company_id:
            domain += ['|', ('library_id.company_id', '=', False), ('library_id.company_id', '=', employee.company_id.id)]
        comp_lines = self.env['kms.digital.library.competency.line'].sudo().search(domain)
        libs = self.env['kms.digital.library']
        for lline in comp_lines:
            if self._parse_target_level(lline.target_level) > curr_lvl:
                libs |= lline.library_id
        if libs and employee.user_id:
            libs = libs.filtered(lambda lib: lib.sudo()._check_library_access(user=employee.user_id, check_download=False)[0])
        return libs

    @api.depends('competency_id', 'activity_type', 'idp_id.employee_id')
    def _compute_eligible_resources(self):
        for rec in self:
            emp = rec.idp_id.employee_id if rec.idp_id else False
            comp = rec.competency_id
            if not emp or not comp:
                rec.eligible_course_ids = [(6, 0, [])]
                rec.eligible_mentoring_ids = [(6, 0, [])]
                rec.eligible_document_ids = [(6, 0, [])]
                rec.eligible_library_ids = [(6, 0, [])]
                continue

            curr_lvl = rec._get_employee_competency_current_level(emp, comp)
            if rec.activity_type == 'training_program':
                rec.eligible_course_ids = [(6, 0, rec._find_eligible_courses(emp, comp, curr_lvl).ids)]
                rec.eligible_mentoring_ids = [(6, 0, [])]
                rec.eligible_document_ids = [(6, 0, [])]
                rec.eligible_library_ids = [(6, 0, [])]
            elif rec.activity_type == 'mentoring':
                rec.eligible_course_ids = [(6, 0, [])]
                rec.eligible_mentoring_ids = [(6, 0, rec._find_matching_mentorships(emp, comp).ids)]
                rec.eligible_document_ids = [(6, 0, [])]
                rec.eligible_library_ids = [(6, 0, [])]
            elif rec.activity_type == 'document_sop':
                rec.eligible_course_ids = [(6, 0, [])]
                rec.eligible_mentoring_ids = [(6, 0, [])]
                rec.eligible_document_ids = [(6, 0, rec._find_eligible_documents(emp, comp, curr_lvl).ids)]
                rec.eligible_library_ids = [(6, 0, [])]
            elif rec.activity_type == 'digital_library':
                rec.eligible_course_ids = [(6, 0, [])]
                rec.eligible_mentoring_ids = [(6, 0, [])]
                rec.eligible_document_ids = [(6, 0, [])]
                rec.eligible_library_ids = [(6, 0, rec._find_eligible_libraries(emp, comp, curr_lvl).ids)]
            else:
                rec.eligible_course_ids = [(6, 0, [])]
                rec.eligible_mentoring_ids = [(6, 0, [])]
                rec.eligible_document_ids = [(6, 0, [])]
                rec.eligible_library_ids = [(6, 0, [])]

    @api.onchange('competency_id', 'activity_type')
    def _onchange_competency_or_activity_type(self):
        for rec in self:
            emp = rec.idp_id.employee_id if rec.idp_id else False
            comp = rec.competency_id
            curr_lvl = rec._get_employee_competency_current_level(emp, comp) if (emp and comp) else 0.0

            if rec.activity_type != 'training_program':
                rec.lms_course_id = False
            if rec.activity_type != 'mentoring':
                rec.mentoring_id = False
            if rec.activity_type != 'document_sop':
                rec.kms_document_id = False
            if rec.activity_type != 'digital_library':
                rec.digital_library_id = False

            is_active_idp = bool(rec.idp_id and rec.idp_id.state not in ('draft', 'submitted', 'ppdd_review'))
            if rec.activity_type == 'training_program':
                if rec.is_other_resource:
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
                else:
                    eligible = rec._find_eligible_courses(emp, comp, curr_lvl) if (emp and comp) else self.env['lms.course']
                    if rec.lms_course_id and rec.lms_course_id not in eligible:
                        rec.lms_course_id = False
                        rec.resource_support = False
                        rec.lms_kms_progress = 0.0
                        rec.lms_kms_sync_status = False
                    elif not rec.lms_course_id:
                        rec.resource_support = False
                        rec.lms_kms_progress = 0.0
                        rec.lms_kms_sync_status = False
            elif rec.activity_type == 'mentoring':
                matched = rec._find_matching_mentorships(emp, comp) if (emp and comp) else self.env['kms.mentoring.assignment']
                if matched:
                    best = matched[0]
                    rec.mentoring_id = best.id
                    rec.resource_support = best.display_name
                    if not rec.name:
                        rec.name = _("Mentoring: %s") % best.display_name
                    if is_active_idp:
                        vals = rec._compute_mentoring_sync_vals(best)
                        rec.lms_kms_progress = vals['lms_kms_progress']
                        rec.lms_kms_sync_status = vals['lms_kms_sync_status']
                    else:
                        rec.lms_kms_progress = 0.0
                        rec.lms_kms_sync_status = False
                else:
                    rec.mentoring_id = False
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
            elif rec.activity_type == 'document_sop':
                eligible = rec._find_eligible_documents(emp, comp, curr_lvl) if (emp and comp) else self.env['kms.document']
                if rec.kms_document_id and rec.kms_document_id not in eligible:
                    rec.kms_document_id = False
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
                elif not rec.kms_document_id:
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
            elif rec.activity_type == 'digital_library':
                eligible = rec._find_eligible_libraries(emp, comp, curr_lvl) if (emp and comp) else self.env['kms.digital.library']
                if rec.digital_library_id and rec.digital_library_id not in eligible:
                    rec.digital_library_id = False
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
                elif not rec.digital_library_id:
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
            else:
                rec.lms_kms_progress = 0.0
                rec.lms_kms_sync_status = False

    @api.onchange('lms_course_id', 'mentoring_id', 'kms_document_id', 'digital_library_id')
    def _onchange_linked_lms_kms_resource(self):
        for rec in self:
            emp = rec.idp_id.employee_id if rec.idp_id else False
            is_active_idp = bool(rec.idp_id and rec.idp_id.state not in ('draft', 'submitted', 'ppdd_review'))
            if rec.activity_type == 'training_program':
                if rec.lms_course_id:
                    rec.resource_support = rec.lms_course_id.display_name
                    if not rec.name:
                        rec.name = _("Complete Course: %s") % rec.lms_course_id.name
                    if emp and is_active_idp:
                        vals = rec._compute_course_sync_vals(emp, rec.lms_course_id)
                        rec.lms_kms_progress = vals['lms_kms_progress']
                        rec.lms_kms_sync_status = vals['lms_kms_sync_status']
                    else:
                        rec.lms_kms_progress = 0.0
                        rec.lms_kms_sync_status = False
                else:
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
            elif rec.activity_type == 'mentoring':
                if rec.mentoring_id:
                    rec.resource_support = rec.mentoring_id.display_name
                    if not rec.name:
                        rec.name = _("Mentoring: %s") % rec.mentoring_id.display_name
                    if is_active_idp:
                        vals = rec._compute_mentoring_sync_vals(rec.mentoring_id)
                        rec.lms_kms_progress = vals['lms_kms_progress']
                        rec.lms_kms_sync_status = vals['lms_kms_sync_status']
                    else:
                        rec.lms_kms_progress = 0.0
                        rec.lms_kms_sync_status = False
                else:
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
            elif rec.activity_type == 'document_sop':
                if rec.kms_document_id:
                    rec.resource_support = rec.kms_document_id.display_name
                    if not rec.name:
                        rec.name = _("Review Document / SOP: %s") % rec.kms_document_id.name
                    if emp and is_active_idp:
                        vals = rec._compute_read_audit_sync_vals(emp, 'kms.document', rec.kms_document_id.id)
                        rec.lms_kms_progress = vals['lms_kms_progress']
                        rec.lms_kms_sync_status = vals['lms_kms_sync_status']
                    else:
                        rec.lms_kms_progress = 0.0
                        rec.lms_kms_sync_status = False
                else:
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False
            elif rec.activity_type == 'digital_library':
                if rec.digital_library_id:
                    rec.resource_support = rec.digital_library_id.display_name
                    if not rec.name:
                        rec.name = _("Study E-Book: %s") % rec.digital_library_id.title
                    if emp and is_active_idp:
                        vals = rec._compute_read_audit_sync_vals(emp, 'kms.digital.library', rec.digital_library_id.id)
                        rec.lms_kms_progress = vals['lms_kms_progress']
                        rec.lms_kms_sync_status = vals['lms_kms_sync_status']
                    else:
                        rec.lms_kms_progress = 0.0
                        rec.lms_kms_sync_status = False
                else:
                    rec.resource_support = False
                    rec.lms_kms_progress = 0.0
                    rec.lms_kms_sync_status = False

    def _resolve_resource_display_name_from_vals(self, vals, existing=None):
        atype = vals.get('activity_type', existing.activity_type if existing else False)
        if atype == 'training_program':
            cid = vals.get('lms_course_id', existing.lms_course_id.id if existing else False)
            if cid:
                return self.env['lms.course'].sudo().browse(cid).display_name
        elif atype == 'mentoring':
            mid = vals.get('mentoring_id', existing.mentoring_id.id if existing else False)
            if mid:
                return self.env['kms.mentoring.assignment'].sudo().browse(mid).display_name
        elif atype == 'document_sop':
            did = vals.get('kms_document_id', existing.kms_document_id.id if existing else False)
            if did:
                return self.env['kms.document'].sudo().browse(did).display_name
        elif atype == 'digital_library':
            lid = vals.get('digital_library_id', existing.digital_library_id.id if existing else False)
            if lid:
                return self.env['kms.digital.library'].sudo().browse(lid).display_name
        return None

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('activity_type') == 'mentoring' and vals.get('competency_id') and not vals.get('mentoring_id') and vals.get('idp_id'):
                idp = self.env['hr.career.idp'].sudo().browse(vals['idp_id'])
                comp = self.env['competency.competency'].sudo().browse(vals['competency_id'])
                if idp.employee_id and comp.exists():
                    matched = self._find_matching_mentorships(idp.employee_id, comp)
                    if matched:
                        vals['mentoring_id'] = matched[0].id
            res_name = self._resolve_resource_display_name_from_vals(vals)
            if res_name:
                vals['resource_support'] = res_name
        return super().create(vals_list)

    def write(self, vals):
        resource_keys = {'activity_type', 'lms_course_id', 'mentoring_id', 'kms_document_id', 'digital_library_id'}
        if resource_keys.intersection(vals):
            for rec in self:
                merged_vals = dict(vals)
                if 'activity_type' in merged_vals:
                    atype = merged_vals['activity_type']
                    if atype != 'training_program':
                        merged_vals.setdefault('lms_course_id', False)
                    if atype != 'mentoring':
                        merged_vals.setdefault('mentoring_id', False)
                    if atype != 'document_sop':
                        merged_vals.setdefault('kms_document_id', False)
                    if atype != 'digital_library':
                        merged_vals.setdefault('digital_library_id', False)
                res_name = self._resolve_resource_display_name_from_vals(merged_vals, existing=rec)
                if res_name:
                    merged_vals['resource_support'] = res_name
                super(HrCareerIdpLine, rec).write(merged_vals)
            return True
        return super().write(vals)

    def _compute_course_sync_vals(self, emp, course):
        enr = self.env['lms.enrollment'].sudo().search([
            ('employee_id', '=', emp.id),
            ('course_id', '=', course.id),
        ], order='id desc', limit=1)
        if not enr:
            return {
                'lms_kms_progress': 0.0,
                'lms_kms_sync_status': _('Not Enrolled'),
                'status': self.status,
                'completion_date': self.completion_date,
            }
        pct = round(enr.progress_percentage or 0.0, 2)
        total_lessons = len(course.sudo().lesson_ids)
        done_lessons = len(enr.completed_lesson_ids)
        state_label = dict(enr._fields['state'].selection).get(enr.state, enr.state)
        lesson_suffix = f" ({done_lessons}/{total_lessons})" if total_lessons else ""

        new_status = self.status
        comp_date = self.completion_date
        if enr.state == 'completed':
            pct = 100.0
            sync_text = _("Certified (100%)")
            new_status = 'completed'
            comp_date = enr.completion_date or comp_date or fields.Date.context_today(self)
        elif enr.state == 'pending_feedback':
            pct = 100.0
            sync_text = _("Pending Feedback (100%)")
            if new_status != 'completed':
                new_status = 'in_progress'
        elif enr.state == 'disqualified':
            sync_text = _("Disqualified (%.0f%%)") % pct
        elif total_lessons or pct > 0 or enr.state in ('in_progress', 'overdue'):
            sync_text = f"{pct:.0f}%{lesson_suffix}"
            if (enr.state in ('in_progress', 'overdue') or pct > 0) and new_status != 'completed':
                new_status = 'in_progress'
        else:
            sync_text = f"{state_label}"

        return {
            'lms_kms_progress': pct,
            'lms_kms_sync_status': sync_text,
            'status': new_status,
            'completion_date': comp_date,
        }

    def _compute_mentoring_sync_vals(self, assignment):
        assign = assignment.sudo()
        stage_short = {
            'draft': _('Draft'),
            'contract': _('Contract'),
            'active': _('Active'),
            'under_review': _('Review'),
            'completed': _('Completed'),
            'terminated': _('Terminated'),
        }.get(assign.state, assign.state)
        pct = round(assign.progress_percentage or 0.0, 2)

        new_status = self.status
        comp_date = self.completion_date
        if assign.state == 'completed':
            pct = 100.0
            sync_text = _("Completed (100%)")
            new_status = 'completed'
            comp_date = assign.actual_end_date or comp_date or fields.Date.context_today(self)
        elif assign.state == 'terminated':
            sync_text = _("Terminated")
        else:
            sync_text = f"{stage_short} ({pct:.0f}%)"
            if assign.state in ('contract', 'active', 'under_review') and new_status != 'completed':
                new_status = 'in_progress'

        return {
            'lms_kms_progress': pct,
            'lms_kms_sync_status': sync_text,
            'status': new_status,
            'completion_date': comp_date,
        }

    def _compute_read_audit_sync_vals(self, emp, res_model, res_id):
        audit_domain = [
            ('res_model', '=', res_model),
            ('res_id', '=', res_id),
            ('action', 'in', ('view', 'download', 'stream_video')),
        ]
        if emp.user_id:
            audit_domain += ['|', ('employee_id', '=', emp.id), ('user_id', '=', emp.user_id.id)]
        else:
            audit_domain.append(('employee_id', '=', emp.id))
        access_count = self.env['kms.lms.audit.log'].sudo().search_count(audit_domain)
        new_status = self.status
        if access_count > 0:
            if new_status == 'pending':
                new_status = 'in_progress'
            return {
                'lms_kms_progress': 100.0,
                'lms_kms_sync_status': _("Read (%dx)") % access_count,
                'status': new_status,
                'completion_date': self.completion_date,
            }
        return {
            'lms_kms_progress': 0.0,
            'lms_kms_sync_status': _("Unread"),
            'status': new_status,
            'completion_date': self.completion_date,
        }

    def _sync_line_from_lms_kms(self):
        now = fields.Datetime.now()
        for line in self:
            emp = line.idp_id.employee_id if line.idp_id else False
            if not emp:
                continue
            upd = None
            if line.activity_type == 'training_program':
                if line.is_other_resource:
                    upd = {
                        'lms_kms_progress': 0.0,
                        'lms_kms_sync_status': False,
                    }
                elif line.lms_course_id:
                    upd = line._compute_course_sync_vals(emp, line.lms_course_id)
                else:
                    upd = {
                        'lms_kms_progress': 0.0,
                        'lms_kms_sync_status': _('No Course'),
                    }
            elif line.activity_type == 'mentoring':
                ment = line.mentoring_id
                if not ment and line.competency_id:
                    matched = line._find_matching_mentorships(emp, line.competency_id)
                    if matched:
                        ment = matched[0]
                if ment:
                    upd = line._compute_mentoring_sync_vals(ment)
                    if not line.mentoring_id or line.mentoring_id.id != ment.id:
                        upd['mentoring_id'] = ment.id
                        upd['resource_support'] = ment.display_name
                else:
                    upd = {
                        'lms_kms_progress': 0.0,
                        'lms_kms_sync_status': _('No Mentoring'),
                    }
            elif line.activity_type == 'document_sop':
                if line.kms_document_id:
                    upd = line._compute_read_audit_sync_vals(emp, 'kms.document', line.kms_document_id.id)
                else:
                    upd = {
                        'lms_kms_progress': 0.0,
                        'lms_kms_sync_status': _('No Document'),
                    }
            elif line.activity_type == 'digital_library':
                if line.digital_library_id:
                    upd = line._compute_read_audit_sync_vals(emp, 'kms.digital.library', line.digital_library_id.id)
                else:
                    upd = {
                        'lms_kms_progress': 0.0,
                        'lms_kms_sync_status': _('No E-Book'),
                    }
            else:
                upd = {
                    'lms_kms_progress': 0.0,
                    'lms_kms_sync_status': False,
                }

            if upd is not None:
                upd['last_synced_at'] = now
                line.with_context(skip_timeline_required_check=True, skip_resource_required_check=True).sudo().write(upd)
