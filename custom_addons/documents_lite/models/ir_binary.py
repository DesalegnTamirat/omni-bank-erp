from odoo import _, models
from odoo.exceptions import AccessError
from odoo.http import request
from odoo.tools import str2bool


class IrBinary(models.AbstractModel):
    _inherit = 'ir.binary'

    def _get_stream_from(self, record, field_name='raw', filename=None, filename_field='name',
                         mimetype=None, default_mimetype='application/octet-stream'):
        if record._name in ('dms.document', 'dms.document.version'):
            doc = record if record._name == 'dms.document' else record.document_id
            # /web/content?download=true passes download in query args (or download_attachments in context).
            is_download = bool(record.env.context.get('download_attachments'))
            session = None
            try:
                if request and request.httprequest:
                    if not is_download:
                        is_download = str2bool(request.httprequest.args.get('download', False) or False)
                    session = request.session
            except (RuntimeError, ValueError):
                pass
            if is_download and not doc._dms_can_download():
                raise AccessError(_('Downloading this document is not allowed.'))
            if not record.env.su and doc.has_password and not doc._dms_is_unlocked(session):
                raise AccessError(_('Password verification is required for this document.'))
        return super()._get_stream_from(
            record, field_name, filename, filename_field, mimetype, default_mimetype)
