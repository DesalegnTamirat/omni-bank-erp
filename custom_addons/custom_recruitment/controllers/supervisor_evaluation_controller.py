# -*- coding: utf-8 -*-

import logging
from odoo import http, _
from odoo.http import request

_logger = logging.getLogger(__name__)


class SupervisorEvaluationController(http.Controller):

    @http.route('/recruitment/supervisor_evaluation/<int:vacancy_id>', type='http', auth='user', website=False)
    def supervisor_evaluation(self, vacancy_id, candidate_id=None, **kw):
        """
        Direct landing route for supervisors to evaluate their subordinates for a vacancy.
        Pops up the supervisor.recommendation.wizard with the subordinate's transfer metrics
        using the rich Transfer Request Form layout.
        """
        vacancy = request.env['job.vacancy'].sudo().browse(vacancy_id)
        if not vacancy.exists():
            return request.not_found()

        if vacancy.scores_computed:
            ref_str = vacancy.reference or vacancy.job_title or _('Vacancy')
            return request.make_response(
                f"""<!DOCTYPE html>
                <html>
                <head>
                    <title>Supervisor Evaluation Closed</title>
                    <style>
                        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; background: #f8f9fa; }}
                        .card {{ background: white; padding: 40px; border-radius: 12px; box-shadow: 0 4px 20px rgba(0,0,0,0.08); max-width: 520px; text-align: center; }}
                        h2 {{ color: #541718; margin-top: 0; margin-bottom: 12px; }}
                        p {{ color: #555; font-size: 15px; line-height: 1.6; margin-bottom: 24px; }}
                        .btn {{ display: inline-block; padding: 10px 22px; background: #541718; color: white; border-radius: 6px; text-decoration: none; font-weight: 600; font-size: 14px; }}
                        .btn:hover {{ background: #3d1011; }}
                    </style>
                </head>
                <body>
                    <div class="card">
                        <h2>Evaluation Period Closed</h2>
                        <p>Candidate ranking and scores for <b>{ref_str}</b> have already been computed and finalized by HR.</p>
                        <a href="/web" class="btn">Return to Odoo</a>
                    </div>
                </body>
                </html>""",
                headers=[('Content-Type', 'text/html;charset=utf-8')]
            )

        user = request.env.user
        user_emp = user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)

        sel = vacancy._get_selected_recruitment_record()
        cands = request.env['new.internal.recruitment.selected.candidates']
        if sel and hasattr(sel, 'new_int_rec_sel'):
            cands = sel.new_int_rec_sel.filtered(lambda c: c.emp_name)
        elif hasattr(vacancy, 'new_int_rec_sel') and vacancy.new_int_rec_sel:
            cands = vacancy.new_int_rec_sel.filtered(lambda c: c.emp_name)

        is_hr = user.has_group('custom_recruitment.group_recruitment_officer') or user.has_group('custom_recruitment.group_recruitment_manager') or user.has_group('base.group_system')
        if not is_hr:
            if not user_emp:
                return request.make_response(
                    """<!DOCTYPE html><html><body style="font-family:sans-serif;text-align:center;padding:50px;">
                    <h3>No Linked Employee Profile</h3>
                    <p>Your user account is not linked to an employee profile. Please contact HR.</p>
                    <a href="/web" style="display:inline-block;padding:10px 20px;background:#541718;color:white;text-decoration:none;border-radius:4px;">Back to Home</a>
                    </body></html>""",
                    headers=[('Content-Type', 'text/html;charset=utf-8')]
                )
            cands = cands.filtered(
                lambda c: c.emp_name and (
                    (c.emp_name.parent_id and c.emp_name.parent_id.id == user_emp.id) or
                    (c.emp_name.coach_id and c.emp_name.coach_id.id == user_emp.id)
                )
            )

        if not cands:
            ref_str = vacancy.reference or vacancy.job_title or _('Vacancy')
            return request.make_response(
                f"""<!DOCTYPE html>
                <html>
                <head>
                    <title>Supervisor Evaluation</title>
                    <style>
                        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; background: #f8f9fa; }}
                        .card {{ background: white; padding: 40px; border-radius: 12px; box-shadow: 0 4px 20px rgba(0,0,0,0.08); max-width: 520px; text-align: center; }}
                        h2 {{ color: #541718; margin-top: 0; margin-bottom: 12px; }}
                        p {{ color: #555; font-size: 15px; line-height: 1.6; margin-bottom: 24px; }}
                        .btn {{ display: inline-block; padding: 10px 22px; background: #541718; color: white; border-radius: 6px; text-decoration: none; font-weight: 600; font-size: 14px; }}
                        .btn:hover {{ background: #3d1011; }}
                    </style>
                </head>
                <body>
                    <div class="card">
                        <h2>No Subordinates Pending Evaluation</h2>
                        <p>No candidates assigned to you as supervisor were found for <b>{ref_str}</b>, or their recommendation marks have already been submitted.</p>
                        <a href="/web" class="btn">Return to Odoo</a>
                    </div>
                </body>
                </html>""",
                headers=[('Content-Type', 'text/html;charset=utf-8')]
            )

        # Select target candidate
        target_cand_id = False
        if candidate_id:
            try:
                target_cand_id = int(candidate_id)
            except (ValueError, TypeError):
                pass
        elif kw.get('candidate_id'):
            try:
                target_cand_id = int(kw.get('candidate_id'))
            except (ValueError, TypeError):
                pass

        first_cand = cands.filtered(lambda c: c.id == target_cand_id) if target_cand_id else False
        if not first_cand:
            pending_cands = cands.filtered(lambda c: not c.supervisor_recommendation_score)
            first_cand = pending_cands[0] if pending_cands else cands[0]

        emp = first_cand.emp_name
        sup = emp.coach_id or emp.parent_id if emp else False
        prev_exp = first_cand.previous_experience or ((first_cand.banking_experience or 0.0) + (first_cand.non_banking_experience or 0.0))
        tot_exp = (first_cand.service_in_company or 0.0) + (prev_exp or 0.0)
        app_date = first_cand.application_date or (first_cand._find_application_date() if hasattr(first_cand, '_find_application_date') else False)

        wiz_vals = {
            'vacancy_id': vacancy.id,
            'selected_recruitment_id': sel.id if sel else False,
            'candidate_ids': [(6, 0, cands.ids)],
            'candidate_id': first_cand.id,
            'employee_id': emp.id if emp else False,
            'current_position': first_cand.emp_position or (emp.job_id.name if emp and emp.job_id else ''),
            'current_grade': first_cand.emp_grade or (emp.job_grade.grade_name if emp and emp.job_grade else ''),
            'current_work_unit': first_cand.current_work_unit or (emp.default_operating_unit_id.name if emp and emp.default_operating_unit_id else ''),
            'current_department': first_cand.current_department or (emp.department_id.name if emp and emp.department_id else ''),
            'service_in_current_position': first_cand.service_in_current_position or 0.0,
            'service_in_current_location': first_cand.service_in_current_location or 0.0,
            'service_in_company': first_cand.service_in_company or 0.0,
            'total_experience': tot_exp,
            'pms_score': first_cand.pms_score or 0.0,
            'job_position': vacancy.job_position.name if vacancy.job_position else (vacancy.job_title or ''),
            'requested_operating_unit': vacancy.operating_unit_id.name if vacancy.operating_unit_id else '',
            'vacancy_reference': vacancy.reference or '',
            'application_date': app_date,
            'supervisor_id': sup.id if sup else (user_emp.id if user_emp else False),
            'evaluator_user_id': user.id,
            'recommendation_score': first_cand.supervisor_recommendation_score or 0.0,
            'recommendation_remarks': first_cand.supervisor_remarks or '',
        }
        wiz = request.env['supervisor.recommendation.wizard'].sudo().create(wiz_vals)

        action = request.env.ref('custom_recruitment.action_supervisor_recommendation_wizard')
        return request.redirect(f'/odoo/action-{action.id}/{wiz.id}')

    @http.route('/recruitment/transfer_recommendation/<int:transfer_id>', type='http', auth='user', website=False)
    def transfer_recommendation(self, transfer_id, **kw):
        """
        Direct landing route for supervisors to evaluate a subordinate's transfer request.
        Pops up the transfer.recommendation.wizard with the subordinate's transfer request details.
        """
        req = request.env['employee.transfer.request'].sudo().browse(transfer_id)
        if not req.exists():
            return request.not_found()

        user = request.env.user
        user_emp = user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)

        is_hr = user.has_group('custom_recruitment.group_recruitment_officer') or user.has_group('custom_recruitment.group_recruitment_manager') or user.has_group('base.group_system')

        # Check authorization: user must be HR or the employee's coach/manager
        is_supervisor = False
        emp = req.employee_id
        if user_emp and emp:
            if (emp.coach_id and emp.coach_id.id == user_emp.id) or (emp.parent_id and emp.parent_id.id == user_emp.id):
                is_supervisor = True

        if not is_hr and not is_supervisor:
            return request.make_response(
                """<!DOCTYPE html><html><body style="font-family:sans-serif;text-align:center;padding:50px;">
                <h3 style="color:#541718;">Access Restricted</h3>
                <p>Only the direct supervisor (coach/manager) or HR may provide recommendation marks for this transfer request.</p>
                <a href="/web" style="display:inline-block;padding:10px 20px;background:#541718;color:white;text-decoration:none;border-radius:4px;">Back to Home</a>
                </body></html>""",
                headers=[('Content-Type', 'text/html;charset=utf-8')]
            )

        if req.state != 'under_review':
            ref_str = req.name or _('Transfer Request')
            return request.make_response(
                f"""<!DOCTYPE html>
                <html>
                <head>
                    <title>Recommendation Not Pending</title>
                    <style>
                        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; background: #f8f9fa; }}
                        .card {{ background: white; padding: 40px; border-radius: 12px; box-shadow: 0 4px 20px rgba(0,0,0,0.08); max-width: 520px; text-align: center; }}
                        h2 {{ color: #541718; margin-top: 0; margin-bottom: 12px; }}
                        p {{ color: #555; font-size: 15px; line-height: 1.6; margin-bottom: 24px; }}
                        .btn {{ display: inline-block; padding: 10px 22px; background: #541718; color: white; border-radius: 6px; text-decoration: none; font-weight: 600; font-size: 14px; }}
                        .btn:hover {{ background: #3d1011; }}
                    </style>
                </head>
                <body>
                    <div class="card">
                        <h2>Recommendation Not Pending</h2>
                        <p>Transfer request <b>{ref_str}</b> is currently in status <b>{req.state.replace('_', ' ').title()}</b> (must be Under Review to submit marks).</p>
                        <a href="/web" class="btn">Return to Odoo</a>
                    </div>
                </body>
                </html>""",
                headers=[('Content-Type', 'text/html;charset=utf-8')]
            )

        if getattr(req, 'is_supervisor_evaluated', False):
            ref_str = req.name or _('Transfer Request')
            return request.make_response(
                f"""<!DOCTYPE html>
                <html>
                <head>
                    <title>Recommendation Already Submitted</title>
                    <style>
                        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; background: #f8f9fa; }}
                        .card {{ background: white; padding: 40px; border-radius: 12px; box-shadow: 0 4px 20px rgba(0,0,0,0.08); max-width: 520px; text-align: center; }}
                        h2 {{ color: #541718; margin-top: 0; margin-bottom: 12px; }}
                        p {{ color: #555; font-size: 15px; line-height: 1.6; margin-bottom: 24px; }}
                        .btn {{ display: inline-block; padding: 10px 22px; background: #541718; color: white; border-radius: 6px; text-decoration: none; font-weight: 600; font-size: 14px; }}
                        .btn:hover {{ background: #3d1011; }}
                    </style>
                </head>
                <body>
                    <div class="card">
                        <h2>Recommendation Already Submitted</h2>
                        <p>Supervisor recommendation marks for <b>{ref_str}</b> have already been submitted ({req.supervisor_recommendation_score:.2f}%).</p>
                        <a href="/web" class="btn">Return to Odoo</a>
                    </div>
                </body>
                </html>""",
                headers=[('Content-Type', 'text/html;charset=utf-8')]
            )

        sup = emp.coach_id or emp.parent_id
        wiz_vals = {
            'transfer_request_id': req.id,
            'employee_id': emp.id if emp else False,
            'current_position': req.current_job_position_id.name if req.current_job_position_id else (emp.job_id.name if emp and emp.job_id else ''),
            'current_grade': req.current_job_grade_id.grade_name if req.current_job_grade_id else '',
            'current_work_unit': req.current_operating_unit_id.name if req.current_operating_unit_id else '',
            'current_department': req.department_id.name if req.department_id else '',
            'service_in_current_position': req.service_years_current_position or 0.0,
            'service_in_current_location': req.service_years_current_location or 0.0,
            'service_in_company': getattr(req, 'company_experience_years', False) or req.total_experience_years or 0.0,
            'total_experience': req.total_experience_years or 0.0,
            'pms_score': req.pms_score or 0.0,
            'requested_operating_unit': req.requested_operating_unit_id.name if req.requested_operating_unit_id else '',
            'alternate_location': req.alternate_location_preference_id.name if req.alternate_location_preference_id else '',
            'reason_for_transfer': req.reason_for_transfer or '',
            'supervisor_id': sup.id if sup else (user_emp.id if user_emp else False),
            'evaluator_user_id': user.id,
            'recommendation_score': req.supervisor_recommendation_score or 0.0,
            'recommendation_remarks': getattr(req, 'supervisor_remarks', '') or '',
        }
        wiz = request.env['transfer.recommendation.wizard'].sudo().create(wiz_vals)

        action = request.env.ref('custom_recruitment.action_transfer_recommendation_wizard')
        return request.redirect(f'/odoo/action-{action.id}/{wiz.id}')
