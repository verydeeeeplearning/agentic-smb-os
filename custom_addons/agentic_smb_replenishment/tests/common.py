"""Native virtual-company fixtures; diagnostic model messages are explicit unit stubs."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.tests import new_test_user

from odoo.addons.agentic_smb.api.records import now
from odoo.addons.agentic_smb.api import decision_protocol as protocol

MANAGER_GROUP = 'agentic_smb_replenishment.group_replenishment_manager'
WORKER_GROUP = 'agentic_smb_replenishment.group_replenishment_worker'


class ReplenishmentFixture:
    decision_protocol = protocol.LEGACY

    def setUp(self):
        super().setUp()
        if self.decision_protocol == protocol.LEGACY:
            for name in ('smb.replenishment.run', 'smb.replenishment.portfolio.run'):
                self.enterContext(patch.object(type(self.env[name]), '_new_decision_protocol', return_value=protocol.LEGACY))

    @classmethod
    def make_company(cls, name, *, currency='KRW', po_double_validation='one_step'):
        """Create a company; the purchase approval mode and the currency are the parts customer databases differ in."""
        money = cls.env.ref('base.' + currency).sudo()
        money.active = True
        return cls.env['res.company'].sudo().create({
            'name': name + ' ' + uuid4().hex[:8], 'currency_id': money.id,
            'po_double_validation': po_double_validation, 'stock_move_email_validation': False,
        })

    @classmethod
    def build_environment(cls, company, *, public_master=False, tracking=False, uom=None, reception_steps='one_step',
                          backorder='always', valuation='periodic', supplier_email=False, storable=True,
                          unit_price='1000', mode='virtual_erp', approval_required=None, bind=True, product_code=None,
                          deadline_hours=None):
        """Build a company, users, warehouse, product, supplier, store and environment record.

        The defaults describe the dedicated virtual company the module accepts. A keyword changes exactly one aspect so a
        test can show which condition rejects the environment. `public_master` leaves the product and the supplier
        without a company, as a customer database often does. `mode` and `approval_required` are written only when they
        differ from the model defaults, and a customer environment requires approval unless the caller says otherwise.
        `deadline_hours` is the time a customer goal has (168 hours unless the caller says otherwise); a virtual
        environment has a fixed deadline and stores none. `bind=False` leaves the environment to the caller, and
        `product_code` is the internal reference of the product. No stock is added.
        """
        suffix = uuid4().hex[:8]
        native = cls.env['res.company'].sudo().with_context(allowed_company_ids=[company.id]).with_company(company).env
        users = {}
        for role, group in (('owner', MANAGER_GROUP), ('worker', WORKER_GROUP), ('outsider', WORKER_GROUP)):
            users[role] = new_test_user(native, login='replenishment_%s_%s' % (role, suffix), groups=group,
                company_id=company.id, company_ids=[Command.set(company.ids)])
        warehouse = native['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        if not warehouse:
            warehouse = native['stock.warehouse'].create({
                'name': 'Unit virtual warehouse', 'code': 'V' + suffix[:4],
                'company_id': company.id, 'reception_steps': 'one_step'})
        warehouse.reception_steps = reception_steps
        warehouse.in_type_id.create_backorder = backorder
        category = native['product.category'].create({'name': 'Unit %s inventory %s' % (valuation, suffix),
            'property_valuation': valuation, 'property_cost_method': 'standard'})
        master_company = False if public_master else company.id
        product = native['product.product'].create({
            'name': 'Unit virtual replenishment goods', 'type': 'consu', 'is_storable': storable,
            'tracking': tracking, 'company_id': master_company, 'categ_id': category.id, 'default_code': product_code or False,
            'uom_id': (uom or cls.env.ref('uom.product_uom_unit')).id, 'standard_price': 1000,
            'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()],
        })
        supplier = native['res.partner'].create({'name': 'Unit virtual supplier', 'supplier_rank': 1,
            'company_id': master_company, 'email': supplier_email})
        owner_env = native['smb.store'].with_user(users['owner']).env
        extra = {'mode': mode} if mode != 'virtual_erp' else {}
        if (mode == 'customer_erp') if approval_required is None else approval_required:
            extra['approval_required'] = True
        if mode == 'customer_erp' or deadline_hours is not None:
            extra['deadline_hours'] = 168 if deadline_hours is None else deadline_hours
        store = owner_env['smb.store'].create({'name': 'Unit virtual replenishment store', 'company_id': company.id,
            'member_ids': [Command.link(users['worker'].id)]})
        assignments = native['smb.role.assignment']
        assignments._assignment(company, users['owner'], assignments._owner_template(company), native['smb.store'])
        environment = bind and owner_env['smb.replenishment.environment']._make(store, {
            'name': 'Unit virtual ERP environment', 'warehouse_id': warehouse.id, 'product_id': product.id,
            'supplier_id': supplier.id, 'owner_id': users['owner'].id, 'unit_price_minor': unit_price,
            'studio_worker_id': users['worker'].id, **extra})
        return SimpleNamespace(company=company, native=native, warehouse=warehouse, product=product, supplier=supplier,
            store=store, environment=environment, owner_env=owner_env, **users)

    @classmethod
    def make_virtual_fixture(cls):
        parts = cls.build_environment(cls.make_company('Unit virtual replenishment'))
        cls.virtual_company, cls.native, cls.owner, cls.worker, cls.outsider = (
            parts.company, parts.native, parts.owner, parts.worker, parts.outsider)
        cls.warehouse, cls.product, cls.supplier, cls.store, cls.environment = (
            parts.warehouse, parts.product, parts.supplier, parts.store, parts.environment)
        cls.set_native_quantity(2)

    def switch_environment(self, parts):
        """Let the task helpers below (`task`, `start`, `step`, `order`, ...) act on another environment of this test."""
        self.virtual_company, self.native, self.owner, self.worker, self.outsider = (
            parts.company, parts.native, parts.owner, parts.worker, parts.outsider)
        self.warehouse, self.product, self.supplier, self.store, self.environment = (
            parts.warehouse, parts.product, parts.supplier, parts.store, parts.environment)
        return parts

    @classmethod
    def set_stock(cls, parts, count):
        quant = parts.native['stock.quant'].with_context(inventory_mode=True).search([
            ('product_id', '=', parts.product.id), ('location_id', '=', parts.warehouse.lot_stock_id.id)], limit=1)
        if quant:
            quant.inventory_quantity = count
        else:
            quant = parts.native['stock.quant'].with_context(inventory_mode=True).create({
                'product_id': parts.product.id, 'location_id': parts.warehouse.lot_stock_id.id,
                'inventory_quantity': count})
        if isinstance(quant.action_apply_inventory(), dict):
            raise AssertionError('Unit inventory initialization requires unresolved native review')

    @classmethod
    def set_native_quantity(cls, count):
        cls.set_stock(SimpleNamespace(native=cls.native, product=cls.product, warehouse=cls.warehouse), count)

    @staticmethod
    def make_negative_stock(parts, count):
        """Record stock below zero, as a retail sale that was shipped before its receipt does."""
        parts.native['stock.quant'].sudo()._update_available_quantity(parts.product, parts.warehouse.lot_stock_id, -count)

    @staticmethod
    def staff_purchase(parts, count, *, price=1000):
        """A purchase an employee confirms by hand in Odoo; no replenishment task is linked to it."""
        purchase = parts.native['purchase.order'].with_user(parts.owner).with_context(
            mail_create_nosubscribe=True, mail_notify_force_send=False).create({
            'partner_id': parts.supplier.id, 'company_id': parts.company.id,
            'picking_type_id': parts.warehouse.in_type_id.id, 'receipt_reminder_email': False,
            'order_line': [Command.create({'product_id': parts.product.id, 'name': parts.product.display_name,
                'uom_id': parts.product.uom_id.id, 'product_qty': count, 'price_unit': price,
                'tax_ids': [Command.clear()]})]})
        purchase.button_confirm()
        return purchase

    @staticmethod
    def staff_receive(parts, purchase, count, *, backorder=None):
        """An employee processes the open receipt of a purchase by hand.

        With the warehouse setting 'always' or 'never' Odoo asks nothing. With 'ask' a partial receipt opens the backorder
        question, which the employee answers by `backorder`: 'create' keeps the remainder open, 'cancel' drops it."""
        picking = purchase.picking_ids.filtered(lambda item: item.state not in ('done', 'cancel')).sorted('id')[:1]
        picking.move_ids.write({'quantity': count, 'picked': True})
        action = picking.button_validate()
        if isinstance(action, dict) and backorder and action.get('res_model') == 'stock.backorder.confirmation':
            wizard = parts.native['stock.backorder.confirmation'].with_context(**action['context']).create({})
            wizard.process() if backorder == 'create' else wizard.process_cancel_backorder()
        elif isinstance(action, dict):
            raise AssertionError('Unit receipt requires an unresolved native wizard')
        return picking

    def owner_env(self):
        return self.native['smb.replenishment.task'].with_user(self.owner).env

    def worker_record(self, record):
        return record.with_user(self.worker).with_context(allowed_company_ids=[self.virtual_company.id])

    def task(self, *, budget='20000', target='12', key=None, due_at=None):
        # A virtual goal has 2 hours; a customer goal has the hours its environment was registered with.
        hours = self.environment.sudo().deadline_hours if self.environment.sudo().mode == 'customer_erp' else 2
        return self.owner_env()['smb.replenishment.task']._new(self.environment, target, budget,
            due_at or now(self.env) + timedelta(hours=hours), key or str(uuid4()))

    def start(self, task, *, key=None):
        return self.worker_record(task)._start_run({'fixture': 'Unit stub; no actual model called', protocol.SDK_KEY: self.decision_protocol},
            key or str(uuid4()), execution_kind='stub')

    def decision(self, run, action, count='0', arrival=None):
        return {'task_ref': run.task_id.public_id, 'facts_hash': run.facts_hash, 'action': action,
            'quantity': count, 'arrival_ref': arrival.public_id if arrival else None,
            'summary': 'Unit stub decision; no model or external supplier is called.',
            'evidence_refs': [run.task_id.public_id, run.task_id.environment_id.public_id]}

    def trace_decision(self, run, decision, *, calls=1, input_tokens=100, output_tokens=20, tool_name='ReplenishmentDecision'):
        for name in ('read_replenishment_inventory', 'read_replenishment_policy'):
            run._log('tool.end', {'result': {'name': name, 'content': json.dumps(run.facts),
                'tool_call_id': 'unit-' + name}}, str(uuid4()))
        for index in range(calls):
            call = run._reserve(str(uuid4()))
            call._settle(input_tokens, output_tokens, 'unit-fixture-' + uuid4().hex)
            run._log('model.input', {'call_ref': call.public_id, 'messages': [[{
                'role': 'human', 'content': 'Explicit unit fixture, not a model execution.'}]]}, str(uuid4()))
            choices = [{'name': tool_name, 'args': decision}] if index == calls - 1 else []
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
