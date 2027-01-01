// Workshop help without the car: connectors and wiring tests (Foutcodes), calibration list and jobs without a tool (Servicefuncties).
import { html, useState, useEffect } from '../../lib.js';
import { get, put, attempt } from '../../api.js';
import { Card, Disclosure, Seg } from '../../ui.js';
import { t } from '../../i18n.js';
import { Sources } from './knowledge_car.js';

const V = '/api/v9/knowledge';
const KNOWN = () => ({ 2: t('J1850 plus (oude Amerikaanse auto\'s)'), 4: t('Massa van de carrosserie'), 5: t('Massa voor de signalen'), 6: t('CAN hoog'), 7: t('K-lijn (oudere auto\'s)'), 10: t('J1850 min (oude Ford)'),
  14: t('CAN laag'), 15: t('L-lijn (oudere auto\'s)'), 16: t('Plus van de accu, altijd aan') });
const TRUCK = () => [['A', t('Massa')], ['B', t('Plus van de accu, altijd aan')], ['C', t('CAN hoog (J1939)')], ['D', t('CAN laag (J1939)')], ['E', t('Afscherming van de CAN')], ['F', t('J1708 hoog (ouder)')], ['G', t('J1708 laag (ouder)')], ['H', t('Vrij voor de fabrikant')], ['J', t('Vrij voor de fabrikant')]];

/** The 16 pin socket in the car, seen from the front. Own drawing. */
export function Plug({ sel, onPick }) {
  const known = KNOWN();
  return html`<svg viewBox="0 0 340 130" role="group" aria-label=${t('OBD-poort met 16 pinnen, gezien van voren')} style="width:100%;max-width:420px;height:auto">
    <path d="M14 10 H326 L306 120 H34 Z" fill="none" stroke="var(--text-3)" stroke-width="2" stroke-linejoin="round" />
    ${Array.from({ length: 16 }, (_, i) => {
      const pin = i + 1, x = 50 + (i % 8) * 34.3, y = i < 8 ? 38 : 88, on = sel === pin;
      return html`<g key=${pin} role="button" tabindex="0" aria-pressed=${String(on)} aria-label=${t('Pin {n}: {what}', { n: pin, what: known[pin] || t('per merk anders') })} style="cursor:pointer"
        onClick=${() => onPick(pin)} onKeyDown=${(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(pin); } }}>
        <rect x=${x - 15} y=${y - 19} width="30" height="38" rx="4" fill=${on ? 'var(--accent)' : 'transparent'} stroke=${known[pin] ? 'var(--text-2)' : 'var(--line)'} stroke-width="1.5" />
        <text x=${x} y=${y + 5} text-anchor="middle" font-size="14" fill=${on ? 'var(--bg)' : known[pin] ? 'var(--text)' : 'var(--text-3)'}>${pin}</text></g>`;
    })}
  </svg>`;
}

const Steps = ({ list }) => html`<ol class="small" style="margin:0;padding-left:20px">${list.map((x, i) => html`<li key=${i} style="margin-bottom:4px">${x}</li>`)}</ol>`;
const TESTS = () => ({
  stekker: [[t('Spanning op de stekker'), [t('Zet de multimeter op gelijkspanning, 20 volt.'), t('Zwart op pin 4, rood op pin 16: ongeveer de spanning van de accu, ook met het contact uit. Niets: kijk de zekering na, vaak die van de aansteker.'), t('Zwart op pin 5, rood op pin 16: hetzelfde getal. Wijkt het af, dan is een massa slecht.')]],
    [t('CAN-netwerk meten'), [t('Zet het contact uit, wacht tien minuten en maak de accu los.'), t('Meet de weerstand tussen pin 6 en pin 14.'), t('Ongeveer 60 ohm is goed: twee weerstanden van 120 ohm naast elkaar.'), t('Ongeveer 120 ohm: er mist een eindweerstand, of een draad is onderbroken.'), t('Bijna 0 ohm: de twee draden raken elkaar. Heel hoog: beide draden zijn los.'),
      t('Zit er een gateway achter de stekker, dan zegt deze meting alleen iets over het stukje tot daar.')]],
    [t('K-lijn bij oudere auto\'s'), [t('Contact aan, zwart op pin 4, rood op pin 7: bijna de spanning van de accu in rust.'), t('Blijft het 0 volt, dan is de lijn kortgesloten naar massa. Een radio van een ander merk kan dat geven.')]]],
  draad: [[t('Voeding van 5 volt'), [t('Maak de stekker van de sensor los en zet het contact aan.'), t('Meet tussen de voedingspin en de massa van de accu: 4,8 tot 5,2 volt.'), t('Te laag: maak andere sensoren op dezelfde voeding een voor een los. Komt de spanning terug, dan was die sensor of zijn draad de oorzaak.')]],
    [t('Massa onder belasting'), [t('Laat de stroomkring werken, bijvoorbeeld lampen aan of motor draaiend.'), t('Meet de spanning tussen de massapin van het onderdeel en de min van de accu.'), t('Minder dan 0,1 volt is goed. Meer dan 0,3 volt: maak het massapunt schoon en vast.')]],
    [t('Kortsluiting naar massa of plus'), [t('Maak de draad aan beide kanten los en zet het contact uit.'), t('Meet de weerstand tussen de draad en massa: die hoort oneindig te zijn.'), t('Zet het contact aan en meet de spanning op de losse draad: die hoort 0 volt te zijn.')]],
    [t('Onderbroken draad'), [t('Maak de draad aan beide kanten los.'), t('Meet de weerstand van het ene naar het andere eind: minder dan 1 ohm.'), t('Beweeg de kabelboom tijdens het meten. Verspringt het getal, dan zit de breuk daar.'), t('Een meter zegt niet alles: een draad met één heel adertje meet goed maar kan geen stroom leveren. Meet dan de spanning onder belasting.')]]],
});

export function WiringHelp() {
  const [pin, setPin] = useState(16);
  const [tab, setTab] = useState('stekker');
  return html`<section class="card" id="draden-nameten"><${Disclosure} summary=${html`<span class="col" style="align-items:flex-start"><b>${t('Stekker en draden nameten')}</b><span class="small muted">${t('Geen verbinding, of een code die naar bedrading wijst')}</span></span>`}>
    <div class="col" style="gap:14px">
      <p class="small muted" style="margin:0">${t('Meet nooit aan gele stekkers van airbags of aan oranje kabels van een elektrische auto. Steek geen dikke meetpen in een stekker: dan maakt ze daarna geen contact meer.')}</p>
      <${Seg} label=${t('Wat meten?')} value=${tab} onChange=${setTab} options=${[{ value: 'stekker', label: t('Stekker') }, { value: 'draad', label: t('Draad of sensor') }, { value: 'truck', label: t('Vrachtwagen') }]} />
      ${tab === 'stekker' && html`<div class="col" style="gap:6px"><${Plug} sel=${pin} onPick=${setPin} />
        <p class="small" style="margin:0" aria-live="polite"><b>${t('Pin {n}', { n: pin })}</b> ${KNOWN()[pin] || t('per merk anders')}</p></div>`}
      ${tab === 'truck' ? html`<table class="tbl small"><caption class="small muted" style="text-align:left;padding-bottom:6px">${t('Ronde stekker met 9 pinnen (J1939)')}</caption><tbody>${TRUCK().map(([p, x]) => html`<tr key=${p}><th scope="row" style="width:40px">${p}</th><td>${x}</td></tr>`)}</tbody></table>
        <p class="small muted" style="margin:0">${t('Tussen C en D meet je met de accu los ook ongeveer 60 ohm.')}</p>`
        : TESTS()[tab].map(([h, list]) => html`<div key=${h}><h4 style="margin:0 0 4px">${h}</h4><${Steps} list=${list} /></div>`)}
      <p class="tiny faint" style="margin:0">${t('Algemene werkplaatskennis en de openbare indeling van de stekker. Kleuren en pinnen van een onderdeel staan in het schema van de fabrikant.')}</p>
    </div><//></section>`;
}

/** Jobs that need no tool at all: through the dashboard or the pedals, per make with their source. */
export function Procedures() {
  const [d, setD] = useState(null);
  const [make, setMake] = useState('');
  useEffect(() => { get(`${V}/procedures`).then((r) => { setD(r); const mine = r.items.find((x) => x.mine); setMake(mine ? mine.make : ''); }, (e) => console.debug('zonder toestel', e.message)); }, []);
  if (!d || !d.items.length) return null;
  const makes = [...new Set(d.items.map((x) => x.make))].sort();
  const years = (y) => (y ? t('{a} tot {b}', { a: y[0], b: y[1] }) : '');
  return html`<div style="margin:0 0 12px"><${Card}><${Disclosure} summary=${html`<b>${t('Zonder toestel, via het dashboard')}</b>`}>
    <div class="col" style="gap:12px">
      <label class="row wrap small" style="gap:8px"><span>${t('Merk')}</span><select class="inp" style="width:auto" value=${make} onChange=${(e) => setMake(e.currentTarget.value)}><option value="">${t('Kies je merk')}</option>${makes.map((m) => html`<option key=${m} value=${m}>${m}</option>`)}</select></label>
      ${d.items.filter((x) => x.make === make).map((x, i) => html`<div class="col" style="gap:3px" key=${i}><span class="small"><b>${x.title_nl}</b> <span class="faint">${[x.models.join(', '), years(x.years)].filter(Boolean).join(' · ')}</span></span>
        <${Steps} list=${x.steps_nl} />${x.note_nl && html`<span class="small muted">${x.note_nl}</span>`}<${Sources} list=${x.sources} /></div>`)}
      ${!make && html`<p class="small muted" style="margin:0">${t('We tonen alleen wat in een handleiding staat die we zelf gelezen hebben.')}</p>`}
    </div><//><//></div>`;
}

/** What to check when a camera, radar, steering sensor or headlight was touched. The ticks go into the workshop report. */
export function CalibrationList() {
  const [d, setD] = useState(null);
  const [sel, setSel] = useState('camera');
  useEffect(() => { get(`${V}/adas`).then(setD, (e) => console.debug('rijhulp', e.message)); }, []);
  if (!d) return null;
  const s = d.systems.find((x) => x.id === sel) || d.systems[0];
  const tick = async (id) => {
    const done = d.done.includes(id) ? d.done.filter((x) => x !== id) : [...d.done, id];
    const r = await attempt(() => put(`${V}/adas`, { done }));
    if (r !== undefined) setD({ ...d, done: r.done });
  };
  const Ticks = ({ group }) => html`<div class="col" style="gap:0">${s.tasks.filter((x) => x.group === group).map((x) => html`<label class="small" key=${x.id} style="display:flex;align-items:center;gap:10px;min-height:36px;cursor:pointer"><input type="checkbox" style="flex:none" checked=${d.done.includes(x.id)} onChange=${() => tick(x.id)} /><span>${x.text_nl}</span></label>`)}</div>`;
  return html`<div style="margin:0 0 12px"><${Card}><${Disclosure} summary=${html`<b>${t('Camera, radar en koplampen na herstelling')}</b>`}>
    <div class="col" style="gap:12px">
      <p class="small muted" style="margin:0">${d.intro_nl}</p>
      <label class="row wrap small" style="gap:8px"><span>${t('Onderdeel')}</span><select class="inp" style="width:auto;max-width:100%" value=${sel} onChange=${(e) => setSel(e.currentTarget.value)}>${d.systems.map((x) => html`<option key=${x.id} value=${x.id}>${x.title_nl}</option>`)}</select></label>
      <div><h4 style="margin:0 0 4px">${t('Nodig als')}</h4><ul class="small" style="margin:0;padding-left:18px">${s.when_nl.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul></div>
      <div><h4 style="margin:0 0 4px">${t('Eerst in orde')}</h4><${Ticks} group="before" /></div>
      <div><h4 style="margin:0 0 4px">${t('Zo gaat het instellen')}</h4><p class="small" style="margin:0">${s.static_nl}</p><p class="small" style="margin:4px 0 0">${s.dynamic_nl}</p></div>
      <div><h4 style="margin:0 0 4px">${t('Daarna controleren')}</h4><${Ticks} group="after" /></div>
      ${s.codes.length > 0 && html`<p class="small muted" style="margin:0">${t('Codes die hierbij horen')}: <span class="mono">${s.codes.join(' ')}</span></p>`}
      <p class="tiny faint" style="margin:0">${d.source_nl} ${d.car ? t('De vinkjes zijn voor {name} en komen in het werkplaatsrapport.', { name: d.car }) : t('De vinkjes komen in het werkplaatsrapport.')}</p>
    </div><//><//></div>`;
}
