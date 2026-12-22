// Functies > "Leer wat een instelling doet": two read-outs of the instellingenblok (proxi), one setting changed in between -> which bytes and bits
// changed -> name it -> keep it as a learned recipe. A recipe only DESCRIBES bytes: it never writes to the car (backend: functions/learn.py).
// Sharing: export your recipes as a file, import someone else's (always marked "niet geverifieerd").
import { html, useState, useEffect } from '../lib.js';
import { get, post, del, api, toast, errText } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Note, Field, Empty, ErrorNote, Disclosure, useConfirm } from '../ui.js';
import { useExpert } from '../widgets.js';
import { saveBlob } from '../widgets.js';
import { PickFile, listOf } from './export.js';
import { NAMES } from '../names.js';
import { t } from '../i18n.js';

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
        ${r.note && html`<span class="small">${r.note}</span>`}
        ${r.warning_nl && html`<span class="small" style="color:var(--warn)">${r.warning_nl}</span>`}</span>
      <${Status} level=${mine ? 'ok' : 'warn'} icon=${mine ? 'checkCircle' : 'info'}>${mine ? t('Zelf geleerd') : t('Niet geverifieerd')}<//>
      <${Btn} sm kind="ghost" icon="trash" title=${t('Verwijderen')} onClick=${() => remove(r)} />
    </div>`; })}${dlg}</div>`;
}

export function LearnCard({ car }) {
  const expert = useExpert();
  const [before, setBefore] = useState('');
  const [after, setAfter] = useState('');
  const [base, setBase] = useState('');
  const [diff, setDiff] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState([]);
  const [name, setName] = useState('');
  const [note, setNote] = useState('');
  const [recipes, setRecipes] = useState(null);
  const [listErr, setListErr] = useState(null);
  const load = async () => { try { const r = await get('/api/functions/learned'); setRecipes(listOf(r)); setListErr(null); } catch (e) { setListErr(e); } };
  useEffect(() => { load(); }, []);
  const baseArg = base === '' ? {} : { index_base: Number(base) };
  const compare = async () => {
    setBusy(true); setErr(null); setDiff(null);
    try { const r = await post('/api/functions/learned/diff', { before: before.trim(), after: after.trim(), ...baseArg }, { timeout: 20000 }); setDiff(r); setPicked((r.changes || []).map((c) => c.index0)); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const changes = (diff && diff.changes) || [];
  const hasBase = !!(diff && diff.index_base && diff.index_base.base != null);
  const toggle = (i) => setPicked((p) => (p.includes(i) ? p.filter((x) => x !== i) : [...p, i]));
  const save = async () => {
    setBusy(true);
    try {
      const body = { before: before.trim(), after: after.trim(), name: name.trim(), note: note.trim(), ...baseArg, ...(picked.length !== changes.length ? { indexes: picked } : {}),
        ...(car && typeof car === 'object' ? { make: car.make, model: car.model, year: typeof car.year === 'number' ? car.year : undefined } : {}) };
      const r = await post('/api/functions/learned', body);
      toast('ok', (r && r.message_nl) || t('Opgeslagen.'));
      setBefore(''); setAfter(''); setDiff(null); setName(''); setNote(''); setPicked([]); await load();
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
      <p class="small muted" style="margin:0">${t('Heb je een instelling die AutoCAN nog niet kent? Lees het instellingenblok uit, verander precies één instelling (in het menu van de auto of laat een garage dat doen) en lees opnieuw uit. AutoCAN laat zien welke bytes veranderden. Dit schrijft niets naar je auto.')}</p>
      <ol class="small" style="margin:0;padding-left:18px">
        <li>${t('Plak hieronder de uitlezing van voor de wijziging.')}</li><li>${t('Verander één instelling en lees opnieuw uit.')}</li><li>${t('Plak de uitlezing van na de wijziging, vergelijk en geef het een naam.')}</li></ol>
      <div class="tn-cols">
        <${Field} label=${t('1. Uitlezing van voor')}><textarea class="inp mono" rows="3" value=${before} spellcheck="false" placeholder=${t('Bv. 4F 55 54 50 55 54 …')} onInput=${(e) => { setBefore(e.currentTarget.value); setDiff(null); }} aria-label=${t('Uitlezing van voor de wijziging')}></textarea><//>
        <${Field} label=${t('2. Uitlezing van na')}><textarea class="inp mono" rows="3" value=${after} spellcheck="false" placeholder=${t('Dezelfde lengte als de eerste')} onInput=${(e) => { setAfter(e.currentTarget.value); setDiff(null); }} aria-label=${t('Uitlezing van na de wijziging')}></textarea><//>
      </div>
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        ${expert && html`<${Field} label=${t('Bytes tellen vanaf')} help=${t('Automatisch alleen als de uitlezing het bewijst.')}><select class="inp" style="max-width:200px" value=${base} onChange=${(e) => { setBase(e.currentTarget.value); setDiff(null); }}><option value="">${t('Automatisch')}</option><option value="0">0</option><option value="1">1</option></select><//>`}
        <${AsyncBtn} kind="primary" icon="search" busy=${busy} disabled=${!before.trim() || !after.trim()} onClick=${compare}>${t('Vergelijk')}<//>
      </div>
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
          <p class="small muted" style="margin:0">${t('Exporteer je recepten als bestand, of lees een bestand van iemand anders in. Wat je inleest staat als "niet geverifieerd": het is een aanwijzing, geen feit. Je eigen chassisnummer zit nooit in een export.')}</p>
          <div class="row wrap"><${AsyncBtn} sm icon="download" disabled=${!nSaved} onClick=${exportAll}>${t('Exporteer mijn recepten')}<//><${PickFile} accept=".json,application/json" onFile=${importFile}>${t('Bestand inlezen')}<//></div>
        </div>
      <//>
    </div>
  <//>`;
}
