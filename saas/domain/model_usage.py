"""Prices of model calls and the rule that keeps a tenant inside its monthly budget.

All money is whole micro USD. The cost formula is the one agentic_smb uses inside Odoo (agent_profile.cost_micro),
so a call costs the same here and there."""

import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum

from saas.domain.errors import (InvalidCallTransitionError, InvalidModelBudgetError, InvalidModelPriceError,
                                InvalidUsagePeriodError)


class Purpose(str, Enum):
    OPERATIONS = 'operations'
    BUILD = 'build'


class CallStatus(str, Enum):
    HELD = 'held'  # reserved, the answer has not come back yet
    SETTLED = 'settled'  # the answer came back and the real cost replaced the reservation
    UNKNOWN = 'unknown'  # the answer did not come back or had no usage: the reservation stays
    REJECTED = 'rejected'  # refused before the provider: it would have exceeded the budget


def _whole_positive(value: object) -> bool:
    return type(value) is int and value > 0


@dataclass(frozen=True)
class ModelPrice:
    model: str
    input_micro_usd_per_10_tokens: int
    output_micro_usd_per_10_tokens: int

    def __post_init__(self):
        if not self.model or not _whole_positive(self.input_micro_usd_per_10_tokens) \
                or not _whole_positive(self.output_micro_usd_per_10_tokens):
            raise InvalidModelPriceError(f'price of {self.model!r} needs a name and positive whole rates')

    def cost(self, input_tokens: int, output_tokens: int) -> int:
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError('token counts cannot be negative')
        return (input_tokens * self.input_micro_usd_per_10_tokens
                + output_tokens * self.output_micro_usd_per_10_tokens + 9) // 10

    def reserve(self, input_bytes: int, max_output_tokens: int) -> int:
        """Worst case before the call: every UTF-8 byte of the request is a token and the whole output cap is used."""
        return self.cost(input_bytes, max_output_tokens)


def fits_budget(*, limit: int, used_or_held: int, reserve: int) -> bool:
    return used_or_held + reserve <= limit


def usage_period(now: datetime) -> str:
    """The budget period of a moment: its UTC calendar month, as YYYY-MM."""
    if now.tzinfo is None:
        raise ValueError('a time without a time zone has no budget period')
    return f'{now.astimezone(timezone.utc):%Y-%m}'


@dataclass(frozen=True)
class CallRecord:
    call_id: str
    tenant_id: str
    period: str
    model: str
    status: CallStatus
    reserved_micro_usd: int
    actual_micro_usd: int | None
    input_tokens: int | None
    output_tokens: int | None
    response_id: str | None
    created_at: datetime
    purpose: Purpose = Purpose.OPERATIONS


@dataclass(frozen=True)
class PeriodUsage:
    """What a tenant has used in one period. Held money (reserved or unknown calls) counts against the budget like spent money."""
    settled_micro_usd: int
    held_micro_usd: int
    rejected_calls: int
    calls: int

    @property
    def used_or_held_micro_usd(self) -> int:
        return self.settled_micro_usd + self.held_micro_usd


def open_call(usage: PeriodUsage, *, limit: int, call_id: str, tenant_id: str, model: str, reserve: int, now: datetime,
              purpose: Purpose = Purpose.OPERATIONS) -> CallRecord:
    """The record of a call that is about to start: held when its worst case fits the budget, rejected when it does not."""
    fits = fits_budget(limit=limit, used_or_held=usage.used_or_held_micro_usd, reserve=reserve)
    return CallRecord(call_id=call_id, tenant_id=tenant_id, period=usage_period(now), model=model,
                      status=CallStatus.HELD if fits else CallStatus.REJECTED, reserved_micro_usd=reserve,
                      actual_micro_usd=None, input_tokens=None, output_tokens=None, response_id=None, created_at=now, purpose=purpose)


def _require_held(record: CallRecord) -> None:
    if record.status is not CallStatus.HELD:
        raise InvalidCallTransitionError(f'call {record.call_id} is {record.status.value}, not held')


def settle_call(record: CallRecord, *, actual_micro_usd: int, input_tokens: int, output_tokens: int, response_id: str | None) -> CallRecord:
    """Replace the reservation with the real cost. The reservation assumes at most one token per byte, which holds for text;
    if a provider ever reports more, the real cost is recorded as it is, and the budget check of the next call sees it."""
    _require_held(record)
    return replace(record, status=CallStatus.SETTLED, actual_micro_usd=actual_micro_usd, input_tokens=input_tokens,
                   output_tokens=output_tokens, response_id=response_id)


def fail_call(record: CallRecord) -> CallRecord:
    """The answer did not come back or carried no usage: the reservation stays, because the provider may have charged."""
    _require_held(record)
    return replace(record, status=CallStatus.UNKNOWN)


_PERIOD = re.compile(r'20[0-9]{2}-(0[1-9]|1[0-2])')


def valid_budget(value: object) -> int:
    """A monthly budget in whole micro USD. Zero is allowed: it blocks every call."""
    if type(value) is not int or value < 0:
        raise InvalidModelBudgetError('a monthly model budget is a whole number of micro USD, zero or more')
    return value


def valid_period(text: object) -> str:
    if not isinstance(text, str) or not _PERIOD.fullmatch(text):
        raise InvalidUsagePeriodError('a usage period is written YYYY-MM')
    return text
