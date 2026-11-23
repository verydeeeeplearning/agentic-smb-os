from urllib.parse import urlsplit

from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request
from odoo.addons.agentic_smb.api.records import ControlError

from ..mcp_protocol import LIMIT, ProtocolError, error, parse, result


class McpController(http.Controller):
    @http.route('/smb/mcp/v1', type='http', auth='bearer', bearer_scope='smb_mcp', csrf=False, methods=['POST'],
                max_content_length=LIMIT)
    def mcp(self, **_query):
        incoming = request.httprequest
        authorization = incoming.headers.get('Authorization', '')
        headers = [('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff')]
        request_id = None
        try:
            if not authorization.lower().startswith('bearer ') or not 1 <= len(authorization[7:].strip()) <= 256:
                raise ProtocolError(-32001, 'bearer_required', 401)
            if origin := incoming.headers.get('Origin'):
                base = urlsplit(request.env['ir.config_parameter'].sudo().get_str('web.base.url'))
                if origin != f'{base.scheme}://{base.netloc}':
                    raise ProtocolError(-32003, 'origin_not_allowed', 403)
            if incoming.mimetype != 'application/json' or incoming.args:
                raise ProtocolError(-32600, 'invalid_content_type', 415)
            if (incoming.content_length or 0) > LIMIT:
                raise ProtocolError(-32600, 'request_too_large', 413)
            request_id, method, params = parse(incoming.get_data())
            client = request.env['smb.mcp.client']._authenticate(authorization[7:].strip())
            value, session = client._dispatch(method, params, request_id, incoming.headers.get('MCP-Session-Id'),
                                               incoming.headers.get('MCP-Protocol-Version'))
            if value is None:
                return request.make_response('', status=202, headers=headers)
            if session:
                headers.append(('MCP-Session-Id', session))
            return request.make_json_response(result(request_id, value), headers=headers)
        except ProtocolError as denied:
            return request.make_json_response(error(request_id, denied.code, str(denied)), headers=headers, status=denied.status)
        except (AccessError, ControlError):
            return request.make_json_response(error(request_id, -32003, 'access_denied'), headers=headers, status=403)
