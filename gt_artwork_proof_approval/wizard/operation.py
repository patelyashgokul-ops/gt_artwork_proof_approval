from odoo import fields, models
from odoo.exceptions import ValidationError


class Operation(models.TransientModel):
    _name = 'gt.artwork.operation.wizard'
    _description = 'Controlled Artwork Production Operation'
    _check_company_auto = True
    operation = fields.Selection([(s, s.title()) for s in ('release', 'associate', 'hold', 'resolve', 'replace')], required=True)
    proof_id = fields.Many2one('gt.artwork.proof', check_company=True)
    production_id = fields.Many2one('mrp.production', check_company=True)
    sale_line_id = fields.Many2one('sale.order.line', check_company=True)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company, required=True)
    partner_id = fields.Many2one('res.partner', string='Intended Customer', check_company=True)
    reason = fields.Text(required=True)
    confirmed = fields.Boolean(string='I confirm the exact artwork and intended operation')

    def action_apply(self):
        self.ensure_one()
        self.check_access('read')
        if not self.confirmed:
            raise ValidationError('Explicit confirmation is required.')
        if self.operation == 'release':
            self.proof_id._release(self.reason)
        elif self.operation == 'associate':
            if not self.proof_id or not self.partner_id:
                raise ValidationError('Select the exact proof and intended customer.')
            self.production_id._artwork_associate(self.proof_id, self.partner_id, self.reason)
        elif self.operation in ('hold', 'resolve'):
            self.production_id._artwork_hold_action(self.reason, resolve=self.operation == 'resolve')
        elif self.operation == 'replace':
            self.sale_line_id._replace_cancelled_proof(self.reason)
        return {'type': 'ir.actions.act_window_close'}
