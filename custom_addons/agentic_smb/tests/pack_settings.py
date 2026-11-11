"""Write the database settings of the tool packs the way the control plane does, with administrator rights."""

import json

from ..models.pack_effect import LIVE_SETTING
from ..models.tool_pack import PACKS_SETTING


def _write(env, key, text):
    parameters = env['ir.config_parameter'].sudo()
    record = parameters.search([('key', '=', key)])
    if record:
        record.write({'value': text})
    else:
        parameters.create({'key': key, 'value': text})


def set_tool_packs(env, value):
    """``value`` is a list of pack ids, a raw text (to test bad values), or ``None`` for an absent setting."""
    _write(env, PACKS_SETTING, '' if value is None else value if isinstance(value, str) else json.dumps(value))


def set_workflows(env, value):
    """``value`` is a list of workflow ids, a raw text (to test bad values), or ``None`` for an absent setting."""
    from ..models.workflow import WORKFLOWS_SETTING
    _write(env, WORKFLOWS_SETTING, '' if value is None else value if isinstance(value, str) else json.dumps(value))


def set_live_effects(env, on):
    """Turn live effects on (``True``), off (``False``), or write a raw text to test a value that is not the on value."""
    _write(env, LIVE_SETTING, on if isinstance(on, str) else '1' if on else '0')


def set_receipt_secret(env, secret='pack-effect-receipt-key'):
    _write(env, 'agentic_smb.i2_receipt_secret', secret)
