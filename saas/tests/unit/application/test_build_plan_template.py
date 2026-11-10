"""Building a plan template database: order of steps, safety rules and cleanup, with fake ports only."""

import unittest

from saas.application.build_plan_template import BuildPlanTemplate
from saas.application.dtos import AssetWarmup, BuildTemplateRequest
from saas.application.errors import DatabaseAlreadyExistsError, TemplateNameNotAllowedError, TemplateVerificationError
from saas.domain.errors import UnknownPlanError
from saas.domain.plan import ModuleManifest, PlanCatalog, PlanTier

PREFIX = 'smb_os_tpl_'
NAME = PREFIX + 'starter'
EXPECTED = frozenset({'base', 'mail', 'sale', 'kr_sale'})


def manifest(name, depends=(), **options):
    return ModuleManifest(name=name, depends=tuple(depends), **options)


class FakeManifests:
    def read_all(self):
        items = [manifest('base'), manifest('mail', ['base']), manifest('sale', ['mail']), manifest('crm', ['mail']),
                 manifest('kr_sale', ['sale'], auto_install_on=frozenset({'sale'}), countries=frozenset({'kr'}))]
        return {item.name: item for item in items}


class FakeCatalog:
    def load(self):
        return PlanCatalog((PlanTier('starter', ('sale',)), PlanTier('growth', ('crm',))))


class Recorder:
    """Both fake ports write to one list so the test can check the global order of calls."""

    def __init__(self, existing=(), installed=EXPECTED, bundles=3):
        self.calls, self.existing, self.installed, self.bundles = [], set(existing), installed, bundles
        self.fail_at, self.fail_drop = None, False

    def step(self, *call):
        self.calls.append(call)
        if self.fail_at == call[0]:
            raise RuntimeError('boom at ' + call[0])


class FakeDatabase:
    def __init__(self, recorder):
        self.r = recorder

    def database_exists(self, name):
        return name in self.r.existing

    def create_database(self, name):
        self.r.step('create', name)
        self.r.existing.add(name)

    def drop_database(self, name):
        self.r.calls.append(('drop', name))
        if self.r.fail_drop:
            raise RuntimeError('drop failed')
        self.r.existing.discard(name)

    def set_company_country(self, name, country_code):
        self.r.step('country', name, country_code)

    def installed_modules(self, name):
        return self.r.installed


class FakeOdoo:
    def __init__(self, recorder):
        self.r = recorder

    def initialize_base(self, name):
        self.r.step('base', name)

    def install_modules(self, name, modules):
        self.r.step('install', name, tuple(modules))

    def warm_assets(self, name):
        self.r.step('warm', name)
        return AssetWarmup(bundle_count=self.r.bundles, seconds=1.5)


def build(recorder, prefix=PREFIX):
    return BuildPlanTemplate(FakeManifests(), FakeCatalog(), FakeDatabase(recorder), FakeOdoo(recorder), allowed_prefix=prefix)


class BuildPlanTemplateTest(unittest.TestCase):
    def test_steps_run_in_order_and_the_result_reports_the_verified_set(self):
        recorder = Recorder()
        result = build(recorder).execute(BuildTemplateRequest('starter', NAME))
        self.assertEqual(recorder.calls, [('create', NAME), ('base', NAME), ('country', NAME, 'KR'),
                                          ('install', NAME, ('sale',)), ('warm', NAME)])
        self.assertEqual((result.plan_name, result.database_name, result.module_count, result.warmed_bundles),
                         ('starter', NAME, 4, 3))

    def test_a_name_outside_the_allowed_prefix_is_refused_before_any_step(self):
        recorder = Recorder()
        with self.assertRaises(TemplateNameNotAllowedError):
            build(recorder).execute(BuildTemplateRequest('starter', 'smb_os_dev'))
        self.assertEqual(recorder.calls, [])

    def test_a_name_that_is_not_a_plain_identifier_is_refused(self):
        recorder = Recorder()
        with self.assertRaises(TemplateNameNotAllowedError):
            build(recorder).execute(BuildTemplateRequest('starter', PREFIX + 'x"; DROP DATABASE postgres; --'))
        self.assertEqual(recorder.calls, [])

    def test_an_existing_database_is_refused_and_never_dropped(self):
        recorder = Recorder(existing={NAME})
        with self.assertRaises(DatabaseAlreadyExistsError):
            build(recorder).execute(BuildTemplateRequest('starter', NAME))
        self.assertEqual(recorder.calls, [])

    def test_an_unknown_plan_is_refused_before_any_step(self):
        recorder = Recorder()
        with self.assertRaises(UnknownPlanError):
            build(recorder).execute(BuildTemplateRequest('enterprise', NAME))
        self.assertEqual(recorder.calls, [])

    def test_a_missing_module_fails_the_build_and_drops_the_database(self):
        recorder = Recorder(installed=EXPECTED - {'kr_sale'})
        with self.assertRaises(TemplateVerificationError) as raised:
            build(recorder).execute(BuildTemplateRequest('starter', NAME))
        self.assertIn('kr_sale', str(raised.exception))
        self.assertEqual(recorder.calls[-1], ('drop', NAME))

    def test_an_unexpected_extra_module_fails_the_build_and_drops_the_database(self):
        recorder = Recorder(installed=EXPECTED | {'crm'})
        with self.assertRaises(TemplateVerificationError) as raised:
            build(recorder).execute(BuildTemplateRequest('starter', NAME))
        self.assertIn('crm', str(raised.exception))
        self.assertEqual(recorder.calls[-1], ('drop', NAME))

    def test_a_failing_install_drops_the_database_and_keeps_the_original_error(self):
        recorder = Recorder()
        recorder.fail_at = 'install'
        with self.assertRaisesRegex(RuntimeError, 'boom at install'):
            build(recorder).execute(BuildTemplateRequest('starter', NAME))
        self.assertEqual(recorder.calls[-1], ('drop', NAME))

    def test_a_failing_asset_warm_up_drops_the_database(self):
        recorder = Recorder()
        recorder.fail_at = 'warm'
        with self.assertRaises(RuntimeError):
            build(recorder).execute(BuildTemplateRequest('starter', NAME))
        self.assertEqual(recorder.calls[-1], ('drop', NAME))

    def test_a_warm_up_that_produced_no_bundle_is_not_a_warm_template(self):
        recorder = Recorder(bundles=0)
        with self.assertRaises(TemplateVerificationError):
            build(recorder).execute(BuildTemplateRequest('starter', NAME))
        self.assertEqual(recorder.calls[-1], ('drop', NAME))

    def test_a_failed_cleanup_does_not_hide_the_original_error(self):
        recorder = Recorder()
        recorder.fail_at, recorder.fail_drop = 'install', True
        with self.assertRaisesRegex(RuntimeError, 'boom at install'):
            build(recorder).execute(BuildTemplateRequest('starter', NAME))


if __name__ == '__main__':
    unittest.main()
