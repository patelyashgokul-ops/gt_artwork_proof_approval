from odoo import api, fields, models
from odoo.exceptions import AccessError


class UploadWizard(models.TransientModel):
    _name = 'gt.artwork.upload.wizard'
    _description = 'Upload Artwork Version'
    _check_company_auto = True

    proof_id = fields.Many2one('gt.artwork.proof', required=True, check_company=True)
    company_id = fields.Many2one(related='proof_id.company_id', store=True)
    file_data = fields.Binary(required=True, attachment=False)
    file_name = fields.Char(required=True)
    revision_notes = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self.env['gt.artwork.proof'].browse(vals.get('proof_id'))._check_upload_authority()
        return super().create(vals_list)

    def write(self, vals):
        for wizard in self:
            wizard.proof_id._check_upload_authority()
            if vals.get('proof_id'):
                self.env['gt.artwork.proof'].browse(vals['proof_id'])._check_upload_authority()
        return super().write(vals)

    def action_upload(self):
        self.ensure_one()
        self.check_access('read')
        self.proof_id._check_upload_authority()
        self.env['gt.artwork.version'].create({
            'proof_id': self.proof_id.id, 'file_data': self.file_data,
            'file_name': self.file_name, 'revision_notes': self.revision_notes,
        })
        # Minimize the lifetime of duplicate draft bytes in transient storage.
        self.unlink()
        return {'type': 'ir.actions.act_window_close'}

    def _export_rows(self, fields, *, _is_toplevel_call=True):
        if any(path and path[0] == 'file_data' for path in fields):
            raise AccessError('Artwork bytes cannot be exported.')
        return super()._export_rows(fields, _is_toplevel_call=_is_toplevel_call)
