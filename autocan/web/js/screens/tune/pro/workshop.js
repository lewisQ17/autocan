// Tunen > Werkplaats: customers, vehicles with file history (ori/stage1/stage2), job cards, printable report, signed exchange, search.
// Everything is typed by the workshop; AutoCAN measured nothing on a car. Customer data stays on this computer (see the GDPR note).
// Names live in names.js.
import { html, useState, useEffect } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Empty, Field, useConfirm } from '../../../ui.js';
import { PickFile } from '../../export.js';
import { get, post, put, del, api, UI_HEADER, ApiError, toast, errText } from '../../../api.js';
import { saveBlob } from '../../../widgets.js';
import { dateTime } from '../../../format.js';

import { PRO_WORKSHOP } from '../../../names.js';
import { t, tn } from '../../../i18n.js';
const { KINDS, GDPR, DYNO_HONEST } = PRO_WORKSHOP;
const P = '/api/tune/workshop';
const LABELS = ['ori', 'stage1', 'stage2', 'stage3', 'aangepast'];
const token = () => { try { return document.querySelector('meta[name="autocan-ui-token"]')?.content || '1'; } catch { return '1'; } };
const val = (e) => e.currentTarget.value;

/** Fetch a text/blob endpoint with the UI token (a plain link would be refused: the backend is human-only). */
async function fetchRaw(path) {
  const res = await fetch(path, { cache: 'no-store', headers: { [UI_HEADER]: token() } });
  if (!res.ok) { let m = t('Ophalen lukte niet (fout {status}).', { status: res.status }); try { m = JSON.parse(await res.text()).error || m; } catch { /* generic */ } throw new ApiError(m, 'internal', res.status); }
  return res;
}
async function openReport(job) {
  const res = await fetchRaw(`${P}/jobs/${job}/report`);
  const url = URL.createObjectURL(new Blob([await res.text()], { type: 'text/html' }));
  window.open(url, '_blank', 'noopener');
}
async function download(path, fallback) {
  const res = await fetchRaw(path);
  const named = /filename="?([^";]+)"?/.exec(res.headers.get('Content-Disposition') || '');
  saveBlob(await res.blob(), named ? named[1] : fallback);
}
const useList = (path, deps) => {
  const [s, set] = useState({ items: [], error: null, tick: 0 });
  useEffect(() => { let on = true; get(path).then((r) => on && set((o) => ({ ...o, items: r.items || [], error: null }))).catch((e) => on && set((o) => ({ ...o, error: errText(e) }))); return () => { on = false; }; }, [path, s.tick, ...(deps || [])]);
  return [s, () => set((o) => ({ ...o, tick: o.tick + 1 }))];
};
const pickLabel = (x) => ({ id: x.id, label: `${x.label || x.title || x.name || 'Zonder naam'} (${String(x.id).slice(0, 8)})` });
const run = async (fn, ok) => { try { await fn(); if (ok) toast('ok', ok); return true; } catch (e) { toast('error', errText(e)); return false; } };

function Customers({ onOpen }) {
  const [s, reload] = useList(`${P}/customers`);
  const [ask, dialog] = useConfirm();
  const [f, setF] = useState({ name: '', phone: '', email: '', note: '' });
  const add = () => run(async () => { await post(`${P}/customers`, f); setF({ name: '', phone: '', email: '', note: '' }); reload(); }, t('Klant toegevoegd.'));
  const wipe = async (c) => {
    const yes = await ask({ title: t('Klant "{naam}" wissen?', { naam: c.name }), level: 'crit', danger: true, confirmText: t('Definitief wissen'),
      body: html`<p>${t('De klant, alle voertuigen, de bestandsgeschiedenis en de opdrachten worden gewist. Dit kan niet ongedaan worden. Exporteer eerst als je een kopie wilt bewaren.')}</p>` });
    if (yes) await run(async () => { await del(`${P}/customers/${c.id}`, { body: { confirm: true } }); reload(); }, t('Klant gewist.'));
  };
  return html`<div class="stack" style="gap:12px">
    ${dialog}
    <${Note} level="info" title=${t('Privacy')}>${t(GDPR)}<//>
    <${Card} title=${t('Nieuwe klant')} icon="user">
      <div class="row wrap" style="gap:8px">
        <${Field} label=${t('Naam')} cls="grow"><input class="inp" value=${f.name} onInput=${(e) => setF({ ...f, name: val(e) })} /><//>
        <${Field} label=${t('Telefoon')}><input class="inp" value=${f.phone} onInput=${(e) => setF({ ...f, phone: val(e) })} /><//>
        <${Field} label=${t('E-mail')}><input class="inp" value=${f.email} onInput=${(e) => setF({ ...f, email: val(e) })} /><//>
        <${AsyncBtn} sm onClick=${add} disabled=${!f.name.trim()}>${t('Toevoegen')}<//>
      </div>
    <//>
    ${s.error && html`<${Note} level="warn" title=${t('Laden mislukt')}>${s.error}<//>`}
    ${!s.items.length ? html`<${Empty} title=${t('Nog geen klanten')} />` : s.items.map((c) => html`<${Card} key=${c.id} title=${c.name} sub=${`${c.vehicles} voertuig(en)`}>
      ${c.warning && html`<${Note} level="warn" title=${t('Niet vertrouwd')}>${c.warning}<//>`}
      <div class="row wrap" style="gap:8px"><${Btn} sm onClick=${() => onOpen(c.id)}>${t('Voertuigen')}<//>
        <${Btn} sm onClick=${() => run(() => download(`${P}/customers/${c.id}/export`, `klant-${c.id}.json`))}>${t('Exporteren (AVG)')}<//>
        <${Btn} sm onClick=${() => wipe(c)}>${t('Wissen')}<//></div>
    <//>`)}
  </div>`;
}

function Vehicles({ customer }) {
  const [s, reload] = useList(`${P}/vehicles${customer ? `?customer=${encodeURIComponent(customer)}` : ''}`);
  const [open, setOpen] = useState(null);
  const [f, setF] = useState({ plate: '', vin: '', make: '', model: '', year: '', km: '', ecu_ident: '' });
  const add = () => run(async () => { await post(`${P}/vehicles`, { customer_id: customer, ...f, year: f.year || null, km: f.km || null }); setF({ plate: '', vin: '', make: '', model: '', year: '', km: '', ecu_ident: '' }); reload(); }, t('Voertuig toegevoegd.'));
  if (!customer) return html`<${Empty} title=${t('Kies eerst een klant')} sub=${t('Open een klant bij het tabblad Klanten.')} />`;
  const set = (k) => (e) => setF({ ...f, [k]: val(e) });
  return html`<div class="stack" style="gap:12px">
    <${Card} title=${t('Nieuw voertuig')} icon="car">
      <div class="row wrap" style="gap:8px">
        ${[['plate', t('Nummerplaat')], ['vin', t('Chassisnr (VIN)')], ['make', t('Merk')], ['model', t('Model')], ['year', t('Bouwjaar')], ['km', t('Km-stand')], ['ecu_ident', t('ECU-identificatie')]].map(([k, l]) => html`<${Field} key=${k} label=${l}><input class="inp" value=${f[k]} onInput=${set(k)} /><//>`)}
        <${AsyncBtn} sm onClick=${add}>${t('Toevoegen')}<//>
      </div>
    <//>
    ${s.error && html`<${Note} level="warn" title=${t('Laden mislukt')}>${s.error}<//>`}
    ${s.items.map((v) => html`<${Card} key=${v.id} title=${`${v.plate || v.vin || v.id} · ${v.make || ''} ${v.model || ''}`} sub=${`${tn('{n} versie', '{n} versies', v.files)} · ${v.km ?? t('km onbekend')}`}>
      <${Btn} sm onClick=${() => setOpen(open === v.id ? null : v.id)}>${open === v.id ? t('Sluiten') : t('Geschiedenis en opdrachten')}<//>
      ${open === v.id && html`<${Vehicle} id=${v.id} onChange=${reload} />`}
    <//>`)}
  </div>`;
}

function Vehicle({ id, onChange }) {
  const [v, setV] = useState(null);
  const [tick, setTick] = useState(0);
  const [nf, setNf] = useState({ kind: 'image', ref: '', label: 'ori', note: '', parent_n: '' });
  const [job, setJob] = useState({ title: '', work_done: '', price_note: '', pb: '', pa: '', db: '', da: '' });
  const [choices, setChoices] = useState({});
  useEffect(() => { get(`${P}/vehicles/${id}`).then(setV).catch((e) => toast('error', errText(e))); }, [id, tick]);
  useEffect(() => {                         // what can be recorded: the images, logs and workbooks on this computer
    let on = true;
    const src = { image: '/api/tune/images', log: '/api/tune/logs', session: '/api/tune/sessions' }[nf.kind];
    if (!src || choices[nf.kind]) return undefined;
    get(src).then((r) => on && setChoices((c) => ({ ...c, [nf.kind]: (r.items || r || []).map(pickLabel) }))).catch(() => on && setChoices((c) => ({ ...c, [nf.kind]: [] })));
    return () => { on = false; };
  }, [nf.kind]);
  if (!v) return html`<p class="small muted">${t('Laden…')}</p>`;
  const addFile = () => run(async () => { await post(`${P}/vehicles/${id}/files`, { ...nf, parent_n: nf.parent_n ? Number(nf.parent_n) : null }); setNf({ ...nf, ref: '', note: '' }); setTick(tick + 1); onChange(); }, t('Versie vastgelegd.'));
  const num = (x) => (x === '' ? undefined : Number(String(x).replace(',', '.')));
  const addJob = () => run(async () => {
    const dyno = {}; if (job.pb || job.db) dyno.before = { power_kw: num(job.pb), torque_nm: num(job.db) }; if (job.pa || job.da) dyno.after = { power_kw: num(job.pa), torque_nm: num(job.da) };
    await post(`${P}/jobs`, { vehicle_id: id, title: job.title, work_done: job.work_done, price_note: job.price_note, dyno, images: v.files.filter((f) => f.kind === 'image').map((f) => f.ref).slice(-3) });
    setJob({ title: '', work_done: '', price_note: '', pb: '', pa: '', db: '', da: '' }); setTick(tick + 1);
  }, t('Opdracht aangemaakt.'));
  const close = (j) => run(async () => { await post(`${P}/jobs/${j.id}/close`, { status: 'klaar' }); setTick(tick + 1); }, t('Opdracht afgesloten.'));
  return html`<div class="stack" style="gap:10px;margin-top:10px">
    <h4 style="margin:0">${t('Bestandsgeschiedenis')}</h4>
    ${v.files.length ? html`<table class="tbl"><thead><tr><th>#</th><th>${t('Label')}</th><th>${t('Soort')}</th><th>${t('Id')}</th><th>${t('Datum')}</th><th>${t('Notitie')}</th></tr></thead><tbody>
      ${v.files.map((f) => html`<tr key=${f.n}><td>${f.n}${f.parent_n ? ` (van ${f.parent_n})` : ''}</td><td>${f.label}</td><td>${f.kind}</td><td><code>${String(f.ref).slice(0, 14)}</code>${f.exists === false ? ' (niet meer aanwezig)' : ''}</td><td>${dateTime(f.at)}</td><td>${f.note}</td></tr>`)}</tbody></table>` : html`<p class="small muted">${t('Nog geen versies.')}</p>`}
    <div class="row wrap" style="gap:8px">
      <${Field} label=${t('Soort')}><select class="inp" value=${nf.kind} onChange=${(e) => setNf({ ...nf, kind: val(e) })}>${KINDS.map(([k, l]) => html`<option value=${k}>${t(l)}</option>`)}</select><//>
      <${Field} label=${t('Label')}><select class="inp" value=${nf.label} onChange=${(e) => setNf({ ...nf, label: val(e) })}>${LABELS.map((l) => html`<option>${l}</option>`)}</select><//>
      ${choices[nf.kind] && choices[nf.kind].length
        ? html`<${Field} label=${t('Welk bestand')} cls="grow"><select class="inp" data-ws-pick value=${nf.ref} onChange=${(e) => setNf({ ...nf, ref: val(e) })}>
            <option value="">${t('Kies uit de lijst')}</option>${choices[nf.kind].map((o) => html`<option key=${o.id} value=${o.id}>${o.label}</option>`)}</select><//>`
        : html`<${Field} label=${t('Id (beeld/log/werkboek)')} cls="grow"><input class="inp" value=${nf.ref} onInput=${(e) => setNf({ ...nf, ref: val(e) })} /><//>`}
      <${Field} label=${t('Van versie')}><select class="inp" value=${nf.parent_n} onChange=${(e) => setNf({ ...nf, parent_n: val(e) })}>
        <option value="">${t('Geen (eerste versie)')}</option>${v.files.map((f) => html`<option key=${f.n} value=${String(f.n)}>#${f.n} ${f.label}</option>`)}</select><//>
      <${Field} label=${t('Notitie')}><input class="inp" value=${nf.note} onInput=${(e) => setNf({ ...nf, note: val(e) })} /><//>
      <${AsyncBtn} sm onClick=${addFile} disabled=${!nf.ref}>${t('Vastleggen')}<//>
    </div>
    <h4 style="margin:0">${t('Opdrachten')}</h4>
    ${v.jobs.map((j) => html`<div key=${j.id} class="row wrap" style="gap:8px;align-items:center"><b>${j.title}</b><span class="small muted">${j.status}</span>
      <${Btn} sm onClick=${() => run(() => openReport(j.id))}>${t('Rapport (afdrukken/PDF)')}<//>${j.status === 'open' && html`<${Btn} sm onClick=${() => close(j)}>${t('Afsluiten')}<//>`}</div>`)}
    <${Note} level="info" title=${t('Rollenbank en eerlijkheid')}>${t(DYNO_HONEST)}<//>
    <div class="row wrap" style="gap:8px">
      <${Field} label=${t('Titel')} cls="grow"><input class="inp" value=${job.title} onInput=${(e) => setJob({ ...job, title: val(e) })} /><//>
      <${Field} label=${t('Uitgevoerd werk')} cls="grow"><input class="inp" value=${job.work_done} onInput=${(e) => setJob({ ...job, work_done: val(e) })} /><//>
      ${[['pb', t('kW voor')], ['pa', t('kW na')], ['db', t('Nm voor')], ['da', t('Nm na')]].map(([k, l]) => html`<${Field} key=${k} label=${l}><input class="inp num" inputmode="decimal" value=${job[k]} onInput=${(e) => setJob({ ...job, [k]: val(e) })} /><//>`)}
      <${Field} label=${t('Prijsnotitie')}><input class="inp" value=${job.price_note} onInput=${(e) => setJob({ ...job, price_note: val(e) })} /><//>
      <${AsyncBtn} sm onClick=${addJob} disabled=${!job.title.trim()}>${t('Opdracht maken')}<//>
    </div>
  </div>`;
}

function Exchange() {
  const [images, setImages] = useState([]);
  const [pick, setPick] = useState({});
  const [pass, setPass] = useState('');
  const [sender, setSender] = useState('');
  const [res, setRes] = useState(null);
  useEffect(() => { get('/api/tune/images').then((r) => setImages(r.items || [])).catch(() => {}); }, []);
  const ids = Object.keys(pick).filter((k) => pick[k]);
  const send = () => run(() => download_post(), null);
  const download_post = async () => {
    const r = await fetch(`${P}/exchange/export`, { method: 'POST', headers: { [UI_HEADER]: token(), 'Content-Type': 'application/json' }, body: JSON.stringify({ images: ids, passphrase: pass, sender }) });
    if (!r.ok) { let m = t('Exporteren lukte niet (fout {status}).', { status: r.status }); try { m = (await r.json()).error || m; } catch { /* generic */ } throw new ApiError(m, 'internal', r.status); }
    saveBlob(await r.blob(), 'uitwisseling.autocan-tune');
  };
  const recv = (mode) => async (file) => {
    if (!file) return;
    const f = new FormData(); f.append('file', file); f.append('passphrase', pass);
    await run(async () => setRes(await api(`${P}/exchange/${mode}`, { method: 'POST', form: f, timeout: 120000 })), mode === 'import' ? t('Pakket geimporteerd (niets toegepast).') : t('Handtekening klopt.'));
  };
  return html`<div class="stack" style="gap:12px">
    <${Note} level="warn" title=${t('Wat de handtekening wel en niet bewijst')}>${t('Het pakket is ondertekend met een gedeelde wachtzin. Dat bewijst dat er niets is gewijzigd en dat de afzender de wachtzin kent, niet wie de afzender is. Spreek de wachtzin los van het bestand af.')}<//>
    <${Field} label=${t('Wachtzin (min. 8 tekens)')}><input class="inp" type="password" value=${pass} onInput=${(e) => setPass(val(e))} autocomplete="off" /><//>
    <${Card} title=${t('Delen')} icon="share">
      ${images.map((i) => html`<label key=${i.id} class="row" style="gap:8px"><input type="checkbox" checked=${!!pick[i.id]} onChange=${(e) => setPick({ ...pick, [i.id]: e.currentTarget.checked })} /> ${i.label || 'Beeld'} <code>${i.id.slice(0, 12)}</code></label>`)}
      <${Field} label=${t('Jouw naam of bedrijf (een bewering)')}><input class="inp" value=${sender} onInput=${(e) => setSender(val(e))} /><//>
      <${AsyncBtn} sm onClick=${send} disabled=${!ids.length || pass.length < 8}>${t('Pakket maken')}<//>
    <//>
    <${Card} title=${t('Ontvangen')} icon="download">
      ${pass.length < 8 && html`<p class="small muted" style="margin:0">${t('Vul eerst de wachtzin in (minstens 8 tekens).')}</p>`}
      <div class="row wrap" style="gap:8px" data-ws-receive>
        <${PickFile} accept=".autocan-tune,.zip" icon="shield" onFile=${(f) => (pass.length < 8 ? toast('warn', t('Vul eerst de wachtzin in.')) : recv('verify')(f))}>${t('Controleren')}<//>
        <${PickFile} accept=".autocan-tune,.zip" icon="download" onFile=${(f) => (pass.length < 8 ? toast('warn', t('Vul eerst de wachtzin in.')) : recv('import')(f))}>${t('Importeren')}<//>
      </div>
      ${res && html`<div class="small"><b>${t('Afzender (bewering):')}</b> ${res.sender_claim || 'onbekend'} · ${res.files.length} bestand(en) · ${res.edits} wijziging(en)${res.images ? ` · ${res.images.length} beeld(en) opgeslagen` : ''}
        ${(res.warnings || []).map((w) => html`<div>${w}</div>`)}</div>`}
    <//>
  </div>`;
}

function Search({ onOpen }) {
  const [q, setQ] = useState('');
  const [hits, setHits] = useState(null);
  useEffect(() => {
    if (q.trim().length < 2) { setHits(null); return undefined; }
    const h = setTimeout(() => get(`${P}/search?q=${encodeURIComponent(q.trim())}`).then((r) => setHits(r.items || [])).catch((e) => toast('error', errText(e))), 250);
    return () => clearTimeout(h);
  }, [q]);
  return html`<div class="stack" style="gap:10px">
    <${Field} label=${t('Zoek in klanten, voertuigen, bestanden en opdrachten')}><input class="inp" value=${q} onInput=${(e) => setQ(val(e))} placeholder=${t('naam, nummerplaat, VIN, id, tekst…')} /><//>
    ${hits && !hits.length && html`<${Empty} title=${t('Niets gevonden')} />`}
    ${(hits || []).map((h, i) => html`<div key=${i} class="row" style="gap:8px"><b>${h.type}</b> ${h.title} <span class="small muted">${h.field}: ${h.snippet}</span>
      ${h.customer_id && html`<${Btn} sm onClick=${() => onOpen(h.customer_id)}>${t('Open')}<//>`}</div>`)}
  </div>`;
}

export default function Workshop() {
  const [tab, setTab] = useState('klanten');
  const [customer, setCustomer] = useState(null);
  const open = (id) => { setCustomer(id); setTab('voertuigen'); };
  const tabs = [['klanten', t('Klanten')], ['voertuigen', t('Voertuigen')], ['uitwisselen', t('Uitwisselen')], ['zoeken', t('Zoeken')]];
  const keys = (e) => {                     // arrow keys move between the tabs (WAI-ARIA tabs pattern)
    const i = tabs.findIndex(([k]) => k === tab);
    const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const next = tabs[(i + d + tabs.length) % tabs.length][0];
    setTab(next);
    setTimeout(() => { const b = document.getElementById(`ws-tab-${next}`); if (b) b.focus(); }, 0);
  };
  return html`<div class="stack" style="gap:12px">
    <div class="row wrap" role="tablist" aria-label=${t('Werkplaats')} style="gap:6px" onKeyDown=${keys}>${tabs.map(([k, l]) => html`<${Btn} key=${k} sm role="tab" id=${`ws-tab-${k}`} controls="ws-panel" selected=${tab === k} onClick=${() => setTab(k)}>${l}<//>`)}</div>
    <div role="tabpanel" id="ws-panel" aria-labelledby=${`ws-tab-${tab}`} class="stack" style="gap:12px">
    ${tab === 'klanten' && html`<${Customers} onOpen=${open} />`}
    ${tab === 'voertuigen' && html`<${Vehicles} customer=${customer} />`}
    ${tab === 'uitwisselen' && html`<${Exchange} />`}
    ${tab === 'zoeken' && html`<${Search} onOpen=${open} />`}
    </div>
  </div>`;
}
export { Workshop };
