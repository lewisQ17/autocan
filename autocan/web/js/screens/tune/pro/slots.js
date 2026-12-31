// Where the pro parts of Tunen live in the existing tabs (docs/V5.md). Every part loads on demand, so a part that fails to load only
// loses itself: Overzicht, Kaarten and Logs keep working. The backend decides what is allowed; nothing here is a safety rule.
//   Overzicht: Eerste test op je auto (first card) · Checksums and Formaten under the images
//   Kaarten:   Kaartzoeker and Pro-editor (with compare) under the table list
//   Logs:      Sensoren and Dyno under the logs
//   Own tabs:  Signalen (unknown manufacturer values) and Werkplaats (customers, vehicles, file history)
import { html, useState, useEffect } from '../../../lib.js';
import { Card, Seg, Note, Disclosure, Field } from '../../../ui.js';
import { PRO_NAMES } from '../../../names.js';
import { get } from '../../../api.js';
import { T, list, useSel, useProfile, refreshTune, errText, setSel } from '../common.js';
import { categoryName, roleName } from '../pure.js';
import { t } from '../../../i18n.js';

const LOADERS = {
  firsttest: [() => import('./firsttest.js'), 'FirstTest'],
  mapfind: [() => import('./mapfind.js'), 'MapFinder'],
  editor: [() => import('./editor.js'), 'ProEditor'],
  formats: [() => import('./formats.js'), 'default'],
  checksums: [() => import('./checksums.js'), 'default'],
  sensors: [() => import('./sensors.js'), 'SensorsPanel'],
  dyno: [() => import('./dyno.js'), 'DynoPanel'],
  signals: [() => import('./discover.js'), 'DiscoverScreen'],
  workshop: [() => import('./workshop.js'), 'Workshop'],
  extwrite: [() => import('./extwrite.js'), 'ExtWrite'],
  ownread: [() => import('./ownread.js'), 'OwnRead'],
  hex: [() => import('../tt/defs.js'), 'HexView'],
  defedit: [() => import('../tt/defs.js'), 'DefEditor'],
  switches: [() => import('../tt/files.js'), 'Switches'],
  takeover: [() => import('../tt/files.js'), 'TakeOver'],
  versions: [() => import('../tt/files.js'), 'Versions'],
  logview: [() => import('../tt/logs.js'), 'LogView'],
};
const cache = {};

/** One pro part, loaded on demand: <ProSlot part="checksums" image=${imageObj} /> (Overzicht parts get the image object {id, label, size}). */
export function ProSlot({ part, ...props }) {
  const [st, setSt] = useState(() => cache[part] || null);
  useEffect(() => {
    if (cache[part]) { setSt(cache[part]); return undefined; }
    let alive = true;
    const [load, name] = LOADERS[part] || [];
    if (!load) { setSt({ error: true }); return undefined; }
    load().then((m) => { cache[part] = m[name] ? { C: m[name] } : { error: true }; if (alive) setSt(cache[part]); })
      .catch((e) => { console.error(`pro-onderdeel ${part} kon niet laden`, e); cache[part] = { error: true }; if (alive) setSt(cache[part]); });
    return () => { alive = false; };
  }, [part]);
  if (st && st.C) return html`<${st.C} ...${props} />`;
  if (st && st.error) return html`<${Note} level="warn" title=${t('Dit onderdeel kon niet laden')}>${t('De rest van Tunen blijft werken. Herlaad de pagina of start AutoCAN opnieuw.')}<//>`;
  return html`<div class="prog ind" data-pro-loading=${part}><i></i></div>`;
}

/** Overzicht, first card: the read-only first test on your car. Folded open the first time, a click away afterwards. */
export function OverviewFirstTest() {
  return html`<${Card} title=${t(PRO_NAMES.eersteTest)} icon="flask" sub=${t('Alleen lezen: kan AutoCAN met deze auto praten, en wat ziet het?')} id="tune-eerste-test">
    <${Disclosure} summary=${t('Start of bekijk de eerste test')}><${ProSlot} part="firsttest" /><//>
  <//>`;
}

/** Overzicht, under the images: checksums and file formats for the selected image. */
export function OverviewPro() {
  const sel = useSel();
  const [part, setPart] = useState('checksums');
  if (!sel.base.loaded) return null;
  return html`<${Card} title=${t('Gereedschap voor beelden')} icon="layers" sub=${sel.imageObj ? t('Voor {beeld}', { beeld: sel.imageObj.label || t('het gekozen beeld') }) : t('Importeer eerst een beeld')}>
    <${Seg} label=${t('Gereedschap')} value=${part} onChange=${setPart} options=${[{ value: 'checksums', label: t(PRO_NAMES.checksums) }, { value: 'formats', label: t(PRO_NAMES.formaten) }]} />
    <div style="margin-top:12px">
      ${part === 'checksums' ? html`<${ProSlot} part="checksums" image=${sel.imageObj || null} />` : html`<${ProSlot} part="formats" image=${sel.imageObj || null} onImported=${() => refreshTune()} />`}
    </div>
  <//>`;
}

/** Pick what the pro editor opens: a group of tables (same category or role) or one table. Forbidden tables never show up. */
function EditorChooser({ sel }) {
  const [opts, setOpts] = useState(null);
  const [err, setErr] = useState(null);
  const [pick, setPick] = useState('');
  const profile = useProfile(sel.base);                       // the same profile choice as the table editor: "standaard" allows no change at all
  const profiles = (sel.base.status && sel.base.status.profiles) || [];
  useEffect(() => {
    let alive = true;
    setOpts(null); setErr(null); setPick('');
    const q = `image=${encodeURIComponent(sel.image)}&def=${encodeURIComponent(sel.def)}`;
    Promise.all([get(`/api/tune/pro/editor/packs?${q}`), T.tables(sel.image, sel.def)]).then(([packs, tables]) => {
      if (!alive) return;
      const groups = list(packs).map((p) => ({ value: `pack:${p.id}`, label: t('{naam} ({n} tabellen samen)', { naam: p.kind === 'rol' ? roleName(p.key) : categoryName(p.key), n: p.tables.length }) }));
      const singles = list(tables).filter((t) => !t.forbidden).map((t) => ({ value: `table:${t.name}`, label: t.name }));
      setOpts([...groups, ...singles]);
    }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [sel.image, sel.def]);
  if (err) return html`<${Note} level="warn" title=${t('Tabellen niet te lezen')}>${errText(err)}<//>`;
  if (!opts) return html`<div class="prog ind"><i></i></div>`;
  if (!opts.length) return html`<${Note} level="info" title=${t('Niets om te bewerken')}>${t('Deze definitie heeft geen tabellen die je mag aanpassen.')}<//>`;
  const images = (sel.base.images || []);
  const props = pick.startsWith('pack:') ? { pack: pick.slice(5) } : pick ? { tables: [pick.slice(6)] } : null;
  return html`<div class="stack" style="gap:12px">
    <${Field} label=${t('Wat wil je bewerken?')}><select class="inp" value=${pick} onChange=${(e) => setPick(e.currentTarget.value)} aria-label=${t('Groep of tabel voor de pro-editor')}>
      <option value="">${t('Kies een groep of een tabel')}</option>
      ${opts.map((o) => html`<option key=${o.value} value=${o.value}>${o.label}</option>`)}
    </select><//>
    <${Field} label=${t('Profiel voor de grenzen')} help=${t('Bij Standaard is geen enkele wijziging toegestaan. Kies het profiel dat past bij wat je wilt doen; AutoCAN meet je wijzigingen tegen de grenzen van dat profiel en tegen je stock-beeld.')}>
      <select class="inp" value=${profile} onChange=${(e) => setSel({ profile: e.currentTarget.value })} aria-label=${t('Profiel voor de grenzen')} data-tune-profile>
        ${profiles.map((p) => html`<option key=${p.id} value=${p.id}>${p.title_nl}</option>`)}${!profiles.length && html`<option value=${profile}>${profile}</option>`}</select><//>
    ${props && html`<${ProSlot} part="editor" key=${`${sel.image}|${sel.def}|${pick}`} image=${sel.image} def=${sel.def} images=${images} profile=${profile} onApplied=${() => refreshTune()} ...${props} />`}
  </div>`;
}

/** Kaarten, under the table list: find maps without a definition, the pro editor, and the file tools. */
export function MapsPro({ sel }) {
  const [part, setPart] = useState(sel && sel.def ? 'editor' : 'mapfind');
  const image = sel && sel.image;
  const ready = image && sel.def;
  const needsDef = part === 'editor' || part === 'switches' || part === 'takeover';
  return html`<${Card} title=${t('Pro-gereedschap')} icon="wrench" sub=${t('Zoeken, bewerken, definities, hex en versies')} id="tune-kaarten-pro">
    <${Seg} label=${t('Pro-gereedschap')} value=${part} onChange=${setPart} options=${[{ value: 'mapfind', label: t(PRO_NAMES.kaartzoeker) }, { value: 'editor', label: t(PRO_NAMES.proEditor) },
      { value: 'defedit', label: t('Definities') }, { value: 'hex', label: t('Hex') }, { value: 'switches', label: t('Schakelaars') }, { value: 'takeover', label: t('Overnemen') }, { value: 'versions', label: t('Versies') }]} />
    <div style="margin-top:12px">
      ${part === 'mapfind' && html`<${ProSlot} part="mapfind" />`}
      ${needsDef && !ready && html`<${Note} level="info" title=${t('Eerst een beeld en een kaartdefinitie')}>${t('Dit onderdeel werkt op de tabellen van een kaartdefinitie. Geen definitie? Gebruik de {zoeker} of begin er een bij Definities.', { zoeker: t(PRO_NAMES.kaartzoeker) })}<//>`}
      ${part === 'editor' && ready && html`<${EditorChooser} sel=${sel} />`}
      ${image && (part === 'defedit' || part === 'hex' || part === 'versions') && html`<${ProSlot} part=${part} key=${part} sel=${sel} />`}
      ${ready && (part === 'switches' || part === 'takeover') && html`<${ProSlot} part=${part} key=${part} sel=${sel} />`}
    </div>
  <//>`;
}

/** Logs, under the logs: external sensors and the dyno estimate. */
export function LogsPro() {
  return html`<${Disclosure} summary=${t('{sensoren} en {dyno}', { sensoren: t(PRO_NAMES.sensoren), dyno: t(PRO_NAMES.dyno) })}>
    <div class="stack" style="gap:12px" data-tune-logs-pro>
      <${ProSlot} part="sensors" />
      <${ProSlot} part="dyno" />
    </div>
  <//>`;
}

/** Tab Signalen: find what unknown manufacturer values (DIDs) mean. */
export function TuneSignals() {
  return html`<div class="page" data-tune="signalen">
    <div class="ph"><div><h1>${t(PRO_NAMES.signalen)}</h1><p>${t('Zoek uit wat onbekende waarden van de motorcomputer betekenen: AutoCAN leest ze alleen, legt ze naast bekende signalen en stelt voor wat ze waarschijnlijk zijn. Jij bevestigt.')}</p></div></div>
    <${ProSlot} part="signals" />
  </div>`;
}

/** Tab Werkplaats: customers, vehicles, file history and jobs, for a tuner who works for others. */
export function TuneWorkshop() {
  return html`<div class="page" data-tune="werkplaats">
    <div class="ph"><div><h1>${t(PRO_NAMES.werkplaats)}</h1><p>${t('Klanten, voertuigen, welk bestand op welke auto stond en opdrachten. Alles blijft op deze computer; een AI ziet hier niets van.')}</p></div></div>
    <${ProSlot} part="workshop" />
  </div>`;
}
