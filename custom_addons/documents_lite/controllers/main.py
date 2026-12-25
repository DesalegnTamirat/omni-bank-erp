import base64
import mimetypes
import time

from odoo import _, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

from ..models.dms_preview_render import render_office_preview_html


PREVIEW_AS_TEXT = {'application/json', 'application/xml', 'application/xhtml+xml'}
MAX_PW_ATTEMPTS = 5
PW_LOCKOUT_SECONDS = 60


class DmsController(http.Controller):

    def _get_readable_doc(self, doc_id):
        doc = request.env['dms.document'].browse(int(doc_id)).exists()
        if not doc or not doc.file:
            return None
        doc.check_access('read')
        return doc

    def _check_password_unlocked(self, doc):
        if doc.has_password and not doc._dms_is_unlocked(request.session):
            return request.make_json_response(
                {'error': 'Password verification is required for this document.'}, status=403)
        return None

    @http.route('/dms/upload', type='http', methods=['POST'], auth='user')
    def upload(self, folder_id=None, res_model=None, res_id=None, **kw):
        """Multi-file upload from the kanban / list drop zone and Upload button."""
        files = request.httprequest.files.getlist('ufile')
        try:
            Folder = request.env['dms.folder']
            folder = Folder.browse(int(folder_id)).exists() if folder_id and folder_id != 'false' else Folder
            res_id = int(res_id) if res_id and res_id != 'false' else False
            if res_model in (None, 'false', ''):
                res_model = False
            if res_model:
                if res_model not in request.env or not res_id:
                    raise UserError(_('Invalid linked record.'))
                request.env[res_model].browse(res_id).check_access('read')
            if not files:
                raise UserError(_('No file received.'))
            docs = request.env['dms.document'].dms_create_from_upload(
                files, folder=folder or None, res_model=res_model, res_id=res_id)
            return request.make_json_response({'success': True, 'ids': docs.ids})
        except (AccessError, UserError) as exc:
            return request.make_json_response({'error': {'message': str(exc)}})

    # -------------------------------------------------------- password verify
    @http.route('/dms/verify_password', type='jsonrpc', auth='user', methods=['POST'])
    def verify_password(self, document_id, password, **kw):
        """Check a document password with brute-force rate limiting and unlock in session."""
        doc = request.env['dms.document'].browse(int(document_id)).exists()
        try:
            if not doc:
                return {'ok': False, 'error': 'Document not found.'}
            doc.check_access('read')
        except AccessError:
            return {'ok': False, 'error': 'Document not found.'}
        if not doc.has_password:
            return {'ok': True}

        now = time.time()
        attempts = dict(request.session.get('dms_pw_attempts') or {})
        key = str(doc.id)
        entry = dict(attempts.get(key) or {})
        locked_until = float(entry.get('locked_until') or 0)
        if locked_until > now:
            wait = int(locked_until - now) + 1
            return {
                'ok': False,
                'error': _('Too many incorrect password attempts. Please try again in %(sec)d seconds.', sec=wait),
            }

        ok = doc._verify_file_password(password)
        if ok:
            attempts.pop(key, None)
            request.session['dms_pw_attempts'] = attempts
            unlocked = dict(request.session.get('dms_unlocked_docs') or {})
            unlocked[key] = doc._dms_password_fingerprint()
            request.session['dms_unlocked_docs'] = unlocked
            request.session.touch()
            return {'ok': True}

        count = int(entry.get('count') or 0) + 1
        if count >= MAX_PW_ATTEMPTS:
            attempts[key] = {'count': 0, 'locked_until': now + PW_LOCKOUT_SECONDS}
            request.session['dms_pw_attempts'] = attempts
            request.session.touch()
            return {
                'ok': False,
                'error': _('Too many incorrect password attempts. Please try again in %(sec)d seconds.', sec=PW_LOCKOUT_SECONDS),
            }
        attempts[key] = {'count': count, 'locked_until': 0}
        request.session['dms_pw_attempts'] = attempts
        request.session.touch()
        return {'ok': False}

    # ---------------------------------------------------- download guard
    @http.route('/dms/download/<int:doc_id>', type='http', auth='user', methods=['GET'])
    def guarded_download(self, doc_id, **kw):
        """Download route that respects allow_download flag and password lock."""
        try:
            doc = self._get_readable_doc(doc_id)
        except AccessError:
            return request.not_found()
        if not doc:
            return request.not_found()
        locked_resp = self._check_password_unlocked(doc)
        if locked_resp:
            return locked_resp
        if not doc._dms_can_download():
            return request.make_json_response(
                {'error': 'Downloading this document is not allowed.'}, status=403)
        stream = request.env['ir.binary']._get_stream_from(doc, 'file', filename_field='file_name')
        response = stream.get_response(as_attachment=True)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @http.route('/dms/version/download/<int:version_id>', type='http', auth='user', methods=['GET'])
    def guarded_version_download(self, version_id, **kw):
        """Download an archived version, enforcing parent document read, password unlock and download flag."""
        version = request.env['dms.document.version'].browse(version_id).exists()
        try:
            if not version or not version.file:
                return request.not_found()
            version.check_access('read')
            doc = version.document_id
            doc.check_access('read')
        except AccessError:
            return request.not_found()
        locked_resp = self._check_password_unlocked(doc)
        if locked_resp:
            return locked_resp
        if not doc._dms_can_download():
            return request.make_json_response(
                {'error': 'Downloading this document is not allowed.'}, status=403)
        stream = request.env['ir.binary']._get_stream_from(version, 'file', filename_field='file_name')
        response = stream.get_response(as_attachment=True)
        response.headers['Cache-Control'] = 'no-store'
        return response

    # ---------------------------------------------------------- inline preview
    @http.route('/dms/preview/<int:doc_id>', type='http', auth='user', methods=['GET'])
    def preview(self, doc_id, **kw):
        """Serve the file inline so the browser shows it instead of downloading it.

        The download flag only governs explicit downloads, a browser cannot show a file
        without receiving it. Risky types are served as plain text and, apart from PDF,
        inside a CSP sandbox so an uploaded HTML/SVG file can never run scripts.
        """
        try:
            doc = self._get_readable_doc(doc_id)
        except AccessError:
            return request.not_found()
        if not doc:
            return request.not_found()
        locked_resp = self._check_password_unlocked(doc)
        if locked_resp:
            return locked_resp
        stream = request.env['ir.binary']._get_stream_from(doc, 'file', filename_field='file_name')
        response = stream.get_response(as_attachment=False)
        mimetype = (doc.mimetype or '').lower()
        if (mimetype.startswith('text/') and mimetype != 'text/plain') or mimetype in PREVIEW_AS_TEXT:
            response.headers['Content-Type'] = 'text/plain; charset=utf-8'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Cache-Control'] = 'private, no-store'
        if mimetype != 'application/pdf':
            response.headers['Content-Security-Policy'] = 'sandbox'
        return response

    @http.route('/dms/preview_office/<int:doc_id>', type='http', auth='user', methods=['GET'])
    def preview_office(self, doc_id, **kw):
        """Render Excel, Word, PowerPoint, OpenDocument, RTF and CSV files as safe sandboxed HTML."""
        try:
            doc = self._get_readable_doc(doc_id)
        except AccessError:
            return request.not_found()
        if not doc:
            return request.not_found()
        locked_resp = self._check_password_unlocked(doc)
        if locked_resp:
            return locked_resp
        raw = base64.b64decode(doc.file)
        html_body = render_office_preview_html(raw, doc.file_name or doc.name, doc.mimetype)
        return request.make_response(
            html_body,
            headers=[
                ('Content-Type', 'text/html; charset=utf-8'),
                ('Content-Security-Policy', 'sandbox'),
                ('X-Content-Type-Options', 'nosniff'),
                ('Cache-Control', 'private, no-store'),
            ],
        )

    # ---------------------------------------------- universal preview (all modules)
    def _universal_preview_guard(self):
        if not request.env['dms.config.settings'].is_universal_preview_enabled():
            return request.make_json_response(
                {'error': _('Universal document preview is disabled in Documents Configuration.')},
                status=403,
            )
        return None

    @staticmethod
    def _guess_mime(filename, raw=None):
        mime = mimetypes.guess_type(filename or '')[0] or ''
        if mime and mime != 'application/octet-stream':
            return mime.lower()
        if raw:
            if raw.startswith(b'%PDF-'):
                return 'application/pdf'
            if raw.startswith(b'\x89PNG\r\n\x1a\n'):
                return 'image/png'
            if raw.startswith(b'\xff\xd8\xff'):
                return 'image/jpeg'
            if raw.startswith((b'GIF87a', b'GIF89a')):
                return 'image/gif'
            if raw.startswith(b'RIFF') and raw[8:12] == b'WEBP':
                return 'image/webp'
            if raw.startswith(b'BM'):
                return 'image/bmp'
            if raw.startswith(b'{\\rtf'):
                return 'application/rtf'
        return 'application/octet-stream'

    def _build_inline_response(self, raw, filename, mimetype):
        mime = (mimetype or self._guess_mime(filename, raw)).lower()
        if (mime.startswith('text/') and mime != 'text/plain') or mime in PREVIEW_AS_TEXT:
            content_type = 'text/plain; charset=utf-8'
        else:
            content_type = mime
        headers = [
            ('Content-Type', content_type),
            ('Content-Disposition', 'inline'),
            ('X-Content-Type-Options', 'nosniff'),
            ('Cache-Control', 'private, no-store'),
        ]
        if mime != 'application/pdf':
            headers.append(('Content-Security-Policy', 'sandbox'))
        return request.make_response(raw, headers=headers)

    def _build_office_response(self, raw, filename, mimetype):
        mime = (mimetype or self._guess_mime(filename, raw)).lower()
        html_body = render_office_preview_html(raw, filename, mime)
        return request.make_response(
            html_body,
            headers=[
                ('Content-Type', 'text/html; charset=utf-8'),
                ('Content-Security-Policy', 'sandbox'),
                ('X-Content-Type-Options', 'nosniff'),
                ('Cache-Control', 'private, no-store'),
            ],
        )

    def _load_universal_attachment(self, attachment_id):
        att = request.env['ir.attachment'].with_context(bin_size=False).browse(int(attachment_id)).exists()
        if not att:
            return None, None, None
        att.check_access('read')
        if att.res_model and att.res_id and att.res_model in request.env:
            request.env[att.res_model].browse(att.res_id).check_access('read')
        if not att.datas:
            return None, None, None
        raw = base64.b64decode(att.datas)
        filename = att.name or f'attachment_{att.id}'
        mimetype = att.mimetype or self._guess_mime(filename, raw)
        return raw, filename, mimetype

    def _load_universal_field(self, model_name, res_id, field_name, filename_field=None):
        if model_name not in request.env:
            return None, None, None
        model = request.env[model_name].with_context(bin_size=False)
        field = model._fields.get(field_name)
        if not field or field.type != 'binary':
            return None, None, None
        record = model.browse(int(res_id)).exists()
        if not record:
            return None, None, None
        record.check_access('read')
        data = record[field_name]
        if not data:
            return None, None, None
        raw = base64.b64decode(data)
        filename = ''
        if filename_field and filename_field in model._fields:
            fname_val = record[filename_field]
            if isinstance(fname_val, str) and fname_val.strip():
                filename = fname_val.strip()
        if not filename:
            filename = f'{field_name}_{record.id}'
        mimetype = self._guess_mime(filename, raw)
        return raw, filename, mimetype

    @http.route('/dms/universal/field_meta', type='jsonrpc', auth='user', methods=['POST'])
    def universal_field_meta(self, model, res_id, field, filename_field=None, **kw):
        if not request.env['dms.config.settings'].is_universal_preview_enabled():
            return {'enabled': False}
        try:
            raw, filename, mimetype = self._load_universal_field(model, res_id, field, filename_field=filename_field)
        except AccessError:
            return {'enabled': True, 'found': False}
        if raw is None:
            return {'enabled': True, 'found': False}
        ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
        if not ext and mimetype == 'application/pdf':
            ext = 'pdf'
        elif not ext and mimetype.startswith('image/'):
            ext = mimetype.split('/', 1)[1].replace('jpeg', 'jpg')
        return {
            'enabled': True,
            'found': True,
            'fileName': filename,
            'mimetype': mimetype,
            'extension': ext,
            'size': len(raw),
        }

    @http.route('/dms/universal/preview/attachment/<int:attachment_id>', type='http', auth='user', methods=['GET'])
    def universal_preview_attachment(self, attachment_id, **kw):
        guard = self._universal_preview_guard()
        if guard:
            return guard
        try:
            raw, filename, mimetype = self._load_universal_attachment(attachment_id)
        except AccessError:
            return request.not_found()
        if raw is None:
            return request.not_found()
        return self._build_inline_response(raw, filename, mimetype)

    @http.route('/dms/universal/preview_office/attachment/<int:attachment_id>', type='http', auth='user', methods=['GET'])
    def universal_preview_office_attachment(self, attachment_id, **kw):
        guard = self._universal_preview_guard()
        if guard:
            return guard
        try:
            raw, filename, mimetype = self._load_universal_attachment(attachment_id)
        except AccessError:
            return request.not_found()
        if raw is None:
            return request.not_found()
        return self._build_office_response(raw, filename, mimetype)

    @http.route('/dms/universal/preview/field/<string:model>/<int:res_id>/<string:field>', type='http', auth='user', methods=['GET'])
    def universal_preview_field(self, model, res_id, field, filename_field=None, **kw):
        guard = self._universal_preview_guard()
        if guard:
            return guard
        try:
            raw, filename, mimetype = self._load_universal_field(model, res_id, field, filename_field=filename_field)
        except AccessError:
            return request.not_found()
        if raw is None:
            return request.not_found()
        return self._build_inline_response(raw, filename, mimetype)

    @http.route('/dms/universal/preview_office/field/<string:model>/<int:res_id>/<string:field>', type='http', auth='user', methods=['GET'])
    def universal_preview_office_field(self, model, res_id, field, filename_field=None, **kw):
        guard = self._universal_preview_guard()
        if guard:
            return guard
        try:
            raw, filename, mimetype = self._load_universal_field(model, res_id, field, filename_field=filename_field)
        except AccessError:
            return request.not_found()
        if raw is None:
            return request.not_found()
        return self._build_office_response(raw, filename, mimetype)
