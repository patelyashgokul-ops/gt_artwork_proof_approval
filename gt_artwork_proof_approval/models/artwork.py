from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


PROOF_STATES = [(s, s.replace('_', ' ').title()) for s in (
    'draft', 'in_review', 'changes_requested', 'approved', 'released', 'cancelled')]
TRANSITIONS = {'draft': {'in_review', 'cancelled'},
               'in_review': {'draft', 'cancelled'}, 'changes_requested': {'draft', 'cancelled'}}
OWNERSHIP = {'company_id', 'partner_id', 'responsible_id', 'designer_id',
             'product_id', 'sale_order_id', 'sale_order_line_id'}
PROTECTED = {'name', 'state', 'current_version_id', 'approved_version_id',
             'version_ids', 'event_ids', 'version_count', 'submitted_once', 'version_counter'}


class ArtworkProof(models.Model):
    _name = 'gt.artwork.proof'
    _description = 'Artwork Proof'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _check_company_auto = True
    _order = 'id desc'

    name = fields.Char(required=True, readonly=True, copy=False, default='New', index=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, index=True, ondelete='restrict')
    partner_id = fields.Many2one('res.partner', string='Customer', required=True, check_company=True, tracking=True, ondelete='restrict')
    responsible_id = fields.Many2one('res.users', required=True, default=lambda s: s.env.user,
                                    check_company=True, domain=[('share', '=', False)], tracking=True, ondelete='restrict')
    designer_id = fields.Many2one('res.users', check_company=True, domain=[('share', '=', False)], tracking=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', check_company=True, ondelete='restrict')
    sale_order_id = fields.Many2one('sale.order', check_company=True, ondelete='restrict')
    sale_order_line_id = fields.Many2one('sale.order.line', check_company=True, ondelete='restrict')
    artwork_title = fields.Char(required=True, tracking=True)
    customer_reference = fields.Char()
    artwork_description = fields.Text()
    required_approval_date = fields.Date(default=lambda s: fields.Date.context_today(s) + timedelta(
        days=s.env.company.sudo().artwork_turnaround_days))
    priority = fields.Selection([('0', 'Normal'), ('1', 'High'), ('2', 'Urgent')], default='0', required=True)
    version_ids = fields.One2many('gt.artwork.version', 'proof_id', readonly=True)
    current_version_id = fields.Many2one('gt.artwork.version', readonly=True, copy=False,
                                       check_company=True, ondelete='restrict')
    approved_version_id = fields.Many2one('gt.artwork.version', readonly=True, copy=False,
                                        check_company=True, ondelete='restrict')
    version_count = fields.Integer(compute='_compute_version_count')
    event_ids = fields.One2many('gt.artwork.event', 'proof_id', readonly=True)
    state = fields.Selection(PROOF_STATES, required=True, default='draft', readonly=True, tracking=True, copy=False)
    active = fields.Boolean(default=True)
    submitted_once = fields.Boolean(default=False, readonly=True, copy=False)
    version_counter = fields.Integer(default=0, readonly=True, copy=False)

    _reference_unique = models.Constraint('UNIQUE(company_id, name)', 'Artwork reference must be unique within a company.')

    @api.depends('version_ids')
    def _compute_version_count(self):
        for proof in self:
            proof.version_count = len(proof.version_ids)

    def _is_manager(self):
        return self.env.user.has_group('gt_artwork_proof_approval.group_manager')

    def _lock(self):
        self.check_access('read')
        self.flush_recordset()
        # Update, rather than only SELECT FOR UPDATE: Odoo uses REPEATABLE READ.
        # A concurrent stale snapshot must receive SerializationFailure and retry.
        self.env.cr.execute('UPDATE gt_artwork_proof SET version_counter = version_counter WHERE id IN %s',
                            [tuple(sorted(self.ids))])
        self.invalidate_recordset()
        if any(p.company_id not in self.env.companies for p in self):
            raise AccessError('Artwork company is not authorized.')

    def _check_upload_authority(self):
        self.ensure_one()
        self.check_access('read')
        if self.company_id not in self.env.companies:
            raise AccessError('Artwork company is not authorized.')
        if not self._is_manager() and not (
            self.env.user.has_group('gt_artwork_proof_approval.group_designer')
            and self.designer_id == self.env.user
        ):
            raise AccessError('Only the assigned designer or an Artwork Manager can upload files.')

    @api.model
    def _sales_values(self, vals):
        vals = dict(vals)
        if vals.get('sale_order_line_id'):
            line = self.env['sale.order.line'].browse(vals['sale_order_line_id'])
            line.check_access('read')
            if vals.get('sale_order_id') and vals['sale_order_id'] != line.order_id.id:
                raise ValidationError('Sales line belongs to another order.')
            if vals.get('product_id') and vals['product_id'] != line.product_id.id:
                raise ValidationError('Product differs from the sales line.')
            vals.update(sale_order_id=line.order_id.id, product_id=line.product_id.id)
        if vals.get('sale_order_id'):
            order = self.env['sale.order'].browse(vals['sale_order_id'])
            order.check_access('read')
            vals.setdefault('partner_id', order.partner_id.id)
            vals.setdefault('company_id', order.company_id.id)
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        if not (self._is_manager() or self.env.user.has_group('gt_artwork_proof_approval.group_user')):
            raise AccessError('Artwork User permission is required to create a request.')
        prepared = []
        for values in vals_list:
            if PROTECTED & values.keys():
                raise AccessError('Workflow fields are managed by artwork operations.')
            vals = self._sales_values(values)
            company = self.env['res.company'].browse(vals.get('company_id', self.env.company.id))
            if company not in self.env.companies:
                raise AccessError('Artwork company is not authorized.')
            if not self._is_manager() and vals.get('responsible_id', self.env.uid) != self.env.uid:
                raise AccessError('Artwork Users must own their requests.')
            vals['company_id'] = company.id
            vals.setdefault('responsible_id', self.env.uid)
            vals['name'] = self.env['ir.sequence'].with_company(company).next_by_code('gt.artwork.proof')
            vals.setdefault('required_approval_date', fields.Date.context_today(self) + timedelta(
                days=company.sudo().artwork_turnaround_days))
            prepared.append(vals)
        with self.env.cr.savepoint():
            clean = self.with_context({k: v for k, v in self.env.context.items() if not k.startswith('default_')})
            proofs = super(ArtworkProof, clean).create(prepared)
            for proof in proofs:
                self.env['gt.artwork.event']._record_event(proof, 'proof_created', 'Artwork request created.', new='draft')
        return proofs

    def write(self, vals):
        if PROTECTED & vals.keys():
            raise AccessError('Use a controlled artwork operation to change workflow fields.')
        if not vals:
            return True
        with self.env.cr.savepoint():
            self._lock()
            for proof in self:
                proof.check_access('write')
                if proof.state != 'draft' and set(vals) != {'active'}:
                    raise UserError('Only draft request information can be edited.')
                if proof.submitted_once and OWNERSHIP & vals.keys():
                    raise UserError('Ownership and sales references are frozen after first submission.')
                if not proof._is_manager() and (proof.responsible_id != self.env.user or not
                        self.env.user.has_group('gt_artwork_proof_approval.group_user')):
                    raise AccessError('Only the responsible Artwork User or manager can edit a request.')
                if not proof._is_manager() and 'responsible_id' in vals and vals['responsible_id'] != self.env.uid:
                    raise AccessError('Only a manager can reassign requests.')
                if 'company_id' in vals and proof.version_ids:
                    raise UserError('Company cannot change after files have been uploaded.')
                normalized = proof._sales_values(vals)
                super(ArtworkProof, proof).write(normalized)
                self.env['gt.artwork.event']._record_event(proof, 'draft_updated', 'Request information updated.')
        return True

    @api.constrains('partner_id', 'company_id', 'responsible_id', 'designer_id',
                    'sale_order_id', 'sale_order_line_id', 'product_id')
    def _check_relations(self):
        for proof in self:
            for user in proof.responsible_id | proof.designer_id:
                if user.share or proof.company_id not in user.company_ids:
                    raise ValidationError('Artwork owners must be internal users of the artwork company.')
            order, line = proof.sale_order_id, proof.sale_order_line_id
            if order:
                order.check_access('read')
                if order.company_id != proof.company_id or order.partner_id != proof.partner_id:
                    raise ValidationError('Sales order company and customer must match the artwork.')
            if line and (line.order_id != order or line.product_id != proof.product_id or line.display_type):
                raise ValidationError('Sales line, order and product must match.')

    @api.onchange('sale_order_line_id')
    def _onchange_sale_line(self):
        if self.sale_order_line_id:
            self.sale_order_id = self.sale_order_line_id.order_id
            self.product_id = self.sale_order_line_id.product_id
            self.partner_id = self.sale_order_id.partner_id
            self.company_id = self.sale_order_id.company_id

    @api.onchange('sale_order_id')
    def _onchange_sale_order(self):
        if self.sale_order_id:
            self.partner_id = self.sale_order_id.partner_id
            self.company_id = self.sale_order_id.company_id
        if self.sale_order_line_id.order_id != self.sale_order_id:
            self.sale_order_line_id = False

    def _transition(self, target, extra=None):
        self.ensure_one()
        if target not in TRANSITIONS.get(self.state, set()):
            raise UserError('This artwork transition is not available in Phase 1.')
        super(ArtworkProof, self).write(dict(extra or {}, state=target))

    def action_submit(self):
        self.ensure_one()
        if not self._is_manager():
            raise AccessError('Only Artwork Managers can submit for internal review.')
        with self.env.cr.savepoint():
            self._lock()
            self.check_access('write')
            version = self.current_version_id
            if self.state != 'draft' or not version or version.state != 'draft':
                raise UserError('A current draft artwork version is required.')
            if not self.partner_id.active:
                raise ValidationError('An active customer is required.')
            self._check_company()
            self._check_relations()
            version._verify_integrity()
            from .version import ArtworkVersion
            super(ArtworkVersion, version).write({
                'state': 'submitted', 'submitted_by': self.env.uid,
                'submitted_at': fields.Datetime.now(),
            })
            self._transition('in_review', {'submitted_once': True})
            self.env['gt.artwork.event']._record_event(self, 'version_submitted',
                'Submitted for internal review; no customer delivery or approval recorded.',
                version, 'draft', 'in_review')
        return True

    def action_cancel(self):
        self.ensure_one()
        if not self._is_manager():
            raise AccessError('Only Artwork Managers can cancel requests.')
        with self.env.cr.savepoint():
            self._lock()
            self.check_access('write')
            previous = self.state
            self._transition('cancelled')
            if self.current_version_id.state == 'draft':
                from .version import ArtworkVersion
                super(ArtworkVersion, self.current_version_id).write({'state': 'cancelled'})
            self.env['gt.artwork.event']._record_event(self, 'proof_cancelled', 'Artwork request cancelled.',
                self.current_version_id, previous, 'cancelled')
        return True

    def action_upload(self):
        self.ensure_one()
        self._check_upload_authority()
        if self.state not in ('draft', 'in_review', 'changes_requested'):
            raise UserError('Uploads are unavailable for this artwork state.')
        return {'type': 'ir.actions.act_window', 'name': 'Upload Artwork Version',
                'res_model': 'gt.artwork.upload.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_proof_id': self.id}}

    def unlink(self):
        # Every proof has an immutable creation event. Archive instead of erasing history.
        raise UserError('Artwork requests retain audit history. Archive or cancel the request.')

    def copy(self, default=None):
        raise UserError('Create a new artwork request explicitly; history cannot be copied.')
