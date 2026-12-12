from lxml import html

from odoo.tests import tagged
from odoo.tests.common import HttpCase

from .test_review import ReviewFixtures


@tagged('post_install', '-at_install')
class TestArtworkPortal(ReviewFixtures, HttpCase):
    def login_reviewer(self, user=None):
        user = user or self.users['portal']
        self.authenticate(user.login, user.login)

    def detail(self, proof):
        result = self.url_open(f'/my/artwork/{proof.id}')
        self.assertEqual(result.status_code, 200, result.text[:300])
        return result

    def post(self, proof, version, operation, **extra):
        page = self.detail(proof)
        token = html.fromstring(page.content).xpath('//input[@name="csrf_token"]/@value')[0]
        data = dict(csrf_token=token, version_id=version.id, cycle=proof.approval_cycle)
        data.update(extra)
        return self.url_open(f'/my/artwork/{proof.id}/{operation}', data=data, allow_redirects=False)

    def test_p2_t01_portal_list(self):
        proof, version = self.submitted()
        hidden = self.proof(artwork_title='PrivateOtherTitle', reviewer_partner_ids=[(6, 0, [self.sibling.partner_id.id])])
        self.upload(hidden)
        hidden.action_submit()
        self.authenticate(None, None)
        login = self.url_open('/web/login')
        token = html.fromstring(login.content).xpath('//input[@name="csrf_token"]/@value')[0]
        response = self.url_open('/web/login', data={'csrf_token': token,
            'login': self.users['portal'].login, 'password': self.users['portal'].login,
            'redirect': '/my/artwork'}, allow_redirects=False)
        self.assertIn(response.status_code, (302, 303))
        page = self.url_open('/my/artwork')
        self.assertEqual(page.status_code, 200)
        self.assertIn(proof.name, page.text)
        self.assertNotIn(hidden.name, page.text)
        self.assertNotIn('PrivateOtherTitle', page.text)
        self.assertIn('My Artwork Proofs', self.url_open('/my').text)
        counters = self.url_open('/my/counters', json={'jsonrpc': '2.0', 'method': 'call',
            'params': {'counters': {'artwork_count': 'client_category'}}, 'id': 1})
        self.assertEqual(counters.json()['result']['artwork_count'], 1)
        for filterby in ('all', 'in_review', 'changes_requested', 'approved', 'overdue', 'forged'):
            self.assertEqual(self.url_open('/my/artwork?filterby=' + filterby).status_code, 200)
        self.assertNotIn(hidden.name, self.url_open('/my/artwork?search=PrivateOtherTitle').text)

    def test_p2_t02_other_customer(self):
        proof, version = self.submitted()
        self.login_reviewer(self.other_portal)
        for path in (f'/my/artwork/{proof.id}', f'/my/artwork/{proof.id}/version/{version.id}',
                     f'/my/artwork/{proof.id}/download/{version.id}'):
            self.assertEqual(self.url_open(path).status_code, 404)

    def test_p2_t03_sibling_contact(self):
        proof, version = self.submitted()
        self.login_reviewer(self.sibling)
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}').status_code, 404)
        self.assertNotIn(proof.name, self.url_open('/my/artwork').text)
        proof.write({'reviewer_partner_ids': [(4, self.sibling.partner_id.id)]})
        self.detail(proof)

    def test_inactive_reviewer_session(self):
        proof, version = self.submitted()
        self.login_reviewer()
        self.detail(proof)
        self.users['portal'].write({'active': False})
        for path in (f'/my/artwork/{proof.id}', f'/my/artwork/{proof.id}/download/{version.id}'):
            response = self.url_open(path, allow_redirects=False)
            self.assertIn(response.status_code, (302, 303, 401, 403, 404))
            self.assertNotIn(proof.name, response.text)
            self.assertNotEqual(response.content, self.files['pdf'])

    def test_p2_t05_revoked_reviewer(self):
        proof, version = self.submitted()
        self.login_reviewer()
        self.detail(proof)
        proof.write({'reviewer_partner_ids': [(5,)]})
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}').status_code, 404)
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}/download/{version.id}').status_code, 404)

    def test_p2_t06_public(self):
        proof, version = self.submitted()
        self.authenticate(None, None)
        for path in ('/my/artwork', f'/my/artwork/{proof.id}', f'/my/artwork/{proof.id}/download/{version.id}'):
            response = self.url_open(path, allow_redirects=False)
            self.assertIn(response.status_code, (302, 303, 401, 403, 404))
            self.assertNotEqual(response.content, self.files['pdf'])

    def test_p2_t07_company_boundary(self):
        proof, version = self.submitted()
        # Authorization requires BOTH the exact contact AND company membership.
        self.users['portal'].write({'company_id': self.company_b.id, 'company_ids': [(6, 0, [self.company_b.id])]})
        self.login_reviewer()
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}').status_code, 404)
        self.assertNotIn(proof.name, self.url_open('/my/artwork').text)

    def test_p2_t08_enumeration(self):
        proof, version = self.submitted()
        self.login_reviewer(self.sibling)
        statuses = [self.url_open(f'/my/artwork/{ident}').status_code for ident in (proof.id, 2147483647)]
        self.assertEqual(statuses, [404, 404])

    def test_p2_t09_download_authorization(self):
        proof, version = self.submitted()
        self.login_reviewer(self.sibling)
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}/download/{version.id}').status_code, 404)
        self.login_reviewer()
        generic = f'/web/content?model=gt.artwork.version&id={version.id}&field=file_data'
        self.assertIn(self.url_open(generic).status_code, (403, 404))
        self.assertIn(self.url_open(generic + '&access_token=forged').status_code, (403, 404))

    def test_p2_t10_pdf(self):
        proof, version = self.submitted()
        self.login_reviewer()
        for endpoint in ('version', 'download'):
            response = self.url_open(f'/my/artwork/{proof.id}/{endpoint}/{version.id}')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content, self.files['pdf'])
            self.assertEqual(response.headers['Content-Type'], 'application/pdf')

    def test_p2_t11_images(self):
        self.login_reviewer()
        for extension in ('png', 'jpg'):
            proof, version = self.submitted(extension)
            response = self.url_open(f'/my/artwork/{proof.id}/version/{version.id}')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content, self.files[extension])
            self.assertEqual(response.headers['Content-Type'], 'image/png' if extension == 'png' else 'image/jpeg')
            self.assertTrue(html.fromstring(self.detail(proof).content).xpath('//img[@alt="Submitted artwork preview"]'))

    def test_p2_t12_headers(self):
        proof, version = self.submitted()
        self.login_reviewer()
        response = self.url_open(f'/my/artwork/{proof.id}/download/{version.id}')
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.assertIn('attachment;', response.headers['Content-Disposition'])
        self.assertIn('sandbox', response.headers['Content-Security-Policy'])
        self.assertNotIn('\n', response.headers['Content-Disposition'])
        doc = html.fromstring(self.detail(proof).content)
        self.assertTrue(doc.xpath('//iframe[@sandbox=""]'))

    def test_p2_t13_draft_hidden(self):
        proof, version = self.submitted()
        draft = self.upload(proof, file_name='hidden-new-draft.pdf', revision_notes='ConfidentialDraftNotes')
        self.login_reviewer()
        page = self.detail(proof)
        self.assertNotIn('hidden-new-draft.pdf', page.text)
        self.assertNotIn('ConfidentialDraftNotes', page.text)
        for endpoint in ('download', 'version'):
            self.assertEqual(self.url_open(f'/my/artwork/{proof.id}/{endpoint}/{draft.id}').status_code, 404)
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}/compare?left={version.id}&right={draft.id}').status_code, 404)

    def test_p2_t14_internal_comment_hidden(self):
        proof, version = self.submitted()
        self.as_role('gt.artwork.comment', 'designer').action_post_response(proof.id, version.id, 'Confidential employee note', internal=True)
        self.as_role('gt.artwork.comment', 'designer').action_post_response(proof.id, version.id, 'Customer visible response')
        self.login_reviewer()
        page = self.detail(proof)
        self.assertNotIn('Confidential employee note', page.text)
        self.assertIn('Customer visible response', page.text)

    def test_p2_t15_comparison(self):
        proof, first = self.submitted()
        second = self.upload(proof, 'png', revision_notes='Second submitted revision')
        proof.action_submit()
        self.login_reviewer()
        response = self.url_open(f'/my/artwork/{proof.id}/compare?left={first.id}&right={second.id}')
        self.assertEqual(response.status_code, 200)
        for value in (first.name, second.name, 'Second submitted revision', 'synthetic.png', 'synthetic.pdf'):
            self.assertIn(value, response.text)
        doc = html.fromstring(response.content)
        self.assertEqual(len(doc.xpath('//section[contains(@class,"col-12 col-md-6")]')), 2)

    def test_p2_t16_cross_proof_comparison(self):
        proof, first = self.submitted()
        other, second = self.submitted()
        self.login_reviewer()
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}/compare?left={first.id}&right={second.id}').status_code, 404)

    def test_p2_t19_xss(self):
        proof, version = self.submitted()
        self.login_reviewer()
        response = self.post(proof, version, 'comment', comment_text='<script>alert("artwork")</script>')
        self.assertEqual(response.status_code, 303)
        page = self.detail(proof)
        self.assertIn('&lt;script&gt;', page.text)
        self.assertNotIn('<script>alert("artwork")</script>', page.text)

    def test_p2_t20_forged_author(self):
        proof, version = self.submitted()
        self.login_reviewer()
        response = self.post(proof, version, 'comment', comment_text='Actual portal author',
            author_partner_id=self.customer_b.id, author_user_id=self.users['manager'].id,
            visibility='internal_only', company_id=self.company_b.id)
        self.assertEqual(response.status_code, 303)
        comment = proof.comment_ids
        self.assertEqual(comment.author_user_id, self.users['portal'])
        self.assertEqual(comment.author_partner_id, self.users['portal'].partner_id)
        self.assertEqual(comment.visibility, 'customer_visible')
        self.assertEqual(comment.company_id, self.company_a)

    def test_p2_t27_unauthorized_correction(self):
        proof, version = self.submitted()
        self.login_reviewer(self.sibling)
        page = self.url_open('/my/artwork')
        token = html.fromstring(page.content).xpath('//input[@name="csrf_token"]/@value')[0]
        response = self.url_open(f'/my/artwork/{proof.id}/request-changes', data={
            'csrf_token': token, 'version_id': version.id, 'cycle': 1, 'comment_text': 'Unauthorized'})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(proof.state, 'in_review')

    def test_p2_t50_csrf(self):
        proof, version = self.submitted()
        self.login_reviewer()
        for endpoint in ('comment', 'approve', 'request-changes'):
            for data in ({}, {'csrf_token': 'forged'}):
                response = self.url_open(f'/my/artwork/{proof.id}/{endpoint}', data=dict(
                    data, version_id=version.id, cycle=1, confirmation='yes', comment_text='CSRF attempt'))
                self.assertEqual(response.status_code, 400)
        self.assertFalse(proof.approval_ids)
        self.assertFalse(proof.comment_ids)

    def test_p2_t51_get_cannot_mutate(self):
        proof, version = self.submitted()
        self.login_reviewer()
        for endpoint in ('comment', 'request-changes'):
            response = self.url_open(f'/my/artwork/{proof.id}/{endpoint}?version_id={version.id}&cycle=1&confirmation=yes')
            self.assertIn(response.status_code, (404, 405))
        response = self.url_open(f'/my/artwork/{proof.id}/approve?version_id={version.id}&cycle=1&confirmation=yes')
        self.assertEqual(response.status_code, 200)
        doc = html.fromstring(response.content)
        checkbox = doc.xpath('//input[@name="confirmation"]')[0]
        self.assertIsNone(checkbox.get('checked'))
        self.assertEqual(proof.state, 'in_review')
        self.assertFalse(proof.approval_ids)

    def test_http_approval_and_correction(self):
        proof, version = self.submitted()
        self.login_reviewer()
        self.assertEqual(self.post(proof, version, 'approve').status_code, 409)
        self.assertEqual(self.post(proof, version, 'approve', confirmation='yes').status_code, 303)
        self.assertIn('Artwork approved.', self.detail(proof).text)
        other, second = self.submitted()
        self.assertEqual(self.post(other, second, 'request-changes', comment_text='Correction required').status_code, 303)
        self.assertEqual(other.state, 'changes_requested')

    def test_corrupted_approved_retrieval(self):
        proof, version = self.submitted()
        self.respond(proof, version)
        self.cr.execute('UPDATE gt_artwork_version SET file_checksum=%s WHERE id=%s', ['0' * 64, version.id])
        version.invalidate_recordset()
        self.login_reviewer()
        response = self.url_open(f'/my/artwork/{proof.id}/download/{version.id}')
        self.assertEqual(response.status_code, 409)
        self.assertNotEqual(response.content, self.files['pdf'])
        self.login_reviewer(self.users['manager'])
        generic = f'/web/content?model=gt.artwork.version&id={version.id}&field=file_data'
        self.assertEqual(self.url_open(generic).status_code, 404)
