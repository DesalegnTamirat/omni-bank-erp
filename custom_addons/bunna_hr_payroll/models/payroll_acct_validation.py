# -*- coding: utf-8 -*-

import logging
import requests
from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class PayrollAcctValidation(models.Model):
    """Stores employee account validation results from CBS Pre-Validate Accounts API.
    Matches the schema of public.payroll_acct_validation.
    """
    _name = 'payroll.acct.validation'
    _description = 'Employee Account Validation'
    _table = 'payroll_acct_validation'
    _order = 'operating_unit asc, employee_name asc, employee_id asc'

    employee_id = fields.Char(string='Employee ID', size=20, index=True)
    employee_name = fields.Char(string='Employee Name', size=150)
    operating_unit = fields.Char(string='Branch / Operating Unit', size=150, index=True)
    acct_type = fields.Char(string='Account Type', size=10)
    acct_number = fields.Char(string='Account Number', size=30, index=True)
    account_exist = fields.Char(string='Account Exist', size=3)
    creation_flg = fields.Char(string='Creation Flag', size=3)
    close_flg = fields.Char(string='Close Flag', size=3)
    del_flg = fields.Char(string='Delete Flag', size=3)
    freeze_flg = fields.Char(string='Freeze Flag', size=3)
    status = fields.Char(string='Account Status', size=100, index=True)
    checked_at = fields.Datetime(string='Checked At', default=fields.Datetime.now)
    checked_by = fields.Char(string='Checked By', size=100, default=lambda self: self.env.user.name)
    ou_status = fields.Char(string='OU Status', size=100)

    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company
    )

    @api.model
    def init(self):
        """Ensures that the id column exists if the table was created via raw SQL DDL."""
        super().init()
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("""
                    DO $$
                    BEGIN
                        IF EXISTS (
                            SELECT 1 FROM information_schema.tables 
                            WHERE table_name = 'payroll_acct_validation'
                        ) THEN
                            IF NOT EXISTS (
                                SELECT 1 FROM information_schema.columns 
                                WHERE table_name = 'payroll_acct_validation' AND column_name = 'id'
                            ) THEN
                                ALTER TABLE payroll_acct_validation ADD COLUMN id SERIAL PRIMARY KEY;
                            END IF;
                        END IF;
                    END $$;
                """)
        except Exception as e:
            _logger.warning("payroll_acct_validation init id check notice: %s", e)

    @api.model
    def _get_cbs_session(self):
        """Fetches active CBS credentials and authenticates to obtain Bearer access token."""
        self.env.cr.execute("""
            SELECT endpoint, username, cbs_decode(password) as plain_pwd
            FROM cbs_integration
            WHERE environment = 'CBS' AND status = 'true'
            LIMIT 1;
        """)
        row = self.env.cr.fetchone()
        if not row or not row[0]:
            raise UserError(_("No active CBS configuration found in 'cbs_integration' with environment='CBS' and status='true'."))

        endpoint = (row[0] or '').strip().rstrip('/')
        username = (row[1] or '').strip()
        password = row[2] or ''

        login_url = f"{endpoint}/api/auth/login"
        try:
            login_res = requests.post(
                login_url,
                params={'username': username, 'password': password},
                headers={'Content-Type': 'application/json'},
                timeout=20
            )
        except Exception as e:
            raise UserError(_("Failed to connect to CBS Login API at %s:\n%s") % (login_url, str(e)))

        if login_res.status_code != 200:
            err_msg = login_res.text
            try:
                err_json = login_res.json()
                err_msg = err_json.get('message') or err_msg
            except Exception:
                pass
            raise UserError(_("CBS Login failed (HTTP %s):\n%s") % (login_res.status_code, err_msg))

        login_data = login_res.json()
        token = login_data.get('accessToken') or login_data.get('access_token') or login_data.get('token')
        if not token:
            raise UserError(_("CBS Login succeeded but did not return an access token."))

        return endpoint, token

    def action_call_pre_validate_api(self, *args, **kwargs):
        """Calls CBS POST /api/v2/payroll/pre-validate-accounts to check employee account statuses."""
        endpoint, token = self._get_cbs_session()
        api_url = f"{endpoint}/api/v2/payroll/pre-validate-accounts"
        headers = {
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
        }

        try:
            api_res = requests.post(api_url, headers=headers, timeout=180)
        except Exception as e:
            raise UserError(_("Failed to call CBS Account Validation API at %s:\n%s") % (api_url, str(e)))

        if api_res.status_code not in (200, 201):
            err_msg = api_res.text
            try:
                err_json = api_res.json()
                err_msg = err_json.get('message') or err_json.get('error') or err_msg
            except Exception:
                pass
            raise UserError(_("CBS Account Validation failed (HTTP %s):\n%s") % (api_res.status_code, err_msg))

        res_data = {}
        try:
            res_data = api_res.json() if api_res.text else {}
        except Exception:
            pass

        # Handle both cases: JSON array/data returned OR backend direct table insertion
        records = []
        if isinstance(res_data, list):
            records = res_data
        elif isinstance(res_data, dict):
            records = res_data.get('data') or res_data.get('records') or res_data.get('accounts') or []

        if records:
            # Refresh table with returned records
            self.search([]).unlink()
            current_user_name = self.env.user.name or 'CBS Sync'
            now = fields.Datetime.now()
            vals_list = []
            for r in records:
                if not isinstance(r, dict):
                    continue
                vals_list.append({
                    'employee_id': str(r.get('employee_id') or r.get('employeeId') or r.get('emp_id') or '').strip(),
                    'employee_name': str(r.get('employee_name') or r.get('employeeName') or r.get('emp_name') or '').strip(),
                    'operating_unit': str(r.get('operating_unit') or r.get('operatingUnit') or r.get('ou') or r.get('branch') or '').strip(),
                    'acct_type': str(r.get('acct_type') or r.get('accountType') or r.get('acctType') or '').strip(),
                    'acct_number': str(r.get('acct_number') or r.get('accountNumber') or r.get('acctNo') or '').strip(),
                    'account_exist': str(r.get('account_exist') or r.get('accountExist') or '').strip(),
                    'creation_flg': str(r.get('creation_flg') or r.get('creationFlag') or '').strip(),
                    'close_flg': str(r.get('close_flg') or r.get('closeFlag') or r.get('closed_flg') or '').strip(),
                    'del_flg': str(r.get('del_flg') or r.get('deleteFlag') or r.get('delFlag') or '').strip(),
                    'freeze_flg': str(r.get('freeze_flg') or r.get('freezeFlag') or '').strip(),
                    'status': str(r.get('status') or r.get('acct_status') or '').strip(),
                    'checked_at': now,
                    'checked_by': current_user_name,
                    'ou_status': str(r.get('ou_status') or r.get('ouStatus') or '').strip(),
                })
            if vals_list:
                self.create(vals_list)

        total_count = self.search_count([])
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('CBS Account Validation Succeeded'),
                'message': _('Account validation completed successfully. %d employee account records retrieved.') % total_count,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }
