# Giulia en Stelvio: wat openbaar bekend is (ronde van 2026-12-31 en 2027-01-01)

Negen zoekrondes over openbare bronnen, daarna een tweede controle van ongeveer 290 gegevens tegen de bron. Wat fout of niet na te gaan bleek, staat
onder "Niet overgenomen". Niets hiervan is door AutoCAN op een echte auto geprobeerd; waar met opnames van een echte auto vergeleken is, staat dat
erbij.

## Instellingen van de auto (proxi)
Bytes tellen vanaf 1: in drie volledige uitlezingen van echte auto's (2019 en twee nieuwere, waaronder een uit 2024) staat de vaste tekst OUTPUT-SIT
op byte 12 tot 21. Byte 1 tot 11 is een nummer, 22 tot 25 een datum. De lijst staat in `autocan/functions/recipes/alfa_romeo.json` onder
`byte_readings`: alleen om een uitlezing uit te leggen, er kan niets mee geschreven worden.

| Byte | Bits | Wat | Zekerheid | Bron |
|---|---|---|---|---|
| 31 | 6 | Losse versterker van de fabriek | een bron | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 39 | 6 | Versterkt motorgeluid in de auto | een bron | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 58 | 0 | Start-stop | onbevestigd | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 |
| 59 | 2 | Koplampsproeiers | meerdere bronnen | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 59 | 7 | Mistlamp als bochtverlichting | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 |
| 63 | 0,1,2,3 | Type accu | een bron | https://giuliatech.com/t/multiecuscan-mes-settings-for-alfa-romeo-giulia-stelvio-popular-tweaks-list/80 |
| 63 | 7 | Openen zonder sleutel in de hand | meerdere bronnen | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 74 | 3 | Stoel schuift naar achter bij het uitstappen | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-11 |
| 78 | 0,1 | Standen van de luchtverdeling | een bron | https://forum.alfaholicy.org/en/threads/those-late-night-fun-with-proxi.174132/ |
| 87 | 6,7 | Remmen, eerste deel | onbevestigd | https://giuliatech.com/t/giulia-2-0-to-quadrifoglio-brake-upgrade-steel-rotors-parts-rear-calipers-proxi-alignment/225 |
| 90 | alle | Uitvoering van de auto | meerdere bronnen | https://www.giuliaforums.com/threads/vehicle-family-configuration-proxi-settings-lsd-etc.64086/ |
| 107 | alle | Land | meerdere bronnen | https://forum.alfaholicy.org/en/threads/automatic-headlights-in-the-rain.166807/page-3 |
| 115 | 3 | Wifi in het multimediascherm | meerdere bronnen | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 118 | 4 | Parkeersensoren | meerdere bronnen | https://forum.alfaholicy.org/en/threads/connecting-the-front-parking-sensors.179196/ |
| 126 | 7 | Paniekknop op de sleutel | meerdere bronnen | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 129 | 0,1,2,3 | Remmen, tweede deel | onbevestigd | https://giuliatech.com/t/giulia-2-0-to-quadrifoglio-brake-upgrade-steel-rotors-parts-rear-calipers-proxi-alignment/225 |
| 132 | 0 | Menu voor openen zonder sleutel | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 132 | 1 | Menu voor ontgrendelen op afstand | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 156 | 4 | Schakelpaddles | meerdere bronnen | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 157 | 0 | CarPlay en Android Auto, eerste deel | meerdere bronnen | https://giuliatech.com/t/help-on-android-auto-enabling/147 |
| 161 | 0,1 | CarPlay en Android Auto, tweede deel | meerdere bronnen | https://giuliatech.com/t/help-on-android-auto-enabling/147 |
| 163 | 3,4 | Pagina met turbodruk en koppel | onbevestigd | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-4 |
| 166 | 0,1 | Waarschuwing bij vermoeidheid | een bron | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 166 | 4,5 | Rijstrookhulp | meerdere bronnen | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 167 | 2 | Koplampen aan met de ruitenwissers | een bron | https://forum.alfaholicy.org/en/threads/automatic-headlights-in-the-rain.166807/page-3 |
| 173 | 0 | Dodehoekbewaking | meerdere bronnen | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 217 | 3 | Piep bij verkeersborden | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 |

Byte 156 (schakelpaddles) kan AutoCAN nu ook zelf zetten, met back-up en afstemmen: vier bronnen noemen dezelfde bit.

Zoeken: een bestand over andere auto's van dezelfde groep (https://github.com/prototux/PSA-RE, Apache-2.0) noemt plaats 2023 in de
carrosseriecomputer voor een blok met dezelfde kop. Voor de Giulia is dat niet bewezen. AutoCAN kijkt daar eerst en beoordeelt wat er staat zoals
elke andere plaats.
