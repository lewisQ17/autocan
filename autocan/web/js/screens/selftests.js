// Zelftests motor: mode 06, the tests the engine computer runs on itself, in plain Dutch with pass / fail. Raw numbers only in Expert.
// Backend: GET /api/mode06[?cached=1] (extras/mode06.py). Read-only: standard OBD requests only.
import { html, useState } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, get } from '../api.js';
import { Card, AsyncBtn, Empty, Note, ErrorNote, Status, Disclosure, Seg } from '../ui.js';
import { num, dateTime, autoNum } from '../format.js';
import { useExpert, ExportButton } from '../widgets.js';
import { t } from '../i18n.js';

const LOOK = () => ({
  faalt: ['crit', t('Faalt'), 'octagon'],
  dicht_bij_grens: ['warn', t('Dicht bij de grens'), 'alert'],
  slaagt: ['ok', t('Slaagt'), 'checkCircle'],
  onbekend: ['off', t('Onbekend'), 'minusCircle'],
});
const look = (s) => LOOK()[s] || LOOK().onbekend;
let lastReading = null;
const ORDER = { faalt: 0, dicht_bij_grens: 1, onbekend: 2, slaagt: 3 };

function Limits({ t: ts }) {
  // The raw numbers against their limits; above them the converted value when the unit is known.
  const mn = ts.min, mx = ts.max, v = ts.value;
  const span = (mx - mn) || 1;
  const f = Math.max(0, Math.min(1, (v - mn) / span));
  const [lvl] = look(ts.status);
  const s = ts.scaled;   // converted only when the unit-and-scaling id is in the public table
  return html`<div class="col" style="gap:4px;min-width:140px">
    ${s && html`<span class="tiny num">${autoNum(s.value)} ${s.unit} · min ${autoNum(s.min)} · max ${autoNum(s.max)}</span>`}
    <div class="bar" style="height:6px" aria-hidden="true"><i style=${`width:${(f * 100).toFixed(0)}%;background:var(--${lvl === 'off' ? 'text-3' : lvl})`}></i></div>
    <span class="tiny faint num mono">min ${num(mn, 0)} · ${t('waarde')} ${num(v, 0)} · max ${num(mx, 0)}</span>
  </div>`;
}

function Monitor({ m, expert, open }) {
  const [lvl, txt, icon] = look(m.status);
  const worst = [...m.tests].sort((a, b) => ORDER[a.status] - ORDER[b.status]);
  return html`<div class="li" style="display:block;padding-left:0;padding-right:0">
    <${Disclosure} defaultOpen=${open} summary=${html`<span class="row" style="gap:10px;flex:1;min-width:0"><span class="t grow" style="text-align:left">${m.name_nl}</span><${Status} level=${lvl} icon=${icon}>${txt}<//></span>`}>
      <div class="col" style="gap:10px">
        ${m.explain_nl && html`<p class="small muted" style="margin:0">${m.explain_nl}</p>`}
        ${worst.map((tc, i) => {
          const [tl, tt, ti] = look(tc.status);
          return html`<div class="row" style="gap:10px;align-items:flex-start;flex-wrap:wrap" key=${i}>
            <span class=${`c-${tl}`} style="margin-top:2px"><${Icon} name=${ti} size=${18} /></span>
            <div class="grow col" style="gap:1px;min-width:180px"><span class="t">${tc.label_nl}</span><span class="s">${tc.text_nl}</span></div>
            ${expert && html`<${Limits} t=${tc} />`}
          </div>`;
        })}
        ${expert && html`<p class="tiny faint mono" style="margin:0">${t('Test-id 0x')}${m.mid.toString(16).toUpperCase().padStart(2, '0')} · ${m.tests.length} ${t('metingen')}</p>`}
      </div>
    <//>
  </div>`;
}

/** The content, without page frame: it sits in the Expert section "Zelftests motor" of Foutcodes. */
export function SelftestsPanel() {
  const expert = useExpert();
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  const [res, setRes] = useState(lastReading);   // the last reading of this visit; a (slow) read never starts by itself
  const [error, setError] = useState(null);
  const [filter, setFilter] = useState('alle');
  const read = async () => {
    setError(null);
    try { lastReading = await get('/api/mode06', { timeout: 90000 }); setRes(lastReading); } catch (e) { setError(e); }
  };
  const counts = (res && res.counts) || null;
  const level = !res ? 'off' : !res.available ? 'off' : counts && counts.faalt ? 'crit' : counts && counts.dicht_bij_grens ? 'warn' : counts && res.total ? 'ok' : 'off';
  const monitors = (res && res.ecus) ? res.ecus.flatMap((e) => e.monitors.map((m) => ({ ...m, ecu: e.name_nl }))) : [];
  const shown = monitors.filter((m) => filter === 'alle' || (filter === 'let_op' ? m.status === 'faalt' || m.status === 'dicht_bij_grens' : m.status === filter));
  const rows = () => monitors.flatMap((m) => m.tests.map((t) => ({ module: m.ecu, test: m.name_nl, onderdeel: t.label_nl, oordeel: look(t.status)[1], waarde: t.value, minimum: t.min, maximum: t.max, uitleg: t.text_nl })));
  const opts = [{ value: 'alle', label: t('Alles'), n: monitors.length }, { value: 'let_op', label: t('Aandacht'), n: monitors.filter((m) => m.status === 'faalt' || m.status === 'dicht_bij_grens').length },
    { value: 'slaagt', label: t('Slaagt'), n: monitors.filter((m) => m.status === 'slaagt').length }];
  return html`<div class="stack">
      <p class="small muted" style="margin:0">${t('De motorcomputer test zichzelf voortdurend. Hier zie je welke tests slagen, welke dicht bij hun grens zitten en welke falen.')}</p>
      <${Card} title=${t('Zelftests motor lezen')} icon="chip" sub=${res && res.read_at ? t('Laatst gelezen: {dateTime}', { dateTime: dateTime(res.read_at) }) : t('Nog niet gelezen')}
        actions=${monitors.length > 0 && html`<${ExportButton} rows=${rows} filename="autocan-zelftests" label=${t('Exporteren')} />`}>
        <div class="col" style="gap:10px">
          <p class="small muted" style="margin:0">${(res && res.what_nl) || t('Een test die slaagt maar dicht bij de grens zit, kan een eerste teken zijn van slijtage, nog voor er een foutcode verschijnt. Een falende test hoeft nog geen foutcode of motorlampje te geven.')}</p>
          <div class="row wrap"><${AsyncBtn} kind="primary" icon="refresh" disabled=${!connected} onClick=${read}>${res ? t('Opnieuw lezen') : t('Zelftests motor lezen')}<//>
            ${!connected && html`<span class="small muted">${t('Verbind eerst met de auto. Het lezen kan even duren en verandert niets aan de auto.')}</span>`}</div>
        </div>
      <//>
      ${error && html`<${ErrorNote} error=${error} onRetry=${read} />`}
      ${res && html`<${Note} level=${level} title=${!res.available ? t('Geen zelftests motor beschikbaar') : t('Wat zeggen de zelftests motor?')}>${res.verdict_nl || res.reason_nl}<//>`}
      ${res && res.available && counts && html`<div class="grid g3" role="group" aria-label=${t('Aantallen')}>
        ${[['slaagt', t('Slagen')], ['dicht_bij_grens', t('Dicht bij de grens')], ['faalt', t('Falen')]].map(([k, label]) => { const [l, , ic] = look(k); return html`<${Card} key=${k}><div class="row" style="gap:12px"><span class=${`c-${l}`}><${Icon} name=${ic} size=${26} /></span>
          <div class="col" style="gap:0"><span class="num" style="font:300 30px var(--display)">${counts[k] || 0}</span><span class="small muted">${label}</span></div></div><//>`; })}</div>`}
      ${res && res.available && monitors.length > 0 && html`<${Card} title=${t('Per onderdeel')} icon="list">
        <div class="col" style="gap:10px"><${Seg} label=${t('Filter')} value=${filter} onChange=${setFilter} options=${opts} />
          ${shown.length === 0 ? html`<p class="small muted" style="margin:0">${t('Niets in deze lijst.')}</p>` : html`<div class="list">${shown.map((m) => html`<${Monitor} key=${`${m.ecu}-${m.mid}`} m=${m} expert=${expert} open=${m.status === 'faalt'} />`)}</div>`}
        </div>
      <//>`}
      ${res && res.available && html`<${Card} title=${t('Goed om te weten')} icon="info"><div class="col" style="gap:8px">
        <p class="small muted" style="margin:0">${res.names_note_nl}</p>
        <p class="small muted" style="margin:0">${res.unit_note_nl}</p></div><//>`}
      ${!res && !error && html`<${Card}><${Empty} icon="chip" title=${t('Nog geen zelftests motor gelezen')}>${t('Verbind met de auto en druk op "Zelftests motor lezen". Niet elke auto geeft deze gegevens.')}<//><//>`}
    </div>`;
}

/** Stand-alone page (no route uses it any more; kept so the screen can still be mounted on its own). */
export function SelftestsScreen() {
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Zelftests motor')}</h1></div></div>
    <${SelftestsPanel} />
  </div>`;
}
