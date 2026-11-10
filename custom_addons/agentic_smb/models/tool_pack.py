"""Odoo side of the tool packs: the registry of this process and which packs are on in one database.

The registry is shared by every database a process serves, so a pack is on only when both hold in the requesting
database: its Odoo modules are installed, and the system parameter ``agentic_smb.tool_packs`` lists it. The parameter is
a JSON list of pack ids written by the control plane. When it is absent the database is in local test mode and every
pack whose modules are installed is on. Only administrators can write system parameters.
"""

import json

from ..tool_pack_contract import REGISTRY, EnabledPacks, PackError, register_module_packs
from .control_record import ControlError

PACKS_SETTING = 'agentic_smb.tool_packs'

register_module_packs(__file__)


def installed_modules(env):
    return set(env['ir.module.module'].sudo().search([('state', '=', 'installed')]).mapped('name'))


def entitled_packs(env):
    """The pack ids the database may use, or ``None`` when the setting is absent."""
    raw = env['ir.config_parameter'].sudo().get_str(PACKS_SETTING)
    if not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError as error:
        raise ControlError('tool_pack_setting_invalid', 503) from error


def enabled_packs(env):
    try:
        return REGISTRY.enabled(installed_modules(env), entitled_packs(env))
    except PackError as error:
        raise ControlError(error.code, 503) from error


def require_pack(env, pack_id):
    try:
        return enabled_packs(env).require(pack_id)
    except PackError as error:
        raise ControlError(error.code, 403) from error


def pack_for_compiler(packs, pack_id):
    """The pack a compiler checks its tools against.

    A compiler called without ``packs`` has no database to ask, so it accepts every registered pack: this is the
    behavior it had before packs existed, and it keeps the compilers usable from tests and scripts.
    """
    try:
        return (EnabledPacks.of(REGISTRY.packs()) if packs is None else packs).require(pack_id)
    except PackError as error:
        raise ControlError(error.code, 403) from error
