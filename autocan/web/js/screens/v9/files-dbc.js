// A loaded DBC saved in the format someone else works with.
import { html } from '../../lib.js';
import { toast } from '../../api.js';
import { t, tn } from '../../i18n.js';
import { fetchFile } from './files-get.js';

export function SaveDbcAs({ name }) {
  const save = async (fmt) => {
    const left = Number(await fetchFile(`/api/v9/files/dbc?name=${encodeURIComponent(name)}&fmt=${fmt}`, `${name}.${fmt}`, 'X-Left-Out')) || 0;
    if (left) toast('warn', tn('{n} bericht past niet in dit formaat en is weggelaten.', '{n} berichten passen niet in dit formaat en zijn weggelaten.', left));
  };
  return html`<select class="inp" style="width:auto;flex:none;height:32px" value="" aria-label=${t('{naam} opslaan als', { naam: name })}
      onChange=${(e) => { const fmt = e.currentTarget.value; e.currentTarget.value = ''; if (fmt) save(fmt); }}>
    <option value="">${t('Opslaan als')}</option><option value="dbc">DBC</option><option value="kcd">KCD</option><option value="sym">SYM</option></select>`;
}
