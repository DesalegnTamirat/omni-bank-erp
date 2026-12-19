import base64
import csv
import io

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError

try:
    import xlsxwriter
except ImportError:  # pragma: no cover
    xlsxwriter = None

HEADERS = ['Survey', 'Response ID', 'Respondent', 'Email', 'Department', 'Status',
           'Started', 'Completed', 'Score %', 'Question', 'Answer', 'Sentiment']


class SurveyExportWizard(models.TransientModel):
    _name = 'bunna.survey.export.wizard'
    _description = "Export Survey Responses"

    survey_ids = fields.Many2many('survey.survey', string="Surveys")
    user_input_ids = fields.Many2many('survey.user_input', string="Selected Responses")
    date_from = fields.Date()
    date_to = fields.Date()
    state = fields.Selection([('new', 'Not started'), ('in_progress', 'In progress'),
                              ('done', 'Completed')])
    file_format = fields.Selection([('xlsx', 'Excel (.xlsx)'), ('csv', 'CSV')],
                                   default='xlsx', required=True)

    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ctx = self.env.context
        if ctx.get('active_model') == 'survey.user_input' and ctx.get('active_ids'):
            res['user_input_ids'] = [(6, 0, ctx['active_ids'])]
        return res

    # ------------------------------------------------------------------
    def _get_inputs(self):
        self.ensure_one()
        # Non-sudo on purpose: the closed-survey record rule must apply.
        if self.user_input_ids:
            inputs = self.user_input_ids
        else:
            domain = [('test_entry', '=', False)]
            if self.survey_ids:
                domain.append(('survey_id', 'in', self.survey_ids.ids))
            if self.state:
                domain.append(('state', '=', self.state))
            if self.date_from:
                domain.append(('create_date', '>=', self.date_from))
            if self.date_to:
                domain.append(('create_date', '<=', fields.Datetime.to_string(
                    fields.Datetime.from_string(f"{self.date_to} 23:59:59"))))
            inputs = self.env['survey.user_input'].search(domain)
        return inputs

    @staticmethod
    def _answer_text(line):
        kind = line.answer_type
        if kind == 'char_box':
            value = line.value_char_box
        elif kind == 'text_box':
            value = line.value_text_box
        elif kind == 'numerical_box':
            value = line.value_numerical_box
        elif kind == 'date':
            value = line.value_date
        elif kind == 'datetime':
            value = line.value_datetime
        elif kind == 'suggestion':
            value = line.suggested_answer_id.value or ''
            if line.matrix_row_id:
                value = f"{line.matrix_row_id.value}: {value}"
        else:
            value = ''
        return '' if value in (False, None) else str(value)

    def _build_rows(self, inputs):
        rows = []
        for inp in inputs:
            hide = inp.survey_id._bunna_is_anonymous()
            base = [
                inp.survey_id.title, inp.id,
                _("Anonymous") if hide else (inp.partner_id.name or ''),
                '' if hide else (inp.email or inp.partner_id.email or ''),
                '' if hide else (inp.bunna_department_id.name or ''),
                dict(inp._fields['state'].selection).get(inp.state),
                str(inp.start_datetime or inp.create_date or ''),
                str(inp.end_datetime or ''),
                round(inp.scoring_percentage or 0.0, 2),
            ]
            lines = inp.user_input_line_ids.filtered(lambda l: not l.skipped)
            if not lines:
                rows.append(base + ['', '', ''])
            for line in lines:
                rows.append(base + [
                    line.question_id.title or '',
                    self._answer_text(line),
                    line.bunna_sentiment_label or '',
                ])
        return rows

    def action_export(self):
        self.ensure_one()
        if not (self.env.user.has_group('survey.group_survey_manager')
                or self.env.user.has_group('custom_bunna_survey.group_bunna_survey_owner')):
            raise AccessError(_("Only survey managers or survey creators can export responses."))
        inputs = self._get_inputs()
        if not inputs:
            raise UserError(_("There are no responses to export (closed surveys are excluded)."))
        rows = self._build_rows(inputs)
        if self.file_format == 'xlsx' and xlsxwriter:
            buf = io.BytesIO()
            wb = xlsxwriter.Workbook(buf, {'in_memory': True})
            ws = wb.add_worksheet('Responses')
            bold = wb.add_format({'bold': True})
            for col, head in enumerate(HEADERS):
                ws.write(0, col, head, bold)
            for r, row in enumerate(rows, start=1):
                for c, value in enumerate(row):
                    ws.write(r, c, value)
            ws.set_column(0, len(HEADERS) - 1, 22)
            wb.close()
            data, ext, mimetype = buf.getvalue(), 'xlsx', \
                'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        else:
            out = io.StringIO()
            writer = csv.writer(out)
            writer.writerow(HEADERS)
            writer.writerows(rows)
            data, ext, mimetype = out.getvalue().encode('utf-8-sig'), 'csv', 'text/csv'
        attachment = self.env['ir.attachment'].create({
            'name': f"survey_responses_{fields.Date.today()}.{ext}",
            'raw': data, 'mimetype': mimetype,
            'res_model': self._name, 'res_id': self.id,
        })
        self.env['bunna.survey.audit.log'].log_event(
            inputs.mapped('survey_id'), 'export',
            _("Exported %s response(s) in %s format.", len(inputs), self.file_format))
        self.env['bunna.access.log'].log_access(
            'survey.user_input', inputs, 'export',
            _("Exported %s response(s) in %s format.", len(inputs), self.file_format))
        return {'type': 'ir.actions.act_url',
                'url': f'/web/content/{attachment.id}?download=true', 'target': 'self'}
