from odoo import http
from odoo.http import request
from odoo.exceptions import AccessError, UserError
from ..models.reports import authorized


class ArtworkReports(http.Controller):
    @http.route('/my/artwork/<int:proof_id>/certificate/<int:decision_id>', type='http', auth='user', methods=['GET'])
    def certificate(self, proof_id, decision_id, **kw):
        try:
            # Authorize the proof first; never elevate a guessed decision before authorization.
            proof = request.env['gt.artwork.proof']._portal_proof(proof_id)
            docs = authorized(request.env, 'approval_certificate', [decision_id])
            if docs.proof_id != proof:
                return request.not_found()
            pdf, _ = request.env['ir.actions.report'].with_context(force_report_rendering=True)._render_qweb_pdf(
                'gt_artwork_proof_approval.report_approval_certificate', res_ids=[decision_id])
            request.env['gt.artwork.event']._record_event(proof, 'report_downloaded',
                f'Authenticated approval certificate download: decision #{decision_id}.', docs.version_id)
            return request.make_response(pdf, headers=[('Content-Type', 'application/pdf'),
                ('Content-Disposition', f'attachment; filename="approval-{decision_id}.pdf"'),
                ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff')])
        except (AccessError, UserError):
            return request.not_found()
