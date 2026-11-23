"""What a restored database must equal, and what an upgrade must not lose.

A fingerprint records table counts, tenant data checksums, installed modules, file store size, and counts of manual
fields and models. A restore must give back what was backed up. An upgrade can change module data such as views and
menus, but must preserve business rows, installed modules and manual definitions."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

# Tables whose rows an upgrade must never reduce. A trailing % means "every table that starts with this".
DATA_TABLE_PATTERNS = ('smb_%', 'res_partner', 'res_users', 'res_company', 'sale_%', 'account_%', 'stock_%', 'purchase_%',
                       'pos_%', 'product_%', 'x_%')
# Tables whose content is compared bit for bit after a restore.
CHECKSUM_TABLE_PATTERNS = ('smb_%', 'res_users', 'res_partner', 'ir_config_parameter', 'ir_module_module', 'x_%')


def matches(table: str, patterns: Iterable[str]) -> bool:
    for pattern in patterns:
        if pattern.endswith('%'):
            if table.startswith(pattern[:-1]):
                return True
        elif table == pattern:
            return True
    return False


@dataclass(frozen=True)
class DataFingerprint:
    table_counts: Mapping[str, int]
    checksums: Mapping[str, str]
    modules: frozenset[str]
    file_count: int
    file_bytes: int
    custom_counts: Mapping[str, int] | None = None

    def to_dict(self) -> dict:
        return {'table_counts': dict(sorted(self.table_counts.items())), 'checksums': dict(sorted(self.checksums.items())),
                'modules': sorted(self.modules), 'file_count': self.file_count, 'file_bytes': self.file_bytes,
                'custom_counts': dict(self.custom_counts) if self.custom_counts is not None else None}

    @classmethod
    def from_dict(cls, data: Mapping) -> 'DataFingerprint':
        counts = data.get('custom_counts')
        return cls(table_counts=dict(data['table_counts']), checksums=dict(data['checksums']), modules=frozenset(data['modules']),
                   file_count=int(data['file_count']), file_bytes=int(data['file_bytes']), custom_counts=dict(counts) if counts is not None else None)


def restore_differences(expected: DataFingerprint, actual: DataFingerprint) -> tuple[str, ...]:
    """Every way the restored database differs from what was backed up. An empty tuple means it is the same."""
    found: list[str] = []
    for table in sorted(set(expected.table_counts) | set(actual.table_counts)):
        before, after = expected.table_counts.get(table), actual.table_counts.get(table)
        if before is None:
            found.append(f'table {table} exists in the restored database but not in the backup ({after} rows)')
        elif after is None:
            found.append(f'table {table} is missing from the restored database ({before} rows in the backup)')
        elif before != after:
            found.append(f'table {table}: {before} rows in the backup, {after} after the restore')
    for table in sorted(set(expected.checksums) | set(actual.checksums)):
        before, after = expected.checksums.get(table), actual.checksums.get(table)
        # Older manifests have no checksum for custom tables, but still record their row counts.
        if before is None and expected.custom_counts is None and table.startswith('x_'):
            continue
        if before is None or after is None:
            found.append(f'content checksum of table {table} exists on one side only')
        elif before != after:
            found.append(f'content of table {table} differs after the restore')
    if expected.custom_counts is not None and actual.custom_counts is not None:
        for kind in ('fields', 'models'):
            before, after = expected.custom_counts[kind], actual.custom_counts[kind]
            if before != after:
                found.append(f'custom {kind}: {before} in the backup, {after} after the restore')
    if missing := sorted(expected.modules - actual.modules):
        found.append(f'modules missing after the restore: {", ".join(missing)}')
    if extra := sorted(actual.modules - expected.modules):
        found.append(f'modules that were not in the backup: {", ".join(extra)}')
    if expected.file_count != actual.file_count:
        found.append(f'file store: {expected.file_count} files in the backup, {actual.file_count} after the restore')
    if expected.file_bytes != actual.file_bytes:
        found.append(f'file store: {expected.file_bytes} bytes in the backup, {actual.file_bytes} after the restore')
    return tuple(found)


def loss_differences(before: DataFingerprint, after: DataFingerprint, patterns: Iterable[str] = DATA_TABLE_PATTERNS) -> tuple[str, ...]:
    """Data rows, tables, manual definitions or modules lost during an upgrade."""
    patterns = tuple(patterns)
    found: list[str] = []
    for table in sorted(before.table_counts):
        if not matches(table, patterns):
            continue
        rows_before, rows_after = before.table_counts[table], after.table_counts.get(table)
        if rows_after is None:
            found.append(f'table {table} vanished ({rows_before} rows before)')
        elif rows_after < rows_before:
            found.append(f'table {table} lost rows: {rows_before} before, {rows_after} after')
    if before.custom_counts is not None and after.custom_counts is not None:
        for kind in ('fields', 'models'):
            count_before, count_after = before.custom_counts[kind], after.custom_counts[kind]
            if count_after < count_before:
                found.append(f'custom {kind} lost: {count_before} before, {count_after} after')
    if gone := sorted(before.modules - after.modules):
        found.append(f'modules no longer installed: {", ".join(gone)}')
    return tuple(found)
