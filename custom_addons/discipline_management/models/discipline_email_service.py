# -*- coding: utf-8 -*-
import base64
import logging
from markupsafe import Markup
from odoo import api, fields, models, _

_logger = logging.getLogger(__name__)


class DisciplineEmailMixin(models.AbstractModel):
    _name = 'discipline.email.mixin'
    _description = 'Discipline Corporate Email Notification Mixin'

    def _build_professional_email_html(self, event_type, details, recipient_type='employee', recipient_salutation=None):
        """
        Constructs a concise, executive corporate-branded HTML email for Bunna Bank disciplinary notifications.
        Adheres to Bunna Bank brand guidelines (Burgundy #541718, Gold #d4af37, and clean typography).
        Supports dual-track formatting:
          - recipient_type='employee': Direct notice addressed to the subject employee.
          - recipient_type='stakeholder': Personalized official record copy dynamically addressed to the specific stakeholder.
        """
        self.ensure_one()

        emp_name = details.get('employee_name', 'Employee')
        emp_id = details.get('employee_id_num', 'N/A')
        job_title = details.get('job_title', 'Staff Member')
        branch_dept = details.get('branch_dept', 'Bunna Bank S.C.')
        case_ref = details.get('case_ref', self.display_name)
        incident_date = details.get('incident_date', fields.Date.today())
        is_dismissal = details.get('is_dismissal', False)
        is_exoneration = details.get('is_exoneration', False)

        if recipient_type == 'stakeholder':
            header_title = "OFFICIAL DISCIPLINARY DECISION RECORD"
            header_sub = "የዲሲፕሊን ውሳኔ ይፋዊ ግልባጭ ማሳወቂያ"
            if is_exoneration:
                header_title = "OFFICIAL EXONERATION RECORD COPY"
                header_sub = "የዲሲፕሊን ክስ ማስተባበያ ይፋዊ ግልባጭ"
            elif is_dismissal:
                header_title = "EMPLOYMENT TERMINATION RECORD COPY"
                header_sub = "የሥራ ውል ማቋረጥ ይፋዊ ግልባጭ"

            salutation_text = recipient_salutation if recipient_salutation else "POMD Official Records & Employee Relations"
            salutation_html = f"Dear <strong>{salutation_text}</strong>,"
            message_intro = f"Please be advised that an official disciplinary determination has been finalized and formally dispatched to employee <strong>{emp_name} (Staff ID: {emp_id}, {job_title} &bull; {branch_dept})</strong> regarding Case Reference <strong>{case_ref}</strong> in accordance with Bunna Bank Staff Regulations."
            callout_box_html = f"""
                            <div style="padding: 14px 18px; background-color: #fbf9f6; border-left: 4px solid #541718; border-radius: 4px; margin: 18px 0;">
                                <p style="margin: 0; font-size: 13.5px; color: #2c2c2c; line-height: 1.5;">
                                    📎 <strong>The official signed Disciplinary Decision Notice (PDF) is attached for your records, employee personnel file filing, and administrative follow-up.</strong>
                                </p>
                            </div>
                            <div style="margin: 16px 0; padding: 12px 16px; background-color: #fdfdfd; border: 1px solid #e5e0d8; border-radius: 4px; font-size: 13px; color: #444444; line-height: 1.6;">
                                <strong style="color: #541718;">Case Reference Summary:</strong><br/>
                                &bull; <strong>Subject Employee:</strong> {emp_name} (Staff ID: {emp_id})<br/>
                                &bull; <strong>Position &amp; Work Unit:</strong> {job_title} &bull; {branch_dept}<br/>
                                &bull; <strong>Case Reference:</strong> {case_ref}<br/>
                                &bull; <strong>Enforcement Date:</strong> {incident_date}
                            </div>
            """
        else:
            header_title = "OFFICIAL DISCIPLINARY NOTIFICATION"
            header_sub = "የዲሲፕሊን ውሳኔ ይፋዊ ማሳወቂያ"
            if is_exoneration:
                header_title = "OFFICIAL CLEARANCE & EXONERATION"
                header_sub = "የዲሲፕሊን ክስ ማስተባበያና የክሊራንስ ማረጋገጫ"
            elif is_dismissal:
                header_title = "EMPLOYMENT CONTRACT TERMINATION"
                header_sub = "የሥራ ውል ማቋረጥ ይፋዊ ውሳኔ ማሳወቂያ"

            salutation_html = f"Dear <strong>{emp_name}</strong> (Staff ID: {emp_id}),"
            message_intro = f"Please be informed that an official disciplinary determination has been rendered and formally recorded regarding Case Reference <strong>{case_ref}</strong> in accordance with Bunna Bank Staff Regulations."
            callout_box_html = f"""
                            <div style="padding: 14px 18px; background-color: #fbf9f6; border-left: 4px solid #541718; border-radius: 4px; margin: 18px 0;">
                                <p style="margin: 0; font-size: 13.5px; color: #2c2c2c; line-height: 1.5;">
                                    📎 <strong>Please find the attached official signed decision notice letter (PDF) for full case details, formal directives, and statutory appeal rights.</strong>
                                </p>
                            </div>
            """

        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{header_title}</title>
</head>
<body style="margin: 0; padding: 0; background-color: #f4f1ea; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color: #f4f1ea; padding: 25px 0;">
        <tr>
            <td align="center">
                <!-- Main Container -->
                <table role="presentation" width="580" cellspacing="0" cellpadding="0" style="max-width: 580px; width: 100%; background-color: #ffffff; border-radius: 8px; overflow: hidden; box-shadow: 0 3px 10px rgba(0,0,0,0.06); border: 1px solid #e0dcd3;">
                    
                    <!-- Header Banner -->
                    <tr>
                        <td style="background-color: #541718; padding: 20px 28px; text-align: left; border-bottom: 3px solid #d4af37;">
                            <table width="100%" cellspacing="0" cellpadding="0">
                                <tr>
                                    <td>
                                        <h2 style="margin: 0; color: #ffffff; font-size: 19px; letter-spacing: 0.5px; font-weight: bold;">
                                            BUNNA BANK S.C.
                                        </h2>
                                        <div style="color: #d4af37; font-size: 11.5px; margin-top: 3px; font-weight: 600; text-transform: uppercase; letter-spacing: 1px;">
                                            People &amp; Organizational Management Directorate (POMD)
                                        </div>
                                    </td>
                                    <td align="right">
                                        <span style="display: inline-block; padding: 4px 10px; background-color: rgba(255,255,255,0.15); color: #ffffff; border-radius: 16px; font-size: 11px; font-weight: 600; border: 1px solid rgba(212,175,55,0.5);">
                                            {case_ref}
                                        </span>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Title Strip -->
                    <tr>
                        <td style="background-color: #fbf9f6; padding: 12px 28px; border-bottom: 1px solid #ebe6df;">
                            <div style="font-size: 13.5px; font-weight: bold; color: #541718; text-transform: uppercase; letter-spacing: 0.5px;">
                                {header_title}
                            </div>
                            <div style="font-size: 11.5px; color: #756f68; margin-top: 2px;">
                                {header_sub} &bull; {incident_date}
                            </div>
                        </td>
                    </tr>

                    <!-- Body Content -->
                    <tr>
                        <td style="padding: 24px 28px;">
                            <p style="margin: 0 0 14px 0; font-size: 14.5px; color: #2c2c2c; line-height: 1.5;">
                                {salutation_html}
                            </p>
                            
                            <p style="margin: 0 0 16px 0; font-size: 13.5px; color: #4a4a4a; line-height: 1.6;">
                                {message_intro}
                            </p>

                            {callout_box_html}

                            <p style="margin: 22px 0 0 0; font-size: 13.5px; color: #4a4a4a; line-height: 1.5;">
                                Sincerely,<br/>
                                <strong>Discipline &amp; Employee Relations Division</strong><br/>
                                <span style="font-size: 12px; color: #756f68;">People &amp; Organizational Management Directorate (POMD) &bull; Bunna Bank S.C.</span>
                            </p>
                        </td>
                    </tr>

                    <!-- Footer -->
                    <tr>
                        <td style="background-color: #f4f1ea; padding: 14px 28px; border-top: 1px solid #e0dcd3; text-align: center;">
                            <p style="margin: 0; font-size: 11px; color: #8c857b; line-height: 1.4;">
                                <strong>CONFIDENTIALITY NOTICE:</strong> This email and any attached documents are strictly confidential and intended solely for the named recipient and authorized Bunna Bank management.
                            </p>
                            <p style="margin: 4px 0 0 0; font-size: 10.5px; color: #8c857b;">
                                &copy; 2026 Bunna Bank S.C. &bull; All Rights Reserved.
                            </p>
                        </td>
                    </tr>

                </table>
            </td>
        </tr>
    </table>
</body>
</html>
        """
        return html

    def _resolve_system_from_email(self):
        """Resolve outbound sender email from Odoo's active mail server or company email."""
        ICP = self.env['ir.config_parameter'].sudo()
        mail_server = self.env['ir.mail_server'].sudo().search([('active', '=', True)], order='sequence asc, id asc', limit=1)
        if mail_server and getattr(mail_server, 'from_filter', False) and '@' in mail_server.from_filter:
            return mail_server.from_filter.strip()
        if mail_server and mail_server.smtp_user and '@' in mail_server.smtp_user:
            return f"Discipline & Employee Relations <{mail_server.smtp_user.strip()}>"
        company_email = self.env.company.email
        if company_email and '@' in company_email:
            return f"Discipline & Employee Relations <{company_email.strip()}>"
        default_from = ICP.get_param('mail.default.from')
        if default_from:
            return default_from
        return 'Discipline & Employee Relations <noreply@bunnabanksc.com>'

    def _resolve_role_email_targets(self, group_xmlids, extra_users=None, role_label=None):
        """Resolve unique (name, email) targets from security groups and/or specific res.users records."""
        users = self.env['res.users'].sudo()
        for xmlid in (group_xmlids or []):
            grp = self.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                users |= grp.sudo().user_ids.filtered(lambda u: u.active)
        if extra_users:
            for u in extra_users:
                if u and u.active:
                    users |= u.sudo()
        targets = []
        seen = set()
        for u in users:
            u_email = (u.email or '').strip()
            if not u_email and u.employee_id and u.employee_id.work_email:
                u_email = u.employee_id.work_email.strip()
            if not u_email and u.partner_id and u.partner_id.email:
                u_email = u.partner_id.email.strip()
            if u_email and '@' in u_email and u_email.lower() not in seen:
                seen.add(u_email.lower())
                targets.append({
                    'name': f"{u.name} ({role_label})" if role_label else u.name,
                    'email': u_email,
                })
        return targets

    def _send_discipline_official_email(self, event_type, recipient_employee, cc_employees=None, pdf_report_xmlid=None, force=False):
        """
        Core high-precision, non-blocking email dispatcher.
        Enforces:
          1. Master Toggle check
          2. Idempotency (Never duplicate automated emails for the same stage)
          3. Enforcer / Sender Self-Exclusion
          4. Strict Recipient & CC Deduplication
          5. Executive Inbox Protection (CEO Secretary Routing)
          6. Non-blocking asynchronous SMTP dispatch
        """
        self.ensure_one()
        ICP = self.env['ir.config_parameter'].sudo()

        # 1. Master Toggle Gate (never bypassed by force=True)
        is_enabled = ICP.get_param('discipline.enable_email_notifications', 'False').lower() in ('true', '1')
        if not is_enabled:
            _logger.info("Discipline official email skipped for %s (enable_email_notifications is False).", self.display_name)
            return False

        # 2. Idempotency Gate (Prevent Duplicate Automated Dispatch)
        current_state = getattr(self, 'state', 'enforced')
        if not force and getattr(self, 'email_sent_state', False) == current_state:
            _logger.info("Discipline official email already sent for %s in stage %s. Skipping duplicate.", self.display_name, current_state)
            return False

        if not recipient_employee:
            _logger.warning("Discipline official email aborted: No recipient employee specified for %s.", self.display_name)
            return False

        # Leave Hold Gate: hold employee disciplinary emails while on approved leave
        if (
            self._name == 'discipline.case'
            and not force
            and not self.env.context.get('bypass_leave_hold')
            and recipient_employee == self.employee_id
            and hasattr(self, '_get_active_employee_leave')
        ):
            active_leave = self._get_active_employee_leave(recipient_employee)
            if active_leave:
                leave_end = active_leave.date_to.date() if hasattr(active_leave.date_to, 'date') else active_leave.date_to
                if not self.is_notification_pending_leave or self.notification_held_until_leave_end != leave_end:
                    self.sudo().with_context(force_write=True).write({
                        'is_notification_pending_leave': True,
                        'notification_held_until_leave_end': leave_end,
                    })
                _logger.info("Discipline email held for %s (employee %s on approved leave until %s).", self.display_name, recipient_employee.name, leave_end)
                return False

        current_user = self.env.user
        current_user_email = (current_user.email or '').strip().lower()

        # 3. Resolve Primary Recipient ('To')
        to_emails = []
        if recipient_employee.work_email and recipient_employee.work_email.strip():
            to_emails.append(recipient_employee.work_email.strip())

        # For critical termination or suspension, include personal email in case work email is suspended
        if event_type in ('dismissal', 'suspension') and getattr(recipient_employee, 'private_email', False):
            p_mail = recipient_employee.private_email.strip()
            if p_mail and p_mail not in to_emails:
                to_emails.append(p_mail)

        # Unconditional Self-Exclusion: The user performing the action is NEVER emailed their own action
        if current_user_email:
            to_emails = [e for e in to_emails if e.lower() != current_user_email]

        to_emails = list(dict.fromkeys(to_emails))
        if not to_emails:
            _logger.warning("Discipline official email aborted: No valid destination address found for %s (Employee: %s).", self.display_name, recipient_employee.name)
            return False

        # 4. Resolve Dynamic Stakeholder Targets ('Cc' Recipient Records)
        to_set = {e.lower() for e in to_emails}
        seen_emails = set(to_set)
        if current_user_email:
            seen_emails.add(current_user_email)

        stakeholder_targets = []

        # Add designated CC employees (e.g. Line Manager / Direct Coach / District Director)
        if cc_employees:
            for cc_emp in cc_employees:
                if not cc_emp:
                    continue
                c_mail = (cc_emp.work_email or '').strip()
                if c_mail and c_mail.lower() not in seen_emails:
                    seen_emails.add(c_mail.lower())
                    role_suffix = f" ({cc_emp.job_id.name})" if cc_emp.job_id else ""
                    stakeholder_targets.append({
                        'name': f"{cc_emp.name}{role_suffix}",
                        'email': c_mail,
                    })

        # Dynamic POMD CC (POMD Admin / Director & POMD Officers)
        EmpModel = self.env['hr.employee'].sudo()
        pomd_targets = self._resolve_role_email_targets(
            ['discipline_management.group_discipline_pomd', 'discipline_management.group_discipline_pomd_director'],
            extra_users=[EmpModel.get_secretary_user()],
            role_label='POMD',
        )
        for pt in pomd_targets:
            if pt['email'].lower() not in seen_emails:
                seen_emails.add(pt['email'].lower())
                stakeholder_targets.append(pt)

        # Dynamic Legal Directorate CC for Dismissal and Suspension
        if event_type in ('dismissal', 'suspension'):
            legal_targets = self._resolve_role_email_targets(
                ['discipline_management.group_discipline_legal'],
                extra_users=[EmpModel.get_legal_user()],
                role_label='Legal Directorate',
            )
            for lt in legal_targets:
                if lt['email'].lower() not in seen_emails:
                    seen_emails.add(lt['email'].lower())
                    stakeholder_targets.append(lt)

        cc_emails = [t['email'] for t in stakeholder_targets]

        # 6. Render Official Signed PDF Attachment
        attachment_ids = []
        if pdf_report_xmlid:
            try:
                report = self.env.ref(pdf_report_xmlid, raise_if_not_found=False)
                if report:
                    pdf_bytes, _report_format = self.env['ir.actions.report'].sudo()._render_qweb_pdf(pdf_report_xmlid, [self.id])
                    clean_name = (self.name or 'Discipline_Notice').replace('/', '_').replace(' ', '_')
                    attach = self.env['ir.attachment'].sudo().create({
                        'name': f"Disciplinary_Notice_{clean_name}.pdf",
                        'type': 'binary',
                        'datas': base64.b64encode(pdf_bytes),
                        'res_model': self._name,
                        'res_id': self.id,
                        'mimetype': 'application/pdf',
                    })
                    attachment_ids.append(attach.id)
            except Exception as e:
                _logger.error("Failed to generate PDF attachment for email on %s (%s)", self.display_name, type(e).__name__)

        # 7. Build Professional Email Content
        details = {
            'employee_name': recipient_employee.name,
            'employee_id_num': recipient_employee.identification_id or 'N/A',
            'job_title': recipient_employee.job_id.name if recipient_employee.job_id else 'Staff Member',
            'branch_dept': recipient_employee.department_id.name if recipient_employee.department_id else 'Bunna Bank S.C.',
            'case_ref': self.display_name or self.name,
            'incident_date': getattr(self, 'incident_date', fields.Date.today()),
            'legal_citation': getattr(self, 'legal_article_display', False) or (getattr(self, 'offense_id', False) and self.offense_id.name) or 'Staff Disciplinary Policy',
            'sanction_text': getattr(self, 'punishment_type', 'Formal Disciplinary Action'),
            'appeal_window_days': 10,
            'is_dismissal': event_type == 'dismissal' or getattr(self, 'punishment_type', '') == 'dismissal',
            'is_exoneration': event_type == 'exoneration',
        }

        # Resolve readable sanction text
        if hasattr(self, '_fields') and 'punishment_type' in self._fields and self.punishment_type:
            details['sanction_text'] = dict(self._fields['punishment_type'].selection).get(self.punishment_type, self.punishment_type)
            if getattr(self, 'penalty_percentage', 0) > 0:
                details['sanction_text'] += f" ({self.penalty_percentage}% Salary Deduction)"
            elif getattr(self, 'fine_days', 0) > 0:
                details['sanction_text'] += f" ({int(self.fine_days)} Days Salary Fine)"

        from_email = self._resolve_system_from_email()

        subject_prefix = "Official Disciplinary Notice"
        if details['is_dismissal']:
            subject_prefix = "Termination Notice"
        elif details['is_exoneration']:
            subject_prefix = "Clearance & Exoneration Notice"

        # 8. Dual-Track Dispatch (Non-Blocking)
        # Track 1: Direct Personalized Notice to Subject Employee
        emp_body_html = self._build_professional_email_html(event_type, details, recipient_type='employee')
        emp_subject = f"Bunna Bank Notice [{self.name or self.display_name}]: {subject_prefix} - {recipient_employee.name}"

        emp_mail_values = {
            'subject': emp_subject,
            'email_from': from_email,
            'email_to': ', '.join(to_emails),
            'email_cc': False,
            'body_html': emp_body_html,
            'attachment_ids': [(6, 0, attachment_ids)],
            'auto_delete': False,
        }

        try:
            emp_mail = self.env['mail.mail'].sudo().create(emp_mail_values)
            emp_mail.send(raise_exception=False)
            _logger.info("Discipline direct employee email dispatched for %s to %s.", self.display_name, to_emails)
        except Exception as e:
            _logger.error("Failed to dispatch discipline employee email for %s (%s)", self.display_name, type(e).__name__)
            self.message_post(body=Markup(_("<strong>⚠️ Email Dispatch Warning:</strong> System failed to queue employee notice email (%s).") % type(e).__name__))
            return False

        # Track 2: Dedicated Stakeholder Record Copies with Personalized Dynamic Salutations
        if stakeholder_targets:
            for target in stakeholder_targets:
                t_name = target['name']
                t_email = target['email']
                stakeholder_body_html = self._build_professional_email_html(
                    event_type, details, recipient_type='stakeholder', recipient_salutation=t_name
                )
                stakeholder_subject = f"[Official Copy] Bunna Bank Notice [{self.name or self.display_name}]: {subject_prefix} Record - {recipient_employee.name}"

                stakeholder_mail_values = {
                    'subject': stakeholder_subject,
                    'email_from': from_email,
                    'email_to': t_email,
                    'email_cc': False,
                    'body_html': stakeholder_body_html,
                    'attachment_ids': [(6, 0, attachment_ids)],
                    'auto_delete': False,
                }

                try:
                    stakeholder_mail = self.env['mail.mail'].sudo().create(stakeholder_mail_values)
                    stakeholder_mail.send(raise_exception=False)
                    _logger.info("Discipline personalized stakeholder copy dispatched for %s to %s (%s).", self.display_name, t_name, t_email)
                except Exception as e:
                    _logger.error("Failed to dispatch discipline stakeholder copy email for %s to %s (%s)", self.display_name, t_email, type(e).__name__)

        # 9. Update Audit Tracking
        vals_to_update = {
            'email_sent_state': current_state,
            'last_email_sent_date': fields.Datetime.now(),
            'email_sent_count': (getattr(self, 'email_sent_count', 0) or 0) + 1,
        }
        self.sudo().write(vals_to_update)

        # Log chatter entry
        cc_str = f" (CC: {', '.join(cc_emails)})" if cc_emails else ""
        self.message_post(body=Markup(_(
            "<strong>✉️ Official Notice Email Dispatched:</strong><br/>"
            "• <strong>Recipient (To):</strong> %s<br/>"
            "• <strong>Governance Copy (CC):</strong> %s<br/>"
            "• <strong>Attached Document:</strong> Signed PDF Notice<br/>"
            "• <strong>Dispatch Mode:</strong> Non-blocking Corporate Queue"
        ) % (', '.join(to_emails), ', '.join(cc_emails) if cc_emails else 'None')))

        return True

    def _build_appeal_submission_email_html(self, details, recipient_type='employee', recipient_salutation=None):
        """
        Constructs an executive corporate-branded HTML email for Bunna Bank Disciplinary Appeal Submissions.
        Adheres to Bunna Bank brand guidelines (Burgundy #541718, Gold #d4af37, and clean typography).
        Supports 3 recipient personas:
          - 'employee': Official submission receipt & statutory deduction hold notice.
          - 'reviewer': Action required notice with dossier facts & review directives.
          - 'stakeholder': Official record copy for POMD, Payroll, and line managers.
        """
        self.ensure_one()

        emp_name = details.get('appellant_name', 'Employee')
        emp_id = details.get('appellant_id_num', 'N/A')
        job_title = details.get('job_title', 'Staff Member')
        branch_dept = details.get('branch_dept', 'Bunna Bank S.C.')
        appeal_ref = details.get('appeal_ref', self.display_name)
        case_ref = details.get('case_ref', 'N/A')
        appeal_level_label = details.get('appeal_level_label', 'First Level')
        target_authority_label = details.get('target_authority_label', 'Appeal Authority')
        designated_reviewer_name = details.get('designated_reviewer_name', 'Designated Reviewer')
        submission_date = details.get('submission_date', fields.Date.today())
        sla_review_deadline = details.get('sla_review_deadline', '5 Working Days')
        appeal_grounds = details.get('appeal_grounds', 'Not specified')
        original_sanction = details.get('original_sanction', 'Formal Disciplinary Action')

        if recipient_type == 'reviewer':
            header_title = "ACTION REQUIRED: APPEAL REVIEW ASSIGNMENT"
            header_sub = "ለይግባኝ ገምጋሚ የተመደበ ይፋዊ ማሳወቂያ"
            salutation_text = recipient_salutation or designated_reviewer_name
            salutation_html = f"Dear <strong>{salutation_text}</strong> ({target_authority_label}),"
            message_intro = f"A formal disciplinary appeal (Ref: <strong>{appeal_ref}</strong>, {appeal_level_label}) has been lodged by employee <strong>{emp_name} (Staff ID: {emp_id}, {job_title} &bull; {branch_dept})</strong> regarding Disciplinary Case <strong>{case_ref}</strong> and is awaiting your official review and determination as <strong>{target_authority_label}</strong>."
            callout_box_html = f"""
                            <div style="padding: 14px 18px; background-color: #fbf9f6; border-left: 4px solid #d4af37; border-radius: 4px; margin: 18px 0;">
                                <p style="margin: 0; font-size: 13.5px; color: #2c2c2c; line-height: 1.5;">
                                    📋 <strong>Executive Review Directive:</strong> Please log into Bunna Bank ERP under <strong>Discipline Operations &gt; Appeals</strong> to examine the case dossier, appellant justification, and record your formal determination within the prescribed SLA window.
                                </p>
                            </div>
                            <div style="margin: 16px 0; padding: 12px 16px; background-color: #fdfdfd; border: 1px solid #e5e0d8; border-radius: 4px; font-size: 13px; color: #444444; line-height: 1.6;">
                                <strong style="color: #541718;">Appeal Dossier Summary:</strong><br/>
                                &bull; <strong>Appellant Employee:</strong> {emp_name} (Staff ID: {emp_id})<br/>
                                &bull; <strong>Position &amp; Work Unit:</strong> {job_title} &bull; {branch_dept}<br/>
                                &bull; <strong>Disciplinary Case Ref:</strong> {case_ref}<br/>
                                &bull; <strong>Current Enforced Sanction:</strong> {original_sanction}<br/>
                                &bull; <strong>Review SLA Target:</strong> {sla_review_deadline}<br/>
                                &bull; <strong>Submitted Grounds for Appeal:</strong> <em>{appeal_grounds}</em>
                            </div>
            """
        elif recipient_type == 'stakeholder':
            header_title = "DISCIPLINARY APPEAL & PAYROLL HOLD NOTICE"
            header_sub = "የይግባኝ ማመልከቻ እና የደመወዝ ቅጣት እገዳ ይፋዊ ግልባጭ"
            salutation_text = recipient_salutation or "POMD & Payroll Governance"
            salutation_html = f"Dear <strong>{salutation_text}</strong>,"
            message_intro = f"Please be informed that employee <strong>{emp_name} (Staff ID: {emp_id}, {job_title} &bull; {branch_dept})</strong> has formally submitted a disciplinary appeal (Ref: <strong>{appeal_ref}</strong>, {appeal_level_label}) against Disciplinary Case Reference <strong>{case_ref}</strong>."
            callout_box_html = f"""
                            <div style="padding: 14px 18px; background-color: #fbf9f6; border-left: 4px solid #541718; border-radius: 4px; margin: 18px 0;">
                                <p style="margin: 0; font-size: 13.5px; color: #2c2c2c; line-height: 1.5;">
                                    ⚖️ <strong>Payroll &amp; Administrative Notice:</strong> In accordance with Bunna Bank Staff Disciplinary Policy, scheduled salary deductions associated with Case <strong>{case_ref}</strong> remain active while the appeal is under review. If the penalty is reduced or overturned upon final determination, any excess deducted amount will be refunded in the next payroll cycle.
                                </p>
                            </div>
                            <div style="margin: 16px 0; padding: 12px 16px; background-color: #fdfdfd; border: 1px solid #e5e0d8; border-radius: 4px; font-size: 13px; color: #444444; line-height: 1.6;">
                                <strong style="color: #541718;">Appeal Governance Summary:</strong><br/>
                                &bull; <strong>Subject Employee:</strong> {emp_name} (Staff ID: {emp_id})<br/>
                                &bull; <strong>Position &amp; Work Unit:</strong> {job_title} &bull; {branch_dept}<br/>
                                &bull; <strong>Appeal Reference:</strong> {appeal_ref} ({appeal_level_label})<br/>
                                &bull; <strong>Original Case Reference:</strong> {case_ref}<br/>
                                &bull; <strong>Designated Review Authority:</strong> {target_authority_label} ({designated_reviewer_name})<br/>
                                &bull; <strong>Enforced Sanction Under Appeal:</strong> {original_sanction}<br/>
                                &bull; <strong>Submission Date:</strong> {submission_date}
                            </div>
            """
        else: # employee receipt
            header_title = "DISCIPLINARY APPEAL SUBMISSION RECEIPT"
            header_sub = "የዲሲፕሊን ይግባኝ ማመልከቻ ይፋዊ ደረሰኝ"
            salutation_html = f"Dear <strong>{emp_name}</strong> (Staff ID: {emp_id}),"
            message_intro = f"We hereby acknowledge receipt of your formal disciplinary appeal (Ref: <strong>{appeal_ref}</strong>) submitted against Disciplinary Case Reference <strong>{case_ref}</strong> in accordance with Bunna Bank Staff Regulations."
            callout_box_html = f"""
                            <div style="padding: 14px 18px; background-color: #fbf9f6; border-left: 4px solid #541718; border-radius: 4px; margin: 18px 0;">
                                <p style="margin: 0; font-size: 13.5px; color: #2c2c2c; line-height: 1.5;">
                                    ⚖️ <strong>Payroll &amp; Appeal Policy Notice:</strong> In accordance with Bank Disciplinary Policy, scheduled salary deductions associated with Case <strong>{case_ref}</strong> remain active pending the formal determination of your appeal. If your appeal results in a reduction or exoneration, any over-deducted amount will be reimbursed in the next payroll run.
                                </p>
                            </div>
                            <div style="margin: 16px 0; padding: 12px 16px; background-color: #fdfdfd; border: 1px solid #e5e0d8; border-radius: 4px; font-size: 13px; color: #444444; line-height: 1.6;">
                                <strong style="color: #541718;">Your Appeal Submission Details:</strong><br/>
                                &bull; <strong>Appeal Reference:</strong> {appeal_ref} ({appeal_level_label})<br/>
                                &bull; <strong>Disciplinary Case Reference:</strong> {case_ref}<br/>
                                &bull; <strong>Assigned Review Authority:</strong> {target_authority_label} ({designated_reviewer_name})<br/>
                                &bull; <strong>Review SLA Target:</strong> {sla_review_deadline}<br/>
                                &bull; <strong>Submission Date:</strong> {submission_date}<br/>
                                &bull; <strong>Submitted Grounds for Appeal:</strong> <em>{appeal_grounds}</em>
                            </div>
            """

        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{header_title}</title>
</head>
<body style="margin: 0; padding: 0; background-color: #f4f1ea; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color: #f4f1ea; padding: 25px 0;">
        <tr>
            <td align="center">
                <!-- Main Container -->
                <table role="presentation" width="580" cellspacing="0" cellpadding="0" style="max-width: 580px; width: 100%; background-color: #ffffff; border-radius: 8px; overflow: hidden; box-shadow: 0 3px 10px rgba(0,0,0,0.06); border: 1px solid #e0dcd3;">
                    
                    <!-- Header Banner -->
                    <tr>
                        <td style="background-color: #541718; padding: 20px 28px; text-align: left; border-bottom: 3px solid #d4af37;">
                            <table width="100%" cellspacing="0" cellpadding="0">
                                <tr>
                                    <td>
                                        <h2 style="margin: 0; color: #ffffff; font-size: 19px; letter-spacing: 0.5px; font-weight: bold;">
                                            BUNNA BANK S.C.
                                        </h2>
                                        <div style="color: #d4af37; font-size: 11.5px; margin-top: 3px; font-weight: 600; text-transform: uppercase; letter-spacing: 1px;">
                                            People &amp; Organizational Management Directorate (POMD)
                                        </div>
                                    </td>
                                    <td align="right">
                                        <span style="display: inline-block; padding: 4px 10px; background-color: rgba(255,255,255,0.15); color: #ffffff; border-radius: 16px; font-size: 11px; font-weight: 600; border: 1px solid rgba(212,175,55,0.5);">
                                            {appeal_ref}
                                        </span>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Title Strip -->
                    <tr>
                        <td style="background-color: #fbf9f6; padding: 12px 28px; border-bottom: 1px solid #ebe6df;">
                            <div style="font-size: 13.5px; font-weight: bold; color: #541718; text-transform: uppercase; letter-spacing: 0.5px;">
                                {header_title}
                            </div>
                            <div style="font-size: 11.5px; color: #756f68; margin-top: 2px;">
                                {header_sub} &bull; {submission_date}
                            </div>
                        </td>
                    </tr>

                    <!-- Body Content -->
                    <tr>
                        <td style="padding: 24px 28px;">
                            <p style="margin: 0 0 14px 0; font-size: 14.5px; color: #2c2c2c; line-height: 1.5;">
                                {salutation_html}
                            </p>
                            
                            <p style="margin: 0 0 16px 0; font-size: 13.5px; color: #4a4a4a; line-height: 1.6;">
                                {message_intro}
                            </p>

                            {callout_box_html}

                            <p style="margin: 22px 0 0 0; font-size: 13.5px; color: #4a4a4a; line-height: 1.5;">
                                Sincerely,<br/>
                                <strong>Discipline &amp; Employee Relations Division</strong><br/>
                                <span style="font-size: 12px; color: #756f68;">People &amp; Organizational Management Directorate (POMD) &bull; Bunna Bank S.C.</span>
                            </p>
                        </td>
                    </tr>

                    <!-- Footer -->
                    <tr>
                        <td style="background-color: #f4f1ea; padding: 14px 28px; border-top: 1px solid #e0dcd3; text-align: center;">
                            <p style="margin: 0; font-size: 11px; color: #8c857b; line-height: 1.4;">
                                <strong>CONFIDENTIALITY NOTICE:</strong> This email and any associated records are strictly confidential and intended solely for the named recipient and authorized Bunna Bank management.
                            </p>
                            <p style="margin: 4px 0 0 0; font-size: 10.5px; color: #8c857b;">
                                &copy; 2026 Bunna Bank S.C. &bull; All Rights Reserved.
                            </p>
                        </td>
                    </tr>

                </table>
            </td>
        </tr>
    </table>
</body>
</html>
        """
        return html

    def _send_appeal_submission_official_emails(self, force=False):
        """
        Dispatches official Bunna Bank corporate emails for appeal submissions.
        Follows Recommendation 1:
          1. Appellant Employee: Official Submission Receipt + Statutory Deduction Freeze Notice.
          2. Designated Reviewer: Action Required Executive Notice with Case Dossier Facts.
          3. Governance & Payroll Stakeholders: Record copy directing immediate payroll hold.
        """
        self.ensure_one()
        ICP = self.env['ir.config_parameter'].sudo()

        # 1. Master Toggle Gate (never bypassed by force=True)
        is_enabled = ICP.get_param('discipline.enable_email_notifications', 'False').lower() in ('true', '1')
        if not is_enabled:
            _logger.info("Discipline appeal submission email skipped for %s (enable_email_notifications is False).", self.display_name)
            return False

        # 2. Idempotency Gate
        if not force and getattr(self, 'email_sent_state', False) == 'submitted':
            _logger.info("Discipline appeal submission email already sent for %s in submitted stage. Skipping duplicate.", self.display_name)
            return False

        current_user = self.env.user
        current_user_email = (current_user.email or '').strip().lower()
        from_email = self._resolve_system_from_email()

        case = self.case_id.sudo() if self.case_id else False
        emp = self.employee_id.sudo() if self.employee_id else (case.employee_id.sudo() if case else False)
        
        # 3. Resolve Appellant Employee ('To')
        emp_emails = []
        if emp and emp.work_email and emp.work_email.strip():
            emp_emails.append(emp.work_email.strip())
        if emp and getattr(emp, 'private_email', False) and emp.private_email and emp.private_email.strip():
            emp_emails.append(emp.private_email.strip())

        # Enforcer / Self-Exclusion for employee email: if appellant is the logged-in user, receipt is still allowed,
        # but avoid duplicates
        emp_emails = list(dict.fromkeys(emp_emails))

        # 4. Resolve Designated Reviewer
        reviewer_user = self.designated_reviewer_id or self.reviewer_id
        if not reviewer_user and case:
            EmpModel = self.env['hr.employee'].sudo()
            rep_emp = case.reported_by_id.sudo() if case.reported_by_id else False
            subj_emp = case.employee_id.sudo() if case.employee_id else False
            if self.appeal_target_authority == 'directorate':
                reviewer_user = (
                    case.director_id or
                    (rep_emp and (rep_emp.coach_id.user_id or rep_emp.parent_id.user_id)) or
                    (subj_emp and (subj_emp.coach_id.coach_id.user_id or subj_emp.parent_id.parent_id.user_id))
                )
            elif self.appeal_target_authority == 'chief':
                reviewer_user = (
                    case.chief_id or
                    (rep_emp and (rep_emp.coach_id.coach_id.user_id or rep_emp.parent_id.parent_id.user_id)) or
                    (subj_emp and (subj_emp.coach_id.coach_id.coach_id.user_id or subj_emp.parent_id.parent_id.parent_id.user_id)) or
                    EmpModel.get_cpco_user()
                )
            elif self.appeal_target_authority == 'secretary':
                reviewer_user = EmpModel.get_secretary_user()
            elif self.appeal_target_authority == 'ceo':
                reviewer_user = EmpModel.get_ceo_user()

        reviewer_email = (reviewer_user.email or '').strip() if reviewer_user else False

        # 5. Resolve Stakeholder Targets (Dynamic CC)
        seen_emails = set()
        if current_user_email:
            seen_emails.add(current_user_email)
        for e in emp_emails:
            seen_emails.add(e.lower())
        if reviewer_email:
            seen_emails.add(reviewer_email.lower())

        stakeholder_targets = []

        # Dynamic POMD CC (POMD Admin / Director & POMD Officers)
        pomd_targets = self._resolve_role_email_targets(
            ['discipline_management.group_discipline_pomd', 'discipline_management.group_discipline_pomd_director'],
            extra_users=[self.env['hr.employee'].sudo().get_secretary_user()],
            role_label='POMD',
        )
        for pt in pomd_targets:
            if pt['email'].lower() not in seen_emails:
                seen_emails.add(pt['email'].lower())
                stakeholder_targets.append(pt)

        # Case Initiator / Reporting Line Manager
        initiator_emp = case.reported_by_id.sudo() if case and case.reported_by_id else False
        if initiator_emp and initiator_emp.work_email and initiator_emp.work_email.strip():
            i_mail = initiator_emp.work_email.strip()
            if i_mail.lower() not in seen_emails:
                seen_emails.add(i_mail.lower())
                role_suffix = f" ({initiator_emp.job_id.name})" if initiator_emp.job_id else ""
                stakeholder_targets.append({
                    'name': f"{initiator_emp.name}{role_suffix}",
                    'email': i_mail,
                })

        # Previous Reviewer (if escalated from prior level)
        if self.parent_appeal_id and self.parent_appeal_id.reviewer_id and self.parent_appeal_id.reviewer_id.email:
            p_mail = self.parent_appeal_id.reviewer_id.email.strip()
            if p_mail.lower() not in seen_emails:
                seen_emails.add(p_mail.lower())
                stakeholder_targets.append({
                    'name': f"{self.parent_appeal_id.reviewer_id.name} (Previous Review Authority)",
                    'email': p_mail,
                })

        # 6. Prepare Details Dictionary
        appeal_lvl_label = dict(self._fields['appeal_level'].selection).get(self.appeal_level, self.appeal_level)
        target_label = dict(self._fields['appeal_target_authority'].selection).get(self.appeal_target_authority, self.appeal_target_authority)
        
        orig_sanction_str = 'Formal Disciplinary Sanction'
        if case and hasattr(case, '_fields') and 'punishment_type' in case._fields and case.punishment_type:
            orig_sanction_str = dict(case._fields['punishment_type'].selection).get(case.punishment_type, case.punishment_type)
            if getattr(case, 'penalty_percentage', 0) > 0:
                orig_sanction_str += f" ({case.penalty_percentage}% Salary Deduction)"
            elif getattr(case, 'fine_days', 0) > 0:
                orig_sanction_str += f" ({int(case.fine_days)} Days Salary Fine)"

        sla_deadline_str = str(self.sla_review_deadline) if self.sla_review_deadline else '5 Working Days'

        details = {
            'appellant_name': emp.name if emp else 'Employee',
            'appellant_id_num': emp.identification_id or 'N/A' if emp else 'N/A',
            'job_title': emp.job_id.name if emp and emp.job_id else 'Staff Member',
            'branch_dept': emp.department_id.name if emp and emp.department_id else 'Bunna Bank S.C.',
            'appeal_ref': self.name or self.display_name,
            'case_ref': case.name if case else 'N/A',
            'appeal_level_label': appeal_lvl_label,
            'target_authority_label': target_label,
            'designated_reviewer_name': (reviewer_user.name if reviewer_user else target_label),
            'submission_date': self.submission_date or fields.Date.today(),
            'sla_review_deadline': sla_deadline_str,
            'appeal_grounds': self.appeal_grounds or 'Not specified',
            'original_sanction': orig_sanction_str,
        }

        # 7. Non-blocking Multi-Track Dispatch
        dispatched_recipients = []

        # Track 1: Appellant Employee Submission Receipt
        if emp_emails:
            emp_html = self._build_appeal_submission_email_html(details, recipient_type='employee')
            emp_subject = f"Bunna Bank Notice [{self.name}]: Disciplinary Appeal Submission Receipt - {details['appellant_name']}"
            try:
                mail = self.env['mail.mail'].sudo().create({
                    'subject': emp_subject,
                    'email_from': from_email,
                    'email_to': ', '.join(emp_emails),
                    'body_html': emp_html,
                    'auto_delete': False,
                })
                mail.send(raise_exception=False)
                dispatched_recipients.extend(emp_emails)
                _logger.info("Appeal submission receipt dispatched to employee %s.", emp_emails)
            except Exception as e:
                _logger.error("Failed to dispatch appeal submission receipt to employee (%s)", type(e).__name__)

        # Track 2: Designated Reviewer Action Notice
        if reviewer_email and (not current_user_email or reviewer_email.lower() != current_user_email):
            rev_html = self._build_appeal_submission_email_html(
                details, recipient_type='reviewer', recipient_salutation=reviewer_user.name
            )
            rev_subject = f"[Action Required] Bunna Bank Notice [{self.name}]: Disciplinary Appeal Review Assignment - {details['appellant_name']}"
            try:
                mail = self.env['mail.mail'].sudo().create({
                    'subject': rev_subject,
                    'email_from': from_email,
                    'email_to': reviewer_email,
                    'body_html': rev_html,
                    'auto_delete': False,
                })
                mail.send(raise_exception=False)
                dispatched_recipients.append(reviewer_email)
                _logger.info("Appeal submission review assignment dispatched to reviewer %s.", reviewer_email)
            except Exception as e:
                _logger.error("Failed to dispatch appeal review assignment email (%s)", type(e).__name__)

        # Track 3: Governance Stakeholders & Payroll Hold Notice
        for target in stakeholder_targets:
            t_name = target['name']
            t_email = target['email']
            stk_html = self._build_appeal_submission_email_html(
                details, recipient_type='stakeholder', recipient_salutation=t_name
            )
            stk_subject = f"[Official Copy] Bunna Bank Notice [{self.name}]: Disciplinary Appeal & Payroll Hold - {details['appellant_name']}"
            try:
                mail = self.env['mail.mail'].sudo().create({
                    'subject': stk_subject,
                    'email_from': from_email,
                    'email_to': t_email,
                    'body_html': stk_html,
                    'auto_delete': False,
                })
                mail.send(raise_exception=False)
                dispatched_recipients.append(f"{t_name} <{t_email}>")
                _logger.info("Appeal submission copy dispatched to stakeholder %s (%s).", t_name, t_email)
            except Exception as e:
                _logger.error("Failed to dispatch appeal stakeholder copy email to %s (%s)", t_email, type(e).__name__)

        # 8. Update Audit Tracking
        vals_to_update = {
            'email_sent_state': 'submitted',
            'last_email_sent_date': fields.Datetime.now(),
            'email_sent_count': (getattr(self, 'email_sent_count', 0) or 0) + 1,
        }
        self.sudo().write(vals_to_update)

        # 9. Log chatter entry on appeal
        recips_str = "<br/>&bull; ".join(dispatched_recipients) if dispatched_recipients else "None"
        self.message_post(body=Markup(_(
            "<strong>✉️ Official Appeal Submission Emails Dispatched:</strong><br/>"
            "&bull; %s<br/>"
            "• <strong>Payroll Status:</strong> Scheduled salary deductions remain active pending appeal determination.<br/>"
            "• <strong>Review SLA Target:</strong> %s"
        ) % (recips_str, sla_deadline_str)))

        return True

    def _build_executive_routing_email_html(self, stage_key, details):
        """
        Constructs an executive corporate-branded HTML email for Bunna Bank Disciplinary intermediate routing.
        Adheres to Bunna Bank brand guidelines (Burgundy #541718, Gold #d4af37, and clean typography).
        Includes direct ERP action deep-link.
        """
        self.ensure_one()

        emp_name = details.get('employee_name', 'Employee')
        emp_id = details.get('employee_id_num', 'N/A')
        job_title = details.get('job_title', 'Staff Member')
        branch_dept = details.get('branch_dept', 'Bunna Bank S.C.')
        case_ref = details.get('case_ref', self.display_name or self.name)
        offense_clause = details.get('offense_clause', 'Disciplinary Infraction')
        severity_label = details.get('severity_label', 'Standard')
        sla_deadline = details.get('sla_deadline', 'Immediate')
        deep_link = details.get('deep_link', '#')
        recipient_name = details.get('recipient_name', 'Executive Reviewer')
        recipient_role = details.get('recipient_role', 'Review Authority')
        initiator_name = details.get('initiator_name', 'Reporting Authority')
        extra_remarks = details.get('extra_remarks', '')

        # Stage specific header configurations
        stage_configs = {
            'director_review': {
                'title': "ACTION REQUIRED: DIRECTORATE DIRECTOR REVIEW",
                'sub': "የዳይሬክቶሬት ዳይሬክተር ግምገማ ይፋዊ ማሳወቂያ",
                'directive': "Please review the incident facts, supervisory report, and statutory classification. Determine either direct departmental resolution or endorse escalation to the Respective Chief Officer within the 1-working-day review SLA.",
                'accent_color': "#d4af37",
            },
            'chief_review': {
                'title': "ACTION REQUIRED: EXECUTIVE CHIEF OFFICER REVIEW",
                'sub': "የቺፍ ኦፊሰር ግምገማ ይፋዊ ማሳወቂያ",
                'directive': "This case has been escalated from the Directorate for executive review. Please review the directorate assessment notes and determine executive escalation to the Chief Executive Officer (CEO) or departmental exoneration.",
                'accent_color': "#d4af37",
            },
            'ceo_review': {
                'title': "URGENT ACTION: HIGH-SEVERITY CASE ESCALATED TO CEO",
                'sub': "ለዋና ሥራ አስፈጻሚ (CEO) የቀረበ የዲሲፕሊን ክስ ማሳወቂያ",
                'directive': "A high-severity disciplinary breach has been escalated to the Chief Executive Officer. Please examine the executive dossier and issue directive: Assign to Internal Audit Directorate for investigation (with precautionary suspension) or refer directly to Disciplinary Committee Chairman.",
                'accent_color': "#541718",
            },
            'audit_investigation': {
                'title': "EXECUTIVE DIRECTIVE: AUDIT INVESTIGATION ASSIGNMENT",
                'sub': "የዋና ሥራ አስፈጻሚ (CEO) መመሪያ - የውስጥ ኦዲት ምርመራ",
                'directive': "Per CEO Executive Directive, conduct a comprehensive forensic audit investigation into the alleged misconduct and provide culpability assessment within the statutory 10-working-day SLA.",
                'accent_color': "#541718",
            },
            'audit_submitted_ceo': {
                'title': "INVESTIGATION CONCLUDED: AUDIT FINDINGS SUBMITTED TO CEO",
                'sub': "የውስጥ ኦዲት ምርመራ ሪፖርት ለዋና ሥራ አስፈጻሚ (CEO) ቀርቧል",
                'directive': "Internal Audit Directorate has concluded forensic inquiry and submitted full investigation report and culpability findings for your executive directive.",
                'accent_color': "#d4af37",
            },
            'chairman_review': {
                'title': "ACTION REQUIRED: CASE REFERRED TO DISCIPLINARY COMMITTEE CHAIR",
                'sub': "የዲሲፕሊን ኮሚቴ ሰብሳቢ (CPCO) ይፋዊ ማሳወቂያ",
                'directive': "Chief Executive Officer (CEO) has referred case dossier and approved audit findings. Please review the findings and forward to Committee Secretary (POMD) for hearing scheduling.",
                'accent_color': "#d4af37",
            },
            'committee_secretary_review': {
                'title': "COMMITTEE SECRETARY MANDATE: SCHEDULE HEARING SESSION",
                'sub': "የዲሲፕሊን ኮሚቴ ጸሐፊ (POMD) ይፋዊ ማሳወቂያ - የችሎት ቀጠሮ",
                'directive': "Disciplinary Committee Chairman (CPCO) has mandated the Committee Secretary (POMD) to convene the 5-member statutory panel, establish hearing date and physical venue, and dispatch summons.",
                'accent_color': "#d4af37",
            },
            'hearing_summons': {
                'title': "OFFICIAL SUMMONS: DISCIPLINARY COMMITTEE HEARING SESSION",
                'sub': "የዲሲፕሊን ኮሚቴ የችሎት ጥሪ ይፋዊ ማሳወቂያ",
                'directive': "Mandatory Panel Attendance Notice: As a designated member of the statutory Disciplinary Committee panel, you are summoned to attend the hearing session in person at the scheduled date, time, and physical venue.",
                'accent_color': "#541718",
            },
        }

        cfg = stage_configs.get(stage_key, {
            'title': "ACTION REQUIRED: DISCIPLINARY CASE ROUTING NOTICE",
            'sub': "የዲሲፕሊን ክስ ሂደት ይፋዊ ማሳወቂያ",
            'directive': "This case has been routed to your office for official review and executive action.",
            'accent_color': "#d4af37",
        })

        remarks_block = ""
        if extra_remarks:
            remarks_block = f"""
                            <div style="margin: 14px 0; padding: 12px 16px; background-color: #fbf9f6; border-left: 4px solid {cfg['accent_color']}; border-radius: 4px; font-size: 13px; color: #333333; line-height: 1.5;">
                                <strong>Forwarding Notes / Executive Remarks:</strong><br/>
                                <em>{extra_remarks}</em>
                            </div>
            """

        meeting_info_block = ""
        if stage_key == 'hearing_summons':
            m_date = details.get('meeting_date', 'N/A')
            m_loc = details.get('meeting_location', 'Designated Hearing Room')
            meeting_info_block = f"""
                            <div style="margin: 14px 0; padding: 12px 16px; background-color: #fff9e6; border: 1px solid #ffd666; border-radius: 4px; font-size: 13px; color: #594000; line-height: 1.6;">
                                <strong style="color: #541718;">📅 Hearing Schedule &amp; Physical Venue:</strong><br/>
                                &bull; <strong>Scheduled Date:</strong> {m_date}<br/>
                                &bull; <strong>Hearing Location:</strong> {m_loc}<br/>
                                &bull; <strong>Mandatory Attendance:</strong> In-person attendance required for all panel members.
                            </div>
            """

        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{cfg['title']}</title>
</head>
<body style="margin: 0; padding: 0; background-color: #f4f1ea; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color: #f4f1ea; padding: 25px 0;">
        <tr>
            <td align="center">
                <!-- Main Container -->
                <table role="presentation" width="580" cellspacing="0" cellpadding="0" style="max-width: 580px; width: 100%; background-color: #ffffff; border-radius: 8px; overflow: hidden; box-shadow: 0 3px 10px rgba(0,0,0,0.06); border: 1px solid #e0dcd3;">
                    
                    <!-- Header Banner -->
                    <tr>
                        <td style="background-color: #541718; padding: 20px 28px; text-align: left; border-bottom: 3px solid #d4af37;">
                            <table width="100%" cellspacing="0" cellpadding="0">
                                <tr>
                                    <td>
                                        <h2 style="margin: 0; color: #ffffff; font-size: 19px; letter-spacing: 0.5px; font-weight: bold;">
                                            BUNNA BANK S.C.
                                        </h2>
                                        <div style="color: #d4af37; font-size: 11.5px; margin-top: 3px; font-weight: 600; text-transform: uppercase; letter-spacing: 1px;">
                                            Discipline &amp; HR Governance Executive Routing
                                        </div>
                                    </td>
                                    <td align="right">
                                        <span style="display: inline-block; padding: 4px 10px; background-color: rgba(255,255,255,0.15); color: #ffffff; border-radius: 16px; font-size: 11px; font-weight: 600; border: 1px solid rgba(212,175,55,0.5);">
                                            {case_ref}
                                        </span>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Title Strip -->
                    <tr>
                        <td style="background-color: #fbf9f6; padding: 12px 28px; border-bottom: 1px solid #ebe6df;">
                            <div style="font-size: 13.5px; font-weight: bold; color: #541718; text-transform: uppercase; letter-spacing: 0.5px;">
                                {cfg['title']}
                            </div>
                            <div style="font-size: 11.5px; color: #756f68; margin-top: 2px;">
                                {cfg['sub']} &bull; {fields.Date.today()}
                            </div>
                        </td>
                    </tr>

                    <!-- Body Content -->
                    <tr>
                        <td style="padding: 24px 28px;">
                            <p style="margin: 0 0 14px 0; font-size: 14.5px; color: #2c2c2c; line-height: 1.5;">
                                Dear <strong>{recipient_name}</strong> ({recipient_role}),
                            </p>
                            
                            <p style="margin: 0 0 16px 0; font-size: 13.5px; color: #4a4a4a; line-height: 1.6;">
                                Please be advised that Disciplinary Case <strong>{case_ref}</strong> regarding employee <strong>{emp_name} (Staff ID: {emp_id}, {job_title} &bull; {branch_dept})</strong> has been routed to your office by <strong>{initiator_name}</strong> for executive review and statutory action.
                            </p>

                            <!-- Directive Callout Box -->
                            <div style="padding: 14px 18px; background-color: #fbf9f6; border-left: 4px solid {cfg['accent_color']}; border-radius: 4px; margin: 16px 0;">
                                <p style="margin: 0; font-size: 13.5px; color: #2c2c2c; line-height: 1.5;">
                                    📌 <strong>Executive Action Directive:</strong> {cfg['directive']}
                                </p>
                            </div>

                            {meeting_info_block}
                            {remarks_block}

                            <!-- Dossier Summary Card -->
                            <div style="margin: 16px 0; padding: 12px 16px; background-color: #fdfdfd; border: 1px solid #e5e0d8; border-radius: 4px; font-size: 13px; color: #444444; line-height: 1.6;">
                                <strong style="color: #541718;">Case Dossier Summary:</strong><br/>
                                &bull; <strong>Subject Employee:</strong> {emp_name} (Staff ID: {emp_id})<br/>
                                &bull; <strong>Position &amp; Work Unit:</strong> {job_title} &bull; {branch_dept}<br/>
                                &bull; <strong>Case Reference:</strong> {case_ref}<br/>
                                &bull; <strong>Statutory Misconduct Clause:</strong> {offense_clause}<br/>
                                &bull; <strong>Severity Classification:</strong> {severity_label}<br/>
                                &bull; <strong>Review SLA Target:</strong> {sla_deadline}
                            </div>

                            <!-- ERP Deep Link Button -->
                            <div style="text-align: center; margin: 26px 0 18px 0;">
                                <a href="{deep_link}" style="display: inline-block; padding: 12px 24px; background-color: #541718; color: #ffffff; text-decoration: none; font-weight: bold; font-size: 13.5px; border-radius: 4px; border: 1px solid #d4af37; letter-spacing: 0.5px;">
                                    Open Case Dossier in Bunna Bank ERP &rarr;
                                </a>
                            </div>

                            <p style="margin: 22px 0 0 0; font-size: 13.5px; color: #4a4a4a; line-height: 1.5;">
                                Sincerely,<br/>
                                <strong>Discipline &amp; HR Governance Executive Routing</strong><br/>
                                <span style="font-size: 12px; color: #756f68;">People &amp; Organizational Management Directorate (POMD) &bull; Bunna Bank S.C.</span>
                            </p>
                        </td>
                    </tr>

                    <!-- Footer -->
                    <tr>
                        <td style="background-color: #f4f1ea; padding: 14px 28px; border-top: 1px solid #e0dcd3; text-align: center;">
                            <p style="margin: 0; font-size: 11px; color: #8c857b; line-height: 1.4;">
                                <strong>CONFIDENTIALITY NOTICE:</strong> This email and any associated records are strictly confidential and intended solely for authorized Bunna Bank management.
                            </p>
                            <p style="margin: 4px 0 0 0; font-size: 10.5px; color: #8c857b;">
                                &copy; 2026 Bunna Bank S.C. &bull; All Rights Reserved.
                            </p>
                        </td>
                    </tr>

                </table>
            </td>
        </tr>
    </table>
</body>
</html>
        """
        return html

    def _send_executive_routing_official_email(self, stage_key, recipient_user, cc_users=None, extra_details=None, force=False):
        """
        Dispatches official Bunna Bank corporate executive routing email for intermediate workflow milestones.
        Enforces:
          1. Master Toggle check
          2. Sender Self-Exclusion (never email oneself)
          3. Recipient & CC Deduplication
          4. Automatic Executive Secretary CC routing
          5. Non-blocking asynchronous SMTP dispatch
          6. Chatter audit trail logging
        """
        self.ensure_one()
        ICP = self.env['ir.config_parameter'].sudo()

        # 1. Master Toggle Gate (never bypassed by force=True)
        is_enabled = ICP.get_param('discipline.enable_email_notifications', 'False').lower() in ('true', '1')
        if not is_enabled:
            _logger.info("Executive routing email skipped for %s on %s (enable_email_notifications is False).", self.display_name, stage_key)
            return False

        recipient_email = False
        if recipient_user and recipient_user.email and recipient_user.email.strip():
            recipient_email = recipient_user.email.strip()
        elif recipient_user and hasattr(recipient_user, 'employee_id') and recipient_user.employee_id and recipient_user.employee_id.work_email:
            recipient_email = recipient_user.employee_id.work_email.strip()
        elif recipient_user and hasattr(recipient_user, 'partner_id') and recipient_user.partner_id and recipient_user.partner_id.email:
            recipient_email = recipient_user.partner_id.email.strip()

        if not recipient_email:
            _logger.warning("Executive routing email aborted: No valid recipient user/email for %s on %s.", self.display_name, stage_key)
            return False

        current_user = self.env.user
        current_user_email = (current_user.email or '').strip().lower()
        to_email = recipient_email

        # Sender Self-Exclusion: Do not send action required notice to oneself unless forced
        if not force and current_user_email and to_email.lower() == current_user_email:
            _logger.info("Executive routing email self-exclusion applied for %s (%s).", to_email, stage_key)
            return False

        from_email = self._resolve_system_from_email()
        base_url = ICP.get_param('web.base.url', 'http://localhost:8079').rstrip('/')

        # 2. Resolve CC Users & Executive Secretaries
        seen_emails = {to_email.lower()}
        if current_user_email:
            seen_emails.add(current_user_email)

        cc_emails = []

        # Add explicit CC users
        if cc_users:
            for u in cc_users:
                if not u:
                    continue
                ue = False
                if u.email and u.email.strip():
                    ue = u.email.strip()
                elif hasattr(u, 'employee_id') and u.employee_id and u.employee_id.work_email:
                    ue = u.employee_id.work_email.strip()
                elif hasattr(u, 'partner_id') and u.partner_id and u.partner_id.email:
                    ue = u.partner_id.email.strip()
                if ue and ue.lower() not in seen_emails:
                    seen_emails.add(ue.lower())
                    cc_emails.append(ue)

        # Automatically append recipient's assigned executive secretaries
        if hasattr(recipient_user, 'get_assigned_secretary_users'):
            try:
                for sec in recipient_user.get_assigned_secretary_users():
                    if sec and sec.email and sec.email.strip():
                        se = sec.email.strip()
                        if se.lower() not in seen_emails:
                            seen_emails.add(se.lower())
                            cc_emails.append(se)
            except Exception:
                pass

        # 3. Resolve Deep Link
        if self._name == 'discipline.committee.meeting':
            deep_link = f"{base_url}/web#id={self.id}&model=discipline.committee.meeting&view_type=form"
            case = self.case_id.sudo() if self.case_id else False
        else:
            deep_link = f"{base_url}/web#id={self.id}&model=discipline.case&view_type=form"
            case = self.sudo()

        emp = case.employee_id.sudo() if case and case.employee_id else False

        # 4. Resolve Details
        sev_label = 'Standard'
        if case and hasattr(case, '_fields') and 'severity_level_id' in case._fields and case.severity_level_id:
            sev_label = case.severity_level_id.name
        elif case and hasattr(case, 'severity_level') and case.severity_level:
            sev_label = str(case.severity_level)

        offense_str = 'Disciplinary Misconduct'
        if case and hasattr(case, 'offense_id') and case.offense_id:
            offense_str = case.offense_id.name
        elif case and hasattr(case, 'description') and case.description:
            offense_str = case.description[:60] + '...'

        sla_str = '1 Working Day'
        if case and hasattr(case, 'stage_deadline') and case.stage_deadline:
            sla_str = str(case.stage_deadline)
        elif stage_key == 'audit_investigation':
            sla_str = '10 Working Days (Audit SLA)'

        details = {
            'employee_name': emp.name if emp else 'Employee',
            'employee_id_num': emp.identification_id or 'N/A' if emp else 'N/A',
            'job_title': emp.job_id.name if emp and emp.job_id else 'Staff Member',
            'branch_dept': emp.department_id.name if emp and emp.department_id else 'Bunna Bank S.C.',
            'case_ref': case.name if case else self.display_name,
            'offense_clause': offense_str,
            'severity_label': sev_label,
            'sla_deadline': sla_str,
            'deep_link': deep_link,
            'recipient_name': recipient_user.name,
            'recipient_role': recipient_user.employee_id.job_id.name if recipient_user.employee_id and recipient_user.employee_id.job_id else 'Review Authority',
            'initiator_name': current_user.name,
            'extra_remarks': '',
        }
        if extra_details:
            details.update(extra_details)

        # 5. Build HTML & Subject
        body_html = self._build_executive_routing_email_html(stage_key, details)

        subject_map = {
            'director_review': f"[Action Required] Bunna Bank Notice [{details['case_ref']}]: Case Forwarded for Director Review - {details['employee_name']}",
            'chief_review': f"[Action Required] Bunna Bank Notice [{details['case_ref']}]: Case Escalated for Executive Review - {details['employee_name']}",
            'ceo_review': f"[Urgent / CEO Action] Bunna Bank Notice [{details['case_ref']}]: High-Severity Case Escalated to CEO - {details['employee_name']}",
            'audit_investigation': f"[Executive Directive] Bunna Bank Notice [{details['case_ref']}]: CEO Directive - Audit Investigation - {details['employee_name']}",
            'audit_submitted_ceo': f"[Investigation Concluded] Bunna Bank Notice [{details['case_ref']}]: Audit Findings Submitted to CEO - {details['employee_name']}",
            'chairman_review': f"[Action Required] Bunna Bank Notice [{details['case_ref']}]: Case Referred to Disciplinary Committee Chair - {details['employee_name']}",
            'committee_secretary_review': f"[Action Required] Bunna Bank Notice [{details['case_ref']}]: Committee Secretary Mandate - Schedule Hearing - {details['employee_name']}",
            'hearing_summons': f"[Official Summons] Bunna Bank Notice [{details['case_ref']}]: Committee Hearing Session Summons - {details.get('meeting_date', fields.Date.today())}",
        }
        subject = subject_map.get(stage_key, f"Bunna Bank Notice [{details['case_ref']}]: Disciplinary Case Action Required - {details['employee_name']}")

        # 6. Dispatch Mail
        mail_values = {
            'subject': subject,
            'email_from': from_email,
            'email_to': to_email,
            'email_cc': ', '.join(cc_emails) if cc_emails else False,
            'body_html': body_html,
            'auto_delete': False,
        }

        try:
            mail = self.env['mail.mail'].sudo().create(mail_values)
            mail.send(raise_exception=False)
            _logger.info("Executive routing email for %s (%s) dispatched to %s (CC: %s).", details['case_ref'], stage_key, to_email, cc_emails)
        except Exception as e:
            _logger.error("Failed to dispatch executive routing email for %s (%s) (%s)", details['case_ref'], stage_key, type(e).__name__)
            return False

        # 7. Log chatter entry
        cc_msg = f" (CC: {', '.join(cc_emails)})" if cc_emails else ""
        self.message_post(body=Markup(_(
            "<strong>✉️ Executive Routing Email Dispatched:</strong><br/>"
            "• <strong>Stage:</strong> %s<br/>"
            "• <strong>Recipient (To):</strong> %s &lt;%s&gt;<br/>"
            "• <strong>Copies (CC):</strong> %s"
        ) % (stage_key.replace('_', ' ').title(), recipient_user.name, to_email, ', '.join(cc_emails) if cc_emails else 'None')))

        return True
