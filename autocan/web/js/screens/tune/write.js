// Tunen > Schrijven (Expert): writing an ECU is a human decision, never an agent's. The checklist is the live answer of the backend
// (docs/V4.md T4); unknown counts as "not in order". AutoCAN's own writer only works where a method plug-in declares the ECU.
import { html, useState, useRef, useEffect } from '../../lib.js';
import { Card, Btn, AsyncBtn, Status, Note, Empty, Field, Dialog, Progress } from '../../ui.js';
import { openTab } from '../../nav.js';
import { usePoll, PickFile } from '../export.js';
import { NAMES } from '../../names.js';
import { useStore } from '../../store.js';
import { T, useSel, setSel, SourcePicker, LoadError, exportImage, NOT_TESTED, toast, errText, refreshTune, pendingFlash } from './common.js';
import { ProSlot } from './pro/slots.js';
import { PHASES, checklistState, startBlockers, shortId } from './pure.js';
import { F } from '../flash/api.js';
import { BackupCard } from '../flash/backup.js';
import { RecoverPanel, SilentCar } from '../flash/recover.js';
import { MemoryCard, ConfigCard, LogsCard } from '../flash/tools.js';
import { blockChoice, dryRunCounts, typedVolts, voltage } from '../flash/pure.js';
import { t } from '../../i18n.js';
import { localeTag } from '../../i18n-data.js';

const CHECK_LOOK = { true: ['ok', 'checkCircle'], false: ['crit', 'xCircle'], null: ['warn', 'minusCircle'] };

function Checklist({ checks, loading }) {
  if (!checks) return html`<div class="prog ind"><i></i></div>`;
  const s = checklistState(checks);
  return html`<div class="stack" style="gap:8px" data-tune-checklist>
    <div class="row" style="gap:10px"><${Status} level=${s.allOk ? 'ok' : 'warn'} icon=${s.allOk ? 'checkCircle' : 'alert'}><b>${t('{ok} van {total} in orde', { ok: s.ok, total: s.total })}</b><//>
      ${loading && html`<span class="small muted">${t('wordt vernieuwd…')}</span>`}</div>
    <ul class="tn-checks">${checks.map((c) => { const [lvl, icon] = CHECK_LOOK[String(c.ok === true ? true : c.ok === false ? false : null)]; return html`<li key=${c.id} data-check=${c.id} data-ok=${String(c.ok)}>
      <${Status} level=${lvl} icon=${icon}><span class="sr">${c.ok === true ? t('In orde') : c.ok === false ? t('Niet in orde') : t('Onbekend')}: </span><//>
      <span class="col" style="gap:0"><span>${c.label}${c.human ? html` <span class="faint small">${t('(bevestig je zelf)')}</span>` : ''}</span>${c.detail && html`<span class="small muted">${c.detail}</span>`}</span></li>`; })}</ul>
  </div>`;
}

/** The adapter's own reading during a write: a warning, never a reason to stop. */
function Voltage({ st }) {
  if (st.dry_run) return null;
  const v = voltage(st.battery);
  if (!v) return st.state === 'running' ? html`<p class="small muted" style="margin:0">${t('Deze adapter kan de accu tijdens het schrijven niet meten. Kijk op de lader.')}</p>` : null;
  const text = t('Accu {v} V', { v: v.v.toLocaleString(localeTag(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }) });
  if (!v.low || st.state !== 'running') return html`<div><${Status} level=${v.level} icon="battery">${text}<//></div>`;
  return html`<${Note} level="warn" title=${text} icon="battery">${t('Dat is laag. Kijk of de lader aan staat en goed vastzit. AutoCAN gaat door: stoppen is nu gevaarlijker dan doorgaan.')}<//>`;
}

function Progression({ st }) {
  if (!st || st.state === 'idle') return null;
  const idx = PHASES.findIndex((p) => p[0] === st.phase);
  const failed = st.state === 'failed' || st.state === 'aborted';
  return html`<${Card} title=${st.dry_run ? t('Proefrun') : t('Schrijven')} icon="upload" sub=${st.state === 'running' ? t('Bezig. Haal de stroom niet weg en sluit niets af.') : st.state === 'done' ? t('Klaar') : st.state === 'aborted' ? t('Afgebroken') : t('Mislukt')} id="tn-progress">
    <div class="stack" data-tune-flash=${st.state}>
      <${Progress} value=${st.progress || 0} />
      <ol class="tn-phases">${PHASES.map(([id, label], i) => {
    const s = st.state === 'done' ? 'klaar' : i < idx ? 'klaar' : i === idx ? (failed ? 'fout' : 'bezig') : 'wacht';
    return html`<li key=${id} class=${s}><span class="tn-n" aria-hidden="true">${s === 'klaar' ? '✓' : s === 'fout' ? '!' : i + 1}</span><span>${t(label)}</span><span class="sr">${s}</span></li>`; })}</ol>
      ${st.message && html`<p class="small muted" style="margin:0">${st.message}</p>`}
      <${Voltage} st=${st} />
      ${!st.dry_run && (st.notes || []).map((n, i) => html`<${Note} key=${i} level="warn">${n}<//>`)}
      ${st.state === 'done' && st.verify && html`<${Note} level=${st.verify.ok ? 'ok' : 'crit'} title=${st.verify.ok ? t('Teruglezen klopt') : t('Teruglezen klopt niet')}>${st.verify.text || (st.verify.ok ? t('De ECU is teruggelezen en komt overeen met het beeld.') : t('Wat in de ECU staat komt niet overeen met het beeld.'))}<//>`}
      ${failed && st.recovery && st.recovery.length > 0 && html`<${Note} level="crit" title=${t('Wat nu te doen')} icon="alert"><ol style="margin:4px 0 0;padding-left:20px">${st.recovery.map((r, i) => html`<li key=${i}>${r}</li>`)}</ol><//>`}
    </div>
  <//>`;
}

export function TuneWrite() {
  const sel = useSel();
  const { base, image, def, imageObj } = sel;
  const [charger, setCharger] = useState(false);
  const [serialTyped, setSerialTyped] = useState('');
  const [still, setStill] = useState(false);      // only asked while finishing an interrupted write (SilentCar)
  const [volts, setVolts] = useState('');
  const [pre, setPre] = useState(null);
  const [preErr, setPreErr] = useState(null);
  const [preBusy, setPreBusy] = useState(false);
  const [fl, setFl] = useState(null);
  const [ask, setAsk] = useState(false);
  const [askAbort, setAskAbort] = useState(false);
  const [busy, setBusy] = useState(false);
  const [fs, setFs] = useState(null);             // flashtools status: method, blocks, recovery
  const [picked, setPicked] = useState([]);
  const [file, setFile] = useState(null);         // what the last chosen file turned into
  const reading = !!(fl && fl.backup_job && fl.backup_job.state === 'running');
  const running = !!fl && fl.state === 'running';
  // v4.2: a write your AI asked for (Tunen > AI > Verzoeken). Same checklist; "Schrijven starten" then approves exactly that request.
  const pend = useStore(pendingFlash);
  const req = pend && pend.params && pend.params.image === image ? pend : null;
  const st = base.status || {};
  const ident = st.ident || null;
  const fam = st.family || null;
  const ready = !!image;
  const statePoll = useRef(null);
  statePoll.current = running || reading;
  const wholeOnly = !!req || !!(fl && fl.recovering);      // a request is about the whole image; a recovery decides itself what to skip
  const blocks = fs && !wholeOnly ? blockChoice(fs.blocks, picked) : null;
  const serialOk = !!(ident && ident.serial) && serialTyped.trim() === String(ident.serial);
  const silentAsk = (fl && fl.recovering && pre && pre.ask) || {};
  const writeBody = () => ({ image, def, charger_connected: charger, ...(blocks ? { blocks } : {}), ...(silentAsk.standstill && still ? { standstill: true } : {}), ...(silentAsk.battery && typedVolts(volts) !== null ? { battery_measured: typedVolts(volts) } : {}) });

  const loadFs = async () => { try { setFs(await F.status()); } catch (e) { setFs(null); } };     // an older server: the rest of the page still works
  const flState = fl && fl.state;
  useEffect(() => { loadFs(); if (flState && flState !== 'running') refreshTune(); }, [flState, ident && ident.key]);
  const backupState = fl && fl.backup_job && fl.backup_job.state;
  const wasReading = useRef(false);
  useEffect(() => {
    if (wasReading.current && backupState === 'done') { const id = fl.backup_job.image && fl.backup_job.image.id; refreshTune().then(() => { if (id && !image) setSel({ image: id }); }); }
    wasReading.current = backupState === 'running';
  }, [backupState]);
  const chooseImage = async (id, extra = {}) => { await refreshTune(); setSel({ image: id, ...extra }); };
  const chooseFile = async (f) => {
    setFile({ busy: true });
    try { const r = await F.image(f); setFile({ name: f.name, r }); await chooseImage(r.image.id); } catch (e) { setFile({ name: f.name, error: errText(e) }); }
  };

  usePoll(async () => {
    try { setFl(await T.flashStatus()); } catch (e) { /* the checklist shows the problem */ }
  }, running || reading ? 800 : 3000, [running || reading]);
  usePoll(async () => {
    if (!ready || statePoll.current) return;
    setPreBusy(true);
    try { setPre(await T.preflight({ ...writeBody(), ...(serialTyped.trim() ? { serial: serialTyped.trim() } : {}) })); setPreErr(null); } catch (e) { setPreErr(e); } finally { setPreBusy(false); }
  }, 3000, [image, def, charger, serialOk, JSON.stringify(blocks), fl && fl.dry_run_done_for, fl && fl.recovering, still, volts]);
  // said about this car, this connection and this attempt: never carried over to the next
  useEffect(() => { setStill(false); setVolts(''); }, [fl && fl.recovering, silentAsk.link, !!silentAsk.standstill, !!silentAsk.battery]);

  if (!base.loaded) return html`<div class="page"><div class="prog ind"><i></i></div></div>`;
  const checks = pre && pre.checks;
  const blockers = startBlockers({ checks, image, serialTyped, serial: ident && ident.serial, charger, running: running || reading });
  const dryOk = dryRunCounts(fl, image, blocks);
  const own = !!(fs && fs.method) && !(fam && fam.autocan === 'volledig');
  const send = async (dry) => {
    setBusy(true);
    try {
      if (!dry && req) {
        await T.requestApprove(req.id, { serial: serialTyped.trim(), charger_connected: charger });
        pendingFlash.set(null);
      } else {
        await T.flashStart({ ...writeBody(), serial: serialTyped.trim(), dry_run: dry });
        if (!dry) { setStill(false); setVolts(''); }
      }
      setFl(await T.flashStatus());
      setAsk(false);
      if (dry) toast('ok', t('Proefrun gestart. Er wordt niets naar de ECU geschreven.'));
    } catch (e) { toast('error', errText(e)); setAsk(false); } finally { setBusy(false); }
  };
  const abort = async () => {
    setBusy(true);
    try { setFl(await T.flashAbort()); toast('warn', t('Afgebroken. Lees de stappen hieronder.')); } catch (e) { toast('error', errText(e)); } finally { setBusy(false); setAskAbort(false); }
  };
  const dismissJournal = async () => {
    try { await T.dismissJournal(); toast('ok', t('Melding weggeklikt.')); await refreshTune(); await loadFs(); } catch (e) { toast('error', errText(e)); }
  };
  return html`<div class="page" data-tune="schrijven">
    <div class="ph"><div><h1>${t('Schrijven')}</h1><p>${t('Een beeld naar de ECU schrijven. Dit doet alleen een mens, hier, nooit een agent of script.')}</p></div></div>
    <${Note} level=${own || (fam && fam.autocan === 'volledig') ? 'warn' : 'crit'} title=${own ? t('Schrijven met je eigen methode') : fam && fam.autocan === 'volledig' ? t('Alleen de gesimuleerde ECU') : t('AutoCAN schrijft deze ECU niet zelf')} icon="lock">
      ${own ? html`<p style="margin:0 0 6px">${t('AutoCAN gebruikt voor deze computer de methode {name} uit je eigen map.', { name: fs.method })} ${t(NOT_TESTED)}</p>` : fam && fam.autocan === 'volledig'
    ? html`<p style="margin:0 0 6px">${t('Het schrijven werkt alleen op de gesimuleerde ECU in deze demo.')} ${t(NOT_TESTED)}</p>`
    : html`<p style="margin:0 0 6px">${ident ? t('Voor {ecu} is geen methode bekend die AutoCAN zelf kan uitvoeren.', { ecu: fam ? fam.name : t('deze ECU') }) : t('De ECU is nog niet herkend.')} ${t(NOT_TESTED)} ${t('Exporteer het bewerkte bestand (Overzicht, Mijn bestanden) en schrijf het met een gereedschap dat jouw ECU ondersteunt.')}</p>`}
      <p style="margin:0">${t('AutoCAN bevat geen beveiligingssleutels van een fabrikant en omzeilt geen beveiliging van een ECU.')}</p>
    <//>
    ${st.journal_pending && html`<${Note} level="crit" title=${t('Een vorige schrijfactie is niet afgemaakt')} icon="alert">${st.journal_pending_text || t('AutoCAN vond een onafgemaakte schrijfactie in het logboek. Herstel eerst de ECU met je back-up voor je opnieuw iets schrijft.')}
      ${st.journal_pending.recovery && st.journal_pending.recovery.length > 0 && html`<ol class="small" style="margin:8px 0 0 18px" data-tune-journal-steps>${st.journal_pending.recovery.map((s, i) => html`<li key=${i}>${s}</li>`)}</ol>`}
      <${RecoverPanel} rec=${fs && fs.recovery} busy=${running || reading} onStart=${async (r) => { await loadFs(); await chooseImage(r.image, r.def ? { def: r.def } : {}); setSerialTyped(r.serial); setPicked([]); setFl(await T.flashStatus()); }} />
      <div style="margin-top:8px"><${Btn} sm kind="ghost" disabled=${running} onClick=${dismissJournal}>${t('Ik heb dit opgelost, melding wegklikken')}<//></div><//>`}
    ${req && html`<${Note} level="warn" title=${t('Verzoek van je AI')} icon="chat"><div data-tune-write-request=${req.id}>
      <p style="margin:0 0 6px">${req.reason}</p>
      <p class="small muted" style="margin:0">${t('Je AI vroeg om dit beeld te schrijven. Loop de checklist hieronder door; met "Schrijven starten" keur je precies dit verzoek goed. AutoCAN controleert dan alles opnieuw.')}</p>
      <div style="margin-top:8px"><${Btn} sm kind="ghost" onClick=${() => pendingFlash.set(null)}>${t('Niet via het verzoek')}<//></div></div><//>`}
    ${fs && fs.method && html`<${BackupCard} job=${fl && fl.backup_job} charger=${charger} setCharger=${setCharger} busy=${running} onImage=${chooseImage}
      onAbort=${async () => { try { await T.flashAbort(); } catch (e) { toast('error', errText(e)); } }} />`}
    <${SourcePicker} sel=${sel} label=${t('Beeld om te schrijven')} />
    ${fs && fs.method && html`<div class="stack" style="gap:8px">
      <div class="row wrap" style="gap:10px"><${PickFile} accept=".bin,.ori,.hex,.ihex,.s19,.s28,.s37,.srec,.mot,.vbf,.odx,.odx-f,.pdx" busy=${!!(file && file.busy)} onFile=${chooseFile}>${t('Bestand voor deze computer kiezen')}<//>
        ${file && file.name && html`<span class="small muted" style="overflow-wrap:anywhere">${file.name}</span>`}</div>
      ${file && file.error && html`<${Note} level="crit" title=${t('Dit bestand kan niet gebruikt worden')}>${file.error}<//>`}
      ${file && file.r && html`<p class="small muted" style="margin:0" role="status">${file.r.same_as_backup ? t('Dit bestand is gelijk aan je back-up.') : file.r.blocks_changed.length ? t('Anders dan je back-up: {blokken}.', { blokken: file.r.blocks_changed.join(', ') }) : t('Dit bestand verschilt van je back-up.')} ${file.r.from_backup ? t('Wat niet in het bestand staat, komt uit je back-up.') : ''} ${(file.r.notes || []).join(' ')}</p>`}
    </div>`}
    ${!ready && html`<${Empty} icon="upload" title=${t('Nog geen beeld')} action=${html`<${Btn} kind="primary" onClick=${() => openTab('tune', 'overzicht')}>${t('Naar Overzicht')}<//>`}>${t('Importeer eerst een beeld.')}<//>`}
    ${ready && !(fam && (fam.autocan === 'volledig' || st.can_flash)) && html`<${Card} title=${t('Schrijven met een extern toestel')} icon="upload" sub=${t('Voor computers die AutoCAN niet zelf schrijft: pakket, controlelijst en controle erna')} id="tn-extwrite"><${ProSlot} part="extwrite" image=${imageObj || null} def=${def} /><//>`}
    ${ready && html`<${Card} title=${t('Voor je begint')} icon="shield" sub=${t('Alles moet in orde zijn; wat AutoCAN niet weet telt als niet in orde')} id="tn-checks">
      <div class="stack">
        ${!(fs && fs.method) && html`<label class="check"><input type="checkbox" checked=${charger} onChange=${(e) => setCharger(e.currentTarget.checked)} disabled=${running} /> ${t('De auto hangt aan een acculader en die staat aan')}</label>`}
        ${fs && fs.blocks && fs.blocks.length > 1 && !wholeOnly && html`<fieldset style="border:0;margin:0;padding:0" data-tune-blocks><legend class="small muted" style="padding:0;margin-bottom:4px">${t('Welk deel schrijven')}</legend>
          <div class="row wrap" style="gap:4px 20px"><label class="check"><input type="checkbox" checked=${!blocks} disabled=${running || !blocks} onChange=${() => setPicked([])} /> ${t('Alles')}</label>
          ${fs.blocks.map((b) => html`<label key=${b.id} class="check"><input type="checkbox" checked=${!!blocks && blocks.includes(b.id)} disabled=${running} onChange=${(e) => setPicked(e.currentTarget.checked ? [...(blocks || []), b.id] : (blocks || []).filter((x) => x !== b.id))} /> ${b.name}</label>`)}</div></fieldset>`}
        ${preErr && html`<${LoadError} error=${preErr} />`}
        <${SilentCar} ask=${silentAsk} still=${still} setStill=${setStill} volts=${volts} setVolts=${setVolts} busy=${running} />
        <${Checklist} checks=${checks} loading=${preBusy} />
        ${pre && pre.problems && pre.problems.length > 0 && html`<${Note} level="warn" title=${t('Nog te doen')}><ul style="margin:4px 0 0;padding-left:18px">${pre.problems.map((p, i) => html`<li key=${i}>${p}</li>`)}</ul><//>`}
        <p class="small muted" style="margin:0">${t('{schrijven} moet aanstaan, de adapter moet met een kabel aangesloten zijn (geen wifi of bluetooth) en de noodstop mag niet actief zijn. Er moet een volledige, gecontroleerde back-up van precies deze ECU zijn.', { schrijven: t(NAMES.schrijven) })}</p>
      </div>
    <//>`}
    ${ready && html`<${Card} title=${t('Eerst een proefrun')} icon="play" sub=${t('Loopt alle stappen door, maar schrijft niets')}>
      <div class="row wrap" style="gap:10px">
        <${AsyncBtn} icon="play" disabled=${running || reading || !checks || !charger} onClick=${() => send(true)} why=${!charger ? t('Bevestig eerst de acculader.') : undefined}>${t('Proefrun starten')}<//>
        ${dryOk && html`<${Status} level="ok" icon="checkCircle">${t('Proefrun gelukt voor dit beeld')}<//>`}
      </div>
    <//>`}
    ${ready && html`<${Card} title=${t('Schrijven')} icon="upload" sub=${t('Dit kan niet ongedaan gemaakt worden zonder je back-up')}>
      <div class="stack">
        <${Field} label=${ident && ident.serial ? t('Typ het serienummer van de ECU om te bevestigen ({serial})', { serial: ident.serial }) : t('Typ het serienummer van de ECU om te bevestigen')} help=${ident && ident.serial ? t('Zo weet je zeker dat je de goede ECU kiest.') : t('Het serienummer is niet bekend. Laat de ECU eerst herkennen bij Overzicht.')}>
          <input class="inp mono" value=${serialTyped} onInput=${(e) => setSerialTyped(e.currentTarget.value)} autocomplete="off" spellcheck="false" aria-label=${t('Serienummer van de ECU')} disabled=${running} /><//>
        <div><${Btn} kind="danger solid" icon="upload" disabled=${blockers.length > 0} busy=${busy && !askAbort} onClick=${() => setAsk(true)} why=${blockers[0]}>${t('Schrijven starten')}<//></div>
      </div>
    <//>`}
    <${Progression} st=${fl} />
    ${running && html`<div class="row"><${Btn} kind="danger" icon="stop" onClick=${() => setAskAbort(true)}>${t('Afbreken')}<//></div>`}
    ${fl && fl.state === 'done' && !fl.dry_run && imageObj && html`<div class="row"><${AsyncBtn} sm icon="download" onClick=${async () => { try { await exportImage(imageObj, def); } catch (e) { toast('error', errText(e)); } }}>${t('Beeld ook exporteren')}<//></div>`}
    ${fs && ident && html`<${MemoryCard} charger=${charger} needCharger=${!!fs.method} busy=${running || reading} />`}
    ${fs && html`<${ConfigCard} busy=${running || reading} /><${LogsCard} refresh=${`${flState}-${backupState}`} />`}
    <${Dialog} open=${ask} danger title=${t('De ECU nu schrijven?')} icon="upload" confirmText=${t('Ja, schrijf naar de ECU')} busy=${busy} onConfirm=${() => send(false)} onCancel=${() => setAsk(false)}>
      ${req && html`<p><b>${t('Je keurt het verzoek van je AI goed.')}</b></p>`}<p>${t('Je schrijft het beeld')} <b>${imageObj ? imageObj.label || shortId(image) : ''}</b> ${t('naar de ECU met serienummer')} <b>${ident && ident.serial}</b>${t('. Tijdens het schrijven mag de auto niet bewegen, de stroom niet wegvallen en de kabel niet losgaan.')}</p>
      <p class="small muted">${t('Gaat er iets mis, dan kan de ECU niet meer starten. Je back-up en een gereedschap dat je ECU kan herstellen zijn dan je enige weg terug.')}</p>
    <//>
    <${Dialog} open=${askAbort} danger title=${t('Schrijven afbreken?')} icon="stop" confirmText=${t('Ja, afbreken')} busy=${busy} onConfirm=${abort} onCancel=${() => setAskAbort(false)}>
      <p>${t('Afbreken tijdens het schrijven kan de ECU in een half beschreven toestand laten. Doe dit alleen als er echt iets misgaat. Je krijgt daarna de stappen om te herstellen.')}</p>
    <//>
  </div>`;
}
