// Coderen (tab of Functies, Expert):  catalog, read block + automatic backup, plan with a per-byte diff, confirm with concrete warnings, result.
// The backend guard decides what is allowed; this screen only shows and explains. Coding is rare and risky: everything is explicit.
import { html, useState, useEffect } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, vehicle, get, post, attempt, toast, errText, jobs, freshSignal } from '../api.js';
import { Card, Btn, AsyncBtn, Field, Note, ErrorNote, Status, Empty, Dialog, useConfirm, useJob, JobCard } from '../ui.js';
import { hexBytes, dateTime, ago, num, riskInfo, DASH } from '../format.js';
import { SgwLine, useSgw } from '../sgw.js';
import { NAMES } from '../names.js';
import { FileBtn } from './export.js';
import { AfterRecipes } from '../afterrecipes.js';
import { StatusMark } from '../shell/marks.js';
import { t } from '../i18n.js';

// Display only: the backend guard is the authority over which modules accept coding (docs/V2.md rule 2).
const READ_ONLY_RE = /motor|\becm\b|tcm|versnelling|engine|gearbox|steering|brake|\babs\b|\besc\b|\beps\b|stuur|airbag|\borc\b|radar|camera|gateway|sgw/i;
const isReadOnlyEcu = (e) => READ_ONLY_RE.test(e.name || '');

const toByte = (v) => {
  if (typeof v === 'number') return v & 255;
  if (typeof v === 'string' && /^[0-9a-f]{1,2}$/i.test(v.trim())) return parseInt(v, 16);
  return null;
};
const hx = (b) => (b == null ? '??' : b.toString(16).toUpperCase().padStart(2, '0'));
// Driver-assist items of the built-in catalogue. The server may also flag them itself (safety_relevant / category 'rijhulp').
const RIJHULP_KEYS = new Set(['filepiloot', 'verkeersborden', 'hand_op_stuur', 'menu_intelligente_snelheid', 'menu_bordafwijking']);
const isRijhulp = (f) => !!(f && (f.safety_relevant || f.category === 'rijhulp' || RIJHULP_KEYS.has(f.key)));
// "(|= 0x8C)" belongs on the byte line, not in the sentence a person reads.
const cleanEffect = (t) => String(t || '').replace(/\s*\(\|=\s*0x[0-9A-Fa-f]+\)/g, '');

function CatalogRow({ fn, checked, onToggle, optionValue, onOption }) {
  const safety = isRijhulp(fn);
  const risk = safety ? { level: 'crit', icon: 'alert', text: t('Raakt je veiligheid') } : riskInfo(fn.risk);
  const options = fn.values && Object.keys(fn.values).length ? Object.entries(fn.values) : null;
  const blocked = fn.plannable === false;
  const prereq = fn.prerequisites || [];
  return html`<div class="fn">
    <label class="fn-head">
      <input type="checkbox" checked=${checked} disabled=${blocked} onChange=${onToggle} aria-label=${t('{name} opnemen in plan', { name: fn.name })} />
      <div class="grow col" style="gap:2px">
        <span class="t">${fn.name}</span>
        <span class="small muted">${cleanEffect(fn.effect)}</span>
      </div>
      <span class=${`st ${risk.level}`}><${Icon} name=${risk.icon} size=${15} />${risk.text}</span>
    </label>
    <div class="fn-meta tiny">
      <span class="mono">Byte ${fn.byte}${fn.mask != null ? ` |= ${String(fn.mask).toUpperCase()}` : ''}</span>
      <span>${t('Nu:')} <b>${fn.state && fn.state !== 'onbekend' ? fn.state : t('onbekend')}</b>${fn.current != null ? html` <span class="mono">(${String(fn.current).toUpperCase()})</span>` : ''}</span>
    </div>
    ${options && !blocked && html`<div style="margin-top:6px"><select class="inp" value=${optionValue ?? options[0][0]} aria-label=${t('Stand kiezen')} onChange=${(e) => onOption(e.currentTarget.value)}>
      ${options.map(([v, label]) => html`<option value=${v}>${v.toUpperCase()}: ${label}</option>`)}
    </select></div>`}
    ${(prereq.length > 0 || (fn.notes || []).length > 0) && html`<ul class="fn-req tiny">${[...prereq, ...(fn.notes || [])].map((r, i) => html`<li key=${i}>${r}</li>`)}</ul>`}
    ${blocked && html`<p class="tiny c-crit" style="margin:4px 0 0">${fn.refusal || t('AutoCAN voert dit niet uit.')}</p>`}
  </div>`;
}

function changeFor(fn, option) {
  if (fn.mask != null) return { byte: fn.byte, or: parseInt(fn.mask, 16) };
  return { byte: fn.byte, value: parseInt(option ?? Object.keys(fn.values)[0], 16) };
}

function DiffView({ diff }) {
  const rows = (Array.isArray(diff) ? diff : []).map((d) => ({
    byte: d.byte,
    old: toByte(d.before),
    now: toByte(d.after),
    name: d.name || null,
  }));
  if (!rows.length) return html`<p class="small muted" style="margin:0">${t('Geen enkele byte verandert: dit plan doet niets.')}</p>`;
  return html`<div class="col" style="gap:8px">
    ${rows.map((r) => {
      const changedBits = r.old != null && r.now != null ? r.old ^ r.now : 0;
      return html`<div class="diff" key=${r.byte}>
        <div class="row small"><b class="grow">Byte ${r.byte}${r.name ? html` <span class="muted" style="font-weight:400">· ${r.name}</span>` : ''}</b>
          <span class="mono">${hx(r.old)} → <b class="c-acc">${hx(r.now)}</b></span></div>
        <div class="diff-bits" aria-hidden="true">
          ${[7, 6, 5, 4, 3, 2, 1, 0].map((b) => {
            const ov = r.old == null ? null : (r.old >> b) & 1;
            const nv = r.now == null ? null : (r.now >> b) & 1;
            return html`<span key=${b} class=${changedBits & (1 << b) ? 'chg' : ''}><em>${b}</em><i>${ov ?? '?'}</i><b>${nv ?? '?'}</b></span>`;
          })}
        </div>
      </div>`;
    })}
    <p class="tiny faint" style="margin:0">${t('Boven: nu. Onder: na het schrijven. Gemarkeerd = dit bit verandert.')}</p>
  </div>`;
}

function PlanCard({ plan, onDiscard, onShowConfirm }) {
  return html`<${Card} title=${t('Plan')} icon="doc" sub=${t('Nog niets geschreven')}>
    <div class="col" style="gap:12px">
      <${DiffView} diff=${plan.diff} />
      ${plan.warnings && plan.warnings.length > 0 && html`<${Note} level="warn" title=${t('Waarschuwingen')}><ul>${plan.warnings.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
      ${plan.after_steps && plan.after_steps.length > 0 && html`<${Note} level="info" title=${t('Na het schrijven moet je zelf nog')} icon="wrench"><ul>${plan.after_steps.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
      <${AfterRecipes} ids=${plan.after_recipes} />
      <div class="row"><${Btn} kind="ghost" onClick=${onDiscard}>${t('Plan weggooien')}<//><span class="spacer"></span><${Btn} kind="danger solid" icon="alert" onClick=${onShowConfirm}>${t('Schrijven…')}<//></div>
    </div>
  <//>`;
}

// Schrijfrecht-proef (POST /api/coding/probe, human only): AutoCAN backs the block up and writes the very same bytes back. Nothing
// changes; the answer says whether this module lets AutoCAN write without secured access. Same checks as a real write.
const PROBE_TEXT = 'AutoCAN maakt een back-up en schrijft exact dezelfde waarde terug: er verandert niets. Zo weet je of AutoCAN deze module zelf kan instellen of eerst beveiligde toegang nodig heeft.';
export const PROBE_VERDICT = () => ({
  mag: { mark: 'ok', level: 'ok', title: t('AutoCAN kan dit blok zelf schrijven') },
  beveiliging: { mark: 'warn', level: 'warn', title: t('Deze module vraagt eerst beveiligde toegang') },
  geen_antwoord: { mark: 'unknown', level: 'warn', title: t('Geen antwoord: waarschijnlijk de gateway, gebruik de bypass-kabel') },
  sessie: { mark: 'err', level: 'crit', title: t('De module weigerde de diagnosesessie') },
  geweigerd: { mark: 'err', level: 'crit', title: t('De module weigerde de proef') },
});

function ProbeWrite({ ecu, did, allowWrite, connected, onDone }) {
  const [ask, setAsk] = useState(false);
  const [charger, setCharger] = useState(false);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  const run = async () => {
    setBusy(true);
    try {
      const r = await post('/api/coding/probe', { ecu, did: parseInt(did, 16), confirm: true, charger_connected: charger }, { timeout: 60000 });
      setRes(r); setAsk(false); onDone && onDone(r);
    } catch (e) { setAsk(false); toast('error', errText(e)); }
    finally { setBusy(false); }
  };
  const v = res && (PROBE_VERDICT()[res.verdict] || PROBE_VERDICT().geweigerd);
  return html`<div class="probe">
    <div class="row wrap">
      <${Btn} icon="shield" disabled=${!connected || busy} onClick=${() => { setRes(null); setAsk(true); }}>${t('Schrijfrecht testen')}<//>
      <span class="small muted">${t('Schrijft niets nieuws: kijkt alleen of AutoCAN dit blok mag schrijven.')}</span>
    </div>
    ${v && html`<div class=${`probe-v lv-${v.level}`} role="status">
      <${StatusMark} kind=${v.mark} size=${16} />
      <div class="col" style="gap:2px"><b>${v.title}</b><span class="small muted">${res.explain}</span>
        ${res.backup && html`<span class="tiny faint">${t('Back-up gemaakt vóór de proef.')}</span>`}</div>
    </div>`}
    <${Dialog} open=${ask} title=${t('Schrijfrecht testen?')} confirmText=${t('Ja, test nu')} busy=${busy} confirmDisabled=${!allowWrite}
      onCancel=${() => setAsk(false)} onConfirm=${run}>
      <p style="margin:0 0 10px">${t(PROBE_TEXT)}</p>
      <ul>
        <li>${t('Auto stil, contact aan, motor uit. Dezelfde controles als bij echt schrijven (snelheid, accu).')}</li>
        <li>${t('Antwoordt de module niet, dan houdt de gateway ze meestal tegen: gebruik dan de bypass-kabel.')}</li>
      </ul>
      ${!allowWrite && html`<div style="margin-top:8px"><${Note} level="crit">${NAMES.schrijven} ${t('staat uit bij Instellingen')}.<//></div>`}
      <label class="check" style="margin-top:12px"><input type="checkbox" checked=${charger} onChange=${(e) => setCharger(e.currentTarget.checked)} /><span>${t('Er hangt een acculader aan de auto')}</span></label>
    <//>
  </div>`;
}

const ecuName = (b) => (b.ecu && b.ecu.name) || t('Module');

function BackupList({ refreshKey, onRestored }) {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const [ask, dlg] = useConfirm();
  const load = async () => { try { const r = await get('/api/coding/backups'); setItems(r.items || r.backups || (Array.isArray(r) ? r : [])); setErr(null); } catch (e) { setErr(e); } };
  useEffect(() => { load(); }, [refreshKey]);
  const restore = async (b) => {
    const charger = { current: false };
    const ok = await ask({ title: t('Backup terugzetten?'), danger: true, confirmText: t('Ja, terugzetten'),
      body: html`<ul><li>${t('Module')} <b>${ecuName(b)}</b> ${t('krijgt de gegevens van')} ${dateTime(b.created)} ${t('terug')}.</li>
        <li>${t('Alleen met de auto stil, motor uit, liefst met een acculader.')}</li>
        <li>${t('Na het terugzetten leest AutoCAN het blok opnieuw om te controleren.')}</li></ul>
        <label class="check"><input type="checkbox" onChange=${(e) => { charger.current = e.currentTarget.checked; }} /><span>${t('Er hangt een acculader aan de auto')}</span></label>` });
    if (!ok) return;
    const r = await attempt(() => post(`/api/coding/backups/${encodeURIComponent(b.id)}/restore`, { confirm: true, charger_connected: charger.current }, { timeout: 60000 }));
    if (r) { onRestored(r); load(); }
  };
  return html`<${Card} title=${t('Backups')} icon="backup" flush sub=${t('Worden automatisch gemaakt vóór elke wijziging')}>
    ${err ? html`<div style="padding:0 16px 16px"><${ErrorNote} error=${err} onRetry=${load} /></div>`
      : !items ? html`<div style="padding:0 16px 16px"><div class="prog ind"><i></i></div></div>`
      : !items.length ? html`<${Empty} icon="backup" title=${t('Nog geen backups')}>${t('Er wordt er één gemaakt zodra je iets schrijft.')}<//>`
      : html`<div class="list" style="margin-top:8px">${items.map((b) => html`<div class="li" key=${b.id}>
        <div class="grow col" style="gap:0"><span class="t ellipsis">${ecuName(b)} · DID ${b.did != null ? b.did.toString(16).toUpperCase() : DASH}</span>
          <span class="s">${b.created ? ago(b.created) : DASH}${b.reason ? ` · ${b.reason}` : ''}${b.hex ? ` · ${b.hex.length / 2} bytes` : ''}</span></div>
        <${FileBtn} path=${`/api/coding/backups/${encodeURIComponent(b.id)}/download?format=json`} name=${`autocan-backup-${String(b.id).replace(/[^A-Za-z0-9_-]+/g, '_').slice(-40)}.json`}>${t('Download')}<//>
        ${b.critical ? html`<a class="btn sm" href=${`#module?key=${encodeURIComponent((b.ecu && b.ecu.key) || '')}&tab=coderen`}>${t('Terugzetten bij de module')}</a>`
          : html`<${AsyncBtn} sm icon="backup" onClick=${() => restore(b)}>${t('Terugzetten')}<//>`}
      </div>`)}</div>
      <p class="small muted" style="margin:8px 16px 14px">${t('Bewaar een kopie buiten je computer (Download hierboven, of Exporteren > Coding-backups). Het bestand bevat het hele blok en kan met elke UDS-tool worden teruggezet, ook zonder AutoCAN.')}</p>`}
    ${dlg}
  <//>`;
}

const didHex = (d) => d.toString(16).toUpperCase().padStart(4, '0');

function DidScan({ ecu, onPick, connected }) {
  const [from, setFrom] = useState('f100');
  const [to, setTo] = useState('f1ff');
  const [jobId, setJobId] = useState(null);
  const [result, setResult] = useState(null);
  const job = useJob(jobId);
  const load = async () => { try { setResult(await get(`/api/ecus/${encodeURIComponent(ecu)}/dids`)); } catch (e) { console.warn('DID-resultaat', e); toast('error', errText(e)); } };
  useEffect(() => { if (job && job.state === 'done') load(); }, [job && job.state]);
  const start = async () => {
    const r = await attempt(() => post(`/api/ecus/${encodeURIComponent(ecu)}/didscan`, { from: parseInt(from, 16), to: parseInt(to, 16) }, { timeout: 15000 }));
    if (r && r.id) { jobs.set((j) => ({ ...j, [r.id]: r })); setJobId(r.id); }
  };
  return html`<div class="col" style="gap:10px">
    <p class="small muted" style="margin:0">${t('Waar deze module haar instellingen bewaart, verschilt per auto. Scan een bereik om de juiste DID op lengte en inhoud te herkennen. Het standaardbereik F100–F1FF bevat alleen identificatie (VIN, onderdeelnummers) en')} <b>${t('nooit')}</b> ${t('de proxi zelf: kies voor het blok met instellingen een breder bereik, bv. 5000–5EFF. Dat duurt een paar minuten.')}</p>
    <div class="row wrap">
      <${Btn} sm kind="ghost" onClick=${() => { setFrom('f100'); setTo('f1ff'); }}>${t('Identificatie (F100–F1FF)')}<//>
      <${Btn} sm kind="ghost" onClick=${() => { setFrom('5000'); setTo('5eff'); }}>${t('Zoek proxi (lang: 5000–5EFF)')}<//>
    </div>
    <div class="row wrap">
      <${Field} label=${t('Van (hex)')}><input class="inp mono" style="width:110px" value=${from} onInput=${(e) => setFrom(e.currentTarget.value)} /><//>
      <${Field} label=${t('Tot (hex)')}><input class="inp mono" style="width:110px" value=${to} onInput=${(e) => setTo(e.currentTarget.value)} /><//>
      <div style="align-self:flex-end"><${AsyncBtn} icon="search" disabled=${!connected || !ecu} onClick=${start}>${t('Scan')}<//></div>
    </div>
    ${job && html`<${JobCard} job=${job} title=${t('DID-scan')} />`}
    ${result && result.stopped && html`<${Note} level="warn">${result.stopped}<//>`}
    ${result && result.protected > 0 && html`<p class="small muted" style="margin:0">${result.protected} ${t('DID\'s weigerden beveiligd: die vragen om sleutels die AutoCAN niet heeft')}.</p>`}
    ${result && (result.proxi_candidates || []).length > 0 && html`<${Note} level="info" title=${t('Mogelijke proxi-blokken')} icon="search">
      <ul>${result.proxi_candidates.map((c) => html`<li key=${c.did}><b class="mono">${didHex(c.did)}</b> (${c.length} bytes): ${(c.evidence || []).join(' ')}</li>`)}</ul>
      <div class="small muted">${t('Dit is een vermoeden uit lengte en inhoud, geen zekerheid.')}</div>
    <//>`}
    ${result && ((result.dids || []).length ? html`<div class="list" style="max-height:260px;overflow:auto">${result.dids.map((d) => html`<div class="li" key=${d.did}>
        <div class="grow col" style="gap:0"><span class="t mono">${didHex(d.did)} · ${d.length ?? '?'} bytes${d.changed ? t(' · verandert') : ''}</span>
          <span class="s mono ellipsis">${d.ascii || hexBytes(d.value || '')}</span></div>
        <${Btn} sm onClick=${() => onPick(didHex(d.did))}>${t('Gebruik')}<//>
      </div>`)}</div>` : html`<p class="small muted" style="margin:0">${t('Niets gevonden in dit bereik.')}</p>`)}
  </div>`;
}

export function CodingScreen() {
  const st = useStore(appState);
  const veh = useStore(vehicle);
  const connected = st && st.conn && st.conn.state === 'connected';
  const allowWrite = !!(st && st.settings && st.settings.allow_write);
  const [{ data: sgw }] = useSgw();
  const [catalog, setCatalog] = useState(null);
  const [catErr, setCatErr] = useState(null);
  const [applies, setApplies] = useState(true);   // is the built-in catalogue meant for this car? true / false / null (make not known yet)
  const [ecu, setEcu] = useState('');
  const [did, setDid] = useState('');
  const [block, setBlock] = useState(null);
  const [indexBase, setIndexBase] = useState('');
  const [reading, setReading] = useState(false);
  const [selected, setSelected] = useState({});   // fn key -> option value or true
  const [plan, setPlan] = useState(null);
  useEffect(() => { setPlan(null); }, [ecu, did, indexBase, selected]);     // a plan belongs to exactly this choice
  const [planning, setPlanning] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [ack, setAck] = useState(false);
  const [charger, setCharger] = useState(false);
  const [applying, setApplying] = useState(false);
  const [result, setResult] = useState(null);
  const [backupKey, setBackupKey] = useState(0);

  // `applies` missing = an older server: the catalogue was always shown then
  const loadCatalog = async () => { try { const r = await get('/api/coding/catalog'); setCatalog(r.functions || []); setApplies(r.applies === undefined ? true : r.applies); setCatErr(null); } catch (e) { setCatErr(e); } };
  useEffect(() => { loadCatalog(); }, []);

  const ecus = (veh && veh.ecus) || [];
  const fns = Array.isArray(catalog) ? catalog : [];
  const fnKey = (f) => f.key;
  const speed = freshSignal(['speed']);
  const speedKnownZero = speed && speed.v === 0;
  const batt = veh && typeof veh.battery_v === 'number' ? veh.battery_v : null;

  const read = async () => {
    setReading(true); setBlock(null);
    const r = await attempt(() => post('/api/coding/read', { ecu, did: parseInt(did, 16) }, { timeout: 15000 }));
    setReading(false);
    if (r) { setBlock(r); if (Array.isArray(r.functions)) setCatalog(r.functions); setBackupKey((k) => k + 1); }
  };
  const toggle = (f) => setSelected((x) => { const k = fnKey(f); const n = { ...x }; if (k in n) delete n[k]; else n[k] = true; return n; });
  const setOption = (f, v) => setSelected((x) => ({ ...x, [fnKey(f)]: v }));
  const makePlan = async () => {
    const changes = fns.filter((f) => fnKey(f) in selected).map((f) => changeFor(f, selected[fnKey(f)] === true ? undefined : selected[fnKey(f)]));
    setPlanning(true); setResult(null);
    const r = await attempt(() => post('/api/coding/plan', { ecu, did: parseInt(did, 16), changes, ...(indexBase !== '' ? { index_base: Number(indexBase) } : {}) }, { timeout: 15000 }));
    setPlanning(false);
    if (r) setPlan(r);
  };
  const apply = async () => {
    setApplying(true);
    try {
      const r = await post('/api/coding/apply', { plan_id: plan.plan_id, confirm: true, charger_connected: charger }, { timeout: 60000 });
      setResult(r); setPlan(null); setConfirmOpen(false); setAck(false); setBackupKey((k) => k + 1);
      if (r.ok && r.verified) toast('ok', t('Geschreven en gecontroleerd.'));
      else toast('error', r.explain || t('Schrijven is niet gelukt.'));
    } catch (e) {
      setConfirmOpen(false); toast('error', errText(e));
    } finally { setApplying(false); }
  };

  const readHex = block && (block.hex || block.block || block.data);
  const [safetyAck, setSafetyAck] = useState(false);
  const pickedSafety = fns.filter((f) => fnKey(f) in selected && isRijhulp(f));
  const canPlan = !!ecu && /^[0-9a-f]+$/i.test(did) && Object.keys(selected).length > 0 && (!pickedSafety.length || safetyAck);
  const comfortFns = fns.filter((f) => !isRijhulp(f));
  const safetyFns = fns.filter((f) => isRijhulp(f));
  const row = (f) => html`<${CatalogRow} key=${fnKey(f)} fn=${f} checked=${fnKey(f) in selected} onToggle=${() => toggle(f)}
    optionValue=${selected[fnKey(f)] === true ? undefined : selected[fnKey(f)]} onOption=${(v) => setOption(f, v)} />`;
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Coderen')}</h1><p>${t('Instellingen in carrosseriemodules aanpassen, met een backup en controle per stap. Motor, bak, ABS, stuur en airbag kun je hier alleen lezen; die codeer je in Expert bij de module zelf, met een extra bevestiging.')}</p></div></div>
    <${Note} level="warn" title=${t('Nog nooit op een echte auto getest')}>
      ${applies === true ? t('Dit is opgebouwd uit eigen notities en alleen in een test uitgeprobeerd. ') : t('AutoCAN schrijft alleen wat bij jouw auto past. ')}${t('Ga er niet van uit dat het op jouw auto werkt. Gebruik altijd een acculader, verander één ding tegelijk en weet waar je back-up staat (onderaan')}).
    <//>
    ${sgw && html`<div class="row small" style="padding:0 2px"><${SgwLine} data=${sgw} /></div>`}
    ${!allowWrite && html`<${Note} level="info" title=${t('Schrijven staat uit')}>${t('Lezen kan altijd. Om te schrijven zet je dit eerst aan bij Instellingen:')} <a href="#settings">${NAMES.schrijven}</a>.<//>`}

    <${Card} title=${t('1. Module en blok')} icon="chip">
      <div class="col" style="gap:12px">
        <div class="form-grid">
          <${Field} label=${t('Module')} help=${!ecus.length ? t('Doe eerst een Diepe scan op Thuis.') : null}>
            <select class="inp" value=${ecu} onChange=${(e) => { setEcu(e.currentTarget.value); setBlock(null); setPlan(null); }} disabled=${!ecus.length}>
              <option value="">${t('Kies…')}</option>
              ${ecus.map((e) => html`<option value=${e.key} disabled=${isReadOnlyEcu(e)} key=${e.key}>${e.name}${isReadOnlyEcu(e) ? t(' (alleen lezen)') : ''}</option>`)}
            </select><//>
          <${Field} label=${t('DID (hex)')} help=${t('De plaats in de module waar een blok instellingen staat. Niet zeker? Scan hieronder.')}><input class="inp mono" value=${did} placeholder=${t('bv. f1a5')} onInput=${(e) => setDid(e.currentTarget.value.trim())} spellcheck="false" /><//>
        </div>
        <div class="row"><${AsyncBtn} icon="download" disabled=${!connected || !ecu || !did} busy=${reading} onClick=${read}>${t('Blok lezen')}<//></div>
        ${block && html`<${Note} level="ok" title=${t('Gelezen: {v} bytes', { v: block.length ?? readHex.length / 2 })}>
          <div class="mono tiny" style="overflow-wrap:anywhere;max-height:90px;overflow:auto">${readHex ? hexBytes(readHex) : t('Leeg')}</div>
          ${block.backup && html`<div class="small muted" style="margin-top:6px">${t('Backup gemaakt.')}</div>`}
          ${block.candidate && (block.candidate.evidence || []).length > 0 && html`<ul>${block.candidate.evidence.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>`}
          ${block.candidate && html`<div class="small muted">${t('Of dit de proxi is, blijft een vermoeden. Bytes tellen vanaf')}: ${block.candidate.index_base ?? t('onbekend')}.</div>`}<//>`}
        ${block && html`<${ProbeWrite} key=${`${ecu}:${did}`} ecu=${ecu} did=${did} allowWrite=${allowWrite} connected=${connected} onDone=${() => setBackupKey((k) => k + 1)} />`}
        <details class="disc-native"><summary class="small">${t('DID zoeken (scan)')}</summary><div style="margin-top:10px"><${DidScan} ecu=${ecu} connected=${connected} onPick=${setDid} /></div></details>
      </div>
    <//>

    <${Card} title=${t('2. Wat wil je veranderen?')} icon="wrench" sub=${applies === true ? t('Catalogus voor Alfa Romeo Giulia/Stelvio (eigen notities, niet getest)') : applies === false ? null : t('Eerst je auto lezen')}>
      ${applies === false ? html`<${Empty} icon="wrench" title=${t('Geen ingebouwde catalogus voor jouw auto')}>${t('De catalogus hier hoort bij één type auto en zou bij jouw auto iets anders betekenen. Op het tabblad')} <a href="#functions?tab=merk">${t('Voor jouw merk')}</a> ${t('staat wat er voor jouw merk bekend is, met de bron en hoe je het met het juiste programma doet. Je kunt hier wel een module lezen en een back-up maken.')}<//>`
      : applies === null ? html`<${Empty} icon="wrench" title=${t('Lees eerst je auto')}>${t('De ingebouwde catalogus hoort bij één type auto en verschijnt alleen als AutoCAN weet dat het de jouwe is. Doe eerst een scan (Thuis). Op het tabblad')} <a href="#functions?tab=merk">${t('Voor jouw merk')}</a> ${t('staat wat er voor jouw merk bekend is.')}<//>`
      : catErr ? html`<${ErrorNote} error=${catErr} onRetry=${loadCatalog} />`
        : !catalog ? html`<div class="prog ind"><i></i></div>`
        : !fns.length ? html`<${Empty} icon="wrench" title=${t('Geen functies')}>${t('De catalogus is leeg.')}<//>`
        : html`<div class="col" style="gap:10px">
          ${comfortFns.map(row)}
          ${safetyFns.length > 0 && html`<div class="sec-h" style="margin:6px 0 0">${t('Rijhulp')}</div>
            <p class="small muted" style="margin:0">${t('Deze functies helpen je sturen of remmen. Ze raken je veiligheid en vragen een extra bevestiging.')}</p>
            ${safetyFns.map(row)}`}
          ${pickedSafety.length > 0 && html`<${Note} level="crit" title=${t('Dit raakt je veiligheid')}>
            <p style="margin:0 0 8px">${pickedSafety.map((f) => f.name).join(', ')}: ${t('dit beschermt jou of anderen, of is wettelijk geregeld. Wijzigen kan je verzekering raken en is op de openbare weg soms verboden')}.</p>
            <label class="check"><input type="checkbox" checked=${safetyAck} onChange=${(e) => setSafetyAck(e.currentTarget.checked)} /><span>${t('Ik begrijp dat dit mijn eigen verantwoordelijkheid is')}</span></label>
          <//>`}
          <${Field} label=${t('Bytes tellen vanaf')} help=${t('Automatisch leidt het af uit byte 88. Lukt dat niet, kies het dan op basis van je eigen uitlezing.')}>
            <select class="inp" style="max-width:220px" value=${indexBase} onChange=${(e) => setIndexBase(e.currentTarget.value)}>
              <option value="">${t('Automatisch')}</option><option value="0">0</option><option value="1">1</option></select><//>
          <div class="row">
            <${AsyncBtn} kind="primary" icon="doc" busy=${planning} disabled=${!canPlan} onClick=${makePlan}>${t('Maak plan')}<//>
            ${!canPlan && html`<span class="small faint">${pickedSafety.length && !safetyAck && ecu && did ? t('Bevestig eerst de veiligheidsmelding.') : t('Kies een module, DID en minstens één functie.')}</span>`}
          </div>
        </div>`}
    <//>

    ${plan && html`<${PlanCard} plan=${plan} onDiscard=${() => setPlan(null)} onShowConfirm=${() => setConfirmOpen(true)} />`}

    ${result && html`<${Card} title=${t('Resultaat')} icon="checkCircle">
      <div class="col" style="gap:10px">
        <${Status} level=${result.ok && result.verified ? 'ok' : 'crit'}>${result.ok && result.verified ? t('Teruggelezen: klopt') : result.written ? t('Geschreven, maar controle mislukt') : t('Niet geschreven')}<//>
        ${result.explain && html`<p class="small muted" style="margin:0">${result.explain}</p>`}
        ${(result.after_steps || []).length > 0 && html`<${Note} level="warn" title=${t('Nu nog doen')} icon="wrench"><ul>${result.after_steps.map((s, i) => html`<li key=${i}>${s}</li>`)}</ul><//>`}
        <${AfterRecipes} ids=${result.after_recipes} />
        ${result.backup && html`<span class="small muted">${t('Backup bewaard. Terugzetten kan hieronder.')}</span>`}
      </div>
    <//>`}

    <${BackupList} refreshKey=${backupKey} onRestored=${(r) => { setResult(r); toast(r.ok && r.verified ? 'ok' : 'error', r.ok && r.verified ? t('Backup teruggezet en gecontroleerd.') : r.explain || t('Terugzetten is niet gelukt.')); }} />

    <${Dialog} open=${confirmOpen} title=${t('Echt schrijven naar de module?')} danger confirmText=${t('Ja, schrijf nu')} busy=${applying} confirmDisabled=${!ack || !allowWrite}
      onCancel=${() => { setConfirmOpen(false); setAck(false); }} onConfirm=${apply}>
      <ul>
        <li>${t('De auto moet stilstaan, contact aan, motor uit')}. ${speedKnownZero ? html`<span class="c-ok">${t('Snelheid 0 gemeten.')}</span>` : html`<span class="c-warn">${t('Snelheid onbekend: AutoCAN weigert tot ze 0 is.')}</span>`}</li>
        <li>${t('Accu minstens 12,2 V')}. ${batt != null ? html`${t('Gemeten:')} <b class="num">${num(batt, 1)} V</b>.` : html`<span class="c-warn">${t('Spanning onbekend.')}</span>`} ${t('Een acculader is sterk aangeraden')}.</li>
        <li>${t('AutoCAN maakt eerst automatisch een backup, schrijft dan en leest terug ter controle. Terugzetten kan onderaan bij Backups.')}</li>
        <li>${t('Lukt beveiligde toegang niet (NRC 0x33), dan heb je een diagnoseprogramma nodig dat de sleutels van je merk heeft (op het tabblad Voor jouw merk staat per merk welk programma).')}</li>
      </ul>
      ${pickedSafety.length > 0 && html`<${Note} level="crit" title=${t('Dit raakt je veiligheid')}>${pickedSafety.map((f) => f.name).join(', ')}. ${t('Dit kan wettelijk verboden zijn en je verzekering raken')}.<//>`}
      ${plan && plan.warnings && plan.warnings.length > 0 && html`<${Note} level="warn" title=${t('Voor deze wijziging')}><ul>${plan.warnings.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
      ${plan && plan.after_steps && plan.after_steps.length > 0 && html`<${Note} level="info" title=${t('Daarna doe jij zelf')} icon="wrench"><ul>${plan.after_steps.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
      ${!allowWrite && html`<div style="margin-top:8px"><${Note} level="crit">${NAMES.schrijven} ${t('staat uit bij Instellingen')}.<//></div>`}
      <label class="check" style="margin-top:12px"><input type="checkbox" checked=${charger} onChange=${(e) => setCharger(e.currentTarget.checked)} /><span>${t('Er hangt een acculader aan de auto')}</span></label>
      <label class="check" style="margin-top:6px"><input type="checkbox" checked=${ack} onChange=${(e) => setAck(e.currentTarget.checked)} /><span>${t('Ik heb dit gelezen en neem het risico zelf')}</span></label>
    <//>
  </div>`;
}
