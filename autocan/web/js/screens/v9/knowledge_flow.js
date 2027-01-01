// Foutcodes, part "Klacht": search by what the driver notices, and guided fault finding step by step (GET/POST /api/v9/knowledge/symptom, /flows, /flow).
import { html, useState, useEffect, useRef } from '../../lib.js';
import { useStore } from '../../store.js';
import { appState, get, post, errText } from '../../api.js';
import { Card, Btn, AsyncBtn, Status, ErrorNote, SearchInput, Empty } from '../../ui.js';
import { setHashParam } from '../../nav.js';
import { t, tn, getLang } from '../../i18n.js';

const V = '/api/v9/knowledge';
const END = () => ({ waarschijnlijk: ['warn', t('Waarschijnlijke oorzaak')], mogelijk: ['warn', t('Mogelijke oorzaak')], onbekend: ['off', t('Niet gevonden')], goed: ['ok', t('In orde')] });
export const openFlow = (id) => { if (window.location.hash.startsWith('#dtc')) setHashParam('zoek', id); else window.location.hash = `dtc?zoek=${encodeURIComponent(id)}`; };

/** Under an opened fault code: what you can notice, and the step by step search that fits it. */
export function FlowForCode({ code }) {
  const [r, setR] = useState(null);
  useEffect(() => {
    let alive = true;
    get(`${V}/flows?codes=${encodeURIComponent(code)}`).then((x) => { if (alive) setR(x); }, (e) => console.debug('zoektocht', e.message));
    return () => { alive = false; };
  }, [code]);
  if (!r) return null;
  const f = r.items.find((x) => x.for_codes.length);
  const notice = [...new Set(r.notice.map((s) => (getLang() !== 'nl' ? s.label_en : s.label_nl || s.label_en)))].slice(0, 6);
  return html`${notice.length > 0 && html`<div><h4>${t('Wat je kunt merken')}</h4><ul>${notice.map((x) => html`<li key=${x}>${x}</li>`)}</ul></div>`}
    ${f && html`<div><h4>${t('Stap voor stap uitzoeken')}</h4><p class="small muted" style="margin:0 0 6px">${f.intro_nl}</p>
    <${Btn} sm icon="route" onClick=${() => openFlow(f.id)}>${t('Begin: {title}', { title: f.title_nl })}<//></div>`}`;
}

function Trail({ list }) {
  if (!list.length) return null;
  return html`<ol class="small" style="margin:0;padding-left:20px">${list.map((x, i) => html`<li key=${i} style="margin-bottom:4px"><span class="muted">${x.text_nl}</span> <b>${x.answer_nl}</b>
    ${x.values.map((v, k) => html`<div key=${k} class="num">${v.label_nl}: ${v.text}</div>`)}</li>`)}</ol>`;
}

export function FlowRunner({ id, onClose }) {
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  const [v, setV] = useState(null);
  const [err, setErr] = useState(null);
  const head = useRef(null);
  const start = async () => { setErr(null); try { setV(await post(`${V}/flow`, { flow: id })); } catch (e) { setErr(e); } };
  useEffect(() => { start(); }, [id]);
  const step = v && v.trail.length;
  useEffect(() => { if (step && head.current) head.current.focus(); }, [step, v && v.kind]);      // the next question is where the reader goes on
  const go = async (body) => {
    setErr(null);
    try { setV(await post(`${V}/flow/${v.run}`, body, { timeout: 90000 })); } catch (e) { setErr(e); }
  };
  if (!v) return html`<${Card} title=${t('Stap voor stap uitzoeken')} icon="route">${err ? html`<${ErrorNote} error=${err} onRetry=${start} />` : html`<div class="prog ind"><i></i></div>`}<//>`;
  const [lvl, word] = END()[v.end] || ['off', ''];
  return html`<${Card} title=${v.flow.title_nl} icon="route" actions=${html`<${Btn} sm kind="ghost" icon="x" onClick=${onClose}>${t('Stoppen')}<//>`}>
    <div class="col" style="gap:14px">
      <${Trail} list=${v.trail} />
      <div class="col" style="gap:8px" role="group" aria-live="polite">
        ${v.kind === 'end' && html`<${Status} level=${lvl}>${word}<//>`}
        <h3 ref=${head} tabindex="-1" style="margin:0;outline:none">${v.text_nl}</h3>
        ${v.help_nl && html`<p class="small muted" style="margin:0">${v.help_nl}</p>`}
        ${v.kind === 'measure' && html`<div class="row wrap" style="gap:8px"><${AsyncBtn} kind="primary" icon="activity" disabled=${!connected} onClick=${() => go({})}>${t('Klaar, meet nu')}<//>
          <${AsyncBtn} kind="ghost" onClick=${() => go({ answer: 'skip' })}>${t('Ik kan dit niet meten')}<//></div>
          ${!connected && html`<p class="small muted" style="margin:0">${t('Meten kan als de auto verbonden is.')}</p>`}`}
        ${v.kind === 'ask' && html`<div class="row wrap" style="gap:8px">${v.options.map((o) => html`<${AsyncBtn} key=${v.trail.length + o.id} kind=${o.id === 'skip' ? 'ghost' : ''} onClick=${() => go({ answer: o.id })}>${o.text_nl}<//>`)}</div>`}
        ${v.kind === 'end' && html`<ul style="margin:0;padding-left:18px">${v.next_nl.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>
          ${v.links.length > 0 && html`<div class="row wrap" style="gap:8px">${v.links.map((f) => html`<${Btn} sm key=${f.id} icon="route" onClick=${() => openFlow(f.id)}>${f.title_nl}<//>`)}</div>`}`}
      </div>
      ${err && html`<${ErrorNote} error=${err} />`}
      ${v.trail.length > 0 && html`<div class="row wrap" style="gap:8px"><${AsyncBtn} sm kind="ghost" icon="undo" disabled=${v.kind === 'end'} onClick=${() => go({ back: true })}>${t('Vorige stap')}<//>
        <${AsyncBtn} sm kind="ghost" icon="refresh" onClick=${start}>${t('Opnieuw beginnen')}<//></div>`}
      ${v.kind === 'end' && html`<p class="tiny faint" style="margin:0">${t('Algemene werkplaatskennis met vuistregels, geen voorschrift van de fabrikant. De uitslag komt in het werkplaatsrapport als er een rapport loopt.')}</p>`}
    </div>
  <//>`;
}

function FlowList({ items }) {
  return html`<div class="list">${items.map((f) => html`<button type="button" class="li btnlike" key=${f.id} onClick=${() => openFlow(f.id)}>
    <span class="grow col" style="gap:1px"><span class="t">${f.title_nl}</span><span class="s">${f.intro_nl}</span></span></button>`)}</div>`;
}

/** The whole part. `Item` is the row of a fault code (dtc.js), given so the two files do not import each other. */
export function ComplaintPanel({ flow, Item }) {
  const [q, setQ] = useState('');
  const [res, setRes] = useState(null);
  const [all, setAll] = useState([]);
  const [err, setErr] = useState(null);
  const seq = useRef(0);
  useEffect(() => { get(`${V}/flows`).then((r) => setAll(r.items), (e) => setErr(e)); }, []);
  useEffect(() => {
    const term = q.trim(), my = ++seq.current;
    if (term.length < 3) { setRes(null); return undefined; }
    const timer = setTimeout(() => get(`${V}/symptom?q=${encodeURIComponent(term)}`).then((r) => { if (my === seq.current) { setRes(r); setErr(null); } }, (e) => { if (my === seq.current) setErr(e); }), 300);
    return () => clearTimeout(timer);
  }, [q]);
  if (flow) return html`<${FlowRunner} key=${flow} id=${flow} onClose=${() => setHashParam('zoek', null)} />`;
  return html`<div class="stack">
    <${Card} title=${t('Wat merk je aan de auto?')} icon="chat" sub=${t('Werkt ook zonder auto en zonder foutcode')}>
      <${SearchInput} value=${q} onInput=${setQ} label=${t('Wat merk je aan de auto?')} placeholder=${t('Bv. trilt stationair, slaat af, accu leeg')} />
      ${res && res.concepts.length > 0 && html`<p class="small muted" style="margin:10px 0 0">${t('Gezocht op')}: ${res.concepts.map((c) => c.text_nl).join(', ')}</p>`}
    <//>
    ${err && html`<${ErrorNote} error=${err} />`}
    ${res && !res.concepts.length && html`<${Card}><${Empty} icon="search" title=${t('Die klacht kennen we niet')}>${t('Gebruik een gewoon woord, zoals trillen, rook, warm, geluid of schokken.')}<//><//>`}
    ${(res ? res.flows : all).length > 0 && html`<${Card} title=${t('Stap voor stap uitzoeken')} icon="route" flush><${FlowList} items=${res ? res.flows : all} /><//>`}
    ${res && res.items.length > 0 && html`<${Card} title=${t('Foutcodes die erbij passen')} icon="list" flush sub=${tn('{n} code past bij deze klacht', '{n} codes passen bij deze klacht', res.total)}>
      <div class="list">${res.items.slice(0, 15).map((d) => html`<div key=${d.code}>${d.present && html`<div class="small c-warn" style="padding:8px 16px 0"><b>${t('Staat nu in jouw auto')}</b></div>`}<${Item} d=${d} lookup /></div>`)}</div><//>`}
  </div>`;
}
