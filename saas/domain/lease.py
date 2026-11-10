"""A lease: the right of one worker to process one workload of one tenant until a given time.

The epoch grows by one every time a new holder takes over, so anything a stale holder still sends can be told apart
from what the current holder sends. All functions take the time as an argument; none of them reads a clock."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from saas.domain.errors import InvalidLeaseError, LeaseLostError

_WORKLOAD = re.compile(r'[a-z][a-z0-9_:.-]{0,99}')
_HOLDER = re.compile(r'[A-Za-z0-9_:.@-]{1,100}')
MIN_TTL_SECONDS, MAX_TTL_SECONDS = 5, 600


@dataclass(frozen=True)
class Lease:
    tenant_id: str
    workload: str
    holder: str
    epoch: int
    expires_at: datetime

    def is_active(self, now: datetime) -> bool:
        return now < self.expires_at

    def is_held_by(self, holder: str, epoch: int, now: datetime) -> bool:
        return self.holder == holder and self.epoch == epoch and self.is_active(now)


def valid_workload(name: str) -> str:
    if not isinstance(name, str) or not _WORKLOAD.fullmatch(name):
        raise InvalidLeaseError(f'bad workload name {name!r}')
    return name


def valid_holder(name: str) -> str:
    if not isinstance(name, str) or not _HOLDER.fullmatch(name):
        raise InvalidLeaseError(f'bad holder name {name!r}')
    return name


def valid_ttl(seconds: int) -> timedelta:
    if type(seconds) is not int or not MIN_TTL_SECONDS <= seconds <= MAX_TTL_SECONDS:
        raise InvalidLeaseError(f'a lease lasts {MIN_TTL_SECONDS} to {MAX_TTL_SECONDS} whole seconds')
    return timedelta(seconds=seconds)


def claim(current: Lease | None, *, tenant_id: str, workload: str, holder: str, now: datetime, ttl: timedelta) -> Lease | None:
    """The lease `holder` gets by claiming now, or None when another holder still has an active lease."""
    if current is not None and current.is_active(now):
        if current.holder != holder:
            return None
        return Lease(tenant_id, workload, holder, current.epoch, now + ttl)
    epoch = 1 if current is None else current.epoch + 1  # an expired holder may have been replaced meanwhile
    return Lease(tenant_id, workload, holder, epoch, now + ttl)


def renew(current: Lease | None, *, holder: str, epoch: int, now: datetime, ttl: timedelta) -> Lease:
    """Extend a lease that is still held. An expired lease is lost even if nobody has taken it yet."""
    if current is None or not current.is_held_by(holder, epoch, now):
        raise LeaseLostError('the lease is no longer held by this worker')
    return Lease(current.tenant_id, current.workload, holder, epoch, now + ttl)


def release(current: Lease | None, *, holder: str, epoch: int, now: datetime) -> Lease | None:
    """The lease after its holder gives it up: expired now, with the epoch kept so the next holder gets a higher one.
    None when this holder does not hold it, so there is nothing to change."""
    if current is None or not current.is_held_by(holder, epoch, now):
        return None
    return Lease(current.tenant_id, current.workload, holder, epoch, now)
