"""Approval cohorts use terminal evidence, never the current workflow pointers."""
from collections import defaultdict
from datetime import date, timedelta

from odoo.exceptions import ValidationError


def period(company, filters):
    today = company._artwork_today()
    month = today.replace(day=1)
    key = filters.get('period', 'month')
    if key == 'week':
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=6)
    if key == 'last':
        end = month - timedelta(days=1)
        return end.replace(day=1), end
    if key in ('month', 'quarter'):
        start = month if key == 'month' else month.replace(month=month.month - (month.month - 1) % 3)
        following = start + timedelta(days=32 if key == 'month' else 93)
        return start, following.replace(day=1) - timedelta(days=1)
    if key == 'custom':
        try:
            start, end = (date.fromisoformat(filters[k]) for k in ('start', 'end'))
            if start <= end:
                return start, end
        except (KeyError, TypeError, ValueError):
            pass
    raise ValidationError(company.env._('Select a valid reporting period.'))


def average(values):
    return round(sum(values) / len(values), 2) if values else None


def performance(proofs, companies, filters):
    _ = proofs.env._
    windows = {c.id: period(c, filters) for c in companies}

    def included(record, instant):
        start, end = windows[record.company_id.id]
        return start <= record.company_id._artwork_today(instant) <= end

    decisions = proofs.env['gt.artwork.approval'].search([('proof_id', 'in', proofs.ids)],
                                                       order='proof_id, approval_cycle')
    cohort = decisions.filtered(lambda d: included(d, d.decision_datetime))
    approvals = cohort.filtered(lambda d: d.decision == 'approved')
    # A previous successful decision ends the previous round. Count distinct
    # submitted cycles, including replacements superseding unanswered reviews.
    submitted = defaultdict(dict)
    for proof, cycle, instant, count in proofs.env['gt.artwork.version']._read_group(
            [('proof_id', 'in', approvals.proof_id.ids), ('approval_cycle', '>', 0),
             ('submitted_at', '!=', False)], ['proof_id', 'approval_cycle'], ['submitted_at:min', '__count']):
        submitted[proof.id][cycle] = instant if count == 1 else None
    previous = defaultdict(int)
    customers = defaultdict(list)
    hours, revisions, timely = [], [], []
    for decision in decisions:
        if decision.decision != 'approved':
            continue
        pid = decision.proof_id.id
        first = previous[pid] + 1
        previous[pid] = decision.approval_cycle
        if decision not in approvals:
            continue
        if decision.deadline_snapshot and decision.local_decision_date:
            timely.append(100 * (decision.local_decision_date <= decision.deadline_snapshot))
        times = [submitted[pid].get(i) for i in range(first, decision.approval_cycle + 1)]
        valid = (times and all(times) and times == sorted(times) and times[-1] <= decision.decision_datetime
                 and decision.version_id.submitted_at == times[-1])
        duration = (decision.decision_datetime - times[0]).total_seconds() / 3600 if valid else None
        customers[decision.proof_id.partner_id.id].append((duration, len(times) - 1))
        if valid:
            hours.append(duration)
            revisions.append(len(times) - 1)
    responses = [(d.decision_datetime - d.version_id.submitted_at).total_seconds() / 3600 for d in cohort
                 if d.version_id.submitted_at and d.version_id.submitted_at <= d.decision_datetime]
    delays = [(r.released_at - r.approval_id.decision_datetime).total_seconds() / 3600
              for r in proofs.release_ids if included(r, r.released_at)
              and r.approval_id.decision == 'approved' and r.approval_id.version_id == r.version_id
              and r.approval_id.proof_id == r.proof_id and r.approval_id.approval_cycle == r.approval_cycle
              and r.released_at >= r.approval_id.decision_datetime]
    samples = [(_('Approval time (hours)'), hours), (_('Customer response (hours)'), responses),
               (_('Revisions before approval'), revisions), (_('First-pass approval (%)'), [100 * (n == 0) for n in revisions]),
               (_('On-time approval (%)'), timely), (_('Approval to release (hours)'), delays)]
    metrics = [(label, average(values), len(values)) for label, values in samples]
    metrics += [(_('Approvals'), len(approvals), None), (_('Correction decisions'), len(cohort - approvals), None)]
    return metrics, customers

