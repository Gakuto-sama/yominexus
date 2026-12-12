import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const code = readFileSync(new URL('./series-progress.js', import.meta.url), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));
function harness(fetch, hidden = false) {
    const nodes = {count:{textContent:'12 / 60'}, bar:{value:12,max:60}, status:{textContent:'Partiel'}, freshness:{textContent:''}};
    const actions = ['seriesPause','seriesResume','seriesRetry'].map(action => ({dataset:{seriesActiveAction:action},hidden:false}));
    const events = {}, calls = [];
    const root = {dataset:{seriesProgress:'7'},querySelector:selector => ({'[data-series-count]':nodes.count,'progress':nodes.bar,'[data-series-status]':nodes.status,'[data-series-freshness]':nodes.freshness})[selector]};
    const selection = {checked:true};
    const document = {hidden,querySelector:() => root,querySelectorAll:() => actions,addEventListener:(name,fn) => {events[name]=fn;}};
    vm.runInNewContext(code, {document,window:{addEventListener:(name,fn)=>{events[name]=fn;}},AbortController,
        fetch:async (...args)=>{calls.push(args);return fetch(...args);},setTimeout:()=>1,clearTimeout:()=>{}});
    return {nodes,actions,events,calls,selection,document};
}
const response = data => ({ok:true,headers:{get:()=> 'application/json'},json:async()=>data});

test('an open 12/60 card catches up to 60/60 without replacing selections', async () => {
    const h = harness(async()=>response({requestId:7,downloaded:60,total:60,status:'Téléchargée',active:false,paused:false,checked:'2026-12-02 17:09:42'}));
    await flush();
    assert.match(h.nodes.count.textContent,/60 \/ 60/);
    assert.equal(h.nodes.bar.value,60);
    assert.ok(h.actions.every(form=>form.hidden));
    assert.equal(h.selection.checked,true);
    assert.equal(h.calls[0][0],'/admin/series-progress?request_id=7');
    assert.equal(h.calls[0][1].method,undefined);
});
test('an unavailable session or API keeps the previous count and marks it stale', async () => {
    const h = harness(async()=>({ok:true,headers:{get:()=> 'text/html'}}));
    await flush();
    assert.equal(h.nodes.bar.value,12);
    assert.match(h.nodes.freshness.textContent,/dernier état conservé/);
});
test('returning to a hidden tab refreshes progress immediately', async () => {
    const h = harness(async()=>response({requestId:7,downloaded:20,total:60,status:'Partiel',active:true,paused:false}),true);
    await flush();
    assert.equal(h.calls.length,0);
    h.document.hidden=false;
    h.events.visibilitychange();
    await flush();
    assert.equal(h.nodes.bar.value,20);
    assert.equal(h.actions.find(form=>form.dataset.seriesActiveAction==='seriesResume').hidden,true);
});
