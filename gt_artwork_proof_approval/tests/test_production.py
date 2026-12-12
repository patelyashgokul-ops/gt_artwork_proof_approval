"""Phase 3 business flows through real Sales/MRP models; synthetic files only."""
from unittest.mock import patch

from lxml import etree
from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import BinaryBytes

from .common import ArtworkFixtures, MODULE


class ProductionFixtures(ArtworkFixtures):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for role in ('manager', 'production'):
            cls.users[role].write({'group_ids': [Command.link(cls.env.ref('mrp.group_mrp_user').id)]})
        cls.users['manager'].write({'group_ids': [Command.link(cls.env.ref('product.group_product_manager').id)]})
        cls.product.with_user(cls.users['manager']).write({'gt_artwork_required': True, 'gt_artwork_instructions': 'Synthetic print brief'})
        cls.bom = cls.env['mrp.bom'].with_company(cls.company_a).create({
            'product_tmpl_id': cls.product.product_tmpl_id.id, 'product_qty': 1,
            'company_id': cls.company_a.id, 'type': 'normal'})
        cls.bom_other = cls.env['mrp.bom'].with_company(cls.company_a).create({
            'product_tmpl_id': cls.product_other.product_tmpl_id.id, 'product_qty': 1,
            'company_id': cls.company_a.id, 'type': 'normal'})

    def sales(self, qty=1):
        return self.as_role('sale.order').create({'partner_id': self.customer_a.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': qty,
                                           'price_unit': 17, 'discount': 10})]})

    def linked(self, approved=True, released=False, qty=1):
        order = self.sales(qty)
        order.action_create_artwork_proofs()
        proof = order.order_line.gt_artwork_proof_id
        proof.write({'designer_id': self.users['designer'].id,
                     'reviewer_partner_ids': [Command.set(self.users['portal'].partner_id.ids)]})
        version = self.upload(proof)
        proof.action_submit()
        if approved:
            self.decision(proof, version)
        if released:
            proof._release('Approved synthetic production run')
        return order, proof, version

    def decision(self, proof, version, operation='approved', text=''):
        return self.as_role('gt.artwork.proof', 'portal')._customer_response(
            proof.id, version.id, proof.approval_cycle, operation, text=text, confirmed=True)

    def mo(self, order=None, ordinary=False, qty=1):
        values = {'product_id': (self.product_other if ordinary else self.product).id,
                  'product_qty': qty, 'bom_id': (self.bom_other if ordinary else self.bom).id}
        if order:
            values['sale_line_id'] = order.order_line.id
        job = self.as_role('mrp.production').create(values)
        job.action_confirm()
        return job

    def bound(self, qty=1):
        order, proof, version = self.linked(released=True, qty=qty)
        job = self.mo(order, qty=qty)
        job._artwork_associate(proof, self.customer_a, 'Reviewed exact customer and product')
        return job, proof, version

    def finish(self, job):
        production = job.with_user(self.users['production'])
        production.action_start()
        production.write({'qty_producing': job.product_qty})
        production.button_mark_done()
        self.assertEqual(job.state, 'done')

    def revision(self, proof):
        return proof._request_revision('Customer specification changed', 'replacement.png',
            BinaryBytes(self.files['png']), 'Replacement artwork', confirmed=True)

    def corrupt(self, version):
        self.env.cr.execute('UPDATE gt_artwork_version SET file_data=%s WHERE id=%s',
                            [BinaryBytes(b'corrupt storage').to_base64(), version.id])
        version.invalidate_recordset()


@tagged('post_install', '-at_install')
class TestArtworkProduction(ProductionFixtures, TransactionCase):
    def test_p3_t01_product_configuration(self):
        self.assertTrue(self.product.gt_artwork_required)
        with self.assertRaises(AccessError):
            self.product.with_user(self.users['production']).write({'gt_artwork_required': False})

    def test_p3_t02_ordinary_product(self):
        self.assertFalse(self.product_other.gt_artwork_required)
        self.assertFalse(self.mo(ordinary=True).gt_artwork_required)

    def test_p3_t03_requirement_capture(self):
        order = self.sales()
        self.assertTrue(order.order_line.gt_artwork_required)
        self.assertFalse(order.order_line.gt_artwork_requirement_locked)

    def test_p3_t04_confirmed_protection(self):
        order = self.sales()
        order.action_confirm()
        self.assertTrue(order.order_line.gt_artwork_requirement_locked)
        with self.assertRaises(UserError):
            order.order_line.write({'gt_artwork_required': False})

    def test_p3_t05_product_change_preserves_requirement(self):
        order = self.sales()
        order.action_confirm()
        self.product.with_user(self.users['manager']).write({'gt_artwork_required': False})
        self.assertTrue(order.order_line.gt_artwork_required)

    def test_p3_t06_sales_creation(self):
        order = self.sales()
        order.action_create_artwork_proofs()
        proof = order.order_line.gt_artwork_proof_id
        self.assertEqual(proof.sale_order_id, order)
        self.assertEqual(proof.partner_id, order.partner_id)
        self.assertEqual(proof.product_id, self.product)
        self.assertEqual(proof.artwork_description, 'Synthetic print brief')
        self.assertEqual(proof.state, 'draft')

    def test_p3_t07_batch_creation(self):
        order = self.sales()
        order.write({'order_line': [Command.create({'product_id': self.product.id})]})
        order.action_create_artwork_proofs()
        self.assertEqual(len(order.order_line.gt_artwork_proof_id), 2)
        order.action_create_artwork_proofs()
        self.assertEqual(order.gt_artwork_proof_count, 2)

    def test_p3_t08_duplicate_proof(self):
        order = self.sales()
        order.action_create_artwork_proofs()
        with self.assertRaises(UserError):
            self.proof(sale_order_line_id=order.order_line.id)

    def test_p3_t10_customer_mismatch(self):
        order = self.sales()
        with self.assertRaises(ValidationError):
            self.proof(sale_order_line_id=order.order_line.id, partner_id=self.customer_other.id)

    def test_p3_t11_product_mismatch(self):
        with self.assertRaises(ValidationError):
            self.proof(sale_order_line_id=self.sales().order_line.id, product_id=self.product_other.id)

    def test_p3_t12_company_mismatch(self):
        with self.assertRaises((AccessError, ValidationError)):
            self.proof(sale_order_line_id=self.order_b.order_line.id, company_id=self.company_a.id)

    def test_p3_t13_order_copy(self):
        order, proof, version = self.linked(released=True)
        duplicate = order.copy()
        self.assertFalse(duplicate.order_line.gt_artwork_proof_id)
        self.assertFalse(duplicate.order_line.gt_artwork_requirement_locked)
        self.assertTrue(duplicate.order_line.gt_artwork_required)

    def test_p3_t14_identity_changes(self):
        order, proof, version = self.linked()
        for values in ({'product_id': self.product_other.id}, {'gt_artwork_proof_id': False}):
            with self.assertRaises((AccessError, UserError)):
                order.order_line.write(values)
        with self.assertRaises(UserError):
            order.write({'partner_id': self.customer_other.id})
        order.order_line.write({'product_uom_qty': 4})
        self.assertEqual(proof.approved_version_id, version)
        with self.assertRaises(UserError):
            order.order_line.unlink()

    def test_p3_t15_sales_calculations(self):
        order = self.sales(qty=3)
        subtotal = order.amount_untaxed
        order.action_create_artwork_proofs()
        self.assertEqual(order.amount_untaxed, subtotal)
        self.assertAlmostEqual(subtotal, 45.9, places=2)

    def test_p3_t16_release_before_approval(self):
        order, proof, version = self.linked(approved=False)
        with self.assertRaises(UserError):
            proof._release('Too early')
        self.assertFalse(proof.release_ids)

    def test_p3_t17_authorized_release(self):
        order, proof, version = self.linked(released=True)
        self.assertEqual(proof.state, 'released')
        self.assertTrue(order.order_line.gt_artwork_production_ready)

    def test_p3_t18_unauthorized_release(self):
        order, proof, version = self.linked()
        for role in ('user', 'designer', 'production', 'portal'):
            with self.assertRaises(AccessError):
                proof.with_user(self.users[role])._release('Unauthorized')

    def test_p3_t19_snapshots(self):
        order, proof, version = self.linked(released=True)
        release = proof.release_id
        self.assertEqual(release.version_id, version)
        self.assertEqual(release.sale_order_line_id, order.order_line)
        self.assertEqual(release.approval_datetime_snapshot, proof.approval_ids.decision_datetime)
        self.assertEqual(release.released_by, self.users['manager'])
        self.assertEqual(release.customer_name_snapshot, self.customer_a.name)

    def test_p3_t20_checksum_matching(self):
        job, proof, version = self.bound()
        self.assertEqual(version.file_checksum, proof.approval_ids.file_checksum_snapshot)
        self.assertEqual(version.file_checksum, proof.release_id.file_checksum_snapshot)
        self.assertEqual(version.file_checksum, job.gt_artwork_binding_id.sudo().file_checksum_snapshot)

    def test_p3_t21_corrupt_release(self):
        order, proof, version = self.linked()
        self.corrupt(version)
        with self.assertRaises(UserError):
            proof._release('Corrupted')
        self.assertFalse(proof.release_ids)

    def test_p3_t22_duplicate_release(self):
        order, proof, version = self.linked(released=True)
        original = proof.release_id
        self.assertEqual(proof._release('Retry'), original)
        self.assertEqual(len(proof.release_ids), 1)

    def test_p3_t24_release_modification(self):
        order, proof, version = self.linked(released=True)
        with self.assertRaises(AccessError):
            proof.release_id.write({'release_note': 'Forged'})

    def test_p3_t25_release_deletion(self):
        order, proof, version = self.linked(released=True)
        with self.assertRaises(AccessError):
            proof.release_id.unlink()

    def test_p3_t26_sales_manufacturing_source(self):
        order, proof, version = self.linked(released=True)
        job = self.mo(order)
        self.assertEqual(job._artwork_sources(), order.order_line)
        self.assertEqual(job.gt_artwork_proof_id, proof)
        self.assertTrue(job._artwork_result()['ready'])

    def test_p3_t27_missing_proof(self):
        job = self.mo(self.sales())
        with self.assertRaises(UserError):
            job.action_start()
        self.assertEqual(job.state, 'confirmed')

    def test_p3_t28_pending_approval(self):
        order, proof, version = self.linked(approved=False)
        job = self.mo(order)
        with self.assertRaises(UserError):
            job.action_start()

    def test_p3_t29_changes_requested(self):
        order, proof, version = self.linked(approved=False)
        self.decision(proof, version, 'changes_requested', 'Change text')
        job = self.mo(order)
        self.assertEqual(job._artwork_result()['code'], 'changes_requested')
        with self.assertRaises(UserError):
            job.action_start()

    def test_p3_t30_unreleased(self):
        order, proof, version = self.linked()
        job = self.mo(order)
        self.assertEqual(job._artwork_result()['code'], 'release_missing')
        with self.assertRaises(UserError):
            job.action_start()

    def test_p3_t31_released_execution(self):
        job, proof, version = self.bound()
        job.with_user(self.users['production']).action_start()
        self.assertEqual(job.state, 'progress')
        self.assertEqual(job.gt_artwork_binding_id.sudo().version_id, version)

    def test_p3_t32_old_version(self):
        job, proof, version = self.bound()
        self.revision(proof)
        replacement = proof.current_version_id
        proof.action_submit()
        self.decision(proof, replacement)
        proof._release('New release')
        with self.assertRaises(UserError):
            job.action_start()
        self.assertEqual(job.gt_artwork_binding_id.sudo().version_id, version)

    def test_p3_t33_revoked_release(self):
        job, proof, version = self.bound()
        old = proof.release_id
        self.revision(proof)
        self.assertFalse(old.effective)
        with self.assertRaises(UserError):
            job.action_start()

    def test_p3_t34_execution_corruption(self):
        job, proof, version = self.bound()
        self.corrupt(version)
        with self.assertRaises(UserError):
            job.action_start()
        self.assertEqual(job.state, 'confirmed')

    def test_p3_t35_product_gate(self):
        order, proof, version = self.linked(released=True)
        job = self.mo(ordinary=True)
        with self.assertRaises(UserError):
            job._artwork_associate(proof, self.customer_a, 'Wrong product')

    def test_p3_t36_company_gate(self):
        job, proof, version = self.bound()
        with self.assertRaises((AccessError, UserError)):
            job.with_user(self.users['manager_b'])._artwork_associate(proof, self.customer_a, 'Wrong company')

    def test_p3_t37_customer_gate(self):
        order, proof, version = self.linked(released=True)
        job = self.mo()
        with self.assertRaises(UserError):
            job._artwork_associate(proof, self.customer_other, 'Wrong customer')

    def workorder(self, released=False):
        center = self.env['mrp.workcenter'].with_company(self.company_a).create({'name': 'Synthetic Print Center', 'company_id': self.company_a.id})
        self.env['mrp.routing.workcenter'].create({'name': 'Synthetic Print', 'bom_id': self.bom.id, 'workcenter_id': center.id, 'time_cycle': 1})
        order, proof, version = self.linked(released=released)
        job = self.mo(order)
        self.assertTrue(job.workorder_ids)
        return job, proof, version

    def test_p3_t38_workorder_start(self):
        job, proof, version = self.workorder()
        with self.assertRaises(UserError):
            job.workorder_ids.button_start()
        proof._release('Ready for work')
        job.workorder_ids.button_start()
        self.assertEqual(job.workorder_ids.state, 'progress')

    def test_p3_t39_workorder_finish(self):
        job, proof, version = self.workorder()
        with self.assertRaises(UserError):
            job.workorder_ids.button_finish()
        proof._release('Ready for finishing')
        job.workorder_ids.button_start()
        job.workorder_ids.button_finish()
        self.assertEqual(job.workorder_ids.state, 'done')

    def test_p3_t40_manufacturing_completion(self):
        order, proof, version = self.linked()
        job = self.mo(order)
        with self.assertRaises(UserError):
            job.button_mark_done()
        proof._release('Ready to complete')
        self.finish(job)

    def test_p3_t41_component_consumption(self):
        self.env['mrp.bom.line'].create({'bom_id': self.bom.id, 'product_id': self.product_other.id, 'product_qty': 1})
        job = self.mo(self.sales())
        self.assertTrue(job.move_raw_ids)
        with self.assertRaises(UserError):
            job.move_raw_ids.write({'picked': True})
        with self.assertRaises(UserError):
            job.move_raw_ids._action_done()
        self.assertFalse(any(job.move_raw_ids.mapped('picked')))

    def test_p3_t42_requirement_removal(self):
        job = self.mo(self.sales())
        with self.assertRaises(AccessError):
            job.write({'gt_artwork_required': False})

    def test_p3_t43_orm_execution(self):
        job = self.mo(self.sales())
        for values in ({'state': 'done'}, {'state': 'progress'}, {'qty_producing': 1}, {'gt_artwork_proof_id': False}):
            with self.assertRaises((AccessError, UserError)):
                job.write(values)
        self.assertEqual(job.state, 'confirmed')

    def test_p3_t44_context_forgery(self):
        job = self.mo(self.sales())
        with self.assertRaises(UserError):
            job.with_context(skip_artwork=True, bypass_artwork=True, force=True, sudo=True).action_start()

    def test_p3_t45_binding_immutability(self):
        job, proof, version = self.bound()
        binding = job.gt_artwork_binding_id.sudo()
        for operation in (lambda: binding.write({'file_checksum_snapshot': 'forged'}), binding.unlink, binding.copy):
            with self.assertRaises(AccessError):
                operation()

    def test_p3_t46_ordinary_manufacturing(self):
        job = self.mo(ordinary=True)
        self.finish(job)
        self.assertFalse(job.gt_artwork_binding_id)

    def test_p3_t47_ambiguous_demand(self):
        order, proof, version = self.linked(released=True)
        other = self.sales()
        job = self.mo(order)
        move = self.env['stock.move'].with_company(self.company_a).create({
            'product_id': self.product.id, 'product_uom_qty': 1, 'uom_id': self.product.uom_id.id,
            'location_id': job.location_dest_id.id, 'location_dest_id': self.env.ref('stock.stock_location_customers').id,
            'sale_line_id': other.order_line.id, 'company_id': self.company_a.id})
        job.write({'move_dest_ids': [Command.link(move.id)]})
        self.assertEqual(job._artwork_result()['code'], 'source_ambiguous')
        with self.assertRaises(UserError):
            job.action_start()

    def test_p3_t48_manual_association(self):
        order, proof, version = self.linked(released=True)
        job = self.mo()
        with self.assertRaises(AccessError):
            job.with_user(self.users['production'])._artwork_associate(proof, self.customer_a, 'Unauthorized')
        job._artwork_associate(proof, self.customer_a, 'Exact intended customer')
        self.assertTrue(job._artwork_result()['ready'])

    def test_p3_t49_released_revision(self):
        job, proof, version = self.bound()
        self.revision(proof)
        self.assertEqual(proof.state, 'draft')
        self.assertEqual(proof.last_approved_version_id, version)
        self.assertFalse(proof.approved_version_id)

    def test_p3_t50_unstarted_hold(self):
        job, proof, version = self.bound()
        self.revision(proof)
        self.assertTrue(job._artwork_open_holds())

    def test_p3_t51_active_revision_conflict(self):
        job, proof, version = self.bound()
        job.action_start()
        with self.assertRaises(UserError):
            self.revision(proof)
        self.assertTrue(proof.release_id.effective)

    def test_p3_t52_partial_revision_conflict(self):
        job, proof, version = self.bound(qty=2)
        job.write({'qty_producing': 1})
        job.set_qty_producing()
        job.move_finished_ids.picked = True
        job.move_finished_ids._action_done(cancel_backorder=True)
        self.assertEqual(job.qty_produced, 1)
        with self.assertRaises(UserError):
            self.revision(proof)

    def test_p3_t53_completed_history(self):
        job, proof, version = self.bound()
        self.finish(job)
        binding = job.gt_artwork_binding_id
        self.revision(proof)
        self.assertEqual(job.gt_artwork_binding_id, binding)
        self.assertEqual(job.with_user(self.users['production'])._artwork_download(), version.sudo())

    def test_p3_t54_cancelled_history(self):
        job, proof, version = self.bound()
        job.action_cancel()
        binding = job.gt_artwork_binding_id
        self.revision(proof)
        self.assertEqual(job.gt_artwork_binding_id, binding)
        self.assertEqual(job.state, 'cancel')

    def test_p3_t55_hold_creation(self):
        job, proof, version = self.bound()
        job._artwork_hold_action('Print setup investigation')
        self.assertEqual(job._artwork_open_holds().held_by, self.users['manager'])

    def test_p3_t56_hold_blocks(self):
        job, proof, version = self.bound()
        job._artwork_hold_action('Investigation')
        with self.assertRaises(UserError):
            job.action_start()

    def test_p3_t57_invalid_resolution(self):
        job, proof, version = self.bound()
        self.revision(proof)
        with self.assertRaises(UserError):
            job._artwork_hold_action('Cannot resolve without approval', resolve=True)
        self.assertTrue(job._artwork_open_holds())

    def test_p3_t58_hold_resolution(self):
        job, proof, version = self.bound()
        job._artwork_hold_action('Temporary setup pause')
        job._artwork_hold_action('Setup verified', resolve=True)
        self.assertFalse(job._artwork_open_holds())
        job.action_start()
        job._artwork_hold_action('Active job pause')
        job._artwork_hold_action('Original artwork still valid', resolve=True)

    def test_p3_t59_fresh_customer_approval(self):
        job, proof, version = self.bound()
        self.revision(proof)
        proof.action_submit()
        with self.assertRaises(UserError):
            proof._release('Cannot reuse earlier approval')
        self.assertEqual(proof.approval_cycle, 2)

    def test_p3_t60_controlled_rebinding(self):
        job, proof, version = self.bound()
        old = job.gt_artwork_binding_id
        self.revision(proof)
        proof.action_submit()
        self.decision(proof, proof.current_version_id)
        proof._release('Release replacement artwork')
        job._artwork_associate(proof, self.customer_a, 'Reviewed changed artwork')
        job._artwork_hold_action('New release and binding verified', resolve=True)
        job.action_start()
        self.assertNotEqual(job.gt_artwork_binding_id, old)
        self.assertEqual(len(job.gt_artwork_binding_ids), 2)

    def test_p3_t62_backorder_propagation(self):
        job, proof, version = self.bound(qty=2)
        job.write({'qty_producing': 1})
        result = job._split_productions({job: [1, 1]})
        child = result - job
        self.assertEqual(child.sale_line_id, job.sale_line_id)
        self.assertTrue(child.gt_artwork_required)
        self.assertEqual(child.gt_artwork_binding_id.sudo().release_id, proof.release_id)

    def test_p3_t63_split_history(self):
        job, proof, version = self.bound(qty=2)
        binding = job.gt_artwork_binding_id
        result = job._split_productions({job: [1, 1]})
        self.assertEqual(job.gt_artwork_binding_id, binding)
        self.assertEqual(len(result), 2)
        self.assertEqual(len(proof.release_ids), 1)

    def test_p3_t64_invalid_backorder(self):
        job, proof, version = self.bound(qty=2)
        self.revision(proof)
        result = job._split_productions({job: [1, 1]})
        child = result - job
        self.assertTrue(child._artwork_open_holds())
        with self.assertRaises(UserError):
            child.action_start()

    def test_p3_t65_authorized_download(self):
        job, proof, version = self.bound()
        result = job.with_user(self.users['production'])._artwork_download()
        self.assertEqual(result.id, version.id)
        self.assertTrue(result.file_data)

    def test_p3_t66_unauthorized_download(self):
        job, proof, version = self.bound()
        for role in ('outsider', 'designer', 'user'):
            with self.assertRaises(AccessError):
                job.with_user(self.users[role])._artwork_download()

    def test_p3_t67_draft_visibility(self):
        proof = self.proof()
        version = self.upload(proof)
        with self.assertRaises(AccessError):
            version.with_user(self.users['production']).read(['file_data'])
        with self.assertRaises(AccessError):
            proof.with_user(self.users['production']).read(['artwork_title'])

    def test_p3_t68_cross_company_download(self):
        job, proof, version = self.bound()
        self.users['manager_b'].write({'group_ids': [Command.link(self.env.ref(MODULE + 'group_production').id), Command.link(self.env.ref('mrp.group_mrp_user').id)]})
        with self.assertRaises(AccessError):
            job.with_user(self.users['manager_b']).with_context(allowed_company_ids=[self.company_b.id])._artwork_download()

    def test_p3_t69_portal_access(self):
        job, proof, version = self.bound()
        with self.assertRaises(AccessError):
            job.with_user(self.users['portal'])._artwork_download()
        with self.assertRaises(AccessError):
            job.with_user(self.users['portal']).read(['name'])

    def test_p3_t70_audit(self):
        job, proof, version = self.bound()
        event = proof.event_ids.filtered(lambda e: e.event_type == 'manufacturing_artwork_bound')
        self.assertEqual(event.production_id, job)
        self.assertEqual(event.release_id, proof.release_id)
        self.assertEqual(event.user_id, self.users['manager'])
        with self.assertRaises(AccessError):
            event.write({'description': 'Changed'})

    def test_p3_t71_rollback(self):
        job, proof, version = self.bound()
        before = proof.release_id
        with self.assertRaises(ValidationError):
            proof._request_revision('Atomic malformed revision', 'bad.png', BinaryBytes(b'not png'), 'Replacement', confirmed=True)
        self.assertEqual(proof.state, 'released')
        self.assertTrue(before.effective)
        self.assertFalse(job._artwork_open_holds())

    def test_p3_t72_prior_approval_regression(self):
        order, proof, version = self.linked(released=True)
        with self.assertRaises((AccessError, UserError)):
            version.write({'file_name': 'replacement.pdf'})
        with self.assertRaises(AccessError):
            proof.approval_ids.write({'customer_note': 'Changed'})
        self.assertEqual(proof.approval_ids.version_id, version)

    def test_backend_ui_contract(self):
        for model, view, role, fields in (
            ('sale.order', 'sale.view_order_form', 'manager', ['gt_artwork_ready', 'gt_artwork_status']),
            ('mrp.production', 'mrp.mrp_production_form_view', 'production', ['gt_artwork_status', 'gt_artwork_checksum']),
            ('product.template', 'product.product_template_form_view', 'manager', ['gt_artwork_required']),
        ):
            metadata = self.as_role(model, role).get_view(self.env.ref(view).id, 'form')
            xml = etree.fromstring(metadata['arch'])
            for name in fields:
                self.assertTrue(xml.xpath(f'//field[@name="{name}"]'), (model, name))
        job, proof, version = self.bound()
        data = job.with_user(self.users['production']).read(['gt_artwork_file_name', 'gt_artwork_checksum', 'gt_artwork_status'])
        self.assertEqual(data[0]['gt_artwork_status'], 'ready')
        for role in ('manager', 'production'):
            model = self.as_role('mrp.production', role)
            for view_type, identifier in (('list', 'mrp.mrp_production_tree_view'), ('search', 'mrp.view_mrp_production_filter')):
                xml = etree.fromstring(model.get_view(self.env.ref(identifier).id, view_type)['arch'])
                self.assertEqual(xml.tag, view_type)
                if view_type == 'search':
                    for name in ('artwork_required', 'artwork_pending', 'artwork_release_pending', 'artwork_ready',
                                 'artwork_blocked', 'artwork_hold', 'artwork_integrity'):
                        self.assertTrue(xml.xpath(f'//filter[@name="{name}"]'))
        monetary = self.as_role('sale.order').fields_get(['amount_total', 'currency_id'])
        self.assertEqual(monetary['amount_total']['type'], 'monetary')
        self.assertEqual(monetary['amount_total']['currency_field'], 'currency_id')

    def test_controlled_operation_wizard(self):
        order, proof, version = self.linked()
        action = proof.action_release_for_production()
        wizard = self.as_role('gt.artwork.operation.wizard').with_context(action['context']).create({'reason': 'Wizard release'})
        with self.assertRaises(ValidationError):
            wizard.action_apply()
        wizard.confirmed = True
        wizard.action_apply()
        self.assertTrue(proof.release_id.effective)
        job = self.mo(order)
        action = job.action_artwork_associate()
        wizard = self.as_role('gt.artwork.operation.wizard').with_context(action['context']).create({
            'proof_id': proof.id, 'partner_id': self.customer_a.id, 'reason': 'Wizard exact binding', 'confirmed': True})
        wizard.action_apply()
        self.assertTrue(job.gt_artwork_binding_id)

    def test_scenario_a_successful_printing(self):
        order, proof, v1 = self.linked(approved=False)
        order.action_confirm()
        self.decision(proof, v1, 'changes_requested', 'Correct the label')
        v2 = self.upload(proof, 'png', revision_notes='Corrected label')
        proof.action_submit()
        self.decision(proof, v2)
        proof._release('Release corrected artwork')
        job = self.mo(order)
        job._artwork_associate(proof, self.customer_a, 'Scenario A')
        self.assertEqual(job.with_user(self.users['production'])._artwork_download().id, v2.id)
        self.finish(job)
        self.assertEqual(job.gt_artwork_binding_id.sudo().version_id, v2)

    def test_scenario_d_corrupted_download_execution(self):
        job, proof, version = self.bound()
        checksum = job.gt_artwork_checksum
        self.corrupt(version)
        with self.assertRaises(UserError):
            job.with_user(self.users['production'])._artwork_download()
        with self.assertRaises(UserError):
            job.action_start()
        self.assertEqual(job.gt_artwork_checksum, checksum)
        self.assertEqual(job.state, 'confirmed')

    def test_mto_sales_procurement(self):
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company_a.id)], limit=1)
        warehouse.manufacture_to_resupply = True
        mto = self.env.ref('stock.route_warehouse0_mto').with_context(active_test=False)
        mto.active = True
        routes = mto | warehouse.manufacture_pull_id.route_id
        routes.product_selectable = True
        self.product.sudo().write({'route_ids': [Command.set(routes.ids)]})
        order = self.sales(qty=2)
        order.write({'warehouse_id': warehouse.id})
        order.action_confirm()
        jobs = self.env['mrp.production'].search([('sale_line_id', '=', order.order_line.id)])
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs.gt_artwork_required)
        self.assertIn(jobs.state, ('draft', 'confirmed'))
        jobs.action_confirm()
        self.assertEqual(jobs.state, 'confirmed')
        self.assertIn(order.order_line, jobs._artwork_sources())
        with self.assertRaises(UserError):
            jobs.action_start()

    def test_real_completion_backorder(self):
        job, proof, version = self.bound(qty=2)
        self.env['mrp.bom.line'].create({'bom_id': self.bom.id, 'product_id': self.product_other.id, 'product_qty': 1})
        # Use an actual MO containing component moves rather than helper-only snapshots.
        second = self.mo(proof.sale_order_id, qty=2)
        second._artwork_associate(proof, self.customer_a, 'Partial batch')
        second.write({'qty_producing': 1})
        second.set_qty_producing()
        second.move_raw_ids.picked = True
        action = second.button_mark_done()
        self.assertEqual(action['res_model'], 'mrp.production.backorder')
        wizard = self.env[action['res_model']].with_context(action['context']).create({})
        wizard.action_backorder()
        self.assertEqual(second.state, 'done')
        child = second.production_group_id.production_ids - second
        self.assertEqual(len(child), 1)
        self.assertTrue(child.gt_artwork_required)
        self.assertEqual(child.gt_artwork_binding_id.sudo().release_id, proof.release_id)

    def test_scenario_b_wrong_version_no_stock_change(self):
        order, proof, v1 = self.linked(approved=False)
        self.decision(proof, v1, 'changes_requested', 'Wrong label')
        v2 = self.upload(proof, 'png', revision_notes='Correct label')
        proof.action_submit()
        self.decision(proof, v2)
        proof._release('Correct version released')
        job = self.mo(order)
        job._artwork_associate(proof, self.customer_a, 'Correct initial binding')
        # Simulate a stale binding snapshot at the storage boundary for the gate test.
        binding = job.gt_artwork_binding_id.sudo()
        self.env.cr.execute('UPDATE gt_artwork_production_binding SET version_id=%s WHERE id=%s', [v1.id, binding.id])
        binding.invalidate_recordset()
        before = job.move_finished_ids.mapped('quantity')
        with self.assertRaises(UserError):
            job.button_mark_done()
        self.assertEqual(job.state, 'confirmed')
        self.assertEqual(job.move_finished_ids.mapped('quantity'), before)

    def test_scenario_f_company_association(self):
        job, proof, version = self.bound()
        job_b = self.as_role('mrp.production', 'manager_b')
        self.users['manager_b'].write({'group_ids': [Command.link(self.env.ref('mrp.group_mrp_user').id),
            Command.link(self.env.ref('product.group_product_manager').id)]})
        self.product_b.with_user(self.users['manager_b']).with_context(allowed_company_ids=self.company_b.ids).write({'gt_artwork_required': True})
        portal_b = new_test_user(self.env, login='scenario_f_reviewer_b', groups='base.group_portal',
            context={'no_reset_password': True}, company_id=self.company_b.id, company_ids=[Command.set(self.company_b.ids)])
        portal_b.partner_id.write({'parent_id': self.customer_b.id, 'email': 'company-b@example.test'})
        proof_b = self.as_role('gt.artwork.proof', 'manager_b').create({'partner_id': self.customer_b.id,
            'product_id': self.product_b.id, 'artwork_title': 'Company B private artwork',
            'reviewer_partner_ids': [Command.set(portal_b.partner_id.ids)]})
        version_b = self.as_role('gt.artwork.version', 'manager_b').create({'proof_id': proof_b.id,
            'file_name': 'company-b.pdf', 'file_data': BinaryBytes(self.files['pdf'])})
        proof_b.action_submit()
        proof_b.with_user(portal_b)._customer_response(proof_b.id, version_b.id, 1, 'approved', confirmed=True)
        proof_b._release('Company B release')
        production_b = job_b.create({'product_id': self.product_b.id, 'product_qty': 1})
        production_b.action_confirm()
        production_b._artwork_associate(proof_b, self.customer_b, 'Company B binding')
        for role, own, foreign in (('manager', proof, proof_b), ('manager_b', proof_b, proof)):
            board = self.as_role('gt.artwork.dashboard', role)
            self.assertEqual(board.overview({})['total'], 1)
            self.assertEqual(board.drill({}, 'total')['domain'][0][2], own.ids)
            notices = self.as_role('gt.artwork.notification', role)
            self.assertTrue(notices.search_count([('proof_id', '=', own.id)]))
            self.assertFalse(notices.search_count([('proof_id', '=', foreign.id)]))
            with self.assertRaises(AccessError):
                self.as_role('ir.actions.report', role)._render_qweb_html(
                    MODULE + 'report_approval_certificate', foreign.approval_ids.ids)
        with self.assertRaises(AccessError):
            production_b.with_user(self.users['production']).with_context(allowed_company_ids=self.company_a.ids)._artwork_download()
        with self.assertRaises(AccessError):
            job.with_user(self.users['production'])._artwork_associate(proof_b, self.customer_b, 'Cross-company release attempt')
        with self.assertRaises((AccessError, UserError)):
            production_b._artwork_associate(proof.with_user(self.users['manager_b']), self.customer_a, 'Forbidden cross-company')

    def test_release_requires_product(self):
        proof = self.proof()
        version = self.upload(proof)
        proof.action_submit()
        self.decision(proof, version)
        with self.assertRaisesRegex(UserError, 'requires a product'):
            proof._release('Checked standalone proof')
        self.assertEqual(proof.state, 'approved')
        self.assertFalse(proof.release_ids)

    def test_context_defaults_cannot_forge_binding(self):
        job = self.as_role('mrp.production').with_context(default_gt_artwork_required=False, default_state='done').create({
            'product_id': self.product.id, 'product_qty': 1})
        self.assertTrue(job.gt_artwork_required)
        self.assertEqual(job.state, 'draft')
        default_product = self.as_role('mrp.production').with_context(default_product_id=self.product.id).create({'product_qty': 1})
        self.assertTrue(default_product.gt_artwork_required)

    def test_manufacturing_locks_draft_sales_requirement(self):
        order = self.sales()
        self.mo(order)
        self.assertTrue(order.order_line.gt_artwork_requirement_locked)

    def test_actual_product_variants(self):
        attribute = self.env['product.attribute'].create({'name': 'Synthetic Print Size'})
        sizes = self.env['product.attribute.value'].create([
            {'name': 'Small', 'attribute_id': attribute.id}, {'name': 'Large', 'attribute_id': attribute.id}])
        template = self.as_role('product.template').create({'name': 'Synthetic Variant Labels', 'gt_artwork_required': True,
            'attribute_line_ids': [Command.create({'attribute_id': attribute.id, 'value_ids': [Command.set(sizes.ids)]})]})
        variants = template.product_variant_ids
        self.assertEqual(len(variants), 2)
        order = self.as_role('sale.order').create({'partner_id': self.customer_a.id,
            'order_line': [Command.create({'product_id': variants[0].id})]})
        order.action_create_artwork_proofs()
        proof = order.order_line.gt_artwork_proof_id
        self.assertEqual(proof.product_id, variants[0])
        with self.assertRaises(UserError):
            order.order_line.write({'product_id': variants[1].id})

    def test_revision_finds_unbound_sales_manufacturing(self):
        order, proof, version = self.linked(released=True)
        job = self.mo(order)
        self.assertFalse(job.gt_artwork_binding_id)
        self.revision(proof)
        self.assertTrue(job._artwork_open_holds())

    def test_physical_creation_contexts_cannot_bypass_gate(self):
        job = self.mo(self.sales())
        with self.assertRaises(UserError):
            self.as_role('stock.move').with_context(default_raw_material_production_id=job.id,
                default_state='done').create({'product_id': self.product_other.id, 'product_uom_qty': 1,
                    'uom_id': self.product_other.uom_id.id, 'location_id': job.location_src_id.id,
                    'location_dest_id': job.product_id.property_stock_production.id})
        with self.assertRaises(UserError):
            self.as_role('stock.move.line').with_context(default_move_id=job.move_finished_ids.id,
                default_picked=True).create({'quantity': 1})
        with self.assertRaises(UserError):
            self.as_role('mrp.workorder').with_context(default_production_id=job.id,
                default_state='progress').create({'name': 'Forged active operation'})

    def test_manual_sale_line_is_not_download_authority(self):
        order, proof, version = self.linked(released=True)
        job = self.as_role('mrp.production', 'production').with_context(default_gt_artwork_source_verified=True).create({
            'product_id': self.product.id, 'product_qty': 1, 'bom_id': self.bom.id, 'sale_line_id': order.order_line.id})
        job.action_confirm()
        self.assertFalse(job.gt_artwork_source_verified)
        with self.assertRaises(UserError):
            job.action_start()
        with self.assertRaises(AccessError):
            job._artwork_download()
        job.with_user(self.users['manager'])._artwork_associate(proof, self.customer_a, 'Manager verified manually selected sales demand')
        job.action_start()
        self.assertEqual(job._artwork_download().id, version.id)
