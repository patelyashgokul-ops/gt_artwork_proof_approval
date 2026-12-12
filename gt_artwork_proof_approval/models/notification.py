"""Durable communication evidence. Private methods are never RPC entry points."""
import hashlib
import logging
from datetime import timedelta
from markupsafe import Markup
from odoo.tools.mail import email_normalize

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)
CUSTOMER = ('review_invitation', 'review_reminder', 'overdue_reminder')
TYPES = CUSTOMER + ('manager_escalation', 'correction_requested', 'artwork_approved',
    'production_released', 'revision_requested', 'production_hold', 'hold_resolved', 'file_integrity_failure')


class Notification(models.Model):
    _name = 'gt.artwork.notification'
    _description = 'Artwork Notification Evidence'
    _order = 'scheduled_at desc, id desc'
    _check_company_auto = True

    name = fields.Char(required=True)
    proof_id = fields.Many2one('gt.artwork.proof', required=True, ondelete='restrict', check_company=True, index=True)
    version_id = fields.Many2one('gt.artwork.version', ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    approval_cycle = fields.Integer(required=True)
    release_id = fields.Many2one('gt.artwork.release', ondelete='restrict', check_company=True)
    production_id = fields.Many2one('mrp.production', ondelete='restrict', check_company=True)
    event_id = fields.Many2one('gt.artwork.event', ondelete='restrict', check_company=True)
    notification_type = fields.Selection([(x, x.replace('_', ' ').title()) for x in TYPES], required=True)
    recipient_partner_id = fields.Many2one('res.partner', ondelete='restrict')
    recipient_user_id = fields.Many2one('res.users', ondelete='restrict')
    recipient_email_snapshot = fields.Char()
    scheduled_at = fields.Datetime(required=True)
    queued_at = fields.Datetime()
    sent_at = fields.Datetime(help='Accepted by configured mail transport; not proof of delivery or reading.')
    failed_at = fields.Datetime()
    state = fields.Selection([(x, x.title()) for x in ('pending', 'queued', 'sent', 'failed', 'skipped', 'cancelled')], required=True, default='pending', index=True)
    attempt_count = fields.Integer(default=0)
    next_retry_at = fields.Datetime()
    failure_reason = fields.Text()
    mail_id = fields.Many2one('mail.mail', ondelete='set null')
    activity_id = fields.Many2one('mail.activity', ondelete='set null')
    activity_failure_reason = fields.Char()
    deduplication_key = fields.Char(required=True, index=True)
    message_snapshot = fields.Text()
    occurrence = fields.Integer(default=0)
    attempt_ids = fields.One2many('gt.artwork.notification.attempt', 'notification_id', readonly=True)

    _key_unique = models.Constraint('UNIQUE(deduplication_key)', 'This artwork notification already exists.')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError('Notifications require a controlled artwork operation.')

    def write(self, vals):
        # Foreign-key set-null on mail/activity cleanup is performed by PostgreSQL.
        raise AccessError('Notification evidence cannot be edited manually.')

    def unlink(self):
        raise AccessError('Notification history cannot be deleted.')

    def copy(self, default=None):
        raise AccessError('Notification evidence cannot be copied.')

    def _update(self, values):
        return super(Notification, self.sudo()).write(values)

    def _relevant(self):
        self.ensure_one()
        p, user = self.proof_id.sudo(), self.recipient_user_id.sudo()
        if (not user.active or not user.partner_id.active or p.company_id not in user.company_ids
                or (user.partner_id.company_id and user.partner_id.company_id != p.company_id)):
            return False
        if self.notification_type in CUSTOMER:
            company = p.company_id.sudo()
            if self.notification_type == 'review_reminder' and not company.gt_artwork_reminder_enabled:
                return False
            if self.notification_type == 'overdue_reminder' and not company.gt_artwork_overdue_reminder_enabled:
                return False
            return (p.active and p.state == 'in_review' and p.current_version_id == self.version_id
                and self.version_id.state == 'submitted' and p.approval_cycle == self.approval_cycle
                and self.version_id.approval_cycle == self.approval_cycle
                and user.share and user.has_group('base.group_portal')
                and user.partner_id in p.reviewer_partner_ids
                and user.partner_id.commercial_partner_id == p.partner_id.commercial_partner_id
                and not p.approval_ids.filtered(lambda a: a.approval_cycle == self.approval_cycle))
        if user.share:
            return False
        try:
            if self.production_id:
                self.production_id.with_user(user).with_context(allowed_company_ids=[p.company_id.id]).check_access('read')
                if not user.has_group('gt_artwork_proof_approval.group_production'):
                    p.with_user(user).with_context(allowed_company_ids=[p.company_id.id]).check_access('read')
            else:
                p.with_user(user).with_context(allowed_company_ids=[p.company_id.id]).check_access('read')
        except AccessError:
            return False
        if self.notification_type == 'manager_escalation':
            return p.state == 'in_review' and p.approval_cycle == self.approval_cycle
        if self.notification_type == 'correction_requested':
            return p.state == 'changes_requested' and p.approval_cycle == self.approval_cycle
        if self.notification_type == 'artwork_approved':
            return p.state in ('approved', 'released') and p.approval_cycle == self.approval_cycle
        if self.notification_type == 'production_released':
            return bool(self.release_id.effective)
        return True  # Historical revision/hold/integrity warnings remain meaningful.

    def _queue(self):
        self.ensure_one()
        if self.state not in ('pending', 'failed', 'skipped'):
            return
        self._lock_recipients()
        if not self._relevant():
            self._update({'state': 'cancelled', 'failure_reason': 'Recipient authorization or workflow is obsolete.'})
            return
        partner = self.recipient_partner_id.sudo()
        now = fields.Datetime.now()
        email = email_normalize(partner.email) if partner.email else False
        self._update({'attempt_count': self.attempt_count + 1, 'recipient_email_snapshot': email or partner.email,
                      'mail_id': False})
        if not email:
            self._update({'state': 'skipped', 'failure_reason': 'Recipient email is missing or invalid.'})
            self._record_attempt()
            return
        template = self.env.ref('gt_artwork_proof_approval.mail_' + self.notification_type, raise_if_not_found=False)
        try:
            with self.env.cr.savepoint():
                if not template:
                    raise UserError('Artwork notification template is missing.')
                sender = self._sender_email()
                if not sender:
                    raise UserError('Configure an operational company sender or the Odoo default sender.')
                # Never force-send or attach artwork. This transaction only queues mail.
                mail_id = template.sudo().with_context(lang=partner.lang or 'en_US').send_mail(self.id,
                    force_send=False, email_values={'email_to': email, 'email_from': sender, 'email_cc': False, 'recipient_ids': [(5,)],
                        'auto_delete': False, 'attachment_ids': [(5,)]})
                self._update({'mail_id': mail_id, 'state': 'queued', 'queued_at': now,
                    'failure_reason': False, 'next_retry_at': False})
        except Exception as exc:
            # Database concurrency errors must reach Odoo's transaction retry layer.
            import psycopg2
            if isinstance(exc, psycopg2.Error):
                raise
            _logger.warning('Artwork notification queue failure id=%s category=%s', self.id, type(exc).__name__)
            self._update({'state': 'failed', 'failed_at': now,
                'failure_reason': 'Email queue configuration or rendering failure. Contact an administrator.',
                'next_retry_at': now + timedelta(minutes=15 * max(1, self.attempt_count))})
            self.env['gt.artwork.event']._record_event(self.proof_id, 'notification_failed',
                f'Notification #{self.id}: queue configuration or rendering failure.', self.version_id)
        self._record_attempt()

    def _lock_recipients(self):
        # Proof locks precede recipient metadata locks. FOR SHARE also rejects
        # stale account/email snapshots at PostgreSQL REPEATABLE READ.
        users = self.sudo().recipient_user_id.sorted('id')
        partners = users.partner_id.sorted('id')
        for table, records in [('res_users', users), ('res_partner', partners)]:
            if records:
                self.env.cr.execute(f'SELECT id FROM {table} WHERE id = ANY(%s) ORDER BY id FOR SHARE', [records.ids])
                records.invalidate_recordset()

    def _record_attempt(self):
        self.ensure_one()
        self.env['gt.artwork.notification.attempt']._append({
            'notification_id': self.id, 'company_id': self.company_id.id, 'attempt_number': self.attempt_count,
            'attempted_at': fields.Datetime.now(), 'mail_id': self.mail_id.id, 'state': self.state,
            'failure_reason': self.failure_reason, 'recipient_email_snapshot': self.recipient_email_snapshot})

    @api.model
    def _schedule(self, proof, kind, user, version=None, event=None, occurrence=0, activity=False, production=None):
        proof.ensure_one()
        # Caller owns the proof lock. Integrity reporting uses a separate advisory lock.
        version = version or proof.current_version_id
        production = production or (event.production_id if event else self.env['mrp.production'])
        recipient_key = user.partner_id.id if kind in CUSTOMER else user.id
        identity = (proof.id, proof.approval_cycle, version.id, kind, recipient_key, occurrence, production.id,
                    event.id if event else 0, proof.release_id.id)
        key = hashlib.sha256(repr(identity).encode()).hexdigest()
        existing = self.sudo().search([('company_id', '=', proof.company_id.id), ('deduplication_key', '=', key)], limit=1)
        if existing:
            return existing
        record = super(Notification, self.with_context({}).sudo()).create({
            'name': f'{proof.name}: {kind.replace("_", " ")}', 'proof_id': proof.id,
            'company_id': proof.company_id.id, 'version_id': version.id,
            'approval_cycle': proof.approval_cycle, 'notification_type': kind,
            'recipient_user_id': user.id, 'recipient_partner_id': user.partner_id.id,
            'recipient_email_snapshot': user.partner_id.email, 'scheduled_at': fields.Datetime.now(),
            'deduplication_key': key, 'release_id': proof.release_id.id,
            'production_id': production.id, 'event_id': event.id if event else False,
            'message_snapshot': event.description if event else (
                f'Approval follow-up required. Days overdue: {max(0, (proof.company_id._artwork_today() - proof.review_deadline).days)}.'
                if proof.review_deadline else 'Please review the artwork approval deadline.'),
            'occurrence': occurrence})
        if activity and record._relevant():
            try:
                with self.env.cr.savepoint():
                    item = proof.sudo().with_context(mail_activity_quick_update=True).activity_schedule(
                        'mail.mail_activity_data_todo', user_id=user.id,
                        summary={'artwork_approved': 'Artwork approved',
                                 'correction_requested': 'Artwork corrections requested'}.get(kind, record.name),
                        note=Markup('<p>{} / {} / {}</p><p>Deadline: {}</p><p>{}</p><a href="{}">Open artwork</a>').format(
                            proof.name, proof.partner_id.name, version.name, proof.review_deadline,
                            record.message_snapshot, record._review_url()))
                    record._update({'activity_id': item.id})
            except Exception as exc:
                import psycopg2
                if isinstance(exc, psycopg2.Error):
                    raise
                record._update({'activity_failure_reason': 'Internal follow-up activity could not be created. Manager investigation required.'})
                _logger.warning('Artwork follow-up activity could not be created notification=%s', record.id)
        record._queue()
        self.env['gt.artwork.event']._record_event(proof, 'notification_scheduled',
            f'Notification #{record.id} scheduled: {kind}. Transport delivery is not confirmed.', version)
        return record

    @api.model
    def _review_users(self, proof):
        users = self.env['res.users'].sudo().search([('active', '=', True), ('share', '=', True),
            ('partner_id', 'in', proof.reviewer_partner_ids.ids), ('company_ids', 'in', proof.company_id.id),
            ('group_ids', 'in', self.env.ref('base.group_portal').id)], order='id')
        result = users.browse()
        for user in users:
            if user.partner_id not in result.partner_id:
                result |= user
        return result

    @api.model
    def _manager(self, proof):
        user = proof.company_id.sudo().gt_artwork_manager_id
        if not user:
            user = proof.responsible_id
        if not user.active or proof.company_id not in user.company_ids or not user.has_group('gt_artwork_proof_approval.group_manager'):
            user = self.env['res.users'].sudo().search([('active', '=', True), ('share', '=', False),
                ('company_ids', 'in', proof.company_id.id),
                ('group_ids', 'in', self.env.ref('gt_artwork_proof_approval.group_manager').id)], order='id', limit=1)
        return user

    @api.model
    def _close_activities(self, proof, kinds):
        records = self.sudo().search([('company_id', '=', proof.company_id.id), ('proof_id', '=', proof.id),
            ('notification_type', 'in', kinds), ('activity_id', '!=', False)])
        records.activity_id.filtered('active').action_feedback(feedback='Artwork workflow follow-up completed.')

    @api.model
    def _cancel_obsolete(self, proof):
        for record in self.sudo().search([('company_id', '=', proof.company_id.id), ('proof_id', '=', proof.id),
                                         ('state', 'in', ['pending', 'queued', 'failed', 'skipped'])]):
            if record.mail_id.state == 'sent':
                record._sync_transport()
                continue
            if not record._relevant():
                if record.mail_id.state == 'outgoing':
                    record.mail_id.sudo().write({'state': 'cancel'})
                record._update({'state': 'cancelled', 'failure_reason': 'Workflow or recipient authorization is obsolete.'})

    @api.model
    def _on_event(self, event):
        p = event.proof_id
        mapping = {'changes_requested': 'correction_requested', 'artwork_approved': 'artwork_approved',
            'release_created': 'production_released', 'revision_requested': 'revision_requested',
            'release_revoked': 'revision_requested', 'manufacturing_artwork_rebound': 'revision_requested',
            'production_hold_created': 'production_hold', 'production_hold_resolved': 'hold_resolved'}
        if event.event_type in ('artwork_approved', 'changes_requested', 'proof_cancelled', 'revision_requested'):
            self._close_activities(p, ['manager_escalation'])
        if event.event_type in ('proof_cancelled', 'revision_requested'):
            self._close_activities(p, ['artwork_approved', 'correction_requested'])
        if event.event_type == 'version_submitted':
            self._close_activities(p, ['correction_requested'])
        if event.event_type == 'version_uploaded' and p.state != 'in_review':
            self._close_activities(p, ['manager_escalation'])
        if event.event_type == 'release_created':
            self._close_activities(p, ['artwork_approved'])
        if event.event_type in ('artwork_approved', 'changes_requested', 'proof_cancelled', 'revision_requested',
                                'reviewer_removed', 'version_uploaded', 'version_submitted'):
            self._cancel_obsolete(p)
        kind = mapping.get(event.event_type)
        if not kind:
            return
        policy = {'correction_requested': 'correction', 'artwork_approved': 'approval',
            'production_released': 'release', 'revision_requested': 'revision',
            'production_hold': 'revision', 'hold_resolved': 'revision'}[kind]
        if not p.company_id.sudo()['gt_artwork_notify_on_' + policy]:
            return
        users = self._manager(p)
        if kind == 'correction_requested':
            users = p.designer_id | p.responsible_id
        elif kind == 'revision_requested':
            users |= p.designer_id | p.responsible_id
        for user in users:
            self._schedule(p, kind, user, version=event.version_id, event=event,
                           activity=(kind == 'artwork_approved' or
                               (kind == 'correction_requested' and user == (p.designer_id or p.responsible_id))))
        if kind in ('production_released', 'revision_requested', 'production_hold', 'hold_resolved'):
            jobs = event.production_id or self.env['mrp.production'].sudo().search([
                ('company_id', '=', p.company_id.id), ('gt_artwork_proof_id', '=', p.id)])
            for job in jobs:
                user = job.user_id
                if user and user not in users:
                    self._schedule(p, kind, user, version=event.version_id, event=event, production=job)

    @api.model
    def _cron_process(self, limit=100):
        # Each company receives its own context. Bound work; rotate via write_date.
        for company in self.env['res.company'].sudo().search([]):
            service = self.sudo().with_context(allowed_company_ids=[company.id]).with_company(company)
            proofs = service.env['gt.artwork.proof'].search([
                ('company_id', '=', company.id), ('state', '=', 'in_review')], order='write_date, id', limit=limit)
            for proof in proofs:
                service._process_proof(proof)
            obsolete = service.search([('company_id', '=', company.id), ('state', 'in', ['pending', 'queued'])], limit=limit)
            for record in obsolete:
                record.proof_id._lock()
                service._cancel_obsolete(record.proof_id)
                record._sync_transport()

    @api.model
    def _process_proof(self, proof):
        proof._lock()
        company = proof.company_id.sudo()
        if (not proof.active or proof.state != 'in_review' or proof.current_version_id.state != 'submitted'
                or proof.current_version_id.approval_cycle != proof.approval_cycle or not proof.review_deadline
                or proof.approval_ids.filtered(lambda a: a.approval_cycle == proof.approval_cycle)):
            return
        today = company._artwork_today()
        days = (today - proof.review_deadline).days
        users = self._review_users(proof)
        for user in users:
            if company.gt_artwork_reminder_enabled and -company.gt_artwork_reminder_before_days <= days <= 0:
                self._schedule(proof, 'review_reminder', user)
            elif company.gt_artwork_overdue_reminder_enabled and days > 0:
                previous = self.sudo().search([('company_id', '=', company.id), ('proof_id', '=', proof.id),
                    ('approval_cycle', '=', proof.approval_cycle), ('version_id', '=', proof.current_version_id.id),
                    ('recipient_user_id', '=', user.id), ('notification_type', '=', 'overdue_reminder')], order='scheduled_at desc, id desc')
                if len(previous) >= company.gt_artwork_max_overdue_reminders:
                    continue
                if previous and (today - company._artwork_today(previous[0].scheduled_at)).days < company.gt_artwork_overdue_interval_days:
                    continue
                self._schedule(proof, 'overdue_reminder', user, occurrence=len(previous) + 1)
        if users and company.gt_artwork_manager_escalation_enabled and days >= company.gt_artwork_escalation_after_days and days > 0:
            manager = self._manager(proof)
            if manager:
                self._schedule(proof, 'manager_escalation', manager, activity=True)
        from .artwork import ArtworkProof
        super(ArtworkProof, proof).write({'write_date': fields.Datetime.now()})

    def _sync_transport(self):
        for record in self.sudo():
            mail = record.mail_id
            if not mail or (record.state != 'queued' and not (record.state == 'failed' and mail.state == 'sent')):
                continue
            values = {}
            if mail.state == 'sent':
                values = {'state': 'sent', 'sent_at': fields.Datetime.now(), 'failure_reason': False}
            elif mail.state == 'exception':
                values = {'state': 'failed', 'failed_at': fields.Datetime.now(),
                    'failure_reason': 'Mail transport reported a failure. Review the protected Odoo mail queue.',
                    'next_retry_at': fields.Datetime.now() + timedelta(minutes=15 * max(1, record.attempt_count))}
            elif mail.state == 'cancel':
                values = {'state': 'cancelled', 'failure_reason': 'Mail queue entry cancelled.'}
            if values:
                record._update(values)
                attempt = record.attempt_ids.filtered(lambda a: a.attempt_number == record.attempt_count)
                if attempt:
                    from .release import ImmutableEvidence
                    super(ImmutableEvidence, attempt.sudo()).write({'state': values['state'],
                        'failure_reason': values.get('failure_reason'), 'processed_at': fields.Datetime.now()})
                if values['state'] == 'failed':
                    self.env['gt.artwork.event']._record_event(record.proof_id, 'notification_failed',
                        f'Notification #{record.id}: mail transport failure.', record.version_id)

    def action_retry(self):
        if not self.env.user.has_group('gt_artwork_proof_approval.group_manager'):
            raise AccessError('Only Artwork Managers may retry notifications.')
        self.check_access('read')
        for record in self:
            record.proof_id._lock()
            record.invalidate_recordset()
            if record.state not in ('failed', 'skipped') or not record._relevant():
                raise UserError('This notification is not eligible for retry.')
            if record.attempt_count >= 4:
                raise UserError('Three retries exhausted. Administrator review is required.')
            if record.next_retry_at and record.next_retry_at > fields.Datetime.now():
                raise UserError('Wait until the next retry time.')
            # Artwork managers cannot read the outgoing queue. Only inspect
            # the mail linked to this authorized, eligible retry.
            previous_mail = record.mail_id.sudo()
            if previous_mail:
                if previous_mail.state == 'sent':
                    raise UserError('Already sent to mail transport.')
                previous_mail.write({'state': 'cancel'})
            record._queue()
        return True

    def _review_url(self):
        self.ensure_one()
        base = self.env['ir.config_parameter'].sudo().get_str('web.base.url', '').rstrip('/')
        if self.notification_type in CUSTOMER:
            return base + f'/my/artwork/{self.proof_id.id}'
        if self.production_id:
            return base + f'/odoo/mrp.production/{self.production_id.id}'
        return base + f'/odoo/gt.artwork.proof/{self.proof_id.id}'

    def _sender_email(self):
        self.ensure_one()
        company = self.company_id.sudo()
        return (company.partner_id.email_formatted or company.alias_domain_id.default_from_email
                or self.env['ir.mail_server'].sudo()._get_default_from_address())


class Attempt(models.Model):
    _name = 'gt.artwork.notification.attempt'
    _description = 'Artwork Notification Attempt Evidence'
    _inherit = 'gt.artwork.immutable'
    _order = 'attempt_number'
    _check_company_auto = True

    notification_id = fields.Many2one('gt.artwork.notification', required=True, ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, index=True)
    attempt_number = fields.Integer(required=True)
    attempted_at = fields.Datetime(required=True)
    processed_at = fields.Datetime()
    mail_id = fields.Many2one('mail.mail', ondelete='set null')
    recipient_email_snapshot = fields.Char()
    state = fields.Selection([(x, x.title()) for x in ('queued', 'sent', 'failed', 'skipped', 'cancelled')], required=True)
    failure_reason = fields.Text()
    _attempt_unique = models.Constraint('UNIQUE(notification_id, attempt_number)', 'Attempt already recorded.')


class Mail(models.Model):
    _inherit = 'mail.mail'

    def _send(self, *args, **kwargs):
        records = self.env['gt.artwork.notification'].sudo().search([('mail_id', 'in', self.ids)])
        if not records:
            return super()._send(*args, **kwargs)
        auto_commit = kwargs.get('auto_commit', args[0] if args else False)
        if auto_commit and len(self) > 1:
            # Core may commit after each message, releasing batch locks. Each
            # subsequent tracked message must reacquire and revalidate its lock.
            for mail in self:
                mail._send(*args, **kwargs)
            return True
        for proof in records.proof_id.sorted('id'):
            proof.with_context(allowed_company_ids=[proof.company_id.id])._lock()
            self.env['gt.artwork.notification']._cancel_obsolete(proof)
        records._lock_recipients()
        for record in records:
            mail = record.mail_id
            if mail.state != 'outgoing':
                continue
            unchanged = (email_normalize(mail.email_to or '') == record.recipient_email_snapshot
                and email_normalize(record.recipient_partner_id.email or '') == record.recipient_email_snapshot
                and not mail.email_cc and not mail.recipient_ids and not mail.attachment_ids)
            if record.state != 'queued' or not record._relevant() or not unchanged:
                mail.sudo().write({'state': 'cancel'})
                if record.state != 'sent':
                    record._update({'state': 'cancelled', 'failure_reason': 'Queued message is obsolete or differs from the authorized recipient and attachment policy.'})
        eligible = self.filtered(lambda mail: mail.state == 'outgoing')
        # Odoo temporarily marks in-flight messages as exception. Synchronize at
        # the postprocessing boundary, before its optional per-message commit.
        return super(Mail, eligible.with_context(artwork_transport_processing=True))._send(*args, **kwargs)

    def _postprocess_sent_message(self, success_pids, success_emails, failure_reason=False, failure_type=None):
        self.env['gt.artwork.notification'].sudo().search([('mail_id', 'in', self.ids)])._sync_transport()
        return super()._postprocess_sent_message(success_pids, success_emails,
            failure_reason=failure_reason, failure_type=failure_type)

    def write(self, vals):
        result = super().write(vals)
        if 'state' in vals and not self.env.context.get('artwork_transport_processing'):
            self.env['gt.artwork.notification'].sudo().search([('mail_id', 'in', self.ids)])._sync_transport()
        return result

    def unlink(self):
        records = self.env['gt.artwork.notification'].sudo().search([('mail_id', 'in', self.ids)])
        records._sync_transport()
        for record in records.filtered(lambda n: n.state == 'queued'):
            record._update({'state': 'failed', 'failed_at': fields.Datetime.now(),
                'failure_reason': 'Mail queue entry removed before confirmed transport processing.'})
        return super().unlink()
