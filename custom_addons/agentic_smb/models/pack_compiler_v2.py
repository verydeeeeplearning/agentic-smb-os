"""A pack asset with a bounded list of optional read tools."""

from . import pack_compiler as legacy
from .control_record import ControlError, digest
from ..tool_pack_contract import REGISTRY

SCHEMA_VERSION = 8
COMPILER_VERSION = 'smb-pack-2'
PROFILE = dict(legacy.PACK_PROFILE, version='pack-luna-2', prompt_version=COMPILER_VERSION, tool_registry_version='tool-packs@2')


def bundle(definition, packs=None):
    if not isinstance(definition, dict) or definition.get('schema_version') != SCHEMA_VERSION:
        raise ControlError('pack_schema_required', 422)
    nodes = definition.get('nodes')
    if not isinstance(nodes, list) or not all(isinstance(node, dict) for node in nodes):
        raise ControlError('pack_nodes_invalid', 422)
    agents = [node for node in nodes if node.get('kind') == 'agent']
    if len(agents) != 1 or not isinstance(config := agents[0].get('config'), dict) or set(config) != {'instruction', 'tools'}:
        raise ControlError('pack_node_config', 422)
    keys = config['tools']
    if (not isinstance(keys, list) or len(keys) > 4 or not all(isinstance(key, str) for key in keys)
            or len(set(keys)) != len(keys)):
        raise ControlError('pack_node_config', 422)
    installed = REGISTRY.packs() if packs is None else packs.packs
    read_tools = {tool.key: tool for pack in installed if pack.kind == 'reads' for tool in pack.tools}
    required = {node.get('config', {}).get('tool_key') for node in nodes
                if node.get('kind') == 'read' and isinstance(node.get('config'), dict)}
    if not set(keys) <= read_tools.keys() - required:
        raise ControlError('pack_node_config', 422)
    legacy_nodes = [dict(node, config={'instruction': config['instruction']}) if node is agents[0] else node for node in nodes]
    manifest = legacy.bundle(dict(definition, schema_version=legacy.SCHEMA_VERSION, nodes=legacy_nodes), packs)
    normalized = manifest['definition']
    normalized['schema_version'] = SCHEMA_VERSION
    next(node for node in normalized['nodes'] if node['kind'] == 'agent')['config'] = dict(config)
    return dict(manifest, definition_hash=digest(normalized), compiler_version=COMPILER_VERSION, model_profile=dict(PROFILE),
                optional_reads=[read_tools[key].to_dict() for key in keys])
