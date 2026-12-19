from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class BunnaQuestionBankCategory(models.Model):
    _name = 'bunna.question.bank.category'
    _description = "Question Bank Category"
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(translate=True)


class BunnaQuestionBank(models.Model):
    """Central reusable question repository for Bunna surveys."""

    _name = 'bunna.question.bank'
    _description = "Question Bank"
    _order = 'category_id, sequence, id'

    title = fields.Char(string="Question", required=True, translate=True)
    description = fields.Html(string="Help / Description", translate=True)
    category_id = fields.Many2one(
        'bunna.question.bank.category', string="Category", required=True, ondelete='restrict')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    question_type = fields.Selection([
        ('simple_choice', 'Single Choice'),
        ('multiple_choice', 'Multiple Choice'),
        ('dropdown', 'Single-Select Dropdown'),
        ('likert', 'Likert Rating (1–5)'),
        ('yes_no', 'Yes / No'),
        ('char_box', 'Short Answer'),
        ('text_box', 'Paragraph'),
        ('matrix', 'Matrix / Grid'),
    ], string="Question Type", default='simple_choice', required=True)
    constr_mandatory = fields.Boolean(string="Mandatory", default=True)
    answer_ids = fields.One2many(
        'bunna.question.bank.answer', 'question_id', string="Choices / Matrix Columns")
    row_ids = fields.One2many(
        'bunna.question.bank.row', 'question_id', string="Matrix Rows")
    matrix_subtype = fields.Selection([
        ('simple', 'One choice per row'),
        ('multiple', 'Multiple choices per row'),
    ], string="Matrix Type", default='simple')
    survey_question_id = fields.Many2one(
        'survey.question', string="Questions & Answers Entry",
        ondelete='set null', copy=False, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_to_survey_question()
        return records

    def write(self, vals):
        res = super().write(vals)
        sync_fields = {'title', 'description', 'question_type', 'constr_mandatory', 'answer_ids',
                       'row_ids', 'matrix_subtype', 'sequence'}
        if sync_fields & set(vals):
            self._sync_to_survey_question()
        return res

    def unlink(self):
        standalone = self.mapped('survey_question_id').filtered(lambda q: not q.survey_id)
        res = super().unlink()
        if standalone:
            standalone.unlink()
        return res

    def _sync_to_survey_question(self):
        """Create or update the corresponding standalone survey.question in Questions & Answers."""
        Question = self.env['survey.question'].sudo()
        for rec in self:
            vals = rec._to_survey_question_vals(False, sequence=rec.sequence)
            if rec.survey_question_id:
                update_vals = {
                    'title': vals['title'],
                    'description': vals['description'],
                    'question_type': vals['question_type'],
                    'bunna_display_type': vals['bunna_display_type'],
                    'constr_mandatory': vals['constr_mandatory'],
                    'sequence': vals['sequence'],
                }
                if 'suggested_answer_ids' in vals:
                    update_vals['suggested_answer_ids'] = [(5, 0, 0)] + vals['suggested_answer_ids']
                if 'matrix_row_ids' in vals:
                    update_vals['matrix_row_ids'] = [(5, 0, 0)] + vals['matrix_row_ids']
                    update_vals['matrix_subtype'] = vals['matrix_subtype']
                rec.survey_question_id.sudo().write(update_vals)
            else:
                sq = Question.create(vals)
                super(BunnaQuestionBank, rec).write({'survey_question_id': sq.id})

    def _to_survey_question_vals(self, survey_id, sequence=10):
        """Convert this bank question into a vals dict for survey.question."""
        self.ensure_one()
        native_type_map = {
            'dropdown': 'simple_choice',
            'likert': 'simple_choice',
            'yes_no': 'simple_choice',
        }
        display_map = {
            'dropdown': 'dropdown',
            'likert': 'likert',
            'yes_no': 'yes_no',
        }
        native_type = native_type_map.get(self.question_type, self.question_type)
        display_type = display_map.get(self.question_type, 'standard')

        answers = []
        rows = []
        if self.question_type == 'matrix':
            # A matrix needs BOTH rows (statements) and columns (rating labels). Without rows the
            # question renders as an empty header band and cannot be answered.
            rows = [(0, 0, {'value': r.value, 'sequence': r.sequence}) for r in self.row_ids]
            if not rows:
                raise ValidationError(_(
                    "The matrix question '%s' needs at least one row (e.g. a statement to rate).", self.title))
            cols = self.answer_ids or []
            if cols:
                answers = [(0, 0, {'value': a.value, 'sequence': a.sequence}) for a in cols]
            else:
                answers = [(0, 0, {'value': lbl, 'sequence': idx + 1})
                           for idx, lbl in enumerate(self._likert_labels())]
        elif self.question_type == 'yes_no' and not self.answer_ids:
            answers = [(0, 0, {'value': _('Yes'), 'sequence': 1}),
                       (0, 0, {'value': _('No'), 'sequence': 2})]
        elif self.question_type == 'likert' and not self.answer_ids:
            answers = [(0, 0, {'value': lbl, 'sequence': idx + 1})
                       for idx, lbl in enumerate(self._likert_labels())]
        elif self.answer_ids:
            answers = [
                (0, 0, {'value': ans.value, 'sequence': ans.sequence, 'answer_score': ans.answer_score})
                for ans in self.answer_ids
            ]

        vals = {
            'survey_id': survey_id,
            'title': self.title,
            'description': self.description,
            'sequence': sequence,
            'question_type': native_type,
            'bunna_display_type': display_type,
            'constr_mandatory': self.constr_mandatory,
        }
        if answers:
            vals['suggested_answer_ids'] = answers
        if self.question_type == 'matrix':
            vals['matrix_row_ids'] = rows
            vals['matrix_subtype'] = self.matrix_subtype or 'simple'
        return vals

    @api.model
    def _likert_labels(self):
        return [
            _('1 - Strongly Disagree'),
            _('2 - Disagree'),
            _('3 - Neutral'),
            _('4 - Agree'),
            _('5 - Strongly Agree'),
        ]

    @api.constrains('question_type', 'row_ids')
    def _check_matrix_rows(self):
        for rec in self:
            if rec.question_type == 'matrix' and not rec.row_ids:
                raise ValidationError(_(
                    "The matrix question '%s' needs at least one row (e.g. a statement to rate).", rec.title))


class BunnaQuestionBankAnswer(models.Model):
    _name = 'bunna.question.bank.answer'
    _description = "Question Bank Choice"
    _order = 'sequence, id'

    question_id = fields.Many2one('bunna.question.bank', required=True, ondelete='cascade')
    value = fields.Char(string="Choice", required=True, translate=True)
    sequence = fields.Integer(default=10)
    answer_score = fields.Float(string="Score", default=0.0)


class BunnaQuestionBankRow(models.Model):
    _name = 'bunna.question.bank.row'
    _description = "Question Bank Matrix Row"
    _order = 'sequence, id'

    question_id = fields.Many2one('bunna.question.bank', required=True, ondelete='cascade')
    value = fields.Char(string="Row (statement)", required=True, translate=True)
    sequence = fields.Integer(default=10)


class SurveyQuestion(models.Model):
    _inherit = 'survey.question'

    bunna_display_type = fields.Selection([
        ('standard', 'Standard (buttons)'),
        ('dropdown', 'Single-Select Dropdown'),
        ('yes_no', 'Yes / No'),
        ('likert', 'Likert (1–5)'),
    ], string="Answer Display", default='standard',
        help="How the choices are shown to respondents. 'Single-Select Dropdown' shows one compact "
             "list from which exactly one answer is picked (best for long lists such as departments).")
    bunna_description_above = fields.Boolean(
        string="Show Description Above the Question", default=True,
        help="When ticked, the description (instructions, section heading, ...) is displayed above "
             "the question title instead of below it.")

    @api.onchange('question_type')
    def _onchange_bunna_question_type(self):
        if self.question_type != 'simple_choice' and self.bunna_display_type in ('dropdown', 'yes_no', 'likert'):
            self.bunna_display_type = 'standard'

    @api.onchange('bunna_display_type')
    def _onchange_bunna_display_type(self):
        if self.bunna_display_type in ('dropdown', 'yes_no', 'likert'):
            self.question_type = 'simple_choice'

    @api.constrains('bunna_display_type', 'question_type')
    def _check_bunna_display_type(self):
        for rec in self:
            if rec.bunna_display_type == 'dropdown' and rec.question_type != 'simple_choice':
                raise ValidationError(_(
                    "'Single-Select Dropdown' can only be used with the question type "
                    "'Multiple choice: only one answer'."))

    @api.constrains('question_type', 'matrix_row_ids', 'suggested_answer_ids')
    def _check_bunna_matrix_complete(self):
        for rec in self:
            if rec.question_type == 'matrix' and not rec.is_page and (
                    not rec.matrix_row_ids or not rec.suggested_answer_ids):
                raise ValidationError(_(
                    "The matrix question '%s' needs at least one row AND at least one column. "
                    "Add the rows (statements) and the columns (rating labels) in the Answers tab.",
                    rec.title or ''))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.filtered(lambda q: not q.is_page).survey_id._bunna_ensure_default_section()
        return records

    def action_bunna_apply_preset(self):
        """Populate Yes/No or 5-point Likert choices for the selected display style."""
        for rec in self:
            if rec.bunna_display_type == 'dropdown':
                rec.question_type = 'simple_choice'
            elif rec.bunna_display_type == 'yes_no':
                rec.question_type = 'simple_choice'
                if not rec.suggested_answer_ids:
                    rec.suggested_answer_ids = [
                        (0, 0, {'value': _('Yes'), 'sequence': 1}),
                        (0, 0, {'value': _('No'), 'sequence': 2}),
                    ]
            elif rec.bunna_display_type == 'likert':
                rec.question_type = 'simple_choice'
                if not rec.suggested_answer_ids:
                    labels = [
                        _('1 - Strongly Disagree'),
                        _('2 - Disagree'),
                        _('3 - Neutral'),
                        _('4 - Agree'),
                        _('5 - Strongly Agree'),
                    ]
                    rec.suggested_answer_ids = [
                        (0, 0, {'value': lbl, 'sequence': idx + 1})
                        for idx, lbl in enumerate(labels)
                    ]
