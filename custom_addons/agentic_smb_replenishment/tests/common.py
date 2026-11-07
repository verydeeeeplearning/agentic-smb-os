"""Native virtual-company fixtures; diagnostic model messages are explicit unit stubs."""

import json
from datetime import timedelta
from uuid import uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.tests import new_test_user

from odoo.addons.agentic_smb.models.control_record import now


class ReplenishmentFixture:
    @classmethod
    def make_virtual_fixture(cls):
        suffix = uuid4().hex[:8]
        currency = cls.env.ref('base.KRW').sudo()
        currency.active = True
        cls.virtual_company = cls.env['res.company'].sudo().create({
            'name': 'Unit virtual replenishment ' + suffix, 'currency_id': currency.id,
            'po_double_validation': 'one_step', 'stock_move_email_validation': False,
        })
        cls.native = cls.env['res.company'].sudo().with_context(
            allowed_company_ids=[cls.virtual_company.id]).with_company(cls.virtual_company).env
        cls.owner = new_test_user(cls.native, login='replenishment_owner_' + suffix,
            groups='agentic_smb_replenishment.group_replenishment_manager', company_id=cls.virtual_company.id,
            company_ids=[Command.set(cls.virtual_company.ids)])
        cls.worker = new_test_user(cls.native, login='replenishment_worker_' + suffix,
            groups='agentic_smb_replenishment.group_replenishment_worker', company_id=cls.virtual_company.id,
            company_ids=[Command.set(cls.virtual_company.ids)])
        cls.outsider = new_test_user(cls.native, login='replenishment_outsider_' + suffix,
            groups='agentic_smb_replenishment.group_replenishment_worker', company_id=cls.virtual_company.id,
            company_ids=[Command.set(cls.virtual_company.ids)])
        cls.warehouse = cls.native['stock.warehouse'].search([('company_id', '=', cls.virtual_company.id)], limit=1)
        if not cls.warehouse:
            cls.warehouse = cls.native['stock.warehouse'].create({
                'name': 'Unit virtual warehouse', 'code': 'V' + suffix[:4],
                'company_id': cls.virtual_company.id, 'reception_steps': 'one_step'})
        cls.warehouse.reception_steps = 'one_step'
        cls.warehouse.in_type_id.create_backorder = 'always'
        category = cls.native['product.category'].create({'name': 'Unit periodic inventory ' + suffix,
            'property_valuation': 'periodic', 'property_cost_method': 'standard'})
        cls.product = cls.native['product.product'].create({
            'name': 'Unit virtual replenishment goods', 'type': 'consu', 'is_storable': True,
            'tracking': False, 'company_id': cls.virtual_company.id, 'categ_id': category.id,
            'uom_id': cls.env.ref('uom.product_uom_unit').id, 'standard_price': 1000,
            'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()],
        })
        cls.supplier = cls.native['res.partner'].create({'name': 'Unit virtual supplier',
            'supplier_rank': 1, 'company_id': cls.virtual_company.id, 'email': False})
        owner_env = cls.native['smb.store'].with_user(cls.owner).env
        cls.store = owner_env['smb.store'].create({'name': 'Unit virtual replenishment store',
            'company_id': cls.virtual_company.id, 'member_ids': [Command.link(cls.worker.id)]})
        cls.environment = owner_env['smb.replenishment.environment']._make(cls.store, {
            'name': 'Unit virtual ERP environment', 'warehouse_id': cls.warehouse.id, 'product_id': cls.product.id,
            'supplier_id': cls.supplier.id, 'owner_id': cls.owner.id, 'unit_price_minor': '1000',
            'studio_worker_id': cls.worker.id})
        cls.set_native_quantity(2)

    @classmethod
    def set_native_quantity(cls, count):
        quant = cls.native['stock.quant'].with_context(inventory_mode=True).search([
            ('product_id', '=', cls.product.id), ('location_id', '=', cls.warehouse.lot_stock_id.id)], limit=1)
        if quant:
            quant.inventory_quantity = count
        else:
            quant = cls.native['stock.quant'].with_context(inventory_mode=True).create({
                'product_id': cls.product.id, 'location_id': cls.warehouse.lot_stock_id.id,
                'inventory_quantity': count})
        if isinstance(quant.action_apply_inventory(), dict):
            raise AssertionError('Unit inventory initialization requires unresolved native review')

    def owner_env(self):
        return self.native['smb.replenishment.task'].with_user(self.owner).env

    def worker_record(self, record):
        return record.with_user(self.worker).with_context(allowed_company_ids=[self.virtual_company.id])

    def task(self, *, budget='20000', target='12', key=None, due_at=None):
        return self.owner_env()['smb.replenishment.task']._new(self.environment, target, budget,
            due_at or now(self.env) + timedelta(hours=2), key or str(uuid4()))

    def start(self, task, *, key=None):
        return self.worker_record(task)._start_run({'fixture': 'Unit stub; no actual model called'},
            key or str(uuid4()), execution_kind='stub')

    def decision(self, run, action, count='0', arrival=None):
        return {'task_ref': run.task_id.public_id, 'facts_hash': run.facts_hash, 'action': action,
            'quantity': count, 'arrival_ref': arrival.public_id if arrival else None,
            'summary': 'Unit stub decision; no model or external supplier is called.',
            'evidence_refs': [run.task_id.public_id, run.task_id.environment_id.public_id]}

    def trace_decision(self, run, decision, *, calls=1, input_tokens=100, output_tokens=20):
        for name in ('read_replenishment_inventory', 'read_replenishment_policy'):
            run._log('tool.end', {'result': {'name': name, 'content': json.dumps(run.facts),
                'tool_call_id': 'unit-' + name}}, str(uuid4()))
        for index in range(calls):
            call = run._reserve(str(uuid4()))
            call._settle(input_tokens, output_tokens, 'unit-fixture-' + uuid4().hex)
            run._log('model.input', {'call_ref': call.public_id, 'messages': [[{
                'role': 'human', 'content': 'Explicit unit fixture, not a model execution.'}]]}, str(uuid4()))
            choices = [{'name': 'ReplenishmentDecision', 'args': decision}] if index == calls - 1 else []
            run._log('model.output', {'call_ref': call.public_id, 'response_id': call.response_id,
                'input_tokens': input_tokens, 'output_tokens': output_tokens,
                'message': {'tool_calls': choices}}, str(uuid4()))

    def step(self, task, action, count='0', arrival=None, *, calls=1, input_tokens=100, output_tokens=20):
        run = self.start(task)
        decision = self.decision(run, action, count, arrival)
        self.trace_decision(run, decision, calls=calls, input_tokens=input_tokens, output_tokens=output_tokens)
        receipt = run._apply(decision)
        run._finish('verified', decision)
        return run, receipt

    def order(self, task, **usage):
        run, receipt = self.step(task, 'order', '10', **usage)
        return run, receipt, task.purchase_id.sudo().with_company(self.virtual_company)

    def arrive(self, task, count, *, reference=None, key=None):
        return task.with_user(self.owner)._arrival(reference or 'unit-delivery-' + uuid4().hex,
            count, key or str(uuid4()))

    def native_onhand(self):
        product = self.product.with_company(self.virtual_company).with_context(warehouse_id=self.warehouse.id)
        product.invalidate_recordset(['qty_available'])
        return product.qty_available


class ReplenishmentCommon(ReplenishmentFixture, BaseCommon):
    # Keep native inspection fixtures in their dedicated company. Every service
    # call below explicitly selects the manager or worker being exercised.
    _test_user_groups = ()

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_virtual_fixture()
