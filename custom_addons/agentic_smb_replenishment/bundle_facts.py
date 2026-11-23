"""Report readiness counts from the customer's replenishment configuration."""

def registration(env, store):
    counts = env['smb.replenishment.environment'].sudo()._registration_counts(store)
    return {'replenishment_environments': counts['environments'], 'replenishment_monitors': counts['monitors']}


def pos_link(env, store):
    if 'smb.pos.sales.sync' not in env:
        return {'pos_warehouse_mismatches': None, 'pos_product_faults': None}
    environments = env['smb.replenishment.environment'].sudo().search([('store_id', '=', store.id), ('mode', '=', 'customer_erp')])
    mapped = {mapping.product_id.id for mapping in env['smb.rule.alias'].sudo().search([
        ('store_id', '=', store.id), ('source_kind', '=', 'pos_item_code'), ('status', '=', 'confirmed')]) if mapping.product_id}
    projected = env['smb.provider.connection']._pos_projection_warehouse(store.company_id)

    def cannot_hold(environment):
        product = environment.product_id
        return not product.is_storable or (bool(product.company_id) and product.company_id.id != environment.company_id.id)

    return {'pos_warehouse_mismatches': sum(environment.warehouse_id.id != projected.id for environment in environments),
            'pos_product_faults': sum(environment.product_id.id in mapped and cannot_hold(environment) for environment in environments)}


FACTS = (
    (('replenishment_environments', 'replenishment_monitors'), registration),
    (('pos_warehouse_mismatches', 'pos_product_faults'), pos_link),
)
