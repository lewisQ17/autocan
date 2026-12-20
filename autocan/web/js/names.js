// One name per thing, for every screen, help text, tour, search and test (docs/research/samenvoegplan.md, Stap 0).
// Visible text says "adapter", "Foutcodes", "Mijn scherm" ...; the words in the right-hand column of the plan do not come back.
// Pure data and small helpers: no imports from screens, so any file (and a node test) can use it.
import { t } from './i18n.js';
import { tx, localeTag } from './i18n-data.js';

export const NAMES = tx({
  adapter: 'adapter',                         // the device in the OBD port (never: stekker, dongle, interface)
  dtc: 'Foutcodes',
  mijnScherm: 'Mijn scherm',
  alleWaarden: 'Alle waarden',
  scan: 'Scan',
  diepeScan: 'Diepe scan',
  modules: 'modules',                         // the car's own computers; the screen is called "Modules"
  motorlampje: 'motorlampje',
  keuringstests: 'Keuringstests',             // readiness
  zelftestsMotor: 'Zelftests motor',          // Mode 06
  accu: 'Accu',                               // the 12 V battery
  kanIkRijden: 'Kan ik rijden?',
  scripts: 'Scripts',                         // the owner calls them scripts; the merged screen is "Scripts" too
  bibliotheek: 'Bibliotheek',
  eigenScripts: 'Eigen scripts',
  uitgevoerd: 'Uitgevoerd',
  meldingen: 'Meldingen',
  scriptpakket: 'Scriptpakket',
  autopakket: 'Autopakket',
  opname: 'Opname',
  bijhouden: 'bijhouden',
  schrijven: 'Wijzigen in de auto toestaan',
  functies: 'Functies',
  coderen: 'Coderen',
  verbinden: 'Verbinden',
  adapterTesten: 'Adapter testen',
  tunen: 'Tunen',                               // the screen for ECU maps; tabs: Overzicht, Kaarten, Profielen, Logs, Signalen, Werkplaats, AI, Schrijven
  kaarten: 'Kaarten',                           // the tables of an ECU image (never: mappen, maps, tabellen in a tab label)
  profielen: 'Profielen',
  ecuSchrijven: 'Schrijven',                    // writing an ECU (Expert); not the same as NAMES.schrijven (the setting that allows writes)
  stockBeeld: 'stock-beeld',                    // the unchanged image every limit is measured against
  beeld: 'beeld',                               // a read-out of an ECU's memory (never: firmware, bin, rom, dump)
  tuneAi: 'AI',                                  // the Tunen tab where an outside AI program (Claude and the like) logs, proposes and keeps a werkboek
  werkboek: 'Werkboek',                          // the step-by-step notebook of one tuning goal (never: sessie, logboek)
  voorstelAi: 'Voorstel van je AI',
  verzoeken: 'Verzoeken',                         // what an outside agent asks the person to approve (apply, export, write ...); only the person approves              // a set of edits an outside agent prepared; only the person applies it
  geleerdRecept: 'Geleerd recept',               // what one changed setting did in the instellingenblok, learned from two read-outs
  kaartdefinitie: 'kaartdefinitie',             // XDF / A2L / RomRaider file that says where the tables are
});

// ---------------------------------------------------------------- refresh intervals (Live tab and Instellingen use the same list)
export const INTERVALS = [100, 250, 500, 1000, 2000];       // milliseconds between two readings
export const DEFAULT_INTERVAL_MS = 250;

/** "4× per seconde" for a car owner, "250 ms" for an expert. */
export function intervalLabel(ms, expert = false) {
  if (expert) return ms < 1000 ? `${ms} ms` : `${ms / 1000} s`;
  const per = 1000 / ms;
  return t('{n}× per seconde', { n: per.toLocaleString(localeTag(), { maximumFractionDigits: ms > 500 ? 1 : 0 }) });
}

// ---------------------------------------------------------------- counts: one unit, one way to write a number
// Every screen that states how many fault codes / manufacturer values / functions exist uses these, so two screens
// never show "9342" and "9.533" or "29 beschrijvingen" next to "29 mogelijkheden" for the same thing.
export const COUNT_UNITS = tx({
  dtc: ['foutcode', 'foutcodes'],
  merkwaarde: ['waarde', 'waarden'],
  functie: ['functie', 'functies'],
  module: ['module', 'modules'],
  signaal: ['signaal', 'signalen'],
  bericht: ['bericht', 'berichten'],
  soort: ['soort bericht', 'soorten berichten'],       // kinds of CAN messages seen (counts.js)
  script: ['script', 'scripts'],
});

/** 9342 -> "9.342" (nl-BE grouping), always the same way. */
export function countNum(n) {
  return typeof n === 'number' && Number.isFinite(n) ? n.toLocaleString(localeTag(), { maximumFractionDigits: 0 }) : '—';
}

/** countText('dtc', 9342) -> "9.342 foutcodes"; countText('module', 1) -> "1 module". Unknown stays "—". */
export function countText(kind, n) {
  const u = COUNT_UNITS[kind] || [kind, kind];
  if (typeof n !== 'number' || !Number.isFinite(n)) return `— ${u[1]}`;
  return `${countNum(n)} ${n === 1 ? u[0] : u[1]}`;
}

// ---------------------------------------------------------------- Tunen pro (docs/V5.md): one name per pro feature, plus the texts
// each pro screen shows. The screens under screens/tune/pro/ read these; nothing here is a safety rule (the backend decides).
export const PRO_NAMES = tx({
  eersteTest: 'Eerste test op je auto',          // read-only self-check of adapter, buses, modules and a short log
  kaartzoeker: 'Kaartzoeker',                     // finds candidate maps in an image without a kaartdefinitie (never: map finder)
  proEditor: 'Pro-editor',                        // selection tools, interpolate, smooth, 3D view, compare
  formaten: 'Formaten',                           // Intel HEX / S-record / regions / merged definitions
  checksums: 'Checksums',
  sensoren: 'Sensoren',                           // external wideband lambda, EGT, own CAN fields
  dyno: 'Dyno',                                   // power estimate from a log + dyno sheets
  signalen: 'Signalen',                           // finding unknown manufacturer values (DIDs); not the Ontdekken screen
  werkplaats: 'Werkplaats',                       // customers, vehicles, file history, jobs (for a tuner's shop)
});

export const PRO_CHECKSUMS = tx({   // checksums.js
  N: {
  title: 'Checksums', sub: 'Controleren, corrigeren en zelf uitrekenen',
  auto: 'Automatisch (familie van het beeld)',
  honest: 'AutoCAN kent alleen checksums die openbaar en met een vrije licentie beschreven zijn. Voor de Marelli MM10JA is niets openbaar: daar moet je schrijftool de checksum corrigeren. Een kloppende checksum zegt niets over een handtekening (RSA) die sommige ECU\'s ook controleren.',
  fixed: 'Nieuw beeld gemaakt met gecorrigeerde checksum. Het origineel blijft bewaard.',
  calcNote: 'Alleen een berekening: er wordt niets aangepast.',
  noImage: 'Kies eerst een beeld.',
},
  SUPPORT: { ja: 'Controleren en corrigeren', alleen_controle: 'Alleen controleren', nee: 'Niet ondersteund' },
});

export const PRO_SIGNALS = tx({   // discover.js
  LEVEL: { hoog: ['ok', 'Hoog'], middel: ['warn', 'Middel'], laag: ['info', 'Laag'], geen: ['info', 'Geen'] },
  KIND: { gelijkend: 'Lijkt op', klop_kandidaat: 'Kandidaat klop' },
  NOT_TESTED: 'Niet getest op een echte auto. Een sterke samenhang is een aanwijzing, geen bewijs: controleer het signaal zelf met een tweede bron.',
});

export const PRO_DYNO = tx({   // dyno.js
  N: {
  title: 'Dyno (virtueel + rollenbankblad)',
  sub: 'Schat vermogen uit een log en leg een rollenbankblad (CSV) erover.',
  est: 'Schatting, geen meting. Vergelijk alleen met je eigen runs of een echt rollenbankblad.',
  vendor: 'Een CSV van Dynojet, Mainline of MAHA lezen we algemeen in: die bestandsformaten zijn niet openbaar gedocumenteerd.',
},
});

export const PRO_EDITOR = tx({   // editor.js
  OP_NAMES: {
  set: 'Zet op waarde', add: 'Tel op', multiply: 'Vermenigvuldig', add_pct: 'Verander met %', fill: 'Vul', interp_rows: 'Interpoleer rijen',
  interp_cols: 'Interpoleer kolommen', interp_bilinear: 'Interpoleer hoeken (bilineair)', smooth: 'Gladstrijken', paste: 'Plakken',
},
  PRO_CHECKED: 'Alles wat je hier aanpast gaat eerst door de grenscontrole van AutoCAN; toepassen maakt altijd een nieuw beeld.',
  AXIS_READONLY: 'As-waarden zijn hier alleen-lezen: de definitie geeft geen omkeerbare schaal voor deze as, of de as is vast.',
  AXIS_RULES: 'Aspunten: de as moet strikt oplopen, elk punt mag hoogstens 10 % van stock verschuiven tenzij jij het bevestigt, en verboden tabellen blijven dicht. Dezelfde controle als voor cellen.',
});

export const PRO_FIRSTTEST = tx({   // firsttest.js
  STATUS_TEXT: { geslaagd: 'Geslaagd', mislukt: 'Mislukt', onbekend: 'Onbekend', niet_gedaan: 'Nog niet gedaan' },
  VERDICT_TEXT: { geslaagd: 'Alles geslaagd', mislukt: 'Er is iets mislukt', onbekend: 'Nog niet alles te beoordelen', onvolledig: 'Test nog niet compleet' },
  HONEST: 'Alles in deze test is alleen-lezen. Nog niet eerder op een echte auto getest; wat de simulator zegt telt niet. Onbekend betekent: niet te beoordelen met wat de auto gaf.',
});

export const PRO_FORMATS = tx({   // formats.js
  FORMAT_NAMES: { bin: 'Ruw beeld (.bin)', ori: 'Origineel (.ori)', ihex: 'Intel HEX (.hex)', s19: 'S-record 16 bit (.s19)', s28: 'S-record 24 bit (.s28)', s37: 'S-record 32 bit (.s37)' },
  TXT: {
  title: 'Bestanden uitwisselen', sub: 'HEX, S-record, .bin en .ori; meerdere gebieden; meerdere definitiebestanden',
  proprietary: 'Versleutelde bestanden van tuning-tools (KESS, Autotuner) leest AutoCAN niet: exporteer daar een onversleuteld origineel (.bin of .ori).',
  base: 'Basisadres (adres van byte 0)', baseHint: 'Leeg = laagste adres in het bestand. Voorbeeld: 0x80000000', fill: 'Opvulwaarde voor gaten (0-255)', size: 'Grootte (leeg = automatisch)',
},
});

export const PRO_MAPFIND = tx({   // mapfind.js
  TXT: {
  title: 'Kaarten zoeken zonder definitie', sub: 'Assen en gladde tabellen vinden, vergelijken met het origineel, zelf benoemen',
  honest: 'AutoCAN zoekt met eigen vuistregels naar oplopende assen met een gladde tabel erachter. Wat een kaart betekent, de eenheid en de schaal weet AutoCAN niet: dat geef jij op. Een gevonden kaart heeft geen rol tot jij er een geeft.',
  image: 'Beeld', compareWith: 'Vergelijk met (aangepast beeld)', search: 'Kaarten zoeken', compare: 'Vergelijken met origineel',
  none: 'Geen kaarten gevonden', noneHelp: 'Niets dat op een as met een gladde tabel lijkt. Zonder definitie kan het beeld ook versleuteld of gecomprimeerd zijn; dat leest AutoCAN niet.',
  name: 'Naam', unit: 'Eenheid', scale: 'Schaal (uitdrukking in X)', role: 'Rol (optioneel)', xName: 'Naam van de kolom-as', yName: 'Naam van de rij-as',
  save: 'Bewaren als definitie', download: 'Definitie downloaden', named: 'benoemd',
},
  CONF: { hoog: 'Hoog', middel: 'Middel', laag: 'Laag' },
  KIND: { '2d': 'Tabel', '1d': 'Kromme', waarde: 'Losse waarde' },
});

export const PRO_SENSORS = tx({   // sensors.js
  N: {
  title: 'Sensoren (breedband en uitlaattemperatuur)',
  sub: 'Lees een externe lambdasensor of EGT mee en neem ze op in je logs.',
  honest: 'Niet getest op een echte sensor. Waarden buiten het geloofwaardige bereik worden weggelaten, nooit bijgesteld.',
  none: 'Nog geen sensor ingesteld.',
},
});

export const PRO_WORKSHOP = tx({   // workshop.js
  KINDS: [['image', 'Beeld'], ['log', 'Log'], ['session', 'Werkboek'], ['proposal', 'Voorstel'], ['other', 'Anders']],
  GDPR: 'Klantgegevens blijven op deze computer. Je kunt per klant alles exporteren of wissen. Beelden en logs zelf blijven staan.',
  DYNO_HONEST: 'Rollenbankcijfers zijn wat jij zelf invult; AutoCAN meet of controleert ze niet.',
});
