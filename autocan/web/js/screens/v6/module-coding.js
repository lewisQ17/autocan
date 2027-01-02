// Module tab Coderen (Expert): the existing coding screen for comfort modules; rijkritische modules stay closed (only recipes adapt them).
import { html, useState, useEffect } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import { get } from '../../api.js';
import { Sec, go, enc } from './common.js';
import { CriticalCoding } from '../v7/critcoding.js';

const explain = () => t('Coderen = instellingen in de module zelf veranderen, bv. welke opties de auto heeft (proxi, variantcodering). AutoCAN maakt eerst altijd een back-up, controleert achteraf en kan het ongedaan maken.');
const critExplain = () => t('Dit is een rijkritische module (motor, bak, remmen, stuur, airbag, radar of camera). Coderen mag, op eigen risico, alleen door jou in de app en met een tweede bevestiging. AutoCAN maakt eerst een back-up, leest terug en kan het ongedaan maken.');

export function CodingTab({ mod }) {
  useProps({ title: t('{name}: coderen', { name: mod.name }), explain_nl: mod.critical ? critExplain() : explain(),
    groups: [{ h: t('Coderen'), rows: [[t('Rijkritisch'), mod.critical ? t('ja') : t('nee')], [t('Coderen'), mod.critical ? t('met tweede bevestiging') : t('mogelijk in Expert')]] }] }, [mod.key]);
  if (mod.critical) {
    return html`<div class="v6-pane"><${Sec} title=${t('Coderen')} />
      <div class="b-note warn"><p><b>${t('Rijkritische module.')}</b> ${t('Je kan hier coderen op eigen risico, met een tweede bevestiging. Servicefuncties met een recept blijven de veiligere weg.')}</p>
      <p><a href="#" onClick=${(e) => { e.preventDefault(); go(`module?key=${enc(mod.key)}&tab=service`); }}>${t('Naar Service voor deze module')}</a></p></div>
      <${CriticalCoding} mod=${mod} /></div>`;
  }
  return html`<${Comfort} mod=${mod} />`;
}

/** A comfort module. The built-in catalogue is about one car; on any other make you change a value you know yourself, or one you learned. */
function Comfort({ mod }) {
  const [own, setOwn] = useState(null);
  useEffect(() => { get('/api/coding/catalog').then((c) => setOwn(c.applies === false), () => setOwn(false)); }, [mod.key]);
  if (own === null) return html`<div class="b-empty">${t('Laden…')}</div>`;
  if (!own) return html`<div class="v6-pane v6-coding"><${Sec} title=${t('Coderen')}><span>${mod.name}</span></${Sec}><${Embedded} /></div>`;
  return html`<div class="v6-pane v6-coding">
    <p class="d">${t('Weet je nog niet welk nummer je nodig hebt? Laat AutoCAN het vinden: lees uit, verander één ding in de auto en lees opnieuw.')}
      ${' '}<a href="#functions?leer=1">${t('Leer wat een instelling doet')}</a></p>
    <${CriticalCoding} mod=${mod} own=${true} /></div>`;
}

let cached = null;
function Embedded() {
  const [C, setC] = useState(() => cached);
  const [err, setErr] = useState(false);
  useEffect(() => {
    if (cached) return undefined;
    let alive = true;
    import('../coding.js').then((m) => { cached = m.CodingScreen; if (alive) setC(() => cached); }, (e) => { console.error('coderen niet geladen', e); if (alive) setErr(true); });
    return () => { alive = false; };
  }, []);
  if (err) return html`<div class="b-note err">${t('Het codeerscherm kon niet geladen worden. Herlaad de pagina.')}</div>`;
  if (!C) return html`<div class="b-empty">${t('Laden…')}</div>`;
  return html`<${C} />`;
}
