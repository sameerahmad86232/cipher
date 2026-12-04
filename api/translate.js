import { requestTranslation, TranslationServiceError } from '../src/lib/gradioTranslation.js';

export const config = { maxDuration: 300 };

export default async function handler(request, response) {
  response.setHeader('Cache-Control', 'no-store');
  if (request.method !== 'POST') {
    response.setHeader('Allow', 'POST');
    return response.status(405).json({ error: 'Method not allowed' });
  }
  const text = typeof request.body?.text === 'string' ? request.body.text.trim() : '';
  if (!text) return response.status(400).json({ error: 'Kashmiri text is required' });
  if (text.length > 4000) return response.status(413).json({ error: 'Text is too long' });

  try {
    const [english, normalizedKashmiri] = await requestTranslation(text, 'ks-en');
    return response.status(200).json({ english, normalizedKashmiri });
  } catch (error) {
    const code = error instanceof TranslationServiceError ? error.code : 'UPSTREAM_UNAVAILABLE';
    if (code === 'RATE_LIMITED') {
      response.setHeader('Retry-After', String(error.retryAfterSeconds));
      return response.status(429).json({ error: error.message, code });
    }
    // No submitted text or raw upstream exceptions in the response or logs.
    console.warn('Speech translation proxy:', code);
    return response.status(code === 'TIMEOUT' ? 504 : 502).json({
      error: error instanceof TranslationServiceError ? error.message : 'Translation failed',
      code,
    });
  }
}
