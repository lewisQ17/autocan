"""VIN (chassis number) decoding: manufacturer, country, model year, check digit. Pure function.

Sources:
- ISO 3779 (structure: WMI 1-3, VDS 4-9, VIS 10-17) and ISO 3780 (WMI assignment, country code ranges);
  49 CFR Part 565 (North American VIN: check digit at position 9, model year at position 10, position 7 rule).
- Check digit weights and transliteration: 49 CFR 565.15; example 1M8GDM9AXKP042788 (Wikipedia "Vehicle identification number").
- WMI list: public WMI lists (Wikipedia "Vehicle identification number", "World Manufacturer Identifier"); only
  well-established assignments are included. An unknown WMI gives the country and region but no manufacturer.
"""
from __future__ import annotations

import datetime as _dt
import re

from . import vin_models as _vin_models

_VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
_YEAR_CHARS = "ABCDEFGHJKLMNPRSTVWXY123456789"   # 30 characters: no I, O, Q, U, Z, 0
_TRANSLIT = {c: v for c, v in zip("ABCDEFGH", range(1, 9))}
_TRANSLIT.update({c: v for c, v in zip("JKLMN", range(1, 6))})
_TRANSLIT.update({"P": 7, "R": 9, "S": 2, "T": 3, "U": 4, "V": 5, "W": 6, "X": 7, "Y": 8, "Z": 9})
_WEIGHTS = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)

# --------------------------------------------------------------------------------------------------
# country by first two characters (ISO 3780 ranges). Ordered: specific ranges first.
_COUNTRY_RANGES: list[tuple[str, str, str]] = [
    # (first, last inclusive, country) on the 2-char prefix; compare as strings
    ("AA", "AH", "Zuid-Afrika"), ("AJ", "AN", "Ivoorkust"), ("BA", "BE", "Angola"), ("BF", "BK", "Kenia"),
    ("BL", "BR", "Tanzania"), ("CA", "CE", "Benin"), ("CF", "CK", "Madagaskar"), ("DA", "DE", "Tunesië"),
    ("EA", "EE", "Egypte"), ("FA", "FE", "Marokko"), ("GA", "GE", "Zambia"), ("HA", "HE", "Ethiopië"),
    ("JA", "J0", "Japan"), ("KA", "KE", "Sri Lanka"), ("KF", "KK", "Israël"), ("KL", "KR", "Zuid-Korea"),
    ("KS", "K0", "Kazachstan"), ("LA", "L0", "China"), ("MA", "ME", "India"), ("MF", "MK", "Indonesië"),
    ("ML", "MR", "Thailand"), ("MS", "MW", "Myanmar"), ("NL", "NR", "Turkije"), ("PA", "PE", "Filipijnen"),
    ("PF", "PG", "Singapore"), ("PL", "PR", "Maleisië"), ("RA", "RE", "Verenigde Arabische Emiraten"),
    ("RF", "RK", "Taiwan"), ("RL", "RR", "Vietnam"), ("RS", "RW", "Laos"),
    ("SA", "SM", "Verenigd Koninkrijk"), ("SN", "ST", "Duitsland (DDR)"), ("SU", "SZ", "Polen"), ("S1", "S4", "Letland"),
    ("TA", "TH", "Zwitserland"), ("TJ", "TP", "Tsjechië"), ("TR", "TV", "Hongarije"), ("TW", "T1", "Portugal"),
    ("UH", "UM", "Denemarken"), ("UN", "UT", "Ierland"), ("UU", "UZ", "Roemenië"),
    ("U5", "U7", "Slowakije"),
    ("VA", "VE", "Oostenrijk"), ("VF", "VR", "Frankrijk"), ("VS", "VW", "Spanje"), ("VX", "V2", "Servië"),
    ("V3", "V5", "Kroatië"), ("V6", "V0", "Estland"),
    ("WA", "W0", "Duitsland"),
    ("XA", "XE", "Bulgarije"), ("XF", "XK", "Griekenland"), ("XL", "XM", "Nederland"), ("XN", "XR", "Nederland"),
    ("XS", "XW", "Rusland (voormalig USSR)"), ("X3", "X0", "Rusland"),
    ("YA", "YE", "België"), ("YF", "YK", "Finland"), ("YS", "YW", "Zweden"), ("Y3", "Y5", "Wit-Rusland"), ("Y6", "Y0", "Oekraïne"),
    ("ZA", "ZR", "Italië"), ("ZX", "Z2", "Slovenië"), ("Z3", "Z5", "Litouwen"), ("Z6", "Z0", "Rusland"),
    ("1A", "10", "Verenigde Staten"), ("2A", "20", "Canada"), ("3A", "3W", "Mexico"), ("3X", "37", "Costa Rica"),
    ("4A", "40", "Verenigde Staten"), ("5A", "50", "Verenigde Staten"),
    ("6A", "6W", "Australië"), ("7A", "7E", "Nieuw-Zeeland"), ("7F", "70", "Verenigde Staten"),
    ("8A", "8E", "Argentinië"), ("8F", "8K", "Chili"), ("8L", "8R", "Ecuador"), ("8S", "8W", "Peru"), ("8X", "82", "Venezuela"),
    ("9A", "9E", "Brazilië"), ("9F", "9K", "Colombia"), ("9L", "9R", "Paraguay"), ("9S", "9W", "Uruguay"),
    ("93", "99", "Brazilië"),
]

_REGIONS = [("A", "H", "Afrika"), ("J", "R", "Azië"), ("S", "Z", "Europa"), ("1", "5", "Noord-Amerika"),
            ("6", "7", "Oceanië"), ("8", "9", "Zuid-Amerika")]


def _country(wmi: str) -> tuple[str | None, str | None]:
    """(country, region) from the first two characters."""
    p = wmi[:2]
    country = None
    for lo, hi, name in _COUNTRY_RANGES:
        if lo[0] == p[0] and _key(lo) <= _key(p) <= _key(hi):
            country = name
            break
    c0 = wmi[0]
    region = None
    for lo, hi, name in _REGIONS:
        if lo <= c0 <= hi:
            region = name
            break
    if c0 == "7" and country == "Verenigde Staten":
        region = "Noord-Amerika"
    return country, region


def _key(s: str) -> tuple[int, int]:
    """Sort key for ISO 3780 two character ranges: letters A-Z come before digits 1-9, 0 last."""
    def k(ch: str) -> int:
        if ch.isalpha():
            return ord(ch) - 64          # A=1 .. Z=26
        return 26 + (10 if ch == "0" else int(ch))
    return (k(s[0]), k(s[1]))


# --------------------------------------------------------------------------------------------------
# WMI -> make (manufacturer / brand). Only well-established assignments.
WMI: dict[str, str] = {
    # Italy
    "ZAR": "Alfa Romeo", "ZAS": "Alfa Romeo", "ZFA": "Fiat", "ZFB": "Fiat", "ZFC": "Fiat Professional", "ZFF": "Ferrari",
    "ZHW": "Lamborghini", "ZAM": "Maserati", "ZLA": "Lancia", "ZCF": "Iveco", "ZAP": "Piaggio / Vespa",
    "ZDM": "Ducati", "ZD4": "Aprilia", "ZGU": "Moto Guzzi", "ZDF": "Ferrari (Dino)", "ZAC": "Jeep (Fiat, Italië)",
    "ZA9": "Lamborghini / kleine reeks", "ZAA": "Autobianchi", "ZBN": "Benelli",
    # Germany
    "WVW": "Volkswagen", "WVG": "Volkswagen SUV", "WV1": "Volkswagen bedrijfswagens", "WV2": "Volkswagen bestelwagen / bus",
    "WV3": "Volkswagen vrachtwagen", "WAU": "Audi", "WA1": "Audi SUV", "WUA": "Audi Sport (quattro GmbH)",
    "WBA": "BMW", "WBS": "BMW M", "WBY": "BMW i", "WB1": "BMW Motorrad", "WB3": "BMW Motorrad", "WB4": "BMW Motorrad",
    "WDB": "Mercedes-Benz", "WDC": "Mercedes-Benz SUV", "WDD": "Mercedes-Benz", "WDF": "Mercedes-Benz bestelwagen",
    "W1K": "Mercedes-Benz", "W1N": "Mercedes-Benz SUV", "W1V": "Mercedes-Benz bestelwagen", "W1Y": "Mercedes-Benz bestelwagen",
    "WMX": "Mercedes-AMG", "WME": "smart", "WMW": "MINI", "WP0": "Porsche", "WP1": "Porsche SUV",
    "W0L": "Opel", "W0V": "Opel / Vauxhall", "W0S": "Opel (speciale voertuigen)", "WF0": "Ford (Duitsland)",
    "WMA": "MAN", "WJM": "Iveco Magirus", "WKK": "Kässbohrer", "WEB": "Evobus", "WSM": "Schmitz Cargobull",
    "WAP": "Alpina", "WDW": "Mercedes-Benz", "WCD": "Freightliner Mercedes", "WME_": "smart",
    # France
    "VF1": "Renault", "VF2": "Renault", "VF3": "Peugeot", "VF6": "Renault Trucks", "VF7": "Citroën", "VF8": "Matra",
    "VF9": "Bugatti", "VFA": "Alpine", "VR1": "DS Automobiles", "VR3": "Peugeot", "VR7": "Citroën / DS", "VNK": "Toyota (Frankrijk)",
    "VNV": "Nissan / Renault bestelwagen", "VXK": "Opel / Vauxhall (Stellantis)", "VXE": "Opel / Vauxhall (Stellantis)",
    "VX1": "Opel / Vauxhall bestelwagen (Stellantis)", "VG5": "Mitsubishi Trucks Frankrijk", "VWA": "Nissan",
    # Spain
    "VSS": "SEAT / CUPRA", "VWV": "Volkswagen (Spanje)", "VSX": "Opel (Spanje)", "VS6": "Ford (Spanje)", "VS7": "Citroën (Spanje)",
    "VSK": "Nissan (Spanje)", "VSA": "Mercedes-Benz (Spanje)", "VS9": "Carrocerías Ingar / Ibérica", "VSG": "Fiat / Stellantis (Spanje)",
    "VR8": "Peugeot",
    # UK
    "SAJ": "Jaguar", "SAL": "Land Rover", "SAR": "Rover", "SCA": "Rolls-Royce", "SCB": "Bentley", "SCC": "Lotus",
    "SCF": "Aston Martin", "SB1": "Toyota (Verenigd Koninkrijk)", "SHH": "Honda (Verenigd Koninkrijk)",
    "SHS": "Honda (Verenigd Koninkrijk)", "SJN": "Nissan (Verenigd Koninkrijk)", "SBM": "McLaren", "SMT": "Triumph",
    "SDB": "Peugeot (VK, Talbot)", "SED": "Vauxhall / Opel", "SEG": "Rover (MG)", "SFD": "Alexander Dennis", "SFZ": "Tesla Roadster",
    "SAT": "Triumph / Rover", "SAX": "Rover / MG", "SKF": "Vauxhall", "SUP": "FSO (Polen)", "SUL": "FSC (Polen)",
    "SMT_": "Triumph", "SAB": "Optare",
    # Czechia / Slovakia / Hungary / Poland / Romania / Eastern Europe
    "TMB": "Škoda", "TMA": "Hyundai (Tsjechië)", "TNE": "TPCA (Toyota / Peugeot / Citroën, Tsjechië)", "TMP": "Škoda (speciale uitvoeringen)",
    "TRU": "Audi (Hongarije)", "TSM": "Suzuki (Hongarije)", "TW1": "Volvo / Mazda (Portugal)", "TYA": "Mitsubishi Fuso (Portugal)",
    "U5Y": "Kia (Slowakije)", "U6Y": "Kia (Slowakije)", "UU1": "Dacia", "UU6": "Daewoo (Roemenië)", "UUA": "Dacia",
    "NLH": "Hyundai (Turkije)", "NM0": "Ford (Turkije, Otosan)", "NMT": "Toyota (Turkije)", "NM4": "Tofaş (Turkije)",
    "NMB": "Mercedes-Benz (Turkije)", "XTA": "Lada (AvtoVAZ)", "XTT": "UAZ", "X7L": "Renault (Rusland)", "XUF": "General Motors (Rusland)",
    "XW8": "Volkswagen (Rusland)", "XWE": "Kia (Rusland)", "XWB": "UZ-Daewoo", "Z8N": "Nissan (Rusland)", "Z94": "Hyundai (Rusland)",
    "VSE": "Suzuki (Spanje)", "XMC": "Mitsubishi (NedCar, Nederland)", "XL9": "Spyker", "XLR": "DAF Trucks", "XLB": "Volvo (Nederland)",
    "YV1": "Volvo", "YV4": "Volvo SUV", "YV2": "Volvo Trucks", "YV3": "Volvo bussen", "YS2": "Scania", "YS3": "Saab", "YSM": "Polestar",
    "YK1": "Saab", "YTN": "Saab", "VBK": "KTM", "VAG": "Steyr", "VNE": "Iveco (Frankrijk)", "YU7": "Husqvarna (motor)",
    "VF5": "Renault (speciaal)", "VFM": "Mercedes-Benz (Frankrijk)", "TMT": "Tatra",
    # Japan
    "JTD": "Toyota", "JTE": "Toyota SUV", "JTM": "Toyota SUV", "JTH": "Lexus", "JT2": "Toyota", "JT3": "Toyota", "JT4": "Toyota truck",
    "JTN": "Toyota", "JTK": "Scion", "JHM": "Honda", "JHL": "Honda SUV", "JH4": "Acura", "JH2": "Honda motorfiets",
    "JF1": "Subaru", "JF2": "Subaru", "JM1": "Mazda", "JMZ": "Mazda", "JM3": "Mazda SUV", "JN1": "Nissan", "JN8": "Nissan SUV",
    "JNK": "Infiniti", "JNR": "Infiniti", "JS1": "Suzuki motorfiets", "JS2": "Suzuki", "JS3": "Suzuki", "JSA": "Suzuki ATV",
    "JMB": "Mitsubishi", "JA3": "Mitsubishi", "JA4": "Mitsubishi SUV", "JAA": "Isuzu", "JAB": "Isuzu", "JAC": "Isuzu SUV",
    "JDA": "Daihatsu", "JKA": "Kawasaki motorfiets", "JYA": "Yamaha motorfiets", "JHF": "Honda motorfiets", "JLM": "Mitsubishi Fuso",
    "JHB": "Hino", "JHD": "Hino", "JMY": "Mitsubishi", "JNA": "Nissan Diesel",
    # Korea
    "KMH": "Hyundai", "KMF": "Hyundai bedrijfswagen", "KMC": "Hyundai bedrijfswagen", "KMJ": "Hyundai bus", "KNA": "Kia", "KND": "Kia SUV",
    "KNM": "Renault Samsung", "KNC": "Kia", "KNJ": "Kia", "KPT": "SsangYong", "KPA": "SsangYong pickup", "KL1": "Daewoo / GM Korea",
    "KLA": "Daewoo", "KLY": "Daewoo", "KLP": "Daewoo", "KM8": "Hyundai SUV", "KNH": "Kia", "KNAF": "Kia", "KPH": "Mitsubishi (Korea)",
    # China
    "LFV": "FAW-Volkswagen", "LSV": "SAIC-Volkswagen", "LVS": "Changan Ford", "LVV": "Chery", "LSG": "SAIC-GM", "LGB": "Dongfeng Nissan",
    "LDC": "Dongfeng Peugeot-Citroën", "LHG": "GAC Honda", "LJD": "Dongfeng Yueda Kia", "LBV": "BMW Brilliance", "LE4": "Beijing Benz",
    "LGW": "Great Wall", "LB3": "Geely", "LZW": "SAIC-GM-Wuling", "LJ1": "JAC", "LC0": "BYD", "LRW": "Tesla (Shanghai)",
    "LSJ": "SAIC MG", "LVG": "GAC Toyota", "LFP": "FAW Car", "LRB": "SAIC-GM Buick", "L6T": "Geely", "LVR": "Changan Mazda",
    "LGX": "BYD Auto", "LNB": "BAIC", "LUC": "Honda (China)", "LMG": "GAC", "LPS": "Polestar", "LWV": "GAC Fiat",
    # India / SE Asia / Others
    "MA1": "Mahindra", "MA3": "Suzuki (Maruti)", "MAJ": "Ford India", "MAT": "Tata", "MBJ": "Toyota India", "MBH": "Suzuki India",
    "MBL": "Hero", "MC2": "Eicher", "MDH": "Nissan India", "MD2": "Bajaj", "ME4": "Honda India", "MEE": "Renault India",
    "MHF": "Toyota Indonesië", "MHR": "Honda Indonesië", "MMB": "Mitsubishi Thailand", "MNB": "Ford Thailand",
    "MRH": "Honda Thailand", "MR0": "Toyota Thailand", "MPA": "Isuzu Thailand", "MMM": "Chevrolet Thailand",
    "MA6": "GM India", "MAK": "Honda India", "MAL": "Hyundai India", "MALA": "Hyundai India", "MBK": "Skoda India",
    "PE1": "Ford Filipijnen", "PN1": "Toyota Filipijnen", "RFB": "Kymco", "RF3": "Aeolus", "PL1": "Proton", "PMN": "Perodua",
    # North America
    "1FA": "Ford", "1FB": "Ford (bus)", "1FC": "Ford", "1FD": "Ford bestelwagen", "1FM": "Ford SUV", "1FT": "Ford truck",
    "1G1": "Chevrolet", "1G2": "Pontiac", "1G3": "Oldsmobile", "1G4": "Buick", "1G6": "Cadillac", "1GC": "Chevrolet truck",
    "1GT": "GMC truck", "1GB": "Chevrolet bedrijfswagen", "1GD": "GMC bedrijfswagen", "1GK": "GMC SUV", "1GN": "Chevrolet SUV",
    "1GY": "Cadillac SUV", "1HD": "Harley-Davidson", "1J4": "Jeep", "1C4": "Chrysler / Jeep / Dodge", "1C3": "Chrysler",
    "1C6": "Ram truck", "1B3": "Dodge", "1D7": "Dodge truck", "1LN": "Lincoln", "1ME": "Mercury", "1N4": "Nissan",
    "1N6": "Nissan truck", "1VW": "Volkswagen (VS)", "1YV": "Mazda (VS)", "1M8": "Motor Coach Industries", "1M1": "Mack Trucks",
    "1XK": "Kenworth", "1XP": "Peterbilt", "1NX": "Toyota (NUMMI)", "1ZV": "Ford (Flat Rock)", "1YM": "Mazda",
    "2C3": "Chrysler (Canada)", "2C4": "Chrysler (Canada)", "2FA": "Ford (Canada)", "2FM": "Ford (Canada)", "2FT": "Ford truck (Canada)",
    "2G1": "Chevrolet (Canada)", "2G2": "Pontiac (Canada)", "2GC": "Chevrolet truck (Canada)", "2HG": "Honda (Canada)",
    "2HK": "Honda (Canada)", "2HM": "Hyundai (Canada)", "2T1": "Toyota (Canada)", "2T2": "Lexus (Canada)", "2T3": "Toyota SUV (Canada)",
    "2A4": "Chrysler (Canada)", "2B3": "Dodge (Canada)", "2M": "Mercury (Canada)", "2P3": "Plymouth (Canada)", "2WK": "Western Star",
    "3FA": "Ford (Mexico)", "3FE": "Ford (Mexico)", "3G1": "Chevrolet (Mexico)", "3GN": "Chevrolet SUV (Mexico)", "3GT": "GMC (Mexico)",
    "3HG": "Honda (Mexico)", "3VW": "Volkswagen (Mexico)", "3VV": "Volkswagen SUV (Mexico)", "3N1": "Nissan (Mexico)",
    "3C4": "Chrysler (Mexico)", "3KP": "Kia (Mexico)", "3MZ": "Mazda (Mexico)", "3TM": "Toyota (Mexico)", "3LN": "Lincoln (Mexico)",
    "3CZ": "Honda SUV (Mexico)", "3D7": "Dodge / Ram (Mexico)", "3N6": "Nissan truck (Mexico)",
    "4F2": "Mazda (VS)", "4F4": "Mazda truck (VS)", "4JG": "Mercedes-Benz SUV (VS)", "4S3": "Subaru (VS)", "4S4": "Subaru (VS)",
    "4T1": "Toyota (VS)", "4T3": "Toyota SUV (VS)", "4US": "BMW (VS)", "4V4": "Volvo Trucks (VS)", "4X4": "Forest River",
    "5FN": "Honda SUV (VS)", "5J6": "Honda SUV (VS)", "5L1": "Lincoln (VS)", "5LM": "Lincoln SUV (VS)", "5N1": "Nissan SUV (VS)",
    "5NP": "Hyundai (VS)", "5NM": "Hyundai SUV (VS)", "5TD": "Toyota SUV (VS)", "5UX": "BMW SUV (VS)", "5XY": "Kia (VS)",
    "5XX": "Kia (VS)", "5YJ": "Tesla (Fremont)", "7SA": "Tesla (Fremont)", "7G2": "Tesla", "5YM": "BMW M (VS)", "5UM": "BMW M (VS)",
    "5GA": "Buick SUV (VS)", "5GR": "Hummer", "5GZ": "Saturn SUV", "5KB": "Honda (Alabama)", "5J8": "Acura (VS)", "5FP": "Honda pickup (VS)",
    "5NT": "Hyundai pickup (VS)", "5TF": "Toyota truck (VS)", "5TE": "Toyota truck (VS)", "5TB": "Toyota truck (VS)",
    "55S": "Mercedes-Benz (VS)", "56K": "Indian Motorcycle", "1HG": "Honda (VS)", "1G0": "Opel (GM)",
    "19U": "Acura (VS)", "19X": "Honda (VS)", "1GM": "Pontiac SUV", "1GG": "Isuzu (GM)", "1GA": "Chevrolet bus", "1G8": "Saturn",
    "1G9": "General Motors (diversen)", "1GJ": "GMC bus", "1FU": "Freightliner", "1FV": "Freightliner", "1GH": "Oldsmobile SUV",
    "1HT": "International truck", "1J8": "Jeep", "1P3": "Plymouth", "1B7": "Dodge truck", "1D3": "Dodge truck",
    # Australia / New Zealand / South America
    "6G1": "Holden (GM Australië)", "6G2": "Pontiac (Australië)", "6H8": "Holden", "6FP": "Ford (Australië)", "6T1": "Toyota (Australië)",
    "6MM": "Mitsubishi (Australië)", "6U9": "Privé-importeur Australië", "7A5": "Nieuw-Zeeland (diversen)",
    "9BW": "Volkswagen (Brazilië)", "9BD": "Fiat (Brazilië)", "9BG": "Chevrolet (Brazilië)", "9BF": "Ford (Brazilië)",
    "93Y": "Renault (Brazilië)", "9BR": "Toyota (Brazilië)", "93H": "Honda (Brazilië)", "8AP": "Fiat (Argentinië)",
    "8AD": "Peugeot (Argentinië)", "8A1": "Renault (Argentinië)", "9BM": "Mercedes-Benz (Brazilië)", "93R": "Mercedes-Benz (Brazilië)",
    "93U": "Audi (Brazilië)", "9BH": "Hyundai (Brazilië)", "98M": "Mitsubishi Brazilië", "94D": "Nissan (Brazilië)",
    "AAV": "Volkswagen (Zuid-Afrika)", "AHT": "Toyota (Zuid-Afrika)", "ADD": "Hyundai (Zuid-Afrika)", "AFA": "Ford (Zuid-Afrika)",
    "NAA": "Iran Khodro / Oezbekistan (diversen)", "NAS": "Daewoo Oezbekistan",
    "XP7": "Tesla (Berlijn)", "7SA_": "Tesla", "PL8": "Chery / Proton",
}
# drop placeholder keys (length != 3) and a few assignments we are not sure about
for _k in ("VWA", "VG5", "VR8", "VX1", "VSE", "VSG", "VS9", "SDB", "SEG", "SAX", "SAT", "SKF", "SED", "SAB", "SFD", "XWB",
           "XWE", "MA6", "MAK", "MAL", "MBK", "PE1", "PN1", "RF3", "RFB", "PL8", "NAA", "NAS", "KPH", "KNJ", "98M", "94D",
           "VF5", "VFM", "TMP", "WDW", "WCD", "VNE", "YU7", "TMT", "TYA", "TW1", "1G0", "7G2"):
    WMI.pop(_k, None)
WMI = {k: v for k, v in WMI.items() if len(k) == 3 and k.isalnum()}


def _make(wmi: str) -> str | None:
    if wmi in WMI:
        return WMI[wmi]
    return None


# --------------------------------------------------------------------------------------------------
def check_digit(vin: str) -> str:
    """Expected check character (position 9) per 49 CFR 565: '0'-'9' or 'X'."""
    vin = vin.upper()
    total = 0
    for ch, w in zip(vin, _WEIGHTS):
        val = int(ch) if ch.isdigit() else _TRANSLIT[ch]
        total += val * w
    r = total % 11
    return "X" if r == 10 else str(r)


def _model_years(ch: str, pos7: str, north_america: bool) -> tuple[int | None, list[int]]:
    """(best guess, candidates). Model year character cycles every 30 years (1980-2009 / 2010-2039)."""
    i = _YEAR_CHARS.find(ch)
    if i < 0:
        return None, []
    cands = [1980 + i, 2010 + i]
    if north_america:
        # 49 CFR 565.15: position 7 is alphabetic for 2010 and later, numeric before (cars, MPVs, light trucks)
        year = cands[1] if pos7.isalpha() else cands[0]
        return year, cands
    # elsewhere there is no such rule: pick the newest candidate that is not in the future
    limit = _dt.date.today().year + 1
    year = cands[1] if cands[1] <= limit else cands[0]
    return year, cands


def decode(vin: str) -> dict:
    """Decode a VIN. Never raises. Keys: vin, valid_format, wmi, manufacturer, country, region, model_year,
    model_year_candidates, plant_code, plant, serial, vds, check_digit_ok (True/False/None), check_digit_expected,
    check_digit_mandatory, notes_nl (list of short Dutch remarks), model / model_basis / model_sources / model_confidence (only when a source backs the
    model, see kb/vin_models.py; otherwise None) and model_candidates (the models a shared code could be; then model is None)."""
    raw = vin
    vin = re.sub(r"[\s\-]", "", (vin or "")).upper()
    notes: list[str] = []
    out: dict = {"vin": vin, "valid_format": False, "wmi": vin[:3], "manufacturer": None, "country": None, "region": None,
                 "model_year": None, "model_year_candidates": [], "plant_code": None, "plant": None, "serial": None,
                 "vds": None, "check_digit_ok": None, "check_digit_expected": None, "check_digit_mandatory": False,
                 "model": None, "model_basis": None, "model_sources": [], "model_candidates": [], "model_confidence": None,
                 "notes_nl": notes}
    if len(vin) != 17:
        notes.append(f"Een chassisnummer heeft 17 tekens; dit heeft er {len(vin)}.")
        if len(vin) >= 3:
            out["country"], out["region"] = _country(vin)
        return out
    if not _VIN_RE.match(vin):
        bad = sorted(set(c for c in vin if c in "IOQ" or not c.isalnum()))
        notes.append("Ongeldige tekens in het chassisnummer: " + ", ".join(bad or ["?"]) +
                     " (de letters I, O en Q komen niet voor).")
        out["country"], out["region"] = _country(vin)
        return out
    out["valid_format"] = True
    wmi = vin[:3]
    country, region = _country(wmi)
    make = _make(wmi)
    out.update(wmi=wmi, country=country, region=region, manufacturer=make, vds=vin[3:9], plant_code=vin[10],
               serial=vin[11:])
    if make is None:
        notes.append("Fabrikant onbekend in onze lijst" + (f" (land: {country})." if country else "."))
    if wmi[2] == "9":
        notes.append("Derde teken 9: kleine fabrikant; de fabrikant staat ook in de tekens 12-14.")
    # North American rules (position 7 for the year, a mandatory check digit) also hold for the US 7F-70 range. Not for a car built
    # there for Europe: those carry ZZZ in positions 4-6 and no check digit.
    north_america = (vin[0] in "12345" or country == "Verenigde Staten") and vin[3:6] != "ZZZ" and vin[8] in "0123456789X"
    year, cands = _model_years(vin[9], vin[6], north_america)
    out["model_year"], out["model_year_candidates"] = year, cands
    if year is not None and cands:
        if north_america:
            notes.append(f"Modeljaar {year} volgens positie 10 en de regel voor positie 7 (VS/Canada/Mexico).")
        else:
            notes.append(f"Modeljaar {year} afgeleid van teken 10 (kan ook {cands[0] if year != cands[0] else cands[1]} zijn; "
                         "bij Europese merken wordt dit teken niet altijd als modeljaar gebruikt).")
    elif vin[9] in "UZ0":
        notes.append("Teken 10 is geen modeljaar-teken (U, Z en 0 worden daarvoor niet gebruikt).")
    out["plant"] = (_vin_models.giorgio_details(vin) or {}).get("plant_nl")
    vm = _vin_models.model_from_vin(vin)
    if vm is not None:
        out["model"], out["model_basis"], out["model_sources"] = vm["model"], vm["basis"], vm["sources"]
        out["model_candidates"], out["model_confidence"] = vm["candidates"], vm["confidence"]
        notes.append(vm["note_nl"])
    notes.append(f"Fabriekscode (teken 11): {vin[10]}; de betekenis verschilt per merk.")
    exp = check_digit(vin)
    out["check_digit_expected"] = exp
    out["check_digit_mandatory"] = north_america
    if exp == vin[8]:
        out["check_digit_ok"] = True
    elif north_america:
        out["check_digit_ok"] = False
        notes.append(f"Controlecijfer klopt niet (verwacht {exp}, gevonden {vin[8]}): mogelijk een typfout.")
    else:
        out["check_digit_ok"] = None
        notes.append("Controlecijfer niet bevestigd: buiten Noord-Amerika is het controlecijfer niet verplicht en "
                     "gebruiken veel Europese merken het niet. Dit wil niet zeggen dat het nummer fout is.")
    if raw and raw.strip().upper() != vin:
        notes.append("Spaties en streepjes zijn weggelaten.")
    return out
