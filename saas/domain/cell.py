"""A cell: the customers that share one Odoo configuration, which means the same module folders, the same code version and
the same address. A customer belongs to one cell for as long as it exists. A customer with modules of its own may only be
in a cell that was set up to carry them (a dedicated cell, or a shared one an operator has opened to them).

Nothing here talks to a database, Odoo or a file."""

import re
from dataclasses import dataclass

from saas.domain.errors import CellMismatchError, CellRefusesCustomModulesError, InvalidCellError, UnknownCellError

DEFAULT_CELL = 'shared'
_NAME = re.compile(r'[a-z][a-z0-9]{2,23}')  # like a tenant id: it is also part of file and database names
_MAX_VERSION = 64
_SERVICE_NAME = re.compile(r'[a-z][a-z0-9-]{0,31}')
_CLOCK = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')
_CONTINUOUS = frozenset({'schedule', 'monitor', 'gateway', 'build'})
_PERIODIC = frozenset({'backups', 'prune', 'health'})
_MINUTES_PER_DAY = 24 * 60


def check_cell_name(name: object) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise InvalidCellError(f'{name!r}: a cell is named with 3 to 24 lower-case letters or digits and starts with a letter')
    return name


def _has_only_the_tenant(template: str) -> bool:
    """Whether the address can be made from the customer alone: any other name in braces would fail when the address is made."""
    try:
        template.format(tenant_id='cafe001')
    except (KeyError, IndexError, ValueError, AttributeError):
        return False
    return True


@dataclass(frozen=True)
class ServiceDefinition:
    name: str
    run: str
    at: str | None = None
    every_minutes: int | None = None
    interval_seconds: int | None = None

    @property
    def continuous(self) -> bool:
        return self.run in _CONTINUOUS

    def __post_init__(self):
        if not isinstance(self.name, str) or not _SERVICE_NAME.fullmatch(self.name):
            raise InvalidCellError('service names start with a lowercase letter and use up to 32 letters, digits or hyphens')
        if not isinstance(self.run, str) or self.run not in _CONTINUOUS | _PERIODIC:
            raise InvalidCellError(f'{self.name}: unknown service workload')
        if self.continuous and (self.at is not None or self.every_minutes is not None):
            raise InvalidCellError(f'{self.name}: a continuous service has no schedule')
        if not self.continuous and (self.at is None) == (self.every_minutes is None):
            raise InvalidCellError(f'{self.name}: specify one daily time or frequency')
        if self.at is not None and (not isinstance(self.at, str) or not _CLOCK.fullmatch(self.at)):
            raise InvalidCellError(f'{self.name}: daily times use HH:MM')
        if self.every_minutes is not None and (type(self.every_minutes) is not int or not 5 <= self.every_minutes <= _MINUTES_PER_DAY):
            raise InvalidCellError(f'{self.name}: the frequency must be 5 to 1440 minutes')
        if self.interval_seconds is not None:
            minimum = {'schedule': 1, 'monitor': 5}.get(self.run)
            if minimum is None or type(self.interval_seconds) is not int or self.interval_seconds < minimum:
                raise InvalidCellError(f'{self.name}: invalid interval_seconds for {self.run}')


@dataclass(frozen=True)
class Cell:
    name: str
    title: str
    odoo_config: str  # the Odoo configuration file of the cell; its addons_path is the module path of the cell
    odoo_url_template: str  # where a customer of the cell is reached; {tenant_id} stands for the customer
    code_version: str  # a label of the code the cell runs, for the people who operate it
    custom_modules_allowed: bool
    services: tuple[ServiceDefinition, ...] = ()

    def __post_init__(self):
        check_cell_name(self.name)
        if not isinstance(self.title, str) or not self.title.strip():
            raise InvalidCellError(f'cell {self.name}: it needs a title')
        if not isinstance(self.odoo_config, str) or not self.odoo_config.strip():
            raise InvalidCellError(f'cell {self.name}: it needs the Odoo configuration file it runs with')
        if not isinstance(self.odoo_url_template, str) or '{tenant_id}' not in self.odoo_url_template or not _has_only_the_tenant(self.odoo_url_template):
            raise InvalidCellError(f'cell {self.name}: the address names {{tenant_id}}, where the customer is, and no other name in braces')
        if not isinstance(self.code_version, str) or not 1 <= len(self.code_version) <= _MAX_VERSION:
            raise InvalidCellError(f'cell {self.name}: the code version is a label of 1 to {_MAX_VERSION} characters')
        if type(self.custom_modules_allowed) is not bool:
            raise InvalidCellError(f'cell {self.name}: custom_modules_allowed is true or false')
        names = [service.name for service in self.services]
        if len(names) != len(set(names)):
            raise InvalidCellError(f'cell {self.name}: each service name must be unique')

    def url_of(self, tenant_id: str) -> str:
        return self.odoo_url_template.format(tenant_id=tenant_id)


@dataclass(frozen=True)
class CellCatalog:
    cells: tuple[Cell, ...]

    def __post_init__(self):
        names = self.names()
        if DEFAULT_CELL not in names:
            raise InvalidCellError(f'the catalog has no cell named {DEFAULT_CELL}: it is where a customer goes that names none')
        if len(set(names)) != len(names):
            raise InvalidCellError('a cell name is listed twice')

    def names(self) -> tuple[str, ...]:
        return tuple(cell.name for cell in self.cells)

    def get(self, name: str) -> Cell:
        for cell in self.cells:
            if cell.name == name:
                return cell
        raise UnknownCellError(f'{name!r} is not a cell of the catalog ({", ".join(self.names())})')


def check_placement(cell: Cell, package_cell: str | None, custom_modules: tuple[str, ...]) -> None:
    """Whether a package may be applied in this cell: it names no other cell, and the cell carries the modules made for the customer."""
    if package_cell is not None and package_cell != cell.name:
        raise CellMismatchError(f'the package names the cell {package_cell!r}; this customer environment is made in {cell.name!r}')
    if custom_modules and not cell.custom_modules_allowed:
        raise CellRefusesCustomModulesError(f'the package has modules made for the customer; cell {cell.name} does not carry them')
