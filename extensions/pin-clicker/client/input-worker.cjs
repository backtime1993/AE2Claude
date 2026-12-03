'use strict';
const fs = require('fs');
const path = require('path');
const methods = new Set([
    'sendInputClick', 'sendInputDrag', 'sendKeySequence', 'focusAEWindow',
    'enumerateAEWindows', 'enumerateAETopWindows', 'dismissAEScriptDialogs', 'getAEWindowRect'
]);

async function main() {
    const input = fs.readFileSync(0, 'utf8');
    if (Buffer.byteLength(input) > 65536) throw new Error('Input request is too large');
    const request = JSON.parse(input);
    if (Number(process.versions.node.split('.')[0]) < 18 || Number(process.versions.napi || 0) < 8) {
        throw new Error('Input worker requires Node 18+ and N-API 8+');
    }
    if (request.method !== 'probe' && !methods.has(request.method)) throw new Error('Unknown input method');
    const koffi = require(path.join(__dirname, '..', 'node_modules', 'koffi'));
    // node.exe is normally DPI-unaware. The CEP API accepts physical pixels,
    // so opt this one-shot worker's main thread into per-monitor coordinates.
    const user32 = koffi.load('user32.dll');
    const setDpi = user32.func('intptr_t SetThreadDpiAwarenessContext(intptr_t)');
    if (!setDpi(-4) && !setDpi(-3)) {
        throw new Error('Cannot enable per-monitor DPI awareness for external input');
    }
    const createNative = require('./input-native.cjs');
    const args = Array.isArray(request.args) ? request.args : [];
    const guarded = require('./input-budget.cjs').checkBudget(request.method, args);
    const run = track => {
        const runtime = createNative(koffi, track, request.hostSeries);
        return request.method === 'probe'
            ? { napi: Number(process.versions.napi), nodeMajor: Number(process.versions.node.split('.')[0]) }
            : runtime[request.method](...args);
    };
    let result;
    if (guarded) {
        // Write intent before a down, acknowledge an up only after SendInput.
        const fd = fs.openSync(request.journal, 'a');
        const record = Buffer.alloc(2);
        try {
            result = await run((control, down) => {
                record.writeInt16LE(down ? control : -control);
                if (fs.writeSync(fd, record) !== record.length) throw new Error('Incomplete input journal write');
            });
        } finally { fs.closeSync(fd); }
    } else {
        result = await run();
    }
    process.stdout.write(JSON.stringify({ ok: true, result }));
}
main().catch(function (error) {
    process.stdout.write(JSON.stringify({ ok: false, error: error.message || String(error) }));
});
