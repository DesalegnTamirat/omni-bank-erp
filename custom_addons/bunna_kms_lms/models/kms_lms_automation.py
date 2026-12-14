# -*- coding: utf-8 -*-
import datetime
import logging
from odoo import models, fields, api, _

_logger = logging.getLogger(__name__)


class KmsLmsNotificationRule(models.Model):
    """
    FR-LMS-028: Configurable Automation & Notification Rules Engine.
    Allows HR / KM / L&D Administrators to customize triggers, lead days,
    escalation targets, and email message templates per organization.
    """
    _name = 'kms.lms.notification.rule'
    _description = 'KMS & LMS Configurable Notification Rule'
    _order = 'sequence, name'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Rule Name', required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    event_type = fields.Selection([
        ('course_assignment', 'New Course Assignment Notification'),
        ('pending_pre_assessment', 'Pending Pre-Assessment Reminder'),
        ('deadline_reminder', 'Course Deadline Approaching Reminder'),
        ('overdue_escalation', 'Overdue Mandatory Training Escalation'),
        ('outstanding_feedback', 'Outstanding Mandatory Course Reaction / Feedback'),
        ('assessment_disqualification', 'Assessment Integrity Disqualification Alert'),
        ('mentoring_reminder', 'Monthly Mentoring Session SLA Reminder'),
        ('doc_review_due', 'Governed Document Periodic Review Due'),
        ('cert_expiry', 'Certification Expiring / Expired Alert'),
        ('exam_exhausted', 'Assessment Attempts Exhausted Escalation'),
        ('recognition_award', 'Monthly Recognition Award Broadcast'),
    ], string='Trigger Event', required=True)

    lead_days = fields.Integer(string='Trigger Lead / Threshold Days', default=7, help='Days before due/expiry date or days after overdue threshold.')
    notify_employee = fields.Boolean(string='Notify Employee / Content Owner', default=True)
    notify_supervisor = fields.Boolean(string='Notify Direct Supervisor / Reviewer', default=True)
    notify_admin = fields.Boolean(string='Notify Governance / L&D Managers', default=False)

    message_subject = fields.Char(string='Notification Subject Template', required=True)
    message_body = fields.Text(
        string='Notification Body Template',
        required=True,
        help='Placeholders: {employee}, {record}, {due_date}, {company}'
    )


class LmsEnrollmentAutomation(models.Model):
    _inherit = 'lms.enrollment'

    reminder_sent = fields.Boolean(string='Deadline Reminder Sent', default=False, copy=False)
    overdue_escalated = fields.Boolean(string='Overdue Escalated to Supervisor', default=False, copy=False)


class KmsDocumentAutomation(models.Model):
    _inherit = 'kms.document'

    review_alert_sent = fields.Boolean(string='Review Alert Sent', default=False, copy=False)


class KmsLmsAutomationRunner(models.AbstractModel):
    """
    Scheduled Engine processing deadline reminders, overdue escalations,
    document periodic reviews, certification expiry/recertification, and
    timed-out assessment auto-submissions.
    """
    _name = 'kms.lms.automation.runner'
    _description = 'KMS & LMS Automated Notification and SLA Engine'

    @api.model
    def _format_rule_text(self, template_str, employee_name='', record_name='', due_date='', company_name=''):
        mapping = {
            'employee': employee_name or '',
            'record': record_name or '',
            'due_date': str(due_date or ''),
            'company': company_name or '',
        }
        try:
            return (template_str or '').format(**mapping)
        except Exception:
            return template_str or ''

    @api.model
    def cron_process_all_automations(self):
        today = fields.Date.context_today(self)

        # 1. Auto-submit expired exams
        if 'lms.assessment.attempt' in self.env:
            self.env['lms.assessment.attempt'].sudo()._cron_auto_submit_expired_attempts()

        # 2. Check certificate expiration & optional auto-recertification
        if 'lms.certificate.record' in self.env:
            self.env['lms.certificate.record'].sudo()._cron_check_certificate_expiry()

        # 3. Process LMS deadlines & escalations per company
        Enrollment = self.env['lms.enrollment'].sudo()
        open_enrollments = Enrollment.search([('state', 'in', ('enrolled', 'in_progress', 'overdue'))])
        Rule = self.env['kms.lms.notification.rule'].sudo()

        for enr in open_enrollments:
            company = enr.company_id or enr.course_id.company_id or self.env.company
            reminder_days = company.lms_reminder_days_before_due or 7
            escalate_days = company.lms_overdue_escalate_days or 3

            # Approaching deadline reminder
            if enr.deadline_date and not enr.reminder_sent and enr.deadline_date >= today:
                days_left = (enr.deadline_date - today).days
                rem_rule = Rule.search([
                    ('company_id', '=', company.id),
                    ('event_type', '=', 'deadline_reminder'),
                    ('active', '=', True),
                ], limit=1)
                thresh = rem_rule.lead_days if rem_rule else reminder_days
                if days_left <= thresh:
                    msg = self._format_rule_text(
                        rem_rule.message_body if rem_rule else _("Reminder: Please complete '{record}' by {due_date}."),
                        employee_name=enr.employee_id.name,
                        record_name=enr.course_id.name,
                        due_date=enr.deadline_date,
                        company_name=company.name,
                    )
                    partners = []
                    if enr.employee_id.user_id and enr.employee_id.user_id.partner_id:
                        partners.append(enr.employee_id.user_id.partner_id.id)
                    enr.message_post(body=msg, partner_ids=partners)
                    enr.reminder_sent = True

            # Mark overdue and escalate
            if enr.deadline_date and enr.deadline_date < today:
                if enr.state != 'overdue':
                    enr.state = 'overdue'
                days_past = (today - enr.deadline_date).days
                esc_rule = Rule.search([
                    ('company_id', '=', company.id),
                    ('event_type', '=', 'overdue_escalation'),
                    ('active', '=', True),
                ], limit=1)
                esc_thresh = esc_rule.lead_days if esc_rule else escalate_days
                if not enr.overdue_escalated and days_past >= esc_thresh:
                    msg = self._format_rule_text(
                        esc_rule.message_body if esc_rule else _("OVERDUE ESCALATION: {employee} has not completed mandatory course '{record}' (due {due_date})."),
                        employee_name=enr.employee_id.name,
                        record_name=enr.course_id.name,
                        due_date=enr.deadline_date,
                        company_name=company.name,
                    )
                    partners = []
                    if enr.employee_id.user_id and enr.employee_id.user_id.partner_id:
                        partners.append(enr.employee_id.user_id.partner_id.id)
                    if enr.employee_id.parent_id and enr.employee_id.parent_id.user_id and enr.employee_id.parent_id.user_id.partner_id:
                        partners.append(enr.employee_id.parent_id.user_id.partner_id.id)
                    enr.message_post(body=msg, partner_ids=partners)
                    enr.overdue_escalated = True

        # 4. Governed Document Periodic Review Alerts
        Doc = self.env['kms.document'].sudo()
        approved_docs = Doc.search([
            ('state', '=', 'approved'),
            ('next_review_date', '!=', False),
            ('review_alert_sent', '=', False),
        ])
        for doc in approved_docs:
            company = doc.company_id or self.env.company
            alert_days = company.kms_doc_review_alert_days or 30
            if (doc.next_review_date - today).days <= alert_days:
                partners = [doc.author_id.partner_id.id] if doc.author_id.partner_id else []
                if doc.reviewer_id and doc.reviewer_id.partner_id:
                    partners.append(doc.reviewer_id.partner_id.id)
                doc.message_post(
                    body=_("Periodic Review Due Alert: Governed document '%s' (%s) is scheduled for review by %s.") % (
                        doc.name, doc.document_code, doc.next_review_date
                    ),
                    partner_ids=list(set(partners)),
                )
                doc.review_alert_sent = True

        # 5. Outstanding Course Feedback Alerts (FR-LMS-027 / FR-LMS-039)
        pending_fb_enr = Enrollment.search([
            ('state', '=', 'pending_feedback'),
        ])
        for enr in pending_fb_enr:
            company = enr.company_id or self.env.company
            fb_rule = Rule.search([
                ('company_id', '=', company.id),
                ('event_type', '=', 'outstanding_feedback'),
                ('active', '=', True),
            ], limit=1)
            msg = self._format_rule_text(
                fb_rule.message_body if fb_rule else _("REMINDER: {employee}, please submit the mandatory Course Feedback for '{record}' to unlock completion & certificate."),
                employee_name=enr.employee_id.name,
                record_name=enr.course_id.name,
                due_date=enr.deadline_date or today,
                company_name=company.name,
            )
            partners = [enr.employee_id.user_id.partner_id.id] if (enr.employee_id.user_id and enr.employee_id.user_id.partner_id) else []
            if partners:
                enr.message_post(body=msg, partner_ids=partners)

        # 6. Pending Pre-Assessment Reminders (FR-LMS-016 / FR-LMS-039)
        for enr in open_enrollments:
            if enr.pre_assessment_passed:
                continue
            pre_exams = self.env['lms.assessment'].sudo().search([
                ('course_id', '=', enr.course_id.id),
                ('assessment_role', '=', 'pre'),
            ], limit=1)
            if pre_exams and enr.enrollment_date and (today - enr.enrollment_date).days >= 2:
                partners = [enr.employee_id.user_id.partner_id.id] if (enr.employee_id.user_id and enr.employee_id.user_id.partner_id) else []
                if partners:
                    enr.message_post(
                        body=_("Reminder: Please complete the mandatory Pre-Assessment before starting course '%s'.") % enr.course_id.name,
                        partner_ids=partners,
                    )

        # 7. Monthly Mentoring Session SLA Checks (FR-KMS-038 / FR-LMS-040)
        if 'kms.mentoring.assignment' in self.env:
            active_mentoring = self.env['kms.mentoring.assignment'].sudo().search([
                ('state', 'in', ('active', 'under_review')),
                ('last_session_alert_sent', '=', False),
            ])
            for m in active_mentoring:
                last_sess = m.session_ids.filtered(lambda s: s.state == 'completed').sorted(key=lambda s: s.session_date, reverse=True)[:1]
                ref_date = last_sess.session_date.date() if (last_sess and last_sess.session_date) else m.start_date
                if ref_date and (today - ref_date).days >= 30:
                    partners = []
                    for emp in (m.mentor_id, m.mentee_id):
                        if emp and emp.user_id and emp.user_id.partner_id:
                            partners.append(emp.user_id.partner_id.id)
                    if partners:
                        m.message_post(
                            body=_("Mentoring SLA Reminder: Program '%s' requires a logged mentoring session at least monthly.") % m.name,
                            partner_ids=list(set(partners)),
                        )
                    m.last_session_alert_sent = True

        # 8. Optional storage threshold warning check per active company
        if 'kms.storage.monitor' in self.env:
            for comp in self.env['res.company'].sudo().search([]):
                try:
                    mon = self.env['kms.storage.monitor'].with_company(comp).sudo().create({'company_id': comp.id})
                    if mon.health_status in ('warning', 'critical'):
                        _logger.warning("KMS Storage Alert [%s]: %.3f GB used (%s).", comp.name, mon.total_storage_gb, mon.health_status)
                except Exception:
                    pass

        # 9. Process Section 9 Integration Retry Queue (IDP / Competency / EDS)
        if 'kms.lms.integration.queue' in self.env:
            try:
                self.env['kms.lms.integration.queue'].sudo().cron_process_queue()
            except Exception as exc:
                _logger.warning("KMS/LMS Integration queue cron error: %s", exc)
