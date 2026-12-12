"""Authorization is enforced at renderer entry and again in QWeb value providers."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from .artwork import PROTECTED

PROTECTED.update({'notification_ids', 'notification_count'})

PREFIX = 'gt_artwork_proof_approval.'
REPORTS = {'approval_certificate': 'gt.artwork.approval',
           'production_release': 'gt.artwork.release', 'revision_history': 'gt.artwork.proof'}


def authorized(env, kind, ids):
    if not ids or not isinstance(ids, (list, tuple)) or len(ids) > 100:
        raise AccessError('Select between one and 100 authorized artwork documents.')
    user = env.user
    if user._is_public() or not user.active:
        raise AccessError('Artwork document unavailable.')
    docs = env[REPORTS[kind]].sudo().browse(ids).exists()
    if len(docs) != len(set(ids)):
        raise AccessError('Artwork document unavailable.')
    for doc in docs:
        proof = doc if kind == 'revision_history' else doc.proof_id
        if doc.company_id not in user.company_ids or doc.company_id not in env.companies:
            raise AccessError('Artwork document unavailable.')
        if user.share:
            if kind != 'approval_certificate':
                raise AccessError('Artwork document unavailable.')
            env['gt.artwork.proof']._portal_proof(proof.id)
        elif kind == 'production_release' and user.has_group(PREFIX + 'group_production') and not user.has_group(PREFIX + 'group_manager'):
            # Production access derives from a readable, exact historical binding.
            jobs = release_jobs(env, doc)
            if not jobs:
                raise AccessError('No authorized manufacturing binding for this release.')
        else:
            proof.with_user(user).check_access('read')
            doc.with_user(user).check_access('read')
        if kind == 'approval_certificate' and doc.decision != 'approved':
            raise UserError('Approval certificates require an approved customer decision.')
    return docs


def release_jobs(env, release):
    # Production users have no general binding/evidence ACL. Elevate only the
    # exact release's same-company binding IDs, then apply their real MO rules.
    bindings = env['gt.artwork.production.binding'].sudo().search([
        ('company_id', '=', release.company_id.id), ('release_id', '=', release.id)])
    return env['mrp.production'].search([('company_id', '=', release.company_id.id),
                                       ('id', 'in', bindings.production_id.ids)])


class ReportGuard(models.Model):
    _inherit = 'ir.actions.report'

    def _prepare_wkhtmltopdf_html(self, html, report_model=False):
        result = super()._prepare_wkhtmltopdf_html(html, report_model=report_model)
        if report_model not in REPORTS.values():
            return result
        bodies, ids, header, footer, paper = result
        # Adapt only our generated report HTML. The standard implementation's
        # full-path dot splitting loses headers when a parent is named .test.
        original = "var index = vars['webpage'].split('.', 4)[3];"
        replacement = r"""var match = (vars['webpage'] || '').match(/report\.body\.tmp\.(\d+)\./);
                          var index = match ? parseInt(match[1], 10) : 0;"""
        # QWeb returns Markup; its replace() escapes the search string's quotes.
        # These are trusted generated documents, so use ordinary text replacement.
        return bodies, ids, str(header).replace(original, replacement), str(footer).replace(original, replacement), paper

    def _artwork_guard(self, report_ref, ids):
        report = self._get_report(report_ref)
        if report.report_name.startswith(PREFIX):
            kind = report.report_name[len(PREFIX):]
            if kind in REPORTS:
                authorized(self.env, kind, [ids] if isinstance(ids, int) else ids)

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        self._artwork_guard(report_ref, res_ids)
        return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)

    def _render_qweb_html(self, report_ref, docids, data=None):
        self._artwork_guard(report_ref, docids)
        return super()._render_qweb_html(report_ref, docids, data=data)


class Certificate(models.AbstractModel):
    _name = 'report.gt_artwork_proof_approval.approval_certificate'
    _description = 'Authorized Artwork Approval Certificate'

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = authorized(self.env, 'approval_certificate', docids)
        return {'doc_ids': docs.ids, 'doc_model': docs._name, 'docs': docs,
                'generated_at': fields.Datetime.now(), 'report_kind': 'approval_certificate'}


class ProductionReport(models.AbstractModel):
    _name = 'report.gt_artwork_proof_approval.production_release'
    _description = 'Authorized Artwork Production Release Report'

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = authorized(self.env, 'production_release', docids)
        jobs = {doc.id: release_jobs(self.env, doc) for doc in docs}
        return {'doc_ids': docs.ids, 'doc_model': docs._name, 'docs': docs,
                'generated_at': fields.Datetime.now(), 'report_kind': 'production_release', 'production_jobs': jobs}


class HistoryReport(models.AbstractModel):
    _name = 'report.gt_artwork_proof_approval.revision_history'
    _description = 'Authorized Internal Artwork Revision History'

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = authorized(self.env, 'revision_history', docids)
        return {'doc_ids': docs.ids, 'doc_model': docs._name, 'docs': docs,
                'generated_at': fields.Datetime.now(), 'report_kind': 'revision_history'}


class Proof(models.Model):
    _inherit = 'gt.artwork.proof'

    notification_ids = fields.One2many('gt.artwork.notification', 'proof_id', readonly=True)
    notification_count = fields.Integer(compute='_compute_notification_count')

    def _compute_notification_count(self):
        for proof in self:
            proof.notification_count = self.env['gt.artwork.notification'].search_count([('proof_id', '=', proof.id)]) if proof.id else 0

    def action_notifications(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Notifications', 'res_model': 'gt.artwork.notification',
                'view_mode': 'list,form', 'domain': [('proof_id', '=', self.id)]}

    def action_audit_events(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Audit Events', 'res_model': 'gt.artwork.event',
                'view_mode': 'list,form', 'domain': [('proof_id', '=', self.id)]}

    def action_certificates(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Approval Certificates', 'res_model': 'gt.artwork.approval',
                'view_mode': 'list,form', 'domain': [('proof_id', '=', self.id), ('decision', '=', 'approved')]}

    def action_production_releases(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Production Releases', 'res_model': 'gt.artwork.release',
                'view_mode': 'list,form', 'domain': [('proof_id', '=', self.id)]}


class Production(models.Model):
    _inherit = 'mrp.production'

    def action_print_artwork_release(self):
        self.ensure_one()
        self.check_access('read')
        if self.company_id not in self.env.companies:
            raise AccessError('Manufacturing company is unavailable.')
        release = self.sudo().gt_artwork_binding_id.release_id
        authorized(self.env, 'production_release', release.ids)
        return self.env.ref(PREFIX+'report_production_release').report_action(release.ids)
