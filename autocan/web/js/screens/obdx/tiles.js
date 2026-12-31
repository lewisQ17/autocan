// Per tile: gauge range, red line, colour and width. A tile without options is drawn exactly as before.
import { html, useState } from '../../lib.js';
import { Tile } from '../../widgets.js';
import { ArcGauge } from '../../charts.js';
import { Btn, Sheet, Field } from '../../ui.js';
import { autoNum, DASH } from '../../format.js';
import { t } from '../../i18n.js';
import { TILE_COLOURS, cleanOpt } from './pure.js';

export function CustomTile({ opt, ...props }) {
  if (!opt) return html`<${Tile} ...${props} />`;
  const min = opt.min ?? props.min, max = opt.max ?? props.max;
  const over = opt.red != null && typeof props.value === 'number' && props.value >= opt.red;
  const colour = over ? 'var(--crit)' : opt.colour;
  const has = typeof props.value === 'number';
  const gauge = props.kind === 'meter' && opt.red != null;
  return html`<div style=${`display:grid;${opt.wide ? 'grid-column:span 2;' : ''}${colour ? `--accent:${colour};` : ''}`}>
    ${gauge ? html`<div class="dtile k-meter" role="group" aria-label=${props.label}>
      <div class="dt-head"><span class="dt-name ellipsis">${props.label}</span>${props.help}
        ${props.onRemove && html`<button class="dt-x" aria-label=${t('{label} verwijderen', { label: props.label })} onClick=${props.onRemove}>×</button>`}</div>
      ${props.actions && html`<div class="dt-edit">${props.actions}</div>`}
      <div class="dt-arc"><${ArcGauge} value=${has ? props.value : undefined} min=${min ?? 0} max=${max ?? Math.max(opt.red * 1.2, 1)} unit=${props.unit}
        text=${has ? autoNum(props.value) : DASH} zones=${[[opt.red, max ?? Math.max(opt.red * 1.2, 1), 'crit']]} /></div>
      <div class="dt-foot tiny"><span class=${over ? 'c-crit' : 'faint'}>${over ? t('boven de rode lijn') : props.stale ? t('geen recente waarde') : ' '}</span></div>
    </div>` : html`<${Tile} ...${props} min=${min} max=${max} />`}
  </div>`;
}

export function TileOptions({ opt, label, onSave, onClose }) {
  const [f, setF] = useState(() => ({ min: opt?.min ?? '', max: opt?.max ?? '', red: opt?.red ?? '', colour: opt?.colour || '', wide: !!opt?.wide }));
  const num = (v) => (v === '' ? undefined : Number(String(v).replace(',', '.')));
  const field = (key, name) => html`<${Field} label=${name}><input class="inp" inputmode="decimal" value=${f[key]} onInput=${(e) => setF({ ...f, [key]: e.currentTarget.value })} /><//>`;
  return html`<${Sheet} open onClose=${onClose} label=${t('Opmaak van {label}', { label })}><div class="col" style="gap:12px">
    <b>${t('Opmaak van {label}', { label })}</b>
    ${field('min', t('Schaal van'))}${field('max', t('Schaal tot'))}${field('red', t('Rode lijn vanaf'))}
    <div class="row wrap" role="radiogroup" aria-label=${t('Kleur')}>
      ${['', ...TILE_COLOURS].map((c, i) => html`<button key=${i} class="btn sm" role="radio" aria-checked=${f.colour === c} aria-label=${c ? t('Kleur {n}', { n: i }) : t('Standaardkleur')}
        style=${`${c ? `background:${c};` : ''}min-width:36px;${f.colour === c ? 'outline:2px solid var(--text)' : ''}`} onClick=${() => setF({ ...f, colour: c })}>${c ? ' ' : t('Standaard')}</button>`)}
    </div>
    <label class="row"><input type="checkbox" checked=${f.wide} onChange=${(e) => setF({ ...f, wide: e.currentTarget.checked })} />${t('Twee vakken breed')}</label>
    <div class="row"><span class="grow"></span><${Btn} kind="ghost" onClick=${onClose}>${t('Annuleren')}<//>
      <${Btn} kind="primary" onClick=${() => onSave(cleanOpt({ min: num(f.min), max: num(f.max), red: num(f.red), colour: f.colour, wide: f.wide }))}>${t('Bewaren')}<//></div>
  </div><//>`;
}
