from werkzeug.exceptions import NotFound

from odoo import fields, http
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request
from odoo.http.stream import content_disposition
from odoo.addons.portal.controllers.portal import CustomerPortal, pager

from ..models.review import STATEMENT


class ArtworkPortal(CustomerPortal):
    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        if 'artwork_count' in counters:
            try:
                model = request.env['gt.artwork.proof']
                values['artwork_count'] = model.sudo().search_count(model._review_domain())
            except AccessError:
                values['artwork_count'] = 0
        return values

    def _proof(self, proof_id):
        try:
            return request.env['gt.artwork.proof']._portal_proof(proof_id)
        except (AccessError, ValueError):
            raise NotFound() from None

    def _version(self, proof, version_id):
        try:
            return proof._visible_version(version_id)
        except (AccessError, ValueError):
            raise NotFound() from None

    def _render(self, template, values, status=200):
        values.update(page_name='artwork')
        response = request.render('gt_artwork_proof_approval.' + template, values, status=status)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @http.route(['/my/artwork', '/my/artwork/page/<int:page>'], type='http', auth='user', methods=['GET'])
    def artwork_list(self, page=1, search='', filterby='all', **kw):
        model = request.env['gt.artwork.proof']
        try:
            domain = model._review_domain()
        except AccessError:
            raise NotFound() from None
        filters = {'all': 'All', 'in_review': 'Awaiting My Review', 'changes_requested': 'Changes Requested',
                   'approved': 'Approved', 'overdue': 'Overdue'}
        if filterby not in filters:
            filterby = 'all'
        if filterby == 'overdue':
            domain += [('state', '=', 'in_review'), ('review_deadline', '<', fields.Date.context_today(model))]
        elif filterby != 'all':
            domain += [('state', '=', filterby)]
        search = str(search)[:100]
        if search:
            domain += ['|', ('name', 'ilike', search), ('artwork_title', 'ilike', search)]
        pages = pager('/my/artwork', model.sudo().search_count(domain), page=page, step=20,
                      url_args={'search': search, 'filterby': filterby})
        proofs = model.sudo().search(domain, limit=20, offset=pages['offset'])
        return self._render('portal_artwork_list', dict(proofs=proofs, pager=pages, filters=filters,
                                                       filterby=filterby, search=search))

    @http.route('/my/artwork/<int:proof_id>', type='http', auth='user', methods=['GET'])
    def artwork_detail(self, proof_id, **kw):
        proof = self._proof(proof_id)
        versions = proof.version_ids.filtered(lambda v: v.approval_cycle > 0 and v.submitted_at and v.state in (
            'submitted', 'changes_requested', 'approved', 'superseded'))
        current = proof.current_version_id if proof.current_version_id in versions else versions[:1]
        return self._render('portal_artwork_detail', dict(proof=proof, versions=versions, version=current,
            comments=proof.comment_ids.filtered(lambda c: c.visibility == 'customer_visible' and c.version_id in versions),
            decisions=proof.approval_ids, statement=STATEMENT))

    @http.route('/my/artwork/<int:proof_id>/version/<int:version_id>', type='http', auth='user', methods=['GET'])
    def artwork_preview(self, proof_id, version_id, **kw):
        return self._file(proof_id, version_id, download=False)

    @http.route('/my/artwork/<int:proof_id>/download/<int:version_id>', type='http', auth='user', methods=['GET'])
    def artwork_download(self, proof_id, version_id, **kw):
        return self._file(proof_id, version_id, download=True)

    def _file(self, proof_id, version_id, download):
        proof = self._proof(proof_id)
        version = self._version(proof, version_id)
        try:
            version._verify_integrity()
        except ValidationError:
            return request.make_response('Artwork integrity verification failed. The artwork manager has been alerted.',
                status=409, headers=[('Content-Type', 'text/plain; charset=utf-8'), ('Cache-Control', 'private, no-store')])
        disposition = content_disposition(version.file_name)
        if not download:
            disposition = disposition.replace('attachment;', 'inline;', 1)
        return request.make_response(version.file_data.content, headers=[
            ('Content-Type', version.file_mimetype), ('Content-Disposition', disposition),
            ('X-Content-Type-Options', 'nosniff'), ('Cache-Control', 'private, no-store'),
            ('Content-Security-Policy', "sandbox; default-src 'none'; frame-ancestors 'self'"),
            ('X-Frame-Options', 'SAMEORIGIN')])

    @http.route('/my/artwork/<int:proof_id>/compare', type='http', auth='user', methods=['GET'])
    def artwork_compare(self, proof_id, left=0, right=0, **kw):
        proof = self._proof(proof_id)
        versions = [self._version(proof, left), self._version(proof, right)]
        return self._render('portal_artwork_compare', dict(proof=proof, versions=versions))

    @http.route('/my/artwork/<int:proof_id>/approve', type='http', auth='user', methods=['GET'])
    def artwork_confirmation(self, proof_id, version_id=0, cycle=0, **kw):
        proof = self._proof(proof_id)
        version = self._version(proof, version_id)
        if (proof.state != 'in_review' or proof.current_version_id != version or
                str(proof.approval_cycle) != str(cycle) or version.state != 'submitted'):
            return self._render('portal_artwork_error', {'message': 'This review is no longer current.'}, 409)
        return self._render('portal_artwork_confirm', dict(proof=proof, version=version, statement=STATEMENT))

    def _response(self, proof_id, operation, version_id=0, cycle=0, comment_text='', confirmation=None, **kw):
        # Always authorize even malformed POST requests; never disclose existence.
        self._proof(proof_id)
        try:
            request.env['gt.artwork.proof']._customer_response(proof_id, int(version_id), int(cycle),
                operation, text=comment_text, confirmed=confirmation == 'yes')
        except AccessError:
            raise NotFound() from None
        except (UserError, ValueError) as exc:
            message = str(exc) if isinstance(exc, UserError) else 'Invalid artwork request.'
            return self._render('portal_artwork_error', {'message': message}, 409)
        return request.redirect(f'/my/artwork/{proof_id}', code=303)

    @http.route('/my/artwork/<int:proof_id>/approve', type='http', auth='user', methods=['POST'], csrf=True)
    def artwork_approve(self, proof_id, **kw):
        return self._response(proof_id, 'approved', **kw)

    @http.route('/my/artwork/<int:proof_id>/request-changes', type='http', auth='user', methods=['POST'], csrf=True)
    def artwork_changes(self, proof_id, **kw):
        return self._response(proof_id, 'changes_requested', **kw)

    @http.route('/my/artwork/<int:proof_id>/comment', type='http', auth='user', methods=['POST'], csrf=True)
    def artwork_comment(self, proof_id, **kw):
        return self._response(proof_id, 'general', **kw)
