// Aankoopcontrole: what does an OBD scan tell a buyer about a second-hand car, and what can it not tell? Verdict in plain Dutch,
// printable. Backend: GET /api/purchase-check[?claimed_km=] (extras/purchase.py). It never says "veilig": only "geen opvallende aanwijzingen".
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore, loadPref, savePref } from '../store.js';
import { vehicle, get, toast, errText, UI_HEADER } from '../api.js';
import { Card, Btn, AsyncBtn, Empty, Note, ErrorNote, Status, Field, JobCard, useLatestJob } from '../ui.js';
import { num, dateTime, DASH } from '../format.js';
import { useExpert, saveBlob } from '../widgets.js';
import { ScanButtons } from '../scanbuttons.js';
import { t } from '../i18n.js';
import { RecallLookup } from './v9/knowledge_car.js';

const WORD = () => ({ goed: t('Geen bezwaar'), let_op: t('Let op'), slecht: t('Valt op'), onbekend: t('Onbekend') });
const ICON = { goed: 'checkCircle', let_op: 'alert', slecht: 'octagon', onbekend: 'minusCircle' };
const VERDICT_ICON = { ok: 'checkCircle', warn: 'alert', crit: 'octagon', off: 'minusCircle' };
const PRINT_CSS = `
@media print {
  .rail, .tabbar, .strip, .offline, .estop-banner, .estop-fab, .toasts, .no-print, .demo-note { display: none !important; }
  html, body { background: #fff !important; background-image: none !important; color: #111 !important; }
  .shell, .main { display: block !important; padding: 0 !important; margin: 0 !important; }
  .page { padding: 0 !important; max-width: none !important; }
  .bc-print { --text: #111; --text-2: #333; --text-3: #555; --line: #bbb; --ok: #0a6b2d; --warn: #8a5a00; --crit: #b00020; --track: #ddd; --accent: #0a6b2d; --glass: #fff; --glass-2: #fff; }
  .bc-print .card, .bc-print .bc-verdict { background: #fff !important; box-shadow: none !important; border: 1px solid #bbb !important; break-inside: avoid; }
  .bc-print .card { border-radius: 0 !important; }
  .bc-only-print { display: block !important; }
}
.bc-only-print { display: none; }
`;

/**
 * Plain words for a car owner: the source names of the backend carry technical tails ("(standaardwaarde A6)") and long numbers
 * ("(86420 km)"). Eenvoudig drops the tail; both modes write kilometres the Belgian way (86.420 km).
 */
export function plainText(t, expert) {
  let x = String(t == null ? '' : t);
  if (!expert) x = x.replace(/\s*\(standaardwaarde [A-Z0-9]+\)/gi, '');
  return x.replace(/(\d{4,})(?:[.,](\d+))?\s*km\b/g, (m, a, b) => `${num(Number(b ? `${a}.${b}` : a), 0)} km`);
}

/** "Dit valt op: a; b?; c." -> a label and its separate points, without the stray "?;" the joined sentence had. */
export function splitSummary(line) {
  const m = /^([^:]{3,40}):\s+(.+)$/.exec(String(line || ''));
  const list = m && (m[1] === 'Dit valt op' || m[1] === 'Om na te vragen');       // built from titles of findings, also when there is one
  if (!m || (!list && !m[2].includes(';'))) return null;
  const items = m[2].replace(/\.\s*$/, '').split(/;\s*/).map((x) => x.trim().replace(/[?.\s]+$/, '')).filter(Boolean);
  return items.length > 1 || (list && items.length) ? { label: m[1], items } : null;
}

/** One point of the split sentence in the viewer's language: the sentence was built from the titles of the findings, without their "?". */
export function pointText(x) {
  const c = x.charAt(0).toUpperCase() + x.slice(1);
  const asked = t(`${c}?`);
  return asked !== `${c}?` ? asked.replace(/\?$/, '') : t(c);
}

function Verdict({ r, expert }) {
  const lvl = r.level || 'off';
  return html`<section class=${`card bc-verdict lv-${lvl}`} role="status">
    <div class="row top" style="gap:14px">
      <span class=${`bc-ic c-${lvl === 'off' ? 'off' : lvl}`}><${Icon} name=${VERDICT_ICON[lvl] || 'info'} size=${24} /></span>
      <div class="col" style="gap:8px;min-width:0">
        <h2 style="margin:0;font-size:19px;line-height:1.3;font-weight:600">${plainText(r.headline_nl, expert)}</h2>
        ${(r.summary_nl || []).map((s, i) => {
          const sp = splitSummary(plainText(s, expert));
          return sp ? html`<div key=${i}><p class="muted" style="margin:0">${t(sp.label)}:</p>
              <ul class="bc-points">${sp.items.map((x, j) => html`<li key=${j}>${pointText(x)}</li>`)}</ul></div>`
            : html`<p class="muted" style="margin:0" key=${i}>${plainText(s, expert)}</p>`;
        })}
      </div>
    </div>
  </section>`;
}

function Finding({ f, expert }) {
  const lvl = f.level || 'off';
  return html`<div class="li" style="align-items:flex-start;padding-left:0;padding-right:0">
    <span class=${`c-${lvl}`} style="margin-top:2px"><${Icon} name=${ICON[f.state] || 'info'} /></span>
    <div class="grow col" style="gap:4px;min-width:0">
      <div class="row wrap" style="gap:4px 12px"><span class="t grow">${plainText(f.title_nl, expert)}</span><${Status} level=${lvl} icon=${ICON[f.state]}>${WORD()[f.state] || f.state}<//></div>
      <span class="small muted">${plainText(f.detail_nl, expert)}</span>
      ${expert && f.facts && Object.keys(f.facts).length > 0 && html`<span class="tiny faint mono" style="overflow-wrap:anywhere">${JSON.stringify(f.facts)}</span>`}
    </div>
  </div>`;
}

function Odometer({ o, expert }) {
  // One source (and nothing earlier) is already said by the finding "Kilometerstand": a list of one line adds nothing.
  if (!o || (o.sources || []).length + (o.earlier_km != null ? 1 : 0) < 2) return null;
  return html`<${Card} title=${t('Kilometerstanden')} icon="gauge" sub=${o.agree === true ? t('De bronnen komen overeen') : o.agree === false ? t('De bronnen komen niet overeen') : null}>
    <div class="list">${o.sources.map((s) => html`<div class="li" key=${s.id} style="padding-left:0;padding-right:0;min-height:44px"><span class="grow small muted">${plainText(s.label_nl, expert)}</span><b class="num nowrap">${num(s.km, 0)} km</b></div>`)}
      ${o.earlier_km != null && html`<div class="li" style="padding-left:0;padding-right:0;min-height:44px"><span class="grow small muted">${t('Eerdere scan in AutoCAN')}</span><b class="num nowrap">${num(o.earlier_km, 0)} km</b></div>`}</div>
  <//>`;
}

export function BuyingScreen() {
  const expert = useExpert();
  const veh = useStore(vehicle);
  const [res, setRes] = useState(null);
  const [error, setError] = useState(null);
  const [claimed, setClaimed] = useState(() => String(loadPref('buyClaimedKm', '') || ''));
  const [formErr, setFormErr] = useState(null);
  const job = useLatestJob(['scan']);
  const seq = useRef(0);
  const load = async (km = claimed) => {
    const my = ++seq.current;
    const km2 = String(km).trim().replace(/\s/g, '').replace(',', '.');
    let q = '';
    if (km2 !== '') {
      const n = Number(km2);
      if (!Number.isFinite(n) || n < 0) { setFormErr(t('Vul de kilometerstand in als getal, bijvoorbeeld 87500.')); return; }
      q = t('?claimed_km={encodeURIComponent}', { encodeURIComponent: encodeURIComponent(n) });
    }
    setFormErr(null);
    savePref('buyClaimedKm', km2);
    try { const r = await get(`/api/purchase-check${q}`, { timeout: 20000 }); if (my === seq.current) { setRes(r); setError(null); } } catch (e) { if (my === seq.current) setError(e); }
  };
  useEffect(() => { load(); }, [veh && veh.scanned_at, job && job.state]);
  const saveFile = async () => {
    try {
      const km2 = String(claimed).trim().replace(',', '.');
      const meta = document.querySelector('meta[name="autocan-ui-token"]');
      const r = await fetch(`/api/purchase-check/report${km2 && Number.isFinite(Number(km2)) ? t('?claimed_km={encodeURIComponent}', { encodeURIComponent: encodeURIComponent(km2) }) : ''}`, { headers: { [UI_HEADER]: (meta && meta.content) || '1' }, cache: 'no-store' });
      if (!r.ok) throw new Error(t('Het rapport kon niet gemaakt worden (fout {status}).', { status: r.status }));
      saveBlob(await r.blob(), 'autocan-aankoopcontrole.html');
      toast('ok', t('Rapport opgeslagen. Open het bestand en druk het af, of bewaar het als pdf.'));
    } catch (e) { toast('error', errText(e)); }
  };
  const sc = res && res.scan;
  return html`<div class="page">
    <style>${PRINT_CSS}</style>
    <div class="ph"><div><h1>${t('Aankoopcontrole')}</h1><p>${t('Je overweegt een tweedehandsauto? Hier zie je wat de auto zelf verklapt, zoals gewiste foutcodes, en ook wat we niet kunnen zien.')}</p></div></div>
    <div class="stack">
      <div class="no-print stack">
        <${Card} title=${t('1. Scan de auto')} icon="search" sub=${veh && veh.scanned_at ? t('Laatste scan: {dateTime}', { dateTime: dateTime(veh.scanned_at) }) : t('Nog niet gescand')}>
          <div class="col" style="gap:10px">
            <p class="small muted" style="margin:0">${t('Steek de adapter in de auto, zet het contact aan en verbind. Een diepe scan duurt even en leest alleen: er verandert niets aan de auto. Maak de scan liefst vóór je de auto een lange rit laat maken, en wis nooit foutcodes bij een auto die je wil beoordelen.')}</p>
            <${ScanButtons} deepOnly />
            ${job && job.state === 'running' && html`<${JobCard} job=${job} title=${t('Scan')} />`}
          </div>
        <//>
        <${Card} title=${t('2. Kilometerstand van de verkoper')} icon="gauge" sub=${t('Mag leeg. Dan vergelijken we alleen wat de auto zelf meldt.')}>
          <div class="col" style="gap:10px">
            <${Field} label=${t('Kilometerstand volgens de verkoper of het dashboard (km)')}><input class="inp" inputmode="numeric" placeholder=${t('bijvoorbeeld 87500')} value=${claimed}
              onInput=${(e) => setClaimed(e.currentTarget.value)} onKeyDown=${(e) => { if (e.key === 'Enter') load(); }} /><//>
            ${formErr && html`<${Note} level="crit">${formErr}<//>`}
            <div class="row"><${Btn} sm icon="refresh" onClick=${() => load()}>${t('Vergelijk')}<//></div>
          </div>
        <//>
      </div>
      ${error && !res ? html`<${ErrorNote} error=${error} onRetry=${() => load()} />` : !res ? html`<${Card}><div class="prog ind"><i></i></div><//>` : html`
        <div class="stack bc-print">
          <div class="bc-only-print"><h1 style="margin:0">${t('AutoCAN Aankoopcontrole')}</h1><p style="margin:4px 0 0">${sc ? `${[sc.make, sc.year].filter(Boolean).join(' ')}${sc.vin ? t(' · chassisnummer {vin}', { vin: sc.vin }) : ''} · ` : ''}${dateTime(res.generated_at)}</p></div>
          <${Verdict} r=${res} expert=${expert} />
          ${res.available && sc && html`<p class="small muted" style="margin:0">${[sc.make, sc.year].filter(Boolean).join(' ') || t('Auto onbekend')} · ${sc.deep ? t('diepe scan (ook andere modules)') : t('alleen de motorcomputer bekeken')}${sc.at ? t(' · gescand {dateTime}', { dateTime: dateTime(sc.at) }) : ''}</p>`}
          ${!res.available ? html`<${Card}><${Empty} icon="search" title=${t('Nog niets te beoordelen')}>${t('Doe eerst een scan van de auto. Daarna verschijnt hier wat de auto verklapt.')}<//><//>` : html`
            <${Card} title=${t('Wat we controleerden')} icon="checkCircle"><div class="list">${res.findings.map((f) => html`<${Finding} key=${f.id} f=${f} expert=${expert} />`)}</div><//>
            <${Odometer} o=${res.odometer} expert=${expert} />
            ${(res.ask_seller_nl || []).length > 0 && html`<${Card} title=${t('Vragen aan de verkoper')} icon="chat"><ul class="small" style="margin:0;padding-left:18px">${res.ask_seller_nl.map((a, i) => html`<li key=${i} style="margin:6px 0">${plainText(a, expert)}</li>`)}</ul><//>`}`}
          <div class="no-print"><${Card} title=${t('Terugroepacties opzoeken')} icon="alert"><${RecallLookup} make=${sc && sc.make} model=${veh && veh.vin_info && veh.vin_info.model} year=${sc && sc.year} /><//></div>
          <${Card} title=${t('Wat dit niet kan zien')} icon="info"><ul class="small muted" style="margin:0;padding-left:18px">${(res.cannot_see_nl || []).map((a, i) => html`<li key=${i} style="margin:6px 0">${a}</li>`)}</ul><//>
          <p class="small muted" style="margin:0">${res.disclaimer_nl}</p>
        </div>
        ${res.available && html`<div class="row wrap no-print"><${Btn} icon="doc" onClick=${() => window.print()}>${t('Afdrukken')}<//><${AsyncBtn} kind="ghost" icon="download" onClick=${saveFile}>${t('Opslaan als bestand')}<//></div>`}`}
    </div>
  </div>`;
}
