"""ServiceProbePort that asks whether something accepts a TCP connection at the host and port of an address."""

import socket
from urllib.parse import urlsplit


class TcpServiceProbe:
    def __init__(self, timeout: float = 2.0):
        self._timeout = timeout

    def is_reachable(self, url: str) -> bool:
        try:
            parts = urlsplit(url)
            port = parts.port or {'https': 443, 'http': 80}.get(parts.scheme)
            if not parts.hostname or port is None:
                return False
            with socket.create_connection((parts.hostname, port), timeout=self._timeout):
                return True
        except (OSError, ValueError):
            return False
