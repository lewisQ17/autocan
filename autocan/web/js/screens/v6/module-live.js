// Module tab Live: read a few values (DIDs) of this one module once per second and draw them. Combining modules lives in Eigen displays.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import { useExpert } from '../../widgets.js';
import { LiveChart } from '../../charts.js';
import { CHART_COLORS } from '../../format.js';
import { identRows, parseDidList, didLabel, didNumber } from './model.js';
import { api, Sec, ErrorLine, enc, go } from './common.js';

const MAX = 8;
const explain = () => t('Hier lees je waarden rechtstreeks uit deze ene module, één keer per seconde. Elke waarde staat in een genummerd vakje (bv. 0xF195). Getallen komen in de grafiek; tekst blijft in de tabel. Een waarde die we niet kunnen omrekenen tonen we ruw (hex), zonder te raden wat ze betekent. Waarden van meerdere modules samen? Gebruik Eigen displays.');

export function LiveTab({ mod }) {
  const expert = useExpert();
  const known = identRows(mod).filter((r) => Number.isInteger(r.did)).map((r) => ({ did: r.did, name: r.name }));
  const [chosen, setChosen] = useState(() => known.slice(0, 2).map((k) => k.did));
  const [typed, setTyped] = useState('');
  const [typedBad, setTypedBad] = useState([]);
  const [running, setRunning] = useState(false);
  const [err, setErr] = useState(null);
  const [vals, setVals] = useState({});
  const series = useRef(new Map());
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!running || !chosen.length) return undefined;
    let alive = true;
    let timer = null;
    const once = async () => {
      try {
        const r = await api.post(`/api/v6/modules/${enc(mod.key)}/dids/read`, { dids: chosen.map(didLabel) });
        if (!alive) return;
        const ts = Date.now() / 1000;
        const v = (r && r.values) || {};
        for (const did of chosen) {
          const k = didLabel(did).slice(2);
          const n = didNumber(v[k]);
          if (n === null) continue;
          const s = series.current.get(did) || { pts: [] };
          s.pts.push([ts, n]); if (s.pts.length > 120) s.pts.shift();
          series.current.set(did, s);
        }
        setVals(v); setErr(null); setTick((x) => x + 1);
      } catch (e) { if (alive) { setErr(e); setRunning(false); } return; }
      if (alive) timer = setTimeout(once, 1000);   // at most 1 Hz: the next request only after the answer
    };
    once();
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [running, chosen.join(','), mod.key]);

  useProps({ title: t('{name}: live', { name: mod.name }), explain_nl: explain(),
    groups: [{ h: t('Meting'), rows: [[t('Waarden'), String(chosen.length)], [t('Snelheid'), t('1 keer per seconde')], [t('Status'), running ? t('loopt') : t('gestopt')]] }] }, [mod.key, chosen.length, running]);

  const toggle = (did) => setChosen((c) => (c.includes(did) ? c.filter((x) => x !== did) : c.length >= MAX ? c : [...c, did]));
  const addTyped = () => {
    const { dids, bad } = parseDidList(typed);
    setTypedBad(bad);
    setChosen((c) => [...c, ...dids.filter((d) => !c.includes(d))].slice(0, MAX));
    if (!bad.length) setTyped('');
  };
  const name = (did) => (known.find((k) => k.did === did) || {}).name || didLabel(did);
  const chart = chosen.filter((d) => series.current.get(d)).map((d, i) => ({ key: didLabel(d), label: name(d), unit: name(d), colour: CHART_COLORS[i % CHART_COLORS.length], pts: series.current.get(d).pts }));

  return html`<div class="v6-pane v6-live">
    <${Sec} title=${t('Live')} right=${html`<a href="#displays" onClick=${(e) => { e.preventDefault(); go('displays'); }}>${t('Combineer met andere modules')}</a>
      <button class=${`b-btn ${running ? '' : 'pri'}`} disabled=${!chosen.length} onClick=${() => setRunning(!running)}>${running ? t('Stoppen') : t('Starten')}</button>`}>
      <span>${t('{n} van max. {max} · 1 Hz', { n: chosen.length, max: MAX })}</span></${Sec}>
    <${ErrorLine} err=${err} />
    <div class="v6-live-grid">
      <div class="v6-live-pick">
        <div class="v6-sub">${t('Kies waarden')}</div>
        ${known.length ? known.map((k) => html`<label key=${k.did} class="b-field v6-check"><input type="checkbox" checked=${chosen.includes(k.did)} onChange=${() => toggle(k.did)} />
          <span>${k.name}</span><span class="mono d">${didLabel(k.did)}</span></label>`) : html`<p class="d">${t('Deze module gaf nog geen gekende waarden. Lees eerst de identificatie.')}</p>`}
        ${expert ? html`<div class="b-field"><label for="v6-did">${t('Eigen nummer (hex, Expert)')}</label>
          <div class="row"><input id="v6-did" class="mono" value=${typed} placeholder="F40C, 1001" onInput=${(e) => setTyped(e.currentTarget.value)} onKeyDown=${(e) => { if (e.key === 'Enter') addTyped(); }} />
          <button class="b-btn" onClick=${addTyped}>${t('Toevoegen')}</button></div>
          ${typedBad.length ? html`<p class="b-note err">${t('Geen geldig nummer: {lijst}. Gebruik 1 tot 4 hexcijfers.', { lijst: typedBad.join(', ') })}</p>` : null}</div>` : null}
        ${chosen.filter((d) => !known.some((k) => k.did === d)).map((d) => html`<label key=${d} class="b-field v6-check"><input type="checkbox" checked onChange=${() => toggle(d)} /><span class="mono">${didLabel(d)}</span></label>`)}
      </div>
      <div class="v6-live-main">
        <table class="b-t"><thead><tr><th>${t('Waarde')}</th><th>${t('Vakje')}</th><th class="r">${t('Nu')}</th><th>${t('Ruw')}</th></tr></thead><tbody>
          ${chosen.map((d) => { const v = vals[didLabel(d).slice(2)] || null; return html`<tr key=${d}><td>${name(d)}</td><td class="m">${didLabel(d)}</td>
            <td class="r m">${!v ? '—' : v.error_nl ? html`<span class="d">${v.error_nl}</span>` : (v.text != null ? v.text : didNumber(v) != null ? String(didNumber(v)) : '—')}</td>
            <td class="m d">${v && v.hex ? v.hex : ''}${v && v.hex && v.text == null && didNumber(v) == null ? ` ${t('(ruw, betekenis onbekend)')}` : ''}</td></tr>`; })}
        </tbody></table>
        <div class="v6-chart" data-tick=${tick}>${chart.length ? html`<${LiveChart} series=${chart} window=${60} height=${220} />`
          : html`<div class="b-empty">${running ? t('Wachten op getallen…') : t('Kies waarden en druk op Starten.')}</div>`}</div>
      </div>
    </div>
  </div>`;
}
