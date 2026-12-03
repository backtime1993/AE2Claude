'use strict';

// Leave time for process startup, scheduling jitter and input release.
const WORKER_TIMEOUT_MS = 30000;
const INPUT_BUDGET_MS = WORKER_TIMEOUT_MS - 5000;

function delay(options, name, fallback) {
    const value = options[name] == null ? fallback : options[name];
    if (!Number.isSafeInteger(value) || value < 0) throw new Error('Invalid input timing: ' + name);
    // Node schedules a minimum of one millisecond even for a zero delay.
    return Math.max(1, value);
}

function checkBudget(method, args, budget = INPUT_BUDGET_MS) {
    let duration;
    if (method === 'sendInputClick') {
        const options = args[2] || {};
        duration = delay(options, 'preMoveMs', 30) + delay(options, 'holdMs', 40);
    } else if (method === 'sendInputDrag') {
        const options = args[4] || {};
        const segments = options.segments == null ? 16 : options.segments;
        if (!Number.isSafeInteger(segments) || segments < 0) throw new Error('Invalid drag segments');
        duration = delay(options, 'preHoldMs', 60) + Math.max(4, segments) * delay(options, 'segMs', 12)
            + delay(options, 'postMs', 60);
    } else if (method === 'sendKeySequence') {
        duration = args[0].length * delay(args[1] || {}, 'betweenMs', 15);
    } else {
        return false;
    }
    if (duration > Math.min(INPUT_BUDGET_MS, budget)) throw new Error('Input operation exceeds the worker time budget');
    return true;
}
module.exports = { checkBudget, WORKER_TIMEOUT_MS };
