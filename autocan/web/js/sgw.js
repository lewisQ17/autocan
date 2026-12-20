// Security Gateway: what AutoCAN thinks (auto-detect) and what the user says (setting). Used on Verbinden, Instellingen, Functies, Foutcodes (SgwNote is the one explanation).
import { html, useState, useEffect } from './lib.js';
import { useStore } from './store.js';
import { appState, get, put, applyState, toast, errText } from './api.js';
import { Card, Field, Status, ErrorNote, Disclosure } from './ui.js';
import { makeOf, sgwMake } from './format.js';
import { Help } from './help.js';
import { Icon } from './icons.js';
import { useExpert } from './widgets.js';
import { t } from './i18n.js';
import { tx } from './i18n-data.js';

export const SGW_STATE = {
  onbekend: ['off', 'Nog onbekend'],
  waarschijnlijk: ['warn', 'Waarschijnlijk aanwezig'],
  aanwezig: ['warn', 'Aanwezig'],
  // Traffic alone cannot prove there is no gateway, and cannot tell "no gateway" from "bypass cable": stay neutral and hedged.
  waarschijnlijk_afwezig: ['info', 'Waarschijnlijk niet aanwezig (nog niet zeker)'],
  ongefilterd: ['info', 'Poort laat alles door: geen gateway of een bypass-kabel (kies zelf bij Instellingen)'],
  // Only what the user states themselves:
  afwezig: ['ok', 'Niet aanwezig'],
  omzeild: ['info', 'Bypass-kabel aangesloten'],
};
const SGW_SUB = () => t('Beveiligde poort tussen OBD-poort en modules, bij sommige merken');
export const SGW_OPTIONS = tx([
  { value: 'auto', label: 'Automatisch (AutoCAN zoekt het uit)' },
  { value: 'aanwezig', label: 'Aanwezig (blokkeert acties op de OBD-poort)' },
  { value: 'afwezig', label: 'Niet aanwezig' },
  { value: 'bypass', label: 'Bypass-kabel aangesloten' },
], ['value']);

/** Fetches /api/sgw; re-fetches whenever the backend's State.sgw changes. */
export function useSgw() {
  const stateKey = useStore(appState, (s) => JSON.stringify(s && s.sgw));
  const [st, setSt] = useState({ data: null, error: null });
  const load = async () => {
    try { setSt({ data: await get('/api/sgw'), error: null }); }
    catch (e) { setSt((x) => ({ ...x, error: e })); }
  };
  useEffect(() => { load(); }, [stateKey]);
  return [st, load];
}

/** true: a make with a documented gateway; false: another known make (the gateway is not talked about); null: make not known yet. */
function useGatewayMake() {
  return useStore(appState, (s) => { const m = makeOf(s && s.vehicle); return m ? sgwMake(m) : null; });
}

export function SgwLine({ data }) {
  const gw = useGatewayMake();
  const detected = (data && data.detected && data.detected.state) || 'onbekend';
  const chosen = data && data.setting && data.setting !== 'auto';
  // A choice made by the user wins and is shown as theirs; otherwise show the (hedged) detection.
  const st = chosen ? (data.effective || detected) : detected;
  if (gw === false && !chosen && (st === 'onbekend' || st === 'afwezig')) return null;     // another make: no gateway is documented, nothing to say
  const [lvl, txt] = SGW_STATE[st] || ['off', st];
  return html`<${Status} level=${lvl} icon="shield">${t('Security Gateway: {status}{gekozen}', { status: t(here(txt)), gekozen: chosen ? ` ${t('(zo ingesteld)')}` : '' })}<//>`;
}

/** On Instellingen itself "kies zelf bij Instellingen" points at the page you are on: say "hieronder" instead. */
const onSettings = () => { try { return /^#settings(\?|$)/.test(location.hash); } catch { return false; } };
function here(text, where = 'hieronder') {
  if (typeof text !== 'string' || !onSettings()) return text;
  return text.replace(/\(kies zelf bij Instellingen\)/g, `(kies het ${where} zelf)`)
    .replace(/leg het zelf vast bij Instellingen\b/g, `kies het ${where} zelf`).replace(/ bij Instellingen\b/g, ` ${where}`);
}

/**
 * THE Security Gateway explanation. Every screen that mentions the gateway uses this instead of writing its own sentence
 * (the Woordenlijst term "sgw" is the long version).
 *  variant "kort":     one sentence + "wat betekent dit?" (help=false leaves the link out, for use inside a dialog)
 *  variant "volledig": the full paragraph plus the detected state (Foutcodes: "Waarom ziet de garage meer dan ik?")
 * Renders nothing for a make without a documented gateway.
 */
export function SgwNote({ variant = 'kort', data = null, help = true }) {
  const gw = useGatewayMake();
  const make = useStore(appState, (s) => makeOf(s && s.vehicle));
  if (gw === false) return null;
  if (variant === 'volledig') {
    return html`<div class="col" style="gap:8px"><p style="margin:0">${gw === true ? t("Veel auto's van {make} vanaf ongeveer modeljaar 2018 hebben een beveiligde poort (Security Gateway) tussen de OBD-poort en de computers. Lezen kan meestal, maar foutcodes wissen of iets instellen niet zonder aanmelding bij de fabrikant. Een garagetoestel meldt zich aan met een abonnement. AutoCAN omzeilt dat niet.", { make }) : t("Bij sommige merken, vooral uit de FCA-groep, hebben auto's vanaf ongeveer modeljaar 2018 een beveiligde poort (Security Gateway) tussen de OBD-poort en de computers. Lezen kan meestal, maar foutcodes wissen of iets instellen niet zonder aanmelding bij de fabrikant. Een garagetoestel meldt zich aan met een abonnement. AutoCAN omzeilt dat niet.")} ${help && html`<${Help} term="sgw" />`}</p>
      ${data && html`<${SgwLine} data=${data} />`}</div>`;
  }
  return html`<span class="small muted">${t('Een beveiligde poort (Security Gateway) kan dit blokkeren.')} ${help && html`<${Help} term="sgw" />`}</span>`;
}

export function SgwCard() {
  const [{ data, error }, reload] = useSgw();
  const [saving, setSaving] = useState(false);
  const setting = (data && data.setting) || 'auto';
  const save = async (value) => {
    setSaving(true);
    try {
      const next = await put('/api/settings', { sgw: value });
      const cur = appState.get();
      if (cur) applyState({ ...cur, settings: next || { ...cur.settings, sgw: value } });
      toast('ok', t('Opgeslagen.'));
      await reload();
    } catch (e) { toast('error', errText(e)); } finally { setSaving(false); }
  };
  const evidence = (data && data.detected && data.detected.evidence) || [];
  const effects = (data && data.effects) || [];
  const gw = useGatewayMake();
  const make = useStore(appState, (s) => makeOf(s && s.vehicle));
  const expert = useExpert();
  const chosen = setting !== 'auto';
  const choose = html`<${Field} label=${t('Instelling')} help=${t('Op automatisch stuurt de detectie alleen leesverzoeken. Weet je het zeker, kies het dan hier zelf.')}>
        <select class="inp" value=${setting} disabled=${saving || !data} onChange=${(e) => save(e.currentTarget.value)} aria-label=${t('Security Gateway')}>
          ${SGW_OPTIONS.map((o) => html`<option value=${o.value}>${o.label}</option>`)}
        </select><//>`;
  // A make without a documented Security Gateway: one quiet line, no card. Expert still gets the card to set it by hand.
  if (gw === false && !chosen && !expert) {
    return html`<p class="sgw-quiet small muted"><${Icon} name="shield" size=${15} /><span>${t('Security Gateway: niet van toepassing, voor {make} is er geen bekend.', { make })}</span></p>`;
  }
  if (gw === false && !chosen) {
    return html`<${Card} title=${t('Security Gateway')} icon="shield" sub=${SGW_SUB()}>
      <div class="col" style="gap:12px">
        <${Status} level="off" icon="shield">${t('Niet van toepassing: voor {make} is geen Security Gateway bekend', { make })}<//>
        <p class="small muted" style="margin:0">${t('AutoCAN houdt hier geen rekening mee en waarschuwt er niet voor. Weet je zeker dat jouw auto er toch een heeft, dan kun je dat zelf vastleggen.')}</p>
        <${Disclosure} summary=${html`<span class="small">${t('Toch zelf kiezen')}</span>`}>${choose}<//>
      </div>
    <//>`;
  }
  return html`<${Card} title=${t('Security Gateway')} icon="shield" sub=${SGW_SUB()}>
    <div class="col" style="gap:12px">
      ${error && !data ? html`<${ErrorNote} title=${t('Status onbekend')} error=${error} onRetry=${reload} />` : html`<${SgwLine} data=${data} />`}
      ${choose}
      ${evidence.length > 0 && html`<div><div class="sec-h" style="margin:0 0 4px">${t('Waarop dit gebaseerd is')}</div>
        <ul class="small muted" style="margin:0;padding-left:18px">${evidence.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul></div>`}
      ${effects.length > 0 && html`<div><div class="sec-h" style="margin:0 0 4px">${t('Wat dit nu betekent')}</div>
        <ul class="small muted" style="margin:0;padding-left:18px">${effects.map((x, i) => html`<li key=${i}>${here(x, 'hierboven')}</li>`)}</ul></div>`}
    </div>
  <//>`;
}
