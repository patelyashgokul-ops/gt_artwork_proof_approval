from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .artwork import ArtworkProof
from .release import MANAGER, ARTWORK_STATUS


class ProductTemplate(models.Model):
    _inherit = 'product.template'
    gt_artwork_required = fields.Boolean(string='Artwork Required', default=False, copy=True)
    gt_artwork_instructions = fields.Text(string='Artwork Instructions')

    def _artwork_configuration_authority(self, values):
        if {'gt_artwork_required', 'gt_artwork_instructions'} & values.keys() and not self.env.user.has_group(MANAGER):
            raise AccessError('Only Artwork Managers may configure product artwork requirements.')

    @api.model_create_multi
    def create(self, vals_list):
        defaults = self.default_get(['gt_artwork_required', 'gt_artwork_instructions'])
        prepared = [dict(defaults, **values) for values in vals_list]
        for values in prepared:
            self._artwork_configuration_authority({k: v for k, v in values.items() if v})
        return super().create(prepared)

    def write(self, values):
        self._artwork_configuration_authority(values)
        return super().write(values)


class SaleLine(models.Model):
    _inherit = 'sale.order.line'
    gt_artwork_required = fields.Boolean(string='Artwork Required', copy=True)
    gt_artwork_requirement_locked = fields.Boolean(readonly=True, copy=False)
    gt_artwork_proof_id = fields.Many2one('gt.artwork.proof', string='Artwork Proof', readonly=True, copy=False,
                                         check_company=True, ondelete='restrict')
    gt_artwork_status = fields.Selection(ARTWORK_STATUS, compute='_compute_artwork', string='Artwork Status')
    gt_artwork_current_version_id = fields.Many2one('gt.artwork.version', compute='_compute_artwork')
    gt_artwork_approved_version_id = fields.Many2one('gt.artwork.version', compute='_compute_artwork')
    gt_artwork_release_id = fields.Many2one('gt.artwork.release', compute='_compute_artwork')
    gt_artwork_production_ready = fields.Boolean(compute='_compute_artwork', string='Artwork Ready')
    gt_artwork_block_reason = fields.Char(compute='_compute_artwork')

    _artwork_proof_unique = models.Constraint('UNIQUE(gt_artwork_proof_id)', 'A proof can be effective for only one sales line.')

    def _artwork_lock(self):
        self.check_access('write')
        self.flush_recordset()
        for line_id in sorted(self.ids):
            self.env.cr.execute('UPDATE sale_order_line SET id=id WHERE id=%s', [line_id])
        self.invalidate_recordset()

    def _artwork_result(self, integrity=False):
        self.ensure_one()
        # Read only the exact proof behind a sales line already authorized by Odoo.
        return self.env['gt.artwork.readiness']._evaluate(self.gt_artwork_required, self.gt_artwork_proof_id.sudo(),
            self.company_id, self.product_id, self.order_id.partner_id, self.sudo(), integrity=integrity)

    @api.depends('gt_artwork_required', 'gt_artwork_proof_id.state', 'gt_artwork_proof_id.release_id',
                 'gt_artwork_proof_id.current_version_id', 'gt_artwork_proof_id.approved_version_id')
    def _compute_artwork(self):
        for line in self:
            result = line._artwork_result()
            line.gt_artwork_status = result['code']
            line.gt_artwork_current_version_id = result['proof'].current_version_id
            line.gt_artwork_approved_version_id = result['version']
            line.gt_artwork_release_id = result['release']
            line.gt_artwork_production_ready = result['ready']
            line.gt_artwork_block_reason = result['explanation']

    @api.onchange('product_id')
    def _onchange_artwork_product(self):
        if not self.gt_artwork_requirement_locked:
            self.gt_artwork_required = self.product_id.gt_artwork_required

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for original in vals_list:
            values = dict(original)
            if values.get('gt_artwork_proof_id') or values.get('gt_artwork_requirement_locked'):
                raise AccessError('Artwork relationships and locks require controlled actions.')
            defaults = self.default_get(['product_id', 'order_id'])
            values.setdefault('product_id', defaults.get('product_id'))
            values.setdefault('order_id', defaults.get('order_id'))
            product = self.env['product.product'].browse(values.get('product_id'))
            required = bool(product.gt_artwork_required) if product else False
            if required and values.get('gt_artwork_required') is False:
                raise AccessError('Product requires artwork.')
            values.setdefault('gt_artwork_required', required)
            order = self.env['sale.order'].browse(values.get('order_id'))
            values['gt_artwork_requirement_locked'] = bool(values['gt_artwork_required'] and order.state in ('sale', 'cancel'))
            prepared.append(values)
        clean = self.with_context({k: v for k, v in self.env.context.items() if not k.startswith('default_gt_artwork_')})
        return super(SaleLine, clean).create(prepared)

    def write(self, values):
        if {'gt_artwork_proof_id', 'gt_artwork_requirement_locked'} & values.keys():
            raise AccessError('Artwork relationships and locks require controlled actions.')
        with self.env.cr.savepoint():
            if {'product_id', 'gt_artwork_required', 'order_id'} & values.keys():
                self._artwork_lock()
                for line in self:
                    if ('order_id' in values and values['order_id'] != line.order_id.id) or (
                        'product_id' in values and values['product_id'] != line.product_id.id):
                        if line.gt_artwork_proof_id or (line.gt_artwork_requirement_locked and line.gt_artwork_required):
                            raise UserError('Create a separate sales line for a different product, variant or order.')
                    if 'gt_artwork_required' in values and values['gt_artwork_required'] != line.gt_artwork_required:
                        if line.gt_artwork_requirement_locked or line.gt_artwork_proof_id:
                            raise UserError('The artwork requirement is locked.')
                        if not self.env.user.has_group(MANAGER) or (not values['gt_artwork_required'] and line.product_id.gt_artwork_required):
                            raise AccessError('Only an Artwork Manager may change an unlocked artwork requirement; required products cannot be exempted.')
            if 'product_id' in values:
                for line in self:
                    required = self.env['product.product'].browse(values['product_id']).gt_artwork_required
                    vals = dict(values, gt_artwork_required=required,
                                gt_artwork_requirement_locked=bool(required and line.order_id.state in ('sale', 'cancel')))
                    super(SaleLine, line).write(vals)
                return True
            return super().write(values)

    def unlink(self):
        if any(line.gt_artwork_proof_id for line in self):
            raise UserError('Artwork-linked sales lines retain historical evidence. Cancel the order instead.')
        return super().unlink()

    def action_create_artwork_proof(self):
        if not (self.env.user.has_group('gt_artwork_proof_approval.group_user') or self.env.user.has_group(MANAGER)):
            raise AccessError('An Artwork User role is required in addition to sales access.')
        proofs = self.env['gt.artwork.proof'].browse()
        with self.env.cr.savepoint():
            for line in self.sorted('id'):
                line._artwork_lock()
                if line.company_id not in self.env.companies:
                    raise AccessError('Sales company is not authorized.')
                if line.display_type or not line.gt_artwork_required or line.order_id.state == 'cancel':
                    continue
                if line.gt_artwork_proof_id:
                    if line.gt_artwork_proof_id.sudo().state == 'cancelled':
                        raise UserError('A cancelled proof requires manager replacement; it cannot be silently reused.')
                    proofs |= line.gt_artwork_proof_id
                    continue
                proofs |= self.env['gt.artwork.proof'].create(dict(sale_order_line_id=line.id,
                    artwork_title=line.product_id.display_name, customer_reference=line.order_id.client_order_ref,
                    artwork_description=line.product_id.gt_artwork_instructions,
                    responsible_id=self.env.uid))
        return {'type': 'ir.actions.act_window', 'name': 'Artwork Proofs', 'res_model': 'gt.artwork.proof',
                'view_mode': 'list,form', 'domain': [('id', 'in', proofs.ids)]}

    def _replace_cancelled_proof(self, reason):
        from .review import text_value
        text_value(reason)
        self.ensure_one()
        if not self.env.user.has_group(MANAGER):
            raise AccessError('An Artwork Manager is required.')
        with self.env.cr.savepoint():
            self._artwork_lock()
            proof = self.gt_artwork_proof_id
            proof._lock()
            if proof.state != 'cancelled':
                raise UserError('Only a cancelled effective proof can be replaced.')
            if self.env['mrp.production'].sudo().search_count([('gt_artwork_proof_id', '=', proof.id)]):
                raise UserError('Resolve associated manufacturing using a separate sales line.')
            self.env['gt.artwork.event']._record_event(proof, 'sales_artwork_linked', 'Cancelled association replaced: ' + reason)
            super(SaleLine, self).write({'gt_artwork_proof_id': False})
            return self.action_create_artwork_proof()

    def action_replace_artwork_proof(self):
        self.ensure_one()
        if not self.env.user.has_group(MANAGER):
            raise AccessError('An Artwork Manager is required.')
        self.check_access('write')
        return {'type': 'ir.actions.act_window', 'name': 'Replace Cancelled Artwork Proof',
                'res_model': 'gt.artwork.operation.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_operation': 'replace', 'default_sale_line_id': self.id,
                            'default_company_id': self.company_id.id}}


class SalesOrder(models.Model):
    _inherit = 'sale.order'
    gt_artwork_required_count = fields.Integer(compute='_compute_artwork_counts')
    gt_artwork_proof_count = fields.Integer(compute='_compute_artwork_counts')
    gt_artwork_pending_count = fields.Integer(compute='_compute_artwork_counts')
    gt_artwork_approved_count = fields.Integer(compute='_compute_artwork_counts')
    gt_artwork_released_count = fields.Integer(compute='_compute_artwork_counts')
    gt_artwork_blocked_count = fields.Integer(compute='_compute_artwork_counts')
    gt_artwork_ready = fields.Boolean(compute='_compute_artwork_counts')

    @api.depends('order_line.gt_artwork_production_ready', 'order_line.gt_artwork_proof_id', 'order_line.gt_artwork_required')
    def _compute_artwork_counts(self):
        for order in self:
            lines = order.order_line.filtered('gt_artwork_required')
            proofs = lines.gt_artwork_proof_id.sudo()
            order.gt_artwork_required_count = len(lines)
            order.gt_artwork_proof_count = len(proofs)
            order.gt_artwork_pending_count = len(lines.filtered(lambda l: l.gt_artwork_status in ('proof_missing', 'approval_pending', 'changes_requested', 'revision_pending')))
            order.gt_artwork_approved_count = len(proofs.filtered(lambda p: p.state in ('approved', 'released')))
            order.gt_artwork_released_count = len(proofs.filtered(lambda p: p.state == 'released'))
            order.gt_artwork_blocked_count = len(lines.filtered(lambda l: not l.gt_artwork_production_ready))
            order.gt_artwork_ready = not order.gt_artwork_blocked_count

    def action_confirm(self):
        with self.env.cr.savepoint():
            lines = self.order_line.filtered(lambda l: not l.display_type and l.gt_artwork_required)
            if lines:
                lines._artwork_lock()
                super(SaleLine, lines).write({'gt_artwork_requirement_locked': True})
            return super().action_confirm()

    def write(self, values):
        if {'partner_id', 'company_id'} & values.keys():
            for order in self:
                if any(values.get(key, order[key].id) != order[key].id for key in ('partner_id', 'company_id')) and order.order_line.gt_artwork_proof_id:
                    raise UserError('Customer and company cannot change while artwork evidence is associated. Use a separate order.')
        return super().write(values)

    def action_create_artwork_proofs(self):
        self.check_access('write')
        return self.order_line.action_create_artwork_proof()

    def action_artwork_proofs(self):
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Artwork Proofs', 'res_model': 'gt.artwork.proof',
                'view_mode': 'list,form', 'domain': [('id', 'in', self.order_line.gt_artwork_proof_id.ids)]}

    def action_artwork_pending(self):
        result = self.action_artwork_proofs()
        result['domain'] += [('state', 'not in', ['approved', 'released', 'cancelled'])]
        return result

    def action_artwork_releases(self):
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Production Releases', 'res_model': 'gt.artwork.release',
                'view_mode': 'list,form', 'domain': [('sale_order_id', 'in', self.ids)]}


class SalesProof(models.Model):
    _inherit = 'gt.artwork.proof'

    @api.model_create_multi
    def create(self, vals_list):
        with self.env.cr.savepoint():
            for values in vals_list:
                if values.get('sale_order_line_id'):
                    line = self.env['sale.order.line'].browse(values['sale_order_line_id'])
                    line._artwork_lock()
                    if line.gt_artwork_proof_id:
                        raise UserError('This sales line already has an effective artwork proof.')
            proofs = super().create(vals_list)
            for proof in proofs:
                line = proof.sale_order_line_id
                if line:
                    if line.gt_artwork_proof_id:
                        raise UserError('This sales line already has an effective artwork proof.')
                    super(SaleLine, line).write({'gt_artwork_proof_id': proof.id})
                    if line.gt_artwork_required:
                        self.env['gt.artwork.event']._record_event(proof, 'sales_artwork_required', 'Sales demand requires approved and released artwork.')
                    self.env['gt.artwork.event']._record_event(proof, 'sales_artwork_linked', 'Effective sales artwork associated.')
            return proofs

    def write(self, values):
        if {'sale_order_line_id', 'sale_order_id', 'partner_id', 'product_id', 'company_id'} & values.keys():
            for proof in self:
                if proof.sale_order_line_id and any(key in values and values[key] != proof[key].id for key in
                        ('sale_order_line_id', 'sale_order_id', 'partner_id', 'product_id', 'company_id')):
                    raise UserError('Sales-linked artwork identity is fixed. Use a separate request and order line.')
                if not proof.sale_order_line_id and values.get('sale_order_line_id'):
                    raise UserError('Create sales artwork through the sales line.')
        return super().write(values)
