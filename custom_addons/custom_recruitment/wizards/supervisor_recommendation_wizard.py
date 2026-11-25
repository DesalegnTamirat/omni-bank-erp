# -*- coding: utf-8 -*-

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from markupsafe import Markup


class SupervisorRecommendationWizard(models.TransientModel):
    _name = 'supervisor.recommendation.wizard'
    _description = 'Supervisor Transfer Recommendation Wizard'

    vacancy_id = fields.Many2one('job.vacancy', string='Job Vacancy', readonly=True)
    selected_recruitment_id = fields.Many2one('new.internal.recruitment.selected', string='Selected Pipeline', readonly=True)

    candidate_ids = fields.Many2many(
        'new.internal.recruitment.selected.candidates',
        'supervisor_rec_wizard_candidate_rel',
        'wizard_id',
        'candidate_id',
        string='Candidate Pool',
    )
    candidate_id = fields.Many2one(
        'new.internal.recruitment.selected.candidates',
        string='Candidate to Evaluate',
        required=True,
    )
    has_multiple_candidates = fields.Boolean(
        string='Has Multiple Candidates',
        compute='_compute_candidate_helpers',
    )
    has_next_candidate = fields.Boolean(
        string='Has Next Candidate',
        compute='_compute_candidate_helpers',
    )
    evaluation_progress = fields.Char(
        string='Evaluation Progress',
        compute='_compute_candidate_helpers',
    )

    # Subordinate Employee Information (identical structure to transfer.recommendation.wizard)
    employee_id = fields.Many2one('hr.employee', string='Employee Name', readonly=True)
    current_position = fields.Char(string='Current Position', readonly=True)
    current_grade = fields.Char(string='Current Grade', readonly=True)
    current_work_unit = fields.Char(string='Current Location', readonly=True)
    current_department = fields.Char(string='Current Department', readonly=True)

    # Service & Performance Metrics (identical structure to transfer.recommendation.wizard)
    service_in_current_position = fields.Float(string='Current Position Experience (Years)', readonly=True)
    service_in_current_location = fields.Float(string='Current Location Experience (Years)', readonly=True)
    service_in_company = fields.Float(string='Company Experience (Years)', readonly=True)
    total_experience = fields.Float(string='Total Experience (Years)', readonly=True)
    pms_score = fields.Float(string='PMS Score (%)', readonly=True)

    # Target Vacancy / Destination Details
    requested_operating_unit = fields.Char(string='Requested Operating Unit', readonly=True)
    job_position = fields.Char(string='Target Position', readonly=True)
    vacancy_reference = fields.Char(string='Vacancy Reference', readonly=True)
    application_date = fields.Date(string='Application Date', readonly=True)

    # Supervisor Evaluation & Marks (identical structure to transfer.recommendation.wizard)
    supervisor_id = fields.Many2one('hr.employee', string='Supervisor / Coach', readonly=True)
    evaluator_user_id = fields.Many2one('res.users', string='Evaluated By', default=lambda self: self.env.user, readonly=True)
    evaluation_date = fields.Date(string='Evaluation Date', default=fields.Date.context_today, readonly=True)

    recommendation_score = fields.Float(
        string='Supervisor Recommendation Score (0 - 100%)',
        required=True,
        default=0.0,
        help="Enter the supervisor recommendation score between 0 and 100% (weighted in final ranking).",
    )
    recommendation_remarks = fields.Text(
        string='Supervisor Comments / Justification',
        help="Provide detailed feedback on the subordinate's transfer suitability, performance, and justification.",
    )

    # Legacy fields kept for backward compatibility
    is_batch = fields.Boolean(string='Is Batch Evaluation', default=False)
    line_ids = fields.One2many('supervisor.recommendation.line', 'wizard_id', string='Candidate Lines')

    def read(self, fields=None, load='_classic_read'):
        return super(SupervisorRecommendationWizard, self.sudo()).read(fields=fields, load=load)

    def web_read(self, specification=None, **kwargs):
        return super(SupervisorRecommendationWizard, self.sudo()).web_read(specification, **kwargs)

    def write(self, vals):
        return super(SupervisorRecommendationWizard, self.sudo()).write(vals)

    @api.constrains('recommendation_score')
    def _check_recommendation_score(self):
        for rec in self:
            if rec.recommendation_score < 0.0 or rec.recommendation_score > 100.0:
                raise ValidationError(_("Supervisor Recommendation Score must be between 0% and 100%."))

    @api.depends('candidate_ids', 'candidate_id')
    def _compute_candidate_helpers(self):
        for rec in self:
            cands = rec.candidate_ids
            num_cands = len(cands)
            rec.has_multiple_candidates = num_cands > 1
            if num_cands > 1 and rec.candidate_id and rec.candidate_id in cands:
                cand_list = list(cands)
                try:
                    idx = cand_list.index(rec.candidate_id)
                    rec.has_next_candidate = idx < (num_cands - 1)
                    rec.evaluation_progress = _("Candidate %d of %d") % (idx + 1, num_cands)
                except ValueError:
                    rec.has_next_candidate = False
                    rec.evaluation_progress = ""
            else:
                rec.has_next_candidate = False
                rec.evaluation_progress = ""

    @api.model
    def default_get(self, fields_list):
        res = super(SupervisorRecommendationWizard, self).default_get(fields_list)
        cand_id = res.get('candidate_id') or self.env.context.get('default_candidate_id')
        cand_ids = res.get('candidate_ids') or self.env.context.get('default_candidate_ids')
        if not cand_id and cand_ids:
            if isinstance(cand_ids, (list, tuple)) and cand_ids and isinstance(cand_ids[0], int):
                cand_id = cand_ids[0]
            elif isinstance(cand_ids, (list, tuple)) and cand_ids and isinstance(cand_ids[0], (list, tuple)) and len(cand_ids[0]) == 3 and cand_ids[0][0] == 6:
                if cand_ids[0][2]:
                    cand_id = cand_ids[0][2][0]

        if cand_id:
            cand = self.env['new.internal.recruitment.selected.candidates'].sudo().browse(cand_id)
            if cand.exists():
                res['candidate_id'] = cand.id
                emp = cand.emp_name
                sup = emp.coach_id or emp.parent_id if emp else False
                prev_exp = cand.previous_experience or ((cand.banking_experience or 0.0) + (cand.non_banking_experience or 0.0))
                tot_exp = (cand.service_in_company or 0.0) + (prev_exp or 0.0)
                app_date = cand.application_date or (cand._find_application_date() if hasattr(cand, '_find_application_date') else False)

                res['employee_id'] = emp.id if emp else False
                res['current_position'] = cand.emp_position or (emp.job_id.name if emp and emp.job_id else '')
                res['current_grade'] = cand.emp_grade or (emp.job_grade.grade_name if emp and emp.job_grade else '')
                res['current_work_unit'] = cand.current_work_unit or (emp.default_operating_unit_id.name if emp and emp.default_operating_unit_id else '')
                res['current_department'] = cand.current_department or (emp.department_id.name if emp and emp.department_id else '')
                res['service_in_current_position'] = cand.service_in_current_position or 0.0
                res['service_in_current_location'] = cand.service_in_current_location or 0.0
                res['service_in_company'] = cand.service_in_company or 0.0
                res['total_experience'] = tot_exp
                res['pms_score'] = cand.pms_score or 0.0
                res['application_date'] = app_date
                res['supervisor_id'] = sup.id if sup else (self.env.user.employee_id.id if self.env.user.employee_id else False)
                res['recommendation_score'] = cand.supervisor_recommendation_score or 0.0
                res['recommendation_remarks'] = cand.supervisor_remarks or ''
        return res

    @api.onchange('candidate_id')
    def _onchange_candidate_id(self):
        if not self.candidate_id:
            return
        cand = self.candidate_id
        emp = cand.emp_name
        sup = emp.coach_id or emp.parent_id if emp else False
        prev_exp = cand.previous_experience or ((cand.banking_experience or 0.0) + (cand.non_banking_experience or 0.0))
        tot_exp = (cand.service_in_company or 0.0) + (prev_exp or 0.0)
        app_date = cand.application_date or (cand._find_application_date() if hasattr(cand, '_find_application_date') else False)

        self.employee_id = emp.id if emp else False
        self.current_position = cand.emp_position or (emp.job_id.name if emp and emp.job_id else '')
        self.current_grade = cand.emp_grade or (emp.job_grade.grade_name if emp and emp.job_grade else '')
        self.current_work_unit = cand.current_work_unit or (emp.default_operating_unit_id.name if emp and emp.default_operating_unit_id else '')
        self.current_department = cand.current_department or (emp.department_id.name if emp and emp.department_id else '')

        self.service_in_current_position = cand.service_in_current_position or 0.0
        self.service_in_current_location = cand.service_in_current_location or 0.0
        self.service_in_company = cand.service_in_company or 0.0
        self.total_experience = tot_exp
        self.pms_score = cand.pms_score or 0.0
        self.application_date = app_date

        self.supervisor_id = sup.id if sup else (self.env.user.employee_id.id if self.env.user.employee_id else False)
        self.recommendation_score = cand.supervisor_recommendation_score or 0.0
        self.recommendation_remarks = cand.supervisor_remarks or ''

    def action_submit_recommendation(self):
        self.ensure_one()
        wiz_sudo = self.sudo()
        cand = wiz_sudo.candidate_id
        if not cand or not cand.exists():
            raise UserError(_("No candidate selected for evaluation."))

        if wiz_sudo.recommendation_score < 0.0 or wiz_sudo.recommendation_score > 100.0:
            raise ValidationError(_("Supervisor Recommendation Score must be between 0% and 100%."))

        cand.sudo().write({
            'supervisor_recommendation_score': wiz_sudo.recommendation_score,
            'supervisor_remarks': wiz_sudo.recommendation_remarks or False,
        })

        emp_name = wiz_sudo.employee_id.name if wiz_sudo.employee_id else cand.emp_name.name
        sup_name = wiz_sudo.supervisor_id.name if wiz_sudo.supervisor_id else self.env.user.name

        # Post message to chatter on vacancy or selected pipeline
        log_target = wiz_sudo.selected_recruitment_id
        if not log_target and wiz_sudo.vacancy_id and hasattr(wiz_sudo.vacancy_id, '_get_selected_recruitment_record'):
            log_target = wiz_sudo.vacancy_id._get_selected_recruitment_record()
        if not log_target:
            log_target = wiz_sudo.vacancy_id

        if log_target and hasattr(log_target, 'message_post'):
            try:
                log_target.message_post(
                    body=Markup(
                        _("<b>Supervisor Recommendation Submitted:</b><br/>"
                          "• Candidate: <b>%s</b><br/>"
                          "• Evaluated By: <b>%s</b> (%s)<br/>"
                          "• Score: <b>%.2f%%</b><br/>"
                          "• Justification/Comments: %s<br/>"
                          "• Date: %s") % (
                              emp_name,
                              self.env.user.name,
                              sup_name,
                              wiz_sudo.recommendation_score,
                              wiz_sudo.recommendation_remarks or _('No remarks provided.'),
                              wiz_sudo.evaluation_date
                          )
                    )
                )
            except Exception:
                pass

        if log_target:
            try:
                activities = self.env['mail.activity'].sudo().search([
                    ('res_model', 'in', ('new.internal.recruitment.selected', 'job.vacancy')),
                    ('res_id', '=', log_target.id),
                    ('user_id', '=', self.env.user.id),
                ])
                activities.action_feedback(
                    feedback=_("Supervisor recommendation score (%.2f%%) submitted for %s.") % (wiz_sudo.recommendation_score, emp_name)
                )
            except Exception:
                pass

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Recommendation Submitted'),
                'message': _('Supervisor recommendation score (%.2f%%) submitted successfully for %s.') % (
                    wiz_sudo.recommendation_score, emp_name
                ),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }

    def action_save_and_next(self):
        self.ensure_one()
        wiz_sudo = self.sudo()
        cand = wiz_sudo.candidate_id
        if not cand or not cand.exists():
            raise UserError(_("No candidate selected for evaluation."))

        if wiz_sudo.recommendation_score < 0.0 or wiz_sudo.recommendation_score > 100.0:
            raise ValidationError(_("Supervisor Recommendation Score must be between 0% and 100%."))

        cand.sudo().write({
            'supervisor_recommendation_score': wiz_sudo.recommendation_score,
            'supervisor_remarks': wiz_sudo.recommendation_remarks or False,
        })

        emp_name = wiz_sudo.employee_id.name if wiz_sudo.employee_id else cand.emp_name.name
        sup_name = wiz_sudo.supervisor_id.name if wiz_sudo.supervisor_id else self.env.user.name

        log_target = wiz_sudo.selected_recruitment_id
        if not log_target and wiz_sudo.vacancy_id and hasattr(wiz_sudo.vacancy_id, '_get_selected_recruitment_record'):
            log_target = wiz_sudo.vacancy_id._get_selected_recruitment_record()
        if not log_target:
            log_target = wiz_sudo.vacancy_id

        if log_target and hasattr(log_target, 'message_post'):
            try:
                log_target.message_post(
                    body=Markup(
                        _("<b>Supervisor Recommendation Submitted:</b><br/>"
                          "• Candidate: <b>%s</b><br/>"
                          "• Evaluated By: <b>%s</b> (%s)<br/>"
                          "• Score: <b>%.2f%%</b><br/>"
                          "• Justification/Comments: %s<br/>"
                          "• Date: %s") % (
                              emp_name,
                              self.env.user.name,
                              sup_name,
                              wiz_sudo.recommendation_score,
                              wiz_sudo.recommendation_remarks or _('No remarks provided.'),
                              wiz_sudo.evaluation_date
                          )
                    )
                )
            except Exception:
                pass

        # Find next candidate in candidate_ids
        cand_list = list(wiz_sudo.candidate_ids)
        idx = cand_list.index(cand) if cand in cand_list else -1
        if idx >= 0 and idx + 1 < len(cand_list):
            next_cand = cand_list[idx + 1]
        else:
            next_cand = cand_list[0] if cand_list else cand

        next_emp = next_cand.emp_name
        next_sup = next_emp.coach_id or next_emp.parent_id if next_emp else False
        next_prev_exp = next_cand.previous_experience or ((next_cand.banking_experience or 0.0) + (next_cand.non_banking_experience or 0.0))
        next_tot_exp = (next_cand.service_in_company or 0.0) + (next_prev_exp or 0.0)
        next_app_date = next_cand.application_date or (next_cand._find_application_date() if hasattr(next_cand, '_find_application_date') else False)

        wiz_sudo.write({
            'candidate_id': next_cand.id,
            'employee_id': next_emp.id if next_emp else False,
            'current_position': next_cand.emp_position or (next_emp.job_id.name if next_emp and next_emp.job_id else ''),
            'current_grade': next_cand.emp_grade or (next_emp.job_grade.grade_name if next_emp and next_emp.job_grade else ''),
            'current_work_unit': next_cand.current_work_unit or (next_emp.default_operating_unit_id.name if next_emp and next_emp.default_operating_unit_id else ''),
            'current_department': next_cand.current_department or (next_emp.department_id.name if next_emp and next_emp.department_id else ''),
            'service_in_current_position': next_cand.service_in_current_position or 0.0,
            'service_in_current_location': next_cand.service_in_current_location or 0.0,
            'service_in_company': next_cand.service_in_company or 0.0,
            'total_experience': next_tot_exp,
            'pms_score': next_cand.pms_score or 0.0,
            'application_date': next_app_date,
            'supervisor_id': next_sup.id if next_sup else (self.env.user.employee_id.id if self.env.user.employee_id else False),
            'recommendation_score': next_cand.supervisor_recommendation_score or 0.0,
            'recommendation_remarks': next_cand.supervisor_remarks or '',
        })

        return {
            'type': 'ir.actions.act_window',
            'res_model': 'supervisor.recommendation.wizard',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': self.env.context,
        }

    def action_send_supervisor_requests(self):
        """Sends chat/system notification to all direct supervisors of shortlisted candidates requesting evaluation."""
        self.ensure_one()
        if self.vacancy_id and hasattr(self.vacancy_id, 'action_request_supervisor_recommendation'):
            return self.vacancy_id.action_request_supervisor_recommendation()
        elif self.selected_recruitment_id and hasattr(self.selected_recruitment_id, 'action_request_supervisor_recommendation'):
            return self.selected_recruitment_id.action_request_supervisor_recommendation()
        raise UserError(_("No vacancy or recruitment process found to request supervisor recommendation."))


class SupervisorRecommendationLine(models.TransientModel):
    _name = 'supervisor.recommendation.line'
    _description = 'Supervisor Recommendation Evaluation Line'

    wizard_id = fields.Many2one('supervisor.recommendation.wizard', string='Wizard', ondelete='cascade')
    candidate_id = fields.Many2one('new.internal.recruitment.selected.candidates', string='Candidate Line', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Candidate Name', readonly=True)
    current_position = fields.Char(string='Current Position', readonly=True)
    current_work_unit = fields.Char(string='Work Unit', readonly=True)
    pms_score = fields.Float(string='PMS Score', readonly=True)
    service_in_company = fields.Float(string='Service (Yrs)', readonly=True)
    recommendation_score = fields.Float(string='Rec. Score (0 - 100%)', default=0.0, required=True)
    recommendation_remarks = fields.Char(string='Supervisor Remarks')

    def read(self, fields=None, load='_classic_read'):
        return super(SupervisorRecommendationLine, self.sudo()).read(fields=fields, load=load)

    def web_read(self, specification=None, **kwargs):
        return super(SupervisorRecommendationLine, self.sudo()).web_read(specification, **kwargs)

    def write(self, vals):
        return super(SupervisorRecommendationLine, self.sudo()).write(vals)
