/**
 * Browser port of `brief/llm_summary.py::verify_numeric_grounding`.
 *
 * Every standalone number in an answer must trace back to a signed value in the grounding FACTS
 * (exact canonical match, 1-/2-decimal rounding, or within ±0.01). Sign flips — explicit (+2.1% vs -2.1%)
 * or directional wording in English and Vietnamese (tăng/giảm with or without diacritics) — are rejected.
 */

const NUMBER_RE =
  /(?<![A-Za-z0-9])([+\-\u2212]?(?:\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?))(?=(?:[%BKMx](?![A-Za-z0-9])|[^A-Za-z0-9]|$))/g;

/** "+/-7%" is a two-sided band, the same as "±7%": its "-" is not a minus sign. Keeps the text length. */
const neutralPlusMinus = (text: string): string => text.replace(/\+(\/?)[-\u2212](?=\d)/g, '+$1 ');

const TOLERANCE = 1e-2;

const POS_CUES = [
  'tăng trưởng', 'tang truong', 'hồi phục', 'hoi phuc', 'phục hồi', 'phuc hoi',
  'bật tăng', 'bat tang', 'tăng', 'tang', 'lãi',
  'rose', 'risen', 'rises', 'rising', 'gained', 'gains', 'gaining', 'gain',
  'advanced', 'advances', 'advancing', 'climbed', 'climbs', 'jumped', 'jumps',
  'surged', 'surges', 'rebounded', 'rebounds', 'rallied', 'rallies',
  'increased', 'increases', 'increasing', 'higher', 'up',
];

const NEG_CUES = [
  'điều chỉnh giảm', 'dieu chinh giam', 'sụt giảm', 'sut giam',
  'lao dốc', 'lao doc', 'bốc hơi', 'boc hoi',
  'giảm', 'giam', 'sụt', 'sut', 'rơi', 'mất', 'âm',
  'fell', 'fallen', 'falls', 'falling', 'declined', 'declines', 'declining', 'decline',
  'dropped', 'drops', 'dropping', 'drop', 'lost', 'loses', 'losing',
  'slid', 'slides', 'plunged', 'plunges', 'tumbled', 'tumbles',
  'sank', 'sinks', 'slumped', 'slumps', 'decreased', 'decreases', 'decreasing',
  'lower', 'down',
];

const BRIDGE_WORDS = new Set([
  'by', 'of', 'about', 'around', 'roughly', 'nearly', 'over', 'almost', 'approx', 'approximately',
  'mạnh', 'manh', 'nhẹ', 'nhe', 'sâu', 'sau', 'thêm', 'them', 'khoảng', 'khoang',
  'gần', 'gan', 'hơn', 'hon', 'tới', 'toi', 'đến', 'den', 'tối', 'đa', 'da', 'mức', 'muc', 'điểm', 'diem',
]);

const WORD_TOKEN_RE = /\p{L}+/gu;

export interface GuardResult {
  passed: boolean;
  checked: string[];
  rejected: string[];
  /** Sentences the server left out because a number in them is not in the data. */
  dropped?: number;
}

function inferWordSign(text: string, start: number): number {
  const prefix = text.slice(Math.max(0, start - 60), start);
  const parts = prefix.split(/[.;,:()[\]\n\r0-9]/);
  const localSeg = parts[parts.length - 1] ?? '';
  const words = (localSeg.match(WORD_TOKEN_RE) ?? []).map((w) => w.toLowerCase());

  const trimmed = [...words];
  let stripped = 0;
  while (trimmed.length > 0 && stripped < 2 && BRIDGE_WORDS.has(trimmed[trimmed.length - 1])) {
    trimmed.pop();
    stripped += 1;
  }

  if (trimmed.length > 0) {
    const tail3 = trimmed.slice(-3).join(' ');
    const tail2 = trimmed.slice(-2).join(' ');
    const tail1 = trimmed[trimmed.length - 1];
    for (const cue of NEG_CUES) {
      if (tail3 === cue || tail2 === cue || tail1 === cue) return -1;
    }
    for (const cue of POS_CUES) {
      if (tail3 === cue || tail2 === cue || tail1 === cue) return 1;
    }
  }

  return 0;
}

export function extractNumericTokens(text: string): string[] {
  const out: string[] = [];
  for (const m of neutralPlusMinus(text).matchAll(NUMBER_RE)) {
    out.push(m[1].replace(/\u2212/g, '-').replace(/^\+/, ''));
  }
  return out;
}

function canonical(token: string): string {
  const val = Number(token.replace(/,/g, '').replace(/\u2212/g, '-').replace(/^\+/, ''));
  if (!Number.isFinite(val)) return token;
  if (Math.abs(val) < 1e-9) return '0';
  if (Math.abs(val - Math.round(val)) < 1e-9) return String(Math.round(val));
  return val.toFixed(6).replace(/0+$/, '').replace(/\.$/, '');
}

/** Verify `answer` against the signed numbers present in `facts` (any JSON-serialisable object). */
export function verifyNumericGrounding(answer: string, facts: unknown): GuardResult {
  const allowedTokens = extractNumericTokens(JSON.stringify(facts));
  const canon = new Set<string>();
  const floats: number[] = [];
  for (const tok of allowedTokens) {
    canon.add(canonical(tok));
    const rawF = Number(tok.replace(/,/g, ''));
    if (Number.isFinite(rawF)) {
      const f = Math.abs(rawF) < 1e-9 ? 0 : rawF;
      floats.push(f);
      canon.add(canonical(f.toFixed(2)));
      canon.add(canonical(f.toFixed(1)));
    }
  }

  const checked: string[] = [];
  const rejected: string[] = [];
  const text = neutralPlusMinus(answer);
  for (const m of text.matchAll(NUMBER_RE)) {
    const raw = m[1].replace(/\u2212/g, '-');
    checked.push(raw);
    const start = m.index ?? 0;
    const explicitSign = raw.startsWith('+') ? 1 : raw.startsWith('-') ? -1 : 0;
    const wordSign = inferWordSign(text, start);
    const mag = Math.abs(Number(raw.replace(/,/g, '')));
    if (!Number.isFinite(mag)) {
      rejected.push(raw);
      continue;
    }
    if (mag > TOLERANCE && explicitSign !== 0 && wordSign !== 0 && explicitSign !== wordSign) {
      rejected.push(raw);
      continue;
    }
    const effVal = mag <= 1e-9 ? 0 : explicitSign !== 0 ? explicitSign * mag : wordSign !== 0 ? wordSign * mag : mag;
    if (canon.has(canonical(effVal.toFixed(6)))) continue;
    if (!floats.some((a) => Math.abs(effVal - a) <= TOLERANCE)) {
      rejected.push(raw);
    }
  }
  return { passed: rejected.length === 0, checked, rejected };
}
