"""Append-only production authorization and the shared readiness policy."""
import logging
import hashlib

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .artwork import ArtworkProof, PROTECTED
from .review import text_value

_logger = logging.getLogger(__name__)
PROTECTED.update({'release_id', 'release_ids'})
MANAGER = 'gt_artwork_proof_approval.group_manager'
ARTWORK_STATUS = [
    ('not_required', 'Not Required'), ('proof_missing', 'Artwork Missing'),
    ('approval_pending', 'Pending Customer Approval'), ('changes_requested', 'Changes Requested'),
    ('approval_invalid', 'Invalid Customer Approval'), ('revision_pending', 'Revision Pending'),
    ('release_missing', 'Approved — Awaiting Release'), ('release_invalid', 'Invalid Production Release'),
    ('version_mismatch', 'Artwork Version Mismatch'), ('customer_mismatch', 'Customer Mismatch'),
    ('product_mismatch', 'Product / Variant Mismatch'), ('company_mismatch', 'Company Mismatch'),
    ('source_ambiguous', 'Ambiguous Sales Demand'), ('file_integrity_failure', 'Integrity Failure'),
    ('production_hold', 'Production Hold'), ('ready', 'Released for Production')]


def manager(record):
    if not record.env.user.has_group(MANAGER):
        raise AccessError('An Artwork Manager is required.')
    record.check_access('read')
    if record.company_id not in record.env.companies:
        raise AccessError('Artwork company is not authorized.')


class ImmutableEvidence(models.AbstractModel):
    _name = 'gt.artwork.immutable'
    _description = 'Artwork immutable evidence'

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError('Evidence requires a controlled artwork operation.')

    def write(self, vals):
        raise AccessError('Artwork evidence is immutable.')

    def unlink(self):
        raise AccessError('Artwork evidence cannot be deleted.')

    def copy(self, default=None):
        raise AccessError('Artwork evidence cannot be copied.')

    @api.model
    def _append(self, values):
        # Private RPC-inaccessible entry; context defaults cannot forge evidence.
        return super(ImmutableEvidence, self.with_context({}).sudo()).create(values)


class Release(models.Model):
    _name = 'gt.artwork.release'
    _description = 'Artwork Production Release'
    _inherit = 'gt.artwork.immutable'
    _check_company_auto = True
    _order = 'id desc'

    name = fields.Char(required=True)
    proof_id = fields.Many2one('gt.artwork.proof', required=True, ondelete='restrict', check_company=True)
    version_id = fields.Many2one('gt.artwork.version', required=True, ondelete='restrict', check_company=True)
    approval_id = fields.Many2one('gt.artwork.approval', required=True, ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    partner_id = fields.Many2one('res.partner', required=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, ondelete='restrict', check_company=True)
    sale_order_id = fields.Many2one('sale.order', ondelete='restrict', check_company=True)
    sale_order_line_id = fields.Many2one('sale.order.line', ondelete='restrict', check_company=True)
    approval_cycle = fields.Integer(required=True)
    released_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    releaser_name_snapshot = fields.Char()
    released_at = fields.Datetime(required=True)
    release_note = fields.Text(required=True)
    file_name_snapshot = fields.Char(required=True)
    file_mimetype_snapshot = fields.Char(required=True)
    file_size_snapshot = fields.Integer(required=True)
    file_checksum_snapshot = fields.Char(required=True)
    proof_reference_snapshot = fields.Char(required=True)
    artwork_version_snapshot = fields.Char(required=True)
    customer_name_snapshot = fields.Char(required=True)
    product_name_snapshot = fields.Char(required=True)
    sale_order_reference_snapshot = fields.Char()
    approval_datetime_snapshot = fields.Datetime(required=True)
    approver_name_snapshot = fields.Char(required=True)
    effective = fields.Boolean(compute='_compute_effective', search='_search_effective')
    revocation_ids = fields.One2many('gt.artwork.release.revocation', 'release_id', readonly=True)

    _cycle_unique = models.Constraint('UNIQUE(proof_id, approval_cycle)', 'A release already exists for this approval cycle.')
    _name_unique = models.Constraint('UNIQUE(company_id, name)', 'Release reference must be unique.')

    @api.depends('revocation_ids', 'proof_id.release_id', 'proof_id.state')
    def _compute_effective(self):
        revoked = self.env['gt.artwork.release.revocation'].sudo().search([('release_id', 'in', self.ids)]).release_id
        for record in self:
            record.effective = record not in revoked and record.proof_id.release_id == record and record.proof_id.state == 'released'

    @api.model
    def _search_effective(self, operator, value):
        if operator not in ('in', 'not in', '=', '!='):
            return NotImplemented
        active = self.sudo().search([]).filtered('effective').ids
        positive = bool(value if isinstance(value, bool) else True in value)
        if operator in ('!=', 'not in'):
            positive = not positive
        return [('id', 'in' if positive else 'not in', active)]


class ReleaseRevocation(models.Model):
    _name = 'gt.artwork.release.revocation'
    _description = 'Artwork Release Revocation'
    _inherit = 'gt.artwork.immutable'
    release_id = fields.Many2one('gt.artwork.release', required=True, ondelete='restrict')
    company_id = fields.Many2one('res.company', required=True)
    reason = fields.Text(required=True)
    user_id = fields.Many2one('res.users', required=True, ondelete='restrict')
    revoked_at = fields.Datetime(required=True)
    _release_unique = models.Constraint('UNIQUE(release_id)', 'Release has already been revoked.')


class Readiness(models.AbstractModel):
    _name = 'gt.artwork.readiness'
    _description = 'Central Artwork Readiness Policy'

    @api.model
    def _evaluate(self, required, proof, company, product, partner=None, line=None,
                  release=None, binding=None, hold=False, integrity=False, need_release=True, historical=False, recorded=None):
        result = dict(required=bool(required), ready=False, code='', explanation='',
                      proof=proof, version=proof.approved_version_id, release=release or proof.release_id)

        def block(code, message):
            result.update(code=code, explanation=message)
            return result

        if not required:
            result.update(ready=True)
            return block('not_required', 'Not Required')
        if hold:
            return block('production_hold', 'Production Hold: resolve the artwork hold before continuing.')
        if not proof or not proof.active:
            return block('proof_missing', 'Artwork Missing: create or associate an artwork proof.')
        if proof.company_id != company:
            return block('company_mismatch', 'Artwork and production companies differ.')
        if proof.product_id != product:
            return block('product_mismatch', 'Artwork and production products or variants differ.')
        if partner and proof.partner_id != partner:
            return block('customer_mismatch', 'Artwork and intended customers differ.')
        if line and (proof.sale_order_line_id != line or proof.sale_order_id != line.order_id):
            return block('source_ambiguous', 'Artwork does not belong to this sales demand.')
        version = binding.version_id if historical and binding else proof.approved_version_id
        result['version'] = version
        if proof.state == 'changes_requested' and not historical:
            return block('changes_requested', 'Changes Requested: fresh customer approval is required.')
        if not version or (not historical and proof.state not in ('approved', 'released')):
            return block('revision_pending' if proof.last_approved_version_id else 'approval_pending',
                         'Revision Pending: fresh customer approval required.' if proof.last_approved_version_id else 'Pending Customer Approval')
        if recorded is not None:
            approval = recorded['approvals'].get((proof.id, version.id, proof.approval_cycle))
        else:
            approval = self.env['gt.artwork.approval'].sudo().search([
                ('proof_id', '=', proof.id), ('version_id', '=', version.id), ('decision', '=', 'approved'),
                ('approval_cycle', '=', binding.approval_cycle if historical and binding else proof.approval_cycle)], limit=1)
        if (not approval or version.proof_id != proof or version.company_id != company or
                approval.company_id != company or version.approval_cycle != approval.approval_cycle):
            return block('approval_invalid', 'Valid customer approval evidence is required.')
        if not historical and (version != proof.current_version_id or version.state != 'approved'):
            return block('version_mismatch', 'Selected artwork is not the current approved version.')
        result['approval'] = approval
        release = result['release']
        if need_release:
            if not release:
                return block('release_missing', 'Approved — Awaiting Release: obtain manager release before production.')
            if (release.proof_id != proof or release.version_id != version or release.approval_id != approval
                    or release.approval_cycle != approval.approval_cycle or release.company_id != company
                    or release.partner_id != proof.partner_id or release.product_id != product
                    or release.sale_order_line_id != proof.sale_order_line_id):
                return block('release_invalid', 'Production release does not match the approved artwork and sales demand.')
            if not historical and (not release.effective or proof.release_id != release):
                return block('release_invalid', 'Production release is revoked or no longer effective.')
        checksums = [version.file_checksum, approval.file_checksum_snapshot]
        if release and need_release:
            checksums.append(release.file_checksum_snapshot)
        if binding:
            if (binding.proof_id != proof or binding.version_id != version or binding.release_id != release
                    or binding.approval_id != approval or binding.company_id != company):
                return block('version_mismatch', 'The manufacturing binding does not match the authorized production release. Controlled rebinding is required.')
            checksums.append(binding.file_checksum_snapshot)
        try:
            if recorded is not None and version.id in recorded['incidents']:
                return block('file_integrity_failure', 'Recorded integrity failure. Ask a manager to verify the restored file.')
            if not integrity and recorded is None:
                # UI and search results also detect byte corruption, without
                # notifications or audit writes during computed evaluation.
                binary = version.with_context(bin_size=False).file_data
                checksums.append(hashlib.sha256(binary.content).hexdigest() if binary else '')
            if len(set(checksums)) != 1:
                if integrity:
                    version._notify_integrity_failure()
                raise ValidationError('Evidence checksum mismatch.')
            if integrity:
                version.with_context(bin_size=False)._verify_integrity()
        except ValidationError:
            if integrity:
                _logger.error('manufacturing_integrity_failure proof=%s version=%s actor=%s', proof.id, version.id, self.env.uid)
            return block('file_integrity_failure', 'Integrity Failure: contact the artwork manager. Production and download are blocked.')
        result.update(ready=True)
        return block('ready', 'Released for Production' if need_release else 'Customer approved')


class ProofRelease(models.Model):
    _inherit = 'gt.artwork.proof'
    release_id = fields.Many2one('gt.artwork.release', readonly=True, copy=False, check_company=True, ondelete='restrict')
    release_ids = fields.One2many('gt.artwork.release', 'proof_id', string='Release History', readonly=True)

    def action_release_for_production(self):
        manager(self)
        return self._operation_window('release')

    def _operation_window(self, operation):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': 'Artwork Control', 'res_model': 'gt.artwork.operation.wizard',
                'view_mode': 'form', 'target': 'new', 'context': {'default_operation': operation,
                'default_company_id': self.company_id.id,
                'default_proof_id' if self._name == 'gt.artwork.proof' else 'default_production_id': self.id}}

    def _release(self, note):
        self.ensure_one()
        manager(self)
        note = text_value(note)
        with self.env.cr.savepoint():
            self._lock()
            if self.state == 'released' and self.release_id.effective:
                result = self.env['gt.artwork.readiness']._evaluate(True, self, self.company_id, self.product_id,
                    self.partner_id, self.sale_order_line_id, integrity=True)
                if not result['ready']:
                    raise UserError(result['explanation'])
                return self.release_id
            self._check_relations()
            result = self.env['gt.artwork.readiness']._evaluate(True, self, self.company_id, self.product_id,
                self.partner_id, self.sale_order_line_id, integrity=True, need_release=False)
            if not result['ready']:
                raise UserError(result['explanation'])
            if not self.product_id:
                raise UserError(self.env._('Production release requires a product. Create a proof for the intended product and obtain customer approval.'))
            if self.sale_order_line_id and (self.sale_order_line_id.gt_artwork_proof_id != self or
                                           self.sale_order_id.state == 'cancel'):
                raise UserError('Release requires the effective artwork for an active sales demand.')
            version, approval = result['version'], result['approval']
            values = dict(proof_id=self.id, version_id=version.id, approval_id=approval.id,
                company_id=self.company_id.id, partner_id=self.partner_id.id, product_id=self.product_id.id,
                sale_order_id=self.sale_order_id.id, sale_order_line_id=self.sale_order_line_id.id,
                approval_cycle=self.approval_cycle, released_by=self.env.uid, releaser_name_snapshot=self.env.user.name,
                released_at=fields.Datetime.now(), release_note=note,
                name=self.env['ir.sequence'].with_company(self.company_id).next_by_code('gt.artwork.release'),
                sale_order_reference_snapshot=self.sale_order_id.name, approval_datetime_snapshot=approval.decision_datetime)
            for key in ('file_name', 'file_mimetype', 'file_size', 'file_checksum', 'proof_reference',
                        'artwork_version', 'customer_name', 'product_name', 'approver_name'):
                values[key + '_snapshot'] = approval[key + '_snapshot']
            release = self.env['gt.artwork.release']._append(values)
            super(ArtworkProof, self).write({'release_id': release.id, 'state': 'released'})
            self.env['gt.artwork.event']._record_event(self, 'release_created', note, version)
            return release

    def _request_revision(self, reason, file_name, file_data, revision_notes, confirmed=False):
        self.ensure_one()
        manager(self)
        with self.env.cr.savepoint():
            self._lock()
            if self.state != 'released':
                return super()._request_revision(reason, file_name, file_data, revision_notes)
            if confirmed is not True:
                raise UserError('Review manufacturing impact and explicitly confirm the revision.')
            reason = text_value(reason)
            jobs = self.env['mrp.production'].sudo().search([('company_id', '=', self.company_id.id)], order='id').filtered(
                lambda p: p.gt_artwork_proof_id == self or (
                    self.sale_order_line_id and self.sale_order_line_id in p._artwork_sources()))
            if jobs:
                jobs.with_user(self.env.user).check_access('write')
            jobs._artwork_lock_rows()
            conflicts = jobs.filtered(lambda p: p.state not in ('done', 'cancel') and p._artwork_started())
            if conflicts:
                raise UserError('Resolve active or partially produced manufacturing before revision: ' + ', '.join(conflicts.mapped('name')))
            self.env['gt.artwork.event']._record_event(self, 'revision_impact_reviewed',
                reason + '; jobs: ' + ', '.join(f'{p.name}: {p.state}' for p in jobs))
            self.env['gt.artwork.release.revocation']._append(dict(release_id=self.release_id.id,
                company_id=self.company_id.id, reason=reason, user_id=self.env.uid, revoked_at=fields.Datetime.now()))
            self.env['gt.artwork.event']._record_event(self, 'release_revoked', reason, self.approved_version_id)
            for job in jobs.filtered(lambda p: p.state not in ('done', 'cancel')):
                job._artwork_place_hold(reason, actor=self.env.uid)
            super(ArtworkProof, self).write({'state': 'approved', 'release_id': False})
            return super()._request_revision(reason, file_name, file_data, revision_notes)
