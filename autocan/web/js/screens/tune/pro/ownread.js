// Tunen > Overzicht (Expert) > Je eigen motorcomputer uitlezen: the owner reads the memory of their OWN engine or gearbox computer.
// AutoCAN ships no keys, no key algorithms and no memory maps; the key (a file you approve) and the memory layout come from you.
// Read only. The backend (autocan/tune/pro/ownread*.py) decides what is allowed; nothing here is a safety rule.
import { html, useState, useEffect, useRef } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Empty, Field, Disclosure, Progress } from '../../../ui.js';
import { get, post, api, toast, errText } from '../../../api.js';
import { openTab } from '../../../nav.js';
import { setSel, refreshTune } from '../common.js';
import { t } from '../../../i18n.js';

const P = '/api/tune/pro/ownread';
const KINDS = { motor: 'Motorcomputer', versnellingsbak: 'Versnellingsbakcomputer' };
const OUTCOME = { doorgelaten: ['ok', 'Doorgelaten'], geweigerd: ['warn', 'Geweigerd'], geen_antwoord: ['info', 'Geen antwoord'] };
const BLANK = { id: '', name: '', kind: 'motor', tx_id: '0x7E0', rx_id: '', extended: false, session: '0x02', security_level: '', key_file: '',
  memory_base: '0x0', image_size: '', regions: '', read_service: '0x35', max_chunk: '' };
const hex = (n) => `0x${Number(n).toString(16).toUpperCase()}`;
const val = (e) => e.currentTarget.value;

/** "0x0-0xFFFF, 0x20000-0x2FFFF" -> [[0, 65535], [131072, 196607]]; null when it does not parse (the backend then says what is wrong). */
export function parseRegions(text, size) {
  const t = String(text || '').trim();
  if (!t) return size > 0 ? [[0, size - 1]] : [];
  const out = [];
  for (const part of t.split(/[,;\n]+/)) {
    const m = part.trim().match(/^(0x[0-9a-f]+|\d+)\s*(?:-|\.\.|tot)\s*(0x[0-9a-f]+|\d+)$/i);
    if (!m) return null;
    out.push([Number(m[1]), Number(m[2])]);
  }
  return out;
}
const toForm = (c) => ({ id: c.id, name: c.name, kind: c.kind, tx_id: hex(c.tx_id), rx_id: c.rx_id == null ? '' : hex(c.rx_id), extended: !!c.extended, session: hex(c.session),
  security_level: c.security_level == null ? '' : hex(c.security_level), key_file: c.key_file || '', memory_base: hex(c.memory_base), image_size: String(c.image_size),
  regions: (c.read_regions || []).map(([s, e]) => `${hex(s)}-${hex(e)}`).join(', '), read_service: hex(c.read_service), max_chunk: c.max_chunk == null ? '' : String(c.max_chunk) });

function body(f) {
  const regions = parseRegions(f.regions, Number(f.image_size));
  if (regions === null) throw new Error(t('Leesgebieden: schrijf ze als 0x0-0xFFFF, gescheiden door een komma.'));
  const o = { name: f.name, kind: f.kind, tx_id: f.tx_id, extended: f.extended, session: f.session, memory_base: f.memory_base, image_size: f.image_size,
    read_regions: regions, read_service: f.read_service };
  if (f.id) o.id = f.id;
  if (f.rx_id) o.rx_id = f.rx_id;
  if (f.security_level) o.security_level = f.security_level;
  if (f.key_file) o.key_file = f.key_file;
  if (f.max_chunk) o.max_chunk = f.max_chunk;
  return o;
}
/** The backend sends the reasons a read is refused as problems[]; show all of them, not just the headline. */
const problemsOf = (e) => (e && e.data && Array.isArray(e.data.problems) ? e.data.problems : []);

function ProbeResult({ r }) {
  if (!r) return null;
  const [level, label] = OUTCOME[r.outcome] ? [OUTCOME[r.outcome][0], t(OUTCOME[r.outcome][1])] : ['info', r.outcome];
  return html`<${Note} level=${level} title=${`Gateway-proef: ${label}`}>
    <p style="margin:0 0 4px" data-ownread-probe=${r.outcome}>${r.text}</p>
    <p class="small muted" style="margin:0">${t('Verstuurd: {lijst}.', { lijst: (r.sent || []).join(', ') || t('niets') })} ${t('AutoCAN stuurt nooit een sleutel en bewaart de seed niet.')}</p>
    ${r.outcome === 'geweigerd' && html`<p class="small" style="margin:6px 0 0">${t('Een Security Gateway kan alle gereedschap blokkeren. Zet bij Instellingen de Security Gateway goed (Auto-gateway: omzeild of met bypass-kabel), of sluit je adapter op een eigen aftakking achter de gateway aan. AutoCAN omzeilt de gateway zelf niet.')}</p>`}
  <//>`;
}

function Job({ job, onCancel }) {
  if (!job || job.state === 'idle') return null;
  const running = job.state === 'running';
  const done = job.state === 'done';
  const level = done ? 'ok' : job.state === 'failed' ? 'warn' : 'info';
  const title = done ? t('Uitgelezen') : running ? t('Bezig: {naam}', { naam: job.name || '' }) : job.state === 'failed' ? t('Uitlezen mislukt') : t('Afgebroken');
  return html`<${Note} level=${level} title=${title}>
    <div data-ownread-job=${job.state}>
      ${running && html`<${Progress} value=${job.progress} /><p class="small muted" style="margin:6px 0 0">${Math.round((job.progress || 0) * 100)}%${job.phase ? ` · ${job.phase}` : ''}</p>`}
      ${job.message && html`<p style="margin:6px 0 0">${job.message}</p>`}
      ${running && html`<div style="margin-top:8px"><${AsyncBtn} sm onClick=${onCancel}>${t('Afbreken')}<//></div>`}
    </div>
  <//>`;
}

export default function OwnRead() {
  const [st, setSt] = useState(null);
  const [err, setErr] = useState(null);
  const [form, setForm] = useState(BLANK);
  const [formErr, setFormErr] = useState(null);
  const [probes, setProbes] = useState({});
  const [problems, setProblems] = useState([]);
  const timer = useRef(null);
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));
  const load = () => get(`${P}/status`).then((s) => { setSt(s); return s; }).catch((e) => { setErr(errText(e)); return null; });
  useEffect(() => { load(); }, []);
  const running = st && st.job && st.job.state === 'running';
  useEffect(() => {
    if (!running) return undefined;
    timer.current = setInterval(async () => {
      try { const j = await get(`${P}/job`); setSt((s) => (s ? { ...s, job: j } : s)); if (j.state !== 'running') { clearInterval(timer.current); refreshTune(); } } catch { /* the next tick tries again */ }
    }, 1500);
    return () => clearInterval(timer.current);
  }, [running]);
  if (err && !st) return html`<${Note} level="warn" title=${t('Laden mislukt')}>${err}<//>`;
  if (!st) return html`<${Empty} title=${t('Laden...')} />`;

  const save = async () => {
    setFormErr(null);
    try { await post(`${P}/configs`, body(form)); toast('ok', t('Leesmethode bewaard.')); setForm(BLANK); await load(); } catch (e) { setFormErr(errText(e)); }
  };
  const remove = async (c) => { try { await api(`${P}/configs/${c.id}`, { method: 'DELETE' }); await load(); if (form.id === c.id) setForm(BLANK); } catch (e) { toast('error', errText(e)); } };
  const probe = async (c) => {
    try { const r = await post(`${P}/configs/${c.id}/probe`, {}); setProbes((p) => ({ ...p, [c.id]: r })); setProblems([]); } catch (e) { const pr = problemsOf(e); setProblems(pr); if (!pr.length) toast('error', errText(e)); }
  };
  const read = async (c) => {
    setProblems([]);
    try { await post(`${P}/configs/${c.id}/read`, {}); await load(); } catch (e) { const p = problemsOf(e); setProblems(p); if (!p.length) toast('error', errText(e)); }
  };
  const cancel = async () => { try { await post(`${P}/job/cancel`, {}); await load(); } catch (e) { toast('error', errText(e)); } };
  const openFinder = (image) => { setSel({ image: image.id }); openTab('tune', 'kaarten'); };
  const job = st.job || {};
  const busy = job.state === 'running';
  const approved = st.key_files.filter((k) => k.approved);

  return html`<div class="stack" style="gap:12px" data-ownread>
    <${Note} level="info" title=${t('Alleen lezen, met jouw eigen gegevens')} icon="lock">
      <p style="margin:0 0 6px">${t('Je eigen motorcomputer uitlezen. AutoCAN levert geen sleutels; de sleutel en de geheugenindeling komen van jou. Alleen lezen.')}</p>
      ${st.warning_nl && html`<p class="small" style="margin:0 0 6px">${st.warning_nl}</p>`}
      <details><summary class="small">${t('Wat AutoCAN wel en niet doet')}</summary>
        <ul class="small">${(st.notes_nl || []).concat(st.cannot_nl || []).map((n, i) => html`<li key=${i}>${n}</li>`)}</ul></details>
    <//>

    <${Card} title=${t('Jouw leesmethodes')} icon="list" sub=${t('Per computer één methode; ze staan alleen op dit toestel')}>
      ${st.configs.length === 0 ? html`<p class="small muted" style="margin:0">${t('Nog geen leesmethode. Vul hieronder de gegevens van je computer in.')}</p>` : html`<div class="list tn-list">${st.configs.map((c) => html`<div class="li" key=${c.id} data-ownread-config=${c.id}>
        <div class="col grow" style="gap:1px"><span class="t">${c.name}</span>
          <span class="s">${KINDS[c.kind] ? t(KINDS[c.kind]) : c.kind} · ${t('adres {adres}', { adres: hex(c.tx_id) })} · ${t('{n} bytes', { n: c.image_size })}${c.key_file ? ` · ${t('sleutelbestand {naam}', { naam: c.key_file })}` : ''}</span></div>
        <div class="row wrap" style="gap:6px">
          <${AsyncBtn} sm onClick=${() => probe(c)}>${t('Gateway-proef')}<//>
          <${AsyncBtn} sm kind="primary" disabled=${busy} why=${busy ? t('Er loopt al een uitlezing.') : undefined} onClick=${() => read(c)}>${t('Uitlezen')}<//>
          <${Btn} sm kind="ghost" onClick=${() => { setForm(toForm(c)); setFormErr(null); }}>${t('Aanpassen')}<//>
          <${AsyncBtn} sm kind="ghost" onClick=${() => remove(c)}>${t('Verwijderen')}<//>
        </div></div>`)}</div>`}
      ${st.configs.map((c) => probes[c.id] && html`<${ProbeResult} key=${c.id} r=${probes[c.id]} />`)}
      <p class="small muted" style="margin:0">${t('De Gateway-proef kijkt alleen of de computer je binnenlaat: ze vraagt om een sessie en een seed en stuurt nooit een sleutel. Staat er een Security Gateway tussen, zet die dan goed bij Instellingen (omzeild, of een bypass-kabel of eigen aftakking achter de gateway).')}</p>
      ${problems.length > 0 && html`<${Note} level="warn" title=${t('Uitlezen kan nu niet')} data-ownread-problems><ul class="small" style="margin:0;padding-left:18px">${problems.map((p, i) => html`<li key=${i}>${p}</li>`)}</ul><//>`}
      <${Job} job=${job} onCancel=${cancel} />
      ${job.state === 'done' && job.image && html`<${Note} level="ok" title=${t('Beeld bewaard bij je beelden')}>
        <p style="margin:0 0 6px">${t('Het gelezen geheugen staat nu bij je beelden')}${job.sha256 ? ` (${t('controlegetal {nr}', { nr: String(job.sha256).slice(0, 12) })})` : ''}. ${t('Open het in de Kaartzoeker om te zien welke tabellen erin staan.')}</p>
        <${Btn} sm kind="primary" icon="search" onClick=${() => openFinder(job.image)} data-ownread-open>${t('Openen in de Kaartzoeker')}<//>
      <//>`}
    <//>

    <${Card} title=${form.id ? t('Leesmethode aanpassen') : t('Nieuwe leesmethode')} icon="chip" sub=${t('Getallen mag je als 0x7E0 of gewoon als 2016 typen')}>
      ${formErr && html`<${Note} level="warn" title=${t('Dit klopt nog niet')} data-ownread-formerr>${formErr}<//>`}
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t('Naam')} cls="grow"><input class="inp" maxlength="60" placeholder=${t('Bijvoorbeeld: Mijn motorcomputer')} value=${form.name} onInput=${(e) => set('name', val(e))} /><//>
        <${Field} label=${t('Soort computer')}><select class="inp" value=${form.kind} onChange=${(e) => set('kind', val(e))}>${Object.entries(KINDS).map(([k, v]) => html`<option key=${k} value=${k}>${t(v)}</option>`)}</select><//>
      </div>
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t('Adres van de computer')} help=${t('Waar AutoCAN naartoe vraagt, bv. 0x7E0.')}><input class="inp mono" value=${form.tx_id} onInput=${(e) => set('tx_id', val(e))} /><//>
        <${Field} label=${t('Adres van het antwoord')} help=${t('Leeg laten als het standaard is (meestal adres plus 8).')}><input class="inp mono" value=${form.rx_id} onInput=${(e) => set('rx_id', val(e))} /><//>
        <label class="row" style="gap:6px"><input type="checkbox" checked=${form.extended} onChange=${(e) => set('extended', e.currentTarget.checked)} /> ${t('Lange adressen (29 bit)')}</label>
      </div>
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t('Sessie')} help=${t('Meestal 0x02 (programmeer) of 0x03 (uitgebreid).')}><input class="inp mono" value=${form.session} onInput=${(e) => set('session', val(e))} /><//>
        <${Field} label=${t('Beveiligingsniveau')} help=${t('Leeg als de computer geen sleutel vraagt. Altijd een oneven getal, bv. 0x01.')}><input class="inp mono" value=${form.security_level} onInput=${(e) => set('security_level', val(e))} /><//>
        <${Field} label=${t('Sleutelbestand')} help=${t('Alleen nodig bij een beveiligingsniveau.')}>
          <select class="inp" value=${form.key_file} onChange=${(e) => set('key_file', val(e))} disabled=${!form.security_level} aria-label=${t('Sleutelbestand')}>
            <option value="">${t('Geen')}</option>${approved.map((k) => html`<option key=${k.file} value=${k.file}>${k.file}</option>`)}</select><//>
      </div>
      ${form.security_level && approved.length === 0 && html`<${Note} level="info" title=${t('Nog geen goedgekeurd sleutelbestand')} data-ownread-nokey>
        ${t('Zet je eigen sleutelbestand in')} <span class="mono">${st.keys_dir}</span>. ${t('Daarna zet je bij Instellingen, eigen plug-ins, het gebruik van eigen plug-ins aan en keur je het bestand goed (AutoCAN onthoudt het controlegetal; verandert het bestand, dan moet je opnieuw goedkeuren).')}
        ${st.key_files.filter((k) => !k.approved).length > 0 ? ` ${t('Wacht nog op goedkeuring: {lijst}.', { lijst: st.key_files.filter((k) => !k.approved).map((k) => k.file).join(', ') })}` : ''}<//>`}
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t('Begin van het geheugen')}><input class="inp mono" value=${form.memory_base} onInput=${(e) => set('memory_base', val(e))} /><//>
        <${Field} label=${t('Grootte (bytes)')}><input class="inp mono" inputmode="numeric" placeholder=${t('bv. 2097152')} value=${form.image_size} onInput=${(e) => set('image_size', val(e))} /><//>
        <${Field} label=${t('Leesgebieden')} cls="grow" help=${t('Leeg = alles. Anders bv. 0x0-0xFFFF, 0x20000-0x2FFFF.')}><input class="inp mono" value=${form.regions} onInput=${(e) => set('regions', val(e))} /><//>
      </div>
      <${Disclosure} summary=${t('Meer instellingen')}>
        <div class="row wrap" style="gap:10px;align-items:flex-end">
          <${Field} label=${t('Manier van lezen')} help=${t('0x35 vraagt de computer het geheugen te sturen; 0x23 leest stukje voor stukje.')}><select class="inp" value=${form.read_service} onChange=${(e) => set('read_service', val(e))}>
            <option value="0x35">${t('0x35 (geheugen sturen)')}</option><option value="0x23">${t('0x23 (stuk voor stuk lezen)')}</option></select><//>
          <${Field} label=${t('Stukgrootte (bytes)')} help=${t('Alleen bij 0x23. Leeg = standaard.')}><input class="inp mono" inputmode="numeric" value=${form.max_chunk} onInput=${(e) => set('max_chunk', val(e))} /><//>
        </div>
      <//>
      <div class="row" style="gap:8px"><${AsyncBtn} kind="primary" onClick=${save}>${form.id ? t('Wijziging bewaren') : t('Leesmethode bewaren')}<//>${form.id && html`<${Btn} kind="ghost" onClick=${() => { setForm(BLANK); setFormErr(null); }}>${t('Annuleren')}<//>`}</div>
    <//>
  </div>`;
}
export { OwnRead };
