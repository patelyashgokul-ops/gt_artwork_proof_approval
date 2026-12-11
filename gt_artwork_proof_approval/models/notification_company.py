from datetime import timedelta
import pytz

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

GROUP = 'gt_artwork_proof_approval.group_manager'
POLICY = {
    'reminder_enabled': ('boolean', True),
    'reminder_before_days': ('integer', 2),
    'overdue_reminder_enabled': ('boolean', True),
    'overdue_interval_days': ('integer', 3),
    'max_overdue_reminders': ('integer', 3),
    'manager_escalation_enabled': ('boolean', True),
    'escalation_after_days': ('integer', 2),
    'default_approval_days': ('integer', 5),
    **{'notify_on_' + x: ('boolean', True) for x in ('approval', 'correction', 'release', 'revision', 'integrity_failure')},
}
NAMES = ['gt_artwork_' + x for x in POLICY] + ['gt_artwork_timezone', 'gt_artwork_manager_id']


class Company(models.Model):
    _inherit = 'res.company'

    for key, (kind, default) in POLICY.items():
        locals()['gt_artwork_' + key] = (fields.Boolean if kind == 'boolean' else fields.Integer)(
            default=default, groups=GROUP)
    gt_artwork_timezone = fields.Selection([(tz, tz) for tz in pytz.all_timezones], default='UTC', required=True, groups=GROUP)
    gt_artwork_manager_id = fields.Many2one('res.users', groups=GROUP, domain=[('share', '=', False)])

    def _artwork_today(self, timestamp=None):
        self.ensure_one()
        instant = fields.Datetime.to_datetime(timestamp or fields.Datetime.now())
        return pytz.UTC.localize(instant).astimezone(pytz.timezone(self.sudo().gt_artwork_timezone or 'UTC')).date()

    @api.constrains(*NAMES)
    def _check_notification_policy(self):
        for company in self:
            for key, (kind, _) in POLICY.items():
                if kind == 'integer':
                    minimum = 1 if key in ('overdue_interval_days', 'default_approval_days') else 0
                    maximum = 20 if key == 'max_overdue_reminders' else 365
                    if not minimum <= company['gt_artwork_' + key] <= maximum:
                        raise ValidationError(f'{key.replace("_", " ").title()} must be between {minimum} and {maximum}.')
            manager = company.gt_artwork_manager_id
            if manager and (not manager.active or manager.share or company not in manager.company_ids or not manager.has_group(GROUP)):
                raise ValidationError('Select an active Artwork Manager authorized for this company.')

    def write(self, vals):
        if set(NAMES) & vals.keys():
            if not self.env.user.has_group(GROUP) or any(c not in self.env.companies for c in self):
                raise AccessError('Notification policy requires an authorized Artwork Manager.')
        return super().write(vals)


class Settings(models.TransientModel):
    _inherit = 'res.config.settings'

    for key, (kind, _) in POLICY.items():
        locals()['gt_artwork_' + key] = (fields.Boolean if kind == 'boolean' else fields.Integer)(
            related='company_id.gt_artwork_' + key, readonly=False, groups=GROUP)
    gt_artwork_timezone = fields.Selection(related='company_id.gt_artwork_timezone', readonly=False, groups=GROUP)
    gt_artwork_manager_id = fields.Many2one(related='company_id.gt_artwork_manager_id', readonly=False, groups=GROUP)


class NotificationPolicy(models.TransientModel):
    _name = 'gt.artwork.notification.policy'
    _description = 'Company Artwork Notification Policy'

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    for key, (kind, default) in POLICY.items():
        locals()['gt_artwork_' + key] = (fields.Boolean if kind == 'boolean' else fields.Integer)(default=default)
    gt_artwork_timezone = fields.Selection([(tz, tz) for tz in pytz.all_timezones], default='UTC', required=True)
    gt_artwork_manager_id = fields.Many2one('res.users', domain=[('share', '=', False)])

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        if not self.env.user.has_group(GROUP):
            raise AccessError('Only Artwork Managers can read notification policy.')
        company = self.env['res.company'].browse(values.get('company_id') or self.env.company.id)
        if company not in self.env.companies:
            raise AccessError('Company is unavailable.')
        values.update({name: company.sudo()[name].id if name == 'gt_artwork_manager_id' else company.sudo()[name]
                       for name in NAMES if name in names})
        return values

    @api.onchange('company_id')
    def _onchange_policy_company(self):
        if self.company_id in self.env.companies:
            for name in NAMES:
                self[name] = self.company_id.sudo()[name]

    def action_save(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group(GROUP) or self.company_id not in self.env.companies:
            raise AccessError('Notification policy requires an authorized company manager.')
        self.company_id.sudo().write({name: self[name].id if name == 'gt_artwork_manager_id' else self[name] for name in NAMES})
        return {'type': 'ir.actions.act_window_close'}
