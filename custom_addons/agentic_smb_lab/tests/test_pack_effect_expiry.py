"""The expiry job of the effect requests of tool packs.

An effect request that waits for the owner for more than 24 hours must end as ``expired`` even when nobody calls the server
again. The job applies the rule that ``_lapsed`` already applies when someone approves or authorizes, to every request at once.
A request that is already sent, or already decided, is never touched."""

from datetime import timedelta
from unittest import mock
from uuid import uuid4

from odoo.addons.agentic_smb.models.control_record import ControlError, now
from odoo.addons.agentic_smb.tests.pack_settings import set_live_effects
from .test_pack_effects import EffectFixture


class PackEffectExpiryTest(EffectFixture):
    def lapse(self, effect, minutes=1):
        effect.sudo()._set({'expires_at': now(self.env) - timedelta(minutes=minutes)})

    def expire(self):
        return self.env['smb.pack.effect'].sudo()._expire_lapsed()

    def dispatched(self):
        effect, _budget, _delegation = self.approved()
        self.authorize(effect)
        return effect

    def test_pending_and_approved_requests_past_their_time_expire_and_leave_an_event(self):
        pending = self.proposed()
        approved, _budget, _delegation = self.approved()
        revisions = {effect.id: effect.revision for effect in (pending, approved)}
        for effect in (pending, approved):
            self.lapse(effect)
        self.assertEqual(self.expire(), 2)
        for effect in (pending, approved):
            with self.subTest(effect=effect.public_id):
                effect.invalidate_recordset()
                self.assertEqual((effect.status, effect.revision), ('expired', revisions[effect.id] + 1))
                events = self.events('pack.effect.expired', effect)
                self.assertEqual((len(events), events.actor_id.id), (1, self.env.uid))

    def test_requests_that_have_not_lapsed_or_are_in_another_state_are_left_alone(self):
        fresh = self.proposed()
        declined = self.proposed()
        declined.with_user(self.manager)._decline('Not needed.', str(uuid4()))
        sent = self.dispatched()
        unknown = self.dispatched()
        unknown.with_user(self.executor)._unknown()
        confirmed = self.dispatched()
        self.receive(confirmed)
        before = {effect.id: (effect.status, effect.revision) for effect in (fresh, declined, sent, unknown, confirmed)}
        for effect in (declined, sent, unknown, confirmed):
            self.lapse(effect)  # past their time, but already decided or sent: the job must not touch them
        self.assertEqual(self.expire(), 0)
        for effect in (fresh, declined, sent, unknown, confirmed):
            effect.invalidate_recordset()
            self.assertEqual((effect.status, effect.revision), before[effect.id])
            self.assertFalse(self.events('pack.effect.expired', effect))
        self.assertEqual({effect.status for effect in (fresh, declined, sent, unknown, confirmed)},
                         {'pending', 'declined', 'dispatched', 'unknown', 'confirmed'})

    def test_a_second_run_changes_nothing(self):
        effect = self.proposed()
        self.lapse(effect)
        self.assertEqual(self.expire(), 1)
        revision = effect.revision
        self.assertEqual(self.expire(), 0)
        effect.invalidate_recordset()
        self.assertEqual((effect.status, effect.revision, len(self.events('pack.effect.expired', effect))), ('expired', revision, 1))

    def test_the_job_does_not_depend_on_the_live_switch(self):
        effect = self.proposed()
        self.lapse(effect)
        set_live_effects(self.env, False)
        self.assertEqual(self.expire(), 1)
        self.assertEqual(effect.status, 'expired')

    def test_one_request_that_fails_does_not_stop_the_others(self):
        first, second = self.proposed(), self.proposed()
        for effect in (first, second):
            self.lapse(effect)
        model = type(self.effects())
        original = model._move

        def failing(record, event, **values):
            if record.id == first.id:
                raise ControlError('effect_transition_invalid')
            return original(record, event, **values)

        with mock.patch.object(model, '_move', failing), self.assertLogs('odoo.addons.agentic_smb.models.pack_effect', 'WARNING') as logs:
            self.assertEqual(self.expire(), 1)
        first.invalidate_recordset()
        second.invalidate_recordset()
        self.assertEqual((first.status, second.status), ('pending', 'expired'))
        self.assertIn(first.public_id, '\n'.join(logs.output))
        self.assertFalse(self.events('pack.effect.expired', first))
        self.assertEqual(self.expire(), 1)  # the next run takes up the one that failed
        first.invalidate_recordset()
        self.assertEqual(first.status, 'expired')

    def test_a_request_that_was_sent_between_listing_and_locking_is_not_expired(self):
        effect = self.dispatched()
        self.lapse(effect)
        self.effects().browse(effect.id)._set({'status': 'approved'})  # the job lists it as a request that waits and has lapsed
        model = type(self.effects())
        original = model._lock

        def sent_first(record):
            if record.id == effect.id:
                record._set({'status': 'dispatched'})  # what a concurrent authorization commits before the job gets the lock
            return original(record)

        with mock.patch.object(model, '_lock', sent_first):
            self.assertEqual(self.expire(), 0)
        effect.invalidate_recordset()
        self.assertEqual(effect.status, 'dispatched')
        self.assertFalse(self.events('pack.effect.expired', effect))

    def test_an_expired_request_is_not_approved_or_authorized_afterwards(self):
        effect = self.proposed()
        _budget, delegation = self.grant()
        self.lapse(effect)
        self.expire()
        self.refused('effect_transition_invalid', self.approve, effect, delegation)
        ticket = self.authorize(effect)
        self.assertEqual((ticket['status'], ticket['send_allowed']), ('expired', False))

    def test_the_scheduled_job_runs_the_method_every_quarter_of_an_hour(self):
        cron = self.env.ref('agentic_smb.cron_expire_pack_effects').sudo()  # a store user cannot read scheduled actions; the job runs as OdooBot
        self.assertEqual((cron.model_id.model, cron.code.strip(), cron.active, cron.interval_number, cron.interval_type, cron.user_id.id),
                         ('smb.pack.effect', 'model._expire_lapsed()', True, 15, 'minutes', self.env.ref('base.user_root').id))
        effect = self.proposed()
        self.lapse(effect)
        # The scheduler runs this server action as the job's user in its own committed transaction, which would not see (and
        # would not roll back) the data of a test. The server action is the job's whole body, so it is run here instead.
        cron.ir_actions_server_id.with_user(cron.user_id).run()
        effect.invalidate_recordset()
        self.assertEqual(effect.status, 'expired')
