"""Committed fixtures and independent PostgreSQL transactions at REPEATABLE READ."""
from concurrent.futures import ThreadPoolExecutor
import threading
import uuid
from unittest.mock import patch

from psycopg2.errors import SerializationFailure

from odoo import api
from odoo import fields
from datetime import timedelta
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import BinaryBytes, mute_logger

from .common import MODULE, samples


@tagged('post_install', '-at_install')
class TestReviewConcurrency(TransactionCase):
    def race(self, operations, initially_approved=False):
        registry = self.env.registry
        suffix = uuid.uuid4().hex[:10]
        with registry.cursor() as cr:
            env = api.Environment(cr, self.env.uid, {})
            company = env['res.company'].create({'name': 'Review race ' + suffix})
            company.partner_id.email = 'review-race@example.test'
            customer = env['res.partner'].create({'name': 'Review customer ' + suffix, 'is_company': True})
            users = []
            for index, group in enumerate((MODULE + 'group_manager', 'base.group_portal', 'base.group_portal')):
                user = new_test_user(env, login=f'review_race_{suffix}_{index}', groups=group,
                    context={'no_reset_password': True}, company_id=company.id,
                    company_ids=[(6, 0, [company.id])])
                if index:
                    user.partner_id.write({'parent_id': customer.id, 'email': f'reviewer{index}@example.test'})
                users.append(user)
            manager = env['gt.artwork.proof'].with_user(users[0]).with_context(allowed_company_ids=[company.id])
            proof = manager.create({'partner_id': customer.id, 'artwork_title': 'Concurrent review',
                                   'review_deadline': company._artwork_today() + timedelta(days=2),
                                   'reviewer_partner_ids': [(6, 0, [u.partner_id.id for u in users[1:]])]})
            version = env['gt.artwork.version'].with_user(users[0]).with_context(allowed_company_ids=[company.id]).create({
                'proof_id': proof.id, 'file_name': 'race.pdf', 'file_data': BinaryBytes(samples()['pdf'])})
            proof.action_submit()
            uids = [u.id for u in users]
            proof_id, version_id, company_id = proof.id, version.id, company.id
            if initially_approved:
                env['gt.artwork.proof'].with_user(users[1])._customer_response(
                    proof_id, version_id, 1, 'approved', confirmed=True)
            cr.commit()
        barrier = threading.Barrier(2)
        cursors = [registry.cursor(), registry.cursor()]
        for cr in cursors:
            api.Environment(cr, uids[0], {})
            self.addCleanup(cr.close)

        def worker(index):
            cr = cursors[index]
            operation = operations[index]
            uid = uids[0] if operation in ('revoke', 'revision', 'reopen', 'reminder') else uids[index + 1]
            collided = False
            for attempt in range(4):
                env = api.Environment(cr, uid, {'allowed_company_ids': [company_id]})
                try:
                    cr.execute("SET LOCAL lock_timeout = '12s'")
                    cr.execute('SELECT state FROM gt_artwork_proof WHERE id=%s', [proof_id])
                    proof = env['gt.artwork.proof'].browse(proof_id)
                    if operation == 'revoke' and attempt == 0:
                        proof._lock()  # deterministically revoke ahead of the stale approver
                    if attempt == 0:
                        barrier.wait(timeout=15)
                    if operation == 'reminder':
                        env['gt.artwork.notification'].sudo()._process_proof(proof)
                    elif operation == 'revoke':
                        proof.write({'reviewer_partner_ids': [(5,)]})
                    elif operation == 'revision':
                        env['gt.artwork.version'].create({'proof_id': proof_id, 'file_name': 'new.pdf',
                            'file_data': BinaryBytes(samples()['pdf']), 'revision_notes': 'Competing revision'})
                    elif operation == 'reopen':
                        proof._request_revision('New customer requirements', 'reopened.pdf',
                            BinaryBytes(samples()['pdf']), 'New requested artwork revision')
                    else:
                        env['gt.artwork.proof']._customer_response(proof_id, version_id, 1, operation,
                            confirmed=True, text='Correct the logo' if operation == 'changes_requested' else '')
                    cr.commit()
                    return operation, 'committed', collided
                except SerializationFailure:
                    cr.rollback()
                    collided = True
                except (AccessError, UserError):
                    cr.rollback()
                    return operation, 'rejected', collided
            raise AssertionError('Transaction retries exhausted')

        with patch.object(type(registry), '_lock', threading.RLock()):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(worker, index) for index in range(2)]
                results = [f.result(timeout=50) for f in futures]
        self.assertTrue(any(r[2] for r in results), results)
        with registry.cursor() as cr:
            env = api.Environment(cr, uids[0], {'allowed_company_ids': [company_id]})
            proof = env['gt.artwork.proof'].browse(proof_id)
            decisions = proof.approval_ids
            self.assertLessEqual(len(decisions), 1)
            if 'reminder' in operations:
                reminders = env['gt.artwork.notification'].sudo().search([
                    ('company_id', '=', company_id), ('proof_id', '=', proof_id),
                    ('notification_type', '=', 'review_reminder')])
                self.assertLessEqual(len(reminders), 2)  # One for each of two reviewers.
                self.assertEqual(len(reminders.mapped('deduplication_key')), len(set(reminders.mapped('deduplication_key'))))
                if decisions:
                    self.assertFalse(reminders.filtered(lambda n: n.mail_id.state == 'outgoing'))
                else:
                    self.assertEqual(len(reminders), 2)
                self.assertEqual([r[1] for r in results].count('committed'), 2)
                return
            if initially_approved:
                self.assertEqual(proof.state, 'draft')
                self.assertEqual(proof.approval_cycle, 2)
                self.assertFalse(proof.approved_version_id)
                self.assertEqual(len(decisions), 1)
                self.assertEqual(proof.last_approved_version_id.id, version_id)
                self.assertEqual(proof.last_approved_version_id.state, 'approved')
                self.assertEqual(proof.current_version_id.state, 'draft')
                return
            if operations[0] == 'revoke':
                self.assertFalse(decisions)
                self.assertEqual(proof.state, 'in_review')
                self.assertFalse(proof.reviewer_partner_ids)
                self.assertEqual(results[1][1], 'rejected')
            elif 'revision' in operations:
                if decisions:
                    self.assertEqual(proof.state, 'approved')
                    self.assertEqual(proof.version_count, 1)
                else:
                    self.assertEqual(proof.state, 'draft')
                    self.assertEqual(proof.version_count, 2)
            else:
                self.assertEqual(len(decisions), 1)
                self.assertEqual(proof.state, decisions.decision)
                terminal_events = proof.event_ids.filtered(lambda e: e.event_type in ('artwork_approved', 'changes_requested'))
                self.assertEqual(len(terminal_events), 1)
                self.assertEqual(terminal_events.decision_id, decisions)
                self.assertEqual(len(proof.activity_ids), 1)
            self.assertEqual([r[1] for r in results].count('committed'), 1, results)

    @mute_logger('odoo.sql_db')
    def test_p2_t37_two_approvals(self):
        self.race(['approved', 'approved'])

    @mute_logger('odoo.sql_db')
    def test_p2_t38_approval_correction(self):
        self.race(['approved', 'changes_requested'])

    @mute_logger('odoo.sql_db')
    def test_p2_t39_reviewer_revocation(self):
        self.race(['revoke', 'approved'])

    @mute_logger('odoo.sql_db')
    def test_revision_during_approval(self):
        self.race(['revision', 'approved'])

    @mute_logger('odoo.sql_db')
    def test_reopen_during_stale_approval_retry(self):
        # The duplicate is made by the original approving person; either its
        # idempotent read completes before reopening or its stale retry fails.
        self.race(['approved', 'reopen'], initially_approved=True)

    @mute_logger('odoo.sql_db')
    def test_p4_t21_concurrent_reminder_workers(self):
        self.race(['reminder', 'reminder'])

    @mute_logger('odoo.sql_db')
    def test_p4_t22_concurrent_approval_and_reminder(self):
        self.race(['reminder', 'approved'])
