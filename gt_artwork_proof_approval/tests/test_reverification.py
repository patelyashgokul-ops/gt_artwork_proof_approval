"""Additional adversarial checks added during the independent Phase 3 recheck."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from .test_production import ProductionFixtures


@tagged('post_install', '-at_install')
class TestPhase3Reverification(ProductionFixtures, TransactionCase):
    def test_product_configuration_context_requires_artwork_manager(self):
        product_manager = self.users['outsider']
        product_manager.write({'group_ids': [(4, self.env.ref('product.group_product_manager').id)]})
        model = self.env['product.template'].with_user(product_manager).with_context(allowed_company_ids=self.company_a.ids)
        for default in ({'default_gt_artwork_required': True}, {'default_gt_artwork_instructions': 'Unauthorized configuration'}):
            with self.assertRaises(AccessError):
                model.with_context(**default).create({'name': 'Synthetic context configuration'})

    def test_completed_move_cannot_be_attached_to_unapproved_job(self):
        original = self.mo(ordinary=True)
        self.finish(original)
        target = self.mo(self.sales())
        move = original.move_finished_ids
        self.assertEqual(move.state, 'done')
        with self.assertRaises((AccessError, UserError)):
            move.write({'production_id': target.id})
        self.assertEqual(move.production_id, original)
        self.assertEqual(target.qty_produced, 0)

    def test_picked_line_cannot_be_attached_to_unapproved_job(self):
        original = self.mo(ordinary=True)
        self.finish(original)
        target = self.mo(self.sales())
        line = original.move_finished_ids.move_line_ids
        self.assertTrue(line)
        self.assertTrue(line.picked)
        with self.assertRaises((AccessError, UserError)):
            line.write({'move_id': target.move_finished_ids.id})
        self.assertEqual(line.move_id.production_id, original)

    def test_started_workorder_cannot_be_attached_to_unapproved_job(self):
        target = self.mo(self.sales())
        original = self.mo(ordinary=True)
        center = self.env['mrp.workcenter'].with_company(self.company_a).create({
            'name': 'Synthetic reassignment check', 'company_id': self.company_a.id})
        workorder = self.as_role('mrp.workorder').create({'name': 'Synthetic ordinary operation',
            'production_id': original.id, 'workcenter_id': center.id})
        workorder.button_start()
        self.assertEqual(workorder.state, 'progress')
        with self.assertRaises((AccessError, UserError)):
            workorder.write({'production_id': target.id})
        self.assertEqual(workorder.production_id, original)
