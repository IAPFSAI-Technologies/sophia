"""Turn amounts, dates, periods and property IDs into spoken words.

This happens in code, never in the language model, so an amount is always the
one in the record. Languages: kn (Kannada), hi (Hindi), en (Indian English).
"""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

KN_ONES = "ಸೊನ್ನೆ ಒಂದು ಎರಡು ಮೂರು ನಾಲ್ಕು ಐದು ಆರು ಏಳು ಎಂಟು ಒಂಬತ್ತು ಹತ್ತು ಹನ್ನೊಂದು ಹನ್ನೆರಡು ಹದಿಮೂರು ಹದಿನಾಲ್ಕು ಹದಿನೈದು ಹದಿನಾರು ಹದಿನೇಳು ಹದಿನೆಂಟು ಹತ್ತೊಂಬತ್ತು".split()
KN_TENS = {2: "ಇಪ್ಪತ್ತ", 3: "ಮೂವತ್ತ", 4: "ನಲವತ್ತ", 5: "ಐವತ್ತ", 6: "ಅರವತ್ತ", 7: "ಎಪ್ಪತ್ತ", 8: "ಎಂಬತ್ತ", 9: "ತೊಂಬತ್ತ"}
KN_JOIN = {0: "ು", 1: "ೊಂದು", 2: "ೆರಡು", 3: "ಮೂರು", 4: "ನಾಲ್ಕು", 5: "ೈದು", 6: "ಾರು", 7: "ೇಳು", 8: "ೆಂಟು", 9: "ೊಂಬತ್ತು"}
KN_HUNDREDS = [None, "ನೂರು", "ಇನ್ನೂರು", "ಮುನ್ನೂರು", "ನಾನೂರು", "ಐನೂರು", "ಆರುನೂರು", "ಏಳುನೂರು", "ಎಂಟುನೂರು", "ಒಂಬೈನೂರು"]
HI = (
    "शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस "
    "बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस "
    "पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस "
    "सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ "
    "इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर "
    "पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी "
    "अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे"
).split()
EN_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
EN_TENS = [None, None, "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
EN_ORDINAL = {
    1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth",
    9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth",
    15: "fifteenth", 16: "sixteenth", 17: "seventeenth", 18: "eighteenth", 19: "nineteenth",
    20: "twentieth", 30: "thirtieth",
}
MONTHS = {
    "kn": "ಜನವರಿ ಫೆಬ್ರವರಿ ಮಾರ್ಚ್ ಏಪ್ರಿಲ್ ಮೇ ಜೂನ್ ಜುಲೈ ಆಗಸ್ಟ್ ಸೆಪ್ಟೆಂಬರ್ ಅಕ್ಟೋಬರ್ ನವೆಂಬರ್ ಡಿಸೆಂಬರ್".split(),
    "hi": "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split(),
    "en": "January February March April May June July August September October November December".split(),
}
LETTERS = {
    "kn": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "ಎ ಬಿ ಸಿ ಡಿ ಇ ಎಫ್ ಜಿ ಎಚ್ ಐ ಜೆ ಕೆ ಎಲ್ ಎಂ ಎನ್ ಒ ಪಿ ಕ್ಯೂ ಆರ್ ಎಸ್ ಟಿ ಯು ವಿ ಡಬ್ಲ್ಯೂ ಎಕ್ಸ್ ವೈ ಝೆಡ್".split())),
    "hi": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "ए बी सी डी ई एफ़ जी एच आई जे के एल एम एन ओ पी क्यू आर एस टी यू वी डब्ल्यू एक्स वाई ज़ेड".split())),
    "en": {c: c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
}
SCALES = {"kn": ("ಕೋಟಿ", "ಲಕ್ಷ", "ಸಾವಿರ"), "hi": ("करोड़", "लाख", "हज़ार"), "en": ("crore", "lakh", "thousand")}


def _below_hundred(n: int, lang: str) -> str:
    if lang == "hi":
        return HI[n]
    if n < 20:
        return (KN_ONES if lang == "kn" else EN_ONES)[n]
    tens, ones = divmod(n, 10)
    if lang == "kn":
        return KN_TENS[tens] + KN_JOIN[ones]
    return EN_TENS[tens] + (f"-{EN_ONES[ones]}" if ones else "")


def _below_thousand(n: int, lang: str) -> str:
    hundreds, rest = divmod(n, 100)
    if not hundreds:
        return _below_hundred(rest, lang)
    if lang == "kn":
        word = KN_HUNDREDS[hundreds]
        return f"{word[:-1]} {_below_hundred(rest, lang)}" if rest else word
    if lang == "hi":
        return f"{HI[hundreds]} सौ" + (f" {HI[rest]}" if rest else "")
    return f"{EN_ONES[hundreds]} hundred" + (f" and {_below_hundred(rest, lang)}" if rest else "")


def number(n: int, lang: str) -> str:
    """Whole number in words, Indian system (lakh, crore)."""
    n = int(n)
    if n < 0:
        raise ValueError("negative numbers are never spoken")
    crore, rest = divmod(n, 10_000_000)
    lakh, rest = divmod(rest, 100_000)
    thousand, rest = divmod(rest, 1000)
    parts: list[str] = []
    for value, scale in zip((crore, lakh, thousand), SCALES[lang]):
        if value:
            parts.append(f"{number(value, lang) if value > 999 else _below_thousand(value, lang)} {scale}")
    if rest or not parts:
        parts.append(_below_thousand(rest, lang))
    if lang == "kn":
        # ಸಾವಿರ / ಲಕ್ಷ take the genitive -ದ when something follows them.
        parts = [p + "ದ" if i < len(parts) - 1 and p.endswith(("ಸಾವಿರ", "ಲಕ್ಷ")) else p for i, p in enumerate(parts)]
    return " ".join(parts)


def rupees(amount: Decimal | int | str, lang: str) -> str:
    amount = Decimal(str(amount)).quantize(Decimal("0.01"))
    whole, paise = int(amount), int((amount % 1) * 100)
    unit = {"kn": "ರೂಪಾಯಿ", "hi": "रुपये", "en": "rupees"}[lang]
    text = f"{number(whole, lang)} {unit}"
    if paise:
        small = {"kn": "ಪೈಸೆ", "hi": "पैसे", "en": "paise"}[lang]
        joiner = {"kn": " ", "hi": " ", "en": " and "}[lang]
        text += f"{joiner}{number(paise, lang)} {small}"
    return text


def spoken_date(value: date, lang: str) -> str:
    month = MONTHS[lang][value.month - 1]
    if lang == "kn":
        # ಹದಿನೈದು -> ಹದಿನೈದನೇ
        return f"{month} {_below_hundred(value.day, 'kn').removesuffix('ು')}ನೇ ತಾರೀಖು"
    if lang == "hi":
        return f"{HI[value.day]} {month}"
    day = EN_ORDINAL.get(value.day) or f"{EN_TENS[value.day // 10]}-{EN_ORDINAL[value.day % 10]}"
    return f"the {day} of {month}"


def spoken_time(hour: int, minute: int, lang: str) -> str:
    h12 = hour % 12 or 12
    slot = 0 if hour < 12 else 1 if hour < 16 else 2
    part = {
        "kn": ("ಬೆಳಿಗ್ಗೆ", "ಮಧ್ಯಾಹ್ನ", "ಸಂಜೆ"), "hi": ("सुबह", "दोपहर", "शाम"),
        "en": ("in the morning", "in the afternoon", "in the evening"),
    }[lang][slot]
    minutes = f" {number(minute, lang)}" if minute else ""
    if lang == "kn":
        return f"{part} {number(h12, 'kn')}{minutes} ಗಂಟೆ"
    if lang == "hi":
        return f"{part} {number(h12, 'hi')} बजे" + (f" {number(minute, 'hi')} मिनट" if minute else "")
    return f"{number(h12, 'en')}{minutes} {part}"


def _year(year: int, lang: str) -> str:
    if lang == "en" and 2010 <= year < 2100:
        return f"twenty {_below_hundred(year % 100, 'en')}"
    return number(year, lang)


def period(text: str, lang: str) -> str:
    """'2026-27' -> 'twenty twenty-six twenty-seven'. Unknown shapes: digits become words."""
    match = re.fullmatch(r"\s*(20\d\d)\s*[-/]\s*(?:20)?(\d\d)\s*", text)
    if match:
        return f"{_year(int(match[1]), lang)} {_below_hundred(int(match[2]), lang)}"
    return re.sub(r"\d+", lambda m: number(int(m[0]), lang), text)


def property_id(value: str, lang: str) -> str:
    """Read an ID character by character, with a short pause at each separator."""
    groups = []
    for group in re.split(r"[^A-Za-z0-9]+", value):
        if group:
            groups.append(" ".join(_below_hundred(int(c), lang) if c.isdigit() else LETTERS[lang][c.upper()] for c in group))
    return ", ".join(groups)


@lru_cache
def pronunciations() -> dict[str, dict[str, str]]:
    path = Path(__file__).resolve().parent.parent.parent / "data" / "pronunciations.json"
    if not path.exists():
        return {}
    return {k.lower(): v for k, v in json.loads(path.read_text("utf-8")).items()}


def name(value: str, lang: str) -> str:
    """Owner, ward and Corporation names in native script when the list knows them."""
    if lang == "en":
        return value
    table = pronunciations()
    if (whole := table.get(value.strip().lower())) and lang in whole:
        return whole[lang]
    return " ".join(table.get(w.lower().strip("."), {}).get(lang, w) for w in value.split())
