from odoo import api, fields, models
from odoo.exceptions import AccessError
from ..models.file_validation import validate_file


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
        prepared = []
        for values in vals_list:
            vals = dict(values)
            proof = self.env['gt.artwork.proof'].browse(vals.get('proof_id'))
            proof._check_upload_authority()
            metadata = validate_file(vals.get('file_data'), vals.get('file_name'),
                                     proof.company_id.sudo().artwork_max_file_mb * 1024 * 1024)
            vals.update({key: metadata[key] for key in ('file_data', 'file_name')})
            prepared.append(vals)
        return super().create(prepared)

    def write(self, vals):
        for wizard in self:
            wizard.proof_id._check_upload_authority()
            proof = self.env['gt.artwork.proof'].browse(vals.get('proof_id', wizard.proof_id.id))
            proof._check_upload_authority()
            values = dict(vals)
            if {'proof_id', 'file_data', 'file_name'} & vals.keys():
                metadata = validate_file(vals.get('file_data', wizard.file_data),
                    vals.get('file_name', wizard.file_name),
                    proof.company_id.sudo().artwork_max_file_mb * 1024 * 1024)
                values.update({key: metadata[key] for key in ('file_data', 'file_name')})
            super(UploadWizard, wizard).write(values)
        return True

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
        if any(path and path[0].split('@')[0].split('.')[0] == 'file_data' for path in fields):
            raise AccessError('Artwork bytes cannot be exported.')
        return super()._export_rows(fields, _is_toplevel_call=_is_toplevel_call)
