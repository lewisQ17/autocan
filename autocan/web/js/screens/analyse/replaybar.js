// Controls of the recording that is being replayed: pause, step, seek, range and speed.
import { html, useState, useEffect } from '../../lib.js';
import { get, post, attempt } from '../../api.js';
import { Card, Btn, Field } from '../../ui.js';
import { num } from '../../format.js';
import { t } from '../../i18n.js';

export function ReplayBar({ duration }) {
  const [st, setSt] = useState(null);
  const [range, setRange] = useState({ from: '', to: '' });
  useEffect(() => {
    let alive = true, timer = null;
    const poll = async () => {
      try { const r = await get('/api/v8/analyse/replay'); if (alive) setSt(r); } catch (e) { console.warn('replay', e.message); }
      if (alive) timer = setTimeout(poll, 500);
    };
    poll();
    return () => { alive = false; clearTimeout(timer); };
  }, []);
  if (!st || !st.active) return null;
  const send = async (action, value, to) => { const r = await attempt(() => post('/api/v8/analyse/replay', { action, value, to })); if (r) setSt(r); };
  const end = duration(st.recording) || Math.max(st.position, 1);
  const n = (s) => (s.trim() ? Number(s.replace(',', '.')) : null);
  const stopped = st.paused || st.finished;
  return html`<${Card} title=${t('Afspelen')} icon="play" sub=${st.recording}>
    <div class="col" style="gap:10px">
      <div class="row wrap" style="gap:8px;align-items:center">
        <${Btn} icon=${stopped ? 'play' : 'pause'} onClick=${() => send(stopped ? 'play' : 'pause')}>${stopped ? t('Verder') : t('Pauze')}<//>
        <${Btn} sm onClick=${() => send('step', 1)}>${t('1 bericht verder')}<//>
        <${Btn} sm onClick=${() => send('step', 100)}>${t('100 verder')}<//>
        <select class="inp" style="width:auto" aria-label=${t('snelheid')} value=${String(st.speed)} onChange=${(e) => send('speed', Number(e.currentTarget.value))}>
          ${['0.1', '0.5', '1', '2', '5', '10', '20'].map((x) => html`<option value=${x}>${x}×</option>`)}</select>
      </div>
      <label class="col" style="gap:2px"><span class="small muted">${t('Positie: {s} s', { s: num(st.position, 1) })}</span>
        <input type="range" min="0" max=${end} step="0.1" value=${st.position} onChange=${(e) => send('seek', Number(e.currentTarget.value))} /></label>
      <form class="row wrap" style="gap:8px;align-items:flex-end" onSubmit=${(e) => { e.preventDefault(); send('range', n(range.from), n(range.to)); }}>
        <${Field} label=${t('Van (s)')}><input class="inp mono" style="width:90px" inputmode="decimal" value=${range.from} onInput=${(e) => setRange({ ...range, from: e.currentTarget.value })} /><//>
        <${Field} label=${t('Tot (s)')}><input class="inp mono" style="width:90px" inputmode="decimal" value=${range.to} onInput=${(e) => setRange({ ...range, to: e.currentTarget.value })} /><//>
        <${Btn} sm type="submit">${t('Alleen dit stuk')}<//>
      </form>
    </div>
  <//>`;
}
