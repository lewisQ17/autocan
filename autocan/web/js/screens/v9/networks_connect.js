// Parts of area networks inside the connect screen: bus speeds, CAN FD and the hint that a bus looks like CAN FD.
import { html, useState, useEffect } from '../../lib.js';
import { get } from '../../api.js';
import { Btn, Note } from '../../ui.js';
import { t } from '../../i18n.js';
import { num } from '../../format.js';
import { connectTo } from '../connect.js';

// Slow body buses and the fast data part of CAN FD; the values are bit/s.
export const BITRATES = ['33333', '50000', '83333', '95238', '125000', '250000', '500000', '1000000'];
export const FD_RATES = ['2000000', '5000000'];
export const kbit = (b) => num(Number(b) / 1000, Number(b) % 1000 ? 1 : 0);

/** Connection options for the speed fields: choosing a fast data rate switches on everything CAN FD needs. */
export function speedOptions(f) {
  const out = { bitrate: Number(f.bitrate) || 500000 };
  return FD_RATES.includes(f.fd) ? { ...out, fd: true, data_bitrate: Number(f.fd), isotp_fd: true } : out;
}

/** While connected: does this bus look like CAN FD although we listen as if it is not? One press connects again the right way. */
export function FdHint({ adapter }) {
  const [hint, setHint] = useState(null);
  const raw = !!adapter && (adapter.kind === 'pythoncan' || adapter.kind === 'gvret');
  useEffect(() => {
    if (!raw) { setHint(null); return undefined; }
    let alive = true;
    const ask = () => get('/api/v9/networks/bus-hint').then((h) => { if (alive) setHint(h.hint ? h : null); }, () => {});
    const timer = setInterval(ask, 4000);
    return () => { alive = false; clearInterval(timer); };
  }, [raw, adapter && adapter.address]);
  if (!raw || !hint) return null;
  return html`<${Note} level="warn" title=${hint.hint === 'fd' ? t('Deze bus gebruikt CAN FD') : t('Bijna alleen foutmeldingen op deze bus')}>
    <p style="margin:0 0 8px">${hint.hint === 'fd' ? t('Met de gewone instelling antwoorden nieuwere modules misschien niet.')
      : t('De snelheid klopt niet, of de auto gebruikt CAN FD en je adapter luistert gewoon. Kijk eerst of de CAN-bitrate juist is.')}</p>
    <${Btn} sm onClick=${() => connectTo(hint.retry)}>${t('Opnieuw verbinden met CAN FD')}<//>
  <//>`;
}
