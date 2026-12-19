import logging

from werkzeug.exceptions import Forbidden

from odoo import fields, http
from odoo.http import request

_logger = logging.getLogger(__name__)

from odoo.addons.survey.controllers.main import Survey


class SurveyBunna(Survey):

    def _check_validity(self, survey_sudo, answer_sudo, answer_token, ensure_token=True, check_partner=True):
        """Enforce lifecycle, late policy, audience restriction, and one-response limit."""
        effective_check_partner = False if (survey_sudo and survey_sudo._bunna_is_anonymous()) else check_partner
        result = super()._check_validity(
            survey_sudo, answer_sudo, answer_token,
            ensure_token=ensure_token, check_partner=effective_check_partner,
        )
        if result is not True:
            return result
        if not survey_sudo:
            return result

        if answer_sudo and answer_sudo.test_entry:
            return True

        # Draft or scheduled (not yet active)
        if survey_sudo.bunna_lifecycle_state in ('draft', 'published'):
            today = fields.Date.context_today(survey_sudo)
            if survey_sudo.bunna_lifecycle_state == 'draft' or (
                survey_sudo.bunna_start_date and survey_sudo.bunna_start_date > today
            ):
                return 'survey_void'

        # Closed / archived & late response policy
        if survey_sudo.bunna_state == 'closed' or survey_sudo.bunna_lifecycle_state in ('closed', 'archived'):
            if not (survey_sudo.bunna_lifecycle_state == 'closed' and survey_sudo.bunna_late_policy == 'accept'):
                return 'survey_closed'

        # Audience restriction
        if survey_sudo.bunna_restrict_audience:
            if not (answer_sudo and answer_sudo.bunna_assigned):
                if request.env.user._is_public() or \
                        not survey_sudo._bunna_user_in_audience(request.env.user):
                    return 'survey_auth'

        # One-response limit check (both anonymous via participation marker and identified via user_input)
        if (
            survey_sudo.bunna_response_limit == 'one'
            and not request.env.user._is_public()
            and not (answer_sudo and answer_sudo.state == 'done')
        ):
            emp = request.env['hr.employee'].sudo().search(
                [('user_id', '=', request.env.user.id)], limit=1)
            if emp:
                done_marker = request.env['bunna.survey.participation'].sudo().search_count([
                    ('survey_id', '=', survey_sudo.id),
                    ('employee_id', '=', emp.id),
                    ('state', '=', 'completed'),
                ])
                if done_marker:
                    return 'survey_closed'
            if not survey_sudo._bunna_is_anonymous() and request.env.user.partner_id:
                done_input = request.env['survey.user_input'].sudo().search_count([
                    ('survey_id', '=', survey_sudo.id),
                    ('partner_id', '=', request.env.user.partner_id.id),
                    ('state', '=', 'done'),
                    ('test_entry', '=', False),
                ])
                if done_input:
                    return 'survey_closed'

        return True

    @http.route()
    def survey_start(self, survey_token, answer_token=None, email=False, **post):
        survey_sudo = request.env['survey.survey'].sudo().search(
            [('access_token', '=', survey_token)], limit=1)
        if (
            not answer_token
            and survey_sudo
            and survey_sudo._bunna_is_anonymous()
            and survey_sudo.access_mode == 'token'
            and not request.env.user._is_public()
        ):
            part = request.env['bunna.survey.participation'].sudo().search([
                ('survey_id', '=', survey_sudo.id),
                '|', ('user_id', '=', request.env.user.id),
                ('employee_id.user_id', '=', request.env.user.id),
            ], limit=1)
            if part and not (survey_sudo.bunna_response_limit == 'one' and part.state == 'completed'):
                anon_ui = request.env['survey.user_input'].sudo().create({
                    'survey_id': survey_sudo.id,
                    'test_entry': False,
                })
                answer_token = anon_ui.access_token

        if (
            not answer_token
            and survey_sudo
            and not survey_sudo._bunna_is_anonymous()
            and not request.env.user._is_public()
            and request.env.user.partner_id
        ):
            existing = request.env['survey.user_input'].sudo().search([
                ('survey_id', '=', survey_sudo.id),
                '|', ('partner_id', '=', request.env.user.partner_id.id),
                ('bunna_employee_id.user_id', '=', request.env.user.id),
                ('state', 'in', ('new', 'in_progress')),
                ('test_entry', '=', False),
            ], order='write_date desc, id desc', limit=1)
            if not existing and survey_sudo.bunna_response_limit == 'one':
                existing = request.env['survey.user_input'].sudo().search([
                    ('survey_id', '=', survey_sudo.id),
                    ('partner_id', '=', request.env.user.partner_id.id),
                    ('state', '=', 'done'),
                    ('test_entry', '=', False),
                ], order='write_date desc, id desc', limit=1)
            if existing:
                answer_token = existing.access_token

        if survey_sudo:
            survey_sudo._bunna_ensure_default_section()
        res = super().survey_start(survey_token, answer_token=answer_token, email=email, **post)
        if survey_sudo and survey_sudo._bunna_is_anonymous() and not request.env.user._is_public():
            request.env['bunna.survey.participation'].sudo().mark_employee_state(
                survey_sudo, request.env.user, 'in_progress')
        return res

    @http.route()
    def survey_submit(self, *args, **kwargs):
        answer_token = kwargs.get('answer_token')
        if answer_token is None and len(args) >= 2:
            answer_token = args[1]
        answer_before = None
        if answer_token:
            answer_before = self.env['survey.user_input'].sudo().search(
                [('access_token', '=', answer_token)], limit=1)
        was_done = bool(answer_before and answer_before.state == 'done')
        res = super().survey_submit(*args, **kwargs)
        try:
            answer_after = None
            if answer_token:
                answer_after = self.env['survey.user_input'].sudo().search(
                    [('access_token', '=', answer_token)], limit=1)
            survey_sudo = answer_after.survey_id if answer_after else None
            if (survey_sudo and survey_sudo._bunna_is_anonymous()
                    and not request.env.user._is_public()):
                if (answer_after and answer_after.state == 'done' and not was_done
                        and not answer_after.test_entry):
                    self.env['bunna.survey.participation'].sudo().mark_employee_state(
                        survey_sudo, request.env.user, 'completed')
        except Exception as exc:
            _logger.warning("Failed to update participation on submit: %s", exc)
        return res

    @http.route()
    def survey_test(self, survey_token, **kwargs):
        survey_sudo = request.env['survey.survey'].sudo().search(
            [('access_token', '=', survey_token)], limit=1)
        if survey_sudo:
            # 'One page per section' with no section would show "survey is empty" on TEST.
            survey_sudo._bunna_ensure_default_section()
        return super().survey_test(survey_token, **kwargs)

    @http.route()
    def survey_report(self, survey, answer_token=None, **post):
        if survey.sudo().bunna_state == 'closed':
            raise Forbidden()
        return super().survey_report(survey, answer_token=answer_token, **post)
