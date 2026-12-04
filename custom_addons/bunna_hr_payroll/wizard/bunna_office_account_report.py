# -*- coding: utf-8 -*-

import io
import csv
import base64
import logging
from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

try:
    import xlsxwriter
except ImportError:
    xlsxwriter = None


class BunnaOfficeAccountReportWizard(models.TransientModel):
    _name = 'bunna.office.account.report.wizard'
    _description = 'Office Account & SOL Ledger Report Wizard'

    @api.model
    def _default_period(self):
        period = self.env['hr.payroll.period'].search([('state', '=', 'open')], limit=1)
        if not period:
            period = self.env['hr.payroll.period'].search([], order='date_from desc', limit=1)
        return period

    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Payroll Period',
        required=True,
        default=_default_period,
        help='Select the payroll period to audit.'
    )
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Operating Unit / Branch',
        help='Leave empty to include all Operating Units / Branches.'
    )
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
    ], string='Group Code', help='Leave empty to include all Finacle Groups.')

    account_scope = fields.Selection([
        ('office', 'Office / GL Accounts Only'),
        ('all', 'All Accounts (Office + Employee)'),
        ('employee', 'Employee Accounts Only'),
    ], string='Account Scope', default='office', required=True)

    banking_type = fields.Selection([
        ('all', 'All (Conventional & IFB)'),
        ('Conventional', 'Conventional Only'),
        ('IFB', 'IFB Only'),
    ], string='Banking Type', default='all', required=True)

    line_ids = fields.One2many(
        'bunna.office.account.report.line',
        'wizard_id',
        string='Report Lines'
    )

    def _get_report_data(self):
        self.ensure_one()
        where_clauses = ["j.period_id = %s"]
        params = [self.period_id.id]

        if self.operating_unit_id:
            where_clauses.append("j.operating_unit_id = %s")
            params.append(self.operating_unit_id.id)

        if self.group_code:
            where_clauses.append("j.group_code = %s")
            params.append(self.group_code)

        if self.account_scope == 'office':
            where_clauses.append("j.employee_id IS NULL")
        elif self.account_scope == 'employee':
            where_clauses.append("j.employee_id IS NOT NULL")

        if self.banking_type in ('Conventional', 'IFB'):
            where_clauses.append("COALESCE(j.banking_type_label, 'Conventional') = %s")
            params.append(self.banking_type)

        where_sql = " AND ".join(where_clauses)

        query = f"""
            SELECT
                COALESCE(j.sol_id, '') AS sol_id,
                j.operating_unit_id,
                COALESCE(MAX(j.ou_name), MAX(ou.name), 'Unassigned') AS operating_unit_name,
                COALESCE(MAX(j.banking_type_label), 'Conventional') AS banking_type,
                COALESCE(j.group_code, '') AS group_code,
                COALESCE(j.account, '') AS account,
                COALESCE(MAX(j.account_name), '') AS account_name,
                COALESCE(MAX(j.bulk_code), '') AS bulk_code,
                COALESCE(MAX(j.report_code), '0') AS report_code,
                COALESCE(MAX(j.currency), 'ETB') AS currency,
                MAX(j.date) AS posting_date,
                COALESCE(MAX(j.validation_status), '') AS validation_status,
                COALESCE(MAX(j.state), 'draft') AS state,
                STRING_AGG(DISTINCT COALESCE(sr.name::text, ''), ', ') AS salary_rule_names,
                STRING_AGG(DISTINCT COALESCE(j.particular, ''), ' | ') AS particulars,
                COUNT(j.id) AS entry_count,
                SUM(CASE WHEN j.flag = 'D' THEN COALESCE(j.amount, 0.0) ELSE 0.0 END) AS debit_amount,
                SUM(CASE WHEN j.flag = 'C' THEN COALESCE(j.amount, 0.0) ELSE 0.0 END) AS credit_amount
            FROM bunna_payroll_journal_entry j
            LEFT JOIN operating_unit ou ON ou.id = j.operating_unit_id
            LEFT JOIN hr_salary_rule sr ON sr.id = j.salary_rule_id
            WHERE {where_sql}
            GROUP BY
                COALESCE(j.sol_id, ''),
                j.operating_unit_id,
                COALESCE(j.group_code, ''),
                COALESCE(j.account, '')
            ORDER BY
                COALESCE(j.sol_id, '') ASC,
                COALESCE(j.group_code, '') ASC,
                COALESCE(j.account, '') ASC
        """
        self.env.cr.execute(query, tuple(params))
        rows = self.env.cr.dictfetchall()

        def clean_rule_names(raw):
            if not raw:
                return ''
            import json
            parts = []
            for p in str(raw).split(','):
                p = p.strip()
                if not p:
                    continue
                if p.startswith('{') and p.endswith('}'):
                    try:
                        d = json.loads(p)
                        p = d.get('en_US') or next(iter(d.values()), p)
                    except Exception:
                        pass
                if p and p not in parts:
                    parts.append(p)
            return ', '.join(parts)

        for r in rows:
            debit = float(r.get('debit_amount') or 0.0)
            credit = float(r.get('credit_amount') or 0.0)
            net = round(debit - credit, 2)
            r['debit_amount'] = round(debit, 2)
            r['credit_amount'] = round(credit, 2)
            r['net_amount'] = net
            if debit > 0 and credit > 0:
                r['dc_type'] = 'both'
            elif debit > 0:
                r['dc_type'] = 'D'
            elif credit > 0:
                r['dc_type'] = 'C'
            else:
                r['dc_type'] = 'zero'
            r['salary_rule_names'] = clean_rule_names(r.get('salary_rule_names'))
            # Clean particulars
            part_str = str(r.get('particulars') or '').strip(' |')
            r['particulars'] = part_str[:250] if len(part_str) > 250 else part_str

        return rows

    def _populate_lines(self):
        self.ensure_one()
        self.line_ids.unlink()
        rows = self._get_report_data()
        if not rows:
            raise UserError(_("No CBS journal entries found for period '%s' matching the selected filters.") % self.period_id.name)

        vals_list = []
        for r in rows:
            vals_list.append({
                'wizard_id': self.id,
                'period_id': self.period_id.id,
                'period_name': self.period_id.name,
                'sol_id': r['sol_id'],
                'operating_unit_id': r['operating_unit_id'] or False,
                'operating_unit_name': r['operating_unit_name'],
                'banking_type': r['banking_type'],
                'group_code': r['group_code'] or False,
                'account': r['account'],
                'account_name': r['account_name'],
                'bulk_code': r['bulk_code'],
                'report_code': r['report_code'],
                'currency': r['currency'],
                'posting_date': r['posting_date'],
                'validation_status': r['validation_status'],
                'state': r['state'],
                'salary_rule_names': r['salary_rule_names'],
                'particulars': r['particulars'],
                'entry_count': r['entry_count'],
                'dc_type': r['dc_type'],
                'debit_amount': r['debit_amount'],
                'credit_amount': r['credit_amount'],
                'net_amount': r['net_amount'],
            })
        self.env['bunna.office.account.report.line'].create(vals_list)

    def action_view_list(self):
        self.ensure_one()
        self._populate_lines()
        list_view = self.env.ref('bunna_hr_payroll.view_bunna_office_account_report_line_list', raise_if_not_found=False)
        search_view = self.env.ref('bunna_hr_payroll.view_bunna_office_account_report_line_search', raise_if_not_found=False)
        action = {
            'name': _('Office Account & SOL Ledger (%s)') % self.period_id.name,
            'type': 'ir.actions.act_window',
            'res_model': 'bunna.office.account.report.line',
            'view_mode': 'list',
            'views': [(list_view.id if list_view else False, 'list')],
            'domain': [('wizard_id', '=', self.id)],
            'context': self.env.context,
            'target': 'current',
        }
        if search_view:
            action['search_view_id'] = [search_view.id, 'search']
        return action

    def action_export_excel(self):
        self.ensure_one()
        rows = self._get_report_data()
        if not rows:
            raise UserError(_("No CBS journal entries found for period '%s' matching the selected filters.") % self.period_id.name)

        headers = [
            "No.", "Period", "SOL ID", "Operating Unit / Branch", "Banking",
            "Group Code", "Office Account", "Account Name", "D/C",
            "Debited Amount (ETB)", "Credited Amount (ETB)", "Net Balance (D - C)",
            "Entries", "Bulk Code", "Salary Rules", "Particulars",
            "Posting Date", "Validation", "Status", "Report Code", "Currency"
        ]

        if xlsxwriter:
            output = io.BytesIO()
            workbook = xlsxwriter.Workbook(output, {'in_memory': True})
            ws = workbook.add_worksheet('Office Account Ledger')

            title_fmt = workbook.add_format({'bold': True, 'font_size': 14, 'font_color': '#541718'})
            sub_fmt = workbook.add_format({'bold': True, 'font_size': 10, 'font_color': '#334155'})
            hdr_fmt = workbook.add_format({
                'bold': True, 'font_size': 9, 'font_color': '#FFFFFF', 'bg_color': '#1d2b32',
                'align': 'center', 'valign': 'vcenter', 'border': 1, 'text_wrap': True
            })
            cell_fmt = workbook.add_format({'font_size': 9, 'border': 1, 'border_color': '#CBD5E1'})
            num_fmt = workbook.add_format({'font_size': 9, 'align': 'right', 'num_format': '#,##0.00', 'border': 1, 'border_color': '#CBD5E1'})
            tot_lbl_fmt = workbook.add_format({'bold': True, 'font_size': 10, 'bg_color': '#F1F5F9', 'border': 1})
            tot_num_fmt = workbook.add_format({'bold': True, 'font_size': 10, 'align': 'right', 'num_format': '#,##0.00', 'bg_color': '#F1F5F9', 'border': 1})

            ws.write(0, 0, "BUNNA BANK S.C. — OFFICE ACCOUNT & SOL DEBIT/CREDIT AUDIT REPORT", title_fmt)
            ws.write(1, 0, f"Period: {self.period_id.name} ({self.period_id.date_from} to {self.period_id.date_to})", sub_fmt)

            for col_idx, h in enumerate(headers):
                ws.write(3, col_idx, h, hdr_fmt)
            ws.set_row(3, 28)

            tot_debit = 0.0
            tot_credit = 0.0
            tot_net = 0.0
            tot_cnt = 0

            row_idx = 4
            for i, r in enumerate(rows, 1):
                tot_debit += r['debit_amount']
                tot_credit += r['credit_amount']
                tot_net += r['net_amount']
                tot_cnt += r['entry_count']

                vals = [
                    i, self.period_id.name, r['sol_id'], r['operating_unit_name'], r['banking_type'],
                    r['group_code'], r['account'], r['account_name'], r['dc_type'].upper(),
                    r['debit_amount'], r['credit_amount'], r['net_amount'],
                    r['entry_count'], r['bulk_code'], r['salary_rule_names'], r['particulars'],
                    str(r['posting_date'] or ''), r['validation_status'], r['state'], r['report_code'], r['currency']
                ]
                for col_idx, v in enumerate(vals):
                    if col_idx in (9, 10, 11):
                        ws.write(row_idx, col_idx, v, num_fmt)
                    else:
                        ws.write(row_idx, col_idx, v, cell_fmt)
                row_idx += 1

            ws.write(row_idx, 0, "GRAND TOTAL", tot_lbl_fmt)
            for c in range(1, len(headers)):
                if c == 9:
                    ws.write(row_idx, c, round(tot_debit, 2), tot_num_fmt)
                elif c == 10:
                    ws.write(row_idx, c, round(tot_credit, 2), tot_num_fmt)
                elif c == 11:
                    ws.write(row_idx, c, round(tot_net, 2), tot_num_fmt)
                elif c == 12:
                    ws.write(row_idx, c, tot_cnt, tot_lbl_fmt)
                else:
                    ws.write(row_idx, c, "", tot_lbl_fmt)

            ws.freeze_panes(4, 0)
            ws.set_column(0, 0, 5)
            ws.set_column(1, 5, 16)
            ws.set_column(6, 7, 24)
            ws.set_column(9, 11, 18)
            ws.set_column(13, 15, 28)

            workbook.close()
            file_bytes = output.getvalue()
            ext = "xlsx"
        else:
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow(headers)
            for i, r in enumerate(rows, 1):
                writer.writerow([
                    i, self.period_id.name, r['sol_id'], r['operating_unit_name'], r['banking_type'],
                    r['group_code'], r['account'], r['account_name'], r['dc_type'].upper(),
                    r['debit_amount'], r['credit_amount'], r['net_amount'],
                    r['entry_count'], r['bulk_code'], r['salary_rule_names'], r['particulars'],
                    str(r['posting_date'] or ''), r['validation_status'], r['state'], r['report_code'], r['currency']
                ])
            file_bytes = output.getvalue().encode('utf-8-sig')
            ext = "csv"

        filename = f"Bunna_Office_Account_Ledger_{self.period_id.name.replace(' ', '_')}.{ext}"
        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(file_bytes),
            'res_model': self._name,
            'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }


class BunnaOfficeAccountReportLine(models.TransientModel):
    _name = 'bunna.office.account.report.line'
    _description = 'Office Account & SOL Ledger Report Line'
    _order = 'sol_id asc, group_code asc, account asc'

    wizard_id = fields.Many2one('bunna.office.account.report.wizard', string='Wizard', ondelete='cascade', index=True)
    period_id = fields.Many2one('hr.payroll.period', string='Payroll Period', readonly=True)
    period_name = fields.Char(string='Period', readonly=True)

    sol_id = fields.Char(string='SOL ID', readonly=True, index=True)
    operating_unit_id = fields.Many2one('operating.unit', string='Operating Unit', readonly=True)
    operating_unit_name = fields.Char(string='Operating Unit / Branch', readonly=True)
    banking_type = fields.Char(string='Banking Type', readonly=True)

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
    ], string='Group Code', readonly=True)

    account = fields.Char(string='Office Account', readonly=True, index=True)
    account_name = fields.Char(string='Account Name', readonly=True)
    bulk_code = fields.Char(string='Bulk Code', readonly=True)
    report_code = fields.Char(string='Report Code', readonly=True)
    currency = fields.Char(string='Currency', readonly=True)
    posting_date = fields.Date(string='Posting Date', readonly=True)
    validation_status = fields.Char(string='Validation', readonly=True)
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
    ], string='Status', readonly=True)

    salary_rule_names = fields.Char(string='Salary Rules', readonly=True)
    particulars = fields.Char(string='Particulars / Narrative', readonly=True)
    entry_count = fields.Integer(string='Entries', readonly=True)

    dc_type = fields.Selection([
        ('D', 'Debited'),
        ('C', 'Credited'),
        ('both', 'Debit & Credit'),
        ('zero', 'Zero'),
    ], string='D / C', readonly=True)

    debit_amount = fields.Float(string='Debited Amount', digits=(18, 2), readonly=True)
    credit_amount = fields.Float(string='Credited Amount', digits=(18, 2), readonly=True)
    net_amount = fields.Float(string='Net (D - C)', digits=(18, 2), readonly=True)

    def action_open_journal_entries(self):
        """Drill down to underlying CBS journal entries for this office account, SOL, and period."""
        self.ensure_one()
        domain = [('period_id', '=', self.period_id.id)]
        if self.account:
            domain.append(('account', '=', self.account))
        if self.sol_id:
            domain.append(('sol_id', '=', self.sol_id))
        if self.group_code:
            domain.append(('group_code', '=', self.group_code))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Journal Entries - %s (SOL %s)') % (self.account, self.sol_id),
            'res_model': 'bunna.payroll.journal.entry',
            'view_mode': 'list,form',
            'domain': domain,
            'target': 'current',
        }
