// One count of "how many kinds of CAN messages has AutoCAN seen", for Ontdekken and the Monitor tab (docs/research/samenvoegplan.md, M7).
// Both screens look at the same bus; before this they printed "113 soorten" and "116 unieke ID's". The monitor's own table is the
// first-hand list (every id it has received); the decoder's count is only used while the monitor has seen nothing.
import { monitorRows } from './api.js';

/** @param {number|null|undefined} decodeIds  status.ids of GET /api/decode/status. Returns a number, or null when nothing was seen. */
export function messageKinds(decodeIds) {
  if (monitorRows.size > 0) return monitorRows.size;
  return typeof decodeIds === 'number' && Number.isFinite(decodeIds) ? decodeIds : null;
}
