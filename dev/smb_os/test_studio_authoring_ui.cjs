"use strict";

// Executes the Studio's actual methods with transport/DOM scheduling fixtures.
// No Odoo, provider, browser, model call, or ERP effect is used here.
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const filename = path.resolve(__dirname, "../../custom_addons/agentic_smb_replenishment/static/src/studio/studio.js");
const source = fs.readFileSync(filename, "utf8")
    .replace(/^import .*;\r?$/gm, "")
    .replace(/export class /g, "class ")
    .replace(/^registry\.category.*;\r?$/gm, "");
const copy = (value) => JSON.parse(JSON.stringify(value));

function graph(target = "12") {
    const nodes = [
        { id: "start", kind: "start", config: { target_qty: target, budget_minor: "20000" } },
        { id: "inventory", kind: "read", config: { tool_key: "read_replenishment_inventory" } },
        { id: "policy", kind: "read", config: { tool_key: "read_replenishment_policy" } },
        { id: "planner", kind: "agent", config: { instruction: "Generated inventory instructions." } },
        { id: "apply", kind: "action", config: { tool_key: "apply_replenishment_decision" } },
        { id: "verify", kind: "verify", config: { evaluator: "native_stock_target@1" } },
        { id: "end", kind: "end", config: {} },
    ];
    const ports = ["next", "success", "success", "proposed", "result", "checked"];
    return {
        schema_version: 3,
        workflow_type: "inventory_replenishment",
        nodes,
        edges: nodes.slice(0, -1).map((node, index) => ({ from: node.id, port: ports[index], to: nodes[index + 1].id })),
        layout: Object.fromEntries(nodes.map((node, index) => [node.id, { x: 50 + (index % 3) * 280, y: 80 + Math.floor(index / 3) * 220 }])),
    };
}

function context({ dirty = false, revision = 1, intent = "create" } = {}) {
    const frames = [], timers = [];
    const prototype = new Function("Component", "crypto", "setTimeout", "clearTimeout", "requestAnimationFrame",
        `${source}\nreturn InventoryWorkflowStudio.prototype;`)(
        class {}, crypto,
        (callback, delay) => { timers.push({ callback, delay }); return timers.length; },
        () => {},
        (callback) => { frames.push(callback); return frames.length; },
    );
    const instance = Object.create(prototype);
    instance.authoringEpoch = 1;
    instance.disposed = false;
    instance.state = {
        doc: { ref: "draft", revision },
        graph: { schema_version: 3, workflow_type: "inventory_replenishment", nodes: [], edges: [], layout: {} },
        dirty, selectedId: "removed-node", selectedEdge: 0,
        environmentRef: "environment", catalog: { environments: [{ ref: "environment", store_ref: "store", configured: true }], definitions: [] },
        authoring: {
            request_ref: "request", definition_ref: "draft", intent, status: "succeeded",
            patches: [{ patch_ref: "patch", status: "applied", applied_revision: 2, reverted_revision: null }],
        },
        authoringNeedsReload: false,
    };
    return { instance, frames, timers };
}

function document(revision = 2, definition = graph()) {
    return { ref: "draft", revision, name: "Generated inventory Agent", store_ref: "store", definition };
}

function deferred() {
    let resolve;
    const promise = new Promise((done) => { resolve = done; });
    return { promise, resolve };
}

test("model-created node identifiers use an own layout entry or the normal fallback", () => {
    const { instance } = context();
    instance.state.graph = graph();
    const node = instance.state.graph.nodes[0];
    node.id = "constructor";
    instance.state.graph.edges[0].from = node.id;
    instance.state.graph.layout = {};
    assert.deepEqual(instance.position(node), { x: 48, y: 64 });
    instance.state.graph.layout.constructor = { x: 123, y: 456 };
    assert.deepEqual(instance.position(node), { x: 123, y: 456 });
});

test("a node named like an Object member has no execution result before a real event", () => {
    const { instance } = context();
    assert.equal(instance.nodeResults.constructor, undefined);
    assert.equal(instance.nodeResults.toString, undefined);
});

test("an applied definition becomes the same canonical canvas without sharing its graph objects", async () => {
    const { instance, frames } = context();
    const canonical = document();
    const calls = [];
    instance.rpc = async (method, values) => { calls.push({ method, values }); return canonical; };

    await instance.syncAuthoringDocument();

    assert.deepEqual(calls, [{ method: "studio_open", values: { definition_ref: "draft" } }]);
    assert.equal(instance.state.doc.revision, 2);
    assert.equal(instance.nodes.length, 7);
    assert.equal(instance.state.graph.edges.length, 6);
    assert.deepEqual(instance.state.graph, canonical.definition);
    assert.notEqual(instance.state.graph, canonical.definition);
    assert.notEqual(instance.nodes[3].config, canonical.definition.nodes[3].config);
    instance.nodes[3].config.instruction = "Continued in the GUI.";
    assert.equal(canonical.definition.nodes[3].config.instruction, "Generated inventory instructions.");
    assert.equal(instance.state.selectedId, "");
    assert.equal(instance.state.selectedEdge, -1);
    assert.equal(instance.state.dirty, false);
    assert.equal(instance.state.authoringNeedsReload, false);
    assert.equal(frames.length, 1);
});

test("create and edit results fit once per new revision and repeated reads preserve the user's viewport", async () => {
    for (const intent of ["create", "edit"]) {
        const { instance, frames } = context({ intent });
        let reads = 0;
        instance.rpc = async () => { reads++; return document(); };
        await instance.syncAuthoringDocument();
        instance.state.panX = 157;
        instance.state.panY = -23;
        instance.state.zoom = 1.2;

        await instance.syncAuthoringDocument();
        await instance.syncAuthoringDocument();

        assert.equal(reads, 1, intent);
        assert.equal(frames.length, 1, intent);
        assert.deepEqual([instance.state.panX, instance.state.panY, instance.state.zoom], [157, -23, 1.2]);
    }
});

test("dirty GUI input remains untouched when the model applied a newer stored revision", async () => {
    const { instance, frames } = context({ dirty: true });
    const input = graph("17");
    input.nodes[3].config.instruction = "Unsaved GUI change.";
    instance.state.graph = input;
    instance.rpc = async () => { assert.fail("Dirty input must not be replaced by a document read"); };

    await instance.syncAuthoringDocument();

    assert.equal(instance.state.graph, input);
    assert.equal(instance.nodes[0].config.target_qty, "17");
    assert.equal(instance.nodes[3].config.instruction, "Unsaved GUI change.");
    assert.equal(instance.state.doc.revision, 1);
    assert.equal(instance.state.dirty, true);
    assert.equal(instance.state.authoringNeedsReload, true);
    assert.equal(frames.length, 0);
});

test("GUI edits made during the canonical read are preserved when its response arrives", async () => {
    const { instance, frames } = context();
    const response = deferred();
    instance.rpc = () => response.promise;
    const pending = instance.syncAuthoringDocument();
    const edited = graph("19");
    instance.state.graph = edited;
    instance.state.dirty = true;
    response.resolve(document());

    await pending;

    assert.equal(instance.state.graph, edited);
    assert.equal(instance.nodes[0].config.target_qty, "19");
    assert.equal(instance.state.doc.revision, 1);
    assert.equal(instance.state.authoringNeedsReload, true);
    assert.equal(frames.length, 0);
});

test("an in-flight read cannot restore the old document after navigation to another request", async () => {
    const { instance, frames } = context();
    const response = deferred();
    instance.rpc = () => response.promise;
    const pending = instance.syncAuthoringDocument();
    instance.authoringEpoch++;
    instance.state.doc = { ref: "another-draft", revision: 5 };
    instance.state.authoring = { request_ref: "another-request", definition_ref: "another-draft", patches: [] };
    response.resolve(document());

    await pending;

    assert.equal(instance.state.doc.ref, "another-draft");
    assert.equal(instance.state.doc.revision, 5);
    assert.equal(instance.state.authoring.request_ref, "another-request");
    assert.equal(frames.length, 0);
});

test("a stale running poll cannot overwrite an acknowledged cancellation or restart polling", async () => {
    const { instance, timers } = context();
    instance.state.authoring.status = "running";
    const stalePanel = copy(instance.state.authoring);
    const response = deferred();
    instance.rpc = () => response.promise;
    const pending = instance.pollAuthoring();
    instance.authoringEpoch++;
    instance.state.authoring.status = "cancelled";
    response.resolve(stalePanel);

    await pending;

    assert.equal(instance.state.authoring.status, "cancelled");
    assert.equal(instance.state.doc.revision, 1);
    assert.equal(timers.length, 0);
});

test("reverted revisions render their canonical graph and schedule one fit", async () => {
    const { instance, frames } = context({ revision: 2, intent: "edit" });
    instance.state.authoring.patches[0].status = "reverted";
    instance.state.authoring.patches[0].reverted_revision = 3;
    instance.rpc = async () => document(3, graph("14"));

    await instance.syncAuthoringDocument();
    await instance.syncAuthoringDocument();

    assert.equal(instance.state.doc.revision, 3);
    assert.equal(instance.nodes[0].config.target_qty, "14");
    assert.equal(frames.length, 1);
});

test("proxy-shaped definitions use the actual JSON-copy path without cloning a proxy directly", async () => {
    const { instance } = context();
    const definition = new Proxy(graph(), {});
    assert.throws(() => structuredClone(definition), { name: "DataCloneError" });
    instance.rpc = async () => document(2, definition);

    await instance.syncAuthoringDocument();

    assert.equal(instance.nodes.length, 7);
    assert.deepEqual(instance.state.graph, graph());
    assert.notEqual(instance.state.graph, definition);
});

function environments(instance) {
    instance.state.storeRef = "store";
    instance.state.environmentRef = "old-environment";
    instance.state.catalog.environments = ["old-environment", "authoring-environment", "task-environment", "chosen-environment"]
        .map((ref) => ({ ref, store_ref: "store", configured: true }));
}

function authoringDocument() {
    return {
        ...document(),
        authoring: {
            request_ref: "request", definition_ref: "draft", intent: "edit", status: "succeeded",
            mode: "apply_within_scope", request_text: "Restore this request.", environment_ref: "authoring-environment",
            patches: [{ patch_ref: "patch", status: "applied", applied_revision: 2 }],
        },
    };
}

test("opening a definition restores the authorized environment bound to its authoring request", () => {
    const { instance } = context();
    environments(instance);
    const restored = authoringDocument();

    instance.setDocument(restored);
    instance.selectDocumentTask(restored);
    assert.equal(instance.state.environmentRef, "old-environment", "Metadata alone must not restore an environment");
    instance.restoreAuthoring(restored);

    assert.equal(instance.state.environmentRef, "authoring-environment");
    assert.equal(instance.state.authoringText, "Restore this request.");
});

test("the selected native task environment outranks an older authoring environment on reconnect", () => {
    const { instance } = context();
    environments(instance);
    const restored = authoringDocument();
    restored.evaluation_task = {
        ref: "native-task", status: "waiting", draft_revision: 2, runs: [], environment_ref: "task-environment",
    };

    instance.setDocument(restored);
    instance.selectDocumentTask(restored);
    instance.restoreAuthoring(restored);

    assert.equal(instance.state.task.ref, "native-task");
    assert.equal(instance.state.environmentRef, "task-environment");
});

test("restoration never selects an environment absent from the authorized catalog", () => {
    const { instance } = context();
    environments(instance);
    const restored = authoringDocument();
    restored.evaluation_task = { ref: "native-task", status: "waiting", runs: [], environment_ref: "foreign-environment" };
    instance.setDocument(restored);
    instance.selectDocumentTask(restored);
    instance.restoreAuthoring(restored);
    assert.equal(instance.state.environmentRef, "authoring-environment");

    restored.authoring.environment_ref = "removed-environment";
    instance.state.environmentRef = "chosen-environment";
    instance.restoreAuthoring(restored);
    assert.equal(instance.state.environmentRef, "chosen-environment");
});

test("regular metadata refreshes and applied-result polling preserve an explicit environment selection", async () => {
    const { instance } = context();
    environments(instance);
    const refreshed = authoringDocument();
    instance.state.environmentRef = "chosen-environment";
    instance.state.task = { ref: "native-task", environment_ref: "task-environment" };

    instance.setDocument(refreshed);
    assert.equal(instance.state.environmentRef, "chosen-environment");
    instance.state.authoring.patches[0].applied_revision = 3;
    const applied = { ...authoringDocument(), revision: 3 };
    applied.authoring.patches[0].applied_revision = 3;
    instance.rpc = async () => applied;
    await instance.syncAuthoringDocument();

    assert.equal(instance.state.doc.revision, 3);
    assert.equal(instance.state.environmentRef, "chosen-environment");
});

test("request input enforces the server's 1600-character boundary before saving or sending", async () => {
    const { instance } = context();
    environments(instance);
    instance.state.environmentRef = "authoring-environment";
    instance.state.authoringIntent = "edit";
    instance.state.authoringText = "요".repeat(1600);
    assert.equal(instance.canRequestAuthoring, true);
    instance.state.authoringText += "청";
    assert.equal(instance.canRequestAuthoring, false);
    instance.saveDocument = async () => assert.fail("An oversized request must not save the canvas");
    instance.mutate = async () => assert.fail("An oversized request must not reach the request API");

    await instance.requestAuthoring();

    assert.match(instance.state.error, /1,600/);
    assert.equal(instance.state.busy, false);
    const xml = fs.readFileSync(filename.replace(/studio\.js$/, "studio.xml"), "utf8");
    const input = xml.match(/<textarea\b[^>]*aria-label="자연어 제작 요청"[^>]*>/)?.[0];
    assert.ok(input);
    assert.match(input, /maxlength="1600"/);
});

test("a cancelled started request keeps readonly polling until execution and usage close", async () => {
    const { instance, timers } = context();
    instance.state.authoring = {
        request_ref: "request", definition_ref: "draft", status: "cancelled", execution_kind: "real",
        cancelled_at: "2026-11-07T09:00:00Z", finished_at: null, patches: [],
    };
    const calls = [];
    instance.rpc = async (method, values) => { calls.push({ method, values }); return copy(instance.state.authoring); };

    assert.equal(instance.authoringRunning, true);
    await instance.pollAuthoring();

    assert.deepEqual(calls, [{ method: "studio_authoring_read", values: { request_ref: "request" } }]);
    assert.equal(instance.authoringRunning, true);
    assert.equal(timers.length, 1);
    assert.equal(timers[0].delay, 1500);
});

test("the final cancellation acknowledgment stops polling once finished_at is received", async () => {
    const { instance, timers } = context();
    instance.state.authoring = {
        request_ref: "request", definition_ref: "draft", status: "cancelled", execution_kind: "real",
        cancelled_at: "2026-11-07T09:00:00Z", finished_at: null, patches: [],
    };
    instance.rpc = async () => ({ ...instance.state.authoring, finished_at: "2026-11-07T09:00:03Z" });

    assert.equal(instance.authoringRunning, true);
    await instance.pollAuthoring();

    assert.equal(instance.authoringRunning, false);
    assert.equal(timers.length, 0);
});

test("cancelling an unstarted queued request stops without waiting for a nonexistent worker", async () => {
    const { instance, timers } = context();
    instance.state.authoring = {
        request_ref: "request", definition_ref: "draft", status: "cancelled", execution_kind: null,
        cancelled_at: "2026-11-07T09:00:00Z", finished_at: null, patches: [],
    };
    instance.rpc = async () => copy(instance.state.authoring);

    assert.equal(instance.authoringRunning, false);
    await instance.pollAuthoring();

    assert.equal(instance.authoringRunning, false);
    assert.equal(timers.length, 0);
});

function controlGraph() {
    return { schema_version: 4, workflow_type: "inventory_replenishment", layout: {}, edges: [], nodes: [
        { id: "condition", kind: "condition", config: { predicate: "stock_shortage" } },
        { id: "agent-a", kind: "agent", config: { instruction: "A" } },
        { id: "agent-b", kind: "agent", config: { instruction: "B" } },
        { id: "verify", kind: "verify", config: { evaluator: "native_stock_target@1" } },
        { id: "wait", kind: "wait", config: { interval_seconds: 30, max_rechecks: 3 } },
        { id: "end", kind: "end", config: {} },
    ] };
}

test("adding a control node upgrades that draft while regular legacy nodes keep schema3", () => {
    const { instance } = context();
    instance.state.undo = [];
    instance.addNode({ kind: "agent", default_config: { instruction: "Legacy" } });
    assert.equal(instance.state.graph.schema_version, 3);
    instance.addNode({ kind: "condition", default_config: { predicate: "purchase_budget" } });
    assert.equal(instance.state.graph.schema_version, 4);
    assert.deepEqual(instance.outputPorts(instance.selectedNode).map((port) => port.key), ["within", "exceeded"]);
    instance.addNode({ kind: "wait", default_config: { interval_seconds: 30, max_rechecks: 3 } });
    assert.deepEqual(instance.outputPorts(instance.selectedNode).map((port) => port.key), ["done", "recheck", "exhausted"]);
});

test("explicit output ports support branching and merged incoming edges without duplicate source-port fanout", () => {
    const { instance } = context();
    instance.state.graph = controlGraph();
    instance.state.undo = [];
    for (const [from, port, to] of [["condition", "shortage", "agent-a"], ["condition", "sufficient", "agent-b"], ["agent-a", "proposed", "verify"], ["agent-b", "proposed", "verify"]]) {
        Object.assign(instance.state, { connectFrom: from, connectPort: port, connectTo: to });
        instance.connectNodes();
    }
    assert.equal(instance.state.graph.edges.length, 4);
    assert.equal(instance.state.graph.edges.filter((edge) => edge.to === "verify").length, 2);
    Object.assign(instance.state, { connectFrom: "condition", connectPort: "shortage", connectTo: "agent-b" });
    instance.connectNodes();
    assert.equal(instance.state.graph.edges.length, 4);
    assert.match(instance.state.error, /이미 연결/);
});

test("each condition output has a distinct wire anchor and readable port label", () => {
    const { instance } = context();
    instance.state.graph = controlGraph();
    const a = { from: "condition", port: "shortage", to: "agent-a" };
    const b = { from: "condition", port: "sufficient", to: "agent-b" };
    assert.notEqual(instance.edgePath(a), instance.edgePath(b));
    assert.equal(instance.outputY(instance.nodes[0], "sufficient") - instance.outputY(instance.nodes[0], "shortage"), 24);
    assert.match(instance.edgeLabel(a), /보충·입고 확인 필요/);
    assert.match(instance.edgeLabel(b), /목표 충족/);
    assert.doesNotMatch(instance.edgePath(a), /undefined|NaN/);
});

test("branch highlighting follows the received selected port rather than inventory guesses", () => {
    const { instance } = context({ revision: 2 });
    instance.state.graph = controlGraph();
    instance.state.task = { draft_revision: 2, status: "active", runs: [{ node_events: [
        { phase: "workflow.node.start", node_ref: "condition" },
        { phase: "workflow.node.end", node_ref: "condition", output: { predicate: "stock_shortage", port: "sufficient", inputs: { free: 12, target: 12 } } },
        { phase: "workflow.node.start", node_ref: "agent-b" },
    ] }] };
    assert.equal(instance.edgeRouteState({ from: "condition", port: "sufficient", to: "agent-b" }), "taken");
    assert.equal(instance.edgeRouteState({ from: "condition", port: "shortage", to: "agent-a" }), "dormant");
    assert.equal(instance.nodeStateLabel(instance.nodes[1]), "미실행");
    assert.equal(instance.nodeStateLabel(instance.nodes[2]), "실행 중");
    instance.state.dirty = true;
    assert.equal(instance.edgeRouteState({ from: "condition", port: "sufficient", to: "agent-b" }), "");
});

test("timer exhaustion remains event waiting and does not render a successful wait node", () => {
    const { instance } = context({ revision: 2 });
    instance.state.graph = controlGraph();
    instance.state.task = { draft_revision: 2, status: "waiting", workflow_control: { state: "event_wait", timer_count: 3, max_rechecks: 3, next_check_at: null }, runs: [{ node_events: [
        { phase: "workflow.node.end", node_ref: "wait", output: { port: "exhausted", epoch: 4, timer_count: 3, state: "event_wait", next_check_at: null } },
    ] }] };
    assert.equal(instance.nodeResults.wait.waiting, true);
    assert.equal(instance.nodeStateLabel(instance.nodes.find((node) => node.id === "wait")), "재확인·도착 대기");
    assert.equal(instance.edgeRouteState({ from: "wait", port: "exhausted", to: "end" }), "deferred");
    assert.match(instance.taskDescription, /목표 달성으로 처리하지 않습니다/);
    assert.notEqual(instance.taskTitle, "목표 재고 확인 완료");
});

test("wait configuration stores integer values for the shared strict compiler", () => {
    const { instance } = context();
    instance.state.graph = controlGraph(); instance.state.undo = []; instance.state.selectedId = "wait";
    instance.changeIntegerConfig("interval_seconds", { target: { value: "45" } });
    instance.changeIntegerConfig("max_rechecks", { target: { value: "5" } });
    assert.deepEqual(instance.selectedNode.config, { interval_seconds: 45, max_rechecks: 5 });
    instance.changeIntegerConfig("max_rechecks", { target: { value: "1.5" } });
    assert.equal(instance.selectedNode.config.max_rechecks, 5);
});

test("control test requests carry the selected case while legacy requests keep their original contract", async () => {
    for (const schema of [3, 4]) {
        const { instance } = context();
        environments(instance);
        const definition = schema === 4 ? controlGraph() : graph();
        const stored = document(2, definition);
        stored.current_compilation = { valid: true, revision: 2, stale: false };
        instance.setDocument(stored); instance.state.caseKind = "over_budget";
        instance.saveDocument = async () => stored;
        instance.rpc = async () => stored;
        let sent;
        instance.mutate = async (_intent, method, values) => { assert.equal(method, "studio_test"); sent = values; return { ...stored, evaluation_task: { ref: "task", status: "succeeded", runs: [] } }; };
        await instance.test();
        assert.equal(sent.case_kind, schema === 4 ? "over_budget" : undefined);
    }
});

test("authoring connection differences include the changed source-port meaning", () => {
    const { instance } = context();
    instance.state.graph = controlGraph();
    const before = instance.authoringValue([{ from: "condition", port: "shortage", to: "agent-a" }], "connections");
    const after = instance.authoringValue([{ from: "condition", port: "sufficient", to: "agent-a" }], "connections");
    assert.match(before, /보충·입고 확인 필요/);
    assert.match(after, /목표 충족/);
    assert.notEqual(before, after);
});

test("newer no-call observations replace old paid-run highlights without inventing execution", () => {
    const { instance } = context({ revision: 2 });
    instance.state.graph = controlGraph();
    instance.state.task = {
        draft_revision: 2, status: "waiting", workflow_control: { wait_node_ref: "wait", state: "exhausted", timer_count: 3, max_rechecks: 3 },
        runs: [{ node_events: [{ phase: "workflow.node.end", node_ref: "agent-a", output: { action: "order" } }] }],
        control_events: [
            { kind: "replenishment.workflow.run_started", payload: { run_ref: "old-run" } },
            { kind: "replenishment.workflow.parked", payload: { port: "recheck" } },
            { kind: "replenishment.workflow.observation", payload: {
                port: "exhausted", state: "exhausted", model_calls_delta: 0,
                route: { node_refs: ["condition", "wait"], wait_node_ref: "wait", branches: [{ node_ref: "condition", predicate: "stock_shortage", port: "shortage" }] },
            } },
        ],
    };
    assert.equal(instance.nodeResults["agent-a"], undefined);
    assert.equal(instance.nodeResults.condition.observed, true);
    assert.equal(instance.nodeResults.condition.port, "shortage");
    assert.equal(instance.nodeStateLabel(instance.nodes[0]), "서버 확인");
    assert.equal(instance.nodeStateLabel(instance.nodes[1]), "미실행");
    assert.equal(instance.nodeResults.wait.waiting, true);
    assert.match(instance.taskDescription, /자동 재확인 상한/);
});

test("a newer started Run supersedes old observation highlights", () => {
    const { instance } = context({ revision: 2 });
    instance.state.graph = controlGraph();
    instance.state.task = {
        draft_revision: 2, status: "waiting",
        runs: [{ node_events: [{ phase: "workflow.node.start", node_ref: "agent-b" }] }],
        control_events: [
            { kind: "replenishment.workflow.observation", payload: { route: { node_refs: ["wait"], branches: [] }, port: "recheck" } },
            { kind: "replenishment.workflow.run_started", payload: { run_ref: "new-run" } },
        ],
    };
    assert.equal(instance.latestControlObservation, null);
    assert.equal(instance.nodeResults.wait, undefined);
    assert.equal(instance.nodeStateLabel(instance.nodes[2]), "실행 중");
});

test("the persistent recheck backedge uses an outside lane", () => {
    const { instance } = context();
    instance.state.graph = controlGraph();
    instance.state.graph.layout = { condition: { x: 40, y: 80 }, "agent-a": { x: 320, y: 80 }, "agent-b": { x: 40, y: 300 }, verify: { x: 320, y: 300 }, wait: { x: 600, y: 300 }, end: { x: 600, y: 520 } };
    const wire = instance.edgePath({ from: "wait", port: "recheck", to: "condition" });
    assert.match(wire, /Q 880 32, 856 32/);
    assert.doesNotMatch(wire, /undefined|NaN/);
});

test("three accepted cases explain a duplicate execution-environment publication blocker", () => {
    const { instance } = context();
    instance.state.doc.case_coverage = [
        { case_kind: "replenishment", accepted: true, environment_ref: "same-environment" },
        { case_kind: "sufficient", accepted: true, environment_ref: "same-environment" },
        { case_kind: "over_budget", accepted: true, environment_ref: "budget-environment" },
    ];
    assert.equal(instance.coverageEnvironmentConflict, true);
    instance.state.doc.case_coverage[1].environment_ref = "sufficient-environment";
    assert.equal(instance.coverageEnvironmentConflict, false);
    instance.state.doc.case_coverage[1].environment_ref = "same-environment";
    instance.state.doc.case_coverage[1].accepted = false;
    assert.equal(instance.coverageEnvironmentConflict, false);
    const xml = fs.readFileSync(filename.replace(/studio\.js$/, "studio.xml"), "utf8");
    assert.match(xml, /각 사례는 서로 다른 실행 환경에서 시험합니다/);
    assert.match(xml, /t-if="this.coverageEnvironmentConflict"/);
});

test("expression roles and nested body/exhaustion ports remain editable in the actual GUI methods", () => {
    const { instance } = context();
    instance.state.graph = { schema_version: 5, nodes: [
        { id: "outer", kind: "loop", config: { parent_loop: null, max_iterations: 2 } },
        { id: "inner", kind: "loop", config: { parent_loop: "outer", max_iterations: 2 } },
        { id: "wait", kind: "wait", config: { interval_seconds: 5, max_rechecks: 4 } },
        { id: "stock", kind: "condition", config: { role: "stock_shortage", expression: "inventory.free < 12" } },
    ], edges: [], layout: {} };
    instance.state.undo = [];
    assert.deepEqual(instance.outputPorts(instance.nodes[3]).map((item) => item.key), ["shortage", "sufficient"]);
    assert.deepEqual(instance.outputPorts(instance.nodes[0]).map((item) => item.key), ["body", "exhausted"]);
    instance.selectNode("inner");
    instance.changeIntegerConfig("max_iterations", { target: { value: "3" } });
    assert.equal(instance.nodes[2].config.max_rechecks, 6);
    assert.equal(instance.nodes[1].config.parent_loop, "outer");
    instance.addNode({ kind: "read", default_config: { tool_key: "read_replenishment_inventory" } });
    assert.equal(instance.state.graph.schema_version, 5);
});

test("a revisited nested node highlights both actually taken outputs and exposes its visit count", () => {
    const { instance } = context();
    instance.state.graph = { schema_version: 5, nodes: [{ id: "inner", kind: "loop", config: {} }], edges: [], layout: {} };
    instance.state.task = { draft_revision: 1, status: "waiting", runs: [{ node_events: [
        { payload: { node_ref: "inner", phase: "workflow.node.end", visit: 1, output: { port: "exhausted" } } },
        { payload: { node_ref: "inner", phase: "workflow.node.start", visit: 2 } },
        { payload: { node_ref: "inner", phase: "workflow.node.end", visit: 2, output: { port: "body" } } },
    ] }] };
    assert.equal(instance.edgeRouteState({ from: "inner", port: "exhausted", to: "outer" }), "taken");
    assert.equal(instance.edgeRouteState({ from: "inner", port: "body", to: "read" }), "taken");
    assert.equal(instance.nodeStateLabel(instance.nodes[0]), "실행됨 · 2회");
});

test("expression validation cannot apply a stale result after the selected expression changes", async () => {
    const { instance } = context();
    instance.state.graph.schema_version = 5;
    instance.state.graph.nodes = [{ id: "stock", kind: "condition", config: { role: "stock_shortage", expression: "inventory.free < 12" } }];
    instance.selectNode("stock");
    const waiting = deferred();
    instance.rpc = () => waiting.promise;
    const work = instance.validateExpression();
    instance.nodes[0].config.expression = "inventory.free < 10";
    waiting.resolve({ valid: true });
    await work;
    assert.equal(instance.state.expressionValidation, null);
    instance.rpc = async () => ({ valid: false, code: "inventory_expression_type_or_operation" });
    await instance.validateExpression();
    assert.equal(instance.state.expressionValidation.valid, false);
});
