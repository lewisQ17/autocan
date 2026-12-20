// Sits at the top of Functies (samenvoegplan M1; it used to be on Thuis). "Wat weet AutoCAN over jouw auto?" Per area what the repository holds for this make (extra values, CAN files, code explanations,
// functions), in plain Dutch, with an honest "nothing for your make yet, this still works" line. Data: GET /api/car (session/carinfo.py).
import { html, useState, useEffect } from '../lib.js';
import { useStore } from '../store.js';
import { appState, get } from '../api.js';
import { Card, Status } from '../ui.js';
import { t } from '../i18n.js';

const LOOK = { ja: ['ok', 'checkCircle'], beperkt: ['info', 'info'], nee: ['off', 'minusCircle'], onbekend: ['off', 'minusCircle'] };
const WORD = () => ({ ja: 'Ja', beperkt: t('Gedeeltelijk'), nee: t('Nog niet'), onbekend: t('Nog onbekend') });

export function CarKnowledge({ title, onlyWhenConnected = false }) {
  const make = useStore(appState, (s) => (s && s.car && s.car.make) || null);
  const vin = useStore(appState, (s) => (s && s.vehicle && s.vehicle.vin) || null);
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let stop = false;
    const load = async () => {
      try { const r = await get('/api/car', { timeout: 8000 }); if (!stop) { setData(r); setError(null); } }
      catch (e) { if (!stop) setError(e); }
    };
    load();
    const id = setInterval(load, 20000);
    return () => { stop = true; clearInterval(id); };
  }, [make, vin, connected]);
  if (!data && !error) return null;
  if (onlyWhenConnected && !connected) return null;
  if (!data) {
    return html`<${Card} title=${title || t('Wat AutoCAN over jouw auto weet')} icon="info"><p class="small muted" style="margin:0">${t('Dit lukte nu niet')}: ${error && error.message ? error.message : t('onbekende fout')}. ${t('Probeer het later opnieuw')}.</p><//>`;
  }
  const name = data.make ? [data.make, data.model].filter(Boolean).join(' ') : null;
  return html`<${Card} id="car-knowledge" title=${title || (name ? t('Wat AutoCAN over jouw {name} weet', { name }) : t('Wat AutoCAN over jouw auto weet'))} icon="info" sub=${data.summary_nl}>
    <div class="list">${(data.rows || []).map((r) => {
      const [lvl, icon] = LOOK[r.state] || LOOK.onbekend;
      return html`<div class="li" key=${r.key} style="padding-left:0;padding-right:0;align-items:flex-start">
        <span class="grow col" style="gap:3px;min-width:0"><span class="t">${r.title_nl}</span><span class="s">${r.text_nl}</span></span>
        <${Status} level=${lvl} icon=${icon}>${WORD()[r.state] || r.state}<//></div>`;
    })}</div>
    ${(data.notes_nl || []).map((n, i) => html`<p class="small muted" style="margin:10px 0 0" key=${i}>${n}</p>`)}
    <p class="tiny faint" style="margin:10px 0 0">${data.disclaimer_nl}</p>
  <//>`;
}
