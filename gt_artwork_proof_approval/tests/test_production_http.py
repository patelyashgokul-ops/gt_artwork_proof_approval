from odoo.tests import tagged
from odoo.tests.common import HttpCase
from .test_production import ProductionFixtures


@tagged('post_install', '-at_install')
class TestProductionHttp(ProductionFixtures, HttpCase):
    def test_exact_released_file_http(self):
        job, proof, version = self.bound()
        self.authenticate(self.users['production'].login, self.users['production'].login)
        result = self.url_open(f'/artwork/production/{job.id}/released')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.content, self.files['pdf'])
        self.assertIn('no-store', result.headers['Cache-Control'])
        self.assertEqual(result.headers['X-Content-Type-Options'], 'nosniff')

    def test_unauthorized_and_portal_http(self):
        job, proof, version = self.bound()
        for role in ('outsider', 'portal'):
            self.authenticate(self.users[role].login, self.users[role].login)
            self.assertEqual(self.url_open(f'/artwork/production/{job.id}/released').status_code, 404)

    def test_corrupted_http(self):
        job, proof, version = self.bound()
        self.corrupt(version)
        self.authenticate(self.users['production'].login, self.users['production'].login)
        result = self.url_open(f'/artwork/production/{job.id}/released')
        self.assertEqual(result.status_code, 404)
        self.assertNotIn(b'corrupt storage', result.content)

    def test_generic_binary_remains_forbidden(self):
        job, proof, version = self.bound()
        self.authenticate(self.users['production'].login, self.users['production'].login)
        result = self.url_open(f'/web/content/gt.artwork.version/{version.id}/file_data?download=1')
        self.assertIn(result.status_code, (403, 404))

    def test_rpc_execution_and_field_forgery(self):
        order = self.sales()
        job = self.mo(order)
        self.authenticate(self.users['production'].login, self.users['production'].login)
        for method, args in (
            ('action_start', [job.ids]),
            ('write', [job.ids, {'gt_artwork_required': False}]),
            ('write', [job.ids, {'state': 'done'}]),
        ):
            result = self.url_open('/web/dataset/call_kw', json={'jsonrpc': '2.0', 'id': 1, 'method': 'call',
                'params': {'model': 'mrp.production', 'method': method, 'args': args,
                    'kwargs': {'context': {'allowed_company_ids': self.company_a.ids, 'skip_artwork': True}}}})
            self.assertIn('error', result.json())
        self.assertEqual(job.state, 'confirmed')
