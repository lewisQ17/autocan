// What is sending now: one poll for the whole CAN screen (fast while something runs), shared by its panels.
import { useEffect } from '../../lib.js';
import { createStore, useStore } from '../../store.js';
import { get, post, attempt } from '../../api.js';

export const CAN = '/api/v8/can';
export const sendState = createStore(null, 'canSend');   // answer of GET /state, null = not known
let users = 0;
let timer = null;

async function tick() {
  timer = null;
  if (document.visibilityState !== 'hidden') {
    try { sendState.set(await get(`${CAN}/state`, { timeout: 5000 })); } catch (e) { console.debug('zendstand', e.message); }
  }
  if (users && !timer) timer = setTimeout(tick, (sendState.get() || {}).active ? 400 : 2500);
}
export function useSendState() {
  useEffect(() => {
    users += 1;
    if (users === 1 && !timer) tick();
    return () => { users -= 1; if (!users) { clearTimeout(timer); timer = null; } };
  }, []);
  return useStore(sendState);
}
/** A changing request that answers with the new state; undefined when it was refused (the reason is shown). */
export async function act(path, body, okMsg) {
  const r = await attempt(() => post(CAN + path, body, { timeout: 60000 }), okMsg);
  if (r && r.rows) { sendState.set(r); if (users) { clearTimeout(timer); timer = setTimeout(tick, 200); } }
  return r;
}
