// Tunen > AI: an outside AI program (Claude and the like, through MCP) logs, analyses and proposes; you watch, decide and apply.
// AutoCAN has no AI of its own; everything an agent may do is the agent door's job (docs/V4.md "v4.1 AI-lus", T6/T7).
import { html } from '../../lib.js';
import { AgentCard } from '../tuneagent.js';
import { NOT_TESTED, identOf, useTuneBase } from './common.js';
import { Note } from '../../ui.js';
import { ProposalsCard, RequestsCard, SessionsCard } from './ai_work.js';
import { LoggingCard } from './ai_live.js';
import { LogsInOut } from './ai_import.js';
import { t } from '../../i18n.js';

export function TuneAi() {
  const base = useTuneBase();
  const ident = identOf(base);
  const car = ident && (ident.supplier || ident.family) ? [ident.supplier, ident.family].filter(Boolean).join(' ') : '';
  return html`<div class="page" data-tune="ai">
    <div class="ph"><div><h1>AI</h1><p>${t('Laat je eigen AI meetellen: die logt, vergelijkt en stelt kleine wijzigingen voor. Jij beslist en past toe.')}</p></div></div>
    <${Note} level="info" title=${t('Wat je AI wel en niet kan')}>${t('Je AI is de tuner: hij kijkt, logt, houdt een werkboek bij en zet voorstellen klaar. Toepassen, exporteren, schrijven, een stock-beeld aanwijzen en grenzen wijzigen vraagt hij bij Verzoeken; het gebeurt pas als jij goedkeurt.')} ${t(NOT_TESTED)}<//>
    <${RequestsCard} />
    <${ProposalsCard} />
    <${AgentCard} car=${car} />
    <${LoggingCard} />
    <${LogsInOut} />
    <${SessionsCard} />
  </div>`;
}
