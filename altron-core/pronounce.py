"""Подготовка текста к озвучке русским голосом (Silero).

Что делает:
  * числа → слова с правильным падежом и родом: «до 5 км» → «до пяти километров», «10 декабря» → «десятое декабря»,
    «в 2026 году» → «в две тысячи двадцать шестом году», «12 121 сум» → «двенадцать тысяч сто двадцать один сум»;
  * сокращения: «млн», «руб.», «т.е.», «$100», «4,25%», «ФРС» → «эф-эр-эс»;
  * английские слова читаются по английской фонетике русскими буквами (через espeak): «server» → «сёрвер».
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache

log = logging.getLogger("altron.pronounce")

# ---------------------------------------------------------------- морфология

_morph = None


def morph():
    global _morph
    if _morph is None:
        try:
            import pymorphy3
            _morph = pymorphy3.MorphAnalyzer()
        except Exception as e:                     # без pymorphy3 просто не угадываем падеж по соседнему слову
            log.warning("pymorphy3 unavailable: %s", e)
            _morph = False
    return _morph or None


@lru_cache(maxsize=4096)
def _parse(word: str):
    m = morph()
    if not m:
        return None
    ps = [p for p in m.parse(word) if p.tag.POS in ("NOUN", "ADJF", "PRTF")]
    return ps[0] if ps else None


def _noun_info(word: str):
    """(род, падеж, мн.ч.) соседнего существительного или None."""
    p = _parse(word.lower())
    if not p:
        return None
    return p.tag.gender, p.tag.case, p.tag.number == "plur"


def _agree(lemma: str, n: float | int, case: str = "nomn") -> str:
    """Форма существительного после числа: 1 километр / 2 километра / 5 километров, с учётом падежа."""
    m = morph()
    whole = isinstance(n, int) or float(n).is_integer()
    if not m:
        return lemma
    p = m.parse(lemma)[0]
    if not whole:
        w = p.inflect({"sing", "gent"})
        return w.word if w else lemma
    n = int(n)
    if case == "nomn" or case == "accs":
        w = p.make_agree_with_number(n)
        return w.word if w else lemma
    plural = not (n % 10 == 1 and n % 100 != 11)
    w = p.inflect({case, "plur" if plural else "sing"})
    return w.word if w else lemma


# ---------------------------------------------------------------- числа

_N2W_CASE = {"nomn": "n", "gent": "g", "datv": "d", "accs": "a", "ablt": "i", "loct": "p"}
_N2W_GENDER = {"masc": "m", "femn": "f", "neut": "n"}

# предлог перед числом → падеж
PREP_CASE = {
    "до": "gent", "от": "gent", "около": "gent", "после": "gent", "более": "gent", "менее": "gent",
    "свыше": "gent", "больше": "gent", "меньше": "gent", "из": "gent", "без": "gent", "для": "gent",
    "кроме": "gent", "среди": "gent", "порядка": "gent", "вместо": "gent", "против": "gent", "у": "gent",
    "к": "datv", "ко": "datv", "согласно": "datv",
    "между": "ablt", "над": "ablt", "под": "ablt", "перед": "ablt",
    "о": "loct", "об": "loct", "при": "loct",
}

MONTHS = "января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря"

# единицы после числа: сокращение → лемма
UNITS = {
    "млн": "миллион", "млрд": "миллиард", "трлн": "триллион", "тыс": "тысяча",
    "руб": "рубль", "р": "рубль", "коп": "копейка", "долл": "доллар", "сум": None,
    "км": "километр", "м": "метр", "см": "сантиметр", "мм": "миллиметр",
    "кг": "килограмм", "гр": "грамм", "т": "тонна", "л": "литр", "мл": "миллилитр",
    "ч": "час", "мин": "минута", "сек": "секунда", "с": None, "мс": "миллисекунда",
    "гб": "гигабайт", "мб": "мегабайт", "тб": "терабайт", "кб": "килобайт",
    "ггц": "гигагерц", "мгц": "мегагерц", "гц": "герц", "квт": "киловатт", "вт": "ватт",
    "км/ч": "километр в час", "м/с": "метр в секунду", "мбит/с": "мегабит в секунду",
}
CURRENCY = {"$": "доллар", "€": "евро", "₽": "рубль", "£": "фунт", "¥": "юань", "usd": "доллар", "eur": "евро",
            "rub": "рубль", "uzs": "сум"}

ABBR = [  # общепринятые сокращения в тексте
    (r"\bт\.\s?е\.", "то есть"), (r"\bт\.\s?д\.", "так далее"), (r"\bт\.\s?п\.", "тому подобное"),
    (r"\bт\.\s?к\.", "так как"), (r"\bи\s+др\.", "и другие"), (r"\bи\s+пр\.", "и прочее"),
    (r"\bнапр\.", "например"), (r"\bул\.", "улица"), (r"\bпр-т\b", "проспект"), (r"\bг-н\b", "господин"),
    (r"\bг-жа\b", "госпожа"), (r"\bдоп\.", "дополнительно"), (r"\bсм\.\s+(?=[а-яё])", "смотри "),
]

LETTERS = {"а": "а", "б": "бэ", "в": "вэ", "г": "гэ", "д": "дэ", "е": "е", "ё": "ё", "ж": "жэ", "з": "зэ",
           "и": "и", "й": "й", "к": "ка", "л": "эль", "м": "эм", "н": "эн", "о": "о", "п": "пэ", "р": "эр",
           "с": "эс", "т": "тэ", "у": "у", "ф": "эф", "х": "ха", "ц": "цэ", "ч": "чэ", "ш": "ша", "щ": "ща",
           "ъ": "", "ы": "ы", "ь": "", "э": "э", "ю": "ю", "я": "я"}
# аббревиатуры, которые читаются словом
ABBR_WORDS = {"нато", "оон", "мид", "вуз", "гост", "загс", "опек", "юнеско", "тасс", "риа", "сизо", "гум", "цум",
              "мхат", "омон", "спид", "вак", "жэк", "тэц", "гэс", "вднх", "рамн", "ран", "мосгордума", "нии", "оаэ",
              "гаи", "огэ", "егэ", "фифа", "уефа", "наса", "нпз", "бад", "вич", "ссср"}
ABBR_FIX_RAW = {"сша": "сэ-шэ-+а", "ссср": "эс-эс-эс-+эр", "егэ": "е-гэ-+э", "огэ": "о-гэ-+э", "вднх": "вэ-дэ-эн-+ха",
            "оаэ": "о-а-+э", "вич": "вэ-и-+чэ", "нпз": "эн-пэ-+зэ", "гаи": "га-+и"}

ABBR_FIX = {k: v.replace("-", " ") for k, v in ABBR_FIX_RAW.items()}


def n2w(x, case="nomn", gender="masc", ordinal=False) -> str:
    from num2words import num2words
    try:
        kw = {"lang": "ru", "case": _N2W_CASE.get(case, "n"), "gender": _N2W_GENDER.get(gender, "m")}
        if ordinal:
            kw["to"] = "ordinal"
        return num2words(x, **kw)
    except Exception:
        try:
            return num2words(x, lang="ru")
        except Exception:
            return str(x)


def _num(s: str):
    s = s.replace(" ", "").replace(" ", "").replace(" ", "").replace(",", ".")
    return float(s) if "." in s else int(s)


def _case_before(text: str, start: int) -> str | None:
    m = re.search(r"([А-Яа-яЁё]+)\s*$", text[:start])
    return PREP_CASE.get(m.group(1).lower()) if m else None


def _ctx(text: str, start: int, end: int):
    """Падеж и род числа по предлогу перед ним и существительному после."""
    case = _case_before(text, start)
    gender = "masc"
    nm = re.match(r"\s*([А-Яа-яЁё]+)", text[end:])
    if nm:
        info = _noun_info(nm.group(1))
        if info:
            g, c, plur = info
            if g in _N2W_GENDER:
                gender = g
            if case is None and c in ("datv", "ablt", "loct") and plur:
                case = c                           # «в 5 странах», «по 3 дням»
    return case or "nomn", gender


NUM = r"\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"


def numbers(t: str) -> str:
    # время 08:30
    t = re.sub(r"\b(\d{1,2}):(\d{2})\b",
               lambda m: n2w(int(m.group(1))) + " " + ("ноль ноль" if m.group(2) == "00"
                                                       else ("ноль " + n2w(int(m.group(2))) if m.group(2)[0] == "0"
                                                             else n2w(int(m.group(2))))), t)
    # диапазоны 4–5, 2020-2024: тире читаем паузой
    t = re.sub(r"(\d)\s*[–—]\s*(?=\d)", r"\1 — ", t)
    t = re.sub(r"(\d)-(?=\d{1,4}\b)(?![\d-]*-)", r"\1 — ", t)
    # даты: «10 декабря» → «десятое декабря», «до 10 декабря» → «до десятого декабря»
    t = re.sub(r"\b(\d{1,2})(?:-?(?:го|е|ое))?\s+(%s)" % MONTHS,
               lambda m: n2w(int(m.group(1)), _case_before(t, m.start()) or "nomn", "neut", True) + " " + m.group(2),
               t)
    # годы: «2026 год/года/году/годом/г.»
    def year(m):
        word = (m.group(2) or "").lower()
        prep = _case_before(t, m.start())
        case = {"год": "nomn", "года": "gent", "году": "loct", "годом": "ablt", "годах": "loct",
                "годов": "gent", "годы": "nomn"}.get(word)
        if word in ("г.", "г", "гг.", "гг"):
            before = t[:m.start()].rstrip()
            if re.search(r"(%s)$" % MONTHS, before):
                case, word = "gent", "года"
            elif re.search(r"\bв$", before):
                case, word = "loct", "году"
            else:
                case, word = prep or "nomn", "год"
        if word == "году" and prep == "datv":
            case = "datv"
        return n2w(int(m.group(1)), case or "nomn", "masc", True) + " " + word
    t = re.sub(r"\b(\d{4})\s*(годами|годах|годов|годом|году|года|годы|год|гг\.?|г\.?)(?![а-яё])", year, t)
    # порядковые с окончанием: 1-й, 2-го, 5-е, 10-м
    def ordinal(m):
        suf = m.group(2).lower()
        case, gender = {"й": ("nomn", "masc"), "ый": ("nomn", "masc"), "ой": ("nomn", "masc"),
                        "я": ("nomn", "femn"), "ая": ("nomn", "femn"), "е": ("nomn", "neut"),
                        "ое": ("nomn", "neut"), "го": ("gent", "masc"), "ого": ("gent", "masc"),
                        "му": ("datv", "masc"), "ому": ("datv", "masc"), "м": ("loct", "masc"),
                        "ом": ("loct", "masc"), "ю": ("accs", "femn"), "ую": ("accs", "femn"),
                        "х": ("gent", "masc")}.get(suf, ("nomn", "masc"))
        w = n2w(int(m.group(1)), case, gender, True)
        if suf == "х":
            w = re.sub(r"(ого|его)$", lambda e: "ых" if e.group(1) == "ого" else "их", w)
        return w
    t = re.sub(r"\b(\d+)-(й|ый|ой|я|ая|е|ое|го|ого|му|ому|м|ом|ю|ую|х)\b", ordinal, t)
    # валюта: $100, 100 $, 100 USD
    def cur_before(m):
        n = _num(m.group(2))
        case = _case_before(t, m.start()) or "nomn"
        lemma = CURRENCY[m.group(1).lower()]
        return n2w(n, case) + " " + (lemma if lemma == "евро" else _agree(lemma, n, case))
    t = re.sub(r"([$€₽£¥])\s?(%s)" % NUM, cur_before, t)
    def cur_after(m):
        n = _num(m.group(1))
        case = _case_before(t, m.start()) or "nomn"
        lemma = CURRENCY[m.group(2).lower()]
        g = "femn" if lemma == "тысяча" else "masc"
        return n2w(n, case, g) + " " + (lemma if lemma == "евро" else _agree(lemma, n, case))
    t = re.sub(r"(%s)\s?([$€₽£¥]|USD|EUR|RUB|UZS)(?![A-Za-z])" % NUM, cur_after, t)
    # проценты и градусы
    def unit_word(lemma):
        def f(m):
            n = _num(m.group(1))
            case = _case_before(t, m.start()) or "nomn"
            return n2w(n, case) + " " + _agree(lemma, n, case)
        return f
    t = re.sub(r"(%s)\s*%%" % NUM, unit_word("процент"), t)
    t = re.sub(r"([+-−]?)(%s)\s*°\s*[CС]?" % NUM,
               lambda m: ("минус " if m.group(1) in "-−" and m.group(1) else "плюс " if m.group(1) == "+" else "")
               + unit_word("градус")(re.match(r"(.*)", m.group(2))), t)
    # единицы измерения после числа
    def unit(m):
        key = m.group(2).lower().rstrip(".")
        lemma = UNITS.get(key)
        n = _num(m.group(1))
        case = _case_before(t, m.start()) or "nomn"
        if lemma is None:               # «сум», «с» — слово оставляем как есть
            return n2w(n, case) + " " + ("секунд" if key == "с" else m.group(2))
        g = "femn" if lemma in ("тысяча", "минута", "секунда", "тонна", "копейка", "миллисекунда") else "masc"
        if " " in lemma:
            first, rest = lemma.split(" ", 1)
            return n2w(n, case, g) + " " + _agree(first, n, case) + " " + rest
        return n2w(n, case, g) + " " + _agree(lemma, n, case)
    keys = sorted(UNITS, key=len, reverse=True)
    t = re.sub(r"(%s)\s?(%s)(?:\.|(?![А-Яа-яЁёA-Za-z]))" % (NUM, "|".join(re.escape(k) for k in keys)), unit, t,
               flags=re.I)
    # знак перед числом
    t = re.sub(r"(^|[\s(])[−-](?=\d)", r"\1минус ", t)
    t = re.sub(r"(^|[\s(])\+(?=\d)", r"\1плюс ", t)
    # остальные числа: падеж по предлогу, род по существительному
    def plain(m):
        s = m.group(0)
        digits = re.sub(r"\D", "", s)
        if len(digits) > 15 or (len(digits) > 4 and s.startswith("0")):   # телефоны, коды — по цифрам
            return " ".join(n2w(int(c)) for c in digits)
        case, gender = _ctx(t, m.start(), m.end())
        w = n2w(_num(s), case, gender)
        return re.sub(r"^(одна|одной|одну|одною) (тысяч)", lambda m: m.group(2), w)   # «тысяча пятьсот», а не «одна тысяча…»
    t = re.sub(NUM, plain, t)
    # сокращения, оставшиеся без числа рядом: «2,5 млн руб.» → «… миллиона рублей»
    for a, b in (("руб", "рублей"), ("коп", "копеек"), ("тыс", "тысяч"), ("долл", "долларов")):
        t = re.sub(r"(?<![А-Яа-яЁё])%s\.(?=\s|$|[,;!?])" % a, b, t)
    for a, b in (("млн", "миллионов"), ("млрд", "миллиардов"), ("трлн", "триллионов")):
        t = re.sub(r"(?<![А-Яа-яЁё])%s\.?(?![А-Яа-яЁё])" % a, b, t)
    return t


# ---------------------------------------------------------------- русские сокращения

def abbreviations(t: str) -> str:
    for pat, rep in ABBR:
        t = re.sub(pat, rep, t, flags=re.I)

    def caps(m):
        w = m.group(0)
        lw = w.lower()
        if lw in ABBR_FIX:
            return ABBR_FIX[lw]
        if lw in ABBR_WORDS:
            return lw
        if len(w) >= 4 and re.search(r"[АЕЁИОУЫЭЮЯ]", w[1:-1]):
            return lw                      # длинные с гласными внутри обычно читаются словом
        parts = [LETTERS.get(c, c) for c in lw if LETTERS.get(c, c)]
        if not parts:
            return w
        last = parts[-1]
        v = re.search(r"[аеёиоуыэюя]", last)
        if v:
            parts[-1] = last[:v.start()] + "+" + last[v.start():]
        return " ".join(parts)
    return re.sub(r"(?<![А-Яа-яЁё])[А-ЯЁ]{2,6}(?![А-Яа-яЁё])", caps, t)


# ---------------------------------------------------------------- английские слова

EN_WORDS_RAW = {
    "youtube": "ютуб", "telegram": "телеграм", "google": "гугл", "windows": "виндоус", "python": "пайтон",
    "javascript": "джаваскрипт", "typescript": "тайпскрипт", "java": "джава", "json": "джейсон", "git": "гит",
    "github": "гитхаб", "api": "эй-пи-ай", "html": "эйч-ти-эм-эл", "css": "си-эс-эс", "sql": "эс-кью-эль",
    "ai": "эй-ай", "pc": "пи-си", "usb": "ю-эс-би", "wifi": "вай-фай", "wi-fi": "вай-фай", "ok": "окей",
    "okay": "окей", "zoom": "зум", "whatsapp": "ватсап", "discord": "дискорд", "steam": "стим", "chrome": "хром",
    "edge": "эдж", "word": "ворд", "excel": "эксель", "ultron": "альтрон", "altron": "альтрон",
    "claude": "клод", "chatgpt": "чат-джи-пи-ти", "gpt": "джи-пи-ти", "nvidia": "энвидиа", "openai": "оупен эй +ай", "py": "пай",
    "rtx": "эр-ти-икс", "react": "реакт", "node": "нод", "nodejs": "нод-джей-эс", "docker": "докер",
    "linux": "линукс", "microsoft": "майкрософт", "apple": "эппл", "iphone": "айфон", "ipad": "айпад",
    "macbook": "макбук", "android": "андроид", "samsung": "самсунг", "tesla": "тесла", "amazon": "амазон",
    "netflix": "нетфликс", "spotify": "спотифай", "instagram": "инстаграм", "facebook": "фейсбук",
    "twitter": "твиттер", "tiktok": "тикток", "vscode": "ви-эс-код", "vs": "ви-эс", "code": "код",
    "studio": "студио", "visual": "вижуал", "npm": "эн-пи-эм", "vite": "вит", "next": "некст", "vue": "вью",
    "svelte": "свелт", "fastapi": "фаст-эй-пи-ай", "django": "джанго", "flask": "фласк", "error": "эррор",
    "print": "принт", "def": "деф", "list": "лист", "return": "ретёрн", "import": "импорт", "file": "файл",
    "data": "дата", "true": "тру", "false": "фолс", "none": "нан", "null": "нал", "the": "зе", "and": "энд",
    "hello": "хэллоу", "master": "мастер", "main": "мейн", "reset": "ресет", "head": "хэд", "commit": "коммит",
    "push": "пуш", "pull": "пул", "soft": "софт", "hard": "хард", "server": "сервер", "frontend": "фронтенд",
    "backend": "бэкенд", "deploy": "деплой", "bug": "баг", "debug": "дебаг", "pizza": "пицца", "shop": "шоп",
    "index": "индекс", "app": "апп", "web": "веб", "online": "онлайн", "offline": "офлайн", "email": "имейл",
    "e-mail": "имейл", "cpu": "си-пи-ю", "gpu": "джи-пи-ю", "ram": "рам", "ssd": "эс-эс-ди", "amd": "эй-эм-ди",
    "intel": "интел", "usd": "доллар", "eur": "евро", "bitcoin": "биткоин", "elon": "илон", "musk": "маск",
    "trump": "трамп", "biden": "байден", "reuters": "рейтер", "bloomberg": "блумберг", "bbc": "би-би-си",
    "cnn": "си-эн-эн", "nasa": "наса", "spacex": "спейс-икс", "uber": "убер", "yandex": "яндекс",
    "anthropic": "антропик", "sonnet": "сонет", "opus": "опус", "haiku": "хайку", "eleven": "илэвен",
    "labs": "лабс", "silero": "силеро", "whisper": "виспер", "ollama": "оллама", "mediapipe": "медиапайп",
}

EN_WORDS = {k: v.replace("-", " ") for k, v in EN_WORDS_RAW.items()}   # буквы раздельно звучат чётче

_EN_LETTERS = {"a": "эй", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф", "g": "джи", "h": "эйч", "i": "ай",
               "j": "джей", "k": "кей", "l": "эл", "m": "эм", "n": "эн", "o": "оу", "p": "пи", "q": "кью", "r": "ар",
               "s": "эс", "t": "ти", "u": "ю", "v": "ви", "w": "дабл-ю", "x": "икс", "y": "уай", "z": "зед"}

# IPA (espeak, британское произношение) → русские буквы; длинные сочетания первыми
_IPA = [("tʃ", "ч"), ("dʒ", "дж"), ("aɪə", "айе"), ("aʊə", "ауэ"), ("eɪ", "эй"), ("aɪ", "ай"), ("ɔɪ", "ой"),
        ("aʊ", "ау"), ("əʊ", "о"), ("oʊ", "о"), ("eə", "эа"), ("ɪə", "иа"), ("ʊə", "уа"), ("juː", "ю"),
        ("ju", "ю"), ("jʊ", "ю"), ("jɛ", "е"), ("ja", "я"), ("jæ", "я"), ("jɒ", "йо"), ("jə", "йа"),
        ("ŋɡ", "нг"), ("ŋk", "нк"), ("ŋ", "нг"), ("θ", "с"), ("ð", "з"), ("ʃ", "ш"), ("ʒ", "ж"), ("ɹ", "р"),
        ("r", "р"), ("ɾ", "т"), ("ɡ", "г"), ("g", "г"), ("ɫ", "л"), ("x", "х"), ("ʔ", ""),
        ("iː", "и"), ("i", "и"), ("ɪ", "и"), ("ᵻ", "и"), ("ɛ", "э"), ("e", "э"), ("æ", "э"), ("ɑː", "а"),
        ("ɑ", "а"), ("a", "а"), ("ɒ", "о"), ("ɔː", "о"), ("ɔ", "о"), ("o", "о"), ("ʊ", "у"), ("uː", "у"),
        ("u", "у"), ("ʌ", "а"), ("ɜː", "ё"), ("ɜ", "ё"), ("ɐ", "а"), ("ɚ", "ер"), ("ə", "а"),
        ("p", "п"), ("b", "б"), ("t", "т"), ("d", "д"), ("k", "к"), ("f", "ф"), ("v", "в"), ("s", "с"),
        ("z", "з"), ("h", "х"), ("m", "м"), ("n", "н"), ("l", "л"), ("j", "й")]
_RU_VOWELS = "аеёиоуыэюя"


def _ipa_to_ru(ipa: str, spelling: str) -> str:
    s = ipa.replace("ː", "ː").replace("ʲ", "").replace("ˌ", "")
    out, i, stress = [], 0, False
    while i < len(s):
        if s[i] == "ˈ":
            stress = True
            i += 1
            continue
        if s[i] == "w":                                   # w → «у» перед о/у, иначе «в» (web → веб)
            nxt = s[i + 1:i + 2]
            out.append("у" if nxt in ("ɔ", "ɒ", "o", "ʊ", "u", "ə") else "в")
            i += 1
            continue
        for a, b in _IPA:
            if s.startswith(a, i):
                if stress and b and b[0] in _RU_VOWELS:
                    out.append("+")
                    stress = False
                out.append(b)
                i += len(a)
                break
        else:
            i += 1
    w = "".join(out)
    w = re.sub(r"(?<=[бвгджзклмнпрстфхцчшщ])э", "е", w)        # «тэсла» → «тесла»
    w = re.sub(r"(?<=[бвгджзклмнпрстфхцчшщ])(\+?)йу", r"\1ю", w)
    w = re.sub(r"(?<=[бвгджзклмнпрстфхцчшщ])(\+?)йа", r"\1я", w)
    low = spelling.lower()
    if re.search(r"(er|or|ar)s?$", low) and re.search(r"а(с|з)?$", w):   # server → сервер, Reuters → рейтерс
        w = re.sub(r"а((с|з)?)$", lambda m: {"er": "ер", "or": "ор", "ar": "ар"}[re.search(r"(er|or|ar)s?$", low).group(1)] + m.group(1), w)
    return w


_ph = None


def _phonemizer():
    global _ph
    if _ph is None:
        try:
            import speech
            from piper.phonemize_espeak import EspeakPhonemizer
            _ph = EspeakPhonemizer(speech._espeak_dir())
        except Exception as e:
            log.warning("espeak unavailable: %s", e)
            _ph = False
    return _ph or None


@lru_cache(maxsize=4096)
def english_word(w: str) -> str:
    lw = w.lower()
    if lw in EN_WORDS:
        return EN_WORDS[lw]
    if w.isupper() and len(w) <= 4 or not re.search(r"[aeiouy]", lw):   # аббревиатуры: AMD, HTTP
        return " ".join(_EN_LETTERS.get(c, c) for c in lw if c.isalpha())
    parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", w)
    if len(parts) > 1:                                     # CamelCase: OpenWeather → опен-уэзер
        return " ".join(english_word(p) for p in parts)
    ph = _phonemizer()
    if ph:
        try:
            ipa = "".join("".join(x) for x in ph.phonemize("en", w)).strip(" .")
            r = _ipa_to_ru(ipa, w)
            if r:
                return r
        except Exception as e:
            log.debug("espeak failed for %s: %s", w, e)
    return _translit(lw)


_TRANSLIT = [("tion", "шн"), ("sh", "ш"), ("ch", "ч"), ("th", "з"), ("ph", "ф"), ("ck", "к"), ("oo", "у"),
             ("ee", "и"), ("ea", "и"), ("ou", "ау"), ("ow", "оу"), ("qu", "кв"), ("x", "кс"), ("j", "дж"),
             ("w", "в"), ("y", "и"), ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"),
             ("g", "г"), ("h", "х"), ("i", "и"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"),
             ("p", "п"), ("q", "к"), ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("z", "з")]


def _translit(w: str) -> str:
    for a, b in _TRANSLIT:
        w = w.replace(a, b)
    return w


# ---------------------------------------------------------------- всё вместе

def normalize(text: str) -> str:
    t = text.replace("­", "")
    t = re.sub(r"(?<=\w)\.(py|js|ts|tsx|jsx|html|css|json|md|txt|exe|pdf|docx|xlsx|png|jpg)\b", r" точка \1", t)
    t = abbreviations(t)
    t = numbers(t)
    t = re.sub(r"[A-Za-z][A-Za-z'’]*(?:-[A-Za-z]+)*", lambda m: english_word(m.group(0)), t)
    t = t.replace("°", " градусов").replace("&", " и ").replace("№", "номер ").replace("@", " собака ")
    t = re.sub(r"\s*/\s*", " ", t)
    t = re.sub(r"[^\w\s.,!?…:;\-—()«»\"'+]", " ", t)
    t = re.sub(r"(?<![А-Яа-яЁё])-|-(?![А-Яа-яЁё+])", " ", t)   # одиночные дефисы → пауза-пробел
    return re.sub(r"\s+", " ", t).strip()
