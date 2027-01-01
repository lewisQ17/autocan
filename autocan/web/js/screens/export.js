// Exporteren: pick what you want to take with you and get one zip; convert log files. Also home to the small helpers the v3
// feature screens share (copy, file download, polling, plain-language confidence), because UI-FEATURES owns no other shared file.
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { loadPref, savePref } from '../store.js';
import { get, api, toast, errText, attempt, ApiError, UI_HEADER } from '../api.js';
import { Card, Btn, AsyncBtn, Empty, ErrorNote, Note, Field, Disclosure } from '../ui.js';
import { bytesText } from '../format.js';
import { useExpert, saveBlob, serverExport } from '../widgets.js';
import { GarageReportButton } from '../report.js';
import { BackupCard } from './v9/program.js';          // it uses the file helpers below; both sides only when drawing
import { t } from '../i18n.js';

export { useExpert };

// ---------------------------------------------------------------- shared helpers
/** Items out of a response that may be {items: []}, {<key>: []} or a bare list. Anything else is an empty list. */
export function listOf(r, ...keys) {
  if (Array.isArray(r)) return r;
  if (!r || typeof r !== 'object') return [];
  for (const k of ['items', ...keys]) if (Array.isArray(r[k])) return r[k];
  return [];
}

/** Runs fn now and then every ms, one at a time, never while the tab is hidden; stops with the component. */
export function usePoll(fn, ms, deps = []) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    let stopped = false;
    let timer = null;
    const tick = async () => {
      if (stopped) return;
      if (document.visibilityState !== 'hidden') {
        try { await ref.current(); } catch (e) { console.warn('verversen mislukt', e); }
      }
      if (!stopped) timer = setTimeout(tick, ms);
    };
    tick();
    return () => { stopped = true; clearTimeout(timer); };
  }, deps);
}

/** Copies text; the Clipboard API is missing on plain-http LAN pages, so fall back to a hidden textarea. */
export async function copyText(text, okMsg = t('Gekopieerd.')) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      toast('ok', okMsg);
      return true;
    }
  } catch (e) { console.warn('klembord geweigerd', e); }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
  document.body.appendChild(ta);
  ta.select();
  let done = false;
  try { done = document.execCommand('copy'); } catch (e) { console.warn('kopiëren mislukt', e); }
  ta.remove();
  toast(done ? 'ok' : 'warn', done ? okMsg : t('Kopiëren lukte niet in deze browser. Selecteer de tekst en kopieer ze zelf.'));
  return done;
}

/** Copyable preformatted text. */
export function CopyBlock({ text, label = t('Kopieer') }) {
  return html`<div class="col" style="gap:6px">
    <pre class="prop-pre mono" style="overflow-x:auto;white-space:pre-wrap;overflow-wrap:anywhere">${text}</pre>
    <div class="row"><${Btn} sm icon="doc" onClick=${() => copyText(text)}>${label}<//></div>
  </div>`;
}

function uiToken() {
  try { return document.querySelector('meta[name="autocan-ui-token"]')?.content || '1'; } catch { return '1'; }
}

/** Fetches a file (GET, or POST when body is given) and saves it. Throws ApiError with a Dutch message; never hangs past timeout. */
export async function saveFile(path, name, body, timeout = 120000) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeout);
  try {
    let res;
    try {
      res = await fetch(path, {
        method: body === undefined ? 'GET' : 'POST',
        headers: { [UI_HEADER]: uiToken(), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: ctl.signal,
        cache: 'no-store',
      });
    } catch (e) {
      if (e.name === 'AbortError') throw new ApiError(t('Geen antwoord binnen {round} s.', { round: Math.round(timeout / 1000) }), 'timeout');
      throw new ApiError(t('De AutoCAN-server antwoordt niet.'), 'network');
    }
    if (!res.ok) {
      let data = null;
      try { data = await res.json(); } catch { /* the status code below is what we have */ }
      throw new ApiError((data && data.error) || t('Dit bestand maken lukte niet.'), (data && data.code) || 'internal', res.status, data);
    }
    const blob = await res.blob();
    const m = /filename="?([^";]+)"?/.exec(res.headers.get('Content-Disposition') || '');
    saveBlob(blob, (m && m[1]) || name);
    return true;
  } finally {
    clearTimeout(timer);
  }
}

/** Button that downloads a file and reports problems in Dutch. */
export function FileBtn({ path, name, children, icon = 'download', kind, sm = true }) {
  const run = async () => {
    try { await saveFile(path, name); toast('ok', t('Bestand opgeslagen.')); }
    catch (e) { toast('error', errText(e)); }
  };
  return html`<${AsyncBtn} sm=${sm} kind=${kind} icon=${icon} onClick=${run}>${children}<//>`;
}

/** How sure we are, in words. Unknown stays unknown. */
export function confidenceText(c) {
  if (typeof c === 'number') return c >= 0.8 ? t('Vrij zeker') : c >= 0.5 ? t('Waarschijnlijk') : t('Onzeker');
  const s = String(c || '').toLowerCase();
  if (/onbevestigd|niet bevestigd/.test(s)) return t('Niet bevestigd');
  if (/fabrikant|verified|^hoog|high/.test(s)) return t('Vrij zeker');
  if (/meerdere|midd|medium|waarschijnlijk/.test(s)) return t('Meerdere bronnen');
  if (/een_bron|eén|een bron|laag|low|forum|poster|onzeker|community/.test(s)) return t('Eén bron, onzeker');
  return t('Zekerheid onbekend');
}

export function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return url; }
}

export function SourceLinks({ sources }) {
  if (!sources || !sources.length) return html`<span class="muted">${t('Geen bron bekend')}</span>`;
  return html`<ul style="margin:0;padding-left:18px">${sources.map((s, i) => html`<li key=${i}>${/^https?:/.test(s)
    ? html`<a href=${s} target="_blank" rel="noopener noreferrer">${hostOf(s)}</a>`
    : s}</li>`)}</ul>`;
}

/** Hidden file picker behind a normal button. */
export function PickFile({ accept, onFile, children, icon = 'upload', busy, kind, sm = true }) {
  const ref = useRef(null);
  return html`<span>
    <input ref=${ref} type="file" accept=${accept} class="sr" tabindex="-1" aria-hidden="true"
      onChange=${(e) => { const f = e.currentTarget.files && e.currentTarget.files[0]; e.currentTarget.value = ''; if (f) onFile(f); }} />
    <${Btn} sm=${sm} kind=${kind} icon=${icon} busy=${busy} onClick=${() => ref.current && ref.current.click()}>${children}<//>
  </span>`;
}

// ---------------------------------------------------------------- screen
function Choice({ item, checked, onToggle }) {
  const empty = item.count === 0;
  return html`<label class=${`li exp-choice ${empty ? 'dim' : ''}`} style=${empty ? 'cursor:default' : 'cursor:pointer'}>
    <input type="checkbox" checked=${checked && !empty} disabled=${empty} onChange=${onToggle} />
    <span class="grow col" style="gap:1px">
      <span class="t">${item.label_nl || item.label || item.name || item.id}</span>
      ${(item.what_nl || item.description) && html`<span class="s">${item.what_nl || item.description}</span>`}
    </span>
    ${empty ? html`<span class="small faint nowrap">${t('leeg')}</span>` : item.count != null && html`<span class="small muted num nowrap">${item.count}</span>`}
    ${item.bytes != null && html`<span class="small faint num nowrap">${bytesText(item.bytes)}</span>`}
  </label>`;
}

function Converter() {
  const expert = useExpert();
  const [to, setTo] = useState('csv');
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  if (!expert) return null;
  const convert = async (file) => {
    setBusy(true); setRes(null);
    const form = new FormData();
    form.append('file', file);
    form.append('to', to);
    const r = await attempt(() => api('/api/logs/convert', { method: 'POST', form, timeout: 120000 }));
    setBusy(false);
    if (r) setRes(r);
  };
  return html`<${Card} title=${t('Logbestand omzetten')} icon="refresh" sub=${t('ASC, candump, SavvyCAN-CSV, CRTD of BLF')}>
    <div class="col" style="gap:12px">
      <div class="row wrap" style="align-items:flex-end">
        <${Field} label=${t('Omzetten naar')}>
          <select class="inp" style="width:auto" value=${to} onChange=${(e) => setTo(e.currentTarget.value)}>
            ${['csv', 'asc', 'candump', 'crtd'].map((f) => html`<option value=${f}>${f.toUpperCase()}</option>`)}
          </select><//>
        <${PickFile} sm=${false} accept=".asc,.log,.csv,.crtd,.blf,.txt,.jsonl,.trc,.pcap,.pcapng" busy=${busy} onFile=${convert}>${t('Kies een bestand')}<//>
      </div>
      ${res && html`<${Note} level="ok" title=${t('Omgezet')}>
        ${res.frames != null ? t('{frames} berichten. ', { frames: res.frames }) : ''}${res.note || ''}
        ${res.download && html`<div style="margin-top:8px"><${FileBtn} path=${res.download} name=${res.name || t('omgezet.{to}', { to })}>${t('Download')}<//></div>`}
      <//>`}
    </div>
  <//>`;
}

export function ExportScreen() {
  const [catalog, setCatalog] = useState(null);
  const [err, setErr] = useState(null);
  const [picked, setPicked] = useState(() => loadPref('exportPicked', null));
  const [busy, setBusy] = useState(false);
  const load = async () => {
    setErr(null);
    try { setCatalog(listOf(await get('/api/export/catalog'), 'what', 'catalog')); } catch (e) { setErr(e); }
  };
  useEffect(() => { load(); }, []);
  const expert = useExpert();
  // The garage report has its own card below; dyno estimates and coding backups are Expert things.
  const EXPERT_ONLY = new Set(['dyno', 'coding_backups']);
  const items = (catalog || []).filter((c) => c.id !== 'rapport' && (expert || !EXPERT_ONLY.has(c.id)));
  const ids = items.filter((c) => c.count !== 0).map((c) => c.id);       // something empty is never ticked
  const chosen = picked ? picked.filter((p) => ids.includes(p)) : ids;
  const toggle = (id) => {
    const next = chosen.includes(id) ? chosen.filter((x) => x !== id) : [...chosen, id];
    setPicked(next);
    savePref('exportPicked', next);
  };
  const doExport = async () => {
    setBusy(true);
    try {
      await serverExport(chosen, 'zip', t('autocan-export-{slice}.zip', { slice: new Date().toISOString().slice(0, 10) }));
      toast('ok', t('Export opgeslagen.'));
    } catch (e) { toast('error', errText(e)); }
    finally { setBusy(false); }
  };
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Exporteren')}</h1><p>${t('Neem je gegevens mee: kies wat je wilt en je krijgt één bestand op je toestel. Er wordt niets online gezet.')}</p></div></div>
    ${err && html`<${ErrorNote} title=${t('De lijst laden lukte niet')} error=${err} onRetry=${load} />`}
    ${!err && !catalog && html`<${Card}><div class="prog ind"><i></i></div><//>`}
    ${catalog && !items.length && html`<${Card}><${Empty} icon="download" title=${t('Nog niets om te exporteren')}>${t('Doe een scan of maak een rit; daarna verschijnt het hier.')}<//><//>`}
    ${items.length > 0 && html`<${Card} title=${t('Wat wil je meenemen?')} icon="download" flush>
      <div class="list" style="margin-top:6px">${items.map((c) => html`<${Choice} key=${c.id} item=${c} checked=${chosen.includes(c.id)} onToggle=${() => toggle(c.id)} />`)}</div>
    <//>
    <div class="row wrap">
      <${AsyncBtn} kind="primary" icon="download" busy=${busy} disabled=${!chosen.length} onClick=${doExport}>${t('Exporteer')} ${chosen.length} ${chosen.length === 1 ? 'onderdeel' : 'onderdelen'}<//>
      ${!chosen.length && html`<span class="small faint">${t('Kies minstens één onderdeel.')}</span>`}
    </div>`}
    <${Card} title=${t('Rapport voor de garage')} icon="doc" sub=${t('De laatste scan op één pagina, om te tonen of af te drukken')}>
      <${GarageReportButton} />
    <//>
    <${Disclosure} summary=${html`<span class="small">${t('Wat kan ik met dit bestand?')}</span>`}>
      <p class="small muted" style="margin:0">${t('Geef het aan je garage, of open de tabellen in Excel. Routes kun je openen in kaart-apps. Er staat geen wachtwoord in; wel je chassisnummer als je een scan meeneemt.')}</p>
    <//>
    <${Converter} />
    <${BackupCard} />
  </div>`;
}
