from odoo import _, api, fields, models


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
        ('dropdown', 'Dropdown'),
        ('likert', 'Likert Rating (1–5)'),
        ('yes_no', 'Yes / No'),
        ('char_box', 'Short Answer'),
        ('text_box', 'Paragraph'),
        ('matrix', 'Matrix / Grid'),
    ], string="Question Type", default='simple_choice', required=True)
    constr_mandatory = fields.Boolean(string="Mandatory", default=True)
    answer_ids = fields.One2many(
        'bunna.question.bank.answer', 'question_id', string="Choices")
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
        sync_fields = {'title', 'description', 'question_type', 'constr_mandatory', 'answer_ids', 'sequence'}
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
        if self.question_type == 'yes_no' and not self.answer_ids:
            answers = [(0, 0, {'value': _('Yes'), 'sequence': 1}),
                       (0, 0, {'value': _('No'), 'sequence': 2})]
        elif self.question_type == 'likert' and not self.answer_ids:
            likert_labels = [
                _('1 - Strongly Disagree'),
                _('2 - Disagree'),
                _('3 - Neutral'),
                _('4 - Agree'),
                _('5 - Strongly Agree'),
            ]
            answers = [(0, 0, {'value': lbl, 'sequence': idx + 1}) for idx, lbl in enumerate(likert_labels)]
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
        return vals


class BunnaQuestionBankAnswer(models.Model):
    _name = 'bunna.question.bank.answer'
    _description = "Question Bank Choice"
    _order = 'sequence, id'

    question_id = fields.Many2one('bunna.question.bank', required=True, ondelete='cascade')
    value = fields.Char(string="Choice", required=True, translate=True)
    sequence = fields.Integer(default=10)
    answer_score = fields.Float(string="Score", default=0.0)


class SurveyQuestion(models.Model):
    _inherit = 'survey.question'

    bunna_display_type = fields.Selection([
        ('standard', 'Standard'),
        ('dropdown', 'Dropdown'),
        ('yes_no', 'Yes / No'),
        ('likert', 'Likert (1–5)'),
    ], string="Bunna Display Style", default='standard')

    def action_bunna_apply_preset(self):
        """Populate Yes/No or 5-point Likert choices for the selected display style."""
        for rec in self:
            if rec.bunna_display_type == 'yes_no':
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
