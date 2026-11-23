import logging
from uuid import uuid4

from odoo import api, fields, models

from ..config_contract import KINDS, check_key, config_hash, validators_for
from .control_record import ControlError, atomic, lookup, now, remember, role
from .tool_pack import installed_modules


_logger = logging.getLogger(__name__)
_KINDS = [
    ('data_format', '자료 형식'), ('workflow', '워크플로'), ('business_rule', '업무 규칙'),
    ('role_assignment', '역할 지정'), ('display_name', '표시 이름'),
]


class ConfigItem(models.Model):
    _name = 'smb.config.item'
    _inherit = 'smb.control.record'
    _description = '고객 구성 항목'
    _order = 'store_id, kind, key'

    kind = fields.Selection(_KINDS, required=True, readonly=True, index=True)
    key = fields.Char(required=True, readonly=True)
    state = fields.Selection([('active', '사용 중'), ('retired', '사용 종료')], required=True, default='active', readonly=True)
    revision = fields.Integer(required=True, readonly=True, default=0)
    content_hash = fields.Char(readonly=True)
    current_revision_id = fields.Many2one('smb.config.revision', readonly=True, ondelete='restrict', check_company=True)
    source_model = fields.Char(readonly=True)
    source_id = fields.Integer(readonly=True)

    _identity = models.Constraint('UNIQUE(store_id, kind, key)', 'A store may only have one configuration item per kind and key.')

    def _check_store(self, store, *, active=True):
        store.ensure_one()
        if not self.env.su:
            role(self.env, 'manager')
            store = store.with_user(self.env.user)
            store.check_access('read')
            if self.env.user not in store.sudo().member_ids or store.company_id not in self.env.companies:
                raise ControlError('store_unavailable', 403)
        if active and not store.active:
            raise ControlError('store_unavailable', 403)

    def _by_key(self, store, kind, key):
        return self.sudo().search([('store_id', '=', store.id), ('kind', '=', kind), ('key', '=', key)], limit=1).with_env(self.env)

    @api.model
    @atomic
    def _track(self, store, kind, key, payload, schema_version, reason, expected_revision, request_key, *, source=None):
        self._check_store(store)
        try:
            check_key(kind, key)
            if not isinstance(payload, dict):
                raise ValueError('payload')
            content_hash = config_hash(payload)
        except (ValueError, TypeError) as error:
            raise ControlError('config_content_invalid', 422) from error
        if (type(schema_version) is not int or schema_version < 1 or type(expected_revision) is not int
                or not isinstance(reason, str) or not reason.strip()):
            raise ControlError('config_content_invalid', 422)
        if source is not None:
            source.ensure_one()
            if (('company_id' in source._fields and source.company_id != store.company_id)
                    or ('store_id' in source._fields and source.store_id != store)):
                raise ControlError('config_source_scope', 403)
        source_values = {'source_model': source._name if source is not None else False, 'source_id': source.id if source is not None else 0}
        route = f'config.track:{store.public_id}:{kind}:{key}'
        cached, kh, rh = lookup(self.env, route, request_key, [payload, schema_version, reason, expected_revision, source_values])
        revisions = self.env['smb.config.revision']
        if cached:
            return revisions.search([('public_id', '=', cached.response_payload['revision_ref'])], limit=1)

        store.sudo().lock_for_update(allow_referencing=True)
        item = self._by_key(store, kind, key)
        if (item.revision if item else 0) != expected_revision:
            raise ControlError('config_revision_conflict')
        if not item:
            item = self._make(store, {'kind': kind, 'key': key, **source_values})
        current = item.current_revision_id
        if current and (item.source_model, item.source_id) != (source_values['source_model'], source_values['source_id']):
            raise ControlError('config_source_conflict')
        if not current or current.content_hash != content_hash or current.schema_version != schema_version:
            current = revisions._make(store, {
                'item_id': item.id, 'number': item.revision + 1, 'payload': payload, 'content_hash': content_hash,
                'schema_version': schema_version, 'reason': reason.strip(), 'author_id': self.env.uid, 'recorded_at': now(self.env),
            })
            item._set({'state': 'active', 'revision': current.number, 'current_revision_id': current.id, 'content_hash': content_hash})
            item._event('config.revised', {'kind': kind, 'key': key, 'revision': current.number, 'hash': content_hash})
        elif item.state == 'retired':
            item._set({'state': 'active'})
            item._event('config.reactivated', {'kind': kind, 'key': key, 'revision': current.number})
        remember(self.env, store, route, kh, rh, {'revision_ref': current.public_id})
        return current

    def _track_source(self, store, kind, key, payload, source):
        item = self._by_key(store, kind, key)
        if (item and item.state == 'active' and item.content_hash == config_hash(payload)
                and (item.source_model, item.source_id) == (source._name, source.id)):
            return item.current_revision_id
        revision = item.revision or 0
        return self._track(store, kind, key, payload, 1, '원본 변경 반영', revision, str(uuid4()), source=source)

    @atomic
    def _retire(self):
        self.ensure_one()
        self._check_store(self.store_id, active=False)
        self._lock()
        if self.state != 'retired':
            self._set({'state': 'retired'})
            self._event('config.retired', {'kind': self.kind, 'key': self.key, 'revision': self.revision})

    @api.model
    def _invalid_items(self):
        validators = validators_for(installed_modules(self.env))
        invalid = []
        for item in self.search([('state', '=', 'active')]):
            codes = set()
            for validate in validators.get(item.kind, ()):
                try:
                    with self.env.cr.savepoint(flush=False):
                        codes.update(validate(item))
                except Exception as error:
                    _logger.warning('configuration validator failed for %s: %s', item.public_id, type(error).__name__)
                    codes.add('validator_failed')
            invalid.extend({'kind': item.kind, 'key': item.key, 'code': code} for code in sorted(codes))
        return invalid

    @api.model
    def _sync_all(self):
        if not self.env.su:
            raise ControlError('config_backfill_internal', 403)
        definitions = self.env['smb.agent.definition'].search([('workflow_ref', '!=', False), ('store_id.active', '=', True)])
        assignments = self.env['smb.role.assignment'].search([])
        for record in (*definitions, *assignments):
            try:
                with self.env.cr.savepoint():
                    record._track_configuration()
            except Exception as error:
                _logger.warning('configuration backfill failed for %s,%s: %s', record._name, record.id, type(error).__name__)


class ConfigRevision(models.Model):
    _name = 'smb.config.revision'
    _inherit = 'smb.control.record'
    _description = '고객 구성 변경 기록'
    _order = 'item_id, number'

    item_id = fields.Many2one('smb.config.item', required=True, readonly=True, ondelete='restrict', check_company=True)
    number = fields.Integer(required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    content_hash = fields.Char(required=True, readonly=True)
    schema_version = fields.Integer(required=True, readonly=True)
    reason = fields.Char(required=True, readonly=True)
    author_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    recorded_at = fields.Datetime(required=True, readonly=True)

    _unique_number = models.Constraint('UNIQUE(item_id, number)', 'A configuration revision number cannot be reused.')

    def _set(self, values):
        raise ControlError('config_revision_immutable')


assert {kind for kind, _label in _KINDS} == KINDS
