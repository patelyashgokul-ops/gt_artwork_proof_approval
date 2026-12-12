"""Customer review operations. Private helpers cannot be invoked through RPC."""
from datetime import timedelta

from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .artwork import ArtworkProof, PROTECTED
from .version import ArtworkVersion

STATEMENT = ('I confirm that I have reviewed this artwork version and approve the displayed '
             'file for the agreed printing or packaging requirements.')
PROTECTED.update({'review_requested_at', 'review_requested_by', 'last_customer_response_at',
                  'approval_cycle', 'approval_ids', 'comment_ids', 'approval_count', 'comment_count',
                  'last_approved_version_id', 'invitation_mail_ids', 'invitation_status', 'last_invitation_at', 'customer_organization_id'})


def text_value(value, required=True):
    if not isinstance(value, str) or len(value) > 10000 or (required and not value.strip()):
        raise ValidationError('Enter plain text between 1 and 10,000 characters.')
    return value.strip()


class ArtworkReview(models.Model):
    _inherit = 'gt.artwork.proof'

    reviewer_partner_ids = fields.Many2many('res.partner', 'gt_artwork_reviewer_rel', 'proof_id', 'partner_id',
                                           string='Authorized Reviewers', copy=False)
    customer_organization_id = fields.Many2one(related='partner_id.commercial_partner_id', string='Customer Organization')
    review_requested_at = fields.Datetime(readonly=True, copy=False)
    review_requested_by = fields.Many2one('res.users', readonly=True, copy=False, ondelete='restrict')
    review_deadline = fields.Date(default=lambda s: s.env.company._artwork_today() + timedelta(
        days=s.env.company.sudo().gt_artwork_default_approval_days))
    last_customer_response_at = fields.Datetime(readonly=True, copy=False)
    approval_cycle = fields.Integer(default=0, readonly=True, copy=False)
    approval_ids = fields.One2many('gt.artwork.approval', 'proof_id', readonly=True)
    comment_ids = fields.One2many('gt.artwork.comment', 'proof_id', readonly=True)
    approval_count = fields.Integer(compute='_compute_review_counts')
    comment_count = fields.Integer(compute='_compute_review_counts')
    last_approved_version_id = fields.Many2one('gt.artwork.version', readonly=True, copy=False, ondelete='restrict', check_company=True)
    invitation_mail_ids = fields.Many2many('mail.mail', 'gt_artwork_invitation_rel', 'proof_id', 'mail_id', readonly=True, copy=False,
                                          groups='gt_artwork_proof_approval.group_manager')
    last_invitation_at = fields.Datetime(readonly=True, copy=False)
    invitation_status = fields.Text(compute='_compute_invitation_status', groups='gt_artwork_proof_approval.group_manager')

    def _compute_invitation_status(self):
        labels = {'outgoing': 'Queued', 'sent': 'Sent to mail transport', 'exception': 'Failed', 'cancel': 'Cancelled'}
        for proof in self:
            proof.invitation_status = '\n'.join(
                f'{mail.email_to}: {labels.get(mail.state, mail.state)}' +
                (f' — {mail.failure_reason}' if mail.state == 'exception' and mail.failure_reason else '')
                for mail in proof.sudo().invitation_mail_ids)

    @api.depends('approval_ids', 'comment_ids')
    def _compute_review_counts(self):
        for proof in self:
            proof.approval_count = len(proof.approval_ids)
            proof.comment_count = len(proof.comment_ids)

    @api.constrains('reviewer_partner_ids', 'partner_id', 'company_id')
    def _check_reviewers(self):
        for proof in self:
            for partner in proof.reviewer_partner_ids.sudo():
                if (not partner.active or partner.commercial_partner_id != proof.partner_id.sudo().commercial_partner_id
                        or (partner.company_id and partner.company_id != proof.company_id)
                        or not self.env['res.users'].sudo().search_count([
                            ('partner_id', '=', partner.id), ('active', '=', True), ('share', '=', True),
                            ('company_ids', 'in', proof.company_id.id),
                            ('group_ids', 'in', self.env.ref('base.group_portal').id)])):
                    raise ValidationError('Reviewers must be active portal contacts of this customer and artwork company.')

    @api.model_create_multi
    def create(self, vals_list):
        if any('reviewer_partner_ids' in v for v in vals_list) and not self._is_manager():
            raise AccessError('Only an Artwork Manager may authorize reviewers.')
        for values in vals_list:
            if 'review_deadline' not in values:
                company = self.env['res.company'].browse(values.get('company_id') or self.env.company.id)
                if company not in self.env.companies:
                    raise AccessError('Company is not authorized.')
                values['review_deadline'] = company._artwork_today() + timedelta(days=company.sudo().gt_artwork_default_approval_days)
        with self.env.cr.savepoint():
            proofs = super().create(vals_list)
            for proof in proofs:
                if not proof.reviewer_partner_ids and self._is_manager():
                    users = self.env['res.users'].sudo().search([
                        ('partner_id', '=', proof.partner_id.id), ('share', '=', True), ('active', '=', True),
                        ('company_ids', 'in', proof.company_id.id),
                        ('group_ids', 'in', self.env.ref('base.group_portal').id)])
                    if users:
                        super(ArtworkProof, proof).write({'reviewer_partner_ids': [(6, 0, [proof.partner_id.id])]})
                proof._check_reviewers()
                for partner in proof.reviewer_partner_ids:
                    self.env['gt.artwork.event']._record_event(proof, 'reviewer_added', f'Reviewer authorized: {partner.name} ({partner.id}).')
            return proofs

    def write(self, vals):
        if 'reviewer_partner_ids' not in vals:
            return super().write(vals)
        if not self._is_manager():
            raise AccessError('Only an Artwork Manager may authorize reviewers.')
        with self.env.cr.savepoint():
            self._lock()
            self.check_access('write')
            others = {k: v for k, v in vals.items() if k != 'reviewer_partner_ids'}
            if others:
                super().write(others)
            for proof in self:
                before = proof.reviewer_partner_ids
                super(ArtworkProof, proof).write({'reviewer_partner_ids': vals['reviewer_partner_ids']})
                proof._check_reviewers()
                for kind, partners in [('reviewer_added', proof.reviewer_partner_ids - before),
                                       ('reviewer_removed', before - proof.reviewer_partner_ids)]:
                    for partner in partners:
                        self.env['gt.artwork.event']._record_event(proof, kind, f'Reviewer: {partner.name} ({partner.id}).')
        return True

    @api.model
    def _review_domain(self):
        user = self.env.user
        if not user.active or not user.partner_id.active or not user.has_group('base.group_portal') or not user.share:
            raise AccessError('Artwork is unavailable.')
        partner = user.partner_id
        domain = [('active', '=', True), ('reviewer_partner_ids', 'in', partner.id),
                ('partner_id.commercial_partner_id', '=', partner.commercial_partner_id.id),
                ('company_id', 'in', user.company_ids.ids), ('submitted_once', '=', True), ('approval_cycle', '>', 0)]
        if partner.company_id:
            domain.append(('company_id', '=', partner.company_id.id))
        return domain

    @api.model
    def _portal_proof(self, proof_id, lock=False):
        self._review_domain()  # Validate the authenticated account before lookup.
        partner = self.env.user.partner_id
        self.env.flush_all()

        def authorized():
            # Authorize using metadata only, before elevating the exact proof.
            # No ORM permission is granted to portal users and no unauthorized
            # proof/title/file value is read into a portal-facing recordset.
            self.env.cr.execute('''
                SELECT p.id FROM gt_artwork_proof p
                JOIN gt_artwork_reviewer_rel r ON r.proof_id = p.id
                JOIN res_partner customer ON customer.id = p.partner_id
                WHERE p.id = %s AND p.active AND p.submitted_once AND p.approval_cycle > 0
                  AND r.partner_id = %s AND customer.commercial_partner_id = %s
                  AND p.company_id = ANY(%s) AND (p.company_id = %s OR %s = 0)
            ''', [int(proof_id), partner.id, partner.commercial_partner_id.id,
                  self.env.user.company_ids.ids, partner.company_id.id or 0, partner.company_id.id or 0])
            return bool(self.env.cr.fetchone())

        if not authorized():
            raise AccessError('Artwork is unavailable.')
        proof = self.sudo().browse(int(proof_id))
        proof = proof.with_context(allowed_company_ids=[proof.company_id.id])
        if lock:
            proof._lock()
            # Recheck after the shared proof lock. REPEATABLE READ collisions
            # propagate to Odoo's transaction retry; no stale success is returned.
            if not authorized():
                raise AccessError('Artwork is unavailable.')
        return proof

    def _visible_version(self, version_id):
        self.ensure_one()
        version = self.env['gt.artwork.version'].sudo().search([
            ('id', '=', int(version_id)), ('proof_id', '=', self.id),
            ('company_id', '=', self.company_id.id), ('submitted_at', '!=', False),
            ('approval_cycle', '>', 0),
            ('state', 'in', ['submitted', 'changes_requested', 'approved', 'superseded'])], limit=1)
        if not version:
            raise AccessError('Artwork is unavailable.')
        return version

    def action_submit(self):
        self.ensure_one()
        if not self._is_manager():
            raise AccessError('Only Artwork Managers may send artwork for review.')
        with self.env.cr.savepoint():
            self._lock()
            self.check_access('write')
            if self.state != 'draft' or self.current_version_id.state != 'draft':
                raise UserError('A current draft version is required.')
            if not self.reviewer_partner_ids:
                raise ValidationError('At least one authorized reviewer is required.')
            if not self.partner_id.active:
                raise ValidationError('An active customer is required.')
            self._check_reviewers()
            if not self.review_deadline or self.review_deadline < self.company_id._artwork_today():
                raise ValidationError('A review deadline today or later is required.')
            self._check_company()
            self._check_relations()
            self.current_version_id._verify_integrity()
            cycle = self.approval_cycle + int(bool(self.review_requested_at) or not self.approval_cycle)
            now = fields.Datetime.now()
            super(ArtworkVersion, self.current_version_id).write({
                'state': 'submitted', 'submitted_by': self.env.uid, 'submitted_at': now, 'approval_cycle': cycle})
            super(ArtworkProof, self).write({'state': 'in_review', 'submitted_once': True,
                'approval_cycle': cycle, 'review_requested_at': now, 'review_requested_by': self.env.uid,
                'approved_version_id': False})
            self.env['gt.artwork.event']._record_event(self, 'review_requested',
                'Customer review requested; authorized contacts: ' + ', '.join(self.reviewer_partner_ids.mapped('name')),
                self.current_version_id, 'draft', 'in_review')
            self._queue_invitations()
            self.env['gt.artwork.event']._record_event(self, 'version_submitted', 'Artwork frozen for customer review.',
                                                      self.current_version_id, 'draft', 'in_review')
        return True

    def _queue_invitations(self, resend=False):
        self.ensure_one()
        self._check_reviewers()
        now = fields.Datetime.now()
        if resend and self.last_invitation_at and now - self.last_invitation_at < timedelta(minutes=5):
            return False
        service = self.env['gt.artwork.notification']
        mails = self.env['mail.mail'].sudo().browse()
        notifications = service.sudo().browse()
        occurrence = len(service.sudo().search([('proof_id', '=', self.id), ('company_id', '=', self.company_id.id),
            ('approval_cycle', '=', self.approval_cycle), ('notification_type', '=', 'review_invitation')])) if resend else 0
        for user in service._review_users(self):
            notification = service._schedule(self, 'review_invitation', user, occurrence=occurrence)
            notifications |= notification
            mails |= notification.mail_id
        super(ArtworkProof, self.sudo()).write({'invitation_mail_ids': [(4, m.id) for m in mails], 'last_invitation_at': now})
        queued = len(notifications.filtered(lambda n: n.state == 'queued'))
        event_type = ('invitation_resent' if resend else 'invitation_queued') if queued else 'notification_failed'
        self.env['gt.artwork.event']._record_event(self, event_type,
            f'Review invitation processing: {queued} queued; {len(notifications) - queued} not queued. Delivery is not confirmed.',
            self.current_version_id)
        return True

    def action_resend_invitation(self):
        self.ensure_one()
        if not self._is_manager():
            raise AccessError('Only Artwork Managers may resend invitations.')
        with self.env.cr.savepoint():
            self._lock()
            self.check_access('write')
            if self.state != 'in_review' or not self.approval_cycle or not self.current_version_id.approval_cycle:
                raise UserError('Submit a customer review version before sending invitations.')
            self._queue_invitations(resend=True)
        return True

    @api.model
    def _customer_response(self, proof_id, version_id, cycle, operation, text='', confirmed=False):
        with self.env.cr.savepoint():
            proof = self._portal_proof(proof_id, lock=True)
            version = proof._visible_version(version_id)
            if operation not in ('general', 'approved', 'changes_requested'):
                raise ValidationError('Unsupported response.')
            if operation == 'approved' and confirmed is not True:
                raise ValidationError('Explicit approval confirmation is required.')
            note = text_value(text, required=operation != 'approved')
            existing = proof.approval_ids.filtered(lambda a: a.approval_cycle == int(cycle))
            if existing:
                if (proof.approval_cycle == int(cycle) and proof.current_version_id == version
                        and proof.state == operation and operation == existing.decision and existing.version_id == version
                        and existing.approver_user_id.id == self.env.uid
                        and (existing.customer_note or '') == note):
                    return existing  # exact retry: no duplicate side effects
                raise UserError('This review cycle already has a customer decision.')
            if (proof.state != 'in_review' or proof.current_version_id != version or version.state != 'submitted'
                    or proof.approval_cycle != int(cycle) or version.approval_cycle != int(cycle)):
                raise UserError('This review is no longer current. Reload the artwork page.')
            now = fields.Datetime.now()
            actor = self.env.user
            if operation == 'general':
                result = self.env['gt.artwork.comment']._record_comment(proof, version, note, 'general')
                event = 'customer_comment_added'
            else:
                version._verify_integrity()
                values = {'proof_id': proof.id, 'version_id': version.id, 'company_id': proof.company_id.id,
                    'approval_cycle': int(cycle), 'decision': operation, 'approver_partner_id': actor.partner_id.id,
                    'approver_user_id': actor.id, 'approver_name_snapshot': actor.partner_id.name,
                    'approver_email_snapshot': actor.partner_id.email or '',
                    'customer_name_snapshot': proof.partner_id.commercial_partner_id.name,
                    'proof_reference_snapshot': proof.name, 'product_name_snapshot': proof.product_id.display_name or proof.artwork_title,
                    'artwork_title_snapshot': proof.artwork_title, 'sale_order_reference_snapshot': proof.sale_order_id.name,
                    'artwork_version_snapshot': version.name, 'file_name_snapshot': version.file_name,
                    'file_mimetype_snapshot': version.file_mimetype, 'file_size_snapshot': version.file_size,
                    'file_checksum_snapshot': version.file_checksum, 'decision_datetime': now,
                    'deadline_snapshot': proof.review_deadline,
                    'local_decision_date': proof.company_id._artwork_today(now),
                    'approval_statement_snapshot': STATEMENT if operation == 'approved' else 'Customer requested corrections.',
                    'customer_note': note, 'correction_reason': note if operation == 'changes_requested' else False}
                result = self.env['gt.artwork.approval']._record_decision(values)
                super(ArtworkVersion, version).write({'state': operation})
                updated = {'state': operation}
                if operation == 'approved':
                    updated.update(approved_version_id=version.id, last_approved_version_id=version.id)
                else:
                    self.env['gt.artwork.comment']._record_comment(proof, version, note, 'correction')
                super(ArtworkProof, proof).write(updated)
                event = 'artwork_approved' if operation == 'approved' else 'changes_requested'
            super(ArtworkProof, proof).write({'last_customer_response_at': now})
            explanation = (note if operation == 'changes_requested' else
                f'Customer approval received from {actor.partner_id.name} at {now} UTC. Sales order: {proof.sale_order_id.name or "None"}. Production release still requires authorization.'
                if operation == 'approved' else 'Authenticated customer comment recorded.')
            audit = self.env['gt.artwork.event']._record_event(proof, event, explanation,
                version, 'in_review', proof.state)
            if operation != 'general':
                from .event import ArtworkEvent
                super(ArtworkEvent, audit).write({'decision_id': result.id})
            return result

    def action_request_revision(self):
        self.ensure_one()
        if not self._is_manager():
            raise AccessError('Only Artwork Managers may reopen approved artwork.')
        return {'type': 'ir.actions.act_window', 'name': 'Request New Revision',
                'res_model': 'gt.artwork.revision.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_proof_id': self.id}}

    def _request_revision(self, reason, file_name, file_data, revision_notes):
        self.ensure_one()
        if not self._is_manager():
            raise AccessError('Only Artwork Managers may reopen approved artwork.')
        reason = text_value(reason)
        text_value(revision_notes)
        with self.env.cr.savepoint():
            self._lock()
            self.check_access('write')
            if self.state != 'approved':
                raise UserError('Only approved, unreleased artwork can be reopened.')
            super(ArtworkProof, self).write({'state': 'draft', 'approved_version_id': False,
                'approval_cycle': self.approval_cycle + 1, 'review_requested_at': False})
            version = self.env['gt.artwork.version'].create({'proof_id': self.id, 'file_name': file_name,
                'file_data': file_data, 'revision_notes': revision_notes})
            self.env['gt.artwork.event']._record_event(self, 'revision_requested', reason, version, 'approved', 'draft')
            self.env['gt.artwork.event']._record_event(self, 'approval_cycle_opened',
                'Historical approval retained; effective approval cleared. Fresh customer approval required.', version)
        return True

    def action_review_records(self, model):
        self.ensure_one()
        self.check_access('read')
        if model not in ('gt.artwork.version', 'gt.artwork.comment', 'gt.artwork.approval'):
            raise AccessError('Unsupported artwork records.')
        return {'type': 'ir.actions.act_window', 'name': 'Artwork History', 'res_model': model,
                'view_mode': 'list,form', 'domain': [('proof_id', '=', self.id)], 'context': {'create': False}}

    def action_versions(self):
        return self.action_review_records('gt.artwork.version')

    def action_comments(self):
        return self.action_review_records('gt.artwork.comment')

    def action_approvals(self):
        return self.action_review_records('gt.artwork.approval')
