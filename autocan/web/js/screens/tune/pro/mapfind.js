// Tunen > Kaarten zoeken: find maps in an image WITHOUT a definition (own heuristics, like the "potential maps" search tuners know),
// compare with the original, name what you recognise and save it as an AutoCAN definition. AutoCAN never guesses what a map means:
// every found map is "overig" without a role until the person names it. The backend refuses names of forbidden tables.
import { html, useState, useEffect } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Field, Empty, Disclosure } from '../../../ui.js';
import { get, post } from '../../../api.js';
import { saveBlob } from '../../../widgets.js';
import { useSel, refreshTune, imageLabel, LoadError, toast, errText } from '../common.js';
import { ROLE_INFO, roleInfo, roleName, heatT, heatMix, minMax } from '../pure.js';

import { PRO_MAPFIND } from '../../../names.js';
import { t, tn } from '../../../i18n.js';
const { TXT, CONF, KIND } = PRO_MAPFIND;
// Names live here until they live in names.js.
const ROLES = Object.keys(ROLE_INFO).filter((r) => r !== 'other');
const hex = (n) => `0x${Number(n).toString(16).toUpperCase()}`;
const typeText = (c) => `${c.dtype}${c.dtype === 'u8' ? '' : c.big_endian ? ' big-endian' : ' little-endian'}`;
const sizeText = (c) => (c.kind === '2d' ? `${c.rows} × ${c.cols}` : c.kind === '1d' ? t('{n} punten', { n: c.cols }) : '1');

function Preview({ image, cand }) {
  const [p, setP] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => { setP(null); setErr(null); get(`/api/tune/pro/mapfind/preview?image=${image}&id=${encodeURIComponent(cand.id)}`).then(setP).catch(setErr); }, [image, cand.id]);
  if (err) return html`<${LoadError} error=${err} />`;
  if (!p) return html`<p class="small muted">${t('Laden…')}</p>`;
  const [lo, hi] = minMax(p.raw);
  return html`<div style="overflow-x:auto" data-mapfind-preview><table class="tbl small num" aria-label=${t('Ruwe waarden op {adres}', { adres: hex(cand.address) })}>
    ${p.x && html`<thead><tr><th></th>${p.x.map((v, i) => html`<th key=${i}>${v}</th>`)}</tr></thead>`}
    <tbody>${p.raw.map((row, r) => html`<tr key=${r}><th>${p.y ? p.y[r] : r + 1}</th>${row.map((v, c) => html`<td key=${c} style=${`background:color-mix(in srgb, var(--accent) ${heatMix(heatT(v, lo, hi))}%, transparent)`}>${v}</td>`)}</tr>`)}</tbody>
  </table><p class="small muted" style="margin:6px 0 0">${t('Ruwe waarden zonder schaal. Kleur = hoe hoog, niets anders.')}</p></div>`;
}

function NameForm({ cand, spec, onChange }) {
  const set = (k) => (e) => onChange({ ...spec, [k]: e.currentTarget.value });
  return html`<div class="stack" style="gap:8px" data-mapfind-name>
    <div class="row wrap" style="gap:10px;align-items:flex-end">
      <${Field} label=${t(TXT.name)} cls="grow"><input class="inp" value=${spec.name || ''} onInput=${set('name')} placeholder=${t('Bijvoorbeeld: Laaddruk doel')} /><//>
      <${Field} label=${t(TXT.unit)}><input class="inp" value=${spec.unit || ''} onInput=${set('unit')} /><//>
      <${Field} label=${t(TXT.scale)} help=${t('X = ruwe waarde. Voorbeeld: X*0.1')}><input class="inp" value=${spec.scale || ''} onInput=${set('scale')} placeholder="X" /><//>
      <${Field} label=${t(TXT.role)}><select class="inp" value=${spec.role || ''} onChange=${set('role')}><option value="">${t('Geen rol')}</option>${ROLES.map((r) => html`<option key=${r} value=${r}>${roleName(r)}</option>`)}</select><//>
    </div>
    ${cand.x_axis && html`<div class="row wrap" style="gap:10px;align-items:flex-end">
      <${Field} label=${t(TXT.xName)}><input class="inp" value=${spec.x_name || ''} onInput=${set('x_name')} /><//>
      <${Field} label=${t('Eenheid')}><input class="inp" value=${spec.x_unit || ''} onInput=${set('x_unit')} /><//>
      <${Field} label=${t('Schaal')}><input class="inp" value=${spec.x_scale || ''} onInput=${set('x_scale')} placeholder="X" /><//>
      ${cand.y_axis && html`<${Field} label=${t(TXT.yName)}><input class="inp" value=${spec.y_name || ''} onInput=${set('y_name')} /><//>
      <${Field} label=${t('Eenheid')}><input class="inp" value=${spec.y_unit || ''} onInput=${set('y_unit')} /><//>
      <${Field} label=${t('Schaal')}><input class="inp" value=${spec.y_scale || ''} onInput=${set('y_scale')} placeholder="X" /><//>`}
    </div>`}
    ${spec.role && html`<p class="small muted" style="margin:0">${roleInfo(spec.role)} ${t('Geef alleen een rol als je zeker weet wat de kaart doet: een profiel past hem dan aan.')}</p>`}
  </div>`;
}

/** Enter or space opens a row, like a click (rows are focusable: tab moves through them). */
const activate = (fn) => (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fn(); } };

function CandRow({ c, open, named, onOpen }) {
  return html`<tr key=${c.id} tabindex="0" aria-selected=${String(open)} aria-label=${t('{soort} op {adres}, {zekerheid}. Enter opent.', { soort: KIND[c.kind] ? t(KIND[c.kind]) : c.kind, adres: hex(c.address), zekerheid: CONF[c.confidence] ? t(CONF[c.confidence]) : c.confidence })}
    onClick=${onOpen} onKeyDown=${activate(onOpen)} style="cursor:pointer" data-mapfind-row>
    <td class="num">${hex(c.address)}</td><td>${KIND[c.kind] ? t(KIND[c.kind]) : c.kind}</td><td class="num">${sizeText(c)}</td><td>${typeText(c)}</td>
    <td>${CONF[c.confidence] ? t(CONF[c.confidence]) : c.confidence}</td><td class="small muted">${c.group ? t('kopie') : ''}${named ? ` · ${t(TXT.named)}` : ''}</td></tr>`;
}

export function MapFinder() {
  const sel = useSel();
  const images = (sel.base && sel.base.images) || [];
  const [image, setImage] = useState(sel.image || '');               // start with the image chosen in Tunen (the stock image by default)
  useEffect(() => { if (!image && sel.image) setImage(sel.image); }, [sel.image]);
  const [other, setOther] = useState('');
  const [res, setRes] = useState(null);
  const [cmp, setCmp] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState('');
  const [conf, setConf] = useState('middel');
  const [openId, setOpenId] = useState(null);
  const [names, setNames] = useState({});
  const run = async (what, fn) => { setBusy(what); setErr(null); try { await fn(); } catch (e) { setErr(e); } finally { setBusy(''); } };
  const scan = () => run('scan', async () => { const r = await post('/api/tune/pro/mapfind/scan', { image }, { timeout: 120000 }); setRes(r); setCmp(null); setOpenId(null); setNames({}); });
  const compare = () => run('cmp', async () => { const r = await post('/api/tune/pro/mapfind/compare', { a: image, b: other }, { timeout: 120000 }); setCmp(r); if (!res) setRes(await get(`/api/tune/pro/mapfind/candidates?image=${image}&limit=500`)); });
  const proposals = cmp ? cmp.regions.filter((g) => g.proposal).map((g) => g.proposal) : [];
  const order = { hoog: 0, middel: 1, laag: 2 };
  const items = (res ? res.items : []).filter((c) => order[c.confidence] <= order[conf]);
  const all = [...(res ? res.items : []), ...proposals];
  const byId = Object.fromEntries(all.map((c) => [c.id, c]));
  const chosen = Object.entries(names).filter(([, s]) => (s.name || '').trim()).map(([id, s]) => ({ id, ...s }));
  const body = () => ({ image, maps: chosen.map((s) => Object.fromEntries(Object.entries(s).filter(([, v]) => v !== '' && v != null))) });
  const download = () => run('dl', async () => { const r = await post('/api/tune/pro/mapfind/export', body()); saveBlob(new Blob([r.text], { type: 'application/json' }), r.filename); (r.warnings || []).forEach((w) => toast('warn', w)); });
  const save = () => run('save', async () => { const r = await post('/api/tune/pro/mapfind/save', body()); (r.warnings || []).forEach((w) => toast('warn', w)); toast('ok', t('Bewaard als definitie. Je vindt ze bij de kaartdefinities.')); refreshTune(); });
  const open = openId && byId[openId];
  return html`<${Card} title=${t(TXT.title)} icon="search" sub=${t(TXT.sub)} id="tn-mapfind">
    <div class="stack" data-mapfind>
      <p class="small muted" style="margin:0">${t(TXT.honest)}</p>
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t(TXT.image)} cls="grow"><select class="inp" value=${image} onChange=${(e) => { setImage(e.currentTarget.value); setRes(null); setCmp(null); }}><option value="">${t('Kies een beeld')}</option>${images.map((i) => html`<option key=${i.id} value=${i.id}>${imageLabel(i)}</option>`)}</select><//>
        <${AsyncBtn} kind="primary" icon="search" busy=${busy === 'scan'} disabled=${!image} onClick=${scan}>${t(TXT.search)}<//>
      </div>
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t(TXT.compareWith)} cls="grow" help=${t('Het gekozen beeld hierboven telt als origineel. Alleen even grote beelden.')}><select class="inp" value=${other} onChange=${(e) => setOther(e.currentTarget.value)}><option value="">${t('Geen')}</option>${images.filter((i) => i.id !== image).map((i) => html`<option key=${i.id} value=${i.id}>${imageLabel(i)}</option>`)}</select><//>
        <${AsyncBtn} icon="layers" busy=${busy === 'cmp'} disabled=${!image || !other} onClick=${compare}>${t(TXT.compare)}<//>
      </div>
      ${err && html`<${Note} level="warn" title=${t('Dat lukte niet')}>${errText(err)}<//>`}
      ${res && html`<div class="stack" style="gap:10px">
        <p class="small" style="margin:0"><b>${res.summary.count}</b> ${t('mogelijke kaarten · hoog {hoog}, middel {middel}, laag {laag} · meest gevonden type: {type}', { hoog: res.summary.by_confidence.hoog, middel: res.summary.by_confidence.middel, laag: res.summary.by_confidence.laag, type: res.summary.dominant })}${res.summary.groups ? ` · ${t('{n} keer dezelfde inhoud op een ander adres', { n: res.summary.groups })}` : ''}</p>
        <div class="chips" role="group" aria-label=${t('Zekerheid')}>${['hoog', 'middel', 'laag'].map((k) => html`<button key=${k} type="button" class="chip" aria-pressed=${String(conf === k)} onClick=${() => setConf(k)}>${k === 'laag' ? t('Alles') : k === 'middel' ? t('{niveau} en hoger', { niveau: t(CONF[k]) }) : t(CONF[k])}</button>`)}</div>
        ${!items.length ? html`<${Empty} icon="search" title=${t(TXT.none)}>${t(TXT.noneHelp)}<//>` : html`<div style="overflow-x:auto;max-height:340px"><table class="tbl small" data-mapfind-list>
          <thead><tr><th>${t('Adres')}</th><th>${t('Soort')}</th><th>${t('Grootte')}</th><th>${t('Type')}</th><th>${t('Zekerheid')}</th><th></th></tr></thead>
          <tbody>${items.map((c) => html`<${CandRow} key=${c.id} c=${c} open=${c.id === openId} named=${!!(names[c.id] && names[c.id].name)} onOpen=${() => setOpenId(c.id)} />`)}</tbody></table></div>`}
      </div>`}
      ${cmp && html`<div class="stack" style="gap:8px" data-mapfind-compare>
        <p class="small" style="margin:0"><b>${cmp.regions.length}</b> ${t('gewijzigde stukken, {n} bytes.', { n: cmp.changed_bytes })} ${cmp.note}${cmp.truncated ? ` ${t('Er zijn er meer; alleen de eerste worden getoond.')}` : ''}</p>
        <div style="overflow-x:auto;max-height:260px"><table class="tbl small"><thead><tr><th>${t('Vanaf')}</th><th>${t('Bytes')}</th><th>${t('Gevonden kaart')}</th></tr></thead>
          <tbody>${cmp.regions.map((g) => { const id = g.candidates[0] || (g.proposal && g.proposal.id); const go = () => id && setOpenId(id); return html`<tr key=${g.start} tabindex=${id ? '0' : undefined} aria-selected=${String(!!id && id === openId)} onClick=${go} onKeyDown=${activate(go)} style=${id ? 'cursor:pointer' : ''}>
            <td class="num">${g.start_hex}</td><td class="num">${g.size}</td><td>${g.candidates.length ? tn('{n} gevonden kaart', '{n} gevonden kaarten', g.candidates.length) : g.proposal ? t('voorstel: {soort} {grootte}, {type}', { soort: t(KIND[g.proposal.kind]), grootte: sizeText(g.proposal), type: typeText(g.proposal) }) : '—'}</td></tr>`; })}</tbody></table></div>
      </div>`}
      ${open && html`<div class="stack" style="gap:10px;border-top:1px solid var(--line);padding-top:10px" data-mapfind-open>
        <div class="row wrap" style="gap:8px;justify-content:space-between"><b>${t('{soort} op {adres}', { soort: t(KIND[open.kind]), adres: hex(open.address) })} · ${sizeText(open)} · ${typeText(open)}</b><${Btn} sm icon="x" onClick=${() => setOpenId(null)}>${t('Sluiten')}<//></div>
        <${Disclosure} summary=${t('Waarom AutoCAN dit vond')}><ul class="small" style="margin:0">${open.reasons.map((r, i) => html`<li key=${i}>${r}</li>`)}</ul><//>
        <${Preview} image=${image} cand=${open} />
        <${NameForm} cand=${open} spec=${names[open.id] || {}} onChange=${(s) => setNames({ ...names, [open.id]: s })} />
      </div>`}
      ${chosen.length > 0 && html`<div class="row wrap" style="gap:10px" data-mapfind-actions>
        <span class="small muted">${t('{n} benoemd', { n: chosen.length })}</span>
        <${AsyncBtn} sm icon="download" busy=${busy === 'dl'} onClick=${download}>${t(TXT.download)}<//>
        <${AsyncBtn} sm kind="primary" icon="check" busy=${busy === 'save'} onClick=${save}>${t(TXT.save)}<//>
      </div>`}
    </div>
  <//>`;
}
