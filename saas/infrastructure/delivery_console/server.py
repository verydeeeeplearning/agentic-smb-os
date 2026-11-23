import hmac
import logging
from pathlib import Path
import re
import secrets
import socket
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from saas.application.errors import DomainError, FeatureRequestNotFoundError, TenantInOtherCellError, TenantNotFoundError
from . import pages, routes
from .use_cases import DeliveryConsoleUseCases

_LOG = logging.getLogger(__name__)
_CSS = Path(__file__).with_name('console.css')
_LIMIT = 256 * 1024
_LOGIN = 'smb_delivery_login'
_SESSION = 'smb_delivery_session'


def _equals(left, right):
    return bool(left and right) and hmac.compare_digest(left.encode('utf-8'), right.encode('utf-8'))


def _cookie(name, value, *, expired=False):
    age = '; Max-Age=0' if expired else ''
    return f'{name}={value}; HttpOnly; SameSite=Strict; Path=/{age}'


class _Handler(BaseHTTPRequestHandler):
    server_version = 'DeliveryConsole'
    sys_version = ''

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *_args):
        pass

    def _reply(self, status, body='', headers=(), content_type='text/html; charset=utf-8'):
        payload = body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(payload)

    def send_error(self, code, message=None, explain=None):
        self._reply(code, pages.layout('요청을 처리할 수 없습니다.', ''))

    def _origin_matches(self, host):
        origins = self.headers.get_all('Origin', [])
        if origins:
            return origins == [f'http://{host}']
        referers = self.headers.get_all('Referer', [])
        if len(referers) != 1:
            return False
        try:
            source = urlsplit(referers[0])
        except ValueError:
            return False
        return source.scheme == 'http' and source.netloc == host

    def _read_form(self):
        if self.headers.get_all('Transfer-Encoding'):
            self.send_error(400)
            return None
        lengths = self.headers.get_all('Content-Length', [])
        if not lengths:
            self.send_error(411)
            return None
        if len(lengths) != 1 or not re.fullmatch(r'[0-9]+', lengths[0]):
            self.send_error(400)
            return None
        digits = lengths[0].lstrip('0') or '0'
        if len(digits) > len(str(_LIMIT)) or int(digits) > _LIMIT:
            self.send_error(413)
            return None
        if len(self.headers.get_all('Content-Type', [])) != 1 or self.headers.get_content_type() != 'application/x-www-form-urlencoded':
            self.send_error(415)
            return None
        try:
            size = int(digits)
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError
            return parse_qs(body.decode('utf-8'), keep_blank_values=True, strict_parsing=True, errors='strict', max_num_fields=4096)
        except (ValueError, TimeoutError):
            self.send_error(400)
            return None

    def _handle(self):
        hosts = self.headers.get_all('Host', [])
        if len(hosts) != 1 or hosts[0] not in self.server.host_headers:
            return self.send_error(400)
        if self.command not in ('GET', 'POST'):
            return self._reply(405, headers=(('Allow', 'GET, POST'),))
        path, _, query = self.requestline.split()[1].partition('?')
        entry = routes.match(self.command, path)
        if entry is None:
            _LOG.info('%s <unknown path>', self.command)
            return self.send_error(404)
        _LOG.info('%s %s', self.command, path)
        try:
            self._dispatch(path, query, hosts[0], *entry)
        except (FeatureRequestNotFoundError, TenantNotFoundError, TenantInOtherCellError):
            self.send_error(404)
        except (DomainError, ValueError) as error:
            self._reply(422, pages.layout('요청이 거절되었습니다.', f'<p>{pages.value(str(error))}</p><a href="/">고객 환경</a>'))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            _LOG.error('delivery console request failed (%s)', type(error).__name__)
            self.send_error(500)

    def _dispatch(self, path, query, host, handler, params):
        if path == '/console.css':
            return self._reply(200, _CSS.read_text(encoding='utf-8'), content_type='text/css; charset=utf-8')
        if path == '/login' and self.command == 'GET':
            nonce = secrets.token_urlsafe(32)
            return self._reply(200, pages.login(nonce), (('Set-Cookie', _cookie(_LOGIN, nonce)),))
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get('Cookie', ''))
        except CookieError:
            return self.send_error(400)
        cookie = cookies.get(_LOGIN if path == '/login' else _SESSION)
        key = cookie.value if cookie else ''
        with self.server.session_lock:
            csrf = key if path == '/login' else self.server.sessions.get(key)
        if self.command == 'POST':
            if not csrf or not self._origin_matches(host):
                return self.send_error(403)
            form = self._read_form()
            if form is None:
                return
            if not _equals(_field(form, 'csrf'), csrf):
                return self.send_error(403)
        if path == '/login':
            if not _equals(_field(form, 'token'), self.server.login_token):
                return self.send_error(403)
            with self.server.session_lock:
                previous = cookies.get(_SESSION)
                if previous:
                    self.server.sessions.pop(previous.value, None)
                session = secrets.token_urlsafe(32)
                self.server.sessions[session] = secrets.token_urlsafe(32)
            return self._reply(303, headers=(('Location', '/'), ('Set-Cookie', _cookie(_SESSION, session)),
                                             ('Set-Cookie', _cookie(_LOGIN, '', expired=True))))
        if not csrf:
            return self._reply(303, headers=(('Location', '/login'),))
        if path == '/logout':
            with self.server.session_lock:
                self.server.sessions.pop(key, None)
            return self._reply(303, headers=(('Location', '/login'), ('Set-Cookie', _cookie(_SESSION, '', expired=True))))
        if self.command == 'POST':
            params['form'] = form
        if self.command == 'GET' and path == '/feature-requests':
            params['query'] = query
        result = handler(self.server.use_cases, csrf, **params)
        if isinstance(result, routes.Response):
            return self._reply(result.status, result.body, result.headers, result.content_type)
        return self._reply(200, result)

    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _handle


def _field(form, name):
    values = form.get(name, ())
    return values[0] if len(values) == 1 else None


class _IPv6Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6


class DeliveryConsoleServer:
    def __init__(self, host: str, port: int, use_cases: DeliveryConsoleUseCases):
        if host not in ('127.0.0.1', '::1', 'localhost'):
            raise ValueError('납품 화면은 127.0.0.1, ::1 또는 localhost에서만 열 수 있습니다.')
        if not 0 <= port <= 65535:
            raise ValueError('포트는 0부터 65535까지입니다.')
        server_class = _IPv6Server if host == '::1' else ThreadingHTTPServer
        self._server = server_class(('127.0.0.1' if host == 'localhost' else host, port), _Handler)
        port = self.address[1]
        self._server.host_headers = frozenset(f'{name}:{port}' for name in ('127.0.0.1', 'localhost', '[::1]'))
        self._server.login_token = secrets.token_urlsafe(32)
        self._server.sessions = {}
        self._server.session_lock = Lock()
        self._server.use_cases = use_cases

    @property
    def address(self):
        return self._server.server_address[:2]

    @property
    def login_token(self):
        return self._server.login_token

    def serve_forever(self):
        self._server.serve_forever()

    def shutdown(self):
        self._server.shutdown()

    def close(self):
        self._server.server_close()
