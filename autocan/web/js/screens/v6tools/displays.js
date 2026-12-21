// Eigen live-displays: kanalen uit meerdere modules, tabel + grafiek, opnemen, afspelen. Backend: service/displays.py.
import { html, useState, useEffect, useMemo } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t, tn } from '../../i18n.js';
import { useStore } from '../../store.js';
import { v6Live } from '../../api.js';
import { LiveChart } from '../../charts.js';
import { api, useGet, Sec, PageHead, Err, useAction, rowProps } from './common.js';
import { MAX_CHANNELS, MAX_REQ_PER_S, requestRate, seriesFromSamples, playbackIndex, fmtValue } from './model.js';
import { localeTag } from '../../i18n-data.js';

const COLOURS = ['var(--acc)', 'var(--ok)', 'var(--warn)', 'var(--err)', 'var(--dim)', 'var(--lock)'];
const newId = () => `c${Math.random().toString(36).slice(2, 8)}`;
const blank = () => ({ id: `d${Math.random().toString(36).slice(2, 8)}`, name: '', rate_hz: 2, layout: 'beide', channels: [] });
const newChannel = (mods) => ({ id: newId(), source: 'did', module_key: (mods[0] && mods[0].key) || '', did: '0x', label_nl: '', unit: '', scale: null });

function Editor({ d, setD, mods }) {
  const set = (i, patch) => setD({ ...d, channels: d.channels.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  return html`<div>
    <div class="b-ff"><label class="b-field">${t('Naam')} <input value=${d.name} onInput=${(e) => setD({ ...d, name: e.target.value })} /></label>
      <label class="b-field">${t('Keer per seconde')} <input type="number" min="1" max="10" value=${d.rate_hz} onInput=${(e) => setD({ ...d, rate_hz: Number(e.target.value) })} /></label>
      <label class="b-field">${t('Weergave')} <select value=${d.layout} onChange=${(e) => setD({ ...d, layout: e.target.value })}><option value="tabel">${t('Tabel')}</option><option value="grafiek">${t('Grafiek')}</option><option value="beide">${t('Beide')}</option></select></label></div>
    <p class=${requestRate(d) > MAX_REQ_PER_S ? 'b-note err' : 'd'}>${t('Belasting: {n} van {max} verzoeken per seconde.', { n: requestRate(d), max: MAX_REQ_PER_S })}</p>
    <table class="b-t"><thead><tr><th>${t('Naam')}</th><th>${t('Bron')}</th><th>${t('Module / signaal')}</th><th>DID</th><th>${t('Start')}</th><th>${t('Bytes')}</th><th>${t('Factor')}</th><th>${t('Afw.')}</th><th>${t('Eenheid')}</th><th></th></tr></thead><tbody>
      ${d.channels.map((c, i) => html`<tr key=${c.id}>
        <td><input value=${c.label_nl} onInput=${(e) => set(i, { label_nl: e.target.value })} /></td>
        <td><select value=${c.source} onChange=${(e) => set(i, { source: e.target.value })}><option value="did">${t('DID van module')}</option><option value="signal">${t('Signaal')}</option><option value="pid">PID</option></select></td>
        <td>${c.source === 'did' ? html`<select value=${c.module_key} onChange=${(e) => set(i, { module_key: e.target.value })}>${mods.map((m) => html`<option value=${m.key}>${m.name}</option>`)}</select>`
    : html`<input value=${c.signal_key || ''} placeholder=${t('bijv. speed')} onInput=${(e) => set(i, { signal_key: e.target.value })} />`}</td>
        <td>${c.source === 'did' && html`<input class="mono" size="7" value=${c.did} onInput=${(e) => set(i, { did: e.target.value })} />`}</td>
        <td><input type="number" size="3" disabled=${!c.scale} value=${c.scale ? c.scale.start : ''} onInput=${(e) => set(i, { scale: { ...c.scale, start: Number(e.target.value) } })} /></td>
        <td><input type="number" size="3" disabled=${!c.scale} value=${c.scale ? c.scale.len : ''} onInput=${(e) => set(i, { scale: { ...c.scale, len: Number(e.target.value) } })} /></td>
        <td><input type="number" step="any" disabled=${!c.scale} value=${c.scale ? c.scale.factor : ''} onInput=${(e) => set(i, { scale: { ...c.scale, factor: Number(e.target.value) } })} /></td>
        <td><input type="number" step="any" disabled=${!c.scale} value=${c.scale ? c.scale.offset : ''} onInput=${(e) => set(i, { scale: { ...c.scale, offset: Number(e.target.value) } })} /></td>
        <td><input size="5" value=${c.unit || ''} onInput=${(e) => set(i, { unit: e.target.value })} /></td>
        <td><label class="d"><input type="checkbox" checked=${!!c.scale} onChange=${(e) => set(i, { scale: e.target.checked ? { start: 0, len: 1, signed: false, factor: 1, offset: 0 } : null })} /> ${t('schaal')}</label>
          <button class="b-btn ghost" onClick=${() => setD({ ...d, channels: d.channels.filter((_, j) => j !== i) })} aria-label=${t('Kanaal verwijderen')}>${t('Weg')}</button></td></tr>`)}</tbody></table>
    <button class="b-btn" disabled=${d.channels.length >= MAX_CHANNELS} onClick=${() => setD({ ...d, channels: [...d.channels, newChannel(mods)] })}>${t('Kanaal toevoegen')}</button>
  </div>`;
}

function Live({ d, samples }) {
  const last = samples[samples.length - 1];
  const series = useMemo(() => seriesFromSamples(d, samples).map((s, i) => ({ ...s, colour: COLOURS[i % COLOURS.length] })), [samples.length, d.id]);
  return html`<div>
    ${d.layout !== 'grafiek' && html`<table class="b-t"><tbody>${d.channels.map((c) => html`<tr key=${c.id}><td>${c.label_nl}</td>
      <td class="num">${last ? fmtValue(last.values[c.id], c.unit) : '\u2013'}</td><td class="d">${last && last.errors && last.errors[c.id] || ''}</td></tr>`)}</tbody></table>`}
    ${d.layout !== 'tabel' && html`<${LiveChart} series=${series} window=${60} height=${220} />`}
  </div>`;
}

export function DisplaysScreen() {
  const qs = new URLSearchParams((location.hash.split('?')[1]) || '');
  const list = useGet('/api/v6/displays');
  const topo = useGet('/api/v6/topology');
  const recs = useGet('/api/v6/displays/recordings');
  const act = useAction();
  const [d, setD] = useState(null);
  const [edit, setEdit] = useState(false);
  const [running, setRunning] = useState(false);
  const [recording, setRecording] = useState(false);
  const [samples, setSamples] = useState([]);
  const [play, setPlay] = useState(null);
  const [pos, setPos] = useState(0);
  const live = useStore(v6Live);
  const mods = ((topo.data && topo.data.modules) || []).filter((m) => m.tx_id != null);

  useEffect(() => { const id = qs.get('id'); const f = list.data && list.data.items.find((x) => x.id === id); if (f && !d) setD(f); }, [list.data]);
  useEffect(() => {
    if (d && live && live.display_id === d.id && running) setSamples((s) => [...s.slice(-300), live]);
  }, [live]);

  useProps({
    title: d ? d.name || t('Nieuw display') : t('Eigen displays'),
    explain_nl: t('Een display laat waarden zien die jij zelf kiest, ook uit verschillende modules tegelijk. Je geeft per waarde aan welk nummer (DID) en hoe het getal uit de bytes komt. Zonder schaal zie je de ruwe hex. AutoCAN leest alleen; opnemen kan en afspelen daarna ook. Samen maximaal 20 verzoeken per seconde.'),
    groups: d ? [{ h: t('Display'), rows: [[t('Kanalen'), String(d.channels.length)], [t('Snelheid'), t('{n} per s', { n: d.rate_hz })], [t('Belasting'), `${requestRate(d)} / ${MAX_REQ_PER_S}`]] }] : [],
  }, [d && d.id, d && d.channels.length, d && d.rate_hz]);

  const save = () => act.run(async () => { const x = await api.put(`/api/v6/displays/${d.id}`, d); setD(x); setEdit(false); list.reload(); });
  const del = () => act.run(async () => { await api.del(`/api/v6/displays/${d.id}`); setD(null); list.reload(); });
  const start = () => act.run(async () => { setSamples([]); await api.post(`/api/v6/displays/${d.id}/start`, {}); setRunning(true); });
  const stop = () => act.run(async () => { await api.post(`/api/v6/displays/${d.id}/stop`, {}); setRunning(false); setRecording(false); recs.reload(); });
  const rec = () => act.run(async () => { await api.post(`/api/v6/displays/${d.id}/record/${recording ? 'stop' : 'start'}`, {}); setRecording(!recording); recs.reload(); });
  const open = (rid) => act.run(async () => { const r = await api.get(`/api/v6/displays/recordings/${rid}`); setPlay(r); setD(r.display); setPos(0); });
  const pi = play ? playbackIndex(play.samples, play.samples.length ? play.samples[0].t + pos : 0) : -1;
  const t0 = play && play.samples.length ? play.samples[0].t : 0;
  const span = play && play.samples.length ? play.samples[play.samples.length - 1].t - t0 : 0;

  return html`<div class="b-scroll v6t">
    <${PageHead} title=${t('Eigen displays')} sub=${t('Stel je eigen scherm samen met de waarden die jij wilt volgen, live of uit een opname.')}>
      <button class="b-btn" onClick=${() => { setD(blank()); setEdit(true); setPlay(null); }}>${t('Nieuw display')}</button><//>
    <${Err} e=${act.err || list.err} />
    ${!d && list.data && !(list.data.items || []).length && html`<p class="b-empty">${t('Je hebt nog geen eigen display. Maak er een en kies de waarden die je samen wilt zien.')}</p>`}
    <table class="b-t"><tbody>${((list.data && list.data.items) || []).map((x) => html`<tr key=${x.id} class=${d && x.id === d.id ? 'on' : ''} ...${rowProps(() => { setD(x); setPlay(null); setEdit(false); setSamples([]); })}>
      <td>${x.name}</td><td class="d">${tn('{n} kanaal', '{n} kanalen', x.channels.length)}</td><td class="d">${t('{n} per s', { n: x.rate_hz })}</td></tr>`)}</tbody></table>
    ${d && html`<div>
      <${Sec} title=${d.name || t('Nieuw display')} right=${html`<span>
        ${!play && !running && html`<button class="b-btn pri" disabled=${act.busy || edit || !d.channels.length} onClick=${start}>${t('Start')}</button>`}
        ${running && html`<button class="b-btn" onClick=${stop}>${t('Stop')}</button><button class="b-btn" onClick=${rec}>${recording ? t('Opname stoppen') : t('Opnemen')}</button>`}
        <button class="b-btn" onClick=${() => setEdit(!edit)}>${edit ? t('Sluiten') : t('Bewerken')}</button></span>`} />
      ${edit && html`<div><${Editor} d=${d} setD=${setD} mods=${mods} />
        <button class="b-btn pri" disabled=${act.busy || !d.name.trim() || !d.channels.length} onClick=${save}>${t('Bewaren')}</button>
        <button class="b-btn danger" onClick=${del}>${t('Verwijderen')}</button></div>`}
      ${!edit && !play && html`<${Live} d=${d} samples=${samples} />`}
      ${play && html`<div><p class="d">${t('Afspelen van een opname ({n} metingen).', { n: play.samples.length })}</p>
        <input type="range" min="0" max=${span} step="0.1" value=${pos} onInput=${(e) => setPos(Number(e.target.value))} aria-label=${t('Tijd in de opname')} />
        <${Live} d=${d} samples=${play.samples.slice(0, Math.max(pi + 1, 0))} /></div>`}
    </div>`}
    <${Sec} title=${t('Opnames')} />
    ${recs.data && !(recs.data.items || []).length && html`<p class="b-empty">${t('Nog geen opnames. Start een display en druk op Opnemen.')}</p>`}
    <table class="b-t"><tbody>${((recs.data && recs.data.items) || []).map((r) => html`<tr key=${r.id} ...${rowProps(() => open(r.id))}><td>${r.name}</td><td class="d">${new Date(r.started * 1000).toLocaleString(localeTag())}</td></tr>`)}</tbody></table>
  </div>`;
}
