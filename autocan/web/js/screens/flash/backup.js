// Schrijven > Back-up: read the whole computer, see every kept back-up with a fresh integrity check, download it or put it back.
import { html, useState, useEffect } from '../../lib.js';
import { Card, Btn, AsyncBtn, Status, Note, Progress } from '../../ui.js';
import { bytesText, dateTime } from '../../format.js';
import { toast, errText } from '../../api.js';
import { t } from '../../i18n.js';
import { F } from './api.js';

const act = async (fn) => { try { return await fn(); } catch (e) { toast('error', errText(e)); return null; } };

/** `job`: the running or last read (flash status), `onImage(id)`: this image is what the person wants to write now. */
export function BackupCard({ job, charger, setCharger, busy, onImage, onAbort }) {
  const [items, setItems] = useState(null);
  const [starting, setStarting] = useState(false);
  const state = (job && job.state) || 'idle';
  const reading = state === 'running';
  useEffect(() => { if (!reading) act(async () => setItems((await F.backups()).items)); }, [state]);
  const read = async () => { setStarting(true); await act(F.readBackup); setStarting(false); };
  const restore = async (id) => { const r = await act(() => F.restore(id)); if (r) { onImage(r.image.id); toast('ok', t('Back-up gekozen. Doe nu de proefrun en loop de checklist door.')); } };
  return html`<${Card} title=${t('Back-up')} icon="backup" sub=${t('De volledige inhoud van deze computer; zonder back-up schrijft AutoCAN niet')} id="tn-backup">
    <div class="stack" data-tune-backup=${state}>
      <label class="check"><input type="checkbox" checked=${charger} onChange=${(e) => setCharger(e.currentTarget.checked)} disabled=${busy || reading} /> ${t('De auto hangt aan een acculader en die staat aan')}</label>
      ${reading ? html`<div class="stack" style="gap:8px">
        <${Progress} value=${job.progress || 0} />
        <p class="small muted" style="margin:0" role="status">${job.message || t('Bezig met lezen…')}</p>
        <div><${Btn} sm icon="stop" onClick=${onAbort}>${t('Stop met lezen')}<//></div></div>`
    : html`<div><${Btn} icon="download" kind=${items && items.some((i) => i.this && i.ok) ? '' : 'primary'} busy=${starting} disabled=${busy || !charger} why=${!charger ? t('Bevestig eerst de acculader.') : undefined} onClick=${read}>${t('Back-up lezen')}<//></div>`}
      ${(state === 'failed' || state === 'aborted') && html`<${Note} level=${state === 'failed' ? 'crit' : 'warn'} title=${state === 'failed' ? t('De back-up is niet gelukt') : t('Het lezen is gestopt')}>${job.message} ${t('Er is niets aan de computer veranderd.')}<//>`}
      ${state === 'done' && job.backup && html`<${Note} level=${job.checksum && job.checksum.ok ? 'ok' : 'warn'} title=${t('Back-up gelezen en bewaard')}>
        ${t('{size}, controlegetal {sha}.', { size: bytesText(job.backup.size), sha: String(job.backup.sha256).slice(0, 12) })} ${job.checksum && !job.checksum.ok ? t('AutoCAN kon de eigen controlesom van deze computer niet bevestigen. Lees de back-up nog een keer en vergelijk het controlegetal.') : ''}<//>`}
      ${items && items.length > 0 && html`<div class="can-scroll"><table class="tbl" aria-label=${t('Bewaarde back-ups')}>
        <thead><tr><th scope="col">${t('Gelezen op')}</th><th scope="col">${t('Computer')}</th><th scope="col">${t('Grootte')}</th><th scope="col">${t('Bestand')}</th><th scope="col"><span class="sr">${t('Acties')}</span></th></tr></thead>
        <tbody>${items.map((b) => html`<tr key=${b.id} data-backup=${b.id}>
          <td>${dateTime(b.created)}</td>
          <td>${b.serial || t('Onbekend')}${b.this ? '' : html`<div class="small muted">${t('andere computer')}</div>`}</td>
          <td class="num">${bytesText(b.size)}</td>
          <td><${Status} level=${b.ok ? 'ok' : 'crit'}>${b.ok ? t('Klopt') : t('Klopt niet')}<//>${b.why && html`<div class="small muted">${b.why}</div>`}</td>
          <td><div class="row" style="gap:8px;justify-content:flex-end">
            <${AsyncBtn} sm icon="download" disabled=${!b.ok} title=${t('Back-up downloaden')} onClick=${() => act(() => F.saveBackup(b.id))} />
            <${AsyncBtn} sm disabled=${!b.ok || !b.this || busy || reading} onClick=${() => restore(b.id)}>${t('Terugzetten')}<//></div></td></tr>`)}</tbody>
      </table></div>`}
    </div>
  <//>`;
}
