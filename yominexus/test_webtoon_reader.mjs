import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
import test from 'node:test';

// Exercise the actual lookup function with controlled network responses. No
// browser session, credentials or Jellyfin state is needed for these failures.
const source = readFileSync(new URL('./bridge-webtoon.js', import.meta.url), 'utf8');
const start = source.indexOf('        async function discoverNavigation(');
const end = source.indexOf('        retry.onclick =', start);
assert.ok(start >= 0 && end > start);
const lookup = source.slice(start, end);
const first = 'a'.repeat(32), second = 'b'.repeat(32), third = 'c'.repeat(32);
const middle = {previousId: first, nextId: third, position: 2, total: 3};
const response = value => ({json: async () => value});

function harness(loadComicPage) {
    return new Function('loadComicPage', 'initialId', `
        const dialog = {open: true};
        let navigationController, activeId = initialId, navigation = null, navigationError = false;
        const syncNavigation = () => {};
        ${lookup}
        return {run: discoverNavigation,
            setActive: id => {activeId = id; navigation = null;},
            state: () => ({navigation, navigationError})};
    `)(loadComicPage, second);
}

test('transient failure is retried without losing the next chapter', async () => {
    let calls = 0;
    const reader = harness(async () => {
        if (++calls === 1) throw new Error('temporary network failure');
        return response(middle);
    });
    await reader.run(second);
    assert.equal(calls, 2);
    assert.deepEqual(reader.state(), {navigation: middle, navigationError: false});
});

test('persistent failure exposes a retry state; manual retry recovers', async () => {
    let failing = true;
    const reader = harness(async () => {
        if (failing) throw new Error('offline');
        return response(middle);
    });
    await reader.run(second);
    assert.equal(reader.state().navigationError, true);
    failing = false;
    await reader.run(second);
    assert.deepEqual(reader.state(), {navigation: middle, navigationError: false});
});

test('a late response from the previous chapter cannot overwrite navigation', async () => {
    let release;
    const reader = harness(async id => id === second
        ? new Promise(resolve => {release = resolve;})
        : response({previousId: second, nextId: null, position: 3, total: 3}));
    const earlier = reader.run(second);
    reader.setActive(third);
    await reader.run(third);
    release(response(middle));
    await earlier;
    assert.equal(reader.state().navigation.nextId, null);
    assert.equal(reader.state().navigation.position, 3);
    assert.equal(reader.state().navigationError, false);
});

test('malformed navigation becomes retryable instead of a false end of series', async () => {
    const reader = harness(async () => response({nextId: 'invalid', previousId: null}));
    await reader.run(second);
    assert.equal(reader.state().navigationError, true);
    assert.equal(reader.state().navigation, null);
});
