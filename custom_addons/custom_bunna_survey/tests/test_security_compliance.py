from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBunnaSecurityCompliance(TransactionCase):

    def setUp(self):
        super().setUp()
        Users = self.env['res.users'].with_context(no_reset_password=True)
        self.mgr_a = Users.create({
            'name': 'Manager Alpha',
            'login': 'bunna_mgr_alpha',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('survey.group_survey_manager').id,
                self.env.ref('custom_bunna_survey.group_bunna_feedback_manager').id,
            ])],
        })
        self.mgr_b = Users.create({
            'name': 'Manager Beta',
            'login': 'bunna_mgr_beta',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('survey.group_survey_manager').id,
                self.env.ref('custom_bunna_survey.group_bunna_feedback_manager').id,
            ])],
        })
        self.emp = Users.create({
            'name': 'Regular Employee',
            'login': 'bunna_emp_test',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        self.senior = Users.create({
            'name': 'Senior Executive',
            'login': 'bunna_senior_test',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('custom_bunna_survey.group_bunna_senior_management').id,
            ])],
        })

    def test_01_rbac_and_confidentiality(self):
        self.assertTrue(self.emp.has_group('survey.group_survey_user'))
        self.assertTrue(self.senior.has_group('custom_bunna_survey.group_bunna_senior_management'))

        cat = self.env['bunna.feedback.category'].create({'name': 'Ethics'})
        fb = self.env['bunna.feedback'].create({
            'category_id': cat.id,
            'subject': 'Confidential Report',
            'description': 'Sensitive details here',
        })
        with self.assertRaises(AccessError):
            fb.with_user(self.emp).read(['subject'])

    def test_02_segregation_of_duties_survey_and_feedback(self):
        survey = self.env['survey.survey'].with_user(self.mgr_a).create({
            'title': 'SoD Survey',
            'bunna_survey_type': 'identified',
        })
        survey.with_user(self.mgr_a).action_bunna_publish()
        with self.assertRaises(UserError):
            survey.with_user(self.mgr_a).action_bunna_close()
        # Different manager can review/close
        survey.with_user(self.mgr_b).action_bunna_close()
        self.assertEqual(survey.bunna_state, 'closed')

        cat = self.env['bunna.feedback.category'].create({'name': 'HR'})
        fb = self.env['bunna.feedback'].with_user(self.mgr_a).create({
            'category_id': cat.id,
            'subject': 'SoD Feedback',
            'description': 'Issue description',
            'resolution_note': 'Checked',
        })
        fb.with_user(self.mgr_a).action_reviewed()
        with self.assertRaises(UserError):
            fb.with_user(self.mgr_a).action_close()
        fb.with_user(self.mgr_b).action_close()
        self.assertEqual(fb.state, 'closed')

    def test_03_immutable_audit_trail_and_values(self):
        survey = self.env['survey.survey'].with_user(self.mgr_a).create({
            'title': 'Audit Survey',
            'bunna_survey_type': 'identified',
        })
        survey.with_user(self.mgr_a).with_context(bunna_audit_reason='Quarterly update').write({
            'title': 'Audit Survey v2',
        })
        update_log = survey.bunna_audit_log_ids.filtered(lambda l: l.action == 'update')[:1]
        self.assertTrue(update_log)
        self.assertIn('Audit Survey', update_log.previous_values)
        self.assertIn('Audit Survey v2', update_log.new_values)
        self.assertEqual(update_log.reason, 'Quarterly update')
        with self.assertRaises(UserError):
            update_log.write({'details': 'tampered'})
        with self.assertRaises(UserError):
            update_log.unlink()

    def test_04_encryption_at_rest(self):
        cat = self.env['bunna.feedback.category'].create({'name': 'Security'})
        secret = 'Highly confidential whistleblower message 12345'
        fb = self.env['bunna.feedback'].create({
            'category_id': cat.id,
            'subject': 'Encrypted Test',
            'description': secret,
        })
        self.assertTrue(fb.encrypted_payload.startswith('ENC:'))
        self.assertNotIn(secret, fb.encrypted_payload)
        self.assertEqual(fb.description, secret)

    def test_05_data_anonymization_and_access_logging(self):
        survey = self.env['survey.survey'].create({
            'title': 'Anon Survey',
            'bunna_survey_type': 'anonymous',
        })
        ui = self.env['survey.user_input'].create({
            'survey_id': survey.id,
            'partner_id': self.emp.partner_id.id,
            'email': 'emp@example.com',
            'nickname': 'EmpNick',
        })
        self.assertFalse(ui.partner_id)
        self.assertFalse(ui.email)
        self.assertFalse(ui.nickname)

        # Access logging when manager reads response
        ui.with_user(self.mgr_a).read(['state'])
        log = self.env['bunna.access.log'].search([
            ('resource_model', '=', 'survey.user_input'),
            ('user_id', '=', self.mgr_a.id),
        ], limit=1)
        self.assertTrue(log)
        with self.assertRaises(UserError):
            log.write({'details': 'tampered'})
        with self.assertRaises(UserError):
            log.unlink()

    def test_06_data_retention_policy(self):
        survey = self.env['survey.survey'].create({
            'title': 'Retention Survey',
            'bunna_state': 'closed',
            'bunna_lifecycle_state': 'closed',
            'bunna_closed_date': fields.Datetime.now() - timedelta(days=40),
            'bunna_retention_days': 30,
            'active': False,
        })
        self.env['survey.survey']._cron_enforce_data_retention()
        self.assertEqual(survey.bunna_lifecycle_state, 'archived')
        self.assertTrue(survey.bunna_audit_log_ids.filtered(lambda l: l.action == 'retention'))

    def test_07_automated_reminders_and_comprehensive_report(self):
        today = fields.Date.context_today(self.env.user)
        survey = self.env['survey.survey'].with_user(self.mgr_a).create({
            'title': 'Reminder & Report Survey',
            'bunna_survey_type': 'identified',
            'bunna_state': 'open',
            'bunna_lifecycle_state': 'active',
            'bunna_deadline': today + timedelta(days=1),
            'bunna_reminder_days': 2,
        })
        q = self.env['survey.question'].create({
            'survey_id': survey.id,
            'title': 'Overall satisfaction?',
            'question_type': 'simple_choice',
            'suggested_answer_ids': [
                (0, 0, {'value': 'Satisfied'}),
                (0, 0, {'value': 'Dissatisfied'}),
            ],
        })
        ui_pending = self.env['survey.user_input'].create({
            'survey_id': survey.id,
            'partner_id': self.emp.partner_id.id,
            'email': 'emp_rem@example.com',
            'bunna_assigned': True,
            'bunna_deadline': today + timedelta(days=1),
            'state': 'new',
        })
        self.env['survey.user_input']._cron_bunna_reminders()
        self.assertTrue(ui_pending.bunna_reminder_sent)

        # Report generation blocked for regular employee, allowed for manager/senior management
        with self.assertRaises(AccessError):
            survey.with_user(self.emp)._bunna_get_report_data()
        rdata = survey.with_user(self.senior)._bunna_get_report_data()
        self.assertEqual(rdata['total_assigned'], 1)
        self.assertTrue(rdata['insights'])
        self.assertEqual(len(rdata['questions']), 1)
        self.assertEqual(len(rdata['questions'][0]['options']), 2)
        self.assertTrue(self.env['bunna.access.log'].search([
            ('resource_model', '=', 'survey.survey'),
            ('access_type', '=', 'report'),
            ('user_id', '=', self.senior.id),
        ], limit=1))

    def test_08_survey_creator_assign_without_hr_group(self):
        Users = self.env['res.users'].with_context(no_reset_password=True)
        creator = Users.create({
            'name': 'Creator No HR',
            'login': 'bunna_creator_no_hr',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('custom_bunna_survey.group_bunna_survey_owner').id,
            ])],
        })
        survey = self.env['survey.survey'].with_user(creator).create({
            'title': 'Creator Audience Test',
            'bunna_survey_type': 'identified',
            'bunna_target_all': True,
        })
        survey.with_user(creator).action_bunna_publish()
        survey.with_user(creator).action_bunna_assign()
        self.assertGreaterEqual(survey.bunna_assignment_count, 0)
