// Demo backend for "wat weet AutoCAN over mijn auto" (GET /api/car). Invented demo answer, labelled demo: the demo car is not real.
// install(ctx) returns an async route(method, path, seg, body, query); undefined = not mine.
export function install() {
  return async (method, p) => {
    if (method !== 'GET' || p !== '/car') return undefined;
    return {
      traits: { scanned: true, make: 'Alfa Romeo', model: 'Giulia', year: 2018, powertrain: 'ice', powertrain_nl: 'verbrandingsmotor', fuel: 'benzine', has: {}, answers: [] },
      make: 'Alfa Romeo', model: 'Giulia', year: 2018, demo: true,
      rows: [
        { key: 'standaard', title_nl: 'Standaard foutcodes en waarden', state: 'ja', text_nl: 'Voor elke auto die de Europese OBD-norm volgt kan AutoCAN foutcodes lezen en de gewone waarden tonen. Nog op geen enkele echte auto geprobeerd.' },
        { key: 'waarden', title_nl: 'Extra waarden van het merk', state: 'beperkt', text_nl: 'Demo: een paar extra waarden voor het merk, uit de open lijst van OBDb. Welke jouw auto echt geeft, zie je na Onderzoek mijn auto.' },
        { key: 'can', title_nl: 'Berichten op de auto ontcijferen', state: 'beperkt', text_nl: 'Demo: zet meekijken aan bij Ontdekken; dan blijkt of een bestand past.' },
        { key: 'codes', title_nl: 'Foutcodes uitgelegd', state: 'ja', text_nl: 'Demo: uitleg in gewone taal voor de standaardcodes en voor merkcodes uit een open lijst.' },
        { key: 'functies', title_nl: 'Functies aanzetten', state: 'ja', text_nl: 'Demo: recepten met de bron en hoe je het doet. Wat nu aan of uit staat, weten we pas na een uitlezing van de auto.' },
      ],
      notes_nl: [], summary_nl: 'Demo: voor deze verzonnen auto kent AutoCAN een paar dingen. Dit is geen echte auto.',
      disclaimer_nl: 'Alles komt uit open lijsten en eigenaarsverhalen en is nog nooit op een echte auto geprobeerd door AutoCAN.',
    };
  };
}
