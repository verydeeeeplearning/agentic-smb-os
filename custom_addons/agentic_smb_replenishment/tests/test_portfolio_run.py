"""Portfolio allocation over native stock; every model message is an explicit unit stub."""

from datetime import timedelta
import json
from uuid import uuid4

from odoo.exceptions import AccessError
from odoo.addons.agentic_smb.api import decision_protocol as protocol

from odoo.addons.agentic_smb.api.records import ControlError, digest, now

from ..models.monitor import PORTFOLIO_RETRY_SECONDS
from .common import ReplenishmentCommon
from .test_portfolio_budget import SharedBudgetFixture
from .test_supply_options import SupplyFixture

RUN = 'smb.replenishment.portfolio.run'
TASK = 'smb.replenishment.task'
TOOLS = ('read_portfolio_shortages', 'read_portfolio_suppliers')


class PortfolioFixture(SharedBudgetFixture, SupplyFixture):
    def portfolio_monitor(self, lines=None, *, shared='20000', limit=60000, max_tasks=10, key=None):
        return self.owner_env()['smb.replenishment.monitor']._create_monitor(
            'Unit portfolio monitor', lines or [self.policy()], 1, max_tasks, self.worker, key or str(uuid4()),
            shared_budget_minor=shared, portfolio_cost_limit_micro=limit)

    def three(self, **kwargs):
        """Three products that each need 10 units at 1000 KRW, watched by one portfolio monitor."""
        second = self.second_environment(2, 'Unit portfolio B')
        third = self.second_environment(2, 'Unit portfolio C')
        monitor = self.portfolio_monitor([self.policy(), self.policy(second), self.policy(third)], **kwargs)
        monitor._enable()
        self.scan(monitor)
        return monitor, [line.public_id for line in monitor.line_ids.sorted('id')], (self.environment, second, third)

    def add_option(self, environment, supplier=None, price='800', days=3):
        supplier = supplier or self.alt_supplier()
        self.owner_env()['smb.replenishment.supplier.option']._add_candidate(
            environment, supplier, price, days, str(uuid4()))
        return supplier

    def add_notice(self, environment, supplier, kind, days=None):
        return self.owner_env()['smb.replenishment.supply.notice']._record(
            environment, supplier, kind, days, 'virtual-supply-' + uuid4().hex, str(uuid4()))

    def start_portfolio(self, monitor, *, key=None):
        return self.worker_record(monitor)._portfolio_start(
            {'fixture': 'Unit stub; no actual model called', protocol.SDK_KEY: self.decision_protocol},
            key or str(uuid4()), execution_kind='stub')

    def order_line(self, ref, supplier=None, *, qty='10', priority=1):
        return {'line_ref': ref, 'action': 'order', 'quantity': qty,
                'supplier_id': supplier if supplier is not None else self.supplier.id,
                'priority': priority, 'hold_reason': None}

    def hold_line(self, ref, reason='budget_limited'):
        return {'line_ref': ref, 'action': 'hold', 'quantity': '0', 'supplier_id': None,
                'priority': None, 'hold_reason': reason}

    def decide(self, run, *lines, summary='Unit stub portfolio decision; no model or supplier is called.'):
        return {'monitor_ref': run.monitor_id.public_id, 'facts_hash': run.facts_hash, 'lines': list(lines),
                'summary': summary, 'evidence_refs': [run.monitor_id.public_id]}

    def trace_portfolio(self, run, decision, *, calls=1, input_tokens=100, output_tokens=20, tool_name='PortfolioDecision'):
        for name in TOOLS:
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

    def apply(self, run, decision, **usage):
        self.trace_portfolio(run, decision, **usage)
        return run._apply(decision)

    def outsider_record(self, record):
        return record.with_user(self.outsider).with_context(allowed_company_ids=[self.virtual_company.id])

    def tasks(self, monitor):
        return self.native[TASK].search([('monitor_line_id.monitor_id', '=', monitor.id)], order='id')

    def line_of(self, monitor, ref):
        return monitor.line_ids.filtered(lambda line: line.public_id == ref)

    def assert_nothing_created(self, monitor, run):
        self.assertFalse(self.tasks(monitor))
        self.assertFalse(self.holds(monitor))
        self.assertFalse(run.effect_receipt)
        self.assertEqual(run.status, 'running')


class TestPortfolioDecisionProtocol(PortfolioFixture, ReplenishmentCommon):
    decision_protocol = protocol.CURRENT

    def test_new_portfolio_combines_and_recovers_the_received_model_choice(self):
        monitor, refs, _environments = self.three()
        with self.assertRaises(ControlError) as caught:
            self.worker_record(monitor)._portfolio_start({}, str(uuid4()), execution_kind='stub')
        self.assertEqual(caught.exception.code, 'decision_protocol_unsupported')
        run = self.start_portfolio(monitor)
        self.assertEqual(run.decision_protocol, protocol.CURRENT)
        decision = self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2), self.hold_line(refs[2]))
        choice = {name: decision[name] for name in ('lines', 'summary')}
        self.trace_portfolio(run, choice, tool_name='PortfolioChoice')
        with self.assertRaises(ControlError):
            run._apply(decision)
        receipt = run._apply(choice)
        self.assertEqual(run._apply(choice), receipt)
        self.assertEqual(run.result, decision)
        run._recover()
        self.assertEqual(run.status, 'verified')


class TestPortfolioRegistration(PortfolioFixture, ReplenishmentCommon):
    def test_portfolio_is_off_unless_a_model_budget_is_registered(self):
        monitor = self.monitor()
        self.assertEqual(monitor.portfolio_cost_limit_micro, 0)
        self.assertEqual(monitor._as_payload()['portfolio'], {
            'enabled': False, 'cost_limit_micro': 0, 'used_or_held_micro': 0, 'pending_lines': 0, 'active_run_ref': None})

    def test_registered_limit_is_stored_and_visible(self):
        monitor = self.portfolio_monitor(limit=60000)
        self.assertEqual(monitor.portfolio_cost_limit_micro, 60000)
        self.assertEqual(monitor._as_payload()['portfolio'], {
            'enabled': True, 'cost_limit_micro': 60000, 'used_or_held_micro': 0, 'pending_lines': 0, 'active_run_ref': None})

    def test_portfolio_needs_a_shared_budget_and_a_bounded_limit(self):
        for shared, limit in (('0', 60000), ('20000', -1), ('20000', True), ('20000', '60000'),
                              ('20000', 1000001), ('20000', 1.5)):
            with self.assertRaises(ControlError):
                self.portfolio_monitor(shared=shared, limit=limit)
        self.assertFalse(self.owner_env()['smb.replenishment.monitor'].search([('store_id', '=', self.store.id)]))

    def test_limit_is_part_of_the_idempotent_registration(self):
        key = str(uuid4())
        monitor = self.portfolio_monitor(key=key)
        self.assertEqual(self.portfolio_monitor(key=key), monitor)
        with self.assertRaises(ControlError) as caught:
            self.portfolio_monitor(key=key, limit=70000)
        self.assertEqual(caught.exception.code, 'idempotency_conflict')

    def test_registered_limit_cannot_be_edited(self):
        monitor = self.portfolio_monitor()
        with self.assertRaises(AccessError):
            monitor.write({'portfolio_cost_limit_micro': 1000000})


class TestPortfolioScan(PortfolioFixture, ReplenishmentCommon):
    def test_shortage_lines_wait_for_a_decision_without_tasks_or_holds(self):
        monitor, refs, _ = self.three()
        payload = monitor._as_payload()
        states = {item['line_ref']: item['state'] for item in payload['products']}
        self.assertEqual(states, {ref: 'awaiting_portfolio' for ref in refs})
        self.assertFalse(self.tasks(monitor))
        self.assertFalse(self.holds(monitor))
        self.assertEqual(payload['created_tasks'], 0)
        self.assertEqual(payload['portfolio']['pending_lines'], 3)

    def test_healthy_product_is_not_pending(self):
        healthy = self.second_environment(8, 'Unit portfolio healthy')
        monitor = self.portfolio_monitor([self.policy(), self.policy(healthy)])
        monitor._enable()
        self.scan(monitor)
        states = {line.environment_id: line.state for line in monitor.line_ids}
        self.assertEqual(states[self.environment], 'awaiting_portfolio')
        self.assertEqual(states[healthy], 'healthy')
        self.assertEqual(monitor._as_payload()['portfolio']['pending_lines'], 1)

    def test_goods_kept_for_a_waiting_delivery_make_the_line_need_the_free_quantity(self):
        environment = self.second_environment(8, 'Unit portfolio product with a waiting delivery')
        self.reserved_delivery(environment, 6)  # 8 on hand, 2 free
        monitor = self.portfolio_monitor([self.policy(environment, reorder='3', target='12')])
        monitor._enable()
        self.scan(monitor)
        (item,) = self.worker_record(monitor)._portfolio_facts()['lines']
        self.assertEqual((item['inventory']['onhand'], item['inventory']['free'], item['needed_qty']), (8, 2, 10))

    def test_task_limit_is_checked_before_waiting_for_a_decision(self):
        monitor, refs, _ = self.three(max_tasks=1, shared='30000')
        run = self.start_portfolio(monitor)
        self.assertEqual(run.facts['order_slots'], 1)
        self.apply(run, self.decide(run, self.order_line(refs[0]), self.hold_line(refs[1], 'task_limit'),
                                    self.hold_line(refs[2], 'task_limit')))
        states = {item['line_ref']: item['state'] for item in self.scan(monitor)['products']}
        self.assertEqual((states[refs[1]], states[refs[2]]), ('limit_reached', 'limit_reached'))
        self.assertEqual(len(self.tasks(monitor)), 1)


class TestPortfolioStart(PortfolioFixture, ReplenishmentCommon):
    def test_start_freezes_the_pending_facts_the_model_decides_on(self):
        alternative = self.add_option(self.environment)
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        facts = run.facts
        self.assertEqual((run.status, run.execution_kind, run.facts_hash), ('running', 'stub', digest(facts)))
        self.assertEqual([item['line_ref'] for item in facts['lines']], refs)
        self.assertEqual(facts['shared_budget']['remaining_minor'], '20000')
        self.assertEqual(facts['order_slots'], 10)
        first = facts['lines'][0]
        self.assertEqual((first['needed_qty'], first['line_cap_minor']), (10, '20000'))
        self.assertEqual([c['supplier_id'] for c in first['candidates']], [self.supplier.id, alternative.id])
        self.assertEqual(first['candidates'][1]['unit_price_minor'], '800')
        self.assertTrue(all(c['selectable'] for c in first['candidates']))
        self.assertEqual(facts['boundary']['mode'], 'virtual_erp')

    def test_start_replays_for_the_same_key_and_blocks_a_second_running_run(self):
        monitor, _, _ = self.three()
        key = str(uuid4())
        run = self.start_portfolio(monitor, key=key)
        self.assertEqual(self.start_portfolio(monitor, key=key), run)
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_run_in_progress')
        self.assertEqual(self.native[RUN].search_count([('monitor_id', '=', monitor.id)]), 1)

    def test_start_needs_pending_lines(self):
        healthy = self.second_environment(8, 'Unit portfolio healthy')
        monitor = self.portfolio_monitor([self.policy(healthy)])
        monitor._enable()
        self.scan(monitor)
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_not_due')

    def test_start_needs_the_portfolio_policy(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_not_enabled')

    def test_start_needs_an_enabled_monitor_and_its_assigned_worker(self):
        monitor, _, _ = self.three()
        with self.assertRaises((ControlError, AccessError)):
            self.outsider_record(monitor)._portfolio_start({'fixture': 'x'}, str(uuid4()), execution_kind='stub')
        monitor._disable()
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'monitor_authorization_revoked')

    def test_unresolved_model_usage_blocks_the_next_run(self):
        monitor, _, _ = self.three()
        run = self.start_portfolio(monitor)
        call = run._reserve(str(uuid4()))
        call._unknown()
        run._finish('failed', {'error_type': 'Unit'})
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'model_usage_unresolved')

    def test_model_cost_limit_is_enforced_per_monitor(self):
        monitor, _, _ = self.three(limit=1)
        run = self.start_portfolio(monitor)
        with self.assertRaises(ControlError) as caught:
            run._reserve(str(uuid4()))
        self.assertEqual(caught.exception.code, 'model_budget_exhausted')

    def test_model_cost_is_reported_for_the_monitor(self):
        monitor, refs, _ = self.three(limit=60000)
        run = self.start_portfolio(monitor)
        self.apply(run, self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2),
                                    self.hold_line(refs[2])))
        used = monitor._as_payload()['portfolio']['used_or_held_micro']
        self.assertEqual(used, run._budget()['used_or_held_micro_usd'])
        self.assertGreater(used, 0)


class TestPortfolioApply(PortfolioFixture, ReplenishmentCommon):
    def test_valid_decision_creates_prioritized_tasks_with_reserved_budget(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(refs[0], priority=2), self.order_line(refs[1], priority=1),
                               self.hold_line(refs[2]))
        receipt = self.apply(run, decision)
        tasks = self.tasks(monitor)
        self.assertEqual(len(tasks), 2)
        by_line = {task.monitor_line_id.public_id: task for task in tasks}
        self.assertEqual((by_line[refs[1]].portfolio_priority, by_line[refs[0]].portfolio_priority), (1, 2))
        for task in tasks:
            self.assertEqual((task.portfolio_run_id, task.budget_hold_id.state, task.budget_hold_id.amount_minor),
                             (run, 'reserved', '10000'))
            self.assertEqual((task.monitor_generation, task.status), (1, 'active'))
        self.assertEqual([item['line_ref'] for item in receipt['orders']], [refs[1], refs[0]])
        self.assertEqual(receipt['holds'], [{'line_ref': refs[2], 'hold_reason': 'budget_limited'}])
        self.assertEqual(self.budget(monitor)['remaining_minor'], '0')
        held = self.line_of(monitor, refs[2])
        self.assertEqual((held.held_reason, held.generation, bool(held.current_task_id)), ('budget_limited', 0, False))
        self.assertEqual(len(self.events('portfolio.decision_applied')), 1)

    def test_next_scan_shows_the_held_line_and_never_creates_its_task(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        self.apply(run, self.decide(run, self.order_line(refs[0], priority=1), self.order_line(refs[1], priority=2),
                                    self.hold_line(refs[2])))
        payload = self.scan(monitor)
        states = {item['line_ref']: item['state'] for item in payload['products']}
        self.assertEqual(states[refs[2]], 'portfolio_held')
        self.assertEqual(states[refs[0]], 'active')
        self.assertEqual(len(self.tasks(monitor)), 2)

    def test_chosen_alternative_supplier_sets_the_task_price_and_reservation(self):
        alternative = self.add_option(self.environment, price='800')
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        self.apply(run, self.decide(run, self.order_line(refs[0], alternative.id, priority=1),
                                    self.order_line(refs[1], priority=2), self.hold_line(refs[2])))
        task = self.tasks(monitor).filtered(lambda item: item.monitor_line_id.public_id == refs[0])
        self.assertEqual((task._supplier(), task._unit_price()), (alternative.sudo(), '800'))
        self.assertEqual(task.budget_hold_id.amount_minor, '8000')
        self.assertEqual(self.budget(monitor)['remaining_minor'], '2000')
        policy = self.worker_record(task)._facts()['policy']
        self.assertEqual((policy['unit_price_minor'], policy['supplier_ref']), ('800', alternative.id))

    def test_native_order_uses_the_chosen_supplier_and_price(self):
        alternative = self.add_option(self.environment, price='800')
        monitor, refs, _ = self.three(shared='9000')
        run = self.start_portfolio(monitor)
        self.apply(run, self.decide(run, self.order_line(refs[0], alternative.id), self.hold_line(refs[1]),
                                    self.hold_line(refs[2])))
        task = self.tasks(monitor)
        _, receipt, purchase = self.order(task)
        self.assertEqual(purchase.partner_id, alternative.sudo())
        self.assertEqual(purchase.order_line.price_unit, 800)
        self.assertEqual(round(purchase.amount_total), 8000)
        self.assertTrue(task._purchase_terms_match(purchase.sudo()))
        self.assertEqual((task.budget_hold_id.state, task.budget_hold_id.amount_minor), ('committed', '8000'))

    def test_task_without_a_choice_keeps_the_environment_supplier_and_price(self):
        task = self.task()
        self.assertEqual((task._supplier(), task._unit_price()), (self.supplier, self.environment.unit_price_minor))
        policy = task._facts()['policy']
        self.assertEqual((policy['unit_price_minor'], policy['supplier_ref']), ('1000', self.supplier.id))

    def test_hold_for_a_missing_supplier_is_recorded_with_its_reason(self):
        alternative = self.add_option(self.environment)
        self.add_notice(self.environment, self.supplier, 'out_of_stock')
        self.add_notice(self.environment, alternative, 'out_of_stock')
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        self.assertFalse(any(c['selectable'] for c in run.facts['lines'][0]['candidates']))
        self.apply(run, self.decide(run, self.hold_line(refs[0], 'no_available_supplier'),
                                    self.order_line(refs[1], priority=1), self.order_line(refs[2], priority=2)))
        self.assertEqual(self.line_of(monitor, refs[0]).held_reason, 'no_available_supplier')

    def test_apply_is_idempotent_for_the_same_decision(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2), self.hold_line(refs[2]))
        first = self.apply(run, decision)
        self.assertEqual(run._apply(decision), first)
        self.assertEqual(len(self.tasks(monitor)), 2)
        self.assertEqual(len(self.holds(monitor)), 2)
        other = self.decide(run, self.order_line(refs[1]), self.order_line(refs[0], priority=2), self.hold_line(refs[2]))
        with self.assertRaises(ControlError) as caught:
            run._apply(other)
        self.assertEqual(caught.exception.code, 'idempotency_conflict')

    def assert_rejected(self, code, build, *, shared='30000'):
        monitor, refs, _ = self.three(shared=shared)
        run = self.start_portfolio(monitor)
        decision = self.decide(run, *build(refs))
        self.trace_portfolio(run, decision)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, code)
        self.assert_nothing_created(monitor, run)

    def test_allocation_above_the_shared_budget_is_rejected(self):
        self.assert_rejected('allocation_budget_exceeded', lambda r: [
            self.order_line(r[0]), self.order_line(r[1], priority=2), self.hold_line(r[2])], shared='15000')

    def test_allocation_must_order_the_whole_need(self):
        self.assert_rejected('allocation_quantity_mismatch', lambda r: [
            self.order_line(r[0], qty='9'), self.hold_line(r[1]), self.hold_line(r[2])])

    def test_allocation_must_use_a_known_selectable_supplier(self):
        self.assert_rejected('allocation_supplier_unavailable', lambda r: [
            self.order_line(r[0], 999999), self.hold_line(r[1]), self.hold_line(r[2])])

    def test_allocation_must_cover_each_line_exactly_once(self):
        self.assert_rejected('allocation_lines_mismatch', lambda r: [
            self.order_line(r[0]), self.order_line(r[0], priority=2), self.hold_line(r[2])])

    def test_allocation_priorities_must_be_one_to_n(self):
        self.assert_rejected('allocation_priority_invalid', lambda r: [
            self.order_line(r[0]), self.order_line(r[1]), self.hold_line(r[2], 'task_limit')])

    def test_allocation_cannot_hold_a_line_the_budget_can_pay_for(self):
        self.assert_rejected('allocation_hold_unjustified', lambda r: [
            self.order_line(r[0]), self.hold_line(r[1]), self.hold_line(r[2])])

    def test_task_limit_rejects_more_orders_than_free_slots(self):
        monitor, refs, _ = self.three(max_tasks=1, shared='30000')
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2), self.hold_line(refs[2], 'task_limit'))
        self.trace_portfolio(run, decision)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'allocation_task_limit')
        self.assert_nothing_created(monitor, run)

    def test_malformed_decision_and_missing_trace_are_rejected(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        good = self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2), self.hold_line(refs[2]))
        for bad in (dict(good, extra='x'), dict(good, facts_hash='0' * 64), dict(good, monitor_ref='other'),
                    dict(good, evidence_refs=[]), dict(good, summary=''), dict(good, lines='no')):
            with self.assertRaises(ControlError) as caught:
                run._apply(bad)
            self.assertEqual(caught.exception.code, 'invalid_portfolio_decision')
        with self.assertRaises(ControlError) as caught:
            run._apply(good)
        self.assertIn(caught.exception.code, ('tool_evidence_missing', 'portfolio_decision_not_received'))
        self.assert_nothing_created(monitor, run)

    def test_changed_facts_make_a_late_decision_stale(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2), self.hold_line(refs[2]))
        self.trace_portfolio(run, decision)
        self.set_native_quantity(1)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'portfolio_facts_changed')
        self.assert_nothing_created(monitor, run)

    def test_revoked_or_paused_monitor_stops_the_decision(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2), self.hold_line(refs[2]))
        self.trace_portfolio(run, decision)
        monitor._disable()
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'monitor_authorization_revoked')
        self.assert_nothing_created(monitor, run)

    def test_other_workers_cannot_read_or_drive_a_run(self):
        monitor, _, _ = self.three()
        run = self.start_portfolio(monitor)
        with self.assertRaises((ControlError, AccessError)):
            self.outsider_record(run)._owned()


class TestPortfolioLifecycle(PortfolioFixture, ReplenishmentCommon):
    def applied(self, **kwargs):
        monitor, refs, _ = self.three(**kwargs)
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2), self.hold_line(refs[2]))
        self.apply(run, decision)
        return monitor, refs, run, decision

    def test_finish_verifies_the_applied_effect_once(self):
        monitor, _, run, decision = self.applied()
        run._finish('verified', decision)
        self.assertEqual(run.status, 'verified')
        self.assertEqual(run._finish('verified', decision), run)

    def test_monitor_shows_the_running_decision_until_it_finishes(self):
        monitor, _, run, decision = self.applied()
        self.assertEqual(monitor._as_payload()['portfolio']['active_run_ref'], run.public_id)
        run._finish('verified', decision)
        self.assertIsNone(monitor._as_payload()['portfolio']['active_run_ref'])
        self.assertEqual(monitor.portfolio_run_ids, run)

    def test_failed_finish_after_a_committed_effect_requires_recovery(self):
        monitor, _, run, _ = self.applied()
        with self.assertRaises(ControlError) as caught:
            run._finish('failed', {'error_type': 'Unit'})
        self.assertEqual(caught.exception.code, 'committed_effect_requires_recovery')

    def test_recover_completes_a_committed_decision_without_new_effects(self):
        monitor, _, run, _ = self.applied()
        before = (len(self.tasks(monitor)), len(self.holds(monitor)))
        run._recover()
        self.assertEqual(run.status, 'verified')
        self.assertEqual((len(self.tasks(monitor)), len(self.holds(monitor))), before)
        self.assertEqual(run._as_payload()['effect_receipt']['orders'][0]['priority'], 1)

    def test_unchanged_held_facts_do_not_start_another_run(self):
        monitor, refs, run, decision = self.applied()
        run._finish('verified', decision)
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_decision_not_due')

    def test_a_failed_decision_on_unchanged_facts_waits_before_the_next_attempt(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        run._finish('failed', {'code': 'model_input_limit'})
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_decision_not_due')
        self.assertEqual(self.native[RUN].search_count([('monitor_id', '=', monitor.id)]), 1)

    def test_the_failed_decision_is_tried_again_after_the_wait(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        run._finish('failed', {'code': 'model_input_limit'})
        run._set({'finished_at': now(self.env) - timedelta(seconds=PORTFOLIO_RETRY_SECONDS + 1)})
        second = self.start_portfolio(monitor)
        self.assertNotEqual(second, run)
        self.assertEqual(second.status, 'running')

    def test_changed_facts_are_not_delayed_by_an_earlier_failure(self):
        monitor, refs, environments = self.three()
        run = self.start_portfolio(monitor)
        run._finish('failed', {'code': 'model_input_limit'})
        self.add_option(environments[0])
        second = self.start_portfolio(monitor)
        self.assertNotEqual(second, run)

    def test_the_run_profile_leaves_room_for_one_correction_round(self):
        monitor, refs, _ = self.three()
        profile = self.start_portfolio(monitor).profile
        self.assertEqual((profile['version'], profile['max_input_tokens'], profile['max_calls']), ('portfolio-luna-2', 16000, 4))

    def test_released_budget_makes_the_held_line_due_again(self):
        monitor, refs, run, decision = self.applied()
        run._finish('verified', decision)
        self.tasks(monitor)[0].with_user(self.owner).action_cancel()
        self.scan(monitor)
        second = self.start_portfolio(monitor)
        self.assertNotEqual(second, run)
        self.assertEqual([item['line_ref'] for item in second.facts['lines']], [refs[2]])
        self.assertEqual(second.facts['shared_budget']['remaining_minor'], '10000')

    def test_new_supply_notice_makes_the_held_line_due_again(self):
        monitor, refs, run, decision = self.applied()
        run._finish('verified', decision)
        held_environment = self.line_of(monitor, refs[2]).environment_id
        self.add_notice(held_environment, held_environment.supplier_id, 'delayed', 2)
        second = self.start_portfolio(monitor)
        candidate = second.facts['lines'][0]['candidates'][0]
        self.assertEqual((candidate['status'], candidate['selectable']), ('delayed', False))

    def test_held_line_keeps_its_reason_until_a_new_decision_orders_it(self):
        monitor, refs, run, decision = self.applied()
        run._finish('verified', decision)
        self.tasks(monitor)[0].with_user(self.owner).action_cancel()
        self.scan(monitor)
        second = self.start_portfolio(monitor)
        self.apply(second, self.decide(second, self.order_line(refs[2])))
        line = self.line_of(monitor, refs[2])
        self.assertFalse(line.held_reason)
        self.assertEqual(line.generation, 1)
        self.assertTrue(line.current_task_id)
