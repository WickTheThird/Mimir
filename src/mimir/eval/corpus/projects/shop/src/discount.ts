const CODES: Record<string, number> = { SAVE10: 10, HALF: 50 };

export function applyCode(totalMinor: number, code: string): number {
  const percent = CODES[code.toUpperCase()] ?? 0;
  return Math.round((totalMinor * (100 - percent)) / 100);
}
