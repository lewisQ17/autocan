// The program itself (docs/V9.md): backup of everything, the log on disk, connecting at start, newer version, decoders of others, and
// where scripts may send a message. Each part is a piece of Exporteren or Instellingen, not a screen of its own.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { get, post, put, del, api, attempt, toast, errText, jobs } from '../../api.js';
import { useStore } from '../../store.js';
import { Card, Btn, AsyncBtn, Note, Field, Toggle, Progress, Disclosure, ErrorNote, useConfirm } from '../../ui.js';
import { bytesText, dateTime } from '../../format.js';
import { saveFile, PickFile, copyText } from '../export.js';
import { t, tn } from '../../i18n.js';

const P = '/api/v9/program';
const HOUR = 3600 * 1000;

/** Loads one address and hands back [data, error, reload, set]. A server without it (404) simply shows nothing. */
function useLoad(path) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const load = async () => { try { setData(await get(path)); setErr(null); } catch (e) { if (e.status !== 404) setErr(e); } };
  useEffect(() => { load(); }, []);
  return [data, err, load, setData];
}

// ---------------------------------------------------------------- backup
function LeftOut({ left }) {
  const odd = (left.onleesbaar || []).length;
  return html`<p class="small muted" style="margin:0">${t('Niet in het bestand: wachtwoorden, sleutels en gekoppelde toestellen, en wat je op deze computer toestond, zoals scripts die mogen zenden.')}
    ${odd > 0 ? ` ${tn('{n} bestand was niet leesbaar.', '{n} bestanden waren niet leesbaar.', odd)}` : ''}</p>`;
}

function Restore({ onDone }) {
  const [seen, setSeen] = useState(null);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const look = async (file) => {
    setBusy(true); setSeen(null);
    const r = await attempt(() => api(`${P}/backup/check`, { method: 'POST', form: file, timeout: HOUR }));
    setBusy(false);
    if (r) setSeen(r);
  };
  const place = async () => {
    const r = await attempt(() => post(`${P}/backup/pending`, { id: seen.id, code: code || null }, { timeout: HOUR }));
    if (r) { setSeen(null); setCode(''); onDone(); }
  };
  if (!seen) return html`<${PickFile} accept=".zip" busy=${busy} onFile=${look}>${t('Kies een reservekopie')}<//>`;
  return html`<div class="col" style="gap:10px">
    <${Note} level="ok" title=${t('Het bestand is in orde')}>${tn('{n} bestand, {size}', '{n} bestanden, {size}', seen.files, { size: bytesText(seen.bytes) })}${seen.created ? `, ${t('gemaakt op {when}', { when: dateTime(seen.created) })}` : ''}<//>
    <${LeftOut} left=${seen.left_out} />
    ${seen.signed > 0 && html`<${Field} label=${t('Herstelcode')} help=${t('Alleen nodig op een andere computer. Zonder code kun je de originele bestanden van je motorcomputer en je instellingen wel bekijken, maar zet AutoCAN ze niet in een auto.')}>
      <input class="inp mono" value=${code} placeholder="ABCD-EFGH-JKLM-NPQR" autocomplete="off" spellcheck="false" maxlength="40" onInput=${(e) => setCode(e.currentTarget.value)} /><//>`}
    <div class="row wrap"><${AsyncBtn} kind="primary" icon="check" onClick=${place}>${t('Klaarzetten om terug te zetten')}<//><${Btn} kind="ghost" onClick=${() => setSeen(null)}>${t('Annuleren')}<//></div>
  </div>`;
}

/** On Exporteren: everything in one file, and back. */
export function BackupCard() {
  const [d, err, load] = useLoad(`${P}/backup`);
  const [withRec, setWithRec] = useState(true);
  const [job, setJob] = useState(null);
  const [made, setMade] = useState(null);
  const [ask, dlg] = useConfirm();
  const live = useStore(jobs, (j) => (job ? j[job] : null));
  useEffect(() => {
    if (!live || live.state === 'running') return;
    setJob(null);
    if (live.state !== 'done') return;                  // the app itself already says why a task failed (api.js)
    get(`${P}/backup/code/${live.id}`).then((r) => setMade({ ...live.result, code: r.code })).catch((e) => toast('error', errText(e)));
    load();
  }, [live && live.state]);
  if (err) return html`<${Card} title=${t('Reservekopie')} icon="download"><${ErrorNote} error=${err} onRetry=${load} /><//>`;
  if (!d) return null;
  const make = async () => { setMade(null); const r = await attempt(() => post(`${P}/backup/make`, { recordings: withRec })); if (r) setJob(r.id); };
  const save = (name) => attempt(() => saveFile(`${P}/backup/file/${encodeURIComponent(name)}`, name, undefined, HOUR), t('Bestand opgeslagen.'));
  const remove = async (name) => {
    if (!await ask({ title: t('Reservekopie verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">${t('Het bestand gaat van deze computer af. Wat je al ergens anders bewaarde, blijft bestaan.')}</p>` })) return;
    await attempt(() => del(`${P}/backup/file/${encodeURIComponent(name)}`));
    load();
  };
  const undo = async () => { await attempt(() => del(`${P}/backup/pending`)); load(); };
  const size = withRec ? d.bytes : d.bytes - d.recordings_bytes;
  const back = d.restored;
  return html`<${Card} title=${t('Reservekopie')} icon="download" sub=${t('Alles wat je in AutoCAN maakte in één bestand, en weer terug')} id="reservekopie">
    <div class="col" style="gap:12px">
      ${back && html`<${Note} level=${back.ok ? 'ok' : 'warn'} title=${back.ok ? t('Je reservekopie is teruggezet') : t('Niet alles is teruggezet')}>
        ${back.error || tn('{n} bestand staat terug.', '{n} bestanden staan terug.', back.files || 0)} ${back.before ? t('Wat er eerst stond, zit in {name}.', { name: back.before }) : ''} ${t('Scripts en koppelingen staan uit tot je ze zelf weer aanzet.')}<//>`}
      ${d.pending && html`<${Note} level="warn" title=${t('Er staat een reservekopie klaar')}>${t('Sluit AutoCAN en start het opnieuw: dan wordt ze teruggezet. Wat er nu staat, wordt eerst zelf bewaard.')}
        ${(d.pending.clash || []).length > 0 ? ` ${t('Je klanten en facturen op deze computer blijven zoals ze zijn: {nos} staat hier al met een andere inhoud.', { nos: d.pending.clash.join(', ') })}` : ''}
        ${d.pending.needs_code > 0 ? ` ${t('Zonder herstelcode zet AutoCAN de originele bestanden van je motorcomputer niet in een auto.')}` : ''}
        <div style="margin-top:8px"><${AsyncBtn} sm onClick=${undo}>${t('Toch niet terugzetten')}<//></div><//>`}
      ${d.recordings_bytes > 20e6 && html`<${Toggle} checked=${withRec} onChange=${setWithRec} title=${t('Opnames meenemen')} sub=${t('Opnames van CAN-verkeer: {size}', { size: bytesText(d.recordings_bytes) })} />`}
      <div class="row wrap"><${Btn} icon="download" busy=${!!job} onClick=${make}>${t('Maak een reservekopie')}<//><span class="small muted">${t('ongeveer {size} aan gegevens', { size: bytesText(size) })}</span></div>
      ${live && live.state === 'running' && html`<${Progress} value=${live.progress} />`}
      ${made && html`<${Note} level="ok" title=${t('De reservekopie is klaar')}><div class="col" style="gap:8px">
        ${made.signed > 0 && html`<span>${t('Herstelcode:')} <b class="mono">${made.code}</b> <${Btn} sm kind="ghost" icon="doc" label=${t('Kopieer de herstelcode')} onClick=${() => copyText(made.code)} /></span>
          <span class="small">${t('Schrijf die code op en bewaar ze apart: ze staat niet in het bestand en je ziet ze maar één keer. Je hebt ze nodig om op een andere computer de originele bestanden van je motorcomputer weer te kunnen gebruiken.')}</span>`}
        <${LeftOut} left=${made.left_out} />
        <div><${AsyncBtn} kind="primary" icon="download" onClick=${() => save(made.name)}>${t('Opslaan op een andere plek')}<//></div></div><//>`}
      ${d.items.length > 0 && html`<${Disclosure} summary=${html`<span class="small">${tn('{n} reservekopie op deze computer', '{n} reservekopieën op deze computer', d.items.length)}</span>`}>
        <div class="list">${d.items.map((i) => html`<div class="li" key=${i.name} style="padding-left:0;padding-right:0"><span class="grow col" style="gap:1px;min-width:0"><span class="t">${dateTime(i.created)}</span>
          <span class="s">${bytesText(i.bytes)}${i.auto ? ` · ${t('vanzelf gemaakt voor het terugzetten')}` : ''}</span></span>
          <${AsyncBtn} sm kind="ghost" icon="download" label=${t('Opslaan op een andere plek')} title=${t('Opslaan op een andere plek')} onClick=${() => save(i.name)} /><${Btn} sm kind="ghost" icon="trash" label=${t('Verwijder')} title=${t('Verwijder')} onClick=${() => remove(i.name)} /></div>`)}</div><//>`}
      <${Disclosure} summary=${html`<span class="small">${t('Terugzetten uit een reservekopie')}</span>`}><${Restore} onDone=${load} /><//>
    </div>${dlg}<//>`;
}

// ---------------------------------------------------------------- settings: connecting, log, version
export function ConnectAtStart() {
  const [d, , , setD] = useLoad(`${P}/connect`);
  if (!d) return null;
  const set = async (auto) => { const r = await attempt(() => put(`${P}/connect`, { auto })); if (r) setD(r); };
  const last = d.last && (d.last.address || d.last.kind);
  return html`<${Toggle} checked=${d.auto} disabled=${!last && !d.auto} onChange=${set} title=${t('Bij het starten meteen verbinden')}
    sub=${last ? t('Met de laatste adapter: {name}. AutoCAN blijft proberen tot die er is.', { name: last }) : t('Verbind eerst één keer; daarna kan AutoCAN die adapter onthouden.')} />`;
}

export function LogTools() {
  const [d] = useLoad(`${P}/log`);
  const save = () => attempt(() => saveFile(`${P}/log/file`, 'autocan-logboek.txt'), t('Bestand opgeslagen.'));
  const u = d && d.unclean;
  return html`<div class="col" style="gap:10px;margin-bottom:10px">
    ${u && html`<${Note} level="warn" title=${t('AutoCAN stopte de vorige keer onverwacht')}>
      <p style="margin:0">${t('Sla het logboek op en voeg het bij een melding, dan kan iemand het nakijken.')}</p>
      ${u.lines.length > 0 && html`<${Disclosure} summary=${html`<span class="small">${t('De laatste fouten')}</span>`}><div class="mono tiny" style="white-space:pre-wrap;overflow-wrap:anywhere">${u.lines.join('\n')}</div><//>`}<//>`}
    <div class="row wrap"><${AsyncBtn} sm icon="download" onClick=${save}>${t('Logboek opslaan')}<//><span class="small muted">${t('Chassisnummers en serienummers zijn eruit gehaald.')}</span></div>
  </div>`;
}

export function UpdateCheck() {
  const [d, , , setD] = useLoad(`${P}/update`);
  if (!d) return null;
  const check = async () => { const r = await attempt(() => post(`${P}/update/check`, {}, { timeout: 30000 })); if (r) setD(r); };
  const auto = async (on) => { const r = await attempt(() => put(`${P}/update`, { auto: on })); if (r) setD(r); };
  return html`<div class="col" style="gap:8px;margin-bottom:10px">
    ${d.newer ? html`<${Note} level="info" title=${t('Versie {v} is er', { v: d.latest })}><a href=${d.url} target="_blank" rel="noopener noreferrer">${t('Bekijk wat er nieuw is en haal ze op')}</a><//>`
      : d.checked && html`<p class="small muted" style="margin:0">${t('Je hebt de nieuwste versie. Nagekeken op {when}.', { when: dateTime(d.checked) })}</p>`}
    <div class="row wrap"><${AsyncBtn} sm icon="refresh" onClick=${check}>${t('Kijk of er een nieuwere versie is')}<//><span class="small muted">${t('Vraagt alleen de lijst met versies op; over jou of je auto gaat niets mee.')}</span></div>
    <${Toggle} checked=${d.auto} onChange=${auto} title=${t('Elke dag zelf nakijken')} sub=${t('Staat uit tot jij het aanzet. AutoCAN werkt zichzelf nooit bij.')} />
  </div>`;
}

// ---------------------------------------------------------------- settings: messages of scripts
const KIND = () => ({ tekst: t('Pushdienst (platte tekst)'), json: t('Eigen webadres (JSON)'), mqtt: t('Via MQTT hierboven') });

function NewReceiver({ onSaved }) {
  const [f, setF] = useState({ name: '', kind: 'tekst', url: '', token: '' });
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const save = async () => {
    const r = await attempt(() => put(`${P}/notify`, { name: f.name, kind: f.kind, url: f.url, ...(f.token ? { token: f.token } : {}) }), t('Ontvanger bewaard.'));
    if (r) { onSaved(r); setF({ name: '', kind: 'tekst', url: '', token: '' }); }
  };
  return html`<div class="form-grid">
    <${Field} label=${t('Naam')}><input class="inp" value=${f.name} placeholder=${t('telefoon')} maxlength="40" onInput=${set('name')} /><//>
    <${Field} label=${t('Hoe')}><select class="inp" value=${f.kind} onChange=${set('kind')}>${Object.entries(KIND()).map(([k, v]) => html`<option value=${k}>${v}</option>`)}</select><//>
    ${f.kind !== 'mqtt' && html`<${Field} label=${t('Webadres')}><input class="inp mono" value=${f.url} placeholder="https://..." spellcheck="false" onInput=${set('url')} /><//>
      <${Field} label=${t('Token')} help=${t('Alleen invullen als jouw server dat vraagt.')}><input class="inp" type="password" autocomplete="new-password" value=${f.token} onInput=${set('token')} /><//>`}
    <div class="span2"><${AsyncBtn} sm icon="check" disabled=${!f.name.trim() || (f.kind !== 'mqtt' && !f.url.trim())} onClick=${save}>${t('Voeg toe')}<//></div>
  </div>`;
}

/** In the card Koppelingen: who may get a message of a script. */
export function Receivers() {
  const [d, , , setD] = useLoad(`${P}/notify`);
  if (!d) return null;
  const change = async (x, patch) => { const r = await attempt(() => put(`${P}/notify`, { name: x.name, kind: x.kind, url: x.url, enabled: x.enabled, ...patch })); if (r) setD(r); };
  const drop = async (x) => { const r = await attempt(() => del(`${P}/notify/${encodeURIComponent(x.name)}`)); if (r) setD(r); };
  const test = async (x) => { const r = await attempt(() => post(`${P}/notify/test`, { name: x.name }, { timeout: 30000 })); if (r) toast(r.ok ? 'ok' : 'warn', r.message_nl); };
  const first = (d.targets.find((x) => x.enabled) || {}).name || t('telefoon');
  return html`<${Disclosure} summary=${html`<span>${t('Meldingen van scripts')}${d.targets.length ? html` <span class="small muted">${d.targets.length}</span>` : ''}</span>`}>
    <div class="col" style="gap:10px">
      <p class="small muted" style="margin:0">${t('Een script stuurt zo een bericht:')} <span class="mono">melding "Motor te heet" naar "${first}"</span>. ${t('Alleen naar wie je hier toevoegt. De tekst van de melding gaat mee, geen chassisnummer.')}</p>
      ${d.targets.map((x) => html`<div key=${x.name} class="col" style="gap:4px">
        <div class="row wrap"><div class="grow"><${Toggle} checked=${x.enabled} onChange=${(enabled) => change(x, { enabled })} title=${x.name} sub=${x.kind === 'mqtt' ? KIND().mqtt : x.url} /></div>
          <${AsyncBtn} sm icon="send" onClick=${() => test(x)}>${t('Test')}<//><${AsyncBtn} sm kind="ghost" icon="trash" label=${t('Verwijder {name}', { name: x.name })} title=${t('Verwijder')} onClick=${() => drop(x)} /></div>
        ${x.last_error_nl && html`<span class="small c-warn">${x.last_error_nl}</span>`}</div>`)}
      <${NewReceiver} onSaved=${setD} />
    </div><//>`;
}

/** Under the MQTT fields: may a message from outside start something in a script? */
export function OutsideHint() {
  const [d] = useLoad(`${P}/notify`);
  if (!d) return null;
  return html`<p class="small muted" style="margin:0;overflow-wrap:anywhere">${t('Stuur een bericht naar')} <span class="mono">${d.outside.topic}${d.outside.names[0] || 'starten'}</span>. ${t('Een script met deze regel reageert erop:')} <span class="mono">bij signaal van buiten "${d.outside.names[0] || 'starten'}"</span></p>`;
}

// ---------------------------------------------------------------- settings (Expert): decoders of others
export function PluginsCard() {
  const [d, err, load, setD] = useLoad(`${P}/plugins`);
  const [ask, dlg] = useConfirm();
  const timer = useRef(null);
  const anyOn = d && d.items.some((i) => i.on);
  useEffect(() => { if (!anyOn) return undefined; timer.current = setInterval(load, 4000); return () => clearInterval(timer.current); }, [anyOn]);
  if (err) return html`<${Card} title=${t('Onderdelen van anderen')} icon="layers"><${ErrorNote} error=${err} onRetry=${load} /><//>`;
  if (!d) return null;
  const add = async (file) => { const r = await attempt(() => api(`${P}/plugins?name=${encodeURIComponent(file.name)}`, { method: 'POST', form: file })); if (r) setD(r); };
  const on = async (i) => {
    const ok = await ask({ title: t('{name} gebruiken?', { name: i.file }), danger: true, confirmText: t('Ik vertrouw dit bestand'), body: html`
      <p style="margin:0 0 8px">${t('Dit is een programma van iemand anders. AutoCAN geeft het alleen kopieën van berichten en waarden, en geen weg naar de auto. Toch draait het met dezelfde rechten als AutoCAN op je computer. Zet het alleen aan als je de maker vertrouwt.')}</p>
      <p class="small" style="margin:0 0 8px">${i.imports.length ? t('Het gebruikt: {list}.', { list: i.imports.join(', ') }) : t('Het gebruikt geen andere onderdelen van Python.')}</p>
      <p class="tiny mono" style="margin:0;overflow-wrap:anywhere">sha256 ${i.sha256}</p>` });
    if (!ok) return;
    const r = await attempt(() => post(`${P}/plugins/approve`, { file: i.file, sha256: i.sha256 }));
    if (r) setD(r); else load();
  };
  const off = async (i) => { const r = await attempt(() => post(`${P}/plugins/off`, { file: i.file })); if (r) setD(r); };
  const remove = async (i) => { const r = await attempt(() => del(`${P}/plugins/${encodeURIComponent(i.file)}`)); if (r) setD(r); };
  return html`<${Card} title=${t('Onderdelen van anderen')} icon="layers" sub=${t('Kleine programma\'s die berichten van een ander merk of voertuig leren lezen')}>
    <div class="col" style="gap:12px">
      ${d.items.map((i) => html`<div key=${i.file} class="col" style="gap:4px">
        <div class="row"><div class="grow"><${Toggle} checked=${i.on} disabled=${!i.sha256 || !!i.problem} onChange=${(v) => (v ? on(i) : off(i))} title=${i.file} sub=${i.doc || t('De maker schreef er geen uitleg bij.')} /></div>
          <${AsyncBtn} sm kind="ghost" icon="trash" label=${t('Verwijder {name}', { name: i.file })} title=${t('Verwijder')} onClick=${() => remove(i)} /></div>
        ${i.problem && html`<span class="small c-crit">${i.problem}</span>`}
        ${i.changed && html`<span class="small c-warn">${t('Dit bestand is veranderd sinds je het goedkeurde en staat daarom uit.')}</span>`}
        ${i.run && (i.run.problem ? html`<span class="small c-warn">${i.run.problem}</span>`
          : html`<span class="small muted">${i.run.values.length ? t('Geeft nu: {list}', { list: i.run.values.slice(0, 8).join(', ') }) : t('Loopt, maar gaf nog geen waarde.')}</span>`)}</div>`)}
      ${!d.items.length && html`<p class="small muted" style="margin:0">${t('Er staat nog niets. Een bestand dat je toevoegt, doet niets tot je het zelf aanzet.')}</p>`}
      <div class="row wrap"><${PickFile} accept=".py" onFile=${add}>${t('Bestand toevoegen')}<//></div>
    </div>${dlg}<//>`;
}
