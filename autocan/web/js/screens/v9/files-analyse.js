// Parts of an opened recording: a calculated graph, two graphs against each other, saving the values, and the checksum of a message.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { post, toast, errText } from '../../api.js';
import { AsyncBtn, Btn, Disclosure, Field, Note } from '../../ui.js';
import { autoNum, num } from '../../format.js';
import { t, tn, getLang } from '../../i18n.js';
import { rec } from '../analyse/open.js';
import { fetchFile } from './files-get.js';
import { crcLines, csvQuery } from './files-pure.js';

const nameOf = (s) => (s.key ? `${s.key}: ${s.title}` : s.title);

export function Formula({ specs, onAdd }) {
  const [f, setF] = useState({ formula: '', label: '', unit: '' });
  const inp = (k, label, ph, cls) => html`<${Field} label=${label} cls=${cls}><input class="inp mono" value=${f[k]} placeholder=${ph} onInput=${(e) => setF({ ...f, [k]: e.currentTarget.value })} /><//>`;
  const add = (e) => { e.preventDefault(); onAdd({ formula: f.formula.trim(), label: f.label.trim() || undefined, unit: f.unit.trim() || undefined }); setF({ formula: '', label: '', unit: '' }); };
  return html`<${Disclosure} summary=${t('Zelf een grafiek uitrekenen')}><form class="col" style="gap:8px" onSubmit=${add}>
    <p class="small muted" style="margin:0">${t('Gebruik de letters van de grafieken, bijvoorbeeld A * B / 9549. Ook haakjes, abs, min, max en sqrt werken.')}</p>
    <div class="row wrap" style="gap:8px;align-items:flex-end">${inp('formula', t('Formule'), 'A - B', 'grow')}${inp('label', t('Naam'), t('verschil'))}${inp('unit', t('Eenheid'), 'km/u')}
      <${Btn} type="submit" sm icon="wave" disabled=${!f.formula.trim() || !specs.some((s) => s.key)}>${t('Toon grafiek')}<//></div>
  </form><//>`;
}

function Dots({ data }) {
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || !data.points.length) return;
    const w = el.clientWidth || 600, h = 260, r = window.devicePixelRatio || 1;
    el.width = w * r; el.height = h * r;
    const g = el.getContext('2d');
    g.scale(r, r);
    const range = (k) => data.points.reduce(([lo, hi], p) => [Math.min(lo, p[k]), Math.max(hi, p[k])], [Infinity, -Infinity]);
    const [x0, x1] = range(0), [y0, y1] = range(1);
    g.fillStyle = getComputedStyle(el).getPropertyValue('--accent').trim() || '#6ea8fe';
    g.globalAlpha = 0.55;
    for (const [x, y] of data.points) {
      g.beginPath();
      g.arc(8 + ((x - x0) / (x1 - x0 || 1)) * (w - 16), h - 8 - ((y - y0) / (y1 - y0 || 1)) * (h - 16), 2.5, 0, 6.3);
      g.fill();
    }
  }, [data]);
  return html`<canvas ref=${ref} style="width:100%;height:260px;display:block" role="img" aria-label=${t('Puntenwolk van {y} tegen {x}', { x: data.x.label, y: data.y.label })}></canvas>`;
}

export const Against = (props) => html`<${Disclosure} summary=${t('Twee grafieken tegen elkaar')}><${Plot} ...${props} /><//>`;

function Plot({ name, specs, series, zoom }) {
  const [pick, setPick] = useState({ a: 0, b: 1 });
  const [st, setSt] = useState({ data: null, error: null });
  const a = Math.min(pick.a, specs.length - 1), b = Math.min(pick.b, specs.length - 1);
  useEffect(() => {
    let alive = true;
    post(rec(name, 'xy'), { specs, a, b, t0: zoom && zoom[0], t1: zoom && zoom[1] }, { timeout: 120000 })
      .then((data) => alive && setSt({ data, error: null }), (e) => alive && setSt({ data: null, error: errText(e) }));
    return () => { alive = false; };
  }, [name, specs, a, b, zoom]);
  const choose = (k, label, v) => html`<${Field} label=${label}><select class="inp" value=${v} onChange=${(e) => setPick({ a, b, [k]: Number(e.currentTarget.value) })}>
    ${series.map((s, i) => html`<option key=${i} value=${i}>${nameOf(s)}</option>`)}</select><//>`;
  const d = st.data;
  return html`<div class="col" style="gap:10px">
    <div class="row wrap" style="gap:8px">${choose('a', t('X-as'), a)}${choose('b', t('Y-as'), b)}</div>
    ${st.error && html`<${Note} level="warn">${st.error}<//>`}
    ${d && !d.points.length && html`<p class="small muted" style="margin:0">${t('Deze twee hebben in dit stuk nergens samen een waarde.')}</p>`}
    ${d && d.points.length > 0 && html`<${Dots} data=${d} />
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>${d.x.label} ${d.x.unit}</th><th>${t('Gemiddelde')} ${d.y.label} ${d.y.unit}</th><th>${t('Laagste')}</th><th>${t('Hoogste')}</th><th>${t('Metingen')}</th></tr></thead>
        <tbody>${d.rows.map((r) => html`<tr key=${r.from}><td class="num">${r.from === r.to ? autoNum(r.from) : t('{a} tot {b}', { a: autoNum(r.from), b: autoNum(r.to) })}</td><td class="num">${autoNum(r.mean)}</td><td class="num">${autoNum(r.min)}</td><td class="num">${autoNum(r.max)}</td><td class="num">${num(r.n)}</td></tr>`)}</tbody></table></div>`}
  </div>`;
}

export function SaveSignals({ name, specs, zoom }) {
  const [f, setF] = useState({ what: '', layout: 'wide', step: '0,1', sheet: getLang() === 'nl' });
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.type === 'checkbox' ? e.currentTarget.checked : e.currentTarget.value });
  const what = f.what || (specs.length ? 'graphs' : 'all');
  const q = csvQuery({ ...f, what }, specs, zoom);
  const save = () => fetchFile(`/api/v9/files/rec/${encodeURIComponent(name)}/signals.csv?${q}`, `${name.replace(/\.[a-z0-9]+$/i, '')}-signalen.csv`, 'X-Cut')
    .then((cut) => cut === '1' && toast('warn', t('Het bestand is afgekapt: er waren meer dan 5 miljoen regels.')));
  const toLog = async () => {
    try {
      const r = await post(`/api/v9/files/rec/${encodeURIComponent(name)}/log`, { specs: what === 'all' ? 'all' : specs, t0: zoom && zoom[0], t1: zoom && zoom[1], step: Number(f.step.replace(',', '.')) || 0.1 }, { timeout: 300000 });
      toast('ok', t('Het log staat nu bij Tunen, onder Logs.'));
      for (const w of r.warnings || []) toast('warn', w);
    } catch (e) { toast('error', errText(e)); }
  };
  return html`<${Disclosure} summary=${t('Waarden opslaan voor een rekenblad of als log')}><div class="col" style="gap:10px" data-save-signals>
    <div class="row wrap" style="gap:8px;align-items:flex-end">
      <${Field} label=${t('Welke signalen')}><select class="inp" value=${what} onChange=${set('what')}>
        <option value="graphs" disabled=${!specs.length}>${t('De grafieken hierboven')}</option><option value="all">${t('Alle signalen die een geladen DBC kent')}</option></select><//>
      <${Field} label=${t('Vorm')}><select class="inp" value=${f.layout} onChange=${set('layout')}>
        <option value="wide">${t('Naast elkaar, met een vaste stap')}</option><option value="long">${t('Eén regel per meting')}</option></select><//>
      ${f.layout === 'wide' && html`<${Field} label=${t('Stap in seconden')}><input class="inp mono" style="width:7em" inputmode="decimal" value=${f.step} onInput=${set('step')} /><//>`}
    </div>
    <label class="check"><input type="checkbox" checked=${f.sheet} onChange=${set('sheet')} />${t('Met komma als decimaalteken (voor Excel in het Nederlands)')}</label>
    ${zoom && html`<p class="small muted" style="margin:0">${t('Alleen het stuk waarop je ingezoomd bent: {a} tot {b} s.', { a: num(zoom[0], 2), b: num(zoom[1], 2) })}</p>`}
    <div class="row wrap" style="gap:8px"><${AsyncBtn} sm icon="download" onClick=${save}>${t('Opslaan als CSV')}<//><${AsyncBtn} sm onClick=${toLog}>${t('Naar Tunen, Logs')}<//></div>
  </div><//>`;
}

export function CrcFind({ name, row }) {
  const [res, setRes] = useState(null);
  const run = async () => { try { setRes(await post(rec(name, 'crc'), { id: row.id, x: row.x, bus: row.bus }, { timeout: 60000 })); } catch (e) { toast('error', errText(e)); } };
  return html`<div class="col" style="gap:6px" data-crc>
    <div class="row wrap" style="gap:8px"><${AsyncBtn} sm icon="search" onClick=${run}>${t('Controlesom zoeken')}<//>
      <span class="small muted">${t('Welke byte bewaakt of het bericht heel is aangekomen?')}</span></div>
    ${res && res.reason && html`<p class="small" style="margin:0" role="status">${res.reason}</p>`}
    ${res && res.found.map((h) => html`<div key=${`${h.byte}-${h.size}`} class="small" role="status">
      <b>${h.size === 2 ? t('Byte {a} en {b}: {naam}', { a: h.byte, b: h.byte + 1, naam: h.name }) : t('Byte {a}: {naam}', { a: h.byte, naam: h.name })}</b>
      ${crcLines(h).map((l) => html`<div class="muted" style="overflow-wrap:anywhere">${l}</div>`)}
    </div>`)}
    ${res && res.found.length > 0 && html`<span class="small muted">${tn('Klopt voor {n} bericht.', 'Klopt voor {n} berichten.', res.found[0].frames)}</span>`}
  </div>`;
}
