'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');
const { checkBudget, WORKER_TIMEOUT_MS } = require('./input-budget.cjs');

const LEFT = 256;
const MIDDLE = 257;

function readWorker(result) {
    if (result.error) throw result.error;
    if (result.status !== 0) throw new Error('Input worker failed: ' + (result.stderr || 'exit ' + result.status).trim());
    let response;
    try { response = JSON.parse(result.stdout); }
    catch (_) { throw new Error('Input worker returned invalid JSON'); }
    if (!response.ok) throw new Error(response.error || 'Input worker operation failed');
    return response.result;
}

// This process owns the journal and the already-loaded release function. Only
// the input child is terminated at its deadline. Release needs no new process.
function supervise(request, worker, release, timeout = WORKER_TIMEOUT_MS) {
    // Stop the injector first, leaving the outer CEP deadline for recovery.
    if (request.deadline != null) timeout = Math.min(timeout, request.deadline - Date.now() - 3000);
    if (timeout <= 0) throw new Error('Input worker deadline expired before dispatch');
    if (!checkBudget(request.method, request.args, timeout)) throw new Error('Unsupported guarded input operation');
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pinclicker-held-'));
    const journal = path.join(dir, 'events');
    try {
        fs.writeFileSync(journal, '');
        try {
            return readWorker(spawnSync(process.execPath, [worker], {
                input: JSON.stringify({...request, journal}), encoding: 'utf8', windowsHide: true,
                timeout, maxBuffer: 2 * 1024 * 1024
            }));
        } finally {
            const records = fs.readFileSync(journal);
            const held = new Set();
            for (let i = 0; i + 2 <= records.length; i += 2) {
                const value = records.readInt16LE(i);
                if (value > 0) held.add(value);
                else held.delete(-value);
            }
            let failure;
            for (const control of Array.from(held).reverse()) {
                try { release(control); } catch (error) { failure = error; }
            }
            if (failure) throw failure;
        }
    } finally {
        fs.rmSync(dir, {recursive: true, force: true});
    }
}

if (require.main === module) {
    try {
        const request = JSON.parse(fs.readFileSync(0, 'utf8'));
        const user32 = require('../node_modules/koffi').load('user32.dll');
        const send = user32.func('uint32 SendInput(uint32, _In_ void*, int32)');
        const result = supervise(request, path.join(__dirname, 'input-worker.cjs'), function release(control) {
            const input = Buffer.alloc(40);
            if (control === LEFT || control === MIDDLE) {
                input.writeUInt32LE(control === LEFT ? 0x0004 : 0x0040, 20);
            } else {
                input.writeUInt32LE(1, 0);
                input.writeUInt16LE(control, 8);
                input.writeUInt32LE(2, 12);
            }
            if (send(1, input, input.length) !== 1) throw new Error('Could not release input ' + control);
        });
        process.stdout.write(JSON.stringify({ok: true, result}));
    } catch (error) {
        process.stdout.write(JSON.stringify({ok: false, error: error.message}));
    }
}
module.exports = { LEFT, MIDDLE, supervise, readWorker };
