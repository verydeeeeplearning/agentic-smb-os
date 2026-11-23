"""Received model choices, fixed server context and recovered native effects."""

from uuid import uuid4

from odoo.addons.agentic_smb.api import decision_protocol as protocol
from odoo.addons.agentic_smb.api.records import ControlError

from .common import ReplenishmentCommon


class TestDecisionProtocol(ReplenishmentCommon):
    decision_protocol = protocol.CURRENT

    def test_missing_worker_capability_keeps_the_task_available(self):
        task = self.task()
        with self.assertRaises(ControlError) as caught:
            self.worker_record(task)._start_run({'fixture': 'legacy worker'}, str(uuid4()))
        self.assertEqual(caught.exception.code, 'decision_protocol_unsupported')
        self.assertEqual(task.status, 'active')
        self.assertFalse(task.run_ids)

    def test_model_cannot_supply_server_context_or_use_the_old_tool_name(self):
        run = self.start(self.task())
        choice = {'action': 'order', 'quantity': '10', 'arrival_ref': None, 'summary': '실제 재고가 목표보다 열 개 부족합니다.'}
        self.trace_decision(run, choice)
        for payload, code in ((dict(choice, task_ref=run.task_id.public_id), 'invalid_replenishment_decision'),
                              (choice, 'replenishment_decision_not_received')):
            with self.subTest(code=code), self.assertRaises(ControlError) as caught:
                run._apply(payload)
            self.assertEqual(caught.exception.code, code)
        self.assertFalse(run.effect_receipt)

    def test_apply_and_recovery_preserve_the_full_server_result(self):
        run = self.start(self.task())
        self.assertEqual(run.decision_protocol, protocol.CURRENT)
        with self.assertRaises(ControlError):
            run._set({'decision_protocol': protocol.LEGACY})
        choice = {'action': 'order', 'quantity': '10', 'arrival_ref': None, 'summary': '열 개를 발주합니다.'}
        self.trace_decision(run, choice, tool_name='ReplenishmentChoice')
        receipt = run._apply(choice)
        self.assertEqual(run._apply(choice), receipt)
        self.assertEqual(run.result, dict(choice, task_ref=run.task_id.public_id, facts_hash=run.facts_hash,
                                          evidence_refs=[run.task_id.public_id, run.task_id.environment_id.public_id]))
        other = dict(choice, summary='다른 제안입니다.')
        self.trace_decision(run, other, tool_name='ReplenishmentChoice')
        with self.assertRaises(ControlError) as caught:
            run._finish('verified', other)
        self.assertEqual(caught.exception.code, 'decision_result_mismatch')
        run._recover()
        self.assertEqual(run.status, 'verified')
        self.assertEqual(run._finish('verified', choice), run)
        self.assertEqual(run.result['task_ref'], run.task_id.public_id)
