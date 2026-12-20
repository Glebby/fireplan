/**
 * Decimal strings, never floats (ADR 0002). The API sends money and quantities as strings like
 * "-1234.5"; these helpers round and format them without converting to `number`.
 */

const DECIMAL = /^(-)?(\d+)(?:\.(\d+))?$/;

export const CURRENCY_SYMBOLS: Record<string, string> = { GBP: "£", USD: "$", EUR: "€" };

/** True for a plain decimal string ("12", "-0.5", "1234.56"). */
export function isDecimal(value: string): boolean {
  return DECIMAL.test(value.trim());
}

function addOne(digits: string): string {
  const out = digits.split("");
  for (let i = out.length - 1; i >= 0; i -= 1) {
    if (out[i] !== "9") {
      out[i] = String(Number(out[i]) + 1);
      return out.join("");
    }
    out[i] = "0";
  }
  return `1${out.join("")}`;
}

/** Rounds half away from zero to `places` decimals: ("2.345", 2) -> "2.35". */
export function roundDecimal(value: string, places: number): string {
  const match = DECIMAL.exec(value.trim());
  if (!match) return value;
  const negative = match[1] === "-";
  let int = match[2] ?? "0";
  let frac = match[3] ?? "";
  if (frac.length > places) {
    const roundUp = Number(frac[places]) >= 5;
    frac = frac.slice(0, places);
    if (roundUp) {
      const bumped = addOne(int + frac);
      int = bumped.slice(0, bumped.length - places) || "0";
      frac = places ? bumped.slice(bumped.length - places) : "";
    }
  }
  frac = frac.padEnd(places, "0");
  int = int.replace(/^0+(?=\d)/, "");
  const isZero = /^0*$/.test(int + frac);
  const sign = negative && !isZero ? "-" : "";
  return places ? `${sign}${int}.${frac}` : `${sign}${int}`;
}

function group(int: string): string {
  return int.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/** "1234567.891" -> "1,234,567.89" (fixed places). */
export function formatNumber(value: string, places = 2): string {
  const rounded = roundDecimal(value, places);
  const negative = rounded.startsWith("-");
  const [int = "0", frac] = rounded.replace("-", "").split(".");
  return `${negative ? "-" : ""}${group(int)}${frac ? `.${frac}` : ""}`;
}

/** Money for display: "£1,234.56", "-$12.00", "1,234.50 CHF", "812.5p" for GBX. */
export function formatMoney(value: string | null | undefined, currency: string, places = 2): string {
  if (value === null || value === undefined) return "—";
  if (!isDecimal(value)) return value;
  if (currency === "GBX") return `${formatQuantity(value)}p`;
  const formatted = formatNumber(value, places);
  const negative = formatted.startsWith("-");
  const body = negative ? formatted.slice(1) : formatted;
  const symbol = CURRENCY_SYMBOLS[currency];
  const text = symbol ? `${symbol}${body}` : `${body} ${currency}`;
  return negative ? `-${text}` : text;
}

/** Unit prices: 2 to 4 decimals, e.g. "£146.8006", "£12.50", "812.5p". */
export function formatPrice(value: string | null | undefined, currency: string): string {
  if (value === null || value === undefined || !isDecimal(value) || currency === "GBX") {
    return formatMoney(value, currency);
  }
  const frac = (roundDecimal(value, 4).split(".")[1] ?? "").replace(/0+$/, "");
  return formatMoney(value, currency, Math.max(2, frac.length));
}

/** Whole pounds for headline figures: "£1,234,568". */
export function formatMoneyShort(value: string | null | undefined, currency: string): string {
  return formatMoney(value, currency, 0);
}

/** Quantities keep their precision but drop trailing zeros: "10.500000" -> "10.5". */
export function formatQuantity(value: string | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const match = DECIMAL.exec(value.trim());
  if (!match) return value;
  const frac = (match[3] ?? "").replace(/0+$/, "");
  return `${match[1] ?? ""}${group(match[2] ?? "0")}${frac ? `.${frac}` : ""}`;
}

export function isNegative(value: string): boolean {
  return value.trim().startsWith("-") && !/^-0*(\.0*)?$/.test(value.trim());
}

/** Flips the sign of a decimal string. */
export function negate(value: string): string {
  const v = value.trim();
  if (/^-?0*(\.0*)?$/.test(v)) return "0";
  return v.startsWith("-") ? v.slice(1) : `-${v}`;
}

/** Normalises user input ("1,234.50", " 12 ") to a decimal string, or null if invalid. */
export function parseDecimalInput(input: string, maxPlaces = 6): string | null {
  const cleaned = input.trim().replace(/[,£$€\s]/g, "");
  if (!cleaned) return null;
  const match = DECIMAL.exec(cleaned);
  if (!match) return null;
  if ((match[3] ?? "").length > maxPlaces) return null;
  return cleaned;
}

// Exact arithmetic on API values (at most 6 decimal places) via scaled BigInt.
const SCALE = 6;
const TEN = BigInt(10);
const UNIT = TEN ** BigInt(SCALE);

function toScaled(value: string): bigint {
  const match = DECIMAL.exec(value.trim());
  if (!match) return BigInt(0);
  const frac = (match[3] ?? "").padEnd(SCALE, "0").slice(0, SCALE);
  return BigInt(`${match[1] ?? ""}${match[2] ?? "0"}${frac}`);
}

function fromScaled(n: bigint): string {
  const negative = n < BigInt(0);
  const digits = (negative ? -n : n).toString().padStart(SCALE + 1, "0");
  const int = digits.slice(0, -SCALE);
  const frac = digits.slice(-SCALE).replace(/0+$/, "");
  return `${negative ? "-" : ""}${int}${frac ? `.${frac}` : ""}`;
}

/** Exact sum of decimal strings (nulls ignored). */
export function sumDecimals(values: (string | null | undefined)[]): string {
  return fromScaled(values.reduce((acc, v) => acc + (v ? toScaled(v) : BigInt(0)), BigInt(0)));
}

export function subtractDecimal(a: string, b: string): string {
  return fromScaled(toScaled(a) - toScaled(b));
}

/** "0.6" -> "60" */
export function fractionToPercent(fraction: string): string {
  return fromScaled(toScaled(fraction) * BigInt(100));
}

/** "60" -> "0.6"; null if not a percentage with at most 4 decimals. */
export function percentToFraction(percent: string): string | null {
  const parsed = parseDecimalInput(percent, 4);
  if (parsed === null) return null;
  return fromScaled(toScaled(parsed) / BigInt(100));
}

/** True if the percentages add up to exactly 100. */
export function percentsTotal100(percents: string[]): boolean {
  return percents.reduce((acc, p) => acc + toScaled(p), BigInt(0)) === BigInt(100) * UNIT;
}

/** Compares two non-negative-or-negative decimal strings by sign and magnitude. */
export function compareDecimal(a: string, b: string): number {
  const pa = DECIMAL.exec(a.trim());
  const pb = DECIMAL.exec(b.trim());
  if (!pa || !pb) return 0;
  const sa = pa[1] ? -1 : 1;
  const sb = pb[1] ? -1 : 1;
  const ia = (pa[2] ?? "0").replace(/^0+(?=\d)/, "");
  const ib = (pb[2] ?? "0").replace(/^0+(?=\d)/, "");
  const places = Math.max((pa[3] ?? "").length, (pb[3] ?? "").length);
  const ma = ia + (pa[3] ?? "").padEnd(places, "0");
  const mb = ib + (pb[3] ?? "").padEnd(places, "0");
  const magnitude =
    ma.length !== mb.length ? ma.length - mb.length : ma < mb ? -1 : ma > mb ? 1 : 0;
  const zeroA = /^0*$/.test(ma);
  const zeroB = /^0*$/.test(mb);
  if (zeroA && zeroB) return 0;
  if ((zeroA ? 0 : sa) !== (zeroB ? 0 : sb)) return (zeroA ? 0 : sa) - (zeroB ? 0 : sb);
  return sa * Math.sign(magnitude);
}
