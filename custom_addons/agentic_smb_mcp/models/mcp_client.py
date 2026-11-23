import hashlib
from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models
from odoo.fields import Domain

from odoo.addons.agentic_smb.api.records import ControlError, LIMITS, atomic, canonical, digest, now
from odoo.addons.agentic_smb.api.registries import enabled_packs, read_business_tool

from ..mcp_protocol import METHODS, ProtocolError, initialize

SCOPE = 'smb_mcp'
PROPOSALS = {
    'propose_pack_run': ('pack.run', {'version_ref': {'type': 'string'}, 'subject': {'type': 'object'}}),
    'propose_replenishment_goal': ('replenishment.goal', {
        'environment_ref': {'type': 'string'},
        'target_qty': {'type': 'integer', 'minimum': 1, 'maximum': LIMITS['replenishment.max_quantity']},
        'deadline': {'type': 'string', 'format': 'date-time'}}),
}
PROPOSAL_FUNCTIONS = {'pack.run': ('owner',), 'replenishment.goal': ('purchasing', 'stock')}


def schema(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


def _arguments(tool):
    prop = {}
    for name, rule in tool.arguments.items():
        kind = rule['type']
        if kind == 'date':
            prop[name] = {'type': 'string', 'format': 'date'}
        elif kind == 'period':
            prop[name] = schema({key: {'type': 'string', 'format': 'date'} for key in ('from', 'to')})
            prop[name]['description'] = f'최대 {rule["days"]}일'
        elif kind == 'choice':
            prop[name] = {'type': 'string', 'enum': rule['choices']}
        elif kind == 'refs':
            prop[name] = {'type': 'array', 'maxItems': rule['count'], 'items': {'type': 'string', 'maxLength': 64}}
        else:
            prop[name] = {'type': 'integer', 'minimum': rule['min'], 'maximum': rule['max']}
    return schema(prop)


def _human(env, user, store, keys=()):
    env['smb.job.function']._require(user, store, keys, 'call')
    groups = env.ref('agentic_smb.privilege_smb_service').sudo().group_ids
    if not set(user._get_group_ids()).isdisjoint(groups.ids):
        raise ControlError('mcp_human_required', 403)


class McpClient(models.Model):
    _name = 'smb.mcp.client'
    _inherit = 'smb.control.record'
    _description = '외부 Agent 연결'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True)
    user_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    key_id = fields.Many2one('res.users.apikeys', readonly=True, ondelete='set null', groups='base.group_system')
    fingerprint = fields.Char(required=True, readonly=True, groups='base.group_system', index=True)
    expires_at = fields.Datetime(required=True, readonly=True)
    revoked_at = fields.Datetime(readonly=True)
    minute_at = fields.Datetime(readonly=True)
    minute_count = fields.Integer(readonly=True)
    day_at = fields.Date(readonly=True)
    day_count = fields.Integer(readonly=True)

    _key_unique = models.Constraint('UNIQUE(fingerprint)', 'A key opens one connection.')

    def _access_domain(self, operation):
        domain = super()._access_domain(operation)
        if operation != 'read' or self.env.su or domain.is_false():
            return domain
        roles = self.env['smb.role.assignment'].sudo().search([('user_id', '=', self.env.uid), ('active', '=', True),
            ('template_id.active', '=', True), ('template_id.function_ids.code', '=', 'R1')])
        company_roles = roles.filtered(lambda item: item.template_id.scope == 'company')
        return domain & (Domain('user_id', '=', self.env.uid) | Domain('company_id', 'in', company_roles.company_id.ids) |
                         Domain('store_id', 'in', (roles - company_roles).store_ids.ids))

    @api.model
    @atomic
    def _issue(self, store, name, days):
        store = store.with_env(self.env)
        store.check_access('read')
        _human(self.env, self.env.user, store)
        if (store.company_id not in self.env.companies or not isinstance(name, str) or not 1 <= len(name.strip()) <= 100
                or type(days) is not int or not 1 <= days <= 90):
            raise ControlError('mcp_client_invalid', 422)
        expiry = now(self.env) + timedelta(days=days)
        native_name = f'MCP {name.strip()} {uuid4().hex[:8]}'
        keys = self.env['res.users.apikeys']
        key = keys._generate(SCOPE, native_name, expiry)
        native = keys.sudo().search([('name', '=', native_name), ('user_id', '=', self.env.uid), ('scope', '=', SCOPE)], limit=1)
        if not native:
            raise ControlError('mcp_key_unavailable')
        client = self._make(store, {'name': name.strip(), 'user_id': self.env.uid, 'expires_at': expiry,
            'fingerprint': hashlib.sha256(key.encode()).hexdigest(), 'key_id': native.id})
        client._event('mcp.client.issued', {'client_ref': client.public_id})
        return key

    @api.model
    def _authenticate(self, key):
        client = self.sudo().search([('fingerprint', '=', hashlib.sha256(key.encode()).hexdigest()),
            ('user_id', '=', self.env.uid), ('revoked_at', '=', False), ('key_id', '!=', False)], limit=1)
        if not client or client.expires_at <= now(self.env):
            raise ProtocolError(-32001, 'key_unavailable', 401)
        _human(self.env, self.env.user, client.store_id)
        return client

    @atomic
    def action_revoke(self):
        client = self._scope()
        if client.user_id != self.env.user:
            self.env['smb.job.function']._require(self.env.user, client.store_id, ('owner',), 'decide')
        client._lock()
        if not client.revoked_at:
            client.sudo().key_id._remove()
            client._set({'revoked_at': now(self.env), 'key_id': False})
            client._event('mcp.client.revoked', {'client_ref': client.public_id})
        return True

    def _charge(self, stamp):
        minute, day = stamp.replace(second=0, microsecond=0), stamp.date()
        this_minute = self.minute_count if self.minute_at == minute else 0
        today = self.day_count if self.day_at == day else 0
        if this_minute >= 30 or today >= 1000:
            raise ProtocolError(-32029, 'request_limit', 429)
        self._set({'minute_at': minute, 'minute_count': this_minute + 1, 'day_at': day, 'day_count': today + 1})

    def _tools(self):
        tools = {}
        user = self.env.user
        env = self.with_user(user).with_context(allowed_company_ids=[self.company_id.id]).env
        for pack in enabled_packs(env).packs:
            if pack.kind != 'reads':
                continue
            for tool in pack.tools:
                try:
                    _human(env, user, self.store_id, (tool.function,))
                except ControlError:
                    continue
                tools[tool.key] = {'name': tool.key, 'description': tool.summary, 'inputSchema': _arguments(tool),
                    'annotations': {'readOnlyHint': True}}
        for name, (kind, arguments) in PROPOSALS.items():
            try:
                _human(env, user, self.store_id, PROPOSAL_FUNCTIONS[kind])
                env['smb.agent.proposal']._operation(kind)
            except ControlError:
                continue
            tools[name] = {'name': name, 'description': '결정함에 제안을 남깁니다. 실행에는 사용자의 확인이 필요합니다.',
                'inputSchema': schema(arguments), 'annotations': {'readOnlyHint': False, 'destructiveHint': False}}
        return tools

    def _dispatch(self, method, params, request_id, session_ref, version):
        self._lock()
        stamp = now(self.env)
        if self.revoked_at or not self.key_id or self.expires_at <= stamp:
            raise ProtocolError(-32001, 'key_unavailable', 401)
        self._charge(stamp)
        sessions = self.env['smb.mcp.session'].sudo()
        if method == 'initialize':
            if session_ref:
                raise ProtocolError(-32602, 'session_already_initialized')
            reply = initialize(params)
            session = sessions._make(self.store_id, {'client_id': self.id, 'last_request_at': stamp,
                                                     'version': reply['protocolVersion']})
            return reply, session.public_id
        if not session_ref:
            raise ProtocolError(-32602, 'session_required')
        session = sessions.search([('client_id', '=', self.id), ('public_id', '=', session_ref)], limit=1)
        if not session or session.last_request_at <= stamp - timedelta(hours=1):
            raise ProtocolError(-32004, 'session_unavailable', 404)
        if version and version != session.version:
            raise ProtocolError(-32602, 'protocol_version_unsupported')
        session._set({'last_request_at': stamp})
        if method not in METHODS:
            raise ProtocolError(-32601, 'method_not_found', 200)
        if method == 'notifications/initialized':
            session._set({'ready': True})
            return None, None
        if method == 'ping':
            return {}, None
        if not session.ready:
            raise ProtocolError(-32002, 'session_not_ready', 200)
        tools = self._tools()
        if method == 'tools/list':
            if set(params) - {'_meta'}:
                raise ProtocolError(-32602, 'invalid_list_parameters', 200)
            return {'tools': list(tools.values())}, None
        name = params.get('name')
        arguments = params.get('arguments', {})
        if set(params) - {'name', 'arguments', '_meta'} or not isinstance(name, str) or name not in tools or not isinstance(arguments, dict):
            raise ProtocolError(-32602, 'tool_unavailable', 200)
        try:
            with self.env.cr.savepoint():
                data = self._call(session, name, arguments, request_id)
        except ControlError as error:
            return {'content': [{'type': 'text', 'text': error.code}], 'isError': True}, None
        return {'content': [{'type': 'text', 'text': canonical(data)}], 'structuredContent': data, 'isError': False}, None

    def _call(self, session, name, args, request_id):
        env = self.with_user(self.env.user).with_context(allowed_company_ids=[self.company_id.id]).env
        store = self.store_id.with_env(env)
        if name in PROPOSALS:
            kind, _schema = PROPOSALS[name]
            _human(env, env.user, store, PROPOSAL_FUNCTIONS[kind])
            ref = digest([self.public_id, session.public_id, request_id])
            proposal = env['smb.agent.proposal']._new(store, kind, args, ref, source_ref=session.public_id)
            return {'proposal_ref': proposal.public_id, 'status': proposal.status}
        if session.read_count >= 30:
            raise ControlError('mcp_read_limit', 429)
        data = read_business_tool(env, env.user, store, name, args)
        length = len(canonical(data).encode())
        if session.read_bytes + length > 262_144:
            raise ControlError('mcp_read_limit', 429)
        session._set({'read_count': session.read_count + 1, 'read_bytes': session.read_bytes + length})
        self._event('mcp.tool.read', {'client_ref': self.public_id, 'session_ref': session.public_id,
            'tool': name, 'scope_hash': data['scope_hash'], 'rows': len(data['rows']), 'bytes': length})
        return data


class McpSession(models.Model):
    _name = 'smb.mcp.session'
    _inherit = 'smb.control.record'
    _description = '외부 Agent 접속 세션'

    client_id = fields.Many2one('smb.mcp.client', required=True, readonly=True, check_company=True, ondelete='cascade')
    version = fields.Char(required=True, readonly=True)
    ready = fields.Boolean(readonly=True)
    last_request_at = fields.Datetime(required=True, readonly=True, index=True)
    read_count = fields.Integer(readonly=True)
    read_bytes = fields.Integer(readonly=True)
