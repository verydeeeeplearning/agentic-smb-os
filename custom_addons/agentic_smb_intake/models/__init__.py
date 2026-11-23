from odoo.addons.agentic_smb.api.registries import register_module_bundle, register_module_packs

from . import intake
from . import intake_pack

register_module_bundle(__file__)
register_module_packs(__file__)
