// Screen 7 — Opnames: record raw CAN, markers, list, download, replay.
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore, useElapsed } from '../store.js';
import { appState, api, get, post, del, attempt, refreshState, errText, toast } from '../api.js';
import { Viewer } from './analyse/viewer.js';
import { Compare } from './analyse/compare.js';
import { ReplayBar } from './analyse/replaybar.js';
import { Card, Btn, AsyncBtn, Status, Empty, Note, ErrorNote, Field, useConfirm } from '../ui.js';
import { bytesText, durText, dateTime, num, elapsedClock, clock } from '../format.js';
import { connectTo } from './connect.js';
import { t } from '../i18n.js';

const FORMATS = () => ({ jsonl: t('JSONL (AutoCAN, afspeelbaar)'), asc: t('ASC (Vector CANalyzer)'), csv: t('CSV (Excel)') });

export function RecordScreen({ go }) {
  const s = useStore(appState);
  const rec = (s && s.recording) || { running: false };
  const connected = s && s.conn && s.conn.state === 'connected';
  const elapsed = useElapsed(rec.running ? rec.started : null);
  const [list, setList] = useState({ items: null, error: null });
  const [fmt, setFmt] = useState('jsonl');
  const [note, setNote] = useState('');
  const [mark, setMark] = useState('');
  const [speed, setSpeed] = useState('1');
  const [loop, setLoop] = useState(false);
  const [ask, dlg] = useConfirm();
  const [open, setOpen] = useState(null);                 // {view: name} or {compare: name}
  const fileRef = useRef(null);
  const [importing, setImporting] = useState(false);
  const importFile = async (e) => {
    const f = e.currentTarget.files && e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!f) return;
    const form = new FormData();
    form.append('file', f, f.name);
    setImporting(true);
    const r = await attempt(() => api('/api/v8/analyse/import', { method: 'POST', form, timeout: 600000 }));
    setImporting(false);
    if (r) { toast(r.warnings.length ? 'warn' : 'ok', [t('Ingelezen als {name}.', { name: r.name }), ...r.warnings].join(' '), 9000); load(); }
  };
  const load = async () => {
    try { const r = await get('/api/recordings', { timeout: 120000 /* a long recording that was cut off is counted once */ }); setList({ items: r.items || [], error: null }); }
    catch (e) { setList((l) => ({ ...l, error: errText(e) })); }
  };
  useEffect(() => { load(); }, [rec.running]);
  const start = async () => { const r = await attempt(() => post('/api/record/start', { format: fmt, note: note.trim() || undefined }), t('Opname gestart.')); if (r) refreshState(); };
  const stop = async () => { const r = await attempt(() => post('/api/record/stop')); if (r) { refreshState(); load(); } };
  const doMark = async () => { await attempt(() => post('/api/record/mark', { note: mark.trim() || undefined }), t('Markering gezet.')); setMark(''); };
  const remove = async (it) => {
    const ok = await ask({ title: t('Opname verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p><b>${it.name}</b> ${t('wordt definitief verwijderd. Dit kan niet ongedaan gemaakt worden.')}</p>` });
    if (!ok) return;
    const r = await attempt(() => del(`/api/recordings/${encodeURIComponent(it.name)}`), t('Opname verwijderd.'));
    if (r) load();
  };
  const replay = async (it) => {
    if (connected) {
      const ok = await ask({ title: t('Opname afspelen?'), confirmText: t('Afspelen'), level: 'info', body: html`<p>${t('De huidige verbinding met de auto wordt verbroken. AutoCAN speelt')} <b>${it.name}</b> ${t('af alsof het een auto is: monitor, DBC en grafieken werken gewoon.')}</p>` });
      if (!ok) return;
    }
    const ok = await connectTo({ kind: 'replay', transport: 'virtual', address: it.name, options: { speed: Number(speed), loop } });
    if (ok) go('discover?tab=monitor');
  };
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Opnames')}</h1><p>${t('Neem al het CAN-verkeer op tijdens een rit. Later afspelen, analyseren of delen met een garage.')}</p></div></div>
    ${open && open.view && html`<${Viewer} key=${open.view} name=${open.view} onClose=${() => setOpen(null)} />`}
    ${open && open.compare && html`<${Compare} items=${list.items || []} first=${open.compare} onClose=${() => setOpen(null)} />`}
    <${ReplayBar} duration=${(name) => ((list.items || []).find((it) => it.name === name) || {}).duration_s} />
    <${Card} title=${rec.running ? t('Opname loopt') : t('Nieuwe opname')} icon="record">
      ${rec.running ? html`<div class="col" style="gap:14px">
          <div class="row wrap" style="gap:10px 28px">
            <${Status} level="crit" icon="record">${t('Bezig met opnemen')}<//>
            <span class="mono small ellipsis">${rec.name}</span>
          </div>
          <div class="tiles">
            <div class="tile" style="height:96px" title=${rec.started ? t('Gestart om {clock}', { clock: clock(rec.started) }) : undefined}><span class="lbl">${t('Duur')}</span><span class="big num" style="font-size:28px">${elapsed != null ? elapsedClock(elapsed) : '—'}</span></div>
            <div class="tile" style="height:96px"><span class="lbl">${t('Berichten')}</span><span class="big num">${num(rec.frames)}</span></div>
            <div class="tile" style="height:96px"><span class="lbl">${t('Grootte')}</span><span class="big num" style="font-size:28px">${bytesText(rec.bytes)}</span></div>
          </div>
          <form class="row" onSubmit=${(e) => { e.preventDefault(); doMark(); }}>
            <input class="inp grow" value=${mark} onInput=${(e) => setMark(e.currentTarget.value)} placeholder=${t('Notitie bij markering (bv. “raam open”)')} aria-label=${t('Notitie bij markering')} />
            <${Btn} type="submit" icon="flag">${t('Markeer')}<//>
          </form>
          <p class="tiny faint" style="margin:0">${t('Tip: druk op Markeer net vóór en na je een knop in de auto bedient. Zo vind je het bericht snel terug.')}</p>
          <div class="row"><${AsyncBtn} kind="danger" icon="stop" onClick=${stop}>${t('Stop opname')}<//></div>
        </div>`
      : html`<div class="col" style="gap:12px">
          ${!connected && html`<${Note} level="info">${t('Verbind eerst een adapter die CAN kan meelezen.')} <a href="#connect">${t('Naar Verbinden ›')}</a><//>`}
          <div class="form-grid">
            <${Field} label=${t('Formaat')}><select class="inp" value=${fmt} onChange=${(e) => setFmt(e.currentTarget.value)}>
              ${Object.entries(FORMATS()).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select><//>
            <${Field} label=${t('Notitie (optioneel)')}><input class="inp" value=${note} onInput=${(e) => setNote(e.currentTarget.value)} placeholder=${t('bv. rit naar het werk')} /><//>
          </div>
          <div class="row"><${AsyncBtn} kind="primary" icon="record" onClick=${start} disabled=${!connected}>${t('Start opname')}<//></div>
        </div>`}
    <//>
    <${Card} title=${t('Opgeslagen opnames')} icon="doc" flush sub=${list.items ? t('{length} bestand{v}', { length: list.items.length, v: list.items.length === 1 ? '' : 'en' }) : null}
      actions=${html`<input type="file" class="sr" tabindex="-1" ref=${fileRef} accept=".asc,.log,.csv,.crtd,.blf,.jsonl,.trc,.pcap,.pcapng,.txt,.mf4,.mdf,.dat,.bz2,.zst,.rlog,.qlog" onChange=${importFile} aria-label=${t('Logbestand kiezen')} />
        <${Btn} sm icon="upload" busy=${importing} onClick=${() => fileRef.current && fileRef.current.click()}>${t('Importeren')}<//>
        ${list.items && list.items.length > 0 && html`<${Btn} sm onClick=${() => setOpen({ compare: list.items[0].name })}>${t('Vergelijken')}<//>`}
        <${Btn} sm kind="ghost" icon="refresh" label=${t('Vernieuwen')} title=${t('Vernieuwen')} onClick=${load} />`}>
      ${list.error && html`<div style="padding:0 16px 16px"><${ErrorNote} error=${list.error} onRetry=${load} /></div>`}
      ${!list.items && !list.error && html`<div style="padding:0 16px 16px"><div class="prog ind"><i></i></div></div>`}
      ${list.items && !list.items.length && html`<${Empty} icon="record" title=${t('Nog geen opnames')}>${t('Start een opname terwijl je rijdt of een functie in de auto bedient.')}<//>`}
      ${list.items && list.items.length > 0 && html`
        <div class="row wrap small" style="padding:4px 16px 10px;gap:8px 16px">
          <span class="muted">${t('Afspelen:')}</span>
          <label class="check">${t('snelheid')} <select class="inp" style="width:auto;height:32px" value=${speed} onChange=${(e) => setSpeed(e.currentTarget.value)}>
            ${['0.5', '1', '2', '5', '10'].map((x) => html`<option value=${x}>${x}×</option>`)}</select></label>
          <label class="check"><input type="checkbox" checked=${loop} onChange=${(e) => setLoop(e.currentTarget.checked)} />${t('herhalen')}</label>
        </div>
        <p class="small muted" style="margin:0;padding:0 16px 10px">${t('In een opname kan je chassisnummer staan. Denk daaraan als je ze met iemand deelt.')}</p>
        <div class="list">${list.items.map((it) => html`<div class="li top" key=${it.name}>
          <span class="lead"><${Icon} name="doc" size=${17} /></span>
          <div class="grow col" style="gap:8px">
            <div class="col" style="gap:0"><span class="t mono" style="font-size:14px;overflow-wrap:anywhere">${it.name}</span>
              <span class="s">${dateTime(it.started)} · ${durText(it.duration_s)} · ${num(it.frames)} ${t('berichten')} · ${bytesText(it.size)} · ${(it.format || '').toUpperCase()}</span></div>
            <div class="row" style="gap:6px">
              <${Btn} sm icon="search" onClick=${() => { setOpen({ view: it.name }); window.scrollTo(0, 0); }} disabled=${rec.running && it.name === rec.name}>${t('Bekijken')}<//>
              <${Btn} sm icon="play" onClick=${() => replay(it)} disabled=${rec.running}>${t('Afspelen')}<//>
              <a class="btn sm" href=${`/api/recordings/${encodeURIComponent(it.name)}`} download=${it.name} aria-label=${t('Download {name}', { name: it.name })}><${Icon} name="download" />${t('Download')}</a>
              <span class="spacer"></span>
              <${Btn} sm kind="ghost" icon="trash" title=${t('Verwijder')} label=${t('Verwijder {name}', { name: it.name })} onClick=${() => remove(it)} disabled=${rec.running && it.name === rec.name} />
            </div>
          </div>
        </div>`)}</div>`}
    <//>
    ${dlg}
  </div>`;
}
