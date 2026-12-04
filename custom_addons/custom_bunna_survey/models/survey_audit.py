from odoo import _, api, fields, models
from odoo.exceptions import UserError


class BunnaSurveyAuditLog(models.Model):
    """Immutable audit trail for survey and feedback lifecycle, changes, exports, and access."""

    _name = 'bunna.survey.audit.log'
    _description = "Bunna Survey & Feedback Audit Log"
    _order = 'timestamp desc, id desc'

    survey_id = fields.Many2one(
        'survey.survey', string="Survey", required=False, ondelete='cascade', index=True, readonly=True)
    feedback_id = fields.Many2one(
        'bunna.feedback', string="Feedback", required=False, ondelete='cascade', index=True, readonly=True)
    action = fields.Selection([
        ('create', 'Created'),
        ('update', 'Updated'),
        ('publish', 'Published'),
        ('activate', 'Activated'),
        ('assign', 'Assigned to Audience'),
        ('review', 'Reviewed'),
        ('actioned', 'Actioned'),
        ('close', 'Closed'),
        ('archive', 'Archived'),
        ('reopen', 'Reopened'),
        ('export', 'Exported Responses'),
        ('view_results', 'Viewed Results'),
        ('retention', 'Retention Policy Enforced'),
    ], string="Action Type", required=True, index=True, readonly=True)
    user_id = fields.Many2one(
        'res.users', string="User ID", required=True, default=lambda self: self.env.user, readonly=True)
    timestamp = fields.Datetime(required=True, default=fields.Datetime.now, index=True, readonly=True)
    previous_values = fields.Text(string="Previous Values", readonly=True)
    new_values = fields.Text(string="New Values", readonly=True)
    reason = fields.Char(string="Reason for Change", readonly=True)
    details = fields.Text(string="Details", readonly=True)

    def write(self, vals):
        raise UserError(_("Audit trail records are immutable and cannot be modified."))

    def unlink(self):
        if not self.env.context.get('bunna_retention_purge'):
            raise UserError(_("Audit trail records are immutable and cannot be deleted."))
        return super().unlink()

    @api.model
    def log_event(self, survey, action, details='', previous_values='', new_values='', reason='', feedback=None):
        """Record an immutable audit entry without ever storing respondent identity."""
        vals_list = []
        reason_val = reason or self.env.context.get('bunna_audit_reason', '') or ''
        if survey:
            for s in survey:
                vals_list.append({
                    'survey_id': s.id,
                    'feedback_id': feedback.id if feedback else False,
                    'action': action,
                    'user_id': self.env.user.id,
                    'timestamp': fields.Datetime.now(),
                    'previous_values': previous_values or '',
                    'new_values': new_values or '',
                    'reason': reason_val,
                    'details': details or '',
                })
        elif feedback:
            for fb in feedback:
                vals_list.append({
                    'survey_id': False,
                    'feedback_id': fb.id,
                    'action': action,
                    'user_id': self.env.user.id,
                    'timestamp': fields.Datetime.now(),
                    'previous_values': previous_values or '',
                    'new_values': new_values or '',
                    'reason': reason_val,
                    'details': details or '',
                })
        if not vals_list:
            return self.browse()
        return self.sudo().create(vals_list)
