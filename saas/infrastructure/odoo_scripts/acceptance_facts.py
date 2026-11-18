env.cr.execute('SET TRANSACTION READ ONLY')
# Read-only report on what a customer database holds, for the acceptance checks of its package. The statement above is the
# first thing this script does: from there on PostgreSQL refuses every change of this transaction, so a mistake below can
# fail but can never alter the customer's data. Nothing is saved at the end either: the shell ends the transaction.
#
# Every part is read on its own. A part that cannot be read (its module is not installed, or reading it failed) is reported
# as null and named under `unread` with the kind of error only, never with a message that could hold customer data.
unread = {}


def reading(name, read, default=None):
    try:
        with env.cr.savepoint():
            return read()
    except Exception as error:
        unread[name] = type(error).__name__
        return default


def tool_packs():
    from odoo.addons.agentic_smb.models.tool_pack import enabled_packs
    return sorted(pack.pack_id for pack in enabled_packs(env).packs)


def setup_company_currency_krw():
    """Whether every company keeps its books in KRW."""
    return all(company.currency_id.name == 'KRW' for company in env['res.company'].sudo().search([]))


def setup_warehouse():
    """Whether every company has a warehouse."""
    warehouses = env['stock.warehouse'].sudo().with_context(active_test=False)  # a KeyError without the stock module: unread
    return all(warehouses.search_count([('company_id', '=', company.id)]) for company in env['res.company'].sudo().search([]))


def workflow_facts(store, workflow_id):
    draft = env['smb.agent.definition'].sudo().search([('store_id', '=', store.id), ('workflow_ref', '=', workflow_id)], limit=1)
    if not draft:
        return None
    version = draft.published_version_id
    evidence = version.pack_evaluation_run_id
    schedules = env['smb.pack.schedule'].sudo().search_count([('store_id', '=', store.id), ('version_id', '=', version.id),
                                                               ('enabled', '=', True)]) if version else 0
    return {'installed': True, 'published': bool(version),
            'evidence_verified': bool(evidence) and evidence.status == 'verified' and evidence.execution_kind == 'real',
            'enabled_schedules': schedules}


def count(model, domain):
    return env[model].sudo().search_count(domain)  # a KeyError when the module of the model is not installed: unread


def pos_link(store):
    """How the POS of a store and its customer replenishment environments are joined. A replenishment environment whose warehouse is
    not the one the POS orders of the store are projected into (the first warehouse of the company, as the projection finds it)
    is a mismatch. An environment that keeps a product the POS maps (an active mapping of the store) is a fault when the product
    cannot hold stock or belongs to another company than the environment. Both are only read."""
    environments = env['smb.replenishment.environment'].sudo().search([('store_id', '=', store.id), ('mode', '=', 'customer_erp')])
    projected = env['stock.warehouse'].sudo().search([('company_id', '=', store.company_id.id)], limit=1)
    mapped = {mapping.product_id.id for mapping in env['smb.pos.sales.mapping'].sudo().search([('store_id', '=', store.id), ('status', '=', 'active')])}

    def cannot_hold(environment):
        product = environment.product_id
        return not product.is_storable or (bool(product.company_id) and product.company_id.id != environment.company_id.id)
    return {'pos_warehouse_mismatches': sum(1 for environment in environments if environment.warehouse_id.id != projected.id),
            'pos_product_faults': sum(1 for environment in environments if environment.product_id.id in mapped and cannot_hold(environment))}


def store_facts(store):
    part = 'store %s: ' % store.public_id
    members = store.member_ids.filtered('active')
    delivered = {}

    def workflows():
        for workflow_id in DATA['workflows']:
            found = workflow_facts(store, workflow_id)
            if found is not None:
                delivered[workflow_id] = found
        return delivered
    here = [('store_id', '=', store.id)]
    # What the operator registered for replenishment, counted by the module itself so that the registration and this check
    # read the same thing. Both counts are unread together when the module is not installed or the reading failed.
    registered = reading(part + 'replenishment registration',
                         lambda: env['smb.replenishment.environment'].sudo()._registration_counts(store)) or {}
    link = reading(part + 'pos link', lambda: pos_link(store)) or {}  # both counts are unread together
    return {
        'store_ref': store.public_id, 'name': store.name,
        'managers': len(members.filtered(lambda user: user.has_group('agentic_smb.group_smb_manager'))),
        'members': sorted(members.mapped('login')),
        # Only a connection whose provider keys the control plane keeps: one a customer made with the keys of the mock
        # provider proves nothing about the delivery.
        'connections': reading(part + 'connections', lambda: count(
            'smb.provider.connection', here + [('credential_ref', '=like', 'control:%')])),
        # A connection that reads the real store, with provider keys the control plane keeps: counted for each provider the control
        # plane asks about (DATA['providers'] is empty when the package carries no provider verified against a real account).
        'live_connections': reading(part + 'live connections', lambda: {provider: count(
            'smb.provider.connection', here + [('provider', '=', provider), ('mode', '=', 'live_readonly'),
                                               ('credential_ref', '=like', 'control:%')]) for provider in DATA['providers']}),
        'catalog_collections': reading(part + 'catalog collections', lambda: count(
            'smb.pos.sales.sync', here + [('kind', '=', 'catalog'), ('status', '=', 'complete')])),
        'order_collections': reading(part + 'order collections', lambda: count(
            'smb.pos.sales.sync', here + [('kind', '=', 'orders'), ('status', '=', 'complete')])),
        'reconciled_days': reading(part + 'reconciled days', lambda: count('smb.pos.sales.reconcile', here + [('source_complete', '=', True)])),
        'replenishment_environments': registered.get('environments'), 'replenishment_monitors': registered.get('monitors'),
        'pos_warehouse_mismatches': link.get('pos_warehouse_mismatches'), 'pos_product_faults': link.get('pos_product_faults'),
        'workflows': reading(part + 'workflows', workflows)}


SETUP = {'company_currency_krw': setup_company_currency_krw, 'warehouse': setup_warehouse}
setup = {}
for step in DATA['steps']:
    if step not in SETUP:
        unread['setup ' + step] = 'unknown step'
        continue
    held = reading('setup ' + step, SETUP[step])
    if held is not None:  # a step that could not be read is left out, so nobody takes it for done or for undone
        setup[step] = bool(held)
emit({'tool_packs': reading('tool_packs', tool_packs), 'setup': setup,
      'stores': reading('stores', lambda: [store_facts(store) for store in env['smb.store'].sudo().search([], order='id')]),
      'unread': unread})
