# -*- coding: utf-8 -*-
import base64
import datetime
import html
import logging
from odoo import http, fields
from odoo.http import request, Response
from .main_stream import KmsLmsStreamController

_logger = logging.getLogger(__name__)


class KmsLmsMobileApiController(http.Controller):
    """
    FR-MOB-001..FR-MOB-009: REST / JSON-RPC Mobile & Offline Sync Endpoints.
    Supports mobile session registration/revocation checks, biometric policy flags,
    PostgreSQL full-text indexed search, offline course download bundles, and sync-on-reconnect.
    """

    def _validate_active_device(self, device_uuid=None):
        user = request.env.user
        if not device_uuid:
            return None, None
        device = request.env['kms.lms.mobile.device'].sudo().search([
            ('user_id', '=', user.id),
            ('device_uuid', '=', device_uuid),
        ], limit=1)
        if not device:
            return None, None
        if device.state == 'revoked':
            return None, {'ok': False, 'revoked': True, 'error': 'Mobile session has been remotely revoked. Re-authentication required.'}
        company = device.company_id or user.company_id or request.env.company
        timeout_mins = company.mobile_session_timeout_minutes or 30
        if device.last_active_at and timeout_mins > 0:
            idle_delta = fields.Datetime.now() - device.last_active_at
            if idle_delta > datetime.timedelta(minutes=timeout_mins):
                device.write({'state': 'revoked'})
                return None, {'ok': False, 'expired': True, 'error': 'Mobile session expired due to inactivity timeout. Re-authentication required.'}
        device.write({'last_active_at': fields.Datetime.now()})
        return device, None

    @http.route('/api/kms_lms/v1/session/register', type='jsonrpc', auth='user')
    def register_mobile_device(self, device_uuid, device_name='Mobile App', platform='android', biometric_enabled=False, push_token=False, **kwargs):
        user = request.env.user
        company = user.company_id or request.env.company
        Device = request.env['kms.lms.mobile.device'].sudo()
        device = Device.search([('user_id', '=', user.id), ('device_uuid', '=', device_uuid)], limit=1)
        vals = {
            'company_id': company.id,
            'user_id': user.id,
            'device_uuid': device_uuid,
            'device_name': device_name,
            'platform': platform,
            'biometric_enabled': bool(biometric_enabled and company.mobile_allow_biometric),
            'push_token': push_token or False,
            'last_active_at': fields.Datetime.now(),
            'state': 'active',
        }
        if device:
            device.write(vals)
        else:
            device = Device.create(vals)
        return {
            'ok': True,
            'device_id': device.id,
            'policy': {
                'idle_timeout_minutes': company.mobile_session_timeout_minutes,
                'max_offline_days': company.mobile_max_offline_days,
                'allow_biometric': company.mobile_allow_biometric,
                'enable_push': company.mobile_enable_push,
            },
        }

    @http.route('/api/kms_lms/v1/search', type='jsonrpc', auth='user')
    def mobile_full_text_search(self, query='', device_uuid=None, limit=25, **kwargs):
        _device, err = self._validate_active_device(device_uuid)
        if err:
            return err

        q = (query or '').strip()
        if not q:
            return {'ok': True, 'documents': [], 'library': []}

        cr = request.env.cr
        limit_n = min(max(int(limit or 25), 1), 100)

        # PostgreSQL indexed full-text search across governed documents
        cr.execute("""
            SELECT id
            FROM kms_document
            WHERE to_tsvector('english', coalesce(name, '') || ' ' || coalesce(document_code, '') || ' ' || coalesce(summary, '') || ' ' || coalesce(extracted_text, ''))
                  @@ plainto_tsquery('english', %s)
            ORDER BY effective_date DESC, id DESC
            LIMIT %s
        """, (q, limit_n))
        doc_ids = [r[0] for r in cr.fetchall()]
        if not doc_ids:
            doc_ids = request.env['kms.document'].sudo().search([
                '|', '|', ('name', 'ilike', q), ('document_code', 'ilike', q), ('summary', 'ilike', q)
            ], limit=limit_n).ids

        docs_out = []
        for doc in request.env['kms.document'].sudo().browse(doc_ids):
            allowed, _r = doc._check_document_access(user=request.env.user, check_download=False)
            if allowed:
                docs_out.append({
                    'id': doc.id,
                    'code': doc.document_code,
                    'title': doc.name,
                    'classification': doc.classification_id.name,
                    'view_only': doc.view_only,
                    'state': doc.state,
                    'view_url': f'/kms/document/view/{doc.id}',
                })

        # Full-text search across Digital Library
        cr.execute("""
            SELECT id
            FROM kms_digital_library
            WHERE to_tsvector('english', coalesce(title, '') || ' ' || coalesce(author, '') || ' ' || coalesce(abstract, '') || ' ' || coalesce(extracted_text, ''))
                  @@ plainto_tsquery('english', %s)
            ORDER BY id DESC
            LIMIT %s
        """, (q, limit_n))
        lib_ids = [r[0] for r in cr.fetchall()]
        if not lib_ids:
            lib_ids = request.env['kms.digital.library'].sudo().search([
                '|', ('title', 'ilike', q), ('abstract', 'ilike', q)
            ], limit=limit_n).ids

        libs_out = []
        for lib in request.env['kms.digital.library'].sudo().browse(lib_ids):
            allowed, _r = lib._check_library_access(user=request.env.user, check_download=False)
            if allowed:
                libs_out.append({
                    'id': lib.id,
                    'title': lib.title,
                    'author': lib.author,
                    'view_only': lib.view_only,
                    'view_url': f'/kms/library/view/{lib.id}',
                })

        return {'ok': True, 'documents': docs_out, 'library': libs_out}

    @http.route('/api/kms_lms/v1/courses/offline_bundle', type='jsonrpc', auth='user')
    def get_offline_course_bundle(self, enrollment_id, device_uuid=None, **kwargs):
        device, err = self._validate_active_device(device_uuid)
        if err:
            return err

        enr = request.env['lms.enrollment'].browse(int(enrollment_id))
        emp = request.env.user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        if not enr.exists() or not emp or enr.employee_id != emp:
            return {'ok': False, 'error': 'Enrollment not found or unauthorized.'}

        company = enr.company_id or request.env.company
        if device:
            device.write({
                'offline_course_ids': [(4, enr.course_id.id)],
                'last_offline_sync_at': fields.Datetime.now(),
            })

        lessons = [{
            'id': l.id,
            'sequence': l.sequence,
            'title': l.name,
            'lesson_type': l.lesson_type,
            'duration_minutes': l.duration_minutes,
            'can_skip': l.can_skip,
            'stream_url': f'/lms/video/stream/{l.video_asset_id.id}?quality=480p' if l.video_asset_id else False,
            'document_url': f'/kms/document/view/{l.document_id.id}' if l.document_id else False,
            'completed': l in enr.completed_lesson_ids,
        } for l in enr.course_id.lesson_ids.sorted('sequence')]

        return {
            'ok': True,
            'course': {
                'id': enr.course_id.id,
                'code': enr.course_id.course_code,
                'name': enr.course_id.name,
                'is_mandatory': enr.course_id.is_mandatory,
                'offline_expiry_days': company.mobile_max_offline_days or 14,
            },
            'enrollment': {
                'id': enr.id,
                'progress_percentage': enr.progress_percentage,
                'last_video_seconds': enr.last_video_seconds,
                'max_watched_seconds': enr.max_watched_seconds,
                'state': enr.state,
            },
            'lessons': lessons,
        }

    @http.route('/api/kms_lms/v1/courses/sync_progress', type='jsonrpc', auth='user')
    def sync_offline_progress(self, enrollment_id, items=None, device_uuid=None, **kwargs):
        device, err = self._validate_active_device(device_uuid)
        if err:
            return err

        enr = request.env['lms.enrollment'].browse(int(enrollment_id))
        emp = request.env.user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        if not enr.exists() or not emp or enr.employee_id != emp:
            return {'ok': False, 'error': 'Enrollment not found or unauthorized.'}

        synced = 0
        for item in (items or []):
            lid = item.get('lesson_id')
            sec = int(item.get('watched_seconds') or 0)
            done = bool(item.get('completed'))
            if sec > (enr.max_watched_seconds or 0):
                enr.sudo().write({'max_watched_seconds': sec, 'last_video_seconds': sec})
            if done and lid:
                enr.record_lesson_completion(int(lid))
            synced += 1

        if device:
            company = device.company_id or request.env.company
            max_days = company.mobile_max_offline_days or 14
            if device.last_offline_sync_at and (fields.Datetime.now() - device.last_offline_sync_at).days > max_days:
                return {'ok': False, 'sync_expired': True, 'error': 'Offline cache window exceeded. Please refresh course package.'}
            device.write({'last_offline_sync_at': fields.Datetime.now()})

        return {
            'ok': True,
            'synced_items': synced,
            'progress_percentage': enr.progress_percentage,
            'pending_feedback': enr.state == 'pending_feedback',
            'state': enr.state,
        }

    @http.route('/api/kms_lms/v1/assessments/offline_bundle', type='jsonrpc', auth='user')
    def get_offline_assessment_bundle(self, enrollment_id, device_uuid=None, **kwargs):
        """FR-MOB-003 / FR-MOB-004: Returns pre/post assessments & randomized questions for offline execution."""
        _device, err = self._validate_active_device(device_uuid)
        if err:
            return err
        enr = request.env['lms.enrollment'].browse(int(enrollment_id))
        emp = request.env.user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        if not enr.exists() or not emp or enr.employee_id != emp:
            return {'ok': False, 'error': 'Enrollment not found or unauthorized.'}

        assessments = []
        for exam in enr.course_id.assessment_ids:
            questions = []
            for q in exam.question_pool_ids:
                questions.append({
                    'id': q.id,
                    'question_text': q.question_text,
                    'question_type': q.question_type,
                    'learning_objective': q.learning_objective or '',
                    'points': q.points,
                    'options': [{'id': opt.id, 'text': opt.option_text} for opt in q.option_ids],
                })
            assessments.append({
                'id': exam.id,
                'name': exam.name,
                'role': exam.assessment_role,
                'disclaimer_text': exam.disclaimer_text or '',
                'instructions_html': exam.instructions_html or '',
                'duration_minutes': exam.time_limit_minutes,
                'pass_score': 0.0 if (exam.is_section_quiz or exam.assessment_role == 'pre') else exam.passing_score_percentage,
                'max_attempts': 1 if exam.assessment_role == 'pre' else exam.max_attempts,
                'enforce_integrity_controls': exam.enforce_integrity_controls,
                'require_fullscreen': exam.require_fullscreen,
                'questions': questions,
            })
        return {'ok': True, 'enrollment_id': enr.id, 'assessments': assessments}

    @http.route('/api/kms_lms/v1/assessments/sync_attempt', type='jsonrpc', auth='user')
    def sync_offline_assessment_attempt(
        self, enrollment_id, assessment_id, answers=None, acknowledge_integrity=True,
        violation_type=False, violation_notes='', submit=True, device_uuid=None, **kwargs
    ):
        """FR-MOB-003 / FR-MOB-004: Syncs offline assessment answers or integrity violation back to server."""
        device, err = self._validate_active_device(device_uuid)
        if err:
            return err
        enr = request.env['lms.enrollment'].browse(int(enrollment_id))
        exam = request.env['lms.assessment'].browse(int(assessment_id))
        emp = request.env.user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        if not enr.exists() or not exam.exists() or not emp or enr.employee_id != emp:
            return {'ok': False, 'error': 'Invalid enrollment or assessment.'}

        act = exam.action_start_exam(employee_id=emp.id)
        attempt = request.env['lms.assessment.attempt'].browse(act['res_id'])
        if acknowledge_integrity:
            attempt.action_acknowledge_integrity()

        if violation_type:
            attempt.action_record_violation(
                violation_type=violation_type,
                device_info=(violation_notes or (device.device_name if device else 'Mobile App')),
            )
            return {
                'ok': True,
                'attempt_id': attempt.id,
                'state': attempt.state,
                'score_percentage': attempt.score_percentage,
                'disqualified': True,
            }

        ans_map = answers or {}
        for ans_line in attempt.answer_ids:
            val = ans_map.get(str(ans_line.question_id.id)) or ans_map.get(ans_line.question_id.id)
            if not val:
                continue
            if isinstance(val, int) or (isinstance(val, str) and val.isdigit()):
                ans_line.write({'selected_option_id': int(val)})
            elif isinstance(val, list):
                ans_line.write({'selected_option_ids': [(6, 0, [int(v) for v in val])]})
            else:
                opt = ans_line.question_id.option_ids.filtered(lambda o: o.option_text == str(val))[:1]
                if opt:
                    ans_line.write({'selected_option_id': opt.id})

        if submit:
            attempt.action_submit_answers()

        return {
            'ok': True,
            'attempt_id': attempt.id,
            'state': attempt.state,
            'score_percentage': attempt.score_percentage,
            'is_passed': attempt.is_passed,
            'objective_breakdown': attempt.objective_breakdown or '',
            'enrollment_state': enr.state,
            'pending_feedback': enr.state == 'pending_feedback',
            'learning_gain': enr.learning_gain,
        }

    @http.route('/api/kms_lms/v1/courses/submit_feedback', type='jsonrpc', auth='user')
    def submit_mobile_course_feedback(
        self, enrollment_id, rating_overall=5, rating_relevance=5, rating_clarity=5,
        rating_video_quality=5, rating_ease_of_use=5, rating_applicability=5,
        comments='', anonymous=False, device_uuid=None, **kwargs
    ):
        """FR-LMS-027 / FR-MOB: Submits mandatory post-course reaction & releases completion/certificate."""
        _device, err = self._validate_active_device(device_uuid)
        if err:
            return err
        enr = request.env['lms.enrollment'].browse(int(enrollment_id))
        emp = request.env.user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        if not enr.exists() or not emp or enr.employee_id != emp:
            return {'ok': False, 'error': 'Enrollment not found or unauthorized.'}

        fb = request.env['lms.course.feedback'].create({
            'course_id': enr.course_id.id,
            'enrollment_id': enr.id,
            'employee_id': emp.id,
            'rating_relevance': str(int(rating_relevance)),
            'rating_clarity': str(int(rating_clarity)),
            'rating_video_quality': str(int(rating_video_quality)),
            'rating_ease_of_use': str(int(rating_ease_of_use)),
            'rating_applicability': str(int(rating_applicability)),
            'rating_overall': str(int(rating_overall)),
            'comments': comments,
            'is_anonymous': bool(anonymous),
        })
        fb.action_submit_feedback()
        cert = request.env['lms.certificate.record'].sudo().search([('enrollment_id', '=', enr.id)], order='id desc', limit=1)
        return {
            'ok': True,
            'feedback_id': fb.id,
            'enrollment_state': enr.state,
            'pending_feedback': enr.state == 'pending_feedback',
            'certificate_number': cert.certificate_number if cert else False,
        }

    @http.route('/api/kms_lms/v1/certificates/list', type='jsonrpc', auth='user')
    def list_mobile_certificates(self, device_uuid=None, **kwargs):
        """FR-MOB-007: Returns earned digital certificates & expiry status for current user."""
        _device, err = self._validate_active_device(device_uuid)
        if err:
            return err
        emp = request.env.user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        if not emp:
            return {'ok': False, 'error': 'Employee record not linked.'}
        certs = request.env['lms.certificate.record'].sudo().search([('employee_id', '=', emp.id)], order='issue_date desc')
        return {
            'ok': True,
            'certificates': [{
                'id': c.id,
                'certificate_number': c.certificate_number,
                'course_title': c.course_id.name,
                'issue_date': str(c.issue_date or ''),
                'expiry_date': str(c.expiry_date or ''),
                'status': c.status,
            } for c in certs],
        }

    @http.route('/kms/document/preview_compressed/<int:doc_id>', type='http', auth='user')
    def preview_compressed_document(self, doc_id, mode='html', **kwargs):
        """FR-MOB-006: Low-bandwidth watermarked mobile preview for slow branch connections."""
        doc = request.env['kms.document'].sudo().browse(doc_id)
        if not doc.exists():
            return request.not_found()
        allowed, reason = doc._check_document_access(user=request.env.user, check_download=False)
        if not allowed:
            return Response(f"Access Denied: {html.escape(reason)}", status=403)

        if mode == 'text':
            summary = doc.summary or ''
            extracted = (doc.extracted_text or '')[:4000]
            body_html = (
                f"<!DOCTYPE html><html><body style='font-family:Arial,sans-serif;padding:14px;line-height:1.5;'>"
                f"<h3>{html.escape(doc.name)} ({html.escape(doc.current_version_number or 'Draft')})</h3>"
                f"<p><b>Watermarked Reader:</b> {html.escape(request.env.user.name)}</p>"
                f"<hr/><p>{html.escape(summary)}</p><pre style='white-space:pre-wrap;font-size:12px;'>{html.escape(extracted)}</pre>"
                f"</body></html>"
            )
            return Response(body_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        file_binary = (doc.current_version_id and doc.current_version_id.file_binary) or doc.active_file
        if not file_binary:
            return request.not_found()
        raw_bytes = base64.b64decode(file_binary)
        company = doc.company_id or request.env.company
        stream_ctrl = KmsLmsStreamController()
        wm_text = stream_ctrl._build_watermark_text(
            company, doc.classification_id.name if doc.classification_id else 'GOVERNED', doc.name, request.env.user
        )
        page_html = stream_ctrl._render_view_only_html(
            doc.name, wm_text, raw_bytes, fallback_text=doc.extracted_text or doc.summary,
            company=company, filename=doc.active_file_name or doc.name,
        )
        request.env['kms.lms.audit.log'].log_event(
            action='view', subsystem='kms_doc', res_model='kms.document',
            res_id=doc.id, document_name=doc.name, company_id=company.id,
            details="Opened low-bandwidth mobile preview.",
        )
        return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])
