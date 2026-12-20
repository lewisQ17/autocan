// 'Wat betekent dit?': one-tap plain-Dutch explanations usable on any screen, plus the searchable glossary.
// General automotive terminology only; car-specific facts belong in the knowledge base, not here.
import { html, useState } from './lib.js';
import { Icon } from './icons.js';
import { createStore, useStore } from './store.js';
import { Card, Btn, SearchInput, Empty, Sheet } from './ui.js';
import { t, getLang } from './i18n.js';

export const GLOSSARY = {
  foutcode: { t: 'Foutcode', x: 'Een code die de auto zelf bewaart als een onderdeel niet doet wat het hoort te doen, bijvoorbeeld P0420. Een code zegt waar de auto een probleem ziet, niet altijd wat er kapot is.' },
  motorlampje: { t: 'Motorlampje', x: 'Het oranje motorsymbool op je dashboard. Het gaat aan als de auto een probleem met de motor of uitlaatgassen bevestigt. Knippert het, rij dan rustig en laat het snel nakijken.' },
  accu: { t: 'Accu', x: 'De batterij die de auto start en de elektronica voedt als de motor uit staat. Motor uit hoort rond 12,4 tot 12,7 volt te staan; met draaiende motor is 13,5 tot 14,7 volt normaal.' },
  dynamo: { t: 'Dynamo', x: 'Laadt de accu op terwijl de motor draait en voedt de elektronica onderweg.' },
  koelvloeistof: { t: 'Koelvloeistof', x: 'De vloeistof die de motor koel houdt. Warme motor: ongeveer 85 tot 105 °C. Veel heter betekent stoppen en laten nakijken.' },
  olietemperatuur: { t: 'Olietemperatuur', x: 'Hoe warm de motorolie is. Olie warmt trager op dan koelvloeistof, dus rij pas stevig als de olie op temperatuur is.' },
  toerental: { t: 'Toerental', x: 'Hoe snel de motor draait, in toeren per minuut (tpm).' },
  turbodruk: { t: 'Turbodruk', x: 'Hoeveel extra lucht een turbo in de motor perst. Hoe hoger, hoe meer vermogen de motor op dat moment levert.' },
  klop: { t: 'Klop (indirect)', x: 'Klop is ongewenst te vroeg ontbranden in de motor. AutoCAN meet klop niet rechtstreeks: het leidt het af uit hoeveel de ontsteking wordt teruggenomen. Het blijft dus een schatting.' },
  verbruik: { t: 'Verbruik', x: 'Hoeveel brandstof de motor gebruikt, geschat uit andere waarden. Het kan afwijken van je echte verbruik aan de pomp.' },
  readiness: { t: 'Keuringstests', x: 'Tests die de auto tijdens het rijden van zichzelf doet. Na het wissen van foutcodes of het loskoppelen van de accu moeten ze opnieuw lopen, wat meestal enkele ritten duurt.' },
  keuring: { t: 'Keuring', x: 'De technische controle. AutoCAN kijkt alleen naar wat de boordcomputer meldt, niet naar remmen, banden of schade.' },
  obd: { t: 'OBD-poort', x: 'De aansluiting in je auto (meestal onder het stuur) waar een adapter in past. Daarlangs lees je foutcodes en waarden uit.' },
  adapter: { t: 'Adapter', x: 'Het kleine toestel dat je in de OBD-poort steekt en dat met AutoCAN praat via USB, Bluetooth of wifi.' },
  can: { t: 'CAN-bus', x: 'Het interne netwerk waarmee de modules van de auto berichten uitwisselen. In Eenvoudig zie je hier niets van.' },
  ecu: { t: 'Module', x: 'Een kleine computer in de auto die één deel regelt, zoals motor, remmen of portieren.' },
  vin: { t: 'Chassisnummer (VIN)', x: 'Het unieke nummer van je auto, 17 tekens lang. Het staat op je inschrijvingsbewijs.' },
  freeze: { t: 'Momentopname', x: 'De waarden die de auto bewaarde op het moment dat een fout optrad: bijvoorbeeld snelheid en temperatuur toen.' },
  stft: { t: 'Brandstofcorrectie', x: 'Hoeveel de motorcomputer de brandstof bijstelt ten opzichte van het plan. Dicht bij 0 % is normaal.' },
  lambda: { t: 'Lambda', x: 'Geeft aan of het mengsel van lucht en brandstof klopt. 1,0 is de ideale verhouding.' },
  schatting: { t: 'Schatting', x: 'Deze waarde is berekend uit andere waarden en niet rechtstreeks gemeten. Ze kan afwijken van de werkelijkheid.' },
  onbekend: { t: 'Onbekend', x: 'AutoCAN heeft hier geen betrouwbare waarde voor. We vullen dan bewust niets in in plaats van te gokken.' },
  noodstop: { t: 'Noodstop', x: 'Zet met één tik alle scripts en acties meteen uit. Opheffen kan alleen door jou, en pas als de auto veilig staat.' },
  expert: { t: 'Expert-modus', x: 'Toont technische zaken zoals CAN-berichten, modules en ruwe waarden. Eenvoudig toont alleen wat een autobezitter nodig heeft.' },
  richtwaarde: { t: 'Richtwaarde', x: 'Een gebruikelijk bereik voor een gezonde auto, geen grens van de fabrikant. Een waarde net buiten het bereik is niet meteen een probleem; ze is een reden om beter te kijken, niet om te schrikken.' },
  dpf: { t: 'Roetfilter (DPF)', x: 'Een filter in de uitlaat van een dieselauto dat roetdeeltjes opvangt. Het raakt langzaam vol en brandt zichzelf regelmatig schoon. Dat schoonbranden heet regeneratie.' },
  regeneratie: { t: 'Regeneratie van het roetfilter', x: 'Het roetfilter brandt het opgevangen roet weg door de uitlaat heel heet te maken (ongeveer 550 tot 650 °C). De auto doet dat zelf, meestal tijdens het rijden. Je kunt het merken aan een ventilator die blijft draaien, een iets hoger toerental of verbruik. Lukt het niet omdat je alleen korte ritjes rijdt, dan kan het roetfilterlampje aangaan: een langere rit op constante snelheid helpt dan vaak. AutoCAN start geen regeneratie.' },
  sgw: { t: 'Security Gateway (SGW)', x: 'Een beveiligde poort tussen de OBD-poort en de modules van de auto, bij auto\'s van sommige merken, vooral uit de FCA-groep, vanaf ongeveer modeljaar 2018. Bij veel andere merken bestaat dit niet. Lezen kan meestal, maar foutcodes wissen of iets instellen wordt tegengehouden tot je je aanmeldt met een erkend diagnoseapparaat of een speciale kabel (bypass) gebruikt. AutoCAN omzeilt de gateway niet.' },
  tweedecan: { t: 'Tweede CAN-bus (pinnen 12 en 13)', x: 'Naast de gewone diagnosebus heeft de OBD-poort bij sommige auto\'s een tweede snelle bus op de pinnen 12 en 13. Een bypass voor een Security Gateway moet die ook doorgeven. Een gewone Bluetooth- of wifi-adapter heeft maar één bus en kan die tweede niet lezen.' },
  merkspecifiek: { t: 'Algemeen versus merkspecifiek', x: 'Elke auto spreekt twee talen met een diagnoseadapter: een algemene (OBD-II, voor de uitlaat en motor) en een eigen taal van het merk voor alle andere modules. Een goedkope adapter met een algemene app leest vooral de eerste.' },
  agent: { t: 'Agent', x: 'Een extern programma dat AutoCAN mag gebruiken. Het kan alleen wat jij hier toestaat, en alles wat het doet wordt gelogd.' },
};

export const helpTerm = createStore(null, 'help');
export function openHelp(term) { helpTerm.set(term); }

function lookup(term) {
  if (!term) return null;
  if (typeof term === 'object') return term.x ? term : null;
  return GLOSSARY[term] || null;
}

/** Inline "wat betekent dit?" button. term = glossary key, or {t, x} for text that comes with the value. */
export function Help({ term, label = 'wat betekent dit?', icon }) {
  if (!lookup(term)) return null;   // an explanation we do not have stays absent
  const title = lookup(term).t;
  return html`<button type="button" class=${`help-link ${icon ? 'ic-only' : ''}`} aria-label=${t('Wat betekent {term}?', { term: t(title) })} title=${t('Wat betekent dit?')}
    onClick=${(e) => { e.stopPropagation(); e.preventDefault(); openHelp(term); }}>
    ${icon ? html`<${Icon} name="info" size=${15} />` : t(label)}
  </button>`;
}

/** Mounted once by the shell: shows the explanation for whichever Help was tapped. */
export function HelpHost() {
  const term = useStore(helpTerm);
  const e = lookup(term);
  return html`<${Sheet} open=${!!e} onClose=${() => helpTerm.set(null)} label=${t('Wat betekent dit?')}>
    ${e && html`<div class="col" style="gap:10px">
      <div class="more-h" style="margin:0">${t('Wat betekent dit?')}</div>
      <h2 style="margin:0;font:600 20px/1.25 var(--display)">${t(e.t)}</h2>
      <p class="muted" style="margin:0">${t(e.x)}</p>
      <div class="row"><span class="grow"></span><${Btn} kind="primary" onClick=${() => helpTerm.set(null)}>${t('Begrepen')}<//></div>
    </div>`}
  <//>`;
}

export function GlossaryScreen() {
  const [q, setQ] = useState('');
  const term = q.trim().toLowerCase();
  const items = Object.entries(GLOSSARY).filter(([k, v]) => !term || `${k} ${v.t} ${v.x} ${t(v.t)} ${t(v.x)}`.toLowerCase().includes(term))
    .sort((a, b) => t(a[1].t).localeCompare(t(b[1].t), getLang() === 'en' ? 'en' : 'nl'));
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Woordenlijst')}</h1><p>${t('Alle moeilijke woorden, in gewone taal.')}</p></div></div>
    <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek een woord…')} />
    <${Card} flush>
      ${items.length ? html`<div class="list">${items.map(([k, v]) => html`<div class="li" key=${k}><div class="col" style="gap:2px"><span class="t">${t(v.t)}</span><span class="s">${t(v.x)}</span></div></div>`)}</div>`
        : html`<${Empty} icon="search" title=${t('Niets gevonden')}>${t('Probeer een ander woord.')}<//>`}
    <//>
  </div>`;
}
