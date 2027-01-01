// "Wat antwoordt mijn auto echt?" (read-only probe, POST /api/vehicle/probe) and car packs (GET/POST/DELETE /api/packs).
// Shared by Live and Ontdekken. The probe only asks questions the car can always answer with "no"; nothing is changed or coded.
import { html, useState, useEffect } from '../lib.js';
import { get, post, del, api, attempt, appState } from '../api.js';
import { useStore } from '../store.js';
import { Card, Btn, AsyncBtn, ErrorNote, Note, JobCard, useLatestJob, useConfirm } from '../ui.js';
import { listOf, PickFile } from './export.js';
import { num } from '../format.js';
import { t } from '../i18n.js';

/** The probe button + progress. `onDone` runs when a probe finishes, so the lists reload. */
export function ProbeCard({ onDone }) {
  const s = useStore(appState);
  const connected = !!(s && s.conn && s.conn.state === 'connected');
  const job = useLatestJob(['probe']);
  const running = !!(job && job.state === 'running');
  const [seen, setSeen] = useState(null);
  useEffect(() => {
    if (job && job.state === 'done' && seen !== job.id) { setSeen(job.id); if (onDone) onDone(); }
  }, [job && job.state, job && job.id]);
  const start = async (body) => { await attempt(() => post('/api/vehicle/probe', body)); };
  const [left, setLeft] = useState(0);          // questions of the make's long list that were not asked yet
  useEffect(() => { if (!running) get('/api/vehicle/probe', { timeout: 8000 }).then((r) => setLeft((r.result && r.result.make_left) || 0)).catch(() => setLeft(0)); }, [running, job && job.id]);
  return html`<${Card} title=${t('Wat antwoordt mijn auto echt?')} icon="search"
    sub=${t('AutoCAN vraagt de auto één voor één naar de extra waarden en ziet wat hij werkelijk geeft. Het leest alleen; er wordt niets gewijzigd.')}>
    <div class="col" style="gap:10px">
      ${!connected && html`<${Note} level="info">${t('Verbind eerst een adapter en zet het contact aan.')} <a href="#connect">${t('Naar Verbinden ›')}</a><//>`}
      ${job && (running || job.state === 'error' || job.state === 'done') && html`<${JobCard} job=${job} title=${t('Onderzoek')} />`}
      <div class="row"><${AsyncBtn} kind="ghost" icon="search" disabled=${!connected || running} onClick=${() => start({})}>${job && job.state === 'done' ? t('Opnieuw onderzoeken') : t('Onderzoek mijn auto')}<//>
        <span class="small muted">${t('Dit duurt een paar minuten.')}</span></div>
      ${left > 0 && html`<div class="row"><${AsyncBtn} sm kind="ghost" disabled=${!connected || running} onClick=${() => start({ part: 'merk' })}>${t('Zoek ook in de lijst van het merk')}<//>
        <span class="small muted">${t('{n} extra vragen die voor andere modellen gemaakt zijn. Dat kan een kwartier duren.', { n: num(left) })}</span></div>`}
    </div>
  <//>`;
}

/** Car packs: a JSON file with extra values / codes for one car (see the example). */
export function PacksCard() {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [ask, dlg] = useConfirm();
  const load = async () => { try { setItems(listOf(await get('/api/packs'), 'packs')); setErr(null); } catch (e) { setErr(e); } };
  useEffect(() => { load(); }, []);
  const upload = async (file) => {
    setBusy(true);
    const form = new FormData();
    form.append('file', file);
    const r = await attempt(() => api('/api/packs/upload', { method: 'POST', form, timeout: 30000 }), t('Autopakket geladen.'));
    setBusy(false);
    if (r !== undefined) load();
  };
  const remove = async (p) => {
    const ok = await ask({ title: t('Autopakket verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">“${p.name || p.id}” ${t('wordt uit AutoCAN gehaald')}.</p>` });
    if (!ok) return;
    const r = await attempt(() => del(`/api/packs/${encodeURIComponent(p.id)}`), t('Verwijderd.'));
    if (r !== undefined) load();
  };
  const MATCH = { ja: t('Past bij je auto'), misschien: t('Past misschien bij je auto'), nee: t('Past niet bij je auto') };
  return html`<${Card} title=${t('Autopakketten')} icon="layers" sub=${t('Een bestand met extra waarden of uitleg voor één automodel, van jezelf of van iemand anders')}
    actions=${html`<${PickFile} accept=".json,application/json" busy=${busy} onFile=${upload}>${t('Autopakket laden')}<//>`}>
    ${err && html`<${ErrorNote} error=${err} onRetry=${load} />`}
    ${items && !items.length && html`<p class="small muted" style="margin:0">${t('Nog geen autopakketten geladen.')}</p>`}
    ${items && items.length > 0 && html`<div class="list">${items.map((p) => html`<div class="li" key=${p.id} style="padding-left:0;padding-right:0">
      <span class="grow col" style="gap:1px"><span class="t">${p.name || p.id}</span><span class="s">${MATCH[p.matches] || ''}</span></span>
      <${Btn} sm kind="ghost" icon="trash" label=${t('Verwijder')} title=${t('Verwijder')} onClick=${() => remove(p)} />
    </div>`)}</div>`}
    ${dlg}
  <//>`;
}
