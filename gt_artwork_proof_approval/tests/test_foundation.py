import hashlib
from lxml import etree
from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase
from odoo.tools import BinaryBytes, mute_logger

from .common import ArtworkFixtures, MODULE


@tagged('post_install', '-at_install')
class TestArtworkFoundation(ArtworkFixtures, TransactionCase):
    def test_t01_installation(self):
        module = self.env['ir.module.module'].search([('name', '=', 'gt_artwork_proof_approval')])
        self.assertEqual(module.state, 'installed')
        self.assertEqual(module.latest_version, '20.0.1.0.0')

    def test_t02_request(self):
        proof = self.proof()
        self.assertEqual(proof.state, 'draft')
        self.assertEqual(len(proof.event_ids.filtered(lambda e: e.event_type == 'proof_created')), 1)
        request = self.as_role('gt.artwork.proof', 'user').create({
            'partner_id': self.customer_a.id, 'artwork_title': 'Owned request'})
        self.assertEqual(request.responsible_id, self.users['user'])

    def test_t03_references(self):
        a, b = self.proof(), self.proof()
        self.assertRegex(a.name, r'^ART/\d{4}/\d{5}$')
        self.assertNotEqual(a.name, b.name)
        c = self.as_role('gt.artwork.proof', 'manager_b').create({
            'partner_id': self.customer_b.id, 'artwork_title': 'Company B'})
        self.assertEqual(c.company_id, self.company_b)
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            self.cr.execute('UPDATE gt_artwork_proof SET name=%s WHERE id=%s', (a.name, b.id))

    def test_t04_sales(self):
        proof = self.proof(sale_order_line_id=self.order.order_line.id)
        self.assertEqual(proof.sale_order_id, self.order)
        self.assertEqual(proof.product_id, self.product)
        transient = self.as_role('gt.artwork.proof').new({'sale_order_line_id': self.order.order_line.id})
        transient._onchange_sale_line()
        self.assertEqual(transient.partner_id, self.customer_a)

    def test_t05_sales_mismatch(self):
        for vals in ({'sale_order_line_id': self.order.order_line.id, 'sale_order_id': self.order_other.id},
                     {'sale_order_id': self.order_other.id},
                     {'sale_order_line_id': self.order.order_line.id, 'product_id': self.product_other.id},
                     {'sale_order_id': self.order.id, 'partner_id': self.customer_other.id}):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.proof(**vals)

    def test_t06_first_version(self):
        proof = self.proof()
        version = self.upload(proof)
        self.assertEqual(version.name, 'V001')
        self.assertEqual(proof.current_version_id, version)
        self.assertTrue(version.is_current)
        self.assertFalse(version.is_locked)

    def test_t07_sequential(self):
        proof = self.proof()
        first = self.upload(proof)
        proof.action_submit()
        second = self.upload(proof, revision_notes='Second synthetic revision')
        self.assertEqual((first.version_number, second.version_number), (1, 2))
        self.assertEqual(second.previous_version_id, first)
        self.assertFalse(first.is_current)
        self.assertTrue(second.is_current)
        self.assertEqual(proof.state, 'draft')
        self.assertEqual(first.state, 'submitted')
        with self.assertRaises(UserError):
            proof.write({'partner_id': self.customer_other.id})

    def test_t08_duplicate(self):
        proof = self.proof()
        first = self.upload(proof)
        proof.action_submit()
        second = self.upload(proof, revision_notes='Revision')
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            self.cr.execute('UPDATE gt_artwork_version SET version_number=%s WHERE id=%s',
                            (first.version_number, second.id))

    def test_t09_previous_proof(self):
        a, b = self.upload(self.proof()), self.upload(self.proof())
        with self.assertRaises(AccessError):
            a.write({'previous_version_id': b.id})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.cr.execute('UPDATE gt_artwork_version SET previous_version_id=%s WHERE id=%s', (b.id, a.id))
            a.invalidate_recordset()
            a._check_chain()

    def test_t10_cycle(self):
        version = self.upload(self.proof())
        with self.assertRaises(AccessError):
            version.write({'previous_version_id': version.id})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.cr.execute('UPDATE gt_artwork_version SET previous_version_id=id WHERE id=%s', (version.id,))
            version.invalidate_recordset()
            version._check_chain()

    def test_t11_pdf(self):
        self.assertEqual(self.upload(self.proof()).file_mimetype, 'application/pdf')

    def test_t12_png(self):
        self.assertEqual(self.upload(self.proof(), 'png').file_mimetype, 'image/png')

    def test_t13_jpeg(self):
        self.assertEqual(self.upload(self.proof(), 'jpg').file_mimetype, 'image/jpeg')

    def test_t14_unsupported(self):
        for filename, data in [('bad.svg', b'<svg/>'), ('bad.html', b'<html/>'),
                               ('bad.exe', b'MZfake'), ('bad.zip', b'PKfake'),
                               ('bad.pdf', b'%PDF-1.7\nmalformed\n%%EOF')]:
            with self.assertRaises(ValidationError):
                self.upload(self.proof(), file_name=filename, file_data=BinaryBytes(data))
        for filename in ('../bad.pdf', 'C:\\bad.pdf', 'bad\n.pdf', 'bad.pdf\n', '\tbad.pdf'):
            with self.assertRaises(ValidationError):
                self.upload(self.proof(), file_name=filename)
        import io
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=120, height=120)
        writer.add_js('app.alert("synthetic")')
        active_pdf = io.BytesIO()
        writer.write(active_pdf)
        with self.assertRaises(ValidationError):
            self.upload(self.proof(), file_data=BinaryBytes(active_pdf.getvalue()))

    def test_t15_spoofing(self):
        with self.assertRaises(ValidationError):
            self.upload(self.proof(), file_name='spoof.png')
        with self.assertRaises(ValidationError):
            self.upload(self.proof(), file_data=BinaryBytes(b'<html/>'))

    def test_t16_empty(self):
        with self.assertRaises(ValidationError):
            self.upload(self.proof(), file_data=False)

    def test_t17_oversized(self):
        self.as_role('gt.artwork.configuration.wizard').create({
            'company_id': self.company_a.id, 'max_file_mb': 1, 'turnaround_days': 3}).action_save()
        with self.assertRaises(ValidationError):
            self.upload(self.proof(), file_data=BinaryBytes(b'X' * (1024 * 1024 + 1)))

    def test_t18_checksum(self):
        version = self.upload(self.proof())
        self.assertEqual(version.file_checksum, hashlib.sha256(self.files['pdf']).hexdigest())
        self.assertEqual(version.file_size, len(self.files['pdf']))
        self.assertEqual(version.file_data.content, self.files['pdf'])
        self.assertFalse(self.env['ir.attachment'].search([('res_model', '=', version._name), ('res_id', '=', version.id)]))

    def test_t19_metadata(self):
        version = self.upload(self.proof())
        for name, value in {'file_checksum': 'forged', 'file_size': 1, 'uploaded_by': self.env.uid,
                            'file_mimetype': 'text/html', 'version_number': 7, 'is_current': False}.items():
            with self.assertRaises(AccessError):
                version.with_context(allow_artwork_write=True, tracking_disable=True).write({name: value})
        with self.assertRaises(AccessError):
            self.upload(self.proof(), file_checksum='forged')
        with self.assertRaises(UserError):
            version.copy()

    def test_t20_unauthorized_file(self):
        version = self.upload(self.proof())
        for role in ('outsider', 'production'):
            with self.assertRaises(AccessError):
                self.as_role(version._name, role).browse(version.id).read(['file_data'])
        other = self.users['outsider']
        other.write({'group_ids': [(4, self.env.ref(MODULE + 'group_designer').id)]})
        with self.assertRaises(AccessError):
            self.as_role(version._name, 'outsider').browse(version.id).read(['file_data'])
        self.users['designer'].write({'group_ids': [(4, self.env.ref('base.group_allow_export').id)]})
        self.assertEqual(version.export_data(['name'])['datas'], [['V001']])
        with self.assertRaises(AccessError):
            version.export_data(['file_data'])
        with self.assertRaises(AccessError):
            version.export_data(['file_data@en_US'])
        with self.assertRaises(AccessError):
            version.proof_id.export_data(['version_ids/file_data'])

    def test_t21_draft_edit(self):
        proof = self.proof()
        version = self.upload(proof)
        version.write({'file_data': BinaryBytes(self.files['png']), 'file_name': 'revised.png', 'revision_notes': 'New draft'})
        self.assertEqual(version.file_mimetype, 'image/png')
        self.assertEqual(version.uploaded_by, self.users['designer'])
        proof.with_user(self.users['user']).write({'artwork_title': 'Updated requirements'})

    def test_t22_submission(self):
        proof = self.proof()
        version = self.upload(proof)
        proof.action_submit()
        self.assertEqual(proof.state, 'in_review')
        self.assertEqual(version.state, 'submitted')
        self.assertEqual(version.submitted_by, self.users['manager'])
        self.assertTrue(version.submitted_at)
        self.assertTrue(version.is_locked)
        self.assertEqual(proof.event_ids[0].event_type, 'version_submitted')
        with self.assertRaises(UserError):
            proof.action_submit()

    def test_t23_submitted_replacement(self):
        proof = self.proof()
        version = self.upload(proof)
        proof.action_submit()
        for values in ({'file_data': BinaryBytes(self.files['png'])}, {'file_name': 'new.pdf'}, {'revision_notes': 'changed'}):
            with self.assertRaises(UserError):
                version.write(values)

    def test_t24_submitted_deletion(self):
        proof = self.proof()
        version = self.upload(proof)
        proof.action_submit()
        with self.assertRaises(UserError):
            version.unlink()

    def test_t25_state_tampering(self):
        proof = self.proof()
        version = self.upload(proof)
        for state in ('approved', 'released', 'in_review'):
            with self.assertRaises(AccessError):
                proof.with_context(artwork_internal=True).write({'state': state})
        with self.assertRaises(AccessError):
            version.write({'state': 'approved'})
        forged = self.as_role('gt.artwork.proof').with_context(default_state='released',
            default_submitted_once=True, default_version_counter=999,
            default_current_version_id=version.id).create({
                'partner_id': self.customer_a.id, 'artwork_title': 'Context cannot authorize workflow'})
        self.assertEqual(forged.state, 'draft')
        self.assertFalse(forged.submitted_once)
        self.assertEqual(forged.version_counter, 0)
        self.assertFalse(forged.current_version_id)

    def test_t26_audit(self):
        proof = self.proof()
        event = proof.event_ids
        with self.assertRaises(AccessError):
            event.write({'description': 'forged'})
        with self.assertRaises(AccessError):
            event.unlink()
        with self.assertRaises(AccessError):
            self.as_role('gt.artwork.event').create({'proof_id': proof.id})

    def test_t27_company_access(self):
        proof = self.proof()
        version = self.upload(proof)
        for model, record in [(proof._name, proof), (version._name, version), ('gt.artwork.event', proof.event_ids[:1])]:
            with self.assertRaises(AccessError):
                self.as_role(model, 'manager_b').browse(record.id).read(['id'])

    def test_t28_company_relations(self):
        with self.assertRaises((AccessError, UserError)), self.cr.savepoint():
            self.proof(partner_id=self.customer_b.id)
        with self.assertRaises(AccessError):
            self.proof(company_id=self.company_b.id)
        with self.assertRaises((AccessError, UserError)), self.cr.savepoint():
            self.proof(product_id=self.product_b.id)
        with self.assertRaises((AccessError, UserError)), self.cr.savepoint():
            self.proof(sale_order_line_id=self.order_b.order_line.id)
        with self.assertRaises((AccessError, UserError)), self.cr.savepoint():
            self.proof(designer_id=self.users['manager_b'].id)

    def test_t29_active_drafts(self):
        proof = self.proof()
        self.upload(proof)
        with self.assertRaises(UserError):
            self.upload(proof, revision_notes='Duplicate draft')
        self.assertEqual(proof.version_count, 1)

    def test_t30_unauthorized_submission(self):
        proof = self.proof()
        self.upload(proof)
        for role in ('user', 'designer', 'production', 'outsider'):
            with self.assertRaises(AccessError):
                self.as_role(proof._name, role).browse(proof.id).action_submit()

    def test_t31_parent_deletion(self):
        proof = self.proof()
        self.upload(proof)
        proof.action_submit()
        with self.assertRaises(UserError):
            proof.unlink()
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            self.cr.execute('DELETE FROM gt_artwork_proof WHERE id=%s', (proof.id,))

    def test_t32_upload_rollback(self):
        proof = self.proof()
        before = len(proof.event_ids)
        with self.assertRaises(ValidationError):
            self.upload(proof, file_name='spoof.png')
        self.assertEqual(proof.version_count, 0)
        self.assertFalse(proof.current_version_id)
        self.assertEqual(proof.version_counter, 0)
        self.assertEqual(len(proof.event_ids), before)
        other = self.proof()
        with self.assertRaises(ValidationError):
            self.as_role('gt.artwork.version', 'designer').create([
                {'proof_id': proof.id, 'file_name': 'valid.pdf', 'file_data': BinaryBytes(self.files['pdf'])},
                {'proof_id': other.id, 'file_name': 'spoof.png', 'file_data': BinaryBytes(self.files['pdf'])},
            ])
        self.assertEqual(proof.version_count, 0)
        self.assertEqual(other.version_count, 0)
        self.assertEqual(proof.version_counter, 0)
        self.assertEqual(len(proof.event_ids), before)
        wizard = self.as_role('gt.artwork.upload.wizard', 'designer').create({
            'proof_id': proof.id, 'file_name': 'synthetic.pdf', 'file_data': BinaryBytes(self.files['pdf'])})
        wizard.action_upload()
        self.assertEqual(proof.version_count, 1)
        self.assertFalse(wizard.exists())

    def test_t35_portal_public(self):
        proof = self.proof()
        version = self.upload(proof)
        for role in ('portal', 'public'):
            for model, record in [(proof._name, proof), (version._name, version), ('gt.artwork.event', proof.event_ids[:1])]:
                with self.assertRaises(AccessError):
                    self.as_role(model, role).browse(record.id).read(['id'])
            for model in ('gt.artwork.upload.wizard', 'gt.artwork.configuration.wizard'):
                with self.assertRaises(AccessError):
                    self.as_role(model, role).check_access('create')

    def test_backend_ui_contract(self):
        with Form(self.as_role('gt.artwork.proof'), view=MODULE + 'view_proof_form') as form:
            form.partner_id = self.customer_a
            form.artwork_title = 'Synthetic form contract'
        self.assertEqual(form.record.state, 'draft')
        for role in ('user', 'designer', 'manager'):
            model = self.as_role('gt.artwork.proof', role)
            for view_type in ('list', 'form', 'search', 'kanban'):
                view = model.get_view(self.env.ref(MODULE + 'view_proof_' + view_type).id, view_type)
                arch = etree.fromstring(view['arch'])
                self.assertEqual(arch.tag, view_type)
                if view_type == 'form':
                    buttons = arch.xpath('//button[@name="action_submit"]')
                    self.assertEqual(len(buttons), int(role == 'manager'))
                    self.assertFalse(arch.xpath('//button[contains(@name, "approve")]'))
                    self.assertEqual(len(arch.xpath('//button[@name="action_release_for_production"]')), int(role == 'manager'))
                    self.assertTrue(arch.xpath('//chatter'))
            meta = model.fields_get(['partner_id', 'artwork_title', 'state'])
            self.assertTrue(meta['partner_id']['required'])
            self.assertTrue(meta['artwork_title']['required'])
            self.assertTrue(meta['state']['readonly'])
        self.assertTrue(self.env.ref(MODULE + 'menu_configuration').group_ids)
        self.assertFalse(self.env['gt.artwork.version']._fields['file_data'].attachment)

    def test_configuration(self):
        wizard = self.as_role('gt.artwork.configuration.wizard').create({
            'company_id': self.company_a.id, 'max_file_mb': 10, 'turnaround_days': 5})
        wizard.action_save()
        self.assertEqual(self.company_a.artwork_max_file_mb, 10)
        self.assertEqual(self.company_b.artwork_max_file_mb, 25)
        for values in ({'max_file_mb': 101}, {'turnaround_days': 0}):
            wizard.write(values)
            with self.assertRaises(ValidationError):
                wizard.action_save()
            wizard.write({'max_file_mb': 10, 'turnaround_days': 5})
        with self.assertRaises(AccessError):
            self.as_role('gt.artwork.configuration.wizard', 'user').create({})

    def test_cancellation_and_draft_deletion(self):
        proof = self.proof()
        version = self.upload(proof)
        version.unlink()
        self.assertFalse(proof.current_version_id)
        replacement = self.upload(proof, revision_notes='Replacement after explicit deletion')
        self.assertEqual(replacement.name, 'V002')
        proof.action_cancel()
        self.assertEqual(proof.state, 'cancelled')
        self.assertEqual(replacement.state, 'cancelled')
        with self.assertRaises(UserError):
            self.upload(proof, revision_notes='Blocked')

    def test_revision_notes_required_without_partial_upload(self):
        proof = self.proof()
        original = self.upload(proof)
        proof.action_submit()
        events_before = len(proof.event_ids)
        for notes in (False, '', '   '):
            with self.assertRaises(ValidationError):
                self.upload(proof, revision_notes=notes)
            self.assertEqual(proof.state, 'in_review')
            self.assertEqual(proof.current_version_id, original)
            self.assertEqual(proof.version_counter, 1)
            self.assertEqual(proof.version_count, 1)
            self.assertEqual(len(proof.event_ids), events_before)

    def test_submission_checksum_failure_is_atomic(self):
        proof = self.proof()
        version = self.upload(proof)
        events_before = len(proof.event_ids)
        # Simulate storage corruption below ORM protections, inside this test's
        # rolled-back transaction. A submission must detect it independently.
        version.flush_recordset(['file_checksum'])
        self.cr.execute('UPDATE gt_artwork_version SET file_checksum=%s WHERE id=%s',
                        ('0' * 64, version.id))
        version.invalidate_recordset(['file_checksum'])
        with self.assertRaises(ValidationError):
            proof.action_submit()
        self.assertEqual(proof.state, 'draft')
        self.assertEqual(version.state, 'draft')
        self.assertFalse(version.submitted_by)
        self.assertFalse(version.submitted_at)
        self.assertFalse(proof.submitted_once)
        self.assertEqual(len(proof.event_ids), events_before)

    def test_multi_company_manager_selected_company_intersection(self):
        foreign = self.as_role('gt.artwork.proof', 'manager_b').create({
            'partner_id': self.customer_b.id, 'artwork_title': 'Selected company boundary'})
        self.users['manager'].write({'company_ids': [(4, self.company_b.id)]})
        manager_model = self.as_role('gt.artwork.proof', 'manager')
        with self.assertRaises(AccessError):
            manager_model.browse(foreign.id).read(['artwork_title'])
        selected = manager_model.with_context(allowed_company_ids=[self.company_a.id, self.company_b.id])
        self.assertEqual(selected.browse(foreign.id).read(['artwork_title'])[0]['artwork_title'],
                         'Selected company boundary')
        with self.assertRaises(AccessError):
            self.as_role('gt.artwork.configuration.wizard', 'user').default_get(['max_file_mb'])

    def test_deleting_revision_restores_existing_internal_review(self):
        proof = self.proof()
        submitted = self.upload(proof)
        proof.action_submit()
        identity = (submitted.submitted_by, submitted.submitted_at, submitted.file_checksum)
        revision = self.upload(proof, revision_notes='Unsubmitted revision for deletion')
        self.assertEqual(proof.state, 'draft')
        revision.unlink()
        self.assertEqual(proof.state, 'in_review')
        self.assertEqual(proof.current_version_id, submitted)
        self.assertTrue(submitted.is_current)
        self.assertTrue(submitted.is_locked)
        self.assertEqual(submitted.state, 'submitted')
        self.assertEqual((submitted.submitted_by, submitted.submitted_at, submitted.file_checksum), identity)
        self.assertEqual(proof.version_count, 1)
        self.assertEqual(proof.version_counter, 2)
        self.assertEqual(len(proof.event_ids.filtered(lambda e: e.event_type == 'version_submitted')), 1)
        deletion = proof.event_ids[0]
        self.assertIn('V002 explicitly deleted', deletion.description)
        self.assertEqual((deletion.previous_state, deletion.new_state), ('draft', 'in_review'))
        with self.assertRaises(UserError):
            proof.action_submit()
        next_revision = self.upload(proof, revision_notes='Actual next revision')
        self.assertEqual(next_revision.name, 'V003')
        self.assertEqual(next_revision.previous_version_id, submitted)
