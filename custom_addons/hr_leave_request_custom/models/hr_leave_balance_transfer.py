# -*- coding: utf-8 -*-
import base64
import csv
import io
import logging
import threading
from datetime import datetime, time

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

BATCH_CHUNK_SIZE = 200
BACKGROUND_THRESHOLD = 500


class HrLeaveBalanceTransfer(models.Model):
    _name = 'hr.leave.balance.transfer'
    _description = 'Leave Balance Transfer'
    _order = 'id desc'

    name = fields.Char(
        string='Transfer Reference',
        required=True,
        default=lambda self: _('Leave Balance Transfer - %s') % fields.Date.today(),
    )
    transfer_date = fields.Date(
        string='Transfer Date',
        default=fields.Date.today,
        required=True,
    )
    state = fields.Selection([
        ('draft', 'Draft'),
        ('loaded', 'File Loaded'),
        ('processing', 'Processing'),
        ('done', 'Processed'),
    ], string='Status', default='draft', readonly=True)

    import_file = fields.Binary(string='Upload Excel / CSV File', attachment=False)
    import_filename = fields.Char(string='Filename')

    allocation_leave_type_id = fields.Many2one(
        'hr.leave.type',
        string='Opening Balance Leave Type',
        required=True,
        default=lambda self: self._default_allocation_leave_type(),
        help="Leave type used when creating the Opening Balance Load allocation.",
    )
    scheduled_leave_type_id = fields.Many2one(
        'hr.leave.type',
        string='Scheduled Leave Type',
        required=True,
        default=lambda self: self._default_scheduled_leave_type(),
        help="Leave type used when recording the transferred Scheduled Leave balance.",
    )

    line_ids = fields.One2many(
        'hr.leave.balance.transfer.line',
        'transfer_id',
        string='Employee Balance Lines',
    )

    total_count = fields.Integer(string='Total Lines', compute='_compute_counts')
    done_count = fields.Integer(string='Updated', compute='_compute_counts')
    warning_count = fields.Integer(string='Warnings (Skipped)', compute='_compute_counts')
    error_count = fields.Integer(string='Errors', compute='_compute_counts')

    @api.model
    def _default_allocation_leave_type(self):
        leave_type = self.env['hr.leave.type'].sudo().search([
            '|',
            ('name', '=ilike', 'Compensatory Days'),
            ('name', '=ilike', 'Opening Balance%'),
        ], limit=1)
        if not leave_type:
            leave_type = self.env['hr.leave.type'].sudo().search([
                ('requires_allocation', '=', 'yes'),
            ], limit=1)
        return leave_type.id if leave_type else False

    @api.model
    def _default_scheduled_leave_type(self):
        leave_type = self.env['hr.leave.type'].sudo().search([
            '|',
            ('is_scheduled_leave', '=', True),
            ('name', '=ilike', 'Schedule%Leave%'),
        ], limit=1)
        return leave_type.id if leave_type else False

    @api.depends('line_ids.status')
    def _compute_counts(self):
        for rec in self:
            lines = rec.line_ids
            rec.total_count = len(lines)
            rec.done_count = len(lines.filtered(lambda l: l.status == 'done'))
            rec.warning_count = len(lines.filtered(lambda l: l.status == 'warning'))
            rec.error_count = len(lines.filtered(lambda l: l.status == 'error'))

    @staticmethod
    def _clean_code(code):
        if code is None:
            return ''
        clean = str(code).strip()
        if clean.endswith('.0') and clean[:-2].isdigit():
            clean = clean[:-2]
        return clean

    def _build_employee_lookup(self):
        """Pre-fetch all employees in a single query for O(1) in-memory matching."""
        rows = self.env['hr.employee'].sudo().search_read(
            [], ['id', 'identification_id', 'barcode', 'name']
        )
        by_ident = {}
        by_barcode = {}
        by_name = {}
        for r in rows:
            eid = r['id']
            if r.get('identification_id'):
                by_ident.setdefault(self._clean_code(r['identification_id']), eid)
            if r.get('barcode'):
                by_barcode.setdefault(self._clean_code(r['barcode']), eid)
            if r.get('name'):
                by_name.setdefault(r['name'].strip().lower(), eid)
        return by_ident, by_barcode, by_name

    def _find_employee_by_code(self, code, lookup=None):
        """Match employee by identification_id first, then barcode or name."""
        clean_code = self._clean_code(code)
        if not clean_code:
            return self.env['hr.employee']
        if lookup is not None:
            by_ident, by_barcode, by_name = lookup
            emp_id = (
                by_ident.get(clean_code)
                or by_barcode.get(clean_code)
                or by_name.get(clean_code.lower())
            )
            return self.env['hr.employee'].sudo().browse(emp_id) if emp_id else self.env['hr.employee']

        Emp = self.env['hr.employee'].sudo()
        emp = Emp.search([('identification_id', '=', clean_code)], limit=1)
        if not emp:
            emp = Emp.search([('barcode', '=', clean_code)], limit=1)
        if not emp:
            emp = Emp.search([('name', '=ilike', clean_code)], limit=1)
        return emp

    @staticmethod
    def _normalize_header(h):
        return str(h or '').strip().lower().replace(' ', '_').replace('-', '_')

    @staticmethod
    def _to_float(val):
        if val is None or val == '':
            return 0.0
        try:
            return float(val)
        except (ValueError, TypeError):
            return 0.0

    def action_download_template(self):
        """Generate and download a sample .xlsx template for Leave Balance Transfer."""
        try:
            import openpyxl
        except ImportError:
            raise UserError(_("Python library 'openpyxl' is required to generate Excel templates."))

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Leave Balance Transfer"
        ws.append(['employe_id', 'accrued_balance', 'scheduled_balance'])
        ws.append(['3789', 20, 23])

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)

        attachment = self.env['ir.attachment'].sudo().create({
            'name': 'leave_balance_transfer_template.xlsx',
            'type': 'binary',
            'datas': base64.b64encode(buf.read()),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }

    def _parse_rows_from_file(self):
        """Parse rows from uploaded .xlsx, .xls, or .csv file."""
        self.ensure_one()
        if not self.import_file:
            raise UserError(_("Please upload an Excel (.xlsx / .xls) or CSV (.csv) file first."))

        raw_bytes = base64.b64decode(self.import_file)
        fname = (self.import_filename or '').lower()

        rows = []
        if fname.endswith('.csv'):
            text = raw_bytes.decode('utf-8-sig', errors='replace')
            reader = csv.reader(io.StringIO(text))
            rows = list(reader)
        elif fname.endswith('.xls') and not fname.endswith('.xlsx'):
            try:
                import xlrd
                wb = xlrd.open_workbook(file_contents=raw_bytes)
                sheet = wb.sheet_by_index(0)
                for r_idx in range(sheet.nrows):
                    rows.append([sheet.cell_value(r_idx, c_idx) for c_idx in range(sheet.ncols)])
            except Exception as e:
                raise UserError(_("Failed to read .xls file: %s") % e)
        else:
            try:
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True, read_only=True)
                ws = wb.active
                for row in ws.iter_rows(values_only=True):
                    rows.append(list(row))
                wb.close()
            except Exception as e:
                raise UserError(_("Failed to read Excel file: %s") % e)

        if not rows or len(rows) < 2:
            raise UserError(_("The uploaded file is empty or contains no data rows."))

        headers = [self._normalize_header(h) for h in rows[0]]
        emp_col = None
        acc_col = None
        sched_col = None

        emp_aliases = {'employe_id', 'employee_id', 'emp_id', 'identification_id', 'id', 'badge_id', 'employee'}
        acc_aliases = {'accrued_balance', 'accrued', 'accured_balance', 'accured', 'opening_balance', 'allocation'}
        sched_aliases = {'scheduled_balance', 'scheduled', 'sculed_leave_balance', 'scheduled_leave_balance', 'scheduled_leave'}

        for idx, h in enumerate(headers):
            if emp_col is None and h in emp_aliases:
                emp_col = idx
            elif acc_col is None and h in acc_aliases:
                acc_col = idx
            elif sched_col is None and h in sched_aliases:
                sched_col = idx

        if emp_col is None:
            emp_col = 0
        if acc_col is None and len(headers) >= 2:
            acc_col = 1
        if sched_col is None and len(headers) >= 3:
            sched_col = 2

        parsed = []
        for row in rows[1:]:
            if not row or all(v is None or str(v).strip() == '' for v in row):
                continue
            emp_val = row[emp_col] if emp_col < len(row) else ''
            acc_val = row[acc_col] if (acc_col is not None and acc_col < len(row)) else 0.0
            sched_val = row[sched_col] if (sched_col is not None and sched_col < len(row)) else 0.0

            emp_code = self._clean_code(emp_val)
            parsed.append({
                'employee_code': emp_code,
                'accrued_balance': max(0.0, self._to_float(acc_val)),
                'scheduled_balance': max(0.0, self._to_float(sched_val)),
            })
        return parsed

    def action_load_file(self):
        """Load rows from the uploaded Excel/CSV file into transfer lines in bulk."""
        self.ensure_one()
        parsed_rows = self._parse_rows_from_file()
        self.line_ids.unlink()

        lookup = self._build_employee_lookup()
        line_vals = []
        for item in parsed_rows:
            emp = self._find_employee_by_code(item['employee_code'], lookup=lookup)
            line_vals.append({
                'transfer_id': self.id,
                'employee_code': item['employee_code'],
                'employee_id': emp.id if emp else False,
                'accrued_balance': item['accrued_balance'],
                'scheduled_balance': item['scheduled_balance'],
                'status': 'pending' if emp else 'error',
                'message': '' if emp else _("Employee not found for ID '%s'") % item['employee_code'],
            })

        Line = self.env['hr.leave.balance.transfer.line'].with_context(
            tracking_disable=True, mail_create_nosubscribe=True, mail_create_nolog=True
        )
        for i in range(0, len(line_vals), 500):
            Line.create(line_vals[i:i + 500])

        self.state = 'loaded'
        return True

    def action_refresh_status(self):
        """Reload view to show live progress of a background transfer."""
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def _process_single_line(self, line, existing_ob_map, opening_balance_name, policy_opening_date, alloc_type, sched_type):
        """Fallback per-line savepoint processor when a bulk chunk encounters an error."""
        Allocation = self.env['hr.leave.allocation'].sudo().with_context(
            tracking_disable=True, mail_create_nosubscribe=True, mail_create_nolog=True, mail_notrack=True
        )
        Leave = self.env['hr.leave'].sudo().with_context(
            skip_leave_overlap_check=True,
            leave_skip_date_check=True,
            leave_skip_state_check=True,
            tracking_disable=True,
            mail_create_nosubscribe=True,
            mail_create_nolog=True,
            mail_notrack=True,
        )
        emp = line.employee_id
        try:
            with self.env.cr.savepoint():
                created_alloc = False
                if line.accrued_balance > 0:
                    created_alloc = Allocation.create({
                        'name': opening_balance_name,
                        'employee_id': emp.id,
                        'holiday_status_id': alloc_type.id,
                        'allocation_type': 'regular',
                        'number_of_days': line.accrued_balance,
                        'date_from': policy_opening_date,
                    })
                    try:
                        created_alloc.action_validate()
                    except Exception:
                        created_alloc.write({'state': 'validate'})

                created_leave = False
                if line.scheduled_balance > 0:
                    dt_from = datetime.combine(policy_opening_date, time(8, 0, 0))
                    dt_to = datetime.combine(policy_opening_date, time(17, 0, 0))
                    created_leave = Leave.create({
                        'employee_id': emp.id,
                        'holiday_status_id': sched_type.id,
                        'leave_start_date': policy_opening_date,
                        'leave_end_date': policy_opening_date,
                        'request_date_from': policy_opening_date,
                        'request_date_to': policy_opening_date,
                        'date_from': dt_from,
                        'date_to': dt_to,
                        'number_of_days': line.scheduled_balance,
                        'computed_leave': line.scheduled_balance,
                        'custom_saved': True,
                        'is_transferred_scheduled': True,
                        'leave_request_status': 'approved',
                        'state': 'validate',
                        'private_name': _("Transferred Scheduled Balance (%.2f days)") % line.scheduled_balance,
                    })
                    if created_leave.state != 'validate':
                        created_leave.write({'state': 'validate'})

                existing_ob_map[emp.id] = line.accrued_balance
                line.write({
                    'status': 'done',
                    'allocation_id': created_alloc.id if created_alloc else False,
                    'leave_id': created_leave.id if created_leave else False,
                    'message': _(
                        "Updated: Opening Balance Load = %.2f days | Scheduled Balance = %.2f days."
                    ) % (line.accrued_balance, line.scheduled_balance),
                })
                return 'done'
        except Exception as e:
            _logger.exception("Error transferring leave balance for employee %s", emp.name)
            line.write({'status': 'error', 'message': _("Error: %s") % str(e)})
            return 'error'

    def _run_transfer_batch(self, commit_chunks=False):
        """Execute transfer in bulk chunks of BATCH_CHUNK_SIZE for high throughput."""
        self.ensure_one()
        config = self.env['hr.leave']._get_accrual_config()
        opening_balance_name = config.get('opening_balance_name') or 'Opening Balance Load'
        policy_opening_date = config.get('policy_opening_date') or fields.Date.today()

        alloc_type = self.allocation_leave_type_id
        sched_type = self.scheduled_leave_type_id

        Allocation = self.env['hr.leave.allocation'].sudo().with_context(
            tracking_disable=True, mail_create_nosubscribe=True, mail_create_nolog=True, mail_notrack=True
        )
        Leave = self.env['hr.leave'].sudo().with_context(
            skip_leave_overlap_check=True,
            leave_skip_date_check=True,
            leave_skip_state_check=True,
            tracking_disable=True,
            mail_create_nosubscribe=True,
            mail_create_nolog=True,
            mail_notrack=True,
        )

        # Pre-fetch existing Opening Balance Load allocations in 1 single query
        existing_ob_allocs = Allocation.search_read([
            ('state', '=', 'validate'),
            '|', '|', '|',
            ('name', '=ilike', opening_balance_name),
            ('name', 'ilike', opening_balance_name),
            ('holiday_status_id.name', '=ilike', opening_balance_name),
            ('holiday_status_id.name', 'ilike', opening_balance_name),
        ], ['employee_id', 'number_of_days'])

        existing_ob_map = {}
        for a in existing_ob_allocs:
            emp_pair = a.get('employee_id')
            if emp_pair:
                eid = emp_pair[0]
                existing_ob_map[eid] = existing_ob_map.get(eid, 0.0) + (a.get('number_of_days') or 0.0)

        # Pre-fetch employee lookup once if any lines lack employee_id
        pending_lines = self.line_ids.filtered(lambda l: l.status != 'done')
        lookup = self._build_employee_lookup() if any(not l.employee_id for l in pending_lines) else None

        updated = 0
        warned = 0
        errored = 0

        dt_from = datetime.combine(policy_opening_date, time(8, 0, 0))
        dt_to = datetime.combine(policy_opening_date, time(17, 0, 0))

        # Process in chunks
        for idx in range(0, len(pending_lines), BATCH_CHUNK_SIZE):
            chunk = pending_lines[idx:idx + BATCH_CHUNK_SIZE]
            eligible_lines = []

            for line in chunk:
                emp = line.employee_id
                if not emp and line.employee_code:
                    emp = self._find_employee_by_code(line.employee_code, lookup=lookup)
                    if emp:
                        line.employee_id = emp.id

                if not emp:
                    line.write({
                        'status': 'error',
                        'message': _("Employee not found for ID '%s'.") % (line.employee_code or ''),
                    })
                    errored += 1
                    continue

                if emp.id in existing_ob_map:
                    line.write({
                        'status': 'warning',
                        'message': _(
                            "Warning: Employee already has an '%s' allocation (%.2f days). Skipped."
                        ) % (opening_balance_name, existing_ob_map[emp.id]),
                    })
                    warned += 1
                    continue

                eligible_lines.append(line)

            if eligible_lines:
                try:
                    with self.env.cr.savepoint():
                        # 1. Bulk create allocations
                        alloc_lines = [l for l in eligible_lines if l.accrued_balance > 0]
                        alloc_by_line_id = {}
                        if alloc_lines:
                            alloc_vals_list = [{
                                'name': opening_balance_name,
                                'employee_id': l.employee_id.id,
                                'holiday_status_id': alloc_type.id,
                                'allocation_type': 'regular',
                                'number_of_days': l.accrued_balance,
                                'date_from': policy_opening_date,
                            } for l in alloc_lines]
                            created_allocs = Allocation.create(alloc_vals_list)
                            try:
                                created_allocs.action_validate()
                            except Exception:
                                non_val = created_allocs.filtered(lambda a: a.state != 'validate')
                                if non_val:
                                    non_val.write({'state': 'validate'})
                            for l, a in zip(alloc_lines, created_allocs):
                                alloc_by_line_id[l.id] = a.id

                        # 2. Bulk create transferred scheduled leaves
                        sched_lines = [l for l in eligible_lines if l.scheduled_balance > 0]
                        leave_by_line_id = {}
                        if sched_lines:
                            leave_vals_list = [{
                                'employee_id': l.employee_id.id,
                                'holiday_status_id': sched_type.id,
                                'leave_start_date': policy_opening_date,
                                'leave_end_date': policy_opening_date,
                                'request_date_from': policy_opening_date,
                                'request_date_to': policy_opening_date,
                                'date_from': dt_from,
                                'date_to': dt_to,
                                'number_of_days': l.scheduled_balance,
                                'computed_leave': l.scheduled_balance,
                                'custom_saved': True,
                                'is_transferred_scheduled': True,
                                'leave_request_status': 'approved',
                                'state': 'validate',
                                'private_name': _("Transferred Scheduled Balance (%.2f days)") % l.scheduled_balance,
                            } for l in sched_lines]
                            created_leaves = Leave.create(leave_vals_list)
                            non_val_l = created_leaves.filtered(lambda lv: lv.state != 'validate')
                            if non_val_l:
                                non_val_l.write({'state': 'validate'})
                            for l, lv in zip(sched_lines, created_leaves):
                                leave_by_line_id[l.id] = lv.id

                        # 3. Update chunk lines
                        for l in eligible_lines:
                            existing_ob_map[l.employee_id.id] = l.accrued_balance
                            l.write({
                                'status': 'done',
                                'allocation_id': alloc_by_line_id.get(l.id, False),
                                'leave_id': leave_by_line_id.get(l.id, False),
                                'message': _(
                                    "Updated: Opening Balance Load = %.2f days | Scheduled Balance = %.2f days."
                                ) % (l.accrued_balance, l.scheduled_balance),
                            })
                            updated += 1
                except Exception as chunk_err:
                    _logger.warning("Bulk chunk failed (%s), falling back to per-line savepoints.", chunk_err)
                    for l in eligible_lines:
                        res_status = self._process_single_line(
                            l, existing_ob_map, opening_balance_name, policy_opening_date, alloc_type, sched_type
                        )
                        if res_status == 'done':
                            updated += 1
                        else:
                            errored += 1

            if commit_chunks:
                self.env.cr.commit()

        self.state = 'done'
        if commit_chunks:
            self.env.cr.commit()
        return updated, warned, errored

    def _background_transfer_worker(self, db_name, transfer_id, uid, context, partner_id):
        """Background thread worker for large (500+ rows) balance transfers."""
        from odoo.modules.registry import Registry
        try:
            registry = Registry(db_name)
            with registry.cursor() as new_cr:
                new_env = api.Environment(new_cr, uid, context or {})
                transfer = new_env['hr.leave.balance.transfer'].browse(transfer_id)
                if transfer.exists():
                    updated, warned, errored = transfer._run_transfer_batch(commit_chunks=True)
                    if partner_id:
                        partner = new_env['res.partner'].browse(partner_id)
                        new_env['bus.bus']._sendone(
                            partner,
                            'simple_notification',
                            {
                                'title': _('Leave Balance Transfer Complete'),
                                'message': _(
                                    '%s employee(s) updated, %s warning(s) skipped, %s error(s).'
                                ) % (updated, warned, errored),
                                'sticky': True,
                                'warning': bool(warned or errored),
                            },
                        )
                        new_cr.commit()
        except Exception:
            _logger.exception("Background leave balance transfer failed for batch %s", transfer_id)

    def action_transfer_balances(self):
        """
        Process all pending/warning/error lines:
        - Up to 500 pending lines: runs synchronously in fast bulk chunks of 200.
        - Over 500 pending lines (e.g. 4,000 employees): runs in a background worker
          committing chunks of 200 so the browser never times out.
        """
        self.ensure_one()
        if not self.line_ids:
            if self.import_file:
                self.action_load_file()
            else:
                raise UserError(_("Please load a file or add employee lines before transferring."))

        if not self.allocation_leave_type_id:
            raise UserError(_("Please configure an Opening Balance Leave Type."))
        if not self.scheduled_leave_type_id:
            raise UserError(_("Please configure a Scheduled Leave Type."))

        pending_count = len(self.line_ids.filtered(lambda l: l.status != 'done'))
        if pending_count > BACKGROUND_THRESHOLD:
            self.state = 'processing'
            self.env.cr.commit()
            partner_id = self.env.user.partner_id.id if self.env.user.partner_id else False
            t = threading.Thread(
                target=self._background_transfer_worker,
                args=(self.env.cr.dbname, self.id, self.env.uid, dict(self.env.context), partner_id),
                daemon=True,
            )
            t.start()
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Transfer Started in Background'),
                    'message': _(
                        'Processing %s employees in bulk chunks. Click "Refresh Status" in ~20–30 seconds to view progress.'
                    ) % pending_count,
                    'type': 'info',
                    'sticky': True,
                },
            }

        updated, warned, errored = self._run_transfer_batch(commit_chunks=False)
        notif_type = 'warning' if (warned or errored) else 'success'
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Leave Balance Transfer Complete'),
                'message': _(
                    '%s employee(s) updated, %s warning(s) skipped, %s error(s).'
                ) % (updated, warned, errored),
                'type': notif_type,
                'sticky': bool(warned or errored),
            },
        }

    def _run_reverse_batch(self, commit_chunks=False):
        """Reverse all allocations and transferred scheduled leaves created by this batch."""
        self.ensure_one()
        done_lines = self.line_ids.filtered(
            lambda l: l.status == 'done' or l.allocation_id or l.leave_id
        )
        reversed_count = 0
        error_count = 0

        for idx in range(0, len(done_lines), BATCH_CHUNK_SIZE):
            chunk = done_lines[idx:idx + BATCH_CHUNK_SIZE]
            try:
                with self.env.cr.savepoint():
                    allocs = chunk.mapped('allocation_id').exists().sudo()
                    if allocs:
                        alloc_vals = {'state': 'refuse'}
                        if 'active' in allocs._fields:
                            alloc_vals['active'] = False
                        allocs.with_context(tracking_disable=True, mail_notrack=True).write(alloc_vals)

                    leaves = chunk.mapped('leave_id').exists().sudo()
                    if leaves:
                        leave_ctx = {
                            'discard_mode': True,
                            'skip_leave_overlap_check': True,
                            'leave_skip_date_check': True,
                            'leave_skip_state_check': True,
                            'tracking_disable': True,
                            'mail_notrack': True,
                        }
                        try:
                            leaves.with_context(**leave_ctx)._remove_resource_leave()
                        except Exception:
                            pass
                        leave_vals = {
                            'state': 'refuse',
                            'leave_request_status': 'refused',
                            'custom_saved': False,
                        }
                        if 'active' in leaves._fields:
                            leave_vals['active'] = False
                        leaves.with_context(**leave_ctx).write(leave_vals)

                    chunk.write({
                        'status': 'pending',
                        'allocation_id': False,
                        'leave_id': False,
                        'message': _('Reversed'),
                    })
                    reversed_count += len(chunk)
            except Exception as e:
                _logger.warning("Bulk reverse chunk failed (%s), falling back to per-line.", e)
                for line in chunk:
                    try:
                        with self.env.cr.savepoint():
                            if line.allocation_id and line.allocation_id.exists():
                                alloc_rec = line.allocation_id.sudo()
                                alloc_vals = {'state': 'refuse'}
                                if 'active' in alloc_rec._fields:
                                    alloc_vals['active'] = False
                                alloc_rec.with_context(tracking_disable=True, mail_notrack=True).write(alloc_vals)
                            if line.leave_id and line.leave_id.exists():
                                leave_ctx = {
                                    'discard_mode': True,
                                    'skip_leave_overlap_check': True,
                                    'leave_skip_date_check': True,
                                    'leave_skip_state_check': True,
                                    'tracking_disable': True,
                                    'mail_notrack': True,
                                }
                                leave_rec = line.leave_id.sudo()
                                try:
                                    leave_rec.with_context(**leave_ctx)._remove_resource_leave()
                                except Exception:
                                    pass
                                leave_vals = {
                                    'state': 'refuse',
                                    'leave_request_status': 'refused',
                                    'custom_saved': False,
                                }
                                if 'active' in leave_rec._fields:
                                    leave_vals['active'] = False
                                leave_rec.with_context(**leave_ctx).write(leave_vals)
                            line.write({
                                'status': 'pending',
                                'allocation_id': False,
                                'leave_id': False,
                                'message': _('Reversed'),
                            })
                            reversed_count += 1
                    except Exception as line_err:
                        line.write({'status': 'error', 'message': _("Reverse error: %s") % str(line_err)})
                        error_count += 1

            if commit_chunks:
                self.env.cr.commit()

        self.state = 'loaded' if self.line_ids else 'draft'
        if commit_chunks:
            self.env.cr.commit()
        return reversed_count, error_count

    def _background_reverse_worker(self, db_name, transfer_id, uid, context, partner_id):
        """Background thread worker for reversing large (500+ rows) batches."""
        from odoo.modules.registry import Registry
        try:
            registry = Registry(db_name)
            with registry.cursor() as new_cr:
                new_env = api.Environment(new_cr, uid, context or {})
                transfer = new_env['hr.leave.balance.transfer'].browse(transfer_id)
                if transfer.exists():
                    reversed_count, error_count = transfer._run_reverse_batch(commit_chunks=True)
                    if partner_id:
                        partner = new_env['res.partner'].browse(partner_id)
                        new_env['bus.bus']._sendone(
                            partner,
                            'simple_notification',
                            {
                                'title': _('Leave Balance Reverse Complete'),
                                'message': _(
                                    '%s employee(s) reversed, %s error(s).'
                                ) % (reversed_count, error_count),
                                'sticky': True,
                                'warning': bool(error_count),
                            },
                        )
                        new_cr.commit()
        except Exception:
            _logger.exception("Background leave balance reverse failed for batch %s", transfer_id)

    def action_reverse_transfer(self):
        """Reverse all transferred allocations & scheduled leaves created by this batch."""
        self.ensure_one()
        done_lines = self.line_ids.filtered(
            lambda l: l.status == 'done' or l.allocation_id or l.leave_id
        )
        if not done_lines:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Nothing to Reverse'),
                    'message': _('No transferred balances were found in this batch to reverse.'),
                    'type': 'warning',
                    'sticky': False,
                },
            }

        if len(done_lines) > BACKGROUND_THRESHOLD:
            self.state = 'processing'
            self.env.cr.commit()
            partner_id = self.env.user.partner_id.id if self.env.user.partner_id else False
            t = threading.Thread(
                target=self._background_reverse_worker,
                args=(self.env.cr.dbname, self.id, self.env.uid, dict(self.env.context), partner_id),
                daemon=True,
            )
            t.start()
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Reverse Started in Background'),
                    'message': _(
                        'Reversing %s employees in bulk chunks. Click "Refresh Status" in ~20–30 seconds to view progress.'
                    ) % len(done_lines),
                    'type': 'info',
                    'sticky': True,
                },
            }

        reversed_count, error_count = self._run_reverse_batch(commit_chunks=False)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Leave Balance Reverse Complete'),
                'message': _(
                    '%s employee(s) reversed, %s error(s).'
                ) % (reversed_count, error_count),
                'type': 'warning' if error_count else 'success',
                'sticky': bool(error_count),
            },
        }


class HrLeaveBalanceTransferLine(models.Model):
    _name = 'hr.leave.balance.transfer.line'
    _description = 'Leave Balance Transfer Line'
    _order = 'id asc'

    transfer_id = fields.Many2one(
        'hr.leave.balance.transfer',
        string='Transfer Batch',
        required=True,
        ondelete='cascade',
    )
    employee_code = fields.Char(string='Employee ID')
    employee_id = fields.Many2one('hr.employee', string='Employee')
    identification_id = fields.Char(
        string='Identification No.',
        related='employee_id.identification_id',
        readonly=True,
    )
    accrued_balance = fields.Float(string='Accrued Balance', digits=(16, 2), default=0.0)
    scheduled_balance = fields.Float(string='Scheduled Balance', digits=(16, 2), default=0.0)

    status = fields.Selection([
        ('pending', 'Pending'),
        ('done', 'Updated'),
        ('warning', 'Warning (Skipped)'),
        ('error', 'Error'),
    ], string='Status', default='pending', readonly=True)
    message = fields.Char(string='Message', readonly=True)

    allocation_id = fields.Many2one('hr.leave.allocation', string='Created Allocation', readonly=True)
    leave_id = fields.Many2one('hr.leave', string='Created Scheduled Leave', readonly=True)

    @api.onchange('employee_code')
    def _onchange_employee_code(self):
        if self.employee_code and self.transfer_id:
            emp = self.transfer_id._find_employee_by_code(self.employee_code)
            if emp:
                self.employee_id = emp.id
                self.status = 'pending'
                self.message = ''

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id and not self.employee_code:
            self.employee_code = self.employee_id.identification_id or self.employee_id.name
