import base64
import csv
import io
import logging
import re

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = ('EMPLOYEE_ID', 'FORACID', 'SANCT_LIM')


class ReslCbsImportWizard(models.TransientModel):
    _name = 'resl.cbs.import.wizard'
    _description = 'Import Core Banking Loans (EMPLOYEE_ID, FORACID, SANCT_LIM)'

    file = fields.Binary(string='Excel / CSV File', required=True, attachment=False)
    filename = fields.Char(string='File Name')
    result = fields.Html(string='Result', readonly=True, sanitize=False)
    done = fields.Boolean(default=False)

    # ── reading the file ────────────────────────────────────────────────────
    @staticmethod
    def _clean(value):
        """Cell -> stripped text. Numbers typed in Excel come back as floats
        (e.g. 1.0 or 1.0000000000123E12): turn them into plain digits."""
        if value is None:
            return ''
        if isinstance(value, float):
            if value == int(value):
                return str(int(value))
            return repr(value)
        return str(value).strip()

    @staticmethod
    def _amount(value):
        if value is None or value == '':
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        txt = re.sub(r'[^0-9.\-]', '', str(value).replace(',', ''))
        return float(txt) if txt not in ('', '-', '.') else 0.0

    def _load_matrix(self):
        """File content -> list of rows (lists of raw cell values)."""
        raw = base64.b64decode(self.file or b'')
        name = (self.filename or '').lower()
        if name.endswith('.csv'):
            text = raw.decode('utf-8-sig', errors='replace')
            return list(csv.reader(io.StringIO(text)))
        try:
            import openpyxl
        except ImportError:
            raise UserError(_("The Excel reader (openpyxl) is not installed on the server."))
        try:
            wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
        except Exception:
            raise UserError(_("The file could not be read. Please upload an .xlsx or .csv file."))
        return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]

    @staticmethod
    def _cell(row, idx, col):
        i = idx[col]
        return row[i] if i < len(row) else None

    def _read_rows(self):
        """-> list of dicts keyed by the (upper-cased) header names."""
        self.ensure_one()
        matrix = self._load_matrix()
        if not matrix:
            raise UserError(_("The file is empty."))
        header = [self._clean(c).upper() for c in matrix[0]]
        missing = [c for c in REQUIRED_COLUMNS if c not in header]
        if missing:
            raise UserError(_("Missing column(s) in the first row: %s") % ', '.join(missing))
        idx = {c: header.index(c) for c in REQUIRED_COLUMNS}
        rows = []
        for line_no, row in enumerate(matrix[1:], start=2):
            if not row or all(self._clean(c) == '' for c in row):
                continue
            rows.append({
                'line': line_no,
                'employee': self._clean(self._cell(row, idx, 'EMPLOYEE_ID')),
                'account': self._clean(self._cell(row, idx, 'FORACID')),
                'amount': self._cell(row, idx, 'SANCT_LIM'),
            })
        return rows

    # ── employee lookup ─────────────────────────────────────────────────────
    def _find_employee(self, ident):
        employee_model = self.env['hr.employee'].sudo().with_context(active_test=False)
        field = 'employee_identification'
        if field not in employee_model._fields:
            raise UserError(_("The employee field '%s' does not exist on hr.employee.") % field)
        emp = employee_model.search([(field, '=', ident)])
        if not emp and ident.isdigit():
            # Excel may drop / add leading zeros
            emp = employee_model.search([(field, '=', ident.lstrip('0'))])
        return emp

    # ── import ──────────────────────────────────────────────────────────────
    def _resolve_row(self, row):
        """-> (employee, amount, error message) for one file row."""
        ident = row['employee']
        if not ident:
            return None, 0.0, _("EMPLOYEE_ID is empty")
        try:
            amount = self._amount(row['amount'])
        except ValueError:
            return None, 0.0, _("SANCT_LIM is not a number")
        emp = self._find_employee(ident)
        if not emp:
            return None, amount, _("No employee with this identification")
        if len(emp) > 1:
            return None, amount, _("More than one employee has this identification")
        return emp, amount, None

    def _upsert_loan(self, loan_model, sequence_model, emp, account, amount):
        """-> (is_new, loan). Same borrower + same account = the same migrated
        loan: update it, otherwise create it."""
        vals = {
            'bank_account_number': account,
            'requested_amount': amount,
            'approved_amount': amount,
            'status': 'approved',
            'core_banking_status': 'disbursed',
            'custom_saved': True,
        }
        existing = loan_model.search([
            ('employee_id', '=', emp.id),
            ('bank_account_number', '=', account),
            ('name', '=like', 'CBS\\_%'),
        ], limit=1)
        if existing:
            existing.write(vals)
            return False, existing
        seq = sequence_model.next_by_code('resl.loan.cbs')
        if not seq:
            raise UserError(_("The CBS loan sequence (resl.loan.cbs) is missing."))
        loan = loan_model.create(dict(
            vals, employee_id=emp.id, name=seq,
            disbursement_date=fields.Date.context_today(self)))
        return True, loan

    def action_import(self):
        self.ensure_one()
        loan_model = self.env['resl.loan'].sudo().with_context(
            resl_cbs_import=True, tracking_disable=True, mail_create_nolog=True,
            mail_notrack=True, active_test=False)
        sequence_model = self.env['ir.sequence'].sudo()
        created, updated, errors = [], [], []
        for row in self._read_rows():
            line, ident = row['line'], row['employee']
            emp, amount, error = self._resolve_row(row)
            if error:
                errors.append((line, ident, error))
                continue
            try:
                with self.env.cr.savepoint():
                    is_new, loan = self._upsert_loan(
                        loan_model, sequence_model, emp, row['account'], amount)
            except Exception as e:  # report the row, keep going
                _logger.exception("CBS import: row %s failed", line)
                msg = e.args[0] if e.args else str(e)
                errors.append((line, ident, msg))
            else:
                (created if is_new else updated).append((line, ident, loan.name))

        self.write({'result': self._render(created, updated, errors), 'done': True})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    @staticmethod
    def _render(created, updated, errors):
        from markupsafe import escape
        out = ['<p><b>%s</b>: %d &nbsp; <b>%s</b>: %d &nbsp; <b>%s</b>: %d</p>' % (
            escape(_("Created")), len(created), escape(_("Updated")), len(updated),
            escape(_("Errors")), len(errors))]
        if errors:
            out.append('<ul>')
            for line, ident, msg in errors:
                out.append('<li>%s %s (%s): %s</li>' % (
                    escape(_("Row")), line, escape(ident), escape(msg)))
            out.append('</ul>')
        return ''.join(out)
