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
