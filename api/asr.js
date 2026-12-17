import { normalizeWhisperTranscript } from './_kashmiriSpeech.js';

const SPACE = 'https://sameer0313-koshur-lughat.hf.space';
// Separate public Space; no authentication token is forwarded to a configurable URL.
const INDIC_SPACE = 'https://sameer0313-cipher-kashmiri-stt.hf.space';
const cloud = process.env.CIPHER_RUN_URL;
async function cloudSpeech(bytes) {
  const url = new URL(cloud);
  if (url.protocol !== 'https:' || !url.hostname.endsWith('.run.app') || !process.env.CIPHER_KEY)
    throw new Error('Speech service configuration incomplete');
  const res = await fetch(new URL('/asr',url), {method:'POST',body:bytes,redirect:'error',
    headers:{Authorization:'Bearer '+process.env.CIPHER_KEY,'Content-Type':'application/octet-stream'},
    signal:timeoutSignal(110000)});
  if (!res.ok) throw new Error('Cloud transcription failed');
  const {text} = await res.json();
  if (typeof text !== 'string') throw new Error('Invalid speech response');
  return text.trim();
}
const MAX_BYTES = 3 * 1024 * 1024;
export const config = { maxDuration: 300 };

const timeoutSignal = (milliseconds) => AbortSignal.timeout(milliseconds);
const wait = (milliseconds) => new Promise(resolve => setTimeout(resolve, milliseconds));
const MAX_QUEUE_ATTEMPTS = 5;
const spaceHeaders = (extra = {}) => ({
  ...(process.env.HF_TOKEN ? { Authorization: `Bearer ${process.env.HF_TOKEN}` } : {}),
  ...extra,
});

async function readEventResult(eventId, endpoint, space = SPACE) {
  const upstream = await fetch(
    `${space}/gradio_api/call/${endpoint}/${encodeURIComponent(eventId)}`,
    { headers: space === SPACE ? spaceHeaders() : {}, signal: timeoutSignal(285000) }
  );
  if (!upstream.ok) throw new Error(`Inference queue returned ${upstream.status}`);
  const stream = await upstream.text();
  const completed = [...stream.matchAll(/^event: complete\s*\ndata: (.+)$/gm)].at(-1);
  if (!completed) {
    const failed = [...stream.matchAll(/^event: error\s*\ndata: (.+)$/gm)].at(-1);
    let upstreamError = failed?.[1] && failed[1] !== 'null' ? failed[1] : '';
    try {
      const parsed = JSON.parse(upstreamError);
      if (typeof parsed === 'string') upstreamError = parsed;
      else if (parsed?.message) upstreamError = parsed.message;
    } catch {
      // Gradio may return plain text instead of JSON.
    }
    throw new Error(upstreamError || 'The Hugging Face GPU queue could not allocate a worker. Please retry.');
  }
  const payload = JSON.parse(completed[1]);
  return String(payload?.[0] || '').trim();
}

async function transcribe(bytes, mimeType, fileName, endpoint, space = SPACE) {
  const upload = new FormData();
  upload.append('files', new Blob([bytes], { type: mimeType }), fileName);
  const uploadResponse = await fetch(`${space}/gradio_api/upload`, {
    method: 'POST',
    headers: space === SPACE ? spaceHeaders() : {},
    body: upload,
    signal: timeoutSignal(60000),
  });
  if (!uploadResponse.ok) throw new Error(`Audio upload returned ${uploadResponse.status}`);
  const uploaded = await uploadResponse.json();
  const path = uploaded?.[0];
  if (!path) throw new Error('The speech service did not accept the audio file');

  const queueResponse = await fetch(`${space}/gradio_api/call/${endpoint}`, {
    method: 'POST',
    headers: space === SPACE ? spaceHeaders({ 'Content-Type': 'application/json' }) : { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      data: [{
        path,
        orig_name: fileName,
        mime_type: mimeType,
        meta: { _type: 'gradio.FileData' },
      }],
    }),
    signal: timeoutSignal(30000),
  });
  if (!queueResponse.ok) throw new Error(`Inference request returned ${queueResponse.status}`);
  const queued = await queueResponse.json();
  if (!queued?.event_id) throw new Error('The speech service did not queue the request');
  return readEventResult(queued.event_id, endpoint, space);
}

export default async function handler(request, response) {
  response.setHeader('Cache-Control', 'no-store');
  if (request.method === 'GET') {
    const getInfo = async (space) => {
      try {
        const upstream = await fetch(`${space}/gradio_api/info`, {
          headers: space === SPACE ? spaceHeaders() : {},
          signal: timeoutSignal(15000),
        });
        if (!upstream.ok) return {};
        return (await upstream.json())?.named_endpoints || {};
      } catch { return {}; }
    };
    const [whisper, indic] = await Promise.all([getInfo(SPACE), cloud ? {} : getInfo(INDIC_SPACE)]);
    const models = {
      v2: Boolean(whisper['/transcribe_kashmiri']),
      v4: Boolean(whisper['/transcribe_kashmiri_v4']),
      indic: cloud ? Boolean(process.env.CIPHER_KEY) : Boolean(indic['/transcribe_indicconformer']),
    };
    const ready = Object.values(models).some(Boolean);
    return response.status(ready ? 200 : 503).json({
      ready, models,
      model: models.indic ? 'IndicConformer 600M · RNNT' : 'Kashmiri Whisper',
      ...(!ready ? { detail: 'Speech inference services are unavailable' } : {}),
    });
  }
  if (request.method !== 'POST') return response.status(405).json({ error: 'Method not allowed' });

  try {
    const { audioBase64, mimeType = 'audio/webm', fileName = 'recording.webm', model = 'v2', fast = false } = request.body || {};
    if (!['v2', 'v4', 'indic'].includes(model)) return response.status(400).json({ error: 'Unknown speech model' });
    const endpoint = model === 'indic' ? 'transcribe_indicconformer' : model === 'v4'
      ? fast ? 'transcribe_kashmiri_v4_fast' : 'transcribe_kashmiri_v4'
      : fast ? 'transcribe_kashmiri_fast' : 'transcribe_kashmiri';
    if (typeof audioBase64 !== 'string' || !audioBase64) return response.status(400).json({ error: 'Audio is required' });
    const bytes = Buffer.from(audioBase64, 'base64');
    if (!bytes.length) return response.status(400).json({ error: 'Audio is empty' });
    if (bytes.length > MAX_BYTES) return response.status(413).json({ error: 'Audio must be 3 MB or smaller' });

    let lastError;
    for (let attempt = 1; attempt <= MAX_QUEUE_ATTEMPTS; attempt += 1) {
      try {
        const rawText = cloud && model === "indic" ? await cloudSpeech(bytes) : await transcribe(bytes, mimeType, fileName, endpoint, model === 'indic' ? INDIC_SPACE : SPACE);
        if (model === 'indic' && /[\u0900-\u097f]/u.test(rawText)) throw new Error('IndicConformer returned non-Kashmiri script. No transliteration was applied.');
        const text = normalizeWhisperTranscript(rawText);
        return response.status(200).json({ text, rawText, normalized: text !== rawText, language: 'ks-Arab', fileName, model, fast: Boolean(fast), attempts: attempt });
      } catch (error) {
        if (cloud && model === 'indic') throw new Error('Cloud transcription failed. Check your recording and try again.');
        lastError = error;
        const message = error instanceof Error ? error.message : '';
        const transientQueueFailure = /gpu|queue|worker|capacity|temporar|rate.?limit|429|502|503|fetch failed|timed?\s*out/i.test(message);
        if (!transientQueueFailure || attempt === MAX_QUEUE_ATTEMPTS) throw error;
        await wait(attempt * 3000);
      }
    }
    throw lastError;
  } catch (error) {
    console.error('ASR proxy error', error);
    const message = error instanceof Error ? error.message : 'Transcription service failed';
    const queueUnavailable = /gpu|queue|worker|capacity|temporar|rate.?limit|429|502|503/i.test(message);
    if (queueUnavailable) response.setHeader('Retry-After', '30');
    return response.status(queueUnavailable ? 503 : 502).json({
      error: queueUnavailable
        ? 'The free GPU pool is busy. The website retried five times; please wait 30 seconds and try again.'
        : message,
    });
  }
}
