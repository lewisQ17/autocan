// Conversations (ISO-TP / UDS / OBD) seen in the traffic: live (a tab of the CAN screen) or in a recording (`name`).
import { html, useState, useEffect } from '../../lib.js';
import { get, post, del, attempt, errText } from '../../api.js';
import { Btn, Empty, ErrorNote, Field } from '../../ui.js';
import { num, hexBytes, clockMs } from '../../format.js';
import { t } from '../../i18n.js';
import { useView, rec } from '../analyse/open.js';
import { idText } from '../analyse/pure.js';

function List({ messages, when }) {
  const [open, setOpen] = useState(null);
  return html`<div style="overflow-x:auto"><table class="tbl">
    <thead><tr><th>${t('Tijd')}</th><th>ID</th><th>${t('Vraag of antwoord')}</th></tr></thead>
    <tbody>${messages.map((m) => html`<tr key=${m.seq}>
      <td class="num">${when(m.t)}</td>
      <td class="mono">${idText(m.id, m.x)}${m.addr == null || m.proto ? '' : html`<div class="tiny faint">${t('adres {a}', { a: m.addr.toString(16).toUpperCase() })}</div>`}</td>
      <td><button type="button" class="btn sm ghost" style="white-space:normal;text-align:left;height:auto;padding-left:0" aria-expanded=${open === m.seq} onClick=${() => setOpen(open === m.seq ? null : m.seq)}>
          ${m.dir === 'msg' ? '' : `${m.dir === 'req' ? t('Vraag') : m.dir === 'res' ? t('Antwoord') : t('Geweigerd')}: `}${m.service}</button>
        ${m.detail && html`<div class=${`small ${m.dir === 'neg' ? 'c-warn' : 'muted'}`} style="overflow-wrap:anywhere">${m.detail}</div>`}
        ${m.ms != null && html`<div class="tiny faint">${t('na {ms} ms', { ms: num(m.ms, 0) })}</div>`}
        ${open === m.seq && html`<div class="mono small" style="overflow-wrap:anywhere">${hexBytes(m.data)}${m.len * 2 > m.data.length ? ' …' : ''} <span class="faint">${t('{n} bytes', { n: m.len })}</span></div>`}</td>
    </tr>`)}</tbody></table></div>`;
}

function AddressForm({ onApply }) {
  const [f, setF] = useState({ ids: '', mode: 'normal' });
  return html`<form class="row wrap" style="gap:8px;align-items:flex-end" onSubmit=${(e) => { e.preventDefault(); onApply(f); }}>
    <${Field} label=${t('Ook deze ID\'s lezen (hex)')}><input class="inp mono" value=${f.ids} placeholder="640, 648" onInput=${(e) => setF({ ...f, ids: e.currentTarget.value })} spellcheck="false" /><//>
    <${Field} label=${t('Adressering van die ID\'s')}><select class="inp" value=${f.mode} onChange=${(e) => setF({ ...f, mode: e.currentTarget.value })}>
      <option value="normal">${t('Gewoon')}</option><option value="extended">${t('Uitgebreid (adres in eerste byte)')}</option></select><//>
    <${Btn} sm type="submit">${t('Toepassen')}<//>
  </form>`;
}

function FileTalks({ name }) {
  const [q, setQ] = useState({ ids: '', mode: 'normal' });
  const [offset, setOffset] = useState(0);
  const view = useView(rec(name, `talks?offset=${offset}&mode=${q.mode}&ids=${encodeURIComponent(q.ids)}`));
  const d = view.data;
  return html`<div class="col" style="gap:12px">
    <${AddressForm} onApply=${(v) => { setQ(v); setOffset(0); }} />
    ${view.error && html`<${ErrorNote} error=${view.error} />`}
    ${d && !d.total && html`<${Empty} icon="list" title=${t('Geen gesprekken gevonden')}>${t('In deze opname stelt niemand een diagnosevraag. Ook berichten van een vrachtwagen, boot of machine zijn er niet.')}<//>`}
    ${d && d.total > 0 && html`<${List} messages=${d.messages} when=${(s) => `${num(s, 3)} s`} />`}
    ${d && d.total > 200 && html`<div class="row" style="gap:8px">
      <${Btn} sm disabled=${!offset} onClick=${() => setOffset(Math.max(0, offset - 200))}>${t('Vorige')}<//>
      <span class="small muted">${t('{a} tot {b} van {n}', { a: offset + 1, b: Math.min(offset + 200, d.total), n: d.total })}</span>
      <${Btn} sm disabled=${offset + 200 >= d.total} onClick=${() => setOffset(offset + 200)}>${t('Volgende')}<//></div>`}
  </div>`;
}

function LiveTalks() {
  const [st, setSt] = useState({ messages: [], error: null });
  useEffect(() => {
    let alive = true, timer = null, seq = 0;
    const poll = async () => {
      try {
        const r = await get(`/api/v8/analyse/talks?since=${seq}`);
        if (!alive) return;
        if (r.seq < seq) seq = 0; else seq = r.seq;
        if (r.messages.length) setSt((s) => ({ messages: s.messages.concat(r.messages).slice(-200), error: null }));
      } catch (e) { if (alive) setSt((s) => ({ ...s, error: errText(e) })); }
      if (alive) timer = setTimeout(poll, 1000);
    };
    poll();
    return () => { alive = false; clearTimeout(timer); };
  }, []);
  const clear = async () => { if (await attempt(() => del('/api/v8/analyse/talks'))) setSt({ messages: [], error: null }); };
  return html`<section class="card"><div class="col" style="gap:12px">
    <${AddressForm} onApply=${(v) => attempt(() => post('/api/v8/analyse/talks', v), t('Toegepast.'))} />
    ${st.error && html`<${ErrorNote} error=${st.error} />`}
    ${!st.messages.length ? html`<${Empty} icon="list" title=${t('Nog geen gesprekken')}>${t('Zodra de monitor meeleest en een toestel iets vraagt aan de auto, verschijnt het hier. AutoCAN luistert alleen.')}<//>`
      : html`<div><${Btn} sm kind="ghost" icon="trash" onClick=${clear}>${t('Wis lijst')}<//></div><${List} messages=${st.messages.slice().reverse()} when=${clockMs} />`}
  </div></section>`;
}

export function Talks({ name }) {
  return name ? html`<${FileTalks} name=${name} />` : html`<${LiveTalks} />`;
}
