// "Hoe gaat het met mijn auto?" and "Kan ik rijden?": ONE judgement for the whole app (samenvoegplan M1 + M8).
// verdictFrom() turns what we know into the verdict; DriveVerdictCard shows the answer to "Kan ik rijden?" (kort on Thuis, volledig on Foutcodes).
// Unknown stays unknown: without a scan or a read list of fault codes the verdict says "nog onbekend", never "alles goed".
import { html, useState, useEffect, useMemo } from './lib.js';
import { Icon } from './icons.js';
import { useStore } from './store.js';
import { appState, vehicle, dtcStore, refreshDtcs, get } from './api.js';
import { Help } from './help.js';
import { levelClass, LEVEL_ICON } from './format.js';
import { t, tn } from './i18n.js';
import { tx } from './i18n-data.js';

const SEV_RANK = { nee: 3, voorzichtig: 2, ja: 1 };

// ---------------------------------------------------------------- advice per code (GET /api/dtc/{code}/advice)
export const DRIVE = tx({
  ja: ['ok', 'Je kunt doorrijden', 'checkCircle'],
  voorzichtig: ['warn', 'Rij voorzichtig en laat nakijken', 'alert'],
  nee: ['crit', 'Liever niet doorrijden', 'octagon'],
});
// Advice is the same for a code during this session; one fetch per code, shared by Thuis, Foutcodes and every code row.
const adviceCache = new Map();
export function loadAdvice(code) {
  if (!adviceCache.has(code)) {
    adviceCache.set(code, get(`/api/dtc/${encodeURIComponent(code)}/advice`, { timeout: 8000 }).catch((e) => {
      adviceCache.delete(code);   // a failed lookup may work next time
      throw e;
    }));
  }
  return adviceCache.get(code);
}

const MAX_CODES = 15;   // no flood on a very long code list; one at a time so the adapter stays free for what else is running

/** code -> advice | 'fout' (could not be looked up) | undefined (still loading). */
export function useAdvice(codes) {
  const [adv, setAdv] = useState({});
  const key = codes.join(',');
  useEffect(() => {
    let alive = true;
    const missing = codes.filter((c) => adv[c] === undefined).slice(0, MAX_CODES);
    if (!missing.length) return undefined;
    (async () => {
      for (const c of missing) {
        let a;
        try { a = await loadAdvice(c); }
        catch (e) { console.debug('advies voor', c, e.message); a = 'fout'; }
        if (!alive) return;
        setAdv((m) => ({ ...m, [c]: a }));
      }
    })();
    return () => { alive = false; };
  }, [key]);
  return adv;
}

/**
 * Turn what we know into a verdict. advice: Map/obj code -> advice|'fout'|undefined (undefined = still loading).
 * Returns {level, title, lines, drive:{level, answer, why}, next:[{icon, text, cta:{label, route|action}}],
 *          checks:[first things to look at], unknownCodes:[codes without advice], pending:n, worst:{code, advice}}.
 */
export function verdictFrom({ connected, vehicle: v, dtcs, advice = {} }) {
  const adv = (c) => (advice instanceof Map ? advice.get(c) : advice[c]);
  const res = { level: 'off', title: t('We weten het nog niet'), lines: [], drive: { level: 'off', answer: t('Nog onbekend'), why: '' }, next: [],
    checks: [], unknownCodes: [], pending: 0, worst: null };
  const scanCta = connected ? { label: t('Scan'), action: 'scan' } : { label: t('Naar Verbinden'), route: 'connect' };

  if (!connected && !v) {
    res.lines = [t('Er is nog geen adapter verbonden, dus AutoCAN heeft nog niets uit je auto gelezen.')];
    res.drive.why = t('Daarvoor moet AutoCAN je auto eerst kunnen lezen.');
    res.next.push({ icon: 'plug', text: t('Steek de adapter in de OBD-poort en verbind. Nieuw hier? Op Verbinden staan de stappen.'), cta: { label: t('Naar Verbinden'), route: 'connect' } });
    return res;
  }
  if (!v) {
    res.lines = [t('Je adapter is verbonden, maar de auto is nog niet gescand.')];
    res.drive.why = t('Na een scan weten we of de auto foutmeldingen heeft.');
    res.next.push({ icon: 'search', text: t('Zet het contact aan en start een scan (10 tot 30 seconden).'), cta: scanCta });
    return res;
  }
  if (dtcs == null) {
    res.lines = [t('De foutcodes zijn nog niet gelezen.')];
    res.drive.why = t('Zonder foutcodes kunnen we dit niet inschatten.');
    res.next.push({ icon: 'search', text: t('Lees de foutcodes met een scan.'), cta: scanCta });
    return res;
  }

  if (dtcs.length === 0) {
    if (v.mil) {
      res.level = 'warn';
      res.title = t('Het motorlampje brandt, maar er is geen code');
      res.lines = [t('De auto meldt een motorlampje zonder uitleesbare foutcode. Laat dit eens nakijken.')];
      res.drive = { level: 'warn', answer: t('Voorzichtig'), why: t('We zien niet waarom het lampje brandt.') };
      res.next.push({ icon: 'alert', text: t('Doe een nieuwe scan; blijft het lampje branden, laat de auto nakijken.'), cta: scanCta });
    } else {
      res.level = 'ok';
      res.title = t('Geen problemen gemeld');
      res.lines = [t('De auto meldt op dit moment geen foutcodes.')];
      res.drive = { level: 'ok', answer: t('Ja, volgens de auto zelf'), why: t('Geen foutcodes. Waarschuwingslampjes op je dashboard gaan altijd voor.') };
      res.next.push({ icon: 'checkCircle', text: t('Niets te doen. Scan af en toe opnieuw, bijvoorbeeld voor een lange rit.'), cta: scanCta });
    }
    return res;
  }

  // Fault codes present: the worst advice decides; advice we could not get keeps "kan ik rijden" unknown.
  const codes = [...new Set(dtcs.map((d) => d.code).filter(Boolean))];
  const worst = { rank: 0, advice: null, code: null };
  let pending = 0, failed = 0;
  for (const c of codes) {
    const a = adv(c);
    if (a === undefined) pending++;
    else if (a === 'fout' || !a) { failed++; res.unknownCodes.push(c); }
    else if (!DRIVE[a.drive]) res.unknownCodes.push(c);
    else if ((SEV_RANK[a.drive] || 0) > worst.rank) { worst.rank = SEV_RANK[a.drive] || 0; worst.advice = a; worst.code = c; }
  }
  res.pending = pending;
  if (worst.advice) res.worst = { code: worst.code, advice: worst.advice };
  const severe = dtcs.some((d) => d.severity === 'ernstig');
  res.level = worst.advice?.drive === 'nee' || severe ? 'crit' : 'warn';
  res.title = worst.advice?.drive === 'nee' ? t('Laat dit eerst nakijken') : res.level === 'crit' ? t('Laat dit snel nakijken') : t('Je auto vraagt om aandacht');
  res.lines = [tn('{n} foutcode gevonden: {codes}.', '{n} foutcodes gevonden: {codes}.', codes.length, { codes: `${codes.slice(0, 4).join(', ')}${codes.length > 4 ? '…' : ''}` })];
  if (worst.advice?.drive === 'nee') {
    res.drive = { level: 'crit', answer: t('Liever niet'), why: worst.advice.why || t('Een fout kan schade veroorzaken als je doorrijdt.') };
  } else if (pending || failed || !worst.advice) {
    res.drive = { level: 'off', answer: t('Nog onbekend'), why: pending ? t('We zoeken het advies op…') : t('Voor sommige codes hebben we geen advies. Laat ze nakijken als je twijfelt.') };
  } else {
    const lvl = worst.advice.drive === 'voorzichtig' ? 'warn' : 'ok';
    res.drive = { level: lvl, answer: lvl === 'warn' ? t('Voorzichtig') : t('Ja, rustig'), why: worst.advice.why || '' };
  }
  const checks = ((worst.advice && worst.advice.first_checks) || []).map((c) => String(c).trim().replace(/[.!\s]+$/, '')).filter(Boolean);
  res.checks = checks;
  if (worst.advice?.drive === 'nee') res.next.push({ icon: 'octagon', text: t('Rij niet verder als het niet moet. Bel de pechhulp of laat de auto wegslepen.') });
  res.next.push({ icon: 'alert', text: checks.length ? t('Kijk eerst na: {check}.', { check: checks[0] }) : t('Bekijk wat de foutcodes betekenen.'), cta: { label: t('Bekijk foutcodes'), route: 'dtc' } });
  return res;
}

/** The current verdict for the app, from the shared stores. Reads the fault codes once when connected. */
export function useVerdict() {
  const s = useStore(appState);
  const v = useStore(vehicle);
  const st = useStore(dtcStore);
  const connected = !!(s && s.conn && s.conn.state === 'connected');
  useEffect(() => { if (connected && st.dtcs == null && !st.loading) refreshDtcs(); }, [connected]);
  const dtcs = st.dtcs;
  const codes = useMemo(() => [...new Set((dtcs || []).map((d) => d.code).filter(Boolean))], [dtcs]);
  const advice = useAdvice(codes);
  return { d: verdictFrom({ connected, vehicle: v, dtcs, advice }), dtcs, codes, connected, v };
}

const isDpf = (...texts) => /roetfilter|dpf|particulate/i.test(texts.filter(Boolean).join(' '));

/**
 * "Kan ik rijden?" — the one place this sentence is written.
 *  variant "kort" (Thuis): the answer, one line why, a link to the full story.
 *  variant "volledig" (Foutcodes): the answer, the full reason, which codes we could not judge, and what to check first.
 */
export function DriveVerdictCard({ variant = 'kort' }) {
  const { d, codes } = useVerdict();
  const lvl = levelClass(d.drive.level);
  const dpf = d.worst && isDpf(d.worst.advice.why, d.worst.advice.title_nl, ...(d.checks || []));
  if (variant === 'volledig') {
    if (!codes.length) return null;
    if (d.pending) return html`<section class="card"><div class="prog ind"><i></i></div></section>`;
    return html`<section class="card" id="kan-ik-rijden"><div class=${`summary ${lvl === 'off' ? 'info' : lvl}`}>
      <div class="big-ic"><${Icon} name=${LEVEL_ICON[lvl]} /></div>
      <div class="grow col" style="gap:6px"><h2 style="margin:0">${t('Kan ik rijden?')} ${d.drive.answer}</h2>
        ${d.drive.why && html`<p class="small muted" style="margin:0">${d.drive.why}${dpf ? html` <${Help} term="dpf" label=${t('Wat is een roetfilter?')} />` : ''}</p>`}
        ${d.unknownCodes.length > 0 && html`<p class="small muted" style="margin:0">${t('Voor {codes} weten we het niet.', { codes: d.unknownCodes.join(', ') })}</p>`}
        ${d.checks.length > 0 && html`<div><h4 style="margin:4px 0">${t('Kijk eerst na')}</h4><ul class="small" style="margin:0;padding-left:18px">${d.checks.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul></div>`}
      </div></div></section>`;
  }
  return html`<section class="card hv-drive" aria-label=${t('Kan ik rijden?')}>
    <div class="col" style="gap:4px">
      <div class="row"><span class="muted small">${t('Kan ik rijden?')}</span><${Help} term="onbekend" icon /></div>
      <div class=${`hv-answer c-${lvl === 'off' ? 'off' : lvl}`}><${Icon} name=${LEVEL_ICON[lvl]} size=${22} />${d.drive.answer}</div>
      ${d.drive.why && html`<p class="small muted" style="margin:0">${d.drive.why}</p>`}
    </div>
  </section>`;
}
