# -*- coding: utf-8 -*-
import base64
import re

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import html2plaintext
from odoo.tools.mimetypes import guess_mimetype

from .announcement_attachment import MAX_FILES

DEFAULT_FOOTER = "For any questions, please contact the Human Resources Department."
LINK_RE = re.compile(r'^(https?://\S+|/\S*)$', re.IGNORECASE)
ALLOWED_IMAGE_MIMETYPES = {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}
GROUP_DRAFTER = 'bunna_hr_announcement.group_announcement_drafter'
GROUP_PUBLISHER = 'bunna_hr_announcement.group_announcement_publisher'
GROUP_ADMIN = 'bunna_hr_announcement.group_announcement_manager'


class BunnaAnnouncement(models.Model):
    _name = 'bunna.announcement'
    _description = 'Website Announcement'
    _inherit = ['mail.thread']
    _order = 'date_published desc, id desc'
    _mail_post_access = 'read'  # anyone who can see a post may comment in its history

    @api.model
    def _default_category(self):
        return self.env['bunna.announcement.category'].search([], limit=1).id

    @api.model
    def _default_priority(self):
        return self.env['bunna.announcement.priority'].search([], limit=1).id

    @api.model
    def _default_signed_by(self):
        return self.env['bunna.announcement.settings'].get_default_signed_by()

    # ---- Header -------------------------------------------------------
    name = fields.Char(string='Title', required=True, tracking=True)
    summary = fields.Text(
        string='Summary',
        help="One or two lines shown on the announcements list page. "
             "If empty, the beginning of the content is used.")
    category_id = fields.Many2one(
        'bunna.announcement.category', string='Category', required=True,
        default=_default_category, tracking=True, ondelete='restrict')
    priority_id = fields.Many2one(
        'bunna.announcement.priority', string='Priority', required=True,
        default=_default_priority, tracking=True, ondelete='restrict')
    is_highlighted = fields.Boolean(related='priority_id.is_highlighted', string='Highlighted')
    image = fields.Image(
        string='Cover Image', max_width=1280, max_height=1280,
        help="Optional. Shown before the text on the website. "
             "If empty, the category icon is shown instead.")
    image_256 = fields.Image(
        related='image', max_width=256, max_height=256, store=True, string='Thumbnail')
    has_image = fields.Boolean(compute='_compute_has_image', store=True)

    # ---- Content ------------------------------------------------------
    body = fields.Html(string='Content', required=True, sanitize=True)

    # ---- Optional link ------------------------------------------------
    link_url = fields.Char(
        string='Link URL',
        help="Optional. Shown as a button on the announcement page. "
             "Use a full address (https://...) or a site path (/jobs).")
    link_label = fields.Char(string='Button Text', help="Defaults to 'Open link'.")

    # ---- Attachments --------------------------------------------------
    attachment_ids = fields.One2many(
        'bunna.announcement.attachment', 'announcement_id', string='Attachments')
    attachment_count = fields.Integer(compute='_compute_attachment_count')
    allow_download = fields.Boolean(
        string='Allow Download', default=True, tracking=True,
        help="On: employees can view and download the attachments.\n"
             "Off: employees can only view PDF/image attachments in the browser.")

    # ---- Footer -------------------------------------------------------
    footer_note = fields.Text(string='Footer Note', default=DEFAULT_FOOTER)
    signed_by = fields.Char(string='Signed By', default=_default_signed_by)

    # ---- Publishing ---------------------------------------------------
    state = fields.Selection(
        [('draft', 'Draft'), ('published', 'Published'), ('revoked', 'Revoked')],
        string='Status', default='draft', required=True, tracking=True, copy=False)
    date_published = fields.Datetime(
        string='Publish Date', copy=False, tracking=True,
        help="Shown on the website from this date. Leave empty to publish immediately.")
    date_expire = fields.Datetime(
        string='Expiry Date', tracking=True,
        help="Optional. After this date the announcement disappears from the website.")
    author_id = fields.Many2one(
        'res.users', string='Created By', default=lambda self: self.env.user,
        readonly=True, copy=False)
    published_by = fields.Many2one('res.users', string='Published By', readonly=True, copy=False)
    revoked_by = fields.Many2one('res.users', string='Revoked By', readonly=True, copy=False)

    is_visible_on_website = fields.Boolean(
        string='Visible on Website', compute='_compute_is_visible_on_website')
    excerpt = fields.Text(string='Excerpt', compute='_compute_excerpt')
    live_status = fields.Selection(
        [('draft', 'Draft'), ('scheduled', 'Scheduled'), ('live', 'Live'),
         ('expired', 'Expired'), ('revoked', 'Revoked')],
        string='Website Status', compute='_compute_live_status', search='_search_live_status',
        help="What employees see right now: Live = visible on the website, "
             "Scheduled = waiting for its publish date, Expired = past its expiry date.")
    active = fields.Boolean(default=True, tracking=True,
                            help="Archive an announcement to hide it everywhere without deleting it.")
    can_edit = fields.Boolean(compute='_compute_can_edit')

    @api.constrains('date_published', 'date_expire')
    def _check_dates(self):
        for rec in self:
            if rec.date_published and rec.date_expire and rec.date_expire <= rec.date_published:
                raise ValidationError(_("The expiry date must be after the publish date."))

    @api.constrains('link_url')
    def _check_link_url(self):
        # Only http(s) links or site paths: blocks javascript:/data: URLs.
        for rec in self:
            if rec.link_url and not LINK_RE.match(rec.link_url.strip()):
                raise ValidationError(_(
                    "The link must start with http://, https:// or / (for a page on this website)."))

    @api.depends('image')
    def _compute_has_image(self):
        for rec in self:
            rec.has_image = bool(rec.image)

    @api.constrains('image')
    def _check_image_type(self):
        # Only common bitmap formats: SVG and other types are refused (safety).
        for rec in self:
            if rec.image:
                head = base64.b64decode(rec.image[:2048])
                if guess_mimetype(head) not in ALLOWED_IMAGE_MIMETYPES:
                    raise ValidationError(_("The cover image must be a PNG, JPG, GIF or WebP file."))

    @api.constrains('allow_download', 'attachment_ids')
    def _check_attachments(self):
        for rec in self:
            if len(rec.attachment_ids) > MAX_FILES:
                raise ValidationError(_("An announcement can have at most %s attachments.", MAX_FILES))
            if not rec.allow_download and any(not a.is_viewable for a in rec.attachment_ids):
                raise ValidationError(_(
                    "Downloads are disabled, so attachments must be PDF or image files "
                    "(Word and Excel files cannot be viewed online). "
                    "Remove those files or allow downloads."))

    @api.depends('attachment_ids')
    def _compute_attachment_count(self):
        for rec in self:
            rec.attachment_count = len(rec.attachment_ids)

    @api.depends('state', 'date_published', 'date_expire')
    def _compute_is_visible_on_website(self):
        now = fields.Datetime.now()
        for rec in self:
            rec.is_visible_on_website = bool(
                rec.state == 'published'
                and (not rec.date_published or rec.date_published <= now)
                and (not rec.date_expire or rec.date_expire > now)
            )

    @api.depends('state', 'create_uid')
    @api.depends_context('uid')
    def _compute_can_edit(self):
        user = self.env.user
        is_admin = user.has_group(GROUP_ADMIN)
        is_drafter = user.has_group(GROUP_DRAFTER)
        for rec in self:
            if is_admin:
                rec.can_edit = True
            elif is_drafter:
                rec.can_edit = rec.state == 'draft' and (not rec.create_uid or rec.create_uid == user)
            else:
                rec.can_edit = False

    @api.depends('state', 'date_published', 'date_expire')
    def _compute_live_status(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.state != 'published':
                rec.live_status = rec.state  # draft / revoked
            elif rec.date_published and rec.date_published > now:
                rec.live_status = 'scheduled'
            elif rec.date_expire and rec.date_expire <= now:
                rec.live_status = 'expired'
            else:
                rec.live_status = 'live'

    @api.model
    def _search_live_status(self, operator, value):
        all_values = ['draft', 'scheduled', 'live', 'expired', 'revoked']
        values = list(value) if isinstance(value, (list, tuple, set)) else [value]
        if operator in ('=', 'in'):
            wanted = values
        elif operator in ('!=', 'not in'):
            wanted = [v for v in all_values if v not in values]
        else:
            raise UserError(_("This search is not supported on Website Status."))
        now = fields.Datetime.now()
        domains = {
            'draft': [('state', '=', 'draft')],
            'revoked': [('state', '=', 'revoked')],
            'scheduled': [('state', '=', 'published'), ('date_published', '>', now)],
            'expired': [('state', '=', 'published'), ('date_expire', '!=', False),
                        ('date_expire', '<=', now)],
            'live': [('state', '=', 'published'),
                     '|', ('date_published', '=', False), ('date_published', '<=', now),
                     '|', ('date_expire', '=', False), ('date_expire', '>', now)],
        }
        ids = set()
        for key in wanted:
            if key in domains:
                ids.update(self.search(domains[key]).ids)
        return [('id', 'in', list(ids))]

    @api.depends('summary', 'body')
    def _compute_excerpt(self):
        for rec in self:
            if rec.summary:
                rec.excerpt = rec.summary
                continue
            text = ' '.join(html2plaintext(rec.body or '').split())
            rec.excerpt = text[:220] + ('…' if len(text) > 220 else '')

    @api.model
    def _website_domain(self):
        """Single source of truth for what employees may see on the website."""
        now = fields.Datetime.now()
        return [
            ('state', '=', 'published'),
            ('date_published', '<=', now),
            '|', ('date_expire', '=', False), ('date_expire', '>', now),
        ]

    # ---- Roles: enforced on the server, not only by hidden buttons ----------
    def _is_privileged(self):
        """Publishers (and the system itself) may change the publishing state."""
        return self.env.su or self.env.user.has_group(GROUP_PUBLISHER)

    def _check_publisher(self):
        if not self._is_privileged():
            raise AccessError(_("Only Announcement Publishers can publish, revoke or expire announcements."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self._is_privileged():
            for vals in vals_list:
                if vals.get('state', 'draft') != 'draft' or vals.get('published_by') or vals.get('revoked_by'):
                    raise AccessError(_("Drafters can only create draft announcements."))
        return super().create(vals_list)

    def write(self, vals):
        if not self._is_privileged():
            changes_state = 'state' in vals and any(rec.state != vals['state'] for rec in self)
            if changes_state or {'published_by', 'revoked_by'} & set(vals):
                raise AccessError(_("Only Announcement Publishers can publish, revoke or expire announcements."))
        return super().write(vals)

    def action_publish(self):
        self._check_publisher()
        for rec in self.sudo():
            rec.write({
                'state': 'published',
                'published_by': self.env.uid,
                'revoked_by': False,
                'date_published': rec.date_published or fields.Datetime.now(),
            })

    def action_revoke(self):
        self._check_publisher()
        self.sudo().write({'state': 'revoked', 'revoked_by': self.env.uid})

    def action_set_draft(self):
        self._check_publisher()
        self.sudo().write({'state': 'draft'})

    def action_expire_now(self):
        """Take a live announcement off the website now, keeping the record."""
        self._check_publisher()
        self.sudo().write({'date_expire': fields.Datetime.now()})

    def unlink(self):
        if not self.env.context.get('module_uninstall'):
            raise UserError(_(
                "Announcements cannot be deleted. Archive the announcement, "
                "or set an expiry date (or use Expire Now), instead."))
        return super().unlink()
