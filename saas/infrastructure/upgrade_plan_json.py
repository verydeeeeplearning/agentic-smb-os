"""Read and write the operator's reviewed plan. The use case compares it in full before mutation."""

import json
from pathlib import Path


def read_upgrade_plan(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'could not read upgrade plan {path}: {error}') from error
    if not isinstance(payload, dict):
        raise ValueError('an upgrade plan must be a JSON object')
    return payload


def write_upgrade_plan(path: Path, payload: dict) -> None:
    try:
        with path.open('x', encoding='utf-8') as output:
            output.write(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
    except OSError as error:
        raise ValueError(f'could not write upgrade plan {path}: {error}') from error
