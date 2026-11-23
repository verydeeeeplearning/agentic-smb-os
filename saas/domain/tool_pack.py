"""Tool packs a plan may switch on.

A tool pack is a set of tools and checks an Agent can use, declared inside an Odoo module. The control plane knows only what it
needs to decide whether a pack may be on for a plan: the pack id, the Odoo modules the pack needs, and whether it is always on.
A plan switches a pack on by listing it, and the pack runs only if the plan installs every module the pack needs. A plan that
lists a pack its modules cannot run is a configuration error, not a pack that quietly stays off.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from saas.domain.errors import (DuplicateToolPackError, InvalidToolPackError, ToolPackModulesMissingError, UnknownToolPackError)
from saas.domain.plan import PlanCatalog

PACK_ID = re.compile(r'[a-z][a-z0-9_]{1,31}\.[a-z][a-z0-9_]{1,31}')
MODULE_NAME = re.compile(r'[a-z][a-z0-9_]{0,63}')  # the same forms the Odoo side accepts in tool_pack_contract.py


@dataclass(frozen=True)
class ToolPackSpec:
    pack_id: str
    requires_modules: frozenset[str]
    always_on: bool = False

    def __post_init__(self):
        if not isinstance(self.always_on, bool):
            raise InvalidToolPackError(f'tool pack {self.pack_id}: always_on must be true or false')
        if not isinstance(self.pack_id, str) or not PACK_ID.fullmatch(self.pack_id):
            raise InvalidToolPackError(f'tool pack id {self.pack_id!r} is not <group>.<name> in lower case')
        for module in self.requires_modules:
            if not isinstance(module, str) or not MODULE_NAME.fullmatch(module):
                raise InvalidToolPackError(f'tool pack {self.pack_id} requires {module!r}, which is not an Odoo module name')


@dataclass(frozen=True)
class ToolPackCatalog:
    packs: tuple[ToolPackSpec, ...]

    def __post_init__(self):
        seen = set()
        for pack in self.packs:
            if pack.pack_id in seen:
                raise DuplicateToolPackError(pack.pack_id)
            seen.add(pack.pack_id)

    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(pack.pack_id for pack in self.packs))

    def always_on(self, modules: frozenset[str] | None = None) -> tuple[str, ...]:
        return tuple(sorted(pack.pack_id for pack in self.packs
                            if pack.always_on and (modules is None or pack.requires_modules <= modules)))

    def get(self, pack_id: str) -> ToolPackSpec:
        for pack in self.packs:
            if pack.pack_id == pack_id:
                return pack
        raise UnknownToolPackError(pack_id)

    def enabled(self, listed: Iterable[str], modules: frozenset[str]) -> tuple[str, ...]:
        """The listed packs a database with these installed modules may run, sorted.

        Always-on packs are on without a listing and are not added here. A listed pack the catalog does not know, or whose
        modules are not all installed, is an error."""
        enabled = []
        for pack_id in sorted(set(listed)):
            missing = self.get(pack_id).requires_modules - modules
            if missing:
                raise ToolPackModulesMissingError(f'tool pack {pack_id} needs {sorted(missing)}, which the plan does not install')
            enabled.append(pack_id)
        return tuple(enabled)


def tool_packs_of_plan(plans: PlanCatalog, packs: ToolPackCatalog, plan_name: str, modules: frozenset[str]) -> tuple[str, ...]:
    """The packs a tenant on this plan may run, given the modules its database has."""
    return packs.enabled(plans.selected_tool_packs(plan_name), modules)
