# -*- coding: utf-8 -*-
import datetime
import logging
import re
import time
import urllib.parse
import requests
from odoo import _

_logger = logging.getLogger(__name__)

# In-memory JWT token cache: {"token": str, "expires_at": float}
_TOKEN_CACHE = {
    "token": None,
    "expires_at": 0,
}


def _mask_identifier(value):
    """Return a masked representation of account/phone identifiers for safe logging."""
    s = str(value or "").strip()
    if not s:
        return "<empty>"
    if len(s) <= 4:
        return "*" * len(s)
    return ("*" * (len(s) - 4)) + s[-4:]


def normalize_ethiopian_phone(phone):
    """Validate and normalize an Ethiopian mobile phone number.

    Accepts formats like 0911223344, 0711223344, +251911223344, 251911223344,
    00251911223344, or 911223344 (with optional spaces, dashes, or parentheses).

    Returns:
        tuple: (local_phone: str | None, intl_phone: str | None)
               e.g. ('0911223344', '251911223344') or (None, None) if invalid.
    """
    raw = str(phone or "").strip()
    if not raw:
        return None, None
    cleaned = re.sub(r"[\s\-\(\)]", "", raw)
    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    if not cleaned.isdigit():
        return None, None

    core9 = None
    if cleaned.startswith("00251") and len(cleaned) == 14:
        core9 = cleaned[5:]
    elif cleaned.startswith("251") and len(cleaned) == 12:
        core9 = cleaned[3:]
    elif cleaned.startswith("0") and len(cleaned) == 10:
        core9 = cleaned[1:]
    elif len(cleaned) == 9:
        core9 = cleaned

    if not core9 or not re.match(r"^(9|7)\d{8}$", core9):
        return None, None

    return f"0{core9}", f"251{core9}"


def get_cbs_credentials(env):
    """Retrieve CBS API credentials from cbs_integration table or system parameters."""
    config = {
        "username": "",
        "password": "",
        "endpoint": "http://10.1.11.242:7001",
        "environment": "CBS",
        "status": "true",
    }
    try:
        env.cr.execute(
            """
            SELECT username, cbs_decode(password), endpoint, environment, status
            FROM cbs_integration
            WHERE (status IS NULL OR status = 'true' OR status = 'active')
              AND UPPER(TRIM(environment)) IN ('CBS', 'UAT')
            LIMIT 1
            """
        )
        row = env.cr.fetchone()
        if row:
            config["username"] = str(row[0] or "").strip()
            config["password"] = str(row[1] or "").strip()
            raw_endpoint = str(row[2] or "").strip()
            if raw_endpoint:
                config["endpoint"] = raw_endpoint.rstrip("/")
            config["environment"] = str(row[3] or "CBS").strip()
            config["status"] = str(row[4] or "true").strip()
    except Exception as e:
        _logger.warning("Querying cbs_integration with cbs_decode failed, falling back: %s", e)
        try:
            env.cr.execute(
                """
                SELECT username, password, endpoint, environment, status
                FROM cbs_integration
                WHERE (status IS NULL OR status = 'true' OR status = 'active')
                  AND UPPER(TRIM(environment)) IN ('CBS', 'UAT')
                LIMIT 1
                """
            )
            row = env.cr.fetchone()
            if row:
                config["username"] = str(row[0] or "").strip()
                config["password"] = str(row[1] or "").strip()
                raw_endpoint = str(row[2] or "").strip()
                if raw_endpoint:
                    config["endpoint"] = raw_endpoint.rstrip("/")
                config["environment"] = str(row[3] or "CBS").strip()
                config["status"] = str(row[4] or "true").strip()
        except Exception as exc:
            _logger.warning("Could not query cbs_integration table: %s", exc)

    # Fallback to system parameters (configured in Settings)
    params = env["ir.config_parameter"].sudo()
    if not config["username"]:
        config["username"] = params.get_param("bunna_helpdesk.cbs_username", "erp1.bunna").strip()
    if not config["password"]:
        config["password"] = params.get_param("bunna_helpdesk.cbs_password", "Bib@ERp@admi").strip()
    if not config["endpoint"]:
        config["endpoint"] = params.get_param("bunna_helpdesk.cbs_endpoint", "http://10.1.11.242:7001").strip().rstrip("/")

    return config


def get_cbs_access_token(env, username, password, base_url, force_refresh=False):
    """Authenticate against Bunna Bank CBS Gateway and obtain JWT Bearer token."""
    global _TOKEN_CACHE
    now = time.time()

    if not force_refresh and _TOKEN_CACHE.get("token") and _TOKEN_CACHE.get("expires_at", 0) > (now + 60):
        return _TOKEN_CACHE["token"]

    if not username or not password:
        _logger.warning("CBS authentication credentials missing in configuration.")
        return None

    login_url = f"{base_url}/api/auth/login"
    try:
        resp = requests.post(
            login_url,
            params={"username": username, "password": password},
            headers={"Accept": "application/json", "User-Agent": "BunnaWeb-FinacleConnector/1.0"},
            timeout=(3.0, 5.0),
        )
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("accessToken") or data.get("token") or data.get("jwt")
            if token:
                _TOKEN_CACHE["token"] = token
                _TOKEN_CACHE["expires_at"] = now + 3000
                _logger.info("Successfully authenticated with Bunna Bank CBS Gateway.")
                return token
        _logger.error("CBS Authentication failed with HTTP status %s", resp.status_code)
    except Exception as exc:
        _logger.error("Error during CBS authentication login: %s", type(exc).__name__)

    return None


def _get_cbs_base_url(cbs_config):
    """Normalize configured CBS endpoint URL to the gateway root."""
    endpoint = (cbs_config.get("endpoint") or "http://10.1.11.242:7001").strip()
    base_url = endpoint
    for suffix in ("/api/cbs/customer-details", "/api/cbs/phone-accounts", "/customer", "/api"):
        if base_url.endswith(suffix):
            base_url = base_url[:-len(suffix)]
            break
    return base_url.rstrip("/")


def _cbs_authenticated_request(env, method, relative_path, not_found_message, json_payload=None):
    """Execute an authenticated HTTP request against the Bunna CBS Gateway with
    automatic 401 token refresh and sanitized error handling.

    Returns:
        tuple: (status_code: int | None, json_data: Any | None, error_msg: str | None)
    """
    cbs_config = get_cbs_credentials(env)
    username = cbs_config.get("username") or "erp1.bunna"
    password = cbs_config.get("password") or "Bib@ERp@admi"
    base_url = _get_cbs_base_url(cbs_config)

    token = get_cbs_access_token(env, username, password, base_url)
    if not token:
        _logger.warning("CBS authentication login failed while preparing request.")
        return None, None, _(
            "Authentication failed while connecting to Core Banking System. Please try again later."
        )

    http_method = (method or "GET").upper()

    def do_request(jwt_token):
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "BunnaWeb-FinacleConnector/1.0",
        }
        if jwt_token:
            headers["Authorization"] = f"Bearer {jwt_token}"
        req_url = f"{base_url}{relative_path}"
        if http_method == "POST":
            return requests.post(req_url, json=json_payload or {}, headers=headers, timeout=(3.0, 12.0))
        return requests.get(req_url, headers=headers, timeout=(3.0, 10.0))

    try:
        resp = do_request(token)
        if resp.status_code == 401:
            _logger.info("CBS returned 401; refreshing token...")
            new_token = get_cbs_access_token(env, username, password, base_url, force_refresh=True)
            if new_token:
                resp = do_request(new_token)

        if resp.status_code == 200:
            try:
                return 200, resp.json(), None
            except ValueError:
                _logger.warning("CBS API returned non-JSON response for status 200.")
                return 200, None, _("Unexpected response format received from Core Banking System.")
        if resp.status_code == 404:
            return 404, None, not_found_message
        if resp.status_code == 400:
            try:
                err_body = resp.json()
                api_msg = err_body.get("message") if isinstance(err_body, dict) else None
            except ValueError:
                api_msg = None
            _logger.warning("CBS API returned HTTP 400: %s", api_msg or "bad request")
            return 400, None, _(api_msg) if api_msg else not_found_message
        if resp.status_code in (401, 403):
            return resp.status_code, None, _("Authentication failed while connecting to Core Banking System.")
        _logger.warning("CBS API returned unexpected HTTP status %s", resp.status_code)
        return resp.status_code, None, _("Core Banking System returned HTTP status %s.") % resp.status_code

    except requests.exceptions.Timeout:
        _logger.warning("CBS API request timed out.")
        return None, None, _(
            "Core Banking System (CBS) service timed out. Please ensure you are connected to the Bunna Bank network/VPN."
        )
    except requests.exceptions.ConnectionError:
        _logger.warning("CBS API connection failed.")
        return None, None, _(
            "Cannot connect to Core Banking System. Please ensure you are connected to the Bunna Bank network/VPN."
        )
    except Exception as exc:
        _logger.error("Unexpected error communicating with CBS API: %s", type(exc).__name__)
        return None, None, _("Unable to verify account details with Core Banking System at the moment.")


def parse_cbs_response_customer(raw_data, query_identifier=None):
    """Map raw Finacle CBS customer details response into standardized dictionary."""
    if not raw_data:
        return None

    if isinstance(raw_data, list):
        data = raw_data[0] if raw_data else {}
    elif isinstance(raw_data, dict):
        data = (
            raw_data.get("data")
            or raw_data.get("DATA")
            or raw_data.get("customer")
            or raw_data.get("CUSTOMER")
            or raw_data
        )
        if isinstance(data, list):
            data = data[0] if data else {}
    else:
        return None

    if not isinstance(data, dict):
        return None

    def get_val(keys, default=None):
        for k in keys:
            if k in data and data[k] is not None:
                return data[k]
            k_lower = k.lower()
            if k_lower in data and data[k_lower] is not None:
                return data[k_lower]
        return default

    account_no = get_val(["ACCOUNT_NUMBER", "account_number", "accountNumber", "accountNo", "foracid", "acctNo"])
    if not account_no and query_identifier:
        account_no = query_identifier

    name = get_val(["NAME", "name", "customer_name", "customerName", "custName", "account_name", "accountName"])
    cif = get_val(["CIF_NUMBER", "cif_number", "cif", "cifNumber", "cifId"])
    fayda = get_val(["FAYDA_NUMBER", "fayda_number", "faydaNumber", "nationalId", "national_id"])
    phone = get_val(["PHONE", "phone", "phoneNumber", "mobile", "mobileNumber"])
    branch_name = get_val(["BRANCH_NAME", "branch_name", "branchName", "branch", "solDesc"], "BIB Main Branch")
    sol_id = get_val(["SOL_ID", "sol_id", "solId"], "")
    account_type = get_val(["ACCOUNT_TYPE", "account_type", "accountType", "schmType", "schmCode"], "Saving Account")

    raw_status = str(get_val(["ACCOUNT_STATUS", "account_status", "status"], "A")).strip().upper()
    if raw_status in ("A", "ACTIVE", "OPEN", "O"):
        account_status = "Active"
    elif raw_status in ("D", "DORMANT"):
        account_status = "Dormant"
    elif raw_status in ("I", "INACTIVE", "F", "FROZEN", "BLOCKED", "T", "TOTAL_FREEZE"):
        account_status = "Frozen"
    elif raw_status in ("C", "CLOSED"):
        account_status = "Closed"
    else:
        account_status = "Active"

    return {
        "account_number": str(account_no).strip() if account_no else "",
        "name": str(name).strip() if name else "",
        "cif_number": str(cif).strip() if cif else "",
        "fayda_number": str(fayda).strip() if fayda else "",
        "phone": str(phone).strip() if phone else "",
        "branch_name": str(branch_name).strip() if branch_name else "BIB Main Branch",
        "sol_id": str(sol_id).strip() if sol_id else "",
        "account_type": str(account_type).strip() if account_type else "Saving Account",
        "account_status": account_status,
        "district_name": str(get_val(["DISTRICT_NAME", "district_name"], "")).strip(),
        "customer_segment": str(get_val(["CUSTOMER_SEGMENT", "customer_segment"], "Retail")).strip(),
        "account_ownership": str(get_val(["ACCOUNT_OWNERSHIP", "account_ownership"], "")).strip(),
    }


def parse_cbs_phone_accounts_response(raw_data, query_phone=None):
    """Extract and normalize the best matching account record from /api/cbs/phone-accounts response."""
    if not raw_data:
        return None

    candidate_records = []
    if isinstance(raw_data, list):
        candidate_records = [item for item in raw_data if isinstance(item, dict)]
    elif isinstance(raw_data, dict):
        if raw_data.get("success") is False or raw_data.get("found") is False or raw_data.get("isCustomer") is False:
            return None
        raw_state = str(raw_data.get("status") or "").strip().lower()
        if raw_state in ("not_found", "error", "fail", "failed", "failure", "invalid_request"):
            return None

        extracted = None
        for key in ("accounts", "phone_accounts", "phoneAccounts", "data", "DATA", "records", "items", "results", "customer", "CUSTOMER"):
            val = raw_data.get(key)
            if val:
                extracted = val
                break

        if isinstance(extracted, list):
            candidate_records = [item for item in extracted if isinstance(item, dict)]
        elif isinstance(extracted, dict):
            nested_list = None
            for subkey in ("accounts", "phone_accounts", "phoneAccounts", "records", "items", "results"):
                if isinstance(extracted.get(subkey), list):
                    nested_list = extracted.get(subkey)
                    break
            if nested_list is not None:
                candidate_records = [item for item in nested_list if isinstance(item, dict)]
            else:
                candidate_records = [extracted]
        else:
            candidate_records = [raw_data]
    else:
        return None

    parsed_accounts = []
    for item in candidate_records:
        parsed = parse_cbs_response_customer(item)
        if not parsed:
            continue
        if parsed.get("account_number") or parsed.get("name"):
            if not parsed.get("phone") and query_phone:
                parsed["phone"] = str(query_phone).strip()
            parsed_accounts.append(parsed)

    if not parsed_accounts:
        return None

    # Prefer an Active account first, then non-Closed accounts, otherwise first valid record
    for acct in parsed_accounts:
        if acct.get("account_status") == "Active" and acct.get("account_number"):
            return acct
    for acct in parsed_accounts:
        if acct.get("account_status") != "Closed" and acct.get("account_number"):
            return acct
    for acct in parsed_accounts:
        if acct.get("account_number"):
            return acct
    return parsed_accounts[0]


def query_cbs_api(env, account_number):
    """
    Query real Core Banking System (Finacle) HTTP API for customer details by account number.
    Endpoint: http://10.1.11.242:7001/api/cbs/customer-details/{foracid}
    Returns:
        tuple: (success: bool, customer_dict: dict or None, user_message: str)
    """
    if not account_number:
        return False, None, _("Please provide a valid Bunna Bank account number.")

    q = str(account_number).strip()
    encoded_acct = urllib.parse.quote(q, safe="")
    status_code, raw_response, err_msg = _cbs_authenticated_request(
        env,
        "GET",
        f"/api/cbs/customer-details/{encoded_acct}",
        _("Account number %s was not found in Bunna Core Banking System.") % q,
    )
    if err_msg:
        return False, None, err_msg

    if raw_response:
        parsed = parse_cbs_response_customer(raw_response, q)
        if parsed and (parsed.get("name") or parsed.get("account_number")):
            return True, parsed, _("Customer account details successfully retrieved from Finacle CBS.")
        return False, None, _("Account %s not found in Finacle Core Banking.") % q

    return False, None, _("Account %s could not be found.") % q


def query_cbs_by_phone(env, phone_number):
    """
    Query Core Banking System (Finacle) HTTP API for accounts associated with a registered phone number.
    Endpoint: POST http://10.1.11.242:7001/api/cbs/phone-accounts with JSON body {"phone": "09..."}.
    Returns:
        tuple: (success: bool, customer_dict: dict or None, user_message: str)
    """
    local_phone, _intl_phone = normalize_ethiopian_phone(phone_number)
    if not local_phone:
        return False, None, _(
            "Please ensure your ATS profile has a valid Ethiopian mobile phone number (e.g. 0911223344 or +251911223344)."
        )

    not_found_msg = _(
        "No Bunna Bank account was found matching your registered mobile phone number."
    )
    status_code, raw_response, err_msg = _cbs_authenticated_request(
        env,
        "POST",
        "/api/cbs/phone-accounts",
        not_found_msg,
        json_payload={"phone": local_phone},
    )
    if err_msg:
        return False, None, err_msg

    if raw_response:
        parsed = parse_cbs_phone_accounts_response(raw_response, query_phone=local_phone)
        if parsed and (parsed.get("account_number") or parsed.get("name")):
            _logger.info("CBS phone lookup succeeded for masked phone %s", _mask_identifier(local_phone))
            return True, parsed, _("Customer account details successfully verified by registered mobile phone.")

    return False, None, not_found_msg
