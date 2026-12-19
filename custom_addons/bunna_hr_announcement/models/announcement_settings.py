# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

DEFAULT_PAGE_SIZE = 5
DEFAULT_SIGNED_BY = 'Bunna Bank S.C'


class BunnaAnnouncementSettings(models.Model):
    """Single-record settings (Announcements > Configuration > Website Settings)."""
    _name = 'bunna.announcement.settings'
    _description = 'Announcement Settings'

    name = fields.Char(default='Announcement Settings')
    page_size = fields.Integer(
        string='Announcements per Page', default=DEFAULT_PAGE_SIZE, required=True,
        help="How many announcements are listed on one page of the website. "
             "Older ones move to the next pages.")
    default_signed_by = fields.Char(
        string='Default "Signed By"', default=DEFAULT_SIGNED_BY,
        help="Pre-filled in the footer of every new announcement.")

    @api.constrains('page_size')
    def _check_page_size(self):
        for rec in self:
            if not 1 <= rec.page_size <= 50:
                raise ValidationError(_("Announcements per page must be between 1 and 50."))

    @api.model
    def _get_settings(self):
        return self.sudo().search([], limit=1)

    @api.model
    def get_page_size(self):
        return self._get_settings().page_size or DEFAULT_PAGE_SIZE

    @api.model
    def get_default_signed_by(self):
        return self._get_settings().default_signed_by or DEFAULT_SIGNED_BY