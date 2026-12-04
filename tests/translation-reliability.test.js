import test from 'node:test';
import assert from 'node:assert/strict';
import { requestTranslation, translatedResult } from '../src/lib/gradioTranslation.js';
import { serverTranslate } from '../src/lib/serverTranslation.ts';
import handler from '../api/translate.js';

const POST = () => Response.json({ event_id: 'job & 123' });
const sse = body => new Response(body, { headers: { 'Content-Type': 'text/event-stream' } });
const output = ['کٲشُر', 'norm', 'roman', 'grammar', 'dictionary'];
const completed = () => sse('event: complete\ndata: ' + JSON.stringify(output) + '\n\n');
const simulate = (...responses) => async () => responses.shift();
const code = value => err => err.code === value;

test('sends the declared direction and handles chunked UTF-8, CRLF, and heartbeats', async () => {
  const body = new TextEncoder().encode(': ping\r\n\r\nevent: generating\r\ndata: ["ignored"]\r\n\r\nevent: complete\r\ndata: ' + JSON.stringify(output) + '\r\n\r\n');
  const stream = new ReadableStream({ start(c) { for (const b of body) c.enqueue(Uint8Array.of(b)); c.close(); } });
  const calls = [];
  const result = await requestTranslation('hi', 'en-ks', { fetcher: async (url, opts) => {
    calls.push({ url, opts });
    return calls.length === 1 ? POST() : sse(stream);
  }});
  assert.deepEqual(result, output);
  assert.deepEqual(JSON.parse(calls[0].opts.body), { data: ['hi','English → Kashmiri'] });
  assert.match(calls[1].url, /job%20%26%20123$/);
  assert.equal(calls[0].opts.signal, calls[1].opts.signal);
});

test('returns a complete event even when upstream omits the final newline', async () => {
  assert.deepEqual(await requestTranslation('hi','en-ks',{fetcher:simulate(POST(),sse('event: complete\ndata: ["Ready"]'))}), ['Ready', '', '', '', '']);
});

test('rejects blank and runtime error text without leaking the exception', () => {
  for (const bad of [[], ['  '], ['Translation error: RuntimeError: Already borrowed']]) {
    assert.throws(() => translatedResult(bad), e => e.code === 'INVALID_RESULT' && !e.message.includes('Already borrowed'));
  }
});

test('rejects error events, malformed data, and incomplete streams', async () => {
  for (const [event, error] of [
    ['event: error\ndata: null\n\n','UPSTREAM_UNAVAILABLE'],
    ['event: complete\ndata: garbage\n\n','INVALID_RESULT'],
    [': heartbeat\n\n','INVALID_RESULT'],
  ]) {
    await assert.rejects(requestTranslation('hi','en-ks',{fetcher:simulate(POST(),sse(event))}),code(error));
  }
});

test('rate limits on either hop, preserves Retry-After, and never retries', async () => {
  for (const firstHop of [true,false]) {
    const limit = new Response(null, { status:429, headers:{ 'Retry-After':'72' }});
    let called=0;
    await assert.rejects(requestTranslation('hi','en-ks',{fetcher:async()=>++called===1&&!firstHop?POST():limit}), e=>e.code==='RATE_LIMITED'&&e.retryAfterSeconds===72);
    assert.equal(called,firstHop?1:2);
  }
});

test('honors cancellation and deadline without resending input', async () => {
  const ctrl = new AbortController();
  const waiting = (_url, {signal}) => new Promise((_,reject) => signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));
  const p=requestTranslation('hi','en-ks',{signal:ctrl.signal,fetcher:waiting});
  ctrl.abort();
  await assert.rejects(p,{name:'AbortError'});
  const hold=setTimeout(()=>{},100);
  try { await assert.rejects(requestTranslation('hi','en-ks',{timeoutMs:12,fetcher:waiting}),code('TIMEOUT')); }
  finally { clearTimeout(hold); }
});

const recorder = () => ({
  code: 200, headers: {}, body: null,
  setHeader(k,v) { this.headers[k] = v; },
  status(v) { this.code=v; return this; },
  json(v) { this.body=v; return this; },
});

test('speech endpoint preserves its healthy results and returns a real 429', async t => {
  const m=t.mock.method(globalThis,'fetch',simulate(POST(),completed(),new Response(null,{status:429, headers:{'Retry-After':'17'}})));
  let res=recorder();
  await handler({method:'POST',body:{text:'کٲشُر'}},res);
  assert.deepEqual(res.body,{english:output[0],normalizedKashmiri:output[1]});
  res=recorder();
  await handler({method:'POST',body:{text:'کٲشُر'}},res);
  assert.equal(res.code,429);
  assert.equal(res.headers['Retry-After'],'17');
  assert.equal(m.mock.callCount(),3);
});

test('browser honors cooldown across both directions and sends no extra request', async t => {
  const m=t.mock.method(globalThis,'fetch',async()=>new Response(null,{status:429,headers:{ 'Retry-After':'90'}}));
  await assert.rejects(serverTranslate('hi','en-ks'),code('RATE_LIMITED'));
  await assert.rejects(serverTranslate('کٲشُر','ks-en'),code('RATE_LIMITED'));
  assert.equal(m.mock.callCount(),1);
});

test('bails on wrong input and invalid queue response', async () => {
  let hits=0;
  const fetcher=async()=>{hits++; return Response.json({not_an_id:true});};
  await assert.rejects(requestTranslation('a','unexpected',{fetcher}),code('INVALID_INPUT'));
  assert.equal(hits,0);
  await assert.rejects(requestTranslation('a','en-ks',{fetcher}),code('INVALID_RESULT'));
  assert.equal(hits,1);
});
