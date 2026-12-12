import json
import logging
from time import perf_counter

from freezegun import freeze_time
from odoo.exceptions import AccessError, ValidationError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase
from odoo.addons.mail.tests.common import MockEmail

from .test_reports import ReportHelpers


@tagged('post_install', '-at_install')
class TestDashboard(ReportHelpers, TransactionCase, MockEmail):
    def service(self, role='manager'):
        return self.as_role('gt.artwork.dashboard', role)

    def counts(self, filters=None, role='manager'):
        data = self.service(role).overview(filters or {})
        return {item['key']: item['value'] for section in ('cards', 'production', 'chart') for item in data[section]}

    def test_empty_and_roles(self):
        board = self.service()
        data = board.overview({})
        self.assertEqual(data['total'], 0)
        self.assertTrue(all(m[1] is None for m in data['metrics'][:6]))
        self.assertEqual(board.drill({}, 'create')['res_model'], 'gt.artwork.proof')
        proof = self.proof()
        self.proof(designer_id=False, responsible_id=self.users['manager'].id, partner_id=self.customer_other.id,
                   reviewer_partner_ids=[])
        for role in ('user', 'designer'):
            overview = self.service(role).overview({})
            self.assertEqual(overview['total'], 1)
            self.assertFalse(overview['feed'] or overview['metrics'] or overview['production'])
            with self.assertRaises(AccessError):
                self.service(role).drill({}, 'failed')
        for role in ('public', 'portal', 'outsider'):
            for method, args in [('overview', [{}]), ('drill', [{}, 'total'])]:
                with self.assertRaises(AccessError):
                    getattr(self.service(role), method)(*args)
        self.assertEqual(self.counts(role='manager_b')['total'], 0)
        self.assertEqual(self.service('manager_b').drill({}, 'total')['domain'][0][2], [])
        self.assertEqual(self.counts({'designer_id': 0})['total'], 1)
        self.assertEqual(self.counts()['draft'], 2)
        for invalid in [{'company_id': self.company_b.id}, {'partner_id': self.customer_b.id},
                        {'designer_id': True}, {'domain': []}, {'state': 'private'}, {'period': 'custom'}]:
            with self.assertRaises((AccessError, ValidationError)):
                board.overview(invalid)
        self.assertIn(proof.id, board.drill({}, 'mine')['domain'][0][2] + board.drill({}, 'total')['domain'][0][2])

    @freeze_time('2027-01-10 12:00:00')
    def test_rounds_and_drilldowns(self):
        _, proof, v = self.linked(approved=False)
        self.assertEqual(self.counts()['pending'], 1)
        for n in (1, 2):
            with freeze_time(f'2027-01-{10+n} 12:00:00'):
                self.decision(proof, v, 'changes_requested', 'Correct the artwork')
                self.assertEqual(self.counts()['changes'], 1)
                v = self.upload(proof, revision_notes='Updated proof')
                proof.action_submit()
        with freeze_time('2027-01-13 12:00:00'):
            self.decision(proof, v)
            self.assertEqual(self.counts()['approved'], 1)
        with freeze_time('2027-01-14 12:00:00'):
            proof._release('Checked proof')
        self.assertEqual(self.counts()['released'], 1)
        board = self.service()
        self.assertEqual([m[1] for m in board.overview({})['metrics']], [72, 24, 2, 0, 100, 24, 1, 2])
        self.assertEqual(board.overview({'period': 'last'})['metrics'][6][1], 0)
        filters = dict(company_id=self.company_a.id, responsible_id=proof.responsible_id.id,
                       product_id=self.product.id, partner_id=self.customer_a.id, state='released',
                       designer_id=proof.designer_id.id)
        self.proof()
        data = board.overview(filters)
        self.assertEqual(data['total'], 1)
        self.assertEqual(sum(i['value'] for i in data['chart']), 1)
        self.assertNotIn('file_data', json.dumps(data))
        for item in data['cards'] + data['chart'] + data['production'] + data['quick']:
            action = board.drill(filters, item['key'])
            if 'value' in item:
                self.assertEqual(self.as_role(action['res_model']).search_count(action['domain']), item['value'])
        self.assertEqual(board.overview({})['total'], 2)
        with freeze_time('2027-01-15 12:00:00'):
            self.revision(proof)
            proof.action_submit()
            self.decision(proof, proof.current_version_id)
        metrics = board.overview({})['metrics']
        self.assertEqual([metrics[i][1] for i in (0, 2, 3, 6)], [36, 1, 50, 2])

    def test_dates_and_evidence(self):
        self.company_a.sudo().gt_artwork_timezone = 'Asia/Kolkata'
        with freeze_time('2027-01-15 12:00:00'):
            _, proof, version = self.linked(approved=False)
        with freeze_time('2027-01-20 18:29:59'):
            self.assertEqual(self.counts()['overdue'], 0)
        with freeze_time('2027-01-22 18:30:00'):
            self.env['gt.artwork.notification'].sudo().with_context(allowed_company_ids=self.company_a.ids)._process_proof(proof)
            counts = self.counts()
            self.assertEqual((counts['overdue'], counts['pending']), (1, 1))
            decision = self.decision(proof, version)
            self.assertEqual(self.counts()['overdue'], 0)
            filters = dict(period='custom', start='2027-01-23', end='2027-01-23')
            self.assertEqual(self.service().overview(filters)['metrics'][4][1], 0)
            self.env.cr.execute('UPDATE gt_artwork_approval SET deadline_snapshot=NULL WHERE id=%s', [decision.id])
            decision.invalidate_recordset()
            self.assertIsNone(self.service().overview(filters)['metrics'][4][1])

    def test_normal_production_and_revision(self):
        job, proof, version = self.bound()
        self.assertTrue(self.render('approval_certificate', proof.release_id.approval_id.ids, pdf=True).startswith(b'%PDF'))
        self.assertTrue(self.render('production_release', proof.release_id.ids, pdf=True).startswith(b'%PDF'))
        job.with_user(self.users['production'])._artwork_download()
        self.assertEqual(self.counts()['ready'], 1)
        self.assertNotIn('total', self.counts(role='production'))
        with self.assertRaises(AccessError):
            self.service('production').drill({}, 'total')
        self.revision(proof)
        counts = self.counts(role='production')
        self.assertEqual([counts[k] for k in ('holds', 'blocked', 'revision')], [1, 1, 1])
        proof.action_submit()
        self.decision(proof, proof.current_version_id)
        proof._release('Replacement checked')
        with self.assertRaises(UserError):
            job.with_user(self.users['production']).action_start()
        job._artwork_associate(proof, self.customer_a, 'Rebind replacement')
        job._artwork_hold_action('Checked replacement', resolve=True)
        self.finish(job)
        self.assertEqual(self.counts()['jobs'], 0)
        self.assertEqual(len(proof.release_ids), 2)

    def test_recorded_integrity(self):
        job, proof, version = self.bound()
        self.env['gt.artwork.event']._record_event(proof, 'file_integrity_failure', 'Synthetic incident', version)
        self.assertEqual(self.counts()['integrity'], 1)
        self.assertEqual(self.counts()['failure'], 1)
        version.with_user(self.users['manager']).action_verify_restored()
        self.assertEqual(self.counts()['integrity'], 0)
        self.corrupt(version)
        self.assertEqual(self.counts()['ready'], 1)
        with self.assertRaises(UserError):
            job.with_user(self.users['production']).action_start()

    def test_failed_and_retried(self):
        _, proof, version = self.linked()
        notification = self.env['gt.artwork.notification'].sudo().search([
            ('proof_id', '=', proof.id), ('notification_type', '=', 'artwork_approved')])
        with self.mock_mail_gateway(), self.mock_send_email_delivery_exception([notification.recipient_email_snapshot]):
            notification.mail_id.send()
        self.assertEqual(self.counts()['failed'], 1)
        self.assertGreaterEqual(self.counts()['activities'], 1)
        with freeze_time('2031-01-01'):
            notification.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).action_retry()
            with self.mock_mail_gateway():
                notification.mail_id.send()
        self.assertEqual(self.counts()['failed'], 0)
        self.assertEqual(len(proof.approval_ids), 1)
