import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const source = readFileSync(new URL('./bridge.js', import.meta.url), 'utf8');
const start = source.indexOf('    function bookVolumeCaption(');
const end = source.indexOf('    function installBookVolumeCaptions(', start);
const caption = new Function(source.slice(start, end) + '\nreturn bookVolumeCaption;')();

test('a series already shown above a generated volume is not repeated', () => {
    assert.equal(caption("L'Atelier des Sorciers", "L'Atelier des Sorciers · Tome 1"), 'Tome 1');
    assert.equal(caption('Example', 'Example · Volume 12'), 'Volume 12');
    assert.equal(caption('Example', 'Example · Tome 2 (partiel)'), 'Tome 2 (partiel)');
});

test('custom titles and different series remain untouched', () => {
    for (const title of ['Example · Tome 1 — Édition spéciale', 'Example County · Tome 1', 'Mon titre personnel', '2024']) {
        assert.equal(caption('Example', title), null);
    }
    assert.equal(caption('', 'Example · Tome 1'), null);
});

test('shortened captions are stable on repeated renders', () => {
    assert.equal(caption('Example', caption('Example', 'Example · Tome 1')), null);
});
