"""What the Security Gateway of these cars stops, and what European law says about it (read on 2027-01-01, annex of regulation (EU) 2026/699)."""
LAW = "https://eur-lex.europa.eu/eli/reg_del/2026/699/oj/eng"
TEXTS = {
    "title_nl": "De beveiligde poort (Security Gateway)",
    "lines_nl": [
        "Auto's van ongeveer 2018 en later hebben zo'n poort tussen de diagnosestekker en de computers. Lezen gaat gewoon. Wijzigen laat hij alleen toe na aanmelding bij de fabrikant.",
        "AutoCAN kan zich niet aanmelden en gaat er ook niet omheen. Een garage met een aangemeld toestel kan het wel.",
        "Volgens de Europese regels moeten foutcodes lezen, het chassisnummer lezen en gewone foutcodes wissen zonder aanmelding kunnen. Voor wijzigingen mag de fabrikant wel vragen wie je bent.",
        "De einddata daarvoor, van december 2026 tot juni 2028, gelden voor types die na 1 september 2020 zijn goedgekeurd. De Giulia en de Stelvio zijn ouder, dus voor die auto's gelden ze waarschijnlijk niet.",
    ],
    "source": {"name": "Verordening (EU) 2026/699", "url": LAW},
}
