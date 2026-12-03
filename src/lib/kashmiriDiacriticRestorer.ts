import * as ort from 'onnxruntime-web/wasm';

type RestorerInfo = {
  config: { max_len: number };
  vocab: string[];
  labels: string[];
};

const MARKS = ['', '\u0650', '\u064f', '\u064e'];
const REMOVABLE_MARKS = /[\u0650\u064f\u064e]/gu;
const MODEL_DIR = `${import.meta.env.BASE_URL}models/kashmiri-diacritic-restorer`;

let modelPromise: Promise<{ session: ort.InferenceSession; info: RestorerInfo; vocab: Map<string, number> }> | null = null;

async function loadModel() {
  if (modelPromise) return modelPromise;
  modelPromise = (async () => {
    const infoResponse = await fetch(`${MODEL_DIR}/model-info.json`);
    if (!infoResponse.ok) throw new Error('Kashmiri vowel restorer is unavailable.');
    const info = await infoResponse.json() as RestorerInfo;
    ort.env.wasm.numThreads = 1;
    ort.env.wasm.wasmPaths = {
      mjs: `${import.meta.env.BASE_URL}assets/onnxruntime/ort-wasm-simd-threaded.mjs`,
      wasm: `${import.meta.env.BASE_URL}assets/onnxruntime/ort-wasm-simd-threaded.wasm`
    };
    const session = await ort.InferenceSession.create(`${MODEL_DIR}/restorer_finetuned.onnx`, {
      executionProviders: ['wasm']
    });
    return {
      session,
      info,
      vocab: new Map(info.vocab.map((char, index) => [char, index + 2]))
    };
  })().catch(error => {
    modelPromise = null;
    throw error;
  });
  return modelPromise;
}

function splitIntoChunks(text: string, maxLength: number): string[] {
  const chars = Array.from(text);
  const chunks: string[] = [];
  let start = 0;
  while (start < chars.length) {
    let end = Math.min(start + maxLength, chars.length);
    if (end < chars.length) {
      let boundary = end;
      while (boundary > start && !/\s/u.test(chars[boundary - 1])) boundary--;
      if (boundary > start) end = boundary;
    }
    chunks.push(chars.slice(start, end).join(''));
    start = end;
  }
  return chunks;
}

/** Insert only Kashmiri kasra, damma and fatha predicted by the character tagger. */
export async function restoreKashmiriDiacritics(text: string): Promise<string> {
  const base = text.replace(REMOVABLE_MARKS, '');
  if (!base || !/\p{Script=Arabic}/u.test(base)) return text;

  const { session, info, vocab } = await loadModel();
  const restored: string[] = [];

  // English names or fallback transliterations can occur in otherwise Kashmiri
  // output. Leave those runs byte-for-byte unchanged.
  const segments = base.match(/[\p{Script=Arabic}\s]+|[^\p{Script=Arabic}\s]+/gu) || [base];
  for (const segment of segments) {
    if (!/\p{Script=Arabic}/u.test(segment)) {
      restored.push(segment);
      continue;
    }
    for (const piece of splitIntoChunks(segment, info.config.max_len)) {
      const chars = Array.from(piece);
      if (!chars.length) continue;
      // Export uses the model's fixed 384-character position range. Padding is
      // ID 0, which the encoder's attention mask excludes.
      const ids = new BigInt64Array(info.config.max_len);
      for (let i = 0; i < chars.length; i++) ids[i] = BigInt(vocab.get(chars[i]) ?? 1);
      const result = await session.run({
        input_ids: new ort.Tensor('int64', ids, [1, ids.length])
      });
      const logits = result.logits.data as Float32Array;
      const output: string[] = [];
      for (let i = 0; i < chars.length; i++) {
        output.push(chars[i]);
        if (/\s/u.test(chars[i])) continue;
        let best = 0;
        for (let mark = 1; mark < MARKS.length; mark++) {
          if (logits[i * MARKS.length + mark] > logits[i * MARKS.length + best]) best = mark;
        }
        if (best) output.push(MARKS[best]);
      }
      restored.push(output.join(''));
    }
  }

  return restored.join('');
}
