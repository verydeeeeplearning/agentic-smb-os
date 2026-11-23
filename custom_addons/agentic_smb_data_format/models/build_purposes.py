import json
from pathlib import Path

from odoo.addons.agentic_smb.api.records import ControlError
from odoo.addons.agentic_smb.api.registries import register_build_purpose

from ..data_format_contract import validate_hints, validate_mapping

_MODULE = 'agentic_smb_data_format'


def packet(purpose, value):
    source = Path(__file__).parents[1] / 'build_purposes' / f'{purpose}.json'
    return {**json.loads(source.read_text(encoding='utf-8')), 'input': value}


def _session(request):
    sessions = request.env['smb.data.import.session'].with_user(request.owner_id)
    session = sessions.browse(int(request.source_ref)).exists()
    if not session or session.store_id != request.store_id or session.store_id.company_id != request.company_id:
        raise ControlError('build_import_session_unavailable', 403)
    return session._scope()


def validate_columns(request, proposal):
    session = _session(request)
    return validate_mapping(proposal, set(session._unmapped_columns().mapped('position')), session._available_mapping_fields())


def apply_columns(request, proposal):
    session = _session(request)
    session._apply_columns(validate_columns(request, proposal))


def validate_values(request, proposal):
    session = _session(request)
    return validate_hints(proposal, set(session._unresolved_terms()))


def apply_values(request, proposal):
    session = _session(request)
    session._update({'value_proposal': validate_values(request, proposal)['values']})


register_build_purpose('import_mapping', _MODULE, validate_columns, apply_columns)
register_build_purpose('value_interpretation', _MODULE, validate_values, apply_values)
