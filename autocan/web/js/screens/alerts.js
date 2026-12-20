// Meldingen: your own warnings ("waarschuw me als de motor te heet wordt"), with a sound on this device, phone included, per signal.
// Backend: GET/PUT /api/alerts (extras/alerts.py). The fixed safety warnings of AutoCAN stay as they are; these are extra.
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { get, put, toast, errText } from '../api.js';
import { Card, Btn, AsyncBtn, Empty, Note, ErrorNote, Status, Toggle, Field, Seg, Disclosure, useConfirm } from '../ui.js';
import { num } from '../format.js';
import { useExpert } from '../widgets.js';
import { useCar, keyFits } from '../car.js';
import { deviceSound, setDeviceSound, unlockSound, beep, soundUnlocked } from './alerttap.js';
import { t } from '../i18n.js';

const SIG_NL = () => ({
  coolant_temp: t('Koelvloeistoftemperatuur'), ecu_voltage: t('Accu'), rpm: t('Toerental'), oil_temp: t('Olietemperatuur'), fuel_level: t('Brandstofpeil'),
  speed: t('Snelheid'), intake_temp: t('Inlaatluchttemperatuur'), engine_load: t('Motorbelasting'), map: t('Inlaatdruk'),
});
const OPS = () => ([['>', t('hoger dan')], ['<', t('lager dan')], ['>=', t('hoger dan of gelijk aan')], ['<=', t('lager dan of gelijk aan')]]);
const SEVERITY = () => ([{ value: 'info', label: t('Ter info') }, { value: 'let op', label: t('Let op') }, { value: 'ernstig', label: t('Ernstig') }]);
const OTHER = '__andere';
const RULE_KEYS = ['id', 'signal', 'op', 'threshold', 'sustain_s', 'cooldown_s', 'severity', 'sound', 'enabled', 'only_if', 'name', 'message'];
const cleanRule = (r) => Object.fromEntries(RULE_KEYS.filter((k) => r[k] !== undefined && r[k] !== null).map((k) => [k, r[k]]));
const parseNum = (s) => { const v = Number(String(s).trim().replace(',', '.')); return String(s).trim() !== '' && Number.isFinite(v) ? v : null; };

const stateLook = (r) => (r.state === 'actief' ? [r.severity === 'ernstig' ? 'crit' : 'warn', t('Nu actief'), 'alert']
  : r.state === 'geen waarde' ? ['off', t('Geen waarde bekend'), 'minusCircle'] : ['ok', t('Rustig'), 'checkCircle']);

function SignalPicker({ value, onChange, signals, label, expert }) {
  const known = signals.some((s) => s.key === value);
  const [other, setOther] = useState(() => !!value && !known);
  const sel = other ? OTHER : value || '';
  const opts = signals.map((s) => ({ key: s.key, label: SIG_NL()[s.key] || s.label || s.key, unit: s.unit }));
  if (value && !known && !other) opts.push({ key: value, label: SIG_NL()[value] || value, unit: '' });
  opts.sort((a, b) => a.label.localeCompare(b.label, 'nl'));
  return html`<div class="col" style="gap:8px">
    <${Field} label=${label} help=${signals.length ? null : t('Verbind met de auto om te zien welke waarden beschikbaar zijn. Je kan de naam ook zelf intypen.')}>
      <select class="inp" value=${sel} onChange=${(e) => { const v = e.currentTarget.value; if (v === OTHER) { setOther(true); onChange(''); } else { setOther(false); onChange(v); } }}>
        <option value="" disabled>${t('Kies een waarde…')}</option>
        ${opts.map((o) => html`<option key=${o.key} value=${o.key}>${o.label}${o.unit ? ` (${o.unit})` : ''}${expert ? ` · ${o.key}` : ''}</option>`)}
        <option value=${OTHER}>${t('Andere waarde (naam intypen)…')}</option>
      </select>
    <//>
    ${other && html`<${Field} label=${t('Naam van de waarde')} help=${t('Bijvoorbeeld coolant_temp, ecu_voltage of rpm. Kleine letters, cijfers, punt en underscore.')}><input class="inp mono" value=${value} placeholder="coolant_temp" onInput=${(e) => onChange(e.currentTarget.value.trim().toLowerCase())} /><//>`}
  </div>`;
}

function RuleForm({ init, signals, expert, busy, onSave, onCancel }) {
  const [f, setF] = useState(() => ({
    name: '', signal: '', op: '>', threshold: '', sustain_s: '5', cooldown_s: '60', severity: 'let op', message: '', sound: true, enabled: true,
    only: false, o_signal: '', o_op: '>', o_threshold: '', ...init,
  }));
  const [err, setErr] = useState(null);
  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));
  const unit = (signals.find((s) => s.key === f.signal) || {}).unit || '';
  const submit = async () => {
    const th = parseNum(f.threshold);
    const sustain = parseNum(f.sustain_s);
    if (!f.signal) { setErr(t('Kies eerst een waarde om in de gaten te houden.')); return; }
    if (th == null) { setErr(t('Vul een grens in als getal, bijvoorbeeld 105.')); return; }
    if (sustain == null || sustain < 0 || sustain > 600) { setErr(t('Hoe lang de grens aanhoudt moet tussen 0 en 600 seconden liggen.')); return; }
    const rule = { id: f.id, name: f.name || undefined, signal: f.signal, op: f.op, threshold: th, sustain_s: sustain, severity: f.severity,
      message: f.message || undefined, sound: f.sound, enabled: f.enabled };
    const cd = parseNum(f.cooldown_s);
    if (expert && cd != null) rule.cooldown_s = cd; else if (f.cooldown_s_keep != null) rule.cooldown_s = f.cooldown_s_keep;
    if (f.only) {
      const ot = parseNum(f.o_threshold);
      if (!f.o_signal || ot == null) { setErr(t('Vul bij "Alleen als" een waarde en een grens in, of zet het uit.')); return; }
      rule.only_if = { signal: f.o_signal, op: f.o_op, threshold: ot };
    }
    setErr(null);
    await onSave(rule);
  };
  return html`<${Card} title=${f.id ? t('Melding aanpassen') : t('Nieuwe melding')} icon="flag">
    <div class="col" style="gap:14px">
      <${SignalPicker} label=${t('Welke waarde?')} value=${f.signal} signals=${signals} expert=${expert} onChange=${(v) => set('signal', v)} />
      <div class="form-grid">
        <${Field} label=${t('Waarschuw als de waarde…')}>
          <select class="inp" value=${f.op} onChange=${(e) => set('op', e.currentTarget.value)}>${OPS().map(([v, t]) => html`<option key=${v} value=${v}>${t}</option>`)}</select>
        <//>
        <${Field} label=${t('Grens{v}', { v: unit ? ` (${unit})` : '' })}>
          <input class="inp" inputmode="decimal" value=${f.threshold} placeholder=${t('bijvoorbeeld 105')} onInput=${(e) => set('threshold', e.currentTarget.value)} />
        <//>
        <${Field} label=${t('Hoe lang moet dat aanhouden? (seconden)')} help=${t('Zo gaat het alarm niet af door één piek. 0 = meteen.')}>
          <input class="inp" inputmode="decimal" value=${f.sustain_s} onInput=${(e) => set('sustain_s', e.currentTarget.value)} />
        <//>
        ${expert && html`<${Field} label=${t('Minimum tijd tussen twee meldingen (seconden)')} help=${t('Tussen 5 en 3600.')}><input class="inp" inputmode="decimal" value=${f.cooldown_s} onInput=${(e) => set('cooldown_s', e.currentTarget.value)} /><//>`}
      </div>
      <div class="col" style="gap:6px"><span class="small muted">${t('Hoe ernstig is het?')}</span><${Seg} label=${t('Ernst')} value=${f.severity} onChange=${(v) => set('severity', v)} options=${SEVERITY()} /></div>
      <${Field} label=${t('Wat moet er staan? (mag leeg)')} help=${t('Een korte zin die je ziet als het alarm afgaat.')}><input class="inp" maxlength="140" value=${f.message} placeholder=${t('Rij rustig tot de motor afkoelt')} onInput=${(e) => set('message', e.currentTarget.value)} /><//>
      <${Field} label=${t('Naam (mag leeg)')}><input class="inp" maxlength="60" value=${f.name} onInput=${(e) => set('name', e.currentTarget.value)} /><//>
      <${Toggle} checked=${f.sound} onChange=${(v) => set('sound', v)} title=${t('Geluid bij deze melding')} sub=${t('Een korte piep op elk toestel waar AutoCAN open staat en geluid aan staat.')} />
      <${Toggle} checked=${f.only} onChange=${(v) => set('only', v)} title=${t('Alleen als nog iets anders waar is')} sub=${t('Bijvoorbeeld: laadspanning alleen controleren terwijl de motor draait.')} />
      ${f.only && html`<div class="col" style="gap:10px;padding-left:14px;border-left:2px solid var(--line)">
        <${SignalPicker} label=${t('Andere waarde')} value=${f.o_signal} signals=${signals} expert=${expert} onChange=${(v) => set('o_signal', v)} />
        <div class="form-grid">
          <${Field} label=${t('Moet zijn')}><select class="inp" value=${f.o_op} onChange=${(e) => set('o_op', e.currentTarget.value)}>${OPS().map(([v, t]) => html`<option key=${v} value=${v}>${t}</option>`)}</select><//>
          <${Field} label=${t('Grens')}><input class="inp" inputmode="decimal" value=${f.o_threshold} onInput=${(e) => set('o_threshold', e.currentTarget.value)} /><//>
        </div>
      </div>`}
      ${err && html`<${Note} level="crit">${err}<//>`}
      <div class="row wrap"><${AsyncBtn} kind="primary" icon="check" busy=${busy} onClick=${submit}>${t('Bewaren')}<//><${Btn} kind="ghost" onClick=${onCancel}>${t('Annuleren')}<//></div>
    </div>
  <//>`;
}

const fromPreset = (p) => ({
  name: p.name, signal: p.signal, op: p.op, threshold: String(p.threshold), sustain_s: String(p.sustain_s ?? 5), severity: p.severity || t('let op'),
  only: !!p.only_if, o_signal: p.only_if ? p.only_if.signal : '', o_op: p.only_if ? p.only_if.op : '>', o_threshold: p.only_if ? String(p.only_if.threshold) : '',
});
const fromRule = (r) => ({
  id: r.id, name: r.name || '', signal: r.signal, op: r.op, threshold: String(r.threshold), sustain_s: String(r.sustain_s ?? 0), cooldown_s: String(r.cooldown_s ?? 60),
  cooldown_s_keep: r.cooldown_s, severity: r.severity, message: r.message || '', sound: r.sound !== false, enabled: r.enabled !== false,
  only: !!r.only_if, o_signal: r.only_if ? r.only_if.signal : '', o_op: r.only_if ? r.only_if.op : '>', o_threshold: r.only_if ? String(r.only_if.threshold) : '',
});

function RuleRow({ r, unitOf, expert, onToggle, onEdit, onDelete }) {
  const [lvl, txt, icon] = stateLook(r);
  const unit = unitOf(r.signal);
  return html`<div class="li" style="align-items:flex-start;flex-wrap:wrap;padding-left:0;padding-right:0">
    <span class=${`c-${lvl}`} style="margin-top:2px"><${Icon} name=${icon} /></span>
    <div class="grow col" style="gap:2px;min-width:200px">
      <span class="t">${r.text_nl}</span>
      <span class="s num">${r.current != null ? `Nu: ${num(r.current, Math.abs(r.current) >= 100 ? 0 : 1)}${unit ? ` ${unit}` : ''}` : t('Nu: geen waarde bekend')}${r.sustain_s ? t(' · moet {num} s aanhouden', { num: num(r.sustain_s, 0) }) : ''}${r.only_if ? t(' · met extra voorwaarde') : ''}</span>
      ${r.message && html`<span class="s">${r.message}</span>`}
      ${expert && html`<span class="tiny faint mono">${r.signal}${r.only_if ? ` + ${r.only_if.signal}` : ''} · ${t('pauze')} ${num(r.cooldown_s, 0)} s</span>`}
      <span class="small"><${Status} level=${lvl} icon=${icon}>${txt}<//></span>
    </div>
    <div class="row wrap" style="gap:6px 16px;align-items:center">
      <${Toggle} checked=${r.enabled !== false} onChange=${(v) => onToggle(r, { enabled: v })} title=${t('Aan')} />
      <${Toggle} checked=${r.sound !== false} onChange=${(v) => onToggle(r, { sound: v })} title=${t('Geluid')} />
      <${Btn} sm kind="ghost" icon="settings" onClick=${() => onEdit(r)} title=${t('Aanpassen')} label=${t('{text_nl} aanpassen', { text_nl: r.text_nl })} />
      <${Btn} sm kind="ghost" icon="trash" onClick=${() => onDelete(r)} title=${t('Verwijderen')} label=${t('{text_nl} verwijderen', { text_nl: r.text_nl })} />
    </div>
  </div>`;
}

function DeviceSound() {
  const on = useStore(deviceSound);
  const [state, setState] = useState(soundUnlocked() ? 'ja' : 'onbekend');
  const test = () => {
    unlockSound();
    setTimeout(() => {
      const ok = beep('let op');
      setState(ok ? 'ja' : 'nee');
      if (!ok) toast('warn', t('Je browser liet geen geluid toe. Tik eerst ergens op de pagina, zet het volume van je toestel hoger en probeer opnieuw.'));
    }, 60);
  };
  return html`<div class="col" style="gap:10px">
    <${Toggle} checked=${on} onChange=${setDeviceSound} title=${t('Geluid op dit toestel')} sub=${t('Alleen voor dit toestel: op je telefoon kan het uit en op je laptop aan.')} />
    <div class="row wrap"><${Btn} sm icon="play" onClick=${test}>${t('Geluid testen')}<//>
      ${state === 'nee' && html`<span class="small c-warn">${t('Geen geluid mogelijk zonder aanraking van de pagina.')}</span>`}${state === 'ja' && html`<span class="small c-ok">${t('Geluid werkt.')}</span>`}</div>
    <p class="tiny faint" style="margin:0">${t('Het geluid werkt zolang AutoCAN open staat in de browser. Een browser geeft geen geluid als het scherm uit staat of de pagina gesloten is, en een telefoon op stil blijft stil. Het trillen werkt niet op elke telefoon.')}</p>
  </div>`;
}

export function AlertsScreen() {
  const expert = useExpert();
  const car = useCar();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [form, setForm] = useState(null);       // null | {init}
  const [saving, setSaving] = useState(false);
  const [ask, dlg] = useConfirm();
  const editing = useRef(false);
  const load = async () => {
    try { setData(await get('/api/alerts')); setError(null); } catch (e) { setError(e); }
  };
  useEffect(() => { load(); const id = setInterval(() => { if (!editing.current) load(); }, 3000); return () => clearInterval(id); }, []);
  editing.current = !!form;
  const save = async (body) => {
    setSaving(true);
    try { setData(await put('/api/alerts', body)); setError(null); return true; } catch (e) { toast('error', errText(e)); return false; } finally { setSaving(false); }
  };
  const rules = (data && data.rules) || [];
  const unitOf = (key) => ((data && data.signals) || []).find((s) => s.key === key)?.unit || '';
  const saveRule = async (rule) => {
    const next = rule.id ? rules.map((r) => (r.id === rule.id ? rule : cleanRule(r))) : [...rules.map(cleanRule), rule];
    if (await save({ rules: next })) { setForm(null); toast('ok', t('Melding bewaard.')); }
  };
  const toggle = (r, patch) => save({ rules: rules.map((x) => cleanRule(x.id === r.id ? { ...x, ...patch } : x)) });
  const remove = async (r) => {
    const ok = await ask({ title: t('Melding verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">${r.text_nl}</p>` });
    if (ok && (await save({ rules: rules.filter((x) => x.id !== r.id).map(cleanRule) }))) toast('ok', t('Melding verwijderd.'));
  };
  const full = data && rules.length >= (data.max_rules || 30);
  const presets = ((data && data.presets) || []).filter((p) => keyFits(car, p.signal));      // not an example for a value this car never gives
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Meldingen')}</h1><p>${t('Laat AutoCAN je waarschuwen met een melding en een piep, bijvoorbeeld als de motor te heet wordt. Wat er afging staat bij Uitgevoerd. Wil je meer dan een melding, zoals noteren of een opname starten? Kijk dan bij de')} <a href="#scripts?tab=bibliotheek">${t('Bibliotheek')}</a>.</p></div></div>
    ${error && !data ? html`<${ErrorNote} error=${error} onRetry=${load} />` : !data ? html`<${Card}><div class="prog ind"><i></i></div><//>` : html`<div class="stack">
      <div class="grid g2">
        <${Card} title=${t('Meldingen')} icon="flag" sub=${t('Naast de vaste waarschuwingen van AutoCAN')}>
          <div class="col" style="gap:12px">
            <${Toggle} checked=${data.enabled} onChange=${(v) => save({ enabled: v })} title=${t('Eigen meldingen aan')} sub=${t('Uit = geen enkele eigen melding gaat af.')} />
            <${Toggle} checked=${data.sound} onChange=${(v) => save({ sound: v })} title=${t('Geluid toestaan')} sub=${t('Een melding kan alleen piepen als dit aan staat én bij de melding zelf geluid aan staat.')} />
            ${data.help_nl && html`<p class="small muted" style="margin:0">${data.help_nl}</p>`}
          </div>
        <//>
        <${Card} title=${t('Op dit toestel')} icon="activity"><${DeviceSound} /><//>
      </div>
      ${form ? html`<${RuleForm} init=${form.init} signals=${data.signals || []} expert=${expert} busy=${saving} onSave=${saveRule} onCancel=${() => setForm(null)} />` : html`
        <${Card} title=${t('Jouw meldingen')} icon="alert" sub=${t('{length} van maximaal {v}', { length: rules.length, v: data.max_rules || 30 })}
          actions=${html`<${Btn} sm kind="primary" icon="flag" disabled=${full} onClick=${() => setForm({ init: {} })}>${t('Nieuwe melding')}<//>`}>
          ${rules.length === 0 ? html`<${Empty} icon="flag" title=${t('Nog geen eigen meldingen')}>${t('Maak er zelf een, of begin met een voorbeeld hieronder. Voorbeelden zijn richtwaarden: pas ze aan aan jouw auto.')}<//>`
            : html`<div class="list">${rules.map((r) => html`<${RuleRow} key=${r.id} r=${r} unitOf=${unitOf} expert=${expert} onToggle=${toggle} onEdit=${(x) => setForm({ init: fromRule(x) })} onDelete=${remove} />`)}</div>`}
        <//>
        ${presets.length > 0 && html`<${Card} title=${t('Voorbeelden')} icon="bulb" sub=${presets.length < (data.presets || []).length ? t('Tik om over te nemen en aan te passen. Voorbeelden voor waarden die jouw auto niet geeft, zijn weggelaten.') : t('Tik om over te nemen en aan te passen')}
          actions=${html`<a class="btn sm ghost" href="#scripts?tab=bibliotheek" id="more-examples">${t('Meer voorbeelden in de Bibliotheek ›')}</a>`}>
          <div class="list">${presets.map((p, i) => html`<button class="li btnlike" key=${i} onClick=${() => setForm({ init: fromPreset(p) })}>
            <div class="grow col" style="gap:1px"><span class="t">${p.name}</span><span class="s">${p.note_nl || ''}</span></div><span class="chev"><${Icon} name="chevRight" size=${16} /></span></button>`)}</div>
        <//>`}`}
    </div>`}
    ${dlg}
  </div>`;
}
