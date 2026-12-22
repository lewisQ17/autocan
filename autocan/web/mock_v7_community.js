// Demo backend of "Deel wat werkt" (autocan/service/community.py). Simulated in memory: nothing is sent anywhere. The demo strips
// the same obvious things as the real backend (17-char VINs, F190/F18C values, IPs, MACs, home paths) so the screen behaves alike.
export function install(ctx) {
  const { HttpErr } = ctx;
  const bad = (m) => { throw new HttpErr(400, 'bad_request', m); };
  let optin = false;
  const MASK = '[verwijderd]';
  const RES = { works: 'Works', partly: 'Partly', fails: 'Does not work' };
  const strip = (s, counts) => {
    const hit = (k, rx, rep = MASK) => { s = s.replace(rx, () => { counts[k] = (counts[k] || 0) + 1; return rep; }); };
    hit('pad', /(?:\/Users|\/home)\/[^\s"']+|[A-Za-z]:\\Users\\[^\s"']+/g, '<pad>');
    hit('VIN', /(?<![A-Za-z0-9*])(?=[A-Za-z0-9*]*[\d*])[A-Za-z0-9*]{17}(?![A-Za-z0-9*])/g);
    hit('MAC', /\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b/g);
    hit('IP', /\b(?:\d{1,3}\.){3}\d{1,3}\b/g);
    return s;
  };
  const help = { enabled: false, asked: new URLSearchParams(location.search).get('help') !== '1', waiting: [], shared: 0 };   // ?help=1: the question on Thuis
  const KNOW = { mine: 0, names: { giorgio_bcm_lampen: 'Lampen testen' }, found: ['0x18DA10F1'], cars: [
    { make: 'Alfa Romeo', model: 'Giulia', years: ['2018', '2024'], people: 3, settings_did: '0x2F10',
      modules: [{ name: 'Motor', address: '0x18DA10F1', people: 3 }, { name: 'Body computer', address: '0x18DA40F1', people: 2 }],
      functions: [{ what: 'giorgio_bcm_lampen', ok: 2, refused: 1, failed: 0, undone: 0 }],
      locks: [{ module: 'Radar', address: '0x18DA2AF1', service: '0x27', id: '', level: '0x01', nrc: '33', people: 2 }] },
    { make: 'BMW', model: '3 Serie', years: [], people: 1, settings_did: '', modules: [{ name: 'DME', address: '0x7E0', people: 1 }], functions: [], locks: [] }],
  parts: [{ what: 'script', name: 'Warme stoelen', about: 'Zet de stoelverwarming aan onder 5 graden.', make: 'Alfa Romeo', model: 'Giulia', path: 'script/alfa-romeo-0011223344556677.script', sha256: '0'.repeat(64) }] };
  let know = { cars: [], parts: [], mine: null, found: [] };
  const learned = [{ id: 'eigen_olie1', name_nl: 'Olie-interval terugzetten (mijn versie)' }];
  return async (method, p, seg, body = {}) => {
    if (seg[0] !== 'v7' || seg[1] !== 'community') return undefined;
    const b = body || {};
    if (seg[2] === 'contribute') {
      const view = () => ({ ...help });
      const item = () => ({ id: Math.random().toString(16).slice(2).padEnd(32, '0'), kind: b.kind, day: '2026-01-01', app: { version: '0.7.4', os: 'Demo OS' }, car: { make: 'Alfa Romeo', model: 'Giulia', year: '2018', engine: '' }, data: b.data });
      if (!seg[3] && method === 'GET') return view();
      if (!seg[3] && method === 'PUT') { help.enabled = b.enabled === true; help.asked = true; return view(); }
      if (seg[3] === 'parts') return { parts: [{ what: 'script', name: 'warme-stoelen', text: 'when temp < 5\n' }] };
      if (seg[3] === 'preview') { const counts = {}; return { item: JSON.parse(strip(JSON.stringify(item()), counts)), redactions: counts }; }
      if (seg[3] === 'add') { help.waiting.push({ ...item(), auto: false }); return view(); }
      if (seg[3] === 'post') {
        const text = JSON.stringify({ autocan_contribution: 2, app: { version: '0.7.4', os: 'Demo OS' }, items: help.waiting.map(({ kind, day, car, data }) => ({ kind, day, car, data })) }, null, 1);
        const q = new URLSearchParams({ template: 'contribution.yml', title: '[Learned] Alfa Romeo Giulia 2018' });
        const complete = text.length < 1500;
        if (complete) q.set('data', text);
        return { url: `https://github.com/lewisQ17/autocan/issues/new?${q}`, text, complete, ids: help.waiting.map((w) => w.id), left: 0 };
      }
      if (seg[3] === 'posted') { help.shared += help.waiting.filter((w) => b.ids.includes(w.id)).length; help.waiting = help.waiting.filter((w) => !b.ids.includes(w.id)); return view(); }
      if (method === 'DELETE') { help.waiting = help.waiting.filter((w) => w.id !== seg[3]); return view(); }
    }
    if (seg[2] === 'knowledge') {
      if (seg[3] === 'fetch') know = KNOW;
      if (seg[3] === 'part') { const x = know.parts.find((q) => q.path === b.path); return { what: x.what, name: x.name, filename: x.path.split('/')[1], text: 'when temp < 5\n' }; }
      return know;
    }
    if (seg[2] === 'info') return { community_updates: optin, app_version: '0.7.4', os: 'Demo OS', repo: 'lewisQ17/autocan', issue_base: 'https://github.com/lewisQ17/autocan/issues/new' };
    if (seg[2] === 'settings' && method === 'PUT') { optin = b.community_updates === true; return { community_updates: optin }; }
    if (seg[2] === 'report' && method === 'POST') {
      const counts = {};
      const car = [b.make, b.model, b.year, b.engine].map((x) => strip(String(x || ''), counts)).filter(Boolean).join(' ');
      const lines = ['## AutoCAN test report', '', `**Vehicle:** ${car || '-'}`, `**Adapter:** ${strip(`${b.adapter_type || ''} ${b.adapter || ''}`.trim(), counts) || '-'}`,
        '**AutoCAN:** 0.7.4  |  **OS:** Demo OS', `**Recipe:** ${strip(String(b.recipe || ''), counts) || '-'}`, `**Result:** ${RES[b.result] || '-'}${b.nrc ? `  |  **NRC:** ${strip(String(b.nrc), counts)}` : ''}`];
      const mods = Array.isArray(b.modules) ? b.modules : [];
      if (mods.length) {
        lines.push('', '### Modules');
        for (const m of mods) {
          lines.push(`- ${strip(String(m.name || ''), counts)}`);
          for (const e of m.ident || []) {
            if (/^(0x)?(F190|F18C)$/i.test(String(e.did))) { counts.serienummer = (counts.serienummer || 0) + 1; continue; }
            lines.push(`  - ${e.did}: ${strip(String(e.value || ''), counts)}`);
          }
        }
      }
      if (b.notes) lines.push('', '### Notes', strip(String(b.notes), counts));
      const markdown = `${lines.join('\n')}\n`;
      const q = new URLSearchParams({ template: 'test-report.yml', title: `[Test report] ${car || 'vehicle'}`, vehicle: car, report: markdown });
      const url = `https://github.com/lewisQ17/autocan/issues/new?${q}`;
      return { markdown, json: JSON.stringify({ schema: 1, kind: 'autocan-test-report', markdown }, null, 1), redactions: counts, issue: { url: url.length > 6000 ? url.split('&report=')[0] : url, complete: url.length <= 6000, length: Math.min(url.length, 6000) } };
    }
    if (seg[2] === 'recipes' && seg[3] === 'submit' && method === 'POST') {
      const ids = Array.isArray(b.ids) ? b.ids : [];
      if (!ids.length) bad('Kies minstens één eigen recept om te delen.');
      const make = String(b.make || 'algemeen').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'algemeen';
      const filename = `${ids[0]}.autocan-recipes.json`;
      return { pack: { format: 'autocan-recipes', schema: 1, author: b.author || '', recipes: ids.map((id) => ({ recipe: { id, name_nl: (learned.find((r) => r.id === id) || {}).name_nl } })) },
        make, filename, repo_path: `community/recipes/${make}/${filename}`, pr_url: 'https://github.com/lewisQ17/autocan/compare', readme_url: 'https://github.com/lewisQ17/autocan/blob/main/community/recipes/README.md' };
    }
    if (seg[2] === 'recipes' && (seg[3] === 'check' || seg[3] === 'apply') && method === 'POST') {
      if (!optin) throw new HttpErr(403, 'blocked', 'Recepten van de gemeenschap ophalen staat uit. Zet het eerst aan bij Deel wat werkt.');
      const packs = [{ path: 'alfa-romeo/giulia-lampen.autocan-recipes.json', error: null, recipes: [{ id: 'gem_lampen_giulia', name_nl: 'Lampentest achter (Giulia)', what_nl: '', change: 'new' }] }];
      return seg[3] === 'check' ? { packs, note_nl: 'Er is niets opgeslagen.' } : { imported: [{ id: 'gem_lampen_giulia', status: 'onbevestigd' }], packs, pending: [], note_nl: 'Opgehaald als \'onbevestigd\'. Niets draait vanzelf.' };
    }
    return undefined;
  };
}
