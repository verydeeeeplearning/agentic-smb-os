from odoo.addons.agentic_smb.api.registries import register_module_bundle, register_module_packs
from odoo.addons.agentic_smb_rules.api import register_rule_declarations
from ..bundle_facts import FACTS

register_module_bundle(__file__, facts=FACTS)
register_module_packs(__file__)
register_rule_declarations(__file__)

from . import replenishment
from . import terms_guard
from . import budget
from . import supply
from . import monitor
from . import replenishment_settings
from . import approval
from . import replenishment_home
from . import replan
from . import studio
from . import studio_authoring
from . import studio_control
from . import studio_expression
from . import portfolio
from . import decision_sources
from . import replenishment_proposal
