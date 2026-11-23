env.cr.execute('SET TRANSACTION READ ONLY')

from odoo.addons.agentic_smb.api.registries import bundles_for, enabled_packs
from odoo.addons.agentic_smb.bundle_facts import live_connections, member_facts, workflow_facts

unread = {}
registered = bundles_for(env)
steps = {name: step for bundle in registered for name, step in bundle.setup.items()}


def reading(name, read, default=None):
    try:
        with env.cr.savepoint(flush=False):
            return read()
    except Exception as error:
        unread[name] = type(error).__name__
        return default


def read_counts(provider, store):
    result = provider.read(env, store)
    if (not isinstance(result, dict) or set(result) != set(provider.names)
            or any(value is not None and (type(value) is not int or value < 0) for value in result.values())):
        raise ValueError('invalid fact provider result')
    return result


def store_facts(store):
    prefix = f'store {store.public_id}: '
    counts = dict.fromkeys(DATA['facts'])
    for bundle in registered:
        for provider in bundle.facts:
            wanted = counts.keys() & set(provider.names)
            if not wanted:
                continue
            supplied = reading(prefix + bundle.module + ':' + provider.read.__name__, lambda: read_counts(provider, store), {})
            counts.update((name, supplied.get(name)) for name in wanted)

    def workflows():
        return {name: result for name in DATA['workflows'] if (result := workflow_facts(env, store, name)) is not None}

    return {'store_ref': store.public_id, 'name': store.name, **member_facts(store), 'counts': counts,
            'workflows': reading(prefix + 'workflows', workflows),
            'live_connections': reading(prefix + 'live connections', lambda: live_connections(env, store, DATA['providers']))}


setup = {}
books = {}
if 'chart_of_accounts_kr' in DATA['steps']:
    from odoo.addons.agentic_smb.bundle_setup import company_books_facts
    books['companies'] = reading('company books', lambda: company_books_facts(env))
for name in DATA['steps']:
    if name not in steps:
        unread['setup ' + name] = 'UnknownSetupStep'
        continue
    held = reading('setup ' + name, lambda: steps[name].holds(env))
    if held is not None:
        setup[name] = bool(held)
emit({'tool_packs': reading('tool_packs', lambda: sorted(pack.pack_id for pack in enabled_packs(env).packs)), 'setup': setup,
      'stores': reading('stores', lambda: [store_facts(store) for store in env['smb.store'].sudo().search([], order='id')]),
      'unread': unread, **books})
