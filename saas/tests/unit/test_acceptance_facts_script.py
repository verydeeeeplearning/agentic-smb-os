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

    def search(self, domain, **_options):
        return _Records(self.env, self.model, self.env.stores if self.model == 'smb.store' else [])

    def search_count(self, domain):
        return sum(1 for row in self.env.rows.get(self.model, []) if _matches(domain, row))


class _Env:
    def __init__(self, stores, rows):
        self.stores, self.rows, self.statements = stores, rows, []
        self.cr = types.SimpleNamespace(execute=self.statements.append, savepoint=self._savepoint)

    @staticmethod
    @contextmanager
    def _savepoint():
        yield

    def __getitem__(self, model):
        return _Records(self, model)


def _store(store_id, members):
    users = [types.SimpleNamespace(login=login, active=True, has_group=lambda _group: True) for login in members]
    return types.SimpleNamespace(id=store_id, public_id=f'store-{store_id}', name=f'Store {store_id}', member_ids=_Members(users))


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


def run_script(providers):
    env = _Env([_store(1, ['owner', 'svc']), _store(2, ['owner'])], ROWS)
    tool_pack = types.ModuleType('odoo.addons.agentic_smb.models.tool_pack')
    tool_pack.enabled_packs = lambda _env: types.SimpleNamespace(packs=[])
    fakes = {'odoo': types.ModuleType('odoo'), 'odoo.addons': types.ModuleType('odoo.addons'),
             'odoo.addons.agentic_smb': types.ModuleType('odoo.addons.agentic_smb'),
             'odoo.addons.agentic_smb.models': types.ModuleType('odoo.addons.agentic_smb.models'),
             'odoo.addons.agentic_smb.models.tool_pack': tool_pack}
    printed = []
    namespace = {'env': env, 'DATA': {'steps': [], 'workflows': [], 'providers': providers}, 'emit': printed.append}
    source = (SCRIPTS / 'acceptance_facts.py').read_text(encoding='utf-8')
    with mock.patch.dict(sys.modules, fakes):
        exec(compile(source, 'acceptance_facts.py', 'exec'), namespace)
    (result,) = printed
    return env, json.loads(json.dumps(result))


class AcceptanceFactsScriptTest(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
