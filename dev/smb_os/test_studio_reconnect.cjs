const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../../custom_addons/agentic_smb_replenishment/static/src/studio/studio.js'), 'utf8');
const body = source.match(/    selectDocumentTask\(doc\) \{([\s\S]*?)\n    \}/)?.[1];
assert.ok(body, 'Test must execute the real client selection method');
const select = new Function('doc', body);
const completedTrial = { status: 'succeeded' };
const completedPublished = { status: 'succeeded' };
const finishingTrial = { status: 'succeeded', runs: [{ status: 'running' }] };
const finishingPublished = { status: 'succeeded', runs: [{ status: 'running' }] };
const newerTrial = { status: 'succeeded', draft_revision: 5 };
const olderPublished = { status: 'succeeded', draft_revision: 2 };
const activeTrial = { status: 'active' };
const activePublished = { status: 'active' };
const cases = [
    [{ evaluation_task: completedTrial }, completedTrial, 'evaluation'],
    [{ evaluation_task: completedTrial, execution_task: completedPublished }, completedPublished, 'published'],
    ...['active', 'waiting'].map(status => {
        const trial = { status };
        return [{ evaluation_task: trial, execution_task: completedPublished }, trial, 'evaluation'];
    }),
    ...['active', 'waiting'].map(status => {
        const execution = { status };
        return [{ evaluation_task: completedTrial, execution_task: execution }, execution, 'published'];
    }),
    [{ evaluation_task: finishingTrial, execution_task: completedPublished }, finishingTrial, 'evaluation'],
    [{ evaluation_task: completedTrial, execution_task: finishingPublished }, finishingPublished, 'published'],
    [{ evaluation_task: activeTrial, execution_task: finishingPublished }, activeTrial, 'evaluation'],
    [{ evaluation_task: finishingTrial, execution_task: activePublished }, activePublished, 'published'],
    [{ revision: 5, evaluation_task: newerTrial, execution_task: olderPublished }, newerTrial, 'evaluation'],
    [{ revision: 5, evaluation_task: { ...newerTrial, draft_revision: 2 }, execution_task: olderPublished }, olderPublished, 'published'],
    [{}, undefined, 'evaluation'],
];
for (const [document, expectedTask, expectedMode] of cases) {
    let polls = 0;
    const instance = { state: {}, schedulePoll() { polls++; } };
    select.call(instance, document);
    assert.equal(instance.state.task, expectedTask);
    assert.equal(instance.state.taskMode, expectedMode);
    assert.equal(polls, 1);
}
const state = new Proxy({}, {
    get(target, key) {
        const value = target[key];
        return value && typeof value === 'object' ? new Proxy(value, {}) : value;
    },
});
select.call({ state, schedulePoll() {} }, { execution_task: completedPublished });
assert.notEqual(state.task, completedPublished, 'Reactive state must not expose the raw RPC object');
assert.equal(state.taskMode, 'published');
console.log(JSON.stringify({ passed: true, cases: cases.length + 1, actual_client_method: 'selectDocumentTask', reactive_state_case: true }));
