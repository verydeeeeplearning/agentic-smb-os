# Q2. Decision, approval, delegation, expiry and notification machinery today, and what the decision inbox needs

Status: complete (all 6 sections).

Summary: two approval models exist (`smb.pack.effect` in core, `smb.replenishment.approval` in replenishment), each with its own state table, 24 h window, 15-minute expiry cron, decision wizard and list/form screen. Nothing notifies anyone; core does not even depend on `mail`. `smb.delegation` is a scope grant to the system, not a substitute decider; replenishment lets only the goal owner decide, and there is no amount threshold or day-scoped limit. The recommended build (judgment, section 5) is an Owl inbox over a registered-source read API (no SQL view, no merged card), a separate notice model that holds reminder/expiry flags and `mail.activity` (in a module that depends on `mail`), one reconcile cron plus `ir.cron._trigger`, re-ask through `monitor.line._reopen`, and new control records for opt-in delegates and scoped thresholds, all enforced on the server and in the purchase `write`/`create` guard.

Scope: read-only code reading of `C:\Users\aquap\Desktop\odoo` on 2026-11-20 (branch `codex/smb-os-foundation-20261106`). Paths are relative to the repo root. Nothing was run. Everything in section 5 marked "(judgment)" is a recommendation, not a fact.

## Sections

1. Inventory of approval-like models (core and replenishment)
2. Delegation and decision limits today
3. Notifications today
4. Card field sources per approval model
5. Gaps and recommendation (judgment)
6. Tests and fixtures

---

## 1. Inventory of approval-like models

There are exactly two money/effect approval models. Both inherit `smb.control.record`, so the generic rules below apply to both.

### 1.0 Shared base: `smb.control.record`

- `create`, `write`, `unlink` all raise `AccessError` (`custom_addons/agentic_smb/models/control_record.py:137-145`). Records are made only by `_make` (sudo create, `control_record.py:147-151`) and changed only by `_set` (sudo write, `control_record.py:153-154`).
- `_scope(active)` = ACL read check + store read check + caller must be a store member and in the company (`control_record.py:156-164`).
- `_lock()` = `SELECT ... FOR UPDATE` on the row (`control_record.py:166-170`).
- `_event(kind, payload)` writes an immutable `smb.control.event` row with actor, request id, time (`control_record.py:172-182`; model `custom_addons/agentic_smb/models/control_event.py:4-21`; `_set` raises at `control_event.py:20-21`). This is the audit log for every decision below.
- `role(env, name)` checks `agentic_smb.group_smb_<name>` or a full group xmlid, else `ControlError('role_forbidden', 403)` (`control_record.py:69-72`).
- `@atomic` wraps a method in a savepoint (`control_record.py:90-102`).
- Access rows (Odoo 20 `ir.access` CSV with a domain column, header at `custom_addons/agentic_smb/security/ir.access.csv:1`): read for `group_smb_user`, plus two group-less domain rows limiting to `company_ids` and to stores where the user is a member. For the effect request: `ir.access.csv:183-185`; for the replenishment approval: `custom_addons/agentic_smb_replenishment/security/ir.access.csv:44-46`.

### 1.1 Core: `smb.pack.effect` (tool-pack external effect, "승인 요청")

File: `custom_addons/agentic_smb/models/pack_effect.py`.

| Item | Fact |
|---|---|
| What it is | One verified draft of a tool pack that may be sent outside the database (`pack_effect.py:1-11`, model at `:54-58`). Opened automatically when a pack run finishes `verified` and live effects are on (`custom_addons/agentic_smb/models/pack_runtime.py:320-323`), or by a manager via `_propose` (`pack_effect.py:201-214`). One request per draft (`pack_effect.py:94`). |
| Live switch | `ir.config_parameter` `agentic_smb.live_effects` must be exactly `1` (`pack_effect.py:30`, `:38-45`). |
| Fields relevant to a card | `counterparty_ref`, `amount_minor`, `currency`, `payload` (JSON), `status`, `proposed_at`, `expires_at`, `delegation_id`, `budget_id`, `decided_by_id`, `decided_at`, `decision_reason`, receipts (`pack_effect.py:60-88`); computed display fields `amount_display`, `message_text`, `headline` (`pack_effect.py:90-101`, pure helpers in `custom_addons/agentic_smb/pack_effect_view.py:20-70`). |
| States | `pending, approved, declined, withdrawn, expired, dispatched, unknown, confirmed, rejected` with Korean labels (`custom_addons/agentic_smb/pack_effect_states.py:11-19`). |
| Transitions | `pending -> approve/decline/withdraw/expire`; `approved -> authorize/withdraw/expire`; `dispatched -> lose/confirm/refuse`; `unknown -> confirm/refuse`; others terminal (`pack_effect_states.py:22-30`). Every status change goes through `_move` (`pack_effect.py:133-139`). |
| Expiry window | Fixed `EXPIRY = 24h` from `proposed_at` (`pack_effect.py:31`, `:196-197`). Both `pending` and `approved` expire (`WAITING`, `pack_effect.py:32`). |
| Expiry paths | Inline: `_lapsed()` inside `_approve` and `_authorize` (`pack_effect.py:145-151`, `:224-225`, `:292-293`). Note: a late `_approve` does not raise; it stores `expired` and returns the record, and the wizard shows a warning instead of an error so the expiry is not rolled back (`custom_addons/agentic_smb/models/pack_effect_wizard.py:80-84`). Batch: `_expire_lapsed()` -> per-record `_expire_one()` with lock and re-check, failures logged and skipped (`pack_effect.py:153-172`). |
| Cron | `cron_expire_pack_effects`, `model._expire_lapsed()`, every 15 minutes, as `base.user_root`, `noupdate` (`custom_addons/agentic_smb/data/pack_effect_cron.xml:2-13`). |
| Who may act | Approve: `role(manager)` + `_scope(active=True)` + a delegation of the same store that passes `_usable_for` + budget room (`pack_effect.py:218-240`). Decline / withdraw: `role(manager)` + `_scope(active=True)` + reason 1-256 chars (`pack_effect.py:242-260`, `:48-51`). Any store manager may decide; there is no single named decider. Executor-only paths: `_authorize`, `_unknown`, `_receive` (`role(executor)`, `pack_effect.py:284-364`). |
| Idempotency | Wizard keeps one `request_key` per dialog (`pack_effect_wizard.py:27-31`). `_approve` returns early if already approved with the same delegation (`pack_effect.py:226-227`); `_close` returns early if same target and same reason (`pack_effect.py:248-249`). |
| Events | `pack.effect.proposed` (`pack_effect.py:198`), `.approved` (`:239`), `.declined` / `.withdrawn` (`:251`), `.expired` (`:149`), `.dispatch_authorized` (`:312`), `.unknown` (`:324`), `.confirmed` / `.rejected` (`:363`), `.conflicting_receipt` (`:352`). Prefix and payload built in `_record` (`pack_effect.py:141-143`). |
| Wizards | `smb.pack.effect.decision` (approve / decline / withdraw in one TransientModel, `pack_effect_wizard.py:41-84`); `smb.pack.effect.grant` (make budget + delegation, then reopen the approve wizard, `pack_effect_wizard.py:87-120`); shared mixin `smb.pack.effect.wizard` turns `ControlError` into a Korean `UserError` (`pack_effect_wizard.py:23-38`). Openers `_open_decision`, `action_open_*` (`pack_effect.py:105-129`). Wizard ACL: manager only (`custom_addons/agentic_smb/security/ir.access.csv:84-85`). |
| Error wording | `custom_addons/agentic_smb/pack_effect_messages.py:10-44` (16 codes, `NOT_SHOWN` set, `EXPIRED` sentence). |
| Views / menu | List, form (header buttons for `group_smb_manager`, hidden by status), search (default filter pending), decision and grant wizard forms, action with `search_default_pending`, menu '승인 요청' under the app root, sequence 15 (`custom_addons/agentic_smb/views/smb_pack_effect_views.xml:3-194`). |
| HTTP routes | `/smb/v1/packs/effects/<ref>/<read|approve|decline|withdraw>` (bearer, manager, `custom_addons/agentic_smb/controllers/pack_effects.py:48-66`); store budget / delegation route (`pack_effects.py:17-35`); executor route (`pack_effects.py:68-...`). |
| Content today | Only one send handler exists: `send_settlement_note`, counterparty `settlement-mailbox`, `amount_minor` always `'0'` (`custom_addons/agentic_smb/models/pack_handlers.py:72`, `:152-158`). So no effect request with a real amount is produced in the product today. |

### 1.2 Replenishment: `smb.replenishment.approval` ("발주 승인")

File: `custom_addons/agentic_smb_replenishment/models/approval.py`.

| Item | Fact |
|---|---|
| What it is | Owner approval of the draft purchase of a customer replenishment goal (`approval.py:1-9`, model `:48-71`). Opened inside `_create_purchase` when the environment has `approval_required` (`custom_addons/agentic_smb_replenishment/models/replenishment.py:538-565`); one per goal and per purchase (`approval.py:70-71`). |
| Fields | `task_id`, `purchase_id`, `supplier_id`, `product_name`, `quantity`, `unit_price_minor`, `amount_minor`, `status`, `expires_at`, `reason`, `decided_by_id`, `decided_at`, `confirmed_at` (`approval.py:55-68`). Only `status, reason, decided_by_id, decided_at, confirmed_at` are settable, and only to a state allowed by the table (`approval.py:28`, `:75-80`). |
| States | `pending, approved, confirmed, declined, withdrawn, expired` (`custom_addons/agentic_smb_replenishment/approval_states.py:11-18`). |
| Transitions | `pending -> approve/decline/withdraw/expire`; `approved -> confirm`; others terminal (`approval_states.py:21-27`). `approved` is transient: `_approve` moves `approve` then `confirm` in one transaction (`approval.py:143-149`). |
| Expiry window | `min(now + APPROVAL_WINDOW_HOURS, task.due_at)` (`approval.py:103-108`), `APPROVAL_WINDOW_HOURS = 24` (`replenishment.py:21`). A customer goal deadline must exceed 24 h (`replenishment.py:69`, `:216`, `:325-327`). |
| Expiry paths | Batch only: `_expire_due()` -> `_expire_one()` locks goal then request, re-checks, `_close('expire', EXPIRED_REASON)`, `_end_goal()` (`approval.py:191-215`; reason text `approval.py:30`). A late `_approve` raises `approval_expired` and changes nothing (`approval.py:134-135`), unlike the core model. |
| Cron | `approval_expiry_cron`, `model._expire_due()`, every 15 minutes, as `base.user_root`, `noupdate` (`custom_addons/agentic_smb_replenishment/data/approval_cron.xml:2-13`). |
| Who may act | `_decider()`: `role(manager)` + `_scope(active=True)` + `task.owner_id == env.user`, else `replenishment_owner_required` (`approval.py:114-123`). So only the goal owner decides. `_approve` re-checks the goal (`_guard`: owner still authorized, goal alive, deadline, `replenishment.py:350-359`), the monitor (`_effect_scope` -> `_effect_guard`, monitor must be enabled, `custom_addons/agentic_smb_replenishment/models/monitor.py:302-309`, `:539-543`), the draft (`state == 'draft'` and `_purchase_terms_match`, `approval.py:138-140`; terms at `replenishment.py:510-520`) and that stock still needs it (`approval.py:141-142`). Buttons shown to `group_replenishment_manager` (`custom_addons/agentic_smb_replenishment/views/approval_views.xml:26-31`); wizard ACL the same group (`custom_addons/agentic_smb_replenishment/security/ir.access.csv:47`). |
| Effects of each end | Approve: commit shared-budget hold, `button_confirm` as the owner, goal to `waiting` (`approval.py:143-152`; hold commit `monitor.py:534-537`). Decline / withdraw / expire: cancel the draft purchase and end the goal as `failed` with reason `approval_<status>` (`approval.py:161-189`). Ending the goal by any other path withdraws an open request (`approval.py:243-248`); a terminal goal releases its budget hold (`monitor.py:527-532`). |
| Guard on values, not only buttons (8.4 lesson) | `purchase.order.create/write/button_confirm/button_approve` refuse confirmed states unless the request is approved and refuse detaching the goal link (`approval.py:258-299`). |
| Idempotency | No key on `_approve/_decline/_withdraw`. A second press fails with `approval_not_pending` (`approval.py:125-127`). |
| Events | `replenishment.approval_requested` (`approval.py:109`), `replenishment.approval_approved` (`:152`, written after confirm, so status `confirmed`), `replenishment.approval_declined / _withdrawn / _expired` (`:176` via `_record(self.status)`). Payload: approval ref, task ref, purchase id, status, quantity, amount (`approval.py:90-93`). |
| Wizard | `smb.replenishment.approval.decision` (approve / decline / withdraw, `approval.py:302-327`); errors worded by `custom_addons/agentic_smb_replenishment/approval_messages.py:9-34`. Openers `approval.py:219-233`. |
| Views / menu | List, form with header buttons and explanatory alerts, search (pending / confirmed / closed), decision wizard, an approvals tab on the goal form, action with `search_default_pending`, menu '발주 승인' under '가상 재고 보충' (`approval_views.xml:3-150`). The parent menu is limited to `group_replenishment_manager` (`custom_addons/agentic_smb_replenishment/views/replenishment_views.xml:10`). |
| HTTP routes | None. No controller in `custom_addons/agentic_smb_replenishment/controllers/` references the approval; decisions are only possible through the wizard / model methods. |
| Facts exposure | The goal's `_facts()` adds `approval: {approval_ref, status, expires_at}` (`approval.py:250-255`), which the Agent sees. |
| Re-ask path | No "re-ask" on the request itself. A monitored goal can be restarted by the owner with `smb.replenishment.monitor.line._reopen()` when its current goal is `failed` or `cancelled` (`monitor.py:485-506`); the button '다시 열기' with a confirm text is in the monitor form (`custom_addons/agentic_smb_replenishment/views/monitor_views.xml:116-119`). The next scan starts a new goal only if stock is still short (`monitor.py:489-490`, `:355-387`). A goal that is not monitored has no reopen path; the owner must create a new goal (`replenishment.py:309-342`). |

### 1.3 Other owner decisions (not money approvals, listed for completeness)

- Knowledge review: `smb.knowledge...` `_review(approved)` / `action_approve` / `action_reject`, manager only (`custom_addons/agentic_smb/models/knowledge.py:159-175`).
- Operations incident inbox: `smb.operations.incident`, described as a 'local responsible-owner inbox', with `owner_id` (수신 담당자), `delivered_at`, `acknowledged_at`, `action_acknowledge` only by the recipient (`custom_addons/agentic_smb/models/operations.py:349-385`). Opened by `_incident()` with event `operations.incident_delivered`, `delivery: 'local_owner_inbox'` (`operations.py:130-139`). This is the only existing "inbox with a named recipient" pattern.
- Publish actions (Agent, pack, schedule, improvement, Studio) exist (`agent_builder.py:174`, `pack_builder.py:88`, `pack_schedule.py:256`, `improvement.py:283`, `agentic_smb_replenishment/models/studio.py:283`) but have no expiry and no money; they are not decision requests.

---

## 2. Delegation and decision limits today

### 2.1 `smb.delegation` (core) is a scope grant to the system, not a person-to-person delegation

- Fields: `grantor_id`, `budget_id`, `permitted_action_keys` (JSON list), `allowed_counterparty_refs` (JSON list), `amount_limit_minor` (one request), `valid_from`, `valid_until`, `status` (`active/revoked/expired`), `revision`, `revoked_at`, `reason` (`custom_addons/agentic_smb/models/control_delegation.py:19-36`). There is no grantee field: nobody receives the right to decide.
- `_grant(store, budget, action_keys, counterparties, amount_limit_minor, hours, key)`: manager only, store member, budget of the same store, 1-20 names each, 1-720 hours, idempotent by key, event `delegation.granted` (`control_delegation.py:70-97`, limits `:9`, `:12-16`).
- `_usable_for(tool_key, counterparty_ref, amount)`: delegation active and inside its period; grantor still active, a store member, in the company, a manager, and able to read the store; tool and counterparty in scope; `amount <= amount_limit_minor` (`control_delegation.py:46-68`). Used by effect approval and authorization (`pack_effect.py:234`, `:304`), the wizard's choice list (`pack_effect_wizard.py:54-67`) and spend goals (`custom_addons/agentic_smb/models/control_goal.py:119`).
- `_revoke` / `action_revoke` (manager, revision check, event `delegation.revoked`, `control_delegation.py:99-114`); button on the delegation form (`custom_addons/agentic_smb/views/smb_control_views.xml:81`).
- The `expired` status value exists in the selection (`control_delegation.py:31`) but no code writes it; expiry is computed from `valid_until` at use time (`control_delegation.py:54`).
- The 'grant' wizard (`smb.pack.effect.grant`) pre-fills tool, counterparty and the request amount as the per-request limit, 24 h (`pack_effect.py:114-120`, `pack_effect_wizard.py:87-120`), and refuses a limit below the request amount before calling the server (`pack_effect_wizard.py:114-116`).

### 2.2 `smb.budget.account` (core)

- `name`, `currency` (KRW only), `limit_minor`, `reserved_minor`, `committed_minor`, `over_limit_minor`, `revision` (`custom_addons/agentic_smb/models/control_budget.py:6-18`); `_new` (manager, event `budget.created`, `control_budget.py:27-46`); `_set_limit` (event `budget.limit_changed`, `control_budget.py:48-54`).
- Check: `committed + reserved + amount <= limit` at approval and again at authorization (`pack_effect.py:236-237`, `:305-307`). The budget has no period: it is a running total, not 'per day'.

### 2.3 Replenishment limits

- Per-goal purchase cap `task.budget_minor` ('발주 허용액', `replenishment.py:266`), checked when the purchase is created (`replenishment.py:548-550`) and inside `_purchase_terms_match` (`replenishment.py:520`).
- Per-monitor-line cap per task (`custom_addons/agentic_smb_replenishment/models/monitor.py:431`) and an optional shared monitor budget `shared_budget_minor` with holds `smb.replenishment.budget.hold` (`reserved -> committed / released`, `custom_addons/agentic_smb_replenishment/models/budget.py:17-92`; reserve at scan `monitor.py:378-381`; commit at approval `monitor.py:534-537`, `approval.py:144`). The shared budget is a total over the monitor's life, not per day.
- 'Approval needed' is a boolean on the environment, `approval_required` (`replenishment.py:130`), set to `True` for every customer environment (`replenishment.py:247`). There is no amount threshold: every customer purchase needs the owner, a 1,000 won purchase as much as a 1,000,000 won one.
- 'Authorization' of a goal is `task.authorization_active` plus the owner still being an active store member and replenishment manager (`replenishment.py:278`, `:344-348`); the owner can revoke new execution with `action_revoke` (`replenishment.py:642-646`). The monitor has its own owner check (`monitor.py:172-182`).
- The replenishment approval does not use `smb.delegation` at all, and nobody but `task.owner_id` may decide (`approval.py:119-120`).

### 2.4 What does not exist

- No model or field that names a substitute decider (grantee), a delegation window for decisions, or a per-person decision limit.
- No money threshold that switches approval on above an amount, and no limit scope ('per supplier order' vs 'whole day'). The only amount checks are per request (`amount_limit_minor`), per goal (`budget_minor`), and running totals (`smb.budget.account`, shared monitor budget).
- The role document lists 'decision delegation and limits' (I17) as future work (`docs/design/b2b-custom-package/overall-direction-20261120.md:139`, `:189`).

---

## 3. Notifications today

Short answer: no owner notification exists. No `mail.activity`, no chatter, no bus message, no email, no Discuss channel, no external alert is produced by our addons for any approval, reminder or expiry. The owner learns about a pending request only by opening the menu (stated as out of scope and as a known risk in `docs/plans/PLAN_owner-approval-screen.md:36`, `:289`, `:323`).

| Channel | State today | Evidence |
|---|---|---|
| `mail` module in core | Not a dependency. `agentic_smb` depends only on `web`. | `custom_addons/agentic_smb/__manifest__.py:9` |
| `mail` module with replenishment | Installed indirectly: `agentic_smb_replenishment` -> `purchase_stock` -> `purchase` -> `account` -> `portal` -> `mail`. | `custom_addons/agentic_smb_replenishment/__manifest__.py:7`; `addons/purchase_stock/__manifest__.py:9`; `addons/purchase/__manifest__.py:10`; `addons/account/__manifest__.py:16`; `addons/portal/__manifest__.py:17-24` |
| `mail.thread` / `mail.activity.mixin` on our models | None of our models inherits them (repo-wide search of `custom_addons` found no `mail.thread`, `mail.activity`, `activity_schedule`, `message_post`, `message_notify`). `smb.control.record` also forbids `write`, which some mail.thread paths call. | search result; `custom_addons/agentic_smb/models/control_record.py:141-142` |
| Native document with chatter that we touch | `purchase.order` inherits `mail.thread` and `mail.activity.mixin`. Our code creates the draft with `mail_create_nosubscribe=True, mail_notify_force_send=False`. | `addons/purchase/models/purchase_order.py:23`; `custom_addons/agentic_smb_replenishment/models/replenishment.py:553` |
| Email | Not sent on purpose. The approval tests count `mail.mail` rows before and after ordering and approving and require no change. | `custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py:65-66`, `:78-94`, `:124-142` |
| Tracking in the POS projection | Disabled by context (`tracking_disable`, `mail_notrack`, `mail_create_nosubscribe`). | `custom_addons/agentic_smb_pos_sales/models/pos_sales.py:56` |
| Web client toast | Only one: a sticky warning `display_notification` when approving an effect request that has just expired. It is a reply to the click, not a push. | `custom_addons/agentic_smb/models/pack_effect_wizard.py:80-84` |
| Bus / websocket | Not used. | search result (no `bus.bus`, `_sendone`) |
| In-app owner inbox | Only for provider incidents: `smb.operations.incident` with `owner_id` (수신 담당자), `delivered_at`, `acknowledged_at`; delivery is recorded as `'local_owner_inbox'` and the module boundary says `external_alert_delivery: False`. Not used by approvals. | `custom_addons/agentic_smb/models/operations.py:21-22`, `:130-139`, `:349-385` |
| Outbox flag on events | `smb.control.event.delivery_status` has a single value `pending` ('미전달') and nothing reads or advances it. | `custom_addons/agentic_smb/models/control_event.py:18`; search result |
| External alerts (KakaoTalk 알림톡, SMS, push, webhook out) | Do not exist. The diagnosis worker prompt says it has no notification-send tool. | search of `custom_addons`, `saas`, `dev/smb_os`; `dev/smb_os/i7_worker.py:128` |
| Control-plane monitor | Operator alerts about tenants, leases, model budget and backups, printed by the CLI as JSON or Prometheus. Not for store owners and not about decisions. | `saas/domain/monitoring.py:1-50`; `saas/application/cell_health.py:29-55`; `saas/infrastructure/cli.py:45` |

### 3.1 Facts about Odoo `mail.activity` that matter for E9 and E27

- `date_deadline` is a `Date`, not a `Datetime` (`addons/mail/models/mail_activity.py:105-106`). The overdue state is computed per day (`mail_activity.py:177-182`, `:227-235`). So 'remind 1 hour before the deadline' cannot be expressed by an activity's own deadline; a timed job is needed.
- Creating an activity for another user calls `action_notify()` (`mail_activity.py:336-345`), which calls `message_notify` on the target record (`mail_activity.py:567-624`), and then `message_subscribe` on the target (`mail_activity.py:347-354`). Both need the target model to be a `mail.thread`. With the user default `notification_type = 'email'` (`addons/mail/models/res_users.py:38-45`) this produces a `mail.mail`, which would break the 'no mail' assertions above and could send real email in a customer database with an outgoing server.
- Activity access rows: a user may create an activity only on a record they may 'create' activities on (document access through `res_access_create`), or a document-less activity for themselves (`addons/mail/security/ir.access.csv:131-141`). A store user has only read access on both approval models (`custom_addons/agentic_smb/security/ir.access.csv:183`; `custom_addons/agentic_smb_replenishment/security/ir.access.csv:44`), so activities on them must be created by server code with `sudo`.

### 3.2 Who would receive what today (if notifications existed)

- Replenishment: the decider is `task.owner_id` (`approval.py:119`). The 'workflow creator' of E27 is the same person today: a goal created by a monitor scan is created as the monitor owner (`monitor.py:372-375`, owner set at `replenishment.py:335`), and a manual goal is created by its owner (`replenishment.py:317`). The environment owner is the same user too (`replenishment.py:126`, `:240-247`).
- Effect request: there is no named decider (any store manager, `pack_effect.py:220-221`). Possible 'creator' fields are the run actor `smb.pack.run.actor_id` (`custom_addons/agentic_smb/models/pack_runtime.py:64`, usually a worker account) and the schedule's `enabled_by_id` (`custom_addons/agentic_smb/models/pack_schedule.py:52`).

---

## 4. Card field sources per approval model

Card fields as designed: question sentence, reason, impact, item lines with amounts, evidence link, deadline, after-deadline behaviour, buttons approve / decline / later / 'edit quantities then approve', and status (`docs/design/b2b-custom-package/ux-direction-20261120.md:174-187`).

| Card field | `smb.replenishment.approval` (발주) | `smb.pack.effect` (외부 전송) |
|---|---|---|
| Question sentence | Not stored. Can be composed from `supplier_id`, `product_name`, `quantity`, `amount_minor` (`approval.py:57-62`). Only a generic title exists (`DECISION_TITLE`, `approval.py:29`). | Not stored. Can be composed from `counterparty_ref` (a reference string such as `settlement-mailbox`, not a display name, `pack_handlers.py:72`), `amount_display` and `headline` (`pack_effect.py:90-101`; `pack_effect_view.py:41-50`). Generic title `DECISION_TITLE` (`pack_effect.py:34`). |
| Reason | The Agent's `summary` (1-1000 chars) is in the order run's `result`; the run is not linked from the approval but can be found among `task.run_ids` whose `effect_receipt.effect.approval_ref` equals the approval's `public_id` (`replenishment.py:719-727`, `:565`, `:799-802`). The facts the Agent saw are in `run.facts` (`replenishment.py:689`, inventory keys at `:396`). The reorder point for 'below the base level' is on the monitor line (`monitor.py:429`, reached by `task.monitor_line_id`, `monitor.py:512`). | Not stored as a reason. The run (`run_id`, `pack_effect.py:61`) has `facts` and `result`; the message itself carries `verdict`, `summary`, `difference_codes` (`pack_handlers.py:75`, `:153-158`). |
| Impact (money, quantity, what happens if not decided) | Amount and quantity are stored. Current stock, target and shortage are live in `task._facts()` (`replenishment.py:379-405`). 'You will run out tomorrow morning' needs a consumption rate; nothing computes one today. | Amount is always 0 today (`pack_handlers.py:156`). No impact is computed. |
| Item lines with amounts | One line only: `product_name`, `quantity`, `unit_price_minor`, `amount_minor` (`approval.py:59-62`). The purchase is forced to a single line (`len(lines) == 1`, `replenishment.py:515`). Multi-line orders are not modelled. | No item lines. `message_text` gives 'label: value' lines, with `captured_minor`, `refunded_minor`, `net_minor` formatted as won (`pack_effect_view.py:12-15`, `:63-70`). |
| Evidence link | `task_id`, `purchase_id` (form fields, `approval_views.xml:43`, `:50`); the run's frozen facts and `evidence_refs`, which are restricted to the task and environment references (`replenishment.py:726`). No stored 'as of' time apart from `run.started_at` (`replenishment.py:455`). | `draft_id`, `run_id` (technical tab, `smb_pack_effect_views.xml:81-82`); message `evidence_refs` (`pack_handlers.py:75`); receipts (`pack_effect.py:88`). |
| Deadline | `expires_at` = min(24 h, goal deadline) (`approval.py:64`, `:108`). | `expires_at` = 24 h after proposal (`pack_effect.py:73`, `:197`). |
| After-deadline behaviour | Draft cancelled, goal `failed` / `approval_expired`, shared budget released, monitor line shows failed until reopened (`approval.py:191-200`, `:185-189`; `monitor.py:527-532`, `:351-352`). Owner-facing text exists on the form (`approval_views.xml:36`) and as the stored reason (`approval.py:30`). | `expired`, nothing sent (`pack_effect.py:145-151`). Text on the form (`smb_pack_effect_views.xml:37`) and `messages.EXPIRED` (`pack_effect_messages.py:37`). |
| Approve | `_approve()` with no argument (`approval.py:129-153`). | `_approve(delegation, key)`: needs a delegation chosen from `usable_delegation_ids` (`pack_effect.py:218-240`; `pack_effect_wizard.py:54-67`). A 2-tap phone approve needs a rule to pick the delegation automatically, or a pre-made one. |
| Decline / withdraw | `_decline(reason)`, `_withdraw(reason)`, reason required 1-256 (`approval.py:155-168`, `:42-45`). | `_decline(reason, key)`, `_withdraw(reason, key)` (`pack_effect.py:242-260`). Withdraw also works from `approved` (`pack_effect_states.py:24`). |
| Later (snooze) | Does not exist. | Does not exist. |
| Edit quantities then approve | Does not exist and is blocked by design: `quantity` and `amount_minor` are not settable (`approval.py:28`, `:75-77`); `_approve` refuses a draft whose terms differ from the stored quantity (`approval.py:138-140`); the run's recovery re-checks the originally ordered quantity (`replenishment.py:812-819`); the goal facts compare against the first order run's quantity (`replenishment.py:392-400`); a purchase may only be created for exactly `new_order_qty` (`replenishment.py:546-547`). | Not applicable (no quantities). |
| Status / 'already decided by someone else' | `status`, `decided_by_id`, `decided_at`, `reason`, `confirmed_at` (`approval.py:63-68`). | `status`, `decided_by_id`, `decided_at`, `decision_reason` (`pack_effect.py:70-78`). |
| 'Re-ask' after expiry | Only through the monitor line reopen (`monitor.py:485-506`); not from the request, and not for a goal without a monitor. | No path. A new request needs a new verified run (`pack_runtime.py:320-323`) or `_propose` on a draft that has no request yet (`pack_effect.py:176-182`, unique per draft `:94`), so an expired draft cannot be re-asked. |

---

## 5. Gaps and recommendation

### 5.1 Gap list (facts, from sections 1-4)

| # | Gap | Where it shows |
|---|---|---|
| G1 | No single place lists both kinds of request; two menus, two list views. | `smb_pack_effect_views.xml:184-194`; `approval_views.xml:140-150` |
| G2 | No phone layout; both screens are standard list / form views with dialogs. | same files; Owl precedent only in Studio (`custom_addons/agentic_smb_replenishment/static/src/studio/studio.js:813`, `studio.scss:240-268`) |
| G3 | No notification of any kind, no reminder, no expiry notice. | section 3 |
| G4 | No 'later', no 'edit quantities then approve', no 're-ask' on the card. | section 4 |
| G5 | No person-to-person delegation of decisions; replenishment allows only the goal owner. | `approval.py:119-120`; `control_delegation.py:19-36` |
| G6 | No money threshold for 'ask me above X', no limit scope (per order / per day), no store-local day. | `replenishment.py:130`, `:247`; `control_budget.py:6-18`; `smb_store.py:21` (timezone exists, unused for limits) |
| G7 | Card text (question, reason, impact) is not stored and partly not computable (no consumption rate). | section 4 |
| G8 | Expiry lag up to 15 minutes; both crons are `noupdate`. | `pack_effect_cron.xml:2`, `:9-10`; `approval_cron.xml:2`, `:9-10` |
| G9 | Different late-approve behaviour: core stores `expired` and returns; replenishment raises `approval_expired`. | `pack_effect.py:224-225`; `approval.py:134-135` |
| G10 | Effect approval needs a delegation choice, which a 2-tap phone flow does not have. | `pack_effect.py:230-237`; `pack_effect_wizard.py:54-75` |

### 5.2 Recommendation (judgment)

**R1. Inbox read model: an Owl client action over a read API with registered sources; no SQL view, no merged stored card (judgment).**

- Put a pure contract module in core, for example `custom_addons/agentic_smb/decision_card_contract.py`, with no Odoo import (same style as `pack_effect_states.py:1-9`). It defines the card DTO (source, ref, store, question, reason, impact, lines with `amount_minor`, evidence links, `expires_at`, after-deadline text, allowed actions, status, decided_by, decided_at) and a validator used by tests.
- Add a core `AbstractModel` such as `smb.decision.inbox` with two public methods, `inbox_read(filters)` and `inbox_act(source, ref, action, values, key)`. Sources register through a module-level registry, in the same way send handlers do (`pack_handlers.py:16`, `:57-58`). Core registers `smb.pack.effect`; `agentic_smb_replenishment` registers `smb.replenishment.approval`. This keeps the dependency direction (core never names a replenishment table) and matches E16.
- Each source implements `_decision_cards(domain)` (search as the user, then `_scope()` per record, build the DTO) and `_decision_act(action, values, key)`, which only calls the existing methods (`_approve`, `_decline`, `_withdraw`; `monitor.line._reopen`). Pin this with a source-inspection test, as the owner approval plan did (`docs/plans/PLAN_owner-approval-screen.md:194`, `:225`, `:314`).
- The Owl screen calls the API with `orm.call`, as Studio does (`studio.js:150`; `custom_addons/agentic_smb_replenishment/models/studio.py:139-212`). The deep link for E9 alerts is the client action URL with the source and ref.
- Reasons against a SQL view (`_auto = False` UNION): core would have to name the replenishment table, the card text is computed in Python, and the read rules would be duplicated. Reasons against a stored merged card: E8 forbids merging, and a second status copy can diverge from the source (the 8.4 lesson about values below).
- Card text per source: replenishment question from supplier, product, quantity, amount (`approval.py:57-62`); reason from the order run's `summary` and frozen facts (`replenishment.py:719-727`, `:689`) plus the monitor reorder point (`monitor.py:429`). To find the run cheaply, add a stored `run_id` on the approval at `_open` (one new settable-at-create field) instead of scanning `effect_receipt` JSON. Effect request: headline and message lines (`pack_effect_view.py:41-70`). 'You will run out by X' needs a new consumption-rate fact; leave it out of v1 and show current stock against the target.

**R2. Notice state and `mail.activity` in a small stored model, in a module that depends on `mail` (judgment).**

- Do not make `smb.pack.effect` or `smb.replenishment.approval` a `mail.thread`: control records refuse `write` (`control_record.py:141-142`), and mail tracking and followers would add side effects to audited records.
- Add `smb.decision.notice` (inherits `mail.thread`, `mail.activity.mixin`): source model, source ref, store, recipient, role (decider / creator), `reminded_at`, `expiry_notified_at`, `snoozed_until`, `acknowledged_at`. It holds no request status; the card always reads status from the source (E9).
- Place it in a new addon (for example `agentic_smb_decision_notice`, depends `agentic_smb` + `mail`) rather than adding `mail` to `agentic_smb` (`__manifest__.py:9`). This keeps the core install unchanged and reversible. Adding `mail` to core is also workable, because `mail` is already present wherever replenishment is installed (section 3), but it changes every template.
- Create activities with `sudo` (users only read the sources, section 3.1) and with the context `mail_activity_quick_update`, which skips `action_notify` (`addons/mail/models/mail_activity.py:337-338`). Otherwise the default email notification creates `mail.mail` rows and breaks the 'no mail' tests (`test_replenishment_approval.py:78-94`, `:124-142`).
- Set `date_deadline` to the store-local date of `expires_at` (`smb_store.py:21`); the hour precision lives in the notice and the cron, because `date_deadline` is a `Date`.

**R3. Reminder and expiry scheduling: one notice cron that reconciles, plus `ir.cron._trigger(at=...)` (judgment).**

- One cron, for example `smb.decision.notice._reconcile()`, every 15 minutes as a fallback. Each run lists open and recently ended requests through the source registry and: opens the decider's activity for a new pending request; sends the reminder once when `expires_at - 1h <= now < expires_at` and `reminded_at` is empty; and sends the expiry notice once when the source status is `expired`. Before the expiry notice it may call the existing idempotent expiry methods (`approval.py:202-215`, `pack_effect.py:159-172`), so the notice never claims 'not ordered' before the source says so.
- At the end of each run, call `self.env.ref(<cron>)._trigger(at=[next reminder, next expiry])`. `_trigger` has 1-minute precision (`odoo/addons/base/models/ir_cron.py:750-788`). This needs no change in the source code paths and does not depend on editing the `noupdate` cron records.
- Per-request lock and savepoint, and log-and-continue, as the expiry jobs do (`approval.py:191-215`). Test the cron by running its server action as the cron user, as the earlier plan did (`PLAN_owner-approval-screen.md:139`).

**R4. Expiry notice and re-ask mapped onto existing paths (judgment).**

- Recipients: decider = `task.owner_id` for replenishment (`approval.py:119`); creator = the monitor owner for a monitored goal (`monitor.py:41`, `:372-375`) or the goal owner; today they are the same user, so de-duplicate. For effect requests there is no named decider (`pack_effect.py:220-221`); until a decider setting exists, use the store managers, or keep effect notices off in v1 because the only send today is a 0-won settlement note (`pack_handlers.py:152-158`).
- Notice text: 'not ordered' plus the stored facts: the draft was cancelled and the goal ended `approval_expired` (`approval.py:185-200`), current stock against the target (`replenishment.py:379-405`).
- Re-ask for a monitored goal = `monitor.line._reopen()` (`monitor.py:485-503`). The card must say that a new request comes only after the next scan and a new Agent decision, and only if the stock is still short (`monitor.py:489-490`, `:355-387`); limits such as `max_tasks` can block it (`monitor.py:364-365`). Re-ask for a goal without a monitor: open a pre-filled new-goal form (`replenishment.py:309-342`); a customer deadline must still exceed 24 h (`replenishment.py:325-327`). Re-ask for an expired effect request: no path without changing `UNIQUE(draft_id)` (`pack_effect.py:94`); leave it out of v1. 'This time skip' = acknowledge the notice only.
- E27 rule 'nothing is ordered at expiry' is already true (`approval.py:191-200`, `pack_effect.py:145-151`). The new code must not add any fallback that approves or delegates at expiry.

**R5. Opt-in delegation of decisions (judgment).**

- New control record `smb.decision.delegate` (inherits `smb.control.record`, created only by `_grant`, ended by `_revoke`, events `decision_delegate.granted` / `.revoked`, mirroring `control_delegation.py:70-109`): `store_id`, `grantor_id` (the decider who delegates), `delegate_id` (a user), `source_kinds` (for example `replenishment.purchase`), `limit_minor`, `limit_scope` (`per_order` or `per_day`, required, no default), `valid_from`, `valid_until`, `status`, `revision`. Default is no record, so nobody else can decide.
- Server check in `ReplenishmentApproval._decider()` (`approval.py:114-123`): allow `env.user == task.owner_id`, or an active delegate record of that owner for this store and kind whose delegate is still an active store member with the needed group, inside its period and limit. The check runs after the existing locks and in the same lock order (goal, request, then the delegate row) so a per-day sum cannot be raced. `decided_by_id` records the delegate (`approval.py:143`); the purchase is still confirmed in the owner's environment (`approval.py:145`, `replenishment.py:490-491`), so the event actor (the delegate, `control_record.py:178`) and the purchase chatter will differ; show both on the card.
- Keep effect requests manager-only in v1 (`pack_effect.py:220`).

**R6. Money threshold with a scope (judgment).**

- One pure function shared by the threshold and the delegate limit, in a contract module without Odoo import (like `portfolio_contract.py`): `within(scope, limit_minor, amount_minor, day_total_minor)`. `per_order` compares the amount of one supplier purchase; `per_day` adds the total of the same store-local day (`smb_store.py:21`), counted from confirmed purchases of the same store's goals (both auto-confirmed and approved) plus the new one.
- For 'ask me above X': replace the meaning of `approval_required` (`replenishment.py:130`) by `approval_threshold_minor` + `approval_threshold_scope` on the environment, evaluated in `_create_purchase` (`replenishment.py:562`). Under the threshold the purchase confirms as a virtual one does today (`replenishment.py:566-569`); above it the request opens.
- The guard in `ApprovalGuardedPurchase` (`approval.py:258-299`) must evaluate the same function on the stored values, not trust a flag set by the caller; otherwise an employee could confirm a large draft by `write` (the 8.4 finding, `docs/implementation/b2b-custom-package/08-customer-replenishment.md:974-982`).
- The per-day sum needs a lock that every confirming path takes in the same order (for example a per-store counter row locked with `_lock`, `control_record.py:166-170`).

**R7. 'Later' and 'edit quantities then approve' (judgment).**

- 'Later' is a per-user `snoozed_until` on the notice; it never touches the source. The 1-hour reminder should still fire during a snooze.
- 'Edit quantities then approve' needs a new server path, for example `_approve(quantity=None)`, plus new settable fields (`approved_quantity`, `approved_amount_minor`) beside `SETTABLE` (`approval.py:28`). It must rewrite the draft line under the locks as the owner, keep `_purchase_terms_match` true for the new count (`replenishment.py:510-520`), update what `_verify_effect` and `_facts` compare against (`replenishment.py:812-819`, `:392-400`), and commit the shared budget for the new amount (`monitor.py:534-537`, `budget.py:70-76`). Allow only a lower quantity in v1. A lower quantity leaves the goal short of its target, and a goal can succeed only when free stock reaches the target (`replenishment.py:766-767`), so the product must decide how such a goal ends. Defer this button until that is decided.

### 5.3 Risks (judgment unless cited)

1. Guard values, not only buttons. Any new path (delegate decision, threshold auto-confirm, quantity edit, `inbox_act`) must be enforced on the server and in the `purchase.order` `create`/`write` guard (`approval.py:269-291`), because `readonly=True` and hidden buttons do not stop ORM writes (`08-customer-replenishment.md:976`).
2. New public RPC entry points. `inbox_read` and `inbox_act` are callable by any logged-in user; they must check the role, search as the user (never `sudo` for reads), and whitelist actions per source.
3. Email side effects of `mail.activity` (section 3.1) in customer databases with an outgoing mail server.
4. Late-approve difference between sources (G9). The inbox must not raise after the core source stored `expired`, or Odoo rolls the expiry back (`pack_effect_wizard.py:80-84`, `PLAN_owner-approval-screen.md:313`).
5. Phone approve of effect requests needs one usable delegation (G10). Auto-pick only when exactly one passes `_usable_for`, otherwise show the choice.
6. Time zones. Server times are UTC (`control_record.py:60-62`); the card, the activity date and the per-day scope must use the store timezone (`smb_store.py:21`).
7. Re-ask does not guarantee a new request: a model transcription error ends a goal (`08-customer-replenishment.md:1019`), and monitor limits can stop the next goal.
8. Templates and tenants need a module update for new views, models and crons (`PLAN_owner-approval-screen.md:291`).

---

## 6. Tests covering these areas and useful fixtures

Counts are the number of `def test_` lines per file (counted with grep, not run).

### 6.1 Core effect requests, delegation, budget

| File | Tests | Covers |
|---|---|---|
| `custom_addons/agentic_smb/tests/test_pack_effects.py` | 59 | Contract, budget and delegation grant (`:134-195`), proposal (`:196-...`), approve / decline / withdraw, authorization, receipts, the state table on the model (`:128`). |
| `custom_addons/agentic_smb/tests/test_pack_effect_expiry.py` | 8 | `_expire_lapsed`, lock and re-check, one failure does not block others, cron record and server action (class at `:16`). |
| `custom_addons/agentic_smb/tests/test_pack_effect_ui.py` | 38 | Views and buttons per group (`ScreenFixture.views/button`, `:21-30`), store visibility (`:93`), decision wizard incl. usable delegations (`:158`), source inspection that the wizard only calls server methods (`inspect.getsource`, `:283`, `:448`), grant wizard (`:290-...`), manager-only (`:342`). |
| `custom_addons/agentic_smb/tests/test_control_models.py` | 21 | Shared budget across goals (`:205`), over-budget (`:213`), grantor ACL loss blocks delegation use (`:247`), membership revocation (`:253`). |
| `custom_addons/agentic_smb/tests/test_control_http.py` | 11 | Control HTTP routes. |
| `custom_addons/agentic_smb/tests/test_operations.py` | 17 | Includes the local owner inbox for incidents and its de-duplication (`:152`). |
| `dev/smb_os/test_pack_effect_states.py` | 12 | Pure state table. |
| `dev/smb_os/test_pack_effect_messages.py` | 8 | Error wording table vs `ControlError` codes. |
| `dev/smb_os/test_pack_effect_view.py` | 13 | Amount and message formatting, headline, delegation name. |

Fixtures: `EffectFixture` (`custom_addons/agentic_smb/tests/test_pack_effects.py:39-100`) with `proposed()`, `grant()`, `approve()`, `approved()`, `authorize()`, `receipt()/receive()`, `events(kind, effect)`, and `priced(amount)`, which patches the send handler so a request carries a real amount (`:82-84`). `ScreenFixture` adds `views()` and `button()` (`test_pack_effect_ui.py:21-30`).

### 6.2 Replenishment approval, monitor, budget

| File | Tests | Covers |
|---|---|---|
| `custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py` | 41 | State table (`TestApprovalStates`, `:26-50`); order makes a draft and no mail (`:78-94`); owner approves once (`:124-142`); only the owner decides (`:144`); decline / withdraw end the goal (`:161`); expiry ends the goal (`:180`, `:208`); changed draft, stock no longer needed, goal alive (`:217-255`); guard on buttons and on `write` / `create` / context defaults (`:263-335`); wizard (`:350`); screen, menu and cron record (`:370-377`); worker reads only (`:379`); lock re-check (`:397`, `:407`); expiry no later than goal deadline (`:417`); one failure does not stop others (`:468`); shared budget reserved until approval, released on decline / withdraw / expire, paused monitor blocks approval (`TestApprovalBudget`, `:480-535`). |
| `custom_addons/agentic_smb_replenishment/tests/test_monitor.py` | 54 | Scan states and goal creation; reopen after a failed or cancelled goal, reopen recorded, owner only, not reopenable without an ended goal (`:809-861`). |
| `custom_addons/agentic_smb_replenishment/tests/test_portfolio_budget.py` | 25 | Shared budget holds (`SharedBudgetFixture`, `:15-...`). |
| `custom_addons/agentic_smb_replenishment/tests/test_replenishment_http.py` | (not counted) | Includes 'the worker sees a pending approval and cannot decide it' (`:128`). |

Fixtures: `ReplenishmentFixture.build_environment(..., mode=..., approval_required=..., deadline_hours=...)` makes company, owner / worker / outsider users, warehouse, product, supplier, store and environment (`custom_addons/agentic_smb_replenishment/tests/common.py:18-60`); `switch_environment`, `owner_env`, `task`, `start`, `decision`, `step`, `order`, `arrive` (`common.py:92-201`). In the approval tests: `opened()` builds a customer goal with its draft and pending request (`test_replenishment_approval.py:54-60`), `as_owner`, `mails`, `refused`, `event_kinds` (`:62-77`). Expiry is forced by SQL `UPDATE ... SET expires_at` and then calling `_expire_due()` (`:511-514`), which is the pattern to reuse for reminder and expiry notices. `MonitorFixture` (`test_monitor.py:17-82`) with `policy`, `monitor`, `scan`, `line_task`, and `owner_line` (`:806-807`).

### 6.3 End-to-end scripts (not unit tests)

- Owner approval screen check on a cloned DB: `docs/implementation/agentic-smb-os/owner-approval/check.py`, `shell_setup.py`, `shell_act.py` (method described in `PLAN_owner-approval-screen.md:240-250`).
- Stage 8 customer replenishment: `docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py` with `shell_replenishment.py`, which drives the decision wizard or `_approve/_decline` (`shell_replenishment.py:113-124`), the expiry job (`:133`) and the menu check (`:140`); `e2e_monitor_service.py`.

### 6.4 Tests the new work would need (judgment)

- Pure: card contract validator; `within(scope, limit, amount, day_total)` including store-local day edges.
- Odoo: inbox read returns only cards the user may see (reuse the store visibility test shape, `test_pack_effect_ui.py:93`); `inbox_act` calls only source methods (source inspection, as `:283`); notice cron sends reminder once and expiry notice once, never before the source is `expired`, and creates no `mail.mail` (reuse `mails()`); delegate decides within limit, refused outside limit, after revocation and after period; per-day limit under two concurrent approvals (the deterministic lock-moment style of `test_replenishment_approval.py:397-416`); threshold guard on `write` / `create` like `:263-335`; re-ask through `_reopen` like `test_monitor.py:809-861`.
