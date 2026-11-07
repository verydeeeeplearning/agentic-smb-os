"""Shared inventory budget rules; standard library only, with no Odoo, model or network access."""

HOLD_STATES = ('reserved', 'committed', 'released')
ACTIVE_STATES = ('reserved', 'committed')
TRANSITIONS = frozenset({('reserved', 'committed'), ('reserved', 'released'), ('committed', 'released')})
NOTICE_KINDS = ('out_of_stock', 'delayed', 'restored')
SUPPLIER_STATUSES = ('available', 'out_of_stock', 'delayed')
MAX_UNIT_PRICE = 1000000
MAX_LEAD_DAYS = 60
MAX_DELAY_DAYS = 90
HOLD_REASONS = ('budget_limited', 'no_available_supplier', 'line_cap_exceeded', 'task_limit',
                'owner_review', 'replan_limit')
DECISION_KEYS = frozenset({'line_ref', 'action', 'quantity', 'supplier_id', 'priority', 'hold_reason'})
DECISION_ACTIONS = ('order', 'hold', 'replan')
PURCHASE_STATES = (None, 'draft', 'sent', 'to approve', 'purchase', 'done', 'cancel')
REPLAN_REASONS = ('purchase_cancelled', 'goal_failed', 'supplier_out_of_stock', 'supplier_delayed')
MAX_REPLANS = 2
# What the server must leave to the owner, and the hold reason that records it.
BLOCKER_HOLD = {'receipts_exist': 'owner_review', 'purchase_not_open': 'owner_review',
                'incoming_mismatch': 'owner_review', 'replan_limit': 'replan_limit'}


def _whole(value, *, zero=False):
    # bool is an int subclass, so type() is compared exactly to keep True out of amounts.
    if type(value) is not int or value < 0 or (value == 0 and not zero):
        raise ValueError('invalid_amount')
    return value


def _state(value):
    if value not in HOLD_STATES:
        raise ValueError('invalid_budget_state')
    return value


def outstanding(holds):
    """Sum of reserved and committed amounts; released holds no longer use the budget."""
    return sum(_whole(amount, zero=True) for state, amount in holds if _state(state) in ACTIVE_STATES)


def remaining(shared_budget, holds):
    return _whole(shared_budget, zero=True) - outstanding(holds)


def can_reserve(shared_budget, holds, amount):
    """A zero shared budget means the feature is off, so nothing can be reserved against it."""
    if type(amount) is not int or amount <= 0 or type(shared_budget) is not int or shared_budget <= 0:
        return False
    return amount <= remaining(shared_budget, holds)


def reservation_amount(needed_qty, unit_price, task_cap):
    """Value a new task may need, limited by the per-task ceiling it already has."""
    for value in (needed_qty, unit_price, task_cap):
        if type(value) is not int or value <= 0:
            raise ValueError('invalid_reservation')
    return min(needed_qty * unit_price, task_cap)


def commit_amount(reserved, total, remaining_budget):
    """Amount a hold keeps once the real purchase value is known.

    A smaller purchase needs nothing extra. A larger one may only take the extra value from
    the budget that is still unused by every other hold.
    """
    _whole(reserved)
    _whole(total)
    if type(remaining_budget) is not int:
        raise ValueError('invalid_amount')
    if total > reserved and total - reserved > remaining_budget:
        raise ValueError('shared_budget_exhausted')
    return total


def check_transition(old, new):
    if (_state(old), _state(new)) not in TRANSITIONS:
        raise ValueError('invalid_budget_transition')


def settle_on_terminal(state, purchase_state, received_qty):
    """State a hold must move to when its task ends, or None when the hold stays as it is.

    An unused reservation, or a commitment whose purchase was cancelled before any receipt,
    spent nothing. A purchase that received stock keeps its commitment because the value was spent.
    """
    if _state(state) == 'reserved':
        return 'released'
    if state == 'committed' and purchase_state == 'cancel' and received_qty == 0:
        return 'released'
    return None


def check_option(unit_price, lead_days):
    """An alternative supplier needs a positive price and a bounded expected lead time."""
    if (type(unit_price) is not int or not 1 <= unit_price <= MAX_UNIT_PRICE
            or type(lead_days) is not int or not 1 <= lead_days <= MAX_LEAD_DAYS):
        raise ValueError('invalid_supplier_option')


def validate_notice(kind, delay_days):
    """Only a delay carries a number of days; the other notices must not."""
    if kind not in NOTICE_KINDS:
        raise ValueError('invalid_supply_notice')
    if kind == 'delayed':
        if type(delay_days) is not int or not 1 <= delay_days <= MAX_DELAY_DAYS:
            raise ValueError('invalid_supply_notice')
    elif delay_days is not None:
        raise ValueError('invalid_supply_notice')


def supplier_status(notices):
    """Status after replaying notices oldest first: the latest one decides."""
    status = ('available', None)
    for kind, delay_days in notices:
        validate_notice(kind, delay_days)
        status = {'restored': ('available', None), 'out_of_stock': ('out_of_stock', None)}.get(kind, ('delayed', delay_days))
    return status


def selectable(status, delay_days=None, tolerated_delay_days=0):
    """Whether a supplier may be chosen; a delay is acceptable only within the tolerated days."""
    if status not in SUPPLIER_STATUSES:
        raise ValueError('invalid_supplier_status')
    if status == 'delayed':
        return type(delay_days) is int and delay_days <= tolerated_delay_days
    return status == 'available'


def replan_trigger(supplier_status, supplier_selectable, purchase_state, goal_failed=False):
    """Why a goal's current supplier plan no longer holds, or None when it still does."""
    if supplier_status not in SUPPLIER_STATUSES:
        raise ValueError('invalid_supplier_status')
    if (type(supplier_selectable) is not bool or type(goal_failed) is not bool
            or purchase_state not in PURCHASE_STATES):
        raise ValueError('invalid_replan_input')
    if purchase_state == 'cancel':
        return 'purchase_cancelled'
    if goal_failed:
        return 'goal_failed'
    if supplier_status == 'out_of_stock':
        return 'supplier_out_of_stock'
    if supplier_status == 'delayed' and not supplier_selectable:
        return 'supplier_delayed'
    return None


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError('invalid_replan_input')
    return value


def replan_blocker(purchase_state, ordered_qty, received_qty, arrivals, incoming_qty, replans_done):
    """Why the server must not cancel and reorder this goal, or None when it may.

    Only a purchase that received nothing may be cancelled; the incoming stock must be exactly that
    purchase, so no other order is touched; and a product is replanned at most MAX_REPLANS times.
    """
    if purchase_state not in PURCHASE_STATES:
        raise ValueError('invalid_replan_input')
    ordered, received, evidence = _count(ordered_qty), _count(received_qty), _count(arrivals)
    incoming, done = _count(incoming_qty), _count(replans_done)
    if received > ordered:
        raise ValueError('invalid_replan_input')
    if received or evidence:
        return 'receipts_exist'
    if purchase_state not in (None, 'purchase', 'cancel'):
        return 'purchase_not_open'
    if incoming != (ordered if purchase_state == 'purchase' else 0):
        return 'incoming_mismatch'
    if done >= MAX_REPLANS:
        return 'replan_limit'
    return None


def _quantity(value):
    # Same text form as the structured decision: no sign, no decimals, no leading zero.
    if not isinstance(value, str) or not (value == '0' or (value[:1] in '123456789' and value.isascii()
                                                           and value.isdigit() and len(value) <= 6)):
        raise ValueError('allocation_invalid_line')
    return int(value)


def _shape(item):
    if not isinstance(item, dict) or set(item) != DECISION_KEYS or item['action'] not in DECISION_ACTIONS:
        raise ValueError('allocation_invalid_line')
    if not isinstance(item['line_ref'], str):
        raise ValueError('allocation_invalid_line')
    quantity = _quantity(item['quantity'])
    if item['action'] in ('order', 'replan'):
        if quantity == 0 or item['hold_reason'] is not None:
            raise ValueError('allocation_invalid_line')
    elif quantity or item['supplier_id'] is not None or item['priority'] is not None or item['hold_reason'] not in HOLD_REASONS:
        raise ValueError('allocation_invalid_line')
    return quantity


def _orderable(line):
    return [c for c in line['candidates'] if c['selectable']]


def _replan(line):
    """The replan facts of a line, or None for a plain shortage line."""
    info = line.get('replan')
    if info is None:
        return None
    blocker = info.get('blocker') if isinstance(info, dict) else None
    if (not isinstance(info, dict) or set(info) != {'blocker', 'release_minor'}
            or (blocker is not None and (not isinstance(blocker, str) or blocker not in BLOCKER_HOLD))
            or type(info['release_minor']) is not int or info['release_minor'] < 0):
        raise ValueError('invalid_replan_input')
    return info


def _hold_is_true(reason, line, leftover, orders, slots):
    info = _replan(line)
    blocker = info['blocker'] if info else None
    if blocker or reason in ('owner_review', 'replan_limit'):
        # A blocked line may only be held for the reason its blocker names; no other line may use it.
        return bool(blocker) and BLOCKER_HOLD[blocker] == reason
    options = _orderable(line)
    costs = [line['needed_qty'] * c['unit_price_minor'] for c in options]
    if reason == 'no_available_supplier':
        return not options
    if reason == 'line_cap_exceeded':
        return bool(options) and all(cost > line['line_cap'] for cost in costs)
    if reason == 'budget_limited':
        fitting = [cost for cost in costs if cost <= line['line_cap']]
        return bool(fitting) and min(fitting) > leftover
    return len(orders) >= slots  # task_limit


def validate_allocation(lines, decisions, remaining_budget, order_slots):
    """Check a portfolio decision against the frozen facts it was made from.

    Every pending line is either ordered in full from one selectable supplier or held for a reason
    that is itself checked against the facts. A line whose current purchase needs another plan is
    'replan'ned instead of ordered, and the value its old purchase releases joins the budget only
    when that line is replanned. Priorities are 1..n over all orders, and the orders together stay
    inside the available shared budget and the free task slots.
    """
    if (type(remaining_budget) is not int or remaining_budget < 0
            or type(order_slots) is not int or order_slots < 0):
        raise ValueError('invalid_amount')
    if not isinstance(lines, list) or not lines or not isinstance(decisions, list):
        raise ValueError('allocation_lines_mismatch')
    for line in lines:
        _replan(line)
    quantities = [_shape(item) for item in decisions]
    refs = [item['line_ref'] for item in decisions]
    known = {line['line_ref']: line for line in lines}
    if len(refs) != len(set(refs)) or set(refs) != set(known) or len(known) != len(lines):
        raise ValueError('allocation_lines_mismatch')
    orders, holds = [], []
    for item, quantity in zip(decisions, quantities):
        line = known[item['line_ref']]
        if item['action'] == 'hold':
            holds.append(item)
            continue
        info = _replan(line)
        if (item['action'] == 'replan') != (info is not None):
            raise ValueError('allocation_action_invalid')
        if info and info['blocker']:
            raise ValueError('allocation_replan_blocked')
        if quantity != line['needed_qty']:
            raise ValueError('allocation_quantity_mismatch')
        supplier = item['supplier_id']
        candidate = next((c for c in _orderable(line) if type(supplier) is int and c['supplier_id'] == supplier), None)
        if candidate is None:
            raise ValueError('allocation_supplier_unavailable')
        cost = quantity * candidate['unit_price_minor']
        if cost > line['line_cap']:
            raise ValueError('allocation_line_budget_exceeded')
        orders.append({'line_ref': item['line_ref'], 'quantity': quantity, 'supplier_id': supplier,
            'unit_price_minor': candidate['unit_price_minor'], 'cost_minor': cost, 'priority': item['priority'],
            'kind': item['action'], 'release_minor': info['release_minor'] if info else 0})
    if len(orders) > order_slots:
        raise ValueError('allocation_task_limit')
    priorities = [order['priority'] for order in orders]
    if any(type(value) is not int for value in priorities) or sorted(priorities) != list(range(1, len(orders) + 1)):
        raise ValueError('allocation_priority_invalid')
    total = sum(order['cost_minor'] for order in orders)
    available = remaining_budget + sum(order['release_minor'] for order in orders)
    if total > available:
        raise ValueError('allocation_budget_exceeded')
    for item in holds:
        if not _hold_is_true(item['hold_reason'], known[item['line_ref']], available - total, orders, order_slots):
            raise ValueError('allocation_hold_unjustified')
    return {'orders': sorted(orders, key=lambda order: order['priority']),
            'holds': [{'line_ref': item['line_ref'], 'hold_reason': item['hold_reason']} for item in holds]}
