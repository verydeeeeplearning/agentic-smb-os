# Q8: Roles, groups, record rules, menus and wording (I16, E14, I2, I24, X1, X7, I19/I20 portal basics)

Status: complete (2026-11-20). Source: code reading only (no Odoo run, no tests run). Paths are relative to `C:\Users\aquap\Desktop\odoo` unless absolute. "CA" = `custom_addons/`. "memory X" = `C:\Users\aquap\.claude\projects\C--Users-aquap-Desktop-odoo\memory\X`.

Summary: there are 2 human levels (Store user, Store manager) plus 'Virtual replenishment manager', all with English names in one privilege 'Agentic SMB OS' mixed with 5 service-account groups. There is no `ir.rule`; Odoo 20 `ir.access` restrictions enforce company and store membership on every store-scoped model, writes go through role-checked `sudo()` methods, and store members must be internal users. The control plane creates only service accounts and the admin password; no bundle declares people or roles, and no step loads the Korean language pack. The recommended design adds 3 core models (`smb.job.function`, `smb.role.template`, `smb.role.assignment`) that only add and remove existing Odoo groups and store memberships, keeps all group xml ids, avoids new `res.users` columns, adds `korean_language`, `owner_role` and `role_sync` setup steps, regroups the 44 menus into 7 work sections without changing actions, and gives the tax accountant a period-limited portal share instead of ORM access to the books.

## 1. Inventory: groups, record rules, ir.access, store membership, sudo, menus, app name

### 1.1 Access model of this Odoo 20 fork (important for every later section)

- Odoo 20 replaces `ir.model.access` + `ir.rule` with one model `ir.access` (`odoo/addons/base/models/ir_access.py:64-81`). A row with a group is a **permission** (optional domain); a row without a group is a **restriction** that applies to every non-superuser (`ir_access.py:83-87,128-137`). Permissions are OR-ed, restrictions are AND-ed (`ir_access.py:496-535`). Our addons write these rows in `security/ir.access.csv` with columns `id,name,model_id,group_id/id,operation,domain` (e.g. `CA/agentic_smb/security/ir.access.csv:1`).
- There is **no `ir.rule` and no `domain_force`** anywhere in CA (grep returned nothing). All "record rules" are group-less `ir.access` restrictions.

### 1.2 Groups (all in privilege `agentic_smb.privilege_smb`, name 'Agentic SMB OS', no category)

| xml id | name (English source) | implied | default members | path:line |
|---|---|---|---|---|
| `agentic_smb.privilege_smb` | 'Agentic SMB OS' (res.groups.privilege, no `category_id`) | - | - | `CA/agentic_smb/security/agentic_smb_security.xml:2-4` |
| `agentic_smb.group_smb_user` | Store user | `base.group_user` | - | `agentic_smb_security.xml:5-9` |
| `agentic_smb.group_smb_manager` | Store manager | `group_smb_user` | `base.user_root`, `base.user_admin` | `agentic_smb_security.xml:10-15` |
| `agentic_smb.group_smb_worker` | Synthetic control worker | `group_smb_user` | - (service role `control_worker`) | `agentic_smb_security.xml:16-20`, `saas/config/service_roles.json:3` |
| `agentic_smb.group_smb_executor` | Synthetic effect executor | `group_smb_user` | - (service role `effect_executor`) | `agentic_smb_security.xml:21-25`, `service_roles.json:4` |
| `agentic_smb.group_smb_release_executor` | Local synthetic release executor | `group_smb_user` | - (service role) | `agentic_smb_security.xml:26-30`, `service_roles.json:6` |
| `agentic_smb.group_smb_lab` | Trial and development menus | none; **no privilege**, no access rows | nobody | `agentic_smb_security.xml:31-35`; asserted by `CA/agentic_smb/tests/test_pack_run_ui.py:155-162` |
| `agentic_smb.group_smb_operations_worker` | Read-only operations worker | `group_smb_user` | - (service role) | `agentic_smb_security.xml:36-40`, `service_roles.json:5` |
| `agentic_smb_replenishment.group_replenishment_manager` | Virtual replenishment manager | `group_smb_manager`, `stock.group_stock_manager`, `purchase.group_purchase_manager` | root, admin | `CA/agentic_smb_replenishment/security/groups.xml:2-7` |
| `agentic_smb_replenishment.group_replenishment_worker` | Virtual replenishment worker | `group_smb_user` | - (service role) | `groups.xml:8-12`, `service_roles.json:7-8` |

Consequences read from code:
- Only 2 human levels exist in core (Store user, Store manager) plus 1 human level in replenishment (Virtual replenishment manager); the other 5 groups are service-account groups.
- Because the privilege has no category, the Odoo 20 user form puts it under the generated "Other" category (`addons/web/static/src/webclient/res_user_group_ids_field/res_user_group_ids_field.js:34-44`) and renders **one selection field per privilege** (`res_user_group_ids_field.js:79-86`). So the user form can give a person exactly one of the 8 grouped options (human and service mixed in one list). `group_smb_lab` has no privilege and appears as a boolean under "Extra Rights" (`res_user_group_ids_field.js:46-60`). Not verified on screen.
- `res.groups.name` is `translate=True` (`odoo/addons/base/models/res_groups.py:22`), and so is `res.groups.privilege.name` (`odoo/addons/base/models/res_groups_privilege.py:9`).

### 1.3 `ir.access` patterns (257 lines in 3 files)

Line counts: `CA/agentic_smb/security/ir.access.csv` 188, `CA/agentic_smb_pos_sales/security/ir.access.csv` 22, `CA/agentic_smb_replenishment/security/ir.access.csv` 47 (wc).

Patterns in core (counted with awk on column 4/5/6):

| pattern | count | example |
|---|---|---|
| `group_smb_user`, `r`, no domain (read permission) | 56 | `ir.access.csv:2,6,9,...` |
| `group_smb_manager`, `crud` (transient wizards/intakes) | 15 | `ir.access.csv:47,82-85,122-126,136,143-144,151,170` |
| `group_smb_manager`, `cru` | 2 | `smb.store` `ir.access.csv:3`, `smb.connector.connection` `:12` |
| restriction `[('company_id','in',company_ids)]` | 56 | `ir.access.csv:4,7,10,...` |
| restriction `[('store_id.member_ids','in',[user.id])]` | 55 | `ir.access.csv:8,11,14,...` |
| restriction `[('member_ids','in',[user.id])]` on `smb.store` | 1 | `ir.access.csv:5` |
| restriction `[('actor_id','=',user.id)]` | 2 | `ir.access.csv:43` (idempotency), `:81` (control request) |

The same triple (read permission for `group_smb_user` + company restriction + store-membership restriction) repeats for every store-scoped model in POS sales (`CA/agentic_smb_pos_sales/security/ir.access.csv:2-19`) and replenishment (`CA/agentic_smb_replenishment/security/ir.access.csv:2-46`); intakes/decision wizards are `crud` for `group_smb_manager` (POS, `:20-22`) or `group_replenishment_manager` (replenishment, `:17-18,25-26,36-37,47`).

Meaning: human users only **read** store-scoped records through the ORM; every write goes through server methods that check role and store and then write with `sudo()` (see 1.5). The store-membership restriction has no group, so it also applies to portal users (see 4.8).

### 1.4 Store membership model `smb.store`

`CA/agentic_smb/models/smb_store.py` (94 lines):
- Fields: `name`, `public_id` (uuid, server-assigned), `company_id`, `timezone` (default 'Asia/Seoul'), `member_ids` M2M `res.users` via `smb_store_user_rel`, label 'Assigned users', field-level `groups='agentic_smb.group_smb_manager'`, `active`, `revision` (`smb_store.py:15-27`).
- `_check_members`: every member must be an **internal** user (`not user.share`) of the store company (`smb_store.py:32-36`). Portal users cannot be store members.
- `create`: manager only, server sets `public_id`/`revision`, and **the creator is linked as member** (`smb_store.py:43-53`).
- `write`: manager only + `check_access('write')`; `public_id`, `revision`, `company_id` immutable; revision +1 per write (`smb_store.py:55-62`). `unlink` refused (`:64-65`). `_require_manager` (`:81-83`).
- Membership checks in Python (pattern `self.env.user not in store.sudo().member_ids or store.company_id not in self.env.companies`): `CA/agentic_smb/models/agent_builder.py:29`, `knowledge.py:49`, `operations.py:98`, `pack_schedule.py:122`, `control_record.py:161` (`_scope`, used by all control records), `CA/agentic_smb_pos_sales/models/pos_sales.py:157`, `CA/agentic_smb_replenishment/models/replenishment.py:210`. "Owner still allowed" re-checks (member + company + group, evaluated as the owner): `control_delegation.py:57-59`, `operations.py:123-124`, `release_target.py:120-121`, `replenishment.py:346-348`, `monitor.py:174-175`, worker checks `monitor.py:210,234`, `studio.py:105-106`. In total 14 `sudo().member_ids` reads (grep).

### 1.5 Role checks and sudo usage

- Role helper `role(env, name)` raises `ControlError('role_forbidden', 403)` unless `env.user.has_group('agentic_smb.group_smb_'+name)` (`CA/agentic_smb/models/control_record.py:69-72`). Used e.g. by approval decisions `CA/agentic_smb_replenishment/models/approval.py:116` and goal creation `replenishment.py:311`.
- Direct `has_group` (non-test): `group_smb_manager` 9, `group_smb_user` 3, `group_smb_worker` 2, `group_smb_operations_worker` 1, `group_replenishment_manager` 2 (grep), plus module constants `MANAGER`/`WORKER` (`monitor.py:12-13`, `studio.py:14-15`, `supply.py:10`). Replenishment owner rule: goal owner must be the environment owner **and** have `group_replenishment_manager` (`replenishment.py:317`); approval decider must be manager **and** the goal owner (`approval.py:114-120`).
- Control records: ORM `create/write/unlink` refused (`control_record.py:137-145`); `_make`/`_set` write as `sudo()` after the caller checked scope (`control_record.py:147-154`); `_scope` = `check_access('read')` + store read + membership + company (`control_record.py:156-164`).
- `.sudo()` occurrences (non-test): 129 (grep). Largest: `replenishment.py` 30, `pos_sales.py` 29, `monitor.py` 8, `approval.py` 6, `control_record.py` 6. `with_user(` 26 occurrences. Pattern: check role and store as the real user, then `sudo()` for the write or for reading Odoo stock/purchase data.
- Controllers check the group at the HTTP edge too, e.g. `CA/agentic_smb/controllers/foundation.py:27`.

### 1.6 Menu tree

44 `<menuitem>` in CA (grep). Note: in a menuitem `groups="a,-b"` the `-b` means **unlink group b from the menu** (`odoo/tools/convert.py:336-345`), not "hide from b". So `groups="agentic_smb.group_smb_lab,-agentic_smb.group_smb_manager"` gives `group_ids = {lab}`. Menus without groups are shown when the user can read the action's model (`odoo/addons/base/models/ir_ui_menu.py:69-120`); parents without visible children are hidden.

Tree (L = `group_smb_lab` only; M = `group_smb_manager`; RM = `group_replenishment_manager`; none = read access of the action model):

- `agentic_smb_menu_root` 'Agentic SMB OS', groups `group_smb_user` (`CA/agentic_smb/views/agentic_smb_menus.xml:5-6`)
  - 10 '우리 매장' → `smb_store_action` (`agentic_smb_menus.xml:7-8`)
  - 15 '승인 요청' → `smb_pack_effect_action` (`smb_pack_effect_views.xml:194`)
  - 17 'Agent 실행 기록' → `smb_pack_run_action` (`smb_pack_run_views.xml:95`)
  - 18 'Agent 실행 예약' → `smb_pack_schedule_action` (`smb_pack_schedule_views.xml:88`)
  - L: 20 '기반 진단 기록', 30 '합성 POS 연결', 40 '받은 합성 거래', 50 '수신 사건', 60 '합성 거래 대조', 70 '시험 Goal 만들기', 80 '합성 Goal', 90 '시험 배치' (`agentic_smb_menus.xml:9-22`), 110 '모델 시험 Goal 만들기' (`smb_agent_runtime_views.xml:46`)
  - 80 M '공급자 자료·복구' (section) (`smb_operations_views.xml:54`)
    - 10 '공개 규격 연결 등록', 20 '자료·복구 상태', 30 '담당자 경보 수신함' (`smb_operations_views.xml:55-57`)
    - 40 'POS 주문', 45 '판매 주문 반영 기록', 47 '일 매출 대조', 50 'POS 상품과 대응', 60 '상품 대응 이력', 70 '주문·상품 수집 기록' (`CA/agentic_smb_pos_sales/views/pos_sales_views.xml:177-182`)
  - 85 RM '가상 재고 보충' (section) (`CA/agentic_smb_replenishment/views/replenishment_views.xml:10`)
    - 5 RM '여러 상품 감시 맡기기', 6 RM '상시 재고 감시' (`monitor_views.xml:231-234`)
    - 10 '재고 목표 맡기기', 20 '진행·입고·결과' (`replenishment_views.xml:11-12`)
    - 15 '발주 승인' (`approval_views.xml:150`)
    - 30 '대안 공급자 후보 등록', 31 '대안 공급자 후보', 32 '가상 공급 통지 기록', 33 '가상 공급 통지' (`supply_views.xml:101-108`)
  - 120 '지식' (section) (`smb_knowledge_views.xml:72`): 10 '지식 자료', 20 M '자료 등록' (`:73-74`)
  - 130 'Agent 제작' (section) (`smb_agent_builder_views.xml:62`): 5 RM 'Workflow Studio' (`CA/agentic_smb_replenishment/views/studio_action.xml:6-7`), 10 'Agent 정의', 20 M '새 Agent 정의' (`smb_agent_builder_views.xml:63-64`), 30 M '자연어 변경 요청' (`smb_authoring_views.xml:55`), L 40 '실패 재현·개선' (`smb_improvement_views.xml:28`), L 50 '환경 적용·복귀' (`smb_release_target_views.xml:37`)

Count for a person with Store manager + Virtual replenishment manager and no lab group (the e2e owner, `docs/implementation/b2b-custom-package/stage8/shell_replenishment.py:79-83`): 44 − 11 lab = 33 visible items = 5 sections (root, 공급자 자료·복구, 가상 재고 보충, 지식, Agent 제작) + **28 action menus** (4 + 9 + 9 + 2 + 4). This matches the 28 in `docs/design/b2b-custom-package/ux-direction-20261120.md:110,246`. A Store user without manager sees 6 action menus (우리 매장, 승인 요청, Agent 실행 기록, Agent 실행 예약, 지식 자료, Agent 정의). Not verified in a running database. The manager additionally sees the standard Odoo apps implied by `stock.group_stock_manager`/`purchase.group_purchase_manager` (`groups.xml:5`).

Lab hiding is tested: `CA/agentic_smb/tests/test_pack_run_ui.py:18-24` (lists of 11 lab and 8 business menus), `:144-153`.

`saas` can also hide menus per module: `saas/infrastructure/odoo_scripts/set_modules_locked.py:1-23` deactivates all `ir.ui.menu` records of a module and remembers them in `saas.locked_menus` (used for plan locks, module level only).

### 1.7 App name and icon

- Root menu name 'Agentic SMB OS' (`agentic_smb_menus.xml:5`), manifest `name` and `author` 'Agentic SMB OS' (`CA/agentic_smb/__manifest__.py:2,6`), POS manifest author (`CA/agentic_smb_pos_sales/__manifest__.py:6`), privilege name (`agentic_smb_security.xml:3`). Manifest category 'Services' (`__manifest__.py:7`).
- No `web_icon` on the root menu and no `static/description/` folder in CA (find/grep returned nothing), so the web client shows `/web/static/img/default_icon_app.png` (`addons/web/static/src/webclient/menus/menu_helpers.js:45-53`).

## 2. Wording: developer terms, English group names, '매장'/'Store', app name, translations

Counts are `grep` line counts over CA excluding `tests/` (a line can hold several hits).

### 2.1 English names a customer can see

| what | where | notes |
|---|---|---|
| App name 'Agentic SMB OS' | root menu `agentic_smb_menus.xml:5`; privilege `agentic_smb_security.xml:3`; manifest `CA/agentic_smb/__manifest__.py:2,6` (Apps list) | shown on the home screen, the navbar and the user form section |
| Group names | 'Store user' `agentic_smb_security.xml:6`, 'Store manager' `:11`, 'Synthetic control worker' `:17`, 'Synthetic effect executor' `:22`, 'Local synthetic release executor' `:27`, 'Trial and development menus' `:34`, 'Read-only operations worker' `:37`, 'Virtual replenishment manager' `groups.xml:3`, 'Virtual replenishment worker' `groups.xml:9` | 9 English names; human and service groups appear in the same selection (1.2) |
| Model descriptions | 105 `_description = '...'`, all English (grep `_description = '[A-Z]`), e.g. `smb_store.py:11` 'SMB Store' | appear in access-error texts (`ir_access.py:48-53`) and some breadcrumbs |
| Default field label 'Store' | `store_id` without `string` on the abstract bases `control_record.py:132`, `pos_record.py:24`, and on `pos_connector_connection.py:43`, `release_target.py:394`, `smb_foundation_check.py:23` (Odoo derives 'Store') | views mostly override with `string="매장"` (2.2); filters, group-by and export lists use the field label |
| Field label 'Assigned users' | `smb_store.py:24` | the store form overrides it with '접근할 사용자' (`smb_store_views.xml:44`); the English label remains in filters/exports |
| `env._()` messages | 49 calls, 48 start in English, 1 in Korean (grep with `-P`); English ones in `pos_connector_connection.py` 26, `smb_foundation_check.py` 8, `smb_store.py` 7, `control_record.py` 3, `pos_record.py` 3, `smb_synthetic_pos_scenario.py` 1 | e.g. 'Only store managers can manage stores.' `smb_store.py:83`, 'Assigned users must be internal users of the store company.' `smb_store.py:36` |
| Selection 'Store access' | `smb_foundation_check.py:30` | lab screen |

### 2.2 '매장' / 'Store' wording (I24)

- '매장' in XML: 57 lines (views and `static/src/studio/studio.xml`). Of these, `<field name="store_id" string="매장"/>` appears 24 times and `<filter ... string="매장" context="{'group_by': 'store_id'}">` 3 times (grep): e.g. `smb_pack_effect_views.xml:10,44,98,106`, `smb_pack_run_views.xml:11,41,73,80`, `smb_pack_schedule_views.xml:9,38,73`, `approval_views.xml:10,44,71,79`, `monitor_views.xml:45,75`, `smb_pos_views.xml:9,35,67,86,128,148`, `smb_control_views.xml:33,44`. Menu and action '우리 매장' `agentic_smb_menus.xml:7`, `smb_store_views.xml:7,20,51`; field labels '매장 이름' `smb_store_views.xml:8,32`, '매장 시간대' `:10,34`, '매장 참조' `:39`; help text `smb_store_views.xml:27,55-56`, `smb_pack_schedule_views.xml:30,85`; Studio select label `CA/agentic_smb_replenishment/static/src/studio/studio.xml:29`.
- '매장' in Python: 31 lines. Field labels `control_scenario.py:14`, `knowledge_authoring.py:13,67`, `operations.py:60-61,487,491-492`; user messages `pack_effect_messages.py:16,17,19,20`, `CA/agentic_smb_pos_sales/models/pos_sales.py:31,34,35,37,38,90,411`, `CA/agentic_smb_replenishment/approval_messages.py:23,24`; labels `pack_run_view.py:54`, `provider_registry.py:32`; defaults/instructions with '가상 매장' `monitor.py:646`, `studio.py:313`, `studio_compiler.py:41`, `inventory_control_contract.py:91-93` (the last 4 are Agent instruction text, not screen text).
- 'POS 매장 고객' is the partner name the projection creates (`pos_sales.py:90,411`): this is customer data written into `res.partner`, so a rename does not change existing records.
- Three meanings are mixed under '매장': our business site (`smb.store`), the provider's shop (`merchant_ref` '공급자 매장 참조' `operations.py:60`), and the virtual test shop ('가상 매장'). Only the first should follow the customer display name; the provider shop keeps a provider term.

### 2.3 Developer terms on screens that a store manager reaches (X7)

| term | path:line | menu that reaches it (1.6) |
|---|---|---|
| 'micro USD' | `CA/agentic_smb_replenishment/views/monitor_views.xml:19,136`; field strings `monitor.py:48,652`; `replenishment_views.xml:6` ('계산 비용(micro USD)') | 가상 재고 보충 > 상시 재고 감시 / 진행·입고·결과 (RM) |
| 'JSON' | `smb_agent_builder_views.xml:6` (help), `:28` (button '정의 편집·JSON 내보내기'); `smb_authoring_views.xml:51` ('정의·제안 JSON'); `knowledge_authoring.py:124` (warning title 'JSON 확인') | Agent 제작 > Agent 정의 / 자연어 변경 요청 |
| 'node_key' | `smb_agent_builder_views.xml:11` (column), `smb_authoring_views.xml:7` (`node_keys`) | Agent 제작 |
| '합성 자산' | `smb_agent_builder_views.xml:47` (button '검증한 합성 자산 게시') | Agent 정의 (the publish button the runbook tells the manager to press, `docs/implementation/b2b-custom-package/delivery-runbook.md:136`) |
| 'Goal' | `smb_agent_builder_views.xml:46,57` ('후보 시험 Goal 만들기', '10,000원 합성 시험 Goal') | Agent 정의 (manager) |
| 'worker' | `smb_authoring_views.xml:35` ('worker 종료 당시 결과'), `authoring.py:42` ('worker 종료 확인'); worker account names 'Service account <role>' (`saas/infrastructure/odoo_scripts/_prelude.py:24`) shown in the 'Assigned users' picker and in `monitor_views.xml:13,77` ('연결된 실행 계정' picks a user) | 자연어 변경 요청, 상시 재고 감시, 우리 매장 |
| 'token', 'SDK' | `replenishment_views.xml:6` ('입력 token', '출력 token', '코드·SDK 버전'); `smb_agent_runtime_views.xml:9,35` (lab) | 진행·입고·결과 (RM) |
| '해시' | `smb_pack_effect_views.xml:72,80` ('영수증 해시', '내용 해시') | 승인 요청 |
| '... 참조' (ids) | `smb_store_views.xml:39`, `smb_operations_views.xml:20,29,40,46`, `pos_sales_views.xml:60,162`, `monitor_views.xml:148,173-174`, `supply_views.xml:73`, `replenishment_views.xml:5-6` | several; '매장 참조' is needed today because the operator copies it (`delivery-runbook.md:205`) |
| '가상' (virtual) | 21 XML lines; menus '가상 재고 보충' `replenishment_views.xml:10`, '가상 공급 통지 기록/가상 공급 통지' `supply_views.xml:105-108`; action name '가상 매장 재고 보충' `replenishment_views.xml:9`; button '가상 도착 증거 등록' `replenishment_views.xml:5` (hidden when `environment_mode == 'customer_erp'`) | shown in customer companies because the menus depend only on RM (`replenishment_views.xml:10`), not on the environment mode (`replenishment.py:18,128`) |
| '합성' (synthetic) | 40 XML lines, almost all on lab screens (`smb_pos_views.xml`, `smb_control_views.xml`); exception `smb_agent_builder_views.xml:47,57` | |

Good precedent: refusal codes are shown as a Korean sentence with the code in parentheses (`CA/agentic_smb/pack_effect_messages.py:1-8`), and the replenishment forms already switch help text by mode (`replenishment_views.xml:2,5`, `invisible="environment_mode == 'customer_erp'"`).

### 2.4 Translations and language pack today

- **Source-string approach.** Screen text is written in Korean directly as the source string: menu names (`agentic_smb_menus.xml:7-22`), view `string=`/help, Python field labels and selection values (e.g. `pos_sales.py:26-29`), and refusal dictionaries that are plain Python dicts, not `_()` (`pack_effect_messages.py:10-20`, `pos_sales.py:30-56`, `approval_messages.py:23-24`). Older code uses English source strings in `env._()` (2.1) and English group/privilege names. No addon in CA has an `i18n/` folder (`ls */i18n` fails), so nothing translates the English strings and the Korean strings show the same in every language. Same finding in `docs/design/b2b-custom-package/diagnosis-20261120-evidence/p1-customizability.md:45`.
- **Language pack.** Odoo ships Korean: `base.lang_ko_KR` row (`odoo/addons/base/data/res.lang.csv:47`, inactive until activated) and `ko.po` files, e.g. `odoo/addons/base/i18n/ko.po`, `addons/sale/i18n/ko.po`, `addons/stock/i18n/ko.po`. Activation APIs: `res.lang._activate_lang` (`odoo/addons/base/models/res_lang.py:200-209`), `_activate_and_install_lang` (`res_lang.py:211-220`), wizard `base.language.install.lang_install` which activates and then calls `ir.module.module._update_translations(codes, overwrite)` (`odoo/addons/base/wizard/base_language_install.py:35-40`). A user's `lang` is a selection of active languages only (`odoo/addons/base/models/res_partner.py:131-132,308`; `res_lang.py:355-360`), which explains the project memory note that a customer DB refused `lang ko_KR` (`C:\Users\aquap\.claude\projects\C--Users-aquap-Desktop-odoo\memory\smb-os-test-environment.md:46`: "no language pack is installed in a customer DB ... the Korean labels are source strings").
- **Provisioning has no language step.** The template is built with `-i base` and `--without-demo=true` and no `--load-language` (`saas/infrastructure/odoo_runner.py:26-38`); `initialize_tenant.py:1-13` sets the admin password, DB identity and service keys only; setup steps are `company_currency_krw` and `warehouse` only (`saas/infrastructure/odoo_scripts/run_setup.py:31`, `saas/domain/package.py:29`). No `lang`/`ko_KR` in `saas/` or `dev/` (grep). So the standard Odoo apps (Sales, Inventory, Purchase, Discuss, Settings) show English menus in a customer DB, next to our Korean menus. Not verified in a database.

## 3. Control plane: user/account creation and group assignment per bundle; one-person company

### 3.1 What the control plane creates

- **Service accounts only, per installed module, not per bundle.** Roles come from `saas/config/service_roles.json:1-10` (5 roles; `replenishment_worker` has `required_module: agentic_smb_replenishment`). `roles_for_modules` keeps a role when it has no required module or its module is installed (`saas/application/tenant_support.py:71-74`). Bundles in `saas/config/bundles.json:1-51` declare `modules`, `tool_packs`, `connectors`, `workflows`, `requires`, `setup`, `checks`; **no bundle declares users, roles or groups**. `PackageSpec` has `tenant_id, revision, bundles, custom_modules, workflows, connectors, model_budget_micro_usd, cell` and nothing about people (`saas/domain/package.py:108-118`).
- Provisioning order (`saas/application/provision_tenant.py:120-151`): clone template (`:131`), install missing modules (`:133`, `:158-169`), run setup steps (`:135-136`), generate the admin password (`:137`), choose roles (`:139`), `initialize` (`:141`), tool packs (`:143`), workflows (`:144-145`), store secrets (`:146`, `:171-173`), runtime store and gateway (`:147`, `:175-186`).
- `initialize_tenant.py` writes the password of `base.user_admin` (`saas/infrastructure/odoo_scripts/initialize_tenant.py:4`), a new `database.secret`/`uuid` (`:7-10`) and service keys (`:11`).
- `service_user` creates or re-activates login `svc_<role>` (`saas/domain/service_role.py:30-32`) named 'Service account <role>' with **exactly** the role groups via `Command.set` and no password (`saas/infrastructure/odoo_scripts/_prelude.py:15-24`); `issue_keys` replaces the API key of each role scope (`_prelude.py:27-40`). Admin groups are forbidden for roles (`service_role.py:10,25-26`).
- Other per-tenant scripts touching accounts: `set_accounts_active.py:1-8` (switch service accounts), `check_access.py:1-29` (read groups of logins via `all_group_ids` xml ids, `check_access.py:9-14`).
- The control plane never creates human users. The control-plane scripts that need a person look for one by group among store members: `install_workflows.py:16` (`group_smb_manager`), `register_connection.py:25` (`group_smb_manager`), `trial_run.py:25` (`group_smb_manager`), `register_replenishment.py:23-30` (`group_replenishment_manager`, owner = given login or smallest id, decision D32 in `docs/implementation/b2b-custom-package/08-customer-replenishment.md:224`), and acceptance counts managers per store (`acceptance_facts.py:88`; check `store_ready` = at least one active manager member, `saas/domain/acceptance.py:252`).

### 3.2 Human accounts and stores today (manual)

- Human groups come only from XML defaults (`base.user_admin` in `group_smb_manager`, `agentic_smb_security.xml:14`, and in `group_replenishment_manager`, `groups.xml:6`) or from manual assignment in Settings > Users. The runbook makes the customer's store manager create the store on '우리 매장' (the creator becomes a member, `smb_store.py:51`) and add the service accounts as members (`docs/implementation/b2b-custom-package/delivery-runbook.md:129-130`); it does not describe who creates the store manager's own account.
- The e2e scripts show the intended human set-up: owner = `base.group_user + group_smb_manager + group_replenishment_manager`, staff = `base.group_user + purchase.group_purchase_user + stock.group_stock_user` with no `agentic_smb` group (`docs/implementation/b2b-custom-package/stage8/shell_replenishment.py:79-87`). The staff account therefore does not see our app at all (root menu needs `group_smb_user`, `agentic_smb_menus.xml:5-6`).

### 3.3 What a one-person company (S1) looks like today

- The only human account in a fresh tenant is `admin`, which has `base.group_system` (all Settings, `odoo/addons/base/security/base_groups.xml:46-51`), `group_smb_manager` and `group_replenishment_manager` by XML default; its password is generated and kept by the control plane secret store (`provision_tenant.py:137,172`). So an S1 owner either uses the platform's administrator account or receives a personal account that delivery staff create by hand.
- With either account the existing flows work for one person: the owner creates the store and is a member (`smb_store.py:51`), owns the replenishment environment (`register_replenishment.py:23-30`) and approves the purchases of goals the owner created (`approval.py:114-120`); the approval record, expiry and duplicate-request rules still apply (`docs/design/b2b-custom-package/smb-roles-coverage-20261120.md:183-187`). The owner sees 28 action menus (1.6) plus the standard Odoo apps in English (2.4).
- No code path gives "all job functions" by default: there is no job-function concept, and new users get only `base.group_user` + `base.default_user_group` implied groups (`odoo/addons/base/models/res_users.py:190-199`; `odoo/addons/base/security/base_groups.xml:119-121`).

## 4. Recommended design (judgment)

Everything in this section is a recommendation, not a fact about the code. Facts it relies on are cited.

### 4.0 Constraints the design keeps

1. No second permission system (E11, `docs/design/b2b-custom-package/smb-roles-coverage-20261120.md:264`): a role template only **adds and removes Odoo groups and store memberships**; the server keeps checking `has_group`, `role()` and `ir.access` exactly as today (1.3-1.5).
2. Keep every existing group xml id (`group_smb_user`, `group_smb_manager`, `group_replenishment_manager`, service groups); only change names, privileges and categories. The control plane and tests look groups up by xml id (`saas/config/service_roles.json:3-8`, `register_replenishment.py:24`, `acceptance_facts.py:88`, 57 addon test files, 6.1).
3. **No new stored field on `res.users` or `res.partner`.** A stored column there breaks the Odoo-shell steps of `upgrade-cell` (`docs/implementation/b2b-custom-package/delivery-runbook.md:114-121`). Assignments live in their own model.
4. Hiding a menu is not a permission (`CA/agentic_smb/tests/test_pack_run_ui.py:164-167`); menus follow functions, access follows groups and store membership.
5. The 13 job functions are fixed core data; customers change combinations and names only (E15, `smb-roles-coverage-20261120.md:268`).
6. Pure rules go into an Odoo-free module (the addon already does this: `pack_effect_messages.py:7`, `pos_sales_rules.py`, `schedule_rules.py`), so they are unit-testable without Odoo; models are thin adapters.

### 4.1 Models (new, in `agentic_smb`)

**`smb.job.function`** (core data, 13 records with xml ids `agentic_smb.function_r1` ... `function_r13`; `create`/`unlink` refused outside module loading; only `name` writable, by R13):

| field | type | meaning |
|---|---|---|
| `code` | Char, unique | 'R1'..'R13' |
| `key` | Char, unique | `owner`, `site_manager`, `accounting`, `sales_order`, `front_desk`, `booking`, `purchasing`, `stock`, `production`, `delivery`, `workforce`, `customer_care`, `company_settings` |
| `name` | Char, translate | Korean default from `smb-roles-coverage-20261120.md:131-143` ('대표·최종 결정' ...) |
| `marker_group_id` | M2O res.groups | one new group per function, `agentic_smb.group_fn_<key>`, no access rows (like `group_smb_lab`, `agentic_smb_security.xml:31-35`); used by menus now and by function checks later |
| `group_xmlids` | Json list | Odoo groups the function grants, as xml ids resolved at sync time with `env.ref(x, raise_if_not_found=False)`, so core does not depend on `purchase`, `account` etc.; missing modules are skipped and reported |
| `required_modules` | Json list | the function is offered only when these are installed (e.g. R7 `purchase`) |
| `widget_keys` | Json list | default first-screen pieces |
| `alert_kinds` | Json list | default alerts |
| `decision_kind` | Selection | `none`, `purchase`, `refund`, `discount`, `payment_prepare`, `coupon`, `role_grant`, `all` |
| `sequence` | Integer | order on screens |

Phase A group mapping (no behaviour change; groups verified to exist): R1 → `agentic_smb.group_smb_manager`, `agentic_smb_replenishment.group_replenishment_manager` (skipped if not installed); R2 → `group_smb_manager`; R3 → `group_smb_user`, `account.group_account_invoice` (`addons/account/security/account_security.xml:54-60`); R4 → `group_smb_user`, `sales_team.group_sale_salesman`; R5 → `group_smb_user`, `point_of_sale.group_pos_user`; R6 → `group_smb_user`; R7 → `group_smb_user`, `purchase.group_purchase_user`; R8 → `group_smb_user`, `stock.group_stock_user`; R9 → `group_smb_user`, `mrp.group_mrp_user`/`project.group_project_user`; R10 → `group_smb_user`, `stock.group_stock_user`; R11 → `group_smb_user`, `hr.group_hr_user`, `hr_attendance.group_hr_attendance_officer`; R12 → `group_smb_user`, `sales_team.group_sale_salesman`; R13 → `group_smb_user` + new `agentic_smb.group_smb_role_admin` (opens the role screen; the sync itself runs with `sudo`). Every function also gets its marker group. Note: in Phase A, R7 does **not** get `group_replenishment_manager`, because that group implies `group_smb_manager` and full stock/purchase manager rights (`groups.xml:5`); Agent replenishment stays with R1 until the function checks of Phase B replace `replenishment.py:317` and `approval.py:116` (owned by the approvals/delegation investigation).

**`smb.role.template`** (customer data; seeded templates in `noupdate="1"` data):

| field | type | meaning |
|---|---|---|
| `name` | Char | customer's title, e.g. '대표', '실장', '아르바이트' (I24: job-function names instead of English group names) |
| `company_id` | M2O | per company |
| `function_ids` | M2M `smb.job.function` | one template holds several functions; a user may hold several templates (I16) |
| `scope` | Selection | `company` (all sites, also new ones), `sites` (sites listed on the assignment), `own` (Phase B: records where the user is responsible) , `external` (portal, 4.9) |
| `widget_keys` | Json list | ordered; default = union of the functions' keys; validated against the widget registry (4.6) |
| `alert_kinds` | Json list | default = union of the functions' kinds |
| `decision_limit_ids` | O2M `smb.decision.limit` | link only: `template_id`, `decision_kind`, `max_amount_minor`; the semantics (who decides above the limit, substitutes) belong to the approvals/delegation design |
| `is_owner_template` | Boolean | marks the E14 template |
| `active` | Boolean | |

Seed templates: '대표(모든 업무)' = R1..R13 (`is_owner_template`, scope `company`); '사무 담당' = R3, R4; '현장 직원' = R8, R9 (scope `sites`); '아르바이트' = R5 (scope `sites`). These follow `smb-roles-coverage-20261120.md:159-166`.

**`smb.role.assignment`** (instead of a field on `res.users`):

| field | type | meaning |
|---|---|---|
| `user_id` | M2O res.users | internal user for internal templates, portal user for `external` |
| `template_id` | M2O | |
| `store_ids` | M2M `smb.store` | sites, for scope `sites` |
| `linked_store_ids` | M2M `smb.store`, readonly | stores this assignment added the user to (provenance, so removal only undoes its own links) |
| `granted_by_id`, `granted_at` | | audit |
| `active` | Boolean | |

Unique (`user_id`, `template_id`). Access rows: read for `group_smb_user` restricted to own assignments (`[('user_id','=',user.id)]`), read for `group_smb_role_admin`; company restriction; all writes through methods.

### 4.2 Applying and removing a template (group sync)

Pure function in a new `CA/agentic_smb/role_rules.py` (no Odoo import):

```
desired  = union(resolve(f.group_xmlids) + f.marker_group for f in functions of the user's active assignments)
managed  = union(resolve(f.group_xmlids) + f.marker_group for all 13 functions)
           + {group_smb_user, group_smb_manager, group_replenishment_manager}
new_set  = (user.group_ids - managed) | desired
```

- Run inside one method `smb.role.assignment._sync_users(users)` after every create/write/unlink of an assignment or template, and after a package change installs modules (new control-plane setup step `role_sync`, 4.8). Write `group_ids` with `sudo()` and `Command.set(new_set)`, like `service_user` does for service accounts (`_prelude.py:19-21`).
- Groups the mechanism does not manage are kept, so custom groups given by hand or by other apps survive (risk 5.3). A user with no assignment is never synced (keeps today's manual set-up working).
- Store membership: scope `company` links the user to every active store of the company and to stores created later (hook in `smb.store.create`, next to the creator link at `smb_store.py:51`); scope `sites` links `store_ids`. Links are recorded in `linked_store_ids` and removed only when no other active assignment still needs them. Writes go through `smb.store.write` with sudo, which bumps `revision` (`smb_store.py:55-62`).
- Guard rules (also in `role_rules.py`): caller needs `group_smb_role_admin` (R13); only an R1 holder may grant or remove templates that contain R1 or R13 or change decision limits; the last active R1 holder of a company cannot lose R1 (keeps `store_ready`, `saas/domain/acceptance.py:252`); groups in `service_role.FORBIDDEN_GROUPS` (`saas/domain/service_role.py:10`) can never be granted; `external` templates only for share users and internal templates only for internal users (Odoo's disjoint user-type groups refuse a mix anyway, `odoo/addons/base/models/res_groups.py:126-150`).
- Agent scope link (roles doc 6.1 rule 4, `smb-roles-coverage-20261120.md:125`): expose `role_rules.functions_of(user)` and marker groups, so later checks read `user.has_group('agentic_smb.group_fn_purchasing')` instead of `group_replenishment_manager`. Phase A changes no existing check.

### 4.3 E14: a one-person company works with no role setup

- Provisioning (setup step `owner_role`, 4.8): create the '대표(모든 업무)' assignment for every internal human user of the new DB (in practice the admin, plus the owner account if delivery creates one), skipping `svc_*` accounts (`service_role.py:30-32`). Because R1's mapping holds exactly the groups the owner has today (`shell_replenishment.py:79-80`), the sync changes nothing for an S1 owner; approvals, expiry and duplicate-request rules stay as they are (E14 text, `smb-roles-coverage-20261120.md:267`).
- The role screen ('관리 > 직원과 역할') is not shown on the owner's first screen. When an R13 holder creates the second internal user, the user form (or our create wizard) asks for a template (`overall-direction-20261120.md:161`); a new user without a template gets only `base.group_user` and our app stays hidden for them, as today (`agentic_smb_menus.xml:5-6`).
- Upgrade of existing tenants: a migration creates "legacy" assignments that reproduce each human's current groups (`group_replenishment_manager` → '대표(모든 업무)', `group_smb_manager` only → '관리 책임' (R2), `group_smb_user` only → '기본 사용'), and a test asserts that `group_ids` before and after the first sync are equal.
- Open item for delivery (not code): the S1 owner should get a personal account, not the platform's `admin` (which has Settings rights and whose password the control plane keeps, `provision_tenant.py:137,172`). Who creates it and how the password is set (Odoo's reset-password mail needs `auth_signup`, present in `addons/auth_signup`; installation in templates not checked) is a user decision.

### 4.4 Group names, privileges and the user form (I2, I24, X7)

- Rename in place (xml ids unchanged): privilege 'Agentic SMB OS' → product name (U6, `ux-direction-20261120.md:224`; until decided a neutral Korean placeholder), and give it a `category_id` so it is not under "Other". `group_smb_user` → '기본 사용', `group_smb_manager` → '사업장 관리', `group_replenishment_manager` → '재고 보충 관리', `group_smb_lab` → '시험·개발 메뉴'.
- Move the 6 service-account groups (`agentic_smb_security.xml:16-30,36-40`, `groups.xml:8-12`) to a separate privilege '서비스 계정' so the people's selection no longer mixes human and machine roles (1.2). Names: '서비스: 실행 제어', '서비스: 외부 전송 실행', '서비스: 환경 적용', '서비스: 운영 자료 수집', '서비스: 재고 감시'. `saas/tests/integration/test_odoo_shell_admin.py:76-80` keeps guarding that service accounts get no manager group.
- Put the 13 marker groups under a new `ir.module.category` '업무 기능', **one privilege per function**, because the user form renders one selection per privilege (`res_user_group_ids_field.js:79-86`); 13 separate selections behave like 13 checkboxes. The role screen remains the main path; the user form is for Odoo administrators.
- Service account display names: `'Service account ' + role['name']` (`_prelude.py:24`) → Korean '자동 실행 계정: <역할>' (they appear in the store member picker, `smb_store_views.xml:44`, and `monitor_views.xml:13`). The runbook text at `delivery-runbook.md:130` must change with it.

### 4.5 Menu tree by people's work (X1)

Core defines 7 section menus under the app root (`agentic_smb_menu_root` keeps its xml id; its name becomes the product name). Module menus change only `parent=` and `sequence`, and keep their xml ids (tests and `set_modules_locked.py:13` find menus by module data). Sections without visible children are hidden by Odoo, so '매출' disappears in a tenant without POS. Section visibility uses marker groups OR legacy groups (menu groups are OR-ed, `ir_ui_menu.py:80-83`), so users without assignments keep their menus during the transition.

| new section (functions) | leaf (new name) | existing action xml id | model | current menu xml id |
|---|---|---|---|---|
| 오늘 (all) | 오늘 | new Owl client action `agentic_smb.today` (E7, `ux-direction-20261120.md:209`) | widgets | new |
| 결정함 (R1, R2) | 외부 전송 승인 | `agentic_smb.smb_pack_effect_action` (`smb_pack_effect_views.xml:184`) | `smb.pack.effect` | `smb_pack_effect_menu` |
| | 발주 승인 | `agentic_smb_replenishment.replenishment_approval_action` (`approval_views.xml:140`) | `smb.replenishment.approval` | `replenishment_approval_menu` |
| | 확인할 경보 | `agentic_smb.smb_operations_incident_action` (`smb_operations_views.xml:53`) | `smb.operations.incident` | `smb_operations_incident_menu` |
| 대화 (all) | 대화 | new | - | new |
| 맡긴 일 (R1, R2, R7, R8) | 재고 목표 | `replenishment_task_action` (`replenishment_views.xml:9`) | `smb.replenishment.task` | `replenishment_task_menu` |
| | 재고 목표 맡기기 | `replenishment_intake_action` (`replenishment_views.xml:8`) | `smb.replenishment.intake` | `replenishment_intake_menu` |
| | 상시 재고 감시 | `monitor_action` (`monitor_views.xml:226`) | `smb.replenishment.monitor` | `monitor_menu` |
| | 여러 상품 감시 맡기기 | `monitor_intake_action` (`monitor_views.xml:220`) | `smb.replenishment.monitor.intake` | `monitor_intake_menu` |
| | 정해진 시간에 하는 일 | `agentic_smb.smb_pack_schedule_action` (`smb_pack_schedule_views.xml:79`) | `smb.pack.schedule` | `smb_pack_schedule_menu` |
| 매출 (R1, R2, R3, R4, R5) | 일 매출 대조 | `pos_sales_reconcile_action` (`pos_sales_views.xml:166`) | `smb.pos.sales.reconcile` | `pos_sales_reconcile_menu` |
| | POS 주문 | `pos_sales_order_action` (`:168`) | `smb.pos.sales.order` | `pos_sales_order_menu` |
| | 판매 주문 반영 기록 | `pos_sales_receipt_action` (`:174`) | `smb.pos.sales.receipt` | `pos_sales_receipt_menu` |
| | 주문·상품 수집 기록 | `pos_sales_sync_action` (`:176`) | `smb.pos.sales.sync` | `pos_sales_sync_menu` |
| 자료 (R1, R2, R3, R7, R13) | 상품 대응 (규칙표) | `pos_sales_item_action` (`:170`) | `smb.pos.sales.item` | `pos_sales_item_menu` |
| | 상품 대응 이력 | `pos_sales_mapping_action` (`:172`) | `smb.pos.sales.mapping` | `pos_sales_mapping_menu` |
| | 가게 자료 | `agentic_smb.smb_knowledge_document_action` (`smb_knowledge_views.xml:31`) | `smb.knowledge.document` | `smb_knowledge_sources_menu` (section `smb_knowledge_menu` kept as sub-section) |
| | 자료 등록 | `smb_knowledge_registration_action` (`smb_knowledge_views.xml:12`) | `smb.knowledge.registration` | `smb_knowledge_register_menu` |
| | 대안 공급자 후보 / 후보 등록 | `supplier_option_action` / `supplier_option_intake_action` (`supply_views.xml:90,78`) | `smb.replenishment.supplier.option(.intake)` | `supplier_option_menu` / `supplier_option_intake_menu` |
| 관리 (R1, R13; Agent 제작 also supplier staff) | 사업장 | `agentic_smb.smb_store_action` (`smb_store_views.xml:50`) | `smb.store` | `smb_store_menu` |
| | 직원과 역할 | new | `smb.role.assignment` | new |
| | Agent 실행 기록 | `smb_pack_run_action` (`smb_pack_run_views.xml:86`) | `smb.pack.run` | `smb_pack_run_menu` |
| | 공급자 연결 > 연결 등록 / 자료·복구 상태 | `smb_operations_intake_action` / `smb_provider_connection_action` (`smb_operations_views.xml:51-52`) | `smb.operations.intake` / `smb.provider.connection` | section `smb_operations_menu` kept as sub-section |
| | Agent 제작 > Workflow Studio, Agent 정의, 새 Agent 정의, 자연어 변경 요청 | `studio_action` (`studio_action.xml:2`), `smb_agent_definition_action` (`smb_agent_builder_views.xml:40`), `smb_agent_editor_action` (`:18`), `smb_authoring_request_action` (`smb_authoring_views.xml:54`) | | section `smb_agent_builder_menu` kept |
| hidden in customer companies | 가상 공급 통지 기록 / 가상 공급 통지 | `supply_notice_intake_action` / `supply_notice_action` (`supply_views.xml:84,95`) | | `supply_notice_intake_menu` / `supply_notice_menu` → add `groups="agentic_smb.group_smb_lab"` |
| lab (unchanged) | 11 trial menus | as today | | parent may stay the root; keep `group_smb_lab` |

Effect: step 1 (move only) keeps 28 leaves but under 7 work sections instead of 4 leaves + 4 system sections; the virtual menus and the word '가상' leave the customer menu ('가상 재고 보충' section disappears). Step 2 replaces 결정함's 3 leaves by one Owl screen (E8, `ux-direction-20261120.md:210`) and adds 오늘/대화, which is where the owner's daily path shrinks. Hiding history leaves ('판매 주문 반영 기록', '주문·상품 수집 기록', '상품 대응 이력') behind a menu-only group '기록 메뉴' (no access rows, like `group_smb_lab`) is an option for R1-only templates.

### 4.6 First-screen widgets and alerts

- Widget registry: each module declares `WIDGETS = {key: {'module': ..., 'functions': [...]}}` in a pure Python file and registers the Owl component in a JS registry (`agentic_smb.today_widgets`). Keys: core `decisions`, `morning_numbers`, `agent_activity`, `my_tasks`; POS `day_sales`; replenishment `stock_watch`, `incoming`; later `receivables`, `payables`, `today_bookings`, `this_week_shifts`. Template validation rejects unknown keys and keys whose module is not installed. The '오늘' screen shows the union of the user's templates' keys, in template order, filtered by what the user can read (each widget reads through the ORM as the user, so store restrictions still apply).
- Alerts: `mail.activity` first (E9, `ux-direction-20261120.md:211`). Recipients = users whose templates include the alert kind **and** who can read the record. Caution: Odoo excludes light users from activity assignment (`addons/mail/models/mail_activity.py:125`); `group_smb_user` is not a light group (`odoo/addons/base/models/res_groups.py:442-459`), so our users are regular users, but a template for field staff must not be reduced to light groups.

### 4.7 Display name '사업장' (I24)

- Static default: replace the literal '매장' meaning "our business site" with '사업장' in the 24 `store_id` labels, 3 group-by filters, '우리 매장' menu/action/list/form titles, '매장 이름', '매장 시간대', help texts and message dictionaries listed in 2.2, and give the base `store_id` fields an explicit `string='사업장'` (`control_record.py:132`, `pos_record.py:24`, `pos_connector_connection.py:43`, `release_target.py:394`, `smb_foundation_check.py:23`) and `smb.store._description` a Korean text (`smb_store.py:11`). Keep provider-shop terms ('공급자 매장 참조', `operations.py:60`) and rename '가상 매장' to '가상 환경' where it means the virtual company.
- Customer-editable label: a small model `smb.display.term` (`company_id`, `key`, `label`), key `site` with default '사업장'. It is the same mechanism the customer-driven configuration doc needs for other words (I26, `overall-direction-20261120.md:125`). Readers: (1) the message builders, which take a `{site}` placeholder (`pack_effect_messages.py:16-20`, `approval_messages.py:23-24`, `pos_sales.py:31-38`); (2) the display builders `pack_run_view.py:54`, `pack_effect_view.py`; (3) the new Owl screens through one RPC `get_display_terms()`; (4) the role and site screens. Classic XML views keep the static default: Odoo view strings cannot read company data without overriding view loading and its cache, which costs more than it gives while X1 moves the owner to new screens.

### 4.8 Korean language pack and other provisioning steps (I2)

- Add setup step `korean_language` in the 3 places that list steps: `SETUP_STEPS` (`saas/domain/package.py:29`), `STEPS` (`saas/infrastructure/odoo_scripts/run_setup.py:31`), and the acceptance fact `SETUP` (`acceptance_facts.py:109`); declare it in `platform.core` `setup` (`saas/config/bundles.json:4-9`). Step body (idempotent like the existing steps, `run_setup.py:1-3`): `env['res.lang']._activate_lang('ko_KR')` (`res_lang.py:200-209`); `env['ir.module.module'].search([('state','=','installed')])._update_translations(['ko_KR'], overwrite=False)` as the wizard does (`base_language_install.py:37-39`); set `lang='ko_KR'` and `tz='Asia/Seoul'` on internal users without a choice and on each company partner; `ir.default` for `res.partner.lang`. Fact: `ko_KR` active and the admin's lang is `ko_KR`.
- Speed: also load the language once when templates are built (`--load-language=ko_KR` next to `-i base`, `saas/infrastructure/odoo_runner.py:37-38`), so the per-tenant step only checks and sets user languages. Templates must then be rebuilt or upgraded (`upgrade-cell --module base` path, memory `odoo-update-fails-with-website.md`).
- Remaining English source strings in our addons: switch the customer-visible ones to Korean source strings, as the code already does for views (2.4): group and privilege names (4.4), the 48 English `env._()` messages on manager paths (2.1), and the `_description` of customer-visible models. Keep machine codes in English with the Korean sentence beside them (`pack_effect_messages.py:3-5`). No `i18n/ko.po` is needed while all customers are Korean; adding `.po` files later is possible but would mean changing the source language back to English.
- Two more setup steps from this design: `owner_role` (4.3) and `role_sync` (re-run 4.2 after modules change). Neither creates people.

### 4.9 Portal basics for R14 (I19) and the 'own records only' pattern (I20)

Facts that shape it: portal users cannot be store members (`smb_store.py:32-36`), and the 55 store-membership rows are group-less restrictions that apply to everyone (1.3, `ir_access.py:83-87`). So a portal user can read no store-scoped `smb.*` record even if a permission row is added; and Odoo's own portal rules on invoices show only documents of the user's own partner (`addons/account/security/ir.access.csv:36`), which is not what a tax accountant needs.

- **R14 tax accountant: a share record, not ORM access to the books.** New model `smb.accountant.share`: `company_id`, `partner_id` (the accountant's contact, given portal access with Odoo's wizard `addons/portal/wizard/portal_wizard.py`), `period_start`, `period_end`, `kinds` (sales, purchases, evidence, attendance), `state` (active, expired, revoked), `expires_at`, `created_by_id`, attachments. Rows: `base.group_portal`, `r`, `[('partner_id','=',user.partner_id.id),('state','=','active')]`; R1/R3 marker groups `r`; company restriction. Creating, revoking and generating files go through methods that check R1 or R3 at call time (pattern `owner.with_user(owner).has_group(...)`, `replenishment.py:346-348`), build the files with `sudo()` from the period's records, and store them as `ir.attachment` on the share (attachment access follows the share record). Expiry by a cron like the approval expiry job (`test_replenishment_approval.py:370-376`). Portal page `/my/accountant` extends `portal.CustomerPortal` (`addons/portal/controllers/portal.py:151-230`). The file formats belong to I19's export design.
- **R16 customer, R18 supplier on standard documents:** use Odoo's existing portal rules, which already are 'own records only': `sale.order` `[('partner_id','child_of',[user.commercial_partner_id.id])]` (`addons/sale/security/ir.access.csv:29`), `purchase.order` same (`addons/purchase/security/ir.access.csv:5`), `account.move` (`addons/account/security/ir.access.csv:36`). A bundle only needs `portal` plus the app.
- **Our own models shown to external roles (R17, R20 later):** permission row for `base.group_portal`, `r`, `[('partner_id','child_of',[user.commercial_partner_id.id])]`, and on that model replace the plain membership restriction by one that branches on the user type, e.g. `['|', ('store_id.member_ids','in',[user.id]), ('partner_id','child_of',[user.commercial_partner_id.id] if user.share else [])]`; the eval context provides `user` (`ir_access.py:312-324`). Internal users keep the membership rule; portal users see only records of their own commercial partner. Writes by external users go through controller methods, never ORM `write`.

### 4.10 Order of work (fits the existing stages)

| step | content | improvement | stage (`overall-direction-20261120.md:187-188`) |
|---|---|---|---|
| A | rename groups/privilege, move service groups, Korean messages, '사업장' static wording, hide virtual menus, language step | I2, I24, X7 | 1 바로 고칠 것 |
| B | job functions, templates, assignments, sync, E14 setup step, migration of existing users | I16, E14 | 2 코어 정리 |
| C | menu tree (7 sections), role screen | X1 | 2 코어 정리 |
| D | 오늘 and 결정함 screens, widget registry, alerts | X1, E7-E9 | 3 업무 규칙 층 |
| E | accountant share and portal page | I19 | 4 |
| F | external-role models with the own-records rule | I20 | 첫 고객 이후 |

## 5. Risks and what cannot be verified by reading code

### 5.1 Breaking existing access tests

| risk | where | mitigation |
|---|---|---|
| Menu moves break parent/sequence assertions | `test_pack_effect_ui.py:66-69` (sequence between `smb_store_menu` and the lab menu), `:100-107` (parent is the root), `test_pack_run_ui.py:124-135` (parent, name 'Agent 실행 기록', sequence), `BUSINESS_MENUS` `test_pack_run_ui.py:22-24` (section ids that must stay visible) | keep the xml ids, rewrite these assertions in the same change, add one test per new section |
| Renamed wording breaks string assertions | few: `test_provider_registry.py:117-118` ('가상 매장에서만 사용 가능'), `test_pack_run_ui.py:127`, help texts `test_pack_effect_ui.py:69`; no test asserts the English group names or English messages (grep for 'Store manager', 'Only store managers' found none in tests) | update with the wording change |
| Group sync removes a group a test or a check expects | e.g. a user given `group_smb_manager` by hand, then an assignment without R2 | sync only users that have assignments; legacy assignments in the migration; a test that the first sync is a no-op |
| New global restriction rows block someone | any new group-less `ir.access` row applies to all users including services (`ir_access.py:83-87`) | new models get only company restriction + own-record rows; run the full suites (1042 Odoo tests, 6.1) |
| Service accounts get human groups through new implications | `saas/tests/integration/test_odoo_shell_admin.py:76-80` forbids manager/admin groups on service accounts | marker groups imply nothing; service roles keep `Command.set` of exactly their groups (`_prelude.py:19-24`) |
| Control-plane scripts select people by `group_smb_manager` / `group_replenishment_manager` | `install_workflows.py:16`, `register_connection.py:25`, `trial_run.py:25`, `register_replenishment.py:24`, `acceptance_facts.py:88` | Phase A keeps these groups on R1/R2, so the scripts keep working; change them only when Phase B moves checks to marker groups |

### 5.2 Upgrade of group xml ids and data

- Changing `name`, `privilege_id`, `comment` of existing groups is a normal data update; deleting or renaming an xml id would delete the group and its user links on update. Keep every xml id (4.0).
- Moving groups between privileges changes the user-form widget only; the stored `res_groups_users_rel` rows stay.
- Customer DBs are upgraded with `upgrade-cell`; databases with `website` need `-u base` instead of `-u agentic_smb` when a view is added (memory `odoo-update-fails-with-website.md`), and templates must be upgraded after each view/table change (same memory). New models and menus here are such changes.
- No new stored column on `res.users`/`res.partner` (`delivery-runbook.md:114-121`); a non-stored compute on `res.users` (for display) is fine, a stored one is not.
- Menu records hidden by plan locks (`set_modules_locked.py:9-16`) keep their ids; re-parenting them while locked leaves them inactive, which is the intended state, but the lock state should be tested once.

### 5.3 Users with custom groups

- Users created by hand with Odoo groups (e.g. the e2e staff with `purchase.group_purchase_user`, `stock.group_stock_user`, `shell_replenishment.py:84-87`) keep them: the sync touches only managed groups (4.2). If a manual group is also a managed one (e.g. `stock.group_stock_user` via R8), removing the R8 assignment removes it. The role screen should show which groups each template brings so the R13 holder sees this.
- The Odoo user form still allows editing managed groups directly; the next sync overwrites them. Either show a warning on the user form for users with assignments, or accept drift as a known limit.
- Implied groups: `group_replenishment_manager` brings `stock.group_stock_manager` and `purchase.group_purchase_manager` (`groups.xml:5`); giving R1 to a second person gives full stock/purchase manager rights too. This is today's behaviour and stays so in Phase A.
- Multi-company DBs: `smb.store._check_members` requires the user in the store company (`smb_store.py:35`); scope `company` must only link stores of companies in `user.company_ids`, or the constraint raises.

### 5.4 What cannot be verified by reading code

- How the Odoo 20 user form actually renders the 'Agentic SMB OS' privilege (one selection under "Other", 1.2) and the proposed 13 one-group privileges; read from `res_user_group_ids_field.js` only.
- The real visible menus per user in a customer DB (the 28 count is computed from XML, as in `ux-direction-20261120.md:246`), and how standard app menus look in English.
- Why exactly `lang ko_KR` was refused (memory note only; inferred from the active-language selection `res_partner.py:131-132,308`), how long `_update_translations(['ko_KR'])` takes on a 237-module template (memory `smb-os-dev-db-full-community.md`), and whether module updates keep Korean translations current for an active language.
- Whether `auth_signup`, `portal`, `account`, `l10n_kr` are installed in the package templates (`saas/config/bundles.json` lists none of them).
- Behaviour of the proposed restriction domain with `... if user.share else []` under `ir.access` evaluation and its SQL cost with `child_of` on large tables.
- Whether `mail.activity` reaches every intended recipient (light-user exclusion, `mail_activity.py:125`), and whether the Owl first screen performs on a phone (X5).
- Whether the S1 owner in practice uses `admin` or a personal account (process, not code).

## 6. Tests covering access and menus

Counts are `def test_` occurrences; "access lines" are lines with `AccessError`, `role_forbidden`, `store_unavailable` or similar (grep), so they indicate where access is asserted, not exact test counts. Total Odoo tests in the 3 addons: 1042 (grep), the same number the project memory gives for the last full run.

### 6.1 Odoo addon tests

| file | tests | access lines | what it covers |
|---|---|---|---|
| `CA/agentic_smb/tests/test_pack_run_ui.py` | 14 | 5 | menus: lab vs business menus `:18-24`, `CustomerMenuTest` `:137-167` (4 tests), run menu parent/name `:124-135`, member-only runs `:104` |
| `CA/agentic_smb/tests/test_pack_effect_ui.py` | 38 | 9 | approval menu position and visibility `:66-69`, `:100-107`; manager vs store user wizards |
| `CA/agentic_smb_replenishment/tests/test_replenishment_approval.py` | 41 | 5 | approval menu exists `:370-376`; owner-only decisions |
| `CA/agentic_smb/tests/test_foundation_models.py` | 22 | 19 | store create/write/archive rules, membership, company (`smb_store.py`) |
| `CA/agentic_smb/tests/test_foundation_http.py` | 8 | 5 | HTTP role and store checks (`controllers/foundation.py:27`) |
| `CA/agentic_smb/tests/test_pos_models.py` | 23 | 18 | connector access by role and store |
| `CA/agentic_smb/tests/test_pos_http.py` | 9 | 8 | HTTP refusals |
| `CA/agentic_smb/tests/test_pack_effects.py` | 59 | 29 | approval/decline/grant roles, delegation owner checks |
| `CA/agentic_smb/tests/test_pack_runtime.py` | 66 | 13 | run creation by role, store scope |
| `CA/agentic_smb/tests/test_pack_schedule.py` | 24 | 13 | schedule start/stop by manager, member check `pack_schedule.py:122` |
| `CA/agentic_smb/tests/test_control_models.py` | 21 | 6 | control records `_scope`, `role()` |
| `CA/agentic_smb/tests/test_control_http.py` | 11 | 4 | HTTP role checks |
| `CA/agentic_smb/tests/test_operations.py` | 17 | 8 | provider connection owner/manager |
| `CA/agentic_smb/tests/test_release_target.py` | 14 | 6 | issuer must stay manager and member |
| `CA/agentic_smb/tests/test_knowledge_builder.py` | 21 | 3 | knowledge by store member |
| `CA/agentic_smb_pos_sales/tests/test_catalog_mapping.py`, `test_projection.py`, `test_reconcile.py`, `test_collection_schedule.py`, `test_pos_sales_http.py` | 14, 19, 17, 13, 4 | 7, 6, 5, 5, 3 | mapping by manager, operations worker vs manager (`pos_sales.py:73`), store scope |
| `CA/agentic_smb_replenishment/tests/test_replenishment.py` | 100 | 11 | goal owner must hold `group_replenishment_manager` (`replenishment.py:317`), authorization re-check |
| `CA/agentic_smb_replenishment/tests/test_monitor.py` | 54 | 10 | monitor owner, worker membership |
| `CA/agentic_smb_replenishment/tests/test_supply_options.py` | 24 | 10 | manager-only intakes |
| `CA/agentic_smb_replenishment/tests/test_studio*.py` | 25 + 32 + 29 + 11 | 13 | Studio worker/manager checks |

57 addon test files reference group xml ids (140 lines, grep), mostly through `new_test_user(..., groups=...)` fixtures; these are the tests that a group restructure must keep green.

### 6.2 Control plane and dev tests

| file | tests | what it covers |
|---|---|---|
| `saas/tests/integration/test_odoo_shell_admin.py` | 5 | service accounts get exactly their groups and no manager/admin group `:76-80`; setup steps `:163-176` (pattern for a `korean_language` step test) |
| `saas/tests/unit/test_odoo_shell_admin_unit.py` | 41 | adapter payloads incl. roles |
| `saas/tests/unit/application/test_register_connector.py`, `test_trial_run.py` | 15, 15 | owner selection by group |
| `saas/tests/unit/domain/test_tenant.py` | 24 | service role names/groups in the tenant record |
| `dev/smb_os/test_assigned_workers.py`, `dev/smb_os/test_tenant_runtime.py` | 19, 34 | worker accounts and their groups |

### 6.3 Tests the design adds (judgment)

- Pure `role_rules.py`: desired/managed set computation, escalation rules, last-owner rule, widget key validation (plain unit tests, no Odoo).
- Odoo: assignment create/remove changes groups and store links as specified and is a no-op for migrated users; a user with R7 only cannot create a replenishment goal (unchanged check, `replenishment.py:317`); menus per template (one `_visible_menu_ids` test per section, like `test_pack_run_ui.py:144-153`); virtual menus hidden without the lab group; portal user sees only own share and no `smb.*` store record.
- Control plane: `korean_language`, `owner_role`, `role_sync` steps idempotent (like `test_odoo_shell_admin.py:163-176`) and reported by acceptance facts.

Status: complete.
