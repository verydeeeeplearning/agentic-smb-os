"""Reads the Agent roles that get a service account in every tenant."""

import json
from pathlib import Path

from saas.domain.errors import InvalidServiceRoleError
from saas.domain.service_role import ServiceRole


def load_service_roles(path: Path, declared: tuple[ServiceRole, ...] = ()) -> tuple[ServiceRole, ...]:
    entries = json.loads(Path(path).read_text(encoding='utf-8'))['roles']
    roles = tuple(ServiceRole(name=entry['name'], groups=tuple(entry['groups']), scope=entry['scope'],
                              required_module=entry.get('required_module')) for entry in entries)
    roles += declared
    names = [role.name for role in roles]
    if len(set(names)) != len(names):
        raise InvalidServiceRoleError('two service roles share a name')
    return roles
