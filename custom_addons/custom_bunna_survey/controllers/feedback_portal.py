import hashlib
import io
import time
from collections import defaultdict, deque

from odoo import SUPERUSER_ID, http
from odoo.http import request

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

MAX_FILES = 3
MAX_FILE_SIZE = 5 * 1024 * 1024
RATE_LIMIT = 5            # submissions
RATE_WINDOW = 3600        # per hour, per source
_ATTEMPTS = defaultdict(deque)   # in-memory only: nothing about the sender is persisted


def _rate_limited():
    """In-memory, non-persistent limiter. Only a hash of the source is kept, in RAM, for one hour."""
    key = hashlib.sha256((request.httprequest.remote_addr or '').encode()).hexdigest()
    now = time.time()
    bucket = _ATTEMPTS[key]
    while bucket and now - bucket[0] > RATE_WINDOW:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT:
        return True
    bucket.append(now)
    return False


def _scrub_image(raw):
    """Re-encode an image from raw pixels, dropping EXIF/GPS and any other metadata."""
    if Image is None:
        raise ValueError("Image support unavailable")
    img = Image.open(io.BytesIO(raw))
    fmt = img.format
    if fmt not in ('PNG', 'JPEG', 'WEBP'):
        raise ValueError("Unsupported format")
    img.load()
    mode = 'RGB' if fmt == 'JPEG' else 'RGBA'
    img = img.convert(mode)
    clean = Image.new(mode, img.size)
    clean.putdata(list(img.getdata()))
    out = io.BytesIO()
    clean.save(out, format=fmt)
    return out.getvalue(), fmt


class FeedbackPortal(http.Controller):

    def _anon_env(self):
        # create_uid must never be the visitor, even when logged in; suppress chatter subscription/log.
        return request.env['bunna.feedback'].with_user(SUPERUSER_ID).sudo().with_context(
            mail_create_nosubscribe=True, mail_create_nolog=True, tracking_disable=True)

    def _form_values(self, **extra):
        values = {
            'categories': request.env['bunna.feedback.category'].sudo().search([('active', '=', True)]),
            'departments': request.env['hr.department'].sudo().search([]),
            'error': False,
        }
        values.update(extra)
        return values

    @http.route('/bunna/feedback', type='http', auth='public', methods=['GET'], website=True, sitemap=False)
    def feedback_form(self, **kw):
        return request.render('custom_bunna_survey.feedback_form', self._form_values())

    @http.route('/bunna/feedback/submit', type='http', auth='public', methods=['POST'],
                csrf=True, website=True, sitemap=False)
    def feedback_submit(self, **post):
        if post.get('website_url'):          # honeypot
            return request.render('custom_bunna_survey.feedback_form', self._form_values())
        if _rate_limited():
            return request.render('custom_bunna_survey.feedback_form', self._form_values(
                error="Too many submissions. Please try again later."))
        subject = (post.get('subject') or '').strip()
        description = (post.get('description') or '').strip()
        try:
            category = int(post.get('category_id') or 0)
        except ValueError:
            category = 0
        if not (subject and description and category):
            return request.render('custom_bunna_survey.feedback_form', self._form_values(
                error="Please fill in the category, subject and description."))
        vals = {
            'category_id': category,
            'subject': subject[:200],
            'description': description[:10000],
        }
        if post.get('department_id', '').isdigit():
            vals['department_id'] = int(post['department_id'])

        attachments = []
        files = request.httprequest.files.getlist('attachments')[:MAX_FILES]
        for storage in files:
            if not storage or not storage.filename:
                continue
            raw = storage.read(MAX_FILE_SIZE + 1)
            if len(raw) > MAX_FILE_SIZE:
                return request.render('custom_bunna_survey.feedback_form', self._form_values(
                    error="Each image must be 5 MB or smaller."))
            try:
                clean, fmt = _scrub_image(raw)
            except Exception:
                return request.render('custom_bunna_survey.feedback_form', self._form_values(
                    error="Only PNG, JPEG or WEBP images are accepted (to strip metadata)."))
            attachments.append((clean, fmt.lower()))

        feedback = self._anon_env().create(vals)
        Attachment = request.env['ir.attachment'].with_user(SUPERUSER_ID).sudo()
        for idx, (data, ext) in enumerate(attachments, start=1):
            Attachment.create({
                'name': f"attachment_{idx}.{ext}",
                'raw': data,
                'res_model': 'bunna.feedback',
                'res_id': feedback.id,
            })

        return request.render('custom_bunna_survey.feedback_thanks', {})
