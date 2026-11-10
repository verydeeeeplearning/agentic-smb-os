"""TenantAdminPort that drives one tenant database through `odoo-bin shell`.

Each call starts Odoo once, runs a small script that lives in odoo_scripts/, and reads one result line back.
The payload (which may hold the administrator password) goes in through the standard input of the process, never
through the command line. Standard error goes to a log file, and no error message ever repeats what the process
printed, because that output can contain API keys."""

import json
import subprocess
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from saas.application.errors import OdooCommandError
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole

SCRIPTS = Path(__file__).with_name('odoo_scripts')
MARKER = 'SAAS_RESULT:'


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def _role(role: ServiceRole) -> dict:
    return {'name': role.name, 'login': role.login, 'groups': list(role.groups), 'scope': role.scope}


class OdooShellTenantAdmin:
    def __init__(self, *, root: Path, python: Path, config: Path, log_dir: Path, timeout: int = 900):
        self._root, self._python, self._config, self._log_dir, self._timeout = Path(root), Path(python), Path(config), Path(log_dir), timeout

    def initialize(self, database: str, admin_password: Secret, roles: Sequence[ServiceRole],
                   keys_expire_at: datetime) -> Mapping[str, Secret]:
        result = self._run(database, 'initialize_tenant', {
            'admin_password': admin_password.reveal(), 'roles': [_role(role) for role in roles], 'expires_at': _utc_text(keys_expire_at)})
        return self._keys(result, roles)

    def issue_service_keys(self, database: str, roles: Sequence[ServiceRole], keys_expire_at: datetime) -> Mapping[str, Secret]:
        result = self._run(database, 'issue_keys', {'roles': [_role(role) for role in roles], 'expires_at': _utc_text(keys_expire_at)})
        return self._keys(result, roles)

    def set_service_accounts_active(self, database: str, roles: Sequence[ServiceRole], active: bool) -> None:
        if roles:
            self._run(database, 'set_accounts_active', {'logins': [role.login for role in roles], 'active': active})

    def set_modules_locked(self, database: str, modules: Collection[str], locked: bool) -> None:
        if modules:
            self._run(database, 'set_modules_locked', {'modules': sorted(modules), 'locked': locked})

    def set_tool_packs(self, database: str, packs: Sequence[str]) -> None:
        self._run(database, 'set_tool_packs', {'packs': sorted(set(packs))})  # an empty list must run: it switches every pack off

    def run_setup(self, database: str, steps: Sequence[str]) -> None:
        if not steps:
            return
        reported = self._run(database, 'run_setup', {'steps': list(steps)}).get('steps', {})
        silent = [step for step in steps if step not in reported]
        if silent:
            raise OdooCommandError(f'the tenant database did not report the setup steps {silent}')

    def inspect(self, database: str, roles: Sequence[ServiceRole] = (), keys: Mapping[str, Secret] | None = None,
                admin_password: Secret | None = None) -> dict:
        """Read-only report on the access of a tenant: which keys authenticate, the groups and state of the service
        accounts, whether the administrator password is accepted, and the database identity. Not part of the port."""
        by_name = {role.name: role for role in roles}
        return self._run(database, 'check_access', {
            'keys': [{'name': name, 'scope': by_name[name].scope, 'key': key.reveal()} for name, key in (keys or {}).items()],
            'logins': [role.login for role in roles],
            'admin_password': admin_password.reveal() if admin_password else None})

    @staticmethod
    def _keys(result: dict, roles: Sequence[ServiceRole]) -> dict[str, Secret]:
        keys = result.get('keys', {})
        if set(keys) != {role.name for role in roles}:
            raise OdooCommandError('the tenant database did not return one key per role')
        return {name: Secret(key) for name, key in keys.items()}

    def _run(self, database: str, script: str, payload: dict) -> dict:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        stem = f'{database}-{script}'
        source = (f'PAYLOAD = {json.dumps(json.dumps(payload))}\n' + (SCRIPTS / '_prelude.py').read_text(encoding='utf-8') + '\n'
                  + (SCRIPTS / f'{script}.py').read_text(encoding='utf-8'))
        command = [str(self._python), str(self._root / 'odoo-bin'), 'shell', '-c', str(self._config), '-d', database,
                   '--db-filter', f'^{database}$', '--no-http', '--logfile', str(self._log_dir / f'{stem}.log')]
        with open(self._log_dir / f'{stem}.stderr.log', 'ab') as stderr:
            try:
                completed = subprocess.run(command, input=source, text=True, encoding='utf-8', stdout=subprocess.PIPE,
                                           stderr=stderr, cwd=self._root, timeout=self._timeout)
            except subprocess.TimeoutExpired:
                raise OdooCommandError(f'odoo shell {script} timed out after {self._timeout} s; see {self._log_dir / stem}.log') from None
        lines = [line for line in completed.stdout.splitlines() if line.startswith(MARKER)]
        if completed.returncode or not lines:
            raise OdooCommandError(f'odoo shell {script} failed (exit {completed.returncode}); see {self._log_dir / stem}.stderr.log')
        return json.loads(lines[-1][len(MARKER):])
