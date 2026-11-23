"""Integer purchasing units and immutable evidence for a replenishment goal."""

import hashlib
import json

if __package__:
    from odoo.addons.agentic_smb.api.records import LIMITS
else:
    from platform_limits import LIMITS


def terms_hash(terms):
    payload = json.dumps(terms, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def order_range(needed, factor, supplier_minimum, overshoot_percent, budget_minor, purchase_price_minor, *,
                maximum_units=LIMITS['replenishment.max_quantity']):
    values = (needed, factor, supplier_minimum, overshoot_percent, budget_minor, purchase_price_minor, maximum_units)
    if (any(type(value) is not int or value < 0 for value in values) or not factor or overshoot_percent > 100 or not maximum_units):
        raise ValueError('invalid_replenishment_terms')
    if needed == 0:
        return 0, 0
    required = (needed + factor - 1) // factor
    target_maximum = min(required * (100 + overshoot_percent) // 100, maximum_units)
    budget_maximum = budget_minor // purchase_price_minor if purchase_price_minor else target_maximum
    allowed_maximum = min(target_maximum, budget_maximum)
    if supplier_minimum > allowed_maximum:
        raise ValueError('supplier_minimum_over_range')
    if required > allowed_maximum:
        raise ValueError('purchase_budget_exhausted')
    return max(required, supplier_minimum), allowed_maximum


def check_order(qty, bounds):
    if type(qty) is not int or qty <= 0 or not bounds[0] <= qty <= bounds[1]:
        raise ValueError('purchase_quantity_out_of_range')
    return qty
