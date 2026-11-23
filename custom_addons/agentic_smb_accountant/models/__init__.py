from odoo.addons.agentic_smb.api.registries import register_module_bundle
from odoo.addons.agentic_smb.api.registries import setup_chart_of_accounts_kr, step_chart_of_accounts_kr

from . import accountant_export
from . import accountant_format
from . import accountant_grant
from . import accountant_wizard

register_module_bundle(__file__, setup={'chart_of_accounts_kr': (step_chart_of_accounts_kr, setup_chart_of_accounts_kr)},
                       facts=[(('accountant_export_runs',), accountant_export.accountant_export_fact)])
