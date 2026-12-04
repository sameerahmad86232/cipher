const ENDPOINT = 'https://sameer0313-koshur-lughat.hf.space/gradio_api/call/translate';
const DIRECTIONS = { 'ks-en': 'Kashmiri → English', 'en-ks': 'English → Kashmiri' };
const ERROR_TEXT = /^(?:translation error|model error|runtimeerror)\s*:/i;
const MAX_STREAM_BYTES = 1024 * 1024;

export class TranslationServiceError extends Error {
  constructor(code, message, retryAfterSeconds = null) {
    super(message);
    this.name = 'TranslationServiceError';
    this.code = code;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

function unavailable() {
  return new TranslationServiceError('UPSTREAM_UNAVAILABLE', 'Online translation is unavailable right now. Try again later.');
}

function invalidResult() {
  return new TranslationServiceError('INVALID_RESULT', 'The online translator did not return a usable translation.');
}

export function translatedResult(payload) {
  if (!Array.isArray(payload) || typeof payload[0] !== 'string' ||
      !payload[0].trim() || ERROR_TEXT.test(payload[0].trim())) {
    throw invalidResult();
  }
  const field = i => typeof payload[i] === 'string' ? payload[i].trim() : '';
  return [field(0), field(1), field(2), field(3), field(4)];
}

function retryAfter(response) {
  const header = response.headers.get('Retry-After')?.trim();
  if (!header || /^-\d+$/.test(header)) return 30;
  const seconds = /^\d+$/.test(header) ? Number(header) : (Date.parse(header) - Date.now()) / 1000;
  return Number.isFinite(seconds) ? Math.max(1, Math.ceil(seconds)) : 30;
}

function checkResponse(response) {
  if (response.ok) return;
  if (response.status === 429) {
    const seconds = retryAfter(response);
    throw new TranslationServiceError('RATE_LIMITED', 'The online translator is busy. Try again later or switch to Offline mode.', seconds);
  }
  throw unavailable();
}

async function readEvents(body) {
  if (!body) throw invalidResult();
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let bytes = 0;
  let pending = '';
  let event = '';
  let data = [];
  function finish() {
    const name = event;
    const payload = data.join('\n');
    event = '';
    data = [];
    if (name === 'error') throw unavailable();
    if (name === 'complete') {
      let parsed;
      try { parsed = JSON.parse(payload); } catch { throw invalidResult(); }
      return translatedResult(parsed);
    }
  }
  function feed(line) {
    if (!line) return finish();
    if (line[0] === ':') return;
    const colon = line.indexOf(':');
    const key = colon < 0 ? line : line.slice(0, colon);
    const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '');
    if (key === 'event') event = value;
    if (key === 'data') data.push(value);
  }
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (!done) {
        bytes += value.byteLength;
        if (bytes > MAX_STREAM_BYTES) throw invalidResult();
      }
      const lines = (pending + decoder.decode(value, { stream: !done })).split('\n');
      pending = lines.pop() ?? '';
      for (const line of lines) {
        const result = feed(line.replace(/\r$/, ''));
        if (result) return result;
      }
      if (done) break;
    }
    if (pending) {
      const result = feed(pending.replace(/\r$/, ''));
      if (result) return result;
    }
    const result = finish();
    if (result) return result;
    throw invalidResult();
  } finally {
    // Don't wait for a broken upstream to finish after receiving a terminal event.
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export async function requestTranslation(text, direction, {
  signal, timeoutMs = 270_000, onQueued, fetcher = fetch,
} = {}) {
  if (!Object.hasOwn(DIRECTIONS, direction) || typeof text !== 'string' || !text.trim()) {
    throw new TranslationServiceError('INVALID_INPUT', 'Enter text and select a valid translation direction.');
  }
  if (text.length > 4000) throw new TranslationServiceError('INVALID_INPUT', 'Text is too long.');
  const deadline = AbortSignal.timeout(timeoutMs);
  const combined = signal ? AbortSignal.any([signal, deadline]) : deadline;
  try {
    combined.throwIfAborted();
    const queued = await fetcher(ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ data: [text, DIRECTIONS[direction]] }),
      signal: combined,
    });
    checkResponse(queued);
    let eventId;
    try { ({ event_id: eventId } = await queued.json()); }
    catch (error) {
      if (combined.aborted) throw error;
      throw invalidResult();
    }
    if (typeof eventId !== 'string' || !eventId.trim() || eventId.length > 256) throw invalidResult();
    onQueued?.();
    const result = await fetcher(`${ENDPOINT}/${encodeURIComponent(eventId)}`, {
      headers: { Accept: 'text/event-stream' },
      signal: combined,
    });
    checkResponse(result);
    return await readEvents(result.body);
  } catch (error) {
    if (signal?.aborted) throw signal.reason;
    if (deadline.aborted) throw new TranslationServiceError('TIMEOUT', 'Online translation timed out. Try again later.');
    if (error instanceof TranslationServiceError) throw error;
    throw unavailable();
  }
}
