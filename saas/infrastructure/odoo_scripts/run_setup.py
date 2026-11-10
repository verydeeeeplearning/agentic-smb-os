# One-time preparation of a new customer database, asked for by the bundles of its package.
# Every step changes nothing when the database is already as the step wants it, so the script can run again.
# A step that cannot do its work raises: nothing is committed and the caller removes the database.


def step_company_currency_krw(env):
    """Every company keeps its books in KRW. Odoo refuses the change once a company has journal items; that error stops the setup."""
    krw = env['res.currency'].sudo().with_context(active_test=False).search([('name', '=', 'KRW')], limit=1)
    if not krw:
        raise RuntimeError('this database has no KRW currency')
    others = env['res.company'].sudo().search([]).filtered(lambda company: company.currency_id != krw)
    if not others:
        return 'unchanged'
    krw.active = True
    others.write({'currency_id': krw.id})
    return 'changed'


def step_warehouse(env):
    """Every company has a warehouse, so a sales order can reserve and deliver stock."""
    if 'stock.warehouse' not in env:
        raise RuntimeError('the warehouse step needs the stock module')
    warehouses = env['stock.warehouse'].sudo().with_context(active_test=False)
    without = env['res.company'].sudo().search([]).filtered(lambda company: not warehouses.search_count([('company_id', '=', company.id)]))
    if not without:
        return 'unchanged'
    warehouses.create([{'company_id': company.id} for company in without])  # the values Odoo itself uses for a new company
    return 'changed'


STEPS = {'company_currency_krw': step_company_currency_krw, 'warehouse': step_warehouse}
unknown = [name for name in DATA['steps'] if name not in STEPS]
if unknown:
    raise RuntimeError('unknown setup steps: %s' % unknown)
result = {name: STEPS[name](env) for name in DATA['steps']}
env.cr.commit()
emit({'steps': result})
