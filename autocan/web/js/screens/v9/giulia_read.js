// Extras on the car card of a Giulia or Stelvio: what the chassis number says, the oil level step by step, and the particulate filter of the diesel.
// Server: GET /api/v9/giulia/car, POST /api/v9/giulia/reading. Nothing is asked from the car before a button is pressed.
import { html, useState, useEffect } from '../../lib.js';
import { get, post } from '../../api.js';
import { AsyncBtn, ErrorNote, Kv, Note } from '../../ui.js';
import { t } from '../../i18n.js';

const BASE = '/api/v9/giulia';
const Link = ({ s }) => html`<span class="tiny faint">${t('Bron')}: <a href=${s.url} target="_blank" rel="noreferrer">${s.name}</a></span>`;
const round = (x) => (x == null ? null : Math.round(x * 100) / 100);

/** What the secure gateway stops and what the law says; loaded when it is opened. */
export function GatewayText() {
  const [g, setG] = useState(null);
  const load = (e) => { if (e.currentTarget.open && !g) get(`${BASE}/car`).then((r) => setG(r.gateway)).catch((x) => console.debug('giulia', x.message)); };
  return html`<details class="disc-native" onToggle=${load}><summary class="small">${t('Wat houdt de beveiligde poort tegen?')}</summary>
    ${g && html`<div class="col small" style="gap:8px;margin-top:8px">${g.lines_nl.map((l, i) => html`<p key=${i} style="margin:0">${l}</p>`)}<${Link} s=${g.source} /></div>`}</details>`;
}

/** One read-out: button, values, and the remark that belongs to them. */
function Reading({ what, engine, car, label }) {
  const [r, setR] = useState(null); const [err, setErr] = useState(null);
  const read = async () => { setErr(null); try { setR(await post(`${BASE}/reading`, { what, engine, car: car.id }, { timeout: 30000 })); } catch (e) { setErr(e); } };
  return html`<div class="col" style="gap:8px"><div><${AsyncBtn} sm icon="refresh" onClick=${read}>${label}<//></div>
    ${err && html`<${ErrorNote} error=${err} />`}
    ${r && !r.answered && html`<p class="small muted" style="margin:0">${t('Jouw auto antwoordde hier niet op.')}</p>`}
    ${r && r.answered && html`<${Kv} items=${r.items.filter((i) => i.value != null).map((i) => [i.name, `${round(i.value)} ${i.unit}`.trim()])} />`}
    ${r && r.note_nl && html`<${Note} level=${r.level}>${r.note_nl}<//>`}
    ${r && r.items.some((i) => i.uncertain && i.value != null) && html`<p class="tiny faint" style="margin:0">${t('Sommige van deze formules zijn niet zeker. Vergelijk ze met het dashboard.')}</p>`}</div>`;
}

export function GiuliaReadings({ car, engine }) {
  const [d, setD] = useState(null);
  useEffect(() => {
    let stop = false;
    get(`${BASE}/car?car=${encodeURIComponent(car.id)}&engine=${encodeURIComponent(engine || '')}`).then((r) => { if (!stop) setD(r); }).catch((e) => console.debug('giulia', e.message));
    return () => { stop = true; };
  }, [car.id, car.vin, engine]);
  if (!d) return null;
  const ENGINE = { '2.0': t('2.0 benzine'), 2.9: t('2.9 V6') };
  return html`
    ${d.vin && html`<p class="small" style="margin:0">${t('Volgens het chassisnummer')}: ${[ENGINE[d.vin.engine], d.vin.drive_nl, d.vin.plant_nl && t('gebouwd in {plaats}', { plaats: d.vin.plant_nl })].filter(Boolean).join(', ')}.</p>`}
    ${d.oil && html`<details class="disc-native"><summary class="small">${t('Oliepeil nakijken')}</summary><div class="col" style="gap:10px;margin-top:10px">
      <ol class="small" style="margin:0;padding-left:20px">${d.oil.steps_nl.map((s, i) => html`<li key=${i}>${s}</li>`)}</ol>
      <${Reading} what="olie" car=${car} engine=${d.engine} label=${t('Lees het peil')} />
      <p class="small" style="margin:0">${t('Eén streepje op het dashboard is ongeveer {ml} ml olie.', { ml: d.oil.notch_ml })}</p>
      <ul class="small muted" style="margin:0;padding-left:18px">${d.oil.notes_nl.map((s, i) => html`<li key=${i}>${s}</li>`)}</ul>
      ${d.oil.source && html`<${Link} s=${d.oil.source} />`}</div></details>`}
    ${d.oil && d.oil.dpf && html`<details class="disc-native"><summary class="small">${t('Roetfilter')}</summary><div class="col" style="gap:10px;margin-top:10px">
      <p class="small muted" style="margin:0">${t('Het filter brandt zichzelf schoon tijdens een langere rit. Hier zie je hoe vol het is en hoe vaak dat lukte.')}</p>
      <${Reading} what="roetfilter" car=${car} engine=${d.engine} label=${t('Lees het roetfilter')} /></div></details>`}`;
}
