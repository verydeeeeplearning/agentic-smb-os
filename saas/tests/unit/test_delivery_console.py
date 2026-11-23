import http.client
import re
import unittest
from dataclasses import fields
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlencode

from saas.infrastructure.delivery_console import pages
from saas.infrastructure.delivery_console.server import DeliveryConsoleServer
from saas.infrastructure.delivery_console.use_cases import DeliveryConsoleUseCases


class DeliveryConsoleTest(unittest.TestCase):
    def test_local_session_and_protected_actions(self):
        cases = DeliveryConsoleUseCases(**{field.name: Mock() for field in fields(DeliveryConsoleUseCases)})
        cases.list_tenants.execute.return_value = [SimpleNamespace(tenant_id='shop01', status='active', plan_name='<script>')]
        cases.cell_health.execute.return_value = SimpleNamespace(alerts=())
        cases.run_acceptance.execute.return_value = SimpleNamespace(outcome='incomplete', passed=0, failed=0, unknown=1, items=())
        with self.assertRaises(ValueError):
            DeliveryConsoleServer('0.0.0.0', 0, cases)
        server = DeliveryConsoleServer('127.0.0.1', 0, cases)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.close)
        self.addCleanup(server.shutdown)
        host = f'{server.address[0]}:{server.address[1]}'

        def send(method, path, expected, *, form=None, **headers):
            with self.subTest(method=method, path=path, status=expected):
                client = http.client.HTTPConnection(*server.address, timeout=5)
                client.putrequest(method, path, skip_host=True)
                for name, value in {'Host': host, **headers}.items():
                    if value is not None:
                        client.putheader(name, value)
                body = urlencode(form).encode() if form is not None else None
                if body is not None:
                    client.putheader('Content-Type', 'application/x-www-form-urlencoded')
                    client.putheader('Content-Length', str(len(body)))
                client.endheaders(body)
                try:
                    response = client.getresponse()
                    content = response.read().decode('utf-8')
                    self.assertEqual(response.status, expected)
                    self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                    self.assertEqual(response.getheader('Referrer-Policy'), 'no-referrer')
                    self.assertEqual(response.getheader('X-Content-Type-Options'), 'nosniff')
                    self.assertIn("frame-ancestors 'none'", response.getheader('Content-Security-Policy'))
                    self.assertNotIn(server.login_token, content + str(response.getheaders()))
                    return response, content
                finally:
                    client.close()

        origin = f'http://{host}'
        target = '/tenants/shop01/acceptance'
        send('GET', '/', 400, Host=None)
        send('GET', '/', 400, Host='unrelated.invalid')
        send('GET', '/', 303)
        send('POST', target, 403, Origin=origin)
        response, page = send('GET', '/login', 200)
        login_cookie = response.getheader('Set-Cookie').split(';')[0]
        nonce = re.search(r'name="csrf" value="([^"]+)"', page)[1]
        send('POST', '/login', 403, form={'csrf': nonce, 'token': 'wrong'}, Cookie=login_cookie, Origin=origin)
        response, _ = send('POST', '/login', 303, form={'csrf': nonce, 'token': server.login_token}, Cookie=login_cookie, Origin=origin)
        session = next(value for name, value in response.getheaders() if name == 'Set-Cookie' and value.startswith('smb_delivery_session='))
        self.assertIn('; HttpOnly; SameSite=Strict; Path=/', session)
        auth = {'Cookie': session.split(';')[0], 'Origin': origin}
        _, page = send('GET', '/?private=ignored', 200, **auth)
        self.assertIn('shop01', page)
        self.assertIn('&lt;script&gt;', page)
        csrf = re.search(r'name="csrf" value="([^"]+)"', page)[1]
        send('POST', target, 403, form={'csrf': csrf}, **{**auth, 'Origin': None})
        send('POST', target, 403, form={'csrf': csrf}, **{**auth, 'Origin': 'http://localhost:1'})
        send('POST', target, 403, form={'csrf': 'wrong'}, **auth)
        send('POST', target, 411, **auth)
        send('POST', target, 413, **auth, **{'Content-Length': '262145'})
        send('POST', '/tenants/shop01/delete', 404, **auth)
        send('POST', '/tenants/invalid-id/acceptance', 404, **auth)
        send('DELETE', '/tenants/shop01', 405, **auth)
        cases.run_acceptance.execute.assert_not_called()
        _, page = send('POST', target, 200, form={'csrf': csrf}, **auth)
        self.assertIn('incomplete', page)
        cases.run_acceptance.execute.assert_called_once()
        send('POST', '/logout', 303, form={'csrf': csrf}, **auth)
        send('GET', '/', 303, **auth)
        with self.assertRaises(TypeError):
            pages.value(object())
