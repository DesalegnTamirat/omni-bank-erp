# -*- coding: utf-8 -*-
import base64
from odoo import http, fields, _
from odoo.http import request, content_disposition
from odoo.exceptions import AccessError


class PortalCertificateController(http.Controller):
    """Employee Portal & Public Verification Controller for Bunna Bank Certificates."""

    @http.route(['/my/certificates'], type='http', auth='user', website=True)
    def portal_my_certificates(self, **kw):
        """Displays all completion certificates earned by the logged-in employee."""
        user = request.env.user
        employee = request.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        certificates = request.env['eds.certificate'].sudo().search([
            ('employee_id', '=', employee.id if employee else 0),
            ('state', '=', 'issued')
        ], order='issue_date desc, id desc')

        values = {
            'employee': employee,
            'certificates': certificates,
            'page_name': 'my_certificates',
        }
        return request.render('employee_development_system.portal_my_certificates_template', values)

    @http.route(['/my/certificates/download/<int:cert_id>/<string:file_type>'], type='http', auth='user')
    def portal_download_certificate(self, cert_id, file_type, **kw):
        """Secure download endpoint for PDF or PNG certificate assets."""
        user = request.env.user
        cert = request.env['eds.certificate'].sudo().browse(cert_id)
        if not cert.exists() or cert.state != 'issued' or file_type not in ('pdf', 'image'):
            return request.not_found()

        # Security check: User must own the certificate or belong to EDS Officer/Manager/Admin/Executive group
        is_owner = cert.employee_id and cert.employee_id.user_id and cert.employee_id.user_id.id == user.id
        is_officer = user.has_group('employee_development_system.group_eds_officer')
        is_manager = user.has_group('employee_development_system.group_eds_manager')
        is_admin = user.has_group('employee_development_system.group_eds_admin')
        is_executive = user.has_group('employee_development_system.group_eds_executive')

        same_company = cert.employee_id.company_id in user.company_ids
        if not same_company or not (is_owner or is_officer or is_manager or is_admin or is_executive):
            raise AccessError(_("You are not authorized to download this certificate."))

        if file_type == 'image':
            try:
                if not cert.certificate_image:
                    cert.generate_certificate_image()
                data = base64.b64decode(cert.certificate_image) if cert.certificate_image else b''
            except Exception:
                data = b''
            filename = cert.certificate_image_filename or f"{cert.code}.png"
            mimetype = 'image/png'
        else:
            try:
                if not cert.file:
                    cert.generate_certificate_pdf()
                data = base64.b64decode(cert.file) if cert.file else b''
            except Exception:
                data = b''
            filename = cert.file_name or f"{cert.code}.pdf"
            mimetype = 'application/pdf'

        if not data:
            return request.make_response(
                _('The certificate file is temporarily unavailable. Please contact L&D.'),
                headers=[('Content-Type', 'text/plain; charset=utf-8')],
                status=503)

        return request.make_response(
            data,
            headers=[
                ('Content-Type', mimetype),
                ('Content-Disposition', content_disposition(filename)),
                ('Content-Length', len(data)),
            ]
        )

    @http.route(['/eds/certificate/verify/<string:token>', '/certificate/verify/<string:token>'], type='http', auth='public', website=True)
    def public_verify_certificate(self, token, **kw):
        """Public certificate verification page (accessible via QR code or verification link)."""
        clean_token = (token or '').strip()
        if len(clean_token) < 4:
            return request.render('employee_development_system.portal_certificate_verify_template', {
                'cert': False,
                'token': clean_token,
                'is_valid': False,
                'is_void': False,
                'found': False,
            })
        # Search by verification token, or code fallback
        cert = request.env['eds.certificate'].sudo().search([
            '|',
            ('verification_token', '=', clean_token),
            ('code', '=ilike', clean_token),
        ], limit=1)

        values = {
            'cert': cert,
            'token': clean_token,
            'is_valid': bool(cert and cert.state == 'issued'),
            'is_void': bool(cert and cert.state == 'void'),
            'found': bool(cert),
        }
        return request.render('employee_development_system.portal_certificate_verify_template', values)

    @http.route(['/eds/certificate/verify'], type='http', auth='public', website=True)
    def public_verify_search(self, cno=None, **kw):
        """Public search page allowing manual certificate number entry."""
        if cno and cno.strip():
            from urllib.parse import quote
            return request.redirect(f"/eds/certificate/verify/{quote(cno.strip(), safe='')}")
        return request.render('employee_development_system.portal_certificate_verify_template', {
            'cert': False,
            'token': '',
            'found': False,
        })
