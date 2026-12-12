"""Complete Phase 4 A-F scenarios with real business records and mocked SMTP."""
from datetime import timedelta
import io
from unittest.mock import patch

from freezegun import freeze_time
from pypdf import PdfReader
from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.addons.mail.tests.common import MockEmail
from odoo.tools import BinaryBytes

from .test_reports import ReportHelpers


@tagged('post_install', '-at_install')
class TestPhase4Scenarios(ReportHelpers, TransactionCase, MockEmail):
    def records(self, proof, kind):
        return self.env['gt.artwork.notification'].sudo().search([
            ('proof_id', '=', proof.id), ('notification_type', '=', kind)])

    def tick(self, proof, when):
        with freeze_time(when):
            self.env['gt.artwork.notification'].sudo().with_context(
                allowed_company_ids=proof.company_id.ids)._process_proof(proof)

    def pending(self):
        with freeze_time('2027-01-15 12:00:00'):
            return self.linked(approved=False)

    def test_scenario_a_reminder_to_certificate(self):
        order, proof, version = self.pending()
        self.assertEqual(str(proof.review_deadline), '2027-01-20')
        self.tick(proof, '2027-01-18')
        self.tick(proof, '2027-01-18 13:00:00')
        self.assertEqual(len(self.records(proof, 'review_reminder')), 1)
        with freeze_time('2027-01-18 14:00:00'):
            decision = self.decision(proof, version)
        self.tick(proof, '2027-01-24')
        self.assertFalse(self.records(proof, 'overdue_reminder'))
        self.assertTrue(self.render('approval_certificate', decision.ids, pdf=True).startswith(b'%PDF'))
        self.assertEqual(proof.state, 'approved')
        self.assertFalse(proof.release_id)

    def test_scenario_b_overdue_and_correction(self):
        _, proof, version = self.pending()
        for day in (21, 22, 24, 27, 30):
            self.tick(proof, f'2027-01-{day}')
        self.assertEqual(len(self.records(proof, 'overdue_reminder')), 3)
        escalation = self.records(proof, 'manager_escalation')
        self.assertEqual(len(escalation), 1)
        self.assertTrue(escalation.activity_id.active)
        with freeze_time('2027-01-30'):
            self.decision(proof, version, 'changes_requested', text='Correct the customer artwork label.')
        self.assertFalse(escalation.activity_id.active)
        self.tick(proof, '2027-02-05')
        self.assertEqual(len(self.records(proof, 'overdue_reminder')), 3)
        self.assertEqual(proof.state, 'changes_requested')

    def test_scenario_c_two_historical_certificates(self):
        _, proof, original_version = self.pending()
        original = self.decision(proof, original_version)
        original_customer = original.customer_name_snapshot
        self.render('approval_certificate', original.ids, pdf=True)
        self.customer_a.name = 'Current renamed customer'
        self.revision(proof)
        with freeze_time('2027-01-18'):
            proof.action_submit()
            current = self.decision(proof, proof.current_version_id)
        old_pdf = self.render('approval_certificate', original.ids, pdf=True)
        new_pdf = self.render('approval_certificate', current.ids, pdf=True)
        old_text = '\n'.join(p.extract_text() for p in PdfReader(io.BytesIO(old_pdf)).pages)
        new_text = '\n'.join(p.extract_text() for p in PdfReader(io.BytesIO(new_pdf)).pages)
        self.assertIn(original_customer, old_text)
        self.assertNotIn('Current renamed customer', old_text)
        self.assertIn('Current renamed customer', new_text)
        self.assertIn('superseded', old_text)
        self.assertEqual(original.version_id, original_version)

    def test_scenario_d_release_and_revocation_evidence(self):
        job, proof, version = self.bound()
        release = proof.release_id
        self.render('production_release', release.ids, pdf=True)
        self.assertEqual(release.file_checksum_snapshot, version.file_checksum)
        self.assertTrue(self.records(proof, 'production_released'))
        self.revision(proof)
        historical = self.render('production_release', release.ids, pdf=True)
        text = '\n'.join(p.extract_text() for p in PdfReader(io.BytesIO(historical)).pages)
        self.assertIn('Historical release', text)
        self.assertFalse(release.effective)
        with self.assertRaises(UserError):
            job.with_user(self.users['production']).action_start()

    def test_scenario_e_failure_and_manager_retry(self):
        _, proof, version = self.pending()
        decision = self.decision(proof, version)
        notification = self.records(proof, 'artwork_approved')
        with self.mock_mail_gateway(), self.mock_send_email_delivery_exception([notification.recipient_email_snapshot]):
            notification.mail_id.send()
        self.assertEqual(notification.state, 'failed')
        self.assertEqual(proof.state, 'approved')
        with freeze_time(fields.Datetime.now() + timedelta(hours=1)):
            notification.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).action_retry()
            with self.mock_mail_gateway():
                notification.mail_id.send()
        self.assertEqual(notification.state, 'sent')
        self.assertEqual(len(notification.attempt_ids), 2)
        self.assertEqual(proof.approval_ids, decision)
        self.assertFalse(proof.release_ids)

    def test_scenario_f_company_policy_and_report_isolation(self):
        _, proof, version = self.pending()
        self.company_b.with_user(self.users['manager_b']).with_context(allowed_company_ids=self.company_b.ids).sudo().write({
            'gt_artwork_reminder_enabled': False, 'gt_artwork_timezone': 'America/Los_Angeles'})
        reviewer = new_test_user(self.env, login='phase4_scenario_portal_b', groups='base.group_portal',
            context={'no_reset_password': True}, company_id=self.company_b.id,
            company_ids=[(6, 0, self.company_b.ids)])
        reviewer.partner_id.write({'parent_id': self.customer_b.id, 'email': 'scenario-b@example.test'})
        with freeze_time('2027-01-15'):
            other = self.as_role('gt.artwork.proof', 'manager_b').create({
                'partner_id': self.customer_b.id, 'artwork_title': 'Isolated Company B artwork',
                'reviewer_partner_ids': [(6, 0, reviewer.partner_id.ids)]})
            self.as_role('gt.artwork.version', 'manager_b').create({
                'proof_id': other.id, 'file_name': 'isolated-b.pdf', 'file_data': BinaryBytes(self.files['pdf'])})
            other.action_submit()
        for record in (proof, other):
            self.tick(record, '2027-01-18 12:00:00')
        self.assertEqual(len(self.records(proof, 'review_reminder')), 1)
        self.assertFalse(self.records(other, 'review_reminder'))
        invitation = self.records(other, 'review_invitation')
        self.assertEqual(invitation.company_id, self.company_b)
        self.assertEqual(invitation.recipient_user_id, reviewer)
        decision = self.decision(proof, version)
        with self.assertRaises(AccessError):
            self.render('approval_certificate', decision.ids, role='manager_b')
        self.assertFalse(self.as_role('gt.artwork.notification', 'manager_b').search([('proof_id', '=', proof.id)]))
