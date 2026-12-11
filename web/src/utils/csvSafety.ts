/**
 * Safe CSV utilities for Loan Book template & results export.
 *
 * Strictly rejects spreadsheet formula-injection prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`)
 * on any non-numeric cell before exporting.
 */

const FORMULA_PREFIX_RE = /^[\s]*[=+\-@\t\r]/;

export function assertNoFormulaInjection(value: string, field = 'cell'): string {
  const s = String(value);
  if (/^[=+\-@\t\r]/.test(s) || FORMULA_PREFIX_RE.test(s)) {
    throw new Error(
      `Export blocked: potential CSV formula injection detected in ${field}.`
    );
  }
  return s;
}

function escapeCsvCell(raw: string): string {
  if (/[",\r\n]/.test(raw)) {
    return `"${raw.replace(/"/g, '""')}"`;
  }
  return raw;
}

export function buildSafeCsv(
  headers: readonly string[],
  rows: readonly (readonly (string | number | boolean | null | undefined)[])[],
  stringColIndices?: ReadonlySet<number>
): string {
  const lines: string[] = [];
  lines.push(headers.map((h) => escapeCsvCell(assertNoFormulaInjection(h, 'header'))).join(','));
  for (const row of rows) {
    const cells = row.map((val, idx) => {
      if (val === null || val === undefined) return '';
      if (typeof val === 'number') {
        return Number.isFinite(val) ? String(val) : '';
      }
      if (typeof val === 'boolean') {
        return val ? 'true' : 'false';
      }
      const strVal = String(val);
      if (!stringColIndices || stringColIndices.has(idx) || typeof val === 'string') {
        assertNoFormulaInjection(strVal, headers[idx] ?? `col_${idx}`);
      }
      return escapeCsvCell(strVal);
    });
    lines.push(cells.join(','));
  }
  return `${lines.join('\n')}\n`;
}

export function downloadCsvFile(filename: string, csvText: string): void {
  const blob = new Blob([csvText], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export const BOOK_TEMPLATE_CSV = [
  'account_id,ticker,quantity,loan_vnd,cash_vnd',
  'DEMO-0001,HPG,20000,180000000,25000000',
  'DEMO-0001,VCB,5000,90000000,0',
  'DEMO-0002,FPT,8000,280000000,0',
  'DEMO-0003,SSI,25000,320000000,10000000',
  'DEMO-0004,SHS,30000,315000000,0',
  'DEMO-0005,CEO,15000,120000000,5000000',
  'DEMO-0005,NVL,20000,140000000,0',
].join('\n') + '\n';
