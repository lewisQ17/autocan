// Tunen > AI: the card "Laat je AI tunen". It lives outside screens/tune/ because it reads the agent door (/api/agent/status), which the Tunen
// screens never call themselves. Shows the MCP command, a starter prompt to paste into Claude, and the current agent level with a link to Agents.
import { html, useState, useEffect } from '../lib.js';
import { get } from '../api.js';
import { Card, Status, Note, Field } from '../ui.js';
import { CopyBlock } from './export.js';
import { LEVELS } from './agents.js';
import { NAMES } from '../names.js';
import { starterPrompt } from './tune/pure.js';
import { t } from '../i18n.js';

const FALLBACK_COMMAND = 'python -m autocan mcp --token <JOUW_SLEUTEL>';

export function AgentCard({ car = '' }) {
  const [st, setSt] = useState(null);
  const [failed, setFailed] = useState(false);
  const [goal, setGoal] = useState('');
  useEffect(() => { let alive = true; get('/api/agent/status').then((r) => { if (alive) setSt(r || {}); }).catch(() => { if (alive) setFailed(true); }); return () => { alive = false; }; }, []);
  const level = st && typeof st.level === 'number' ? st.level : null;
  const cur = LEVELS().find((l) => l.n === level);
  const command = (st && st.mcp && st.mcp.command) || FALLBACK_COMMAND;
  // Level 2 lets an agent start logs, import logs, write in the werkboek and prepare proposals; level 1 only looks.
  const enough = level != null && level >= 2;
  return html`<${Card} title=${t('Laat je AI tunen')} icon="sparkle" sub=${t('Koppel Claude of een ander programma met MCP. AutoCAN heeft zelf geen AI ingebouwd.')} id="tn-ai-card">
    <div class="stack" data-tune-agent-card>
      <p style="margin:0">${t('Software kent nooit alles van een motor. Daarom doet je eigen AI het denkwerk: die leest en logt via AutoCAN, stelt kleine wijzigingen voor en schrijft op wat er gemeten is. Jij bekijkt elk voorstel hieronder en past het zelf toe. Je AI kan nooit toepassen, exporteren of schrijven.')}</p>
      <div class="row wrap" style="gap:10px;align-items:center">
        ${failed ? html`<${Status} level="off" icon="info">${t('Het niveau van je AI is nu niet te lezen')}<//>`
    : level == null ? html`<span class="small muted">${t('Niveau wordt gelezen…')}</span>`
    : html`<${Status} level=${cur ? cur.lvl : 'off'} icon=${level >= 2 ? 'checkCircle' : 'info'}><b>${t('Niveau')} ${level}: ${cur ? cur.name : '?'}</b><//>`}
        <a class="btn sm" href="#settings?tab=agents">${t('Naar Instellingen, Agents')}</a>
      </div>
      ${level != null && !enough && html`<${Note} level="warn" title=${t('Te laag om te loggen of voor te stellen')}>${t('Op dit niveau kan je AI alleen meekijken. Zet het niveau op "Kijken en voorbereiden" bij Instellingen, Agents, zodat het logs kan starten, een')} ${NAMES.werkboek.toLowerCase()} ${t('kan bijhouden en voorstellen kan klaarzetten')}.<//>`}
      <div><div class="sec-h" style="margin:0 0 6px">${t('1. Opdracht om je AI te koppelen')}</div>
        <${CopyBlock} text=${command} label=${t('Kopieer opdracht')} />
        <p class="small muted" style="margin:6px 0 0">${t('Vervang de sleutel door een sleutel die je bij Instellingen, Agents maakt.')}</p></div>
      <div><div class="sec-h" style="margin:0 0 6px">${t('2. Startbericht voor Claude')}</div>
        <${Field} label=${t('Wat wil je bereiken?')} help=${t('Bijvoorbeeld: soepeler gaspedaal onder 3000 tpm, zonder dat de motor meer teruggeeft op ontsteking.')}>
          <input class="inp" value=${goal} onInput=${(e) => setGoal(e.currentTarget.value)} placeholder=${t('Jouw doel in één zin')} aria-label=${t('Doel voor je AI')} /><//>
        <${CopyBlock} text=${starterPrompt({ goal, car })} label=${t('Kopieer startbericht')} /></div>
    </div>
  <//>`;
}
