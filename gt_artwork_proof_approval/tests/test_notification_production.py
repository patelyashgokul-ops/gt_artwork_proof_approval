from pathlib import Path
import uuid

from odoo import api
from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import BinaryBytes

from .common import MODULE, samples
from .test_production import ProductionFixtures


@tagged('post_install', '-at_install')
class TestProductionNotifications(ProductionFixtures, TransactionCase):
    def notifications(self, proof, kind):
        return self.env['gt.artwork.notification'].sudo().search([('proof_id', '=', proof.id), ('notification_type', '=', kind)])

    def test_t13_t28_release_notification(self):
        order, proof, version = self.linked(approved=False)
        job = self.mo(order)
        job.user_id = self.users['production']
        self.decision(proof, version)
        approval_activity = self.notifications(proof, 'artwork_approved').activity_id
        proof._release('Approved release')
        records = self.notifications(proof, 'production_released')
        self.assertTrue(records)
        self.assertTrue(records.filtered(lambda n: n.recipient_user_id == self.users['manager']))
        self.assertFalse(approval_activity.active)
        self.assertFalse(records.mail_id.attachment_ids)
        self.env['gt.artwork.notification']._process_proof(proof)
        self.assertFalse(self.notifications(proof, 'review_reminder'))

    def test_t29_t30_revision_hold_resolution(self):
        job, proof, version = self.bound()
        job.user_id = self.users['production']
        self.revision(proof)
        self.assertTrue(self.notifications(proof, 'revision_requested'))
        self.assertTrue(self.notifications(proof, 'production_hold'))
        production = self.notifications(proof, 'production_hold').filtered(
            lambda n: n.recipient_user_id == self.users['production'])
        self.assertEqual(production.state, 'queued')
        self.assertEqual(production.production_id, job)
        proof.action_submit()
        self.decision(proof, proof.current_version_id)
        proof._release('Revised release')
        job._artwork_associate(proof, self.customer_a, 'Valid revised release')
        job._artwork_hold_action('Reviewed new artwork', resolve=True)
        self.assertTrue(self.notifications(proof, 'hold_resolved'))
        self.assertTrue(job.gt_artwork_ready)


@tagged('post_install', '-at_install')
class TestNotificationIntegrity(TransactionCase):
    def test_t31_t32_t65_committed_failure_evidence(self):
        suffix = uuid.uuid4().hex[:10]
        registry = self.env.registry
        with registry.cursor() as cr:
            env = api.Environment(cr, self.env.uid, {})
            company = env['res.company'].create({'name': 'Integrity notification ' + suffix})
            company.partner_id.email = 'integrity-company@example.test'
            manager = new_test_user(env, login='integrity_notification_' + suffix, groups=MODULE+'group_manager',
                context={'no_reset_password': True}, company_id=company.id, company_ids=[(6, 0, company.ids)])
            manager.partner_id.email = 'integrity@example.test'
            customer = env['res.partner'].create({'name': 'Synthetic integrity customer'})
            proof = env['gt.artwork.proof'].with_user(manager).with_context(allowed_company_ids=company.ids).create({
                'partner_id': customer.id, 'artwork_title': 'Integrity incident'})
            version = env['gt.artwork.version'].with_user(manager).with_context(allowed_company_ids=company.ids).create({
                'proof_id': proof.id, 'file_name': 'integrity.pdf', 'file_data': BinaryBytes(samples()['pdf'])})
            cr.execute('UPDATE gt_artwork_version SET file_data=%s WHERE id=%s',
                       [BinaryBytes(b'corrupted artwork bytes').to_base64(), version.id])
            company_id, user_id, proof_id, version_id = company.id, manager.id, proof.id, version.id
            cr.commit()
        for _ in range(2):
            with registry.cursor() as cr:
                env = api.Environment(cr, user_id, {'allowed_company_ids': [company_id]})
                version = env['gt.artwork.version'].browse(version_id)
                with self.assertRaises(ValidationError):
                    version._verify_integrity()
                cr.rollback()  # Failure alerts must survive the rejected operation.
        with registry.cursor() as cr:
            env = api.Environment(cr, user_id, {'allowed_company_ids': [company_id]})
            records = env['gt.artwork.notification'].search([('proof_id', '=', proof_id),
                ('notification_type', '=', 'file_integrity_failure')])
            self.assertEqual(len(records), 1)
            self.assertEqual(records.state, 'queued')
            self.assertTrue(records.activity_id)
            self.assertEqual(records.attempt_count, 1)
            self.assertNotIn('corrupted artwork bytes', records.mail_id.sudo().body_html)
            events = env['gt.artwork.event'].search([('proof_id', '=', proof_id), ('event_type', '=', 'file_integrity_failure')])
            self.assertEqual(len(events), 1)
            self.assertEqual(events.user_id.id, user_id)
