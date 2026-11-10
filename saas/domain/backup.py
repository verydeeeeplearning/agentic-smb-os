"""Proof that a copy of a tenant's data exists somewhere, and proof that a copy can be restored."""

from dataclasses import dataclass
from datetime import datetime

SNAPSHOT = 'cluster_snapshot'  # a clone inside the same PostgreSQL cluster: cheap, but it dies with the cluster
PG_DUMP = 'pg_dump'  # a dump and a file store archive in a folder: it can be moved off the cluster


@dataclass(frozen=True)
class BackupRecord:
    kind: str  # SNAPSHOT or PG_DUMP. The kind says how far the copy protects.
    location: str
    taken_at: datetime
    size_bytes: int

    def __post_init__(self):
        if not self.kind or not self.location:
            raise ValueError('a backup needs a kind and a location')
        if self.size_bytes < 0:
            raise ValueError('a backup cannot have a negative size')


@dataclass(frozen=True)
class RestoreCheck:
    """The result of restoring a backup into a scratch database and comparing it with what was backed up."""
    location: str
    checked_at: datetime
    ok: bool
    differences: tuple[str, ...]
    seconds: float
