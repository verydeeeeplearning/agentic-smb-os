"""Add a separate virtual SKU for natural-language authoring; never create its Agent."""

import argparse
import json
from pathlib import Path
import sys

from prepare_studio import native_fixture, write_json

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/studio-authoring'
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--consume', action='store_true')
    args = parser.parse_args()
    from odoo import Command, SUPERUSER_ID, api
    from odoo.http.retrying import retrying
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    base = json.loads((ROOT / '.local/smb-os/studio/fixture.json').read_text(encoding='utf-8'))
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    with Registry('smb_os_dev').cursor() as cr:
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        root = api.Environment(cr, SUPERUSER_ID, {})

        def operation():
            env, original = native_fixture(root, base)
            products = env['product.product'].search([('company_id', '=', base['company_id']),
                                                     ('default_code', '=', 'SMB-STUDIO-NL-20261107')])
            if len(products) > 1:
                raise RuntimeError('Ambiguous authoring fixture')
            if not products:
                if args.consume:
                    raise RuntimeError('Prepare the authoring fixture first')
                products = env['product.product'].create({'name': '자연어 제작 검증 원두',
                    'default_code': 'SMB-STUDIO-NL-20261107', 'type': 'consu', 'is_storable': True,
                    'tracking': False, 'company_id': original.company_id.id,
                    'uom_id': original.product_id.uom_id.id, 'categ_id': original.product_id.categ_id.id,
                    'standard_price': 1000, 'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
                quant = env['stock.quant'].with_context(inventory_mode=True).create({'product_id': products.id,
                    'location_id': original.warehouse_id.lot_stock_id.id, 'inventory_quantity': 2})
                if isinstance(quant.action_apply_inventory(), dict):
                    raise RuntimeError('Unresolved initial inventory review')
            environments = env['smb.replenishment.environment'].search([('product_id', '=', products.id),
                                                                       ('store_id', '=', original.store_id.id)])
            if len(environments) > 1:
                raise RuntimeError('Ambiguous authoring environment')
            environment = environments or env['smb.replenishment.environment']._make(original.store_id, {
                'name': '자연어 제작 검증 원두 보충', 'warehouse_id': original.warehouse_id.id,
                'product_id': products.id, 'supplier_id': original.supplier_id.id,
                'owner_id': original.owner_id.id, 'studio_worker_id': original.studio_worker_id.id,
                'unit_price_minor': '1000', 'mode': 'virtual_erp'})
            environment._validate()
            if environment.studio_worker_id != original.studio_worker_id or environment.supplier_id != original.supplier_id:
                raise RuntimeError('Authoring fixture binding changed')
            fixture = dict(base, product_id=products.id, product_code=products.default_code,
                environment_id=environment.id, environment_ref=environment.public_id,
                authoring_directory='.local/smb-os/studio-authoring', expected_read_order=[
                    'read_replenishment_inventory', 'read_replenishment_policy'])
            if not args.consume:
                return fixture
            receipt_path = DIRECTORY / 'consume.json'
            if receipt_path.exists():
                raise RuntimeError('Consumption already recorded; never replay it')
            tasks = env['smb.replenishment.task'].search([('environment_id', '=', environment.id)])
            if tasks.filtered(lambda task: task.status in ('active', 'waiting') or task.run_ids.filtered(lambda run: run.status == 'running')):
                raise RuntimeError('Authoring fixture has unfinished work')
            trial = tasks.filtered(lambda task: task.studio_trial and task.status == 'succeeded').sorted('id')[-1:]
            if not trial:
                raise RuntimeError('Complete the native evaluation first')
            report = trial.studio_version_id.compilation_id
            trial._validate_studio_evaluation(report)
            facts = trial._facts()
            if facts['inventory']['onhand'] != 12 or facts['inventory']['free'] != 12 or facts['inventory']['incoming'] != 0:
                raise RuntimeError('Only the exact verified 12-to-2 consumption is allowed')
            quant = env['stock.quant'].search([('product_id', '=', products.id),
                ('location_id', '=', original.warehouse_id.lot_stock_id.id)])
            if len(quant) != 1 or quant.quantity != 12 or quant.reserved_quantity:
                raise RuntimeError('Unexpected stock quant')
            quant.with_context(inventory_mode=True).inventory_quantity = 2
            if isinstance(quant.action_apply_inventory(), dict):
                raise RuntimeError('Unresolved consumption review')
            return {'before': 12, 'consumed': 10, 'after': 2, 'environment_ref': environment.public_id,
                    'product_id': products.id, 'candidate_task_ref': trial.public_id,
                    'external_supplier_contacted': False, 'real_payment': False}

        result = retrying(operation, root)
    if args.consume:
        write_json(DIRECTORY / 'consume.json', result)
    elif not (DIRECTORY / 'fixture.json').exists():
        write_json(DIRECTORY / 'fixture.json', result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
