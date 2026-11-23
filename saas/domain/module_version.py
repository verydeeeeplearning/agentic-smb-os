"""Version and migration requirements for Store OS addons."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath


VERSION = re.compile(r'20\.0\.(\d+)\.(\d+)\.(\d+)')
VERSIONED_DIRS = frozenset({'models', 'views', 'data', 'security', 'bundles', 'migrations'})
MESSAGES = {
    'unreadable': '모듈 파일을 읽거나 해석할 수 없습니다.',
    'module_removed': '설치된 모듈을 제거하려면 이전 경로가 필요합니다.',
    'version_format': '모듈 버전을 20.0.a.b.c 형식으로 쓰세요.',
    'version_lowered': '이전 배포보다 낮은 버전을 사용할 수 없습니다.',
    'version_not_raised': '배포에 들어가는 모듈을 바꿨으므로 버전을 올리세요.',
    'migration_missing': '저장 구조가 바뀌었으므로 이번 업그레이드에서 실행할 이전 스크립트를 추가하세요.',
}


@dataclass(frozen=True)
class ModuleChange:
    module: str
    previous: str | None
    current: str | None
    paths: tuple[str, ...]
    old_storage: frozenset[tuple[str, str, str]] = frozenset()
    new_storage: frozenset[tuple[str, str, str]] = frozenset()
    migrations: tuple[str, ...] = ()
    unreadable: tuple[str, ...] = ()
    new_views: tuple[str, ...] = ()
    constraints_changed: bool = False


@dataclass(frozen=True)
class VersionViolation:
    module: str
    code: str
    path: str
    action: str


def _number(version):
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    return tuple(map(int, match.groups())) if match else None


def _migration_in_range(path, base, head):
    parts = PurePosixPath(path).parts
    if len(parts) < 3 or parts[-3] != 'migrations':
        return False
    folder = parts[-2]
    version = _number(folder if folder.startswith('20.0.') else '20.0.' + folder)
    return (version is not None and base < version <= head and
            parts[-1].endswith('.py') and parts[-1].startswith(('pre-', 'post-', 'end-')))


def version_violations(changes):
    violations = []
    for change in changes:
        manifest = f'custom_addons/{change.module}/__manifest__.py'
        if change.unreadable:
            violations.extend(VersionViolation(change.module, 'unreadable', path, MESSAGES['unreadable'])
                              for path in change.unreadable)
            continue
        if change.current is None:
            violations.append(VersionViolation(change.module, 'module_removed', manifest, MESSAGES['module_removed']))
            continue
        head = _number(change.current)
        base = _number(change.previous)
        if not head or (change.previous is not None and not base):
            violations.append(VersionViolation(change.module, 'version_format', manifest, MESSAGES['version_format']))
            continue
        if base is None:
            continue
        relevant = [path for path in change.paths if len(PurePosixPath(path).parts) >= 4
                    and PurePosixPath(path).parts[2] in VERSIONED_DIRS]
        if head < base:
            violations.append(VersionViolation(change.module, 'version_lowered', manifest, MESSAGES['version_lowered']))
        elif head == base and relevant:
            violations.append(VersionViolation(change.module, 'version_not_raised', relevant[0], MESSAGES['version_not_raised']))
        if change.old_storage - change.new_storage and not any(_migration_in_range(path, base, head) for path in change.migrations):
            violations.append(VersionViolation(change.module, 'migration_missing', manifest, MESSAGES['migration_missing']))
    return tuple(violations)
