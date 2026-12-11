from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class ArtworkConfiguration(models.TransientModel):
    _name = 'gt.artwork.configuration.wizard'
    _description = 'Company Artwork Configuration'

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    max_file_mb = fields.Integer(required=True, default=lambda s: s.env.company.sudo().artwork_max_file_mb)
    turnaround_days = fields.Integer(required=True, default=lambda s: s.env.company.sudo().artwork_turnaround_days)

    @api.model
    def default_get(self, fields_list):
        if not self.env.user.has_group('gt_artwork_proof_approval.group_manager'):
            raise AccessError('Only Artwork Managers can read artwork configuration.')
        return super().default_get(fields_list)

    @api.onchange('company_id')
    def _onchange_company(self):
        if not self.env.user.has_group('gt_artwork_proof_approval.group_manager'):
            raise AccessError('Only Artwork Managers can read artwork configuration.')
        if self.company_id in self.env.companies:
            self.max_file_mb = self.company_id.sudo().artwork_max_file_mb
            self.turnaround_days = self.company_id.sudo().artwork_turnaround_days

    def action_save(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('gt_artwork_proof_approval.group_manager') or self.company_id not in self.env.companies:
            raise AccessError('Artwork configuration requires an authorized company manager.')
        if not 1 <= self.max_file_mb <= 100 or not 1 <= self.turnaround_days <= 365:
            raise ValidationError('File size must be 1–100 MB and turnaround 1–365 days.')
        # Narrow elevation: managers do not receive general res.company write access.
        self.company_id.sudo().write({'artwork_max_file_mb': self.max_file_mb,
                                     'artwork_turnaround_days': self.turnaround_days})
        return {'type': 'ir.actions.act_window_close'}
