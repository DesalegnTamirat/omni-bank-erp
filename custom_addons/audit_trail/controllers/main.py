# -*- coding: utf-8 -*-
from markupsafe import Markup

from odoo import http, fields, _
from odoo.http import request
from odoo.tools import html_sanitize


def _get_client_ip():
    if request and request.httprequest:
        xff = request.httprequest.environ.get('HTTP_X_FORWARDED_FOR', '')
        return xff.split(',')[0].strip() if xff else (request.httprequest.remote_addr or '')
    return ''


class AuditTrailController(http.Controller):

    # ── Feature 5: Privacy Policy Gate ────────────────────────────────────
    @http.route('/audit/privacy_policy', type='http', auth='user', website=False)
    def privacy_policy_gate(self, **kwargs):
        user = request.env.user
        if not user.needs_privacy_policy_acceptance():
            if user.needs_profile_validation_confirmation():
                return request.redirect('/audit/profile_confirmation')
            return request.redirect('/odoo')

        config = request.env['audit.config'].sudo().get_config()
        icp = request.env['ir.config_parameter'].sudo()
        title = icp.get_param(
            'audit.privacy_policy_title',
            'Bunna Bank Data Privacy & Acceptable Use Policy',
        )
        version = icp.get_param('audit.privacy_policy_version', '1.0') or '1.0'
        content = icp.get_param('audit.privacy_policy_content', '') or ''
        if not content.strip():
            from ..models.res_config_settings import DEFAULT_PRIVACY_POLICY_HTML
            content = DEFAULT_PRIVACY_POLICY_HTML

        return request.render('audit_trail.privacy_policy_gate_page', {
            'policy_title': title,
            'policy_version': version,
            'policy_content': Markup(html_sanitize(content)),
            'logo_src': config.get_logo_data_uri('privacy'),
            'user': user,
            'csrf_token': request.csrf_token(),
        })

    @http.route('/audit/privacy_policy/accept', type='http', auth='user', methods=['POST'], website=False)
    def privacy_policy_accept(self, **kwargs):
        user = request.env.user
        request.env['audit.privacy.acceptance'].sudo().record_user_decision(
            user,
            accepted=True,
            ip_address=_get_client_ip(),
        )
        if user.needs_profile_validation_confirmation():
            return request.redirect('/audit/profile_confirmation')
        return request.redirect('/odoo')

    @http.route('/audit/privacy_policy/decline', type='http', auth='user', methods=['POST'], website=False)
    def privacy_policy_decline(self, **kwargs):
        user = request.env.user
        request.env['audit.privacy.acceptance'].sudo().record_user_decision(
            user,
            accepted=False,
            ip_address=_get_client_ip(),
        )
        request.session.logout(keep_db=True)
        return request.redirect('/web/login?privacy_declined=1')

    # ── Feature 6: Employee Profile Validation Confirmation ───────────────
    @http.route('/audit/profile_confirmation', type='http', auth='user', website=False)
    def profile_confirmation_page(self, **kwargs):
        user = request.env.user
        if user.needs_privacy_policy_acceptance():
            return request.redirect('/audit/privacy_policy')

        employee = request.env['hr.employee'].sudo().search([
            ('user_id', '=', user.id),
            ('active', '=', True),
        ], limit=1)
        if not employee:
            return request.redirect('/odoo')

        config = request.env['audit.config'].sudo().get_config()
        Confirmation = request.env['audit.profile.confirmation'].sudo()
        rec = Confirmation.get_or_create_for_employee(employee)
        profile_data = Confirmation.get_employee_profile_data(employee, confirmation=rec)
        validation_enabled = user._get_audit_icp_bool('audit.profile_validation_enabled', True)
        confirmed_date_display = ''
        if rec.confirmed_date:
            local_dt = fields.Datetime.context_timestamp(user, rec.confirmed_date)
            confirmed_date_display = local_dt.strftime('%b %d, %Y %I:%M %p')

        return request.render('audit_trail.profile_confirmation_page', {
            'confirmation': rec,
            'confirmed_date_display': confirmed_date_display,
            'profile': profile_data,
            'logo_src': config.get_logo_data_uri('profile'),
            'is_second_visit': bool(profile_data.get('is_second_visit')),
            'confirmation_title': profile_data.get('confirmation_title', _('Employee Profile Data Validation')),
            'confirmation_intro': Markup(html_sanitize(profile_data.get('confirmation_intro') or '')),
            'dynamic_fields': profile_data.get('dynamic_fields', []),
            'selected_field_ids': rec.discrepancy_field_ids.ids,
            'selected_field_labels': [s.strip() for s in (rec.discrepancy_field_labels or '').split(',') if s.strip()],
            'user': user,
            'validation_enabled': validation_enabled,
            'submitted_notes': rec.discrepancy_notes or '',
            'error_message': kwargs.get('error_message', ''),
            'success_message': kwargs.get('success_message', ''),
            'csrf_token': request.csrf_token(),
        })

    @http.route('/audit/profile_confirmation/submit', type='http', auth='user', methods=['POST'], website=False)
    def profile_confirmation_submit(self, **kwargs):
        user = request.env.user
        if user.needs_privacy_policy_acceptance():
            return request.redirect('/audit/privacy_policy')

        employee = request.env['hr.employee'].sudo().search([
            ('user_id', '=', user.id),
            ('active', '=', True),
        ], limit=1)
        if not employee:
            return request.redirect('/odoo')

        Confirmation = request.env['audit.profile.confirmation'].sudo()
        rec = Confirmation.get_or_create_for_employee(employee)
        if rec.status == 'confirmed':
            return request.redirect('/audit/profile_confirmation')

        decision = (kwargs.get('decision') or 'confirm').strip().lower()
        notes = (kwargs.get('discrepancy_notes') or '').strip()

        raw_field_ids = []
        raw_field_names = []
        if request and request.httprequest and hasattr(request.httprequest, 'form'):
            raw_field_ids = request.httprequest.form.getlist('discrepancy_field_ids')
            raw_field_names = request.httprequest.form.getlist('discrepancy_field_names')
        if not raw_field_ids and kwargs.get('discrepancy_field_ids'):
            raw_field_ids = str(kwargs.get('discrepancy_field_ids')).split(',')
        if not raw_field_names and kwargs.get('discrepancy_field_names'):
            raw_field_names = str(kwargs.get('discrepancy_field_names')).split(',')

        parsed_field_ids = []
        parsed_field_names = []
        for token in raw_field_ids:
            for part in str(token).split(','):
                part = part.strip()
                if not part:
                    continue
                if part.isdigit():
                    parsed_field_ids.append(int(part))
                else:
                    parsed_field_names.append(part)
        for token in raw_field_names:
            for part in str(token).split(','):
                part = part.strip()
                if part:
                    parsed_field_names.append(part)

        profile_data = Confirmation.get_employee_profile_data(employee, confirmation=rec)
        has_dynamic_fields = bool(profile_data.get('dynamic_fields'))
        missing_notes = decision == 'discrepancy' and not notes
        missing_fields = (
            decision == 'discrepancy'
            and has_dynamic_fields
            and not parsed_field_ids
            and not parsed_field_names
        )

        if missing_notes or missing_fields:
            config = request.env['audit.config'].sudo().get_config()
            confirmed_date_display = ''
            if rec.confirmed_date:
                local_dt = fields.Datetime.context_timestamp(user, rec.confirmed_date)
                confirmed_date_display = local_dt.strftime('%b %d, %Y %I:%M %p')
            if missing_fields and missing_notes:
                err_msg = _('Please select at least one incorrect profile field and provide discrepancy notes.')
            elif missing_fields:
                err_msg = _('Please select at least one incorrect profile field before submitting.')
            else:
                err_msg = _('Please provide discrepancy notes describing which profile field is incorrect.')
            return request.render('audit_trail.profile_confirmation_page', {
                'confirmation': rec,
                'confirmed_date_display': confirmed_date_display,
                'profile': profile_data,
                'logo_src': config.get_logo_data_uri('profile'),
                'is_second_visit': bool(profile_data.get('is_second_visit')),
                'confirmation_title': profile_data.get('confirmation_title', _('Employee Profile Data Validation')),
                'confirmation_intro': Markup(html_sanitize(profile_data.get('confirmation_intro') or '')),
                'dynamic_fields': profile_data.get('dynamic_fields', []),
                'selected_field_ids': parsed_field_ids,
                'selected_field_labels': parsed_field_names,
                'submitted_notes': notes,
                'user': user,
                'validation_enabled': user._get_audit_icp_bool('audit.profile_validation_enabled', True),
                'error_message': err_msg,
                'success_message': '',
                'csrf_token': request.csrf_token(),
            })

        rec.submit_confirmation(
            confirmed=(decision != 'discrepancy'),
            discrepancy_notes=notes,
            ip_address=_get_client_ip(),
            discrepancy_field_ids=parsed_field_ids,
            discrepancy_field_names=parsed_field_names,
        )
        return request.redirect('/odoo')

    def _check_audit_report_access(self, requested_url):
        env = request.env
        has_group = env.user.has_group('audit_trail.group_audit_user')
        policy_ok = True
        policy_reason = ''
        if 'audit.module.access.policy' in env:
            policy_ok, policy_reason = env['audit.module.access.policy'].sudo().check_module_access(
                'audit_trail', user=env.user
            )
        if not has_group or not policy_ok:
            if 'audit.log' in env:
                env['audit.log'].sudo().log_module_access_denial(
                    module_name='audit_trail',
                    action_ref='audit_trail.report_download',
                    requested_url=requested_url,
                    reason=policy_reason or 'User lacks Audit Viewer group for consolidated audit reports.',
                    user=env.user,
                    ip_address=_get_client_ip(),
                )
            return False
        return True

    # ── Feature 2: Consolidated Audit Excel & PDF Report Downloads ─────────
    @http.route('/audit_trail/report/excel/<int:wizard_id>', type='http', auth='user', website=False)
    def download_consolidated_excel(self, wizard_id, **kwargs):
        if not self._check_audit_report_access(request.httprequest.path):
            return request.make_response('403 Access Denied', status=403)
        wizard = request.env['audit.report.wizard'].sudo().browse(wizard_id)
        if not wizard.exists():
            return request.not_found()
        xlsx_bytes, filename = wizard._build_excel_bytes()
        return request.make_response(
            xlsx_bytes,
            headers=[
                ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
                ('Content-Disposition', f'attachment; filename="{filename}"'),
                ('Cache-Control', 'no-store'),
            ],
        )

    @http.route('/audit_trail/report/pdf/<int:wizard_id>', type='http', auth='user', website=False)
    def download_consolidated_pdf(self, wizard_id, **kwargs):
        if not self._check_audit_report_access(request.httprequest.path):
            return request.make_response('403 Access Denied', status=403)
        wizard = request.env['audit.report.wizard'].sudo().browse(wizard_id)
        if not wizard.exists():
            return request.not_found()
        pdf_bytes, filename = wizard._build_pdf_bytes()
        return request.make_response(
            pdf_bytes,
            headers=[
                ('Content-Type', 'application/pdf'),
                ('Content-Disposition', f'attachment; filename="{filename}"'),
                ('Cache-Control', 'no-store'),
            ],
        )
