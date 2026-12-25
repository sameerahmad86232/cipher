import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DATA_DIR = path.resolve(HERE, '../data');

const STRIP_MARKS_RE = /[\u064B-\u065F\u0670]/gu;
const AR_WORD_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]+/gu;
const TOKEN_RE = /[a-z0-9]{2,}|[\u0600-\u06FF\u0750-\u077F]{2,}/giu;
const STOP_WORDS = new Set([
  'is', 'in', 'of', 'to', 'on', 'at', 'an', 'by', 'it', 'be', 'as', 'or', 'if', 'we', 'me', 'my', 'us', 'he', 'do', 'so', 'no', 'up',
  'the', 'and', 'for', 'are', 'but', 'not', 'you', 'all', 'can', 'had', 'her', 'was', 'one', 'our', 'out',
  'day', 'get', 'has', 'him', 'his', 'how', 'man', 'new', 'now', 'old', 'see', 'two', 'way', 'who', 'did',
  'its', 'let', 'put', 'say', 'she', 'too', 'use', 'what', 'when', 'where', 'which', 'with', 'from', 'that',
  'this', 'have', 'been', 'will', 'your', 'about', 'into', 'than', 'them', 'then', 'they', 'some', 'give',
  'tell', 'does', 'explain', 'translate', 'kashmiri', 'english', 'word', 'words', 'mean', 'meaning', 'means',
  'difference', 'between', 'please', 'write', 'short', 'simple', 'example', 'examples', 'correct',
  'منز', 'تہ', 'اکھ', 'کیاہ', 'کس', 'پؠٹھ', 'پٹھ', 'خاطر', 'چھ', 'چھی', 'چھہ', 'اوس', 'اس',
]);

export const ABSTENTION_MESSAGE_KS =
  'مےٚ چھُنہٕ یَتھ سوالَس بابت پَکٕ زانٛکٲری موٗجوٗد۔ مِہربٲنی کٔرِتھ سُوال واضِح کٔرِو یا کانٛہہ پَکٕ حَوالہٕ دِیو۔';
export const ABSTENTION_MESSAGE_EN =
  "I don't have verified information to answer this question accurately. Please clarify or share a reliable source.";

const RRF_K = 60;
const MIN_RETRIEVAL_SCORE = Number.parseFloat(process.env.RAG_MIN_SCORE || '4.2');

let cache = null;

function stripMarks(s) {
  return String(s || '')
    .replace(STRIP_MARKS_RE, '')
    .replace(/\u0640/g, '')
    .replace(/ك|ڪ/g, 'ک')
    .replace(/ي|ى/g, 'ی');
}

function tokenize(text) {
  const norm = stripMarks(String(text || '').toLowerCase());
  const raw = norm.match(TOKEN_RE) || [];
  const out = [];
  for (const tok of raw) {
    if (!STOP_WORDS.has(tok)) out.push(tok);
  }
  return out;
}

function charTrigrams(text) {
  const s = stripMarks(String(text || '').toLowerCase()).replace(/\s+/g, ' ').trim();
  const grams = new Set();
  if (s.length < 3) {
    if (s) grams.add(s);
    return grams;
  }
  for (let i = 0; i <= s.length - 3 && grams.size < 256; i += 1) {
    grams.add(s.slice(i, i + 3));
  }
  return grams;
}

function trigramOverlap(qGrams, docText) {
  if (qGrams.size === 0) return 0;
  const dGrams = charTrigrams(docText);
  let hit = 0;
  for (const g of qGrams) {
    if (dGrams.has(g)) hit += 1;
  }
  return hit / qGrams.size;
}

function loadRagBundle() {
  if (cache) return cache;
  const docsV3Path = path.join(DATA_DIR, 'rag_docs_v3.json.gz');
  const docsV2Path = path.join(DATA_DIR, 'rag_docs_v2.json');
  const docsV1Path = path.join(DATA_DIR, 'rag_docs.json');
  const lexPath = path.join(DATA_DIR, 'rag_lexicon.json');
  const aliasPath = path.join(DATA_DIR, 'rag_aliases.json');
  const embMetaPath = path.join(DATA_DIR, 'rag_embeddings_meta.json');
  const embBinPath = path.join(DATA_DIR, 'rag_embeddings.bin');

  let docsPath = '';
  let docs = [];
  if (fs.existsSync(docsV3Path)) {
    docsPath = docsV3Path;
    docs = JSON.parse(zlib.gunzipSync(fs.readFileSync(docsV3Path)).toString('utf8'));
  } else {
    docsPath = fs.existsSync(docsV2Path) ? docsV2Path : docsV1Path;
    docs = fs.existsSync(docsPath) ? JSON.parse(fs.readFileSync(docsPath, 'utf8')) : [];
  }
  const lexicon = fs.existsSync(lexPath) ? JSON.parse(fs.readFileSync(lexPath, 'utf8')) : [];
  const redirectAliases = fs.existsSync(aliasPath) ? JSON.parse(fs.readFileSync(aliasPath, 'utf8')) : {};

  // Optional precomputed dense embeddings (Float32Array row-major, L2-normalized)
  let embeddings = null;
  if (fs.existsSync(embMetaPath) && fs.existsSync(embBinPath)) {
    try {
      const meta = JSON.parse(fs.readFileSync(embMetaPath, 'utf8'));
      const buf = fs.readFileSync(embBinPath);
      const vecs = new Float32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4);
      if (meta.dim > 0 && vecs.length === docs.length * meta.dim) {
        embeddings = { dim: meta.dim, model: meta.model || 'unknown', vecs };
      }
    } catch (err) {
      console.error('Embedding index load warning:', err);
    }
  }

  // Build inverted index over docs (diacritic-stripped tokens for forgiving lookup)
  const inverted = new Map();
  const docLens = new Float32Array(docs.length);
  let totalLen = 0;
  for (let i = 0; i < docs.length; i += 1) {
    const d = docs[i];
    const titleToks = tokenize(d.title || '');
    const bodyToks = tokenize(d.text || '');
    const len = titleToks.length + bodyToks.length || 1;
    docLens[i] = len;
    totalLen += len;
    const tf = new Map();
    for (const t of titleToks) tf.set(t, (tf.get(t) || 0) + 3);
    for (const t of bodyToks) tf.set(t, (tf.get(t) || 0) + 1);
    for (const [tok, count] of tf.entries()) {
      let arr = inverted.get(tok);
      if (!arr) {
        arr = [];
        inverted.set(tok, arr);
      }
      arr.push(i, count);
    }
  }
  const avgDocLen = docs.length ? totalLen / docs.length : 38;

  // Build fast lookup maps for lexicon ([ks, en, pos])
  const lexByKs = new Map();
  const lexByEn = new Map();
  for (let i = 0; i < lexicon.length; i += 1) {
    const [ks, en, pos] = lexicon[i];
    const ksKey = stripMarks(ks);
    if (ksKey && !lexByKs.has(ksKey)) lexByKs.set(ksKey, [ks, en, pos]);
    const enNorm = String(en || '').toLowerCase().trim();
    if (enNorm) {
      for (const part of enNorm.split(/[;,/]/)) {
        const key = part.trim();
        if (key && key.length >= 2 && key.length <= 32 && !lexByEn.has(key)) {
          lexByEn.set(key, [ks, en, pos]);
        }
      }
    }
  }

  cache = {
    bundleName: path.basename(docsPath),
    docs,
    lexicon,
    redirectAliases,
    inverted,
    docLens,
    avgDocLen,
    lexByKs,
    lexByEn,
    embeddings,
    diacritizer: null,
  };
  return cache;
}

const CROSS_LINGUAL_ALIASES = [
  ['mahjoor', 'mahjur', 'مہجور', 'پلوامہ', 'مِتریگام'],
  ['lal', 'ded', 'lalleshwari', 'لَل', 'دؠد', 'واخ', 'vakh', 'vakhs'],
  ['nund', 'rishi', 'noor', 'نُند', 'رؠشی', 'شروک', 'shruk', 'shrukh', 'charar'],
  ['habba', 'khatoon', 'zoon', 'حَبہ', 'خاتون', 'زوٗن', 'چندرہار'],
  ['rasul', 'mir', 'رسول', 'میر', 'ڈورو'],
  ['mahmud', 'mahmood', 'gami', 'محمود', 'گامی'],
  ['azad', 'abdul', 'ahad', 'آزاد', 'چاڈورہ', 'budgam'],
  ['rahim', 'rahman', 'rahi', 'رحمان', 'راہی', 'jnanpith'],
  ['zinda', 'kaul', 'masterji', 'زندہ', 'کول', 'sumran'],
  ['nadim', 'dinanath', 'نادم', 'دینہ'],
  ['ali', 'kashmiri', 'luqman', 'لقمان', 'لُقمان', 'globe', 'گلوب', 'celestial'],
  ['srinagar', 'سرینگر', 'سریٖنَگَر'],
  ['jhelum', 'vyeth', 'vitasta', 'وؠتھ', 'ویتھ', 'جہلم'],
  ['pampore', 'pampor', 'saffron', 'zafran', 'پامپور', 'کونگ', 'زعفران'],
  ['pulwama', 'پلوامہ', 'anantnag', 'اننتناگ', 'baramulla', 'بارہمولہ', 'sopore', 'سوپور'],
  ['gulmarg', 'گلمرگ', 'pahalgam', 'پہلگام', 'sonamarg', 'سونہ', 'مرگ'],
  ['dal', 'ڈل', 'wular', 'وولر', 'manasbal', 'مانسبل', 'nigeen', 'نگین'],
  ['chillai', 'kalan', 'چلہ', 'کلان', 'وند', 'winter'],
  ['kangri', 'kangir', 'کانگر', 'کانٛگِر'],
  ['wazwan', 'وازوان', 'وازٕوان', 'rista', 'gushtaba', 'rogan', 'yakhni'],
  ['kahwa', 'کہوہ', 'قہوہ', 'noon', 'chai', 'نون'],
  ['wanwun', 'ون', 'وُن', 'rouf', 'روف', 'chakri', 'چکری'],
  ['pashmina', 'پشمینہ', 'kani', 'کانی', 'sozni', 'سوزنی', 'papier', 'پیپر', 'مٲشی'],
  ['sonth', 'سۄنٛتھ', 'harud', 'ہَرُد', 'retkol', 'ریٚتہٕ', 'wand', 'وَنٛد'],
  ['budshah', 'zain', 'abidin', 'بُڈشاہ', 'زین', 'العابدین'],
  ['kalhana', 'rajatarangini', 'کلہن', 'راجترنگنی'],
  ['hamdani', 'hamdan', 'khanqah', 'ہمدانی', 'خانقاہ'],
  ['maqbool', 'kralawari', 'gulrez', 'مقبول', 'کرالہ', 'گلریز'],
  ['shamas', 'faqir', 'soch', 'kral', 'شمس', 'فقیر', 'سوچ'],
  ['shahtoosh', 'شاہتوٗش', 'shawl', 'شال'],
  ['proverb', 'saying', 'ژَلِہ', 'گَلِہ', 'بَہار'],
  ['water', 'آب', 'book', 'کتاب', 'mother', 'مٲج', 'father', 'مول', 'house', 'گَرٕ'],
  // Science, Health, Astronomy & Technology cross-lingual aliases
  ['science', 'ساینس', 'سائنس', 'فزکس', 'physics', 'chemistry', 'کیمیا', 'biology', 'بائیولوجی'],
  ['sun', 'سِری', 'آفتاب', 'solar', 'moon', 'زوٗن', 'earth', 'زٔمیٖن', 'star', 'تارکھ', 'planet', 'سیارہ'],
  ['heart', 'دِل', 'brain', 'دِماغ', 'blood', 'خوٗن', 'lung', 'پھپھڑ', 'kidney', 'گُردٕ', 'liver', 'جِگر'],
  ['medicine', 'دَوا', 'health', 'صحت', 'صیحَتھ', 'disease', 'بیمٲرؠ', 'vaccine', 'ویکسین', 'diabetes', 'شوگر'],
  ['gravity', 'کشش', 'thiqal', 'energy', 'توانٲیی', 'electricity', 'بِجلی', 'light', 'گاش', 'روشنی'],
  ['computer', 'کمپیوٗٹَر', 'کمپیوٹر', 'internet', 'انٹرنیٹ', 'artificial', 'intelligence', 'اے آی'],
  ['earthquake', 'بُنیُل', 'بٕنیُل', 'volcano', 'آتش', 'climate', 'مۄسَم', 'snow', 'شیٖن', 'rain', 'روٗد'],
  ['agriculture', 'زِراتھ', 'زِراعت', 'apple', 'ژوٗنٛٹھ', 'walnut', 'ڈوٗن', 'forest', 'جَنٛگَل', 'tree', 'کُل'],
];

function expandQueryTokens(baseTokens, rawQuery, redirectAliases) {
  const expanded = new Set(baseTokens);
  // 1. Cross-lingual curated aliases
  for (const group of CROSS_LINGUAL_ALIASES) {
    const cleanGroup = group.map((g) => stripMarks(g.toLowerCase()));
    if (cleanGroup.some((g) => expanded.has(g))) {
      for (const g of cleanGroup) expanded.add(g);
    }
  }
  // 2. ks.wikipedia.org redirect aliases (4,844 Kashmiri spelling variants!)
  const qNorm = stripMarks(String(rawQuery || '').toLowerCase());
  for (const tok of baseTokens) {
    const mapped = redirectAliases?.[tok];
    if (mapped) {
      for (const mt of tokenize(mapped)) expanded.add(mt);
    }
  }
  // Also match exact multi-word redirect aliases contained in the query
  if (qNorm.length >= 4 && redirectAliases) {
    const words = qNorm.match(TOKEN_RE) || [];
    for (let i = 0; i < words.length; i += 1) {
      const bi = words[i + 1] ? `${words[i]} ${words[i + 1]}` : null;
      if (bi && redirectAliases[bi]) {
        for (const mt of tokenize(redirectAliases[bi])) expanded.add(mt);
      }
    }
  }
  return [...expanded];
}

function searchDenseEmbeddings(queryVec, embeddings, topK = 40) {
  if (!queryVec || !embeddings || queryVec.length !== embeddings.dim) return [];
  const { dim, vecs } = embeddings;
  const nDocs = vecs.length / dim;
  const hits = [];
  for (let i = 0; i < nDocs; i += 1) {
    const off = i * dim;
    let dot = 0;
    for (let d = 0; d < dim; d += 1) dot += queryVec[d] * vecs[off + d];
    if (dot > 0.25) hits.push({ id: i, score: dot });
  }
  hits.sort((a, b) => b.score - a.score);
  return hits.slice(0, topK);
}

function confidenceLabel(rerankScore) {
  if (rerankScore >= 12.0) return 'high';
  if (rerankScore >= 6.5) return 'medium';
  return 'low';
}

function rerankCandidates(candidates, docs, query, baseTokens, qTrigrams) {
  const qNorm = stripMarks(String(query || '').toLowerCase()).trim();
  const baseSet = new Set(baseTokens);

  return candidates
    .map((c) => {
      const d = docs[c.id];
      const titleNorm = stripMarks(d.title || '').toLowerCase();
      const textNorm = stripMarks(d.text || '').toLowerCase();
      const titleToks = tokenize(d.title || '');
      const titleHitRatio = baseTokens.length
        ? titleToks.filter((t) => baseSet.has(t)).length / Math.max(1, Math.min(baseTokens.length, 4))
        : 0;
      const phraseBonus = qNorm.length >= 4 && (titleNorm.includes(qNorm) || textNorm.includes(qNorm)) ? 2.8 : 0;
      const triScore = trigramOverlap(qTrigrams, `${titleNorm} ${textNorm.slice(0, 320)}`);
      const isCuratedCard = d.t && !['wiki', 'wiki_lead', 'wiki_body', 'wiki_table', 'wiki_fact', 'wiki_infobox', 'poem', 'lexicon_card', 'parallel_ref'].includes(d.t);
      const exactTitleBonus = qNorm.length >= 2 && titleNorm === qNorm ? 18.0 : (qNorm.length >= 3 && titleNorm.startsWith(qNorm) ? 6.0 : 0);
      const tierBoost = d.tier === 'gold' ? 1.15 : d.tier === 'silver' ? 1.0 : 1.05;
      const cardBoost = isCuratedCard ? 1.32 : d.t === 'wiki_body' ? 1.12 : d.t === 'wiki_lead' ? 1.1 : d.t === 'wiki_fact' ? 0.78 : 1.0;

      // Combine BM25 + optional dense RRF + rerank signals
      const baseSignal = c.bm25 + (c.rrf > 0 ? c.rrf * 180 : 0);
      const rerankScore = (baseSignal + phraseBonus + exactTitleBonus + titleHitRatio * 4.5 + triScore * 2.5) * cardBoost * tierBoost;
      return { ...c, doc: d, rerankScore, triScore, titleHitRatio };
    })
    .sort((a, b) => b.rerankScore - a.rerankScore);
}

/**
 * Synchronous hybrid BM25 + alias + reranker retrieval (supports optional dense vector fusion).
 * Returns structured cards with exact citations AND an abstention decision when nothing matches.
 */
export function retrieveContext(query, maxDocs = 3, maxLex = 4, options = {}) {
  try {
    const bundle = loadRagBundle();
    const { docs, inverted, docLens, avgDocLen, lexByKs, lexByEn, redirectAliases, embeddings, bundleName } = bundle;
    const baseTokens = [...new Set(tokenize(query))];
    if (baseTokens.length === 0) {
      return {
        snippets: [],
        sources: [],
        cards: [],
        contextBlock: '',
        abstained: true,
        confidence: 'low',
        reason: 'empty_query',
        bundle: bundleName,
        mode: 'bm25_rerank',
      };
    }

    const qTokens = expandQueryTokens(baseTokens, query, redirectAliases);
    const baseSet = new Set(baseTokens);
    const qTrigrams = charTrigrams(query);

    // Stage 1a: BM25 keyword retrieval
    const bm25Scores = new Map();
    const N = docs.length || 1;
    const k1 = 1.2;
    const b = 0.65;
    for (const tok of qTokens) {
      const postings = inverted.get(tok);
      if (!postings) continue;
      const df = postings.length / 2;
      const idf = Math.log(1 + (N - df + 0.5) / (df + 0.5));
      const weight = baseSet.has(tok) ? 1.0 : 0.65;
      for (let j = 0; j < postings.length; j += 2) {
        const docId = postings[j];
        const tf = postings[j + 1];
        const normTf = (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * (docLens[docId] / avgDocLen)));
        bm25Scores.set(docId, (bm25Scores.get(docId) || 0) + weight * idf * normTf);
      }
    }

    const bm25Top = [...bm25Scores.entries()]
      .sort((a, b2) => b2[1] - a[1])
      .slice(0, 60);

    // Stage 1b: Optional dense embedding search + Reciprocal Rank Fusion (RRF)
    const denseTop = options.queryEmbedding && embeddings
      ? searchDenseEmbeddings(options.queryEmbedding, embeddings, 40)
      : [];

    const candMap = new Map();
    bm25Top.forEach(([id, score], rank) => {
      candMap.set(id, { id, bm25: score, dense: 0, rrf: 1 / (RRF_K + rank + 1) });
    });
    denseTop.forEach(({ id, score }, rank) => {
      const prev = candMap.get(id) || { id, bm25: 0, dense: 0, rrf: 0 };
      prev.dense = score;
      prev.rrf += 1 / (RRF_K + rank + 1);
      candMap.set(id, prev);
    });

    // Stage 2: Rerank candidates
    const minScore = typeof options.minScore === 'number' ? options.minScore : MIN_RETRIEVAL_SCORE;
    const reranked = rerankCandidates([...candMap.values()], docs, query, baseTokens, qTrigrams)
      .filter((x) => x.rerankScore >= minScore)
      .slice(0, maxDocs * 2);

    // Direct precision triggers for Kashmiri copula/ergative grammar questions
    const rawQ = String(query || '');
    const directCards = [];
    if (/چھُ|چھےٚ|چھِ|copula|gender agreement|pronoun/i.test(rawQ)) {
      const c = docs.find((d) => d.t === 'grammar_copula');
      if (c) directCards.push({ doc: c, rerankScore: 99, bm25: 99, dense: 0 });
    }
    if (/ergative|مےٚ|تٔمۍ|راتھ|past tense/i.test(rawQ)) {
      const c = docs.find((d) => d.t === 'grammar_ergative');
      if (c) directCards.push({ doc: c, rerankScore: 99, bm25: 99, dense: 0 });
    }

    const snippets = [];
    const sources = [];
    const cards = [];
    const seenSrc = new Set();

    for (const item of [...directCards, ...reranked]) {
      if (snippets.length >= maxDocs) break;
      const d = item.doc;
      const key = `${d.src}|${d.title}`;
      if (seenSrc.has(key)) continue;
      seenSrc.add(key);
      const citation = d.url ? `${d.src} — ${d.url}` : d.src;
      snippets.push(`[${citation}${d.lic ? ` | ${d.lic}` : ''}] ${d.text}`);
      sources.push({
        id: d.id || '',
        src: d.src,
        title: d.title,
        type: d.t || 'ref',
        url: d.url || '',
        license: d.lic || '',
        tier: d.tier || '',
        score: Number(item.rerankScore.toFixed(2)),
        confidence: confidenceLabel(item.rerankScore),
      });
      cards.push(d);
    }

    // Exact dictionary gloss lookup (prevents fabricated word definitions!)
    const lexHits = [];
    const qLower = stripMarks(rawQ.toLowerCase());
    const arWords = qLower.match(AR_WORD_RE) || [];
    for (const w of arWords) {
      if (lexHits.length >= maxLex) break;
      const hit = lexByKs.get(w);
      if (hit) lexHits.push(`${hit[0]} = ${hit[1]}${hit[2] ? ` (${hit[2]})` : ''}`);
    }
    const quoted = [...rawQ.matchAll(/['"«]([a-zA-Z\s-]{2,28})['"»]/g)].map((m) => m[1].toLowerCase().trim());
    for (const term of [...quoted, ...qTokens]) {
      if (lexHits.length >= maxLex) break;
      const hit = lexByEn.get(term);
      if (hit) {
        const entry = `${hit[0]} = ${hit[1]}${hit[2] ? ` (${hit[2]})` : ''}`;
        if (!lexHits.includes(entry)) lexHits.push(entry);
      }
    }
    if (lexHits.length > 0) {
      snippets.push(`[Verified Kashmiri Dictionary] ${lexHits.join(' | ')}`);
      sources.push({
        id: 'dict_kaeshir',
        src: 'Kaeshir Dictionary (20K)',
        title: `${lexHits.length} verified entries`,
        type: 'dict',
        url: '',
        license: 'Verified Lexicon',
        tier: 'gold',
        score: 10.0,
        confidence: 'high',
      });
    }

    // Stage 3: Abstention decision when retrieval found nothing relevant!
    const topScore = sources.length > 0 ? Math.max(...sources.map((s) => s.score)) : 0;
    if (snippets.length === 0) {
      return {
        snippets: [],
        sources: [],
        cards: [],
        contextBlock:
          '\n\nGROUNDING RULE: No verified reference card matched this question. ' +
          `If you do not know the exact verified answer, respond honestly with: "${ABSTENTION_MESSAGE_KS}" (${ABSTENTION_MESSAGE_EN}) instead of guessing names, dates, or numbers.`,
        abstained: true,
        confidence: 'low',
        reason: 'no_relevant_card',
        bundle: bundleName,
        mode: denseTop.length > 0 ? 'hybrid_bm25_dense_rrf_rerank' : 'bm25_alias_rerank',
      };
    }

    const contextBlock =
      '\n\nVerified reference cards (use ONLY facts, dates, names, quotes, and word meanings supported here; cite the source title/URL; if a detail is missing, say clearly you cannot confirm instead of guessing):\n' +
      snippets.map((s, idx) => `${idx + 1}. ${s}`).join('\n');

    return {
      snippets,
      sources,
      cards,
      contextBlock,
      abstained: false,
      confidence: confidenceLabel(topScore),
      reason: 'ok',
      bundle: bundleName,
      mode: denseTop.length > 0 ? 'hybrid_bm25_dense_rrf_rerank' : 'bm25_alias_rerank',
    };
  } catch (err) {
    console.error('RAG retrieval error:', err);
    return {
      snippets: [],
      sources: [],
      cards: [],
      contextBlock: '',
      abstained: true,
      confidence: 'low',
      reason: 'retrieval_error',
      bundle: 'error',
      mode: 'error',
    };
  }
}

/**
 * Optional async wrapper that fetches a query embedding from UQAB_EMBED_URL when configured,
 * then runs hybrid BM25 + dense RRF + reranking. Falls back cleanly to BM25+alias+rerank.
 */
export async function retrieveContextHybrid(query, maxDocs = 3, maxLex = 4, options = {}) {
  const embedUrl = process.env.UQAB_EMBED_URL;
  const bundle = loadRagBundle();
  if (embedUrl && bundle.embeddings) {
    try {
      const resp = await fetch(embedUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: String(query || '').slice(0, 1000) }),
        signal: AbortSignal.timeout(4000),
      });
      if (resp.ok) {
        const data = await resp.json();
        const vec = Array.isArray(data?.embedding) ? Float32Array.from(data.embedding) : null;
        if (vec && vec.length === bundle.embeddings.dim) {
          return retrieveContext(query, maxDocs, maxLex, { ...options, queryEmbedding: vec });
        }
      }
    } catch {
      // Graceful fallback to BM25 + alias expansion + reranking
    }
  }
  return retrieveContext(query, maxDocs, maxLex, options);
}

function getDiacritizer() {
  const bundle = loadRagBundle();
  if (bundle.diacritizer !== null) return bundle.diacritizer;
  const fp = path.join(DATA_DIR, 'kashmiri_diacritizer_lexicon.json');
  bundle.diacritizer = fs.existsSync(fp) ? JSON.parse(fs.readFileSync(fp, 'utf8')) : {};
  return bundle.diacritizer;
}

function pickTopForm(dist) {
  if (!dist || typeof dist !== 'object') return null;
  let best = null;
  let bestCount = -1;
  for (const [form, count] of Object.entries(dist)) {
    if (count > bestCount) {
      bestCount = count;
      best = form;
    }
  }
  return best;
}

/**
 * Skeleton-safe lexicon + bigram diacritic restoration (preserves already-vocalized words).
 */
export function restoreKashmiriDiacritics(text) {
  try {
    const raw = String(text || '').trim();
    if (!raw) return raw;
    const lex = getDiacritizer();
    const unigrams = lex?.unigrams;
    const bigrams = lex?.bigrams;
    if (!unigrams) return raw;

    const tokens = raw.split(/(\s+)/);
    let prevBase = '^';
    let restoredAny = false;

    const out = tokens.map((tok) => {
      if (!tok || /^\s+$/.test(tok)) return tok;
      if (!/[\u0600-\u06FF\u0750-\u077F]/.test(tok)) return tok;

      const m = tok.match(/^([^\u0600-\u06FF\u0750-\u077F]*)([\u0600-\u06FF\u0750-\u077F]+)([^\u0600-\u06FF\u0750-\u077F]*)$/);
      if (!m) return tok;
      const [, pre, word, post] = m;
      const base = stripMarks(word);

      const hasMarks = STRIP_MARKS_RE.test(word);
      STRIP_MARKS_RE.lastIndex = 0;

      let chosen = word;
      if (!hasMarks) {
        const bg = bigrams?.[`${prevBase}\t${base}`];
        const candidate = (bg && pickTopForm(bg)) || pickTopForm(unigrams[base]);
        if (candidate && stripMarks(candidate) === base && candidate !== word) {
          chosen = candidate;
          restoredAny = true;
        }
      }
      prevBase = base;
      return `${pre}${chosen}${post}`;
    });

    return restoredAny ? out.join('') : raw;
  } catch (err) {
    console.error('Diacritizer error:', err);
    return String(text || '').trim();
  }
}
