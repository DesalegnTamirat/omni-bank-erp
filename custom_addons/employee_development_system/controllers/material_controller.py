# -*- coding: utf-8 -*-
"""Role-aware delivery of course materials from a training session."""

import base64
import mimetypes
from urllib.parse import urlparse

from odoo import http
from odoo.http import Response, content_disposition, request


class EdsMaterialController(http.Controller):

    @staticmethod
    def _company_allowed(record):
        return not record.company_id or record.company_id in request.env.user.company_ids

    @staticmethod
    def _staff_user():
        return request.env.user.has_group('employee_development_system.group_eds_officer')

    @http.route('/eds/session/<int:session_id>/materials', type='http', auth='user')
    def session_materials(self, session_id, **kwargs):
        session = request.env['eds.session'].sudo().browse(session_id).exists()
        if not session or not self._company_allowed(session):
            return request.not_found()
        user = request.env.user
        materials = session.course_id.material_ids.sudo().filtered(
            lambda material: material._can_open_for_session(session, user)
        )
        if not self._staff_user() and not materials:
            # A material-free session is still accessible to an assigned trainer or
            # accepted participant, but the page must not reveal other sessions.
            assigned = bool(session.trainer_ids.filtered(
                lambda trainer: trainer.employee_id.user_id == user
                or trainer.external_partner_id == user.partner_id
            ))
            accepted = bool(request.env['eds.enrollment'].sudo().search_count([
                ('session_id', '=', session.id),
                ('employee_id.user_id', '=', user.id),
                ('state', 'in', ('enrolled', 'completed', 'incomplete')),
            ])) and session.status in ('scheduled', 'ongoing', 'rescheduled', 'completed')
            if not (assigned or accepted):
                return Response('Forbidden', status=403)

        type_labels = dict(request.env['eds.material']._fields['material_type'].selection)
        material_rows = [
            {
                'id': material.id,
                'title': material.title or '',
                'kind': type_labels.get(material.material_type, 'Other'),
                'version': material.version or '',
            }
            for material in materials
        ]
        response = request.render('employee_development_system.session_materials_page', {
            'session_title': session.course_id.name or session.program_name or session.name,
            'material_rows': material_rows,
        })
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @http.route('/eds/material/<int:material_id>', type='http', auth='user')
    def open_material(self, material_id, **kwargs):
        material = request.env['eds.material'].sudo().browse(material_id).exists()
        if not material or not self._company_allowed(material) or not material._has_content():
            return request.not_found()
        user = request.env.user
        if not material._can_open_for_user(user):
            return Response('Forbidden', status=403)
        if material.source_kind == 'link':
            url = (material.resource_url or '').strip()
            parsed = urlparse(url)
            if not ((url.startswith('/') and not url.startswith('//') and not url.startswith('/\\'))
                    or (parsed.scheme in ('http', 'https') and parsed.netloc)):
                return request.not_found()
            return request.redirect(url)

        content = base64.b64decode(material.document)
        filename = material.filename or 'training-material'
        mime_type = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
        return Response(content, headers=[
            ('Content-Type', mime_type),
            ('Content-Disposition', content_disposition(filename)),
            ('Content-Length', str(len(content))),
            ('Cache-Control', 'private, no-store'),
            ('X-Content-Type-Options', 'nosniff'),
        ])
