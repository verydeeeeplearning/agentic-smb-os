"""The Odoo account an Agent role signs in with. One account per role, API key only, no administrator rights."""

import re
from dataclasses import dataclass

from saas.domain.errors import InvalidServiceRoleError

_NAME = re.compile(r'[a-z][a-z0-9_]{1,30}')
_GROUP = re.compile(r'[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*')
FORBIDDEN_GROUPS = frozenset({'base.group_system', 'base.group_erp_manager'})


@dataclass(frozen=True)
class ServiceRole:
    name: str
    groups: tuple[str, ...]  # XML ids of the Odoo groups, e.g. 'agentic_smb.group_smb_worker'
    scope: str  # API key scope the routes of this role accept
    required_module: str | None = None  # the role exists only in tenants that have this module installed

    def __post_init__(self):
        if not _NAME.fullmatch(self.name):
            raise InvalidServiceRoleError(f'bad role name {self.name!r}')
        if not self.groups or not all(_GROUP.fullmatch(group) for group in self.groups):
            raise InvalidServiceRoleError(f'role {self.name} needs groups written as module.group_name')
        if FORBIDDEN_GROUPS & set(self.groups):
            raise InvalidServiceRoleError(f'role {self.name} must not hold an administrator group')
        if not self.scope:
            raise InvalidServiceRoleError(f'role {self.name} needs an API key scope')

    @property
    def login(self) -> str:
        return f'svc_{self.name}'
