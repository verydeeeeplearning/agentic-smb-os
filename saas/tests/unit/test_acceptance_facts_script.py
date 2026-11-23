"""The read-only script that counts the connections of each store, run against a fake `env` that evaluates the Odoo domains it builds.

The unit tests of the admin adapter only look for pieces of the script text. This test runs the script, so a condition that is
removed or turned into another one (a store that is not asked for, 'or' in place of 'and', one provider only) changes a count."""

import json
import re
import sys
import types
import unittest
from contextlib import contextmanager
from unittest import mock

from saas.infrastructure.odoo_shell_admin import SCRIPTS


def _like(pattern):
    return re.compile(''.join('.*' if ch == '%' else '.' if ch == '_' else re.escape(ch) for ch in pattern), re.S)


def _matches(domain, row):
    """An Odoo domain in prefix notation, only what the script uses: & | ! and the operators = and =like."""
    tokens = list(domain)

    def parse():
        token = tokens.pop(0)
        if token in ('&', '|'):
            left, right = parse(), parse()
            return (lambda r: left(r) and right(r)) if token == '&' else (lambda r: left(r) or right(r))
        if token == '!':
            inner = parse()
            return lambda r: not inner(r)
        field, operator, value = token
        if operator == '=':
            return lambda r: r.get(field) == value
        if operator == '=like':
            return lambda r: bool(_like(value).fullmatch(str(r.get(field, ''))))
        raise AssertionError(f'the fake does not know the operator {operator}')

    checks = []
    while tokens:
        checks.append(parse())
    return all(check(row) for check in checks)


class _Members:
    def __init__(self, users):
        self.users = users

    def filtered(self, how):
        return _Members([user for user in self.users if (user.active if isinstance(how, str) else how(user))])

    def mapped(self, field):
        return [getattr(user, field) for user in self.users]

    def __len__(self):
        return len(self.users)


class _Records:
    def __init__(self, env, model, items=()):
        self.env, self.model, self.items = env, model, list(items)

    def __bool__(self):
        return bool(self.items)

    def __iter__(self):
        return iter(self.items)

    def sudo(self):
        return self

    def with_context(self, **_context):
        return self

    def search(self, domain, **options):
        if self.model == 'smb.store':
            return _Records(self.env, self.model, self.env.stores)
        found = [types.SimpleNamespace(**row) for row in self.env.records.get(self.model, []) if _matches(domain, row)]
        return _Records(self.env, self.model, found[:options['limit']] if options.get('limit') else found)

    @property
    def id(self):
        if len(self.items) > 1:
            raise ValueError('Expected singleton')  # as Odoo refuses the id of many records
        return self.items[0].id if self.items else False  # a record set without a record has no id

    def search_count(self, domain):
        return sum(1 for row in self.env.rows.get(self.model, []) if _matches(domain, row))

    def _registration_counts(self, store):
        return self.env.registered[store.id]  # a KeyError for a store the fake knows nothing of, like a module that is not installed

    def _pos_projection_warehouse(self, company):
        assert self.model == 'smb.provider.connection'
        self.env.projected_companies.append(company.id)
        return self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)


class _Env:
    def __init__(self, stores, rows, registered=None, records=None, missing=(), translations=None):
        self.stores, self.rows, self.statements, self.registered = stores, rows, [], registered or {}
        self.records, self.missing = records or {}, tuple(missing)  # `missing`: models of a module that is not installed
        self.projected_companies = []
        self.translations = translations or {}
        self.cr = types.SimpleNamespace(execute=self.statements.append, savepoint=self._savepoint)

    @staticmethod
    @contextmanager
    def _savepoint():
        yield

    def __getitem__(self, model):
        if model in self.missing:
            raise KeyError(model)
        return _Records(self, model)

    def __contains__(self, model):
        return model not in self.missing and (model in self.records or model in self.rows)

    def ref(self, xmlid):
        assert xmlid == 'base.menu_administration'
        return types.SimpleNamespace(_get_stored_translations=lambda _field: self.translations)


def _store(store_id, members, company=1):
    users = [types.SimpleNamespace(login=login, active=True, has_group=lambda _group: True) for login in members]
    return types.SimpleNamespace(id=store_id, public_id=f'store-{store_id}', name=f'Store {store_id}', member_ids=_Members(users),
                                 company_id=types.SimpleNamespace(id=company))


def _connection(store_id, provider, mode, credential_ref):
    return {'store_id': store_id, 'provider': provider, 'mode': mode, 'credential_ref': credential_ref}


ROWS = {'smb.provider.connection': [
    _connection(1, 'toss_place', 'live_readonly', 'control:connector/toss_place/r_1'),
    _connection(1, 'toss_place', 'live_readonly', 'control:connector/toss_place/r_2'),
    _connection(1, 'toss_place', 'live_readonly', 'mock:kept-in-the-customer-database'),   # keys the control plane does not keep
    _connection(1, 'toss_place', 'mock_contract', 'control:connector/toss_place/r_3'),      # does not read the real store
    _connection(1, 'sample_pos', 'live_readonly', 'control:connector/sample_pos/r_1'),
    _connection(2, 'toss_place', 'live_readonly', 'control:connector/toss_place/r_4'),      # another store
    _connection(2, 'toss_place', 'live_readonly', 'control:connector/toss_place/r_5'),
]}


def run_script(providers, registered=None, records=None, missing=(), steps=(), translations=None):
    registered = {1: {'environments': 1, 'monitors': 1}, 2: {'environments': 0, 'monitors': 0}} if registered is None else registered
    env = _Env([_store(1, ['owner', 'svc']), _store(2, ['owner'], company=2)], ROWS, registered, records, missing, translations)
    tool_pack = types.ModuleType('odoo.addons.agentic_smb.models.tool_pack')
    tool_pack.enabled_packs = lambda _env: types.SimpleNamespace(packs=[])
    fakes = {'odoo': types.ModuleType('odoo'), 'odoo.addons': types.ModuleType('odoo.addons'),
             'odoo.addons.agentic_smb': types.ModuleType('odoo.addons.agentic_smb'),
             'odoo.addons.agentic_smb.models': types.ModuleType('odoo.addons.agentic_smb.models'),
             'odoo.addons.agentic_smb.models.tool_pack': tool_pack}
    printed = []
    namespace = {'env': env, 'DATA': {'steps': steps, 'workflows': [], 'providers': providers}, 'emit': printed.append}
    source = (SCRIPTS / 'acceptance_facts.py').read_text(encoding='utf-8')
    with mock.patch.dict(sys.modules, fakes):
        exec(compile(source, 'acceptance_facts.py', 'exec'), namespace)
    (result,) = printed
    return env, json.loads(json.dumps(result))


class AcceptanceFactsScriptTest(unittest.TestCase):
    def test_korean_setup_requires_an_active_language_menu_translation_and_localized_people(self):
        owner = {'active': True, 'share': False, 'login': 'owner', 'lang': 'ko_KR', 'tz': 'Asia/Seoul'}
        service = dict(owner, login='svc_worker', lang='en_US', tz='UTC')
        inactive = dict(service, active=False, login='former_employee')
        portal = dict(service, share=True, login='customer')
        for active, translated, language, zone, expected in (
            (True, True, 'ko_KR', 'Asia/Seoul', True), (False, True, 'ko_KR', 'Asia/Seoul', False),
            (True, False, 'ko_KR', 'Asia/Seoul', False), (True, True, 'en_US', 'Asia/Seoul', False),
            (True, True, 'ko_KR', 'UTC', False),
        ):
            with self.subTest(active=active, translated=translated, language=language, zone=zone):
                records = {'res.lang': [{'code': 'ko_KR', 'active': active}],
                           'res.users': [dict(owner, lang=language, tz=zone), service, inactive, portal]}
                env, result = run_script([], records=records, steps=('korean_language',),
                                         translations={'ko_KR': '설정'} if translated else {'en_US': 'Settings'})
                self.assertEqual(result['setup'], {'korean_language': expected})
                self.assertEqual(env.statements, ['SET TRANSACTION READ ONLY'])

    def test_the_script_counts_for_each_store_and_provider_only_connections_that_read_the_real_store_with_keys_the_control_plane_keeps(self):
        env, result = run_script(['sample_pos', 'toss_place'])
        self.assertEqual(env.statements, ['SET TRANSACTION READ ONLY'])
        self.assertEqual(result['unread'], {})
        by_store = {store['store_ref']: store for store in result['stores']}
        self.assertEqual(by_store['store-1']['live_connections'], {'sample_pos': 1, 'toss_place': 2})
        self.assertEqual(by_store['store-2']['live_connections'], {'sample_pos': 0, 'toss_place': 2})

    def test_only_the_providers_the_control_plane_asked_about_are_counted(self):
        _env, result = run_script(['toss_place'])
        self.assertEqual([store['live_connections'] for store in result['stores']], [{'toss_place': 2}, {'toss_place': 2}])
        _env, result = run_script([])
        self.assertEqual([store['live_connections'] for store in result['stores']], [{}, {}])

    def test_the_count_of_connections_of_any_mode_with_kept_keys_is_not_changed_by_the_live_count(self):
        _env, result = run_script(['toss_place'])
        self.assertEqual([store['connections'] for store in result['stores']], [4, 2])


    def test_the_script_reports_for_each_store_what_the_replenishment_module_counts_and_nothing_where_it_cannot_be_read(self):
        env, result = run_script([], registered={1: {'environments': 2, 'monitors': 1}})
        by_store = {store['store_ref']: store for store in result['stores']}
        self.assertEqual((by_store['store-1']['replenishment_environments'], by_store['store-1']['replenishment_monitors']), (2, 1))
        self.assertEqual((by_store['store-2']['replenishment_environments'], by_store['store-2']['replenishment_monitors']), (None, None))
        self.assertEqual(result['unread']['store store-2: replenishment registration'], 'KeyError')
        self.assertNotIn('store store-1: replenishment registration', result['unread'])
        self.assertEqual(env.statements[0], 'SET TRANSACTION READ ONLY')


def _company(company_id):
    return types.SimpleNamespace(id=company_id) if company_id else None


def _product(product_id, storable=True, company=None):
    return types.SimpleNamespace(id=product_id, is_storable=storable, company_id=_company(company))


def _environment(store_id, warehouse, product, company=1, mode='customer_erp'):
    return {'store_id': store_id, 'mode': mode, 'company_id': _company(company), 'warehouse_id': types.SimpleNamespace(id=warehouse), 'product_id': product}


def _mapping(store_id, product, status='confirmed'):
    return {'store_id': store_id, 'source_kind': 'pos_item_code', 'status': status, 'product_id': product}


def _link(by_store):
    return {store['store_ref']: (store['pos_warehouse_mismatches'], store['pos_product_faults']) for store in by_store}


# Company 1 owns the warehouses 1 and 2 (the POS projects into the first); company 2 owns the warehouse 3.
WAREHOUSES = [{'id': 1, 'company_id': 1}, {'id': 2, 'company_id': 1}, {'id': 3, 'company_id': 2}]
BEANS, MILK, SERVICE, SHARED = _product(10), _product(11), _product(12, storable=False), _product(13, company=1)
FOREIGN = _product(14, company=2)


class PosLinkFactsTest(unittest.TestCase):
    """For each store, how many customer environments leave the warehouse the POS projects into, and how many of the products that the
    POS maps (and an environment keeps) cannot hold stock in the company of the environment. Both are read, never changed."""

    def run_link(self, records, **options):
        env, result = run_script([], records=records, **options)
        self.assertEqual(env.statements, ['SET TRANSACTION READ ONLY'])
        return result, {store['store_ref']: store for store in result['stores']}

    def test_acceptance_uses_the_connection_models_projection_warehouse(self):
        records = {'stock.warehouse': WAREHOUSES}
        env, _result = run_script([], records=records)
        self.assertEqual(env.projected_companies, [1, 2])

    def test_a_store_whose_environments_use_the_first_warehouse_of_the_company_and_map_products_that_hold_stock_has_no_fault(self):
        records = {'stock.warehouse': WAREHOUSES, 'smb.replenishment.environment': [_environment(1, 1, BEANS), _environment(1, 1, MILK, company=1)],
                   'smb.rule.alias': [_mapping(1, BEANS), _mapping(1, MILK)]}
        result, by_store = self.run_link(records)
        self.assertEqual(_link(result['stores']), {'store-1': (0, 0), 'store-2': (0, 0)})
        self.assertEqual(result['unread'], {})
        self.assertEqual(set(by_store['store-1']) & {'pos_warehouse_mismatches', 'pos_product_faults'}, {'pos_warehouse_mismatches', 'pos_product_faults'})

    def test_an_environment_in_another_warehouse_of_the_company_is_a_mismatch_and_only_this_store_and_this_mode_count(self):
        records = {'stock.warehouse': WAREHOUSES,
                   'smb.replenishment.environment': [_environment(1, 2, BEANS), _environment(1, 1, MILK), _environment(1, 2, SERVICE, mode='virtual_erp'),
                                                     _environment(2, 3, MILK, company=2), _environment(2, 1, BEANS, company=2)]}
        result, _by_store = self.run_link(records)
        self.assertEqual(_link(result['stores']), {'store-1': (1, 0), 'store-2': (1, 0)})  # store 2: the first warehouse of company 2 is 3

    def test_the_warehouse_the_orders_leave_is_the_first_one_of_the_company_of_the_store(self):
        records = {'stock.warehouse': WAREHOUSES, 'smb.replenishment.environment': [_environment(1, 3, BEANS), _environment(2, 3, MILK, company=2)]}
        self.assertEqual(_link(self.run_link(records)[0]['stores']), {'store-1': (1, 0), 'store-2': (0, 0)})  # warehouse 3 belongs to company 2 only

    def test_a_company_without_a_warehouse_makes_every_environment_a_mismatch(self):
        records = {'stock.warehouse': [{'id': 3, 'company_id': 2}], 'smb.replenishment.environment': [_environment(1, 1, BEANS)]}
        self.assertEqual(_link(self.run_link(records)[0]['stores'])['store-1'], (1, 0))

    def test_only_a_mapped_product_that_cannot_hold_stock_or_belongs_to_another_company_is_a_fault(self):
        records = {'stock.warehouse': WAREHOUSES,
                   'smb.replenishment.environment': [_environment(1, 1, SERVICE), _environment(1, 1, FOREIGN), _environment(1, 1, SHARED),
                                                     _environment(1, 1, BEANS)],
                   'smb.rule.alias': [_mapping(1, SERVICE), _mapping(1, FOREIGN), _mapping(1, SHARED), _mapping(1, BEANS)]}
        self.assertEqual(_link(self.run_link(records)[0]['stores'])['store-1'], (0, 2))  # the service and the product of company 2

    def test_a_product_nobody_maps_a_retired_mapping_and_a_mapping_of_another_store_are_not_faults(self):
        records = {'stock.warehouse': WAREHOUSES, 'smb.replenishment.environment': [_environment(1, 1, SERVICE), _environment(1, 1, FOREIGN)],
                   'smb.rule.alias': [_mapping(1, SERVICE, status='retired'), _mapping(2, FOREIGN)]}
        self.assertEqual(_link(self.run_link(records)[0]['stores'])['store-1'], (0, 0))

    def test_a_database_without_the_modules_reports_nothing_and_names_what_could_not_be_read(self):
        for missing in (('smb.rule.alias',), ('smb.replenishment.environment',), ('stock.warehouse',)):
            with self.subTest(missing=missing):
                result, by_store = self.run_link({}, missing=missing)
                self.assertEqual(_link(result['stores']), {'store-1': (None, None), 'store-2': (None, None)})
                self.assertEqual(result['unread']['store store-1: pos link'], 'KeyError')
                self.assertEqual(by_store['store-1']['connections'], 4)  # the other facts of the store are still read


if __name__ == '__main__':
    unittest.main()
