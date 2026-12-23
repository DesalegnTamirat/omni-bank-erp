# -*- coding: utf-8 -*-
import hashlib
import hmac
import json
import logging
from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request

from .security_utils import (
    check_rate_limit,
    get_client_ip,
    parse_json_object,
    validate_chatbot_payload,
)

_logger = logging.getLogger(__name__)


class HelpdeskSocialWebhookController(http.Controller):

    @staticmethod
    def _verify_meta_signature(raw_data, app_secret):
        """Verify Meta X-Hub-Signature-256 HMAC-SHA256 header in constant time."""
        if not app_secret or not raw_data:
            return False
        sig_header = (request.httprequest.headers.get("X-Hub-Signature-256") or "").strip()
        if not sig_header.startswith("sha256="):
            return False
        expected_sig = "sha256=" + hmac.new(
            app_secret.encode("utf-8"), raw_data, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(sig_header, expected_sig)

    @staticmethod
    def _chatbot_cors_headers():
        """Build CORS headers without wildcard origin unless explicitly allowlisted."""
        headers = [
            ("Content-Type", "application/json"),
            ("Access-Control-Allow-Methods", "POST, OPTIONS"),
            ("Access-Control-Allow-Headers", "Content-Type, X-Chatbot-Key, Authorization"),
        ]
        origin = (request.httprequest.headers.get("Origin") or "").strip()
        allowed_raw = (
            request.env["ir.config_parameter"]
            .sudo()
            .get_param("bunna_helpdesk.api_allowed_origins", "")
        )
        allowed = {o.strip() for o in allowed_raw.split(",") if o.strip()}
        if origin and origin in allowed:
            headers.append(("Access-Control-Allow-Origin", origin))
            headers.append(("Vary", "Origin"))
        return headers

    # ── Telegram Bot Webhook ──────────────────────────────────────────────────

    @http.route(
        "/helpdesk/telegram/webhook",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def telegram_webhook(self, **kwargs):
        """Receive incoming message updates from Telegram Bot API."""
        icp = request.env["ir.config_parameter"].sudo()
        if icp.get_param("bunna_helpdesk.telegram_bot_active") not in (True, "True", "true", "1", 1):
            return request.make_response(
                json.dumps({"error": "Telegram integration is disabled"}),
                headers=[("Content-Type", "application/json")],
                status=403,
            )

        expected_secret = (icp.get_param("bunna_helpdesk.telegram_webhook_secret") or "").strip()
        received_secret = (request.httprequest.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
        if not expected_secret or not hmac.compare_digest(received_secret, expected_secret):
            _logger.warning("Telegram webhook rejected: invalid or unconfigured secret token.")
            return request.make_response(
                json.dumps({"error": "Forbidden"}),
                headers=[("Content-Type", "application/json")],
                status=403,
            )

        allowed, retry_after = check_rate_limit("telegram_webhook", get_client_ip(), limit=120, window_seconds=60)
        if not allowed:
            return request.make_response(
                json.dumps({"error": "Rate limit exceeded"}),
                headers=[("Content-Type", "application/json"), ("Retry-After", str(retry_after))],
                status=429,
            )

        payload, parse_err, parse_status = parse_json_object(request.httprequest.data, max_bytes=262144)
        if parse_err:
            return request.make_response(
                json.dumps({"error": parse_err}),
                headers=[("Content-Type", "application/json")],
                status=parse_status,
            )

        try:
            social_channel = request.env["helpdesk.social.channel"].sudo()
            social_channel.process_telegram_update(payload)
            return request.make_response(
                json.dumps({"ok": True}),
                headers=[("Content-Type", "application/json")],
            )
        except Exception as e:
            _logger.exception("Error processing Telegram update: %s", type(e).__name__)
            return request.make_response(
                json.dumps({"ok": False, "error": "Failed to process Telegram update"}),
                headers=[("Content-Type", "application/json")],
                status=500,
            )

    # ── WhatsApp Business Cloud API Webhook ───────────────────────────────────

    @http.route(
        "/helpdesk/whatsapp/webhook",
        type="http",
        auth="public",
        methods=["GET", "POST"],
        csrf=False,
    )
    def whatsapp_webhook(self, **kwargs):
        """Handle Meta WhatsApp Cloud API verification handshake and incoming messages."""
        # Verification Handshake (GET)
        if request.httprequest.method == "GET":
            mode = kwargs.get("hub.mode")
            token = kwargs.get("hub.verify_token")
            challenge = kwargs.get("hub.challenge")

            expected_token = (
                request.env["ir.config_parameter"]
                .sudo()
                .get_param("bunna_helpdesk.whatsapp_verify_token", "")
            )

            if mode == "subscribe" and token and expected_token and hmac.compare_digest(str(token), str(expected_token)):
                _logger.info("WhatsApp webhook verified successfully.")
                return request.make_response(
                    str(challenge),
                    headers=[("Content-Type", "text/plain")],
                )
            else:
                _logger.warning("WhatsApp webhook verification failed: Token mismatch.")
                return request.make_response("Forbidden", status=403)

        icp = request.env["ir.config_parameter"].sudo()
        if icp.get_param("bunna_helpdesk.whatsapp_active") not in (True, "True", "true", "1", 1):
            return request.make_response(
                json.dumps({"error": "WhatsApp integration is disabled"}),
                headers=[("Content-Type", "application/json")],
                status=403,
            )

        raw_data = request.httprequest.data
        app_secret = (icp.get_param("bunna_helpdesk.whatsapp_app_secret") or "").strip()
        if not self._verify_meta_signature(raw_data, app_secret):
            _logger.warning("WhatsApp webhook rejected: invalid or unconfigured HMAC signature.")
            return request.make_response("Forbidden", status=403)

        allowed, retry_after = check_rate_limit("whatsapp_webhook", get_client_ip(), limit=120, window_seconds=60)
        if not allowed:
            return request.make_response(
                json.dumps({"error": "Rate limit exceeded"}),
                headers=[("Content-Type", "application/json"), ("Retry-After", str(retry_after))],
                status=429,
            )

        payload, parse_err, parse_status = parse_json_object(raw_data, max_bytes=262144)
        if parse_err:
            return request.make_response(
                json.dumps({"error": parse_err}),
                headers=[("Content-Type", "application/json")],
                status=parse_status,
            )

        try:
            social_channel = request.env["helpdesk.social.channel"].sudo()
            social_channel.process_whatsapp_update(payload)
            return request.make_response(
                json.dumps({"status": "EVENT_RECEIVED"}),
                headers=[("Content-Type", "application/json")],
            )
        except Exception as e:
            _logger.exception("Error processing WhatsApp update: %s", type(e).__name__)
            return request.make_response(
                json.dumps({"status": "ERROR", "error": "Failed to process WhatsApp update"}),
                headers=[("Content-Type", "application/json")],
                status=500,
            )

    # ── Facebook Messenger / Page Webhook ─────────────────────────────────────

    @http.route(
        "/helpdesk/facebook/webhook",
        type="http",
        auth="public",
        methods=["GET", "POST"],
        csrf=False,
    )
    def facebook_webhook(self, **kwargs):
        """Handle Meta Facebook Messenger webhook verification handshake and incoming messages."""
        # Verification Handshake (GET)
        if request.httprequest.method == "GET":
            mode = kwargs.get("hub.mode")
            token = kwargs.get("hub.verify_token")
            challenge = kwargs.get("hub.challenge")

            expected_token = (
                request.env["ir.config_parameter"]
                .sudo()
                .get_param("bunna_helpdesk.facebook_verify_token", "")
            )

            if mode == "subscribe" and token and expected_token and hmac.compare_digest(str(token), str(expected_token)):
                _logger.info("Facebook webhook verified successfully.")
                return request.make_response(
                    str(challenge),
                    headers=[("Content-Type", "text/plain")],
                )
            else:
                _logger.warning("Facebook webhook verification failed: Token mismatch.")
                return request.make_response("Forbidden", status=403)

        icp = request.env["ir.config_parameter"].sudo()
        if icp.get_param("bunna_helpdesk.facebook_active") not in (True, "True", "true", "1", 1):
            return request.make_response(
                json.dumps({"error": "Facebook integration is disabled"}),
                headers=[("Content-Type", "application/json")],
                status=403,
            )

        raw_data = request.httprequest.data
        app_secret = (icp.get_param("bunna_helpdesk.facebook_app_secret") or "").strip()
        if not self._verify_meta_signature(raw_data, app_secret):
            _logger.warning("Facebook webhook rejected: invalid or unconfigured HMAC signature.")
            return request.make_response("Forbidden", status=403)

        allowed, retry_after = check_rate_limit("facebook_webhook", get_client_ip(), limit=120, window_seconds=60)
        if not allowed:
            return request.make_response(
                json.dumps({"error": "Rate limit exceeded"}),
                headers=[("Content-Type", "application/json"), ("Retry-After", str(retry_after))],
                status=429,
            )

        payload, parse_err, parse_status = parse_json_object(raw_data, max_bytes=262144)
        if parse_err:
            return request.make_response(
                json.dumps({"error": parse_err}),
                headers=[("Content-Type", "application/json")],
                status=parse_status,
            )

        try:
            social_channel = request.env["helpdesk.social.channel"].sudo()
            social_channel.process_facebook_update(payload)
            return request.make_response(
                json.dumps({"status": "EVENT_RECEIVED"}),
                headers=[("Content-Type", "application/json")],
            )
        except Exception as e:
            _logger.exception("Error processing Facebook update: %s", type(e).__name__)
            return request.make_response(
                json.dumps({"status": "ERROR", "error": "Failed to process Facebook update"}),
                headers=[("Content-Type", "application/json")],
                status=500,
            )

    # ── Website Chatbot / Tidio Live Chat Webhook ──────────────────────────────

    @http.route(
        "/helpdesk/tidio/webhook",
        type="http",
        auth="public",
        methods=["POST", "OPTIONS"],
        csrf=False,
    )
    def website_chatbot_webhook(self, **kwargs):
        """Receive ticket creation requests from Bunna Bank public website chatbot (Tidio / Custom bot)."""
        cors_headers = self._chatbot_cors_headers()

        if request.httprequest.method == "OPTIONS":
            return request.make_response(json.dumps({"status": "OK"}), headers=cors_headers, status=200)

        icp = request.env["ir.config_parameter"].sudo()
        active = icp.get_param("bunna_helpdesk.chatbot_ticket_active", "False") in (True, "True", "true", "1", 1)
        if not active:
            return request.make_response(
                json.dumps({"error": "Public chatbot ticket creation is currently disabled in Helpdesk Settings."}),
                headers=cors_headers,
                status=403,
            )

        client_ip = get_client_ip()
        allowed, retry_after = check_rate_limit("tidio_webhook", client_ip, limit=30, window_seconds=60)
        if not allowed:
            return request.make_response(
                json.dumps({"error": "Too many requests. Please retry later."}),
                headers=cors_headers + [("Retry-After", str(retry_after))],
                status=429,
            )

        expected_key = (icp.get_param("bunna_helpdesk.chatbot_api_key") or "").strip()
        if not expected_key:
            return request.make_response(
                json.dumps({"error": "Chatbot API key is not configured."}),
                headers=cors_headers,
                status=403,
            )

        auth_header = request.httprequest.headers.get("Authorization", "")
        sent_key = (
            request.httprequest.headers.get("X-Chatbot-Key")
            or (auth_header.split(" ", 1)[1] if auth_header.startswith("Bearer ") else "")
            or ""
        )
        if not hmac.compare_digest(str(sent_key), str(expected_key)):
            return request.make_response(
                json.dumps({"error": "Unauthorized: Invalid or missing Chatbot API Key."}),
                headers=cors_headers,
                status=401,
            )

        payload, parse_err, parse_status = parse_json_object(request.httprequest.data, max_bytes=131072, allow_empty=bool(kwargs))
        if parse_err:
            return request.make_response(
                json.dumps({"error": parse_err}),
                headers=cors_headers,
                status=parse_status,
            )

        if kwargs:
            payload.update(kwargs)

        data, val_err = validate_chatbot_payload(payload)
        if val_err:
            return request.make_response(
                json.dumps({"error": val_err}),
                headers=cors_headers,
                status=400,
            )

        try:
            social_channel = request.env["helpdesk.social.channel"].sudo()
            ticket = social_channel.process_chatbot_request(data)
            if ticket:
                response_data = {
                    "success": True,
                    "status": "created",
                    "ticket_id": ticket.id,
                    "ticket_number": ticket.number,
                    "ticket_name": ticket.name,
                    "channel": ticket.channel_type,
                    "partner_name": ticket.partner_name,
                    "cbs_status": ticket.cbs_lookup_status or "unverified",
                }
                return request.make_response(json.dumps(response_data), headers=cors_headers, status=201)
            else:
                return request.make_response(
                    json.dumps({"error": "No message, description, or subject provided in request."}),
                    headers=cors_headers,
                    status=400,
                )
        except Exception as e:
            _logger.exception("Error processing chatbot webhook: %s", type(e).__name__)
            return request.make_response(
                json.dumps({"error": "Failed to process chatbot webhook"}),
                headers=cors_headers,
                status=500,
            )

    # ── Simulation Endpoint (Local / Developer Testing) ───────────────────────

    @http.route(
        "/helpdesk/social/simulate",
        type="jsonrpc",
        auth="user",
        methods=["POST"],
    )
    def simulate_social_ticket(self, channel, sender_name, sender_id, message_text, phone=None):
        """Simulate an incoming Telegram, WhatsApp, or Facebook ticket for testing."""
        if not request.env.user.has_group("bunna_helpdesk.group_helpdesk_manager"):
            raise AccessError("Only Helpdesk Administrators can simulate social channel tickets.")
        social_channel = request.env["helpdesk.social.channel"].sudo()
        ticket = False

        if channel == "telegram":
            fake_update = {
                "update_id": 999999,
                "message": {
                    "message_id": 1001,
                    "from": {
                        "id": int(sender_id) if str(sender_id).isdigit() else 12345678,
                        "first_name": sender_name,
                        "username": sender_name.lower().replace(" ", "_"),
                    },
                    "chat": {"id": int(sender_id) if str(sender_id).isdigit() else 12345678, "type": "private"},
                    "text": message_text,
                    "contact": {"phone_number": phone} if phone else {},
                },
            }
            ticket = social_channel.process_telegram_update(fake_update)

        elif channel == "whatsapp":
            fake_payload = {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": "WABA_SIM_123",
                        "changes": [
                            {
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {"display_phone_number": "251911000000", "phone_number_id": "PN_123"},
                                    "contacts": [{"profile": {"name": sender_name}, "wa_id": sender_id}],
                                    "messages": [
                                        {
                                            "from": sender_id,
                                            "id": "wamid.SIM12345678",
                                            "timestamp": "1710000000",
                                            "text": {"body": message_text},
                                            "type": "text",
                                        }
                                    ],
                                },
                                "field": "messages",
                            }
                        ],
                    }
                ],
            }
            tickets = social_channel.process_whatsapp_update(fake_payload)
            ticket = tickets[0] if tickets else False

        elif channel == "facebook":
            fake_payload = {
                "object": "page",
                "entry": [
                    {
                        "id": "PAGE_SIM_123",
                        "time": 1710000000,
                        "messaging": [
                            {
                                "sender": {"id": str(sender_id)},
                                "recipient": {"id": "PAGE_SIM_123"},
                                "timestamp": 1710000000,
                                "message": {
                                    "mid": "mid.SIM_FB_12345678",
                                    "text": message_text,
                                },
                            }
                        ],
                    }
                ],
            }
            tickets = social_channel.process_facebook_update(fake_payload)
            ticket = tickets[0] if tickets else False

        if ticket:
            return {
                "success": True,
                "ticket_id": ticket.id,
                "ticket_number": ticket.number,
                "ticket_name": ticket.name,
                "channel_type": ticket.channel_type,
                "partner_name": ticket.partner_name,
                "account_number": ticket.account_number,
                "cbs_status": ticket.cbs_lookup_status,
            }
        return {"success": False, "error": "Could not create ticket from simulation"}
