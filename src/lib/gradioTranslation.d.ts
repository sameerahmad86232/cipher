export type TranslationResult = [string, string, string, string, string];
export class TranslationServiceError extends Error {
  constructor(code: string, message: string, retryAfterSeconds?: number | null);
  readonly code: string;
  readonly retryAfterSeconds: number | null;
}
export function translatedResult(payload: unknown): TranslationResult;
export function requestTranslation(
  text: string, direction: 'ks-en' | 'en-ks',
  options?: { signal?: AbortSignal; timeoutMs?: number; onQueued?: () => void; fetcher?: typeof fetch },
): Promise<TranslationResult>;
