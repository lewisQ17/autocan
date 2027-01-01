"""Search by complaint ("trilt stationair") over the symptoms of the bundled open fault code data, and short Dutch for those sentences.

The data (OBDex, CC0) has 16,457 different English symptom sentences. We do not machine translate them: each sentence is read as one or more
CONCEPTS (a complaint a driver notices), and the Dutch of a concept is written by hand. So "Rough idle and vibration, MIL on" shows as
"De motor loopt onrustig bij stilstand; Trillingen; Het motorlampje brandt". What no concept covers stays English (`nl()` returns None).
Public API: `concepts(sentence)`, `nl(sentence)`, `find(query)`, `search(query, present)`.
"""
from __future__ import annotations

import gzip
import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

INDEX = Path(__file__).resolve().parent / "data" / "symptom_index.json.gz"

# (id, Dutch sentence, pattern in the English data, words people type: each entry is one or more word beginnings that must all occur)
_C: tuple[tuple[str, str, str, str], ...] = (
    ("rough_idle", "De motor loopt onrustig bij stilstand", r"(rough|uneven|unstable|erratic|irregular|fluctuat\w*|hunting|poor|cold|bumpy)[ \w,-]{0,18}idl|idle[ \w]{0,14}(rough|uneven|unstable|hunt|dip|fluctuat|shak|drop|surg)|idling rough",
     "onrustig|stationair tril|stationair schok|stationair schud|stilstand tril|stilstand schud|hobbel|rough idle|loopt op drie|toerental schommel|toerental pend"),
    ("misfire", "De motor mist (een cilinder doet niet goed mee)", r"misfir|(uneven|unsteady) (running|pull|combust)|roughness|runs? (on|rough|uneven)|rough[- ]?(er)?[ -]running|running rough|engine running roughly|cylinder (is )?(shut|cut|switched) off|dead cylinder|cylinders? drop",
     "mist|misfire|hapert|overslaan|slaat over|drie cilinder|loopt onregelmatig|pruttel"),
    ("vibration", "Trillingen", r"vibrat|shak(e|ing|es)\b|shudder|judder", "tril|schud|vibra|shak"),
    ("jerk", "Schokken of bokken tijdens het rijden", r"jerk|buck(ing|s)\b|jolt|surg(e|ing)|stumbl|lurch", "schok|bok|rukk|jerk|stoot"),
    ("hesitation", "Inhouden bij gas geven", r"hesitat|sluggish|delayed (throttle|response|accel)|poor (acceleration|response|throttle)|flat spot|slow (throttle|response|accel)|weak acceler|lag\b", "houdt in|inhoud|gas geven|gaat traag|trekt slecht|accelere|hesitat"),
    ("power", "Minder vermogen", r"(loss|lack|drop|less|reduced|reduction|low(er)?|limited|restricted|missing|noticeable|changed|power) ?(of |in |engine |drive |motor |electric |overall )*(power|torque|performance|output|drive)|power (loss|reduc|limit|drop|cut|derat)|underpower|derat|weak (acceler|engine|performance)|engine speed may be limited|less pull",
     "vermogen|geen kracht|trekt niet|trekt slecht|krachteloos|power|traag|slap"),
    ("limp", "Noodprogramma: de auto beperkt zichzelf", r"limp|fail-?safe|emergency (mode|program|running)|default (mode|gear)|restricted drive mode|reduced power mode", "noodloop|noodprogram|limp|begrensd"),
    ("stall", "De motor slaat af", r"stall|engine (may )?(dies|cuts? out|shuts? (off|down)|stops)|cutting out|shutdown of the engine|sudden engine", "slaat af|valt uit|afslaan|valt stil|stall|stilval"),
    ("no_start", "De auto start niet", r"no[- ]?start|(does|will|may|can|could)(es)? ?(no|n['o]?t) (re)?start|cannot (be )?start|(not|n't|cannot|no) (re)?(start|crank)|cranks? (but|without)|start(er|ing)? (blocked|inhibit|disabled|prevented|not possible)|no crank|fails to start|starting (is )?(prevented|inhibited|blocked)|prevents start", "start niet|wil niet starten|niet starten|geen start|no start|doet niks"),
    ("hard_start", "Slecht starten", r"(hard|difficult|poor|long|longer|delayed|extended|bad|slow|rough|trouble|harder|problem|problems)[ -]*(cold |hot |warm |engine )*(re)?(start|crank)|start(ing)? (problem|difficult|trouble)|cranking (longer|before)|worse starting|cold start(ing)? (worse|problem|poor)", "slecht start|start slecht|start moeilijk|moeilijk start|lang start|start lang|hard start|moeizaam start"),
    ("cold", "Vooral bij een koude motor", r"cold[- ](start|engine|weather|run|phase|idle)|when cold|in (frost|winter|the cold)|low (ambient )?temperatures|in cold", "koud|winter|vries|vorst"),
    ("hot", "Vooral bij een warme motor", r"hot[- ](start|soak|engine|restart)|when (hot|warm)\b(?! no)|in heat|high ambient", "warme motor|als hij warm|heet"),
    ("consumption", "Hoger verbruik", r"(higher|increased|more|high|excess\w*|rising|raised|poor|worse|reduced|lower)[ \w]{0,16}(consumption|fuel use|fuel economy|mileage|economy)|consumption (up|rise|higher|increase)|uses? more fuel", "verbruik|zuipt|drinkt|consumption|onzuinig"),
    ("white_smoke", "Witte rook", r"white (exhaust )?(smoke|steam)", "witte rook|white smoke|stoom uitlaat"),
    ("black_smoke", "Zwarte rook", r"black (exhaust )?smoke|soot(y)? (smoke|exhaust)|dark smoke", "zwarte rook|black smoke|roet uit"),
    ("blue_smoke", "Blauwe rook (olie)", r"blue (exhaust )?smoke|oil smoke|burning oil", "blauwe rook|blue smoke"),
    ("smoke", "Rook uit de uitlaat", r"(?<!white )(?<!black )(?<!blue )(?<!white exhaust )\bsmoke|smoking", "rook|rookt|smoke"),
    ("fuel_smell", "Brandstoflucht", r"(fuel|petrol|gasoline|gas|diesel|unburnt fuel|hydrocarbon)[ -]*(smell|odou?r|vapou?r smell)|smell of[ \w]{0,16}(fuel|petrol|gasoline|diesel|vapou?r)", "benzinelucht|ruikt naar benzine|dieselgeur|benzinegeur|brandstoflucht|stinkt naar benzine|fuel smell"),
    ("smell", "Een vreemde geur", r"(exhaust|sulphur|sulfur|rotten|burn\w*|sweet|egg)[ -]*(egg )?(smell|odou?r)|smell of (exhaust|sulph|sulf|rotten|burn|coolant|refriger|solvent)|odou?r", "rotte eieren|zwavel|geur|stinkt|ruikt|brandlucht|smell"),
    ("loud_exhaust", "De uitlaat klinkt luider", r"(loud\w*|noisy|changed|deeper|blowing|hissing)[ \w]{0,14}exhaust|exhaust[ \w]{0,12}(noise|sound|loud|blow|tick|hiss)", "uitlaat lawaai|uitlaat luid|uitlaat blaas|brommende uitlaat|exhaust noise"),
    ("knock", "Kloppen of pingelen", r"knock(?! (control|sensor|protection))|pinging|detonat|diesel rattle", "klop|pingel|knock|tikt"),
    ("noise", "Vreemd geluid", r"nois(e|y|es)|rattl|whin(e|ing)|hum(ming)?\b|squeal|clunk|click|grind|whistl|hiss|buzz|tick(ing)?\b|chirp|howl|scrap(e|ing) |bang(s|ing)?\b|rumbl", "geluid|ratel|fluit|piep|tik|gebrom|gierend|lawaai|noise|zoemt|bonk|knars"),
    ("overheat", "De motor wordt te warm", r"overheat|too hot|(high|rising|excessive) (engine |coolant )?temperature|temperature (gauge )?(high|rises|climbs|in the red)|running hot", "te warm|te heet|oververhit|kookt|overheat|temperatuur hoog|rood temperatuur"),
    ("slow_warm", "De motor wordt niet of traag warm", r"(slow|longer|long|delayed|poor)[ \w-]{0,10}warm-?up|(never|not|does not|doesn't) (reach|get)[ \w]{0,20}(operating )?temp|runs (too )?cold|engine stays cool|temperature gauge (stays )?low", "wordt niet warm|niet warm|blijft koud|traag warm|wijzer laag|slow warm"),
    ("fan", "De koelventilator draait vreemd", r"(cooling |radiator |engine |coolant )?fans?\b[ \w]{0,24}(run|stay|constant|loud|full|permanent|always|not|never|high|no function|inop|noise|switch|stop|off|on\b)|no (cooling )?fan", "ventilator|koelvin|fan"),
    ("high_idle", "Het toerental bij stilstand is te hoog", r"(high|elevated|raised|increased|fast)[ \w]{0,8}idl|idle (speed )?(too )?(high|raised|increas)|revs? (too )?high|engine (speed )?races", "toerental hoog|hoog toerental|hoog stationair|high idle|toeren te hoog"),
    ("turbo", "Te weinig of te veel turbodruk", r"turbo ?lag|(over|under)-?boost|boost (pressure )?(too|low|high|missing|lost|drop|limited)|no boost|(low|less|reduced|no|weak|missing) boost|boost (loss|build)|charge pressure", "turbo|turbodruk|boost|drukt niet"),
    ("harsh_shift", "Ruw, laat of vreemd schakelen", r"(harsh|hard|delayed|late|erratic|rough|abrupt|bumpy|wrong|slow|poor|jerky|firm|uncomfortable|changed|early|missed|jolting|unusual|soft)[ \w,/-]{0,18}(shift|gear ?change|engage)|shift\w*[ \w]{0,16}(harsh|delay|late|hard|rough|jerk|feel|quality|flare|abrupt|shock|point)|gear hunting", "schakelt ruw|schakelt schok|schakelt laat|schakelen|automaat schok|schakelschok|versnelling|harsh shift"),
    ("slip", "De versnellingsbak of koppeling slipt", r"slip(s|ping|page)?\b|engine (speed|rev)[ \w]{0,12}(rise|flare|climb)|flare", "slip|toeren zonder snelheid|koppeling slip"),
    ("gear_stuck", "De bak blijft in één versnelling of mist er een", r"(stuck|stays|remains|fixed|locked|held) in[ \w]{0,16}(gear|first|second|third|one gear|neutral|park)|(one|single|fixed) gear|no (up|down|further )?-?shift|(gear|gears)[ \w]{0,20}(missing|unavailable|not (available|engag|selec)|locked|lost|blocked)|no (reverse|forward|drive)\b|reverse[ \w]{0,18}(unavailable|missing|not|fail)|(cannot|unable to|will not|does not) (shift|select|engage)|(3rd|third|2nd) gear (only|start)|fewer gears", "blijft in versnelling|achteruit|geen versnelling|wil niet schakelen|stuck gear|schakelt niet"),
    ("park", "De stand P of de keuzehendel werkt niet goed", r"\bpark\b[ \w]{0,24}(cannot|not|blocked|lock|lost|fail|select|message|stuck|warning)|shift (out of|to|into) p(ark)?\b|selector|shifter|key (cannot|can't)[ \w]{0,20}remov|shift ?lock|gear (display|indicator|indication)|mode indicator|\bprnd", "keuzehendel|stand p|uit park|parkeerstand|pook|selector"),
    ("awd", "De vierwielaandrijving werkt niet goed", r"\b(awd|4wd|4x4|all-wheel|four-wheel|transfer case|low range)\b", "vierwiel|4x4|awd|quattro|4wd"),
    ("clunk", "Een tik of klap bij schakelen of optrekken", r"clunk|bang when|tie-?up|driveline", "klap bij|klapt bij|bonk bij|clunk"),
    ("charge_ev", "Laden lukt niet of gaat traag", r"charg(ing|e|es|er)\b[ \w]{0,30}(not possible|block|abort|interrupt|stop|slow|limit|refus|inhibit|fail|reduc|unavail|not start|not work|fault|disabled|does not|denied|cannot|break|cancel|end)|(no|slow\w*|reduced|ac|dc|fast|cannot|longer) (ac |dc |fast |hv )?charg(ing|e)\b(?! air)|(cannot|not|won't) be charged|vehicle (does not|will not|won't) charge|plug[ \w]{0,16}(locked|stuck|not release)", "laadt niet|laden|laadpaal|opladen|charg|laadkabel"),
    ("range", "Minder elektrisch bereik of minder batterijvermogen", r"(electric|ev|battery)[ -]*(range|only|mode|assist|power|drive)[ \w]{0,24}(reduc|limit|less|short|lower|unavail|lost|not)|(reduced|less|no|limited|lower|shorter|weaker|restricted)[ \w]{0,10}(electric|ev|battery|regen\w*|hybrid|assist)|range (reduc|drop|loss|short)|regenerat\w* brak\w*[ \w]{0,16}(reduc|limit|unavail|off|lost)|engine (may )?runs? (more|often|constantly|longer)|automatic switch to petrol", "bereik|actieradius|elektrisch rijden|batterij snel|range|recuper"),
    ("not_ready", "De auto wordt niet rijklaar", r"\bready\b(?! code)|(not|no) (drive|move)\b|does not (drive|move)|vehicle (immobile|cannot be driven|will not move|does not move)|high-voltage system (off|shut|disabled|does not)|contactors?|drive (system )?(blocked|shut|not available|disabled|lost)", "rijklaar|ready|rijdt niet|geen aandrijving|beweegt niet"),
    ("battery_flat", "De 12 volt accu loopt leeg", r"(battery|12 ?v)[ \w-]{0,16}(drain|discharg|flat|dead|goes flat|runs down|weak|low)|(drain|discharg|flat|dead|weak)\w*[ \w]{0,12}battery|dim(ming)? (light|head)|low voltage", "accu leeg|batterij leeg|lege accu|accu loopt|battery drain|accu plat|lichten zwak"),
    ("ac", "De airco koelt niet goed", r"(no|poor|weak|less|reduced|insufficient|warm)[ \w/-]{0,10}(cooling|cold air|a/?c|air[- ]condition)|(a/c|ac|air[- ]?condition\w*|climate|compressor)[ \w]{0,24}(off|not|inop|no |weak|fail|disabled|unavail|incorrect|limited|stop|without|reduc|cycl|poor|never)|cabin (too )?(hot|warm)|air (is )?not cold", "airco|koelt niet|klimaat|geen koude lucht|air condition"),
    ("heat", "De verwarming of ontdooiing werkt niet goed", r"(no|poor|weak|less|slow\w*|reduced)[ \w/-]{0,10}(heat(er|ing)?\b|cabin heat|warm air|defrost|demist)|heat(er|ing)[ \w]{0,18}(not|weak|slow|inop|no |cold|fail|stays|unavail|poor)|cabin (heat|stays cold)|fog(ging|ged)|windows? mist|defrost|temperature (blend|door|flap)|blower|air (distribution|flow|outlet)", "kachel|verwarming|ontdooi|beslagen|blower|geen warme lucht|heater"),
    ("cruise", "De cruisecontrol werkt niet", r"cruise(?! control and lane)|speed limiter", "cruise|snelheidsregel"),
    ("adas", "Rijhulp werkt niet (rijstrook, afstand, noodrem)", r"(adaptive cruise|lane|collision|blind[- ]spot|driver assist|assist(ance)? system|emergency brak|parking (aid|assist|sensor)|park assist|distance (control|warning)|traffic sign|radar|automatic braking|cross traffic|drowsi|attention)", "rijhulp|rijstrook|dodehoek|dode hoek|noodrem|parkeersensor|radar|adaptieve|lane|parkeerhulp"),
    ("camera", "De camera geeft geen of een slecht beeld", r"camera|black screen|no image|rear view", "camera|achteruitrijcam|beeld"),
    ("startstop", "Start en stop werkt niet", r"(auto|start|stop)[ /-]*(start|stop)[ \w/-]{0,24}|auto-?stop", "start stop|stop start|startstop"),
    ("steering", "Het stuur gaat zwaar of de stuurhulp valt weg", r"steer\w*[ \w]{0,24}(heavy|assist|stiff|effort|hard|warning|power|reduc|weak|pull|lock|off-cent|not)|(heavy|heavier|hard|stiff)[ \w]{0,8}steer|power steering|steering (wheel )?(off|crooked|not straight)", "stuur zwaar|zwaar sturen|stuurbekracht|stuur trekt|steering|stuur scheef"),
    ("brake", "De remmen voelen anders of de remhulp is minder", r"brak(e|es|ing)[ \w]{0,24}(assist|boost|pedal|hard|soft|spong|weak|long|reduc|pull|feel|effort|noise|force|drag|hot|performance|distance|unaffect|retain|fail|heavier|function)|(longer|weaker|harder|soft|spongy|heavier|firm)[ \w]{0,12}(brak|stopping|pedal)|pedal (feel|travel|vibrat|puls|hard|soft)", "rem zacht|rempedaal|remt slecht|remmen|remweg|rem slepen|brake"),
    ("epb", "De parkeerrem werkt niet goed", r"parking brake|handbrake|\bepb\b|auto hold|hill[- ](hold|start)", "parkeerrem|handrem|parking brake|hill hold"),
    ("abs_lamp", "Het ABS-lampje brandt", r"\babs\b(?=[ \w/,]{0,40}(lamp|light|warn|on\b|indicator|message|fault))|antilock[ \w]{0,10}(lamp|light|warn)", "abs"),
    ("esc", "De stabiliteits- of tractieregeling is uit", r"\besc\b|\besp\b|stability|traction control|\btcs\b|\bvsc\b|\bdsc\b|abs[ \w/]{0,24}(disabled|off|inactive|unavailable|not (work|active)|deactivat|lost|inop|without)|without abs|wheels? (may )?lock", "esp|esc|tractie|stabiliteit|slipregeling"),
    ("brake_lamp", "Het remlampje brandt", r"brake[ \w/]{0,14}(lamp|light|warning|message|indicator)(?!s? (do not|not|out|stay))", "remlampje|brake light|rood rem"),
    ("brake_lights", "De remlichten werken niet goed", r"brake ?lights? (do not|not|out|stay|always|inop|fail|perman)|stop ?lamps?", "remlicht"),
    ("airbag", "Het airbaglampje brandt", r"(airbag|srs|restraint|occupant|passenger airbag)[ \w/-]{0,30}(lamp|light|warn|on\b|off|indicator|message|readiness|status|disabled|fault)|air ?bag warning|belt warning|seat ?belt (light|lamp|warn|remind)", "airbag|srs|gordel"),
    ("airbag_off", "Airbags of gordelspanners werken mogelijk niet bij een botsing", r"(airbags?|restraint|pretension\w*|protection|curtain|inflat\w*|deploy\w*|belts?|impact|crash|side|headrest|bolster)[ \w/,-]{0,50}(not (deploy|fire|work|trigger|armed|available|protect|activ|function|ignite|release|respond)|disabled|reduced|disarmed|may fail|no deploy|missing|lost|fail|without|off|late|limited|wrong|stays|deactivat)|deployment|(un)?belted|lap belt|may not (deploy|fire)|(no|reduced|without|missing|less|limited) (\w+ ){0,3}(protection|airbag|restraint|deployment|pretension)", "airbag werkt|botsing"),
    ("airbag_safe", "Veiligheid: werk nooit zelf aan de stekkers van de airbags", r"do not probe|unplug airbag|unintended deploy|inadvertent", "airbag stekker"),
    ("trans_lamp", "Waarschuwing van de versnellingsbak", r"(transmission|gearbox|shift system|service transmission|clutch|gear|driveline|trans\b)[ \w]{0,20}(lamp|light|warn|message|indicator|overheat|temperature|fault|flash)", "versnellingsbak lampje|baklampje|transmission warning|tandwiel"),
    ("hybrid_lamp", "Waarschuwing van het hybride of elektrische systeem", r"(hybrid|ev\b|high-voltage|hv\b|electric|traction battery|fuel cell|hydrogen|battery system)[ \w/-]{0,28}(warn|lamp|light|message|fault|mil|notice)|service (hybrid|high-voltage)|check hybrid", "hybride waarschu|hybrid warning|hv waarschu|hybride lampje"),
    ("batt_lamp", "Het acculampje brandt of de dynamo laadt niet", r"(battery|charging system|charge|alternator|generator|12 ?v)[ \w-]{0,14}(lamp|light|warn|indicator|message)|(alternator|generator)[ \w]{0,16}(not|no |fail|stop|over|under|weak)|not charging|overcharg|undercharg", "acculamp|acculicht|batterijlamp|dynamo|laadt de accu niet|battery light|alternator"),
    ("oil_lamp", "Waarschuwing van de motorolie", r"oil[ \w]{0,16}(lamp|light|warn|pressure|level|message|gauge|dilut|consum)|low oil", "olielamp|oliedruk|oliepeil|oil light|olie verbruik"),
    ("tpms", "Waarschuwing van de bandenspanning", r"tpms|ti?yre?[ -]*(pressure|warn|sensor)|tire", "bandenspanning|tpms|bandendruk|tyre|tire"),
    ("gauge", "Een meter op het dashboard klopt niet", r"(gauge|speedo\w*|tacho\w*|display|reading|odometer|cluster|range display|indicator|fuel level|needle|readout)[ \w]{0,34}(wrong|incorrect|drop|zero|dead|fluctuat|implaus|not|no |jump|inaccura|erratic|blank|missing|empty|fail|fixed|stuck|stays|off|false|unreliable|flicker|inop|freez|frozen|below|unchanged|lost)|(no|wrong|incorrect|implausible|missing|false|erratic|inaccurate|blank|dead|frozen) (\w+ ){0,3}(gauge|speedo\w*|tacho\w*|display|reading|odometer|fuel level|speed|temperature|cluster|indication|range)", "meter|teller|toerenteller|snelheidsmeter|tankmeter|dashboard|gauge|wijzer"),
    ("fuel_gauge", "De brandstofmeter klopt niet", r"fuel (gauge|level|display|reading|range)|range (display|estimate|shown)", "brandstofmeter|tankmeter|benzinemeter|fuel gauge"),
    ("emission", "De auto kan zakken voor de emissietest of de keuring", r"emissions?[ \w/]{0,20}(test|inspection|fail|check)|inspection|readiness|monitor\w*[ \w]{0,24}(not|incomplete|suspend|stay|block|never|stopp|off)|(not|never) complete|smog", "keuring|emissietest|apk|readiness|monitor|inspection"),
    ("emissions_up", "Meer uitstoot", r"(higher|increased|more|raised|elevated|excess\w*|rising)[ \w]{0,16}(emission|nox|soot|hydrocarbon|particul|pollut)|emissions (rise|increase|up|higher)|soot load", "uitstoot|emission"),
    ("regen", "Het roetfilter reinigt zich te vaak of niet", r"regenerat(?!ive|ion brak)|particulate|\bdpf\b|\bgpf\b|filter (load|clog|satur|full|block)", "roetfilter|regenerat|dpf|fap"),
    ("adblue", "Waarschuwing van AdBlue", r"adblue|\bdef\b|urea|\bscr\b|reductant|countdown|exhaust fluid", "adblue|ureum|def|scr"),
    ("refuel", "Tanken lukt moeilijk", r"refuel|fuel ?nozzle|filler|pump (shuts|clicks) off|fueling|fuelling (stop|diff)", "tanken|tankpistool|refuel|tankklep"),
    ("fuel_leak", "Er lekt iets", r"leak(s|age|ing)?\b|drip|puddle|fluid loss|loses? (oil|coolant|fluid)|low (coolant|fluid) level|coolant (loss|consum)", "lekt|plas|druppel|leak|lekkage|verliest"),
    ("message", "Een melding op het dashboard", r"message|notice in|display(ed)? (in|on) the (cluster|dash)|prompt|chime", "melding|message|bericht op"),
    ("doors", "Een deur, slot of klep werkt niet", r"\b(door|lock(s|ing)?|unlock\w*|tailgate|liftgate|trunk|boot|hood|bonnet|latch|hatch|central locking)\b(?! steering)", "deur|slot|vergrendel|koffer|achterklep|motorkap|lock"),
    ("keys", "De sleutel of afstandsbediening wordt niet herkend", r"\b(key|keyless|fob|remote|immobili[sz]er|transponder|push-button|start button|passive entry)\b", "sleutel|afstandsbed|keyless|key|startonderbrek"),
    ("window", "Een raam, dak of spiegel werkt niet", r"\b(windows?|sunroof|roof|mirrors?|sunshade|convertible|pinch|one-touch|blind)\b(?!s? mist)", "raam|ruit|spiegel|schuifdak|window|dak"),
    ("seat", "Een stoelfunctie werkt niet", r"\b(seats?|headrest|lumbar|massage|recline)\b(?! ?belt)", "stoel|seat"),
    ("lights", "Verlichting werkt niet goed", r"(head|tail|fog|turn|interior|daytime|parking|high|low|reverse|hazard|ambient|cornering|licen[sc]e)[ -]?(signal )?(lamps?|lights?|beam)|\b(lighting|bulb|headlight|headlamp|indicators? (flash|fast)|hazards?|illumination|leds?)\b|lights? (flicker|out|off|dim|stay|do)", "koplamp|verlichting|knipper|licht|lamp brandt niet|lights"),
    ("wiper", "De ruitenwissers of sproeiers werken niet goed", r"wiper|washer", "wisser|sproei|wiper"),
    ("horn", "De claxon werkt niet", r"\bhorn\b", "claxon|toeter|horn"),
    ("media", "Radio, scherm of telefoon werkt niet goed", r"\b(radio|audio|infotainment|navigation|screen|bluetooth|phone|speaker|sound|tv|media|usb|antenna|gps|telematic\w*|emergency call|ecall|online|microphone|touch)\b", "radio|scherm|bluetooth|navigatie|geluid radio|telefoon|speaker"),
    ("suspension", "De vering of hoogteregeling werkt niet goed", r"suspension|ride height|damper|damping|air spring|level(l)?ing|vehicle (sits|height|leans)|ride (quality|harsh|comfort|firm)|handling|body roll|chassis", "vering|hoogteregel|zakt|demper|suspension|luchtvering"),
    ("comm", "Modules zijn niet bereikbaar", r"communicat|no (diagnos|scan)|not reachable|(module|controller|unit)[ \w]{0,24}(offline|silent|not respond|missing|no answer|unreachable|drops|does not respond)|bus (fault|error|off|down|silent)|scan tool|lost contact|network|(several|multiple|many|various)[ \w-]{0,24}(lamps|lights|warnings|functions|systems|modules|messages|u-codes)", "geen verbinding|communicatie|veel lampjes|alle lampjes|communication|uitlezen lukt niet"),
    ("replaced", "Vaak na vervangen of programmeren van een onderdeel", r"after (a )?(\w+ ){0,5}(replac|repair|install|swap|program|flash|updat|work|service|battery (change|disconn)|reset|fitting|clearing|learn|coding)", "na vervang|na reparatie|na herstel|nieuwe accu|after repair"),
    ("comes_goes", "De klacht komt en gaat", r"come(s)? and go(es)?|coming and going|intermittent|occasional|sporadic|now and then|sometimes|temporar|from time to time|on and off|flicker", "af en toe|soms|komt en gaat|intermittent"),
    ("followup", "Andere foutcodes erbij", r"\b(follow-?up|additional|further|other|related|companion|accompanying|misfire|lean|same|stored|trim|efficiency|possibly)\b[ \w/-]{0,30}codes?\b|codes? such as|[PBCU][0-9A-F]{4}", "andere codes"),
    ("oil_dilution", "Olie of brandstof waar die niet hoort", r"oil (dilut|in |contamin)|fuel in (the )?(oil|engine)|fouled|soot(ed|ing)?\b(?! load)|cok(ed|ing)|deposit", "olie in|verdunde olie"),
    ("substitute", "De computer rekent met een vervangwaarde", r"substitut|default value|fallback|replacement value|model(l)?ed value|backup value|calculated value|fixed value|(control|function|adapt\w*|check|monitoring|regulation)[ \w]{0,20}(off|suspended|frozen|switched off|disabled|limited|not possible|inactive|locked out)", "vervangwaarde"),
    ("catalyst_risk", "Kans op schade aan de katalysator", r"(catalyst|catalytic|converter)[ \w-]{0,24}(damag|risk|overheat|melt|destroy|glow|harm)|(risk|damage)[ \w]{0,14}(cataly|converter)|catalyst-damaging", "katalysator kapot|katalysator schade"),
    ("engine_damage", "Kans op motorschade", r"(engine|bearing|turbo\w*|transmission|piston|valve|internal|pump|mechanical)[ \w-]{0,14}(damage|wear|failure|destroy|seiz)|risk of (engine|serious|major)|(damage|wear) to", "motorschade"),
    ("intake_flap", "Een klep in inlaat of uitlaat beweegt niet", r"(flaps?|shutters?|runner|valves?)\b[ \w]{0,30}(stay|stuck|without|no function|not|inop|fixed|blocked|does|remain|open|closed|react)", "inlaatklep|uitlaatklep|flap"),
    ("fuel_cut", "De inspuiting schakelt uit", r"(injector|injection|cylinder|fuel)[ \w]{0,16}(shut ?off|cut|switched off|deactivat|disabled|stops|off\b)|bank shut", "inspuiting|injector"),
    ("mixture", "Het mengsel van lucht en brandstof klopt niet", r"mixture|\b(lean|rich)\b|fuel trim|\btrims?\b", "mengsel|te arm|te rijk|arm mengsel|rijk mengsel|lean|rich"),
    ("flow", "Te weinig doorstroming van lucht of koelvloeistof", r"(air|coolant|water)[ -]?flow|no air\b|circulation|gurgl|air (trapped|pocket)", "doorstroming|borrel|klots"),
    ("weather", "Vooral bij regen, vocht of hitte", r"wet weather|\brain|humid|washing|hot weather|moisture|damp\b|under sustained load", "regen|vocht|nat weer|na wassen"),
    ("value", "Een meetwaarde klopt niet", r"jump(s|ing)?\b|spik(e|es|y)|drift|implausib|live data|(values?|readings?|data|temperatures?|pressures?|speeds?|state of charge|signals?|levels?)[ \w]{0,34}(zero|impossib|maximum|minimum|lags?|flat|differ|deviat|shown|too (high|low)|noisy|unstable|unready|ignored)", "meetwaarde|waarde springt"),
    ("mil_later", "Het motorlampje gaat pas na enkele ritten branden", r"after (two|three|2|3|repeated|several|a few|multiple|one|1|\w+ consecutive)[ \w]{0,14}(trips?|driv\w*|cycles?|detect\w*|starts?|failures?)|on the second|(second|first|next) (trip|drive)", "lampje na paar ritten"),
    ("mil", "Het motorlampje brandt", r"(check|service)[ -]engine|\bmil\b|engine[ \w]{0,8}(warning )?(lamp|light)\b|malfunction( indicator)? (lamp|light)|\bepc\b|powertrain (warning|malfunction)|glow plug (lamp|light)|motor lamp|emissions? (warning )?(lamp|light)|stop engine", "motorlamp|motorlicht|storingslamp|check engine|mil|geel lampje|motormanagement|oranje lampje"),
    ("lamp", "Een waarschuwingslampje brandt", r"warning[ \w]{0,8}(lamps?|lights?|on\b|message|appear)|(lamps?|light|indicator|telltale)[ \w,]{0,20}(on|lit|flash|blink|illuminat|appear|stay|com|goes|depending|with|after|immediately)|^(warning|lamp)|warnings?$", "waarschuwing|lampje|warning light"),
    ("none", "Meestal merk je hier niets van", r"(no|without|barely|hardly|rarely|little|few|not|nothing)[ \w/,-]{0,26}(symptom|notic|change|complain|perceptible|drivab\w*|effect|visible|driving (problem|impact|restriction|difference|influence)|unremark|felt|obvious|else|impact|restriction|other (effect|sign)|problem|difference|abnormal|lamp at first)|unremarkable|unaffected|runs? normal\w*|(drives?|works?|driving|operation|behaves?|otherwise|remains?|stays?|braking|function\w*|available)[ \w]{0,16}(normal|fine|inconspicuous|available|retained)|stored only|only (the |a )?(stored )?code|code only|silent|often (none|nothing)|none\b|imperceptible|not felt", "niets merk|geen klacht"),
    ("equipment", "Een ander onderdeel van de auto werkt niet of blijft aan", r"(without|no) (function|effect|reaction|response|operation)|(does|do|will|may|can|could|is|are|cannot|stays?|remains?|runs?|switch\w*|work\w*|operate\w*|mov\w*|react\w*|respond\w*)[ \w]{0,24}(not|no longer|never|off|on|permanently|constantly|slowly|incorrect\w*|late|wrong\w*|only|fail|erratic\w*|unexpected\w*|unreliabl\w*|continuously|partially)\b|(not|no longer|cannot|never|un)[ -]?\w*(work|avail|function|operat|activ|possible|react|respond|open|close|move|switch|releas|engag|run|contro|reach|recogni|detect)|inoperative|inop\b|unavailable|disabled|failure|fails?\b|malfunction|out of (function|order)|dead\b|lost\b|deactivated|locked out|switched off|blocked|limited|restricted|reduced|implausible|incorrect|weaker|delayed|wrong|missing|interrupted|suspended", "werkt niet|doet het niet|not working"),
)
NL = {c[0]: c[1] for c in _C}
# fallbacks: only used when nothing more specific was found in the sentence
_WEAK = frozenset({"equipment", "lamp", "message", "noise", "smoke", "followup", "substitute", "value", "weather", "flow", "comes_goes", "replaced", "cold", "hot", "none"})
_RX = [(c[0], re.compile(c[2], re.I)) for c in _C]
_WORDS = [(c[0], [tuple(_w.split()) for _w in c[3].split("|")]) for c in _C]
_NO_MIL = re.compile(r"\b(no|without|usually no|often no|never)\b[ \w]{0,10}(check engine|mil\b|engine (warning )?(lamp|light)|malfunction)|(mil|check engine light|lamp)\b[ \w]{0,10}(stays off|not always|does not|off\b|may stay off)", re.I)
_MAYBE = re.compile(r"^\W*(possibl[ey]|maybe|sometimes|occasional|in rare|rarely|might|can |may )|\b(possible|possibly)\b", re.I)
_TOKEN = re.compile(r"[a-z0-9]+")


@lru_cache(maxsize=40000)
def concepts(sentence: str) -> tuple[str, ...]:
    """The complaints one English symptom sentence talks about, most telling first; () when we cannot read it."""
    hits = [cid for cid, rx in _RX if rx.search(sentence)]
    if "mil" in hits and _NO_MIL.search(sentence):
        hits.remove("mil")
        hits.append("none")
    if "lamp" in hits and any(h.endswith("_lamp") or h in ("mil", "abs_lamp", "airbag", "tpms", "mil_later") for h in hits):
        hits.remove("lamp")
    if "noise" in hits and any(h in hits for h in ("knock", "loud_exhaust", "clunk", "fan")):
        hits.remove("noise")
    if any(h in hits for h in ("white_smoke", "black_smoke", "blue_smoke")) and "smoke" in hits:
        hits.remove("smoke")
    if "fuel_gauge" in hits and "gauge" in hits:
        hits.remove("gauge")
    if "none" in hits and any(h not in _WEAK for h in hits):
        hits.remove("none")
    if "equipment" in hits and len(hits) > 1:
        hits.remove("equipment")
    return tuple(dict.fromkeys(hits))


def nl(sentence: str) -> str | None:
    """Short Dutch for one symptom sentence, or None (the caller then shows the English)."""
    hits = concepts(sentence)
    if not hits:
        return None
    text = "; ".join([NL[hits[0]], *(NL[h][0].lower() + NL[h][1:] for h in hits[1:4])])
    return f"Mogelijk: {text[0].lower()}{text[1:]}" if _MAYBE.search(sentence) and hits[0] != "none" else text


def _tokens(q: str) -> list[str]:
    return _TOKEN.findall(q.lower().replace("é", "e").replace("ë", "e").replace("ï", "i"))


def find(query: str) -> list[str]:
    """Concept ids a typed complaint is about. A later entry of the word list must be completely present ("stationair tril")."""
    toks = _tokens(query)
    got = []
    for cid, options in _WORDS:
        best = max((len(o) * 10 + sum(map(len, o)) for o in options if all(any(t.startswith(w) for t in toks) for w in o)), default=0)
        if best:
            got.append((-(cid not in _WEAK) * 100 - best, cid))
    return [cid for _, cid in sorted(got)]


def build_index() -> dict[str, dict[str, int]]:
    """{concept: {code: how many of its sentences mention it}}. Some ten seconds of work: done once by data/build_symptoms.py."""
    from . import dtc_packs
    out: dict[str, dict[str, int]] = {}
    for code, entry in dtc_packs._obdex().get("codes", {}).items():
        for cid, n in Counter(c for s in entry.get("s", []) for c in concepts(s)).items():
            out.setdefault(cid, {})[code] = n
    return out


@lru_cache(maxsize=1)
def _index() -> dict[str, dict[str, int]]:
    with gzip.open(INDEX, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def search(query: str, present: Iterable[str] = (), limit: int = 30) -> dict[str, Any]:
    """Codes that fit a complaint. Codes this car has now come first, then codes that fit more of the complaint, then the well known ones."""
    from . import dtc, dtc_packs
    from .dtc_curated import CURATED
    wanted = find(query)
    have = {dtc.normalize(c) for c in present}
    score: Counter[str] = Counter()
    for pos, cid in enumerate(wanted[:6]):
        for code, n in _index().get(cid, {}).items():
            score[code] += (1 if cid in _WEAK else 4) + min(n, 2) - min(pos, 2)
    ranked = sorted(score, key=lambda c: (c not in have, -score[c], c not in CURATED, not c.startswith("P0"), c))[:max(1, min(int(limit), 100))]
    items = []
    for code in ranked:
        info = dtc.describe(code)
        pack = dtc_packs.lookup(code) or {}
        sentences = dtc_packs._obdex()["codes"][code].get("s", [])
        items.append({"code": code, "title_nl": info.title_nl or pack.get("title_nl"), "title_en": info.title_en, "severity": info.severity,
                      "curated": info.curated, "present": code in have, "fits_nl": [NL[c] for c in wanted if any(c in concepts(s) for s in sentences)],
                      "causes": [c for c in pack.get("causes") or [] if c["likelihood"] != "zelden"][:3]})
    return {"query": query, "concepts": [{"id": c, "text_nl": NL[c], "codes": len(_index().get(c, {}))} for c in wanted], "total": len(score), "items": items}
