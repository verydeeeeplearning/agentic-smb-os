"""The terms of one customer's replenishment registration: which warehouse and product, which supplier, at what price, and how
the monitor watches them. Nothing here talks to a database, Odoo or the clock.

The limits are the ones the `agentic_smb_replenishment` module enforces. The module stays the authority and refuses anything
outside them; checking them here only stops a value that no database could accept before a database is asked."""

from dataclasses import dataclass

from saas.domain.errors import DomainError

BUNDLE = 'inventory.replenishment'  # a package registers replenishment only when it carries this bundle
WORKER_ROLE = 'replenishment_worker'  # the service role of the monitor worker; it has to be a member of the store before the registration
MAX_TEXT = 120
MAX_NAME = 100  # the monitor takes the name followed by MONITOR_SUFFIX, and the module allows 120 characters
MONITOR_SUFFIX = ' 감시'  # the monitor of an environment is named after it
MAX_EMAIL = 200
MAX_UNIT_PRICE = 1_000_000
MAX_QUANTITY = 100_000
MAX_BUDGET = 100_000_000
MAX_INTERVAL_SECONDS = 300
MAX_TASKS = 100
DEFAULT_INTERVAL_SECONDS = 60  # how often the monitor looks at the stock
DEFAULT_MAX_TASKS = 100  # how many tasks the monitor may start in all
DEFAULT_DEADLINE_HOURS = 168  # a week: the time a supplier may take after the owner approved the purchase
MIN_DEADLINE_HOURS = 25  # the owner has 24 hours to approve a purchase, and the goal has to outlast that
MAX_DEADLINE_HOURS = 2160


class InvalidReplenishmentError(DomainError):
    """Terms of a registration that no database could accept."""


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
    deadline_hours: int = DEFAULT_DEADLINE_HOURS  # how long a goal of this environment has, counted from the moment the monitor starts it

    @property
    def monitor_name(self) -> str:
        return f'{self.name}{MONITOR_SUFFIX}'


def _text(field: str, value: object, longest: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= longest:
        raise InvalidReplenishmentError(f'{field} is a text of 1 to {longest} characters')
    return value.strip()


def _whole(field: str, value: object, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise InvalidReplenishmentError(f'{field} is a whole number from {low} to {high}')
    return value


def _email(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not 3 <= len(value) <= MAX_EMAIL or '@' not in value or any(char.isspace() for char in value):
        raise InvalidReplenishmentError(f'supplier_email is one word with an @ sign and at most {MAX_EMAIL} characters')
    return value


def check_terms(*, warehouse_code: object, product_code: object, supplier_name: object, supplier_email: object, unit_price_minor: object,
                reorder_point: object, target_qty: object, budget_minor: object, interval_seconds: object, max_tasks: object,
                name: object, deadline_hours: object = DEFAULT_DEADLINE_HOURS) -> ReplenishmentTerms:
    """The terms of a registration, trimmed, or InvalidReplenishmentError. A missing name becomes one made from the product."""
    product = _text('product_code', product_code)
    email = _email(supplier_email)
    reorder = _whole('reorder_point', reorder_point, 1, MAX_QUANTITY)
    target = _whole('target_qty', target_qty, 1, MAX_QUANTITY)
    if reorder > target:
        raise InvalidReplenishmentError('the reorder point is at most the target quantity')
    return ReplenishmentTerms(
        warehouse_code=_text('warehouse_code', warehouse_code), product_code=product, supplier_name=_text('supplier_name', supplier_name),
        supplier_email=email, unit_price_minor=_whole('unit_price_minor', unit_price_minor, 1, MAX_UNIT_PRICE), reorder_point=reorder,
        target_qty=target, budget_minor=_whole('budget_minor', budget_minor, 1, MAX_BUDGET),
        interval_seconds=_whole('interval_seconds', interval_seconds, 1, MAX_INTERVAL_SECONDS), max_tasks=_whole('max_tasks', max_tasks, 1, MAX_TASKS),
        name=_text('name', name if name is not None else f'{product} 재고 보충', MAX_NAME),
        deadline_hours=_whole('deadline_hours', deadline_hours, MIN_DEADLINE_HOURS, MAX_DEADLINE_HOURS))
