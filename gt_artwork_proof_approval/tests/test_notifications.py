"""Phase 4: real ORM, frozen dates and synthetic addresses; never send SMTP mail."""
from datetime import datetime, timedelta
from unittest.mock import patch
import io

from freezegun import freeze_time
from lxml import etree
from pypdf import PdfReader
from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase
from odoo.addons.mail.tests.common import MockEmail
from odoo.tools import BinaryBytes

from .test_review import ReviewFixtures
from .common import MODULE


@tagged('post_install', '-at_install')
class TestNotifications(ReviewFixtures, TransactionCase, MockEmail):
    def policy(self, **vals):
        self.company_a.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).sudo().write(
            {'gt_artwork_' + k: v for k, v in vals.items()})

    def records(self, proof, kind=None):
        domain = [('proof_id', '=', proof.id)]
        if kind:
            domain.append(('notification_type', '=', kind))
        return self.env['gt.artwork.notification'].sudo().search(domain)

    def clock_proof(self):
        proof = self.proof(review_deadline='2027-01-20')
        version = self.upload(proof)
        with freeze_time('2027-01-15 12:00:00'):
            proof.action_submit()
        return proof, version

    def cron(self, when):
        with freeze_time(when):
            self.env['gt.artwork.notification']._cron_process()

    def test_t01_company_configuration(self):
        self.assertEqual(self.company_a.sudo().gt_artwork_reminder_before_days, 2)
        self.assertEqual(self.company_a.sudo().gt_artwork_overdue_interval_days, 3)
        self.assertEqual(self.company_a.sudo().gt_artwork_max_overdue_reminders, 3)
        self.assertEqual(self.company_a.sudo().gt_artwork_default_approval_days, 5)
        self.policy(reminder_before_days=4)
        self.assertEqual(self.company_b.sudo().gt_artwork_reminder_before_days, 2)

    def test_t02_invalid_intervals_and_policy_security(self):
        for key in ('reminder_before_days', 'overdue_interval_days', 'default_approval_days', 'max_overdue_reminders'):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.policy(**{key: -1})
        with self.assertRaises(AccessError):
            self.company_a.with_user(self.users['user']).write({'gt_artwork_reminder_enabled': False})

    def test_t03_t04_disabled_company_policy(self):
        proof, _ = self.clock_proof()
        self.policy(reminder_enabled=False, overdue_reminder_enabled=False, manager_escalation_enabled=False)
        self.cron('2027-01-18')
        self.cron('2027-01-25')
        self.assertFalse(self.records(proof, 'review_reminder'))
        self.assertFalse(self.records(proof, 'overdue_reminder'))

    def test_t03_actual_company_specific_scheduler(self):
        self.company_b.with_user(self.users['manager_b']).with_context(allowed_company_ids=self.company_b.ids).sudo().write({
            'gt_artwork_reminder_enabled': False, 'gt_artwork_timezone': 'America/Los_Angeles'})
        a, _ = self.clock_proof()
        b = self.as_role('gt.artwork.proof', 'manager_b').create({
            'partner_id': self.customer_b.id, 'artwork_title': 'Company B reminder policy',
            'review_deadline': '2027-01-20', 'reviewer_partner_ids': [(6, 0, self.other_portal.partner_id.ids)]})
        self.as_role('gt.artwork.version', 'manager_b').create({
            'proof_id': b.id, 'file_name': 'company-b.pdf',
            'file_data': BinaryBytes(self.files['pdf'])})
        with freeze_time('2027-01-15'):
            b.action_submit()
        self.cron('2027-01-18 12:00:00')
        self.assertEqual(len(self.records(a, 'review_reminder')), 1)
        self.assertFalse(self.records(b, 'review_reminder'))
        invitation = self.records(b, 'review_invitation')
        self.assertEqual(invitation.company_id, self.company_b)
        self.assertEqual(invitation.recipient_user_id, self.other_portal)

    def test_configuration_wizard_and_settings_metadata(self):
        policy = self.as_role('gt.artwork.notification.policy').create({
            'company_id': self.company_a.id, 'gt_artwork_reminder_before_days': 4})
        policy.action_save()
        self.assertEqual(self.company_a.sudo().gt_artwork_reminder_before_days, 4)
        self.assertEqual(self.company_b.sudo().gt_artwork_reminder_before_days, 2)
        self.assertEqual(self.env['res.config.settings']._fields['gt_artwork_reminder_before_days'].related,
                         'company_id.gt_artwork_reminder_before_days')

    def test_t05_company_local_dates(self):
        self.policy(timezone='Asia/Kolkata')
        self.assertEqual(str(self.company_a._artwork_today(datetime(2027, 1, 17, 20))), '2027-01-18')
        self.assertEqual(str(self.company_b._artwork_today(datetime(2027, 1, 17, 20))), '2027-01-17')
        proof, _ = self.clock_proof()
        self.cron('2027-01-17 20:00:00')
        self.assertEqual(len(self.records(proof, 'review_reminder')), 1)

    def test_t06_t07_before_deadline_dedup(self):
        proof, _ = self.clock_proof()
        self.cron('2027-01-17')
        self.assertFalse(self.records(proof, 'review_reminder'))
        self.cron('2027-01-18')
        self.cron('2027-01-18 12:00:00')
        self.assertEqual(len(self.records(proof, 'review_reminder')), 1)

    def test_t08_t09_t10_overdue_interval_maximum(self):
        proof, _ = self.clock_proof()
        self.cron('2027-01-21')
        self.cron('2027-01-23')
        self.assertEqual(len(self.records(proof, 'overdue_reminder')), 1)
        self.cron('2027-01-24')
        self.cron('2027-01-27')
        self.cron('2027-02-12')
        self.assertEqual(len(self.records(proof, 'overdue_reminder')), 3)

    def test_t11_missed_run_no_backfill(self):
        proof, _ = self.clock_proof()
        self.cron('2027-02-18')
        self.assertEqual(len(self.records(proof, 'overdue_reminder')), 1)
        self.assertFalse(self.records(proof, 'review_reminder'))
        other, _ = self.clock_proof()
        self.cron('2027-01-19')
        self.assertEqual(len(self.records(other, 'review_reminder')), 1)

    def test_t12_t15_decisions_cancel_unsent(self):
        for operation, note in [('approved', ''), ('changes_requested', 'Fix the label')]:
            proof, version = self.clock_proof()
            self.cron('2027-01-18')
            self.respond(proof, version, operation, text=note)
            self.cron('2027-01-23')
            self.assertFalse(self.records(proof, 'overdue_reminder'))
            self.assertEqual(self.records(proof, 'review_reminder').state, 'cancelled')
            self.assertEqual(self.records(proof, 'review_reminder').mail_id.state, 'cancel')

    def test_t14_cancelled_excluded(self):
        proof, _ = self.clock_proof()
        proof.action_cancel()
        self.cron('2027-01-19')
        self.assertFalse(self.records(proof, 'review_reminder'))

    def test_t16_superseded_excluded(self):
        proof, _ = self.clock_proof()
        self.cron('2027-01-22')
        escalation = self.records(proof, 'manager_escalation')
        self.assertTrue(escalation.activity_id.active)
        self.upload(proof, revision_notes='Replacement')
        self.assertFalse(escalation.activity_id.active)
        self.cron('2027-01-19')
        self.assertFalse(self.records(proof, 'review_reminder'))

    def test_t17_reviewer_revoked(self):
        proof, _ = self.clock_proof()
        proof.write({'reviewer_partner_ids': [(5,)]})
        self.cron('2027-01-19')
        self.assertFalse(self.records(proof, 'review_reminder'))
        self.assertEqual(self.records(proof, 'review_invitation').state, 'cancelled')

    def test_t18_multiple_reviewers(self):
        proof = self.proof(review_deadline='2027-01-20', reviewer_partner_ids=[(6, 0,
            [self.users['portal'].partner_id.id, self.sibling.partner_id.id])])
        self.upload(proof)
        with freeze_time('2027-01-15'):
            proof.action_submit()
        self.cron('2027-01-18')
        self.assertEqual(len(self.records(proof, 'review_reminder')), 2)

    def test_t19_missing_email_is_visible(self):
        proof, _ = self.clock_proof()
        self.users['portal'].partner_id.email = False
        self.cron('2027-01-18')
        notification = self.records(proof, 'review_reminder')
        self.assertEqual(notification.state, 'skipped')
        self.assertFalse(notification.mail_id)

    def test_t20_new_cycle(self):
        proof, version = self.clock_proof()
        self.cron('2027-01-18')
        self.respond(proof, version, 'changes_requested', text='Correct text')
        self.upload(proof, revision_notes='Corrected')
        with freeze_time('2027-01-18'):
            proof.action_submit()
        self.cron('2027-01-19')
        reminders = self.records(proof, 'review_reminder')
        self.assertEqual(len(reminders), 2)
        self.assertEqual(set(reminders.mapped('approval_cycle')), {1, 2})

    def test_t23_t24_t25_escalation_activity_lifecycle(self):
        proof, version = self.clock_proof()
        unrelated = proof.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=self.users['manager'].id,
                                                 summary='Unrelated customer task')
        self.cron('2027-01-22')
        self.cron('2027-01-23')
        records = self.records(proof, 'manager_escalation')
        self.assertEqual(len(records), 1)
        self.assertTrue(records.activity_id)
        self.respond(proof, version)
        self.assertFalse(records.activity_id.active)
        self.assertTrue(unrelated.exists())

    def test_t26_correction_activity_closed_on_replacement(self):
        proof, version = self.clock_proof()
        self.respond(proof, version, 'changes_requested', text='<script>bad()</script> Correct logo')
        n = self.records(proof, 'correction_requested').filtered(lambda record: record.recipient_user_id == self.users['designer'])
        self.assertEqual(n.recipient_user_id, self.users['designer'])
        self.assertTrue(n.activity_id)
        self.upload(proof, revision_notes='Correction')
        with freeze_time('2027-01-18'):
            proof.action_submit()
        self.assertFalse(n.activity_id.active)

    def test_t27_manager_approval_activity(self):
        proof, version = self.clock_proof()
        self.respond(proof, version)
        n = self.records(proof, 'artwork_approved')
        self.assertEqual(n.recipient_user_id, self.users['manager'])
        self.assertTrue(n.activity_id)
        self.assertIn('Production release is still required', n.mail_id.body_html)
        self.assertEqual(proof.state, 'approved')

    def test_t33_queue_content(self):
        proof, _ = self.clock_proof()
        n = self.records(proof, 'review_invitation')
        self.assertEqual(n.state, 'queued')
        self.assertTrue(n.queued_at)
        self.assertFalse(n.sent_at)
        self.assertEqual(n.attempt_count, 1)
        self.assertFalse(n.mail_id.attachment_ids)
        self.assertIn(f'/my/artwork/{proof.id}', n.mail_id.body_html)
        self.assertIn(str(proof.review_deadline), n.mail_id.body_html)
        self.assertNotIn('access_token', n.mail_id.body_html)

    def test_t34_t40_transport_status_retention(self):
        proof, _ = self.clock_proof()
        n = self.records(proof, 'review_invitation')
        n.mail_id.write({'state': 'sent'})
        self.assertEqual(n.state, 'sent')
        self.assertTrue(n.sent_at)
        n.mail_id.unlink()
        self.assertEqual(n.state, 'sent')
        self.assertFalse(n.mail_id)
        self.assertTrue(n.recipient_email_snapshot)

    def test_real_mail_processing_with_mock_transport(self):
        proof, _ = self.clock_proof()
        n = self.records(proof, 'review_invitation')
        with self.mock_mail_gateway():
            n.mail_id.send()
        self.assertEqual(n.mail_id.state, 'sent')
        self.assertEqual(n.state, 'sent')
        self.assertEqual(n.attempt_ids.state, 'sent')
        self.assertEqual(len(self._mails), 1)

    def test_real_transport_failure_then_retry(self):
        proof, _ = self.clock_proof()
        n = self.records(proof, 'review_invitation')
        with self.mock_mail_gateway(), self.mock_send_email_delivery_exception([n.recipient_email_snapshot]):
            n.mail_id.send()
        self.assertEqual(n.state, 'failed')
        self.assertEqual(n.mail_id.state, 'exception')
        self.assertEqual(n.attempt_ids.state, 'failed')

    def test_transport_revalidates_obsolete_manually_requeued_mail(self):
        proof, version = self.clock_proof()
        notification = self.records(proof, 'review_invitation')
        mail = notification.mail_id
        self.respond(proof, version)
        mail.sudo().write({'state': 'outgoing'})
        with self.mock_mail_gateway():
            mail.send()
        self.assertEqual(mail.state, 'cancel')
        self.assertFalse(self._mails)

    def test_transport_rejects_changed_recipient(self):
        proof, _ = self.clock_proof()
        notification = self.records(proof, 'review_invitation')
        notification.mail_id.write({'email_to': 'unrelated@example.test'})
        with self.mock_mail_gateway():
            notification.mail_id.send()
        self.assertEqual(notification.state, 'cancelled')
        self.assertFalse(self._mails)

    def test_t35_t36_t39_failure_retry(self):
        proof, _ = self.clock_proof()
        n = self.records(proof, 'review_invitation')
        with freeze_time('2027-01-16'):
            n.mail_id.write({'state': 'exception', 'failure_reason': 'Synthetic SMTP failure'})
        self.assertEqual(n.state, 'failed')
        old_mail = n.mail_id
        # A separate button request has no cached transport state.
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            old_mail.with_user(self.users['manager']).check_access('read')
        with freeze_time('2027-01-17'):
            n.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).action_retry()
        self.assertEqual(n.state, 'queued')
        self.assertEqual(n.attempt_count, 2)
        self.assertEqual(len(n.attempt_ids), 2)
        self.assertEqual(n.attempt_ids[0].state, 'failed')
        self.assertNotEqual(old_mail, n.mail_id)
        self.assertEqual(old_mail.state, 'cancel')
        with self.assertRaises(UserError):
            n.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).action_retry()
        self.assertTrue(proof.event_ids.filtered(lambda e: e.event_type == 'notification_failed'))

    def test_t37_obsolete_retry(self):
        proof, version = self.clock_proof()
        n = self.records(proof, 'review_invitation')
        n.mail_id.write({'state': 'exception'})
        self.respond(proof, version)
        with self.assertRaises(UserError):
            n.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).action_retry()

    def test_t38_retry_limit_and_role(self):
        proof, _ = self.clock_proof()
        n = self.records(proof, 'review_invitation')
        for day in (16, 17, 18):
            with freeze_time(f'2027-01-{day} 00:00:00'):
                n.mail_id.write({'state': 'exception'})
            with freeze_time(f'2027-01-{day} 12:00:00'):
                n.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).action_retry()
        n.mail_id.write({'state': 'exception'})
        with self.assertRaises(UserError):
            n.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).action_retry()
        with self.assertRaises(AccessError):
            n.with_user(self.users['designer']).action_retry()

    def test_t61_company_notification_isolation(self):
        proof, _ = self.clock_proof()
        for role in ('manager_b', 'production'):
            self.assertFalse(self.as_role('gt.artwork.notification', role).search([('proof_id', '=', proof.id)]))
        for role in ('portal', 'outsider'):
            with self.assertRaises(AccessError):
                self.as_role('gt.artwork.notification', role).search([('proof_id', '=', proof.id)])
        self.assertTrue(self.as_role('gt.artwork.notification').search([('proof_id', '=', proof.id)]))

    def test_t63_t64_immutable_evidence(self):
        proof, _ = self.clock_proof()
        n = self.records(proof, 'review_invitation')
        for record in (n, proof.event_ids[0]):
            with self.assertRaises(AccessError):
                record.write({'name': 'Forged'})
            with self.assertRaises(AccessError):
                record.unlink()
            with self.assertRaises(AccessError):
                self.env[record._name].sudo().create({'proof_id': proof.id})

    def test_backend_ui_contract(self):
        for role in ('user', 'designer', 'manager'):
            model = self.as_role('gt.artwork.notification', role)
            result = model.get_views([(self.env.ref(MODULE+'notification_list').id, 'list'),
                                      (self.env.ref(MODULE+'notification_form').id, 'form'),
                                      (self.env.ref(MODULE+'notification_search').id, 'search')])
            self.assertIn('state', str(result))
            self.assertIn('next_retry_at', str(result))
            proof_view = self.as_role('gt.artwork.proof', role).get_view(self.env.ref(MODULE+'view_proof_form').id, 'form')
            architecture = etree.fromstring(proof_view['arch'])
            for action in ('action_notifications', 'action_audit_events', 'action_certificates', 'action_production_releases'):
                self.assertTrue(architecture.xpath(f'//button[@name="{action}"]'))
        self.assertEqual(self.env.ref(MODULE+'cron_artwork_notifications').interval_type, 'hours')
        for name in ('report_approval_certificate', 'report_production_release', 'report_revision_history'):
            self.assertFalse(self.env.ref(MODULE+name).attachment_use)
