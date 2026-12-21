// Module vervangen: oude module vastleggen -> wisselen -> nieuwe lezen -> verschil -> toepassen / ongedaan. Backend: service/replace.py.
import { html, useState } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import { StatusMark } from '../../shell/marks.js';
import { api, useGet, Sec, PageHead, Err, useAction, refreshTree, rowProps } from './common.js';

const steps = () => [t('Oude module vastleggen'), t('Module wisselen'), t('Nieuwe module lezen'), t('Verschil bekijken'), t('Toepassen')];

export function ReplaceScreen({ go }) {
  const qs = new URLSearchParams((location.hash.split('?')[1]) || '');
  const cands = useGet('/api/v6/replace/candidates');
  const act = useAction();
  const [key, setKey] = useState(qs.get('key') || '');
  const [dids, setDids] = useState('');
  const [snap, setSnap] = useState(null);
  const [plan, setPlan] = useState(null);
  const [done, setDone] = useState(null);
  const [swapped, setSwapped] = useState(false);
  const items = (cands.data && cands.data.items) || [];
  const cur = items.find((c) => c.key === key);
  const step = done ? 4 : plan ? 3 : swapped ? 2 : snap ? 1 : 0;

  useProps({
    title: t('Module vervangen'),
    explain_nl: t('Je hebt een andere module in de auto gezet (gebruikt of nieuw, zonder startonderbreker). AutoCAN legt eerst vast hoe de oude module was ingesteld, leest daarna de nieuwe en kopieert de instellingen die dat veilig toelaten. Er komt altijd een back-up en je kunt het ongedaan maken. Sleutels, startonderbreker, chassisnummer en serienummer kopieert AutoCAN nooit.'),
    groups: [{ h: t('Stap'), rows: [[t('{n} van 5', { n: step + 1 }), steps()[step]]] }, ...(cur ? [{ h: t('Module'), rows: [[t('Naam'), cur.name], [t('Rol'), cur.role || t('onbekend')], [t('Aanpak'), cur.mode]] }] : [])],
  }, [step, key]);

  const doSnap = () => act.run(async () => {
    const body = dids.trim() ? { dids: dids.split(/[,\s]+/).filter(Boolean).map((d) => (d.startsWith('0x') ? d : `0x${d}`)) } : {};
    setSnap(await api.post(`/api/v6/replace/${encodeURIComponent(key)}/snapshot`, body));
  });
  const doPlan = () => act.run(async () => setPlan(await api.post(`/api/v6/replace/${encodeURIComponent(key)}/plan`, { snapshot_id: snap.snapshot_id })));
  const apply = () => act.run(async () => { setDone(await api.post(`/api/v6/replace/plans/${plan.plan_id}/apply`, {})); refreshTree(); });
  const undo = () => act.run(async () => { const r = await api.post(`/api/v6/replace/plans/${plan.plan_id}/undo`, {}); setDone(r.undone ? null : { ...r, applied: false }); refreshTree(); });

  return html`<div class="b-scroll v6t">
    <${PageHead} title=${t('Module vervangen')} sub=${t('Leg de instellingen van de oude module vast en zet ze over op de nieuwe, stap voor stap.')} />
    <ol class="b-steps">${steps().map((s, i) => html`<li class=${i < step ? 'ok' : i === step ? 'loopt' : 'wacht'}>${s}</li>`)}</ol>
    <${Err} e=${act.err || cands.err} />
    ${step === 0 && html`<div>
      <table class="b-t"><tbody>${items.map((c) => html`<tr key=${c.key} class=${c.key === key ? 'on' : ''} ...${c.offered ? rowProps(() => setKey(c.key)) : {}}>
        <td><${StatusMark} kind=${c.offered ? 'ok' : 'lock'} label=${c.offered ? t('kan') : t('niet mogelijk')} /> ${c.name}</td><td class="d">${c.role || '?'}</td>
        <td class="d">${c.reason_nl || t('variantcodering kopiëren')}</td></tr>`)}</tbody></table>
      ${cur && html`<div class="b-ff"><label class="b-field">${t('Codeblokken (DID, leeg = laatst gelezen blok)')} <input value=${dids} onInput=${(e) => setDids(e.target.value)} placeholder=${t('bijv. 0x2023')} /></label>
        <button class="b-btn pri" disabled=${act.busy} onClick=${doSnap}>${t('Oude module vastleggen')}</button></div>`}</div>`}
    ${step === 1 && html`<div><p class="b-note info">${t('Vastgelegd ({dids}). Vervang nu de module. Zet het contact weer aan als dat klaar is.', { dids: snap.dids.join(', ') })}</p>
      ${snap.skipped_nl.map((s) => html`<p class="d">${s}</p>`)}<button class="b-btn pri" onClick=${() => setSwapped(true)}>${t('De module is gewisseld')}</button></div>`}
    ${step === 2 && html`<div><p>${t('AutoCAN leest nu de nieuwe module en vergelijkt.')}</p><button class="b-btn pri" disabled=${act.busy} onClick=${doPlan}>${t('Nieuwe module lezen en vergelijken')}</button></div>`}
    ${step === 3 && html`<div>
      <${Sec} title=${t('Wat zou veranderen')} />
      ${plan.coding_changes.length === 0 ? html`<p class="b-empty">${t('Geen codering om te kopiëren.')}</p>` : html`<table class="b-t"><thead><tr><th>${t('Blok')}</th><th>${t('Byte')}</th><th>${t('Nu')}</th><th>${t('Wordt')}</th></tr></thead>
        <tbody>${plan.coding_changes.map((c, i) => html`<tr key=${i}><td class="m">${c.did}</td><td class="num">${c.byte}</td><td class="m">${c.before}</td><td class="m">${c.after}</td></tr>`)}</tbody></table>`}
      ${plan.refused_nl.length > 0 && html`<div class="b-note warn"><ul>${plan.refused_nl.map((r) => html`<li>${r}</li>`)}</ul></div>`}
      ${plan.recipes.length > 0 && html`<div><${Sec} title=${t('Recepten voor deze module')} /><ul>${plan.recipes.map((r) => html`<li key=${r}><a href=${`#service?recipe=${r}&ecu=${encodeURIComponent(key)}`}>${r}</a></li>`)}</ul></div>`}
      <button class="b-btn pri" disabled=${act.busy || plan.coding_changes.length === 0} onClick=${apply}>${t('Toepassen (met back-up)')}</button></div>`}
    ${step === 4 && html`<div class=${`b-note ${done.applied ? 'ok' : 'err'}`} role="status"><p>${done.text_nl}</p>
      ${done.applied || (done.backups || done.results || []).length ? html`<button class="b-btn" disabled=${act.busy} onClick=${undo}>${t('Ongedaan maken')}</button>` : null}
      ${done.applied ? null : html` <button class="b-btn" onClick=${() => { setDone(null); setPlan(null); }}>${t('Opnieuw vergelijken')}</button>`}</div>`}
  </div>`;
}
