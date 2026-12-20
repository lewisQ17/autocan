// Ontdekken: First what we can already read, then per category; a live "press something and see what changes" feed;
// tap a field to name it; expert byte/bit detail. Automatic decoding runs in the backend (autocan/decode); this screen only shows it.
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, monitorTick, get, post, del, toast, attempt } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Empty, Note, ErrorNote, Field, Seg, SearchInput, Disclosure, Dialog, useConfirm } from '../ui.js';
import { autoNum, num, hexId, clock, DASH } from '../format.js';
import { confidenceText, listOf, usePoll, useExpert, FileBtn } from './export.js';
import { MultiGraph, ExportButton } from '../widgets.js';
import { ProbeCard, PacksCard } from './vehicle.js';
import { LearnGuide, learnParam, labelOf } from './learnguide.js';
import { countText, countNum } from '../names.js';
import { messageKinds } from '../counts.js';
import { t } from '../i18n.js';

const CAT = () => ({
  bekend: { label: t('Herkend'), help: t('Deze berichten kennen we uit een beschrijving van dit automerk.'), lvl: 'ok', icon: 'checkCircle' },
  gevonden: { label: t('Zelf gevonden'), help: t('Automatisch afgeleid door mee te kijken. Waarschijnlijk juist, niet zeker.'), lvl: 'info', icon: 'search' },
  naam: { label: t('Naam bekend, inhoud niet'), help: t('Het databestand geeft dit bericht een naam, maar niet wat erin zit. Zonder uitleg zeggen we er niets over.'), lvl: 'off', icon: 'minusCircle' },
  onbekend: { label: t('Nog onbekend'), help: t('We zien dat dit bericht bestaat, maar weten nog niet wat het betekent.'), lvl: 'off', icon: 'minusCircle' },
});
// Why a recorded press can never be sent back blindly (autocan/session/guard.py BLOCKING_FLAGS and friends); shown after saving a candidate.
const FLAG_TEXT = () => ({
  teller: t('Bevat een teller. Opnieuw afspelen zou fout of onveilig zijn.'),
  checksum: t('Bevat een controlegetal. Opnieuw afspelen zou fout of onveilig zijn.'),
  checksum_verdacht: t('Lijkt een controlegetal te bevatten. Opnieuw afspelen is niet veilig.'),
  onvoldoende_data: t('Te weinig gegevens om veilig te versturen.'),
  kritiek: t('Hoort bij een rij-kritisch systeem of diagnose-adres: nooit versturen.'),
  doorlopende_waarde: t('Bevat een waarde die steeds verandert (zoals een kilometerstand of snelheid). Opnieuw afspelen zou een oude waarde sturen.'),
  alleen_bij_actie: t('Verschijnt alleen als je de knop gebruikt.'),
});
// Counters, checksums and constants carry no meaning for an owner; they stay in expert detail.
const PLAIN_KINDS = new Set(['waarde', 'vlag']);

// A message from a data file only counts as 'Herkend' when we can say in plain words what it holds.
const catOf = (m) => (m.category === 'bekend' && m.understood === false ? 'naam' : m.category);
// DBC-style names (ABS_1, LKA_COMMAND, NEW_MSG_AB): all capitals, digits and underscores. Not for an owner.
const RAW_NAME = /^[A-Z0-9_]+$/;
const msgKey = (m) => `${m.bus}:${m.id}:${m.x ? 1 : 0}`;
const fieldLabel = (f) => f.meaning_nl || f.name || f.matched_signal || null;
const fieldValue = (f) => (f.value == null ? 'onbekend' : `${typeof f.value === 'number' ? autoNum(f.value) : f.value}${f.unit ? ` ${f.unit}` : ''}`);

/** Bit positions covered by a field; Motorola/big-endian follows the DBC sawtooth numbering. */
export function fieldBits(start, len, order) {
  const out = [];
  if (!Number.isInteger(start) || !Number.isInteger(len) || len <= 0) return out;
  if (/motorola|big/i.test(String(order || ''))) {
    let pos = start;
    for (let i = 0; i < len; i++) { out.push(pos); pos = pos % 8 === 0 ? pos + 15 : pos - 1; }
  } else {
    for (let i = 0; i < len; i++) out.push(start + i);
  }
  return out;
}

function BitMap({ m }) {
  const owner = new Map();
  (m.fields || []).forEach((f, fi) => fieldBits(f.start, f.len, f.order).forEach((b) => owner.set(b, fi)));
  const maxBit = Math.max(0, ...owner.keys(), 63);
  const bytes = Math.max(1, Math.ceil((maxBit + 1) / 8));
  return html`<div class="bitgrid" role="img" aria-label=${t('Bitkaart van dit bericht')} style="max-width:100%;overflow-x:auto">
    ${Array.from({ length: bytes }, (_, b) => html`<b key=${`h${b}`}>B${b}</b>${[7, 6, 5, 4, 3, 2, 1, 0].map((bit) => {
      const n = b * 8 + bit;
      const fi = owner.get(n);
      return html`<i key=${n} class=${fi != null ? 'one' : ''} title=${t('bit {n}', { n })}>${fi != null ? fi + 1 : ''}</i>`;
    })}`)}
  </div>`;
}

function ExpertFields({ m, onName, onGraph }) {
  return html`<div class="col" style="gap:10px">
    <div class="small muted num">${hexId(m.id, m.x)} · ${t('bus')} ${m.bus}${m.hz != null ? ` · ${autoNum(m.hz)} Hz` : ''}${m.name ? ` · ${m.name}` : ''}</div>
    <${BitMap} m=${m} />
    <div style="overflow-x:auto"><table class="tbl small"><thead><tr><th>#</th><th>${t('Start')}</th><th>${t('Lengte')}</th><th>${t('Volgorde')}</th><th>${t('Soort')}</th><th>${t('Schaal')}</th><th>${t('Waarde')}</th><th>${t('Zekerheid')}</th><th>${t('Bron')}</th><th></th><th></th></tr></thead>
      <tbody>${(m.fields || []).map((f, i) => html`<tr key=${`${f.start}:${f.len}`}>
        <td class="num">${i + 1}</td><td class="num">${f.start}</td><td class="num">${f.len}</td><td>${f.order || DASH}${f.signed ? t(' · signed') : ''}</td>
        <td>${f.kind || DASH}</td><td class="num nowrap">${f.scale ?? DASH} + ${f.offset ?? DASH}</td>
        <td class="num nowrap">${fieldValue(f)}${fieldLabel(f) ? html`<div class="tiny faint">${fieldLabel(f)}</div>` : ''}</td>
        <td class="nowrap">${confidenceText(f.confidence)}</td><td class="tiny faint">${f.source || DASH}</td>
        <td><${Btn} sm kind="ghost" onClick=${() => onName(m, f)}>${t('Naam')}<//></td>
        <td><${Btn} sm kind="ghost" icon="activity" title=${t('Waarde over tijd en bereik')} onClick=${() => onGraph(m, f)}>${t('Grafiek')}<//></td>
      </tr>`)}</tbody></table></div>
  </div>`;
}

function PlainFields({ m, onName }) {
  const fields = (m.fields || []).filter((f) => PLAIN_KINDS.has(f.kind));
  if (!fields.length) return html`<p class="small muted" style="margin:0">${t('Hierin zien we nog geen waarde die we kunnen uitleggen.')}</p>`;
  return html`<div class="list">${fields.map((f) => {
    const label = fieldLabel(f);
    return html`<button type="button" class="li btnlike" key=${`${f.start}:${f.len}`} style="padding:9px 0" onClick=${() => onName(m, f)}>
      <span class="grow col" style="gap:1px;text-align:left"><span class=${label ? 't' : 't muted'} style="font-weight:500">${label || t('Nog geen naam')}</span>
        <span class="s">${label ? confidenceText(f.confidence) : t('Nog onbekend wat dit is')}${f.source ? ` · ${f.source}` : ''}</span></span>
      <span class="num nowrap">${fieldValue(f)}</span>
      <span class="chev"><${Icon} name="chevRight" size=${15} /></span>
    </button>`;
  })}</div>`;
}

// ---------------------------------------------------------------- Expert: value over time + min/max range of one field (the Graph/Range view)
/** Pearson correlation of [[a, b]] pairs; null when there are too few pairs or one side does not vary (no honest number then). */
export function pearson(pairs) {
  const n = pairs.length;
  if (n < 8) return null;
  let sa = 0, sb = 0;
  for (const [a, b] of pairs) { sa += a; sb += b; }
  const ma = sa / n, mb = sb / n;
  let cov = 0, va = 0, vb = 0;
  for (const [a, b] of pairs) { cov += (a - ma) * (b - mb); va += (a - ma) ** 2; vb += (b - mb) ** 2; }
  if (va < 1e-12 || vb < 1e-12) return null;
  return cov / Math.sqrt(va * vb);
}
/** What the bits of a field could hold at most: [lo, hi] in the field's unit, or null when scale/offset/length are unknown. */
export function possibleRange(f) {
  if (!f || !Number.isInteger(f.len) || f.len < 1 || f.len > 32) return null;
  const scale = typeof f.scale === 'number' ? f.scale : null, offset = typeof f.offset === 'number' ? f.offset : 0;
  if (scale == null) return null;
  const rawLo = f.signed ? -(2 ** (f.len - 1)) : 0, rawHi = f.signed ? 2 ** (f.len - 1) - 1 : 2 ** f.len - 1;
  const a = rawLo * scale + offset, b = rawHi * scale + offset;
  return [Math.min(a, b), Math.max(a, b)];
}
const corrText = (r) => (r == null ? t('Nog te weinig om te vergelijken.')
  : Math.abs(r) >= 0.9 ? t('Loopt bijna gelijk met de OBD-waarde (r = {num}). Een sterke aanwijzing, geen bewijs.', { num: num(r, 2) })
    : Math.abs(r) >= 0.7 ? t('Loopt ongeveer mee met de OBD-waarde (r = {num}).', { num: num(r, 2) })
      : t('Loopt niet duidelijk mee met de OBD-waarde (r = {num}).', { num: num(r, 2) }));

function FieldGraph({ target, onClose }) {
  const { m, f } = target;
  const [, setTick] = useState(0);
  const buf = useRef({ a: [], b: [], pairs: [], distinct: new Set(), t0: Date.now() / 1000 });
  const [ref, setRef] = useState(typeof f.matched_signal === 'string' ? f.matched_signal : '');
  const [opts, setOpts] = useState([]);
  const [span, setSpan] = useState(120);
  const [paused, setPaused] = useState(false);
  const [gone, setGone] = useState(false);
  const [err, setErr] = useState(null);
  usePoll(async () => {
    if (paused) return;
    const t = Date.now() / 1000;
    const B = buf.current;
    try {
      const r = await get('/api/decode/messages', { timeout: 5000 });
      const msg = listOf(r, 'messages').find((x) => x.bus === m.bus && x.id === m.id && !!x.x === !!m.x);
      const fld = msg && (msg.fields || []).find((x) => x.start === f.start && x.len === f.len);
      let cur = null;
      if (fld && typeof fld.value === 'number' && Number.isFinite(fld.value)) { cur = fld.value; B.a.push([t, cur]); B.distinct.add(cur); }
      setGone(!fld);
      let rv = null;
      try {
        const sg = await get('/api/signals', { timeout: 3000 });
        const vals = (sg && sg.values) || {};
        setOpts(Object.entries(vals).filter(([, x]) => x && typeof x.v === 'number').map(([k, x]) => ({ key: k, label: x.label || k, unit: x.u || '' })));
        if (ref && vals[ref] && typeof vals[ref].v === 'number') { rv = vals[ref].v; B.b.push([t, rv]); }
      } catch (e) { console.debug('referentie niet geladen', e.message); }
      if (cur != null && rv != null) B.pairs.push([cur, rv]);
      const cut = t - 600;
      for (const arr of [B.a, B.b]) while (arr.length && arr[0][0] < cut) arr.shift();
      if (B.pairs.length > 600) B.pairs.splice(0, B.pairs.length - 600);
      if (B.distinct.size > 5000) B.distinct = new Set([...B.distinct].slice(-500));
      setErr(null);
      setTick((n) => n + 1);
    } catch (e) { setErr(e); }
  }, 700, [paused, ref, m.bus, m.id, f.start, f.len]);
  const B = buf.current;
  const now = Date.now() / 1000;
  const win = B.a.filter((p) => p[0] >= now - span);
  const vals = win.map((p) => p[1]);
  const mn = vals.length ? Math.min(...vals) : null, mx = vals.length ? Math.max(...vals) : null;
  const unit = f.unit || '';
  const refOpt = opts.find((o) => o.key === ref);
  const poss = possibleRange(f);
  const label = fieldLabel(f) || t('Naamloos veld');
  const series = [{ key: 'veld', label, unit, pts: B.a, value: B.a.length ? B.a[B.a.length - 1][1] : null },
    ...(ref ? [{ key: 'ref', label: t('OBD: {v}', { v: refOpt ? refOpt.label : ref }), unit: refOpt ? refOpt.unit : '', pts: B.b, dashed: true, value: B.b.length ? B.b[B.b.length - 1][1] : null }] : [])];
  const exportRows = () => B.a.map(([t, v]) => { const rp = B.b.reduce((best, p) => (best == null || Math.abs(p[0] - t) < Math.abs(best[0] - t) ? p : best), null); return { seconden: Number((t - B.t0).toFixed(2)), waarde: v, eenheid: unit, referentie: rp && Math.abs(rp[0] - t) < 1.5 ? rp[1] : '' }; });
  return html`<${Card} title=${t('Grafiek: {label}', { label })} icon="activity" sub=${t('{hexId} · bit {start}, {len} bit{v}', { hexId: hexId(m.id, m.x), start: f.start, len: f.len, v: f.len === 1 ? '' : 's' })}
    actions=${html`<${Btn} sm kind="ghost" icon="x" onClick=${onClose}>${t('Sluiten')}<//>`}>
    <div class="col" style="gap:12px" id="field-graph">
      ${err && html`<${ErrorNote} error=${err} />`}
      ${gone && html`<${Note} level="info">${t('Dit bericht komt nu niet voorbij. De grafiek wacht tot het weer verschijnt.')}<//>`}
      <${MultiGraph} series=${series} span=${span} now=${now} height=${120} />
      <div class="row wrap" style="gap:8px 12px">
        <${Seg} label=${t('Venster')} value=${span} onChange=${setSpan} options=${[{ value: 30, label: '30 s' }, { value: 120, label: t('2 min') }, { value: 300, label: t('5 min') }]} />
        <${Btn} sm kind="ghost" icon=${paused ? 'play' : 'stop'} onClick=${() => setPaused(!paused)}>${paused ? t('Hervat') : t('Pauze')}<//>
        <${Btn} sm kind="ghost" icon="trash" onClick=${() => { buf.current = { a: [], b: [], pairs: [], distinct: new Set(), t0: Date.now() / 1000 }; setTick((n) => n + 1); }}>${t('Wis')}<//>
        <span class="grow"></span>
        <${ExportButton} rows=${exportRows} filename=${`autocan-veld-${hexId(m.id, m.x)}-${f.start}`} />
      </div>
      <div class="form-grid">
        <${Field} label=${t('Vergelijk met een OBD-waarde')} help=${t('De stippellijn is wat de auto zelf meldt. Loopt jouw veld mee, dan zie je welk getal je hebt gevonden.')}>
          <select class="inp" value=${ref} onChange=${(e) => { buf.current.b = []; buf.current.pairs = []; setRef(e.currentTarget.value); }} aria-label=${t('Referentie')}>
            <option value="">${t('Geen referentie')}</option>
            ${ref && !refOpt && html`<option value=${ref}>${ref}</option>`}
            ${opts.map((o) => html`<option value=${o.key}>${o.label}${o.unit ? ` (${o.unit})` : ''}</option>`)}</select><//>
      </div>
      ${ref && html`<p class="small muted" style="margin:0">${corrText(pearson(B.pairs))} ${t('Elke lijn is op zijn eigen schaal getekend, zodat je de vorm kunt vergelijken')}.</p>`}
      <dl class="kv small" style="margin:0">
        <dt>${t('Nu')}</dt><dd class="num">${B.a.length ? `${autoNum(B.a[B.a.length - 1][1])}${unit ? ` ${unit}` : ''}` : DASH}</dd>
        <dt>${t('Laagste in dit venster')}</dt><dd class="num">${mn == null ? DASH : `${autoNum(mn)}${unit ? ` ${unit}` : ''}`}</dd>
        <dt>${t('Hoogste in dit venster')}</dt><dd class="num">${mx == null ? DASH : `${autoNum(mx)}${unit ? ` ${unit}` : ''}`}</dd>
        <dt>${t('Verschillende waarden gezien')}</dt><dd class="num">${B.distinct.size || DASH}</dd>
        <dt>${t('Mogelijk bereik door de bits')}</dt><dd class="num">${poss ? t('{autoNum} tot {autoNum2}{v}', { autoNum: autoNum(poss[0]), autoNum2: autoNum(poss[1]), v: unit ? ` ${unit}` : '' }) : DASH}</dd>
      </dl>
      <p class="tiny faint" style="margin:0">${t('Alleen kijken, er wordt niets naar de auto gestuurd. Een veld dat nooit verandert of maar twee waarden heeft, is meestal een vlag; een veld dat blijft oplopen een teller.')}</p>
    </div>
  <//>`;
}

function MessageRow({ m, expert, onName, onGraph }) {
  const [open, setOpen] = useState(false);
  const c = CAT()[catOf(m)] || CAT().onbekend;
  const named = (m.fields || []).filter((f) => fieldLabel(f)).slice(0, 3).map(fieldLabel);
  // Eenvoudig: a plain name or "Naam onbekend", never NEW_MSG_AB / ABS_1. Expert keeps the raw names and ids.
  const plainName = m.name && !RAW_NAME.test(m.name) ? m.name : null;
  const plainFields = named.filter((n) => !RAW_NAME.test(n));
  const title = expert ? (m.name || (named.length ? named.join(', ') : hexId(m.id, m.x)))
    : (m.label_nl ? m.label_nl.charAt(0).toUpperCase() + m.label_nl.slice(1) : plainName || (plainFields.length ? plainFields.join(', ') : t('Naam onbekend · bericht {hexId}', { hexId: hexId(m.id, m.x) })));
  return html`<div>
    <button type="button" class="dtc-row" aria-expanded=${open} onClick=${() => setOpen(!open)} style="min-height:54px">
      <span class=${`c-${c.lvl === 'off' ? 'off' : c.lvl}`}><${Icon} name=${c.icon} title=${c.label} /></span>
      <span class="grow col" style="gap:1px;min-width:0"><span class="clamp2" style="font-weight:550">${title}</span>
        <span class="small muted ellipsis">${c.label}${expert && m.hz != null ? ` · ${autoNum(m.hz)} Hz` : ''}</span></span>
      <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${16} /></span>
    </button>
    ${open && html`<div style="padding:0 16px 14px">${expert ? html`<${ExpertFields} m=${m} onName=${onName} onGraph=${onGraph} />` : html`<${PlainFields} m=${m} onName=${onName} />`}</div>`}
  </div>`;
}

function NameDialog({ target, onClose, onSaved }) {
  const [name, setName] = useState('');
  const [unit, setUnit] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { setName((target && target.f.meaning_nl) || ''); setUnit((target && target.f.unit) || ''); }, [target]);
  if (!target) return null;
  const save = async () => {
    setBusy(true);
    const { m, f } = target;
    const r = await attempt(() => post('/api/decode/label', { bus: m.bus, id: m.id, start: f.start, len: f.len, order: f.order, name: name.trim(), ...(unit.trim() ? { unit: unit.trim() } : {}) }), t('Naam bewaard.'));
    setBusy(false);
    if (r !== undefined) { onClose(); onSaved(); }
  };
  return html`<${Dialog} open title=${t('Geef dit een naam')} level="info" icon="bulb" confirmText=${t('Bewaar')} busy=${busy} confirmDisabled=${!name.trim()} onConfirm=${save} onCancel=${onClose}>
    <p style="margin:0 0 10px">${t('Weet jij wat dit is? Dan kun je het voortaan bij Alle waarden, in scripts en op Mijn scherm gebruiken.')}</p>
    <div class="col" style="gap:10px">
      <${Field} label=${t('Naam')}><input class="inp" value=${name} maxlength="60" placeholder=${t('Bv. stuurhoek')} onInput=${(e) => setName(e.currentTarget.value)} /><//>
      <${Field} label=${t('Eenheid (mag leeg)')}><input class="inp" value=${unit} maxlength="12" placeholder=${t('Bv. graden')} onInput=${(e) => setUnit(e.currentTarget.value)} /><//>
    </div>
  <//>`;
}

function ActionDialog({ change, onClose, prefill = '' }) {
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(null);
  useEffect(() => { setName(prefill || ''); setSaved(null); }, [change]);
  if (!change) return null;
  const save = async () => {
    setBusy(true);
    const r = await attempt(() => post('/api/decode/action', { bus: change.bus, id: change.id, name: name.trim(), window_s: 30 }), t('Bewaard als kandidaat.'));
    setBusy(false);
    if (r === undefined) return;
    const flags = ((r.action && r.action.flags) || []).filter((f) => FLAG_TEXT()[f]);
    if (flags.length) setSaved(flags); else onClose();
  };
  if (saved) {
    return html`<${Dialog} open title=${t('Bewaard, maar niet zomaar bruikbaar')} level="warn" icon="shield" confirmText=${t('Begrepen')} onConfirm=${onClose} onCancel=${onClose}>
      <p style="margin:0 0 8px">${t('AutoCAN stuurt dit niet naar de auto om deze reden')}${saved.length > 1 ? 'en' : ''}:</p>
      <ul style="margin:0">${saved.map((f) => html`<li key=${f}>${FLAG_TEXT()[f]}</li>`)}</ul>
    <//>`;
  }
  return html`<${Dialog} open title=${t('Was jij dit?')} level="info" icon="bulb" confirmText=${t('Bewaar')} busy=${busy} confirmDisabled=${!name.trim()} onConfirm=${save} onCancel=${onClose}>
    <p style="margin:0 0 10px">${t('Heb je net iets ingedrukt, dan onthoudt AutoCAN welk bericht daarbij hoort. Sturen doet het pas nadat jij het zelf getest hebt, met de auto stil.')}</p>
    <${Field} label=${t('Wat deed je?')}><input class="inp" value=${name} maxlength="60" placeholder=${t('Bv. raam links open')} onInput=${(e) => setName(e.currentTarget.value)} /><//>
  <//>`;
}

function ChangedFeed({ running, expert, prefill = '' }) {
  const [items, setItems] = useState([]);
  const [err, setErr] = useState(null);
  const [claim, setClaim] = useState(null);
  const since = useRef(null);
  usePoll(async () => {
    if (!running) return;
    try {
      const r = await get(`/api/decode/changed${since.current != null ? t('?since={current}', { current: since.current }) : ''}`, { timeout: 8000 });
      const fresh = listOf(r, 'changes');
      // The server's clock (r.now) moves `since` on even when nothing changed; a browser clock would drift on a phone.
      const newest = Math.max(since.current ?? 0, ...fresh.map((c) => c.t || 0));
      since.current = typeof r.now === 'number' ? r.now : newest || null;
      if (fresh.length) setItems((l) => [...[...fresh].sort((a, b) => (b.t || 0) - (a.t || 0)), ...l].slice(0, 200));
      setErr(null);
    } catch (e) { setErr(e); }
  }, 1000, [running]);
  return html`<${Card} title=${t('Druk iets in en kijk wat er verandert')} icon="activity" sub=${t('Een knop, een raam, de rem: wat wijzigt, zie je hier meteen')} flush
    actions=${items.length > 0 && html`<${Btn} sm kind="ghost" icon="trash" onClick=${() => setItems([])}>${t('Wis')}<//>`}>
    ${err && html`<div style="padding:0 16px 14px"><${ErrorNote} error=${err} /></div>`}
    ${!items.length && !err && html`<${Empty} icon="activity" title=${running ? t('Wachten op een verandering') : t('Nog niets te zien')}>${running ? t('Druk op een knop in de auto.') : t('Zodra je meekijkt, zie je hier wat er verandert.')}<//>`}
    ${items.length > 0 && !expert && html`<p class="small faint" style="margin:6px 16px 0">${t('Het nummer en de naam komen uit het databestand van het merk en zijn niet vertaald. Het nummer helpt je de juiste regel te kiezen.')}</p>`}
    ${items.length > 0 && html`<div class="list" style="margin-top:6px;max-height:340px;overflow:auto">${items.map((c, i) => html`<div class="li" key=${`${c.t}:${c.id}:${c.field}:${i}`} style="padding-top:9px;padding-bottom:9px">
      <span class="grow col" style="gap:1px"><span class="t small">${c.desc || (expert ? `${hexId(c.id)} · ${c.field}` : t('Er veranderde iets'))}</span>
        <span class="s num">${clock(c.t)}${c.from != null || c.to != null ? t(' · van {v} naar {v2}', { v: c.from ?? DASH, v2: c.to ?? DASH }) : ''}</span></span>
      <${Btn} sm kind="ghost" onClick=${() => setClaim(c)}>${t('Dit was ik')}<//>
    </div>`)}</div>`}
    <${ActionDialog} change=${claim} prefill=${prefill} onClose=${() => setClaim(null)} />
  <//>`;
}

// ---------------------------------------------------------------- Geleerde acties: what "Dit was ik" saved. A saved press is useless to scripts until a human has tested it once.
function LearnedCard({ hideEmpty = false }) {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const [testing, setTesting] = useState(null);
  const [ask, dlg] = useConfirm();
  const load = async () => {
    try { const r = await get('/api/learned', { timeout: 8000 }); setItems(listOf(r, 'items')); setErr(null); } catch (e) { setErr(e); }
  };
  usePoll(load, 4000);
  const test = async (it) => {
    const ok = await ask({ title: t('"{name}" één keer testen?', { name: it.name }), icon: 'shield', level: 'warn', confirmText: t('Ja, stuur één keer'),
      body: html`<p style="margin:0 0 8px">${t('AutoCAN stuurt deze actie nu één keer naar de auto. Doe dit alleen met de auto stil, en kijk of er echt gebeurt wat je verwacht (bv. het raam gaat open).')}</p>
        <p class="small muted" style="margin:0">${t('Zenden moet aanstaan bij Instellingen. Rijdt de auto of is de snelheid niet gekend, dan weigert AutoCAN. Pas na een geslaagde test kan een script de actie gebruiken.')}</p>` });
    if (!ok) return;
    setTesting(it.id);
    await attempt(() => post(`/api/learned/${encodeURIComponent(it.id)}/test`, { confirm: true }), t('Getest. Scripts mogen deze actie nu gebruiken.'));
    setTesting(null);
    load();
  };
  const remove = async (it) => {
    const ok = await ask({ title: t('"{name}" verwijderen?', { name: it.name }), icon: 'trash', level: 'warn', danger: true, confirmText: t('Verwijder'),
      body: html`<p style="margin:0">${t('Scripts die deze')} ${it.kind === 'actie' ? 'actie' : 'waarde'} ${t('gebruiken, werken dan niet meer tot je hem opnieuw aanleert')}.</p>` });
    if (!ok) return;
    await attempt(() => del(`/api/learned/${encodeURIComponent(it.id)}`), t('Verwijderd.'));
    load();
  };
  const list = items || [];
  if (hideEmpty && !list.length && !err) return null;           // before anyone looked along there is nothing to show yet
  return html`<${Card} title=${t('Geleerde acties en waarden')} icon="bulb" flush sub=${list.length ? t('{length} bewaard', { length: list.length }) : t('Wat je bij "Dit was ik" of "Naam" bewaarde')}>
    ${err && html`<div style="padding:0 16px 14px"><${ErrorNote} error=${err} onRetry=${load} /></div>`}
    ${items && !list.length && !err && html`<${Empty} icon="bulb" title=${t('Nog niets bewaard')}>${t('Druk iets in en tik daarna op "Dit was ik", of geef een veld een naam. Het verschijnt hier.')}<//>`}
    ${list.length > 0 && html`<div class="list">${list.map((it) => {
      const isAction = it.kind === 'actie';
      const flags = (it.flags || []).filter((f) => FLAG_TEXT()[f] && f !== 'alleen_bij_actie');
      return html`<div class="li" key=${it.id} style="padding-top:10px;padding-bottom:10px">
        <span class="grow col" style="gap:2px;min-width:0"><span class="t clamp2" style="font-weight:550">${it.name}</span>
          <span class="s">${isAction ? (it.tested ? t('Actie · getest, scripts mogen hem gebruiken') : t('Actie · nog niet getest: scripts mogen hem nog niet sturen')) : t('Waarde{v} · zichtbaar bij Alle waarden en in scripts', { v: it.unit ? ` · ${it.unit}` : '' })}</span>
          ${flags.length > 0 && html`<span class="s c-warn">${flags.map((f) => FLAG_TEXT()[f]).join(' ')}</span>`}</span>
        ${isAction && html`<${Btn} sm icon="play" busy=${testing === it.id} onClick=${() => test(it)}>${it.tested ? t('Opnieuw testen') : t('Test eenmalig')}<//>`}
        <${Btn} sm kind="ghost" icon="trash" label=${t('Verwijder')} title=${t('Verwijder')} onClick=${() => remove(it)} />
      </div>`;
    })}</div>`}
    ${dlg}
  <//>`;
}

function Summary({ sum, status, onToggle, linked }) {
  const s = useStore(appState);
  const connected = s && s.conn && s.conn.state === 'connected';
  const running = !!(status && status.running);
  const note = (sum && sum.note) || null;
  const fullText = (sum && sum.text) || null;
  // The backend appends its note to the text; here it gets its own warning box, so show it once.
  const text = fullText && note ? fullText.replace(note, '').trim() : fullText;
  const hasFrames = !!(status && status.frames);
  return html`<section class="card">
    <div class="summary info">
      <div class="big-ic"><${Icon} name="search" /></div>
      <div class="grow col" style="gap:6px">
        <h2 style="margin:0">${hasFrames || (sum && sum.total) ? t('Wat we al begrijpen') : running ? t('We kijken mee…') : t('Kijk mee met je auto')}</h2>
        ${text ? html`<p style="margin:0">${text}</p>` : html`<p class="muted small" style="margin:0">${running ? t('Zodra er genoeg berichten zijn, staat hier wat we herkennen.')
          : connected ? t('AutoCAN luistert naar wat de modules in je auto tegen elkaar zeggen en vertelt wat het herkent. Er wordt niets naar de auto gestuurd.')
          : t('AutoCAN luistert naar wat de modules in je auto tegen elkaar zeggen. Verbind eerst een adapter.')}</p>`}
      </div>
    </div>
    ${note && running && html`<div style="margin-top:12px"><${Note} level="warn" title=${t('Let op')} icon="shield">${note}<//></div>`}
    <div class="row wrap" style="margin-top:14px">
      ${!running && !connected ? html`<a class="btn sm primary" href="#connect"><${Icon} name="plug" />${t('Naar Verbinden')}</a>`
        : html`<${AsyncBtn} sm kind=${running ? '' : 'primary'} icon=${running ? 'stop' : 'play'} onClick=${onToggle}>${running ? t('Stop met meekijken') : t('Start met meekijken')}<//>`}
      ${status && status.frames > 0 && html`<span class="small muted num">${countNum(status.frames)} ${t('berichten gezien')}${messageKinds(status.ids) != null ? ` · ${countText('soort', messageKinds(status.ids))}` : ''}</span>`}
    </div>
    ${running && hasFrames && !linked && html`<p id="link-wait" class="small muted" style="margin:10px 0 0">${t('Waarden koppelen aan snelheid, toerental, gaspedaal en koelvloeistof gebeurt vanzelf, maar pas als de auto rijdt en we ongeveer 40 seconden hebben meegekeken. Staat de auto stil, dan blijft dat onbekend.')}</p>`}
  </section>`;
}

export function DiscoverScreen() {
  const expert = useExpert();
  useStore(monitorTick);       // the kinds-of-messages count (counts.js) follows the monitor
  const st = useStore(appState);
  const [learn, setLearn] = useState(learnParam());       // a script sent us here: #discover?leer=<action name>
  useEffect(() => {
    const on = () => setLearn(learnParam());
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  const [status, setStatus] = useState(null);
  const [sum, setSum] = useState(null);
  const [msgs, setMsgs] = useState(null);
  const [err, setErr] = useState(null);
  const [catPick, setCat] = useState(null);
  const [q, setQ] = useState('');
  const [nameTarget, setNameTarget] = useState(null);
  const [graphTarget, setGraphTarget] = useState(null);
  const load = async () => {
    try {
      const [a, b, c] = await Promise.all([get('/api/decode/status', { timeout: 8000 }), get('/api/decode/summary', { timeout: 8000 }), get('/api/decode/messages', { timeout: 8000 })]);
      setStatus(a); setSum(b); setMsgs(listOf(c, 'messages')); setErr(null);
    } catch (e) { setErr(e); }
  };
  usePoll(load, 2500);
  const toggle = async () => {
    const r = await attempt(() => post(`/api/decode/${status && status.running ? 'stop' : 'start'}`, {}));
    if (r !== undefined) await load();
  };
  // A petrol or diesel car has no hybrid messages worth a beginner's attention; the car says what it is (state.car.powertrain).
  const power = st && st.car && st.car.powertrain;
  const hideHybrid = !expert && !!power && power !== 'hybrid' && power !== 'ev';
  const all = (msgs || []).filter((m) => !(hideHybrid && /hybrid/i.test(m.name || '')));
  const count = (k) => all.filter((m) => catOf(m) === k).length;
  // Eenvoudig starts with what is understood; "Alles" is one tap away. Expert starts with everything.
  // Searching looks through everything: a typed word must never hide behind the default tab.
  const term = q.trim().toLowerCase();
  const cat = catPick || (!expert && !term && count('bekend') > 0 ? 'bekend' : 'all');
  const shown = all.filter((m) => (cat === 'all' || catOf(m) === cat)
    && (!term || `${m.name || ''} ${(m.fields || []).map((f) => fieldLabel(f) || '').join(' ')} ${expert ? hexId(m.id, m.x) : ''}`.toLowerCase().includes(term)));
  const running = !!(status && status.running);
  // Before anyone looked along there is only one thing to do: start. The other cards come once there is something to show.
  const started = running || !!(status && status.frames) || all.length > 0 || !!learn;
  const what = html`<${Disclosure} summary=${html`<span class="small">${t('Wat is dit eigenlijk?')}</span>`}>
      <p class="small muted" style="margin:0">${t('Alle modules in je auto sturen elkaar voortdurend kleine berichtjes: snelheid, toeren, deur open. AutoCAN luistert mee en herkent er zoveel mogelijk. Wat het niet kent, blijft onbekend: je kunt het zelf een naam geven. Wat hier staat is automatisch afgeleid. Reken er niet blind op.')}</p>
      <p class="small muted" style="margin:8px 0 0">${t('Namen en formules komen deels uit open gegevens van derden (onder meer OBDb, CC-BY-SA-4.0). Bronnen en licenties staan bij')} <a href="#settings">${t('Instellingen')}</a>${t(', onder "Over AutoCAN en bronnen".')}</p>
    <//>`;
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Ontdekken')}</h1><p>${t('AutoCAN kijkt mee met wat er in je auto gezegd wordt en vertelt wat het daarvan begrijpt. Dit leest alleen.')}</p></div></div>
    ${what}
    ${err && html`<${ErrorNote} title=${t('Laden lukte niet')} error=${err} onRetry=${load} />`}
    <${Summary} sum=${sum} status=${status} onToggle=${toggle} linked=${all.some((m) => (m.fields || []).some((f) => f.matched_signal))} />
    ${learn && html`<${LearnGuide} slug=${learn} running=${running} connected=${!!(st && st.conn && st.conn.state === 'connected')} onToggle=${toggle} />`}
    ${started && html`<${ChangedFeed} running=${running} expert=${expert} prefill=${learn ? labelOf(learn) : ''} />`}
    <${LearnedCard} hideEmpty=${!started} />
    ${expert && graphTarget && html`<${FieldGraph} key=${`${msgKey(graphTarget.m)}:${graphTarget.f.start}:${graphTarget.f.len}`} target=${graphTarget} onClose=${() => setGraphTarget(null)} />`}
    ${expert && !graphTarget && all.length > 0 && html`<p class="small muted" style="margin:0 2px">${t('Tip: klap een bericht open en tik op')} <b>${t('Grafiek')}</b> ${t('bij een veld om de waarde over tijd en het bereik te zien, met de OBD-waarde als referentielijn.')}</p>`}
    <${ProbeCard} />
    ${expert && html`<${PacksCard} />`}
    ${started && html`<${Card} title=${t('Alles wat we zien')} icon="list" flush>
      <div class="col" style="gap:10px;padding:10px 16px 12px">
        <${Seg} label=${t('Soort')} value=${cat} onChange=${setCat} options=${[{ value: 'all', label: t('Alles'), n: all.length }, ...Object.entries(CAT()).map(([value, c]) => ({ value, label: c.label, n: count(value) }))]} />
        ${cat !== 'all' && html`<p class="small muted" style="margin:0">${CAT()[cat].help}</p>`}
        ${!expert && html`<p class="small faint" style="margin:0">${t('Namen komen uit het databestand van het merk en zijn niet vertaald.')}</p>`}
        <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek op naam')} />
      </div>
      ${!msgs && !err && html`<div style="padding:0 16px 16px"><div class="prog ind"><i></i></div></div>`}
      ${msgs && !shown.length && html`<${Empty} icon="search" title=${all.length ? t('Niets gevonden') : t('Nog geen berichten')}>${all.length ? t('Kies een andere soort of ander woord.') : t('Zodra er meegekeken wordt, verschijnt hier wat we zien.')}<//>`}
      ${shown.length > 0 && html`<div class="list">${shown.slice(0, 200).map((m) => html`<${MessageRow} key=${msgKey(m)} m=${m} expert=${expert} onName=${(mm, f) => setNameTarget({ m: mm, f })}
        onGraph=${(mm, f) => { setGraphTarget({ m: mm, f }); const el = document.getElementById('field-graph'); if (el) el.scrollIntoView({ block: 'center' }); }} />`)}</div>`}
    <//>`}
    ${expert && html`<${Card} title=${t('Meenemen')} icon="download">
      <div class="row wrap">
        <${FileBtn} path="/api/decode/export.dbc" name="autocan-geleerd.dbc">DBC<//>
        <${FileBtn} path="/api/decode/export.json" name="autocan-geleerd.json">${t('JSON (OBDb-stijl)')}<//>
      </div>
    <//>`}
    ${expert && html`<p class="small muted" style="margin:0 2px">${t('Ruwe berichten en opnames: de tabs')} <a href="#discover?tab=monitor">${t('CAN-monitor')}</a> ${t('en')} <a href="#discover?tab=opnames">${t('Opnames')}</a>.</p>`}
    <${NameDialog} target=${nameTarget} onClose=${() => setNameTarget(null)} onSaved=${load} />
  </div>`;
}
