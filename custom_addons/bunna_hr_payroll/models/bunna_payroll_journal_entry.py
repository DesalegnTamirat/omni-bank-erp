import logging
import requests
from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class BunnaPayrollJournalEntry(models.Model):
    """Stores generated Core Banking System (Finacle / CBS) journal entries
    for Bunna Bank payroll periods.
    """
    _name = 'bunna.payroll.journal.entry'
    _description = 'Bunna Payroll Journal Entry (CBS)'
    _order = 'period_id desc, group_code asc, sol_id asc, flag asc, account asc'

    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Payroll Period',
        required=True,
        ondelete='cascade',
        index=True
    )
    period_state = fields.Selection(
        related='period_id.state',
        string='Period Status',
        store=True,
        index=True
    )
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Operating Unit / Branch',
        index=True
    )
    is_ifb = fields.Boolean(
        string='Is IFB',
        related='operating_unit_id.is_ifb',
        store=True,
        index=True,
        help="Indicates whether the operating unit operates under Interest-Free Banking (IFB)."
    )
    banking_type_label = fields.Char(
        string='Banking',
        compute='_compute_banking_type_label',
        store=True,
        index=True,
        help="Conventional or IFB"
    )

    @api.depends('is_ifb')
    def _compute_banking_type_label(self):
        for rec in self:
            rec.banking_type_label = 'IFB' if rec.is_ifb else 'Conventional'

    work_unit_id = fields.Integer(string='Work Unit ID')
    ou_name = fields.Char(string='Branch / Work Unit')
    sol_id = fields.Char(string='SOL ID', index=True)
    report_code = fields.Char(string='Report Code', default='0')

    account = fields.Char(
        string='Account Number',
        required=True,
        index=True,
        help='CBS Account Number (SOL + GL Code for branches, or 13-digit Employee/Beneficiary Account)'
    )
    account_name = fields.Char(string='Account Name')
    amount = fields.Float(string='Amount', required=True, digits=(16, 2))
    particular = fields.Char(string='Particulars / Narrative')
    flag = fields.Selection([
        ('D', 'Debit (D)'),
        ('C', 'Credit (C)'),
    ], string='D / C', required=True, index=True)
    currency = fields.Char(string='Currency', default='ETB', required=True)

    group_code = fields.Selection([
        ('10', '10 - Base Payroll Entries'),
        ('20', '20 - Net Salary'),
        ('30', '30 - Overdraft (OD)'),
        ('40', '40 - Provident Fund (PF)'),
        ('50', '50 - Cash Indemnity (CIAB)'),
        ('60', '60 - ASBEZA'),
        ('70', '70 - Labour Union (LU)'),
        ('80', '80 - Court Deduction (COD)'),
        ('90', '90 - Other Deduction (OTHER)'),
    ], string='Group Code', required=True, index=True)

    bulk_code = fields.Char(
        string='Bulk Code',
        size=60,
        index=True,
        copy=False,
        help='Finacle CBS Bulk Code assigned during auto-grouping.'
    )

    employee_id = fields.Many2one('hr.employee', string='Employee', ondelete='set null')
    employee_identification = fields.Char(string='Staff ID')
    payslip_id = fields.Many2one('hr.payslip', string='Payslip', ondelete='set null')
    date = fields.Date(string='Posting Date')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('ACCOUNTVALIDATED', 'Account Validated'),
        ('ACCOUNTVALIDATIONFAILED', 'Account Validation Failed'),
        ('UNBALANCED', 'Unbalanced'),
        ('audited', 'Audited'),
        ('CBSTRANSFERRED', 'CBS Transferred'),
        ('GROUPED', 'Grouped'),
        ('VALIDATED', 'Validated'),
        ('VALIDATION_FAILED', 'Validation Failed'),
        ('PROCESSING', 'Processing'),
        ('IN_PROGRESS', 'Posting (In Progress)'),
        ('POSTED', 'Posted'),
        ('PARTIAL', 'Partially Posted'),
        ('COMPLETED', 'Completed'),
        ('FAILED', 'Failed'),
        ('TIMEOUT', 'Timed Out'),
    ], string='Status', default='draft')
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company
    )

    salary_rule_id = fields.Many2one(
        'hr.salary.rule',
        string='Salary Rule',
        ondelete='set null',
        index=True,
        help='Salary rule that generated this CBS entry. Used for per-rule debit/credit balance '
             'verification to pinpoint which rule is causing an imbalance within a group.'
    )

    is_group_unbalanced = fields.Boolean(
        string='Group Unbalanced',
        compute='_compute_group_balance',
        store=True,
        index=True,
        help='True if total Debits do not equal total Credits for this Group Code in this Period.'
    )
    group_balance_diff = fields.Float(
        string='Group Diff (D - C)',
        compute='_compute_group_balance',
        store=True,
        digits=(16, 2),
        help='Total Debit minus Total Credit for this Group Code in this Period. Zero means balanced.'
    )

    # Validation and Audit Fields
    remarks = fields.Char(string='Remarks', size=500)
    validation_status = fields.Char(string='Validation Status', size=10, index=True)
    auto_fix = fields.Char(string='Auto Fix', size=200)
    validated_at = fields.Datetime(string='Validated At')
    validated_by = fields.Char(string='Validated By', size=100)
    audited_date = fields.Datetime(string='Audited Date', readonly=True)
    audited_by = fields.Many2one('res.users', string='Audited By', readonly=True, ondelete='set null')
    maker_date = fields.Datetime(string='Maker Date', readonly=True)
    maker_by = fields.Many2one('res.users', string='Maker By', readonly=True, ondelete='set null')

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

    def action_validate_all_accounts(self, *args, **kwargs):
        """Calls CBS POST /api/v2/payroll/validate-all to validate all journal entry accounts.
        Displays toast message from API response and filters UI to records with validation_status == 'INVALID'.
        """
        endpoint, token = self._get_cbs_session()
        api_url = f"{endpoint}/api/v2/payroll/validate-all"
        headers = {
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
        }

        # 1. Resolve period_id from environment / context / journal entries / open period:
        period_id = None
        for key in ('default_period_id', 'period_id', 'search_default_period_id'):
            if self.env.context.get(key):
                try:
                    period_id = int(self.env.context[key])
                    break
                except (ValueError, TypeError):
                    pass

        # Check records if selected or single record in form
        if not period_id and self:
            periods = self.mapped('period_id')
            if periods:
                period_id = periods[0].id

        # Check journal entries in the database (prefer open period entries)
        if not period_id:
            latest_entry = self.search([('period_id.state', '=', 'open')], order='period_id desc', limit=1)
            if latest_entry and latest_entry.period_id:
                period_id = latest_entry.period_id.id

        if not period_id:
            latest_any = self.search([], order='period_id desc', limit=1)
            if latest_any and latest_any.period_id:
                period_id = latest_any.period_id.id

        # Check active open period
        if not period_id:
            open_period = self.env['hr.payroll.period'].search([('state', '=', 'open')], order='id desc', limit=1)
            if open_period:
                period_id = open_period.id

        if not period_id:
            raise UserError(_(
                "Could not determine the Payroll Period for account validation.\n\n"
                "Please make sure an active Payroll Period is open or journal entries exist."
            ))

        params = {
            'payrollPeriodId': int(period_id),
            'payroll_period_id': int(period_id),
            'period_id': int(period_id),
            'periodId': int(period_id),
        }
        payload = {
            'payrollPeriodId': int(period_id),
            'payroll_period_id': int(period_id),
            'period_id': int(period_id),
            'periodId': int(period_id),
        }

        try:
            api_res = requests.post(api_url, headers=headers, params=params, json=payload, timeout=180)
        except Exception as e:
            raise UserError(_("Failed to call CBS Account Validation API at %s:\n%s") % (api_url, str(e)))

        res_data = {}
        try:
            if api_res.text:
                res_data = api_res.json()
        except Exception:
            pass

        if api_res.status_code not in (200, 201, 202):
            err_msg = api_res.text
            if isinstance(res_data, dict):
                err_msg = res_data.get('message') or res_data.get('error') or res_data.get('description') or err_msg
            lower_msg = str(err_msg or '').lower()
            is_non_fatal_notice = api_res.status_code in (400, 409) and any(
                kw in lower_msg for kw in ('already', 'no entries', 'nothing to', 'no rows', 'running', 'in progress')
            )
            if is_non_fatal_notice:
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('CBS Account Validation Notice'),
                        'message': str(err_msg).strip() or _('Account validation returned a notice from CBS.'),
                        'type': 'warning',
                        'sticky': True,
                    }
                }
            raise UserError(_("CBS Account Validation failed (HTTP %s):\n%s") % (api_res.status_code, err_msg))

        # Build clear, user-readable summary from CBS response
        accts = res_data.get('accounts') if isinstance(res_data, dict) and isinstance(res_data.get('accounts'), dict) else {}

        if accts:
            total_rows = int(accts.get('totalRows') or 0)
            accounts_checked = int(accts.get('accountsChecked') or 0)
            valid_rows = int(accts.get('validRows') or 0)
            invalid_rows = int(accts.get('invalidRows') or 0)
            rows_updated = int(accts.get('rowsUpdated') or 0)
            total_ms = int(res_data.get('totalMs') or 0)
            period_rec = self.env['hr.payroll.period'].browse(int(res_data.get('periodId') or period_id))
            period_label = period_rec.name if period_rec.exists() else f"Period #{res_data.get('periodId', period_id)}"
            duration_label = f" ({total_ms / 1000.0:.2f}s)" if total_ms else ""

            lines = [
                _("Account validation completed for %s%s.") % (period_label, duration_label),
                _("Total Journal Rows: %s") % f"{total_rows:,}",
                _("Accounts Checked: %s") % f"{accounts_checked:,}",
                _("Valid Entries: %s") % f"{valid_rows:,}",
                _("Invalid Entries: %s") % f"{invalid_rows:,}",
                _("Rows Updated: %s") % f"{rows_updated:,}",
            ]

            for field_key, label in (
                ('reportCodeCleared', _('Report Code Cleared')),
                ('reportCodeSetTo070', _('Report Code Set to 070')),
                ('intersolRowsFixed', _('Intersol Rows Fixed')),
                ('intersolAccountsUpdatedInFinacle', _('Intersol Updated in Finacle')),
            ):
                val = int(accts.get(field_key) or 0)
                if val > 0:
                    lines.append(f"{label}: {val:,}")

            by_remark = accts.get('byRemark') or {}
            if isinstance(by_remark, dict) and by_remark:
                non_zero_issues = [f"{k}: {int(v):,}" for k, v in by_remark.items() if int(v or 0) > 0]
                if non_zero_issues:
                    lines.append(_("Issue Breakdown: %s") % ", ".join(non_zero_issues))
                else:
                    lines.append(_("Account Issues: None detected"))

            toast_message = "\n".join(lines)
            has_invalids = bool(invalid_rows > 0)
        else:
            raw_msg = (
                (res_data.get('message') or res_data.get('msg') or res_data.get('description'))
                if isinstance(res_data, dict) else (str(res_data).strip() if res_data else '')
            )
            toast_message = raw_msg or api_res.text or _("All account validation completed successfully.")
            has_invalids = False

        # In case the API returns the updated rows in JSON data:
        if isinstance(res_data, dict) and ('data' in res_data or 'records' in res_data):
            rows = res_data.get('data') or res_data.get('records')
            if isinstance(rows, list):
                for r in rows:
                    if isinstance(r, dict) and 'id' in r:
                        entry = self.browse(r['id'])
                        if entry.exists():
                            vals = {}
                            if 'validation_status' in r:
                                vals['validation_status'] = r['validation_status']
                            if 'remarks' in r:
                                vals['remarks'] = r['remarks']
                            if 'auto_fix' in r:
                                vals['auto_fix'] = r['auto_fix']
                            if vals:
                                entry.write(vals)

        # Count invalid entries in local/current database
        domain_invalid = [('validation_status', '=', 'INVALID')]
        if period_id:
            domain_invalid_period = [('period_id', '=', period_id), ('validation_status', '=', 'INVALID')]
            invalid_count = self.search_count(domain_invalid_period)
            domain = domain_invalid_period
        else:
            invalid_count = self.search_count(domain_invalid)
            domain = domain_invalid

        # If invalid entries are indicated by either the API response or database records:
        if invalid_count > 0 or has_invalids:
            if period_id:
                entries_to_fail = self.search([
                    ('period_id', '=', int(period_id)),
                    ('state', 'in', ('draft', 'ACCOUNTVALIDATED', 'ACCOUNTVALIDATIONFAILED')),
                ])
                if entries_to_fail:
                    entries_to_fail.write({
                        'state': 'ACCOUNTVALIDATIONFAILED',
                        'validated_at': fields.Datetime.now(),
                        'validated_by': self.env.user.name,
                    })
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('CBS Account Validation Result'),
                    'message': toast_message,
                    'type': 'warning',
                    'sticky': True,
                    'next': {
                        'type': 'ir.actions.act_window',
                        'name': _('Invalid Journal Entries (Needs Correction)'),
                        'res_model': 'bunna.payroll.journal.entry',
                        'view_mode': 'list,form',
                        'views': [(self.env.ref('bunna_hr_payroll.view_bunna_payroll_journal_entry_tree').id, 'list'), (False, 'form')],
                        'domain': domain,
                        'context': {
                            'default_period_id': int(period_id),
                            'search_default_group_by_ou': 1,
                        },
                    }
                }
            }
        else:
            if period_id:
                entries_to_validate = self.search([
                    ('period_id', '=', int(period_id)),
                    ('state', 'in', ('draft', 'ACCOUNTVALIDATIONFAILED')),
                ])
                if entries_to_validate:
                    entries_to_validate.write({
                        'state': 'ACCOUNTVALIDATED',
                        'validated_at': fields.Datetime.now(),
                        'validated_by': self.env.user.name,
                    })
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('CBS Account Validation Result'),
                    'message': toast_message,
                    'type': 'success',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'}
                }
            }

    def action_transfer_data_to_cbs(self, *args, **kwargs):
        """Calls CBS POST /api/v2/payroll/transfer-to-cbs to transfer payroll entries for the active period to Finacle CBS.
        Displays response message in a sticky notification.
        """
        endpoint, token = self._get_cbs_session()
        api_url = f"{endpoint}/api/v2/payroll/transfer-to-cbs"
        headers = {
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
        }

        # 1. Resolve period_id
        period_id = None
        for key in ('default_period_id', 'period_id', 'search_default_period_id'):
            if self.env.context.get(key):
                try:
                    period_id = int(self.env.context[key])
                    break
                except (ValueError, TypeError):
                    pass

        if not period_id and self:
            periods = self.mapped('period_id')
            if periods:
                period_id = periods[0].id

        if not period_id:
            latest_entry = self.sudo().search([('period_id.state', '=', 'open')], order='period_id desc', limit=1)
            if latest_entry and latest_entry.period_id:
                period_id = latest_entry.period_id.id

        if not period_id:
            open_period = self.env['hr.payroll.period'].sudo().search([('state', '=', 'open')], order='id desc', limit=1)
            if open_period:
                period_id = open_period.id

        if not period_id:
            latest_any = self.sudo().search([], order='period_id desc', limit=1)
            if latest_any and latest_any.period_id:
                period_id = latest_any.period_id.id

        if not period_id:
            raise UserError(_(
                "Could not determine the Payroll Period for CBS Transfer.\n\n"
                "Please make sure an active Payroll Period is open or journal entries exist."
            ))

        params = {
            'periodId': int(period_id),
            'payrollPeriodId': int(period_id),
            'payroll_period_id': int(period_id),
            'period_id': int(period_id),
        }
        payload = {
            'periodId': int(period_id),
            'payrollPeriodId': int(period_id),
            'payroll_period_id': int(period_id),
            'period_id': int(period_id),
        }

        try:
            api_res = requests.post(api_url, headers=headers, params=params, json=payload, timeout=180)
        except Exception as e:
            raise UserError(_("Failed to call CBS Transfer API at %s:\n%s") % (api_url, str(e)))

        res_data = {}
        try:
            if api_res.text:
                res_data = api_res.json()
        except Exception:
            pass

        lines = []
        if isinstance(res_data, dict):
            base_msg = res_data.get('message') or res_data.get('msg') or res_data.get('description') or res_data.get('error') or ""
            if base_msg:
                lines.append(str(base_msg).strip())
            if 'transferredRows' in res_data:
                lines.append(_("Transferred Rows: %s") % f"{int(res_data['transferredRows'] or 0):,}")
            elif 'totalRows' in res_data:
                lines.append(_("Total Rows: %s") % f"{int(res_data['totalRows'] or 0):,}")
            if res_data.get('status'):
                lines.append(_("CBS Status: %s") % str(res_data['status']).upper())
        elif isinstance(res_data, str) and res_data.strip():
            lines.append(res_data.strip())
        elif api_res.text:
            lines.append(api_res.text[:300])

        api_msg = "\n".join(lines)
        status_val = str(res_data.get('status', '')).lower() if isinstance(res_data, dict) else ''
        is_success = api_res.status_code in (200, 201, 202) and status_val not in ('error', 'failed')
        is_already_notice = (
            not is_success
            and (
                api_res.status_code == 409
                or any(kw in api_msg.lower() for kw in ('already', 'transferred', 'nothing to', 'no rows'))
            )
        )

        if is_success:
            now_dt = fields.Datetime.now()
            uid = self.env.user.id
            self.env.cr.execute("""
                UPDATE bunna_payroll_journal_entry
                SET state = CASE
                        WHEN state IN ('GROUPED', 'VALIDATED', 'VALIDATION_FAILED', 'PROCESSING', 'IN_PROGRESS', 'POSTED', 'PARTIAL', 'COMPLETED', 'FAILED', 'TIMEOUT')
                        THEN state
                        ELSE 'CBSTRANSFERRED'
                    END,
                    maker_date = %s,
                    maker_by = %s,
                    write_uid = %s,
                    write_date = %s
                WHERE period_id = %s
            """, (now_dt, uid, uid, now_dt, int(period_id)))
            self.env.invalidate_all()
        elif is_already_notice:
            now_dt = fields.Datetime.now()
            uid = self.env.user.id
            self.env.cr.execute("""
                UPDATE bunna_payroll_journal_entry
                SET maker_date = COALESCE(maker_date, %s),
                    maker_by = COALESCE(maker_by, %s),
                    write_uid = %s,
                    write_date = %s
                WHERE period_id = %s
                  AND state = 'CBSTRANSFERRED'
                  AND (maker_by IS NULL OR maker_date IS NULL)
            """, (now_dt, uid, uid, now_dt, int(period_id)))
            self.env.invalidate_all()
        elif api_res.status_code not in (200, 201, 202, 409):
            raise UserError(_("CBS Data Transfer failed (HTTP %s):\n%s") % (
                api_res.status_code,
                api_msg or _("Unexpected response from CBS.")
            ))

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('CBS Data Transfer Response'),
                'message': api_msg or (_("Payroll data transferred to CBS successfully.") if is_success else _("CBS transfer returned HTTP %s") % api_res.status_code),
                'type': 'success' if is_success else 'warning',
                'sticky': True,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }



    @api.depends('period_id', 'group_code', 'amount', 'flag')
    def _compute_group_balance(self):
        period_ids = self.mapped('period_id').ids
        if not period_ids:
            for rec in self:
                rec.is_group_unbalanced = False
                rec.group_balance_diff = 0.0
            return

        self.env.cr.execute("""
            SELECT
                period_id,
                group_code,
                ROUND(COALESCE(SUM(CASE WHEN flag = 'D' THEN amount ELSE 0 END), 0)::numeric, 2) AS debit,
                ROUND(COALESCE(SUM(CASE WHEN flag = 'C' THEN amount ELSE 0 END), 0)::numeric, 2) AS credit
            FROM bunna_payroll_journal_entry
            WHERE period_id IN %s
            GROUP BY period_id, group_code
        """, (tuple(period_ids),))

        balance_map = {}
        for pid, grp, deb, cred in self.env.cr.fetchall():
            diff = round(float(deb - cred), 2)
            is_unbalanced = abs(diff) >= 0.01
            balance_map[(pid, grp)] = (is_unbalanced, diff)

        for rec in self:
            key = (rec.period_id.id, rec.group_code)
            is_unbal, diff = balance_map.get(key, (False, 0.0))
            rec.is_group_unbalanced = is_unbal
            rec.group_balance_diff = diff

    @api.model
    def init(self):
        super().init()
        self.env.cr.execute("""
            UPDATE bunna_payroll_journal_entry
            SET state = 'ACCOUNTVALIDATED'
            WHERE state = 'account_validated';

            UPDATE bunna_payroll_journal_entry
            SET state = 'CBSTRANSFERRED'
            WHERE state = 'cbs_transferred';
        """)



class HrPayrollPeriod(models.Model):
    _inherit = 'hr.payroll.period'

    journal_entry_ids = fields.One2many(
        'bunna.payroll.journal.entry',
        'period_id',
        string='CBS Journal Entries',
        readonly=True
    )
    journal_entry_count = fields.Integer(
        string='Journal Entries Count',
        compute='_compute_journal_entry_count'
    )
    total_journal_debit = fields.Float(
        string='Total Debit',
        compute='_compute_journal_totals',
        digits=(16, 2)
    )
    total_journal_credit = fields.Float(
        string='Total Credit',
        compute='_compute_journal_totals',
        digits=(16, 2)
    )
    journal_is_balanced = fields.Boolean(
        string='CBS Balanced',
        compute='_compute_journal_totals',
        help='True if all CBS journal entry group codes are balanced.'
    )
    unbalanced_group_summary = fields.Text(
        string='Unbalanced Groups Summary',
        compute='_compute_journal_totals',
        help='Detailed summary of debit vs credit for unbalanced groups.'
    )

    @api.depends('journal_entry_ids')
    def _compute_journal_entry_count(self):
        for rec in self:
            rec.journal_entry_count = len(rec.journal_entry_ids)

    @api.depends('journal_entry_ids.amount', 'journal_entry_ids.flag', 'journal_entry_ids.group_code')
    def _compute_journal_totals(self):
        for rec in self:
            entries = rec.journal_entry_ids
            debits = sum(entries.filtered(lambda e: e.flag == 'D').mapped('amount'))
            credits = sum(entries.filtered(lambda e: e.flag == 'C').mapped('amount'))
            rec.total_journal_debit = debits
            rec.total_journal_credit = credits

            unbalanced_list = []
            group_codes = set(entries.mapped('group_code'))
            for grp in sorted(group_codes):
                g_entries = entries.filtered(lambda e: e.group_code == grp)
                g_deb = round(sum(g_entries.filtered(lambda e: e.flag == 'D').mapped('amount')), 2)
                g_cred = round(sum(g_entries.filtered(lambda e: e.flag == 'C').mapped('amount')), 2)
                g_diff = round(g_deb - g_cred, 2)
                if abs(g_diff) >= 0.01:
                    grp_name = dict(g_entries._fields['group_code'].selection).get(grp, grp)
                    unbalanced_list.append(
                        f"• Group {grp_name}: Debit = {g_deb:,.2f}, Credit = {g_cred:,.2f} (Diff = {g_diff:+,.2f})"
                    )

            rec.journal_is_balanced = len(unbalanced_list) == 0 and len(entries) > 0
            rec.unbalanced_group_summary = "\n".join(unbalanced_list) if unbalanced_list else False

    def action_view_journal_entries(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('bunna_hr_payroll.action_bunna_payroll_journal_entry')
        action['domain'] = [('period_id', '=', self.id)]
        action['context'] = {
            'default_period_id': self.id,
            'search_default_period_id': self.id,
            'search_default_group_by_group_code': 1,
        }
        return action


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    journal_entry_count = fields.Integer(
        string='CBS Entries',
        compute='_compute_journal_entry_count'
    )

    def _compute_journal_entry_count(self):
        for run in self:
            if run.period_id:
                run.journal_entry_count = len(run.period_id.journal_entry_ids)
            else:
                run.journal_entry_count = 0

    def action_view_journal_entries(self):
        self.ensure_one()
        if not self.period_id:
            raise UserError(_("Please assign a Payroll Period to this batch first."))
        return self.period_id.action_view_journal_entries()
