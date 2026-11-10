"""Reads the model prices the gateway charges against. A test keeps the numbers equal to the ones agentic_smb uses inside Odoo."""

import json
from pathlib import Path

from saas.domain.model_usage import ModelPrice


def load_model_prices(path: Path) -> dict[str, ModelPrice]:
    models = json.loads(Path(path).read_text(encoding='utf-8'))['models']
    return {name: ModelPrice(name, entry['input_micro_usd_per_10_tokens'], entry['output_micro_usd_per_10_tokens'])
            for name, entry in models.items()}
