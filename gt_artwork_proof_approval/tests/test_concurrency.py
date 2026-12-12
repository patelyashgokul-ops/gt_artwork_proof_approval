"""Real PostgreSQL transactions, not savepoints masquerading as concurrency."""
from concurrent.futures import ThreadPoolExecutor
import threading
import uuid
from unittest.mock import patch

import psycopg2

from odoo import api
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import BinaryBytes, mute_logger

from .common import samples, MODULE


@tagged('post_install', '-at_install')
class TestArtworkConcurrency(TransactionCase):
    @mute_logger('odoo.sql_db')
    def test_t33_concurrent_version_allocation(self):
        registry = self.env.registry
        suffix = uuid.uuid4().hex[:10]
        raw = samples()['pdf']
        # A separate committed fixture is necessary: TransactionCase fixtures
        # are intentionally invisible to other database transactions.
        with registry.cursor() as cr:
            env = api.Environment(cr, self.env.uid, {})
            company = env['res.company'].create({'name': 'Synthetic concurrency ' + suffix})
            manager = new_test_user(env, login='artwork_race_' + suffix, groups=MODULE + 'group_manager', context={'no_reset_password': True},
                company_id=company.id, company_ids=[(6, 0, [company.id])])
            customer = env['res.partner'].create({'name': 'Synthetic race customer ' + suffix, 'company_id': company.id})
            portal = new_test_user(env, login='artwork_reviewer_' + suffix, groups='base.group_portal',
                context={'no_reset_password': True}, company_id=company.id, company_ids=[(6, 0, [company.id])])
            portal.partner_id.write({'parent_id': customer.id, 'email': 'race@example.test'})
            ctx = {'allowed_company_ids': [company.id]}
            proof = env['gt.artwork.proof'].with_user(manager).with_context(**ctx).create({
                'reviewer_partner_ids': [(6, 0, [portal.partner_id.id])],
                'partner_id': customer.id, 'artwork_title': 'Concurrent synthetic uploads'})
            uid, proof_id, company_id = manager.id, proof.id, company.id
            customer_id = customer.id
            cr.commit()
        barrier = threading.Barrier(2)

        # Odoo's test server holds Registry._lock while running post tests.
        # Initialize each independent cursor/environment in the test thread;
        # each worker exclusively owns one real transaction thereafter.
        cursors = [registry.cursor(), registry.cursor()]
        for cursor in cursors:
            api.Environment(cursor, uid, {'allowed_company_ids': [company_id]})
            self.addCleanup(cursor.close)

        def create_proof(cr):
            env = api.Environment(cr, uid, {'allowed_company_ids': [company_id]})
            barrier.wait(timeout=20)
            record = env['gt.artwork.proof'].create({
                'partner_id': customer_id, 'artwork_title': 'Concurrent reference'})
            reference = record.name
            cr.commit()
            return reference

        with patch.object(type(registry), '_lock', threading.RLock()):
            with ThreadPoolExecutor(max_workers=2) as pool:
                references = list(pool.map(create_proof, cursors))
        self.assertTrue(all(references))
        self.assertEqual(len(set(references)), 2)

        def worker(cr):
            collided = False
            for attempt in range(3):
                env = api.Environment(cr, uid, {'allowed_company_ids': [company_id]})
                try:
                    cr.execute("SET LOCAL lock_timeout = '15s'")
                    # Establish both REPEATABLE READ snapshots before either writer proceeds.
                    env['gt.artwork.proof'].browse(proof_id).read(['state'])
                    if attempt == 0:
                        barrier.wait(timeout=20)
                    version = env['gt.artwork.version'].create({
                        'proof_id': proof_id, 'file_name': 'race.pdf', 'file_data': BinaryBytes(raw)})
                    cr.commit()
                    return ('created', version.id, collided)
                except psycopg2.errors.SerializationFailure:
                    cr.rollback()
                    collided = True
                except UserError:
                    cr.rollback()
                    return ('draft_rejected', None, collided)
            raise AssertionError('Concurrency retry budget exhausted')

        # The startup lock is owned by the runner until post tests finish.
        # Keep registry synchronization with a fresh test-local RLock, as the
        # framework also substitutes the startup lock in registry_test_mode.
        # Unlike registry_test_mode, do NOT replace real database cursors.
        with patch.object(type(registry), '_lock', threading.RLock()):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(worker, cursor) for cursor in cursors]
                results = [future.result(timeout=60) for future in futures]
        self.assertCountEqual([r[0] for r in results], ['created', 'draft_rejected'])
        self.assertTrue(any(r[2] for r in results), 'Expected a real serialization conflict')
        with registry.cursor() as cr:
            env = api.Environment(cr, uid, {'allowed_company_ids': [company_id]})
            proof = env['gt.artwork.proof'].browse(proof_id)
            versions = env['gt.artwork.version'].search([('proof_id', '=', proof_id)])
            self.assertEqual(len(versions), 1)
            self.assertEqual(versions.version_number, 1)
            self.assertEqual(proof.current_version_id, versions)
            self.assertEqual(len(versions.filtered('is_current')), 1)
            self.assertEqual(len(proof.event_ids.filtered(lambda e: e.event_type == 'version_uploaded')), 1)
            proof.action_submit()
            second = env['gt.artwork.version'].create({'proof_id': proof_id,
                'file_name': 'second.pdf', 'file_data': BinaryBytes(raw), 'revision_notes': 'Second committed version'})
            self.assertEqual(second.version_number, 2)
            self.assertEqual(second.previous_version_id, versions)
            cr.commit()
        # Deliberately retain synthetic concurrency history in the isolated test
        # database; production immutability must not be disabled for cleanup.
