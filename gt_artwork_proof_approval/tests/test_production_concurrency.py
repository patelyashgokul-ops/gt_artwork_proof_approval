"""Committed fixtures and separate PostgreSQL transactions, including retries."""
from concurrent.futures import ThreadPoolExecutor
import threading
import uuid
from unittest.mock import patch

from psycopg2.errors import SerializationFailure
from odoo import api, Command
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import BinaryBytes, mute_logger

from .common import MODULE, samples


@tagged('post_install', '-at_install')
class TestProductionConcurrency(TransactionCase):
    def race(self, operations, released=False):
        registry = self.env.registry
        suffix = uuid.uuid4().hex[:10]
        with registry.cursor() as cr:
            env = api.Environment(cr, self.env.uid, {})
            company = env['res.company'].create({'name': 'Production race ' + suffix})
            manager = new_test_user(env, login='production_manager_' + suffix,
                groups=MODULE + 'group_manager,sales_team.group_sale_salesman_all_leads,mrp.group_mrp_user,product.group_product_manager',
                context={'no_reset_password': True}, company_id=company.id, company_ids=[Command.set(company.ids)])
            portal = new_test_user(env, login='production_portal_' + suffix, groups='base.group_portal',
                context={'no_reset_password': True}, company_id=company.id, company_ids=[Command.set(company.ids)])
            partner = env['res.partner'].create({'name': 'Race customer ' + suffix, 'is_company': True})
            portal.partner_id.write({'parent_id': partner.id, 'email': 'race@example.test'})
            product = env['product.product'].with_user(manager).create({'name': 'Race product ' + suffix, 'gt_artwork_required': True})
            context = {'allowed_company_ids': company.ids}
            business = env(user=manager, context=context)
            order = business['sale.order'].create({'partner_id': partner.id, 'order_line': [Command.create({'product_id': product.id})]})
            line_id = order.order_line.id
            proof_id = job_id = False
            if operations != ['create', 'create']:
                order.action_create_artwork_proofs()
                proof = order.order_line.gt_artwork_proof_id
                proof.write({'reviewer_partner_ids': [Command.set(portal.partner_id.ids)]})
                version = business['gt.artwork.version'].create({'proof_id': proof.id, 'file_name': 'race.pdf', 'file_data': BinaryBytes(samples()['pdf'])})
                proof.action_submit()
                business['gt.artwork.proof'].with_user(portal)._customer_response(proof.id, version.id, 1, 'approved', confirmed=True)
                if released:
                    proof._release('Race release')
                job = business['mrp.production'].create({'product_id': product.id, 'product_qty': 1, 'sale_line_id': line_id})
                job.action_confirm()
                if released:
                    job._artwork_associate(proof, partner, 'Race binding')
                proof_id, job_id = proof.id, job.id
            uid, company_id = manager.id, company.id
            cr.commit()
        barrier = threading.Barrier(2)
        cursors = [registry.cursor(), registry.cursor()]
        for cr in cursors:
            api.Environment(cr, uid, {})
            self.addCleanup(cr.close)

        def worker(index):
            cr = cursors[index]
            collided = False
            for attempt in range(4):
                env = api.Environment(cr, uid, {'allowed_company_ids': [company_id]})
                try:
                    cr.execute("SET LOCAL lock_timeout = '15s'")
                    table, record_id = ('sale_order_line', line_id) if operations[index] == 'create' else ('gt_artwork_proof', proof_id)
                    cr.execute('SELECT id FROM ' + table + ' WHERE id=%s', [record_id])
                    if attempt == 0:
                        barrier.wait(timeout=15)
                    proof = env['gt.artwork.proof'].browse(proof_id)
                    job = env['mrp.production'].browse(job_id)
                    operation = operations[index]
                    if operation == 'create':
                        env['sale.order.line'].browse(line_id).action_create_artwork_proof()
                    elif operation == 'release':
                        proof._release('Concurrent release')
                    elif operation == 'revision':
                        proof._request_revision('Race revision', 'new.png', BinaryBytes(samples()['png']), 'Race replacement', confirmed=True)
                    elif operation == 'hold':
                        job._artwork_hold_action('Concurrent hold')
                    elif operation == 'start':
                        job.action_start()
                    elif operation == 'complete':
                        job.button_mark_done()
                    elif operation == 'bind':
                        job._artwork_associate(proof, proof.partner_id, 'Concurrent binding')
                    elif operation == 'split':
                        job._split_productions({job: [0.5, 0.5]})
                    cr.commit()
                    return 'committed', collided
                except SerializationFailure:
                    collided = True
                    cr.rollback()
                    cr.reset()
                except UserError:
                    cr.rollback()
                    return 'rejected', collided
            raise AssertionError('Retries exhausted')

        with patch.object(type(registry), '_lock', threading.RLock()):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(worker, i) for i in range(2)]
                outcomes = [f.result(timeout=65) for f in futures]
        self.assertTrue(any(collided for _, collided in outcomes), outcomes)
        with registry.cursor() as cr:
            env = api.Environment(cr, uid, {'allowed_company_ids': [company_id]})
            line = env['sale.order.line'].browse(line_id)
            proof = line.gt_artwork_proof_id
            self.assertTrue(proof)
            self.assertEqual(env['gt.artwork.proof'].search_count([('sale_order_line_id', '=', line.id)]), 1)
            self.assertLessEqual(len(proof.release_ids), 1)
            if released:
                job = env['mrp.production'].browse(job_id)
                if 'revision' in operations:
                    if job._artwork_started():
                        self.assertEqual(proof.state, 'released')
                    else:
                        self.assertFalse(proof.release_id)
                        self.assertTrue(job._artwork_open_holds())
                if 'bind' in operations:
                    self.assertEqual(len(job.gt_artwork_binding_ids), 1)
            return outcomes

    @mute_logger('odoo.sql_db')
    def test_p3_t09_concurrent_proofs(self):
        outcomes = self.race(['create', 'create'])
        self.assertEqual([o[0] for o in outcomes], ['committed', 'committed'])

    @mute_logger('odoo.sql_db')
    def test_p3_t23_concurrent_releases(self):
        outcomes = self.race(['release', 'release'])
        self.assertEqual([o[0] for o in outcomes], ['committed', 'committed'])

    @mute_logger('odoo.sql_db')
    def test_p3_t61_revision_start(self):
        self.race(['revision', 'start'], released=True)

    @mute_logger('odoo.sql_db')
    def test_release_revision(self):
        self.race(['release', 'revision'])

    @mute_logger('odoo.sql_db')
    def test_completion_hold(self):
        self.race(['complete', 'hold'], released=True)

    @mute_logger('odoo.sql_db')
    def test_concurrent_rebinding(self):
        self.race(['bind', 'bind'], released=True)

    @mute_logger('odoo.sql_db')
    def test_backorder_revision(self):
        self.race(['split', 'revision'], released=True)
