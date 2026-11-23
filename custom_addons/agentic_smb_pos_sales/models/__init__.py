from odoo.addons.agentic_smb.api.registries import (register_module_bundle, register_module_packs, register_module_providers,
                                                  register_module_workflows)
from ..bundle_facts import FACTS

register_module_bundle(__file__, facts=FACTS)
register_module_packs(__file__)
register_module_providers(__file__)
register_module_workflows(__file__)

from . import pos_sales
from . import pos_sales_home
from . import pos_sales_pack
from . import decision_sources
