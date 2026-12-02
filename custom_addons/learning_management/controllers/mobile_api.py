# -*- coding: utf-8 -*-
import hashlib
import logging
from odoo import http, fields
from odoo.http import request

_logger = logging.getLogger(__name__)


class LmsMobileApiController(http.Controller):
    """
    Mobile REST/JSON-RPC API Endpoints for Bunna Bank Mobile LMS/KMS Client
    (FR-MOB-001, FR-MOB-005, FR-MOB-007, FR-MOB-008, FR-MOB-009).
    """

    def _validate_mobile_device(self, device_uuid=None):
        if not device_uuid:
            return True, None
        dev = request.env['lms.mobile.device'].sudo().search([
            ('user_id', '=', request.env.user.id),
            ('device_uuid', '=', device_uuid),
        ], limit=1)
        if dev and dev.is_revoked:
            return False, {'status': 'error', 'code': 'SESSION_REVOKED', 'message': 'Mobile session has been remotely revoked.'}
        if dev:
            dev.write({'last_active': fields.Datetime.now()})
        return True, dev

    @http.route(['/api/v1/mobile/device/register'], type='jsonrpc', auth='user', methods=['POST'])
    def register_mobile_device(self, device_uuid, platform='android', push_token=None, **kwargs):
        """Register or refresh a mobile device push token (FR-MOB-007)."""
        Device = request.env['lms.mobile.device'].sudo()
        dev = Device.search([
            ('user_id', '=', request.env.user.id),
            ('device_uuid', '=', device_uuid),
        ], limit=1)
        if dev:
            if dev.is_revoked:
                return {'status': 'error', 'code': 'SESSION_REVOKED', 'message': 'Device was revoked.'}
            dev.write({'platform': platform, 'push_token': push_token, 'last_active': fields.Datetime.now()})
        else:
            dev = Device.create({
                'user_id': request.env.user.id,
                'device_uuid': device_uuid,
                'platform': platform,
                'push_token': push_token,
            })
        return {'status': 'success', 'device_id': dev.id}

    @http.route(['/api/v1/mobile/session/revoke'], type='jsonrpc', auth='user', methods=['POST'])
    def revoke_mobile_session(self, device_uuid, reason='User/Admin remote revocation', **kwargs):
        """Remotely revoke a mobile device session (FR-MOB-009)."""
        dev = request.env['lms.mobile.device'].sudo().search([
            ('user_id', '=', request.env.user.id),
            ('device_uuid', '=', device_uuid),
        ], limit=1)
        if not dev:
            return {'status': 'error', 'message': 'Device not found.'}
        dev.action_revoke_device(reason=reason)
        return {'status': 'success', 'revoked': True}

    @http.route(['/api/v1/mobile/lms/courses'], type='jsonrpc', auth='user', methods=['POST'])
    def get_mobile_courses(self, device_uuid=None, **kwargs):
        """Return active/assigned courses for the authenticated employee (FR-LMS-010, FR-MOB-001)."""
        ok, err = self._validate_mobile_device(device_uuid)
        if not ok:
            return err
        emp = request.env.user.employee_id
        if not emp:
            return {'status': 'success', 'courses': []}
        enrollments = request.env['lms.enrollment'].sudo().search([
            ('employee_id', '=', emp.id),
            ('state', 'in', ['enrolled', 'in_progress', 'completed']),
        ])
        data = []
        for en in enrollments:
            data.append({
                'enrollment_id': en.id,
                'course_id': en.course_id.id,
                'course_name': en.course_id.name,
                'course_code': en.course_id.code,
                'state': en.state,
                'is_mandatory': en.is_mandatory,
                'is_locked': en.is_locked,
                'due_date': str(en.due_date) if en.due_date else None,
                'progress_percentage': en.progress_percentage,
            })
        return {'status': 'success', 'courses': data}

    @http.route(['/api/v1/mobile/lms/course/<int:course_id>/offline-package'], type='jsonrpc', auth='user', methods=['POST'])
    def get_offline_course_package(self, course_id, device_uuid=None, **kwargs):
        """
        Return offline course bundle metadata, lesson sequence, and stream URLs
        for encrypted offline caching on mobile (FR-MOB-005).
        """
        ok, err = self._validate_mobile_device(device_uuid)
        if not ok:
            return err
        emp = request.env.user.employee_id
        enrollment = request.env['lms.enrollment'].sudo().search([
            ('employee_id', '=', emp.id if emp else 0),
            ('course_id', '=', course_id),
        ], limit=1)
        if not enrollment:
            return {'status': 'error', 'code': 403, 'message': 'Not enrolled in this course.'}
        if enrollment.is_locked:
            return {'status': 'error', 'code': 403, 'message': 'Prerequisite courses must be completed first.'}

        lessons = []
        for lesson in enrollment.course_id.lesson_ids.sorted(key=lambda l: (l.sequence, l.id)):
            lessons.append({
                'lesson_id': lesson.id,
                'name': lesson.name,
                'sequence': lesson.sequence,
                'lesson_type': lesson.lesson_type,
                'is_mandatory': lesson.is_mandatory,
                'prevent_fast_forward': lesson.prevent_fast_forward,
                'min_watch_percentage': lesson.min_watch_percentage,
                'duration_seconds': lesson.video_duration_seconds,
                'stream_url': f"/lms/video/{lesson.id}/stream" if lesson.video_file else lesson.video_url,
                'master_manifest_url': f"/lms/video/{lesson.id}/master.m3u8" if lesson.video_file else None,
            })
        pkg_hash = hashlib.sha256(f"{enrollment.id}:{course_id}:{len(lessons)}".encode()).hexdigest()
        return {
            'status': 'success',
            'enrollment_id': enrollment.id,
            'course_id': course_id,
            'package_checksum': pkg_hash,
            'lessons': lessons,
        }

    @http.route(['/api/v1/mobile/lms/sync-progress'], type='jsonrpc', auth='user', methods=['POST'])
    def sync_offline_progress(self, enrollment_id, lesson_updates, device_uuid=None, **kwargs):
        """
        Automatically sync offline lesson watch progress and completion back to central LMS (FR-MOB-005).
        lesson_updates: list of dicts [{'lesson_id': int, 'current_time': float, 'duration': float}]
        """
        ok, err = self._validate_mobile_device(device_uuid)
        if not ok:
            return err
        emp = request.env.user.employee_id
        enrollment = request.env['lms.enrollment'].sudo().browse(int(enrollment_id))
        if not enrollment.exists() or not emp or enrollment.employee_id.id != emp.id:
            return {'status': 'error', 'code': 403, 'message': 'Enrollment access denied.'}

        Progress = request.env['lms.lesson.progress'].sudo()
        synced = []
        for item in (lesson_updates or []):
            lid = int(item.get('lesson_id', 0))
            curr = float(item.get('current_time', 0.0))
            dur = float(item.get('duration', 0.0))
            if not lid:
                continue
            prog = Progress.search([('enrollment_id', '=', enrollment.id), ('lesson_id', '=', lid)], limit=1)
            if not prog:
                prog = Progress.create({
                    'enrollment_id': enrollment.id,
                    'lesson_id': lid,
                    'employee_id': emp.id,
                })
            res = prog.update_progress(curr, dur)
            synced.append({'lesson_id': lid, 'is_completed': res['is_completed']})
        return {'status': 'success', 'synced_lessons': synced, 'progress_percentage': enrollment.progress_percentage}

    @http.route(['/api/v1/mobile/lms/certificates'], type='jsonrpc', auth='user', methods=['POST'])
    def get_mobile_certificates(self, device_uuid=None, **kwargs):
        """List issued certificates and verification URLs for mobile viewing (FR-MOB-008)."""
        ok, err = self._validate_mobile_device(device_uuid)
        if not ok:
            return err
        emp = request.env.user.employee_id
        if not emp:
            return {'status': 'success', 'certificates': []}
        certs = request.env['lms.certificate'].sudo().search([('employee_id', '=', emp.id)])
        return {
            'status': 'success',
            'certificates': [{
                'id': c.id,
                'name': c.name,
                'course_name': c.course_id.name,
                'issue_date': str(c.issue_date),
                'expiry_date': str(c.expiry_date) if c.expiry_date else None,
                'state': c.state,
                'verify_url': f"/lms/certificate/verify/{c.verification_code}" if c.verification_code else None,
            } for c in certs],
        }
