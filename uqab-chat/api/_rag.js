import fs from 'node:fs';
import path from 'node:path';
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
  'منز', 'تہ', 'اکھ', 'کیاہ', 'کس', 'پؠٹھ', 'خاطر',
]);

let cache = null;

function stripMarks(s) {
  return String(s || '').replace(STRIP_MARKS_RE, '').replace(/\u0640/g, '');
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

function loadRagBundle() {
  if (cache) return cache;
  const docsPath = path.join(DATA_DIR, 'rag_docs.json');
  const lexPath = path.join(DATA_DIR, 'rag_lexicon.json');

  const docs = fs.existsSync(docsPath) ? JSON.parse(fs.readFileSync(docsPath, 'utf8')) : [];
  const lexicon = fs.existsSync(lexPath) ? JSON.parse(fs.readFileSync(lexPath, 'utf8')) : [];

  // Build inverted index over docs (diacritic-stripped tokens for forgiving lookup)
  const inverted = new Map();
  const docLens = new Float32Array(docs.length);
  for (let i = 0; i < docs.length; i += 1) {
    const d = docs[i];
    const titleToks = tokenize(d.title || '');
    const bodyToks = tokenize(d.text || '');
    docLens[i] = titleToks.length + bodyToks.length || 1;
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

  cache = { docs, lexicon, inverted, docLens, lexByKs, lexByEn, diacritizer: null };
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
  ['srinagar', 'سرینگر', 'سریٖنَگَر'],
  ['jhelum', 'vyeth', 'vitasta', 'وؠتھ', 'ویتھ', 'جہلم'],
  ['pampore', 'pampor', 'saffron', 'zafran', 'پامپور', 'کونگ', 'زعفران'],
  ['pulwama', 'پلوامہ', 'anantnag', 'اننتناگ', 'baramulla', 'بارہمولہ', 'sopore', 'سوپور'],
  ['gulmarg', 'گلمرگ', 'pahalgam', 'پہلگام', 'sonamarg', 'سونہ', 'مرگ'],
  ['dal', 'ڈل', 'wular', 'وولر', 'manasbal', 'مانسبل', 'nigeen', 'نگین'],
  ['chillai', 'kalan', 'چلہ', 'کلان', 'وند', 'winter'],
  ['kangri', 'kangir', 'کانگر', 'کانٛگِر'],
  ['wazwan', 'وازوان', 'rista', 'gushtaba', 'rogan', 'yakhni'],
  ['kahwa', 'کہوہ', 'قہوہ', 'noon', 'chai', 'نون'],
  ['pashmina', 'پشمینہ', 'kani', 'کانی', 'sozni', 'سوزنی', 'papier'],
  ['sonth', 'سۄنٛتھ', 'harud', 'ہَرُد', 'retkol', 'ریٚتہٕ', 'wand', 'وَنٛد'],
  ['budshah', 'zain', 'abidin', 'بُڈشاہ', 'زین', 'العابدین'],
  ['kalhana', 'rajatarangini', 'کلہن', 'راجترنگنی'],
  ['hamdani', 'hamdan', 'khanqah', 'ہمدانی', 'خانقاہ'],
  ['maqbool', 'kralawari', 'gulrez', 'مقبول', 'کرالہ', 'گلریز'],
  ['shamas', 'faqir', 'soch', 'kral', 'شمس', 'فقیر', 'سوچ'],
  ['proverb', 'saying', 'ژَلِہ', 'گَلِہ', 'بَہار'],
  ['water', 'آب', 'book', 'کتاب', 'mother', 'مٲج', 'father', 'مول', 'house', 'گَرٕ'],
];

function expandCrossLingual(tokens) {
  const expanded = new Set(tokens);
  for (const group of CROSS_LINGUAL_ALIASES) {
    const cleanGroup = group.map((g) => stripMarks(g.toLowerCase()));
    if (cleanGroup.some((g) => expanded.has(g))) {
      for (const g of cleanGroup) expanded.add(g);
    }
  }
  return [...expanded];
}

export function retrieveContext(query, maxDocs = 3, maxLex = 4) {
  try {
    const bundle = loadRagBundle();
    const { docs, inverted, docLens, lexByKs, lexByEn } = bundle;
    const baseTokens = [...new Set(tokenize(query))];
    if (baseTokens.length === 0) return { snippets: [], sources: [], contextBlock: '' };
    const qTokens = expandCrossLingual(baseTokens);

    // 1. Score docs (BM25-inspired + bonus for curated reference cards)
    const scores = new Map();
    const N = docs.length || 1;
    for (const tok of qTokens) {
      const postings = inverted.get(tok);
      if (!postings) continue;
      const df = postings.length / 2;
      const idf = Math.log(1 + (N - df + 0.5) / (df + 0.5));
      for (let j = 0; j < postings.length; j += 2) {
        const docId = postings[j];
        const tf = postings[j + 1];
        const normTf = (tf * 2.2) / (tf + 1.2 * (0.35 + 0.65 * (docLens[docId] / 38)));
        const weight = baseTokens.includes(tok) ? 1.0 : 0.6;
        scores.set(docId, (scores.get(docId) || 0) + weight * idf * normTf);
      }
    }

    const ranked = [...scores.entries()]
      .map(([id, s]) => {
        const d = docs[id];
        const isCard = d.t && !['wiki', 'poem'].includes(d.t);
        return { id, score: s * (isCard ? 1.35 : 1.0), doc: d };
      })
      .filter((x) => x.score >= 4.0)
      .sort((a, b) => b.score - a.score)
      .slice(0, maxDocs);

    // Direct precision triggers for Kashmiri copula/ergative grammar questions
    const rawQ = String(query || '');
    const directCards = [];
    if (/چھُ|چھےٚ|چھِ|copula|gender agreement|pronoun/i.test(rawQ)) {
      const c = docs.find((d) => d.t === 'grammar_copula');
      if (c) directCards.push(c);
    }
    if (/ergative|مےٚ|تٔمۍ|راتھ|past tense/i.test(rawQ)) {
      const c = docs.find((d) => d.t === 'grammar_ergative');
      if (c) directCards.push(c);
    }

    const snippets = [];
    const sources = [];
    const seenSrc = new Set();

    for (const d of [...directCards, ...ranked.map((r) => r.doc)].slice(0, maxDocs)) {
      if (!seenSrc.has(d.src)) {
        seenSrc.add(d.src);
        snippets.push(`[${d.src}] ${d.text}`);
        sources.push({ src: d.src, title: d.title, type: d.t || 'ref' });
      }
    }

    // 2. Exact dictionary gloss lookup (prevents fabricated word definitions!)
    const lexHits = [];
    const qLower = stripMarks(String(query || '').toLowerCase());
    const arWords = qLower.match(AR_WORD_RE) || [];
    for (const w of arWords) {
      if (lexHits.length >= maxLex) break;
      const hit = lexByKs.get(w);
      if (hit) lexHits.push(`${hit[0]} = ${hit[1]}${hit[2] ? ` (${hit[2]})` : ''}`);
    }
    const quoted = [...String(query || '').matchAll(/['"«]([a-zA-Z\s-]{2,28})['"»]/g)].map((m) => m[1].toLowerCase().trim());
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
      sources.push({ src: 'Kaeshir Dictionary (20K)', title: `${lexHits.length} verified entries`, type: 'dict' });
    }

    if (snippets.length === 0) return { snippets: [], sources: [], contextBlock: '' };

    const contextBlock =
      '\n\nVerified reference excerpts (use strictly for facts, dates, names, quotes, and word meanings; cite briefly when used; if something is NOT supported here and you are unsure, say clearly you cannot confirm instead of guessing):\n' +
      snippets.map((s, idx) => `${idx + 1}. ${s}`).join('\n');

    return { snippets, sources, contextBlock };
  } catch (err) {
    console.error('RAG retrieval error:', err);
    return { snippets: [], sources: [], contextBlock: '' };
  }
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

      // Separate leading/trailing punctuation
      const m = tok.match(/^([^\u0600-\u06FF\u0750-\u077F]*)([\u0600-\u06FF\u0750-\u077F]+)([^\u0600-\u06FF\u0750-\u077F]*)$/);
      if (!m) return tok;
      const [, pre, word, post] = m;
      const base = stripMarks(word);

      // Only restore if word currently has no combining marks (never overwrite gold marks!)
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
