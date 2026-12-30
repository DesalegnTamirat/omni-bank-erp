# -*- coding: utf-8 -*-
import base64
import io
import logging
import threading
from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError:
    openpyxl = None


PROGRAM_SECTIONS = [
    ('internal', '1. In-house Trainings', 'In-house Training'),
    ('local_external', '2. Locally Outsourced', 'Locally Outsourced'),
    ('elearning', '3. E-Learning', 'E-Learning'),
    ('international', '4. Abroad Training', 'Abroad Training'),
]

SUMMARY_LABELS = {
    'internal': 'In-House Training',
    'local_external': 'Locally Outsourced Training',
    'elearning': 'E-Learning',
    'international': 'Abroad Training',
}


class EdsTrainingExportWizard(models.TransientModel):
    _name = 'eds.training.export.wizard'
    _description = 'EDS Training Delivery Report Export Wizard'

    report_title = fields.Char(
        string='Report Title',
        default='Training Delivered to BB Staff',
        required=True,
    )
    date_from = fields.Date(string='Start Date From')
    date_to = fields.Date(string='Start Date To')
    annual_plan_id = fields.Many2one('eds.annual.plan', string='Annual Plan')
    course_ids = fields.Many2many('eds.course', string='Courses / Programs')
    delivery_method = fields.Selection([
        ('all', 'All Program Types'),
        ('internal', 'In-house Training'),
        ('local_external', 'Locally Outsourced'),
        ('elearning', 'E-Learning'),
        ('international', 'Abroad Training'),
    ], string='Program Type', default='all', required=True)
    session_status = fields.Selection([
        ('active', 'Completed, Ongoing & Scheduled (Actuals)'),
        ('completed', 'Completed Only'),
        ('all', 'All Non-Cancelled'),
    ], string='Session Status Scope', default='active', required=True)
    participant_state = fields.Selection([
        ('actual', 'Enrolled & Completed'),
        ('completed', 'Completed Only'),
    ], string='Participant Status Scope', default='actual', required=True)
    work_unit_ids = fields.Many2many(
        'operating.unit', string='Operating Units / Work Units')
    department_ids = fields.Many2many('hr.department', string='Areas / Departments')
    provider_ids = fields.Many2many(
        'eds.external.provider', string='Training Providers')
    venue_ids = fields.Many2many('eds.venue', string='Venues')
    employee_ids = fields.Many2many('hr.employee', string='Specific Employees')

    file_data = fields.Binary(string='Excel Report', readonly=True)
    file_name = fields.Char(string='Filename', readonly=True)

    def _session_domain(self):
        self.ensure_one()
        domain = []
        if self.session_status == 'completed':
            domain.append(('status', '=', 'completed'))
        elif self.session_status == 'active':
            domain.append(('status', 'in', ('scheduled', 'ongoing', 'completed')))
        else:
            domain.append(('status', '!=', 'cancelled'))

        if self.date_from:
            domain.append(('date_start', '>=', fields.Datetime.to_datetime(self.date_from)))
        if self.date_to:
            end_dt = fields.Datetime.to_datetime(self.date_to).replace(hour=23, minute=59, second=59)
            domain.append(('date_start', '<=', end_dt))
        if self.annual_plan_id:
            domain.append(('approved_plan_id', '=', self.annual_plan_id.id))
        if self.course_ids:
            domain.append(('course_id', 'in', self.course_ids.ids))
        if self.delivery_method and self.delivery_method != 'all':
            domain.append(('delivery_method', '=', self.delivery_method))
        if self.provider_ids:
            domain.append(('awarded_provider_id', 'in', self.provider_ids.ids))
        if self.venue_ids:
            domain.append(('venue_id', 'in', self.venue_ids.ids))
        return domain

    def _filter_participants(self, session):
        self.ensure_one()
        allowed_states = ('completed',) if self.participant_state == 'completed' else ('enrolled', 'completed')
        rows = session.enrollment_ids.filtered(lambda e: e.state in allowed_states)
        if self.work_unit_ids:
            rows = rows.filtered(lambda e: e.work_unit_id.id in self.work_unit_ids.ids)
        if self.department_ids:
            rows = rows.filtered(lambda e: e.department_id.id in self.department_ids.ids)
        if self.employee_ids:
            rows = rows.filtered(lambda e: e.employee_id.id in self.employee_ids.ids)
        return rows

    @api.model
    def _format_duration_label(self, session):
        if not session.date_start:
            return ''
        start_dt = fields.Datetime.context_timestamp(self, session.date_start)
        end_dt = fields.Datetime.context_timestamp(self, session.date_end) if session.date_end else start_dt
        if start_dt.date() == end_dt.date():
            return start_dt.strftime('%B %d, %Y')
        if start_dt.month == end_dt.month and start_dt.year == end_dt.year:
            return '%s-%02d, %d' % (start_dt.strftime('%B %d'), end_dt.day, end_dt.year)
        return '%s - %s' % (start_dt.strftime('%b %d, %Y'), end_dt.strftime('%b %d, %Y'))

    @api.model
    def _delivery_mode_label(self, session):
        if session.delivery_method == 'elearning':
            return 'E-Learning'
        if session.is_virtual:
            return 'Virtual'
        return 'Class Room'

    @api.model
    def _delivered_by_label(self, session):
        if session.awarded_provider_id:
            return session.awarded_provider_id.name
        if session.trainer_ids:
            return ', '.join(session.trainer_ids.mapped('name'))
        return 'Internal' if session.delivery_method == 'internal' else ''

    @api.model
    def _session_cost_breakdown(self, session):
        """Aggregate eds.cost mapped via budget_line_id.cost_type; unlinked costs go to total."""
        breakdown = {
            'trainer': 0.0,
            'lunch_venue': 0.0,
            'per_diem': 0.0,
            'transport': 0.0,
            'visa': 0.0,
            'total': 0.0,
            'notes': [],
        }
        for cost in session.cost_ids:
            amt = float(cost.amount or 0.0)
            breakdown['total'] += amt
            ctype = cost.budget_line_id.cost_type if cost.budget_line_id else False
            if ctype == 'trainer':
                breakdown['trainer'] += amt
            elif ctype == 'venue':
                breakdown['lunch_venue'] += amt
            elif ctype == 'per_diem':
                breakdown['per_diem'] += amt
            elif ctype == 'accommodation':
                breakdown['transport'] += amt
            elif ctype in ('materials', 'other') and cost.notes:
                breakdown['notes'].append(cost.notes.strip())
        return breakdown

    def _plan_counts_by_method(self):
        self.ensure_one()
        plan_domain = [('plan_id.state', 'in', ('published', 'amended'))]
        if self.annual_plan_id:
            plan_domain.append(('plan_id', '=', self.annual_plan_id.id))
        if self.course_ids:
            plan_domain.append(('course_id', 'in', self.course_ids.ids))
        if self.delivery_method and self.delivery_method != 'all':
            plan_domain.append(('delivery_method', '=', self.delivery_method))
        lines = self.env['eds.annual.plan.line'].sudo().search(plan_domain)
        planned_participants = {k: 0 for k in SUMMARY_LABELS}
        planned_trainings = {k: 0 for k in SUMMARY_LABELS}
        for line in lines:
            dm = line.delivery_method or 'internal'
            if dm in planned_participants:
                planned_participants[dm] += int(line.planned_participants or 0)
                planned_trainings[dm] += 1
        return planned_participants, planned_trainings

    def action_export_excel(self):
        """Close the wizard immediately, show a toast, and generate/auto-download the Excel file in the background."""
        self.ensure_one()
        if openpyxl is None:
            raise UserError(_('The openpyxl library is required on the server to export Excel reports.'))

        dbname = self.env.cr.dbname
        user_id = self.env.user.id
        partner_id = self.env.user.partner_id.id if self.env.user.partner_id else False

        wiz_vals = {
            'report_title': self.report_title,
            'date_from': self.date_from,
            'date_to': self.date_to,
            'annual_plan_id': self.annual_plan_id.id if self.annual_plan_id else False,
            'delivery_method': self.delivery_method,
            'session_status': self.session_status,
            'participant_state': self.participant_state,
            'course_ids': [(6, 0, self.course_ids.ids)] if self.course_ids else False,
            'work_unit_ids': [(6, 0, self.work_unit_ids.ids)] if self.work_unit_ids else False,
            'department_ids': [(6, 0, self.department_ids.ids)] if self.department_ids else False,
            'provider_ids': [(6, 0, self.provider_ids.ids)] if self.provider_ids else False,
            'venue_ids': [(6, 0, self.venue_ids.ids)] if self.venue_ids else False,
            'employee_ids': [(6, 0, self.employee_ids.ids)] if self.employee_ids else False,
        }

        def _async_export():
            import odoo
            from odoo.modules.registry import Registry
            try:
                registry = Registry(dbname)
                with registry.cursor() as new_cr:
                    new_env = odoo.api.Environment(new_cr, user_id, {})
                    wiz = new_env['eds.training.export.wizard'].create(wiz_vals)
                    xlsx_bytes, filename = wiz._generate_excel_bytes()
                    attachment = new_env['ir.attachment'].sudo().create({
                        'name': filename,
                        'datas': base64.b64encode(xlsx_bytes),
                        'res_model': 'res.users',
                        'res_id': user_id,
                        'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    })
                    url = '/web/content/%s?download=true' % attachment.id
                    if partner_id:
                        partner = new_env['res.partner'].sudo().browse(partner_id)
                        new_env['bus.bus'].sudo()._sendone(partner, 'competency.report.ready', {
                            'url': url,
                            'filename': filename,
                        })
                    new_cr.commit()
            except Exception as exc:
                _logger.exception("Background EDS training Excel export failed for user %s", user_id)
                if partner_id:
                    try:
                        registry = Registry(dbname)
                        with registry.cursor() as err_cr:
                            err_env = odoo.api.Environment(err_cr, odoo.SUPERUSER_ID, {})
                            partner = err_env['res.partner'].browse(partner_id)
                            err_env['bus.bus']._sendone(partner, 'competency.report.error', {
                                'message': str(exc)[:200],
                            })
                            err_cr.commit()
                    except Exception:
                        pass

        thread = threading.Thread(target=_async_export, daemon=True)
        thread.start()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Generating Excel Report'),
                'message': _('Your Training Delivery Excel report is being generated in the background and will download automatically soon.'),
                'type': 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def _generate_excel_bytes(self):
        self.ensure_one()
        if openpyxl is None:
            raise UserError(_('The openpyxl library is required on the server to export Excel reports.'))

        sessions = self.env['eds.session'].sudo().search(
            self._session_domain(), order='date_start asc, id asc')

        # Pre-filter sessions if participant-level filters are active
        has_part_filter = bool(self.work_unit_ids or self.department_ids or self.employee_ids)
        session_rows = []
        for sess in sessions:
            participants = self._filter_participants(sess)
            if has_part_filter and not participants:
                continue
            session_rows.append((sess, participants))

        if not session_rows:
            raise UserError(_('No training sessions or participants matched the selected filters.'))

        wb = openpyxl.Workbook()
        # Styles
        coffee_fill = PatternFill('solid', fgColor='541718')
        gold_fill = PatternFill('solid', fgColor='F0C27B')
        section_fill = PatternFill('solid', fgColor='EFE4D6')
        subtotal_fill = PatternFill('solid', fgColor='FAF5EE')
        title_font = Font(name='Calibri', size=14, bold=True, color='541718')
        subtitle_font = Font(name='Calibri', size=11, bold=True, color='3E2213')
        header_font = Font(name='Calibri', size=10, bold=True, color='FFFFFF')
        section_font = Font(name='Calibri', size=11, bold=True, color='541718')
        bold_font = Font(name='Calibri', size=10, bold=True)
        body_font = Font(name='Calibri', size=10)
        thin_side = Side(style='thin', color='D6C8B8')
        border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

        # =====================================================================
        # SHEET 1: Report
        # =====================================================================
        ws_rep = wb.active
        ws_rep.title = 'Report'
        ws_rep['A1'] = 'Bunna Bank S.C.'
        ws_rep['A1'].font = title_font
        date_label = ''
        if self.date_from or self.date_to:
            date_label = ' (%s to %s)' % (
                self.date_from.strftime('%b %d, %Y') if self.date_from else '...',
                self.date_to.strftime('%b %d, %Y') if self.date_to else '...',
            )
        ws_rep['A2'] = '%s%s' % (self.report_title, date_label)
        ws_rep['A2'].font = subtitle_font

        rep_headers = [
            'No.', 'Training Title', 'Mode of The Delivery', 'Training Duration (Date)',
            'Place of Assignment', 'Target Groups', 'No. of Participants', 'Male', 'Female',
            'Type of the Program', 'Delivered By', 'Venue', 'Certification',
            "Trainer's Cost (External/Internal)", 'Lunch & Refreshment Cost',
            'Perdiem Cost', 'Air Ticket/Transportation for Local Trainings',
            'Visa & Insurance', 'Total Training Cost', 'Remark',
        ]

        row_idx = 4
        summary_actual_participants = {k: 0 for k in SUMMARY_LABELS}
        summary_actual_sessions = {k: 0 for k in SUMMARY_LABELS}
        grand_totals = {
            'participants': 0, 'male': 0, 'female': 0,
            'trainer': 0.0, 'lunch': 0.0, 'per_diem': 0.0,
            'transport': 0.0, 'visa': 0.0, 'total': 0.0,
        }

        for dm_key, section_title, prog_label in PROGRAM_SECTIONS:
            sec_items = [(s, p) for s, p in session_rows if s.delivery_method == dm_key]
            if not sec_items:
                continue

            ws_rep.cell(row=row_idx, column=1, value=section_title).font = section_font
            for c in range(1, len(rep_headers) + 1):
                ws_rep.cell(row=row_idx, column=c).fill = section_fill
            row_idx += 1

            for col_i, h in enumerate(rep_headers, 1):
                cell = ws_rep.cell(row=row_idx, column=col_i, value=h)
                cell.font = header_font
                cell.fill = coffee_fill
                cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                cell.border = border
            ws_rep.row_dimensions[row_idx].height = 28
            row_idx += 1

            sec_totals = {
                'participants': 0, 'male': 0, 'female': 0,
                'trainer': 0.0, 'lunch': 0.0, 'per_diem': 0.0,
                'transport': 0.0, 'visa': 0.0, 'total': 0.0,
            }

            for seq, (sess, parts) in enumerate(sec_items, 1):
                emps = parts.mapped('employee_id').sudo()
                p_count = len(parts)
                male_cnt = len(parts.filtered(lambda r: (r.employee_id.sudo().gender or '') == 'male'))
                female_cnt = len(parts.filtered(lambda r: (r.employee_id.sudo().gender or '') == 'female'))

                work_units = sorted({u for u in parts.mapped('work_unit_id.name') if u})
                place_str = ', '.join(work_units) if work_units else (sess.venue_id.city or '')
                job_titles = sorted({j for j in parts.mapped('job_position_id.name') if j})
                if not job_titles:
                    job_titles = sorted({d for d in parts.mapped('department_id.name') if d})
                target_str = ', '.join(job_titles)

                venue_str = 'Online / LMS' if dm_key == 'elearning' else (
                    'Virtual' if sess.is_virtual else (sess.venue_id.name or ''))
                cert_count = self.env['eds.certificate'].sudo().search_count([
                    ('session_id', '=', sess.id), ('state', '=', 'issued'),
                ])
                cert_str = ('Yes (%d)' % cert_count) if cert_count else ('Yes' if sess.certificate_title else 'No')

                costs = self._session_cost_breakdown(sess)
                remark_parts = list(costs['notes'])
                if sess.notes:
                    remark_parts.append(sess.notes.strip())

                vals = [
                    seq,
                    sess.course_id.name or sess.program_name or sess.name,
                    self._delivery_mode_label(sess),
                    self._format_duration_label(sess),
                    place_str,
                    target_str,
                    p_count,
                    male_cnt,
                    female_cnt,
                    prog_label,
                    self._delivered_by_label(sess),
                    venue_str,
                    cert_str,
                    costs['trainer'],
                    costs['lunch_venue'],
                    costs['per_diem'],
                    costs['transport'],
                    costs['visa'],
                    costs['total'],
                    '; '.join(remark_parts),
                ]
                for col_i, val in enumerate(vals, 1):
                    cell = ws_rep.cell(row=row_idx, column=col_i, value=val)
                    cell.font = body_font
                    cell.border = border
                    if col_i in (1, 7, 8, 9):
                        cell.alignment = Alignment(horizontal='center', vertical='center')
                    elif col_i >= 14 and col_i <= 19:
                        cell.number_format = '#,##0.00'
                        cell.alignment = Alignment(horizontal='right', vertical='center')
                row_idx += 1

                sec_totals['participants'] += p_count
                sec_totals['male'] += male_cnt
                sec_totals['female'] += female_cnt
                sec_totals['trainer'] += costs['trainer']
                sec_totals['lunch'] += costs['lunch_venue']
                sec_totals['per_diem'] += costs['per_diem']
                sec_totals['transport'] += costs['transport']
                sec_totals['visa'] += costs['visa']
                sec_totals['total'] += costs['total']

                summary_actual_participants[dm_key] += p_count
                summary_actual_sessions[dm_key] += 1

            # Section Subtotal
            sub_vals = {
                2: '%s Total' % prog_label,
                7: sec_totals['participants'],
                8: sec_totals['male'],
                9: sec_totals['female'],
                14: sec_totals['trainer'],
                15: sec_totals['lunch'],
                16: sec_totals['per_diem'],
                17: sec_totals['transport'],
                18: sec_totals['visa'],
                19: sec_totals['total'],
            }
            for col_i in range(1, len(rep_headers) + 1):
                cell = ws_rep.cell(row=row_idx, column=col_i, value=sub_vals.get(col_i, ''))
                cell.font = bold_font
                cell.fill = subtotal_fill
                cell.border = border
                if col_i in (7, 8, 9):
                    cell.alignment = Alignment(horizontal='center', vertical='center')
                elif 14 <= col_i <= 19:
                    cell.number_format = '#,##0.00'
                    cell.alignment = Alignment(horizontal='right', vertical='center')
            row_idx += 2

            for k in grand_totals:
                grand_totals[k] += sec_totals[k]

        # Grand Total row on Report sheet
        gt_vals = {
            2: 'Grand Total',
            7: grand_totals['participants'],
            8: grand_totals['male'],
            9: grand_totals['female'],
            14: grand_totals['trainer'],
            15: grand_totals['lunch'],
            16: grand_totals['per_diem'],
            17: grand_totals['transport'],
            18: grand_totals['visa'],
            19: grand_totals['total'],
        }
        for col_i in range(1, len(rep_headers) + 1):
            cell = ws_rep.cell(row=row_idx, column=col_i, value=gt_vals.get(col_i, ''))
            cell.font = bold_font
            cell.fill = gold_fill
            cell.border = border
            if col_i in (7, 8, 9):
                cell.alignment = Alignment(horizontal='center', vertical='center')
            elif 14 <= col_i <= 19:
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal='right', vertical='center')

        ws_rep.freeze_panes = 'A4'

        # =====================================================================
        # SHEET 2: Training & Awareness
        # =====================================================================
        ws_ta = wb.create_sheet(title='Training & Awareness')
        ta_headers = [
            'S.NO', 'Name of employee', 'ID', 'Gender', 'Work Unit',
            'Place of Assignment', 'Job Title', 'Target Group',
            'Title of the Training /Development Area',
            'Date of the Training Training Duration (start-end)',
            'Name of the Provider (If External)', 'Mode of The Delivery',
            'Type of the Program', 'Name of Venue',
            "In House Trainer's Cost", "External Trainer's Cost",
            'Lunch & Refreshment Cost other', 'Perdiem (If any)',
            'Air Ticket', 'Visa & Insurance', 'Total Training Cost', 'Remark',
        ]
        for col_i, h in enumerate(ta_headers, 1):
            cell = ws_ta.cell(row=1, column=col_i, value=h)
            cell.font = header_font
            cell.fill = coffee_fill
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            cell.border = border
        ws_ta.row_dimensions[1].height = 28

        prog_label_map = {k: lbl for k, _sec, lbl in PROGRAM_SECTIONS}
        ta_row = 2
        sno = 1
        for sess, parts in session_rows:
            costs = self._session_cost_breakdown(sess)
            n_parts = max(len(parts), 1)
            in_house_trainer = (costs['trainer'] / n_parts) if sess.delivery_method == 'internal' else 0.0
            ext_trainer = (costs['trainer'] / n_parts) if sess.delivery_method != 'internal' else 0.0
            lunch_per = costs['lunch_venue'] / n_parts
            perdiem_per = costs['per_diem'] / n_parts
            transport_per = costs['transport'] / n_parts
            visa_per = costs['visa'] / n_parts
            total_per = costs['total'] / n_parts

            venue_str = 'Online / LMS' if sess.delivery_method == 'elearning' else (
                'Virtual' if sess.is_virtual else (sess.venue_id.name or ''))
            provider_str = sess.awarded_provider_id.name if sess.awarded_provider_id else ''
            duration_str = self._format_duration_label(sess)
            mode_str = self._delivery_mode_label(sess)
            prog_str = prog_label_map.get(sess.delivery_method, sess.delivery_method)
            course_str = sess.course_id.name or sess.program_name or sess.name

            for p in parts:
                emp = p.employee_id.sudo()
                emp_id_code = getattr(emp, 'employee_identification', False) or emp.identification_id or ''
                gender_str = 'M' if emp.gender == 'male' else ('F' if emp.gender == 'female' else '')
                work_unit_str = p.work_unit_id.name or ''
                dept_str = p.department_id.name or ''
                job_str = p.job_position_id.name or ''
                target_grp = dept_str or job_str

                vals = [
                    sno,
                    emp.name or '',
                    emp_id_code,
                    gender_str,
                    work_unit_str,
                    work_unit_str or dept_str,
                    job_str,
                    target_grp,
                    course_str,
                    duration_str,
                    provider_str,
                    mode_str,
                    prog_str,
                    venue_str,
                    round(in_house_trainer, 2),
                    round(ext_trainer, 2),
                    round(lunch_per, 2),
                    round(perdiem_per, 2),
                    round(transport_per, 2),
                    round(visa_per, 2),
                    round(total_per, 2),
                    '; '.join(costs['notes']),
                ]
                for col_i, val in enumerate(vals, 1):
                    cell = ws_ta.cell(row=ta_row, column=col_i, value=val)
                    cell.font = body_font
                    cell.border = border
                    if col_i in (1, 3, 4):
                        cell.alignment = Alignment(horizontal='center', vertical='center')
                    elif 15 <= col_i <= 21:
                        cell.number_format = '#,##0.00'
                        cell.alignment = Alignment(horizontal='right', vertical='center')
                ta_row += 1
                sno += 1

        ws_ta.freeze_panes = 'A2'

        # =====================================================================
        # SHEET 3: Summary
        # =====================================================================
        ws_sum = wb.create_sheet(title='Summary')
        planned_participants, planned_trainings = self._plan_counts_by_method()
        as_of_date = self.date_to or fields.Date.context_today(self)
        ws_sum['B1'] = as_of_date.strftime('%B %d, %Y')
        ws_sum['B1'].font = title_font

        # Participants Summary Table
        sum_headers_1 = ['Type of L & D Programs', 'Plan', 'Actual Number of Participants']
        for col_i, h in enumerate(sum_headers_1, 2):
            cell = ws_sum.cell(row=2, column=col_i, value=h)
            cell.font = header_font
            cell.fill = coffee_fill
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            cell.border = border

        r_sum = 3
        tot_plan_p = 0
        tot_act_p = 0
        for dm_key in ('internal', 'local_external', 'elearning', 'international'):
            p_val = planned_participants[dm_key]
            a_val = summary_actual_participants[dm_key]
            tot_plan_p += p_val
            tot_act_p += a_val
            for col_i, val in ((2, SUMMARY_LABELS[dm_key]), (3, p_val), (4, a_val)):
                cell = ws_sum.cell(row=r_sum, column=col_i, value=val)
                cell.font = body_font
                cell.border = border
                if col_i in (3, 4):
                    cell.alignment = Alignment(horizontal='right', vertical='center')
            r_sum += 1
        for col_i, val in ((2, 'Total'), (3, tot_plan_p), (4, tot_act_p)):
            cell = ws_sum.cell(row=r_sum, column=col_i, value=val)
            cell.font = bold_font
            cell.fill = gold_fill
            cell.border = border
            if col_i in (3, 4):
                cell.alignment = Alignment(horizontal='right', vertical='center')

        # Number of Trainings Table
        r_sum += 2
        sum_headers_2 = ['Type of L & D Programs', 'Plan', 'Number of Trainings']
        for col_i, h in enumerate(sum_headers_2, 2):
            cell = ws_sum.cell(row=r_sum, column=col_i, value=h)
            cell.font = header_font
            cell.fill = coffee_fill
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            cell.border = border
        r_sum += 1
        tot_plan_t = 0
        tot_act_t = 0
        for dm_key in ('internal', 'local_external', 'elearning', 'international'):
            p_val = planned_trainings[dm_key]
            a_val = summary_actual_sessions[dm_key]
            tot_plan_t += p_val
            tot_act_t += a_val
            for col_i, val in ((2, SUMMARY_LABELS[dm_key]), (3, p_val), (4, a_val)):
                cell = ws_sum.cell(row=r_sum, column=col_i, value=val)
                cell.font = body_font
                cell.border = border
                if col_i in (3, 4):
                    cell.alignment = Alignment(horizontal='right', vertical='center')
            r_sum += 1
        for col_i, val in ((2, 'Total'), (3, tot_plan_t), (4, tot_act_t)):
            cell = ws_sum.cell(row=r_sum, column=col_i, value=val)
            cell.font = bold_font
            cell.fill = gold_fill
            cell.border = border
            if col_i in (3, 4):
                cell.alignment = Alignment(horizontal='right', vertical='center')

        # Auto-fit column widths across all 3 sheets
        for ws in (ws_rep, ws_ta, ws_sum):
            for col in ws.columns:
                max_len = 0
                col_letter = get_column_letter(col[0].column)
                for cell in col:
                    val_str = str(cell.value or '')
                    if len(val_str) > max_len:
                        max_len = len(val_str)
                ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 42)

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        safe_title = ''.join(ch if ch.isalnum() or ch in (' ', '-', '_') else '_' for ch in (self.report_title or 'EDS_Report')).strip()
        filename = '%s.xlsx' % (safe_title.replace(' ', '_'))
        return buf.read(), filename
