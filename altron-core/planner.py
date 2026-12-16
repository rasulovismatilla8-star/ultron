"""План на день и память о проектах.

План: «добавь в план выучить 20 слов», «что у меня в плане?», «отметь английский выполненным», «очисти план».
Пункты видны на панели справа, их можно отмечать мышкой. Хранится в %APPDATA%\\ALTRON\\plan.json.

Проекты: каждый раз, когда Альтрон открывает проект (VS Code, агент) или видит его в VS Code, он запоминает
путь и время (projects.json). Отсюда «продолжим вчерашний проект» и «открой последний проект».
История выполненных задач: tasks_log.json (последние 200).
"""
import datetime as dt
import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path

import config

log = logging.getLogger("altron.planner")
PLAN = config.DATA / "plan.json"
PROJECTS = config.DATA / "projects.json"
TASKS_LOG = config.DATA / "tasks_log.json"
_lock = threading.Lock()


def _read(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(p: Path, data):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


# ---------------------------------------------------------------- план

def plan() -> list:
    """Пункты плана: сегодняшние + невыполненные со вчера и раньше (перенос)."""
    today = dt.date.today().isoformat()
    with _lock:
        items = _read(PLAN, [])
        keep = [i for i in items if not i.get("done") or i.get("day") == today]
        if len(keep) != len(items):
            _write(PLAN, keep)
        return keep


def add(text: str) -> dict:
    item = {"id": secrets.token_hex(4), "text": text.strip()[:120], "done": False,
            "day": dt.date.today().isoformat(), "ts": time.time()}
    with _lock:
        items = _read(PLAN, [])
        items.append(item)
        _write(PLAN, items)
    return item


def set_done(item_id: str, done: bool = True) -> bool:
    with _lock:
        items = _read(PLAN, [])
        for i in items:
            if i["id"] == item_id:
                i["done"] = done
                i["day"] = dt.date.today().isoformat()
                _write(PLAN, items)
                return True
    return False


def remove(item_id: str) -> bool:
    with _lock:
        items = _read(PLAN, [])
        new = [i for i in items if i["id"] != item_id]
        _write(PLAN, new)
        return len(new) != len(items)


def clear() -> int:
    with _lock:
        n = len(_read(PLAN, []))
        _write(PLAN, [])
        return n


def find(words: str):
    import difflib
    w = words.lower().strip()
    best, score = None, 0.0
    for i in plan():
        t = i["text"].lower()
        s = 1.0 if w and w in t else difflib.SequenceMatcher(None, w, t).ratio()
        if s > score:
            best, score = i, s
    return best if score >= 0.5 else None


ADD_RE = re.compile(r"^(?:добавь|запиши|внеси|поставь)\s+(?:в\s+)?(?:мой\s+)?(?:план|список дел|задачи|дела)\w*"
                    r"(?:\s+на\s+сегодня)?[\s:,]+(.{2,})$", re.I)
ADD2_RE = re.compile(r"^(?:добавь|запиши|внеси)\s+(.{2,}?)\s+в\s+(?:мой\s+)?(?:план|список дел|дела)\w*$", re.I)
LIST_RE = re.compile(r"(что у меня (в плане|по плану|на сегодня|запланировано)|мой план|план на сегодня|какие (у меня )?"
                     r"(дела|задачи) на сегодня|покажи план)", re.I)
DONE_RE = re.compile(r"^(?:отметь|вычеркни|пометь|закрой)\s+(.{2,}?)\s*(?:как\s+)?(?:выполнен\w*|сделан\w*|готов\w*)?$|"
                     r"^(?:я\s+)?(?:сделал|закончил|выполнил|доделал)\s+(.{2,})$", re.I)
CLEAR_RE = re.compile(r"^(очисти|сотри|удали|обнули)\s+(весь\s+)?(план|список дел)", re.I)


def command(text: str):
    """Голосовые команды плана → ответ или None."""
    t = (text or "").strip(" .!?").replace("ё", "е")
    tl = t.lower()
    m = ADD_RE.match(tl) or ADD2_RE.match(tl)
    if m:
        item = add(m.group(1).strip(" .,:"))
        return f"[calm] Добавил в план: «{item['text']}»."
    if CLEAR_RE.match(tl):
        n = clear()
        return "[calm] План очищен." if n else "[calm] План и так пуст."
    if LIST_RE.search(tl):
        items = plan()
        if not items:
            return "[calm] План на сегодня пуст. Скажи «добавь в план …» — запишу."
        left = [i["text"] for i in items if not i["done"]]
        done = [i["text"] for i in items if i["done"]]
        s = "На сегодня: " + "; ".join(left) + "." if left else "Всё из плана уже сделано."
        if done and left:
            s += f" Уже готово: {len(done)}."
        return "[calm] " + s
    m = DONE_RE.match(tl)
    if m and plan():
        words = (m.group(1) or m.group(2) or "").strip()
        words = re.sub(r"^(пункт|задачу|задание|дело)\s+", "", words)
        item = find(words)
        if item:
            set_done(item["id"], True)
            return f"[proud] Отметил: «{item['text']}» — сделано."
    return None


# ---------------------------------------------------------------- проекты

def note_project(path: str, source: str = ""):
    """Запомнить, что проект открывали сейчас (путь к папке)."""
    p = str(path or "").strip()
    if not p:
        return
    with _lock:
        items = _read(PROJECTS, [])
        items = [i for i in items if i["path"].lower() != p.lower()]
        items.insert(0, {"path": p, "name": Path(p).name, "ts": time.time(), "source": source})
        _write(PROJECTS, items[:30])


def note_vscode_titles():
    """Проекты, которые сейчас открыты в VS Code (по заголовкам окон) — тоже запоминаем."""
    try:
        import context
        import filesearch
        for v in context.vscode_projects():
            name = v["project"]
            known = next((i for i in projects() if i["name"].lower() == name.lower()), None)
            if known:
                note_project(known["path"], "vscode")
                continue
            items = filesearch.search({"query": name, "content": "", "kind": "folder", "place": None,
                                       "days": None, "open": False}, limit=3)
            exact = next((r for r in items if r["name"].lower() == name.lower()), None)
            if exact:
                note_project(exact["path"], "vscode")
    except Exception as e:
        log.debug("note_vscode_titles: %s", e)


def projects() -> list:
    return _read(PROJECTS, [])


def project_for(when: str = "last"):
    """«вчерашний» → проект, открытый вчера (или последний до сегодня); иначе — последний."""
    items = projects()
    if not items:
        return None
    if when == "yesterday":
        y = dt.date.today() - dt.timedelta(days=1)
        for i in items:
            if dt.date.fromtimestamp(i["ts"]) == y:
                return i
        before = [i for i in items if dt.date.fromtimestamp(i["ts"]) < dt.date.today()]
        return before[0] if before else items[0]
    return items[0]


# ---------------------------------------------------------------- история задач

def log_task(text: str, result: str, ok: bool):
    with _lock:
        items = _read(TASKS_LOG, [])
        items.append({"ts": time.time(), "text": text[:200], "result": result[:300], "ok": ok})
        _write(TASKS_LOG, items[-200:])


def task_history(n: int = 20) -> list:
    return _read(TASKS_LOG, [])[-n:][::-1]
