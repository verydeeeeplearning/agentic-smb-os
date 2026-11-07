"""Prepare the three real-model portfolio scenarios in the isolated development database, and play the outside events.

Every store here is a virtual company; no real supplier, store or payment exists. The model decisions are NOT made here:
this tool only creates the data and records supplier events, and the guarded monitor service asks the real model.
"""

import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_portfolio as base  # noqa: E402

DATABASE = 'smb_os_dev'
# code, name, initial stock, reorder point, target, primary price, per-goal ceiling, alternative prices
SHORTAGE_ONLY = (
    ('beans', '가상 원두', 2, '3', '12', '1000', '20000', ()),
    ('milk', '가상 우유', 1, '2', '6', '500', '10000', ()),
    ('cups', '가상 컵', 1, '3', '8', '100', '5000', ()),
)
REPLAN_STORE = (
    ('beans', '가상 원두', 2, '3', '12', '1000', '20000', ('900', '800')),
    ('milk', '가상 우유', 1, '2', '6', '500', '10000', ()),
    ('cups', '가상 컵', 8, '3', '8', '100', '5000', ()),
)
SCENARIOS = {
    # A: the three shortages cost 10000 + 2500 + 700 = 13200, but only 12000 may be spent, so at least one line must wait.
    'a': {'company': '실제 모델 A 예산 부족 가상 회사', 'store': '실제 모델 A 가상 매장', 'monitor': '실제 모델 A 예산 부족 감시',
          'budget': '12000', 'model_limit': 60000, 'products': SHORTAGE_ONLY, 'api_key': True},
    # B and C: beans have three suppliers (primary 1000, 900, 800) so a stock-out can be replaced twice.
    'b': {'company': '실제 모델 B 품절 대안 가상 회사', 'store': '실제 모델 B 가상 매장', 'monitor': '실제 모델 B 품절 대안 감시',
          'budget': '20000', 'model_limit': 60000, 'products': REPLAN_STORE, 'api_key': True},
    'c': {'company': '실제 모델 C 재계획 상한 가상 회사', 'store': '실제 모델 C 가상 매장', 'monitor': '실제 모델 C 재계획 상한 감시',
          'budget': '20000', 'model_limit': 60000, 'products': REPLAN_STORE, 'api_key': True},
}


def scenario_name(key):
    return 'real-' + key


def line_for(monitor, state, product):
    reference = state['products'][product]['environment_ref']
    return monitor.line_ids.filtered(lambda item: item.environment_id.public_id == reference)


def notice(scenario, product):
    """The supplier of this product's current goal reports an out-of-stock, as the owner would record it."""
    monitor = scenario.monitor(scenario.worker)
    line = line_for(monitor, scenario.state, product)
    supplier = line.current_supplier_id
    if not supplier:
        raise SystemExit('The product has no current goal, so no supplier can run out of stock')
    environment = scenario.owner['smb.replenishment.environment'].search(
        [('public_id', '=', scenario.state['products'][product]['environment_ref'])], limit=1)
    recorded = scenario.owner['smb.replenishment.supply.notice']._record(
        environment, scenario.owner['res.partner'].browse(supplier.id), 'out_of_stock', None,
        'virtual-supply-' + uuid4().hex, str(uuid4()))
    return {'notice_ref': recorded.public_id, 'product': product, 'supplier_id': supplier.id, 'supplier': supplier.name}


def arrive(scenario, product):
    """The ordered quantity arrives from the supplier; the guarded Agent records the receipt in Odoo afterwards."""
    monitor = scenario.monitor(scenario.worker)
    task = line_for(monitor, scenario.state, product).current_task_id
    if not task or not task.purchase_id:
        raise SystemExit('The product has no purchase to receive')
    quantity = sum(task.purchase_id.sudo().order_line.mapped('product_qty'))
    external = 'virtual-delivery-' + uuid4().hex
    arrival = task.with_user(scenario.owner.uid)._arrival(external, str(int(quantity)), str(uuid4()))
    return {'task_ref': task.public_id, 'arrival_ref': arrival.public_id, 'quantity': arrival.quantity,
            'purchase': task.purchase_id.name}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['setup', 'notice', 'arrive', 'status'])
    parser.add_argument('--scenario', required=True, choices=sorted(SCENARIOS))
    parser.add_argument('--product', choices=['beans', 'milk', 'cups'])
    args = parser.parse_args()
    if args.action in ('notice', 'arrive') and not args.product:
        raise SystemExit('Supply --product')
    from odoo import SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', DATABASE, '--no-http'], setup_logging=True)
    name = scenario_name(args.scenario)
    with Registry(DATABASE).cursor() as cr:
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        root = api.Environment(cr, SUPERUSER_ID, {})
        if args.action == 'setup':
            result = base.setup(root, name, dict(SCENARIOS[args.scenario], database=DATABASE))
        else:
            state = json.loads((base.DIRECTORY / (name + '.json')).read_text(encoding='utf-8'))
            scenario = base.Scenario(root, state)
            if args.action == 'notice':
                result = notice(scenario, args.product)
            elif args.action == 'arrive':
                result = arrive(scenario, args.product)
            else:
                result = scenario.monitor(scenario.worker)._as_payload()
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
