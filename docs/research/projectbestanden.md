# Projectbestanden inlezen (`.ols` en `.kp`)

Stand 2026-12-31. Een `.kp` is een pakket met beschrijvingen van tabellen ("op deze plaats staat de laaddruk, 16 bij 12, in bar"). Een `.ols` is
een heel project: dezelfde beschrijvingen, plus elke versie van het geheugenbeeld. AutoCAN leest beide (`autocan/tune/defs/project.py`) en maakt
er gewone beelden en een gewone definitie van. Schrijven doet AutoCAN niet.

## Bronnen
| Bron | Licentie | Wat gebruikt |
|---|---|---|
| https://github.com/nyetlabs/xdfkit (`docs/kp-format.md`, 343ec13) | LGPL-3.0-or-later | beschrijving van de velden |
| https://github.com/jinglinsen/ols-parser (c77616e) | 0BSD | welke velden vanaf welke versie bestaan, de merktekens in een project |

De code is zelf geschreven. De voorbeeldbestanden hieronder zitten niet in AutoCAN: de makers van de kaarten en de computers gaven daar geen toestemming voor.

## Nagekeken op openbare bestanden
| Proef | Uitkomst |
|---|---|
| 17 pakketten (versie 113, 116 en 292) tegen de lijst die een ander programma ervan maakte | 32.307 van 32.307 tabellen: plaats, grootte en breedte gelijk |
| Aantal gevonden tabellen tegen het aantal dat het pakket zelf opgeeft (113 tot 597) | overal gelijk |
| 2 projecten (versie 597) tegen hun eigen pakket | 164 van 164 en 157 van 157 tabellen, veld voor veld gelijk |
| Dezelfde projecten tegen de losse beelden (`.bin`) | alle beelden byte voor byte gelijk |
| Dezelfde projecten tegen de losse definitie (`.xdf`) | elke tabel die in beide staat: plaats, grootte en breedte gelijk (123 en 115) |
| "Omgekeerde" tabellen, in het echte geheugen bekeken | staan gewoon rij na rij; omgekeerd is alleen de weergave |

## Wat AutoCAN weigert
- Een pakket waarin niet precies het opgegeven aantal tabellen gevonden wordt.
- Versie 800 en hoger: andere indeling, en geen openbaar voorbeeld met een bruikbare licentie om het na te kijken.
- Een project waarin het geheugen in stukken staat (merkteken `FADECAFE`): om dezelfde reden.
- Losse tabellen met een omgekeerde formule, een verschilweergave of een plaats buiten het beeld. Die worden bij naam genoemd.

Uitweg in al die gevallen: bewaar de tabellen als CSV, JSON of XDF en het beeld als BIN.
