"""Report POS collection progress from completed customer data."""

def _collections(env, store, kind):
    return env['smb.pos.sales.sync'].sudo().search_count([
        ('store_id', '=', store.id), ('kind', '=', kind), ('status', '=', 'complete')])


def catalog_collections(env, store):
    return {'catalog_collections': _collections(env, store, 'catalog')}


def order_collections(env, store):
    return {'order_collections': _collections(env, store, 'orders')}


def reconciled_days(env, store):
    return {'reconciled_days': env['smb.pos.sales.reconcile'].sudo().search_count([
        ('store_id', '=', store.id), ('source_complete', '=', True)])}


FACTS = (
    (('catalog_collections',), catalog_collections),
    (('order_collections',), order_collections),
    (('reconciled_days',), reconciled_days),
)
