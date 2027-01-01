// Tyre arithmetic, no screen and no server: size -> circumference, speedometer error of another size, age from the DOT code, load and speed index.
// Size notation and index tables are public facts of the ETRTO/ISO 4000 standard.
const INCH = 25.4;
const LOAD = [250, 257, 265, 272, 280, 290, 300, 307, 315, 325, 335, 345, 355, 365, 375, 387, 400, 412, 425, 437, 450, 462, 475, 487, 500, 515, 530, 545, 560, 580,
  600, 615, 630, 650, 670, 690, 710, 730, 750, 775, 800, 825, 850, 875, 900, 925, 950, 975, 1000, 1030, 1060, 1090, 1120, 1150, 1180, 1215, 1250, 1285, 1320, 1360,
  1400, 1450, 1500, 1550, 1600, 1650, 1700];      // index 60 to 126, kg per tyre
const SPEED = { J: 100, K: 110, L: 120, M: 130, N: 140, P: 150, Q: 160, R: 170, S: 180, T: 190, U: 200, H: 210, V: 240, W: 270, Y: 300 };

/** "225/45 R17 91W", "205/55ZR16" or "31x10.50 R15" -> {width, ratio, rim, diameter, circumference (mm), load, speed}; not readable -> null. */
export function parseTyre(text) {
  const s = String(text || '').toUpperCase().replace(/,/g, '.');
  const idx = /(?:\s|^)(\d{2,3})(?:\/\d{2,3})?\s?([J-NP-UHVWY])\b/.exec(s.replace(/^.*?R\s?\d{2}(?:\.5)?C?/, ' '));
  const metric = /(\d{3})\s?\/\s?(\d{2,3})\s?(?:Z?R|-|\s)\s?(\d{2}(?:\.5)?)/.exec(s);
  const flot = metric ? null : /(\d{2}(?:\.\d{1,2})?)\s?X\s?(\d{1,2}(?:\.\d{1,2})?)\s?Z?R\s?(\d{2}(?:\.5)?)/.exec(s);
  if (!metric && !flot) return null;
  const [width, ratio, rim] = metric ? [Number(metric[1]), Number(metric[2]), Number(metric[3])] : [Number(flot[2]) * INCH, null, Number(flot[3])];
  const diameter = metric ? rim * INCH + (2 * width * ratio) / 100 : Number(flot[1]) * INCH;
  if (rim < 8 || rim > 30 || width < 100 || width > 460 || (ratio != null && (ratio < 20 || ratio > 100)) || diameter <= rim * INCH) return null;
  return { width: Math.round(width), ratio, rim, diameter, circumference: Math.PI * diameter, load: idx ? Number(idx[1]) : null, speed: idx ? idx[2] : null };
}
export const loadKg = (i) => LOAD[i - 60] ?? null;
export const speedKmh = (l) => SPEED[l] ?? null;

/** What changes when `b` takes the place of `a`: difference in percent, real speed at a shown 100, kilometres really driven per 1000 on the clock. */
export function compareTyres(a, b) {
  const f = b.circumference / a.circumference;
  return { percent: (f - 1) * 100, at100: 100 * f, per1000: 1000 * f, lowerLoad: a.load != null && b.load != null && b.load < a.load,
    lowerSpeed: a.speed && b.speed ? SPEED[b.speed] < SPEED[a.speed] : false };
}

/** DOT week code: the last four digits are week and year; three digits mean before 2000. -> {week, year, age} or {old: true} or null. */
export function tyreAge(text, now = new Date()) {
  const s = String(text || '').toUpperCase().replace(/\s/g, '');
  const m = /(?:^|[^\d])(\d{3,4})$/.exec(s);
  if (!m) return null;
  const week = Number(m[1].slice(0, 2));
  if (week < 1 || week > 53) return null;
  if (m[1].length === 3) return { old: true };
  const year = 2000 + Number(m[1].slice(2));
  const made = Date.UTC(year, 0, 1 + (week - 1) * 7);
  const age = (now.getTime() - made) / (365.25 * 864e5);
  return age < -0.1 ? null : { week, year, age: Math.max(0, age) };
}
