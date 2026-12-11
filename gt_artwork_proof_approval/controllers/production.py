from odoo import http
from odoo.http import request
from odoo.http.stream import content_disposition
from odoo.exceptions import AccessError, UserError
import base64


class ProductionDownload(http.Controller):
    @http.route('/artwork/production/<int:production_id>/released', type='http', auth='user', methods=['GET'])
    def released_artwork(self, production_id):
        try:
            job = request.env['mrp.production'].browse(production_id).exists()
            if not job:
                return request.not_found()
            version = job._artwork_download()
            data = version.file_data
            # Odoo 20 BinaryBytes is already raw; BinaryBase64 must be decoded.
            from odoo.tools import BinaryBytes
            raw = bytes(data) if isinstance(data, BinaryBytes) else base64.b64decode(data)
            return request.make_response(raw, headers=[('Content-Type', version.file_mimetype),
                ('Content-Disposition', content_disposition(version.file_name)),
                ('X-Content-Type-Options', 'nosniff'), ('Cache-Control', 'private, no-store'),
                ('Content-Security-Policy', "sandbox; default-src 'none'")])
        except (AccessError, UserError):
            return request.not_found()
