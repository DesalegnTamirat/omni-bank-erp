from odoo import api, fields, models


class BunnaSurveyCycle(models.Model):
    """Groups surveys into a recurring series (e.g. Annual Engagement 2025/2026) for trend comparison."""

    _name = 'bunna.survey.cycle'
    _description = "Survey Cycle"
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    code = fields.Char()
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(translate=True)


class BunnaSurveyParticipation(models.Model):
    """One-way participation marker for employees.

    Tracks whether an employee has Not Started / In Progress / Completed a survey
    without linking their identity to anonymous `survey.user_input` answers.
    """

    _name = 'bunna.survey.participation'
    _description = "Survey Participation Marker"
    _order = 'survey_id, id desc'

    _unique_survey_employee = models.Constraint(
        'UNIQUE(survey_id, employee_id)',
        "Each employee can have at most one participation marker per survey.",
    )

    survey_id = fields.Many2one(
        'survey.survey', string="Survey", required=True, ondelete='cascade', index=True)
    employee_id = fields.Many2one(
        'hr.employee', string="Employee", required=True, ondelete='cascade', index=True)
    department_id = fields.Many2one(
        'hr.department', related='employee_id.department_id', store=True)
    state = fields.Selection([
        ('not_started', 'Not Started'),
        ('in_progress', 'In Progress'),
        ('completed', 'Completed'),
    ], default='not_started', required=True, index=True)
    assigned_date = fields.Datetime(default=fields.Datetime.now)
    responded_date = fields.Datetime(readonly=True)
    deadline = fields.Date(related='survey_id.bunna_deadline', store=True)
    reminder_sent = fields.Boolean(default=False)
    overdue_sent = fields.Boolean(default=False)

    @api.model
    def mark_employee_state(self, survey, user, state):
        """Update or create the one-way participation marker for `user` on `survey`."""
        if not survey or not user or user._is_public():
            return self.browse()
        employee = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        if not employee:
            return self.browse()
        rec = self.sudo().search([
            ('survey_id', '=', survey.id),
            ('employee_id', '=', employee.id),
        ], limit=1)
        vals = {'state': state}
        if state == 'completed':
            vals['responded_date'] = fields.Datetime.now()
        if rec:
            if rec.state != 'completed' or state == 'completed':
                rec.write(vals)
            return rec
        vals.update({'survey_id': survey.id, 'employee_id': employee.id})
        return self.sudo().create(vals)

    def action_bunna_open_survey(self):
        self.ensure_one()
        survey = self.survey_id
        if not survey._bunna_is_anonymous() and self.env.user.partner_id:
            ui = self.env['survey.user_input'].sudo().search([
                ('survey_id', '=', survey.id),
                ('partner_id', '=', self.env.user.partner_id.id),
                ('test_entry', '=', False),
            ], order='id desc', limit=1)
            if ui:
                return {'type': 'ir.actions.act_url', 'url': ui.get_start_url(), 'target': 'new'}
        return {'type': 'ir.actions.act_url', 'url': f'/survey/start/{survey.access_token}', 'target': 'new'}
