"""Provision three isolated virtual SKUs for typed inventory conditions; never create an Agent or call a model."""

import argparse
import json
import os
from pathlib import Path
import re
import sys

from prepare_studio import consume as consume_demo, native_fixture, write_json

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/studio-control'
EXPECTED_COMPILER_VERSION = 'native-inventory-2'
sys.path.insert(0, str(ROOT))

CASES = {
    'replenishment': {'name': '분기·반복 보충 검증 원두', 'initial_onhand': 2, 'unit_price_minor': '1000'},
    'sufficient': {'name': '분기·반복 충분 재고 검증 원두', 'initial_onhand': 12, 'unit_price_minor': '1000'},
    'over_budget': {'name': '분기·반복 예산 초과 검증 원두', 'initial_onhand': 2, 'unit_price_minor': '3000'},
}


def provision(root, base, seed):
    from odoo import Command

    env, original = native_fixture(root, base)
    assert original.company_id.id == 5 and original.store_id.id == 7 and original.studio_worker_id.id == 12
    cases = {}
    for kind, values in CASES.items():
        code = 'SMB-STUDIO-CONTROL-' + seed.upper() + '-' + kind.upper().replace('_', '-')
        products = env['product.product'].search([('company_id', '=', original.company_id.id), ('default_code', '=', code)])
        if len(products) > 1:
            raise RuntimeError('Ambiguous control-flow fixture SKU: ' + kind)
        created = not products
        product = products or env['product.product'].create({
            'name': values['name'], 'default_code': code, 'type': 'consu', 'is_storable': True,
            'tracking': False, 'company_id': original.company_id.id, 'uom_id': original.product_id.uom_id.id,
            'categ_id': original.product_id.categ_id.id, 'standard_price': int(values['unit_price_minor']),
            'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
        if (product.company_id != original.company_id or not product.is_storable or product.tracking
                or product.uom_id != original.product_id.uom_id or product.categ_id != original.product_id.categ_id):
            raise RuntimeError('Control-flow SKU binding changed: ' + kind)
        if created:
            quant = env['stock.quant'].with_context(inventory_mode=True).create({
                'product_id': product.id, 'location_id': original.warehouse_id.lot_stock_id.id,
                'inventory_quantity': values['initial_onhand']})
            if isinstance(quant.action_apply_inventory(), dict):
                raise RuntimeError('Unresolved initial inventory review: ' + kind)
        environments = env['smb.replenishment.environment'].search([
            ('store_id', '=', original.store_id.id), ('product_id', '=', product.id)])
        if len(environments) > 1:
            raise RuntimeError('Ambiguous control-flow fixture environment: ' + kind)
        environment = environments or env['smb.replenishment.environment']._make(original.store_id, {
            'name': values['name'] + ' · 목표 12개', 'warehouse_id': original.warehouse_id.id,
            'product_id': product.id, 'supplier_id': original.supplier_id.id, 'owner_id': original.owner_id.id,
            'studio_worker_id': original.studio_worker_id.id, 'unit_price_minor': values['unit_price_minor'], 'mode': 'virtual_erp'})
        environment._validate()
        if (environment.store_id != original.store_id or environment.company_id != original.company_id
                or environment.owner_id != original.owner_id or environment.studio_worker_id != original.studio_worker_id
                or environment.warehouse_id != original.warehouse_id or environment.supplier_id != original.supplier_id
                or environment.unit_price_minor != values['unit_price_minor']
                or environment.supplier_id.email or environment.supplier_id.phone):
            raise RuntimeError('Control-flow environment binding changed: ' + kind)
        product.invalidate_recordset(['qty_available', 'free_qty', 'incoming_qty'])
        stock = product.with_context(warehouse_id=original.warehouse_id.id)
        if created and (stock.qty_available != values['initial_onhand']
                or stock.free_qty != values['initial_onhand'] or stock.incoming_qty):
            raise RuntimeError('Initial control-flow stock was not applied: ' + kind)
        # Existing stock and native history are deliberately never reset on replay.
        cases[kind] = dict(values, case_kind=kind, product_id=product.id, product_code=code,
            environment_id=environment.id, environment_ref=environment.public_id,
            environment_name=environment.name, target_qty='12', budget_minor='20000')
    normal = cases['replenishment']
    return dict(base, fixture_version='inventory-control-v1', seed=seed,
        schema_version=4, compiler_version='native-inventory-2', condition_registry_version='inventory-conditions@1',
        directory='.local/smb-os/studio-control', cases=cases,
        product_id=normal['product_id'], product_code=normal['product_code'],
        environment_id=normal['environment_id'], environment_ref=normal['environment_ref'],
        target_qty='12', budget_minor='20000', unit_price_minor='1000', initial_onhand=2,
        default_wait={'interval_seconds': 30, 'max_rechecks': 3})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', default='20261107-v1')
    parser.add_argument('--consume', action='store_true', help='Consume the published normal case from verified12 to2 exactly once.')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', args.seed):
        raise SystemExit('Invalid fixture seed')
    from odoo import SUPERUSER_ID, api
    from odoo.http.retrying import retrying
    from odoo.modules.registry import Registry
    from odoo.tools import config

    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    base = json.loads((ROOT / '.local/smb-os/studio/fixture.json').read_text(encoding='utf-8'))
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    fixture_path = DIRECTORY / 'fixture.json'
    existing = json.loads(fixture_path.read_text(encoding='utf-8')) if fixture_path.exists() else None
    if existing and existing.get('seed') != args.seed:
        raise SystemExit('An existing control-flow fixture uses a different seed; do not replace its evidence')
    consume_path = DIRECTORY / 'consume.json'
    if args.consume and (not existing or consume_path.exists()):
        raise SystemExit('Prepare the fixture first; an existing consumption receipt must never be replayed')
    lock_path = (DIRECTORY / 'setup.lock').resolve()
    assert lock_path.is_relative_to(DIRECTORY.resolve())
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise SystemExit('Another control-flow fixture setup owns setup.lock') from None
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as lock:
            json.dump({'pid': os.getpid(), 'seed': args.seed}, lock)
        with Registry('smb_os_dev').cursor() as cr:
            cr.execute('SHOW data_directory')
            if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
                raise SystemExit('Not the isolated local cluster')
            root = api.Environment(cr, SUPERUSER_ID, {})
            def operation():
                result = provision(root, base, args.seed)
                if existing:
                    for kind in CASES:
                        for key in ('product_id', 'product_code', 'environment_id', 'environment_ref', 'unit_price_minor'):
                            if result['cases'][kind][key] != existing['cases'][kind][key]:
                                raise RuntimeError('Persisted control-flow fixture reference changed')
                if args.consume:
                    env, environment = native_fixture(root, result)
                    trials = env['smb.replenishment.task'].search([
                        ('environment_id', '=', environment.id), ('studio_trial', '=', True),
                        ('studio_case_kind', '=', 'replenishment'), ('status', '=', 'succeeded')], order='id desc', limit=1)
                    if not trials:
                        raise RuntimeError('Complete the normal control-flow evaluation before consumption')
                    report = trials.studio_version_id.compilation_id
                    if report.compiler_version != EXPECTED_COMPILER_VERSION:
                        raise RuntimeError('Only the typed control-flow evaluation can be consumed')
                    coverage = report._accepted_control_cases()
                    if set(coverage) != set(CASES) or coverage['replenishment'] != trials:
                        raise RuntimeError('All three exact candidate evaluation cases must be accepted')
                    published = report.revision_id.definition_id.published_version_id
                    if not published or published.compilation_id != report:
                        raise RuntimeError('Publish the exact tested control-flow asset before consumption')
                    return consume_demo(root, result)
                return result
            result = retrying(operation, root)
            # retrying owns commit/cleanup. Do not add another commit here.
        if args.consume:
            write_json(consume_path, result)
            print(json.dumps(result, ensure_ascii=False))
            return
        if not existing:
            write_json(fixture_path, result)
        print(json.dumps({'prepared': True, 'already_provisioned': bool(existing), 'seed': args.seed,
            'cases': {kind: {key: case[key] for key in ('product_id', 'environment_ref', 'initial_onhand', 'unit_price_minor')}
                      for kind, case in result['cases'].items()}}, ensure_ascii=False))
    finally:
        assert lock_path.is_relative_to(DIRECTORY.resolve())
        lock_path.unlink()


if __name__ == '__main__':
    main()
