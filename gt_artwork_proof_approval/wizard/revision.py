from odoo import fields, models
from odoo.exceptions import AccessError


class RevisionWizard(models.TransientModel):
    _name = 'gt.artwork.revision.wizard'
    _description = 'Request New Artwork Revision'
    _check_company_auto = True

    proof_id = fields.Many2one('gt.artwork.proof', required=True, check_company=True)
    company_id = fields.Many2one(related='proof_id.company_id', store=True)
    reason = fields.Text(required=True)
    file_name = fields.Char(required=True)
    file_data = fields.Binary(required=True, attachment=False)
    revision_notes = fields.Text(required=True)
    impact_summary = fields.Text(compute='_compute_impact')
    impact_confirmed = fields.Boolean(string='I reviewed the manufacturing impact and confirm this revision')

    def _compute_impact(self):
        for wizard in self:
            jobs = self.env['mrp.production'].sudo().search([('gt_artwork_proof_id', '=', wizard.proof_id.id)])
            if jobs:
                jobs.with_user(self.env.user).check_access('read')
            wizard.impact_summary = '\n'.join(f'{p.name}: {p.state}; produced {p.qty_produced}; started {bool(p._artwork_started())}' for p in jobs) or 'No associated manufacturing orders.'

    def action_reopen(self):
        self.ensure_one()
        self.check_access('read')
        self.proof_id._request_revision(self.reason, self.file_name, self.file_data, self.revision_notes, confirmed=self.impact_confirmed)
        self.unlink()
        return {'type': 'ir.actions.act_window_close'}

    def _export_rows(self, fields, *, _is_toplevel_call=True):
        if any(path and path[0].split('@')[0].split('.')[0] == 'file_data' for path in fields):
            raise AccessError('Artwork bytes cannot be exported.')
        return super()._export_rows(fields, _is_toplevel_call=_is_toplevel_call)
