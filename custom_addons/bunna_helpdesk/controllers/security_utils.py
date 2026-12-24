# -*- coding: utf-8 -*-
import collections
import json
import logging
import re
import threading
import time

from odoo.http import request

_SENSITIVE_VALUE_RE = re.compile(
    r"(?i)"
    r"((?:authorization|x-api-key|api[_-]?key|access[_-]?token|refresh[_-]?token|bearer|token|secret|password|passwd|pwd)"
    r"\s*[:=]\s*(?:bearer\s+)?)"
    r"(['\"]?[^\s,;'\"]+['\"]?)"
)
_BEARER_RE = re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._\-~+/=]{6,})")


def mask_secret(value, keep_prefix=0, keep_suffix=0):
    """Mask sensitive values before writing to diagnostic logs."""
    if value is None:
        return "***"
    text = str(value)
    if not text:
        return "***"
    if len(text) <= keep_prefix + keep_suffix + 2:
        return "***"
    prefix = text[:keep_prefix] if keep_prefix > 0 else ""
    suffix = text[-keep_suffix:] if keep_suffix > 0 else ""
    return f"{prefix}***{suffix}"


def redact_sensitive_text(text):
    """Redact credentials, tokens, API keys, and passwords from log strings."""
    if not text:
        return ""
    cleaned = _BEARER_RE.sub(r"\1***", str(text))
    cleaned = _SENSITIVE_VALUE_RE.sub(r"\1***", cleaned)
    return cleaned


class SensitiveDataLogFilter(logging.Filter):
    """Logging filter that masks secrets in log messages and args."""

    def filter(self, record):
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_sensitive_text(a) if isinstance(a, str) else a
                    for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_sensitive_text(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS = {}
_LAST_PRUNE_TS = 0.0

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?[\d\s\-\(\)]{6,24}$")
_ACCT_RE = re.compile(r"^[A-Za-z0-9\-]{5,32}$")


def get_client_ip():
    """Return best-effort client IP address for rate limiting."""
    xff = (request.httprequest.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        return xff.split(",")[0].strip() or "unknown"
    return (request.httprequest.remote_addr or "unknown").strip()


def check_rate_limit(scope, key, limit=60, window_seconds=60):
    """Thread-safe sliding-window rate limiter.

    Returns (allowed: bool, retry_after_seconds: int).
    """
    global _LAST_PRUNE_TS
    now = time.monotonic()
    cutoff = now - window_seconds
    bucket_key = f"{scope}:{key}"

    with _RATE_LOCK:
        if now - _LAST_PRUNE_TS > max(window_seconds, 300):
            stale_keys = [
                k for k, dq in _RATE_BUCKETS.items()
                if not dq or dq[-1] < cutoff
            ]
            for k in stale_keys:
                _RATE_BUCKETS.pop(k, None)
            _LAST_PRUNE_TS = now

        dq = _RATE_BUCKETS.get(bucket_key)
        if dq is None:
            dq = collections.deque()
            _RATE_BUCKETS[bucket_key] = dq

        while dq and dq[0] < cutoff:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, int(dq[0] + window_seconds - now) + 1)
            return False, retry_after

        dq.append(now)
        return True, 0


def parse_json_object(raw_data, max_bytes=262144, allow_empty=False):
    """Parse raw request bytes as a JSON dict within size limits.

    Returns (payload_dict_or_None, error_msg_or_None, http_status_code).
    """
    if not raw_data:
        if allow_empty:
            return {}, None, 200
        return None, "Empty request body", 400

    if len(raw_data) > max_bytes:
        return None, f"Payload exceeds maximum allowed size ({max_bytes} bytes)", 413

    try:
        parsed = json.loads(raw_data.decode("utf-8"))
    except Exception:
        return None, "Invalid JSON payload", 400

    if not isinstance(parsed, dict):
        return None, "JSON object expected", 400

    return parsed, None, 200


def validate_chatbot_payload(payload):
    """Validate incoming chatbot/widget JSON payload structure, types, and field bounds.

    Returns (sanitized_data_or_None, error_msg_or_None).
    """
    if not isinstance(payload, dict):
        return None, "JSON object expected"

    visitor = payload.get("visitor")
    if visitor is not None and not isinstance(visitor, dict):
        return None, "'visitor' must be a JSON object"
    visitor = visitor or {}

    msg_obj = payload.get("message")
    if msg_obj is not None and not isinstance(msg_obj, (str, dict)):
        return None, "'message' must be a string or JSON object"

    text_limits = {
        "subject": 255,
        "description": 10000,
        "transcript": 50000,
        "full_name": 120,
        "name": 120,
        "email": 160,
        "phone": 32,
        "mobile": 32,
        "account_number": 32,
        "session_id": 120,
        "thread_id": 120,
        "message_id": 120,
    }
    for key, max_len in text_limits.items():
        val = payload.get(key)
        if val is not None:
            if isinstance(val, (dict, list, bool)):
                return None, f"Invalid type for field '{key}'"
            if len(str(val)) > max_len:
                return None, f"Field '{key}' exceeds maximum length ({max_len})"

    raw_msg_text = ""
    if isinstance(msg_obj, dict):
        raw_text_val = msg_obj.get("text")
        if raw_text_val is not None:
            if not isinstance(raw_text_val, str):
                return None, "'message.text' must be a string"
            if len(raw_text_val) > 10000:
                return None, "'message.text' exceeds maximum length (10000)"
            raw_msg_text = raw_text_val.strip()
    elif isinstance(msg_obj, str):
        if len(msg_obj) > 10000:
            return None, "'message' exceeds maximum length (10000)"
        raw_msg_text = msg_obj.strip()

    for vkey in ("name", "email", "phone", "id"):
        vval = visitor.get(vkey)
        if vval is not None and isinstance(vval, (dict, list, bool)):
            return None, f"Invalid type for 'visitor.{vkey}'"

    subject = (payload.get("subject") or "").strip()
    description = (payload.get("description") or raw_msg_text or "").strip()
    transcript = (payload.get("transcript") or "").strip()
    full_name = (payload.get("full_name") or payload.get("name") or visitor.get("name") or "").strip()[:120]
    email = (payload.get("email") or visitor.get("email") or "").strip()[:160]
    phone = (payload.get("phone") or payload.get("mobile") or visitor.get("phone") or "").strip()[:32]
    account_number = (payload.get("account_number") or "").strip()[:32]
    session_id = str(payload.get("session_id") or payload.get("thread_id") or visitor.get("id") or "").strip()[:120]
    message_id = str(payload.get("message_id") or "").strip()[:120]

    if email and not _EMAIL_RE.match(email):
        return None, "Invalid 'email' format"
    if phone and not _PHONE_RE.match(phone):
        return None, "Invalid 'phone' format"
    if account_number and not _ACCT_RE.match(account_number):
        return None, "Invalid 'account_number' format"

    if not (subject or description or transcript):
        return None, "At least one of 'subject', 'description', 'message', or 'transcript' is required"

    sanitized = {
        "subject": subject or None,
        "description": description or None,
        "transcript": transcript or None,
        "full_name": full_name or None,
        "email": email or None,
        "phone": phone or None,
        "account_number": account_number or None,
        "session_id": session_id or None,
        "message_id": message_id or None,
    }
    if visitor:
        sanitized["visitor"] = visitor
    return sanitized, None
