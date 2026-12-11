from odoo import fields, models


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

    def action_reopen(self):
        self.ensure_one()
        self.check_access('read')
        self.proof_id._request_revision(self.reason, self.file_name, self.file_data, self.revision_notes)
        self.unlink()
        return {'type': 'ir.actions.act_window_close'}
