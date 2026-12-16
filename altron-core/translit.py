"""Русский транслит → кириллица: «zakroy okna edge» → «закрой окна edge».

Собеседник часто пишет латиницей по-русски. Без перевода в кириллицу команды не распознаются, а мозг
думает, что с ним говорят по-английски. Английские фразы («close edge windows»), ссылки, названия программ
и всё с цифрами не трогаем.
"""
import re

# слова, которые оставляем как есть (программы, сервисы, термины)
KEEP = set("""
edge chrome firefox opera yandex claude chatgpt gpt openai github gitlab vercel netlify youtube telegram tg whatsapp
discord zoom skype spotify steam vs vscode code python java javascript js ts typescript react vue vite next node npm
pip git html css api ai pro desktop windows win word excel powerpoint notion figma google gmail gemini groq openrouter
ollama qwen haiku sonnet opus fable ultron altron pc usb wifi bluetooth ok okay app web site url pdf
""".split())

# частые английские слова: если их много — фраза английская, не трогаем
EN = set("""
the a an and or but if then is are was were be been am i you he she it we they me my your his her its our their
this that these those what which who whom whose when where why how all any both each few more most other some such
no not only own same so than too very can will just should now do does did done have has had having to of in on at
by for with about against between into through during before after above below from up down out off over under
again further once here there please open close make create show find play stop start set turn run give get go
new file folder window windows tab app hello hi thanks thank yes yeah sure good bad best better time today
tomorrow weather news song music video photo picture write read send message call help need want like know
""".split())

# типичные русские слова латиницей — признак транслита
RU = set("""
ya ty on ona oni my vy mne menya tebe tebya emu ego ee eyo nam vam im ih eto etot eta eti etu chto chto-to kak gde
kogda pochemu zachem skolko kto da net ne ni i v vo na s so k ko u o ob ot do po za iz pod nad pri bez dlya
privet poka spasibo pozhaluysta pojaluysta pozhalujsta davay day sdelay sozday otkroy zakroy vklyuchi vkluchi
vyklyuchi naydi naidi napishi otprav pokazhi pokaji postav ubery ubrat udali zapusti mozhesh mojesh mozhno mojno
nado nuzhno nujno hochu xochu budet seychas sejchas segodnya zavtra vchera ochen silno tupit eshe esche uzhe uje
tozhe toje tak tut tam vot nu dobav dobavit sdelat rabotu rabota okno okna vse vsyo vsё tolko
""".split())

MULTI = [("shch", "щ"), ("sch", "щ"), ("yo", "ё"), ("yu", "ю"), ("ya", "я"), ("ye", "е"), ("jo", "ё"), ("ju", "ю"),
         ("ja", "я"), ("zh", "ж"), ("kh", "х"), ("ch", "ч"), ("sh", "ш"), ("ts", "ц"), ("tz", "ц"),
         ("ay", "ай"), ("oy", "ой"), ("ey", "ей"), ("iy", "ий"), ("uy", "уй"), ("yy", "ый"), ("ii", "ий")]
SINGLE = {"a": "а", "b": "б", "v": "в", "g": "г", "d": "д", "e": "е", "z": "з", "i": "и", "j": "ж", "k": "к",
          "l": "л", "m": "м", "n": "н", "o": "о", "p": "п", "r": "р", "s": "с", "t": "т", "u": "у", "f": "ф",
          "h": "х", "x": "х", "c": "ц", "y": "ы", "w": "в", "q": "к", "'": "ь", "`": "ь"}
WORDS = {"eto": "это", "etot": "этот", "eta": "эта", "eti": "эти", "etu": "эту", "etom": "этом", "ekran": "экран",
         "da": "да", "net": "нет", "est": "есть", "silno": "сильно", "tolko": "только", "dobav": "добавь",
         "otprav": "отправь", "vse": "всё", "vsyo": "всё", "eshe": "ещё", "esche": "ещё", "mozhesh": "можешь",
         "mojesh": "можешь", "pozhaluysta": "пожалуйста", "pojaluysta": "пожалуйста", "pozhalujsta": "пожалуйста",
         "ubery": "убери", "ego": "его", "emu": "ему", "ee": "её", "eyo": "её", "ih": "их", "mneja": "меня", "kontext": "контекст", "tekst": "текст", "text": "текст"}

TOKEN = re.compile(r"[A-Za-z'`]+|[^A-Za-z'`]+")
CYR = re.compile(r"[а-яё]", re.I)


def _word(w: str) -> str:
    lw = w.lower()
    if lw in WORDS:
        return WORDS[lw]
    out, i = [], 0
    while i < len(lw):
        for a, b in MULTI:
            if lw.startswith(a, i):
                out.append(b)
                i += len(a)
                break
        else:
            out.append(SINGLE.get(lw[i], lw[i]))
            i += 1
    return "".join(out)


def is_translit(text: str) -> bool:
    t = (text or "").strip()
    if not t or CYR.search(t):
        return False
    words = [w.lower() for w in re.findall(r"[A-Za-z']+", t)]
    if not words:
        return False
    if len(words) == 1:
        return words[0] in RU or words[0] in WORDS
    plain = [w for w in words if w not in KEEP]
    if not plain:
        return False
    en = sum(w in EN for w in plain)
    ru = sum(w in RU or w in WORDS for w in plain)
    looks = sum(bool(re.search(r"(zh|kh|shch|ya$|yu|oy$|iy$|ay$|ey$|[^aeiou]j[^aeiouy]|nuj|uj|oj)", w)) for w in plain)
    return en / len(plain) < 0.34 and (ru + looks) >= max(1, len(plain) // 3)


def to_ru(text: str) -> str:
    """Если фраза — русский транслит, вернуть её кириллицей; иначе как есть."""
    if not is_translit(text):
        return text
    out = []
    for chunk in re.split(r"(\s+)", text):
        if not chunk or chunk.isspace() or re.search(r"://|[\d@\\/]|\w\.\w", chunk):
            out.append(chunk)                          # ссылки, файлы, числа — как есть
            continue
        for tok in TOKEN.findall(chunk):
            out.append(tok if not re.match(r"[A-Za-z'`]", tok) or tok.lower() in KEEP else _word(tok))
    return "".join(out)
