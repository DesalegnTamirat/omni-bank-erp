# -*- coding: utf-8 -*-
import hmac
import json
import logging

from odoo import http
from odoo.http import request

from .security_utils import (
    check_rate_limit,
    get_client_ip,
    parse_json_object,
    validate_chatbot_payload,
)

_logger = logging.getLogger(__name__)


class HelpdeskChatbotController(http.Controller):
    """Public endpoint for external website chatbots (e.g. Tidio, custom bots).

    The Odoo Live Chat chatbot does not use HTTP: it calls the same service
    method directly through the bunna_helpdesk_livechat bridge module.
    """

    def _json(self, payload, status=200, extra_headers=None):
        headers = [("Content-Type", "application/json")]
        if extra_headers:
            headers.extend(extra_headers)
        return request.make_response(
            json.dumps(payload),
            headers=headers,
            status=status,
        )

    @http.route(
        "/helpdesk/chatbot/ticket",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def chatbot_ticket(self, **kwargs):
        params = request.env["ir.config_parameter"].sudo()
        if params.get_param("bunna_helpdesk.chatbot_ticket_active") not in (True, "True", "true", "1", 1):
            return self._json({"success": False, "error": "Chatbot endpoint is disabled"}, status=403)

        client_ip = get_client_ip()
        allowed, retry_after = check_rate_limit("chatbot_ip", client_ip, limit=30, window_seconds=60)
        if not allowed:
            _logger.warning("Chatbot ticket rate limit exceeded for IP %s", client_ip)
            return self._json(
                {"success": False, "error": "Too many requests. Please retry later."},
                status=429,
                extra_headers=[("Retry-After", str(retry_after))],
            )

        expected_key = (params.get_param("bunna_helpdesk.chatbot_api_key") or "").strip()
        if not expected_key:
            _logger.warning("Chatbot ticket request rejected: chatbot API key is not configured")
            return self._json({"success": False, "error": "Chatbot API key is not configured"}, status=403)
        received = request.httprequest.headers.get("X-Chatbot-Key", "")
        if not hmac.compare_digest(str(received), str(expected_key)):
            _logger.warning("Chatbot ticket request rejected: bad API key")
            return self._json({"success": False, "error": "Unauthorized"}, status=401)

        payload, parse_err, parse_status = parse_json_object(request.httprequest.data, max_bytes=131072)
        if parse_err:
            return self._json({"success": False, "error": parse_err}, status=parse_status)

        data, val_err = validate_chatbot_payload(payload)
        if val_err:
            return self._json({"success": False, "error": val_err}, status=400)

        if data.get("session_id"):
            sess_ok, sess_retry = check_rate_limit("chatbot_session", data["session_id"], limit=10, window_seconds=60)
            if not sess_ok:
                return self._json(
                    {"success": False, "error": "Session rate limit exceeded. Please retry later."},
                    status=429,
                    extra_headers=[("Retry-After", str(sess_retry))],
                )

        try:
            ticket = request.env["helpdesk.social.channel"].sudo().process_chatbot_request(data)
        except Exception:
            _logger.exception("Error creating ticket from chatbot request")
            return self._json({"success": False, "error": "Could not create ticket"}, status=500)

        if not ticket:
            return self._json({"success": False, "error": "subject or description is required"}, status=400)
        return self._json(
            {
                "success": True,
                "ticket_id": ticket.id,
                "ticket_number": ticket.number,
                "channel_type": ticket.channel_type,
            }
        )
