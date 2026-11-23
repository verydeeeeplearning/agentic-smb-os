import hashlib
import json
from uuid import uuid4

from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, ValidationError

from odoo.addons.agentic_smb.models.control_record import IdempotencyConflict


class SmbFoundationCheck(models.Model):
    _name = 'smb.foundation.check'
    _description = 'SMB Foundation Diagnostic'
    _check_company_auto = True
    _rec_name = 'public_id'
    _order = 'started_at desc, id desc'

    public_id = fields.Char(required=True, readonly=True, copy=False, index=True)
    store_id = fields.Many2one('smb.store', required=True, readonly=True, ondelete='restrict', check_company=True, string='사업장')
    company_id = fields.Many2one('res.company', required=True, readonly=True, ondelete='restrict', index=True)
    actor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    request_id = fields.Char(required=True, readonly=True)
    started_at = fields.Datetime(required=True, readonly=True)
    finished_at = fields.Datetime(required=True, readonly=True)
    status = fields.Selection([('passed', 'Passed')], required=True, readonly=True)
    check_kind = fields.Selection([('store_access', 'Store access')], required=True, readonly=True)
    module_version = fields.Char(required=True, readonly=True)
    events = fields.Json(required=True, readonly=True)
    result = fields.Json(required=True, readonly=True)
    idempotency_key_hash = fields.Char(required=True, readonly=True)
    request_hash = fields.Char(required=True, readonly=True)

    _public_id_unique = models.Constraint('UNIQUE(public_id)', 'The diagnostic reference must be unique.')
    _idempotency_unique = models.Constraint(
        'UNIQUE(actor_id, idempotency_key_hash)', 'The idempotency key was already used.',
    )
    _time_order = models.Constraint('CHECK(finished_at >= started_at)', 'The finish time must follow the start time.')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('Diagnostic records can only be created by the diagnostic service.'))

    def write(self, vals):
        raise AccessError(self.env._('Diagnostic records cannot be modified.'))

    def unlink(self):
        raise AccessError(self.env._('Diagnostic records cannot be deleted.'))

    def _run_for_store(self, store, idempotency_key, request_id):
        if not self.env.user.has_group('agentic_smb.group_smb_user'):
            raise AccessError(self.env._('SMB access is required.'))
        store = store.with_env(self.env)
        store.ensure_one()
        store.check_access('read')
        if not store.active or store.company_id not in self.env.companies:
            raise AccessError(self.env._('An active, accessible store is required.'))
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
            raise ValidationError(self.env._('An idempotency key of at most 128 characters is required.'))
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
            raise ValidationError(self.env._('A server request identifier is required.'))

        key_hash = hashlib.sha256(idempotency_key.encode()).hexdigest()
        request_hash = hashlib.sha256(json.dumps(
            {'check_kind': 'store_access', 'store_ref': store.public_id},
            sort_keys=True, separators=(',', ':'),
        ).encode()).hexdigest()
        # Only this actor/key can be read with elevation; check current store access first.
        existing = self.sudo().search([
            ('actor_id', '=', self.env.uid), ('idempotency_key_hash', '=', key_hash),
        ], limit=1)
        if existing:
            return self._replay(existing, request_hash)

        started_at = fields.Datetime.now()
        observed = {'store_ref': store.public_id, 'active': store.active, 'revision': store.revision, 'company_match': True}
        result = {'store_access': 'passed', 'company_scope': 'passed', 'store_revision': store.revision}
        finished_at = fields.Datetime.now()
        events = [
            {'sequence': 1, 'kind': 'diagnostic.started', 'at': started_at.isoformat() + 'Z'},
            {'sequence': 2, 'kind': 'store.read', 'input': {'store_ref': store.public_id}, 'output': observed},
            {'sequence': 3, 'kind': 'diagnostic.finished', 'at': finished_at.isoformat() + 'Z', 'status': 'passed'},
        ]
        values = {
            'public_id': str(uuid4()), 'store_id': store.id, 'company_id': store.company_id.id,
            'actor_id': self.env.uid, 'request_id': request_id, 'started_at': started_at,
            'finished_at': finished_at, 'status': 'passed', 'check_kind': 'store_access',
            'module_version': '20.0.10.0.0', 'events': events, 'result': result,
            'idempotency_key_hash': key_hash, 'request_hash': request_hash,
        }
        try:
            with self.env.cr.savepoint():
                # Bypass the public create override only with server-built scalar values.
                check = super(SmbFoundationCheck, self.sudo()).create(values)
        except UniqueViolation as error:
            existing = self.sudo().search([
                ('actor_id', '=', self.env.uid), ('idempotency_key_hash', '=', key_hash),
            ], limit=1)
            if not existing:
                # A concurrent commit can be invisible to this repeatable-read snapshot.
                raise ConcurrencyError('Concurrent diagnostic creation requires a fresh transaction.') from error
            return self._replay(existing, request_hash)
        return check.with_env(self.env), False

    def _replay(self, existing, request_hash):
        if existing.request_hash != request_hash:
            raise IdempotencyConflict(self.env._('idempotency_conflict'))
        check = existing.with_env(self.env)
        check.check_access('read')
        return check, True

    def _as_payload(self):
        self.ensure_one()
        self.check_access('read')
        self.store_id.check_access('read')
        return {
            'check_ref': self.public_id,
            'store_ref': self.store_id.public_id,
            'request_id': self.request_id,
            'status': self.status,
            'kind': self.check_kind,
            'started_at': self.started_at.isoformat() + 'Z',
            'finished_at': self.finished_at.isoformat() + 'Z',
            'module_version': self.module_version,
            'result': self.result,
            'events': self.events,
            'boundary': {'model': 'not_run', 'external_effects': 'none', 'trace_kind': 'foundation_diagnostic'},
        }


class StoreFoundationCheck(models.Model):
    _inherit = 'smb.store'

    def action_run_foundation_check(self):
        self.ensure_one()
        check, _replayed = self.env['smb.foundation.check']._run_for_store(
            self, idempotency_key=str(uuid4()), request_id=str(uuid4()),
        )
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Foundation diagnostic'),
            'res_model': 'smb.foundation.check',
            'res_id': check.id,
            'view_mode': 'form',
            'target': 'current',
        }
