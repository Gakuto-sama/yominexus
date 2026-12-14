import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const source = readFileSync(new URL('./bridge-search.js', import.meta.url), 'utf8');
const a = source.indexOf('    function requestSearchContext(');
const b = source.indexOf('    function installRequestSearch()', a);
assert.ok(a >= 0 && b > a);
const {context, Session} = new Function(source.slice(a, b) + '\nreturn {context:requestSearchContext,Session:RequestSearchSession};')();

test('All and Books are enabled on both Jellyfin search route variants', () => {
    assert.equal(context('#/search?query=one%20piece&type=all', undefined).enabled, true);
    assert.equal(context('#/search.html?query=one%20piece&type=books', undefined).enabled, true);
    assert.equal(context('#/search.html?query=one%20piece', 'One Piece', 'smart-search-books').enabled, true);
});
test('other tabs and non-search routes never query Suwayomi', () => {
    assert.equal(context('#/search?type=movies', 'One Piece').enabled, false);
    assert.equal(context('#/search?type=all', 'One Piece', 'smart-search-core').enabled, false);
    assert.equal(context('#/home', 'One Piece', 'smart-search-all').enabled, false);
});
test('empty and short input cancels URL-prefilled searches', () => {
    assert.equal(context('#/search?query=one%20piece&type=all', '').enabled, false);
    assert.equal(context('#/search?type=all', 'ab').enabled, false);
    assert.deepEqual(context('#/search?type=all', '  abc  '), {enabled: true, query: 'abc'});
});
test('request tab remains compatible with the historical search integration', () => {
    assert.equal(context('#/search.html', 'Naruto', 'smart-search-request').enabled, true);
});
test('a new query aborts its predecessor and rejects its late response', () => {
    const session = new Session(), first = session.begin('one'), second = session.begin('two');
    assert.equal(first.signal.aborted, true);
    assert.equal(session.current(first), false);
    assert.equal(session.current(second), true);
});
test('leaving the page or an allowed category invalidates the pending job', () => {
    const session = new Session(), job = session.begin('one'); session.reset();
    assert.equal(session.current(job), false);
    assert.equal(job.signal.aborted, true);
});
test('returning to the same term cannot accept a response from an earlier visit', () => {
    const session = new Session(), old = session.begin('same'); session.reset();
    const current = session.begin('same');
    assert.equal(session.current(old), false); assert.equal(session.current(current), true);
});
