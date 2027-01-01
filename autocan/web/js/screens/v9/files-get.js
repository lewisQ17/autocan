// Download a file made by the server; an error becomes a message and never a broken file.
import { toast, errText } from '../../api.js';
import { saveBlob } from '../../widgets.js';
import { t, getLang } from '../../i18n.js';

/** Returns the value of `header` (or '') when the file came, null when it did not. */
export async function fetchFile(url, filename, header) {
  try {
    const res = await fetch(url, { cache: 'no-store', headers: { 'X-AutoCAN-Lang': getLang() } });
    if (!res.ok) {
      let msg = t('Downloaden lukte niet (fout {status}).', { status: res.status });
      try { const j = JSON.parse(await res.text()); if (typeof j.error === 'string' && j.error.length < 300) msg = j.error; } catch { /* the general sentence stays */ }
      toast('error', msg);
      return null;
    }
    saveBlob(await res.blob(), filename.replace(/[\\/:*?"<>|]+/g, '_'));
    toast('ok', t('Bestand gedownload. Kijk bij je downloads.'));
    return (header && res.headers.get(header)) || '';
  } catch (e) { toast('error', errText(e)); return null; }
}
