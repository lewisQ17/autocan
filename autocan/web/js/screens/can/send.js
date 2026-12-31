// CAN screen, tab Zenden: the send list, playing a recording onto the bus, narrowing down, and random messages on the simulator.
// The server checks every single message again at the moment it leaves (docs/V8.md rule 4); this screen only asks.
import { html, useState, useEffect } from '../../lib.js';
import { createStore, useStore, loadPref, savePref } from '../../store.js';
import { get, post, del, attempt, toast } from '../../api.js';
import { Card, Btn, AsyncBtn, Seg, Empty, Note, useConfirm } from '../../ui.js';
import { t, tn } from '../../i18n.js';
import { CAN, act, useSendState } from './state.js';
import { newRow, newId, fromApi, toApi } from './sendmodel.js';
import { SendRow } from './sendrow.js';
import { PlayPanel, FuzzPanel, BisectPanel } from './play.js';

const draft = createStore(null, 'canDraft');         // the list being edited: survives a tab change, kept in this browser
const lists = createStore([], 'canLists');
let confirmed = false;                                // asked once per visit, like before
const MAX_ROWS = 64;

function useDraft() {
  if (draft.get() == null) draft.set((loadPref('canSendList', []) || []).filter((r) => r && r.id && r.on && Array.isArray(r.mods)));
  const rows = useStore(draft);
  const write = (next) => { draft.set(next); savePref('canSendList', next); };
  return [rows, write];
}

function Lists({ rows, setRows, busy }) {
  const saved = useStore(lists);
  const [name, setName] = useState(null);
  const [pick, setPick] = useState('');
  const [ask, dlg] = useConfirm();
  useEffect(() => { get(`${CAN}/send/lists`, { timeout: 8000 }).then((r) => lists.set(r.items || []), (e) => console.debug('lijsten', e.message)); }, []);
  const save = async () => {
    const made = rows.map((r) => ({ d: r, ...toApi(r) }));
    const bad = made.find((m) => m.error);
    if (bad) { toast('error', bad.error); return; }
    // the server needs bytes in a stored row; for a DBC message these are the ones it made itself
    const body = { name: name.trim(), rows: made.map((m) => (m.d.dbc ? { ...m.row, data: m.d.made || '' } : m.row)) };
    const r = await attempt(() => post(`${CAN}/send/lists`, body), t('Lijst bewaard.'));
    if (r) { lists.set(r.items); setPick(body.name); setName(null); }
  };
  const open = async (n) => {
    const l = saved.find((x) => x.name === n);
    if (!l) { setPick(''); return; }
    if (rows.length && !saved.some((x) => x.name === pick)) {
      const ok = await ask({ title: t('Lijst openen?'), level: 'info', confirmText: t('Openen'), body: html`<p>${t('De berichten die je nu hebt staan, zijn niet bewaard en verdwijnen.')}</p>` });
      if (!ok) return;
    }
    setPick(n);
    setRows(l.rows.map((r) => ({ ...fromApi(r), made: r.dbc ? r.data : undefined })));
  };
  const remove = async () => {
    const ok = await ask({ title: t('Lijst verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p>${t('"{name}" wordt definitief verwijderd.', { name: pick })}</p>` });
    if (!ok) return;
    const r = await attempt(() => del(`${CAN}/send/lists/${encodeURIComponent(pick)}`), t('Lijst verwijderd.'));
    if (r) { lists.set(r.items); setPick(''); }
  };
  return html`<div class="row wrap" style="gap:8px">
    ${saved.length > 0 && html`<select class="inp" style="width:auto;max-width:220px" disabled=${busy} value=${pick} aria-label=${t('Bewaarde lijst')} onChange=${(e) => { const el = e.currentTarget; open(el.value).then(() => { el.value = pick; }); }}>
      <option value="">${t('Bewaarde lijsten')}</option>${saved.map((x) => html`<option value=${x.name} key=${x.name}>${x.name}</option>`)}</select>`}
    ${pick && html`<${AsyncBtn} sm kind="ghost" icon="trash" label=${t('Lijst verwijderen')} title=${t('Lijst verwijderen')} onClick=${remove} />`}
    ${rows.length > 0 && name == null && html`<${Btn} sm onClick=${() => setName(pick)}>${t('Bewaar lijst')}<//>`}
    ${name != null && html`<form class="row wrap" style="gap:8px" onSubmit=${(e) => { e.preventDefault(); save(); }}>
      <input class="inp" style="width:200px" maxlength="60" value=${name} placeholder=${t('Naam van de lijst')} aria-label=${t('Naam van de lijst')} onInput=${(e) => setName(e.currentTarget.value)} />
      <${Btn} sm type="submit" kind="primary" disabled=${!name.trim()}>${t('Bewaar')}<//><${Btn} sm kind="ghost" onClick=${() => setName(null)}>${t('Annuleren')}<//></form>`}
    ${dlg}
  </div>`;
}

export function SendTab({ s, buses }) {
  const st = useSendState();
  const [rows, setRows] = useDraft();
  const [open, setOpen] = useState(null);
  const [part, setPart] = useState('list');
  const [ask, dlg] = useConfirm();
  const allow = !!(s && s.settings && s.settings.allow_send);
  const estop = !!(s && s.scripts && s.scripts.estop);
  const ad = s && s.conn && s.conn.adapter;
  const canSend = !!(ad && (ad.capabilities || []).includes('send'));
  const ready = allow && canSend && !estop;
  const sim = !!(st && st.simulation);
  const runs = (st && st.rows) || {};
  const active = (st && st.active) || 0;
  const theBuses = buses.length ? buses : [{ index: 0, name: 'Bus 0' }];

  const change = (id, patch) => setRows(draft.get().map((r) => (r.id === id ? { ...r, ...patch } : r)));
  const add = () => { const r = newRow(theBuses[theBuses.length > 1 ? 1 : 0].index); setRows([...rows, r]); setOpen(r.id); };
  const mayI = async () => {
    if (confirmed || sim) return true;
    confirmed = await ask({ title: t('Bericht zenden?'), danger: true, confirmText: t('Zend'), body: html`<p>${t('Je zendt een echt bericht op de CAN-bus van de auto. Dat kan functies aansturen of modules verstoren. Nooit tijdens het rijden.')}</p><p class="small">${t('Deze vraag komt één keer per bezoek aan dit scherm.')}</p>` });
    return confirmed;
  };
  useEffect(() => () => { confirmed = false; }, []);
  const start = async (list) => {
    const made = list.map(toApi);
    const bad = made.findIndex((m) => m.error);
    if (bad >= 0) { setOpen(list[bad].id); toast('error', made[bad].error); return; }
    if (await mayI()) await act('/send/start', { rows: made.map((m) => m.row) });
  };
  const idle = rows.filter((r) => !(runs[r.id] && runs[r.id].state === 'running'));
  const why = estop ? t('De noodstop staat aan.') : undefined;
  return html`<div class="stack" id="can-send">
    ${!allow && html`<${Note} level="info" icon="lock" title=${t('Zenden staat uit')}>${t('AutoCAN leest standaard alleen. Zelf berichten zenden kan echte functies in de auto aansturen (verlichting, sloten, dashboard) en andere modules storen. Zet')} <b>${t('CAN-berichten zenden')}</b> ${t('aan bij')} <a href="#settings">${t('Instellingen')}</a> ${t('als je weet wat je doet.')}<//>`}
    ${allow && !canSend && html`<${Note} level="warn" title=${t('Deze adapter kan niet zenden')}>${ad ? t('ELM327-adapters en luister-only adapters kunnen geen vrije CAN-berichten zenden.') : t('Verbind eerst een adapter.')}<//>`}
    ${ready && !sim && st && html`<${Note} level="info">${t('Op een auto zendt AutoCAN alleen op de trage comfortbus, tot 30 km/u, hoogstens 2 berichten per seconde en nooit op ID’s van motor, remmen of stuur. Elk bericht wordt opnieuw nagekeken.')}<//>`}
    <div class="row wrap"><${Seg} label=${t('Wat wil je zenden')} value=${part} onChange=${setPart} options=${[
      { value: 'list', label: t('Berichten') }, { value: 'play', label: t('Opname') }, ...(sim || part === 'fuzz' ? [{ value: 'fuzz', label: t('Willekeurig') }] : [])]} />
      <span class="spacer"></span>
      ${active > 0 && html`<${AsyncBtn} kind="danger solid" icon="stop" onClick=${() => act('/send/stop', {})}>${t('Stop alles')}<//>`}</div>
    <${BisectPanel} b=${st && st.bisect} ready=${ready} />
    ${part === 'list' && html`<${Card} title=${t('Verzendlijst')} icon="send" flush actions=${rows.length > 1 && html`<${AsyncBtn} sm icon="play" disabled=${!ready || !idle.length} why=${why} onClick=${() => start(idle)}>${t('Start alles')}<//>`}>
      ${rows.length ? html`<div style="margin-top:8px">${rows.map((d) => html`<${SendRow} key=${d.id} d=${d} run=${runs[d.id]} buses=${theBuses} disabled=${!ready} open=${open === d.id} toggle=${() => setOpen(open === d.id ? null : d.id)}
          set=${(p) => change(d.id, p)} remove=${() => setRows(rows.filter((r) => r.id !== d.id))} copy=${() => { const c = { ...d, id: newId() }; setRows([...rows, c]); setOpen(c.id); }}
          start=${() => start([d])} stop=${() => act('/send/stop', { id: d.id })} />`)}</div>`
        : html`<${Empty} icon="send" title=${t('Nog geen berichten')}>${t('Voeg een bericht toe: zelf getypt, of met signalen uit een DBC-bestand.')}<//>`}
      <div class="row wrap" style="padding:12px 16px;gap:8px;border-top:1px solid var(--line)">
        <${Btn} sm kind=${rows.length ? '' : 'primary'} disabled=${rows.length >= MAX_ROWS} onClick=${add}>${t('Bericht toevoegen')}<//><span class="spacer"></span>
        <${Lists} rows=${rows} setRows=${(r) => { setRows(r); setOpen(null); }} busy=${active > 0} /></div>
    <//>`}
    ${part === 'play' && html`<${PlayPanel} st=${st} buses=${theBuses} ready=${ready} mayI=${mayI} />`}
    ${part === 'fuzz' && html`<${FuzzPanel} st=${st} buses=${theBuses} ready=${ready && sim} />`}
    ${dlg}
  </div>`;
}
