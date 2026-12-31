// One record button on Mijn scherm: all live values to a file; playback of a file through the same tiles and graphs.
import { html, useState, useEffect } from '../../lib.js';
import { createStore, useStore } from '../../store.js';
import { get, post, del, attempt } from '../../api.js';
import { Btn, AsyncBtn } from '../../ui.js';
import { t } from '../../i18n.js';
import { sampleAt } from './pure.js';

const R = '/api/v8/obdx/record';
export const playback = createStore(null, 'playback');     // {name, series, t0, t1, at, playing}

/** The value of a key at the playback moment, shaped like a live signal; null when the file has none yet. */
export function playedSignal(p, key) {
  const s = p && p.series[key];
  const hit = s && sampleAt(s.pts, p.at);
  return hit ? { key, v: hit[1], u: s.unit, label: s.label, src: 'opname', t: hit[0] } : null;
}
export const playedPoints = (p, key) => ((p.series[key] || {}).pts || []).filter((x) => x[0] <= p.at && x[0] >= p.at - 900);

async function open(name) {
  const d = await attempt(() => get(`${R}/${name}`, { timeout: 60000 }));
  if (d && d.t0 != null) playback.set({ name, series: d.series, t0: d.t0, t1: d.t1, at: d.t0, playing: true });
}

export function RecordBar({ connected }) {
  const [st, setSt] = useState(null);
  const p = useStore(playback);
  const load = () => get(R).then(setSt, (e) => console.debug('opnames ophalen', e.message));
  useEffect(() => { load(); const id = setInterval(load, 3000); return () => clearInterval(id); }, []);
  useEffect(() => {
    if (!p || !p.playing) return undefined;
    const id = setInterval(() => {
      const c = playback.get();
      if (!c) return;
      const at = Math.min(c.t1, c.at + 0.25);
      playback.set({ ...c, at, playing: at < c.t1 });
    }, 250);
    return () => clearInterval(id);
  }, [p && p.playing, p && p.name]);
  useEffect(() => () => playback.set(null), []);
  if (!st) return null;
  const toggle = async () => { await attempt(() => post(`${R}/${st.running ? 'stop' : 'start'}`)); await load(); };
  const remove = async (name) => { await attempt(() => del(`${R}/${name}`)); playback.set(null); await load(); };
  return html`<div class="col" style="gap:8px">
    <div class="row wrap" style="gap:8px">
      <${AsyncBtn} sm icon=${st.running ? 'x' : 'activity'} kind=${st.running ? 'danger' : ''} disabled=${!connected && !st.running} onClick=${toggle}>${st.running ? t('Stop opnemen') : t('Alles opnemen')}<//>
      ${st.running && html`<span class="small muted num">${t('{n} metingen', { n: st.rows })}</span>`}
      ${st.files.length > 0 && html`<select class="inp" style="width:auto;height:34px" aria-label=${t('Opname afspelen')} value=${p ? p.name : ''}
        onChange=${(e) => { const n = e.currentTarget.value; if (n) open(n); else playback.set(null); }}>
        <option value="">${t('Opname afspelen…')}</option>${st.files.filter((f) => !(st.running && f.name === st.name)).map((f) => html`<option value=${f.name}>${f.name.replace('.csv', '')}</option>`)}</select>`}
    </div>
    ${p && html`<div class="row wrap" style="gap:8px">
      <${Btn} sm icon=${p.playing ? 'pause' : 'play'} onClick=${() => playback.set({ ...p, at: p.at >= p.t1 ? p.t0 : p.at, playing: !p.playing })}>${p.playing ? t('Pauze') : t('Afspelen')}<//>
      <input type="range" class="grow" min=${p.t0} max=${p.t1} step="0.1" value=${p.at} aria-label=${t('Moment in de opname')} onInput=${(e) => playback.set({ ...p, at: Number(e.currentTarget.value), playing: false })} />
      <span class="small num">${t('{n} s', { n: Math.round(p.at - p.t0) })}</span>
      <a class="btn sm" href=${`${R}/${p.name}/csv`} download>${t('Als CSV')}</a>
      <${Btn} sm kind="ghost danger" icon="trash" onClick=${() => remove(p.name)}>${t('Verwijderen')}<//>
      <${Btn} sm kind="ghost" onClick=${() => playback.set(null)}>${t('Terug naar live')}<//>
    </div>
    <p class="tiny faint" style="margin:0">${t('Je kijkt naar een opname, niet naar je auto.')}</p>`}
  </div>`;
}
