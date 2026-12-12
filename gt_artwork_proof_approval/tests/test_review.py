import hashlib
from unittest.mock import patch

from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import BinaryBytes

from .common import ArtworkFixtures, MODULE


class ReviewFixtures(ArtworkFixtures):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sibling = new_test_user(cls.env, login='artwork_sibling', groups='base.group_portal',
            context={'no_reset_password': True}, company_id=cls.company_a.id,
            company_ids=[(6, 0, [cls.company_a.id])])
        cls.sibling.partner_id.write({'parent_id': cls.customer_a.id, 'email': 'sibling@example.test'})
        cls.other_portal = new_test_user(cls.env, login='artwork_other_portal', groups='base.group_portal',
            context={'no_reset_password': True}, company_id=cls.company_b.id,
            company_ids=[(6, 0, [cls.company_b.id])])
        cls.other_portal.partner_id.write({'parent_id': cls.customer_b.id, 'email': 'other@example.test'})

    def submitted(self, extension='pdf'):
        proof = self.proof()
        version = self.upload(proof, extension)
        proof.action_submit()
        return proof, version

    def respond(self, proof, version, operation='approved', **kw):
        return self.as_role('gt.artwork.proof', 'portal')._customer_response(
            proof.id, version.id, kw.pop('cycle', proof.approval_cycle), operation,
            text=kw.pop('text', ''), confirmed=kw.pop('confirmed', True), **kw)


@tagged('post_install', '-at_install')
class TestArtworkReview(ReviewFixtures, TransactionCase):
    def test_release_role_matrix(self):
        # Check model grants separately from record-specific workflow guards.
        manager_models = {
            'release.revocation', 'production.binding', 'production.hold', 'hold.resolution',
            'notification.policy', 'configuration.wizard', 'revision.wizard', 'operation.wizard',
        }
        shared = {'proof', 'version', 'event', 'comment', 'approval', 'release'}
        notices = {'notification', 'notification.attempt'}
        upload = {'upload.wizard'}
        all_models = shared | notices | upload | manager_models
        for role, expected in {
            'manager': all_models, 'designer': shared | notices | upload,
            'user': shared | notices, 'production': notices,
            'portal': set(), 'public': set(), 'outsider': set(),
        }.items():
            for suffix in sorted(all_models):
                with self.subTest(role=role, model=suffix):
                    model = self.as_role('gt.artwork.' + suffix, role)
                    self.assertEqual(model.has_access('read'), suffix in expected)
                    if suffix in {'approval', 'comment', 'event', 'release', 'release.revocation',
                                  'production.binding', 'production.hold', 'hold.resolution'} | notices:
                        for operation in ('create', 'write', 'unlink'):
                            self.assertFalse(model.has_access(operation), operation)

    def test_combined_administrator_evidence(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version)
        admin = new_test_user(self.env, login='artwork_combined_admin',
            groups='base.group_system,' + MODULE + 'group_manager,' + MODULE + 'group_production',
            context={'no_reset_password': True}, company_id=self.company_a.id,
            company_ids=[(6, 0, [self.company_a.id])])
        self.assertFalse(decision.with_user(admin).env.su)
        for record in (decision, version, proof.event_ids[:1]):
            target = record.with_user(admin).with_context(allowed_company_ids=self.company_a.ids)
            target.check_access('read')
            with self.assertRaises((AccessError, UserError)), self.cr.savepoint():
                target.unlink()
            with self.assertRaises((AccessError, UserError)), self.cr.savepoint():
                target.copy()
        with self.assertRaises((AccessError, UserError)), self.cr.savepoint():
            version.with_user(admin).write({'file_name': 'changed.pdf'})
        self.assertEqual(version.file_checksum, hashlib.sha256(self.files['pdf']).hexdigest())

    def test_p2_t04_explicit_reviewer(self):
        exact = self.as_role('gt.artwork.proof').create({'partner_id': self.users['portal'].partner_id.id,
            'artwork_title': 'Exact customer contact defaults only'})
        self.assertEqual(exact.reviewer_partner_ids, self.users['portal'].partner_id)
        proof, version = self.submitted()
        proof.write({'reviewer_partner_ids': [(4, self.sibling.partner_id.id)]})
        record = self.env['gt.artwork.proof'].with_user(self.sibling)._portal_proof(proof.id)
        self.assertEqual(record.id, proof.id)
        self.assertTrue(proof.event_ids.filtered(lambda e: e.event_type == 'reviewer_added'))
        with self.assertRaises(ValidationError):
            proof.write({'reviewer_partner_ids': [(4, self.other_portal.partner_id.id)]})
        with self.assertRaises(AccessError):
            proof.with_user(self.users['user']).write({'reviewer_partner_ids': [(5,)]})

    def test_p2_t17_comment_creation(self):
        proof, version = self.submitted()
        comment = self.respond(proof, version, 'general', text='Please review the heading.')
        self.assertEqual(comment.version_id, version)
        self.assertEqual(comment.author_user_id, self.users['portal'])
        self.assertEqual(comment.author_partner_id, self.users['portal'].partner_id)
        self.assertEqual(comment.company_id, proof.company_id)
        self.assertEqual(comment.visibility, 'customer_visible')

    def test_p2_t18_comment_limits(self):
        proof, version = self.submitted()
        for text in ('', '  ', 'x' * 10001):
            with self.assertRaises(ValidationError):
                self.respond(proof, version, 'general', text=text)
        self.assertFalse(proof.comment_ids)

    def test_p2_t21_comment_immutable(self):
        proof, version = self.submitted()
        comment = self.respond(proof, version, 'general', text='Original comment')
        for record in (comment, comment.sudo()):
            with self.assertRaises(AccessError):
                record.write({'comment_text': 'overwrite'})
            with self.assertRaises(AccessError):
                record.unlink()
            with self.assertRaises(AccessError):
                record.copy()
        self.respond(proof, version)
        with self.assertRaises(UserError):
            self.respond(proof, version, 'general', text='Closed review comment')

    def test_p2_t22_invitation(self):
        proof, version = self.submitted()
        mails = proof.sudo().invitation_mail_ids
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails.state, 'outgoing')
        self.assertIn('Queued', proof.invitation_status)
        self.assertIn(f'/my/artwork/{proof.id}', mails.body_html)
        for value in (proof.name, version.name, str(proof.review_deadline)):
            self.assertIn(value, mails.body_html)
        self.assertFalse(mails.attachment_ids)
        self.assertNotIn('access_token', mails.body_html)

    def test_p2_t23_missing_reviewer(self):
        proof = self.proof(reviewer_partner_ids=[(5,)])
        self.upload(proof)
        with self.assertRaises(ValidationError):
            proof.action_submit()
        self.assertEqual(proof.state, 'draft')

    def test_p2_t24_duplicate_invitation(self):
        proof, version = self.submitted()
        mail_ids = proof.sudo().invitation_mail_ids.ids
        proof.action_resend_invitation()
        proof.action_resend_invitation()
        self.assertEqual(proof.sudo().invitation_mail_ids.ids, mail_ids)
        from ..models.artwork import ArtworkProof
        from datetime import timedelta
        super(ArtworkProof, proof).write({'last_invitation_at': fields.Datetime.now() - timedelta(minutes=6)})
        proof.action_resend_invitation()
        self.assertEqual(len(proof.sudo().invitation_mail_ids), 2)
        self.assertEqual(len(proof.event_ids.filtered(lambda e: e.event_type == 'invitation_resent')), 1)

    def test_p2_t25_changes_requested(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version, 'changes_requested', text='Move the logo left.')
        self.assertEqual(decision.correction_reason, 'Move the logo left.')
        self.assertEqual((proof.state, version.state), ('changes_requested', 'changes_requested'))
        self.assertEqual(decision.version_id, version)
        self.assertEqual(proof.comment_ids.comment_type, 'correction')
        self.assertEqual(proof.activity_ids.user_id, self.users['designer'])
        again = self.respond(proof, version, 'changes_requested', text='Move the logo left.')
        self.assertEqual(decision, again)
        self.assertEqual(len(proof.activity_ids), 1)

    def test_p2_t26_missing_reason(self):
        proof, version = self.submitted()
        with self.assertRaises(ValidationError):
            self.respond(proof, version, 'changes_requested')
        self.assertEqual(proof.state, 'in_review')

    def test_p2_t28_replacement_after_correction(self):
        proof, version = self.submitted()
        self.respond(proof, version, 'changes_requested', text='Change text')
        with self.assertRaises(UserError):
            version.write({'file_name': 'changed.pdf'})
        with self.assertRaises(ValidationError):
            self.upload(proof)
        replacement = self.upload(proof, revision_notes='Text changed')
        proof.action_submit()
        self.assertEqual(proof.approval_cycle, 2)
        self.assertEqual(replacement.state, 'submitted')
        self.assertEqual(version.state, 'changes_requested')
        self.assertFalse(proof.approved_version_id)

    def test_p2_t29_stale_version(self):
        proof, version = self.submitted()
        second = self.upload(proof, revision_notes='New version')
        proof.action_submit()
        with self.assertRaises(UserError):
            self.respond(proof, version, cycle=1)
        self.assertEqual(proof.current_version_id, second)
        self.assertFalse(proof.approval_ids)

    def test_p2_t30_customer_approval(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version)
        self.assertEqual((proof.state, version.state), ('approved', 'approved'))
        self.assertEqual(proof.approved_version_id, version)
        self.assertEqual(proof.last_approved_version_id, version)
        self.assertEqual(decision.decision, 'approved')
        self.assertEqual(proof.activity_ids.summary, 'Artwork approved')
        self.assertFalse(proof.release_id, 'Customer approval must not automatically authorize production')

    def test_p2_t31_confirmation(self):
        proof, version = self.submitted()
        for value in (False, 'yes', 1):
            with self.assertRaises(ValidationError):
                self.respond(proof, version, confirmed=value)

    def test_p2_t32_identity_snapshots(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version)
        self.assertEqual(decision.approver_partner_id, self.users['portal'].partner_id)
        self.assertEqual(decision.approver_user_id, self.users['portal'])
        self.assertEqual(decision.approver_name_snapshot, self.users['portal'].partner_id.name)
        self.assertEqual(decision.approver_email_snapshot, 'reviewer@example.test')
        original = decision.approver_name_snapshot
        self.users['portal'].partner_id.write({'name': 'Renamed later'})
        proof.write({'reviewer_partner_ids': [(5,)]})
        self.assertEqual(decision.approver_name_snapshot, original)
        self.assertTrue(decision.approver_partner_id)

    def test_p2_t33_timestamp(self):
        proof, version = self.submitted()
        before = fields.Datetime.now()
        decision = self.respond(proof, version)
        self.assertLessEqual(before, decision.decision_datetime)
        self.assertLessEqual(decision.decision_datetime, fields.Datetime.now())
        self.assertEqual(proof.last_customer_response_at, decision.decision_datetime)

    def test_p2_t34_checksum(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version)
        self.assertEqual(decision.file_checksum_snapshot, hashlib.sha256(self.files['pdf']).hexdigest())
        self.assertEqual(decision.file_size_snapshot, len(self.files['pdf']))
        self.assertEqual(decision.file_name_snapshot, version.file_name)

    def test_p2_t35_integrity_failure(self):
        proof, version = self.submitted()
        self.cr.execute('UPDATE gt_artwork_version SET file_checksum=%s WHERE id=%s', ['0' * 64, version.id])
        version.invalidate_recordset()
        with self.assertLogs('odoo.addons.gt_artwork_proof_approval.models.version', level='ERROR') as log:
            with self.assertRaises(ValidationError):
                self.respond(proof, version)
        self.assertIn('file_integrity_failure', log.output[0])
        from odoo import api, SUPERUSER_ID
        with self.env.registry.cursor() as cr:
            independently = api.Environment(cr, SUPERUSER_ID, {})
            # TransactionCase artwork is uncommitted and cannot be referenced
            # by independent durable evidence. The safe operational log above
            # survives rollback. Phase 4 tests separately verify committed-file
            # notifications, activities and deduplication in real transactions.
            records = independently['gt.artwork.notification'].search([
                ('proof_id', '=', proof.id), ('notification_type', '=', 'file_integrity_failure')])
            self.assertFalse(records, 'Never fabricate notifications for uncommitted artwork.')
        self.assertEqual(proof.state, 'in_review')
        self.assertFalse(proof.approval_ids)

    def test_p2_t36_duplicate_decisions(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version)
        count = len(proof.event_ids)
        self.assertEqual(self.respond(proof, version), decision)
        self.assertEqual(len(proof.approval_ids), 1)
        self.assertEqual(len(proof.event_ids), count)
        self.assertEqual(len(proof.activity_ids), 1)
        with self.assertRaises(UserError):
            self.respond(proof, version, 'changes_requested', text='Conflicting decision')

    def test_p2_t40_file_replacement(self):
        proof, version = self.submitted()
        self.respond(proof, version)
        for record in (version, version.sudo()):
            for values in ({'file_name': 'other.pdf'}, {'file_data': BinaryBytes(self.files['png'])},
                           {'file_size': 3}, {'file_checksum': 'forged'}, {'proof_id': self.proof().id},
                           {'state': 'draft'}, {'approval_cycle': 7}):
                with self.assertRaises((AccessError, UserError)):
                    record.write(values)
            with self.assertRaises(UserError):
                record.copy()

    def test_p2_t41_file_deletion(self):
        proof, version = self.submitted()
        self.respond(proof, version)
        with self.assertRaises(UserError):
            version.sudo().unlink()
        self.assertFalse(self.env['ir.attachment'].search([('res_model', '=', version._name), ('res_id', '=', version.id)]))

    def test_p2_t42_evidence_mutation(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version)
        for record in (decision, decision.sudo()):
            for values in ({'customer_note': 'overwrite'}, {'approver_name_snapshot': 'forged'}, {'file_checksum_snapshot': 'forged'}):
                with self.assertRaises(AccessError):
                    record.write(values)
            with self.assertRaises(AccessError):
                record.unlink()
            with self.assertRaises(AccessError):
                record.copy()

    def test_p2_t43_fabrication(self):
        for role in ('manager', 'designer', 'user', 'portal', 'public', 'production', 'outsider'):
            with self.assertRaises(AccessError):
                self.as_role('gt.artwork.approval', role).create({'decision': 'approved'})

    def test_p2_t44_parent_deletion(self):
        proof, version = self.submitted()
        self.respond(proof, version)
        with self.assertRaises(UserError):
            proof.sudo().unlink()
        with self.assertRaises(UserError):
            proof.copy()

    def reopen(self, proof):
        return proof._request_revision('Updated customer requirements', 'revision.pdf',
                                      BinaryBytes(self.files['pdf']), 'Updated logo')

    def test_p2_t45_reopen(self):
        proof, version = self.submitted()
        self.respond(proof, version)
        with self.assertRaises(ValidationError):
            proof._request_revision('', 'revision.pdf', BinaryBytes(self.files['pdf']), 'Notes')
        self.reopen(proof)
        self.assertEqual(proof.state, 'draft')
        self.assertEqual(proof.current_version_id.state, 'draft')
        self.assertEqual(proof.current_version_id.previous_version_id, version)

    def test_p2_t46_history_preserved(self):
        proof, version = self.submitted()
        comment = self.respond(proof, version, 'general', text='Reviewed logo')
        decision = self.respond(proof, version)
        before = decision.read()[0]
        self.reopen(proof)
        self.assertEqual(decision.read()[0], before)
        self.assertEqual(version.file_data.content, self.files['pdf'])
        self.assertEqual(version.state, 'approved')
        self.assertEqual(proof.last_approved_version_id, version)
        self.assertEqual(comment.comment_text, 'Reviewed logo')

    def test_p2_t47_effective_invalidation(self):
        proof, version = self.submitted()
        self.respond(proof, version)
        self.reopen(proof)
        self.assertFalse(proof.approved_version_id)
        with self.assertRaises(UserError):
            self.respond(proof, version, cycle=1)
        with self.assertRaises(AccessError):
            proof.write({'approved_version_id': version.id})

    def test_p2_t48_fresh_cycle(self):
        proof, version = self.submitted()
        self.respond(proof, version)
        self.reopen(proof)
        self.assertEqual(proof.approval_cycle, 2)
        current = proof.current_version_id
        proof.action_submit()
        self.assertEqual(proof.approval_cycle, 2)
        self.respond(proof, current)
        self.assertEqual(len(proof.approval_ids), 2)
        self.assertEqual(proof.approved_version_id, current)

    def test_p2_t49_forged_context(self):
        proof, version = self.submitted()
        for model in ('gt.artwork.approval', 'gt.artwork.comment'):
            with self.assertRaises(AccessError):
                self.as_role(model).with_context(artwork_internal=True, allow_approval=True).create({})
        forged = proof.with_context(default_approval_cycle=999, default_state='approved')
        with self.assertRaises(AccessError):
            forged.write({'approval_cycle': 999})
        with self.assertRaises(AccessError):
            version.with_context(allow_artwork_write=True).write({'state': 'approved'})

    def test_p2_t52_atomic_rollback(self):
        proof, version = self.submitted()
        before = len(proof.event_ids)
        # Fail a downstream real operation after evidence creation and pointer updates.
        with patch.object(type(self.env['gt.artwork.event']), '_record_event', side_effect=UserError('Synthetic audit persistence failure')):
            with self.assertRaises(UserError):
                self.respond(proof, version)
        self.assertEqual(proof.state, 'in_review')
        self.assertEqual(version.state, 'submitted')
        self.assertFalse(proof.approved_version_id)
        self.assertFalse(proof.approval_ids)
        self.assertFalse(proof.activity_ids)
        self.assertEqual(len(proof.event_ids), before)

    def test_p2_t53_role_boundaries(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version)
        for role in ('user', 'designer', 'manager'):
            self.assertEqual(self.as_role('gt.artwork.approval', role).browse(decision.id).read(['decision'])[0]['decision'], 'approved')
            if role != 'manager':
                with self.assertRaises(AccessError):
                    proof.with_user(self.users[role]).action_request_revision()
            with self.assertRaises(AccessError):
                self.as_role('gt.artwork.proof', role)._customer_response(proof.id, version.id, 1, 'approved', confirmed=True)
        for role in ('production', 'outsider', 'portal', 'manager_b'):
            with self.assertRaises(AccessError):
                self.as_role('gt.artwork.approval', role).browse(decision.id).read(['decision'])

    def test_p2_t54_audit(self):
        proof, version = self.submitted()
        decision = self.respond(proof, version)
        event = proof.event_ids.filtered(lambda e: e.event_type == 'artwork_approved')
        self.assertEqual(len(event), 1)
        self.assertEqual(event.user_id, self.users['portal'])
        self.assertEqual(event.decision_id, decision)
        self.assertEqual(event.company_id, proof.company_id)
        self.assertEqual((event.previous_state, event.new_state), ('in_review', 'approved'))
        with self.assertRaises(AccessError):
            event.sudo().write({'description': 'forged'})

    def test_p2_t55_backend_ui_contract(self):
        for role in ('manager', 'user', 'designer'):
            model = self.as_role('gt.artwork.proof', role)
            arch = etree.fromstring(model.get_view(self.env.ref(MODULE + 'view_proof_form').id, 'form')['arch'])
            self.assertTrue(arch.xpath('//page[@string="Approval History"]'))
            self.assertTrue(arch.xpath('//field[@name="approved_version_id"]'))
            self.assertEqual(len(arch.xpath('//button[@name="action_request_revision"]')), int(role == 'manager'))
            for name in ('review_requested_at', 'approval_cycle', 'approved_version_id'):
                self.assertTrue(model.fields_get([name])[name]['readonly'])
        self.assertTrue(self.env.ref(MODULE + 'view_revision_wizard'))
