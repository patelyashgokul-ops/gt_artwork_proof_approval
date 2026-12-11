from odoo import models
from odoo.exceptions import AccessError


class IrBinary(models.AbstractModel):
    _inherit = 'ir.binary'

    def _find_record(self, xmlid=None, res_model='ir.attachment', res_id=None, access_token=None, field=None):
        # Resolve XML IDs too; limited field tokens must never bypass artwork ACLs.
        target = self.env.ref(xmlid, False) if xmlid else None
        if res_model in ('gt.artwork.version', 'gt.artwork.upload.wizard', 'gt.artwork.revision.wizard') or (
            target and target._name in ('gt.artwork.version', 'gt.artwork.upload.wizard', 'gt.artwork.revision.wizard')
        ):
            if access_token:
                raise AccessError('Artwork files require an authenticated authorized user, not a token.')
            record = target or self.env[res_model].browse(res_id).exists()
            if not record:
                raise AccessError('Artwork file is unavailable.')
            record.check_access('read')
            if record._name == 'gt.artwork.version':
                record.proof_id.check_access('read')
                if record.state == 'approved':
                    record._verify_integrity()
            return record
        return super()._find_record(xmlid, res_model, res_id, access_token, field)
