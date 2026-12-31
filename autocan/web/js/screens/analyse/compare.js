// Two recordings, or two stretches of one, next to each other: only what differs, what stands out most first.
import { html, useState } from '../../lib.js';
import { post, errText } from '../../api.js';
import { Card, Btn, AsyncBtn, Note, ErrorNote, Field } from '../../ui.js';
import { num } from '../../format.js';
import { t } from '../../i18n.js';
import { useOpen, useView, rec } from './open.js';
import { idText } from './pure.js';

const hex = (v) => v.toString(16).toUpperCase().padStart(2, '0');
const some = (list, n) => list.map(hex).join(' ') + (n > list.length ? ' …' : '');

function Side({ label, items, side, set }) {
  const job = useOpen(side.name);
  const head = useView(side.name && job.state === 'ready' ? rec(side.name, 'table?offset=0') : null);
  const marks = (head.data && head.data.marks) || [];
  return html`<fieldset class="col" style="gap:8px;border:0;padding:0;margin:0;min-width:240px;flex:1"><legend><b>${label}</b></legend>
    <${Field} label=${t('Opname')}><select class="inp" value=${side.name} onChange=${(e) => set({ name: e.currentTarget.value, t0: '', t1: '' })}>
      <option value="">${t('Kies een opname')}</option>${items.map((it) => html`<option value=${it.name}>${it.name}</option>`)}</select><//>
    <div class="row" style="gap:8px">
      <${Field} label=${t('Van (s)')} cls="grow"><input class="inp mono" inputmode="decimal" value=${side.t0} placeholder=${t('begin')} onInput=${(e) => set({ ...side, t0: e.currentTarget.value })} /><//>
      <${Field} label=${t('Tot (s)')} cls="grow"><input class="inp mono" inputmode="decimal" value=${side.t1} placeholder=${t('einde')} onInput=${(e) => set({ ...side, t1: e.currentTarget.value })} /><//>
    </div>
    ${marks.map(([s, note]) => html`<div class="row wrap small" key=${s} style="gap:6px"><span class="muted">${note} (${num(s, 1)} s)</span>
      <${Btn} sm onClick=${() => set({ ...side, t0: '', t1: String(s) })}>${t('ervoor')}<//>
      <${Btn} sm onClick=${() => set({ ...side, t0: String(s), t1: '' })}>${t('erna')}<//></div>`)}
    ${side.name && job.state === 'busy' && html`<div class="prog ind"><i></i></div>`}
    ${job.state === 'error' && side.name && html`<${ErrorNote} error=${job.error} />`}
  </fieldset>`;
}

export function Compare({ items, first, onClose }) {
  const [a, setA] = useState({ name: first || '', t0: '', t1: '' });
  const [b, setB] = useState({ name: first || '', t0: '', t1: '' });
  const [res, setRes] = useState({ data: null, error: null });
  const part = (s) => ({ name: s.name, t0: s.t0.trim() ? Number(s.t0.replace(',', '.')) : null, t1: s.t1.trim() ? Number(s.t1.replace(',', '.')) : null });
  const run = async () => {
    try { setRes({ data: await post('/api/v8/analyse/compare', { a: part(a), b: part(b) }, { timeout: 120000 }), error: null }); }
    catch (e) { setRes({ data: null, error: errText(e) }); }
  };
  return html`<${Card} title=${t('Vergelijken')} icon="doc" actions=${html`<${Btn} sm kind="ghost" icon="x" onClick=${onClose}>${t('Sluiten')}<//>`}>
    <div class="col" style="gap:14px">
      <div class="row wrap" style="gap:20px;align-items:flex-start">
        <${Side} label="A" items=${items} side=${a} set=${setA} />
        <${Side} label="B" items=${items} side=${b} set=${setB} />
      </div>
      <div><${AsyncBtn} kind="primary" onClick=${run} disabled=${!a.name || !b.name}>${t('Vergelijk')}<//></div>
      ${res.error && html`<${ErrorNote} error=${res.error} />`}
      ${res.data && !res.data.total && html`<${Note} level="info">${t('Geen verschillen gevonden.')}<//>`}
      ${res.data && res.data.total > 0 && html`
        <div class="small muted">${t('{n} ID\'s zijn gelijk en staan er niet bij.', { n: res.data.same })}</div>
        <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>ID</th><th>${t('Verschil')}</th></tr></thead>
          <tbody>${res.data.rows.map((r) => html`<tr key=${`${r.bus}:${r.id}:${r.x}`}>
            <td class="mono">${idText(r.id, r.x)}<div class="tiny faint">${r.msg || ''}</div></td>
            <td>${r.only && html`<b>${r.only === 'a' ? t('Alleen in A') : t('Alleen in B')}</b>`}
              ${r.bits.length > 0 && html`<div class="small">${r.bits.slice(0, 12).map((x) => html`<span class="mono" key=${`${x.byte}.${x.bit}`} style="display:inline-block;margin-right:10px">${t('byte {b} bit {i}: {a} → {c}', { b: x.byte, i: x.bit, a: x.a, c: x.b })}</span>`)}</div>`}
              ${r.values.slice(0, 8).map((v) => html`<div class="small muted" key=${v.byte}>${t('byte {b}', { b: v.byte })}:
                ${v.n_a > 0 && html` ${t('alleen in A')} <span class="mono">${some(v.only_a, v.n_a)}</span>`}
                ${v.n_b > 0 && html` ${t('alleen in B')} <span class="mono">${some(v.only_b, v.n_b)}</span>`}</div>`)}
            </td></tr>`)}</tbody></table></div>
        ${res.data.total > res.data.rows.length && html`<p class="small muted">${t('{a} van {n} verschillen getoond.', { a: res.data.rows.length, n: res.data.total })}</p>`}
        <p class="tiny faint" style="margin:0">${t('In de bits betekent ~ dat het bit wisselt.')}</p>`}
    </div>
  <//>`;
}
