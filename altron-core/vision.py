"""ALTRON Vision — всегда-включённое понимание экрана (лёгкое, локальное, приватное).

Идея: ALTRON фоном знает, ЧТО сейчас на экране и что было минуту назад, не снимая каждый кадр и не отправляя
картинки в облако. Для этого отслеживается только активное окно (приложение + заголовок) через дешёвые
Win32-вызовы — это уже даёт богатый контекст (какой проект в VS Code, какой сайт в браузере, какая ошибка в
заголовке). Пиксели снимаются и анализируются ТОЛЬКО когда собеседник сам спросит «что на экране?» — этим
занимается screen.py + llm.stream_screen.

Приватность:
- по умолчанию ВЫКЛЮЧЕНО (VISION_ENABLED=0);
- банки, менеджеры паролей и приватные/инкогнито-окна не записываются (только отметка «скрыто»);
- заголовки живут в кольцевом буфере в памяти (последние события), на диск ничего не пишется;
- режимы eco/balanced/performance задают, как часто смотреть на активное окно.

Отдаёт:
- state() — для индикатора и панели Vision в интерфейсе;
- context_text() — короткая сводка «что происходит сейчас и было недавно» для мозга;
- start(emit) — фоновый цикл (живёт в процессе ядра).
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque

import config

log = logging.getLogger("altron.vision")

INTERVALS = {"eco": 6.0, "balanced": 3.0, "performance": 1.5}

# что НЕ отслеживаем (приватность) — по процессу и по заголовку
EXCLUDE_APPS = {"keepass", "keepassxc", "bitwarden", "1password", "lastpass", "dashlane", "protonpass",
                "сбербанк", "banking", "bank", "mobilebank"}
EXCLUDE_TITLE = ("инкогнито", "incognito", "private browsing", "inprivate", "приватный просмотр",
                 "пароль", "password manager", "банк", "онлайн-банк", "payme", "click up", "uzum bank",
                 "visa", "mastercard", "cvv", "реквизит")

_state = {
    "enabled": False, "paused": False, "mode": "balanced",
    "app": "", "title": "", "since": 0.0, "hidden": False,
    "last_analysis": {"ts": 0.0, "text": ""}, "updated": 0.0, "ocr": "",
}
_events: deque = deque(maxlen=40)       # {ts, app, title, hidden}
_lock = threading.Lock()
_thread = None
emit = None                              # колбэк в интерфейс: emit({"type":"vision", ...})


def _user_excludes() -> set:
    raw = (config.get("VISION_EXCLUDE") or "").lower()
    return {w.strip() for w in raw.replace(";", ",").split(",") if w.strip()}


def is_excluded(app: str, title: str) -> bool:
    a, t = (app or "").lower(), (title or "").lower()
    if any(x in a for x in EXCLUDE_APPS) or any(x in a or x in t for x in _user_excludes()):
        return True
    return any(x in t for x in EXCLUDE_TITLE)


def enabled() -> bool:
    return _state["enabled"] and not _state["paused"]


def configure(*, on: bool | None = None, mode: str | None = None, paused: bool | None = None):
    with _lock:
        if on is not None:
            _state["enabled"] = bool(on)
            config.update({"VISION_ENABLED": "1" if on else "0"})
        if mode in INTERVALS:
            _state["mode"] = mode
            config.update({"VISION_MODE": mode})
        if paused is not None:
            _state["paused"] = bool(paused)
    _push_state()
    return state()


def _push_state():
    if emit:
        try:
            emit({"type": "vision", **state()})
        except Exception:
            pass


def _record(app: str, title: str):
    hidden = is_excluded(app, title)
    now = time.time()
    with _lock:
        changed = app != _state["app"] or (not hidden and title != _state["title"])
        _state.update(app=app, title="" if hidden else title, hidden=hidden, updated=now)
        if changed and app:
            if not _state["since"] or app != (_events[-1]["app"] if _events else ""):
                _state["since"] = now
            _events.append({"ts": now, "app": app, "title": "" if hidden else title[:120], "hidden": hidden})
    if changed:
        _push_state()


def _loop():
    import context
    log.info("vision loop started")
    while True:
        try:
            if enabled():
                w = context.active_window()
                if w:
                    _record(w.get("app", ""), w.get("title", ""))
            time.sleep(INTERVALS.get(_state["mode"], 3.0) if enabled() else 2.0)
        except Exception as e:
            log.debug("vision loop: %s", e)
            time.sleep(3.0)


def start(emit_cb=None):
    """Запустить фоновое зрение (один раз). emit_cb — колбэк событий в интерфейс."""
    global _thread, emit
    emit = emit_cb
    _state["enabled"] = config.get_bool("VISION_ENABLED")
    m = config.get("VISION_MODE")
    _state["mode"] = m if m in INTERVALS else "balanced"
    if _thread is None:
        _thread = threading.Thread(target=_loop, name="vision", daemon=True)
        _thread.start()
    _push_state()


def note_analysis(text: str):
    """Запомнить последний разбор экрана (когда собеседник спросил «что тут?»)."""
    with _lock:
        _state["last_analysis"] = {"ts": time.time(), "text": (text or "").strip()[:600]}
    _push_state()


def _ago(ts: float) -> str:
    s = int(time.time() - ts)
    if s < 60:
        return "только что" if s < 8 else f"{s} с назад"
    m = s // 60
    return f"{m} мин назад" if m < 60 else f"{m // 60} ч назад"


def context_text(limit: int = 6) -> str:
    """Короткая сводка для мозга: что на экране сейчас и что было недавно."""
    with _lock:
        if not _state["enabled"]:
            return ""
        lines = []
        if _state["app"]:
            cur = _state["app"] + (f" — «{_state['title']}»" if _state["title"] else " (содержимое скрыто для приватности)")
            dur = int(time.time() - _state["since"]) if _state["since"] else 0
            lines.append(f"Сейчас активно: {cur}" + (f" (уже {dur // 60} мин)" if dur >= 60 else ""))
        prev = [e for e in list(_events)[:-1]][-limit:]
        seen = []
        for e in prev:
            tag = e["app"] + (f" «{e['title']}»" if e["title"] else "")
            if tag not in seen:
                seen.append(tag)
        if seen:
            lines.append("Недавно на экране было: " + "; ".join(seen[-limit:]))
    return "\n".join(lines)


def state() -> dict:
    with _lock:
        return {
            "enabled": _state["enabled"], "paused": _state["paused"], "mode": _state["mode"],
            "active": _state["enabled"] and not _state["paused"],
            "app": _state["app"], "title": _state["title"], "hidden": _state["hidden"],
            "since": _state["since"],
            "events": [{"ago": _ago(e["ts"]), "app": e["app"], "title": e["title"], "hidden": e["hidden"]}
                       for e in list(_events)[-10:][::-1]],
            "last_analysis": dict(_state["last_analysis"]),
            "excludes": sorted(_user_excludes()),
            "updated": _state["updated"],
        }
