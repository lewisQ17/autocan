// Rijden > Meten > Rondetijden: bring in a route from another logger, and save a session for other programs.
import { html, useState, useRef } from '../../lib.js';
import { api, toast, errText } from '../../api.js';
import { Btn, Note } from '../../ui.js';
import { t, tn } from '../../i18n.js';
import { fetchFile } from './files-get.js';

/** Button that reads a VBO, GPX, NMEA or CSV file and adds its laps. onDone(id): the new session. */
export function LapImport({ onDone }) {
  const ref = useRef(null);
  const [busy, setBusy] = useState(false);
  const [notes, setNotes] = useState([]);
  const read = async (e) => {
    const f = e.currentTarget.files && e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!f) return;
    const form = new FormData();
    form.append('file', f, f.name);
    setBusy(true); setNotes([]);
    try {
      const r = await api('/api/v9/files/laps/import', { method: 'POST', form, timeout: 300000 });
      toast('ok', tn('{n} ronde ingelezen.', '{n} rondes ingelezen.', r.laps));
      setNotes(r.notes || []);
      if (onDone) onDone(r.id);
    } catch (err) { toast('error', errText(err)); }
    setBusy(false);
  };
  return html`<div class="col" style="gap:8px;margin-bottom:12px" data-lap-import>
    <div class="row wrap" style="gap:8px"><input type="file" class="sr" ref=${ref} accept=".vbo,.gpx,.nmea,.csv,.txt,.log" onChange=${read} aria-label=${t('Bestand met een gereden route kiezen')} />
      <${Btn} sm icon="upload" busy=${busy} onClick=${() => ref.current && ref.current.click()}>${t('Rit van een andere lapteller inlezen')}<//>
      <span class="small muted">${t('VBO, GPX, NMEA of CSV met posities')}</span></div>
    ${notes.length > 0 && html`<${Note} level="info"><ul style="margin:0;padding-left:18px">${notes.map((n) => html`<li key=${n}>${n}</li>`)}</ul><//>`}
  </div>`;
}

/** The two files of a saved lap session (kind "laps") or a trip (kind "trips"). */
export function RouteFiles({ kind = 'laps', id }) {
  const save = (ext) => () => fetchFile(`/api/v9/files/${kind}/${encodeURIComponent(id)}.${ext}`, `autocan-${kind === 'laps' ? 'rondes' : 'rit'}-${id}.${ext}`);
  return html`<${Btn} sm icon="download" onClick=${save('vbo')} title=${t('Voor programma\'s die VBO lezen')}>VBO<//>
    <${Btn} sm icon="download" onClick=${save('ld')} title=${t('Voor MoTeC i2. Onofficieel formaat, niet in dat programma geprobeerd.')}>.ld<//>`;
}
