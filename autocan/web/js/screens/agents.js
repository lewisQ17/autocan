// Agents: the door for outside programs. Level (only the UI can change it), keys, setup, what agents did, and proposals waiting for a human.
// Authority lives in the backend (Guard + UI token, docs/V3.md rule 8); this screen only shows and asks.
import { html, useState, useEffect } from '../lib.js';
import { Icon } from '../icons.js';
import { get, post, put, del, toast, errText, attempt } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Empty, Note, ErrorNote, Field, Disclosure, Seg, Toggle, useConfirm } from '../ui.js';
import { dateTime, ago, clock } from '../format.js';
import { CopyBlock, copyText, listOf, usePoll, useExpert, FileBtn } from './export.js';
import { t } from '../i18n.js';

export const LEVELS = () => ([
  { n: 0, name: t('Uit'), short: t('Geen toegang'), can: t('Geen enkel programma van buitenaf kan met AutoCAN praten, ook niet om te kijken.'), lvl: 'off' },
  { n: 1, name: t('Alleen kijken'), short: t('Standaard'), can: t('Mag foutcodes, waarden, ritten en instellingen lezen. Kan niets starten of veranderen.'), lvl: 'ok' },
  { n: 2, name: t('Kijken en voorbereiden'), short: t('Scans en scripts schrijven'), can: t('Daarbovenop: scans starten, opnames maken en scripts schrijven. Een nieuw script staat uit tot jij het aanzet.'), lvl: 'ok' },
  { n: 3, name: t('Ook bedienen'), short: t('Scripts en acties'), can: t('Daarbovenop: scripts aan- en uitzetten en acties sturen die AutoCAN van jouw auto geleerd heeft, zoals een lamp of slot.'), lvl: 'warn' },
  { n: 4, name: t('Ook instellingen wijzigen'), short: t('Coderen'), can: t('Daarbovenop: instellingen in de auto aanpassen, altijd met een backup vooraf. Dit is het hoogste niveau; zet het terug zodra je klaar bent.'), lvl: 'crit' },
]);

function fillToken(text, token) {
  if (!token || typeof text !== 'string') return text;
  return text.replace(/<[^<>\n]*(?:token|sleutel)[^<>\n]*>/gi, token).replace(/\bYOUR_TOKEN\b|\bJOUW_SLEUTEL\b/g, token);
}

function examplesOf(st) {
  const raw = st && st.examples;
  if (Array.isArray(raw)) {
    return raw.map((e, i) => (typeof e === 'string'
      ? { id: String(i), title: t('Voorbeeld {v}', { v: i + 1 }), text: e }
      : { id: String(e.id ?? i), title: e.title || e.name || e.client || t('Voorbeeld {v}', { v: i + 1 }), text: e.text || e.code || e.snippet || '', file: e.file || e.where || null }));
  }
  if (raw && typeof raw === 'object') return Object.entries(raw).map(([k, v]) => ({ id: k, title: k, text: typeof v === 'string' ? v : JSON.stringify(v, null, 2) }));
  return [];
}

function LevelPicker({ level, onPick, busy }) {
  return html`<div class="col" style="gap:8px" role="radiogroup" aria-label=${t('Wat mogen agents?')}>
    ${LEVELS().map((l) => {
      const on = l.n === level;
      return html`<label key=${l.n} class="row top" style=${`cursor:pointer;gap:12px;padding:12px 14px;border-radius:var(--radius-s);border:1px solid ${on ? 'var(--accent)' : 'var(--line)'};background:${on ? 'var(--accent-soft)' : 'var(--glass)'}`}>
        <input type="radio" name="agent-level" checked=${on} disabled=${busy} onChange=${() => onPick(l)} style="width:18px;height:18px;margin-top:2px;accent-color:var(--accent);flex:none" />
        <span class="grow col" style="gap:2px">
          <span class="row wrap" style="gap:2px 10px"><b>${l.name}</b><span class="tiny faint">${l.short}</span></span>
          <span class="small muted">${l.can}</span>
        </span>
      </label>`;
    })}
  </div>`;
}

function TokenBox({ created, onClear }) {
  if (!created) return null;
  return html`<${Note} level="ok" title=${t('Sleutel voor “{name}”', { name: created.name })} icon="key">
    <p class="small" style="margin:4px 0 8px">${t('Kopieer ze nu. AutoCAN toont deze sleutel')} <b>${t('maar één keer')}</b>.</p>
    <${CopyBlock} text=${created.token} label=${t('Kopieer sleutel')} />
    <div class="row" style="margin-top:8px"><${Btn} sm kind="ghost" onClick=${onClear}>${t('Ik heb ze bewaard')}<//></div>
  <//>`;
}

function Tokens({ tokens, onChange, created, setCreated }) {
  const [name, setName] = useState('');
  const [ask, dlg] = useConfirm();
  const create = async () => {
    const n = name.trim();
    if (!n) return;
    const r = await attempt(() => post('/api/agent/tokens', { name: n }));
    if (r && r.token) { setCreated({ name: n, token: r.token }); setName(''); onChange(); }
  };
  const revoke = async (tok) => {
    const ok = await ask({ title: t('Sleutel intrekken?'), danger: true, confirmText: t('Trek in'),
      body: html`<p style="margin:0">${t('Het programma met')} “${tok.name}” ${t('krijgt meteen geen toegang meer')}.</p>` });
    if (!ok) return;
    const r = await attempt(() => del(`/api/agent/tokens/${encodeURIComponent(tok.id)}`), t('Sleutel ingetrokken.'));
    if (r !== undefined) onChange();
  };
  return html`<${Card} title=${t('Sleutels')} icon="key" sub=${t('Eén sleutel per programma, dan kun je er één intrekken')}>
    <div class="col" style="gap:12px">
      <${TokenBox} created=${created} onClear=${() => setCreated(null)} />
      <form class="row wrap" style="align-items:flex-end" onSubmit=${(e) => { e.preventDefault(); create(); }}>
        <div class="grow" style="min-width:180px"><${Field} label=${t('Naam van het programma')}><input class="inp" value=${name} maxlength="60" placeholder=${t('Bv. assistent op mijn laptop')} autocomplete="off" onInput=${(e) => setName(e.currentTarget.value)} /><//></div>
        <${AsyncBtn} kind="primary" icon="key" disabled=${!name.trim()} onClick=${create}>${t('Maak sleutel')}<//>
      </form>
      ${!tokens.length ? html`<p class="small muted" style="margin:0">${t('Nog geen sleutels. Zonder sleutel komt niemand binnen.')}</p>`
        : html`<div class="list">${tokens.map((tk) => html`<div class="li" key=${tk.id} style="padding-left:0;padding-right:0">
          <span class="grow col" style="gap:1px"><span class="t ellipsis">${tk.name}</span>
            <span class="s">${tk.last_used ? t('Laatst gebruikt {ago}', { ago: ago(tk.last_used) }) : t('Nog niet gebruikt')}${tk.created ? t(' · gemaakt {dateTime}', { dateTime: dateTime(tk.created) }) : ''}</span></span>
          <${AsyncBtn} sm kind="danger" icon="trash" onClick=${() => revoke(tk)}>${t('Intrekken')}<//>
        </div>`)}</div>`}
      ${dlg}
    </div>
  <//>`;
}

function Setup({ st, token }) {
  const expert = useExpert();
  const examples = examplesOf(st);
  const [tab, setTab] = useState(null);
  const cur = examples.find((e) => e.id === tab) || examples[0];
  const mcp = st.mcp && typeof st.mcp === 'object' ? st.mcp : {};
  const config = mcp.config ? fillToken(JSON.stringify(mcp.config, null, 2), token) : null;
  const command = fillToken(mcp.command || 'python -m autocan mcp --token <JOUW_SLEUTEL>', token);
  return html`<${Card} title=${t('Een programma koppelen')} icon="terminal" sub=${t('Plak dit in je programma')}>
    <div class="col" style="gap:12px">
      <ol class="small muted" style="margin:0;padding-left:18px">
        <li>${t('Maak hierboven een sleutel.')}</li>
        <li>${t('Kopieer het blok hieronder naar de instellingen van je programma (MCP).')}</li>
        <li>${t('Herstart dat programma. In de activiteit hieronder zie je het eerste contact.')}</li>
      </ol>
      ${config && html`<${CopyBlock} text=${config} label=${t('Kopieer instellingen')} />`}
      ${mcp.note && html`<p class="small muted" style="margin:0">${mcp.note}</p>`}
      ${(!config || expert) && html`<div><div class="sec-h" style="margin:0 0 6px">${t('Opdracht om te starten')}</div><${CopyBlock} text=${command} /></div>`}
      ${expert && examples.length > 0 && html`<div class="col" style="gap:8px">
        ${examples.length > 1 && html`<${Seg} label=${t('Voorbeeld')} value=${cur.id} onChange=${setTab} options=${examples.map((e) => ({ value: e.id, label: e.title }))} />`}
        ${cur.file && html`<span class="small muted">${t('Plak dit in:')} <span class="mono">${cur.file}</span></span>`}
        <${CopyBlock} text=${fillToken(cur.text, token)} />
      </div>`}
      <${Disclosure} summary=${html`<span class="small">${t('Handleiding voor het programma')}</span>`}>
        <div class="row wrap">
          <${FileBtn} path="/api/agent/guide" name="autocan-handleiding-agent.md" icon="doc">${t('Handleiding (tekst)')}<//>
          ${expert && html`<${FileBtn} path="/api/openapi.json" name="autocan-openapi.json" icon="code">${t('OpenAPI')}<//>`}
        </div>
      <//>
    </div>
  <//>`;
}

function Tools() {
  const expert = useExpert();
  const [tools, setTools] = useState(null);
  const [err, setErr] = useState(null);
  const load = async () => { setErr(null); try { setTools(listOf(await get('/api/agent/tools'), 'tools')); } catch (e) { setErr(e); } };
  useEffect(() => { if (expert) load(); }, [expert]);
  if (!expert) return null;
  return html`<${Card} title=${t('Beschikbare opdrachten')} icon="code" sub=${t('Met het laagste niveau waarop ze mogen')}>
    ${err ? html`<${ErrorNote} error=${err} onRetry=${load} />`
      : !tools ? html`<div class="prog ind"><i></i></div>`
      : html`<${Disclosure} summary=${html`<span class="small">${tools.length} ${t('opdrachten tonen')}</span>`}>
        <div class="list">${tools.map((tl) => html`<div class="li" key=${tl.name} style="padding-left:0;padding-right:0">
          <span class="grow col" style="gap:1px"><span class="t mono small">${tl.name}</span><span class="s">${tl.description_nl || tl.description || ''}</span></span>
          <span class="small muted nowrap">${t('Niveau')} ${tl.min_level ?? tl.level ?? '?'}</span>
        </div>`)}</div><//>`}
  <//>`;
}

// autocan/agent/service.py: outcome is ok | uitgevoerd | geweigerd | afgewezen | fout | afgebroken | voorstel (or a tool status).
const OUTCOME = () => ({
  ok: ['ok', t('Uitgevoerd'), 'checkCircle'],
  uitgevoerd: ['ok', t('Uitgevoerd'), 'checkCircle'],
  geweigerd: ['warn', t('Geweigerd'), 'lock'],
  afgewezen: ['off', t('Afgewezen'), 'xCircle'],
  fout: ['crit', t('Mislukt'), 'octagon'],
  afgebroken: ['crit', t('Afgebroken'), 'octagon'],
  voorstel: ['info', t('Voorstel gemaakt'), 'bulb'],
});
const outcomeOf = (e) => OUTCOME()[e.outcome] || ['off', e.outcome || t('Onbekend'), 'minusCircle'];

function Log({ tokens }) {
  const expert = useExpert();
  const who = (e) => (e.by === 'mens' ? t('Jij') : (tokens.find((t) => t.id === e.token_id) || {}).name || (e.token_id ? t('Ingetrokken sleutel') : t('Onbekend programma')));
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  usePoll(async () => {
    try { setItems(listOf(await get('/api/agent/log?n=100'), 'lines', 'log')); setErr(null); } catch (e) { setErr(e); }
  }, 4000);
  return html`<${Card} title=${t('Wat hebben agents gedaan?')} icon="list" flush sub=${t('Elke vraag wordt bewaard en hier getoond')}>
    ${err && html`<div style="padding:0 16px 14px"><${ErrorNote} error=${err} /></div>`}
    ${!err && !items && html`<div style="padding:0 16px 16px"><div class="prog ind"><i></i></div></div>`}
    ${items && !items.length && html`<${Empty} icon="list" title=${t('Nog geen activiteit')}>${t('Zodra een programma iets vraagt, verschijnt het hier.')}<//>`}
    ${items && items.length > 0 && html`<div class="list" style="margin-top:6px;max-height:420px;overflow:auto">${[...items].sort((a, b) => (b.t || 0) - (a.t || 0)).slice(0, 80).map((e, i) => {
      const [lvl, txt, icon] = outcomeOf(e);
      return html`<div class="li" key=${i} style="align-items:flex-start">
        <span class="grow col" style="gap:1px">
          <span class="t small">${e.detail || e.tool || t('Onbekende vraag')}</span>
          <span class="s">${who(e)}${e.t ? ` · ${clock(e.t)}` : ''}</span>
          ${expert && e.tool && html`<span class="tiny faint mono" style="overflow-wrap:anywhere">${e.tool}${e.args ? ` ${JSON.stringify(e.args)}` : ''}</span>`}
        </span>
        <${Status} level=${lvl} icon=${icon}>${txt}<//>
      </div>`;
    })}</div>`}
  <//>`;
}

function Proposal({ p, tokens, onDecided }) {
  const expert = useExpert();
  const [ask, dlg] = useConfirm();
  const id = encodeURIComponent(p.id);
  const approve = async () => {
    const ok = await ask({ title: t('Voorstel goedkeuren?'), level: 'warn', confirmText: t('Ja, goedkeuren'),
      body: html`<p style="margin:0">${t('AutoCAN voert dit uit met dezelfde veiligheidscontroles als je eigen knoppen.')}</p>` });
    if (!ok) return;
    const r = await attempt(() => post(`/api/agent/proposals/${id}/approve`, { confirm: true }, { timeout: 30000 }), t('Goedgekeurd.'));
    if (r !== undefined) onDecided();
  };
  const reject = async () => {
    const r = await attempt(() => post(`/api/agent/proposals/${id}/reject`, {}), t('Geweigerd.'));
    if (r !== undefined) onDecided();
  };
  return html`<div class="prop">
    <div class="row top"><span class="ic-wrap"><${Icon} name="bulb" /></span>
      <div class="grow col" style="gap:2px"><b>${p.title || t('Voorstel')}</b>
        <span class="tiny faint">${(tokens.find((t) => t.id === p.token) || {}).name || t('Een programma')}${p.created ? ` · ${dateTime(p.created)}` : ''}</span></div></div>
    ${p.rationale && html`<p class="small muted" style="margin:6px 0 0">${p.rationale}</p>`}
    ${expert && p.tool && html`<pre class="prop-pre mono" style="margin-top:8px">${p.tool} ${JSON.stringify(p.args ?? {}, null, 2)}</pre>`}
    <div class="row" style="margin-top:10px">
      <${AsyncBtn} kind="primary" sm icon="check" onClick=${approve}>${t('Goedkeuren')}<//>
      <${AsyncBtn} kind="ghost" sm icon="x" onClick=${reject}>${t('Weigeren')}<//>
    </div>
    ${dlg}
  </div>`;
}

function Proposals({ tokens }) {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const load = async () => { try { setItems(listOf(await get('/api/agent/proposals'), 'proposals')); setErr(null); } catch (e) { setErr(e); } };
  usePoll(load, 5000);
  const pending = (items || []).filter((p) => p.state === 'wacht');
  return html`<${Card} title=${t('Wacht op jou')} icon="bulb" sub=${pending.length ? `${pending.length} ${pending.length === 1 ? 'voorstel' : 'voorstellen'}` : t('Vraagt een programma meer dan mag, dan beslis jij')}>
    ${err ? html`<${ErrorNote} error=${err} onRetry=${load} />`
      : !items ? html`<div class="prog ind"><i></i></div>`
      : !pending.length ? html`<p class="small muted" style="margin:0">${t('Geen voorstellen die op jou wachten.')}</p>`
      : html`<div class="col" style="gap:10px">${pending.map((p) => html`<${Proposal} key=${p.id} p=${p} tokens=${tokens} onDecided=${load} />`)}</div>`}
  <//>`;
}

export function AgentsScreen() {
  const [st, setSt] = useState(null);
  const [err, setErr] = useState(null);
  const [created, setCreated] = useState(null);
  const [saving, setSaving] = useState(false);
  const [ask, dlg] = useConfirm();
  const load = async () => { try { setSt(await get('/api/agent/status')); setErr(null); } catch (e) { setErr(e); } };
  useEffect(() => { load(); }, []);
  const tokens = st ? listOf(st.tokens, 'tokens') : [];
  const level = st && typeof st.level === 'number' ? st.level : null;
  const cur = LEVELS().find((l) => l.n === level);
  const pick = async (l) => {
    if (l.n === level || saving) return;
    if (l.n >= 3 && l.n > (level ?? 0)) {
      const ok = await ask({ title: t('Niveau “{name}” aanzetten?', { name: l.name }), level: l.n === 4 ? 'crit' : 'warn', danger: l.n === 4, confirmText: t('Ja, aanzetten'),
        body: html`<p style="margin:0 0 8px">${l.can}</p><p class="small" style="margin:0">${t('Dit geldt voor')} <b>${t('elk')}</b> ${t('programma met een sleutel. Je kunt het altijd terugzetten.')}</p>` });
      if (!ok) return;
    }
    setSaving(true);
    try { await put('/api/agent/level', { level: l.n }); toast('ok', t('Niveau: {name}.', { name: l.name })); await load(); }
    catch (e) { toast('error', errText(e)); }
    finally { setSaving(false); }
  };
  const setShareVin = async (on) => {
    const r = await attempt(() => put('/api/agent/level', { level, share_vin: on }), on ? t('Chassisnummer wordt gedeeld.') : t('Chassisnummer wordt niet gedeeld.'));
    if (r !== undefined) await load();
  };
  const notAvailable = st && Array.isArray(st.not_available) ? st.not_available : [];
  return html`<div class="page p-form">
    <div class="ph"><div><h1>${t('Agents')}</h1><p>${t('Een agent is een programma buiten AutoCAN, bijvoorbeeld een assistent op je computer, dat met je auto mag werken. Jij bepaalt hier hoeveel.')}</p></div></div>
    ${err && html`<${ErrorNote} title=${t('Status laden lukte niet')} error=${err} onRetry=${load} />`}
    ${!err && !st && html`<${Card}><div class="prog ind"><i></i></div><//>`}
    ${st && html`
      <${Card} title=${t('Wat mogen agents?')} icon="shield" sub=${cur ? `Nu: ${cur.name}` : t('Niveau onbekend')}
        actions=${cur && html`<${Status} level=${cur.lvl}>${cur.n === 0 ? t('Uit') : `${tokens.length} ${tokens.length === 1 ? 'sleutel' : 'sleutels'}`}<//>`}>
        <div class="col" style="gap:12px">
          <${LevelPicker} level=${level} onPick=${pick} busy=${saving} />
          <${Toggle} checked=${!!st.share_vin} disabled=${level == null} onChange=${setShareVin} title=${t('Chassisnummer delen')} sub=${t('Standaard uit. Zonder dit krijgen agents alleen technische waarden, niet wie of welke auto het is.')} />
          <${Disclosure} summary=${html`<span class="small">${t('Wat kan een agent nooit?')}</span>`}>
            <ul class="small muted" style="margin:0;padding-left:18px">
              <li>${t('Het niveau hierboven wijzigen: dat kan alleen jij, op dit scherm.')}</li>
              <li>${t('Gordelalarm, rijhulpsystemen, stabiliteitsregeling, wettelijke verlichting of video tijdens het rijden wijzigen.')}</li>
              <li>${t('De veiligheidscontroles omzeilen. Elke vraag gaat door dezelfde controle als je eigen knoppen, ook de noodstop.')}</li>
              ${notAvailable.map((x, i) => html`<li key=${i}>${x.what}${x.why ? `: ${x.why}` : ''}</li>`)}
            </ul>
          <//>
        </div>
      <//>
      <${Proposals} tokens=${tokens} />
      <${Tokens} tokens=${tokens} onChange=${load} created=${created} setCreated=${setCreated} />
      <${Setup} st=${st} token=${created && created.token} />
      <${Log} tokens=${tokens} />
      <${Tools} />`}
    ${dlg}
  </div>`;
}
