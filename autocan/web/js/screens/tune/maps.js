// Tunen > Kaarten: list of tables (search, category, role, lock for forbidden ones) and one table as an editable heatmap grid.
// Colour of a cell = how high the value is (one ramp of the accent colour). Red or orange is only used when the backend reports a
// limit issue for that cell. A change against the stock image is an underline plus a number, never a colour alone.
import { html, useState, useEffect, useRef, useMemo } from '../../lib.js';
import { Card, Btn, AsyncBtn, Seg, Note, Empty, SearchInput, Field, Dialog, Disclosure } from '../../ui.js';
import { Icon } from '../../icons.js';
import { useExpert } from '../../widgets.js';
import { useHashParam, setHashParam, openTab } from '../../nav.js';
import { T, list, useSel, useProfile, SourcePicker, IssueList, LoadError, exportImage, setSel, refreshTune, toast, errText } from './common.js';
import { MapsPro } from './pro/slots.js';
import { TT } from './tt/api.js';
import { keyAction, stepSize, history, push, undo, redo, parseBlock, pasteCells } from './tt/logic.js';
import {
  categoryName, roleName, roleInfo, decimalsFor, fmt, deltaPct, pctText, nearlyEqual, heatT, heatMix, minMax,
  cellKey, rectOf, inRect, cellsOf, shownValue, setSelection, parseNumber, editsBody, issueCells, hasBlock, shortId,
} from './pure.js';
import { t, tn, tc } from '../../i18n.js';

// ---------------------------------------------------------------- the grid
function axisLabels(values, n) {
  if (!values || values.length !== n) return Array.from({ length: n }, (_, i) => String(i + 1));
  const d = decimalsFor([values]);
  return values.map((v) => fmt(v, d));
}

export function Grid({ tv, stock, edits, anchor, cursor, onPick, mode, issues, locked, label }) {
  const { values } = tv;
  const rows = values.length, cols = rows ? values[0].length : 0;
  const dec = useMemo(() => decimalsFor(values.concat(stock || [])), [tv, stock]);
  const [lo, hi] = useMemo(() => minMax(values), [tv]);
  const xl = axisLabels(tv.x, cols), yl = axisLabels(tv.y, rows);
  const xName = (tv.x_axis && tv.x_axis.name) || t('Kolom'), yName = (tv.y_axis && tv.y_axis.name) || t('Rij');
  const xUnit = tv.x_axis && tv.x_axis.unit, yUnit = tv.y_axis && tv.y_axis.unit;
  const rect = rectOf(anchor, cursor);
  const ref = useRef(null);
  const focusKey = useRef(null);
  useEffect(() => {
    if (!focusKey.current || !ref.current) return;
    const el = ref.current.querySelector(`[data-rc="${focusKey.current}"]`);
    focusKey.current = null;
    if (el) { el.focus({ preventScroll: false }); if (el.scrollIntoView) el.scrollIntoView({ block: 'nearest', inline: 'nearest' }); }
  });
  const onKey = (e) => {
    const keys = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    const d = keys[e.key];
    if (!d || !cursor) return;
    e.preventDefault();
    const r = Math.max(0, Math.min(rows - 1, cursor.r + d[0])), c = Math.max(0, Math.min(cols - 1, cursor.c + d[1]));
    focusKey.current = cellKey(r, c);
    onPick({ r, c }, e.shiftKey);
  };
  const cur = (r, c) => shownValue(values, edits, r, c);
  const shownRows = [];
  for (let r = 0; r < rows; r++) {
    const tds = [];
    for (let c = 0; c < cols; c++) {
      const v = cur(r, c);
      const sv = stock && stock[r] ? stock[r][c] : null;
      const pend = edits.has(cellKey(r, c));
      const vsStock = sv != null && !nearlyEqual(v, sv);
      const iss = issues.get(cellKey(r, c));
      const on = inRect(rect, r, c);
      let text;
      if (mode === 'verschil') text = sv == null ? '—' : vsStock ? (deltaPct(v, sv) == null ? fmt(v - sv, dec) : pctText(deltaPct(v, sv))) : '0';
      else if (mode === 'ruw') text = pend ? '—' : String(tv.raw && tv.raw[r] ? tv.raw[r][c] : '—');
      else text = fmt(v, dec);
      const ht = heatT(v, lo, hi);
      const tip = `${yName} ${yl[r]}${yUnit ? ` ${yUnit}` : ''}, ${xName} ${xl[c]}${xUnit ? ` ${xUnit}` : ''}: ${fmt(v, dec)}${tv.unit ? ` ${tv.unit}` : ''}${sv != null ? (vsStock ? ` (stock ${fmt(sv, dec)}${deltaPct(v, sv) != null ? `, ${pctText(deltaPct(v, sv))}` : ''})` : ` ${t('(gelijk aan stock)')}`) : ''}${pend ? ` — ${t('nog niet toegepast')}` : ''}${iss ? ` — ${iss === 'blok' ? t('geblokkeerd door een grens') : t('let op')}` : ''}`;
      tds.push(html`<td key=${c}><button type="button" data-rc=${cellKey(r, c)} class=${`tn-c ${mode === 'waarden' ? 'heat' : ''} ${vsStock ? 'chg' : ''} ${pend ? 'pend' : ''} ${iss ? `iss-${iss}` : ''} ${on ? 'on' : ''}`}
        style=${mode === 'waarden' ? `--m:${heatMix(ht)}%` : undefined} aria-label=${tip} title=${tip} aria-pressed=${String(on)} tabindex=${cursor ? (cursor.r === r && cursor.c === c ? 0 : -1) : (r === 0 && c === 0 ? 0 : -1)}
        onClick=${(e) => onPick({ r, c }, e.shiftKey)}>${text}</button></td>`);
    }
    shownRows.push(html`<tr key=${r}><th scope="row" class="tn-ax">${yl[r]}</th>${tds}</tr>`);
  }
  return html`<div class="tn-gridwrap" ref=${ref} onKeyDown=${onKey} role="group" aria-label=${label || t('Tabel')} tabindex="-1">
    <table class="tn-grid">
      <thead><tr><th class="tn-corner" scope="col"><span class="tn-yn">${yName}${yUnit ? ` (${yUnit})` : ''}</span><span class="tn-xn">${xName}${xUnit ? ` (${xUnit})` : ''}</span></th>
        ${xl.map((l, c) => html`<th key=${c} scope="col" class="tn-ax">${l}</th>`)}</tr></thead>
      <tbody>${shownRows}</tbody>
    </table>
    ${locked && html`<div class="tn-lockmask" aria-hidden="true"></div>`}
  </div>`;
}

// ---------------------------------------------------------------- one table
function TableView({ sel, name, onBack }) {
  const expert = useExpert();
  const { image, def, imageObj } = sel;
  const profile = useProfile(sel.base);
  const profiles = (sel.base.status && sel.base.status.profiles) || [];
  const [tv, setTv] = useState(null);
  const [err, setErr] = useState(null);
  const [hist, setHist] = useState(() => history(new Map()));      // pending edits with undo and redo
  const edits = hist.now;
  const setEdits = (f) => setHist((h) => push(h, typeof f === 'function' ? f(h.now) : f));
  const [typed, setTyped] = useState('');
  const [pasteMode, setPasteMode] = useState('replace');
  const [note, setNote] = useState('');
  const [anchor, setAnchor] = useState(null);
  const [cursor, setCursor] = useState(null);
  const [mode, setMode] = useState('waarden');
  const [issues, setIssues] = useState([]);
  const [valueIn, setValueIn] = useState('');
  const [pctIn, setPctIn] = useState('');
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);
  const seq = useRef(0);
  const keepDone = useRef(false);

  useEffect(() => {
    let alive = true;
    setTv(null); setErr(null); setHist(history(new Map())); setTyped(''); setAnchor(null); setCursor(null); setIssues([]);
    if (!keepDone.current) setDone(null);
    keepDone.current = false;
    T.table(image, def, name).then((r) => { if (alive) setTv(r); }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [image, def, name]);

  useEffect(() => { let alive = true; setNote(''); TT.library().then((l) => { if (alive) setNote(((l.tables || {})[def] || {})[name] || ''); }).catch(() => {}); return () => { alive = false; }; }, [def, name]);

  // Check the pending edits against the limits shortly after the last keystroke. A newer call wins.
  useEffect(() => {
    if (!tv || tv.forbidden) return undefined;
    if (!edits.size) { setIssues([]); return undefined; }
    const id = ++seq.current;
    const t = setTimeout(async () => {
      try {
        const r = await T.check(image, def, editsBody(name, edits), profile);
        if (id === seq.current) setIssues(list(r, 'issues'));
      } catch (e) { if (id === seq.current) { setIssues([{ severity: 'blok', table: name, message: errText(e), cells: [], rule: 'check' }]); } }
    }, 350);
    return () => clearTimeout(t);
  }, [edits, tv, profile]);

  if (err) return html`<div class="stack"><div><${Btn} sm kind="ghost" icon="chevRight" cls="tn-back" onClick=${onBack}>${t('Alle kaarten')}<//></div><${LoadError} error=${err} onRetry=${() => setHashParam('kaart', name)} /></div>`;
  if (!tv) return html`<div class="stack"><div><${Btn} sm kind="ghost" onClick=${onBack}>${t('Alle kaarten')}<//></div><div class="prog ind"><i></i></div></div>`;

  const locked = !!tv.forbidden;
  const values = tv.values;
  const rect = rectOf(anchor, cursor);
  const issueMap = issueCells(issues, name);
  const stock = tv.stock || null;
  const dec = decimalsFor(values);
  const pick = (cell, extend) => {
    setTyped('');
    if (extend && anchor) setCursor(cell); else { setAnchor(cell); setCursor(cell); }
    const v = shownValue(values, edits, cell.r, cell.c);
    if (!extend) setValueIn(fmt(v, dec));
  };
  const nSel = rect ? cellsOf(rect).length : 0;
  const changeSel = (spec) => {
    if (!rect) return;
    setEdits((e) => setSelection(e, values, rect, spec, dec));
  };
  const setValue = () => { const v = parseNumber(valueIn); if (v == null) { toast('warn', t('Typ een getal, bijvoorbeeld 12,5.')); return; } changeSel({ value: v }); };
  const setPct = () => { const p = parseNumber(pctIn); if (p == null) { toast('warn', t('Typ een percentage, bijvoorbeeld 3 of −2,5.')); return; } changeSel({ pct: p }); };
  const resetSel = () => { if (!rect) return; setEdits((e) => { const n = new Map(e); for (const [r, c] of cellsOf(rect)) n.delete(cellKey(r, c)); return n; }); };
  // several cells with their own value in one step, so that one undo takes them all back
  const setCells = (cells) => setEdits((e) => cells.reduce((m, x) => setSelection(m, values, { r0: x.r, c0: x.c, r1: x.r, c1: x.c }, { value: x.value }, dec), e));
  const onGridKey = (e) => {
    if (locked) return;
    const a = keyAction(e, typed);
    if (!a) { if (typed && e.key.startsWith('Arrow')) setTyped(''); return; }
    if (a.type === 'undo') { e.preventDefault(); setHist(undo); return; }
    if (a.type === 'redo') { e.preventDefault(); setHist(redo); return; }
    if (!rect) return;
    e.preventDefault();
    if (a.type === 'type') setTyped(a.text);
    else if (a.type === 'cancel') setTyped('');
    else if (a.type === 'commit') { const v = parseNumber(typed); if (v != null) changeSel({ value: v }); setTyped(''); }
    else setCells(cellsOf(rect).map(([r, c]) => ({ r, c, value: shownValue(values, edits, r, c) + a.sign * stepSize(dec, a.coarse) })));
  };
  const onGridPaste = (e) => {
    const block = parseBlock(e.clipboardData && e.clipboardData.getData('text'));
    if (locked || !rect) return;
    e.preventDefault();
    const now = values.map((row, r) => row.map((_, c) => shownValue(values, edits, r, c)));
    const cells = block && pasteCells(now, rect, block, pasteMode);
    if (!cells) { toast('warn', t('Wat je plakt is geen blok getallen of past niet vanaf deze cel.')); return; }
    setCells(cells);
  };
  const saveNote = async () => { try { await TT.noteTable(def, name, note); toast('ok', t('Notitie bewaard.')); } catch (e) { toast('error', errText(e)); } };
  const nEdit = edits.size;
  const block = hasBlock(issues);
  const doApply = async () => {
    setBusy(true);
    try {
      const r = await T.apply(image, def, editsBody(name, edits), profile);
      const img = r && (r.image || r);
      toast('ok', t('Nieuw beeld opgeslagen. Je stock-beeld is niet veranderd.'));
      setAsk(false);
      if (img && img.id) { keepDone.current = true; setDone(img); setSel({ image: img.id }); }
      await refreshTune();
    } catch (e) { toast('error', errText(e)); setAsk(false); } finally { setBusy(false); }
  };
  const sample = [...edits.entries()].slice(0, 6);
  const roleLine = tv.role ? `${roleName(tv.role)}: ${roleInfo(tv.role)}` : null;
  return html`<div class="stack" data-tune-table=${name}>
    <div class="row wrap" style="gap:8px">
      <${Btn} sm kind="ghost" cls="tn-back" icon="chevRight" onClick=${onBack}>${t('Alle kaarten')}<//>
    </div>
    <div class="ph"><div><h1 style="font-size:22px">${tv.title || name}</h1>
      <p>${categoryName(tv.category)}${tv.role ? ` · ${roleName(tv.role)}` : ''} · ${values.length} × ${values[0] ? values[0].length : 0}${tv.unit ? ` · ${tv.unit}` : ''}</p></div></div>
    ${locked && html`<${Note} level="crit" title=${t('Alleen bekijken')} icon="lock">${tv.forbidden_reason || t('Deze tabel hoort bij iets wat AutoCAN nooit aanpast.')} ${t('Je kan de waarden zien, maar niet wijzigen. Een profiel, een export of een bewerkt beeld met een wijziging in deze tabel wordt geweigerd.')}<//>`}
    <${Card} title=${t('Wat betekent deze tabel?')} icon="info">
      <div class="stack" style="gap:8px">
        <p style="margin:0">${tv.description || t('De definitie geeft geen uitleg bij deze tabel. Kijk naar de naam, de eenheid en de assen om te raden waar hij voor dient, en raad liever niet.')}</p>
        ${roleLine && html`<p class="small muted" style="margin:0">${roleLine}</p>`}
        ${!tv.role && !locked && html`<p class="small muted" style="margin:0">${t('Geen rol bekend: een profiel raakt deze tabel niet aan. Je kan hem wel zelf bewerken.')}</p>`}
        <div class="row" style="gap:8px"><input class="inp grow" value=${note} onInput=${(e) => setNote(e.currentTarget.value)} placeholder=${t('Je eigen notitie bij deze tabel')} aria-label=${t('Je eigen notitie bij deze tabel')} /><${AsyncBtn} sm onClick=${saveNote}>${t('Notitie bewaren')}<//></div>
        <p class="small muted" style="margin:0">${t('Rijen: {naam}', { naam: `${(tv.y_axis && tv.y_axis.name) || t('onbekend')}${tv.y_axis && tv.y_axis.unit ? ` (${tv.y_axis.unit})` : ''}` })}. ${t('Kolommen: {naam}', { naam: `${(tv.x_axis && tv.x_axis.name) || t('onbekend')}${tv.x_axis && tv.x_axis.unit ? ` (${tv.x_axis.unit})` : ''}` })}. ${t('De uitleg komt uit de kaartdefinitie, niet uit de ECU zelf.')}</p>
      </div>
    <//>
    <${Card} title=${t('De tabel')} icon="layers" sub=${locked ? t('Alleen bekijken') : t('Tik op een cel; met Shift kies je een blok. Pijltjestoetsen werken ook.')}>
      <div style="margin-bottom:10px"><${Seg} label=${t('Weergave')} value=${mode} onChange=${setMode} options=${[{ value: 'waarden', label: t('Waarden') }, { value: 'verschil', label: t('Verschil met stock') }, ...(expert ? [{ value: 'ruw', label: t('Ruw') }] : [])]} /></div>
      <div onKeyDown=${onGridKey} onPaste=${onGridPaste} data-tt-keys>
        <${Grid} tv=${tv} stock=${stock} edits=${edits} anchor=${anchor} cursor=${cursor} onPick=${pick} mode=${mode} issues=${issueMap} label=${t('Tabel {name}', { name })} />
      </div>
      ${typed && html`<p class="small" role="status" style="margin:6px 0 0">${t('Nieuwe waarde: {v} (Enter zet, Esc annuleert)', { v: typed })}</p>`}
      ${!locked && html`<p class="small muted" style="margin:6px 0 0">${t('Toetsen: + en − wijzigen de gekozen cellen (met Shift grover), een getal typen zet de waarde, Ctrl of Cmd + Z maakt ongedaan, met Shift erbij opnieuw.')}</p>`}
      <p class="small muted tn-legend">${t('Kleur: hoe hoger de waarde, hoe voller de kleur. Een streep onder een cel: anders dan je stock-beeld. Een stippelrand: nog niet toegepast.')} ${stock ? '' : t('Dit beeld heeft geen stock om mee te vergelijken.')}</p>
    <//>
    ${!locked && html`<${Card} title=${t('Welke grenzen gelden?')} icon="shield" sub=${`Profiel: ${(profiles.find((p) => p.id === profile) || {}).title_nl || profile}`}>
      <${Field} label=${t('Profiel voor de grenzen')} help=${t('Bij Standaard is geen enkele wijziging toegestaan. Kies het profiel dat past bij wat je wilt doen; AutoCAN meet je wijzigingen tegen de grenzen van dat profiel en tegen je stock-beeld.')}>
        <select class="inp" value=${profile} onChange=${(e) => setSel({ profile: e.currentTarget.value })} aria-label=${t('Profiel voor de grenzen')} data-tune-profile>
          ${profiles.map((p) => html`<option key=${p.id} value=${p.id}>${p.title_nl}</option>`)}${!profiles.length && html`<option value=${profile}>${profile}</option>`}</select><//>
    <//>`}
    ${!locked && html`<${Card} title=${t('Wijzigen')} icon="wrench" sub=${rect ? tn('{n} cel gekozen', '{n} cellen gekozen', nSel) : t('Kies eerst een cel')}>
      <div class="tn-edit">
        <${Field} label=${tv.unit ? t('Nieuwe waarde ({unit})', { unit: tv.unit }) : t('Nieuwe waarde')}>
          <div class="row"><input class="inp num" inputmode="decimal" value=${valueIn} onInput=${(e) => setValueIn(e.currentTarget.value)} disabled=${!rect} aria-label=${t('Nieuwe waarde')}
            onKeyDown=${(e) => { if (e.key === 'Enter') setValue(); }} /><${Btn} sm disabled=${!rect} onClick=${setValue}>${t('Zet')}<//></div>
        <//>
        <${Field} label=${t('Of verander met een percentage')}>
          <div class="row"><input class="inp num" inputmode="decimal" value=${pctIn} onInput=${(e) => setPctIn(e.currentTarget.value)} placeholder=${t('bijvoorbeeld 3')} disabled=${!rect} aria-label=${t('Percentage')}
            onKeyDown=${(e) => { if (e.key === 'Enter') setPct(); }} /><${Btn} sm disabled=${!rect} onClick=${setPct}>${t('Pas toe')}<//></div>
        <//>
      </div>
      <div class="row wrap" style="margin-top:10px;gap:8px">
        <span class="small muted">${t('Plakken in de tabel')}</span>
        <${Seg} label=${t('Plakken in de tabel')} value=${pasteMode} onChange=${setPasteMode} options=${[{ value: 'replace', label: t('Vervangen') }, { value: 'add', label: t('Optellen') }, { value: 'multiply', label: t('Vermenigvuldigen') }, { value: 'percent', label: t('Procent') }]} />
      </div>
      <div class="row wrap" style="margin-top:10px;gap:8px">
        <${Btn} sm kind="ghost" disabled=${!hist.past.length} onClick=${() => setHist(undo)}>${t('Ongedaan')}<//>
        <${Btn} sm kind="ghost" disabled=${!hist.future.length} onClick=${() => setHist(redo)}>${t('Opnieuw')}<//>
        <${Btn} sm kind="ghost" disabled=${!rect} onClick=${resetSel}>${t('Herstel selectie')}<//>
        <${Btn} sm kind="ghost" disabled=${!nEdit} onClick=${() => { setEdits(new Map()); setIssues([]); }}>${t('Alles wissen')}<//>
        <span class="grow"></span>
        <span class="small muted">${nEdit ? tn('{n} cel aangepast', '{n} cellen aangepast', nEdit) : t('Nog niets aangepast')}</span>
      </div>
    <//>`}
    ${nEdit > 0 && html`<${IssueList} issues=${issues} expert=${expert} />`}
    ${nEdit > 0 && !issues.length && html`<${Note} level="ok" title=${t('Binnen de grenzen')}>${t('AutoCAN ziet geen probleem met deze wijziging ten opzichte van je stock-beeld. Dat zegt niets over hoe de motor erop reageert.')}<//>`}
    ${!locked && html`<div class="row wrap" style="gap:8px">
      <${Btn} kind="primary" icon="check" disabled=${!nEdit || block} onClick=${() => setAsk(true)} why=${!nEdit ? t('Pas eerst een cel aan.') : block ? t('Een grens blokkeert deze wijziging.') : undefined}>${t('Toepassen als nieuw beeld')}<//>
    </div>`}
    ${done && html`<${Note} level="ok" title=${t('Nieuw beeld klaar')}>${t('Het beeld “{label}” staat bij Mijn bestanden. Je kan het exporteren of nog verder bewerken.', { label: done.label || shortId(done.id) })}
      <div class="row wrap" style="margin-top:8px"><${AsyncBtn} sm icon="download" onClick=${async () => { try { await exportImage(done, def); toast('ok', t('Export klaar. Kijk bij je downloads.')); } catch (e) { toast('error', errText(e)); } }}>${t('Exporteren')}<//>
      <${Btn} sm kind="ghost" onClick=${() => openTab('tune', 'overzicht')}>${t('Naar Overzicht')}<//></div><//>`}
    <${Dialog} open=${ask} title=${t('Wijziging toepassen?')} icon="check" level="info" confirmText=${t('Toepassen')} busy=${busy} onConfirm=${doApply} onCancel=${() => setAsk(false)}>
      <p>${tn('{n} cel in “{name}” wordt aangepast.', '{n} cellen in “{name}” worden aangepast.', nEdit, { name })} ${t('Er ontstaat een')} <b>${t('nieuw beeld')}</b>${t('; het beeld waar je mee begon blijft zoals het was.')}</p>
      <ul class="small">${sample.map(([k, v]) => { const [r, c] = k.split(',').map(Number); const sv = values[r][c]; return html`<li key=${k}>${(tv.y && tv.y[r] != null ? fmt(tv.y[r], decimalsFor([tv.y])) : r + 1)} / ${(tv.x && tv.x[c] != null ? fmt(tv.x[c], decimalsFor([tv.x])) : c + 1)}: ${fmt(sv, dec)} → <b>${fmt(v, dec)}</b>${deltaPct(v, sv) != null ? ` (${pctText(deltaPct(v, sv))})` : ''}</li>`; })}</ul>
      ${nEdit > sample.length && html`<p class="small muted">${t('… en nog {n}.', { n: nEdit - sample.length })}</p>`}
      <p class="small muted">${t('Er wordt niets naar de auto geschreven.')}</p>
    <//>
  </div>`;
}

// ---------------------------------------------------------------- the list
function DiffCard({ sel }) {
  const { base, image, def, stock } = sel;
  const others = base.images.filter((i) => i.id !== image);
  const [a, setA] = useState('');
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const from = a || (stock && stock.id !== image ? stock.id : others[0] && others[0].id) || '';
  const run = async () => {
    setBusy(true); setErr(null);
    try { setRes(list(await T.diff(from, image, def))); } catch (e) { setErr(e); setRes(null); } finally { setBusy(false); }
  };
  if (!others.length) return null;
  return html`<${Disclosure} summary=${t('Verschil tussen twee beelden')}>
    <div class="stack">
      <div class="row wrap" style="gap:8px">
        <${Field} label=${t('Vergelijk met')} cls="grow"><select class="inp" value=${from} onChange=${(e) => { setA(e.currentTarget.value); setRes(null); }} aria-label=${t('Vergelijk met')}>
          ${others.map((i) => html`<option key=${i.id} value=${i.id}>${i.label || tc('ecu', 'Beeld')}${i.stock ? ' (stock)' : ''} · ${shortId(i.id)}</option>`)}</select><//>
        <${AsyncBtn} sm onClick=${run} busy=${busy}>${t('Toon verschil')}<//>
      </div>
      ${err && html`<${LoadError} error=${err} />`}
      ${res && !res.length && html`<p class="small muted" style="margin:0">${t('Geen verschil gevonden.')}</p>`}
      ${res && res.length > 0 && html`<div class="list tn-list" data-tune-diff>${res.map((d) => html`<div class="li" key=${d.table}>
        <div class="col grow" style="gap:1px"><span class="t">${d.title || d.table}</span>
          <span class="s">${tn('{n} cel verschilt', '{n} cellen verschillen', d.count != null ? d.count : (d.cells || []).length)}${d.cells && d.cells.length ? ` · ${t('bijvoorbeeld {lijst}', { lijst: d.cells.slice(0, 3).map((c) => `${fmt(c.a, 2)} → ${fmt(c.b, 2)}`).join(', ') })}` : ''}</span></div>
        <${Btn} sm kind="ghost" onClick=${() => setHashParam('kaart', d.table)}>${t('Openen')}<//>
      </div>`)}</div>`}
    </div>
  <//>`;
}

function TableList({ sel }) {
  const { image, def } = sel;
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const [q, setQ] = useState('');
  const [cat, setCat] = useState('');
  const [role, setRole] = useState('');
  const [onlyChanged, setOnlyChanged] = useState(false);
  useEffect(() => {
    let alive = true;
    setItems(null); setErr(null);
    T.tables(image, def).then((r) => { if (alive) setItems(list(r)); }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [image, def]);
  if (err) return html`<${LoadError} error=${err} />`;
  if (!items) return html`<div class="prog ind"><i></i></div>`;
  const cats = [...new Set(items.map((t) => t.category || 'overig'))];
  const roles = [...new Set(items.map((t) => t.role).filter(Boolean))];
  const hasChanged = items.some((t) => t.changed !== undefined);
  const term = q.trim().toLowerCase();
  const shown = items.filter((t) => (!cat || (t.category || 'overig') === cat) && (!role || t.role === role) && (!onlyChanged || t.changed)
    && (!term || `${t.name} ${t.title || ''} ${t.description || ''} ${categoryName(t.category)} ${roleName(t.role)}`.toLowerCase().includes(term)));
  return html`<div class="stack">
    <div class="tn-filters">
      <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek een kaart, bijvoorbeeld boost of ontsteking')} label=${t('Zoek een kaart')} />
      <select class="inp" value=${cat} onChange=${(e) => setCat(e.currentTarget.value)} aria-label=${t('Categorie')}><option value="">${t('Alle categorieën')}</option>
        ${cats.map((c) => html`<option key=${c} value=${c}>${categoryName(c)}</option>`)}</select>
      <select class="inp" value=${role} onChange=${(e) => setRole(e.currentTarget.value)} aria-label=${t('Rol')}><option value="">${t('Alle rollen')}</option>
        ${roles.map((r) => html`<option key=${r} value=${r}>${roleName(r)}</option>`)}</select>
    </div>
    ${hasChanged && html`<label class="check"><input type="checkbox" checked=${onlyChanged} onChange=${(e) => setOnlyChanged(e.currentTarget.checked)} /> ${t('Alleen kaarten die anders zijn dan stock')}</label>`}
    <${Card} flush title=${t('{n} van {total} kaarten', { n: shown.length, total: items.length })} icon="layers">
      ${!shown.length ? html`<${Empty} icon="search" title=${t('Geen kaart gevonden')}>${t('Pas de zoekterm of de filters aan.')}<//>` : html`<div class="list" data-tune-list>${shown.map((it) => html`<button key=${it.name} type="button" class="li btnlike" onClick=${() => setHashParam('kaart', it.name)} data-tname=${it.name}>
        <span class="lead"><${Icon} name=${it.forbidden ? 'lock' : 'layers'} size=${17} /></span>
        <span class="col grow" style="gap:1px;min-width:0"><span class="t ellipsis">${it.title || it.name}</span>
          <span class="s wrapline">${categoryName(it.category)}${it.role ? ` · ${roleName(it.role)}` : ''} · ${it.rows} × ${it.cols}${it.unit ? ` · ${it.unit}` : ''}${it.forbidden ? ` · ${t('alleen bekijken')}` : ''}${it.changed ? ` · ${t('anders dan stock')}` : ''}</span></span>
        <${Icon} name="chevRight" cls="chev" />
      </button>`)}</div>`}
    <//>
    <${DiffCard} sel=${sel} />
  </div>`;
}

export function TuneMaps() {
  const sel = useSel();
  const name = useHashParam('kaart');
  const { base } = sel;
  if (!base.loaded) return html`<div class="page"><div class="prog ind"><i></i></div></div>`;
  const ready = sel.image && sel.def;
  return html`<div class="page" data-tune="kaarten">
    <div class="ph"><div><h1>${t('Kaarten')}</h1><p>${t('Alle tabellen uit een beeld, met uitleg. Je kan ze bekijken, aanpassen en controleren zonder iets naar de auto te schrijven.')}</p></div></div>
    ${base.error && html`<${LoadError} error=${base.error} onRetry=${refreshTune} />`}
    <${SourcePicker} sel=${sel} />
    ${!ready && html`<${Empty} icon="layers" title=${!base.images.length ? t('Nog geen beeld') : t('Nog geen kaartdefinitie')} action=${html`<${Btn} kind="primary" onClick=${() => openTab('tune', 'overzicht')}>${t('Naar Overzicht')}<//>`}>
      ${!base.images.length ? t('Importeer eerst een beeld van je ECU (een bestand dat je met een gereedschap las).') : t('Laad een kaartdefinitie (XDF, A2L of RomRaider) die bij dit beeld hoort. Zonder definitie weet AutoCAN niet waar de tabellen staan.')}<//>`}
    ${ready && (name ? html`<${TableView} key=${`${sel.def}|${name}`} sel=${sel} name=${name} onBack=${() => setHashParam('kaart', null)} />` : html`<${TableList} sel=${sel} />`)}
    ${!name && base.images.length > 0 && html`<${MapsPro} sel=${sel} />`}
  </div>`;
}
