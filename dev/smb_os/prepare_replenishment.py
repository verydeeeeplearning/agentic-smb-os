"""Provision and feed an isolated virtual ERP fixture through native Odoo APIs."""

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import secrets
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/replenishment'
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['setup', 'arrival', 'budget-failure'])
    parser.add_argument('--task')
    parser.add_argument('--quantity')
    parser.add_argument('--external-ref')
    args = parser.parse_args()
    from odoo import Command, SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    path = DIRECTORY / 'worker-config.json'
    settings = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
    with Registry('smb_os_dev').cursor() as cr:
        from odoo.addons.agentic_smb.models.control_record import now
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        root = api.Environment(cr, SUPERUSER_ID, {})
        admin = root.ref('base.user_admin')
        if args.action == 'setup' and not settings:
            currency = root.ref('base.KRW')
            currency.write({'active': True})
            company = root['res.company'].create({'name': '대표 업무 전용 가상 회사', 'currency_id': currency.id,
                                                  'country_id': root.ref('base.kr').id})
            admin.write({'company_ids': [Command.link(company.id)]})
            env = root['smb.store'].with_user(admin).with_context(allowed_company_ids=[company.id]).with_company(company).env
            worker = root['res.users'].with_context(no_reset_password=True).create({
                'name': 'Virtual replenishment worker', 'login': 'replenishment_' + uuid4().hex,
                'password': secrets.token_urlsafe(32), 'company_id': company.id, 'company_ids': [Command.set([company.id])],
                'group_ids': [Command.set([root.ref('agentic_smb_replenishment.group_replenishment_worker').id])],
            })
            store = env['smb.store'].create({'name': '대표 업무 가상 매장', 'member_ids': [Command.link(worker.id)]})
            warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
            if not warehouse:
                warehouse = env['stock.warehouse'].create({'name': '대표 업무 가상 창고', 'code': 'V' + str(company.id),
                    'company_id': company.id, 'reception_steps': 'one_step'})
            warehouse.write({'reception_steps': 'one_step'})
            warehouse.in_type_id.write({'create_backorder': 'always'})
            category = env['product.category'].create({'name': '가상 재고 보충 상품', 'property_valuation': 'periodic',
                                                       'property_cost_method': 'standard'})
            product = env['product.product'].create({'name': '가상 원두 1kg', 'type': 'consu', 'is_storable': True,
                'tracking': False, 'company_id': company.id, 'uom_id': root.ref('uom.product_uom_unit').id,
                'categ_id': category.id, 'standard_price': 1000})
            supplier = env['res.partner'].create({'name': '가상 원두 공급자', 'supplier_rank': 1,
                'company_id': company.id, 'email': False, 'phone': False})
            quant = env['stock.quant'].with_context(inventory_mode=True).create({'product_id': product.id,
                'location_id': warehouse.lot_stock_id.id, 'inventory_quantity': 2})
            quant.action_apply_inventory()
            product.invalidate_recordset(['qty_available'])
            if product.with_context(warehouse_id=warehouse.id).qty_available != 2:
                raise RuntimeError('Native initial inventory was not applied')
            environment = env['smb.replenishment.environment']._make(store, {'name': '가상 원두 재고 보충',
                'warehouse_id': warehouse.id, 'product_id': product.id, 'supplier_id': supplier.id,
                'owner_id': admin.id, 'unit_price_minor': '1000', 'mode': 'virtual_erp'})
            environment._validate()
            key = root['res.users.apikeys'].with_user(worker)._generate('smb_replenishment', 'Local virtual replenishment', datetime.now() + timedelta(days=1))
            settings = {'url': 'http://127.0.0.1:8069', 'replenishment_worker_key': key, 'worker_uid': worker.id,
                'company_id': company.id, 'fixture_store_id': store.id, 'fixture_store_ref': store.public_id,
                'environment_id': environment.id, 'environment_ref': environment.public_id, 'warehouse_id': warehouse.id,
                'product_id': product.id, 'supplier_id': supplier.id, 'operator_uid': admin.id}
            result = {k: v for k, v in settings.items() if not k.endswith('_key')}
            result.update(initial_onhand=2, target_qty=12, expected_order_qty=10, unit_price_minor='1000')
        elif args.action == 'setup':
            result = {'already_provisioned': True, 'environment_ref': settings['environment_ref'], 'company_id': settings['company_id']}
        else:
            if not settings:
                raise SystemExit('Run setup first')
            env = root['smb.replenishment.task'].with_user(admin).with_context(allowed_company_ids=[settings['company_id']]).with_company(settings['company_id']).env
            if args.action == 'arrival':
                if not args.task or not args.quantity or not args.external_ref:
                    raise SystemExit('Arrival requires --task, --quantity and --external-ref')
                task = env['smb.replenishment.task'].search([('public_id', '=', args.task)], limit=1)._scope()
                if task.environment_id.id != settings['environment_id']:
                    raise SystemExit('Not the isolated virtual fixture')
                arrival = task._arrival(args.external_ref, args.quantity, args.external_ref)
                result = {'task_ref': task.public_id, 'arrival_ref': arrival.public_id, 'quantity': arrival.quantity,
                          'status': arrival.status, 'picking_id': arrival.picking_id.id or None}
            else:
                environment = env['smb.replenishment.environment'].browse(settings['environment_id'])._validate()
                task = env['smb.replenishment.task']._new(environment, '22', '5000', now(env) + timedelta(hours=2), 'budget-failure-20261107')
                result = {'task_ref': task.public_id, 'task_id': task.id, 'expected_status': 'failed', 'expected_reason': 'budget_exhausted'}
    if args.action == 'setup' and not path.exists():
        path.write_text(json.dumps(settings, indent=2) + '\n', encoding='utf-8')
        (DIRECTORY / 'fixture.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    else:
        (DIRECTORY / (args.action + '-' + uuid4().hex + '.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
