from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBunnaSurvey(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.env['hr.department'].create({'name': 'Finance'})
        cls.sub_dept = cls.env['hr.department'].create({'name': 'Audit', 'parent_id': cls.dept.id})
        cls.users = cls.env['res.users']
        for i, dept in enumerate((cls.dept, cls.sub_dept, False)):
            user = cls.env['res.users'].create({
                'name': f'Tester {i}', 'login': f'bunna_tester_{i}', 'email': f'bunna{i}@example.com'})
            cls.env['hr.employee'].create({
                'name': user.name, 'user_id': user.id, 'department_id': dept.id if dept else False})
            cls.users |= user
        cls.survey = cls.env['survey.survey'].create({
            'title': 'Engagement', 'bunna_restrict_audience': True,
            'bunna_target_department_ids': [(6, 0, cls.dept.ids)],
        })

    def test_audience_by_department_includes_children(self):
        self.assertEqual(self.survey._get_bunna_target_users(), self.users[:2])
        self.assertEqual(self.survey.bunna_target_count, 2)

    def test_assignment_is_idempotent(self):
        self.survey.action_bunna_assign()
        self.survey.action_bunna_assign()
        inputs = self.env['survey.user_input'].search([
            ('survey_id', '=', self.survey.id), ('bunna_assigned', '=', True)])
        self.assertEqual(len(inputs), 2)
        self.assertEqual(set(inputs.mapped('bunna_status')), {'assigned'})

    def test_empty_audience_is_refused(self):
        empty = self.env['survey.survey'].create({'title': 'Nobody'})
        with self.assertRaises(UserError):
            empty.action_bunna_assign()

    def test_close_archives_and_blocks_results(self):
        self.survey.action_bunna_close()
        self.assertFalse(self.survey.active)
        self.assertEqual(self.survey.bunna_state, 'closed')
        with self.assertRaises(UserError):
            self.survey.action_result_survey()
        with self.assertRaises(UserError):
            self.survey.action_bunna_assign()

    def test_reopen_needs_admin_group(self):
        self.survey.action_bunna_close()
        plain = self.users[2]
        with self.assertRaises(AccessError):
            self.survey.with_user(plain).sudo(False).action_bunna_reopen()
        self.survey.action_bunna_reopen()   # superuser
        self.assertTrue(self.survey.active)
        self.assertEqual(self.survey.bunna_state, 'open')

    def test_expired_survey_is_closed_by_cron(self):
        self.survey.write({'bunna_deadline': '2000-01-01', 'bunna_auto_close': True})
        self.env['survey.survey']._cron_bunna_close_expired()
        self.assertEqual(self.survey.bunna_state, 'closed')

    def test_export_rows_hide_identity(self):
        self.survey.write({'bunna_survey_type': 'anonymous'})
        self.assertTrue(self.survey.bunna_hide_identity)
        self.survey.action_bunna_assign()
        wiz = self.env['bunna.survey.export.wizard'].create({'survey_ids': [(6, 0, self.survey.ids)]})
        rows = wiz._build_rows(wiz._get_inputs())
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row[2], 'Anonymous')
            self.assertEqual(row[3], '')

    def test_hide_identity_is_read_only(self):
        from odoo.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            self.survey.write({'bunna_hide_identity': True})
        self.survey.write({'bunna_survey_type': 'anonymous'})
        self.assertTrue(self.survey._bunna_is_anonymous())
        self.assertIn(
            self.survey,
            self.env['survey.survey'].search([('bunna_hide_identity', '=', True)]))

    def test_report_hides_small_anonymous_group(self):
        self.survey.write({'bunna_survey_type': 'anonymous'})
        self.survey.action_bunna_assign()
        data = self.survey._bunna_get_report_data()
        self.assertTrue(data['suppressed'])
        self.assertEqual(data['departments'], [])
        self.assertEqual(data['questions'], [])
