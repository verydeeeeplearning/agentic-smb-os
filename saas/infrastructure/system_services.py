"""ClockPort, SecretGeneratorPort and IdGeneratorPort backed by the operating system."""

import secrets
import uuid
from datetime import datetime, timezone

from saas.domain.secret import Secret


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class RandomSecretGenerator:
    def __init__(self, nbytes: int = 24):
        self._nbytes = nbytes

    def new_secret(self) -> Secret:
        return Secret(secrets.token_urlsafe(self._nbytes))


class UuidGenerator:
    def new_id(self) -> str:
        return uuid.uuid4().hex
