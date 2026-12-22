// Demo backend for role A of v3.1 (Functies: echte aan/uit via recepten). Invented data, labelled demo; nothing here touches a car.
// install(ctx) returns an async route(method, path, seg, body, query). Serves /api/functions* and answers restore for the demo backups.
export function install(ctx) {
  const { S, now, wait, runJob, HttpErr, Q } = ctx;
  const GF = 'https://giuliatech.com/t/multiecuscan-mes-settings-for-alfa-romeo-giulia-stelvio-popular-tweaks-list/80';
  const sgwState = () => (Q && Q.get('sgw')) || 'omzeild';
  const allowWrite = () => S.settings && S.settings.allow_write === true;
  const model = { block: null, candidate: null, confirmed: null, scanned: false, backups: new Map(), states: { alfa_comfort_windows: 'uit', alfa_after_wipe: 'aan', alfa_mirror_autofold: 'uit' } };
  const AFTER_RECIPES = ['giorgio_eps_stuurhoek_kalibreren', 'giorgio_abs_versnellingssensoren_kalibreren', 'giorgio_abs_druksensor_kalibreren', 'giorgio_camera_kalibratie_statisch', 'giorgio_radar_uitlijnen'];   // session/coding.py after_recipes
  const AFTER = ['Na elke wijziging zijn afstemmen en de kalibraties nodig.', 'Lees daarna alle foutcodes uit en wis ze pas als je begrijpt waar ze vandaan komen.'];
  const base = (id, name_nl, what_nl, extra) => ({
    id, name_nl, what_nl, category: 'comfort', state: 'onbekend', how_known: 'Demo: nog niet uitgelezen.', state_detail_nl: null, reading_nl: null, current: [], state_by_base: null,
    can_apply: 'ja', tool: 'AutoCAN kan dit nog niet', hardware_needed: 'Geen extra hardware gemeld.', risk: 'hoog', safety_relevant: false, extra_confirmation_needed: false,
    confidence: 'een_bron', confidence_label: 'Eén bron', confidence_nl: 'Demo: forumrecept met bron.', sources: [GF], source_note_nl: '', reported_for: 'Giulia/Stelvio', applies: 'dit_model', requires_alignment: true,
    steps_nl: ['Demo: AutoCAN kan dit nog niet.'], steps_hidden_nl: null, warnings_nl: ['Let op: de bytenummers in de bronnen tellen mogelijk vanaf 0 of vanaf 1.'],
    recipe: { group: 'alfa_romeo', apply_mode: 'autocan_bits', fields: [], catalog_key: null, reading_only: false, index_base_known: null }, ...extra,
  });
  const ITEMS = [
    base('alfa_comfort_windows', 'Comfortramen met de sleutel', 'Ramen openen of sluiten door de sleutel ingedrukt te houden.', {}),
    base('alfa_after_wipe', 'Extra veeg na het sproeien', 'De ruitenwissers vegen nog één keer na het sproeien.', {}),
    base('alfa_mirror_autofold', 'Spiegels automatisch inklappen (menu)', 'Een menu-instelling waarmee de spiegels inklappen bij het vergrendelen.', { category: 'spiegels', hardware_needed: 'Elektrisch inklapbare spiegels.' }),
    base('alfa_front_parking', 'Parkeersensoren vooraan', 'Parkeerpiepers ook vooraan, niet alleen achteraan.', { can_apply: 'via_tool', hardware_needed: 'Sensoren vooraan en een module met 8 kanalen.', _via: true, _why: 'AutoCAN schrijft dit niet zelf: twee posters op het forum noemen andere waarden (80 naar 90, en 00 naar 10), dus er is geen exacte waarde om te zetten.' }),
    base('alfa_filepiloot', 'Filepiloot, snelwegpiloot en intelligente snelheid', 'Zet filepiloot, snelwegpiloot en intelligente snelheid aan.', { category: 'rijhulp', safety_relevant: true, extra_confirmation_needed: true, can_apply: 'ja', _catalog: true, warnings_nl: ['Dit raakt de rijhulpsystemen.', 'Camera/radar moet aanwezig zijn.'], steps_nl: [] }),
  ];
  const stage = (it) => {
    if (it._catalog) return { button: false, stage: 'catalogus', why_not_nl: null, needs_nl: [] };
    if (it._via) return { button: false, stage: 'tool', why_not_nl: it._why, needs_nl: [it.tool, it.hardware_needed, 'Een bedrade adapter of vLinker MS; op auto’s vanaf 2018 ook een Security Gateway-bypass.'] };
    if (['aanwezig', 'waarschijnlijk'].includes(sgwState())) return { button: false, stage: 'sgw', why_not_nl: 'Demo: deze auto heeft waarschijnlijk een Security Gateway. Die houdt schrijven tegen, dus AutoCAN begint er niet aan.', needs_nl: ['Een Security Gateway-bypass (kabel die de gateway omzeilt).', 'Heb je er een? Leg het vast bij Instellingen > Security Gateway.'] };
    if (!model.confirmed) return model.block ? { button: false, stage: 'bevestig_blok', why_not_nl: "AutoCAN vond een blok. Bevestig eerst dat het klopt (bovenaan), dan kan je dit aanzetten.", needs_nl: [] } : { button: false, stage: 'zoek_blok', why_not_nl: "Tik eerst op 'Zoek mijn instellingen' bovenaan.", needs_nl: [] };
    return { button: true, stage: 'klaar', why_not_nl: null, needs_nl: [] };
  };
  const stateOf = (it) => (model.block && model.states[it.id]) || 'onbekend';
  const block = () => {
    const c = model.confirmed;
    const b = model.block;
    if (c) return { state: 'bevestigd', summary_nl: 'Demo: blok bevestigd. Nummering vanaf 0, bewezen door de vaste tekst OUTPUT-SIT.', block: { ...b, confirmed: true, base: 0, base_source: 'output_sit', needs_base_choice: false }, candidates: [], ecu: 'bcm', checked: 300, total: 61000, stopped: null, ecu_name: 'Bodycomputer' };
    if (b) return { state: 'gevonden', summary_nl: 'Demo: AutoCAN denkt dit blok gevonden te hebben. Kijk waarom, en bevestig het als het klopt.', block: b, candidates: [], ecu: 'bcm', checked: 300, total: 61000, stopped: null, ecu_name: 'Bodycomputer' };
    return { state: 'geen', summary_nl: "Nog niet gezocht. Tik op 'Zoek mijn instellingen'.", block: null, candidates: [], ecu: null };
  };
  const list = () => {
    const items = ITEMS.map((it) => { const { _via, _catalog, _why, ...o } = it; return { ...o, state: stateOf(it), how_known: model.block ? (model.confirmed ? 'Demo: uit het blok dat jij bevestigde (module Bodycomputer).' : 'Demo: uit het blok dat AutoCAN vond (nog niet door jou bevestigd).') : o.how_known, apply: stage(it) }; });
    const n = (s) => items.filter((i) => i.state === s).length;
    return { car: { make: 'Alfa Romeo', model: 'Giulia', year: 2019, source: 'profiel', known: true }, items, counts: { totaal: items.length, aan: n('aan'), uit: n('uit'), onbekend: n('onbekend'), via_autocan: items.filter((i) => i.can_apply === 'ja').length, via_tool: items.filter((i) => i.can_apply === 'via_tool').length },
      summary_nl: `Demo: ${items.length} mogelijkheden voor Alfa Romeo Giulia.`, disclaimer_nl: 'Niets hiervan is door AutoCAN op een echte auto uitgeprobeerd. Dit zijn demogegevens.', tools: [], makes_available: ['alfa_romeo'], proxi: { loaded: !!model.block }, block: block(), load_errors: [] };
  };
  const preflight = (id, want) => {
    const sw = allowWrite();
    const sgw = sgwState();
    const ok = (key, label_nl, state, detail_nl, hard = false) => ({ key, label_nl, state, detail_nl, hard });
    const checks = [
      ok('schrijven', 'Schrijven staat aan in AutoCAN', sw ? 'ok' : 'nee', sw ? 'Aan.' : "Zet 'Schrijven naar modules' aan bij Instellingen.", true),
      ok('sgw', 'Security Gateway laat schrijven toe', ['aanwezig', 'waarschijnlijk'].includes(sgw) ? 'nee' : 'ok', sgw === 'omzeild' ? 'Demo: omzeild (bypass), zoals jij hebt vastgelegd.' : `Demo: ${sgw}.`, true),
      ok('stil', 'Auto staat stil', 'ok', 'Demo: snelheid 0 gemeten.', true),
      ok('motor', 'Motor uit', 'onbekend', 'Demo: niet gekend. Zet de motor uit en controleer dat zelf: AutoCAN kan het niet zien.'),
      ok('contact', 'Contact aan (auto antwoordt)', 'ok', 'Demo: de auto antwoordt.'),
      ok('lader', 'Acculader (aangeraden)', 'ok', 'Demo: de accu staat op 12,6 V. Een lader blijft de veiligste keuze.'),
      ok('blok', 'Blok gevonden en bevestigd', model.confirmed ? 'ok' : 'nee', model.confirmed ? 'Demo: bevestigd op module Bodycomputer.' : 'Doe eerst Zoek mijn instellingen en bevestig het blok.', true),
    ];
    const blockers_nl = checks.filter((c) => c.hard && c.state !== 'ok').map((c) => c.detail_nl);
    return { function_id: id, want, checks, ok: blockers_nl.length === 0, blockers_nl, stage: stage(ITEMS.find((i) => i.id === id)).stage, after_steps: AFTER };
  };
  const planFor = (it, want) => {
    if (it._via) return { function_id: it.id, name_nl: it.name_nl, tool: it.tool, risk: it.risk, safety_relevant: it.safety_relevant, mode: 'tool', can_apply: 'via_tool', explain_nl: 'AutoCAN kan dit nog niet.', changes_nl: [], changes: [], steps_nl: it.steps_nl, warnings_nl: it.warnings_nl, after_steps: AFTER };
    const from = model.states[it.id] === 'aan' ? 'aan' : 'uit';
    const diff = from === want ? [] : [{ byte: 146, index: 146, before: want === 'aan' ? '00' : '20', after: want === 'aan' ? '20' : '00', name: it.name_nl }];
    const plan_id = `demo-${Math.floor(Math.random() * 1e6)}`;
    model.backups.set(plan_id, { id: it.id, want });
    return { mode: 'autocan', can_apply: 'ja', function_id: it.id, name_nl: it.name_nl, risk: it.risk, safety_relevant: it.safety_relevant, want, plan: { plan_id, diff, warnings: [], after_steps: AFTER, after_recipes: AFTER_RECIPES }, plan_id, changes_nl: [], changes: [], explain_nl: diff.length ? 'Demo: plan klaar met back-up vooraf. Er is nog niets geschreven.' : `Demo: deze functie staat al ${want}: er valt niets te wijzigen.`, nothing_to_do: !diff.length, warnings_nl: ['Demo: dit is een test, er gaat niets naar een auto.', ...it.warnings_nl], steps_nl: AFTER, after_steps: AFTER, after_recipes: AFTER_RECIPES };
  };
  return async function route(method, p, seg, body, query) {
    if (seg[0] !== 'functions' && seg[0] !== 'coding') return undefined;
    if (seg[0] === 'coding') {
      if (method === 'POST' && seg[1] === 'apply') {
        const pl = model.backups.get(body.plan_id);
        if (!pl) return undefined;
        await wait(350);
        model.states[pl.id] = pl.want;
        return { ok: true, stage: 'klaar', verified: true, written: true, explain: 'Demo: geschreven en teruggelezen. De uitlijning moet nog gebeuren.', backup: `demo-backup-${body.plan_id}`, after_steps: AFTER, after_recipes: AFTER_RECIPES };
      }
      if (method === 'POST' && seg[1] === 'backups' && seg[3] === 'restore' && String(seg[2]).startsWith('demo-backup-')) {
        const pl = model.backups.get(decodeURIComponent(seg[2]).replace('demo-backup-', ''));
        await wait(300);
        if (pl) model.states[pl.id] = pl.want === 'aan' ? 'uit' : 'aan';
        return { ok: true, verified: true, written: true, explain: 'Demo: teruggezet.', after_steps: AFTER };
      }
      return undefined;
    }
    const r1 = seg[1] ? decodeURIComponent(seg[1]) : null;
    if (method === 'GET' && !r1) return list();
    if (method === 'GET' && r1 === 'proxi') return { loaded: false, read_only: true, rows: [], summary_nl: 'Demo: geen uitlezing geladen.' };
    if (method === 'DELETE' && r1 === 'proxi') return { loaded: false };
    if (method === 'POST' && r1 === 'proxi') return undefined;
    if (method === 'GET' && r1 === 'block') return block();
    if (r1 === 'align') {
      if (method === 'POST' && seg[2] === 'survey') return runJob('align_survey', ['Demo: elke module bekijken (alleen lezen)'], () => { model.aligned = true; });
      if (method === 'POST') throw new HttpErr(403, 'blocked', 'Demo: hier wordt niets geschreven.');
      const mods = model.aligned ? [['eps', 'Stuurbekrachtiging', 'gelijk'], ['cam', 'Voorruitcamera', 'gelijk'], ['radar', 'Radar', 'gelijk'], ['abs', 'Remsysteem', 'gelijk'], ['rfh', 'RF-hub (sleutels)', 'nooit']] : [];
      return { verdict: mods.length ? 'gelijk' : 'onbekend', ready: mods.length > 0, missing_roles: [], last_run: null, confirm_word: 'afstemmen',
        modules: mods.map(([key, name, state]) => ({ key, name, state, diff: [], why: '' })),
        summary_nl: mods.length ? 'Demo: alle 4 leesbare modules hebben hetzelfde blok als de bodycomputer.' : 'Demo: nog niet nagekeken. Er wordt niets gewijzigd.' };
    }
    if (method === 'DELETE' && r1 === 'block') { model.block = null; model.confirmed = null; return block(); }
    if (method === 'POST' && r1 === 'scan') {
      const job = runJob('functions_scan', ['De carrosseriecomputer doorzoeken (alleen lezen)', 'Plaats 5A1E gevonden: de vaste tekst OUTPUT-SIT staat erin', 'Mogelijke blokken nog eens lezen'], () => {
        model.block = { ecu: 'bcm', ecu_name: 'Bodycomputer', did: 0x5a1e, did_hex: '5a1e', length: 244, base: 0, base_source: 'output_sit', confirmed: false, needs_base_choice: false,
          reasons_nl: ['Demo: lang genoeg (244 bytes) voor byte 202.', 'Demo: de tekst OUTPUT-SIT staat op positie 12: dat past bij bytenummers vanaf 0.', 'Demo: bij een tweede keer lezen was het blok precies hetzelfde.'] };
      });
      return job;
    }
    if (method === 'POST' && r1 === 'block' && seg[2] === 'confirm') {
      if (body.confirm !== true) throw new HttpErr(403, 'blocked', 'Bevestig eerst dat dit blok klopt.');
      await wait(250);
      model.confirmed = true;
      return block();
    }
    const it = ITEMS.find((x) => x.id === r1);
    if (!it) return undefined;
    if (method === 'GET' && seg[2] === 'preflight') return preflight(it.id, query.get('want') || 'aan');
    if (method === 'POST' && seg[2] === 'plan') {
      if (it._catalog) return undefined;
      if (it.safety_relevant && body.safety_confirm !== true) throw new HttpErr(403, 'blocked', 'Dit raakt de veiligheid. Bevestig uitdrukkelijk.');
      if (it._via || model.confirmed) {
        if (['aanwezig', 'waarschijnlijk'].includes(sgwState()) && !it._via) throw new HttpErr(403, 'blocked', 'Demo: deze auto heeft waarschijnlijk een Security Gateway. Je hebt een bypass nodig.');
        return planFor(it, body.want || 'aan');
      }
      throw new HttpErr(403, 'blocked', 'AutoCAN weet nog niet in welk blok je instellingen staan. Tik op Zoek mijn instellingen en bevestig het gevonden blok.');
    }
    return undefined;
  };
}
