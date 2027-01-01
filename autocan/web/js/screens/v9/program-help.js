// Help without internet: a "?" in the location line opens what this screen is for and how to do the usual thing, and below it a search
// through every topic. Imported by app.js itself, so the service worker keeps it. Words: js/help.js (Woordenlijst).
import { html, useState, useEffect } from '../../lib.js';
import { Icon } from '../../icons.js';
import { Sheet, SearchInput, Disclosure } from '../../ui.js';
import { t } from '../../i18n.js';

/** Every topic: `at` = the addresses it belongs to ("route" or "route?tab"), `text` = plain sentences in reading order. */
export const topics = () => [
  { id: 'begin', title: t('Eerste keer: je auto lezen'), at: ['home', 'home?details'], text: [
    t('Steek de adapter in de OBD-poort, meestal onder het stuur. Zet het contact aan; de motor mag uit blijven.'),
    t('Ga naar Verbinden, kies je adapter en druk op Verbind. Ga daarna naar Thuis en druk op Scan.'),
    t('Lezen verandert niets aan je auto.')] },
  { id: 'oordeel', title: t('Wat betekent het oordeel op Thuis?'), at: ['home'], text: [
    t('Het oordeel komt uit de foutcodes en waarden die de auto zelf meldt. Het ziet geen remmen, banden, roest of lekken.'),
    t('Staat er Onbekend, dan gaf de auto die waarde niet of is ze te oud. AutoCAN vult dan bewust niets in.'),
    t('Bij een rood oordeel: stop waar het veilig is en lees de uitleg bij de foutcode voor je verder rijdt.')] },
  { id: 'veilig', title: t('Wat kan er veranderen aan mijn auto?'), at: ['settings', 'functions', 'functions?coderen', 'service'], text: [
    t('Standaard leest AutoCAN alleen. Berichten sturen en wijzigen zijn twee aparte schakelaars bij Instellingen, Veiligheid, en ze gaan vanzelf weer uit als je de verbinding verbreekt.'),
    t('Voor elke schrijfactie zie je eerst wat er verandert en bewaart AutoCAN hoe het was. Je bevestigt altijd zelf.'),
    t('De rode knop Noodstop stopt meteen alle scripts, acties en functies.'),
    t('Dingen zoals de startonderbreker, de kilometerstand, het chassisnummer en de uitstootregeling past AutoCAN nooit aan.')] },
  { id: 'verbinden', title: t('Verbinden lukt niet'), at: ['connect', 'connect?verbinden', 'connect?test'], text: [
    t('Staat het contact aan en zit de adapter goed vast? Trek hem er tien seconden uit en probeer opnieuw.'),
    t('Bij Bluetooth koppel je de adapter eerst in je computer; de code is vaak 1234 of 0000. Een Bluetooth LE-adapter koppel je niet, die vindt AutoCAN zelf.'),
    t('Bij wifi verbind je je computer eerst met het netwerk van de adapter.'),
    t('Gebruikt een andere app de adapter nog, sluit die dan. De test op het tabblad Adapter testen zegt wat je adapter kan.')] },
  { id: 'zelf', title: t('Vanzelf verbinden en opnemen'), at: ['connect'], text: [
    t('Zet bij Instellingen aan: Bij het starten meteen verbinden. AutoCAN neemt dan de laatste adapter en blijft proberen.'),
    t('Voor een computer die vast in de auto zit: start met autocan --connect last --opname. Er wordt dan alleen meegelezen en opgenomen.')] },
  { id: 'doip', title: t('Verbinden met een netwerkkabel'), at: ['connect'], text: [
    t('Sommige nieuwere auto\'s praten ook via een netwerkkabel in de OBD-poort. Kies dan bij Verbinden de verbinding via het netwerk.'),
    t('AutoCAN zoekt de auto op dat netwerk en vraagt daarna hetzelfde als via een gewone adapter.')] },
  { id: 'foutcodes', title: t('Foutcodes lezen en wissen'), at: ['dtc', 'dtc?codes', 'topologie', 'module'], text: [
    t('Druk op Opnieuw lezen. Tik op een code voor de uitleg, mogelijke oorzaken en wat je eerst kunt nakijken.'),
    t('Wis pas nadat je de codes bewaarde of opschreef. Wissen repareert niets: is de fout er nog, dan komt de code terug.'),
    t('Na het wissen moeten de keuringstests opnieuw lopen. Dat duurt meestal enkele ritten.')] },
  { id: 'zelftests', title: t('Zelftests van de motor'), at: ['dtc?zelftests'], text: [
    t('Hier staan de metingen die de motorcomputer zelf deed, met de grens die hij gebruikt. Zo zie je een onderdeel dat net nog goed is.')] },
  { id: 'scherm', title: t('Je eigen scherm maken'), at: ['dash', 'dash?scherm', 'dash?waarden', 'displays'], text: [
    t('Druk op Aanpassen en voeg waarden toe. Begin met een kant-en-klaar scherm als je niet weet wat je wilt zien.'),
    t('Op Alle waarden staat alles wat je auto geeft. Een waarde die grijs is, kwam al een tijd niet meer binnen.')] },
  { id: 'rijden', title: t('Ritten en metingen'), at: ['drive', 'drive?cockpit', 'drive?ritten', 'drive?meten'], text: [
    t('Een rit begint vanzelf als de auto rijdt en stopt 2 minuten nadat de motor uit is. Dat zet je uit bij Instellingen, Onderweg.'),
    t('Verbruik en vermogen zijn schattingen. Meten doe je alleen op een afgesloten terrein, nooit op de openbare weg.')] },
  { id: 'garage', title: t('Auto\'s, onderhoud en kosten'), at: ['garage', 'buying', 'kilometer', 'banden'], text: [
    t('Maak per auto een kaart. Onderhoud met een datum of kilometerstand komt daarna vanzelf als herinnering.'),
    t('Bij Aankoopcontrole kijkt AutoCAN of er pas gewist is en of de kilometerstand overal klopt. Dat is een aanwijzing, geen bewijs.')] },
  { id: 'functies', title: t('Functies en coderen'), at: ['functions', 'functions?merk', 'functions?coderen', 'vervangen'], text: [
    t('Lees eerst de module. Je ziet dan wat er nu staat en wat er kan. Wijzigen kan pas als je dat bij Instellingen, Veiligheid toestaat en de auto stilstaat.'),
    t('Van elk blok dat je verandert bewaart AutoCAN eerst een kopie; die zet je terug met één knop.')] },
  { id: 'ontdekken', title: t('Ontdekken: welke knop stuurt welk bericht?'), at: ['discover', 'discover?ontdekken', 'leren'], text: [
    t('Druk op Start met meekijken, bedien daarna een knop in de auto en tik op Dit was ik bij het bericht dat veranderde. Geef het een naam.'),
    t('Dit werkt alleen met een adapter die al het verkeer kan meelezen.')] },
  { id: 'monitor', title: t('De CAN-monitor'), at: ['discover?monitor'], text: [
    t('Elke regel is één soort bericht. Bytes die net veranderden lichten op. Met een lijst van signalen (DBC) zie je namen en eenheden in plaats van bytes.'),
    t('De werkbank eronder zoekt welke bits bij een waarde horen, vergelijkt twee momenten en kan berichten afspelen. Zenden kan pas als jij dat bij Instellingen aanzet.')] },
  { id: 'opnames', title: t('Opnames bekijken en omzetten'), at: ['discover?opnames'], text: [
    t('Open een opname om ze af te spelen of te onderzoeken, met een grafiek per signaal. Bestanden van andere programma\'s kun je ook openen.'),
    t('Omzetten naar een ander formaat kan bij Exporteren, of met autocan omzetten op de opdrachtregel.')] },
  { id: 'tunen', title: t('Tabellen van de motorcomputer'), at: ['tune', 'tune?overzicht', 'tune?kaarten', 'tune?profielen', 'tune?logs', 'tune?signalen', 'tune?werkplaats', 'eigen'], text: [
    t('Open een bestand van je motorcomputer en een definitie die zegt waar welke tabel staat. Zonder definitie kun je zelf zoeken in de bytes.'),
    t('Bewaar altijd het originele bestand, ook buiten deze computer. Zonder origineel kun je niet terug.'),
    t('Schrijven kan alleen met een volledige back-up van precies deze computer, een oefening vooraf en een lader aan de accu.')] },
  { id: 'scripts', title: t('Zelf een script maken'), at: ['scripts', 'scripts?meldingen', 'scripts?bibliotheek', 'scripts?eigen', 'scripts?uitgevoerd'], text: [
    t('Een script zegt wat AutoCAN moet doen als er iets gebeurt, in gewone woorden. Begin met een voorbeeld uit de Bibliotheek.'),
    t('Onder de tekst bij Eigen scripts staat Hulp bij de scripttaal, met voorbeelden die je zo kunt invoegen.'),
    t('Met Droogtest zie je wat het script zou doen, zonder iets te versturen.')] },
  { id: 'melden', title: t('Een bericht op je telefoon krijgen'), at: ['scripts', 'settings'], text: [
    t('Voeg bij Instellingen, Koppelingen, Meldingen van scripts een ontvanger toe en druk op Test.'),
    t('Zet daarna in een script achter de melding: naar en de naam van die ontvanger tussen aanhalingstekens.')] },
  { id: 'huis', title: t('Koppelen met je huis'), at: ['settings'], text: [
    t('Zet bij Instellingen, Koppelingen de thuisautomatisering (MQTT) aan. De auto verschijnt daar dan vanzelf met zijn waarden.'),
    t('Andersom kan ook: met Signalen van buiten toelaten start een bericht van je huis een script dat meldt, logt of opneemt. Naar de auto sturen kan zo nooit.')] },
  { id: 'kopie', title: t('Alles bewaren of naar een andere computer'), at: ['export', 'settings'], text: [
    t('Maak bij Exporteren een reservekopie en sla ze op een andere schijf op. Schrijf de herstelcode op als die erbij staat.'),
    t('Op de andere computer kies je daar Terugzetten uit een reservekopie. Sluit AutoCAN daarna en start het opnieuw.'),
    t('Wachtwoorden en toestemmingen zitten er niet in; die vul je opnieuw in.')] },
  { id: 'delen', title: t('Delen met anderen'), at: ['delen', 'bijdragen', 'rapport'], text: [
    t('Deel wat werkt maakt een bericht klaar met wat er op jouw auto lukte. Je leest het zelf na en plaatst het zelf.'),
    t('Chassisnummer, kenteken en plaatsen gaan er nooit in mee.')] },
  { id: 'telefoon', title: t('AutoCAN op je telefoon'), at: ['settings'], text: [
    t('Start AutoCAN met start-telefoon. Je ziet dan een adres en een code. Open het adres op je telefoon en typ de code één keer.'),
    t('Gebruik dit alleen op een netwerk dat je vertrouwt.')] },
  { id: 'agents', title: t('Een AI laten meekijken'), at: ['settings?agents', 'tune?ai'], text: [
    t('Bij Agents kies je wat een AI-programma mag: niets, lezen, bewaren of een voorstel doen. Je geeft het een eigen sleutel, die je altijd kunt intrekken.'),
    t('Schrijven naar de auto doet altijd een mens.')] },
  { id: 'stuk', title: t('Er gaat iets mis in AutoCAN zelf'), at: ['settings'], text: [
    t('Sla bij Instellingen, Logboek het logboek op. Chassisnummers zijn eruit gehaald. Voeg het bij je melding.')] },
  { id: 'zonderinternet', title: t('Werkt dit zonder internet?'), at: [], text: [
    t('Ja. Alles in de auto werkt zonder internet, ook deze hulp en de uitleg bij de foutcodes.'),
    t('AutoCAN gaat alleen online als jij op een knop drukt die dat zegt, en het chassisnummer gaat nooit mee.')] },
];

/** Topics of a screen: first those of its tab, then those of the route. */
export function topicsFor(all, route, tab) {
  const exact = all.filter((x) => tab && x.at.includes(`${route}?${tab}`));
  return [...exact, ...all.filter((x) => !exact.includes(x) && x.at.includes(route) && !(tab && x.at.some((a) => a.startsWith(`${route}?`) && a !== `${route}?${tab}`) && exact.length))];
}

export function findTopics(all, query) {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return words.length ? all.filter((x) => { const s = `${x.title} ${x.text.join(' ')}`.toLowerCase(); return words.every((w) => s.includes(w)); }) : [];
}

const Topic = ({ x, open }) => html`<${Disclosure} key=${x.id} defaultOpen=${open} summary=${html`<span>${x.title}</span>`}>
  <div class="col" style="gap:8px">${x.text.map((p, i) => html`<p key=${i} style="margin:0">${p}</p>`)}</div><//>`;

/** The "?" in the location line; `route` and `tab` say where the viewer is. */
export function HelpButton({ route, tab, go }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const close = () => { setOpen(false); setQ(''); };
  useEffect(close, [route]);
  useEffect(() => {                                // the menu Help opens the same sheet (shell/menubar.js)
    const show = () => setOpen(true);
    window.addEventListener('autocan:help', show);
    return () => window.removeEventListener('autocan:help', show);
  }, []);
  const all = open ? topics() : [];
  const here = topicsFor(all, route, tab);
  const rest = all.filter((x) => !here.includes(x));
  const found = findTopics(all, q);
  return html`<button type="button" class="b-help" style="margin-left:auto;flex:none;display:inline-flex;align-items:center;gap:5px;min-width:32px;justify-content:center" aria-haspopup="dialog" aria-label=${t('Hulp bij dit scherm')} title=${t('Hulp bij dit scherm')} onClick=${() => setOpen(true)}><${Icon} name="info" size=${14} />${t('Hulp')}</button>
    <${Sheet} open=${open} onClose=${close} label=${t('Hulp')}><div class="col" style="gap:12px">
      <div class="row"><h2 class="grow" style="margin:0;font:600 20px/1.25 var(--display)">${t('Hulp')}</h2><button type="button" class="btn ghost sm" onClick=${close}>${t('Sluiten')}</button></div>
      <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek in de hulp')} />
      ${q.trim() ? (found.length ? found.map((x) => html`<${Topic} key=${`z-${x.id}`} x=${x} open=${found.length < 3} />`) : html`<p class="muted" style="margin:0">${t('Niets gevonden. Probeer een ander woord.')}</p>`)
        : html`${here.map((x, i) => html`<${Topic} key=${x.id} x=${x} open=${i === 0} />`)}
          <${Disclosure} summary=${html`<span class="muted">${here.length ? t('Alle andere onderwerpen') : t('Alle onderwerpen')}</span>`} defaultOpen=${!here.length}>${rest.map((x) => html`<${Topic} key=${x.id} x=${x} />`)}<//>`}
      <p class="small muted" style="margin:0"><a href="#woorden" onClick=${() => { close(); if (go) go('woorden'); }}>${t('Moeilijke woorden staan in de Woordenlijst')}</a></p>
    </div><//>`;
}
