"""The day a trial run of a delivered workflow is asked for. Nothing here talks to a database, Odoo or the clock."""

import re
from datetime import date

from saas.domain.errors import DomainError

_DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
_NOT_A_DAY = 'the business day of a trial run is a calendar day written as YYYY-MM-DD'


class InvalidTrialRunError(DomainError):
    """A request for a trial run that no database could carry out."""


def valid_business_date(value: object) -> str:
    """A calendar day written as YYYY-MM-DD, exactly. Other spellings of a day are not guessed at."""
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise InvalidTrialRunError(_NOT_A_DAY)
    try:
        date.fromisoformat(value)
    except ValueError:
        raise InvalidTrialRunError(_NOT_A_DAY) from None
    return value
