// What the receiver accepts: the contract in docs/CONTRIBUTIONS.md, nothing more. Everything here is hostile input.

const KIB = 1024;
const MAX_DEPTH = 20;
const bytes = (s) => new TextEncoder().encode(s).length;
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

/** Text of at most `max` characters (code points), without lone surrogates. */
const str = (max, re) => (v) =>
  typeof v === "string" && v.length <= 2 * max && [...v].length <= max && v.isWellFormed() && (!re || re.test(v));
/** An object with exactly these keys (a "__proto__" key from JSON.parse is an own key and is refused). */
const shape = (spec) => (v) =>
  isObj(v) && Object.keys(v).length === Object.keys(spec).length &&
  Object.entries(spec).every(([k, ok]) => Object.hasOwn(v, k) && ok(v[k]));
const list = (max, ok, min = 0) => (v) => Array.isArray(v) && v.length >= min && v.length <= max && v.every(ok);
const oneOf = (...values) => (v) => values.includes(v);

const hexByte = str(4, /^$|^0x[0-9A-Fa-f]{2}$/);
const hexWord = str(6, /^$|^0x[0-9A-Fa-f]{4}$/);
const nrc = str(2, /^$|^[0-9A-Fa-f]{2}$/);
// 0xF190 is the VIN, 0xF18C the unit's serial number: never
const identDid = (v) => str(6, /^0x[0-9A-Fa-f]{4}$/)(v) && !/^0xf1(90|8c)$/i.test(v);

const pack = shape({
  format: oneOf("autocan-recipes"),
  schema: oneOf(1),
  author: str(80),
  created: str(30),
  recipes: list(50, shape({ sha256: str(64), status: (v) => v === null || str(30)(v), recipe: isObj }), 1),
});

const DATA = new Map(Object.entries({
  result: shape({ what: str(80, /^[a-z0-9_.-]{1,80}$/), outcome: oneOf("ok", "refused", "failed", "undone"), nrc, module: str(60) }),
  recipe: shape({ pack: (v) => pack(v) && bytes(JSON.stringify(v)) <= 128 * KIB }),
  car: shape({
    modules: list(60, shape({ name: str(60), address: str(12), ident: list(30, shape({ did: identDid, value: str(80) })) })),
    settings_did: hexWord,
  }),
  part: shape({
    what: oneOf("setting", "script", "carpack", "dbc", "checksum", "method"),
    name: str(80),
    about: str(1000),
    text: (v) => str(128 * KIB)(v) && bytes(v) <= 128 * KIB,
    own_work: oneOf(true),
  }),
  lock: shape({ module: str(60), address: str(12), service: hexByte, id: hexWord, level: hexByte, nrc, want: str(1000) }),
  idea: shape({ text: str(2000) }),
  error: shape({ where: str(120), text: str(4000) }),
}));

const day = (v) => {
  if (!str(10, /^\d{4}-\d{2}-\d{2}$/)(v)) return false;
  const t = Date.parse(`${v}T00:00:00Z`);
  return !Number.isNaN(t) && new Date(t).toISOString().startsWith(v);
};
const FIELDS = {
  id: str(32, /^[0-9a-f]{32}$/),
  kind: (v) => DATA.has(v),
  day,
  app: shape({ version: str(40), os: str(40) }),
  car: shape({ make: str(80), model: str(80), year: str(80), engine: str(80) }),
  data: isObj,
};

/** Every string in the item, keys included; null when nested too deeply. No recursion: the depth is the sender's. */
function strings(root) {
  const out = [];
  const todo = [[root, 0]];
  while (todo.length) {
    const [v, depth] = todo.pop();
    if (typeof v === "string") out.push(v);
    else if (v !== null && typeof v === "object") {
      if (depth >= MAX_DEPTH) return null;
      for (const [k, child] of Object.entries(v)) {
        if (!Array.isArray(v)) out.push(k);
        todo.push([child, depth + 1]);
      }
    }
  }
  return out;
}

// a real VIN has both letters and digits
const mixed = (s) => /[A-Za-z]/.test(s) && /\d/.test(s);
const PLAIN_VIN = /(?<![A-Za-z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Za-z0-9])/gi;
const HEX_RUN = /[0-9A-Fa-f][0-9A-Fa-f :-]{33,}/g;

function hasVin(s) {
  if ((s.match(PLAIN_VIN) ?? []).some(mixed)) return true;
  for (const run of s.match(HEX_RUN) ?? []) {
    const hex = run.replace(/[ :-]/g, "");
    for (const start of [0, 1]) { // the run may begin in the middle of a byte
      let text = "";
      for (let i = start; i + 1 < hex.length; i += 2) text += String.fromCharCode(parseInt(hex.slice(i, i + 2), 16));
      if ((text.match(/[A-HJ-NPR-Z0-9]{17,}/gi) ?? []).some(mixed)) return true;
    }
  }
  return false;
}

// Only the obvious: AutoCAN's key files define security_key(seed, level). A person still reads every part.
const KEY_FILE = /def\s+security_key\b|\bsecurity_key\s*(=(?!=)|\(\s*seed\b)|\bimport\b[^\n]*\bsecurity_key\b|\bas\s+security_key\b|-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----/;

/** "" when the item may be stored, otherwise a short reason that never repeats the sender's content. */
export function problem(item) {
  if (!isObj(item)) return "not an object";
  const texts = strings(item);
  if (texts === null) return "nested too deeply";
  const extra = Object.keys(item).length !== Object.keys(FIELDS).length;
  const bad = Object.keys(FIELDS).find((k) => !Object.hasOwn(item, k) || !FIELDS[k](item[k]));
  if (bad) return `invalid field: ${bad}`;
  if (extra) return "unknown field";
  if (!DATA.get(item.kind)(item.data)) return "invalid data for this kind";
  if (texts.some(hasVin)) return "contains a chassis number (VIN)";
  if (item.kind === "part" && [item.data.name, item.data.text].some((t) => KEY_FILE.test(t))) return "looks like a key file";
  return "";
}
