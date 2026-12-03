'use strict';
const fs = require('fs');
const path = require('path');
const childProcess = require('child_process');
const { checkBudget, WORKER_TIMEOUT_MS } = require('./input-budget.cjs');
const { readWorker } = require('./input-guard.cjs');
const methods = [
    'sendInputClick', 'sendInputDrag', 'sendKeySequence', 'focusAEWindow',
    'enumerateAEWindows', 'enumerateAETopWindows', 'dismissAEScriptDialogs', 'getAEWindowRect'
];

module.exports = function createRuntime(extensionRoot, options) {
    const napi = options && options.napi != null ? options.napi : Number(process.versions.napi || 0);
    const hostSeries = options && options.hostSeries;
    if (napi >= 8) {
        const native = require('./input-native.cjs')(require(path.join(extensionRoot, 'node_modules', 'koffi')), null, hostSeries);
        native.backend = 'in-process';
        return native;
    }
    const configPath = path.join(extensionRoot, 'input-runtime.json');
    if (!fs.existsSync(configPath)) {
        throw new Error('CEP N-API ' + napi + ' requires input-runtime.json with an absolute nodeExecutable (Node 18+).');
    }
    const config = JSON.parse(fs.readFileSync(configPath, 'utf8'));
    const executable = config.nodeExecutable;
    if (typeof executable !== 'string' || !path.isAbsolute(executable) || !fs.existsSync(executable)) {
        throw new Error('input-runtime.json nodeExecutable must name an existing absolute executable.');
    }
    function call(method, args) {
        const guarded = checkBudget(method, args);
        const entry = guarded ? 'input-guard.cjs' : 'input-worker.cjs';
        const deadline = Date.now() + WORKER_TIMEOUT_MS;
        const result = childProcess.spawnSync(executable, [path.join(__dirname, entry)], {
            input: JSON.stringify({ method, args, hostSeries, deadline }), encoding: 'utf8', windowsHide: true,
            // The supervisor bounds the child itself and must survive its timeout.
            timeout: WORKER_TIMEOUT_MS, maxBuffer: 2 * 1024 * 1024,
            env: Object.assign({}, process.env, { NODE_OPTIONS: '', NODE_PATH: '' })
        });
        return readWorker(result);
    }
    const probe = call('probe', []);
    if (!probe || probe.napi < 8 || probe.nodeMajor < 18) throw new Error('Input worker requires Node 18+ and N-API 8+.');
    const runtime = { backend: 'external-node' };
    methods.forEach(function (method) {
        runtime[method] = function () { return call(method, Array.prototype.slice.call(arguments)); };
    });
    return runtime;
};
