// Default text of the properties pane per screen, for when a screen sets no properties itself (docs/V6.md section 7).
// One plain-Dutch sentence each; every route of app.js ROUTES has one (tests/v6_shell checks that).
export const ROUTE_EXPLAIN = {
  topologie: 'Dit is een kaart van alle modules in je auto en hoe ze met elkaar praten; kies er één om te zien wat die weet en meldt.',
  module: 'Een module is een kleine computer in je auto (bv. voor de motor of de remmen); hier zie je wat ze over zichzelf zegt, haar foutcodes en wat je ermee kan doen.',
  service: 'Servicefuncties zijn klussen die een garage met een testtoestel doet, zoals het onderhoudslampje terugzetten; AutoCAN leidt je er stap voor stap door en vraagt bij elke stap jouw akkoord.',
  displays: 'Hier stel je zelf een scherm samen met waarden uit verschillende modules, als tabel of grafiek, en kan je het opnemen en terugkijken.',
  rapport: 'Een rapport legt vast hoe de auto er voor en na het werk bij stond: welke foutcodes er waren, wat er gedaan is en wat er nu nog staat.',
  leren: 'Hier kijkt AutoCAN mee terwijl een ander diagnoseprogramma iets op jouw auto doet, zodat het die stap later zelf kan herhalen na jouw controle.',
  vervangen: 'Bij een vervangen module neemt AutoCAN de instellingen van de oude over, met een reservekopie en een weg terug; sleutels en startonderbreker doet het nooit.',
  kilometer: 'De kilometerstand-check leest de kilometerstand op meer dan een plek in de auto en zet ze naast elkaar; ze leest alleen en verandert niets.',
  banden: 'Hier lees je per wiel de bandenspanning, de temperatuur en de batterij van de sensor; AutoCAN leest alleen en verandert niets aan de sensoren.',
  delen: 'Hier bewaar je je eigen recepten als bestand of haal je een bestand van iemand anders op; een ontvangen recept doet niets tot jij het bevestigt.',
  bijdragen: 'Hier maak je een testrapport zonder chassisnummer of serienummers, stuur je een eigen recept in, of haal je (alleen als je dat aanzet) recepten van de gemeenschap op. AutoCAN stuurt zelf niets op.',
  eigen: 'Hier beheer je jouw eigen methode-plug-in en sleutelbestand, vastgepind op hun vingerafdruk; alleen jij kan ze aanzetten.',
  home: 'Thuis vertelt in gewone taal hoe het met je auto gaat en wat je best als eerste doet.',
  dtc: 'Een foutcode is een melding die een module bewaart als ze iets vreemds zag; hier staat wat elke code betekent en of je kan rijden.',
  drive: 'Rijden toont tijdens het rijden de belangrijkste waarden, houdt je ritten bij en meet hoe snel de auto optrekt.',
  dash: 'Mijn scherm is jouw eigen dashboard: je kiest zelf welke meters je wil zien.',
  connect: 'Hier kies je de adapter in de OBD-poort en test je of de verbinding met de auto goed werkt.',
  garage: 'De garage bewaart je auto\'s en herinnert je aan onderhoud.',
  buying: 'De aankoopcontrole helpt je een tweedehandsauto na te kijken, bv. of er pas foutcodes gewist zijn.',
  tune: 'Tunen toont de tabellen in de motorcomputer en controleert wijzigingen; schrijven gebeurt nooit zonder jouw uitdrukkelijk akkoord.',
  export: 'Hier neem je al je gegevens mee in één bestand.',
  scripts: 'Scripts zijn kleine regels die iets doen als er iets gebeurt, bv. piepen als de motor te warm wordt.',
  functions: 'Hier staat wat jouw auto kan en welke opties aan of uit staan.',
  discover: 'Ontdekken toont het verkeer tussen de modules en probeert te achterhalen wat elk bericht betekent.',
  settings: 'Instellingen bewaart je voorkeuren en bepaalt wat andere programma\'s (agents) mogen doen.',
  woorden: 'De woordenlijst legt moeilijke woorden uit in gewone taal.',
  ecus: 'Een overzicht van alle modules met hun technische gegevens, voor wie dieper wil kijken.',
};
export const FALLBACK_EXPLAIN = 'Kies links iets in de boom; hier verschijnt dan uitleg in gewone taal over wat je ziet.';
export const explainFor = (route) => ROUTE_EXPLAIN[route] || FALLBACK_EXPLAIN;
