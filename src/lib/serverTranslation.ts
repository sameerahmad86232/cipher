import { requestTranslation, TranslationServiceError } from './gradioTranslation.js';

let nextOnlineAttempt = 0;
const OFFLINE_MODEL = 'Xenova/nllb-200-distilled-600M';

let offlineTranslatorPromise: Promise<any> | null = null;
let offlineModelReady = false;

export function isOfflineModelReady() {
  return offlineModelReady;
}

export async function loadOfflineTranslator(onProgress?: (message: string) => void) {
  if (offlineTranslatorPromise) return offlineTranslatorPromise;
  if (onProgress) onProgress('Loading offline model…');

  const dynamicImport = new Function('url', 'return import(url)');
  offlineTranslatorPromise = (
    dynamicImport('https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.7.2') as Promise<any>
  ).then(async ({ pipeline, env }: any) => {
    env.useBrowserCache = true;
    env.allowRemoteModels = true;
    const translator = await pipeline('translation', OFFLINE_MODEL, {
      dtype: 'q4',
      progress_callback: (event: any) => {
        if (event?.status === 'progress' && Number.isFinite(event.progress)) {
          if (onProgress) onProgress(`Downloading offline model… ${Math.round(event.progress)}%`);
        } else if (event?.status === 'initiate') {
          if (onProgress) onProgress('Preparing offline model…');
        }
      }
    });
    offlineModelReady = true;
    if (onProgress) onProgress('Offline model ready on this device');
    return translator;
  }).catch(error => {
    offlineTranslatorPromise = null;
    offlineModelReady = false;
    if (onProgress) onProgress('Offline model could not be loaded');
    throw error;
  });

  return offlineTranslatorPromise;
}

export async function offlineTranslate(
  text: string,
  direction: 'ks-en' | 'en-ks',
  onProgress?: (message: string) => void
): Promise<string> {
  const translator = await loadOfflineTranslator(onProgress);
  const source = direction === 'ks-en' ? 'kas_Arab' : 'eng_Latn';
  const target = direction === 'ks-en' ? 'eng_Latn' : 'kas_Arab';
  const result = await translator(text, { src_lang: source, tgt_lang: target });
  return result?.[0]?.translation_text || '';
}

export async function serverTranslate(
  text: string,
  direction: 'ks-en' | 'en-ks',
  signal?: AbortSignal,
  onStatusChange?: (msg: string) => void
): Promise<[string, string, string, string, string]> {
  if (signal?.aborted) throw signal.reason;
  const remaining = Math.ceil((nextOnlineAttempt - Date.now()) / 1000);
  if (remaining > 0) {
    throw new TranslationServiceError(
      'RATE_LIMITED', 'The online translator is busy. Try again later or switch to Offline mode.', remaining
    );
  }
  try {
    return await requestTranslation(text, direction, {
      signal,
      timeoutMs: 60_000,
      onQueued: () => onStatusChange?.('Waiting for the online translator…'),
    });
  } catch (error) {
    if (error instanceof TranslationServiceError && error.code === 'RATE_LIMITED') {
      nextOnlineAttempt = Math.max(nextOnlineAttempt, Date.now() + (error.retryAfterSeconds ?? 30) * 1000);
    }
    throw error;
  }
}
