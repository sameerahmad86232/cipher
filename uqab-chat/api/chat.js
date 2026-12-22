import crypto from 'node:crypto';
import { retrieveContext } from './_rag.js';

export const config = { maxDuration: 180 };

const DEFAULT_DAILY_LIMIT = 3;
const DAILY_LIMIT = Math.max(
  1,
  Math.min(100, Number.parseInt(process.env.DAILY_CHAT_LIMIT || String(DEFAULT_DAILY_LIMIT), 10) || DEFAULT_DAILY_LIMIT),
);
const TIMEZONE_OFFSET_MS = 5.5 * 60 * 60 * 1000; // Asia/Kolkata (IST, UTC+05:30)
const COOKIE_NAME = 'uqab_uid';
const COOKIE_MAX_AGE_SEC = 365 * 24 * 60 * 60;
const MAX_MESSAGE_CHARS = 2000;
const MAX_HISTORY_MESSAGES = 6;
const UPSTREAM_TIMEOUT_MS = 155_000;

const MODELS = {
  'uqab-1.0': {
    id: 'uqab-1.0',
    label: 'Uqab 1.0',
    urdu: 'عُقاب ۱.۰',
    params: '9B',
    description: 'Flagship Kashmiri & English model (Qwen3.5-9B)',
    endpoint: process.env.UQAB_10_URL || 'https://sameerahmad86232--uqab-10-serve-uqab10server-chat.us-east.modal.run',
    systemPrompt:
      'You are Uqab 1.0 (عُقاب 1.0), a helpful bilingual assistant specializing in Kashmiri (کٲشُر) and English. ' +
      'Write Kashmiri in standard Perso-Arabic script with accurate diacritics, natural phrasing, and correct grammar. ' +
      'Never drift into Urdu or Devanagari when asked for Kashmiri, and stay honest when uncertain.',
  },
  'uqab-0.1': {
    id: 'uqab-0.1',
    label: 'Uqab 0.1',
    urdu: 'عُقاب ۰.۱',
    params: '4B',
    description: 'Compact Kashmiri & English model (Qwen3.5-4B)',
    endpoint: process.env.UQAB_01_URL || 'https://sameerahmad86232--uqab-01-serve-uqabserver-chat.us-east.modal.run',
    systemPrompt:
      'You are Uqab 0.1 (عُقاب 0.1), a helpful bilingual assistant specializing in Kashmiri (کٲشُر) and English. ' +
      'Write Kashmiri in standard Perso-Arabic script with accurate diacritics, natural phrasing, and correct grammar. ' +
      'Never drift into Urdu or Devanagari when asked for Kashmiri, and stay honest when uncertain.',
  },
};

const DEFAULT_MODEL_ID = 'uqab-1.0';

// Process-wide in-memory fallback (used only when Upstash Redis / Vercel KV env vars are absent).
const memoryStore = globalThis.__uqabRateLimitStore || new Map();
globalThis.__uqabRateLimitStore = memoryStore;

function getSecret() {
  return (
    process.env.RATE_LIMIT_SECRET ||
    process.env.UQAB_API_KEY ||
    'uqab-local-dev-ephemeral-secret'
  );
}

function getUpstashConfig() {
  const url = (process.env.UPSTASH_REDIS_REST_URL || process.env.KV_REST_API_URL || '').replace(/\/+$/, '');
  const token = process.env.UPSTASH_REDIS_REST_TOKEN || process.env.KV_REST_API_TOKEN || '';
  return url && token ? { url, token } : null;
}

function getIstDayInfo(nowMs = Date.now()) {
  const shifted = new Date(nowMs + TIMEZONE_OFFSET_MS);
  const year = shifted.getUTCFullYear();
  const month = String(shifted.getUTCMonth() + 1).padStart(2, '0');
  const day = String(shifted.getUTCDate()).padStart(2, '0');
  const dayKey = `${year}-${month}-${day}`;

  // Next midnight in IST expressed in real UTC ms.
  const nextMidnightShiftedMs = Date.UTC(year, shifted.getUTCMonth(), shifted.getUTCDate() + 1, 0, 0, 0, 0);
  const resetAtMs = nextMidnightShiftedMs - TIMEZONE_OFFSET_MS;
  const ttlSec = Math.max(60, Math.ceil((resetAtMs - nowMs) / 1000) + 120);
  return {
    dayKey,
    resetAt: new Date(resetAtMs).toISOString(),
    ttlSec,
    timezone: 'Asia/Kolkata',
  };
}

function signId(id) {
  return crypto.createHmac('sha256', getSecret()).update(id).digest('base64url').slice(0, 22);
}

function parseCookies(header) {
  const result = {};
  if (!header || typeof header !== 'string') return result;
  for (const part of header.split(';')) {
    const idx = part.indexOf('=');
    if (idx <= 0) continue;
    const key = part.slice(0, idx).trim();
    const value = part.slice(idx + 1).trim();
    result[key] = decodeURIComponent(value);
  }
  return result;
}

function isSecureRequest(req) {
  const proto = String(req.headers['x-forwarded-proto'] || '').toLowerCase();
  if (proto === 'https') return true;
  const host = String(req.headers.host || '').toLowerCase();
  return !host.startsWith('localhost') && !host.startsWith('127.0.0.1') && !host.startsWith('[::1]');
}

function resolveUserId(req, res) {
  const cookies = parseCookies(req.headers.cookie);
  const raw = cookies[COOKIE_NAME] || '';
  const [id, sig] = raw.split('.');
  if (id && sig && /^[a-f0-9]{32}$/.test(id)) {
    const expected = signId(id);
    const sigBuf = Buffer.from(sig);
    const expBuf = Buffer.from(expected);
    if (sigBuf.length === expBuf.length && crypto.timingSafeEqual(sigBuf, expBuf)) {
      return { uid: id, isNew: false };
    }
  }

  const freshId = crypto.randomBytes(16).toString('hex');
  const signed = `${freshId}.${signId(freshId)}`;
  const flags = [
    `${COOKIE_NAME}=${encodeURIComponent(signed)}`,
    'Path=/',
    `Max-Age=${COOKIE_MAX_AGE_SEC}`,
    'HttpOnly',
    'SameSite=Lax',
  ];
  if (isSecureRequest(req)) flags.push('Secure');
  res.setHeader('Set-Cookie', flags.join('; '));
  return { uid: freshId, isNew: true };
}

function resolveClientIpHash(req) {
  const forwarded = String(req.headers['x-forwarded-for'] || '').split(',')[0].trim();
  const realIp = String(req.headers['x-real-ip'] || '').trim();
  const socketIp = String(req.socket?.remoteAddress || '').trim();
  const ip = forwarded || realIp || socketIp || 'unknown';
  return crypto.createHmac('sha256', getSecret()).update(`ip:${ip}`).digest('hex').slice(0, 32);
}

function pruneMemoryStore(nowMs = Date.now()) {
  if (memoryStore.size < 500) return;
  for (const [key, entry] of memoryStore.entries()) {
    if (!entry || entry.expiresAt <= nowMs) memoryStore.delete(key);
  }
}

async function upstashPipeline(cfg, commands) {
  const resp = await fetch(`${cfg.url}/pipeline`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${cfg.token}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(commands),
    signal: AbortSignal.timeout(5000),
  });
  if (!resp.ok) throw new Error(`Upstash REST returned ${resp.status}`);
  const data = await resp.json();
  return data.map((row) => {
    if (row?.error) throw new Error(String(row.error));
    return row?.result;
  });
}

async function getUsageCounts(keys) {
  const cfg = getUpstashConfig();
  if (cfg) {
    const results = await upstashPipeline(
      cfg,
      keys.map((k) => ['GET', k]),
    );
    return {
      backend: 'upstash',
      counts: results.map((v) => Math.max(0, Number.parseInt(v || '0', 10) || 0)),
    };
  }

  const nowMs = Date.now();
  pruneMemoryStore(nowMs);
  return {
    backend: 'memory',
    counts: keys.map((k) => {
      const entry = memoryStore.get(k);
      if (!entry || entry.expiresAt <= nowMs) return 0;
      return entry.count;
    }),
  };
}

async function incrementUsageCounts(keys, ttlSec) {
  const cfg = getUpstashConfig();
  if (cfg) {
    const cmds = [];
    for (const k of keys) {
      cmds.push(['INCR', k]);
      cmds.push(['EXPIRE', k, ttlSec]);
    }
    const results = await upstashPipeline(cfg, cmds);
    return {
      backend: 'upstash',
      counts: keys.map((_, idx) => Math.max(0, Number(results[idx * 2]) || 0)),
    };
  }

  const nowMs = Date.now();
  pruneMemoryStore(nowMs);
  const expiresAt = nowMs + ttlSec * 1000;
  return {
    backend: 'memory',
    counts: keys.map((k) => {
      const existing = memoryStore.get(k);
      const next = existing && existing.expiresAt > nowMs ? existing.count + 1 : 1;
      memoryStore.set(k, { count: next, expiresAt });
      return next;
    }),
  };
}

async function decrementUsageCounts(keys) {
  const cfg = getUpstashConfig();
  if (cfg) {
    try {
      await upstashPipeline(
        cfg,
        keys.map((k) => ['DECR', k]),
      );
    } catch {
      // Best-effort rollback only.
    }
    return;
  }

  const nowMs = Date.now();
  for (const k of keys) {
    const existing = memoryStore.get(k);
    if (existing && existing.expiresAt > nowMs) {
      existing.count = Math.max(0, existing.count - 1);
      memoryStore.set(k, existing);
    }
  }
}

function buildQuotaPayload(usedRaw, dayInfo, backend) {
  const used = Math.max(0, Math.min(DAILY_LIMIT, usedRaw));
  const remaining = Math.max(0, DAILY_LIMIT - used);
  return {
    limit: DAILY_LIMIT,
    used,
    remaining,
    dayKey: dayInfo.dayKey,
    resetAt: dayInfo.resetAt,
    timezone: dayInfo.timezone,
    backend,
  };
}

function setRateHeaders(res, quota) {
  res.setHeader('X-RateLimit-Limit', String(quota.limit));
  res.setHeader('X-RateLimit-Remaining', String(quota.remaining));
  res.setHeader('X-RateLimit-Reset', String(Math.floor(Date.parse(quota.resetAt) / 1000)));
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

function publicModelsList() {
  return Object.values(MODELS).map(({ id, label, urdu, params, description }) => ({
    id,
    label,
    urdu,
    params,
    description,
  }));
}

function sanitizeMessages(input) {
  if (!Array.isArray(input)) return [];
  return input.slice(-MAX_HISTORY_MESSAGES).flatMap((item) => {
    const role = item?.role === 'assistant' ? 'assistant' : item?.role === 'user' ? 'user' : null;
    const content = typeof item?.content === 'string' ? item.content.trim().slice(0, MAX_MESSAGE_CHARS) : '';
    return role && content ? [{ role, content }] : [];
  });
}

async function readJsonBody(req) {
  if (req.body && typeof req.body === 'object') return req.body;
  if (typeof req.body === 'string') return JSON.parse(req.body || '{}');
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const raw = Buffer.concat(chunks).toString('utf8');
  return raw ? JSON.parse(raw) : {};
}

export default async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store, max-age=0');
  applyCors(req, res);

  if (req.method === 'OPTIONS') {
    return res.status(204).end();
  }

  const dayInfo = getIstDayInfo();
  const { uid } = resolveUserId(req, res);
  const ipHash = resolveClientIpHash(req);
  const keys = [`uqab:d:${dayInfo.dayKey}:u:${uid}`, `uqab:d:${dayInfo.dayKey}:i:${ipHash}`];

  if (req.method === 'GET') {
    try {
      const { backend, counts } = await getUsageCounts(keys);
      const quota = buildQuotaPayload(Math.max(...counts), dayInfo, backend);
      setRateHeaders(res, quota);
      return res.status(200).json({
        quota,
        defaultModel: DEFAULT_MODEL_ID,
        models: publicModelsList(),
      });
    } catch (error) {
      console.error('Quota lookup error:', error);
      return res.status(503).json({ error: 'Unable to check daily chat allowance right now.' });
    }
  }

  if (req.method !== 'POST') {
    res.setHeader('Allow', 'GET, POST, OPTIONS');
    return res.status(405).json({ error: 'Method not allowed' });
  }

  const apiKey = (process.env.UQAB_API_KEY || '').trim();
  if (!apiKey) {
    return res.status(503).json({
      error: 'Server is not configured with UQAB_API_KEY yet. Add it in Vercel Project Settings → Environment Variables.',
    });
  }

  let body;
  try {
    body = await readJsonBody(req);
  } catch {
    return res.status(400).json({ error: 'Invalid JSON request body.' });
  }

  const modelId = typeof body?.model === 'string' && MODELS[body.model] ? body.model : DEFAULT_MODEL_ID;
  const model = MODELS[modelId];
  const messages = sanitizeMessages(body?.messages);
  const latest = messages.at(-1);
  if (!latest || latest.role !== 'user') {
    return res.status(400).json({ error: 'Please enter a message before sending.' });
  }

  const maxNewTokens = Math.max(64, Math.min(384, Number.parseInt(body?.max_new_tokens ?? '240', 10) || 240));
  const temperature = Math.max(0, Math.min(1.0, Number(body?.temperature ?? 0)));

  let currentCounts;
  let backend = 'memory';
  try {
    const readResult = await getUsageCounts(keys);
    backend = readResult.backend;
    currentCounts = readResult.counts;
  } catch (error) {
    console.error('Rate-limit read error:', error);
    return res.status(503).json({ error: 'Rate-limit service temporarily unavailable. Please try again.' });
  }

  if (Math.max(...currentCounts) >= DAILY_LIMIT) {
    const quota = buildQuotaPayload(DAILY_LIMIT, dayInfo, backend);
    setRateHeaders(res, quota);
    return res.status(429).json({
      error: `Daily limit reached (${DAILY_LIMIT} chats/day). Your quota resets at midnight IST.`,
      quota,
    });
  }

  // Reserve slot atomically before calling the GPU endpoint to avoid concurrent burst bypasses.
  let incremented;
  try {
    incremented = await incrementUsageCounts(keys, dayInfo.ttlSec);
    backend = incremented.backend;
  } catch (error) {
    console.error('Rate-limit increment error:', error);
    return res.status(503).json({ error: 'Unable to reserve daily chat slot. Please retry.' });
  }

  const postMax = Math.max(...incremented.counts);
  if (postMax > DAILY_LIMIT) {
    await decrementUsageCounts(keys);
    const quota = buildQuotaPayload(DAILY_LIMIT, dayInfo, backend);
    setRateHeaders(res, quota);
    return res.status(429).json({
      error: `Daily limit reached (${DAILY_LIMIT} chats/day). Your quota resets at midnight IST.`,
      quota,
    });
  }

  const quota = buildQuotaPayload(postMax, dayInfo, backend);
  const rag = retrieveContext(latest.content, 3, 4);
  const upstreamMessages = messages.map((m) => ({ ...m }));
  if (rag.contextBlock && upstreamMessages.length > 0) {
    const lastIdx = upstreamMessages.length - 1;
    const combined = `${rag.contextBlock.trim()}\n\nUser question:\n${upstreamMessages[lastIdx].content}`;
    if (combined.length <= 1980) {
      upstreamMessages[lastIdx].content = combined;
    } else {
      const budget = Math.max(200, 1980 - upstreamMessages[lastIdx].content.length - 25);
      upstreamMessages[lastIdx].content = `${rag.contextBlock.trim().slice(0, budget)}\n\nUser question:\n${upstreamMessages[lastIdx].content}`;
    }
  }

  try {
    const upstream = await fetch(model.endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        api_key: apiKey,
        system_prompt: model.systemPrompt,
        messages: upstreamMessages,
        temperature,
        max_new_tokens: maxNewTokens,
        repetition_penalty: 1.08,
      }),
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });

    if (!upstream.ok) {
      await decrementUsageCounts(keys);
      const errText = await upstream.text().catch(() => '');
      console.error(`Upstream ${model.id} HTTP ${upstream.status}:`, errText.slice(0, 300));
      const status = upstream.status === 401 ? 502 : upstream.status >= 500 ? 502 : upstream.status;
      return res.status(status).json({
        error:
          upstream.status === 401
            ? 'Model authentication failed. Please verify UQAB_API_KEY in Vercel.'
            : 'The Uqab model could not respond right now. Your daily chat was not deducted.',
      });
    }

    const data = await upstream.json();
    const reply = String(data?.reply || '').trim();
    if (!reply) {
      await decrementUsageCounts(keys);
      return res.status(502).json({
        error: data?.error || 'The model returned an empty reply. Your daily chat was not deducted.',
      });
    }

    setRateHeaders(res, quota);
    return res.status(200).json({
      modelId: model.id,
      model: data?.model || `${model.label} (${model.params})`,
      reply,
      sources: rag.sources,
      n_tokens: Number(data?.n_tokens || 0),
      gen_sec: Number(data?.gen_sec || 0),
      tok_per_sec: Number(data?.tok_per_sec || 0),
      quota,
    });
  } catch (error) {
    await decrementUsageCounts(keys);
    const isTimeout = error?.name === 'TimeoutError' || error?.name === 'AbortError';
    console.error('Upstream request error:', error);
    return res.status(504).json({
      error: isTimeout
        ? 'The GPU took too long to wake up. Please try again in a moment — your daily chat was not deducted.'
        : 'Could not reach the Uqab model server. Your daily chat was not deducted.',
    });
  }
}
