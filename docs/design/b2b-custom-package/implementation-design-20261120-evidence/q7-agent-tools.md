# Q7: Agent tools, tool packs, read tools, effects, fact fixing, run protocol, and the design of I1, I9, I10, I11 and the job-function scope check

Status: complete (sections 1 to 6).

Method: code reading only (no Odoo, server, test or model run). Paths are relative to `C:\Users\aquap\Desktop\odoo`. Line numbers were read on 2026-11-20 from the working tree of branch `codex/smb-os-foundation-20261106` (uncommitted changes in that tree touch only docs).

Sections:

1. Inventory (tool pack contract and registry, tool kinds, the 8 read tools, effect handling, fact fixing and where the model copies identifiers)
2. Run protocol (pause/wait, resume, retry/repair, checkpoints, what a question pause needs)
3. Store/tenant permission checks for tools, call limits, run records
4. Recommended design (judgment): I1, I9, I10, I11, job-function scope check
5. Risks and what cannot be verified by reading code
6. Tests that cover these areas and fake-model seams

---

## 1. Inventory

### 1.1 Tool pack contract and registry

- The contract is Odoo-free and is shared by the Odoo module, the workers and the control plane: `custom_addons/agentic_smb/tool_pack_contract.py:1-10`.
- Tool kinds are `read` and `action` (`tool_pack_contract.py:18`). A read tool must have effect `none` (`:86`). An action tool has effect `draft`, `synthetic` or `virtual` (`ACTION_EFFECTS`, `:21`), or `external` for the single send tool (`:23`, `:86`).
- A `Tool` has `key`, `kind`, `effect`, `summary` and, only for a send tool, `sends` (the draft tool it sends) (`:53-65`, `:77-93`). There is no field for arguments or an argument schema. This is the root of "zero-argument read tools".
- Two runtimes: `own` and `generic` (`:24`). A generic pack must have exactly one non-external action tool, and it must be a `draft` (`:217-220`), `subject_fields` of 1 to 4 names (`:221-224`) and an `agent` block with `system_prompt` (max 4000 chars), `max_calls` (1 to 4) and a `decision_schema` (JSON schema, `additionalProperties: false`, max 8000 bytes) (`:27-28`, `:104-115`).
- An external send tool is only allowed in a generic pack (`:207-209`), at most one (`:210-211`), and must name a `draft` action of the same pack (`:212-213`). `action_tool_keys` excludes it, so a workflow can never hold it (`:135-138`).
- `allows_node` is the single check every compiler uses: a node config names exactly one declared tool or evaluator of the right kind (`:148-159`).
- `PackRegistry` is process-wide (`:284-334`). Tool keys and evaluator keys are unique across all packs (`:294-297`), so a tool key identifies its pack (`pack_of_tool`, `:313-314`). `enabled(installed_modules, entitled)` turns a pack on per database (`:319-331`).
- Odoo side: `custom_addons/agentic_smb/models/tool_pack.py`. The setting `agentic_smb.tool_packs` (`:14`) lists entitled pack ids; absent means local test mode (`:23-31`). `require_pack` raises `tool_pack_not_enabled` with 403 (`:41-45`). Packs are registered at import (`:16`).
- Control plane copy: `saas/config/tool_packs.json:1-31` and `saas/domain/tool_pack.py:20-60` (pack id, modules, always_on only; no tool list).
- Handler tables for the generic runtime: `custom_addons/agentic_smb/models/pack_handlers.py:16` (`READ_HANDLERS`, `DRAFT_HANDLERS`, `EVALUATORS`, `SUBJECT_CHECKS`, `SEND_HANDLERS`), registered by decorators (`:19-57`); an unregistered name raises `pack_handler_missing` 500 (`:61-65`). The own runtime packs (`core.synthetic`, `inventory.replenishment`) have no entries here; their tools are worker functions (see 1.3).

### 1.2 Declared packs and their tools

| Pack | Runtime | Read tools | Action tools | Evaluator | Declaration |
|---|---|---|---|---|---|
| `core.synthetic` | own, always on | `read_goal`, `read_policy` | `synthetic.spend` (synthetic) | `spend_with_citation@1` | `custom_addons/agentic_smb/tool_packs/core.synthetic.json:1-35` |
| `sales.settlement` v2 | generic | `read_settlement_policy`, `read_settlement_reconciliation` | `draft_settlement_note` (draft), `send_settlement_note` (external, sends the draft) | `settlement_note_matches_reconcile@1` | `custom_addons/agentic_smb/tool_packs/sales.settlement.json:1-107` |
| `pos.sales` v1 | generic | `read_pos_sales_policy`, `read_pos_sales_reconciliation` | `draft_pos_sales_close_note` (draft) | `pos_sales_close_note_matches_reconcile@1` | `custom_addons/agentic_smb_pos_sales/tool_packs/pos.sales.json:1-101` |
| `inventory.replenishment` v1 | own | `read_replenishment_inventory`, `read_replenishment_policy` | `apply_replenishment_decision` (virtual) | `native_stock_target@1` | `custom_addons/agentic_smb_replenishment/tool_packs/inventory.replenishment.json:1-38` |

The 8 read tools are the 8 read entries above. None takes an argument: the contract has no argument field (`tool_pack_contract.py:53-65`), the generic worker builds every read tool with the `NoArguments` schema (`dev/smb_os/pack_tools.py:14-15`, `:41-42`), and the own-runtime tools are `@tool` functions with no parameters (`dev/smb_os/replenishment_worker.py:217-231`, `dev/smb_os/i3_worker.py:142-151`).

### 1.3 The 8 read tools: inputs, outputs, size limits

| Tool | Where the code is | Input | Output (keys) | Size limit |
|---|---|---|---|---|
| `read_goal` | worker fn `dev/smb_os/i3_worker.py:141-146` | none; reads `goal_ref` from the worker's own run | `evidence_ref` (deployment snapshot ref), `goal_revision`, `amount_minor`, `status`, `snapshot_hash` | model input capped at 8000 bytes by `InferenceBudget` (`i3_worker.py:103-115`) |
| `read_policy` | worker fn `i3_worker.py:148-151` -> server route `sdk/goals/<ref>/policy` | none | delegation, permitted synthetic action and target, business and model budgets (server payload) | same |
| `read_settlement_policy` | `custom_addons/agentic_smb/models/pack_handlers.py:93-96` | none (run subject `connection_ref`) | `evidence_ref` = `settlement-policy@1`, `currency`, `coverage`, `draft_only`, `summary_max_chars` (600), `boundary` | fixed small dict |
| `read_settlement_reconciliation` | `pack_handlers.py:99-111` | none (run subject) | `evidence_ref` = reconcile job public id, totals, `difference_codes`, counts, `scope_manifest_hash` | no explicit cap; codes are a sorted set |
| `read_pos_sales_policy` | `custom_addons/agentic_smb_pos_sales/models/pos_sales_pack.py:46-52` | none (subject `connection_ref`, `business_date`) | `evidence_ref` = `pos-sales-policy@1`, currency, coverage, timezone, `summary_max_chars`, `difference_sample`, boundary | fixed |
| `read_pos_sales_reconciliation` | `pos_sales_pack.py:55-70` | none (subject) | `evidence_ref` = reconcile job id, totals, `difference_codes`, `differences` sample, `scope_manifest_hash`; refuses a stale job (`reconciliation_stale`, `:61-62`) | differences cut to 20 rows and 2000 bytes (`pos_sales_pack.py:18-20`, `custom_addons/agentic_smb_pos_sales/pos_sales_rules.py:424-432`) because the worker refuses input over 8000 bytes |
| `read_replenishment_inventory` | worker fn `dev/smb_os/replenishment_worker.py:217-223` (also `dev/smb_os/inventory_graph_worker.py:74-81`) | none; calls `runs/<run>/read` | `task_ref`, `environment_ref`, `facts_hash`, `inventory`, `purchase`, `arrivals`, `boundary` from the run's frozen facts | 8000-byte model input cap (`InferenceBudget`, `i3_worker.py:104`) |
| `read_replenishment_policy` | worker fn `replenishment_worker.py:225-231` (also `inventory_graph_worker.py:83-89`) | none | `task_ref`, `facts_hash`, `policy`, `evidence_refs` = [task_ref, environment_ref] | same |

Other limits that touch tools: the generic worker refuses a model request over 8000 bytes (`dev/smb_os/pack_worker.py:33`, `:51-55`); a trace event is refused over 48000 bytes or when it contains secret-like keys (`custom_addons/agentic_smb/models/agent_runtime.py:10-18`); a decision schema may be at most 8000 bytes (`tool_pack_contract.py:28`, `:113`). Model profiles set `max_input_tokens` 10000, `max_output_tokens` 1000, `max_calls` 4, `max_tool_calls` 4 (`custom_addons/agentic_smb/models/agent_profile.py:2-11`), but the byte cap, not tokens, is what is enforced before a call.

### 1.4 How tools reach the model today

- Generic runtime: the compiler fixes the graph as one line `start -> every read tool exactly once -> agent -> draft -> verify -> end` (`custom_addons/agentic_smb/models/pack_compiler.py:1-5`, `:37-46`, `:80-82`, `:100-102`). The worker runs each read node itself (`dev/smb_os/pack_worker.py:105-107`) and calls the model with an empty tool list: `create_agent(model ..., [], response_format=ToolStrategy(schema), ...)` (`pack_worker.py:109-111`). The model receives `{'business_instruction', 'evidence'}` as one user message (`:112`). So the model chooses no tool; it only fills the pack's `decision_schema`.
- Own runtime, replenishment (non-Studio): the model gets the two read tools and chooses to call them (`dev/smb_os/replenishment_worker.py:249-252`); the prompt tells it to call both (`:32`, `:48`). The server requires that both tool names appear in the received `tool.end` trace events (`custom_addons/agentic_smb/models/agent_inference.py:86-88`, required set at `custom_addons/agentic_smb_replenishment/models/replenishment.py:684`).
- Own runtime, Studio-built inventory workflow: like the generic runtime, the graph runs the reads and the model gets `[]` tools (`dev/smb_os/inventory_graph_worker.py:123-130`).
- Synthetic goal (`i3_worker`): the model gets `read_goal` and `read_policy` (`dev/smb_os/i3_worker.py:161-165`) with `ModelCallLimitMiddleware(run_limit=4)` and `ToolCallLimitMiddleware(run_limit=4)` (`:163-164`).

### 1.5 Effects: drafts, effect requests, wizards, states

Generic packs:
- The only in-run effect is an immutable `smb.tool.draft` (`custom_addons/agentic_smb/models/pack_runtime.py:381-401`; `_set` raises at `:395-396`). `_draft` checks the tool is the asset's action and the pack's draft (`:268-270`), all reads are frozen (`:273-274`), at least one model call is settled (`:275-276`), then runs the pack's draft handler, which compares the payload with the frozen facts (`:277`). A second draft must have the same hash (`:279-282`).
- When the run finishes `verified` and the setting `agentic_smb.live_effects` is `1` (`custom_addons/agentic_smb/models/pack_effect.py:38-40`), `_finish` opens an `smb.pack.effect` for the draft (`pack_runtime.py:321-323`). `_open` returns nothing when the pack has no send tool (`pack_effect.py:176-199`).
- Effect states and the only transition table: `custom_addons/agentic_smb/pack_effect_states.py:11-28` (pending -> approved/declined/withdrawn/expired; approved -> dispatched/withdrawn/expired; dispatched -> unknown/confirmed/rejected; unknown -> confirmed/rejected). `_move` is the only status writer (`pack_effect.py:133-139`). Expiry is 24 hours (`:31`), run by a scheduled job (`:159-172`).
- Owner side: `_approve` needs manager role, a store-matching delegation that is usable for this send tool, counterparty and amount, and budget room (`pack_effect.py:218-240`). `_decline`/`_withdraw` need a reason (`:242-260`). Wizards only forward to these methods and turn codes into sentences (`custom_addons/agentic_smb/models/pack_effect_wizard.py:41-84`, `:87-120`). Routes: `custom_addons/agentic_smb/controllers/pack_effects.py:17-87`.
- Executor side: `_authorize` re-checks approval, expiry, live switch, pack, unchanged draft and payload, delegation and budget under row locks, then gives one ticket (`pack_effect.py:284-313`); `_check_unchanged` recomputes the send payload from the draft (`:264-273`). Signed receipts close it (`:327-364`). The executor process is `dev/smb_os/pack_executor.py:1-7`.
- The send handler computes the outgoing message from the draft only (`pack_handlers.py:152-158`).

Replenishment (own runtime):
- The model proposes a `ReplenishmentDecision`; the worker then calls `apply` (`dev/smb_os/replenishment_worker.py:233-240`, `:262-264`). The server's `_apply` re-checks the decision and the facts and creates native Odoo documents (`custom_addons/agentic_smb_replenishment/models/replenishment.py:738-805`). In customer mode the purchase is a draft plus an `smb.replenishment.approval` (`replenishment.py:538-570`).
- Approval states: `custom_addons/agentic_smb_replenishment/approval_states.py:11-27` (pending -> approved/declined/withdrawn/expired; approved -> confirmed). Only the goal owner decides (`custom_addons/agentic_smb_replenishment/models/approval.py:114-123`); approval re-checks terms and need, then confirms the purchase as the owner (`:129-153`). `purchase.order` create/write/confirm are guarded so an approval-required purchase cannot be confirmed any other way (`approval.py:258-299`).

### 1.6 Fact fixing (task_ref, facts_hash, evidence refs) and where the model copies identifiers

Fact fixing mechanisms:
- Generic runtime: each read is frozen on first call into `run.facts[tool_key]`, and `facts_hash = digest(facts)` is recomputed (`pack_runtime.py:187-202`); a repeated read returns the frozen value (`:196-197`). `finish(verified)` requires `result.facts_hash == run.facts_hash` and the evaluator result (`:307-318`). Evaluators read the source again and require it unchanged (`pack_handlers.py:138-149`, `pos_sales_pack.py:79-92`).
- Replenishment: all facts are frozen once at run start, `facts` and `facts_hash` stored on the run (`replenishment.py:448-455`; facts built at `:379-405`). `_apply` refuses with `replenishment_facts_changed` when the live facts no longer hash to the frozen hash (`:749-750`). Studio-controlled runs turn that refusal into a `superseded` run without effect (`custom_addons/agentic_smb_replenishment/models/studio_control.py:340-362`, worker at `dev/smb_os/inventory_graph_worker.py:243-246`).
- Portfolio: facts frozen at run start (`custom_addons/agentic_smb_replenishment/models/portfolio.py:56`), refusal when they change (`:111`).
- Digest is SHA-256 of canonical JSON (`custom_addons/agentic_smb/models/control_record.py:37-42`).

Where the model must copy server-known values today (each is a field of the structured output that the server then compares):

| Flow | Copied fields | Prompt that asks for the copy | Schema | Server check |
|---|---|---|---|---|
| Replenishment (own) | `task_ref`, `facts_hash`, `evidence_refs` (= [task_ref, environment_ref]); for `receive` also `arrival_ref` and quantity | `dev/smb_os/replenishment_worker.py:33`, `:49`; correction text `:147` | `dev/smb_os/replenishment_schema.py:8-16` | `replenishment.py:719-727` (`invalid_replenishment_decision`) |
| Studio inventory graph | same | `dev/smb_os/inventory_graph_worker.py:32` | `ReplenishmentDecision` (`:128`) | same, plus control trace (`studio_control.py:292-298`) |
| Portfolio | `monitor_ref`, `facts_hash`, `evidence_refs` = [monitor_ref] | `dev/smb_os/portfolio_worker.py:31` | `dev/smb_os/portfolio_schema.py:19-25` | `portfolio.py:85-90` |
| Synthetic goal | `observed_goal_revision`, `amount_minor`, `evidence_refs` | `dev/smb_os/i3_worker.py:32-35` | `i3_worker.py:40-46` | worker check `i3_worker.py:177-180` (`decision_evidence_mismatch`) |
| `sales.settlement` draft | `captured_minor`, `refunded_minor`, `net_minor`, `difference_codes`, `verdict`, `evidence_refs` (policy ref, reconcile ref) | `sales.settlement.json:48` | `sales.settlement.json:50-105` | `pack_handlers.py:114-134` (`draft_disagrees_with_facts`) |
| `pos.sales` draft | `completed_minor`, `sale_minor`, `unprojected_minor`, `difference_codes`, `verdict`, `evidence_refs` | `pos.sales.json:42` | `pos.sales.json:44-99` | `pos_sales_rules.py:411-421` (`check_close_note`) |

In the two generic packs every field except `summary` is a deterministic function of the frozen facts (`pack_handlers.py:114-121`, `pos_sales_rules.py:402-408`): the model adds information only in `summary`.

"Comparison with recorded model calls": replenishment, portfolio and authoring accept a decision only if it equals, exactly, the `args` of one recorded model-output tool call with the decision's name (`replenishment.py:731-736`, `portfolio.py:91-95`, `custom_addons/agentic_smb/models/authoring.py:118-121`). The generic pack runtime does not do this comparison: `_trace_ready` only matches each call's usage with an input and an output event (`pack_runtime.py:251-262`), and `_draft` validates against facts, not against the recorded output (`pack_runtime.py:264-289`).

---

## 2. Run protocol

### 2.1 States and ownership

- `smb.pack.run`: `pending -> running -> verified | stopped | failed` (`pack_runtime.py:21`, `:63`). Created by a manager (`_new`, `:133-143`) or a schedule (`custom_addons/agentic_smb/models/pack_schedule.py:244-249`). `_begin` moves `pending -> running`, sets `actor_id` to the calling worker and fixes `execution_kind` and SDK versions (`pack_runtime.py:164-185`). A second `_begin` from the same worker with the same versions logs `pack.resumed` (`:178-181`). Every later call requires the same worker (`_owned`, `:122-131`).
- Replenishment run: `running -> verified | blocked | failed` (`replenishment.py:687-688`); one running run per task (`:444-445`); a run starts only when facts changed since the last decision (`_decision_due`, `:425-426`, `:449-450`).
- Routes are one dispatcher per record kind: generic `custom_addons/agentic_smb/controllers/pack_runtime.py:11-41` (`begin`, `tool`, `reserve`, `event`, `draft`, `evaluate`, `finish`, `read`); replenishment `custom_addons/agentic_smb_replenishment/controllers/replenishment.py:28-66` (`read`, `reserve`, `event`, `settle`, `unknown`, `apply`, `finish`, `recover`) plus `park`/`supersede` (`custom_addons/agentic_smb_replenishment/controllers/studio_control.py:30-45`).

### 2.2 Checkpoints and resume

- Generic worker: LangGraph `PostgresSaver` checkpoints per `thread_id = run_ref` (`dev/smb_os/pack_worker.py:137`, `:147`, `:185-187`). On restart it resumes from the checkpoint when one exists (`:151`). If finishing fails, the run stays `running` and the next worker resumes (`:160-165`). Read results are frozen on the server, so a re-run read returns the same facts (`pack_runtime.py:196-197`); a re-sent draft with the same payload returns the same draft (`:279-282`); idempotency keys back every write (`control_record.py:105-122`).
- Replenishment worker: `recover` reads the checkpoint's `structured_response` and re-applies that same decision without a new model call, or reconciles an already-committed receipt (`dev/smb_os/replenishment_worker.py:152-191`; server `_recover`, `replenishment.py:860-867`). Crash switches exist for tests (`--crash-after-apply`, `--crash-before-apply`, `replenishment_worker.py:307-309`, `:237-239`, `:259-261`).
- Studio inventory graph: resumes the graph from its checkpoint; a committed effect is verified by resuming, never by another model call (`dev/smb_os/inventory_graph_worker.py:194-248`).

### 2.3 Waiting and pausing that exist today

There is no pause inside a model run that waits for a person. The waits that exist are between runs or after the run:

1. Owner approval of a generic draft: after `verified` (`pack_runtime.py:321-323`), the effect waits as `pending` up to 24 hours (`pack_effect.py:31`, `:145-151`). The run is already finished; the approval does not resume any model step.
2. Owner approval of a replenishment purchase: the order run ends `verified`; the task becomes `waiting` with reason `approval_pending` (`replenishment.py:562-565`). After approval the task facts change, and the next decision run starts from fresh facts (`approval.py:149-151`; `_after_effect` hides the confirmation from the model, `replenishment.py:529-536`). A later `wait` decision keeps the task waiting (`replenishment.py:791-793`).
3. Studio `wait` node: the run writes a `park_receipt` and closes its segment; the backedge `recheck` goes to graph END and the next durable run resumes at `workflow_cursor` (`studio_control.py:309-338`, `dev/smb_os/inventory_graph_worker.py:166-168`, `:181-184`). Timer rechecks without model calls are "observations" (`studio_control.py:103-158`).
4. Signed receipts for sent effects (`pack_effect.py:327-364`) and the executor's lookup-before-resend (`dev/smb_os/pack_executor.py:1-7`).
5. Authoring requests can `finish(..., 'paused')`, which keeps the request `running` and only ends the lease (`custom_addons/agentic_smb/models/authoring.py:242-261`, `:257`). This is the closest existing shape to a resumable pause.

### 2.4 Retry and repair paths

- `repair_budget_decision` (`dev/smb_os/replenishment_worker.py:133-149`): only for the error `purchase_budget_exhausted`, only when no effect was committed, no call is unresolved and the call count is below `max_calls` (`:134-139`). It writes a checkpoint event (`:140-141`) and calls `execute` again on the same run and thread with a fixed correction message that tells the model to choose `fail` and to keep the same identifiers (`:142-148`). It is used once (`correction` guard at `:279`) and from recovery (`:183`).
- `invalid_replenishment_decision` (identifier miscopy) has no repair: the run fails and the goal ends `failed` with `inference_or_execution_failed` (`replenishment.py:846-855`; test `custom_addons/agentic_smb_replenishment/tests/test_replenishment.py:381-389`, whose comment names the miscopy case at `:384`).
- Generic runtime: no repair path; any exception finishes `failed` (`pack_worker.py:160-165`). `ToolStrategy(..., handle_errors=False)` means a schema error is not retried by the SDK (`pack_worker.py:110`, `replenishment_worker.py:250`).
- Model usage that is not settled blocks further reservations (`model_usage_unresolved`, `pack_runtime.py:227-228`; `agent_inference.py:50-51`).

### 2.5 What a "question" pause would need (findings, not yet design)

- A run status (or sub-state) that is neither running nor terminal, because `_owned(running=True)` refuses non-running runs (`pack_runtime.py:129-130`) and `END_STATES` are terminal (`:21`).
- A stored question record tied to the run, its checkpoint and its frozen facts, and an answer that is written by a person, not by the worker (today every run write is by the worker that owns it, `:127-128`).
- A resume path that does not re-read or change frozen facts silently: today a resumed graph continues from its checkpoint (`pack_worker.py:151`), and replenishment refuses when facts change (`replenishment.py:749-750`).
- Budget accounting across the pause: reservations are per run (`pack_runtime.py:204-238`), so the resumed model call must count against the same run budget.
- A lease release while paused: the generic worker holds a tenant lease while serving (`dev/smb_os/pack_worker.py:173-178` via `tenant_runtime.serving`), so a pause must end the worker process cleanly and let a later worker resume. Note also that `_begin` refuses a different worker or SDK version set for a running run (`pack_runtime.py:178-180`), so a run paused for days must either keep the same worker account and versions or the rule must allow a hand-over.

---

## 3. Store/tenant permission checks, call limits, run records

### 3.1 Identity and scope

- Service routes require a bearer API key (`auth='bearer'`, scope `smb_control`) and refuse a browser session (`custom_addons/agentic_smb/controllers/control.py:17-19`). The role group is checked per route (`:20`, `role()` at `control_record.py:69-72`): `worker` for runs (`controllers/pack_runtime.py:41`), `manager` for new runs and schedules (`:71`), `executor` for sends (`controllers/pack_effects.py:87`).
- Service accounts are API-key-only users with exactly the groups of their role (`saas/infrastructure/odoo_scripts/_prelude.py:15-24`, keys `:27-40`; roles `saas/config/service_roles.json:1-10`).
- Every record access goes through `_scope()`: record ACL, store ACL, the user must be a store member, and the record's company must be among the user's companies (`control_record.py:156-164`). Access rows restrict pack runs, calls, drafts, effects and receipts to company and store members (`custom_addons/agentic_smb/security/ir.access.csv:171-188`). There are no XML record rules (no `ir.rule` in `custom_addons`); the domain column of `ir.access.csv` carries them.
- Writes go only through `_make`/`_set`, which use `sudo()` after the caller's checks (`control_record.py:137-154`).
- Run ownership: only the worker that began a run may continue it (`pack_runtime.py:127-128`, replenishment `replenishment.py:694-701`).

### 3.2 Where `sudo()` is used in tool code

- Generic read handlers read source records with `sudo()`: connection and reconcile job (`pack_handlers.py:78-83`, `:87-90`), POS connection and job (`pos_sales_pack.py:23-24`, `:58`). Scope is enforced only by the subject check that the connection belongs to the run's store (`pack_handlers.py:87-90`, `pos_sales_pack.py:31-36`) and is done at run creation (`pack_runtime.py:145-155`).
- Replenishment facts read stock and purchase with `sudo()` scoped to the task's company and warehouse (`replenishment.py:374-384`), but it creates and confirms purchases as the goal owner (`_owner_env`, `replenishment.py:490-491`, `:551-560`; approval `approval.py:145-146`), so Odoo's own purchase rights of the owner apply to the effect.
- Pack module state and settings are read with `sudo()` (`tool_pack.py:19-31`).

### 3.3 Who delegated the work, and how that is checked today

- Replenishment: the task stores `owner_id` (`replenishment.py:264`); creating a task requires the environment owner with group `group_replenishment_manager` (`:317-318`), which implies store manager, stock manager and purchase manager (`custom_addons/agentic_smb_replenishment/security/groups.xml:2-5`). Every effect re-checks `_authorized()`: owner active, still a store member, company, and still in that group (`replenishment.py:344-348`, `_guard` `:350-359`). Only the owner decides approvals (`approval.py:119-120`).
- Authoring: the request runs "as" its owner; `_principal()` re-checks that the owner is active, a manager and can read the definition (`authoring.py:74-82`).
- Delegation for sends: `_usable_for` re-checks that the grantor is active, a store member, a manager, can read the store, and that tool, counterparty and amount are inside the grant (`custom_addons/agentic_smb/models/control_delegation.py:46-68`).
- Generic pack runs do not record who asked for the run. `smb.pack.run` has `actor_id` = the worker (`pack_runtime.py:64`, `:175`) but no requester field; the requester appears only as `actor_id` of the `pack.created` event (`pack_runtime.py:161`, `control_record.py:172-182`). A scheduled run has only the schedule's `enabled_by_id` (`pack_schedule.py:52`, `:204`). So no job-function check is possible for generic runs without a new field.

### 3.4 Call limits and budgets for tools

- Model calls per generic run: `max_calls` from the pack (1 to 4) (`pack_runtime.py:160`, `tool_pack_contract.py:107`); token and cost limits are `max_calls` times the profile's worst case (`pack_runtime.py:204-217`); `_reserve` refuses past these limits or with unresolved calls (`:219-238`).
- Replenishment: 4 calls and 6000 micro-USD per run (`agent_inference.py:38-41`, `:53`), 8 runs and `inference_cost_limit_micro` (default 24000) per task (`replenishment.py:451-452`, `:290`).
- Tool calls: no server-side count of read-tool calls exists for generic runs, because each read is a fixed node that runs once (`pack_compiler.py:80-82`) and repeats return the frozen value (`pack_runtime.py:196-197`). For `i3_worker` the SDK middleware limits tool calls to 4 (`dev/smb_os/i3_worker.py:163-164`); this is worker-side only.
- Business budget and delegation for sends: `pack_effect.py:233-237`, `:299-307`.

### 3.5 Run records

- Every state change writes an immutable `smb.control.event` with actor, request id and payload (`control_record.py:172-182`, `custom_addons/agentic_smb/models/control_event.py:4-21`). Pack events: `pack.created`, `pack.started`, `pack.resumed`, `pack.tool.read` (with `evidence_ref`), `pack.model.reserved`, `pack.model.settled`, `pack.draft.created`, `pack.finished` (`pack_runtime.py:161`, `:177`, `:181`, `:201`, `:235`, `:367`, `:287`, `:320`) and `pack.effect.*` (`pack_effect.py:141-143`).
- The worker sends LangChain callbacks as trace events (`dev/smb_os/agent_trace.py:53-94`; kinds validated at `agent_runtime.py:10-18`). `finish(verified)` requires the trace of every call (`pack_runtime.py:251-262`, `:311`).
- Generic pack events have no foreign key to the run: `_trace_ready` loads every event of the store with `sudo()` and filters by `payload.run_ref` in Python (`pack_runtime.py:253-254`). Replenishment events have `replenishment_run_id` (`replenishment.py:884-895`).
- Screens compute run text from stored values only (`pack_runtime.py:76-105`, `custom_addons/agentic_smb/pack_run_view.py`).

---

## 4. Recommended design (judgment)

Everything in this section is a recommendation from reading the code. Facts it rests on carry path:line; the design itself is judgment and has not been built or run.

### 4.0 Two findings that shape every item

- F1. A pack version bump invalidates every compiled asset of that pack. `PackCompilation._validate` recompiles the stored definition with the current registry and requires the same manifest and hash (`custom_addons/agentic_smb/models/pack_builder.py:63-68`), and the bundle contains `pack_version` (`custom_addons/agentic_smb/models/pack_compiler.py:113`). A run of a published asset validates the compilation first (`pack_runtime.py:42-51`). A new publication needs a new verified real-model run of exactly that compilation (`pack_builder.py:101-106`). So any change that bumps a pack version forces a new real-model evidence run per installed workflow.
- F2. The agent block (system prompt and decision schema) is not part of the bundle (`pack_compiler.py:109-114`). The worker receives it from the current registry with each run (`pack_runtime.py:326-333`, `dev/smb_os/pack_worker.py:88-92`). So changing a pack's decision schema without a version bump changes what a published asset does without changing its hash, and nothing records which schema a run used. Recommendation: record `agent_hash = digest(pack.agent)` on each run at `_open` (`pack_runtime.py:157-162`) and require at publish that the evidence run's `agent_hash` equals the current one. This makes protocol changes (I1, I10) visible and testable without F1's mass invalidation.

### 4.1 I1: the server fills identifiers; the model returns only the action and the explanation

Protocol change:
- Split every decision into a model part and a server part. The model part is what only the model can decide: replenishment `action`, `quantity`, `arrival_ref`, `summary`; portfolio `lines`, `summary`; generic packs `summary` only (every other field is computed from facts, `pack_handlers.py:114-121`, `pos_sales_rules.py:402-408`). The server part is `task_ref`, `facts_hash`, `evidence_refs` (replenishment, `replenishment.py:719-727`), `monitor_ref`, `facts_hash`, `evidence_refs` (portfolio, `portfolio.py:85-90`), and the amounts, codes, verdict and evidence refs (generic packs).
- Add a field `decision_protocol` (integer, readonly) on `smb.replenishment.run`, the portfolio run and `smb.pack.run`, set by the server at run start from a code constant (`replenishment.py:453-455`, `portfolio.py:56`, `pack_runtime.py:157-162`). Do not put it into the model profile, because a Studio run takes its profile from the compiled asset (`studio_control.py:40-41`) and a profile change would alter compiled definitions.
- Protocol 2, replenishment: `_decision_ready(model_part)` checks the model part (action in the mode's actions, quantity, arrival_ref, summary length), then requires exactly one recorded model-output tool call with the new decision name whose `args == model_part` (the same comparison as today, `replenishment.py:731-736`), then builds `decision = dict(model_part, task_ref=..., facts_hash=run.facts_hash, evidence_refs=[task_ref, environment_ref])`. `_apply` keeps its facts check (`replenishment.py:749-750`) and stores the full decision in `result` (`:802`), so receipts, screens and the `_finish` comparisons (`:839-843`) keep working. `facts_hash` is still enforced: the server takes it from the run and still compares live facts with it.
- Protocol 2, generic packs: the draft route accepts `{'summary': ...}` (and later any free-text fields a pack declares), and the draft handler merges it with `expected_note(facts)` / `close_note(...)` (`pack_handlers.py:125-134`, `pos_sales_rules.py:411-421`). The stored draft keeps the full shape, so evaluators (`pack_handlers.py:138-149`, `pos_sales_pack.py:79-92`), the send handler (`pack_handlers.py:152-158`) and effect hashing (`pack_effect.py:187-197`) are unchanged. Add the missing comparison with the recorded model output: `_draft` should require one `PackDecision` tool call (`dev/smb_os/pack_worker.py:92`) whose args equal the model part, as replenishment does. Today `_draft` has no such check (`pack_runtime.py:264-289`).
- Keep `verdict` server-computed. It is derived from `is_match` (`pack_handlers.py:118`), so letting the model choose it adds only a failure mode.

Compatibility with recorded calls:
- Old runs keep protocol 1. `_decision_ready` branches on `decision_protocol`, so `_validate_studio_evaluation`, which re-checks historic runs (`studio_control.py:180`), still accepts evidence recorded with full decisions. Old runs and events are not rewritten (events are immutable, `control_event.py:20-21`).
- Use a new tool-call name for protocol 2 (for example `ReplenishmentChoice`) rather than changing the fields of `ReplenishmentDecision`. Reasons: the server finds the proposal by name (`replenishment_schema.py:19-20`, `replenishment.py:734`), and checkpoints store the pydantic object by class (`dev/smb_os/replenishment_worker.py:85`) and are decoded during recovery (`:160-165`); a field change to the same class with `extra='forbid'` (`replenishment_schema.py:9`) could break recovery of runs in flight across a deployment. Keep the old class importable for decoding old checkpoints.
- Generic packs: change the agent block's `decision_schema` to `{summary}` without a pack version bump (F1), add `agent_hash` on the run (F2), and run one new real-model evidence run per pack before relying on it.

Migration of prompts and tests:
- Prompts: `dev/smb_os/replenishment_worker.py:33`, `:49` and the correction text `:147`; `dev/smb_os/inventory_graph_worker.py:32`; `dev/smb_os/portfolio_worker.py:31`; `sales.settlement.json:48`; `pos.sales.json:42`; optionally the synthetic `dev/smb_os/i3_worker.py:32-35`. Remove "Copy ... exactly"; give identifiers to the model only as context, or not at all.
- Schemas: `dev/smb_os/replenishment_schema.py:8-28`, `dev/smb_os/portfolio_schema.py:19-25`, and the two pack `decision_schema` blocks.
- Workers: `apply` and `finish` send the model part (`replenishment_worker.py:236`, `:266`; `inventory_graph_worker.py:94`, `:230`). `repair_budget_decision` keeps working; its correction text loses the identifier sentence (`replenishment_worker.py:147`).
- Test helpers that build full decisions: `custom_addons/agentic_smb_replenishment/tests/common.py:167-185` (`decision`, `trace_decision` record `ReplenishmentDecision` args). Add protocol-2 variants and keep protocol-1 tests for old runs. The miscopy test (`test_replenishment.py:381-389`) becomes "a model part with an extra identifier field is refused" for protocol 2.
- Repair retry: with identifiers removed, the remaining repairable refusals are business refusals (budget, quantity). Keep `repair_budget_decision` as the single bounded retry (`replenishment_worker.py:133-149`); a general identifier-correction retry is no longer needed.

### 4.2 I9: ask and continue

Question record (a new control record, for example `smb.agent.question`, inheriting `smb.control.record` for store scope, immutable writes and events, `control_record.py:125-182`):
- Links: run kind and run reference, `store_id`, `requested_by_id` (the person who delegated the run, see 4.5), `asked_by_id` (the worker), `facts_hash` at the time of asking, checkpoint reference.
- Content: `kind` (`one_time_fact` or `rule`), `question` (model text, 1 to 600 characters), optional `options` (identifier and label each), `rule_kind` and `rule_key` for a rule question, `audience_groups` (job functions that may answer).
- Answer: structured `answer` (a chosen option, or a bounded value validated by the rule kind), `answered_by_id`, `answered_at`; `proposed_rule` (what the Agent suggests to remember) with its own status.
- States in an Odoo-free table file like `pack_effect_states.py:22-28`: `open -> answered | withdrawn | expired`, `answered -> consumed` (the run read the answer). Rule proposal: `proposed -> confirmed | rejected`. Expiry by a scheduled job like `pack_effect.py:159-172`.

Pause and resume:
- Add `waiting_answer` to `smb.pack.run.status` (`pack_runtime.py:63`). It must also go into the schedule's `UNFINISHED` (`pack_schedule.py:24`); otherwise `_states` treats the target as ended without success and starts another run (`pack_schedule.py:84-91`). `_due` must skip runs in `waiting_answer` until the question is answered (`pack_schedule.py:117-135`).
- Worker: an `ask_person` tool for the model (or a fixed question node). The worker records the question through a new route `runs/<ref>/ask`, which moves `running -> waiting_answer`, and exits cleanly. LangGraph `interrupt()` with the existing `PostgresSaver` checkpoint (`pack_worker.py:137`, `:185-187`) can hold the graph position; no worker uses `interrupt` today (no match in `dev/smb_os`).
- Resume: an answered question makes the run due again. `_begin` accepts `waiting_answer` only with an answered question, moves the run back to `running` and logs `pack.resumed_after_answer`. It must accept a new worker instance of the same service account; today a running run is accepted only from the same user with the same SDK versions (`pack_runtime.py:178-181`).
- Facts on resume: for the generic runtime, freeze the answer as one more fact entry (`answer:<question_ref>`) through the same freezing as reads (`pack_runtime.py:187-202`), so `facts_hash` covers the answer, and keep the evaluator's re-check of earlier reads. For replenishment, whose facts are frozen at start and must not change (`replenishment.py:749-750`), do not resume the same run: end it `verified` with a `wait` effect and reason `question_pending` (like `approval_pending`, `replenishment.py:562-565`, `:791-793`), and let the next run start from fresh facts that include the answer.
- Budget: the resumed model call reserves against the same run (`pack_runtime.py:219-238`). `max_calls` is at most 4 per pack (`tool_pack_contract.py:107`); allow one question per run at first and count its call.

Answer to rule:
- Depends on I6; the business rule layer does not exist yet (`docs/design/b2b-custom-package/diagnosis-20261120.md:174`, `:185`). Until it exists, support only `one_time_fact` answers.
- With I6: a `rule` answer is written to the rule layer as a new rule revision by the person who answered (their identity and group check), with a reference to the question. An Agent-proposed rule is stored as `proposed` and is never returned by rule read tools until a person with the rule kind's edit group confirms it. Existing patterns: knowledge renditions are not used until reviewed (`custom_addons/agentic_smb/models/knowledge.py:128`, `:160-167`, `:188-189`), and authoring's `suggest_only` mode keeps proposals apart from applied changes (`authoring.py:30`, `:112-122`).

Who can answer:
- A store member (`control_record.py:156-164`) who is the run's requester or holds every group in `audience_groups`; never a service account (worker, executor, MCP client). Money questions follow the owner-only rule of purchase approvals (`approval.py:119-120`).
- Questions appear in the same inbox as approvals, with an expiry and a reason when withdrawn.

### 4.3 I10: broad read tools with arguments

Contract:
- Add optional `arguments` (a restricted JSON schema) and `limits` (`max_rows`, `max_bytes`) to a read tool. `_tool` accepts only an exact key set today (`tool_pack_contract.py:78-80`), so this is a contract change; keep version-1 files valid by making both keys optional. Allowed argument types should be few and checked by a small validator in the contract: date; date range of at most 31 days (as `pos_sales_rules.py:45`); list of at most N references matching `identifier()` (`control_record.py:45-48`); enum; bounded integer. No free field lists, domains or SQL.
- Allow read-only packs. Every pack needs at least one action and one evaluator today (`tool_pack_contract.py:205-206`, `:214-215`), so packs such as `sales.read` or `accounting.read` cannot be declared. Add a pack flag (for example `"kind": "reads"`) that waives both.
- Split read packs by Odoo module so `requires_modules` gates them (`tool_pack_contract.py:319-331`): sale orders (`sale`), partners (`base`), products and stock (`stock`), purchases (`purchase`), invoices (`account`).

Handlers:
- New handler signature `(env, run, args)`; keep `(env, run)` handlers through an adapter.
- Read as the requester, not with `sudo()`: the requester's user and the store's company, so Odoo ACL and record rules decide which sale orders, purchases and invoices are visible. Pack reads use `sudo()` today and rely on the subject check (`pack_handlers.py:78-90`, `pos_sales_pack.py:23-36`); that is acceptable for one fixed reconciliation record, not for broad reads.
- Return a fixed, whitelisted field set per tool, stable ordering, `total_count`, `truncated`, and a per-read `scope_hash` built from the returned record ids and `write_date` (the same idea as `scope_manifest_hash`, `pos_sales_pack.py:61-62`, `:88`). Cap every free-text field (partner names, order notes, product names) and mark it as data.

Fact fixing for argument-dependent reads:
- Freeze per `(tool_key, canonical args)`: key `tool_key + '#' + digest(args)[:16]` in `run.facts`, value `{tool, args, result, evidence_ref, scope_hash}`. `_read_tool` keys only by `tool_key` today (`pack_runtime.py:191-200`); the same freeze-once rule applies per key, and `facts_hash` stays `digest(facts)` (`:199-200`).
- `evidence_ref` is made by the server (`read:<run_ref>:<n>`), so the model never has to copy or invent one (fits I1).
- The evaluator or the effect re-reads each frozen read's scope hash and refuses when records changed, as the reconciliation evaluators do (`pack_handlers.py:144-146`, `pos_sales_pack.py:87-88`).
- Per-run limits in `_read_tool`: number of reads (for example 8), total frozen bytes (for example 24 KB), per-tool `max_rows`. Each read writes an event with tool, args hash, row count, bytes and evidence ref (extending `pack.tool.read`, `pack_runtime.py:201`).

How the model chooses tools in the generic runtime:
- Keep `smb-pack-1` unchanged for existing assets (F1). Add compiler `smb-pack-2` (definition schema 7) where the agent node config has `tools` (optional read tool keys) next to `instruction` (today exactly `{'instruction'}`, `pack_compiler.py:71-73`); fixed read nodes remain for required reads (`:80-82`).
- Worker: build optional read tools with argument schemas from the declaration (`dev/smb_os/pack_tools.py:35-51`, today always `NoArguments`) and pass them to `create_agent` instead of `[]` (`pack_worker.py:109-111`), with `ToolCallLimitMiddleware` as in `i3_worker.py:163-164`.
- Server: `_draft` completeness becomes "required reads present" (today all read nodes, `pack_runtime.py:273-274`); `_trace_ready` additionally requires that every optional frozen read matches a `tool.end` event, as `agent_inference.py:86-88` does for replenishment.
- Input limit: the worker refuses more than 8000 bytes (`pack_worker.py:33`, `:51-55`), which broad reads will reach quickly. The diagnosis asks for a token limit (`diagnosis-20261120.md:178`); that change belongs with the model gateway and budget investigation.

### 4.4 I11: MCP access path

Placement (judgment: an Odoo controller in a new module, for example `agentic_smb_mcp`):
- Odoo already authenticates scoped bearer API keys and switches the request to the key's user (`odoo/addons/base/models/ir_http.py:342-353`), and the control routes already refuse browser sessions (`custom_addons/agentic_smb/controllers/control.py:17-19`). An endpoint such as `/smb/mcp/v1` (`type='http'`, `auth='bearer'`, a new scope `smb_mcp`) can serve MCP's JSON-RPC methods (`initialize`, `tools/list`, `tools/call`) without session state, call the same models in the same transaction, and reuse the error mapping of `_control_call` (`controllers/control.py:13-34`).
- A separate process (MCP SDK) would add a second identity hop and a second place for limits; use it only if streaming notifications become necessary. Tool calls need no streaming.

Auth per store and user:
- The key belongs to a real person, never to a service account. The person creates it on a screen (Odoo API keys with scope `smb_mcp` and an expiry, generated the way `saas/infrastructure/odoo_scripts/_prelude.py:27-40` generates service keys).
- A new control record, for example `smb.mcp.client`, binds the key's user to one store and holds the allowed packs and tools, limits and expiry. Each call is checked with `_scope` (`control_record.py:156-164`), `enabled_packs` (`tool_pack.py:34-38`) and the job-function check (4.5).

Mapping of tool packs to MCP tools:
- `tools/list` = the enabled packs' read tools with their `arguments` schemas (I10), plus draft tools exposed as `propose_*`. Never list send tools (already excluded from `action_tool_keys`, `tool_pack_contract.py:135-138`), and never list `virtual` or `synthetic` actions that change native documents directly (replenishment `apply` creates purchases, `replenishment.py:538-570`).
- Session: a new control record, for example `smb.mcp.session`, holds frozen reads (`facts`, `facts_hash`) and proposals, so the same freeze and validation rules apply. Existing handlers use only `run.subject`, `run.facts` and the store (`pack_handlers.py:78-83`, `:125-134`), so a session with those attributes can reuse `READ_HANDLERS` and `DRAFT_HANDLERS`. `smb.pack.run` itself is a poor fit because it requires a compiled asset (`pack_runtime.py:60`) and a model budget (`:68`).
- A proposal becomes a draft record and enters the existing approval path: `smb.pack.effect` for send tools (`pack_effect.py:176-214`), or a draft purchase with `smb.replenishment.approval` for purchase proposals (`approval.py:97-110`), with the key owner as requester. Confirmation always goes through the owner screens (`diagnosis-20261120.md:270`).

Limits, approvals and budget:
- Call limits per client (per minute and per day) and per session (reads, bytes), counted in the database so all Odoo workers share them, refused with fixed codes.
- No model budget applies to external Agents, whose model is not ours; the business budget and delegation still apply at approval and send (`pack_effect.py:233-237`, `:299-307`).
- Every MCP call writes a control event (tool, args hash, result bytes, evidence refs, client reference), so the run record screen can show external work next to internal runs.

Operating chat ("ask and delegate") in the same chat screen as workflow building:
- Reuse the authoring request pattern: queued request, worker lease and token, budget, trace, proposal compared with the recorded model output, nothing applied until the person accepts (`authoring.py:19-47`, `:124-136`, `:142-163`, `:226-239`).
- `ask`: the worker may call only I10 read tools; the answer cites server-made evidence refs. `delegate`: the worker returns a structured proposal (for example "create a replenishment goal with target X"), the person confirms it on a card, and the confirmation calls the existing server method as that person (for example `smb.replenishment.task._new`, `replenishment.py:309-342`), so the existing role checks apply.

### 4.5 Job-function scope check

Where the requester is known today: replenishment goals (`owner_id`, `replenishment.py:264`; group check `:317-318`; re-check `:344-359`), monitors (`custom_addons/agentic_smb_replenishment/models/monitor.py:41`, `:173-180`) and authoring (`authoring.py:74-82`). Generic pack runs record no requester (`pack_runtime.py:64`, `:175`); scheduled runs have only the schedule's `enabled_by_id` (`pack_schedule.py:52`).

Recommendation:
1. Record `requested_by_id` on every run kind: `smb.pack.run._new` takes `env.uid` (`pack_runtime.py:133-143`); a scheduled run takes the schedule's `enabled_by_id` (`pack_schedule.py:204`, `:244-249`); an MCP session takes the key owner; a chat request its author.
2. Declare job functions per tool in the pack file as Odoo-free names (`sales`, `purchase`, `inventory`, `accounting`) and map them to Odoo groups in the Odoo module: `purchase.group_purchase_user` (`addons/purchase/security/purchase_security.xml:10`), `stock.group_stock_user` (`addons/stock/security/stock_security.xml:9`), `sales_team.group_sale_salesman` (`addons/sales_team/security/sales_team_security.xml:8`), `account.group_account_invoice` or `account.group_account_readonly` (`addons/account/security/account_security.xml:54`, `:49`).
3. Enforce in three places:
   - Run admission (`_new`, schedule `_new` and `_enable`, MCP session open, chat delegate): refuse with a fixed code when the requester lacks the job function of any tool the asset holds. The success criterion "a person without purchase function cannot get a purchase draft" (`docs/design/b2b-custom-package/overall-direction-20261120.md:191`) then shows early, on the screen where the work is delegated.
   - Every tool call (`_read_tool`, `_draft`, MCP calls, `_apply`): re-check that the requester is still active, a store member and in the group, as `_authorized()` does per effect (`replenishment.py:344-348`) and `_usable_for` does for delegations (`control_delegation.py:56-64`). Permissions can be removed while a run waits (I9).
   - Approval and send: the approver must also hold the job function of the effect. Today `_approve` requires only the store manager role (`pack_effect.py:220`); purchase approvals require the goal owner (`approval.py:119-120`).
4. Run reads as the requester (4.3), so record rules give the data-level part of the same check. Keep `sudo()` for control records only (`control_record.py:147-154`).

Replenishment already meets the purchase criterion: creating a goal needs `group_replenishment_manager` (`replenishment.py:317-318`), which implies purchase manager (`custom_addons/agentic_smb_replenishment/security/groups.xml:2-5`), and purchases are made in the owner's environment (`replenishment.py:490-491`, `:551-560`).

---

## 5. Risks and what cannot be verified by reading code

### 5.1 Prompt injection through customer data

- Today the model reads little free text: reconciliation results, codes and a sample of POS differences (`pos_sales_pack.py:55-70`), and inventory numbers (`replenishment.py:379-405`). Every prompt says supplied text is data, not permission (`sales.settlement.json:48`, `pos.sales.json:42`, `dev/smb_os/replenishment_worker.py:33`, `dev/smb_os/inventory_graph_worker.py:32-33`). The structural defenses are stronger than the prompts: the generic model has no tools (`pack_worker.py:109-111`), drafts must equal values computed from facts (`pack_handlers.py:125-134`, `pos_sales_rules.py:411-421`), and every external effect needs the owner (`pack_effect.py:218-240`) and a re-check at send (`pack_effect.py:284-313`).
- I10 brings in much more free text (partner names, order notes, product names, later pasted messages). An injected instruction can then steer which reads the model calls (more data read, more cost) and what the summary says. With I1 the summary is the only model-written field of a generic draft, and the summary of a settlement note is part of the sent message (`pack_handlers.py:152-158`), so an injected sentence can reach the mailbox if the owner approves without reading. Mitigations: cap free-text fields in read results (4.3), show the summary to the owner as model text (`pack_effect.py:96-101` already shows the message), keep the per-run read limits, and never let read results add tools or arguments.
- I9 question text is model-written and shown to a person. An injected question could ask the owner to do something outside the system (for example pay a supplier). Show questions as Agent text with the run's facts, limit answers to declared options or validated values, and never let an answer change permissions, budgets or delegations.
- I11 gives external Agents the same reads. Their prompts and models are outside our control (`diagnosis-20261120.md:270`). Customer personal data (partner phone, email, address) leaves our system through them; the field whitelist should leave these out by default and the client record should name what is shared.

### 5.2 Larger prompts and cost

- The worker refuses more than 8000 bytes of model input (`pack_worker.py:33`, `:51-55`; `i3_worker.py:103-115`). Broad reads will reach this quickly; the POS read already samples differences to stay below it (`pos_sales_pack.py:18-20`).
- Reservations are worst-case per call (`pack_runtime.py:213-217`, profile `agent_profile.py:5`), and a model-chosen read costs one more model round trip. With `max_calls` at most 4 (`tool_pack_contract.py:107`), two optional reads plus the decision already use 3 calls; a question (I9) uses another.
- Replenishment limits are 4 calls and 6000 micro-USD per run (`agent_inference.py:38-41`, `:53`) and 8 runs or 24000 micro-USD per task (`replenishment.py:451-452`, `:290`). More reads and questions make these limits bind earlier; the model gateway and budget investigation should set the new values.
- MCP calls cost no model money on our side but cost Odoo CPU and database reads; per-client limits are needed from the first release.

### 5.3 Other risks found in the code

- Migration (F1, F2 in 4.0): a pack version bump invalidates all compiled assets of that pack (`pack_builder.py:63-68`, `pack_compiler.py:113`), and a schema change without a bump is not recorded on runs (`pack_runtime.py:326-333`).
- Schedules and a new run status: a status outside `UNFINISHED` (`pack_schedule.py:24`) makes the schedule start another run for the same target (`pack_schedule.py:84-91`).
- Trace lookup cost: `_trace_ready` loads all control events of the store and filters in Python (`pack_runtime.py:253-254`). More events per run (reads, questions, MCP calls) make this slower over time; a run foreign key with an index, as replenishment has (`replenishment.py:884-895`), avoids it.
- Switching reads from `sudo()` to the requester can refuse reads that work today, for example when the requester cannot read the reconcile job or connection records; access rows restrict control records to company and store members (`custom_addons/agentic_smb/security/ir.access.csv:171-188`).
- Run hand-over: `_begin` refuses a different worker user or SDK versions for a running run (`pack_runtime.py:178-181`); a long pause (I9) across a deployment would hit this.
- Store and company: a store belongs to one company (`custom_addons/agentic_smb/models/smb_store.py:17-20`) but Odoo sale, purchase and invoice records have no store field, so broad reads scope by company (and warehouse where it exists). Two stores in one company would see each other's documents.
- Approval fatigue: more drafts, proposals and questions in the owner's inbox can lead to approvals without reading.

### 5.4 What cannot be verified by reading code

- Whether removing the copied identifiers removes the miscopy failures (2 of 11 decisions in project memory) needs real-model runs; the diagnosis also lists it as not verified (`diagnosis-20261120.md:289`).
- How well the model chooses read tools and arguments, how many calls it needs, and the real token counts and costs.
- Whether LangGraph `interrupt()` resume works with `create_agent` structured output and the pinned versions (`dev/smb_os/requirements-agent.lock:365-411`: langchain 1.4.9, langgraph 1.2.20, langgraph-checkpoint-postgres 3.2.0) and the current serializer (`replenishment_worker.py:85`).
- Whether old checkpoints still decode after a decision class changes (4.1).
- Which records the Odoo record rules of `sale`, `purchase`, `stock` and `account` let a store user read in this fork's multi-company setup; this needs runtime tests per job-function group.
- Whether external MCP clients accept an Odoo `type='http'` endpoint with bearer keys and the chosen protocol version; there is no MCP library in the agent lock file (`requirements-agent.lock`, no `mcp` entry) and no MCP code in `custom_addons`, `dev/smb_os` or `saas`.
- Performance of `_trace_ready` on a store with a long history.

---

## 6. Tests that cover these areas and fake-model seams

### 6.1 Unit and model tests (counts are `def test_` occurrences, read on 2026-11-20)

Odoo-free (run with the agent venv):

| File | Tests | Covers |
|---|---|---|
| `dev/smb_os/test_tool_pack_contract.py` | 53 | contract, registry, enablement; changes for arguments, read-only packs and job functions land here |
| `dev/smb_os/test_pack_worker.py` | 21 | generic worker graph, budget middleware, resume, tool building, and a genericity guard that the worker names no pack (`test_pack_worker.py:360-375`) |
| `dev/smb_os/test_pack_executor.py` | 15 | send executor |
| `dev/smb_os/test_pack_effect_states.py`, `test_pack_effect_messages.py`, `test_pack_effect_view.py`, `test_pack_run_view.py` | 12, 8, 13, 30 | effect state table, owner messages, screens |
| `dev/smb_os/test_replenishment_worker.py` | 14 | replenishment worker incl. `repair_budget_decision` (`:109-117`) |
| `dev/smb_os/test_inventory_graph_worker.py` | 4 | Studio graph worker |
| `dev/smb_os/test_portfolio_worker.py`, `test_monitor_worker.py` | 27, 28 | portfolio and monitor workers |
| `dev/smb_os/test_agent_worker.py`, `test_authoring_worker.py`, `test_studio_worker.py` | 6, 3, 2 | synthetic goal, authoring and Studio workers |

Odoo module tests:

| File | Tests | Covers |
|---|---|---|
| `custom_addons/agentic_smb/tests/test_pack_runtime.py` | 66 | runs, reads and freezing (`:315-386`), drafts (`:473-513`), finish, HTTP routes (`:732-777`) |
| `custom_addons/agentic_smb/tests/test_pack_effects.py`, `test_pack_effect_expiry.py`, `test_pack_effect_ui.py` | 59, 8, 38 | effect requests, approval, send, expiry, wizards |
| `custom_addons/agentic_smb/tests/test_pack_schedule.py`, `test_pack_publish.py`, `test_pack_run_ui.py`, `test_tool_packs.py` | 24, 10, 14, 14 | schedules, publication evidence, run screen, enablement |
| `custom_addons/agentic_smb/tests/test_authoring.py`, `test_agent_models.py` | 15, 12 | authoring requests (operating-chat pattern), synthetic runs |
| `custom_addons/agentic_smb_replenishment/tests/test_replenishment.py` | 100 | decisions, facts changes (`:197-221`), miscopy refusal (`:381-389`) |
| `custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py`, `test_replenishment_http.py`, `test_tool_packs.py` | 41, 8, 13 | owner approval, routes, pack gating |
| `custom_addons/agentic_smb_replenishment/tests/test_studio_control.py`, `test_portfolio_run.py`, `test_monitor.py` | 29, 47, 54 | park and supersede, portfolio decisions, monitors |
| `custom_addons/agentic_smb_pos_sales/tests/test_pos_sales_pack.py`, `test_pos_daily_close_workflow.py` | 17, 6 | POS pack handlers and the delivered daily-close workflow |

End-to-end and real-model scripts (not run here): `docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py`, `stage8/e2e_monitor_service.py`, `docs/implementation/agentic-smb-os/pos-sales/e2e_pos_sales.py`, `docs/implementation/agentic-smb-os/owner-approval/check.py`, and the `dev/smb_os/verify_*.py` scripts (for example `verify_replenishment.py`, `verify_studio_control.py`, `verify_portfolio_real.py`).

### 6.2 Fake-model seams

- Generic worker: `build_graph(..., model=None)` and `execute_run(..., model=None, execution_kind='real')` take a model object (`dev/smb_os/pack_worker.py:87`, `:140`); tests pass a `FixtureModel` and a `FakePackServer` (`dev/smb_os/test_pack_worker.py:73`, `:144-162`, `:172-173`). An I1 or I10 fixture can return the model part only, or tool calls with arguments.
- Studio graph worker: `build_graph(..., model=None)` (`dev/smb_os/inventory_graph_worker.py:65`, `:127`); fixture `StudioFixtureModel` (`dev/smb_os/test_inventory_graph_worker.py:21`).
- Replenishment worker: no model parameter; tests patch `ChatOpenAI`, `create_agent`, `PostgresSaver` and `repair_budget_decision` (`dev/smb_os/test_replenishment_worker.py:24`, `:97`). Adding a `model=` parameter to `execute` (`replenishment_worker.py:194`) would make protocol-2 tests simpler.
- Synthetic worker: `FixtureModel` labelled stub (`dev/smb_os/i3_worker.py:65-100`); authoring `AuthoringFixture` (`dev/smb_os/i4a_worker.py:107`); portfolio `DecisionModel` (`dev/smb_os/test_portfolio_worker.py:61`).
- Server side: Odoo tests do not run a model. They begin runs as `stub` and write the trace events a worker would write, including the `model.output` tool call that the server compares with the decision (`custom_addons/agentic_smb_replenishment/tests/common.py:163-185`; `custom_addons/agentic_smb/tests/test_pack_runtime.py:74-84`). Protocol-2 tests should record the model part in that event and assert that the server fills and stores the full decision.
- Real-model evidence: publication accepts only `real` runs (`pack_builder.py:101-106`), so every changed pack protocol needs at least one real-model run per pack, which is outside unit tests.
