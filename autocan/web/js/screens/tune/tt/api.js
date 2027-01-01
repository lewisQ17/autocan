// Calls of /api/v8/tabletools/. One place, so the paths stay in step with autocan/tabletools/routes.py.
import { get, post, put, api } from '../../../api.js';

export const B = '/api/v8/tabletools';
const q = (o) => Object.entries(o).filter(([, v]) => v != null && v !== '').map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&');
const e = encodeURIComponent;

export const TT = {
  hex: (o) => get(`${B}/hex?${q(o)}`),
  overview: (o) => get(`${B}/hex/overview?${q(o)}`, { timeout: 30000 }),
  nextDiff: (image, other, after) => get(`${B}/hex/next?${q({ image, other, after })}`),
  own: () => get(`${B}/defs`),
  match: (image) => get(`${B}/match?${q({ image })}`),
  def: (id) => get(`${B}/defs/${e(id)}`),
  preview: (image, table) => post(`${B}/defs/preview`, { image, table }),
  saveTable: (body) => post(`${B}/defs/table`, body),
  deleteTable: (id, table) => api(`${B}/defs/${e(id)}/table`, { method: 'DELETE', body: { table } }),
  saveDef: (id, body) => put(`${B}/defs/${e(id)}`, body),
  copyDef: (id) => post(`${B}/defs/${e(id)}/copy`, {}),
  deleteDef: (id) => api(`${B}/defs/${e(id)}`, { method: 'DELETE' }),
  exportUrl: (id, fmt) => `${B}/defs/${e(id)}/export?fmt=${fmt}`,
  switches: (image, def) => get(`${B}/switches?${q({ image, def })}`),
  setSwitch: (image, def, id, state) => post(`${B}/switches`, { image, def, id, state }),
  locate: (body) => post(`${B}/takeover/locate`, body, { timeout: 120000 }),
  confirm: (body) => post(`${B}/takeover/confirm`, body, { timeout: 60000 }),
  library: () => get(`${B}/library`),
  noteImage: (id, name, note) => put(`${B}/library/image/${e(id)}`, { name, note }),
  noteTable: (def, table, note) => put(`${B}/library/table`, { def, table, note }),
  channels: () => get(`${B}/channels`),
  setChannel: (name, expr, unit) => post(`${B}/channels`, { name, expr, unit }),
  logData: (id, o = {}) => get(`${B}/logs/${e(id)}/data?${q(o)}`, { timeout: 30000 }),
  csvUrl: (id) => `${B}/logs/${e(id)}/csv`,
  deleteLog: (id) => api(`${B}/logs/${e(id)}`, { method: 'DELETE' }),
  importFile: (file) => { const f = new FormData(); f.append('file', file, file.name); return api('/api/v9/files/logs/import', { method: 'POST', form: f, timeout: 600000 }); },
  ldUrl: (id) => `/api/v9/files/logs/${e(id)}.ld`,
  shiftOf: (a, b) => get(`/api/v9/files/logs/shift?${q({ a, b })}`, { timeout: 60000 }),
  merge: (a, b, shift) => post('/api/v9/files/logs/merge', { a, b, shift }, { timeout: 120000 }),
  histogram: (body) => post(`${B}/histogram`, body, { timeout: 60000 }),
  correction: (body) => post(`${B}/correction`, body, { timeout: 60000 }),
};
