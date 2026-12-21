// Tunen > Profielen: four goals, each gives a PROPOSAL (a diff with a reason per change). Nothing happens until a person presses apply on
// exactly that diff (docs/V4.md T7). A profile only touches tables whose role is known and only inside the limits of the backend.
import { html, useState, useEffect } from '../../lib.js';
import { Card, Btn, AsyncBtn, Note, Empty, Field, Dialog } from '../../ui.js';
import { useExpert } from '../../widgets.js';
import { openTab } from '../../nav.js';
import { T, useSel, SourcePicker, IssueList, LoadError, exportImage, setSel, refreshTune, toast, errText } from './common.js';
import { PROFILE_FALLBACK, PROFILE_ORDER, roleName, groupByTable, hasBlock, fmt, pctText, deltaPct, parseNumber } from './pure.js';
import { t, tn } from '../../i18n.js';

const profileInfo = (st, id) => {
  const fromServer = ((st && st.profiles) || []).find((p) => p.id === id) || {};
  const fb = PROFILE_FALLBACK[id] || { title: id, lead: '' };
  return { id, title: fromServer.title_nl || (fb.title && t(fb.title)), lead: fb.lead && t(fb.lead), explain: fromServer.explain_nl || '', notPromised: fromServer.not_promised_nl || '', maxDelta: fromServer.max_delta || null };
};

function Limits({ st, expert }) {
  const cur = st && st.limits ? st.limits.drivetrain_limit_nm : null;
  const [val, setVal] = useState(cur != null ? String(cur) : '');
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const n = parseNumber(val);
  const save = async () => {
    setBusy(true);
    try { await T.setLimits(n); toast('ok', t('Koppelgrens opgeslagen.')); setAsk(false); await refreshTune(); } catch (e) { toast('error', errText(e)); setAsk(false); } finally { setBusy(false); }
  };
  return html`<${Card} title=${t('Koppelgrens van de versnellingsbak')} icon="shield" sub=${cur != null ? t('Nu ingesteld: {waarde} Nm', { waarde: fmt(cur, 0) }) : t('Nog niet ingesteld')} id="tn-limit">
    <div class="stack" style="gap:10px">
      ${st && st.limits && st.limits.warning && html`<${Note} level="warn" title=${t('Instellingen niet vertrouwd')}>${st.limits.warning}<//>`}
      <p class="small muted" style="margin:0">${t('Zonder deze waarde weigert AutoCAN elke wijziging die het koppel verhoogt. AutoCAN kan de waarde niet zelf bepalen: typ de waarde die je zelf kent, bijvoorbeeld uit de gegevens van de fabrikant van de versnellingsbak. Jij staat ervoor in dat hij klopt.')}</p>
      <div class="row wrap" style="gap:8px">
        <${Field} label=${t('Maximaal koppel (Nm)')} cls="grow"><input class="inp num" inputmode="decimal" value=${val} onInput=${(e) => setVal(e.currentTarget.value)} aria-label=${t('Koppelgrens in Nm')} placeholder=${t('bijvoorbeeld 450')} /><//>
        <${Btn} sm disabled=${n == null || n <= 0} onClick=${() => setAsk(true)} why=${n == null || n <= 0 ? t('Typ een getal groter dan nul.') : undefined}>${t('Opslaan')}<//>
      </div>
    </div>
    <${Dialog} open=${ask} title=${t('Koppelgrens bevestigen?')} icon="shield" confirmText=${t('Ja, deze waarde klopt')} busy=${busy} onConfirm=${save} onCancel=${() => setAsk(false)}>
      <p>${t('Je stelt de grens in op')} <b>${fmt(n, 0)} Nm</b>${t('. AutoCAN gebruikt die waarde als plafond voor elke wijziging die koppel toevoegt. Staat hij te hoog, dan vervalt de bescherming van de versnellingsbak.')}</p>
    <//>
  <//>`;
}

function Proposal({ prop, info, sel, onDiscard, onApplied }) {
  const expert = useExpert();
  const { image, def } = sel;
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const edits = (prop.editset && prop.editset.edits) || [];
  const issues = prop.issues || [];
  const groups = groupByTable(edits);
  const block = hasBlock(issues);
  const apply = async () => {
    setBusy(true);
    try {
      const r = await T.apply(image, def, edits, info.id);
      const img = r && (r.image || r);
      toast('ok', t('Nieuw beeld opgeslagen. Je stock-beeld is niet veranderd.'));
      setAsk(false);
      if (img && img.id) setSel({ image: img.id });
      await refreshTune();
      onApplied(img);
    } catch (e) { toast('error', errText(e)); setAsk(false); } finally { setBusy(false); }
  };
  return html`<${Card} title=${t('Voorstel: {titel}', { titel: info.title })} icon="sparkle" sub=${edits.length ? t('{wijzigingen} in {kaarten}', { wijzigingen: tn('{n} wijziging', '{n} wijzigingen', edits.length), kaarten: tn('{n} kaart', '{n} kaarten', groups.length) }) : t('Geen wijzigingen')} id="tn-proposal"
    actions=${html`<${Btn} sm kind="ghost" onClick=${onDiscard}>${t('Weggooien')}<//>`}>
    <div class="stack" data-tune-proposal=${info.id}>
      ${prop.explanation_nl && html`<p style="margin:0">${prop.explanation_nl}</p>`}
      ${!edits.length && html`<${Note} level="info" title=${t('Dit profiel verandert hier niets')}>${prop.empty_reason_nl || t('Er is geen tabel met een bekende rol in deze definitie, of elke mogelijke wijziging valt buiten de grenzen. AutoCAN verzint geen aanpassingen voor tabellen waarvan het de rol niet kent.')}<//>`}
      ${groups.map((g) => html`<div key=${g.table} class="tn-pgroup"><h3 class="tn-h">${g.title || g.table}</h3>
        <div class="list tn-list">${g.edits.map((e, i) => html`<div class="li tn-edit-li" key=${i}>
          <div class="col grow" style="gap:1px"><span class="t">${e.at || t('rij {r}, kolom {c}', { r: e.row + 1, c: e.col + 1 })}: ${e.old != null ? `${fmt(e.old, 2)} → ` : '→ '}<b>${fmt(e.value, 2)}</b>${e.old != null && deltaPct(e.value, e.old) != null ? ` (${pctText(deltaPct(e.value, e.old))})` : ''}</span>
            <span class="s">${e.reason || t('Geen reden opgegeven.')}</span></div></div>`)}</div></div>`)}
      <${IssueList} issues=${issues} expert=${expert} />
      ${edits.length > 0 && !issues.length && html`<${Note} level="ok" title=${t('Binnen de grenzen')}>${t('Geen enkele wijziging valt buiten de grenzen ten opzichte van je stock-beeld. Dat zegt niets over hoe de motor erop reageert.')}<//>`}
      ${info.notPromised && html`<p class="small muted" style="margin:0"><b>${t('Dit belooft het niet:')}</b> ${info.notPromised}</p>`}
      <div class="row wrap" style="gap:8px">
        <${Btn} kind="primary" icon="check" disabled=${!edits.length || block} onClick=${() => setAsk(true)} why=${!edits.length ? undefined : block ? t('Een grens blokkeert dit voorstel.') : undefined}>${t('Dit voorstel toepassen')}<//>
      </div>
    </div>
    <${Dialog} open=${ask} title=${t('Dit voorstel toepassen?')} icon="check" level="info" confirmText=${t('Toepassen')} busy=${busy} onConfirm=${apply} onCancel=${() => setAsk(false)}>
      <p>${tn('Je past precies de {n} wijziging toe die hier staat.', 'Je past precies de {n} wijzigingen toe die hier staan.', edits.length)} ${t('Er ontstaat een')} <b>${t('nieuw beeld')}</b>${t('; je stock-beeld blijft zoals het was. Er wordt niets naar de auto geschreven.')}</p>
    <//>
  <//>`;
}

function ProfileCard({ info, busy, onPropose, active }) {
  const md = info.maxDelta ? Object.entries(info.maxDelta) : [];
  return html`<${Card} title=${info.title} icon=${info.id === 'zuinig' ? 'fuel' : info.id === 'koppel' ? 'turbo' : info.id === 'levensduur' ? 'shield' : 'gauge'} cls=${active ? 'tn-active' : ''}>
    <div class="stack" style="gap:8px" data-tune-profile=${info.id}>
      <p style="margin:0">${info.lead}</p>
      ${info.explain && html`<p class="small muted" style="margin:0">${info.explain}</p>`}
      ${info.notPromised && html`<p class="small muted" style="margin:0"><b>${t('Dit belooft het niet:')}</b> ${info.notPromised}</p>`}
      ${md.length > 0 && html`<div class="small"><span class="muted">${t('Hoogstens per soort kaart:')}</span><ul class="tn-md">${md.map(([role, f]) => html`<li key=${role}>${roleName(role)}: ± ${fmt(Math.abs(f) * 100, 1)} %</li>`)}</ul></div>`}
      <div><${AsyncBtn} sm kind=${active ? '' : 'primary'} icon="sparkle" busy=${busy} onClick=${onPropose}>${t('Voorstel maken')}<//></div>
    </div>
  <//>`;
}

export function TuneProfiles() {
  const sel = useSel();
  const expert = useExpert();
  const [prop, setProp] = useState(null);       // {id, ...response}
  const [busyId, setBusyId] = useState(null);
  const [err, setErr] = useState(null);
  const [done, setDone] = useState(null);
  const { base, image, def } = sel;
  useEffect(() => { setProp(null); }, [image, def]);       // a proposal only fits the image it was made for
  if (!base.loaded) return html`<div class="page"><div class="prog ind"><i></i></div></div>`;
  const st = base.status || {};
  const ready = image && def;
  const propose = async (id) => {
    setBusyId(id); setErr(null); setDone(null);
    try { setProp({ id, ...(await T.propose(id, image, def)) }); } catch (e) { setErr(e); setProp(null); } finally { setBusyId(null); }
  };
  const infos = PROFILE_ORDER.map((id) => profileInfo(st, id));
  return html`<div class="page" data-tune="profielen">
    <div class="ph"><div><h1>${t('Profielen')}</h1><p>${t('Kies een doel en bekijk wat AutoCAN zou veranderen, met een reden per wijziging. Jij beslist of het toegepast wordt.')}</p></div></div>
    <${SourcePicker} sel=${sel} />
    ${!ready && html`<${Empty} icon="sparkle" title=${t('Eerst een beeld en een definitie nodig')} action=${html`<${Btn} kind="primary" onClick=${() => openTab('tune', 'overzicht')}>${t('Naar Overzicht')}<//>`}>${t('Een profiel werkt op een beeld met een kaartdefinitie. Importeer die eerst.')}<//>`}
    ${ready && html`<${Limits} key=${st.limits ? st.limits.drivetrain_limit_nm : 'x'} st=${st} expert=${expert} />`}
    ${ready && html`<div class="grid g2" data-tune-profiles>${infos.map((i) => html`<${ProfileCard} key=${i.id} info=${i} busy=${busyId === i.id} active=${prop && prop.id === i.id} onPropose=${() => propose(i.id)} />`)}</div>`}
    ${err && html`<${LoadError} error=${err} />`}
    ${prop && html`<${Proposal} key=${prop.id} prop=${prop} info=${infos.find((i) => i.id === prop.id)} sel=${sel} onDiscard=${() => setProp(null)} onApplied=${(img) => { setProp(null); setDone(img || true); }} />`}
    ${done && html`<${Note} level="ok" title=${t('Nieuw beeld klaar')}>${t('Het staat bij Mijn bestanden en is nu het gekozen beeld. Bekijk de kaarten, exporteer het, of begin opnieuw met een ander profiel.')}
      <div class="row wrap" style="margin-top:8px">
        ${done.id && html`<${AsyncBtn} sm icon="download" onClick=${async () => { try { await exportImage(done, def); toast('ok', t('Export klaar. Kijk bij je downloads.')); } catch (e) { toast('error', errText(e)); } }}>${t('Exporteren')}<//>`}
        <${Btn} sm kind="ghost" onClick=${() => openTab('tune', 'kaarten')}>${t('Kaarten bekijken')}<//>
      </div><//>`}
    <${Note} level="info" title=${t('Voorstellen van agents')} icon="info">${t('Een agent kan een voorstel klaarzetten, maar nooit toepassen. Die voorstellen wachten bij Instellingen, tabblad Agents, tot jij ze bekijkt.')}
      <div style="margin-top:6px"><${Btn} sm kind="ghost" onClick=${() => openTab('settings', 'agents')}>${t('Naar Agents')}<//></div><//>
  </div>`;
}
