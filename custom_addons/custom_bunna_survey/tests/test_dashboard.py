from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBunnaSurveyDashboard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.env['hr.department'].create({'name': 'Operations'})
        cls.user = cls.env['res.users'].create({
            'name': 'Dash Tester',
            'login': 'bunna_dash_tester',
            'email': 'dashtester@example.com',
            'group_ids': [(6, 0, [
                cls.env.ref('survey.group_survey_manager').id,
                cls.env.ref('custom_bunna_survey.group_bunna_feedback_manager').id,
            ])],
        })
        cls.env['hr.employee'].create({
            'name': cls.user.name,
            'user_id': cls.user.id,
            'department_id': cls.dept.id,
        })
        cls.survey = cls.env['survey.survey'].create({
            'title': 'Bunna Engagement Pulse',
            'bunna_restrict_audience': True,
            'bunna_target_department_ids': [(6, 0, cls.dept.ids)],
        })
        cls.survey.action_bunna_assign()

        cls.category = cls.env['bunna.feedback.category'].create({'name': 'Workplace', 'sla_days': 5})
        cls.feedback = cls.env['bunna.feedback'].create({
            'category_id': cls.category.id,
            'subject': 'Branch AC',
            'description': 'Needs maintenance',
        })

    def test_dashboard_data_for_manager(self):
        data = self.env['bunna.survey.dashboard'].with_user(self.user).get_dashboard_data()
        self.assertTrue(data['permissions']['is_survey_manager'])
        self.assertTrue(data['permissions']['is_feedback_manager'])
        self.assertGreaterEqual(data['survey_kpis']['open_surveys'], 1)
        self.assertGreaterEqual(data['survey_kpis']['total_assigned'], 1)
        self.assertGreaterEqual(data['feedback_kpis']['total_feedback'], 1)
        self.assertTrue(data['my_surveys'])

    def test_dashboard_filter_by_survey(self):
        data = self.env['bunna.survey.dashboard'].with_user(self.user).get_dashboard_data(
            survey_id=self.survey.id, period='30d')
        self.assertEqual(data['survey_kpis']['total_surveys'], 1)
        self.assertEqual(data['survey_kpis']['total_assigned'], 1)

    def test_public_link_responses_reported_separately(self):
        self.env['survey.user_input'].create({'survey_id': self.survey.id, 'state': 'done'})
        data = self.env['bunna.survey.dashboard'].with_user(self.user).get_dashboard_data(
            survey_id=self.survey.id)
        self.assertEqual(data['survey_kpis']['public_responses'], 1)
        self.assertEqual(data['survey_kpis']['total_assigned'], 1)
        self.assertEqual(data['survey_kpis']['completed_count'], 0)

    def test_anonymous_small_group_is_hidden(self):
        anon = self.env['survey.survey'].create({
            'title': 'Anonymous Pulse', 'bunna_survey_type': 'anonymous',
            'bunna_min_group_size': 5,
            'bunna_target_department_ids': [(6, 0, self.dept.ids)],
        })
        anon.action_bunna_assign()
        self.env['bunna.survey.participation'].sudo().search(
            [('survey_id', '=', anon.id)]).write({'state': 'completed'})
        data = self.env['bunna.survey.dashboard'].with_user(self.user).get_dashboard_data(
            survey_id=anon.id)
        self.assertTrue(data['survey_kpis']['has_small_group'])
        # Overall progress stays visible, only the department split is hidden.
        self.assertEqual(data['survey_kpis']['completed_count'], 1)
        self.assertEqual(data['department_participation'], [])

    def test_deadline_change_updates_assignments(self):
        self.survey.write({'bunna_deadline': '2031-01-31'})
        inputs = self.env['survey.user_input'].sudo().search([
            ('survey_id', '=', self.survey.id), ('bunna_assigned', '=', True)])
        self.assertTrue(inputs)
        for rec in inputs:
            self.assertEqual(str(rec.bunna_deadline), '2031-01-31')
