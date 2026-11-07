"""Provision Studio's isolated native ERP fixture, or consume its verified virtual stock."""

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import secrets
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/studio'
COMPANY_NAME = 'Workflow Studio 전용 가상 회사'
sys.path.insert(0, str(ROOT))


def write_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def native_fixture(root, settings):
    """Resolve only the immutable binding written by this helper."""
    company = root['res.company'].browse(settings['company_id']).exists()
    if not company or company.name != COMPANY_NAME or company == root.ref('base.main_company'):
        raise SystemExit('Not the isolated Studio company')
    admin = root.ref('base.user_admin')
    if company not in admin.company_ids:
        raise SystemExit('Studio operator company access was removed')
    env = root['smb.store'].with_user(admin).with_context(allowed_company_ids=[company.id]).with_company(company).env
    environment = env['smb.replenishment.environment'].browse(settings['environment_id']).exists()
    if not environment:
        raise SystemExit('Studio environment missing')
    environment._validate()
    if (environment.public_id != settings['environment_ref'] or environment.company_id != company
            or environment.store_id.id != settings['fixture_store_id']
            or environment.store_id.public_id != settings['fixture_store_ref']
            or environment.product_id.id != settings['product_id']
            or environment.product_id.default_code != settings['product_code']
            or environment.warehouse_id.id != settings['warehouse_id']
            or environment.warehouse_id.lot_stock_id.id != settings['stock_location_id']
            or environment.supplier_id.id != settings['supplier_id']
            or environment.supplier_id.phone or environment.supplier_id.email
            or environment.owner_id != admin or environment.studio_worker_id.id != settings['worker_uid']):
        raise SystemExit('Studio fixture binding changed')
    env['smb.agent.definition']._studio_environment(environment.public_id, environment.store_id)
    return env, environment


def provision(root):
    from odoo import Command

    currency = root.ref('base.KRW')
    currency.active = True
    company = root['res.company'].create({'name': COMPANY_NAME, 'currency_id': currency.id,
        'country_id': root.ref('base.kr').id, 'stock_move_email_validation': False,
        'po_double_validation': 'one_step'})
    admin = root.ref('base.user_admin')
    admin.write({'company_ids': [Command.link(company.id)]})
    env = root['smb.store'].with_user(admin).with_context(allowed_company_ids=[company.id]).with_company(company).env
    worker = root['res.users'].with_context(no_reset_password=True).create({
        'name': 'Workflow Studio virtual inventory worker', 'login': 'studio_' + uuid4().hex,
        'password': secrets.token_urlsafe(32), 'company_id': company.id,
        'company_ids': [Command.set([company.id])],
        'group_ids': [Command.set([root.ref('agentic_smb_replenishment.group_replenishment_worker').id])],
    })
    store = env['smb.store'].create({'name': 'Workflow Studio 가상 매장',
                                   'member_ids': [Command.link(worker.id)]})
    warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
    if not warehouse:
        warehouse = env['stock.warehouse'].create({'name': 'Studio 가상 창고', 'code': 'S' + str(company.id),
            'company_id': company.id, 'reception_steps': 'one_step'})
    warehouse.reception_steps = 'one_step'
    warehouse.in_type_id.create_backorder = 'always'
    category = env['product.category'].create({'name': 'Studio 가상 검증 상품',
        'property_valuation': 'periodic', 'property_cost_method': 'standard'})
    product_code = 'SMB-STUDIO-' + uuid4().hex
    product = env['product.product'].create({'name': 'Studio 가상 원두 1kg', 'default_code': product_code,
        'type': 'consu', 'is_storable': True, 'tracking': False, 'company_id': company.id,
        'uom_id': root.ref('uom.product_uom_unit').id, 'categ_id': category.id, 'standard_price': 1000,
        'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
    supplier = env['res.partner'].create({'name': 'Studio 전용 가상 공급자', 'supplier_rank': 1,
        'company_id': company.id, 'email': False, 'phone': False})
    quant = env['stock.quant'].with_context(inventory_mode=True).create({'product_id': product.id,
        'location_id': warehouse.lot_stock_id.id, 'inventory_quantity': 2})
    if isinstance(quant.action_apply_inventory(), dict):
        raise RuntimeError('Studio initial inventory requires unresolved review')
    environment = env['smb.replenishment.environment']._make(store, {'name': 'Studio 원두 재고 보충',
        'warehouse_id': warehouse.id, 'product_id': product.id, 'supplier_id': supplier.id,
        'owner_id': admin.id, 'studio_worker_id': worker.id, 'unit_price_minor': '1000', 'mode': 'virtual_erp'})
    environment._validate()
    env['smb.agent.definition']._studio_environment(environment.public_id, store)
    product.invalidate_recordset(['qty_available', 'free_qty', 'incoming_qty'])
    inventory = product.with_context(warehouse_id=warehouse.id)
    if inventory.qty_available != 2 or inventory.free_qty != 2 or inventory.incoming_qty:
        raise RuntimeError('Studio native initial inventory was not applied')
    key = root['res.users.apikeys'].with_user(worker)._generate('smb_replenishment',
        'Local Workflow Studio virtual inventory', datetime.now() + timedelta(days=1))
    settings = {'url': 'http://127.0.0.1:8069', 'replenishment_worker_key': key, 'worker_uid': worker.id,
        'company_id': company.id, 'company_name': company.name,
        'fixture_store_id': store.id, 'fixture_store_ref': store.public_id,
        'store_id': store.id, 'store_ref': store.public_id,
        'environment_id': environment.id, 'environment_ref': environment.public_id,
        'warehouse_id': warehouse.id, 'stock_location_id': warehouse.lot_stock_id.id,
        'product_id': product.id, 'product_code': product_code, 'supplier_id': supplier.id, 'operator_uid': admin.id}
    fixture = {key: value for key, value in settings.items() if not key.endswith('_key')}
    fixture.update(initial_onhand=2, target_qty='12', expected_order_qty='10',
        unit_price_minor='1000', budget_minor='20000',
        boundary={'mode': 'virtual_erp', 'native_purchase_and_stock': True,
                  'external_supplier_contacted': False, 'real_payment': False, 'physical_receipt_verified': False})
    return settings, fixture


def consume(root, settings):
    env, environment = native_fixture(root, settings)
    environment._lock()
    tasks = env['smb.replenishment.task'].search([('environment_id', '=', environment.id)])
    if tasks.filtered(lambda task: task.status in ('active', 'waiting')) or tasks.mapped('run_ids').filtered(lambda run: run.status == 'running'):
        raise SystemExit('Finish the active Studio execution before consuming stock')
    candidates = tasks.filtered(lambda task: task.studio_trial and task.status == 'succeeded'
                                and task.target_qty == '12' and task.budget_minor == '20000').sorted('id', reverse=True)
    if not candidates:
        raise SystemExit('A completed Studio candidate with native receipt evidence is required')
    candidate = candidates[0]
    candidate._validate_studio_evaluation(candidate.studio_version_id.compilation_id)
    product = environment.product_id.with_company(environment.company_id).with_context(warehouse_id=environment.warehouse_id.id)
    product.invalidate_recordset(['qty_available', 'free_qty', 'incoming_qty'])
    if product.qty_available != 12 or product.free_qty != 12 or product.incoming_qty:
        raise SystemExit('Expected exact verified Studio stock/free 12 and incoming 0')
    quant = env['stock.quant'].with_context(inventory_mode=True).search([
        ('company_id', '=', environment.company_id.id), ('product_id', '=', product.id),
        ('location_id', '=', settings['stock_location_id'])])
    if len(quant) != 1 or quant.quantity != 12 or quant.reserved_quantity:
        raise SystemExit('Expected one unreserved Studio quant with quantity 12')
    before_ids = env['stock.move'].search([('product_id', '=', product.id)]).ids
    quant.inventory_quantity = 2
    if isinstance(quant.action_apply_inventory(), dict):
        raise RuntimeError('Studio consumption requires unresolved review')
    product.invalidate_recordset(['qty_available', 'free_qty', 'incoming_qty'])
    if product.qty_available != 2 or product.free_qty != 2 or product.incoming_qty:
        raise RuntimeError('Studio native consumption did not yield stock/free 2 and incoming 0')
    moves = env['stock.move'].search([('product_id', '=', product.id), ('id', 'not in', before_ids)])
    return {'action': 'consume', 'environment_ref': environment.public_id, 'company_id': environment.company_id.id,
        'product_id': product.id, 'candidate_task_ref': candidate.public_id,
        'candidate_version_ref': candidate.studio_version_id.public_id,
        'before': 12, 'consumed': 10, 'after': 2, 'native_move_ids': moves.ids,
        'external_supplier_contacted': False, 'real_payment': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--consume', action='store_true', help='Independently consume stock 12 to 2 after verified candidate completion.')
    args = parser.parse_args()
    from odoo import SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config

    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    settings_path, fixture_path = DIRECTORY / 'worker-config.json', DIRECTORY / 'fixture.json'
    settings = json.loads(settings_path.read_text(encoding='utf-8')) if settings_path.exists() else None
    created = False
    with Registry('smb_os_dev').cursor() as cr:
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        root = api.Environment(cr, SUPERUSER_ID, {})
        if args.consume:
            if not settings:
                raise SystemExit('Run setup first')
            result = consume(root, settings)
        elif settings:
            _, environment = native_fixture(root, settings)
            result = {'already_provisioned': True, 'environment_ref': environment.public_id,
                      'company_id': environment.company_id.id}
        else:
            if fixture_path.exists():
                raise SystemExit('Public Studio fixture exists but worker configuration is missing')
            settings, result = provision(root)
            created = True
    if created:
        write_json(settings_path, settings)
        write_json(fixture_path, result)
    elif args.consume:
        write_json(DIRECTORY / ('consume-' + uuid4().hex + '.json'), result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
