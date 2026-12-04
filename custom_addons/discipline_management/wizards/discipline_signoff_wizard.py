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
        ('committee_submit', 'Sign & Submit Committee Hearing Minutes'),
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
                emp = rec.case_id.employee_id
                emp_name = emp.name if emp else ''
                emp_id = (emp.identification_id or '') if emp else ''
                job = emp.job_id.name if emp and emp.job_id else ''
                ou = getattr(rec.case_id, 'operating_unit_id', False)
                dept_obj = getattr(rec.case_id, 'department_id', False)
                dept = ou.name if ou else (dept_obj.name if dept_obj else (emp.department_id.name if emp and emp.department_id else ''))
                citation = rec.case_id.legal_article_display or (rec.case_id.offense_id.name if rec.case_id.offense_id else '')
                p_type = rec.case_id.punishment_type
                p_name = dict(rec.case_id._fields['punishment_type'].selection).get(p_type, p_type) if p_type else ''
                if getattr(rec.case_id, 'penalty_percentage', 0) > 0:
                    p_name += f" ({rec.case_id.penalty_percentage}% Salary Deduction)"
                elif getattr(rec.case_id, 'fine_days', 0) > 0:
                    p_name += f" ({int(rec.case_id.fine_days)} Days Salary Fine)"
                sanction = p_name

            elif rec.attendance_case_id:
                emp = rec.attendance_case_id.employee_id
                emp_name = emp.name if emp else ''
                emp_id = (emp.identification_id or '') if emp else ''
                job = emp.job_id.name if emp and emp.job_id else ''
                ou = getattr(rec.attendance_case_id, 'operating_unit_id', False)
                dept_obj = getattr(rec.attendance_case_id, 'department_id', False)
                dept = ou.name if ou else (dept_obj.name if dept_obj else (emp.department_id.name if emp and emp.department_id else ''))
                citation = getattr(rec.attendance_case_id, 'legal_article_display', '') or (rec.attendance_case_id.offense_id.name if getattr(rec.attendance_case_id, 'offense_id', False) else '')
                if hasattr(rec.attendance_case_id, 'get_punishment_display_text_amharic') and getattr(rec.attendance_case_id, 'notice_language', '') != 'english':
                    sanction = rec.attendance_case_id.get_punishment_display_text_amharic()
                elif rec.attendance_case_id.punishment_type:
                    sanction = dict(rec.attendance_case_id._fields['punishment_type'].selection).get(rec.attendance_case_id.punishment_type, rec.attendance_case_id.punishment_type)

            elif rec.appeal_id:
                emp = rec.appeal_id.employee_id
                emp_name = emp.name if emp else ''
                emp_id = (emp.identification_id or '') if emp else ''
                job = emp.job_id.name if emp and emp.job_id else ''
                ou = getattr(rec.appeal_id, 'case_operating_unit_id', False)
                dept = ou.name if ou else (emp.department_id.name if emp and emp.department_id else '')
                citation = getattr(rec.appeal_id, 'case_legal_article_display', '') or (rec.appeal_id.original_offense_id.name if getattr(rec.appeal_id, 'original_offense_id', False) else '')
                verdict = getattr(rec.appeal_id, 'decision_outcome', False)
                outcome_label = dict(rec.appeal_id._fields['decision_outcome'].selection).get(verdict, verdict) if verdict and 'decision_outcome' in rec.appeal_id._fields else 'Appeal Determination'
                sanction = f"Appeal Outcome: {outcome_label}"

            elif rec.committee_meeting_id:
                case = rec.committee_meeting_id.case_id
                emp = case.employee_id if case else getattr(rec.committee_meeting_id, 'employee_id', False)
                emp_name = emp.name if emp else ''
                emp_id = (emp.identification_id or '') if emp else ''
                job = emp.job_id.name if emp and emp.job_id else ''
                ou = getattr(case, 'operating_unit_id', False) if case else False
                dept_obj = getattr(rec.committee_meeting_id, 'department_id', False)
                dept = ou.name if ou else (dept_obj.name if dept_obj else (emp.department_id.name if emp and emp.department_id else ''))
                citation = getattr(case, 'legal_article_display', '') or (rec.committee_meeting_id.offense_id.name if getattr(rec.committee_meeting_id, 'offense_id', False) else '')
                penalty_type = getattr(rec.committee_meeting_id, 'recommended_penalty_type', False)
                sanction = getattr(rec.committee_meeting_id, 'final_recommendation', '') or (dict(rec.committee_meeting_id._fields['recommended_penalty_type'].selection).get(penalty_type, penalty_type) if penalty_type and 'recommended_penalty_type' in rec.committee_meeting_id._fields else 'Committee Recommendation')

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
        if not sig and hasattr(user, 'employee_id') and user.employee_id:
            if getattr(user.employee_id, 'digital_signature', False):
                sig = user.employee_id.digital_signature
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

        # Persist signature to profile automatically for future one-click approvals
        if hasattr(user, 'save_effective_digital_signature'):
            try:
                user.save_effective_digital_signature(self.signature)
            except Exception:
                pass

        # Compute SHA-256 signature hash for cryptographic audit trail
        sig_hash = hashlib.sha256(self.signature).hexdigest()
        now_ts = fields.Datetime.now()
        config_lang = self.env['ir.config_parameter'].sudo().get_param('discipline.default_notice_language', 'amharic')

        # ---------------------------------------------------------------------
        # Scenario 1: Formal Disciplinary Case Enforcement
        # ---------------------------------------------------------------------
        if self.action_type == 'case_enforce' and self.case_id:
            case = self.case_id
            eff_lang = config_lang or case.notice_language or 'amharic'
            case.write({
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
            write_vals = {}
            if 'reviewer_signature' in app._fields:
                write_vals['reviewer_signature'] = self.signature
            if 'reviewer_id' in app._fields:
                write_vals['reviewer_id'] = user.id
            if 'review_date' in app._fields:
                write_vals['review_date'] = fields.Date.context_today(self)
            if write_vals:
                app.write(write_vals)
            if hasattr(app, 'action_confirm_decision'):
                return app.action_confirm_decision()
            return {'type': 'ir.actions.act_window_close'}

        # ---------------------------------------------------------------------
        # Scenario 5: Committee Hearing Minutes Sign-off
        # ---------------------------------------------------------------------
        elif self.action_type == 'committee_submit' and self.committee_meeting_id:
            m = self.committee_meeting_id
            if 'chair_signature' in m._fields:
                m.chair_signature = self.signature
            m.message_post(body=Markup(_("<strong>✍️ Committee Minutes Digitally Signed by %s:</strong><br/>Verification Hash: %s") % (user.name, sig_hash[:16])))
            if hasattr(m, 'action_submit_to_chair'):
                return m.action_submit_to_chair()
            return {'type': 'ir.actions.act_window_close'}

        return {'type': 'ir.actions.act_window_close'}
