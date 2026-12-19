# -*- coding: utf-8 -*-
import base64
from collections import defaultdict
from html import escape
from io import BytesIO
import os

from odoo import models, fields, api, _
from odoo.exceptions import UserError

from ..models.audit_log import EVENT_TYPE_SELECTION, OPERATION_SELECTION


class AuditReportEventType(models.Model):
    """Selectable Event Types for Audit Consolidated Report filtering."""
    _name = 'audit.report.event.type'
    _description = 'Audit Report Event Type'
    _order = 'sequence, id'

    name = fields.Char(string='Event Type', required=True)
    code = fields.Char(string='Code', required=True, index=True)
    sequence = fields.Integer(default=10)

    _code_uniq = models.Constraint('unique (code)', 'Event type code must be unique.')


class AuditReportWizard(models.TransientModel):
    _name = 'audit.report.wizard'
    _description = 'Consolidated Audit Report Wizard'

    date_from = fields.Datetime(string='Date From')
    date_to = fields.Datetime(string='Date To')
    employee_ids = fields.Many2many('hr.employee', string='Employees')
    user_ids = fields.Many2many('res.users', string='Users')
    lock_mode = fields.Selection([
        ('none', 'Unlocked'),
        ('lock_users', 'Users Locked by Employee Selection'),
        ('lock_employees', 'Employees Locked by User Selection'),
    ], default='none')
    event_type_ids = fields.Many2many('audit.report.event.type', string='Event Types')
    model_ids = fields.Many2many('ir.model', string='Models')
    source = fields.Selection([
        ('both', 'Both (Current & Archived)'),
        ('current', 'Current Active Logs Only'),
        ('archived', 'Archived History Only'),
    ], string='Log Source', required=True, default='both')
    max_rows = fields.Integer(string='Max Detail Rows', default=2000)

    has_preview = fields.Boolean(default=False)
    preview_html = fields.Html(string='Report Preview', sanitize=False, readonly=True)

    @api.onchange('employee_ids')
    def _onchange_employee_ids(self):
        if self.lock_mode == 'lock_employees':
            return
        if self.employee_ids:
            mapped_users = self.employee_ids.mapped('user_id')
            self.user_ids = [(6, 0, mapped_users.ids)]
            self.lock_mode = 'lock_users'
        else:
            self.user_ids = [(5, 0, 0)]
            self.lock_mode = 'none'

    @api.onchange('user_ids')
    def _onchange_user_ids(self):
        if self.lock_mode == 'lock_users':
            return
        if self.user_ids:
            emps = self.env['hr.employee'].sudo().search([('user_id', 'in', self.user_ids.ids)])
            self.employee_ids = [(6, 0, emps.ids)]
            self.lock_mode = 'lock_employees'
        else:
            self.employee_ids = [(5, 0, 0)]
            self.lock_mode = 'none'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            if rec.employee_ids and not rec.user_ids:
                mapped_users = rec.employee_ids.mapped('user_id')
                rec.user_ids = [(6, 0, mapped_users.ids)]
                rec.lock_mode = 'lock_users'
            elif rec.user_ids and not rec.employee_ids:
                emps = self.env['hr.employee'].sudo().search([('user_id', 'in', rec.user_ids.ids)])
                rec.employee_ids = [(6, 0, emps.ids)]
                rec.lock_mode = 'lock_employees'
        return records

    def _build_domain(self):
        self.ensure_one()
        domain = []
        if self.date_from:
            domain.append(('log_date', '>=', self.date_from))
        if self.date_to:
            domain.append(('log_date', '<=', self.date_to))
        if self.source and self.source != 'both':
            domain.append(('source', '=', self.source))
        if self.event_type_ids:
            domain.append(('event_type', 'in', self.event_type_ids.mapped('code')))
        if self.model_ids:
            domain.append(('model_name', 'in', self.model_ids.mapped('model')))

        if self.employee_ids and self.user_ids:
            domain += [
                '|',
                ('employee_id', 'in', self.employee_ids.ids),
                ('user_id', 'in', self.user_ids.ids),
            ]
        elif self.employee_ids:
            emp_user_ids = self.employee_ids.mapped('user_id').ids
            if emp_user_ids:
                domain += [
                    '|',
                    ('employee_id', 'in', self.employee_ids.ids),
                    ('user_id', 'in', emp_user_ids),
                ]
            else:
                domain.append(('employee_id', 'in', self.employee_ids.ids))
        elif self.user_ids:
            domain.append(('user_id', 'in', self.user_ids.ids))

        return domain

    @api.model
    def _get_bunna_logo_path(self):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for fname in ('bunna_logo.png', 'bunna_logo.jpg'):
            path = os.path.join(base_dir, 'static', 'src', 'img', fname)
            if os.path.exists(path):
                return path
        return False

    @api.model
    def get_bunna_logo_data_uri(self):
        logo_path = self._get_bunna_logo_path()
        if logo_path:
            try:
                with open(logo_path, 'rb') as f:
                    b64 = base64.b64encode(f.read()).decode('utf-8')
                mime = 'image/png' if logo_path.lower().endswith('.png') else 'image/jpeg'
                return f'data:{mime};base64,{b64}'
            except Exception:
                pass
        if self.env.company and self.env.company.logo:
            raw = self.env.company.logo
            b64 = raw.decode('utf-8') if isinstance(raw, bytes) else str(raw)
            return f'data:image/png;base64,{b64}'
        return ''

    def _get_report_data(self):
        self.ensure_one()
        ReportModel = self.env['audit.log.unified.report'].sudo()
        domain = self._build_domain()
        limit = self.max_rows if self.max_rows and self.max_rows > 0 else 2000

        all_count = ReportModel.search_count(domain)
        rows = ReportModel.search(domain, order='log_date desc, id desc', limit=limit)

        event_labels = dict(EVENT_TYPE_SELECTION)
        op_labels = dict(OPERATION_SELECTION)

        event_counts = defaultdict(int)
        for et, cnt in ReportModel._read_group(
            domain=domain,
            groupby=['event_type'],
            aggregates=['__count'],
        ):
            event_counts[et or 'data_change'] += cnt

        by_event_type = []
        for code, cnt in sorted(event_counts.items(), key=lambda x: -x[1]):
            pct = round((cnt / all_count) * 100.0, 1) if all_count else 0.0
            by_event_type.append({
                'code': code,
                'label': event_labels.get(code, code),
                'count': cnt,
                'pct': pct,
            })

        emp_buckets = defaultdict(lambda: {'employee_name': 'Unassigned / System', 'department_name': '—', 'count': 0})
        for emp, dept, uname, cnt in ReportModel._read_group(
            domain=domain,
            groupby=['employee_id', 'department_id', 'user_name'],
            aggregates=['__count'],
        ):
            key = f"emp:{emp.id}" if emp else f"usr:{uname or 'system'}"
            bucket = emp_buckets[key]
            if emp:
                bucket['employee_name'] = emp.name
            elif uname:
                bucket['employee_name'] = f"{uname} (User)"
            if dept:
                bucket['department_name'] = dept.name
            bucket['count'] += cnt

        by_employee = []
        for item in sorted(emp_buckets.values(), key=lambda x: -x['count']):
            item['pct'] = round((item['count'] / all_count) * 100.0, 1) if all_count else 0.0
            by_employee.append(item)

        source_map = dict(self._fields['source'].selection)
        filters = []
        if self.date_from:
            filters.append(f"From: {fields.Datetime.to_string(self.date_from)}")
        if self.date_to:
            filters.append(f"To: {fields.Datetime.to_string(self.date_to)}")
        filters.append(f"Source: {source_map.get(self.source, self.source)}")
        if self.employee_ids:
            filters.append(f"Employees: {', '.join(self.employee_ids.mapped('name'))}")
        if self.user_ids:
            filters.append(f"Users: {', '.join(self.user_ids.mapped('name'))}")
        if self.event_type_ids:
            filters.append(f"Events: {', '.join(self.event_type_ids.mapped('name'))}")
        if self.model_ids:
            filters.append(f"Models: {', '.join(self.model_ids.mapped('model'))}")

        detail_rows = []
        for r in rows:
            detail_rows.append({
                'log_date': fields.Datetime.to_string(r.log_date) if r.log_date else '',
                'source': 'Archived' if r.source == 'archived' else 'Current',
                'event_type_label': event_labels.get(r.event_type, r.event_type or ''),
                'operation_label': op_labels.get(r.operation, r.operation or ''),
                'employee_name': r.employee_name or '—',
                'department_name': r.department_name or '—',
                'user_name': r.user_name or r.user_login or 'System',
                'module': r.module or 'base',
                'model': r.model_description or r.model_name or '',
                'res_id': r.res_id or '',
                'res_name': r.res_name or '',
                'field_description': r.field_description or r.field_name or '',
                'old_value': r.old_value or '',
                'new_value': r.new_value or '',
                'ip_address': r.ip_address or '',
                'batch_ref': r.batch_ref or '',
            })

        return {
            'company_name': 'BUNNA BANK S.C.',
            'report_title': _('Consolidated Audit Trail Report'),
            'generated_at': fields.Datetime.to_string(fields.Datetime.now()),
            'generated_by': self.env.user.name,
            'source_label': source_map.get(self.source, 'Both'),
            'filters_summary': ' | '.join(filters),
            'total_count': all_count,
            'detail_count': len(detail_rows),
            'by_event_type': by_event_type,
            'by_employee': by_employee,
            'detail_rows': detail_rows,
            'logo_data_uri': self.get_bunna_logo_data_uri(),
        }

    def action_view_on_page(self):
        """Render the Consolidated Audit Report directly on the screen."""
        self.ensure_one()
        rdata = self._get_report_data()
        logo_uri = rdata.get('logo_data_uri') or ''
        logo_img = (
            f'<img src="{logo_uri}" style="height:44px;background:#FDFBF7;padding:4px;border-radius:8px;margin-right:12px;"/>'
            if logo_uri else ''
        )

        ev_rows_html = ''.join(
            f'<tr>'
            f'<td style="padding:6px 8px;border:1px solid #E5D6C3;">{escape(ev["label"])}</td>'
            f'<td style="padding:6px 8px;border:1px solid #E5D6C3;text-align:right;font-weight:700;">{ev["count"]}</td>'
            f'<td style="padding:6px 8px;border:1px solid #E5D6C3;text-align:right;">{ev["pct"]}%</td>'
            f'</tr>'
            for ev in rdata['by_event_type']
        ) or '<tr><td colspan="3" style="padding:8px;text-align:center;color:#6E5B50;">No events found</td></tr>'

        emp_rows_html = ''.join(
            f'<tr>'
            f'<td style="padding:6px 8px;border:1px solid #E5D6C3;">{escape(emp["employee_name"])}</td>'
            f'<td style="padding:6px 8px;border:1px solid #E5D6C3;">{escape(emp["department_name"])}</td>'
            f'<td style="padding:6px 8px;border:1px solid #E5D6C3;text-align:right;font-weight:700;">{emp["count"]}</td>'
            f'</tr>'
            for emp in rdata['by_employee'][:25]
        ) or '<tr><td colspan="3" style="padding:8px;text-align:center;color:#6E5B50;">No employee data</td></tr>'

        det_rows_html = []
        for idx, row in enumerate(rdata['detail_rows'][:500]):
            bg = '#FDFBF7' if idx % 2 else '#FFFFFF'
            old_v = f'<span style="color:#7A3E2F;">{escape(row["old_value"])}</span> &#8594; ' if row['old_value'] else ''
            det_rows_html.append(
                f'<tr style="background:{bg};">'
                f'<td style="padding:6px;border:1px solid #E5D6C3;white-space:nowrap;">{escape(row["log_date"])}</td>'
                f'<td style="padding:6px;border:1px solid #E5D6C3;">{escape(row["source"])}</td>'
                f'<td style="padding:6px;border:1px solid #E5D6C3;">{escape(row["event_type_label"])}</td>'
                f'<td style="padding:6px;border:1px solid #E5D6C3;"><strong>{escape(row["employee_name"])}</strong><br/><small style="color:#6E5B50;">{escape(row["user_name"])}</small></td>'
                f'<td style="padding:6px;border:1px solid #E5D6C3;">{escape(row["model"])}<br/><small style="color:#6E5B50;">#{escape(str(row["res_id"]))} {escape(row["res_name"])}</small></td>'
                f'<td style="padding:6px;border:1px solid #E5D6C3;">{escape(row["operation_label"])}</td>'
                f'<td style="padding:6px;border:1px solid #E5D6C3;">{escape(row["field_description"])}</td>'
                f'<td style="padding:6px;border:1px solid #E5D6C3;">{old_v}{escape(row["new_value"])}</td>'
                f'</tr>'
            )
        det_body = ''.join(det_rows_html) or '<tr><td colspan="8" style="padding:12px;text-align:center;color:#6E5B50;">No audit log entries match the selected filters.</td></tr>'

        html = f"""
        <div style="font-family:'Segoe UI',Arial,sans-serif;color:#3B2F2F;background:#FDFBF7;border:1px solid #D4B996;border-radius:12px;overflow:hidden;">
            <div style="background:#3B2F2F;color:#FDFBF7;padding:16px 20px;display:flex;justify-content:space-between;align-items:center;border-bottom:4px solid #A07855;">
                <div style="display:flex;align-items:center;">
                    {logo_img}
                    <div>
                        <div style="font-size:16px;font-weight:700;">BUNNA BANK S.C.</div>
                        <div style="font-size:12px;color:#D4B996;">Consolidated Audit Trail Report (Current &amp; Archived History)</div>
                    </div>
                </div>
                <div style="text-align:right;font-size:12px;color:#D4B996;">
                    <div><strong>Generated:</strong> {escape(rdata['generated_at'])}</div>
                    <div><strong>Total Matching Logs:</strong> {rdata['total_count']}</div>
                </div>
            </div>
            <div style="padding:12px 20px;background:#F4ECE1;border-bottom:1px solid #D4B996;font-size:12px;">
                <strong>Filters:</strong> {escape(rdata['filters_summary'])}
            </div>
            <div style="padding:18px 20px;">
                <div class="row g-3 mb-4">
                    <div class="col-md-6">
                        <h5 style="color:#3B2F2F;font-weight:700;border-bottom:2px solid #A07855;padding-bottom:4px;">Totals by Event Type</h5>
                        <table style="width:100%;border-collapse:collapse;background:#FFFFFF;font-size:12.5px;">
                            <thead><tr style="background:#3B2F2F;color:#FDFBF7;"><th style="padding:6px 8px;">Event Type</th><th style="padding:6px 8px;text-align:right;">Count</th><th style="padding:6px 8px;text-align:right;">%</th></tr></thead>
                            <tbody>{ev_rows_html}</tbody>
                        </table>
                    </div>
                    <div class="col-md-6">
                        <h5 style="color:#3B2F2F;font-weight:700;border-bottom:2px solid #A07855;padding-bottom:4px;">Totals by Employee (Top 25)</h5>
                        <table style="width:100%;border-collapse:collapse;background:#FFFFFF;font-size:12.5px;">
                            <thead><tr style="background:#3B2F2F;color:#FDFBF7;"><th style="padding:6px 8px;">Employee</th><th style="padding:6px 8px;">Department</th><th style="padding:6px 8px;text-align:right;">Count</th></tr></thead>
                            <tbody>{emp_rows_html}</tbody>
                        </table>
                    </div>
                </div>
                <h5 style="color:#3B2F2F;font-weight:700;border-bottom:2px solid #A07855;padding-bottom:4px;">
                    Detailed Audit Log Entries (Showing {min(len(rdata['detail_rows']), 500)} of {rdata['total_count']})
                </h5>
                <div style="overflow-x:auto;">
                    <table style="width:100%;border-collapse:collapse;background:#FFFFFF;font-size:12px;">
                        <thead>
                            <tr style="background:#3B2F2F;color:#FDFBF7;">
                                <th style="padding:6px;">Date &amp; Time</th>
                                <th style="padding:6px;">Source</th>
                                <th style="padding:6px;">Event Type</th>
                                <th style="padding:6px;">Employee / User</th>
                                <th style="padding:6px;">Model / Record</th>
                                <th style="padding:6px;">Operation</th>
                                <th style="padding:6px;">Field</th>
                                <th style="padding:6px;">Change Detail</th>
                            </tr>
                        </thead>
                        <tbody>{det_body}</tbody>
                    </table>
                </div>
            </div>
        </div>
        """
        self.write({'has_preview': True, 'preview_html': html})
        return {
            'type': 'ir.actions.act_window',
            'name': _('Consolidated Audit Report'),
            'res_model': 'audit.report.wizard',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_filtered_list(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Filtered Unified Audit Logs'),
            'res_model': 'audit.log.unified.report',
            'view_mode': 'list,pivot,graph',
            'domain': self._build_domain(),
            'target': 'current',
        }

    @api.model
    def action_open_report_wizard(self):
        """Open a persisted wizard record so Discard reverts edits in-place without blanking the screen."""
        wizard = self.create({})
        return {
            'type': 'ir.actions.act_window',
            'name': _('Consolidated Audit Report'),
            'res_model': 'audit.report.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_discard_wizard(self):
        """Safely discard / reset wizard changes or return to the Audit Dashboard without leaving a blank page."""
        self.ensure_one()
        if self.env.context.get('open_in_dialog'):
            return {'type': 'ir.actions.act_window_close'}
        self.write({
            'date_from': False,
            'date_to': False,
            'employee_ids': [(5, 0, 0)],
            'user_ids': [(5, 0, 0)],
            'lock_mode': 'none',
            'event_type_ids': [(5, 0, 0)],
            'model_ids': [(5, 0, 0)],
            'source': 'both',
            'max_rows': 2000,
            'has_preview': False,
            'preview_html': False,
        })
        action = self.env.ref('audit_trail.action_audit_dashboard_client', raise_if_not_found=False)
        if action:
            return action.sudo().read()[0]
        return {
            'type': 'ir.actions.act_window',
            'name': _('Consolidated Audit Report'),
            'res_model': 'audit.report.wizard',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_export_pdf(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_url',
            'url': f'/audit_trail/report/pdf/{self.id}',
            'target': 'self',
        }

    def _build_pdf_bytes(self):
        """
        Generate PDF via QWeb/wkhtmltopdf when available, falling back cleanly to
        ReportLab when wkhtmltopdf is not installed on the server.
        """
        self.ensure_one()
        import shutil
        has_wkhtml = bool(shutil.which('wkhtmltopdf'))
        if has_wkhtml:
            try:
                with self.env.cr.savepoint():
                    pdf_bytes, _fmt = self.env['ir.actions.report'].sudo()._render_qweb_pdf(
                        'audit_trail.action_report_consolidated_audit',
                        [self.id],
                    )
                    if pdf_bytes and pdf_bytes.startswith(b'%PDF'):
                        stamp = fields.Datetime.now().strftime('%Y%m%d_%H%M%S')
                        return pdf_bytes, f'Bunna_Consolidated_Audit_Report_{stamp}.pdf'
            except Exception:
                pass

        return self._build_reportlab_pdf_bytes()

    def _build_reportlab_pdf_bytes(self):
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        data = self._get_report_data()
        output = BytesIO()
        doc = SimpleDocTemplate(
            output,
            pagesize=landscape(A4),
            leftMargin=12 * mm,
            rightMargin=12 * mm,
            topMargin=12 * mm,
            bottomMargin=12 * mm,
            title='Bunna Bank Consolidated Audit Report',
        )

        ESPRESSO = colors.HexColor('#3B2F2F')
        LATTE = colors.HexColor('#A07855')
        FOAM = colors.HexColor('#D4B996')
        FROTH = colors.HexColor('#FDFBF7')

        styles = getSampleStyleSheet()
        st_title = ParagraphStyle('bb_title', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=14, textColor=FROTH, leading=17)
        st_sub = ParagraphStyle('bb_sub', parent=styles['Normal'], fontName='Helvetica', fontSize=9.5, textColor=FOAM, leading=13)
        st_sec = ParagraphStyle('bb_sec', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=11, textColor=ESPRESSO, spaceBefore=6, spaceAfter=4)
        st_cell = ParagraphStyle('bb_cell', parent=styles['Normal'], fontName='Helvetica', fontSize=7.5, textColor=ESPRESSO, leading=9.5)
        st_hdr = ParagraphStyle('bb_hdr', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=8, textColor=FROTH, leading=10)

        elements = []

        # Header banner
        logo_path = self._get_bunna_logo_path()
        logo_flow = ''
        if logo_path:
            try:
                logo_flow = RLImage(logo_path, width=16 * mm, height=16 * mm)
            except Exception:
                logo_flow = ''

        hdr_table = Table(
            [[
                logo_flow,
                [Paragraph('BUNNA BANK S.C.', st_title), Paragraph('Consolidated Audit Trail Report (Current &amp; Archived History)', st_sub)],
                Paragraph(
                    f"<b>Generated:</b> {escape(data['generated_at'])}<br/>"
                    f"<b>By:</b> {escape(data['generated_by'])}<br/>"
                    f"<b>Total Records:</b> {data['total_count']}",
                    ParagraphStyle('bb_meta', parent=styles['Normal'], fontSize=8, textColor=FOAM, alignment=2, leading=11),
                ),
            ]],
            colWidths=[20 * mm, 175 * mm, 78 * mm],
        )
        hdr_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), ESPRESSO),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LINEBELOW', (0, 0), (-1, -1), 2.5, LATTE),
        ]))
        elements.append(hdr_table)
        elements.append(Spacer(1, 5 * mm))

        meta_box = Table([[Paragraph(f"<b>Scope &amp; Filters:</b> {escape(data['filters_summary'])}", st_cell)]], colWidths=[273 * mm])
        meta_box.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), FROTH),
            ('BOX', (0, 0), (-1, -1), 0.75, FOAM),
            ('LINEBEFORE', (0, 0), (0, -1), 3, LATTE),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(meta_box)
        elements.append(Spacer(1, 4 * mm))

        # Executive Summary: Event Type + Employee
        elements.append(Paragraph('Executive Summary — Totals by Event Type', st_sec))
        ev_data = [[Paragraph('Event Type', st_hdr), Paragraph('Count', st_hdr), Paragraph('Share (%)', st_hdr)]]
        for ev in data['by_event_type']:
            ev_data.append([Paragraph(escape(ev['label']), st_cell), Paragraph(str(ev['count']), st_cell), Paragraph(f"{ev['pct']}%", st_cell)])
        if len(ev_data) == 1:
            ev_data.append([Paragraph('No matching events', st_cell), Paragraph('0', st_cell), Paragraph('0%', st_cell)])
        t_ev = Table(ev_data, colWidths=[150 * mm, 60 * mm, 63 * mm], repeatRows=1)
        t_ev.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), ESPRESSO),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, FROTH]),
            ('GRID', (0, 0), (-1, -1), 0.4, FOAM),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        elements.append(t_ev)
        elements.append(Spacer(1, 4 * mm))

        elements.append(Paragraph('Executive Summary — Totals by Employee', st_sec))
        emp_data = [[Paragraph('Employee', st_hdr), Paragraph('Department', st_hdr), Paragraph('Count', st_hdr)]]
        for emp in data['by_employee'][:25]:
            emp_data.append([Paragraph(escape(emp['employee_name']), st_cell), Paragraph(escape(emp['department_name']), st_cell), Paragraph(str(emp['count']), st_cell)])
        if len(emp_data) == 1:
            emp_data.append([Paragraph('No employee data', st_cell), Paragraph('—', st_cell), Paragraph('0', st_cell)])
        t_emp = Table(emp_data, colWidths=[115 * mm, 108 * mm, 50 * mm], repeatRows=1)
        t_emp.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), ESPRESSO),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, FROTH]),
            ('GRID', (0, 0), (-1, -1), 0.4, FOAM),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        elements.append(t_emp)
        elements.append(Spacer(1, 5 * mm))

        # Detailed rows
        elements.append(Paragraph(f"Detailed Audit Log Entries (Showing {data['detail_count']} of {data['total_count']})", st_sec))
        det_data = [[
            Paragraph('Date &amp; Time', st_hdr),
            Paragraph('Source', st_hdr),
            Paragraph('Event Type', st_hdr),
            Paragraph('Employee / User', st_hdr),
            Paragraph('Model / Record', st_hdr),
            Paragraph('Operation', st_hdr),
            Paragraph('Field', st_hdr),
            Paragraph('Change Detail', st_hdr),
        ]]
        for row in data['detail_rows']:
            chg = f"{escape(row['old_value'])} -> {escape(row['new_value'])}" if row['old_value'] else escape(row['new_value'])
            if len(chg) > 220:
                chg = chg[:217] + '...'
            det_data.append([
                row['log_date'],
                row['source'],
                row['event_type_label'],
                f"{row['employee_name']}\n({row['user_name']})",
                Paragraph(f"{escape(row['model'])}<br/>#{escape(str(row['res_id']))} {escape(row['res_name'])}", st_cell),
                row['operation_label'],
                row['field_description'],
                Paragraph(chg, st_cell),
            ])
        if len(det_data) == 1:
            det_data.append([Paragraph('No matching records', st_cell)] + [Paragraph('', st_cell)] * 7)

        t_det = Table(det_data, colWidths=[30 * mm, 16 * mm, 28 * mm, 38 * mm, 42 * mm, 24 * mm, 28 * mm, 67 * mm], repeatRows=1)
        t_det.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), ESPRESSO),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 7.5),
            ('TEXTCOLOR', (0, 1), (-1, -1), ESPRESSO),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, FROTH]),
            ('GRID', (0, 0), (-1, -1), 0.35, FOAM),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ]))
        elements.append(t_det)

        doc.build(elements)
        stamp = fields.Datetime.now().strftime('%Y%m%d_%H%M%S')
        return output.getvalue(), f'Bunna_Consolidated_Audit_Report_{stamp}.pdf'

    def action_export_excel(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_url',
            'url': f'/audit_trail/report/excel/{self.id}',
            'target': 'self',
        }

    def _build_excel_bytes(self):
        try:
            import xlsxwriter
        except ImportError as exc:
            raise UserError(_('xlsxwriter Python library is required to export Excel reports.')) from exc

        data = self._get_report_data()
        output = BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})

        ESPRESSO = '#3B2F2F'
        LATTE = '#A07855'
        CREAM = '#D4B996'
        FROTH = '#FDFBF7'

        fmt_banner = workbook.add_format({
            'bold': True, 'font_size': 15, 'font_color': FROTH,
            'bg_color': ESPRESSO, 'align': 'left', 'valign': 'vcenter',
        })
        fmt_subbanner = workbook.add_format({
            'bold': True, 'font_size': 11, 'font_color': ESPRESSO,
            'bg_color': CREAM, 'align': 'left', 'valign': 'vcenter',
        })
        fmt_meta_label = workbook.add_format({
            'bold': True, 'font_size': 10, 'font_color': ESPRESSO,
            'bg_color': FROTH, 'border': 1, 'border_color': CREAM,
        })
        fmt_meta_val = workbook.add_format({
            'font_size': 10, 'font_color': ESPRESSO,
            'bg_color': '#FFFFFF', 'border': 1, 'border_color': CREAM,
        })
        fmt_section = workbook.add_format({
            'bold': True, 'font_size': 11, 'font_color': FROTH,
            'bg_color': LATTE, 'align': 'left', 'valign': 'vcenter',
        })
        fmt_tbl_hdr = workbook.add_format({
            'bold': True, 'font_size': 10, 'font_color': FROTH,
            'bg_color': ESPRESSO, 'border': 1, 'border_color': LATTE,
            'align': 'left', 'valign': 'vcenter', 'text_wrap': True,
        })
        fmt_cell = workbook.add_format({
            'font_size': 9.5, 'font_color': ESPRESSO, 'bg_color': '#FFFFFF',
            'border': 1, 'border_color': '#E8DCCB', 'valign': 'top', 'text_wrap': True,
        })
        fmt_cell_alt = workbook.add_format({
            'font_size': 9.5, 'font_color': ESPRESSO, 'bg_color': FROTH,
            'border': 1, 'border_color': '#E8DCCB', 'valign': 'top', 'text_wrap': True,
        })
        fmt_num = workbook.add_format({
            'font_size': 9.5, 'font_color': ESPRESSO, 'bg_color': '#FFFFFF',
            'border': 1, 'border_color': '#E8DCCB', 'align': 'right', 'num_format': '#,##0',
        })
        fmt_pct = workbook.add_format({
            'font_size': 9.5, 'font_color': ESPRESSO, 'bg_color': '#FFFFFF',
            'border': 1, 'border_color': '#E8DCCB', 'align': 'right', 'num_format': '0.0"%"',
        })

        ws_sum = workbook.add_worksheet('Executive Summary')
        ws_sum.hide_gridlines(2)
        ws_sum.set_column('A:A', 32)
        ws_sum.set_column('B:B', 28)
        ws_sum.set_column('C:C', 16)
        ws_sum.set_column('D:D', 14)
        ws_sum.set_row(0, 34)
        ws_sum.set_row(1, 22)

        logo_path = self._get_bunna_logo_path()
        if logo_path:
            try:
                ws_sum.insert_image('D1', logo_path, {'x_scale': 0.16, 'y_scale': 0.16, 'x_offset': 6, 'y_offset': 2})
            except Exception:
                pass

        ws_sum.merge_range('A1:D1', '  BUNNA BANK S.C. — CONSOLIDATED AUDIT REPORT', fmt_banner)
        ws_sum.merge_range('A2:D2', '  Executive Summary & Compliance Overview', fmt_subbanner)

        ws_sum.write('A4', 'Generated On', fmt_meta_label)
        ws_sum.write('B4', data['generated_at'], fmt_meta_val)
        ws_sum.write('C4', 'Total Matching Logs', fmt_meta_label)
        ws_sum.write_number('D4', data['total_count'], fmt_num)

        ws_sum.write('A5', 'Generated By', fmt_meta_label)
        ws_sum.write('B5', data['generated_by'], fmt_meta_val)
        ws_sum.write('C5', 'Source Scope', fmt_meta_label)
        ws_sum.write('D5', data['source_label'], fmt_meta_val)

        ws_sum.write('A6', 'Active Filters', fmt_meta_label)
        ws_sum.merge_range('B6:D6', data['filters_summary'], fmt_meta_val)

        row = 8
        ws_sum.merge_range(row, 0, row, 3, '  1. Totals by Event Type', fmt_section)
        row += 1
        for col, title in enumerate(['Event Type', 'Code', 'Log Count', 'Share (%)']):
            ws_sum.write(row, col, title, fmt_tbl_hdr)
        row += 1
        for item in data['by_event_type']:
            ws_sum.write(row, 0, item['label'], fmt_cell)
            ws_sum.write(row, 1, item['code'], fmt_cell)
            ws_sum.write_number(row, 2, item['count'], fmt_num)
            ws_sum.write_number(row, 3, item['pct'], fmt_pct)
            row += 1

        row += 2
        ws_sum.merge_range(row, 0, row, 3, '  2. Totals by Employee & Department', fmt_section)
        row += 1
        for col, title in enumerate(['Employee', 'Department', 'Log Count', 'Share (%)']):
            ws_sum.write(row, col, title, fmt_tbl_hdr)
        row += 1
        for item in data['by_employee']:
            ws_sum.write(row, 0, item['employee_name'], fmt_cell)
            ws_sum.write(row, 1, item['department_name'], fmt_cell)
            ws_sum.write_number(row, 2, item['count'], fmt_num)
            ws_sum.write_number(row, 3, item['pct'], fmt_pct)
            row += 1

        ws_det = workbook.add_worksheet('Audit Log Details')
        ws_det.freeze_panes(4, 0)
        ws_det.merge_range('A1:N1', '  BUNNA BANK S.C. — DETAILED CONSOLIDATED AUDIT LOGS', fmt_banner)
        ws_det.merge_range('A2:N2', f"  {data['filters_summary']}", fmt_subbanner)
        ws_det.set_row(0, 30)
        ws_det.set_row(1, 20)
        ws_det.set_row(3, 24)

        headers = [
            ('Date & Time', 20),
            ('Source', 10),
            ('Event Type', 22),
            ('Operation', 16),
            ('Employee', 24),
            ('Department', 22),
            ('User', 20),
            ('Module', 18),
            ('Model', 22),
            ('Record ID', 10),
            ('Record Name', 26),
            ('Field', 18),
            ('Old Value', 28),
            ('New Value', 28),
        ]
        for idx, (h_label, width) in enumerate(headers):
            ws_det.set_column(idx, idx, width)
            ws_det.write(3, idx, h_label, fmt_tbl_hdr)

        for r_idx, r in enumerate(data['detail_rows'], start=4):
            style = fmt_cell_alt if r_idx % 2 else fmt_cell
            vals = [
                r['log_date'],
                r['source'],
                r['event_type_label'],
                r['operation_label'],
                r['employee_name'],
                r['department_name'],
                r['user_name'],
                r['module'],
                r['model'],
                str(r['res_id']),
                r['res_name'],
                r['field_description'],
                r['old_value'],
                r['new_value'],
            ]
            for c_idx, val in enumerate(vals):
                ws_det.write(r_idx, c_idx, val, style)

        workbook.close()
        stamp = fields.Datetime.now().strftime('%Y%m%d_%H%M%S')
        return output.getvalue(), f'Bunna_Consolidated_Audit_Report_{stamp}.xlsx'
