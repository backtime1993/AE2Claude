'use strict';
const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const createRuntime = require('../extensions/pin-clicker/client/input-runtime.cjs');
const root = path.resolve(__dirname, '../extensions/pin-clicker');
const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'pinclicker-config-'));
const { spawnSync } = require('child_process');
const fixture = path.join(__dirname, 'pinclicker_fault_fixture.cjs');
const { supervise } = require('../extensions/pin-clicker/client/input-guard.cjs');
async function run() {
    assert.throws(() => createRuntime(temporary, { napi: 7 }), /requires input-runtime.json/);
    fs.writeFileSync(path.join(temporary, 'input-runtime.json'), JSON.stringify({ nodeExecutable: 'node' }));
    assert.throws(() => createRuntime(temporary, { napi: 7 }), /existing absolute executable/);
    const native = createRuntime(root, { napi: 8 });
    fs.writeFileSync(path.join(temporary, 'input-runtime.json'), JSON.stringify({ nodeExecutable: process.execPath }));
    const external = createRuntime(temporary, { napi: 7 });
    assert.equal(native.backend, 'in-process');
    assert.equal(external.backend, 'external-node');
    const user32 = require(path.join(root, 'node_modules/koffi')).load('user32.dll');
    const setDpi = user32.func('intptr_t SetThreadDpiAwarenessContext(intptr_t)');
    const previous = setDpi(-4) || setDpi(-3);
    assert.ok(previous);
    try { assert.deepEqual(external.getAEWindowRect(), native.getAEWindowRect()); }
    finally { setDpi(previous); }
    assert.deepEqual(external.sendKeySequence([], {}), { ok: true, keys: 0 });
    const cp = require('child_process');
    const spawn = cp.spawnSync;
    try {
        cp.spawnSync = (_exe, ...args) => spawn(path.join(temporary, 'missing-node.exe'), ...args);
        assert.throws(() => external.getAEWindowRect(), /ENOENT/);
    } finally { cp.spawnSync = spawn; }
    console.log('PASS: previously probed external executable becomes unavailable');
    console.log('PASS: missing/invalid configuration, native/external loading, window parity and empty key sequence');
    const { checkBudget } = require('../extensions/pin-clicker/client/input-budget.cjs');
    for (const [method, args] of [
        ['sendInputClick', [0, 0, {holdMs: 30000}]],
        ['sendInputDrag', [0, 0, 1, 1, {segments: 40000, segMs: 0}]],
        ['sendKeySequence', [[{vk: 17}, {vk: 17, up: true}], {betweenMs: 16000}]]
    ]) {
        assert.throws(() => checkBudget(method, args), /time budget/);
        assert.throws(() => external[method](...args), /time budget/);
        const trace = path.join(temporary, method + '-budget');
        const rejected = spawnSync(process.execPath, [fixture], {
            input: JSON.stringify({method, args}), encoding: 'utf8', env: {...process.env, PIN_TEST_TRACE: trace}
        });
        assert.match(JSON.parse(rejected.stdout).error, /time budget/);
        assert.equal(fs.existsSync(trace), false);
    }
    const noDpiTrace = path.join(temporary, 'no-dpi');
    const noDpi = spawnSync(process.execPath, [fixture], {
        input: JSON.stringify({method: 'sendInputClick', args: [1, 1, {}]}), encoding: 'utf8',
        env: {...process.env, PIN_TEST_TRACE: noDpiTrace, PIN_TEST_DPI_FAILURE: '1'}
    });
    assert.match(JSON.parse(noDpi.stdout).error, /per-monitor DPI awareness/);
    assert.equal(fs.existsSync(noDpiTrace), false);
    for (const fault of ['exit', 'timeout']) {
        for (const [method, args, control, releases] of [
            ['sendInputClick', [1, 1, {}], 256, [256]],
            ['sendInputDrag', [1, 1, 2, 2, {button: 'middle'}], 257, [257]],
            ['sendKeySequence', [[{vk: 17}, {vk: 65}, {vk: 65, up: true}, {vk: 17, up: true}], {}], 65, [65, 17]]
        ]) {
            const trace = path.join(temporary, method + '-' + fault);
            Object.assign(process.env, {PIN_TEST_TRACE: trace, PIN_TEST_CONTROL: String(control), PIN_TEST_FAULT: fault});
            const recover = k => fs.appendFileSync(trace, 'release ' + k + '\n');
            assert.throws(() => supervise({method, args}, fixture, recover, 2000),
                fault === 'timeout' ? /ETIMEDOUT/ : /exit 17/);
            const events = fs.readFileSync(trace, 'utf8').trim().split(/\r?\n/);
            assert.ok(events.includes('event ' + control + ' true'), events);
            assert.deepEqual(events.filter(s => s.startsWith('release ')), releases.map(k => 'release ' + k));
        }
    }
    console.log('PASS: preflight before input, post-exit and post-timeout releases for click, drag and chord');
}
run().catch(error => { console.error(error); process.exitCode = 1; }).finally(() => {
    fs.rmSync(temporary, { recursive: true, force: true });
});
