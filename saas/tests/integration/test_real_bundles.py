"""Compare addon declarations with the package catalog before switching the reader."""

import hashlib
import json
import sys
import unittest
from dataclasses import asdict, replace
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timedelta, timezone

from saas.application.compute_package_closure import ComputePackageClosure
from saas.application.draft_package import DraftPackage
from saas.application.dtos import DraftPackageRequest, PackageClosureRequest
from saas.application.service_assignments import ListServiceAssignments
from saas.domain.acceptance import AcceptanceFacts, StoreFacts, acceptance_items, judge
from saas.domain.bundle_declaration import declared_items, judge_declared, validate_declarations
from saas.domain.errors import InvalidBundleError
from saas.domain.tenant import Tenant
from saas.domain.upgrade import modules_to_update
from saas.infrastructure.addon_bundle_declarations import AddonBundleDeclarationReader
from saas.infrastructure.bundle_catalog_json import JsonBundleCatalogReader
from saas.infrastructure.manifest_reader import OdooManifestReader
from saas.tests.fakes import World


ROOT = Path(__file__).resolve().parents[3]
ADDONS = ROOT / 'custom_addons'
FIXTURE = ROOT / 'saas/tests/fixtures/acceptance_parity.json'
LOGINS = {'control_worker': 'svc_run', 'operations_worker': 'svc_collect', 'replenishment_worker': 'svc_replenish'}
sys.path.insert(0, str(ADDONS / 'agentic_smb'))
try:
    from bundle_contract import BundleError, load_bundle_file
finally:
    sys.path.pop(0)


def catalog():
    return JsonBundleCatalogReader(ROOT / 'saas/config/bundles.json', AddonBundleDeclarationReader([ADDONS]).load).load()


def sample_packages(catalog):
    combinations = (catalog.draft('case', [bundle for bundle, included in zip(catalog.ids(), signs, strict=True) if included])
                    for signs in product((False, True), repeat=len(catalog.ids())))
    return tuple({spec.bundles: spec for spec in combinations}.values())


def scenarios(contents):
    counts = dict(connections=1, catalog_collections=1, order_collections=1, reconciled_days=1,
                  replenishment_environments=1, replenishment_monitors=1, pos_warehouse_mismatches=0, pos_product_faults=0,
                  accountant_export_runs=1)
    good = StoreFacts('a', '가상 매장 A', 1, frozenset(LOGINS.values()), counts=counts)
    bad = replace(good, store_ref='b', name='가상 매장 B', managers=0, members=frozenset(),
                  counts=dict(counts, connections=0, catalog_collections=0, order_collections=0, replenishment_monitors=0,
                              pos_warehouse_mismatches=1, pos_product_faults=1, accountant_export_runs=0))
    unread = replace(good, store_ref='c', name='가상 매장 C', counts=dict.fromkeys(counts) | {'reconciled_days': 1})
    facts = AcceptanceFacts(frozenset(contents.modules), frozenset(contents.tool_packs), dict.fromkeys(contents.setup, True), (good,))
    return [(replace(facts, stores=stores), LOGINS) for stores in ((good,), (bad,), (unread,), (unread, bad), (), None)] + [(facts, {})]


def parity_evidence(catalog, declarations=None):
    rows = []
    for package in sample_packages(catalog):
        contents = catalog.resolve(package)
        items = declared_items(catalog, declarations, package) if declarations else acceptance_items(catalog, package)
        results = [judge_declared(items, facts, roles, declarations) if declarations else judge(items, facts, roles)
                   for facts, roles in scenarios(contents)]
        rows.append({'bundles': list(package.bundles), 'contents': asdict(contents), 'checklist': [asdict(item) for item in items],
                     'verdicts': [[item.as_record() for item in result] for result in results]})
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return {'packages': len(rows), 'scenarios_per_package': len(rows[0]['verdicts']), 'sha256': hashlib.sha256(raw).hexdigest()}


class RealBundlesTest(unittest.TestCase):
    def test_a_new_addon_and_one_sales_reference_reach_the_package_and_its_service(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            addon = root / 'demo_notes'
            (addon / 'bundles').mkdir(parents=True)
            (addon / '__manifest__.py').write_text("{'name': 'Notes', 'depends': ['agentic_smb']}", encoding='utf-8')
            (addon / 'bundles/demo.notes.json').write_text(json.dumps({
                'schema_version': 1, 'bundle_id': 'demo.notes', 'title': '메모', 'version': 1, 'core_api': 1,
                'modules': ['demo_notes'], 'facts': ['note_count'], 'covers': ['note_taking'],
                'checks': [{'name': 'notes_ready', 'rule': 'at_least', 'fact': 'note_count', 'value': 1,
                            'lacking': 'no available notes at'}],
                'services': [{'workload': 'notes', 'role': 'control_worker'}],
            }), encoding='utf-8')
            sales = json.loads((ROOT / 'saas/config/bundles.json').read_text(encoding='utf-8'))
            sales['bundles'].append({'id': 'demo.notes', 'declared_by': 'demo_notes'})
            config = root / 'bundles.json'
            config.write_text(json.dumps(sales), encoding='utf-8')
            reader = JsonBundleCatalogReader(config, AddonBundleDeclarationReader([ADDONS, root]).load)
            loaded = reader.load()
            draft = DraftPackage(reader).execute(DraftPackageRequest(tenant_id='notes001', bundles=('demo.notes',))).spec
            manifests = OdooManifestReader([ROOT / 'odoo/addons', ROOT / 'addons', ADDONS, root])
            closure = ComputePackageClosure(manifests, reader).execute(PackageClosureRequest(draft, frozenset({'KR'})))
            self.assertIn('demo_notes', closure.modules)
            selected = [row for row in acceptance_items(loaded, draft) if row.check == 'notes_ready']
            facts = AcceptanceFacts(stores=(StoreFacts('test', '가상 사업장', 1, frozenset(), counts={'note_count': 2}),))
            self.assertEqual(judge_declared(selected, facts, {}, loaded.declarations)[0].verdict, 'passed')
            registry = World().registry
            now = datetime(2026, 11, 21, tzinfo=timezone.utc)
            registry.register('notes-request', 'notes-fingerprint', Tenant.request_package('notes001', 1, now))
            registry.add_package_spec(draft, now)
            registry.save(registry.get('notes001').activate(('control_worker',), now + timedelta(days=1)))
            workload, = ListServiceAssignments(registry, registry, reader).execute('notes')
            self.assertEqual((workload.tenant_id, workload.roles), ('notes001', ('control_worker',)))
            self.assertEqual(modules_to_update(loaded.get('demo.notes').modules, {'demo_notes', 'sale'}), ('demo_notes',))
            sales['bundles'][-1]['declared_by'] = 'agentic_smb_lab'
            config.write_text(json.dumps(sales), encoding='utf-8')
            with self.assertRaisesRegex(InvalidBundleError, 'unavailable for customer packages'):
                reader.load()

    def test_declarations_match_the_existing_packages_and_acceptance(self):
        sold = catalog()
        declarations = AddonBundleDeclarationReader([ADDONS]).load()
        self.assertEqual(set(declarations), {'platform.core', 'platform.flow', 'pos.toss_sales', 'inventory.replenishment',
                                             'sales.paste_intake', 'money.books', 'accountant.handoff', 'work.attendance'})
        validate_declarations(sold, declarations)
        for path in ADDONS.glob('*/bundles/*.json'):
            record = load_bundle_file(path)
            row = declarations[path.stem]
            self.assertEqual((record.modules, record.facts, record.provides_setup, record.checks),
                             (row.lists['modules'], row.lists['facts'], row.lists['provides_setup'], tuple(check.name for check in row.checks)))

        self.assertEqual(sold.declarations, declarations)
        baseline = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.assertEqual(parity_evidence(sold, declarations), baseline)

    def test_both_parsers_reject_invalid_common_contracts(self):
        sample = ADDONS / 'agentic_smb_pos_sales/bundles/pos.toss_sales.json'
        data = json.loads(sample.read_text(encoding='utf-8'))
        check = data['checks'][1]
        bad_checks = (
            ([{**check, 'rule': 'unknown'}], 'bundle_rule_unknown'),
            ([{key: value for key, value in check.items() if key != 'fact'}], 'bundle_check_keys_invalid'),
            ([{**check, 'value': -1}], 'bundle_rule_arguments_invalid'),
            ([{**check, 'lacking': ' '}], 'bundle_check_text_invalid'),
            ([check, check], 'bundle_check_duplicate'),
        )
        changes = [
            ({'bundle_id': 'wrong.bundle'}, 'bundle_identity_invalid'),
            ({'schema_version': True}, 'bundle_version_invalid'),
            ({'core_api': 0}, 'bundle_version_invalid'),
            ({'version': 1001}, 'bundle_version_invalid'),
            ({'misspelled_key': []}, 'bundle_keys_invalid'),
            *[({'checks': rows}, reason) for rows, reason in bad_checks],
        ]
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'sample/bundles' / sample.name
            path.parent.mkdir(parents=True)
            for change, reason in changes:
                with self.subTest(reason=reason):
                    path.write_text(json.dumps({**data, **change}), encoding='utf-8')
                    with self.assertRaisesRegex(BundleError, reason):
                        load_bundle_file(path)
                    with self.assertRaisesRegex(InvalidBundleError, reason):
                        AddonBundleDeclarationReader([Path(temp)]).load()
