// Requests of the write screen's extra parts (autocan/flashtools/routes.py). The write itself stays in tune/common.js (T.flashStart ...).
import { get, post, api } from '../../api.js';
import { saveFile } from '../export.js';

const BASE = '/api/v8/flashtools';
const enc = encodeURIComponent;
export const F = {
  status: () => get(`${BASE}/status`, { timeout: 30000 }),
  backups: () => get(`${BASE}/backups`, { timeout: 60000 }),
  readBackup: () => post(`${BASE}/backups`, { charger_connected: true }, { timeout: 30000 }),
  restore: (id) => post(`${BASE}/backups/${enc(id)}/restore`, {}, { timeout: 60000 }),
  recover: (action, serial) => post(`${BASE}/recover`, { action, serial }, { timeout: 60000 }),
  image: (file) => { const f = new FormData(); f.append('file', file); return api(`${BASE}/image`, { method: 'POST', form: f, timeout: 120000 }); },
  logs: () => get(`${BASE}/logs`),
  memory: (start, length, charger) => post(`${BASE}/memory`, { start, length, charger_connected: charger }, { timeout: 180000 }),
  configs: () => get(`${BASE}/configs`, { timeout: 30000 }),
  readConfig: () => post(`${BASE}/configs`, {}),
  compare: (a, b) => post(`${BASE}/configs/compare`, { a, b }, { timeout: 30000 }),
  saveBackup: (id) => saveFile(`${BASE}/backups/${enc(id)}`, `autocan-backup-${id}.bin`),
  saveLog: (id) => saveFile(`${BASE}/logs/${enc(id)}`, `${id}.log`),
  saveConfig: (id) => saveFile(`${BASE}/configs/${enc(id)}`, `autocan-${id}.json`),
};
