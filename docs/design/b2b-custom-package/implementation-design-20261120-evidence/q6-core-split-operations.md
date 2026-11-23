# Q6. Core split, bundle self-declaration and operations automation: current state and least-disruption design

Status: complete (all 6 sections)

Scope: read-only review of `C:\Users\aquap\Desktop\odoo` on 2026-11-20 (branch `codex/smb-os-foundation-20261106`, HEAD `de8cd22e`).
Nothing was run (no Odoo, no tests, no e2e). Every factual claim carries `path:line`. Sections marked **[judgment]** are
recommendations, not facts.

## Sections
1. Inventory of the core module (product features vs experiments, manifests, coupling points)
2. Control plane today (bundles, acceptance checks, setup steps, service assignments, templates, cells, upgrade-cell, backup/restore)
3. Operations today (service start, backups, CI, Docker tests, upgrade order, manual steps)
4. Recommended design per item (I5, I12, I13, E16, E17, x_ persistence test, I15, X9) [judgment]
5. Risks and things that cannot be verified by reading code
6. Existing tests and e2e scripts that guard these areas, and what to rerun after each change

---

## 1. Inventory of the core module

### 1.1 Manifests and dependencies

| Module | Version | Depends | Data / assets | Evidence |
|---|---|---|---|---|
| `agentic_smb` (core) | `20.0.11.0.0` | `web` only; python `jsonpatch` | 2 security files, 16 view files, 1 cron file | `custom_addons/agentic_smb/__manifest__.py:5,9-31` |
| `agentic_smb_pos_sales` | `20.0.1.3.0` | `agentic_smb`, `sale_stock` | access csv, data xml, 1 view file | `custom_addons/agentic_smb_pos_sales/__manifest__.py:5,9-10` |
| `agentic_smb_replenishment` | `20.0.10.0.0` | `agentic_smb`, `purchase_stock` | groups, access, 5 view files, approval cron, Owl studio assets | `custom_addons/agentic_smb_replenishment/__manifest__.py:5,7-14` (`version` :5, `depends` :7, `data` :8-9, `assets` :10-14) |
| `agentic_smb_sample_pos` (test-only, outside `custom_addons`) | `20.0.1.0.0` | `agentic_smb` | only `providers/sample_pos.json` | `dev/smb_os/addons/agentic_smb_sample_pos/__manifest__.py:2-9` |

Facts that matter for I5/I13:
- The core description itself advertises "synthetic POS and agent execution" (`custom_addons/agentic_smb/__manifest__.py:4`).
- The core README still says version `20.0.9.0.0` while the manifest says `20.0.11.0.0` (`custom_addons/agentic_smb/README.md:3` vs `__manifest__.py:5`), and lists I2-I7 experiment features as the module's content (`README.md:5-29,37-41`).
- No module has a `migrations/` folder (the `find custom_addons -type d -name migrations` in the diagnosis, `docs/design/b2b-custom-package/diagnosis-20261120.md:150`; re-checked: empty output). The last code commit on the replenishment models (`de8cd22e`, 2026-11-18, touching `models/approval.py`) did not change the manifest version; the manifest was last changed in `fb46f071` (`git log -- custom_addons/*/__manifest__.py`).
- None of our modules inherits `res.partner`, `res.users`, `res.company`, `product.*`, `stock.*` or `sale.*`; the only standard-model extension is `purchase.order` (`custom_addons/agentic_smb_replenishment/models/approval.py:259`, `models/replenishment.py:879`). So the `res.partner` stored-field hazard (section 3.4) is latent today, not active.
- `models/__init__.py` imports all 48 model files unconditionally (`custom_addons/agentic_smb/models/__init__.py:1-48`).

### 1.2 Classification of core files: product vs experiment

The lab group exists but grants no access right; it only hides menus (`custom_addons/agentic_smb/security/agentic_smb_security.xml:31-35`, `views/agentic_smb_menus.xml:3-4`). So today the experiments are installed, have tables and ACLs, and are reachable by RPC for every customer; only their menus are hidden.

| Area | Files (core) | Status | Evidence |
|---|---|---|---|
| Store, membership, company scoping | `models/smb_store.py`, `views/smb_store_views.xml`, `controllers/foundation.py` | product | menu without lab group `views/agentic_smb_menus.xml:7-8` |
| Foundation diagnostic | `models/smb_foundation_check.py`, view | experiment (I1 diagnostic) | menu in lab group `views/agentic_smb_menus.xml:9-10` |
| Base record mixin + helpers | `models/control_record.py` | product infrastructure, but carries synthetic constants `MODE='synthetic'`, `BOUNDARY` and idempotency receipts in `smb.control.request` | `control_record.py:16-21,24,37-125`; `smb.control.request` used by `lookup`/`remember` `control_record.py:105-123` |
| Synthetic POS (11 models) | `pos_record.py`, `pos_source_event.py`, `pos_source_delivery.py`, `pos_external_order.py`, `pos_external_payment.py`, `pos_external_refund.py`, `pos_projection.py`, `pos_projection_receipt.py`, `pos_consumer_inbox.py`, `pos_outbox_event.py`, `pos_idempotency_record.py`, `pos_reconcile_job.py`, `pos_connector_connection.py`, `smb_synthetic_pos_scenario.py`, `controllers/pos.py`, `views/smb_pos_views.xml`, `views/smb_synthetic_pos_scenario_views.xml` | experiment | `_description` 'Synthetic ...' e.g. `pos_external_order.py:9`, `pos_connector_connection.py:37`; menus in lab group `views/agentic_smb_menus.xml:11-18` |
| Synthetic control loop (I2) | `control_goal.py`, `control_operation.py`, `control_reservation.py`, `control_evidence.py`, `control_deployment.py`, `control_snapshot.py`, `control_scenario.py`, `control_goal_revision.py`, `controllers/control.py` routes `/runtime/goals`, `/executor/operations` | experiment | `control_goal.py:14` 'I2 durable synthetic goal'; `control_operation.py:9`; routes `controllers/control.py:47,77,102`; menus `views/agentic_smb_menus.xml:19-22` |
| I2 records reused by product | `control_version.py` (`smb.agent.version`), `control_budget.py`, `control_delegation.py`, `control_event.py`, `control_request.py` | **product dependency with experiment names** | owner approval needs `smb.delegation`, `smb.budget.account` (`models/pack_effect.py:74-75`, `models/pack_effect_wizard.py:50-51,96`); pack runs and schedules point to `smb.agent.version` (`models/pack_runtime.py:60`, `models/pack_schedule.py:43`) whose description is 'Immutable I2 synthetic agent asset' (`control_version.py:7`); bundles extend `smb.control.event` (`agentic_smb_replenishment/models/replenishment.py:885`) |
| SDK agent run (I3) | `agent_runtime.py` (`smb.agent.run`, `smb.agent.model.call`), `controllers/agent_runtime.py`, `views/smb_agent_runtime_views.xml` | experiment; referenced by I4 builder and knowledge | `agent_runtime.py:21-24,138-141`; lab menu `views/smb_agent_runtime_views.xml:46` |
| Shared inference budget | `agent_inference.py` (abstract `smb.inference.run/call`), `agent_profile.py` | product (bundles inherit it) but named `I4_PROFILE`, `i3-luna-1` | `agent_inference.py:8-11,92-95`; `agent_profile.py:1-12`; inherited by `agentic_smb_replenishment/models/replenishment.py:678,872`, `portfolio.py:22,228` |
| Knowledge (I4) | `knowledge.py`, `knowledge_authoring.py`, `controllers/knowledge.py`, views | product candidate (menus not in lab group) but its trial path uses I2/I3 | menus `views/smb_knowledge_views.xml:72-74`; `knowledge.py:341-342` link to `smb.goal`/`smb.agent.run` |
| Agent definition, revision, compilation | `agent_builder.py`, `agent_compiler.py` | product base (packs and studio extend it); the I4 trial path is experiment | product extension `pack_builder.py:19-40` (falls back to `super()._compile()`); I4 trial `agent_builder.py:225-237` creates an `smb.agent.deployment` and `smb.goal` |
| Natural-language authoring (I4a) | `authoring.py`, `controllers/authoring.py`, view | product (studio extends it) | `agentic_smb_replenishment/models/studio_authoring.py:64,228,309` inherit `smb.authoring.request`, `smb.workflow.patch`, `smb.authoring.call` |
| Improvement experiments (I5) | `improvement.py`, `views/smb_improvement_views.xml` | experiment | `improvement.py:19-22` 'Frozen synthetic failure ...'; lab menu `views/smb_improvement_views.xml:28` |
| Release experiments (I6) | `release_target.py`, `controllers/release_target.py`, view; outside: `dev/smb_os/release_control.py` | experiment | `release_target.py:13-16,326-329`; lab menu `views/smb_release_target_views.xml:37` |
| Provider operations (I7) incl. Toss payment spec | `operations.py` (`smb.provider.connection`, `smb.provider.sync`, `smb.provider.payment`, `smb.operations.incident`, `smb.operations.run/call/event`), `controllers/operations.py`, `views/smb_operations_views.xml` | **mixed**: `smb.provider.connection` and `smb.operations.incident` are product (POS bundle extends them), the payments window/contract `toss-place-payments@1` and the I7 diagnosis run are experiment | `operations.py:13,17-19` (CONTRACT, PROFILE), `operations.py:51-55,305-308,336-339,349,388`; extended by `agentic_smb_pos_sales/models/pos_sales.py:85,529`; menu root `views/smb_operations_views.xml:54-57` |
| Provider registry + Toss entry | `provider_registry.py`, `providers/toss_place.json` | product mechanism; the Toss JSON (incl. `payments` capability) is provider data that belongs with the POS bundle | `provider_registry.py:1-15`; `providers/toss_place.json:1-13`; loaded by `operations.py:11` |
| Tool packs (registry, compiler, runtime, handlers) | `tool_pack_contract.py`, `models/tool_pack.py`, `pack_compiler.py`, `pack_runtime.py`, `pack_handlers.py`, `pack_builder.py`, `controllers/pack_runtime.py`, `views/smb_pack_run_views.xml` | product | `tool_pack_contract.py:1-10,215-220`; menu `views/smb_pack_run_views.xml:95` |
| `core.synthetic` pack (always on) | `tool_packs/core.synthetic.json` | experiment that is switched on in every DB | `tool_packs/core.synthetic.json:3,6-7` (`requires_modules: []`, `always_on: true`) |
| `sales.settlement` pack + handlers | `tool_packs/sales.settlement.json`, `models/pack_handlers.py:70-160` | built on the synthetic POS reconciliation, yet sold in the Starter plan | handlers read `smb.connector.connection` / `smb.reconcile.job` `pack_handlers.py:9-10,78-90`; Starter plan `saas/config/plans.json:6` |
| Owner approval (effects) | `pack_effect.py`, `pack_effect_wizard.py`, `controllers/pack_effects.py`, `pack_effect_*.py` (root), `views/smb_pack_effect_views.xml`, `data/pack_effect_cron.xml` | product | menu `views/smb_pack_effect_views.xml:194` |
| Schedules and delivered workflows | `pack_schedule.py`, `workflow.py`, `workflow_contract.py`, `schedule_rules.py`, `views/smb_pack_schedule_views.xml` | product, but core hard-codes the POS preparation name | `workflow_contract.py:25-27` (`PREPARATIONS = ('pos_sales_day',)`), `models/pack_schedule.py:68` (label of `pos_sales_day`) |

Test files that would follow the experiments (counts are `def test_` occurrences, approximate): `test_control_models.py` 21, `test_control_http.py` 11, `test_control_concurrency.py` 1, `test_pos_models.py` 23, `test_pos_http.py` 9, `test_pos_concurrency.py` 1, `test_improvement.py` 12, `test_release_target.py` 14, `test_release_target_http.py` 5, `test_agent_models.py` 12, part of `test_operations.py` 17 / `test_operations_http.py` 5, part of `test_foundation_models.py` 22 (all under `custom_addons/agentic_smb/tests/`). Roughly 110-150 of the about 467 core tests.

### 1.3 What bundle modules import from the core today (coupling points)

Python imports (non-test code):

| Core symbol | Used by | Evidence |
|---|---|---|
| `models.control_record`: `ControlError`, `atomic`, `canonical`, `digest`, `identifier`, `iso`, `lookup`, `money`, `now`, `remember`, `role` | 19 bundle files | e.g. `agentic_smb_pos_sales/models/pos_sales.py:16`, `agentic_smb_replenishment/models/replenishment.py:8`, `models/monitor.py:6`, `models/studio_authoring.py:11` |
| `controllers.control.ControlController` (base class whose own routes are the synthetic I2 goal/operation routes) | 6 bundle controllers | `agentic_smb_pos_sales/controllers/pos_sales.py:2`; `agentic_smb_replenishment/controllers/monitor.py:3`, `portfolio.py:4`, `replenishment.py:4`, `studio.py:4`, `studio_authoring.py:4`; routes `agentic_smb/controllers/control.py:47,77` |
| `tool_pack_contract.register_module_packs`, `workflow_contract.register_module_workflows` | both bundles | `agentic_smb_pos_sales/models/__init__.py:1-2`, `agentic_smb_replenishment/models/__init__.py:1` |
| `models.tool_pack`: `require_pack`, `enabled_packs`, `pack_for_compiler` | replenishment | `replenishment.py:9`, `studio.py:6`, `studio_compiler.py:7`, `studio_control_compiler.py:7`, `studio_expression_compiler.py:6` |
| `models.pack_handlers`: `draft_handler`, `evaluator`, `read_handler`, `subject_check`, `subject_names` | POS pack | `agentic_smb_pos_sales/models/pos_sales_pack.py:9` |
| `models.operations`: `REPORTED_FAILURES`, `timestamp` | POS | `agentic_smb_pos_sales/models/pos_sales.py:18` |
| `schedule_rules` | POS | `agentic_smb_pos_sales/models/pos_sales.py:15` |
| `models.agent_profile`: `I4_PROFILE`, `cost_micro`; `models.authoring.AUTHORING_PROFILE` | replenishment | `replenishment.py:7`, `portfolio.py:6`, `studio_authoring.py:9-10` |

Model-level coupling (Odoo `_inherit` of core models, besides the `smb.control.record` mixin used about 15 times):
`smb.provider.connection` (`pos_sales.py:85`), `smb.operations.incident` (`pos_sales.py:529`), `smb.inference.run/call` (`replenishment.py:678,872`, `portfolio.py:22,228`), `smb.control.event` (`replenishment.py:885`, `portfolio.py:237`, `studio_control.py:513`), `smb.agent.definition` (`studio.py:52`, `studio_authoring.py:320`, `studio_control.py:489`, `studio_expression.py:228`), `smb.agent.compilation` (`studio.py:231`, `studio_control.py:395`), `smb.agent.version` (`studio.py:311`, `studio_control.py:449`), `smb.authoring.request`, `smb.workflow.patch`, `smb.authoring.call` (`studio_authoring.py:64,228,309`). Direct `env['smb.store']` searches: `studio.py:158`, `studio_authoring.py:356`.

XML/xmlid coupling: POS menus hang under the I7 menu `agentic_smb.smb_operations_menu` (`agentic_smb_pos_sales/views/pos_sales_views.xml:177-182`; parent defined at `agentic_smb/views/smb_operations_views.xml:54`); replenishment root under `agentic_smb.agentic_smb_menu_root` (`agentic_smb_replenishment/views/replenishment_views.xml:10`); studio under `agentic_smb.smb_agent_builder_menu` (`agentic_smb_replenishment/views/studio_action.xml:6`). Group xmlids `agentic_smb.group_smb_operations_worker` / `group_smb_manager` are checked in bundle code (`pos_sales.py:73`).

Reverse coupling (core knows a bundle): only the preparation name `pos_sales_day` (`workflow_contract.py:25-27`, `models/pack_schedule.py:68`).

Already-existing extension mechanisms that a public API can formalise (no Odoo import, JSON in module folders): tool packs (`tool_pack_contract.py:1-10,218-220`), delivered workflows (`workflow_contract.py:1-11,160-162`), providers (`provider_registry.py:1-15`), pack handler tables (`pack_handlers.py:16-60`). The control plane already reads module-shipped JSON straight from addon folders for providers (`saas/infrastructure/provider_catalog_json.py:1-27`), while for tool packs it keeps a copy (`saas/config/tool_packs.json:1-31`) that a test compares with the module files (`saas/tests/integration/test_real_plans.py:102-124`).

---

## 2. Control plane today

### 2.1 Bundles and packages
- The catalog is `saas/config/bundles.json:1-51`: 6 bundles (`platform.core` required, `sales.orders`, `inventory.stock`, `purchase.orders`, `pos.toss_sales`, `inventory.replenishment`) and 3 cross checks (`bundles.json:46-50`). Three bundles are only standard Odoo apps (`bundles.json:10-25`), so not every bundle has a module of ours that could declare it.
- Domain: `BundleSpec` validates `setup` against the module constant `SETUP_STEPS` and `checks` against `ACCEPTANCE_CHECKS` (`saas/domain/package.py:29-37,56-88`); `CrossCheck` validates against `CROSS_CHECKS` (`package.py:91-104`). `PackageSpec` refuses unknown keys (`package.py:158-176`) and its digest is over `as_record()` (`package.py:178-181`), so adding a field changes digests only when present.
- Bundles have no version field (`package.py:56-67`); plans are lists of apps and packs (`saas/config/plans.json:1-17`).
- Reader: `saas/infrastructure/bundle_catalog_json.py:1-40` (unknown keys are errors).
- Tool pack catalog copy: `saas/config/tool_packs.json:1-31`, read by `saas/infrastructure/tool_pack_catalog_json.py:9-20`.
- Service roles: `saas/config/service_roles.json:1-10`; only `replenishment_worker` names a `required_module` (`service_roles.json:7-8`).

### 2.2 Acceptance checks (where bundle knowledge is hard-coded)
- Item derivation: `acceptance_items` (`saas/domain/acceptance.py:128-163`), cross items (`acceptance.py:166-174`).
- Hard-coded per-bundle facts in the domain: `StoreFacts` has named POS/replenishment fields (`acceptance.py:56-73`); judges per check name (`acceptance.py:251-270`); role-per-check map (`acceptance.py:28-29`); the domain imports the replenishment role constant (`acceptance.py:21`) and the connector role (`acceptance.py:19`).
- The reader adapter repeats the field names (`saas/infrastructure/odoo_shell_admin.py:55-68,88-97,159-162`).
- The Odoo-side fact script hard-codes models of both bundles: `smb.pos.sales.sync`, `smb.pos.sales.reconcile`, `smb.pos.sales.mapping`, `smb.replenishment.environment` (`saas/infrastructure/odoo_scripts/acceptance_facts.py:53-66,83-106`), and setup readers (`acceptance_facts.py:25-33,109-117`). One good seed of self-declaration already exists: the replenishment module computes its own counts (`_registration_counts`, `custom_addons/agentic_smb_replenishment/models/replenishment.py:190-193`, called at `acceptance_facts.py:84`).
- Workflow checks are generic (`acceptance.py:26,157-159,265-270`; facts `acceptance_facts.py:36-46`).

### 2.3 Setup steps
- Names: `SETUP_STEPS = ('company_currency_krw', 'warehouse')` (`saas/domain/package.py:29`).
- Executors: `saas/infrastructure/odoo_scripts/run_setup.py:6-37` (`STEPS` map at `:31`).
- Readers for acceptance: `acceptance_facts.py:25-33,109` (second copy of the same names).
- Bundles naming them: `bundles.json:19,34`.

### 2.4 Service assignments
- Schedules: `ListScheduleAssignments` serves tenants whose applied package has workflows, with roles `control_worker` and, if present, `operations_worker` (`saas/application/schedule_assignments.py:14-28`).
- Monitors: `ListMonitorAssignments` serves tenants whose package has bundle `inventory.replenishment` (`saas/application/monitor_assignments.py:13-25`; constants `saas/domain/replenishment.py:11-12`).
- CLI: `schedule-assignments`, `monitor-assignments` (`saas/infrastructure/cli.py:252-253`).
- Runtime consumers: `dev/smb_os/schedule_service.py:273-277` and `dev/smb_os/monitor_service.py:65-69` call `control_plane.schedule_assignments.execute()` / `monitor_assignments.execute()` in-process through `tenant_runtime.serve_cell` (`dev/smb_os/tenant_runtime.py:177-188,231-240`).
- Workload and role names are duplicated in the runtime: `schedule_service.py:33-35`, `monitor_service.py:28-29`, settings keys `tenant_runtime.py:33-34`.
- Preparation step wiring is POS specific: `schedule_service.py:225-229` registers only `pos_sales_day`; `Preparations` maps names to collectors (`schedule_service.py:46-56`).

### 2.5 Other bundle-specific control-plane code
- Replenishment registration use case (`saas/application/register_replenishment.py:1-40`, refusals on `BUNDLE` and `WORKER_ROLE` at `:32-36`), domain terms (`saas/domain/replenishment.py:1-60`), Odoo script (`saas/infrastructure/odoo_scripts/register_replenishment.py:24,41-50`), CLI `replenishment-register` (`cli.py:185-203`).
- Connector registration (`saas/application/register_connector.py`, `saas/infrastructure/odoo_scripts/register_connection.py`, CLI `connector-register` `cli.py:161-172`); collecting role `saas/domain/connector.py:18`.
- Default upgrade module list: `upgrade_modules = ('agentic_smb', 'agentic_smb_replenishment')` (`saas/infrastructure/composition.py:122`), used when `--module` is missing (`cli.py:233,385-387`). It omits `agentic_smb_pos_sales`.

### 2.6 Templates, cells, upgrade-cell, backup/restore
- Templates: plan templates `smb_os_tpl_<plan>` plus core template `smb_os_tpl_core` (`composition.py:106-107`); `choose_template` never copies a template with extra modules (`saas/domain/package.py:306-312`); `build-template` (`cli.py:121`).
- Cells: one cell `shared` whose Odoo config is a file on the workstation (`saas/config/cells.json:1-12`, `odoo_config` at `:6`); `code_version` is only a label (`saas/domain/cell.py:38`); module folders come from the cell config's `addons_path` (`saas/infrastructure/odoo_config.py:9-21`, `composition.py:238-242`).
- Upgrade: templates first on a copy then in place, then tenants one by one by id with suspend, dump, `-u`, fingerprint loss check, resume, or restore on failure (`saas/application/upgrade_cell.py:1-20,59-78,112-179,190-200`); rehearsal on restored copies (`upgrade_cell.py:203-221`); custom modules of a tenant's applied revision are added (`upgrade_cell.py:87-95`); selection and stop rule in the domain (`saas/domain/upgrade.py:28-46`). The Odoo call is a plain `-u <modules> --stop-after-init` (`saas/infrastructure/odoo_runner.py:30-44`). There is no notion of change type.
- Loss check patterns: `smb_%`, partner, users, company, `sale_%`, `account_%`, `stock_%`, `purchase_%`, `pos_%`, `product_%` (`saas/domain/fingerprint.py:11-14`, `loss_differences` `:74-88`). `x_%` tables and `ir_model_fields`/`ir_model` are not in the loss patterns or the checksum patterns (`fingerprint.py:12-15`); the restore comparison counts every public table (`saas/infrastructure/postgres_tenant_database.py:190-198`, `restore_differences` `fingerprint.py:46-71`).
- Backup/restore commands: `backup --kind snapshot|dump`, `restore`, `scheduled-backups --interval-hours --verify`, `prune-backups` (`cli.py:209-230`).

### 2.7 Count of places to edit when a new bundle is added (today)
From the facts above, a bundle with its own acceptance facts, a setup step, an always-on service and a schedule preparation needs edits in: `bundles.json`, `tool_packs.json`, `package.py:29-37`, `acceptance.py:21,28-29,56-73,251-264`, `odoo_shell_admin.py:66-67`, `acceptance_facts.py`, `run_setup.py:31`, a new `*_assignments.py` + CLI line + composition wiring, `service_roles.json`, `composition.py:122`, `workflow_contract.py:27`, `pack_schedule.py:68`, `schedule_service.py:228`, `docker/run_tests.py:18-19`, `Test-Docker.ps1:3`. That is 15 or more files in 3 code bases, consistent with the diagnosis estimate (`docs/design/b2b-custom-package/diagnosis-20261120.md:147`).

---

## 3. Operations today

### 3.1 How services are started
- Long-running processes are plain scripts run by hand: `dev/smb_os/schedule_service.py` (`main` `:282-299`, `run_passes` loop), `dev/smb_os/monitor_service.py` (`main` `:74`), the model gateway `cli gateway` (`cli.py:260-264`). Start scripts for the local dev setup exist: `dev/smb_os/Start-Local.ps1`, `Monitor-Local.ps1`, `Studio-Local.ps1` (folder listing).
- The runbook states the repository has no service-manager definitions (Windows service, systemd): `docs/implementation/b2b-custom-package/delivery-runbook.md:395`. Services are stateless and safe to restart (`delivery-runbook.md:388,395`), and both now share a terminate handler (`tenant_runtime.stop_on_terminate`, commit `de8cd22e` message item B; calls at `schedule_service.py:292`, `monitor_service.py:84`). In assigned mode nothing starts the monitor process for a tenant except a person (`docs/implementation/b2b-custom-package/08-customer-replenishment.md:698`, G1).
- The runtime imports the control plane composition root in-process (`dev/smb_os/tenant_runtime.py:177,188`), so a service host needs both code bases and the control DB credentials.

### 3.2 Backups
- `scheduled-backups --interval-hours 24 --verify` exists (`docs/implementation/saas-agent-platform/operations-runbook.md:45`; `cli.py:223-225`) but is not registered with any OS scheduler (`operations-runbook.md:202`). The monitor raises `backup_missing` / `backup_stale` after 36 h (same line). Backups are on the same disk, unencrypted, no off-site copy (`operations-runbook.md:201`).

### 3.3 CI
- There is no CI workflow: `.github/` holds only `ISSUE_TEMPLATE/` and `PULL_REQUEST_TEMPLATE.md` (upstream Odoo files). No other CI file (`.gitlab-ci.yml`, `Jenkinsfile`, `tox.ini`, `noxfile.py`, `Makefile`, `pyproject.toml`) exists at depth 3; only `ruff.toml` (upstream, `ruff.toml:2-3`).
- Docker Odoo tests: `dev/smb_os/docker/compose.yaml:1-46` (Postgres 18 + an image built from `dev/smb_os/docker/Dockerfile`, read-only mounts of the source, internal network), runner `dev/smb_os/docker/run_tests.py:16-55`. The allowed module sets are hard-coded (`run_tests.py:17-20`); the PowerShell wrapper only offers two of the three (`dev/smb_os/Test-Docker.ps1:3-4`), so the 3-module run needs `docker compose run --env SMB_TEST_MODULES=...` by hand. The runner rejects empty success and checks the source fingerprint before and after (`run_tests.py:24-32,40-55`).
- Slow Odoo-backed control-plane integration tests are opt-in with `SAAS_RUN_ODOO=1` (`saas/tests/integration/test_odoo_shell_admin.py:1-8`); PostgreSQL tests skip when the local cluster is down (`saas/tests/integration/pg_scratch.py:1,21-29`).

### 3.4 Upgrade order handling (manual knowledge only)
- The runbook scope is `-u` of our modules (`operations-runbook.md:93`, which still names only `agentic_smb` and `agentic_smb_replenishment`).
- Databases with `website` fail `-u <our module>` when the module adds a view; the workaround is `upgrade-cell --module base` (`operations-runbook.md:208`; project memory "Odoo update fails with website").
- A revision that adds a stored field on `res.partner`/`res.users` breaks the Odoo shell (used for suspend/resume) before the DB update, so the operator must suspend with the old code first, then deploy, then upgrade, then resume (`delivery-runbook.md:114-121`).
- After any model or view change, templates must be refreshed with `upgrade-cell --module base` or new tenants miss columns (`delivery-runbook.md:410`); measured 773-1,227 s for 4 templates (`operations-runbook.md:208,210,212`).
- None of these rules is encoded: `UpgradeCellRequest.modules` is whatever the operator passes (`cli.py:233,385-387`), and `odoo_runner.upgrade_modules` runs exactly that (`odoo_runner.py:43-44`).

### 3.5 What is manual today (summary)
Copying code into the cell's module folder (`docs/design/b2b-custom-package/diagnosis-20261120.md:146`), starting and restarting services (`delivery-runbook.md:395`), registering scheduled backups (`operations-runbook.md:202`), choosing `-u <module>` vs `-u base` and the suspend-first order (`operations-runbook.md:208`, `delivery-runbook.md:114-121`), refreshing templates (`delivery-runbook.md:410`), bumping module versions (no check exists; `de8cd22e` changed models without a bump), running the 3 test code bases and 13 e2e scripts by hand (section 6), and every delivery step through CLI + JSON (`delivery-runbook.md:11-21`, X9 in `docs/design/b2b-custom-package/ux-direction-20261120.md:118`).

## 4. Recommended design per item [judgment]

Everything in this section is a recommendation. Facts it relies on are cited; the rest is design.

Guiding choices (all [judgment]):
- Keep every Odoo model `_name` and table name as it is. Rename nothing that is stored; move only Python files, view files and ownership. Renaming `smb.agent.version`, `smb.delegation` and the like would be a data migration with no customer benefit.
- Reuse the three declaration patterns that already work (JSON next to the module, a pure-Python contract file with no Odoo import, a process-wide registry filtered per database): tool packs `tool_pack_contract.py:1-10,200-220`, workflows `workflow_contract.py:1-11`, providers `provider_registry.py:1-15` and `saas/infrastructure/provider_catalog_json.py:1-27`.
- Facts are read in Odoo by functions the owning module registers; verdicts stay in the control-plane domain with a small closed set of rule kinds. This keeps the existing guarantee "a fact that could not be read never passes" in one place (`saas/domain/acceptance.py:9-10,182-216`).

### 4.1 I5: core cleanup, public extension API, runtime package

**Target boundaries**

| Package | Contents | Installed for customers |
|---|---|---|
| `agentic_smb` (core) | store and membership; `smb.control.record` mixin and helpers; I2 records that the product uses (`smb.agent.version`, `smb.budget.account`, `smb.delegation`, `smb.control.event`, `smb.control.request`); agent definition, revision, compilation; authoring; shared inference (`smb.inference.run/call`, profiles); knowledge documents (decision below); tool packs, pack runtime, handlers registry, owner approval, schedules, delivered workflows; provider registry and the provider connection and incident without the payments window; new `api/` package; new bundle, widget and config contracts (4.2, 4.4, 4.5) | yes |
| `agentic_smb_lab` (new, `custom_addons/agentic_smb_lab`, depends `agentic_smb`, category `Hidden`) | synthetic POS (14 files listed in 1.2), `smb_synthetic_pos_scenario`, I1 foundation check, I2 loop (`control_goal`, `control_operation`, `control_reservation`, `control_evidence`, `control_deployment`, `control_snapshot`, `control_scenario`, `control_goal_revision`, the `/runtime/goals` and `/executor/operations` routes), I3 `agent_runtime` (+ the `evaluation_run_id` field of `smb.agent.version` as an `_inherit`), I4 trial path (`agent_builder.py:225-302`, the `goal_id`/`run_id` links of `knowledge.py:341-342`), I5 `improvement.py`, I6 `release_target.py`, I7 payments window (`smb.provider.sync`, `smb.provider.payment`, `smb.operations.run/call/event`, the mock `smb.operations.intake` `operations.py:483-497`), `core.synthetic` and `sales.settlement` packs and their handlers (`pack_handlers.py:70-160`), the lab group and lab menus | no |
| `agentic_smb_pos_sales` | gets `providers/toss_place.json` (today in core, `custom_addons/agentic_smb/providers/toss_place.json`) and the `pos_sales_day` preparation registration (4.2) | when sold |
| `smb_runtime` (new top-level folder, product runtime) | `tenant_runtime`, `schedule_service`, `monitor_service`, `monitor_worker`, `replenishment_worker`, `replenishment_schema`, `portfolio_worker`, `portfolio_schema`, `inventory_graph_worker`, `inventory_authoring`, `studio_worker`, `pack_worker`, `pack_tools`, `pack_executor`, `sync_pos_sales`, `pos_adapters`, `pos_contract`, `toss_place`, `agent_trace`, plus two extracted files `control_client.py` (today `i2_worker.ControlClient`, `dev/smb_os/i2_worker.py:14-26`) and `inference_budget.py` (today `i3_worker.InferenceBudget`, `load_model_key`, `dev/smb_os/i3_worker.py:103,254`) | on service hosts |
| `dev/smb_os` (stays, lab) | `i2/i3/i4a/i7_worker`, `prepare_*`, `verify_*`, `mock_*`, `synthetic_provider`, `release_control`, `sample_pos`, `toss_samples`, docker test harness | no |

Decision points inside the boundary:
- `sales.settlement` is in the Starter plan (`saas/config/plans.json:6`) but its handlers read only the synthetic POS reconciliation (`pack_handlers.py:9-10,78-90`). Moving it to the lab means removing it from Starter. This is a product decision for the user; the design assumes it moves.
- Knowledge (I4) menus are visible to customers (`views/smb_knowledge_views.xml:72-74`); only its trial path needs I2/I3. The design keeps documents, renditions, index, chunk and snapshot in core and moves only the trial path. No bundle uses knowledge today (only a key is dropped in `agentic_smb_replenishment/models/studio_authoring.py:269`).

**Public extension API** (`custom_addons/agentic_smb/api/`, re-exports first, no behavior change)

| Module | Exports | Source today |
|---|---|---|
| `api/records.py` | `ControlError`, `atomic`, `canonical`, `digest`, `identifier`, `iso`, `lookup`, `money`, `now`, `remember`, `role`, `RECORD_MIXIN = 'smb.control.record'` | `models/control_record.py:24-125` |
| `api/http.py` | `BundleController` (the `_control_call`, `_control_record`, `_fields` helpers, no routes); `ControlController` keeps the I2 routes and subclasses it, then moves to the lab | `controllers/control.py:12-46` |
| `api/registries.py` | `register_module_packs`, `register_module_workflows`, `register_module_providers`, `register_module_bundle` (new), pack handler decorators, `enabled_packs`, `require_pack`, `pack_for_compiler`, `register_preparation` (new), `fact_provider`, `setup_step` (new, 4.2), `widget`, `decision_source` (new, 4.4) | `tool_pack_contract.py:218-220`, `workflow_contract.py:160-162`, `models/pack_handlers.py:16-60`, `models/tool_pack.py:34-57` |
| `api/profiles.py` | `MODEL_PROFILE` (today named `I4_PROFILE`), `cost_micro`, `AUTHORING_PROFILE` | `models/agent_profile.py:11-16`, `models/authoring.py` |
| `api/providers.py` | `REPORTED_FAILURES`, `timestamp` | `models/operations.py:24-40` |
| `api/schedule.py` | `schedule_rules` | `schedule_rules.py` |
| `api/__init__.py` | `API_VERSION = 1`, a docstring listing the extendable model names (`smb.store`, `smb.provider.connection`, `smb.operations.incident`, `smb.inference.run/call`, `smb.control.event`, `smb.agent.definition/compilation/version`, `smb.authoring.request/call`, `smb.workflow.patch`, `smb.pack.*`) and the stable xmlids (root menu, a new product "connections" menu that replaces the I7 menu as parent of the POS menus, `smb_agent_builder_menu`, groups) | 1.3 |

Guard: a pure-Python test (no Odoo), for example `dev/smb_os/test_public_api.py` beside `test_tool_pack_contract.py`, that parses every `custom_addons/*/**.py` except core and lab with `ast` and fails on `odoo.addons.agentic_smb.<anything but api>`; the same rule shape as `saas/tests/unit/test_architecture.py:15-42`. Later the customer-module check (`saas/domain/custom_module.py:1-12`, reader `saas/infrastructure/custom_module_check.py`) gets the same rule as a violation kind.

**Migration steps (each step ends green)**
1. I5-a, API facade: add `api/`, switch the 19 bundle files and 6 controllers to it (mechanical), add the guard test. Rerun: Odoo 3 modules (Windows and Docker), dev/smb_os unit tests.
2. I5-b, product menu: add the product "connections" menu in core and re-parent the POS menus (`agentic_smb_pos_sales/views/pos_sales_views.xml:177-182`) before the I7 menu moves.
3. I5-c, split `operations.py` into `provider_connection.py` (core) and the lab payments part; split `pack_handlers.py` so the registry stays in core and the settlement handlers move; move `toss_place.json` to the POS module (the control plane already globs `*/providers/*.json`, `provider_catalog_json.py:21`).
4. I5-d, create `agentic_smb_lab` and move the files of the table above. Change `core.synthetic.json` to `requires_modules: ["agentic_smb_lab"]` (otherwise it stays on everywhere, `tool_pack_contract.py:200-212`) and update `saas/config/tool_packs.json` (parity test `saas/tests/integration/test_real_plans.py:102-124`).
   Data: there are no real customers yet (`docs/design/b2b-custom-package/diagnosis-20261120.md:187`, E4 `:269`). The moved models' tables match `smb_%`, so `upgrade-cell` would report them as lost and roll back every tenant (`saas/domain/fingerprint.py:12,74-88`). Therefore rebuild the templates (`build-template`) and re-create test tenants instead of upgrading them, and install `agentic_smb_lab` explicitly in dev databases and Docker runs. Add `agentic_smb_lab` to the allowed sets of `dev/smb_os/docker/run_tests.py:17-20` and `Test-Docker.ps1:3`.
   Guard: a control-plane domain rule that refuses any bundle or plan naming `agentic_smb_lab` (in `BundleSpec.__post_init__` `saas/domain/package.py:69-88` and the plan catalog), and a test that `smb_os_tpl_*` built from plans has no lab model.
5. I5-e, runtime package: first extract `control_client.py` and `inference_budget.py` inside `dev/smb_os` and leave re-exports in `i2_worker`/`i3_worker` so experiment scripts keep working; then move the product files to `smb_runtime/` and leave one-line wrappers at the old paths so runbook commands (`delivery-runbook.md:237,375`) keep working. Fix the hard-coded file list of `source_versions` in the same commit (`dev/smb_os/replenishment_worker.py:107-118`), or it raises on a missing path. Put the in-process control-plane import (`dev/smb_os/tenant_runtime.py:177,188`) behind one adapter module so it can later become an HTTP client.

**Layers in the control plane:** only the lab refusal rule (domain) and catalog parity (infrastructure tests). The rest is Odoo and runtime code.

### 4.2 I12: bundles declare themselves

**Declaration file**: `<module>/bundles/<bundle_id>.json`, parsed by a new pure-Python `custom_addons/agentic_smb/bundle_contract.py` (no Odoo import, like `tool_pack_contract.py`). Proposed schema v1, shown for the replenishment bundle (values reproduce today's `saas/config/bundles.json:37-49`):

```json
{
  "schema_version": 1,
  "bundle_id": "inventory.replenishment",
  "version": 1,
  "title": "재고 보충",
  "core_api": 1,
  "modules": ["agentic_smb_replenishment"],
  "requires": ["inventory.stock", "purchase.orders"],
  "tool_packs": ["inventory.replenishment"],
  "connectors": [], "workflows": [], "setup": [],
  "service_roles": [{"name": "replenishment_worker", "groups": ["agentic_smb_replenishment.group_replenishment_worker"], "scope": "smb_replenishment"}],
  "services": [{"workload": "monitors", "roles": ["replenishment_worker"], "needs": "bundle"}],
  "facts": ["replenishment_environments", "replenishment_monitors", "pos_warehouse_mismatches", "pos_product_faults"],
  "checks": [
    {"check": "replenishment_account_joined", "rule": "role_member", "role": "replenishment_worker"},
    {"check": "replenishment_environment_registered", "rule": "at_least", "fact": "replenishment_environments", "value": 1,
     "lacking": "no replenishment environment registered by the operator in"},
    {"check": "replenishment_monitor_enabled", "rule": "at_least", "fact": "replenishment_monitors", "value": 1,
     "lacking": "no replenishment monitor switched on in"}
  ],
  "cross_checks": [
    {"check": "pos_replenishment_same_store", "with": ["pos.toss_sales"], "rule": "both_or_neither", "facts": ["connections", "replenishment_environments"]},
    {"check": "pos_warehouse_matches_environment", "with": ["pos.toss_sales"], "rule": "at_most", "fact": "pos_warehouse_mismatches", "value": 0},
    {"check": "pos_mapped_products_storable", "with": ["pos.toss_sales"], "rule": "at_most", "fact": "pos_product_faults", "value": 0}
  ],
  "widgets": [], "decision_sources": [], "covers": []
}
```

- Rule kinds (closed set, control-plane domain): `at_least`, `at_most`, `role_member`, `manager_present`, `both_or_neither`. They replace `_STORE_CHECKS`, `_joined`, `ROLE_OF_CHECK` (`saas/domain/acceptance.py:28-29,219-264`). A bundle needs control-plane code only when it needs a new rule kind.
- Fact providers (Odoo side): `@fact_provider('inventory.replenishment')` functions `(env, store) -> {fact: int}` registered by the owning module. The replenishment provider wraps the existing `_registration_counts` (`agentic_smb_replenishment/models/replenishment.py:190-193`) and today's `pos_link` (`saas/infrastructure/odoo_scripts/acceptance_facts.py:53-66`), guarded by `'smb.pos.sales.mapping' in env`. The POS provider returns `connections`, `catalog_collections`, `order_collections`, `reconciled_days` (today `acceptance_facts.py:92-103`). Core returns `managers`, `members`, `live_connections` and the workflow facts. `acceptance_facts.py` becomes generic: it calls the registry for the requested bundles, each provider in its own savepoint, and reports a missing or failing provider as unread exactly as `reading()` does today (`acceptance_facts.py:11-17`).
- Setup steps: `@setup_step('warehouse')` with `run(env)` and `holds(env)`; core ships `company_currency_krw` and `warehouse` (moved from `run_setup.py:6-29` and `acceptance_facts.py:25-33`), because the bundles that name them have no module of ours (`bundles.json:15-20`). Order: the catalog order of bundles, then declaration order, which reproduces today's `SETUP_STEPS` order (`saas/domain/package.py:29`).
- Services: one generic use case replaces `ListScheduleAssignments` and `ListMonitorAssignments` (`saas/application/schedule_assignments.py:18-28`, `monitor_assignments.py:19-25`). `needs` is `bundle` (the package carries the bundle) or `workflows` (the package delivers a workflow; declared by `platform.core`), and `optional_roles` covers today's "collecting role only where the tenant has it" (`schedule_assignments.py:26`). Keep `ControlPlane.schedule_assignments` and `.monitor_assignments` as thin wrappers so `dev/smb_os/schedule_service.py:273-277` and `monitor_service.py:65-69` and the CLI commands (`cli.py:252-253`) do not change; add `service-assignments --workload <name>`.
- Preparations: `register_preparation('pos_sales_day', label=...)` called by the POS module before it registers its workflows (`agentic_smb_pos_sales/models/__init__.py:1-2`), replacing `PREPARATIONS` and the label map (`workflow_contract.py:25-27`, `models/pack_schedule.py:68`). The runtime side maps the name to a callable from a runtime registry (`smb_runtime/preparations.py`), replacing the fixed wiring at `schedule_service.py:225-229`.
- Service roles: from declarations, merged with core roles that stay in `saas/config/service_roles.json:3-6`; `roles_for_modules` keeps working (`saas/application/provision_tenant.py:139`). The runtime settings key falls back to `<role>_key` already (`dev/smb_os/tenant_runtime.py:32-34`).
- Bundle version: the integer `version` above; recorded per tenant at provision, apply and upgrade (4.5); a CI rule requires a bump when the module changes (4.3).

**Catalog**: keep `saas/config/bundles.json` as the list of what is for sale, with inline entries for the standard-only bundles (`bundles.json:10-25`) and a one-line reference for module bundles: `{"id": "inventory.replenishment", "declared_by": "agentic_smb_replenishment"}`. Adding a bundle is then a new module plus one data line, with no control-plane or core code. Explicit listing keeps a lab declaration from being sold by accident (auto-discovery would offer anything on the addons path).

**Placement in the control plane**

| Layer | Piece |
|---|---|
| domain | `BundleSpec` gains `version`, `service_roles`, `services`, `facts`, `checks: tuple[CheckSpec]`, `cross_checks: tuple[CrossCheckSpec]`; `RULES` (rule name to pure judge); `StoreFacts.counts: Mapping[str, int | None]` instead of named fields (`acceptance.py:56-73`); validation that every check names a declared fact; removal of `ACCEPTANCE_CHECKS`, `CROSS_CHECKS`, `SETUP_STEPS` constants (`package.py:29-37`) and of the import of `replenishment.WORKER_ROLE` (`acceptance.py:21`) |
| application | generic `ListServiceAssignments`; `RunAcceptance` passes declared facts instead of fixed ones (`saas/application/run_acceptance.py:52`); `ProvisionTenant` takes roles from the catalog |
| infrastructure | `AddonBundleDeclarationReader` over the cell's `addons_path` (same source as the manifest reader, `composition.py:238-242`), merged by `JsonBundleCatalogReader`; generic `odoo_scripts/acceptance_facts.py` and `run_setup.py`; `odoo_shell_admin._store_facts` maps `counts` (`odoo_shell_admin.py:55-68`); default upgrade modules computed from declarations instead of `composition.py:122` |

**Migration steps**
1. Add `bundle_contract.py`, the domain rule kinds and the declaration files beside the old constants. Add a parity test over the real catalog: items and verdicts from declarations equal those from the old code for the fixture facts used in `saas/tests/unit/domain/test_acceptance.py`. Keep check names and owners unchanged so stored acceptance records stay comparable (`AcceptanceRecord.from_dict`, `acceptance.py:121-125`).
2. Switch the reader, then delete the constants and the named `StoreFacts` fields.
3. Make the fact and setup scripts generic and register providers in the modules.
4. Generic service assignments, then preparations, then computed upgrade modules.

### 4.3 I13: deployment and operations automation

**Per-cell service definitions.** Extend `saas/config/cells.json` entries with `services`, for example `[{"name": "schedule", "run": "schedule_service", "interval_seconds": 60}, {"name": "monitor", "run": "monitor_service", "interval_seconds": 10}, {"name": "gateway", "run": "gateway"}, {"name": "backups", "run": "scheduled-backups --verify", "at": "03:00"}, {"name": "prune", "run": "prune-backups", "at": "04:00"}, {"name": "health", "run": "monitor", "every_minutes": 5}]`. `run` is a closed list known to the domain. The monitor service is generated only when the catalog has a bundle that declares the `monitors` workload (4.2).

| Layer | Piece |
|---|---|
| domain (`saas/domain/cell.py`) | `ServiceDefinition` value object and validation |
| application | `RenderServiceUnits(cell)` returning unit DTOs; later `RestartServices` through a `ServiceManagerPort` |
| infrastructure | renderers for systemd (`.service` + `.timer`) and Windows Task Scheduler XML; CLI `services-render --cell <c> --target systemd|windows --out <dir>` |

Render only at first: installing a unit needs administrator rights, and the production OS is not decided (the runbook names both Windows services and systemd, `delivery-runbook.md:395`). Rendering the backup timer closes the gap at `operations-runbook.md:202`.

**CI** (new `.github/workflows/smb.yml`; none exists, 3.3):
1. `lint`: ruff on `custom_addons/agentic_smb*`, `saas`, `dev/smb_os` (and `smb_runtime`) with the rule subset the team uses (F, E9 per commit `de8cd22e`).
2. `saas-unit`: `python -m unittest discover saas/tests/unit` (pure).
3. `saas-integration`: a PostgreSQL service on port 54329 with user `smb_os` and trust auth (what `saas/tests/integration/pg_scratch.py:10` expects); `SAAS_RUN_ODOO` stays off.
4. `runtime-unit`: dev/smb_os and `smb_runtime` tests with `requirements-agent.lock`.
5. `odoo-docker`: create `.local/smb-os/i5/docker-output` (as `Test-Docker.ps1:10` does), then `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env SMB_TEST_MODULES=agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales test`; replace the fixed sets at `run_tests.py:17-20` with "any subset of our module folders" so a new bundle needs no edit.
6. `versions`: the version rule below.
Real-model e2e scripts stay manual or `workflow_dispatch` only, because they need the model key and spend money (`delivery-runbook.md:412`).

**Upgrade-order decision.** Encode the three manual rules of 3.4.

| Layer | Piece |
|---|---|
| domain (`saas/domain/upgrade_plan.py`) | `ModuleChange` (module, version before/after, kinds: `python`, `view_added`, `view_changed`, `data_changed`, `model_added`, `field_added(model, stored)`, `field_removed(model)`, `field_type_changed(model)`, `security_changed`, `depends_changed`) and `plan_upgrade(changes, tenant_modules) -> TenantUpgradePlan` |
| application | `PlanUpgrade` (reads changes through a `CodeChangePort`); `UpgradeCell` takes per-tenant module lists from the plan instead of one list (`upgrade_cell.py:72-73`); a later `DeployCode` step so suspend-first can be one command |
| infrastructure | `GitModuleChangeReader` (diff between the deployed commit and the new one; `ast` scan for `fields.*(` in classes whose `_inherit` is `res.partner`/`res.users`; XML scan for `ir.ui.view` records; manifest diff); CLI `upgrade-plan --from <ref> --to <ref>` and `upgrade-cell --plan <file>` |

Rules of `plan_upgrade`:
- a stored field added on `res.partner` or `res.users`: suspend with the old code, switch code, update, resume (`delivery-runbook.md:114-121`);
- a view added and the tenant has `website` installed: `-u base`, otherwise `-u <changed modules>` (`operations-runbook.md:208`); the tenant's installed modules are already in the fingerprint (`saas/infrastructure/postgres_tenant_database.py:199-200`);
- any model, field, view or data change: templates must be updated before new tenants are made (`delivery-runbook.md:410`); `upgrade-cell` already updates templates first (`upgrade_cell.py:112-123`);
- a removed, renamed or retyped stored field: blocker unless `migrations/<new version>/pre-*.py` or `post-*.py` exists;
- an expected removal of tables (as in I5-d) must be declared in the plan, so the loss check (`fingerprint.py:74-88`) can accept exactly those tables and nothing else.
For this, `cells.json` `code_version` should become a commit reference; today it is only a label (`saas/domain/cell.py:38`).

**Module versions and data migration rules.** A pure script `tools/check_module_versions.py` used by CI: if a module's `models/`, `views/`, `data/`, `security/` or `bundles/` changed against the base branch and its manifest version did not increase, fail; if a stored field disappeared and no `migrations/<version>/` folder exists, fail. Version scheme: `20.0.<major>.<minor>.<patch>`, minor for any schema or view change, patch for code only. This would have caught `de8cd22e` (models changed, no bump; 1.1).

**`website` root cause.** Retry is listed in I13 (`diagnosis-20261120.md:181`); the design treats `-u base` as the rule until the cause is found.

### 4.4 E16: core registry of screen widgets

- Declarations in the bundle file (`widgets`, `decision_sources`, 4.2): a widget has `widget_id`, `title`, `kind` (`count`, `list`, `number`, `decision_cards`), `component` (a generic core Owl component or one the bundle registers), `data` (the name of a registered server function), `roles` (which role templates may pick it). A decision source names a model and a registered function returning cards with the existing action methods as buttons.
- Odoo side, core: a pure `widget_contract.py`; `@widget(...)` and `@decision_source(...)` registries filtered per database by installed modules, like tool packs (`tool_pack_contract.py:200-212`); one JSON route `/smb/v1/home` that returns the widgets of the user's role template, each computed with the user's rights (no `sudo`), and only names in the registry can run (the same rule as the pack handler tables, `pack_handlers.py:16-26,61-68`); one Owl client action `agentic_smb.home` that renders widgets through `registry.category("agentic_smb_widgets")`. The client-action pattern already exists in the replenishment studio (`agentic_smb_replenishment/views/studio_action.xml:2-4`, `static/src/studio/studio.js:813`, assets in the manifest).
- First sources: core owner approvals (`smb.pack.effect`, menu `views/smb_pack_effect_views.xml:194`) and replenishment approvals (`agentic_smb_replenishment/views/approval_views.xml:150`).
- Role templates (I16/E14) store the chosen widget ids in the customer DB, which makes them customer configuration data (4.5).
- Control plane: an optional acceptance check that every widget a role template names is resolvable (rule kind `at_most` on a fact `unresolved_widgets`). No other control-plane change.

### 4.5 E17: customer configuration data, versioned in the customer DB

- Core models: `smb.config.item` (company, store, `kind` in `data_format`, `workflow`, `business_rule`, `role_assignment`, `display_name`, `key`, `current_revision_id`, `state`) and `smb.config.revision` (immutable: item, number, payload JSON, payload hash, payload schema version, author, reason, time). Both use the `smb.control.record` mixin and the compare-and-set revision pattern that `smb.agent.definition` and `smb.agent.draft.revision` already use (`agent_builder.py:11-22,108-123`). Workflows already have revisions there, so kind `workflow` is read through an adapter instead of copied.
- Validators: the owning module registers `@config_validator(kind)` that checks a payload against the current schema, for example that the fields a data format names exist, standard or `x_`.
- Summary: a read-only Odoo script `saas/infrastructure/odoo_scripts/config_summary.py` (same read-only transaction as `acceptance_facts.py:1-4`) returning per kind the item count, revision count and one digest over the sorted `(key, current revision hash)`, plus counts of manual fields and models (`ir_model_fields`/`ir_model` with `state = 'manual'`, `odoo/addons/base/models/ir_model.py:248,629`) and of invalid items.
- Control plane:

| Layer | Piece |
|---|---|
| domain | `ConfigSummary`; `config_differences(before, after)`; `BundleVersions` |
| application | `RunAcceptance` stores the summary with the record; a new `DeliverySnapshot` (tenant, applied revision, bundle versions, config summary, time) written by provision, `package-apply` and `upgrade-cell`; `UpgradeCell` compares summaries before and after the update on the rehearsal copy and on the tenant, like the fingerprint (`upgrade_cell.py:142-147,167-171`), and treats invalid items as a failed update |
| infrastructure | the script above; a `delivery_snapshots` table; `package-show` prints the latest snapshot |

- Why a snapshot and not a new key in `PackageSpec`: the spec is "what was sold" and its digest is over its record (`saas/domain/package.py:146-181`); adding a moving summary to it would make two identical purchases differ. The design docs ask that the package spec "records" the summary (`overall-direction-20261120.md:244`); the snapshot printed with the spec meets that intent without changing digests. If the user wants it inside the spec file, `PackageSpec.from_record` must learn an optional key first (`package.py:163-165`).

### 4.6 Early test: do `x_` fields and models survive upgrade, template clone and backup/restore

Odoo keeps manual models and fields as rows and rebuilds them when the registry loads (`odoo/orm/model_classes.py:331,451,567,612`); our tools copy and dump whole databases. Nothing in the repository tests this path. Proposed test `saas/tests/integration/test_custom_fields_survive.py`, opt-in with `SAAS_RUN_ODOO=1` like `test_odoo_shell_admin.py:1-8`:
- Arrange: clone the Starter template (`smb_os_tpl_starter`, as `test_odoo_shell_admin.py:27`) into a scratch DB; through a small Odoo shell script create a manual char field on `res.partner`, a manual boolean field on `sale.order`, a manual model `x_smb_probe` with `x_name`, `x_amount`, `x_partner_id`, three records, and one manual inherited form view that shows the partner field.
- Act and assert, each on its own copy:
  1. `-u agentic_smb` through `OdooRunner.upgrade_modules` (`odoo_runner.py:43-44`): fields, model, view, rows and values unchanged; an Odoo shell still starts.
  2. `-u base`, the `website` workaround (`operations-runbook.md:208`): same.
  3. `PostgresTenantDatabase.clone`: same rows and file store.
  4. `pg_dump` backup and restore (`cli.py:209-222`): `restore_differences` is empty (`fingerprint.py:46-71`) and the rows are present.
  5. Loss detector: after an update, delete one `x_smb_probe` row and one manual field and assert `loss_differences` reports both. This is expected to fail today because `DATA_TABLE_PATTERNS` has no `x_%` and no manual-field count (`fingerprint.py:12-13`). The fix is to add `x_%` and a count of manual `ir_model_fields`/`ir_model` rows to the fingerprint, with a pure unit test in `saas/tests/unit/domain/test_fingerprint.py`.
  6. Repeat 1 on the Growth template, where `website` is installed, with the inherited manual view.
- Order: first, before I5 and E17, because both rely on the answer (`overall-direction-20261120.md:187` puts it in order 1).

### 4.7 I15: business diagnosis intake as the first delivery step

- Format `intake.json` (schema v1): customer, `industry_types[]`, `headcount`, `staff[{role, tasks[]}]`, `reentry_points[{from, to, times_per_week, minutes_each, sample_file}]`, `formula_sheets[{name, purpose}]`, `morning_numbers[{name, source}]`, `stop_points[{decision, who, threshold}]`, `services_in_use[]`, and the existing request list with the mapping columns of `delivery-runbook.md:35-48` (the rehearsal file `docs/implementation/b2b-custom-package/stage3/rehearsal/mapping.json` is the current shape, read by `stage3/e2e_delivery_rehearsal.py:53`).

| Layer | Piece |
|---|---|
| domain (`saas/domain/intake.py`) | `BusinessIntake`, `RequestMapping` (bundle ids, or a decision `excluded`/`custom_module`/`later` with a reason, as the runbook requires, `delivery-runbook.md:48`), `suggest_bundles(intake, catalog)` from the `covers` tags of bundle declarations (4.2), `baseline(intake)` = re-entry minutes per week (the effect measure of `diagnosis-20261120.md:251`) |
| application | `DraftPackageFromIntake` reusing `BundleCatalog.draft` (`package.py:257-274`); output: package draft, unmapped requests, first rule values from `stop_points` for the rule layer (I6), baseline |
| infrastructure | JSON reader; an `intakes` table in the control DB; CLI `intake-validate --file` and `package-draft --intake <file>` beside the existing `--bundles` (`cli.py:137-142`) |

Small and independent; it can start now.

### 4.8 X9: vendor delivery screen

- A thin web adapter over the existing use cases: `saas/infrastructure/delivery_console/` using the standard-library HTTP server pattern of the model gateway (`saas/infrastructure/model_gateway_server.py:1-46`), bound to loopback, with an operator token kept in the secret store. Pages: intake (4.7), package composition (catalog with requires and checks; draft and validate), provision, acceptance run and history (`cli.py:150-154`), connector and replenishment registration (existing use cases), upgrade plan (read only). Destructive commands (delete, restore, upgrade, `reveal-secret`) stay CLI only.
- Layers: controllers and presenters are infrastructure; they call use cases through the composition root only. `test_architecture.py` globs only top-level `infrastructure/*.py` (`saas/tests/unit/test_architecture.py:58,65-66`), so it must switch to `rglob` or a subpackage escapes the adapter rule.
- Alternative (not chosen): an Odoo module in a vendor database. It looks native but needs a second channel from Odoo to the control plane.

### 4.9 Order that keeps tests green

| Step | Work | Depends on | Guard added |
|---|---|---|---|
| 0 | x_ persistence test (4.6) and fingerprint fix; I15 intake (4.7) | none | integration test, fingerprint unit test |
| 1 | CI with lint, saas unit and integration, runtime unit, Odoo Docker (4.3) | none | all later steps run in CI |
| 2 | I5-a public API and import guard; I5-b product menu | 1 | AST guard test |
| 3 | I12 declarations with parity test, then switch (4.2) | 2 (bundles import `api/registries`) | parity test, then rewritten acceptance tests |
| 4 | I5-c/d lab split, template rebuild | 2, 3 (lab refusal rule lives in the catalog) | lab refusal test, template content test, Docker run with lab |
| 5 | I5-e runtime package | 4 | runtime tests from the new folder; wrappers keep runbook commands |
| 6 | I13 version check, upgrade plan, service render, backup timers | 3 (bundle versions), 1 | version script in CI, `plan_upgrade` unit tests |
| 7 | E16 widget registry | 3, I16 roles | widget contract tests, Odoo route tests |
| 8 | E17 config data, summary, pre-upgrade check | 0, 6 | config model tests, upgrade comparison tests |
| 9 | X9 console | 3, 7 (I15), 8 | architecture rule over subpackages, HTTP adapter tests |

## 5. Risks and things that cannot be verified by reading code

| # | Risk or open point | Why it matters | Evidence / what would settle it |
|---|---|---|---|
| R1 | Moving a model from `agentic_smb` to `agentic_smb_lab` in one `-u` run: whether Odoo keeps the table and rows when the new owner is installed in the same run, or drops them when it is not. | Decides whether I5-d can be an upgrade or must be a rebuild. Not checked here. | Rehearse on a copy of the dev DB with `-u agentic_smb -i agentic_smb_lab`; compare with `restore_differences`. Design assumes rebuild (no real customers, `diagnosis-20261120.md:187`). |
| R2 | The upgrade loss check treats vanished `smb_%` tables as data loss (`saas/domain/fingerprint.py:12,74-88`). | An I5 upgrade would roll back every tenant and template. | Use rebuild, or the declared expected removals of 4.3. |
| R3 | Changing the base class of bundle controllers (`ControlController` to `BundleController`). | Odoo builds routes from controller subclasses; how inherited I2 routes register after the change was not checked. | Bundle HTTP tests (`test_pos_sales_http.py`, `test_replenishment_http.py`, `test_portfolio_http.py`) and core `test_control_http.py`. |
| R4 | `source_versions` reads a fixed list of files (`dev/smb_os/replenishment_worker.py:108-116`). | Moving files raises at run start; the recorded `code_sha256` changes meaning. | Update the list in the same commit as the move; add a test that every listed path exists. |
| R5 | Process-wide registries (tool packs, providers, workflows; new: facts, setup steps, preparations, widgets). | One Odoo process serves several databases; a lab module installed in a dev DB registers its packs for the whole process. Packs are filtered per DB (`tool_pack_contract.py:200-212`); every new registry needs the same filter. | Unit tests per registry, like `dev/smb_os/test_tool_pack_contract.py`. |
| R6 | Moving `toss_place.json` from core to the POS module. | `smb.provider.connection.provider` and the intake take their selection values from the registry (`operations.py:75`, `operations.py:489`); a DB with connections but without the POS module could fail selection checks. | Not verified; test a DB that has connections and lacks the module, or keep the entry in core until the provider field is a plain char. |
| R7 | Removing `sales.settlement` from the Starter plan (`saas/config/plans.json:6`). | Plan closures, plan templates and `test_real_plans.py` change; it is a product decision. | User decision. |
| R8 | The `res.partner`/`res.users` stored-field rule and the `website` rule come from runbook observations (`delivery-runbook.md:114-121`, `operations-runbook.md:208`); the cause of the `website` failure is unknown. | `plan_upgrade` encodes them as rules; a wrong rule would order an upgrade wrongly. | Rehearsal per rule on template copies; I13 asks to retry the root cause. |
| R9 | Manual (`x_`) inherited views use xpath on module views. | A module update that changes a target view can make `-u` fail on a customer DB with such a view, which `upgrade-cell` then rolls back. | Case 6 of the 4.6 test. |
| R10 | `x_` fields on models whose module a package change removes. | Removing a module from a copy deletes that module's data (`saas/domain/package.py:309`); manual fields on its models go too. | Not tested; add to 4.6 once package changes can remove modules. |
| R11 | CI on a fork of Odoo: repository size, Docker build time and runner limits; real-model e2e cannot run in CI (needs the model key, `delivery-runbook.md:412`). | CI may be slow or exceed free limits. | Not knowable from code; measure the first runs. |
| R12 | Production OS and service manager are undecided (`delivery-runbook.md:395` names both). | Decides which renderer to build first. | User decision. |
| R13 | E16 in Owl and Odoo access rules, E17 fit with package change and upgrade were not checked by the design docs either (`overall-direction-20261120.md:268-269`). | Both designs above are untested proposals. | Prototype one widget and one config kind first. |
| R14 | Acceptance history uses check names as keys (`AcceptanceItem.key`, `saas/domain/acceptance.py:43-45`). | Renaming a check during I12 breaks comparison with stored records. | Keep names; parity test of 4.2 step 1. |
| R15 | `de8cd22e` was followed by no rerun of the 34 + 38 + 32 e2e checks (commit message, "확인하지 못한 것"). | The baseline for I5/I12 is not fully green on e2e. | Rerun stage 8, stage 2 and stage 4 e2e before step 2 of 4.9. |
| R16 | The runtime imports the control plane composition root in-process (`dev/smb_os/tenant_runtime.py:177,188`). | A runtime host needs the control DB and the whole control plane; splitting the runtime package does not remove that. | Later HTTP client; out of scope of I5-e. |
| R17 | Line counts of the runtime split (product about 3,400 lines vs experiments about 7,500) are the diagnosis estimate (`diagnosis-20261120.md:149`), not re-measured. | Effort estimate only. | `wc -l` after classifying the files in 4.1. |

## 6. Existing tests and e2e scripts that guard these areas, and what to rerun

Counts are occurrences of `def test_` (approximate; subtests and inherited cases are not counted). The latest recorded totals are Odoo 1,042 on Windows and Docker, dev/smb_os 846 (commit `de8cd22e` message) and saas 1,400 (project memory).

### 6.1 Odoo module tests (`custom_addons/*/tests/`)
- Core, about 467 in 28 files. Experiment-side files: `test_control_models.py` 21, `test_control_http.py` 11, `test_control_concurrency.py` 1, `test_pos_models.py` 23, `test_pos_http.py` 9, `test_pos_concurrency.py` 1, `test_improvement.py` 12, `test_release_target.py` 14, `test_release_target_http.py` 5, `test_agent_models.py` 12, `test_operations.py` 17, `test_operations_http.py` 5, `test_foundation_models.py` 22, `test_foundation_http.py` 8. Product-side: `test_pack_runtime.py` 66, `test_pack_effects.py` 59, `test_pack_effect_ui.py` 38, `test_pack_schedule.py` 24, `test_workflow_install.py` 21, `test_knowledge_builder.py` 21, `test_authoring.py` 15, `test_tool_packs.py` 14, `test_pack_run_ui.py` 14, `test_provider_registry.py` 11, `test_pack_publish.py` 10, `test_pack_effect_expiry.py` 8.
- POS sales, about 115 in 10 files (`test_projection.py` 19, `test_reconcile.py` 17, `test_pos_sales_pack.py` 17, `test_catalog_mapping.py` 14, `test_collection_schedule.py` 13, `test_order_ingest.py` 12, `test_fulfilment.py` 7, `test_pos_daily_close_workflow.py` 6, `test_second_provider.py` 6, `test_pos_sales_http.py` 4).
- Replenishment, about 460 in 16 files (`test_replenishment.py` 100, `test_monitor.py` 54, `test_portfolio_run.py` 47, `test_replenishment_approval.py` 41, `test_portfolio_replan.py` 33, `test_studio_authoring.py` 32, `test_studio_control.py` 29, `test_studio.py` 25, `test_portfolio_budget.py` 25, `test_supply_options.py` 24, `test_tool_packs.py` 13, `test_studio_expression.py` 11, `test_portfolio_control.py` 10, `test_replenishment_http.py` 8, `test_portfolio_http.py` 6, `test_monitor_concurrency.py` 2).
- Runners: Windows regression on port 8070 (project memory) and Docker (`dev/smb_os/docker/run_tests.py:16-55`, wrapper `dev/smb_os/Test-Docker.ps1`).

### 6.2 Control plane (`saas/tests/`)
- Unit, about 1,163; the files that guard this question: `unit/test_architecture.py` 4 (layer rule, `:9-75`), `unit/domain/test_acceptance.py` 59, `unit/domain/test_package.py` 53, `unit/test_bundle_catalog_json.py` 28, `unit/application/test_run_acceptance.py` 29, `unit/test_acceptance_facts_script.py` 11, `unit/test_odoo_shell_admin_unit.py` 41, `unit/application/test_upgrade_cell.py` 42, `unit/application/test_backup_restore.py` 30, `unit/domain/test_fingerprint.py` 14, `unit/application/test_schedule_assignments.py` 10, `unit/application/test_monitor_assignments.py` 9, `unit/application/test_register_replenishment.py` 15, `unit/application/test_provision_package.py` 25, `unit/test_composition.py` 33, `unit/test_cli.py` 95.
- Integration, about 102: `integration/test_real_packages.py` 5, `integration/test_real_plans.py` 15 (pack catalog parity `:102-124`), `integration/test_backup_adapters.py` 32, `integration/test_odoo_shell_admin.py` 5 (needs `SAAS_RUN_ODOO=1`, `:1-8`).

### 6.3 Runtime (`dev/smb_os/test_*.py`, about 833)
Relevant: `test_tool_pack_contract.py` 53, `test_workflow_contract.py` 18, `test_schedule_service.py` 42, `test_monitor_service.py` 22, `test_tenant_runtime.py` 34, `test_assigned_workers.py` 19 (imports `i3_worker`, `i4a_worker`, `i7_worker`, `monitor_worker`, `replenishment_worker`, `tenant_runtime` by flat name, `:14-19`), `test_provider_registry_rules.py` 20, `test_pack_worker.py` 21, `test_replenishment_worker.py` 14, `test_sync_pos_sales.py` 19.

### 6.4 End-to-end scripts (manual; several use the real model)
- `docs/implementation/b2b-custom-package/`: `stage1/e2e_package.py`, `stage2/e2e_delivered_workflow.py`, `stage3/e2e_delivery_rehearsal.py`, `stage4/e2e_connector.py`, `stage5/e2e_customization.py`, `stage5/e2e_isolation.py`, `stage6/e2e_live_connection.py`, `stage6/e2e_rekey.py`, `stage8/e2e_monitor_service.py`, `stage8/e2e_replenishment.py` (34 checks, about 4 minutes, real model, `delivery-runbook.md:399-414`).
- `docs/implementation/saas-agent-platform/`: `phase2/e2e_lifecycle.py`, `phase3/e2e_two_tenants.py`, `phase4/e2e_tool_packs.py`, `phase5/e2e_live_effects.py`, `phase6/e2e_operations.py`.
- `docs/implementation/agentic-smb-os/`: `owner-approval/check.py`, `pos-sales/check.py`, `pos-sales/e2e_pos_sales.py`.
- Several of these need templates at the current module version (`delivery-runbook.md:410`).

### 6.5 What to rerun after each change

| Change (4.9 step) | Rerun |
|---|---|
| 0: x_ test, fingerprint patterns | saas unit (`test_fingerprint.py`, `test_upgrade_cell.py`, `test_backup_restore.py`), saas integration (`test_backup_adapters.py`), the new test with `SAAS_RUN_ODOO=1` |
| 0: intake | saas unit (`test_draft_package.py`, `test_cli.py`) |
| 1: CI | the CI run itself must report the same counts as the local runs of 6.1-6.3 |
| 2: public API, menu re-parent | Odoo 3 modules on Windows and Docker; dev/smb_os unit; `pos-sales/check.py` and `owner-approval/check.py` for menus and screens |
| 3: I12 | saas unit (all acceptance, package, catalog, provision, assignment, CLI, composition tests), saas integration (`test_real_packages.py`, `test_real_plans.py`), `test_acceptance_facts_script.py`, dev/smb_os `test_schedule_service.py`, `test_monitor_service.py`, `test_workflow_contract.py`; e2e `stage3/e2e_delivery_rehearsal.py`, `stage8/e2e_replenishment.py` (acceptance part), `stage2/e2e_delivered_workflow.py` (preparations) |
| 4: lab split | Odoo 3 modules plus `agentic_smb_lab` on Windows and Docker; template rebuild; saas integration plan tests; every e2e of 6.4 that builds a tenant (stage 1, 2, 3, 4, 8; phase 4, 5) |
| 5: runtime package | dev/smb_os and `smb_runtime` unit; `stage8/e2e_monitor_service.py`, `stage8/e2e_replenishment.py`, `stage2/e2e_delivered_workflow.py`, `stage4/e2e_connector.py`; a manual start with the runbook commands (`delivery-runbook.md:237,375`) |
| 6: I13 | saas unit (`test_upgrade_cell.py`, new `plan_upgrade` tests, `test_cli.py`, `test_cell_catalog_json.py`); `upgrade-cell --rehearse` on template copies for each rule; `phase6/e2e_operations.py` |
| 7: E16 | Odoo core and bundle tests; new route and widget tests; a browser check of the home action (project memory notes the in-app browser pane must be visible) |
| 8: E17 | Odoo core tests; saas unit (`test_run_acceptance.py`, `test_upgrade_cell.py`); rehearsal on a tenant copy with config items |
| 9: X9 | saas unit (`test_architecture.py` extended to subpackages, new adapter tests); a manual run of one delivery through the console against a scratch tenant |

Status: complete.
