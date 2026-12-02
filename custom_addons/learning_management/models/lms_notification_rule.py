# -*- coding: utf-8 -*-
from odoo import api, fields, models, _


class LmsNotificationRule(models.Model):
    """
    Configurable LMS Notification Rules (FR-LMS-029).
    Allows PPDD / LMS Admins to define automated notification triggers,
    day offsets, target recipients, and message templates without code changes.
    """
    _name = 'lms.notification.rule'
    _description = 'LMS Configurable Notification Rule'
    _order = 'trigger_event, days_offset, id'

    name = fields.Char(string='Rule Name', required=True)
    active = fields.Boolean(default=True)
    trigger_event = fields.Selection([
        ('nearing_deadline', 'Upcoming Course Deadline'),
        ('overdue', 'Overdue Mandatory Course'),
        ('assignment', 'Course Assignment'),
        ('progress_50', '50% Progress Milestone'),
        ('completion', 'Course Completion'),
        ('certificate_expiry', 'Certificate Expiring Soon'),
    ], string='Trigger Event', required=True, default='nearing_deadline')
    days_offset = fields.Integer(
        string='Days Offset',
        default=3,
        help='Days before deadline/expiry (for upcoming alerts) or days after due date (for overdue escalation).'
    )
    recipient_type = fields.Selection([
        ('employee', 'Learner Only'),
        ('manager', 'Line Manager Only'),
        ('both', 'Learner & Line Manager'),
    ], string='Recipients', required=True, default='both')
    mandatory_only = fields.Boolean(string='Mandatory Courses Only', default=True)
    course_ids = fields.Many2many(
        'lms.course',
        'lms_notification_rule_course_rel',
        'rule_id',
        'course_id',
        string='Specific Courses (Optional)',
        help='Leave empty to apply this rule to all courses.'
    )
    subject_template = fields.Char(
        string='Subject Template',
        required=True,
        default='Training Notification: {course}',
        help='Placeholders: {employee}, {course}, {due_date}, {days}'
    )
    body_template = fields.Text(
        string='Message Template',
        required=True,
        default='Dear {employee}, your training "{course}" (due {due_date}) requires your attention ({days} day(s)).',
        help='Placeholders: {employee}, {course}, {due_date}, {days}'
    )

    def _render_message(self, enrollment, days=0):
        self.ensure_one()
        ctx = {
            'employee': enrollment.employee_id.name or '',
            'course': enrollment.course_id.name or '',
            'due_date': str(enrollment.due_date or ''),
            'days': days,
        }
        try:
            subject = self.subject_template.format(**ctx)
        except Exception:
            subject = self.subject_template
        try:
            body = self.body_template.format(**ctx)
        except Exception:
            body = self.body_template
        return subject, body

    def _get_target_partners(self, enrollment):
        self.ensure_one()
        partners = []
        emp = enrollment.employee_id
        mgr = emp.parent_id if emp else False
        if self.recipient_type in ('employee', 'both') and emp and emp.user_id and emp.user_id.partner_id:
            partners.append(emp.user_id.partner_id.id)
        if self.recipient_type in ('manager', 'both') and mgr and mgr.user_id and mgr.user_id.partner_id:
            partners.append(mgr.user_id.partner_id.id)
        return list(dict.fromkeys(partners))
