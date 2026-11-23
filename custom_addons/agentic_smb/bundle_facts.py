"""Read the facts used by acceptance checks of the core platform."""

def connections(env, store):
    return {'connections': env['smb.provider.connection'].sudo().search_count([
        ('store_id', '=', store.id), ('credential_ref', '=like', 'control:%')])}


def live_connections(env, store, providers):
    return {provider: env['smb.provider.connection'].sudo().search_count([
        ('store_id', '=', store.id), ('provider', '=', provider), ('mode', '=', 'live_readonly'),
        ('credential_ref', '=like', 'control:%')]) for provider in providers}


def member_facts(store):
    members = store.member_ids.filtered('active')
    return {'managers': len(members.filtered(lambda user: user.has_group('agentic_smb.group_smb_manager'))),
            'members': sorted(members.mapped('login'))}


def workflow_facts(env, store, workflow_id):
    draft = env['smb.agent.definition'].sudo().search([('store_id', '=', store.id), ('workflow_ref', '=', workflow_id)], limit=1)
    if not draft:
        return None
    version = draft.published_version_id
    evidence = version.pack_evaluation_run_id
    schedules = env['smb.pack.schedule'].sudo().search_count([
        ('store_id', '=', store.id), ('version_id', '=', version.id), ('enabled', '=', True)]) if version else 0
    return {'installed': True, 'published': bool(version),
            'evidence_verified': bool(evidence) and evidence.status == 'verified' and evidence.execution_kind == 'real',
            'enabled_schedules': schedules}


FACTS = ((('connections',), connections),)
