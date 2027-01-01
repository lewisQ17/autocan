// The script language, next to the editor: what each line does and an example that can be put into the script at once.
// tests/v9_program/test_help.py feeds every example to the real parser.
import { html, useState } from '../../lib.js';
import { Btn, Disclosure, SearchInput } from '../../ui.js';
import { t } from '../../i18n.js';

/** [what it does, example, 'los' when it stands on its own or 'stap' when it belongs under a line such as "elke 5s"] */
export const REFERENCE = () => [
  [t('Wanneer moet er iets gebeuren?'), [
    [t('Zodra iets waar wordt. Onder anders staat wat er gebeurt als het weer voorbij is.'), 'als koelvloeistof > 110 gedurende 5s\n  melding alarm "De motor is te warm: {koelvloeistof} °C"\nanders\n  melding ok "Weer in orde"', 'los'],
    [t('Steeds opnieuw, zolang iets waar is.'), 'zolang snelheid > 130 elke 30s\n  zeg "Te snel"', 'los'],
    [t('Om de zoveel tijd.'), 'elke 5m\n  log "Accu: {accu} V"', 'los'],
    [t('Als de auto een nieuwe foutcode meldt.'), 'bij foutcode nieuw\n  melding waarschuwing "Nieuwe foutcode {foutcode}"', 'los'],
    [t('Bij het begin of het einde van een rit.'), 'bij start rit\n  start opname "Rit"\nbij einde rit\n  stop opname', 'los'],
    [t('Als de motor start of stopt.'), 'bij motor start\n  log "De motor loopt"', 'los'],
    [t('Als de verbinding er is, of weg is.'), 'bij verbonden\n  melding ok "Verbonden"', 'los'],
    [t('Als een waarde verandert.'), 'bij verandering versnelling\n  log "Van {vorige} naar {waarde}"', 'los'],
    [t('Als een bepaald CAN-bericht langskomt.'), 'bij bericht 0x123\n  log "Eerste byte: {data[0]}"', 'los'],
    [t('Op een vast uur.'), 'bij tijd 07:30\n  melding "Goedemorgen"', 'los'],
    [t('Met een toets, een knop, een schakelaar of een schuif op het scherm.'), 'bij knop "Markeer"\n  markeer "Hier"\nbij schuif "Grens" van 50 tot 150 stap 5\n  log "Grens is nu {waarde}"', 'los'],
    [t('Als je eigen systeem een bericht stuurt. Zo\'n script kan nooit iets naar de auto sturen.'), 'bij signaal van buiten "starten"\n  start opname "Van buiten gestart"', 'los'],
  ]],
  [t('Wat moet er gebeuren?'), [
    [t('Een melding op elk scherm. Kies info, ok, waarschuwing of alarm; alarm piept ook.'), 'melding waarschuwing "Let op: {toerental} toeren"', 'stap'],
    [t('Dezelfde melding ook naar een ontvanger uit Instellingen, Koppelingen.'), 'melding alarm "De motor is te warm" naar "telefoon"', 'stap'],
    [t('Hardop laten zeggen.'), 'zeg "Tijd voor een pauze"', 'stap'],
    [t('In het logboek van je scripts schrijven.'), 'log "Snelheid {snelheid}"', 'stap'],
    [t('Opnemen, en een punt in de opname aanduiden.'), 'start opname "Test"\nwacht 30s\nmarkeer "Halfweg"\nstop opname', 'stap'],
    [t('Een regel in een tabel bewaren, die je als CSV kunt openen.'), 'schrijf "metingen" snelheid, toerental, koelvloeistof', 'stap'],
    [t('Een waarde tonen die je zelf berekent. Ze staat daarna bij alle waarden als script.trekkracht.'), 'publiceer trekkracht = toerental / 60 "rps"', 'stap'],
    [t('Een module iets vragen. Alleen leesvragen zijn toegestaan.'), 'lees uds 0x7E0 "22 F1 90" als antwoord\nlog "{antwoord}"', 'stap'],
    [t('Een knop bedienen die je bij Ontdekken geleerd hebt. Daarvoor moet zenden aan staan.'), 'doe spiegels_omlaag', 'stap'],
    [t('Wachten, ook tot iets gebeurt.'), 'wacht tot toerental > 500 max 20s', 'stap'],
  ]],
  [t('Rekenen en onthouden'), [
    [t('Een waarde bewaren zolang het script loopt.'), 'zet marge = 110 - koelvloeistof\nlog "Nog {marge} graden"', 'stap'],
    [t('Een waarde bewaren, ook na een herstart.'), 'onthoud ritten = 0\nbij start rit\n  zet ritten = ritten + 1\n  log "Rit {ritten}"', 'los'],
    [t('Gemiddelde, laagste en hoogste over een periode.'), 'als gem(snelheid, 60s) > 100\n  log "Hoogste: {max(snelheid, 60s)}"', 'los'],
    [t('Kiezen en herhalen.'), 'als snelheid > 50\n  log "Snel"\nanders\n  log "Traag"\nherhaal 3 keer met i\n  log "Nummer {i}"', 'stap'],
    [t('Een eigen functie.'), 'functie mijl(km)\n  geef km / 1.609\n\nelke 1m\n  log "{afgerond(mijl(snelheid), 1)} mph"', 'los'],
    [t('De functies uit een ander script gebruiken. Dat script hoeft niet aan te staan.'), 'gebruik "Rekenhulp"', 'los'],
  ]],
  [t('Grenzen en nakijken'), [
    [t('Bovenaan: naam, hoe lang er minstens tussen twee keer zit, en hoeveel keer per minuut.'), 'script "Mijn script"\ncooldown 30s\nmax per minuut 10', 'los'],
    [t('Een test die je met een knop start en die zegt of het klopt.'), 'test "Motor loopt"\n  verwacht toerental > 500 binnen 10s "De motor draait"', 'los'],
  ]],
];

/** The script with the example in it: a loose block goes at the end, a step goes under the line at the caret with the right indent. */
export function insertExample(text, caret, example, kind) {
  if (kind === 'los') {
    const head = /^(script |cooldown |max per |verouderd |gebruik )/.test(example);
    const title = /^script .*$/m.exec(text);
    if (head && title) return text.replace(title[0], [title[0], ...example.split('\n').filter((l) => !l.startsWith('script '))].join('\n'));
    if (head) return `${example}\n${text}`;
    return `${text.replace(/\s*$/, '')}${text.trim() ? '\n\n' : ''}${example}\n`;
  }
  const end = text.indexOf('\n', caret) < 0 ? text.length : text.indexOf('\n', caret);
  const line = text.slice(text.lastIndexOf('\n', end - 1) + 1, end);
  const own = /^ */.exec(line)[0];
  const indent = own || (/^(als|anders|zolang|elke|bij|functie|test)\b/.test(line) ? '  ' : '');
  if (!indent) return `${text.replace(/\s*$/, '')}${text.trim() ? '\n\n' : ''}elke 5s\n${example.replace(/^/gm, '  ')}\n`;
  return `${text.slice(0, end)}\n${example.replace(/^/gm, indent)}${text.slice(end)}`;
}

export function ScriptHelp({ onInsert }) {
  const [q, setQ] = useState('');
  return html`<${Disclosure} summary=${html`<span class="small">${t('Hulp bij de scripttaal')}</span>`}><div class="col" style="gap:14px">
    <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek, bijvoorbeeld opname of foutcode')} />
    ${REFERENCE().map(([title, rows]) => {
      const shown = rows.filter(([what, ex]) => !q.trim() || `${what} ${ex}`.toLowerCase().includes(q.trim().toLowerCase()));
      return shown.length > 0 && html`<div key=${title} class="col" style="gap:12px"><div class="sec-h" style="margin:0">${title}</div>
        ${shown.map(([what, ex, kind]) => html`<div key=${ex} class="col" style="gap:4px"><span class="small">${what}</span>
          <div class="row" style="align-items:flex-start;gap:8px"><pre class="prop-pre mono grow" style="margin:0;min-width:0;white-space:pre-wrap;overflow-wrap:anywhere">${ex}</pre>
            <${Btn} sm onClick=${() => onInsert(ex, kind)}>${t('Voeg in')}<//></div></div>`)}</div>`;
    })}
  </div><//>`;
}
