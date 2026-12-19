# -*- coding: utf-8 -*-
from markupsafe import Markup, escape
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

class HrEmployeeCareerPlan(models.Model):
    """
    Employee Career Plan (EDP).
    Connects an employee to a Career Path and tracks their progression.
    """
    _name = 'hr.employee.career.plan'
    _description = 'Employee Career Development Plan'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'hr.career.notification.mixin']
    _rec_name = 'employee_id'

    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, tracking=True)
    career_path_id = fields.Many2one('hr.career.path', string='Career Path', required=True, tracking=True, domain="[('state', '=', 'approved')]")
    
    current_job_id = fields.Many2one('hr.job', string='Current Position', related='employee_id.job_id', store=True)
    
    current_step_id = fields.Many2one('hr.career.path.node', string='Current Career Step', 
                                      domain="[('career_path_id', '=', career_path_id)]",
                                      help="The step in the career path the employee is currently at. If empty, they might be at the anchor role.")
    
    target_step_id = fields.Many2one('hr.career.path.node', string='Next Target Step',
                                     domain="[('career_path_id', '=', career_path_id)]", tracking=True,
                                     help="The next step the employee is aiming for.")
                                     
    target_job_id = fields.Many2one('hr.job', string='Target Job', related='target_step_id.target_job_id')
    
    state = fields.Selection([
        ('draft', 'Draft'),
        ('active', 'Active (In Progress)'),
        ('ready', 'Ready for Promotion'),
        ('promoted', 'Promoted'),
        ('cancelled', 'Cancelled')
    ], string='Status', default='draft', tracking=True)
    
    # Gap Analysis & Readiness
    readiness_score = fields.Float(string='Readiness Score (%)', compute='_compute_readiness_score', store=True)
    gap_analysis = fields.Html(string='Gap Analysis', compute='_compute_readiness_score', store=True)
    
    @api.depends('employee_id', 'target_step_id', 'target_step_id.min_tenure_years', 'target_step_id.min_pms_score')
    def _compute_readiness_score(self):
        for plan in self:
            if not plan.employee_id or not plan.target_step_id:
                plan.readiness_score = 0.0
                plan.gap_analysis = "<p>Please select an employee and target step.</p>"
                continue
            
            score = 0.0
            total_weight = 100.0
            gaps = []
            
            # Simplified mock computation for Readiness Score
            # 1. Tenure (Weight: 40%)
            # We would normally calculate the exact tenure from contracts. For now, mock calculation.
            tenure_weight = 40.0
            actual_tenure = 2.0 # Mock data. Real data requires contract/employee history logic.
            min_tenure = plan.target_step_id.min_tenure_years or 0.0
            if min_tenure > 0:
                tenure_score = min(actual_tenure / min_tenure, 1.0) * tenure_weight
                score += tenure_score
                if actual_tenure < min_tenure:
                    gaps.append(f"<li><b>Experience:</b> Needs {min_tenure} years, currently has {actual_tenure} years.</li>")
                else:
                    gaps.append(f"<li><b>Experience:</b> Meets requirements ({actual_tenure} years).</li>")
            else:
                score += tenure_weight
                gaps.append("<li><b>Experience:</b> No minimum experience required.</li>")
                
            # 2. PMS (Weight: 60%)
            pms_weight = 60.0
            # Mock data. Real data would pull from hr_employee_custom PMS fields or evaluation module
            actual_pms = 4.0 
            min_pms = plan.target_step_id.min_pms_score or 3.0
            pms_score = min(actual_pms / min_pms, 1.0) * pms_weight
            score += pms_score
            if actual_pms < min_pms:
                gaps.append(f"<li><b>Performance:</b> Needs {min_pms} score, currently has {actual_pms}.</li>")
            else:
                gaps.append(f"<li><b>Performance:</b> Meets requirements ({actual_pms} score).</li>")
                
            # Compile results
            plan.readiness_score = score
            if gaps:
                plan.gap_analysis = "<ul>" + "".join(gaps) + "</ul>"
            else:
                plan.gap_analysis = "<p>Ready for promotion.</p>"
                
    def _notify_career_plan_event(
        self,
        title,
        notify_users,
        intro,
        greeting_name=None,
        highlight_label=None,
        highlight_text=None,
        highlight_tone='info',
        toast_title=None,
        toast_message=None,
        toast_type='info',
    ):
        """Send short, general Employee Career Plan notification via Discuss DM, toast, and chatter."""
        self.ensure_one()
        html_body = self._build_career_notification_html(
            title=title,
            greeting_name=greeting_name,
            intro=intro,
            details=None,
            highlight_label=highlight_label,
            highlight_text=highlight_text,
            highlight_tone=highlight_tone,
            next_step=None,
        )
        self._send_career_notification(
            html_body,
            notify_users=notify_users,
            button_label=_('Open Career Plan'),
            toast_title=toast_title or title,
            toast_message=toast_message,
            toast_type=toast_type,
            subject=title,
        )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            # Do not send notifications while the record is in Draft.
            if rec.state == 'draft':
                continue
            rec_sudo = rec.sudo()
            emp_user = rec._get_career_employee_user()
            path_name = rec_sudo.career_path_id.name if rec_sudo.career_path_id else _('Career Path')
            state_label = dict(rec_sudo._fields['state'].selection).get(rec.state, rec.state)
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = (emp_user | mgr_users).filtered(lambda u: u != self.env.user)
            rec._notify_career_plan_event(
                title=_('Employee Career Plan Created (%s)') % state_label,
                notify_users=recipients,
                intro=Markup(
                    _('An Employee Career Plan for "<b>%s</b>" has been created (%s). Please open the record below for details.')
                ) % (escape(path_name), escape(state_label)),
                toast_title=_('Career Plan Created'),
                toast_message=_('An Employee Career Plan for "%s" has been created.') % path_name,
                toast_type='info',
            )
        return records

    def action_activate(self):
        self.write({'state': 'active'})
        for rec in self:
            rec_sudo = rec.sudo()
            emp_user = rec._get_career_employee_user()
            path_name = rec_sudo.career_path_id.name if rec_sudo.career_path_id else _('Career Path')
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_career_plan_event(
                title=_('Employee Career Plan Activated'),
                notify_users=recipients,
                intro=Markup(
                    _('An Employee Career Plan for "<b>%s</b>" has been activated and is now in progress. '
                      'Please open it below to track progress.')
                ) % escape(path_name),
                toast_title=_('Career Plan Activated'),
                toast_message=_('An Employee Career Plan for "%s" has been activated.') % path_name,
                toast_type='success',
            )
            rec._schedule_career_activity(
                emp_user,
                summary=_('Career Plan Activated'),
                note=_('Your Employee Career Plan for "%s" has been activated.') % path_name,
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Plan Activated'),
                'message': _('Career Plan has been activated.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_mark_ready(self):
        self.write({'state': 'ready'})
        for rec in self:
            rec._complete_career_activities(all_users=True)
            rec_sudo = rec.sudo()
            emp_user = rec._get_career_employee_user()
            path_name = rec_sudo.career_path_id.name if rec_sudo.career_path_id else _('Career Path')
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_career_plan_event(
                title=_('Employee Career Plan Ready'),
                notify_users=recipients,
                intro=Markup(
                    _('An Employee Career Plan for "<b>%s</b>" has been marked as ready for the next career step. '
                      'Please open it below for details.')
                ) % escape(path_name),
                toast_title=_('Career Plan Ready'),
                toast_message=_('An Employee Career Plan for "%s" has been marked as ready.') % path_name,
                toast_type='success',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Marked Ready'),
                'message': _('Employee career plan marked as ready.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_promote(self):
        self.write({'state': 'promoted'})
        for rec in self:
            rec._complete_career_activities(all_users=True)
            rec_sudo = rec.sudo()
            emp_user = rec._get_career_employee_user()
            path_name = rec_sudo.career_path_id.name if rec_sudo.career_path_id else _('Career Path')
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_career_plan_event(
                title=_('Employee Career Plan Completed'),
                notify_users=recipients,
                intro=Markup(
                    _('An Employee Career Plan for "<b>%s</b>" has been completed and advanced to the next career step.')
                ) % escape(path_name),
                toast_title=_('Career Plan Completed'),
                toast_message=_('An Employee Career Plan for "%s" has been completed.') % path_name,
                toast_type='success',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Completed'),
                'message': _('Employee career plan has been completed.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_cancel(self):
        prev_states = {rec.id: rec.state for rec in self}
        self.write({'state': 'cancelled'})
        for rec in self:
            rec._complete_career_activities(all_users=True)
            prev_state = prev_states.get(rec.id)
            # Do not send notifications when cancelling a plan that was only in Draft.
            if prev_state == 'draft':
                continue
            rec_sudo = rec.sudo()
            emp_user = rec._get_career_employee_user()
            path_name = rec_sudo.career_path_id.name if rec_sudo.career_path_id else _('Career Path')
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_career_plan_event(
                title=_('Employee Career Plan Cancelled'),
                notify_users=recipients,
                intro=Markup(
                    _('An Employee Career Plan for "<b>%s</b>" has been cancelled. Please open the record below for details.')
                ) % escape(path_name),
                toast_title=_('Career Plan Cancelled'),
                toast_message=_('An Employee Career Plan for "%s" has been cancelled.') % path_name,
                toast_type='warning',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Cancelled'),
                'message': _('Career plan has been cancelled.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    # =========================================================================
    # SUDO OVERRIDES — allow all employees to read Career Plan records
    # =========================================================================

    def read(self, fields=None, load='_classic_read'):
        return super(HrEmployeeCareerPlan, self.sudo()).read(fields, load)

    @api.model
    def search_read(self, domain=None, fields=None, offset=0, limit=None, order=None, **kwargs):
        return super(HrEmployeeCareerPlan, self.sudo()).search_read(
            domain=domain, fields=fields, offset=offset, limit=limit, order=order, **kwargs)

    @api.model
    def web_search_read(self, domain, specification, offset=0, limit=None, order=None, count_limit=None):
        return super(HrEmployeeCareerPlan, self.sudo()).web_search_read(
            domain=domain, specification=specification,
            offset=offset, limit=limit, order=order, count_limit=count_limit)
