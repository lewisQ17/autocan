// On a module page: the person's own description of this computer (ODX, PDX or CDD) with names, values and fault texts.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { api, get, post, del, toast, errText } from '../../api.js';
import { Btn, AsyncBtn, Disclosure, Field, SearchInput, useConfirm } from '../../ui.js';
import { autoNum } from '../../format.js';
import { t, tn } from '../../i18n.js';

const P = '/api/v9/files/desc';
const q = (o) => Object.entries(o).filter(([, v]) => v != null).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&');
const SHOWN = 60;

/** tab: what the page shows now. On 'dtc' the texts stand in the list of the page itself, so only the choice of the file is here. */
export function ModuleDescription({ mod, tab }) {
  const [ecu, setEcu] = useState(undefined);
  const [all, setAll] = useState({ files: [], links: {} });
  const [find, setFind] = useState('');
  const [got, setGot] = useState({});
  const [busy, setBusy] = useState(false);
  const file = useRef(null);
  const [ask, dlg] = useConfirm();
  const load = async () => {
    try {
      const [e, l] = await Promise.all([get(`${P}/module?${q({ key: mod.key, tx: mod.tx_id, rx: mod.rx_id })}`), get(P)]);
      setEcu(e.ecu); setAll(l);
    } catch (e) { setEcu(null); console.warn('beschrijving', e); }
  };
  useEffect(() => { setGot({}); load(); }, [mod.key]);
  const link = async (value) => {
    const [id, n] = value.split(':');
    try { await post(`${P}/link`, { module: mod.key, file: id || null, ecu: Number(n || 0) }); setGot({}); await load(); } catch (e) { toast('error', errText(e)); }
  };
  const add = async (e) => {
    const f = e.currentTarget.files && e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!f) return;
    const form = new FormData();
    form.append('file', f, f.name);
    setBusy(true);
    try {
      const r = await api(P, { method: 'POST', form, timeout: 300000 });
      toast('ok', tn('{n} computer gevonden in dit bestand.', '{n} computers gevonden in dit bestand.', r.ecus.length));
      if (r.ecus.length === 1) await link(`${r.id}:0`); else await load();
    } catch (err) { toast('error', errText(err)); }
    setBusy(false);
  };
  const remove = async () => {
    if (!(await ask({ title: t('Beschrijving verwijderen?'), danger: true, confirmText: t('Verwijderen'), body: t('Het bestand verdwijnt uit AutoCAN. Jouw eigen exemplaar blijft waar het staat.') }))) return;
    try { await del(`${P}/${ecu.file}`); setGot({}); await load(); } catch (e) { toast('error', errText(e)); }
  };
  const read = async (did) => {
    try {
      const r = await post(`/api/v6/modules/${encodeURIComponent(mod.key)}/dids/read`, { dids: [`0x${did}`] }, { timeout: 30000 });
      const v = (r.values || {})[did] || {};
      if (!v.hex) { setGot((g) => ({ ...g, [did]: { error: v.error_nl || t('Niet gelezen.') } })); return; }
      const d = await post(`${P}/decode`, { module: mod.key, tx: mod.tx_id, rx: mod.rx_id, values: { [did]: v.hex } });
      setGot((g) => ({ ...g, [did]: d.values[did] }));
    } catch (e) { toast('error', errText(e)); }
  };
  if (ecu === undefined) return null;
  const picked = ecu ? `${ecu.file}:${ecu.number}` : '';
  const need = find.trim().toLowerCase();
  const dids = ecu ? ecu.dids.filter((d) => !need || d.name.toLowerCase().includes(need) || d.did.toLowerCase().includes(need)) : [];
  return html`<div style="margin-top:12px"><${Disclosure} summary=${ecu ? t('Eigen beschrijving: {naam}', { naam: ecu.name }) : t('Eigen beschrijving van deze computer (ODX, PDX of CDD)')}><div class="col" style="gap:10px" data-own-description>
    ${dlg}
    ${!ecu && html`<p class="small muted" style="margin:0">${t('Heb je zelf een beschrijvingsbestand van de maker? Dan toont AutoCAN de namen, de eenheden en de foutteksten daaruit. Het bestand blijft op deze computer.')}</p>`}
    <div class="row wrap" style="gap:8px;align-items:flex-end">
      ${all.files.length > 0 && html`<${Field} label=${t('Beschrijving voor deze computer')} cls="grow"><select class="inp" value=${picked} onChange=${(e) => link(e.currentTarget.value)}>
        <option value="">${t('Geen')}</option>${all.files.map((f) => f.ecus.map((e, i) => html`<option key=${`${f.id}:${i}`} value=${`${f.id}:${i}`}>${e.name} (${f.name})</option>`))}</select><//>`}
      <input type="file" class="sr" ref=${file} accept=".odx,.odx-d,.pdx,.cdd,.xml,.zip" onChange=${add} aria-label=${t('Beschrijvingsbestand kiezen')} />
      <${Btn} sm icon="upload" busy=${busy} onClick=${() => file.current && file.current.click()}>${t('Bestand toevoegen')}<//>
      ${ecu && html`<${Btn} sm kind="ghost" icon="trash" onClick=${remove}>${t('Verwijderen')}<//>`}
    </div>
    ${ecu && tab === 'dtc' && html`<p class="small muted" style="margin:0">${tn('Dit bestand kent de tekst van {n} foutcode. Lees de foutcodes opnieuw om ze in de lijst te zien.', 'Dit bestand kent de tekst van {n} foutcodes. Lees de foutcodes opnieuw om ze in de lijst te zien.', Object.keys(ecu.dtcs).length)}</p>`}
    ${ecu && tab !== 'dtc' && ecu.dids.length > 0 && html`<${SearchInput} value=${find} onInput=${setFind} placeholder=${t('Zoek een waarde')} />
      <div class="list">${dids.slice(0, SHOWN).map((d) => html`<div class="li top" key=${d.did}><div class="grow col" style="gap:4px;min-width:0">
          <span class="t" style="overflow-wrap:anywhere">${d.name}</span><span class="s mono">${d.did}</span>
          ${got[d.did] && got[d.did].error && html`<span class="small c-warn">${got[d.did].error}</span>`}
          ${got[d.did] && got[d.did].rows && got[d.did].rows.map((r, i) => html`<span class="small" key=${i} style="overflow-wrap:anywhere">${r.name}: <b class="num">${r.text != null ? r.text : autoNum(r.value)}</b> ${r.unit}</span>`)}
        </div>${d.uds ? html`<${AsyncBtn} sm onClick=${() => read(d.did)}>${t('Lezen')}<//>` : html`<span class="tiny faint">${t('oudere dienst, niet te lezen')}</span>`}</div>`)}</div>
      ${dids.length > SHOWN && html`<p class="small muted" style="margin:0">${t('Nog {n} waarden. Zoek op naam of nummer.', { n: dids.length - SHOWN })}</p>`}
      ${ecu.routines.length > 0 && html`<${Disclosure} summary=${tn('{n} routine met een naam', '{n} routines met een naam', ecu.routines.length)}><div class="small">${ecu.routines.slice(0, 200).map((r) => html`<div key=${r.id}><span class="mono">${r.id}</span> ${r.name}</div>`)}</div><//>`}`}
  </div><//></div>`;
}
