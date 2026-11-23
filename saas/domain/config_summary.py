"""Configuration evidence that can leave the tenant database."""

import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime


_KINDS = frozenset({'data_format', 'workflow', 'business_rule', 'role_assignment', 'display_name'})
_DIGEST = re.compile(r'[0-9a-f]{64}')
_KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}')
_CODE = re.compile(r'[a-z][a-z0-9_]{0,63}')
_ERROR_TYPE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')
_PARTS = frozenset({'configuration', 'custom_fields', 'custom_models', 'module_versions'})
SNAPSHOT_EVENTS = frozenset({'provision', 'package_apply', 'upgrade_before', 'upgrade_after', 'rehearsal_before', 'rehearsal_after'})


@dataclass(frozen=True)
class ConfigIssue:
    kind: str
    key: str
    code: str


@dataclass(frozen=True)
class ConfigSummary:
    counts: dict[str, int]
    revisions: int
    fingerprint: str | None
    invalid: tuple[ConfigIssue, ...]
    custom_fields: int | None
    custom_models: int | None
    module_versions: dict[str, str]
    unread: dict[str, str]

    def as_payload(self) -> dict:
        payload = asdict(self)
        return {**payload, 'invalid': list(payload['invalid']), 'invalid_count': len(self.invalid)}

    @classmethod
    def from_payload(cls, value: dict) -> 'ConfigSummary':
        expected = {'counts', 'revisions', 'fingerprint', 'invalid', 'invalid_count', 'custom_fields', 'custom_models',
                    'module_versions', 'unread'}
        if not isinstance(value, dict) or value.keys() != expected:
            raise ValueError('invalid configuration summary')
        counts, revisions, fingerprint = value['counts'], value['revisions'], value['fingerprint']
        raw_issues, versions, unread = value['invalid'], value['module_versions'], value['unread']
        if (not isinstance(counts, dict) or set(counts) - _KINDS or any(not _count(n) for n in counts.values())
                or not _count(revisions) or not isinstance(raw_issues, list) or not _count(value['invalid_count'])
                or value['invalid_count'] != len(raw_issues)):
            raise ValueError('invalid configuration counts')
        if (not isinstance(unread, dict) or set(unread) - _PARTS
                or any(not isinstance(name, str) or not _ERROR_TYPE.fullmatch(name) for name in unread.values())):
            raise ValueError('invalid unread parts')
        if fingerprint is None:
            if 'configuration' not in unread or counts or revisions or raw_issues:
                raise ValueError('a missing configuration fingerprint needs a read error and no configuration counts')
        elif 'configuration' in unread or not isinstance(fingerprint, str) or not _DIGEST.fullmatch(fingerprint):
            raise ValueError('invalid configuration fingerprint')
        for part in ('custom_fields', 'custom_models'):
            if not (value[part] is None if part in unread else _count(value[part])):
                raise ValueError('invalid custom Odoo data count')
        if not isinstance(versions, dict) or any(
                not re.fullmatch(r'agentic_smb(?:_[a-z0-9_]+)?', name) or not isinstance(version, str)
                or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', version)
                for name, version in versions.items()):
            raise ValueError('invalid product module versions')
        invalid = []
        for row in raw_issues:
            if (not isinstance(row, dict) or row.keys() != {'kind', 'key', 'code'} or row['kind'] not in _KINDS
                    or not isinstance(row['key'], str) or not _KEY.fullmatch(row['key'])
                    or not isinstance(row['code'], str) or not _CODE.fullmatch(row['code'])):
                raise ValueError('invalid configuration issue')
            invalid.append(ConfigIssue(**row))
        return cls(dict(counts), revisions, fingerprint, tuple(invalid), value['custom_fields'], value['custom_models'],
                   dict(versions), dict(unread))


def _count(value) -> bool:
    return type(value) is int and value >= 0


@dataclass(frozen=True)
class DeliverySnapshot:
    tenant_id: str
    event: str
    package_revision: int | None
    code_version: str
    summary: ConfigSummary | None
    error: str | None
    recorded_at: datetime

    def __post_init__(self):
        if self.event not in SNAPSHOT_EVENTS:
            raise ValueError('unknown delivery snapshot event')
        if self.error is not None and not _ERROR_TYPE.fullmatch(self.error):
            raise ValueError('delivery snapshot errors must be error types or codes')


def config_differences(before: ConfigSummary | None, after: ConfigSummary | None) -> tuple[str, ...]:
    if after is None or 'configuration' in after.unread:
        return ('config: summary unread after update',)
    if before is None or 'configuration' in before.unread:
        return ()
    differences = [
        f'config: {kind} items {count} -> {after.counts.get(kind, 0)}'
        for kind, count in sorted(before.counts.items()) if after.counts.get(kind, 0) < count
    ]
    if after.revisions < before.revisions:
        differences.append(f'config: revisions {before.revisions} -> {after.revisions}')
    old, new = Counter(issue.kind for issue in before.invalid), Counter(issue.kind for issue in after.invalid)
    differences.extend(f'config: {kind} invalid {old[kind]} -> {count}' for kind, count in sorted(new.items()) if count > old[kind])
    added = Counter(after.invalid) - Counter(before.invalid)
    differences.extend(f'config: {issue.kind} added {issue.code} at {issue.key}'
                       for issue in added if new[issue.kind] <= old[issue.kind])
    return tuple(differences)
