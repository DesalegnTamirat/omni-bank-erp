# -*- coding: utf-8 -*-
import json
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class KmsLmsIntegrationQueue(models.Model):
    """
    Section 9 BRD: Integration Sync, Retry & Exception Queue for IDP, Competency Engine, and EDS.
    Stores outbound learning/mentoring evidence and inbound sync traces with retry and dead-letter handling.
    """
    _name = 'kms.lms.integration.queue'
    _description = 'KMS/LMS Cross-Module Integration Queue'
    _inherit = ['mail.thread']
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Sync Reference', required=True, copy=False, default='New')
    company_id = fields.Many2one('res.company', string='Organization / Company', required=True, default=lambda self: self.env.company, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True)
    target_system = fields.Selection([
        ('idp', 'Career IDP (hr.career.idp)'),
        ('competency', 'Competency Assessment Engine'),
        ('eds', 'Employee Development System (EDS)'),
    ], string='Target System', required=True, default='idp', index=True)
    source_model = fields.Char(string='Source Model', index=True)
    source_res_id = fields.Integer(string='Source Record ID', index=True)
    enrollment_id = fields.Many2one('lms.enrollment', string='Related Enrollment', ondelete='set null')
    mentoring_id = fields.Many2one('kms.mentoring.assignment', string='Related Mentoring', ondelete='set null')
    payload_summary = fields.Char(string='Summary')
    payload_json = fields.Text(string='Payload (JSON)')
    state = fields.Selection([
        ('pending', 'Pending Sync'),
        ('synced', 'Synced'),
        ('failed', 'Failed (Retry Scheduled)'),
        ('dead_letter', 'Exception / Dead-Letter'),
    ], string='Sync Status', default='pending', required=True, tracking=True, index=True)
    retry_count = fields.Integer(string='Retry Attempts', default=0)
    max_retries = fields.Integer(string='Max Retries', default=3)
    last_attempt_at = fields.Datetime(string='Last Attempt At')
    last_sync_at = fields.Datetime(string='Last Synced At')
    error_message = fields.Text(string='Error / Sync Notes')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') == 'New':
                seq = self.env['ir.sequence'].next_by_code('kms.lms.integration.queue') or fields.Datetime.now().strftime('%Y%m%d%H%M%S')
                vals['name'] = f"SYNC-{seq}"
        return super().create(vals_list)

    @api.model
    def enqueue_enrollment_evidence(self, enrollment):
        """Queues IDP, Competency, and EDS evidence pushes on course completion without blocking learner flow."""
        if not enrollment or not enrollment.employee_id:
            return self.browse()
        payload = {
            'employee_id': enrollment.employee_id.id,
            'employee_name': enrollment.employee_id.name,
            'course_id': enrollment.course_id.id,
            'course_title': enrollment.course_id.name,
            'completion_date': str(enrollment.completion_date or fields.Date.today()),
            'pre_assessment_score': enrollment.pre_assessment_score,
            'post_assessment_score': enrollment.post_assessment_score,
            'learning_gain': enrollment.learning_gain,
            'competency_ids': (
                [l.competency_id.name for l in enrollment.course_id.competency_line_ids if l.competency_id]
                or (enrollment.course_id.competency_ids.mapped('name') if enrollment.course_id.competency_ids else [])
            ),
            'competency_targets': [
                {'competency': l.competency_id.name, 'target_level': l.target_level}
                for l in enrollment.course_id.competency_line_ids if l.competency_id
            ],
            'external_competencies': enrollment.course_id.external_competency_ids_str or '',
        }
        created = self.browse()
        for target in ('idp', 'competency', 'eds'):
            rec = self.sudo().create({
                'company_id': enrollment.company_id.id,
                'employee_id': enrollment.employee_id.id,
                'target_system': target,
                'source_model': 'lms.enrollment',
                'source_res_id': enrollment.id,
                'enrollment_id': enrollment.id,
                'payload_summary': f"Course '{enrollment.course_id.name}' completed (Score: {enrollment.post_assessment_score:.1f}%, Gain: {enrollment.learning_gain:+.1f}%)",
                'payload_json': json.dumps(payload),
                'state': 'pending',
            })
            rec.action_process_now()
            created |= rec
        return created

    @api.model
    def enqueue_mentoring_completion(self, assignment):
        """Queues mentoring completion evidence to IDP and Competency Assessment triggers."""
        if not assignment or not assignment.mentee_id:
            return self.browse()
        completed_sessions = len(assignment.session_ids.filtered(lambda s: s.state == 'completed'))
        payload = {
            'mentoring_id': assignment.id,
            'mentoring_type': assignment.mentoring_type,
            'mentor_id': assignment.mentor_id.id if assignment.mentor_id else False,
            'mentee_id': assignment.mentee_id.id,
            'sessions_completed': completed_sessions,
            'competency_domain': assignment.target_competency_id.name if assignment.target_competency_id else '',
        }
        created = self.browse()
        for target in ('idp', 'competency'):
            rec = self.sudo().create({
                'company_id': assignment.company_id.id,
                'employee_id': assignment.mentee_id.id,
                'target_system': target,
                'source_model': 'kms.mentoring.assignment',
                'source_res_id': assignment.id,
                'mentoring_id': assignment.id,
                'payload_summary': f"Mentoring closed: {assignment.name} ({completed_sessions} sessions)",
                'payload_json': json.dumps(payload),
                'state': 'pending',
            })
            rec.action_process_now()
            created |= rec
        return created

    def _safe_push_to_idp(self, payload):
        """Safely pushes completion evidence to hr.career.idp when installed."""
        if 'hr.career.idp' not in self.env or 'hr.career.idp.line' not in self.env:
            return True, "Optional module hr_career_idp not installed in registry; completion payload retained locally."
        Idp = self.env['hr.career.idp'].sudo()
        IdpLine = self.env['hr.career.idp.line'].sudo()
        idp = Idp.search([('employee_id', '=', self.employee_id.id)], order='id desc', limit=1)
        if not idp:
            return False, f"No Career IDP record found for employee {self.employee_id.name}."

        # Pick valid completed/status value dynamically
        done_status = 'completed'
        if 'status' in IdpLine._fields and hasattr(IdpLine._fields['status'], 'selection'):
            keys = [k for k, _lbl in (IdpLine._fields['status'].selection(IdpLine) if callable(IdpLine._fields['status'].selection) else IdpLine._fields['status'].selection)]
            for candidate in ('completed', 'done', 'achieved', 'closed'):
                if candidate in keys:
                    done_status = candidate
                    break
            else:
                if keys:
                    done_status = keys[-1]

        target_title = payload.get('course_title') or self.payload_summary or self.name
        updated = False
        if 'gap_line_ids' in Idp._fields:
            for line in idp.gap_line_ids:
                comp_names = []
                if 'competency_id' in line._fields and line.competency_id:
                    comp_names.append(line.competency_id.name.lower())
                if 'name' in line._fields and line.name and target_title.lower() in line.name.lower():
                    comp_names.append(line.name.lower())
                matched = False
                for cname in payload.get('competency_ids', []):
                    if cname.lower() in ' '.join(comp_names):
                        matched = True
                if payload.get('external_competencies'):
                    for token in [t.strip().lower() for t in payload['external_competencies'].split(',') if t.strip()]:
                        if token in ' '.join(comp_names):
                            matched = True
                if matched:
                    upd_vals = {}
                    if 'status' in IdpLine._fields:
                        upd_vals['status'] = done_status
                    if 'completion_date' in IdpLine._fields:
                        upd_vals['completion_date'] = fields.Date.today()
                    if upd_vals:
                        line.write(upd_vals)
                        updated = True

            if not updated:
                new_vals = {}
                if 'name' in IdpLine._fields:
                    new_vals['name'] = f"[LMS/KMS] {target_title}"
                if 'activity_type' in IdpLine._fields and hasattr(IdpLine._fields['activity_type'], 'selection'):
                    act_keys = [k for k, _lbl in (IdpLine._fields['activity_type'].selection(IdpLine) if callable(IdpLine._fields['activity_type'].selection) else IdpLine._fields['activity_type'].selection)]
                    for cand in ('training', 'course', 'mentoring', 'learning'):
                        if cand in act_keys:
                            new_vals['activity_type'] = cand
                            break
                    else:
                        if act_keys:
                            new_vals['activity_type'] = act_keys[0]
                if 'status' in IdpLine._fields:
                    new_vals['status'] = done_status
                if 'completion_date' in IdpLine._fields:
                    new_vals['completion_date'] = fields.Date.today()
                if 'target_date' in IdpLine._fields:
                    new_vals['target_date'] = fields.Date.today()
                if new_vals:
                    idp.write({'gap_line_ids': [(0, 0, new_vals)]})
        return True, f"Pushed evidence to Career IDP #{idp.id}."

    def _safe_push_to_competency(self, payload):
        """Safely notifies or logs evidence for Competency Assessment Engine when installed."""
        if 'competency.assessment' not in self.env:
            return True, "Optional competency_assessment module not loaded; competency credit archived locally."
        Assess = self.env['competency.assessment'].sudo()
        assess = Assess.search([('employee_id', '=', self.employee_id.id)], order='id desc', limit=1)
        if not assess:
            return True, f"No prior competency assessment found for {self.employee_id.name}; logged reassessment readiness."
        if hasattr(assess, 'message_post'):
            assess.message_post(
                body=_("KMS/LMS Competency Evidence Synced: %s") % (self.payload_summary or self.name)
            )
        return True, f"Logged competency growth evidence on assessment #{assess.id}."

    def _safe_push_to_eds(self, payload):
        """Push LMS course completion & certificate status back to EDS Sessions, Enrollments & Routings."""
        if 'eds.session' not in self.env or 'eds.enrollment' not in self.env:
            return True, f"EDS module not installed; training transcript queued locally for {self.employee_id.name}."

        enrollment = self.enrollment_id.sudo() if self.enrollment_id else False
        course_id = (enrollment.course_id.id if enrollment and enrollment.course_id else payload.get('course_id'))
        emp = self.employee_id.sudo()
        if not course_id or not emp:
            return True, f"EDS transcript logged for {emp.name if emp else 'employee'} (no course reference)."

        updated_sessions = 0
        updated_enrollments = 0

        # 1. Refresh matching E-Learning EDS Sessions
        if 'eds.session.lms.course' in self.env:
            session_lines = self.env['eds.session.lms.course'].sudo().search([
                ('lms_course_id', '=', int(course_id)),
            ])
            sessions = session_lines.mapped('session_id').filtered(
                lambda s: s.delivery_method == 'elearning' and emp.id in s.enrollment_ids.mapped('employee_id').ids
            )
            if sessions:
                sessions._refresh_lms_status_lines()
                updated_sessions = len(sessions)

        # 2. Update matching eds.enrollment LMS feedback fields
        cert_state = False
        if enrollment and 'lms.certificate.record' in self.env:
            cert = self.env['lms.certificate.record'].sudo().search([
                ('enrollment_id', '=', enrollment.id),
            ], order='id desc', limit=1)
            if not cert:
                cert = self.env['lms.certificate.record'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('course_id', '=', int(course_id)),
                ], order='id desc', limit=1)
            if cert:
                cert_state = cert.status

        EdsEnrollment = self.env['eds.enrollment'].sudo()
        eds_enr_domain = [('employee_id', '=', emp.id)]
        if enrollment and 'lms_enrollment_ref' in EdsEnrollment._fields:
            matched_enrs = EdsEnrollment.search(eds_enr_domain + [
                '|',
                ('lms_enrollment_ref', '=', str(enrollment.id)),
                ('session_id.lms_course_line_ids.lms_course_id', '=', int(course_id)),
            ])
            if matched_enrs:
                vals = {}
                if 'lms_enrollment_ref' in EdsEnrollment._fields:
                    vals['lms_enrollment_ref'] = str(enrollment.id)
                if 'lms_completion_state' in EdsEnrollment._fields:
                    vals['lms_completion_state'] = enrollment.state
                if 'lms_completion_date' in EdsEnrollment._fields:
                    vals['lms_completion_date'] = enrollment.completion_date or fields.Date.today()
                if 'lms_certificate_state' in EdsEnrollment._fields and cert_state:
                    vals['lms_certificate_state'] = cert_state
                if vals:
                    matched_enrs.write(vals)
                    updated_enrollments = len(matched_enrs)

        # 3. Reconcile matching eds.lms.routing if present
        reconciled_routes = 0
        if 'eds.lms.routing' in self.env:
            routes = self.env['eds.lms.routing'].sudo().search([('lms_ref', '=', str(int(course_id)))])
            if routes:
                routes.action_reconcile_lms()
                reconciled_routes = len(routes)

        return True, (
            f"Synced EDS for {emp.name}: {updated_sessions} session(s) refreshed, "
            f"{updated_enrollments} EDS enrollment(s) updated, {reconciled_routes} route(s) reconciled."
        )

    def action_process_now(self):
        Audit = self.env['kms.lms.audit.log'].sudo()
        now = fields.Datetime.now()
        for rec in self:
            if rec.state == 'synced':
                continue
            payload = {}
            try:
                payload = json.loads(rec.payload_json or '{}')
            except Exception:
                payload = {}

            ok = False
            msg = ''
            try:
                if rec.target_system == 'idp':
                    ok, msg = rec._safe_push_to_idp(payload)
                elif rec.target_system == 'competency':
                    ok, msg = rec._safe_push_to_competency(payload)
                else:
                    ok, msg = rec._safe_push_to_eds(payload)
            except Exception as exc:
                ok = False
                msg = str(exc)

            if ok:
                rec.write({
                    'state': 'synced',
                    'last_attempt_at': now,
                    'last_sync_at': now,
                    'error_message': msg,
                })
                Audit.log_event(
                    action='integration_sync',
                    subsystem='integration',
                    res_model=rec._name,
                    res_id=rec.id,
                    document_name=rec.name,
                    company_id=rec.company_id.id,
                    details=f"Synced {rec.target_system.upper()} evidence for {rec.employee_id.name}: {msg} | {rec.payload_summary or ''}",
                )
            else:
                new_retry = rec.retry_count + 1
                new_state = 'dead_letter' if new_retry >= (rec.max_retries or 3) else 'failed'
                rec.write({
                    'state': new_state,
                    'retry_count': new_retry,
                    'last_attempt_at': now,
                    'error_message': msg,
                })
                Audit.log_event(
                    action='integration_sync',
                    subsystem='integration',
                    res_model=rec._name,
                    res_id=rec.id,
                    document_name=rec.name,
                    company_id=rec.company_id.id,
                    details=f"{rec.target_system.upper()} sync {new_state} for {rec.employee_id.name} (attempt {new_retry}): {msg}",
                )

    def action_retry_sync(self):
        for rec in self:
            rec.write({'state': 'pending', 'retry_count': 0})
            rec.action_process_now()

    @api.model
    def cron_process_queue(self):
        pending = self.sudo().search([
            ('state', 'in', ('pending', 'failed')),
        ], limit=200)
        if pending:
            pending.action_process_now()


class KmsLmsRecommendation(models.Model):
    """
    Section 9.1 / 9.2 BRD: Dynamic Learning, Library, CoP, and Mentor Recommendations
    derived from Employee Competency Gaps & Career IDP plans.
    """
    _name = 'kms.lms.recommendation'
    _description = 'KMS/LMS Competency & IDP Recommendation'
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Gap / Focus Topic', required=True)
    company_id = fields.Many2one('res.company', string='Organization / Company', required=True, default=lambda self: self.env.company, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, index=True)
    source_system = fields.Selection([
        ('idp', 'Career IDP Gap'),
        ('competency', 'Competency Assessment'),
        ('manual', 'Manager / PPDD Recommendation'),
    ], string='Gap Source', default='idp', required=True)
    gap_score = fields.Float(string='Gap Severity / Target Gap', default=0.0)
    recommended_course_ids = fields.Many2many('lms.course', string='Recommended LMS Courses')
    recommended_library_ids = fields.Many2many('kms.digital.library', string='Recommended Library References')
    recommended_cop_ids = fields.Many2many('kms.cop', string='Recommended Communities (CoPs)')
    recommended_mentor_ids = fields.Many2many('hr.employee', 'kms_rec_mentor_rel', 'rec_id', 'employee_id', string='Recommended Subject Experts / Mentors')
    added_to_idp = fields.Boolean(string='Added to Career IDP', default=False)
    state = fields.Selection([
        ('open', 'Open Recommendation'),
        ('in_progress', 'Added to IDP / In Progress'),
        ('closed', 'Gap Addressed'),
    ], string='Status', default='open', required=True)

    @api.model
    def _match_assets_for_topic(self, topic_text, company_id):
        topic = (topic_text or '').strip()
        courses = self.env['lms.course'].sudo().search([
            ('company_id', '=', company_id),
            ('state', '=', 'published'),
            ('is_superseded', '=', False),
            '|', '|',
            ('name', 'ilike', topic),
            ('development_area', 'ilike', topic),
            ('external_competency_ids_str', 'ilike', topic),
        ], limit=5)
        libs = self.env['kms.digital.library'].sudo().search([
            ('company_id', '=', company_id),
            ('state', '=', 'published'),
            '|', ('title', 'ilike', topic), ('abstract', 'ilike', topic),
        ], limit=5)
        cops = self.env['kms.cop'].sudo().search([
            ('company_id', '=', company_id),
            ('state', '=', 'active'),
            '|', ('name', 'ilike', topic), ('charter', 'ilike', topic),
        ], limit=3)
        experts = self.env['kms.expert.directory'].sudo().search([
            ('company_id', '=', company_id),
            ('verified_by_kmlid', '=', True),
            ('active', '=', True),
            '|', ('expertise_summary', 'ilike', topic), ('skill_domain_ids.name', 'ilike', topic),
        ], limit=3)
        return {
            'recommended_course_ids': [(6, 0, courses.ids)],
            'recommended_library_ids': [(6, 0, libs.ids)],
            'recommended_cop_ids': [(6, 0, cops.ids)],
            'recommended_mentor_ids': [(6, 0, experts.mapped('employee_id').ids)],
        }

    @api.model
    def action_generate_for_employee(self, employee):
        """Pulls competency gaps from Career IDP / Competency Assessment and creates recommendations."""
        if not employee:
            return self.browse()
        gaps = []
        if 'hr.career.idp' in self.env:
            idps = self.env['hr.career.idp'].sudo().search([('employee_id', '=', employee.id)])
            for idp in idps:
                if 'gap_line_ids' in idp._fields:
                    for line in idp.gap_line_ids:
                        status_val = getattr(line, 'status', '') or ''
                        if str(status_val).lower() in ('completed', 'done', 'achieved', 'closed'):
                            continue
                        comp_name = ''
                        if 'competency_id' in line._fields and line.competency_id:
                            comp_name = line.competency_id.name
                        elif 'name' in line._fields and line.name:
                            comp_name = line.name
                        if comp_name:
                            gap_val = float(getattr(line, 'target_gap', 0.0) or 0.0)
                            gaps.append((comp_name, 'idp', gap_val))

        if 'competency.assessment' in self.env:
            assess = self.env['competency.assessment'].sudo().search([('employee_id', '=', employee.id)], order='id desc', limit=1)
            if assess and 'average_gap' in assess._fields and (assess.average_gap or 0.0) > 0:
                job_title = assess.job_id.name if ('job_id' in assess._fields and assess.job_id) else 'Role Competency'
                gaps.append((f"{job_title} Competency Gap", 'competency', float(assess.average_gap)))

        created = self.browse()
        for topic_name, src, gscore in gaps:
            existing = self.search([
                ('employee_id', '=', employee.id),
                ('name', '=', topic_name),
                ('state', '!=', 'closed'),
            ], limit=1)
            matched = self._match_assets_for_topic(topic_name, employee.company_id.id)
            if existing:
                existing.write(matched)
                created |= existing
            else:
                vals = {
                    'name': topic_name,
                    'company_id': employee.company_id.id,
                    'employee_id': employee.id,
                    'source_system': src,
                    'gap_score': gscore,
                }
                vals.update(matched)
                created |= self.create(vals)
        return created

    def action_refresh_my_recommendations(self):
        emp = self.env.user.employee_id
        if not emp:
            raise UserError(_("Your user account is not linked to an Employee profile."))
        self.action_generate_for_employee(emp)
        return True

    def action_add_to_idp(self):
        for rec in self:
            if 'hr.career.idp' not in self.env or 'hr.career.idp.line' not in self.env:
                raise UserError(_("Career IDP module (hr.career.idp) is not installed in this environment."))
            idp = self.env['hr.career.idp'].sudo().search([('employee_id', '=', rec.employee_id.id)], order='id desc', limit=1)
            if not idp:
                raise UserError(_("No Career IDP record exists for employee %s.") % rec.employee_id.name)
            IdpLine = self.env['hr.career.idp.line'].sudo()
            line_vals = {}
            course_titles = ', '.join(rec.recommended_course_ids.mapped('name')) or rec.name
            if 'name' in IdpLine._fields:
                line_vals['name'] = f"[Recommended] {course_titles}"
            if 'activity_type' in IdpLine._fields and hasattr(IdpLine._fields['activity_type'], 'selection'):
                sel = IdpLine._fields['activity_type'].selection(IdpLine) if callable(IdpLine._fields['activity_type'].selection) else IdpLine._fields['activity_type'].selection
                keys = [k for k, _l in sel]
                if keys:
                    line_vals['activity_type'] = 'training' if 'training' in keys else keys[0]
            if line_vals and 'gap_line_ids' in idp._fields:
                idp.write({'gap_line_ids': [(0, 0, line_vals)]})
            rec.write({'added_to_idp': True, 'state': 'in_progress'})
        return True
