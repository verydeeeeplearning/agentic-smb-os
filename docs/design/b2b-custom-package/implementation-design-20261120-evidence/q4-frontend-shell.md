# Q4. Front-end shell: building the 10 screens inside the Odoo 20 web client

Question: How should these screens be built inside our Odoo 20 web client with the least custom code, and what exists today that we can reuse?

Status: complete (sections 1-7 written, 2026-11-20)

Short answer: build 7 of the 9 listed screens with standard Odoo view XML and Python only (statusbar forms, button box, notebook, chatter, kanban cards with object buttons, `confirm-*` button attributes, the native import action with a server-side `execute_import` override, Discuss with an Agent partner). Add one small field widget for the workflow step sentences. Add medium JS only for chat quick-reply/action buttons (the Live Chat chatbot pattern) and, if required, an import side panel through an `ImportAction` subclass. The brand is one SCSS file that must be PREPENDED to `web._assets_primary_variables`. Reusable today: our approval list/form/wizard XML, the `handle` step list, existing `confirm=` usage, and server-side view tests; the Workflow Studio client action is not reusable as UI because it bypasses `Layout` and hard-codes colors. Details and path:line evidence follow.

Method: code reading only. No Odoo server, test, or script was run. Paths are relative to the repo root `C:\Users\aquap\Desktop\odoo` unless absolute. "Owl 3" below means the Owl library bundled in this tree, `addons/web/static/lib/owl/owl.js:1808` (`version = "3.0.0-alpha.50"`); its API (`proxy`, `signal`, `useProps`, `t.*` prop types) differs from Owl 2, which matters for any copied example from older Odoo versions.

## Sections

1. Existing front-end code in our addons
2. Odoo 20 building blocks for each screen
3. Discuss: Agent as a participant and structured message content
4. Odoo's import action and how to extend it
5. Brand variables and menus/app icons
6. Front-end testing in this repo and Odoo 20
7. Recommendation (judgment)

---

## 1. Existing front-end code in our addons

### 1.1 JavaScript, templates, SCSS and asset declarations

- Only one addon ships front-end files: `agentic_smb_replenishment`. `agentic_smb` and `agentic_smb_pos_sales` have no `static/` folder at all (directory listing; `agentic_smb/__manifest__.py:1-34` and `agentic_smb_pos_sales/__manifest__.py:1-13` have no `assets` key).
- The only asset declaration is `custom_addons/agentic_smb_replenishment/__manifest__.py:10-14`, which adds `studio.js`, `studio.xml`, `studio.scss` to `web.assets_backend`. No addon adds anything to `web._assets_primary_variables`, `web.assets_unit_tests`, `web.assets_tests` or `web.assets_frontend` (grep over `custom_addons` for `_assets_primary_variables` and `assets_unit_tests` returns nothing).
- Files: `custom_addons/agentic_smb_replenishment/static/src/studio/studio.js` (813 lines), `studio.xml` (136 lines), `studio.scss` (282 lines).
- No custom field widget, view (`registry.category("views")`), list renderer, patch (`patch(`), service, systray item, or Discuss extension exists in our addons. The only registry entry is the client action (next item).

### 1.2 The Workflow Studio client action

- Registered as `registry.category("actions").add("agentic_smb_replenishment.studio", InventoryWorkflowStudio)` (`studio.js:813`). The action record is `ir.actions.client` with that tag (`custom_addons/agentic_smb_replenishment/views/studio_action.xml:2-5`), and its menu is `studio_menu` "Workflow Studio" under `agentic_smb.smb_agent_builder_menu`, group `group_replenishment_manager` (`studio_action.xml:6-7`).
- It uses Owl 3 APIs (`proxy`, `signal`, `useProps`) and `standardActionServiceProps` from `@web/webclient/actions/action_plugin` (`studio.js:2-5,73`), the `orm` and `notification` services (`studio.js:78-79`), and calls server methods on `smb.agent.definition` through `orm.call` (`studio.js:7,150`).
- It does NOT use Odoo's `Layout` or `ControlPanel`. It draws its own top bar (`studio.xml:7-21`, class `smb-studio-topbar`), its own buttons (`smb-studio-button`, `studio.xml:15-19`), its own SVG icon component `StudioIcon` with hand-written path data (`studio.js:21-51`, `studio.xml:3`), and its own drawers for phone width (`studio.xml:26,61`).
- Its SCSS hard-codes colors, radii and fonts instead of Odoo variables, for example `--studio-blue: #2563eb`, `font: 14px/1.5 "Segoe UI", "Malgun Gothic"`, `border-radius: 7px` (`studio.scss:2-15,29`). `DESIGN.md:179-185` already records this gap (action color, 7px radius, gray values) and says it is fixed the next time the Studio is touched.
- Reuse value for the 10 screens: low for UI (the visual language is the one DESIGN.md asks to drop). The server RPC shape (`rpc(method, values)` on `smb.agent.definition`, `studio.js:150`) and the error-code-to-sentence table (`studio.js:58-66`) are reusable ideas for the workflow record and trial-run screens.

### 1.3 Owner approval screens (standard views, no JS)

- Purchase approval: list with `decoration-*` and `widget="badge"` (`custom_addons/agentic_smb_replenishment/views/approval_views.xml:3-19`), form with header buttons and `widget="statusbar" statusbar_visible="pending,confirmed"` (`approval_views.xml:24-33`), one `alert alert-warning` / `alert-success` box (`approval_views.xml:35-40`), and a decision wizard form with a `<footer>` and `special="cancel"` (`approval_views.xml:84-117`). Action with `search_default_pending` and an empty-state `help` (`approval_views.xml:140-149`).
- Pack effect approval: same pattern, `widget="statusbar" statusbar_visible="pending,approved,dispatched,confirmed"` (`custom_addons/agentic_smb/views/smb_pack_effect_views.xml:33`), notebook (`smb_pack_effect_views.xml:67`), action at `smb_pack_effect_views.xml:184`.
- These are the closest existing pattern to the decision inbox and the import batch / workflow / trial-run forms. They prove that statusbar, header buttons, alerts, wizards (`target="new"`) and badges already work in our models without JS.

### 1.4 Standard view features already used in our XML

- Widget usage across all our view XML: `badge` 16, `statusbar` 6 (including the 3 above plus `smb_release_target_views.xml:24`), `text` 6, `many2many_tags` 2, `handle` 1, `boolean` 1 (grep count over `custom_addons/**/*.xml`).
- The one `handle` use is in an editable one2many list: `<field name="node_ids"><list editable="bottom"><field name="sequence" widget="handle"/>...` (`custom_addons/agentic_smb/views/smb_agent_builder_views.xml:10-14`). This is the existing "step list" precedent; rows are plain columns, not sentences.
- `confirm="..."` on object buttons is already used (`smb_agent_builder_views.xml:30-32`; `custom_addons/agentic_smb/views/smb_pack_schedule_views.xml:24,26`).
- `<notebook>` is used in many forms (for example `smb_authoring_views.xml:35,50`, `smb_operations_views.xml:22,30,48`, `pos_sales_views.xml:61,75,98,163`).
- No stat buttons (`oe_button_box` / `oe_stat_button`) and no `<chatter/>` anywhere in our views (grep returns nothing).
- No model inherits `mail.thread` or `mail.activity.mixin` (grep over `custom_addons/**/*.py`). `agentic_smb` depends only on `web` (`agentic_smb/__manifest__.py:9`), so today it cannot use chatter without adding a `mail` dependency. `agentic_smb_replenishment` depends on `purchase_stock` (`agentic_smb_replenishment/__manifest__.py:7`), which brings `mail` in transitively (`addons/purchase_stock/__manifest__.py:9` -> `addons/purchase/__manifest__.py:10` -> `addons/account/__manifest__.py:16` -> `addons/portal/__manifest__.py:17-22`, which lists `mail`).

### 1.5 Menus and actions visible today

- Totals: 44 `menuitem` records, 41 `ir.actions.act_window` records, 1 `ir.actions.client` record, 112 `ir.ui.view` records (grep counts over `custom_addons/**/*.xml`).
- Menu structure: 1 app root, 4 submenu headers without action, 39 leaf menus.
  - App root: `agentic_smb_menu_root` "Agentic SMB OS", group `group_smb_user`, no `web_icon` (`custom_addons/agentic_smb/views/agentic_smb_menus.xml:5-6`). No addon has `static/description/icon.png`.
  - Headers: "Agent 제작" (`smb_agent_builder_views.xml:62`), "지식" (`smb_knowledge_views.xml:72`), "공급자 자료·복구" (manager only, `smb_operations_views.xml:54`), "가상 재고 보충" (replenishment manager only, `custom_addons/agentic_smb_replenishment/views/replenishment_views.xml:10`).
  - Root-level leaves: 우리 매장 (`agentic_smb_menus.xml:7`), 승인 요청 (`smb_pack_effect_views.xml:194`), Agent 실행 기록 (`smb_pack_run_views.xml:95`), Agent 실행 예약 (`smb_pack_schedule_views.xml:88`), plus 9 lab-only leaves (`agentic_smb_menus.xml:9-22`, `smb_agent_runtime_views.xml:46`).
  - Under Agent 제작: Agent 정의, 새 Agent 정의 (manager), 자연어 변경 요청 (manager), 실패 재현·개선 (lab), 환경 적용·복귀 (lab), Workflow Studio (replenishment manager) (`smb_agent_builder_views.xml:63-64`, `smb_authoring_views.xml:55`, `smb_improvement_views.xml:28`, `smb_release_target_views.xml:37`, `studio_action.xml:6`).
  - Under 지식: 지식 자료, 자료 등록 (manager) (`smb_knowledge_views.xml:73-74`).
  - Under 공급자 자료·복구: 3 from `agentic_smb` (`smb_operations_views.xml:55-57`) and 6 from `agentic_smb_pos_sales` (POS 주문, 판매 주문 반영 기록, 일 매출 대조, POS 상품과 대응, 상품 대응 이력, 주문·상품 수집 기록; `custom_addons/agentic_smb_pos_sales/views/pos_sales_views.xml:177-182`).
  - Under 가상 재고 보충: 9 leaves (발주 승인 `approval_views.xml:150`; 여러 상품 감시 맡기기, 상시 재고 감시 `monitor_views.xml:231-234`; 재고 목표 맡기기, 진행·입고·결과 `replenishment_views.xml:11-12`; 4 supply menus `supply_views.xml:101-108`).
- Who sees what (derived from the `groups` attributes above): 11 leaves carry `group_smb_lab`, which nobody has by default (`custom_addons/agentic_smb/security/agentic_smb_security.xml:31-35`; tested in `custom_addons/agentic_smb/tests/test_pack_run_ui.py:144-162`). A store manager who is also replenishment manager and not lab sees 28 leaves; a manager without the replenishment role sees 18; a plain store user (`group_smb_user`) sees 6 (우리 매장, Agent 정의, 지식 자료, 승인 요청, Agent 실행 기록, Agent 실행 예약). These counts are computed from the XML, not read from a running database.
- Gap against the target app menus (오늘, 결정함, 대화, 맡긴 일, 매출, 자료, 관리): none of these 7 names exists. Closest existing targets: 결정함 ≈ 승인 요청 + 발주 승인; 맡긴 일 ≈ Agent 정의 / Agent 실행 예약 / 재고 목표 맡기기; 매출 ≈ 일 매출 대조 / POS 주문; 자료 ≈ 지식 자료 / 주문·상품 수집 기록; 관리 ≈ the 공급자 자료·복구 header and the Agent 제작 header. 오늘 and 대화 have no counterpart.

---

## 2. Odoo 20 building blocks for each screen

All paths in this section are under `addons/web/static/src/` unless they start with `addons/` or `odoo/`.

### 2.1 Extension mechanisms available

| Mechanism | Where it is defined | How it is used |
|---|---|---|
| Registries (`registry.category(...)`) | `core/registry.js` | `"actions"` for client actions (example `addons/base_import/static/src/import_action/import_action.js:309`), `"fields"` for field widgets (`views/fields/handle/handle_field.js:27`, `views/fields/statusbar/statusbar_field.js:412`), `"views"` for view types and `js_class` (`views/form/form_view.js:36`, `views/list/list_view.js:34`, `views/kanban/kanban_view.js:35`; `js_class` read at `views/view.js:358-359`), `"form_compilers"` for new form arch tags (`addons/mail/static/src/chatter/web/form_compiler.js:44-52`), `"cogMenu"` (`addons/base_import/static/src/import_records/import_records.js:8,53`). |
| `patch(obj, extension)` | `core/utils/patch.js:71` | Monkey-patches a class prototype; example `patch(FormCompiler.prototype, ...)` at `addons/mail/static/src/chatter/web/form_compiler.js:54`. |
| Subclass + swap component | `addons/im_livechat/static/src/js/im_livechat_chatbot_steps_one2many.js:8-26` | Subclass `ListRenderer`, subclass `X2ManyField` with `static components = {...X2ManyField.components, ListRenderer: MyRenderer}`, register as a new field widget (`:67-72`). |
| Server view inheritance | `ir.ui.view` with `inherit_id` + `xpath` | Already used by us at `custom_addons/agentic_smb_replenishment/views/studio_action.xml:8-20` and `approval_views.xml:118-139`. |

Owl 3 note: Odoo 20 components declare props with `props = useProps({...})` and `t.*` validators (for example `views/fields/handle/handle_field.js:9-11`, `search/layout.js:19-23`), not the Owl 2 `static props`. Code copied from Odoo 17/18 examples needs this translation.

### 2.2 Form view statusbar

- Field widget `statusbar` (`views/fields/statusbar/statusbar_field.js:47-48,400-412`). Supports `many2one` and `selection` (`:400`). `statusbar_visible="a,b,c"` limits the shown states (`:404`, `:315-318`). On small screens all states fold into one dropdown (`:245-247`) and items get `o_arrow_button` styling (`statusbar_field.xml:72`).
- Header buttons are compiled by `FormCompiler.compileHeader` (`views/form/form_compiler.js:446-480`) into `StatusBarButtons` (`views/form/status_bar_buttons/status_bar_buttons.js:6-28`). On small screens the buttons collapse into a button group plus a dropdown (`status_bar_buttons.xml:7-23`).
- Use for: import batch (시험/가져옴/되돌림), workflow record (초안/시험 완료/사용 중), trial-run record. We already use it the same way (`custom_addons/agentic_smb_replenishment/views/approval_views.xml:25-33`).

### 2.3 Stat buttons

- `<div name="button_box">` children compile into the `ButtonBox` component (`views/form/form_compiler.js:53,126-140`; component `views/form/button_box/button_box.js:6-54`). The number of visible buttons depends on screen size, `[0, 0, 7, 4, 5, 8][ui.size]`, and the rest go into a "More" dropdown (`button_box.js:18-37`). On XS/SM the maximum is 0, so on a phone every stat button sits in the dropdown. The button box is hidden inside dialogs (`form_compiler.js:133`).
- The `statinfo` field widget formats the number and label inside a stat button (`views/fields/stat_info/stat_info_field.js:75`).
- Use for: import batch record (rows imported, rows failed, created records).

### 2.4 Notebook

- `<notebook>` compiles through `compileNotebook` (`views/form/form_compiler.js:59,519`) into the `Notebook` component (`core/notebook/notebook.js`). Already used widely in our views (section 1.4).

### 2.5 Chatter

- `<chatter/>` in a form arch is compiled by the `chatter_compiler` registered in `addons/mail/static/src/chatter/web/form_compiler.js:6-30,44-47`. It renders the `Chatter` component with the record's `threadModel`/`threadId` (`:20-21`) and is skipped inside dialogs (`:27`).
- Requirements: the model must inherit `mail.thread` (and `mail.activity.mixin` for activities), and the module must depend on `mail`. Today none of our models do, and `agentic_smb` depends only on `web` (section 1.4).
- "Undo link" in chatter: chatter shows `mail.message` bodies, which are sanitized HTML (section 3.4). A plain link to a record or URL works in a body; an inline control that calls a server method does not exist in chatter by default. The cheapest native equivalent is a header button "되돌리기" on the workflow form plus a chatter message that names the version and links to it.

### 2.6 One2many list with drag handles

- `widget="handle"` on an integer `sequence` field (`views/fields/handle/handle_field.js:14-27`; template `handle_field.xml` renders `o_row_handle ... data-icon="drag_indicator"`).
- `ListRenderer` turns on drag sorting when a handle column exists and the list can resequence (`views/list/list_renderer.js:251,293-310,568-579`); it then calls `list.resequence` / `list.moveRecords` (`:2624-2632`).
- We already have exactly this: `custom_addons/agentic_smb/views/smb_agent_builder_views.xml:10-14`.
- On phones, if the one2many has both an inline `<list>` and an inline `<kanban>`, the kanban one is used (`views/fields/field.js:320-332`; `views/form/form_controller.js:72-75`). Drag handles are a list feature; the kanban sub-view has none.

### 2.7 "Sentence rows with inline typed fields"

No standard widget renders a row as a sentence with inputs between words. What exists:

- `<column>` in a list arch groups several `<field>` nodes in one cell (`views/list/list_arch_parser.js:158-193`; rendering `views/list/list_renderer.xml:345-370`). It accepts only `<field>` children (`list_arch_parser.js:160-173`), and more than one visible field gets `o_stacked_fields`, i.e. stacked vertically (`list_renderer.js:1206-1210`, `list_renderer.scss:518`). Used by sale order lines (`addons/sale/views/sale_order_views.xml:763-777`). It is not a sentence layout.
- The `Field` component (`views/fields/field.js:217-218`) renders any field of a record with any registered widget. A custom row template can put `<Field name="..." record="record"/>` between text pieces, which gives real Odoo inputs (selection, integer, many2one) with Odoo's input styling, as DESIGN.md asks (`DESIGN.md:153`).
- `properties` fields (`views/fields/properties/properties_field.js:1079-1089`) give typed, user-defined parameters (selection, integer, char, many2one, date) without one model column per parameter. They render as label/value pairs in forms and as optional columns in lists, not as a sentence.

Options, from least to most JS (choice in section 7):

1. Standard only: each step is a row in a plain `<list>` with `handle` and a readonly computed `summary` sentence column; the typed inputs are edited in the sub-form dialog that opens on click (`X2ManyFieldDialog`, `views/fields/relational_utils.js:709`, opened by `useOpenX2ManyRecord` `:915`). No JS. The sentence is not editable in place.
2. One custom field widget used as one list column: the step's parameters live in a `json` or `properties` field, and a widget registered in `"fields"` renders the sentence with inline `<select>`/number inputs and writes the value back. The list keeps `handle`, sorting, add and remove. Small JS (one component).
3. Custom list renderer: subclass `ListRenderer` with its own `static recordRowTemplate` (`views/list/list_renderer.js:161-163`; default template `list_renderer.xml:314`) that draws one wide cell with text and `<Field>` components, plus an extra `<tr>` under the selected row for the expanded detail row. Wrap it in an `X2ManyField` subclass as in the chatbot precedent (`addons/im_livechat/static/src/js/im_livechat_chatbot_steps_one2many.js:8-26,67-72`). Medium JS; it depends on `ListRenderer` internals, which change between Odoo versions.

Precedent worth copying: Live Chat chatbot scripts are an ordered list of steps edited in a form (`addons/im_livechat/views/chatbot_script_views.xml:37-38`, widget `chatbot_steps_one2many`). This is the closest native analogue to our workflow step list.

### 2.8 Confirm dialogs ('사용 시작')

- Any button accepts `confirm="..."`, plus `confirm-title`, `confirm-label`, `cancel-label` (`views/utils.js:22-42`). The click handler opens `ConfirmationDialog` with those props before calling the method (`views/view_button/view_button_hook.js:144-163`).
- `ConfirmationDialog` props: `title`, `body`, `confirmLabel` (default "Ok"), `confirmClass` (default `btn-primary`), `cancelLabel` (default "Discard") (`core/confirmation_dialog/confirmation_dialog.js:16-30`). `AlertDialog` extends it (`:84-90`).
- We already use `confirm=` (`custom_addons/agentic_smb/views/smb_agent_builder_views.xml:32`; `smb_pack_schedule_views.xml:24,26`) but never `confirm-title`/`confirm-label`, so the dialog buttons fall back to the defaults "Ok"/"Discard" (translated only if a Korean translation of those terms is loaded). For '사용 시작' set `confirm-title`, `confirm-label="사용 시작"` and `cancel-label="취소"`.
- If the dialog must show record data (what changes, which version), a wizard form with `target="new"` and a `<footer>` is the native alternative; we have this pattern (`approval_views.xml:84-117`).

### 2.9 Kanban cards (decision inbox, expired card)

- Kanban cards use a `<t t-name="card">` template (`views/card/card_arch_parser.js:6,17-18`; kanban reuses the card parser at `views/kanban/kanban_arch_parser.js:4,9`). Buttons with `type="object"` work inside cards. Native example with approve/refuse buttons on a card: `addons/hr_holidays/views/hr_leave_views.xml:139,225-235`.
- Window actions open the `mobile_view_mode` view first on small screens, default `kanban` (`odoo/addons/base/models/ir_actions.py:303`; applied at `webclient/actions/action_plugin.js:1307`). So an action with `view_mode="list,kanban,form"` shows cards on a phone and the table on a PC with no JS.

### 2.10 Mobile behaviour summary

- "Small" means a width up to 767px (`core/ui/ui_utils.js:11-18,47-49`).
- Forms: statusbar folds to a dropdown, header buttons collapse, stat buttons all go into "More" (2.2, 2.3). x2many uses the kanban sub-view when one is given (2.6). Kanban is the first view of window actions (2.9).
- The "Import records" cog menu item is hidden on small screens (`addons/base_import/static/src/import_records/import_records.js:41-49`), so Odoo's import is PC-only.

### 2.11 Client action with `Layout` and `ControlPanel`

- `Layout` (`search/layout.js:17-36`, template `search/layout.xml:4-13`) renders `ControlPanel` when `display.controlPanel` is set, then `<main class="o_content">` with the default slot. Slots other than `default` go to the control panel; `control-panel-buttons` is the slot for the main buttons (`layout.xml:5-8`, `layout.js:28-35`).
- `ControlPanel` (`search/control_panel/control_panel.js:31-55`) shows breadcrumbs from `env.config.breadcrumbs` (`:54`) and is styled by `search/control_panel/control_panel.variables.scss`.
- Reference implementation: `ImportAction` (`addons/base_import/static/src/import_action/import_action.js:17-36,144-148`; template `import_action.xml:5-29`): `props = useProps(standardActionServiceProps)` (`webclient/actions/action_plugin.js:101-109`), `env.config.setDisplayName(...)`, `display = { controlPanel: {} }`, buttons in `t-set-slot="control-panel-buttons"`, registered with `registry.category("actions").add("import", ImportAction)`.
- Our Studio client action does not use `Layout` (section 1.2), so it shows neither Odoo breadcrumbs nor the standard control panel.

### 2.12 Building blocks per screen

| Screen | Native building blocks |
|---|---|
| Extended import screen (side panel + mapping table) | Client action reusing `ImportDataSidepanel` / `ImportDataContent` or a subclass of `ImportAction` (section 4); `Layout` + `ControlPanel`. |
| Import test result with error rows | Either base_import's own messages (`addons/base_import/static/src/import_model.js:517-562`) or a list view of a stored "import row" model with `decoration-danger` and `widget="badge"` (pattern of `approval_views.xml:7-15`). |
| Import batch record | Form: header + `statusbar` (2.2), `button_box` with `statinfo` (2.3), `notebook` (2.4), optional `<chatter/>` (2.5). |
| Workflow record | Form: `statusbar`, one2many step list with `handle` (2.6) and a sentence option (2.7), `<chatter/>`, header button with `confirm`/`confirm-label` for '사용 시작' (2.8). |
| Trial-run record | Form: one readonly summary field at the top, one2many lists for step results and proposed quantities, a kanban sub-view or HTML field for decision/question card previews (2.9). |
| 'Start using' confirm | `confirm=` attributes (2.8) or a `target="new"` wizard. |
| Decision inbox card / expired decision card (phone) | Kanban `card` template with `type="object"` buttons and `mobile_view_mode` kanban (2.9); the expired state via `invisible`/`decoration-*` on the same card. |
| Discuss-style chat with the Agent (phone) | Section 3. |

---

## 3. Discuss: Agent as a participant and structured message content

### 3.1 Can the Agent be a Discuss participant? Yes, the OdooBot pattern exists in this tree

- `addons/mail_bot` is present (`depends: ['mail']`, `auto_install: True`, `addons/mail_bot/__manifest__.py:9-10`). OdooBot is the partner `base.partner_root`.
- Starting a direct chat: `discuss.channel._get_or_create_chat([bot_partner_id, user_partner_id])` (`addons/mail/models/discuss/discuss_channel.py:1803-1820`; `channel_type` selection `chat`/`channel`/`group` at `:107-110`). OdooBot does this on the user's first web client load and posts a welcome as itself: `_on_webclient_bootstrap` → `_init_odoobot` → `channel.sudo().message_post(author_id=odoobot_id, ...)` (`addons/mail_bot/models/res_users.py:24-45`).
- Answering: `discuss.channel._message_post_after_hook` calls `mail.bot._apply_logic` (`addons/mail_bot/models/discuss_channel.py:13-15`), which skips the bot's own messages and posts the reply with `author_id=odoobot_id`, `message_type="comment"` (`addons/mail_bot/models/mail_bot.py:14-38`).
- What this means for us: the Agent can be a `res.partner` record of our module that is used as `author_id` (OdooBot posts as a partner under `sudo()`, `mail_bot.py:24,32-38`; whether the Agent partner also needs a `res.users` row is a design choice, not checked here), and our module overrides `_message_post_after_hook` on `discuss.channel` to react when a member writes in a chat that includes the Agent partner. Difference from OdooBot: OdooBot answers synchronously inside the user's request (`mail_bot.py:29-38`). A model call must not run there, so the hook should only record a job and let our existing worker post the reply later with `author_id=<agent partner>`. The reply then reaches open browsers through the normal Discuss bus notification `discuss.channel/new_message` sent by `discuss.channel._notify_thread` (`addons/mail/models/discuss/discuss_channel.py:1375-1385`), with no extra code.
- Dependency cost: `agentic_smb` depends only on `web` (`custom_addons/agentic_smb/__manifest__.py:9`). Using Discuss means adding `mail` (and probably `mail_bot`'s pattern but not its module).

### 3.2 Opening the chat from our '대화' menu

- Discuss is the client action `mail.action_discuss` (record `addons/mail/views/discuss_channel_views.xml:217-219`; component `addons/mail/static/src/core/public_web/discuss_app/client_action.js:108`).
- It opens a given thread from `action.context.active_id` or `action.params.active_id` in the form `"discuss.channel_<id>"` (`client_action.js:43-59`), and also accepts `highlight_message_id` (`client_action.js:93-97`).
- So '대화' can be a server action (Python, no JS) that calls `_get_or_create_chat([agent_partner, user_partner])` and returns `{'type': 'ir.actions.client', 'tag': 'mail.action_discuss', 'params': {'active_id': 'discuss.channel_%d' % channel.id}}`.

### 3.3 Mobile Discuss layout (already native)

- On small screens the Discuss app drops the resizable sidebar and shows the `MessagingMenu` instead (`addons/mail/static/src/core/public_web/discuss_app/discuss_app.xml:5-9`; thread switching on small screens at `discuss_app.js:69-74`). Without an `active_id` on a phone it does not restore the last thread (`client_action.js:49`), so passing `active_id` matters for '대화'.
- Chat windows become full-screen on small screens (`w-100 h-100 o-mobile`, `addons/mail/static/src/core/common/chat_window.js:116-117`) and show fewer header actions (`:70-74`).

### 3.4 Limits of `mail.message.body` for structured content

- `body = fields.Html('Contents', default='', sanitize_style=True)` (`addons/mail/models/mail_message.py:175`). Html field defaults are `sanitize=True`, `sanitize_tags=True`, `sanitize_attributes=True`, `sanitize_form=True` (`odoo/orm/fields_textual.py:609-614`).
- With `sanitize_form=True`, Odoo's cleaner is configured with `'forms': sanitize_form` (`odoo/tools/mail.py:425,436`), and the cleaner library then removes `<form>` and kills `button`, `input`, `select`, `textarea` (`.venv-smb/Lib/site-packages/lxml_html_clean/clean.py:419-421`). With `sanitize_attributes=True`, only whitelisted attributes survive (`odoo/tools/mail.py:68-80,447-453`), so `onclick` and arbitrary `data-*` are dropped.
- Conclusion: buttons, inputs and selects cannot be stored in a message body. Text, lists, tables, bold, and links survive. Links with `o_channel_redirect`, `o_mail_redirect` or `o_message_redirect` classes get special handling in Discuss (`addons/mail/static/src/core/common/store_service.js:440-475`); a normal `<a href>` link is kept, because `href` is in the safe attribute set the sanitizer starts from (`odoo/tools/mail.py:68`, `defs.safe_attrs`), and it navigates like any link.

### 3.5 Rendering structured blocks: the native precedents

Two Odoo features already attach structured, clickable content to a message without putting HTML controls in the body.

1. Polls (core `mail`): a `mail.poll` record linked to the message (`addons/mail/models/mail_poll.py:7-19`, fields `start_message_id`, `option_ids`, `poll_question`), rendered by the `Poll` / `PollResult` components inside `mail.Message` (`addons/mail/static/src/core/common/message.xml:110-111`; imports `message.js:12-13,74-75`), with an "End Poll" message action (`message_actions.js:215-222`).
2. Live Chat chatbot quick replies (`im_livechat`): the full chain we need.
   - Server side model linked 1:1 to `mail.message`: `chatbot.message` with `mail_message_id`, `script_step_id`, `user_script_answer_id` (`addons/im_livechat/models/chatbot_message.py:8-38`).
   - Sent to the browser with the message: `mail.message._store_message_fields` override adds `chatbotStep` data (`addons/im_livechat/models/mail_message.py:10-46`), using the `Store` helper (`addons/mail/tools/discuss.py:195,860-889`; base hook `addons/mail/models/mail_message.py:1184`).
   - Client model field: `patch(Message.prototype, { setup() { this.chatbotStep = fields.One("ChatbotStep", ...) } })` (`addons/im_livechat/static/src/core/common/message_model_patch.js:7-31`) on `@mail/core/common/message_model` (`addons/mail/static/src/core/common/message_model.js:40`).
   - Template: `t-inherit="mail.Message" t-inherit-mode="extension"` with an `xpath` after `o-mail-Message-textContent` that renders one `btn btn-outline-primary w-100` per answer (`addons/im_livechat/static/src/embed/common/message_patch.xml:3-16`; anchor in `addons/mail/static/src/core/common/message.xml:56`).
   - Click: a patched `Message` component posts the answer as a normal message with extra data, `thread.post(answer.name, {}, { selected_answer_id })` (`addons/im_livechat/static/src/embed/common/message_patch.js:8-25`; `post` at `addons/mail/static/src/core/common/thread_model.js:804`), and the server controller reads the extra key (`addons/im_livechat/controllers/thread.py:7-12`).
   - Caveat: this chatbot template lives in the visitor bundle `im_livechat.assets_embed_core` (`addons/im_livechat/__manifest__.py:108-110`), not in `web.assets_backend`. The pattern is reusable in the backend, but the files themselves are not loaded there.

### 3.6 What our Agent blocks would need (mapping to the precedent)

| Block in the design | Native piece | Custom piece |
|---|---|---|
| Plain Agent text | `message_post(author_id=agent_partner, body=...)` | none |
| Step list (read-only) | HTML `<ol>`/`<table>` in the body (allowed by the sanitizer, 3.4) | none |
| Link "열어 보기" to a draft/workflow | `<a href="/odoo/...">` in the body | none |
| Quick-reply buttons | chatbot pattern (3.5.2) | side model linked to `mail.message`, `_store_message_fields` override, one template extension, one `Message` patch |
| Primary/secondary action buttons (approve, start using) | same as quick replies, but the click calls a server method through `orm`/a route instead of posting text | same files as above |
| Inline answer input inside a message | none (the composer is the normal input) | a small Owl component inside the block; or reuse the composer and send `selected_answer_id`-style extra data |

### 3.7 Message actions

- Per-message actions (reaction, reply, edit, delete, copy link, end poll, ...) are a registry: `registry.category("mail.message/actions")` with `registerMessageAction(id, definition)` (`addons/mail/static/src/core/common/message_actions.js:19,37-39,41-222`). This is suitable for a secondary command on an Agent message (for example "근거 보기"), but the actions are shown in the message hover/overflow menu, not as visible primary buttons, so they do not replace quick-reply buttons.

---

## 4. Odoo's import action and how to extend it

All paths in this section are under `addons/base_import/` unless stated otherwise.

### 4.1 Component tree

```
ImportAction  (static/src/import_action/import_action.js:17-309, template "ImportAction" import_action.xml:3-79,
               registered as client action tag "import" at :309, path "import" at :28)
├─ Layout  (from @web/search/layout; control panel buttons Test / Import / Resume / Upload in slot
│           "control-panel-buttons", import_action.xml:6-29)
├─ FileInput  (@web/core/file_input; upload route /base_import/set_file, import_action.js:154-156)
├─ ImportDataSidepanel  (static/src/import_data_sidepanel/import_data_sidepanel.js:7-79, template :3-144,
│   width 262px in import_data_sidepanel.scss)   sheet, batch size (debug only), formatting options,
│   attachments, help templates (import_data_sidepanel.xml:7,25,36,76,134)
│   └─ CheckBox, DocumentationLink
├─ ImportDataContent  (static/src/import_data_content/import_data_content.js:8-118, template :3-115)
│   mapping table "File Column | Odoo Field | (Language) | comments/errors" (import_data_content.xml:33-113)
│   ├─ SelectMenu  (field picker per column, :63-89)
│   ├─ ImportDataColumnError  (static/src/import_data_column_error/import_data_column_error.js)
│   └─ ImportDataOptions  (static/src/import_data_options/import_data_options.js)
├─ ImportDataProgress  (block component for batched imports, import_action.js:238-249)
└─ model: useImportModel() -> proxy(new BaseImportModel(...))  (static/src/import_model.js:83,929-932)
```

- The `ImportRecords` cog-menu item opens the action with `{type: "ir.actions.client", tag: "import", params: {active_model, context}}` (`static/src/import_records/import_records.js:28-35`), only on list/kanban/grid views with `import` and `create` allowed and never on small screens (`:41-49`).
- `BaseImportModel` drives the server calls: `init` creates a `base_import.import` record and loads templates (`import_model.js:238-246`), `updateData` calls `parse_preview` (`:327-346`), `executeImport` loops over batches (`:256-325`) and `_callImport` calls `base_import.import.execute_import(..., dryrun)` with the action context (`:498-516`). Errors are grouped per column, else shown as "Error at row N" messages (`:517-562`).
- Server: `base_import.import` is a `TransientModel` (`models/base_import.py:130,177`). `execute_import(fields, columns, options, dryrun=False)` runs `model.load()` inside a savepoint that is rolled back when `dryrun` is true (`models/base_import.py:1534-1594`), and after a successful real import it stores column-to-field choices in `base_import.mapping` (`models/base_import.py:97-115`, write at about `:1597-1600`). So Test vs Import, row errors and remembered mappings are already native.

### 4.2 Extension options

| Option | How | Pros | Cons |
|---|---|---|---|
| A. Server only | Open the standard action with our own context key (`params.context`, read at `import_action.js:39` and forwarded at `import_model.js:500-505`) and `_inherit = 'base_import.import'` to override `execute_import`: after `super()` with `dryrun=False`, create our import batch record with the returned `ids` and messages. | No JS. The import screen stays 100% Odoo. The batch record (form with statusbar 시험/가져옴/되돌림, stat buttons) and "되돌림" (unlink the stored ids) are plain Python and XML. | No extra side panel or extra table columns on the import screen itself. |
| B. Template extension + small patch | `t-inherit="ImportAction"` / `"ImportDataContent"` / `"ImportDataSidepanel"` with `xpath`, plus `patch(ImportAction.prototype, ...)` for new getters. Guard every change with our context key so other imports are unchanged. | Reuses all components and the model; small JS. | The patch applies to every import in the database; template names are global and unnamespaced (`ImportAction`, `ImportDataContent`), so an upstream template change breaks the xpath. |
| C. Subclass under a new tag | `class SmbImportAction extends ImportAction` with its own template that places `ImportDataSidepanel`/`ImportDataContent` plus our panel, registered as e.g. `registry.category("actions").add("agentic_smb.import", SmbImportAction)`. | Other imports untouched; reuses the model and sub-components; our menu "자료" can open it directly. | Medium JS; we own a copy of the outer template; must follow `ImportAction` changes (props, `onWillStart` logic `import_action.js:97-121`). |
| D. Own client action from scratch | `Layout` + `FileInput` + our own table, calling `base_import.import` RPCs ourselves. | Full control. | Large JS; duplicates `BaseImportModel` (932 lines). |

Notes:
- The import screen is hidden on phones by Odoo (`import_records.js:44`), which matches our design (import screens are PC screens).
- Existing hoot tests for this screen (`static/tests/import_action.test.js:332-1134`, about 20 tests) show how to mock `parse_preview`/`execute_import` when testing options B or C.

---

## 5. Brand variables and menus/app icons

### 5.1 The bundle and how it is compiled

- `web._assets_primary_variables` = `web/static/src/scss/primary_variables.scss` followed by every `web/static/src/**/*.variables.scss` (`addons/web/__manifest__.py:367-370`).
- It is included into `web._assets_helpers` (`addons/web/__manifest__.py:382`), which is included by `web.assets_backend` (`:47`), `web.assets_backend_lazy` (`:128`) and `web.assets_frontend` (`:166`); `web.report_assets_common` includes the primary variables and the helpers too (`:249,253`). A brand change therefore also reaches portal/website pages and PDF reports.
- All SCSS files of one bundle are joined into one source and compiled once (`odoo/addons/base/models/assetsbundle.py:619-624`). So SCSS variable rules apply across files in bundle order.

### 5.2 The brand variables are all `!default`

- `addons/web/static/src/scss/primary_variables.scss:104` `$o-community-color: #71639e !default;`
- `:108` `$o-brand-odoo: $o-community-color !default;`, `:109` `$o-brand-primary: $o-community-color !default;`
- `:114` `$o-action: $o-brand-primary !default;`
- Values derived right away from them: `$o-main-link-color` (`:160`), `$o-component-active-bg` / `-border` (`:170-171`), the `action` entries of color maps (`:185,190`), `$o-input-border-required` (`:211`), and the primary button map (`:272-287`). The navbar background is `$o-navbar-background: $o-brand-odoo !default;` in `addons/web/static/src/webclient/navbar/navbar.variables.scss:7`, which is loaded after `primary_variables.scss` by the glob above.
- No `*.dark.scss` file under `addons/web/static/src` redefines these brand variables (grep returns nothing), so the dark bundle (`addons/web/__manifest__.py:334-336`) keeps the same brand color.

### 5.3 Exact mechanism for our module

Because a `!default` assignment only takes effect when the variable is not yet set, and the derived values above are computed when web's file is read, our file has to be placed BEFORE web's file, not appended:

```python
'assets': {
    'web._assets_primary_variables': [
        ('prepend', 'agentic_smb/static/src/scss/primary_variables.scss'),
    ],
}
```

with, for example, `$o-community-color: #xxxxxx;` in that file. `$o-brand-odoo`, `$o-brand-primary` and `$o-action` then follow it automatically through `primary_variables.scss:108-114`. Set `$o-brand-primary` or `$o-action` separately only if the button color must differ from the navbar color. The prepended file cannot use other Odoo variables (`$o-gray-*` and so on are not defined yet), so it holds literal values only.

- The `prepend` directive (and `before` with a target file) is supported by the asset system (`odoo/addons/base/models/ir_asset.py:18,20,224-228`). `('before', 'web/static/src/scss/primary_variables.scss', <our file>)` is an equivalent, more explicit form.
- In-tree example of `prepend` used to override `!default` values of web: `website` prepends its file to `web._assets_secondary_variables` (`addons/website/__manifest__.py:379-381`).
- In-tree examples of appending to `web._assets_primary_variables`: `account` (`addons/account/__manifest__.py:99-101`), `hr` (`addons/hr/__manifest__.py:64-66`), `mail` (`addons/mail/__manifest__.py:181-183`), `portal` (`addons/portal/__manifest__.py:37-39`), `website` (`addons/website/__manifest__.py:372-378`), `website_sale` (`addons/website_sale/__manifest__.py:154`). These files add new module variables, for example `$o-mail-Avatar-size: 32px !default;` (`addons/mail/static/src/core/common/primary_variables.scss:1`) and `$o-hr-org-chart-entry-pic-size: 46px;` (`addons/hr/static/src/scss/variables.scss:1`). None of them overrides a web brand variable, so appending is the right pattern for new variables but not for the brand override.
- Judgment, not tested: a file appended after web's (as DESIGN.md:111 literally reads, "변수 파일을 더해") would change `$o-community-color` for later rules but leave the navbar, links and primary buttons at `#71639e`, because those were derived earlier. DESIGN.md should say "prepend". This should be confirmed once by compiling the bundle after the change.
- Our addons currently have no `static/src/scss` and no primary-variables entry (section 1.1). The Studio SCSS hard-codes `#2563eb` (`custom_addons/agentic_smb_replenishment/static/src/studio/studio.scss:5`) and would not follow the brand change until it uses `$o-action`.

### 5.4 Menus and app icons

- A root `menuitem` (no `parent`) is an app. Its icon comes from `web_icon`, either `"module,path/to/icon.png"` (image, read into `web_icon_data`) or `"icon_class,color,background_color"` (a built icon) (`odoo/addons/base/models/ir_ui_menu.py:34,41,159-172`; client side `addons/web/static/src/webclient/menus/menu_helpers.js:44-55`). Without either, the client shows `/web/static/img/default_icon_app.png` (`menu_helpers.js:53`). Native examples: `addons/mail/views/mail_menus.xml:6`, `addons/stock/views/stock_menu_views.xml:5`, `addons/purchase/views/purchase_views.xml:8`.
- Our only app root, "Agentic SMB OS", has no `web_icon` (`custom_addons/agentic_smb/views/agentic_smb_menus.xml:5-6`), so it shows the default icon today.
- First-level children of the app appear as the navbar section menus on desktop (`o_menu_sections`, `addons/web/static/src/webclient/navbar/navbar.xml:142-143`) and in the burger sidebar on phones (`navbar.xml:69-72,98-120`, listing `currentAppSections`).
- So the 7 menus (오늘, 결정함, 대화, 맡긴 일, 매출, 자료, 관리) map to one root app plus 7 first-level `menuitem`s, each with an action (window action, client action, or a server action that returns one, for '대화' see 3.2). The existing 39 leaves can be re-parented under 관리 or 자료 by changing `parent` in XML only; no JS.

---

## 6. Front-end testing in this repo and Odoo 20

### 6.1 What Odoo 20 provides

| Kind | Where | How it runs |
|---|---|---|
| Hoot unit tests (replaces QUnit) | library `addons/web/static/lib/hoot`, `hoot-dom`; test files go into the `web.assets_unit_tests` bundle (`addons/web/__manifest__.py:459-464`; setup bundle `:422-452`, which includes `web.assets_backend` at `:440-441`) | In a browser at `/web/tests`; run from Python by `WebSuite.test_unit_desktop` (`addons/web/tests/test_js.py:192-201`) and `MobileWebSuite.test_unit_mobile` with `browser_size = '375x667'`, `touch_enabled = True`, `preset=mobile` (`test_js.py:204-217`). Both are `CrossModule`, so they pick up tests of any installed module that adds files to `web.assets_unit_tests`. |
| Example hoot tests for a screen we want to reuse | `addons/base_import/static/tests/import_action.test.js:1-32,332-1134` (declared at `addons/base_import/__manifest__.py:37-39`) | Mock server calls, render `ImportAction`, assert DOM. |
| Tours | registry `web_tour.tours` (`addons/web_tour/static/src/tour_plugin.js:59`); tour files go into `web.assets_tests` (`addons/web/__manifest__.py:412-415`) | `HttpCase.start_tour(url, name, login=...)` (`odoo/tests/common.py:2985`). Native example close to our step list: `addons/im_livechat/static/tests/tours/im_livechat_chatbot_steps_sequence_tour.js`, run by `addons/im_livechat/tests/test_chatbot_form_ui.py:11-13`. |
| Raw browser JS | `HttpCase.browser_js(...)` (`odoo/tests/common.py:2881`) with a headless Chrome found by `ChromeBrowser` (`odoo/tests/common.py:1581,1719`; Windows paths at `:2506-2508`) | Used by the hoot suites above. |
| Server-side view tests | `model.get_views([...])` and checks on the returned arch | No browser. |

### 6.2 What our addons use today

- No front-end test at all: no file in `web.assets_unit_tests` or `web.assets_tests`, no tour, no `start_tour`, no `browser_js` (grep over `custom_addons` for `assets_unit_tests`, `web_tour`, `start_tour`, `browser_js`, `@odoo/hoot` returns nothing). The Studio client action (813 lines of JS, section 1.2) has no JS test; `custom_addons/agentic_smb_replenishment/tests/test_studio.py` tests only the server methods it calls (for example `:80-368`).
- Screen tests are server-side view tests: `custom_addons/agentic_smb/tests/test_pack_effect_ui.py:21-40` (calls `get_views` and regex-matches header buttons in the arch) and `custom_addons/agentic_smb/tests/test_pack_run_ui.py:35-58,124-162` (views open, no buttons, menu visibility per group).
- HTTP tests use `SmbHttpCase(HttpCase)` only for `url_open` with a retry wrapper (`custom_addons/agentic_smb/tests/http_case.py:16-29`), not for browser runs.

### 6.3 The owner approval browser check tooling

- `docs/implementation/agentic-smb-os/owner-approval/check.py` (143 lines) is not a browser test. Its docstring says it prepares a scratch copy of `smb_os_test` with users and four pending requests, prints the command to serve Odoo on port 8071, simulates other people's actions, and prints the database state so a person can compare the screen with the records (`check.py:1-15`; constants `:34-44`). Helpers `shell_setup.py` (78 lines) and `shell_act.py` (35 lines) run inside `odoo-bin shell` (`check.py:57-60`).
- The plan says the browser check was done by hand in the in-app browser, once, and that no repeatable Odoo tour was built (`docs/plans/PLAN_owner-approval-screen.md:81,254,290`). It also records that the first real-browser look found 6 screen problems that view tests had missed, and that the narrow (phone) layout was never looked at (`PLAN_owner-approval-screen.md:264,272,312,322`).
- Project memory adds two limits for this repo: when the desktop app's Browser pane is hidden, Odoo's web client renders an empty page, so screens were checked through the same RPC calls instead of clicks (`C:\Users\aquap\.claude\projects\C--Users-aquap-Desktop-odoo\memory\in-app-browser-hidden-pane.md:11-19`), and customer databases have no Korean language pack installed, so Odoo's own UI strings stay in English while our Korean labels are source strings (`...\memory\smb-os-test-environment.md:46`). The second point affects every native element we reuse (the stat button "More" dropdown, `ConfirmationDialog` default "Ok"/"Discard", import screen "Test"/"Import"/"Upload", Discuss labels).

### 6.4 Consequence for the 10 screens

- Standard view XML screens can keep the current server-side view tests (cheap, no browser) plus one manual or tour check per screen.
- Any custom JS (sentence-row widget, chat blocks, import extension) has no test harness in our addons yet. The cheapest reliable harness is a hoot test file added to `web.assets_unit_tests` from our manifest; it runs headless through `test_js.py` in both desktop and mobile presets and does not need the in-app Browser pane. Whether a Chrome binary is available to `browser_js` on this Windows machine and in the Docker image was not checked.

---

## 7. Recommendation (judgment)

Everything in this section is judgment built on the facts in sections 1-6. Size categories for custom JS (Owl component code plus its XML template, excluding SCSS and Python): none = 0 lines; small = up to about 200; medium = about 200-600; large = more than 600 (the current Studio is 813 + 136 lines, section 1.2).

### 7.1 Per screen

| # | Screen | Build approach | Custom JS | Main risks |
|---|---|---|---|---|
| 1 | Extended import screen (side panel + mapping table) | Step 1: open Odoo's own import action from our '자료' menu with our context key, and override `base_import.import.execute_import` in Python (option A, 4.2). The native side panel and mapping table already exist (4.1). Step 2, only if the design's extra panel content is required: subclass `ImportAction` under our own action tag and reuse `ImportDataSidepanel`/`ImportDataContent` (option C). Do not patch the global `ImportAction` (option B). | none (step 1); medium (step 2) | Option C follows base_import internals that change between versions (unnamespaced templates, 932-line model). Import is PC-only in Odoo (2.10), which matches our design. Native labels are English without a Korean pack (6.3). |
| 2 | Import test result with error rows | Record the dry-run result in our own batch model inside the `execute_import` override (write after `super()` returns, because the dry-run savepoint is already closed then, `addons/base_import/models/base_import.py:1561,1590-1594`), and show it as a list with `decoration-danger` and badges. | none | Error texts come from `model.load()` in English unless translated. |
| 3 | Import batch record | Standard form: header + `statusbar` (시험/가져옴/되돌림), `button_box` with `statinfo`, `notebook`, `<chatter/>`. '되돌림' is a server method that removes or archives the stored record ids. | none | Needs `mail` dependency for chatter. Removing imported records can fail when other documents already use them; the method must say what it could not undo. On phones every stat button goes into "More" (2.3). |
| 4 | Workflow record | Standard form with `statusbar` (초안/시험 완료/사용 중) and `<chatter/>`. Step list: one2many `<list>` with `handle` plus ONE custom field widget column that renders the sentence with inline inputs (option 2, 2.7). Expanded detail: the standard sub-form dialog on row click, not an inline expanded row. 'Undo' as a header button plus a chatter message that links to the version (2.5). Move to a custom `ListRenderer` (option 3) only if the inline expanded row is a firm requirement. | small (option 2); medium (option 3) | Option 3 depends on `ListRenderer` internals (2703 lines). Drag handles exist only in the list sub-view; on phones the kanban sub-view has none (2.6), so step reordering is PC-only. |
| 5 | Trial-run record | Standard read-only form: one summary field at the top, one2many lists for step results and proposed quantities, and the decision/question card previews as a one2many with a kanban sub-view that reuses the decision card template of screen 8. | none | Card template duplicated between the inbox and the preview unless both read the same model. |
| 6 | 'Start using' confirm dialog | `confirm`, `confirm-title`, `confirm-label="사용 시작"`, `cancel-label` on the header button (2.8). If the dialog must list what changes, a `target="new"` wizard with a `<footer>` (pattern `approval_views.xml:84-117`). | none | Without the attributes the dialog shows "Ok"/"Discard" in English (2.8, 6.3). |
| 7 | Chat thread with the Agent (phone) | Discuss as is: an Agent partner, `_get_or_create_chat`, a '대화' server action that opens `mail.action_discuss` with `active_id` (3.1-3.3), and `_message_post_after_hook` that only queues work for our worker. Step lists and "열어 보기" links go in the HTML body (3.4). Quick-reply, primary/secondary buttons and the inline answer input follow the Live Chat chatbot pattern: a side model linked to `mail.message`, a `_store_message_fields` override, one `Message` model patch, one `mail.Message` template extension, one `Message` component patch (3.5-3.6). Ship text + links first; add buttons second. | none (text, lists, links); medium (buttons and inline input) | `mail` client code is the most version-sensitive part of Odoo (Owl 3 alpha, store `fields.One` API, template xpath anchors such as `o-mail-Message-textContent`). Message bodies cannot carry buttons (3.4). A model call inside the post hook would block the user's request (3.1). |
| 8 | Decision inbox card (phone) | Kanban view of the decision model with a `card` template: question as a large field, amount lines, a computed deadline sentence (including what happens after the deadline, `DESIGN.md:159`), and `type="object"` buttons 승인/거절/나중에; action with `view_mode` list,kanban,form so phones open cards first (2.9). Native precedent `addons/hr_holidays/views/hr_leave_views.xml:139,225-235`; our list/form/wizard precedent `approval_views.xml`. | none | Touch target height of 44px (`DESIGN.md:139`) needs a small SCSS rule if Bootstrap `btn` sizes are smaller. |
| 9 | Expired decision card (phone) | The same kanban card with blocks shown by `invisible="status != 'expired'"` and muted styling; no separate view. | none | None beyond screen 8. |
| 10 | (shell) App menus and brand | One root app with 7 first-level `menuitem`s (오늘, 결정함, 대화, 맡긴 일, 매출, 자료, 관리), existing 39 leaves re-parented (5.4); a `web_icon`; one SCSS file PREPENDED to `web._assets_primary_variables` (5.3). '오늘' can start as a window action (kanban of today's items); a client action with `Layout` is needed only if it mixes several models on one page. | none (menus, brand); medium if '오늘' becomes a client action | Appending the variables file instead of prepending leaves navbar and buttons at the default color (5.3). The brand also changes portal pages and PDF reports (5.1). |

Count: the brief lists 9 distinct screens (6 PC, 3 phone) and calls them 10; row 10 above is the menu and brand shell. 7 of the 9 screens need no custom JS in their first version (1 at step 1, 2, 3, 5, 6, 8, 9). Screen 4 needs a small widget. Screen 7 needs medium JS for its buttons and inline input, and screen 1 needs medium JS only if the extra side-panel content is required.

### 7.2 Order that keeps custom code smallest

1. XML and Python only: menus, brand file, decision kanban (screens 8, 9), import via the native action with the `execute_import` override and the batch model (screens 1 step 1, 2, 3), trial-run form (5), confirm attributes (6), Discuss chat with text and links (7, first half). This also adds the `mail` dependency.
2. Small JS: the step sentence field widget (screen 4), with a hoot test in `web.assets_unit_tests` (6.4).
3. Medium JS, only after users have seen step 1: chat quick replies and buttons (screen 7), then the import side panel subclass (screen 1 step 2) if the native panel is not enough.
4. Workflow Studio stays the advanced view; when it is next changed, wrap it in `Layout`/`ControlPanel` (2.11) and replace the hard-coded colors with variables (`DESIGN.md:179-185`), so it follows the brand file.

### 7.3 Cross-cutting risks

- Upgrade exposure grows with this order: XML views < registered field widget or client action < `patch()` of Odoo classes or templates. Odoo 20 here runs Owl `3.0.0-alpha.50` (`addons/web/static/lib/owl/owl.js:1808`), so even registered components may need changes on the next Odoo update. Prefer registry entries (`fields`, `actions`) over `patch`, and keep every patch behind a context key or a model check.
- Language: customer databases have no Korean pack (6.3), so the native parts we reuse (dialog buttons, "More", import labels, Discuss labels) appear in English next to our Korean labels. Installing `ko_KR` in the customer template, or setting labels explicitly where an attribute exists, should be decided before screens are reviewed with users.
- Hidden Browser pane: with the pane hidden the web client renders nothing, so click-based checks fail (6.3). Standard-view screens can be checked by `get_views`/RPC tests as today; custom JS should be checked by headless hoot tests (desktop and mobile presets) that do not depend on the pane. At least one visible-pane or tour check per screen is still needed for layout problems, which the owner approval work showed tests do not catch (`docs/plans/PLAN_owner-approval-screen.md:312`).
- Data rules carried by native widgets: `statusbar` needs a `selection` or `many2one` state field (2.2); `handle` needs an integer sequence (2.6); chatter needs `mail.thread` (2.5); kanban card buttons need object methods with the same server checks as the approval wizards. These are server-side model changes the UI plan depends on.
