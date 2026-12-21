// Tunen > Signalen ontdekken: find out what an unknown manufacturer value (a DID) might be, from evidence. Read-only towards the car.
// The backend (autocan/tune/pro/discover.py) records candidate DIDs next to known signals and correlates them; this page only shows the
// evidence and lets the human confirm. A match is a clue, not a proof; nothing has been tested on a real car.
// Names live in names.js.
import { html, useState, useEffect } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Empty, Field, Status, Disclosure } from '../../../ui.js';
import { get, post, toast, errText } from '../../../api.js';
import { dateTime } from '../../../format.js';

import { PRO_SIGNALS } from '../../../names.js';
import { t } from '../../../i18n.js';
import { decSep } from '../../../i18n-data.js';
const { LEVEL, KIND, NOT_TESTED } = PRO_SIGNALS;
const P = '/api/tune/pro/discover';
const val = (e) => e.currentTarget.value;
const f2 = (v) => (v == null ? '—' : String(Math.round(v * 100) / 100).replace('.', decSep()));
const run = async (fn, ok) => { try { await fn(); if (ok) toast('ok', ok); return true; } catch (e) { toast('error', errText(e)); return false; } };
const useData = (path) => {
  const [s, set] = useState({ data: null, error: null, tick: 0 });
  useEffect(() => { let on = true; get(path).then((d) => on && set((o) => ({ ...o, data: d, error: null }))).catch((e) => on && set((o) => ({ ...o, error: errText(e) }))); return () => { on = false; }; }, [path, s.tick]);
  return [s, () => set((o) => ({ ...o, tick: o.tick + 1 }))];
};

function Evidence({ p }) {
  const e = p.evidence;
  return html`<div class="muted" style="font-size:.85em;line-height:1.5">
    <div>${t('Samenhang r = {r} ({n} metingen), rang-samenhang {sp}, veranderingen {dr}, helften {h1} / {h2}', { r: f2(e.r), n: e.n, sp: f2(e.spearman), dr: f2(e.r_diff), h1: f2(e.r_half?.[0]), h2: f2(e.r_half?.[1]) })}${e.lag_s ? `, ${t('vertraging {s} s', { s: f2(e.lag_s) })}` : ''}.</div>
    ${e.fit ? html`<div>${t('Omrekening: {label} ≈ {a} × ruwe waarde {teken} {b} (R² {r2}, afwijking {rmse} {unit}).', { label: p.matches_label, a: f2(e.fit.a), teken: e.fit.b < 0 ? '−' : '+', b: f2(Math.abs(e.fit.b)), r2: f2(e.fit.r2), rmse: f2(e.fit.rmse), unit: p.unit })}</div>` : null}
    ${e.event?.d_candidate != null ? html`<div>${t('Vol-gas-vergelijking: DID {did}, {label} {ref} (effectgrootte; zelfde richting: {zelfde}).', { did: f2(e.event.d_candidate), label: p.matches_label, ref: f2(e.event.d_reference), zelfde: e.event.same_direction ? t('ja') : t('nee') })}</div>` : null}
    ${e.knock ? html`<div>${t('Klop-gebeurtenissen: {n}, groepen {g}', { n: e.knock.events, g: e.knock.clusters })}${e.knock.effect_size_d != null ? `, ${t('verschil {v} (gecorrigeerd voor toerental en belasting)', { v: f2(e.knock.effect_size_d) })}` : ''}.</div>` : null}
    ${(p.held_back_by || []).map((w) => html`<div>${t('Houdt de zekerheid terug: {reden}.', { reden: w })}</div>`)}
    ${p.group_hint_nl ? html`<div>${p.group_hint_nl}</div>` : null}
    ${e.ambiguous_with ? html`<div>${t('Kan ook {naam} zijn.', { naam: e.ambiguous_with })}</div>` : null}
  </div>`;
}

function Proposal({ p, onChanged }) {
  const [name, setName] = useState('');
  const [low, setLow] = useState(false);
  const [lvl, lbl] = LEVEL[p.confidence] || LEVEL.geen;
  const isLow = p.confidence === 'laag' || p.confidence === 'geen';
  const confirm = () => run(async () => { await post(`${P}/proposals/${p.id}/confirm`, { confirm: true, name, ...(low ? { accept_low: true } : {}) }); onChanged(); }, t('Signaal bewaard als eigen PID. Je vindt het ook onder "Bevestigd".'));
  return html`<${Card} title=${`DID ${p.did}: ${KIND[p.kind] ? t(KIND[p.kind]) : ''} ${p.matches_label}`} sub=${p.interp_label}>
    <${Status} level=${lvl}>${t('Zekerheid {niveau}', { niveau: t(lbl) })}<//>
    <p>${p.text_nl}</p>
    <${Evidence} p=${p} />
    ${p.status === 'voorstel' ? html`
      <div class="row wrap" style="gap:.5rem;margin-top:.6rem;align-items:flex-end">
        <${Field} label=${t('Naam (kleine letters, cijfers, _)')}><input class="inp" type="text" value=${name} onInput=${(e) => setName(val(e).toLowerCase())} placeholder=${t('bijv. boost_ecm')} /><//>
        ${isLow ? html`<label><input type="checkbox" checked=${low} onChange=${(e) => setLow(e.currentTarget.checked)} /> ${t('Lage zekerheid: ik heb dit zelf gecontroleerd')}</label>` : null}
        <${AsyncBtn} kind="primary" disabled=${!name || (isLow && !low) || !p.expression} onClick=${confirm}>${t('Bevestigen')}<//>
        <${Btn} onClick=${() => run(async () => { await post(`${P}/proposals/${p.id}/reject`, {}); onChanged(); }, t('Voorstel afgewezen.'))}>${t('Afwijzen')}<//>
      </div>` : html`<p class="muted">${t('Status: {status}', { status: p.status })}${p.confirmed_as ? ` (${p.confirmed_as})` : ''}</p>`}
  <//>`;
}

function Requests({ onChanged }) {
  const [s, reload] = useData(`${P}/requests`);
  const items = (s.data?.items || []).filter((q) => q.status === 'wacht');
  if (!items.length) return null;
  const decide = (q, what) => run(async () => { await post(`${P}/requests/${q.id}/${what}`, what === 'approve' ? { confirm: true } : {}); reload(); onChanged(); }, what === 'approve' ? t('Goedgekeurd en bewaard.') : t('Geweigerd.'));
  return html`<${Card} title=${t('Verzoeken van de AI')} sub=${t('Er wordt niets bewaard voor jij goedkeurt.')}>
    ${items.map((q) => html`<div class="card-row" style="margin-bottom:.6rem">
      <strong>${q.name}</strong> (${t('{door}, zekerheid {niveau}', { door: q.by, niveau: q.confidence })})<div>${q.summary}</div><div class="muted">${t('Reden: {reden}', { reden: q.reason })}</div>
      <div class="row wrap" style="gap:.5rem;margin-top:.4rem"><${AsyncBtn} kind="primary" onClick=${() => decide(q, 'approve')}>${t('Goedkeuren')}<//><${Btn} onClick=${() => decide(q, 'reject')}>${t('Weigeren')}<//></div>
    </div>`)}
  <//>`;
}

export function DiscoverScreen() {
  const [st, reloadSt] = useData(`${P}/status`);
  const [props, reloadProps] = useData(`${P}/proposals`);
  const [conf, reloadConf] = useData(`${P}/confirmed`);
  const [f, setF] = useState({ ecu: '', dids: '', hz: '1' });
  const [trace, setTrace] = useState('');
  const [analysis, setAnalysis] = useState(null);
  const status = st.data;
  const rec = status?.recording;
  useEffect(() => { if (!rec?.active) return undefined; const id = setInterval(reloadSt, 3000); return () => clearInterval(id); }, [rec?.active]);
  const all = () => { reloadSt(); reloadProps(); reloadConf(); };
  const dids = f.dids.split(/[\s,;]+/).filter(Boolean);
  const start = () => run(async () => { await post(`${P}/record/start`, { ecu: f.ecu, dids, per_did_hz: Number(f.hz.replace(',', '.')) }); reloadSt(); }, t('Opname gestart. Rijd nu een paar rustige stukken en een paar vol-gas-trekken (veilig en legaal).'));
  const stop = () => run(async () => { await post(`${P}/record/stop`, {}); reloadSt(); }, t('Opname gestopt en bewaard.'));
  const probe = () => run(async () => { await post(`${P}/probe`, { ecu: f.ecu, dids }); }, t('Verkenning gestart (alleen lezen, bij stilstand). Het resultaat staat in de taken.'));
  const analyse = () => run(async () => { setAnalysis(await post(`${P}/analyse`, { trace }, { timeout: 120000 })); reloadProps(); reloadSt(); });
  if (st.error) return html`<${Note} level="warn">${st.error}<//>`;
  if (!status) return html`<${Note}>${t('Laden…')}<//>`;
  return html`<div class="stack">
    <${Note} level="info" title=${t('Signalen ontdekken')}><span>${t(NOT_TESTED)} ${t('Alles is alleen-lezen (dienst 0x22). De motorcomputer lees je in stukken van hoogstens {n} DID\'s, traag.', { n: status.limits.max_window })}</span><//>
    <${Requests} onChanged=${all} />
    <${Card} title=${t('1. Kandidaat-DID\'s opnemen')} sub=${t('Hoogstens {n} tegelijk, hoogstens {hz} keer per seconde per DID.', { n: status.limits.max_candidates, hz: status.limits.max_per_did_hz })}>
      <div class="row wrap" style="gap:.5rem;align-items:flex-end" data-discover-form>
        <${Field} label=${t('Module')}>${(status.modules || []).length
          ? html`<select class="inp" data-discover-module value=${f.ecu} onChange=${(e) => setF({ ...f, ecu: val(e) })}><option value="">${t('Kies een module uit de scan')}</option>
              ${status.modules.map((m) => html`<option key=${m.key} value=${m.key}>${m.name} (${m.key})${m.critical ? ' · motor/veiligheid: alleen jij' : ''}</option>`)}</select>`
          : html`<span class="small muted" data-discover-noscan>${t('Nog geen modules: doe eerst een scan (Auto > Scannen).')}</span>`}<//>
        <${Field} label=${t('DID\'s (hex, gescheiden door spatie)')} cls="grow"><input class="inp" type="text" value=${f.dids} onInput=${(e) => setF({ ...f, dids: val(e) })} placeholder="1A2B 1A2C" /><//>
        <${Field} label=${t('Per DID (Hz)')}><input class="inp num" type="text" inputmode="decimal" value=${f.hz} onInput=${(e) => setF({ ...f, hz: val(e) })} style="width:5rem" /><//>
      </div>
      <div class="row wrap" style="gap:.5rem;margin-top:.6rem">
        ${rec?.active ? html`<${AsyncBtn} kind="primary" onClick=${stop}>${t('Stop ({n} metingen)', { n: rec.rows })}<//>` : html`<${AsyncBtn} kind="primary" disabled=${!f.ecu || !dids.length} onClick=${start}>${t('Opname starten')}<//>`}
        <${AsyncBtn} disabled=${!f.ecu || !dids.length || rec?.active} onClick=${probe}>${t('Eerst verkennen (stilstand)')}<//>
      </div>
      ${rec?.stopped_reason && !rec.active ? html`<p class="muted">${rec.stopped_reason}</p>` : null}
    <//>
    <${Card} title=${t('2. Analyseren')} sub=${t('Vergelijkt elke DID met de bekende signalen uit dezelfde opname.')}>
      ${status.traces.length ? html`
        <div class="row wrap" style="gap:.5rem;align-items:flex-end">
          <${Field} label=${t('Opname')} cls="grow"><select class="inp" value=${trace} onChange=${(e) => setTrace(val(e))}><option value="">${t('Kies…')}</option>${status.traces.map((tr) => html`<option value=${tr.id}>${tr.name || tr.id} · ${t('{n} metingen', { n: tr.rows })} · ${tr.dids.join(' ')}</option>`)}</select><//>
          <${AsyncBtn} kind="primary" disabled=${!trace} onClick=${analyse}>${t('Analyseren')}<//>
        </div>` : html`<${Empty} title=${t('Nog geen opnames')}>${t('Neem eerst een paar DID\'s op.')}<//>`}
      ${analysis ? html`<${Disclosure} summary=${`${analysis.proposals.length} voorstellen, ${analysis.skipped.length} zonder duiding`} defaultOpen>
        ${analysis.notes.map((n) => html`<${Note} level="warn">${n}<//>`)}
        ${analysis.skipped.map((s) => html`<div class="muted">${t('DID {did}: {reden}', { did: s.did, reden: s.reason })}</div>`)}
      <//>` : null}
    <//>
    <h3>${t('Voorstellen')}</h3>
    ${(props.data?.items || []).length ? props.data.items.map((p) => html`<${Proposal} key=${p.id} p=${p} onChanged=${all} />`) : html`<${Empty} title=${t('Nog geen voorstellen')}>${t('Na een analyse staan ze hier met het bewijs erbij.')}<//>`}
    <${Card} title=${t('Bevestigd')} sub=${t('Deze signalen staan als eigen PID klaar en kunnen mee in de logger.')}>
      ${(conf.data?.items || []).length ? conf.data.items.map((c) => html`<div>${t('{naam}: DID {did}, zekerheid {niveau}', { naam: c.name, did: c.did, niveau: c.confidence })}</div>`) : html`<p class="muted">${t('Nog niets bevestigd.')}</p>`}
      ${(conf.data?.log_dids || []).length ? html`<${Disclosure} summary=${t('Voor de logger-instelling (dids)')}><pre style="white-space:pre-wrap">${JSON.stringify(conf.data.log_dids, null, 1)}</pre><//>` : null}
    <//>
  </div>`;
}

export default DiscoverScreen;
