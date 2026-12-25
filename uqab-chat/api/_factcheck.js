/**
 * Fact-check pass for Uqab 1.2 answers.
 * Verifies dates/years, numbers/percentages, and capitalized proper names in the draft
 * answer against the retrieved verified card(s) before replying.
 */

const STRIP_MARKS_RE = /[\u064B-\u065F\u0670]/gu;
const DIGIT_MAP = {
  '٠': '0', '١': '1', '٢': '2', '٣': '3', '٤': '4',
  '٥': '5', '٦': '6', '٧': '7', '٨': '8', '٩': '9',
  '۰': '0', '۱': '1', '۲': '2', '۳': '3', '۴': '4',
  '۵': '5', '۶': '6', '۷': '7', '۸': '8', '۹': '9',
};

const NAME_STOPWORDS = new Set([
  'The', 'This', 'That', 'These', 'Those', 'There', 'Here', 'When', 'Where', 'Which', 'While',
  'What', 'With', 'From', 'Into', 'Over', 'Under', 'After', 'Before', 'During', 'Between',
  'About', 'Also', 'However', 'Therefore', 'Because', 'Although', 'Kashmir', 'Kashmiri',
  'Koshur', 'English', 'Urdu', 'Arabic', 'India', 'Indian', 'Yes', 'No', 'It', 'He', 'She',
  'They', 'We', 'You', 'His', 'Her', 'Their', 'Our', 'Your', 'Its', 'In', 'On', 'At', 'By',
  'For', 'Of', 'To', 'As', 'An', 'Is', 'Are', 'Was', 'Were', 'Be', 'Been', 'Has', 'Have',
  'Had', 'Do', 'Does', 'Did', 'May', 'Can', 'Could', 'Will', 'Would', 'Should', 'Must',
  'Note', 'Source', 'Verified', 'Fact', 'Facts', 'Answer', 'Sorry', 'Unknown',
  'January', 'February', 'March', 'April', 'June', 'July', 'August', 'September',
  'October', 'November', 'December', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
  'Saturday', 'Sunday', 'Century', 'Modern', 'Ancient', 'Traditional', 'Famous', 'Major',
]);

export function normalizeDigits(s) {
  return String(s || '').replace(/[٠-٩۰-۹]/g, (d) => DIGIT_MAP[d] || d);
}

export function stripMarks(s) {
  return normalizeDigits(String(s || ''))
    .replace(STRIP_MARKS_RE, '')
    .replace(/\u0640/g, '')
    .replace(/ك|ڪ/g, 'ک')
    .replace(/ي|ى/g, 'ی');
}

export function extractClaims(text) {
  const norm = normalizeDigits(String(text || ''));
  const years = new Set();
  const numbers = new Set();
  const names = new Set();

  // 1. Years (3-4 digits in plausible historical/modern range, plus Hijri/BCE/CE)
  for (const m of norm.matchAll(/\b(1\d{3}|20\d{2}|[3-9]\d{2})\b/g)) {
    const n = Number(m[1]);
    if ((n >= 500 && n <= 2099) || n === 300) {
      years.add(m[1]);
    }
  }

  // 2. Numeric quantities (skip single-digit list counters like "1." or "2)")
  for (const m of norm.matchAll(/\b(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(%|km|ft|m|cm|kg|g|ml|days?|years?|terraces?|pillars?|volumes?|million|billion|thousand|crore|lakh)?\b/gi)) {
    const rawNum = m[1].replace(/,/g, '');
    if (years.has(rawNum)) continue;
    // Ignore tiny standalone integers 1-4 unless attached to a unit
    if (rawNum.length === 1 && Number(rawNum) <= 4 && !m[2]) continue;
    numbers.add(rawNum);
  }

  // 3. Capitalized multi-char proper names (excluding sentence-initial stopwords)
  for (const m of norm.matchAll(/\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){0,2})\b/g)) {
    const phrase = m[1].trim();
    const parts = phrase.split(/\s+/);
    if (parts.length === 1 && NAME_STOPWORDS.has(parts[0])) continue;
    const cleaned = parts.filter((p) => !NAME_STOPWORDS.has(p));
    if (cleaned.length > 0) names.add(cleaned.join(' '));
  }

  return {
    years: [...years],
    numbers: [...numbers],
    names: [...names],
  };
}

/**
 * Verify draft answer (ks, en, facts) against retrieved verified card snippets.
 * @param {{ ks?: string, en?: string, facts?: Array<{k:string,v:string}>, rawText?: string }} answer
 * @param {Array<{ src?: string, title?: string, text?: string }>} retrievedCards
 * @param {{ abstained?: boolean }} [opts]
 */
export function factCheckAnswer(answer, retrievedCards = [], opts = {}) {
  if (opts.abstained || !retrievedCards || retrievedCards.length === 0) {
    return {
      verified: false,
      action: opts.abstained ? 'abstain' : 'unverified_no_source',
      score: 0,
      supported_claims: [],
      unsupported_claims: [],
      warnings: opts.abstained
        ? ['No verified knowledge card matched this query.']
        : ['No retrieved card available to verify claims.'],
    };
  }

  const evidenceRaw = retrievedCards
    .map((c) => `${c.title || ''} ${c.src || ''} ${c.text || ''}`)
    .join(' ');
  const evidenceNorm = stripMarks(evidenceRaw).toLowerCase();
  const evidenceCompactNums = evidenceNorm.replace(/,/g, '');

  const answerText = [
    answer?.ks || '',
    answer?.en || '',
    ...(Array.isArray(answer?.facts) ? answer.facts.map((f) => `${f.k}: ${f.v}`) : []),
    answer?.rawText || '',
  ].join(' ');

  const claims = extractClaims(answerText);
  const supported = [];
  const unsupported = [];

  for (const y of claims.years) {
    if (evidenceCompactNums.includes(y)) supported.push({ kind: 'year', value: y });
    else unsupported.push({ kind: 'year', value: y });
  }

  for (const n of claims.numbers) {
    const escaped = n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const re = new RegExp(`(?<!\\d)${escaped}(?!\\d)`);
    if (re.test(evidenceCompactNums)) supported.push({ kind: 'number', value: n });
    else unsupported.push({ kind: 'number', value: n });
  }

  const evidenceTextOnly = retrievedCards.map((c) => `${c.title || ''} ${c.text || ''}`).join(' ');
  const evidenceHasLatin = /[a-z]{3,}/i.test(evidenceTextOnly);
  const crossScriptOnly = !evidenceHasLatin;

  for (const nm of claims.names) {
    const nmLow = stripMarks(nm).toLowerCase();
    const parts = nmLow.split(/\s+/).filter((p) => p.length >= 3);
    const allPresent = parts.length > 0 && parts.every((p) => evidenceNorm.includes(p));
    if (evidenceNorm.includes(nmLow) || allPresent) {
      supported.push({ kind: 'name', value: nm });
    } else if (crossScriptOnly) {
      // Cannot lexically match Latin transliterations against Perso-Arabic-only evidence
      unsupported.push({ kind: 'name_cross_script', value: nm });
    } else {
      unsupported.push({ kind: 'name', value: nm });
    }
  }

  const hardUnsupported = unsupported.filter((u) => u.kind !== 'name_cross_script');
  const totalHard = supported.length + hardUnsupported.length;
  const score = totalHard === 0 ? 1.0 : Number((supported.length / totalHard).toFixed(3));
  const unsupportedDatesOrNums = hardUnsupported.filter((u) => u.kind === 'year' || u.kind === 'number');

  const warnings = [];
  if (unsupportedDatesOrNums.length > 0) {
    warnings.push(
      `Unverified year/number(s) not found in retrieved card(s): ${unsupportedDatesOrNums.map((u) => u.value).join(', ')}`,
    );
  }
  const unsupportedNames = hardUnsupported.filter((u) => u.kind === 'name');
  if (unsupportedNames.length > 0) {
    warnings.push(
      `Proper name(s) not directly found in retrieved card(s): ${unsupportedNames.map((u) => u.value).join(', ')}`,
    );
  }

  let action = 'pass';
  let verified = true;
  if (unsupportedDatesOrNums.length > 0 || (totalHard >= 2 && score < 0.5)) {
    action = 'warn';
    verified = false;
  } else if (unsupportedNames.length > 0) {
    action = 'warn_soft';
    verified = score >= 0.7;
  }

  return {
    verified,
    action,
    score,
    supported_claims: supported,
    unsupported_claims: unsupported,
    warnings,
  };
}
