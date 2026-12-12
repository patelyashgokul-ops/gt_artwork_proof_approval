import logging

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .release import manager, ARTWORK_STATUS
from .review import text_value

_logger = logging.getLogger(__name__)
PROTECTED = {'gt_artwork_required', 'gt_artwork_requirement_locked', 'gt_artwork_proof_id',
             'gt_artwork_binding_id', 'gt_artwork_partner_id', 'gt_artwork_started_at'}


class Binding(models.Model):
    _name = 'gt.artwork.production.binding'
    _description = 'Manufacturing Artwork Binding'
    _inherit = 'gt.artwork.immutable'
    _order = 'id desc'
    _check_company_auto = True
    production_id = fields.Many2one('mrp.production', required=True, ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    proof_id = fields.Many2one('gt.artwork.proof', required=True, ondelete='restrict', check_company=True)
    version_id = fields.Many2one('gt.artwork.version', required=True, ondelete='restrict', check_company=True)
    approval_id = fields.Many2one('gt.artwork.approval', required=True, ondelete='restrict', check_company=True)
    release_id = fields.Many2one('gt.artwork.release', required=True, ondelete='restrict', check_company=True)
    approval_cycle = fields.Integer(required=True)
    artwork_reference_snapshot = fields.Char(required=True)
    artwork_version_snapshot = fields.Char(required=True)
    file_name_snapshot = fields.Char(required=True)
    file_checksum_snapshot = fields.Char(required=True)
    customer_snapshot = fields.Char(required=True)
    product_snapshot = fields.Char(required=True)
    bound_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    bound_at = fields.Datetime(required=True)
    reason = fields.Text(required=True)
    _release_unique = models.Constraint('UNIQUE(production_id, release_id)', 'This job already has binding evidence for this release.')


class Hold(models.Model):
    _name = 'gt.artwork.production.hold'
    _description = 'Manufacturing Artwork Hold'
    _inherit = 'gt.artwork.immutable'
    production_id = fields.Many2one('mrp.production', required=True, ondelete='restrict')
    company_id = fields.Many2one('res.company', required=True, index=True)
    proof_id = fields.Many2one('gt.artwork.proof', ondelete='restrict')
    release_id = fields.Many2one('gt.artwork.release', ondelete='restrict')
    reason = fields.Text(required=True)
    held_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    held_at = fields.Datetime(required=True)
    resolution_ids = fields.One2many('gt.artwork.hold.resolution', 'hold_id', readonly=True)


class HoldResolution(models.Model):
    _name = 'gt.artwork.hold.resolution'
    _description = 'Manufacturing Artwork Hold Resolution'
    _inherit = 'gt.artwork.immutable'
    hold_id = fields.Many2one('gt.artwork.production.hold', required=True, ondelete='restrict')
    company_id = fields.Many2one('res.company', required=True, index=True)
    reason = fields.Text(required=True)
    resolved_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    resolved_at = fields.Datetime(required=True)
    _hold_unique = models.Constraint('UNIQUE(hold_id)', 'This hold is already resolved.')


class Production(models.Model):
    _inherit = 'mrp.production'
    gt_artwork_required = fields.Boolean(string='Artwork Required', readonly=True, copy=False)
    gt_artwork_requirement_locked = fields.Boolean(readonly=True, copy=False)
    gt_artwork_partner_id = fields.Many2one('res.partner', string='Intended Artwork Customer', readonly=True, copy=False, ondelete='restrict')
    gt_artwork_source_verified = fields.Boolean(readonly=True, copy=False)
    gt_artwork_source_line_id = fields.Many2one('sale.order.line', readonly=True, copy=False, ondelete='restrict', check_company=True)
    gt_artwork_proof_id = fields.Many2one('gt.artwork.proof', string='Artwork Proof', readonly=True, copy=False, ondelete='restrict', check_company=True)
    gt_artwork_binding_id = fields.Many2one('gt.artwork.production.binding', readonly=True, copy=False, ondelete='restrict', check_company=True)
    gt_artwork_binding_ids = fields.One2many('gt.artwork.production.binding', 'production_id', string='Artwork Binding History', readonly=True)
    gt_artwork_hold_ids = fields.One2many('gt.artwork.production.hold', 'production_id', string='Artwork Hold History', readonly=True)
    gt_artwork_version_id = fields.Many2one(related='gt_artwork_binding_id.version_id', string='Released Version')
    gt_artwork_release_id = fields.Many2one(related='gt_artwork_binding_id.release_id', string='Production Release')
    gt_artwork_approval_id = fields.Many2one(related='gt_artwork_binding_id.approval_id')
    gt_artwork_bound_at = fields.Datetime(related='gt_artwork_binding_id.bound_at')
    gt_artwork_file_name = fields.Char(related='gt_artwork_binding_id.file_name_snapshot')
    gt_artwork_checksum = fields.Char(related='gt_artwork_binding_id.file_checksum_snapshot')
    gt_artwork_reference = fields.Char(related='gt_artwork_binding_id.artwork_reference_snapshot')
    gt_artwork_version_name = fields.Char(related='gt_artwork_binding_id.artwork_version_snapshot')
    gt_artwork_release_reference = fields.Char(related='gt_artwork_binding_id.release_id.name')
    gt_artwork_release_date = fields.Datetime(related='gt_artwork_binding_id.release_id.released_at')
    gt_artwork_approval_date = fields.Datetime(related='gt_artwork_binding_id.release_id.approval_datetime_snapshot')
    gt_artwork_access_label = fields.Char(compute='_compute_artwork_access_label', string='Artwork Access')
    gt_artwork_started_at = fields.Datetime(readonly=True, copy=False)
    gt_artwork_status = fields.Selection(ARTWORK_STATUS, compute='_compute_artwork', string='Artwork Status', search='_search_artwork_status')
    gt_artwork_ready = fields.Boolean(compute='_compute_artwork', search='_search_artwork_ready')
    gt_artwork_hold = fields.Boolean(compute='_compute_artwork', search='_search_artwork_hold')
    gt_artwork_block_reason = fields.Char(compute='_compute_artwork')

    @api.depends('state', 'gt_artwork_version_name')
    def _compute_artwork_access_label(self):
        for job in self:
            label = 'Historical bound artwork; not authorization for new production' if job.state in ('done', 'cancel') else 'Current bound production artwork'
            job.gt_artwork_access_label = f'{label} — {job.gt_artwork_version_name or "no binding"}'

    def _artwork_sources(self):
        self.ensure_one()
        production = self.sudo()
        lines = production.sale_line_id
        frontier = production.move_dest_ids | production.move_finished_ids.move_dest_ids
        seen = self.env['stock.move'].sudo().browse()
        while frontier:
            seen |= frontier
            lines |= frontier.sale_line_id
            frontier = frontier.move_dest_ids - seen
        return lines.filtered(lambda l: not l.display_type)

    def _artwork_started(self):
        self.ensure_one()
        return bool(self.gt_artwork_started_at or self.qty_produced or self.state in ('progress', 'to_close', 'done')
                    or self.workorder_ids.filtered(lambda w: w.state in ('progress', 'done'))
                    or self.move_raw_ids.filtered(lambda m: m.picked or m.state == 'done'))

    def _artwork_lock_rows(self):
        if not self:
            return
        self.flush_recordset()
        for production_id in sorted(self.ids):
            self.env.cr.execute('UPDATE mrp_production SET id=id WHERE id=%s', [production_id])
        self.invalidate_recordset()

    def _artwork_locks(self):
        self.check_access('write')
        proofs = self.sudo().gt_artwork_proof_id | self._artwork_all_source_proofs()
        if proofs:
            proofs.sorted('id')._lock()
        self._artwork_lock_rows()

    def _artwork_all_source_proofs(self):
        proofs = self.env['gt.artwork.proof'].sudo().browse()
        for job in self:
            proofs |= job._artwork_sources().gt_artwork_proof_id
        return proofs

    def _artwork_sync(self):
        for job in self:
            if job.state in ('done', 'cancel'):
                continue
            sources = job._artwork_sources()
            required = job.gt_artwork_required or any(sources.mapped('gt_artwork_required'))
            values = {'gt_artwork_required': bool(required)}
            if len(sources) == 1 and not job.gt_artwork_binding_id:
                values.update(gt_artwork_proof_id=sources.gt_artwork_proof_id.id,
                              gt_artwork_partner_id=sources.order_id.partner_id.id)
                if job.gt_artwork_source_verified and not job.gt_artwork_source_line_id:
                    values['gt_artwork_source_line_id'] = sources.id
            super(Production, job.sudo()).write(values)

    def _artwork_open_holds(self):
        return self.env['gt.artwork.production.hold'].sudo().search([
            ('production_id', '=', self.id), ('resolution_ids', '=', False)])

    def _artwork_result(self, integrity=False, ignore_hold=False, historical=False, recorded=None):
        self.ensure_one()
        job = self.sudo()
        sources = job._artwork_sources()
        required = job.gt_artwork_required or any(sources.mapped('gt_artwork_required'))
        proof = job.gt_artwork_proof_id
        if len(sources) == 1 and not job.gt_artwork_binding_id:
            proof = sources.gt_artwork_proof_id
        result = self.env['gt.artwork.readiness']._evaluate(required, proof, job.company_id, job.product_id,
            job.gt_artwork_partner_id or (sources.order_id.partner_id if len(sources) == 1 else None),
            sources if len(sources) == 1 else None,
            release=job.gt_artwork_release_id if job.gt_artwork_binding_id else None,
            binding=job.gt_artwork_binding_id, hold=(job.id in recorded['holds'] if recorded is not None else bool(job._artwork_open_holds())) and not ignore_hold,
            recorded=recorded,
            integrity=integrity, historical=historical)
        if required and len(sources) > 1:
            result.update(ready=False, code='source_ambiguous', explanation='Multiple sales demands require standard Odoo order separation before artwork production.')
        if required and sources and (not job.gt_artwork_source_verified or sources != job.gt_artwork_source_line_id):
            result.update(ready=False, code='source_ambiguous', explanation='Sales demand was manually selected or changed. An Artwork Manager must verify and bind the exact customer artwork.')
        if required and len(sources) == 1 and sources.company_id != job.company_id:
            result.update(ready=False, code='company_mismatch', explanation='Manufacturing and originating sales demand belong to different companies.')
        if required and len(sources) == 1 and sources.product_id != job.product_id:
            result.update(ready=False, code='product_mismatch', explanation='Manufacturing and originating sales demand require the exact same product variant.')
        if required and len(sources) == 1 and sources.order_id.state == 'cancel' and not historical:
            result.update(ready=False, code='release_invalid', explanation='Originating sales demand is cancelled.')
        if required and not sources and not job.gt_artwork_partner_id:
            result.update(ready=False, code='customer_mismatch', explanation='A manager must associate a proof and explicit intended customer.')
        return result

    @api.depends('gt_artwork_binding_id', 'gt_artwork_proof_id.state', 'gt_artwork_required', 'sale_line_id',
                 'gt_artwork_hold_ids.resolution_ids', 'gt_artwork_proof_id.release_id')
    def _compute_artwork(self):
        for job in self:
            result = job._artwork_result()
            job.gt_artwork_ready = result['ready']
            job.gt_artwork_status = result['code']
            job.gt_artwork_block_reason = result['explanation']
            job.gt_artwork_hold = bool(job._artwork_open_holds())

    @api.model
    def _search_artwork_status(self, operator, value):
        records = self.search([])
        values = value if isinstance(value, (list, tuple)) else [value]
        match = records.filtered(lambda p: (p.gt_artwork_status in values) == (operator in ('=', 'in')))
        return [('id', 'in', match.ids)]

    @api.model
    def _search_artwork_ready(self, operator, value):
        return self._search_artwork_boolean('gt_artwork_ready', operator, value)

    @api.model
    def _search_artwork_hold(self, operator, value):
        return self._search_artwork_boolean('gt_artwork_hold', operator, value)

    def _search_artwork_boolean(self, name, operator, value):
        positive = bool(value if isinstance(value, bool) else True in value)
        if operator in ('!=', 'not in'):
            positive = not positive
        return [('id', 'in', self.search([]).filtered(lambda p: bool(p[name]) == positive).ids)]

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for original in vals_list:
            values = dict(original)
            if any(k.startswith('gt_artwork_') for k in values):
                raise AccessError('Manufacturing artwork identity requires controlled association.')
            defaults = self.default_get(['product_id', 'sale_line_id'])
            values.setdefault('product_id', defaults.get('product_id'))
            values.setdefault('sale_line_id', defaults.get('sale_line_id', False))
            product = self.env['product.product'].browse(values.get('product_id'))
            line = self.env['sale.order.line'].sudo().browse(values.get('sale_line_id'))
            values['gt_artwork_required'] = bool(product.gt_artwork_required or line.gt_artwork_required)
            if values['gt_artwork_required'] and (values.get('state') in ('progress', 'to_close', 'done') or values.get('qty_producing')):
                raise UserError('Create a planned manufacturing order before recording production.')
            if not values['gt_artwork_required']:
                physical_defaults = self.default_get(['state', 'qty_producing'])
                for key in ('state', 'qty_producing'):
                    if key in physical_defaults:
                        values.setdefault(key, physical_defaults[key])
            values['gt_artwork_requirement_locked'] = True
            values.update(gt_artwork_partner_id=False, gt_artwork_proof_id=False,
                          gt_artwork_binding_id=False, gt_artwork_started_at=False)
            # Standard sale_mrp procurement creates MOs as the trusted server
            # user. A manually supplied sale_line_id is not itself authority to
            # retrieve another customer's artwork. Normal users need manager
            # association; caller context cannot create this provenance marker.
            values['gt_artwork_source_verified'] = bool(self.env.su or self.env.user.has_group('gt_artwork_proof_approval.group_manager'))
            values['gt_artwork_source_line_id'] = line.id if values['gt_artwork_source_verified'] else False
            prepared.append(values)
        with self.env.cr.savepoint():
            from .sales import SaleLine
            for values in prepared:
                line = self.env['sale.order.line'].sudo().browse(values.get('sale_line_id'))
                if line and line.gt_artwork_required:
                    if line.company_id.id != values.get('company_id', self.env.company.id):
                        raise AccessError('Manufacturing and sales demand companies must match.')
                    line._artwork_lock()
                    super(SaleLine, line).write({'gt_artwork_requirement_locked': True})
            clean = self.with_context({k: v for k, v in self.env.context.items()
                if not k.startswith('default_gt_artwork_') and k not in ('default_state', 'default_qty_producing')})
            jobs = super(Production, clean).create(prepared)
            jobs._artwork_sync()
            return jobs

    def write(self, values):
        if any(k.startswith('gt_artwork_') for k in values):
            raise AccessError('Manufacturing artwork requirement and evidence are controlled.')
        with self.env.cr.savepoint():
            if {'product_id', 'company_id', 'sale_line_id'} & values.keys():
                for job in self:
                    if job.gt_artwork_required or job.gt_artwork_binding_id:
                        if any(k in values and values[k] != job[k].id for k in ('product_id', 'company_id', 'sale_line_id')):
                            raise UserError('Artwork manufacturing identity cannot be reassigned. Create a separate job.')
            if values.get('state') in ('progress', 'to_close', 'done') or values.get('qty_producing', 0) > 0:
                self._artwork_gate()
            result = super().write(values)
            if {'product_id', 'sale_line_id', 'move_dest_ids'} & values.keys():
                self._artwork_sync()
            return result

    def _artwork_gate(self):
        relevant = self.filtered(lambda p: p.gt_artwork_required or any(p._artwork_sources().mapped('gt_artwork_required')))
        if not relevant:
            return
        relevant._artwork_locks()
        relevant._artwork_sync()
        for job in relevant.sorted('id'):
            if job.company_id not in self.env.companies:
                raise AccessError('Manufacturing company is not authorized.')
            result = job._artwork_result(integrity=True)
            if not result['ready']:
                _logger.warning('manufacturing_gate_blocked production=%s proof=%s actor=%s reason=%s',
                    job.id, result['proof'].id, self.env.uid, result['code'])
                raise UserError(f'Production is blocked for {job.name}. {result["explanation"]}')
            if not job.gt_artwork_binding_id:
                job._artwork_bind(result, 'Initial production execution binding')
            if not job.gt_artwork_started_at:
                super(Production, job.sudo()).write({'gt_artwork_started_at': fields.Datetime.now()})

    def _artwork_bind(self, result, reason):
        self.ensure_one()
        release = result['release']
        old = self.gt_artwork_binding_id
        binding = self.env['gt.artwork.production.binding']._append(dict(production_id=self.id,
            company_id=self.company_id.id, proof_id=result['proof'].id, version_id=result['version'].id,
            approval_id=result['approval'].id, release_id=release.id, approval_cycle=release.approval_cycle,
            artwork_reference_snapshot=release.proof_reference_snapshot, artwork_version_snapshot=release.artwork_version_snapshot,
            file_name_snapshot=release.file_name_snapshot, file_checksum_snapshot=release.file_checksum_snapshot,
            customer_snapshot=release.customer_name_snapshot, product_snapshot=release.product_name_snapshot,
            bound_by=self.env.uid, bound_at=fields.Datetime.now(), reason=text_value(reason)))
        super(Production, self.sudo()).write({'gt_artwork_binding_id': binding.id, 'gt_artwork_proof_id': result['proof'].id})
        self.env['gt.artwork.event']._record_event(result['proof'],
            'manufacturing_artwork_rebound' if old else 'manufacturing_artwork_bound', reason, result['version'], production=self)
        return binding

    def _artwork_associate(self, proof, partner, reason):
        self.ensure_one()
        manager(self)
        self.check_access('write')
        proof.check_access('read')
        text_value(reason)
        with self.env.cr.savepoint():
            (proof | self.gt_artwork_proof_id).sudo().sorted('id')._lock()
            self._artwork_lock_rows()
            if self._artwork_started() or self.state in ('done', 'cancel'):
                raise UserError('Artwork cannot be substituted after physical production starts.')
            sources = self._artwork_sources()
            if len(sources) > 1:
                raise UserError('Separate ambiguous manufacturing demand using standard Odoo orders.')
            if sources and (proof.sale_order_line_id != sources or sources.order_id.partner_id != partner):
                raise UserError('The proof and intended customer must match the originating sales line.')
            result = self.env['gt.artwork.readiness']._evaluate(True, proof.sudo(), self.company_id, self.product_id,
                partner, sources, integrity=True)
            if not result['ready']:
                raise UserError(result['explanation'])
            if self.gt_artwork_binding_id.release_id == result['release']:
                return self.gt_artwork_binding_id
            super(Production, self.sudo()).write({'gt_artwork_required': True, 'gt_artwork_partner_id': partner.id,
                                                'gt_artwork_proof_id': proof.id,
                                                'gt_artwork_source_verified': True, 'gt_artwork_source_line_id': sources.id})
            return self._artwork_bind(result, reason)

    def _artwork_place_hold(self, reason, actor=None):
        self.ensure_one()
        hold = self.env['gt.artwork.production.hold']._append(dict(production_id=self.id, company_id=self.company_id.id,
            proof_id=self.gt_artwork_proof_id.id, release_id=self.gt_artwork_release_id.id,
            reason=text_value(reason), held_by=actor or self.env.uid, held_at=fields.Datetime.now()))
        if self.gt_artwork_proof_id:
            self.env['gt.artwork.event']._record_event(self.gt_artwork_proof_id.sudo(), 'production_hold_created', reason, production=self)
        return hold

    def _artwork_hold_action(self, reason, resolve=False):
        self.ensure_one()
        manager(self)
        text_value(reason)
        with self.env.cr.savepoint():
            self._artwork_locks()
            if not self.gt_artwork_required and not any(self._artwork_sources().mapped('gt_artwork_required')):
                raise UserError('Artwork holds apply to artwork-required manufacturing orders.')
            if self.state in ('done', 'cancel'):
                raise UserError('Completed and cancelled jobs retain historical artwork evidence.')
            if not resolve:
                return self._artwork_place_hold(reason)
            result = self._artwork_result(integrity=True, ignore_hold=True)
            if not result['ready'] or not self.gt_artwork_binding_id:
                raise UserError('Rebind valid released artwork before resolving the hold. ' + result['explanation'])
            for hold in self._artwork_open_holds():
                self.env['gt.artwork.hold.resolution']._append(dict(hold_id=hold.id, company_id=self.company_id.id,
                    reason=reason, resolved_by=self.env.uid, resolved_at=fields.Datetime.now()))
            if self.gt_artwork_proof_id:
                self.env['gt.artwork.event']._record_event(self.gt_artwork_proof_id.sudo(), 'production_hold_resolved', reason, production=self)
            return True

    def action_artwork_associate(self):
        manager(self)
        return self.env['gt.artwork.proof']._operation_window.__func__(self, 'associate')

    def action_artwork_hold(self):
        manager(self)
        return self.env['gt.artwork.proof']._operation_window.__func__(self, 'hold')

    def action_artwork_resolve_hold(self):
        manager(self)
        return self.env['gt.artwork.proof']._operation_window.__func__(self, 'resolve')

    def action_download_released_artwork(self):
        self._artwork_download(audit=False)
        return {'type': 'ir.actions.act_url', 'url': f'/artwork/production/{self.id}/released', 'target': 'new'}

    def _artwork_download(self, audit=True):
        self.ensure_one()
        if self.env.user.share or not self.env.user.has_group('gt_artwork_proof_approval.group_production'):
            raise AccessError('An authenticated Artwork Production User is required.')
        self.check_access('read')
        if self.company_id not in self.env.companies:
            raise AccessError('Manufacturing company is not authorized.')
        job = self.sudo()
        if not job.gt_artwork_binding_id:
            raise AccessError('No released artwork is bound to this manufacturing order.')
        result = job._artwork_result(integrity=True, historical=job.state in ('done', 'cancel'), ignore_hold=job.state in ('done', 'cancel'))
        if not result['ready']:
            raise UserError(result['explanation'])
        if audit:
            self.env['gt.artwork.event']._record_event(result['proof'], 'released_artwork_downloaded',
                'Historical artwork download' if job.state in ('done', 'cancel') else 'Current released artwork download', result['version'], production=self)
        return result['version'].with_context(bin_size=False)

    def action_start(self):
        with self.env.cr.savepoint():
            self._artwork_gate()
            return super().action_start()

    def button_mark_done(self):
        with self.env.cr.savepoint():
            self._artwork_gate()
            return super().button_mark_done()

    def _get_backorder_mo_vals(self):
        values = super()._get_backorder_mo_vals()
        # copy_data includes copy=True standard fields, never evidence pointers.
        return values

    def _split_productions(self, amounts=False, cancel_remaining_qty=False, set_consumed_qty=False):
        with self.env.cr.savepoint():
            required = self.filtered('gt_artwork_required')
            required._artwork_locks()
            if any(len(p._artwork_sources()) > 1 for p in required):
                raise UserError('Ambiguous artwork demand cannot be split. Separate sales demand first.')
            result = super()._split_productions(amounts, cancel_remaining_qty, set_consumed_qty)
            for original in required:
                children = result.filtered(lambda p: p != original and p.production_group_id == original.production_group_id)
                for child in children:
                    super(Production, child.sudo()).write({'gt_artwork_required': True,
                        'gt_artwork_proof_id': original.gt_artwork_proof_id.id,
                        'gt_artwork_partner_id': original.gt_artwork_partner_id.id})
                    readiness = child._artwork_result(integrity=True)
                    if readiness['ready']:
                        child._artwork_bind(readiness, 'Binding inherited sales demand after manufacturing split')
                    else:
                        child._artwork_place_hold('Split requires artwork validation: ' + readiness['explanation'])
            return result

    def action_merge(self):
        if any(p.gt_artwork_required or any(p._artwork_sources().mapped('gt_artwork_required')) for p in self):
            raise UserError('Merging artwork-specific manufacturing is unsupported; keep independently authorized orders separate.')
        return super().action_merge()


class Workorder(models.Model):
    _inherit = 'mrp.workorder'

    @api.model_create_multi
    def create(self, vals_list):
        with self.env.cr.savepoint():
            for values in vals_list:
                defaults = self.default_get(['state', 'qty_produced', 'qty_producing', 'production_id'])
                physical = dict(defaults, **values)
                if physical.get('state') in ('progress', 'done') or physical.get('qty_produced', 0) > 0 or physical.get('qty_producing', 0) > 0:
                    production_id = values.get('production_id') or self.default_get(['production_id']).get('production_id')
                    self.env['mrp.production'].browse(production_id)._artwork_gate()
            return super().create(vals_list)

    def button_start(self, raise_on_invalid_state=False):
        with self.env.cr.savepoint():
            self.production_id._artwork_gate()
            return super().button_start(raise_on_invalid_state=raise_on_invalid_state)

    def button_finish(self):
        with self.env.cr.savepoint():
            self.production_id._artwork_gate()
            return super().button_finish()

    def write(self, values):
        with self.env.cr.savepoint():
            if values.get('state') in ('progress', 'done') or values.get('qty_produced', 0) > 0 or values.get('qty_producing', 0) > 0:
                self.production_id._artwork_gate()
            if 'production_id' in values and any(p.gt_artwork_required for p in self.production_id):
                raise AccessError('Artwork work orders cannot be moved between manufacturing orders.')
            if values.get('production_id'):
                destination = self.env['mrp.production'].browse(values['production_id'])
                required = destination.gt_artwork_required or any(destination._artwork_sources().mapped('gt_artwork_required'))
                if required and any(w.production_id != destination and (w.state in ('progress', 'done') or w.qty_produced or w.time_ids) for w in self):
                    raise AccessError('Started work orders cannot be attached to artwork manufacturing orders.')
            return super().write(values)


class StockMove(models.Model):
    _inherit = 'stock.move'

    @api.model_create_multi
    def create(self, vals_list):
        with self.env.cr.savepoint():
            for values in vals_list:
                if values.get('picked', self.env.context.get('default_picked')) or values.get('state', self.env.context.get('default_state')) == 'done':
                    relations = dict(self.default_get(['production_id', 'raw_material_production_id']), **values)
                    jobs = self.env['mrp.production'].browse([v for k, v in relations.items()
                        if k in ('production_id', 'raw_material_production_id') and v])
                    jobs._artwork_gate()
            return super().create(vals_list)

    def _artwork_productions(self):
        return self.raw_material_production_id | self.production_id

    def write(self, values):
        with self.env.cr.savepoint():
            productions = self._artwork_productions()
            if {'raw_material_production_id', 'production_id'} & values.keys():
                for move in self:
                    changed = any(key in values and values[key] != move[key].id
                                  for key in ('raw_material_production_id', 'production_id'))
                    if changed and (move.picked or move.state == 'done'):
                        targets = self.env['mrp.production'].browse([values[key] for key in
                            ('raw_material_production_id', 'production_id') if values.get(key)])
                        if any(p.gt_artwork_required or any(p._artwork_sources().mapped('gt_artwork_required')) for p in targets):
                            raise AccessError('Picked or completed stock moves cannot be attached to artwork manufacturing orders.')
            if {'raw_material_production_id', 'production_id'} & values.keys():
                for move in self:
                    if any(p.gt_artwork_required for p in move._artwork_productions()) and any(
                            key in values and values[key] != move[key].id for key in ('raw_material_production_id', 'production_id')):
                        raise AccessError('Artwork manufacturing moves cannot be detached or reassigned.')
            if values.get('state') == 'done' or values.get('picked') or ('quantity' in values and any(self.mapped('picked'))):
                productions._artwork_gate()
            if {'raw_material_production_id', 'production_id', 'product_id', 'sale_line_id', 'move_dest_ids'} & values.keys():
                if any(p.gt_artwork_required and p._artwork_started() for p in productions):
                    raise UserError('Artwork manufacturing move identity is frozen after execution begins.')
            return super().write(values)

    def _action_done(self, cancel_backorder=False):
        with self.env.cr.savepoint():
            self._artwork_productions()._artwork_gate()
            return super()._action_done(cancel_backorder=cancel_backorder)


class StockMoveLine(models.Model):
    _inherit = 'stock.move.line'

    def write(self, values):
        with self.env.cr.savepoint():
            if values.get('move_id'):
                destination = self.env['stock.move'].browse(values['move_id'])
                targets = destination._artwork_productions()
                if any(p.gt_artwork_required or any(p._artwork_sources().mapped('gt_artwork_required')) for p in targets):
                    if any(line.move_id != destination and (line.picked or line.move_id.state == 'done' or destination.state == 'done') for line in self):
                        raise AccessError('Picked or completed stock move lines cannot be attached to artwork manufacturing orders.')
            if values.get('picked') or values.get('state') == 'done' or ('quantity' in values and any(self.mapped('picked'))):
                self.move_id._artwork_productions()._artwork_gate()
            if {'move_id', 'product_id'} & values.keys():
                for line in self:
                    if any(p.gt_artwork_required for p in line.move_id._artwork_productions()) and any(
                            key in values and values[key] != line[key].id for key in ('move_id', 'product_id')):
                        raise AccessError('Artwork manufacturing move lines cannot be reassigned.')
            return super().write(values)

    @api.model_create_multi
    def create(self, vals_list):
        with self.env.cr.savepoint():
            for values in vals_list:
                move = self.env['stock.move'].browse(values.get('move_id') or self.default_get(['move_id']).get('move_id'))
                if values.get('picked', self.env.context.get('default_picked')) or move.picked or move.state == 'done' or self.env.context.get('default_state') == 'done':
                    move._artwork_productions()._artwork_gate()
            return super().create(vals_list)


class WorkcenterProductivity(models.Model):
    _inherit = 'mrp.workcenter.productivity'

    @api.model_create_multi
    def create(self, vals_list):
        with self.env.cr.savepoint():
            for values in vals_list:
                workorder_id = values.get('workorder_id') or self.default_get(['workorder_id']).get('workorder_id')
                if workorder_id:
                    self.env['mrp.workorder'].browse(workorder_id).production_id._artwork_gate()
            return super().create(vals_list)

    def write(self, values):
        with self.env.cr.savepoint():
            if values.get('workorder_id') or values.get('date_start'):
                jobs = self.workorder_id.production_id
                if values.get('workorder_id'):
                    jobs |= self.env['mrp.workorder'].browse(values['workorder_id']).production_id
                jobs._artwork_gate()
            return super().write(values)
