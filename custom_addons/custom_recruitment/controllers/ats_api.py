# -*- coding: utf-8 -*-
import json
import logging
import re
import time
import requests
from odoo import http, fields
from odoo.http import request

_logger = logging.getLogger(__name__)

DEFAULT_API_SECRET_KEY = "Bunna_ATS_Secret_2026"
DEFAULT_ONBOARDING_URL = "https://onboardingportal.bunnabanksc.com/"

# In-memory JWT token cache
_CBS_TOKEN_CACHE = {
    "token": None,
    "expires_at": 0,
}


def _get_cbs_credentials(env):
    """Retrieve Core Banking System (Finacle CBS) credentials safely from cbs_integration or parameters."""
    config = {
        "username": "erp1.bunna",
        "password": "Bib@ERp@admi",
        "endpoint": "http://10.1.11.242:7001",
        "environment": "CBS",
        "status": "true",
    }
    
    # 1. Try querying cbs_integration with savepoint to prevent transaction aborts
    try:
        with env.cr.savepoint():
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
                config["username"] = str(row[0] or "").strip() or config["username"]
                config["password"] = str(row[1] or "").strip() or config["password"]
                raw_endpoint = str(row[2] or "").strip()
                if raw_endpoint:
                    config["endpoint"] = raw_endpoint.rstrip("/")
                config["environment"] = str(row[3] or "CBS").strip()
                config["status"] = str(row[4] or "true").strip()
    except Exception as e:
        _logger.info("Could not fetch decoded password from cbs_integration: %s", e)
        try:
            with env.cr.savepoint():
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
                    config["username"] = str(row[0] or "").strip() or config["username"]
                    config["password"] = str(row[1] or "").strip() or config["password"]
                    raw_endpoint = str(row[2] or "").strip()
                    if raw_endpoint:
                        config["endpoint"] = raw_endpoint.rstrip("/")
                    config["environment"] = str(row[3] or "CBS").strip()
                    config["status"] = str(row[4] or "true").strip()
        except Exception as exc:
            _logger.info("cbs_integration table query fallback: %s", exc)

    # 2. System parameters fallback
    try:
        params = env["ir.config_parameter"].sudo()
        p_user = params.get_param("bunna_helpdesk.cbs_username") or params.get_param("cbs.username")
        p_pass = params.get_param("bunna_helpdesk.cbs_password") or params.get_param("cbs.password")
        p_end = params.get_param("bunna_helpdesk.cbs_endpoint") or params.get_param("cbs.endpoint")
        if p_user: config["username"] = p_user.strip()
        if p_pass: config["password"] = p_pass.strip()
        if p_end: config["endpoint"] = p_end.strip().rstrip("/")
    except Exception:
        pass

    return config


def _get_cbs_access_token(env, username, password, base_url, force_refresh=False):
    """Authenticate with Bunna Bank CBS Gateway and cache JWT Bearer token."""
    global _CBS_TOKEN_CACHE
    now = time.time()

    if not force_refresh and _CBS_TOKEN_CACHE.get("token") and _CBS_TOKEN_CACHE.get("expires_at", 0) > (now + 60):
        return _CBS_TOKEN_CACHE["token"]

    if not username or not password:
        return None

    login_url = f"{base_url}/api/auth/login"
    try:
        resp = requests.post(
            login_url,
            params={"username": username, "password": password},
            headers={"Accept": "application/json", "User-Agent": "BunnaATS-FinacleConnector/1.0"},
            timeout=3.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("accessToken") or data.get("token") or data.get("jwt")
            if token:
                _CBS_TOKEN_CACHE["token"] = token
                _CBS_TOKEN_CACHE["expires_at"] = now + 3000
                _logger.info("Authenticated with Bunna Bank CBS Gateway successfully.")
                return token
        _logger.warning("CBS auth response status: %s", resp.status_code)
    except Exception as exc:
        _logger.warning("CBS login connection: %s", str(exc))

    return None


def _parse_cbs_customer_response(raw_data, query_identifier=None):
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
    name = get_val(["NAME", "name", "customer_name", "customerName", "custName", "account_name"])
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
        "account_name": str(name).strip() if name else "",
        "cif_number": str(cif).strip() if cif else "",
        "fayda_number": str(fayda).strip() if fayda else "",
        "phone": str(phone).strip() if phone else "",
        "branch_name": str(branch_name).strip() if branch_name else "BIB Main Branch",
        "sol_id": str(sol_id).strip() if sol_id else "",
        "account_type": str(account_type).strip() if account_type else "Saving Account",
        "account_status": account_status,
        "district_name": str(get_val(["DISTRICT_NAME", "district_name"], "")).strip(),
        "customer_segment": str(get_val(["CUSTOMER_SEGMENT", "customer_segment"], "Retail")).strip(),
    }


def query_live_cbs_api(env, identifier):
    """Query Finacle Core Banking System API by account number or phone number.
    Returns: (success: bool, customer_dict: dict or None, message: str, diag: dict)
    """
    diag = {
        "identifier": identifier,
        "endpoint": None,
        "auth_ok": False,
        "http_status": None,
        "error": None,
        "raw_preview": None,
    }
    if not identifier:
        diag["error"] = "No identifier supplied."
        return False, None, "No identifier supplied.", diag

    q = str(identifier).strip()
    cbs_config = _get_cbs_credentials(env)
    endpoint = cbs_config.get("endpoint") or "http://10.1.11.242:7001"
    username = cbs_config.get("username") or "erp1.bunna"
    password = cbs_config.get("password") or "Bib@ERp@admi"

    base_url = endpoint
    for suffix in ("/api/cbs/customer-details", "/customer", "/api"):
        if base_url.endswith(suffix):
            base_url = base_url[:-len(suffix)]
            break
    base_url = base_url.rstrip("/")
    diag["endpoint"] = f"{base_url}/api/cbs/customer-details/{q}"

    token = _get_cbs_access_token(env, username, password, base_url)
    if not token:
        diag["error"] = f"CBS authentication failed or unreachable at {base_url}/api/auth/login (user={username})"
        return False, None, "CBS authentication offline.", diag
    diag["auth_ok"] = True

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "BunnaATS-FinacleConnector/1.0",
    }

    try:
        req_url = f"{base_url}/api/cbs/customer-details/{q}"
        resp = requests.get(req_url, headers=headers, timeout=3.0)
        if resp.status_code == 401:
            token = _get_cbs_access_token(env, username, password, base_url, force_refresh=True)
            if token:
                headers["Authorization"] = f"Bearer {token}"
                resp = requests.get(req_url, headers=headers, timeout=3.0)

        diag["http_status"] = resp.status_code
        diag["raw_preview"] = (resp.text or "")[:300]

        if resp.status_code == 200:
            raw_json = resp.json()
            parsed = _parse_cbs_customer_response(raw_json, q)
            if parsed and (parsed.get("account_number") or parsed.get("account_name") or parsed.get("cif_number")):
                return True, parsed, "Customer account details found in Finacle CBS.", diag
            diag["error"] = "HTTP 200 returned, but response did not contain recognizable account_number/account_name fields."
        elif resp.status_code == 404:
            diag["error"] = f"Finacle CBS returned 404 for {q}"
            return False, None, f"Account {q} not found in CBS.", diag
        else:
            diag["error"] = f"Finacle CBS returned HTTP {resp.status_code}"
    except Exception as exc:
        _logger.warning("CBS query error for %s: %s", q, str(exc))
        diag["error"] = str(exc)

    return False, None, f"No CBS account found for {q}.", diag


def query_cbs_check_phone(env, phone_10digit):
    """Verify whether a 10-digit Ethiopian phone number (09... / 07...) belongs
    to an active Bunna Bank customer via POST /api/cbs/check-phone.
    Returns: (is_customer: bool, message: str, diag: dict)
    """
    diag = {
        "identifier": phone_10digit,
        "endpoint": None,
        "auth_ok": False,
        "http_status": None,
        "error": None,
        "raw_preview": None,
    }
    if not phone_10digit:
        diag["error"] = "No phone number supplied."
        return False, "No phone number supplied.", diag

    cbs_config = _get_cbs_credentials(env)
    endpoint = cbs_config.get("endpoint") or "http://10.1.11.242:7001"
    username = cbs_config.get("username") or "erp1.bunna"
    password = cbs_config.get("password") or "Bib@ERp@admi"

    base_url = endpoint
    for suffix in ("/api/cbs/customer-details", "/customer", "/api"):
        if base_url.endswith(suffix):
            base_url = base_url[:-len(suffix)]
            break
    base_url = base_url.rstrip("/")
    req_url = f"{base_url}/api/cbs/check-phone"
    diag["endpoint"] = req_url

    token = _get_cbs_access_token(env, username, password, base_url)
    if not token:
        diag["error"] = f"CBS authentication failed or unreachable at {base_url}/api/auth/login (user={username})"
        return False, "CBS authentication offline.", diag
    diag["auth_ok"] = True

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "BunnaATS-FinacleConnector/1.0",
    }

    try:
        resp = requests.post(req_url, headers=headers, json={"phone": phone_10digit}, timeout=4.0)
        if resp.status_code == 401:
            token = _get_cbs_access_token(env, username, password, base_url, force_refresh=True)
            if token:
                headers["Authorization"] = f"Bearer {token}"
                resp = requests.post(req_url, headers=headers, json={"phone": phone_10digit}, timeout=4.0)

        diag["http_status"] = resp.status_code
        diag["raw_preview"] = (resp.text or "")[:300]

        if resp.status_code == 200:
            data = resp.json() if resp.text else {}
            is_cust = bool(data.get("isCustomer") or data.get("exists"))
            msg = str(data.get("message") or ("It is our customer" if is_cust else "Not a customer"))
            return is_cust, msg, diag
        diag["error"] = f"Finacle CBS check-phone returned HTTP {resp.status_code}"
    except Exception as exc:
        _logger.warning("CBS check-phone error for %s: %s", phone_10digit, str(exc))
        diag["error"] = str(exc)

    return False, f"Phone {phone_10digit} not verified in CBS.", diag


def query_cbs_accounts_by_phone(env, phone_10digit):
    """Query all Bunna Bank accounts linked to a phone number via
    GET /api/v1/account-search?phoneNum=...
    Returns: (accounts_list: list, diag: dict)
    """
    diag = {
        "identifier": phone_10digit,
        "endpoint": None,
        "auth_ok": False,
        "http_status": None,
        "error": None,
    }
    if not phone_10digit:
        diag["error"] = "No phone number supplied."
        return [], diag

    cbs_config = _get_cbs_credentials(env)
    endpoint = cbs_config.get("endpoint") or "http://10.1.11.242:7001"
    username = cbs_config.get("username") or "erp1.bunna"
    password = cbs_config.get("password") or "Bib@ERp@admi"

    base_url = endpoint
    for suffix in ("/api/cbs/customer-details", "/customer", "/api"):
        if base_url.endswith(suffix):
            base_url = base_url[:-len(suffix)]
            break
    base_url = base_url.rstrip("/")
    req_url = f"{base_url}/api/v1/account-search"
    diag["endpoint"] = f"{req_url}?phoneNum={phone_10digit}"

    token = _get_cbs_access_token(env, username, password, base_url)
    if not token:
        diag["error"] = f"CBS authentication failed or unreachable at {base_url}/api/auth/login"
        return [], diag
    diag["auth_ok"] = True

    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "BunnaATS-FinacleConnector/1.0",
    }

    try:
        resp = requests.get(req_url, headers=headers, params={"phoneNum": phone_10digit}, timeout=4.0)
        if resp.status_code == 401:
            token = _get_cbs_access_token(env, username, password, base_url, force_refresh=True)
            if token:
                headers["Authorization"] = f"Bearer {token}"
                resp = requests.get(req_url, headers=headers, params={"phoneNum": phone_10digit}, timeout=4.0)

        diag["http_status"] = resp.status_code
        if resp.status_code == 200:
            raw = resp.json() if resp.text else []
            items = raw if isinstance(raw, list) else (raw.get("data") or raw.get("accounts") or [])
            accounts = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                foracid = str(item.get("foracid") or item.get("accountNumber") or "").strip()
                if not foracid:
                    continue
                frez = str(item.get("frezCode") or "").strip().upper()
                cls_flg = str(item.get("acctClsFlg") or "").strip().upper()
                if cls_flg == "Y":
                    status_str = "Closed"
                elif frez in ("D", "T", "F"):
                    status_str = "Frozen"
                else:
                    status_str = "Active"
                accounts.append({
                    "account_number": foracid,
                    "account_name": str(item.get("acctName") or "").strip(),
                    "branch_name": str(item.get("branchName") or "BIB Main Branch").strip(),
                    "sol_id": str(item.get("solId") or "").strip(),
                    "account_type": str(item.get("schmCode") or item.get("schmType") or "Saving Account").strip(),
                    "account_status": status_str,
                    "open_date": str(item.get("acctOpnDate") or "").strip(),
                })
            return accounts, diag
        elif resp.status_code == 403:
            diag["error"] = f"Permission denied (HTTP 403) for user '{username}' on /api/v1/account-search."
        else:
            diag["error"] = f"HTTP {resp.status_code}"
    except Exception as exc:
        _logger.warning("CBS account-search error for %s: %s", phone_10digit, str(exc))
        diag["error"] = str(exc)

    return [], diag


class AtsCandidateApiController(http.Controller):
    """External REST API to check if an employee/candidate has a Bunna Bank account
    by phone number or account number, returning detailed user info from Core Banking
    and Odoo onboarding/candidate profile.
    """

    def _json_response(self, data, status=200):
        headers = [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Access-Control-Allow-Origin", "*"),
            ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
            ("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-KEY, X-Requested-With"),
        ]
        return request.make_response(
            json.dumps(data, default=str),
            headers=headers,
            status=status,
        )

    def _extract_phone_core(self, raw_phone):
        if not raw_phone:
            return "", []
        digits = re.sub(r'\D', '', str(raw_phone).strip())
        core9 = digits[-9:] if len(digits) >= 9 else digits
        variants = set()
        if raw_phone: variants.add(str(raw_phone).strip())
        if digits: variants.add(digits)
        if core9:
            variants.add(core9)
            variants.add(f"0{core9}")
            variants.add(f"+251{core9}")
            variants.add(f"251{core9}")
        return core9, list(variants)

    def _verify_api_key(self):
        auth_header = request.httprequest.headers.get("X-API-KEY", "").strip()
        if not auth_header:
            auth_header = request.httprequest.headers.get("Authorization", "").strip()
            if auth_header.lower().startswith("bearer "):
                auth_header = auth_header[7:].strip()
        if not auth_header:
            auth_header = request.params.get("api_key", "").strip()

        configured_key = DEFAULT_API_SECRET_KEY
        try:
            with request.env.cr.savepoint():
                val = request.env['ir.config_parameter'].sudo().get_param(
                    'ats.api_secret_key', DEFAULT_API_SECRET_KEY
                )
                if val:
                    configured_key = str(val).strip()
        except Exception:
            pass
        return auth_header == configured_key

    def _find_caller_profile(self, phone):
        """
        Unified phone resolver for Call Center integration.
        Searches across:
        1. candidate.profile (Recruitment Candidates)
        2. hr.applicant (Job Applicants)
        3. hr.employee (Bank Employees)
        4. res.partner (Bank Contacts / Customers)
        5. Finacle CBS API (Core Banking Account Holder)
        Returns a normalized profile dict or None.
        """
        if not phone:
            return None

        core9, phone_variants = self._extract_phone_core(phone)
        if not core9:
            return None

        # 1. Candidate Profile (ATS)
        try:
            with request.env.cr.savepoint():
                Candidate = request.env['candidate.profile'].sudo().with_context(active_test=False)
                cand_fields = [f for f in ('phone', 'alternative_mobile', 'bunna_account_phone') if f in Candidate._fields]
                if cand_fields:
                    cand_domain = (['|'] * (len(cand_fields) - 1) if len(cand_fields) > 1 else []) + [
                        (f, 'ilike', core9) for f in cand_fields
                    ]
                    cand = Candidate.search(cand_domain, limit=1)
                    if cand:
                        cand_name = cand.name or (f"{getattr(cand, 'first_name', '')} {getattr(cand, 'father_name', '')}").strip() or phone
                        return {
                            "found": True,
                            "phone": phone,
                            "customer_name": cand_name,
                            "caller_type": "Recruitment Candidate",
                            "account_number": getattr(cand, 'bunna_account_number', '') or "",
                            "branch_name": getattr(cand, 'bunna_branch_name', '') or "",
                            "email": getattr(cand, 'email', '') or "",
                            "gender": getattr(cand, 'gender', '') or "",
                            "source_model": "candidate.profile",
                            "source_id": cand.id,
                        }
        except Exception as e:
            _logger.info("Call center caller lookup candidate.profile search: %s", e)

        # 2. Job Applicant (hr.applicant)
        try:
            with request.env.cr.savepoint():
                Applicant = request.env['hr.applicant'].sudo().with_context(active_test=False)
                app_fields = [f for f in ('partner_phone', 'partner_mobile') if f in Applicant._fields]
                if app_fields:
                    app_domain = (['|'] * (len(app_fields) - 1) if len(app_fields) > 1 else []) + [
                        (f, 'ilike', core9) for f in app_fields
                    ]
                    appl = Applicant.search(app_domain, limit=1)
                    if appl:
                        return {
                            "found": True,
                            "phone": phone,
                            "customer_name": appl.partner_name or appl.name or phone,
                            "caller_type": "Job Applicant",
                            "job_applied": appl.job_id.name if appl.job_id else "",
                            "stage": appl.stage_id.name if appl.stage_id else "",
                            "email": appl.email_from or "",
                            "account_number": getattr(appl, 'bunna_account_number', '') or "",
                            "source_model": "hr.applicant",
                            "source_id": appl.id,
                        }
        except Exception as e:
            _logger.info("Call center caller lookup hr.applicant search: %s", e)

        # 3. Bank Employee (hr.employee)
        try:
            with request.env.cr.savepoint():
                Employee = request.env['hr.employee'].sudo().with_context(active_test=False)
                emp_fields = [f for f in ('mobile_phone', 'work_phone', 'phone_num', 'personal_phone') if f in Employee._fields]
                if emp_fields:
                    emp_domain = (['|'] * (len(emp_fields) - 1) if len(emp_fields) > 1 else []) + [
                        (f, 'ilike', core9) for f in emp_fields
                    ]
                    emp = Employee.search(emp_domain, limit=1)
                    if emp:
                        job_name = emp.job_title or (emp.job_position.name if hasattr(emp, 'job_position') and emp.job_position else (emp.job_id.name if hasattr(emp, 'job_id') and emp.job_id else ""))
                        return {
                            "found": True,
                            "phone": phone,
                            "customer_name": emp.name,
                            "caller_type": "Bank Employee",
                            "job_title": job_name,
                            "department": emp.department_id.name if emp.department_id else "",
                            "email": emp.work_email or "",
                            "account_number": getattr(emp, 'salary_account', '') or "",
                            "source_model": "hr.employee",
                            "source_id": emp.id,
                        }
        except Exception as e:
            _logger.info("Call center caller lookup hr.employee search: %s", e)

        # 4. Bank Customer / Contact (res.partner)
        try:
            with request.env.cr.savepoint():
                Partner = request.env['res.partner'].sudo().with_context(active_test=False)
                part_domain = ['|', ('phone', 'ilike', core9), ('mobile', 'ilike', core9)]
                part = Partner.search(part_domain, limit=1)
                if part and part.name:
                    return {
                        "found": True,
                        "phone": phone,
                        "customer_name": part.name,
                        "caller_type": "Bank Customer",
                        "email": part.email or "",
                        "source_model": "res.partner",
                        "source_id": part.id,
                    }
        except Exception as e:
            _logger.info("Call center caller lookup res.partner search: %s", e)

        # 5. Core Banking System (Finacle CBS)
        try:
            with request.env.cr.savepoint():
                cbs_ok, cbs_data, msg, diag = query_live_cbs_api(request.env, phone)
                if cbs_ok and cbs_data and cbs_data.get("account_name"):
                    return {
                        "found": True,
                        "phone": phone,
                        "customer_name": cbs_data.get("account_name"),
                        "caller_type": "Account Holder",
                        "account_number": cbs_data.get("account_number") or "",
                        "branch_name": cbs_data.get("branch_name") or "",
                        "customer_segment": cbs_data.get("customer_segment") or "Retail",
                        "source_model": "finacle_cbs",
                    }
        except Exception as e:
            _logger.info("Call center caller lookup CBS query: %s", e)

        # Not found
        return {
            "found": False,
            "phone": phone,
            "customer_name": phone,
            "caller_type": "Unregistered Caller",
        }

    @http.route(
        '/api/v1/ats/candidate/lookup',
        type='http',
        auth='public',
        methods=['GET', 'POST', 'OPTIONS'],
        csrf=False,
        cors='*',
    )
    def lookup_candidate(self, **kwargs):
        try:
            # Handle CORS preflight
            if request.httprequest.method == 'OPTIONS':
                return self._json_response({'status': 'ok'}, status=200)

            # 1. API key authentication
            if not self._verify_api_key():
                return self._json_response({
                    "status": "error",
                    "message": "Unauthorized. Missing or invalid X-API-KEY."
                }, status=401)

            # 2. Extract inputs
            phone = kwargs.get('phone', '').strip()
            account_number = kwargs.get('account_number', '').strip()
            query = kwargs.get('query', '').strip()

            if request.httprequest.is_json:
                try:
                    body = request.httprequest.get_json(silent=True) or {}
                    phone = str(body.get('phone') or phone).strip()
                    account_number = str(body.get('account_number') or account_number).strip()
                    query = str(body.get('query') or query).strip()
                except Exception:
                    pass

            if query and not phone and not account_number:
                cleaned_q = re.sub(r'[\s\-]', '', query)
                if cleaned_q.startswith(('09', '07', '+251', '251')) or (len(cleaned_q) == 9 and cleaned_q[0] in ('9', '7')):
                    phone = query
                else:
                    account_number = query

            if not phone and not account_number:
                return self._json_response({
                    "status": "error",
                    "message": "Please provide either 'phone' or 'account_number' to search."
                }, status=400)

            core9, phone_variants = self._extract_phone_core(phone)

            # ── 3. SEARCH ODOO CANDIDATE PROFILE & ONBOARDING DATA ────────────────
            candidate = False
            employee = False
            applicant = False
            known_account_number = account_number

            # Check candidate.profile safely
            try:
                with request.env.cr.savepoint():
                    Candidate = request.env['candidate.profile'].sudo().with_context(active_test=False)
                    if known_account_number and 'bunna_account_number' in Candidate._fields:
                        candidate = Candidate.search([('bunna_account_number', '=', known_account_number)], limit=1)
                    if not candidate and core9:
                        cand_fields = [f for f in ('phone', 'alternative_mobile', 'bunna_account_phone') if f in Candidate._fields]
                        if cand_fields:
                            cand_domain = (['|'] * (len(cand_fields) - 1) if len(cand_fields) > 1 else []) + [
                                (f, 'ilike', core9) for f in cand_fields
                            ]
                            candidate = Candidate.search(cand_domain, limit=1)

                    if candidate and getattr(candidate, 'bunna_account_number', False) and not known_account_number:
                        known_account_number = candidate.bunna_account_number
            except Exception as e:
                _logger.info("candidate.profile search: %s", e)

            # Check hr.employee safely
            try:
                with request.env.cr.savepoint():
                    Employee = request.env['hr.employee'].sudo().with_context(active_test=False)
                    if core9:
                        emp_fields = [f for f in ('mobile_phone', 'work_phone', 'phone_num', 'personal_phone') if f in Employee._fields]
                        if emp_fields:
                            emp_domain = (['|'] * (len(emp_fields) - 1) if len(emp_fields) > 1 else []) + [
                                (f, 'ilike', core9) for f in emp_fields
                            ]
                            employee = Employee.search(emp_domain, limit=1)
                            if employee and not known_account_number:
                                known_account_number = (
                                    getattr(employee, 'salary_account', False)
                                    or (employee.primary_bank_account_id.acc_number if getattr(employee, 'primary_bank_account_id', False) else False)
                                    or (employee.bank_account_id.acc_number if getattr(employee, 'bank_account_id', False) else False)
                                    or ""
                                )
            except Exception as e:
                _logger.info("hr.employee search: %s", e)

            # Check hr.applicant safely
            try:
                with request.env.cr.savepoint():
                    Applicant = request.env['hr.applicant'].sudo().with_context(active_test=False)
                    if not candidate and core9:
                        app_fields = [f for f in ('partner_phone', 'bunna_account_phone') if f in Applicant._fields]
                        if app_fields:
                            app_domain = (['|'] * (len(app_fields) - 1) if len(app_fields) > 1 else []) + [
                                (f, 'ilike', core9) for f in app_fields
                            ]
                            applicant = Applicant.search(app_domain, limit=1)
                            if applicant and getattr(applicant, 'bunna_account_number', False) and not known_account_number:
                                known_account_number = applicant.bunna_account_number
            except Exception as e:
                _logger.info("hr.applicant search: %s", e)

            # ── 4. QUERY LIVE CORE BANKING SYSTEM (FINACLE CBS API) ────────────────
            cbs_data = None
            cbs_accounts = []
            cbs_phone_verified = False
            cbs_account_search_forbidden = False
            cbs_attempts = []

            # 4a. If we have a 13-digit account number (foracid), query full customer details
            if known_account_number:
                clean_acct = re.sub(r'[\s\-]', '', str(known_account_number))
                try:
                    success, data, _msg, diag = query_live_cbs_api(request.env, clean_acct)
                    cbs_attempts.append(diag)
                    if success and data:
                        cbs_data = data
                        cbs_accounts.append(data)
                except Exception as cbs_err:
                    _logger.warning("CBS account query error: %s", cbs_err)
                    cbs_attempts.append({"identifier": clean_acct, "error": str(cbs_err)})

            # 4b. If we have a phone number and no full CBS account details yet:
            #     1) Try GET /api/v1/account-search?phoneNum=09... to retrieve ALL accounts & branch details
            #     2) Fallback to POST /api/cbs/check-phone to verify customer existence
            if not cbs_data and core9 and len(core9) == 9 and core9[0] in ('9', '7'):
                phone_10 = f"0{core9}"
                try:
                    found_accts, sdiag = query_cbs_accounts_by_phone(request.env, phone_10)
                    cbs_attempts.append(sdiag)
                    if sdiag.get("http_status") == 403:
                        cbs_account_search_forbidden = True
                    if found_accts:
                        for acct in found_accts[:10]:
                            ok_det, det_data, _m, d_diag = query_live_cbs_api(request.env, acct["account_number"])
                            if ok_det and det_data:
                                merged = dict(acct)
                                merged.update({k: v for k, v in det_data.items() if v})
                                cbs_accounts.append(merged)
                            else:
                                cbs_accounts.append(acct)
                        cbs_data = cbs_accounts[0]
                except Exception as s_err:
                    _logger.warning("CBS account-search error: %s", s_err)
                    cbs_attempts.append({"identifier": phone_10, "error": str(s_err)})

                if not cbs_data:
                    try:
                        is_cust, _pmsg, pdiag = query_cbs_check_phone(request.env, phone_10)
                        cbs_attempts.append(pdiag)
                        if is_cust:
                            cbs_phone_verified = True
                    except Exception as p_err:
                        _logger.warning("CBS check-phone error: %s", p_err)
                        cbs_attempts.append({"identifier": phone_10, "error": str(p_err)})

            # ── 5. ASSEMBLE COMBINED RESPONSE ──────────────────────────────────────
            has_account = bool(
                cbs_data
                or cbs_phone_verified
                or known_account_number
                or (candidate and getattr(candidate, 'has_bunna_account', False))
                or (applicant and getattr(applicant, 'bunna_account_number', False))
            )

            # Case: No Bunna Bank Account
            if not has_account:
                cust_name = (
                    candidate.name if candidate
                    else (employee.name if employee
                    else (applicant.partner_name if applicant else phone))
                )
                c_type = (
                    "Recruitment Candidate" if candidate
                    else ("Bank Employee" if employee
                    else ("Job Applicant" if applicant else "Unregistered Caller"))
                )
                return self._json_response({
                    "status": "success",
                    "customer_name": cust_name,
                    "caller_type": c_type,
                    "has_bunna_account": False,
                    "account_status": "No Bunna Account",
                    "message": f"The phone number '{phone or account_number}' does not have an active Bunna Bank account.",
                    "onboarding_action": {
                        "action_required": "Please open a Bunna Bank account first to complete onboarding.",
                        "onboarding_portal_url": DEFAULT_ONBOARDING_URL,
                    },
                    "registered_in_odoo": bool(candidate or employee or applicant),
                    "odoo_info": {
                        "full_name": (candidate.name if candidate else (employee.name if employee else (applicant.partner_name if applicant else ""))),
                        "email": (candidate.email if candidate else (employee.work_email if employee else (applicant.email_from if applicant else ""))),
                        "phone": phone,
                    } if (candidate or employee or applicant) else None,
                    "cbs_diagnostics": cbs_attempts,
                }, status=200)

            # Case: Has Bunna Bank Account
            verified_via = (
                "Core Banking System (Finacle API)"
                if cbs_data
                else (
                    "Core Banking System (Finacle Phone Check)"
                    if cbs_phone_verified
                    else "Odoo ATS Verified Snapshot"
                )
            )
            bank_info = {
                "account_number": (cbs_data.get("account_number") if cbs_data else False) or known_account_number or (candidate.bunna_account_number if candidate else ""),
                "account_name": (cbs_data.get("account_name") if cbs_data else False) or (candidate.bunna_account_name if candidate else (employee.name if employee else "")),
                "account_type": (cbs_data.get("account_type") if cbs_data else "Saving Account"),
                "account_status": (cbs_data.get("account_status") if cbs_data else "Active"),
                "branch_name": (cbs_data.get("branch_name") if cbs_data else False) or (candidate.bunna_branch_name if candidate else "BIB Main Branch"),
                "cif_number": (cbs_data.get("cif_number") if cbs_data else "") or "",
                "fayda_national_id": (cbs_data.get("fayda_number") if cbs_data else "") or (candidate.national_id if candidate else ""),
                "phone_on_account": (cbs_data.get("phone") if cbs_data else "") or phone,
                "district": (cbs_data.get("district_name") if cbs_data else "") or "",
                "verified_via": verified_via,
            }

            user_profile = None
            if candidate:
                education_list = []
                for edu in getattr(candidate, 'education_ids', []):
                    qual = getattr(edu, 'qualification', False)
                    education_list.append({
                        "institution": getattr(edu, 'institution', '') or getattr(edu, 'university_name', '') or "",
                        "qualification": getattr(edu, 'qualification_name', '') or (getattr(qual, 'qualification', '') if qual else ""),
                        "field_of_study": getattr(edu, 'field_of_study', '') or "",
                        "gpa": getattr(edu, 'cgpa', '') or getattr(edu, 'gpa', '') or "",
                        "graduation_year": getattr(edu, 'graduation_year', '') or "",
                    })

                experience_list = []
                for exp in getattr(candidate, 'experience_ids', []):
                    comp = getattr(exp, 'company', False)
                    pos = getattr(exp, 'position', False)
                    start_dt = getattr(exp, 'start_date', False)
                    end_dt = getattr(exp, 'end_date', False)
                    experience_list.append({
                        "company": getattr(exp, 'company_name', '') or (getattr(comp, 'name', '') if comp else ""),
                        "position": getattr(exp, 'position_title', '') or (getattr(pos, 'name', '') if pos else (pos if isinstance(pos, str) else "")),
                        "start_date": str(start_dt) if start_dt else "",
                        "end_date": str(end_dt) if end_dt else ("Present" if getattr(exp, 'is_current', False) else ""),
                        "is_banking": getattr(exp, 'is_banking_experience', False),
                    })

                user_profile = {
                    "source": "ats_candidate_profile",
                    "full_name": getattr(candidate, 'name', '') or "",
                    "first_name": getattr(candidate, 'first_name', '') or (getattr(candidate, 'name', '') or "").split(" ")[0],
                    "father_name": getattr(candidate, 'father_name', '') or "",
                    "gender": getattr(candidate, 'gender', '') or "",
                    "dob": str(getattr(candidate, 'dob', False) or getattr(candidate, 'birth_date', False) or ""),
                    "age": getattr(candidate, 'age', 0) or 0,
                    "email": getattr(candidate, 'email', '') or "",
                    "phone": getattr(candidate, 'phone', '') or "",
                    "address": {
                        "region": getattr(candidate, 'region', '') or "",
                        "sub_city": getattr(candidate, 'sub_city', '') or "",
                        "woreda": getattr(candidate, 'woreda', '') or "",
                        "kebele": getattr(candidate, 'kebele', '') or "",
                    },
                    "educations": education_list,
                    "experiences": experience_list,
                }
            elif employee:
                user_profile = {
                    "source": "internal_employee_master",
                    "employee_id": getattr(employee, 'employee_identification', '') or "",
                    "full_name": employee.name,
                    "work_email": employee.work_email or "",
                    "phone": (
                        getattr(employee, 'phone_num', False)
                        or getattr(employee, 'personal_phone', False)
                        or employee.mobile_phone
                        or employee.work_phone
                        or ""
                    ),
                    "job_title": employee.job_title or (employee.job_id.name if employee.job_id else ""),
                    "department": employee.department_id.name if employee.department_id else "",
                }
            elif applicant:
                user_profile = {
                    "source": "job_application",
                    "full_name": applicant.partner_name,
                    "email": applicant.email_from,
                    "phone": applicant.partner_phone,
                    "job_applied": applicant.job_id.name if applicant.job_id else "",
                    "stage": applicant.stage_id.name if applicant.stage_id else "",
                }

            response_payload = {
                "status": "success",
                "has_bunna_account": True,
                "account_status": bank_info["account_status"],
                "message": "Bunna Bank Account verified successfully.",
                "customer_name": bank_info.get("account_name") or (user_profile.get("full_name") if user_profile else phone),
                "caller_type": (
                    "Recruitment Candidate" if candidate
                    else ("Bank Employee" if employee
                    else ("Job Applicant" if applicant
                    else "Account Holder"))
                ),
                "bunna_bank_account": bank_info,
                "accounts": cbs_accounts,
                "user_details": user_profile,
            }
            if cbs_account_search_forbidden and not cbs_accounts:
                response_payload["cbs_note"] = (
                    "Phone confirmed in Finacle CBS (/api/cbs/check-phone), but listing all account numbers, "
                    "holder name, and branch by phone requires granting 'erp1.bunna' permission on "
                    "GET /api/v1/account-search in the CBS Gateway (10.1.11.242:7001)."
                )
            return self._json_response(response_payload, status=200)

        except Exception as exc:
            _logger.exception("Unexpected error in candidate lookup API: %s", str(exc))
            try:
                request.env.cr.rollback()
            except Exception:
                pass
            return self._json_response({
                "status": "error",
                "message": f"Server processing error: {str(exc)}"
            }, status=500)

    @http.route(
        ['/api/v1/callcenter/caller-lookup', '/api/v1/callcenter/lookup'],
        type='http',
        auth='public',
        methods=['GET', 'POST', 'OPTIONS'],
        csrf=False,
        cors='*',
    )
    def callcenter_caller_lookup(self, **kwargs):
        """
        Dedicated high-speed endpoint for FreePBX / Asterisk Call Center Integration.
        Accepts: GET or POST with ?phone=... or ?caller_id=...
        Returns flat JSON with:
          - customer_name
          - caller_type (Recruitment Candidate, Job Applicant, Bank Employee, Account Holder, Unregistered Caller)
          - account_number, branch_name, email, job_applied, etc.
        """
        try:
            if request.httprequest.method == 'OPTIONS':
                return self._json_response({'status': 'ok'}, status=200)

            if not self._verify_api_key():
                return self._json_response({
                    "status": "error",
                    "message": "Unauthorized. Missing or invalid X-API-KEY."
                }, status=401)

            phone = kwargs.get('phone', '') or kwargs.get('caller_id', '') or kwargs.get('number', '')
            if request.httprequest.is_json:
                try:
                    body = request.httprequest.get_json(silent=True) or {}
                    phone = body.get('phone') or body.get('caller_id') or body.get('number') or phone
                except Exception:
                    pass

            phone = str(phone).strip() if phone else ""
            if not phone:
                return self._json_response({
                    "status": "error",
                    "message": "Phone number or caller_id parameter is required."
                }, status=400)

            profile = self._find_caller_profile(phone)
            if not profile:
                profile = {
                    "found": False,
                    "phone": phone,
                    "customer_name": phone,
                    "caller_type": "Unregistered Caller",
                }

            return self._json_response({
                "status": "success",
                **profile
            }, status=200)

        except Exception as exc:
            _logger.exception("Call center caller lookup error: %s", exc)
            return self._json_response({
                "status": "error",
                "message": str(exc),
                "customer_name": kwargs.get('phone', ''),
                "caller_type": "Unregistered Caller"
            }, status=500)
