from collections import Counter, defaultdict
from urllib.parse import quote

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .artwork import PROOF_STATES
from .performance import average, performance

GROUP = 'gt_artwork_proof_approval.group_'
PROOF = 'gt.artwork.proof'


class Proof(models.Model):
    _inherit = PROOF

    review_overdue = fields.Boolean(compute='_compute_overdue', search='_search_overdue')

    @api.depends('state', 'approval_cycle', 'review_deadline', 'company_id')
    def _compute_overdue(self):
        dates = {c.id: c._artwork_today() for c in self.company_id}
        for proof in self:
            proof.review_overdue = bool(proof.state == 'in_review' and proof.approval_cycle
                                        and proof.review_deadline and proof.review_deadline < dates[proof.company_id.id])

    def _search_overdue(self, operator, value):
        if operator not in ('in', 'not in', '=', '!='):
            return NotImplemented
        positive = value if isinstance(value, bool) else True in value
        if operator in ('not in', '!='):
            positive = not positive
        ids = self.search([('state', '=', 'in_review')]).filtered('review_overdue').ids
        return [('id', 'in' if positive else 'not in', ids)]


class Version(models.Model):
    _inherit = 'gt.artwork.version'

    def action_preview_artwork(self):
        self.ensure_one()
        self.check_access('read')
        self.proof_id.check_access('read')
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': '/web/content/gt.artwork.version/%d/file_data/%s' % (self.id, quote(self.file_name, safe=''))}

    def action_verify_restored(self):
        self.ensure_one()
        if not self.env.user.has_group(GROUP + 'manager'):
            raise AccessError(_('Artwork Manager access required.'))
        self.check_access('read')
        self.proof_id._lock()
        if self.id not in incidents(self.proof_id):
            raise UserError(_('There is no open integrity incident for this version.'))
        self.with_context(bin_size=False)._verify_integrity()
        self.env['gt.artwork.event']._record_event(self.proof_id, 'integrity_restored',
            'Manager verified restored file against the original evidence.', self)
        return True


def incidents(proofs):
    events = proofs.env['gt.artwork.event']
    latest = events._read_group([('proof_id', 'in', proofs.ids), ('version_id', '!=', False),
                                 ('event_type', 'in', ['file_integrity_failure', 'integrity_restored'])],
                                ['version_id'], ['id:max'])
    return {e.version_id.id: e for e in events.browse([i for v, i in latest])
            if e.event_type == 'file_integrity_failure'}


def metadata(proofs, jobs):
    # The privileged projection is limited to the exact sources of already
    # authorized MOs. No source ids or contact details are sent to operators.
    linked = jobs.sudo().gt_artwork_proof_id | jobs._artwork_all_source_proofs()
    linked = linked.filtered(lambda p: p.company_id in jobs.env.companies)
    evidence = proofs.sudo() | linked
    holds = jobs.sudo().gt_artwork_hold_ids.filtered(lambda h: not h.resolution_ids)
    return dict(holds=set(holds.production_id.ids), incidents=incidents(evidence),
                approvals={(a.proof_id.id, a.version_id.id, a.approval_cycle): a
                           for a in evidence.approval_ids if a.decision == 'approved'})


class Production(models.Model):
    _inherit = 'mrp.production'

    gt_recorded_integrity = fields.Boolean(string='Recorded Integrity Failure',
        compute='_compute_recorded_integrity', search='_search_recorded_integrity')

    def _compute_recorded_integrity(self):
        self.check_access('read')
        versions = metadata(self.env[PROOF], self)['incidents']
        for job in self:
            linked = job.sudo()
            job.gt_recorded_integrity = (linked.gt_artwork_version_id.id in versions or
                linked.gt_artwork_proof_id.approved_version_id.id in versions)

    def _search_recorded_integrity(self, operator, value):
        if operator not in ('in', 'not in', '=', '!='):
            return NotImplemented
        positive = value if isinstance(value, bool) else True in value
        if operator in ('not in', '!='):
            positive = not positive
        matching = self.search([('gt_artwork_required', '=', True)]).filtered('gt_recorded_integrity')
        return [('id', 'in' if positive else 'not in', matching.ids)]


class Dashboard(models.AbstractModel):
    _name = 'gt.artwork.dashboard'
    _description = 'Artwork Dashboard'

    @api.model
    def overview(self, filters):
        return self._build(filters)[0]

    @api.model
    def drill(self, filters, key):
        actions = self._build(filters)[1]
        if not isinstance(key, str) or key not in actions:
            raise AccessError(_('This dashboard action is unavailable.'))
        title, records, form = actions[key]
        if form and not records:
            records.check_access('create')
        else:
            records.check_access('read')
        result = dict(type='ir.actions.act_window', name=title, res_model=records._name,
                      views=[(False, 'form')] if form else [(False, 'list'), (False, 'form')],
                      domain=[('id', 'in', records.ids)])
        if form and records:
            result['res_id'] = records.id
        return result

    def _build(self, filters):
        user = self.env.user
        manager = user.has_group(GROUP + 'manager')
        internal = user.has_group(GROUP + 'user') or user.has_group(GROUP + 'designer')
        production = manager or user.has_group(GROUP + 'production')
        if not user._is_internal() or not (internal or production):
            raise AccessError(_('Artwork access required.'))
        companies = self.env.companies
        if not companies or not set(companies.ids).issubset(user.company_ids.ids):
            raise AccessError(_('Select an authorized company.'))
        if not isinstance(filters, dict) or any(k in filters and (not isinstance(filters[k], str) or len(filters[k]) > 10) for k in ('start', 'end')):
            raise ValidationError(_('Invalid filters.'))
        options = []
        allowed = {'period', 'start', 'end'} if manager else set()

        def select(key, title, choices):
            allowed.add(key)
            options.append(dict(key=key, title=title, choices=choices))
            if key in filters and not any(type(filters[key]) is type(i) and filters[key] == i for i, name in choices):
                raise AccessError(self.env._('This filter is unavailable.'))

        select('company_id', _('Company'), [(c.id, c.name) for c in companies])
        if 'company_id' in filters:
            companies = companies.browse(filters['company_id'])
        domain = [('company_id', 'in', companies.ids)]
        proofs = self.env[PROOF].with_context(active_test=True)
        orders = self.env['mrp.production']
        manufacturing = production and orders.has_access('read')
        jobs = orders.search(domain + [('state', 'not in', ['done', 'cancel']),
                                       ('gt_artwork_required', '=', True)], order='date_start, id') if manufacturing else orders
        if internal:
            proofs = proofs.search(domain + [('active', '=', True)])
            for field, title in [('partner_id', _('Customer')), ('designer_id', _('Designer')),
                                 ('responsible_id', _('Responsible user'))]:
                records = proofs.mapped(field)._filtered_access('read')
                choices = [(r.id, r.display_name) for r in records]
                if field == 'designer_id':
                    choices.append((0, _('Unassigned')))
                select(field, title, choices)
            select('state', _('Artwork status'), PROOF_STATES)
        products = (proofs.product_id | jobs.product_id)._filtered_access('read')
        select('product_id', _('Product'), [(r.id, r.display_name) for r in products])
        if filters.keys() - allowed or any(k in filters and filters.get('period') != 'custom' for k in ('start', 'end')):
            raise ValidationError(_('Unsupported dashboard filter.'))
        if 'product_id' in filters:
            jobs = jobs.filtered(lambda j: j.product_id.id == filters['product_id'])
        for key in ('partner_id', 'designer_id', 'responsible_id', 'product_id'):
            if key in filters:
                proofs = proofs.filtered(lambda p: (p[key].id or 0) == filters[key])
        history = proofs.with_context(active_test=False)
        if manager:
            history = self.env[PROOF].with_context(active_test=False).search(domain + [
                (k, '=', filters[k] or False) for k in ('partner_id', 'designer_id', 'responsible_id', 'product_id', 'state')
                if k in filters])
        if 'state' in filters:
            proofs = proofs.filtered(lambda p: p.state == filters['state'])
        else:
            proofs = proofs.filtered(lambda p: p.state != 'cancelled')
        if filters.keys() & {'partner_id', 'designer_id', 'responsible_id', 'state'}:
            jobs = jobs.filtered(lambda j: j.gt_artwork_proof_id in proofs)
        data = dict(options=options, cards=[], chart=[], quick=[], production=[], problems=[],
                    blocked=[], feed=[], customers=[], designers=[], metrics=[], internal=internal,
                    manager=manager, manufacturing=manufacturing)
        actions = {}

        def add(section, key, title, records, icon, hint, tone='primary', quick=False):
            actions[key] = title, records, False
            item = dict(key=key, title=title, value=len(records), icon=icon, hint=hint, tone=tone)
            data[section].append(item)
            if quick:
                data['quick'].append(item)
            return item

        recorded = metadata(proofs, jobs)
        if internal:
            self._artwork(data, actions, add, proofs, recorded, companies, filters, history)
        if manufacturing:
            self._production(data, actions, add, jobs, recorded)
        return data, actions

    def _artwork(self, data, actions, add, proofs, recorded, companies, filters, history):
        states = proofs.grouped('state')
        empty = proofs.browse()
        total = add('cards', 'total', _('Total Artwork Proofs'), proofs, 'files-o', _('Active proofs in this selection.'))
        data['total'] = total['value']
        for key, label in PROOF_STATES:
            if key != 'cancelled' or filters.get('state') == key:
                add('chart', 'state_' + key, label, states.get(key, empty), 'circle', label)
        draft = states.get('draft', empty)
        pending = states.get('in_review', empty).filtered(lambda p: p.approval_cycle and p.current_version_id.state == 'submitted')
        changes = states.get('changes_requested', empty)
        today = {c.id: c._artwork_today() for c in companies}
        overdue = pending.filtered(lambda p: p.review_deadline and p.review_deadline < today[p.company_id.id])
        approved, released, invalid = [], [], []
        for proof in states.get('approved', empty) | states.get('released', empty):
            result = self.env['gt.artwork.readiness']._evaluate(
                True, proof, proof.company_id, proof.product_id, recorded=recorded)
            if result['ready']:
                released.append(proof.id)
            elif result['code'] == 'release_missing':
                approved.append(proof.id)
            else:
                invalid.append(proof.id)
        waiting = proofs.browse(approved)
        add('cards', 'draft', _('Draft Artwork'), draft, 'pencil', _('Prepare the current version.'), 'secondary')
        add('cards', 'pending', _('Awaiting Customer Approval'), pending, 'clock-o', _('Open submitted reviews.'), quick=True)
        add('cards', 'changes', _('Changes Requested'), changes, 'reply', _('Upload a corrected version.'), 'warning', True)
        add('cards', 'approved', _('Approved — Awaiting Release'), waiting, 'check', _('Customer approved, manager release required.'), 'success', True)
        add('cards', 'released', _('Released for Production'), proofs.browse(released), 'industry', _('Effective release. Individual jobs may still be blocked.'), 'success')
        add('cards', 'overdue', _('Overdue Approvals'), overdue, 'calendar', _('Open reviews past the company-local deadline.'), 'danger')
        activities = self.env['mail.activity'].search([('res_model', '=', PROOF), ('res_id', 'in', proofs.ids), ('active', '=', True)])
        mine = activities.filtered(lambda a: a.user_id == self.env.user)
        add('cards', 'activities', _('My Pending Activities'), mine, 'tasks', _('Open activities assigned to you on these proofs.'), quick=True)
        if empty.has_access('create') and self.env.user.has_group(GROUP + 'user'):
            actions['create'] = _('Create Artwork Proof'), empty, True
            data['quick'].insert(0, dict(key='create', title=_('Create Artwork Proof')))
        add('quick', 'mine', _('My Artwork'), proofs.filtered(lambda p: self.env.user in (p.designer_id, p.responsible_id)), 'user', '')
        if not data['manager']:
            return
        metrics, customers = performance(history, companies, filters)
        data['metrics'] = metrics
        workload = Counter(a.res_id for a in activities)
        for field, section in [('partner_id', 'customers'), ('designer_id', 'designers')]:
            for person, group in proofs.grouped(field).items():
                key = section + str(person.id or 0)
                title = person.display_name if person else _('Unassigned')
                actions[key] = title, group, False
                cells = [len(group), len(group & pending), len(group & overdue)]
                if section == 'customers':
                    samples = customers[person.id]
                    valid = [(h, n) for h, n in samples if h is not None]
                    cells.extend([len(samples), average([h for h, n in valid]), average([n for h, n in valid]),
                                  average([100 * (n == 0) for h, n in valid]), len(valid)])
                else:
                    cells.extend([len(group & draft), len(group & changes), sum(workload[p.id] for p in group)])
                data[section].append(dict(key=key, title=title, cells=cells))
            data[section].sort(key=lambda row: (-row['cells'][2], -row['cells'][0], row['title']))
            data[section] = data[section][:10]
        events = self.env['gt.artwork.event']
        event_domain = [('proof_id', 'in', proofs.ids)]
        labels = dict(events._fields['event_type']._description_selection(self.env))
        for event in events.search(event_domain, limit=10):
            key = 'event' + str(event.id)
            actions[key] = event.proof_id.name, event.proof_id, True
            data['feed'].append(dict(key=key, title=labels[event.event_type], reference=event.proof_id.name,
                                     date=str(event.event_datetime), actor=event.user_id.name))
        failures = self.env['gt.artwork.notification'].search(event_domain + [('state', '=', 'failed')])
        reviewers = (draft | pending).reviewer_partner_ids
        eligible = self.env['res.users'].sudo().search([
            ('partner_id', 'in', reviewers.ids), ('active', '=', True), ('share', '=', True),
            ('group_ids', 'in', self.env.ref('base.group_portal').id), ('company_ids', 'in', companies.ids)])
        grants = {(u.partner_id.id, c.id) for u in eligible for c in u.company_ids
                  if u.partner_id.active and (not u.partner_id.company_id or u.partner_id.company_id == c)}
        missing = (draft | pending).filtered(lambda p: not any(
            (r.id, p.company_id.id) in grants and r.commercial_partner_id == p.partner_id.commercial_partner_id
            for r in p.reviewer_partner_ids))
        recorded_events = events.browse([e.id for e in recorded['incidents'].values()]).filtered_domain(event_domain)
        add('cards', 'integrity', _('File Integrity Exceptions'), recorded_events, 'shield', _('Open recorded incidents by version. No fresh scan.'), 'danger')
        add('cards', 'failed', _('Failed Notifications'), failures, 'envelope', _('Current failures only. Check eligibility before retry.'), 'danger', True)
        for label, records, advice in [
                (_('File integrity failure'), recorded_events, _('Investigate storage and verify the restored version.')),
                (_('Invalid release or approval'), proofs.browse(invalid), _('Review version and release evidence.')),
                (_('Overdue customer approval'), overdue, _('Follow up with the reviewer.')),
                (_('Changes requested'), changes, _('Upload a replacement with revision notes.')),
                (_('Approved but not released'), waiting, _('Review evidence before releasing.')),
                (_('Missing authorized reviewer'), missing, _('Authorize a portal contact.')),
                (_('Failed notification'), failures, _('Check mail configuration and retry if eligible.'))]:
            for record in records[:3]:
                proof = record if record._name == PROOF else record.proof_id
                key = 'problem' + str(len(data['problems']))
                actions[key] = label, record, True
                data['problems'].append(dict(key=key, title=label, reference=proof.name, owner=proof.responsible_id.name,
                                             date=str(record.write_date), advice=advice))

    def _production(self, data, actions, add, jobs, recorded):
        buckets = defaultdict(list)
        for job in jobs:
            result = job._artwork_result(recorded=recorded)
            buckets['ready' if result['ready'] else 'blocked'].append(job.id)
            if job.id in recorded['holds']:
                buckets['holds'].append(job.id)
            if result['code'] in ('approval_pending', 'changes_requested', 'revision_pending'):
                buckets['approval'].append(job.id)
            if result['code'] == 'release_missing':
                buckets['release'].append(job.id)
            proof = result['proof']
            if result['code'] == 'revision_pending' or (proof.last_approved_version_id and
                    (not proof.approved_version_id or job.gt_artwork_binding_id and job.gt_artwork_version_id != proof.approved_version_id)):
                buckets['revision'].append(job.id)
            if result['code'] == 'file_integrity_failure' or result['version'].id in recorded['incidents']:
                buckets['failure'].append(job.id)
            if not result['ready'] and len(data['blocked']) < 10:
                key = 'job' + str(job.id)
                actions[key] = job.name, job, True
                if data['manager'] and len(data['problems']) < 31:
                    data['problems'].append(dict(key=key, title=job.name,
                        reference=job.gt_artwork_reference or _('No bound artwork'),
                        owner=job.user_id.name or '', date=str(job.date_start), advice=result['explanation']))
                data['blocked'].append(dict(key=key, title=job.name, product=job.product_id.display_name,
                    reference=job.gt_artwork_reference or '', version=job.gt_artwork_version_name or '',
                    date=str(job.date_start), owner=job.user_id.name or '', advice=result['explanation']))
        for key, title, icon, tip in [
                ('blocked', _('Blocked Manufacturing Orders'), 'ban', _('Open orders blocked by artwork controls.')),
                ('holds', _('Active Production Holds'), 'pause', _('Open orders with unresolved holds.'))]:
            item = add('cards', key, title, jobs.browse(buckets[key]), icon, tip, 'danger', key == 'blocked')
            data['production'].append(item)
        add('production', 'jobs', _('Artwork required'), jobs, 'industry', _('Open manufacturing orders.'))
        for key, title in [('ready', _('Artwork ready')), ('approval', _('Awaiting approval')),
                           ('release', _('Awaiting release')), ('revision', _('Revision conflict')),
                           ('failure', _('Integrity exceptions'))]:
            add('production', key, title, jobs.browse(buckets[key]), 'industry', title)
