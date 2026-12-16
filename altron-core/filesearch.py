"""Поиск файлов и папок на ПК — по примерному имени и по содержимому.

Два источника:
  1) индекс Windows Search (служба WSearch) — мгновенно ищет и по имени, и ВНУТРИ документов
     (docx, pdf, txt, xlsx, pptx…), если Windows их проиндексировала;
  2) свой список имён файлов из папок пользователя — для нечёткого поиска: опечатки,
     транслит («otchet» ↔ «отчёт»), неправильная раскладка («jnxtn» → «отчет»), другие окончания.

parse_request(text) понимает фразу («найди документ, где написано про кокосовое масло»),
search(req) возвращает список находок, лучшие — первыми.
"""
import difflib
import logging
import os
import re
import string
import threading
import time
import zipfile
from pathlib import Path

log = logging.getLogger("altron.files")

HOME = Path(os.getenv("USERPROFILE") or Path.home())

# ---------------------------------------------------------------- типы файлов

KINDS = {
    "word": {".doc", ".docx", ".odt", ".rtf"},
    "excel": {".xls", ".xlsx", ".xlsm", ".csv", ".ods"},
    "ppt": {".ppt", ".pptx", ".odp"},
    "pdf": {".pdf"},
    "text": {".txt", ".md", ".log"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".svg", ".ico", ".tif", ".tiff"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v"},
    "audio": {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".wma", ".opus"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "code": {".py", ".js", ".ts", ".html", ".htm", ".css", ".json", ".java", ".c", ".cpp", ".cs", ".go",
             ".php", ".sql", ".sh", ".bat", ".ps1", ".fprg", ".ipynb"},
    "app": {".exe", ".msi", ".lnk", ".url"},
}
KINDS["doc"] = KINDS["word"] | KINDS["pdf"] | KINDS["text"] | KINDS["ppt"] | KINDS["excel"]
EXT_KIND = {e: k for k in ("word", "excel", "ppt", "pdf", "text", "image", "video", "audio", "archive", "code", "app")
            for e in KINDS[k]}
TEXT_EXT = KINDS["text"] | KINDS["code"] | {".csv", ".rtf"}

# слово во фразе → тип (порядок важен: «pdf-документ» → pdf, а не любой документ)
KIND_WORDS = [
    (r"папк\w*|директори\w*|каталог\w*|folder\w*", "folder"),
    (r"pdf\w*|пдф\w*|пдфк\w*", "pdf"),
    (r"ворд\w*|word\w*|вордовск\w*|docx?\b", "word"),
    (r"эксел\w*|эксель\w*|excel\w*|таблиц\w*|xlsx?\b", "excel"),
    (r"презентаци\w*|през\w*|пауэрпоинт\w*|powerpoint\w*|слайд\w*|pptx?\b", "ppt"),
    (r"фот\w*|фотк\w*|картинк\w*|изображени\w*|рисун\w*|скрин\w*|снимок|снимк\w*|image\w*|photo\w*|picture\w*", "image"),
    (r"видео\w*|видос\w*|ролик\w*|фильм\w*|запис\w* экрана|video\w*", "video"),
    (r"музык\w*|песн\w*|трек\w*|аудио\w*|mp3|голосов\w*|song\w*|music", "audio"),
    (r"архив\w*|zip\w*|рар\w*|rar\b", "archive"),
    (r"код\w*|скрипт\w*|исходник\w*", "code"),
    (r"установщик\w*|инсталлятор\w*|setup|exe\b|ярлык\w*", "app"),
    (r"документ\w*|текст\w*|docs?\b|document\w*", "doc"),
]
# эти слова тоже значат «документ», но они ещё и часть названия — из запроса их не убираем
DOC_DESCR = r"доклад\w*|реферат\w*|курсов\w*|конспект\w*|заметк\w*|эсс[еэ]\w*|сочинени\w*|домашк\w*|домашн\w* задани\w*"
KIND_NAMES = {"folder": "папки", "pdf": "PDF", "word": "документы Word", "excel": "таблицы", "ppt": "презентации",
              "image": "картинки", "video": "видео", "audio": "аудио", "archive": "архивы", "code": "файлы с кодом",
              "app": "программы", "doc": "документы", "text": "текстовые файлы"}

# где искать: «в загрузках», «на рабочем столе»…
PLACES = [
    (r"(?:на|с|со)\s+рабоч\w+\s+стол\w*|desktop", "Desktop"),
    (r"(?:в|из)\s+загрузк\w*|(?:в|из)\s+скачанн\w*|скачал\w*|скачанн\w*|downloads?", "Downloads"),
    (r"(?:в|из)\s+(?:мо\w+\s+)?документ(?:ах|ов)\b", "Documents"),
    (r"(?:в|из)\s+(?:мо\w+\s+)?(?:изображени|картинк)(?:ях|ах)\b", "Pictures"),
    (r"(?:в|из)\s+телеграм\w*|telegram", "Downloads/Telegram Desktop"),
]

# ---------------------------------------------------------------- что не индексируем

SKIP_DIRS = {
    "appdata", "venv", ".venv", "env", "node_modules", "__pycache__", "site-packages", "dist-packages",
    ".git", ".svn", ".hg", ".idea", ".vscode", ".cache", ".npm", ".nuget", ".gradle", ".m2", ".cargo",
    ".rustup", ".conda", "anaconda3", "miniconda3", "$recycle.bin", "system volume information",
    "windows", "program files", "program files (x86)", "programdata", "recovery", "msocache",
    "intel", "perflogs", "onedrivetemp", "temp", "tmp", ".android", ".gem", "go", "scoop",
}
# внутри проекта ULTRON — служебные тяжёлые папки
SKIP_PATHS = {str(HOME / "Ultron" / x).lower() for x in ("build", "runtime", "models", "dist", "downloads", "tools")}
NOISE_RE = re.compile(r"[\\/]\.[^\\/]+[\\/]|[\\/](appdata|venv|\.venv|node_modules|__pycache__|site-packages|\.git|\.vscode|\.cache|"
                      r"\$recycle\.bin|\.nuget|\.gradle|\.m2|\.cargo|ultron[\\/](build|runtime|models|dist|tools))([\\/]|$)",
                      re.I)
SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store", "ntuser.dat", "ntuser.ini"}


def scan_roots() -> list:
    """Папка пользователя + корни других дисков (D:\\, E:\\ …), кроме системного."""
    roots = [HOME]
    sysdrive = (os.getenv("SystemDrive") or "C:").upper()
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letter in enumerate(string.ascii_uppercase):
            if mask >> i & 1 and f"{letter}:" != sysdrive:
                p = Path(f"{letter}:\\")
                if ctypes.windll.kernel32.GetDriveTypeW(str(p)) == 3:   # 3 = обычный жёсткий диск
                    roots.append(p)
    except Exception:
        pass
    return roots


# ---------------------------------------------------------------- текст: нормализация, транслит, раскладка

TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ы": "y", "э": "e", "ю": "yu", "я": "ya",
    "ь": "", "ъ": "",
}
LAT2RU = [("sch", "щ"), ("shch", "щ"), ("zh", "ж"), ("kh", "х"), ("ts", "ц"), ("ch", "ч"), ("sh", "ш"),
          ("yu", "ю"), ("ya", "я"), ("yo", "ё"), ("ye", "е"), ("oo", "у"), ("ee", "и"), ("ph", "ф"), ("th", "т"),
          ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "х"),
          ("i", "и"), ("j", "дж"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"),
          ("q", "к"), ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("w", "в"), ("x", "кс"),
          ("y", "й"), ("z", "з")]
EN_KEYS = "qwertyuiop[]asdfghjkl;'zxcvbnm,."
RU_KEYS = "йцукенгшщзхъфывапролджэячсмитьбю"
EN2RU = str.maketrans(EN_KEYS, RU_KEYS)
RU2EN = str.maketrans(RU_KEYS, EN_KEYS)

ENDINGS = sorted("""ами ями ого его ому ему ыми ими ая яя ую юю ой ей ий ый ые ие ое ов ев ах ях ам ям ом ем ешь ет ут ют
ит ат ят ть ка ки ку ке кой а я у ю ы и е о ь""".split(), key=len, reverse=True)


def norm(s: str) -> str:
    s = s.lower().replace("ё", "е")
    s = re.sub(r"[_\-.+()\[\]{},;!@#$%^&=~`'\"«»]+", " ", s)
    s = re.sub(r"(?<=[a-zа-я])(?=\d)|(?<=\d)(?=[a-zа-я])", " ", s)   # «отчет2024» → «отчет 2024»
    return re.sub(r"\s+", " ", s).strip()


def stem(w: str) -> str:
    """Грубо обрезаем окончание: «курсовую» → «курсов», «презентации» → «презентаци»."""
    if not re.search(r"[а-я]", w) or len(w) <= 4:
        return w
    for e in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 4:
            return w[: -len(e)]
    return w


def to_lat(w: str) -> str:
    return "".join(TRANSLIT.get(ch, ch) for ch in w)


def to_ru(w: str) -> str:
    out, i = [], 0
    while i < len(w):
        for a, b in LAT2RU:
            if w.startswith(a, i):
                out.append(b)
                i += len(a)
                break
        else:
            out.append(w[i])
            i += 1
    return "".join(out)


# частые слова: имя файла нередко английское, а говорим по-русски
SYN = {
    "игр": "game games", "домашк": "homework hw", "домашн": "homework", "дз": "homework hw", "фот": "photo img",
    "картинк": "image img pic", "скрин": "screenshot screen", "отчет": "report otchet",
    "резюм": "resume cv", "договор": "contract dogovor", "счет": "invoice schet", "проект": "project",
    "презентаци": "presentation", "музык": "music", "песн": "song music", "видео": "video", "загрузк": "downloads",
    "документ": "document doc docs", "работ": "work", "учеб": "study school", "школ": "school",
    "урок": "lesson", "задани": "task assignment", "тест": "test", "экзамен": "exam", "сайт": "site web",
    "магазин": "shop store market", "шахмат": "chess shaxmat", "крестики": "tic tac toe", "пицц": "pizza",
    "книг": "book", "эсс": "essay", "сочинени": "essay", "чтени": "reading", "письм": "writing letter",
    "диаграмм": "diagram", "фильм": "movie film", "установщик": "setup installer", "чек": "receipt",
    "паспорт": "passport", "рисун": "art drawing", "проц": "process",
}
EN_SYN = {}
for _ru, _en in SYN.items():
    for _w in _en.split():
        EN_SYN.setdefault(_w, _ru)


def variants(word: str) -> set:
    """Как ещё могло быть записано слово в имени файла."""
    w = word.lower().replace("ё", "е")
    v = {w, stem(w)}
    if re.search(r"[а-я]", w):
        v.add(to_lat(stem(w)))
        if not re.search(r"[a-z]", w):
            flip = w.translate(RU2EN)              # набрано в русской раскладке вместо английской
            if re.fullmatch(r"[a-z]+", flip):
                v.add(flip)
    elif re.fullmatch(r"[a-z]+", w):
        v.add(stem(to_ru(w)))
        flip = w.translate(EN2RU)                  # «jnxtn» → «отчет»
        if re.fullmatch(r"[а-я]+", flip):
            v.add(stem(flip))
    for k, en in SYN.items():                      # «игры» → games
        if w.startswith(k):
            v.update(en.split())
    if w in EN_SYN:
        v.add(EN_SYN[w])
    return {x for x in v if len(x) >= 2}


# ---------------------------------------------------------------- разбор фразы

FIND_VERB = r"(?:найди|найдите|найти|поищи|поищите|ищи|отыщи|разыщи|покажи|покажите|выведи|где|find|search|locate|show)"
OPEN_VERB = r"(?:открой|откройте|открыть|запусти|включи|open)"
HARD_KINDS = {"folder", "pdf", "word", "excel", "ppt", "archive", "doc", "app", "code", "image"}
ONLINE_HINT = re.compile(r"(в интернете|в гугле|в сети|в браузере|на ютубе|в ютубе|онлайн|online|google)")
RECENT_RE = r"\b(?:недавн\w*|последн\w*|самы\w*|нов\w+|свеж\w*|recent|latest|newest|last)\b"
LOCAL_HINT = re.compile(r"\b(на (компьютере|компе|пк|ноуте|ноутбуке|диске|рабочем столе)|у меня|мо[йияюе]|моих|"
                        r"в загрузк\w*|в документах|в папке|скачанн\w*|скачал\w*|сохран[её]н\w*|on (my )?(pc|computer))\b")
CONTENT_RE = re.compile(
    r"\b(?:где|в котор\w+|котор\w+)\s+(?:было\s+|есть\s+|был\s+)?(?:написано|говорится|сказано|упоминается|"
    r"встречается|есть|было|пишется|речь идет|речь ид[её]т|описан\w*|рассказ\w*)\s*(?:про|о|об|насчет|что)?\s+(.+)"
    r"|\b(?:со словами|со словом|с текстом|с фразой|содержащ\w+|содержит|с содержимым|по содержимому|внутри)\s+(.+)"
    r"|\b(?:про|насчет|на тему|по теме|об|о)\s+(.+)"
    r"|\b(?:about|containing|with text|that says)\s+(.+)")
NAME_RE = re.compile(r"\b(?:под названием|с названием|с именем|который называется|которая называется|"
                     r"которое называется|называется|назван\w*|имя|named|called)\s+(.+)")
TIME_WORDS = [
    (r"сегодняшн\w*|сегодня|today", 1),
    (r"вчерашн\w*|вчера|yesterday", 2),
    (r"на этой неделе|за неделю", 7),
    (r"в этом месяце|за месяц", 31),
]
STOP = set("""найди найдите найти поищи поищите ищи отыщи разыщи покажи покажите выведи где лежит лежат находится
находятся есть был была было были у меня мне мой моя мое мои моих мою моего моей мы я ты пожалуйста пж плиз
на в во из с со к по для и или а но что чтобы как какой какая какое какие тот та то те этот эта это эти там тут
файл файлы файла файлов файлик файлики папка папку папки папок папочку документ документы документа документов
компьютере компе пк ноуте ноутбуке диске нем ней них его ее их можешь можете мог могла бы нужен нужна нужно надо
который которая которое которые называется названием названый называемый примерно вроде типа как-то что-то где-то
кажется помню помнишь вспомни там такой такая такие такое один одна одно какой-то какая-то какое-то
find search show me my the a an file files folder document please where is are open открой открыть открою
сохраненный сохранила сохранил скачанный скачал скачала все всё весь вся самый самая самое самые самую
буду будь можна можно можешь можете сможешь сможете меня помоги помогите помочь нужно надо хочу хотел хотела
ли давай давайте срочно быстро плиз поищи поискать ищу ищем найдешь найдете отыскать разыскать тот""".split())


def parse_request(text: str):
    """Фраза → {"query", "content", "kind", "place", "days", "open"} или None, если это не поиск файла."""
    t = text.lower().replace("ё", "е").strip(" .!?")
    t = re.sub(r"^(альтрон|ультрон|ultron|altron)[,\s]+", "", t)
    has_find = re.match(rf"^(?:а\s+|слушай\s+|ну\s+)?(?:{FIND_VERB}|{OPEN_VERB})\b", t) or \
        re.search(r"\bгде\s+(?:у меня\s+)?(?:лежит|лежат|находится|находятся|сохранен\w*|файл|папк)", t) or \
        re.search(r"\b(?:нужен|нужна|нужно|хочу найти|не могу найти|потерял\w*)\b", t) or \
        re.search(r"\b(?:найти|найди|найдешь|найдете|поищи|поискать|поищешь|ищу|ищем|отыскать|разыскать|"
                  r"find|search)\b", t)          # «можешь найти мне файл», «нужно найти файл» — глагол не в начале
    if not has_find or ONLINE_HINT.search(t):
        return None
    is_open = bool(re.match(rf"^(?:{OPEN_VERB})\b", t))
    kind = None
    for pat, k in KIND_WORDS:
        if re.search(rf"\b(?:{pat})", t):
            kind = k
            break
    if not kind and re.search(rf"\b(?:{DOC_DESCR})", t):
        kind = "doc"
    explicit_file = re.search(r"\b(файл\w*|папк\w*|документ\w*|file|folder)\b", t)
    if not explicit_file and not (kind in HARD_KINDS and kind != "code") and not (kind and LOCAL_HINT.search(t)):
        return None
    if is_open and not explicit_file and kind not in ("folder", "doc", "pdf", "word", "excel", "ppt"):
        return None

    place = None
    for pat, p in PLACES:
        if re.search(pat, t):
            place = p
            t = re.sub(pat, " ", t)
            break
    days = None
    for pat, d in TIME_WORDS:
        if re.search(rf"\b(?:{pat})\b", t):
            days = d
            t = re.sub(rf"\b(?:{pat})\b", " ", t)
            break

    recent = bool(re.search(RECENT_RE, t))       # «последние», «самую новую» — сортируем по дате
    t = re.sub(RECENT_RE, " ", t)
    content = ""
    name_part = t
    m = NAME_RE.search(t)
    if m:
        name_part = m.group(1)
    m = CONTENT_RE.search(t)
    if m and not NAME_RE.search(t[: m.start()] if m else ""):
        content = next(g for g in m.groups() if g)
        name_part = t[: m.start()] if not NAME_RE.search(t) else name_part
    loose = bool(m and m.group(3))               # «про X» — это может быть и в названии, и в тексте
    content = _clean_words(content)
    query = _clean_words(name_part)
    if content and query == content:
        query = ""
    if loose and not query:
        query = content
    return {"query": query, "content": content, "kind": kind, "place": place, "days": days, "open": is_open,
            "recent": recent}


def _clean_words(s: str) -> str:
    s = re.sub(r"[«»\"',.!?:;]", " ", s or "")
    for pat, _ in KIND_WORDS:
        s = re.sub(rf"\b(?:{pat})", " ", s)
    words = [w for w in s.split() if w not in STOP and not re.fullmatch(r"(?:\d+|[а-яa-z])", w) or re.fullmatch(r"\d{2,}", w)]
    return " ".join(words).strip()


# ---------------------------------------------------------------- свой список имён

class NameIndex:
    """Имена всех файлов в папках пользователя (в памяти). Обновляется в фоне раз в 10 минут."""
    MAX_ITEMS = 400_000
    TTL = 600

    def __init__(self):
        self.items = []          # (norm_name, path, is_dir, mtime, size)
        self.built = 0.0
        self._lock = threading.Lock()
        self._building = False

    def ensure(self, wait: float = 8.0):
        if self.items and time.time() - self.built < self.TTL:
            return
        if not self._building:
            self._building = True
            threading.Thread(target=self._build, name="file-index", daemon=True).start()
        if not self.items:                  # первый раз — немного ждём
            t0 = time.time()
            while self._building and time.time() - t0 < wait:
                time.sleep(0.05)

    def _build(self):
        t0 = time.time()
        items = []
        try:
            for root in scan_roots():
                self._walk(str(root), items, depth=0)
                if len(items) >= self.MAX_ITEMS:
                    break
        except Exception:
            log.exception("file index failed")
        with self._lock:
            self.items, self.built = items, time.time()
        self._building = False
        log.info("file index: %d items in %.1f s", len(items), time.time() - t0)

    def _walk(self, d: str, out: list, depth: int):
        if depth > 14 or len(out) >= self.MAX_ITEMS or d.lower() in SKIP_PATHS:
            return
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            return
        for e in entries:
            name = e.name
            low = name.lower()
            try:
                if e.is_dir(follow_symlinks=False):
                    if low in SKIP_DIRS or low.startswith((".", "$")) or (hasattr(e, "is_junction") and e.is_junction()):
                        continue
                    st = e.stat(follow_symlinks=False)
                    out.append((norm(name), e.path, True, st.st_mtime, 0))
                    self._walk(e.path, out, depth + 1)
                elif low not in SKIP_NAMES and not low.startswith((".", "ntuser", "~$")):
                    st = e.stat(follow_symlinks=False)
                    out.append((norm(os.path.splitext(name)[0]), e.path, False, st.st_mtime, st.st_size))
            except OSError:
                continue

    def snapshot(self):
        with self._lock:
            return self.items


INDEX = NameIndex()


def warmup():
    """Строим список имён заранее, чтобы первый поиск был быстрым."""
    INDEX.ensure(wait=0)


# ---------------------------------------------------------------- оценка совпадения имени

def _word_score(qvars: set, tokens: list, joined: str) -> float:
    best = 0.0
    for q in qvars:
        if len(q) >= 3 and q in joined.replace(" ", ""):
            best = max(best, 0.92)
        for tok in tokens:
            if tok == q:
                return 1.0
            if tok.startswith(q) and len(q) >= 2:
                best = max(best, 0.95 if len(q) >= 3 else 0.7)
            elif len(q) >= 4 and len(tok) >= 3:
                sm = difflib.SequenceMatcher(None, q, tok[: len(q) + 2])
                if sm.real_quick_ratio() >= 0.7 and sm.quick_ratio() >= 0.7:
                    r = sm.ratio()
                    if r >= 0.72:
                        best = max(best, r * 0.85)
    return best


def name_score(qwords: list, name: str) -> float:
    """0…1: насколько имя файла похоже на запрос (каждое слово запроса ищем среди слов имени)."""
    if not qwords:
        return 0.0
    tokens = name.split()
    if not tokens:
        return 0.0
    total = 0.0
    for qv in qwords:
        s = _word_score(qv, tokens, name)
        if s == 0 and len(qwords) == 1:
            return 0.0
        total += s
    score = total / len(qwords)
    # бонус коротким именам: «отчет» точнее, чем «отчет старый копия 3 финал»
    if score > 0.5:
        score += 0.05 * (1 - min(len(tokens), 8) / 8)
    return min(score, 1.0)


# ---------------------------------------------------------------- индекс Windows Search

def _sql_escape(s: str) -> str:
    return s.replace("'", "''").replace('"', "")


def windows_search(terms: list, content: bool, kind: str | None, scope: str, top: int = 60) -> list:
    """Запрос к индексу Windows. Возвращает [(path, rank, is_dir)]. Если служба недоступна — []."""
    if not terms:
        return []
    try:
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
    except Exception as e:
        log.debug("comtypes unavailable: %s", e)
        return []
    out = []
    conn = None
    try:
        conn = comtypes.client.CreateObject("ADODB.Connection")
        conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
        conds = []
        for t in terms:
            t = _sql_escape(t)
            if not t:
                continue
            if content:
                conds.append(f"CONTAINS(*,'\"{t}*\"')")
            else:
                conds.append(f"(CONTAINS(System.FileName,'\"{t}*\"') OR System.FileName LIKE '%{t}%')")
        if not conds:
            return []
        joiner = " AND " if content else " OR "
        where = f"SCOPE='file:{scope}' AND (" + joiner.join(conds) + ")"
        if kind == "folder":
            where += " AND System.Kind = 'folder'"
        q = (f"SELECT TOP {top} System.ItemUrl, System.Search.Rank, System.Kind FROM SYSTEMINDEX "
             f"WHERE {where} ORDER BY System.Search.Rank DESC")
        rs = comtypes.client.CreateObject("ADODB.Recordset")
        rs.Open(q, conn)
        while not rs.EOF:
            url = rs.Fields.Item(0).Value or ""
            rank = rs.Fields.Item(1).Value or 0
            kinds = rs.Fields.Item(2).Value or ()
            if url.lower().startswith("file:"):
                p = url[5:].lstrip("/").replace("/", "\\")
                out.append((p, int(rank), "folder" in [str(k).lower() for k in (kinds or ())]))
            rs.MoveNext()
        rs.Close()
    except Exception as e:
        log.info("windows search failed: %s", e)
    finally:
        try:
            if conn is not None:
                conn.Close()
        except Exception:
            pass
    return out


# ---------------------------------------------------------------- отрывок текста

def snippet(path: str, words: list, width: int = 90) -> str:
    """Короткий кусок текста вокруг найденного слова (для txt/кода и docx/pptx/xlsx)."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if os.path.getsize(path) > 15_000_000:
            return ""
        if ext in TEXT_EXT:
            with open(path, "rb") as f:
                raw = f.read(2_000_000)
            text = None
            for enc in ("utf-8", "cp1251"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            text = text or raw.decode("utf-8", "ignore")
        elif ext in (".docx", ".pptx", ".xlsx"):
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if n == "word/document.xml" or n.startswith("ppt/slides/slide")
                         or n == "xl/sharedStrings.xml"]
                text = " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in names[:60])
        else:
            return ""
    except Exception:
        return ""
    flat = re.sub(r"\s+", " ", text)
    low = flat.lower().replace("ё", "е")
    for w in words:
        i = low.find(w.lower())
        if i >= 0:
            a = max(0, i - width // 2)
            b = min(len(flat), i + len(w) + width // 2)
            return ("…" if a else "") + flat[a:b].strip() + ("…" if b < len(flat) else "")
    return ""


def content_scan(words: list, candidates: list, limit_s: float = 4.0) -> list:
    """Запасной поиск внутри файлов (если индекс Windows ничего не дал): txt, код, docx, pptx, xlsx."""
    t0 = time.time()
    hits = []
    for _, path, is_dir, mtime, size in candidates:
        if is_dir or size > 5_000_000:
            continue
        ext = os.path.splitext(path)[1].lower()
        if ext not in TEXT_EXT and ext not in (".docx", ".pptx", ".xlsx"):
            continue
        sn = snippet(path, words)
        if sn and all(w.lower() in sn.lower() or _contains(path, w) for w in words[1:]):
            hits.append((path, sn))
        if time.time() - t0 > limit_s or len(hits) >= 30:
            break
    return hits


def _contains(path: str, w: str) -> bool:
    return bool(snippet(path, [w], width=10))


# ---------------------------------------------------------------- основной поиск

def _place_dir(place: str | None) -> Path | None:
    if not place:
        return None
    if place == "Desktop":
        for p in (HOME / "Desktop", HOME / "OneDrive" / "Desktop", HOME / "OneDrive" / "Рабочий стол"):
            if p.exists():
                return p
    return HOME / place


def _kind_of(path: str, is_dir: bool) -> str:
    if is_dir:
        return "folder"
    return EXT_KIND.get(os.path.splitext(path)[1].lower(), "file")


def _kind_ok(path: str, is_dir: bool, kind: str | None) -> bool:
    if not kind:
        return True
    if kind == "folder":
        return is_dir
    if is_dir:
        return False
    return os.path.splitext(path)[1].lower() in KINDS.get(kind, set())


def search(req: dict, limit: int = 8) -> list:
    """Ищет файлы по разобранной фразе. Возвращает список словарей, лучшие первыми."""
    t0 = time.time()
    query, content = req.get("query", ""), req.get("content", "")
    kind, days = req.get("kind"), req.get("days")
    pdir = _place_dir(req.get("place"))
    pref = (str(pdir).lower().rstrip("\\") + "\\") if pdir else None
    since = time.time() - days * 86400 if days else None

    qtokens = [w for w in norm(query).split() if w]
    qwords = [variants(w) for w in qtokens]
    ctokens = [stem(w) for w in norm(content).split() if w]

    found = {}   # path -> {"score", "is_dir", "snippet", "how"}

    def add(path, score, is_dir, how, sn=""):
        if NOISE_RE.search(path) or os.path.basename(path).lower() in SKIP_NAMES:
            return
        if pref and not path.lower().startswith(pref):
            return
        if not _kind_ok(path, is_dir, kind):
            return
        cur = found.get(path)
        if cur:
            cur["score"] = min(1.0, max(cur["score"], score) + 0.08)   # совпало и по имени, и по тексту
            cur["how"] = cur["how"] | {how}
            cur["snippet"] = cur["snippet"] or sn
        else:
            found[path] = {"score": score, "is_dir": is_dir, "how": {how}, "snippet": sn}

    scope = str(pdir or HOME).replace("\\", "/")

    # 1) по содержимому — через индекс Windows
    if ctokens:
        for path, rank, is_dir in windows_search(ctokens, True, kind, scope):
            add(path, 0.55 + min(rank, 1000) / 1000 * 0.4, is_dir, "content")
    # 2) по имени — индекс Windows (точные подстроки) …
    if qtokens:
        terms = sorted({stem(w) for w in qtokens} | {v for vs in qwords for v in vs if len(v) >= 3})[:12]
        for path, rank, is_dir in windows_search(terms, False, kind, scope):
            sc = name_score(qwords, norm(os.path.splitext(os.path.basename(path))[0] if not is_dir
                                         else os.path.basename(path)))
            if sc >= 0.45:
                add(path, sc, is_dir, "name")
        # 2б) …и свой нечёткий поиск (опечатки, транслит, раскладка)
        INDEX.ensure()
        for nm, path, is_dir, mtime, size in INDEX.snapshot():
            if pref and not path.lower().startswith(pref):
                continue
            sc = name_score(qwords, nm)
            if sc >= 0.55:
                add(path, sc, is_dir, "name")
        # слова запроса могли быть и о содержимом («найди файл кокосовое масло»)
        if not found or max(v["score"] for v in found.values()) < 0.75:
            for path, rank, is_dir in windows_search([stem(w) for w in qtokens], True, kind, scope):
                add(path, 0.45 + min(rank, 1000) / 1000 * 0.35, is_dir, "content")
    # 3) по тексту — запасной путь, если индекс Windows молчит
    if ctokens and not any("content" in v["how"] for v in found.values()):
        INDEX.ensure()
        cands = [it for it in INDEX.snapshot() if not pref or it[1].lower().startswith(pref)]
        cands.sort(key=lambda it: -it[3])
        for path, sn in content_scan(ctokens, cands):
            add(path, 0.7, False, "content", sn)
    # 4) запроса нет — только тип / место / время: «последние скачанные pdf»
    if not qtokens and not ctokens:
        INDEX.ensure()
        for nm, path, is_dir, mtime, size in INDEX.snapshot():
            if pref and os.path.dirname(path).lower() + "\\" != pref and not (kind and path.lower().startswith(pref)):
                continue
            if since and mtime < since:
                continue
            if not pref and not kind and not since and not req.get("recent"):
                continue
            add(path, 0.5, is_dir, "recent")

    # дата и сортировка
    res = []
    for path, v in found.items():
        try:
            st = os.stat(path)
        except OSError:
            continue
        if since and st.st_mtime < since:
            continue
        age_days = max(0.0, (time.time() - st.st_mtime) / 86400)
        fresh = 0.04 * (1 / (1 + age_days / 30))                # чуть выше — недавние
        res.append({"path": path, "name": os.path.basename(path) or path, "dir": os.path.dirname(path),
                    "is_dir": v["is_dir"] or os.path.isdir(path), "kind": _kind_of(path, v["is_dir"]),
                    "size": 0 if v["is_dir"] else st.st_size, "mtime": st.st_mtime,
                    "score": round(v["score"] + fresh, 3), "how": sorted(v["how"]), "snippet": v["snippet"]})
    if (not qtokens and not ctokens) or req.get("recent"):
        res.sort(key=lambda r: -r["mtime"])
    else:
        res.sort(key=lambda r: (-r["score"], -r["mtime"]))
    res = res[:limit]
    words = [w for w in (ctokens or [stem(w) for w in qtokens])]
    for r in res:
        if not r["snippet"] and words and "content" in r["how"]:
            r["snippet"] = snippet(r["path"], words)
    log.info("file search %r → %d results in %.2f s", req, len(res), time.time() - t0)
    return res


# ---------------------------------------------------------------- представление

MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
FOLDER_RU = {"desktop": "Рабочий стол", "downloads": "Загрузки", "documents": "Документы", "pictures": "Изображения",
             "music": "Музыка", "videos": "Видео", "onedrive": "OneDrive"}


def pretty_dir(d: str) -> str:
    """«C:\\Users\\Имя\\Downloads\\Telegram Desktop» → «Загрузки › Telegram Desktop»."""
    try:
        rel = Path(d).relative_to(HOME)
        parts = list(rel.parts)
        if parts:
            parts[0] = FOLDER_RU.get(parts[0].lower(), parts[0])
        return " › ".join(parts) or "Папка пользователя"
    except ValueError:
        return d


def human_size(n: int) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}".replace(".0 ", " ")
        n /= 1024
    return ""


def human_date(ts: float) -> str:
    lt, now = time.localtime(ts), time.localtime()
    if lt.tm_year == now.tm_year and lt.tm_yday == now.tm_yday:
        return "сегодня, " + time.strftime("%H:%M", lt)
    if lt.tm_year == now.tm_year and lt.tm_yday == now.tm_yday - 1:
        return "вчера, " + time.strftime("%H:%M", lt)
    s = f"{lt.tm_mday} {MONTHS[lt.tm_mon - 1]}"
    return s if lt.tm_year == now.tm_year else f"{s} {lt.tm_year}"


def public(items: list) -> list:
    """То, что уходит в интерфейс."""
    return [{"n": i + 1, "path": r["path"], "name": r["name"], "where": pretty_dir(r["dir"]), "kind": r["kind"],
             "size": "" if r["is_dir"] else human_size(r["size"]), "date": human_date(r["mtime"]),
             "snippet": r["snippet"][:220], "by": "content" if r["how"] == ["content"] else "name"}
            for i, r in enumerate(items)]


# ---------------------------------------------------------------- последние результаты (для «открой второй»)

_last = {"items": [], "ts": 0.0}
_allowed: dict = {}          # путь → когда показан (открывать можно только показанное)

ORDINALS = {"перв": 1, "втор": 2, "трет": 3, "четверт": 4, "пят": 5, "шест": 6, "седьм": 7, "восьм": 8,
            "один": 1, "два": 2, "три": 3, "четыре": 4, "first": 1, "second": 2, "third": 3, "last": -1, "последн": -1}


def remember(items: list):
    _last["items"], _last["ts"] = items, time.time()
    now = time.time()
    for r in items:
        _allowed[r["path"]] = now
    for p in [p for p, ts in _allowed.items() if now - ts > 3600]:
        _allowed.pop(p, None)


def last_items(max_age: float = 900) -> list:
    return _last["items"] if time.time() - _last["ts"] < max_age else []


def pick_request(text: str):
    """«открой второй», «открой его», «покажи третий в папке» → (номер, в_папке) или None."""
    if not last_items():
        return None
    t = text.lower().replace("ё", "е").strip(" .!?")
    t = re.sub(r"^(альтрон|ультрон|ultron|altron)[,\s]+", "", t)
    m = re.match(r"^(?:открой|открыть|запусти|покажи|покажите|выбери|давай|open|show)\s+(?:мне\s+)?(.*)$", t) or \
        re.match(r"^(?:номер\s+)?(\d+|перв\w*|втор\w*|трет\w*|четверт\w*|пят\w*|последн\w*)$", t)
    if not m:
        return None
    rest = m.group(1).strip()
    reveal = bool(re.search(r"(в папке|в проводнике|где лежит|папку с ним|папку где|folder|in explorer)", rest))
    rest = re.sub(r"(в папке|в проводнике|где лежит|папку с ним|папку где|in (the )?folder|in explorer)", "", rest).strip()
    rest = re.sub(r"^(номер|вариант|под номером|файл|документ|папку|number)\s*", "", rest).strip()
    rest = re.sub(r"\s+(файл|документ|вариант|папку|из списка|one)$", "", rest).strip()
    n = None
    d = re.fullmatch(r"(\d+)", rest)
    if d:
        n = int(d.group(1))
    else:
        for k, v in ORDINALS.items():
            if re.fullmatch(rf"{k}\w*", rest):      # только «второй», а не «последние скачанные pdf»
                n = v
                break
        if n is None and re.fullmatch(r"(его|ее|её|это|этот|этот файл|эту|эту папку|it|this|this one|файл|)", rest):
            n = 1 if len(last_items()) == 1 or rest else None
    if n is None:
        return None
    items = last_items()
    if n == -1:
        n = len(items)
    if not 1 <= n <= len(items):
        return ("bad", n)
    return (n, reveal)


def open_path(path: str, reveal: bool = False) -> bool:
    """Открыть файл/папку (или показать в проводнике). Только то, что ассистент сам показал."""
    if path not in _allowed or not os.path.exists(path):
        return False
    import subprocess
    if reveal:
        subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])
    else:
        os.startfile(path)
    return True


# ---------------------------------------------------------------- ответ словами

def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def describe(req: dict) -> str:
    bits = []
    if req.get("query"):
        bits.append(f"«{req['query']}»")
    if req.get("content"):
        bits.append(f"с текстом «{req['content']}»")
    if req.get("kind"):
        bits.insert(0, KIND_NAMES.get(req["kind"], ""))
    return " ".join(b for b in bits if b) or "файлы"
