import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const source = readFileSync(new URL('./bridge-requests.js', import.meta.url), 'utf8');
const icon = source.slice(source.indexOf('    function jellyfinPlayIcon('), source.indexOf('    function protectModuleKeyboard('));
const start = source.indexOf('        function showSearch(data)');
const render = source.slice(start, source.indexOf('        async function savePreference(', start));

class Element {
    constructor(tag, text = '', className = '') {Object.assign(this, {tag, textContent: text, className, children: [], dataset: {}, attributes: {}});}
    append(...children) {this.children.push(...children);}
    setAttribute(name, value) {this.attributes[name] = value;}
}

test('source cards render separate reading and chapter-selection actions on the cover', () => {
    const el = (tag, text, className) => new Element(tag, text, className);
    const document = {createElement: tag => el(tag), createElementNS: (_, tag) => el(tag)};
    const content = el('main'), status = el('div'), readings = [], selections = [], covers = [];
    const button = (label, action, primary) => Object.assign(el('button', label, primary ? 'primary' : ''), {onclick: action});
    const show = new Function('document', 'window', 'content', 'status', 'el', 'field', 'button', 'preference',
        'searchText', 'searchKind', 'observer', 'openSelection', icon + render + '\nreturn showSearch;')(
        document, {YomiNexusDirectReader: {open: request => readings.push(request)}}, content, status, el,
        (_, type, value) => Object.assign(el('input'), {type, value}), button, {}, 'Example', 'manga',
        {observe: cover => covers.push(cover)}, (...args) => selections.push(args));
    show({items: [{id: 7, title: 'Example', source: 'Provider'}]});
    const card = content.children.find(node => node.className === 'cards').children[0];
    const poster = card.children.find(node => node.className === 'poster');
    const actions = poster.children.find(node => node.className === 'poster-actions');
    const read = actions.children.find(node => node.className === 'poster-play');
    const request = actions.children.find(node => node.className === 'poster-request');
    assert.ok(read.attributes['aria-label'].includes('sans téléchargement'));
    assert.equal(read.children[0].tag, 'svg');
    assert.equal(request.textContent, 'Télécharger');
    assert.equal(card.children.some(node => node.tag === 'button'), false);
    assert.equal(covers.length, 1);
    read.onclick();
    assert.deepEqual(readings, [{mangaId: 7, title: 'Example', sourceName: 'Provider', kind: 'manga'}]);
    assert.equal(selections.length, 0);
    request.onclick();
    assert.deepEqual(selections, [[7, '']]);
    assert.equal(readings.length, 1);
});
