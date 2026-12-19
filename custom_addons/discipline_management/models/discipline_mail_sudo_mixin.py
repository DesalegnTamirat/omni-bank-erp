# -*- coding: utf-8 -*-
from odoo import models


class DisciplineMailSudoMixin(models.AbstractModel):
    """Ensure chatter message_post runs with sudo() while preserving the real author_id.

    Prevents hr_employee_custom/models/mail_notification_custom.py from raising
    AccessError on hr.employee when non-HR users (Auditors, Employees, Coaches,
    Committee Secretaries, etc.) trigger chatter notifications.
    """
    _name = 'discipline.mail.sudo.mixin'
    _description = 'Discipline Mail Sudo Mixin'

    def message_post(self, **kwargs):
        if not self.env.su:
            self.check_access('read')
            if 'author_id' not in kwargs and self.env.user.partner_id:
                kwargs['author_id'] = self.env.user.partner_id.id
        return super(DisciplineMailSudoMixin, self.sudo()).message_post(**kwargs)
