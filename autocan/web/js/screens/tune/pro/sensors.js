// Tunen > Sensoren: external wideband lambda and EGT onto the live bus (backend autocan/tune/pro/sensors.py). Shows the honest protocol
// list, lets the person describe a channel, and shows the live values. Nothing here is tested on a real sensor.
// Names live in names.js.
import { html, useState, useEffect } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Empty, Field, Status } from '../../../ui.js';
import { get, put, post, toast, errText } from '../../../api.js';
import { useExpert } from '../../../widgets.js';

import { PRO_SENSORS } from '../../../names.js';
import { t } from '../../../i18n.js';
import { decSep } from '../../../i18n-data.js';
const { N } = PRO_SENSORS;
const P = '/api/tune/pro/sensors';
const TEMPLATE_AEM = { id: 'wideband', type: 'aem_xseries', arb_id: 0x180, index: 1, stoich: 14.7, label: 'AEM X-Series' };
const val = (e) => e.currentTarget.value;
const fmt = (v) => (typeof v === 'number' ? String(Math.round(v * 1000) / 1000).replace('.', decSep()) : '–');

// One form per built-in sensor type (sensors.py parse_channel). Numbers are typed as text and converted on save; the backend checks.
const TYPES = [['aem_xseries', 'AEM X-Series (CAN)'], ['spartan3_can', '14Point7 Spartan 3 (CAN)'], ['innovate_isp2', 'Innovate ISP2 (LC-1, LM-1, serieel)'], ['can_fields', 'Eigen CAN-bericht'], ['dbc_analog', '0-5 V via CAN-module (DBC)'], ['serial_frame', 'Eigen serieel frame']];
const FIELD0 = { role: 'lambda', offset: '0', width: '2', scale: '0.001', add: '0', signed: false, big_endian: true, unit: '' };
const BLANK = {
  aem_xseries: { arb_id: '0x180', stoich: '14.7' },
  spartan3_can: { arb_id: '0x400', stoich: '14.7' },
  innovate_isp2: { address: '', baud: '19200' },
  can_fields: { arb_id: '0x600', extended: false, field: { ...FIELD0 } },
  dbc_analog: { source_key: '', role: 'lambda', volt_lo: '0', volt_hi: '5', val_lo: '0.68', val_hi: '1.36' },
  serial_frame: { address: '', baud: '9600', sync: 'B2', length: '6', checksum: 'none', field: { ...FIELD0, offset: '1' } },
};
const n = (v) => { const t = String(v ?? '').trim().replace(',', '.'); if (t === '') return undefined; const x = /^0x/i.test(t) ? parseInt(t, 16) : Number(t); return Number.isFinite(x) ? x : NaN; };
export function channelFrom(type, f, index) {
  const base = { id: f.id || `${type}${index}`, type, label: f.label || '', index: n(f.index) || index };
  const field = (x) => ({ role: x.role, offset: n(x.offset), width: n(x.width), scale: n(x.scale), add: n(x.add), signed: !!x.signed, big_endian: !!x.big_endian, unit: x.unit || '', index: base.index });
  if (type === 'aem_xseries' || type === 'spartan3_can') return { ...base, arb_id: n(f.arb_id), stoich: n(f.stoich) };
  if (type === 'innovate_isp2') return { ...base, transport: 'serial', address: f.address, options: { baud: n(f.baud) } };
  if (type === 'can_fields') return { ...base, arb_id: n(f.arb_id), extended: !!f.extended, stoich: n(f.stoich) || 14.7, fields: [field(f.field)] };
  if (type === 'dbc_analog') return { ...base, source_key: f.source_key, role: f.role, volt_lo: n(f.volt_lo), volt_hi: n(f.volt_hi), val_lo: n(f.val_lo), val_hi: n(f.val_hi) };
  return { ...base, transport: 'serial', address: f.address, options: { baud: n(f.baud) }, sync: f.sync, length: n(f.length), checksum: f.checksum, fields: [field(f.field)] };
}

function SensorForm({ index, onSave, onCancel }) {
  const [type, setType] = useState('aem_xseries');
  const [f, setF] = useState({ label: '', ...BLANK.aem_xseries });
  const pickType = (t) => { setType(t); setF({ label: f.label, ...BLANK[t] }); };
  const inp = (k, label, hint, o = {}) => html`<${Field} label=${label} help=${hint}><input class=${`inp ${o.num ? 'num' : ''}`} inputmode=${o.num ? 'decimal' : undefined} value=${f[k] ?? ''} onInput=${(e) => setF({ ...f, [k]: val(e) })} aria-label=${label} /><//>`;
  const fld = (k, label, o = {}) => html`<${Field} label=${label}><input class=${`inp ${o.num ? 'num' : ''}`} inputmode=${o.num ? 'decimal' : undefined} value=${f.field[k] ?? ''} onInput=${(e) => setF({ ...f, field: { ...f.field, [k]: val(e) } })} aria-label=${label} /><//>`;
  const fieldRow = () => html`<div class="row wrap" style="gap:8px">
    <${Field} label=${t('Wat meet het')}><select class="inp" value=${f.field.role} onChange=${(e) => setF({ ...f, field: { ...f.field, role: val(e) } })}>
      <option value="lambda">${t('Lambda')}</option><option value="afr">AFR</option><option value="egt">${t('Uitlaatgastemperatuur')}</option></select><//>
    ${fld('offset', t('Byte-positie'), { num: true })}
    <${Field} label=${t('Breedte')}><select class="inp" value=${f.field.width} onChange=${(e) => setF({ ...f, field: { ...f.field, width: val(e) } })}><option value="1">${t('1 byte')}</option><option value="2">${t('2 bytes')}</option><option value="4">${t('4 bytes')}</option></select><//>
    ${fld('scale', t('Schaal (×)'), { num: true })}${fld('add', t('Optelling (+)'), { num: true })}
    <label class="check"><input type="checkbox" checked=${f.field.big_endian} onChange=${(e) => setF({ ...f, field: { ...f.field, big_endian: e.currentTarget.checked } })} /> ${t('Hoogste byte eerst')}</label>
    <label class="check"><input type="checkbox" checked=${f.field.signed} onChange=${(e) => setF({ ...f, field: { ...f.field, signed: e.currentTarget.checked } })} /> ${t('Met teken')}</label>
  </div>`;
  return html`<div class="stack" style="gap:8px" data-sensor-form=${type}>
    <div class="row wrap" style="gap:8px">
      <${Field} label=${t('Soort sensor')}><select class="inp" value=${type} onChange=${(e) => pickType(val(e))} aria-label=${t('Soort sensor')}>${TYPES.map(([k, l]) => html`<option key=${k} value=${k}>${t(l)}</option>`)}</select><//>
      ${inp('label', t('Naam'), t('Vrij te kiezen'))}
    </div>
    ${type === 'spartan3_can' && html`<div class="row wrap" style="gap:8px">${inp('arb_id', t('CAN-id'), t('Standaard 0x400; is op het toestel instelbaar'), { num: true })}${inp('stoich', t('Stoichiometrische AFR'), t('Benzine 14,7'), { num: true })}</div>`}
    ${type === 'innovate_isp2' && html`<div class="row wrap" style="gap:8px">${inp('address', t('Seriële poort'), t('bv. /dev/tty.usbserial-1'))}${inp('baud', t('Baud'), t('Standaard 19200'), { num: true })}</div>
      <p class="small muted" style="margin:0">${t('AutoCAN luistert alleen en stuurt nooit een commando naar de sensor. Alleen ISP2 (met koptwoord); ISP1 wordt niet ondersteund. Meerdere sensoren in één toestel krijgen opeenvolgende nummers vanaf het sensornummer.')}</p>`}
    ${type === 'aem_xseries' && html`<div class="row wrap" style="gap:8px">${inp('arb_id', t('CAN-id'), t('0x180 t/m 0x18F'), { num: true })}${inp('stoich', t('Stoichiometrische AFR'), t('Benzine 14,7'), { num: true })}</div>`}
    ${type === 'can_fields' && html`<div class="row wrap" style="gap:8px">${inp('arb_id', t('CAN-id'), t('Uit de handleiding van je module'), { num: true })}
      <label class="check"><input type="checkbox" checked=${f.extended} onChange=${(e) => setF({ ...f, extended: e.currentTarget.checked })} /> ${t('29-bit id')}</label></div>${fieldRow()}`}
    ${type === 'dbc_analog' && html`<div class="row wrap" style="gap:8px">${inp('source_key', t('Volt-signaal (sleutel)'), t('bv. dbc.ANALOG1.CH0'))}
      <${Field} label=${t('Wat meet het')}><select class="inp" value=${f.role} onChange=${(e) => setF({ ...f, role: val(e) })}><option value="lambda">${t('Lambda')}</option><option value="egt">${t('Uitlaatgastemperatuur')}</option></select><//>
      ${inp('volt_lo', t('Volt (laag)'), '', { num: true })}${inp('val_lo', t('Waarde bij laag'), '', { num: true })}${inp('volt_hi', t('Volt (hoog)'), '', { num: true })}${inp('val_hi', t('Waarde bij hoog'), '', { num: true })}</div>`}
    ${type === 'serial_frame' && html`<div class="row wrap" style="gap:8px">${inp('address', t('Seriële poort'), t('bv. /dev/tty.usbserial-1'))}${inp('baud', t('Baud'), '', { num: true })}
      ${inp('sync', t('Sync-bytes (hex)'), t('bv. B2'))}${inp('length', t('Framelengte (bytes)'), '', { num: true })}
      <${Field} label=${t('Controlesom')}><select class="inp" value=${f.checksum} onChange=${(e) => setF({ ...f, checksum: val(e) })}><option value="none">${t('Geen')}</option><option value="sum8">${t('Som (8 bit)')}</option><option value="xor8">${t('XOR (8 bit)')}</option></select><//></div>${fieldRow()}`}
    <p class="small muted" style="margin:0">${t('Posities, schaal en ijkpunten haal je uit de handleiding van je module. AutoCAN raadt ze niet.')}</p>
    <div class="row wrap" style="gap:8px"><${AsyncBtn} sm kind="primary" onClick=${() => onSave(channelFrom(type, f, index))}>${t('Sensor opslaan')}<//><${Btn} sm kind="ghost" onClick=${onCancel}>${t('Annuleren')}<//></div>
  </div>`;
}

function Protocols({ items }) {
  return html`<div class="stack" data-sensor-protocols>${items.map((p) => html`<div class="li" key=${p.id}>
    <div class="grow"><b>${p.naam}</b><div class="small muted">${p.uitleg_nl}</div>${p.bron && html`<div class="small muted">${t('Bron:')} <a href=${p.bron} target="_blank" rel="noopener noreferrer">${p.bron}</a></div>`}</div>
    <${Status} level=${p.status === 'onbekend' ? 'off' : 'ok'}>${p.status === 'onbekend' ? t('Niet ingebouwd') : t('Ingebouwd')}<//></div>`)}</div>`;
}

export function SensorsPanel() {
  const [st, setSt] = useState(null);
  const [err, setErr] = useState(null);
  const [draft, setDraft] = useState(null);
  const [adding, setAdding] = useState(false);
  const expert = useExpert();
  const load = () => get(P).then((r) => { setSt(r); setErr(null); }).catch((e) => setErr(errText(e)));
  useEffect(() => { load(); const t = setInterval(load, 2000); return () => clearInterval(t); }, []);
  const badLabel = (ty) => (ty === 'spartan3_can' ? t('met onverwachte lengte') : ty === 'innovate_isp2' ? t('met onbekend pakketformaat') : ty === 'serial_frame' ? t('met foute controlesom') : t('onleesbaar'));
  const chans = (st && st.channels) || [];
  const save = (next) => put(P, { channels: next }).then((r) => { setSt(r); toast('ok', t('Sensoren opgeslagen.')); return true; }).catch((e) => { toast('error', errText(e)); return false; });
  const clean = () => chans.map(({ ok, rejected, bad_frames, last, age_s, ...c }) => c);
  const addForm = async (c) => { if (await save([...clean(), c])) setAdding(false); };
  const addAem = () => save([...chans.map(({ ok, rejected, bad_frames, last, age_s, ...c }) => c), { ...TEMPLATE_AEM, id: `wideband${chans.length + 1}`, index: chans.length + 1 }]);
  const remove = (id) => save(chans.filter((c) => c.id !== id).map(({ ok, rejected, bad_frames, last, age_s, ...c }) => c));
  const saveJson = () => { try { const o = JSON.parse(draft); save([...chans.map(({ ok, rejected, bad_frames, last, age_s, ...c }) => c), o]); setDraft(null); } catch (e) { toast('error', t('Dit is geen geldige JSON.')); } };
  return html`<${Card} title=${t(N.title)} icon="gauge" sub=${t(N.sub)} id="tn-sensors">
    <div class="stack" data-tune-sensors>
      <${Note} level="info" title=${t('Eerlijk over wat ingebouwd is')}>${t(N.honest)}<//>
      ${err && html`<${Note} level="warn" title=${t('Niet te lezen')}>${err}<//>`}
      ${st && html`<${Protocols} items=${st.protocols || []} />`}
      ${chans.length === 0 ? html`<${Empty} icon="info" title=${t(N.none)} />` : chans.map((c) => html`<div class="li" key=${c.id} data-sensor-channel=${c.id}>
        <div class="grow"><b>${c.label || c.id}</b> <span class="small muted">${c.type}</span>${c.state && c.state !== 'ok' && html` <${Status} level="warn">${c.state_nl}<//>`}
          <div class="small">${Object.entries(c.last || {}).map(([k, v]) => `${k}: ${fmt(v)}`).join(' · ') || t('Nog geen waarde ontvangen')}</div>
          <div class="small muted">${t('{ok} goed, {rej} weggelaten', { ok: c.ok, rej: c.rejected })}${c.bad_frames ? `, ${c.bad_frames} ${badLabel(c.type)}` : ''}${c.age_s != null ? `, ${t('laatste {s} s geleden', { s: fmt(c.age_s) })}` : ''}</div></div>
        <${Btn} sm=${true} onClick=${() => remove(c.id)}>${t('Verwijderen')}<//></div>`)}
      <div class="row wrap" style="gap:8px">
        <${Btn} sm=${true} icon="plus" onClick=${addAem}>AEM X-Series toevoegen<//>
        <${Btn} sm=${true} onClick=${() => setAdding(!adding)} pressed=${adding}>${t('Sensor toevoegen')}<//>
        ${expert && html`<${Btn} sm=${true} onClick=${() => setDraft(draft == null ? JSON.stringify({ id: 'egt1', type: 'can_fields', arb_id: 1536, extended: false, fields: [{ role: 'egt', offset: 0, width: 2, scale: 0.1, index: 1 }] }, null, 1) : null)}>${t('Kanaal als JSON (expert)')}<//>`}
        <${AsyncBtn} sm=${true} onClick=${() => post(`${P}/start`, {}).then(load)}>${t('Starten')}<//>
        <${AsyncBtn} sm=${true} onClick=${() => post(`${P}/stop`, {}).then(load)}>${t('Stoppen')}<//>
      </div>
      ${adding && html`<${SensorForm} index=${chans.length + 1} onSave=${addForm} onCancel=${() => setAdding(false)} />`}
      ${expert && draft != null && html`<${Field} label=${t('Kanaalbeschrijving (JSON)')} help=${t('Id, byte-positie, breedte, volgorde en schaal haal je uit de handleiding van je module.')}>
        <textarea class="inp" rows="9" value=${draft} onInput=${(e) => setDraft(val(e))} aria-label=${t('Kanaalbeschrijving')}></textarea>
        <${Btn} sm=${true} onClick=${saveJson}>${t('Opslaan')}<//><//>`}
      <p class="small muted" style="margin:0">${t('Sleutels op de bus: ext_lambda, ext_afr, egt_1... Neem ze in je log op via de extra kolommen.')}</p>
    </div><//>`;
}
export default SensorsPanel;
