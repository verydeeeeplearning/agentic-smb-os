"""Runs Odoo as a subprocess for OdooRunnerPort: initialise, install modules, generate assets.

The warm-up logs in with the default administrator of a freshly created database (admin / admin). That
password is only valid inside a template, which is never exposed. Phase 2 sets real credentials when a
tenant is created from the template."""

import re
import socket
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

import requests

from saas.application.dtos import AssetWarmup
from saas.application.errors import OdooCommandError


class SubprocessOdooRunner:
    def __init__(self, *, root: Path, python: Path, config: Path, log_dir: Path, port: int = 8070,
                 startup_timeout: int = 180, request_timeout: int = 900, language: str | None = None):
        self._root, self._python, self._config, self._log_dir = Path(root), Path(python), Path(config), Path(log_dir)
        self._port, self._startup_timeout, self._request_timeout = port, startup_timeout, request_timeout
        self._language = language

    def _command(self, name: str, extra: Sequence[str]) -> list[str]:
        return [str(self._python), str(self._root / 'odoo-bin'), '-c', str(self._config), '-d', name,
                '--db-filter', f'^{name}$', '--without-demo=true', '--http-port', str(self._port), *extra]

    def _run(self, name: str, extra: Sequence[str], label: str) -> None:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        log = self._log_dir / f'{name}-{label}.log'
        result = subprocess.run([*self._command(name, extra), '--stop-after-init', '--logfile', str(log)], cwd=self._root)
        if result.returncode:
            raise OdooCommandError(f'odoo {label} exited with {result.returncode}; see {log}')

    def initialize_base(self, name: str) -> None:
        options = ['-i', 'base']
        if self._language:
            options.append(f'--load-language={self._language}')
        self._run(name, options, 'base')

    def install_modules(self, name: str, modules: Sequence[str]) -> None:
        self._run(name, ['-i', ','.join(modules)], 'install')

    def upgrade_modules(self, name: str, modules: Sequence[str]) -> None:
        self._run(name, ['-u', ','.join(modules)], 'upgrade')

    def warm_assets(self, name: str) -> AssetWarmup:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        log = self._log_dir / f'{name}-warm.log'
        server = subprocess.Popen([*self._command(name, ['--logfile', str(log)])], cwd=self._root)
        try:
            self._wait_for_port(server, log)
            started = time.monotonic()
            base = f'http://127.0.0.1:{self._port}'
            session = requests.Session()
            login = session.post(base + '/web/session/authenticate', timeout=self._request_timeout, json={
                'jsonrpc': '2.0', 'method': 'call', 'params': {'db': name, 'login': 'admin', 'password': 'admin'}})
            if not login.ok or not (login.json().get('result') or {}).get('uid'):
                raise OdooCommandError(f'warm-up login failed; see {log}')
            page = session.get(base + '/odoo', timeout=self._request_timeout)
            urls = sorted(set(re.findall(r'(?:src|href)="(/web/assets/[^"]+)"', page.text)))
            for url in urls:
                response = session.get(base + url, timeout=self._request_timeout)
                if response.status_code != 200:
                    raise OdooCommandError(f'asset bundle {url} answered {response.status_code}; see {log}')
            return AssetWarmup(bundle_count=len(urls), seconds=round(time.monotonic() - started, 1))
        finally:
            server.terminate()
            try:
                server.wait(timeout=60)
            except subprocess.TimeoutExpired:
                server.kill()

    def _wait_for_port(self, server: subprocess.Popen, log: Path) -> None:
        deadline = time.monotonic() + self._startup_timeout
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise OdooCommandError(f'odoo server stopped during start-up; see {log}')
            with socket.socket() as probe:
                if probe.connect_ex(('127.0.0.1', self._port)) == 0:
                    return
            time.sleep(1)
        raise OdooCommandError(f'odoo server did not open port {self._port} in time; see {log}')
