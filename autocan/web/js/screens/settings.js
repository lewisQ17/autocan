// Instellingen (tab "Instellingen" of route settings; the tab "Agents" is agents.js). The Logboek sits folded at the bottom: no tabs inside tabs.
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, logLines, refreshLog, get, put, post, applyState, appState as stateStore, toast, errText, applyTheme } from '../api.js';
import { Card, Btn, AsyncBtn, Seg, Note, Field, Toggle, useConfirm, Empty, ErrorNote, Disclosure } from '../ui.js';
import { clock, num } from '../format.js';
import { SgwCard } from '../sgw.js';
import { useExpert } from '../widgets.js';
import { INTERVALS, intervalLabel, NAMES } from '../names.js';
import { TextSizeField } from './v9/health-text.js';
import { t, switchLang, langInfo, LANGS, LANG_LABEL } from '../i18n.js';
import { useLang } from '../i18n-hook.js';
import { car3dPref, setCar3d, useGl } from '../carauto.js';
import { ConnectAtStart, LogTools, OutsideHint, PluginsCard, Receivers, UpdateCheck } from './v9/program.js';

/** "Auto in 3D": the car on Thuis and in the Cockpit as a 3D model. A per-browser preference (not a server setting), so it is saved in this browser only. */
/** What to know about the chosen language: who translated it and how much is still missing. */
function langHelp(l) {
  const { machine, coverage } = langInfo(l);
  return [t('Geldt alleen in deze browser.'), machine ? t('Deze taal is automatisch vertaald: er kunnen fouten in staan.') : '',
    coverage != null && coverage < 100 ? t('{n}% is vertaald, de rest staat in het Engels.', { n: coverage }) : ''].filter(Boolean).join(' ');
}

function Car3dToggle() {
  const on = useStore(car3dPref);
  const gl = useGl() !== false;       // not known yet counts as "yes" for a moment
  return html`<div style="margin-top:12px"><${Toggle} checked=${on && gl} disabled=${!gl} onChange=${setCar3d} title=${t('Auto in 3D')}
    sub=${gl ? t('Toont je auto als 3D-model op Thuis en in de Cockpit. Dit gebruikt meer batterij op een laptop.') : t('Deze browser kan geen 3D tekenen, dus je ziet de platte tekening.')} /></div>`;
}

function SettingsForm() {
  const expert = useExpert();
  const lang = useLang();
  const s = useStore(appState);
  const st = s && s.settings;
  const [busy, setBusy] = useState(null);
  const [ask, dlg] = useConfirm();
  if (!st) return html`<${Card}><${Empty} icon="settings" title=${t('Instellingen laden…')}>${t('Wacht op de AutoCAN-server.')}<//><//>`;
  const save = async (patch, msg = t('Opgeslagen.')) => {
    setBusy(Object.keys(patch)[0]);
    try {
      const next = await put('/api/settings', patch);
      const cur = stateStore.get();
      if (cur) applyState({ ...cur, settings: next || { ...cur.settings, ...patch } });
      if ('theme' in patch) applyTheme(patch.theme);
      toast('ok', msg);
    } catch (e) {
      toast('error', errText(e));
    } finally { setBusy(null); }
  };
  const toggleSend = async (on) => {
    if (on) {
      const ok = await ask({ title: t('CAN-berichten zenden toestaan?'), danger: true, confirmText: t('Ja, toestaan'), body: html`
        <ul><li>${t('Zelf gezonden berichten kunnen echte functies aansturen: verlichting, sloten, ruitenwissers, dashboard.')}</li>
        <li>${t('Een verkeerd bericht kan andere modules storen of foutcodes veroorzaken.')}</li>
        <li><b>${t('Nooit tijdens het rijden.')}</b></li></ul><p class="small">${t('Je kunt dit altijd weer uitzetten.')}</p>` });
      if (!ok) return;
    }
    save({ allow_send: on }, on ? t('Zenden toegestaan.') : t('Zenden uitgeschakeld.'));
  };
  const toggleWrite = async (on) => {
    if (on) {
      const ok = await ask({ title: `${NAMES.schrijven}?`, danger: true, confirmText: t('Ja, toestaan'), body: html`
        <ul><li>${t('Wijzigen in de auto (UDS-schrijfdiensten 2E, 31, 14, 27, 11, 28, 85, 3D, 34–37) kunnen instellingen in een module wijzigen, de module herstarten of in programmeermodus zetten.')}</li>
        <li>${t('Een fout commando kan een module')} <b>${t('onbruikbaar')}</b> ${t('maken. Dat herstellen kost vaak een garagebezoek.')}</li>
        <li>${t('Alleen met de motor uit, de auto stil en liefst een acculader aangesloten.')}</li></ul>
        <p class="small">${t('Foutcodes wissen via het tabblad Foutcodes werkt ook zonder deze instelling.')}</p>` });
      if (!ok) return;
    }
    save({ allow_write: on }, on ? t('Wijzigen in de auto toegestaan.') : t('Wijzigen in de auto uitgezet.'));
  };
  return html`<div class="stack p-form">
    <${Card} title=${t('Verbinding en waarden')} icon="plug">
      <${Toggle} checked=${st.auto_reconnect} disabled=${busy === 'auto_reconnect'} onChange=${(v) => save({ auto_reconnect: v })}
        title=${t('Automatisch opnieuw verbinden')} sub=${t('Als de kabel of Bluetooth even wegvalt, probeert AutoCAN zelf opnieuw.')} />
      <${ConnectAtStart} />
      <div class="form-grid" style="margin-top:8px">
        <${Field} label=${expert ? t('Standaard verversing') : t('Hoe vaak waarden verversen')} help=${t('Vaker = vloeiender, maar trage adapters halen dat niet.')}>
          <select class="inp" value=${String(st.live_interval_ms)} onChange=${(e) => save({ live_interval_ms: Number(e.currentTarget.value) })}>
            ${INTERVALS.map((ms) => html`<option value=${ms}>${intervalLabel(ms, expert)}</option>`)}</select><//>
        ${expert && html`<${Field} label=${t('Standaard CAN-bitrate')} help=${t('Voor GVRET- en python-can-adapters. De OBD-poort is meestal 500 kbit/s.')}>
          <select class="inp" value=${String(st.default_bus_bitrate)} onChange=${(e) => save({ default_bus_bitrate: Number(e.currentTarget.value) })}>
            ${[125000, 250000, 500000, 1000000].map((b) => html`<option value=${b}>${num(b / 1000)} kbit/s</option>`)}</select><//>`}
      </div>
    <//>
    <${Card} title=${t('Weergave')} icon="gauge">
      <div class="col" style="gap:6px;margin:0 0 12px">
        <span class="small muted">${t('Eenvoudig of Expert kies je met de schakelaar bovenaan (op je telefoon: Meer')}). ${expert ? t('Expert toont ook CAN, UDS, modules en ruwe waarden.') : t('Eenvoudig toont alleen wat je als bestuurder nodig hebt. Expert toont ook de technische kant.')}</span>
      </div>
      <div class="form-grid">
        <${Field} label=${t('Thema')}><select class="inp" value=${st.theme} onChange=${(e) => save({ theme: e.currentTarget.value })}>
          <option value="auto">${t('Volgens systeem')}</option><option value="dark">${t('Donker')}</option><option value="light">${t('Licht')}</option></select><//>
        <${TextSizeField} />
        <${Field} label=${t('Taal')} help=${langHelp(lang)}><select class="inp" value=${lang} onChange=${(e) => switchLang(e.currentTarget.value)}>
          ${LANGS.map((l) => html`<option value=${l}>${LANG_LABEL[l]}${langInfo(l).machine ? ` (${t('automatisch vertaald')})` : ''}</option>`)}</select><//>
      </div>
      <${Car3dToggle} />
    <//>
    <${Card} title=${t('Veiligheid')} icon="shield" sub=${t('Standaard leest AutoCAN alleen')}>
      <${Toggle} danger checked=${st.allow_send} disabled=${busy === 'allow_send'} onChange=${toggleSend}
        title=${expert ? t('CAN-berichten zenden') : t('Berichten naar de auto sturen')} sub=${expert ? t('Zelf ruwe berichten op de bus zetten (CAN-monitor › Zenden).') : t('Nodig voor geleerde knoppen. Uit laten als je het niet nodig hebt.')} />
      <${Toggle} danger checked=${st.allow_write} disabled=${busy === 'allow_write'} onChange=${toggleWrite}
        title=${NAMES.schrijven} sub=${expert ? t('Schrijfdiensten (UDS): instellingen in modules wijzigen, resetten, coderen.') : t('Nodig om functies aan te zetten. Zet het daarna weer uit.')} />
      ${(st.allow_send || st.allow_write) && html`<div style="margin-top:8px"><${Note} level="warn" title=${t('Let op: schrijven staat aan')}>${t('Zet dit weer uit als je klaar bent. AutoCAN zet het zelf ook uit zodra je de verbinding verbreekt of het programma herstart.')}<//></div>`}
    <//>
    <${SgwCard} />
    <${Card} title=${t('Onderweg')} icon="route">
      <${Toggle} checked=${!!st.auto_trip} disabled=${busy === 'auto_trip'} onChange=${(v) => save({ auto_trip: v })}
        title=${t('Ritten automatisch bijhouden')} sub=${t('Een rit start zodra de auto rijdt en stopt 2 minuten nadat de motor uit is. Je vindt ze bij Rijden › Ritten. Zonder dit start een rit alleen met Start rit (Rijden › Cockpit).')} />
    <//>
    <${IntegrationsCard} />
    ${expert && html`<${PluginsCard} />`}
    <${LanCard} s=${s} />
    <${Card} title=${t('Logboek')} icon="doc" sub=${t('Wat AutoCAN doet: verbinden, scans, fouten. Handig als iets niet lukt.')}>
      <${LogTools} />
      <${Disclosure} summary=${html`<span class="small">${t('Toon het logboek')}</span>`}><${LogView} /><//>
    <//>
    <${Card} title=${t('Over AutoCAN')} icon="info" sub=${t('Versie {v}', { v: s.version || 'onbekend' })}>
      <${UpdateCheck} />
      <${Disclosure} summary=${html`<span class="small">${t('Over AutoCAN en bronnen')}</span>`}><${AttributionCard} /><//>
    <//>
    ${expert && html`<p class="tiny faint" style="margin:0 2px">${t('Instellingen worden bewaard in ~/.autocan/settings.json.')}</p>`}
    ${dlg}
  </div>`;
}

// GET/PUT /api/integrations: MQTT with Home Assistant discovery, HTTP push, InfluxDB line. Everything stays off until the owner sets it up.
// Shape = extras/integrations.py: {config:{mqtt:{host,port,base_topic,ha_discovery,username,has_password,...},http:{url,has_token,...},influx:{url,version,org,bucket,db,has_token,...}}, state:{<naam>:{state,last_error_nl,sent}}}.
const INT_STATE = () => ({ uit: t('Staat uit'), verbinden: t('Verbinden…'), verbonden: t('Verbonden'), ok: t('Werkt'), fout: t('Fout'), wachten: t('Wacht op een nieuwe poging') });
function IntegrationsCard() {
  const expert = useExpert();
  const [cfg, setCfg] = useState(null);
  const [state, setState] = useState({});
  const [secret, setSecret] = useState({});       // typed passwords/tokens: never read back from the server, only sent when typed
  const [err, setErr] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [testing, setTesting] = useState(null);
  const load = async () => {
    setErr(null);
    try {
      const r = await get('/api/integrations');
      setCfg((r && r.config) || null);
      setState((r && r.state) || {});
      setSecret({});
      setDirty(false);
    } catch (e) { if (e.status !== 404) setErr(e); }
  };
  useEffect(() => { load(); }, []);
  if (err) return html`<${Card} title=${t('Koppelingen')} icon="send"><${ErrorNote} error=${err} onRetry=${load} /><//>`;
  if (!cfg) return null;
  const set = (sec, k, v) => { setCfg({ ...cfg, [sec]: { ...cfg[sec], [k]: v } }); setDirty(true); };
  const typed = (sec, v) => { setSecret({ ...secret, [sec]: v }); setDirty(true); };
  const body = () => {
    const { mqtt, http, influx } = cfg;
    const out = {
      mqtt: { enabled: !!mqtt.enabled, host: mqtt.host || '', port: Number(mqtt.port) || 1883, base_topic: mqtt.base_topic || 'autocan', ha_discovery: !!mqtt.ha_discovery, listen: !!mqtt.listen, tls: !!mqtt.tls, username: mqtt.username || null },
      http: { enabled: !!http.enabled, url: http.url || '' },
      influx: { enabled: !!influx.enabled, url: influx.url || '', version: Number(influx.version) === 1 ? 1 : 2, org: influx.org || '', bucket: influx.bucket || '', db: influx.db || '', measurement: influx.measurement || 'autocan' },
    };
    if (secret.mqtt) out.mqtt.password = secret.mqtt;
    if (secret.http) out.http.token = secret.http;
    if (secret.influx) out.influx.token = secret.influx;
    return out;
  };
  const save = async () => {
    try { const r = await put('/api/integrations', body()); setDirty(false); toast('ok', t('Koppelingen opgeslagen.')); if (r && r.config) { setCfg(r.config); setState(r.state || {}); setSecret({}); } else await load(); }
    catch (e) { toast('error', errText(e)); }
  };
  const test = async (target) => {
    setTesting(target);
    try {
      const r = await post('/api/integrations/test', { target });
      toast(r && r.ok ? 'ok' : 'warn', (r && r.message_nl) || (r && r.ok ? t('Gelukt.') : t('Het testbericht kwam niet aan.')));
    } catch (e) { toast('error', errText(e)); } finally { setTesting(null); }
  };
  const status = (name) => {
    const st = state[name];
    if (!st || st.state === 'uit') return null;
    return html`<p class="small muted" style="margin:0 0 8px">${INT_STATE()[st.state] || st.state}${st.sent ? t(' · {sent} verstuurd', { sent: st.sent }) : ''}${st.last_error_nl ? html` · <span class="c-warn">${st.last_error_nl}</span>` : ''}</p>`;
  };
  const secretHint = (has) => (has ? t('Er is al een wachtwoord/token bewaard. Laat leeg om het te houden.') : t('Alleen invullen als jouw server dat vraagt.'));
  const m = cfg.mqtt || {}, h = cfg.http || {}, inf = cfg.influx || {};
  return html`<${Card} title=${t('Koppelingen')} icon="send" sub=${t('Stuur je gegevens door naar je eigen systemen')}>
    <div class="col" style="gap:4px">
      <${Toggle} checked=${!!m.enabled} onChange=${(v) => set('mqtt', 'enabled', v)} title=${t('Thuisautomatisering (MQTT)')} sub=${t('Bijvoorbeeld Home Assistant: de auto verschijnt daar vanzelf.')} />
      ${m.enabled && html`<div class="form-grid" style="margin-bottom:8px">
        <${Field} label=${t('Adres van de server')}><input class="inp mono" value=${m.host || ''} placeholder="192.168.1.50" spellcheck="false" onInput=${(e) => set('mqtt', 'host', e.currentTarget.value)} /><//>
        <${Field} label=${t('Poort')}><input class="inp mono" inputmode="numeric" value=${m.port ?? 1883} onInput=${(e) => set('mqtt', 'port', e.currentTarget.value)} /><//>
        <${Field} label=${t('Gebruikersnaam')}><input class="inp" value=${m.username || ''} autocomplete="off" onInput=${(e) => set('mqtt', 'username', e.currentTarget.value)} /><//>
        <${Field} label=${t('Wachtwoord')} help=${secretHint(m.has_password)}><input class="inp" type="password" value=${secret.mqtt || ''} autocomplete="new-password" onInput=${(e) => typed('mqtt', e.currentTarget.value)} /><//>
        ${expert && html`<${Field} label=${t('Onderwerp (topic)')}><input class="inp mono" value=${m.base_topic || ''} placeholder="autocan" spellcheck="false" onInput=${(e) => set('mqtt', 'base_topic', e.currentTarget.value)} /><//>`}
        <div class="span2"><${Toggle} checked=${!!m.ha_discovery} onChange=${(v) => set('mqtt', 'ha_discovery', v)} title=${t('Automatisch in Home Assistant zetten')} /></div>
        <div class="span2 col" style="gap:4px"><${Toggle} checked=${!!m.listen} onChange=${(v) => set('mqtt', 'listen', v)} title=${t('Signalen van buiten toelaten')} sub=${t('Een bericht van je eigen systeem kan dan een script laten melden, loggen of opnemen. Het kan nooit iets naar de auto sturen.')} />
          ${m.listen && !dirty && html`<${OutsideHint} />`}</div>
        <div class="span2 row"><${AsyncBtn} sm icon="send" busy=${testing === 'mqtt'} disabled=${dirty} onClick=${() => test('mqtt')}>${t('Testbericht sturen')}<//></div>
      </div>`}
      ${status('mqtt')}
      <${Toggle} checked=${!!h.enabled} onChange=${(v) => set('http', 'enabled', v)} title=${t('Doorsturen naar een webadres')} sub=${t('Elke meting wordt als bericht naar jouw adres gestuurd.')} />
      ${h.enabled && html`<div class="form-grid" style="margin-bottom:8px">
        <${Field} label=${t('Webadres')} cls="span2"><input class="inp mono" value=${h.url || ''} placeholder="https://..." spellcheck="false" onInput=${(e) => set('http', 'url', e.currentTarget.value)} /><//>
        <${Field} label=${t('Token')} help=${secretHint(h.has_token)}><input class="inp" type="password" value=${secret.http || ''} autocomplete="new-password" onInput=${(e) => typed('http', e.currentTarget.value)} /><//>
        <div class="row"><${AsyncBtn} sm icon="send" busy=${testing === 'http'} disabled=${dirty} onClick=${() => test('http')}>${t('Testbericht sturen')}<//></div>
      </div>`}
      ${status('http')}
      ${expert && html`<${Toggle} checked=${!!inf.enabled} onChange=${(v) => set('influx', 'enabled', v)} title=${t('InfluxDB')} sub=${t('Metingen als line protocol naar je eigen database.')} />
        ${inf.enabled && html`<div class="form-grid" style="margin-bottom:8px">
          <${Field} label=${t('Adres')} cls="span2"><input class="inp mono" value=${inf.url || ''} placeholder="http://192.168.1.10:8086" spellcheck="false" onInput=${(e) => set('influx', 'url', e.currentTarget.value)} /><//>
          <${Field} label=${t('Versie')}><select class="inp" value=${String(inf.version || 2)} onChange=${(e) => set('influx', 'version', Number(e.currentTarget.value))}><option value="2">2</option><option value="1">1</option></select><//>
          ${Number(inf.version) === 1
            ? html`<${Field} label=${t('Database')}><input class="inp mono" value=${inf.db || ''} spellcheck="false" onInput=${(e) => set('influx', 'db', e.currentTarget.value)} /><//>`
            : html`<${Field} label=${t('Organisatie')}><input class="inp mono" value=${inf.org || ''} spellcheck="false" onInput=${(e) => set('influx', 'org', e.currentTarget.value)} /><//>
                   <${Field} label=${t('Bucket')}><input class="inp mono" value=${inf.bucket || ''} spellcheck="false" onInput=${(e) => set('influx', 'bucket', e.currentTarget.value)} /><//>`}
          <${Field} label=${t('Token')} help=${secretHint(inf.has_token)}><input class="inp" type="password" value=${secret.influx || ''} autocomplete="new-password" onInput=${(e) => typed('influx', e.currentTarget.value)} /><//>
          <div class="row"><${AsyncBtn} sm icon="send" busy=${testing === 'influx'} disabled=${dirty} onClick=${() => test('influx')}>${t('Testbericht sturen')}<//></div>
        </div>`}
        ${status('influx')}`}
      <div class="row" style="margin-top:8px"><${AsyncBtn} sm kind="primary" icon="check" disabled=${!dirty} onClick=${save}>${t('Opslaan')}<//></div>
      <${Receivers} />
    </div>
  <//>`;
}

// "OBDb editors and contributors" -> "de makers en bijdragers van OBDb"; names and copyright lines stay as they are.
const creditNl = (c) => String(c || '').replace(/^(.+?) editors and contributors$/i, 'de makers en bijdragers van $1');

// Bronvermelding voor de open gegevens die AutoCAN meelevert (GET /api/attribution; OBDb is CC-BY-SA-4.0 en eist naamsvermelding en dezelfde licentie).
function AttributionCard() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [full, setFull] = useState(false);
  const load = async (all) => {
    setErr(null);
    try { setData(await get(`/api/attribution${all ? '?full=1' : ''}`, { timeout: 10000 })); } catch (e) { if (e.status !== 404) setErr(e); }
  };
  useEffect(() => { load(false); }, []);
  if (err) return html`<${ErrorNote} error=${err} onRetry=${() => load(full)} />`;
  if (!data) return null;
  const used = data.used_for_this_car || [];
  const repos = data.obdb_repos || [];
  return html`<div class="col" style="gap:10px" id="open-data">
      <div class="sec-h" style="margin:0">${t('Open gegevens en bronvermelding')}</div>
      <p class="small muted" style="margin:0">${data.notice_nl}</p>
      <div class="list">${(data.sources || []).map((src) => html`<div class="li" key=${src.id} style="padding-left:0;padding-right:0;align-items:flex-start">
        <span class="grow col" style="gap:2px"><span class="t"><a href=${src.url} target="_blank" rel="noopener noreferrer">${src.name}</a> · <a href=${src.license_url} target="_blank" rel="noopener noreferrer">${src.license}</a></span>
          <span class="s">${src.what_nl}</span>
          <span class="s">${t('Met dank aan')} ${creditNl(src.credit)}. ${src.changes_nl}</span>
          ${src.share_alike_nl && html`<span class="s">${src.share_alike_nl}</span>`}</span>
      </div>`)}</div>
      ${used.length > 0 && html`<div><div class="sec-h" style="margin:0 0 4px">${t('Gebruikt voor jouw auto')}</div>
        <ul class="small" style="margin:0;padding-left:18px">${used.map((u, i) => html`<li key=${i}>${u.name || u.repo || 'OBDb'}${u.license ? ` · ${u.license}` : ''}${u.url ? html` · <a href=${u.url} target="_blank" rel="noopener noreferrer">${t('bron')}</a>` : ''}${u.file ? html` · <span class="mono">${u.file}</span>` : ''}</li>`)}</ul></div>`}
      <div class="row wrap"><${Btn} sm kind="ghost" icon="list" onClick=${() => { const next = !full; setFull(next); load(next); }}>${full ? t('Verberg alle OBDb-bronnen') : t('Toon alle OBDb-bronnen')}<//></div>
      ${full && repos.length > 0 && html`<div style="max-height:240px;overflow:auto"><ul class="small mono" style="margin:0;padding-left:18px">${repos.slice(0, 700).map((r) => html`<li key=${r.repo}><a href=${r.url} target="_blank" rel="noopener noreferrer">${r.repo}</a></li>`)}</ul></div>`}
    </div>`;
}

// LAN: the server decides (--lan) and exposes State.lan; nothing here opens the network.
function LanCard({ s }) {
  const lan = s.lan || null;
  return html`<${Card} title=${t('Op je telefoon gebruiken')} icon="wifi" sub=${t('AutoCAN bereiken via je eigen wifi')}>
    ${lan && lan.enabled ? html`<div class="col" style="gap:8px">
        <${Note} level="ok" title=${t('Staat aan')}>${t('Open op je telefoon:')} <b class="mono">${lan.url || t('het adres van deze computer')}</b>${lan.code ? html`<br />${t('Koppelcode:')} <b class="mono">${lan.code}</b>` : ''}<//>
        <p class="small muted" style="margin:0">${t('Gebruik dit alleen op een netwerk dat je vertrouwt.')}</p>
      </div>`
      : html`<p class="small muted" style="margin:0">${t('Staat uit: alleen deze computer kan AutoCAN bereiken. Dubbelklik op')} <b>start-telefoon</b> ${t('(in de AutoCAN-map, naast het gewone startbestand) om het op je telefoon te openen; je krijgt dan een koppelcode.')}</p>`}
  <//>`;
}

const LEVELS = () => ({ all: t('Alles'), INFO: t('Info'), WARNING: t('Waarschuwingen'), ERROR: t('Fouten') });
function LogView() {
  const lines = useStore(logLines);
  const [lvl, setLvl] = useState('all');
  const [paused, setPaused] = useState(false);
  const [frozen, setFrozen] = useState(null);
  const box = useRef(null);
  useEffect(() => { refreshLog(); }, []);
  useEffect(() => { if (!paused && box.current) box.current.scrollTop = box.current.scrollHeight; });
  const src = paused && frozen ? frozen : lines;
  const rank = { DEBUG: 0, INFO: 1, WARNING: 2, ERROR: 3, CRITICAL: 4 };
  const shown = lvl === 'all' ? src : src.filter((l) => (rank[l.level] ?? 1) >= rank[lvl]);
  const copy = async () => {
    const text = shown.map((l) => `${clock(l.t)} ${l.level} ${l.msg}`).join('\n');
    try { await navigator.clipboard.writeText(text); toast('ok', t('Logboek gekopieerd.')); }
    catch (e) { console.warn('kopiëren mislukt', e); toast('warn', t('Kopiëren lukte niet in deze browser.')); }
  };
  return html`<div class="stack">
    <div class="row wrap">
      <${Seg} label=${t('Niveau')} value=${lvl} onChange=${setLvl} options=${Object.entries(LEVELS()).map(([value, label]) => ({ value, label }))} />
      <span class="spacer"></span>
      <${Btn} sm icon=${paused ? 'play' : 'pause'} onClick=${() => { setFrozen(paused ? null : lines); setPaused(!paused); }}>${paused ? t('Verder') : t('Pauze')}<//>
      <${Btn} sm kind="ghost" icon="doc" onClick=${copy}>${t('Kopieer')}<//>
      <${Btn} sm kind="ghost" icon="refresh" label=${t('Vernieuwen')} title=${t('Vernieuwen')} onClick=${refreshLog} />
    </div>
    <div class="set-log">
      ${shown.length ? html`<div class="log" ref=${box}>${shown.map((l, i) => html`<div key=${i} class=${`lv-${l.level}`}><span>${clock(l.t)}</span><span>${l.level}</span><span class="m">${l.msg}</span></div>`)}</div>`
        : html`<${Empty} icon="doc" title=${t('Logboek is leeg')}>${t('Hier verschijnt wat AutoCAN doet: verbinden, scans, fouten.')}<//>`}
    </div>
  </div>`;
}

export function SettingsScreen() {
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Instellingen')}</h1><p>${t('Hoe AutoCAN eruitziet, wat het mag en waar je gegevens naartoe gaan.')}</p></div></div>
    <${SettingsForm} />
  </div>`;
}

/** The Logboek as a screen of its own, for a route tab `settings?tab=logboek` (nav.js decides whether that tab exists). */
export function LogScreen() {
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Logboek')}</h1><p>${t('Wat AutoCAN doet: verbinden, scans, fouten. Handig als iets niet lukt.')}</p></div></div>
    <${LogView} />
  </div>`;
}
