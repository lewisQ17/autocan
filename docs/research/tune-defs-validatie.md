# Validatie van de definitie-lezers tegen echte, openbare bestanden

Datum: 2026-12-16. Code: `autocan/tune/defs/*`. Niets hiervan is op een echte auto of motorcomputer getest; "geverifieerd" betekent
hier alleen: de lezer verwerkt echte bestanden van derden zonder fout en de waargenomen conventies kloppen met het gedrag van de lezer.

Download-map (buiten de repo): `~/.claude/jobs/0eef3a65/tmp/realdefs/`. In de repo staan GEEN bestanden van derden; de tests
(`tests/tune/defs/test_defs_real_conventions.py`) gebruiken zelfgeschreven minimale voorbeelden die de gevonden conventies nabouwen.
Alle licenties zijn de repo-licenties volgens de GitHub-API; bestanden zonder licentie ("none") zijn alleen lokaal gelezen en nergens opgeslagen of gekopieerd.

## Gebruikte bestanden

| Bestand (lokale naam) | Bron | Licentie | Resultaat (tabellen / waarschuwingen) |
|---|---|---|---|
| joukoy_GM-V6.xdf, joukoy_p01.xdf | github.com/joukoy/gm-checksum-plugins (GM-V6.xdf, p01-checksum.xdf) | Apache-2.0 | 0 / 2 (alleen checksum-regio, geen kaarten; header en `XDFCHECKSUM` worden zonder fout gelezen) |
| mxt_06A906018CG.xdf | github.com/TracqiTechnology/MxT, example/motronic/06A906018CG.xdf | Apache-2.0 | 1 / 3 |
| superwofy_redline.xdf | github.com/superwofy/E9X-M-CAN-Integration-Module, "Variable redline/variable-redline-ikm0s.xdf" | MIT | 4 / 2 |
| snoman_ducati.xdf, snoman_bpl9.xdf | github.com/Snoman002/Engine-Tune-Repository-TunerPro-EFIlive-TunerCat (Ducati/Ducati_M15_3.xdf, Mazda/BPL9.xdf) | geen | 16 / 12 en 1 / 5 |
| ms42.xml | github.com/Mael-Le-Garrec/E46, tools/MS42_ECU_Definitions_v0.44.xml (RomRaider, oorspronkelijk hobbit382/RomRaider-forum) | geen | 153 / 61 (8 ROM's, `base`-overerving) |
| aij_AE5K700V.xml | github.com/aijii/aijmod-final_2023, SubaruDefs/RomRaider/ecu/RR_AE5K700V_ecuf.xml | geen | 0 / 61 (basis-ROM `32BITBASE` zit niet in het bestand: terecht overgeslagen) |
| jengacat_FA24DIT.xml | github.com/Jengacat/subaru-dit-defs, definitions/ecuflash/Metric/FA24DIT_LHBKG00H_EcuFlash.xml | GPL-3.0 | 0 / 61 (ECUFlash-stijl; basisbestand `FA24DIT_BASE_METRIC` ontbreekt: terecht overgeslagen) |
| asap2_demo_v161.a2l | github.com/christoph2/pyA2L, examples/ASAP2_Demo_V161.a2l (ASAM-voorbeeld V1.61) | repo GPL-2.0; het bestand zelf heeft geen licentietekst | 28 van 50 CHARACTERISTICs / 31 |
| pya2l_engine_ecu.a2l | github.com/christoph2/pyA2L, examples/engine_ecu.a2l | GPL-2.0 | 1 van 2 / 5 |
| pyxcp_etas.a2l | github.com/christoph2/pyxcp, pyxcp/aml/EtasCANMonitoring.a2l | LGPL-3.0 | 0 (geen CHARACTERISTIC) / 2 |
| a2ltool_measurement.a2l, a2ltool_software_b.a2l | github.com/DanielT/a2ltool (fuzz/seeds/..., fixtures/a2l/software_b.a2l) | Apache-2.0 | 0 (geen CHARACTERISTIC) |
| canexplorer_example.a2l | github.com/AKJ7/CANExplorer, examples/calibration/example.a2l | MIT | 7 van 8 / 5 (1 ASCII overgeslagen) |
| vagre_simos85.a2l, vagre_med17.a2l | github.com/oscarmcnulty/vag-ecu-re (ecus/simos85/maps/simos85.a2l, ecus/med17/maps/med17_openpilot_lowspeed.a2l) | NOASSERTION | 69 van 69 en 12 van 12 |
| aurix_InjResuCmp.a2l | github.com/keeper999/EngineControl_Aurix, 03_A2l/InjResuCmp.a2l | geen | 10 van 10 |

## Gevonden en opgelost

| Formaat | Bevinding in echte bestanden | Fix |
|---|---|---|
| XDF | As met `EMBEDDEDDATA` zonder `mmedaddress` maar met `LABEL`-regels = vaste aswaarden (superwofy, Ducati, BPL9) | as wordt uit de labels gelezen (voorheen: as weggelaten met foutmelding) |
| XDF | `LABEL value=""` of `"(null)"` komt voor (MxT, Ducati) | as overgeslagen met duidelijke melding, kaart blijft |
| XDF | Oude 1.50-bestanden hebben `<baseoffset>0</baseoffset>` als tekst, 1.60 als attributen `offset`/`subtract` | beide gelezen |
| XDF | `mmedmajorstridebits` gelijk aan de elementgrootte bij een kaart met rijen en kolommen (BPL9 Fuel/Timing Map) wijst op kolom-voor-kolom opslag | kaart overgeslagen met eigen melding (`TableDef` kan geen kolomvolgorde dragen) |
| RomRaider | `<!DOCTYPE roms [ ... <!ENTITY deg "&#176;"> ... ]>` met interne DTD (ms42) werd geweigerd | uitzondering: alleen doctype `roms`, intern, zonder SYSTEM/PUBLIC, max 20 entiteiten met platte tekst van max 8 tekens zonder `&`; al het andere blijft geweigerd (tests) |
| RomRaider | `storageaddress` is hexadecimaal ook zonder `0x` ("C0B4C", "02a018"); ECUFlash gebruikt attribuut `address` | altijd hex gelezen; `address` als alternatief |
| RomRaider | schaal staat vaak als kindelement `<scaling units expression to_byte format .../>` in de tabel of as, niet als benoemde verwijzing | geneste schaal gelezen, over een benoemde heen gelegd |
| RomRaider | meerdere `<scaling>` per tabel (`category="Metric"`/`"Imperial"`): de laatste pakken gaf Fahrenheit | de eerste wordt gebruikt en er komt een waarschuwing met de eenheid |
| RomRaider | `<rom base="X">` erft tabellen van een andere rom (ms42, Subaru-bestanden); `base` ontbrak | behandeld als `include`; ontbrekende basis geeft een duidelijke melding |
| RomRaider | assen worden per `type` ("X Axis"/"Y Axis") samengevoegd, niet per naam | merge-sleutel is nu het astype |
| RomRaider | meerdere roms met dezelfde `xmlid` maar andere `filesize` (512 kB en 32 kB) | eerste wint; `rom_id="0110AD@32kb"` kiest de andere; lijst toont de grootte |
| RomRaider | statische aslabels kunnen tekst zijn ("Low", namen van rijen) | as overgeslagen met melding "vaste aslabels zijn tekst" |
| A2L | `MATRIX_DIM 5` met 1 getal (de standaard staat 1 tot 3 toe); de lezer eiste 3 | 1 tot 3 getallen gelezen (vag-ecu-re: 43 naar 69 kaarten) |

## Conventies die door een echt bestand zijn bevestigd

- XDF: `XDFFORMAT/XDFHEADER/DEFAULTS(datasizeinbits, signed, lsbfirst, float)`, `XDFTABLE` met `XDFAXIS id=x|y|z`, `EMBEDDEDDATA` (`mmedaddress`, `mmedelementsizebits`, `mmedrowcount`, `mmedcolcount`, `mmedtypeflags`), `MATH equation` + `VAR`, `CATEGORY index/name` en `CATEGORYMEM category` (bestand: Ducati_M15_3.xdf; Base Fuel Map -> category 2 = "Fuel", Base Ignition Map -> 1 = "Spark": de verwijzing is 1-gebaseerd; `category="0"` in het MxT-bestand wordt als "geen" behandeld), `XDFCONSTANT` (BPL9), tekst `<units>`.
- XDF `mmedtypeflags="0x02"` komt voor bij 16-bit tabellen van little-endian ECU's (MxT Bosch M3.8.3 met `lsbfirst="1"`; superwofy). Dat past bij "bit 0x02 = LSB first", maar dit is een consistentie-waarneming, geen bewijs; andere bits blijven "overslaan".
- XDF cel-volgorde "rij voor rij" blijft ONGEVERIFIEERD (geen bestand met bekende celwaarden); de waarschuwing blijft staan.
- RomRaider/ECUFlash: `roms/rom/romid(xmlid, internalidaddress, internalidstring, ecuid, make, model, memmodel, filesize)`, `table` met `type` (3D/2D/1D/Switch/X Axis/Y Axis/Static ... Axis), `storagetype`, `endian`, `sizex`, `sizey`, `storageaddress`, kind-`scaling` met `units/expression/to_byte`. Bestanden: ms42.xml, aij_AE5K700V.xml. `endian="little"` voor de C167 (MS42).
- A2L: `ASAP2_VERSION`, `MOD_COMMON`, `COMPU_METHOD` (IDENTICAL, LINEAR, RAT_FUNC; de namen in het ASAM-voorbeeld ("RAT_FUNC_DIV_81_9175", "LINEAR_MUL_2") komen uit de lezer terug als `(1.0*X-0.0)/81.9175` en `2.0*X+0.0`), `RECORD_LAYOUT`, `CHARACTERISTIC` (VALUE, VAL_BLK, CURVE, MAP), `AXIS_DESCR`, ALIGNMENT, `NO_AXIS_PTS`, `BYTE_ORDER`.

## Nog niet gevonden of niet ondersteund (blijft overgeslagen of onbekend)

- XDF: kolom-voor-kolom opslag, `XDFFLAG` (bitvlaggen), assen met negatieve stride zonder labels. Niet-aaneengesloten stride blijft overgeslagen.
- RomRaider: ECUFlash-stijl assen die op naam (zonder `type`) aan een basisbestand hangen; die basis staat in een apart bestand dat niet wordt gelezen (file-includes). `swapxy`, `flipx`, `flipy`, `Switch` blijven overgeslagen. 2D-kaarten worden als 1 rij gelezen, ook als het bestand `sizey` gebruikt.
- A2L: SRC_ADDR_X, FLOAT64, TAB_INTP/TAB_VERB, BIT_MASK, INDEX_DECR, FIX_AXIS, meerdimensionale VAL_BLK, ASCII (de ASAM-demo bevat al deze).
- Geen enkel bestand bevatte een bekend ECU-beeld; celwaarden zijn dus alleen vergeleken met de eigen minimale fixtures, niet met een echte uitlezing.
