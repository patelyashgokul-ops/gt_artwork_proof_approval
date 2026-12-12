from odoo import api, fields, models
from odoo.exceptions import AccessError


class ArtworkEvent(models.Model):
    _name = 'gt.artwork.event'
    _description = 'Artwork Historical Event'
    _order = 'event_datetime desc, id desc'
    _check_company_auto = True

    proof_id = fields.Many2one('gt.artwork.proof', required=True, ondelete='restrict', check_company=True)
    version_id = fields.Many2one('gt.artwork.version', ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    event_type = fields.Selection([(x, x.replace('_', ' ').title()) for x in (
        'integrity_restored', 'proof_created', 'version_uploaded', 'draft_updated', 'version_submitted', 'proof_cancelled',
        'reviewer_added', 'reviewer_removed', 'review_requested', 'invitation_queued', 'invitation_resent',
        'customer_comment_added', 'changes_requested', 'artwork_approved', 'revision_requested',
        'approval_cycle_opened', 'file_integrity_failure', 'sales_artwork_required', 'sales_artwork_linked',
        'release_created', 'release_revoked', 'manufacturing_artwork_bound', 'manufacturing_artwork_rebound',
        'manufacturing_gate_blocked', 'production_hold_created', 'production_hold_resolved',
        'revision_impact_reviewed', 'released_artwork_downloaded', 'manufacturing_integrity_failure',
        'notification_scheduled', 'notification_failed', 'report_downloaded')], required=True)
    name = fields.Char(compute='_compute_reference')
    customer_id = fields.Many2one(related='proof_id.partner_id', store=True)
    approval_cycle = fields.Integer()
    category = fields.Char(compute='_compute_category', store=True, index=True)

    def _compute_reference(self):
        for event in self:
            event.name = f'AE-{event.id:08d}'

    @api.depends('event_type')
    def _compute_category(self):
        for event in self:
            kind = event.event_type
            event.category = ('notification' if kind.startswith(('notification_', 'invitation_')) else
                'manufacturing' if kind.startswith(('manufacturing_', 'production_', 'released_')) else
                'release' if kind.startswith('release_') else
                'customer' if kind.startswith(('customer_', 'reviewer_', 'review_', 'artwork_approved', 'changes_')) else
                'integrity' if 'integrity' in kind else 'report' if kind == 'report_downloaded' else 'artwork')
    event_datetime = fields.Datetime(required=True, index=True)
    user_id = fields.Many2one('res.users', required=True, ondelete='restrict')
    description = fields.Char(required=True)
    previous_state = fields.Char()
    new_state = fields.Char()
    decision_id = fields.Many2one('gt.artwork.approval', ondelete='restrict', check_company=True)
    sale_order_id = fields.Many2one('sale.order', ondelete='restrict', check_company=True)
    sale_order_line_id = fields.Many2one('sale.order.line', ondelete='restrict', check_company=True)
    production_id = fields.Many2one('mrp.production', ondelete='restrict', check_company=True)
    workorder_id = fields.Many2one('mrp.workorder', ondelete='restrict', check_company=True)
    release_id = fields.Many2one('gt.artwork.release', ondelete='restrict', check_company=True)

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError('Audit events can only be recorded by artwork operations.')

    def write(self, vals):
        raise AccessError('Audit history is immutable.')

    def unlink(self):
        raise AccessError('Audit history cannot be deleted.')

    @api.model
    def _record_event(self, proof, event_type, description, version=None, previous=None, new=None, production=None, workorder=None):
        proof.ensure_one()
        proof.check_access('read')
        if version and version.proof_id != proof:
            raise AccessError('Audit version does not belong to proof.')
        if production and production.company_id != proof.company_id:
            raise AccessError('Audit manufacturing order belongs to a different company.')
        # Private, server-only entry point. No context switch or public bypass flag.
        event = super(ArtworkEvent, self.with_context({}).sudo()).create({
            'proof_id': proof.id, 'version_id': version.id if version else False,
            'company_id': proof.company_id.id, 'event_type': event_type,
            'event_datetime': fields.Datetime.now(), 'user_id': self.env.uid,
            'description': description, 'previous_state': previous, 'new_state': new,
            'sale_order_id': proof.sale_order_id.id, 'sale_order_line_id': proof.sale_order_line_id.id,
            'release_id': proof.release_id.id, 'production_id': production.id if production else False,
            'workorder_id': workorder.id if workorder else False,
            'decision_id': proof.release_id.approval_id.id,
            'approval_cycle': version.approval_cycle if version and version.approval_cycle else proof.approval_cycle,
        })
        if event_type not in ('notification_scheduled', 'notification_failed', 'report_downloaded'):
            self.env['gt.artwork.notification']._on_event(event)
        return event
