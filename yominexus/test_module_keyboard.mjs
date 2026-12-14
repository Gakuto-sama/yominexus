import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const source = readFileSync(new URL('./bridge-requests.js', import.meta.url), 'utf8');
const a = source.indexOf('    function isolateRequestEditing(');
const b = source.indexOf('    function openRequests(', a);
const {protect, restore, isolate} = new Function(source.slice(a, b) + '\nreturn {protect:protectModuleKeyboard,restore:restoreRequestSearchFocus,isolate:isolateRequestEditing};')();

test('capture intercepts editing inside the requests shadow root only', () => {
    let intercepted = 0;
    const editable = {matches: () => true};
    const simulate = path => isolate({composedPath: () => path, stopImmediatePropagation: () => intercepted++});
    simulate([editable, {id: 'yominexus-requests'}]);
    simulate([editable, {id: 'native-search'}]);
    simulate([{matches: () => false}, {id: 'yominexus-requests'}]);
    assert.equal(intercepted, 1);
});

test('editing keys stay in the module without cancelling browser editing', () => {
    const host = new EventTarget();
    protect(host);
    for (const type of ['keydown', 'keypress', 'keyup']) {
        const observed = [];
        host.addEventListener(type, event => observed.push({key: event.key, stopped: event.cancelBubble, cancelled: event.defaultPrevented}));
        for (const key of ['Backspace', 'Delete', 'ArrowLeft', 'Home', 'End', 'm', 'f', ' ', 'é', 'Dead', 'Process', 'Enter', 'Tab', 'Escape']) {
            const event = new Event(type, {bubbles: true, cancelable: true, composed: true});
            Object.defineProperty(event, 'key', {value: key});
            host.dispatchEvent(event);
        }
        assert.ok(observed.length >= 14);
        assert.ok(observed.every(event => event.stopped && !event.cancelled));
    }
});

test('keyboard isolation is scoped to the module, not Jellyfin or the window', () => {
    const module = new EventTarget(), jellyfin = new EventTarget();
    protect(module);
    let propagated;
    jellyfin.addEventListener('keydown', event => {propagated = !event.cancelBubble && !event.defaultPrevented;});
    jellyfin.dispatchEvent(new Event('keydown', {bubbles: true, cancelable: true}));
    assert.equal(propagated, true);
});

test('returned search restores its cursor after the input is replaced', () => {
    let focus = 0, selection;
    const input = {value: 'Doraemon', focus() {focus++;}, setSelectionRange(start, end) {selection = [start, end];}};
    restore({querySelector: () => input}, 'Doraemon', [4, 6]);
    assert.equal(focus, 1);
    assert.deepEqual(selection, [4, 6]);
});

test('a different screen or query never steals focus back', () => {
    const input = {value: 'Other', focus() {throw new Error('focus stolen');}};
    restore({querySelector: () => input}, 'Doraemon', null);
    restore({querySelector: () => null}, 'Doraemon', null);
});
