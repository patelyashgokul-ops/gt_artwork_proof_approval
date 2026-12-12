"""Real QWeb/PDF generation and HTTP authorization. No interactive browser."""
import io
import json
from pathlib import Path

from pypdf import PdfReader
from PIL import Image, ImageDraw
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, HttpCase, new_test_user
from odoo.tools import BinaryBytes
from odoo.tools import config

from .test_production import ProductionFixtures
from .common import MODULE

EVIDENCE = Path(__file__).resolve().parents[1] / '.test'


class ReportHelpers(ProductionFixtures):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_str('report.url', f'http://127.0.0.1:{config["http_port"]}')

    def render(self, kind, ids, role='manager', pdf=False):
        reports = self.as_role('ir.actions.report', role)
        if pdf:
            with self.allow_pdf_render():
                result, format_ = reports.with_context(force_report_rendering=True)._render_qweb_pdf(
                    MODULE + 'report_' + kind, res_ids=ids)
            self.assertEqual(format_, 'pdf')
            self.assertTrue(result.startswith(b'%PDF'))
            return result
        return reports._render_qweb_html(MODULE + 'report_' + kind, ids)[0]


@tagged('post_install', '-at_install')
class TestArtworkReports(ReportHelpers, TransactionCase):
    def test_t41_t44_t45_actual_certificate(self):
        _, proof, version = self.linked()
        approval = proof.approval_ids
        pdf = self.render('approval_certificate', approval.ids, pdf=True)
        (EVIDENCE/'approval_certificate.pdf').write_bytes(pdf)
        text = '\n'.join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
        for value in ('Artwork Approval Certificate', approval.approver_name_snapshot,
                      approval.file_name_snapshot, approval.customer_name_snapshot, 'UTC'):
            self.assertIn(value, text)
        self.assertIn(approval.file_checksum_snapshot, ''.join(text.split()))
        self.assertIn(proof.company_id.name, text)
        self.assertIn(proof.company_id.email, text)
        self.assertIn('1/1', ''.join(text.split()))
        self.assertAlmostEqual(float(PdfReader(io.BytesIO(pdf)).pages[0].mediabox.width), 595.28, delta=2)
        self.assertFalse(self.env['ir.attachment'].search([('res_model', '=', approval._name), ('res_id', '=', approval.id)]))

    def test_t42_correction_certificate_rejection(self):
        _, proof, version = self.linked(approved=False)
        self.decision(proof, version, 'changes_requested', text='Correct logo')
        with self.assertRaises(UserError):
            self.render('approval_certificate', proof.approval_ids.ids)

    def test_t43_t46_snapshots_after_revision(self):
        _, proof, version = self.linked()
        approval = proof.approval_ids
        original = (approval.customer_name_snapshot, approval.product_name_snapshot, approval.artwork_title_snapshot,
                    approval.approver_name_snapshot, approval.approver_email_snapshot)
        self.customer_a.name = 'Changed current customer'
        self.product.name = 'Changed current product'
        self.users['portal'].partner_id.write({'name': 'Changed current reviewer', 'email': 'changed@example.test'})
        self.revision(proof)
        proof.action_submit()
        self.decision(proof, proof.current_version_id)
        html = self.render('approval_certificate', approval.ids).decode()
        for value in original:
            self.assertIn(value, html)
        self.assertNotIn('Changed current customer', html)
        self.assertIn('superseded', html)

    def test_t47_t48_release_report_and_revocation(self):
        job, proof, version = self.bound()
        release = proof.release_id
        pdf = self.render('production_release', release.ids, pdf=True)
        (EVIDENCE/'production_release.pdf').write_bytes(pdf)
        text = '\n'.join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
        self.assertIn(release.name, text)
        self.assertIn(job.name, text)
        self.assertIn(release.file_checksum_snapshot, ''.join(text.split()))
        self.revision(proof)
        html = self.render('production_release', release.ids).decode()
        self.assertIn('Historical release', html)
        self.assertIn('Revocation', html)
        self.assertFalse(release.effective)

    def test_t49_t50_t51_t52_long_history_pdf(self):
        _, proof, version = self.linked()
        for index in range(12):
            self.revision(proof)
            proof.action_submit()
            self.decision(proof, proof.current_version_id)
        # Latest draft uses the real sanitization/length rules and non-ASCII text.
        self.revision(proof)
        version = proof.current_version_id
        version.write({'file_name': 'Artwork_' + ('long_customer_product_reference_' * 5) + 'épreuve_包装.png',
                       'revision_notes': ('Épreuve: customer correction <script>alert(1)</script>\n' * 35)})
        pdf = self.render('revision_history', proof.ids, pdf=True)
        (EVIDENCE/'revision_history_long.pdf').write_bytes(pdf)
        reader = PdfReader(io.BytesIO(pdf))
        self.assertGreaterEqual(len(reader.pages), 3)
        for index, page in enumerate(reader.pages, 1):
            self.assertIn(f'{index}/{len(reader.pages)}', ''.join(page.extract_text().split()))
            self.assertGreater(len(page.extract_text()), 150, 'Do not add a mostly blank trailing history page.')
        text = '\n'.join(p.extract_text() for p in reader.pages)
        self.assertIn('Artwork Revision History', text)
        self.assertIn(version.name, text)
        self.assertIn('Épreuve', text)
        self.assertIn('long_customer_product_reference_', text)
        self.assertIn('V001', text)

    def test_t53_missing_snapshots_explicit(self):
        _, proof, _ = self.linked()
        approval = proof.approval_ids
        # Represents pre-Phase-4 data; never fills historical gaps from live data.
        self.env.cr.execute('UPDATE gt_artwork_approval SET artwork_title_snapshot=NULL, sale_order_reference_snapshot=NULL WHERE id=%s', [approval.id])
        approval.invalidate_recordset()
        html = self.render('approval_certificate', approval.ids).decode()
        self.assertIn('Historical title unavailable', html)
        self.assertIn('Not recorded in historical evidence', html)

    def test_pdf_company_branding_long_evidence_and_optional_fields(self):
        self.company_a.logo = BinaryBytes(self.files['png'])
        logo = Image.new('RGB', (120, 40), (150, 40, 80))
        ImageDraw.Draw(logo).text((12, 12), 'Brand B', fill='white')
        stream = io.BytesIO()
        logo.save(stream, format='PNG')
        self.company_b.logo = BinaryBytes(stream.getvalue())
        customer = self.customer_b
        customer.name = 'Société Épreuve - ' + ('Long customer organization name ' * 6)
        self.product_b.name = 'Packaging product ' + ('long product reference ' * 10)
        reviewer = new_test_user(self.env, login='phase4_report_portal_b', groups='base.group_portal',
            context={'no_reset_password': True}, company_id=self.company_b.id,
            company_ids=[(6, 0, self.company_b.ids)])
        reviewer.partner_id.write({'parent_id': customer.id, 'email': 'certificate-b@example.test'})
        proof = self.as_role('gt.artwork.proof', 'manager_b').create({
            'partner_id': customer.id, 'artwork_title': 'Épreuve artwork - 包装', 'product_id': self.product_b.id,
            'reviewer_partner_ids': [(6, 0, reviewer.partner_id.ids)]})
        version = self.as_role('gt.artwork.version', 'manager_b').create({
            'proof_id': proof.id, 'file_name': ('long_artwork_filename_reference_' * 5) + 'épreuve.pdf',
            'file_data': BinaryBytes(self.files['pdf'])})
        proof.action_submit()
        decision = self.env['gt.artwork.proof'].with_user(reviewer).with_context(allowed_company_ids=self.company_b.ids)._customer_response(
            proof.id, version.id, proof.approval_cycle, 'approved', text='Épreuve approved.\nSecond line of customer evidence.', confirmed=True)
        pdf = self.render('approval_certificate', decision.ids, role='manager_b', pdf=True)
        (EVIDENCE/'approval_certificate_company_b_long.pdf').write_bytes(pdf)
        text = '\n'.join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        self.assertIn('Société', text)
        self.assertIn(self.company_b.name, text)
        self.assertIn('long_artwork_filename_reference_', text)
        self.assertIn('Second line of customer evidence.', text)
        self.assertIn('Not recorded in historical evidence', text)
        self.assertIn('包装', text)
        with self.assertRaises(AccessError):
            self.render('approval_certificate', decision.ids)
        _, company_a_proof, _ = self.linked()
        (EVIDENCE/'approval_certificate_company_a_logo.pdf').write_bytes(
            self.render('approval_certificate', company_a_proof.approval_ids.ids, pdf=True))

    def test_t59_t60_batch_report_security(self):
        job, proof, _ = self.bound()
        release = proof.release_id
        self.render('production_release', release.ids, role='production')
        for role in ('outsider', 'portal', 'manager_b'):
            with self.assertRaises(AccessError):
                self.render('production_release', release.ids, role=role)
        with self.assertRaises(AccessError):
            self.render('revision_history', proof.ids, role='production')
        with self.assertRaises(AccessError):
            self.render('approval_certificate', proof.approval_ids.ids + [999999999])

    def test_t62_comments_escaped_in_mail_and_report(self):
        _, proof, version = self.linked(approved=False)
        note = '<script>alert("unsafe")</script> & customer note'
        self.decision(proof, version, 'approved', text=note)
        html = self.render('approval_certificate', proof.approval_ids.ids).decode()
        self.assertIn('&lt;script&gt;', html)
        self.assertNotIn('<script>alert', html)
        other_order, other, version = self.linked(approved=False)
        self.decision(other, version, 'changes_requested', text=note)
        notification = self.env['gt.artwork.notification'].sudo().search([
            ('proof_id', '=', other.id), ('notification_type', '=', 'correction_requested'),
            ('recipient_user_id', '=', self.users['designer'].id)])
        self.assertIn('&lt;script&gt;', notification.mail_id.body_html)
        self.assertNotIn('<script>alert', notification.mail_id.body_html)

    def test_t65_failed_queue_does_not_undo_approval(self):
        from unittest.mock import patch
        _, proof, version = self.linked(approved=False)
        with patch.object(type(self.env['mail.template']), 'send_mail', side_effect=UserError('Synthetic rendering failure')):
            decision = self.decision(proof, version)
        self.assertEqual(proof.state, 'approved')
        self.assertEqual(decision.decision, 'approved')
        records = self.env['gt.artwork.notification'].sudo().search([
            ('proof_id', '=', proof.id), ('notification_type', '=', 'artwork_approved')])
        self.assertEqual(records.state, 'failed')
        self.assertFalse(proof.release_id)

    def test_activity_failure_preserves_decision_and_is_visible(self):
        from unittest.mock import patch
        _, proof, version = self.linked(approved=False)
        with patch.object(type(proof), 'activity_schedule', side_effect=UserError('Synthetic follow-up failure')):
            decision = self.decision(proof, version)
        self.assertEqual(decision.decision, 'approved')
        self.assertEqual(proof.state, 'approved')
        notification = self.env['gt.artwork.notification'].sudo().search([
            ('proof_id', '=', proof.id), ('notification_type', '=', 'artwork_approved')])
        self.assertTrue(notification.activity_failure_reason)
        self.assertEqual(notification.state, 'queued')
        self.assertFalse(notification.activity_id)


@tagged('post_install', '-at_install')
class TestArtworkReportHttp(ReportHelpers, HttpCase):
    def test_t54_authorized_certificate_download(self):
        _, proof, version = self.linked()
        self.authenticate(self.users['portal'].login, self.users['portal'].login)
        response = self.url_open(f'/my/artwork/{proof.id}/certificate/{proof.approval_ids.id}', timeout=120)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertIn('no-store', response.headers['Cache-Control'])

    def test_t55_t56_t57_t58_generic_report_routes(self):
        _, proof, version = self.linked()
        decision = proof.approval_ids.id
        for role in ('outsider', 'manager_b', 'production'):
            self.authenticate(self.users[role].login, self.users[role].login)
            for converter in ('html', 'pdf', 'text'):
                response = self.url_open(f'/report/{converter}/{MODULE}approval_certificate/{decision}')
                self.assertIn(response.status_code, (403, 404), (role, converter))
                self.assertNotIn(proof.artwork_title.encode(), response.content)
        self.authenticate(self.users['portal'].login, self.users['portal'].login)
        self.assertEqual(self.url_open(f'/report/html/{MODULE}approval_certificate/{decision}').status_code, 200)
        proof.write({'reviewer_partner_ids': [(5,)]})
        self.assertIn(self.url_open(f'/report/html/{MODULE}approval_certificate/{decision}').status_code, (403, 404))
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}/certificate/{decision}').status_code, 404)
        self.authenticate(None, None)
        result = self.url_open(f'/report/pdf/{MODULE}approval_certificate/{decision}', allow_redirects=False)
        self.assertIn(result.status_code, (302, 303, 403, 404))

    def test_unassigned_portal_contact_and_wrong_proof_certificate(self):
        _, proof, _ = self.linked()
        stranger = new_test_user(self.env, login='phase4_same_customer_unassigned', groups='base.group_portal',
            context={'no_reset_password': True}, company_id=self.company_a.id,
            company_ids=[(6, 0, self.company_a.ids)])
        stranger.partner_id.write({'parent_id': self.customer_a.id, 'email': 'unassigned@example.test'})
        self.authenticate(stranger.login, stranger.login)
        decision = proof.approval_ids.id
        self.assertEqual(self.url_open(f'/my/artwork/{proof.id}/certificate/{decision}').status_code, 404)
        self.assertIn(self.url_open(f'/report/html/{MODULE}approval_certificate/{decision}').status_code, (403, 404))
        _, another, _ = self.linked()
        self.authenticate(self.users['portal'].login, self.users['portal'].login)
        self.assertEqual(self.url_open(f'/my/artwork/{another.id}/certificate/{decision}').status_code, 404)

    def test_production_generic_routes(self):
        job, proof, _ = self.bound()
        self.authenticate(self.users['production'].login, self.users['production'].login)
        self.assertEqual(self.url_open(f'/report/html/{MODULE}production_release/{proof.release_id.id}').status_code, 200)
        self.assertIn(self.url_open(f'/report/html/{MODULE}revision_history/{proof.id}').status_code, (403, 404))
        self.authenticate(self.users['manager_b'].login, self.users['manager_b'].login)
        self.assertIn(self.url_open(f'/report/pdf/{MODULE}production_release/{proof.release_id.id}').status_code, (403, 404))
