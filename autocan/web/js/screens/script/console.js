// One line against the live values: a calculation such as `toerental / snelheid`. It can never do anything.
import { html, useState } from '../../lib.js';
import { post, errText } from '../../api.js';
import { Card, AsyncBtn } from '../../ui.js';
import { t } from '../../i18n.js';

export function ScriptConsole() {
  const [line, setLine] = useState('');
  const [rows, setRows] = useState([]);
  const run = async () => {
    const q = line.trim();
    if (!q) return;
    let row;
    try {
      const r = await post('/api/v8/scripttools/console', { line: q });
      row = { q, a: r.value, note: (r.warnings || [])[0] };
    } catch (e) { row = { q, a: null, note: errText(e) }; }
    setRows((l) => [row, ...l].slice(0, 6));
  };
  return html`<${Card} title=${t('Eén regel nakijken')} icon="code" id="script-console" sub=${t('Reken met de waarden van nu')}>
    <div class="col" style="gap:8px">
      <div class="row" style="gap:8px"><input class="inp mono grow" value=${line} placeholder="koelvloeistof - buitentemperatuur" aria-label=${t('Berekening')}
          autocapitalize="off" autocomplete="off" spellcheck="false" onInput=${(e) => setLine(e.currentTarget.value)} onKeyDown=${(e) => { if (e.key === 'Enter') run(); }} />
        <${AsyncBtn} onClick=${run}>${t('Reken')}<//></div>
      ${rows.map((r, i) => html`<div class="col" style="gap:0" key=${i}><span class="mono small muted">${r.q}</span>
        ${r.a != null && html`<b class="mono">${r.a}</b>`}${r.note && html`<span class="tiny faint">${r.note}</span>`}</div>`)}
    </div>
  <//>`;
}
