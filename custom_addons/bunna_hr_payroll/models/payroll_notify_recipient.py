# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class PayrollNotifyRecipient(models.Model):
    """Stores SMS/notification recipients for payroll CBS events."""
    _name = 'payroll.notify.recipient'
    _description = 'Payroll Notification Recipient'
    _table = 'payroll_notify_recipient'
    _rec_name = 'employee_name'
    _order = 'id desc'
    _log_access = False

    employee_name = fields.Char(
        string='Employee Name',
        size=150,
        required=True,
    )
    phone_number = fields.Char(
        string='Phone Number',
        size=20,
        required=True,
    )
    event_type = fields.Char(
        string='Event Type',
        size=40,
        required=True,
        default='GROUPED',
    )
    group_code = fields.Char(
        string='Group Code',
        size=10,
        help='Optional CBS group code (e.g. 10, 20). Leave empty if not restricted to a group.',
    )
    active = fields.Boolean(
        string='Active',
        default=True,
        required=True,
    )
    created_at = fields.Datetime(
        string='Created At',
        default=fields.Datetime.now,
        required=True,
        readonly=True,
    )

    def init(self):
        """Ensure the functional unique index matches the PostgreSQL schema."""
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_notify_recipient
            ON payroll_notify_recipient USING btree (
                phone_number,
                event_type,
                COALESCE(group_code, ''::character varying)
            );
        """)

    @api.constrains('phone_number', 'event_type', 'group_code')
    def _check_unique_recipient(self):
        for rec in self:
            norm_group = (rec.group_code or '').strip()
            self.env.cr.execute("""
                SELECT id FROM payroll_notify_recipient
                WHERE phone_number = %s
                  AND event_type = %s
                  AND COALESCE(group_code, '') = %s
                  AND id != %s
                LIMIT 1
            """, (rec.phone_number, rec.event_type, norm_group, rec.id))
            if self.env.cr.fetchone():
                raise ValidationError(_(
                    "A recipient with Phone Number '%s', Event Type '%s', and Group Code '%s' already exists."
                ) % (rec.phone_number, rec.event_type, norm_group or '(None)'))
