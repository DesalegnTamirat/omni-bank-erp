"""Regression tests for the 12 comments of the 'Survey Module Feedback' review."""
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBunnaReviewFixes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.env['hr.department'].create({'name': 'Operations'})
        # Employees WITHOUT an Odoo user (the case that was never notified before)
        cls.emp_mail = cls.env['hr.employee'].create({
            'name': 'No User With Mail', 'department_id': cls.dept.id,
            'work_email': 'nouser@example.com'})
        cls.emp_nomail = cls.env['hr.employee'].create({
            'name': 'No User No Mail', 'department_id': cls.dept.id})
        user = cls.env['res.users'].create({
            'name': 'With User', 'login': 'bunna_with_user', 'email': 'withuser@example.com'})
        cls.emp_user = cls.env['hr.employee'].create({
            'name': 'With User', 'user_id': user.id, 'department_id': cls.dept.id})

    # 4. Department targeting reaches employees without an Odoo user -------------------
    def test_department_audience_includes_employees_without_user(self):
        survey = self.env['survey.survey'].create({
            'title': 'Dept survey', 'bunna_target_department_ids': [(6, 0, self.dept.ids)]})
        self.assertEqual(survey.bunna_target_count, 3)
        self.assertEqual(survey.bunna_unreachable_count, 1)
        result = survey.action_bunna_assign()
        inputs = self.env['survey.user_input'].search([
            ('survey_id', '=', survey.id), ('bunna_assigned', '=', True)])
        self.assertEqual(set(inputs.bunna_employee_id.ids), {self.emp_mail.id, self.emp_user.id})
        self.assertIn('nouser@example.com', inputs.mapped('email') + inputs.partner_id.mapped('email'))
        # the employee that cannot be reached is reported, not silently skipped
        self.assertEqual(result['params']['type'], 'warning')
        self.assertIn('No User No Mail', result['params']['message'])
        # second run is idempotent
        survey.action_bunna_assign()
        self.assertEqual(self.env['survey.user_input'].search_count([
            ('survey_id', '=', survey.id), ('bunna_assigned', '=', True)]), 2)

    def test_completion_marks_employee_without_user(self):
        survey = self.env['survey.survey'].create({
            'title': 'Mark', 'bunna_target_employee_ids': [(6, 0, self.emp_mail.ids)]})
        survey.action_bunna_assign()
        ui = self.env['survey.user_input'].search([('survey_id', '=', survey.id), ('bunna_assigned', '=', True)])
        ui._mark_done()
        marker = self.env['bunna.survey.participation'].search([
            ('survey_id', '=', survey.id), ('employee_id', '=', self.emp_mail.id)])
        self.assertEqual(marker.state, 'completed')

    # 5. Live sessions hidden unless explicitly enabled --------------------------------
    def test_live_sessions_hidden_by_default(self):
        survey = self.env['survey.survey'].create({'title': 'S', 'survey_type': 'custom'})
        self.assertFalse(survey.session_available)
        self.assertNotIn('live_session', survey.allowed_survey_types or [])
        self.env['ir.config_parameter'].sudo().set_param('custom_bunna_survey.enable_live_sessions', 'True')
        survey.invalidate_recordset()
        self.assertTrue(survey.session_available)

    # 6. Single-select dropdown -----------------------------------------------------------
    def test_dropdown_requires_single_choice(self):
        survey = self.env['survey.survey'].create({'title': 'Dd'})
        q = self.env['survey.question'].create({
            'survey_id': survey.id, 'title': 'Department?', 'question_type': 'simple_choice',
            'bunna_display_type': 'dropdown',
            'suggested_answer_ids': [(0, 0, {'value': 'A'}), (0, 0, {'value': 'B'})]})
        self.assertEqual(q.bunna_display_type, 'dropdown')
        with self.assertRaises(ValidationError):
            q.question_type = 'text_box'

    def test_dropdown_renders_select_and_standard_radios(self):
        survey = self.env['survey.survey'].create({'title': 'Dd2'})
        q = self.env['survey.question'].create({
            'survey_id': survey.id, 'title': 'Pick', 'question_type': 'simple_choice',
            'bunna_display_type': 'dropdown',
            'suggested_answer_ids': [(0, 0, {'value': 'A'}), (0, 0, {'value': 'B'})]})
        answer = survey._create_answer(test_entry=True)
        html = self.env['ir.qweb']._render('survey.question_container', {
            'survey': survey, 'question': q, 'answer': answer, 'triggering_answers_by_question': {},
            'selected_answers': self.env['survey.question.answer'], 'survey_form_readonly': False,
            'scoring_display_correction': False,
        })
        self.assertIn('o_bunna_dropdown_select', str(html))
        self.assertEqual(str(html).count('type="radio"'), 2)

    # 7. One page per section never shows "survey is empty" ---------------------------------
    def test_page_per_section_gets_default_section(self):
        survey = self.env['survey.survey'].create({'title': 'PPS', 'questions_layout': 'page_per_section'})
        self.env['survey.question'].create({
            'survey_id': survey.id, 'title': 'Q1', 'question_type': 'text_box'})
        self.assertEqual(len(survey.page_ids), 1)
        self.assertEqual(survey.question_and_page_ids[0], survey.page_ids)
        # switching layout on an existing survey also fixes it
        survey2 = self.env['survey.survey'].create({'title': 'PPS2'})
        self.env['survey.question'].create({'survey_id': survey2.id, 'title': 'Q', 'question_type': 'text_box'})
        survey2.questions_layout = 'page_per_section'
        self.assertEqual(len(survey2.page_ids), 1)
        survey2.action_test_survey()  # idempotent
        self.assertEqual(len(survey2.page_ids), 1)

    # 8. Description above the question ---------------------------------------------------
    def test_description_rendered_above_title(self):
        survey = self.env['survey.survey'].create({'title': 'Desc'})
        q = self.env['survey.question'].create({
            'survey_id': survey.id, 'title': 'QTITLE', 'question_type': 'text_box',
            'description': '<p>SECTIONDESC</p>'})
        self.assertTrue(q.bunna_description_above)
        answer = survey._create_answer(test_entry=True)
        ctx = {
            'survey': survey, 'question': q, 'answer': answer, 'triggering_answers_by_question': {},
            'selected_answers': self.env['survey.question.answer'], 'survey_form_readonly': False,
            'scoring_display_correction': False,
        }
        html = str(self.env['ir.qweb']._render('survey.question_container', ctx))
        self.assertLess(html.index('SECTIONDESC'), html.index('QTITLE'))
        q.bunna_description_above = False
        html = str(self.env['ir.qweb']._render('survey.question_container', ctx))
        self.assertGreater(html.index('SECTIONDESC'), html.index('QTITLE'))

    # 9/10. Matrix must have rows and columns --------------------------------------------------
    def test_matrix_without_rows_is_refused(self):
        survey = self.env['survey.survey'].create({'title': 'Mx'})
        with self.assertRaises(ValidationError):
            self.env['survey.question'].create({
                'survey_id': survey.id, 'title': 'Rate', 'question_type': 'matrix',
                'suggested_answer_ids': [(0, 0, {'value': 'Agree'})]})

    def test_bank_matrix_creates_rows_and_columns(self):
        cat = self.env['bunna.question.bank.category'].create({'name': 'ERP'})
        bank = self.env['bunna.question.bank'].create({
            'title': 'Rate the module', 'category_id': cat.id, 'question_type': 'matrix',
            'row_ids': [(0, 0, {'value': 'Easy to use'}), (0, 0, {'value': 'Fast'})]})
        survey = self.env['survey.survey'].create({'title': 'ERP'})
        self.env['survey.question'].create(bank._to_survey_question_vals(survey.id))
        q = survey.question_ids
        self.assertEqual(len(q.matrix_row_ids), 2)
        self.assertEqual(len(q.suggested_answer_ids), 5)  # default Likert columns
        with self.assertRaises(ValidationError):
            self.env['bunna.question.bank'].create({
                'title': 'No rows', 'category_id': cat.id, 'question_type': 'matrix'})

    def test_matrix_sub_questions_attribute_always_valid_json(self):
        survey = self.env['survey.survey'].create({'title': 'Mx2'})
        q = self.env['survey.question'].create({
            'survey_id': survey.id, 'title': 'Rate', 'question_type': 'matrix',
            'suggested_answer_ids': [(0, 0, {'value': 'Agree'})],
            'matrix_row_ids': [(0, 0, {'value': 'Row 1'})]})
        answer = survey._create_answer(test_entry=True)
        html = str(self.env['ir.qweb']._render('survey.question_matrix', {
            'survey': survey, 'question': q, 'answer': answer, 'answer_lines': answer.user_input_line_ids,
            'letters': 'ABC', 'useKeySelection': False, 'survey_form_readonly': False,
            'default_comments_message': '', 'is_skipped_question': False,
        }))
        self.assertIn('data-sub-questions="[%s]"' % q.matrix_row_ids.id, html)

    # 12. Score only for real quizzes -----------------------------------------------------------
    def test_score_hidden_for_opinion_survey(self):
        survey = self.env['survey.survey'].create({'title': 'Opinion', 'scoring_type': 'scoring_with_answers'})
        self.env['survey.question'].create({
            'survey_id': survey.id, 'title': 'Opinion?', 'question_type': 'simple_choice',
            'suggested_answer_ids': [(0, 0, {'value': 'Yes'}), (0, 0, {'value': 'No'})]})
        self.assertFalse(survey.bunna_show_score)
        warning = survey._onchange_bunna_scoring_type()
        self.assertTrue(warning and warning.get('warning'))

    def test_score_shown_for_real_quiz(self):
        survey = self.env['survey.survey'].create({'title': 'Quiz', 'scoring_type': 'scoring_with_answers'})
        self.env['survey.question'].create({
            'survey_id': survey.id, 'title': '2+2?', 'question_type': 'simple_choice',
            'suggested_answer_ids': [
                (0, 0, {'value': '4', 'is_correct': True, 'answer_score': 1.0}),
                (0, 0, {'value': '5'})]})
        self.assertTrue(survey.bunna_show_score)
