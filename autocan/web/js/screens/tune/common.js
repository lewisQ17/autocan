// Tunen: shared data, selection and small components for the five tabs. The backend decides what is allowed (policy, limits, guard);
// this screen only shows it, and never offers an action the backend would refuse for a forbidden table.
import { html, useEffect } from '../../lib.js';
import { createStore, useStore, loadPref, savePref } from '../../store.js';
import { get, post, put, api, UI_HEADER, ApiError, errText, toast } from '../../api.js';
import { Note, Field, Btn } from '../../ui.js';
import { saveBlob } from '../../widgets.js';
import { dateTime } from '../../format.js';
import { shortId, ZIP_NAME, SEVERITY_LVL, severityText } from './pure.js';
import { t, tc } from '../../i18n.js';

export const NOT_TESTED = 'AutoCAN Tunen is nog niet op een echte auto getest.';
export const LEGAL = [
  'Meer vermogen of koppel kan je verzekering raken: meld een aanpassing aan je verzekeraar.',
  'Sleutelen aan uitlaat- of emissiesystemen is verboden. AutoCAN weigert die tabellen, ook als je ze zelf zou willen aanpassen.',
  'Een aangepaste auto kan bij de keuring afgekeurd worden. Dat blijft jouw verantwoordelijkheid.',
];

// ---------------------------------------------------------------- API (one place, so the paths stay in step with docs/V4.md)
const q = (o) => Object.entries(o).filter(([, v]) => v != null && v !== '').map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&');
export const T = {
  status: () => get('/api/tune/status'),
  ident: () => post('/api/tune/ident', {}, { timeout: 30000 }),
  families: () => get('/api/tune/families'),
  images: () => get('/api/tune/images'),
  // attachIdent: tie the image to the identified computer (so it can become stock and be checked/flashed). Only the human UI may.
  importImage: (file, label, attachIdent) => { const f = new FormData(); f.append('file', file); if (label) f.append('label', label); if (attachIdent) f.append('attach_ident', 'true'); return api('/api/tune/images', { method: 'POST', form: f, timeout: 120000 }); },
  // opts.attachIdent: use the identified computer; opts.ecu: {family, serial, hardware?, software?} typed by the human (offline path).
  markStock: (id, opts = {}) => post(`/api/tune/images/${id}/stock`, { confirm: true, ...(opts.attachIdent ? { attach_ident: true } : {}), ...(opts.ecu ? { ecu: opts.ecu } : {}) }),
  dismissJournal: () => post('/api/tune/flash/dismiss', {}),
  deleteImage: (id) => api(`/api/tune/images/${id}`, { method: 'DELETE' }),
  defs: () => get('/api/tune/defs'),
  importDef: (file) => { const f = new FormData(); f.append('file', file); return api('/api/tune/defs', { method: 'POST', form: f, timeout: 60000 }); },
  tables: (image, def) => get(`/api/tune/tables?${q({ image, def })}`),
  table: (image, def, name) => get(`/api/tune/table?${q({ image, def, name })}`),
  check: (image, def, edits, profile) => post('/api/tune/check', { image, def, edits, ...(profile ? { profile } : {}) }),
  // link: {session, proposal} so the werkboek gets an "applied" step (v4.1); only this human page may apply.
  apply: (image, def, edits, profile, link) => post('/api/tune/apply', { image, def, edits, ...(profile ? { profile } : {}), ...(link && link.session ? { session: link.session } : {}), ...(link && link.proposal ? { proposal: link.proposal } : {}) }, { timeout: 60000 }),
  diff: (a, b, def) => get(`/api/tune/diff?${q({ a, b, def })}`),
  propose: (profile, image, def) => post('/api/tune/propose', { profile, image, def }, { timeout: 60000 }),
  setLimits: (drivetrain_limit_nm) => put('/api/tune/limits', { drivetrain_limit_nm, confirm: true }),
  logs: () => get('/api/tune/logs'),
  logStart: (name, hz) => post('/api/tune/logs/start', { name, hz }),
  logStop: () => post('/api/tune/logs/stop', {}),
  health: (id, baseline) => get(`/api/tune/logs/${id}/health${baseline ? `?baseline=${encodeURIComponent(baseline)}` : ''}`, { timeout: 30000 }),
  preflight: (body) => post('/api/tune/flash/preflight', body, { timeout: 20000 }),
  flashStart: (body) => post('/api/tune/flash/start', body, { timeout: 30000 }),
  flashStatus: () => get('/api/tune/flash/status'),
  flashAbort: () => post('/api/tune/flash/abort', {}),
  // v4.1 AI-lus: logger setup, live view, import, query, werkboek, proposals of an outside agent (docs/V4.md "v4.1 AI-lus")
  logConfig: () => get('/api/tune/logs/config'),
  setLogConfig: (body) => post('/api/tune/logs/config', body),
  logLive: (since, max = 300, wait = 0) => get(`/api/tune/logs/live?${q({ since, max, wait })}`, { timeout: 15000 }),
  logNow: () => get('/api/tune/logs/now'),
  logImportFile: (file, opts = {}) => {
    const f = new FormData(); f.append('file', file);
    if (opts.name) f.append('name', opts.name);
    if (opts.mapping) f.append('mapping', JSON.stringify(opts.mapping));
    if (opts.time_column) f.append('time_column', opts.time_column);
    if (opts.session) f.append('session', opts.session);
    if (opts.hz) f.append('hz', String(opts.hz));
    if (opts.units && Object.keys(opts.units).length) f.append('units', JSON.stringify(opts.units));
    if (opts.replace) f.append('replace', opts.replace);
    return api('/api/tune/logs/import', { method: 'POST', form: f, timeout: 120000 });
  },
  logQuery: (id, o = {}) => get(`/api/tune/logs/${encodeURIComponent(id)}/query?${q(o)}`, { timeout: 30000 }),
  logCompare: (a, b) => get(`/api/tune/logs/compare?${q({ a, b })}`, { timeout: 30000 }),
  logNote: (id, t, text) => post(`/api/tune/logs/${encodeURIComponent(id)}/notes`, { t, text }),
  proposals: () => get('/api/tune/proposals'),
  sessions: () => get('/api/tune/sessions'),
  sessionCreate: (goal, title) => post('/api/tune/sessions', { goal, ...(title ? { title } : {}) }),
  session: (id) => get(`/api/tune/sessions/${encodeURIComponent(id)}`),
  sessionStep: (id, body) => post(`/api/tune/sessions/${encodeURIComponent(id)}/steps`, body),
  // v4.2 "AI vraagt, jij keurt goed": requests of an outside agent; only this page approves or rejects them (docs/V4.md "v4.2")
  requests: () => get('/api/tune/requests'),
  requestApprove: (id, body = {}) => post(`/api/tune/requests/${encodeURIComponent(id)}/approve`, { ...body, confirm: true }, { timeout: 60000 }),
  requestReject: (id, reason) => post(`/api/tune/requests/${encodeURIComponent(id)}/reject`, reason ? { reason } : {}),
};

/** A flash request the person chose to handle in Schrijven: the checklist there is prefilled with its image and definition. */
export const pendingFlash = createStore(null, 'tunePendingFlash');

/** The werkboek as markdown text (not JSON, so not through api()). */
export async function sessionMarkdown(id) {
  const res = await fetch(`/api/tune/sessions/${encodeURIComponent(id)}/markdown`, { cache: 'no-store', headers: { [UI_HEADER]: uiToken() } });
  if (!res.ok) throw new ApiError(t('Het werkboek ophalen lukte niet (fout {status}).', { status: res.status }), 'internal', res.status);
  return res.text();
}
export const list = (r, key = 'items') => (r && Array.isArray(r[key]) ? r[key] : Array.isArray(r) ? r : []);

function uiToken() {
  try { return document.querySelector('meta[name="autocan-ui-token"]')?.content || '1'; } catch { return '1'; }
}
/** Download the export zip (image + manifest) of an edited image. Human only: the backend refuses everything but this page. */
export async function exportImage(img, defId) {
  const res = await fetch(`/api/tune/export/${encodeURIComponent(img.id)}${defId ? `?def=${encodeURIComponent(defId)}` : ''}`, { cache: 'no-store', headers: { [UI_HEADER]: uiToken() } });
  if (!res.ok) {
    let msg = t('Exporteren lukte niet (fout {status}).', { status: res.status });
    try { const j = JSON.parse(await res.text()); if (typeof j.error === 'string' && j.error.length < 300) msg = j.error; } catch { /* generic text */ }
    throw new ApiError(msg, 'internal', res.status);
  }
  const named = /filename="?([^";]+)"?/.exec(res.headers.get('Content-Disposition') || '');
  saveBlob(await res.blob(), named ? named[1] : ZIP_NAME(img.id, img.label));
}

// ---------------------------------------------------------------- base data (status, images, definitions) shared by the tabs
export const tuneBase = createStore({ loaded: false, loading: false, error: null, status: null, images: [], defs: [] }, 'tune');
let inflight = null;
export function refreshTune() {
  if (inflight) return inflight;
  tuneBase.set((b) => ({ ...b, loading: true }));
  inflight = (async () => {
    try {
      const [status, images, defs] = await Promise.all([T.status(), T.images(), T.defs()]);
      tuneBase.set({ loaded: true, loading: false, error: null, status: status || {}, images: list(images), defs: list(defs) });
    } catch (e) {
      tuneBase.set((b) => ({ ...b, loaded: true, loading: false, error: e }));
    } finally { inflight = null; }
  })();
  return inflight;
}
export function useTuneBase() {
  const b = useStore(tuneBase);
  useEffect(() => { refreshTune(); }, []);
  return b;
}

// What is selected: one image and one definition for all tabs. Stored per browser; an id that no longer exists falls back to a default.
export const tuneSel = createStore(loadPref('tuneSel', { image: null, def: null }), 'tuneSel');
export function setSel(patch) {
  tuneSel.set((s) => { const n = { ...s, ...patch }; savePref('tuneSel', n); return n; });
}
const newest = (items) => items.slice().sort((a, b) => (b.created || 0) - (a.created || 0))[0] || null;
/** The selection resolved against the lists: {image, def, imageObj, defObj, stock}. */
export function resolveSel(base, sel) {
  const images = base.images || [], defs = base.defs || [];
  const stock = images.find((i) => i.stock) || null;
  const imageObj = images.find((i) => i.id === sel.image) || stock || newest(images);
  const defObj = defs.find((d) => d.id === sel.def) || defs[0] || null;
  return { image: imageObj ? imageObj.id : null, def: defObj ? defObj.id : null, imageObj, defObj, stock };
}
/** The profile that bounds manual edits (the backend's T3 deltas are per profile; "standaard" allows no change). Per browser. */
export function useProfile(base) {
  const sel = useStore(tuneSel);
  const profiles = ((base && base.status && base.status.profiles) || []).map((p) => p.id);
  if (sel.profile && profiles.includes(sel.profile)) return sel.profile;
  const cur = base && base.status && base.status.limits && base.status.limits.profile;
  return cur && profiles.includes(cur) ? cur : 'standaard';
}

/** Which ECU an image belongs to: the identified computer when there is one. */
export const identOf = (base) => (base && base.status && base.status.ident) || null;

// The matching definition is chosen by the internal id in the image, once per image; a later choice of your own stays.
const matchedImages = new Set();
export const forgetMatches = () => matchedImages.clear();
async function autoMatch(image) {
  if (matchedImages.has(image)) return;
  matchedImages.add(image);
  try {
    const items = list(await get(`/api/v8/tabletools/match?image=${encodeURIComponent(image)}`));
    const cur = tuneSel.get().def;
    if (items.length && !items.some((m) => m.def === cur)) setSel({ def: items[0].def, auto: items[0].def });
  } catch { matchedImages.delete(image); }
}

export function useSel() {
  const base = useTuneBase();
  const sel = useStore(tuneSel);
  const out = { base, ...resolveSel(base, sel) };
  useEffect(() => { if (out.image && base.defs.length) autoMatch(out.image); }, [out.image, base.defs.length > 0]);
  return out;
}

// ---------------------------------------------------------------- components
export const imageLabel = (i) => `${i.label || tc('ecu', 'Beeld')}${i.stock ? ' (stock)' : ''} · ${shortId(i.id)}`;

/** The two pickers at the top of Kaarten, Profielen and Schrijven. */
export function SourcePicker({ sel, withDef = true, label = tc('ecu', 'Beeld') }) {
  const { base, image, def } = sel;
  if (!base.loaded) return null;
  if (!base.images.length) return null;
  return html`<div class="tn-pick">
    <${Field} label=${label} cls="grow">
      <select class="inp" value=${image || ''} onChange=${(e) => setSel({ image: e.currentTarget.value })} aria-label=${t('Beeld kiezen')}>
        ${base.images.map((i) => html`<option key=${i.id} value=${i.id}>${imageLabel(i)}</option>`)}
      </select>
    <//>
    ${withDef && html`<${Field} label=${t('Kaartdefinitie')} cls="grow" help=${!base.defs.length ? t('Nog geen definitie geladen.') : def && tuneSel.get().auto === def ? t('Gekozen op het kenmerk in dit bestand.') : undefined}>
      <select class="inp" value=${def || ''} onChange=${(e) => setSel({ def: e.currentTarget.value })} aria-label=${t('Kaartdefinitie kiezen')} disabled=${!base.defs.length}>
        ${base.defs.map((d) => html`<option key=${d.id} value=${d.id}>${d.name} (${String(d.fmt || '').toUpperCase()})</option>`)}
        ${!base.defs.length && html`<option value="">${t('Geen definitie')}</option>`}
      </select>
    <//>`}
  </div>`;
}

/** Limit issues: blocking first. Plain words, with the rule id only for Expert. */
export function IssueList({ issues, expert }) {
  if (!issues || !issues.length) return null;
  const sorted = [...issues].sort((a, b) => (a.severity === b.severity ? 0 : a.severity === 'blok' ? -1 : 1));
  return html`<div class="stack" style="gap:8px" role="list" aria-label=${t('Controle van de grenzen')}>
    ${sorted.map((is, i) => html`<div role="listitem" key=${i}><${Note} level=${SEVERITY_LVL[is.severity] || 'warn'} title=${`${severityText(is.severity)}: ${is.table}`}>
      ${is.message}${expert && is.rule ? html` <span class="faint small mono">(${is.rule})</span>` : ''}
    <//></div>`)}
  </div>`;
}

export function LoadError({ error, onRetry }) {
  if (!error) return null;
  return html`<${Note} level="crit" title=${t('Dat lukte niet')}>${errText(error)}${onRetry && html`<div style="margin-top:8px"><${Btn} sm icon="refresh" onClick=${onRetry}>${t('Opnieuw proberen')}<//></div>`}<//>`;
}

/** "Hoe lang geleden" for a unix time, in plain Dutch. */
export const when = (t) => (t ? dateTime(t) : '—');

export { toast, errText };
