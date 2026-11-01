const SYMBOLS: Record<string, string> = { EUR: "€" };

export function formatMinor(minor: number, currency = "EUR"): string {
  const symbol = SYMBOLS[currency] ?? "€";
  const sign = minor < 0 ? "-" : "";
  const value = Math.abs(minor);
  const cents = String(value % 100).padStart(2, "0");
  return `${sign}${symbol}${Math.floor(value / 100)}.${cents}`;
}

export function legacyFormat(minor: number): string {
  return `${minor / 100}`;
}
