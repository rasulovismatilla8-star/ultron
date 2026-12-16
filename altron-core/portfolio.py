"""Портфолио: проекты в папке пользователя (сайты, игры, программы) с превью-снимками.

Проект — папка первого уровня в папке проектов (по умолчанию C:\\Users\\<имя>), в корне которой есть
index.html, main.py, app.py или package.json. Служебные папки и сам Ультрон не показываются.
Превью сайтов и игр снимает невидимый браузер (Edge) и кладёт в данные Ультрона, не в папку проекта.
"""
from __future__ import annotations

import logging
import re
import subprocess
import tempfile
import threading
from pathlib import Path

import config

log = logging.getLogger("altron.portfolio")
THUMBS = config.DATA / "thumbs"
ENTRIES = ("index.html", "main.py", "app.py", "package.json")
CREATE_NO_WINDOW = 0x08000000
_busy = threading.Lock()
_queue: list[Path] = []

# русские слова → как обычно называют папки (для «доработай змейку»)
RU_HINTS = {"змейк": "snake", "змея": "snake", "тетрис": "tetris", "игр": "game", "сайт": "site", "пицц": "pizza",
            "магазин": "shop", "кафе": "cafe", "портфолио": "portfolio", "калькулятор": "calc", "погод": "weather",
            "бот": "bot", "чат": "chat", "блог": "blog", "заметк": "notes", "задач": "todo", "космос": "space",
            "шахмат": "chess", "понг": "pong", "арканоид": "arkanoid", "лендинг": "landing", "музык": "music"}


def root() -> Path:
    import agentroom
    return agentroom.projects_dir()


def _protected(name: str) -> bool:
    import agent
    low = name.lower()
    return low.startswith((".", "$", "_")) or low in agent.PROTECTED or low in {
        "desktop", "documents", "downloads", "music", "pictures", "videos", "3d objects", "рабочий стол",
        "документы", "загрузки", "изображения", "видео", "музыка", "node_modules", "miniconda3", "anaconda3"}


def _kind(p: Path) -> tuple[str, str]:
    for e in ENTRIES:
        if (p / e).is_file():
            return {"index.html": "web", "main.py": "python", "app.py": "python", "package.json": "node"}[e], e
    return "", ""


def _thumb(p: Path) -> Path:
    return THUMBS / (re.sub(r"[^\w\-]+", "_", p.name) + ".png")


def _mtime(p: Path) -> float:
    try:
        return max([f.stat().st_mtime for f in p.iterdir() if f.is_file()] or [p.stat().st_mtime])
    except OSError:
        return 0.0


def projects() -> list[dict]:
    out = []
    base = root()
    try:
        dirs = [d for d in base.iterdir() if d.is_dir() and not _protected(d.name)]
    except OSError:
        return out
    for d in dirs:
        kind, entry = _kind(d)
        if not kind:
            continue
        t = _thumb(d)
        mt = _mtime(d)
        has = t.exists() and t.stat().st_mtime >= mt
        if kind == "web" and not has and d not in _queue:
            _queue.append(d)
        out.append({"name": d.name, "path": str(d), "kind": kind, "entry": str(d / entry), "mtime": mt,
                    "ultron": d.name.lower().endswith("by-ultron") or d.name.lower().endswith("by ultron"),
                    "thumb": has or t.exists(),
                    "title": re.sub(r"[-_ ]+by[-_ ]ultron(-\d+)?$", "", d.name, flags=re.I).replace("-", " ").replace("_", " ")})
    out.sort(key=lambda x: -x["mtime"])
    if _queue:
        threading.Thread(target=_make_thumbs, daemon=True, name="thumbs").start()
    return out


def _make_thumbs():
    import agentroom
    if not _busy.acquire(blocking=False):
        return
    try:
        THUMBS.mkdir(parents=True, exist_ok=True)
        edge = agentroom._edge()
        while _queue and edge:
            d = _queue.pop(0)
            try:
                prof = tempfile.mkdtemp(prefix="ultron-thumb-")
                subprocess.run([edge, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--mute-audio",
                                "--allow-file-access-from-files", f"--user-data-dir={prof}", "--window-size=1280,800",
                                "--virtual-time-budget=2500", f"--screenshot={_thumb(d)}", (d / "index.html").as_uri()],
                               capture_output=True, timeout=40, creationflags=CREATE_NO_WINDOW)
                import shutil
                shutil.rmtree(prof, ignore_errors=True)
            except Exception as e:
                log.info("thumb %s failed: %s", d.name, e)
    finally:
        _busy.release()


def thumb_path(name: str) -> Path | None:
    p = root() / name
    t = _thumb(p)
    return t if t.exists() and p.parent == root() else None


def get(name: str) -> Path | None:
    p = (root() / name)
    if p.parent != root() or not p.is_dir() or _protected(p.name) or not _kind(p)[0]:
        return None
    return p


def find(text: str) -> Path | None:
    """Проект по словам из фразы: «доработай змейку» → snake-game-by-ultron (сначала свежие)."""
    import devflow
    t = (text or "").lower()
    words = set(re.findall(r"[a-zа-яё0-9]{3,}", t))
    keys = set()
    for w in words:
        for ru, en in RU_HINTS.items():
            if w.startswith(ru):
                keys.add(en)
        if re.match(r"[a-z0-9]+$", w):
            keys.add(w)
        else:
            keys.add(devflow._ru2lat(w)[:5])
    keys -= {"proekt", "igru", "sayt", "dorab", "ulchsh", "dobav"}
    best, score = None, 0
    for pr in projects():
        name = pr["name"].lower()
        s = sum(2 if k in name.split("-") else 1 for k in keys if len(k) >= 3 and k in name)
        if s > score:
            best, score = Path(pr["path"]), s
    return best
