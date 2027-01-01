// A Giulia or Stelvio on the Modules screen: the read-only first round (visit) and the computers this model should have (docs/V9.md, autocan/v9/giulia).
// Server: GET/POST /api/v9/giulia/visit, POST /visit/answer, GET /visit/export. Renders nothing for another car.
import { html, useState, useEffect } from '../../lib.js';
import { get, post, jobs, attempt, vehicle } from '../../api.js';
import { useStore } from '../../store.js';
import { Card, Btn, Kv, Note, Seg, Status, Field, JobCard, useLatestJob } from '../../ui.js';
import { FileBtn } from '../export.js';
import { t, tn } from '../../i18n.js';
import { GatewayText } from './giulia_read.js';

const BASE = '/api/v9/giulia';
const Fold = ({ title, children }) => html`<details class="disc-native"><summary class="small">${title}</summary><div class="col" style="gap:8px;margin-top:8px">${children}</div></details>`;
const Names = ({ list }) => html`<ul class="small" style="margin:0;padding-left:18px">${list.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>`;

/** Short answers of one round as [label, text] rows. Pure: tested in node. */
export function visitRows(v, mods) {
  const b = v.block || {}; const bus = v.bus; const codes = Object.values(v.codes || {}).reduce((a, l) => a + l.length, 0);
  const copies = b.copies || []; const same = copies.filter((c) => c.same).length;
  return [
    mods && [t('Computers'), t('{seen} van de {n} die dit model kan hebben', { seen: mods.seen.length, n: mods.expected })],
    [t('Meetwaarden'), v.values.asked ? t('{n} van de {m} gevraagde waarden antwoordden', { n: v.values.answered, m: v.values.asked }) : t('Niet gevraagd')],
    [t('Instellingen'), !b.found ? t('Niet gevonden')
      : `${t('{n} bytes, in {name}', { n: b.length, name: b.name })}${copies.length ? `. ${same === copies.length ? t('Alle {n} kopieën zijn gelijk', { n: copies.length }) : t('{same} van de {n} kopieën zijn gelijk', { same, n: copies.length })}` : ''}`],
    [t('Meeluisteren'), !bus ? t('Dat kan deze adapter niet')
      : bus.filtered ? t('Geen verkeer gehoord. De beveiligde poort houdt het waarschijnlijk tegen.') : t('{n} soorten berichten in {s} seconden', { n: bus.ids.length, s: bus.seconds })],
    bus && bus.checksum && [t('Controlegetal'), bus.checksum.wrong ? t('Klopt bij {ok} en klopt niet bij {wrong} berichten', bus.checksum) : t('Klopt bij alle {ok} berichten', bus.checksum)],
    bus && bus.vin_same != null && [t('Chassisnummer op de bus'), bus.vin_same ? t('Hetzelfde als bij de motorcomputer') : t('Anders dan bij de motorcomputer')],
    v.battery_v != null && [t('Accu'), `${v.battery_v} V`],
    [t('Foutcodes'), codes ? String(codes) : t('Geen')],
  ].filter(Boolean);
}

const num = (x) => (typeof x === 'number' ? Math.round(x * 100) / 100 : x);

function Report({ v, mods, questions, onAnswer }) {
  const odd = v.checks.filter((c) => !c.same);
  return html`<div class="col" style="gap:12px">
    <${Kv} items=${visitRows(v, mods)} />
    ${v.problems.length > 0 && html`<${Note} level="warn" title=${t('Niet alles lukte')}><${Names} list=${v.problems} /><//>`}
    ${v.checks.length > 0 && (odd.length ? html`<${Note} level="warn" title=${t('Deze waarden wijken af van de gewone OBD-waarde')}><${Names} list=${odd.map((c) => `${c.name}: ${num(c.value)} ${c.unit}, ${t('gewone waarde')} ${num(c.standard)}`)} /><//>`
      : html`<${Status} level="ok">${tn('{n} waarde vergeleken met de gewone OBD-waarde: klopt', '{n} waarden vergeleken met de gewone OBD-waarden: alles klopt', v.checks.length)}<//>`)}
    ${v.values.compare.length > 0 && html`<div class="col" style="gap:10px"><h4 style="margin:0">${t('Klopt dit met je dashboard?')}</h4>
      ${v.values.compare.map((x) => html`<div class="row wrap" key=${x.id} style="gap:6px 12px"><span class="small grow">${x.name}: <b class="num">${num(x.value)} ${x.unit}</b></span>
        <${Seg} label=${x.name} value=${v.answers[x.id]} onChange=${(a) => onAnswer(x.id, a)} options=${[{ value: 'klopt', label: t('Klopt') }, { value: 'klopt_niet', label: t('Klopt niet') }, { value: 'weet_niet', label: t('Weet ik niet') }]} /></div>`)}</div>`}
    <${Fold} title=${t('Vier korte vragen over je auto')}>${questions.map((q) => html`<${Field} key=${q.id} label=${q.question}><input class="inp" maxlength="200" value=${v.told[q.id] || ''} onChange=${(e) => onAnswer(q.id, e.currentTarget.value)} /><//>`)}<//>
    ${v.block.meanings && v.block.meanings.length > 0 && html`<${Fold} title=${t('Wat de instellingen zeggen')}>
      <p class="small muted" style="margin:0">${t('Zo lezen de bronnen dit blok. Klopt er iets niet voor jouw auto, geloof dan je auto.')}</p>
      <table class="tbl small"><tbody>${v.block.meanings.map((m, i) => html`<tr key=${i}><td class="muted">${m.name_nl}</td><td>${m.reading_nl}</td></tr>`)}</tbody></table><//>`}
    ${v.values.odd.length > 0 && html`<${Fold} title=${tn('{n} waarde antwoordde met een onverwacht getal', '{n} waarden antwoordden met een onverwacht getal', v.values.odd.length)}><${Names} list=${v.values.odd} /><//>`}
    ${v.values.silent.length > 0 && html`<${Fold} title=${tn('{n} waarde heeft deze auto niet', '{n} waarden heeft deze auto niet', v.values.silent.length)}><${Names} list=${v.values.silent} /><//>`}
    <div class="row wrap"><${FileBtn} path=${`${BASE}/visit/export`} name="autocan-giulia.json">${t('Bewaar het verslag')}<//>
      <span class="small muted grow">${t('Zonder chassisnummer, serienummers, kilometers en instellingen.')}</span></div>
  </div>`;
}

/** Both cards. `connected` = an adapter is connected. */
export function GiuliaModules({ connected }) {
  const [st, setSt] = useState(null);
  const v = useStore(vehicle);
  const job = useLatestJob(['giulia_visit']);
  const running = !!job && job.state === 'running';
  useEffect(() => {
    let stop = false;
    get(`${BASE}/visit`).then((r) => { if (!stop) setSt(r); }).catch((e) => console.debug('giulia', e.message));
    return () => { stop = true; };
  }, [v && v.scanned_at, v && v.vin, job && job.state, connected]);
  if (!st || !st.applies) return null;
  const start = async () => { const j = await attempt(() => post(`${BASE}/visit`, {}, { timeout: 20000 })); if (j && j.id) jobs.set((x) => ({ ...x, [j.id]: j })); };
  const answer = async (id, a) => { const r = await attempt(() => post(`${BASE}/visit/answer`, { id, answer: a })); if (r) setSt(r); };
  const mods = st.modules;
  return html`
    <${Card} title=${t('Leer je {model} kennen', { model: st.model })} icon="check" sub=${t('Eén ronde die nakijkt wat jouw auto echt antwoordt')}>
      <div class="col" style="gap:12px">
        <p class="small muted" style="margin:0">${t('AutoCAN zoekt alle computers, leest de foutcodes, vraagt elke bekende waarde een keer en luistert een minuut mee. Er wordt niets gewijzigd. Zet het contact aan en laat de auto stilstaan. Het duurt enkele minuten.')}</p>
        ${job && job.state !== 'done' && html`<${JobCard} job=${job} />`}
        ${!running && html`<div><${Btn} kind=${st.visit ? '' : 'primary'} icon="play" onClick=${start} disabled=${!connected}>${st.visit ? t('Ronde opnieuw doen') : t('Begin de ronde')}<//></div>`}
        ${st.visit && !running && html`<${Report} v=${st.visit} mods=${mods} questions=${st.questions} onAnswer=${answer} />`}
      </div>
    <//>
    ${mods && mods.groups.length > 0 && html`<${Card} title=${t('Nog niet gezien')} icon="layers" sub=${t('Computers die een {model} kan hebben', { model: st.model })}>
      <div class="col" style="gap:12px">
        ${mods.groups.map((g) => html`<div class="col" key=${g.why_nl} style="gap:6px"><span class=${`small ${g.level === 'warn' ? 'c-warn' : ''}`}>${g.why_nl}</span>
          <${Fold} title=${tn('{n} computer', '{n} computers', g.modules.length)}><${Names} list=${g.modules.map((m) => html`${m.name_nl} <span class="faint">${[m.code, m.when_nl].filter(Boolean).join('. ')}</span>`)} /><//></div>`)}
        <${GatewayText} />
      </div>
    <//>`}`;
}
