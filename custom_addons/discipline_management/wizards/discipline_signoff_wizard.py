# -*- coding: utf-8 -*-
import base64
import hashlib
from markupsafe import Markup
from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError


class DisciplineSignoffWizard(models.TransientModel):
    _name = 'discipline.signoff.wizard'
    _description = 'Universal Disciplinary Digital Sign-Off & Enforcement Wizard'

    action_type = fields.Selection([
        ('case_enforce', 'Enforce Disciplinary Case'),
        ('attendance_enforce', 'Enforce Attendance Sanction (Coach/Director)'),
        ('attendance_dismissal', 'Enforce Attendance Dismissal (POMD Director)'),
        ('appeal_determine', 'Finalize & Enforce Appeal Verdict'),
        ('committee_submit', 'Sign & Submit Committee Recommendation to CEO'),
        ('committee_enforce', 'Sign & Enforce Committee Resolution'),
    ], string='Action Context', required=True, default='case_enforce')

    case_id = fields.Many2one('discipline.case', string='Disciplinary Case')
    attendance_case_id = fields.Many2one('discipline.attendance.case', string='Attendance Case')
    appeal_id = fields.Many2one('discipline.appeal', string='Appeal Case')
    committee_meeting_id = fields.Many2one('discipline.committee.meeting', string='Committee Meeting')

    # Target summary displays
    employee_name = fields.Char(string='Subject Employee', compute='_compute_summary_fields')
    employee_id_num = fields.Char(string='Staff ID', compute='_compute_summary_fields')
    job_title = fields.Char(string='Job Position', compute='_compute_summary_fields')
    department_name = fields.Char(string='Operating Unit / Branch', compute='_compute_summary_fields')
    legal_citation = fields.Char(string='Governing Legal Provision', compute='_compute_summary_fields')
    prescribed_sanction = fields.Char(string='Prescribed Disciplinary Measure', compute='_compute_summary_fields')

    # Digital Signature fields
    signature = fields.Binary(string='Digital Signature / ማረጋገጫ ፊርማ')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        # Signature starts empty by default; loaded only when the user clicks 'Load My Saved Signature'
        return res

    @api.depends('case_id', 'attendance_case_id', 'appeal_id', 'committee_meeting_id', 'action_type')
    def _compute_summary_fields(self):
        for rec in self:
            emp_name = ''
            emp_id = ''
            job = ''
            dept = ''
            citation = ''
            sanction = ''

            if rec.case_id:
                case_sudo = rec.case_id.sudo()
                emp = case_sudo.employee_id.sudo() if case_sudo.employee_id else False
                emp_name = emp.name if emp else ''
                emp_id = (emp.identification_id or '') if emp else ''
                job = emp.job_id.name if emp and emp.job_id else ''
                ou = getattr(case_sudo, 'operating_unit_id', False)
                dept_obj = getattr(case_sudo, 'department_id', False)
                dept = ou.name if ou else (dept_obj.name if dept_obj else (emp.department_id.name if emp and emp.department_id else ''))
                citation = case_sudo.legal_article_display or (case_sudo.offense_id.name if case_sudo.offense_id else '')
                p_type = case_sudo.punishment_type
                p_name = dict(case_sudo._fields['punishment_type'].selection).get(p_type, p_type) if p_type else ''
                if getattr(case_sudo, 'penalty_percentage', 0) > 0:
                    p_name += f" ({case_sudo.penalty_percentage}% Salary Deduction)"
                elif getattr(case_sudo, 'fine_days', 0) > 0:
                    p_name += f" ({int(case_sudo.fine_days)} Days Salary Fine)"
                sanction = p_name

            elif rec.attendance_case_id:
                att_sudo = rec.attendance_case_id.sudo()
                emp = att_sudo.employee_id.sudo() if att_sudo.employee_id else False
                emp_name = emp.name if emp else ''
                emp_id = (emp.identification_id or '') if emp else ''
                job = emp.job_id.name if emp and emp.job_id else ''
                ou = getattr(att_sudo, 'operating_unit_id', False)
                dept_obj = getattr(att_sudo, 'department_id', False)
                dept = ou.name if ou else (dept_obj.name if dept_obj else (emp.department_id.name if emp and emp.department_id else ''))
                citation = getattr(att_sudo, 'legal_article_display', '') or (att_sudo.offense_id.name if getattr(att_sudo, 'offense_id', False) else '')
                if hasattr(att_sudo, 'get_punishment_display_text_amharic') and getattr(att_sudo, 'notice_language', '') != 'english':
                    sanction = att_sudo.get_punishment_display_text_amharic()
                elif att_sudo.punishment_type:
                    sanction = dict(att_sudo._fields['punishment_type'].selection).get(att_sudo.punishment_type, att_sudo.punishment_type)

            elif rec.appeal_id:
                app_sudo = rec.appeal_id.sudo()
                emp = app_sudo.employee_id.sudo() if app_sudo.employee_id else False
                emp_name = emp.name if emp else ''
                emp_id = (emp.identification_id or '') if emp else ''
                job = emp.job_id.name if emp and emp.job_id else ''
                ou = getattr(app_sudo, 'case_operating_unit_id', False)
                dept = ou.name if ou else (emp.department_id.name if emp and emp.department_id else '')
                citation = getattr(app_sudo, 'case_legal_article_display', '') or (app_sudo.original_offense_id.name if getattr(app_sudo, 'original_offense_id', False) else '')
                verdict = getattr(app_sudo, 'decision_outcome', False)
                outcome_label = dict(app_sudo._fields['decision_outcome'].selection).get(verdict, verdict) if verdict and 'decision_outcome' in app_sudo._fields else 'Appeal Determination'
                if verdict == 'upheld':
                    orig_p = getattr(app_sudo, 'original_punishment_type', '')
                    orig_p_label = dict(app_sudo.case_id._fields['punishment_type'].selection).get(orig_p, orig_p) if (app_sudo.case_id and orig_p) else ''
                    sanction = f"UPHELD: {orig_p_label or 'Original Sanction Confirmed'}"
                elif verdict == 'overturned':
                    sanction = "OVERTURNED: Sanction Revoked & Employee Exonerated"
                elif verdict == 'penalty_reduced':
                    rev_p = getattr(app_sudo, 'revised_punishment_type', '')
                    rev_p_label = dict(app_sudo._fields['revised_punishment_type'].selection).get(rev_p, rev_p) if rev_p else 'Reduced Penalty'
                    details = []
                    if getattr(app_sudo, 'revised_penalty_percentage', 0) > 0:
                        details.append(f"{app_sudo.revised_penalty_percentage}% Deduction")
                    if getattr(app_sudo, 'revised_fine_days', 0) > 0:
                        details.append(f"{int(app_sudo.revised_fine_days)} Days Fine")
                    sanction = f"REDUCED: {rev_p_label}" + (f" ({', '.join(details)})" if details else '')
                else:
                    sanction = f"Appeal Outcome: {outcome_label}"

            elif rec.committee_meeting_id:
                dcm_sudo = rec.committee_meeting_id.sudo()
                case = dcm_sudo.case_id.sudo() if dcm_sudo.case_id else False
                emp = case.employee_id.sudo() if (case and case.employee_id) else (dcm_sudo.employee_id.sudo() if getattr(dcm_sudo, 'employee_id', False) else False)
                emp_name = emp.name if emp else ''
                emp_id = (emp.identification_id or '') if emp else ''
                job = emp.job_id.name if emp and emp.job_id else ''
                ou = getattr(case, 'operating_unit_id', False) if case else False
                dept_obj = getattr(dcm_sudo, 'department_id', False)
                dept = ou.name if ou else (dept_obj.name if dept_obj else (emp.department_id.name if emp and emp.department_id else ''))
                citation = getattr(case, 'legal_article_display', '') or (dcm_sudo.offense_id.name if getattr(dcm_sudo, 'offense_id', False) else '')
                penalty_type = getattr(dcm_sudo, 'recommended_penalty_type', False)
                sanction = getattr(dcm_sudo, 'final_recommendation', '') or (dict(dcm_sudo._fields['recommended_penalty_type'].selection).get(penalty_type, penalty_type) if penalty_type and 'recommended_penalty_type' in dcm_sudo._fields else 'Committee Recommendation')

            rec.employee_name = emp_name
            rec.employee_id_num = emp_id
            rec.job_title = job
            rec.department_name = dept
            rec.legal_citation = citation
            rec.prescribed_sanction = sanction

    def action_load_saved_signature(self):
        """Allows user to manually load their master digital signature from profile onto canvas."""
        self.ensure_one()
        user = self.env.user
        sig = False
        if hasattr(user, 'get_effective_digital_signature'):
            sig = user.get_effective_digital_signature()
        if not sig and hasattr(user, 'employee_id') and user.sudo().employee_id:
            if getattr(user.sudo().employee_id, 'digital_signature', False):
                sig = user.sudo().employee_id.digital_signature
        if not sig:
            # Check previously signed cases
            prev = self.env['discipline.case'].sudo().search([
                ('signatory_signature', '!=', False),
                '|', ('initiator_id', '=', user.id), ('signatory_id', '=', user.id)
            ], order='id desc', limit=1)
            if prev and prev.signatory_signature:
                sig = prev.signatory_signature

        if not sig:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('No Saved Signature Found'),
                    'message': _('No saved signature exists on your profile. Please draw your signature directly on the canvas.'),
                    'type': 'warning',
                    'sticky': False,
                }
            }

        self.signature = sig
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'discipline.signoff.wizard',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': self.env.context,
        }

    def action_confirm_signoff(self):
        """Validates signature and executes final decision on target record."""
        self.ensure_one()
        if not self.signature or len(self.signature) < 50:
            raise UserError(_("Mandatory Digital Signature Required: Please draw or load your digital signature before confirming."))

        user = self.env.user
        is_admin = user.has_group('discipline_management.group_discipline_admin') or user.has_group('base.group_system')

        # Compute SHA-256 signature hash for cryptographic audit trail
        sig_hash = hashlib.sha256(self.signature).hexdigest()
        now_ts = fields.Datetime.now()
        config_lang = self.env['ir.config_parameter'].sudo().get_param('discipline.default_notice_language', 'amharic')

        # ---------------------------------------------------------------------
        # Scenario 1: Formal Disciplinary Case Enforcement
        # ---------------------------------------------------------------------
        if self.action_type == 'case_enforce' and self.case_id:
            case = self.case_id
            if not self.env.su and not is_admin and not case.can_user_sign_notice:
                raise UserError(_('Access Restriction: You are not authorized to sign and enforce this disciplinary case.'))
            if hasattr(user, 'save_effective_digital_signature'):
                try:
                    user.save_effective_digital_signature(self.signature)
                except Exception:
                    pass
            eff_lang = config_lang or case.notice_language or 'amharic'
            case.with_context(force_write=True).write({
                'signatory_signature': self.signature,
                'signatory_id': user.id,
                'approver_id': user.id,
                'digital_signature_hash': sig_hash,
                'signature_timestamp': now_ts,
                'notice_language': eff_lang,
            })
            return case.action_approve_and_enforce()

        # ---------------------------------------------------------------------
        # Scenario 2: Attendance Disciplinary Sanction Enforcement
        # ---------------------------------------------------------------------
        elif self.action_type == 'attendance_enforce' and self.attendance_case_id:
            att = self.attendance_case_id
            if not self.env.su and (att.is_case_employee or not (att.can_coach_act or att.is_case_director or att.is_pomd_or_admin)):
                raise UserError(_('Authority Restriction: You are not authorized to enforce this attendance disciplinary case.'))
            if att.state not in ('coach_review', 'director_review'):
                raise UserError(_('Only pending attendance cases can be enforced.'))
            if hasattr(user, 'save_effective_digital_signature'):
                try:
                    user.save_effective_digital_signature(self.signature)
                except Exception:
                    pass
            eff_lang = config_lang or att.notice_language or 'amharic'
            att.write({
                'signatory_signature': self.signature,
                'signatory_id': user.employee_id.id if user.employee_id else att.signatory_id.id,
                'notice_language': eff_lang,
            })
            att._execute_coach_enforce(signature=self.signature)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Disciplinary Action Enforced'),
                    'message': _('Sanction successfully enforced with digital signature and official letter dispatched.'),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.act_window_close'},
                }
            }

        # ---------------------------------------------------------------------
        # Scenario 3: Attendance Dismissal Enforcement (POMD Director)
        # ---------------------------------------------------------------------
        elif self.action_type == 'attendance_dismissal' and self.attendance_case_id:
            att = self.attendance_case_id
            if not self.env.su and (att.is_case_employee or not att.is_pomd_or_admin):
                raise UserError(_('Authority Restriction: Only POMD or HR Administration can enforce attendance dismissal.'))
            if att.state != 'pomd_review':
                raise UserError(_('Attendance dismissal can only be enforced in Pending POMD Review stage.'))
            if hasattr(user, 'save_effective_digital_signature'):
                try:
                    user.save_effective_digital_signature(self.signature)
                except Exception:
                    pass
            eff_lang = config_lang or att.notice_language or 'amharic'
            att.write({
                'signatory_signature': self.signature,
                'signatory_id': user.employee_id.id if user.employee_id else att.signatory_id.id,
                'notice_language': eff_lang,
            })
            att.action_pomd_enforce_dismissal()
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Dismissal Enforced'),
                    'message': _('Employment termination enforced with digital signature and notice dispatched.'),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.act_window_close'},
                }
            }

        # ---------------------------------------------------------------------
        # Scenario 4: Appeal Verdict Determination
        # ---------------------------------------------------------------------
        elif self.action_type == 'appeal_determine' and self.appeal_id:
            app = self.appeal_id
            ceo_user = self.env['hr.employee'].sudo().get_ceo_user()
            is_ceo_user = bool((ceo_user and user.id == ceo_user.id) or user.has_group('discipline_management.group_discipline_ceo'))
            if app.state not in ('under_review', 'committee_review'):
                raise UserError(_('Stage Restriction: Appeal decision can only be signed while the appeal is Under Review or in Committee Review.'))
            if not self.env.su and not is_admin and not app.can_user_review_current_stage and not (app.appeal_target_authority == 'ceo' and is_ceo_user):
                raise UserError(_('Authority Restriction: You are not authorized to sign and determine this appeal.'))
            if hasattr(user, 'save_effective_digital_signature'):
                try:
                    user.save_effective_digital_signature(self.signature)
                except Exception:
                    pass
            write_vals = {}
            if 'reviewer_signature' in app._fields:
                write_vals['reviewer_signature'] = self.signature
            if 'reviewer_id' in app._fields:
                write_vals['reviewer_id'] = user.id
            if 'review_date' in app._fields:
                write_vals['review_date'] = fields.Date.context_today(self)
            if write_vals:
                app.with_context(force_write=True).write(write_vals)
            if hasattr(app, 'action_confirm_decision'):
                return app.action_confirm_decision()
            return {'type': 'ir.actions.act_window_close'}

        # ---------------------------------------------------------------------
        # Scenario 5: Committee Hearing Recommendation Sign-off & Submission to CEO
        # ---------------------------------------------------------------------
        elif self.action_type == 'committee_submit' and self.committee_meeting_id:
            m = self.committee_meeting_id
            m._validate_chair_action_prerequisites()
            if hasattr(user, 'save_effective_digital_signature'):
                try:
                    user.save_effective_digital_signature(self.signature)
                except Exception:
                    pass
            if 'chair_signature' in m._fields:
                m.with_context(force_write=True).write({'chair_signature': self.signature})
            m.message_post(body=Markup(_("<strong>✍️ Committee Recommendation Digitally Signed by %s:</strong><br/>Verification Hash: %s") % (user.name, sig_hash[:16])))
            if hasattr(m, 'action_conclude_and_submit_recommendation'):
                m.action_conclude_and_submit_recommendation()
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Submitted to CEO'),
                    'message': _('Committee recommendation digitally signed and submitted to the CEO for final approval.'),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

        # ---------------------------------------------------------------------
        # Scenario 6: Committee Resolution Sign-off & Direct Enforcement
        # ---------------------------------------------------------------------
        elif self.action_type == 'committee_enforce' and self.committee_meeting_id:
            m = self.committee_meeting_id
            m._validate_chair_action_prerequisites()
            if hasattr(user, 'save_effective_digital_signature'):
                try:
                    user.save_effective_digital_signature(self.signature)
                except Exception:
                    pass
            if 'chair_signature' in m._fields:
                m.with_context(force_write=True).write({'chair_signature': self.signature})
            m.message_post(body=Markup(_("<strong>✍️ Committee Resolution Digitally Signed by %s:</strong><br/>Verification Hash: %s") % (user.name, sig_hash[:16])))
            if hasattr(m, '_execute_chair_enforce_and_notify_ceo'):
                m._execute_chair_enforce_and_notify_ceo()
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Committee Decision Enforced'),
                    'message': _('Committee resolution digitally signed, enforced, and CEO notified.'),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

        raise UserError(_('Invalid sign-off target or action type.'))
