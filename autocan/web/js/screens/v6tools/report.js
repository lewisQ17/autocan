// Voor/na-werkplaatsrapport: starten, afsluiten, voorbeeld, afdrukken. Backend: service/report.py.
import { html, useState } from '../../lib.js';
import { t } from '../../i18n.js';
import { saveBlob } from '../../widgets.js';
import { useProps } from '../../shell/props.js';
import { api, useGet, Sec, PageHead, Err, useAction, when, rowProps } from './common.js';
import { reportDiff } from './model.js';

export function ReportScreen() {
  const qs = new URLSearchParams((location.hash.split('?')[1]) || '');
  const list = useGet('/api/v6/reports');
  const [sel, setSel] = useState(qs.get('id') || null);
  const rep = useGet(sel ? `/api/v6/report/${sel}` : null);
  const act = useAction();
  const [label, setLabel] = useState('');
  const r = rep.data;
  const diff = r ? reportDiff(r.before, r.after) : null;

  useProps({
    title: r ? t('Rapport: {label}', { label: r.label }) : t('Werkplaatsrapport'),
    explain_nl: t('Een rapport laat zien hoe de auto er voor en na het werk bij stond: de foutcodes, de accu en wat AutoCAN gedaan heeft. Het chassisnummer staat er half afgeschermd in. Je kunt het afdrukken of als pdf bewaren via het afdrukvenster van je browser.'),
    groups: r ? [{ h: t('Rapport'), rows: [[t('Auto'), r.car_nl], [t('Chassisnummer'), r.vin_masked, { mono: true }], [t('Gestart'), when(r.started)], [t('Afgesloten'), when(r.finished)]] }] : [],
  }, [sel, r && r.finished]);

  const start = () => act.run(async () => { const x = await api.post('/api/v6/report/start', { label }); setLabel(''); setSel(x.id); list.reload(); });
  const finish = () => act.run(async () => { await api.post(`/api/v6/report/${sel}/finish`, {}); rep.reload(); list.reload(); });
  const print = () => { const w = window.open(`/api/v6/report/${sel}.html`, '_blank'); if (w) w.addEventListener('load', () => w.print()); };

  // v7: the same report as a real A4 pdf (autocan/service/pdf_report.py). The VIN stays masked.
  const pdf = () => act.run(async () => {
    const res = await fetch(`/api/v6/report/${encodeURIComponent(sel)}.pdf`);
    if (!res.ok) throw new Error(t('De pdf kon niet gemaakt worden.'));
    saveBlob(await res.blob(), `werkplaatsrapport-${sel}.pdf`);
  });
  return html`<div class="b-scroll v6t">
    <${PageHead} title=${t('Rapport')} sub=${t('Meet de auto voor en na het werk en druk een werkplaatsrapport af met wat er veranderd is.')} />
    <${Err} e=${act.err || list.err || rep.err} />
    <div class="b-ff v6t-form"><label class="b-field">${t('Nieuw rapport')} <input value=${label} placeholder=${t('bijv. Motorlampje brandt')} onInput=${(e) => setLabel(e.target.value)} /></label>
      <button class="b-btn pri" disabled=${act.busy || !label.trim()} onClick=${start}>${t('Voor-meting starten')}</button></div>
    <table class="b-t"><tbody>${((list.data && list.data.items) || []).map((x) => html`<tr key=${x.id} class=${x.id === sel ? 'on' : ''} ...${rowProps(() => setSel(x.id))}>
      <td>${x.label}</td><td class="d">${x.car_nl}</td><td class="d">${when(x.started)}</td><td class="d">${x.finished ? t('afgesloten') : t('loopt')}</td></tr>`)}</tbody></table>
    ${r && html`<div><${Sec} title=${r.label} right=${html`<span>
        ${!r.finished && html`<button class="b-btn pri" disabled=${act.busy} onClick=${finish}>${t('Na-meting doen en afsluiten')}</button>`}
        <button class="b-btn" disabled=${act.busy} onClick=${pdf}>${t('Pdf-rapport')}</button>
        <button class="b-btn" onClick=${print}>${t('Afdrukken')}</button></span>`} />
      <p class="d">${r.car_nl} - <span class="mono">${r.vin_masked}</span></p>
      ${r.finished ? html`<p>${t('Opgelost: {opgelost}. Nieuw: {nieuw}. Nog aanwezig: {aanwezig}.', { opgelost: diff.fixed.join(', ') || t('geen'), nieuw: diff.new.join(', ') || t('geen'), aanwezig: diff.still.join(', ') || t('geen') })}</p>`
    : html`<p class="b-note info">${t('Doe het werk en sluit het rapport daarna af: dan meet AutoCAN opnieuw.')}</p>`}
      <div class="v6t-cols">${[[t('Voor'), r.before], [t('Na'), r.after]].map(([h, s]) => html`<div key=${h}><b>${h}</b>${s ? html`<ul>${s.modules.map((m) => html`<li key=${m.key}>${m.name}: ${m.dtcs.length ? m.dtcs.map((d) => d.code).join(', ') : t('geen foutcodes')}</li>`)}</ul>` : html`<p class="d">${t('Nog niet gemeten.')}</p>`}</div>`)}</div>
      ${r.actions.length > 0 && html`<table class="b-t"><tbody>${r.actions.map((a, i) => html`<tr key=${i}><td>${a.recipe_name_nl}</td><td class="d">${a.module_name}</td><td>${a.state}</td></tr>`)}</tbody></table>`}
      <p class="b-note warn">${t('Niet getest op een echte auto.')}</p></div>`}
  </div>`;
}
