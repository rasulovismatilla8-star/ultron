"""Память.

1) Диалог: последние сообщения дословно + сжатое «резюме» старых (history.json).
2) Долговременная память о собеседнике (profile.json): факты, которые ассистент запомнил —
   имя, интересы, планы, близкие люди, предпочтения. Пополняется сама по ходу разговора
   и по просьбе «запомни, что …». Не стирается при «забудь наш разговор».
"""
import difflib
import json
import re
import threading
import time

import config

FILE = config.DATA / "history.json"
FACTS_FILE = config.DATA / "profile.json"
MAX_FACTS = 80
_lock = threading.Lock()


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        d.setdefault("summary", "")
        d.setdefault("messages", [])
        return d
    except Exception:
        return {"summary": "", "messages": []}


def _save(d: dict):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def get() -> dict:
    with _lock:
        return _load()


def add(role: str, content: str, emotion: str | None = None, persona: str | None = None):
    with _lock:
        d = _load()
        m = {"role": role, "content": content, "ts": int(time.time())}
        if emotion:
            m["emotion"] = emotion
        if persona:
            m["persona"] = persona
        d["messages"].append(m)
        _save(d)


def clear():
    with _lock:
        _save({"summary": "", "messages": []})


def needs_compress() -> bool:
    keep = int(config.get("HISTORY_KEEP") or 16)
    return len(get()["messages"]) > keep + 8


def take_old_for_compress():
    """Возвращает (старое резюме, старые сообщения), оставляя в истории свежие."""
    keep = int(config.get("HISTORY_KEEP") or 16)
    with _lock:
        d = _load()
        if len(d["messages"]) <= keep:
            return None
        old = d["messages"][:-keep]
        return d["summary"], old


def apply_compress(new_summary: str, removed_count: int):
    with _lock:
        d = _load()
        d["messages"] = d["messages"][removed_count:]
        d["summary"] = new_summary.strip()[:1500]
        _save(d)


# Старые ответы содержат «мистер хозяин» и эмодзи — модель копирует их стиль. Чистим при чтении.
# (без «master» — это ещё и ветка в git: «git push origin master» нельзя портить)
_HONORIFIC = re.compile(r",?\s*\b(мистер(?:\s+хозяин\w*)?|хозяин\w*)\b\s*[,!]?", re.I)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]+")


_OLD_NAME = [(re.compile(r"\bALTRON\b|\bAltron\b"), "Альтрон"), (re.compile(r"\bУльтрон"), "Альтрон")]


def scrub(text: str) -> str:
    """Имя по-русски — «Альтрон» (латиницей ULTRON), без «мистер хозяин» и эмодзи."""
    t = text
    for rx, new in _OLD_NAME:
        t = rx.sub(new, t)
    def _drop(m):
        g = m.group(0).strip()
        if g.endswith("!"):
            return "!"
        return ", " if g.startswith(",") and g.endswith(",") else ""   # «Ха-ха, мистер, ты» → «Ха-ха, ты»

    t = _HONORIFIC.sub(_drop, t)
    t = _EMOJI.sub("", t)
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    t = re.sub(r"^[\s,!.]+", "", t)
    return re.sub(r"\s{2,}", " ", t).strip()


NAMES = {"ultron": "Альтрон", "jarvis": "Джарвис", "vision": "Вижн"}


def context_messages(current: str | None = None) -> list:
    """История для нейросети. Реплики ДРУГИХ персонажей помечены — чтобы текущий не копировал их стиль и слова."""
    d = get()
    out = []
    if d["summary"]:
        out.append({"role": "system", "content": "Краткая память о прошлых разговорах: " + scrub(d["summary"])})
    others = False
    n_assist = sum(1 for m in d["messages"] if m["role"] == "assistant")
    seen = 0
    for m in d["messages"]:
        text = m["content"]
        if m["role"] == "assistant":
            seen += 1
            text = scrub(text)
            if n_assist - seen >= 4:
                # старые ответы — только первая фраза: нить разговора видна, а копировать их фразы нечего
                first = re.split(r"(?<=[.!?…])\s+", text, maxsplit=1)[0]
                text = first[:140] + (" …" if len(first) < len(text) else "")
            who = m.get("persona")
            if current and who and who != current:
                text = f"(это ответил {NAMES.get(who, who)}, не ты) {text}"
                others = True
        out.append({"role": m["role"], "content": text})
    if others:
        out.append({"role": "system", "content": "Реплики с пометкой «это ответил …, не ты» сказала другая личность. "
                                                  "Не повторяй их слова и не перенимай их манеру — отвечай заново, "
                                                  "строго в своём собственном стиле и своей длине."})
    return out


# ---------------------------------------------------------------- долговременная память

def _load_facts() -> list:
    try:
        return json.loads(FACTS_FILE.read_text(encoding="utf-8")).get("facts", [])
    except Exception:
        return []


def _save_facts(facts: list):
    tmp = FACTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"facts": facts}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FACTS_FILE)


def facts() -> list:
    with _lock:
        return [f["text"] for f in _load_facts()]


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def remember(text: str, source: str = "auto") -> bool:
    """Добавляет факт. Похожий старый факт заменяется новым (данные обновились). True — если что-то изменилось."""
    text = re.sub(r"\s+", " ", (text or "")).strip(" .")
    if len(text) < 4:
        return False
    text = text[0].upper() + text[1:]
    with _lock:
        fs = _load_facts()
        for f in fs:
            if f["text"].lower() == text.lower():
                return False
        best = max(fs, key=lambda f: _similar(f["text"], text), default=None)
        if best and _similar(best["text"], text) > 0.72:
            best.update({"text": text, "ts": int(time.time()), "source": source})
        else:
            fs.append({"text": text, "ts": int(time.time()), "source": source})
        # переполнение: выбрасываем самые старые автоматические факты
        while len(fs) > MAX_FACTS:
            autos = [f for f in fs if f.get("source") != "user"] or fs
            fs.remove(min(autos, key=lambda f: f["ts"]))
        _save_facts(fs)
        return True


def forget(query: str) -> list:
    """Удаляет факты, где встречается запрос (или очень похожие). Возвращает удалённые."""
    q = (query or "").lower().strip(" .")
    if not q:
        return []
    stems = [w[:4] for w in re.findall(r"\w{4,}", q.replace("ё", "е"))]

    def hit(f):
        t = f["text"].lower().replace("ё", "е")
        if q in t or _similar(t, q) > 0.6:
            return True
        # «забудь, что я люблю футбол» ↔ «Любит футбол»: совпала хотя бы половина основ слов
        return bool(stems) and sum(s in t for s in stems) * 2 >= len(stems)

    with _lock:
        fs = _load_facts()
        gone = [f for f in fs if hit(f)]
        if gone:
            _save_facts([f for f in fs if f not in gone])
        return [f["text"] for f in gone]


def forget_all():
    with _lock:
        _save_facts([])


def facts_full() -> list:
    """Факты с датой и источником — для страницы «Память» в панели."""
    with _lock:
        return [{"text": f["text"], "ts": f.get("ts", 0), "source": f.get("source", "auto")} for f in _load_facts()]


def edit_fact(old: str, new: str) -> bool:
    """Точная правка одного факта (из панели). Пустой new — удалить."""
    new = re.sub(r"\s+", " ", (new or "")).strip(" .")
    with _lock:
        fs = _load_facts()
        for f in fs:
            if f["text"] == old:
                if new:
                    f.update({"text": new[0].upper() + new[1:], "ts": int(time.time()), "source": "user"})
                else:
                    fs.remove(f)
                _save_facts(fs)
                return True
    return False


def facts_prompt() -> str:
    fs = facts()
    if not fs:
        return ""
    return ("Что ты помнишь о собеседнике (долговременная память). Упоминай эти факты РЕДКО — только если "
            "они прямо относятся к вопросу; не вставляй их в каждый ответ, не строй на них метафоры "
            "и не перечисляй без просьбы:\n- " + "\n- ".join(fs))
