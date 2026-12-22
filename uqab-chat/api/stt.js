import { restoreKashmiriDiacritics } from './_rag.js';

export const config = { maxDuration: 300 };

const INDIC_SPACE = 'https://sameer0313-cipher-kashmiri-stt.hf.space';
const MAX_BYTES = 3 * 1024 * 1024;
const MAX_QUEUE_ATTEMPTS = 4;

const KASHMIRI_VARIANTS = new Map([
  ['ك', 'ک'], ['ي', 'ی'], ['ى', 'ی'], ['ئ', 'یٔ'], ['ة', 'ہ'], ['ه', 'ہ'],
  ['أ', 'ا'], ['إ', 'ا'], ['ٱ', 'ا'], ['ٵ', 'ٲ'], ['ۅ', 'ۄ'],
  ['\u065b', '\u0652'],
]);

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function normalizeKashmiriTranscript(value) {
  let text = String(value || '').normalize('NFC').replace(/[\u061c\u200b-\u200f\u2060\ufeff]/gu, '');
  text = [...text].map((ch) => KASHMIRI_VARIANTS.get(ch) || ch).join('');
  return text
    .normalize('NFC')
    .replace(/\s+/gu, ' ')
    .replace(/\s+([،؛؟۔!,.?])/gu, '$1')
    .replace(/([،؛؟۔!])\1+/gu, '$1')
    .trim();
}

async function readJsonBody(req) {
  if (req.body && typeof req.body === 'object') return req.body;
  if (typeof req.body === 'string') return JSON.parse(req.body || '{}');
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    total += chunk.length;
    if (total > 5 * 1024 * 1024) throw new Error('PAYLOAD_TOO_LARGE');
    chunks.push(chunk);
  }
  const raw = Buffer.concat(chunks).toString('utf8');
  return raw ? JSON.parse(raw) : {};
}

async function readEventResult(eventId, endpoint) {
  const upstream = await fetch(
    `${INDIC_SPACE}/gradio_api/call/${endpoint}/${encodeURIComponent(eventId)}`,
    { signal: AbortSignal.timeout(270_000) },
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
      // Gradio may emit plain text.
    }
    throw new Error(upstreamError || 'Speech GPU queue could not allocate a worker. Please retry.');
  }
  const payload = JSON.parse(completed[1]);
  return String(payload?.[0] || '').trim();
}

async function transcribeWithIndicConformer(bytes, mimeType, fileName) {
  const upload = new FormData();
  upload.append('files', new Blob([bytes], { type: mimeType }), fileName);

  const uploadResponse = await fetch(`${INDIC_SPACE}/gradio_api/upload`, {
    method: 'POST',
    body: upload,
    signal: AbortSignal.timeout(60_000),
  });
  if (!uploadResponse.ok) throw new Error(`Audio upload returned ${uploadResponse.status}`);
  const uploaded = await uploadResponse.json();
  const remotePath = uploaded?.[0];
  if (!remotePath) throw new Error('Speech service did not accept the audio file.');

  const endpoint = 'transcribe_indicconformer';
  const queueResponse = await fetch(`${INDIC_SPACE}/gradio_api/call/${endpoint}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      data: [{
        path: remotePath,
        orig_name: fileName,
        mime_type: mimeType,
        meta: { _type: 'gradio.FileData' },
      }],
    }),
    signal: AbortSignal.timeout(30_000),
  });
  if (!queueResponse.ok) throw new Error(`Inference request returned ${queueResponse.status}`);
  const queued = await queueResponse.json();
  if (!queued?.event_id) throw new Error('Speech service did not queue the request.');
  return readEventResult(queued.event_id, endpoint);
}

function applyCors(req, res) {
  const allowedOrigin = (process.env.ALLOWED_ORIGIN || '').trim();
  const origin = String(req.headers.origin || '').trim();
  if (allowedOrigin && origin && (allowedOrigin === '*' || allowedOrigin.split(',').map((s) => s.trim()).includes(origin))) {
    res.setHeader('Access-Control-Allow-Origin', origin);
    res.setHeader('Access-Control-Allow-Credentials', 'true');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    res.setHeader('Vary', 'Origin');
  }
}

export default async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store, max-age=0');
  applyCors(req, res);

  if (req.method === 'OPTIONS') return res.status(204).end();

  if (req.method === 'GET') {
    try {
      const upstream = await fetch(`${INDIC_SPACE}/gradio_api/info`, {
        signal: AbortSignal.timeout(15_000),
      });
      if (!upstream.ok) {
        return res.status(503).json({ ready: false, model: 'IndicConformer 600M · RNNT' });
      }
      const info = await upstream.json();
      const ready = Boolean(info?.named_endpoints?.['/transcribe_indicconformer']);
      return res.status(ready ? 200 : 503).json({
        ready,
        model: 'IndicConformer 600M · RNNT',
        space: INDIC_SPACE,
      });
    } catch {
      return res.status(503).json({ ready: false, model: 'IndicConformer 600M · RNNT' });
    }
  }

  if (req.method !== 'POST') {
    res.setHeader('Allow', 'GET, POST, OPTIONS');
    return res.status(405).json({ error: 'Method not allowed' });
  }

  let body;
  try {
    body = await readJsonBody(req);
  } catch (err) {
    if (err?.message === 'PAYLOAD_TOO_LARGE') {
      return res.status(413).json({ error: 'Audio recording is too large. Keep clips under 2.8 MB.' });
    }
    return res.status(400).json({ error: 'Invalid JSON request body.' });
  }

  const audioBase64 = typeof body?.audioBase64 === 'string' ? body.audioBase64 : '';
  const mimeType = typeof body?.mimeType === 'string' && body.mimeType.trim() ? body.mimeType.trim() : 'audio/webm';
  const rawName = typeof body?.fileName === 'string' && body.fileName.trim() ? body.fileName.trim() : 'recording.webm';
  const fileName = rawName.replace(/[^a-zA-Z0-9._-]/g, '_').slice(0, 64) || 'recording.webm';

  if (!audioBase64) return res.status(400).json({ error: 'Audio recording is required.' });
  const bytes = Buffer.from(audioBase64, 'base64');
  if (!bytes.length) return res.status(400).json({ error: 'Audio recording is empty.' });
  if (bytes.length > MAX_BYTES) return res.status(413).json({ error: 'Audio must be 3 MB or smaller (up to ~30 seconds).' });

  let lastError;
  try {
    for (let attempt = 1; attempt <= MAX_QUEUE_ATTEMPTS; attempt += 1) {
      try {
        const rawText = await transcribeWithIndicConformer(bytes, mimeType, fileName);
        if (/[\u0900-\u097f]/u.test(rawText)) {
          throw new Error('Speech recognizer returned non-Kashmiri script. Please retry with a clearer Kashmiri clip.');
        }
        const normalized = normalizeKashmiriTranscript(rawText);
        if (!normalized) {
          return res.status(200).json({
            text: '',
            rawText: '',
            language: 'ks-Arab',
            model: 'IndicConformer 600M · RNNT',
            warning: 'No Kashmiri speech was recognized. Try speaking clearly closer to the mic.',
          });
        }
        const text = restoreKashmiriDiacritics(normalized);
        return res.status(200).json({
          text,
          rawText,
          normalized: text !== rawText,
          diacritized: text !== normalized,
          language: 'ks-Arab',
          model: 'IndicConformer 600M · RNNT',
          attempts: attempt,
        });
      } catch (error) {
        lastError = error;
        const message = error instanceof Error ? error.message : '';
        const transient = /gpu|queue|worker|capacity|temporar|rate.?limit|429|502|503|fetch failed|timed?\s*out/i.test(message);
        if (!transient || attempt === MAX_QUEUE_ATTEMPTS) throw error;
        await wait(attempt * 2500);
      }
    }
    throw lastError;
  } catch (error) {
    console.error('STT proxy error:', error);
    const message = error instanceof Error ? error.message : 'Transcription failed.';
    const busy = /gpu|queue|worker|capacity|temporar|rate.?limit|429|502|503/i.test(message);
    if (busy) res.setHeader('Retry-After', '30');
    return res.status(busy ? 503 : 502).json({
      error: busy
        ? 'The free speech GPU is busy right now. Please wait 30 seconds and try again.'
        : message,
    });
  }
}
