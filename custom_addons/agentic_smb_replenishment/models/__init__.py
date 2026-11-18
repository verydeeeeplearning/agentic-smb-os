from odoo.addons.agentic_smb.tool_pack_contract import register_module_packs

register_module_packs(__file__)

from . import replenishment
from . import budget
from . import supply
from . import monitor
from . import approval
from . import replan
from . import studio
from . import studio_authoring
from . import studio_control
from . import studio_expression
from . import portfolio
