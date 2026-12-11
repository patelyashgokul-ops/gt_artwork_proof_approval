import io
from PIL import Image
from pypdf import PdfWriter
from odoo.tests.common import new_test_user
from odoo.tools import BinaryBytes

MODULE = 'gt_artwork_proof_approval.'


def samples():
    writer = PdfWriter()
    writer.add_blank_page(width=120, height=120)
    pdf = io.BytesIO()
    writer.write(pdf)
    result = {'pdf': pdf.getvalue()}
    for extension, fmt in [('png', 'PNG'), ('jpg', 'JPEG')]:
        stream = io.BytesIO()
        Image.new('RGB', (16, 16), (24, 80, 150)).save(stream, format=fmt)
        result[extension] = stream.getvalue()
    return result


class ArtworkFixtures:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env['res.company'].create({'name': 'Synthetic Artwork A'})
        cls.company_b = cls.env['res.company'].create({'name': 'Synthetic Artwork B'})
        cls.company_a.partner_id.email = 'artwork-a@example.test'
        cls.company_b.partner_id.email = 'artwork-b@example.test'
        cls.customer_a = cls.env['res.partner'].create({'name': 'Synthetic Customer A', 'is_company': True, 'company_id': cls.company_a.id})
        cls.customer_b = cls.env['res.partner'].create({'name': 'Synthetic Customer B', 'company_id': cls.company_b.id})
        cls.customer_other = cls.env['res.partner'].create({'name': 'Synthetic Other Customer', 'company_id': cls.company_a.id})
        cls.users = {}
        for role in ('user', 'designer', 'manager', 'production'):
            cls.users[role] = new_test_user(cls.env, context={'no_reset_password': True}, login='artwork_test_' + role,
                groups=MODULE + 'group_' + role,
                company_id=cls.company_a.id, company_ids=[(6, 0, [cls.company_a.id])])
        cls.users['outsider'] = new_test_user(cls.env, context={'no_reset_password': True}, login='artwork_test_outsider',
            company_id=cls.company_a.id, company_ids=[(6, 0, [cls.company_a.id])])
        cls.users['portal'] = new_test_user(cls.env, context={'no_reset_password': True}, login='artwork_test_portal', groups='base.group_portal',
            company_id=cls.company_a.id, company_ids=[(6, 0, [cls.company_a.id])])
        cls.users['portal'].partner_id.write({'parent_id': cls.customer_a.id, 'email': 'reviewer@example.test'})
        cls.users['public'] = cls.env.ref('base.public_user')
        cls.users['manager_b'] = new_test_user(cls.env, context={'no_reset_password': True}, login='artwork_test_manager_b',
            groups=MODULE + 'group_manager', company_id=cls.company_b.id,
            company_ids=[(6, 0, [cls.company_b.id])])
        # Sales access is granted explicitly, not implied by artwork groups.
        cls.users['manager'].write({'group_ids': [(4, cls.env.ref('sales_team.group_sale_salesman_all_leads').id)]})
        cls.product = cls.env['product.product'].create({'name': 'Synthetic Printed Carton', 'company_id': cls.company_a.id})
        cls.product_other = cls.env['product.product'].create({'name': 'Synthetic Other Carton', 'company_id': cls.company_a.id})
        cls.product_b = cls.env['product.product'].create({'name': 'Synthetic Carton B', 'company_id': cls.company_b.id})
        cls.order = cls.env['sale.order'].with_company(cls.company_a).create({
            'partner_id': cls.customer_a.id, 'company_id': cls.company_a.id, 'user_id': cls.users['manager'].id,
            'order_line': [(0, 0, {'product_id': cls.product.id, 'product_uom_qty': 1, 'price_unit': 10})],
        })
        cls.order_other = cls.env['sale.order'].with_company(cls.company_a).create({
            'partner_id': cls.customer_other.id, 'company_id': cls.company_a.id, 'user_id': cls.users['manager'].id})
        cls.order_b = cls.env['sale.order'].with_company(cls.company_b).create({
            'partner_id': cls.customer_b.id, 'company_id': cls.company_b.id, 'user_id': cls.users['manager_b'].id,
            'order_line': [(0, 0, {'product_id': cls.product_b.id, 'product_uom_qty': 1, 'price_unit': 10})],
        })
        cls.files = samples()

    def as_role(self, model, role='manager'):
        user = self.users[role]
        return self.env[model].with_user(user).with_context(allowed_company_ids=[user.company_id.id])

    def proof(self, **extra):
        return self.as_role('gt.artwork.proof').create(dict({
            'reviewer_partner_ids': [(6, 0, [self.users['portal'].partner_id.id])],
            'partner_id': self.customer_a.id, 'artwork_title': 'Synthetic packaging artwork',
            'responsible_id': self.users['user'].id, 'designer_id': self.users['designer'].id,
        }, **extra))

    def upload(self, proof, extension='pdf', **extra):
        return self.as_role('gt.artwork.version', 'designer').create(dict({
            'proof_id': proof.id, 'file_name': 'synthetic.' + extension,
            'file_data': BinaryBytes(self.files[extension]),
        }, **extra))
