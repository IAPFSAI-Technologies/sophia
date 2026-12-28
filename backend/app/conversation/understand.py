"""Fast, local understanding of short replies: language, dates and clear intents.

Runs before the language model. A plain "haudu" is answered with no model call
(faster and free), and the safety-critical cases ("don't call me again") never
depend on a model. It is also the fallback when the model is slow or down.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.conversation import spoken

KN_SCRIPT, HI_SCRIPT = re.compile(r"[\u0C80-\u0CFF]"), re.compile(r"[\u0900-\u097F]")
LATIN_WORD = re.compile(r"[A-Za-z']+")

KN_ROMAN = set(
    "haudu howdu hauda illa aythu aytu ayithu sari beda bekilla gottilla gothilla gottu kodtini kodthini kattini kattuttini "
    "kattide kattidini kattidivi madtini maadtini namma nanna nimma naanu nanu nale naale naalidu ivattu eega illi alla allappa "
    "yaake yenu enu yavaga yaava hana dudd duddu mundina vaara tingalu heli maadi madi matte mathe barutte aagalla agalla "
    "aagutte mane maarbittidini maaridini yaaru neevu kannada kannadadalli alli guru swamy saar beku".split())
HI_ROMAN = set(
    "haan han haanji nahi nahin nai kal parso agle agla hafte mahine paisa paise nahi hai hain mera meri mere aap kya kyu kyun "
    "kaun kab kaise bol raha rahi hoon hun kar karo karunga karungi dunga dungi diya chuka chuki bhar bharunga bharungi theek thik accha "
    "acha abhi baad mein main mujhe mat phone bech ghar galat hindi matlab tak ko ho gaya".split())
FILLER = {"ok", "okay", "yes", "no", "hello", "hi", "hm", "hmm", "yeah", "yep", "sir", "madam", "thanks", "sure", "ji", "ah", "um", "bye"}


def asks_for_language(text: str) -> str | None:
    """The language the owner asked for in words ("in Hindi please")."""
    lowered = text.lower()
    if re.search(r"\b(kannadadalli|in kannada|kannada\s+(maat|mat|bar))|ಕನ್ನಡದಲ್ಲಿ|कन्नड़ में", lowered):
        return "kn"
    if re.search(r"\b(hindi\s+(me|mein|main|please)|in hindi)\b|हिंदी में|हिन्दी में|ಹಿಂದಿಯಲ್ಲಿ", lowered):
        return "hi"
    if re.search(r"\b(english\s+(please|me|mein|alli)|in english)\b|ಇಂಗ್ಲಿಷ್‌?ನಲ್ಲಿ|अंग्रेज़ी में", lowered):
        return "en"
    # The greeting offers three languages, so a bare "Hindi" or "ಕನ್ನಡ" is an answer to that.
    bare = {"kannada": "kn", "ಕನ್ನಡ": "kn", "कन्नड़": "kn", "hindi": "hi", "ಹಿಂದಿ": "hi", "हिंदी": "hi", "हिन्दी": "hi", "english": "en", "ಇಂಗ್ಲಿಷ್": "en", "अंग्रेज़ी": "en", "इंग्लिश": "en"}
    return bare.get(lowered.strip(" .!?,।"))


def detect_language(text: str, current: str, stt_language: str | None = None) -> str:
    """Language for the next reply. Stays put on fillers so "ok" never flips a Kannada call to English."""
    if asked := asks_for_language(text):
        return asked
    kn, hi = len(KN_SCRIPT.findall(text)), len(HI_SCRIPT.findall(text))
    if kn or hi:
        return "kn" if kn >= hi else "hi"
    words = [w.lower() for w in LATIN_WORD.findall(text)]
    kn_hits, hi_hits = sum(w in KN_ROMAN for w in words), sum(w in HI_ROMAN for w in words)
    if kn_hits or hi_hits:
        return "kn" if kn_hits >= hi_hits else "hi"
    content = [w for w in words if w not in FILLER]
    # Prefer recognizer metadata for Latin-script speech. This distinguishes
    # Hindi/Kannada spoken in Latin transliteration from English.
    if content and stt_language:
        detected = stt_language.lower().replace("_", "-").split("-", 1)[0]
        if detected in ("kn", "hi", "en"):
            return detected
    if len(content) >= 2:
        return "en"
    return current


def spoken_language(text: str, tag: str | None) -> str | None:
    """The language these words were spoken in, or None when unsure. Unlike detect_language it never guesses.

    Any Kannada in them makes it Kannada, whatever the recogniser's tag says.
    """
    if KN_SCRIPT.search(text) or {w.lower() for w in LATIN_WORD.findall(text)} & (KN_ROMAN - HI_ROMAN):
        return "kn"
    if HI_SCRIPT.search(text):
        return "hi"
    return (tag or "").lower().replace("_", "-").split("-", 1)[0] or None


def is_mixed(text: str) -> bool:
    """Kannada or Hindi speech carrying real English words (or both Indian scripts)."""
    latin = [w for w in LATIN_WORD.findall(text) if len(w) > 2 and w.lower() not in FILLER | KN_ROMAN | HI_ROMAN]
    kn, hi = bool(KN_SCRIPT.search(text)), bool(HI_SCRIPT.search(text))
    roman = {w.lower() for w in LATIN_WORD.findall(text)} & (KN_ROMAN | HI_ROMAN)
    return (kn and hi) or bool((kn or hi or roman) and latin)


# --- dates -----------------------------------------------------------------
_MONTH_WORDS: dict[str, int] = {}
for _i in range(12):
    for _lang in ("kn", "hi", "en"):
        _MONTH_WORDS[spoken.MONTHS[_lang][_i].lower()] = _i + 1
    _MONTH_WORDS[spoken.MONTHS["en"][_i][:3].lower()] = _i + 1
_MONTH_WORDS |= {"फरवरी": 2, "सितम्बर": 9, "नवम्बर": 11, "दिसम्बर": 12, "sept": 9, "ಎಪ್ರಿಲ್": 4, "ಡಿಸೆಂಬರ": 12, "ಜನವರಿಯ": 1}
_MONTH_WORDS.pop("may", None)  # "may" is also a verb: handled with a neighbouring number below
_WEEKDAYS = [
    r"\bmonday\b|\bsomavara?\b|\bsomwar\b|\bsomvaar\b|ಸೋಮವಾರ|सोमवार", r"\btuesday\b|\bmangalavara?\b|\bmangalwar\b|ಮಂಗಳವಾರ|मंगलवार",
    r"\bwednesday\b|\bbudhavara?\b|\bbudhwar\b|ಬುಧವಾರ|बुधवार", r"\bthursday\b|\bguruvara?\b|\bguruwar\b|ಗುರುವಾರ|गुरुवार",
    r"\bfriday\b|\bshukravara?\b|\bshukrawar\b|ಶುಕ್ರವಾರ|शुक्रवार", r"\bsaturday\b|\bshanivara?\b|\bshaniwar\b|ಶನಿವಾರ|शनिवार",
    r"\bsunday\b|\bbhanuvara?\b|\braviwar\b|ಭಾನುವಾರ|रविवार|इतवार",
]
_NUMBER_WORDS: list[tuple[str, int]] = []
for _n in range(1, 32):
    _NUMBER_WORDS += [(spoken.number(_n, "kn").removesuffix("ು"), _n), (spoken.number(_n, "hi"), _n), (spoken.number(_n, "en"), _n)]
    if _n in spoken.EN_ORDINAL:
        _NUMBER_WORDS.append((spoken.EN_ORDINAL[_n], _n))
_NUMBER_WORDS += [("पांच", 5), ("छः", 6), ("पन्द्रह", 15)]
_NUMBER_WORDS.sort(key=lambda p: -len(p[0]))
_VAGUE = re.compile(
    r"next week|next month|this week|this month|in some time|month end|end of (the )?month|soon|some days|few days|"
    r"mundina (vaara|tingalu)|agle (hafte|mahine)|swalpa dina|kuch din|"
    r"ಮುಂದಿನ (ವಾರ|ತಿಂಗಳು)|ತಿಂಗಳ ಕೊನೆ|ಸ್ವಲ್ಪ ದಿನ|ಆದಷ್ಟು ಬೇಗ|अगले (हफ़्ते|हफ्ते|महीने)|इस (हफ़्ते|हफ्ते|महीने)|कुछ दिन|जल्दी", re.I)


def _day_number(text: str) -> int | None:
    if match := re.search(r"(?<!\d)(\d{1,2})(?!\d)", text):
        value = int(match[1])
        return value if 1 <= value <= 31 else None
    for word, value in _NUMBER_WORDS:
        if re.search(rf"(?<![A-Za-z\u0900-\u097F\u0C80-\u0CFF]){re.escape(word)}", text):
            # Latin and Hindi words must end there; Kannada carries case endings (ಹದಿನೈದಕ್ಕೆ).
            if word[0] >= "\u0C80" or re.search(rf"{re.escape(word)}(?![A-Za-z\u0900-\u097F-])", text):
                return value
    return None


def _safe(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date(text: str, today: date, *, bare_number: bool = False, past: bool = False) -> date | None:
    """A specific day the owner named, or None. Vague phrases ("next week") return None on purpose."""
    t = text.lower()
    if match := re.search(r"(\d{4})-(\d{2})-(\d{2})", t):
        return _safe(int(match[1]), int(match[2]), int(match[3]))
    if match := re.search(r"(?<!\d)(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?(?!\d)", t):
        year = int(match[3]) if match[3] else today.year
        value = _safe(year + 2000 if year < 100 else year, int(match[2]), int(match[1]))
        if value and not match[3] and value < today and not past:
            value = _safe(value.year + 1, value.month, value.day)
        return value
    month = next((m for w, m in sorted(_MONTH_WORDS.items(), key=lambda p: -len(p[0]))
                  if re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", t)), None)
    if month is None and re.search(r"\bmay\s+\d|\d(st|nd|rd|th)?\s+(of\s+)?may\b", t):
        month = 5
    if month:
        day = _day_number(re.sub(r"(?<!\d)20\d\d(?!\d)", " ", t))
        if day is None:
            return None
        value = _safe(today.year, month, day)
        if value and past and value > today:
            return _safe(today.year - 1, month, day)
        if value and not past and value < today:
            return _safe(today.year + 1, month, day)
        return value
    if past:
        if re.search(r"\byesterday\b|\bninne\b|ನಿನ್ನೆ|\bkal\b|(?<![\u0900-\u097F])कल(?![\u0900-\u097F])", t):
            return today - timedelta(days=1)
        if re.search(r"\btoday\b|ಇವತ್ತು|आज", t):
            return today
        return None
    if re.search(r"day after tomorrow|\bnaadiddu\b|\bnaalidu\b|\bparso\b|ನಾಡಿದ್ದು|परसों", t):
        return today + timedelta(days=2)
    if re.search(r"\btomorrow\b|\bnaa?le\b|\bnaale\b|\bkal\b|(?<![\u0C80-\u0CFF])ನಾಳೆ|(?<![\u0900-\u097F])कल(?![\u0900-\u097F])", t):
        return today + timedelta(days=1)
    if re.search(r"\btoday\b|\btonight\b|\bivattu\b|\bivatte\b|\baaj\b|ಇವತ್ತು|ಇಂದು|ಇವತ್ತೇ|आज", t):
        return today
    if re.search(r"\bdays?\b|\bdina\b|\bdin\b|ದಿನ|दिन", t) and not _VAGUE.search(t):
        if (count := _day_number(t)) is not None:
            return today + timedelta(days=count)
    for index, pattern in enumerate(_WEEKDAYS):
        if re.search(pattern, t):
            ahead = (index - today.weekday()) % 7 or 7
            return today + timedelta(days=ahead)
    if re.search(r"\d(st|nd|rd|th)\b|\btareekh?u?\b|\btarikh\b|ತಾರೀಖ|तारीख", t) or (bare_number and len(t.split()) <= 5):
        if (day := _day_number(t)) and not re.search(r"\bbaje\b|ಗಂಟೆ|बजे|o'?clock|\b[ap]m\b", t):
            for offset in range(3):
                y, m = divmod(today.month - 1 + offset, 12)
                year, mon = today.year + y, m + 1
                if day <= calendar.monthrange(year, mon)[1] and date(year, mon, day) >= today:
                    return date(year, mon, day)
    return None


def is_vague_date(text: str) -> bool:
    return bool(_VAGUE.search(text))


def parse_time(text: str) -> tuple[int, int] | None:
    t = text.lower()
    match = re.search(r"(?<!\d)(\d{1,2})(?::(\d{2}))?\s*(?:o'?clock|a\.?m|p\.?m|baje|gante|ಗಂಟೆ|बजे)", t)
    evening = re.search(r"evening|\bp\.?m\b|\bsanje\b|\bshaam\b|\bsham\b|ಸಂಜೆ|शाम", t)
    morning = re.search(r"morning|\ba\.?m\b|\bbelagge\b|\bbeligge\b|\bsubah\b|ಬೆಳಿಗ್ಗೆ|ಬೆಳಗ್ಗೆ|सुबह", t)
    afternoon = re.search(r"afternoon|\bmadhyahna\b|\bdopahar\b|ಮಧ್ಯಾಹ್ನ|दोपहर", t)
    if match:
        hour, minute = int(match[1]), int(match[2] or 0)
    else:
        spoken_hour = _day_number(t) if re.search(r"ಗಂಟೆ|बजे|\bgante\b|\bbaje\b|o'?clock", t) else None
        if spoken_hour is None:
            return (18, 0) if evening else (11, 0) if morning else (14, 0) if afternoon else None
        hour, minute = spoken_hour, 0
    if hour > 23 or minute > 59:
        return None
    if hour < 12 and (evening or afternoon or (not morning and hour < 8)):
        hour += 12
    return hour, minute


# --- intents ---------------------------------------------------------------
@dataclass
class Intent:
    action: str
    args: dict = field(default_factory=dict)
    sure: bool = True  # False: let the language model decide when there is one


def _rx(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I)


DNC = _rx(
    r"(don'?t|do not|never|stop) (ever )?(call|phone|ring)(ing)?( me)?( again| anymore)?", r"remove (me|my number)", r"do not disturb",
    r"(call|phone) (maad?beda|madbedi|maadbedi|maad?bedi)", r"(phone|call) mat (kar|karo|karna|kijiye)", r"(ಕರೆ|ಫೋನ್|ಕಾಲ್) ?ಮಾಡ್?ಬೇಡ",
    r"ಕರೆ ಮಾಡಬೇಡಿ", r"(फ़ोन|फोन|कॉल) मत", r"मत (फ़ोन|फोन|कॉल)")
SCAM = _rx(r"\bscam\b|\bfraud\b|\bfake\b|\bcheat", r"how (do|can) i (know|trust|verify)", r"\bmosa\b|\bdhoka\b", r"ಮೋಸ|ವಂಚನೆ|ಸ್ಕ್ಯಾಮ್|ಫ್ರಾಡ್|ನಂಬೋದು ಹೇಗೆ", r"धोखा|फ्रॉड|फ़्रॉड|स्कैम|ठगी")
ARE_YOU_AI = _rx(r"are you (a |an )?(robot|bot|ai|human|machine|real)", r"robot[aā]?\b|computer (aa?|hai)", r"ರೋಬೋಟ್|ಕಂಪ್ಯೂಟರ್|ಮನುಷ್ಯರಾ|ಎ ?ಐ ನಾ", r"रोबोट|मशीन|इंसान (हैं|हो)|\bएआई\b", r"(aap|tum) (insaan|machine|robot)")
HUMAN = _rx(r"(talk|speak|connect|transfer).{0,20}(human|person|officer|someone|manager|agent)", r"officer (jothe|hatra|se baat)|adhikari",
            r"ಅಧಿಕಾರಿ|ಆಫೀಸರ್|ಮನುಷ್ಯರ ಜೊತೆ|ಯಾರಾದರೂ ಜೊತೆ", r"अधिकारी|ऑफ़िसर|ऑफिसर|किसी इंसान से|आदमी से बात", r"(insaan|aadmi|officer) se baat")
ANGRY = _rx(r"nonsense|idiot|stupid|shut up|harass|sick of|irritat|fed up", r"ತಲೆ ?(ಕೆಟ್ಟ|ತಿನ್ನ)|ಬುದ್ಧಿ ಇಲ್ಲ|ಸುಮ್ನೆ ಇರಿ|ಕಿರಿಕಿರಿ", r"बकवास|पागल|परेशान (कर|मत)|दिमाग (मत|ख़राब|खराब)", r"thale tinn|bakwas|pareshan (kar|mat)|dimaag")
WRONG_NUMBER = _rx(r"wrong (number|person)|no (one|such person)|don'?t know (him|her|them|this person)|not (his|her) number", r"wrong number|raa?ng number",
                   r"ರಾಂಗ್ ನಂಬರ್|ತಪ್ಪು ನಂಬರ್|ಆ ಹೆಸರಿನವರು ಯಾರೂ ಇಲ್ಲ|ಅವರು ಯಾರು ಗೊತ್ತಿಲ್ಲ", r"गलत नंबर|ग़लत नंबर|रॉन्ग नंबर|इस नाम का कोई नहीं|galat number")
SOLD = _rx(r"\b(sold|have sold|already sold)\b", r"(maa?rbit|maa?ridi|maa?rid[eiv])", r"ಮಾರಿ(ದ್ದೇ|ದ್ದೀ|ದೆ|ಬಿಟ್ಟ|ದ್ದೇವೆ)|ಮಾರ್ಬಿಟ್ಟ|ಮಾರಾಟ ಮಾಡಿ", r"बेच (दि|चु)|bech (di|chu)")
NOT_MINE = _rx(r"(not|isn'?t|is not) my property|(don'?t|do not) own|not the owner", r"(property|aasti|mane) nanna?du alla|nandalla", r"ನನ್ನ(ದು| ಆಸ್ತಿ) ಅಲ್ಲ|ನನ್ನದಲ್ಲ|ಮಾಲೀಕರು ನಾನಲ್ಲ", r"मेरी (प्रॉपर्टी|संपत्ति) नहीं|मेरा (घर|मकान) नहीं|मालिक नहीं|meri property nahi")
PAID = _rx(r"(already|have|had|i|we) paid|payment (is )?done|paid (it|already|last|on|yesterday)", r"(aagle|already|eega?le) kat|kattidd?[ie]|kattide|kattidini|pay (maadi|aagi|ho gaya|kar diya)", r"ಕಟ್ಟಿ(ದ್ದೇ|ದ್ದೀ|ದೆ|ಬಿಟ್ಟ|ಆಯ್ತು|ಯಾಗಿದೆ|ದ್ದಾಯ್ತು)|ಪಾವತಿ (ಮಾಡಿದ್ದೇ|ಮಾಡಿದ್ದೀ|ಆಗಿದೆ|ಮಾಡಾಯ್ತು)|ಪೇ ಮಾಡಿ(ದ್ದೇ|ದ್ದೀ|ಆಯ್ತು)",
            r"(भर|कर|दे|जमा कर) (दिया|दी|चुका|चुकी|चुके)|भुगतान हो (गया|चुका)", r"(bhar|jama kar|de|pay kar|kar) (diya|chuka|chuki)")
DISPUTE = _rx(r"(amount|bill|tax|assessment|calculation) (is |looks |seems )?(wrong|incorrect|too (high|much))|wrong (amount|assessment|bill)|not correct|dispute", r"(amount|tax|bill) (tappu|thappu|jaa?sti|galat|zyada)|tappaagide",
               r"(ಮೊತ್ತ|ತೆರಿಗೆ|ಟ್ಯಾಕ್ಸ್|ಬಿಲ್|ಅಮೌಂಟ್|ಲೆಕ್ಕ).{0,12}(ತಪ್ಪ|ಜಾಸ್ತಿ|ಸರಿ ಇಲ್ಲ|ಸರಿಯಿಲ್ಲ)", r"(रकम|टैक्स|बिल|राशि|अमाउंट|हिसाब).{0,12}(गलत|ग़लत|ज़्यादा|ज्यादा)")
DETAILS_WRONG = _rx(r"(name|address|details|area|size) (is |are )?(wrong|incorrect)|wrong (name|address|details)", r"(ಹೆಸರು|ವಿಳಾಸ|ವಿವರ|ಅಳತೆ).{0,10}ತಪ್ಪ", r"(नाम|पता|विवरण|डिटेल).{0,10}(गलत|ग़लत)", r"(hesaru|address|naam|pata) (tappu|galat)")
BUSY = _rx(r"call (me )?(back|later|tomorrow|after|in the evening)|i'?m (busy|driving|in a meeting)|not (a )?good time|\bbusy\b|\bdriving\b|in a meeting", r"aa?mele (call|phone|maadi|madi)|nantara (call|phone)", r"ಆಮೇಲೆ|ನಂತರ (ಕರೆ|ಫೋನ್|ಕಾಲ್)|ಬ್ಯುಸಿ|ಬಿಜಿ|ಮೀಟಿಂಗ್|ಗಾಡಿ ಓಡಿಸ್ತ", r"बाद में (फ़ोन|फोन|कॉल|बात|कर)|व्यस्त|बिज़ी|बिजी|मीटिंग|गाड़ी चला", r"baad me[in]* (call|phone|baat|kar)")
NO_MONEY = _rx(r"no money|don'?t have (the )?money|can'?t (pay|afford)|cannot (pay|afford)|financial|lost my job|unable to pay", r"(hana|duddu?) illa|kattoke aagalla|paisa? nahi|paise nahi", r"(ಹಣ|ದುಡ್ಡು|ಕಾಸು) ಇಲ್ಲ|ಕಟ್ಟೋಕೆ ಆಗ(ಲ್ಲ|ಲ್ವ|ೋಲ್ಲ)|ಕಷ್ಟ(ದಲ್ಲಿ| ಇದೆ|ವಾಗಿದೆ)", r"पैसे? नहीं|पैसा नहीं|नहीं (भर|दे|कर) (सकता|सकती|पा)|तंगी")
NOT_RECEIVED = _rx(r"(didn'?t|did not|never|haven'?t) (get|got|receive|received).{0,20}(bill|notice)|no (bill|notice)", r"(bill|notice) (bandilla|bandhilla|nahi (mila|aaya))", r"(ಬಿಲ್|ನೋಟಿಸ್).{0,8}(ಬಂದಿಲ್ಲ|ಸಿಕ್ಕಿಲ್ಲ)", r"(बिल|नोटिस) नहीं (मिला|आया)")
DID_NOT_KNOW = _rx(r"(didn'?t|did not) know|not aware|no idea about", r"gott?h?e? ?ira?lilla", r"ಗೊತ್ತಿರಲಿಲ್ಲ|ಗೊತ್ತೇ ಇರಲಿಲ್ಲ", r"पता नहीं था|मालूम नहीं था|pata nahi tha")
PAY_PROBLEM = _rx(r"(payment|website|site|portal|online|app).{0,20}(problem|fail|not working|error|issue|down)", r"(website|payment|online).{0,14}(aagta illa|aagthilla|nahi ho|nahi chal)", r"(ವೆಬ್‌?ಸೈಟ್|ಪೇಮೆಂಟ್|ಆನ್‌?ಲೈನ್|ಪಾವತಿ).{0,14}(ಆಗ್ತಿಲ್ಲ|ಆಗುತ್ತಿಲ್ಲ|ಸಮಸ್ಯೆ|ಪ್ರಾಬ್ಲಮ್|ಫೇಲ್)", r"(वेबसाइट|पेमेंट|ऑनलाइन|भुगतान).{0,14}(नहीं हो|नहीं चल|दिक्कत|समस्या|फेल)")
AWAY = _rx(r"out of (town|station|country)|(i'?m )?(abroad|travell?ing)", r"ಊರಲ್ಲಿ ಇಲ್ಲ|ಊರಿನಲ್ಲಿ ಇಲ್ಲ|ಹೊರಗಡೆ ಇದ್ದೀ", r"शहर से बाहर|बाहर हूँ|बाहर हूं", r"oora?lli illa|bahar h(oon|un)")
DONT_KNOW = _rx(r"(don'?t|do not) know|not sure|can'?t say|no idea", r"gott?h?illa|helokke aagalla|pata nahi", r"ಗೊತ್ತಿಲ್ಲ|ಹೇಳೋಕೆ ಆಗ(ಲ್ಲ|ೋಲ್ಲ)", r"पता नहीं|मालूम नहीं|कह नहीं सकत")
HELP = _rx(r"\bneed (some )?help\b|help me|assist", r"\bsahaya\b|\bmadad\b", r"ಸಹಾಯ (ಬೇಕು|ಮಾಡಿ)", r"मदद (चाहिए|कर|कीजिए)")
REFUSE = _rx(r"(won'?t|will not|not going to|refuse to|never) pay|why should i pay", r"kattalla|kattolla|kattodilla|nahi (dunga|bharunga|dungi|bharungi)", r"ಕಟ್ಟಲ್ಲ|ಕಟ್ಟೋಲ್ಲ|ಕಟ್ಟೋದಿಲ್ಲ|ಕಟ್ಟುವುದಿಲ್ಲ|ಯಾಕೆ ಕಟ್ಟಬೇಕು", r"नहीं (भरूँगा|भरूंगा|दूँगा|दूंगा|भरूँगी|भरूंगी|दूँगी|दूंगी|करूँगा|करूंगा)|क्यों (भरूँ|भरूं|दूँ|दूं)")
HOW_TO_PAY = _rx(r"(how|where).{0,20}pay|payment (link|option|method|mode)|which (website|link)|pay online", r"hege kat|elli kat|kaise (bhar|pay|kar|jama)|kahan? (bhar|pay|jama)", r"ಹೇಗೆ (ಕಟ್ಟ|ಪಾವತಿ|ಪೇ)|ಎಲ್ಲಿ (ಕಟ್ಟ|ಪಾವತಿ|ಪೇ)|ಯಾವ (ವೆಬ್|ಲಿಂಕ್)", r"(कैसे|कहाँ|कहां) (भर|जमा|पे|भुगतान|कर)")
HOW_MUCH = _rx(r"how much|what (is )?the amount|which property|what amount|total (amount|due)", r"yesh?tu|eshtu|kitna|kitne", r"ಎಷ್ಟು|ಯಾವ (ಆಸ್ತಿ|ಮನೆ|ಪ್ರಾಪರ್ಟಿ)", r"कितना|कितने|कितनी|कौन ?सी (प्रॉपर्टी|संपत्ति)")
WAIVER = _rx(r"discount|waive|waiver|rebate|interest|penalty|installment|instalment|\bemi\b|reduce|legal|court", r"ರಿಯಾಯಿತಿ|ದಂಡ|ಬಡ್ಡಿ|ಕಂತು|ಮನ್ನಾ|ಕಡಿಮೆ ಮಾಡಿ|ಕೋರ್ಟ್", r"छूट|जुर्माना|ब्याज|किस्त|किश्त|माफ़|माफ|कोर्ट|कम कर")
WHO = _rx(r"who (is this|are you|is calling)|who'?s (this|calling)|where are you calling|what is this (about|call)|why are you calling", r"yaaru (neevu|maat)|yaar maat|kaun (hai|bol|ho)", r"ಯಾರು (ಮಾತಾಡ|ನೀವು)|ನೀವು ಯಾರು|ಯಾಕೆ (ಕರೆ|ಫೋನ್|ಕಾಲ್)|ಎಲ್ಲಿಂದ", r"कौन (बोल|है|हैं|हो)|क्यों (फ़ोन|फोन|कॉल)|कहाँ से|कहां से")
REPEAT = _rx(r"repeat|say (that |it )?again|pardon|can'?t hear|didn'?t (hear|catch|understand)", r"innomme|kelistilla|artha aagil+a|phir se|dobara|sunai nahi|samajh nahi", r"ಇನ್ನೊಮ್ಮೆ|ಮತ್ತೊಮ್ಮೆ|ಕೇಳಿಸ್ತಿಲ್ಲ|ಕೇಳಿಸಲಿಲ್ಲ|ಅರ್ಥ ಆಗಲಿಲ್ಲ", r"फिर से|दोबारा|सुनाई नहीं|समझ नहीं")
SOMEONE_ELSE = _rx(r"(he|she|they)('s| is| are) (not (here|home|available)|out|sleeping)|(my|his|her) (father|mother|husband|wife|son|daughter|brother|uncle)|wait.{0,10}(give|call) (him|her)", r"avaru illa|manel?i illa|papa|(woh|wo) (nahi|ghar)", r"(ಅವರು|ಅಪ್ಪ|ಅಮ್ಮ|ಯಜಮಾನರು|ಗಂಡ|ತಂದೆ).{0,14}(ಇಲ್ಲ|ಹೊರಗೆ|ಆಚೆ)|ನಾನು ಅವರ (ಮಗ|ಮಗಳು|ಹೆಂಡತಿ|ತಮ್ಮ|ಅಣ್ಣ)", r"(वो|वह|वे|पापा|पिताजी|मम्मी).{0,14}(नहीं|बाहर)|मैं (उनका|उनकी|उनके) ")
WILL_PAY = _rx(r"\b(will|can|shall|going to|i'?ll|we'?ll) (pay|do it|clear|make (the )?payment|settle)|let me pay|pay (it )?(by|on|tomorrow|today|next|this)", r"kat+t?h?(uttini|tini|ini|tene|ivi)|kodt?h?ini|pay (madtini|maadtini|kart?h?a|karta|kar dunga|kar dungi|karunga|karungi)|bhar (dunga|dungi)|bharunga|bharungi|kar dunga|kar dungi",
                r"ಕಟ್ಟ(್ತೀನಿ|್ತೇನೆ|ುತ್ತೇನೆ|ುತ್ತೀನಿ|್ತೀವಿ|ುತ್ತೇವೆ|ಿಬಿಡ್ತೀನಿ)|ಕಟ್ತೀ(ನಿ|ವಿ)|ಕೊಡ್ತೀ(ನಿ|ವಿ)|(ಪೇ|ಪಾವತಿ) ?ಮಾಡ(್ತೀನಿ|ುತ್ತೇನೆ|್ತೇನೆ|್ತೀವಿ|ುತ್ತೀನಿ)|ಮಾಡ್ತೀನಿ", r"(भर|कर|दे|जमा कर) (दूँगा|दूंगा|दूँगी|दूंगी|देंगे)|भरूँगा|भरूंगा|भरूँगी|भरूंगी|करूँगा|करूंगा|करूँगी|करूंगी|जमा करूँ")
YES = _rx(r"^\W*(yes|yeah|yep|yup|correct|right|speaking|sure|ok|okay|of course|that'?s me|this is (he|she|me)|i am|haudu|howdu|hau?d|houdu|sari|aythu|aytu|ayithu|haan?|haanji|ji( haan)?|theek hai|thik hai|bilkul|boliye|heli|helappa|naane|nane)\b",
          r"^\W*(ಹೌದು|ಹೌದ|ಹೂಂ|ಹೂ|ಹ್ಮ್|ಸರಿ|ಆಯ್ತು|ಆಯಿತು|ನಾನೇ|ಹೇಳಿ|ಖಂಡಿತ|ಓಕೆ|ಹಾಂ|ಹಾ)", r"^\W*(हाँ|हां|जी|ठीक|सही|बोलिए|बोल रहा|बोल रही|मैं ही|बिल्कुल|ओके|अच्छा)")
NO = _rx(r"^\W*(no|nope|nah|not|nothing|illa|il+a|beda|bekilla|alla|nahi|nahin|nai|that'?s all|bas)\b", r"^\W*(ಇಲ್ಲ|ಬೇಡ|ಬೇಕಿಲ್ಲ|ಅಲ್ಲ|ಏನಿಲ್ಲ|ಏನೂ ಇಲ್ಲ|ಅಷ್ಟೇ|ಸಾಕು)", r"^\W*(नहीं|नही|ना\b|कुछ नहीं|बस)")
BYE = _rx(r"\b(bye|goodbye|good ?night|thank you|thanks|dhanyavada\w*|shukriya)\b", r"ಧನ್ಯವಾದ|ಬೈ", r"धन्यवाद|शुक्रिया|बाय")
STOP_WORDS = _rx(r"^\W*(stop|wait|listen|enough|one (minute|second)|saaku|beda|ruko|rukiye|suno|bas|nilli|keli)\b", r"^\W*(ಸಾಕು|ಬೇಡ|ನಿಲ್ಲಿ|ಕೇಳಿ|ಒಂದು ನಿಮಿಷ|ತಡೀರಿ|ತಾಳಿ)", r"^\W*(रुको|रुकिए|सुनो|सुनिए|बस|एक मिनट)")
VOICEMAIL = _rx(r"leave (a|your) message|after the (tone|beep)|voice ?mail|record your message|not (available|reachable) (right now|at the moment)|switched off|subscriber|person you (are|have) (calling|called)",
                r"ಸ್ವಿಚ್ ಆಫ್|ವ್ಯಾಪ್ತಿ ಪ್ರದೇಶ|ಚಂದಾದಾರ", r"स्विच ऑफ|पहुँच से बाहर|पहुंच से बाहर|संदेश (छोड़|रिकॉर्ड)")


def is_voicemail(text: str) -> bool:
    return bool(VOICEMAIL.search(text))


def only_wants_the_floor(text: str) -> bool:
    """Just "wait", "ruko", "one minute": the owner wants us quiet and has not said anything yet."""
    return len(text.split()) <= 3 and bool(STOP_WORDS.search(text))


_NODS = {
    "hm", "hmm", "hmmm", "mm", "mmm", "mhm", "uh", "huh", "uhhuh", "ah", "oh", "ok", "okay", "yes", "yeah", "yep", "right", "sure",
    "haan", "han", "haa", "ji", "accha", "acha", "achha", "theek", "thik", "hai", "haudu", "howdu", "sari", "aythu", "aytu", "hu", "hoo",
    "ಹೌದು", "ಹೌದ", "ಹೂಂ", "ಹೂ", "ಹ್ಮ್", "ಹಾಂ", "ಹಾ", "ಸರಿ", "ಆಯ್ತು", "ಓಕೆ", "ओके", "हाँ", "हां", "हूँ", "हूं", "हम्म", "जी", "अच्छा", "ठीक", "है",
}


def is_nod(text: str) -> bool:
    """"hmm", "haan ji", "haudu": said while listening, not a wish to speak."""
    words = re.sub(r"[^\w\s\u0900-\u097F\u0C80-\u0CFF]", "", text.lower().replace("-", "")).split()
    return 0 < len(words) <= 3 and all(w in _NODS for w in words)


_UNFINISHED = re.compile(
    r"(\.\.\.|…|,|-)\s*$|"
    # The recogniser may end a pause with a full stop, so one is allowed after these.
    r"(?:^|\s)(and|but|because|so|or|if|then|when|that|the|a|to|by|on|in|for|with|of|an|from|before|after|my|i|i'?m|i'?ll|um+|uh+|hm+|actually|basically|"
    r"aur|lekin|magar|kyu?nki|kyo?nki|matlab|toh|main|mein|mera|mere|agar|jab|phir|woh|matte|aadre|adre|andre|yaakandre|aamele|naanu|nanu|nanna|"
    r"और|लेकिन|मगर|क्योंकि|मतलब|या|एक|के|तो|मैं|मेरा|मेरे|मेरी|अगर|जब|फिर|कि|वो|उम्म?|हम्म|"
    r"ಮತ್ತೆ|ಮತ್ತು|ಹಾಗು|ಹಾಗೂ|ಅಥವಾ|ಆದರೆ|ಆದ್ರೆ|ಅಂದರೆ|ಅಂದ್ರೆ|ಯಾಕಂದ್ರೆ|ಯಾಕೆಂದರೆ|ಅದರಿಂದ|ಇದರಿಂದ|ಆಮೇಲೆ|ನಾನು|ನನ್ನ|ನಮ್ಮ|ಒಂದು|ಈ|ಆ|ಹ್ಮ್)\s*[.।]?\s*$|"
    r"(?:^|\s)(next|this coming|agle|agli|agla|mundina|अगले|अगली|अगला|ಮುಂದಿನ)\s*[.।]?\s*$|"  # "next ...": the day is still to come
    r"\b(will|can|shall|i'?ll|we'?ll) pay\W*$", re.I)


def is_unfinished(text: str) -> bool:
    """The words stop mid-thought ("I will pay...", "lekin"), so wait a little longer before answering."""
    return bool(_UNFINISHED.search(text.strip()))


def understand(text: str, stage: str, today: date) -> Intent | None:
    """Best reading of one owner turn. None when nothing matched."""
    words = len(text.split())
    short = words <= 4
    if DNC.search(text):
        return Intent("do_not_call")
    if WRONG_NUMBER.search(text):
        return Intent("not_the_owner", {"kind": "wrong_number"})
    if SOLD.search(text):
        return Intent("not_the_owner", {"kind": "sold_property"}, sure=words <= 14)
    if SCAM.search(text):
        return Intent("answer_question", {"topic": "scam"})
    if ARE_YOU_AI.search(text):
        return Intent("answer_question", {"topic": "are_you_ai"})
    if HUMAN.search(text):
        return Intent("request_officer", {"why": "asked_for_human"})
    if ANGRY.search(text):
        return Intent("request_officer", {"why": "angry"})

    if stage == "confirm":
        if NOT_MINE.search(text):
            return Intent("not_the_owner", {"kind": "wrong_owner"})
        if SOMEONE_ELSE.search(text):
            return Intent("confirm_person", {"answer": "someone_else"}, sure=words <= 10)
        if BUSY.search(text):
            return _callback(text, today)
        if WHO.search(text):
            return Intent("answer_question", {"topic": "who_is_calling"})
        if PAID.search(text):
            return Intent("already_paid", _iso(parse_date(text, today, past=True)), sure=words <= 10)
        if REPEAT.search(text):
            return Intent("repeat")
        if NO.search(text):
            return Intent("confirm_person", {"answer": "no"}, sure=short)
        if YES.search(text):
            return Intent("confirm_person", {"answer": "yes"}, sure=words <= 6)
        return None

    if stage == "ask_time":  # someone else answered; when is the owner free?
        when = parse_date(text, today)
        clock = parse_time(text)
        if when or clock:
            return _callback(text, today)
        if NO.search(text) or BYE.search(text):
            return Intent("end_call")
        return Intent("call_back_later", {}, sure=short)

    past = parse_date(text, today, past=True)
    if stage == "ask_paid_date":
        if past or parse_date(text, today):
            return Intent("already_paid", _iso(past))
        return Intent("already_paid", {}, sure=short)
    if PAID.search(text) and not WILL_PAY.search(text):
        return Intent("already_paid", _iso(past), sure=words <= 14)
    if NOT_MINE.search(text):
        return Intent("not_the_owner", {"kind": "wrong_owner"}, sure=words <= 14)
    if DISPUTE.search(text):
        return Intent("dispute", {"kind": "amount"}, sure=words <= 14)
    if DETAILS_WRONG.search(text):
        return Intent("dispute", {"kind": "property_details"}, sure=words <= 14)
    if PAY_PROBLEM.search(text):
        return Intent("needs_help", {"reason": "payment_problem"}, sure=words <= 14)
    if WAIVER.search(text):
        return Intent("answer_question", {"topic": "waiver_or_rules"})
    if HOW_TO_PAY.search(text):
        return Intent("answer_question", {"topic": "how_to_pay"})
    if HOW_MUCH.search(text):
        return Intent("answer_question", {"topic": "dues"})
    if WHO.search(text):
        return Intent("answer_question", {"topic": "who_is_calling"})
    if REPEAT.search(text):
        return Intent("repeat")
    if BUSY.search(text) and not WILL_PAY.search(text):
        return _callback(text, today)

    when = parse_date(text, today, bare_number=stage == "ask_date")
    reason = _reason(text)
    if REFUSE.search(text):
        return Intent("refuses", {"reason": reason} if reason else {}, sure=words <= 14)
    if WILL_PAY.search(text) or (when and stage in ("intent", "ask_date")):
        return Intent("will_pay", {**_iso(when), **({"reason": reason} if reason else {})}, sure=words <= 16)
    if reason:
        return Intent("cannot_pay_now", {"reason": reason}, sure=words <= 14)
    if HELP.search(text):
        return Intent("needs_help", {"reason": "other"}, sure=short)
    if stage in ("intent", "ask_date") and is_vague_date(text):
        return Intent("will_pay", {}, sure=short)
    if stage == "ask_reason" and words >= 2:
        return Intent("cannot_pay_now", {"reason": "other"}, sure=False)
    if stage == "wrap_up":
        if NO.search(text) or BYE.search(text) or (YES.search(text) and short):
            return Intent("end_call", sure=short or bool(BYE.search(text)))
        return None
    if stage == "ask_date" and (NO.search(text) or DONT_KNOW.search(text) or YES.search(text)):
        return Intent("no_date", {}, sure=short)
    if stage == "intent":
        if NO.search(text):
            return Intent("cannot_pay_now", {}, sure=short)
        if YES.search(text):
            return Intent("will_pay", {}, sure=short)
    return None


def _iso(value: date | None) -> dict:
    return {"date": value.isoformat()} if value else {}


def _reason(text: str) -> str | None:
    for pattern, reason in ((NO_MONEY, "money"), (NOT_RECEIVED, "bill_not_received"), (DID_NOT_KNOW, "did_not_know"),
                            (PAY_PROBLEM, "payment_problem"), (AWAY, "away")):
        if pattern.search(text):
            return reason
    return None


def _callback(text: str, today: date) -> Intent:
    args = _iso(parse_date(text, today))
    if clock := parse_time(text):
        args["time"] = f"{clock[0]:02d}:{clock[1]:02d}"
    return Intent("call_back_later", args)
