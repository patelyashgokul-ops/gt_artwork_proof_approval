from collections import Counter, defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .artwork import PROOF_STATES
from .performance import average, performance

GROUP = 'gt_artwork_proof_approval.group_'
PROOF = 'gt.artwork.proof'


class Proof(models.Model):
    _inherit = PROOF

    review_overdue = fields.Boolean(compute='_compute_overdue', search='_search_overdue')

    def _compute_overdue(self):
        dates = {c.id: c._artwork_today() for c in self.company_id}
        for proof in self:
            proof.review_overdue = bool(proof.state == 'in_review' and proof.approval_cycle
                                        and proof.review_deadline and proof.review_deadline < dates[proof.company_id.id])

    def _search_overdue(self, operator, value):
        if operator not in ('in', 'not in', '=', '!='):
            return NotImplemented
        positive = value if isinstance(value, bool) else True in value
        if operator in ('not in', '!='):
            positive = not positive
        ids = self.search([('state', '=', 'in_review')]).filtered('review_overdue').ids
        return [('id', 'in' if positive else 'not in', ids)]


class Version(models.Model):
    _inherit = 'gt.artwork.version'

    def action_verify_restored(self):
        self.ensure_one()
        if not self.env.user.has_group(GROUP + 'manager'):
            raise AccessError(_('Artwork Manager access required.'))
        self.check_access('read')
        self.proof_id._lock()
        if self.id not in incidents(self.proof_id):
            raise UserError(_('There is no open integrity incident for this version.'))
        self.with_context(bin_size=False)._verify_integrity()
        self.env['gt.artwork.event']._record_event(self.proof_id, 'integrity_restored',
            'Manager verified restored file against the original evidence.', self)
        return True


def incidents(proofs):
    events = proofs.env['gt.artwork.event']
    latest = events._read_group([('proof_id', 'in', proofs.ids), ('version_id', '!=', False),
                                 ('event_type', 'in', ['file_integrity_failure', 'integrity_restored'])],
                                ['version_id'], ['id:max'])
    return {e.version_id.id: e for e in events.browse([i for v, i in latest])
            if e.event_type == 'file_integrity_failure'}

