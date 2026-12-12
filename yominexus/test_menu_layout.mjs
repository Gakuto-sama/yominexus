import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const source = readFileSync(new URL('./bridge.js', import.meta.url), 'utf8');
const start = source.indexOf('    function menuButtonFits(');
const end = source.indexOf('    let menuFrame', start);
assert.ok(start >= 0 && end > start);
const fits = new Function(source.slice(start, end) + '\nreturn menuButtonFits;')();
const rect = (left, top, width, height) => ({left, top, width, height, right: left + width, bottom: top + height});
const header = rect(0, 0, 390, 56);

test('aligned 44px button between native controls fits', () => {
    assert.equal(fits(rect(250, 6, 44, 44), header, [rect(200, 4, 44, 48), rect(300, 4, 44, 48)], 390), true);
});
test('intersection with a native control sends the action to overflow', () => {
    assert.equal(fits(rect(250, 6, 44, 44), header, [rect(280, 0, 48, 48)], 390), false);
});
test('clipped controls are rejected on either screen edge, including RTL', () => {
    assert.equal(fits(rect(-1, 6, 44, 44), header, [], 390), false);
    assert.equal(fits(rect(350, 6, 44, 44), header, [], 390), false);
    assert.equal(fits(rect(0, 6, 44, 44), header, [rect(50, 6, 44, 44)], 390), true);
});
test('wrapped or vertically displaced controls are rejected', () => {
    assert.equal(fits(rect(200, 35, 44, 44), header, [], 390), false);
    assert.equal(fits(rect(200, -8, 44, 44), header, [], 390), false);
});
test('shrunk touch targets are rejected', () => {
    assert.equal(fits(rect(250, 6, 30, 44), header, [], 390), false);
    assert.equal(fits(rect(250, 6, 44, 30), header, [], 390), false);
});
test('adjacent edges and controls on another vertical row do not collide', () => {
    assert.equal(fits(rect(250, 6, 44, 44), header, [rect(294, 6, 44, 44), rect(250, 56, 44, 44)], 390), true);
});

function restoreFixture(display, priority) {
    const values = new Map([['display', [display, priority]]]);
    const original = {style: {
        setProperty: (key, value, weight) => values.set(key, [value, weight]),
        removeProperty: key => values.delete(key),
    }};
    let removed = 0;
    const sources = new Map([[original, {display, priority, proxy: {remove: () => removed++}}]]);
    const a = source.indexOf('    function restoreCompactActions()');
    const b = source.indexOf('    function compactHeaderActions(', a);
    assert.ok(a >= 0 && b > a);
    const restore = new Function('compactSources', 'observedMenuHeader', source.slice(a, b) + '\nreturn restoreCompactActions;')(
        sources, {removeAttribute: () => {}});
    values.set('display', ['none', 'important']);
    restore(); restore();
    return {display: values.get('display'), removed, count: sources.size};
}

test('returning to desktop restores the exact original inline style and priority', () => {
    assert.deepEqual(restoreFixture('inline-flex', 'important'), {display: ['inline-flex', 'important'], removed: 1, count: 0});
});
test('returning to desktop removes only the temporary display override', () => {
    assert.deepEqual(restoreFixture('', ''), {display: undefined, removed: 1, count: 0});
});
