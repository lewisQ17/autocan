// Coderen van een rijkritische module (v7): alleen een mens, met een tweede bevestiging (de modulenaam typen), een back-up vooraf,
// teruglezen achteraf en een weg terug. Backend: CodingManager.plan_critical (autocan/session/coding.py) via the human-only routes
// /api/coding/critical/{plan,apply,restore} (autocan/server/app.py). value_hex = the new bytes from position 0 on.
import { html, useState, useEffect } from '../../lib.js';
import { t } from '../../i18n.js';
import { dateTime } from '../../format.js';
import { api, Err, useAction, Sec, CriticalDialog } from './common.js';

const HEX = /^[0-9a-f]+$/i;
const neverNl = () => t('Blijft altijd dicht: de startonderbreker, de sleutelmodule en keyless, de gateway, het chassisnummer en het serienummer.');

export function CriticalCoding({ mod, own }) {
  const act = useAction();
  const [f, setF] = useState({ did: '', value: '' });
  const [plan, setPlan] = useState(null);
  const [done, setDone] = useState(null);
  const [dlg, setDlg] = useState(null);   // 'apply' | 'restore'
  const [backups, setBackups] = useState([]);
  const [target, setTarget] = useState(null);      // backup id to put back
  const loadBackups = () => api.get('/api/coding/backups').then((r) => setBackups((r.items || []).filter((b) => b.ecu && b.ecu.key === mod.key)), () => {});
  useEffect(() => { loadBackups(); }, [mod.key]);
  // the backup of the write shown above has its own button there
  const older = backups.filter((b) => !(done && done.kind === 'apply' && b.id === done.backup_id));
  const did = f.did.trim().replace(/^0x/i, '');
  const val = f.value.replace(/\s+/g, '');
  const valid = /^[0-9a-f]{4}$/i.test(did) && val.length > 0 && val.length % 2 === 0 && HEX.test(val);
  const make = () => act.run(async () => { setDone(null); setPlan(await api.post('/api/coding/critical/plan', { ecu: mod.key, did: parseInt(did, 16), value_hex: val.toLowerCase() })); });
  const go = (name) => act.run(async () => {
    const path = dlg === 'apply' ? '/api/coding/critical/apply' : '/api/coding/critical/restore';
    const body = dlg === 'apply' ? { plan_id: plan.plan_id, confirm: true, critical_confirm: name } : { backup_id: target, confirm: true, critical_confirm: name };
    const r = await api.post(path, body);
    setDlg(null); setDone({ ...r, kind: dlg });
    if (dlg === 'apply') setPlan(null);
    loadBackups();
  });
  return html`<div class="v6-pane v7" data-critical-coding><${Sec} title=${own ? t('Zelf een waarde veranderen') : t('Coderen (rijkritisch)')}><span>${mod.name}</span></${Sec}>
    <div class="b-note warn"><p>${own ? null : html`<b>${t('Rijkritisch.')}</b> `}${t('Dit is jouw auto en jouw risico, maar alleen jij als mens kan dit starten. Je moet de modulenaam typen, de auto staat stil, de accu is goed en de adapter zit met een kabel vast. AutoCAN maakt eerst een back-up, leest daarna terug en kan het ongedaan maken. Wat de bytes betekenen weet AutoCAN niet. Niets hiervan is op een echte auto getest.')}</p></div>
    <p class="d">${neverNl()}</p>
    <${Err} e=${act.err} />
    <div class="b-ff v6t-form">
      <label class="b-field">${t('Nummer (DID, 4 tekens)')} <input class="mono" value=${f.did} placeholder=${t('bijv. 0x0102')} maxlength="6" onInput=${(e) => setF({ ...f, did: e.currentTarget.value })} /></label>
      <label class="b-field">${t('Nieuwe waarde (hex, vanaf positie 0)')} <input class="mono" value=${f.value} placeholder=${t('bijv. 01 02 03')} onInput=${(e) => setF({ ...f, value: e.currentTarget.value })} /></label>
      <button class="b-btn" disabled=${act.busy || !valid} onClick=${make}>${t('Voorstel maken')}</button>
    </div>
    ${plan ? html`<div class="v7-result"><p><b>${t('Voorstel.')}</b> ${plan.summary_nl || t('Er is een voorstel gemaakt. Er is nog niets geschreven.')}</p>
      ${plan.current_hex ? html`<p class="d">${t('Nu:')} <span class="m">${plan.current_hex}</span>, ${t('straks:')} <span class="m">${plan.new_hex}</span></p>` : null}
      <div class="row v7-row"><button class="b-btn danger" disabled=${act.busy} onClick=${() => setDlg('apply')}>${t('Uitvoeren\u2026')}</button></div></div>` : null}
    ${done ? html`<div class="b-note ok" role="status"><p>${done.kind === 'apply' ? t('Geschreven en teruggelezen.') : t('Teruggezet en teruggelezen.')} ${done.verified ? t('De module geeft de verwachte waarde terug.') : t('AutoCAN kon het resultaat niet bevestigen.')}
      ${done.kind === 'apply' ? html` ${t('Back-up:')} <span class="m">${done.backup_id}</span>.` : null}</p></div>
      ${done.kind === 'apply' ? html`<div class="row v7-row"><button class="b-btn" disabled=${act.busy} onClick=${() => { setTarget(done.backup_id); setDlg('restore'); }}>${t('Terugzetten\u2026')}</button></div>` : null}` : null}
    ${older.length ? html`<${Sec} title=${t('Back-ups van deze module')} /><ul class="v7-backups">${older.map((b) => html`<li key=${b.id}><span class="grow">${dateTime(b.created)} · DID <span class="m">${Number(b.did).toString(16).toUpperCase().padStart(4, '0')}</span>${b.reason ? ` · ${b.reason}` : ''}</span>
      <button class="b-btn" disabled=${act.busy} onClick=${() => { setTarget(b.id); setDlg('restore'); }}>${t('Terugzetten\u2026')}</button></li>`)}</ul>` : null}
    <${CriticalDialog} open=${!!dlg} own=${own} module=${mod.name} busy=${act.busy} what_nl=${dlg === 'restore' ? t('Je zet de oude waarde terug.') : t('Je schrijft een nieuwe waarde.')}
      onCancel=${() => setDlg(null)} onConfirm=${go} />
  </div>`;
}
