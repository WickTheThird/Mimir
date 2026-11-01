export interface Line {
  sku: string;
  unitMinor: number;
  qty: number;
}

export class Cart {
  lines: Line[] = [];

  add(line: Line): void {
    const existing = this.lines.find((l) => l.sku === line.sku);
    if (existing) {
      existing.qty += line.qty;
      return;
    }
    this.lines.push({ ...line });
  }

  total(): number {
    return this.lines.reduce((sum, l) => sum + l.unitMinor * l.qty, 0);
  }
}
