"""Route-free helpers for bearer endpoints contributed by product addons."""

from uuid import uuid4

from psycopg2.errors import UniqueViolation

from odoo.exceptions import AccessError, ConcurrencyError, MissingError, ValidationError
from odoo.http import request

from ..controllers.foundation import SessionController
from ..models.control_record import BOUNDARY, REQUEST_REF, ControlError, identifier, role


class BundleController(SessionController):
    def _control_call(self, group, callback, *, boundary=None):
        request_id = str(uuid4())
        context_token = REQUEST_REF.set(request_id)
        try:
            # Odoo's bearer authenticator permits a browser fallback; these service routes do not.
            if not request.httprequest.headers.get('Authorization', '').lower().startswith('bearer '):
                raise ControlError('bearer_required', 401)
            role(request.env, group)
            with request.env.cr.savepoint():
                data = callback()
            return {'ok': True, 'data': data, 'request_id': request_id,
                    'boundary': dict(BOUNDARY if boundary is None else boundary)}
        except UniqueViolation as exc:
            raise ConcurrencyError('Concurrent control API request requires retry.') from exc
        except ControlError as exc:
            return {'ok': False, 'error': {'code': exc.code, 'status': exc.status}, 'request_id': request_id}
        except (AccessError, MissingError):
            return {'ok': False, 'error': {'code': 'not_found', 'status': 404}, 'request_id': request_id}
        except (ValidationError, TypeError, ValueError):
            return {'ok': False, 'error': {'code': 'invalid_request', 'status': 422}, 'request_id': request_id}
        finally:
            REQUEST_REF.reset(context_token)

    def _control_record(self, model, reference):
        identifier(reference)
        record = request.env[model].search([('public_id', '=', reference)], limit=1)
        if not record:
            raise MissingError('Resource unavailable.')
        return record._scope()

    def _fields(self, body, required, optional=()):
        if set(body) - set(required) - set(optional) or not set(required) <= set(body):
            raise ControlError('invalid_fields', 422)
