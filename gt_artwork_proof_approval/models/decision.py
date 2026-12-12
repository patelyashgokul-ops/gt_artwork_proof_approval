from odoo import api, fields, models
from odoo.exceptions import AccessError


class ArtworkComment(models.Model):
    _name = 'gt.artwork.comment'
    _description = 'Immutable Artwork Comment'
    _order = 'comment_datetime, id'
    _check_company_auto = True

    proof_id = fields.Many2one('gt.artwork.proof', required=True, ondelete='restrict', check_company=True)
    version_id = fields.Many2one('gt.artwork.version', required=True, ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    author_partner_id = fields.Many2one('res.partner', required=True, ondelete='restrict')
    author_user_id = fields.Many2one('res.users', required=True, ondelete='restrict')
    comment_text = fields.Text(required=True)
    comment_datetime = fields.Datetime(required=True)
    comment_type = fields.Selection([(x, x.replace('_', ' ').title()) for x in
        ('general', 'correction', 'designer_response', 'approval_note')], required=True)
    visibility = fields.Selection([('customer_visible', 'Customer Visible'), ('internal_only', 'Internal Only')], required=True)
    approval_cycle = fields.Integer(required=True)

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError('Use controlled artwork comment operations.')

    def write(self, vals):
        raise AccessError('Comments are immutable; submit a new comment.')

    def unlink(self):
        raise AccessError('Historical comments cannot be deleted.')

    def copy(self, default=None):
        raise AccessError('Comments cannot be copied.')

    @api.model
    def _record_comment(self, proof, version, text, kind, visibility='customer_visible'):
        if version.proof_id != proof or version.company_id != proof.company_id:
            raise AccessError('Artwork is unavailable.')
        from .review import text_value
        return super(ArtworkComment, self.with_context({}).sudo()).create({
            'proof_id': proof.id, 'version_id': version.id, 'company_id': proof.company_id.id,
            'author_partner_id': self.env.user.partner_id.id, 'author_user_id': self.env.uid,
            'comment_text': text_value(text), 'comment_datetime': fields.Datetime.now(),
            'comment_type': kind, 'visibility': visibility, 'approval_cycle': version.approval_cycle})

    def action_post_response(self, proof_id, version_id, text, internal=False):
        proof = self.env['gt.artwork.proof'].browse(proof_id)
        proof._check_upload_authority()
        with self.env.cr.savepoint():
            proof._lock()
            version = proof._visible_version(version_id)
            if proof.state != 'in_review' or proof.current_version_id != version:
                raise AccessError('Responses require the active submitted version.')
            return self._record_comment(proof, version, text, 'designer_response',
                'internal_only' if internal else 'customer_visible').id


class ArtworkApproval(models.Model):
    _name = 'gt.artwork.approval'
    _rec_name = 'proof_reference_snapshot'

    @api.depends('proof_reference_snapshot', 'artwork_version_snapshot', 'decision')
    def _compute_display_name(self):
        labels = dict(self._fields['decision']._description_selection(self.env))
        for record in self:
            record.display_name = ' · '.join(filter(None, (
                record.proof_reference_snapshot, record.artwork_version_snapshot, labels.get(record.decision))))
    _description = 'Immutable Artwork Customer Decision'
    _order = 'decision_datetime desc, id desc'
    _check_company_auto = True

    proof_id = fields.Many2one('gt.artwork.proof', required=True, ondelete='restrict', check_company=True)
    version_id = fields.Many2one('gt.artwork.version', required=True, ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    approval_cycle = fields.Integer(required=True)
    decision = fields.Selection([('approved', 'Approved'), ('changes_requested', 'Changes Requested')], required=True)
    approver_partner_id = fields.Many2one('res.partner', required=True, ondelete='restrict')
    approver_user_id = fields.Many2one('res.users', required=True, ondelete='restrict')
    approver_name_snapshot = fields.Char(required=True)
    approver_email_snapshot = fields.Char()
    customer_name_snapshot = fields.Char(required=True)
    proof_reference_snapshot = fields.Char(required=True)
    product_name_snapshot = fields.Char(required=True)
    artwork_version_snapshot = fields.Char(required=True)
    file_name_snapshot = fields.Char(required=True)
    file_mimetype_snapshot = fields.Char(required=True)
    file_size_snapshot = fields.Integer(required=True)
    file_checksum_snapshot = fields.Char(required=True)
    deadline_snapshot = fields.Date()
    local_decision_date = fields.Date()
    decision_datetime = fields.Datetime(required=True, index=True)
    approval_statement_snapshot = fields.Text(required=True)
    customer_note = fields.Text()
    correction_reason = fields.Text()
    artwork_title_snapshot = fields.Char()
    sale_order_reference_snapshot = fields.Char()

    _cycle_unique = models.Constraint('UNIQUE(proof_id, approval_cycle)', 'This review cycle already has a decision.')
    _cycle_positive = models.Constraint('CHECK(approval_cycle > 0)', 'A positive approval cycle is required.')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError('Customer decisions require authenticated controlled review operations.')

    @api.model
    def _record_decision(self, values):
        return super(ArtworkApproval, self.with_context({}).sudo()).create(values)

    def write(self, vals):
        raise AccessError('Customer decision evidence is immutable.')

    def unlink(self):
        raise AccessError('Customer decision evidence cannot be deleted.')

    def copy(self, default=None):
        raise AccessError('Customer decision evidence cannot be copied.')
