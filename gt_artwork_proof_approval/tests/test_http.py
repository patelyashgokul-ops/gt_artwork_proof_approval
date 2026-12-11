from odoo.tests import tagged
from odoo.tests.common import HttpCase

from .common import ArtworkFixtures


@tagged('post_install', '-at_install')
class TestArtworkHTTP(ArtworkFixtures, HttpCase):
    def test_t34_binary_routes(self):
        proof = self.proof()
        version = self.upload(proof)
        path = f'/web/content?model=gt.artwork.version&id={version.id}&field=file_data&download=true'
        for role in ('manager', 'designer', 'user'):
            self.authenticate(self.users[role].login, self.users[role].login)
            response = self.url_open(path)
            self.assertEqual(response.status_code, 200, role)
            self.assertEqual(response.content, self.files['pdf'])
            token_response = self.url_open(path + '&access_token=forged')
            self.assertIn(token_response.status_code, (403, 404))
        for role in ('outsider', 'production', 'portal', 'manager_b'):
            self.authenticate(self.users[role].login, self.users[role].login)
            response = self.url_open(path)
            self.assertIn(response.status_code, (403, 404), role)
            self.assertNotEqual(response.content, self.files['pdf'])
            self.assertIn(self.url_open(path + '&access_token=forged').status_code, (403, 404))
            image_path = path.replace('/web/content?', '/web/image?')
            # /web/image intentionally returns a generic placeholder on denial.
            self.assertNotEqual(self.url_open(image_path).content, self.files['pdf'])
        self.authenticate(None, None)
        self.assertIn(self.url_open(path).status_code, (403, 404))
        self.assertIn(self.url_open(path + '&access_token=forged').status_code, (403, 404))
