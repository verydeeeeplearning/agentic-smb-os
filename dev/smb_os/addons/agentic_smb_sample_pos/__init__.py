"""Test only: registers the provider entry of the made-up second POS provider. This folder is not on the addons path of
any customer environment; a run that wants the provider adds the folder to the path and installs the module."""

from odoo.addons.agentic_smb.provider_registry import register_module_providers

register_module_providers(__file__)
