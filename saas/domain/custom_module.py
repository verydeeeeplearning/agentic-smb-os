"""The rules a module made for one customer must meet before it is installed in that customer's database.

A customer module is the third level of customizing: code, so it can reach beyond its own customer. These rules keep it
inside. It carries the name of its customer, depends on common modules and on modules of the same customer only, stays
inside its own folder and brings tests of its own. The rules look at what the folder says of itself (CustomModuleFacts);
reading the folder is the work of the infrastructure. Nothing here talks to a database, Odoo or a file.

A second question is whether the module may share a cell with other customers. Odoo keeps one copy of every module's code in a
process, so a module that changes the process (replaces a function of another module, for example) changes it for every customer
that process serves, however few of them installed the module. The rules above cannot see that. The effects the reader finds
(ProcessEffect) are listed by `shared_cell_findings`; a module without any can go in a shared cell, a module with one belongs in
a cell of its own. The list is a screen and not a wall: code that builds code cannot be followed, so a person still reads it."""

import re
from collections.abc import Collection
from dataclasses import dataclass

CUSTOM_NAME = re.compile(r'[a-z][a-z0-9_]{0,31}')
_PREFIX = 'customer_'


def custom_prefix(tenant_id: str) -> str:
    return f'{_PREFIX}{tenant_id}_'


def is_custom_name(tenant_id: str, module: object) -> bool:
    """Whether a module is named customer_<tenant>_<name> for this tenant."""
    prefix = custom_prefix(tenant_id)
    return isinstance(module, str) and module.startswith(prefix) and CUSTOM_NAME.fullmatch(module[len(prefix):]) is not None


# What a module may do to the process it runs in. patch_*: it changes something that belongs to the process (an attribute of an imported
# module, a container, a logger, a setting) when it is imported, or in a function it hides the same change in. process_hook: the
# manifest names a function the server calls once when it imports the module. dynamic_code: code that builds or loads code, which
# the other rules cannot follow. unreadable_code: a file that does not parse, so nothing can be said of it.
PROCESS_RULES = ('patch_assign', 'patch_call', 'patch_assign_late', 'patch_call_late', 'process_hook', 'dynamic_code', 'unreadable_code')


@dataclass(frozen=True)
class ProcessEffect:
    rule: str
    where: str  # the file, the line and the code, such as `models/patch.py:16 odoo.tools.float_round`

    def __post_init__(self):
        if self.rule not in PROCESS_RULES:
            raise ValueError(f'{self.rule!r} is not a rule about the process: {PROCESS_RULES}')


@dataclass(frozen=True)
class CustomModuleFacts:
    folder: str  # the name of the folder the module is in
    name: str  # the technical name the manifest or the folder gives it
    depends: tuple[str, ...]
    installable: bool
    escaping_paths: tuple[str, ...]  # files or manifest entries of the module that lead out of its folder
    test_cases: int  # the number of test methods in the tests of the module
    process_effects: tuple[ProcessEffect, ...] = ()  # what the code does to the process it runs in, in the order of the files and lines


@dataclass(frozen=True)
class Violation:
    rule: str
    detail: str


def check_custom_module(tenant_id: str, facts: CustomModuleFacts, known_modules: Collection[str]) -> tuple[Violation, ...]:
    """Every rule the module breaks, in the order of the checks below, one violation for each break. Nothing broken gives an empty tuple.

    `known_modules` are the modules the deployment can install. A customer module may depend on a common module (one that
    is not named after any customer) or on a module of its own customer, and only if the deployment has it."""
    found = []
    if not is_custom_name(tenant_id, facts.name):
        found.append(Violation('name', f'{facts.name!r} is not named {custom_prefix(tenant_id)}<name> in lower case'))
    if facts.folder != facts.name:
        found.append(Violation('folder_name', f'the folder {facts.folder!r} does not have the name of the module {facts.name!r}'))
    for dependency in facts.depends:
        if dependency == facts.name:
            found.append(Violation('depends_on_itself', dependency))
        elif dependency.startswith(_PREFIX) and not dependency.startswith(custom_prefix(tenant_id)):
            found.append(Violation('depends_on_other_customer', dependency))
        elif dependency not in known_modules:
            found.append(Violation('depends_on_unknown_module', dependency))
    found.extend(Violation('outside_folder', path) for path in facts.escaping_paths)
    if facts.test_cases < 1:
        found.append(Violation('no_tests', 'the module has no test of its own'))
    if not facts.installable:
        found.append(Violation('not_installable', 'the manifest says the module cannot be installed'))
    return tuple(found)


def shared_cell_findings(facts: CustomModuleFacts) -> tuple[Violation, ...]:
    """Why the module does not belong in a cell that other customers share. Empty when the code shows no effect on the process."""
    return tuple(Violation(effect.rule, effect.where) for effect in facts.process_effects)
