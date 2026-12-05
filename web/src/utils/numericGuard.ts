/**
 * Browser port of `brief/llm_summary.py::verify_numeric_grounding`.
 *
 * Every standalone number in an answer must trace back to a value in the grounding FACTS (exact canonical
 * match, a 1-/2-decimal rounding of an allowed value, or within ±0.01). Ticker IDs such as L14 / DP3 and
 * window labels such as 20D are not numeric tokens (same regex as the Python guard).
 */

const NUMBER_RE =
  /(?<![A-Za-z0-9])([+-]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)(?=(?:[%BKMx](?![A-Za-z0-9])|[^A-Za-z0-9]|$))/g;

const TOLERANCE = 1e-2;

export interface GuardResult {
  passed: boolean;
  checked: string[];
  rejected: string[];
}

export function extractNumericTokens(text: string): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(NUMBER_RE)) out.push(m[1].replace(/^[+-]+/, ''));
  return out;
}

function canonical(token: string): string {
  const val = Number(token.replace(/,/g, '').replace(/^[+-]+/, ''));
  if (!Number.isFinite(val)) return token;
  if (Math.abs(val - Math.round(val)) < 1e-9) return String(Math.round(val));
  return val.toFixed(6).replace(/0+$/, '').replace(/\.$/, '');
}

/** Verify `answer` against the numbers present in `facts` (any JSON-serialisable object). */
export function verifyNumericGrounding(answer: string, facts: unknown): GuardResult {
  const allowedTokens = extractNumericTokens(JSON.stringify(facts));
  const canon = new Set<string>();
  const floats: number[] = [];
  for (const tok of allowedTokens) {
    canon.add(canonical(tok));
    const f = Math.abs(Number(tok.replace(/,/g, '')));
    if (Number.isFinite(f)) {
      floats.push(f);
      canon.add(canonical(f.toFixed(2)));
      canon.add(canonical(f.toFixed(1)));
    }
  }
  const checked = extractNumericTokens(answer);
  const rejected = checked.filter((tok) => {
    if (canon.has(canonical(tok))) return false;
    const v = Math.abs(Number(tok.replace(/,/g, '')));
    return !floats.some((a) => Math.abs(v - a) <= TOLERANCE);
  });
  return { passed: rejected.length === 0, checked, rejected };
}
