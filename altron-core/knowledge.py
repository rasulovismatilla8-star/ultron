"""Офлайн-знания ALTRON: полная русская Википедия (файл models/wiki/*.zim, ~17 ГБ, 2 млн статей).

Как работает:
1. Из вопроса выделяется тема («что такое чёрная дыра» → «чёрная дыра»).
2. Поиск по заголовкам статей и полнотекстовый поиск внутри архива (за доли секунды, без интернета).
3. Текст 2–3 лучших статей отдаётся нейросети — она отвечает точными фактами и помечает теории.
"""
import html
import logging
import re
import threading
from pathlib import Path

import config

log = logging.getLogger("altron.knowledge")

_archive = None
_lock = threading.Lock()

# вопросы «на знание»
KNOW_RE = re.compile(
    r"(что так(ое|ая|ой)|кто так(ой|ая|ие)|кто (был|была|были|изобрёл|изобрел|открыл|написал|создал|придумал)|"
    r"что (значит|означает)|почему|зачем|как (работает|устроен\w*|появил\w*|образу\w*|возник\w*)|"
    r"расскажи (мне )?(о|об|про)|объясни|когда (был|была|было|были|произош\w*|началась|закончилась|родился|умер)|"
    r"где (находится|расположен\w*)|сколько (лет|весит|жителей|людей|километров|стоит)|столиц\w*|история|"
    r"в каком году|что известно|какой (самый|высоты|длины)|какая (самая|высота|длина)|определени\w*|"
    r"what is|who (is|was)|why|how does|tell me about|explain)", re.I)

_STRIP = re.compile(
    r"^(а\s+)?(скажи|расскажи|объясни|подскажи|напомни)?\s*(мне\s+)?(пожалуйста\s+)?"
    r"(что так(ое|ая|ой)|кто так(ой|ая|ие)|что (значит|означает)|(о|об|про)\b|что известно (о|об|про)|"
    r"что ты знаешь (о|об|про)|what is|who (is|was)|tell me about)?\s*", re.I)


def zim_path():
    """Файл Википедии: путь из .env (WIKI_PATH) или папка models/wiki рядом с программой."""
    cands = []
    if config.get("WIKI_PATH"):
        w = Path(config.get("WIKI_PATH"))
        cands += [w] if w.suffix == ".zim" else sorted(w.glob("*.zim")) if w.exists() else []
    d = config.ROOT / "models" / "wiki"
    cands += sorted(d.glob("*.zim")) if d.exists() else []
    for p in cands:
        if not Path(str(p) + ".parts").exists():  # ещё качается
            return p
    return None


def available() -> bool:
    return zim_path() is not None


def archive():
    global _archive
    with _lock:
        if _archive is None:
            p = zim_path()
            if not p:
                return None
            from libzim.reader import Archive
            _archive = Archive(str(p))
            log.info("wikipedia opened: %s, %d articles", p.name, _archive.article_count)
        return _archive


def is_knowledge_question(text: str) -> bool:
    return bool(KNOW_RE.search(text))


def topic_of(text: str) -> str:
    t = text.strip().rstrip("?.!").strip()
    t = _STRIP.sub("", t)
    return t.strip(" ,—-") or text.strip()


def _clean_html(raw: str, limit: int) -> str:
    raw = re.sub(r"(?is)<(script|style|table|sup|figure|nav|footer)[^>]*>.*?</\1>", " ", raw)
    paras = re.findall(r"(?is)<(?:p|li|h2|h3)[^>]*>(.*?)</(?:p|li|h2|h3)>", raw)
    out = []
    for p in paras:
        t = html.unescape(re.sub(r"<[^>]+>", "", p))
        t = re.sub(r"\s+", " ", t).strip()
        if len(t) > 30:
            out.append(t)
        if sum(len(x) for x in out) > limit:
            break
    return " ".join(out)[:limit]


def _read(a, path: str, limit: int):
    try:
        e = a.get_entry_by_path(path)
        if e.is_redirect:
            e = e.get_redirect_entry()
        item = e.get_item()
        if "html" not in item.mimetype:
            return None
        return {"title": e.title, "text": _clean_html(bytes(item.content).decode("utf-8", "ignore"), limit)}
    except Exception as ex:
        log.debug("read %s failed: %s", path, ex)
        return None


STOP = set("а и в во на о об про по к ко с со у за из от до для как какой какая какое какие самый самая самое "
           "самые что кто где когда почему зачем это эта этот ли же бы мне ты я мы есть был была было были "
           "the a an of in on is are was what who why how".split())


def short_query(q: str) -> str:
    words = [w for w in re.findall(r"[\w-]+", q.lower()) if w not in STOP]
    return " ".join(words)


def search(query: str, n: int = 3, limit: int = 2200) -> list:
    res = _search(query, n, limit)
    if not res:
        sq = short_query(query)
        if sq and sq != query.lower():
            res = _search(sq, n, limit)
    return res


def _search(query: str, n: int = 3, limit: int = 2200) -> list:
    """[{title, text}] — лучшие статьи по запросу."""
    a = archive()
    if a is None:
        return []
    from libzim.search import Query, Searcher
    from libzim.suggestion import SuggestionSearcher
    paths = []
    try:  # 1) совпадение по названию статьи — самое точное
        sug = SuggestionSearcher(a).suggest(query)
        paths += [getattr(x, "path", x) for x in sug.get_results(0, 2)]
    except Exception as e:
        log.debug("suggest failed: %s", e)
    try:  # 2) полнотекстовый поиск (результаты — объекты SearchResult, берём из них путь)
        res = Searcher(a).search(Query().set_query(query))
        for r in res.get_results(0, n + 2):
            p = getattr(r, "path", r)
            if p not in paths:
                paths.append(p)
    except Exception as e:
        log.debug("fulltext failed: %s", e)
    out, seen = [], set()
    for p in paths:
        art = _read(a, p, limit if not out else limit // 2)
        if art and art["text"] and art["title"] not in seen:
            seen.add(art["title"])
            out.append(art)
        if len(out) >= n:
            break
    log.info("wiki search %r -> %s", query, [x["title"] for x in out])
    return out


def build_context(arts: list) -> str:
    return "\n\n".join(f"[Википедия: {a['title']}]\n{a['text']}" for a in arts)


# ================================================================ документация по программированию (DevDocs)
# 243 набора документации (Python, JavaScript, HTML, CSS, Git, SQL…) в формате ZIM — %LOCALAPPDATA%\ALTRON\devdocs.
# Всё на английском: ассистент читает документацию и отвечает по-русски.

import os  # noqa: E402

_docs: dict = {}
_docs_lock = threading.Lock()

# Вопрос про программирование?
CODE_RE = re.compile(
    r"(```|\bdef |\bclass |\bimport |\bfunction\b|=>|\bconst |\blet |\bvar |\bprint\(|console\.log|traceback|"
    r"\w+Error\b|exception|\bsyntax|\bnpm\b|\bpip\b|\bgit\b|\bsql\b|\bapi\b|\bhtml\b|\bcss\b|\bjson\b|"
    r"python|питон\w*|пайтон\w*|javascript|джаваскрипт\w*|typescript|java\b|джав\w*|c\+\+|си шарп|c#|\brust\b|"
    r"\bgo\b|golang|kotlin|котлин|php|ruby|react|реакт\w*|vue|node|нод[аеуы]?\b|django|джанго|flask|фласк|"
    r"fastapi|pandas|numpy|pytorch|docker|докер\w*|linux|bash|баш\b|powershell|"
    r"программ\w*|код\b|кода\b|коде\b|кодом|код[еу]? на|скрипт\w*|функци\w*|переменн\w*|массив\w*|"
    r"списк\w* в |словар\w*|строк\w* в |библиотек\w*|фреймворк\w*|компил\w*|"
    r"синтаксис\w*|ошибк\w* в код|баг\w*|дебаг\w*|отлад\w*|рекурси\w*|алгоритм\w*|регулярк\w*|регулярн\w* выражени|"
    r"запрос\w* к базе|баз\w* данных|фронтенд|бэкенд|верстк\w*|вёрстк\w*|github|гитхаб)", re.I)

# Как назвали технологию по-русски → имя набора документации
DOC_ALIASES = {
    "python": r"python|питон|пайтон|pip\b|def |import |traceback",
    "javascript": r"javascript|джаваскрипт|\bjs\b|console\.log|=>|\bconst |\blet ",
    "typescript": r"typescript|тайпскрипт|\bts\b",
    "html": r"\bhtml\b|верстк|вёрстк|тег\w*",
    "css": r"\bcss\b|стил[ьи]\w* (для|в) (сайт|страниц)",
    "dom": r"\bdom\b|document\.|addeventlistener|queryselector",
    "node": r"\bnode\b|nodejs|node\.js|\bнод[аеуы]?\b",
    "react": r"\breact\b|реакт",
    "vue": r"\bvue\b|вью\b",
    "git": r"\bgit\b|гит\b|коммит|commit|ветк\w* в git",
    "bash": r"\bbash\b|\bбаш\b|терминал\w* linux|shell",
    "powershell": r"powershell|павершелл",
    "sqlite": r"sqlite",
    "postgresql": r"postgres|постгрес",
    "django": r"django|джанго",
    "flask": r"flask|фласк",
    "fastapi": r"fastapi",
    "pandas": r"pandas|панд(ас|ы)",
    "numpy": r"numpy|нампай",
    "pytorch": r"pytorch|torch",
    "docker": r"docker|докер",
    "cpp": r"c\+\+|си плюс плюс|\bcpp\b",
    "c": r"\bязык[еа]? си\b|\bна си\b",
    "rust": r"\brust\b|раст\b",
    "go": r"golang|\bна go\b|\bgo\b",
    "kotlin": r"kotlin|котлин",
    "openjdk": r"\bjava\b|джава\b",
    "php": r"\bphp\b",
    "http": r"\bhttp\b|статус \d{3}|cors",
    "markdown": r"markdown|маркдаун",
    "matplotlib": r"matplotlib|график\w* на python",
    "requests": r"\brequests\b",
    "pytest": r"pytest",
    "tailwindcss": r"tailwind",
    "npm": r"\bnpm\b",
}
DEFAULT_DOCS = ["python", "javascript"]


def docs_dir() -> Path:
    d = config.get("DEVDOCS_PATH")
    return Path(d) if d else Path(os.getenv("LOCALAPPDATA", str(config.DATA))) / "ALTRON" / "devdocs"


def docs_index() -> dict:
    """{имя: путь к .zim} — последняя версия каждого набора."""
    out = {}
    d = docs_dir()
    if d.exists():
        for f in sorted(d.glob("devdocs_en_*.zim")):
            m = re.match(r"devdocs_en_(.+)_(\d{4}-\d{2})\.zim$", f.name)
            if m:
                out[m.group(1)] = f
    return out


def docs_available() -> bool:
    return bool(docs_index())


def is_code_question(text: str) -> bool:
    return bool(CODE_RE.search(text or ""))


def _doc_archive(name: str):
    with _docs_lock:
        if name not in _docs:
            p = docs_index().get(name)
            if not p:
                return None
            from libzim.reader import Archive
            _docs[name] = Archive(str(p))
        return _docs[name]


def pick_docs(text: str) -> list:
    """Какие наборы документации подходят к вопросу (по упоминанию технологии)."""
    idx = docs_index()
    t = (text or "").lower()
    found = [n for n, rx in DOC_ALIASES.items() if n in idx and re.search(rx, t, re.I)]
    # технология названа прямо (например «lodash», «svelte») — даже если её нет в списке псевдонимов
    for name in idx:
        base = name.split("~")[0]
        if len(base) >= 3 and base not in found and re.search(r"(?<![a-z])" + re.escape(base) + r"(?![a-z])", t):
            found.append(name)
    return found[:3] or [n for n in DEFAULT_DOCS if n in idx]


def _clean_doc(raw: str) -> list:
    """HTML страницы → список блоков (абзацы, заголовки, примеры кода)."""
    raw = re.sub(r"(?is)<(script|style|nav|footer|devdocs-navbar)[^>]*>.*?</\1>", " ", raw)
    m = re.search(r"(?is)<main[^>]*>(.*)</main>", raw)
    raw = m.group(1) if m else raw
    blocks = []
    for tag, body in re.findall(r"(?is)<(h1|h2|h3|h4|p|li|dt|dd|pre)[^>]*>(.*?)</\1>", raw):
        txt = html.unescape(re.sub(r"<[^>]+>", "", body)).replace("​", "")
        if tag.lower() == "pre":
            txt = txt.strip("\n")
            if txt.strip():
                blocks.append("```\n" + txt[:900] + "\n```")
        else:
            txt = re.sub(r"\s+", " ", txt).strip()
            if len(txt) > 2:
                blocks.append(("## " if tag.lower().startswith("h") else "") + txt)
    return blocks


def _best_window(blocks: list, terms: list, limit: int) -> str:
    """Кусок страницы вокруг самого подходящего места (страницы бывают огромными)."""
    if not blocks:
        return ""
    if terms:
        scores = [sum(b.lower().count(t) for t in terms) for b in blocks]
        start = max(range(len(blocks)), key=lambda i: (scores[i], -i))
        # начинаем с ближайшего заголовка выше
        for j in range(start, max(-1, start - 6), -1):
            if blocks[j].startswith("## "):
                start = j
                break
    else:
        start = 0
    out, size = [], 0
    for b in blocks[start:]:
        if size + len(b) > limit and out:
            break
        out.append(b)
        size += len(b)
    return "\n".join(out)[:limit]


def search_docs(queries: list, text: str = "", n: int = 3, limit: int = 2400) -> list:
    """[{title, doc, text}] — лучшие страницы документации по английским запросам."""
    names = pick_docs(text + " " + " ".join(queries))
    terms = [w.lower() for q in queries for w in re.findall(r"[A-Za-z_][\w.]{2,}", q)][:8]
    hits = []
    from libzim.search import Query, Searcher
    from libzim.suggestion import SuggestionSearcher
    for name in names:
        a = _doc_archive(name)
        if a is None:
            continue
        for q in queries:
            try:
                for x in SuggestionSearcher(a).suggest(q).get_results(0, 2):
                    hits.append((name, getattr(x, "path", x)))
            except Exception as e:
                log.debug("doc suggest failed: %s", e)
            try:
                if a.has_fulltext_index:
                    for x in Searcher(a).search(Query().set_query(q)).get_results(0, 2):
                        hits.append((name, getattr(x, "path", x)))
            except Exception as e:
                log.debug("doc fulltext failed: %s", e)
    out, seen = [], set()
    for name, path in hits:
        if (name, path) in seen:
            continue
        seen.add((name, path))
        try:
            a = _doc_archive(name)
            e = a.get_entry_by_path(path)
            if e.is_redirect:
                e = e.get_redirect_entry()
            item = e.get_item()
            if "html" not in item.mimetype:
                continue
            body = _best_window(_clean_doc(bytes(item.content).decode("utf-8", "ignore")), terms,
                                limit if not out else limit // 2)
            if body:
                out.append({"title": e.title, "doc": name, "text": body})
        except Exception as ex:
            log.debug("doc read %s/%s failed: %s", name, path, ex)
        if len(out) >= n:
            break
    log.info("docs search %s %r -> %s", names, queries, [f"{x['doc']}: {x['title']}" for x in out])
    return out


def build_docs_context(pages: list) -> str:
    return "\n\n".join(f"[Документация {p['doc']}: {p['title']}]\n{p['text']}" for p in pages)
