/** @odoo-module **/
import { Component, onMounted, onPatched, onWillPatch, onWillStart, onWillUnmount, proxy, signal, t, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const MODEL = "smb.agent.definition";
const AUTHORING_MAX_REQUEST = 1600;
const WIDTH = 224;
const HEIGHT = 116;
const PORTS = { start: "next", read: "success", agent: "proposed", action: "result", verify: "checked" };
const LABELS = { start: "시작", read: "업무 조회", agent: "Agent 판단", action: "재고 처리", verify: "결과 확인", end: "종료", condition: "조건 분기", wait: "대기·재확인", loop: "반복" };
const ICONS = { start: "play", read: "database", agent: "sparkles", action: "bolt", verify: "check-circle", end: "flag", condition: "branch", wait: "clock", loop: "undo" };
const PREDICATES = {
    stock_shortage: { label: "재고 조건", help: "가용 재고가 목표보다 적거나 미입고 발주가 남으면 보충·입고 확인 경로로 갑니다.", ports: [{ key: "shortage", label: "보충·입고 확인 필요" }, { key: "sufficient", label: "목표 충족" }] },
    purchase_budget: { label: "발주 예산 조건", help: "새 발주 필요 수량 × 등록 단가를 현재 발주 허용액과 비교합니다.", ports: [{ key: "within", label: "허용액 이내" }, { key: "exceeded", label: "허용액 초과" }] },
    delivery_waiting: { label: "도착 조건", help: "위임·기한이 유효하고 미입고 잔량이 있으나 새 도착 증거가 없으면 기다립니다.", ports: [{ key: "waiting", label: "도착 대기" }, { key: "ready", label: "판단 가능" }] },
};
const WAIT_PORTS = [{ key: "done", label: "업무 종료" }, { key: "recheck", label: "다음 시각에 재확인" }, { key: "exhausted", label: "자동 재확인 상한" }];
const CASE_LABELS = { replenishment: "부족 재고 보충", sufficient: "재고 충분", over_budget: "발주 허용액 초과" };
const ICON_PATHS = {
    cubes: "M12 2 3 7v10l9 5 9-5V7L12 2Zm0 0v10m-9-5 9 5 9-5M12 12v10",
    play: "m8 5 11 7-11 7V5Z", grid: "M3 3h7v7H3V3Zm11 0h7v7h-7V3ZM3 14h7v7H3v-7Zm11 0h7v7h-7v-7Z",
    save: "M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h12l4 4v12a2 2 0 0 1-2 2ZM7 3v6h10V3M7 21v-8h10v8",
    upload: "M12 16V3m-5 5 5-5 5 5M3 16v4a1 1 0 0 0 1 1h16a1 1 0 0 0 1-1v-4",
    sliders: "M4 3v5m0 4v9M12 3v9m0 4v5M20 3v2m0 4v12M1 8h6m2 8h6m2-11h6",
    alert: "M12 8v5m0 3h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
    close: "m6 6 12 12M6 18 18 6", loader: "M21 12a9 9 0 1 1-9-9",
    plus: "M12 5v14M5 12h14", minus: "M5 12h14", search: "M21 21l-5-5m2-6a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z",
    flow: "M3 6h4c5 0 5 12 10 12h4M3 18h4c5 0 5-12 10-12h4m-4-4 4 4-4 4m0 4 4 4-4 4",
    undo: "M3 10h11a6 6 0 0 1 0 12M3 10l6-6m-6 6 6 6",
    database: "M21 6c0 2-4 3-9 3S3 8 3 6s4-3 9-3 9 1 9 3Zm0 0v12c0 2-4 3-9 3s-9-1-9-3V6m0 6c0 2 4 3 9 3s9-1 9-3",
    sparkles: "m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Zm7-1v4m-2-2h4",
    bolt: "m13 2-9 12h7l-1 8 10-13h-7l1-7Z", flag: "M4 22V3m0 0c6-4 10 4 16 0v12c-6 4-10-4-16 0",
    "check-circle": "m7 12 3 3 7-7M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
    expand: "M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6",
    list: "M7 5h14M7 12h14M7 19h14M3 5h.01M3 12h.01M3 19h.01",
    trash: "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
    arrow: "M3 12h18m-6-6 6 6-6 6", link: "m9 15 6-6m-7 8-1 1a4 4 0 0 1-6-6l4-4a4 4 0 0 1 6 0m2-1 1-1a4 4 0 0 1 6 6l-4 4a4 4 0 0 1-6 0",
    unlink: "m3 3 18 18M8 16l-1 1a4 4 0 0 1-6-6l3-3m12 0 1-1a4 4 0 0 1 6 6l-3 3M3 21l3-3M18 6l3-3",
    flask: "M9 3h6m-5 0v7L4 20a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1l-6-10V3M7 15h10",
    branch: "M6 3v12a4 4 0 0 0 4 4h8M6 9h8a4 4 0 0 0 4-4V3M4 3h4M16 3h4m-2 14v4",
    clock: "M12 6v6l4 2M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
    "play-circle": "m10 8 6 4-6 4V8ZM22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z",
};

export class StudioIcon extends Component {
    static template = "agentic_smb_replenishment.StudioIcon";
    props = useProps({ name: t.string(), cssClass: t.string().optional(), label: t.string().optional() });
    get path() { return ICON_PATHS[this.props.name] || ICON_PATHS.cubes; }
}
const DEFAULTS = {
    start: { target_qty: "12", budget_minor: "20000" }, read: { tool_key: "read_replenishment_inventory" },
    agent: { instruction: "현재 재고와 운영 기준을 확인해 목표 재고를 확보하고, 발주와 입고 결과를 검증합니다." },
    action: { tool_key: "apply_replenishment_decision" }, verify: { evaluator: "native_stock_target@1" }, end: {},
    condition: { predicate: "stock_shortage" }, wait: { interval_seconds: 30, max_rechecks: 3 },
};
const ERRORS = {
    draft_revision_conflict: "다른 창에서 초안이 바뀌었습니다. 현재 입력은 유지했습니다. 최신 초안을 불러온 뒤 변경 내용을 확인해 주세요.",
    studio_compilation_stale: "초안이 바뀌었습니다. 현재 초안을 저장하고 다시 시험해 주세요.",
    native_evaluation_required: "발주와 입고를 포함한 실제 모델 시험이 완료돼야 게시할 수 있습니다.",
    active_replenishment_exists: "이 상품에는 진행 중인 재고 업무가 있습니다. 현재 업무의 입고·결과를 먼저 확인해 주세요.",
    existing_incoming_not_supported: "이 상품에 이미 예정 입고가 있습니다. 기존 입고가 끝난 환경을 선택해 주세요.",
    studio_worker_unavailable: "이 환경의 실행 서비스가 준비되지 않았습니다. 실행 환경 연결을 확인해 주세요.",
    model_usage_unresolved: "이전 모델 호출의 사용량 확인이 필요합니다. 같은 호출을 다시 실행하지 않습니다.",
};
const clone = (value) => JSON.parse(JSON.stringify(value));
const blank = () => ({ schema_version: 3, workflow_type: "inventory_replenishment", nodes: [], edges: [], layout: {} });

export class InventoryWorkflowStudio extends Component {
    static template = "agentic_smb_replenishment.WorkflowStudio";
    static components = { StudioIcon };
    props = useProps(standardActionServiceProps);
    canvasRef = signal.ref();
    rootRef = signal.ref();

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.state = proxy({
            loading: true, busy: false, busyLabel: "", error: "", doc: null, graph: blank(),
            name: "재고 보충 Agent", storeRef: "", environmentRef: "", dirty: false,
            selectedId: "", selectedEdge: -1, connectFrom: "", connectPort: "", connectTo: "", panel: "settings", drawer: "", mobile: window.innerWidth <= 760,
            panX: 32, panY: 32, zoom: 1, task: null, taskMode: "evaluation",
            arrivalQty: "", arrivalRef: "", paletteFilter: "", undo: [], recovery: null,
            authoring: null, authoringText: "", authoringIntent: "create", authoringMode: "apply_within_scope",
            authoringName: "재고 보충 Agent", authoringNeedsReload: false,
            caseKind: "replenishment",
            catalog: { stores: [], environments: [], definitions: [], palette: [], template: blank() },
        });
        this.intentKeys = new Map();
        this.authoringEpoch = 0;
        this.disposed = false;
        this.onWindowMove = this.onWindowMove.bind(this);
        this.onWindowUp = this.onWindowUp.bind(this);
        this.onKeyDown = this.onKeyDown.bind(this);
        this.onFocusIn = this.onFocusIn.bind(this);
        this.onResize = () => { this.state.mobile = window.innerWidth <= 760; };
        this.onBeforeUnload = (event) => {
            if (this.state.dirty) { event.preventDefault(); event.returnValue = ""; }
        };
        onWillStart(async () => {
            try {
                this.state.catalog = await this.rpc("studio_bootstrap");
                this.state.storeRef = this.state.catalog.stores[0]?.ref || "";
                this.state.graph = clone(this.state.catalog.template || blank());
                this.chooseEnvironment();
                const reference = this.props.action?.params?.definition_ref;
                if (reference) {
                    this.setDocument(await this.rpc("studio_open", { definition_ref: reference }));
                    this.selectDocumentTask(this.state.doc);
                    this.restoreAuthoring(this.state.doc);
                }
            } catch (error) { this.showError(error); }
            this.state.loading = false;
        });
        onMounted(() => {
            window.addEventListener("pointermove", this.onWindowMove);
            window.addEventListener("pointerup", this.onWindowUp);
            window.addEventListener("pointercancel", this.onWindowUp);
            window.addEventListener("keydown", this.onKeyDown);
            window.addEventListener("focusin", this.onFocusIn);
            window.addEventListener("resize", this.onResize);
            window.addEventListener("beforeunload", this.onBeforeUnload);
            this.fitView();
            if (window.innerWidth <= 760 && this.nodes.length) {
                const point = this.position(this.nodes[0]);
                this.state.zoom = 0.85; this.state.panX = 30 - point.x * 0.85; this.state.panY = 60 - point.y * 0.85;
            }
            this.syncDrawerFocus();
        });
        onWillPatch(() => {
            if (this.drawerOpen && !this.activeDrawer) { this.drawerReturnFocus = document.activeElement; }
        });
        onPatched(() => this.syncDrawerFocus());
        onWillUnmount(() => {
            this.disposed = true;
            clearTimeout(this.pollTimer);
            clearTimeout(this.authoringTimer);
            window.removeEventListener("pointermove", this.onWindowMove);
            window.removeEventListener("pointerup", this.onWindowUp);
            window.removeEventListener("pointercancel", this.onWindowUp);
            window.removeEventListener("keydown", this.onKeyDown);
            window.removeEventListener("focusin", this.onFocusIn);
            window.removeEventListener("resize", this.onResize);
            window.removeEventListener("beforeunload", this.onBeforeUnload);
        });
    }

    rpc(method, values = {}) { return this.orm.call(MODEL, method, [], values); }
    key(action, values) {
        const body = JSON.stringify(values);
        const previous = this.intentKeys.get(action);
        if (previous?.body === body) { return previous.key; }
        const key = crypto.randomUUID();
        this.intentKeys.set(action, { body, key });
        return key;
    }
    async mutate(action, method, values) {
        const result = await this.rpc(method, { ...values, key: this.key(action, values) });
        this.intentKeys.delete(action);
        return result;
    }
    showError(error) {
        const message = error?.data?.message || error?.message || String(error);
        this.state.error = ERRORS[message] || (message.match(/^[a-z][a-z0-9_.:]*$/) ? `작업을 마치지 못했습니다 (${message}). 입력을 확인하거나 다시 시도해 주세요.` : message);
    }
    async busy(label, operation) {
        if (this.state.busy) { return; }
        this.state.busy = true;
        this.state.busyLabel = label;
        this.state.error = "";
        try { return await operation(); } catch (error) { this.showError(error); }
        finally { this.state.busy = false; this.state.busyLabel = ""; }
    }
    get nodes() { return this.state.graph.nodes || []; }
    get selectedNode() { return this.nodes.find((node) => node.id === this.state.selectedId); }
    get environments() { return this.state.catalog.environments.filter((item) => item.store_ref === this.state.storeRef); }
    get environment() { return this.environments.find((item) => item.ref === this.state.environmentRef); }
    get palette() {
        if (this.isExpressionWorkflow && this.state.catalog.expression_palette?.length) {
            const query = (this.state.paletteFilter || "").toLowerCase();
            return this.state.catalog.expression_palette.filter((entry) => !query || (entry.label + JSON.stringify(entry.default_config)).toLowerCase().includes(query));
        }
        const supplied = [...(this.state.catalog.palette || []), ...(this.state.catalog.control_palette || [])];
        const entries = supplied.length ? [...new Map(supplied.map((entry) => [entry.kind + ":" + (entry.tool_key || entry.default_config?.tool_key || entry.default_config?.predicate || ""), entry])).values()] : Object.keys(DEFAULTS).map((kind) => ({ kind, label: LABELS[kind], default_config: DEFAULTS[kind] }));
        return entries.filter((entry) => (entry.label || LABELS[entry.kind]).toLowerCase().includes(this.state.paletteFilter.toLowerCase()));
    }
    get isControlWorkflow() { return [4, 5].includes(this.state.graph.schema_version); }
    get isExpressionWorkflow() { return this.state.graph.schema_version === 5; }
    get loopNodes() { return this.nodes.filter((node) => node.kind === "loop"); }
    get expressionFields() { return Object.entries(this.state.catalog.expression_fields || {}).map(([path, type]) => ({ path, type })); }
    get connectionPorts() { return this.outputPorts(this.nodes.find((node) => node.id === this.state.connectFrom)); }
    get workflowControl() { return this.state.task?.workflow_control || this.lastRun?.workflow_control; }
    get caseCoverage() { return this.state.task?.case_coverage || this.state.doc?.case_coverage || []; }
    get coverageEnvironmentConflict() {
        const accepted = this.caseCoverage.filter((item) => item.accepted);
        return accepted.length === 3 && new Set(accepted.map((item) => item.environment_ref)).size < 3;
    }
    get compilation() { return this.state.doc?.current_compilation; }
    get compilationStale() { return this.state.dirty || this.compilation?.stale || this.compilation?.revision !== this.state.doc?.revision; }
    get canPublish() { return !this.state.busy && !this.state.dirty && this.compilation?.valid && !this.compilationStale && Boolean(this.state.doc?.evaluation_task?.can_publish); }
    get publishedCurrent() { return Boolean(this.state.doc?.published_version) && this.state.doc.published_version.revision === this.state.doc.revision && !this.state.dirty; }
    get canTest() { return Boolean(this.state.storeRef && this.environment?.configured && !this.state.busy); }
    get selectedEdge() { return this.state.graph.edges[this.state.selectedEdge]; }
    get sourceNodes() { return this.nodes.filter((node) => node.kind !== "end"); }
    get targetNodes() { return this.nodes.filter((node) => node.kind !== "start"); }
    get worldStyle() { return `transform: translate(${this.state.panX}px, ${this.state.panY}px) scale(${this.state.zoom});`; }
    get zoomPercent() { return Math.round(this.state.zoom * 100); }
    get drawerOpen() { return this.state.mobile && Boolean(this.state.drawer); }
    get authoringPatch() { const patches = this.state.authoring?.patches || []; return patches[patches.length - 1]; }
    get authoringChanges() { return (this.authoringPatch?.changes || []).filter((change) => change.kind !== "layout"); }
    get authoringLayoutCount() { return (this.authoringPatch?.changes || []).filter((change) => change.kind === "layout").length; }
    get authoringRunning() {
        const request = this.state.authoring;
        return ["queued", "running"].includes(request?.status)
            || Boolean(request?.execution_kind && request.cancelled_at && !request.finished_at);
    }
    get canRequestAuthoring() {
        const text = this.state.authoringText.trim();
        return !this.state.busy && !this.authoringRunning && Boolean(text && text.length <= AUTHORING_MAX_REQUEST && this.state.storeRef && this.environment?.configured && (this.state.authoringIntent !== "create" || this.state.authoringName.trim()));
    }
    get authoringTitle() {
        const request = this.state.authoring, patch = this.authoringPatch;
        if (!request) { return "요청으로 흐름을 만들어 보세요"; }
        if (request.status === "cancelled") { return "제작 요청을 취소했습니다"; }
        if (patch?.status === "reverted") { return "적용한 변경을 되돌렸습니다"; }
        if (patch?.status === "applied") { return "검증한 초안을 적용했습니다"; }
        if (patch?.status === "cancelled") { return "제안을 사용하지 않도록 처리했습니다"; }
        if ((request.outcome || patch?.outcome) === "unsupported") { return "지원 범위를 벗어난 요청입니다"; }
        if ((request.outcome || patch?.outcome) === "needs_information") { return "추가 설명이 필요합니다"; }
        if (patch?.status === "conflict") { return "현재 초안과 변경이 충돌합니다"; }
        if (patch?.status === "invalid") { return "구조 검증을 통과하지 못했습니다"; }
        return ({ queued: "제작 요청을 접수했습니다", running: "요청한 흐름을 만드는 중입니다", succeeded: "변경 제안을 확인해 주세요", failed: "제작 요청을 마치지 못했습니다", cancelled: "제작 요청을 취소했습니다", paused: "실행 결과 확인이 필요합니다" })[request.status] || "제작 요청 상태";
    }
    get authoringAppliedRevision() { return Math.max(0, ...((this.state.authoring?.patches || []).flatMap((patch) => [Number(patch.applied_revision) || 0, Number(patch.reverted_revision) || 0]))); }
    get runs() { return this.state.task?.runs || []; }
    get lastRun() { return this.runs[this.runs.length - 1]; }
    get latestControlObservation() {
        if (!this.isControlWorkflow || this.taskRevisionStale) { return null; }
        const events = this.state.task?.control_events || [];
        for (let index = events.length - 1; index >= 0; index--) {
            if (events[index].kind?.endsWith(".run_started")) { return null; }
            if (events[index].kind?.endsWith(".observation")) { return events[index].payload; }
        }
        return null;
    }
    get hasRouteEvidence() { return Boolean(this.latestControlObservation || this.lastRun?.node_events?.length); }
    get nodeResults() {
        const result = Object.create(null);
        if (this.taskRevisionStale) { return result; }
        const observation = this.latestControlObservation;
        if (observation) {
            for (const reference of observation.route?.node_refs || []) {
                const branch = observation.route.branches?.find((entry) => entry.node_ref === reference)
                    || observation.route.loop_steps?.filter((entry) => entry.node_ref === reference).at(-1);
                const wait = reference === (observation.route.wait_node_ref || this.workflowControl?.wait_node_ref);
                const loopSteps = observation.route.loop_steps?.filter((entry) => entry.node_ref === reference) || [];
                result[reference] = { observed: true, done: true, waiting: wait && this.state.task.status === "waiting",
                    port: wait ? observation.port : branch?.port, output: branch || observation,
                    portsVisited: loopSteps.map((entry) => entry.port), visit: loopSteps.length || 1 };
            }
            return result;
        }
        for (const event of this.lastRun?.node_events || []) {
            const value = event.payload || event;
            const reference = value.node_ref || value.node_id;
            if (reference) {
                const output = value.output?.receipt || value.output || {};
                const node = this.nodes.find((item) => item.id === reference);
                const waiting = node?.kind === "wait" && ["recheck", "exhausted"].includes(output.port) && this.state.task?.status === "waiting";
                const portsVisited = result[reference]?.portsVisited || [];
                if (value.phase?.endsWith(".end") && output.port && !portsVisited.includes(output.port)) { portsVisited.push(output.port); }
                result[reference] = { ...value, done: value.phase?.endsWith(".end"), waiting, port: output.port, portsVisited };
            }
        }
        return result;
    }
    get taskTitle() {
        const status = this.state.task?.status;
        return ({ active: "시험 실행 중", waiting: "입고·결과 확인 대기", succeeded: "목표 재고 확인 완료", failed: "업무 목표 미달", cancelled: "실행 중지" })[status] || "시험을 시작해 보세요";
    }
    get taskRevisionStale() { return this.state.task?.draft_revision !== this.state.doc?.revision || this.state.dirty; }
    get taskDescription() {
        if (["event_wait", "exhausted"].includes(this.workflowControl?.state) && this.state.task?.status === "waiting") { return "자동 재확인 상한에 도달했습니다. 업무는 계속 도착 증거를 기다리며 목표 달성으로 처리하지 않습니다."; }
        if (this.workflowControl?.next_check_at && this.state.task?.status === "waiting") { return "도착 증거를 기다리며 정해진 시각에 같은 업무를 다시 확인합니다."; }
        const reason = this.state.task?.reason;
        return ({ delivery_pending: "발주 문서를 저장했습니다. 가상 도착 증거를 등록하면 입고를 확인합니다.", partial_receipt: "부분 입고를 확인했습니다. 남은 도착 수량을 기다립니다.", stock_target_verified: "실제 Odoo 재고와 발주 잔량으로 목표 달성을 확인했습니다.", budget_exhausted: "필요한 발주가 허용액을 넘어 실행하지 않았습니다.", authorization_revoked: "현재 위임으로 새 실행을 진행할 수 없습니다.", deadline_passed: "정해진 완료 기한을 지났습니다.", inference_or_execution_failed: "판단 또는 실행을 마치지 못했습니다. 실행 내역을 확인해 주세요." })[reason] || "실제 모델이 저장된 흐름을 실행합니다. 단계의 종료와 업무 목표 달성은 따로 표시합니다.";
    }
    get canRegisterArrival() { return this.state.task?.status === "waiting" && Number(this.state.task?.purchase?.outstanding_qty || 0) > 0; }
    get edges() {
        return this.state.graph.edges.map((edge, index) => ({ ...edge, index, path: this.edgePath(edge), routeState: this.edgeRouteState(edge), label: this.edgeLabel(edge) }));
    }
    outputPorts(node) {
        if (!node || node.kind === "end") { return []; }
        if (node.kind === "condition") { const role = node.config?.role || node.config?.predicate; return Object.hasOwn(PREDICATES, role) ? PREDICATES[role].ports : []; }
        if (node.kind === "loop") { return [{ key: "body", label: "반복 본문" }, { key: "exhausted", label: "상위 반복·종료" }]; }
        if (node.kind === "wait") { return WAIT_PORTS; }
        return Object.hasOwn(PORTS, node.kind) ? [{ key: PORTS[node.kind], label: "다음 단계" }] : [];
    }
    portLabel(node, port) { return this.outputPorts(node).find((entry) => entry.key === port)?.label || [...Object.values(PREDICATES).flatMap((entry) => entry.ports), ...WAIT_PORTS].find((entry) => entry.key === port)?.label || port; }
    nodeHeight(node) { return node.kind === "wait" ? 170 : ["condition", "loop"].includes(node.kind) ? 146 : HEIGHT; }
    outputY(node, port) { return ["condition", "wait", "loop"].includes(node.kind) ? 94 + Math.max(0, this.outputPorts(node).findIndex((entry) => entry.key === port)) * 24 : HEIGHT / 2; }
    portStyle(node, port) { return `top:${this.outputY(node, port)}px;`; }
    paletteTestId(entry) { return "studio-add-" + entry.kind + (entry.tool_key ? "-" + entry.tool_key : entry.default_config?.predicate ? "-" + entry.default_config.predicate : ""); }
    edgeLabel(edge) {
        const node = this.nodes.find((item) => item.id === edge.from);
        return `${this.nodeLabel(node)} · ${this.portLabel(node, edge.port)} → ${this.nodeLabel(this.nodes.find((item) => item.id === edge.to))}`;
    }
    edgeRouteState(edge) {
        if (!this.isControlWorkflow || this.taskRevisionStale) { return ""; }
        const source = this.nodeResults[edge.from], target = this.nodeResults[edge.to];
        if (!source) { return this.hasRouteEvidence ? "dormant" : ""; }
        if (this.isExpressionWorkflow && source.portsVisited?.includes(edge.port)) { return source.waiting ? "deferred" : "taken"; }
        if (source.port) { return source.port === edge.port ? source.waiting ? "deferred" : "taken" : "dormant"; }
        return source.done && target ? "taken" : "";
    }
    nodeStateLabel(node) {
        const result = this.nodeResults[node.id];
        const suffix = this.isExpressionWorkflow && result?.visit > 1 ? ` · ${result.visit}회` : "";
        return result?.waiting ? "재확인·도착 대기" : result?.observed ? "서버 확인" + suffix : result?.done ? "실행됨" + suffix : result ? "실행 중" : this.isControlWorkflow && this.hasRouteEvidence && !this.taskRevisionStale ? "미실행" : "";
    }
    predicateHelp(node) { return Object.hasOwn(PREDICATES, node.config?.predicate) ? PREDICATES[node.config.predicate].help : "등록된 조건을 선택해 주세요."; }
    caseLabel(kind) { return Object.hasOwn(CASE_LABELS, kind) ? CASE_LABELS[kind] : kind; }
    displayTime(value) { return value ? new Date(value.endsWith("Z") || /[+-]\d\d:\d\d$/.test(value) ? value : value.replace(" ", "T") + "Z").toLocaleString("ko-KR") : "예약 없음"; }
    position(node) {
        const layout = this.state.graph.layout || {};
        const point = Object.hasOwn(layout, node.id) && layout[node.id];
        return point || { x: 48 + (this.nodes.indexOf(node) % 3) * 280, y: 64 + Math.floor(this.nodes.indexOf(node) / 3) * 220 };
    }
    nodeStyle(node) { const point = this.position(node); return `left:${point.x}px;top:${point.y}px;height:${this.nodeHeight(node)}px;`; }
    nodeIcon(node) { return ICONS[node?.kind] || "cubes"; }
    nodeLabel(node) {
        if (!node) { return "노드"; }
        if (node.kind === "condition") { const role = node.config?.role || node.config?.predicate; return Object.hasOwn(PREDICATES, role) ? PREDICATES[role].label : "조건 분기"; }
        if (node.kind === "loop") { return node.config.parent_loop ? "안쪽 반복" : "바깥 반복"; }
        if (node.kind === "read") { return node.config.tool_key === "read_replenishment_policy" ? "운영 기준 조회" : "재고 조회"; }
        if (node.kind === "agent" && this.isControlWorkflow) {
            const incoming = this.state.graph.edges.find((edge) => edge.to === node.id && ["sufficient", "exceeded", "ready"].includes(edge.port));
            if (incoming) { return ({ sufficient: "목표 달성 판단", exceeded: "예산 초과 판단", ready: "발주·입고 판단" })[incoming.port]; }
        }
        return LABELS[node.kind] || node.kind;
    }
    nodeSummary(node) {
        if (node.kind === "condition") { return node.config.expression || this.predicateHelp(node); }
        if (node.kind === "loop") { return `최대 ${node.config.max_iterations}회 · ${node.config.parent_loop ? "상위 반복 " + node.config.parent_loop : "최상위 차수"}`; }
        if (node.kind === "wait") { return `${node.config.interval_seconds}초 간격 · 자동 재확인 최대 ${node.config.max_rechecks}회`; }
        if (node.kind === "start") { return `목표 ${node.config.target_qty || "—"}개 · 한도 ${Number(node.config.budget_minor || 0).toLocaleString()}원`; }
        if (node.kind === "agent") { return node.config.instruction || "업무 지시를 입력해 주세요"; }
        return ({ read: node.config.tool_key === "read_replenishment_policy" ? "위임·단가·발주 허용액" : "현재 재고·예정 입고·도착 증거", action: "발주·입고를 안전하게 처리", verify: "실제 재고와 정상 문서 대조", end: "결과와 다음 상태 반환" })[node.kind] || "";
    }
    edgePath(edge) {
        const source = this.nodes.find((node) => node.id === edge.from);
        const target = this.nodes.find((node) => node.id === edge.to);
        if (!source || !target) { return ""; }
        const a = this.position(source), b = this.position(target);
        const sx = a.x + WIDTH, sy = a.y + this.outputY(source, edge.port), tx = b.x, ty = b.y + this.nodeHeight(target) / 2;
        if (source.kind === "wait" && edge.port === "recheck") {
            const outerX = Math.max(...this.nodes.map((node) => this.position(node).x + WIDTH)) + 56;
            const top = Math.max(8, Math.min(...this.nodes.map((node) => this.position(node).y)) - 48);
            return `M ${sx} ${sy} C ${outerX} ${sy}, ${outerX} ${sy}, ${outerX} ${sy - 40} L ${outerX} ${top + 24} Q ${outerX} ${top}, ${outerX - 24} ${top} L ${tx - 40} ${top} C ${tx - 64} ${top}, ${tx - 64} ${ty}, ${tx} ${ty}`;
        }
        if (tx >= sx + 20) { const bend = Math.max(48, (tx - sx) / 2); return `M ${sx} ${sy} C ${sx + bend} ${sy}, ${tx - bend} ${ty}, ${tx} ${ty}`; }
        const gutter = Math.abs(ty - sy) > HEIGHT ? (sy + ty) / 2 : Math.max(sy, ty) + 100;
        return `M ${sx} ${sy} C ${sx + 48} ${sy}, ${sx + 48} ${gutter}, ${sx} ${gutter} L ${tx - 40} ${gutter} C ${tx - 76} ${gutter}, ${tx - 76} ${ty}, ${tx} ${ty}`;
    }
    chooseEnvironment() { this.state.environmentRef = this.environments.find((item) => item.configured)?.ref || this.environments[0]?.ref || ""; }
    changeStore(event) { this.state.storeRef = event.target.value; this.chooseEnvironment(); this.state.dirty = true; }
    recordChange(operation) {
        if (this.state.busy) { return; }
        this.state.undo.push(clone(this.state.graph));
        if (this.state.undo.length > 20) { this.state.undo.shift(); }
        operation();
        this.state.dirty = true;
        this.state.error = "";
    }
    selectNode(id) { this.state.selectedId = id; this.state.selectedEdge = -1; this.state.panel = "settings"; this.state.drawer = "inspector"; this.state.expressionValidation = null; }
    selectEdge(index) { this.state.selectedEdge = index; this.state.selectedId = ""; this.state.panel = "settings"; this.state.drawer = "inspector"; }
    addNode(entry) {
        if (this.state.busy) { return; }
        const id = `${entry.kind}_${crypto.randomUUID().slice(0, 8)}`;
        const count = this.nodes.length;
        this.recordChange(() => {
            if (entry.kind === "loop" || entry.default_config?.expression) { this.upgradeExpressions(); }
            else if (["condition", "wait"].includes(entry.kind) && !this.isExpressionWorkflow) { this.state.graph.schema_version = 4; }
            this.state.graph.nodes.push({ id, kind: entry.kind, config: clone(entry.default_config || DEFAULTS[entry.kind]) });
            this.refreshLoopCap();
            this.state.graph.layout[id] = { x: 48 + (count % 3) * 280, y: 64 + Math.floor(count / 3) * 220 };
        });
        this.selectNode(id);
    }
    deleteNode() {
        const id = this.state.selectedId;
        if (!id || this.state.busy) { return; }
        this.recordChange(() => {
            this.state.graph.nodes = this.nodes.filter((node) => node.id !== id);
            this.state.graph.edges = this.state.graph.edges.filter((edge) => edge.from !== id && edge.to !== id);
            delete this.state.graph.layout[id];
            this.refreshLoopCap();
        });
        this.state.selectedId = "";
    }
    changeConfig(field, event) {
        const node = this.selectedNode;
        if (node) { const value = event.target.value; this.recordChange(() => { node.config[field] = value; }); this.state.expressionValidation = null; }
    }
    changeIntegerConfig(field, event) {
        const node = this.selectedNode, value = Number(event.target.value);
        if (node && Number.isInteger(value)) { this.recordChange(() => { node.config[field] = value; this.refreshLoopCap(); }); }
    }
    upgradeExpressions() {
        if (this.isExpressionWorkflow) { return; }
        const examples = this.state.catalog.expression_template?.nodes || [];
        for (const node of this.nodes.filter((item) => item.kind === "condition")) {
            const role = node.config.predicate;
            node.config = { role, expression: examples.find((item) => item.kind === "condition" && item.config.role === role)?.config.expression || "False" };
        }
        this.state.graph.schema_version = 5;
    }
    refreshLoopCap() {
        if (!this.isExpressionWorkflow) { return; }
        const cap = this.loopNodes.reduce((total, node) => total * node.config.max_iterations, 1);
        for (const node of this.nodes.filter((item) => item.kind === "wait")) { node.config.max_rechecks = cap; }
    }
    changeLoopParent(event) {
        const node = this.selectedNode;
        if (node?.kind === "loop") { this.recordChange(() => { node.config.parent_loop = event.target.value || null; }); }
    }
    validateExpression() {
        const node = this.selectedNode;
        if (node?.kind !== "condition" || !this.isExpressionWorkflow) { return; }
        const expression = node.config.expression, reference = node.id;
        return this.busy("조건식 검사 중", async () => {
            const result = await this.rpc("studio_validate_expression", { expression });
            if (this.selectedNode?.id === reference && this.selectedNode.config.expression === expression) { this.state.expressionValidation = result; }
        });
    }
    changePosition(axis, event) {
        const node = this.selectedNode;
        const value = Number(event.target.value);
        if (node && Number.isFinite(value)) { this.recordChange(() => { this.state.graph.layout[node.id] = { ...this.position(node), [axis]: Math.max(0, Math.min(3500, value)) }; }); }
    }
    changeConnectSource(event) { this.state.connectFrom = event.target.value; this.state.connectPort = this.connectionPorts[0]?.key || ""; }
    beginConnect(id, port = this.outputPorts(this.nodes.find((node) => node.id === id))[0]?.key) {
        const same = this.state.connectFrom === id && this.state.connectPort === port;
        this.state.connectFrom = same ? "" : id; this.state.connectPort = same ? "" : port; this.state.panel = "settings";
    }
    finishConnect(id) { this.state.connectTo = id; if (this.state.connectFrom) { this.connectNodes(); } }
    connectNodes() {
        const from = this.state.connectFrom, to = this.state.connectTo;
        const source = this.nodes.find((node) => node.id === from);
        if (!source || !to || from === to) { this.state.error = "서로 다른 시작 노드와 도착 노드를 선택해 주세요."; return; }
        const port = this.state.connectPort || this.outputPorts(source)[0]?.key;
        if (!this.outputPorts(source).some((entry) => entry.key === port)) { this.state.error = "보내는 노드의 출력 경로를 선택해 주세요."; return; }
        if (this.state.graph.edges.some((edge) => edge.from === from && edge.port === port)) { this.state.error = "이 출력 경로에는 이미 연결이 있습니다. 기존 연결을 먼저 끊어 주세요."; return; }
        this.recordChange(() => this.state.graph.edges.push({ from, port, to }));
        this.state.connectFrom = "";
        this.state.connectPort = "";
        this.state.connectTo = "";
    }
    deleteEdge(index = this.state.selectedEdge) {
        if (index < 0) { return; }
        this.recordChange(() => this.state.graph.edges.splice(index, 1));
        this.state.selectedEdge = -1;
    }
    undo() {
        if (this.state.undo.length && !this.state.busy) { this.state.graph = this.state.undo.pop(); this.state.dirty = true; this.state.selectedId = ""; this.state.selectedEdge = -1; }
    }
    startNodeDrag(event, node) {
        if (event.button !== 0 || this.state.busy || event.target.closest("button,input,textarea,select")) { return; }
        event.stopPropagation();
        this.selectNode(node.id);
        this.drag = { type: "node", id: node.id, x: event.clientX, y: event.clientY, origin: { ...this.position(node) }, recorded: false };
    }
    startPan(event) {
        if (event.button !== 0 || event.target.closest(".smb-studio-node,.smb-studio-wire-hit,button")) { return; }
        this.drag = { type: "pan", x: event.clientX, y: event.clientY, origin: { x: this.state.panX, y: this.state.panY } };
    }
    onWindowMove(event) {
        if (!this.drag) { return; }
        if (this.state.busy) { this.drag = null; return; }
        event.preventDefault();
        const dx = event.clientX - this.drag.x, dy = event.clientY - this.drag.y;
        if (this.drag.type === "pan") { this.state.panX = this.drag.origin.x + dx; this.state.panY = this.drag.origin.y + dy; return; }
        if (!this.drag.recorded && Math.abs(dx) + Math.abs(dy) > 3) {
            this.state.undo.push(clone(this.state.graph)); this.drag.recorded = true; this.state.dirty = true;
        }
        if (this.drag.recorded) { this.state.graph.layout[this.drag.id] = { x: Math.max(0, Math.min(3500, Math.round((this.drag.origin.x + dx / this.state.zoom) / 8) * 8)), y: Math.max(0, Math.min(2500, Math.round((this.drag.origin.y + dy / this.state.zoom) / 8) * 8)) }; }
    }
    onWindowUp() { this.drag = null; }
    drawerElement() { return this.drawerOpen ? this.rootRef()?.querySelector(this.state.drawer === "palette" ? ".smb-studio-sidebar" : ".smb-studio-inspector") : null; }
    drawerControls() {
        return [...(this.drawerElement()?.querySelectorAll('button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),summary,[tabindex="0"]') || [])].filter((element) => element.getClientRects().length);
    }
    syncDrawerFocus() {
        const drawer = this.drawerOpen ? this.state.drawer : "";
        if (drawer === this.activeDrawer) { return; }
        const previous = this.activeDrawer;
        this.activeDrawer = drawer;
        if (drawer) {
            if (!previous && !this.drawerReturnFocus) { this.drawerReturnFocus = document.activeElement; }
            (this.drawerControls()[0] || this.drawerElement())?.focus({ preventScroll: true });
        } else if (previous) {
            const opener = this.drawerReturnFocus;
            this.drawerReturnFocus = null;
            if (opener?.isConnected) { opener.focus({ preventScroll: true }); }
        }
    }
    onFocusIn(event) {
        const drawer = this.drawerElement();
        if (drawer && !drawer.contains(event.target)) { (this.drawerControls()[0] || drawer).focus({ preventScroll: true }); }
    }
    nodeKey(event, node) {
        if (event.target !== event.currentTarget) { return; }
        if (["Enter", " "].includes(event.key)) { event.preventDefault(); this.selectNode(node.id); }
        if (event.key.startsWith("Arrow")) {
            event.preventDefault();
            const amount = event.shiftKey ? 32 : 8, p = this.position(node);
            this.recordChange(() => { this.state.graph.layout[node.id] = { x: Math.max(0, p.x + (event.key === "ArrowRight" ? amount : event.key === "ArrowLeft" ? -amount : 0)), y: Math.max(0, p.y + (event.key === "ArrowDown" ? amount : event.key === "ArrowUp" ? -amount : 0)) }; });
        }
    }
    onKeyDown(event) {
        if (this.drawerOpen && event.key === "Tab") {
            const controls = this.drawerControls(), current = controls.indexOf(document.activeElement);
            if (!controls.length) { event.preventDefault(); this.drawerElement()?.focus(); return; }
            if (event.shiftKey && current <= 0) { event.preventDefault(); controls[controls.length - 1].focus(); return; }
            if (!event.shiftKey && (current < 0 || current === controls.length - 1)) { event.preventDefault(); controls[0].focus(); return; }
        }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); this.save(); return; }
        if (event.key === "Escape") { event.preventDefault(); this.state.connectFrom = ""; this.state.drawer = ""; return; }
        if (event.target.matches("input,textarea,select")) { return; }
        if (event.key === "Delete" || event.key === "Backspace") { event.preventDefault(); this.state.selectedEdge >= 0 ? this.deleteEdge() : this.deleteNode(); }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") { event.preventDefault(); this.undo(); }
    }
    zoom(amount) { this.state.zoom = Math.min(1.6, Math.max(0.35, this.state.zoom + amount)); }
    fitView() {
        const canvas = this.canvasRef();
        if (!canvas || !this.nodes.length) { this.state.zoom = 1; this.state.panX = 40; this.state.panY = 40; return; }
        const points = this.nodes.map((node) => this.position(node));
        const minX = Math.min(...points.map((p) => p.x)), minY = Math.min(...points.map((p) => p.y));
        const width = Math.max(...points.map((p) => p.x)) + WIDTH - minX;
        const height = Math.max(...this.nodes.map((node) => this.position(node).y + this.nodeHeight(node))) - minY;
        const zoom = Math.min(1, Math.max(0.35, Math.min((canvas.clientWidth - 80) / width, (canvas.clientHeight - 90) / height)));
        this.state.zoom = zoom;
        this.state.panX = (canvas.clientWidth - width * zoom) / 2 - minX * zoom;
        this.state.panY = (canvas.clientHeight - height * zoom) / 2 - minY * zoom;
    }
    async newWorkflow(mode = "template") {
        if (mode === "expression" && !this.state.catalog.expression_template) { this.state.error = "조건식·중첩 반복 템플릿을 불러오지 못했습니다."; return; }
        if (mode === "control" && !this.state.catalog.control_template) { this.state.error = "조건·재확인 템플릿을 불러오지 못했습니다. 제작 환경을 다시 열어 주세요."; return; }
        if (this.state.dirty && !window.confirm("저장하지 않은 변경이 있습니다. 새 워크플로를 열까요?")) { return; }
        this.intentKeys.delete("create");
        clearTimeout(this.pollTimer);
        clearTimeout(this.authoringTimer);
        this.authoringEpoch++;
        this.state.doc = null; this.state.name = "재고 보충 Agent"; this.state.task = null;
        this.state.authoring = null; this.state.authoringText = ""; this.state.authoringIntent = "create"; this.state.authoringNeedsReload = false;
        this.state.graph = mode === "blank" ? blank() : clone(mode === "expression" ? this.state.catalog.expression_template : mode === "control" ? this.state.catalog.control_template : this.state.catalog.template);
        this.state.caseKind = "replenishment"; this.state.connectFrom = ""; this.state.connectPort = ""; this.state.connectTo = "";
        this.state.selectedId = ""; this.state.selectedEdge = -1; this.state.dirty = true; this.state.undo = []; this.state.drawer = "";
        requestAnimationFrame(() => this.fitView());
    }
    setDocument(doc) {
        const environment = this.state.environmentRef;
        this.state.doc = doc; this.state.name = doc.name; this.state.storeRef = doc.store_ref;
        this.state.graph = clone(doc.definition); this.state.graph.layout ||= {};
        if (doc.authoring && doc.authoring.request_ref === this.state.authoring?.request_ref) { this.state.authoring = clone(doc.authoring); }
        this.state.dirty = false; this.state.undo = [];
        if (this.environments.some((item) => item.ref === environment)) { this.state.environmentRef = environment; }
        else { this.chooseEnvironment(); }
        const entry = this.state.catalog.definitions.find((item) => item.ref === doc.ref);
        if (entry) { Object.assign(entry, { name: doc.name, revision: doc.revision }); }
        else { this.state.catalog.definitions.unshift({ ref: doc.ref, name: doc.name, revision: doc.revision }); }
    }
    selectDocumentTask(doc) {
        const trial = doc.evaluation_task, execution = doc.execution_task;
        const pendingRank = (task) => ["active", "waiting"].includes(task?.status) ? 2 : task?.runs?.some((run) => run.status === "running") ? 1 : 0;
        const currentTrial = trial && trial.draft_revision === doc.revision && trial.draft_revision !== execution?.draft_revision;
        const showTrial = trial && (pendingRank(trial) > pendingRank(execution) || (pendingRank(trial) === pendingRank(execution) && currentTrial));
        this.state.task = showTrial ? trial : execution || trial;
        this.state.taskMode = !showTrial && execution ? "published" : "evaluation";
        this.schedulePoll();
    }
    async openDocument(reference) {
        if (!reference) { return; }
        if (this.state.dirty && !window.confirm("저장하지 않은 변경이 있습니다. 다른 초안을 열까요?")) { return; }
        return this.busy("초안 불러오는 중", async () => {
            clearTimeout(this.pollTimer);
            clearTimeout(this.authoringTimer);
            this.setDocument(await this.rpc("studio_open", { definition_ref: reference }));
            this.state.selectedId = ""; this.state.selectedEdge = -1;
            this.selectDocumentTask(this.state.doc);
            this.restoreAuthoring(this.state.doc);
            requestAnimationFrame(() => this.fitView());
        });
    }
    async saveDocument() {
        if (!this.state.storeRef) { throw new Error("먼저 사업장을 선택해 주세요."); }
        if (!this.state.doc) {
            const values = { store_ref: this.state.storeRef, name: this.state.name, definition: clone(this.state.graph) };
            this.setDocument(await this.mutate("create", "studio_create", values));
        } else if (this.state.dirty) {
            const values = { definition_ref: this.state.doc.ref, definition: clone(this.state.graph), expected_revision: this.state.doc.revision };
            this.setDocument(await this.mutate("save", "studio_save", values));
        }
        return this.state.doc;
    }
    save() { return this.busy("초안 저장 중", () => this.saveDocument()); }
    compile() {
        return this.busy("흐름 확인 중", async () => {
            await this.saveDocument();
            this.setDocument(await this.rpc("studio_compile", { definition_ref: this.state.doc.ref, expected_revision: this.state.doc.revision }));
            if (this.compilation?.valid) { this.notification.add("노드와 연결을 확인했습니다.", { type: "success" }); }
        });
    }
    test() {
        return this.busy("시험 접수 중", async () => {
            const environment = this.state.environmentRef;
            await this.saveDocument();
            this.state.environmentRef = environment || this.state.environmentRef;
            this.setDocument(await this.rpc("studio_compile", { definition_ref: this.state.doc.ref, expected_revision: this.state.doc.revision }));
            this.state.environmentRef = environment || this.state.environmentRef;
            if (!this.compilation?.valid) { this.state.panel = "settings"; return; }
            const values = { definition_ref: this.state.doc.ref, expected_revision: this.state.doc.revision, environment_ref: this.state.environmentRef };
            if (this.isControlWorkflow) { values.case_kind = this.state.caseKind; }
            this.state.doc = await this.mutate("test", "studio_test", values);
            this.state.task = this.state.doc.evaluation_task; this.state.taskMode = "evaluation";
            this.state.panel = "test"; this.state.drawer = "inspector";
            this.schedulePoll();
        });
    }
    async poll() {
        const reference = this.state.task?.ref;
        if (!reference || this.disposed) { return; }
        try {
            const task = await this.rpc("studio_poll", { task_ref: reference });
            if (this.state.task?.ref !== reference || this.disposed) { return; }
            this.state.task = task;
            if (this.state.doc) {
                this.state.doc[this.state.taskMode === "published" ? "execution_task" : "evaluation_task"] = task;
                if (task.case_coverage) { this.state.doc.case_coverage = clone(task.case_coverage); }
            }
            if (!this.state.arrivalQty && task.purchase?.outstanding_qty) { this.state.arrivalQty = String(task.purchase.outstanding_qty); }
        } catch (error) { if (!this.disposed) { this.showError(error); } }
        this.schedulePoll();
    }
    schedulePoll() {
        clearTimeout(this.pollTimer);
        const task = this.state.task;
        const finishing = task?.runs?.some((run) => run.status === "running");
        if (!this.disposed && task && (["active", "waiting"].includes(task.status) || finishing)) { this.pollTimer = setTimeout(() => this.poll(), 1500); }
    }
    arrival() {
        return this.busy("가상 도착 증거 저장 중", async () => {
            this.state.arrivalRef ||= `studio-delivery-${crypto.randomUUID()}`;
            const values = { task_ref: this.state.task.ref, quantity: this.state.arrivalQty, external_ref: this.state.arrivalRef };
            this.state.task = await this.mutate("arrival", "studio_arrival", values);
            this.state.arrivalQty = ""; this.state.arrivalRef = "";
            this.schedulePoll();
        });
    }
    publish() {
        return this.busy("검증한 버전 게시 중", async () => {
            this.state.doc = await this.rpc("studio_publish", { definition_ref: this.state.doc.ref, expected_revision: this.state.doc.revision });
            this.notification.add("시험한 재고 Agent를 불변 버전으로 게시했습니다.", { type: "success" });
        });
    }
    runPublished() {
        return this.busy("게시본 실행 접수 중", async () => {
            const values = { definition_ref: this.state.doc.ref, version_ref: this.state.doc.published_version.ref, environment_ref: this.state.environmentRef };
            this.state.doc = await this.mutate("published", "studio_execute_published", values);
            this.state.task = this.state.doc.execution_task; this.state.taskMode = "published";
            this.state.panel = "test"; this.state.drawer = "inspector";
            this.schedulePoll();
        });
    }
    async reload() {
        if (!this.state.doc) { return; }
        return this.busy("최신 초안 불러오는 중", async () => {
            const reference = this.state.doc.ref;
            const document = await this.rpc("studio_open", { definition_ref: reference });
            this.state.recovery = clone(this.state.graph);
            clearTimeout(this.pollTimer);
            this.setDocument(document);
            this.state.selectedId = ""; this.state.selectedEdge = -1;
            this.selectDocumentTask(document);
            this.restoreAuthoring(document);
        });
    }
    openAuthoring() {
        this.state.authoringIntent = this.state.doc ? "edit" : "create";
        if (!this.state.doc) { this.state.authoringName = this.state.name; }
        this.state.panel = "authoring"; this.state.drawer = "inspector";
    }
    restoreAuthoring(doc) {
        clearTimeout(this.authoringTimer);
        this.authoringEpoch++;
        this.state.authoring = clone(doc.authoring || null);
        this.state.authoringNeedsReload = false;
        this.state.authoringIntent = doc.authoring?.intent || "edit";
        this.state.authoringMode = doc.authoring?.mode || "apply_within_scope";
        this.state.authoringText = doc.authoring?.request_text || "";
        const environment = [this.state.task?.environment_ref, doc.authoring?.environment_ref]
            .find((reference) => reference && this.environments.some((item) => item.ref === reference));
        if (environment) { this.state.environmentRef = environment; }
        if (this.state.authoring && (this.authoringRunning || !this.nodes.length)) { this.state.panel = "authoring"; this.state.drawer = "inspector"; }
        this.scheduleAuthoringPoll();
    }
    requestAuthoring() {
        return this.busy("제작 요청 저장 중", async () => {
            const requestText = this.state.authoringText.trim();
            if (!requestText) { throw new Error("어떤 흐름을 만들거나 바꿀지 입력해 주세요."); }
            if (requestText.length > AUTHORING_MAX_REQUEST) { throw new Error("제작 요청은 1,600자까지 입력할 수 있습니다."); }
            const intent = this.state.authoringIntent;
            this.authoringEpoch++;
            clearTimeout(this.authoringTimer);
            if (intent === "edit" || this.state.dirty) { await this.saveDocument(); }
            const values = {
                definition_ref: intent === "edit" ? this.state.doc.ref : null,
                store_ref: this.state.storeRef, name: intent === "create" ? this.state.authoringName : this.state.doc.name,
                request_text: requestText, environment_ref: this.state.environmentRef,
                mode: this.state.authoringMode, intent,
                expected_revision: intent === "edit" ? this.state.doc.revision : null,
            };
            const result = await this.mutate("authoring_request", "studio_authoring_request", values);
            this.setDocument(result.document);
            this.selectDocumentTask(result.document);
            this.state.authoring = clone(result.panel); this.state.authoringNeedsReload = false;
            this.state.selectedId = ""; this.state.selectedEdge = -1;
            this.state.panel = "authoring"; this.state.drawer = "inspector";
            await this.syncAuthoringDocument();
            this.scheduleAuthoringPoll();
        }).finally(() => this.scheduleAuthoringPoll());
    }
    async syncAuthoringDocument() {
        const request = this.state.authoring;
        const epoch = this.authoringEpoch;
        const revision = this.authoringAppliedRevision;
        if (!request || this.state.doc?.ref !== request.definition_ref || revision <= this.state.doc.revision) { return; }
        if (this.state.dirty) { this.state.authoringNeedsReload = true; return; }
        const document = await this.rpc("studio_open", { definition_ref: request.definition_ref });
        if (this.disposed || epoch !== this.authoringEpoch || this.state.authoring?.request_ref !== request.request_ref || this.state.doc?.ref !== request.definition_ref) { return; }
        if (this.state.dirty) { this.state.authoringNeedsReload = true; return; }
        this.setDocument(document);
        if (!this.nodes.some((node) => node.id === this.state.selectedId)) { this.state.selectedId = ""; }
        this.state.selectedEdge = -1; this.state.authoringNeedsReload = false;
        if (document.authoring) { this.state.authoring = clone(document.authoring); }
        requestAnimationFrame(() => this.fitView());
    }
    async pollAuthoring() {
        const reference = this.state.authoring?.request_ref;
        const epoch = this.authoringEpoch;
        if (!reference || this.disposed) { return; }
        try {
            const panel = await this.rpc("studio_authoring_read", { request_ref: reference });
            if (this.disposed || epoch !== this.authoringEpoch || this.state.authoring?.request_ref !== reference || this.state.doc?.ref !== panel.definition_ref) { return; }
            this.state.authoring = clone(panel);
            await this.syncAuthoringDocument();
        } catch (error) { if (!this.disposed) { this.showError(error); } }
        this.scheduleAuthoringPoll();
    }
    scheduleAuthoringPoll() {
        clearTimeout(this.authoringTimer);
        if (!this.disposed && this.authoringRunning) { this.authoringTimer = setTimeout(() => this.pollAuthoring(), 1500); }
    }
    authoringAction(action) {
        return this.busy("제작 요청 처리 중", async () => {
            if (["apply", "revert"].includes(action) && this.state.dirty) { throw new Error("저장하지 않은 GUI 변경을 보존했습니다. 최신 초안을 확인한 뒤 적용해 주세요."); }
            const reference = this.state.authoring.request_ref;
            this.authoringEpoch++;
            clearTimeout(this.authoringTimer);
            const result = await this.rpc("studio_authoring_action", { request_ref: reference, action });
            if (this.state.authoring?.request_ref !== reference) { return; }
            this.state.authoring = clone(result.panel);
            if (!this.state.dirty && result.document.ref === this.state.doc?.ref && result.document.revision !== this.state.doc.revision) {
                this.setDocument(result.document); this.state.selectedId = ""; this.state.selectedEdge = -1;
                requestAnimationFrame(() => this.fitView());
            }
            await this.syncAuthoringDocument();
            this.scheduleAuthoringPoll();
        }).finally(() => this.scheduleAuthoringPoll());
    }
    editAuthoringOnCanvas() {
        this.state.panel = "settings";
        this.state.drawer = "";
        this.state.selectedId = this.nodes.find((node) => node.kind === "agent")?.id || this.nodes[0]?.id || "";
        this.state.selectedEdge = -1;
    }
    authoringNodeName(reference) {
        const proposed = this.authoringPatch?.proposed_definition;
        const node = proposed?.nodes?.find((item) => item.id === reference) || this.nodes.find((item) => item.id === reference);
        return node ? this.nodeLabel(node) : reference;
    }
    authoringValue(value, kind) {
        if (value === null || value === undefined) { return "없음"; }
        if (Array.isArray(value)) {
            if (kind === "connections") { return value.length ? value.map((edge) => `${this.authoringNodeName(edge.from)} · ${this.portLabel(this.authoringPatch?.proposed_definition?.nodes?.find((node) => node.id === edge.from) || this.nodes.find((node) => node.id === edge.from), edge.port)} → ${this.authoringNodeName(edge.to)}`).join("\n") : "연결 없음"; }
            return value.map((item) => this.authoringValue(item)).join("\n");
        }
        if (typeof value !== "object") { return String(value); }
        if (value.kind && value.config) { return `${this.nodeLabel(value)}\n${this.authoringValue(value.config)}`; }
        const fields = { target_qty: "목표 재고(개)", budget_minor: "발주 허용액(원)", instruction: "업무 지시", tool_key: "업무 도구", evaluator: "결과 확인", predicate: "분기 조건", interval_seconds: "재확인 간격(초)", max_rechecks: "자동 재확인 상한(회)", x: "가로 위치", y: "세로 위치" };
        const values = { read_replenishment_inventory: "현재 재고·예정 입고 조회", read_replenishment_policy: "운영 기준·위임 조회", apply_replenishment_decision: "재고 보충 결정 적용", "native_stock_target@1": "실제 재고와 발주 잔량", stock_shortage: "재고·미입고 잔량", purchase_budget: "발주 허용액", delivery_waiting: "도착 증거 대기" };
        return Object.entries(value).map(([key, item]) => `${fields[key] || key}: ${typeof item === "string" && values[item] ? values[item] : typeof item === "object" ? this.pretty(item) : String(item)}`).join("\n") || "설정 없음";
    }
    restoreInput() { if (this.state.recovery) { this.state.graph = this.state.recovery; this.state.recovery = null; this.state.dirty = true; } }
    errorLabel(value) { const code = typeof value === "string" ? value : value.message || value.code; return ERRORS[code] || code || "연결과 노드 설정을 확인해 주세요."; }
    resultLabel(run) { return ({ order: "발주 판단", receive: "입고 판단", wait: "도착 대기", complete: "목표 확인", fail: "미달 사유 확인" })[run.result?.action] || (run.status === "running" ? "실행 중" : "실행 기록"); }
    callCount(run) { return Array.isArray(run.calls) ? run.calls.length : run.calls || 0; }
    pretty(value) { return JSON.stringify(value, null, 2); }
}

registry.category("actions").add("agentic_smb_replenishment.studio", InventoryWorkflowStudio);
