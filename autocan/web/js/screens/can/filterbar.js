// The id filter with its saved sets, shared by the table and the stream.
import { html, useState, useEffect } from '../../lib.js';
import { createStore, useStore } from '../../store.js';
import { get, post, del, attempt } from '../../api.js';
import { Btn, AsyncBtn } from '../../ui.js';
import { t } from '../../i18n.js';
import { CAN } from './state.js';

const sets = createStore(null, 'canFilters');      // [{name, filter}] | null

export function FilterBar({ value, onChange, bad }) {
  const saved = useStore(sets) || [];
  const [name, setName] = useState(null);           // null = not saving
  useEffect(() => { get(`${CAN}/filters`, { timeout: 5000 }).then((r) => sets.set(r.items || []), (e) => console.debug('filters', e.message)); }, []);
  const cur = saved.find((x) => x.filter === value.trim());
  const save = async () => {
    const r = await attempt(() => post(`${CAN}/filters`, { name: (name || '').trim(), filter: value }), t('Filter bewaard.'));
    if (r) { sets.set(r.items); setName(null); }
  };
  const remove = async () => {
    const r = await attempt(() => del(`${CAN}/filters/${encodeURIComponent(cur.name)}`), t('Filter verwijderd.'));
    if (r) sets.set(r.items);
  };
  return html`<div class="col" style="gap:6px">
    <div class="row wrap" style="gap:8px">
      <input class="inp mono grow" style="min-width:180px;flex:1 1 180px" value=${value} placeholder=${t('ID-filter: 7E8, 100-1FF, !3C0')} aria-label=${t('ID-filter')} aria-invalid=${bad ? 'true' : undefined}
        spellcheck="false" autocomplete="off" onInput=${(e) => onChange(e.currentTarget.value)} />
      ${saved.length > 0 && html`<select class="inp" style="width:auto;max-width:180px" aria-label=${t('Bewaard filter')} value=${cur ? cur.name : ''} onChange=${(e) => { const f = saved.find((x) => x.name === e.currentTarget.value); onChange(f ? f.filter : ''); }}>
        <option value="">${t('Bewaarde filters')}</option>${saved.map((x) => html`<option value=${x.name} key=${x.name}>${x.name}</option>`)}</select>`}
      ${cur ? html`<${AsyncBtn} sm kind="ghost" icon="trash" label=${t('Filter {name} verwijderen', { name: cur.name })} title=${t('Verwijderen')} onClick=${remove} />`
        : value.trim() && !bad && name == null && html`<${Btn} sm onClick=${() => setName('')}>${t('Bewaar filter')}<//>`}
    </div>
    ${name != null && html`<form class="row wrap" style="gap:8px" onSubmit=${(e) => { e.preventDefault(); save(); }}>
      <input class="inp" style="width:220px" maxlength="60" value=${name} placeholder=${t('Naam, bv. Deuren')} aria-label=${t('Naam van het filter')} onInput=${(e) => setName(e.currentTarget.value)} />
      <${Btn} sm type="submit" kind="primary" disabled=${!name.trim()}>${t('Bewaar')}<//><${Btn} sm kind="ghost" onClick=${() => setName(null)}>${t('Annuleren')}<//></form>`}
    ${bad ? html`<span class="small c-crit" role="alert">${t('Ik begrijp "{w}" niet. Schrijf bv. 7E8, 100-1FF of !3C0 (uitroepteken = weglaten).', { w: bad })}</span>` : null}
  </div>`;
}
