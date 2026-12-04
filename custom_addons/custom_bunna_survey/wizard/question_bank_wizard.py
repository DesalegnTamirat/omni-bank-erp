from odoo import fields, models


class BunnaQuestionBankWizard(models.TransientModel):
    _name = 'bunna.question.bank.wizard'
    _description = "Add Questions from Questions & Answers or Question Bank"

    survey_id = fields.Many2one('survey.survey', required=True)
    source = fields.Selection([
        ('questions', 'Questions & Answers'),
        ('bank', 'Question Bank'),
    ], string="Source", default='questions', required=True)
    question_ids = fields.Many2many(
        'survey.question', 'bunna_qbank_wiz_question_rel', 'wizard_id', 'question_id',
        string="Questions from Questions & Answers")
    bank_question_ids = fields.Many2many(
        'bunna.question.bank', 'bunna_qbank_wiz_bank_rel', 'wizard_id', 'bank_id',
        string="Questions from Bank")

    def action_add_questions(self):
        self.ensure_one()
        Question = self.env['survey.question']
        seq = max(self.survey_id.question_and_page_ids.mapped('sequence') or [0]) + 10
        if self.source == 'questions':
            for q in self.question_ids:
                q.copy({
                    'survey_id': self.survey_id.id,
                    'sequence': seq,
                    'page_id': False,
                })
                seq += 10
        else:
            for bq in self.bank_question_ids:
                Question.create(bq._to_survey_question_vals(self.survey_id.id, sequence=seq))
                seq += 10
        return {'type': 'ir.actions.act_window_close'}
