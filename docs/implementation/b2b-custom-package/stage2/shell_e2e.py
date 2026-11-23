# Runs inside `odoo-bin shell` of the customer database (e2e_delivered_workflow.py puts PAYLOAD and the shell prelude in front).
# It does what the people of the customer do on the screens, in the name of the store manager:
#   setup     the first manager signs up, creates the store with the two service accounts as members, connects the mock store
#             and puts three products with ten units in stock. With "connect": false no connection is made: the operator
#             registers it through the control plane (stage 4)
#   definitions   the Agent definitions of one store, as the builder screen lists them
#   second_store  the manager creates another store (a delivered workflow is installed for it at that moment)
#   map       the manager says which Odoo product each provider product code means
#   trial     the manager asks for one trial run of the delivered workflow for one business day
#   publish   the manager publishes the delivered workflow; refused until a real-model run of that candidate was verified
#   enable    the manager switches the schedule on
#   screen    what the manager sees: the run records, the schedules and the menus
from uuid import uuid4

from odoo.addons.agentic_smb.api.records import ControlError

ACTION = DATA['action']
OWNER = 'e2e_store_manager'
SERVICES = ('svc_control_worker', 'svc_operations_worker')
BUSINESS_MENUS = tuple('agentic_smb.' + name for name in (
    'agentic_smb_menu_root', 'smb_store_menu', 'smb_pack_effect_menu', 'smb_pack_run_menu', 'smb_pack_schedule_menu',
    'smb_agent_builder_menu', 'smb_agent_definitions_menu', 'smb_knowledge_menu', 'smb_connections_menu',
    'smb_provider_connection_menu', 'smb_operations_incident_menu'))


def member(login):
    return env['res.users'].search([('login', '=', login)])


def as_owner(model):
    owner = member(OWNER)
    return env[model].with_user(owner).with_context(allowed_company_ids=owner.company_ids.ids)


def definition_rows(store):
    rows = []
    for draft in env['smb.agent.definition'].sudo().search([('store_id', '=', store.id)], order='id'):
        report = draft.latest_compilation_id
        rows.append({'definition_ref': draft.public_id, 'name': draft.name, 'workflow_ref': draft.workflow_ref or None,
                     'workflow_version': draft.workflow_version, 'workflow_state': draft.workflow_state or None, 'compiled': bool(report.valid),
                     'candidates': report.version_ids.filtered(lambda version: version.publication_kind == 'evaluation_candidate').mapped('public_id'),
                     'published_version_ref': draft.published_version_id.public_id or None})
    return rows


def schedule_rows(store):
    return [{'schedule_ref': schedule.public_id, 'name': schedule.name, 'enabled': schedule.enabled, 'kind': schedule.kind,
             'minutes': schedule.minutes, 'prepare': schedule.prepare or None, 'subject': schedule.subject, 'rule_text': schedule.rule_text,
             'subject_text': schedule.subject_text,
             'version_ref': schedule.version_id.public_id, 'enabled_at': fields.Datetime.to_string(schedule.enabled_at) if schedule.enabled_at else None,
             'next_due_at': fields.Datetime.to_string(schedule.next_due_at) if schedule.next_due_at else None}
            for schedule in as_owner('smb.pack.schedule').search([('store_id', '=', store.id)], order='id')]


def store_of():
    return env['smb.store'].sudo().search([('public_id', '=', DATA['store_ref'])])


if ACTION == 'setup':
    company = env.ref('base.main_company')
    warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
    if company.currency_id.name != 'KRW' or not warehouse:
        raise RuntimeError('the package setup did not leave a KRW company with a warehouse')
    services = env['res.users'].search([('login', 'in', SERVICES)])
    if len(services) != len(SERVICES):
        raise RuntimeError('the service accounts of the package are missing: %s' % services.mapped('login'))
    owner = env['res.users'].with_context(no_reset_password=True).create({
        'name': '매장 관리자', 'login': OWNER, 'password': DATA['owner_password'], 'company_id': company.id,
        'company_ids': [Command.set([company.id])],
        'group_ids': [Command.set([env.ref('base.group_user').id, env.ref('agentic_smb.group_smb_manager').id])]})
    roles = env['smb.role.assignment']
    template = roles._owner_template(company)
    roles._grant(owner, template, env['smb.store'], 'delivered-workflow-fixture-owner')
    for seeded in roles._active_roles(company, env.ref('base.user_admin')).filtered(lambda role: role.template_id == template):
        seeded._revoke()
    store = as_owner('smb.store').create({'name': '성수 1호점', 'member_ids': [Command.link(user.id) for user in services]})
    connection = env['smb.provider.connection']
    if DATA.get('connect', True):
        connection = as_owner('smb.provider.connection')._new(store, '토스 POS (가상 매장)', DATA['merchant'], 'mock_contract',
                                                              'local:mock-contract', str(uuid4()))
    products = {}
    for code, title, price in DATA['catalog']:
        product = env['product.product'].create({'name': title, 'type': 'consu', 'is_storable': True, 'sale_ok': True, 'list_price': price,
                                                 'company_id': False})
        env['stock.quant']._update_available_quantity(product, warehouse.lot_stock_id, 10)
        products[code] = product.id
    result = {'store_ref': store.public_id, 'timezone': store.timezone, 'company': company.id, 'connection_ref': connection.public_id or None,
              'location': warehouse.lot_stock_id.id, 'products': products, 'definitions': definition_rows(store),
              'members': sorted(store.sudo().member_ids.mapped('login')), 'workflow_setting': env['ir.config_parameter'].sudo().get_str('agentic_smb.workflows')}
elif ACTION == 'definitions':
    result = definition_rows(store_of())
elif ACTION == 'second_store':
    services = env['res.users'].search([('login', 'in', SERVICES)])
    store = as_owner('smb.store').create({'name': '성수 2호점', 'member_ids': [Command.link(user.id) for user in services]})
    result = {'store_ref': store.public_id, 'definitions': definition_rows(store)}
elif ACTION == 'map':
    connection = as_owner('smb.provider.connection').search([('public_id', '=', DATA['connection_ref'])])
    owner = member(OWNER)
    result = [connection._map_product(code, env['product.product'].browse(product).with_user(owner), str(uuid4())).raw_term
              for code, product in sorted(DATA['products'].items())]
elif ACTION == 'trial':
    draft = as_owner('smb.agent.definition').search([('public_id', '=', DATA['definition_ref'])])
    version = draft.latest_compilation_id._candidate()
    run = as_owner('smb.pack.run')._new(version, {'connection_ref': DATA['connection_ref'], 'business_date': DATA['business_date']}, str(uuid4()))
    result = {'run_ref': run.public_id, 'version_ref': version.public_id}
elif ACTION == 'publish':
    draft = as_owner('smb.agent.definition').search([('public_id', '=', DATA['definition_ref'])])
    try:
        version = draft.latest_compilation_id._publish()
        result = {'ok': True, 'version_ref': version.public_id, 'publication_kind': version.publication_kind,
                  'evaluation_run_ref': version.pack_evaluation_run_id.public_id, 'schedules': schedule_rows(draft.store_id),
                  'definitions': definition_rows(draft.store_id)}
    except ControlError as error:
        env.cr.rollback()
        result = {'ok': False, 'code': error.code, 'schedules': schedule_rows(store_of())}
elif ACTION == 'enable':
    schedule = as_owner('smb.pack.schedule').search([('public_id', '=', DATA['schedule_ref'])])
    schedule._enable(str(uuid4()))
    result = schedule_rows(schedule.store_id)
elif ACTION == 'screen':
    store = store_of()
    runs = [{'run_ref': run.public_id, 'schedule_ref': run.schedule_id.public_id or None, 'schedule_target': run.schedule_target or None,
             'schedule_attempt': run.schedule_attempt, 'workflow_name': run.workflow_name, 'display_name': run.display_name,
             'pack_title': run.pack_title, 'status_text': run.status_text, 'kind_text': run.kind_text,
             'subject_line': run.subject_line, 'headline': run.headline, 'cost_text': run.cost_text, 'facts_text': run.facts_text,
             'draft_text': run.draft_text, 'evaluation_text': run.evaluation_text}
            for run in as_owner('smb.pack.run').search([('store_id', '=', store.id)], order='id')]
    visible = env['ir.ui.menu'].with_user(member(OWNER))._visible_menu_ids()
    result = {'runs': runs, 'schedules': schedule_rows(store),
              'business_menus_visible': sorted(name for name in BUSINESS_MENUS if env.ref(name).id in visible),
              'lab_menus_visible': sorted(f'{data.module}.{data.name}' for data in env['ir.model.data'].sudo().search([
                  ('module', '=', 'agentic_smb_lab'), ('model', '=', 'ir.ui.menu'), ('res_id', 'in', list(visible))])),
              'business_menu_count': len(BUSINESS_MENUS)}
else:
    raise RuntimeError('unknown action')
env.cr.commit()
emit({'action': ACTION, 'result': result})
