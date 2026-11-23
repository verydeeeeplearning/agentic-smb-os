import hashlib
import hmac
import json
import re
from functools import wraps
from contextvars import ContextVar
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.exceptions import ConcurrencyError
from psycopg2.errors import UniqueViolation
from odoo.tools import SQL


MODE = 'synthetic'
TOOL = 'synthetic.spend'
TARGET = 'synthetic-supplier'
VERSION = '20.0.13.4.0'
BOUNDARY = {'execution_mode': MODE, 'model': 'not_run', 'real_provider_called': False, 'accounting_posted': False, 'stock_moved': False}
REQUEST_REF = ContextVar('smb_control_request', default=None)


class IdempotencyConflict(ValidationError):
    pass


class ControlError(ValidationError):
    def __init__(self, code, status=409):
        self.code, self.status = code, status
        super().__init__(code)


class BigEpoch(fields.Integer):
    _column_type = ('int8', 'int8')

    def convert_to_read(self, value, record, use_display_name=True):
        return int(value or 0)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value):
        raise ControlError('invalid_identifier', 422)
    return value


def money(value, zero=False):
    if not isinstance(value, str) or not re.fullmatch(r'0|[1-9][0-9]{0,18}', value):
        raise ControlError('invalid_amount', 422)
    number = int(value)
    if number > 9223372036854775807 or (not zero and number == 0):
        raise ControlError('invalid_amount', 422)
    return number


def now(env):
    env.cr.execute("SELECT clock_timestamp() AT TIME ZONE 'UTC'")
    return env.cr.fetchone()[0]


def iso(value):
    return value.isoformat() + 'Z' if value else None


def role(env, name):
    group = name if '.' in name else 'agentic_smb.group_smb_' + name
    if not env.user.has_group(group):
        raise ControlError('role_forbidden', 403)


def token(env, *parts):
    # Only the server reads the existing DB secret; capability plaintext is never persisted.
    secret = env['ir.config_parameter'].sudo().get_str('database.secret')
    if not secret:
        raise ControlError('server_secret_unavailable', 503)
    return hmac.new(secret.encode(), canonical(parts).encode(), hashlib.sha256).hexdigest()


def signature(env, payload):
    secret = env['ir.config_parameter'].sudo().get_str('agentic_smb.i2_receipt_secret')
    if not secret:
        raise ControlError('synthetic_provider_unconfigured', 503)
    return hmac.new(secret.encode(), canonical(payload).encode(), hashlib.sha256).hexdigest()


def atomic(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        context_token = REQUEST_REF.set(str(uuid4())) if REQUEST_REF.get() is None else None
        try:
            with self.env.cr.savepoint():
                return method(self, *args, **kwargs)
        except UniqueViolation as exc:
            raise ConcurrencyError('Concurrent control request requires a fresh transaction.') from exc
        finally:
            if context_token is not None:
                REQUEST_REF.reset(context_token)
    return wrapped


def lookup(env, route, key, body):
    key_hash = hashlib.sha256(identifier(key).encode()).hexdigest()
    request_hash = digest(body)
    # The caller checks current resource ACL before entering this actor-scoped cache.
    record = env['smb.control.request'].sudo().search([
        ('actor_id', '=', env.uid), ('route_key', '=', route), ('key_hash', '=', key_hash),
    ], limit=1)
    if record and record.request_hash != request_hash:
        raise ControlError('idempotency_conflict')
    return record, key_hash, request_hash


def remember(env, store, route, key_hash, request_hash, payload):
    safe = {k: v for k, v in payload.items() if k not in ('lease_token', 'dispatch_token')}
    env['smb.control.request']._make(store, {
        'actor_id': env.uid, 'route_key': route, 'key_hash': key_hash,
        'request_hash': request_hash, 'response_payload': safe,
    })


class SmbControlRecord(models.AbstractModel):
    _name = 'smb.control.record'
    _description = 'Protected I2 control-plane record'
    _check_company_auto = True
    _rec_name = 'public_id'

    public_id = fields.Char(required=True, readonly=True, copy=False, index=True)
    store_id = fields.Many2one('smb.store', required=True, readonly=True, ondelete='restrict', check_company=True, index=True, string='사업장')
    company_id = fields.Many2one('res.company', required=True, readonly=True, ondelete='restrict', index=True)

    _public_unique = models.Constraint('UNIQUE(public_id)', 'The control reference must be unique.')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('Use the scoped control service.'))

    def write(self, vals):
        raise AccessError(self.env._('Control records cannot be edited directly.'))

    def unlink(self):
        raise AccessError(self.env._('Control history cannot be deleted.'))

    def _make(self, store, values, *, public_id=None):
        # Private callers validate input and build scalar values after current store ACL checks.
        if public_id and not self.env.su:
            raise ControlError('record_reference_internal', 403)
        return super(SmbControlRecord, self.sudo()).create(dict(
            values, public_id=identifier(public_id) if public_id else str(uuid4()), store_id=store.id, company_id=store.company_id.id,
        )).with_env(self.env)

    def _set(self, values):
        return super(SmbControlRecord, self.sudo()).write(values)

    def _scope(self, active=False):
        record = self.with_user(self.env.user)
        record.ensure_one()
        record.check_access('read')
        record.store_id.check_access('read')
        if (record.env.user not in record.store_id.sudo().member_ids or record.company_id not in record.env.companies
                or (active and not record.store_id.active)):
            raise ControlError('store_unavailable', 403)
        return record

    def _lock(self):
        self.check_access('read')
        self.flush_recordset()
        self.env.cr.execute(SQL('SELECT id FROM %s WHERE id = %s FOR UPDATE', SQL.identifier(self._table), self.id))
        self.invalidate_recordset()

    def _event(self, kind, payload=None, goal=None, operation=None):
        metadata = dict(payload or {})
        links = {}
        if goal:
            metadata.update(goal_revision=goal.revision, lease_epoch=goal.lease_epoch,
                            thread_ref=goal.runtime_thread_id, snapshot_ref=goal.deployment_snapshot_id.public_id)
            links['goal_id'] = goal.id
        if operation:
            links['operation_id'] = operation.id
        return self.env['smb.control.event']._make(self.store_id, {
            'kind': kind, 'payload': metadata, 'actor_id': self.env.uid,
            'request_id': REQUEST_REF.get() or str(uuid4()),
            'observed_at': now(self.env), 'module_version': VERSION, **links,
        })
