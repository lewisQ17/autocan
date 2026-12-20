// "Leer deze knop": a guided path for an owner of any make to teach AutoCAN one button (a mirror, a seat heater ...) that a script
// uses. A script links here as #discover?leer=<action_name>; the name is already filled in. Four steps, each ticked off from what the
// backend really reports (never from what we hope happened). Nothing is sent to the car here except the one test fire a person
// confirms, with the car standing still. Nothing has been tried on a real car.
import { html, useState, useEffect } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, get, post, attempt } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Note, useConfirm } from '../ui.js';
import { t } from '../i18n.js';

/** The action name in the page address (#discover?leer=spiegels_omlaag), cleaned to what an action slug may hold; else null. */
export function learnParam() {
  const m = /[?&]leer=([^&]*)/.exec(location.hash || '');
  if (!m) return null;
  let raw = '';
  try { raw = decodeURIComponent(m[1]); } catch { return null; }
  const slug = raw.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 48);
  return slug || null;
}
export const labelOf = (slug) => String(slug || '').replace(/_/g, ' ');

// Why a taught button can still not be sent (autocan/session/guard.py BLOCKING_FLAGS): said in plain words, never hidden.
const BLOCK_TEXT = () => ({
  teller: t('het bericht bevat een teller'),
  checksum: t('het bericht bevat een controlegetal'),
  checksum_verdacht: t('het bericht lijkt een controlegetal te bevatten'),
  onvoldoende_data: t('er zijn te weinig gegevens om veilig te versturen'),
  kritiek: t('het hoort bij een onderdeel dat nooit bediend mag worden'),
  doorlopende_waarde: t('het bericht bevat een waarde die steeds verandert'),
});

function Step({ n, done, title, children }) {
  return html`<li class="learn-step" data-done=${done ? '1' : '0'} style="display:flex;gap:12px;align-items:flex-start;padding:10px 0;border-top:1px solid var(--line, rgba(128,128,128,.25))">
    <span class=${done ? 'c-ok' : 'c-off'} style="flex:none;margin-top:2px"><${Icon} name=${done ? 'checkCircle' : 'minusCircle'} size=${20} title=${done ? t('Gedaan') : t('Nog te doen')} /></span>
    <span class="grow col" style="gap:4px;min-width:0"><span style="font-weight:600">${n}. ${title}</span>${children}</span>
  </li>`;
}

export function LearnGuide({ slug, running, connected, onToggle }) {
  const s = useStore(appState);
  const [item, setItem] = useState(undefined);        // undefined = not asked yet, null = not taught yet
  const [testing, setTesting] = useState(false);
  const [ask, dlg] = useConfirm();
  const label = labelOf(slug);
  const load = async () => {
    try {
      const r = await get('/api/learned', { timeout: 6000 });
      const list = r.items || (Array.isArray(r) ? r : []);
      setItem(list.find((x) => x.kind === 'actie' && x.slug === slug) || null);
    } catch (e) { console.debug('geleerde acties', e && e.message); }
  };
  useEffect(() => {
    setItem(undefined);
    load();
    const id = setInterval(load, 2000);
    return () => clearInterval(id);
  }, [slug]);
  const taught = !!item;
  const tested = !!(item && item.tested);
  const blocking = item ? (item.flags || []).filter((f) => BLOCK_TEXT()[f]) : [];
  const test = async () => {
    const ok = await ask({ title: t('"{label}" één keer testen?', { label }), icon: 'shield', level: 'warn', confirmText: t('Ja, stuur één keer'),
      body: html`<p style="margin:0 0 8px">${t('AutoCAN stuurt deze knop nu één keer naar de auto. Doe dit alleen met de auto stil en kijk of er echt gebeurt wat je verwacht.')}</p>
        <p class="small muted" style="margin:0">${t('Zenden moet aanstaan bij Instellingen. Rijdt de auto, dan weigert AutoCAN.')}</p>` });
    if (!ok) return;
    setTesting(true);
    await attempt(() => post(`/api/learned/${encodeURIComponent(item.id)}/test`, { confirm: true }), t('Getest. Scripts mogen deze knop nu gebruiken.'));
    setTesting(false);
    load();
  };
  const pressForMe = () => attempt(() => post('/api/sim/press', { item: 'spiegel', side: 'links', direction: 'omlaag', hold_s: 0.8 }), t('De simulator drukte de knop in.'));
  return html`<${Card} title=${t('Leer deze knop: {label}', { label })} icon="bulb" sub=${t('Voor een script dat deze knop nodig heeft')} id="learn-guide">
    <div class="col" style="gap:4px" data-learn=${slug}>
      <p class="small muted" style="margin:0 0 4px">${t('Een script mag alleen een knop gebruiken die je AutoCAN zelf hebt laten zien. Dat gaat zo: AutoCAN kijkt mee terwijl jij de knop indrukt. Daarna test je hem één keer met de auto stil. Pas dan mag het script hem gebruiken.')}</p>
      <${Note} level="warn" title=${t('Experimenteel')}>${t('Dit is nog op geen enkele echte auto geprobeerd. Lang niet elke knop is te zien via de OBD-poort: veel knoppen praten op een andere bus of achter een gateway. Ziet AutoCAN bij stap 2 niets veranderen als je de knop indrukt, dan kan deze knop met jouw auto niet aangeleerd worden. Dat is geen fout van jou.')}<//>
      <ol style="list-style:none;margin:0;padding:0">
        <${Step} n=${1} done=${running} title=${t('Laat AutoCAN meekijken')}>
          ${running ? html`<span class="small muted">${t('AutoCAN kijkt mee. Wacht na het starten ongeveer 5 seconden voor je de knop indrukt: de eerste seconden telt AutoCAN niet mee.')}</span>`
            : html`<span class="row wrap"><${AsyncBtn} sm kind="primary" icon="play" disabled=${!connected} onClick=${onToggle}>${t('Start met meekijken')}<//>${!connected && html`<span class="small muted">${t('Verbind eerst je auto.')}</span>`}</span>`}
        <//>
        <${Step} n=${2} done=${taught} title=${t('Druk de knop in: {label}', { label })}>
          <span class="small muted">${t('Druk de knop in de auto één keer in en laat los. Onder "Druk iets in en kijk wat er verandert" verschijnt wat AutoCAN zag. Tik daar op')} <b>${t('Dit was ik')}</b>; ${t('de naam')} "${label}" ${t('staat al ingevuld')}.</span>
          ${s && s.dev_tools && /spiegel/.test(slug) && html`<span class="row wrap"><${Btn} sm icon="play" onClick=${pressForMe}>${t('Simulator: druk de spiegelknop voor mij')}<//><span class="small faint">${t('Alleen voor ontwikkelaars, en alleen in de testauto die dit kan; in een echte auto druk je zelf.')}</span></span>`}
        <//>
        <${Step} n=${3} done=${tested} title=${t('Test hem één keer, met de auto stil')}>
          ${taught && !tested && html`<span class="row wrap"><${AsyncBtn} sm icon="play" busy=${testing} onClick=${test}>${t('Test eenmalig')}<//><span class="small muted">${t('Je krijgt eerst een vraag om te bevestigen.')}</span></span>`}
          ${!taught && html`<span class="small muted">${t('Dit kan zodra de knop is opgenomen.')}</span>`}
          ${tested && html`<span class="small muted">${t('Getest. Het script mag deze knop gebruiken.')}</span>`}
          ${taught && blocking.length > 0 && html`<span class="small c-warn">${t('AutoCAN kan deze knop niet veilig terugsturen')}: ${blocking.map((f) => BLOCK_TEXT()[f]).join(', ')}. ${t('Een script kan hem dus niet gebruiken, ook niet na een test')}.</span>`}
        <//>
        <${Step} n=${4} done=${tested && blocking.length === 0} title=${t('Klaar')}>
          ${tested && blocking.length === 0
            ? html`<span class="row wrap"><${Status} level="ok" icon="check">${t('Klaar')}<//><span class="small muted">"${label}" ${t('is aangeleerd en getest. Het script meldt nu dat het klaar is')}.</span></span>`
            : html`<span class="small muted">${t('Zodra stap 1 tot 3 af zijn, staat het script op klaar.')}</span>`}
          <span class="row wrap"><a class="btn sm" href="#scripts?tab=bibliotheek">${t('Terug naar de bibliotheek')}</a><a class="btn sm" href="#scripts?tab=eigen">${t('Naar mijn scripts')}</a></span>
        <//>
      </ol>
    </div>
    ${dlg}
  <//>`;
}
