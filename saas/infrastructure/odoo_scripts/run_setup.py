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


def step_korean_language(env):
    """Load Korean terms once and give people and future contacts Korean and Seoul defaults."""
    code, timezone = 'ko_KR', 'Asia/Seoul'
    language = env['res.lang'].sudo().with_context(active_test=False).search([('code', '=', code)], limit=1)
    if not language:
        raise RuntimeError('this database has no Korean language definition')
    changed = not language.active
    if changed:
        env['base.language.install'].sudo().create({'lang_ids': [Command.set(language.ids)], 'overwrite': False}).lang_install()

    users = env['res.users'].sudo().search([('active', '=', True), ('share', '=', False)])
    users_to_update = users.filtered(lambda user: not user.login.startswith('svc_') and (user.lang, user.tz) != (code, timezone))
    if users_to_update:
        users_to_update.write({'lang': code, 'tz': timezone})
        changed = True

    partners = env['res.company'].sudo().search([]).mapped('partner_id').filtered(lambda partner: partner.lang != code)
    if partners:
        partners.write({'lang': code})
        changed = True

    defaults = env['ir.default'].sudo()
    for field, value in (('lang', code), ('tz', timezone)):
        if defaults._get('res.partner', field) != value:
            defaults.set('res.partner', field, value)
            changed = True
    return 'changed' if changed else 'unchanged'


def step_owner_role(env):
    return env['smb.role.assignment'].sudo()._ensure_owner()


STEPS = {'company_currency_krw': step_company_currency_krw, 'warehouse': step_warehouse,
         'korean_language': step_korean_language, 'owner_role': step_owner_role}
if 'chart_of_accounts_kr' in DATA['steps']:
    from odoo.addons.agentic_smb.bundle_setup import step_chart_of_accounts_kr
    STEPS.update({'chart_of_accounts_kr': step_chart_of_accounts_kr})
if 'work_calendar_seoul' in DATA['steps']:
    from odoo.addons.agentic_smb.bundle_setup import step_work_calendar_seoul
    STEPS.update({'work_calendar_seoul': step_work_calendar_seoul})
unknown = [name for name in DATA['steps'] if name not in STEPS]
if unknown:
    raise RuntimeError('unknown setup steps: %s' % unknown)
result = {name: STEPS[name](env) for name in DATA['steps']}
env.cr.commit()
emit({'steps': result})
