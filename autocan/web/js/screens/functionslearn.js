// Functies > "Leer wat een instelling doet": two read-outs of the instellingenblok (proxi), one setting changed in between -> which bytes and bits
// changed -> name it -> keep it as a learned recipe. A recipe only DESCRIBES bytes: it never writes to the car (backend: functions/learn.py).
// Sharing: export your recipes as a file, import someone else's (always marked "niet geverifieerd").
import { html, useState, useEffect } from '../lib.js';
import { get, post, del, api, toast, errText, vehicle, appState } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Note, Field, Empty, ErrorNote, Disclosure, useConfirm, useJob, JobCard } from '../ui.js';
import { useExpert } from '../widgets.js';
import { saveBlob } from '../widgets.js';
import { PickFile, listOf } from './export.js';
import { NAMES } from '../names.js';
import { useHashParam } from '../nav.js';
import { useStore } from '../store.js';
import { CriticalDialog } from './v7/common.js';
import { t, tn } from '../i18n.js';

const bitsText = (l) => (l && l.length ? l.join(', ') : '—');
const byteLabel = (c) => (c.byte_no != null ? String(c.byte_no) : `${c.byte_no_als_0} of ${c.byte_no_als_1}`);

function ChangeTable({ changes, expert, picked, onToggle, hasBase }) {
  return html`<div style="overflow-x:auto"><table class="tbl small fn-learn-diff" data-learn-diff>
    <thead><tr>${onToggle && html`<th><span class="sr">${t('Meenemen')}</span></th>`}<th>Byte${hasBase ? '' : t(' (vanaf 0 of 1)')}</th><th>${t('Voor')}</th><th>${t('Na')}</th>${expert && html`<th>${t('Bits aan')}</th><th>${t('Bits uit')}</th>`}</tr></thead>
    <tbody>${changes.map((c) => html`<tr key=${c.index0}>
      ${onToggle && html`<td><input type="checkbox" checked=${picked.includes(c.index0)} onChange=${() => onToggle(c.index0)} aria-label=${t('Byte {byteLabel} meenemen', { byteLabel: byteLabel(c) })} /></td>`}
      <td class="num">${byteLabel(c)}</td><td class="mono">${c.before}${expert && html` <span class="faint tiny">${c.before_bits}</span>`}</td><td class="mono">${c.after}${expert && html` <span class="faint tiny">${c.after_bits}</span>`}</td>
      ${expert && html`<td class="num">${bitsText(c.bits_set)}</td><td class="num">${bitsText(c.bits_cleared)}</td>`}</tr>`)}</tbody></table></div>`;
}

const didText = (d) => `0x${Number(d).toString(16).toUpperCase().padStart(4, '0')}`;

/** Put a learned setting on or back in this car: look first, show what would change, then the same confirmation as every own write. */
function Use({ r }) {
  const [st, setSt] = useState(null);
  const [plan, setPlan] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const run = async (fn) => { setBusy(true); setMsg(null); try { await fn(); } catch (e) { setMsg({ level: 'warn', text: errText(e) }); } finally { setBusy(false); } };
  const url = `/api/functions/learned/${encodeURIComponent(r.id)}`;
  const look = () => run(async () => setSt(await post(`${url}/state`, {}, { timeout: 20000 })));
  const want = (w) => run(async () => setPlan(await post(`${url}/plan`, { want: w }, { timeout: 20000 })));
  const write = (name) => run(async () => {
    try {
      const res = await post('/api/coding/critical/apply', { plan_id: plan.plan_id, confirm: true, critical_confirm: name }, { timeout: 60000 });
      setMsg(res.ok ? { level: 'ok', text: t('Geschreven en teruggelezen. Het staat nu zo in de auto.') } : { level: 'warn', text: res.explain || t('Dat lukte niet.') });
    } finally { setPlan(null); }
    setSt(await post(`${url}/state`, {}, { timeout: 20000 }));
  });
  return html`<div class="col" style="gap:6px;margin-top:4px" data-learn-use>
    <div class="row wrap" style="gap:8px;align-items:center"><${Btn} sm icon="search" disabled=${busy} onClick=${look}>${t('Kijk hoe het nu staat')}<//>
      ${st && st.state !== 'anders' && html`<${Btn} sm kind="primary" disabled=${busy} onClick=${() => want(st.state === 'na' ? 'voor' : 'na')}>${st.state === 'na' ? t('Zet terug…') : t('Pas toe…')}<//>`}</div>
    ${st && html`<span class="small" role="status">${st.state_nl}</span>`}
    ${msg && html`<${Note} level=${msg.level}>${msg.text}<//>`}
    <${CriticalDialog} open=${!!plan} own=${true} module=${plan ? plan.critical.module_nl : ''} busy=${busy} onCancel=${() => setPlan(null)} onConfirm=${write}
      what_nl=${plan ? `${t('Je verandert:')} ${r.name}.${r.provenance === 'zelf geleerd' ? '' : ` ${(plan.warnings || [])[0] || ''}`}` : ''} />
  </div>`;
}

function Saved({ recipes, onChanged }) {
  const [ask, dlg] = useConfirm();
  const remove = async (r) => {
    const ok = await ask({ title: t('Dit recept verwijderen?'), level: 'warn', danger: true, confirmText: t('Ja, verwijderen'), body: html`<p style="margin:0">"${r.name}" ${t('verdwijnt uit je lijst. Er verandert niets in je auto')}.</p>` });
    if (!ok) return;
    try { await del(`/api/functions/learned/${encodeURIComponent(r.id)}`); toast('ok', t('Recept verwijderd.')); onChanged(); } catch (e) { toast('error', errText(e)); }
  };
  return html`<div class="list" data-learn-list>${recipes.map((r) => {
    const car = [r.car && r.car.make, r.car && r.car.model, r.car && r.car.year].filter(Boolean).join(' ');
    const mine = r.provenance === 'zelf geleerd';
    return html`<div class="li" key=${r.id} style="align-items:flex-start;padding-left:0;padding-right:0">
      <span class="col grow" style="gap:2px"><span class="t">${r.name}</span>
        <span class="s">${(r.changes || []).length} ${(r.changes || []).length === 1 ? 'byte' : 'bytes'}${car ? ` · ${car}` : ''}${r.learned_at ? ` · ${r.learned_at}` : ''}</span>
        <span class="s">${(r.changes || []).map((c) => t('byte {v}: {before} → {after}', { v: c.byte_no != null ? c.byte_no : `${c.byte_no_als_0} of ${c.byte_no_als_1}`, before: c.before, after: c.after })).join(' · ')}</span>
        ${r.where && html`<span class="s">${t('In {module}, nummer {nummer}', { module: r.where.module || '?', nummer: didText(r.where.did) })}</span>`}
        ${r.note && html`<span class="small">${r.note}</span>`}
        ${r.warning_nl && html`<span class="small" style="color:var(--warn)">${r.warning_nl}</span>`}
        ${r.can_apply === 'ja' && html`<${Use} r=${r} />`}
        ${mine && html`<a class="small" href=${`#bijdragen?soort=part&naam=${encodeURIComponent(r.name)}`}>${t('Deel dit')}</a>`}</span>
      <${Status} level=${mine ? 'ok' : 'warn'} icon=${mine ? 'checkCircle' : 'info'}>${mine ? t('Zelf geleerd') : t('Niet geverifieerd')}<//>
      <${Btn} sm kind="ghost" icon="trash" title=${t('Verwijderen')} onClick=${() => remove(r)} />
    </div>`; })}${dlg}</div>`;
}

/** Read the two values from the car itself: one number you know, or everything a module tells. */
function FromCar({ onPair, where, setWhere, name }) {
  const veh = useStore(vehicle);
  const st = useStore(appState);
  const connected = !!(st && st.conn && st.conn.state === 'connected');
  const mods = ((veh && veh.ecus) || []).filter((e) => e.key);
  const [ecu, setEcu] = useState('');
  const [did, setDid] = useState('');
  const [all, setAll] = useState(true);
  const [how, setHow] = useState('snel');
  const [first, setFirst] = useState(null);          // {hex} of one number, or {n} numbers remembered
  const [found, setFound] = useState(null);
  const [jobId, setJobId] = useState(null);
  const [step, setStep] = useState(null);
  const [err, setErr] = useState(null);
  const job = useJob(jobId);
  const number = parseInt(did.replace(/^0x/i, ''), 16);
  const hunt = (body) => post('/api/functions/learned/hunt', { ecu, ...body }, { timeout: 20000 });
  const reset = () => { setFirst(null); setFound(null); setErr(null); onPair(null, null); setWhere(null); };
  const vin = veh && veh.vin;
  useEffect(() => { setEcu(''); setFirst(null); setFound(null); }, [vin]);          // another car: what was read before says nothing any more
  const safe = async (fn) => { setErr(null); try { await fn(); } catch (e) { setErr(e); } };
  const readOne = async () => (await post('/api/coding/read', { ecu, did: number }, { timeout: 20000 })).hex;
  const before = () => safe(async () => { reset(); if (all) { setStep('before'); setJobId((await hunt({ step: 'before', how })).id); } else setFirst({ hex: await readOne() }); });
  const after = () => safe(async () => {
    if (all) { setStep('after'); setJobId((await hunt({ step: 'after' })).id); return; }
    const hex = await readOne(); onPair(first.hex, hex); setWhere({ ecu, did: number });
  });
  useEffect(() => {
    if (!job || !['done', 'error', 'cancelled'].includes(job.state) || !step) return;
    const s = step; setStep(null);
    if (job.state !== 'done') return;
    if (s === 'before') safe(async () => { const r = await hunt({ step: 'keep' }); if (r.before) setFirst({ n: r.before }); else setErr(new Error(t('Deze computer gaf in dit bereik niets terug. Probeer "alles", of een andere computer.'))); });
    else setFound(job.result || { changed: [] });
  }, [job && job.state]);
  if (!connected || !mods.length) return html`<${Note} level="info">${connected ? t('Scan je auto eerst volledig. Daarna kies je hier een computer.') : t('Verbind eerst met je auto. Zonder auto kun je twee uitlezingen plakken.')}<//>`;
  const busy = !!step;
  return html`<div class="col" style="gap:10px" data-learn-car>
    <div class="form-grid">
      <${Field} label=${t('In welke computer?')}><select class="inp" value=${ecu} disabled=${busy} onChange=${(e) => { setEcu(e.currentTarget.value); reset(); }}><option value="">${t('Kies…')}</option>${mods.map((m) => html`<option key=${m.key} value=${m.key}>${m.name || m.key}</option>`)}</select><//>
      <${Field} label=${t('Weet je het nummer?')}><select class="inp" value=${all ? how : 'een'} disabled=${busy} onChange=${(e) => { const v = e.currentTarget.value; setAll(v !== 'een'); if (v !== 'een') setHow(v); reset(); }}>
        <option value="snel">${t('Nee, zoek snel (enkele minuten)')}</option><option value="alles">${t('Nee, zoek alles (kan een uur duren)')}</option><option value="een">${t('Ja, ik typ het')}</option></select><//>
      ${!all && html`<${Field} label=${t('Nummer (DID)')}><input class="inp mono" value=${did} maxlength="6" placeholder="0x0600" onInput=${(e) => { setDid(e.currentTarget.value); reset(); }} /><//>`}</div>
    <ol class="small" style="margin:0;padding-left:18px"><li>${t('Lees uit zoals het nu is.')}</li><li>${t('Verander één ding in de auto: in het menu, of laat een garage het doen.')}</li><li>${t('Lees opnieuw uit. AutoCAN toont wat er anders is.')}</li></ol>
    <div class="row wrap" style="gap:8px"><${AsyncBtn} kind=${first ? 'ghost' : 'primary'} disabled=${!ecu || busy || (!all && !(number > 0))} onClick=${before}>${t('1. Lees uit')}<//>
      <${AsyncBtn} kind=${first ? 'primary' : 'ghost'} disabled=${!first || busy} onClick=${after}>${t('2. Ik heb het veranderd, lees opnieuw')}<//></div>
    ${busy && job && html`<${JobCard} job=${job} title=${step === 'after' ? t('Opnieuw lezen') : t('Uitlezen')} />`}
    ${first && !found && !busy && html`<p class="small" role="status" style="margin:0">${first.n ? tn('{n} nummer onthouden. Verander nu één ding in de auto.', '{n} nummers onthouden. Verander nu één ding in de auto.', first.n) : t('Onthouden. Verander nu één ding in de auto.')}</p>`}
    ${err && html`<${ErrorNote} title=${t('Dat lukte niet')} error=${err} />`}
    ${found && (found.changed.length === 0 ? html`<${Note} level="warn" title=${t('Niets veranderd')}>${t('In deze computer is niets anders geworden. Misschien zit de instelling in een andere computer.')}<//>`
      : html`<div class="col" style="gap:6px"><b class="small">${tn('{n} nummer is anders geworden', '{n} nummers zijn anders geworden', found.changed.length)}</b>
        ${found.changed.map((c) => html`<div class="row" style="gap:10px" key=${c.did}><span class="mono grow small" style="overflow-wrap:anywhere">${didText(c.did)}: ${c.before} → ${c.after}</span>
          <${Btn} sm disabled=${!c.same_length} onClick=${() => { onPair(c.before, c.after); setWhere({ ecu, did: c.did }); }}>${where && where.did === c.did ? t('Gekozen') : t('Kies')}<//></div>`)}</div>`)}
  </div>`;
}

export function LearnCard({ car }) {
  const expert = useExpert();
  const [before, setBefore] = useState('');
  const [after, setAfter] = useState('');
  const [base, setBase] = useState('');
  const [paste, setPaste] = useState(false);
  const [where, setWhere] = useState(null);           // {ecu, did} when the values came out of the car
  const [diff, setDiff] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState([]);
  const [name, setName] = useState('');
  const want = useHashParam('leer');                 // #functions?leer=<name>: from a function nobody can switch yet
  useEffect(() => {
    if (!want) return;
    if (want !== '1') setName(want.slice(0, 120));
    const el = document.querySelector('[data-learn]');
    if (el) el.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }, [want]);
  const [note, setNote] = useState('');
  const [recipes, setRecipes] = useState(null);
  const [listErr, setListErr] = useState(null);
  const load = async () => { try { const r = await get('/api/functions/learned'); setRecipes(listOf(r)); setListErr(null); } catch (e) { setListErr(e); } };
  useEffect(() => { load(); }, []);
  const baseArg = base === '' ? {} : { index_base: Number(base) };
  const compare = async () => {
    setBusy(true); setErr(null); setDiff(null);
    try { const r = await post('/api/functions/learned/diff', { before: before.trim(), after: after.trim(), ...(where ? { where } : {}), ...baseArg }, { timeout: 20000 }); setDiff(r); setPicked((r.changes || []).map((c) => c.index0)); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const pair = (b, a) => { setBefore(b || ''); setAfter(a || ''); setDiff(null); setErr(null); };
  useEffect(() => { if (where && before && after) compare(); }, [where, before, after]);
  const changes = (diff && diff.changes) || [];
  const hasBase = !!(diff && diff.index_base && diff.index_base.base != null);
  const toggle = (i) => setPicked((p) => (p.includes(i) ? p.filter((x) => x !== i) : [...p, i]));
  const save = async () => {
    setBusy(true);
    try {
      const body = { before: before.trim(), after: after.trim(), name: name.trim(), note: note.trim(), ...(where ? { where } : {}), ...baseArg, ...(picked.length !== changes.length ? { indexes: picked } : {}),
        ...(car && typeof car === 'object' ? { make: car.make, model: car.model, year: typeof car.year === 'number' ? car.year : undefined } : {}) };
      const r = await post('/api/functions/learned', body);
      toast('ok', (r && r.message_nl) || t('Opgeslagen.'));
      setBefore(''); setAfter(''); setDiff(null); setName(''); setNote(''); setPicked([]); setWhere(null); await load();
    } catch (e) { toast('error', errText(e)); } finally { setBusy(false); }
  };
  const exportAll = async () => {
    try { const r = await get('/api/functions/learned/export'); saveBlob(new Blob([JSON.stringify(r, null, 2)], { type: 'application/json' }), 'autocan-geleerde-recepten.json'); }
    catch (e) { toast('error', errText(e)); }
  };
  const importFile = async (file) => {
    const form = new FormData(); form.append('file', file);
    try { const r = await api('/api/functions/learned/import', { method: 'POST', form, timeout: 30000 }); toast('ok', (r && r.summary_nl) || t('Ingelezen.')); await load(); } catch (e) { toast('error', errText(e)); }
  };
  const nSaved = (recipes || []).length;
  return html`<${Card} title=${t('{geleerdRecept}: leer wat een instelling doet', { geleerdRecept: NAMES.geleerdRecept })} icon="bulb" sub=${t('Twee uitlezingen, één instelling ertussen veranderd')} id="fn-learn">
    <div class="col" style="gap:12px" data-learn>
      <p class="small muted" style="margin:0">${t('Werkt bij elk merk. AutoCAN kijkt wat er in de auto verandert als jij één instelling verandert. Daarna kun je ze een naam geven, aan- of terugzetten en delen.')}</p>
      <div class="row wrap" style="gap:8px"><${Btn} sm kind=${paste ? 'ghost' : 'primary'} onClick=${() => { setPaste(false); pair('', ''); setWhere(null); }}>${t('Uit de auto lezen')}<//><${Btn} sm kind=${paste ? 'primary' : 'ghost'} onClick=${() => { setPaste(true); pair('', ''); setWhere(null); }}>${t('Zelf twee uitlezingen plakken')}<//></div>
      ${!paste && html`<${FromCar} onPair=${pair} where=${where} setWhere=${setWhere} />`}
      ${paste && html`<div class="col" style="gap:12px">
      <div class="tn-cols">
        <${Field} label=${t('1. Uitlezing van voor')}><textarea class="inp mono" rows="3" value=${before} spellcheck="false" placeholder=${t('Bv. 4F 55 54 50 55 54 …')} onInput=${(e) => { setBefore(e.currentTarget.value); setDiff(null); }} aria-label=${t('Uitlezing van voor de wijziging')}></textarea><//>
        <${Field} label=${t('2. Uitlezing van na')}><textarea class="inp mono" rows="3" value=${after} spellcheck="false" placeholder=${t('Dezelfde lengte als de eerste')} onInput=${(e) => { setAfter(e.currentTarget.value); setDiff(null); }} aria-label=${t('Uitlezing van na de wijziging')}></textarea><//>
      </div>
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        ${expert && html`<${Field} label=${t('Bytes tellen vanaf')} help=${t('Automatisch alleen als de uitlezing het bewijst.')}><select class="inp" style="max-width:200px" value=${base} onChange=${(e) => { setBase(e.currentTarget.value); setDiff(null); }}><option value="">${t('Automatisch')}</option><option value="0">0</option><option value="1">1</option></select><//>`}
        <${AsyncBtn} kind="primary" icon="search" busy=${busy} disabled=${!before.trim() || !after.trim()} onClick=${compare}>${t('Vergelijk')}<//>
      </div>
      </div>`}
      ${err && html`<${ErrorNote} title=${t('Vergelijken lukte niet')} error=${err} />`}
      ${diff && html`<div class="col" style="gap:10px">
        <${Note} level=${diff.identical ? 'warn' : hasBase ? 'ok' : 'info'} title=${diff.identical ? t('Niets veranderd') : t('{length} {v} veranderd', { length: changes.length, v: changes.length === 1 ? 'byte' : 'bytes' })}>${diff.summary_nl}<//>
        ${(diff.warnings || []).map((w, i) => html`<${Note} key=${i} level="warn">${w}<//>`)}
        ${changes.length > 0 && html`<${ChangeTable} changes=${changes} expert=${expert} picked=${picked} hasBase=${hasBase} onToggle=${changes.length > 1 ? toggle : null} />`}
        ${expert && html`<p class="small muted mono" style="margin:0">${diff.length} ${t('bytes · voor')} ${String(diff.before_sha256 || '').slice(0, 12)} · ${t('na')} ${String(diff.after_sha256 || '').slice(0, 12)}</p>`}
        ${changes.length > 0 && html`<div class="col" style="gap:10px">
          <${Field} label=${t('3. Wat veranderde je?')} help=${t('Bijvoorbeeld: Achterruitverwarming nazorg aan.')}><input class="inp" value=${name} onInput=${(e) => setName(e.currentTarget.value)} placeholder=${t('Naam van de instelling')} aria-label=${t('Naam van de wijziging')} /><//>
          <${Field} label=${t('Notitie (mag leeg)')}><input class="inp" value=${note} onInput=${(e) => setNote(e.currentTarget.value)} placeholder=${t('Wat je veranderde, en waar')} aria-label=${t('Notitie')} /><//>
          <div><${AsyncBtn} kind="primary" icon="check" busy=${busy} disabled=${name.trim().length < 3 || !picked.length} onClick=${save}>${t('Bewaar als recept')}<//></div>
          <p class="small muted" style="margin:0">${t('Of deze byte iets met veiligheid te maken heeft, weten we niet. Een recept beschrijft alleen wat je zag; wijzigen blijft de gewone stap met een backup en jouw bevestiging.')}</p></div>`}
      </div>`}
      <div class="sec-h" style="margin:4px 0 0">${t('Wat je geleerd hebt')}</div>
      ${listErr && html`<${ErrorNote} title=${t('Recepten laden lukte niet')} error=${listErr} onRetry=${load} />`}
      ${recipes && !nSaved && html`<${Empty} icon="bulb" title=${t('Nog niets geleerd')}>${t('Na je eerste vergelijking staat je recept hier.')}<//>`}
      ${nSaved > 0 && html`<${Saved} recipes=${recipes} onChanged=${load} />`}
      <${Disclosure} summary=${html`<span class="small">${t('Delen met iemand anders')}</span>`}>
        <div class="col" style="gap:8px">
          <p class="small" style="margin:0"><a href="#bijdragen?soort=part">${t('Deel het met iedereen')}</a></p>
          <p class="small muted" style="margin:0">${t('Exporteer je recepten als bestand, of lees een bestand van iemand anders in. Wat je inleest staat als "niet geverifieerd": het is een aanwijzing, geen feit. Je eigen chassisnummer zit nooit in een export.')}</p>
          <div class="row wrap"><${AsyncBtn} sm icon="download" disabled=${!nSaved} onClick=${exportAll}>${t('Exporteer mijn recepten')}<//><${PickFile} accept=".json,application/json" onFile=${importFile}>${t('Bestand inlezen')}<//></div>
        </div>
      <//>
    </div>
  <//>`;
}
