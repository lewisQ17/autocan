// Tunen > Overzicht: what AutoCAN can and cannot do with this ECU (honest), the step plan, the files, and the legal note.
import { html, useState, useEffect } from '../../lib.js';
import { Card, Btn, Status, Note, Empty, Kv, Disclosure, Dialog } from '../../ui.js';
import { useExpert } from '../../widgets.js';
import { bytesText } from '../../format.js';
import { openTab } from '../../nav.js';
import { PickFile, SourceLinks } from '../export.js';
import { NAMES } from '../../names.js';
import { T, list, useTuneBase, refreshTune, exportImage, identOf, NOT_TESTED, LEGAL, when, toast, errText, LoadError, forgetMatches } from './common.js';
import { supportText, confName, shortId } from './pure.js';

import { OverviewFirstTest, OverviewPro, ProSlot } from './pro/slots.js';
import { t, tn, tc } from '../../i18n.js';
const SUPPORT_ROWS = [
  ['obd_read', 'Lezen via de OBD-poort'], ['obd_write', 'Schrijven via de OBD-poort'], ['bench', 'Op de werkbank (ECU uit de auto)'], ['boot', 'Via de bootmodus'],
];
const supportLvl = (v) => (v === true ? 'ok' : v === false ? 'off' : 'info');

function EcuCard({ status, onIdent }) {
  const expert = useExpert();
  const ident = status.ident;
  const fam = status.family;
  const [busy, setBusy] = useState(false);
  const run = async () => { setBusy(true); try { await onIdent(); } finally { setBusy(false); } };
  return html`<${Card} title=${t('Wat kan er bij jouw auto?')} icon="chip" sub=${t('Alleen lezen: dit schrijft niets naar de auto')}
    actions=${html`<${Btn} sm icon="search" busy=${busy} onClick=${run}>${ident ? t('Opnieuw herkennen') : t('ECU herkennen')}<//>`} id="tn-ecu">
    ${!ident && html`<${Empty} icon="chip" title=${t('Je ECU is nog niet herkend')}>${t('Sluit AutoCAN aan op de auto en tik op “ECU herkennen”. AutoCAN leest dan de gegevens van de motorcomputer en zoekt wat er voor die computer bekend is. Het jaar van de auto zegt niet welke computer erin zit, daarom lezen we het uit.')}<//>`}
    ${ident && html`<div class="stack">
      <${Kv} items=${[[t('Motorcomputer'), ident.supplier ? `${ident.supplier}${fam ? ` · ${fam.name}` : ''}` : fam ? fam.name : null], [t('Hardware'), ident.hardware], [t('Software'), ident.software],
        [t('Serienummer'), ident.serial], [t('Zekerheid van de herkenning'), confName(ident.family_confidence)]]} />
      ${!fam && html`<${Note} level="warn" title=${t('Geen bekende familie')}>${t('Deze ECU past bij geen familie in de lijst van AutoCAN. Je kan een beeld nog wel importeren en bekijken, maar AutoCAN weet niet wat er voor deze ECU bestaat.')}<//>`}
      ${fam && html`<div class="tn-fam">
        <div class="tn-cols">
          <div><h3 class="tn-h">${t('Wat AutoCAN zelf kan')}</h3>
            ${fam.autocan === 'volledig'
    ? html`<p class="small">${t('Lezen en schrijven met AutoCAN zelf, via een methode-plug-in. Dit geldt nu alleen voor de gesimuleerde ECU uit de demo.')}</p>`
    : html`<p class="small">${t('Een beeld')} <b>${t('importeren')}</b>${t(', de tabellen bekijken en uitleggen, wijzigingen controleren tegen grenzen, logs analyseren en het bewerkte bestand')} <b>${t('exporteren')}</b>${t('. Het eigenlijke lezen en schrijven van de ECU doet een gereedschap dat daarvoor gemaakt is.')}</p>`}
          </div>
          <div><h3 class="tn-h">${t('Wat een gereedschap moet doen')}</h3>
            ${fam.tools && fam.tools.length ? html`<p class="small">${fam.tools.join(', ')}.</p>` : html`<p class="small muted">${t('Geen gereedschap bekend.')}</p>`}
            <ul class="tn-sup">${SUPPORT_ROWS.map(([k, label]) => html`<li key=${k}><span class="muted small">${t(label)}</span><${Status} level=${supportLvl(fam[k])}>${supportText(fam[k])}<//></li>`)}</ul>
          </div>
        </div>
        ${fam.notes_nl && html`<p class="small muted" style="margin:0">${fam.notes_nl}</p>`}
        <div class="small"><span class="muted">${t('Bronnen ({zekerheid}):', { zekerheid: confName(fam.confidence).toLowerCase() })}</span> <${SourceLinks} sources=${fam.sources} /></div>
      </div>`}
      ${expert && ident.dids && html`<${Disclosure} summary=${t('Technisch: uitgelezen waarden (DID\'s)')}>
        <${Kv} items=${Object.entries(ident.dids).map(([k, v]) => [html`<span class="mono">${k}</span>`, html`<span class="mono">${v}</span>`])} />
      <//>`}
    </div>`}
  <//>`;
}

function Steps({ base, onGo }) {
  const hasImage = base.images.length > 0;
  const hasDef = base.defs.length > 0;
  const hasEdited = base.images.some((i) => i.source === 'edited');
  const steps = [
    { t: t('Lezen'), s: t('Haal het beeld uit de ECU met een gereedschap, of importeer het bestand dat je al hebt.'), done: hasImage },
    { t: t('Importeren'), s: t('Laad het beeld en een kaartdefinitie (XDF, A2L of RomRaider) in AutoCAN.'), done: hasImage && hasDef },
    { t: t('Profiel kiezen'), s: t('Bekijk een voorstel per doel en pas het toe als nieuw beeld. Je stock-beeld blijft ongemoeid.'), done: hasEdited, go: 'profielen' },
    { t: t('Controleren'), s: t('AutoCAN vergelijkt elke wijziging met je stock-beeld en met de grenzen.'), done: hasEdited, go: 'kaarten' },
    { t: t('Exporteren of schrijven'), s: t('Exporteer het bestand met een verslag van wat er veranderd is, of schrijf het met een gereedschap dat jouw ECU ondersteunt.'), done: false, go: 'overzicht' },
  ];
  return html`<${Card} title=${t('Stappenplan')} icon="list" sub=${t('Van lezen tot een bewerkt bestand')}>
    <ol class="tn-steps">${steps.map((s, i) => html`<li key=${i} class=${s.done ? 'done' : ''}>
      <span class="tn-n" aria-hidden="true">${s.done ? '✓' : i + 1}</span>
      <span class="col" style="gap:2px"><b>${s.t}</b><span class="small muted">${s.s}</span>
        ${s.go && s.go !== 'overzicht' && html`<span><${Btn} sm kind="ghost" onClick=${() => onGo(s.go)}>${s.go === 'profielen' ? t('Naar Profielen') : t('Naar Kaarten')}<//></span>`}</span>
      <span class="sr">${s.done ? t('Klaar') : t('Nog te doen')}</span>
    </li>`)}</ol>
  <//>`;
}

function Files({ base, defId }) {
  const [busy, setBusy] = useState(null);
  const [ask, setAsk] = useState(null);       // {kind: 'stock'|'delete', img}
  const [label, setLabel] = useState('');
  const [ecuIn, setEcuIn] = useState({ family: '', serial: '', hardware: '', software: '' });
  const ident = identOf(base);
  /** A tuning project (.ols) or map pack (.kp) brings images and tables at once, whichever button it came in by. */
  const tookProject = async (r) => {
    if (!Array.isArray(r.images)) return false;
    const d = r.definition;
    forgetMatches();
    toast('ok', r.images.length ? t('Project geladen: {b} beelden en {n} tabellen.', { b: r.images.length, n: d ? d.tables : 0 }) : t('Tabellenpakket geladen: {n} tabellen.', { n: d ? d.tables : 0 }));
    if (d && d.warnings && d.warnings.length) toast('warn', d.warnings[0]);
    await refreshTune();
    return true;
  };
  const importImage = async (f) => {
    setBusy('image');
    try {
      // With a recognised computer the image is tied to it, so it can become stock and be checked. Without: tie it when marking stock.
      const img = await T.importImage(f, label.trim(), !!ident);
      if (await tookProject(img)) return;
      toast('ok', `Beeld geïmporteerd: ${img.label || f.name}.`);
      setLabel('');
      await refreshTune();
    } catch (e) { toast('error', errText(e)); } finally { setBusy(null); }
  };
  const importDef = async (f) => {
    setBusy('def');
    try {
      const d = await T.importDef(f);
      if (await tookProject(d)) return;
      forgetMatches();
      toast('ok', `Definitie geladen: ${d.name}.`);
      if (d.warnings && d.warnings.length) toast('warn', d.warnings[0]);
      await refreshTune();
    } catch (e) { toast('error', errText(e)); } finally { setBusy(null); }
  };
  const doAsk = async () => {
    const { kind, img } = ask;
    setBusy('ask');
    try {
      if (kind === 'stock') {
        const typed = Object.fromEntries(Object.entries(ecuIn).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v));
        await T.markStock(img.id, img.ecu_key ? {} : ident ? { attachIdent: true } : { ecu: typed });
      } else await T.deleteImage(img.id);
      toast('ok', kind === 'stock' ? t('Dit is nu je stock-beeld.') : t('Beeld verwijderd.'));
      await refreshTune();
      setAsk(null);
    } catch (e) { toast('error', errText(e)); setAsk(null); } finally { setBusy(null); }
  };
  const exp = async (img) => {
    try { await exportImage(img, defId); toast('ok', t('Export klaar: het bestand en een verslag van de wijzigingen. Kijk bij je downloads.')); } catch (e) { toast('error', errText(e)); }
  };
  return html`<${Card} title=${t('Mijn bestanden')} icon="doc" sub=${t('Beelden en kaartdefinities staan alleen op dit toestel')} id="tn-files">
    <div class="stack">
      <div class="row wrap" style="gap:8px 12px">
        <label class="tn-lab"><span class="small muted">${t('Naam voor een nieuw beeld (mag leeg)')}</span>
          <input class="inp" value=${label} onInput=${(e) => setLabel(e.currentTarget.value)} placeholder=${t('bijvoorbeeld: stock gelezen met Autotuner')} aria-label=${t('Naam voor een nieuw beeld')} /></label>
        <${PickFile} onFile=${importImage} busy=${busy === 'image'} kind="primary">${t('Beeld importeren')}<//>
        <${PickFile} onFile=${importDef} busy=${busy === 'def'} accept=".xdf,.a2l,.xml,.json,.csv,.kp,.ols" icon="doc">${t('Definitie importeren')}<//>
      </div>
      <p class="small muted" style="margin:0">${t('Het eerste beeld dat je voor deze motorcomputer leest of importeert, wordt automatisch je')} <b>${t('stock-beeld')}</b>${t(': alle grenzen meten tegen dat beeld. Importeer dus eerst het originele bestand, nooit een al aangepast bestand. Een ander origineel beeld kan je later zelf als stock markeren.')}</p>
      ${!base.images.length ? html`<p class="small muted" style="margin:0">${t('Nog geen beeld geïmporteerd.')}</p>` : html`<div class="list tn-list">${base.images.map((i) => html`<div class="li" key=${i.id}>
        <div class="col grow" style="gap:1px">
          <span class="t">${i.label || tc('ecu', 'Beeld')}</span>
          ${i.stock && html`<span><${Status} level="ok" icon="checkCircle">${t('Stock-beeld')}<//></span>`}
          <span class="s">${bytesText(i.size)} · ${i.source === 'edited' ? t('bewerkt') : i.source === 'autocan_read' ? t('gelezen met AutoCAN') : i.source === 'sim' ? t('gesimuleerde ECU') : t('geïmporteerd')} · ${when(i.created)} · <span class="mono">${shortId(i.id)}</span></span>
          ${i.note && html`<span class="s">${i.note}</span>`}
        </div>
        <div class="row wrap" style="gap:6px;justify-content:flex-end">
          ${!i.stock && html`<${Btn} sm kind="ghost" onClick=${() => setAsk({ kind: 'stock', img: i })}>${t('Markeer als stock')}<//>`}
          <${Btn} sm kind="ghost" icon="download" onClick=${() => exp(i)}>${t('Exporteren')}<//>
          ${!i.stock && html`<${Btn} sm kind="ghost" icon="trash" label=${`Verwijder ${i.label || 'beeld'}`} onClick=${() => setAsk({ kind: 'delete', img: i })} />`}
        </div>
      </div>`)}</div>`}
      ${base.defs.length > 0 && html`<div class="list tn-list">${base.defs.map((d) => html`<div class="li" key=${d.id}>
        <div class="col grow" style="gap:1px"><span class="t ellipsis">${d.name}</span>
          <span class="s">${String(d.fmt || '').toUpperCase()} · ${t('{n} tabellen', { n: d.tables })}${d.warnings && d.warnings.length ? ` · ${tn('{n} waarschuwing', '{n} waarschuwingen', d.warnings.length)}` : ''}</span>
          ${d.warnings && d.warnings.map((w, k) => html`<span class="s c-warn" key=${k}>${w}</span>`)}</div>
      </div>`)}</div>`}
    </div>
    <${Dialog} open=${!!ask} title=${ask && ask.kind === 'stock' ? t('Dit beeld als stock markeren?') : t('Dit beeld verwijderen?')} icon=${ask && ask.kind === 'stock' ? 'shield' : 'trash'}
      danger=${ask && ask.kind === 'delete'} confirmText=${ask && ask.kind === 'stock' ? t('Ja, dit is mijn stock-beeld') : t('Verwijderen')} busy=${busy === 'ask'}
      onConfirm=${doAsk} onCancel=${() => setAsk(null)}>
      ${ask && ask.kind === 'stock'
    ? html`<div class="stack" style="gap:10px"><p style="margin:0">${t('Alle grenzen worden gemeten tegen dit beeld. Markeer alleen een beeld dat je zelf uit de ongewijzigde auto hebt gelezen. Een bewerkt beeld als stock markeren maakt de grenzen waardeloos.')}</p>
      ${!ask.img.ecu_key && ident && html`<p class="small muted" style="margin:0">${t('Het beeld wordt gekoppeld aan de herkende motorcomputer ({id}).', { id: ident.serial || ident.hardware || t('onbekend') })}</p>`}
      ${!ask.img.ecu_key && !ident && html`<div class="stack" style="gap:8px" data-tune-ecu-form><p class="small muted" style="margin:0">${t('Dit beeld hoort nog bij geen motorcomputer en er is er nu geen herkend. Typ over van het label of uit de uitlezing van je gereedschap; AutoCAN verzint niets.')}</p>
        ${[['family', t('Familie (bijvoorbeeld mm10ja)')], ['serial', t('Serienummer')], ['hardware', t('Hardware (mag leeg)')], ['software', t('Software (mag leeg)')]].map(([k, lab]) => html`<label class="tn-lab" key=${k}><span class="small muted">${lab}</span><input class="inp" value=${ecuIn[k]} onInput=${(e) => setEcuIn({ ...ecuIn, [k]: e.currentTarget.value })} aria-label=${lab} /></label>`)}</div>`}</div>`
    : html`<p>${t('Het beeld “{label}” wordt van dit toestel gehaald. Een exportbestand dat je al hebt, blijft bestaan. Je stock-beeld kan je niet verwijderen.', { label: ask && ask.img.label })}</p>`}
    <//>
  <//>`;
}

function FamilyList() {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => { let alive = true; T.families().then((r) => { if (alive) setItems(list(r)); }).catch((e) => { if (alive) setErr(e); }); return () => { alive = false; }; }, []);
  if (err) return html`<${LoadError} error=${err} />`;
  if (!items) return html`<div class="prog ind"><i></i></div>`;
  return html`<div class="list tn-list">${items.map((f) => html`<div class="li" key=${f.key}>
    <div class="col grow" style="gap:1px"><span class="t">${f.name}</span>
      <span class="s">${f.supplier} · ${f.kind === 'versnellingsbak' ? t('versnellingsbak') : t('motor')} · ${t('AutoCAN: {wat}', { wat: f.autocan === 'volledig' ? t('lezen en schrijven') : t('importeren en bekijken') })} · ${confName(f.confidence)}</span></div>
  </div>`)}</div>`;
}
function KnownFamilies() {
  return html`<${Disclosure} summary=${t('Alle ECU-families die AutoCAN kent')}><${FamilyList} /><//>`;
}

export function TuneOverview() {
  const base = useTuneBase();
  const expert = useExpert();
  if (!base.loaded) return html`<div class="page"><div class="prog ind"><i></i></div></div>`;
  const st = base.status || {};
  const ident = async () => {
    try { await T.ident(); await refreshTune(); } catch (e) { toast('error', errText(e)); }
  };
  const defId = base.defs[0] && base.defs[0].id;
  return html`<div class="page" data-tune="overzicht">
    <div class="ph"><div><h1>${t('Tunen')}</h1><p>${t('De kaarten van de motorcomputer bekijken, uitleggen en voorzichtig aanpassen. Voor je eigen auto, of voor wie de plannen nabouwt.')}</p></div></div>
    ${base.error && html`<${LoadError} error=${base.error} onRetry=${refreshTune} />`}
    <${Note} level="warn" title=${t('Eerlijk over wat dit is')} icon="info">
      <p style="margin:0 0 8px">${t('AutoCAN helpt bij het')} <b>${t('bekijken, controleren en klaarmaken')}</b> ${t('van een ECU-beeld. Zelf schrijven naar een echte ECU kan alleen met een methode die jij zelf toevoegt; voor de meeste motorcomputers lees en schrijf je met een gereedschap en gebruikt AutoCAN het bestand ervoor en erna.')}</p>
      <p style="margin:0"><b>${t(NOT_TESTED)}</b> ${t('Elke wijziging is voor eigen risico. Maak altijd eerst een volledige back-up van het stock-beeld.')}</p>
      ${st.sim && html`<p style="margin:8px 0 0"><b>${t('Demo met een gesimuleerde ECU.')}</b> ${t('De ECU hieronder is verzonnen en leeft alleen in deze demo. Zo kan je de hele weg zien zonder een echte motorcomputer aan te raken.')}</p>`}
    <//>
    <div class="tn-secs">
    <${OverviewFirstTest} />
    <${EcuCard} status=${st} onIdent=${ident} />
    <${Steps} base=${base} onGo=${(tab) => openTab('tune', tab)} />
    <${Files} base=${base} defId=${defId} />
    <${OverviewPro} />
    <${KnownFamilies} />
    </div>
    ${expert && html`<${Card} title=${t('Je eigen motorcomputer uitlezen')} icon="chip" sub=${t('Eigen leesmethode, alleen lezen')} id="tn-ownread"><${ProSlot} part="ownread" /><//>`}
    ${expert && st.plugins && html`<${Card} title=${t('Methode-plug-ins')} icon="code" sub=${t('Hoe AutoCAN een ECU zou kunnen lezen en schrijven')}>
      ${st.plugins.length ? html`<div class="list tn-list">${st.plugins.map((p) => html`<div class="li" key=${p.name}><div class="col grow" style="gap:1px"><span class="t mono">${p.name}</span>
        <span class="s">${p.source === 'sim' ? t('Meegeleverd: alleen de gesimuleerde ECU') : t('Door jou toegevoegd')} · ${t('voor: {lijst}', { lijst: (p.families || []).join(', ') || t('onbekend') })}</span></div></div>`)}</div>`
    : html`<p class="small muted" style="margin:0">${t('Geen plug-ins geladen.')}</p>`}
      <p class="small muted" style="margin:10px 0 0">${t('AutoCAN levert geen beveiligingssleutel-algoritmes voor echte ECU\'s mee. Een plug-in met zulke onderdelen komt van jou, uit de map')} <span class="mono">tune/plugins</span> ${t('in je AutoCAN-map, en staat standaard uit.')}</p>
    <//>`}
    ${st.notes && st.notes.length > 0 && html`<${Note} level="info" title=${t('Goed om te weten')}>${st.notes.map((n, i) => html`<p key=${i} style="margin:0 0 4px">${n}</p>`)}<//>`}
    <${Card} title=${t('Wettelijk en verzekering')} icon="shield">
      <ul class="tn-legal">${LEGAL.map((l, i) => html`<li key=${i}>${t(l)}</li>`)}</ul>
      <p class="small muted" style="margin:8px 0 0">${t('{schrijven} staat standaard uit; voor schrijven naar een ECU gelden extra voorwaarden die je bij het tabblad Schrijven (Expert) ziet.', { schrijven: t(NAMES.schrijven) })}</p>
    <//>
  </div>`;
}
