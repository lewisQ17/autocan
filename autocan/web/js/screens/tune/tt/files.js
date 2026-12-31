// Tunen > Kaarten: switches and patches, taking tables over from another file, and names, notes and the version tree.
import { html, useState, useEffect } from '../../../lib.js';
import { Btn, AsyncBtn, Note, Empty, Field, useConfirm } from '../../../ui.js';
import { get, post, toast, errText } from '../../../api.js';
import { TT } from './api.js';
import { hexAddr } from './logic.js';
import { setSel, refreshTune, imageLabel, when, tuneSel } from '../common.js';
import { fmt, decimalsFor, shortId } from '../pure.js';
import { t, tn } from '../../../i18n.js';

const stateName = (s) => (s === 'aan' ? t('aan') : s === 'uit' ? t('uit') : s === 'origineel' ? t('origineel') : s === 'toegepast' ? t('toegepast') : s || t('onbekend'));

export function Switches({ sel }) {
  const { image, def } = sel;
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [last, setLast] = useState(null);                 // {id, image (new), from, name, state}
  const [ask, confirmEl] = useConfirm();
  useEffect(() => {
    let alive = true;
    setData(null); setErr(null);
    TT.switches(image, def).then((r) => { if (alive) setData(r); }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [image, def]);
  const set = async (item, state, from) => {
    try {
      const r = await TT.setSwitch(image, def, item.id, state);
      await refreshTune();
      setLast({ name: item.name, state, from, image: r.image.id });
      setSel({ image: r.image.id });
      toast('ok', t('Nieuw beeld opgeslagen. Er is niets naar de auto geschreven.'));
    } catch (e) { toast('error', errText(e)); }
  };
  const choose = async (item, state) => {
    if (await ask({ title: t('Schakelaar omzetten?'), level: 'info', confirmText: t('Omzetten'), body: t('“{naam}” gaat naar “{stand}”. Er ontstaat een nieuw beeld; het huidige beeld blijft bestaan.', { naam: item.name, stand: stateName(state) }) })) await set(item, state, item.state);
  };
  if (err) return html`<${Note} level="warn">${errText(err)}<//>`;
  if (!data) return html`<div class="prog ind"><i></i></div>`;
  return html`<div class="stack" data-tt-switches>
    ${confirmEl}
    ${last && last.image === image && html`<${Note} level="ok">${t('“{naam}” staat nu op “{stand}”.', { naam: last.name, stand: stateName(last.state) })}
      <div class="row" style="margin-top:6px"><${AsyncBtn} sm onClick=${() => set({ id: data.items.find((i) => i.name === last.name).id, name: last.name }, last.from, last.state)}>${t('Ongedaan maken')}<//></div><//>`}
    ${(data.warnings || []).slice(0, 5).map((w, i) => html`<p key=${i} class="small muted" style="margin:0">${w}</p>`)}
    ${!data.items.length ? html`<${Empty} icon="settings" title=${t('Geen schakelaars')}>${t('Deze definitie beschrijft geen schakelaars, vlaggen of patches. Die staan in XDF- en RomRaider-definities.')}<//>`
    : html`<div class="list tn-list">${data.items.map((it) => html`<div class="li" key=${it.id}>
      <span class="col grow" style="gap:2px;min-width:0"><span class="t wrapline">${it.name}</span>
        <span class="s wrapline">${it.kind === 'patch' ? t('Patch') : it.kind === 'vlag' ? t('Bitvlag') : t('Schakelaar')} · <span class="mono">${hexAddr(it.address)}</span> · ${tn('{n} byte', '{n} bytes', it.bytes)}${it.description ? ` · ${it.description}` : ''}</span>
        ${it.forbidden_reason ? html`<span class="s wrapline">${it.forbidden_reason}</span>` : it.state == null && html`<span class="s wrapline">${t('De bytes in dit beeld passen bij geen enkele stand: dit hoort bij een andere versie en wordt niet toegepast.')}</span>`}</span>
      ${!it.forbidden_reason && it.state != null ? html`<span class="row" style="gap:4px" role="group" aria-label=${it.name}>${it.states.map((s) => html`<${Btn} key=${s} sm kind=${s === it.state ? 'primary' : 'ghost'} pressed=${s === it.state} onClick=${() => { if (s !== it.state) choose(it, s); }}>${stateName(s)}<//>`)}</span>`
    : html`<span class="small muted">${it.forbidden_reason ? t('Geblokkeerd') : stateName(it.state)}</span>`}
    </div>`)}</div>`}
  </div>`;
}

function Mini({ values, against }) {
  const dec = decimalsFor(values);
  return html`<div class="tn-gridwrap" style="max-height:200px"><table class="tn-grid"><tbody>${values.slice(0, 16).map((row, r) => html`<tr key=${r}>${row.slice(0, 16).map((v, c) => html`<td key=${c} style=${`padding:3px 7px;text-align:right;${against && against[r][c] !== v ? 'text-decoration:underline' : ''}`}>${fmt(v, dec)}</td>`)}</tr>`)}</tbody></table></div>`;
}

export function TakeOver({ sel }) {
  const { base, image, def } = sel;
  const others = base.images.filter((i) => i.id !== image);
  const [source, setSource] = useState('');
  const [names, setNames] = useState([]);
  const [picked, setPicked] = useState([]);
  const [found, setFound] = useState(null);
  const [ok, setOk] = useState({});
  const [made, setMade] = useState(null);
  useEffect(() => {
    let alive = true;
    setFound(null); setPicked([]); setMade(null);
    TT.def(def).then((d) => { if (alive) setNames(d.tables.filter((x) => !x.forbidden).map((x) => x.name)); }).catch((e) => toast('error', errText(e)));
    return () => { alive = false; };
  }, [def, image]);
  if (!others.length) return html`<${Empty} icon="layers" title=${t('Nog geen tweede bestand')}>${t('Importeer het andere bestand bij Overzicht; daarna kan je er tabellen uit overnemen.')}<//>`;
  const from = others.some((i) => i.id === source) ? source : others[0].id;
  const locate = async () => {
    try { const r = await TT.locate({ source: from, target: image, def, tables: picked }); setFound(r.items); setOk({}); setMade(null); } catch (e) { toast('error', errText(e)); }
  };
  const confirm = async () => {
    try {
      const picks = found.filter((f) => ok[f.table] && f.address != null).map((f) => ({ table: f.table, address: f.address }));
      const meta = await TT.confirm({ source: from, target: image, def, picks });
      await refreshTune();
      setMade({ meta, tables: picks.map((p) => p.table), source: from, sourceDef: def });
      toast('ok', t('Definitie voor deze versie bewaard.'));
    } catch (e) { toast('error', errText(e)); }
  };
  const fill = async () => {
    try {
      // one new image with the values of every confirmed table, through the normal editor session and limit check
      const s = await post('/api/tune/pro/editor/sessions', { image, def: made.meta.id, tables: made.tables });
      for (const name of made.tables) await post(`/api/tune/pro/editor/sessions/${s.id}/op`, { op: 'take', table: name, image: made.source, def: made.sourceDef });
      toast('ok', t('De waarden staan klaar. Controleer de grenzen en maak het nieuwe beeld.'));
      setMade({ ...made, session: s.id });
    } catch (e) { toast('error', errText(e)); }
  };
  return html`<div class="stack" data-tt-takeover>
    <p class="small muted" style="margin:0">${t('AutoCAN zoekt in het gekozen beeld waar elke tabel uit het andere bestand staat. Jij bevestigt elk voorstel apart; er wordt niets vanzelf overgenomen.')}</p>
    <${Field} label=${t('Neem over uit')}><select class="inp" value=${from} onChange=${(e) => { setSource(e.currentTarget.value); setFound(null); setMade(null); }} aria-label=${t('Neem over uit')}>${others.map((i) => html`<option key=${i.id} value=${i.id}>${imageLabel(i)}</option>`)}</select><//>
    <${Field} label=${t('Tabellen (hoogstens 40)')}><select class="inp" multiple size="6" style="height:auto" aria-label=${t('Tabellen (hoogstens 40)')}
      onChange=${(e) => { setPicked([...e.currentTarget.selectedOptions].map((o) => o.value)); setFound(null); }}>${names.map((n) => html`<option key=${n} value=${n} selected=${picked.includes(n)}>${n}</option>`)}</select><//>
    <div class="row"><${AsyncBtn} disabled=${!picked.length} onClick=${locate}>${t('Zoek de plaats')}<//></div>
    ${found && found.map((f) => html`<div class="stack" key=${f.table} style="gap:6px;border-top:1px solid var(--line);padding-top:10px">
      ${f.address == null ? html`<span><b>${f.table}</b> · <span class="muted">${t('niet gevonden')}</span></span>` : html`
        <label class="check"><input type="checkbox" checked=${!!ok[f.table]} onChange=${(e) => setOk({ ...ok, [f.table]: e.currentTarget.checked })} /> <b>${f.table}</b></label>
        <span class="small muted">${t('Voorstel: {nieuw} (was {oud}), gelijkenis {p} %', { nieuw: hexAddr(f.address), oud: hexAddr(f.old_address), p: Math.round(f.score * 100) })}${f.unique ? '' : ` · ${t('er zijn plekken die bijna even goed passen')}`}</span>
        <div class="row wrap" style="gap:12px;align-items:flex-start"><div class="col grow" style="min-width:0"><span class="small muted">${t('In het gekozen beeld')}</span><${Mini} values=${f.values} /></div>
          <div class="col grow" style="min-width:0"><span class="small muted">${t('In het andere bestand')}</span><${Mini} values=${f.source_values} against=${f.values} /></div></div>`}
    </div>`)}
    ${found && html`<div class="row"><${AsyncBtn} kind="primary" disabled=${!found.some((f) => ok[f.table] && f.address != null)} onClick=${confirm}>${t('Bevestigde plaatsen bewaren')}<//></div>`}
    ${made && html`<${Note} level="ok">${t('De definitie “{naam}” hoort nu bij dit beeld.', { naam: made.meta.name })}
      ${!made.session && html`<div class="row" style="margin-top:6px"><${AsyncBtn} sm onClick=${fill}>${t('Waarden ook overnemen en controleren')}<//></div>`}
      ${made.session && html`<${ApplyTaken} session=${made.session} image=${image} def=${made.meta.id} />`}<//>`}
  </div>`;
}

/** Check the taken-over values against the limits and make the new image: the normal apply, human only. */
function ApplyTaken({ session, image, def }) {
  const [issues, setIssues] = useState(null);
  const apply = async () => {
    try {
      const profile = tuneSel.get().profile;
      const es = await get(`/api/tune/pro/editor/sessions/${session}/editset`);
      const body = { image, def, edits: es.edits, ...(profile ? { profile } : {}) };
      const chk = await post('/api/tune/check', body);
      setIssues(chk.issues || []);
      if ((chk.issues || []).some((i) => i.severity === 'blok')) return;
      const r = await post('/api/tune/apply', body, { timeout: 60000 });
      await refreshTune();
      setSel({ image: (r.image || r).id });
      toast('ok', t('Nieuw beeld opgeslagen. Er is niets naar de auto geschreven.'));
    } catch (e) { toast('error', errText(e)); }
  };
  return html`<div class="stack" style="gap:6px;margin-top:6px">
    <div class="row"><${AsyncBtn} sm kind="primary" onClick=${apply}>${t('Controleer en maak nieuw beeld')}<//></div>
    ${issues && issues.map((i, k) => html`<p key=${k} class="small" style="margin:0"><b>${i.severity === 'blok' ? t('Geblokkeerd') : t('Let op')}</b> ${i.table ? `(${i.table}) ` : ''}${i.message}</p>`)}
  </div>`;
}

export function Versions({ sel }) {
  const { image } = sel;
  const [lib, setLib] = useState(null);
  const [edit, setEdit] = useState(null);
  const load = () => TT.library().then(setLib).catch((e) => toast('error', errText(e)));
  useEffect(() => { load(); }, [image]);
  if (!lib) return html`<div class="prog ind"><i></i></div>`;
  const save = async () => {
    try { await TT.noteImage(edit.id, edit.name, edit.note); setEdit(null); await load(); await refreshTune(); } catch (e) { toast('error', errText(e)); }
  };
  if (!lib.tree.length) return html`<${Empty} icon="list" title=${t('Nog geen beeld')} />`;
  return html`<div class="list tn-list" data-tt-versions>${lib.tree.map((i) => html`<div class="li" key=${i.id} style=${`padding-left:${12 + Math.min(i.depth, 6) * 16}px;flex-wrap:wrap`}>
    <span class="col grow" style="gap:1px;min-width:0"><span class="t wrapline">${i.name || i.label || shortId(i.id)}${i.stock ? ' (stock)' : ''}</span>
      <span class="s wrapline">${when(i.created)} · <span class="mono">${shortId(i.id)}</span>${i.user_note || i.note ? ` · ${i.user_note || i.note}` : ''}</span></span>
    ${i.id === image ? html`<span class="small muted">${t('gekozen')}</span>` : html`<${Btn} sm kind="ghost" onClick=${() => setSel({ image: i.id })}>${t('Kiezen')}<//>`}
    <${Btn} sm kind="ghost" onClick=${() => setEdit({ id: i.id, name: i.name || '', note: i.user_note || '' })}>${t('Naam en notitie')}<//>
    ${edit && edit.id === i.id && html`<div class="row wrap" style="gap:8px;align-items:flex-end;flex-basis:100%">
      <${Field} label=${t('Naam')}><input class="inp" value=${edit.name} onInput=${(e) => setEdit({ ...edit, name: e.currentTarget.value })} aria-label=${t('Naam')} /><//>
      <${Field} label=${t('Notitie')} cls="grow"><input class="inp" value=${edit.note} onInput=${(e) => setEdit({ ...edit, note: e.currentTarget.value })} aria-label=${t('Notitie')} /><//>
      <${AsyncBtn} sm onClick=${save}>${t('Bewaren')}<//></div>`}
  </div>`)}</div>`;
}
