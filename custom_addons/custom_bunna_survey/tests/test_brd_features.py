from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBunnaBrdFeatures(TransactionCase):

    def test_question_bank_copy_and_types(self):
        cat = self.env['bunna.question.bank.category'].create({'name': 'Engagement'})
        bq = self.env['bunna.question.bank'].create({
            'title': 'How satisfied are you?',
            'category_id': cat.id,
            'question_type': 'likert',
        })
        self.assertTrue(bq.survey_question_id)
        self.assertFalse(bq.survey_question_id.survey_id)
        self.assertEqual(len(bq.survey_question_id.suggested_answer_ids), 5)
        survey = self.env['survey.survey'].create({'title': 'Annual Pulse'})
        wiz = self.env['bunna.question.bank.wizard'].create({
            'survey_id': survey.id,
            'source': 'bank',
            'bank_question_ids': [(6, 0, bq.ids)],
        })
        wiz.action_add_questions()
        self.assertEqual(len(survey.question_ids), 1)
        self.assertEqual(survey.question_ids.bunna_display_type, 'likert')
        self.assertEqual(len(survey.question_ids.suggested_answer_ids), 5)

        # Also test copying from Questions & Answers (survey.question)
        other = self.env['survey.survey'].create({'title': 'Other Survey'})
        wiz2 = self.env['bunna.question.bank.wizard'].create({
            'survey_id': other.id,
            'source': 'questions',
            'question_ids': [(6, 0, survey.question_ids.ids)],
        })
        wiz2.action_add_questions()
        self.assertEqual(len(other.question_ids), 1)
        self.assertEqual(len(other.question_ids.suggested_answer_ids), 5)

    def test_survey_lifecycle_and_audit_log(self):
        survey = self.env['survey.survey'].create({
            'title': 'Lifecycle Test',
            'bunna_survey_type': 'anonymous',
        })
        self.assertEqual(survey.bunna_lifecycle_state, 'draft')
        survey.action_bunna_publish()
        self.assertEqual(survey.bunna_lifecycle_state, 'active')
        survey.action_bunna_close()
        self.assertEqual(survey.bunna_lifecycle_state, 'closed')
        survey.action_bunna_archive()
        self.assertEqual(survey.bunna_lifecycle_state, 'archived')
        actions = survey.bunna_audit_log_ids.mapped('action')
        self.assertIn('create', actions)
        self.assertIn('activate', actions)
        self.assertIn('close', actions)
        self.assertIn('archive', actions)

    def test_sentiment_service_and_type_lock(self):
        svc = self.env['bunna.sentiment.service']
        pos = svc.analyze_text('The new ERP system is excellent and helpful')
        self.assertEqual(pos['label'], 'positive')
        neg = svc.analyze_text('Very poor and slow response with delay')
        self.assertEqual(neg['label'], 'negative')

        survey = self.env['survey.survey'].create({
            'title': 'Type Lock Test',
            'bunna_survey_type': 'anonymous',
        })
        self.env['survey.user_input'].create({'survey_id': survey.id, 'test_entry': False})
        with self.assertRaises(ValidationError):
            survey.bunna_survey_type = 'identified'
