// How healthy are the expensive parts: drive battery, cylinders, compression and particulate filter. Folded into "Details van de scan" (overview.js).
// Each part: a verdict in sentences, what is missing for a better one, a chart with the same numbers as a table, and what was measured before.
// Backend: autocan/v9/health/. Only what applies to this car is shown.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { useStore } from '../../store.js';
import { appState, get, post, del, api, attempt, jobs, vehicle } from '../../api.js';
import { AsyncBtn, Btn, Card, Disclosure, Field, JobCard, Seg, Status, Toggle, useLatestJob } from '../../ui.js';
import { autoNum, num, dateTime } from '../../format.js';
import { t } from '../../i18n.js';
import { around, firstPart, fromZero, tracePath } from './health-pure.js';

const H = '/api/v9/health';
const LOOK = () => ({ goed: ['ok', t('Goed')], 'let op': ['warn', t('Let op')], slecht: ['crit', t('Slecht')], onbekend: ['off', t('Nog geen oordeel')] });
const signed = (v, d) => `${v > 0 ? '+' : ''}${num(v, d)}`;

function useHealth() {
  const [view, setView] = useState(null);
  const job = useLatestJob(['health-ev', 'health-dpf', 'health-cyl']);
  const v = useStore(vehicle);
  const load = () => get(H).then(setView).catch((e) => console.debug('gezondheid', e.message));
  useEffect(() => { load(); }, [job && job.id, job && job.state, v && v.scanned_at]);
  return [view, setView, job];
}

export function Verdict({ part }) {
  const [lvl, word] = LOOK()[part.verdict];
  return html`<div class="col" style="gap:8px">
    <${Status} level=${lvl}><b>${word}</b><//>
    ${part.parts.map((p) => html`<div class="small" key=${p.id}>${p.verdict && p.verdict !== 'goed' ? html`<${Status} level=${LOOK()[p.verdict][0]}><span>${p.text}</span><//>` : p.text}</div>`)}
    ${part.know && html`<div class="small muted">${part.know}</div>`}
    ${part.trend && html`<div class="small">${part.trend}</div>`}
    ${part.missing && part.missing.length > 0 && html`<div class="small muted"><div style="font-weight:600">${t('Nog nodig voor een beter oordeel')}</div><ul style="margin:4px 0 0;padding-left:18px">${part.missing.map((m) => html`<li key=${m}>${m}</li>`)}</ul></div>`}
  </div>`;
}

/** The numbers of a chart as a table: for who cannot see the chart, or wants the exact value. */
export function Numbers({ rows, head }) {
  return html`<${Disclosure} summary=${html`<span class="small">${t('Toon de getallen')}</span>`}><div style="overflow-x:auto;max-height:280px" tabindex="0" role="region" aria-label=${head.join(', ')}><table class="tbl small">
    <thead><tr>${head.map((x) => html`<th scope="col" key=${x}>${x}</th>`)}</tr></thead>
    <tbody>${rows.map((r) => html`<tr key=${r[0]}><th scope="row" class="num" style="font-weight:500">${r[0]}</th>${r.slice(1).map((c, i) => html`<td class="num" key=${i}>${c}</td>`)}</tr>`)}</tbody></table></div><//>`;
}

/** One thin bar per cell, above or below the middle cell. The lowest is marked with its number, not only with a colour. */
export function CellChart({ reading }) {
  const unit = reading.block ? 1 : 1000, dec = reading.block ? 2 : 0, name = reading.block ? 'V' : 'mV';
  const { rows, far, mid } = around(reading.cells, reading.block ? 0.1 : 0.02);
  if (rows.length < 4) return null;
  const low = rows.reduce((a, b) => (b.off < a.off ? b : a));
  const h = 104;
  return html`<figure style="margin:0;gap:4px" class="col">
    <figcaption class="small muted">${t('Elke streep is een cel: hoeveel {u} hoger of lager dan de middelste ({v} V).', { u: name, v: num(mid, 3) })}</figcaption>
    <svg viewBox=${`0 0 ${rows.length} ${h}`} preserveAspectRatio="none" style=${`width:100%;height:${h}px;display:block`} role="img" aria-label=${t('Verschil per cel. Laagste: nummer {n}, {v} {u} onder de middelste.', { n: low.no, v: num(-low.off * unit, dec), u: name })}>
      ${rows.map((r, i) => { const s = Math.max(1, Math.abs(r.size) * (h / 2 - 1)); return html`<rect key=${r.no} x=${i + 0.12} width="0.76" y=${r.size >= 0 ? h / 2 - s : h / 2} height=${s} fill=${r === low && Math.abs(r.size) > 0.5 ? 'var(--warn)' : 'var(--accent)'} />`; })}
      <rect x="0" width=${rows.length} y=${h / 2 - 0.5} height="1" fill="var(--text-3)" />
    </svg>
    <div class="row wrap small" style="gap:4px 16px"><span>${t('Laagste: nummer {n}, {v}', { n: low.no, v: `${signed(low.off * unit, dec)} ${name}` })}</span><span class="muted">${t('Hoogte van de grafiek: {v} {u} naar elke kant.', { v: num(far * unit, dec), u: name })}</span></div>
  </figure>`;
}

function useConnected() { return useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected')); }

/** Start buttons of one part, with the progress of its job. */
function Measure({ part, job, buttons }) {
  const connected = useConnected();
  const busy = !!(job && job.state === 'running');
  const start = async (body) => { const r = await attempt(() => post(`${H}/${part}`, body || {})); if (r && r.id) jobs.set((j) => ({ ...j, [r.id]: r })); };
  return html`<div class="col" style="gap:10px">
    <div class="row wrap" style="gap:8px">${buttons.map(([label, body, primary], i) => html`<${AsyncBtn} key=${label} sm kind=${primary ? 'primary' : ''} icon="play" disabled=${!connected || busy}
      why=${i === 0 && !connected ? t('Verbind eerst met de auto.') : null} onClick=${() => start(body)}>${label}<//>`)}</div>
    ${job && job.kind === `health-${part}` && job.state !== 'done' && html`<${JobCard} job=${job} title=${t('Meting')} />`}
  </div>`;
}

/** Earlier measurements. `cells` gives the columns after the moment; each row can be thrown away. */
const CELL = 'padding:8px 8px 8px 0';      // tight, so that the bin stays on a phone screen
function Before({ part, rows, head, cells, set }) {
  if (!rows.length) return null;
  const drop = async (r) => { const v = await attempt(() => del(`${H}/${part}/${r.t}`)); if (v) set(v); };
  return html`<${Disclosure} summary=${html`<span class="small">${t('Eerdere metingen ({n})', { n: rows.length })}</span>`}><div style="overflow-x:auto" tabindex="0" role="region" aria-label=${t('Eerdere metingen')}><table class="tbl small">
    <thead><tr><th scope="col" style=${CELL}>${t('Wanneer')}</th>${head.map((x) => html`<th scope="col" style=${CELL} key=${x}>${x}</th>`)}<th scope="col" style=${CELL} aria-label=${t('Verwijder')}></th></tr></thead>
    <tbody>${rows.map((r) => html`<tr key=${r.t}><td style=${CELL}>${dateTime(r.t)}${r.simulated ? html` <span class="muted">${t('simulator')}</span>` : ''}</td>${cells(r).map((c, i) => html`<td class="num" style=${CELL} key=${i}>${c == null ? '–' : c}</td>`)}
      <td style="padding:4px 0"><${Btn} sm kind="ghost" icon="trash" label=${t('Verwijder de meting van {d}', { d: dateTime(r.t) })} onClick=${() => drop(r)} /></td></tr>`)}</tbody></table></div><//>`;
}

function BatteryCard({ view, set, job }) {
  const ev = view.ev;
  const [phase, setPhase] = useState('rest');
  const shown = ev[phase] || ev.rest || ev.load;
  const facts = shown && [[t('Inhoud'), shown.soh, '%'], [t('Lading'), shown.soc, '%'], [t('Spanning'), shown.volt, 'V'], [t('Stroom'), shown.amp, 'A']].filter((x) => x[1] != null);
  return html`<${Card} title=${t('Aandrijfaccu')} icon="battery" sub=${t('De grote accu: inhoud, cellen en temperatuur')}><div class="col" style="gap:14px">
    ${shown && html`<${Verdict} part=${ev} />`}
    ${!shown && html`<p class="small" style="margin:0">${t('Een accu is zo goed als zijn zwakste cel. AutoCAN vergelijkt ze, eerst in rust en daarna terwijl de accu moet werken.')}</p>`}
    <${Measure} part="ev" job=${job} buttons=${[[t('Meet in rust'), { phase: 'rest' }, !ev.rest], [t('Meet onder belasting'), { phase: 'load' }, !!ev.rest && !ev.load]]} />
    <p class="small muted" style="margin:0">${t('In rust: auto stil, verwarming uit, lading tussen 20 en 90 %. Onder belasting: laat iemand anders rijden en stevig optrekken, of zet de verwarming op vol.')}</p>
    ${shown && html`<div class="col" style="gap:12px">
      ${ev.rest && ev.load && html`<${Seg} label=${t('Welke meting')} value=${phase} onChange=${setPhase} options=${[{ value: 'rest', label: t('In rust') }, { value: 'load', label: t('Onder belasting') }]} />`}
      <dl class="row wrap small" style="gap:6px 20px;margin:0">${facts.map(([k, v, u]) => html`<div key=${k} class="row" style="gap:6px"><dt class="muted">${k}</dt><dd class="num" style="margin:0">${autoNum(v)} ${u}</dd></div>`)}</dl>
      <${CellChart} reading=${shown} />
      ${Object.keys(shown.cells).length > 0 && html`<${Numbers} head=${[shown.block ? t('Blok') : t('Cel'), t('Spanning (V)')]} rows=${Object.entries(shown.cells).map(([n, v]) => [n, num(v, 3)])} />`}
      ${Object.keys(shown.cells).length > 0 && !shown.sure && html`<p class="small muted" style="margin:0">${t('Deze formules komen uit de algemene lijst van het merk en zijn voor jouw model niet bevestigd.')}</p>`}
    </div>`}
    <${Before} part="ev" rows=${ev.history} set=${set} head=${[t('Meting'), t('Verschil'), t('Inhoud')]} cells=${(r) => [r.phase === 'load' ? t('belasting') : t('rust'), r.spread == null ? null : `${num(r.spread * 1000, 0)} mV`, r.soh == null ? null : `${num(r.soh, 0)} %`]} />
    <p class="tiny faint" style="margin:0">${t('De grenzen zijn vuistregels uit de werkplaats, niet die van de fabrikant.')}</p>
  </div><//>`;
}

/** Horizontal bars, one per cylinder, with the number written next to it. */
function CylinderBars({ rows, weak, text }) {
  return html`<div class="col" style="gap:6px" role="list">${rows.map((r) => html`<div class="row small" role="listitem" key=${r.no} style="gap:10px"><span class="nowrap" style=${`width:82px;flex:none;${r.no === weak ? 'font-weight:600' : ''}`}>${t('Cilinder {n}', { n: r.no })}</span>
    <span class="bar grow" style="height:10px" aria-hidden="true"><i style=${`width:${Math.max(r.value ? 1 : 0, r.size * 100).toFixed(1)}%;background:${r.no === weak ? 'var(--warn)' : 'var(--accent)'}`}></i></span><span class="num" style="min-width:64px;text-align:right">${text(r)}</span></div>`)}</div>`;
}

function PickRecording({ label, onUse, extra }) {
  const [list, setList] = useState(null);
  const [name, setName] = useState('');
  const load = () => list || get('/api/recordings').then((r) => { setList(r.items || []); setName(((r.items || [])[0] || {}).name || ''); }).catch(() => setList([]));
  useEffect(() => { load(); }, []);
  if (list && !list.length) return html`<p class="small muted" style="margin:0">${t('Je hebt nog geen opname van het CAN-verkeer.')} <a href="#discover?tab=opnames">${t('Naar Opnames ›')}</a></p>`;
  return html`<div class="row wrap" style="gap:8px;align-items:flex-end"><${Field} label=${t('Opname')}><select class="inp" value=${name} onChange=${(e) => setName(e.currentTarget.value)}>${(list || []).map((r) => html`<option key=${r.name} value=${r.name}>${r.name}</option>`)}</select><//>${extra}
    <${AsyncBtn} sm icon="wave" disabled=${!name} onClick=${() => onUse(name)}>${label}<//></div>`;
}

function CylinderCard({ view, set, job }) {
  const c = view.cyl, last = c.last;
  const mis = last && Object.keys(last.misfires).length ? fromZero(Object.fromEntries(Object.entries(last.misfires).map(([n, x]) => [n, Math.max(x.avg || 0, x.now || 0)]))) : null;
  const idle = async (name) => { const r = await attempt(() => post(`${H}/cyl/idle`, { name }, { timeout: 120000 })); if (r) set(r); };
  return html`<${Card} title=${t('Cilinders')} icon="engine" sub=${t('Werken ze allemaal even hard?')}><div class="col" style="gap:14px">
    ${(last || c.idle) ? html`<${Verdict} part=${c} />` : html`<p class="small" style="margin:0">${t('De motorcomputer telt per cilinder hoe vaak de verbranding mislukt en hoeveel hij moet bijsturen. Zo vind je de zwakke cilinder voor er onderdelen vervangen worden.')}</p>`}
    <${Measure} part="cyl" job=${job} buttons=${[[t('Vergelijk de cilinders'), {}, !last]]} />
    ${mis && html`<div class="col" style="gap:8px"><h3 class="small" style="margin:0">${t('Gemiste verbrandingen (gemiddelde van tien ritten, of deze rit als dat meer is)')}</h3><${CylinderBars} rows=${mis} weak=${c.weak} text=${(r) => num(r.value, 0)} /></div>`}
    ${last && last.lists.filter((x) => x.kind === 'correction').map((x) => { const a = around(x.values); return html`<div class="col" style="gap:8px" key=${x.name}><h3 class="small" style="margin:0">${t('Bijsturing per cilinder')} <span class="faint" style="font-weight:400">${x.name}${x.unit ? ` (${x.unit})` : ''}</span></h3>
      <${CylinderBars} rows=${a.rows.map((r) => ({ ...r, size: Math.abs(r.size) }))} weak=${c.weak} text=${(r) => autoNum(r.value)} /></div>`; })}
    <${Disclosure} summary=${html`<span class="small">${t('Loopt hij stationair gelijkmatig?')}</span>`}><div class="col" style="gap:10px"><p class="small muted" style="margin:0">${t('Laat de motor warm en zonder gas dertig seconden draaien en neem ondertussen het CAN-verkeer op. Een zwakke cilinder geeft een golf in het toerental.')}</p>
      <${PickRecording} label=${t('Bekijk het toerental')} onUse=${idle} /></div><//>
    <${Before} part="cyl" rows=${c.history} set=${set} head=${[t('Meeste missers'), t('Cilinder')]} cells=${(r) => { const e = Object.entries(r.misfires).sort((a, b) => b[1] - a[1])[0]; return e ? [num(e[1], 0), e[1] ? e[0] : null] : [null, null]; }} />
  </div><//>`;
}

const ORDERS = { 3: '1-2-3', 4: '1-3-4-2', 5: '1-2-4-5-3', 6: '1-5-3-6-2-4', 8: '1-8-4-3-6-5-7-2' };
function CrankTrace({ res }) {
  const W = 340, h = 120, p = tracePath(firstPart(res.trace, 14), W, h);
  const no = Object.fromEntries(res.cylinders.map((c) => [c.slot, c.cylinder || c.slot]));       // the same numbers as the bars above
  return html`<svg viewBox=${`0 0 ${W} ${h}`} style="width:100%;height:auto" role="img" aria-label=${t('Het verloop tijdens het starten met {n} herkende slagen.', { n: res.trace.tops.length })}><path d=${p.d} fill="none" stroke="var(--accent)" stroke-width="1.5" />
    ${p.tops.map((k, i) => html`<text key=${i} x=${k.x} y=${Math.max(11, k.y - 5)} text-anchor="middle" fill="var(--text-2)" style="font:500 11px var(--sans)">${no[k.slot]}</text>`)}</svg>`;
}

function CompressionCard({ view, set }) {
  const res = view.crank.last;
  const [f, setF] = useState({ kind: 'stroom', cylinders: String((view.cyl.last && Object.keys(view.cyl.last.misfires).length) || (res && res.count) || 4), order: '' });
  const file = useRef(null);
  const put = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const send = async (e) => {
    const x = e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!x) return;
    const form = new FormData();
    for (const [k, v] of Object.entries(f)) form.append(k, v);
    form.append('file', x, x.name);
    const r = await attempt(() => api(`${H}/crank`, { method: 'POST', form, timeout: 120000 }));
    if (r) set(r);
  };
  const rec = async (name) => { const r = await attempt(() => post(`${H}/crank/recording`, { name, cylinders: Number(f.cylinders) }, { timeout: 120000 })); if (r) set(r); };
  const label = (r) => (r.cylinder ? t('Cilinder {n}', { n: r.cylinder }) : t('Slag {n}', { n: r.slot }));
  const count = html`<${Field} label=${t('Aantal cilinders')}><select class="inp" value=${f.cylinders} onChange=${put('cylinders')}>${Object.keys(ORDERS).map((n) => html`<option key=${n} value=${n}>${n}</option>`)}</select><//>`;
  return html`<${Card} title=${t('Compressie vergelijken')} icon="wave" sub=${t('Zonder bougies los te draaien, met een meting tijdens het starten')}><div class="col" style="gap:14px">
    ${res ? html`<div class="col" style="gap:12px"><${Verdict} part=${{ verdict: res.verdict, parts: [{ id: 't', text: res.text }], missing: res.missing, know: res.know }} />
      <div class="col" style="gap:6px">${res.cylinders.map((r) => html`<div class="row small" key=${r.slot} style="gap:10px"><span class="nowrap" style="width:82px;flex:none">${label(r)}</span><span class="bar grow" style="height:10px" aria-hidden="true"><i style=${`width:${r.percent}%;background:${r.percent < 88 ? 'var(--warn)' : 'var(--accent)'}`}></i></span><span class="num" style="min-width:64px;text-align:right">${num(r.percent, 0)} %</span></div>`)}</div>
      <${CrankTrace} res=${res} />
      <span class="tiny faint">${t('{r} toeren per minuut, {c} volledige rondes, {h} waarden per seconde.', { r: num(res.rpm, 0), c: res.cycles, h: num(res.rate, 0) })}</span></div>`
    : html`<p class="small" style="margin:0">${t('Elke keer dat een cilinder samenperst, kost dat de startmotor extra stroom. Een cilinder die lekt, kost minder. Zo zie je welke achterblijft.')}</p>`}
    <${Disclosure} summary=${html`<span class="small">${res ? t('Meet opnieuw') : t('Zo meet je het')}</span>`} defaultOpen=${false}><div class="col" style="gap:12px">
      <ol class="small" style="margin:0;padding-left:20px"><li>${t('Zorg dat de motor niet aanslaat: trek de zekering van de brandstofpomp, of houd bij veel benzineauto\'s het gaspedaal helemaal in.')}</li>
        <li>${t('Meet met een oscilloscoop of geluidskaart de stroom (stroomtang) of de spanning van de accu. Minstens 100 waarden per seconde.')}</li>
        <li>${t('Start vijf tot tien seconden, bewaar de meting als csv of wav en open ze hier.')}</li></ol>
      <div class="form-grid" style="grid-template-columns:repeat(auto-fit,minmax(min(100%,170px),1fr))"><${Field} label=${t('Wat is gemeten')}><select class="inp" value=${f.kind} onChange=${put('kind')}><option value="stroom">${t('Stroom van de startmotor')}</option><option value="spanning">${t('Spanning van de accu')}</option><option value="geluid">${t('Opname van een geluidskaart')}</option><option value="toerental">${t('Toerental')}</option></select><//>${count}
        <${Field} label=${t('Ontstekingsvolgorde')} help=${t('Alleen nodig als de derde kolom of het tweede kanaal cilinder 1 aanwijst.')}><input class="inp" inputmode="text" placeholder=${ORDERS[f.cylinders]} value=${f.order} onInput=${put('order')} /><//></div>
      <div><${Btn} sm kind="primary" icon="upload" onClick=${() => file.current.click()}>${t('Open de meting')}<//><input ref=${file} type="file" accept=".csv,.txt,.wav,audio/wav,text/csv" style="display:none" aria-label=${t('Bestand met de startmeting')} onChange=${send} /></div>
      <p class="small muted" style="margin:0">${t('Of gebruik een opname van het CAN-verkeer waarin gestart wordt. Dat werkt als de auto het toerental minstens 100 keer per seconde verstuurt.')}</p>
      <${PickRecording} label=${t('Gebruik deze opname')} onUse=${rec} /></div><//>
    <${Before} part="crank" rows=${view.crank.history} set=${set} head=${[t('Laagste'), t('Oordeel')]} cells=${(r) => [`${num(r.low, 0)} %`, LOOK()[r.verdict][1]]} />
  </div><//>`;
}

function FilterCard({ view, set, job }) {
  const d = view.dpf;
  const watch = async (on) => { const r = await attempt(() => post(`${H}/dpf/watch`, { on })); if (r) set(r); };
  return html`<${Card} title=${view.gas ? t('Roetfilter (benzine)') : t('Roetfilter en AdBlue')} icon="filter" sub=${t('Hoe vol, en brandt het zich op tijd schoon?')}><div class="col" style="gap:14px">
    ${d.last ? html`<${Verdict} part=${d} />` : html`<p class="small" style="margin:0">${t('Een roetfilter dat te vaak halverwege het schoonbranden wordt stilgezet, raakt verstopt. AutoCAN leest hoe vol het zit en kan tijdens het rijden waarschuwen.')}${view.gas ? ` ${t('Benzineauto\'s hebben er meestal pas een sinds 2018.')}` : ''}</p>`}
    <${Measure} part="dpf" job=${job} buttons=${[[t('Lees het filter'), {}, !d.last]]} />
    ${(d.can_watch || d.watching) && html`<${Toggle} checked=${d.watching} onChange=${watch} title=${t('Kijk mee tijdens het rijden')} sub=${t('Elke twintig seconden een paar vragen aan de auto. Je krijgt een melding als het filter zich schoonbrandt en je beter doorrijdt.')} />`}
    ${d.seen.burns.length > 0 && html`<${Disclosure} summary=${html`<span class="small">${t('Schoonmaakbeurten die AutoCAN zag ({n})', { n: d.seen.burns.length })}</span>`}><ul class="small" style="margin:0;padding-left:18px">${d.seen.burns.map((b) => html`<li key=${b.t}>${dateTime(b.t)}: ${b.done ? t('afgerond') : t('onderbroken')}</li>`)}</ul><//>`}
    <${Before} part="dpf" rows=${d.history} set=${set} head=${[t('Roet'), t('Sinds schoonbranden')]} cells=${(r) => [r.soot == null ? null : `${num(r.soot, r.percent ? 0 : 1)}${r.percent ? ' %' : ''}`, r.since == null ? null : `${num(r.since, 0)} km`]} />
    <p class="tiny faint" style="margin:0">${t('AutoCAN leest alleen. Het start geen schoonmaakbeurt en schakelt niets uit.')}</p>
  </div><//>`;
}

/** All parts that apply to this car. Nothing while the answer is not there, so the screen does not jump for cars without them. */
export function HealthCards() {
  const [view, set, job] = useHealth();
  if (!view) return null;
  const a = view.applies, p = { view, set, job };
  return html`<div class="grid g2" id="gezondheid">
    ${a.ev && html`<${BatteryCard} ...${p} />`}
    ${a.cyl && html`<${CylinderCard} ...${p} />`}
    ${a.dpf && html`<${FilterCard} ...${p} />`}
    ${a.cyl && html`<${CompressionCard} ...${p} />`}
  </div>`;
}
