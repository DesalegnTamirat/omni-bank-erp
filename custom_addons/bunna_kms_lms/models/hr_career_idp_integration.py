# -*- coding: utf-8 -*-
import logging
from urllib.parse import quote
from markupsafe import Markup, escape
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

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

    @api.depends('line_ids.activity_type', 'line_ids.is_other_resource', 'line_ids.award_id', 'line_ids.lms_certificate_id')
    def _compute_has_award_proof(self):
        for rec in self:
            rec.has_award_proof = any(
                l.award_id or l.lms_certificate_id or (l.activity_type == 'training_program' and l.is_other_resource)
                for l in rec.line_ids
            )

    def action_submit_proof_to_manager(self):
        """Employee notifies their manager that HR Award or Earned LMS Certificate proof has been linked."""
        for rec in self:
            if rec.state != 'active':
                raise ValidationError(_("Proof can only be submitted while the Development Plan is Active / In Progress."))
            other_lines = rec.line_ids.filtered(
                lambda l: l.activity_type == 'training_program' and l.is_other_resource
            )
            for line in other_lines:
                line._check_other_training_proof()

            award_lines = rec.line_ids.filtered(lambda l: l.award_id or l.lms_certificate_id)
            if not other_lines and not award_lines:
                raise ValidationError(_(
                    "Please select at least one Award / Certificate or LMS Certification before submitting proof to your manager."
                ))
            for line in award_lines:
                line_label = line.name or line.resource_support or _('Activity')
                if line.lms_certificate_id:
                    if line.sudo().lms_certificate_id.status not in ('valid', 'expiring_soon'):
                        raise ValidationError(_(
                            "The selected LMS Certificate '%(cert)s' for '%(activity)s' is not valid / active."
                        ) % {'cert': line.sudo().lms_certificate_id.certificate_number, 'activity': line_label})
                elif line.award_id and not line._get_award_certificate_info(line.award_id)[0]:
                    raise ValidationError(_(
                        "The selected Award / Certificate '%(award)s' for '%(activity)s' has no attached certificate file yet."
                    ) % {'award': line.award_id.display_name, 'activity': line_label})

            rec.sudo().write({'proof_submitted': True})
            mgr_users = rec._get_career_manager_users()
            if mgr_users:
                rec._notify_idp_event(
                    title=_('IDP Certificate Submitted for Review'),
                    notify_users=mgr_users,
                    greeting_name=None,
                    intro=Markup(
                        _('%(emp)s has linked completion certificate(s) on IDP (<b>%(idp)s</b>). '
                          'Please review the certificate(s) and mark as Completed when verified.')
                    ) % {'emp': escape(rec.employee_id.name or ''), 'idp': escape(rec.name or '')},
                    toast_title=_('Proof Submitted'),
                    toast_message=_('Certificate proof submitted to manager for IDP %s.') % rec.name,
                    toast_type='success',
                )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Submitted to Manager'),
                    'message': _('Your linked certificate(s) have been submitted for manager verification.'),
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
            ('document_sop', 'Document Repository'),
            ('digital_library', 'Digital Library'),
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
        compute_sudo=True,
        string='Eligible LMS Courses',
    )
    eligible_mentoring_ids = fields.Many2many(
        'kms.mentoring.assignment',
        compute='_compute_eligible_resources',
        compute_sudo=True,
        string='Eligible Mentoring Assignments',
    )
    eligible_document_ids = fields.Many2many(
        'kms.document',
        compute='_compute_eligible_resources',
        compute_sudo=True,
        string='Eligible Documents / SOPs',
    )
    eligible_library_ids = fields.Many2many(
        'kms.digital.library',
        compute='_compute_eligible_resources',
        compute_sudo=True,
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

    # Earned LMS Certificate proof linked alongside hr.awards in one dropdown
    lms_certificate_id = fields.Many2one(
        'lms.certificate.record',
        string='Earned LMS Certificate',
        domain="[('employee_id', '=', idp_employee_id), ('status', 'in', ('valid', 'expiring_soon'))]",
        ondelete='set null',
        help='Valid LMS certificate earned by the employee under Earned LMS Certifications.',
    )
    proof_display_label = fields.Char(
        string='Selected Award / Certificate',
        compute='_compute_proof_metadata',
        compute_sudo=True,
    )
    proof_filename_or_label = fields.Char(
        string='Proof Filename',
        compute='_compute_proof_metadata',
        compute_sudo=True,
    )
    proof_preview_url = fields.Char(
        string='Certificate Preview URL',
        compute='_compute_proof_metadata',
        compute_sudo=True,
    )

    @api.depends(
        'award_id',
        'lms_certificate_id', 'lms_certificate_id.certificate_number',
        'lms_certificate_id.course_id', 'lms_certificate_id.issue_date',
    )
    def _compute_proof_metadata(self):
        for rec in self:
            rec_sudo = rec.sudo()
            if rec_sudo.lms_certificate_id:
                cert = rec_sudo.lms_certificate_id
                course_name = cert.course_id.name or ''
                label = f"{cert.certificate_number} — {course_name}" if course_name else (cert.certificate_number or '')
                if cert.issue_date:
                    label = f"{label} ({cert.issue_date})"
                rec.proof_display_label = label
                rec.proof_filename_or_label = f"Certificate_{cert.certificate_number}.pdf"
                rec.proof_preview_url = f"/kms_lms/idp/certificate/preview/{rec.id}#toolbar=0" if isinstance(rec.id, int) else False
            elif rec_sudo.award_id:
                award = rec_sudo.award_id
                rec.proof_display_label = award.display_name or False
                has_doc, doc_field, fn = rec._get_award_certificate_info(award)
                rec.proof_filename_or_label = fn
                rec.proof_preview_url = (
                    f"/web/content/hr.awards/{award.id}/{doc_field}?filename={quote(fn)}&download=false#toolbar=0"
                    if has_doc else False
                )
            else:
                rec.proof_display_label = False
                rec.proof_filename_or_label = False
                rec.proof_preview_url = False

    @api.model
    def get_eligible_awards_and_certs(self, employee_id, search_term=''):
        """Return both HR Awards (with attachment) and valid Earned LMS Certificates for the selector dropdown."""
        if not employee_id:
            return {'awards': [], 'certs': []}
        emp = self.env['hr.employee'].sudo().browse(int(employee_id))
        if not emp.exists():
            return {'awards': [], 'certs': []}

        user = self.env.user
        is_privileged = (
            self.env.su
            or self.env.is_superuser()
            or user._is_admin()
            or user.id in (1, 2)
            or user.has_group('hr.group_hr_manager')
            or user.has_group('hr_employee_custom.group_career_path_admin')
            or user.has_group('hr_employee_custom.group_career_path_officer')
        )
        current_emp = user.employee_id
        is_self = bool(emp.user_id == user or (current_emp and emp.id == current_emp.id))
        is_mgr = bool(
            (emp.parent_id and emp.parent_id.user_id == user)
            or (emp.coach_id and emp.coach_id.user_id == user)
        )
        if not (is_privileged or is_self or is_mgr):
            raise AccessError(_("You are not allowed to view awards and certifications for this employee."))

        term = (search_term or '').strip()

        AwardModel = self.env['hr.awards'].sudo()
        award_domain = [
            '|', ('employee_id', '=', emp.id), ('employee_name', '=', emp.id),
        ]
        if 'certificate_attachment_id' in AwardModel._fields:
            award_domain = [('certificate_attachment_id', '!=', False)] + award_domain
        elif 'attachment' in AwardModel._fields:
            award_domain = [('attachment', '!=', False)] + award_domain
        if term:
            award_domain += [
                '|', '|', '|',
                ('award_name.award_name', 'ilike', term),
                ('institution_name', 'ilike', term),
                ('ref_num', 'ilike', term),
                ('award_type', 'ilike', term),
            ]
        awards = AwardModel.search(award_domain, order='date_awarded desc, id desc', limit=20)

        cert_domain = [
            ('employee_id', '=', emp.id),
            ('status', 'in', ('valid', 'expiring_soon')),
        ]
        if term:
            cert_domain += [
                '|',
                ('certificate_number', 'ilike', term),
                ('course_id.name', 'ilike', term),
            ]
        certs = self.env['lms.certificate.record'].sudo().search(cert_domain, order='issue_date desc, id desc', limit=20)

        return {
            'awards': [{'id': a.id, 'label': a.display_name} for a in awards],
            'certs': [
                {
                    'id': c.id,
                    'label': (
                        f"{c.certificate_number} — {c.course_id.name} ({c.issue_date})"
                        if c.issue_date else f"{c.certificate_number} — {c.course_id.name}"
                    ),
                }
                for c in certs
            ],
        }

    def _check_other_training_proof(self):
        self.ensure_one()
        line_label = self.name or self.resource_support or _('Other Training')
        if self.lms_certificate_id:
            if self.sudo().lms_certificate_id.status not in ('valid', 'expiring_soon'):
                raise ValidationError(_(
                    "The selected LMS Certificate '%(cert)s' for '%(activity)s' is no longer valid / active."
                ) % {'cert': self.sudo().lms_certificate_id.certificate_number, 'activity': line_label})
            return
        if not self.award_id:
            raise ValidationError(_(
                "Activity '%s' is marked as Other. Please wait for the employee to select the matching Award / Certificate or LMS Certification before marking as Completed."
            ) % line_label)
        if not self._get_award_certificate_info(self.award_id)[0]:
            raise ValidationError(_(
                "The selected Award / Certificate '%(award)s' for '%(activity)s' does not have an attached certificate file yet."
            ) % {'award': self.award_id.display_name, 'activity': line_label})

    @api.model
    def _get_award_certificate_info(self, award):
        """Return (has_doc, doc_field, filename) for an hr.awards record across schema variants."""
        if not award:
            return False, 'certificate_document', 'Certificate.pdf'
        award_s = award.sudo()
        if 'certificate_document' in award_s._fields:
            doc = award_s.certificate_document
            fn = getattr(award_s, 'certificate_filename', False) or 'Certificate.pdf'
            return bool(doc), 'certificate_document', fn
        if 'attachment' in award_s._fields:
            doc = award_s.attachment
            fn = getattr(award_s, 'attachment_filename', False) or 'Certificate.pdf'
            return bool(doc), 'attachment', fn
        return False, 'certificate_document', 'Certificate.pdf'

    def action_preview_certificate(self):
        self.ensure_one()
        if self.lms_certificate_id:
            cert = self.sudo().lms_certificate_id
            if cert.status == 'revoked':
                raise UserError(_("This LMS certificate has been revoked and cannot be previewed."))
            return {
                'type': 'ir.actions.act_url',
                'url': f'/kms_lms/idp/certificate/preview/{self.id}#toolbar=0',
                'target': 'new',
            }
        return super().action_preview_certificate()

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
            if rec.is_other_resource and rec.activity_type in ('training_program', 'mentoring', 'document_sop', 'digital_library'):
                rec.lms_course_id = False
                rec.mentoring_id = False
                rec.kms_document_id = False
                rec.digital_library_id = False
                rec.lms_kms_progress = 0.0
                rec.lms_kms_sync_status = False
            elif rec.activity_type == 'training_program':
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
            if vals.get('lms_certificate_id'):
                vals['award_id'] = False
            elif vals.get('award_id'):
                vals['lms_certificate_id'] = False
            if (
                not vals.get('is_other_resource')
                and vals.get('activity_type') == 'mentoring'
                and vals.get('competency_id')
                and not vals.get('mentoring_id')
                and vals.get('idp_id')
            ):
                idp = self.env['hr.career.idp'].sudo().browse(vals['idp_id'])
                comp = self.env['competency.competency'].sudo().browse(vals['competency_id'])
                if idp.employee_id and comp.exists():
                    matched = self._find_matching_mentorships(idp.employee_id, comp)
                    if matched:
                        vals['mentoring_id'] = matched[0].id
            if not vals.get('is_other_resource'):
                res_name = self._resolve_resource_display_name_from_vals(vals)
                if res_name:
                    vals['resource_support'] = res_name
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals)
        is_admin = (
            self.env.su
            or self.env.is_superuser()
            or self.env.user._is_admin()
            or self.env.user.id in (1, 2)
            or self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('hr_employee_custom.group_career_path_admin')
        )
        if 'lms_certificate_id' in vals and not is_admin and not self.env.context.get('force_write'):
            for rec in self:
                idp = rec.idp_id
                if not idp:
                    continue
                if idp.state != 'active':
                    raise ValidationError(_("LMS Certificate can only be linked while the IDP is Active / In Progress."))
                if not idp.is_owner:
                    raise ValidationError(_("Only the employee can select and submit the LMS Certificate for verification."))
                if idp.proof_submitted:
                    raise ValidationError(_("Proof has already been submitted to your manager and can no longer be edited."))
        if vals.get('lms_certificate_id'):
            vals['award_id'] = False
        elif vals.get('award_id'):
            vals['lms_certificate_id'] = False

        prev_certs = {rec.id: rec.lms_certificate_id.id for rec in self} if 'lms_certificate_id' in vals else {}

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
                is_other = merged_vals.get('is_other_resource', rec.is_other_resource)
                if not is_other:
                    res_name = self._resolve_resource_display_name_from_vals(merged_vals, existing=rec)
                    if res_name:
                        merged_vals['resource_support'] = res_name
                super(HrCareerIdpLine, rec).write(merged_vals)
            res = True
        else:
            res = super().write(vals)

        if prev_certs:
            changed_idps = (
                self.filtered(lambda r: r.lms_certificate_id.id != prev_certs.get(r.id))
                .mapped('idp_id')
                .filtered('proof_submitted')
            )
            if changed_idps:
                changed_idps.sudo().write({'proof_submitted': False})
        return res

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
            if line.is_other_resource:
                upd = {
                    'lms_kms_progress': 0.0,
                    'lms_kms_sync_status': False,
                }
            elif line.activity_type == 'training_program':
                if line.lms_course_id:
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
