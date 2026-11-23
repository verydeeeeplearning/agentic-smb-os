import re
from uuid import UUID, uuid4

from odoo import http
from odoo.exceptions import AccessError, MissingError, ValidationError
from odoo.http import request

from ..models.control_record import IdempotencyConflict


class SessionController(http.Controller):
    """Common session response and query handling."""

    def _response(self, payload, status=200, request_id=None):
        return request.make_json_response(
            payload,
            status=status,
            headers=[
                ('Cache-Control', 'no-store'),
                ('X-Request-ID', request_id or str(uuid4())),
                ('X-Content-Type-Options', 'nosniff'),
            ],
        )

    def _serve(self, callback, *, resource=False):
        request_id = str(uuid4())
        if not request.env.user.has_group('agentic_smb.group_smb_user'):
            return self._response({'error': {'code': 'forbidden'}}, 403, request_id)
        try:
            with request.env.cr.savepoint():
                payload, status = callback(request_id)
            return self._response(payload, status, request_id)
        except IdempotencyConflict:
            return self._response({'error': {'code': 'idempotency_conflict'}}, 409, request_id)
        except (AccessError, MissingError):
            code, status = ('not_found', 404) if resource else ('forbidden', 403)
            return self._response({'error': {'code': code}}, status, request_id)
        except ValidationError:
            return self._response({'error': {'code': 'invalid_request'}}, 422, request_id)

    def _check_query(self, allowed=()):
        args = request.httprequest.args
        if set(args) - set(allowed) or any(len(args.getlist(key)) != 1 for key in args):
            raise ValidationError('Unexpected or repeated query parameters.')


class FoundationController(SessionController):
    """Session endpoint for store lists."""

    @http.route('/smb/v1/stores', type='http', auth='user', methods=['GET'], readonly=True)
    def stores(self, **kwargs):
        def read_stores(request_id):
            self._check_query(('active', 'limit', 'cursor'))
            args = request.httprequest.args
            if args.get('active', 'true') not in ('true', 'false'):
                raise ValidationError('Invalid active filter.')
            raw_limit = args.get('limit', '100')
            if not re.fullmatch(r'[0-9]{1,3}', raw_limit) or not 1 <= int(raw_limit) <= 100:
                raise ValidationError('Invalid page size.')
            limit = int(raw_limit)
            domain = [('active', '=', args.get('active', 'true') == 'true')]
            if cursor := args.get('cursor'):
                try:
                    cursor = str(UUID(cursor))
                except ValueError as exc:
                    raise ValidationError('Invalid cursor.') from exc
                domain.append(('public_id', '>', cursor))
            stores = request.env['smb.store'].with_context(active_test=False).search(
                domain, order='public_id', limit=limit + 1,
            )
            items = []
            for store in stores[:limit]:
                item = store._as_payload()
                item['store_id'] = item.pop('store_ref')
                items.append(item)
            return {
                'items': items,
                'next_cursor': stores[limit - 1].public_id if len(stores) > limit else None,
            }, 200

        return self._serve(read_stores)
