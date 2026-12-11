from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class Company(models.Model):
    _inherit = 'res.company'

    artwork_max_file_mb = fields.Integer(default=25, groups='gt_artwork_proof_approval.group_manager')
    artwork_turnaround_days = fields.Integer(default=3, groups='gt_artwork_proof_approval.group_manager')

    @api.constrains('artwork_max_file_mb', 'artwork_turnaround_days')
    def _check_artwork_settings(self):
        for company in self:
            if not 1 <= company.artwork_max_file_mb <= 100:
                raise ValidationError('Artwork file size must be between 1 and 100 MB.')
            if not 1 <= company.artwork_turnaround_days <= 365:
                raise ValidationError('Artwork turnaround must be between 1 and 365 days.')

    def write(self, vals):
        if {'artwork_max_file_mb', 'artwork_turnaround_days'} & vals.keys():
            if not self.env.user.has_group('gt_artwork_proof_approval.group_manager'):
                raise AccessError('Only Artwork Managers can configure artwork.')
            if any(c not in self.env.companies for c in self):
                raise AccessError('Company is not authorized.')
        return super().write(vals)


class Settings(models.TransientModel):
    _inherit = 'res.config.settings'

    artwork_max_file_mb = fields.Integer(related='company_id.artwork_max_file_mb', readonly=False,
                                       groups='gt_artwork_proof_approval.group_manager')
    artwork_turnaround_days = fields.Integer(related='company_id.artwork_turnaround_days', readonly=False,
                                            groups='gt_artwork_proof_approval.group_manager')
