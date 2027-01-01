// Keuring (scan details): which country, what its rules say, and which self tests of the car are finishing right now.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { get, put, attempt, errText } from '../../api.js';
import { Btn, AsyncBtn, Disclosure, ErrorNote, Status } from '../../ui.js';
import { t, tn } from '../../i18n.js';
import { Sources } from './knowledge_car.js';

export const INSPECTION = '/api/v9/knowledge/inspection';

export function CountryRules({ r, onChange }) {
  const pick = async (e) => { const x = await attempt(() => put(INSPECTION, { country: e.currentTarget.value })); if (x !== undefined) onChange(x); };
  return html`<div class="col" style="gap:8px">
    <label class="row wrap small" style="gap:8px"><span>${t('Keuring in')}</span><select class="inp" style="width:auto" value=${r.country} onChange=${pick}>${r.countries.map((c) => html`<option key=${c.id} value=${c.id}>${c.name_nl}</option>`)}</select></label>
    <${Disclosure} summary=${html`<span class="small">${t('Wat de regels daar zeggen')}</span>`}><ul class="small muted" style="margin:0 0 6px;padding-left:18px">${r.rules_nl.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul><${Sources} list=${r.sources} /><//>
  </div>`;
}

/** Live: reads the monitor bits every five seconds while it is open. */
export function MonitorHelp({ connected }) {
  const [on, setOn] = useState(false);
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  const [counts, setCounts] = useState(null);
  const timer = useRef(null);
  useEffect(() => {
    if (!on) return undefined;
    let alive = true;
    const tick = async () => {
      try { const x = await get(`${INSPECTION}/monitors`, { timeout: 20000 }); if (!alive) return; setD(x); setErr(null); } catch (e) { if (!alive) return; setErr(e); if (e.code === 'not_connected') { setOn(false); return; } }
      timer.current = setTimeout(tick, 5000);
    };
    tick();
    return () => { alive = false; clearTimeout(timer.current); };
  }, [on]);
  const mark = (ok) => (ok === true ? html`<span class="c-ok">✓</span>` : ok === false ? '○' : '?');
  return html`<${Disclosure} summary=${html`<span class="small">${t('Welke zelftest wordt nu klaar?')}</span>`}>
    <div class="col" style="gap:10px">
      <p class="small muted" style="margin:0">${t('AutoCAN leest mee terwijl je rijdt en zegt wat elke test nog nodig heeft. De voorwaarden zijn algemeen, niet die van jouw merk. Laat een ander kijken, of kijk na de rit.')}</p>
      <div class="row wrap" style="gap:8px"><${Btn} sm icon=${on ? 'pause' : 'play'} disabled=${!connected && !on} pressed=${on} onClick=${() => setOn(!on)}>${on ? t('Stop meelezen') : t('Lees mee')}<//>
        <${AsyncBtn} sm kind="ghost" disabled=${!connected} onClick=${async () => { const x = await attempt(() => get(`${INSPECTION}/counters`, { timeout: 30000 })); if (x) setCounts(x.items); }}>${t('Hoe vaak testte de auto zichzelf?')}<//></div>
      ${err && html`<${ErrorNote} error=${err} />`}
      ${d && html`<b class="small" aria-live="polite">${d.items.length ? (d.open ? tn('Nog {n} test niet klaar', 'Nog {n} tests niet klaar', d.open) : t('Alle zelftests zijn klaar.')) : t('De auto meldt geen zelftests.')}</b>
        ${d.items.map((m) => html`<div class="col" style="gap:2px;border-top:1px solid var(--line);padding-top:8px" key=${m.name_nl}>
          <div class="row"><span class="grow small"><b>${m.name_nl}</b></span><${Status} level=${m.done ? 'ok' : m.possible_now ? 'warn' : 'off'}>${m.done ? t('Klaar') : m.possible_now ? t('Kan nu lopen') : t('Wacht')}<//></div>
          ${!m.done && html`<span class="small muted">${m.how_nl}</span>${m.conditions.length > 0 && html`<span class="small" style="display:flex;flex-wrap:wrap;gap:2px 12px">${m.conditions.map((c, i) => html`<span key=${i}>${mark(c.ok)} ${c.text_nl}</span>`)}</span>`}`}
        </div>`)}`}
      ${counts && (counts.length ? html`<div style="overflow-x:auto"><table class="tbl small"><thead><tr><th scope="col">${t('Zelftest')}</th><th scope="col" class="num">${t('Gedaan')}</th><th scope="col" class="num">${t('Kon gebeuren')}</th></tr></thead>
        <tbody>${counts.map((c) => html`<tr key=${c.name_nl}><th scope="row" style="text-align:left;font-weight:400">${c.name_nl}</th><td class="num">${c.done}</td><td class="num">${c.possible}</td></tr>`)}</tbody></table></div>
        <p class="small muted" style="margin:0">${t('Staat er bij een test weinig gedaan tegenover hoe vaak het kon, dan rijdt deze auto zelden zoals die test het nodig heeft. Die test wordt ook na een herstelling traag klaar.')}</p>`
        : html`<p class="small" style="margin:0">${t('Deze auto geeft die tellers niet.')}</p>`)}
    </div>
  <//>`;
}
