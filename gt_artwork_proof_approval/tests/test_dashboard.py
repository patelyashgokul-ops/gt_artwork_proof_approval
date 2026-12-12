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
        self.assertNotIn(proof.id, board.drill({}, 'mine')['domain'][0][2])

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
        self.assertEqual(proof.release_id.version_id, v)
        self.assertEqual(len(proof.version_ids), 3)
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
        self.company_a.with_user(self.users['manager']).with_context(allowed_company_ids=self.company_a.ids).sudo().write({'gt_artwork_timezone': 'Asia/Kolkata'})
        with freeze_time('2027-01-15 12:00:00'):
            _, proof, version = self.linked(approved=False)
        with freeze_time('2027-01-20 18:29:59'):
            self.assertEqual(self.counts()['overdue'], 0)
        with freeze_time('2027-01-22 18:30:00'):
            self.env['gt.artwork.notification'].sudo().with_context(allowed_company_ids=self.company_a.ids)._process_proof(proof)
            notifications = self.as_role('gt.artwork.notification').search([('proof_id','=',proof.id)])
            self.assertIn('manager_escalation', notifications.mapped('notification_type'))
            self.assertIn('overdue_reminder', notifications.mapped('notification_type'))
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
        self.assertIn(job, self.as_role('mrp.production', 'production').search([('gt_recorded_integrity', '=', True)]))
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

    def test_volume_read_only(self):
        self.bound()
        self.mo()
        self.proof()
        self.as_role('gt.artwork.proof', 'manager_b').create({
            'partner_id': self.customer_b.id, 'artwork_title': 'Other company'})
        cr = self.env.cr
        self.env.flush_all()
        # Bulk synthetic data confined to this rollback-only test. Copy tiny file
        # metadata from a real submitted version without 3000 mail workflows.
        cr.execute('''INSERT INTO gt_artwork_proof
            (company_id, partner_id, designer_id, responsible_id, name, artwork_title, state,
             active, priority, version_counter, approval_cycle, submitted_once, write_date)
            SELECT %s, CASE WHEN n%%2=0 THEN %s ELSE %s END,
                CASE WHEN n%%3=0 THEN %s ELSE %s END, %s, 'P5-BENCH-'||n, 'Benchmark',
                'draft', true, '0', 3, 2, true, now() FROM generate_series(1,1000) n RETURNING id''',
            [self.company_a.id, self.customer_a.id, self.customer_other.id, self.users['designer'].id,
             self.users['manager'].id, self.users['manager'].id])
        ids = [row[0] for row in cr.fetchall()]
        cr.execute('''INSERT INTO gt_artwork_version
            (company_id,proof_id,version_number,name,file_name,file_data,file_mimetype,file_size,file_checksum,
             uploaded_by,uploaded_at,state,is_current)
            SELECT p.company_id,p.id,n,'V00'||n,v.file_name,v.file_data,v.file_mimetype,v.file_size,v.file_checksum,
                p.responsible_id,now(),CASE WHEN n=3 THEN 'draft' ELSE 'superseded' END,n=3
            FROM gt_artwork_proof p CROSS JOIN generate_series(1,3) n CROSS JOIN
                (SELECT * FROM gt_artwork_version WHERE company_id=%s LIMIT 1) v WHERE p.id=ANY(%s)''',
            [self.company_a.id, ids])
        self.assertEqual(cr.rowcount, 3000)
        cr.execute('''UPDATE gt_artwork_proof p SET current_version_id=v.id FROM gt_artwork_version v
                      WHERE p.id=ANY(%s) AND v.proof_id=p.id AND v.is_current''', [ids])
        cr.execute('''INSERT INTO gt_artwork_event
            (proof_id,company_id,event_type,event_datetime,user_id,description)
            SELECT id, company_id,'version_uploaded',now(),responsible_id,'Benchmark'
            FROM gt_artwork_proof CROSS JOIN generate_series(1,5) n WHERE id=ANY(%s)''', [ids])
        self.assertEqual(cr.rowcount, 5000)
        cr.execute('''INSERT INTO gt_artwork_notification
            (proof_id,company_id,name,approval_cycle,notification_type,scheduled_at,state,deduplication_key)
            SELECT id,company_id,'Benchmark',n,'review_invitation',now(),'sent','bench-'||id||'-'||n
            FROM gt_artwork_proof CROSS JOIN generate_series(1,2) n WHERE id=ANY(%s)''', [ids])
        self.assertEqual(cr.rowcount, 2000)
        self.env.invalidate_all()
        board = self.service()
        results = {}
        for label, args in [('initial', {}), ('refresh', {}), ('filtered', {'partner_id': self.customer_a.id}),
                            ('drill', {})]:
            count, start = cr.sql_log_count, perf_counter()
            value = board.drill(args, 'total') if label == 'drill' else board.overview(args)
            results[label] = [round((perf_counter() - start) * 1000, 1), cr.sql_log_count - count]
            if label == 'initial':
                self.assertEqual(value['total'], 1002)
                self.assertLessEqual(len(value['feed']), 10)
                self.assertLessEqual(len(value['problems']), 31)
            if label == 'drill':
                self.assertEqual(len(value['domain'][0][2]), 1002)
        logging.getLogger(__name__).info('P5 benchmark milliseconds / SQL queries %s', results)
        self.assertLess(results['initial'][1], 300)
        self.assertLess(results['refresh'][1], 100)
        self.assertEqual(self.env['gt.artwork.event'].search_count([('proof_id', 'in', ids)]), 5000)

    def test_ui_and_ordinary_order(self):
        from lxml import etree
        from .common import MODULE
        for role in ('manager', 'user', 'designer', 'production'):
            service = self.service(role)
            self.assertIn(service.env.ref(MODULE + 'menu_dashboard').id,
                          service.env['ir.ui.menu']._visible_menu_ids())
            if role == 'production':
                continue
            proof = self.as_role('gt.artwork.proof', role)
            arch = etree.fromstring(proof.get_view(view_type='search')['arch'])
            self.assertTrue({'my_artwork', 'overdue', 'approved', 'released', 'changes', 'archived'}
                            <= set(arch.xpath('//filter/@name')))
            for kind in ('form', 'list'):
                self.assertIn('review_deadline', proof.get_view(view_type=kind)['arch'])
        order = self.as_role('sale.order').create({'partner_id': self.customer_a.id,
            'order_line': [(0, 0, {'product_id': self.product_other.id, 'price_unit': 19,
                                   'product_uom_qty': 2, 'discount': 10})]})
        order.action_confirm()
        self.assertAlmostEqual(order.amount_untaxed, 34.2, places=2)
        self.assertFalse(order.order_line.gt_artwork_required)
        job = self.mo(ordinary=True)
        self.finish(job)
        self.assertFalse(job.gt_artwork_binding_id)
        self.assertEqual(self.counts()['jobs'], 0)

    def test_wrong_binding(self):
        order, proof, old = self.linked(approved=False)
        self.decision(proof, old, 'changes_requested', 'Incorrect logo')
        version = self.upload(proof, revision_notes='Updated logo')
        proof.action_submit()
        self.decision(proof, version)
        proof._release('Checked')
        job = self.mo(order)
        job._artwork_associate(proof, self.customer_a, 'Approved job')
        binding = job.gt_artwork_binding_id.sudo()
        self.env.cr.execute('UPDATE gt_artwork_production_binding SET version_id=%s WHERE id=%s', [old.id, binding.id])
        binding.invalidate_recordset()
        before = job.move_finished_ids.mapped('quantity')
        with self.assertRaises(UserError):
            job.button_mark_done()
        self.assertEqual(job.move_finished_ids.mapped('quantity'), before)
        self.assertEqual(self.counts()['blocked'], 1)
        self.assertIn('binding', self.service().overview({})['blocked'][0]['advice'])

    def test_filters_and_direct_security(self):
        job, proof, version = self.bound()
        self.assertIn(str(version.id), version.action_preview_artwork()['url'])
        for role in ('production', 'outsider', 'portal', 'public'):
            with self.assertRaises(AccessError):
                version.with_user(self.users[role]).action_preview_artwork()
        for role in ('user', 'designer', 'manager_b'):
            with self.assertRaises(AccessError):
                self.service(role).drill({}, 'jobs')
        for key, value in [('partner_id', self.customer_a.id), ('product_id', self.product.id),
                           ('designer_id', self.users['designer'].id), ('responsible_id', proof.responsible_id.id),
                           ('state', 'released'), ('company_id', self.company_a.id)]:
            self.assertEqual(self.counts({key: value})['total'], 1)
            self.assertEqual(self.counts({key: value})['ready'], 1)
        with self.assertRaises(AccessError):
            self.service().drill({'company_id': self.company_b.id}, 'total')
        with self.assertRaises(AccessError):
            self.service().with_context(allowed_company_ids=self.company_b.ids).overview({})
        self.assertEqual(self.counts({'period': 'quarter'})['total'], 1)
        self.assertEqual(self.counts({'period': 'week'})['total'], 1)
        self.assertEqual(self.service().overview({})['customers'][0]['cells'][6], 100)
        self.assertEqual(self.service().overview({})['designers'][0]['cells'][0], 1)
        for key in ('approved', 'released', 'pending', 'changes', 'failed', 'activities', 'mine', 'blocked'):
            self.assertTrue(self.service().drill({}, key)['views'])

    def test_order_to_completed_binding(self):
        from unittest.mock import patch
        order, proof, version = self.linked(approved=False)
        order.action_confirm()
        evidence = self.decision(proof, version)
        self.assertIn(proof.name, evidence.display_name)
        self.assertTrue(self.render('approval_certificate', evidence.ids, pdf=True).startswith(b'%PDF'))
        release = proof._release('Checked approved file')
        self.assertTrue(self.render('production_release', release.ids, pdf=True).startswith(b'%PDF'))
        job = self.mo(order)
        job._artwork_associate(proof, self.customer_a, 'Verified sales demand')
        self.assertEqual(job.with_user(self.users['production'])._artwork_download(), version)
        before = (proof.write_date, job.write_date, proof.event_ids.ids, proof.approval_ids.ids)
        self.env.invalidate_all()
        # No binary descriptor access is allowed even when the ORM cache is cold.
        field_type = type(version._fields['file_data'])
        original = field_type.__get__

        def guard(field, record, owner=None):
            if field.name == 'file_data' and record is not None and record._name == 'gt.artwork.version':
                raise AssertionError('Dashboard accessed private artwork bytes')
            return original(field, record, owner)

        with patch.object(field_type, '__get__', guard):
            self.assertEqual(self.counts()['ready'], 1)
            self.assertEqual(self.service().drill({}, 'ready')['domain'][0][2], job.ids)
        self.assertEqual(before, (proof.write_date, job.write_date, proof.event_ids.ids, proof.approval_ids.ids))
        self.finish(job)
        self.assertEqual(job.gt_artwork_binding_id.version_id, version)
        self.assertEqual(self.counts()['ready'], 0)
        self.assertEqual(self.counts()['released'], 1)
        self.assertTrue({'artwork_approved', 'release_created', 'manufacturing_artwork_bound',
                         'released_artwork_downloaded'} <= set(proof.event_ids.mapped('event_type')))

    def test_revision_chain_and_period(self):
        with freeze_time('2027-02-26 11:00:00'):
            order, proof, first = self.linked(approved=False)
            for number in (2, 3):
                self.decision(proof, proof.current_version_id, 'changes_requested', 'Correct the lettering')
                self.upload(proof, revision_notes='Correction %d' % number)
                proof.action_submit()
        with freeze_time('2027-03-01 11:00:00'):
            self.decision(proof, proof.current_version_id)
            release = proof._release('Third version checked')
            job = self.mo(order)
            job._artwork_associate(proof, self.customer_a, 'Checked V003')
            self.assertEqual(job.gt_artwork_version_id.version_number, 3)
            self.assertEqual(self.service().overview({})['metrics'][0][1], 72)
            self.assertEqual(self.service().overview({'period': 'last'})['metrics'][7][1], 2)
            for old in proof.version_ids - proof.current_version_id:
                self.assertNotEqual(release.version_id, old)
                self.assertIn(old.state, ('changes_requested', 'superseded'))
                binding = job.gt_artwork_binding_id
                self.env.cr.execute('UPDATE gt_artwork_production_binding SET version_id=%s WHERE id=%s', [old.id, binding.id])
                binding.invalidate_recordset()
                with self.assertRaises(UserError):
                    job.action_start()
                self.assertEqual(self.counts()['blocked'], 1)
