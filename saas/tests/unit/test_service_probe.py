"""The service probe: an address is reachable when something accepts a TCP connection there."""

import socket
import unittest

from saas.infrastructure.service_probe import TcpServiceProbe


class TcpServiceProbeTest(unittest.TestCase):
    def test_a_listening_port_is_reachable_and_a_closed_one_is_not(self):
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0))
            server.listen()
            port = server.getsockname()[1]
            self.assertTrue(TcpServiceProbe().is_reachable(f'http://127.0.0.1:{port}'))
            self.assertTrue(TcpServiceProbe().is_reachable(f'http://127.0.0.1:{port}/v1/responses'))
        self.assertFalse(TcpServiceProbe(timeout=0.5).is_reachable(f'http://127.0.0.1:{port}'))

    def test_an_address_that_cannot_be_read_is_not_reachable_and_never_raises(self):
        for url in ('', 'not a url', 'http://', 'ftp://127.0.0.1', 'http://127.0.0.1:99999', 'http://[::1'):
            with self.subTest(url=url):
                self.assertFalse(TcpServiceProbe(timeout=0.5).is_reachable(url))


if __name__ == '__main__':
    unittest.main()
