"""The HTTP edge of the model gateway: POST /v1/responses with a tenant's bearer token, and nothing else.

It translates between HTTP and the RelayModelCall use case. It reads the bearer token, bounds the body, maps errors to
the status codes and error shape an OpenAI client understands, and logs neither tokens nor request bodies."""

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol
from urllib.parse import urlsplit

from saas.application.dtos import RelayRequest, RelayResult
from saas.application.errors import (GatewayAccountInactiveError, GatewayAuthenticationError, InvalidModelRequestError,
                                     ModelBudgetExceededError, ModelNotPricedError, ProviderUnavailableError)
from saas.domain.secret import Secret

_logger = logging.getLogger(__name__)
_PATH = '/v1/responses'
_LOOPBACK = ('127.0.0.1', 'localhost', '::1')
DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024
_DRAIN_LIMIT_BYTES = 16 * 1024 * 1024  # an oversized body is read and dropped up to here, so the refusal reaches the client
_REQUEST_TIMEOUT_SECONDS = 150  # longer than the provider timeout, so the provider fails first


class Relay(Protocol):
    def execute(self, request: RelayRequest) -> RelayResult: ...


def _error(status: int, message: str, code: str, kind: str = 'invalid_request_error', *, retry: bool | None = None) -> tuple[int, dict, dict]:
    headers = {} if retry is None else {'x-should-retry': 'true' if retry else 'false'}
    return status, {'error': {'message': message, 'type': kind, 'code': code}}, headers


def _bearer_token(header: str | None) -> str | None:
    scheme, _, value = (header or '').partition(' ')
    value = value.strip()
    return value if scheme.lower() == 'bearer' and value and ' ' not in value else None


class ModelGatewayServer:
    def __init__(self, relay: Relay, *, host: str = '127.0.0.1', port: int = 8090, max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
                 allow_remote: bool = False):
        if host not in _LOOPBACK and not allow_remote:
            raise ValueError('the gateway listens on this machine only unless remote access is asked for')
        handler = self._handler(relay, max_body_bytes)
        self._server = ThreadingHTTPServer((host, port), handler)
        self._server.daemon_threads = True
        self._serving = False

    @property
    def address(self) -> tuple[str, int]:
        return self._server.server_address[:2]

    def serve_forever(self) -> None:
        self._serving = True
        self._server.serve_forever(poll_interval=0.05)

    def close(self) -> None:
        if self._serving:  # shutdown() waits for the serving loop, so it would never return for a server that was not started
            self._server.shutdown()
        self._server.server_close()

    @staticmethod
    def _handler(relay: Relay, max_body_bytes: int):
        class Handler(BaseHTTPRequestHandler):
            timeout = _REQUEST_TIMEOUT_SECONDS
            server_version = 'SmbOsGateway'
            sys_version = ''

            def _send(self, status: int, body: Any, headers: dict | None = None) -> None:
                data = json.dumps(body).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def _send_error(self, status: int, message: str, code: str, kind: str = 'invalid_request_error', *, retry=None) -> None:
                status, body, headers = _error(status, message, code, kind, retry=retry)
                self._send(status, body, headers)

            def _route(self) -> str:
                return urlsplit(self.path).path

            def do_GET(self):
                if self._route() == '/healthz':
                    self._send(200, {'status': 'ok'})
                elif self._route() == _PATH:
                    self._send_error(405, 'use POST', 'method_not_allowed')
                else:
                    self._send_error(404, 'not found', 'not_found')

            def do_POST(self):
                body = self._read_body()  # first of all: an answer sent while the request is still unread can reset the connection
                if body is None:
                    return
                if self._route() != _PATH:
                    self._send_error(404, 'not found', 'not_found')
                    return
                token = _bearer_token(self.headers.get('Authorization'))
                if token is None:
                    self._send_error(401, 'a bearer token is required', 'invalid_api_key', 'authentication_error')
                    return
                try:
                    payload = json.loads(body)
                except ValueError:
                    self._send_error(400, 'the request body is not valid JSON', 'invalid_request')
                    return
                self._relay(token, payload)

            def do_PUT(self):
                if self._read_body() is not None:
                    self._send_error(405, 'use POST', 'method_not_allowed')

            do_DELETE = do_PATCH = do_PUT

            def _read_body(self) -> bytes | None:
                """The request body, or None after the error answer for a missing or oversized one has been sent."""
                length = self.headers.get('Content-Length')
                if length is None or not length.isdigit():
                    self._send_error(411, 'Content-Length is required', 'length_required')
                    return None
                length = int(length)
                if length > max_body_bytes:
                    self._discard(min(length, _DRAIN_LIMIT_BYTES))
                    self._send_error(413, f'the request body is larger than {max_body_bytes} bytes', 'request_too_large')
                    return None
                return self.rfile.read(length)

            def _discard(self, count: int) -> None:
                while count > 0:
                    chunk = self.rfile.read(min(count, 65536))
                    if not chunk:
                        return
                    count -= len(chunk)

            def _relay(self, token: str, payload: Any) -> None:
                try:
                    result = relay.execute(RelayRequest(Secret(token), payload))
                except GatewayAuthenticationError:
                    self._send_error(401, 'the token is not valid', 'invalid_api_key', 'authentication_error')
                except GatewayAccountInactiveError:
                    self._send_error(403, 'this account is suspended', 'tenant_suspended', 'permission_error')
                except ModelNotPricedError as error:
                    self._send_error(400, str(error), 'model_not_found')
                except InvalidModelRequestError as error:
                    self._send_error(400, str(error), 'invalid_request')
                except ModelBudgetExceededError as error:
                    self._send_error(429, str(error), 'insufficient_quota', 'insufficient_quota', retry=False)
                except ProviderUnavailableError:
                    self._send_error(502, 'the model provider could not answer this request', 'bad_gateway', 'bad_gateway')
                except Exception:
                    _logger.exception('model gateway failed')  # the message may name internals, so only the log has it
                    self._send_error(500, 'the gateway failed to handle this request', 'internal_error', 'server_error')
                else:
                    self._send(result.status, result.body)

            def log_message(self, format, *args):  # noqa: A002 - the base class names it
                _logger.debug('%s %s', self.command, self._route())  # never the headers or the body

        return Handler
