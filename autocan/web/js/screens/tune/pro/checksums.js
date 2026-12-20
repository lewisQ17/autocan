// Tunen > Checksums: controleer de checksums van een beeld met een overgenomen open-source schema (VW_Flash, motronic-checksum,
// medc17-checksum-tool), corrigeer ze in een nieuw beeld (alleen de mens), reken een CRC of som uit over een gebied, en zie eerlijk
// welke familie wat heeft. Backend: autocan/tune/pro/checksums_routes.py. Niets hiervan is op een echte auto getest.
// Names live in names.js.
import { html, useState, useEffect } from '../../../lib.js';
import { Card, AsyncBtn, Note, Field, Status } from '../../../ui.js';
import { get, post } from '../../../api.js';
import { toast, errText, refreshTune } from '../common.js';

import { PRO_CHECKSUMS } from '../../../names.js';
import { t } from '../../../i18n.js';
const { N, SUPPORT } = PRO_CHECKSUMS;
const P = '/api/tune/checksums';
const LEVEL = { ja: 'ok', alleen_controle: 'warn', nee: 'off' };
const val = (e) => e.currentTarget.value;

function Checks({ rep }) {
  if (!rep) return null;
  return html`<div class="stack" data-cks-report>
    <${Note} level=${rep.ok ? 'ok' : 'warn'} title=${rep.ok ? t('Checksum klopt') : t('Niet bevestigd')}>${rep.text}<//>
    ${(rep.checks || []).length > 0 && html`<div class="tbl-wrap"><table class="tbl small">
      <thead><tr><th>${t('Controle')}</th><th>${t('Plaats / gebied')}</th><th>${t('Opgeslagen')}</th><th>${t('Berekend')}</th><th>${t('Uitslag')}</th></tr></thead>
      <tbody>${rep.checks.map((c, i) => html`<tr key=${i}><td>${c.name || `${c.block} #${c.index} ${c.algorithm}`}${c.source ? html`<div class="faint">${c.source}</div>` : ''}</td>
        <td class="mono">${c.area}</td><td class="mono">${c.stored ?? '–'}</td><td class="mono">${c.computed ?? '–'}</td>
        <td><${Status} level=${c.ok === true ? 'ok' : c.ok === false ? 'crit' : 'off'}>${c.ok === true ? t('Klopt') : c.ok === false ? t('Klopt niet') : t('Onbekend')}<//></td></tr>`)}</tbody></table></div>`}
    ${rep.source && html`<p class="small faint" style="margin:0">${t('Bron: {bron} ({licentie}).', { bron: rep.source, licentie: rep.licence })}</p>`}
  </div>`;
}

function ReportCard({ image, plugins }) {
  const [plugin, setPlugin] = useState('');
  const [rep, setRep] = useState(null);
  useEffect(() => setRep(null), [image && image.id]);
  if (!image) return html`<${Card} title=${t(N.title)} icon="shield" sub=${t(N.sub)}><p class="small muted">${t(N.noImage)}</p><//>`;
  const body = () => ({ image: image.id, ...(plugin ? { plugin } : {}) });
  const check = async () => setRep(await post(`${P}/report`, body(), { timeout: 60000 }));
  const fix = async () => {
    const r = await post(`${P}/fix`, body(), { timeout: 120000 });
    setRep(r.report);
    toast('ok', r.unchanged ? t('De checksum klopte al; er is niets veranderd.') : t(N.fixed));
    if (!r.unchanged) refreshTune();
  };
  return html`<${Card} title=${t(N.title)} icon="shield" sub=${t(N.sub)} id="tn-checksums">
    <div class="stack" data-tune-checksums>
      <${Note} level="info" title=${t('Eerlijk')}>${t(N.honest)}<//>
      <${Field} label=${t('Schema')}><select class="inp" value=${plugin} onChange=${(e) => setPlugin(val(e))}>
        <option value="">${t(N.auto)}</option>
        ${plugins.map((p) => html`<option key=${p.name} value=${p.name}>${p.name}${p.can_fix ? '' : ' (alleen controle)'}</option>`)}
      </select><//>
      <div class="row wrap" style="gap:8px"><${AsyncBtn} onClick=${check}>${t('Controleren')}<//>
        ${rep && !rep.ok && rep.can_fix !== false && rep.plugin !== 'none' && html`<${AsyncBtn} kind="primary" onClick=${fix}>${t('Corrigeren in een nieuw beeld')}<//>`}</div>
      <${Checks} rep=${rep} />
    </div>
  <//>`;
}

// v7: look for the checksum of an image by trying known families over likely ranges (autocan/tune/checksum_find.py). It only reads the
// images; a result is a hypothesis, never proof, and a signature block can never be recreated.
function FindCard({ image }) {
  const [res, setRes] = useState(null);
  const [budget, setBudget] = useState('30');
  const [saved, setSaved] = useState(null);
  useEffect(() => { setRes(null); setSaved(null); }, [image && image.id]);
  if (!image) return null;
  const hex = (n) => `0x${Number(n).toString(16).toUpperCase()}`;
  // Server: checksums/find and checksums/owner (tune/pro/checksums_routes.py), human only. An older server answers 404: say so plainly.
  const NOT_YET = t('Niet beschikbaar: deze AutoCAN-server is te oud voor checksum zoeken en bewaren.');
  const msg = (e) => (e && e.status === 404 ? NOT_YET : errText(e));
  const find = async () => {
    setSaved(null);
    try { setRes(await post(`${P}/find`, { image: image.id, budget_s: Math.max(1, Math.min(300, Number(budget) || 30)) }, { timeout: 330000 })); }
    catch (e) { setRes({ error: msg(e) }); }
  };
  const save = async (h) => {
    let r;
    try { r = await post(`${P}/owner`, { image: image.id, hypothesis: h, name: `${h.algorithm} ${hex(h.start)}-${hex(h.end)}`, confirm: true }); }
    catch (e) { toast('warn', msg(e)); return; }
    setSaved(r.name || t('Opgeslagen')); toast('ok', t('Opgeslagen als jouw eigen definitie. Zet ze aan bij Eigen methode en sleutel.'));
  };
  return html`<${Card} title=${t('Checksum zoeken')} icon="search" sub=${t('Welke som of CRC past bij dit beeld? AutoCAN probeert bekende soorten')} id="tn-checksum-find">
    <div class="stack" data-cks-find>
      <${Note} level="info" title=${t('Eerlijk')}>${t('Dit is zoeken, geen weten. Een uitslag is een voorstel. Hoe meer beelden je hebt van dezelfde motorcomputer (met kleine verschillen), hoe zekerder. Een handtekening (een groot blok van willekeurige bytes) kan niemand nagemaken en AutoCAN probeert het niet.')}<//>
      <div class="row wrap" style="gap:8px;align-items:end"><${Field} label=${t('Zoektijd (seconden)')}><input class="inp" inputmode="numeric" style="max-width:96px" value=${budget} onInput=${(e) => setBudget(val(e))} /><//>
        <${AsyncBtn} kind="primary" onClick=${find}>${t('Zoeken')}<//></div>
      ${res && res.error && html`<${Note} level="warn">${res.error}<//>`}
      ${res && !res.error && html`<div class="stack" data-cks-find-result>
        ${res.note_nl && html`<p class="small muted" style="margin:0">${res.note_nl}${res.complete === false ? ' De zoektijd was te kort om alles te proberen.' : ''}</p>`}
        ${(res.hypotheses || []).length === 0 ? html`<${Note} level="warn" title=${t('Niets gevonden')}>${t('Er past geen bekende checksum. Dat betekent niet dat er geen is.')}<//>`
          : html`<div class="tbl-wrap"><table class="tbl small"><thead><tr><th>${t('Soort')}</th><th>${t('Gebied')}</th><th>${t('Staat op')}</th><th>${t('Past bij')}</th><th></th></tr></thead>
            <tbody>${res.hypotheses.map((h, i) => html`<tr key=${i}><td>${h.algorithm}<div class="faint">${h.transform}, ${h.order}</div></td>
              <td class="mono">${hex(h.start)}\u2013${hex(h.end)}</td><td class="mono">${hex(h.store_at)}</td>
              <td>${t('{n} beelden', { n: h.matches })}${h.sterk ? ` ${t('(sterk)')}` : ` ${t('(zwak)')}`}<div class="faint">${t('{n} onafhankelijk', { n: h.independent })}</div></td>
              <td><${AsyncBtn} onClick=${() => save(h)}>${t('Bewaar als eigen definitie')}<//></td></tr>`)}</tbody></table></div>`}
        ${(res.signatures || []).map((s, i) => html`<${Note} key=${i} level="warn" title=${t('Handtekening')}>${hex(s.start)} (${t('{n} bytes', { n: s.length })}): ${s.text_nl}<//>`)}
        ${saved && html`<p class="small" style="margin:0">${t('Bewaard: {naam}.', { naam: saved })}</p>`}
      </div>`}
    </div>
  <//>`;
}

function CalcCard({ image, algos }) {
  const [o, setO] = useState({ algorithm: 'crc32_ieee', start: '0', end: '', init: '0' });
  const [res, setRes] = useState(null);
  if (!image) return null;
  const algo = algos.find((a) => a.id === o.algorithm);
  const go = async () => {
    try { setRes(await post(`${P}/calc`, { image: image.id, algorithm: o.algorithm, start: o.start, end: o.end || String(image.size), init: o.init })); }
    catch (e) { setRes({ error: errText(e) }); }
  };
  const set = (k) => (e) => setO({ ...o, [k]: val(e) });
  return html`<${Card} title=${t('Checksum-rekenmachine')} icon="code" sub=${t('CRC of som over een gebied (begin tot einde, einde niet inbegrepen)')} id="tn-checksum-calc">
    <div class="stack">
      <div class="grid" style="gap:8px">
        <${Field} label=${t('Algoritme')}><select class="inp" value=${o.algorithm} onChange=${set('algorithm')}>${algos.map((a) => html`<option key=${a.id} value=${a.id}>${a.label}</option>`)}</select><//>
        <${Field} label=${t('Begin (byte)')}><input class="inp" inputmode="numeric" value=${o.start} onInput=${set('start')} /><//>
        <${Field} label=${t('Einde (leeg = einde beeld)')}><input class="inp" inputmode="numeric" value=${o.end} onInput=${set('end')} /><//>
        ${algo && algo.init && html`<${Field} label=${t('Beginwaarde')}><input class="inp" value=${o.init} onInput=${set('init')} /><//>`}
      </div>
      <div><${AsyncBtn} onClick=${go}>${t('Uitrekenen')}<//></div>
      ${res && res.error && html`<${Note} level="crit">${res.error}<//>`}
      ${res && !res.error && html`<p class="small" style="margin:0" data-cks-calc><b class="mono">${res.hex}</b> ${t('over {n} bytes.', { n: res.bytes })} ${t(N.calcNote)}</p>`}
    </div>
  <//>`;
}

function CoverageCard({ rows }) {
  return html`<${Card} title=${t('Welke ECU, welke checksum')} icon="list" sub=${t('Wat AutoCAN kan, per familie')} id="tn-checksum-coverage">
    <div class="stack" data-cks-coverage>${rows.map((r) => html`<div class="li" key=${r.family}>
      <div class="grow"><b>${r.name}</b><div class="small muted">${r.notes_nl}</div>${r.licence && html`<div class="small faint">${r.source} · ${r.licence}</div>`}</div>
      <${Status} level=${LEVEL[r.checksum] || 'off'}>${SUPPORT[r.checksum] ? t(SUPPORT[r.checksum]) : r.checksum}<//></div>`)}</div>
  <//>`;
}

export default function ChecksumsPro({ image: given }) {
  const image = typeof given === 'string' ? { id: given } : given || null;   // an id alone still works (older callers)
  const [meta, setMeta] = useState(null);
  const [algos, setAlgos] = useState([]);
  const [err, setErr] = useState(null);
  useEffect(() => {
    get(P).then(setMeta).catch((e) => setErr(errText(e)));
    get(`${P}/algorithms`).then((r) => setAlgos(r.items || [])).catch(() => setAlgos([]));
  }, []);
  return html`<div class="stack" data-tune-pro-checksums>
    ${err && html`<${Note} level="warn" title=${t('Niet te lezen')}>${err}<//>`}
    <${ReportCard} image=${image} plugins=${(meta && meta.plugins) || []} />
    <${FindCard} image=${image} />
    <${CalcCard} image=${image} algos=${algos} />
    ${meta && html`<${CoverageCard} rows=${meta.coverage || []} />`}
  </div>`;
}
