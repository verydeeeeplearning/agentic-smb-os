# Q1. Agent workflow runtime today and how to add the step-kind catalog workflow

Status: complete. Code was read only; nothing was run, and no file outside this report was changed.

Path convention: full paths are relative to `C:\Users\aquap\Desktop\odoo`. Short paths mean: `models/…`, `views/…`, `controllers/…`, `tests/…`, `data/…` and bare `tool_pack_contract.py`, `workflow_contract.py`, `schedule_rules.py`, `pack_*.py` → `custom_addons/agentic_smb/`; bare `studio*.py`, `replenishment.py`, `approval.py`, `inventory_*_contract.py` → `custom_addons/agentic_smb_replenishment/` (models or module root); `pos_sales_pack.py` → `custom_addons/agentic_smb_pos_sales/models/`; `pack_worker.py`, `pack_tools.py`, `pack_executor.py`, `schedule_service.py`, `inventory_graph_worker.py` → `dev/smb_os/`; `trial_run.py` → `saas/infrastructure/odoo_scripts/`; `request_trial_run.py` → `saas/application/`. A bare `:N` refers to the file named last in the same cell or sentence.

## Short answer

- **Defined** as JSON graphs (`{nodes:[{id,kind,config}], edges:[{from,port,to}]}`) in immutable `smb.agent.draft.revision` rows under an `smb.agent.definition`; **compiled** into an immutable `smb.agent.compilation` manifest; **versioned** as immutable `smb.agent.version` rows (`evaluation_candidate`, `published_asset`). Three families share these records: knowledge/spend Agents (`smb-linear-1`), tool-pack workflows (`smb-pack-1`) and the replenishment Studio (`native-inventory-1/2/3`).
- **Validated** by compilers that accept one fixed shape per pack (or per Studio schema); the only free field of a pack workflow is the Agent instruction.
- **Run**: a pack run is created on the server, executed by `dev/smb_os/pack_worker.py` as a LangGraph whose read and draft nodes call the server; the server freezes facts, validates the draft against them, evaluates it, and accepts `verified` only with complete trace. The only effect is an immutable draft record, plus an approval request when live effects are on.
- **Scheduled** by `smb.pack.schedule` (business-day close or interval) for published versions only. **Trial-run** requests come from the vendor CLI or a manager JSON route; no screen button works for packs, and no queue executes an unscheduled run. **Published** only with a verified real-model run of that exact compilation.
- **Recommendation (judgment):** keep the four records and add schema 7 / `smb-flow-1`; put the catalog, router and validator in a pure `flow_contract.py`; run server-side steps in a new Odoo interpreter (`smb.flow.run`) and send only Agent-decision steps to a thin worker that reuses `smb.inference.run`; implement the trial as `mode='trial'` with preview handlers; fix the existing gap that a verified candidate run opens an approval request.

## Sections
1. Inventory: models, contracts and files involved
2. Data shape of a workflow definition and version; end-to-end run
3. Publication and evaluation rules today
4. Gaps for the step-kind catalog
5. Recommendation (judgment, separated from facts)
6. Tests and test seams

---

## 1. Inventory

There are three compiler families (five compiler versions) stored in the same definition, revision, compilation and version
records. Each family adds an `_inherit` that dispatches on `schema_version` or `compiler_version`.

### 1.1 Shared records (core `agentic_smb`)

| Piece | Purpose, key fields, entry points |
|---|---|
| `smb.control.record` (abstract) `custom_addons/agentic_smb/models/control_record.py:125-182` | Base of every control model. `public_id`, `store_id`, `company_id` (`:131-133`). Direct `create/write/unlink` raise (`:138-145`); writes go through `_make` (sudo create, `:147-151`) and `_set` (`:153-154`). `_scope` checks ACL, store membership, company (`:156-164`); `_lock` is `SELECT ... FOR UPDATE` (`:166-170`); `_event` writes `smb.control.event` (`:172-182`). Helpers: `role()` maps `'manager'/'worker'` to `agentic_smb.group_smb_<name>` (`:69-72`), `@atomic` = savepoint (`:90-102`), `lookup/remember` = idempotency cache in `smb.control.request` (`:105-122`), `digest` = sha256 of canonical JSON (`:37-42`). |
| `smb.agent.definition` `models/agent_builder.py:11-105` | The editable draft. `name`, `revision`, `current_revision_id`, `latest_compilation_id`, `published_version_id`, `revision_ids` (`:17-22`). `_new` (`:24-39`), `_save(definition, expected_revision, key, origin, authoring_patch)` with optimistic revision check and 32 000-byte limit (`:41-60`), `_compile` (`:62-95`), screen buttons `action_compile`, `action_edit` (`:97-105`). |
| `smb.agent.draft.revision` `models/agent_builder.py:108-122` | Immutable revision: `definition` (Json), `definition_hash`, `parent_id`, `revision`; `UNIQUE(definition_id, revision)`; `_set` raises (`:121-122`). `origin`, `authoring_patch_id` are added in `models/authoring.py:529-530`. |
| `smb.agent.compilation` `models/agent_builder.py:125-205` | Immutable compile report: `valid`, `errors`, `manifest`, `artifact_hash`, `compiler_version`, `version_ids` (`:130-138`). `_validate` (`:143-153`), `_candidate` makes the `evaluation_candidate` version (`:155-168`), `_publish` (`:173-201`), buttons `action_evaluate` (`:170-171`), `action_publish` (`:203-205`). |
| `smb.agent.version` `models/control_version.py:4-16` + `models/agent_builder.py:208-241` | Immutable asset: `definition` (= compiled manifest), `artifact_hash`, `execution_mode`, `publication_kind` (Char; values used: `evaluation_candidate`, `published_asset`) (`control_version.py:9-13`); `_set` raises (`:15-16`). Adds `compilation_id`, `evaluation_run_id` and `UNIQUE(compilation_id, publication_kind)` (`agent_builder.py:211-214`), so one compilation has at most one candidate and one published version. |

### 1.2 Family A: knowledge/spend Agent (`smb-linear-1`, definition schema 2)

| Piece | Purpose |
|---|---|
| `models/agent_compiler.py:9-99` | `COMPILER_VERSION='smb-linear-1'` (`:9`), ports per kind (`:11`), `template()` (`:14-26`), `compile_definition` (`:29-99`). Linear only: 6..10 nodes (`:34`), cardinality start/end/agent/action/verify exactly 1, knowledge 1..2, read <=2 (`:72-73`), one outgoing and one incoming edge per node (`:81-82`), reachability (`:84-92`), tail must be `agent, action, verify, end` (`:94-95`). The design doc's `agent_compiler.py:72-95` is accurate. |
| `models/agent_profile.py:1-16` | Model profiles `PROFILE` (`i3-luna-1`) and `I4_PROFILE`, `cost_micro` (`:15-16`). |
| `models/agent_runtime.py` | `smb.agent.run` (`:22`) and `smb.agent.model.call` (`:139`) for spend goals; `validate_trace` (`:10-19`) is reused by the pack runtime. `smb.goal._configure_agent` (`:196`), `_start_agent_run` (`:253`). |
| `models/agent_inference.py:8-131` | Abstract `smb.inference.run` / `smb.inference.call`: shared reservation (`_reserve`, `:44-62`, max 4 calls and 6000 micro-USD per run), trace log (`_log`, `:64-75`), `_trace_ready` (`:77-90`), `_settle`/`_unknown` (`:106-131`). Hooks `_owned`, `_before_inference_reserve`, `_trace_context` (`:29-36`). Used by `smb.operations.run` (`operations.py:390`), the portfolio run (`agentic_smb_replenishment/models/portfolio.py:22`) and `smb.replenishment.run` (`replenishment.py:678`), but not by `smb.pack.run`, which has its own copy of the same logic (`pack_runtime.py:204-262`, `:336-378`). |
| `models/control_goal.py`, `control_deployment.py`, `control_delegation.py`, `control_budget.py` | `smb.goal` (`control_goal.py:12`), `smb.agent.deployment` (`control_deployment.py:10`), `smb.delegation` (`control_delegation.py:20`), `smb.budget.account` (`control_budget.py:7`). Used by spend goals and, for delegation/budget, by pack effects (`pack_effect.py:219-228`). |
| `models/authoring.py` | Natural-language change of a draft. `EDITABLE = {'agent': ('instruction',), 'knowledge': ('query', 'top_k')}` (`:16`, as the design doc says). `smb.authoring.request._new` parses the head with the schema-2 `compile_definition` (`:10`, `:52`), so it only works on family A definitions; patch ops limited to `test/replace` on those paths (`_candidate_definition`, `:360-395`, recompiled with the schema-2 compiler at `:388`); `smb.workflow.patch` (`:335-336`) apply/revert (`:445-490`). |
| `models/improvement.py:19-30` | `smb.improvement.case`: frozen failure plus comparison for family A assets. |
| `models/release_target.py:13-25` | `smb.release.target.request`: apply/rollback of a published asset to a deployment (spend goals only). |

### 1.3 Family B: tool-pack workflows (`smb-pack-1`, definition schema 6), the one the new feature sits next to

| Piece | Purpose |
|---|---|
| `tool_pack_contract.py` (pure, no Odoo) | Pack declaration schema. Tool kinds `read`/`action` (`:18`); action effects `draft`, `synthetic`, `virtual` (`:21`) plus `external` for a send tool (`:23`); runtimes `own`/`generic` (`:24`). A generic pack needs exactly one `draft` action (`:217-220`), 1..4 `subject_fields` (`:221-224`) and an `agent` block `{system_prompt, max_calls 1..4, decision_schema}` (`:104-115`). At most one send tool, which must name a draft tool (`:207-213`). `ToolPack.allows_node` is the single node check used by every compiler (`:148-159`). `PackRegistry` (`:284-331`), `enabled(installed_modules, entitled)` (`:319-331`). |
| `models/tool_pack.py:172-215` | Registers module `tool_packs/` folders (`:174`); `enabled_packs(env)` from installed modules and setting `agentic_smb.tool_packs` (`:181-196`); `require_pack` (`:199-203`); `pack_for_compiler` (`:206-215`). |
| `tool_packs/*.json` | `custom_addons/agentic_smb/tool_packs/sales.settlement.json` (generic, has the send tool `send_settlement_note`), `custom_addons/agentic_smb_pos_sales/tool_packs/pos.sales.json` (generic, no send tool), `custom_addons/agentic_smb_replenishment/tool_packs/inventory.replenishment.json` (`runtime: own`, action effect `virtual`), `custom_addons/agentic_smb/tool_packs/core.synthetic.json`. |
| `models/pack_compiler.py` | `COMPILER_VERSION='smb-pack-1'`, `SCHEMA_VERSION=6`, `EXECUTION_MODE='pack_draft'` (`:15-17`). `template(pack_id, packs, instruction)` (`:37-46`). `compile_definition` (`:49-106`): node count must be `5 + len(pack.read_tool_keys)` (`:55`), one outgoing/incoming edge per node (`:88-89`), kinds must be exactly `start, read*, agent, action, verify, end` (`:100-102`). `bundle()` adds `pack_id`, `pack_version`, `model_profile=PACK_PROFILE`, `compiler_version`, `execution_mode` (`:109-114`). The design doc's `pack_compiler.py:55,89,101` is accurate. |
| `models/pack_builder.py` | Dispatch on schema 6 (`is_pack_definition`, `:15-16`). `_compile` (`:22-48`), `PackCompilation._validate` recompiles and compares hashes (`:57-69`), `_candidate` (`:71-85`), `_publish` (`:87-116`). |
| `models/pack_runtime.py` | `smb.agent.version` gains `execution_mode='pack_draft'` and `pack_evaluation_run_id` (`:32-34`); pack assets refuse spend goals (`_validate_asset`, `:36-40`); `_validate_pack_asset` (`:42-51`). `smb.pack.run` (`:54-333`): `version_id`, `pack_ref`, `subject`, `status` pending/running/verified/stopped/failed, `execution_kind` real/stub, `profile`, `max_calls`, `facts`, `facts_hash`, `draft_id`, `result`, `call_ids` (`:60-75`). Methods `_new` (`:133-143`), `_checked_subject` (`:145-155`), `_open` (`:157-162`), `_begin` (`:164-185`), `_read_tool` (`:187-202`), `_reserve` (`:219-238`), `_log` (`:240-249`), `_trace_ready` (`:251-262`), `_draft` (`:264-289`), `_evaluate` (`:291-294`), `_finish` (`:296-324`). `smb.pack.call` (`:336-378`). `smb.tool.draft` immutable (`:381-401`). |
| `models/pack_handlers.py` | Five handler tables `READ_HANDLERS, DRAFT_HANDLERS, EVALUATORS, SUBJECT_CHECKS, SEND_HANDLERS` (`:16`) plus `SUBJECT_NAMES` (`:44`); decorators (`:28-58`); `handler()` (`:61-65`). Settlement handlers (`:70-158`). The POS sales pack registers its own in `custom_addons/agentic_smb_pos_sales/models/pos_sales_pack.py:31-92`. |
| `models/pack_effect.py` | `smb.pack.effect`: owner approval of a verified draft that has a send tool; live switch `agentic_smb.live_effects` (`:30`, `:37-39`); 24 h expiry (`:31`); `_open` (`:176-199`), `_propose` (`:202-214`), `_approve` with delegation and budget checks (`:219-240`), decline/withdraw (`:242-261`), `_authorize` for the executor (`:285`), `_receive` of the signed receipt (`:328`). State rules in `pack_effect_states.py`. Wizards in `models/pack_effect_wizard.py`. Expiry cron `data/pack_effect_cron.xml`. |
| `models/pack_schedule.py` + `schedule_rules.py` | `smb.pack.schedule` (`pack_schedule.py:35-230`): `version_id`, `pack_ref`, `subject`, `kind` (`business_day_close`/`interval`), `minutes`, `prepare`, `enabled` (`:42-53`). `_due` (`:116-134`), `_start` (`:136-155`), `_new` (`:159-192`), `_enable/_disable` (`:194-224`). Runs gain `schedule_id/target/attempt` (`:233-249`). Publishing moves schedules to the new version and creates the template's schedule (`:252-279`). `schedule_rules.py` is pure: kinds and ranges (`:16-17`), `MAX_ATTEMPTS=3` (`:20`), `due_targets` (`:87`). |
| `workflow_contract.py` (pure) + `models/workflow.py` | Delivered workflow templates: `{schema_version, workflow_id, version, title, pack_id, instruction, schedule}` (`workflow_contract.py:19`, `:67-97`). `models/workflow.py` extends `smb.agent.definition` with `workflow_ref`, `workflow_version`, `workflow_template_hash`, computed `workflow_state` template/modified (`:45-62`); `_install_workflow` builds the pack graph from `pack_compiler.template` and makes the candidate (`:64-98`); `_apply_workflow_template` (`:122-135`); store creation installs the package's workflows (`:138-147`). Example template: `custom_addons/agentic_smb_pos_sales/workflows/pos.daily_close.json`. |
| `controllers/pack_runtime.py` | Worker routes `/smb/v1/packs/runs/<ref>/<action>` with actions begin/tool/reserve/event/draft/evaluate/finish/read (`:11-41`); calls settle/unknown (`:43-57`); manager routes `/smb/v1/packs/versions/<ref>/run|schedule` (`:59-71`); `/smb/v1/schedules/due/list` and `/<ref>/start` (`:73-85`). |
| Views | `views/smb_agent_builder_views.xml:28-30` (definition: edit, compile, apply template), `:46-47` (compilation: evaluate, publish), `views/smb_pack_run_views.xml`, `views/smb_pack_schedule_views.xml:23-25` (enable/disable), `views/smb_pack_effect_views.xml:25-31` (approve, grant, decline, withdraw). |

### 1.4 Family C: replenishment Workflow Studio (`native-inventory-1/2/3`, schemas 3/4/5)

| Piece | Purpose |
|---|---|
| `agentic_smb_replenishment/models/studio_compiler.py` | Schema 3: exactly 7 nodes and 6 edges (`:74`), fixed order `start, read, read, agent, action, verify, end` (`:129`), `layout` per node (`:131-136`), `palette()` for the canvas (`:53-64`). The design doc's `studio_compiler.py:74,129` is accurate. |
| `agentic_smb_replenishment/models/studio_control_compiler.py` + `inventory_control_contract.py` | Schema 4: adds `condition` (named predicate) and `wait` (`interval_seconds 5..3600`, `max_rechecks 1..12`) nodes (`studio_control_compiler.py:60-68`), but the graph is fixed: 13 nodes / 17 edges (`:35`) and the exact link list (`:95-103`). Pure predicates and server-side router `route_to_agent` (`inventory_control_contract.py:4-31`, `:52-74`), `wait_port` (`:77-80`). |
| `agentic_smb_replenishment/models/studio_expression_compiler.py` + `inventory_expression_contract.py` | Schema 5: typed, bounded boolean expressions parsed with `ast` over a fixed field list (`inventory_expression_contract.py:13-25`, `:28-75`), `evaluate_expression` (`:78-...`), plus 1..3 nested retry loops (`studio_expression_compiler.py:29-30`). |
| `agentic_smb_replenishment/models/studio.py` | `_compile` for schemas 3/4/5 (`:56-80`); JSON-RPC methods for the OWL canvas `studio_bootstrap/create/open/save/compile/test/poll/arrival/publish/execute_published` (`:140-228`), trial button handler `studio_test` (`:184-190`); `StudioCompilation` (`:230`) `_validate` (`:233`), `_candidate` (`:248`), `_accepted_inventory_trial` (`:269-281`), `_publish` (`:283-304`); `StudioVersion` (`:310`) gains `execution_mode='virtual_erp'`, `native_evaluation_task_id` (`:313-315`), `_validate_asset` (`:317-334`) and `_new_inventory_task` (`:342-366`); `StudioInventoryTask` (`:381`) fields `studio_version_id`, `studio_definition_id`, `studio_trial` (`:384-386`); `_validate_studio_evaluation` (`:425-450`); `_studio_panel` (`:452`); worker queue `_studio_queue` (`:482`). |
| `agentic_smb_replenishment/models/studio_control.py` | Server-side admission and routing of schema 4 tasks: `_start_or_observe` evaluates the route and starts a model run only when an Agent node is reached (`:104-158`, router call `:132`); `_park` records the wait state on the task (`:310-339`). |
| `agentic_smb_replenishment/models/studio_authoring.py` | Natural-language authoring for Studio drafts (`_inherit` of `smb.authoring.request`, `smb.workflow.patch`, `smb.authoring.call`, `smb.agent.definition` at `:64`, `:228`, `:309`, `:320`). |
| `agentic_smb_replenishment/models/replenishment.py`, `approval.py` | Native effect service: `_apply(decision)` (`replenishment.py:739-805`); `_create_purchase` creates a draft `purchase.order` and, when the environment requires approval, opens `smb.replenishment.approval` instead of confirming (`:538-570`). Customer vs virtual mode (`:18`, `:57-69`). Approval model with expiry and decision wizard (`approval.py:48-68`, `:98-232`, `:303-327`), guards on `purchase.order.create/write/button_confirm` (`:259-300`). |
| Controllers | `agentic_smb_replenishment/controllers/studio.py`, `studio_authoring.py`, `studio_control.py`. Canvas client action `views/studio_action.xml`. |

### 1.5 Workers (`dev/smb_os`)

| File | Purpose |
|---|---|
| `dev/smb_os/pack_worker.py` | Executes one `smb.pack.run`. Builds a LangGraph `StateGraph` from the compiled manifest's nodes and edges (`:87-137`): `read` calls the server tool route, `agent` calls `create_agent(...ToolStrategy(decision_schema))` with `PackBudget` middleware that reserves/settles each model call on the server (`:43-72`, `:108-117`), `action` sends the structured response to the draft route (`:118-120`), `verify` asks the server to evaluate (`:121-123`). `execute_run` begins, invokes with a Postgres checkpointer keyed by `run_ref`, finishes verified/failed (`:140-165`). CLI `--run` (`:168-187`). |
| `dev/smb_os/pack_tools.py` | Builds LangChain tools from the pack declaration: read and draft only; the external send tool is skipped; any other kind raises `pack_tool_kind_unsupported` (`:35-51`). The design doc's `pack_tools.py:49-50` is accurate. |
| `dev/smb_os/pack_executor.py` | `EffectExecutor`: asks `executor/effects/<ref>/authorize`, sends exactly that ticket to the provider, recovers by idempotency key, reports the signed receipt (`:70-118`). |
| `dev/smb_os/schedule_service.py` | Asks `schedules/due/list`, runs the preparation (POS day collection), `schedule.start`, then `pack_worker.execute_run` (`:139-170`, `:214-236`). |
| `dev/smb_os/inventory_graph_worker.py`, `replenishment_worker.py`, `studio_worker.py`, `monitor_worker.py` | Studio/replenishment execution. `build_graph` maps node kinds including `condition`, `loop`, `wait` to LangGraph nodes and conditional edges (`inventory_graph_worker.py:65-191`, conditional edges `:181-185`). `studio_worker.py` consumes the Studio queue and authoring requests (`:1-25`). |
| `dev/smb_os/i4a_worker.py` | Natural-language authoring worker (imported by `studio_worker.py:14`). |

### 1.6 Control plane (`saas/`)

| File | Purpose |
|---|---|
| `saas/application/request_trial_run.py:19-42` | Use case `RequestTrialRun`: tenant active, package applied, workflow in package, monthly model budget not used up, then the admin port creates the run (docstring `:1-8`). |
| `saas/infrastructure/cli.py:178`, `:326-327` | Vendor CLI `trial-run --tenant --store --workflow --connection --date`. |
| `saas/infrastructure/odoo_shell_admin.py:174-182` | Runs Odoo shell script `trial_run`. |
| `saas/infrastructure/odoo_scripts/trial_run.py:18-49` | Picks a manager of the store, finds the installed definition by `workflow_ref`, calls `latest_compilation_id._candidate()` and `smb.pack.run._new(version, {'connection_ref', 'business_date'})` as that manager. The subject shape is hard-coded to the POS sales pack (`:45-46`). |

---

## 2. Data shape and end-to-end run (family B, tool-pack workflow)

### 2.1 Definition (draft revision), schema 6

Stored in `smb.agent.draft.revision.definition` (Json) with `definition_hash = digest(definition)` (`agent_builder.py:53-57`).
Shape produced by `pack_compiler.template` (`pack_compiler.py:37-46`) and accepted by `compile_definition` (`:49-106`):

```json
{"schema_version": 6, "pack_id": "pos.sales",
 "nodes": [{"id": "start",  "kind": "start",  "config": {}},
           {"id": "read_1", "kind": "read",   "config": {"tool_key": "read_pos_sales_policy"}},
           {"id": "read_2", "kind": "read",   "config": {"tool_key": "read_pos_sales_reconciliation"}},
           {"id": "planner","kind": "agent",  "config": {"instruction": "<1..1200 chars>"}},
           {"id": "apply",  "kind": "action", "config": {"tool_key": "draft_pos_sales_close_note"}},
           {"id": "check",  "kind": "verify", "config": {"evaluator": "pos_sales_close_note_matches_reconcile@1"}},
           {"id": "end",    "kind": "end",    "config": {}}],
 "edges": [{"from": "start", "port": "next", "to": "read_1"}, "..."]}
```

- A node is exactly `{id, kind, config}`; ids match `[A-Za-z][A-Za-z0-9_-]{0,63}` and avoid reserved names (`pack_compiler.py:20`, `:59-62`).
- Ports are fixed per kind: `start→next, read→success, agent→proposed, action→result, verify→checked` (`:18`).
- Tools are referenced only by `tool_key` (read/action) and `evaluator` (verify) strings. `ToolPack.allows_node` requires the config to be exactly that one field, naming a tool the pack declares for that kind (`tool_pack_contract.py:148-159`). The only free field in the whole definition is the Agent `instruction` (`pack_compiler.py:71-73`).
- Every read tool of the pack must appear exactly once (`:80-82`). The definition is therefore fully determined by the pack plus one instruction.
- Read tools take no arguments (`dev/smb_os/pack_tools.py:14-15`, `:40-42`); what they read is decided by the run `subject` (for `pos.sales`: `connection_ref`, `business_date`, `custom_addons/agentic_smb_pos_sales/tool_packs/pos.sales.json`) and the handler code. There is no period, filter or data-kind parameter in a definition.
- The editor is the transient `smb.agent.editor` (`models/knowledge_authoring.py:61-168`), opened by `action_edit` (`agent_builder.py:101-105`). It has an editable one2many step list `node_ids` → `smb.agent.editor.node` (`knowledge_authoring.py:170-184`; view `views/smb_agent_builder_views.xml:3-16`) and a JSON mode. The list mode builds only family A definitions (`_definition` uses the schema-2 `template`, `knowledge_authoring.py:140-155`); for a pack definition the schema-2 compile in `default_get` fails and the editor falls back to JSON mode (`:84-93`). `action_save` calls `smb.agent.definition._save(definition, expected_revision, key)` (`:157-168`). Studio drafts open the OWL canvas instead (`studio.py:132-137`).

### 2.2 Compilation and version (the immutable asset)

`PackAgentDefinition._compile` (`pack_builder.py:22-48`) stores an `smb.agent.compilation` whose `manifest` is
`bundle(definition)` plus `artifact_hash` (`pack_compiler.py:109-114`, `pack_builder.py:38-40`):

```
{definition: <normalized graph>, definition_hash, pack_id, pack_version, model_profile: PACK_PROFILE,
 compiler_version: 'smb-pack-1', execution_mode: 'pack_draft', artifact_hash}
```

- `PACK_PROFILE` is `I4_PROFILE` with `version='pack-luna-1'` (`pack_compiler.py:19`; model, token and price limits in `agent_profile.py:1-11`).
- An invalid compile is also stored, with `errors=[{code, message}]` (`pack_builder.py:41-45`); there is no node reference in pack errors (Studio errors carry `node_ref`, `studio.py:40-43`).
- `_compile` reuses an existing valid compilation of the same head (`pack_builder.py:33-36`).
- `_candidate` copies the manifest into an `smb.agent.version` with `publication_kind='evaluation_candidate'` (`pack_builder.py:82-85`); `_publish` makes the `published_asset` copy (`:109-112`).
- `_validate` recompiles the stored revision against the registry and compares hashes (`:57-69`). A change of the compiler or of a pack declaration therefore makes older assets fail validation; turning a pack off does not (`:63-64`).

### 2.3 Run, end to end

1. **Create.** A manager calls `smb.pack.run._new(version, subject, key)` (`pack_runtime.py:133-143`). Callers: the manager route `/smb/v1/packs/versions/<ref>/run` (`controllers/pack_runtime.py:64-66`), the shell script `saas/infrastructure/odoo_scripts/trial_run.py:45-46`, or a schedule (`pack_schedule.py:136-155` → `_new_scheduled`, `:243-249`). The subject must have exactly the pack's `subject_fields`, each value an identifier (`pack_runtime.py:145-155`), and the pack's subject check runs (`:154`). The run starts `pending`, with `profile` and `max_calls` copied from the asset and pack (`:157-162`). The version may be a candidate or a published asset (`_validate_pack_asset`, `:42-51`).
2. **Begin.** The worker (`dev/smb_os/pack_worker.py:140-151`) posts `begin` with `execution_kind` real/stub and SDK versions; the server seals actor and kind (`pack_runtime.py:164-185`). The response is `_as_payload` with the manifest, the pack declaration and the Agent block (`:326-333`).
3. **Graph.** The worker turns the manifest's nodes and edges into a LangGraph `StateGraph` with a Postgres checkpointer keyed by `run_ref` (`pack_worker.py:130-137`, `:147-151`, `:185-187`). The node behaviour is a fixed `if kind == ...` table in the worker (`:98-127`).
4. **Read and freeze facts.** A `read` node calls `runs/<ref>/tool`. The server refuses a tool that is not in the asset, runs the registered read handler once, stores the output under `facts[tool_key]`, updates `facts_hash`, and returns the frozen value on any repeat (`pack_runtime.py:187-202`). Facts are fixed per run on first read.
5. **Model.** The `agent` node builds `create_agent(model, [], response_format=ToolStrategy(decision_schema))` with the pack's `system_prompt`; the user message is `{business_instruction, evidence}` (`pack_worker.py:108-117`). The model is `ChatOpenAI` from the tenant settings, `store=False`, no parallel tool calls (`:79-84`; `dev/smb_os/tenant_runtime.py:62-66` gives the gateway URL and key for an assigned tenant). `PackBudget` reserves the worst case on the server before each call and settles reported usage after it, or marks the call unknown (`pack_worker.py:43-72`; server `_reserve` `pack_runtime.py:219-238`, `PackCall._settle` `:351-369`). An input above 8000 bytes is refused (`pack_worker.py:33`, `:54-55`). The model gets no tools: the reads already ran and the draft is applied by the next node.
6. **Draft.** The `action` node posts the structured response to `runs/<ref>/draft`. The server requires all reads done and at least one settled model call; the pack's draft handler normalizes the payload and rejects anything that disagrees with the frozen facts (`pack_runtime.py:264-289`; e.g. `pack_handlers.py:124-134`, `custom_addons/agentic_smb_pos_sales/models/pos_sales_pack.py:73-76`). The only record created is an immutable `smb.tool.draft` (`pack_runtime.py:381-396`). No Odoo business document (sale order, purchase) is created by a pack run.
7. **Verify.** The `verify` node asks the server to run the evaluator (`pack_worker.py:121-123` → `pack_runtime.py:291-294`). Evaluators re-read live data and compare with the frozen facts and the draft (e.g. `pos_sales_pack.py:79-92`).
8. **Finish.** `verified` is accepted only with a draft, all calls settled without overrun, each call's input and output trace received (`_trace_ready`, `pack_runtime.py:251-262`), a passing server-side evaluation, and a result that repeats `run_ref`, `draft_ref`, `facts_hash`, `evaluation` exactly (`:307-318`). Trace events arrive through `ReceivedTrace`, which writes a local JSONL and posts each event with an idempotency key (`dev/smb_os/agent_trace.py:21-51`).
9. **Approval.** If the run is verified and the setting `agentic_smb.live_effects` is exactly `1`, `_finish` calls `smb.pack.effect._open(draft)` (`pack_runtime.py:321-323`, `pack_effect.py:37-39`). `_open` returns nothing for a pack without a send tool (`pack_effect.py:182-185`); otherwise it computes the send payload from the draft alone and opens a pending request with a 24 h expiry (`:186-199`). The owner approves with a delegation and budget (`:219-240`). Then `dev/smb_os/pack_executor.py:77-95` asks `authorize`, sends that exact ticket, and reports the signed receipt. `_finish` does not look at `publication_kind`, so a verified trial run of a candidate also opens an effect request when live effects are on.

### 2.4 The Studio runtime (family C), for contrast

- Studio runs are `smb.replenishment.task` / `smb.replenishment.run` records, not `smb.pack.run`. The asset is copied into the task facts as `workflow_asset` (`studio.py:413-424`).
- The worker graph adds `condition`, `loop` and `wait` nodes and conditional edges (`dev/smb_os/inventory_graph_worker.py:160-185`).
- For schema 4 the server routes the conditions itself before any model call and starts a model run only when the route reaches an Agent node; otherwise it records an observation and a timer on the task (`studio_control.py:104-158`). `_park` stores the wait state (`workflow_cursor`, `workflow_epoch`, `workflow_wait_state`, `next_action_at`) on the task (`:310-339`).
- The action applies a native Odoo effect: it creates a `purchase.order` and confirms it, or, in customer mode, leaves it draft and opens an owner approval (`replenishment.py:538-570`, `:739-805`).

---

## 3. Publication and evaluation rules today

### 3.1 What must exist before a pack workflow is published

`PackCompilation._publish` (`pack_builder.py:87-116`; wrapped by `ScheduledCompilation._publish`, `pack_schedule.py:255-268`):

1. Caller has the manager group (`pack_builder.py:92`).
2. The compilation still validates: the stored revision recompiles to the same asset (`:94`, `:57-69`).
3. The compilation is of the draft's current head; otherwise `draft_head_changed` (`:96-97`).
4. If a `published_asset` of this compilation exists it is returned unchanged (`:98-100`).
5. There is an `smb.pack.run` whose version belongs to **this compilation record** (`version_id.compilation_id = report.id`), with `execution_kind='real'`, `status='verified'`, the same `artifact_hash`, a `draft_id`, `result.verified is True` and `result.facts_hash == run.facts_hash`; otherwise `exact_candidate_real_evaluation_required` (`:101-106`). The design doc's `pack_builder.py:106` is accurate. A stub run is never accepted (`:101`).
6. The run's trace is complete again at publish time (`run._trace_ready()`, `:108`; rule at `pack_runtime.py:251-262`).
7. Then a `published_asset` version is created with `pack_evaluation_run_id=run` (`pack_builder.py:109-112`), the definition's `published_version_id` moves (`:113`), and an event `pack.published` is written (`:114-115`).

What makes a run `verified` in the first place is item 8 of 2.3 (`pack_runtime.py:307-318`): draft, settled calls, trace, passing evaluator, matching result.

### 3.2 The evaluation record

There is no separate evaluation model for packs. The evidence is the verified `smb.pack.run` itself (`pack_builder.py:1-6`; field `pack_evaluation_run_id`, `pack_runtime.py:34`). It holds the frozen `facts`, `facts_hash`, `draft_id`, `result.evaluation` (`{passed, checks, evaluator}`, `pack_runtime.py:291-294`), `call_ids` with real usage, and the control events (`pack.created/started/tool.read/model.*/draft.created/finished`, `:161`, `:177`, `:201`, `:235`, `:247`, `:287`, `:320`). The screen of a run shows facts, draft, evaluation and cost as computed text (`pack_runtime.py:76-105`, `pack_run_view.py`).

For comparison, the other families: family A accepts an `smb.agent.run` (spend goal) with citations checked (`agent_builder.py:185-193`); Studio accepts a succeeded trial `smb.replenishment.task` whose every run is real and verified and whose node trace equals the compiled node order (`studio.py:425-450`), and for schema 4 a coverage of evaluation cases (`studio_control.py:397-438`).

### 3.3 The trial-run path

- **Make the candidate.** `report._candidate()` (`pack_builder.py:71-85`). Installing a delivered workflow already makes it (`models/workflow.py:72-82`).
- **Request the run.** Three entries exist:
  1. Vendor CLI `python -m saas.infrastructure.cli trial-run --tenant --store --workflow --connection --date` (`saas/infrastructure/cli.py:31`, `:178`, `:326-327`) → `RequestTrialRun.execute` checks tenant active, package applied, workflow in package, valid date and remaining monthly model budget (`saas/application/request_trial_run.py:24-35`) → Odoo shell script `trial_run.py`, which acts as the first active manager of the store (or the named owner), calls `_candidate()` and `smb.pack.run._new` with subject `{connection_ref, business_date}` (`saas/infrastructure/odoo_scripts/trial_run.py:18-49`). The subject is hard-coded to the POS sales pack shape (`:45-46`).
  2. Manager JSON route `/smb/v1/packs/versions/<version_ref>/run` with any subject (`controllers/pack_runtime.py:59-71`).
  3. Odoo shell, as the docstring of the use case says (`request_trial_run.py:3-5`).
- **No working screen button.** The compilation form shows `action_evaluate` (`views/smb_agent_builder_views.xml:46`), but for a pack compilation it calls `_candidate().action_new_goal()` (`agent_builder.py:170-171`) → `_new_trial_goal` → `_validate_asset` (`:226-229`), which raises `pack_asset_not_for_goals` for `pack_draft` versions (`pack_runtime.py:36-40`). No pack-specific `action_*` exists (only effect, schedule and template actions: `pack_effect.py:114-128`, `pack_schedule.py:218-224`, `models/workflow.py:133-135`).
- **Execute the run.** Nothing polls pending, unscheduled pack runs. An operator runs `python dev/smb_os/pack_worker.py --run <run_ref>` (`pack_worker.py:168-187`), as the stage scripts do (`docs/implementation/b2b-custom-package/stage2/e2e_delivered_workflow.py:449`). `schedule_service.py` executes only scheduled targets (`dev/smb_os/schedule_service.py:139-170`). Studio, by contrast, has a worker queue (`studio.py:482`, consumed by `dev/smb_os/studio_worker.py`).
- **Read-only?** A pack run writes only `facts`, `smb.tool.draft`, calls and events, so in itself it posts nothing. But with `agentic_smb.live_effects = 1` a verified trial run opens an `smb.pack.effect` approval request for packs that have a send tool, because `_finish` does not check `publication_kind` (`pack_runtime.py:321-323`). The Studio trial is not read-only at all: it creates and confirms real Odoo purchases and receipts, in a separate virtual company (`studio.py:184-190` requires a `VIRTUAL` environment, `:101`; effect `replenishment.py:538-570`).

### 3.4 Versions and rollback

- Revisions are immutable and numbered; a save needs the expected revision (`agent_builder.py:41-60`, `:119-122`). Delivered workflows record template version and hash and are never overwritten when modified (`models/workflow.py:48-62`, `:84-98`); a manager can take the template again as a new revision (`:122-135`).
- Each compilation has at most one candidate and one published version (`agent_builder.py:214`). Versions are immutable (`control_version.py:15-16`).
- The definition points to one `published_version_id` (`agent_builder.py:21`). There is no "roll back to version N" operation for pack workflows. Older published versions stay valid and can still be run through the manager route, because `_new` accepts any validating candidate or published pack asset (`pack_runtime.py:42-51`, `:133-137`). Schedules, however, always move to the newest published version (`pack_schedule.py:262-266`).
- To return to an old definition, one saves it as a new revision. That makes a new compilation record, and because acceptance is by compilation id (`pack_builder.py:101`), it needs a new verified real-model run before it can be published again.
- The only explicit revert is for natural-language patches of family A drafts (`authoring.py:473-490`). Deployment rollback (`release_target.py:13-38`) exists only for spend-goal deployments.

### 3.5 Schedules (`smb.pack.schedule`)

- Bound to one **published** pack version and the fixed part of the subject (`pack_schedule.py:42-53`, `:159-166`). Kinds `business_day_close` (0..720 minutes after the store's business day) and `interval` (5..1440 minutes) (`schedule_rules.py:16-17`); optional preparation `pos_sales_day` only with business-day close (`pack_schedule.py:167-170`, `workflow_contract.py:27`).
- Created switched off; a manager switches it on (`pack_schedule.py:186-188`, `:194-224`); switching on does not catch up past days (`:203-204`); after a stop up to 7 missed business days are caught up and missed interval slots are not (`schedule_rules.py:7-9`, `:19`).
- The worker asks `_due` (`pack_schedule.py:116-134`) and `_start(target)` (`:136-155`); the server decides due targets and retries, at most 3 runs per target (`schedule_rules.py:20`, `pack_schedule.py:76-92`). `UNIQUE(schedule_id, schedule_target, schedule_attempt)` prevents duplicate runs (`:240-241`).
- When a delivered workflow is first published, its template schedule is created switched off for the subject of the evidence run (`pack_schedule.py:270-279`).
- Start conditions available today are therefore only clock-based. No data-arrival, Excel-upload or button trigger exists for pack runs.

---

## 4. Gaps for the step-kind catalog

### 4.1 Corrections to the design doc's code claims

All six claims hold (`agent_compiler.py:72-95`, `pack_compiler.py:55,89,101`, `studio_compiler.py:74,129`, `authoring.py:16`, `pack_builder.py:106`, `pack_tools.py:49-50`), with three refinements:

- "Compilers accept only fixed linear structures": true for `smb-linear-1`, `smb-pack-1` and `native-inventory-1`. The Studio compilers `native-inventory-2/3` accept `condition`, `wait` and `loop` nodes (`studio_control_compiler.py:60-68`, `studio_expression_compiler.py:29-30`), but only in one fixed topology (`studio_control_compiler.py:95-103`; `studio_expression_compiler.py:75-76`). So "fixed" is accurate and "linear" is not, for those two.
- "Tool packs declare only read/draft/send tools": true for the generic runtime and its worker (`dev/smb_os/pack_tools.py:35-51`; `tool_pack_contract.py:217-220`). The contract itself also allows action effects `synthetic` and `virtual` for `runtime: own` packs (`tool_pack_contract.py:21`, `:86-87`), which is how `inventory.replenishment` declares `apply_replenishment_decision` (`custom_addons/agentic_smb_replenishment/tool_packs/inventory.replenishment.json`).
- "Natural-language change edits only instruction / search query / top_k" (`authoring.py:16`): true for family A, and it cannot be applied to a pack definition at all, because `_new` parses the head with the schema-2 compiler (`authoring.py:52`). Studio has a second authoring mode, `proposal_kind='inventory_graph'`, in which the model proposes a **whole** definition, validated by the Studio compiler, with outcomes `ready`, `unsupported`, `needs_information` (`studio_authoring.py:66`, `:147-199`, `:242-260`). That mode is the closest existing match to "customer describes the job in chat, the Agent drafts the workflow".

### 4.2 Per step kind

Legend: **Server** = can be executed in Odoo without a model call. **Model** = needs an LLM call.

| Step kind | Reusable today (path:line) | Missing | Runs where |
|---|---|---|---|
| **Start: time / weekday** | `smb.pack.schedule` with `business_day_close` and `interval` (`pack_schedule.py:35-230`), pure due logic with catch-up and retry (`schedule_rules.py:16-20`, `:87-104`), worker loop (`dev/smb_os/schedule_service.py:139-170`). | No time-of-day or weekday rule (only the two kinds, `schedule_rules.py:17`). Schedules bind to a pack version and a pack subject (`pack_schedule.py:43-46`). | Server |
| **Start: data arrival** | The POS day preparation collects, projects and reconciles, then starts the run only when the day is complete (`schedule_service.py:144-150`, `READY` `:39`; `workflow_contract.py:25-27`). Provider events land in `smb.source.event` / `smb.consumer.inbox` (`pos_connector_connection.py:219`, `:358-359`). | No generic "new records of kind X arrived" trigger; only the one named preparation `pos_sales_day` (`workflow_contract.py:27`). | Server |
| **Start: Excel upload** | None in our addons (no `openpyxl`/`xlsx`/CSV reader in `custom_addons/`). Odoo's own `base_import` is upstream. | Upload model, column mapping, a trigger. | Server |
| **Start: button** | Manager route `/smb/v1/packs/versions/<ref>/run` (`controllers/pack_runtime.py:64-66`). | No screen button; no queue that executes an unscheduled pending run (3.3). | Server |
| **Read: data kind + period + filter** | Frozen-read mechanics: one handler call per tool per run, stored in `facts`, hashed (`pack_runtime.py:187-202`). Typed field registry pattern (`inventory_expression_contract.py:13-20`). POS sales read for one business day (`pos_sales_pack.py:55-70`), sampling of large results to stay under the 8000-byte model input (`pos_sales_pack.py:18-20`). | Read tools take no arguments (`pack_tools.py:14-15`); what they read is fixed in handler code plus the run subject. A catalog read needs parameters (data kind from an allow-list, period, filter) stored in the step config and validated by the compiler, plus a size cap. | Server |
| **Compute / rule** (unit conversion, recipe, threshold) | Bounded, typed, side-effect-free expression evaluator over named fields (`inventory_expression_contract.py:28-75`, `evaluate_expression` from `:78`). Replenishment computes `new_order_qty` from facts on the server (`_facts`, `replenishment.py:379-405`, `new_order_qty` at `:396`, checked at `:546`). | No business-rule store; no unit conversion (replenishment accepts only the piece unit, `replenishment.py:35`); no recipe (BoM) read; the expression field list is inventory-only (`inventory_expression_contract.py:13-20`). | Server |
| **Agent decision** (instruction + allowed result shape) | Pack Agent block: `system_prompt`, `max_calls 1..4`, a closed JSON `decision_schema` (`tool_pack_contract.py:104-115`); worker call with `ToolStrategy` and server-side reservation and settlement (`pack_worker.py:43-72`, `:108-117`); trace completeness (`pack_runtime.py:251-262`). | Today one Agent node per run and one schema per pack. A catalog needs a set of named result shapes (e.g. "choose one of N", "number in range", "short text") and possibly several Agent steps per run under one call budget (`max_calls` is per run, `pack_runtime.py:160`, `:230`). | **Model** |
| **Draft** (sale order / purchase / message) | Message draft: `smb.tool.draft` validated against frozen facts (`pack_runtime.py:264-289`, `:381-396`). Purchase draft: `replenishment._create_purchase` creates a draft `purchase.order` and opens an approval instead of confirming (`replenishment.py:538-570`); `purchase.order` create/write/confirm guards (`approval.py:259-300`). Sale orders are created by the POS projection (`agentic_smb_pos_sales/models/pos_sales.py`). | A pack run creates only `smb.tool.draft`, never an Odoo document. A generic "draft sale order / purchase" step needs a preview form (no document) for trial, and a document-creating form for live use. | Server (the content may come from an earlier Agent step) |
| **Question** (ask a job function, store the answer as a rule) | Pattern only: `needs_information` outcome in Studio authoring (`studio_authoring.py:183`); owner inbox with acknowledgement (`smb.operations.incident`, `operations.py:348-377`). | No job-function model (no group, field or table names a job function; groups are manager/worker/executor/lab/operations worker, `security/agentic_smb_security.xml:5-39`); no question record; no rule store. | Server to ask and to store. Model only if the question text is generated, or if the step is used at authoring time. |
| **Decision request** (decider role, money threshold with scope, deadline) | `smb.pack.effect` with approve / decline / withdraw wizards, expiry cron, delegation and budget checks (`pack_effect.py:176-261`, `pack_effect_states.py`); `smb.replenishment.approval` for purchases with expiry (`approval.py:48-232`). Delegation limits per action key, counterparty, amount and validity window (`control_delegation.py:24-34`). | Fixed 24 h expiry (`pack_effect.py:31`; `replenishment.py:21`). The decider is any store manager or the goal owner, not a role (`pack_effect.py:219-221`; `approval.py:114`). Budget accounts have no period (`control_budget.py:12-18`), so a "whole day" scope does not exist; the "per supplier order" scope maps to the delegation's per-request `amount_limit_minor`. The request is opened only for a pack send tool (`pack_effect.py:182-185`). | Server |
| **Notify / record** (decision inbox, morning numbers, activity) | Approval request menu (`views/smb_pack_effect_views.xml:194`), purchase approval menu (`agentic_smb_replenishment/views/approval_views.xml:150`), owner inbox for incidents (`operations.py:348-377`). | No generic decision inbox, no "morning numbers" record, no `mail.activity` use anywhere in our models. | Server |
| **Wait** (answer / decision / data) | Studio wait: the server parks the run and keeps `workflow_cursor`, `workflow_epoch`, `workflow_wait_state`, `next_action_at` on the task, then resumes from the cursor (`studio_control.py:104-158`, `:310-339`). LangGraph checkpoint by `thread_id` lets a worker resume a run (`pack_worker.py:147`, `:151`). | A pack run is one pass with no waiting state (statuses `pending/running/verified/stopped/failed`, `pack_runtime.py:21`, `:63`). No wait on an answer or a decision. | Server |
| **Branch** (one condition, two paths, no nesting) | Server-side routing of named conditions before any model call (`inventory_control_contract.py:52-74`; `studio_control.py:132`); typed boolean expressions (`inventory_expression_contract.py:28-75`); worker conditional edges (`inventory_graph_worker.py:181-185`). | Every compiler rejects a second outgoing edge on non-condition nodes (`pack_compiler.py:88-89`), and the Studio topologies are fixed. A depth-1 rule must be written new. | Server |

### 4.3 Validator rules that do not exist yet

- "A decision request before any money or external effect": the closest existing rule is structural. A workflow can never hold the send tool (`tool_pack_contract.py:136-138`, `pack_compiler.py:74-75`), the send happens only through `smb.pack.effect` after approval (`pack_effect.py:1-11`), and a customer purchase is confirmed only by the owner's approval (`approval.py:1-7`, `:259-300`). There is no ordering check of "decision step before effect step" in any compiler.
- "Branch depth 1": no compiler has a depth concept; all refuse branching (`pack_compiler.py:88-89`, `agent_compiler.py:81-82`) or fix the topology.
- "Steps inside the creator's job-function scope": there is no job-function data at all (4.2, Question row). The only scope checks are role group (`control_record.py:69-72`), store membership and company (`:156-164`), and which packs the database is entitled to (`tool_pack.py:181-196`).

---

## 5. Recommendation

### 5.1 Facts the recommendation rests on

- **F1.** (2026-11-20 review: an earlier citation `models/tool_pack.py:174` was removed because that file has 57 lines.) Tool packs, their handlers and workflow templates are loaded from module files at Python import time and shared by the process (`tool_pack_contract.py:334-339`, `pack_handlers.py:19-25`, `models/workflow.py:28`). A workflow that a customer writes at run time cannot become a new pack without shipping code.
- **F2.** `smb-pack-1` accepts one shape per pack (`pack_compiler.py:55`, `:80-82`, `:100-102`); its read tools take no arguments (`pack_tools.py:14-15`); the worker's node table is fixed (`pack_worker.py:98-127`). `_validate` recompiles stored assets (`pack_builder.py:57-69`), so changing `smb-pack-1` in place risks the validity of every asset already published with it.
- **F3.** The draft, revision, compilation and version records already serve five compiler versions by dispatching on `schema_version` / `compiler_version` (`pack_builder.py:22-27`, `:54-55`; `studio.py:56-59`, `:233-235`).
- **F4.** Eight of the ten catalog kinds need no model (4.2). Studio schema 4 already routes conditions on the server and calls the model only when an Agent node is reached, and keeps the wait state on the task (`studio_control.py:104-158`, `:310-339`).
- **F5.** Model-call budgeting and trace checks exist as an abstract mixin, `smb.inference.run` / `smb.inference.call` (`agent_inference.py:8-131`), used by three runtimes; the tenant's monthly budget is also enforced at the model gateway (`saas/application/relay_model_call.py:59-66`, HTTP 429 in `saas/infrastructure/model_gateway_server.py:150-151`).
- **F6.** Money and external effects already happen only after an owner decision: pack send tools through `smb.pack.effect` (`pack_effect.py:1-11`), customer purchases through `smb.replenishment.approval` (`approval.py:1-7`, guards `:259-300`).
- **F7.** Today a verified run of a **candidate** opens an approval request when live effects are on (`pack_runtime.py:321-323`), and the tests rely on it: `PackFixture.new_run` uses the candidate by default (`tests/test_pack_runtime.py:61-70`) and `EffectFixture` turns live effects on and expects one effect per verified draft (`tests/test_pack_effects.py:39-61`).

### 5.2 Judgment: where the data model lives

*The following is my recommendation, not a description of existing code.*

- **A new module `agentic_smb_flow`**, depending on `agentic_smb` (and `mail` if activities are used). The core module depends only on `web` (`custom_addons/agentic_smb/__manifest__.py:9`), so steps that create sale orders or purchases must live in modules that depend on `sale_stock` / `purchase_stock`. Those steps register handlers from `agentic_smb_pos_sales` and `agentic_smb_replenishment` (or a small bridge module), the same way packs register handlers today (`pack_handlers.py:28-58`, `pos_sales_pack.py:31-92`).
- **A pure contract file `agentic_smb_flow/flow_contract.py`** with no Odoo import, like `tool_pack_contract.py` and `workflow_contract.py`. It holds the catalog (kind → typed blank schema, effect class `none | draft | money | external`, `server | model`), the router (next step, branch evaluation), and the validator. It is tested without Odoo in `dev/smb_os`, like `test_tool_pack_contract.py` (53 tests).
- **Storage of record: the existing four records**, with a new definition `schema_version: 7`, `compiler_version: 'smb-flow-1'`, `execution_mode: 'flow'`, added by `_inherit` overrides of `_compile`, `_validate`, `_candidate`, `_publish` exactly as `pack_builder.py` does (F3). This keeps immutable revisions, head checks, `UNIQUE(compilation_id, publication_kind)`, idempotency keys, events, and the delivered-workflow fields (`workflow_ref`, template hash; `models/workflow.py:48-62`) for vendor-shipped catalog templates. Suggested definition shape:

  ```
  {schema_version: 7, catalog: 'flow-steps@1', owner_function: '<job function code>',
   trigger: {kind: 'time'|'data'|'upload'|'button', ...typed blanks},
   steps: [{id, kind, config: {...typed blanks}, next: <id>|null,
            branch?: {when: <condition>, then: [<id>...], else: [<id>...]}}]}
  ```

- **Sentence-card editor: an editable, non-control model** `smb.flow.sheet` with `step_ids` → `smb.flow.sheet.step` (`sequence`, `kind` from the catalog, one typed field per blank, a computed `sentence`). It follows the `smb.agent.editor` pattern (`knowledge_authoring.py:61-184`: one2many list → `_definition()` → `_save(definition, expected_revision, key)`). Unlike that wizard, it should be a regular model, because a customer and the chat Agent edit it over several sessions, and transient records are vacuumed. The revision stays the source of truth; the sheet keeps `expected_revision` and refuses to save over a newer head (`agent_builder.py:51-52`).
- **New records that do not exist today:** `smb.job.function` (code, name, members, allowed data kinds, allowed draft kinds, decision authority); `smb.flow.rule` (a business rule as data: key, typed value, unit, function, source question); `smb.flow.question`; `smb.flow.decision` (decider function, amount, scope `per_supplier_order | whole_day`, deadline). `smb.flow.decision` should reuse the pure state-machine style of `pack_effect_states.py`, the delegation check `smb.delegation._usable_for` (`control_delegation.py:46`), the expiry cron pattern (`pack_effect.py:145-173`, `data/pack_effect_cron.xml`) and the decision wizard pattern (`pack_effect_wizard.py`). It should not reuse `smb.pack.effect` directly, because that model requires a `smb.tool.draft` and a `smb.pack.run` (`pack_effect.py:59-60`) and opens only for a send tool (`:182-185`). The `whole_day` scope needs a daily sum, which `smb.budget.account` cannot give (no period, `control_budget.py:12-18`).

### 5.3 Judgment: compile into packs, or a new interpreter

**Recommendation: a new server-side interpreter, with the model used only by Agent-decision steps through a thin worker.** Do not compile catalog workflows into `smb-pack-1`.

Reasons:
1. A customer workflow cannot be a pack (F1).
2. The pack shape cannot hold parameters, branches, waits or several Agent steps, and changing `smb-pack-1` risks published assets (F2). A new compiler version leaves them untouched.
3. Most kinds run without a model (F4). Running them in Odoo keeps the rule the pack runtime already follows ("the server owns identity, scope and every freeze point", `controllers/pack_runtime.py:1`) and puts trial-mode enforcement in one place.
4. Studio already proves the pattern of server-side routing with a model call only at an Agent node (F4). The alternative, building a LangGraph per workflow in the worker as `inventory_graph_worker.py` does, evaluates conditions in the worker (`inventory_graph_worker.py:160-162`) while the server derives them again (`studio_control.py:132`, `:289-290`). That is two copies of the routing logic.

Shape of the interpreter:
- `smb.flow.run` (control record): `version_id`, `mode` (`trial | live`, sealed at creation), `trigger`, `status` (`pending, running, waiting, verified, failed, stopped`), `cursor`, `wait_for`, `facts` (frozen per step id, same freeze-on-first-read rule as `pack_runtime.py:187-202`), `facts_hash`, `step_ids` (one immutable row per executed step: input hash, output, effect performed or previewed).
- `smb.flow.run._advance()` runs server steps in a loop until it reaches an Agent step (it creates a model task and stops), a wait, question or decision (status `waiting`, cursor kept, like `_park`), or the end. It is called by the trigger, by the cron, and when a waited-for event arrives.
- Agent steps: `smb.flow.agent.run` inheriting `smb.inference.run` and `smb.flow.agent.call` inheriting `smb.inference.call` (F5), instead of another copy of the reservation code (the pack runtime and the spend-goal runtime each have their own, `pack_runtime.py:204-262`, `:336-378`; `agent_runtime.py:53-136`). The result shape is a closed JSON schema chosen from the catalog, validated on the server like a pack draft (`pack_runtime.py:277`). The worker `dev/smb_os/flow_worker.py` reuses `PackBudget`, `configured_model` and `ReceivedTrace` from `pack_worker.py:43-84` and `agent_trace.py`. It needs a due list (`flow/agent-runs/due/list`, like `schedules/due/list`, `controllers/pack_runtime.py:76-78`), so that no operator has to start it.
- Triggers: reuse `schedule_rules.py` and extend it with time-of-day and weekday rules; for data arrival, call `_advance` from the end of the domain jobs (for example after the POS day reconciliation used at `schedule_service.py:144-150`).
- Validator in `flow_contract.py`, run by `_compile`:
  - every blank typed and in range;
  - no `branch` inside a branch path (depth 1); a later branch is allowed only after both paths of the earlier one have rejoined or ended;
  - every step of effect class `money` or `external` is preceded on **every** path from the trigger by a `decision request` whose scope and amount cover it (paths are finite because depth is 1 and there are no loops);
  - each step's data kind, draft kind and decider are inside `owner_function`'s allow-list;
  - the total model calls of all Agent steps fit the profile (`max_calls` 1..4, `tool_pack_contract.py:107`) and the 8000-byte input limit (`pack_worker.py:33`).
  - Errors carry `node_ref`, as Studio errors do (`studio.py:40-43`), so the card can be highlighted.
- Chat drafting: reuse the Studio `inventory_graph` authoring mode (whole definition proposed, compiler-validated, outcomes `ready / unsupported / needs_information`; `studio_authoring.py:66`, `:147-199`, `:242-260`) as the model for a `flow_graph` proposal kind on `smb.authoring.request`.

### 5.4 Judgment: a read-only trial on the same machinery

- Same run model, `mode='trial'`. Read and compute steps run exactly as in live use, on recent real data, with frozen facts (`pack_runtime.py:187-202`). Agent steps call the real model.
- Every handler with effect class `draft | money | external` has two forms: `preview` (returns the payload that would be created; stores an immutable row like `smb.tool.draft`, `pack_runtime.py:381-396`) and `live`. The dispatcher refuses a live handler for a trial run, in one place.
- In trial mode, decision, question and notify steps write preview rows only: no `smb.flow.decision`, no inbox item, no activity. A decision step continues on the "approved" path, so the customer can see what would follow, and every later money or external step is marked "not executed in trial". A question with no stored rule stops the trial with "answer needed".
- **Fix F7 in the pack runtime at the same time:** open an `smb.pack.effect` only for runs of a `published_asset`, or for runs without a trial flag. This change needs `tests/test_pack_effects.py` to publish first, or to pass an explicit live run, because the fixture currently relies on candidate runs (F7).

### 5.5 Judgment: requesting the existing evaluation rule from a screen button

- Keep the rule: publishing needs a verified real-model run of exactly this compilation (`pack_builder.py:101-106`). The read-only trial **is** that run.
- **Button "시험 실행" (trial run)** on the sheet: `_compile()` → `_candidate()` → `smb.flow.run(mode='trial', version=candidate)`. The worker picks the run up from the due list. The card screen polls the run, as Studio does with `studio_poll` (`studio.py:190-200`).
- **Button "사용 시작" (start using)**: `_publish()`, which looks for a verified trial run of this compilation with `execution_kind='real'` and a complete trace (`smb.inference.run._trace_ready`, `agent_inference.py:77-90`). It then creates the published version and the trigger record (schedule or event binding), switched **off**, as delivered workflows do today (`pack_schedule.py:270-279`). Switching it on is a separate manager action (`pack_schedule.py:194-224`).
- Budget: the gateway already refuses calls once the monthly budget is used up (F5). The screen should also show the remaining budget before the trial, which today only the control plane computes (`request_trial_run.py:32-35`). That needs a small usage read-back into the customer database.
- The vendor `trial-run` command can stay for delivered templates. Its subject is hard-coded to the POS shape (`trial_run.py:45-46`), so it does not extend to catalog workflows without change.

### 5.6 Risks

| Risk | Why | Mitigation (judgment) |
|---|---|---|
| A trial has side effects | F7: a verified candidate run opens an approval request today when live effects are on | Preview/live handler split, dispatcher check, and the F7 fix with updated tests |
| A trial with a wait or a question cannot finish | A trial runs on recent data and cannot wait days for an answer | Resolve waits from current data in trial; stop with "answer needed" when no rule is stored; publish needs a trial that reached the end |
| The decision guard is bypassed by a direct document write | Catalog draft steps create Odoo documents | Reuse the `purchase.order` create/write/confirm guards (`approval.py:259-300`) for every money document kind; add the same for `sale.order` |
| Job-function scope has no data | No job-function model exists (4.3) | Introduce `smb.job.function` first; until then, scope = manager group, and the validator records `owner_function` without enforcing it |
| Two routing implementations drift | If the worker also evaluates branches (the Studio precedent) | Only the server routes; the worker receives one Agent step at a time |
| Model cost of many Agent steps | `max_calls` is 1..4 per run (`tool_pack_contract.py:107`), the inference mixin caps at 4 calls and 6000 micro-USD (`agent_inference.py:52-54`) | Budget per flow version computed at compile time; refuse definitions that exceed it |
| Rollback needs a new model run | Acceptance is by compilation id (`pack_builder.py:101`) | Offer "restore version N" that re-points to the existing published version instead of recompiling; this needs a new, explicit operation on the definition |
| Compiler changes invalidate published flows | `_validate` recompiles (pattern of `pack_builder.py:57-69`) | Freeze `flow-steps@1`; add `@2` beside it, never edit in place |

---

## 6. Tests and test seams

Counts are `def test_` lines counted with grep on 2026-11-20 (approximate; subTests not counted). Nothing was run.

### 6.1 Odoo tests (`custom_addons/*/tests`)

| File | Tests | Covers |
|---|---|---|
| `agentic_smb/tests/test_pack_runtime.py` | 66 | Pack compiler (`PackCompilerTest`, `:108`), builder (`:202`), run create/begin (`:244`), frozen reads (`:323`), model-call reservation (`:397`), drafts (`:466`), evaluation (`:549`), finish (`:583`), trace (`:669`), handler tables (`:702`), HTTP routes (`:730`) |
| `agentic_smb/tests/test_pack_publish.py` | 10 | Publication rule (real verified run of this compilation) |
| `agentic_smb/tests/test_pack_schedule.py` | 24 | `smb.pack.schedule` due, start, switch, move on publish |
| `agentic_smb/tests/test_pack_effects.py` | 59 | Effect open, approve, decline, withdraw, authorize, receipt |
| `agentic_smb/tests/test_pack_effect_expiry.py` | 8 | Expiry cron |
| `agentic_smb/tests/test_pack_effect_ui.py`, `test_pack_run_ui.py` | 38, 14 | Screens of effects and runs |
| `agentic_smb/tests/test_tool_packs.py` | 14 | Enablement per database |
| `agentic_smb/tests/test_workflow_install.py` | 21 | Delivered workflow install, template update, customer-modified state |
| `agentic_smb/tests/test_agent_models.py`, `test_knowledge_builder.py`, `test_improvement.py` | 12, 21, 12 | Family A compile, candidate, publish; improvement cases |
| `agentic_smb/tests/test_authoring.py`, `test_authoring_http.py` | 15, 4 | Natural-language patch scope, apply, revert |
| `agentic_smb_pos_sales/tests/test_pos_sales_pack.py` | 17 | POS sales handlers |
| `agentic_smb_pos_sales/tests/test_pos_daily_close_workflow.py` | 6 | Delivered `pos.daily_close` workflow |
| `agentic_smb_pos_sales/tests/test_collection_schedule.py` | 13 | Collection slots |
| `agentic_smb_replenishment/tests/test_studio.py`, `test_studio_control.py`, `test_studio_expression.py` | 25, 29, 11 | Studio compilers 1/2/3, trial task, publish, routing and wait |
| `agentic_smb_replenishment/tests/test_studio_authoring.py` | 32 | Whole-graph authoring proposals |
| `agentic_smb_replenishment/tests/test_replenishment_approval.py` | 41 | Owner approval of purchases, document guards |
| `agentic_smb_replenishment/tests/test_tool_packs.py` | 13 | Replenishment pack declaration |

### 6.2 Pure and worker tests (`dev/smb_os`, run without Odoo)

| File | Tests | Covers |
|---|---|---|
| `test_tool_pack_contract.py` | 53 | Pack declaration rules |
| `test_workflow_contract.py` | 18 | Template rules |
| `test_schedule_rules.py`, `test_schedule_service.py` | 19, 42 | Due logic; schedule worker loop |
| `test_pack_worker.py` | 21 | Worker graph with a fake server and a fixture model; resume from checkpoint; genericity guard |
| `test_pack_executor.py` | 15 | Effect executor |
| `test_pack_run_view.py`, `test_pack_effect_states.py` | 30, 12 | Display text; effect state machine |
| `test_inventory_graph_worker.py`, `test_inventory_control_worker.py`, `test_inventory_expression.py`, `test_inventory_authoring.py` | 4, 9, 7, 4 | Studio worker and pure contracts |
| `test_studio_worker.py`, `test_authoring_worker.py` | 2, 3 | Queue consumers |

Control plane: `saas/tests/unit/application/test_trial_run.py` (15) and `saas/tests/unit/domain/test_trial_run.py` (2); the CLI cases in `saas/tests/unit/test_cli.py:808-840`; the fake admin port records trial runs (`saas/tests/fakes.py:302-303`, `:376-391`).

End-to-end scripts that use the real model (not unit tests): `docs/implementation/b2b-custom-package/stage2/e2e_delivered_workflow.py`, `stage3/e2e_delivery_rehearsal.py`, `docs/implementation/agentic-smb-os/pos-sales/e2e_pos_sales.py`, `docs/implementation/saas-agent-platform/phase4/e2e_tool_packs.py`.

### 6.3 Test seams that a catalog workflow can reuse

- **Pack fixture.** `PackFixture` (`tests/test_pack_runtime.py:26-106`) creates manager and worker users, a store, a synthetic POS connection and a reconcile job, and has helpers `definition()`, `candidate()`, `new_run()`, `started()`, `read_both()`, `model_call()` (reserve and settle without a model, `:80-83`), `finished()`. Effect tests extend it (`tests/test_pack_effects.py:39-75`).
- **Settings writers.** `tests/pack_settings.py`: `set_tool_packs`, `set_workflows`, `set_live_effects`, `set_receipt_secret` write the database settings as the control plane does.
- **The worker seen as a test double.** Every worker step is a server method, so Odoo tests drive a run by calling `_begin`, `_read_tool`, `_reserve`, `PackCall._settle`, `_log`, `_draft`, `_finish` with `with_user(worker)`. No model and no HTTP is needed.
- **Fake server and fixture model for workers.** `FakePackServer` (`dev/smb_os/test_pack_worker.py:73`) and `make_model` (`:143`), a `BaseChatModel` that returns a fixed structured answer; `Killed` (`:69`) simulates a crash for resume tests. `GenericityGuardTest` (`:360-372`) fails if the worker names any domain word. A new flow worker should get the same guard.
- **Pure contracts.** `flow_contract.py` can be tested like `tool_pack_contract.py` and `workflow_contract.py`: registry objects are constructed per test (`PackRegistry()`, `WorkflowRegistry()`, `tool_pack_contract.py:284`, `workflow_contract.py:135`), so tests do not touch the process registry.
- **HTTP.** `tests/http_case.py` (`SmbHttpCase`, used at `tests/test_pack_runtime.py:730`) for bearer-route tests.
- **Fakes for the control plane.** `saas/tests/fakes.py` and `saas/tests/wiring.py` (`request_trial_run`, used at `saas/tests/unit/application/test_trial_run.py:20`).

### 6.4 Existing tests that a change would touch

- Changing F7 (no effect for candidate runs) changes `tests/test_pack_effects.py`, whose fixture opens effects from candidate runs (`:57-61`, via `tests/test_pack_runtime.py:61-70`).
- Adding schema 7 means one more override of `_compile`, `_validate`, `_candidate`, `_publish` beside the existing ones (`agent_builder.py:63`, `:143`, `:156`, `:174`; `pack_builder.py:23`, `:57`, `:72`, `:88`; `studio.py:57`, `:233`, `:248`, `:283`). Two `_publish` wrappers run for every compilation and must stay compatible: `improvement.py:283-289` (locks and checks an improvement case) and `pack_schedule.py:256-268` (only for pack compilations). The existing compile and publish tests (`test_pack_runtime.py:108-243`, `test_pack_publish.py`, `test_studio.py`, `test_agent_models.py`) guard the dispatch.

