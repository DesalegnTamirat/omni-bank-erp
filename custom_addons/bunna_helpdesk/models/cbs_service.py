# -*- coding: utf-8 -*-
import datetime
import logging
import re
import time
import requests
from odoo import _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# In-memory JWT token cache: {"token": str, "expires_at": float}
_TOKEN_CACHE = {
    "token": None,
    "expires_at": 0,
}


_CONFIG_CACHE = {
    "config": None,
    "expires_at": 0,
}

# Negative auth cooldown & pgcrypto availability caches to avoid repeated slow failures during onchange
_TOKEN_FAIL_CACHE = {
    "key": None,
    "until": 0,
}
_CBS_DECODE_STATE = {
    "blocked_until": 0,
}


def get_cbs_credentials(env):
    """Retrieve CBS API credentials securely from cbs_integration or parameters.
    Uses savepoints on the current cursor (or an isolated cursor fallback) so any
    pgcrypto failure never aborts the caller transaction and isn't retried every call.
    """
    global _CONFIG_CACHE
    now = time.time()
    if _CONFIG_CACHE.get("config") and _CONFIG_CACHE.get("expires_at", 0) > now:
        return dict(_CONFIG_CACHE["config"])

    config = {
        "username": "",
        "password": "",
        "endpoint": "",
        "environment": "CBS",
        "status": "true",
    }
    try:
        with env.registry.cursor() as fresh_cr:
            # 1. Try querying cbs_integration with cbs_decode() unless recently known unavailable
            if _CBS_DECODE_STATE["blocked_until"] <= now:
                try:
                    fresh_cr.execute(
                        """
                        SELECT username, cbs_decode(password), endpoint, environment, status
                        FROM cbs_integration
                        WHERE (status IS NULL OR status = 'true' OR status = 'active')
                          AND UPPER(TRIM(environment)) IN ('CBS', 'UAT')
                        LIMIT 1
                        """
                    )
                    row = fresh_cr.fetchone()
                    if row:
                        config["username"] = str(row[0] or "").strip()
                        config["password"] = str(row[1] or "").strip()
                        raw_endpoint = str(row[2] or "").strip()
                        if raw_endpoint:
                            config["endpoint"] = raw_endpoint.rstrip("/")
                        config["environment"] = str(row[3] or "CBS").strip()
                        config["status"] = str(row[4] or "true").strip()
                except Exception as e:
                    fresh_cr.rollback()
                    _CBS_DECODE_STATE["blocked_until"] = now + 300
                    _logger.warning("Querying cbs_integration with cbs_decode failed, falling back: %s", e)

            # 2. If not found or failed, try querying cbs_integration without cbs_decode()
            if not config["username"]:
                try:
                    fresh_cr.execute(
                        """
                        SELECT username, password, endpoint, environment, status
                        FROM cbs_integration
                        WHERE (status IS NULL OR status = 'true' OR status = 'active')
                          AND UPPER(TRIM(environment)) IN ('CBS', 'UAT')
                        LIMIT 1
                        """
                    )
                    row = fresh_cr.fetchone()
                    if row:
                        config["username"] = str(row[0] or "").strip()
                        config["password"] = str(row[1] or "").strip()
                        raw_endpoint = str(row[2] or "").strip()
                        if raw_endpoint:
                            config["endpoint"] = raw_endpoint.rstrip("/")
                        config["environment"] = str(row[3] or "CBS").strip()
                        config["status"] = str(row[4] or "true").strip()
                except Exception as exc:
                    fresh_cr.rollback()
                    _logger.warning("Could not query cbs_integration table: %s", exc)
    except Exception as exc:
        _logger.warning("Could not open isolated database cursor (%s)", type(exc).__name__)

    # 3. Fallback to system parameters (configured by Administrator in Settings)
    try:
        params = env["ir.config_parameter"].sudo()
        if not config["username"]:
            config["username"] = params.get_param("bunna_helpdesk.cbs_username", "").strip()
        if not config["password"]:
            config["password"] = params.get_param("bunna_helpdesk.cbs_password", "").strip()
        if not config["endpoint"]:
            config["endpoint"] = params.get_param("bunna_helpdesk.cbs_endpoint", "").strip().rstrip("/")
    except Exception as exc:
        _logger.warning("Could not query ir.config_parameter: %s", exc)

    if config.get("endpoint"):
        _CONFIG_CACHE["config"] = dict(config)
        _CONFIG_CACHE["expires_at"] = now + 300
    return config


def get_cbs_access_token(env, username, password, base_url, force_refresh=False):
    """
    Authenticate against Bunna Bank Inhouse API / LDAP gateway and obtain JWT Bearer token.
    Reuses cached token if valid, and briefly throttles repeated failed logins during onchange.
    """
    global _TOKEN_CACHE
    now = time.time()

    # Reuse cached token if valid for at least 60 more seconds
    if not force_refresh and _TOKEN_CACHE.get("token") and _TOKEN_CACHE.get("expires_at", 0) > (now + 60):
        return _TOKEN_CACHE["token"]

    if not username or not password:
        _logger.warning("CBS credentials missing for authentication.")
        return None

    fail_key = (str(base_url or ""), str(username or ""), str(password or ""))
    if not force_refresh and _TOKEN_FAIL_CACHE["key"] == fail_key and _TOKEN_FAIL_CACHE["until"] > now:
        return None

    login_url = f"{base_url}/api/auth/login"
    try:
        resp = requests.post(
            login_url,
            params={"username": username, "password": password},
            headers={"Accept": "application/json", "User-Agent": "BunnaHelpdesk-FinacleConnector/1.0"},
            timeout=(2.0, 4.0),
        )
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("accessToken") or data.get("token") or data.get("jwt")
            if token:
                # Default JWT validity is typically 1-2 hours; cache for 50 minutes (3000 seconds)
                _TOKEN_CACHE["token"] = token
                _TOKEN_CACHE["expires_at"] = now + 3000
                _TOKEN_FAIL_CACHE["key"] = None
                _TOKEN_FAIL_CACHE["until"] = 0
                _logger.info("Successfully authenticated with Bunna Bank CBS Gateway and established session.")
                return token
        _TOKEN_FAIL_CACHE["key"] = fail_key
        _TOKEN_FAIL_CACHE["until"] = now + 15
        _logger.error("CBS Authentication failed at %s with status %s", login_url, resp.status_code)
    except Exception as exc:
        _TOKEN_FAIL_CACHE["key"] = fail_key
        _TOKEN_FAIL_CACHE["until"] = now + 15
        _logger.error("Error during CBS authentication login (%s)", type(exc).__name__)

    return None


def parse_cbs_response_customer(raw_data, query_identifier=None, id_type="account"):
    """
    Normalize and map raw CBS / Finacle response data into standardized dictionary.
    Handles exact Finacle production response format:
    {
      "ACCOUNT_NUMBER": "1019501012030",
      "CIF_NUMBER": "100271122",
      "FAYDA_NUMBER": "6/440/3/1",
      "PHONE": "0912211913",
      "NAME": "YONAS GOSA DIBARGACHEW",
      "EMAIL": null,
      "ACCOUNT_TYPE": "Saving Account",
      "ACCOUNT_STATUS": "I",
      "CUSTOMER_SEGMENT": "Retail",
      "PREFERRED_LANGUAGE": "AMH",
      "SOL_ID": "101",
      "BRANCH_NAME": "BIB MAIN BRANCH",
      "DISTRICT_NAME": "South Addis Ababa",
      "ACCT_OPN_DATE": "2017-07-20T00:00:00",
      "MODE_OF_OPER_CODE": "SINGL",
      "AGE": 56
    }
    """
    if not raw_data:
        return None

    # Handle wrapped structures (e.g. {"data": {...}}, {"customer": {...}}, or list of records)
    if isinstance(raw_data, list):
        data = raw_data[0] if raw_data else {}
    elif isinstance(raw_data, dict):
        data = (
            raw_data.get("data")
            or raw_data.get("DATA")
            or raw_data.get("customer")
            or raw_data.get("CUSTOMER")
            or raw_data.get("customerProfile")
            or raw_data.get("CustomerProfile")
            or raw_data
        )
        if isinstance(data, list):
            data = data[0] if data else {}
    else:
        return None

    if not isinstance(data, dict):
        return None

    # Helper for case-insensitive dictionary key access
    def get_val(keys, default=None):
        for k in keys:
            if k in data and data[k] is not None:
                return data[k]
            k_lower = k.lower()
            if k_lower in data and data[k_lower] is not None:
                return data[k_lower]
            k_upper = k.upper()
            if k_upper in data and data[k_upper] is not None:
                return data[k_upper]
        return default

    # 1. Customer Name
    name = get_val(["NAME", "name", "customerName", "customer_name", "fullName", "custName"])
    if not name and query_identifier:
        name = f"Bunna Customer ({query_identifier})"

    # 2. Account Number
    account_no = get_val(["ACCOUNT_NUMBER", "account_number", "accountNumber", "accountNo", "foracid", "acctNo"])
    if not account_no and id_type == "account" and query_identifier:
        account_no = query_identifier

    # 3. CIF Number
    cif = get_val(["CIF_NUMBER", "cif_number", "cif", "cifNumber", "cifId", "cust_id", "custId"])
    if not cif and id_type == "cif" and query_identifier:
        cif = query_identifier

    # 4. Fayda / National ID Number
    fayda = get_val(["FAYDA_NUMBER", "fayda_number", "faydaNumber", "nationalId", "national_id", "fan"])
    if not fayda and id_type == "fayda" and query_identifier:
        fayda = query_identifier

    # 5. Phone / Mobile
    phone = get_val(["PHONE", "phone", "phoneNumber", "mobile", "mobileNumber", "partner_phone"])
    if not phone and id_type == "phone" and query_identifier:
        phone = query_identifier

    # 6. Email
    email = get_val(["EMAIL", "email", "emailAddress", "email_address"])
    email_str = str(email).strip() if email else False

    # 7. Age (Direct integer or computed from DOB)
    raw_age = get_val(["AGE", "age", "customerAge", "customer_age"])
    age = 0
    if raw_age is not None:
        try:
            age = int(raw_age)
        except (ValueError, TypeError):
            age = 0

    if not age:
        dob_str = get_val(["DOB", "dob", "dateOfBirth", "birthDate", "BIRTH_DATE"])
        if dob_str:
            for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%Y"):
                try:
                    dob = datetime.datetime.strptime(str(dob_str)[:19], fmt).date()
                    today = datetime.date.today()
                    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
                    break
                except ValueError:
                    continue

    # 8. District Name
    district_name = get_val(["DISTRICT_NAME", "district_name", "districtName", "district", "zone"], "")

    # 9. Branch Name & SOL ID
    branch_name = get_val(["BRANCH_NAME", "branch_name", "branchName", "branch", "solDesc"], "")
    sol_id = get_val(["SOL_ID", "sol_id", "solId"], "")

    # 10. Account Type / Product
    raw_acct_type = get_val(["ACCOUNT_TYPE", "account_type", "accountType", "schmType", "schmCode"])
    account_type = str(raw_acct_type).strip() if raw_acct_type else False

    # 11. Account Status
    # Standard Finacle status codes:
    # A = Active / Open, I = Inactive / Frozen, D = Dormant, F = Frozen, C = Closed, T = Total Freeze
    raw_status = str(get_val(["ACCOUNT_STATUS", "account_status", "accountStatus", "status"]) or "").strip().upper()
    if raw_status in ("A", "ACTIVE", "OPEN", "O"):
        account_status = "active"
    elif raw_status in ("D", "DORMANT"):
        account_status = "dormant"
    elif raw_status in ("I", "INACTIVE", "F", "FROZEN", "BLOCKED", "T", "TOTAL_FREEZE"):
        account_status = "frozen"
    elif raw_status in ("C", "CLOSED"):
        account_status = "closed"
    else:
        account_status = False

    # 12. Customer Segment
    raw_segment = str(get_val(["CUSTOMER_SEGMENT", "customer_segment", "customerSegment", "segment"]) or "").strip().lower()
    if not raw_segment:
        customer_segment = False
    elif "sme" in raw_segment or "commercial" in raw_segment:
        customer_segment = "sme"
    elif "corp" in raw_segment:
        customer_segment = "corporate"
    elif "vip" in raw_segment or "hnw" in raw_segment or "diaspora" in raw_segment:
        customer_segment = "vip"
    elif "youth" in raw_segment or "student" in raw_segment:
        customer_segment = "youth"
    elif "staff" in raw_segment or "employee" in raw_segment:
        customer_segment = "staff"
    elif "retail" in raw_segment or "indiv" in raw_segment:
        customer_segment = "retail"
    else:
        customer_segment = False

    # 13. Preferred Language
    # AMH = Amharic, ENG = English, ORO/ORM = Afan Oromo, TIG = Tigrigna, SOM = Somali
    raw_lang = str(get_val(["PREFERRED_LANGUAGE", "preferred_language", "preferredLanguage", "language"]) or "").strip().upper()
    if not raw_lang:
        preferred_language = False
    elif "ENG" in raw_lang:
        preferred_language = "english"
    elif "ORO" in raw_lang or "ORM" in raw_lang or "AFAN" in raw_lang:
        preferred_language = "afan_oromo"
    elif "TIG" in raw_lang:
        preferred_language = "tigrigna"
    elif "SOM" in raw_lang:
        preferred_language = "somali"
    elif "AMH" in raw_lang:
        preferred_language = "amharic"
    else:
        preferred_language = False

    # 14. Account Ownership
    account_ownership = str(get_val(["ACCOUNT_OWNERSHIP", "account_ownership", "accountOwnership", "ownership", "ownershipType"], "")).strip() or False

    # 15. Mode of Operation Code
    mode_of_oper_code = str(get_val(["MODE_OF_OPER_CODE", "mode_of_oper_code", "modeOfOperCode", "modeOfOperation"], "")).strip() or False

    # 16. Account Opening Date
    raw_opn_date = get_val(["ACCT_OPN_DATE", "acct_opn_date", "acctOpnDate", "accountOpenDate", "openDate"])
    acct_opn_date = False
    if raw_opn_date:
        raw_str = str(raw_opn_date).strip()
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%Y"):
            try:
                dt = datetime.datetime.strptime(raw_str[:19], fmt)
                acct_opn_date = dt.date().isoformat()
                break
            except (ValueError, TypeError):
                continue
        if not acct_opn_date and len(raw_str) >= 10:
            acct_opn_date = raw_str[:10]

    # 17. Customer Type Description
    raw_cust_type = get_val(["CUSTOMER_SEGMENT", "customer_segment", "customerType", "custType", "CUSTOMER_TYPE"])
    customer_type = str(raw_cust_type).strip() if raw_cust_type else False

    return {
        "name": str(name).strip() if name else False,
        "account_number": str(account_no).strip() if account_no else False,
        "cif_number": str(cif).strip() if cif else False,
        "fayda_number": str(fayda).strip() if fayda else False,
        "phone": str(phone).strip() if phone else False,
        "email": email_str or False,
        "age": age,
        "district_name": str(district_name).strip() if district_name else False,
        "branch_name": str(branch_name).strip() if branch_name else False,
        "sol_id": str(sol_id).strip() if sol_id else False,
        "customer_type": customer_type,
        "account_type": account_type,
        "account_status": account_status,
        "customer_segment": customer_segment,
        "preferred_language": preferred_language,
        "acct_opn_date": acct_opn_date,
        "mode_of_oper_code": mode_of_oper_code,
        "account_ownership": account_ownership,
    }


def query_cbs_api(env, identifier, id_type="account"):
    """
    Query the real Core Banking System (Finacle) HTTP API.
    Authenticates dynamically with JWT Bearer token and fetches live customer details.
    Supports:
      1. Query by phone number via /api/cbs/phone-accounts and /api/cbs/customer-details/{foracid}
      2. Query by 13-digit account number (FORACID) via /api/cbs/customer-details/{foracid}
    Returns:
        tuple: (success: bool, customer_dict: dict or None, user_message: str)
    """
    if not identifier:
        return False, None, _("Please provide a customer identifier (Account, CIF, Fayda, or Phone).")

    q = str(identifier).strip()
    digits = re.sub(r"\D", "", q)

    # Normalize phone number (Ethiopian format: exactly 10 digits starting with 09 or 07)
    clean_phone = digits
    if clean_phone.startswith("251") and len(clean_phone) == 12:
        clean_phone = "0" + clean_phone[3:]
    elif len(clean_phone) == 9 and clean_phone.startswith(("9", "7")):
        clean_phone = "0" + clean_phone

    is_phone_query = bool(
        id_type == "phone"
        or (id_type != "account" and len(clean_phone) == 10 and clean_phone.startswith(("09", "07")))
    )

    # Retrieve real credentials from cbs_integration table or configuration
    cbs_config = get_cbs_credentials(env)
    endpoint = cbs_config.get("endpoint")
    username = cbs_config.get("username")
    password = cbs_config.get("password")

    if not endpoint:
        return False, None, _("Core Banking System (CBS) endpoint is not configured. Please configure CBS in Settings.")

    # Determine base host URL (e.g. https://cbs-gateway-host:7001)
    base_url = endpoint
    for suffix in ("/api/cbs/customer-details", "/customer", "/api"):
        if base_url.endswith(suffix):
            base_url = base_url[:-len(suffix)]
            break
    base_url = base_url.rstrip("/")

    # Step 1: Obtain JWT Token (with cached token support)
    token = get_cbs_access_token(env, username, password, base_url)
    if not token:
        _logger.warning("CBS authentication login failed for user '%s' at '%s'", username, base_url)
        return False, None, _("Authentication failed while connecting to Core Banking System. Please verify credentials (user: %s).") % username

    def get_auth_headers(jwt_token):
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "BunnaHelpdesk-FinacleConnector/1.0",
            "Authorization": f"Bearer {jwt_token}",
        }

    raw_response = None
    account_lookup_foracid = None

    try:
        # Case A: Phone lookup via /api/cbs/phone-accounts
        if is_phone_query:
            if not (len(clean_phone) == 10 and clean_phone.startswith(("09", "07"))):
                return False, None, _("Phone number must be 10 digits starting with 09 or 07 (e.g. 0912345678).")

            headers = get_auth_headers(token)
            phone_url = f"{base_url}/api/cbs/phone-accounts"
            phone_resp = requests.post(phone_url, json={"phone": clean_phone}, headers=headers, timeout=(3.0, 5.0))

            if phone_resp.status_code == 401:
                new_token = get_cbs_access_token(env, username, password, base_url, force_refresh=True)
                if new_token:
                    token = new_token
                    headers = get_auth_headers(new_token)
                    phone_resp = requests.post(phone_url, json={"phone": clean_phone}, headers=headers, timeout=(3.0, 5.0))

            if phone_resp.status_code == 200:
                phone_data = phone_resp.json()
                accounts = phone_data.get("accounts") or []
                if accounts and isinstance(accounts, list) and accounts[0].get("foracid"):
                    account_lookup_foracid = str(accounts[0]["foracid"]).strip()
                else:
                    return False, None, _("No active Core Banking accounts found for phone %s.") % q
            elif phone_resp.status_code == 404:
                return False, None, _("No Core Banking customer found for phone %s.") % q
            else:
                err_msg = ""
                try:
                    err_msg = phone_resp.json().get("message", "")
                except Exception:
                    pass
                return False, None, err_msg or (_("No active Core Banking accounts found for phone %s.") % q)
        else:
            # Case B: Direct Account Number lookup
            if len(digits) != 13:
                return False, None, _("Account number (foracid) must be exactly 13 digits.")
            account_lookup_foracid = digits

        # Fetch full customer details using the 13-digit foracid
        if account_lookup_foracid:
            headers = get_auth_headers(token)
            req_url = f"{base_url}/api/cbs/customer-details/{account_lookup_foracid}"
            resp = requests.get(req_url, headers=headers, timeout=(3.0, 5.0))

            if resp.status_code == 401:
                new_token = get_cbs_access_token(env, username, password, base_url, force_refresh=True)
                if new_token:
                    headers = get_auth_headers(new_token)
                    resp = requests.get(req_url, headers=headers, timeout=(3.0, 5.0))

            if resp.status_code == 200:
                raw_response = resp.json()
            elif resp.status_code == 404:
                return False, None, _("Customer %s not found in Finacle Core Banking.") % account_lookup_foracid
            else:
                err_msg = ""
                try:
                    err_msg = resp.json().get("message", "")
                except Exception:
                    pass
                return False, None, err_msg or (_("CBS returned HTTP %s") % resp.status_code)

    except requests.exceptions.Timeout:
        _logger.warning("CBS API connection timed out to endpoint %s", base_url)
        return False, None, _("Core Banking System (CBS) service timed out (connection exceeded timeout threshold).")
    except requests.exceptions.ConnectionError:
        _logger.warning("CBS API connection failed to endpoint %s", base_url)
        return False, None, _("Cannot connect to Core Banking System. Please verify network or VPN connection.")
    except Exception as exc:
        _logger.error("Unexpected error querying CBS API (%s)", type(exc).__name__)
        return False, None, _("Error communicating with Core Banking System (%s).") % type(exc).__name__

    if raw_response:
        parsed = parse_cbs_response_customer(raw_response, q, id_type)
        if parsed and (parsed.get("name") or parsed.get("account_number") or parsed.get("cif_number")):
            return True, parsed, _("Customer profile successfully retrieved from Finacle CBS.")
        return False, None, _("Customer %s not found in Finacle Core Banking.") % q

    return False, None, _("Customer %s could not be found in Core Banking System.") % q
