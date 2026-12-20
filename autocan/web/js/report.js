// "Rapport voor de garage": ONE button for the page the garage can read (GET /api/report). Used on Thuis (Details van de scan) and on Exporteren.
// The per-table "Exporteren" buttons are something else (they save what you see as a spreadsheet) and stay where their table is.
import { html } from './lib.js';
import { Icon } from './icons.js';
import { t } from './i18n.js';

export function GarageReportButton() {
  return html`<a class="btn" href="/api/report" target="_blank" rel="noopener"><${Icon} name="doc" />${t('Rapport voor de garage')}</a>`;
}
