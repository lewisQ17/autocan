// Demo backend for the track screens (route drawing and the MoTeC file of a trip or a lap session). Invented data, labelled demo.
// install(ctx) returns an async route(method, path, seg, body, query); undefined = not mine.
export function install(ctx) {
  const { HttpErr } = ctx;
  const NOTE = 'Demo: een verzonnen route, geen echte rit. Alleen de vorm, geen kaart. Noord is boven. De kleur van de lijn is de snelheid.';
  // an oval with a faster straight and a slower bend; [lat, lon, seconds, km/h]
  const oval = (n, laps) => {
    const pts = [];
    for (let i = 0; i <= n * laps; i++) {
      const th = (2 * Math.PI * i) / n;
      pts.push([+(50.88 - 0.0007 * Math.cos(th)).toFixed(6), +(4.7 + 0.0021 * Math.sin(th)).toFixed(6), i, Math.round(75 + 30 * Math.cos(2 * th) + 6 * Math.sin(th * 3))]);
    }
    return pts;
  };
  const speeds = (pts) => pts.map((p) => p[3]);
  const route = (pts, extra = {}) => ({ points: pts, count: pts.length, distance_km: 1.9, speed_source: 'gps', min_kmh: Math.min(...speeds(pts)), max_kmh: Math.max(...speeds(pts)), note_nl: NOTE, ...extra });
  const csv = (what) => new Response(
    `"Format","MoTeC CSV File",,,"Workbook",""\n"Venue","",,,"Worksheet",""\n"Vehicle","Alfa Romeo Giulia (demo)",,,"",""\n"Driver","",,,"Engine ID",""\n"Device","AutoCAN"\n`
    + `"Comment","Demo: verzonnen gegevens van ${what}. Niet geprobeerd in MoTeC i2.",,,"Session",""\n"Log Date","01/01/2026",,,"Origin Time","0.000","s"\n"Log Time","12:00:00 PM",,,"Start Time","0.000","s"\n`
    + `"Sample Rate","1",,,"End Time","4",,\n"Duration","4","s",,"Start Distance","0","m"\n"Range","Entire Outing",,,"End Distance","0","m"\n\n\n"Time","Ground Speed"\n"s","km/h"\n"0","50"\n"1","55"\n"2","60"\n"3","58"\n"4","52"\n`,
    { status: 200, headers: { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="demo-motec.csv"' } });
  return async (method, p, seg) => {
    if (method !== 'GET') return undefined;
    if (p === '/motec') {
      return { format: 'MoTeC CSV File', tested_in_i2: false,
        note_nl: "Niet geprobeerd in MoTeC i2: dat is Windows-software met een licentie die hier niet beschikbaar is. Het bestand volgt het formaat zoals andere programma's het voor i2 schrijven. Lukt het importeren niet, dan is dat een fout in AutoCAN: meld het.",
        limits_nl: ['Een rit wordt twee keer per seconde bewaard; GPS van een telefoon geeft ongeveer één positie per seconde.', 'Wat niet gemeten is, blijft in het bestand leeg.'],
        sources: [{ title: 'MoTeC Global Forum: documentation for MoTeC CSV format (support, 2018)', url: 'forum.motec.com.au, viewtopic.php?f=26&t=3864' }] };
    }
    if (seg[0] === 'trips' && seg[1] && seg[2] === 'route') return route(oval(60, 1));
    if (seg[0] === 'trips' && seg[1] && seg[2] === 'export.motec.csv') return csv('een rit');
    if (seg[0] === 'trips' && seg[1] && seg[2] === 'export.gpx') {
      const trkpts = oval(60, 1).map((q) => `<trkpt lat="${q[0]}" lon="${q[1]}"></trkpt>`).join('');
      return new Response(`<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="AutoCAN demo"><trk><name>Demo</name><trkseg>${trkpts}</trkseg></trk></gpx>\n`,
        { status: 200, headers: { 'Content-Type': 'application/gpx+xml', 'Content-Disposition': 'attachment; filename="demo.gpx"' } });
    }
    if (seg[0] === 'laps' && seg[1] && seg[2] === 'route') {
      if (seg[1] === 'onbekend') throw new HttpErr(404, 'not_found', 'Deze sessie bestaat niet (meer).');
      const pts = oval(45, 3);
      return route(pts, { laps: [{ n: 1, t: 45, time_s: 45 }, { n: 2, t: 90, time_s: 45 }, { n: 3, t: 135, time_s: 45 }], start_s: 0,
        line: { a: { lat: 50.8793, lon: 4.6997 }, b: { lat: 50.8793, lon: 4.7003 } } });
    }
    if (seg[0] === 'laps' && seg[1] && seg[2] === 'export.motec.csv') return csv('een rondesessie');
    return undefined;
  };
}
