// Tunen > Schrijven > Schrijven met een extern toestel: a guided round trip for a computer AutoCAN cannot write itself (e.g. MM10JA).
// AutoCAN prepares + checks the file, YOU write it with your own tool, AutoCAN then only reads and compares. Nothing here writes to the car.
// Backend: autocan/tune/pro/extwrite.py. Unknown stays "onbekend"; names are inline constants.
import { html, useState, useEffect } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Empty, Field, Status } from '../../../ui.js';
import { get, post, UI_HEADER, ApiError, toast, errText } from '../../../api.js';
import { saveBlob } from '../../../widgets.js';
import { openTab } from '../../../nav.js';
import { t } from '../../../i18n.js';
import { localeTag } from '../../../i18n-data.js';

const P = '/api/tune/pro/extwrite';
const STATE_TEXT = { gelijk: 'Gelijk', veranderd: 'Veranderd', niet_uitgelezen: 'Niet uitgelezen' };
const STATE_LEVEL = { gelijk: 'ok', veranderd: 'warn', niet_uitgelezen: 'info' };
const token = () => { try { return document.querySelector('meta[name="autocan-ui-token"]')?.content || '1'; } catch { return '1'; } };
const val = (e) => e.currentTarget.value;
const act = async (fn, ok) => { try { const r = await fn(); if (ok) toast('ok', ok); return r; } catch (e) { toast('error', errText(e)); return null; } };

async function fetchBlob(path) {
  const res = await fetch(path, { cache: 'no-store', headers: { [UI_HEADER]: token() } });
  if (!res.ok) { let m = t('Ophalen lukte niet (fout {status}).', { status: res.status }); try { m = JSON.parse(await res.text()).error || m; } catch { /* generic */ } throw new ApiError(m, 'internal', res.status); }
  return res.blob();
}

function Compare({ cmp }) {
  if (!cmp) return null;
  const shown = cmp.rows.filter((r) => r.state !== 'niet_uitgelezen' || r.key.startsWith('mode09') || r.key.startsWith('dtc'));
  return html`<div class="stack" style="gap:8px" data-extwrite-compare>
    <${Note} level="info" title=${t('Vergelijking vóór en na')}>${cmp.summary_nl}<//>
    <ul class="small" style="margin:0;padding-left:18px">${shown.map((r) => html`<li key=${r.key} data-state=${r.state}>
      <${Status} level=${STATE_LEVEL[r.state]}>${t(STATE_TEXT[r.state])}<//> <b>${r.label}</b>${r.note_nl ? html`<span class="muted"> ${r.note_nl}</span>` : ''}
      ${r.new && r.new.length > 0 ? html`<div>${t('Nieuw: {lijst}', { lijst: r.new.join(', ') })}</div>` : ''}${r.gone && r.gone.length > 0 ? html`<div>${t('Weg: {lijst}', { lijst: r.gone.join(', ') })}</div>` : ''}</li>`)}</ul>
  </div>`;
}

function Snap({ snap }) {
  if (!snap) return null;
  return html`<div class="small muted">${t('Uitgelezen om {tijd}. Kalibratie-id: {cal}; controlegetal: {cvn}.', { tijd: new Date(snap.at * 1000).toLocaleString(localeTag()), cal: snap.mode09['04'] || t('onbekend'), cvn: snap.mode09['06'] || t('onbekend') })} ${(snap.notes_nl || []).join(' ')}</div>`;
}

export default function ExtWrite({ image, def }) {
  const [status, setStatus] = useState(null);
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);
  const [form, setForm] = useState({ power_ok: '', battery_v: '', serial: '', backup_kept: false, tool: '', mode: '' });
  const set = (k, v) => setForm({ ...form, [k]: v });
  useEffect(() => { get(`${P}/status`).then(setStatus).catch((e) => setError(errText(e))); }, []);
  if (error && !status) return html`<${Note} level="warn" title=${t('Laden mislukt')}>${error}<//>`;
  if (!status) return html`<${Empty} title=${t('Laden...')} />`;

  const make = () => act(async () => { setJob(await post(`${P}/jobs`, { image: image.id, def: def || undefined })); }, t('Pakket klaargezet.'));
  const download = async (which, name) => { try { saveBlob(await fetchBlob(`${P}/jobs/${job.id}/files/${which}`), name); } catch (e) { toast('error', errText(e)); } };
  const saveList = () => act(async () => {
    const v = String(form.battery_v).replace(',', '.');
    setJob(await post(`${P}/jobs/${job.id}/checklist`, { ...form, battery_v: v ? Number(v) : undefined }));
  });
  const snap = (phase) => act(async () => { setJob(await post(`${P}/jobs/${job.id}/snapshot/${phase}`, {})); }, phase === 'before' ? t('Stand van vóór het schrijven bewaard.') : t('Stand van na het schrijven bewaard.'));
  const finish = () => act(async () => { setJob(await post(`${P}/jobs/${job.id}/finish`, {})); }, t('Opdracht afgerond.'));
  const man = job && job.manifest;
  const items = job ? job.checklist_view.items : [];

  return html`<div class="stack" style="gap:12px" data-extwrite>
    <${Note} level="warn" title=${t('Schrijven met een extern toestel')} icon="lock">
      ${status.notes_nl.map((n, i) => html`<p key=${i} style="margin:0 0 6px">${n}</p>`)}
      <details><summary class="small">${t('Wat AutoCAN niet weet')}</summary><ul class="small">${status.unknown_nl.map((u, i) => html`<li key=${i}>${u}</li>`)}</ul></details>
    <//>
    ${!job ? html`<${Card} title=${t('Stap 1. Pakket klaarzetten')} icon="doc" sub=${t('Controleert je bewerkte beeld en maakt er een bestand + overzicht van')}>
      <p class="small muted" style="margin:0">${t('AutoCAN weigert als er geen origineel (stock) is, als een verboden tabel of grens geraakt is, of als de grootte niet klopt.')}</p>
      ${!image ? html`<${Note} level="info" title=${t('Kies eerst een beeld')}>${t('Kies hierboven het bewerkte beeld dat je wilt schrijven.')}<//>` : ''}
      <div><${AsyncBtn} disabled=${!image} onClick=${make}>${t('Pakket klaarzetten')}<//></div>
      ${status.jobs.length > 0 && html`<div class="small muted">Eerdere opdrachten: ${status.jobs.map((j, i) => html`<${Btn} key=${j.id} sm kind="ghost" onClick=${() => act(async () => setJob(await get(`${P}/jobs/${j.id}`)))}>${j.label || j.id}<//>`)}</div>`}
    <//>` : html`<div class="stack" style="gap:12px">
      <${Card} title=${t('Stap 1. Pakket')} icon="doc" sub=${t('Opdracht {id}', { id: job.id })}>
        <div class="small">${t('Grootte {size} bytes, {n} bytes gewijzigd in {m} tabel(len): {lijst}.', { size: man.size, n: man.changed_bytes.count, m: man.changed_tables.length, lijst: man.changed_tables.map((x) => x.table).join(', ') || t('geen') })}</div>
        <div class="small muted">${man.external_tool_nl}</div>
        <div class="row wrap" style="gap:8px">
          <${AsyncBtn} sm onClick=${() => download('bin', `${man.file.name}`)}>${t('Bestand (.bin)')}<//>
          <${AsyncBtn} sm onClick=${() => download('manifest.txt', 'overzicht.txt')}>${t('Overzicht (.txt)')}<//>
          <${AsyncBtn} sm onClick=${() => download('manifest.json', 'overzicht.json')}>${t('Overzicht (.json)')}<//>
        </div>
      <//>
      <${Card} title=${t('Stap 2. Controlelijst')} icon="check" sub=${t('Jij vinkt af; wat AutoCAN niet kan weten, vul je zelf in')}>
        <${Field} label=${t('Stroom')}><select class="inp" value=${form.power_ok} onChange=${(e) => set('power_ok', val(e))}>
          <option value="">${t('Kies')}</option><option value="lader">${t('Acculader staat aan')}</option><option value="accu">${t('Ik heb de spanning van de accu gemeten')}</option></select><//>
        ${form.power_ok === 'accu' && html`<${Field} label=${t('Gemeten spanning van de accu (volt, minstens 12,6)')}><input class="inp" inputmode="decimal" value=${form.battery_v} onInput=${(e) => set('battery_v', val(e))} /><//>`}
        <${Field} label=${t('Serienummer van de motorcomputer (overtypen)')} help=${t('Zo weet je zeker dat je de juiste computer beschrijft.')}><input class="inp mono" autocomplete="off" spellcheck="false" value=${form.serial} onInput=${(e) => set('serial', val(e))} /><//>
        <label class="row" style="gap:6px"><input type="checkbox" checked=${form.backup_kept} onChange=${(e) => set('backup_kept', e.currentTarget.checked)} /> ${t('Ik heb zelf ook een kopie van de originele uitlezing bewaard')}</label>
        <${Field} label=${t('Welk toestel gebruik je?')}><input class="inp" maxlength="80" placeholder=${t('bv. Autotuner')} value=${form.tool} onInput=${(e) => set('tool', val(e))} /><//>
        <${Field} label=${t('In welke stand?')}><select class="inp" value=${form.mode} onChange=${(e) => set('mode', val(e))}>
          <option value="">${t('Kies')}</option>${Object.entries(status.modes).map(([k, v]) => html`<option key=${k} value=${k}>${v}</option>`)}</select><//>
        <div><${AsyncBtn} sm onClick=${saveList}>${t('Controlelijst bewaren')}<//></div>
        <ul class="small" style="margin:0;padding-left:18px">${items.map((i) => html`<li key=${i.id} data-ok=${String(i.ok)}><${Status} level=${i.ok ? 'ok' : 'warn'}>${i.ok ? 'In orde' : 'Nog niet'}<//> ${i.label}${i.detail ? html`<span class="muted"> ${i.detail}</span>` : ''}</li>`)}</ul>
      <//>
      <${Card} title=${t('Stap 3. Meten vóór het schrijven')} icon="search" sub=${t('Alleen lezen: AutoCAN stuurt geen schrijfopdrachten en wist niets')}>
        <div class="small muted">${status.read_only_nl}</div>
        <div><${AsyncBtn} sm disabled=${!status.connected} why=${!status.connected ? t('Verbind eerst met je adapter.') : undefined} onClick=${() => snap('before')}>${job.before_taken ? t('Opnieuw meten') : t('Meten vóór het schrijven')}<//></div>
        <${Snap} snap=${job.before} />
      <//>
      <${Card} title=${t('Stap 4. Schrijf met je toestel')} icon="upload" sub=${t('Dit doe jij, buiten AutoCAN')}>
        <ol class="small" style="margin:0;padding-left:18px"><li>${t('Geef het bestand uit stap 1 aan je toestel, zoals zijn handleiding zegt.')}</li><li>${t('Laat het toestel zelf de checksums herstellen en volg zijn eigen controle: die is de enige die zegt of het schrijven gelukt is.')}</li><li>${t('Haal daarna de stroom niet weg tot het toestel klaar meldt.')}</li></ol>
      <//>
      <${Card} title=${t('Stap 5. Controleren na het schrijven')} icon="search" sub=${t('Alleen lezen, daarna vergelijken met de stand van vóór')}>
        <div><${AsyncBtn} sm disabled=${!status.connected} why=${!status.connected ? t('Verbind eerst met je adapter.') : undefined} onClick=${() => snap('after')}>${job.after_taken ? t('Opnieuw meten') : t('Meten na het schrijven')}<//></div>
        <${Snap} snap=${job.after} /><${Compare} cmp=${job.comparison} />
        <ul class="small" style="margin:0;padding-left:18px">${status.after_advice_nl.map((a, i) => html`<li key=${i}>${a}</li>`)}</ul>
        <div><${Btn} sm onClick=${() => openTab('tune', 'logs')}>${t('Naar Logs voor een eerste log')}<//></div>
      <//>
      <${Card} title=${t('Stap 6. Afronden')} icon="checkCircle" sub=${t('Legt vast wat je deed; bij een gekoppeld voertuig ook in de werkplaats-geschiedenis')}>
        <div><${AsyncBtn} sm disabled=${!job.checklist_done || job.state === 'afgerond'} why=${!job.checklist_done ? t('Vul eerst de hele controlelijst in.') : undefined} onClick=${finish}>${t('Opdracht afronden')}<//></div>
        ${job.history && html`<${Note} level=${job.history.recorded ? 'ok' : 'info'} title=${job.history.recorded ? 'Vastgelegd in de werkplaats' : 'Niet in de werkplaats vastgelegd'}>${job.history.recorded ? 'De ronde staat in de bestandsgeschiedenis van het voertuig.' : job.history.reason_nl}<//>`}
      <//>
      <${Btn} sm kind="ghost" onClick=${() => setJob(null)}>${t('Andere opdracht of nieuw pakket')}<//>
    </div>`}
  </div>`;
}
export { ExtWrite };
