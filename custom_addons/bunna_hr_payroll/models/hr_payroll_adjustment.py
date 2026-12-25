# -*- coding: utf-8 -*-

import re
import logging
import requests
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError

_logger = logging.getLogger(__name__)

# Protected types that are strictly synchronized via API and locked from manual modification
PROTECTED_CODES = {'OD', 'ASBEZA', 'CIAB', 'CIA', 'CIA-ALL', 'CASH_INDEMNITY', 'PENALTY', 'PENALTY_REFUND', 'ACTING', 'DISTURB'}
PROTECTED_NAMES = {
    'OD', 'ASBEZA', 'CASH INDEMNITY', 'CASH INDEMNITY ALLOWANCE', 'CASH INDEMNITY BANK',
    'PENALTY', 'DISCIPLINARY PENALTY', 'PENALTY REFUND', 'DISCIPLINARY PENALTY REFUND',
    'APPEAL PENALTY REIMBURSEMENT', 'ACTING', 'ACTING ALLOWANCE',
    'DISTURB', 'DISTURBANCE', 'DISTURBANCE ALLOWANCE',
}


def is_protected_adjustment(name=None, code=None, rule_code=None):
    """Check if adjustment is one of OD, ASBEZA, or Cash Indemnity."""
    if code and str(code).strip().upper() in PROTECTED_CODES:
        return True
    if rule_code and str(rule_code).strip().upper() in PROTECTED_CODES:
        return True
    if name:
        clean_name = str(name).strip().upper()
        for p in PROTECTED_NAMES:
            if clean_name == p or clean_name.startswith(p + ' ') or clean_name.startswith(p + '-'):
                return True
    return False


class HrPayrollAdjustment(models.Model):
    _name = 'hr.payroll.adjustment'
    _description = 'Payroll Adjustment'
    _order = 'creation_date desc, id desc'

    name = fields.Char(
        string='Particulars',
        required=True,
        help='Name or title of the payroll adjustment batch (e.g. "OD Deduction April 2026", "Audit & Finance", "Cash Indemnity April 2026")'
    )
    code = fields.Char(
        string='Rule Code',
        help='Salary Rule Code linked to this adjustment (e.g. OTHER, OD, ASBEZA, CIAB, CIA, CIA-ALL, CS, LU, COD)'
    )
    salary_rule_id = fields.Many2one(
        'hr.salary.rule',
        string='Salary Element',
        domain="[('category_id.code', 'in', ('DED', 'ADHDED')), ('code', 'not in', ('OD', 'ASBEZA', 'CIAB', 'CIA', 'CS', 'LU', 'PENALTY', 'IT', 'TAX')), ('code', 'not ilike', 'tax')]",
        help='Select the salary deduction rule that represents this adjustment in the payroll computation (manual deductions only)',
        ondelete='set null'
    )
    payroll_period_id = fields.Many2one(
        'hr.payroll.period',
        string='Payroll Period',
        help='Payroll Period associated with this adjustment batch',
        ondelete='restrict',
        required=True,
        index=True
    )
    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Payroll Period',
        compute='_compute_period_id',
        inverse='_inverse_period_id',
        store=True,
        index=True
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'payroll_period_id' in fields_list and not res.get('payroll_period_id'):
            # Default to context period or current open period
            ctx_period_id = self.env.context.get('default_payroll_period_id') or self.env.context.get('default_period_id')
            if ctx_period_id:
                res['payroll_period_id'] = ctx_period_id
            else:
                open_period = self.env['hr.payroll.period'].search([('state', '=', 'open')], limit=1)
                if open_period:
                    res['payroll_period_id'] = open_period.id
        return res

    @api.constrains('payroll_period_id')
    def _check_payroll_period_id(self):
        for rec in self:
            if not rec.payroll_period_id:
                raise ValidationError(_("A Payroll Period is mandatory for all adjustment batches."))

    @api.depends('payroll_period_id')
    def _compute_period_id(self):
        for rec in self:
            rec.period_id = rec.payroll_period_id

    def _inverse_period_id(self):
        for rec in self:
            if rec.period_id and not rec.payroll_period_id:
                rec.payroll_period_id = rec.period_id
    default_bank_account = fields.Char(
        string='Default Deduction Account',
        size=13,
        help='Standard 13-digit destination account for batch transfer'
    )
    creation_date = fields.Datetime(
        string='Creation Date',
        default=fields.Datetime.now,
        readonly=True,
        copy=False,
        help='Timestamp when this adjustment record was first created'
    )
    last_change_date = fields.Datetime(
        string='Last Change Date',
        default=fields.Datetime.now,
        readonly=True,
        copy=False,
        help='Timestamp when this adjustment record was last updated'
    )
    is_api_synced = fields.Boolean(
        string='API Synced',
        default=False,
        readonly=True,
        help='Indicates this adjustment was synchronized via external API (e.g. OD, ASBEZA, Cash Indemnity).'
    )
    api_sync_label = fields.Char(
        string='API Synced',
        compute='_compute_api_sync_label',
        store=True,
        help='Status indicator: Synced or Manual'
    )
    active = fields.Boolean(
        string='Active',
        default=True,
        help='If unchecked, all employee lines in this adjustment will be excluded from payslips.'
    )
    comments = fields.Text(
        string='Comments / Description',
        help='Additional remarks or internal notes'
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
        required=True
    )
    line_ids = fields.One2many(
        'hr.payroll.adjustment.line',
        'adjustment_id',
        string='Adjustment Details',
        copy=True
    )
    total_amount = fields.Float(
        string='Total Amount',
        compute='_compute_totals',
        store=True,
        digits=(16, 2)
    )
    employee_count = fields.Integer(
        string='Employee Count',
        compute='_compute_totals',
        store=True
    )

    @api.depends('is_api_synced', 'code', 'name', 'salary_rule_id.code')
    def _compute_api_sync_label(self):
        for rec in self:
            rule_code = rec.salary_rule_id.code if rec.salary_rule_id else False
            if rec.is_api_synced or is_protected_adjustment(name=rec.name, code=rec.code, rule_code=rule_code):
                rec.api_sync_label = 'Synced'
            else:
                rec.api_sync_label = 'Manual'

    @api.constrains('default_bank_account')
    def _check_default_bank_account(self):
        for rec in self:
            if rec.default_bank_account:
                clean_acc = rec.default_bank_account.strip()
                if len(clean_acc) != 13 or not clean_acc.isdigit():
                    raise ValidationError(_(
                        "The Default Deduction Account must be exactly 13 numeric digits."
                    ))

    @api.depends('line_ids.amount', 'line_ids.active')
    def _compute_totals(self):
        for rec in self:
            active_lines = rec.line_ids.filtered(lambda l: l.active)
            rec.total_amount = sum(active_lines.mapped('amount'))
            rec.employee_count = len(active_lines)

    @api.onchange('salary_rule_id')
    def _onchange_salary_rule_id(self):
        if self.salary_rule_id:
            self.code = self.salary_rule_id.code or 'OTHER'

    # ─────────────────────────────────────────────────────────────────────────
    # CRUD VALIDATIONS: PREVENT MANUAL CREATION/EDITING OF OD, ASBEZA & CASH INDEMNITY
    # ─────────────────────────────────────────────────────────────────────────
    @api.model_create_multi
    def create(self, vals_list):
        from_api = self.env.context.get('from_api', False)
        for vals in vals_list:
            vals['creation_date'] = fields.Datetime.now()
            vals['last_change_date'] = fields.Datetime.now()
            if vals.get('payroll_period_id') and not vals.get('period_id'):
                vals['period_id'] = vals['payroll_period_id']
            elif vals.get('period_id') and not vals.get('payroll_period_id'):
                vals['payroll_period_id'] = vals['period_id']
            rule_code = False
            if vals.get('salary_rule_id'):
                rule = self.env['hr.salary.rule'].browse(vals['salary_rule_id'])
                rule_code = rule.code
            if not from_api and (is_protected_adjustment(name=vals.get('name'), code=vals.get('code'), rule_code=rule_code) or (rule_code and str(rule_code).strip().upper() in ('CS', 'LU', 'PENALTY'))):
                raise ValidationError(_(
                    "This adjustment element cannot be created manually.\n"
                    "OD, ASBEZA, Cash Indemnity, Cost Sharing, Labour Union, and Disciplinary Penalty are managed via API synchronization or automated deductions."
                ))
            if from_api or is_protected_adjustment(name=vals.get('name'), code=vals.get('code'), rule_code=rule_code):
                vals['is_api_synced'] = True
        return super().create(vals_list)

    def write(self, vals):
        from_api = self.env.context.get('from_api', False)
        if not from_api:
            for rec in self:
                rule_code = rec.salary_rule_id.code if rec.salary_rule_id else False
                if rec.is_api_synced or is_protected_adjustment(name=rec.name, code=rec.code, rule_code=rule_code):
                    raise ValidationError(_(
                        "Adjustments for OD, ASBEZA, and Cash Indemnity are synchronized via API.\n"
                        "Editing or modifying these records manually is not allowed."
                    ))
                target_code = vals.get('code')
                target_rule_code = False
                if vals.get('salary_rule_id'):
                    rule = self.env['hr.salary.rule'].browse(vals['salary_rule_id'])
                    target_rule_code = rule.code
                if is_protected_adjustment(name=vals.get('name'), code=target_code, rule_code=target_rule_code):
                    raise ValidationError(_(
                        "Cannot rename or change an adjustment to OD, ASBEZA, or Cash Indemnity manually."
                    ))
        vals['last_change_date'] = fields.Datetime.now()
        res = super().write(vals)
        if 'active' in vals:
            for rec in self:
                rec.line_ids._sync_to_contracts()
        return res

    def unlink(self):
        from_api = self.env.context.get('from_api', False)
        if not from_api:
            for rec in self:
                rule_code = rec.salary_rule_id.code if rec.salary_rule_id else False
                if rec.is_api_synced or is_protected_adjustment(name=rec.name, code=rec.code, rule_code=rule_code):
                    raise ValidationError(_(
                        "Adjustments for OD, ASBEZA, and Cash Indemnity are synchronized via API and cannot be deleted manually."
                    ))
        lines = self.mapped('line_ids')
        employees = lines.mapped('employee_id')
        res = super().unlink()
        if employees and 'hr.payroll.adjustment.line' in self.env:
            self.env['hr.payroll.adjustment.line']._sync_to_contracts_for_employees(employees)
        return res

    @api.model
    def sync_payroll_adjustments(self, particulars, records, code='OTHER', rule_id=False, default_account=False, period_id=False):
        """
        API Method to synchronize or create a batch adjustment with employee lines from an external DB.
        """
        self_api = self.with_context(from_api=True)
        norm_code = (code or 'OTHER').strip().upper()

        # Resolve period_id if not explicitly provided
        resolved_period_id = False
        if period_id:
            if isinstance(period_id, int):
                resolved_period_id = period_id
            elif hasattr(period_id, 'id'):
                resolved_period_id = period_id.id
            elif isinstance(period_id, str):
                p_rec = self.env['hr.payroll.period'].search([
                    '|', ('name', '=', period_id.strip()),
                         ('name', 'ilike', period_id.strip())
                ], limit=1)
                if p_rec:
                    resolved_period_id = p_rec.id

        if not resolved_period_id and particulars:
            all_periods = self.env['hr.payroll.period'].search([])
            for p in all_periods:
                if p.name and p.name.strip().lower() in particulars.lower():
                    resolved_period_id = p.id
                    break

        if not resolved_period_id:
            open_periods = self.env['hr.payroll.period'].search([('state', '=', 'open')], limit=1)
            if open_periods:
                resolved_period_id = open_periods.id

        adjustment = self_api.search([('name', '=', particulars)], limit=1)
        if not adjustment:
            create_vals = {
                'name': particulars,
                'code': norm_code,
                'salary_rule_id': rule_id or False,
                'default_bank_account': default_account or False,
                'is_api_synced': True,
                'active': True,
            }
            if resolved_period_id:
                create_vals['payroll_period_id'] = resolved_period_id
                create_vals['period_id'] = resolved_period_id
            adjustment = self_api.create(create_vals)
        else:
            vals = {
                'code': norm_code,
                'is_api_synced': True,
                'active': True,
                'last_change_date': fields.Datetime.now()
            }
            if default_account:
                vals['default_bank_account'] = default_account
            if resolved_period_id and (not adjustment.payroll_period_id or not adjustment.period_id):
                vals['payroll_period_id'] = resolved_period_id
                vals['period_id'] = resolved_period_id
            adjustment.write(vals)

        # Deactivate previous OD adjustments & lines when a new OD adjustment is synced
        is_od = (norm_code == 'OD' or 'OD' in particulars.upper().split() or particulars.upper().startswith('OD'))
        if is_od:
            other_ods = self_api.search([
                ('id', '!=', adjustment.id),
                ('active', '=', True),
                '|', ('code', '=', 'OD'),
                     ('name', 'ilike', 'OD')
            ])
            if other_ods:
                other_ods.write({'active': False})
                other_ods.mapped('line_ids').write({'active': False})

        for rec in records:
            emp = False
            if rec.get('employee_id'):
                emp = self.env['hr.employee'].browse(rec['employee_id'])
            elif rec.get('employee_identification'):
                emp = self.env['hr.employee'].search([
                    '|',
                    ('employee_identification', '=', str(rec['employee_identification']).strip()),
                    ('identification_id', '=', str(rec['employee_identification']).strip())
                ], limit=1)

            if not emp or not emp.exists():
                continue

            amount = float(rec.get('amount') or 0.0)
            net_amount = float(rec.get('net_amount') or rec.get('netAmount') or 0.0)
            balance = float(rec.get('balance') or 0.0)
            salary_amount = float(rec.get('salary_amount') or rec.get('salaryAmount') or 0.0)
            tax_amount = float(rec.get('tax_amount') or rec.get('taxAmount') or 0.0)
            ciamount = float(rec.get('ciamount') or rec.get('ci_amount') or rec.get('ciAmount') or 0.0)

            comments = rec.get('comments', '')
            bank_account = str(rec.get('bank_account') or default_account or adjustment.default_bank_account or '').strip()
            active = rec.get('active', True)

            existing_line = self.env['hr.payroll.adjustment.line'].with_context(from_api=True).search([
                ('adjustment_id', '=', adjustment.id),
                ('employee_id', '=', emp.id)
            ], limit=1)

            line_vals = {
                'adjustment_id': adjustment.id,
                'employee_id': emp.id,
                'bank_account': bank_account,
                'amount': amount,
                'net_amount': net_amount,
                'balance': balance,
                'salary_amount': salary_amount,
                'tax_amount': tax_amount,
                'ciamount': ciamount,
                'comments': comments,
                'active': active,
            }

            if existing_line:
                existing_line.write(line_vals)
            else:
                self.env['hr.payroll.adjustment.line'].with_context(from_api=True).create(line_vals)

        if adjustment.line_ids:
            adjustment.line_ids._sync_to_contracts()

        return adjustment.id

    def _run_init_sql(self, sql):
        with self.env.cr.savepoint():
            self.env.cr.execute(sql)

    @api.model
    def init(self):
        super().init()
        try:
            self._run_init_sql("""
                DO $$
                BEGIN
                    IF EXISTS (SELECT FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'hr_other_deduction') THEN
                        ALTER TABLE hr_other_deduction RENAME TO hr_payroll_adjustment;
                    END IF;

                    IF EXISTS (SELECT FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'hr_other_deduction_line') THEN
                        ALTER TABLE hr_other_deduction_line RENAME TO hr_payroll_adjustment_line;
                    END IF;

                    IF EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'hr_payroll_adjustment_line' AND column_name = 'deduction_id') THEN
                        ALTER TABLE hr_payroll_adjustment_line RENAME COLUMN deduction_id TO adjustment_id;
                    END IF;

                    IF EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'hr_payroll_adjustment' AND column_name = 'deduction_type_id') THEN
                        ALTER TABLE hr_payroll_adjustment RENAME COLUMN deduction_type_id TO salary_rule_id;
                    END IF;
                END $$;

                CREATE EXTENSION IF NOT EXISTS pgcrypto;
                CREATE OR REPLACE FUNCTION cbs_encode(p_text text)
                RETURNS text
                LANGUAGE sql IMMUTABLE SECURITY DEFINER AS $$
                SELECT CASE
                WHEN p_text IS NULL OR p_text LIKE 'enc:%' THEN p_text
                ELSE 'enc:' || encode(pgp_sym_encrypt(p_text, 'q7Tz-Lp3VmX9kRw2YbN8hJdF5sCgE1aU4oIuW6tHyMxKjBnZ0rQe'), 'base64')
                END;
                $$;

                CREATE OR REPLACE FUNCTION cbs_decode(p_text text)
                RETURNS text
                LANGUAGE sql IMMUTABLE SECURITY DEFINER AS $$
                SELECT CASE
                WHEN p_text IS NULL THEN NULL
                WHEN p_text LIKE 'enc:%' THEN pgp_sym_decrypt(decode(substring(p_text from 5), 'base64'), 'q7Tz-Lp3VmX9kRw2YbN8hJdF5sCgE1aU4oIuW6tHyMxKjBnZ0rQe')
                ELSE p_text
                END;
                $$;

                DO $$
                BEGIN
                    IF to_regclass('public.hr_payroll_adjustment') IS NOT NULL THEN
                        IF NOT EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'hr_payroll_adjustment' AND column_name = 'payroll_period_id') THEN
                            ALTER TABLE hr_payroll_adjustment ADD COLUMN payroll_period_id integer;
                        END IF;

                        IF NOT EXISTS (SELECT FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'hr_payroll_adjustment' AND column_name = 'period_id') THEN
                            ALTER TABLE hr_payroll_adjustment ADD COLUMN period_id integer;
                        ELSE
                            ALTER TABLE hr_payroll_adjustment ALTER COLUMN period_id DROP NOT NULL;
                        END IF;

                        -- Allow multiple adjustment batches (e.g. OTHER deductions) with the same code in one period
                        ALTER TABLE hr_payroll_adjustment DROP CONSTRAINT IF EXISTS uq_hr_payroll_adjustment_code_period;
                        DROP INDEX IF EXISTS uq_hr_payroll_adjustment_code_period;

                        ALTER TABLE hr_payroll_adjustment ALTER COLUMN active SET DEFAULT true;
                        UPDATE hr_payroll_adjustment SET active = true WHERE active IS NULL;

                        UPDATE hr_payroll_adjustment 
                        SET payroll_period_id = period_id 
                        WHERE payroll_period_id IS NULL AND period_id IS NOT NULL;

                        UPDATE hr_payroll_adjustment 
                        SET period_id = payroll_period_id 
                        WHERE period_id IS NULL AND payroll_period_id IS NOT NULL;

                        UPDATE hr_payroll_adjustment 
                        SET is_api_synced = True, api_sync_label = 'Synced' 
                        WHERE code IN ('OD', 'ASBEZA', 'CIAB', 'CIA', 'CIA-ALL', 'CASH_INDEMNITY') 
                           OR name ILIKE '%OD%' 
                           OR name ILIKE '%ASBEZA%' 
                           OR name ILIKE '%Cash Indemnity%';
                        
                        UPDATE hr_payroll_adjustment 
                        SET is_api_synced = False, api_sync_label = 'Manual' 
                        WHERE is_api_synced IS NULL;
                    END IF;
                END $$;

                DO $$
                BEGIN
                    IF to_regclass('public.hr_payroll_adjustment_line') IS NOT NULL THEN
                        ALTER TABLE hr_payroll_adjustment_line ADD COLUMN IF NOT EXISTS net_amount numeric(16, 2) DEFAULT 0.0;
                        ALTER TABLE hr_payroll_adjustment_line ADD COLUMN IF NOT EXISTS balance numeric(16, 2) DEFAULT 0.0;
                        ALTER TABLE hr_payroll_adjustment_line ADD COLUMN IF NOT EXISTS salary_amount numeric(16, 2) DEFAULT 0.0;
                        ALTER TABLE hr_payroll_adjustment_line ADD COLUMN IF NOT EXISTS tax_amount numeric(16, 2) DEFAULT 0.0;
                        ALTER TABLE hr_payroll_adjustment_line ADD COLUMN IF NOT EXISTS ciamount numeric(16, 2) DEFAULT 0.0;
                        ALTER TABLE hr_payroll_adjustment_line ADD COLUMN IF NOT EXISTS payroll_period_id integer;
                        ALTER TABLE hr_payroll_adjustment_line ADD COLUMN IF NOT EXISTS period_id integer;
                        ALTER TABLE hr_payroll_adjustment_line ALTER COLUMN active SET DEFAULT true;
                        UPDATE hr_payroll_adjustment_line SET active = true WHERE active IS NULL;

                        UPDATE hr_payroll_adjustment_line l
                        SET payroll_period_id = COALESCE(l.payroll_period_id, a.payroll_period_id, a.period_id),
                            period_id = COALESCE(l.period_id, a.period_id, a.payroll_period_id),
                            code = COALESCE(NULLIF(BTRIM(l.code), ''), NULLIF(BTRIM(a.code), ''))
                        FROM hr_payroll_adjustment a
                        WHERE l.adjustment_id = a.id
                          AND (
                              l.payroll_period_id IS NULL
                              OR l.period_id IS NULL
                              OR l.code IS NULL
                              OR BTRIM(l.code) = ''
                          );
                    END IF;
                END $$;
            """)
        except Exception as e:
            _logger.warning("Could not initialize pgcrypto / migration in hr.payroll.adjustment: %s", e)

    @api.model
    def _sync_external_db_adjustments(self, period_ids=None):
        """Normalize adjustment headers & lines inserted directly in PostgreSQL by external CBS APIs."""
        cr = self.env.cr
        updated = False
        cr.execute("""
            UPDATE hr_payroll_adjustment
            SET active = COALESCE(active, TRUE),
                payroll_period_id = COALESCE(payroll_period_id, period_id),
                period_id = COALESCE(period_id, payroll_period_id)
            WHERE active IS NULL
               OR (payroll_period_id IS NULL AND period_id IS NOT NULL)
               OR (period_id IS NULL AND payroll_period_id IS NOT NULL)
        """)
        if cr.rowcount:
            updated = True

        cr.execute("""
            UPDATE hr_payroll_adjustment a
            SET code = COALESCE(NULLIF(BTRIM(a.code), ''), NULLIF(BTRIM(r.code), ''))
            FROM hr_salary_rule r
            WHERE a.salary_rule_id = r.id
              AND (a.code IS NULL OR BTRIM(a.code) = '')
              AND r.code IS NOT NULL
        """)
        if cr.rowcount:
            updated = True

        cr.execute("""
            UPDATE hr_payroll_adjustment a
            SET is_api_synced = TRUE,
                api_sync_label = 'Synced'
            WHERE (is_api_synced IS NULL OR is_api_synced = FALSE)
              AND (
                  UPPER(BTRIM(COALESCE(code, ''))) IN ('OD', 'ASBEZA', 'CIAB', 'CIA', 'CIA-ALL', 'CASH_INDEMNITY')
                  OR name ~* '(^|[^A-Z0-9])(OD|ASBEZA)([^A-Z0-9]|$)'
                  OR name ILIKE '%Cash Indemnity%'
              )
        """)
        if cr.rowcount:
            updated = True

        cr.execute("""
            UPDATE hr_payroll_adjustment_line l
            SET active = COALESCE(l.active, TRUE),
                payroll_period_id = COALESCE(l.payroll_period_id, a.payroll_period_id, a.period_id),
                period_id = COALESCE(l.period_id, a.period_id, a.payroll_period_id),
                code = COALESCE(NULLIF(BTRIM(l.code), ''), NULLIF(BTRIM(a.code), ''))
            FROM hr_payroll_adjustment a
            WHERE l.adjustment_id = a.id
              AND (
                  l.active IS NULL
                  OR (l.payroll_period_id IS NULL AND COALESCE(a.payroll_period_id, a.period_id) IS NOT NULL)
                  OR (l.period_id IS NULL AND COALESCE(a.period_id, a.payroll_period_id) IS NOT NULL)
                  OR ((l.code IS NULL OR BTRIM(l.code) = '') AND NULLIF(BTRIM(a.code), '') IS NOT NULL)
              )
        """)
        if cr.rowcount:
            updated = True

        if updated:
            self.env.invalidate_all()

    def action_fetch_cbs_od_asbeza(self, *args, **kwargs):
        """
        Triggered by user to call CBS API for OD & ASBEZA.
        Reads credentials from cbs_integration, calls login to get access token,
        then calls /api/v2/payroll/load-deduction to populate the remote deduction table.
        """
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

        # 1. Login to get access token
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

        # Determine active open Payroll Period
        open_periods = self.env['hr.payroll.period'].search([('state', '=', 'open')])
        if not open_periods:
            raise UserError(_(
                "No OPEN Payroll Period found.\n\n"
                "Please configure and open a Payroll Period before fetching OD & ASBEZA from CBS."
            ))
        if len(open_periods) > 1:
            names = ", ".join(open_periods.mapped('name'))
            raise UserError(_(
                "Multiple OPEN Payroll Periods found (%s).\n\n"
                "There must be exactly ONE active open Payroll Period to fetch OD & ASBEZA. "
                "Please ensure only one matching period is open."
            ) % names)

        period = open_periods[0]
        period_id_int = int(period.id)
        if period_id_int <= 0:
            raise UserError(_("Invalid Payroll Period ID: %s. It must be a positive number.") % period_id_int)

        # 2. Call load-deduction
        load_url = f"{endpoint}/api/v2/payroll/load-deduction"
        headers = {
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json'
        }
        params = {
            'payrollPeriodId': period_id_int,
            'payroll_period_id': period_id_int,
        }
        payload = {
            'payrollPeriodId': period_id_int,
            'payroll_period_id': period_id_int,
        }
        try:
            load_res = requests.post(load_url, headers=headers, params=params, json=payload, timeout=120)
        except Exception as e:
            raise UserError(_("Failed to call CBS Load Deduction API at %s:\n%s") % (load_url, str(e)))

        res_data = {}
        try:
            res_data = load_res.json() if load_res.text else {}
        except Exception:
            pass

        if load_res.status_code not in (200, 201, 202):
            err_msg = load_res.text
            if isinstance(res_data, dict):
                err_msg = res_data.get('message') or res_data.get('error') or res_data.get('description') or err_msg
            lower_msg = str(err_msg or '').lower()
            if load_res.status_code in (400, 409) and any(kw in lower_msg for kw in ('already', 'running', 'in progress', 'nothing to', 'no rows')):
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('CBS OD & ASBEZA Sync Notice'),
                        'message': str(err_msg).strip() or _('OD & ASBEZA sync returned a notice from CBS.'),
                        'sticky': True,
                        'type': 'warning',
                        'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                    }
                }
            raise UserError(_("CBS Load Deduction failed (HTTP %s):\n%s") % (load_res.status_code, err_msg))

        self.sudo()._sync_external_db_adjustments([period.id])

        rows = res_data.get('rowsInserted', 0) if isinstance(res_data, dict) else 0
        status = res_data.get('status', 'COMPLETED') if isinstance(res_data, dict) else 'COMPLETED'
        extra_msg = (res_data.get('message') or res_data.get('description') or '') if isinstance(res_data, dict) else ''

        msg_lines = [
            _('OD & ASBEZA deductions synchronized for %s.') % period.name,
            _('Rows Inserted: %s') % f"{int(rows or 0):,}",
            _('Status: %s') % str(status).upper(),
        ]
        if extra_msg:
            msg_lines.insert(1, str(extra_msg).strip())

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('CBS OD & ASBEZA Synchronized'),
                'message': "\n".join(msg_lines),
                'sticky': False,
                'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_fetch_discipline_penalties(self, *args, **kwargs):
        """Fetch pending disciplinary penalties and appeal refunds from discipline_management."""
        Penalty = self.env['discipline.payroll.penalty'].sudo()
        pending = Penalty.search([
            ('state', '=', 'pending'),
            ('calculated_amount', '>', 0),
        ])
        if not pending:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Disciplinary Penalties'),
                    'message': _('No pending disciplinary penalties or refunds found to fetch.'),
                    'sticky': False,
                    'type': 'info',
                }
            }

        Period = self.env['hr.payroll.period']
        open_periods = Period.search([('state', '=', 'open')], order='date_from asc')
        fallback_period = open_periods[:1] or Period.search([], order='date_from desc', limit=1)
        if not fallback_period:
            raise UserError(_("No Payroll Period found. Please create or open a Payroll Period first."))

        rule_ded = self.env.ref('bunna_hr_payroll.rule_bunna_penalty', raise_if_not_found=False)
        rule_ref = self.env.ref('bunna_hr_payroll.rule_bunna_penalty_refund', raise_if_not_found=False)
        if not rule_ded or not rule_ref:
            raise UserError(_("Disciplinary Penalty salary rules (PENALTY / PENALTY_REFUND) are missing."))

        def resolve_period(pen):
            is_refund = (pen.transaction_type == 'refund')
            if pen.payroll_month and open_periods:
                try:
                    m_int = int(pen.payroll_month)
                    matched = open_periods.filtered(lambda p: p.date_from and p.date_from.month == m_int)
                    if matched:
                        return matched[0]
                except Exception:
                    pass
            # Refunds after payroll: never apply in the same period the parent deduction was paid;
            # otherwise allow falling back to an open subsequent period so refunds never get stuck.
            if is_refund:
                if fallback_period and pen.parent_penalty_id:
                    parent_lines = self.env['hr.payroll.adjustment.line'].sudo().search([
                        ('discipline_penalty_ids', 'in', [pen.parent_penalty_id.id]),
                        ('active', '=', True),
                    ])
                    parent_periods = parent_lines.mapped('adjustment_id.payroll_period_id')
                    if fallback_period in parent_periods:
                        return False
                    if parent_periods:
                        latest_parent_end = max((p.date_to for p in parent_periods if p.date_to), default=False)
                        if latest_parent_end and fallback_period.date_from and fallback_period.date_from > latest_parent_end:
                            return fallback_period
                return False
            if pen.effective_date:
                matched = Period.search([
                    ('date_from', '<=', pen.effective_date),
                    ('date_to', '>=', pen.effective_date),
                    ('state', '=', 'open'),
                ], limit=1)
                if matched:
                    return matched
            return fallback_period

        grouped = {}
        for pen in pending:
            if not pen.employee_id:
                continue
            period = resolve_period(pen)
            if not period:
                continue
            tx_type = 'refund' if pen.transaction_type == 'refund' else 'deduction'
            grouped.setdefault((period, tx_type), self.env['discipline.payroll.penalty'].sudo())
            grouped[(period, tx_type)] |= pen

        ded_count = 0
        ref_count = 0
        Adj = self.env['hr.payroll.adjustment'].sudo().with_context(from_api=True)
        Line = self.env['hr.payroll.adjustment.line'].sudo().with_context(from_api=True)

        for (period, tx_type), pens in grouped.items():
            is_refund = (tx_type == 'refund')
            rule = rule_ref if is_refund else rule_ded
            code = 'PENALTY_REFUND' if is_refund else 'PENALTY'
            batch_name = (
                f"Disciplinary Penalty Refund - {period.name}"
                if is_refund else
                f"Disciplinary Penalty - {period.name}"
            )
            batch = Adj.search([
                ('payroll_period_id', '=', period.id),
                ('code', '=', code),
                ('is_api_synced', '=', True),
            ], limit=1)
            if not batch:
                batch = Adj.create({
                    'name': batch_name,
                    'payroll_period_id': period.id,
                    'salary_rule_id': rule.id,
                    'code': code,
                    'is_api_synced': True,
                    'active': True,
                })
            elif not batch.active:
                batch.write({'active': True})

            by_emp = {}
            for p in pens:
                by_emp.setdefault(p.employee_id, self.env['discipline.payroll.penalty'].sudo())
                by_emp[p.employee_id] |= p

            for emp, emp_pens in by_emp.items():
                raw_acc = (
                    getattr(emp, 'bank_account_number', False)
                    or getattr(emp, 'account_number', False)
                    or getattr(emp, 'bank_account', False)
                    or ''
                )
                clean_acc = re.sub(r'\D', '', str(raw_acc or ''))
                if len(clean_acc) != 13:
                    clean_acc = '0000000000000'

                existing_line = self.env['hr.payroll.adjustment.line'].with_context(active_test=False).sudo().search([
                    ('adjustment_id', '=', batch.id),
                    ('employee_id', '=', emp.id),
                ], limit=1)

                refs = ", ".join(p.name for p in emp_pens if p.name)
                if existing_line:
                    merged_pens = (existing_line.discipline_penalty_ids | emp_pens).filtered(
                        lambda p: p.state in ('pending', 'transferred') and p.calculated_amount > 0
                    )
                    total_amt = round(sum(merged_pens.mapped('calculated_amount')), 2)
                    existing_line.with_context(from_api=True).write({
                        'discipline_penalty_ids': [(6, 0, merged_pens.ids)],
                        'amount': total_amt,
                        'active': bool(total_amt > 0),
                        'comments': refs,
                    })
                else:
                    total_amt = round(sum(emp_pens.mapped('calculated_amount')), 2)
                    Line.create({
                        'adjustment_id': batch.id,
                        'employee_id': emp.id,
                        'bank_account': clean_acc,
                        'adjustment_type': 'fixed',
                        'amount': total_amt,
                        'comments': refs,
                        'active': True,
                        'discipline_penalty_ids': [(6, 0, emp_pens.ids)],
                    })

                held_pens = emp_pens.filtered('is_appeal_held')
                if held_pens:
                    held_pens.write({'is_appeal_held': False})
                emp_pens.action_transmit_to_payroll()
                if is_refund:
                    ref_count += len(emp_pens)
                else:
                    ded_count += len(emp_pens)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Disciplinary Penalties Synchronized'),
                'message': _(
                    "Synced %d deduction(s) and %d refund(s) into Payroll Adjustments."
                ) % (ded_count, ref_count),
                'sticky': False,
                'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_fetch_acting_allowances(self, *args, **kwargs):
        """Fetch eligible Acting Allowance payouts from hr_employee_custom (supplementary.role / hr.supplementary.payout)."""
        if 'hr.supplementary.payout' not in self.env:
            raise UserError(_("Supplementary Role / Acting Payout model is not available."))

        Payout = self.env['hr.supplementary.payout'].sudo()
        payouts = Payout.search([
            ('status', '=', True),
            ('payout_value', '>', 0),
            ('supplementary_id3.state', 'in', ('approved', 'revoked')),
        ])
        if not payouts:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Acting Allowance'),
                    'message': _('No eligible Acting Allowance payouts found.'),
                    'sticky': False,
                    'type': 'info',
                }
            }

        Period = self.env['hr.payroll.period']
        open_periods = Period.search([('state', '=', 'open')], order='date_from asc')
        fallback_period = open_periods[:1] or Period.search([], order='date_from desc', limit=1)
        if not fallback_period:
            raise UserError(_("No Payroll Period found. Please create or open a Payroll Period first."))

        rule_acting = self.env.ref('bunna_hr_payroll.rule_bunna_acting', raise_if_not_found=False)
        if not rule_acting:
            raise UserError(_("Acting Allowance salary rule (ACTING) is missing."))

        def resolve_period(payout):
            if payout.hr_period_id:
                p = Period.browse(payout.hr_period_id).exists()
                if p:
                    return p
            ref_date = payout.payment_date or payout.period_start_date or payout.start_date
            if ref_date:
                matched = Period.search([
                    ('date_from', '<=', ref_date),
                    ('date_to', '>=', ref_date),
                    ('state', '=', 'open'),
                ], limit=1) or Period.search([
                    ('date_from', '<=', ref_date),
                    ('date_to', '>=', ref_date),
                ], limit=1)
                if matched:
                    return matched
            return fallback_period

        grouped = {}
        for payout in payouts:
            sup = payout.supplementary_id3
            emp = payout.employee_id or (sup.employee_name or sup.acting_employee if sup else False)
            if not emp or not sup:
                continue
            if sup.state == 'revoked' and sup.revoked_date:
                if payout.start_date and payout.start_date > sup.revoked_date:
                    continue
            period = resolve_period(payout)
            if not period:
                continue
            grouped.setdefault(period, {})
            grouped[period].setdefault(emp, Payout)
            grouped[period][emp] |= payout

        if not grouped:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Acting Allowance'),
                    'message': _('No eligible Acting Allowance payouts matched any payroll period.'),
                    'sticky': False,
                    'type': 'info',
                }
            }

        Adj = self.env['hr.payroll.adjustment'].sudo().with_context(from_api=True)
        Line = self.env['hr.payroll.adjustment.line'].sudo().with_context(from_api=True)
        synced_count = 0

        for period, emp_map in grouped.items():
            batch = Adj.search([
                ('payroll_period_id', '=', period.id),
                ('code', '=', 'ACTING'),
                ('is_api_synced', '=', True),
            ], limit=1)
            if not batch:
                batch = Adj.create({
                    'name': f"Acting Allowance - {period.name}",
                    'payroll_period_id': period.id,
                    'salary_rule_id': rule_acting.id,
                    'code': 'ACTING',
                    'is_api_synced': True,
                    'active': True,
                })
            elif not batch.active:
                batch.write({'active': True})

            for emp, emp_payouts in emp_map.items():
                raw_acc = (
                    getattr(emp, 'bank_account_number', False)
                    or getattr(emp, 'account_number', False)
                    or getattr(emp, 'bank_account', False)
                    or ''
                )
                clean_acc = re.sub(r'\D', '', str(raw_acc or ''))
                if len(clean_acc) != 13:
                    clean_acc = '0000000000000'

                total_amt = round(sum(emp_payouts.mapped('payout_value')), 2)
                refs = ", ".join(filter(None, emp_payouts.mapped('acting_reference')))

                existing_line = self.env['hr.payroll.adjustment.line'].with_context(active_test=False).sudo().search([
                    ('adjustment_id', '=', batch.id),
                    ('employee_id', '=', emp.id),
                ], limit=1)
                if existing_line:
                    existing_line.with_context(from_api=True).write({
                        'amount': total_amt,
                        'active': bool(total_amt > 0),
                        'comments': refs,
                    })
                else:
                    Line.create({
                        'adjustment_id': batch.id,
                        'employee_id': emp.id,
                        'bank_account': clean_acc,
                        'adjustment_type': 'fixed',
                        'amount': total_amt,
                        'comments': refs,
                        'active': bool(total_amt > 0),
                    })
                synced_count += 1

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Acting Allowance Synchronized'),
                'message': _("Synced Acting Allowance for %d employee(s) into Payroll Adjustments.") % synced_count,
                'sticky': False,
                'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_fetch_disturbance_allowances(self, *args, **kwargs):
        """Fetch one-time Disturbance Allowance from hr.job.history for bank-initiated transfers within open payroll periods."""
        if 'hr.job.history' not in self.env:
            raise UserError(_("Job History model (hr.job.history) is not available."))

        Period = self.env['hr.payroll.period']
        open_periods = Period.search([('state', '=', 'open')], order='date_from asc')
        target_periods = open_periods or Period.search([], order='date_from desc', limit=1)
        if not target_periods:
            raise UserError(_("No Payroll Period found. Please create or open a Payroll Period first."))

        rule_disturb = self.env.ref('bunna_hr_payroll.rule_bunna_disturb', raise_if_not_found=False)
        if not rule_disturb:
            raise UserError(_("Disturbance Allowance salary rule (DISTURB) is missing."))

        JobHist = self.env['hr.job.history'].sudo()
        Adj = self.env['hr.payroll.adjustment'].sudo().with_context(from_api=True)
        Line = self.env['hr.payroll.adjustment.line'].sudo().with_context(from_api=True)
        synced_count = 0

        for period in target_periods:
            histories = JobHist.search([
                ('transfer_initiation_type', '=', 'bank_initiated'),
                ('job_history_start_date', '>=', period.date_from),
                ('job_history_start_date', '<=', period.date_to),
            ])
            emp_map = {}
            for h in histories:
                if not h.employee_id:
                    continue
                amt = float(getattr(h, 'disturbance_payment', 0.0) or 0.0)
                if amt <= 0.0:
                    continue
                emp_map.setdefault(h.employee_id, {'amt': 0.0, 'refs': []})
                emp_map[h.employee_id]['amt'] += amt
                emp_map[h.employee_id]['refs'].append(
                    f"Transfer {h.job_history_start_date}"
                )

            if not emp_map:
                continue

            batch = Adj.search([
                ('payroll_period_id', '=', period.id),
                ('code', '=', 'DISTURB'),
                ('is_api_synced', '=', True),
            ], limit=1)
            if not batch:
                batch = Adj.create({
                    'name': f"Disturbance Allowance - {period.name}",
                    'payroll_period_id': period.id,
                    'salary_rule_id': rule_disturb.id,
                    'code': 'DISTURB',
                    'is_api_synced': True,
                    'active': True,
                })
            elif not batch.active:
                batch.write({'active': True})

            for emp, info in emp_map.items():
                raw_acc = (
                    getattr(emp, 'bank_account_number', False)
                    or getattr(emp, 'account_number', False)
                    or getattr(emp, 'bank_account', False)
                    or ''
                )
                clean_acc = re.sub(r'\D', '', str(raw_acc or ''))
                if len(clean_acc) != 13:
                    clean_acc = '0000000000000'

                total_amt = round(info['amt'], 2)
                refs = ", ".join(info['refs'])

                existing_line = self.env['hr.payroll.adjustment.line'].with_context(active_test=False).sudo().search([
                    ('adjustment_id', '=', batch.id),
                    ('employee_id', '=', emp.id),
                ], limit=1)
                if existing_line:
                    existing_line.with_context(from_api=True).write({
                        'amount': total_amt,
                        'active': bool(total_amt > 0),
                        'comments': refs,
                    })
                else:
                    Line.create({
                        'adjustment_id': batch.id,
                        'employee_id': emp.id,
                        'bank_account': clean_acc,
                        'adjustment_type': 'fixed',
                        'amount': total_amt,
                        'comments': refs,
                        'active': bool(total_amt > 0),
                    })
                synced_count += 1

        if not synced_count:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Disturbance Allowance'),
                    'message': _('No bank-initiated transfers with Disturbance Allowance found in the open payroll period(s).'),
                    'sticky': False,
                    'type': 'info',
                }
            }

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Disturbance Allowance Synchronized'),
                'message': _("Synced Disturbance Allowance for %d employee(s) into Payroll Adjustments.") % synced_count,
                'sticky': False,
                'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_open_fetch_cash_indemnity_wizard(self, *args, **kwargs):
        """Open the popup wizard to fetch Cash Indemnity from CBS with fromDate, toDate, workingDays."""
        return {
            'name': _('Fetch Cash Indemnity from CBS'),
            'type': 'ir.actions.act_window',
            'res_model': 'cbs.cash.indemnity.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': self.env.context,
        }


class HrPayrollAdjustmentLine(models.Model):
    _name = 'hr.payroll.adjustment.line'
    _description = 'Payroll Adjustment Employee Line'
    _order = 'adjustment_id, employee_id'

    _sql_constraints = [
        ('unique_adjustment_employee', 'unique(adjustment_id, employee_id)',
         'An employee can only appear once in a given adjustment detail batch!')
    ]

    adjustment_id = fields.Many2one(
        'hr.payroll.adjustment',
        string='Adjustment Batch',
        required=True,
        ondelete='cascade',
        index=True
    )
    payroll_period_id = fields.Many2one(
        'hr.payroll.period',
        string='Payroll Period',
        related='adjustment_id.payroll_period_id',
        store=True,
        readonly=True,
        index=True
    )
    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Payroll Period',
        related='adjustment_id.period_id',
        store=True,
        readonly=True,
        index=True
    )
    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        index=True
    )
    employee_identification = fields.Char(
        string='Employee ID',
        related='employee_id.employee_identification',
        store=True,
        readonly=True
    )
    department_id = fields.Many2one(
        'hr.department',
        string='Department',
        related='employee_id.department_id',
        store=True,
        readonly=True
    )
    bank_account = fields.Char(
        string='Adjustment Account (13 Digits)',
        size=13,
        required=True,
        help='13 numeric digits bank account'
    )
    adjustment_type = fields.Selection([
        ('percentage', 'Percentage'),
        ('fixed', 'Fixed Amount')
    ], string='Adjustment Type', default='fixed', required=True)

    amount = fields.Float(
        string='Adjustment Amount',
        required=True,
        digits=(16, 2),
        help='Adjustment amount for this employee'
    )
    ciamount = fields.Float(
        string='CI Amount',
        digits=(16, 2),
        default=0.0,
        help='Cash Indemnity Allowance amount from CBS API (added to CIA)'
    )
    tax_amount = fields.Float(
        string='Tax Amount',
        digits=(16, 2),
        default=0.0,
        help='Cash Indemnity Tax amount from CBS API (added directly to Income Tax)'
    )
    salary_amount = fields.Float(
        string='Salary Amount',
        digits=(16, 2),
        default=0.0,
        help='Cash Indemnity Salary amount from CBS API (added to Net Salary)'
    )
    net_amount = fields.Float(
        string='Net Amount',
        digits=(16, 2),
        default=0.0,
        help='Net amount returned by CBS API'
    )
    balance = fields.Float(
        string='Balance',
        digits=(16, 2),
        default=0.0,
        help='Remaining balance returned by CBS API'
    )
    comments = fields.Char(
        string='Comments',
        help='Specific circular, installment or reference note'
    )
    creation_date = fields.Datetime(
        string='Created',
        default=fields.Datetime.now,
        readonly=True,
        copy=False
    )
    last_change_date = fields.Datetime(
        string='Last Modified',
        default=fields.Datetime.now,
        readonly=True,
        copy=False
    )
    is_api_synced = fields.Boolean(
        string='API Synced',
        related='adjustment_id.is_api_synced',
        store=True,
        readonly=True
    )
    active = fields.Boolean(
        string='Active',
        default=True,
        help='Toggle to temporarily include or exclude this line from payroll processing'
    )
    code = fields.Char(
        string='Rule Code',
        related='adjustment_id.code',
        store=True,
        readonly=True
    )
    discipline_penalty_ids = fields.Many2many(
        'discipline.payroll.penalty',
        'hr_adj_line_discipline_penalty_rel',
        'adj_line_id',
        'penalty_id',
        string='Disciplinary Penalties',
        copy=False,
    )

    @api.model
    def _sync_from_discipline_penalties(self, penalties):
        """Recompute or deactivate adjustment lines linked to updated/cancelled discipline penalties."""
        if not penalties:
            return
        lines = self.with_context(active_test=False).sudo().search([
            ('discipline_penalty_ids', 'in', penalties.ids),
        ])
        for line in lines:
            active_pens = line.discipline_penalty_ids.filtered(
                lambda p: p.state in ('pending', 'transferred') and p.calculated_amount > 0
            )
            new_amt = round(sum(active_pens.mapped('calculated_amount')), 2)
            line.with_context(from_api=True).write({
                'amount': new_amt,
                'active': bool(new_amt > 0),
                'comments': ", ".join(active_pens.mapped('name')),
            })

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            acc = getattr(self.employee_id, 'bank_account_number', False) or \
                  getattr(self.employee_id, 'account_number', False) or \
                  getattr(self.employee_id, 'bank_account', False) or ''
            if acc:
                self.bank_account = str(acc).strip()
            elif self.adjustment_id and self.adjustment_id.default_bank_account:
                self.bank_account = self.adjustment_id.default_bank_account

    @api.constrains('bank_account')
    def _check_bank_account(self):
        for rec in self:
            if rec.bank_account:
                clean_acc = rec.bank_account.strip()
                if len(clean_acc) != 13 or not clean_acc.isdigit():
                    raise ValidationError(_(
                        "Employee %s deduction/adjustment account must be exactly 13 numeric digits (found '%s')."
                    ) % (rec.employee_id.name, rec.bank_account))

    @api.constrains('amount')
    def _check_amount(self):
        for rec in self:
            if rec.amount < 0:
                raise ValidationError(_("Adjustment amount cannot be negative."))

    def _sync_to_contracts(self):
        """Update active employee contract/version totals when adjustment lines change."""
        employees = self.mapped('employee_id')
        self._sync_to_contracts_for_employees(employees)

    @api.model
    def _sync_to_contracts_for_employees(self, employees):
        if not employees:
            return
        Version = self.env['hr.version'] if 'hr.version' in self.env else False
        if not Version:
            return

        for emp in employees:
            lines = self.search([
                ('employee_id', '=', emp.id),
                ('active', '=', True),
                ('adjustment_id.active', '=', True)
            ])
            od_amt = sum(lines.filtered(lambda l: l.code == 'OD' or (l.adjustment_id and l.adjustment_id.code == 'OD')).mapped('amount'))
            asbeza_amt = sum(lines.filtered(lambda l: l.code == 'ASBEZA' or (l.adjustment_id and l.adjustment_id.code == 'ASBEZA')).mapped('amount'))
            other_amt = sum(lines.filtered(lambda l: not l.code or l.code == 'OTHER' or (l.adjustment_id and l.adjustment_id.code == 'OTHER')).mapped('amount'))
            cs_amt = sum(lines.filtered(lambda l: l.code == 'CS' or (l.adjustment_id and l.adjustment_id.code == 'CS')).mapped('amount'))
            lu_amt = sum(lines.filtered(lambda l: l.code == 'LU' or (l.adjustment_id and l.adjustment_id.code == 'LU')).mapped('amount'))
            ciab_amt = sum(lines.filtered(lambda l: l.code == 'CIAB' or (l.adjustment_id and l.adjustment_id.code == 'CIAB')).mapped('amount'))
            cia_lines = lines.filtered(lambda l: l.code in ('CIA', 'CIA-ALL', 'CASH_INDEMNITY') or (l.adjustment_id and l.adjustment_id.code in ('CIA', 'CIA-ALL', 'CASH_INDEMNITY')) or (l.ciamount and l.ciamount > 0))
            cia_all_amt = sum(l.ciamount for l in cia_lines if l.ciamount)
            cod_amt = sum(lines.filtered(lambda l: l.code == 'COD' or (l.adjustment_id and l.adjustment_id.code == 'COD')).mapped('amount'))

            running_versions = Version.search([
                ('employee_id', '=', emp.id),
                ('state', 'in', ('draft', 'approved'))
            ])
            if running_versions:
                vals = {
                    'other_deductions': other_amt,
                }
                if hasattr(running_versions[0], 'od_deduction'):
                    vals['od_deduction'] = od_amt
                if hasattr(running_versions[0], 'asbeza_deduction'):
                    vals['asbeza_deduction'] = asbeza_amt
                if hasattr(running_versions[0], 'cost_sharing'):
                    vals['cost_sharing'] = cs_amt
                if hasattr(running_versions[0], 'labour_union_contribution'):
                    vals['labour_union_contribution'] = lu_amt
                if hasattr(running_versions[0], 'cash_indemnity_bank'):
                    vals['cash_indemnity_bank'] = ciab_amt
                if hasattr(running_versions[0], 'court_deductions'):
                    vals['court_deductions'] = cod_amt
                if cia_all_amt > 0 and hasattr(running_versions[0], 'cash_indemnity'):
                    vals['cash_indemnity'] = cia_all_amt

                running_versions.sudo().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        from_api = self.env.context.get('from_api', False)
        for vals in vals_list:
            vals['creation_date'] = fields.Datetime.now()
            vals['last_change_date'] = fields.Datetime.now()
            if not from_api and vals.get('adjustment_id'):
                parent = self.env['hr.payroll.adjustment'].browse(vals['adjustment_id'])
                if parent.is_api_synced or is_protected_adjustment(name=parent.name, code=parent.code):
                    raise ValidationError(_(
                        "Employees for OD, ASBEZA, and Cash Indemnity cannot be added or edited manually.\n"
                        "They are automatically received via API."
                    ))
        records = super().create(vals_list)
        records._sync_to_contracts()
        return records

    def write(self, vals):
        from_api = self.env.context.get('from_api', False)
        if not from_api:
            for rec in self:
                if rec.is_api_synced or is_protected_adjustment(name=rec.adjustment_id.name, code=rec.code):
                    raise ValidationError(_(
                        "Adjustment lines for OD, ASBEZA, and Cash Indemnity are synced via API and cannot be edited manually."
                    ))
        vals['last_change_date'] = fields.Datetime.now()
        res = super().write(vals)
        if any(f in vals for f in ('amount', 'ciamount', 'salary_amount', 'tax_amount', 'net_amount', 'balance', 'active', 'employee_id')):
            self._sync_to_contracts()
        return res

    def unlink(self):
        from_api = self.env.context.get('from_api', False)
        if not from_api:
            for rec in self:
                if rec.is_api_synced or is_protected_adjustment(name=rec.adjustment_id.name, code=rec.code):
                    raise ValidationError(_(
                        "Adjustment lines for OD, ASBEZA, and Cash Indemnity are synced via API and cannot be deleted manually."
                    ))
        employees = self.mapped('employee_id')
        res = super().unlink()
        self._sync_to_contracts_for_employees(employees)
        return res


class DisciplinePayrollPenaltyPayrollSync(models.Model):
    _inherit = 'discipline.payroll.penalty'

    def write(self, vals):
        res = super().write(vals)
        sync_fields = {'state', 'penalty_percentage', 'suspension_days', 'managerial_days', 'refund_amount'}
        if sync_fields.intersection(vals.keys()):
            self.env['hr.payroll.adjustment.line']._sync_from_discipline_penalties(self)
        return res


class DisciplineAppealPayrollSync(models.Model):
    _inherit = 'discipline.appeal'

    def _execute_held_payroll_refund(self):
        self.ensure_one()
        case_sudo = self.case_id.sudo()
        if not case_sudo:
            return False
        PenaltyModel = self.env['discipline.payroll.penalty'].sudo()
        all_penalties = PenaltyModel.search([('case_id', '=', case_sudo.id)])
        deduction_recs = all_penalties.filtered(lambda p: p.transaction_type == 'deduction' and p.state != 'cancelled')
        is_zero_penalty = (
            (self.decision_outcome == 'overturned')
            or (self.revised_punishment_type == 'exonerate')
            or ((self.revised_penalty_percentage or 0.0) <= 0.0 and (self.revised_fine_days or 0.0) <= 0.0)
        )

        # Pre-deduction penalties (not yet confirmed in a payslip): update or cancel instead of refunding
        unprocessed = deduction_recs.filtered(lambda p: p.state in ('pending', 'transferred'))
        if unprocessed:
            if is_zero_penalty:
                unprocessed.action_cancel()
                case_sudo.write({'deduction_status': 'cancelled'})
            else:
                if (self.revised_penalty_percentage or 0.0) > 0.0:
                    unprocessed.write({'penalty_percentage': float(self.revised_penalty_percentage)})
                elif (self.revised_fine_days or 0.0) > 0.0:
                    for pen in unprocessed:
                        field_name = 'suspension_days' if pen.penalty_type == 'suspension_without_pay' else 'managerial_days'
                        pen.write({field_name: int(round(self.revised_fine_days))})

        # Only create post-deduction refund if an actual payslip deduction occurred
        if not deduction_recs.filtered(lambda p: p.state == 'deducted'):
            return False
        return super()._execute_held_payroll_refund()
