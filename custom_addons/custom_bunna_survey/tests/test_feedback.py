from odoo import SUPERUSER_ID, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBunnaFeedback(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.category = cls.env['bunna.feedback.category'].create({'name': 'Test', 'sla_days': 5})

    def _make(self):
        return self.env['bunna.feedback'].with_user(SUPERUSER_ID).sudo().with_context(
            mail_create_nosubscribe=True, mail_create_nolog=True, tracking_disable=True,
        ).create({
            'category_id': self.category.id,
            'subject': 'Cafeteria',
            'description': 'Great service but slow queue',
        })

    def test_reference_due_date_and_rounded_timestamp(self):
        fb = self._make()
        self.assertNotEqual(fb.name, 'New')
        self.assertEqual(fb.state, 'submitted')
        self.assertEqual(fb.due_date, fields.Date.add(fields.Date.context_today(fb), days=5))
        self.assertTrue(fb.submitted_at)
        self.assertEqual(fb.submitted_at.minute, 0)
        self.assertEqual(fb.submitted_at.second, 0)

    def test_anonymity_has_no_identity_or_tracking_code(self):
        fb = self._make()
        self.assertFalse(hasattr(fb, 'access_token'))
        self.assertFalse(hasattr(fb, 'reply_ids'))
        self.assertEqual(fb.create_uid.id, SUPERUSER_ID)
        self.assertEqual(fb.write_uid.id, SUPERUSER_ID)
        self.assertNotIn('partner_id', fb._fields)
        self.assertNotIn('email', fb._fields)
        self.assertNotIn('user_id', fb._fields)

    def test_hr_workflow_and_status_log(self):
        fb = self._make()
        fb.action_review()
        self.assertEqual(fb.state, 'review')
        fb.action_reviewed()
        self.assertEqual(fb.state, 'reviewed')
        with self.assertRaises(UserError):
            fb.action_actioned()
        fb.action_taken = 'Added second counter'
        fb.action_actioned()
        self.assertEqual(fb.state, 'actioned')
        self.assertTrue(fb.resolved_date)
        fb.action_close()
        self.assertEqual(fb.state, 'closed')
        self.assertEqual(len(fb.status_log_ids), 4)

    def test_overdue_search(self):
        fb = self._make()
        fb.due_date = '2000-01-01'
        self.assertTrue(fb.is_overdue)
        self.assertIn(fb, self.env['bunna.feedback'].sudo().search([('is_overdue', '=', True)]))
        self.assertNotIn(fb, self.env['bunna.feedback'].sudo().search([('is_overdue', '=', False)]))
