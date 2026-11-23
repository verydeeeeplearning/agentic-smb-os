"""The terms of one customer's replenishment registration: which warehouse and product, which supplier, at what price, and how
the monitor watches them. Nothing here talks to a database, Odoo or the clock.

The control plane supplies the shared platform limits so invalid terms are refused before Odoo is called."""

from dataclasses import dataclass

from saas.domain.errors import DomainError

BUNDLE = 'inventory.replenishment'  # a package registers replenishment only when it carries this bundle
WORKER_ROLE = 'replenishment_worker'  # the service role of the monitor worker; it has to be a member of the store before the registration
MAX_NAME = 100  # the monitor takes the name followed by MONITOR_SUFFIX, and the module allows 120 characters
MONITOR_SUFFIX = ' 감시'  # the monitor of an environment is named after it
DEFAULT_INTERVAL_SECONDS = 60  # how often the monitor looks at the stock


class InvalidReplenishmentError(DomainError):
    """Terms of a registration that no database could accept."""


@dataclass(frozen=True)
class ReplenishmentLimits:
    max_quantity: int
    max_unit_price: int
    max_budget: int
    max_text: int
    max_email: int
    interval_range: tuple[int, int]
    task_range: tuple[int, int]
    deadline_hours: tuple[int, int, int]  # earliest, default and latest


@dataclass(frozen=True)
class ReplenishmentTerms:
    warehouse_code: str
    product_code: str  # the internal reference of the product
    supplier_name: str
    supplier_email: str | None  # used only when the supplier has to be made
    unit_price_minor: int
    reorder_point: int
    target_qty: int
    budget_minor: int  # the most one purchase may cost
    interval_seconds: int
    max_tasks: int  # how many tasks the monitor may start in all
    name: str
    deadline_hours: int  # how long a goal of this environment has, counted from the moment the monitor starts it

    @property
    def monitor_name(self) -> str:
        return f'{self.name}{MONITOR_SUFFIX}'


def _text(field: str, value: object, longest: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= longest:
        raise InvalidReplenishmentError(f'{field} is a text of 1 to {longest} characters')
    return value.strip()


def _whole(field: str, value: object, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise InvalidReplenishmentError(f'{field} is a whole number from {low} to {high}')
    return value


def _email(value: object, longest: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not 3 <= len(value) <= longest or '@' not in value or any(char.isspace() for char in value):
        raise InvalidReplenishmentError(f'supplier_email is one word with an @ sign and at most {longest} characters')
    return value


def check_terms(*, limits: ReplenishmentLimits, warehouse_code: object, product_code: object, supplier_name: object,
                supplier_email: object, unit_price_minor: object,
                reorder_point: object, target_qty: object, budget_minor: object, interval_seconds: object, max_tasks: object,
                name: object, deadline_hours: object = ...) -> ReplenishmentTerms:
    """The terms of a registration, trimmed, or InvalidReplenishmentError. A missing name becomes one made from the product."""
    product = _text('product_code', product_code, limits.max_text)
    email = _email(supplier_email, limits.max_email)
    reorder = _whole('reorder_point', reorder_point, 1, limits.max_quantity)
    target = _whole('target_qty', target_qty, 1, limits.max_quantity)
    if reorder > target:
        raise InvalidReplenishmentError('the reorder point is at most the target quantity')
    earliest, default, latest = limits.deadline_hours
    return ReplenishmentTerms(
        warehouse_code=_text('warehouse_code', warehouse_code, limits.max_text), product_code=product,
        supplier_name=_text('supplier_name', supplier_name, limits.max_text), supplier_email=email,
        unit_price_minor=_whole('unit_price_minor', unit_price_minor, 1, limits.max_unit_price), reorder_point=reorder,
        target_qty=target, budget_minor=_whole('budget_minor', budget_minor, 1, limits.max_budget),
        interval_seconds=_whole('interval_seconds', interval_seconds, *limits.interval_range),
        max_tasks=_whole('max_tasks', max_tasks, *limits.task_range),
        name=_text('name', name if name is not None else f'{product} 재고 보충', min(MAX_NAME, limits.max_text - len(MONITOR_SUFFIX))),
        deadline_hours=_whole('deadline_hours', default if deadline_hours is ... else deadline_hours, earliest, latest))
