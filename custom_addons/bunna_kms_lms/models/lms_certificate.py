# -*- coding: utf-8 -*-
import base64
import datetime
import hashlib
from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.tools.misc import file_open


class LmsCertificateRecord(models.Model):
    """
    FR-LMS-015..FR-LMS-021: Certification Management
    Automatic generation, configurable branding & organization prefixes, validity monitoring,
    PDF archival to employee profile, revocation, and auto-recertification.
    """
    _name = 'lms.certificate.record'
    _description = 'Employee Course Certificate'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'issue_date desc'
    _rec_name = 'certificate_number'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    certificate_number = fields.Char(string='Certificate Serial #', copy=False, readonly=True, index=True, default=lambda self: _('New'))
    employee_id = fields.Many2one('hr.employee', string='Certified Employee', required=True, index=True)
    department_id = fields.Many2one('hr.department', string='Department / Unit', related='employee_id.department_id', store=True)
    course_id = fields.Many2one('lms.course', string='Course Completed', required=True, index=True)
    enrollment_id = fields.Many2one('lms.enrollment', string='Source Enrollment', ondelete='set null')
    template_id = fields.Many2one('lms.certificate.template', string='Certificate Template', related='course_id.certificate_template_id', store=True)

    issue_date = fields.Date(string='Issue Date', default=fields.Date.context_today, required=True)
    validity_months = fields.Integer(string='Validity Period (Months)', default=24, help='0 means lifetime certificate without expiration.')
    expiry_date = fields.Date(string='Expiration Date', compute='_compute_expiry_date', store=True)

    status = fields.Selection([
        ('valid', 'Valid / Active'),
        ('expiring_soon', 'Expiring Soon'),
        ('expired', 'Expired (Recertification Overdue)'),
        ('revoked', 'Revoked')
    ], string='Certification Status', default='valid', tracking=True)

    verification_hash = fields.Char(string='Cryptographic Verification Hash', readonly=True)

    @api.depends('issue_date', 'validity_months')
    def _compute_expiry_date(self):
        for rec in self:
            if rec.issue_date and rec.validity_months and rec.validity_months > 0:
                rec.expiry_date = rec.issue_date + datetime.timedelta(days=int(rec.validity_months * 30.4))
            else:
                rec.expiry_date = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('certificate_number', _('New')) == _('New'):
                comp = self.env['res.company'].sudo().browse(vals.get('company_id') or self.env.company.id)
                org_code = (comp.kms_org_short_code or 'ORG').strip().upper()
                seq = self.env['ir.sequence'].next_by_code('lms.cert.sequence') or 'CERT-0001'
                vals['certificate_number'] = f"{org_code}-{seq}" if not seq.startswith(org_code) else seq
        records = super().create(vals_list)
        for cert in records:
            org_code = (cert.company_id.kms_org_short_code or 'ORG').strip().upper()
            raw = f"{org_code}-CERT-{cert.certificate_number}-{cert.employee_id.id}-{cert.issue_date}"
            cert.verification_hash = hashlib.sha256(raw.encode()).hexdigest()[:16].upper()

            cert.employee_id.message_post(
                body=_("Certification Issued: Employee has officially been certified in '%s'. Certificate #: %s.") % (
                    cert.course_id.name, cert.certificate_number
                )
            )
            self.env['kms.lms.audit.log'].log_event(
                action='cert_issued',
                subsystem='lms_cert',
                res_model='lms.certificate.record',
                res_id=cert.id,
                document_name=cert.certificate_number,
                company_id=cert.company_id.id,
                details=f"Certificate issued to {cert.employee_id.name} for course {cert.course_id.name}."
            )
        return records

    @api.model
    def _generate_certificate_for_employee(self, employee_id, course_id, enrollment_id=False):
        """Called automatically upon passing post-training assessment or assessment-free course."""
        enr = self.env['lms.enrollment'].sudo().browse(enrollment_id) if enrollment_id else False
        existing = self.search([
            ('employee_id', '=', employee_id),
            ('course_id', '=', course_id),
            ('status', 'in', ('valid', 'expiring_soon'))
        ], limit=1)
        if existing:
            if enr and enr.enrollment_purpose == 'recertification' and existing.enrollment_id.id != enr.id and existing.status == 'expiring_soon':
                existing.with_context(lms_cert_workflow=True).write({'status': 'expired'})
            else:
                return existing

        course = self.env['lms.course'].sudo().browse(course_id)
        company = course.company_id or self.env.company
        if course.certificate_validity_months >= 0:
            validity = course.certificate_validity_months
        elif course.certificate_template_id and course.certificate_template_id.validity_months >= 0:
            validity = course.certificate_template_id.validity_months
        else:
            validity = company.lms_certificate_validity_months if company.lms_certificate_validity_months is not None else 24

        return self.create({
            'company_id': company.id,
            'employee_id': employee_id,
            'course_id': course_id,
            'enrollment_id': enrollment_id,
            'issue_date': fields.Date.context_today(self),
            'validity_months': validity,
            'status': 'valid',
        })

    def _get_certificate_render_data(self):
        """Resolve configurable certificate content, Employee Master signatures, and central stamp using sudo."""
        self.ensure_one()
        cert = self.sudo()
        company = (cert.company_id or self.env.company).sudo()
        tpl = cert.template_id.sudo()
        if not tpl:
            tpl = self.env['lms.certificate.template'].sudo().search(
                [('company_id', 'in', [company.id, False]), ('active', '=', True)],
                order='sequence, id',
                limit=1,
            )

        raw_title = (tpl.certificate_title if tpl and tpl.certificate_title else 'Certificate of Completion').strip()
        subheading = (tpl.certificate_subheading or '').strip() if tpl else ''
        if subheading:
            full_title = f"{raw_title} {subheading}".strip()
            heading_line_1 = raw_title
            heading_line_2 = subheading
        elif raw_title.isupper():
            full_title = raw_title.title().replace(' Of ', ' of ').replace(' And ', ' and ')
            heading_line_1 = full_title
            heading_line_2 = ''
        else:
            full_title = raw_title
            heading_line_1 = raw_title
            heading_line_2 = ''

        issue_date_str = cert.issue_date.strftime('%B %d, %Y').replace(' 0', ' ') if cert.issue_date else ''
        course = cert.course_id.sudo()
        dept_name = course.target_department_ids[:1].name if course and hasattr(course, 'target_department_ids') and course.target_department_ids else ''
        base_org = company.name or 'Bunna Bank S.C'
        offered_by = (
            (tpl.offered_by if tpl and tpl.offered_by else '')
            or (f"{base_org} {dept_name}".strip() if dept_name else base_org)
        )
        course_title = (course.name or '').strip()
        course_line = course_title if course_title.lower().endswith('course') else f"{course_title} course"
        fmt_ctx = {
            'offered_by': offered_by,
            'issue_date': issue_date_str,
            'course_name': course_title,
            'employee_name': cert.employee_id.name or '',
        }
        offer_template = (tpl.offer_line_template or '').strip() if tpl else 'offered by {offered_by} on {issue_date}.'
        default_offer_tpls = {
            'offered by {offered_by} on {issue_date}',
            'offered by {offered_by} on {issue_date}.',
        }
        if not offer_template or offer_template in default_offer_tpls:
            offered_line = f"offered by {offered_by}" if offered_by else ''
            date_line = f"on {issue_date_str}." if issue_date_str else ''
            offer_line = f"{offered_line} {date_line}".strip()
        else:
            try:
                offer_line = offer_template.format(**fmt_ctx)
            except Exception:
                offer_line = f"offered by {offered_by} on {issue_date_str}." if issue_date_str else f"offered by {offered_by}"
            offered_line = offer_line
            date_line = ''

        raw_body = (tpl.body_text or '').strip() if tpl else ''
        legacy_boilerplate = (
            'This certificate is awarded in recognition of the commitment, time, '
            'and effort demonstrated throughout the duration of the course.'
        )
        if raw_body == legacy_boilerplate:
            raw_body = ''
        try:
            body_text = raw_body.format(**fmt_ctx) if raw_body else ''
        except Exception:
            body_text = raw_body

        def _resolve_signatory(emp, fallback_name, fallback_title, fallback_sig):
            if emp and emp.exists():
                emp_s = emp.sudo()
                emp_sig = emp_s.digital_signature if 'digital_signature' in emp_s._fields else False
                return {
                    'name': emp_s.name or fallback_name or '',
                    'title': (emp_s.job_id.name if emp_s.job_id else emp_s.job_title) or fallback_title or '',
                    'signature': emp_sig or fallback_sig,
                }
            return {
                'name': fallback_name or '',
                'title': fallback_title or '',
                'signature': fallback_sig,
            }

        sig1 = _resolve_signatory(
            tpl.signatory_1_employee_id if tpl else False,
            tpl.signatory_1_name if tpl else 'WOLDEMEDHIN KIDANE',
            tpl.signatory_1_title if tpl else 'DIRECTOR, PEOPLE PERFORMANCE & DEVELOPMENT DIRECTORATE',
            tpl.signatory_1_signature if tpl else False,
        )
        sig2 = _resolve_signatory(
            tpl.signatory_2_employee_id if tpl else False,
            tpl.signatory_2_name if tpl else 'AYALEW WALELEGN',
            tpl.signatory_2_title if tpl else 'TEAM LEADER–LEARNING AND DEVELOPMENT',
            tpl.signatory_2_signature if tpl else False,
        )

        custom_header_logo = tpl.header_logo if tpl and tpl.header_logo else False
        emblem_logo = False
        try:
            with file_open('bunna_kms_lms/static/src/img/bunna_logo_emblem.png', 'rb') as f:
                emblem_logo = base64.b64encode(f.read())
        except Exception:
            emblem_logo = False
        default_logo = custom_header_logo
        if not default_logo:
            try:
                with file_open('bunna_kms_lms/static/src/img/bunna_bank_official_logo.png', 'rb') as f:
                    default_logo = base64.b64encode(f.read())
            except Exception:
                default_logo = company.logo or False

        p_col = tpl.primary_color if tpl and tpl.primary_color and tpl.primary_color != '#541718' else '#6A0E14'
        s_col = tpl.secondary_color if tpl and tpl.secondary_color and tpl.secondary_color != '#C59B27' else '#C79C46'

        raw_subtitle = (tpl.subtitle if tpl and tpl.subtitle else 'THIS CERTIFICATE IS PROUDLY PRESENTED TO').strip()
        if raw_subtitle.lower() in ('this is to certify that', 'this is officially presented to'):
            raw_subtitle = 'THIS CERTIFICATE IS PROUDLY PRESENTED TO'

        raw_comp_phrase = (tpl.completion_phrase if tpl and tpl.completion_phrase else 'In recognition of the successful completion of').strip()
        if raw_comp_phrase.lower() == 'has successfully completed the online course':
            raw_comp_phrase = 'In recognition of the successful completion of'

        return {
            'primary_color': p_col,
            'secondary_color': s_col,
            'full_title': full_title,
            'heading_line_1': heading_line_1,
            'heading_line_2': heading_line_2,
            'subtitle': raw_subtitle,
            'completion_phrase': raw_comp_phrase,
            'course_line': course_line,
            'offered_line': offered_line,
            'date_line': date_line,
            'offer_line': offer_line,
            'body_text': body_text,
            'issue_date_str': issue_date_str,
            'custom_header_logo': custom_header_logo,
            'emblem_logo': emblem_logo,
            'header_logo': default_logo,
            'stamp': company.lms_certificate_stamp or False,
            'sig1': sig1,
            'sig2': sig2,
        }

    @api.model
    def get_barlow_font_faces(self):
        """Return base64-embedded Barlow @font-face CSS rules for offline wkhtmltopdf certificate rendering."""
        try:
            from odoo.addons.hr_employee_custom.models.report_font_utils import get_barlow_font_faces_css
            return get_barlow_font_faces_css()
        except Exception:
            return ''

    def action_print_certificate(self):
        """Generate branded QWeb PDF certificate using the linked template."""
        self.ensure_one()
        return self.env.ref('bunna_kms_lms.action_report_lms_certificate').report_action(self)

    def write(self, vals):
        if not self.env.su and not self.env.context.get('lms_cert_workflow'):
            edited = set(vals.keys()) - {'message_follower_ids', 'activity_ids'}
            if edited:
                raise UserError(_("Issued certificates are immutable and cannot be modified directly. Use 'Revoke Certificate' if needed."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise UserError(_("Issued training certificates cannot be deleted for audit compliance."))
        return super().unlink()

    def action_course_recertification(self):
        """Launch Course Recertification on the certificate's course itself after expiry."""
        self.ensure_one()
        if self.status == 'revoked':
            raise UserError(_("Revoked certificates cannot be recertified directly."))
        if not self.course_id.recertification_enabled:
            raise UserError(_("Recertification is not enabled on '%s'.") % self.course_id.name)
        today = fields.Date.context_today(self)
        is_expired = self.status == 'expired' or (self.expiry_date and self.expiry_date < today)
        if not is_expired:
            raise UserError(_(
                "Course Recertification is only available after the certificate/course expires (Expiry Date: %s). "
                "Use 'Course Refresher' if you want to take a refresher before expiry."
            ) % (self.expiry_date or _('Lifetime')))
        if self.status != 'expired':
            self.with_context(lms_cert_workflow=True).write({'status': 'expired'})
        enr = self.course_id._create_or_get_followup_enrollment(
            self.employee_id,
            purpose='recertification',
            source_certificate=self,
            enroll_source='catalog',
        )
        return enr.action_open_player_ui()

    def action_course_refresher(self):
        """Launch Course Refresher: either the course itself or another assigned refresher course."""
        self.ensure_one()
        if self.status == 'revoked':
            raise UserError(_("Revoked certificates cannot launch a refresher."))
        target = self.course_id._get_refresher_target_course()
        if not target:
            raise UserError(_(
                "Please select an Assigned Refresher Course for '%s', or switch Course Refresher Option to 'The Course Itself'."
            ) % self.course_id.name)
        enr = target._create_or_get_followup_enrollment(
            self.employee_id,
            purpose='refresher',
            source_certificate=self,
            enroll_source='catalog',
        )
        return enr.action_open_player_ui()

    def action_revoke_certificate(self):
        for rec in self:
            rec.with_context(lms_cert_workflow=True).write({'status': 'revoked'})
            rec.message_post(body=_("Certificate '%s' has been REVOKED by %s.") % (rec.certificate_number, self.env.user.name))
            self.env['kms.lms.audit.log'].log_event(
                action='cert_revoked',
                subsystem='lms_cert',
                res_model='lms.certificate.record',
                res_id=rec.id,
                document_name=rec.certificate_number,
                company_id=rec.company_id.id,
                details=f"Certificate revoked by {self.env.user.name}."
            )

    @api.model
    def _cron_check_certificate_expiry(self):
        """Scheduled job: update expiring/expired certificates and auto-trigger recertification after expiry."""
        today = fields.Date.context_today(self)
        active_certs = self.search([('status', 'in', ('valid', 'expiring_soon')), ('expiry_date', '!=', False)])
        for cert in active_certs:
            company = cert.company_id or self.env.company
            lead_days = company.lms_cert_expiry_alert_days or 30
            if cert.expiry_date < today:
                cert.with_context(lms_cert_workflow=True).write({'status': 'expired'})
                self._maybe_trigger_recertification(cert, company, today)
            elif (cert.expiry_date - today).days <= lead_days and cert.status != 'expiring_soon':
                cert.with_context(lms_cert_workflow=True).write({'status': 'expiring_soon'})
                cert.employee_id.message_post(
                    body=_("Certificate '%s' for course '%s' expires on %s. Recertification in the course will be required after expiry.") % (
                        cert.certificate_number, cert.course_id.name, cert.expiry_date
                    )
                )

    @api.model
    def _maybe_trigger_recertification(self, cert, company, today):
        """Course Recertification always re-enrolls the employee into the course itself with empty progress and notifies them."""
        course = cert.course_id
        if not course or not course.recertification_enabled or course.state != 'published' or course.is_superseded:
            return
        emp = cert.employee_id
        due_date = today + datetime.timedelta(days=course.deadline_days or 30)

        # Reset any video watch progress for this course so progress starts completely empty
        course_video_ids = course.lesson_ids.mapped('video_asset_id').ids
        if course_video_ids and emp.user_id:
            self.env['lms.video.watch.progress'].sudo().search([
                ('video_asset_id', 'in', course_video_ids),
                ('user_id', '=', emp.user_id.id),
            ]).write({'last_seconds': 0.0, 'max_watched_seconds': 0.0})

        Enrollment = self.env['lms.enrollment'].sudo()
        existing_open = Enrollment.search([
            ('course_id', '=', course.id),
            ('employee_id', '=', emp.id),
            ('state', 'in', ('enrolled', 'in_progress', 'pending_feedback', 'overdue')),
        ], order='id desc', limit=1)
        if existing_open:
            if existing_open.enrollment_purpose == 'recertification' and existing_open.source_certificate_id.id == cert.id:
                return
            existing_open.attempt_ids.sudo().write({'reset_archived': True})
            existing_open.write({
                'state': 'enrolled',
                'enrollment_date': today,
                'deadline_date': due_date,
                'progress_percentage': 0.0,
                'completed_lesson_ids': [(5, 0, 0)],
                'current_lesson_id': False,
                'last_video_seconds': 0,
                'max_watched_seconds': 0,
                'total_watch_seconds': 0,
                'pre_assessment_passed': False,
                'pre_assessment_score': 0.0,
                'post_assessment_passed': False,
                'post_assessment_score': 0.0,
                'feedback_submitted': False,
                'completion_date': False,
                'enrollment_purpose': 'recertification',
                'source_certificate_id': cert.id,
            })
            enr = existing_open
        else:
            enr = Enrollment.create({
                'course_id': course.id,
                'employee_id': emp.id,
                'enrollment_date': today,
                'deadline_date': due_date,
                'state': 'enrolled',
                'enrollment_purpose': 'recertification',
                'source_certificate_id': cert.id,
            })

        msg = _(
            "Course Expired & Re-Enrolled: Your certification '%s' for '%s' expired on %s. "
            "You have been re-enrolled with fresh progress so you can retake the course and earn a new certificate (Due Date: %s)."
        ) % (cert.certificate_number, course.name, cert.expiry_date or today, due_date)
        if emp.user_id and emp.user_id.active:
            self.env['kms.lms.audit.log'].notify_users(
                enr,
                [emp.user_id],
                subject=_("Course Expired — Recertification Enrolled: %s") % course.name,
                message_text=msg,
                toast_type='warning',
            )
        emp.sudo().message_post(body=msg)


class HrEmployeeLmsCertificates(models.Model):
    """FR-LMS-021: Link earned LMS certificates directly onto the HR Employee profile."""
    _inherit = 'hr.employee'

    lms_certificate_ids = fields.One2many('lms.certificate.record', 'employee_id', string='LMS Certifications')
    lms_certificate_count = fields.Integer(string='Certifications', compute='_compute_lms_certificate_count')

    def _compute_lms_certificate_count(self):
        for emp in self:
            emp.lms_certificate_count = len(emp.lms_certificate_ids)

    def action_view_lms_certificates(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Employee Certifications'),
            'res_model': 'lms.certificate.record',
            'view_mode': 'list,form',
            'domain': [('employee_id', '=', self.id)],
            'context': {'default_employee_id': self.id},
        }
