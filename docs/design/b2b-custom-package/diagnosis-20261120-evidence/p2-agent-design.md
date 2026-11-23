# P2 Diagnosis: Is the system designed so the Agent's abilities can be used to the fullest?

Status: complete (all 10 sections)

Scope: read-only review of branch `codex/smb-os-foundation-20261106` at `de8cd22e` (2026-11-20). Criteria follow the
principle-2 row of `docs/design/b2b-custom-package/diagnosis-20261120.md:17`: the Agent (1) reads business data broadly,
(2) writes inside fixed controls, (3) reads company rules from the system, (4) reuses a human answer in later runs,
(5) is usable by outside agents (Claude, ChatGPT) under the same controls, plus the cost of adding a capability.
"Fact" lines cite code or docs. Lines marked **Judgment** are my assessment.

## 1. Summary

Overall judgment: the principle is **partly met on the control side and largely not met on the capability side**.

- **Fact.** There are 4 tool packs with 8 read tools (2 of them synthetic), 4 action tools (1 synthetic, 2 draft, 1 native purchase) and 1 owner-approved send tool; every read is a
  zero-argument view of pre-computed facts about one fixed subject (`pack_tools.py:14-15`, section 3). No tool reads
  sales orders, invoices, partners, the product catalog, POS orders or HR.
- **Fact.** In the generic runtime the model gets no tools at all and fills one structured form; all fields except
  `summary` must equal the server's own computation (`pack_worker.py:109-117`, `pack_handlers.py:114-134`). In
  replenishment the server also fixes the quantity and each action's precondition (`replenishment.py:546-547`, `:763-797`).
- **Fact.** Guards are strong and server-side: frozen facts, evaluators, decision provenance, per-run and per-tenant
  model budgets, owner approval with delegation, 24-hour expiry, one-time dispatch and an ORM-level purchase guard.
- **Fact.** No MCP server, OpenAPI description or guarded generic tool endpoint exists; Odoo's own `/json/2` API is
  present but bypasses the agentic controls (`addons/rpc/controllers/json2.py:48-56`).
- **Fact.** Company rules live in Python and prompt text; there is no memory model and no "ask a person, then continue"
  path; the knowledge lifecycle and the improvement loop serve only the synthetic spend agent.
- **Fact.** Making the model copy `task_ref`, `facts_hash` and evidence UUIDs causes measured failures (2 of 11 real
  decisions) that end the goal (`08-customer-replenishment.md:1017-1019`, `replenishment.py:846-855`).
- **Judgment.** Adding a read-and-draft capability is cheap (about 1 to 2 days, no worker change, proven by `pos.sales`);
  adding a capability that acts on Odoo documents is expensive because the generic runtime allows one draft action and
  the only acting agent (replenishment) is a separate `own` runtime.
- **Judgment.** The highest-value next steps toward the principle are: server-injected identifiers (G4), generic
  read tools with typed arguments over core Odoo objects behind the same freeze/trace layer (G1, G2), and an MCP
  adapter over the pack registry that reuses the same handlers, budgets and approvals (G3).

## 2. Agent architecture as built

```
 control plane (saas/)                       customer Odoo DB (custom_addons/)                       worker host (dev/smb_os/)
 ---------------------                       ---------------------------------                       -------------------------
 plans.json / bundles.json  --writes-->  ir.config_parameter agentic_smb.tool_packs
 lease + gateway token  ------------------------------------------------------------------------>  tenant_runtime.serving()
 model gateway POST /v1/responses  <------------------------------------------------------------  ChatOpenAI(base_url=gateway)
   (budget ledger, text-only,                 tool_packs/*.json --> PackRegistry (per process)
    function tools only)                      compilers: smb-linear-1 | smb-pack-1 | native-inventory-1/2/3
                                              runtimes:  smb.pack.run (generic) | smb.replenishment.run (own) | smb.agent.run (i3/i4)
                                              /smb/v1/... JSON-RPC, bearer API key + role group  <--  ControlClient.request()
                                              handlers: READ / DRAFT / EVALUATOR / SUBJECT / SEND tables
                                              effects:  smb.pack.effect (owner approval, delegation, budget) -> executor
                                                        smb.replenishment.approval (separate owner approval of purchases)
```

Components (facts):

- **Pack contract and registry.** A pack is a JSON file with `tools` (kind `read` or `action`) and `evaluators`
  (`custom_addons/agentic_smb/tool_pack_contract.py:17-34`). Action effects are only `draft`, `synthetic`, `virtual`;
  `external` exists only as a send tool that a workflow can never hold (`tool_pack_contract.py:19-23`, `:136-138`).
  Two runtimes exist: `own` and `generic` (`:24`). A `generic` pack must have exactly one draft action
  (`:217-220`), 1 to 4 subject fields (`:221-224`) and an `agent` block whose `max_calls` is 1 to 4 (`:104-115`).
  A pack is on per database when its modules are installed and the setting `agentic_smb.tool_packs` lists it
  (`:319-331`, `custom_addons/agentic_smb/models/tool_pack.py:23-45`).
- **Compilers.** All three families accept one fixed straight line:
  - `smb-linear-1` (core synthetic spend goal): start, 1-2 knowledge, at most 2 reads, one agent, one action, one
    verify, end; branching refused (`custom_addons/agentic_smb/models/agent_compiler.py:9`, `:72-95`).
  - `smb-pack-1` (generic packs): exactly start, every read of the pack once, agent, draft, verify, end
    (`custom_addons/agentic_smb/models/pack_compiler.py:15`, `:55`, `:89`, `:101`). Knowledge nodes are not a node
    kind here (`pack_compiler.py:18` PORTS has no `knowledge`).
  - `native-inventory-1/2/3` (replenishment studio): exactly 7 nodes (`custom_addons/agentic_smb_replenishment/models/studio_compiler.py:74`,
    `:129`), or exactly 13 nodes and 17 edges with registered conditions (`studio_control_compiler.py:35`), or 14-16
    nodes with 1-3 loops (`studio_expression_compiler.py:21-30`).
- **Generic runtime.** `smb.pack.run` freezes each read result on first call (`custom_addons/agentic_smb/models/pack_runtime.py:187-202`),
  reserves worst-case model cost before each call and refuses past `max_calls` (`:219-238`), accepts one immutable draft
  only after all reads and one settled model call (`:264-289`, `:381-396`), and verifies only when the evaluator passes
  and the trace was received (`:296-324`). Verified + live switch opens an owner-approval effect (`:321-323`).
- **Generic worker.** `dev/smb_os/pack_worker.py` builds a LangGraph from the compiled asset (`:87-137`). Read and
  draft nodes are called by the graph, not by the model (`:105-107`, `:118-120`). The Agent node is
  `create_agent(model, [] , response_format=ToolStrategy(schema))`: **the model gets zero tools** and returns one
  structured object (`pack_worker.py:109-117`). Input is capped at 8000 bytes (`:33`, `:54-55`).
  Tools are generated from the pack JSON with no arguments (`dev/smb_os/pack_tools.py:14-26`, `:35-51`).
- **Own runtime (replenishment).** `dev/smb_os/replenishment_worker.py` gives the model two zero-argument read tools
  and a five-value decision schema (`:217-231`, `:249-252`, `dev/smb_os/replenishment_schema.py:8-16`). The prompt text
  lives in the worker (`replenishment_worker.py:32-67`). The server applies the decision to native Odoo documents
  (`custom_addons/agentic_smb_replenishment/models/replenishment.py:738-805`).
- **Other model call sites.** Seven `create_agent` sites, each bespoke: `i3_worker.py:161`, `i4a_worker.py:173`,
  `i7_worker.py:116`, `inventory_graph_worker.py:127`, `pack_worker.py:109`, `portfolio_worker.py:116`,
  `replenishment_worker.py:249` (all in `dev/smb_os/`). Every tool in these files takes no arguments
  (for example `i3_worker.py:141-150`, `:214-217`, `i7_worker.py:95-105`, `portfolio_worker.py:103-110`).
- **Model gateway.** `saas/application/relay_model_call.py` authenticates a tenant token, reserves worst-case cost in a
  monthly ledger, refuses streaming, non-function tools and non-text input (`:52-95`). One HTTP path `/v1/responses`
  (`saas/infrastructure/model_gateway_server.py:18`), one provider adapter (`saas/infrastructure/openai_responses_provider.py:37`),
  one priced model `gpt-6-luna` (`saas/config/model_prices.json:3-5`). Every profile uses `reasoning_effort: none`,
  10000 input / 1000 output tokens (`custom_addons/agentic_smb/models/agent_profile.py:2-11`; worker side
  `pack_worker.py:82-84`).

**Judgment.** The architecture is a strong *control* architecture (freeze, reserve, verify, approve), but the model is
placed at the narrowest point of it. In the generic runtime the model cannot choose what to read, cannot pass
arguments, and cannot call any tool; it fills one form from facts the graph already fetched.

## 3. Tool inventory per pack and coverage gaps

| Pack (runtime) | Tool | Kind / effect | Odoo objects actually touched | Evidence |
|---|---|---|---|---|
| `core.synthetic` (own) | `read_goal` | read | `smb.goal` (synthetic goal) | `custom_addons/agentic_smb/tool_packs/core.synthetic.json:10-15` |
| | `read_policy` | read | `smb.delegation`, `smb.budget.account` (synthetic) | `core.synthetic.json:16-21` |
| | `synthetic.spend` | action / synthetic | synthetic provider, no real payment | `core.synthetic.json:22-27` |
| `sales.settlement` (generic) | `read_settlement_policy` | read | none (constant dict) | `custom_addons/agentic_smb/models/pack_handlers.py:93-96` |
| | `read_settlement_reconciliation` | read | `smb.connector.connection`, `smb.reconcile.job` (synthetic POS) | `pack_handlers.py:78-111` |
| | `draft_settlement_note` | action / draft | `smb.tool.draft` only | `pack_handlers.py:124-134` |
| | `send_settlement_note` | send / external (owner-approved, not callable by the model) | test outbox `settlement-mailbox`, amount 0 | `pack_handlers.py:152-158`, `sales.settlement.json:33-39` |
| `pos.sales` (generic) | `read_pos_sales_policy` | read | `smb.provider.connection` (timezone) | `custom_addons/agentic_smb_pos_sales/models/pos_sales_pack.py:46-52` |
| | `read_pos_sales_reconciliation` | read | stored reconcile job of one day; first 20 differences / 2000 bytes | `pos_sales_pack.py:20`, `:55-70` |
| | `draft_pos_sales_close_note` | action / draft | `smb.tool.draft` only | `pos_sales_pack.py:73-76` |
| `inventory.replenishment` (own) | `read_replenishment_inventory` | read | `product.product` qty fields, `purchase.order(.line)`, `smb.replenishment.arrival` | `custom_addons/agentic_smb_replenishment/models/replenishment.py:379-405` |
| | `read_replenishment_policy` | read | task policy fields, supplier `res.partner` id | `replenishment.py:402-404` |
| | `apply_replenishment_decision` | action / virtual | creates `purchase.order` (draft in customer mode), validates receipts (virtual mode) | `replenishment.py:538-560`, `:752-797` |
| outside registry: i7 diagnosis | `read_connection_window`, `read_alert_status` | read | provider connection window | `dev/smb_os/i7_worker.py:95-105` |
| outside registry: portfolio | `read_portfolio_shortages`, `read_portfolio_suppliers` | read | up to 6 monitor lines | `dev/smb_os/portfolio_worker.py:103-110`, `custom_addons/agentic_smb_replenishment/models/monitor.py:18` |

Facts on coverage:

- No tool reads `sale.order`, `account.move` (invoices), `res.partner` lists, `product.template` catalog,
  `stock.quant` across products, `pos.order`, `hr.*` or payroll. The authoring guide says so for sales and settlement
  (`docs/implementation/saas-agent-platform/tool-pack-authoring-guide.md:105`). The POS projection writes
  `sale.order` and stock, but that is deterministic module code, not an Agent tool
  (`custom_addons/agentic_smb_pos_sales/models/pos_sales.py`, `env['sale.order']` use; the pack only reads the stored
  reconciliation, `pos_sales_pack.py:55-70`).
- Every read is about **one subject** fixed before the run (one connection, one business day, one product goal):
  `pack_runtime.py:145-155`, `replenishment.py:394-396`.
- No tool takes arguments. Generic tools use `NoArguments` with `extra='forbid'` (`pack_tools.py:14-15`, `:41-42`);
  the draft tool takes only `payload` and the model never calls it (`pack_worker.py:118-120`). Even knowledge search
  takes no query from the model: the query is fixed in the compiled node (`agent_compiler.py:62-65`,
  `dev/smb_os/i3_worker.py:214-217`).
- Write paths: only `smb.tool.draft` (generic), a draft or confirmed `purchase.order` and receipt validation
  (replenishment), and one test send (settlement). The model's free output in generic packs is one `summary` string;
  every other draft field must equal what the server computes from the facts
  (`pack_handlers.py:114-134`, `custom_addons/agentic_smb_pos_sales/pos_sales_rules.py:402-421`).
- In replenishment the quantity must equal the server's `new_order_qty` (`replenishment.py:546-547`), and each action
  is accepted only when the server's own precondition for it holds (`replenishment.py:763-797`).
- HR and payroll: no pack, no handler, no plan entry (`saas/config/tool_packs.json:1-30`). Payroll is not part of
  Odoo Community in any case (general Odoo knowledge, not verified in this repo).

**Judgment.** Against "read business data broadly", coverage is very narrow: 4 packs, 8 read tools (6 outside the synthetic pack), all fixed-subject,
zero-argument views of pre-computed facts, none over the core Odoo objects an SMB owner asks about (sales by period,
open invoices, customer balance, top products, staff). Against "write inside controls", writes exist only for one
purchase per goal and draft notes. The model's decision is mostly a copy of a server computation, so the LLM adds a
Korean summary and an action label, not judgment.

## 4. Guards and human-in-the-loop

Facts, by guard:

| Guard | Where | What it limits or enables |
|---|---|---|
| Pack entitlement per DB | `custom_addons/agentic_smb/tool_pack_contract.py:319-331`, `models/tool_pack.py:34-45`; plans `saas/config/plans.json:6`, bundle `saas/config/bundles.json:29-30` | Which capabilities a customer has. Missing setting = all installed packs on (local test mode). |
| Frozen facts | `pack_runtime.py:187-202`; replenishment `replenishment.py:749-750` (`replenishment_facts_changed`) | A run sees one snapshot; a stale snapshot refuses the effect. |
| Draft must equal facts | `pack_handlers.py:114-134`, `pos_sales_rules.py:411-421` | Only `summary` is free text. |
| Evaluator | `pack_runtime.py:291-318`, `pos_sales_pack.py:79-92` | Re-reads source documents; refuses a note about changed documents. |
| Decision provenance | `replenishment.py:731-736` | The applied decision must equal exactly one recorded model tool call. |
| Per-run model budget | `pack_runtime.py:204-238` (`max_calls` 2 in both generic packs: `sales.settlement.json:49`, `pos.sales.json:43`; contract cap 4: `tool_pack_contract.py:107`); replenishment `agent_inference.py:38-41` (4 calls, 6000 micro-USD per run) and `replenishment.py:290`, `:706-708` (24000 micro-USD per goal) | Reserve-before-call; unresolved usage blocks the next call (`pack_runtime.py:227-228`). |
| Input size | `pack_worker.py:33`, `:54-55`; `dev/smb_os/i3_worker.py:104`, `:114-115` (8000 bytes); `pos_sales_pack.py:20`; `monitor.py:18` | Bounds cost, and also bounds what the model can see. |
| Step limit | `pack_worker.py:147` (`recursion_limit` 24), `replenishment_worker.py:214` (16) | Graph cannot loop. |
| Tenant monthly budget | `saas/application/relay_model_call.py:52-72` | Atomic ledger per tenant, refuses when the month is used up. |
| Live switch | `custom_addons/agentic_smb/models/pack_effect.py:30`, `:38-46` | Only DB setting exactly `1` opens effect requests; manual per DB (`tool-pack-authoring-guide.md:83`). |
| Owner approval + delegation + budget | `pack_effect.py:219-239`, `:284-313`; `models/control_delegation.py:46-68` | Per effect: tool, counterparty, amount, period, grantor still manager; budget reserved at dispatch; one authorization only. |
| Expiry | `pack_effect.py:31`, `:145-172` (24 h); replenishment `approval.py:108` (24 h, capped by goal deadline), `replenishment.py:21` | A request that nobody decides ends; replenishment also cancels the draft and ends the goal (`approval.py:1-9`). |
| Owner approval of purchases | `replenishment.py:63` (`approval_on` required in customer mode), `:538-560`; ORM guard `approval.py:258-299` | Every customer purchase waits for the owner. The guard also blocks `write`/`create`/`button_confirm` bypasses. |
| Single correction retry | `replenishment_worker.py:133-149` | Only for `purchase_budget_exhausted`. |

Human-in-the-loop and escalation, facts:

- The only human touchpoints are approve / decline / withdraw of an effect or a purchase
  (`pack_effect.py:105-130`, `approval.py:29`) and the reopen of a failed monitor line
  (`docs/implementation/b2b-custom-package/08-customer-replenishment.md:1017`).
- A failed run ends an active replenishment goal with `inference_or_execution_failed`
  (`replenishment.py:846-855`). Escalation is a record state (`custom_addons/agentic_smb_replenishment/models/monitor.py:21-30` lists
  held reasons and states such as `owner_review` and `failed: 실패 사유 확인 필요`). No code sends a notification: no `mail.activity`,
  `message_post` or bus call exists in the three addons (grep over `custom_addons/agentic_smb*`, excluding tests).
- No tool lets the Agent ask a person a question during a run (no `interrupt` or ask tool in `dev/smb_os/*.py`;
  grep). The design wanted "user question / data wait" as an outcome (`docs/design/agentic-smb-os/03-agent-runtime.md`
  section 6.2, last paragraph).
- There is no autonomy tier: in customer mode no purchase can be confirmed without the owner, whatever its size
  (`replenishment.py:63`, `approval.py:261-267`). Delegation-based automatic dispatch exists only for the synthetic
  spend goal and for pack effects after per-effect approval (`control_delegation.py:46-52`).

**Judgment.** The guards are thorough and placed on the server, which is the right place. They are calibrated for
"the model is untrusted and may only fill a form". Several guards (draft must equal facts, quantity must equal
`new_order_qty`, copy `task_ref`/`facts_hash`) do not limit damage, they remove the model's choice. The human loop is
approve/decline only; there is no "ask, then continue", and exceptions surface only if the owner opens the screen.

## 5. Knowledge, rules and learning from corrections

Facts:

- **Knowledge store.** `smb.knowledge.document/rendition/index/chunk/snapshot/query/hit`
  (`custom_addons/agentic_smb/models/knowledge.py:28-369`), lexical search with PostgreSQL `simple` text search
  (`knowledge.py:15`, `:260`, `:320-321`). Only the `smb-linear-1` compiler has knowledge nodes, with a fixed query and
  `top_k` 1-3 (`agent_compiler.py:18`, `:62-65`). The generic compiler has no knowledge node (`pack_compiler.py:18`),
  and the replenishment and POS addons do not use knowledge (grep: only `studio_authoring.py` and tests mention it).
- **Where business rules live.**
  - Replenishment: mode rules as a Python dict (`replenishment.py:56-70`), action preconditions in Python
    (`replenishment.py:752-797`), and the same rules restated in English prompt text inside the worker
    (`replenishment_worker.py:48-67`). Per-goal numbers (target, budget, deadline, unit price, supplier) are in records
    (`replenishment.py:394-405`).
  - POS close: fixed policy dict in a handler (`pos_sales_pack.py:46-52`), the Korean instruction in the delivered
    workflow file (`custom_addons/agentic_smb_pos_sales/workflows/pos.daily_close.json:7`), and the system prompt in the
    pack file (`pos.sales.json:42`).
  - No table holds company-specific operating rules (for example "order from supplier A on Mondays", "never order
    product B in December") that an Agent reads at run time.
- **Learning from corrections.** `smb.improvement.case` freezes a failed run, the feedback and a repair request, builds a
  candidate asset and compares it on a frozen suite before publishing (`custom_addons/agentic_smb/models/improvement.py:19-30`,
  `:92-215`). It accepts only `smb.agent.run` (the synthetic spend agent, `improvement.py:25`) and one repair class,
  `query_configuration` (`improvement.py:29`). No memory model exists (grep for `smb.memory`, `memory_id`,
  `feedback_case`: no hits outside tests), although the design specifies one (`03-agent-runtime.md` section 10,
  third paragraph: `memory_id`, scope, value, source, validity, revision).
- **Authoring assistant.** A model may change only `agent.instruction` and `knowledge.query/top_k` of a linear
  definition (`custom_addons/agentic_smb/models/authoring.py:16`), or the inventory studio graph
  (`studio_authoring.py:19-26`). It does not cover generic pack definitions (no `pack` reference in `authoring.py`).

**Judgment.** Principle points (3) "read company rules from the system" and (4) "ask a human once, then remember" are
not met. Rules are code and prompt; changing a rule for one customer is a code change, a module upgrade and a template
DB update. The knowledge lifecycle is well engineered but reaches only the synthetic agent. The improvement loop is an
offline, engineer-driven regression flow, not a store-level "remember this answer".

## 6. Interfaces for external agents (MCP or equivalent)

Facts:

- No MCP server, OpenAPI description or generic tool endpoint exists in `custom_addons/`, `dev/smb_os/` or `saas/`.
  The only hits for `mcp`/`openapi` are the Toss Place provider contract (`dev/smb_os/toss_place.py:27`) and research
  notes (`docs/design/b2b-custom-package/diagnosis-20261120.md:24`).
- Existing agentic HTTP surface: JSON-RPC routes under `/smb/v1/...` with `auth='bearer', bearer_scope='smb_control'`
  (`custom_addons/agentic_smb/controllers/pack_runtime.py:11`, `:43`, `:59`, `:73`), a mandatory bearer header and a
  role group check per call (`controllers/control.py:13-24`, `models/control_record.py:69-72`). These routes are bound
  to one run or one effect reference; they are a worker protocol, not a tool catalogue an outside model could browse.
- Worker authentication: Odoo user API keys per role, sent as `Authorization: Bearer <role>_key`
  (`dev/smb_os/i2_worker.py:26-31`); in assigned mode the control plane lease returns the tenant address, role keys,
  runtime store DSN and a model-gateway token (`dev/smb_os/tenant_runtime.py:7-12`, `:33-34`, `:62-66`).
- Odoo core in this fork already ships a generic external API: `POST /json/2/<model>/<method>` with bearer API keys of
  scope `rpc` (`addons/rpc/controllers/json2.py:48-56`, module `auto_install: True`, `addons/rpc/__manifest__.py:12`)
  and per-model JSON schema pages `/doc-bearer/<model>.json` (`addons/api_doc/controllers/api_doc.py:167`). These
  enforce only Odoo access rights; none of the frozen-facts, evaluator, budget, approval or trace layers apply.
  The one exception is the ORM-level purchase guard, which any caller hits (`approval.py:258-299`).

**Judgment.** Principle point (5) is not met. An outside agent (Claude, ChatGPT, Gemini) has two options today: no
access, or a raw Odoo API key that bypasses the agentic controls. The building blocks for a guarded interface exist
(pack registry with summaries usable as tool descriptions, server handlers, bearer scopes, gateway budget pattern,
ORM-level guards), so an MCP adapter over the pack registry is a wrapping task, not a redesign. It would however
expose the same narrowness: 8 zero-argument reads over pre-computed facts.

## 7. Cost of adding a capability

Facts from the guide and from the last pack that was added:

- Guide steps for a new `generic` pack: JSON file, server handlers in up to five tables, catalog line in
  `saas/config/tool_packs.json`, plan entry, tests, template DB update
  (`docs/implementation/saas-agent-platform/tool-pack-authoring-guide.md:50-58`). Worker code is "usually not needed"
  (`:54`); a new tool kind beyond read/draft/send stops with `pack_tool_kind_unsupported` (`pack_tools.py:49-50`).
- The `pos.sales` commit `ef6802ea` added 5,398 lines in 39 files. The Agent-facing part was the pack file (101 lines),
  handlers (85) and their tests (280); the rest was data plumbing: projection model (846), rules (302), collector
  (106) and tests (`git show --stat ef6802ea`). It changed no file under `custom_addons/agentic_smb/` and none of
  `pack_worker.py`, `pack_tools.py` or `schedule_service.py` (`git show --name-only ef6802ea`).
- A pack that needs a preparation step also needs worker code: `pos_sales_day` is a hard-coded entry in
  `custom_addons/agentic_smb/workflow_contract.py:25-27` and `dev/smb_os/schedule_service.py:228`.
- An `own` pack needs its own run model, worker, prompt, compiler and approval flow; replenishment is about 4,600 lines
  of models (`custom_addons/agentic_smb_replenishment/models/*.py`, `wc -l`) plus several workers.
- Every new view or table needs a template DB update, and `-u agentic_smb` fails on DBs with `website`
  (`08-customer-replenishment.md:841`).
- The guide is partly stale: it says pack assets cannot be published (`tool-pack-authoring-guide.md:106`) but
  `pack_builder.py:88-116` publishes after a real-model verified run; it says there is no approval screen (`:110`) but
  `custom_addons/agentic_smb/views/smb_pack_effect_views.xml` exists; it says handlers go in `pack_handlers.py` (`:53`) but
  `pos.sales` registers them from its own addon (`pos_sales_pack.py:9`).

**Judgment (estimate).** For a read-and-draft capability over data that already exists in Odoo: about 1 pack JSON,
150 to 300 lines of handler and rule code, 300 to 500 lines of tests, no worker or compiler change, one module upgrade
and one template update; roughly 1 to 2 days of engineering. For a capability that acts (writes Odoo documents) the
generic runtime cannot host it (one draft action only, `tool_pack_contract.py:217-220`), so the cost is an `own`
runtime: weeks, as replenishment shows. For a capability that only needs "read sales by product for a period", there
is no generic read tool to reuse, so even a simple question costs a new pack. The marginal cost is engineering time,
not configuration: a customer or a delivery consultant cannot add a capability without a code release.

## 8. Strengths against the principle

Facts first, then why each one helps the principle (judgment in the second half of each item).

1. **Declarative capability registry.** Tools, evaluators, modules and entitlement are data
   (`tool_pack_contract.py:1-10`, `:284-331`), shared by Odoo, workers and the control plane
   (`saas/config/tool_packs.json`). This is the right base for exposing capabilities to any agent, internal or external.
2. **Generic runtime proven on a second pack without runtime changes.** `pos.sales` was added without touching the
   generic runtime, compiler or worker (`git show --name-only ef6802ea`: no file under `custom_addons/agentic_smb/`). The worker builds tools from the declaration
   (`pack_tools.py:35-51`).
3. **Server-side truth and verification.** Reads are frozen and hashed (`pack_runtime.py:187-202`), drafts are checked
   against facts (`pack_handlers.py:124-134`), evaluators re-read sources (`pos_sales_pack.py:79-92`), and the applied
   replenishment decision must equal a recorded model tool call (`replenishment.py:731-736`). This makes it safe to
   give the model more freedom later, because the server does not trust the model's text.
4. **Effect safety for real actions.** Owner approval, delegation scope, budget reservation, one authorization,
   idempotent recovery with provider lookup and signed receipts (`pack_effect.py:1-11`, `:284-313`;
   `dev/smb_os/pack_executor.py:1-7`, `:77-118`). The ORM-level guard on purchases (`approval.py:258-299`) protects
   data regardless of the caller, which is the pattern an external-agent interface needs.
5. **Cost control at two levels.** Per-run reservation before each call (`pack_runtime.py:219-238`) and an atomic
   monthly tenant ledger at the gateway (`relay_model_call.py:52-72`). A broader agent can be allowed without fear of
   runaway spend.
6. **Durable, acknowledged traces.** Every model input/output and tool call is written locally with `fsync` and
   acknowledged by Odoo, with replay of unacknowledged items (`dev/smb_os/agent_trace.py:34-57`); publishing requires
   a verified real-model run of the exact asset (`custom_addons/agentic_smb/models/pack_builder.py:101-106`).
7. **Prompt-injection stance in both prompt and server.** Prompts say supplied text is data
   (`sales.settlement.json:48`, `replenishment_worker.py:49`), and the server checks do not depend on the prompt.
8. **Tenant isolation for workers.** Lease-based assignment hands out per-tenant address, role keys, runtime store and
   gateway token; suspension stops the worker at the next renewal (`tenant_runtime.py:7-12`).

**Judgment.** The system has built the hard part (trustworthy execution) and left the part that uses the model's
abilities (perception breadth, tool choice, multi-step reasoning, memory, outside access) for later.

## 9. Gaps and risks

Severity is my judgment of the distance from the principle and the business impact for a per-customer SMB package.

### High

**G1. The model has no tools and no arguments in the generic runtime; its "decision" is a copy of server output.**
Evidence: Agent node created with an empty tool list (`dev/smb_os/pack_worker.py:109-111`); reads run by the graph
before the model (`pack_worker.py:105-107`); tools take no arguments (`dev/smb_os/pack_tools.py:14-15`, `:41-42`);
every draft field except `summary` must equal the server's expected value (`custom_addons/agentic_smb/models/pack_handlers.py:114-134`,
`custom_addons/agentic_smb_pos_sales/pos_sales_rules.py:402-421`). In replenishment the quantity must equal
`new_order_qty` and each action has a server precondition (`replenishment.py:546-547`, `:763-797`). The design
specified typed read arguments and query tools for the agent node (`docs/design/agentic-smb-os/07-builder-contract.md`
section 4 table, rows `read` and `agent`; `03-agent-runtime.md` section 6.1 `list_capabilities`).
Why it matters: the model's strengths (choosing what to look at, comparing alternatives, explaining anomalies) are
unused; the product pays model cost and model error rate for a step that code already decides. It also means the
platform has not yet been tested with a model that actually chooses tools in production.

**G2. Read coverage is a narrow fixed set; core SMB objects are invisible to the Agent.**
Evidence: 8 read tools across 4 packs, all fixed-subject (section 3 table); no reads of `sale.order`, `account.move`,
`res.partner`, product catalog, `pos.order` or HR (`tool-pack-authoring-guide.md:105`; `saas/config/tool_packs.json:1-30`).
Why it matters: the owner's everyday questions ("which products sold less this week", "who owes us money", "what
should I reorder across the shop") need a new pack with Python each time (section 7). The always-included Agent
platform cannot answer anything outside the delivered workflows.

**G3. No guarded interface for outside agents (MCP or equivalent).**
Evidence: no MCP/OpenAPI/tool endpoint in `custom_addons/`, `dev/smb_os/`, `saas/` (grep); worker routes are bound to
one run (`controllers/pack_runtime.py:11-41`); Odoo's generic `/json/2/<model>/<method>` exists with only ACL checks
(`addons/rpc/controllers/json2.py:48-56`); the business research names Claude (MCP) delivery as the market pattern
(`docs/design/b2b-custom-package/diagnosis-20261120.md:24`).
Why it matters: customers who already use Claude or ChatGPT cannot connect them under the approval, budget and trace
controls the product sells; the only path (a raw API key) bypasses those controls except the ORM purchase guard.

**G4. The model must copy opaque identifiers, and one copy error ends the goal.**
Evidence: decision schema requires `task_ref`, a 64-hex `facts_hash` and two `evidence_refs`
(`dev/smb_os/replenishment_schema.py:10-16`); the server refuses any difference (`replenishment.py:720-727`); a failed
run sets the goal to `failed` (`replenishment.py:846-855`); measured 2 copy errors in 11 real decisions
(`docs/implementation/b2b-custom-package/08-customer-replenishment.md:1017-1019`, also `:792`). Public ids are UUID4
and hashes are SHA-256 hex (`custom_addons/agentic_smb/models/control_record.py:41-42`, `:150`). Generic packs ask the
same: `evidence_refs` must equal the policy ref and the reconcile job UUID (`pack_handlers.py:121`,
`pos_sales_pack.py:64`, prompt `pos.sales.json:42`).
Why it matters: the server already knows every one of these values, so echoing them adds no information but adds a
failure mode of about 18 percent per decision in the measured sample. The provenance check (`replenishment.py:731-736`)
and the facts-changed check (`:749-750`) would still hold if the server injected these fields.

### Medium

**G5. Replenishment runs outside the generic runtime, with its own approval, budget and worker.**
Evidence: `runtime: own` (`inventory.replenishment.json:11`); own run model on `smb.inference.run`
(`replenishment.py:678`), own approval model (`approval.py:24-25`) versus `smb.pack.effect` (`pack_effect.py:1-11`);
the guide lists this as a limit (`tool-pack-authoring-guide.md:107`); `own` packs cannot declare send tools
(`tool_pack_contract.py:207-209`). Why it matters: two approval and budget systems to maintain, and the only
capability that writes real Odoo documents cannot benefit from generic improvements (or from a future MCP adapter
built on the generic layer).

**G6. Compilers accept one fixed line; a generic pack has exactly one draft action.**
Evidence: `pack_compiler.py:55`, `:89`, `:101`; `agent_compiler.py:82`, `:94-95`; `studio_compiler.py:74`, `:129`;
`tool_pack_contract.py:217-220`. Conditions and loops exist only in the inventory studio with fixed node counts
(`studio_control_compiler.py:35`, `studio_expression_compiler.py:21-30`). Why it matters: no multi-step plan, no
"read, decide which second read, then act", no run with two actions (for example draft a purchase and a note).

**G7. Context, reasoning and model choice are capped far below current models.**
Evidence: 8000-byte model input (`pack_worker.py:33`, `i3_worker.py:104`), which for Korean text is about 2,700
characters including the system prompt; difference sample of 20 rows / 2000 bytes (`pos_sales_pack.py:18-20`);
portfolio limited to 6 lines "to stay inside the model input limit" (`monitor.py:18`); `reasoning_effort: none` and
1000 output tokens in every profile (`agent_profile.py:2-11`); at most 4 calls (`tool_pack_contract.py:107`); one
priced model and one provider (`saas/config/model_prices.json:3-5`, `saas/infrastructure/openai_responses_provider.py:37`).
The design planned `operator_reasoning` and other tiers (`03-agent-runtime.md` section 11 table); none exist (grep).
Why it matters: a store with hundreds of SKUs or a day with many POS differences cannot be reasoned about in one
decision; the design trades capability for a byte cap that is a crude token proxy.

**G8. No memory and no "ask once, remember".**
Evidence: no memory model (grep for `smb.memory`, `memory_id`: none); improvement cases only for `smb.agent.run` and
only `query_configuration` (`improvement.py:25-29`); knowledge nodes only in `smb-linear-1` (`agent_compiler.py:18`,
`pack_compiler.py:18`). Why it matters: a correction from the owner ("this supplier is closed on Sundays") cannot reach
the next run without an engineer changing code or prompt.

**G9. Business rules live in Python and prompt text, duplicated.**
Evidence: mode rules (`replenishment.py:56-70`), action rules in code (`:752-797`) and restated in the prompt
(`replenishment_worker.py:48-67`); POS policy constants (`pos_sales_pack.py:46-52`). Why it matters: per-customer rules
need a release; prompt and server rules can drift (the server stays safe, but the model is then steered wrongly and
fails more).

**G10. Exceptions reach people only through record states; no question path inside a run.**
Evidence: no `mail.activity`/`message_post`/bus calls in the addons (grep); no ask or interrupt tool in workers (grep);
failed goals need a manual reopen (`08-customer-replenishment.md:1017`). Why it matters: an SMB owner who does not
open the screen misses an approval (which then expires after 24 h, `approval.py:108`, and ends the goal) or a failure.

**G11. No autonomy tier for real purchases (product decision).**
Evidence: customer mode always requires approval (`replenishment.py:63`, `approval.py:261-267`). Why it matters: safe,
but every reorder costs the owner an action; the existing delegation model (`control_delegation.py:46-68`) could
express "auto-approve below N won for supplier S" but is not used for purchases.

### Low

**G12. Prompt versions are labels, not hashes of the prompt text.** Evidence: `prompt_version` strings in profiles
(`agent_profile.py:8-11`, `replenishment.py:13`, `:66`) while the replenishment prompt text is in the worker
(`replenishment_worker.py:32-67`); the generic worker records only package versions (`pack_worker.py:75-76`), the
replenishment worker records a code hash (`replenishment_worker.py:107-118`). Generic pack prompts travel inside the
asset (`pack_runtime.py:332-333`), which mitigates it. Why it matters: a prompt edit in the worker without a label
bump makes two runs with the same `prompt_version` behave differently.

**G13. Worker URL pinning in development runners.** Evidence: `sync_pos_sales.py:118-119`, `sync_operations.py:23-24`,
`i2_worker.py:103-104`, `release_control.py:67`; services use the lease in assigned mode (`tenant_runtime.py:46-50`).
Why it matters: low; these runners cannot serve a real tenant, so operators must use the services.

**G14. Trace rules will block reasoning models.** Evidence: trace payloads with a `reasoning` key are refused and
capped at 48000 bytes (`custom_addons/agentic_smb/models/agent_runtime.py:10-18`); `_trace_ready` loads every event of
the store and filters in Python (`pack_runtime.py:251-262`). Why it matters: enabling reasoning or longer runs needs a
trace design change; event scans grow with store history.

**G15. Authoring guide partly stale.** Evidence: section 7 of this report. Why it matters: raises the cost of the next
pack for a new developer.

**G16. Live effects are a manual per-DB switch.** Evidence: `pack_effect.py:30`, `:38-40`,
`tool-pack-authoring-guide.md:83`. Why it matters: no plan-level rule decides when a customer may send.

## 10. Unverified points

- Nothing was run (read-only task). All claims come from source and docs at the working tree of 2026-11-20; two
  uncommitted doc files (`08-customer-replenishment.md`, `stage8/result-e2e-replenishment.json`) were read as they are.
- Whether the Odoo `rpc` module (`/json/2`) and `api_doc` are installed in the plan template and tenant databases, and
  whether customers receive Odoo API keys. `rpc` is `auto_install` (`addons/rpc/__manifest__.py:12`); installation in
  tenant DBs was not checked.
- The copy-error rate (2 of 11) is from one sample in the stage-8 checks; I did not verify it on more runs, and I did not
  test whether injecting `task_ref`/`facts_hash`/`evidence_refs` on the server would remove the failures.
- Whether the 8000-byte input cap is actually hit in production-like runs; I saw only the design comments that size
  the samples to fit it (`pos_sales_pack.py:18-20`, `monitor.py:18`).
- Model quality of `gpt-6-luna` with `reasoning_effort: none` for broader tool-choosing tasks; no run with tools or
  reasoning exists in the repo to compare.
- Korean retrieval quality of the `simple` text-search configuration (`knowledge.py:15`, `:320-321`).
- I read the inventory control and expression compilers only in part (headers and node counts), and did not read
  `portfolio.py`, `operations.py` (i7) or `pack_schedule.py` in full; their tool sets were taken from the worker files.
- The day estimate in section 7 is a judgment from the `pos.sales` commit size, not a measured effort.
- Payroll absence in Odoo Community is general Odoo knowledge, not checked in this fork.
