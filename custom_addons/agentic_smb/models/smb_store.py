from uuid import uuid4

import pytz

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class SmbStore(models.Model):
    _name = 'smb.store'
    _description = '사업장'
    _check_company_auto = True
    _order = 'name, id'

    name = fields.Char(required=True)
    public_id = fields.Char(required=True, readonly=True, copy=False, index=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company,
        ondelete='restrict', index=True,
    )
    timezone = fields.Char(required=True, default='Asia/Seoul')
    member_ids = fields.Many2many(
        'res.users', 'smb_store_user_rel', 'store_id', 'user_id',
        string='Assigned users', groups='agentic_smb.group_smb_manager',
    )
    active = fields.Boolean(default=True)
    revision = fields.Integer(required=True, readonly=True, default=1, copy=False)

    _public_id_unique = models.Constraint('UNIQUE(public_id)', 'The store reference must be unique.')
    _revision_positive = models.Constraint('CHECK(revision >= 1)', 'The revision must be positive.')

    @api.constrains('company_id', 'member_ids')
    def _check_members(self):
        for store in self:
            if any(user.share or store.company_id not in user.company_ids for user in store.member_ids):
                raise ValidationError(self.env._('Assigned users must be internal users of the store company.'))

    @api.constrains('timezone')
    def _check_timezone(self):
        if any(store.timezone not in pytz.all_timezones_set for store in self):
            raise ValidationError(self.env._('Select a valid timezone.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._require_manager()
        prepared = []
        for vals in vals_list:
            if {'public_id', 'revision'} & vals.keys():
                raise AccessError(self.env._('Store references and revisions are assigned by the server.'))
            values = dict(vals, public_id=str(uuid4()), revision=1)
            values['member_ids'] = [*vals.get('member_ids', []), Command.link(self.env.uid)]
            prepared.append(values)
        stores = super().create(prepared)
        self.env['smb.role.assignment']._link_new_stores(stores)
        worker = self.env['res.users'].sudo().search([('login', '=', 'svc_build_worker')], limit=1)
        if worker and worker.has_group('agentic_smb.group_smb_build_worker'):
            eligible = stores.filtered(lambda store: store.company_id in worker.company_ids)
            if eligible:
                eligible.sudo().write({'member_ids': [Command.link(worker.id)]})
        return stores

    def write(self, vals):
        self._require_manager()
        self.check_access('write')
        if {'public_id', 'revision', 'company_id'} & vals.keys():
            raise AccessError(self.env._('Store identity and company cannot be changed.'))
        for store in self:
            super(SmbStore, store).write(dict(vals, revision=store.revision + 1))
        return True

    def unlink(self):
        raise AccessError(self.env._('Archive stores instead of deleting them.'))

    def _require_manager(self):
        if not self.env.su and not self.env.user.has_group('agentic_smb.group_smb_manager'):
            raise AccessError(self.env._('Only store managers can manage stores.'))

    def _as_payload(self):
        self.ensure_one()
        self.check_access('read')
        return {
            'store_ref': self.public_id,
            'name': self.name,
            'timezone': self.timezone,
            'active': self.active,
            'revision': self.revision,
        }
