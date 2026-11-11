from odoo.addons.agentic_smb.tool_pack_contract import register_module_packs
from odoo.addons.agentic_smb.workflow_contract import register_module_workflows

register_module_packs(__file__)
register_module_workflows(__file__)

from . import pos_sales
from . import pos_sales_pack
