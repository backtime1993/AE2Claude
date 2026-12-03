'use strict';

// Run the shipped worker and guard in separate processes. Replace only the
// OS input functions; a fault here never calls the real Windows SendInput.
const fs = require('fs');
const path = require('path');
const client = '../extensions/pin-clicker/client/';
const guard = require(client + 'input-guard.cjs');
const log = line => fs.appendFileSync(process.env.PIN_TEST_TRACE, line + '\n');
let physical = false;
const fake = {
    load() { return { func(signature) {
        if (signature.includes(' SetThreadDpiAwarenessContext(')) return context => {
            physical = !process.env.PIN_TEST_DPI_FAILURE && (context === -4 || context === -3);
            return physical ? 1 : 0;
        };
        if (signature.includes(' SendInput(')) return function(count, buffer) {
            if (!physical) throw new Error('Input attempted with virtualized coordinates');
            const key = buffer.readUInt32LE(0) === 1;
            const flags = buffer.readUInt32LE(20);
            const down = key ? !(buffer.readUInt32LE(12) & 2) : !!(flags & 0x22);
            const control = key ? buffer.readUInt16LE(8) : flags & 0x60 ? guard.MIDDLE : guard.LEFT;
            log('event ' + control + ' ' + down);
            if (down && control === Number(process.env.PIN_TEST_CONTROL)) {
                if (process.env.PIN_TEST_FAULT === 'exit') process.exit(17);
                if (process.env.PIN_TEST_FAULT === 'timeout') Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0);
            }
            return count;
        };
        return () => 0;
    } }; },
    struct() {}, proto() {}
};
const koffi = require.resolve(path.resolve(__dirname, client, '../node_modules/koffi'));
require.cache[koffi] = { exports: fake };
require(client + 'input-worker.cjs');
