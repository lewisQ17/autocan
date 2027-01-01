// Module tab Foutcodes: codes of this one module with the 8 status bits, momentopname (freeze frame), extended data and wissen.
import { html, useState, useEffect } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t, tn, tc } from '../../i18n.js';
import { statusBits, hex2, clearState, autoAskClear } from './model.js';
import { useHashParam, setHashParam } from '../../nav.js';
import { api, useGet, Sec, StatusMark, ErrorLine, fmtTime, enc } from './common.js';

const SEV_MARK = { info: 'unknown', 'let op': 'warn', ernstig: 'err' };
const explain = () => t('Een foutcode is een melding die de module zelf bewaart als ze iets vreemds ziet. Bij elke code hoort een statusbyte: 8 vakjes die de module zelf invult (bv. "nu mislukt", "bevestigd", "lampje gevraagd"). Klik een code aan om de vakjes en de momentopname te zien: dat zijn de waarden (toerental, temperatuur …) op het moment dat de fout gebeurde.');

function bitsTable(byte) {
  return { h: t('Statusbits'), rows: statusBits(byte).map((b) => [`b${b.bit} ${b.name_nl}`, b.state_nl]) };
}

/** Under the fault codes of one module: what is building up, and which codes it can set. Nothing at all when the module does not tell. */
function DtcExtra({ mod, readAt }) {
  const res = useGet(readAt ? `/api/v9/networks/modules/${enc(mod.key)}/dtc-extra` : null, [readAt]);
  const d = res.data;
  if (!d) return null;
  const code = (x) => html`<td class="m">${x.code}${x.ftb !== '00' ? `-${x.ftb}` : ''}</td><td>${x.title_nl || html`<span class="d">${t('geen omschrijving')}</span>`}</td>`;
  return html`${d.building && d.building.length ? html`<${Sec} title=${t('In opbouw')}><span>${tn('{n} fout telt op', '{n} fouten tellen op', d.building.length)}</span><//>
      <p class="small muted" style="margin:4px 0">${t('De module telt hier fouten die ze ziet, maar die nog geen foutcode zijn. Bij 100% wordt het een foutcode.')}</p>
      <table class="b-t"><thead><tr><th>${t('Code')}</th><th>${t('Omschrijving')}</th><th>${t('Opgebouwd')}</th></tr></thead>
        <tbody>${d.building.map((x) => html`<tr key=${x.dtc_hex}>${code(x)}<td class="m">${x.percent}%</td></tr>`)}</tbody></table>` : null}
    ${d.supported && d.supported.length ? html`<details class="b-det" style="margin-top:10px"><summary>${tn('Deze module kan {n} foutcode melden', 'Deze module kan {n} foutcodes melden', d.supported_count)}</summary>
      <div class="b-scroll" style="max-height:320px"><table class="b-t"><thead><tr><th>${t('Code')}</th><th>${t('Omschrijving')}</th></tr></thead>
        <tbody>${d.supported.map((x) => html`<tr key=${x.dtc_hex}>${code(x)}</tr>`)}</tbody></table></div></details>` : null}`;
}

export function DtcTab({ mod }) {
  const res = useGet(`/api/v6/modules/${enc(mod.key)}/dtcs`);
  const [list, setList] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [sel, setSel] = useState(null);
  const [ask, setAsk] = useState(false);
  const [clearRes, setClearRes] = useState(null);
  useEffect(() => { if (res.data) setList(res.data); }, [res.data]);
  const cur = list || res.data;
  const dtcs = cur && cur.read_at ? cur.dtcs || [] : null;
  const d = dtcs ? dtcs.find((x) => x.dtc_hex === sel) || null : null;
  const cs = clearState(mod, dtcs ? cur : null);
  const wissen = useHashParam('wissen');
  const [handed, setHanded] = useState(false);
  useEffect(() => {   // toolbar/menu 'Foutcodes wissen' hands over with wissen=1: open the confirm step once, when clearing is allowed
    if (autoAskClear(wissen, cs, handed)) { setAsk(true); setHanded(true); setHashParam('wissen', null); }
  }, [wissen, cs.enabled, handed]);

  useProps(d ? {
    title: d.code, subtitle: d.title_nl,
    explain_nl: t('{uitleg} De statusbyte {byte} bestaat uit 8 vakjes die de module zelf invult; hieronder staat wat elk vakje zegt.', { uitleg: d.explain_nl || d.title_nl || t('Geen uitleg bekend voor deze code.'), byte: Number.isInteger(d.status) ? hex2(d.status) : t('(onbekend)') }),
    groups: [{ h: t('Foutcode'), rows: [[t('Code'), d.code, { mono: true }], [t('Module'), mod.name], [t('Statusbyte'), Number.isInteger(d.status) ? hex2(d.status) : t('onbekend'), { mono: true }], [t('Ernst'), d.severity ? t(d.severity) : t('onbekend')]] }, bitsTable(d.status)],
  } : { title: t('{name}: foutcodes', { name: mod.name }), explain_nl: explain(), groups: cur && cur.read_at ? [{ h: t('Gelezen'), rows: [[t('Tijd'), fmtTime(cur.read_at)], [t('Aantal'), String((cur.dtcs || []).length)], [t('Masker'), hex2(cur.mask)]] }] : [] },
  [mod.key, sel, cur && cur.read_at]);

  const read = async () => {
    setBusy(true); setErr(null);
    try { setList(await api.post(`/api/v6/modules/${enc(mod.key)}/dtcs/read`, {})); } catch (e) { setErr(e); }
    setBusy(false);
  };
  const clear = async () => {
    setBusy(true); setErr(null); setClearRes(null);
    try {
      const r = await api.post(`/api/v6/modules/${enc(mod.key)}/dtcs/clear`, {});
      setClearRes(r); setAsk(false); setSel(null);
      try { setList(await api.post(`/api/v6/modules/${enc(mod.key)}/dtcs/read`, {})); } catch (e) { setErr(e); }
    } catch (e) { setErr(e); setAsk(false); }
    setBusy(false);
  };

  return html`<div class="v6-pane v6-dtc">
    <${Sec} title=${t('Foutcodes')} right=${html`<button class="b-btn" disabled=${busy} onClick=${read}>${busy ? t('Bezig…') : t('Lezen')}</button>
      <button class="b-btn danger" disabled=${busy || !cs.enabled} title=${cs.why_nl} onClick=${() => setAsk(true)}>${tc('foutcodes', 'Wissen')}</button>`}>
      <span>${dtcs ? tn('{n} code', '{n} codes', dtcs.length) : t('nog niet gelezen')}</span>${cur && cur.read_at ? html`<span>${t('gelezen {tijd}', { tijd: fmtTime(cur.read_at) })}</span>` : null}
    </${Sec}>
    ${!cs.enabled && dtcs ? html`<div class="b-note info">${cs.why_nl}</div>` : null}
    ${ask ? html`<div class="b-note warn v6-confirm" role="alertdialog" aria-label=${t('Foutcodes wissen')}>
      <p>${t('Alle foutcodes van')} <b>${mod.name}</b> ${t('wissen? De momentopnames gaan ook weg. Een probleem dat er nog is, komt terug.')}</p>
      <div class="row"><button class="b-btn danger" disabled=${busy} onClick=${clear}>${t('Ja, wissen')}</button><button class="b-btn" onClick=${() => setAsk(false)}>${t('Annuleren')}</button></div>
    </div>` : null}
    ${clearRes ? html`<div class=${`b-note ${clearRes.cleared ? 'ok' : 'warn'}`} role="status">${clearRes.text_nl || (clearRes.cleared ? t('Gewist.') : t('Niet gewist.'))}</div>` : null}
    <${ErrorLine} err=${err || res.err} />
    ${dtcs === null ? html`<div class="b-empty">${t('Nog niet gelezen. Kies')} <b>${t('Lezen')}</b> ${t('om de foutcodes van deze module op te vragen.')}</div>`
      : !dtcs.length ? html`<div class="b-empty"><${StatusMark} kind="ok" label=${t('In orde')} /> ${t('Geen foutcodes in deze module.')}</div>`
      : html`<div class="b-scroll v6-dtc-list"><table class="b-t">
        <thead><tr><th></th><th>${t('Code')}</th><th>${t('Omschrijving')}</th><th>${t('Status')}</th><th>${t('Byte')}</th></tr></thead>
        <tbody>${dtcs.map((x) => html`<tr key=${x.dtc_hex} class=${sel === x.dtc_hex ? 'on' : ''} tabindex="0" aria-selected=${sel === x.dtc_hex}
          onClick=${() => setSel(x.dtc_hex)} onKeyDown=${(e) => { if (e.key === 'Enter') setSel(x.dtc_hex); }}>
          <td><${StatusMark} kind=${SEV_MARK[x.severity] || 'unknown'} label=${x.severity ? t(x.severity) : t('onbekend')} size=${12} /></td>
          <td class="m">${x.code}</td><td>${x.title_nl || html`<span class="d">${t('geen omschrijving')}</span>`}</td>
          <td>${statusText(x.status)}</td><td class="m">${Number.isInteger(x.status) ? hex2(x.status) : '?'}</td></tr>`)}</tbody>
      </table></div>`}
    ${d ? html`<${Detail} mod=${mod} d=${d} />` : null}
    <${DtcExtra} mod=${mod} readAt=${cur && cur.read_at} />
  </div>`;
}

function statusText(byte) {
  if (!Number.isInteger(byte)) return t('onbekend');
  const b = statusBits(byte);
  if (b[0].on) return t('Nu actief');
  if (b[3].on) return t('Bevestigd');
  if (b[2].on) return t('In afwachting');
  return t('Bewaard');
}

function Detail({ mod, d }) {
  const res = useGet(`/api/v6/modules/${enc(mod.key)}/dtcs/${enc(d.dtc_hex)}/detail`);
  const det = res.data;
  return html`<div class="v6-dtc-detail">
    <div class="v6-bits">
      <${Sec} title=${t('Statusbits')}><span class="mono">${Number.isInteger(d.status) ? hex2(d.status) : t('onbekend')}</span></${Sec}>
      <table class="b-bits">${statusBits(d.status).map((b) => html`<tr key=${b.bit} class=${b.on === null ? '' : b.on ? 'one' : 'zero'} title=${b.explain_nl}>
        <td>b${b.bit}</td><td>${b.name_nl}</td><td>${b.on === null ? '?' : b.on ? '1' : '0'}</td></tr>`)}</table>
    </div>
    <div class="v6-ff">
      <${Sec} title=${t('Momentopname')}><span>${d.code}</span></${Sec}>
      <${ErrorLine} err=${res.err} />
      ${res.loading && !det ? html`<div class="b-empty">${t('Laden…')}</div>` : null}
      ${det && det.note_nl ? html`<div class="b-note info">${det.note_nl}</div>` : null}
      ${det && (!det.snapshots || !det.snapshots.length) ? html`<div class="b-empty">${t('De module bewaarde geen momentopname bij deze code.')}</div>` : null}
      ${det ? (det.snapshots || []).map((s) => html`<div key=${s.record}><div class="v6-sub">${t('Record {n}', { n: s.record })}</div>
        <div class="b-ff">${(s.items || []).map((it, i) => html`<div key=${i}>${it.name_nl ? html`<span>${it.name_nl}</span><b>${it.value == null ? '—' : `${it.value}${it.unit ? ` ${it.unit}` : ''}`}</b>`
          : html`<span>${t('ruw, betekenis onbekend')}</span><b class="mono">${it.raw}</b>`}</div>`)}</div></div>`) : null}
      ${det && det.extended && det.extended.length ? html`<div class="v6-sub">${t('Uitgebreide gegevens')}</div>
        <table class="b-t"><thead><tr><th>${t('Record')}</th><th>${t('Naam')}</th><th>${t('Waarde')}</th></tr></thead><tbody>
        ${det.extended.map((x) => html`<tr key=${x.record}><td class="m">${hex2(x.record)}</td><td>${x.name_nl || html`<span class="d">${t('ruw, betekenis onbekend')}</span>`}</td>
          <td class="m">${x.value == null ? x.raw : String(x.value)}</td></tr>`)}</tbody></table>` : null}
      <p class="v6-more"><a href="#dtc">${t('Meer uitleg en oorzaken bij Foutcodes')}</a></p>
    </div>
  </div>`;
}

