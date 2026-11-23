"""Versioned interface for Store OS addons.

Product addons extend smb.control.record and the product models they depend on,
including smb.provider.connection and smb.pack.run. The core app menu
agentic_smb.agentic_smb_menu_root, agentic_smb.smb_agent_builder_menu and the
existing role group XML IDs remain available to dependent addons.
"""

from .. import decision_protocol as decision_protocol

API_VERSION = 1
