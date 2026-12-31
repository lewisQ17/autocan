// CAN screen, tab "Zoek signaal": which CAN field moves like a value you already know.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { get } from '../../api.js';
import { Card, Btn, ErrorNote, Field } from '../../ui.js';
import { hexId, num } from '../../format.js';
import { usePoll, listOf } from '../export.js';
import { pearson } from '../discover.js';
import { t } from '../../i18n.js';

// "Zoek een signaal dat lijkt op X": sample one known value (speed, rpm, a learned signal...) and every numeric field the decoder found, for
// a while, and rank the fields by how closely they move with it (Pearson). A strong match is a hint, not proof.
export function FindSignal() {
  const [signals, setSignals] = useState([]);
  const [ref, setRef] = useState('');
  const [running, setRunning] = useState(false);
  const [n, setN] = useState(0);
  const buf = useRef({ ref: [], fields: new Map(), labels: new Map() });
  const [hits, setHits] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    get('/api/signals', { timeout: 5000 }).then((r) => {
      const vals = (r && r.values) || {};
      const list = Object.entries(vals).filter(([, x]) => x && typeof x.v === 'number').map(([key, x]) => ({ key, label: x.label || key, unit: x.u || '' }));
      setSignals(list);
      setRef((cur) => cur || (list.find((x) => x.key === 'speed') || list[0] || {}).key || '');
    }, (e) => setErr(e));
  }, []);
  const analyse = () => {
    const B = buf.current;
    const out = [];
    for (const [k, series] of B.fields) {
      const pairs = [];
      for (let i = 0; i < Math.min(series.length, B.ref.length); i++) if (series[i] != null && B.ref[i] != null) pairs.push([series[i], B.ref[i]]);
      const r = pearson(pairs);
      if (r != null && Math.abs(r) >= 0.6) out.push({ key: k, r, n: pairs.length, label: B.labels.get(k) });
    }
    out.sort((a, b) => Math.abs(b.r) - Math.abs(a.r));
    setHits(out.slice(0, 12));
  };
  usePoll(async () => {
    if (!running || !ref) return;
    const B = buf.current;
    try {
      const [sg, ms] = await Promise.all([get('/api/signals', { timeout: 3000 }), get('/api/decode/messages', { timeout: 5000 })]);
      const rv = sg && sg.values && sg.values[ref] && typeof sg.values[ref].v === 'number' ? sg.values[ref].v : null;
      B.ref.push(rv);
      const seen = new Set();
      for (const m of listOf(ms, 'messages')) {
        for (const f of m.fields || []) {
          if (f.kind !== 'waarde' || typeof f.value !== 'number' || !Number.isFinite(f.value)) continue;
          const k = `${m.bus}:${m.id}:${m.x ? 1 : 0}:${f.start}:${f.len}`;
          seen.add(k);
          if (!B.fields.has(k)) { B.fields.set(k, new Array(B.ref.length - 1).fill(null)); B.labels.set(k, t('{hexId}{v} · bit {start}, {len} bit', { hexId: hexId(m.id, m.x), v: m.name ? ` (${m.name})` : '', start: f.start, len: f.len })); }
          B.fields.get(k).push(f.value);
        }
      }
      for (const [k, series] of B.fields) if (!seen.has(k)) series.push(null);
      for (const [k, series] of B.fields) if (series.length > 300) series.splice(0, series.length - 300);
      if (B.ref.length > 300) B.ref.splice(0, B.ref.length - 300);
      setN(B.ref.length);
      if (B.ref.length >= 12) analyse();
      setErr(null);
    } catch (e) { setErr(e); }
  }, 1000, [running, ref]);
  const start = () => { buf.current = { ref: [], fields: new Map(), labels: new Map() }; setHits(null); setN(0); setRunning(true); };
  const refOpt = signals.find((x) => x.key === ref);
  return html`<${Card} title=${t('Zoek een signaal dat lijkt op een bekende waarde')} icon="search" sub=${t('Kies een waarde die je al kent (snelheid, toeren) en AutoCAN zoekt welke CAN-velden meelopen')}>
    <div class="col" style="gap:10px" id="find-signal">
      <p class="small muted" style="margin:0">${t('Zet \"Ontdekken\" aan, rijd of rev een stukje en laat dit 20 tot 60 seconden lopen. Een veld dat niet verandert, kan niets laten zien. Alleen kijken, niets wordt gezonden.')}</p>
      ${err && html`<${ErrorNote} error=${err} />`}
      <div class="form-grid">
        <${Field} label=${t('Gezocht: lijkt op')}><select class="inp" aria-label=${t('Bekende waarde')} value=${ref} onChange=${(e) => { setRef(e.currentTarget.value); setRunning(false); }}>
          ${signals.length === 0 && html`<option value="">${t('Geen waarden bekend')}</option>`}
          ${signals.map((x) => html`<option value=${x.key} key=${x.key}>${x.label}${x.unit ? ` (${x.unit})` : ''}</option>`)}</select><//>
      </div>
      <div class="row">${running ? html`<${Btn} icon="stop" onClick=${() => setRunning(false)}>${t('Stop')}<//>` : html`<${Btn} kind="primary" icon="search" disabled=${!ref} onClick=${start}>${t('Zoek')}<//>`}
        <span class="small muted num">${n ? t('{n} metingen', { n }) : ''}</span></div>
      ${hits && !hits.length && html`<p class="small muted" style="margin:0">${t('Nog niets dat duidelijk meeloopt')}${refOpt ? t(' met {label}', { label: refOpt.label }) : ''}. ${t('Laat de waarde meer veranderen en wacht nog even')}.</p>`}
      ${hits && hits.length > 0 && html`<div class="list">${hits.map((h) => html`<div class="li" key=${h.key} style="padding-left:0;padding-right:0">
        <span class="grow col" style="gap:1px"><span class="t small">${h.label}</span>
          <span class="s">${Math.abs(h.r) >= 0.9 ? t('Loopt bijna gelijk mee') : t('Loopt ongeveer mee')}${h.r < 0 ? t(' (omgekeerd)') : ''} · ${h.n} ${t('metingen')}</span></span>
        <span class="num nowrap">r = ${num(h.r, 2)}</span></div>`)}</div>`}
      <p class="tiny faint" style="margin:0">${t('Een hoge overeenkomst is een aanwijzing, geen bewijs. Controleer het met de grafiek bij Ontdekken.')}</p>
    </div>
  <//>`;
}
