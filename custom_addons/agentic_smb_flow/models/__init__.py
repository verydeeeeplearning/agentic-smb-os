from odoo.addons.agentic_smb.api.registries import register_module_bundle
from odoo.addons.agentic_smb_rules.api import register_rule_declarations

from . import flow_builder
from . import flow_run
from . import flow_agent
from . import flow_sheet
from . import flow_wizards
from . import flow_chat
from . import ops_chat
from . import flow_trigger
from . import flow_reads
from . import flow_decision
from . import flow_decision_wizard
register_rule_declarations(__file__)
register_module_bundle(__file__)
