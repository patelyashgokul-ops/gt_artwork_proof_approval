import logging

from odoo import api, fields, models, sql_db, SUPERUSER_ID
from odoo.exceptions import AccessError, UserError, ValidationError

from .artwork import ArtworkProof
from .file_validation import validate_file

_logger = logging.getLogger(__name__)


class ArtworkVersion(models.Model):
    _name = 'gt.artwork.version'
    _description = 'Artwork Version'
    _check_company_auto = True
    _order = 'version_number desc, id desc'

    proof_id = fields.Many2one('gt.artwork.proof', required=True, ondelete='restrict', check_company=True, index=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True)
    version_number = fields.Integer(required=True, readonly=True)
    name = fields.Char(required=True, readonly=True)
    previous_version_id = fields.Many2one('gt.artwork.version', readonly=True, ondelete='restrict', check_company=True)
    file_name = fields.Char(required=True)
    file_data = fields.Binary(required=True, attachment=False, copy=False,
                              groups='gt_artwork_proof_approval.group_user,gt_artwork_proof_approval.group_designer,gt_artwork_proof_approval.group_manager')
    file_mimetype = fields.Char(required=True, readonly=True)
    file_size = fields.Integer(required=True, readonly=True)
    file_checksum = fields.Char(required=True, readonly=True)
    revision_notes = fields.Text()
    uploaded_by = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    uploaded_at = fields.Datetime(required=True, readonly=True)
    submitted_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    submitted_at = fields.Datetime(readonly=True)
    approval_cycle = fields.Integer(readonly=True, copy=False)
    state = fields.Selection([(s, s.replace('_', ' ').title()) for s in (
        'draft', 'submitted', 'changes_requested', 'approved', 'superseded', 'cancelled')],
        required=True, default='draft', readonly=True)
    is_current = fields.Boolean(compute='_compute_current', store=True)
    is_locked = fields.Boolean(compute='_compute_locked')

    _number_unique = models.Constraint('UNIQUE(proof_id, version_number)', 'Version number already exists.')
    _number_positive = models.Constraint('CHECK(version_number > 0)', 'Version number must be positive.')
    _current_unique = models.UniqueIndex('(proof_id) WHERE is_current')
    _draft_unique = models.UniqueIndex("(proof_id) WHERE state = 'draft'")

    @api.depends('proof_id.current_version_id')
    def _compute_current(self):
        for version in self:
            version.is_current = version.proof_id.current_version_id == version

    @api.depends('state')
    def _compute_locked(self):
        for version in self:
            version.is_locked = version.state != 'draft'

    @api.model_create_multi
    def create(self, vals_list):
        allowed = {'proof_id', 'file_name', 'file_data', 'revision_notes'}
        records = self.browse()
        # Whole batch is atomic even when a trusted ORM caller catches an error.
        with self.env.cr.savepoint():
            for vals in vals_list:
                if vals.keys() - allowed:
                    raise AccessError('Version identity, workflow and metadata are server-managed.')
                proof = self.env['gt.artwork.proof'].browse(vals.get('proof_id')).exists()
                if not proof:
                    raise ValidationError('An authorized artwork proof is required.')
                proof._check_upload_authority()
                proof._lock()
                if proof.state not in ('draft', 'in_review', 'changes_requested'):
                    raise UserError('This artwork cannot receive uploads in its current state. Use Request New Revision for approved artwork.')
                if self.search_count([('proof_id', '=', proof.id), ('state', '=', 'draft')]):
                    raise UserError('Edit or explicitly delete the existing draft before uploading another.')
                number = proof.version_counter + 1
                if number > 1 and not (vals.get('revision_notes') or '').strip():
                    raise ValidationError('Revision notes are required after V001.')
                metadata = validate_file(vals.get('file_data'), vals.get('file_name'),
                    proof.company_id.sudo().artwork_max_file_mb * 1024 * 1024)
                previous = self.search([('proof_id', '=', proof.id)], order='version_number desc', limit=1)
                clean = self.with_context({k: v for k, v in self.env.context.items() if not k.startswith('default_')})
                version = super(ArtworkVersion, clean).create(dict(vals, **metadata, company_id=proof.company_id.id,
                    version_number=number, name=f'V{number:03d}', previous_version_id=previous.id,
                    uploaded_by=self.env.uid, uploaded_at=fields.Datetime.now(), state='draft'))
                # Flush old computed current before enabling the new current, for the unique index.
                super(ArtworkProof, proof.sudo()).write({'current_version_id': False})
                self.flush_model(['is_current'])
                if proof.state != 'draft':
                    proof.sudo()._transition('draft')
                super(ArtworkProof, proof.sudo()).write({'current_version_id': version.id, 'version_counter': number})
                self.flush_model(['is_current'])
                self.env['gt.artwork.event']._record_event(proof, 'version_uploaded',
                    f'{version.name} uploaded as a draft.', version)
                records |= version
        return records

    def write(self, vals):
        if vals.keys() - {'file_name', 'file_data', 'revision_notes'}:
            raise AccessError('Version identity, workflow and metadata cannot be edited directly.')
        with self.env.cr.savepoint():
            for version in self:
                proof = version.proof_id
                proof._check_upload_authority()
                proof._lock()
                version.invalidate_recordset()
                version.check_access('write')
                if version.state != 'draft' or proof.state != 'draft':
                    raise UserError('Submitted and historical versions are immutable. Upload a new version.')
                values = dict(vals)
                if {'file_name', 'file_data'} & vals.keys():
                    values.update(validate_file(vals.get('file_data', version.file_data),
                        vals.get('file_name', version.file_name),
                        proof.company_id.sudo().artwork_max_file_mb * 1024 * 1024))
                    values.update(uploaded_by=self.env.uid, uploaded_at=fields.Datetime.now())
                if version.version_number > 1 and not (vals.get('revision_notes', version.revision_notes) or '').strip():
                    raise ValidationError('Revision notes are required after V001.')
                super(ArtworkVersion, version).write(values)
                self.env['gt.artwork.event']._record_event(proof, 'draft_updated',
                    f'{version.name} draft updated.', version)
        return True

    def _verify_integrity(self):
        self.ensure_one()
        try:
            data = validate_file(self.file_data, self.file_name, 100 * 1024 * 1024)
            if any(data[key] != self[key] for key in ('file_checksum', 'file_size', 'file_mimetype', 'file_name')):
                raise ValidationError('Artwork integrity verification failed.')
        except ValidationError:
            # Server log evidence survives the failing business transaction.
            _logger.error('file_integrity_failure proof=%s version=%s actor=%s company=%s',
                          self.proof_id.id, self.id, self.env.uid, self.company_id.id)
            self._notify_integrity_failure()
            raise ValidationError('Artwork integrity verification failed. Contact the artwork manager.') from None

    def _notify_integrity_failure(self):
        # An independent committed mail queue is essential: notifications in the
        # rejected approval transaction would be rolled back with the evidence.
        proof = self.proof_id
        managers = self.env['res.users'].sudo().search([
            ('active', '=', True), ('company_ids', 'in', self.company_id.id),
            ('group_ids', 'in', self.env.ref('gt_artwork_proof_approval.group_manager').id)])
        recipient = ','.join(set((managers | proof.responsible_id).mapped('email')) - {False, ''})
        # Use an independent primary connection even when a generic binary
        # request is dispatched on a read-only cursor/replica.
        with sql_db.db_connect(self.env.cr.dbname).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            if recipient:
                env['mail.mail'].create({'subject': 'Artwork integrity failure',
                    'body_html': f'<p>Artwork proof #{proof.id}, version #{self.id}: integrity verification failed. Investigate storage.</p>',
                    'email_to': recipient, 'email_from': 'artwork-integrity@localhost', 'auto_delete': False})
            # Uncommitted synthetic/initial uploads may not yet exist here.
            cr.execute('SELECT id FROM gt_artwork_version WHERE id=%s', [self.id])
            if cr.fetchone():
                from .event import ArtworkEvent
                super(ArtworkEvent, env['gt.artwork.event']).create({
                    'proof_id': proof.id, 'version_id': self.id, 'company_id': self.company_id.id,
                    'user_id': self.env.uid, 'event_datetime': fields.Datetime.now(),
                    'event_type': 'file_integrity_failure', 'description': 'Stored artwork integrity verification failed.'})
                # Use the real activity API on committed records only. The
                # independent notification transaction never commits business
                # changes made by the rejected production/release operation.
                for user in managers:
                    domain = [('res_model', '=', 'gt.artwork.proof'), ('res_id', '=', proof.id),
                              ('user_id', '=', user.id), ('summary', '=', 'Artwork integrity failure')]
                    if not env['mail.activity'].search_count(domain):
                        env['gt.artwork.proof'].browse(proof.id).with_context(mail_activity_quick_update=True).activity_schedule(
                            'mail.mail_activity_data_todo', user_id=user.id, summary='Artwork integrity failure',
                            note='Production and artwork retrieval are blocked. Investigate stored artwork integrity.')
            cr.commit()

    @api.constrains('previous_version_id', 'proof_id', 'version_number')
    def _check_chain(self):
        for version in self:
            previous = version.previous_version_id
            if previous and (previous.proof_id != version.proof_id or
                             previous.version_number >= version.version_number):
                raise ValidationError('Previous version must be an earlier version of the same proof.')

    def unlink(self):
        with self.env.cr.savepoint():
            for version in self:
                proof = version.proof_id
                proof._check_upload_authority()
                proof._lock()
                version.invalidate_recordset()
                version.check_access('unlink')
                if version.state != 'draft' or proof.state != 'draft' or proof.current_version_id != version:
                    raise UserError('Only an unused current draft may be deleted.')
                version_name = version.name
                previous_state = proof.state
                # Audit records survive deletion with version identity in their description.
                events = self.env['gt.artwork.event'].sudo().search([('version_id', '=', version.id)])
                from .event import ArtworkEvent
                super(ArtworkEvent, events).write({'version_id': False})
                previous = version.previous_version_id
                super(ArtworkProof, proof.sudo()).write({'current_version_id': False})
                self.flush_model(['is_current'])
                super(ArtworkVersion, version).unlink()
                super(ArtworkProof, proof.sudo()).write({'current_version_id': previous.id})
                if previous.state == 'submitted':
                    # Removing an unsubmitted revision restores the existing
                    # internal review, without recording another submission.
                    proof.sudo()._transition('in_review')
                self.env['gt.artwork.event']._record_event(proof, 'draft_updated',
                    f'{version_name} explicitly deleted; allocated numbers are not reused.',
                    previous=previous_state, new=proof.state)
        return True

    def copy(self, default=None):
        raise UserError('Upload an explicit new version; artwork history cannot be copied.')

    def _export_rows(self, fields, *, _is_toplevel_call=True):
        if any(path and path[0].split('@')[0].split('.')[0] == 'file_data' for path in fields):
            raise AccessError('Artwork file bytes cannot be exported.')
        return super()._export_rows(fields, _is_toplevel_call=_is_toplevel_call)
