// Details van de scan (the second half of Thuis, samenvoegplan M1): chassisnummer, accu, keuringstests, modules, keuring, geschiedenis and the
// garage report. Thuis shows it folded in Eenvoudig and open in Expert; #overview and #home?tab=details open it. The verdict, the four tiles and the
// scan buttons are NOT here any more: they live on Thuis once.
import { html } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { vehicle } from '../api.js';
import { Card, Btn, Status, Kv } from '../ui.js';
import { ArcGauge } from '../charts.js';
import { num, hexId } from '../format.js';
import { CheckupCards, AccutestBlock } from './checkup.js';
import { useExpert } from '../widgets.js';
import { useBattery } from '../battery.js';
import { GarageReportButton } from '../report.js';
import { t, tn } from '../i18n.js';
import { HealthCards } from './v9/health.js';

export { startScan } from '../scanbuttons.js';   // kept for the screens that import it from here

/** Accu: the same value and text as the tile on Thuis and the status bar (battery.js), plus the accutest. */
function AccuCard() {
  const b = useBattery();
  return html`<${Card} title=${t('Accu')} icon="battery">
    <div class="col" style="gap:14px">
      <div class="row" style="gap:16px;align-items:center">
        ${b.v != null ? html`<div style="width:150px;flex:none"><${ArcGauge} value=${b.v} min=${10} max=${16} unit="V" text=${num(b.v, 1)}
          zones=${[[10, 11.8, 'crit'], [11.8, 12.2, 'warn'], [12.2, 15, 'ok'], [15, 15.5, 'warn'], [15.5, 16, 'crit']]} /></div>` : null}
        <div class="col small" style="gap:6px">
          ${b.v != null ? html`<${Status} level=${b.level}>${b.text}<//>` : html`<span class="muted">${t('Nog niet gemeten. Doe een scan.')}</span>`}
          <span class="muted">${t('Motor uit: 12,4–12,7 V is een volle accu. Onder 12,2 V: laden.')}</span>
          <span class="muted">${t('Motor aan: 13,5–14,7 V betekent dat de dynamo laadt.')}</span>
        </div>
      </div>
      <${AccutestBlock} />
    </div>
  <//>`;
}

function VinCard({ v }) {
  const i = v.vin_info || {};
  return html`<${Card} title=${t('Voertuig')} icon="car">
    ${v.vin ? html`<div class="col" style="gap:12px">
      <div class="mono" style="font-size:19px;letter-spacing:1.5px;overflow-wrap:anywhere">${v.vin}</div>
      <${Kv} items=${[
        [t('Merk'), i.manufacturer],
        [t('Land'), i.country && t(i.country)],
        [t('Bouwjaar'), i.model_year],
        [t('Fabriek'), i.plant],
        [t('Serienummer'), i.serial],
        [t('Controlecijfer'), i.check_digit_ok == null ? null : i.check_digit_ok ? html`<${Status} level="ok">${t('Klopt')}<//>` : html`<${Status} level="warn">${t('Klopt niet (normaal bij Europese wagens)')}<//>`],
      ]} />
      ${i.notes_nl && (Array.isArray(i.notes_nl) ? i.notes_nl : [i.notes_nl]).map((n, k) => html`<p class="small muted" style="margin:0" key=${k}>${n}</p>`)}
    </div>` : html`<p class="muted small" style="margin:0">${t('De auto gaf geen chassisnummer (VIN) door. Oudere wagens of sommige modules ondersteunen dat niet.')}</p>`}
  <//>`;
}

function Readiness({ list }) {
  if (!list || !list.length) {
    return html`<${Card} title=${t('Keuringstests')} icon="checkCircle"><p class="muted small" style="margin:0">${t('Niet gelezen. Deze auto of adapter gaf niet door of de keuringstests klaar zijn.')}</p><//>`;
  }
  const relevant = list.filter((r) => r.available);
  const ready = relevant.filter((r) => r.complete).length;
  return html`<${Card} title=${t('Keuringstests')} icon="checkCircle" sub=${t('{ready} van {length} klaar', { ready, length: relevant.length })}>
    <div class="col" style="gap:12px">
      <div class="ready-grid">
        ${list.map((r) => {
          const lv = !r.available ? 'off' : r.complete ? 'ok' : 'warn';
          return html`<div class=${`rd ${r.available ? '' : 'na'}`} key=${r.name}>
            <span class=${`c-${lv === 'off' ? 'off' : lv}`} style=${lv === 'off' ? 'color:var(--text-3)' : ''}><${Icon} name=${lv === 'ok' ? 'checkCircle' : lv === 'warn' ? 'clock' : 'minusCircle'} /></span>
            <div class="col" style="gap:0;min-width:0"><span class="n ellipsis" title=${r.name}>${r.name}</span>
              <span class=${`s ${lv === 'off' ? 'faint' : `c-${lv}`}`}>${lv === 'ok' ? t('Klaar') : lv === 'warn' ? t('Nog niet klaar') : t('Niet aanwezig')}</span></div>
          </div>`;
        })}
      </div>
      <div class="legend"><span class="c-ok"><${Icon} name="checkCircle" size=${14} /><span class="muted">${t('Test afgerond')}</span></span>
        <span class="c-warn"><${Icon} name="clock" size=${14} /><span class="muted">${t('Moet nog lopen (rijden)')}</span></span>
        <span><${Icon} name="minusCircle" size=${14} />${t('Niet in deze auto')}</span></div>
      <p class="small muted" style="margin:0">${t('De auto test zichzelf tijdens het rijden. Na het wissen van foutcodes of het loskoppelen van de accu staan alle tests terug op “nog niet klaar” — dat duurt meestal enkele ritten. Een keuringscentrum kan dit uitlezen.')}</p>
    </div>
  <//>`;
}

function EcuList({ ecus, go }) {
  const expert = useExpert();
  // The Modules screen speaks UDS: only Expert gets the link. A car owner sees the list here, in plain words.
  return html`<${Card} title=${t('Modules')} icon="layers" flush sub=${ecus.length ? t('De computers in je auto die op de scan antwoordden') : null}
    actions=${expert ? html`<${Btn} sm kind="ghost" onClick=${() => go('ecus')}>${t('Naar Modules ›')}<//>` : null}>
    ${!ecus.length ? html`<div style="padding:0 16px 16px" class="small muted">${t('Nog geen modules gevonden. Een diepe scan vraagt alle computers in je auto, zoals ABS en airbag.')}</div>`
      : html`<div class="list" style="margin-top:8px">${ecus.map((e) => {
        const n = Object.values(e.dtcs || {}).reduce((a, l) => a + (l ? l.length : 0), 0);
        return html`<div class="li" key=${e.key}>
          <span class="lead"><${Icon} name="chip" size=${17} /></span>
          <div class="grow col" style="gap:0"><span class="t ellipsis">${e.name}</span>
            ${expert && html`<span class="s mono">${hexId(e.tx_id, e.extended)} → ${hexId(e.rx_id, e.extended)} · ${t('bus')} ${e.bus} · ${(e.source || '').toUpperCase()}</span>`}</div>
          ${n ? html`<${Status} level="warn">${tn('{n} foutcode', '{n} foutcodes', n)}<//>` : html`<${Status} level="ok">${t('Geen fouten')}<//>`}
        </div>`;
      })}</div>`}
  <//>`;
}

/** The folded part of Thuis. `v` is the last scan (always present when this renders). */
export function ScanDetails({ go }) {
  const v = useStore(vehicle);
  if (!v) return html`<p class="small muted" style="margin:0">${t('Na een scan staan hier het chassisnummer, de accu, de keuringstests en de modules van je auto.')}</p>`;
  return html`<div class="stack">
    <div class="grid g2">
      <${VinCard} v=${v} />
      <${AccuCard} />
    </div>
    <${Readiness} list=${v.readiness} />
    <${HealthCards} />
    <${EcuList} ecus=${v.ecus || []} go=${go} />
    <${CheckupCards} />
    <div class="row"><${GarageReportButton} /></div>
  </div>`;
}
