# -*- coding: utf-8 -*-
from odoo import fields, models

# Font Awesome 4.7 icons offered for categories
ICON_CHOICES = [
    ('fa-newspaper-o', 'Newspaper (News)'),
    ('fa-bell', 'Bell (Notification)'),
    ('fa-bullhorn', 'Megaphone (Announcement)'),
    ('fa-info-circle', 'Information'),
    ('fa-exclamation-triangle', 'Warning'),
    ('fa-calendar', 'Calendar (Event)'),
    ('fa-briefcase', 'Briefcase (Jobs)'),
    ('fa-graduation-cap', 'Graduation cap (Training)'),
    ('fa-users', 'People (Staff)'),
    ('fa-gift', 'Gift'),
    ('fa-trophy', 'Trophy (Achievement)'),
    ('fa-heartbeat', 'Health'),
    ('fa-money', 'Money (Payroll)'),
    ('fa-file-text-o', 'Document (Policy)'),
    ('fa-gavel', 'Gavel (Legal)'),
    ('fa-star', 'Star'),
]


class BunnaAnnouncementCategory(models.Model):
    _name = 'bunna.announcement.category'
    _description = 'Announcement Category'
    _order = 'sequence, id'

    name = fields.Char(string='Name', required=True, translate=True)
    sequence = fields.Integer(string='Sequence', default=10)
    color = fields.Char(string='Badge Color', default='#1d2b32')
    icon = fields.Selection(
        ICON_CHOICES, string='Icon', required=True, default='fa-newspaper-o',
        help="Shown on the website for posts of this category that have no cover image.")
    active = fields.Boolean(default=True)


class BunnaAnnouncementPriority(models.Model):
    _name = 'bunna.announcement.priority'
    _description = 'Announcement Priority'
    _order = 'sequence, id'

    name = fields.Char(string='Name', required=True, translate=True)
    sequence = fields.Integer(string='Sequence', default=10)
    color = fields.Char(string='Badge Color', default='#b32d2e')
    is_highlighted = fields.Boolean(
        string='Highlight on Website',
        help="Posts with this priority get a colored accent and a priority badge on the website.")
    active = fields.Boolean(default=True)
