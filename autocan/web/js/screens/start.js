// "Nieuw hier?": the first-run path for someone who knows nothing about cars and does not own an Alfa. Which plug do I need, where does it go,
// how does it reach this computer (cable, Bluetooth or wifi), and how do I look along on my phone. Plain steps plus small inline drawings
// (no pictures to download, nothing remote). Nothing here is a simulation: it is for a real car, and says that nothing was tried on one yet.
import { html, useState, useEffect } from '../lib.js';
import { Icon } from '../icons.js';
import { loadPref, savePref, useStore } from '../store.js';
import { appState } from '../api.js';
import { Card, Seg, Disclosure } from '../ui.js';
import { t } from '../i18n.js';

const INK = 'var(--text-2)';
const ACC = 'var(--accent)';

/** Where the diagnostic socket sits: under the dashboard on the driver's side, within reach of the knees. */
function PortDrawing() {
  return html`<svg viewBox="0 0 320 120" role="img" aria-label=${t('Tekening: de diagnosepoort zit meestal onder het dashboard, links van of onder het stuur')} style="width:100%;max-width:360px;height:auto;display:block">
    <path d="M10 20 H310" stroke=${INK} stroke-width="1.5" fill="none" stroke-linecap="round" />
    <path d="M10 20 V30" stroke=${INK} stroke-width="1.5" fill="none" stroke-linecap="round" />
    <circle cx="205" cy="62" r="36" stroke=${INK} stroke-width="2" fill="none" />
    <circle cx="205" cy="62" r="7" stroke=${INK} stroke-width="1.5" fill="none" />
    <path d="M169 62 H198 M212 62 H241 M205 69 V98" stroke=${INK} stroke-width="2" fill="none" stroke-linecap="round" />
    <text x="205" y="12" text-anchor="middle" font-size="11" fill=${INK}>${t('stuur')}</text>
    <path d="M30 78 H146 L138 100 H38 Z" stroke=${ACC} stroke-width="2" fill="none" stroke-linejoin="round" />
    <g fill=${ACC}>${[0, 1, 2, 3, 4, 5, 6, 7].map((i) => html`<circle key=${'a' + i} cx=${46 + i * 12} cy="86" r="1.8" />`)}${[0, 1, 2, 3, 4, 5, 6, 7].map((i) => html`<circle key=${'b' + i} cx=${46 + i * 12} cy="94" r="1.8" />`)}</g>
    <text x="88" y="116" text-anchor="middle" font-size="11" fill=${ACC}>${t('de poort, 16 gaatjes')}</text>
  </svg>`;
}

/** Plug in the car, a link, the computer. `way` decides what the link looks like. */
function WayDrawing({ way }) {
  const label = { usb: 'kabel', bt: t('Bluetooth'), wifi: t('wifi van de adapter') }[way];
  const alt = { usb: t('Tekening: adapter in de auto, een kabel naar je computer'), bt: t('Tekening: adapter in de auto, Bluetooth naar je computer'), wifi: t('Tekening: adapter in de auto, wifi naar je computer') }[way];
  return html`<svg viewBox="0 0 320 100" role="img" aria-label=${alt} style="width:100%;max-width:360px;height:auto;display:block">
    <rect x="8" y="30" width="62" height="34" rx="8" stroke=${INK} stroke-width="1.5" fill="none" />
    <text x="39" y="51" text-anchor="middle" font-size="11" fill=${INK}>${t('auto')}</text>
    <rect x="70" y="40" width="30" height="14" rx="3" stroke=${ACC} stroke-width="2" fill="none" />
    <text x="85" y="78" text-anchor="middle" font-size="11" fill=${ACC}>${t('adapter')}</text>
    ${way === 'usb' && html`<path d="M100 47 H214" stroke=${ACC} stroke-width="2.5" fill="none" stroke-linecap="round" />`}
    ${way === 'bt' && html`<path d="M100 47 H214" stroke=${ACC} stroke-width="2" stroke-dasharray="3 7" fill="none" stroke-linecap="round" />`}
    ${way === 'wifi' && html`<g stroke=${ACC} stroke-width="2" fill="none" stroke-linecap="round">
      <path d="M126 55 Q157 28 188 55" /><path d="M138 55 Q157 40 176 55" /><circle cx="157" cy="58" r="1.6" fill=${ACC} /></g>`}
    <text x="157" y=${way === 'wifi' ? 84 : 36} text-anchor="middle" font-size="11" fill=${INK}>${label}</text>
    <rect x="228" y="22" width="64" height="40" rx="5" stroke=${INK} stroke-width="1.5" fill="none" />
    <path d="M218 70 H302" stroke=${INK} stroke-width="1.5" fill="none" stroke-linecap="round" />
    <text x="260" y="46" text-anchor="middle" font-size="11" fill=${INK}>${t('computer')}</text>
  </svg>`;
}

const WAYS = () => ({
  usb: {
    label: t('Met kabel'),
    steps: [
      t('Steek de adapter in de poort van de auto. Er zit een kabel aan.'),
      t('Steek het andere uiteinde van de kabel in je computer.'),
      t('Zet het contact van de auto aan (de motor mag uit blijven).'),
      t('Druk bij Gevonden adapters op Zoek opnieuw, en daarna bij je adapter op Verbind.'),
    ],
    note: t('Staat je adapter er niet bij? Sommige kabels hebben eerst een stuurprogramma nodig. Kijk in de handleiding van de adapter.'),
  },
  bt: {
    label: t('Bluetooth'),
    steps: [
      t('Steek de adapter in de poort van de auto en zet het contact aan.'),
      t('Er brandt een lampje op de adapter. Ga op je computer naar de Bluetooth-instellingen en koppel de adapter (meestal "OBDII" of "V-LINK"). Vraagt hij een code, probeer dan 1234 of 0000.'),
      t('Heet je adapter "BLE" of "Bluetooth 4.0"? Dan hoef je niet te koppelen. Laat bij Verbinden "Ook draadloze adapters zoeken" aan staan.'),
      t('Druk bij Gevonden adapters op Zoek opnieuw, en daarna bij je adapter op Verbind.'),
    ],
    note: t('Op een Mac moet je AutoCAN eerst toestemming geven voor Bluetooth: Systeeminstellingen, Privacy en beveiliging, Bluetooth.'),
  },
  wifi: {
    label: t('Wifi'),
    steps: [
      t('Steek de adapter in de poort van de auto en zet het contact aan.'),
      t('De adapter maakt zijn eigen wifi-netwerk. De naam staat op de adapter of in de handleiding (bijvoorbeeld "WiFi_OBDII").'),
      t('Verbind je computer met dat netwerk. Zolang je daarop zit, heeft je computer geen internet. Dat is normaal.'),
      t('Druk bij Gevonden adapters op Zoek opnieuw, en daarna bij de wifi-adapter op Verbind.'),
    ],
    note: t('Je telefoon kan dit niet tegelijk: hij zit dan ook op de wifi van de adapter. Wil je op je telefoon meekijken, lees dan de stap hieronder.'),
  },
});

function Step({ n, title, children }) {
  return html`<li class="col" style="gap:6px;margin:0 0 18px;list-style:none">
    <div class="row" style="gap:10px;align-items:flex-start">
      <span aria-hidden="true" style="flex:0 0 26px;height:26px;border-radius:50%;border:1.5px solid var(--accent);color:var(--accent);display:grid;place-items:center;font-size:13px;font-weight:600">${n}</span>
      <div class="col" style="gap:6px;min-width:0;flex:1"><strong style="font-weight:600">${title}</strong>${children}</div>
    </div>
  </li>`;
}

/** The whole first-run guide. It lives on Verbinden only; Thuis points there (its verdict card has the button). */
export function StartGuide({ title = t('Nieuw hier? Zo begin je') }) {
  const [way, setWay] = useState(() => { const w = loadPref('startWay', 'usb'); return WAYS()[w] ? w : 'usb'; });
  const pick = (w) => { setWay(w); savePref('startWay', w); };
  const w = WAYS()[way];
  return html`<${Card} title=${title} icon="bulb" sub=${t('Voor elke auto met een OBD-poort, van welk merk ook. Je hoeft niets van auto\'s te weten.')}>
    <div id="start-guide">
      <p class="small muted" style="margin:0 0 14px">${t('AutoCAN leest wat je auto zelf meldt: foutcodes, waarden en wat er misgaat, in gewone taal. Alles blijft op je eigen computer. Auto\'s hebben die poort in Europa sinds 2001 (benzine) of 2004 (diesel), in de VS sinds 1996.')}</p>
      <ol style="margin:0;padding:0">
        <${Step} n="1" title=${t('Zoek de poort in je auto')}>
          <${PortDrawing} />
          <span class="small muted">${t('Meestal zit hij onder het dashboard aan de kant van de bestuurder, soms achter een klepje. Kun je hem niet vinden, zoek dan op internet naar de naam van je auto met "OBD-poort".')}</span>
        <//>
        <${Step} n="2" title=${t('Koop een passende adapter')}>
          <span class="small muted">${t('Je hebt een kleine adapter nodig die in die poort past (een OBD-adapter). Er zijn drie soorten: met kabel, met Bluetooth en met wifi. Welke het best bij jou past, staat op de kaart')} <a href="#connect?tab=test">${t('Welke adapter past bij mij?')}</a>${t('. Daar staat ook welke adapters je beter laat liggen.')}</span>
        <//>
        <${Step} n="3" title=${t('Sluit de adapter aan op je computer')}>
          <${Seg} label=${t('Hoe zit je adapter aan je computer?')} value=${way} onChange=${pick} options=${Object.entries(WAYS()).map(([value, x]) => ({ value, label: x.label }))} />
          <${WayDrawing} way=${way} />
          <ol style="margin:0;padding-left:20px" class="small">${w.steps.map((t, i) => html`<li key=${i} style="margin:4px 0;color:var(--text-2)">${t}</li>`)}</ol>
          <span class="small faint">${w.note}</span>
        <//>
        <${Step} n="4" title=${t('Kijk wat je auto zegt')}>
          <span class="small muted">${t('Is de adapter verbonden, ga dan naar Thuis en druk op Scan. Na 10 tot 30 seconden zie je of je auto foutcodes heeft en wat die betekenen.')}</span>
        <//>
        <${Step} n="5" title=${t('Liever op je telefoon meekijken?')}>
          <span class="small muted">${t('Start AutoCAN met')} <b>start-telefoon</b> ${t('in plaats van')} <b>start</b>${t('. Op Thuis verschijnt dan een adres en een code: typ die één keer op je telefoon, terwijl die op dezelfde wifi zit als je computer. Gebruik dit niet op openbare wifi.')}</span>
        <//>
      </ol>
      <p class="tiny faint" style="margin:6px 0 0">${t('Eerlijk: AutoCAN leest alleen en zet standaard niets aan je auto om. Kijk bij twijfel altijd naar de lampjes op je dashboard.')}</p>
    </div>
  <//>`;
}

/** A closed version for people who already know the way (Verbinden in Expert mode). */
export function StartGuideFold() {
  return html`<${Disclosure} summary=${t('Hoe sluit ik een adapter aan? Stappen voor kabel, Bluetooth en wifi')}>
    <${StartGuide} title=${t('Aan de slag')} />
  <//>`;
}

/** What a screen shows to someone who has not connected a car yet: the full guide the first time, a closed fold afterwards, nothing
 *  once a car is connected or scanned. `fold` forces the closed version (Expert mode). */
export function FirstRun({ fold = false }) {
  const s = useStore(appState);
  const connected = !!(s && s.conn && s.conn.state === 'connected');
  useEffect(() => { if (connected) savePref('startDone', true); }, [connected]);
  if (connected || (s && s.vehicle)) return null;
  return fold || loadPref('startDone', false) ? html`<${StartGuideFold} />` : html`<${StartGuide} />`;
}
