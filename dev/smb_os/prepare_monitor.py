"""Create a separate virtual store and feed independent native stock/arrival observations."""

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import secrets
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/monitor'
sys.path.insert(0, str(ROOT))
PRODUCTS = (
    ('beans', '가상 원두', 2, '3', '12', '1000', '20000'),
    ('milk', '가상 우유', 1, '2', '6', '500', '10000'),
    ('cups', '가상 컵', 8, '3', '8', '100', '5000'),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['setup', 'stock', 'arrival'])
    parser.add_argument('--product', choices=[product[0] for product in PRODUCTS])
    parser.add_argument('--quantity', type=int)
    parser.add_argument('--task')
    parser.add_argument('--external-ref')
    args = parser.parse_args()
    from odoo import Command, SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.http.retrying import retrying
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    settings_path = DIRECTORY / 'worker-config.json'
    settings = json.loads(settings_path.read_text(encoding='utf-8')) if settings_path.exists() else None
    fixture_path = DIRECTORY / 'fixture.json'
    fixture = json.loads(fixture_path.read_text(encoding='utf-8')) if fixture_path.exists() else None
    with Registry('smb_os_dev').cursor() as cr:
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        root = api.Environment(cr, SUPERUSER_ID, {})
        admin = root.ref('base.user_admin')
        if args.action == 'setup' and not settings:
            currency = root.ref('base.KRW')
            currency.active = True
            company = root['res.company'].create({'name': '상시 재고 수정 검증 가상 회사', 'currency_id': currency.id,
                'country_id': root.ref('base.kr').id, 'stock_move_email_validation': False, 'po_double_validation': 'one_step'})
            admin.write({'company_ids': [Command.link(company.id)]})
            env = root['smb.store'].with_user(admin).with_context(allowed_company_ids=[company.id]).with_company(company).env
            worker = root['res.users'].with_context(no_reset_password=True).create({
                'name': 'Continuous virtual inventory worker', 'login': 'inventory_' + uuid4().hex,
                'password': secrets.token_urlsafe(32), 'company_id': company.id, 'company_ids': [Command.set([company.id])],
                'group_ids': [Command.set([root.ref('agentic_smb_replenishment.group_replenishment_worker').id])],
            })
            store = env['smb.store'].create({'name': '여러 상품 가상 매장', 'member_ids': [Command.link(worker.id)]})
            warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
            if not warehouse:
                warehouse = env['stock.warehouse'].create({'name': '상시 재고 가상 창고', 'code': 'M' + str(company.id),
                    'company_id': company.id, 'reception_steps': 'one_step'})
            warehouse.reception_steps = 'one_step'
            warehouse.in_type_id.create_backorder = 'always'
            category = env['product.category'].create({'name': '상시 재고 검증 상품', 'property_valuation': 'periodic',
                                                       'property_cost_method': 'standard'})
            supplier = env['res.partner'].create({'name': '상시 재고 가상 공급자', 'supplier_rank': 1,
                                                 'company_id': company.id, 'email': False, 'phone': False})
            products, lines = {}, []
            for code, name, initial, reorder, target, price, budget in PRODUCTS:
                product = env['product.product'].create({'name': name, 'type': 'consu', 'is_storable': True,
                    'tracking': False, 'company_id': company.id, 'uom_id': root.ref('uom.product_uom_unit').id,
                    'categ_id': category.id, 'standard_price': int(price),
                    'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
                quant = env['stock.quant'].with_context(inventory_mode=True).create({'product_id': product.id,
                    'location_id': warehouse.lot_stock_id.id, 'inventory_quantity': initial})
                if isinstance(quant.action_apply_inventory(), dict):
                    raise RuntimeError('Native initial inventory requires unresolved review')
                environment = env['smb.replenishment.environment']._make(store, {'name': name + ' 자동 보충',
                    'warehouse_id': warehouse.id, 'product_id': product.id, 'supplier_id': supplier.id,
                    'owner_id': admin.id, 'unit_price_minor': price, 'mode': 'virtual_erp'})
                environment._validate()
                lines.append({'environment_ref': environment.public_id, 'reorder_point': reorder,
                              'target_qty': target, 'budget_minor': budget})
                products[code] = {'product_id': product.id, 'environment_ref': environment.public_id,
                    'initial_stock': initial, 'reorder_point': reorder, 'target_qty': target,
                    'unit_price_minor': price, 'budget_minor': budget}
            monitor = env['smb.replenishment.monitor']._create_monitor('가상 매장 여러 상품 자동 재고', lines, 2, 4, worker,
                'virtual-monitor-fixture:' + store.public_id)
            key = root['res.users.apikeys'].with_user(worker)._generate('smb_replenishment', 'Local continuous inventory', datetime.now() + timedelta(days=1))
            settings = {'url': 'http://127.0.0.1:8069', 'replenishment_worker_key': key, 'worker_uid': worker.id,
                'company_id': company.id, 'company_name': company.name, 'store_id': store.id, 'store_ref': store.public_id,
                'monitor_ref': monitor.public_id, 'monitor_id': monitor.id, 'warehouse_id': warehouse.id,
                'stock_location_id': warehouse.lot_stock_id.id, 'supplier_id': supplier.id}
            fixture = {k: v for k, v in settings.items() if not k.endswith('_key')}
            fixture.update(products=products, operator_uid=admin.id, max_tasks=4, interval_seconds=2,
                           monitor_thread_ref=monitor.monitor_thread_ref, enabled=False)
            result = fixture
        elif args.action == 'setup':
            result = {'already_provisioned': True, 'monitor_ref': settings['monitor_ref']}
        else:
            if not fixture or args.quantity is None or args.quantity < 0:
                raise SystemExit('Run setup first and supply a nonnegative integer quantity')
            env = root['smb.store'].with_user(admin).with_context(allowed_company_ids=[settings['company_id']]).with_company(settings['company_id']).env
            if args.action == 'stock':
                if not args.product:
                    raise SystemExit('Supply --product')
                product_id = fixture['products'][args.product]['product_id']
                quant = env['stock.quant'].with_context(inventory_mode=True).search([
                    ('product_id', '=', product_id), ('location_id', '=', settings['stock_location_id'])], limit=1)
                if not quant:
                    raise SystemExit('Fixture quant missing')
                before = quant.quantity
                quant.inventory_quantity = args.quantity
                if isinstance(quant.action_apply_inventory(), dict):
                    raise RuntimeError('Native stock observation requires unresolved review')
                result = {'product': args.product, 'product_id': product_id, 'before': before, 'after': args.quantity}
            else:
                if not args.task or not args.external_ref or not args.quantity:
                    raise SystemExit('Arrival requires --task, --external-ref and positive --quantity')
                def record_arrival():
                    task = env['smb.replenishment.task'].search([('public_id', '=', args.task)], limit=1)._scope()
                    if task.monitor_line_id.monitor_id.public_id != settings['monitor_ref']:
                        raise SystemExit('Not this isolated monitor')
                    arrival = task._arrival(args.external_ref, str(args.quantity), args.external_ref)
                    return {'task_ref': task.public_id, 'arrival_ref': arrival.public_id, 'quantity': arrival.quantity}
                result = retrying(record_arrival, env, close_on_commit=False)
    if args.action == 'setup' and not settings_path.exists():
        settings_path.write_text(json.dumps(settings, indent=2) + '\n', encoding='utf-8')
        fixture_path.write_text(json.dumps(fixture, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    else:
        (DIRECTORY / (args.action + '-' + uuid4().hex + '.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
