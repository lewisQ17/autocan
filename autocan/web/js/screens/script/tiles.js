// Buttons, switches and sliders that enabled scripts listen to (`bij knop|schakelaar|schuif "naam"`).
// Exported for the scripts screen and the dashboards: <${ControlTiles} /> renders nothing when no script asks for one.
import { html, useState, useEffect } from '../../lib.js';
import { useStore } from '../../store.js';
import { appState, get, post, attempt } from '../../api.js';
import { Card, Btn, Toggle } from '../../ui.js';
import { t } from '../../i18n.js';

function Tile({ c, onSet }) {
  const [drag, setDrag] = useState(null);
  const shown = drag ?? c.value;
  return html`<div class="col" style="gap:6px;min-width:0" data-control=${c.name}>
    ${c.kind === 'knop' ? html`<${Btn} onClick=${() => onSet(c)}>${c.name}<//>`
      : c.kind === 'schakelaar' ? html`<${Toggle} checked=${!!c.value} title=${c.name} onChange=${(on) => onSet(c, on)} />`
      : html`<label class="col" style="gap:4px"><span class="row" style="justify-content:space-between;gap:8px"><span class="ellipsis">${c.name}</span><b class="num">${shown}</b></span>
          <input type="range" min=${c.low} max=${c.high} step=${c.step} value=${shown} aria-label=${c.name}
            onInput=${(e) => setDrag(Number(e.currentTarget.value))} onChange=${async (e) => { await onSet(c, Number(e.currentTarget.value)); setDrag(null); }} /></label>`}
    <span class="tiny faint ellipsis">${c.script}</span>
  </div>`;
}

export function ControlTiles() {
  const s = useStore(appState);
  const [items, setItems] = useState([]);
  const key = JSON.stringify(s && s.scripts && [s.scripts.enabled, s.scripts.controls]);
  const load = async () => {
    try { setItems((await get('/api/v8/scripttools/controls')).items || []); } catch (e) { console.debug('bediening niet geladen', e.message); }
  };
  useEffect(() => { load(); }, [key]);
  const onSet = async (c, value) => {
    await attempt(() => post('/api/v8/scripttools/controls', { id: c.id, kind: c.kind, name: c.name, value }));
    await load();
  };
  if (!items.length) return null;
  return html`<${Card} title=${t('Bediening van je scripts')} icon="code" id="script-controls">
    <div style="display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));align-items:end">
      ${items.map((c) => html`<${Tile} key=${`${c.id}/${c.kind}/${c.name}`} c=${c} onSet=${onSet} />`)}
    </div>
  <//>`;
}
