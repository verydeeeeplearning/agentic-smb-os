"""Prepare and check the core setup steps in an Odoo environment."""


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
        env['base.language.install'].sudo().create({'lang_ids': [(6, 0, language.ids)], 'overwrite': False}).lang_install()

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


def setup_company_currency_krw(env):
    """Whether every company keeps its books in KRW."""
    return all(company.currency_id.name == 'KRW' for company in env['res.company'].sudo().search([]))


def setup_warehouse(env):
    """Whether every company has a warehouse."""
    warehouses = env['stock.warehouse'].sudo().with_context(active_test=False)  # a KeyError without the stock module: unread
    return all(warehouses.search_count([('company_id', '=', company.id)]) for company in env['res.company'].sudo().search([]))


def setup_korean_language(env):
    """Whether Korean terms are available and active internal people use Korean and the Seoul time zone."""
    code, timezone = 'ko_KR', 'Asia/Seoul'
    if not env['res.lang'].sudo().search([('code', '=', code), ('active', '=', True)], limit=1):
        return False
    translations = env.ref('base.menu_administration')._get_stored_translations('name') or {}
    users = env['res.users'].sudo().search([('active', '=', True), ('share', '=', False)])
    return bool(translations.get(code)) and all((user.lang, user.tz) == (code, timezone) for user in users
                                                if not user.login.startswith('svc_'))


def setup_owner_role(env):
    assignments = env['smb.role.assignment'].sudo().search([
        ('active', '=', True), ('user_id.active', '=', True), ('user_id.share', '=', False),
        ('template_id.active', '=', True), ('template_id.function_ids.code', '=', 'R1'),
    ])
    companies = assignments.filtered(lambda role: role.company_id in role.user_id.company_ids
                                      and not role.user_id.login.startswith('svc_')
                                      and role.user_id.has_group('agentic_smb.group_fn_owner')
                                      and role.user_id.has_group('agentic_smb.group_smb_manager')).company_id
    return env['res.company'].sudo().search([]) <= companies


def korean_books_state(env, company):
    if 'account.account' not in env:
        return None
    company = company.sudo().with_context(active_test=False, allowed_company_ids=[company.id])
    scoped = company.env
    direct = [('company_id', '=', company.id)]
    accounts = scoped['account.account'].search_count([('company_ids', 'in', company.ids)], limit=1)
    has_records = accounts or any(scoped[model].search_count(direct, limit=1)
                                  for model in ('account.move', 'account.move.line', 'account.journal', 'account.tax'))
    sale, purchase = company.account_sale_tax_id, company.account_purchase_tax_id
    return {'country': company.country_id.code or None, 'currency': company.currency_id.name,
            'chart': company.chart_template or None, 'has_accounts': bool(accounts), 'has_records': bool(has_records),
            'default_taxes': bool(sale.active and sale.type_tax_use == 'sale'
                                  and purchase.active and purchase.type_tax_use == 'purchase'
                                  and sale.company_id == company and purchase.company_id == company)}


def company_books_facts(env):
    return [{'company_id': company.id, 'name': company.name, 'values': korean_books_state(env, company)}
            for company in env['res.company'].sudo().search([], order='id')]


def setup_chart_of_accounts_kr(env):
    rows = [row['values'] for row in company_books_facts(env)]
    if any(row is None for row in rows):
        return None
    return bool(rows) and all(row['country'] == 'KR' and row['chart'] == 'kr' and row['has_accounts'] for row in rows)


def step_chart_of_accounts_kr(env):
    templates = env['account.chart.template'].sudo() if 'account.chart.template' in env else None
    if templates is None or 'kr' not in templates._get_chart_template_mapping():
        raise RuntimeError('the Korean chart requires the Korean accounting localization')
    todo = []
    for company in env['res.company'].sudo().search([], order='id'):
        company.lock_for_update(allow_referencing=True)
        state = korean_books_state(env, company)
        if state['country'] not in (None, 'KR') or state['currency'] != 'KRW':
            raise RuntimeError('Korean accounting requires a Korean company and KRW')
        if state['chart'] == 'kr' and state['has_accounts']:
            continue
        if state['chart'] or state['has_records']:
            raise RuntimeError('existing accounting records or a different chart prevent automatic localization')
        todo.append(company)
    for company in todo:
        templates.with_company(company).try_loading('kr', company, install_demo=False)
        state = korean_books_state(env, company)
        if state['chart'] != 'kr' or not state['has_accounts'] or not state['default_taxes']:
            raise RuntimeError('Korean chart setup did not create its accounts and default taxes')
    return 'changed' if todo else 'unchanged'


def setup_work_calendar_seoul(env):
    return not any(_default_work_timezones(env))


def _default_work_timezones(env):
    if 'resource.calendar' not in env:
        raise RuntimeError('the work schedule step needs the resource module')
    domain = [('tz', 'in', [False, 'UTC'])]
    # Odoo evaluates a calendar in the company or individual resource time zone.
    return tuple(env[model].sudo().with_context(active_test=False).search(domain)
                 for model in ('res.company', 'resource.resource'))


def step_work_calendar_seoul(env):
    pending = _default_work_timezones(env)
    for records in pending:
        if records:
            records.write({'tz': 'Asia/Seoul'})
    return 'changed' if any(pending) else 'unchanged'


SETUP = {
    'company_currency_krw': (step_company_currency_krw, setup_company_currency_krw),
    'warehouse': (step_warehouse, setup_warehouse),
    'korean_language': (step_korean_language, setup_korean_language),
    'owner_role': (step_owner_role, setup_owner_role),
    'work_calendar_seoul': (step_work_calendar_seoul, setup_work_calendar_seoul),
}
