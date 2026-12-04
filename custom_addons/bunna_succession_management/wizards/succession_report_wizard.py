# -*- coding: utf-8 -*-
import io
import os
import base64
from datetime import datetime, date, timedelta
import calendar
from odoo import models, fields, api, _
from odoo.exceptions import UserError

try:
    import xlsxwriter
except ImportError:
    xlsxwriter = None


class SuccessionReportWizard(models.TransientModel):
    """Excel Report Generation Wizard for PPDD Succession Management."""
    _name = 'succession.report.wizard'
    _description = 'Succession Management Excel Report Generator'

    report_type = fields.Selection([
        ('consolidated', 'All-in-One Succession Report (5 Tabs: Positions, Assessments, Readiness, Pool, Dev Plans)'),
        ('job_position', '1. By Job Position Report'),
        ('assessment', '2. Candidate Assessment Report (Scores, PMS & Results)'),
        ('readiness', '3. Candidate Readiness Report (Readiness Levels & Grade Gap)'),
        ('selected_pool', '4. Selected Report (SPMC Approved Talent Pool)'),
        ('dev_plan', '5. Successor Development Plans Report (All Statuses)'),
    ], string='Report Type', default='consolidated', required=True)

    plan_state_filter = fields.Selection([
        ('all', 'All Statuses'),
        ('draft', 'Draft'),
        ('submitted', 'Submitted for Review'),
        ('active', 'In Progress'),
        ('extended', 'Extended'),
        ('extension_pending', 'Extension Pending'),
        ('completed', 'Completed'),
        ('completed_ahead', 'Completed Ahead of Schedule'),
        ('cancelled', 'Cancelled'),
    ], string='Development Plan', default='all',
       help='Filter development plans by specific status or include all statuses.')

    date_range = fields.Selection([
        ('all', 'All Dates'),
        ('this_week', 'This Week'),
        ('this_month', 'This Month'),
        ('this_year', 'This Year'),
        ('custom', 'Custom Date Range'),
    ], string='Date Filter', default='all',
       help='Filter records by standard calendar periods or a custom date range.')

    date_from = fields.Date(string='Date From')
    date_to = fields.Date(string='Date To')

    date_filter_by = fields.Selection([
        ('start_date', 'Plan Start Date'),
        ('end_date', 'Plan End Date'),
        ('actual_completion_date', 'Actual Completion Date'),
        ('create_date', 'Creation Date'),
    ], string='Filter By Date Field', default='start_date',
       help='Field used for date range filtering in development plans.')

    department_id = fields.Many2one(
        'hr.department', string='Department',
        help='Filter by specific department (leave empty for all departments).')

    critical_position_id = fields.Many2one(
        'succession.critical.position', string='Critical Position',
        domain="[('active', '=', True), ('state', 'in', ['approved', 'placed'])]",
        help='Filter by a specific critical job position.')

    risk_level_id = fields.Many2one(
        'succession.risk.level', string='Risk Level',
        help='Filter positions by risk level (e.g., High, Medium, Low).')

    readiness_level_id = fields.Many2one(
        'succession.readiness.level', string='Readiness Level',
        help='Filter candidates by readiness level (e.g., Ready Now, Ready in 1-2 Years).')

    include_draft_positions = fields.Boolean(
        string='Include Draft Positions', default=False)

    file_data = fields.Binary(string='Generated File', readonly=True)
    file_name = fields.Char(string='File Name', readonly=True)

    @api.onchange('date_range')
    def _onchange_date_range(self):
        """Auto-populate Date From and Date To when standard date range is selected."""
        today = fields.Date.today()
        if self.date_range == 'this_week':
            start_date = today - timedelta(days=today.weekday())
            end_date = start_date + timedelta(days=6)
            self.date_from = start_date
            self.date_to = end_date
        elif self.date_range == 'this_month':
            self.date_from = today.replace(day=1)
            _, last_day = calendar.monthrange(today.year, today.month)
            self.date_to = today.replace(day=last_day)
        elif self.date_range == 'this_year':
            self.date_from = date(today.year, 1, 1)
            self.date_to = date(today.year, 12, 31)
        elif self.date_range == 'all':
            self.date_from = False
            self.date_to = False

    @api.onchange('department_id')
    def _onchange_department_id(self):
        """Dynamically filter Critical Positions when Department is selected."""
        domain = [('active', '=', True), ('state', 'in', ['approved', 'placed'])]
        if self.department_id:
            # If current critical position doesn't belong to this department, clear it
            if self.critical_position_id and self.critical_position_id.department_id != self.department_id:
                self.critical_position_id = False
            domain.append(('department_id', '=', self.department_id.id))
        return {'domain': {'critical_position_id': domain}}

    def web_read(self, specification):
        return super(SuccessionReportWizard, self.sudo()).web_read(specification)

    def read(self, fields=None, load='_classic_read'):
        return super(SuccessionReportWizard, self.sudo()).read(fields=fields, load=load)

    def _get_logo_path(self):
        """Locate Bunna Bank official logo on disk."""
        candidate_paths = [
            os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'custom_recruitment', 'static', 'src', 'img', 'bunna_bank_official_logo.png')),
            os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'competency_management', 'static', 'src', 'img', 'bunna_bank_official_logo.png')),
            '/mnt/extra-addons/custom_recruitment/static/src/img/bunna_bank_official_logo.png',
            '/mnt/extra-addons/competency_management/static/src/img/bunna_bank_official_logo.png',
        ]
        for path in candidate_paths:
            if os.path.exists(path):
                return path
        return False

    def _setup_worksheet_print(self, worksheet, title):
        """Configure page margins, header/footer, and print scaling."""
        worksheet.set_landscape()
        worksheet.set_paper(9)  # A4
        worksheet.fit_to_pages(1, 0)  # Fit all columns to 1 page wide
        worksheet.set_margins(left=0.4, right=0.4, top=0.6, bottom=0.6)
        worksheet.set_header('&C&12&"Arial,Bold"BUNNA BANK S.C.&R&D')
        worksheet.set_footer('&LConfidential - PPDD Succession Management&RPage &P of &N')

    def _write_common_header(self, workbook, worksheet, report_title, col_widths=None):
        """Writes corporate Bunna Bank header banner and export metadata with logo placed on top."""
        if not col_widths:
            col_widths = [5, 24, 20, 20, 24, 20, 14, 18, 12, 14, 14, 16, 20, 18]
        last_col_idx = len(col_widths) - 1

        # Calculate horizontal center position across report columns for logo
        col_widths_px = [int(w * 7.5 + 5) for w in col_widths]
        total_px = sum(col_widths_px)
        center_px = total_px / 2.0
        img_w, img_h = 75, 74
        logo_left_px = max(0, center_px - (img_w / 2.0))

        cum_px = 0
        anchor_col = 0
        x_offset = 0
        for idx, c_px in enumerate(col_widths_px):
            if cum_px + c_px > logo_left_px:
                anchor_col = idx
                x_offset = int(logo_left_px - cum_px)
                break
            cum_px += c_px

        # Reserve top rows for the logo
        worksheet.set_row(0, 12)
        worksheet.set_row(1, 48)
        worksheet.set_row(2, 12)

        logo_path = self._get_logo_path()
        if logo_path and os.path.exists(logo_path):
            try:
                worksheet.insert_image(0, anchor_col, logo_path, {
                    'x_offset': x_offset,
                    'y_offset': 4,
                    'x_scale': img_w / 151.0,
                    'y_scale': img_h / 148.0,
                    'positioning': 1,
                })
            except Exception:
                pass

        # Corporate Header Formats (Centered)
        title_fmt = workbook.add_format({
            'bold': True, 'font_name': 'Arial', 'font_size': 13,
            'font_color': '#541718', 'align': 'center', 'valign': 'vcenter'
        })
        subtitle_fmt = workbook.add_format({
            'bold': True, 'font_name': 'Arial', 'font_size': 11,
            'font_color': '#1F4E79', 'align': 'center', 'valign': 'vcenter'
        })
        meta_fmt = workbook.add_format({
            'italic': True, 'font_name': 'Arial', 'font_size': 9,
            'font_color': '#555555', 'align': 'center', 'valign': 'vcenter'
        })

        # Row 3: Bank Title
        worksheet.set_row(3, 22)
        worksheet.merge_range(3, 0, 3, last_col_idx, 'BUNNA BANK S.C. — PEOPLE & PERFORMANCE DEVELOPMENT DIRECTORATE (PPDD)', title_fmt)

        # Row 4: Report Subtitle
        worksheet.set_row(4, 18)
        worksheet.merge_range(4, 0, 4, last_col_idx, report_title, subtitle_fmt)

        # Row 5: Metadata line
        dept_str = self.department_id.name if self.department_id else 'All Departments'
        pos_str = self.critical_position_id.job_id.name if self.critical_position_id else 'All Critical Positions'
        user_name = self.env.user.name or 'PPDD'
        now_str = fields.Datetime.now().strftime('%d-%b-%Y %H:%M')
        meta_line = f"Scope: {dept_str} | Position Filter: {pos_str} | Exported By: {user_name} on {now_str}"
        worksheet.set_row(5, 16)
        worksheet.merge_range(5, 0, 5, last_col_idx, meta_line, meta_fmt)

        # Row 6: Spacing
        worksheet.set_row(6, 10)

        # Header row will be at row 7 (0-indexed)
        worksheet.repeat_rows(7)
        return 7

    def action_export_xlsx(self):
        """Primary action: build and return the requested Excel file."""
        if not xlsxwriter:
            raise UserError(_("The Python library 'xlsxwriter' is required. Please install it on the server."))

        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})

        # Formats dictionary
        fmt = {
            'th': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 10,
                'font_color': '#FFFFFF', 'bg_color': '#541718',
                'align': 'center', 'valign': 'vcenter', 'border': 1, 'text_wrap': True
            }),
            'left': workbook.add_format({
                'font_name': 'Arial', 'font_size': 9,
                'align': 'left', 'valign': 'vcenter', 'border': 1
            }),
            'left_bold': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'left', 'valign': 'vcenter', 'border': 1
            }),
            'center': workbook.add_format({
                'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1
            }),
            'num': workbook.add_format({
                'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1, 'num_format': '#,##0'
            }),
            'float': workbook.add_format({
                'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1, 'num_format': '0.0'
            }),
            'pct': workbook.add_format({
                'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1, 'num_format': '0.0%'
            }),
            'date': workbook.add_format({
                'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1, 'num_format': 'yyyy-mm-dd'
            }),
            'badge_green': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1,
                'bg_color': '#E2F0D9', 'font_color': '#385723'
            }),
            'badge_blue': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1,
                'bg_color': '#D9E1F2', 'font_color': '#1F4E79'
            }),
            'badge_amber': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1,
                'bg_color': '#FFF2CC', 'font_color': '#7F6000'
            }),
            'badge_red': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter', 'border': 1,
                'bg_color': '#FCE4D6', 'font_color': '#C00000'
            }),
            'summary_lbl': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'right', 'valign': 'vcenter',
                'bg_color': '#F2F2F2', 'top': 1, 'bottom': 6
            }),
            'summary_num': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter',
                'bg_color': '#F2F2F2', 'top': 1, 'bottom': 6, 'num_format': '#,##0'
            }),
            'summary_float': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter',
                'bg_color': '#F2F2F2', 'top': 1, 'bottom': 6, 'num_format': '0.0'
            }),
            'summary_pct': workbook.add_format({
                'bold': True, 'font_name': 'Arial', 'font_size': 9,
                'align': 'center', 'valign': 'vcenter',
                'bg_color': '#F2F2F2', 'top': 1, 'bottom': 6, 'num_format': '0.0%'
            }),
        }

        # Generate selected sheets
        if self.report_type in ('consolidated', 'job_position'):
            self._render_job_position_sheet(workbook, fmt)

        if self.report_type in ('consolidated', 'assessment'):
            self._render_assessment_sheet(workbook, fmt)

        if self.report_type in ('consolidated', 'readiness'):
            self._render_readiness_sheet(workbook, fmt)

        if self.report_type in ('consolidated', 'selected_pool'):
            self._render_selected_pool_sheet(workbook, fmt)

        if self.report_type in ('consolidated', 'dev_plan'):
            self._render_dev_plan_sheet(workbook, fmt)

        workbook.close()
        output.seek(0)
        file_bytes = output.getvalue()

        # Build clean filename
        now_date = fields.Date.today().strftime('%Y_%m_%d')
        if self.report_type == 'job_position':
            filename = f"Succession_Job_Positions_Report_{now_date}.xlsx"
        elif self.report_type == 'assessment':
            filename = f"Succession_Assessment_Report_{now_date}.xlsx"
        elif self.report_type == 'readiness':
            filename = f"Succession_Readiness_Report_{now_date}.xlsx"
        elif self.report_type == 'selected_pool':
            filename = f"Succession_Selected_Talent_Pool_Report_{now_date}.xlsx"
        elif self.report_type == 'dev_plan':
            filename = f"Succession_Development_Plans_Report_{now_date}.xlsx"
        else:
            filename = f"Succession_Management_Consolidated_Report_{now_date}.xlsx"

        attachment = self.env['ir.attachment'].sudo().create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(file_bytes),
            'res_model': self._name,
            'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })

        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }

    # =========================================================================
    # TAB 1: BY JOB POSITION REPORT
    # =========================================================================
    def _render_job_position_sheet(self, workbook, fmt):
        worksheet = workbook.add_worksheet('Job Positions')
        self._setup_worksheet_print(worksheet, 'Job Positions Report')

        headers = [
            ('No.', 5),
            ('Job Position', 30),
            ('Department', 24),
            ('Work Unit', 20),
            ('Current Incumbent', 24),
            ('Criticality Reason', 24),
            ('Risk Level', 14),
            ('Target Timeframe', 18),
            ('Ready Now', 12),
            ('Ready 1-2 Yrs', 14),
            ('Ready 3-5 Yrs', 14),
            ('Total Talent Pool', 16),
            ('Talent Pool Health', 22),
            ('Position Status', 18),
        ]
        header_row = self._write_common_header(workbook, worksheet, 'Critical Positions Succession Report', col_widths=[h[1] for h in headers])

        # Set column widths & write header
        worksheet.set_row(header_row, 26)
        for col_idx, (col_name, col_width) in enumerate(headers):
            worksheet.set_column(col_idx, col_idx, col_width)
            worksheet.write(header_row, col_idx, col_name, fmt['th'])

        # Data query: Active approved/placed positions
        domain = [('active', '=', True)]
        if hasattr(self, 'include_draft_positions') and not self.include_draft_positions:
            domain.append(('state', 'in', ['approved', 'placed']))
        elif not hasattr(self, 'include_draft_positions'):
            domain.append(('state', 'in', ['approved', 'placed']))
        if self.department_id:
            domain.append(('department_id', '=', self.department_id.id))
        if self.critical_position_id:
            domain.append(('id', '=', self.critical_position_id.id))
        if self.risk_level_id:
            domain.append(('risk_level_id', '=', self.risk_level_id.id))

        positions = self.env['succession.critical.position'].sudo().search(domain, order='department_id, job_id')

        row_idx = header_row + 1
        bench_health_dict = dict(positions._fields['bench_health'].selection) if 'bench_health' in positions._fields else {}
        state_dict = dict(positions._fields['state'].selection) if 'state' in positions._fields else {}

        for i, pos in enumerate(positions, start=1):
            worksheet.set_row(row_idx, 20)
            worksheet.write(row_idx, 0, i, fmt['center'])
            worksheet.write(row_idx, 1, pos.job_id.name or '', fmt['left_bold'])
            worksheet.write(row_idx, 2, pos.department_id.name or '', fmt['left'])
            worksheet.write(row_idx, 3, pos.work_unit_id.name or '', fmt['left'])
            worksheet.write(row_idx, 4, pos.current_incumbent_id.name or 'Vacant', fmt['left'])
            worksheet.write(row_idx, 5, pos.criticality_category_id.name or '', fmt['left'])
            worksheet.write(row_idx, 6, pos.risk_level_id.name or '', fmt['center'])
            worksheet.write(row_idx, 7, pos.vacancy_timeframe_id.name or '', fmt['center'])

            worksheet.write(row_idx, 8, pos.ready_now_count or 0, fmt['num'])
            worksheet.write(row_idx, 9, pos.ready_1_2_yrs_count or 0, fmt['num'])
            worksheet.write(row_idx, 10, pos.ready_3_5_yrs_count or 0, fmt['num'])
            worksheet.write(row_idx, 11, pos.total_bench_count or 0, fmt['num'])

            # Talent pool health format
            health_code = pos.bench_health or ''
            health_text = bench_health_dict.get(health_code, health_code)
            if health_code == 'strong':
                health_fmt = fmt['badge_green']
            elif health_code == 'adequate':
                health_fmt = fmt['badge_blue']
            elif health_code == 'at_risk':
                health_fmt = fmt['badge_amber']
            elif health_code == 'critical':
                health_fmt = fmt['badge_red']
            else:
                health_fmt = fmt['center']
            worksheet.write(row_idx, 12, health_text, health_fmt)

            worksheet.write(row_idx, 13, state_dict.get(pos.state, pos.state or ''), fmt['center'])
            row_idx += 1

        # Summary Row
        if len(positions) > 0:
            worksheet.set_row(row_idx, 22)
            worksheet.merge_range(row_idx, 0, row_idx, 7, f'Total Positions: {len(positions)}', fmt['summary_lbl'])
            start_num = header_row + 2
            end_num = row_idx
            worksheet.write_formula(row_idx, 8, f'=SUM(I{start_num}:I{end_num})', fmt['summary_num'])
            worksheet.write_formula(row_idx, 9, f'=SUM(J{start_num}:J{end_num})', fmt['summary_num'])
            worksheet.write_formula(row_idx, 10, f'=SUM(K{start_num}:K{end_num})', fmt['summary_num'])
            worksheet.write_formula(row_idx, 11, f'=SUM(L{start_num}:L{end_num})', fmt['summary_num'])
            worksheet.write(row_idx, 12, '', fmt['summary_lbl'])
            worksheet.write(row_idx, 13, '', fmt['summary_lbl'])

    # =========================================================================
    # TAB 2: CANDIDATE ASSESSMENT REPORT
    # =========================================================================
    def _render_assessment_sheet(self, workbook, fmt):
        worksheet = workbook.add_worksheet('Assessments')
        self._setup_worksheet_print(worksheet, 'Candidate Assessment Report')

        headers = [
            ('No.', 5),
            ('Target Critical Position', 28),
            ('Candidate Name', 24),
            ('Current Position', 24),
            ('Department', 22),
            ('Latest PMS Score', 16),
            ('Competency Match', 18),
            ('Assessment Score', 16),
            ('Result', 14),
            ('Evaluation Status', 16),
            ('Readiness Level', 22),
            ('State', 16),
        ]
        header_row = self._write_common_header(workbook, worksheet, 'Candidate Evaluation Scores & Assessment Results', col_widths=[h[1] for h in headers])

        worksheet.set_row(header_row, 26)
        for col_idx, (col_name, col_width) in enumerate(headers):
            worksheet.set_column(col_idx, col_idx, col_width)
            worksheet.write(header_row, col_idx, col_name, fmt['th'])

        domain = [
            ('critical_position_id.active', '=', True),
            ('critical_position_id.state', 'in', ['approved', 'placed']),
        ]
        if self.department_id:
            domain.append(('department_id', '=', self.department_id.id))
        if self.critical_position_id:
            domain.append(('critical_position_id', '=', self.critical_position_id.id))
        if self.readiness_level_id:
            domain.append(('readiness_level_id', '=', self.readiness_level_id.id))

        candidates = self.env['succession.candidate'].sudo().search(domain, order='critical_position_id, final_assessment_score desc')

        row_idx = header_row + 1
        res_dict = dict(candidates._fields['assessment_result'].selection) if 'assessment_result' in candidates._fields else {}
        stat_dict = dict(candidates._fields['assessment_status'].selection) if 'assessment_status' in candidates._fields else {}
        state_dict = dict(candidates._fields['state'].selection) if 'state' in candidates._fields else {}

        for i, c in enumerate(candidates, start=1):
            worksheet.set_row(row_idx, 20)
            worksheet.write(row_idx, 0, i, fmt['center'])
            worksheet.write(row_idx, 1, c.critical_position_id.job_id.name or '', fmt['left_bold'])
            worksheet.write(row_idx, 2, c.employee_id.name or '', fmt['left'])
            worksheet.write(row_idx, 3, c.job_id.name or '', fmt['left'])
            worksheet.write(row_idx, 4, c.department_id.name or '', fmt['left'])
            worksheet.write(row_idx, 5, c.latest_pms_score or 0.0, fmt['float'])

            match_pct = (c.competency_match_percent or 0.0) / 100.0
            worksheet.write(row_idx, 6, match_pct, fmt['pct'])

            worksheet.write(row_idx, 7, c.final_assessment_score or 0.0, fmt['float'])

            # Assessment Result Badge
            res_val = c.assessment_result or ''
            res_label = res_dict.get(res_val, res_val.capitalize() if res_val else 'Pending')
            if res_val == 'pass':
                res_fmt = fmt['badge_green']
            elif res_val == 'fail':
                res_fmt = fmt['badge_red']
            elif res_val == 'waived':
                res_fmt = fmt['badge_blue']
            else:
                res_fmt = fmt['center']
            worksheet.write(row_idx, 8, res_label, res_fmt)

            worksheet.write(row_idx, 9, stat_dict.get(c.assessment_status, c.assessment_status or ''), fmt['center'])
            worksheet.write(row_idx, 10, c.readiness_level_id.name or '', fmt['center'])
            worksheet.write(row_idx, 11, state_dict.get(c.state, c.state or ''), fmt['center'])
            row_idx += 1

        # Summary Row
        if len(candidates) > 0:
            worksheet.set_row(row_idx, 22)
            worksheet.merge_range(row_idx, 0, row_idx, 4, f'Total Candidates Evaluated: {len(candidates)}', fmt['summary_lbl'])
            start_num = header_row + 2
            end_num = row_idx
            worksheet.write_formula(row_idx, 5, f'=AVERAGE(F{start_num}:F{end_num})', fmt['summary_float'])
            worksheet.write_formula(row_idx, 6, f'=AVERAGE(G{start_num}:G{end_num})', fmt['summary_pct'])
            worksheet.write_formula(row_idx, 7, f'=AVERAGE(H{start_num}:H{end_num})', fmt['summary_float'])
            worksheet.write_formula(row_idx, 8, f'=COUNTIF(I{start_num}:I{end_num}, "Pass")', fmt['summary_num'])
            worksheet.write(row_idx, 9, '', fmt['summary_lbl'])
            worksheet.write(row_idx, 10, '', fmt['summary_lbl'])
            worksheet.write(row_idx, 11, '', fmt['summary_lbl'])

    # =========================================================================
    # TAB 3: CANDIDATE READINESS REPORT
    # =========================================================================
    def _render_readiness_sheet(self, workbook, fmt):
        worksheet = workbook.add_worksheet('Readiness')
        self._setup_worksheet_print(worksheet, 'Candidate Readiness Report')

        headers = [
            ('No.', 5),
            ('Target Critical Position', 28),
            ('Candidate Name', 24),
            ('Current Position', 24),
            ('Department', 22),
            ('Current Grade', 14),
            ('Target Grade', 14),
            ('Grade Gap', 12),
            ('Readiness Level', 22),
            ('Target Readiness Date', 20),
            ('Active IDP', 14),
            ('IDP Progress', 14),
            ('Pipeline State', 16),
        ]
        header_row = self._write_common_header(workbook, worksheet, 'Talent Pool Readiness & Development Timeline', col_widths=[h[1] for h in headers])

        worksheet.set_row(header_row, 26)
        for col_idx, (col_name, col_width) in enumerate(headers):
            worksheet.set_column(col_idx, col_idx, col_width)
            worksheet.write(header_row, col_idx, col_name, fmt['th'])

        domain = [
            ('critical_position_id.active', '=', True),
            ('critical_position_id.state', 'in', ['approved', 'placed']),
            ('assessment_result', '=', 'pass'),
            ('state', '=', 'approved'),
            ('readiness_level_id', '!=', False),
        ]
        if self.department_id:
            domain.append(('department_id', '=', self.department_id.id))
        if self.critical_position_id:
            domain.append(('critical_position_id', '=', self.critical_position_id.id))
        if self.readiness_level_id:
            domain.append(('readiness_level_id', '=', self.readiness_level_id.id))

        candidates = self.env['succession.candidate'].sudo().search(domain, order='critical_position_id, readiness_level_id')

        row_idx = header_row + 1
        state_dict = dict(candidates._fields['state'].selection) if 'state' in candidates._fields else {}

        for i, c in enumerate(candidates, start=1):
            worksheet.set_row(row_idx, 20)
            worksheet.write(row_idx, 0, i, fmt['center'])
            worksheet.write(row_idx, 1, c.critical_position_id.job_id.name or '', fmt['left_bold'])
            worksheet.write(row_idx, 2, c.employee_id.name or '', fmt['left'])
            worksheet.write(row_idx, 3, c.job_id.name or '', fmt['left'])
            worksheet.write(row_idx, 4, c.department_id.name or '', fmt['left'])

            worksheet.write(row_idx, 5, c.current_grade_display or '', fmt['center'])
            worksheet.write(row_idx, 6, c.target_grade_display or '', fmt['center'])
            worksheet.write(row_idx, 7, c.grade_gap or 0, fmt['num'])

            # Readiness level badge
            lvl_name = c.readiness_level_id.name or ''
            if c.readiness_level_id.is_ready_for_deployment or 'Now' in lvl_name:
                lvl_fmt = fmt['badge_green']
            elif '1-2' in lvl_name:
                lvl_fmt = fmt['badge_blue']
            elif '3-5' in lvl_name:
                lvl_fmt = fmt['badge_amber']
            else:
                lvl_fmt = fmt['center']
            worksheet.write(row_idx, 8, lvl_name, lvl_fmt)

            target_date_str = c.target_readiness_display or (c.target_readiness_date.strftime('%Y-%m-%d') if c.target_readiness_date else '')
            worksheet.write(row_idx, 9, target_date_str, fmt['center'])

            worksheet.write(row_idx, 10, 'Yes' if c.active_idp_id else 'No', fmt['center'])
            idp_progress_pct = (c.active_idp_progress or 0) / 100.0
            worksheet.write(row_idx, 11, idp_progress_pct, fmt['pct'])

            worksheet.write(row_idx, 12, state_dict.get(c.state, c.state or ''), fmt['center'])
            row_idx += 1

        # Summary Row
        if len(candidates) > 0:
            worksheet.set_row(row_idx, 22)
            worksheet.merge_range(row_idx, 0, row_idx, 6, f'Total Pool Successors: {len(candidates)}', fmt['summary_lbl'])
            start_num = header_row + 2
            end_num = row_idx
            worksheet.write_formula(row_idx, 7, f'=AVERAGE(H{start_num}:H{end_num})', fmt['summary_float'])
            worksheet.write(row_idx, 8, '', fmt['summary_lbl'])
            worksheet.write(row_idx, 9, '', fmt['summary_lbl'])
            worksheet.write(row_idx, 10, '', fmt['summary_lbl'])
            worksheet.write_formula(row_idx, 11, f'=AVERAGE(L{start_num}:L{end_num})', fmt['summary_pct'])
            worksheet.write(row_idx, 12, '', fmt['summary_lbl'])

    # =========================================================================
    # TAB 4: SELECTED REPORT (APPROVED TALENT POOL)
    # =========================================================================
    def _render_selected_pool_sheet(self, workbook, fmt):
        worksheet = workbook.add_worksheet('Selected Pool')
        self._setup_worksheet_print(worksheet, 'Selected Talent Pool Report')

        headers = [
            ('No.', 5),
            ('Target Critical Position', 28),
            ('Approved Candidate Name', 24),
            ('Current Job Position', 24),
            ('Department', 22),
            ('Assessment Score', 16),
            ('Readiness Level', 22),
            ('Target Readiness Date', 20),
            ('IDP Progress', 14),
            ('SPMC Approved Date', 18),
            ('Approved By', 20),
            ('Deployment Status', 20),
        ]
        header_row = self._write_common_header(workbook, worksheet, 'Selected Successors (SPMC Approved Talent Pool)', col_widths=[h[1] for h in headers])

        worksheet.set_row(header_row, 26)
        for col_idx, (col_name, col_width) in enumerate(headers):
            worksheet.set_column(col_idx, col_idx, col_width)
            worksheet.write(header_row, col_idx, col_name, fmt['th'])

        domain = [
            ('critical_position_id.active', '=', True),
            ('critical_position_id.state', 'in', ['approved', 'placed']),
            ('assessment_result', '=', 'pass'),
            ('state', '=', 'approved'),
        ]
        if self.department_id:
            domain.append(('department_id', '=', self.department_id.id))
        if self.critical_position_id:
            domain.append(('critical_position_id', '=', self.critical_position_id.id))
        if self.readiness_level_id:
            domain.append(('readiness_level_id', '=', self.readiness_level_id.id))

        candidates = self.env['succession.candidate'].sudo().search(domain, order='critical_position_id, approval_date desc')

        row_idx = header_row + 1
        state_dict = dict(candidates._fields['state'].selection) if 'state' in candidates._fields else {}

        for i, c in enumerate(candidates, start=1):
            worksheet.set_row(row_idx, 20)
            worksheet.write(row_idx, 0, i, fmt['center'])
            worksheet.write(row_idx, 1, c.critical_position_id.job_id.name or '', fmt['left_bold'])
            worksheet.write(row_idx, 2, c.employee_id.name or '', fmt['left'])
            worksheet.write(row_idx, 3, c.job_id.name or '', fmt['left'])
            worksheet.write(row_idx, 4, c.department_id.name or '', fmt['left'])
            worksheet.write(row_idx, 5, c.final_assessment_score or 0.0, fmt['float'])

            lvl_name = c.readiness_level_id.name or ''
            if c.readiness_level_id.is_ready_for_deployment or 'Now' in lvl_name:
                lvl_fmt = fmt['badge_green']
            else:
                lvl_fmt = fmt['center']
            worksheet.write(row_idx, 6, lvl_name, lvl_fmt)

            target_date_str = c.target_readiness_display or (c.target_readiness_date.strftime('%Y-%m-%d') if c.target_readiness_date else '')
            worksheet.write(row_idx, 7, target_date_str, fmt['center'])

            idp_progress_pct = (c.active_idp_progress or 0) / 100.0
            worksheet.write(row_idx, 8, idp_progress_pct, fmt['pct'])

            appr_date_str = c.approval_date.strftime('%Y-%m-%d') if c.approval_date else ''
            worksheet.write(row_idx, 9, appr_date_str, fmt['center'])
            worksheet.write(row_idx, 10, c.approved_by_id.name or '', fmt['left'])

            dep_status = state_dict.get(c.state, c.state or '')
            if c.state == 'placed':
                dep_fmt = fmt['badge_blue']
            elif c.state == 'approved':
                dep_fmt = fmt['badge_green']
            else:
                dep_fmt = fmt['badge_amber']
            worksheet.write(row_idx, 11, dep_status, dep_fmt)
            row_idx += 1

        # Summary Row
        if len(candidates) > 0:
            worksheet.set_row(row_idx, 22)
            worksheet.merge_range(row_idx, 0, row_idx, 4, f'Total Selected Successors: {len(candidates)}', fmt['summary_lbl'])
            start_num = header_row + 2
            end_num = row_idx
            worksheet.write_formula(row_idx, 5, f'=AVERAGE(F{start_num}:F{end_num})', fmt['summary_float'])
            worksheet.write(row_idx, 6, '', fmt['summary_lbl'])
            worksheet.write(row_idx, 7, '', fmt['summary_lbl'])
            worksheet.write_formula(row_idx, 8, f'=AVERAGE(I{start_num}:I{end_num})', fmt['summary_pct'])
            worksheet.write(row_idx, 9, '', fmt['summary_lbl'])
            worksheet.write(row_idx, 10, '', fmt['summary_lbl'])
            worksheet.write(row_idx, 11, '', fmt['summary_lbl'])

    def _render_dev_plan_sheet(self, workbook, fmt):
        worksheet = workbook.add_worksheet('Development Plans')
        self._setup_worksheet_print(worksheet, 'Successor Development Plans Report')

        headers = [
            ('No.', 5),
            ('Plan Reference', 16),
            ('Employee Name', 24),
            ('Target Critical Position', 28),
            ('Department', 22),
            ('Assigned Mentor / Evaluator', 24),
            ('Start Date', 14),
            ('End Date', 14),
            ('Completion Date', 16),
            ('Urgency Level', 16),
            ('Target Readiness', 20),
            ('Overall Progress', 16),
            ('Total Activities', 15),
            ('Days Ahead', 12),
            ('Plan Status', 22),
        ]
        header_row = self._write_common_header(workbook, worksheet, 'Successor Development Plans Report (All Statuses)', col_widths=[h[1] for h in headers])

        worksheet.set_row(header_row, 26)
        for col_idx, (col_name, col_width) in enumerate(headers):
            worksheet.set_column(col_idx, col_idx, col_width)
            worksheet.write(header_row, col_idx, col_name, fmt['th'])

        domain = []
        if self.department_id:
            domain.append(('department_id', '=', self.department_id.id))
        if self.critical_position_id:
            domain.append(('critical_position_id', '=', self.critical_position_id.id))
        if self.readiness_level_id:
            domain.append(('target_readiness_level_id', '=', self.readiness_level_id.id))
        if self.plan_state_filter and self.plan_state_filter != 'all':
            domain.append(('state', '=', self.plan_state_filter))

        # Apply Date Range Filtering
        dt_field = self.date_filter_by or 'start_date'
        if self.date_from:
            if dt_field == 'create_date':
                domain.append((dt_field, '>=', datetime.combine(self.date_from, datetime.min.time())))
            else:
                domain.append((dt_field, '>=', self.date_from))
        if self.date_to:
            if dt_field == 'create_date':
                domain.append((dt_field, '<=', datetime.combine(self.date_to, datetime.max.time())))
            else:
                domain.append((dt_field, '<=', self.date_to))

        plans = self.env['succession.development.plan'].sudo().search(domain, order='create_date desc, id desc')

        row_idx = header_row + 1
        state_dict = dict(plans._fields['state'].selection) if 'state' in plans._fields else {}

        for i, p in enumerate(plans, start=1):
            worksheet.set_row(row_idx, 20)
            worksheet.write(row_idx, 0, i, fmt['center'])
            worksheet.write(row_idx, 1, p.name or '', fmt['left_bold'])
            worksheet.write(row_idx, 2, p.employee_id.name or '', fmt['left'])
            worksheet.write(row_idx, 3, p.critical_position_id.display_name or '', fmt['left'])
            worksheet.write(row_idx, 4, p.department_id.name or '', fmt['left'])
            worksheet.write(row_idx, 5, p.evaluating_manager_id.name or '', fmt['left'])
            worksheet.write(row_idx, 6, p.start_date.strftime('%Y-%m-%d') if p.start_date else '', fmt['date'])
            worksheet.write(row_idx, 7, p.end_date.strftime('%Y-%m-%d') if p.end_date else '', fmt['date'])
            worksheet.write(row_idx, 8, p.actual_completion_date.strftime('%Y-%m-%d') if p.actual_completion_date else '', fmt['date'])
            worksheet.write(row_idx, 9, p.urgency_level_id.name or '', fmt['center'])
            worksheet.write(row_idx, 10, p.target_readiness_level_id.name or '', fmt['center'])

            prog_pct = (p.overall_progress or 0) / 100.0
            worksheet.write(row_idx, 11, prog_pct, fmt['pct'])
            worksheet.write(row_idx, 12, p.activity_count or 0, fmt['num'])
            worksheet.write(row_idx, 13, p.days_ahead or 0, fmt['num'])

            status_str = state_dict.get(p.state, p.state or '')
            if p.state in ('completed', 'completed_ahead'):
                st_fmt = fmt['badge_green']
            elif p.state == 'active':
                st_fmt = fmt['badge_blue']
            elif p.state in ('extended', 'extension_pending'):
                st_fmt = fmt['badge_amber']
            elif p.state == 'cancelled':
                st_fmt = fmt['badge_red']
            else:
                st_fmt = fmt['center']
            worksheet.write(row_idx, 14, status_str, st_fmt)
            row_idx += 1

        if len(plans) > 0:
            worksheet.set_row(row_idx, 22)
            worksheet.merge_range(row_idx, 0, row_idx, 10, f'Total Development Plans: {len(plans)}', fmt['summary_lbl'])
            start_num = header_row + 2
            end_num = row_idx
            worksheet.write_formula(row_idx, 11, f'=AVERAGE(L{start_num}:L{end_num})', fmt['summary_pct'])
            worksheet.write_formula(row_idx, 12, f'=SUM(M{start_num}:M{end_num})', fmt['summary_num'])
            worksheet.write_formula(row_idx, 13, f'=AVERAGE(N{start_num}:N{end_num})', fmt['summary_float'])
            worksheet.write(row_idx, 14, '', fmt['summary_lbl'])
